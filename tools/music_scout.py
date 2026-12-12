#!/usr/bin/env python3
"""
iPlug GQ - New Music Friday scout
=================================
Finds songs released in the last few days and adds them to music-releases.json
as this Friday's drop. Uses Apple's free public iTunes data (no API keys):

  1. Artist watchlist (tools/music-artists.csv): every artist's newest releases.
  2. Apple Music South Africa charts (top songs + top albums): new entries in
     South African genres (Amapiano, Afro House, Maskandi, ...).

Only tracks actually released inside the window are added, so old songs are
never posted as "new". Runs every Friday on GitHub Actions (build-pages.yml).

Usage (from the repo root):
    python3 tools/music_scout.py                 # last 8 days, write
    python3 tools/music_scout.py --days 21       # look further back
    python3 tools/music_scout.py --dry-run       # show what would be added
"""
import argparse, csv, json, os, re, sys, time, urllib.parse, urllib.request
from datetime import date, datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FILE = os.path.join(ROOT, "music-releases.json")
ARTISTS = os.path.join(ROOT, "tools", "music-artists.csv")
CHART_SONGS = "https://itunes.apple.com/za/rss/topsongs/limit=100/json"
CHART_ALBUMS = "https://itunes.apple.com/za/rss/topalbums/limit=100/json"
ARTIST_SEARCH = "https://itunes.apple.com/search?term={q}&country=za&entity=musicArtist&limit=5"
ARTIST_SONGS = "https://itunes.apple.com/lookup?id={id}&country=za&entity=song&sort=recent&limit=30"
LOOKUP = "https://itunes.apple.com/lookup?id={id}&country=za"
ALBUM_TRACKS = "https://itunes.apple.com/lookup?id={id}&country=za&entity=song"
KEEP = 300  # entries kept in music-releases.json (older ones stay in git history)

# Chart entries are only taken in these (South African / African) genres;
# watchlist artists are taken in any genre.
SA_GENRES = ("amapiano", "afro house", "afro-house", "afro-pop", "afropop", "afrobeats",
             "african", "kwaito", "maskandi", "gqom", "mbaqanga", "3-step", "south africa")


def sast_today():
    return (datetime.now(timezone.utc) + timedelta(hours=2)).date()


def friday_of_week(d):
    """Friday on or before d (same rule as getFridayOfWeek in music-friday.js)."""
    return d - timedelta(days=(d.weekday() - 4) % 7)


def get(url, tries=3):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "iPlugGQ-NMF/2.0"})
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.load(r)
        except Exception as e:  # iTunes rate-limits (403/429) when hit too fast
            if i == tries - 1:
                print(f"  ! {url[:90]}: {e}", file=sys.stderr)
                return {}
            time.sleep(10 * (i + 1))


def norm(s):
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def slugify(text):
    s = re.sub(r"\s+", "-", str(text).lower())
    s = re.sub(r"[^a-z0-9\-]+", "", s)
    return re.sub(r"--+", "-", s).strip("-")


def map_genre(g):
    g = (g or "").lower()
    for key, val in [("amapiano", "amapiano"), ("3-step", "threestep"), ("afro house", "afrohouse"),
                     ("afro-house", "afrohouse"), ("deep house", "deephouse"), ("gqom", "gqom"),
                     ("maskandi", "maskandi"), ("kwaito", "kwaito"), ("gospel", "gospel"),
                     ("christian", "gospel"), ("hip-hop", "hiphop"), ("rap", "hiphop"),
                     ("r&b", "rnb"), ("soul", "rnb"), ("afro", "afropop"), ("african", "afropop"),
                     ("house", "afrohouse"), ("dance", "amapiano")]:
        if key in g:
            return val
    return "other"


def art(url, size=600):
    return re.sub(r"/\d+x\d+bb\.(jpg|png)$", f"/{size}x{size}bb.jpg", url or "")


# --------------------------------------------------------------------------- sources

def load_watchlist():
    if not os.path.exists(ARTISTS):
        return []
    with open(ARTISTS, newline="", encoding="utf-8") as f:
        return [r for r in csv.DictReader(f) if (r.get("name") or "").strip()]


def save_watchlist(rows):
    with open(ARTISTS, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["name", "province", "itunes_id"])
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in ["name", "province", "itunes_id"]})


def resolve_artist_id(name):
    res = get(ARTIST_SEARCH.format(q=urllib.parse.quote(name)))
    hits = [a for a in res.get("results", []) if norm(a.get("artistName")) == norm(name)]
    hits.sort(key=lambda a: "primaryGenreName" not in a)  # real profiles have a genre
    return str(hits[0]["artistId"]) if hits else ""


def from_watchlist(since, until):
    rows, changed, found = load_watchlist(), False, []
    for r in rows:
        if not r.get("itunes_id"):
            r["itunes_id"] = resolve_artist_id(r["name"])
            changed = changed or bool(r["itunes_id"])
            time.sleep(3)
            if not r["itunes_id"]:
                print(f"  ? watchlist artist not found on Apple Music: {r['name']}")
                continue
        for t in get(ARTIST_SONGS.format(id=r["itunes_id"])).get("results", []):
            if t.get("wrapperType") == "track" and since <= t.get("releaseDate", "")[:10] <= until:
                # Province only when this artist leads the release (not just a feature)
                if norm(t.get("artistName")).startswith(norm(r["name"])):
                    t["_province"] = (r.get("province") or "").strip()
                t["_source"] = "watchlist"
                found.append(t)
        time.sleep(3)  # iTunes allows ~20 calls a minute
    if changed:
        save_watchlist(rows)
    return found


