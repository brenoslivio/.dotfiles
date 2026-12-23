"""Publish allowlisted Jellyfin playback data for one pinned account."""
import argparse
from collections import defaultdict
from datetime import datetime, timedelta, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import Request
from uuid import UUID
from zoneinfo import ZoneInfo

import media_stack as media

ZONE = ZoneInfo("America/Sao_Paulo")
PRIVATE = Path("/var/lib/jellyfin/data/public-feeds")
PUBLIC = Path("/var/lib/jellyfin-public")
REPORT_DB = PRIVATE.parent / "playback_reporting.db"
KINDS = {"Audio": "music", "Movie": "movies", "Episode": "series"}
UTC = timezone.utc


def stamp(dt):
    return dt.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def timestamp(value, naive_zone=UTC):
    dt = datetime.fromisoformat(value)
    return dt if dt.tzinfo else dt.replace(tzinfo=naive_zone)


def saved(path, default):
    return json.loads(path.read_text()) if path.exists() else default


def guid(value):
    return UUID(value).hex


def connection(owner, port):
    """Pin the account on first use; refresh only an expired device token."""
    PRIVATE.mkdir(mode=0o700, exist_ok=True)
    with (PRIVATE / "auth.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        path = PRIVATE / "account.json"
        previous = saved(path, {})
        header = 'MediaBrowser Client="Public feeds", Device="Exporter", DeviceId="jellyfin-public-feeds", Version="1"'
        api = media.API(port, headers={"Authorization": header})
        user = None
        if previous:
            api.headers["Authorization"] = header + ', Token="' + previous["token"] + '"'
            try:
                user = api.call("/Users/Me")
            except media.APIError as e:
                if e.status != 401:
                    raise
        if user is None:
            api.headers["Authorization"] = header
            login = json.loads((Path(os.environ["CREDENTIALS_DIRECTORY"]) / "login").read_text())
            if login["Username"] != owner:
                raise ValueError("Export account differs from configured login")
            result = api.call("/Users/AuthenticateByName", login)
            user, token = result["User"], result["AccessToken"]
            api.headers["Authorization"] = header + ', Token="' + token + '"'
        else:
            token = previous["token"]
        user_id = guid(user["Id"])
        if user["Name"] != owner or previous.get("user", user_id) != user_id:
            raise ValueError("Export account identity changed")
        if previous != {"user": user_id, "token": token}:
            media.write_json(path, {"user": user_id, "token": token})
    return api, user_id


def metadata(item):
    """Only these fields may flow from Jellyfin into the aggregation cache."""
    title = item.get("Name") or "Unknown title"
    info = {"title": title, "runtime": (item.get("RunTimeTicks") or 0) / 10_000_000}
    if item["Type"] == "Audio":
        artists = {a.get("Id") or a["Name"]: a["Name"] for a in item.get("ArtistItems") or [] if a.get("Name")}
        if not artists:
            artists = {name: name for name in item.get("Artists") or [] if name}
        info.update(artists=artists, album=item.get("Album"), albumId=item.get("AlbumId"),
                    albumArtist=item.get("AlbumArtist"))
    elif item["Type"] == "Episode":
        info.update(show=item.get("SeriesName"), showId=item.get("SeriesId"),
                    season=item.get("ParentIndexNumber"), episode=item.get("IndexNumber"))
    elif item["Type"] == "Movie":
        info["year"] = item.get("ProductionYear")
    return info


def cover_art(api, item):
    """Copy only a thumbnail belonging to an item in the public recent feed."""
    primary = (item.get("Id"), (item.get("ImageTags") or {}).get("Primary"))
    candidates = []
    if item["Type"] == "Audio":
        candidates.append((item.get("AlbumId"), item.get("AlbumPrimaryImageTag")))
    elif item["Type"] == "Episode":
        candidates.append((item.get("SeriesId"), item.get("SeriesPrimaryImageTag")))
    candidates.append(primary)
    directory = PUBLIC / "art"
    for identifier, tag in candidates:
        if not identifier:
            continue
        identifier = guid(identifier)
        # Jellyfin changes the image tag when the source artwork changes.
        name = hashlib.sha256(f"{identifier}:{tag}:v1".encode()).hexdigest() if tag else None
        if name and (directory / (name + ".jpg")).is_file():
            (directory / (name + ".jpg")).touch()
        else:
            request = Request(f"{api.base}/Items/{identifier}/Images/Primary?"
                              "format=Jpg&maxWidth=384&maxHeight=576&quality=85", headers=api.headers)
            try:
                with api.opener.open(request, timeout=4) as response:
                    data = response.read(2_000_001)
                    if response.headers.get_content_type() != "image/jpeg" or len(data) > 2_000_000:
                        continue
            except (URLError, TimeoutError):
                continue
            if not data.startswith(b"\xff\xd8\xff") or not data.endswith(b"\xff\xd9"):
                continue
            name = name or hashlib.sha256(data).hexdigest()
            # The exporter runs with UMask=0077. Grant the static server traversal.
            directory.mkdir(exist_ok=True)
            directory.chmod(0o755)
            with tempfile.NamedTemporaryFile(dir=directory, delete=False) as image:
                tmp = Path(image.name)
                try:
                    image.write(data)
                    image.flush()
                    tmp.chmod(0o644)
                    os.replace(tmp, directory / (name + ".jpg"))
                finally:
                    tmp.unlink(missing_ok=True)
        return f"{os.environ['PUBLIC_MEDIA_ORIGIN']}/art/{name}.jpg"
    return None


def public_item(api, item):
    info = metadata(item)
    result = {"type": KINDS[item["Type"]], "title": info["title"], "coverArtUrl": cover_art(api, item)}
    for key in ("album", "albumArtist", "year", "show", "season", "episode"):
        if info.get(key) is not None:
            result[key] = info[key]
    if "artists" in info:
        result["artists"] = list(info["artists"].values())
    return result


def recent(api, user, now):
    sessions = api.call("/Sessions")
    own = [s for s in sessions if (s.get("UserId") or "").replace("-", "").lower() == user
           and (s.get("NowPlayingItem") or {}).get("Type") in KINDS]
    own.sort(key=lambda s: (bool((s.get("PlayState") or {}).get("IsPaused")),
                            -timestamp(s.get("LastPlaybackCheckIn") or s["LastActivityDate"]).timestamp()))
    playing = None
    if own:
        s = own[0]
        playing = public_item(api, s["NowPlayingItem"])
        playing["state"] = "paused" if (s.get("PlayState") or {}).get("IsPaused") else "playing"
    last = {}
    for typ, key in [("Audio", "lastPlayedSong"), ("Movie", "lastPlayedMovie"), ("Episode", "lastPlayedEpisode")]:
        query = urlencode(dict(UserId=user, IncludeItemTypes=typ, Recursive="true",
                               SortBy="DatePlayed", SortOrder="Descending", Limit=1, EnableUserData="true"))
        items = api.call("/Items?" + query)["Items"]
        entry = None
        if items and items[0]["Type"] == typ and items[0].get("UserData", {}).get("LastPlayedDate"):
            entry = public_item(api, items[0])
            user_data = items[0]["UserData"]
            entry["playedAt"] = stamp(timestamp(user_data["LastPlayedDate"]))
            if typ in ("Movie", "Episode"):
                entry["inProgress"] = (user_data.get("PlaybackPositionTicks") or 0) > 0
        last[key] = entry
    return {"schemaVersion": 1, "updatedAt": stamp(now), "validUntil": stamp(now + timedelta(seconds=90)),
            "nowPlaying": playing, **last}


def history(dbpath, user):
    with sqlite3.connect(dbpath.as_uri() + "?mode=ro", uri=True, timeout=5) as db:
        rows = db.execute("""SELECT DateCreated, ItemId, ItemType, PlayDuration FROM PlaybackActivity
            WHERE lower(replace(UserId,'-','')) = ? AND ItemType IN ('Audio','Movie','Episode')
            AND PlayDuration > 0 ORDER BY DateCreated, rowid""", (user,)).fetchall()
    return [(timestamp(dt, ZONE).astimezone(ZONE), guid(i), kind, int(seconds)) for dt, i, kind, seconds in rows]


def populate_cache(api, user, rows, cache):
    ids = sorted({i for _, i, _, _ in rows} - cache.keys())
    for start in range(0, len(ids), 100):
        batch = ids[start:start + 100]
        query = urlencode(dict(UserId=user, Ids=",".join(batch), Recursive="true", Fields="ParentId",
                               EnableImages="false", EnableUserData="false", Limit=len(batch)))
        for item in api.call("/Items?" + query)["Items"]:
            key = guid(item["Id"])
            if key in batch and item.get("Type") in KINDS:
                cache[key] = metadata(item)


def rank(groups, sort_by):
    ordered = sorted(groups.items(), key=lambda pair: (-pair[1][sort_by],
                     -pair[1]["seconds" if sort_by == "plays" else "plays"], pair[0]))
    return [dict(rank=index, **entry) for index, (_, entry) in
            enumerate((p for p in ordered if p[1][sort_by] > 0), 1) if index <= 20]


def summarize(rows, cache, kind, year=None, first=None, today=None):
    groups = defaultdict(dict)
    total = plays = 0
    months = defaultdict(int)
    days = set()
    distinct = set()
    episode_counts = defaultdict(set)

    def credit(group, key, fields, seconds, count):
        entry = groups[group].setdefault(key, dict(**fields, seconds=0, plays=0))
        entry["seconds"] += seconds
        entry["plays"] += count

    for dt, item, media_type, seconds in rows:
        if KINDS[media_type] != kind:
            continue
        info = cache.get(item, {})
        runtime = info.get("runtime") or 0
        threshold = max(1, runtime - 1) if 0 < runtime < 30 else 30
        count = int(seconds >= threshold) if kind == "music" else 1
        plays += count
        total += seconds
        days.add(dt.date())
        months[dt.month] += seconds
        distinct.add(item)
        if not info:
            continue
        title = info["title"]
        if kind == "music":
            artists = info.get("artists", {})
            credit("Tracks", item, {"title": title, "artists": list(artists.values()), "album": info.get("album")}, seconds, count)
            for key, name in artists.items():
                credit("Artists", key, {"artist": name}, seconds, count)
            if info.get("album"):
                key = info.get("albumId") or json.dumps([info.get("albumArtist"), info["album"]])
                credit("Albums", key, {"album": info["album"], "albumArtist": info.get("albumArtist")}, seconds, count)
        elif kind == "movies":
            credit("Movies", item, {"title": title, "year": info.get("year")}, seconds, count)
        elif info.get("show"):
            key = info.get("showId") or info["show"]
            credit("Shows", key, {"show": info["show"]}, seconds, count)
            episode_counts[key].add(item)

    result = {"plays" if kind == "music" else "sessions": plays, "seconds": total,
              "minutesListened" if kind == "music" else "minutesWatched": total // 60}
    group_names = {"music": ["Tracks", "Artists", "Albums"], "movies": ["Movies"], "series": ["Shows"]}[kind]
    for group in group_names:
        if group == "Shows":
            for key, entry in groups[group].items():
                entry["uniqueEpisodes"] = len(episode_counts[key])
        result["unique" + group] = len(distinct) if group in ("Tracks", "Movies") else len(groups[group])
        for metric, suffix in [("seconds", "Time"), ("plays", "Plays" if kind == "music" else "Sessions")]:
            result["top" + group + "By" + suffix] = rank(groups[group], metric)
    if kind == "series":
        result["uniqueEpisodes"] = len(distinct)
    result["itemsMissingMetadata"] = len(distinct - cache.keys())
    if year is not None:
        result["monthlySeconds"] = [months[m] if (first.year, first.month) <= (year, m) <= (today.year, today.month)
                                    else None for m in range(1, 13)]
        if kind == "music":
            streak = longest = 0
            previous = None
            for day in sorted(days):
                streak = streak + 1 if previous and day - previous == timedelta(days=1) else 1
                longest = max(longest, streak)
                previous = day
            result.update(daysListened=len(days), longestListeningStreakDays=longest,
                          busiestMonth=max(sorted(months), key=months.get) if total else None)
    return result


def reports(rows, cache, first, now):
    base = {"schemaVersion": 1, "timezone": ZONE.key, "trackingSince": stamp(first), "updatedAt": stamp(now)}
    today = now.astimezone(ZONE).date()
    first_day = first.astimezone(ZONE).date()
    rows = [r for r in rows if first <= r[0] <= now]
    result = {}
    for year in range(first_day.year, today.year + 1):
        subset = [r for r in rows if r[0].year == year]
        result[f"{year}.json"] = {**base, "year": year, "inProgress": year == today.year,
            "partialStart": first.astimezone(ZONE) > datetime(year, 1, 1, tzinfo=ZONE),
            **{kind: summarize(subset, cache, kind, year, first_day, today) for kind in KINDS.values()}}
    week_start = today - timedelta(days=today.weekday())
    week_seconds = dict.fromkeys(KINDS.values(), 0)
    for started, _, item_type, seconds in rows:
        if started.astimezone(ZONE).date() >= week_start:
            week_seconds[KINDS[item_type]] += seconds
    result["index.json"] = {**base, "years": ["/stats/" + key for key in result],
                            "thisWeek": {"start": week_start.isoformat(),
                                         "end": (week_start + timedelta(days=6)).isoformat(),
                                         "seconds": week_seconds},
                            **{kind: summarize(rows, cache, kind) for kind in KINDS.values()}}
    return result


def publish(files):
    stage = Path(tempfile.mkdtemp(prefix="snapshot-", dir=PUBLIC))
    try:
        for name, value in files.items():
            media.atomic(stage / name, json.dumps(value, ensure_ascii=False, allow_nan=False) + "\n", 0o644)
        stage.chmod(0o755)
        pointer = PUBLIC / ".next"
        pointer.unlink(missing_ok=True)
        pointer.symlink_to(stage.name)
        os.replace(pointer, PUBLIC / "reports")
    except Exception:
        shutil.rmtree(stage)
        raise
    for old in PUBLIC.glob("snapshot-*"):
        if old != stage:
            shutil.rmtree(old)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["recent", "stats"])
    parser.add_argument("user")
    parser.add_argument("port", type=int)
    args = parser.parse_args()
    now = datetime.now(UTC)
    api, user = connection(args.user, args.port)
    if args.mode == "recent":
        media.atomic(PUBLIC / "recent.json", json.dumps(recent(api, user, now), ensure_ascii=False) + "\n", 0o644)
        for image in (PUBLIC / "art").glob("*.jpg"):
            if image.stat().st_mtime < now.timestamp() - 86400:
                image.unlink()
        return
    first = timestamp((PRIVATE / "tracking-since").read_text().strip())
    rows = history(REPORT_DB, user)
    path = PRIVATE / "metadata.json"
    cache = saved(path, {})
    populate_cache(api, user, rows, cache)
    media.write_json(path, cache)
    publish(reports(rows, cache, first, now))


if __name__ == "__main__":
    main()
