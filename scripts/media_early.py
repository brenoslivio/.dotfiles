"""Verified byte reads and persistent Jellyfin aliases for approved qBittorrent transfers."""
import errno
import json
import os
import re
import secrets
import sqlite3
import stat
import subprocess
import time
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

VIDEO = {'.mkv', '.mp4', '.m4v', '.avi', '.webm', '.ts'}
STOPPED = {'pausedDL', 'stoppedDL', 'missingFiles', 'error'}
EPISODE = re.compile(r'(?i)(?<![a-z0-9])s(\d{1,3})e(\d{1,4})(?![a-z0-9]|[-_. ]e\d|[-]\d{1,3}(?![a-z0-9]))')


def media_files(files, ctx):
    videos = [f for f in files if f.get('priority') and Path(f['name']).suffix.lower() in VIDEO
              and not re.search(r'(?i)(^|[ ./_-])(sample|trailer|extras?|featurettes?)([ ./_-]|$)', f['name'])]
    if ctx['mediaType'] == 'movie':
        return {0: videos[0]} if len(videos) == 1 else {}
    found = {}
    allowed = {e['number'] for e in ctx['episodes']}
    for f in videos:
        matches = EPISODE.findall(Path(f['name']).stem)
        if len(matches) == 1:
            season, number = map(int, matches[0])
            if season == ctx['season'] and number in allowed and ctx.get('episode') in (None, number):
                found[number] = f if number not in found else None
    return {k: v for k, v in found.items() if v is not None}


def verified_end(entry, offset, pieces):
    """qBit supplies inclusive piece indices, not the byte offset in the first piece.
    Require both possible boundary pieces for unaligned files. Never count padding.
    """
    piece = entry['pieceSize']
    first, last = entry['pieces']
    if piece < 1 or offset < 0 or first < 0 or last < first or last >= len(pieces):
        return offset
    if (last-first+1)*piece < entry['size']:
        return offset
    index = first + offset // piece
    while index <= last and pieces[index] == 2:
        index += 1
    if index > last:
        return entry['size']
    # A file beginning in piece zero starts at zero only when it is the first file.
    slack = 0 if entry['aligned'] else piece - 1
    return max(offset, min(entry['size'], (index-first)*piece - slack))


