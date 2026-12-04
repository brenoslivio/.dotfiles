"""Render the GitHub profile card from the public playback files."""
from datetime import datetime, timedelta
from io import BytesIO
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from zoneinfo import ZoneInfo

from PIL import Image, ImageDraw, ImageFont, ImageOps

ZONE = ZoneInfo("America/Sao_Paulo")
KINDS = (("music", "lastPlayedSong", "Last song"), ("movies", "lastPlayedMovie", "Last movie"),
         ("series", "lastPlayedEpisode", "Last episode"))
INK, MUTED, ACCENT = "#f6f2f6", "#c2b7c6", "#dfb6e8"
BG, LINE, BLOCK = "#201e21", "#443c47", "#332d36"
SCALE = 2


def art_for(root, url):
    # Only thumbnails already published by this exporter belong on the card.
    match = re.fullmatch(re.escape(os.environ["PUBLIC_MEDIA_ORIGIN"]) + r"/art/([0-9a-f]{64}\.jpg)", url or "")
    if match:
        try:
            with Image.open(root / "art" / match[1]) as img:
                return ImageOps.fit(img.convert("RGB"), (56 * SCALE, 56 * SCALE))
        except (OSError, ValueError):
            pass
    return None


def row_detail(kind, item):
    if kind == "music":
        artist = ", ".join(item.get("artists") or []) or item.get("albumArtist")
        return " · ".join(filter(None, (artist, item.get("album"))))
    if kind == "movies":
        return str(item.get("year") or "")
    season, episode = item.get("season"), item.get("episode")
    number = f"S{season:02}E{episode:02}" if season is not None and episode is not None else ""
    return " · ".join(filter(None, (number, item.get("title") if item.get("show") else "")))


def render(root, fontfile, recent, stats, now):
    width, height = 460, 378
    image = Image.new("RGBA", (width * SCALE, height * SCALE))
    draw = ImageDraw.Draw(image)
    fonts = {}

    def box(*coords):
        return tuple(v * SCALE for v in coords)

    def label(x, y, value, size, color=INK, bold=False, limit=None, anchor="lm"):
        if (size, bold) not in fonts:
            font = ImageFont.truetype(fontfile, size * SCALE)
            font.set_variation_by_name("SemiBold" if bold else "Regular")
            fonts[size, bold] = font
        font = fonts[size, bold]
        value = " ".join(value.split())[:1000]
        if limit and font.getlength(value) > limit * SCALE:
            lo, hi = 0, len(value)
            while lo < hi:
                mid = (lo + hi + 1) // 2
                if font.getlength(value[:mid] + "…") <= limit * SCALE:
                    lo = mid
                else:
                    hi = mid - 1
            value = value[:lo].rstrip() + "…"
        draw.text(box(x, y), value, font=font, fill=color, anchor=anchor)

    def line(x1, y1, x2, y2):
        draw.line(box(x1, y1, x2, y2), fill=LINE, width=SCALE)

    draw.rounded_rectangle((0, 0, image.width - 1, image.height - 1), radius=16*SCALE,
                           fill=BG, outline=LINE, width=SCALE)
    label(18, 25, "What I’ve been playing on my VPS", 18, bold=True)
    line(18, 48, width-18, 48)
    active = recent.get("nowPlaying") if now < datetime.fromisoformat(recent["validUntil"]) else None
    rows = sorted(KINDS, key=lambda row: row[0] != (active or {}).get("type"))
    mask = Image.new("L", (56*SCALE, 56*SCALE))
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, mask.width-1, mask.height-1), radius=6*SCALE, fill=255)
    for index, (kind, key, caption) in enumerate(rows):
        live = bool(active and active["type"] == kind)
        item = (active if live else recent.get(key)) or {}
        y = 60 + index * 71
        thumb = art_for(root, item.get("coverArtUrl"))
        if thumb:
            image.paste(thumb, box(18, y), mask)
        else:
            draw.rounded_rectangle(box(18, y, 74, y+56), radius=6*SCALE, fill=BLOCK)
            if kind == "music":
                label(46, y+28, "♫", 25, ACCENT, anchor="mm")
            elif kind == "movies":
                draw.rounded_rectangle(box(35,y+19,57,y+36), radius=2*SCALE, outline=MUTED, width=2*SCALE)
                draw.line(box(35,y+24,57,y+24), fill=MUTED, width=2*SCALE)
            else:
                draw.rounded_rectangle(box(34,y+19,58,y+35), radius=3*SCALE, outline=MUTED, width=2*SCALE)
                draw.line(box(40,y+39,52,y+39), fill=MUTED, width=2*SCALE)
        if live:
            caption = "Paused" if item.get("state") == "paused" else ("Listening now" if kind == "music" else "Watching now")
        label(87, y+8, caption, 12, ACCENT if live else MUTED, bold=live)
        label(87, y+28, item.get("show") or item.get("title") or "No recent activity", 17, bold=True, limit=355)
        label(87, y+48, row_detail(kind, item), 13, MUTED, limit=355)

    line(18, 268, width-18, 268)
    today = now.astimezone(ZONE).date()
    start = today - timedelta(days=today.weekday())
    end = start + timedelta(days=6)
    week = stats.get("thisWeek") or {}
    seconds = week.get("seconds", {}) if (week.get("start"), week.get("end")) == (str(start), str(end)) else {}
    label(18, 286, "This week", 14, bold=True)
    label(width-18, 286, f"{start:%b %d} – {end:%b %d}", 12, MUTED, anchor="rm")
    for i, (kind, _, _) in enumerate(KINDS):
        x = 18 + i * 145
        label(x, 309, kind.capitalize(), 12, MUTED)
        value = seconds.get(kind)
        label(x, 329, f"{value // 60:,} min" if isinstance(value, int) and value >= 0 else "—", 17, bold=True)
    line(18, 347, width-18, 347)
    updated = datetime.fromisoformat(recent["updatedAt"]).astimezone(ZONE)
    label(18, 362, f"Playback as of {updated:%b %d · %H:%M} BRT", 11, MUTED)
    return image


def publish(root, fontfile):
    recent = json.loads((root / "recent.json").read_text())
    try:
        stats = json.loads((root / "reports/index.json").read_text())
    except FileNotFoundError:
        stats = {}
    image = render(root, fontfile, recent, stats, datetime.now(ZONE))
    with BytesIO() as data:
        image.save(data, format="PNG")
        payload = data.getvalue()
    target = root / "profile" / "playback.png"
    if target.exists() and target.read_bytes() == payload:
        return
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as out:
        temp = Path(out.name)
        try:
            out.write(payload)
            out.flush()
            temp.chmod(0o644)
            os.replace(temp, target)
        finally:
            temp.unlink(missing_ok=True)


if __name__ == "__main__":
    publish(Path(sys.argv[1]), sys.argv[2])
