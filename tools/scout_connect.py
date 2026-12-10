#!/usr/bin/env python3
"""
One-time helper for the event scout: turns the user access token you pasted into
agent_config.ini ([meta_api] page_access_token) into the long-lasting Page token,
finds your Instagram Business account ID, saves both back into agent_config.ini
and tests that venue posts can be read.

Tokens are never printed.

    python3 tools/scout_connect.py
"""
import configparser, json, os, re, sys, urllib.error, urllib.parse, urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG_FILE = os.path.join(ROOT, "agent_config.ini")
TEST_HANDLE = "theoneroomlive"


def try_get(path, **params):
    try:
        return get(path, **params), None
    except SystemExit as e:
        return None, str(e)


def get(path, **params):
    url = f"https://graph.facebook.com/{path}?{urllib.parse.urlencode(params)}"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "ipluggq-scout-connect/1.0"}), timeout=30) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        try:
            err = json.load(e).get("error", {})
        except Exception:
            err = {}
        raise SystemExit(f"✖ Meta said: {err.get('message') or f'HTTP {e.code}'} (code {err.get('code')})")


def expiry(token):
    data = get("debug_token", input_token=token, access_token=token).get("data", {})
    exp = data.get("expires_at")
    if exp == 0:
        return "never expires"
    from datetime import datetime
    return f"expires {datetime.fromtimestamp(exp):%d %b %Y %H:%M}" if exp else "expiry unknown"


def save(key, value):
    with open(CONFIG_FILE, encoding="utf-8") as f:
        text = f.read()
    text, n = re.subn(rf"(?m)^({re.escape(key)}\s*=).*$", lambda m: f"{m.group(1)} {value}", text, count=1)
    if not n:
        raise SystemExit(f"✖ Couldn't find '{key} =' in agent_config.ini")
    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        f.write(text)
    os.chmod(CONFIG_FILE, 0o600)


def main():
    cfg = configparser.ConfigParser(interpolation=None)
    cfg.read(CONFIG_FILE)
    token = cfg.get("meta_api", "page_access_token", fallback="").strip()
    if not token:
        raise SystemExit("✖ No token found. Paste it after 'page_access_token =' in agent_config.ini and save.")

    print(f"• Token you pasted: {expiry(token)}")
    pages = get("me/accounts", fields="name,access_token,instagram_business_account", access_token=token).get("data", [])
    linked = [p for p in pages if p.get("instagram_business_account")]
    if not pages:
        raise SystemExit("✖ The token has no Facebook Pages. Generate it again and tick the iPlug GQ Page in the pop-up.")
    if not linked:
        names = ", ".join(p.get("name", "?") for p in pages)
        raise SystemExit(f"✖ Found Page(s) {names}, but none has an Instagram Business account linked. "
                         "Link the iPlug GQ Instagram to the Page (Instagram → Edit profile → Page) and try again.")
    page = next((p for p in linked if "iplug" in p.get("name", "").lower()), linked[0])
    ig_id = page["instagram_business_account"]["id"]
    page_token = page["access_token"]
    print(f"• Facebook Page: {page.get('name')}")
    print(f"• Instagram account ID (IG_USER_ID): {ig_id}")
    print(f"• Page token: {expiry(page_token)}")

    scopes = get("debug_token", input_token=token, access_token=token).get("data", {}).get("scopes", [])
    missing = [s for s in ("instagram_basic", "instagram_manage_insights", "pages_read_engagement") if s not in scopes]
    if missing:
        raise SystemExit(f"✖ The token is missing permission(s): {', '.join(missing)}. Add them to the use case and "
                         "the Scout configuration, then generate and extend a new token (SCOUT_SETUP.md, step 4).")

    # Meta documents Business Discovery for user tokens; try the never-expiring Page token first anyway
    fields = f"business_discovery.username({TEST_HANDLE}){{username,media_count}}"
    for label, candidate in (("Page token", page_token), ("user token", token)):
        result, err = try_get(ig_id, fields=fields, access_token=candidate)
        if result:
            print(f"• Test read of @{TEST_HANDLE} with the {label}: {result['business_discovery'].get('media_count', '?')} posts ✔")
            save("page_access_token", candidate)
            save("instagram_account_id", ig_id)
            print(f"✔ Saved the {label} ({expiry(candidate)}) and Instagram ID in agent_config.ini (private file, not in git).")
            return
        print(f"• Test with the {label} failed: {err.lstrip('✖ ')}")
    raise SystemExit("✖ Neither token could read other accounts. See the messages above.")


if __name__ == "__main__":
    main()
