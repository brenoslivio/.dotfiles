from email.message import Message
import importlib.util
import io
import json
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

ROOT = Path(__file__).resolve().parents[1]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


with patch.dict(sys.modules, media_stack=load("media_stack", "media-stack.py")):
    feed = load("public_playback", "public_playback.py")

OWNER, VIEWER, TRACK, MOVIE, EPISODE, SHORT = [UUID(int=n).hex for n in range(1, 7)]
FIRST = datetime(2026, 12, 1, 3, tzinfo=timezone.utc)
NOW = datetime(2027, 1, 4, tzinfo=timezone.utc)


class PublicPlaybackTest(unittest.TestCase):
    def test_restore_filter_and_aggregate(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "original.db"
            copy = Path(tmp) / "restored.db"
            with sqlite3.connect(src) as db, sqlite3.connect(copy) as restore:
                db.execute("create table PlaybackActivity(DateCreated, UserId, ItemId, ItemType, PlayDuration)")
                data = [
                    ("2027-01-01 01:30:00Z", OWNER, TRACK, "Audio", 60),  # Dec 31 in São Paulo
                    ("2027-01-01 04:00:00Z", OWNER, TRACK, "Audio", 31),
                    ("2027-01-01 12:00:00", OWNER, TRACK, "Audio", 8),
                    ("2027-01-02 12:00:00", OWNER, SHORT, "Audio", 16),
                    ("2027-01-02 22:00:00", OWNER, MOVIE, "Movie", 3700),
                    ("2027-01-03 12:00:00", OWNER, MOVIE, "Movie", 800),
                    ("2027-01-03 13:00:00", OWNER, EPISODE, "Episode", 1200),
                    ("2027-01-03 15:00:00", VIEWER, TRACK, "Audio", 8000),
                    ("2027-01-03 16:00:00", OWNER, TRACK, "Audio", 0),
                ]
                db.executemany("insert into PlaybackActivity values(?,?,?,?,?)", data)
                db.commit()
                db.backup(restore)
            cache = {TRACK: {"runtime": 90, "title": "Duet", "artists": {"A": "Alice", "B": "Bob"},
                             "albumId": "x", "album": "First", "albumArtist": "Alice"},
                     SHORT: {"runtime": 17, "title": "Intro", "artists": {"A": "Alice"}},
                     EPISODE: {"title": "One", "show": "Series", "showId": "s"}}
            def report(path):
                return feed.reports(feed.history(path, OWNER), cache, FIRST, NOW)
            original = report(src)
            self.assertEqual(original, report(copy))
            self.assertEqual(original, report(src))
            music = original["2027.json"]["music"]
            self.assertEqual((music["plays"], music["seconds"], music["uniqueTracks"]), (2, 55, 2))
            self.assertEqual((music["daysListened"], music["longestListeningStreakDays"]), (2, 2))
            self.assertEqual(music["monthlySeconds"], [55] + [None] * 11)
            self.assertEqual([r["seconds"] for r in music["topArtistsByTime"]], [55, 39])
            self.assertEqual(original["2026.json"]["music"]["monthlySeconds"], [None] * 11 + [60])
            movies = original["2027.json"]["movies"]
            self.assertEqual((movies["sessions"], movies["uniqueMovies"], movies["seconds"]), (2, 1, 4500))
            self.assertEqual(movies["itemsMissingMetadata"], 1)
            self.assertEqual(original["index.json"]["series"]["topShowsByTime"][0]["uniqueEpisodes"], 1)

    def test_week_rolls_over_at_sao_paulo_midnight(self):
        def row(utc, kind, seconds):
            return datetime.fromisoformat(utc).astimezone(feed.ZONE), TRACK, kind, seconds

        rows = [row("2026-12-27T12:00:00Z", "Audio", 75),
                row("2027-01-04T02:59:59Z", "Audio", 61),
                row("2027-01-04T03:00:00Z", "Episode", 125),
                row("2027-01-04T03:01:00Z", "Movie", 58)]
        def week(utc):
            return feed.reports(rows, {}, FIRST, datetime.fromisoformat(utc))["index.json"]["thisWeek"]

        self.assertEqual(week("2027-01-04T02:59:59Z"),
                         {"start": "2026-12-28", "end": "2027-01-03",
                          "seconds": {"music": 61, "movies": 0, "series": 0}})
        self.assertEqual(week("2027-01-04T03:01:00Z"),
                         {"start": "2027-01-04", "end": "2027-01-10",
                          "seconds": {"music": 0, "movies": 58, "series": 125}})
        self.assertEqual(week("2027-01-11T03:00:00Z")["seconds"], {"music": 0, "movies": 0, "series": 0})

    def test_recent_is_user_scoped_and_allowlisted(self):
        class API:
            def call(self, path):
                if path == "/Sessions":
                    return [
                        {"UserId": VIEWER, "NowPlayingItem": {"Type":"Movie","Name":"Private"}},
                        {"UserId": OWNER, "PlayState": {"IsPaused":True}, "LastActivityDate": NOW.isoformat(),
                         "NowPlayingItem":{"Type":"Audio","Name":"Duet","Artists":["Alice"],"Path":"/secret"}},
                    ]
                if f"UserId={OWNER}" not in path:
                    raise AssertionError("Missing owner filter")
                return {"Items":[{"Name":"Earlier song","Type":"Audio",
                                  "UserData":{"LastPlayedDate":NOW.isoformat()}}]}
        result = feed.recent(API(), OWNER, NOW)
        self.assertEqual(result["nowPlaying"]["state"], "paused")
        self.assertEqual(result["lastPlayedSong"]["title"], "Earlier song")
        for private in [OWNER, VIEWER, "Private", "/secret"]:
            self.assertNotIn(private, json.dumps(result))

    def test_partial_watch_survives_pause_resume_and_stop(self):
        newest = {"Name": "Third Stage Finish Line", "Type": "Episode", "SeriesName": "JoJo",
                  "UserData": {"Played": False, "LastPlayedDate": NOW.isoformat(), "PlaybackPositionTicks": 1000}}
        older = {"Name": "Brother's Keeper", "Type": "Episode", "SeriesName": "Supernatural",
                 "UserData": {"Played": True, "LastPlayedDate": FIRST.isoformat()}}
        movie = {"Name": "Earlier movie", "Type": "Movie", "UserData": {"LastPlayedDate": FIRST.isoformat()}}
        sessions = []

        def call(path):
            if path == "/Sessions":
                return sessions
            query = parse_qs(urlsplit(path).query)
            self.assertEqual(query["UserId"], [OWNER])
            self.assertEqual((query["SortBy"], query["SortOrder"]), (["DatePlayed"], ["Descending"]))
            if query["IncludeItemTypes"] == ["Episode"]:
                return {"Items": [older if query.get("Filters") == ["IsPlayed"] else newest]}
            if query["IncludeItemTypes"] == ["Movie"]:
                return {"Items": [movie]}
            return {"Items": [{"Name": "Never played", "Type": "Audio", "UserData": {}}]}

        api = Mock()
        api.call.side_effect = call
        for state in ("playing", "paused", "playing", "stopped"):
            with self.subTest(state=state):
                sessions = [] if state == "stopped" else [
                    {"UserId": OWNER, "NowPlayingItem": newest, "LastActivityDate": NOW.isoformat(),
                     "PlayState": {"IsPaused": state == "paused"}}]
                result = feed.recent(api, OWNER, NOW)
                if state == "stopped":
                    self.assertIsNone(result["nowPlaying"])
                else:
                    self.assertEqual((result["nowPlaying"]["show"], result["nowPlaying"]["state"]), ("JoJo", state))
                episode = result["lastPlayedEpisode"]
                self.assertEqual((episode["show"], episode["playedAt"]), ("JoJo", feed.stamp(NOW)))
                self.assertTrue(episode["inProgress"])
                self.assertFalse(result["lastPlayedMovie"]["inProgress"])
                self.assertIsNone(result["lastPlayedSong"])

    def test_art_for_all_recent_media_and_missing_poster(self):
        ids = {"Audio": TRACK, "Movie": MOVIE, "Episode": EPISODE}
        album, show = UUID(int=21).hex, UUID(int=22).hex
        class API:
            base = "http://127.0.0.1:8096"
            headers = {}
            opener = Mock()
            def call(self, path):
                if path == "/Sessions":
                    return []
                typ = next(t for t in ids if "IncludeItemTypes="+t in path)
                return {"Items": [{"Type": typ, "Id": ids[typ], "Name": typ, "ImageTags": {"Primary": "v1"},
                                   "SeriesId": show, "SeriesPrimaryImageTag": "poster",
                                   "AlbumId": album, "AlbumPrimaryImageTag": "album",
                                   "UserData": {"LastPlayedDate": NOW.isoformat()}}]}
        seen = []
        def fetch(request, timeout):
            seen.append(request.full_url.split("/Items/")[1].split("/")[0])
            stream = io.BytesIO(b"\xff\xd8\xffimage\xff\xd9")
            stream.headers = Message()
            stream.headers["Content-Type"] = "image/jpeg"
            return stream
        api = API()
        api.opener.open.side_effect = fetch
        with tempfile.TemporaryDirectory() as tmp, patch.object(feed, "PUBLIC", Path(tmp)), patch.dict(
                feed.os.environ, PUBLIC_MEDIA_ORIGIN="https://media.example"):
            value = feed.recent(api, OWNER, NOW)
            self.assertEqual(seen, [album, MOVIE, show])
            for key in ("lastPlayedSong", "lastPlayedMovie", "lastPlayedEpisode"):
                url = value[key]["coverArtUrl"]
                self.assertRegex(url, r"^https://media[.]example/art/[0-9a-f]{64}[.]jpg$")
                self.assertTrue((Path(tmp)/"art"/url.rsplit("/", 1)[1]).is_file())
            self.assertEqual(feed.recent(api, OWNER, NOW), value)
            self.assertEqual(len(seen), 3)
            api.opener.open.side_effect = TimeoutError()
            self.assertIsNone(feed.cover_art(api, {"Type": "Movie", "Id": SHORT}))

    def test_failed_publish_preserves_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(feed, "PUBLIC", Path(tmp)):
            feed.publish({"index.json":{"value":1}, "2027.json":{"value":1}})
            with self.assertRaises(ValueError):
                feed.publish({"index.json":{"value":2}, "2027.json":{"value":float("nan")}})
            self.assertEqual(feed.saved(Path(tmp)/"reports/index.json", {}), {"value":1})
            self.assertEqual(feed.saved(Path(tmp)/"reports/2027.json", {}), {"value":1})


if __name__ == "__main__":
    unittest.main()