def from_charts(since, until):
    found = []
    for url, kind in [(CHART_SONGS, "song"), (CHART_ALBUMS, "album")]:
        entries = get(url).get("feed", {}).get("entry", [])
        for rank, e in enumerate(entries, 1):
            rel = e.get("im:releaseDate", {}).get("label", "")[:10]
            genre = e.get("category", {}).get("attributes", {}).get("label", "")
            if not (since <= rel <= until) or not any(g in genre.lower() for g in SA_GENRES):
                continue
            item_id = e.get("id", {}).get("attributes", {}).get("im:id")
            # Look the item up to get the same fields as the watchlist source
            lookup = ALBUM_TRACKS if kind == "album" else LOOKUP
            tracks = [t for t in get(lookup.format(id=item_id)).get("results", [])
                      if t.get("wrapperType") == "track"]
            time.sleep(3)
            if tracks:
                t = tracks[0]
                t["_source"], t["_rank"] = "chart", rank
                found.append(t)
    return found


# --------------------------------------------------------------------------- entries

def to_entry(t, publish_date, now_iso):
    """One entry per single/EP/album (collection), in music-releases.json's format."""
    coll = t.get("collectionName") or t.get("trackName", "")
    count = t.get("trackCount") or 1
    if coll.endswith(" - Single") or count <= 3:
        rtype, title = "single", t.get("trackName") or re.sub(r" - Single$", "", coll)
    elif coll.endswith(" - EP") or count <= 7:
        rtype, title = "ep", re.sub(r" - EP$", "", coll)
    else:
        rtype, title = "album", coll
    artist = t.get("artistName", "")
    rel = t.get("releaseDate", "")[:10]
    q = urllib.parse.quote(f"{artist} {title}")
    kind = {"single": "single", "ep": "EP", "album": "album"}[rtype]
    return {
        "id": slugify(f"{artist}-{title}")[:90],
        "status": "published",
        "featured": False,
        "releaseType": rtype,
        "title": title,
        "artistName": artist,
        "featuredArtists": "",
        "genre": map_genre(t.get("primaryGenreName")),
        "releaseDate": rel,
        "publishDate": publish_date,
        "coverArt": art(t.get("artworkUrl100")),
        "description": f"New {kind} from {artist}, out {datetime.strptime(rel, '%Y-%m-%d').strftime('%-d %B %Y')}.",
        "province": t.get("_province", ""),
        "recordLabel": "",
        "links": {
            "spotify": f"https://open.spotify.com/search/{q}",
            "apple": (t.get("collectionViewUrl") if rtype != "single" else t.get("trackViewUrl")) or "",
            "youtube": f"https://www.youtube.com/results?search_query={q}",
            "soundcloud": "",
            "other": "",
        },
        "submittedAt": now_iso,
        "approvedAt": now_iso,
        "previewUrl": t.get("previewUrl", ""),
        "source": "scout",
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=8, help="how far back to look (default 8)")
    ap.add_argument("--limit", type=int, default=20, help="max new releases per run")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    today = sast_today()
    since, until = (today - timedelta(days=a.days)).isoformat(), today.isoformat()
    publish = friday_of_week(today).isoformat()
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    print(f"Scouting releases from {since} to {until} (publishing as Friday {publish})")

    chart = from_charts(since, until)
    print(f"  SA charts: {len(chart)} releases")
    watch = from_watchlist(since, until)
    print(f"  watchlist: {len(watch)} tracks")
    candidates = chart + watch  # charts first so a charting release keeps its rank

    data = json.load(open(FILE, encoding="utf-8"))
    seen = {norm(e.get("artistName")) + "|" + norm(e.get("title")) for e in data}
    seen_ids = {e.get("id") for e in data}
    seen_coll = set()

    new = []
    for t in candidates:
        coll = t.get("collectionId")
        if coll in seen_coll:
            continue
        e = to_entry(t, publish, now_iso)
        key = norm(e["artistName"]) + "|" + norm(e["title"])
        if key in seen or e["id"] in seen_ids:
            continue
        seen_coll.add(coll); seen.add(key); seen_ids.add(e["id"])
        e["_rank"] = t.get("_rank", 999)
        new.append(e)

    # Charting releases first, then newest; the top 3 become this week's Editor's Picks
    new.sort(key=lambda e: (e["_rank"], -int(e["releaseDate"].replace("-", ""))))
    new = new[:a.limit]
    for i, e in enumerate(new):
        e["featured"] = i < 3
        e.pop("_rank", None)

    print(f"New releases to add: {len(new)}")
    for e in new:
        print(f"  + {e['releaseDate']} [{e['releaseType']}/{e['genre']}] {e['artistName']} - {e['title']}")
    if a.dry_run or not new:
        return

    # Last week's Editor's Picks step aside for the new ones
    for e in data:
        e["featured"] = False
    merged = (new + data)[:KEEP]
    with open(FILE, "w", encoding="utf-8") as f:
        json.dump(merged, f, indent=2, ensure_ascii=False)
        f.write("\n")
    print(f"Wrote {len(merged)} entries to {FILE}")


if __name__ == "__main__":
    main()
