#!/usr/bin/env python3
"""
iPlug GQ - Instagram event scout
================================
Reads recent posts from the venue and promoter Instagram accounts listed in
tools/scout-venues.csv, keeps the ones that look like upcoming events, saves
their flyers and writes them to scout/drafts.json for review.

Nothing goes live automatically: open event-scout.html, approve the drafts you
want, download the updated events.csv and commit it.

It uses Meta's official Instagram Graph API ("Business Discovery"), which can
read public posts of other Instagram *Business or Creator* accounts. Personal
accounts can't be read this way and are reported as skipped.

Credentials (see SCOUT_SETUP.md):
    IG_ACCESS_TOKEN   access token for your Facebook Page / Instagram account
    IG_USER_ID        your own Instagram Business account ID (a long number)
Optional:
    GRAPH_API_VERSION e.g. "v23.0"; default uses your Meta app's own version
When the env vars are missing, [meta_api] in agent_config.ini is used.

Usage:
    python3 tools/event_scout.py                 # fetch, update drafts
    python3 tools/event_scout.py --dry-run       # print drafts, write nothing
    python3 tools/event_scout.py --sample FILE   # use saved API responses (testing)
"""
import argparse, configparser, csv, hashlib, json, os, re, sys, urllib.error, urllib.parse, urllib.request
from datetime import date, datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VENUES_FILE = os.path.join(ROOT, "tools", "scout-venues.csv")
EVENTS_FILE = os.path.join(ROOT, "events.csv")
DRAFTS_FILE = os.path.join(ROOT, "scout", "drafts.json")
FLYER_DIR_REL = "images/flyers/scout"
FLYER_DIR = os.path.join(ROOT, FLYER_DIR_REL)
CONFIG_FILE = os.path.join(ROOT, "agent_config.ini")

SAST = timezone(timedelta(hours=2))
LOOKBACK_DAYS = 21        # only read posts from the last 3 weeks
LOOKAHEAD_DAYS = 60       # ignore events further ahead than this
UNDATED_KEEP_DAYS = 10    # drafts without a date expire this long after posting
POSTS_PER_ACCOUNT = 12
MAX_IMAGE_BYTES = 8 * 1024 * 1024

# ----------------------------------------------------------------- config
def load_credentials():
    token = os.environ.get("IG_ACCESS_TOKEN", "").strip()
    user_id = os.environ.get("IG_USER_ID", "").strip()
    if (not token or not user_id) and os.path.exists(CONFIG_FILE):
        cfg = configparser.ConfigParser(interpolation=None)
        cfg.read(CONFIG_FILE)
        token = token or cfg.get("meta_api", "page_access_token", fallback="").strip()
        user_id = user_id or cfg.get("meta_api", "instagram_account_id", fallback="").strip()
    return token, user_id


def load_venues():
    with open(VENUES_FILE, encoding="utf-8-sig", newline="") as f:
        rows = []
        for r in csv.DictReader(f):
            handle = (r.get("instagram") or "").strip().lstrip("@").lower()
            if handle and not handle.startswith("#"):
                rows.append({"handle": handle, "venue": (r.get("venue") or "").strip(),
                             "location": (r.get("location") or "").strip(),
                             "kind": (r.get("kind") or "venue").strip().lower()})
        return rows


def load_events_csv():
    if not os.path.exists(EVENTS_FILE):
        return [], ""
    with open(EVENTS_FILE, encoding="utf-8-sig", newline="") as f:
        text = f.read()
    return list(csv.DictReader(text.splitlines())), text

# ----------------------------------------------------------------- Instagram API
class GraphError(Exception):
    def __init__(self, message, code=None, fatal=False):
        super().__init__(message)
        self.code = code
        self.fatal = fatal


def graph_get(path, params, version):
    base = f"https://graph.facebook.com/{version + '/' if version else ''}{path}"
    url = f"{base}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(url, headers={"User-Agent": "ipluggq-event-scout/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        try:
            err = json.load(e).get("error", {})
        except Exception:
            err = {}
        code = err.get("code")
        msg = err.get("error_user_msg") or err.get("message") or f"HTTP {e.code}"
        # 190 = bad/expired token, 10/200 = missing permission, 4/17/32/613 = rate limits
        fatal = code in (190, 10, 200, 4, 17, 32, 613)
        raise GraphError(msg, code, fatal) from None
    except urllib.error.URLError as e:
        raise GraphError(f"Network error: {e.reason}", fatal=True) from None


