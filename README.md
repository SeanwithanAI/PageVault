<div align="center">

<img src="static/favicon.svg" width="72" height="72" alt="PageVault logo">

# PageVault

**A private app portal for your own HTML apps, self-hosted on TrueNAS or Docker**

![Version](https://img.shields.io/badge/version-2026--12--19--mk2-2563eb)
![Python](https://img.shields.io/badge/python-3.12%20·%20stdlib%20only-3776AB)
![TrueNAS SCALE](https://img.shields.io/badge/TrueNAS%20SCALE-24.10%2B-0095D5)
![Docker](https://img.shields.io/badge/docker-ghcr.io%2Fseanwithanai%2Fpagevault-2496ED)
![Dependencies](https://img.shields.io/badge/dependencies-none-16a34a)

*by SeanwithanAI*

</div>

![The PageVault home dashboard: greeting, clock and weather, quick stats, recently opened apps and the app grid](docs/screenshots/launcher.png)

---

## Overview

PageVault turns single-file HTML apps (A Better Ledger, A Better PTO Tracker, A Better Maintenance Tracker…) into a private, multi-user web portal on your own server.

- **You (admin)** upload apps or pull them from GitHub, give each one a name, logo and link, create accounts, and decide who can use what.
- **Everyone else** signs in and picks from their apps. Whatever an app saves is stored **on your NAS**, separately for each person, and follows them to any device.

It's one Python file and a `static/` folder, using only the Python standard library. It ships as a ready-made image, `ghcr.io/seanwithanai/pagevault`, rebuilt automatically with every release, so there's nothing to build and updates are one click.

## Screenshots

| Manage apps (admin) | On a phone |
|---|---|
| ![Manage apps: each app with its logo, description, who can use it, version and link](docs/screenshots/manage-apps.png) | ![The launcher on a phone](docs/screenshots/phone.png) |

![Updates tab: each app's installed version compared with the newest one in GitHub](docs/screenshots/updates.png)

<sub>Screenshots use example accounts.</sub>

## Features

### For everyone
- **App launcher.** A tile for each app they're allowed to use, with its logo and description. Works on phones, tablets and desktops.
- **Home and app switcher inside every app.** A small round button floats at the edge of each app. Tap it to go back to the PageVault home page or jump straight to another app (in the person's launcher order, with their favorites first and hidden apps left out). Drag it anywhere and it snaps to the nearest side, and the spot is remembered for that person. It uses its own isolated styles, so it never changes an app's look, and it's hidden when printing.
- **Sort and arrange.** Each person can search their apps, sort them (*My order*, *Name A–Z*, *Recently opened*, *Most opened*), and tap **Arrange** to drag apps into their own order (or move them with ‹ ›), pin favorites to the top with ★, and hide apps they don't use. It's saved to their account, so it's the same on every device.
- **Standalone versions note.** Small print at the bottom of the launcher points to the GitHub repositories for anyone who wants to run the apps on their own, without PageVault.
- **Date, time and weather.** The bottom of the launcher shows the date, a live clock and today's weather: temperature, conditions, high/low, chance of rain, wind and sunrise/sunset. Each person sets their own city or ZIP code (°F/°C and a 12/24-hour clock too). The server fetches the weather from [Open-Meteo](https://open-meteo.com) (free, no key) and caches it for 15 minutes, so the TrueNAS app needs internet access, which it already uses for GitHub updates.
- **Their own data.** Each person's data in each app is private to them.
- **Shared with someone.** Apps can also keep data that a few people use together, such as a household budget in A Better Ledger. Each person still signs in with their own account; one invites the other by username from inside the app, and changes show up for both.
- **Bank sync.** Apps can read bank and credit card transactions through [SimpleFIN Bridge](https://bridge.simplefin.org) (read-only, $15 a year). PageVault keeps each person's bank key on the server, encrypted, and never sends it to a browser.
- **Backups.** Each app's ⋯ menu lets a person **export, restore or erase** their own data.
- **Download everything.** **Account → Download everything** gives one .zip with every app a person can open: each app as an HTML file that works on its own, their saved data (in the same format the ⋯ menu imports), their attachments and the shared spaces they belong to.
- **Own password.** New accounts must choose their own password at first sign-in.

### For admins
| Tab | What it does |
|---|---|
| **Manage apps** | Upload an `.html` file or a `.zip` of a whole site. Set the name, logo, description and link, and choose who can use it: selected people, everyone signed in, anyone with the link, or hidden while testing. Upload new versions without losing anyone's data. |
| **People** | Add accounts with a temporary password, choose each person's apps, reset passwords, promote or demote admins, and turn self sign-up on or off (off by default). |
| **Updates** | Watch one or more **private GitHub repos** and install new app versions automatically or with one tap. Roll back to any older version. Reminds you before the GitHub token expires. |
| **Account** | Change your password. |

### Built for reliable data
- **The server is the only copy** (see [Where app data is stored](#where-app-data-is-stored)). Browser storage (`localStorage`, IndexedDB, cookies, Cache Storage) is blocked inside apps. Apps that use `localStorage` work unchanged, because it's redirected to the server. Nothing is left in a browser to go out of sync.
- **Conflict protection.** Every saved value has a version. A stale tab or device can't overwrite newer data; it's asked to reload instead.
- **Saves on close.** Changes made right before a tab closes still reach the server.
- **Attachments.** Apps can store files such as receipts and PDFs, with no size limit by default.

## Where app data is stored

Where an app saves depends on **how it's opened**. It's always one place or the other, never both.

| How the app is opened | Where its data is saved | What the app shows |
|---|---|---|
| **Through PageVault** (from the launcher or an `/a/<app>/` link) | **On the server only**, in the `data` dataset, separately for each signed-in person. Nothing is kept in the browser, so it follows you to any device. | **Saved to your server** |
| **On its own** (the `.html` file opened directly in a browser) | **In that browser on that device only.** Other devices and other browsers won't see it. | **Saved on this device only** |

- **Signed out:** visitors to an app shared as *Anyone with the link* can use it, but nothing they do is saved.
- **Backup reminders:** inside PageVault the apps don't nag for backups, because the server keeps the data. Opened on their own, they remind you to download a backup now and then.
- **Moving data between the two:** use the app's own **Export / Back up** on one side and **Import / Restore** on the other. In PageVault, each app's **⋯** menu also has **Export my data** and **Import my data from a backup**.
- **Current versions with the status label:** A Better Ledger mk6+, A Better PTO Tracker mk4+, A Better Maintenance Tracker mk14+.

## Opening PageVault on your devices

Every app in PageVault runs from your server, so it works the same on every device and your data follows you.

- **iPhone and iPad:** open your PageVault address in **Safari** and sign in. Tap **Share** (on iOS 26, tap **•••** first, then **Share**), scroll down, and tap **Add to Home Screen**. If it isn't listed, tap **Edit Actions** at the bottom and add it. Do the same from inside any app (for example `/a/a-better-ledger/`) to give that app its own home-screen icon.
- **Android:** open PageVault in Chrome, sign in, then tap **⋮ → Add to Home screen** (or **Install app**). This also works from inside any app.
- **Desktop:** bookmark your PageVault address. In Chrome or Edge you can also use **⋮ → Cast, save and share → Install page as app** to give an app its own window.

Away from home, you'll need a way to reach your server, such as a VPN back to your home network.

## Installation

Pick **TrueNAS** or **Docker**. Both use the same ready-made image and both get updates the same easy way.

### TrueNAS SCALE (24.10+)

This server uses two datasets, created with the **Apps** dataset preset:

| Dataset | Holds |
|---|---|
| `Storage/Configs/PageVault/apps` | Uploaded HTML apps |
| `Storage/Configs/PageVault/data` | Accounts and everyone's saved data. **Snapshot this one.** |

1. **Install the app.** Go to **Apps → Discover Apps → ⋮ → Install via YAML**, name it `pagevault`, and paste [`truenas-app.yaml`](truenas-app.yaml). Change the dataset paths if yours differ.
2. **Open it.** Go to `http://<truenas-ip>:8090`. The first account created becomes the admin.
3. **Connect GitHub (optional).** In **Updates**, list your app repos and click **Add as new app** on each.

**If it won't start:** check **Apps → pagevault → Logs**. "Permission denied" means the `apps` user can't use a dataset. Fix it with **Datasets → Edit Permissions**.

### Docker (any Linux PC, Raspberry Pi, NAS…)

1. Make a folder (for example `~/pagevault`) and save [`docker-compose.yml`](docker-compose.yml) in it.
2. In that folder, run:
   ```sh
   docker compose up -d
   ```
3. Open `http://<this-computer's-ip>:8090`. The first account created becomes the admin.

Your data is kept in Docker volumes named `pagevault-data` and `pagevault-apps`, so it survives updates and restarts. The compose file also shows how to use plain folders instead. Works on regular PCs (amd64) and Raspberry Pi / ARM (arm64).

Prefer one command? This does the same thing:

```sh
docker run -d --name pagevault --restart unless-stopped -p 8090:8080 \
  -v pagevault-data:/data -v pagevault-apps:/apps ghcr.io/seanwithanai/pagevault:latest
```

## Updating PageVault

Every PageVault release is published as a new image. Your apps and data live outside it and are never touched by an update.

**TrueNAS:** when a release is out, **Apps → Installed** shows **Update available** on `pagevault` (TrueNAS checks for you). Click the app, then **Update**. The new version number appears next to the PageVault name on the home screen. If the badge doesn't appear, make sure **Apps → Configuration → Settings → Check for docker image updates** is on. TrueNAS only checks every so often. To update right away: **Apps → Configuration → Manage Container Images → Pull Image**, enter `ghcr.io/seanwithanai/pagevault` with tag `latest`, then open the app and **Stop** and **Start** it. (Don't add `pull_policy: always` to the YAML: TrueNAS would then need internet every time it starts PageVault, so it could fail to start after a reboot or during an outage.)

**Works offline.** PageVault starts and runs with no internet connection: sign-in, the home screen and all your apps and data are served from your server. Only the weather and GitHub app updates need internet, and they show a short message until it's back.

**Docker, by hand:** in the folder with `docker-compose.yml`:

```sh
docker compose pull && docker compose up -d
```

**Docker, automatically:** open `docker-compose.yml`, remove the `#` in front of the `watchtower` section, and run `docker compose up -d` again. It checks once a day at 4 AM and updates only PageVault.

**Pinning or rolling back:** each release is also tagged with its version, e.g. `ghcr.io/seanwithanai/pagevault:2026-11-16-mk1`. Use that instead of `latest` to stay on one version.

### Moving an existing TrueNAS install to the image

Older installs ran the code from a `code` dataset and were updated with `git pull`. To switch:

1. **Apps → Installed → pagevault → Edit**, replace the YAML with the new [`truenas-app.yaml`](truenas-app.yaml), and **Save**.
2. Check PageVault opens and shows version **2026-11-16 mk1** or newer.

Accounts, apps and data stay exactly where they were. The `code` dataset isn't used anymore; delete it once you're happy.

## App updates from GitHub

PageVault reads app names and versions from file names:

```
A-Better-PTO-Tracker-2026-11-11-mk3.html             →  A Better PTO Tracker · 2026-11-11 mk3
A_Better_Ledger_2026-11-11_mk6_by_SeanwithanAI.html   →  A Better Ledger · 2026-11-11 mk6
A_Better_Ledger_2026-11-12_by_SeanwithanAI.html       →  A Better Ledger · 2026-11-12
```

Each new version is a new file in the app's repo. The newest date wins; on the same day, `mk1` is newer than the plain date, `mk2` newer than `mk1`, and so on. Updates keep the app's link, name, logo, access and everyone's data. With **Install updates automatically** on, PageVault checks on the schedule you choose.

## Writing apps for PageVault

- **Paths:** use relative paths (`assets/app.js`, not `/assets/app.js`).
- **Saving data:** `localStorage` is saved to the server automatically; nothing else is needed. `sessionStorage` works but isn't saved.
- **Extra API:** `window.PageStore` is available for more control.

```js
PageStore.setJSON("trips", list);              // save any JSON value
const list = PageStore.getJSON("trips", []);   // read it back
await PageStore.flush();                       // wait until it's on the server
PageStore.pending / PageStore.conflicted       // save status
const f = await PageStore.files.put(file);     // store an attachment
img.src = PageStore.files.url(f.id);           // show it
PageStore.user                                 // signed-in username
PageStore.persistent                           // false for signed-out visitors
const owned = await PageStore.relay(url);      // fetch an allowed outside service through the server
const art = await PageStore.relay(url, {auth: key}); // SteamGridDB only: sends your key as a Bearer token

// shared spaces: data a few people use together in this app
const {spaces, me} = await PageStore.shared.list();  // yours and invitations: {id, name, owner, me:'member'|'invited', members}
const {id} = await PageStore.shared.create("Our household");
await PageStore.shared.invite(id, "alex");          // they accept with PageStore.shared.accept(id)
await PageStore.shared.put(id, {"t:42": json}, ["t:41"]);    // save and remove keys (last save wins per key)
const {items, gone, ver} = await PageStore.shared.get(id, lastVer); // everything changed after lastVer

// links: small values your own apps share with each other (one app puts, another gets)
await PageStore.links.put("study-plan", JSON.stringify(plan));   // up to 1 MB of text
const {value, updated, from} = await PageStore.links.get("study-plan");  // value is null if nothing was shared

// bank sync through SimpleFIN (read-only); the bank key stays on the server
await PageStore.bank.connect(setupToken);          // a setup token from the SimpleFIN Bridge
const {accounts} = await PageStore.bank.fetch({start: unixSeconds}); // accounts with balances and transactions
```

**Links (`PageStore.links`).** A link is a named piece of text (up to 1 MB) that belongs to one person and that all of their apps can read and change, so one app can hand something to another. Names are lowercase letters, digits, dots, dashes and underscores. Other people never see them. `get` also says when it was last saved and which app saved it.

**Shared spaces (`PageStore.shared`).** Each space belongs to one app. A member invites someone by their PageVault username (they must be able to open the app), and that person accepts from inside the app. Members can read and change everything in the space; anyone can leave, and the person who set it up can remove others. A space with no members left is deleted. Every change gets the space's next version number, so an app can ask for just what changed.

**Bank sync (`PageStore.bank`).** The person pastes a SimpleFIN setup token; PageVault claims it and keeps the access key in the database, encrypted with `secret.key`. Only `*.simplefin.org` addresses are used. Each person has their own connection, and PageVault stops at 24 updates a day per person (SimpleFIN's own limit).

**Relay (`PageStore.relay`).** Some services, such as Steam's Web API, only answer servers, and some browsers (Brave on iPhone) block an app's own requests. `PageStore.relay(url)` asks PageVault to fetch the address and hand back the JSON. It only reaches these services:

| Service | Allowed |
|---|---|
| Steam Web API (`api.steampowered.com`) | Owned games, recently played games, player summaries, vanity-name lookup |
| RAWG game database (`api.rawg.io`) | Game, genre, tag, platform, developer, publisher, store and creator lookups |
| SteamGridDB (`www.steamgriddb.com`) | Game search and box-art (grid) lookups. The app passes the person's own key with `PageStore.relay(url, {auth: key})`; it's sent only to SteamGridDB. |
| Open Food Facts (`world.openfoodfacts.org`) | Barcode lookups and food search |
| USDA FoodData Central (`api.nal.usda.gov`) | Food search and food details (the app passes its own key in the address) |
| NIH Dietary Supplement Label Database (`api.ods.od.nih.gov`) | Supplement barcodes, search and Supplement Facts labels |
| Open Library (`openlibrary.org`) | Book search, book details and ISBN lookups |
| Google Books (`www.googleapis.com`) | Book search and book details (only the Books API) |

Only signed-in people can use it, only with GET, and it's limited to `RELAY_PER_MIN` requests a minute per person. Nothing is stored, and the address (which may contain an API key) isn't written to the log.

## Configuration

Set in the `environment:` section of `truenas-app.yaml`:

| Variable | Default | Purpose |
|---|---|---|
| `STORE_QUOTA_MB` | 0 (no limit) | Saved data and files allowed per person |
| `MAX_VALUE_MB` | 0 (no limit) | Largest single saved value (each app's main save) |
| `MAX_FILE_MB` | 0 (no limit) | Largest attachment (pictures, receipts…) |
| `MAX_UPLOAD_MB` | 0 (no limit) | Largest app upload or data import |
| `MAX_IMAGE_MB` | 25 | Largest app image file (photos are shrunk to 512 px in the browser first) |
| `SESSION_DAYS` | 30 | How long a sign-in lasts |
| `VIEW_TOKEN_HOURS` | 24 | How long an open app keeps saving before it needs a reload |
| `COOKIE_SECURE` | 0 | Set to `1` when served over HTTPS |
| `RELAY_PER_MIN` | 600 | Relay requests allowed per person per minute |
| `STANDALONE_URL` | `https://github.com/SeanwithanAI?tab=repositories` | Where the launcher's “Want the standalone versions?” note links. Set it to an empty value to hide the note. |

By default there's **no limit** on how much people save: the only limit is the free space on the `data` dataset. Attachments are streamed straight to disk, so big files don't use extra memory. If the NAS ever runs out of space, PageVault says so plainly and nothing already saved is affected. To set a cap, give the variable a number in MB, for example `STORE_QUOTA_MB: "500"`.

**Remote access:** PageVault speaks plain HTTP. For access away from home, use Tailscale, a Cloudflare Tunnel or a reverse proxy with HTTPS, and set `COOKIE_SECURE: "1"`. Don't expose the port directly to the internet.

## Security

- Every app runs in a **browser sandbox with its own isolated origin**. Apps can't read the sign-in cookie, call admin functions, or touch another app's or person's data.
- Passwords are hashed with **scrypt**. Sign-in is rate-limited, admin actions are protected against cross-site requests, and admin checks are enforced on the server.
- Zip uploads are checked for unsafe paths and zip bombs. Logos and attachments are type-checked and served sandboxed.
- The GitHub token is stored only in the `data` dataset and is never sent to browsers.
- Bank sync keys are encrypted with `secret.key` (so losing that file means connecting the bank again), are only sent to SimpleFIN, and are never sent to browsers.
- Shared spaces only let in people who were invited and accepted, and only through the app the space belongs to.
- Weather lookups go from the server to Open-Meteo with only the rounded coordinates of the place a person picked. A person's location is saved only in their own launcher settings, and browsers never contact the weather service directly.

## Backups

Snapshot the **`data`** dataset; it holds `pagevault.db`, `secret.key` and attachments. Snapshot **`apps`** too, or simply re-install apps from GitHub. People can also export their own data from each app's ⋯ menu.

## Project structure

```
server.py            the whole server (Python standard library)
static/
  app.html, app.js   dashboard: launcher, Manage apps, People, Updates, Account
  login.html/.js     sign-in, first-run admin setup
  sdk.js             injected into every app: server storage, files, conflict protection
  style.css          styles (light and dark)
  favicon.svg        logo
  splash.js          plays the logo intro once per visit
  icon-*.png, apple-touch-icon.png, manifest.webmanifest   home-screen icons for phones
truenas-app.yaml     TrueNAS "Install via YAML" definition
docker-compose.yml   Docker setup (with optional automatic updates)
Dockerfile           how the image is built
.github/workflows/   builds and publishes the image on every release
docs/screenshots/    README images
```

## Changelog

| Version | Notes |
|---|---|
| **2026-12-19 mk2** | **Download everything.** A new **Download everything** button under **Account → Your data** downloads one .zip with every app you can open. Each app gets its own folder with the app as an HTML file you can open without PageVault, your saved data as `data.json` (import it back from the app's **⋯** menu), your attachments, and any shared spaces you're part of. It also includes a README explaining what's inside. Each person only gets their own data. |
| **2026-12-19 mk1** | **Easier-to-see Done button.** While arranging apps, the **Done** button used dark text on a blue background, which blended in (especially in dark mode). It now uses the same text color as the other buttons, with a blue outline and tint so it still stands out. |
| **2026-12-19** | **Bank sync waits for slow banks.** When a browser has to use PageVault's fallback way of sending requests (often on iPhone), it used to give up after 15 seconds, and SimpleFIN can take longer than that when it refreshes several banks, so bank sync showed **no answer from the server** even though the update went through. Bank updates now wait up to 2½ minutes (SimpleFIN itself gets 2 minutes), and an answer is kept for 10 minutes, so asking again after a dropped connection gets the same answer without using another of the day's updates. |
| **2026-12-15** | **Fixes.** Checking for and installing app updates is much faster: all repos are checked at the same time, and installing an app only downloads that app instead of listing every repo twice. Signing out, signing in and saving no longer hang while an update check runs (the check used to hold the database until GitHub answered). Sign out responds right away, and Back afterwards no longer shows the previous person's home screen. App images: phone photos are shrunk to 512 px before uploading, so they no longer fail as too large; the image is saved first, so a failed image doesn't leave a half-saved edit. Edit dialogs show **Saving…** and can't be saved twice, and Save works on older iPhones. **People → Apps** now lists every app, including ones open to everyone and admin-only ones, with how to change them. |
| **2026-12-14** | **Apps can share with each other.** A new `PageStore.links` lets one of your apps share a small value that your other apps can read, for example A Better Language Tracker sharing your study plan so A Better Life Tracker's week follows your study mode. Links belong to one person: only that person's own apps can read or change them. |
| **2026-12-12** | **Book lookups through the relay.** Apps can now look up books on Open Library (search, book details, ISBNs) and Google Books through `PageStore.relay`, so A Better Book Tracker's **Find books** works in PageVault, including in browsers that block an app's own requests. |
| **2026-12-09** | **Shared spaces and bank sync for apps.** Apps can keep data that a few people use together: one person invites another by username from inside the app, and changes show up for both. A Better Ledger uses this to share accounts and a household budget with a partner. Apps can also bring in bank and credit card transactions through SimpleFIN Bridge (read-only); the bank key stays on the server, encrypted. |
| **2026-11-30 mk5** | **Logo intro.** Opening PageVault plays a short, warm animation of the logo (the tiles pop in, the vault dial turns into place), then fades into the home screen. It plays once per visit, not on every reload, and is reduced to a simple fade if your device is set to reduce motion. |
| **2026-11-30 mk4** | **New logo**: app tiles with a vault dial, in the dashboard's blue-to-violet colors. Adding PageVault to a phone's home screen now shows the logo as a proper app icon. |
| **2026-11-30 mk3** | **New home screen.** PageVault now looks like an app suite: a sidebar on computers and a bottom tab bar on phones, a dashboard with a greeting, the clock and weather, quick stats (your apps, most used, saved data, and for admins people and app updates), a **Jump back in** row of recently opened apps, and redesigned app cards. Press **/** or **Ctrl+K** to search apps. Refreshed sign-in page. Light and dark mode. |
| **2026-11-30 mk2** | The relay can look up supplements for A Better Food Tracker in the **NIH Dietary Supplement Label Database**: barcodes, search and Supplement Facts labels, so vitamins and probiotics scan in browsers that block an app's own requests inside PageVault (Brave on iPhone). |
| **2026-11-30 mk1** | The relay can look up foods for A Better Food Tracker: barcodes and search on **Open Food Facts**, and search on **USDA FoodData Central**. Browsers that block an app's own requests inside PageVault (Brave on iPhone) can now scan barcodes and search foods there too. |
| **2026-11-30** | The PageVault button inside an app opens its menu on the first tap on phones. Before, the menu could close again right away (or a tap could land on a link in it), so it took several tries. |
| **2026-11-16 mk3** | Attachments are sent a piece at a time when opened or downloaded, so big files don't have to fit in memory. Works with the Ledger's backups that now include attachments (A Better Ledger 2026-11-16 mk4). |
| **2026-11-16 mk2** | **No storage limits.** People can save as much data and as many attachments as the NAS has room for: the 200 MB per person, 10 MB per save, 25 MB per file and 100 MB upload limits are gone (they can still be set if you want one). The home screen shows how much you've saved without an "of" limit. A clear message if the NAS runs out of space. **Existing installs:** remove the `MAX_UPLOAD_MB` and `STORE_QUOTA_MB` lines from the app's YAML, or the old limits stay in place. |
| **2026-11-16 mk1** | PageVault is now a ready-made image (`ghcr.io/seanwithanai/pagevault`), built automatically with every release. TrueNAS shows **Update available** and updates with one click, with no shell or `git pull`. New Docker setup (`docker-compose.yml`) with optional automatic updates. The `code` dataset is no longer needed; see [Moving an existing TrueNAS install](#moving-an-existing-truenas-install-to-the-image). |
| **2026-11-16** | The update check skips each repo's `docs/` folder and `index.html`, so an app's GitHub Pages copy doesn't show up as a separate app. |
| **2026-11-15** | An app's **app + data** zip now always contains the exact installed file, even when the app has been open longer than its 24-hour link (it used to fall back to the browser's own copy of the page). |
| **2026-11-14 mk6** | Apps can fetch their installed file for their **app + data** zip download. |
| **2026-11-14 mk5** | Apps can offer **Download this app**: PageVault hands over the app's file exactly as installed, under its original name (single-file apps only). |
| **2026-11-14 mk4** | Removed the imports folder added in mk3 (retro handheld playtime is now imported by hand in the tracker). If you added `IMPORTS_DIR` or an `imports` volume to the app's YAML, you can take them out. |
| **2026-11-14 mk3** | Imports folder for automatic Cocoon playtime (removed in mk4). |
| **2026-11-14 mk2** | Relay can reach SteamGridDB (box art) with the person's own key, which is sent only to SteamGridDB and never logged. |
| **2026-11-14 mk1** | Relay for apps (`PageStore.relay`): signed-in apps can fetch Steam's Web API and RAWG through the server, including in Brave on iPhone. Used by A Better Backlog Tracker for automatic Steam playtime sync. |
| **2026-11-14** | A home and app-switcher button inside every app (drag to move, position saved per person). Note at the bottom of the launcher linking to the standalone versions on GitHub (`STANDALONE_URL`). |
| **2026-11-13** | Launcher: search, sort (My order, Name A–Z, Recently opened, Most opened), **Arrange** mode (drag or ‹ › to reorder, ★ to pin to the top, Hide/Show), saved per person on the server. New date, time and weather bar at the bottom (Open-Meteo, set by city or ZIP, °F/°C, 12/24-hour). New tables `user_prefs` and `app_usage` are added automatically. |
| **2026-11-12** | Version numbering: the first release of a day is just the date, then `mk1`, `mk2`… for later releases that day. PageVault now sorts these correctly (a plain date comes before that day's `mk1`). |
| **2026-11-11 mk5** | The PageVault version is now shown to everyone (next to the PageVault name on the home screen), not just admins. |
| **2026-11-11 mk4** | Fix for **Brave on iPhone**: its blocker refuses requests from inside apps (*"WKWebView API client did not respond to this postMessage"*), so nothing saved. Apps now fall back to a background form submission when that happens, with the same conflict protection, attachments and error messages. Other browsers are unchanged. |
| **2026-11-11 mk3** | Save problems now say what went wrong: *"The server couldn't save your change (error 500: …)"* when the server refuses, *"Can't reach the server (no connection …)"* when the request never arrives, and a separate message when access is refused. Details are also written to the browser console. |
| **2026-11-11 mk2** | Fix: apps could get stuck showing *"Can't reach the server"* (seen in Brave/Chrome on phones) when a save contained characters like "–" or emoji. The size limit for saves made while a tab closes is now measured in bytes, and if the browser refuses one it's resent normally. |
| **2026-11-11 mk1** | First release. App launcher, admin portal (apps, people, logos, access), per-person server storage with conflict protection, attachments, GitHub updates for apps across several repos, token expiry reminders, forced password change at first sign-in. |

---

<div align="center"><sub>PageVault · by SeanwithanAI</sub></div>
