#!/usr/bin/env python3
"""
PageVault - a tiny self-hosted home for your HTML pages.

* Sign in (multi-user, first account becomes admin)
* Upload a single .html file or a .zip of a whole site
* Admins upload apps and create accounts; people sign in and pick from their apps
* Every app gets a stable link:  /a/<app-name>/
* Pages can save data on the server, kept separately for each signed-in user.
  Pages that use localStorage work unchanged - it is transparently redirected
  to server storage.

Pure Python standard library. No pip installs needed.
"""
import base64
import calendar
import errno
import hashlib
import hmac
import json
import mimetypes
import os
import re
import secrets
import shutil
import sqlite3
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

VERSION = "2026-12-19-mk2"   # bump with every update: the date; a second release that day is "mk1", then mk2, mk3...
LINK_MAX = 1 << 20   # biggest value one app can share with the person's other apps (PageStore.links)

# --------------------------------------------------------------------------- config
DATA_DIR = os.environ.get("DATA_DIR", "/data")
HOST = os.environ.get("HOST", "0.0.0.0")
PORT = int(os.environ.get("PORT", "8080"))
# Size limits in MB. 0 (the default for people's data) means no limit: the only limit is the
# free space on the data dataset. Set a number to cap it, e.g. STORE_QUOTA_MB=500.
NO_LIMIT = 1 << 62


def env_mb(name, default):
    try:
        v = float(os.environ.get(name, default) or 0)
    except ValueError:
        v = float(default)
    return int(v * 1024 * 1024) if v > 0 else NO_LIMIT


MAX_UPLOAD = env_mb("MAX_UPLOAD_MB", "0")
MAX_UNZIPPED = int(os.environ.get("MAX_UNZIPPED_MB", "500")) * 1024 * 1024
MAX_ZIP_FILES = int(os.environ.get("MAX_ZIP_FILES", "5000"))
STORE_QUOTA = env_mb("STORE_QUOTA_MB", "0")
# "Want the standalone versions?" link at the bottom of the launcher (blank hides it)
STANDALONE_URL = os.environ.get("STANDALONE_URL", "https://github.com/SeanwithanAI?tab=repositories")
MAX_VALUE = env_mb("MAX_VALUE_MB", "0")
COOKIE_SECURE = os.environ.get("COOKIE_SECURE", "0") == "1"
SESSION_DAYS = int(os.environ.get("SESSION_DAYS", "30"))
VIEW_TOKEN_HOURS = int(os.environ.get("VIEW_TOKEN_HOURS", "24"))

APP_DIR = os.path.dirname(os.path.realpath(__file__))
STATIC_DIR = os.path.join(APP_DIR, "static")
# Apps (uploaded HTML) and user data can live on different datasets if you like.
PAGES_DIR = os.environ.get("APPS_DIR") or os.path.join(DATA_DIR, "pages")
TMP_DIR = os.path.join(PAGES_DIR, ".tmp")  # same filesystem as PAGES_DIR so swaps are atomic
ICON_DIR = os.path.join(PAGES_DIR, ".icons")  # custom app images
FILES_DIR = os.path.join(DATA_DIR, "files")   # files apps save for each person (e.g. receipts)
MAX_FILE = env_mb("MAX_FILE_MB", "0")
MAX_ICON = env_mb("MAX_IMAGE_MB", "25")   # the page shrinks photos to 512 px first; this only catches odd files
ICON_TYPES = {"png": "image/png", "jpg": "image/jpeg", "gif": "image/gif",
              "webp": "image/webp", "svg": "image/svg+xml"}
DB_PATH = os.path.join(DATA_DIR, "pagevault.db")

GITHUB_API = os.environ.get("GITHUB_API", "https://api.github.com").rstrip("/")

COOKIE = "pv_session"
USERNAME_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{1,31}$")
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
VISIBILITIES = ("private", "selected", "users", "public")

# Uploaded pages run in a sandbox with an opaque origin, so they can never
# touch the dashboard, your session cookie, or another page's data.
PAGE_CSP = ("sandbox allow-scripts allow-forms allow-popups "
            "allow-popups-to-escape-sandbox allow-modals allow-downloads")
APP_CSP = ("default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; "
           "script-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")

