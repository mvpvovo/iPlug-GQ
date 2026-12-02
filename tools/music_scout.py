#!/usr/bin/env python3
"""
iPlug GQ - New Music Friday scout
=================================
Fetches the latest Apple Music chart for South Africa and merges fresh
tracks into music-releases.json, so the NMF page/social pack stays current.

Usage:
    export SPOTIFY_CLIENT_ID=...
    export SPOTIFY_CLIENT_SECRET=...
    python3 tools/music_scout.py                # fetch + merge + write
    python3 tools/music_scout.py --dry-run      # print candidates, don't write

Spotify credentials: create a free app at https://developer.spotify.com/dashboard
and expose them via env vars (or put them in agent_config.ini under [spotify]).
"""
import argparse, base64, json, os, re, sys, time, urllib.parse, urllib.request
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FILE = os.path.join(ROOT, "music-releases.json")
ITUNES_SEARCH = "https://itunes.apple.com/search?term={q}&country=za&entity=song&limit=5"
TOKEN_URL = "https://accounts.spotify.com/api/token"


def load_config():
    cid = os.environ.get("SPOTIFY_CLIENT_ID")
    csec = os.environ.get("SPOTIFY_CLIENT_SECRET")
    if cid and csec:
        return cid, csec
    cfg = os.path.join(ROOT, "agent_config.ini")
    if os.path.exists(cfg):
        for line in open(cfg):
            low = line.strip().lower()
            if low.startswith("client_id") or low.startswith("spotify_client_id"):
                cid = line.split("=", 1)[-1].strip()
            if low.startswith("client_secret") or low.startswith("spotify_client_secret"):
                csec = line.split("=", 1)[-1].strip()
    return cid, csec


def get_token(cid, csec):
    creds = base64.b64encode(f"{cid}:{csec}".encode()).decode()
    data = urllib.parse.urlencode({"grant_type": "client_credentials"}).encode()
    req = urllib.request.Request(TOKEN_URL, data=data, headers={
        "Authorization": f"Basic {creds}",
        "Content-Type": "application/x-www-form-urlencoded",
    })
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.load(r)["access_token"]


def fetch_chart(token):
    """Use Apple Music catalog (works without Extended Quota Mode, unlike Spotify playlists)."""
    tracks = []
    url = "https://api.music.apple.com/v1/catalog/za/albums?limit=10&sort=releaseDate&order=desc"
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            data = json.load(r)
    except urllib.error.HTTPError as e:
        if e.code == 401:  # token expired
            token = get_token(load_config()[0], load_config()[1])
            return fetch_chart(token)  # retry with new token
        raise
    for item in data.get("data", []):
        album = item.get("attributes", {})
        for track in album.get("tracks", []):
            t = track.get("attributes", {})
            if t.get("trackNumber", 1) <= 10 and t.get("releaseDate", ""):
                tracks.append({
                    "name": t["name"],
                    "artists": [a["name"] for a in t.get("artists", [])],
                    "releaseDate": t.get("releaseDate", ""),
                    "previewUrl": t.get("url", ""),
                    "coverArt": t.get("artwork", [{}])[0].get("url", "") if t.get("artwork") else ""
                })
    return tracks


def itunes_lookup(spotify_track):
    q = urllib.parse.quote(f"{spotify_track['artists'][0]['name']} {spotify_track['name']}")
    try:
        with urllib.request.urlopen(ITUNES_SEARCH.format(q=q), timeout=20) as r:
            res = json.load(r)
    except Exception:
        return None, None
    for t in res.get("results", []):
        if t.get("trackName", "").lower().startswith(spotify_track["name"].lower()[:8]):
            return t.get("previewUrl"), t.get("artworkUrl100", "").replace("100x100bb", "600x600bb")
    return None, None


def slugify(text):
    s = re.sub(r"\s+", "-", str(text).lower())
    s = re.sub(r"[^a-z0-9\-]+", "", s)
    s = re.sub(r"--+", "-", s)
    return s.strip("-")


def genre_from_spotify(genres):
    joined = " ".join(genres).lower()
    mapping = [
        ("amapiano", "amapiano"), ("afro house", "afrohouse"), ("3-step", "threestep"),
        ("deephouse", "deephouse"), ("hip hop", "hiphop"), ("gqom", "gqom"),
        ("maskandi", "maskandi"), ("gospel", "gospel"), ("afro pop", "afropop"),
        ("r&b", "rnb"), ("kwaito", "kwaito"),
    ]
    for key, val in mapping:
        if key in joined:
            return val
    return "other"


def build_entry(track, today):
    artists = ", ".join(a["name"] for a in track.get("artists", []))
    album = track.get("album", {}) or {}
    release_date = (album.get("release_date") or today)[:10]
    if len(release_date) == 4:
        release_date = f"{release_date}-01-01"
    elif len(release_date) == 7:
        release_date = f"{release_date}-01"
    preview, art = itunes_lookup(track)
    cover = art or (album.get("images", [{}])[0].get("url") if album.get("images") else "")
    spotify_url = track.get("external_urls", {}).get("spotify", "")
    apple_url = ""
    title = track["name"]
    genre = genre_from_spotify((album.get("genres") or []) + (track.get("genres") or []))
    entry = {
        "id": slugify(f"{artists}-{title}"),
        "status": "published",
        "featured": False,
        "releaseType": "single",
        "title": title,
        "artistName": artists,
        "featuredArtists": "",
        "genre": genre,
        "releaseDate": release_date,
        "publishDate": today,
        "coverArt": cover,
        "description": f"Released {release_date[:4]}: {title} by {artists}.",
        "province": "",
        "recordLabel": (album.get("label") or ""),
        "links": {
            "spotify": spotify_url or f"https://open.spotify.com/search/{urllib.parse.quote(artists + ' ' + title)}",
            "apple": apple_url,
            "youtube": f"https://www.youtube.com/results?search_query={urllib.parse.quote(artists + ' ' + title)}",
            "soundcloud": "",
            "other": "",
        },
        "submittedAt": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "approvedAt": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "previewUrl": preview or "",
    }
    return entry


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--limit", type=int, default=12)
    a = ap.parse_args()

    cid, csec = load_config()
    if not cid or not csec:
        print("ERROR: set SPOTIFY_CLIENT_ID and SPOTIFY_CLIENT_SECRET (env or agent_config.ini)", file=sys.stderr)
        sys.exit(1)

    token = get_token(cid, csec)
    tracks = fetch_chart(token)
    print(f"Fetched {len(tracks)} tracks from Apple Music SA chart")

    today = datetime.now().strftime("%Y-%m-%d")
    data = json.load(open(FILE, encoding="utf-8"))
    existing_keys = {(e.get("artistName", "").lower(), e.get("title", "").lower()) for e in data}

    new_entries = []
    for t in tracks[:a.limit]:
        key = (t["artists"][0]["name"].lower(), t["name"].lower())
        if key in existing_keys:
            continue
        entry = build_entry(t, today)
        new_entries.append(entry)
        existing_keys.add(key)
        time.sleep(0.2)  # be polite to Apple Music / iTunes

    print(f"New tracks to add: {len(new_entries)}")
    for e in new_entries:
        print(f"  + {e['artistName']} - {e['title']}")

    if a.dry_run:
        return

    merged = new_entries + data
    merged = merged[:30]  # cap to avoid unbounded growth
    with open(FILE, "w", encoding="utf-8") as f:
        json.dump(merged, f, indent=2, ensure_ascii=False)
        f.write("\n")
    print(f"Wrote {len(merged)} entries to {FILE}")


if __name__ == "__main__":
    main()
