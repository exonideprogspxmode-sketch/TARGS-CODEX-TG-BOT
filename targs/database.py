"""Settings from .env and the local database."""
import os
import sys
import json
import time
import glob
import asyncio
import shutil
import sqlite3
import secrets
import logging
import hashlib
import threading
import subprocess

log = logging.getLogger("targs_code_bot")
# the project folder, one level above this package: .env, the database and keys stay where they were
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load_env_file():
    path = os.path.join(BASE_DIR, ".env")
    if not os.path.isfile(path):
        return
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_env_file()


def _int(name, default):
    try:
        return int(os.getenv(name, "") or default)
    except ValueError:
        return default


def _flag(name, default="1"):
    return os.getenv(name, default).strip() not in ("0", "false", "off", "")


BRAND = DEVELOPER = "TARGS CODE"
VERSION = "TARGS CODE v21.0"
BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
ADMIN_IDS = {int(x) for x in os.getenv("ADMIN_IDS", "").replace(" ", "").split(",") if x.lstrip("-").isdigit()}
ADMIN_USERNAME = os.getenv("ADMIN_USERNAME", "targscodex").strip().lstrip("@")

DATA_DIR = os.path.abspath(os.getenv("DATA_DIR", BASE_DIR))
DATA_FILE = os.path.join(DATA_DIR, os.getenv("DATA_FILE", "targs_code_data.db"))
BACKUPS_DIR = os.path.join(DATA_DIR, os.getenv("BACKUPS_DIR", "db_backups"))
HOSTING_ROOT = os.path.join(DATA_DIR, os.getenv("HOSTING_ROOT", "hosted_bots"))
BACKUPS_KEEP = max(1, _int("BACKUPS_KEEP", 48))
AUTOSAVE_MINUTES = max(1, _int("AUTOSAVE_MINUTES", 30))
BILLING_TICK_SECONDS = max(10, _int("BILLING_TICK_SECONDS", 60))
HOST_HEALTHCHECK_SECONDS = max(10, _int("HOST_HEALTHCHECK_SECONDS", 30))

USE_PREMIUM_EMOJI = _flag("USE_PREMIUM_EMOJI")
VIP_PRICE = _int("VIP_PRICE", 300)
VIP_DAYS = _int("VIP_DAYS", 30)
BROADCAST_CONCURRENCY = max(1, _int("BROADCAST_CONCURRENCY", 20))
BROADCAST_DELAY = float(os.getenv("BROADCAST_DELAY", "0.8"))
MAX_TICKETS_KEPT, MAX_LOGS_KEPT = 500, 300
STARS_ENABLED = _flag("STARS_ENABLED")
STAR_VIP_PRICE = _int("STAR_VIP_PRICE", 150)
STAR_COIN_PACKS = {"100 Coins": (100, 25), "500 Coins": (500, 100), "1500 Coins": (1500, 250)}
STAR_HOSTING_PLANS = {"7 Days": (168, 120), "30 Days": (720, 350), "90 Days": (2160, 900)}
HOSTING_PLANS = {"7 Days": (168, 150), "30 Days": (720, 450), "90 Days": (2160, 1100)}

PREMIUM_STARS_PER_COIN = max(1, _int("PREMIUM_STARS_PER_COIN", 8))
TG_DOWNLOAD_LIMIT_MB = 20
MAX_UPLOAD_MB = min(_int("MAX_UPLOAD_MB", 20), TG_DOWNLOAD_LIMIT_MB)
FREE_TRIAL_HOURS = _int("FREE_TRIAL_HOURS", 3)
FREE_MAX_SLOTS = _int("FREE_MAX_SLOTS", 2)
HOST_MEMORY_MB = _int("HOST_MEMORY_MB", 512)
HOST_MAX_PROCESSES = _int("HOST_MAX_PROCESSES", 64)
HOST_MAX_CONCURRENT_BOTS = _int("HOST_MAX_CONCURRENT_BOTS", 40)
HOST_AUTO_RESTARTS = _int("HOST_AUTO_RESTARTS", 3)
HOST_LOG_MAX_MB = _int("HOST_LOG_MAX_MB", 5)
HOST_ALLOW_ANY_PKG = _flag("HOST_ALLOW_ANY_PKG", "1")  # packages install only after admin approval
IS_TERMUX = "com.termux" in os.getenv("PREFIX", "")
# Android shared storage cannot hold virtual environments (no symlinks, no exec), so keep them in HOME there
HOST_ENV_ROOT = os.getenv("HOST_ENV_ROOT") or (
    os.path.expanduser("~/.targs_envs") if DATA_DIR.startswith(("/storage/", "/sdcard")) else
    os.path.join(HOSTING_ROOT, "_envs"))
