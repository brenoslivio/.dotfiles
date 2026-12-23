"""Read-only Jellyfin view. The library managers always see the real filesystem."""
import errno
import importlib.util
import json
import os
import sqlite3
import stat
import sys
import threading
import time
from contextlib import closing
from pathlib import Path

from mfusepy import FUSE, FuseOSError, Operations
from media_early import safe_open, verified_end


class LibraryView(Operations):
    def __init__(self, cfg, qbit):
        self.library = Path(cfg['root'])/'library'
        self.downloads = Path(cfg['root'])/'downloads'
        self.dbpath = Path(cfg['stateDir'])/'releases.sqlite'
        self.qbit = qbit
        self.local = threading.local()
        self.cache_lock = threading.RLock()
        self.entries = {}
        self.expires = 0
        self.states = {}
        self.open_files = {}

    def entries_now(self):
        with self.cache_lock:
            if time.monotonic() > self.expires:
                if self.dbpath.exists():
                    with closing(sqlite3.connect(f'file:{self.dbpath}?mode=ro', uri=True)) as con:
                        if con.execute("SELECT 1 FROM sqlite_master WHERE name='play_files'").fetchone():
                            rows = con.execute("SELECT alias,entry FROM play_files JOIN choices ON choice=id WHERE state='submitted'")
                            self.entries = {Path(path): json.loads(raw) for path, raw in rows}
                self.expires = time.monotonic()+0.25
            return self.entries

    def directory(self, rel):
        """Resolve only within the two read-only collections mounted into Jellyfin."""
        p = self.library/rel
        if '..' in rel.parts or rel.is_absolute() or (rel.parts and rel.parts[0] not in ('movies', 'tv')) or p.resolve() != p:
            raise FuseOSError(errno.ENOENT)
        return p

    def children(self, rel):
        base = self.directory(rel)
        entries = self.entries_now()
        aliases = {p.name: e for p, e in entries.items() if p.parent == rel}
        try:
            names = set(os.listdir(base))
        except FileNotFoundError:
            names = set()
        if not rel.parts:
            names &= {'movies', 'tv'}
        names.update(p.parts[len(rel.parts)] for p in entries if p.is_relative_to(rel) and p != rel)
        # Present sidecars under the stable name, so Jellyfin's ordinary subtitle resolver works.
        redirects = {}
        for alias, e in aliases.items():
            target = e.get('imported')
            if target:
                imported = Path(target)
                if not imported.is_file():
                    names.discard(alias)
                    continue
                if imported.parent == base:
                    names.discard(imported.name)
                for side in imported.parent.glob(imported.stem+'.*'):
                    if side != imported and side.suffix.lower() in {'.srt', '.ass', '.vtt', '.ssa', '.idx', '.sub'}:
                        dest = Path(alias).stem+side.name[len(imported.stem):]
                        redirects[dest] = side
                        if side.parent == base:
                            names.discard(side.name)
                        names.add(dest)
        # Hide the imported hard link even in the interval before the broker records the import.
        relevant = [e for alias, e in entries.items() if rel.is_relative_to(alias.parent)]
        if not relevant:
            return names, aliases, redirects
        identities = {tuple(e['inode']) for e in relevant}
        imported_paths = {Path(e['imported']) for e in relevant if e.get('imported')}
        for name in names.copy():
            if name in aliases or name in redirects:
                continue
            path = base/name
            try:
                st = path.lstat()
                if path in imported_paths or (stat.S_ISREG(st.st_mode) and (st.st_dev, st.st_ino) in identities):
                    names.discard(name)
            except FileNotFoundError:
                pass
        return names, aliases, redirects

    def resolve(self, path):
        rel = Path(path.lstrip('/'))
        base = self.directory(rel)
        if not rel.parts:
            return base, None
        entries = self.entries_now()
        if not any(rel.is_relative_to(p.parent) or p.is_relative_to(rel) for p in entries):
            return base, None
        names, aliases, redirects = self.children(rel.parent)
        if rel.name not in names:
            raise FuseOSError(errno.ENOENT)
        return redirects.get(rel.name, base), aliases.get(rel.name)

    def getattr(self, path, fh=None):
        base, entry = self.resolve(path)
        if entry and entry.get('imported'):
            st = Path(entry['imported']).stat()
        elif entry:
            st = self.library.stat()
            return dict(st_mode=stat.S_IFREG | 0o440, st_uid=st.st_uid, st_gid=st.st_gid,
                        st_size=entry['size'], st_nlink=1, st_mtime=entry['mtime'], st_ctime=entry['mtime'])
        elif not base.exists() and any(p.is_relative_to(base.relative_to(self.library)) for p in self.entries_now()):
            st = self.library.stat()
        else:
            st = base.lstat()
            if not (stat.S_ISDIR(st.st_mode) or stat.S_ISREG(st.st_mode)):
                raise FuseOSError(errno.ENOENT)
        return {k: getattr(st, k) for k in ('st_mode','st_uid','st_gid','st_size','st_nlink','st_mtime','st_ctime','st_atime')}

    def readdir(self, path, fh):
        return ['.', '..', *self.children(Path(path.lstrip('/')))[0]]

    def open(self, path, flags):
        if flags & os.O_ACCMODE != os.O_RDONLY:
            raise FuseOSError(errno.EROFS)
        base, entry = self.resolve(path)
        if entry:
            imported = entry.get('imported')
            fd = safe_open(self.library if imported else self.downloads, imported or entry['source'])
            st = os.fstat(fd)
            if not imported and [st.st_dev, st.st_ino] != entry['inode']:
                os.close(fd)
                raise FuseOSError(errno.ESTALE)
            with self.cache_lock:
                self.open_files[fd] = (Path(path.lstrip('/')), entry, bool(imported))
            return fd
        return safe_open(self.library, base)

    def pieces(self, h):
        with self.cache_lock:
            cached = self.states.get(h)
            if cached and cached[0] > time.monotonic():
                return cached[1]
        if not hasattr(self.local, 'q'):
            self.local.q = self.qbit()
        try:
            info = self.local.q.call('/torrents/info?hashes='+h)
            pieces = (self.local.q.call('/torrents/pieceStates?hash='+h)
                      if info and info[0]['state'] not in ('checkingDL','checkingUP','checkingResumeData','missingFiles','error') else [])
        except Exception:
            del self.local.q
            raise FuseOSError(errno.EIO) from None
        with self.cache_lock:
            self.states[h] = (time.monotonic()+0.4, pieces)
        return pieces

    def read(self, path, size, offset, fh):
        handle = self.open_files.get(fh)
        if not handle:
            return os.pread(fh, size, offset)
        alias, original, complete = handle
        deadline = time.monotonic()+30
        while True:
            current = self.entries_now().get(alias)
            if not current or current['hash'] != original['hash'] or current['inode'] != original['inode']:
                raise FuseOSError(errno.ESTALE)
            if complete:
                return os.pread(fh, size, offset)
            if current.get('imported'):
                # On a copied import the old sparse descriptor may differ from the finished file.
                fd = safe_open(self.library, current['imported'])
                try:
                    return os.pread(fd, size, offset)
                finally:
                    os.close(fd)
            if offset >= current['size']:
                return b''
            end = verified_end(current, offset, self.pieces(current['hash']))
            lease = Path('/run/media-early/viewers')/current['hash']
            lease.touch()
            if end > offset:
                chunk = os.pread(fh, min(size, end-offset), offset)
                if chunk:
                    return chunk
            if time.monotonic() >= deadline:
                raise FuseOSError(errno.EAGAIN)
            time.sleep(0.4)

    def release(self, path, fh):
        with self.cache_lock:
            self.open_files.pop(fh, None)
        os.close(fh)
        return 0

    def statfs(self, path):
        st = os.statvfs(self.library)
        return {k: getattr(st, k) for k in ('f_bsize','f_frsize','f_blocks','f_bfree','f_bavail','f_files','f_ffree','f_namemax')}


if __name__ == '__main__':
    cfg = json.loads(Path('/etc/media-stack.json').read_text())
    spec = importlib.util.spec_from_file_location('media', Path(__file__).with_name('media-stack.py'))
    media = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(media)
    def qbit():
        q = media.API(cfg['ports']['qbittorrent'], '/api/v2')
        q.timeout = 4
        creds = json.loads((Path(cfg['stateDir'])/'qbittorrent.json').read_text())
        q.call('/auth/login', {'username': 'admin', 'password': creds['password']}, form=True)
        return q
    FUSE(LibraryView(cfg, qbit), sys.argv[1], foreground=True, ro=True, allow_other=True,
         default_permissions=True, direct_io=True, attr_timeout=0.25, entry_timeout=0.25, negative_timeout=0)
