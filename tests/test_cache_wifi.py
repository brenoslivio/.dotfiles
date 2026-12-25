import io
import json
import os
from pathlib import Path
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import cache_receive as receiver
import nix_cache as cache
import trusted_wifi as wifi


def profile(uuid, ssid, auth, **enterprise):
    return {section: {k: {"data": v} for k, v in options.items()} for section, options in {
        "connection": {"uuid": uuid},
        "802-11-wireless": {"ssid": list(ssid)},
        "802-11-wireless-security": {"key-mgmt": auth},
        "802-1x": enterprise,
    }.items()}


class Network(unittest.TestCase):
    def test_personal(self):
        home = "76c5e695-c2d8-4618-915d-d8e89f1a925c"
        self.assertTrue(wifi.trusted(profile(home, b"inter_web", "wpa-psk")))
        self.assertFalse(wifi.trusted(profile(home, b"inter_web2.4", "wpa-psk")))
        self.assertFalse(wifi.trusted(profile("fake", b"inter_web", "wpa-psk")))
        self.assertFalse(wifi.trusted(profile(home, b"inter_web", "none")))

    def test_campus(self):
        campus = profile("6437c97e-6ba2-4d9b-a0eb-49306f05bfdd", b"eduroam", "wpa-eap",
                         **{"eap": ["ttls"], "domain-suffix-match": "semfio.usp.br",
                            "ca-cert": list(b"file:///etc/ssl/certs/ca-bundle.crt\0")})
        self.assertTrue(wifi.trusted(campus))
        for key in campus["802-1x"]:
            with patch.dict(campus["802-1x"], {key: {"data": "wrong"}}):
                self.assertFalse(wifi.trusted(campus))

    def test_nm_unavailable(self):
        with patch.object(wifi, "allowed", side_effect=ValueError), patch("builtins.open", unittest.mock.mock_open()), \
                patch("fcntl.flock"), patch("subprocess.run") as nft:
            wifi.main()
            self.assertEqual(nft.call_args.kwargs["input"], "flush set inet nixos-fw ahimsa_lan\n")


class Caching(unittest.TestCase):
    @staticmethod
    def archive(payload):
        file = io.BytesIO()
        with tarfile.open(fileobj=file, mode="w|") as tar:
            item = tarfile.TarInfo("a" * 32 + ".narinfo")
            item.size = len(payload)
            tar.addfile(item, io.BytesIO(payload))
        return file.getvalue()

    def test_unpack_each_tar_record_alignment(self):
        # With 18 data blocks the first end marker finishes a record and
        # the second marker starts a whole new record of zeroes.
        for blocks in range(1, tarfile.RECORDSIZE // tarfile.BLOCKSIZE + 1):
            with self.subTest(blocks=blocks), tempfile.TemporaryDirectory() as d:
                payload = b"x" * (blocks * tarfile.BLOCKSIZE - 1)
                cache.unpack(io.BytesIO(self.archive(payload)), Path(d))
                self.assertEqual((Path(d) / ("a" * 32 + ".narinfo")).read_bytes(), payload)

    def test_unpack_rejects_corrupt_end_markers_and_trailing_data(self):
        data = self.archive(b"x")
        for pos in (2 * tarfile.BLOCKSIZE, 3 * tarfile.BLOCKSIZE, len(data) - 1):
            with self.subTest(pos=pos), tempfile.TemporaryDirectory() as d:
                with self.assertRaises(ValueError):
                    cache.unpack(io.BytesIO(data[:pos] + b"x" + data[pos + 1:]), Path(d))
        for invalid in (data[:-1], data + b"x", data + bytes(tarfile.RECORDSIZE), data + data):
            with self.subTest(size=len(invalid)), tempfile.TemporaryDirectory() as d:
                with self.assertRaises(ValueError):
                    cache.unpack(io.BytesIO(invalid), Path(d))

    def test_fork_and_wrong_revision(self):
        pr = dict(merged_at="today", merge_commit_sha="abc", base={"ref": "main"},
                  head={"repo": {"full_name": cache.update.REPOSITORY}}, user={"id": 26483295})
        self.assertTrue(cache.eligible(pr, "abc"))
        self.assertFalse(cache.eligible(pr, "xyz"))
        pr["head"]["repo"]["full_name"] = "fork/repo"
        self.assertFalse(cache.eligible(pr, "abc"))

    def test_traversal(self):
        with tempfile.TemporaryDirectory() as d:
            file = io.BytesIO()
            with tarfile.open(fileobj=file, mode="w") as tar:
                item = tarfile.TarInfo("../bad")
                item.size = 1
                tar.addfile(item, io.BytesIO(b"x"))
            file.seek(0)
            with self.assertRaises(ValueError):
                cache.unpack(file, Path(d))

    @patch.object(receiver, "RESERVE", 0)
    def test_evict_shared_archive(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            public = root / "public"
            (public / "nar").mkdir(parents=True)
            archive = "nar/" + "a" * 52 + ".nar.zst"
            (public / archive).write_bytes(b"data")
            os.utime(public / archive, (1, 1))
            for label in "ab":
                (public / (label * 32 + ".narinfo")).write_text(f"URL: {archive}\n")
            size = sum(p.stat().st_blocks * 512 for p in public.rglob("*") if p.is_file())
            new = "c" * 32 + ".narinfo"
            with patch.object(receiver, "LIMIT", size):
                receiver.receive(root, io.BytesIO(json.dumps({new: 1}).encode() + b"\nx"), io.StringIO())
            self.assertEqual([p for p in public.rglob("*") if p.is_file()], [public / new])

    @patch.object(receiver, "RESERVE", 0)
    def test_atomic_dedup_and_limits(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            public = root / "public"
            (public / "nar").mkdir(parents=True)
            name = "a" * 32 + ".narinfo"

            def receive(files, data=b""):
                reply = io.StringIO()
                receiver.receive(root, io.BytesIO(json.dumps(files).encode() + b"\n" + data), reply)
                return json.loads(reply.getvalue())

            self.assertEqual(receive({name: 3}, b"abc"), [name])
            self.assertEqual(receive({name: 3}), [])
            for invalid in [{name: 4}, {"../bad": 3}, {name: receiver.LIMIT + 1}]:
                with self.assertRaises(ValueError):
                    receive(invalid)
            self.assertEqual((public / name).read_bytes(), b"abc")
            with patch.object(receiver, "RESERVE", 2**62):
                with self.assertRaises(ValueError):
                    receive({name: 4}, b"more")
