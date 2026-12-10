# Event Scout: setup guide

The event scout checks venue and promoter Instagram accounts three times a week (Mon, Wed, Fri at 07:00), picks out posts that look like upcoming events and saves them as **drafts**. Nothing goes live until you approve it.

- **Accounts it checks:** [`tools/scout-venues.csv`](tools/scout-venues.csv)
- **Where you review drafts:** `https://ipluggq.com/event-scout.html`
- **How it reads Instagram:** Meta's official Instagram Graph API ("Business Discovery"). No scraping, no passwords.

It runs on GitHub, so your Mac can be off. Setup takes about 20–30 minutes, once.

---

## 1. Make the iPlug GQ Instagram a professional account

1. In the Instagram app, open your profile → **☰ menu** → **Settings and activity**.
2. Tap **Account type and tools** → **Switch to professional account**.
3. Choose **Business** (or Creator) and pick a category such as *Event planner* or *Media/news company*.

This is free and you keep your followers and posts.

## 2. Link it to the iPlug GQ Facebook Page

1. In Instagram: **Edit profile** → **Page** (under *Public business information*) → **Connect** and choose the iPlug GQ Facebook Page.
2. If you have no Page yet, create one at facebook.com/pages/create first.

## 3. Create a Meta developer app

1. Go to **developers.facebook.com**, log in with the Facebook account that manages the iPlug GQ Page, and register as a developer if asked.
2. **My Apps** → **Create app**. Name it *iPlug GQ Scout*.
3. When asked what the app is for, choose the option for managing a Business / Instagram content (the wording changes; if unsure choose **Other** → **Business**).
4. On the app dashboard, add the **Instagram** product and choose **API setup with Facebook login**.

The app can stay in **Development mode**. You're the app's admin and only your own accounts use it, so no App Review is needed.

## 4. Get your access token and Instagram ID

1. Open the **Graph API Explorer** (developers.facebook.com/tools/explorer).
2. Top right: pick your *iPlug GQ Scout* app. Under **User or Page**, choose **Get User Access Token**.
3. Tick these permissions: `instagram_basic`, `instagram_manage_insights`, `pages_show_list`, `pages_read_engagement`, `business_management`. (If the app uses *Facebook Login for Business*, put them in a **configuration** under Facebook Login for Business → Configurations and pick it in the Explorer.) Click **Generate Access Token** and approve the pop-up, selecting the iPlug GQ Page and Instagram account.
4. **Make it long-lasting:** click the **ⓘ** next to the token → **Open in Access Token Tool** → **Extend Access Token**. Copy the new token.
5. Back in the Explorer, paste that long token in the token box and run:
   ```
   me/accounts?fields=name,access_token,instagram_business_account
   ```
   From the iPlug GQ Page in the result, copy:
   - `access_token`: this **Page token** doesn't expire. It's your **IG_ACCESS_TOKEN**.
   - `instagram_business_account` → `id`: this is your **IG_USER_ID**.
6. **Test it.** Put the Page token in the token box and run (replace the number with your IG_USER_ID):
   ```
   1784xxxxxxxxxxxx?fields=business_discovery.username(theoneroomlive){username,media_count}
   ```
   If you see a username and media count, it works.

If the test fails with the Page token, use the long-lived **user** token from step 4.4 instead. That one expires after 60 days. When it does, the review page shows "access token has expired", and you repeat steps 4.1–4.4.

Treat the token like a password: don't paste it in chats, emails or into any file in this project.

## 5. Add the token to GitHub

1. On github.com open **mvpvovo/iPlug-GQ** → **Settings** → **Secrets and variables** → **Actions**.
2. **New repository secret**: name `IG_ACCESS_TOKEN`, value = the token. Save.
3. **New repository secret**: name `IG_USER_ID`, value = the ID. Save.

GitHub keeps secrets encrypted and never shows them in logs or in the repository.

## 6. Run it

1. On GitHub: **Actions** → **Event scout** → **Run workflow**.
2. After a minute, pull the changes in GitHub Desktop, or wait about 2 minutes, and open **ipluggq.com/event-scout.html**.

After that it runs on its own every Monday, Wednesday and Friday morning.

---

## Reviewing drafts

On `event-scout.html`, each draft shows the flyer, a link to the original post and editable fields.

1. **Check the date.** It's read from the caption. Drafts marked *Date guessed* or *No date found* need checking against the flyer.
2. Fix the name, time, venue and description, then click **Approve** or **Reject**. Promoter accounts need the venue filled in.
3. Click **Download updated events.csv**. Replace `events.csv` in your iPlug-GQ folder with the downloaded file (it's normally in Downloads).
4. Commit and push in GitHub Desktop. The site, event pages and social pack rebuild automatically. On the next run, the scout removes the drafts you added.

Your Approve/Reject choices are remembered in that browser only.

## Adding or removing accounts

Edit [`tools/scout-venues.csv`](tools/scout-venues.csv). Use one line per Instagram account:

- `instagram`: the handle, without @.
- `venue`, `location`: how the venue should appear on the site. Leave these blank for promoters who run events at different venues.
- `kind`: `venue` or `promoter`.

## Limits worth knowing

- **Only Business or Creator accounts can be read.** Personal accounts are listed under *Accounts that couldn't be read* on the review page. Ask those venues to switch; it helps them too.
- **The scout reads captions, not the flyer image.** When a date or time only appears on the flyer, the draft says *No date found* and you type it in.
- **Facebook Pages aren't checked.** Reading other Pages needs Meta's "Page Public Content Access" approval, which isn't available for this kind of app.
- **Drafts are public.** `scout/drafts.json` and the flyers are visible on the website, as is the review page (it's hidden from Google). They only contain what venues already posted publicly.

## Running it on your Mac (optional)

Put the token and ID in `agent_config.ini` under `[meta_api]` (`page_access_token` and `instagram_account_id`), then run:

```bash
python3 tools/event_scout.py
```

To preview without saving anything, add `--dry-run`.