for ext, typ in ((".wasm", "application/wasm"), (".mjs", "text/javascript"),
                 (".js", "text/javascript"), (".webmanifest", "application/manifest+json"),
                 (".svg", "image/svg+xml"), (".json", "application/json"),
                 (".woff2", "font/woff2"), (".woff", "font/woff")):
    mimetypes.add_type(typ, ext)

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL, pw TEXT NOT NULL,
  is_admin INTEGER NOT NULL DEFAULT 0, must_change INTEGER NOT NULL DEFAULT 0,
  created INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS sessions(
  token TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  expires INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS pages(
  id INTEGER PRIMARY KEY, owner_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
  slug TEXT NOT NULL UNIQUE, title TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
  visibility TEXT NOT NULL DEFAULT 'selected',
  entry TEXT NOT NULL, files INTEGER NOT NULL DEFAULT 0, bytes INTEGER NOT NULL DEFAULT 0,
  created INTEGER NOT NULL, updated INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS page_access(
  page_id INTEGER NOT NULL REFERENCES pages(id) ON DELETE CASCADE,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  PRIMARY KEY(page_id, user_id));
CREATE TABLE IF NOT EXISTS kv(
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  page_id INTEGER NOT NULL REFERENCES pages(id) ON DELETE CASCADE,
  k TEXT NOT NULL, v TEXT NOT NULL, updated INTEGER NOT NULL, ver INTEGER NOT NULL DEFAULT 1,
  PRIMARY KEY(user_id, page_id, k));
CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY, v TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS page_files(
  id TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  page_id INTEGER NOT NULL REFERENCES pages(id) ON DELETE CASCADE,
  name TEXT NOT NULL, type TEXT NOT NULL, size INTEGER NOT NULL, created INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS user_prefs(
  user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE, v TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS app_usage(
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  page_id INTEGER NOT NULL REFERENCES pages(id) ON DELETE CASCADE,
  opens INTEGER NOT NULL DEFAULT 0, last INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY(user_id, page_id));
CREATE TABLE IF NOT EXISTS update_log(
  id INTEGER PRIMARY KEY, ts INTEGER NOT NULL, page_id INTEGER, title TEXT NOT NULL,
  version TEXT NOT NULL, path TEXT NOT NULL, how TEXT NOT NULL);CREATE TABLE IF NOT EXISTS spaces(
  id INTEGER PRIMARY KEY, page_id INTEGER NOT NULL REFERENCES pages(id) ON DELETE CASCADE,
  name TEXT NOT NULL, owner_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
  created INTEGER NOT NULL, seq INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS space_members(
  space_id INTEGER NOT NULL REFERENCES spaces(id) ON DELETE CASCADE,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  status TEXT NOT NULL DEFAULT 'member', invited_by INTEGER, since INTEGER NOT NULL,
  PRIMARY KEY(space_id, user_id));
CREATE TABLE IF NOT EXISTS space_kv(
  space_id INTEGER NOT NULL REFERENCES spaces(id) ON DELETE CASCADE,
  k TEXT NOT NULL, v TEXT NOT NULL, updated INTEGER NOT NULL, ver INTEGER NOT NULL, by_user INTEGER,
  PRIMARY KEY(space_id, k));
CREATE TABLE IF NOT EXISTS space_gone(
  space_id INTEGER NOT NULL REFERENCES spaces(id) ON DELETE CASCADE,
  k TEXT NOT NULL, ver INTEGER NOT NULL, PRIMARY KEY(space_id, k));
CREATE TABLE IF NOT EXISTS user_links(
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  name TEXT NOT NULL, v TEXT NOT NULL, updated INTEGER NOT NULL,
  from_page INTEGER REFERENCES pages(id) ON DELETE SET NULL,
  PRIMARY KEY(user_id, name));
CREATE TABLE IF NOT EXISTS bank_links(
  user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
  enc TEXT NOT NULL, created INTEGER NOT NULL, last INTEGER NOT NULL DEFAULT 0, calls TEXT NOT NULL DEFAULT '[]');
CREATE TABLE IF NOT EXISTS bank_cache(
  user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
  at INTEGER NOT NULL, start INTEGER NOT NULL, pending INTEGER NOT NULL, body TEXT NOT NULL);
"""


class HTTPError(Exception):
    def __init__(self, code, msg):
        super().__init__(msg)
        self.code, self.msg = code, msg


# --------------------------------------------------------------------------- helpers
def db():
    c = sqlite3.connect(DB_PATH, timeout=30)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys=ON")
    return c


def init_storage():
    for d in (DATA_DIR, PAGES_DIR, TMP_DIR, ICON_DIR, FILES_DIR):
        os.makedirs(d, exist_ok=True)
    for name in os.listdir(TMP_DIR):  # leftovers from a crash
        shutil.rmtree(os.path.join(TMP_DIR, name), ignore_errors=True)
    c = db()
    c.execute("PRAGMA journal_mode=WAL")
    c.executescript(SCHEMA)
    # upgrade databases created by earlier versions
    for table, col, ddl in (("users", "must_change", "INTEGER NOT NULL DEFAULT 0"),
                            ("kv", "ver", "INTEGER NOT NULL DEFAULT 1"),
                            ("pages", "icon", "TEXT NOT NULL DEFAULT ''"),
                            ("pages", "source_key", "TEXT NOT NULL DEFAULT ''"),
                            ("pages", "source_path", "TEXT NOT NULL DEFAULT ''"),
                            ("pages", "source_sha", "TEXT NOT NULL DEFAULT ''"),
                            ("pages", "source_version", "TEXT NOT NULL DEFAULT ''")):
        if col not in [r[1] for r in c.execute("PRAGMA table_info(%s)" % table)]:
            c.execute("ALTER TABLE %s ADD COLUMN %s %s" % (table, col, ddl))
    c.commit()
    c.close()
    key = os.path.join(DATA_DIR, "secret.key")
    if not os.path.exists(key):
        with open(key, "wb") as f:
            f.write(secrets.token_bytes(32))
        os.chmod(key, 0o600)
    with open(key, "rb") as f:
        return f.read()


SECRET = b""


def now():
    return int(time.time())


def next_ver(old):
    """Version stamp for a saved value: always increases, never reused after a delete."""
    return max((old or 0) + 1, int(time.time() * 1000))


def hash_pw(pw):
    salt = secrets.token_bytes(16)
    h = hashlib.scrypt(pw.encode(), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)
    return "scrypt$%s$%s" % (salt.hex(), h.hex())


def check_pw(pw, stored):
    try:
        _, salt, h = stored.split("$")
        calc = hashlib.scrypt(pw.encode(), salt=bytes.fromhex(salt), n=2 ** 14, r=8, p=1, dklen=32)
        return hmac.compare_digest(calc.hex(), h)
    except Exception:
        return False


def b64(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def make_view_token(uid, pid):
    payload = "%d.%d.%d" % (uid, pid, now() + VIEW_TOKEN_HOURS * 3600)
    sig = b64(hmac.new(SECRET, payload.encode(), hashlib.sha256).digest()[:18])
    return payload + "." + sig


def token_expiry(tok):
    """When a view token (already checked by parse_view_token) stops being valid, as a Unix time."""
    try:
        return int(tok.split(".")[2])
    except (IndexError, ValueError):
        return 0


def parse_view_token(tok):
    """Returns (uid, pid, expired) or None if forged."""
    parts = tok.split(".")
    if len(parts) != 4 or not all(p.isdigit() for p in parts[:3]):
        return None
    payload = ".".join(parts[:3])
    good = b64(hmac.new(SECRET, payload.encode(), hashlib.sha256).digest()[:18])
    if not hmac.compare_digest(good, parts[3]):
        return None
    return int(parts[0]), int(parts[1]), int(parts[2]) < now()


def sniff_image(b):
    """Identify an image by its first bytes (never trust the file name)."""
    if b.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if b.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if b[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if b[:4] == b"RIFF" and b[8:12] == b"WEBP":
        return "webp"
    head = b[:4096].lstrip().lower()
    if head.startswith((b"<?xml", b"<svg", b"<!--")) and b"<svg" in head:
        return "svg"
    return None


def parse_multipart(ctype, body):
    """Minimal, binary-safe multipart/form-data parser -> (fields, files)."""
    m = re.search(r'boundary="?([^";]+)"?', ctype or "")
    if not m:
        raise HTTPError(400, "bad form")
    sep = b"--" + m.group(1).encode()
    fields, files = {}, {}
    for chunk in body.split(sep)[1:]:
        if chunk.startswith(b"--"):
            break
        if chunk.startswith(b"\r\n"):
            chunk = chunk[2:]
        head, _, data = chunk.partition(b"\r\n\r\n")
        if data.endswith(b"\r\n"):
            data = data[:-2]
        h = head.decode("utf-8", "replace")
        name = re.search(r'(?<![a-z])name="([^"]*)"', h)
        if not name:
            continue
        fn = re.search(r'filename="([^"]*)"', h)
        ct = re.search(r'(?im)^content-type:\s*([^\r\n;]+)', h)
        if fn:
            files[name.group(1)] = (fn.group(1), (ct.group(1).strip() if ct else "application/octet-stream"), data)
        else:
            fields[name.group(1)] = data.decode("utf-8", "replace")
    return fields, files


def usage(conn, uid, pid=None):
    """Bytes a person has saved (data + files), overall or for one app."""
    q, a = ("", (uid,)) if pid is None else (" AND page_id=?", (uid, pid))
    data = conn.execute("SELECT COALESCE(SUM(LENGTH(k)+LENGTH(v)),0) FROM kv WHERE user_id=?" + q, a).fetchone()[0]
    files = conn.execute("SELECT COALESCE(SUM(size),0) FROM page_files WHERE user_id=?" + q, a).fetchone()[0]
    return data + files


def file_path(uid, pid, fid):
    return os.path.join(FILES_DIR, str(int(uid)), str(int(pid)), fid)


def drop_files(conn, uid=None, pid=None):
    """Delete stored files for a person and/or an app (rows are removed by the caller or cascade)."""
    if uid is not None and pid is not None:
        shutil.rmtree(os.path.join(FILES_DIR, str(int(uid)), str(int(pid))), ignore_errors=True)
    elif uid is not None:
        shutil.rmtree(os.path.join(FILES_DIR, str(int(uid))), ignore_errors=True)
    elif pid is not None and os.path.isdir(FILES_DIR):
        for u in os.listdir(FILES_DIR):
            shutil.rmtree(os.path.join(FILES_DIR, u, str(int(pid))), ignore_errors=True)


SAFE_INLINE = {"image/png", "image/jpeg", "image/gif", "image/webp", "image/avif", "image/heic",
               "application/pdf", "text/plain", "text/csv", "image/svg+xml"}


def remove_icon_files(pid):
    for ext in ICON_TYPES:
        try:
            os.unlink(os.path.join(ICON_DIR, "%d.%s" % (int(pid), ext)))
        except FileNotFoundError:
            pass


def strip_byline(stem):
    """'A_Better_Ledger_2026-11-11_mk5_by_SeanwithanAI' -> 'A_Better_Ledger_2026-11-11_mk5'"""
    return re.sub(r"[-_ .]+by[-_ .]+[^-_ .][^/]*$", "", stem, flags=re.I)


def pretty_name(filename):
    """'A-Better-PTO-Tracker-2026-11-11-mk2.html' -> 'A Better PTO Tracker'"""
    stem = strip_byline(os.path.splitext(os.path.basename(filename))[0])
    stem = re.sub(r"[-_ .]*\d{4}-\d{2}-\d{2}([-_ .]*mk\d+)?$", "", stem, flags=re.I)  # date version
    stem = re.sub(r"[-_ .]*(v|ver|version)?[-_ ]?\d+(\.\d+)+$", "", stem, flags=re.I)  # v1.2.3
    stem = re.sub(r"[-_ .]*(mk|rev)\d+$", "", stem, flags=re.I)
    name = re.sub(r"\s+", " ", re.sub(r"[-_]+", " ", stem)).strip()
    if name and name == name.lower():
        name = name.title()
    return name or "Untitled app"


def slugify(s):
    s = re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")
    return s[:64].strip("-") or "page"


def can_view(conn, user, page):
    """public: anyone | users: any signed-in person | selected: people you picked | private: admins only"""
    if page["visibility"] == "public":
        return True
    if user is None:
        return False
    if user["is_admin"] or page["visibility"] == "users":
        return True
    if page["visibility"] == "selected":
        return conn.execute("SELECT 1 FROM page_access WHERE page_id=? AND user_id=?",
                            (page["id"], user["id"])).fetchone() is not None
    return False


def safe_name(text):
    """A file or folder name that works everywhere: letters (any language), digits, spaces and . _ -"""
    t = re.sub(r"[^\w .-]+", " ", str(text or ""), flags=re.UNICODE)
    return re.sub(r"\s+", " ", t).strip(" .")[:80]


EXPORT_README = """PageVault backup for {user}, made {day}

Each folder is one app:
  <app name>.html    the app itself. Double-click it to open it in a browser, no PageVault needed.
                     (Apps made of several files are in an "app" folder instead; open the .html file inside.)
  data.json          everything you saved in that app on PageVault.
  files/             attachments you saved in the app (receipts, photos...). files.json lists them.
  shared spaces.json data you share with other people in that app (for example a household budget).

Putting data back into PageVault:
  open PageVault, tap the app's ... menu, choose "Import my data from a backup" and pick that app's data.json.

Using the data in the plain HTML app on its own:
  use the app's own backup or import feature if it has one. data.json holds the same values the app keeps
  in the browser, one entry per saved item.

backup.json lists every app with its version, and home screen settings.json has your app order and pins.
"""


def page_dir(pid):
    return os.path.join(PAGES_DIR, str(int(pid)))


def get_setting(conn, k, default=""):
    r = conn.execute("SELECT v FROM settings WHERE k=?", (k,)).fetchone()
    return r["v"] if r else default


def set_setting(conn, k, v):
    conn.execute("INSERT INTO settings(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, v))


def pick_entry(rels):
    lower = {r.lower(): r for r in rels}
    for name in ("index.html", "index.htm"):
        if name in lower:
            return lower[name]
    htmls = [r for r in rels if r.lower().endswith((".html", ".htm"))]
    if not htmls:
        raise HTTPError(400, "The zip has no .html file in it.")
    htmls.sort(key=lambda r: (r.count("/"), "index" not in r.lower(), r.lower()))
    return htmls[0]


def extract_zip(src, dest):
    try:
        z = zipfile.ZipFile(src)
    except zipfile.BadZipFile:
        raise HTTPError(400, "That file is not a valid zip.")
    with z:
        items = []
        for info in z.infolist():
            if info.is_dir():
                continue
            name = info.filename.replace("\\", "/")
            parts = [p for p in name.split("/") if p not in ("", ".")]
            if not parts or parts[0] == "__MACOSX" or parts[-1] == ".DS_Store" or parts[-1].startswith("._"):
                continue
            if name.startswith("/") or ".." in parts or ":" in parts[0]:
                raise HTTPError(400, "The zip contains an unsafe file path.")
            items.append((info, parts))
        if not items:
            raise HTTPError(400, "The zip is empty.")
        if len(items) > MAX_ZIP_FILES:
            raise HTTPError(400, "The zip has too many files.")
        # Strip a single wrapping folder (e.g. my-site/index.html -> index.html)
        if len({p[0] for _, p in items}) == 1 and all(len(p) > 1 for _, p in items):
            items = [(i, p[1:]) for i, p in items]
        written = 0
        for info, parts in items:
            out = os.path.join(dest, *parts)
            os.makedirs(os.path.dirname(out), exist_ok=True)
            with z.open(info) as r, open(out, "wb") as w:
                while True:
                    chunk = r.read(1 << 16)
                    if not chunk:
                        break
                    written += len(chunk)
                    if written > MAX_UNZIPPED:
                        raise HTTPError(400, "The zip is too large once unpacked.")
                    w.write(chunk)
        rels = ["/".join(p) for _, p in items]
        return pick_entry(rels), len(items), written


def inject_sdk(html, cfg, data, vers):
    boot = json.dumps({"cfg": cfg, "data": data, "vers": vers}).replace("<", "\\u003c")
    snippet = ('<script>window.__PV=%s;</script><script src="/sdk.js"></script>' % boot).encode()
    for pat in (rb"<head(?:\s[^>]*)?>", rb"<html(?:\s[^>]*)?>", rb"<!doctype[^>]*>"):
        m = re.search(pat, html[:65536], re.I)
        if m:
            return html[:m.end()] + snippet + html[m.end():]
    return snippet + html


def unique_slug(conn, base, exclude=None):
    slug, n = base, 2
    while conn.execute("SELECT 1 FROM pages WHERE slug=? AND id IS NOT ?", (slug, exclude)).fetchone():
        suffix = "-%d" % n
        slug = base[:64 - len(suffix)] + suffix
        n += 1
    return slug


def install_bundle(conn, src, ext, size, page_id=None, new=None):
    """Install an uploaded/downloaded .html or .zip as a new app (new=dict) or over page_id.
    Updates keep the link, image, access and everyone's saved data. Returns the app id."""
    staging = tempfile.mkdtemp(dir=TMP_DIR)
    try:
        if ext == ".zip":
            entry, nfiles, nbytes = extract_zip(src, staging)
        else:
            shutil.copyfile(src, os.path.join(staging, "index.html"))
            entry, nfiles, nbytes = "index.html", 1, size
        ts = now()
        if page_id:
            conn.execute("UPDATE pages SET entry=?, files=?, bytes=?, updated=? WHERE id=?",
                         (entry, nfiles, nbytes, ts, page_id))
            pid = page_id
        else:
            cur = conn.execute(
                "INSERT INTO pages(owner_id,slug,title,description,visibility,entry,files,bytes,created,updated) "
                "VALUES(?,?,?,?,?,?,?,?,?,?)",
                (new["owner_id"], unique_slug(conn, slugify(new.get("slug") or new["title"])), new["title"],
                 new.get("description", ""), new.get("visibility", "selected"), entry, nfiles, nbytes, ts, ts))
            pid = cur.lastrowid
            for uid in new.get("access") or []:
                conn.execute("INSERT OR IGNORE INTO page_access(page_id,user_id) SELECT ?, id FROM users WHERE id=?",
                             (pid, int(uid)))
        final = page_dir(pid)
        old = None
        if os.path.exists(final):
            old = final + ".old-" + secrets.token_hex(4)
            os.rename(final, old)
        os.rename(staging, final)
        conn.commit()
        if old:
            shutil.rmtree(old, ignore_errors=True)
        return pid
    finally:
        shutil.rmtree(staging, ignore_errors=True)


# --------------------------------------------------------------------------- GitHub updates
VERSION_RE = re.compile(r"(\d{4}-\d{2}-\d{2})(?:[-_ .]*mk(\d+))?$", re.I)
UPDATE_LOCK = threading.RLock()


class UpdateError(Exception):
    pass


def parse_version(filename):
    """'A-Better-PTO-Tracker-2026-11-11-mk2.html' -> ('2026-11-11 mk2', ('2026-11-11', 2))"""
    stem = strip_byline(os.path.splitext(os.path.basename(filename))[0])
    m = VERSION_RE.search(stem)
    if not m:
        return "", ("", 0)
    mk = int(m.group(2)) if m.group(2) else 0   # plain date = first release of the day, then mk1, mk2...
    return m.group(1) + (" mk%d" % mk if m.group(2) else ""), (m.group(1), mk)


def version_key(label):
    m = re.match(r"(\d{4}-\d{2}-\d{2})(?: mk(\d+))?$", label or "")
    return (m.group(1), int(m.group(2)) if m.group(2) else 0) if m else ("", 0)


def gh_config(conn):
    g = lambda k, d="": get_setting(conn, "gh_" + k, d)
    return {"repo": g("repo"), "repos": [r for r in g("repo").split() if r],
            "branch": g("branch", "main") or "main", "folder": g("folder"),
            "token": g("token"), "auto": g("auto", "0") == "1", "interval": int(g("interval", "60") or 60)}


GH_TOKENS_URL = "https://github.com/settings/personal-access-tokens"
TOKEN_SEEN = {}   # what GitHub last told us about the token: {"expires": ts or None, "rejected": bool}


def note_token_headers(headers):
    """GitHub sends the token's expiry date with every reply; remember it."""
    raw = headers.get("GitHub-Authentication-Token-Expiration") if headers else None
    if raw:
        try:
            TOKEN_SEEN["expires"] = calendar.timegm(time.strptime(raw.replace(" UTC", "").strip(), "%Y-%m-%d %H:%M:%S"))
        except ValueError:
            pass


def gh_request(cfg, path, raw=False):
    req = urllib.request.Request(GITHUB_API + path, headers={
        "Authorization": "Bearer " + cfg["token"],
        "Accept": "application/vnd.github.raw+json" if raw else "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "PageVault"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            note_token_headers(r.headers)
            TOKEN_SEEN["rejected"] = False
            return r.read()
    except urllib.error.HTTPError as e:
        note_token_headers(e.headers)
        if e.code == 401:
            TOKEN_SEEN["rejected"] = True
        raise UpdateError({
            401: "GitHub rejected the token. It may have expired - create a new one.",
            403: "The token isn't allowed to read this repo. Check its repository access and 'Contents: Read'.",
            404: "Repo or branch not found. Check the spelling, and that the token has access to this repo.",
        }.get(e.code, "GitHub returned error %d." % e.code))
    except (urllib.error.URLError, OSError) as e:
        raise UpdateError("Can't reach GitHub (%s)." % getattr(e, "reason", e))


REPO_CACHE = {"key": None, "at": 0, "groups": None}   # the last repo listing, so an install right after a check doesn't list every repo again


def repo_versions(cfg):
    """Group every .html/.zip in the repo(s) by app name, newest version first.
    All repos are listed at the same time, so a check takes about as long as the slowest repo."""
    folder = cfg["folder"].strip("/")
    branch = urllib.parse.quote(cfg["branch"], safe="")

    def tree_of(repo):
        try:
            return json.loads(gh_request(cfg, "/repos/%s/git/trees/%s?recursive=1" % (repo, branch)))
        except UpdateError as e:
            raise UpdateError("%s: %s" % (repo, e))

    with ThreadPoolExecutor(max_workers=max(1, min(8, len(cfg["repos"])))) as pool:
        trees = list(pool.map(tree_of, cfg["repos"]))   # re-raises the first repo's error, in repo order
    groups = {}
    for repo, tree in zip(cfg["repos"], trees):
        collect_versions(repo, tree, folder, groups)
    for g in groups.values():
        g["versions"].sort(key=lambda v: (v["vkey"], v["path"]), reverse=True)
    out = sorted(groups.values(), key=lambda g: g["name"].lower())
    REPO_CACHE.update(key=cache_key(cfg), at=time.time(), groups=out)
    return out


def cache_key(cfg):
    return (tuple(cfg["repos"]), cfg["branch"], cfg["folder"], hashlib.sha256(cfg["token"].encode()).hexdigest())


def cached_repo_versions(cfg, max_age=900):
    """The listing from the last check if it's recent and for the same repos, otherwise list them again."""
    if REPO_CACHE["groups"] is not None and REPO_CACHE["key"] == cache_key(cfg) and time.time() - REPO_CACHE["at"] < max_age:
        return REPO_CACHE["groups"]
    return repo_versions(cfg)


def collect_versions(repo, tree, folder, groups):
    for item in tree.get("tree", []):
        path = item.get("path", "")
        if item.get("type") != "blob" or not path.lower().endswith((".html", ".htm", ".zip")):
            continue
        if folder and not path.startswith(folder + "/"):
            continue
        if path.lower().startswith("docs/") or os.path.basename(path).lower() in ("index.html", "index.htm"):
            continue   # the repo's own web page (GitHub Pages) and screenshots, not app versions
        name = pretty_name(path)
        label, vkey = parse_version(path)
        g = groups.setdefault(name.lower(), {"key": name.lower(), "name": name, "versions": []})
        g["versions"].append({"repo": repo, "path": path, "sha": item["sha"], "version": label or item["sha"][:7],
                              "vkey": vkey, "size": item.get("size", 0)})


def linked_app(conn, key, name):
    r = conn.execute("SELECT * FROM pages WHERE source_key=? ORDER BY id LIMIT 1", (key,)).fetchone()
    if r:
        return r
    return conn.execute("SELECT * FROM pages WHERE source_key='' AND (lower(title)=? OR slug=?) ORDER BY id LIMIT 1",
                        (key, slugify(name))).fetchone()


def build_report(conn, groups):
    report = []
    for g in groups:
        latest = g["versions"][0]
        app = linked_app(conn, g["key"], g["name"])
        status = "new"
        if app:
            if app["source_sha"] == latest["sha"]:
                status = "current"
            elif not app["source_sha"] and app["source_version"] and \
                    version_key(app["source_version"]) >= latest["vkey"] > ("", 0):
                status = "current"
            else:
                status = "update"
        report.append({
            "key": g["key"], "name": g["name"], "status": status,
            "latest": {k: latest[k] for k in ("repo", "path", "sha", "version")},
            "versions": [{k: v[k] for k in ("repo", "path", "sha", "version")} for v in g["versions"]],
            "app": {"id": app["id"], "title": app["title"],
                    "version": app["source_version"] or "unknown"} if app else None})
    return report


def find_version(groups, group_key, sha):
    g = next((x for x in groups if x["key"] == group_key), None)
    return g, next((v for v in (g["versions"] if g else []) if v["sha"] == sha), None)


def install_from_repo(conn, cfg, group_key, sha, page_id=None, owner_id=None, how="manual", groups=None):
    """Download one version from GitHub and install it (as an update, or as a new hidden app).
    Uses the listing from the last check when it has this version, so only the app itself is downloaded."""
    g, ver = find_version(groups or cached_repo_versions(cfg), group_key, sha)
    if not ver and groups is None:
        g, ver = find_version(repo_versions(cfg), group_key, sha)   # the listing was stale: look again once
    if not ver:
        raise UpdateError("That version is no longer in the repo. Check again.")
    data = gh_request(cfg, "/repos/%s/git/blobs/%s" % (ver["repo"], sha), raw=True)
    ext = os.path.splitext(ver["path"].lower())[1]
    if ext == ".htm":
        ext = ".html"
    fd, tmp = tempfile.mkstemp(dir=TMP_DIR)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    try:
        if page_id is None:
            app = linked_app(conn, g["key"], g["name"])
            page_id = app["id"] if app else None
        new = None if page_id else {"owner_id": owner_id, "title": g["name"], "visibility": "private"}
        pid = install_bundle(conn, tmp, ext, len(data), page_id=page_id, new=new)
    finally:
        os.unlink(tmp)
    conn.execute("UPDATE pages SET source_key=?, source_path=?, source_sha=?, source_version=? WHERE id=?",
                 (g["key"], ver["path"], sha, ver["version"], pid))
    title = conn.execute("SELECT title FROM pages WHERE id=?", (pid,)).fetchone()[0]
    conn.execute("INSERT INTO update_log(ts,page_id,title,version,path,how) VALUES(?,?,?,?,?,?)",
                 (now(), pid, title, ver["version"], ver["path"], "new" if new else how))
    conn.execute("DELETE FROM update_log WHERE id NOT IN (SELECT id FROM update_log ORDER BY id DESC LIMIT 100)")
    conn.commit()
    return pid


def run_update_check(conn, auto_install):
    """Check GitHub; when auto_install, install every available update for apps already linked."""
    cfg = gh_config(conn)
    if not cfg["repos"] or not cfg["token"]:
        raise UpdateError("Add your repo and token first.")
    with UPDATE_LOCK:
        # Save the time and finish the write straight away: a write left open while waiting on GitHub
        # would hold the whole database, so signing in or out, or saving, would hang until the check ends.
        set_setting(conn, "gh_last_check", str(now()))
        conn.commit()
        TOKEN_SEEN.clear()
        try:
            groups = repo_versions(cfg)
            installed = []
            if auto_install:
                for item in build_report(conn, groups):
                    if item["status"] == "update":
                        install_from_repo(conn, cfg, item["key"], item["latest"]["sha"],
                                          page_id=item["app"]["id"], how="auto", groups=groups)
                        installed.append(item["name"])
            report = build_report(conn, groups)
            set_setting(conn, "gh_last_error", "")
            set_setting(conn, "gh_report", json.dumps(report))
            save_token_state(conn)
            conn.commit()
            return report, installed
        except UpdateError as e:
            set_setting(conn, "gh_last_error", str(e))
            save_token_state(conn)
            conn.commit()
            raise


def save_token_state(conn):
    if "expires" in TOKEN_SEEN:
        set_setting(conn, "gh_token_expires", str(TOKEN_SEEN["expires"]))
    if "rejected" in TOKEN_SEEN:
        set_setting(conn, "gh_token_rejected", "1" if TOKEN_SEEN["rejected"] else "0")


def token_alert(conn, ignore_snooze=False):
    """None, or what to warn the admin about: the GitHub token is expiring, expired or rejected."""
    if not get_setting(conn, "gh_token"):
        return None
    expires = int(get_setting(conn, "gh_token_expires", "0") or 0)
    rejected = get_setting(conn, "gh_token_rejected", "0") == "1"
    t = now()
    if expires and expires <= t:
        state = "expired"                      # past the date GitHub gave us
    elif rejected:
        state = "rejected"                     # GitHub refused it (expired early, deleted or regenerated)
    elif expires and expires - t <= 7 * 86400:
        state = "expiring"                     # a week's warning
    else:
        return None
    if not ignore_snooze and int(get_setting(conn, "gh_alert_snooze", "0") or 0) > t:
        return None
    return {"state": state, "expires": expires or None,
            "days_left": max(0, (expires - t) // 86400) if expires else None,
            "github_url": GH_TOKENS_URL}


def update_loop():
    """Background: every few minutes, see whether an automatic check is due."""
    while True:
        time.sleep(60)
        conn = None
        try:
            conn = db()
            cfg = gh_config(conn)
            last = int(get_setting(conn, "gh_last_check", "0") or 0)
            if cfg["auto"] and cfg["repos"] and cfg["token"] and now() - last >= max(5, cfg["interval"]) * 60:
                _, installed = run_update_check(conn, auto_install=True)
                if installed:
                    print("Auto-updated: %s" % ", ".join(installed), flush=True)
        except UpdateError as e:
            print("Update check failed: %s" % e, flush=True)
        except Exception:
            traceback.print_exc()
        finally:
            if conn:
                conn.close()


LOGIN_FAILS = {}
LOGIN_LOCK = threading.Lock()


# ---------------------------------------------------------------- launcher: per-person prefs + weather
SORTS = ("custom", "name", "recent", "most")


def clean_prefs(d):
    """Only the launcher settings we know about, with sane types and sizes."""
    d = d if isinstance(d, dict) else {}
    ids = lambda v: [int(x) for x in (v if isinstance(v, list) else []) if str(x).isdigit()][:500]
    out = {"sort": d.get("sort") if d.get("sort") in SORTS else "custom",
           "order": ids(d.get("order")), "fav": ids(d.get("fav")), "hidden": ids(d.get("hidden")),
           "units": "c" if d.get("units") == "c" else "f",
           "clock": d.get("clock") if d.get("clock") in ("12", "24") else "auto",
           "weather": d.get("weather") is not False}
    nav = d.get("nav")
    if isinstance(nav, dict):
        try:
            out["nav"] = {"side": "right" if nav.get("side") == "right" else "left",
                          "y": min(0.95, max(0.05, float(nav.get("y", 0.85))))}
        except (TypeError, ValueError):
            pass
    loc = d.get("loc")
    if isinstance(loc, dict):
        try:
            lat, lon = float(loc.get("lat")), float(loc.get("lon"))
            if -90 <= lat <= 90 and -180 <= lon <= 180:
                out["loc"] = {"name": str(loc.get("name") or "")[:80], "lat": round(lat, 4), "lon": round(lon, 4)}
        except (TypeError, ValueError):
            pass
    return out


def nav_apps(conn, viewer, current, token):
    """The apps this person can open, in their launcher order, for the in-app switcher."""
    prefs = get_prefs(conn, viewer["id"])
    rows = conn.execute("SELECT p.*, u.username AS owner FROM pages p LEFT JOIN users u ON u.id=p.owner_id").fetchall()
    use = {r[0]: (r[1], r[2]) for r in conn.execute("SELECT page_id, opens, last FROM app_usage WHERE user_id=?", (viewer["id"],))}
    pos = {pid: i for i, pid in enumerate(prefs["order"])}
    fav, hidden, sort = set(prefs["fav"]), set(prefs["hidden"]), prefs["sort"]
    apps = [p for p in rows if can_view(conn, viewer, p) and (p["id"] not in hidden or p["id"] == current["id"])]
    def key(p):
        o, last = use.get(p["id"], (0, 0))
        k = {"custom": (pos.get(p["id"], 10 ** 6),), "name": (), "recent": (-last,), "most": (-o, -last)}[sort]
        return (p["id"] not in fav,) + k + (p["title"].lower(),)
    apps.sort(key=key)
    return [{"title": p["title"], "url": "/a/%s/" % p["slug"], "current": p["id"] == current["id"],
             "icon": "/v/%s/__icon__/%d?v=%s" % (token, p["id"], p["icon"].split(".")[-1]) if p["icon"] else None}
            for p in apps]


def get_prefs(conn, uid):
    r = conn.execute("SELECT v FROM user_prefs WHERE user_id=?", (uid,)).fetchone()
    try:
        return clean_prefs(json.loads(r[0]) if r else {})
    except ValueError:
        return clean_prefs({})


WEATHER_CACHE = {}
WEATHER_LOCK = threading.Lock()


def fetch_json(url, timeout=12):
    req = urllib.request.Request(url, headers={"User-Agent": "PageVault/" + VERSION})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read(1 << 20).decode("utf-8"))


def weather_for(lat, lon, units):
    """Today's weather from Open-Meteo (free, no key). Cached 15 minutes per place."""
    key = (round(lat, 2), round(lon, 2), units)
    with WEATHER_LOCK:
        hit = WEATHER_CACHE.get(key)
        if hit and time.time() - hit[0] < 900:
            return hit[1]
    q = urllib.parse.urlencode({
        "latitude": key[0], "longitude": key[1], "timezone": "auto", "forecast_days": 1,
        "current": "temperature_2m,apparent_temperature,weather_code,wind_speed_10m,is_day,relative_humidity_2m",
        "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max,sunrise,sunset",
        "temperature_unit": "fahrenheit" if units == "f" else "celsius",
        "wind_speed_unit": "mph" if units == "f" else "kmh"})
    d = fetch_json("https://api.open-meteo.com/v1/forecast?" + q)
    cur, day = d.get("current") or {}, d.get("daily") or {}
    first = lambda k: (day.get(k) or [None])[0]
    out = {"temp": cur.get("temperature_2m"), "feels": cur.get("apparent_temperature"),
           "code": cur.get("weather_code"), "wind": cur.get("wind_speed_10m"), "day": cur.get("is_day", 1),
           "humidity": cur.get("relative_humidity_2m"),
           "hi": first("temperature_2m_max"), "lo": first("temperature_2m_min"),
           "rain": first("precipitation_probability_max"), "sunrise": first("sunrise"), "sunset": first("sunset"),
           "units": units, "tz": d.get("timezone"), "at": int(time.time())}
    with WEATHER_LOCK:
        if len(WEATHER_CACHE) > 500:
            WEATHER_CACHE.clear()
        WEATHER_CACHE[key] = (time.time(), out)
    return out


def geocode(q):
    q = q.strip()[:80]
    if not q:
        return []
    params = {"name": q, "count": 6, "language": "en", "format": "json"}
    if re.fullmatch(r"\d{5}", q):        # a US ZIP code
        params["countryCode"] = "US"
    d = fetch_json("https://geocoding-api.open-meteo.com/v1/search?" + urllib.parse.urlencode(params))
    out = []
    for r in d.get("results") or []:
        parts = [r.get("name"), r.get("admin1"), r.get("country_code") if r.get("country_code") != "US" else None]
        out.append({"name": ", ".join(x for x in parts if x), "lat": r.get("latitude"), "lon": r.get("longitude")})
    return out


def too_many_fails(ip):
    with LOGIN_LOCK:
        recent = [t for t in LOGIN_FAILS.get(ip, []) if t > time.time() - 300]
        LOGIN_FAILS[ip] = recent
        return len(recent) >= 10


def record_fail(ip):
    with LOGIN_LOCK:
        LOGIN_FAILS.setdefault(ip, []).append(time.time())


# --------------------------------------------------------------------------- relay
# Some services (Steam's Web API) don't let web pages read them directly, and some browsers
# (Brave on iPhone) block an app's own requests. Apps can ask PageVault to fetch an allowed
# address for them: PageStore.relay(url). Only these services and paths can be reached, only
# by signed-in people, and only with GET. Nothing is stored; keys in the address aren't logged.
RELAY_RULES = {
    "api.steampowered.com": re.compile(
        r"/(IPlayerService/(GetOwnedGames|GetRecentlyPlayedGames)|ISteamUser/(ResolveVanityURL|GetPlayerSummaries))/v\d+/?"),
    "api.rawg.io": re.compile(
        r"/api/(games|genres|tags|platforms|developers|publishers|stores|creators)(/[A-Za-z0-9_\-]+){0,2}/?"),
    # SteamGridDB: box art. Needs the person's own API key, sent as "Authorization: Bearer <key>".
    "www.steamgriddb.com": re.compile(
        r"/api/v2/(search/autocomplete/[^/]{1,200}|grids/(game|steam)/\d+)/?"),
    # Food lookups for A Better Food Tracker: barcodes and food search
    "world.openfoodfacts.org": re.compile(
        r"/(api/v[0-3]/product/\d{6,14}\.json|cgi/search\.pl)/?"),
    "api.nal.usda.gov": re.compile(
        r"/fdc/v1/(foods/search|food/\d{1,12})/?"),
    # Supplement Facts (vitamins, probiotics...) from the NIH Dietary Supplement Label Database
    "api.ods.od.nih.gov": re.compile(
        r"/dsld/v9/(search-filter|label/\d{1,9})/?"),
    # Book lookups for A Better Book Tracker: Open Library search, work details and ISBNs,
    # and Google Books search for books Open Library doesn't have yet
    "openlibrary.org": re.compile(
        r"/(search\.json|works/OL\d{1,12}W\.json|isbn/[0-9Xx]{10,13}\.json)"),
    "www.googleapis.com": re.compile(
        r"/books/v1/volumes(/[A-Za-z0-9_\-]{1,40})?/?"),
}
RELAY_AUTH_HOSTS = {"www.steamgriddb.com"}   # the only service that may receive a key in a header
RELAY_MAX_BYTES = 8 << 20
RELAY_PER_MIN = int(os.environ.get("RELAY_PER_MIN", "600"))
_relay_lock = threading.Lock()
_relay_hits = {}


def relay_check_url(url):
    try:
        u = urllib.parse.urlsplit(url)
    except ValueError:
        return None
    rule = RELAY_RULES.get((u.hostname or "").lower())
    if (u.scheme != "https" or not rule or u.username or u.password or u.port not in (None, 443)
            or not rule.fullmatch(u.path) or len(url) > 4000 or u.fragment):
        return None
    return urllib.parse.urlunsplit(("https", u.hostname.lower(), u.path, u.query, ""))


def relay_allowed(uid):
    t = time.time()
    with _relay_lock:
        hits = [x for x in _relay_hits.get(uid, []) if x > t - 60]
        if len(hits) >= RELAY_PER_MIN:
            _relay_hits[uid] = hits
            return False
        hits.append(t)
        _relay_hits[uid] = hits
        return True


def relay_fetch(url, auth=None):
    headers = {"User-Agent": "PageVault/%s (self-hosted)" % VERSION, "Accept": "application/json"}
    if auth:
        headers["Authorization"] = "Bearer " + auth
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            code, raw = r.status, r.read(RELAY_MAX_BYTES + 1)
    except urllib.error.HTTPError as e:
        code, raw = e.code, e.read(RELAY_MAX_BYTES + 1)
    except Exception:
        return 502, {"error": "Couldn't reach that service from the PageVault server."}
    if len(raw) > RELAY_MAX_BYTES:
        return 502, {"error": "That answer was too big to pass along."}
    try:
        return code, json.loads(raw.decode("utf-8")) if raw.strip() else {}
    except ValueError:
        return (code if code >= 400 else 502), {"error": "That service answered with something other than JSON (HTTP %d)." % code}


# --------------------------------------------------------------------------- shared spaces
# An app can keep some of its data in a shared space that several people use together (for example a
# household in A Better Ledger). Each space belongs to one app. People join by invitation: a member
# invites someone by their PageVault username, and that person accepts from inside the app. Every saved
# value gets the space's next sequence number, so an app can ask for "everything changed since N".
SPACE_MAX_PER_USER = 5
SPACE_NAME_MAX = 60


def space_role(conn, sid, uid, pid):
    """The person's status in a space of this app: 'member', 'invited' or None."""
    r = conn.execute("SELECT m.status FROM space_members m JOIN spaces s ON s.id=m.space_id "
                     "WHERE m.space_id=? AND m.user_id=? AND s.page_id=?", (sid, uid, pid)).fetchone()
    return r["status"] if r else None


def space_list(conn, uid, pid):
    out = []
    for s in conn.execute("SELECT s.*, m.status, u.username AS owner FROM spaces s "
                          "JOIN space_members m ON m.space_id=s.id AND m.user_id=? "
                          "LEFT JOIN users u ON u.id=s.owner_id WHERE s.page_id=? ORDER BY s.id", (uid, pid)):
        members = [{"user": r["username"], "status": r["status"]} for r in conn.execute(
            "SELECT u.username, m.status FROM space_members m JOIN users u ON u.id=m.user_id "
            "WHERE m.space_id=? ORDER BY m.since, u.username", (s["id"],))]
        inviter = None
        if s["status"] == "invited":
            r = conn.execute("SELECT u.username FROM space_members m JOIN users u ON u.id=m.invited_by "
                             "WHERE m.space_id=? AND m.user_id=?", (s["id"], uid)).fetchone()
            inviter = r["username"] if r else None
        out.append({"id": s["id"], "name": s["name"], "owner": s["owner"], "me": s["status"],
                    "invitedBy": inviter, "members": members, "created": s["created"]})
    return out


def space_drop_if_empty(conn, sid):
    if not conn.execute("SELECT 1 FROM space_members WHERE space_id=? AND status='member'", (sid,)).fetchone():
        conn.execute("DELETE FROM spaces WHERE id=?", (sid,))


# --------------------------------------------------------------------------- bank sync (SimpleFIN)
# Read-only bank and credit card transactions through SimpleFIN (https://www.simplefin.org). The person
# pastes a setup token from the SimpleFIN Bridge; PageVault claims the access URL and keeps it on the
# server, encrypted with secret.key, so the key that reads their accounts never reaches a browser.
# SimpleFIN allows about 24 requests a day, so PageVault stops at that many per person.
BANK_PER_DAY = 24
BANK_TIMEOUT = 120    # SimpleFIN can take a minute or more when it refreshes several banks
BANK_REUSE = 600      # an answer is kept 10 minutes, so asking again after a dropped connection doesn't use another update
BANK_MAX_BYTES = 16 << 20


def bank_host_ok(u):
    host = (u.hostname or "").lower()
    return u.scheme == "https" and u.port in (None, 443) and (host == "simplefin.org" or host.endswith(".simplefin.org"))


def _bank_keys():
    return (hmac.new(SECRET, b"pagevault bank enc", hashlib.sha256).digest(),
            hmac.new(SECRET, b"pagevault bank mac", hashlib.sha256).digest())


def _keystream(key, nonce, n):
    out, i = bytearray(), 0
    while len(out) < n:
        out += hmac.new(key, nonce + i.to_bytes(8, "big"), hashlib.sha256).digest()
        i += 1
    return bytes(out[:n])


def seal(text):
    ek, mk = _bank_keys()
    nonce, pt = secrets.token_bytes(16), text.encode()
    ct = bytes(a ^ b for a, b in zip(pt, _keystream(ek, nonce, len(pt))))
    tag = hmac.new(mk, nonce + ct, hashlib.sha256).digest()[:16]
    return base64.b64encode(nonce + ct + tag).decode()


def unseal(blob):
    ek, mk = _bank_keys()
    raw = base64.b64decode(blob)
    nonce, ct, tag = raw[:16], raw[16:-16], raw[-16:]
    if not hmac.compare_digest(tag, hmac.new(mk, nonce + ct, hashlib.sha256).digest()[:16]):
        raise ValueError("bank key doesn't match secret.key")
    return bytes(a ^ b for a, b in zip(ct, _keystream(ek, nonce, len(ct)))).decode()


def bank_split(access):
    """https://user:pass@host/path -> (url without credentials, Basic auth header)."""
    u = urllib.parse.urlsplit(access)
    if not bank_host_ok(u) or not u.username or u.password is None:
        raise ValueError("not a SimpleFIN access URL")
    host = u.hostname + (":%d" % u.port if u.port else "")
    plain = urllib.parse.urlunsplit((u.scheme, host, u.path.rstrip("/"), "", ""))
    cred = base64.b64encode(("%s:%s" % (urllib.parse.unquote(u.username), urllib.parse.unquote(u.password))).encode()).decode()
    return plain, "Basic " + cred


def bank_claim(token):
    """A setup token (base64 of a claim URL) or an access URL pasted directly -> access URL."""
    token = re.sub(r"\s+", "", token or "")
    if token.lower().startswith("https://") and "@" in token:
        bank_split(token)
        return token
    try:
        claim = base64.b64decode(token + "=" * (-len(token) % 4), altchars=b"-_" if ("-" in token or "_" in token) else None).decode()
    except Exception:
        raise HTTPError(400, "That doesn't look like a SimpleFIN setup token. Copy the whole token from the SimpleFIN Bridge.")
    u = urllib.parse.urlsplit(claim)
    if not bank_host_ok(u):
        raise HTTPError(400, "That token doesn't point to SimpleFIN, so PageVault won't use it.")
    req = urllib.request.Request(claim, data=b"", method="POST", headers={"User-Agent": "PageVault/%s" % VERSION, "Content-Length": "0"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            access = r.read(4096).decode().strip()
    except urllib.error.HTTPError as e:
        if e.code == 403:
            raise HTTPError(400, "SimpleFIN says this setup token was already used or has expired. Make a new one in the SimpleFIN Bridge.")
        raise HTTPError(502, "SimpleFIN answered with an error (HTTP %d). Try again in a minute." % e.code)
    except Exception:
        raise HTTPError(502, "Couldn't reach SimpleFIN from the PageVault server. Check that it can reach the internet.")
    try:
        bank_split(access)
    except ValueError:
        raise HTTPError(502, "SimpleFIN sent back something unexpected. Make a new setup token and try again.")
    return access


def bank_accounts(access, start, end=None, pending=False):
    plain, auth = bank_split(access)
    q = {"start-date": str(int(start))}
    if end:
        q["end-date"] = str(int(end))
    if pending:
        q["pending"] = "1"
    req = urllib.request.Request(plain + "/accounts?" + urllib.parse.urlencode(q),
                                 headers={"Authorization": auth, "Accept": "application/json", "User-Agent": "PageVault/%s" % VERSION})
    try:
        with urllib.request.urlopen(req, timeout=BANK_TIMEOUT) as r:
            raw = r.read(BANK_MAX_BYTES + 1)
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise HTTPError(409, "SimpleFIN no longer accepts this connection (it was removed or expired). Connect again with a new setup token.")
        if e.code == 402:
            raise HTTPError(402, "Your SimpleFIN subscription needs attention. Check your account at the SimpleFIN Bridge.")
        raise HTTPError(502, "SimpleFIN answered with an error (HTTP %d). Try again later." % e.code)
    except Exception:
        raise HTTPError(502, "Couldn't reach SimpleFIN from the PageVault server. Check that it can reach the internet.")
    if len(raw) > BANK_MAX_BYTES:
        raise HTTPError(502, "SimpleFIN sent more than PageVault will pass along. Pick a shorter date range.")
    try:
        d = json.loads(raw.decode("utf-8"))
    except ValueError:
        raise HTTPError(502, "SimpleFIN sent back something other than JSON.")
    accts = []
    for a in d.get("accounts") or []:
        if not isinstance(a, dict):
            continue
        org = a.get("org") or {}
        txs = []
        for t in a.get("transactions") or []:
            if isinstance(t, dict):
                txs.append({k: t.get(k) for k in ("id", "posted", "amount", "description", "payee", "memo", "pending", "transacted_at") if k in t})
        accts.append({"id": a.get("id"), "name": a.get("name"), "org": org.get("name") or org.get("domain") or "",
                      "currency": a.get("currency"), "balance": a.get("balance"),
                      "available": a.get("available-balance"), "balanceDate": a.get("balance-date"), "transactions": txs})
    errs = [str(e)[:300] for e in (d.get("errors") or [])][:20]
    return {"accounts": accts, "errors": errs}


# --------------------------------------------------------------------------- handler
class Handler(BaseHTTPRequestHandler):
    server_version = "PageVault/1.0"
    sys_version = ""

    def log_message(self, fmt, *args):
        sys.stdout.write("%s %s\n" % (self.address_string(), fmt % args))

    # ---- verbs
    def do_GET(self): self.dispatch("GET")
    def do_HEAD(self): self.dispatch("HEAD")
    def do_POST(self): self.dispatch("POST")
    def do_PUT(self): self.dispatch("PUT")
    def do_PATCH(self): self.dispatch("PATCH")
    def do_DELETE(self): self.dispatch("DELETE")
    def do_OPTIONS(self): self.dispatch("OPTIONS")

    def dispatch(self, method):
        self.extra_headers = {}
        self.conn = None
        self.form_rid = None
        try:
            u = urllib.parse.urlsplit(self.path)
            self.query = u.query
            self.qs = urllib.parse.parse_qs(u.query)
            self.conn = db()
            self.route(method, u.path)
        except HTTPError as e:
            self.send_json({"error": e.msg}, e.code)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:
            traceback.print_exc()
            full = (isinstance(e, OSError) and e.errno in (errno.ENOSPC, errno.EDQUOT)) or \
                   (isinstance(e, sqlite3.OperationalError) and "full" in str(e).lower())
            if full:
                # nothing was saved; what's already stored is untouched (the database rolls back)
                try:
                    if self.conn:
                        self.conn.rollback()
                    self.send_json({"error": "The server is out of storage space, so this wasn't saved. "
                                             "Ask the PageVault admin to free up space on the NAS."}, 507)
                except Exception:
                    pass
                return
            try:
                self.send_json({"error": "Internal server error"}, 500)
            except Exception:
                pass
        finally:
            if self.conn:
                self.conn.close()

    # ---- responses
    def respond(self, code, body=b"", ctype="text/plain; charset=utf-8", headers=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in {**self.extra_headers, **(headers or {})}.items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_json(self, obj, code=200, headers=None):
        rid = getattr(self, "form_rid", None)
        if rid:  # request came from the form fallback: hand the answer to the app with postMessage
            page = ('<!doctype html><meta charset="utf-8"><script>parent.postMessage({pvForm:%s,status:%d,body:%s},"*")</script>'
                    % (json.dumps(rid), code, json.dumps(obj).replace("<", "\\u003c"))).encode()
            return self.respond(200, page, "text/html; charset=utf-8",
                                {"Content-Security-Policy": "sandbox allow-scripts", "Cache-Control": "no-store"})
        self.respond(code, json.dumps(obj).encode(), "application/json", headers)

    def form_mode(self):
        """Set up the form fallback (used when a browser blocks fetch(), e.g. Brave on iPhone)."""
        self.form_rid = None
        if self.q("via") == "form" and re.fullmatch(r"[A-Za-z0-9_]{1,48}", self.q("rid") or ""):
            self.form_rid = self.q("rid")
        return self.form_rid

    def redirect(self, location, code=302):
        self.respond(code, b"", headers={"Location": location, "Cache-Control": "no-store"})

    def not_found(self):
        self.respond(404, b"Not found", headers={"Cache-Control": "no-store"})

    def send_static(self, rel):
        path = os.path.realpath(os.path.join(STATIC_DIR, rel))
        if not path.startswith(STATIC_DIR + os.sep) or not os.path.isfile(path):
            return self.not_found()
        ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype.endswith("javascript"):
            ctype += "; charset=utf-8"
        with open(path, "rb") as f:
            body = f.read()
        self.respond(200, body, ctype, {"Cache-Control": "no-cache", "Content-Security-Policy": APP_CSP,
                                        "X-Frame-Options": "DENY", "Referrer-Policy": "same-origin"})

    # ---- request input
    def body_length(self, limit):
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            raise HTTPError(400, "Bad Content-Length")
        if n > limit:
            raise HTTPError(413, "Too large (limit %d MB)" % (limit // 1048576))
        return n

    def read_body(self, limit=1 << 20):
        n = self.body_length(limit)
        return self.rfile.read(n) if n else b""

    def read_json(self, limit=1 << 20):
        raw = self.read_body(limit)
        try:
            return json.loads(raw or b"{}")
        except ValueError:
            raise HTTPError(400, "Invalid JSON")

    def body_to_tempfile(self, limit):
        n = self.body_length(limit)
        if not n:
            raise HTTPError(400, "Empty upload")
        fd, path = tempfile.mkstemp(dir=TMP_DIR)
        with os.fdopen(fd, "wb") as f:
            left = n
            while left:
                chunk = self.rfile.read(min(left, 1 << 16))
                if not chunk:
                    break
                f.write(chunk)
                left -= len(chunk)
        return path, n

    def q(self, k):
        return (self.qs.get(k) or [""])[0]

    # ---- auth
    def current_user(self):
        raw = self.headers.get("Cookie") or ""
        tok = None
        for part in raw.split(";"):
            k, _, v = part.strip().partition("=")
            if k == COOKIE:
                tok = v
        if not tok:
            return None
        h = hashlib.sha256(tok.encode()).hexdigest()
        return self.conn.execute(
            "SELECT u.* FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token=? AND s.expires>?",
            (h, now())).fetchone()

    def start_session(self, uid):
        tok = secrets.token_urlsafe(32)
        self.conn.execute("DELETE FROM sessions WHERE expires<?", (now(),))
        self.conn.execute("INSERT INTO sessions(token,user_id,expires) VALUES(?,?,?)",
                          (hashlib.sha256(tok.encode()).hexdigest(), uid, now() + SESSION_DAYS * 86400))
        self.conn.commit()
        cookie = "%s=%s; Path=/; HttpOnly; SameSite=Lax; Max-Age=%d" % (COOKIE, tok, SESSION_DAYS * 86400)
        if COOKIE_SECURE:
            cookie += "; Secure"
        self.extra_headers["Set-Cookie"] = cookie

    # ---- routing
    def route(self, method, path):
        if path == "/healthz":
            return self.respond(200, b"ok")
        if path.startswith("/v/"):
            return self.route_view(method, path)
        if path.startswith("/a/"):
            return self.route_public(method, path)
        if path.startswith("/api/"):
            return self.route_api(method, path)
        if method not in ("GET", "HEAD"):
            raise HTTPError(405, "Method not allowed")
        if path == "/sdk.js":
            return self.send_static("sdk.js")
        if path.startswith("/static/"):
            return self.send_static(path[len("/static/"):])
        m = re.fullmatch(r"/icon/(\d+)", path)
        if m:
            return self.serve_icon(int(m.group(1)))
        if path == "/favicon.ico":
            return self.send_static("favicon.svg")
        if path in ("/login", "/login/"):
            return self.send_static("login.html")
        if path == "/":
            if not self.current_user():
                return self.redirect("/login")
            return self.send_static("app.html")
        return self.not_found()

    # ---- page viewing
    PAGE_SELECT = "SELECT p.*, u.username AS owner FROM pages p LEFT JOIN users u ON u.id=p.owner_id "

    def page_by_slug(self, slug):
        return self.conn.execute(self.PAGE_SELECT + "WHERE p.slug=?", (slug,)).fetchone()

    def page_by_id(self, pid):
        return self.conn.execute(self.PAGE_SELECT + "WHERE p.id=?", (pid,)).fetchone()

    def serve_icon(self, pid):
        page = self.page_by_id(pid)
        if not page or not page["icon"] or not can_view(self.conn, self.current_user(), page):
            return self.not_found()
        ext = page["icon"].split(".")[0]
        try:
            with open(os.path.join(ICON_DIR, "%d.%s" % (pid, ext)), "rb") as f:
                body = f.read()
        except FileNotFoundError:
            return self.not_found()
        self.respond(200, body, ICON_TYPES.get(ext, "application/octet-stream"), {
            "Cache-Control": "private, max-age=31536000, immutable",  # URL changes when the image does
            "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox",
        })

    def route_public(self, method, path):
        if method not in ("GET", "HEAD"):
            raise HTTPError(405, "Method not allowed")
        m = re.fullmatch(r"/a/([^/]+)(/.*)?", path)
        if not m:
            return self.not_found()
        slug, rest = m.groups()
        page = self.page_by_slug(slug)
        if not page:
            return self.not_found()
        qs = ("?" + self.query) if self.query else ""
        if rest is None:
            return self.redirect(path + "/" + qs, 301)
        rel = rest[1:]
        viewer = self.current_user()
        if viewer and viewer["must_change"]:
            return self.redirect("/")
        if viewer and can_view(self.conn, viewer, page):
            if rel == "" and self.q("pv") != "1":   # opening the app (not one of its files): count it for the launcher's sort
                self.conn.execute("INSERT INTO app_usage(user_id,page_id,opens,last) VALUES(?,?,1,?) "
                                  "ON CONFLICT(user_id,page_id) DO UPDATE SET opens=opens+1, last=excluded.last",
                                  (viewer["id"], page["id"], now()))
                self.conn.commit()
            tok = make_view_token(viewer["id"], page["id"])
            return self.redirect("/v/%s/%s%s" % (tok, rel, qs))
        if page["visibility"] == "public":
            return self.serve_page_file(page, rel, None, None)
        if not viewer:
            return self.redirect("/login?next=" + urllib.parse.quote(path + qs))
        return self.not_found()

    def route_view(self, method, path):
        m = re.fullmatch(r"/v/([^/]+)(/.*)?", path)
        if not m:
            return self.not_found()
        token, rest = m.groups()
        tok = parse_view_token(token)
        if rest is None:
            return self.redirect(path + "/")
        rel = rest[1:]
        if rel == "__store__" or rel.startswith("__store__/"):
            self.form_mode()
            return self.route_store(method, tok, rel[len("__store__"):].lstrip("/"))
        if rel.startswith("__icon__/") and method in ("GET", "HEAD") and tok and not tok[2]:
            other = self.page_by_id(int(rel[9:])) if rel[9:].isdigit() else None
            viewer = self.conn.execute("SELECT * FROM users WHERE id=?", (tok[0],)).fetchone()
            if not other or not other["icon"] or not viewer or not can_view(self.conn, viewer, other):
                return self.not_found()
            ext = other["icon"].split(".")[0]
            try:
                with open(os.path.join(ICON_DIR, "%d.%s" % (other["id"], ext)), "rb") as f:
                    body = f.read()
            except FileNotFoundError:
                return self.not_found()
            return self.respond(200, body, ICON_TYPES.get(ext, "application/octet-stream"), {
                "Cache-Control": "private, max-age=86400", "X-Content-Type-Options": "nosniff",
                "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox"})
        if rel == "__relay__":
            self.form_mode()
            return self.route_relay(method, tok)
        if rel == "__space__":
            self.form_mode()
            return self.route_space(method, tok)
        if rel == "__bank__":
            self.form_mode()
            return self.route_bank(method, tok)
        if rel == "__link__":
            self.form_mode()
            return self.route_link(method, tok)
        if rel == "__source__" and method in ("GET", "HEAD"):
            # the app's own file, exactly as stored (without PageVault's additions), for "Download this app"
            if not tok:
                raise HTTPError(401, "Expired")
            page = self.page_by_id(tok[1])
            if not page:
                return self.not_found()
            if tok[2]:
                # An app left open past its link's 24 hours still asks for its own file (the same page that's
                # already open). Allow a genuine expired link for up to 30 days, if that person can still open the app.
                viewer = self.conn.execute("SELECT * FROM users WHERE id=?", (tok[0],)).fetchone()
                if not viewer or viewer["must_change"] or not can_view(self.conn, viewer, page) \
                        or token_expiry(token) < now() - 30 * 86400:
                    raise HTTPError(401, "Expired")
            path = os.path.join(page_dir(page["id"]), page["entry"])
            if page["files"] != 1 or not os.path.isfile(path):   # only single-file apps
                return self.not_found()
            with open(path, "rb") as f:
                body = f.read()
            name = os.path.basename(page["source_path"] or "") or page["slug"] + ".html"
            return self.respond(200, body, "application/octet-stream", {
                "Content-Disposition": "attachment; filename*=UTF-8''%s" % urllib.parse.quote(name),
                "Cache-Control": "no-store", "Access-Control-Allow-Origin": "*"})   # the app fetches it to put in its "app + data" zip
        if rel == "__nav__" and method in ("POST", "OPTIONS"):
            self.extra_headers.update({"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Methods": "POST, OPTIONS",
                                       "Access-Control-Allow-Headers": "Content-Type", "Cache-Control": "no-store"})
            if method == "OPTIONS":
                return self.respond(204)
            if not tok or tok[2]:
                raise HTTPError(401, "Expired")
            d = self.read_json(limit=4096)
            if isinstance(d.get("pv_body"), str):
                try:
                    d = json.loads(d["pv_body"])
                except ValueError:
                    d = {}
            cur = get_prefs(self.conn, tok[0])
            cur["nav"] = d
            p = clean_prefs(cur)
            self.conn.execute("INSERT INTO user_prefs(user_id, v) VALUES(?,?) ON CONFLICT(user_id) DO UPDATE SET v=excluded.v",
                              (tok[0], json.dumps(p)))
            self.conn.commit()
            return self.send_json({"ok": True})
        if rel == "__files__" or rel.startswith("__files__/"):
            if self.form_mode() and method == "POST" and self.q("_method") == "DELETE":
                method = "DELETE"
            return self.route_files(method, tok, rel[len("__files__"):].lstrip("/"))
        if method not in ("GET", "HEAD"):
            raise HTTPError(405, "Method not allowed")
        if not tok:
            return self.not_found()
        uid, pid, expired = tok
        page = self.page_by_id(pid)
        if not page:
            return self.not_found()
        if expired:  # bounce through /a/ to get a fresh link
            qs = ("?" + self.query) if self.query else ""
            return self.redirect("/a/%s/%s%s" % (page["slug"], rel, qs))
        viewer = self.conn.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
        if not viewer or not can_view(self.conn, viewer, page):
            return self.not_found()
        self.serve_page_file(page, rel, token, viewer)

    def serve_page_file(self, page, rel, token, viewer):
        base = os.path.realpath(page_dir(page["id"]))
        rel = urllib.parse.unquote(rel)
        if rel == "" and page["entry"] != "index.html":
            return self.redirect(urllib.parse.quote(page["entry"]))
        path = os.path.realpath(os.path.join(base, rel))
        if path != base and not path.startswith(base + os.sep):
            return self.not_found()
        if os.path.isdir(path):
            path = os.path.join(path, "index.html")
        if not os.path.isfile(path):
            return self.not_found()
        ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
        with open(path, "rb") as f:
            body = f.read()
        if ctype == "text/html":
            data, vers = {}, {}
            if token:
                rows = self.conn.execute("SELECT k, v, ver FROM kv WHERE user_id=? AND page_id=?",
                                         (viewer["id"], page["id"])).fetchall()
                data = {r["k"]: r["v"] for r in rows}
                vers = {r["k"]: r["ver"] for r in rows}
            cfg = {"persist": bool(token),
                   "store": "/v/%s/__store__" % token if token else None,
                   "files": "/v/%s/__files__" % token if token else None,
                   "relay": "/v/%s/__relay__" % token if token else None,
                   "space": "/v/%s/__space__" % token if token else None,
                   "bank": "/v/%s/__bank__" % token if token else None,
                   "link": "/v/%s/__link__" % token if token else None,
                   "source": "/v/%s/__source__" % token if token and page["files"] == 1 else None,
                   "user": viewer["username"] if viewer else None,
                   "page": page["slug"],
                   "home": "/a/%s/" % page["slug"]}
            if token and viewer:
                cfg["nav"] = {"home": "/", "apps": nav_apps(self.conn, viewer, page, token),
                              "pos": get_prefs(self.conn, viewer["id"]).get("nav"), "save": "/v/%s/__nav__" % token}
            body = inject_sdk(body, cfg, data, vers)
        if ctype.startswith("text/") or ctype.endswith("javascript") or ctype.endswith("json"):
            ctype += "; charset=utf-8"
        self.respond(200, body, ctype, {
            "Content-Security-Policy": PAGE_CSP,
            "Referrer-Policy": "no-referrer",
            "Cache-Control": "no-store" if ctype.startswith("text/html") else "no-cache",
        })

    # ---- per-user files (attachments) saved by an app, e.g. receipts
    def route_files(self, method, tok, fid):
        self.extra_headers.update({
            "Access-Control-Allow-Origin": "*",
            "Access-Control-Allow-Methods": "GET, POST, DELETE, OPTIONS",
            "Access-Control-Allow-Headers": "Content-Type, X-Filename",
            "Access-Control-Max-Age": "86400",
        })
        if method == "OPTIONS":
            return self.respond(204)
        if not tok:
            raise HTTPError(401, "invalid")
        uid, pid, expired = tok
        if expired:
            raise HTTPError(401, "expired")
        page = self.page_by_id(pid)
        viewer = self.conn.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
        if not page or not viewer or viewer["must_change"] or not can_view(self.conn, viewer, page):
            raise HTTPError(403, "forbidden")
        c = self.conn
        if fid and not re.fullmatch(r"[A-Za-z0-9_-]{8,64}", fid):
            raise HTTPError(404, "not found")
        if method == "POST" and not fid and (self.headers.get("Content-Type") or "").startswith("multipart/form-data"):
            _, files = parse_multipart(self.headers.get("Content-Type"), self.read_body(MAX_FILE + 65536))
            if "file" not in files or not files["file"][2]:
                raise HTTPError(400, "empty file")
            name, ctype, data = files["file"]
            if len(data) > MAX_FILE:
                raise HTTPError(413, "file too large")
            if usage(c, uid) + len(data) > STORE_QUOTA:
                raise HTTPError(413, "storage quota exceeded")
            fid = secrets.token_urlsafe(12)
            name = (self.q("name") or name or "file")[:200]
            ctype = (ctype or "application/octet-stream").lower()[:100]
            dest = file_path(uid, pid, fid)
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with open(dest, "wb") as f:
                f.write(data)
            c.execute("INSERT INTO page_files(id,user_id,page_id,name,type,size,created) VALUES(?,?,?,?,?,?,?)",
                      (fid, uid, pid, name, ctype, len(data), now()))
            c.commit()
            return self.send_json({"id": fid, "name": name, "type": ctype, "size": len(data)})
        if method == "POST" and not fid:
            n = self.body_length(MAX_FILE)
            if not n:
                raise HTTPError(400, "empty file")
            if usage(c, uid) + n > STORE_QUOTA:
                raise HTTPError(413, "storage quota exceeded")
            fid = secrets.token_urlsafe(12)
            name = urllib.parse.unquote(self.headers.get("X-Filename") or "file")[:200]
            ctype = (self.headers.get("Content-Type") or "application/octet-stream").split(";")[0].strip().lower()[:100]
            dest = file_path(uid, pid, fid)
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with open(dest + ".part", "wb") as f:
                left = n
                while left:
                    chunk = self.rfile.read(min(left, 1 << 16))
                    if not chunk:
                        break
                    f.write(chunk)
                    left -= len(chunk)
            if left:
                os.unlink(dest + ".part")
                raise HTTPError(400, "upload interrupted")
            os.rename(dest + ".part", dest)
            c.execute("INSERT INTO page_files(id,user_id,page_id,name,type,size,created) VALUES(?,?,?,?,?,?,?)",
                      (fid, uid, pid, name, ctype, n, now()))
            c.commit()
            return self.send_json({"id": fid, "name": name, "type": ctype, "size": n})
        row = c.execute("SELECT * FROM page_files WHERE id=? AND user_id=? AND page_id=?", (fid, uid, pid)).fetchone()
        if not row:
            raise HTTPError(404, "not found")
        if method == "DELETE":
            c.execute("DELETE FROM page_files WHERE id=?", (fid,))
            c.commit()
            try:
                os.unlink(file_path(uid, pid, fid))
            except FileNotFoundError:
                pass
            return self.send_json({"ok": True})
        if method not in ("GET", "HEAD"):
            raise HTTPError(405, "Method not allowed")
        path = file_path(uid, pid, fid)
        try:
            size = os.path.getsize(path)
        except FileNotFoundError:
            raise HTTPError(404, "not found")
        ctype = row["type"] if row["type"] in SAFE_INLINE else "application/octet-stream"
        disp = "inline" if ctype in SAFE_INLINE else "attachment"
        headers = {"Content-Disposition": "%s; filename*=UTF-8''%s" % (disp, urllib.parse.quote(row["name"])),
                   "Cache-Control": "private, max-age=86400", "Referrer-Policy": "no-referrer"}
        if ctype != "application/pdf":  # PDFs need the browser's viewer; everything else is sandboxed
            headers["Content-Security-Policy"] = "default-src 'none'; img-src 'self' data:; style-src 'unsafe-inline'; sandbox"
        # sent a piece at a time, so big attachments don't have to fit in memory
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(size))
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in {**self.extra_headers, **headers}.items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            with open(path, "rb") as f:
                shutil.copyfileobj(f, self.wfile, 1 << 16)

    # ---- per-user page storage (called by sdk.js from inside the sandboxed page)
    def route_relay(self, method, tok):
        self.extra_headers.update({"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Methods": "POST, OPTIONS",
                                   "Access-Control-Allow-Headers": "Content-Type", "Access-Control-Max-Age": "86400",
                                   "Cache-Control": "no-store"})
        if method == "OPTIONS":
            return self.respond(204)
        if method != "POST":
            raise HTTPError(405, "Method not allowed")
        if not tok or tok[2]:
            raise HTTPError(401, "expired")
        uid, pid, _ = tok
        page = self.page_by_id(pid)
        viewer = self.conn.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
        if not page or not viewer or viewer["must_change"] or not can_view(self.conn, viewer, page):
            raise HTTPError(403, "forbidden")
        if (self.headers.get("Content-Type") or "").startswith("multipart/form-data"):
            fields, _ = parse_multipart(self.headers.get("Content-Type"), self.read_body(65536))
            raw = fields.get("pv_body") or "{}"
        else:
            raw = self.read_body(65536).decode("utf-8", "replace") or "{}"
        try:
            d = json.loads(raw)
        except ValueError:
            d = {}
        url = relay_check_url(str(d.get("url") or "")) if isinstance(d, dict) else None
        if not url:
            return self.send_json({"error": "PageVault can't pass requests along to that address."}, 400)
        auth = d.get("auth") if isinstance(d.get("auth"), str) else None
        if auth is not None:
            if urllib.parse.urlsplit(url).hostname not in RELAY_AUTH_HOSTS or not re.fullmatch(r"[A-Za-z0-9_\-]{8,128}", auth):
                return self.send_json({"error": "PageVault can't send a key to that address."}, 400)
        if not relay_allowed(uid):
            return self.send_json({"error": "Too many requests at once. Wait a minute and try again."}, 429)
        code, body = relay_fetch(url, auth) if auth else relay_fetch(url)
        return self.send_json(body, code)

    # ---- shared spaces and bank sync: JSON messages, like the relay
    def app_message(self, method, tok, limit=65536):
        """Common start for an app's POSTed JSON message: CORS, sign-in and access checks. -> (viewer, page, message)"""
        self.extra_headers.update({"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Methods": "POST, OPTIONS",
                                   "Access-Control-Allow-Headers": "Content-Type", "Access-Control-Max-Age": "86400",
                                   "Cache-Control": "no-store"})
        if method == "OPTIONS":
            self.respond(204)
            return None
        if method != "POST":
            raise HTTPError(405, "Method not allowed")
        if not tok or tok[2]:
            raise HTTPError(401, "expired")
        uid, pid, _ = tok
        page = self.page_by_id(pid)
        viewer = self.conn.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
        if not page or not viewer or viewer["must_change"] or not can_view(self.conn, viewer, page):
            raise HTTPError(403, "forbidden")
        if (self.headers.get("Content-Type") or "").startswith("multipart/form-data"):
            fields, _ = parse_multipart(self.headers.get("Content-Type"), self.read_body(limit))
            raw = fields.get("pv_body") or "{}"
        else:
            raw = self.read_body(limit).decode("utf-8", "replace") or "{}"
        try:
            d = json.loads(raw)
        except ValueError:
            raise HTTPError(400, "Invalid JSON")
        if not isinstance(d, dict):
            raise HTTPError(400, "Invalid message")
        return viewer, page, d

    def route_link(self, method, tok):
        """Links: small named values one person's apps share with each other (for example A Better Language
        Tracker publishing a study plan that A Better Life Tracker reads). Only that person's own apps can
        read or change them; other people never see them."""
        got = self.app_message(method, tok, LINK_MAX + 4096)
        if not got:
            return
        viewer, page, d = got
        c, uid, a = self.conn, viewer["id"], d.get("a")
        name = str(d.get("name") or "")
        if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,63}", name):
            return self.send_json({"error": "A link name is 1–64 lowercase letters, digits, dots, dashes or underscores."}, 400)
        if a == "get":
            r = c.execute("SELECT l.v, l.updated, p.title FROM user_links l LEFT JOIN pages p ON p.id=l.from_page "
                          "WHERE l.user_id=? AND l.name=?", (uid, name)).fetchone()
            if not r:
                return self.send_json({"value": None})
            return self.send_json({"value": r["v"], "updated": r["updated"], "from": r["title"]})
        if a == "put":
            v = d.get("value")
            if not isinstance(v, str):
                return self.send_json({"error": "A link's value must be text (use JSON.stringify for objects)."}, 400)
            if len(v.encode("utf-8")) > LINK_MAX:
                return self.send_json({"error": "That's too big to share between apps (the limit is 1 MB)."}, 413)
            t = now()
            c.execute("INSERT INTO user_links(user_id, name, v, updated, from_page) VALUES(?,?,?,?,?) "
                      "ON CONFLICT(user_id, name) DO UPDATE SET v=excluded.v, updated=excluded.updated, from_page=excluded.from_page",
                      (uid, name, v, t, page["id"]))
            c.commit()
            return self.send_json({"ok": True, "updated": t})
        if a == "remove":
            c.execute("DELETE FROM user_links WHERE user_id=? AND name=?", (uid, name))
            c.commit()
            return self.send_json({"ok": True})
        return self.send_json({"error": "Unknown action"}, 400)

    def route_space(self, method, tok):
        got = self.app_message(method, tok, max(MAX_VALUE * 4, 32 << 20) if MAX_VALUE else 64 << 20)
        if not got:
            return
        viewer, page, d = got
        c, uid, pid, a = self.conn, viewer["id"], page["id"], d.get("a")
        try:
            sid = int(d.get("id") or 0)
        except (TypeError, ValueError):
            sid = 0
        err = lambda msg, code=400: self.send_json({"error": msg}, code)
        if a == "list":
            return self.send_json({"spaces": space_list(c, uid, pid), "me": viewer["username"]})
        if a == "create":
            name = str(d.get("name") or "").strip()[:SPACE_NAME_MAX] or "Shared"
            n = c.execute("SELECT COUNT(*) FROM space_members m JOIN spaces s ON s.id=m.space_id "
                          "WHERE m.user_id=? AND s.page_id=?", (uid, pid)).fetchone()[0]
            if n >= SPACE_MAX_PER_USER:
                return err("You're already in %d shared spaces for this app. Leave one first." % n)
            cur = c.execute("INSERT INTO spaces(page_id, name, owner_id, created, seq) VALUES(?,?,?,?,0)", (pid, name, uid, now()))
            c.execute("INSERT INTO space_members(space_id, user_id, status, invited_by, since) VALUES(?,?, 'member', NULL, ?)",
                      (cur.lastrowid, uid, now()))
            c.commit()
            return self.send_json({"id": cur.lastrowid, "spaces": space_list(c, uid, pid)})
        role = space_role(c, sid, uid, pid)
        if not role:
            return err("That shared space doesn't exist, or you're not in it anymore.", 404)
        if a == "accept":
            c.execute("UPDATE space_members SET status='member', since=? WHERE space_id=? AND user_id=?", (now(), sid, uid))
            c.commit()
            return self.send_json({"spaces": space_list(c, uid, pid)})
        if a == "leave":
            c.execute("DELETE FROM space_members WHERE space_id=? AND user_id=?", (sid, uid))
            space_drop_if_empty(c, sid)
            c.commit()
            return self.send_json({"spaces": space_list(c, uid, pid)})
        if role != "member":
            return err("Accept the invitation first.", 403)
        if a == "invite":
            who = str(d.get("user") or "").strip()
            u = c.execute("SELECT * FROM users WHERE username=? COLLATE NOCASE", (who,)).fetchone() if who else None
            if not u or not can_view(c, u, page):
                return err("No one named “%s” can open this app in PageVault. Check the username, and make sure "
                           "an admin has given them this app." % who[:60])
            if u["id"] == uid:
                return err("That's you. Invite the other person by their PageVault username.")
            c.execute("INSERT OR IGNORE INTO space_members(space_id, user_id, status, invited_by, since) VALUES(?,?, 'invited', ?, ?)",
                      (sid, u["id"], uid, now()))
            c.commit()
            return self.send_json({"spaces": space_list(c, uid, pid)})
        if a == "remove":
            who = str(d.get("user") or "")
            s = c.execute("SELECT owner_id FROM spaces WHERE id=?", (sid,)).fetchone()
            u = c.execute("SELECT id FROM users WHERE username=? COLLATE NOCASE", (who,)).fetchone()
            if not u:
                return err("No one by that name is in this space.")
            target = c.execute("SELECT status FROM space_members WHERE space_id=? AND user_id=?", (sid, u["id"])).fetchone()
            if not target:
                return err("No one by that name is in this space.")
            if target["status"] == "member" and s["owner_id"] != uid:
                return err("Only the person who set up this space can remove someone. They can leave on their own.", 403)
            c.execute("DELETE FROM space_members WHERE space_id=? AND user_id=?", (sid, u["id"]))
            c.commit()
            return self.send_json({"spaces": space_list(c, uid, pid)})
        if a == "rename":
            name = str(d.get("name") or "").strip()[:SPACE_NAME_MAX]
            if name:
                c.execute("UPDATE spaces SET name=? WHERE id=?", (name, sid))
                c.commit()
            return self.send_json({"spaces": space_list(c, uid, pid)})
        if a == "get":
            try:
                since = max(0, int(d.get("since") or 0))
            except (TypeError, ValueError):
                since = 0
            seq = c.execute("SELECT seq FROM spaces WHERE id=?", (sid,)).fetchone()["seq"]
            if since > seq:
                since = 0   # the space was rebuilt; send everything
            items = {r["k"]: r["v"] for r in c.execute("SELECT k, v FROM space_kv WHERE space_id=? AND ver>?", (sid, since))}
            gone = [r["k"] for r in c.execute("SELECT k FROM space_gone WHERE space_id=? AND ver>?", (sid, since))] if since else []
            return self.send_json({"items": items, "gone": gone, "ver": seq, "full": not since})
        if a == "put":
            sets, removes = d.get("set") or {}, d.get("remove") or []
            if not isinstance(sets, dict) or not isinstance(removes, list):
                return err("Invalid change")
            c.execute("BEGIN IMMEDIATE")
            seq = c.execute("SELECT seq FROM spaces WHERE id=?", (sid,)).fetchone()["seq"]
            for k, v in sets.items():
                k, v = str(k)[:512], v if isinstance(v, str) else json.dumps(v)
                if MAX_VALUE and len(v) > MAX_VALUE:
                    c.rollback()
                    return err("A saved value is too large.", 413)
                seq += 1
                c.execute("INSERT INTO space_kv(space_id,k,v,updated,ver,by_user) VALUES(?,?,?,?,?,?) "
                          "ON CONFLICT(space_id,k) DO UPDATE SET v=excluded.v, updated=excluded.updated, ver=excluded.ver, "
                          "by_user=excluded.by_user", (sid, k, v, now(), seq, uid))
                c.execute("DELETE FROM space_gone WHERE space_id=? AND k=?", (sid, k))
            for k in removes:
                k = str(k)[:512]
                if c.execute("DELETE FROM space_kv WHERE space_id=? AND k=?", (sid, k)).rowcount:
                    seq += 1
                    c.execute("INSERT INTO space_gone(space_id,k,ver) VALUES(?,?,?) ON CONFLICT(space_id,k) DO UPDATE SET ver=excluded.ver",
                              (sid, k, seq))
            c.execute("UPDATE spaces SET seq=? WHERE id=?", (seq, sid))
            c.commit()
            return self.send_json({"ok": True, "ver": seq})
        return err("Unknown request")

    def route_bank(self, method, tok):
        got = self.app_message(method, tok)
        if not got:
            return
        viewer, page, d = got
        c, uid, a = self.conn, viewer["id"], d.get("a")
        row = c.execute("SELECT * FROM bank_links WHERE user_id=?", (uid,)).fetchone()
        status = lambda r: {"connected": bool(r), "since": r["created"] if r else None, "last": (r["last"] or None) if r else None,
                            "left": BANK_PER_DAY - len([x for x in json.loads(r["calls"] or "[]") if x > now() - 86400]) if r else BANK_PER_DAY}
        if a == "status":
            return self.send_json(status(row))
        if a == "connect":
            access = bank_claim(str(d.get("token") or ""))
            c.execute("INSERT INTO bank_links(user_id, enc, created, last, calls) VALUES(?,?,?,0,'[]') "
                      "ON CONFLICT(user_id) DO UPDATE SET enc=excluded.enc, created=excluded.created",
                      (uid, seal(access), now()))
            c.execute("DELETE FROM bank_cache WHERE user_id=?", (uid,))
            c.commit()
            return self.send_json(status(c.execute("SELECT * FROM bank_links WHERE user_id=?", (uid,)).fetchone()))
        if a == "disconnect":
            c.execute("DELETE FROM bank_links WHERE user_id=?", (uid,))
            c.execute("DELETE FROM bank_cache WHERE user_id=?", (uid,))
            c.commit()
            return self.send_json(status(None))
        if a == "fetch":
            if not row:
                return self.send_json({"error": "Bank sync isn't connected yet."}, 409)
            calls = [x for x in json.loads(row["calls"] or "[]") if x > now() - 86400]
            if len(calls) >= BANK_PER_DAY:
                return self.send_json({"error": "SimpleFIN allows about %d updates a day, and you've used them. Try again tomorrow." % BANK_PER_DAY}, 429)
            try:
                start = int(d.get("start") or (now() - 30 * 86400))
                end = int(d["end"]) if d.get("end") else None
            except (TypeError, ValueError):
                return self.send_json({"error": "Invalid dates"}, 400)
            start = max(start, now() - 366 * 86400)
            pend = 1 if d.get("pending") else 0
            # the same request answered in the last 10 minutes (the app's connection dropped while SimpleFIN was slow):
            # hand that answer back instead of asking SimpleFIN again
            hit = c.execute("SELECT * FROM bank_cache WHERE user_id=?", (uid,)).fetchone()
            if hit and not end and hit["at"] > now() - BANK_REUSE and hit["start"] <= start and hit["pending"] >= pend:
                out = json.loads(hit["body"]); out["status"] = status(row); out["reused"] = True
                return self.send_json(out)
            try:
                access = unseal(row["enc"])
            except Exception:
                return self.send_json({"error": "PageVault can't read the saved bank key (secret.key changed). Connect again."}, 409)
            calls.append(now())
            c.execute("UPDATE bank_links SET calls=? WHERE user_id=?", (json.dumps(calls), uid))
            c.commit()
            out = bank_accounts(access, start, end, bool(pend))
            if not end:
                c.execute("INSERT INTO bank_cache(user_id, at, start, pending, body) VALUES(?,?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET "
                          "at=excluded.at, start=excluded.start, pending=excluded.pending, body=excluded.body", (uid, now(), start, pend, json.dumps(out)))
            c.execute("UPDATE bank_links SET last=? WHERE user_id=?", (now(), uid))
            c.commit()
            out["status"] = status(c.execute("SELECT * FROM bank_links WHERE user_id=?", (uid,)).fetchone())
            return self.send_json(out)
        return self.send_json({"error": "Unknown request"}, 400)

    def route_store(self, method, tok, key):
        self.extra_headers.update({
            "Access-Control-Allow-Origin": "*",
            "Access-Control-Allow-Methods": "GET, POST, PUT, DELETE, OPTIONS",
            "Access-Control-Allow-Headers": "Content-Type",
            "Access-Control-Max-Age": "86400",
            "Cache-Control": "no-store",
        })
        if method == "OPTIONS":
            return self.respond(204)
        if not tok:
            raise HTTPError(401, "invalid")
        uid, pid, expired = tok
        if expired:
            raise HTTPError(401, "expired")
        page = self.page_by_id(pid)
        viewer = self.conn.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
        if not page or not viewer or viewer["must_change"] or not can_view(self.conn, viewer, page):
            raise HTTPError(403, "forbidden")
        key = urllib.parse.unquote(key)
        if len(key) > 512:
            raise HTTPError(400, "key too long")
        c, ts = self.conn, now()

        if method in ("GET", "HEAD"):
            if not key:
                rows = c.execute("SELECT k, v FROM kv WHERE user_id=? AND page_id=?", (uid, pid)).fetchall()
                return self.send_json({r["k"]: r["v"] for r in rows})
            r = c.execute("SELECT v FROM kv WHERE user_id=? AND page_id=? AND k=?", (uid, pid, key)).fetchone()
            if not r:
                raise HTTPError(404, "not found")
            return self.respond(200, r["v"].encode(), "text/plain; charset=utf-8")

        if method == "PUT" and key:
            value = self.read_body(MAX_VALUE).decode("utf-8", "replace")
            ops = {"set": {key: value}}
        elif method == "DELETE":
            ops = {"remove": [key]} if key else {"clear": True}
        elif method == "POST" and not key:
            if (self.headers.get("Content-Type") or "").startswith("multipart/form-data"):
                fields, _ = parse_multipart(self.headers.get("Content-Type"), self.read_body(MAX_VALUE * 4))
                try:
                    ops = json.loads(fields.get("pv_body") or "{}")
                except ValueError:
                    raise HTTPError(400, "Invalid JSON")
            else:
                ops = self.read_json(MAX_VALUE * 4)
            if not isinstance(ops, dict):
                raise HTTPError(400, "bad batch")
        else:
            raise HTTPError(405, "Method not allowed")

        # Conflict protection: if the app says which version it last saw ("base"), refuse
        # the write when the server copy has changed since (another tab/device saved first).
        c.execute("BEGIN IMMEDIATE")
        base = ops.get("base")
        if isinstance(base, dict):
            touched = set(map(str, (ops.get("set") or {}).keys())) | set(map(str, ops.get("remove") or []))
            current = {r["k"]: r["ver"] for r in c.execute(
                "SELECT k, ver FROM kv WHERE user_id=? AND page_id=?", (uid, pid))}
            conflicts = [k for k in touched if current.get(k, 0) != int(base.get(k, 0) or 0)]
            if conflicts:
                c.rollback()
                return self.send_json({"error": "conflict", "conflicts": conflicts[:50]}, 409)
        if ops.get("clear"):
            c.execute("DELETE FROM kv WHERE user_id=? AND page_id=?", (uid, pid))
        for k in ops.get("remove") or []:
            c.execute("DELETE FROM kv WHERE user_id=? AND page_id=? AND k=?", (uid, pid, str(k)[:512]))
        new_vers = {}
        for k, v in (ops.get("set") or {}).items():
            k = str(k)[:512]
            v = v if isinstance(v, str) else json.dumps(v)
            if len(v) > MAX_VALUE:
                c.rollback()
                raise HTTPError(413, "value too large")
            old = c.execute("SELECT ver FROM kv WHERE user_id=? AND page_id=? AND k=?", (uid, pid, k)).fetchone()
            ver = next_ver(old[0] if old else 0)
            c.execute("INSERT INTO kv(user_id,page_id,k,v,updated,ver) VALUES(?,?,?,?,?,?) "
                      "ON CONFLICT(user_id,page_id,k) DO UPDATE SET v=excluded.v, updated=excluded.updated, "
                      "ver=excluded.ver", (uid, pid, k, v, ts, ver))
            new_vers[k] = ver
        used = usage(c, uid)
        if used > STORE_QUOTA:
            c.rollback()
            raise HTTPError(413, "storage quota exceeded")
        c.commit()
        self.send_json({"ok": True, "vers": new_vers})

    # ---- dashboard API
    def route_api(self, method, path):
        if method not in ("GET", "HEAD"):
            # CSRF protection: custom header + same-origin check
            if self.headers.get("X-PV") != "1":
                raise HTTPError(403, "Missing X-PV header")
            origin = self.headers.get("Origin")
            if origin and urllib.parse.urlsplit(origin).netloc != self.headers.get("Host"):
                raise HTTPError(403, "Cross-origin request refused")
        c = self.conn

        if path == "/api/me":
            u = self.current_user()
            users = c.execute("SELECT COUNT(*) FROM users").fetchone()[0]
            return self.send_json({
                "user": {"id": u["id"], "username": u["username"], "is_admin": bool(u["is_admin"]),
                         "must_change": bool(u["must_change"])} if u else None,
                "first_run": users == 0,
                "registration_open": users == 0 or get_setting(c, "registration_open", "0") == "1",
                "token_alert": token_alert(c) if u and u["is_admin"] and not u["must_change"] else None,
                "version": VERSION,
            })

        if path == "/api/login" and method == "POST":
            ip = self.client_address[0]
            if too_many_fails(ip):
                raise HTTPError(429, "Too many attempts. Try again in a few minutes.")
            d = self.read_json()
            u = c.execute("SELECT * FROM users WHERE username=?",
                          (str(d.get("username", "")).strip().lower(),)).fetchone()
            if not u or not check_pw(str(d.get("password", "")), u["pw"]):
                record_fail(ip)
                raise HTTPError(401, "Wrong username or password.")
            self.start_session(u["id"])
            return self.send_json({"ok": True})

        if path == "/api/register" and method == "POST":
            d = self.read_json()
            count = c.execute("SELECT COUNT(*) FROM users").fetchone()[0]
            if count and get_setting(c, "registration_open", "0") != "1":
                raise HTTPError(403, "Sign-ups are closed. Ask the admin for an account.")
            uid = self.create_user(d.get("username"), d.get("password"), is_admin=(count == 0))
            self.start_session(uid)
            return self.send_json({"ok": True})

        if path == "/api/logout" and method == "POST":
            raw = self.headers.get("Cookie") or ""
            for part in raw.split(";"):
                k, _, v = part.strip().partition("=")
                if k == COOKIE:
                    c.execute("DELETE FROM sessions WHERE token=?", (hashlib.sha256(v.encode()).hexdigest(),))
                    c.commit()
            self.extra_headers["Set-Cookie"] = "%s=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax" % COOKIE
            return self.send_json({"ok": True})

        user = self.current_user()
        if not user:
            raise HTTPError(401, "Please sign in.")
        if user["must_change"] and path != "/api/account/password":
            raise HTTPError(403, "Please choose a new password first.")

        # ---- everyone: the app launcher
        if path == "/api/apps" and method in ("GET", "HEAD"):
            return self.api_list_apps(user)

        m = re.fullmatch(r"/api/apps/(\d+)/data", path)
        if m:
            page = self.page_by_id(int(m.group(1)))
            if not page or not can_view(self.conn, user, page):
                raise HTTPError(404, "App not found")
            return self.api_page_data(method, user, page)

        if path == "/api/export" and method in ("GET", "HEAD"):
            return self.api_export_all(user)

        if path == "/api/prefs" and method in ("POST", "PUT"):
            p = clean_prefs(self.read_json(limit=32768))
            self.conn.execute("INSERT INTO user_prefs(user_id, v) VALUES(?,?) ON CONFLICT(user_id) DO UPDATE SET v=excluded.v",
                              (user["id"], json.dumps(p)))
            self.conn.commit()
            return self.send_json({"ok": True, "prefs": p})

        if path == "/api/weather" and method in ("GET", "HEAD"):
            try:
                lat, lon = float(self.q("lat")), float(self.q("lon"))
            except ValueError:
                raise HTTPError(400, "Bad location")
            try:
                return self.send_json(weather_for(lat, lon, "c" if self.q("units") == "c" else "f"))
            except Exception:
                raise HTTPError(502, "Couldn't reach the weather service.")

        if path == "/api/geocode" and method in ("GET", "HEAD"):
            try:
                return self.send_json({"results": geocode(self.q("q"))})
            except Exception:
                raise HTTPError(502, "Couldn't reach the place search.")

        if path == "/api/account/password" and method == "POST":
            d = self.read_json()
            # right after signing in with a temporary password we don't ask for it again
            if not user["must_change"] and not check_pw(str(d.get("current", "")), user["pw"]):
                raise HTTPError(400, "Current password is wrong.")
            if check_pw(str(d.get("new", "")), user["pw"]):
                raise HTTPError(400, "Pick a password different from your current one.")
            self.set_password(user["id"], d.get("new"))
            return self.send_json({"ok": True})

        if path.startswith("/api/admin/"):
            if not user["is_admin"]:
                raise HTTPError(403, "Admins only")
            return self.route_admin(method, path, user)

        raise HTTPError(404, "Unknown API endpoint")

    def create_user(self, username, password, is_admin=False, must_change=False):
        username = str(username or "").strip().lower()
        if not USERNAME_RE.match(username):
            raise HTTPError(400, "Username must be 2-32 characters: letters, numbers, dot, dash or underscore.")
        password = str(password or "")
        if len(password) < 8:
            raise HTTPError(400, "Password must be at least 8 characters.")
        try:
            cur = self.conn.execute("INSERT INTO users(username,pw,is_admin,must_change,created) VALUES(?,?,?,?,?)",
                                    (username, hash_pw(password), 1 if is_admin else 0, 1 if must_change else 0, now()))
        except sqlite3.IntegrityError:
            raise HTTPError(409, "That username is taken.")
        self.conn.commit()
        return cur.lastrowid

    def set_password(self, uid, password, must_change=False):
        password = str(password or "")
        if len(password) < 8:
            raise HTTPError(400, "Password must be at least 8 characters.")
        self.conn.execute("UPDATE users SET pw=?, must_change=? WHERE id=?",
                          (hash_pw(password), 1 if must_change else 0, uid))
        self.conn.commit()

    def page_json(self, p, user, admin=False):
        keys = self.conn.execute("SELECT COUNT(*) FROM kv WHERE user_id=? AND page_id=?",
                                 (user["id"], p["id"])).fetchone()[0]
        used = (usage(self.conn, user["id"], p["id"]), keys)
        d = {"id": p["id"], "title": p["title"], "slug": p["slug"], "description": p["description"],
             "visibility": p["visibility"], "files": p["files"], "bytes": p["bytes"],
             "created": p["created"], "updated": p["updated"], "url": "/a/%s/" % p["slug"],
             "data_bytes": used[0], "data_keys": used[1],
             "icon": "/icon/%d?v=%s" % (p["id"], p["icon"].split(".")[-1]) if p["icon"] else None}
        if admin:
            d["uploaded_by"] = p["owner"]
            d["entry"] = p["entry"]
            d["version"] = p["source_version"]
            d["access"] = [r[0] for r in self.conn.execute(
                "SELECT user_id FROM page_access WHERE page_id=?", (p["id"],))]
        return d

    def api_list_apps(self, user):
        rows = self.conn.execute(self.PAGE_SELECT + "ORDER BY p.title COLLATE NOCASE").fetchall()
        apps = [self.page_json(p, user) for p in rows if can_view(self.conn, user, p)]
        use = {r[0]: (r[1], r[2]) for r in self.conn.execute(
            "SELECT page_id, opens, last FROM app_usage WHERE user_id=?", (user["id"],))}
        for a in apps:
            a["opens"], a["last_open"] = use.get(a["id"], (0, 0))
        used = usage(self.conn, user["id"])
        self.send_json({"apps": apps, "storage": {"used": used, "quota": 0 if STORE_QUOTA == NO_LIMIT else STORE_QUOTA},
                        "prefs": get_prefs(self.conn, user["id"]), "standalone": STANDALONE_URL})

    def unique_slug(self, base, exclude=None):
        return unique_slug(self.conn, base, exclude)

    def set_access(self, pid, user_ids):
        self.conn.execute("DELETE FROM page_access WHERE page_id=?", (pid,))
        for uid in user_ids:
            self.conn.execute("INSERT OR IGNORE INTO page_access(page_id,user_id) "
                              "SELECT ?, id FROM users WHERE id=?", (pid, int(uid)))

    def api_upload(self, user):
        fname = urllib.parse.unquote(self.headers.get("X-Filename") or "")
        ext = os.path.splitext(fname.lower())[1]
        if ext not in (".html", ".htm", ".zip"):
            raise HTTPError(400, "Upload an .html file or a .zip of your site.")
        replace = self.q("replace")
        page = None
        if replace:
            page = self.page_by_id(int(replace)) if replace.isdigit() else None
            if not page:
                raise HTTPError(404, "App not found")
        vis = self.q("visibility") or "selected"
        if vis not in VISIBILITIES:
            raise HTTPError(400, "Bad visibility")
        try:
            access = [int(x) for x in self.q("access").split(",") if x.strip()]
        except ValueError:
            raise HTTPError(400, "Bad access list")
        upload, size = self.body_to_tempfile(MAX_UPLOAD)
        try:
            new = None
            if not page:
                new = {"owner_id": user["id"], "title": (self.q("title").strip() or pretty_name(fname))[:120],
                       "slug": self.q("slug"), "description": self.q("description").strip()[:300],
                       "visibility": vis, "access": access}
            pid = install_bundle(self.conn, upload, ext if ext != ".htm" else ".html", size,
                                 page_id=page["id"] if page else None, new=new)
            # remember which file this came from, so GitHub updates can find it later
            label, _ = parse_version(fname)
            key = (page["source_key"] if page and page["source_key"] else "") or pretty_name(fname).lower()
            self.conn.execute("UPDATE pages SET source_key=?, source_path=?, source_sha='', source_version=? "
                              "WHERE id=?", (key, fname, label, pid))
            self.conn.commit()
            self.send_json(self.page_json(self.page_by_id(pid), user, admin=True))
        finally:
            os.unlink(upload)

    def api_edit_page(self, user, page):
        d = self.read_json()
        title, slug, vis, desc = page["title"], page["slug"], page["visibility"], page["description"]
        if "title" in d:
            title = str(d["title"]).strip()[:120] or title
        if "description" in d:
            desc = str(d["description"]).strip()[:300]
        if "visibility" in d:
            if d["visibility"] not in VISIBILITIES:
                raise HTTPError(400, "Bad visibility")
            vis = d["visibility"]
        if "slug" in d:
            slug = str(d["slug"]).strip().lower()
            if not SLUG_RE.match(slug):
                raise HTTPError(400, "Link name can use lowercase letters, numbers and dashes.")
            if self.unique_slug(slug, page["id"]) != slug:
                raise HTTPError(409, "Another app already uses that link.")
        self.conn.execute("UPDATE pages SET title=?, slug=?, description=?, visibility=?, updated=? WHERE id=?",
                          (title, slug, desc, vis, now(), page["id"]))
        if isinstance(d.get("access"), list):
            self.set_access(page["id"], d["access"])
        self.conn.commit()
        self.send_json(self.page_json(self.page_by_id(page["id"]), user, admin=True))

    def api_page_data(self, method, user, page):
        c, uid, pid = self.conn, user["id"], page["id"]
        if method in ("GET", "HEAD"):
            rows = c.execute("SELECT k, v FROM kv WHERE user_id=? AND page_id=? ORDER BY k", (uid, pid)).fetchall()
            body = json.dumps({r["k"]: r["v"] for r in rows}, indent=2).encode()
            return self.respond(200, body, "application/json", {
                "Content-Disposition": 'attachment; filename="%s-data.json"' % page["slug"]})
        if method == "DELETE":
            c.execute("DELETE FROM kv WHERE user_id=? AND page_id=?", (uid, pid))
            c.execute("DELETE FROM page_files WHERE user_id=? AND page_id=?", (uid, pid))
            c.commit()
            drop_files(c, uid=uid, pid=pid)
            return self.send_json({"ok": True})
        if method == "POST":  # import (replaces everything)
            d = self.read_json(MAX_UPLOAD)
            if not isinstance(d, dict):
                raise HTTPError(400, "Import file must be a JSON object of key/value pairs.")
            c.execute("DELETE FROM kv WHERE user_id=? AND page_id=?", (uid, pid))
            ts = now()
            for k, v in d.items():
                v = v if isinstance(v, str) else json.dumps(v)
                c.execute("INSERT INTO kv(user_id,page_id,k,v,updated,ver) VALUES(?,?,?,?,?,?)",
                          (uid, pid, str(k)[:512], v, ts, next_ver(0)))
            used = usage(c, uid)
            if used > STORE_QUOTA:
                c.rollback()
                raise HTTPError(413, "That would go over the storage quota.")
            c.commit()
            return self.send_json({"ok": True, "keys": len(d)})
        raise HTTPError(405, "Method not allowed")

    def api_export_all(self, user):
        """One zip with every app this person can open: the app itself (opens as a plain HTML file),
        their saved data in the same format as the ⋯ menu's export, their attachments and the shared
        spaces they belong to. Built in a temporary folder and sent in pieces, so big backups are fine."""
        c, uid = self.conn, user["id"]
        pages = [p for p in c.execute(self.PAGE_SELECT + "ORDER BY p.title COLLATE NOCASE").fetchall()
                 if can_view(c, user, p)]
        day = time.strftime("%Y-%m-%d")
        root = "PageVault backup %s %s" % (safe_name(user["username"]), day)
        work = tempfile.mkdtemp(dir=TMP_DIR)
        try:
            zpath = os.path.join(work, "backup.zip")
            packed = (".html", ".htm", ".json", ".js", ".mjs", ".css", ".txt", ".svg", ".csv", ".md", ".xml", ".wasm")
            manifest = {"made": day, "user": user["username"], "pagevault": VERSION, "apps": []}
            with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
                def add_bytes(name, data):
                    z.writestr(root + "/" + name, data)

                def add_file(name, src):
                    how = zipfile.ZIP_DEFLATED if src.lower().endswith(packed) else zipfile.ZIP_STORED
                    z.write(src, root + "/" + name, compress_type=how)

                used = set()
                for p in pages:
                    folder = safe_name(p["title"]) or ("app-%d" % p["id"])
                    while folder.lower() in used:
                        folder += " (%d)" % p["id"]
                    used.add(folder.lower())
                    keys = p.keys()
                    info = {"title": p["title"], "folder": folder,
                            "version": (p["source_version"] if "source_version" in keys else None) or None}
                    # the app itself
                    d = page_dir(p["id"])
                    if os.path.isdir(d):
                        files = []
                        for base, dirs, names in os.walk(d):
                            dirs[:] = [x for x in dirs if not x.startswith(".")]
                            files += [os.path.join(base, n) for n in names]
                        if len(files) == 1 and p["entry"].lower().endswith((".html", ".htm")):
                            info["open"] = folder + ".html"
                            add_file(folder + "/" + info["open"], files[0])
                        else:
                            info["open"] = "app/" + p["entry"]
                            for f in files:
                                add_file(folder + "/app/" + os.path.relpath(f, d).replace(os.sep, "/"), f)
                    # saved data (same format the ⋯ menu exports and imports)
                    rows = c.execute("SELECT k, v FROM kv WHERE user_id=? AND page_id=? ORDER BY k",
                                     (uid, p["id"])).fetchall()
                    if rows:
                        add_bytes(folder + "/data.json", json.dumps({r["k"]: r["v"] for r in rows}, indent=2))
                    info["keys"] = len(rows)
                    # attachments
                    att, names = [], set()
                    for r in c.execute("SELECT id, name, type, size, created FROM page_files WHERE user_id=? AND page_id=? "
                                       "ORDER BY created", (uid, p["id"])):
                        src = file_path(uid, p["id"], r["id"])
                        if not os.path.isfile(src):
                            continue
                        stem, ext = os.path.splitext(safe_name(r["name"]) or r["id"])
                        name, n = stem + ext, 2
                        while name.lower() in names:
                            name, n = "%s (%d)%s" % (stem, n, ext), n + 1
                        names.add(name.lower())
                        add_file(folder + "/files/" + name, src)
                        att.append({"id": r["id"], "name": r["name"], "saved_as": "files/" + name,
                                    "type": r["type"], "size": r["size"], "created": r["created"]})
                    if att:
                        add_bytes(folder + "/files.json", json.dumps(att, indent=2))
                    info["files"] = len(att)
                    # shared spaces this person belongs to
                    spaces = []
                    for sp in c.execute("SELECT s.id, s.name FROM spaces s JOIN space_members m ON m.space_id=s.id "
                                        "WHERE s.page_id=? AND m.user_id=? AND m.status='member' ORDER BY s.id",
                                        (p["id"], uid)).fetchall():
                        members = [r[0] for r in c.execute(
                            "SELECT u.username FROM space_members m JOIN users u ON u.id=m.user_id "
                            "WHERE m.space_id=? AND m.status='member' ORDER BY u.username", (sp["id"],))]
                        items = {r["k"]: r["v"] for r in c.execute(
                            "SELECT k, v FROM space_kv WHERE space_id=? ORDER BY k", (sp["id"],))}
                        spaces.append({"name": sp["name"], "members": members, "items": items})
                    if spaces:
                        add_bytes(folder + "/shared spaces.json", json.dumps(spaces, indent=2))
                    info["shared_spaces"] = len(spaces)
                    manifest["apps"].append(info)
                links = {r["name"]: {"value": r["v"], "updated": r["updated"]}
                         for r in c.execute("SELECT name, v, updated FROM user_links WHERE user_id=? ORDER BY name", (uid,))}
                if links:
                    add_bytes("app links.json", json.dumps(links, indent=2))
                add_bytes("home screen settings.json", json.dumps(get_prefs(c, uid), indent=2))
                add_bytes("backup.json", json.dumps(manifest, indent=2))
                add_bytes("README.txt", EXPORT_README.replace("{user}", user["username"]).replace("{day}", day))
            size = os.path.getsize(zpath)
            self.send_response(200)
            self.send_header("Content-Type", "application/zip")
            self.send_header("Content-Length", str(size))
            self.send_header("Content-Disposition", 'attachment; filename="%s.zip"; filename*=UTF-8\'\'%s.zip'
                             % (root.encode("ascii", "replace").decode(), urllib.parse.quote(root)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            for k, v in self.extra_headers.items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                with open(zpath, "rb") as f:
                    shutil.copyfileobj(f, self.wfile, 1024 * 1024)
        finally:
            shutil.rmtree(work, ignore_errors=True)

    def route_updates(self, method, path, me):
        c = self.conn
        if path == "/api/admin/updates" and method in ("GET", "HEAD"):
            cfg = gh_config(c)
            log = [dict(r) for r in c.execute("SELECT ts, page_id, title, version, path, how FROM update_log "
                                              "ORDER BY id DESC LIMIT 20")]
            return self.send_json({
                "config": {"repo": cfg["repo"], "branch": cfg["branch"], "folder": cfg["folder"],
                           "has_token": bool(cfg["token"]), "auto": cfg["auto"], "interval": cfg["interval"]},
                "last_check": int(get_setting(c, "gh_last_check", "0") or 0),
                "last_error": get_setting(c, "gh_last_error", ""),
                "token_expires": int(get_setting(c, "gh_token_expires", "0") or 0) or None,
                "token_alert": token_alert(c, ignore_snooze=True),
                "report": json.loads(get_setting(c, "gh_report", "[]") or "[]"),
                "log": log})
        if path == "/api/admin/updates/config" and method == "POST":
            d = self.read_json()
            repos = []
            for line in re.split(r"[\s,]+", str(d.get("repo", ""))):
                r = re.sub(r"^(https?://)?(www\.)?github\.com/", "", line.strip().strip("/")).removesuffix(".git")
                if not r:
                    continue
                if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", r):
                    raise HTTPError(400, "Each repo should look like your-name/repo-name (got '%s')" % r)
                if r not in repos:
                    repos.append(r)
            set_setting(c, "gh_repo", "\n".join(repos))
            set_setting(c, "gh_branch", str(d.get("branch") or "main").strip())
            set_setting(c, "gh_folder", str(d.get("folder") or "").strip().strip("/"))
            set_setting(c, "gh_auto", "1" if d.get("auto") else "0")
            try:
                interval = max(5, min(1440, int(d.get("interval") or 60)))
            except (TypeError, ValueError):
                raise HTTPError(400, "Check interval must be a number of minutes.")
            set_setting(c, "gh_interval", str(interval))
            if d.get("token"):
                set_setting(c, "gh_token", str(d["token"]).strip())
                for k in ("gh_token_expires", "gh_token_rejected", "gh_alert_snooze"):  # new token: start fresh
                    set_setting(c, k, "")
            if d.get("clear_token"):
                set_setting(c, "gh_token", "")
            set_setting(c, "gh_report", "[]")
            c.commit()
            return self.send_json({"ok": True})
        if path == "/api/admin/updates/snooze" and method == "POST":
            set_setting(c, "gh_alert_snooze", str(now() + 86400))
            c.commit()
            return self.send_json({"ok": True})
        if path == "/api/admin/updates/check" and method == "POST":
            try:
                report, _ = run_update_check(c, auto_install=False)
            except UpdateError as e:
                raise HTTPError(400, str(e))
            return self.send_json({"report": report})
        if path == "/api/admin/updates/install" and method == "POST":
            d = self.read_json()
            cfg = gh_config(c)
            try:
                with UPDATE_LOCK:
                    pid = install_from_repo(c, cfg, str(d.get("key", "")), str(d.get("sha", "")),
                                            page_id=int(d["app_id"]) if d.get("app_id") else None,
                                            owner_id=me["id"])
                report = build_report(c, cached_repo_versions(cfg))
                set_setting(c, "gh_report", json.dumps(report))
                save_token_state(c)
                c.commit()
            except UpdateError as e:
                raise HTTPError(400, str(e))
            return self.send_json({"ok": True, "app_id": pid, "report": report})
        raise HTTPError(404, "Unknown updates endpoint")

    def admin_count(self, exclude=None):
        return self.conn.execute("SELECT COUNT(*) FROM users WHERE is_admin=1 AND id IS NOT ?",
                                 (exclude,)).fetchone()[0]

    def route_admin(self, method, path, me):
        c = self.conn
        # -- apps
        if path == "/api/admin/apps":
            if method in ("GET", "HEAD"):
                rows = c.execute(self.PAGE_SELECT + "ORDER BY p.title COLLATE NOCASE").fetchall()
                users = c.execute("SELECT id, username, is_admin FROM users ORDER BY username").fetchall()
                return self.send_json({"apps": [self.page_json(p, me, admin=True) for p in rows],
                                       "users": [dict(u) for u in users],
                                       "limits": {"upload": 0 if MAX_UPLOAD == NO_LIMIT else MAX_UPLOAD}})
            if method == "POST":
                return self.api_upload(me)
        m = re.fullmatch(r"/api/admin/apps/(\d+)", path)
        if m:
            page = self.page_by_id(int(m.group(1)))
            if not page:
                raise HTTPError(404, "App not found")
            if method == "PATCH":
                return self.api_edit_page(me, page)
            if method == "DELETE":
                c.execute("DELETE FROM pages WHERE id=?", (page["id"],))
                c.commit()
                shutil.rmtree(page_dir(page["id"]), ignore_errors=True)
                remove_icon_files(page["id"])
                drop_files(c, pid=page["id"])
                return self.send_json({"ok": True})
        m = re.fullmatch(r"/api/admin/apps/(\d+)/icon", path)
        if m:
            page = self.page_by_id(int(m.group(1)))
            if not page:
                raise HTTPError(404, "App not found")
            if method == "POST":
                body = self.read_body(MAX_ICON)
                ext = sniff_image(body)
                if not ext:
                    raise HTTPError(400, "Use a PNG, JPG, GIF, WebP or SVG image.")
                remove_icon_files(page["id"])
                with open(os.path.join(ICON_DIR, "%d.%s" % (page["id"], ext)), "wb") as f:
                    f.write(body)
                c.execute("UPDATE pages SET icon=? WHERE id=?", ("%s.%d" % (ext, time.time() * 1000), page["id"]))
                c.commit()
                return self.send_json(self.page_json(self.page_by_id(page["id"]), me, admin=True))
            if method == "DELETE":
                remove_icon_files(page["id"])
                c.execute("UPDATE pages SET icon='' WHERE id=?", (page["id"],))
                c.commit()
                return self.send_json({"ok": True})

        # -- GitHub updates
        if path.startswith("/api/admin/updates"):
            return self.route_updates(method, path, me)

        # -- people
        if path == "/api/admin/users" and method in ("GET", "HEAD"):
            rows = c.execute(
                "SELECT u.id, u.username, u.is_admin, u.must_change, u.created, "
                "(SELECT COALESCE(SUM(LENGTH(k)+LENGTH(v)),0) FROM kv WHERE kv.user_id=u.id) + "
                "(SELECT COALESCE(SUM(size),0) FROM page_files f WHERE f.user_id=u.id) AS data_bytes "
                "FROM users u ORDER BY u.username").fetchall()
            users = []
            for r in rows:
                d = dict(r)
                d["apps"] = [x[0] for x in c.execute("SELECT page_id FROM page_access WHERE user_id=?", (r["id"],))]
                users.append(d)
            apps = c.execute("SELECT id, title, visibility FROM pages ORDER BY title COLLATE NOCASE").fetchall()
            return self.send_json({"users": users, "apps": [dict(a) for a in apps],
                                   "registration_open": get_setting(c, "registration_open", "0") == "1"})
        if path == "/api/admin/users" and method == "POST":
            d = self.read_json()
            uid = self.create_user(d.get("username"), d.get("password"), bool(d.get("is_admin")), must_change=True)
            for pid in d.get("apps") or []:
                c.execute("INSERT OR IGNORE INTO page_access(page_id,user_id) SELECT id, ? FROM pages WHERE id=?",
                          (uid, int(pid)))
            c.commit()
            return self.send_json({"ok": True, "id": uid})
        if path == "/api/admin/settings" and method in ("POST", "PATCH"):
            d = self.read_json()
            if "registration_open" in d:
                set_setting(c, "registration_open", "1" if d["registration_open"] else "0")
            c.commit()
            return self.send_json({"ok": True})
        m = re.fullmatch(r"/api/admin/users/(\d+)(/password)?", path)
        if m:
            uid = int(m.group(1))
            if not c.execute("SELECT 1 FROM users WHERE id=?", (uid,)).fetchone():
                raise HTTPError(404, "No such user")
            if m.group(2) and method == "POST":
                self.set_password(uid, self.read_json().get("password"), must_change=uid != me["id"])
                c.execute("DELETE FROM sessions WHERE user_id=?", (uid,))
                c.commit()
                return self.send_json({"ok": True})
            if not m.group(2) and method == "PATCH":
                d = self.read_json()
                if "is_admin" in d:
                    if not d["is_admin"] and self.admin_count(exclude=uid) == 0:
                        raise HTTPError(400, "There must be at least one admin.")
                    c.execute("UPDATE users SET is_admin=? WHERE id=?", (1 if d["is_admin"] else 0, uid))
                if isinstance(d.get("apps"), list):
                    c.execute("DELETE FROM page_access WHERE user_id=?", (uid,))
                    for pid in d["apps"]:
                        c.execute("INSERT OR IGNORE INTO page_access(page_id,user_id) "
                                  "SELECT id, ? FROM pages WHERE id=?", (uid, int(pid)))
                c.commit()
                return self.send_json({"ok": True})
            if not m.group(2) and method == "DELETE":
                if uid == me["id"]:
                    raise HTTPError(400, "You can't delete your own account.")
                c.execute("DELETE FROM users WHERE id=?", (uid,))  # their saved data goes with them
                c.commit()
                drop_files(c, uid=uid)
                return self.send_json({"ok": True})
        raise HTTPError(404, "Unknown admin endpoint")


def main():
    global SECRET
    SECRET = init_storage()
    httpd = ThreadingHTTPServer((HOST, PORT), Handler)
    httpd.daemon_threads = True
    threading.Thread(target=update_loop, daemon=True).start()
    print("PageVault %s listening on http://%s:%d  (data in %s)" % (VERSION, HOST, PORT, DATA_DIR), flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
