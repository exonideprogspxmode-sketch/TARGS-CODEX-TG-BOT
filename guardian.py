"""TARGS CODE - keeps the bot alive: one copy only, freeze watchdog, daily backup to the admin,
error notes (file and line) and the Doctor report."""
import os, sys, glob, time, html, shutil, asyncio, logging, platform, threading, traceback, collections
from telegram.error import TelegramError
import core
from core import DB, save
from ui import pe, ff, push

log = logging.getLogger("targs_code_bot")

ERRORS = collections.deque(maxlen=15)   # (time, "file:line", text)
_told = {}
_beat = time.monotonic()
_lock_file = None


# ------------------------------ only one copy ------------------------------
def single_instance():
    """Two copies with one token fight over updates and corrupt each other's work."""
    global _lock_file
    try:
        import fcntl
    except ImportError:
        return
    path = os.path.join(core.DATA_DIR, "bot.lock")
    _lock_file = open(path, "a")
    try:
        fcntl.flock(_lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print(f"{core.BRAND}: this bot is already running (lock: {path}). Stop the other copy first.")
        sys.exit(0)
    except OSError:
        pass  # file system without locks


# ------------------------------ freeze watchdog ------------------------------
async def heartbeat():
    global _beat
    while True:
        _beat = time.monotonic()
        await asyncio.sleep(10)


def frozen(limit, now=None):
    return (now or time.monotonic()) - _beat > limit


def start_watchdog(cleanup, limit=None):
    """A bot that is alive but stuck gets restarted. Runs in its own tiny thread."""
    limit = limit or core._int("WATCHDOG_SECONDS", 300)
    if limit <= 0:
        return

    def watch():
        while True:
            time.sleep(30)
            if frozen(limit):
                log.critical("bot did not respond for %d s, restarting", limit)
                for step in (cleanup, core.flush):
                    try:
                        step()
                    except Exception:
                        log.exception("watchdog cleanup")
                os.execv(sys.executable, [sys.executable, *sys.argv])

    threading.Thread(target=watch, name="watchdog", daemon=True).start()


# ------------------------------ backup away from this device ------------------------------
async def send_daily_backup(bot, now=None):
    """Telegram keeps a copy, so a lost or broken phone does not lose users, coins and files."""
    now = now or time.time()
    state = DB.setdefault("guard", {})
    if not core._flag("AUTO_BACKUP") or now - state.get("sent_backup", 0) < 86400:
        return False
    path = os.path.join(core.DATA_DIR, "daily_backup.db")
    sent = False
    try:
        core.snapshot(path)
        for admin in core.ADMIN_IDS:
            try:
                with open(path, "rb") as fh:
                    await bot.send_document(admin, document=fh, filename=time.strftime("targs_backup_%Y%m%d.db"),
                                            caption="💾 Daily backup. Keep it private: it holds hosted bot tokens. "
                                                    "To use it: Settings > Restore Database.",
                                            disable_notification=True)
                sent = True
            except TelegramError as e:
                log.warning("backup to admin failed: %s", e)
    finally:
        if os.path.exists(path):
            os.remove(path)
    if sent:
        state["sent_backup"] = now
        save()
    return sent


async def backup_job(context):
    await send_daily_backup(context.bot)


# ------------------------------ errors with file and line ------------------------------
def note_error(error):
    """Remember where in this project an error happened. Returns "file:line"."""
    frames = traceback.extract_tb(error.__traceback__) if error.__traceback__ else []
    ours = [f for f in frames if f.filename.startswith(core.BASE_DIR)]
    frame = (ours or frames or [None])[-1]
    where = f"{os.path.basename(frame.filename)}:{frame.lineno}" if frame else "unknown"
    ERRORS.append((time.time(), where, f"{type(error).__name__}: {error}"[:200]))
    return where


async def report_error(bot, error):
    """Tell the admin once an hour per place."""
    where = note_error(error)
    if time.time() - _told.get(where, 0) < 3600:
        return
    _told[where] = time.time()
    text = str(error)[:200]
    for secret in (core.BOT_TOKEN,):
        text = text.replace(secret, "***") if secret else text
    for admin in core.ADMIN_IDS:
        await push(bot, admin, f"{pe('🩺')} <b>Error in {html.escape(where)}</b>\n└── {html.escape(type(error).__name__)}: "
                   f"{html.escape(text)}\nSend /doctor for the full check.")


# ------------------------------ doctor ------------------------------
def memory_mb():
    try:
        with open("/proc/self/status") as fh:
            return next(int(line.split()[1]) / 1024 for line in fh if line.startswith("VmRSS"))
    except (OSError, StopIteration, ValueError):
        return 0.0


def doctor(job_queue=True):
    import web, premium, assistant
    mark = lambda ok: "✅" if ok else "⚠️"
    backups = sorted(glob.glob(os.path.join(core.BACKUPS_DIR, "targs_code_*.db")))
    age = f"{(time.time() - os.path.getmtime(backups[-1])) / 3600:.1f} h ago" if backups else "none yet"
    free = shutil.disk_usage(core.DATA_DIR).free // 1048576
    hosted = list(DB["hosted_bots"].values())
    programs = list(premium.store()["bots"].values())
    tools = {"Node.js": "node", "npm": "npm", "PHP": "php", "Go": "go", "Java": "java", "C/C++": "cc", "Ruby": "ruby",
             "cloudflared (links)": "cloudflared", "ssh (backup links)": "ssh"}
    missing = [name for name, exe in tools.items() if not shutil.which(exe)]
    connected = [c for c in assistant.store()["connections"].values() if c["reply"]]
    lines = [
        f"├── Python {platform.python_version()}, bot memory {memory_mb():.0f} MB",
        f"├── {mark(job_queue)} Timers (JobQueue)" + ("" if job_queue else ': pip install "python-telegram-bot[job-queue]"'),
        f"├── {mark(free > 300)} Free disk {free} MB",
        f"├── {mark(bool(backups))} Local backup: {age}, {len(backups)} kept",
        f"├── {mark(not missing)} Missing tools: {', '.join(missing) or 'none'}",
        f"├── {mark(premium.SANDBOX != 'none')} Sandbox: {premium.SANDBOX}"
        + ("" if premium.SANDBOX != "none" else " (approve only code you have read)"),
        f"├── Hosted bots: {sum(b['status'] == 'running' for b in hosted)} running, "
        f"{sum(b['status'] == 'crashed' for b in hosted)} crashed",
        f"├── Premium: {sum(b['status'] == 'running' for b in programs)} running, "
        f"{sum(b['status'] == 'crashed' for b in programs)} crashed",
        f"├── Web: {web.status()}",
        f"└── {mark(bool(connected))} Auto reply: {'connected' if connected else 'not connected'}",
    ]
    text = f"{pe('🩺')} <b>{ff('DOCTOR')}</b>\n" + "\n".join(lines[:-1] + [lines[-1]])
    if ERRORS:
        text += "\n\n<b>Recent errors (file:line)</b>\n" + "\n".join(
            f"• {time.strftime('%d %b %H:%M', time.localtime(t))} <code>{html.escape(w)}</code> {html.escape(m[:120])}"
            for t, w, m in list(ERRORS)[-8:])
    else:
        text += "\n\nNo errors since the bot started."
    return text