MEDIA_FIELDS = ("id,caption,media_type,media_url,thumbnail_url,permalink,timestamp,"
                "children{media_type,media_url,thumbnail_url}")


def fetch_account(handle, token, user_id, version):
    fields = (f"business_discovery.username({handle})"
              f"{{username,name,media.limit({POSTS_PER_ACCOUNT}){{{MEDIA_FIELDS}}}}}")
    data = graph_get(user_id, {"fields": fields, "access_token": token}, version)
    bd = data.get("business_discovery") or {}
    return (bd.get("media") or {}).get("data") or []

# ----------------------------------------------------------------- caption parsing
MONTHS = {m: i for i, names in enumerate([
    ("jan", "january"), ("feb", "february"), ("mar", "march"), ("apr", "april"), ("may",),
    ("jun", "june"), ("jul", "july"), ("aug", "august"), ("sep", "sept", "september"),
    ("oct", "october"), ("nov", "november"), ("dec", "december")], start=1) for m in names}
MONTH_RE = r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
DAY_RE = r"(\d{1,2})(?:st|nd|rd|th)?"

DATE_PATTERNS = [
    ("dmy", re.compile(rf"\b{DAY_RE}\s+(?:of\s+)?{MONTH_RE}\.?,?\s*(\d{{4}})?\b", re.I)),
    ("mdy", re.compile(rf"\b{MONTH_RE}\.?\s+{DAY_RE},?\s*(\d{{4}})?\b", re.I)),
    ("iso", re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")),
    ("num", re.compile(r"(?<![\d:])(\d{1,2})[/.](\d{1,2})(?:[/.](\d{2,4}))?(?![\d:]|\s*(?:am|pm|h\b))", re.I)),
]


def month_num(name):
    name = name.lower().rstrip(".")
    return MONTHS.get(name) or MONTHS[name[:3]]


def _resolve_year(day, month, year, posted):
    if year:
        year = int(year)
        if year < 100:
            year += 2000
        return date(year, month, day)
    d = date(posted.year, month, day)
    # "5 Jan" posted in December means next year
    if d < posted - timedelta(days=60):
        d = date(posted.year + 1, month, day)
    return d


def extract_dates(text, posted):
    """All explicit dates in the caption, in order of appearance."""
    found = []
    for kind, pat in DATE_PATTERNS:
        for m in pat.finditer(text):
            try:
                if kind == "dmy":
                    d = _resolve_year(int(m.group(1)), month_num(m.group(2)), m.group(3), posted)
                elif kind == "mdy":
                    d = _resolve_year(int(m.group(2)), month_num(m.group(1)), m.group(3), posted)
                elif kind == "iso":
                    d = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
                else:
                    d = _resolve_year(int(m.group(1)), int(m.group(2)), m.group(3), posted)
            except (ValueError, KeyError):
                continue
            found.append((m.start(), d, m.group(0).strip()))
    found.sort()
    return [(d, raw) for _, d, raw in found]


def relative_date(text, posted):
    """'tonight', 'tomorrow', 'this Saturday', 'Saturday' relative to the post date."""
    t = text.lower()
    if re.search(r"\b(tonight|today)\b", t):
        return posted, "tonight"
    if re.search(r"\btomorrow\b", t):
        return posted + timedelta(days=1), "tomorrow"
    for i, wd in enumerate(WEEKDAYS):
        if re.search(rf"\b(this\s+)?{wd}\b", t):
            return posted + timedelta(days=(i - posted.weekday()) % 7), wd.title()
    return None


TIME_RE = re.compile(r"\b(\d{1,2})(?:[:h](\d{2}))\s*(am|pm)?\b|\b(\d{1,2})\s*(am|pm)\b", re.I)


def extract_time(text):
    m = TIME_RE.search(text)
    if not m:
        return ""
    if m.group(1):
        h, mi, ap = int(m.group(1)), int(m.group(2)), (m.group(3) or "").lower()
    else:
        h, mi, ap = int(m.group(4)), 0, m.group(5).lower()
    if ap == "pm" and h < 12:
        h += 12
    if ap == "am" and h == 12:
        h = 0
    return f"{h:02d}:{mi:02d}" if h < 24 and mi < 60 else ""


EVENT_WORDS = ["tonight", "join us", "event", "featuring", "feat", "live", "dj", "tickets", "ticket",
               "entry", "doors open", "performance", "party", "celebration", "line up", "lineup",
               "come through", "session", "festival", "all white", "all black", "birthday",
               "presale", "pre-sale", "early bird", "r\\d{2,4}", "this weekend", "pull up", "groove"]


# Posts that mention dates but aren't events in Gqeberha
NOT_EVENT_RE = re.compile(
    r"calling all\b.*\bvendors|vendors? (?:wanted|applications?)|\bvalid until\b|while stocks? last|"
    r"\b(?:in|at)\s+(?:jhb|joburg|johannesburg|cape town|durban|pretoria|sandton|soweto)\b", re.I | re.S)


def event_score(text):
    t = text.lower()
    return sum(1 for w in EVENT_WORDS if re.search(rf"\b{w}\b", t))


TICKET_RE = re.compile(r"(https?://[^\s]+(?:quicket|qkt\.io|howler|computicket|webtickets|ticketpro|itickets)[^\s]*)", re.I)


def guess_category(text):
    t = text.lower()
    if any(w in t for w in ["nightclub", "night club", " club "]):
        return "Night Club"
    if any(w in t for w in ["kasi", "tavern", "gqom", "kwaito", "ekasi", "eskwerini"]):
        return "Kasi Vibe"
    return "Urban Lifestyle"


EMOJI_RE = re.compile("[\U0001F000-\U0001FAFF☀-➿️‍]+")


def guess_title(caption):
    for line in caption.splitlines():
        line = EMOJI_RE.sub("", line)
        line = re.sub(r"https?://\S+", "", line)
        line = re.sub(r"[#@]\S+", "", line)
        line = re.sub(r"\s+", " ", line).strip(" -–|:•*_.,!")
        if len(line) >= 4:
            return line[:80]
    return ""


def clean_description(caption):
    text = re.sub(r"(?:\s*#\S+)+\s*$", "", caption.strip())   # trailing hashtag block
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{2,}", "\n", text)
    return text.strip()[:600]

# ----------------------------------------------------------------- flyers
def image_ext(data):
    if data[:3] == b"\xff\xd8\xff":
        return "jpg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def save_flyer(media_id, url):
    """Download the post image (Instagram's links expire after a few days)."""
    if not url:
        return ""
    for ext in ("jpg", "png", "webp"):
        if os.path.exists(os.path.join(FLYER_DIR, f"{media_id}.{ext}")):
            return f"{FLYER_DIR_REL}/{media_id}.{ext}"
    req = urllib.request.Request(url, headers={"User-Agent": "ipluggq-event-scout/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            data = r.read(MAX_IMAGE_BYTES + 1)
    except Exception as e:
        print(f"   ⚠ flyer download failed: {e}")
        return ""
    ext = image_ext(data)
    if not ext or len(data) > MAX_IMAGE_BYTES:
        print("   ⚠ flyer skipped: not an image or too large")
        return ""
    os.makedirs(FLYER_DIR, exist_ok=True)
    with open(os.path.join(FLYER_DIR, f"{media_id}.{ext}"), "wb") as f:
        f.write(data)
    return f"{FLYER_DIR_REL}/{media_id}.{ext}"


def image_url_for(post):
    if post.get("media_type") == "CAROUSEL_ALBUM":
        for child in (post.get("children") or {}).get("data") or []:
            url = child.get("media_url") if child.get("media_type") == "IMAGE" else child.get("thumbnail_url")
            if url:
                return url
    if post.get("media_type") == "VIDEO":
        return post.get("thumbnail_url") or ""
    return post.get("media_url") or ""

# ----------------------------------------------------------------- matching
def norm(s):
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


STOP_WORDS = {"the", "and", "at", "with", "a", "of", "in", "on", "for", "to", "by", "live", "edition", "2026", "2027"}


def find_duplicate(draft, events):
    if not draft["date"]:
        return ""
    v = norm(draft["venue"])
    t = set(norm(draft["title"]).split()) - STOP_WORDS
    caption_words = set(norm(draft.get("caption", "")).split())
    for e in events:
        if (e.get("Date") or "").strip() != draft["date"]:
            continue
        ev, et = norm(e.get("Venue")), set(norm(e.get("Event Name")).split())
        same_venue = v and ev and (v in ev or ev in v or v.split()[0] == ev.split()[0])
        # Promoter posts often name the event only in the caption, so compare that too
        name_words = {w for w in et if len(w) > 2} - STOP_WORDS
        in_caption = len(name_words & caption_words) >= min(3, len(name_words)) if name_words else False
        # e.g. @skwankwankwa → "Skwank Summer: Session 014"
        handle_key = re.sub(r"[^a-z]", "", draft["handle"])
        by_handle = any(len(w) >= 5 and handle_key.startswith(w) for w in name_words) or \
            (len(handle_key) >= 6 and handle_key[:8] in norm(e.get("Event Name")).replace(" ", ""))
        if same_venue or (t and len(t & et) >= 2) or in_caption or by_handle:
            return (e.get("Event Name") or "").strip()
    return ""


def post_to_draft(post, account, today):
    caption = (post.get("caption") or "").strip()
    if not caption:
        return None
    try:
        posted = datetime.strptime(post["timestamp"][:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc).astimezone(SAST).date()
    except (KeyError, ValueError):
        return None
    if posted < today - timedelta(days=LOOKBACK_DAYS):
        return None

    dates = [(d, raw) for d, raw in extract_dates(caption, posted) if today <= d <= today + timedelta(days=LOOKAHEAD_DAYS)]
    any_past_date = any(d < today for d, _ in extract_dates(caption, posted))
    score = event_score(caption)
    date_guessed = False
    if dates:
        event_date, date_raw = dates[0]
    else:
        rel = None if any_past_date else relative_date(caption, posted)
        if rel and rel[0] >= today:
            event_date, date_raw = rel
            date_guessed = True
        else:
            event_date, date_raw = None, ""
    # Needs either a usable date plus some event wording, or strong event wording
    if any_past_date and not dates:
        return None          # recap of an event that already happened
    if not ((event_date and score >= 1) or score >= 3):
        return None
    if NOT_EVENT_RE.search(caption):
        return None

    ticket = TICKET_RE.search(caption)
    desc = clean_description(caption)
    return {
        "id": str(post["id"]),
        "handle": account["handle"],
        "kind": account["kind"],
        "permalink": post.get("permalink", ""),
        "postedAt": posted.isoformat(),
        "title": guess_title(caption),
        "date": event_date.isoformat() if event_date else "",
        "dateText": date_raw,
        "dateGuessed": date_guessed or not event_date,
        "startTime": extract_time(caption),
        "venue": account["venue"],
        "location": account["location"],
        "category": guess_category(caption),
        "ticketUrl": ticket.group(1).rstrip(".,)") if ticket else "",
        "free": bool(re.search(r"free entry|free entrance|no cover", caption, re.I)),
        "description": desc,
        "caption": caption[:2000],
        "imageUrl": image_url_for(post),
        "flyer": "",
    }

# ----------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true", help="print drafts, write nothing")
    ap.add_argument("--sample", help="JSON file of {handle: [posts]} to use instead of the API")
    ap.add_argument("--today", help="pretend today is YYYY-MM-DD (testing)")
    args = ap.parse_args()

    today = date.fromisoformat(args.today) if args.today else datetime.now(SAST).date()
    venues = load_venues()
    events, events_text = load_events_csv()

    old = {"drafts": []}
    if os.path.exists(DRAFTS_FILE):
        try:
            with open(DRAFTS_FILE, encoding="utf-8") as f:
                old = json.load(f)
        except (ValueError, OSError):
            pass

    status = {"ok": True, "message": "", "checked": [], "skipped": []}
    fetched = {}
    if args.sample:
        with open(args.sample, encoding="utf-8") as f:
            fetched = json.load(f)
        status["checked"] = [v["handle"] for v in venues if v["handle"] in fetched]
    else:
        token, user_id = load_credentials()
        version = os.environ.get("GRAPH_API_VERSION", "").strip()
        if not token or not user_id:
            status.update(ok=False, message="Instagram isn't connected yet: add IG_ACCESS_TOKEN and IG_USER_ID (see SCOUT_SETUP.md).")
        else:
            for v in venues:
                print(f"→ @{v['handle']}")
                try:
                    fetched[v["handle"]] = fetch_account(v["handle"], token, user_id, version)
                    status["checked"].append(v["handle"])
                except GraphError as e:
                    if e.fatal:
                        hint = " Your access token has expired or was revoked; make a new one (SCOUT_SETUP.md, step 4)." if e.code == 190 else ""
                        status.update(ok=False, message=f"Instagram API error: {e}.{hint}")
                        print(f"   ✖ {e} (stopping)")
                        break
                    reason = "not a Business/Creator account, or the handle changed" if e.code in (100, 110) else str(e)
                    status["skipped"].append({"handle": v["handle"], "reason": reason})
                    print(f"   ⚠ skipped: {reason}")

    by_handle = {v["handle"]: v for v in venues}
    drafts = {}
    for handle, posts in fetched.items():
        account = by_handle.get(handle.lower())
        if not account:
            continue
        for post in posts:
            d = post_to_draft(post, account, today)
            if d:
                drafts[d["id"]] = d

    # Keep earlier drafts that are still relevant (the post may have aged out of the API window)
    for d in old.get("drafts", []):
        if d.get("id") in drafts:
            drafts[d["id"]]["flyer"] = d.get("flyer", "")
            continue
        if d.get("date"):
            if d["date"] < today.isoformat():
                continue
        elif d.get("postedAt", "") < (today - timedelta(days=UNDATED_KEEP_DAYS)).isoformat():
            continue
        drafts[d["id"]] = d

    # One draft per account per date: promoters often post about the same event several times.
    # The earliest post (usually the announcement) leads; the others are linked from it.
    groups = {}
    for d in sorted(drafts.values(), key=lambda x: x["postedAt"]):
        key = (d["handle"], d["date"]) if d["date"] else ("", d["id"])
        if key not in groups:
            d.setdefault("otherPosts", [])
            groups[key] = d
            continue
        lead = groups[key]
        for link in [d.get("permalink")] + d.get("otherPosts", []):
            if link and link != lead.get("permalink") and link not in lead["otherPosts"]:
                lead["otherPosts"].append(link)
        if not lead.get("ticketUrl") and d.get("ticketUrl"):
            lead["ticketUrl"] = d["ticketUrl"]
        if not lead.get("startTime") and d.get("startTime"):
            lead["startTime"] = d["startTime"]

    # Drop drafts that were approved already (their flyer is now referenced in events.csv)
    kept = []
    for d in sorted(groups.values(), key=lambda x: (x["date"] or "9999", x["postedAt"])):
        if d.get("flyer") and d["flyer"] in events_text:
            continue
        d["possibleDuplicate"] = find_duplicate(d, events)
        kept.append(d)

    if args.dry_run:
        for d in kept:
            print(f"{d['date'] or '????-??-??'}  @{d['handle']:<26} {d['title'][:50]}"
                  + (f"   [dup of: {d['possibleDuplicate']}]" if d["possibleDuplicate"] else ""))
        print(json.dumps(status, indent=2))
        return 0 if status["ok"] else 1

    for d in kept:
        if not d.get("flyer") and d.get("imageUrl") and not args.sample:
            d["flyer"] = save_flyer(d["id"], d["imageUrl"])
        d.pop("imageUrl", None)   # signed Instagram URLs expire; never publish them

    # Delete saved flyers that no draft or listed event uses any more
    if os.path.isdir(FLYER_DIR):
        in_use = {d["flyer"] for d in kept if d.get("flyer")}
        for name in os.listdir(FLYER_DIR):
            if name.startswith("."):
                continue
            rel = f"{FLYER_DIR_REL}/{name}"
            if rel not in in_use and rel not in events_text:
                os.remove(os.path.join(FLYER_DIR, name))

    out = {
        "generatedAt": datetime.now(SAST).isoformat(timespec="minutes"),
        "status": status,
        "drafts": kept,
    }
    os.makedirs(os.path.dirname(DRAFTS_FILE), exist_ok=True)
    with open(DRAFTS_FILE, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print(f"✔ {len(kept)} draft(s) · {len(status['checked'])} account(s) read · "
          f"{len(status['skipped'])} skipped" + (f" · {status['message']}" if status["message"] else ""))
    # Exit 0 even on API errors so the workflow still commits the status for the review page
    return 0


if __name__ == "__main__":
    sys.exit(main())