# Premium programs and their libraries. Android shared storage cannot load native libraries, so use HOME there.
PREMIUM_ROOT = os.getenv("PREMIUM_ROOT") or (
    os.path.expanduser("~/.targs_premium") if DATA_DIR.startswith(("/storage/", "/sdcard")) else
    os.path.join(DATA_DIR, "premium"))
HOST_USE_DOCKER = os.getenv("HOST_USE_DOCKER", "auto").strip().lower()
HOST_PIP_ALLOWLIST = {
    "python-telegram-bot", "pytelegrambotapi", "telebot", "aiogram", "pyrogram", "tgcrypto", "telethon",
    "requests", "httpx", "aiohttp", "python-dotenv", "pytz", "tzdata", "beautifulsoup4", "lxml", "pillow",
    "numpy", "pandas", "sqlalchemy", "motor", "pymongo", "dnspython", "redis", "apscheduler", "aiofiles",
    "aiosqlite", "pyyaml", "qrcode", "python-dateutil", "psutil", "flask", "fastapi", "uvicorn", "pydantic",
    "openai", "google-generativeai", "cryptography", "pycryptodome", "pyzipper", "yt-dlp", "gtts", "rich",
}

GROUP_MAX_PER_USER = _int("GROUP_MAX_PER_USER", 3)
GROUP_AUTO_DELETE_LINKS = _flag("GROUP_AUTO_DELETE_LINKS")
GROUP_AUTO_DELETE_FILES = _flag("GROUP_AUTO_DELETE_FILES")
GROUP_DELETE_MENTIONS = _flag("GROUP_DELETE_MENTIONS", "0")
GROUP_ABUSE_THRESHOLD = _int("GROUP_ABUSE_THRESHOLD", 15)
GROUP_ABUSE_WINDOW_SEC = _int("GROUP_ABUSE_WINDOW_SEC", 60)
GROUP_REPORT_TO_ADMINS = _flag("GROUP_REPORT_TO_ADMINS")


def docker_available():
    if HOST_USE_DOCKER in ("0", "off", "false") or not shutil.which("docker"):
        return False
    try:
        return subprocess.run(["docker", "info"], capture_output=True, timeout=5).returncode == 0
    except Exception:
        return False


DOCKER_AVAILABLE = docker_available()


def validate_config():
    problems = []
    if ":" not in BOT_TOKEN:
        problems.append("BOT_TOKEN is missing. Put BOT_TOKEN=... in the .env file (see .env.example)")
    if not ADMIN_IDS:
        problems.append("ADMIN_IDS is missing. Put ADMIN_IDS=123456789 in the .env file")
    if problems:
        lines = [f"┌─● {BRAND}: CONFIG ERROR"] + [f"├─● {p}" for p in problems] + ["└─● fix .env and start again"]
        print("\033[1;32m" + "\n".join(lines) + "\033[0m")
        sys.exit(1)


# ------------------------------ database ------------------------------
os.makedirs(DATA_DIR, exist_ok=True)
_lock = threading.Lock()
DEFAULT = {
    "channels": [], "join_requests": {}, "users": [], "banned": [], "maintenance": False, "force_join": True,
    "welcome": "", "total_generated": 0, "coins": {}, "files": {}, "referrals": {}, "referred_by": {},
    "purchases": {}, "refer_bonus": 50, "daily_bonus": 10, "last_daily": {}, "coupons": {}, "used_coupons": {},
    "tickets": [], "logs": [], "vip": {}, "ratings": {}, "next_ticket_id": 1, "hosted_bots": {},
    "hosting_seconds": {}, "next_bot_id": 1, "trial_used": [], "star_payments": [], "profiles": {},
    "groups": {}, "user_groups": {}, "abuse_reports": [], "premium": {}, "assistant": {}, "guard": {}, "pay": {}, "subs": [], "streak": {}, "report_day": "", "phones": {}, "phone_mode": "off", "fb_seen": {}, "fb_done": [], "orders": [], "pay_open": {}, "pay_reminded": 0, "lineage": "",
}


def _fresh_default():
    return json.loads(json.dumps(DEFAULT))


def _conn(path=None):
    c = sqlite3.connect(path or DATA_FILE, timeout=30)
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("CREATE TABLE IF NOT EXISTS kv(k TEXT PRIMARY KEY,v TEXT)")
    return c


