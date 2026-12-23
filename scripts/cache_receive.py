"""Forced SSH command. Receive a bounded batch, publish data before metadata."""
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile

GIB = 1024**3
LIMIT, RESERVE = 20 * GIB, 10 * GIB
NAME = re.compile(r"(?:[0-9a-z]{32}\.narinfo|nar/[0-9a-z]{52}\.nar\.zst)")


def receive(root, source, reply):
    with (root / "lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        public = root / "public"
        for stale in root.glob("incoming-*"):
            shutil.rmtree(stale)
        batch = json.loads(source.readline(2**20))
        if not isinstance(batch, dict) or not batch or len(batch) > 8000:
            raise ValueError("Invalid batch")
        for name, size in batch.items():
            if not NAME.fullmatch(name) or type(size) is not int or not 0 < size <= LIMIT:
                raise ValueError("Invalid file")
        files = {str(p.relative_to(public)): p.stat() for p in public.glob("**/*")
                 if p.is_file() and NAME.fullmatch(str(p.relative_to(public)))}
        missing = [n for n in batch if n not in files or files[n].st_size != batch[n]]
        required = sum((batch[n] + 4095) // 4096 * 4096 for n in missing)
        used = sum(s.st_blocks * 512 for s in files.values())
        if required > LIMIT or required + sum(files[n].st_blocks * 512 for n in batch if n in files) > LIMIT:
            raise ValueError("Batch exceeds capacity")
        # Leave spare room for directory blocks and concurrent media writes.
        def fits():
            return used + required <= LIMIT and shutil.disk_usage(root).free >= RESERVE + required
        # A NAR can serve several store paths. Withdraw all of its metadata
        # first so clients never get a positive cache hit for an evicted file.
        references = {}
        if not fits():
            for name in files:
                if name.endswith(".narinfo") and name not in batch:
                    with (public / name).open("rb") as meta:
                        for line in meta.read(8192).splitlines():
                            if line.startswith(b"URL: "):
                                references.setdefault(os.fsdecode(line[5:]), []).append(name)
                                break
        removed = set()
        for name in sorted(files, key=lambda n: files[n].st_mtime_ns):
            if fits():
                break
            if name not in batch:
                for expired in [*references.get(name, []), name]:
                    if expired not in removed:
                        (public / expired).unlink()
                        used -= files[expired].st_blocks * 512
                        removed.add(expired)
        if not fits():
            raise ValueError("Insufficient free space")
        print(json.dumps(missing), file=reply, flush=True)
        with tempfile.TemporaryDirectory(dir=root, prefix="incoming-") as tmp:
            stage = Path(tmp)
            (stage / "nar").mkdir()
            for name in missing:
                with (stage / name).open("xb") as out:
                    left = batch[name]
                    while left:
                        data = source.read(min(1024**2, left))
                        if not data or shutil.disk_usage(root).free < RESERVE + len(data):
                            raise ValueError("Interrupted upload or low disk space")
                        out.write(data)
                        left -= len(data)
            for name in sorted(batch, key=lambda n: n.endswith(".narinfo")):
                if name in missing:
                    (stage / name).replace(public / name)
                (public / name).touch()


if __name__ == "__main__":
    os.umask(0o027)
    receive(Path("/var/lib/nix-cache"), sys.stdin.buffer, sys.stdout)