def safe_open(root, path):
    """Walk each component relative to an open directory, refusing links and devices."""
    rel = Path(path).relative_to(root)
    if not rel.parts or '..' in rel.parts:
        raise OSError(errno.EACCES, 'Invalid media path')
    fd = os.open(root, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for part in rel.parts[:-1]:
            child = os.open(part, os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
        result = os.open(rel.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        if not stat.S_ISREG(os.fstat(result).st_mode):
            os.close(result)
            raise OSError(errno.EACCES, 'Regular media files only')
        return result
    finally:
        os.close(fd)


def verified_opening(fd, entry, pieces, extension):
    """Probe a seekable snapshot of the verified ranges, including an MP4 index at EOF."""
    token = '/'+secrets.token_urlsafe(24)
    class Probe(BaseHTTPRequestHandler):
        def setup(self):
            super().setup()
            self.connection.settimeout(3)

        def log_message(self, *_):
            pass

        def do_GET(self):
            if self.path != token:
                self.send_error(404)
                return
            match = re.fullmatch(r'bytes=(\d+)-(\d*)', self.headers.get('Range', 'bytes=0-'))
            if not match:
                self.send_error(416)
                return
            start = int(match[1])
            stop = min(entry['size'], int(match[2])+1 if match[2] else entry['size'])
            end = min(stop, verified_end(entry, start, pieces))
            if start >= end:
                self.send_error(416)
                return
            self.send_response(206)
            self.send_header('Accept-Ranges','bytes')
            self.send_header('Content-Range',f"bytes {start}-{end-1}/{entry['size']}")
            self.send_header('Content-Length',str(end-start))
            self.end_headers()
            try:
                while start < end:
                    chunk = os.pread(fd,min(256*1024,end-start),start)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    start += len(chunk)
            except (ConnectionError, TimeoutError):
                pass

    # No catalog-supplied URL goes to ffprobe. Force the demuxer and disable MOV external references.
    demux = {'.mkv':'matroska','.webm':'matroska','.mp4':'mov','.m4v':'mov','.ts':'mpegts','.avi':'avi'}[extension]
    with ThreadingHTTPServer(('127.0.0.1',0), Probe) as server:
        server.daemon_threads = False
        thread = threading.Thread(target=server.serve_forever,kwargs={'poll_interval':0.05},daemon=True)
        thread.start()
        try:
            result = subprocess.run([
                'ffprobe','-v','quiet','-f',demux,'-protocol_whitelist','http,tcp',
                *(['-enable_drefs','0'] if demux == 'mov' else []),
                '-select_streams','v:0','-read_intervals','%+22','-show_packets',
                '-show_entries','packet=pts_time,flags,pos,size','-of','json',
                f'http://127.0.0.1:{server.server_port}'+token,
            ],capture_output=True,timeout=12)
        finally:
            server.shutdown()
            thread.join()
    packets = json.loads(result.stdout or b'{}').get('packets', [])
    prefix = verified_end(entry, 0, pieces)
    pts = []
    for packet in packets:
        pos = int(packet.get('pos', '-1'))
        if pos < 0 or pos+int(packet['size']) > prefix:
            break
        if packet.get('pts_time') not in (None, 'N/A'):
            pts.append(float(packet['pts_time']))
    return bool(pts and 'K' in packets[0].get('flags','') and max(pts)-min(pts) >= 20)


class EarlyPlayback:
    def __init__(self, broker, db=None):
        self.b = broker
        self.Problem = broker.removal.Problem
        self.root = Path(broker.cfg['root'])
        self.library = self.root/'library'
        self.downloads = self.root/'downloads'
        self.db = db if db is not None else broker.db
        self.probes = {}
        self.admin = None
        self.playing = set()
        self.db.execute('CREATE TABLE IF NOT EXISTS play_pilot (choice TEXT PRIMARY KEY)')
        self.db.execute('CREATE TABLE IF NOT EXISTS play_files (alias TEXT PRIMARY KEY, choice TEXT NOT NULL, number INTEGER NOT NULL, entry TEXT NOT NULL, scope TEXT UNIQUE NOT NULL)')
        self.db.commit()

    def offered(self, user):
        return bool(self.b.cfg.get('earlyPlayback') or (self.b.cfg.get('earlyPlaybackPilot') and user.get('permissions', 0) & 2))

    def published(self):
        rows = self.db.execute("SELECT alias,entry FROM play_files JOIN choices ON choice=id WHERE state='submitted'")
        return {self.library/alias: json.loads(raw) for alias, raw in rows}

    def torrent(self, q, h):
        rows = q.call('/torrents/info?hashes='+h)
        return next((t for t in rows if t['hash'].lower() == h), None)

    def catalogue(self, ctx):
        movie = ctx['mediaType'] == 'movie'
        api = self.b.arr(ctx['mediaType'])
        record = api.call(('/movie/' if movie else '/series/')+str(ctx['arrId']))
        if record.get('tmdbId' if movie else 'tvdbId') != ctx['mediaId' if movie else 'tvdbId']:
            raise ValueError('Catalogue changed')
        base = self.library/('movies' if movie else 'tv')
        folder = Path(self.b.removal.safe_path(record['path'], str(base.relative_to(self.root))))
        return record, folder

    def prepare(self, token, data, number, q, tor, f, folder):
        ctx = data['context']
        ctx = data['context']
        scope = json.dumps([ctx['mediaType'], ctx['mediaId'], ctx.get('season'), number])
        if self.db.execute('SELECT 1 FROM play_files WHERE scope=?', (scope,)).fetchone():
            return False
        candidates = set()
        for directory in (tor.get('download_path'), tor.get('save_path')):
            if directory:
                path = Path(directory)/f['name']
                candidates.update([path, Path(str(path)+'.!qB')])
        matches = [p for p in candidates if p.is_relative_to(self.downloads) and '..' not in p.parts and p.is_file()]
        if len(matches) != 1:
            return False
        source = matches[0]
        fd = safe_open(self.downloads, source)
        h = tor['hash']
        try:
            st = os.fstat(fd)
            props = q.call('/torrents/properties?hash='+h)
            entry = dict(source=str(source), size=f['size'], pieces=f['piece_range'], pieceSize=props['piece_size'], mtime=st.st_mtime,
                         aligned=f['index'] == 0, inode=[st.st_dev, st.st_ino], hash=h, fileIndex=f['index'])
            pieces = q.call('/torrents/pieceStates?hash='+h)
            end = min(verified_end(entry, 0, pieces), st.st_size)
            tail = verified_end(entry, max(0, entry['size'] - entry['pieceSize']), pieces)
            snapshot = (st.st_ino, end, tail)
            key = (h, f['index'])
            if end < 65536 or self.probes.get(key) == snapshot:
                return False
            self.probes[key] = snapshot
            if not verified_opening(fd, entry, pieces, Path(f['name']).suffix.lower()):
                return False
        finally:
            os.close(fd)
        ext = Path(f['name']).suffix.lower()
        basename = folder.name
        if ctx['mediaType'] == 'tv':
            basename += f" - S{ctx['season']:02}E{number:02}"
        alias = str(folder.relative_to(self.library)/(basename+ext))
        if (self.library/alias).exists():
            return False
        if self.db.execute("SELECT 1 FROM choices WHERE id=? AND state='submitted'", (token,)).fetchone() is None:
            return False
        inserted = self.db.execute('INSERT OR IGNORE INTO play_files VALUES (?,?,?,?,?)',
                                   (alias, token, number, json.dumps(entry), scope)).rowcount
        self.db.commit()
        self.probes.pop(key, None)
        return bool(inserted)

    def status(self, user, headers, token, number, promote=False):
        _, state, data = self.b.get(token, user)
        ctx = data['context']
        if state not in ('pending', 'submitted'):
            raise self.Problem('This selection is no longer available.')
        if ctx['mediaType'] == 'movie':
            number = 0
        elif type(number) is not int or number not in {e['number'] for e in ctx['episodes']} or ctx.get('episode') not in (None, number):
            raise self.Problem('Choose an episode in this selection.', 400)
        jelly = self.b.activity.media.API(self.b.cfg['ports']['jellyfin'], headers={
            key: headers[key] for key in ('Authorization','X-Emby-Token') if headers.get(key)})
        account = jelly.call('/Users/Me')
        policy = account.get('Policy', {})
        views = jelly.call('/UserViews?userId='+account['Id']).get('Items', [])
        kind = 'movies' if ctx['mediaType'] == 'movie' else 'tvshows'
        if not policy.get('EnableMediaPlayback') or not any(view.get('CollectionType') == kind for view in views):
            raise self.Problem('Playback is unavailable for this library.', 403)
        if not self.b.cfg.get('earlyPlayback'):
            if not self.b.cfg.get('earlyPlaybackPilot') or not policy.get('IsAdministrator'):
                raise self.Problem('Early playback is currently in its administrator trial.', 403)
            if promote:
                self.db.execute('INSERT OR IGNORE INTO play_pilot VALUES (?)', (token,))
                self.db.commit()
        if state == 'pending':
            return {'phase': 'Waiting for approval.'}
        ready = self.b.activity.ready_items(user, headers, ctx, {})
        item = next((v for v in ready if v.get('episode') == number or ctx['mediaType'] == 'movie'), None)
        if item and (not promote or not self.db.execute(
                'SELECT 1 FROM play_files WHERE choice=? AND number=?', (token, number)).fetchone()):
            return {'itemId': item['id']}
        h = self.b.activity.download_id(data)
        if not h:
            return {'phase': 'Waiting for torrent metadata.'}
        q = self.b.removal.qbit(timeout=5)
        tor = self.torrent(q, h)
        if item and (not tor or tor['progress'] >= 1):
            return {'itemId': item['id']}
        if not tor or tor['category'] != ('movies' if ctx['mediaType'] == 'movie' else 'tv'):
            return {'phase': 'Waiting for the approved transfer or library import.'}
        if tor['state'] in STOPPED:
            return {'phase': 'Download is stopped. Check Download status.'}
        files = q.call('/torrents/files?hash='+h)
        f = media_files(files, ctx).get(number)
        if not f:
            if promote and tor['progress'] < 1:
                self.prioritize(q, tor, None)
            return {'phase': 'Waiting for an identifiable video file or normal import.'}
        if promote and tor['progress'] < 1:
            self.prioritize(q, tor, f)
        if item:
            return {'itemId': item['id']}
        return {'prioritized': promote, 'phase': 'Waiting for peers.' if tor['state'] == 'stalledDL' else 'Buffering and checking the Jellyfin library.'}

    @staticmethod
    def prioritize(q, tor, file):
        if tor['state'] in STOPPED:
            return
        h = tor['hash']
        active = Path('/run/media-early/viewers')
        occupied = any(p.name != h and time.time()-p.stat().st_mtime < 90 for p in active.glob('*'))
        if tor.get('priority', 0) > 1 and not occupied:
            q.call('/torrents/topPrio', {'hashes': h}, form=True)
        if file is None:
            return
        if not tor.get('seq_dl'):
            q.call('/torrents/toggleSequentialDownload', {'hashes': h}, form=True)
        if not tor.get('f_l_piece_prio'):
            q.call('/torrents/toggleFirstLastPiecePrio', {'hashes': h}, form=True)
        if file.get('priority') != 7:
            q.call('/torrents/filePrio', {'hash':h, 'id':file['index'], 'priority':7}, form=True)

    def prioritize_viewers(self, q, torrents):
        # Native clients press Jellyfin's stock Play button and never call the web broker.
        entries = {str(path): e for path, e in self.published().items()
                   if not e.get('imported') and e['hash'] in torrents and torrents[e['hash']]['progress'] < 1}
        if not entries:
            self.playing.clear()
            return
        if self.admin is None:
            self.admin = self.b.media_jellyfin_admin('early-sessions')
        try:
            sessions = self.admin.call('/Sessions')
        except RuntimeError:
            self.admin = None
            raise
        playing = set()
        for session in sessions:
            item = session.get('NowPlayingItem') or {}
            entry = entries.get(item.get('Path'))
            if not entry or session.get('PlayState', {}).get('IsPaused'):
                continue
            key = (entry['hash'], entry['fileIndex'])
            playing.add(key)
            if key not in self.playing:
                self.prioritize(q, torrents[key[0]], {'index':key[1]})
        self.playing = playing

    def reconcile(self):
        # The media worker has its own sqlite connection. Network waits never hold the release broker lock.
        self.db.execute("DELETE FROM play_files WHERE choice NOT IN (SELECT id FROM choices WHERE state='submitted')")
        self.db.commit()
        rows = self.db.execute("SELECT id,data FROM choices WHERE state='submitted' ORDER BY created DESC").fetchall()
        if not rows:
            return
        q, torrents = None, {}
        try:
            q = self.b.removal.qbit(timeout=5)
            torrents = {t['hash'].lower(): t for t in q.call('/torrents/info') if t.get('category') in ('movies','tv')}
        except (OSError, RuntimeError):
            pass  # Imported files can still be reconciled from the library manager.
        cache = {}
        changed = False
        for token, raw in rows:
            data = json.loads(raw)
            existing = {number: (alias, json.loads(entry)) for alias, number, entry in
                        self.db.execute('SELECT alias,number,entry FROM play_files WHERE choice=?', (token,))}
            try:
                changed |= self.reconcile_selection(token, data, existing, q, torrents, cache)
            except (OSError, ValueError, KeyError, RuntimeError, subprocess.TimeoutExpired, self.Problem):
                # Import, replacement and removal can race any metadata read. Retry this selection.
                continue
        if changed:
            self.b.media_jellyfin_admin().call('/Library/Refresh', method='POST')
        if q and torrents:
            self.prioritize_viewers(q, torrents)

    def reconcile_selection(self, token, data, existing, q, torrents, cache):
        ctx = data['context']
        movie = ctx['mediaType'] == 'movie'
        enrolled = self.b.cfg.get('earlyPlayback') or (self.b.cfg.get('earlyPlaybackPilot') and
            self.db.execute('SELECT 1 FROM play_pilot WHERE choice=?', (token,)).fetchone())
        unfinished = enrolled and any(t['progress'] < 1 for t in torrents.values())
        missing = {n for n, (_, e) in existing.items() if not e.get('imported') or not Path(e['imported']).is_file()}
        if not missing and not unfinished:
            return False
        h = self.b.activity.download_id(data, cache) if torrents else None
        tor = torrents.get(h)
        if not missing and (not tor or tor['progress'] >= 1):
            return False
        record, folder = self.catalogue(ctx)
        api = self.b.arr(ctx['mediaType'])
        if movie:
            movie_file = record.get('movieFile') or {}
            if record.get('movieFileId') and not movie_file.get('path'):
                movie_file = api.call('/moviefile/'+str(record['movieFileId']))
            official = {0: movie_file.get('path')}
        else:
            episodes = api.call('/episode?seriesId='+str(ctx['arrId']))
            file_paths = {f['id']: f.get('path') for f in api.call('/episodefile?seriesId='+str(ctx['arrId']))}
            official = {e['episodeNumber']: file_paths.get(e.get('episodeFileId')) for e in episodes if e['seasonNumber'] == ctx['season']}
        changed = False
        for n in missing:
            final = official.get(n)
            if final and Path(final).is_relative_to(folder) and Path(final).resolve() == Path(final) and Path(final).is_file():
                alias, entry = existing[n]
                entry['imported'] = final
                self.db.execute('UPDATE play_files SET entry=? WHERE alias=? AND choice=?', (json.dumps(entry), alias, token))
                self.db.commit()
                changed = True
        if not unfinished or not tor or tor['progress'] >= 1 or tor['state'] in STOPPED or tor['category'] != ('movies' if movie else 'tv'):
            return changed
        files = q.call('/torrents/files?hash='+h)
        for number, f in media_files(files, ctx).items():
            if number not in existing and not official.get(number):
                changed |= self.prepare(token, data, number, q, tor, f, folder)
        return changed

    def run(self):
        worker = EarlyPlayback(self.b, sqlite3.connect(Path(self.b.cfg['stateDir'])/'releases.sqlite'))
        while True:
            try:
                worker.reconcile()
            except Exception as error:
                print('Early playback refresh unavailable:', type(error).__name__, flush=True)
            time.sleep(8)