# a second copy in the home folder survives a deleted or broken project folder
MIRROR_DIR = os.getenv("BACKUP_MIRROR_DIR") or os.path.expanduser(
    os.path.join("~/.targs_backup", hashlib.sha1(DATA_FILE.encode()).hexdigest()[:10]))
RECOVERED = ""


def backup_files():
    """Every backup we have, newest first."""
    found = [p for folder in (BACKUPS_DIR, MIRROR_DIR) for p in glob.glob(os.path.join(folder, "targs_code_*.db"))]
    return sorted(found, key=os.path.basename, reverse=True)


def _read_live():
    c = _conn()
    try:
        row = c.execute("SELECT v FROM kv WHERE k='db'").fetchone()
    finally:
        c.close()
    return json.loads(row[0]) if row else None


def _recover():
    """Keep the damaged files aside and put the newest good backup in their place."""
    global RECOVERED
    for path in backup_files():
        try:
            _read_backup(path)
        except Exception:
            continue
        stamp = time.strftime("%Y%m%d_%H%M%S")
        for suffix in ("", "-wal", "-shm"):
            if os.path.exists(DATA_FILE + suffix):
                os.replace(DATA_FILE + suffix, f"{DATA_FILE}{suffix}.damaged_{stamp}")
        shutil.copy(path, DATA_FILE)
        RECOVERED = path
        log.error("database restored from backup %s (to start empty, delete the backup folders)", path)
        return True
    return False


def load():
    """A damaged database is restored from a backup, never replaced by an empty one."""
    existed = os.path.isfile(DATA_FILE)
    try:
        data = _read_live()
    except sqlite3.OperationalError:
        raise  # locked or unreadable right now, not damaged
    except (sqlite3.DatabaseError, ValueError):
        if not _recover():
            raise
        data = _read_live()
    if data is None and not existed and _recover():
        data = _read_live()
    data = data or {}
    for k, v in _fresh_default().items():
        data.setdefault(k, v)
    return data


_timer = None
_timer_loop = None


def save():
    """Many changes within half a second become one disk write, so the bot stays fast with many users."""
    global _timer, _timer_loop
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        flush()
        return
    if _timer is None or _timer_loop is not loop:
        _timer_loop = loop
        _timer = loop.call_later(0.5, flush)


def flush():
    """Write to disk now (used for payments, backups and shutdown)."""
    global _timer
    if _timer is not None:
        _timer.cancel()
        _timer = None
    with _lock:
        c = _conn()
        try:
            c.execute("PRAGMA synchronous=NORMAL")
            with c:
                c.execute("INSERT OR REPLACE INTO kv(k,v) VALUES('db',?)", (json.dumps(DB, separators=(",", ":")),))
        finally:
            c.close()


def snapshot(dest):
    """Consistent copy, including data still in the WAL file."""
    flush()
    src, dst = _conn(), sqlite3.connect(dest)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    return dest


def rotating_backup():
    try:
        os.makedirs(BACKUPS_DIR, exist_ok=True)
        dest = snapshot(os.path.join(BACKUPS_DIR, time.strftime("targs_code_%Y%m%d_%H%M%S.db")))
        for old in sorted(glob.glob(os.path.join(BACKUPS_DIR, "targs_code_*.db")))[:-BACKUPS_KEEP]:
            os.remove(old)
        try:
            os.makedirs(MIRROR_DIR, mode=0o700, exist_ok=True)
            shutil.copy(dest, MIRROR_DIR)
            for old in sorted(glob.glob(os.path.join(MIRROR_DIR, "targs_code_*.db")))[:-10]:
                os.remove(old)
        except OSError as e:
            log.warning("second backup copy failed: %s", e)
        return dest
    except Exception as e:
        log.error("backup failed: %s", e)
        return None


def _read_backup(path):
    c = sqlite3.connect(path, timeout=10)
    try:
        if c.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise ValueError("integrity check failed")
        row = c.execute("SELECT v FROM kv WHERE k='db'").fetchone()
    finally:
        c.close()
    if not row:
        raise ValueError("backup file has no TARGS CODE data row")
    data = json.loads(row[0])
    if not isinstance(data, dict) or not isinstance(data.get("users"), list):
        raise ValueError("not a TARGS CODE database")
    return data


def validate_backup_file(path):
    try:
        _read_backup(path)
        return True, "ok"
    except Exception as e:
        return False, f"not a valid backup file: {e}"


def atomic_restore(tmp_path):
    try:
        data = _read_backup(tmp_path)
    except Exception as e:
        return False, f"not a valid backup file: {e}"
    rotating_backup()
    for k, v in _fresh_default().items():
        data.setdefault(k, v)
    DB.clear()
    DB.update(data)
    flush()
    return True, "restored"


DB = load()  # after the backup readers above, which recovery needs
if RECOVERED:
    DB["lineage"] = ""  # a repaired copy may be old: the cloud vault is merged back before anything is uploaded


def coins_of(uid):
    return int(DB["coins"].get(str(uid), 0))


def add_coins(uid, amount):
    DB["coins"][str(uid)] = max(0, coins_of(uid) + int(amount))
    save()
    return coins_of(uid)


def admin_log(uid, action):
    DB["logs"] = (DB["logs"] + [{"admin": uid, "action": action, "ts": time.time()}])[-MAX_LOGS_KEPT:]
    save()


def add_ticket(uid, text):
    tid = DB.get("next_ticket_id", 1)
    DB["tickets"].append({"id": tid, "user": uid, "text": text[:2000], "ts": time.time(), "status": "open", "reply": None})
    DB["next_ticket_id"] = tid + 1
    DB["tickets"] = DB["tickets"][-MAX_TICKETS_KEPT:]
    save()
    return tid


def close_ticket(tid, reply=None):
    for t in DB["tickets"]:
        if t.get("id") == tid:
            t["status"] = "answered"
            if reply:
                t["reply"] = reply
            save()
            return True
    return False


def new_file_code():
    while True:
        code = secrets.token_hex(6)
        if code not in DB["files"]:
            return code


def is_vip(uid):
    return DB["vip"].get(str(uid), 0) > time.time()


def vip_expiry(uid):
    return DB["vip"].get(str(uid))


def grant_vip(uid, days):
    DB["vip"][str(uid)] = max(DB["vip"].get(str(uid), 0), time.time()) + days * 86400
    save()
    return DB["vip"][str(uid)]


def rating_of(code):
    r = DB["ratings"].get(code) or {}
    return r.get("up", 0), r.get("down", 0)


def rate_file(code, uid, up):
    r = DB["ratings"].setdefault(code, {"up": 0, "down": 0, "voters": {}})
    prev = r["voters"].get(str(uid))
    if prev:
        r[prev] = max(0, r[prev] - 1)
    r["voters"][str(uid)] = "up" if up else "down"
    r["up" if up else "down"] += 1
    save()
    return r


def hosting_seconds_of(uid):
    return int(DB["hosting_seconds"].get(str(uid), 0))


def add_hosting_seconds(uid, seconds):
    DB["hosting_seconds"][str(uid)] = max(0, hosting_seconds_of(uid) + int(seconds))
    save()
    return hosting_seconds_of(uid)


def new_bot_id():
    bid = DB.get("next_bot_id", 1)
    DB["next_bot_id"] = bid + 1
    save()
    return bid


def had_trial(uid):
    return uid in DB["trial_used"]


def mark_trial_used(uid):
    if uid not in DB["trial_used"]:
        DB["trial_used"].append(uid)
        save()


def touch_user(u):
    """Writes only when something changed, or every 5 minutes, so messages stay fast."""
    key, now = str(u.id), time.time()
    old = DB["profiles"].get(key)
    data = {"id": u.id, "first_name": u.first_name or "", "last_name": u.last_name or "", "username": u.username or "",
            "lang": getattr(u, "language_code", None) or ""}
    if old and all(old.get(k) == v for k, v in data.items()) and now - old.get("last_seen", 0) < 300:
        return
    rec = DB["profiles"].setdefault(key, {"first_seen": now})
    rec.update(data, last_seen=now)
    save()


def find_by_username(username):
    username = username.lstrip("@").lower()
    for p in DB["profiles"].values():
        if p.get("username", "").lower() == username:
            return p.get("id")
    return None


def log_star_payment(uid, kind, label, stars, payload, charge_id=None):
    DB["star_payments"] = (DB["star_payments"] + [{"user": uid, "kind": kind, "label": label, "stars": stars,
                           "payload": payload, "charge_id": charge_id, "ts": time.time()}])[-2000:]
    flush()


def user_bots(uid):
    return [b for b in DB["hosted_bots"].values() if b["owner"] == uid]


def active_slot_count(uid):
    return len(user_bots(uid))


def save_bot(rec):
    DB["hosted_bots"][str(rec["id"])] = rec
    save()


def get_bot(bot_id):
    return DB["hosted_bots"].get(str(bot_id))


def delete_bot_record(bot_id):
    DB["hosted_bots"].pop(str(bot_id), None)
    save()
