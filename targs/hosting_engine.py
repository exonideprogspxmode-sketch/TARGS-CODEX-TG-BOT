"""Hosting Server and Premium Hosting: run, watch, bill and publish user programs."""
import os
import re
import ast
import ssl
import sys
import gzip
import hmac
import json
import html
import time
import shutil
import signal
import socket
import asyncio
import logging
import secrets
import zipfile
import mimetypes
import ipaddress
import subprocess
import urllib.error
import urllib.parse
import urllib.request
import io
import tempfile
from email.utils import formatdate
from urllib.parse import unquote, urlsplit
from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import TelegramError
from telegram.constants import ParseMode
from targs import database
from targs import interface
from targs import link_gateway
from targs.database import DB, save
from targs.interface import pe, ff, btn, reply_bq, push



# ============================== HOSTING SERVER ==============================
log = logging.getLogger("targs_code_bot")

MAIN_FILE_PRIORITY = ["bot.py", "main.py", "app.py", "run.py", "start.py", "index.py", "__main__.py"]
ENTRY_RE = re.compile(r"run_polling\(|start_polling\(|infinity_polling\(|\.polling\(|Application\.builder\(|"
                      r"Updater\(|client\.run\(|app\.run\(|run_until_disconnected\(|__name__\s*==")
SKIP_DIRS = {"venv", ".venv", ".targs_venv", "__pycache__", "__MACOSX", "site-packages", "node_modules", ".git"}
IMPORT_TO_PKG = {
    "telegram": "python-telegram-bot", "telebot": "pytelegrambotapi", "aiogram": "aiogram", "pyrogram": "pyrogram",
    "telethon": "telethon", "requests": "requests", "httpx": "httpx", "aiohttp": "aiohttp", "dotenv": "python-dotenv",
    "pytz": "pytz", "bs4": "beautifulsoup4", "PIL": "pillow", "numpy": "numpy", "pandas": "pandas",
    "sqlalchemy": "sqlalchemy", "motor": "motor", "pymongo": "pymongo", "redis": "redis", "apscheduler": "apscheduler",
    "aiofiles": "aiofiles", "aiosqlite": "aiosqlite", "yaml": "pyyaml", "qrcode": "qrcode", "dateutil": "python-dateutil",
    "psutil": "psutil", "flask": "flask", "fastapi": "fastapi", "pyzipper": "pyzipper", "yt_dlp": "yt-dlp",
    "gtts": "gtts", "Crypto": "pycryptodome", "cryptography": "cryptography", "openai": "openai", "rich": "rich",
    "Cryptodome": "pycryptodomex", "cv2": "opencv-python-headless", "sklearn": "scikit-learn", "discord": "discord.py",
    "dns": "dnspython", "bson": "pymongo", "jwt": "pyjwt", "docx": "python-docx", "fitz": "pymupdf",
    # removed from Python 3.12 / 3.13, still imported by many older projects and libraries
    "imghdr": "standard-imghdr", "cgi": "legacy-cgi", "cgitb": "legacy-cgi", "audioop": "audioop-lts",
    "distutils": "setuptools", "pkg_resources": "setuptools<81", "sndhdr": "standard-sndhdr",
    "telnetlib": "standard-telnetlib", "pipes": "standard-pipes", "asyncore": "pyasyncore", "asynchat": "pyasynchat",
    "serial": "pyserial", "OpenSSL": "pyopenssl", "socks": "pysocks", "nacl": "pynacl", "git": "gitpython",
    "slugify": "python-slugify", "psycopg2": "psycopg2-binary", "magic": "python-magic", "attr": "attrs",
    "jose": "python-jose", "multipart": "python-multipart", "rest_framework": "djangorestframework",
    "corsheaders": "django-cors-headers", "decouple": "python-decouple", "barcode": "python-barcode",
    "fake_useragent": "fake-useragent", "django": "django", "streamlit": "streamlit", "gradio": "gradio",
    "speech_recognition": "speechrecognition", "googletrans": "googletrans", "pydantic": "pydantic", "uvicorn": "uvicorn",
    "flask_cors": "flask-cors", "github": "pygithub", "paramiko": "paramiko", "matplotlib": "matplotlib",
}
REQ_RE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)\s*(\[[A-Za-z0-9,._ -]+\])?\s*"
                    r"((?:[<>=!~]=?\s*[A-Za-z0-9.*+!_-]+\s*,?\s*)*)(;[^#]*)?$")
TOKEN_RE = re.compile(r"^\d{6,}:[A-Za-z0-9_-]{30,}$")
ENV_KEY_RE = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")
ENV_BLOCKED = {"PATH", "HOME", "PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP", "LD_PRELOAD", "LD_LIBRARY_PATH"}

PROCS = {}   # bot_id -> Popen
_LOCKS = {}  # bot_id -> asyncio.Lock


class HostingError(Exception):
    pass


def _lock(bot_id):
    return _LOCKS.setdefault(int(bot_id), asyncio.Lock())


def bot_dir(bot_id):
    return os.path.join(database.HOSTING_ROOT, str(bot_id))


def log_file(bot_id):
    return os.path.join(bot_dir(bot_id), "run.log")


# ------------------------------ upload inspection ------------------------------
def safe_extract(zip_path, dest):
    os.makedirs(dest, exist_ok=True)
    base = os.path.realpath(dest) + os.sep
    with zipfile.ZipFile(zip_path) as z:
        infos = [i for i in z.infolist() if not SKIP_DIRS & set(i.filename.split("/")[:-1])]
        if len(infos) > 3000:
            raise HostingError("too many files in the zip (remove venv / node_modules)")
        if sum(i.file_size for i in infos) > database.MAX_UPLOAD_MB * 6 * 1024 * 1024:
            raise HostingError("archive too large when uncompressed")
        for i in infos:
            if i.filename.startswith(("/", "\\")) or not os.path.realpath(os.path.join(dest, i.filename)).startswith(base):
                raise HostingError(f"unsafe path in zip: {i.filename}")
        z.extractall(dest, members=infos)


def _py_files(root):
    for dirpath, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for name in sorted(files):
            if name.endswith(".py"):
                yield os.path.join(dirpath, name)


def _read(path):
    """Also reads UTF-16, which "pip freeze > requirements.txt" writes on Windows."""
    with open(path, "rb") as fh:
        data = fh.read()
    encoding = "utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig"
    return data.decode(encoding, errors="ignore").replace("\r\n", "\n")


HINTS = (  # (what the log says, what to do)
    (r"InvalidToken|Unauthorized|token is invalid|KeyError: '(BOT_)?TOKEN'|TELEGRAM_BOT_TOKEN|You must pass the token",
     "বট টোকেন নেই বা ভুল। ⚙ Variables-এ BOT_TOKEN=আপনার_টোকেন দিন।"),
    (r"Conflict: terminated by other getUpdates", "এই টোকেন দিয়ে আরেক জায়গায় বট চলছে। সেটা বন্ধ করুন।"),
    (r"cannot import name '(Filters|Updater)'|'Updater' object has no attribute 'dispatcher'",
     "কোডটি পুরনো python-telegram-bot 13 এর। requirements.txt-এ python-telegram-bot==13.15 লিখুন বা কোড নতুন করুন।"),
    (r"Address already in use|EADDRINUSE", "পোর্ট ব্যস্ত। কোডে নির্দিষ্ট পোর্ট না দিয়ে env PORT ব্যবহার করুন।"),
    (r"SyntaxError|IndentationError", "কোডে লেখার ভুল আছে। নিচের ফাইল ও লাইন দেখুন।"),
    (r"FileNotFoundError|ENOENT", "একটা ফাইল পাওয়া যাচ্ছে না। ফাইলটি zip-এ আছে কিনা আর বড়/ছোট হাতের অক্ষর মিলছে কিনা দেখুন।"),
    (r"MemoryError|JavaScript heap out of memory", "RAM সীমা শেষ। বড় প্ল্যান নিন বা কোড হালকা করুন।"),
    (r"No module named|Cannot find (module|package)", "একটা লাইব্রেরি নেই। requirements.txt বা package.json-এ যোগ করুন।"),
    (r"Failed building wheel|metadata-generation-failed|clang|gcc: ", "লাইব্রেরিটি compile করতে হয়। সার্ভারে: pkg install clang python-numpy python-pillow"),
    (r"Could not resolve host|Temporary failure in name resolution|NetworkError", "ইন্টারনেট সংযোগে সমস্যা। একটু পরে আবার চালান।"),
)
PLACE_RE = (re.compile(r'File "([^"]+)", line (\d+)'), re.compile(r"\(?(/[^\s():]+\.(?:js|mjs|cjs|ts|go|rs|java|c|cpp|php|rb)):(\d+)"))


def diagnose(log_text, root=""):
    """Where the problem is (file and line inside the project) and what to do about it."""
    text = log_text[-6000:]
    lines = []
    places = [m for rx in PLACE_RE for m in rx.findall(text)]
    mine = [(p, n) for p, n in places if root and os.path.realpath(p).startswith(os.path.realpath(root) + os.sep)]
    if mine:
        path, number = mine[-1]
        lines.append(f"📍 সমস্যা: {os.path.relpath(os.path.realpath(path), os.path.realpath(root))} লাইন {number}")
    for pattern, advice in HINTS:
        if re.search(pattern, text):
            lines.append("💡 " + advice)
            break
    return "\n".join(lines)


def detect_main_file(root):
    for name in MAIN_FILE_PRIORITY:
        if os.path.isfile(os.path.join(root, name)):
            return name
    files = sorted(_py_files(root), key=lambda p: (p.count(os.sep), p))
    for path in files:
        if ENTRY_RE.search(_read(path)):
            return os.path.relpath(path, root)
    return os.path.relpath(files[0], root) if len(files) == 1 else None


def parse_requirements(root):
    """Version pins and extras are kept. pip options and URLs are never allowed."""
    path = os.path.join(root, "requirements.txt")
    allowed, rejected = [], []
    if os.path.isfile(path):
        for raw in _read(path).splitlines():
            line = raw.split(" #")[0].strip()
            if not line or line.startswith("#"):
                continue
            m = REQ_RE.match(line)
            name = m.group(1).lower().replace("_", "-") if m else None
            if name and (database.HOST_ALLOW_ANY_PKG or name in database.HOST_PIP_ALLOWLIST):
                allowed.append(line)
            else:
                rejected.append(line[:60])
        return allowed, rejected
    local = {os.path.splitext(os.path.basename(p))[0] for p in _py_files(root)} | set(os.listdir(root))
    found = set()
    for p in _py_files(root):
        try:
            tree = ast.parse(_read(p))
        except (SyntaxError, ValueError):
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                found.update(a.name.split(".")[0] for a in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                found.add(node.module.split(".")[0])
    return sorted(IMPORT_TO_PKG[m] for m in found - local if m in IMPORT_TO_PKG), rejected


def syntax_errors(root):
    errors = []
    for p in _py_files(root):
        try:
            compile(_read(p), p, "exec")
        except (SyntaxError, ValueError) as e:
            errors.append(f"{os.path.relpath(p, root)} line {getattr(e, 'lineno', '?')}: {getattr(e, 'msg', e)}")
    return errors


def inspect_upload(upload_path, filename, dest):
    """Extract into dest/src and report what was found. Runs in a worker thread."""
    src = os.path.join(dest, "src")
    shutil.rmtree(src, ignore_errors=True)
    os.makedirs(src, exist_ok=True)
    if filename.lower().endswith(".py"):
        shutil.copy(upload_path, os.path.join(src, "bot.py"))
    else:
        try:
            safe_extract(upload_path, src)
        except zipfile.BadZipFile:
            raise HostingError("this is not a valid zip file")
    entries = [e for e in os.listdir(src) if e != "__MACOSX"]
    root = src
    if len(entries) == 1 and os.path.isdir(os.path.join(src, entries[0])):
        root = os.path.join(src, entries[0])
    main_file = detect_main_file(root)
    if not main_file:
        raise HostingError("main file not found (name it bot.py, main.py, app.py or run.py)")
    errors = [e for e in syntax_errors(root) if e.startswith(main_file + " line ")]
    if errors:
        raise HostingError("your code has syntax errors:\n" + "\n".join(errors[:5]))
    allowed, rejected = parse_requirements(root)
    return {"root": root, "main_file": main_file, "allowed_pkgs": allowed, "rejected_pkgs": rejected}


# ------------------------------ process control ------------------------------
SYSTEM_ENV = {"PATH", "LANG", "LC_ALL", "LC_CTYPE", "TZ", "TERM", "SHELL", "USER", "LOGNAME", "PREFIX", "TMPDIR",
              "LD_LIBRARY_PATH", "LD_PRELOAD", "EXTERNAL_STORAGE", "SYSTEMROOT", "SSL_CERT_FILE", "SSL_CERT_DIR",
              "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "CC", "CXX", "CFLAGS", "LDFLAGS"}
SYSTEM_PREFIXES = ("ANDROID_", "TERMUX_", "PIP_")


def child_env(rec, home):
    """System variables only: hosted code never receives the master token or this bot's settings."""
    env = {k: v for k, v in os.environ.items() if k in SYSTEM_ENV or k.startswith(SYSTEM_PREFIXES)}
    env.setdefault("PIP_CACHE_DIR", os.path.join(database.HOST_ENV_ROOT, "pip_cache"))
    env.update(HOME=home, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
    token = rec.get("bot_token") or ""
    env.update(BOT_TOKEN=token, TOKEN=token, TELEGRAM_BOT_TOKEN=token)
    admin = str(rec.get("bot_admin_id") or "")
    env.update(ADMIN_ID=admin, ADMIN_IDS=admin, OWNER_ID=admin)
    env.update(rec.get("env") or {})
    return env


def _run(cmd, logf, env, timeout):
    logf.write("$ " + " ".join(cmd) + "\n")
    logf.flush()
    try:
        return subprocess.run(cmd, stdout=logf, stderr=logf, env=env, timeout=timeout,
                              stdin=subprocess.DEVNULL).returncode == 0
    except (subprocess.TimeoutExpired, OSError) as e:
        logf.write(f"{e}\n")
        return False


def env_dir(bot_id):
    return os.path.join(database.HOST_ENV_ROOT, str(bot_id))


def _error_summary(bot_id):
    lines = [x.strip() for x in tail_log(bot_id, 4000).splitlines() if x.strip() and not x.startswith("$ ")]
    errors = [x for x in lines if "error" in x.lower()]
    text = "\n".join((errors or lines)[-4:])[-600:]
    low = tail_log(bot_id, 4000).lower()
    if "failed building wheel" in low or "clang" in low or "gcc" in low:
        text += ("\nHint: a package needs compiling. Termux: pkg install clang python "
                 "(numpy, pillow, psutil, pycryptodomex: pkg install python-NAME)")
    return text


def install_each(command_head, pkgs, run):
    """Install one by one after a combined install failed. A pinned version that cannot be built is
    retried without the pin. Returns what still could not be installed."""
    failed = []
    for pkg in pkgs:
        if run(command_head + [pkg]):
            continue
        loose = re.split(r"[<>=!~; ]", pkg)[0]
        if loose != pkg and run(command_head + [loose]):
            continue
        failed.append(pkg)
    return failed


def _prepare_env(bot_id, pkgs, env):
    """Returns (python, extra_env). Uses a venv, or a private package folder when venv does not work."""
    folder = env_dir(bot_id)
    stamp = os.path.join(folder, ".installed")
    venv, libs = os.path.join(folder, "venv"), os.path.join(folder, "libs")
    venv_py = os.path.join(venv, "Scripts", "python.exe") if os.name == "nt" else os.path.join(venv, "bin", "python")
    wanted = "\n".join(pkgs)
    try:
        saved = json.loads(_read(stamp))
        if saved["wanted"] == wanted:
            if saved["mode"] == "venv" and os.path.isfile(venv_py):
                return venv_py, {}
            if saved["mode"] == "libs" and os.path.isdir(libs):
                return sys.executable, {"PYTHONPATH": libs}
    except (OSError, ValueError, KeyError):
        pass
    shutil.rmtree(folder, ignore_errors=True)  # never reuse a half-built environment
    os.makedirs(folder, exist_ok=True)
    install = ["-m", "pip", "install", "--no-input", "--disable-pip-version-check", "--prefer-binary"]
    with open(log_file(bot_id), "a", encoding="utf-8") as logf:
        create = [sys.executable, "-m", "venv"] + (["--system-site-packages"] if database.IS_TERMUX else []) + [venv]
        if _run(create, logf, env, 300) and _run([venv_py, "-m", "pip", "--version"], logf, env, 60):
            python, extra, mode = venv_py, {}, "venv"
            command = [venv_py, *install, *pkgs]
        else:
            logf.write("venv does not work here, installing into a private folder instead\n")
            shutil.rmtree(venv, ignore_errors=True)
            os.makedirs(libs, exist_ok=True)
            python, extra, mode = sys.executable, {"PYTHONPATH": libs}, "libs"
            command = [sys.executable, *install, "--upgrade", "--target", libs, *pkgs]
        pip_env = dict(env, PIP_BREAK_SYSTEM_PACKAGES="1")
        if pkgs and not _run(command, logf, pip_env, 900):
            failed = pkgs
            if len(pkgs) > 1:
                failed = install_each(command[:-len(pkgs)], pkgs, lambda cmd: _run(cmd, logf, pip_env, 600))
            if len(failed) == len(pkgs):
                logf.flush()
                raise HostingError("package install failed:\n" + _error_summary(bot_id))
            logf.write("[hosting] skipped (could not install): " + ", ".join(failed) + "\n")
            wanted += "\n# incomplete"  # try again at the next start
    with open(stamp, "w", encoding="utf-8") as fh:
        json.dump({"wanted": wanted, "mode": mode}, fh)
    return python, extra


def _missing_package(bot_id, offset, installed):
    """Name of a known package the bot failed to import during this start, if any."""
    with open(log_file(bot_id), "rb") as fh:
        fh.seek(offset)
        text = fh.read().decode("utf-8", errors="ignore")
    have = {re.split(r"[\[<>=!~; ]", x)[0].lower() for x in installed}
    for module in re.findall(r"No module named '([A-Za-z0-9_]+)", text):
        pkg = IMPORT_TO_PKG.get(module)
        if pkg and pkg not in have:
            return pkg
    return None


def _launch_docker(rec, env):
    bot_id, name = rec["id"], f"targs_host_{rec['id']}"
    folder = bot_dir(bot_id)
    for planted in ("allowed.txt", "run.log"):
        if os.path.islink(os.path.join(folder, planted)):
            os.remove(os.path.join(folder, planted))
    with open(os.path.join(folder, "allowed.txt"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(rec.get("allowed_pkgs", [])) + "\n")
    subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=30)
    script = 'pip install -q -r /meta/allowed.txt >>/meta/run.log 2>&1 && exec python "$0" >>/meta/run.log 2>&1'
    cmd = ["docker", "run", "-d", "--name", name, f"--memory={database.HOST_MEMORY_MB}m",
           f"--pids-limit={database.HOST_MAX_PROCESSES}", "--cpus=1", "--cap-drop=ALL",
           "--security-opt=no-new-privileges", "-v", f"{rec['root']}:/app", "-v", f"{folder}:/meta", "-w", "/app"]
    for key in env:
        if key not in ("PATH", "HOME", "SYSTEMROOT", "SSL_CERT_FILE"):
            cmd += ["-e", key]  # value is read from env, so it does not show in the process list
    cmd += ["python:3.12-slim", "sh", "-c", script, rec["main_file"]]
    full = dict(env, PATH=os.environ.get("PATH", ""))
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=300, env=full)
    if p.returncode != 0:
        raise HostingError(f"docker run failed: {p.stderr[:200]}")
    return name


def _spawn(rec, python, env):
    with open(log_file(rec["id"]), "a", encoding="utf-8") as logf:
        return subprocess.Popen([python, rec["main_file"]], cwd=rec["root"], env=env, stdin=subprocess.DEVNULL,
                                stdout=logf, stderr=logf, start_new_session=True, close_fds=True)


def is_alive(rec):
    if rec.get("container"):
        try:
            p = subprocess.run(["docker", "inspect", "-f", "{{.State.Running}}", rec["container"]],
                               capture_output=True, text=True, timeout=10)
            return p.stdout.strip() == "true"
        except Exception:
            return False
    proc = PROCS.get(rec["id"])
    return bool(proc and proc.poll() is None)  # poll() also reaps zombies


def _kill(rec):
    if rec.get("container"):
        subprocess.run(["docker", "rm", "-f", rec["container"]], capture_output=True, timeout=30)
        return
    proc = PROCS.pop(rec["id"], None)
    pid = proc.pid if proc else rec.get("pid")
    if not pid:
        return
    if not proc:  # leftover from a previous run: check it is really this bot before killing
        try:
            if os.path.realpath(f"/proc/{pid}/cwd") != os.path.realpath(rec.get("root", "")):
                return
        except OSError:
            return
    for sig in (signal.SIGTERM, getattr(signal, "SIGKILL", signal.SIGTERM)):
        try:
            os.killpg(pid, sig) if hasattr(os, "killpg") else os.kill(pid, sig)
        except OSError:
            break
        if proc:
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                continue
        else:
            time.sleep(1)


def running_count():
    return sum(b.get("status") in ("running", "starting") for b in DB["hosted_bots"].values())


async def start_bot(bot_id):
    async with _lock(bot_id):
        rec = database.get_bot(bot_id)
        if not rec:
            raise HostingError("bot not found")
        if rec["status"] == "pending_review":
            raise HostingError("still waiting for admin approval")
        if rec["status"] == "running" and await asyncio.to_thread(is_alive, rec):
            return rec
        if running_count() >= database.HOST_MAX_CONCURRENT_BOTS:
            raise HostingError("hosting is at full capacity, try again later")
        if not os.path.isfile(os.path.join(rec.get("root", ""), rec.get("main_file", ""))):
            raise HostingError("source files are missing, use Update Code to upload again")
        await asyncio.to_thread(_kill, rec)
        rec.update(status="starting", pid=None, container=None, log_path=log_file(bot_id))
        database.save_bot(rec)
        os.makedirs(bot_dir(bot_id), exist_ok=True)
        env = child_env(rec, rec["root"])
        inside_root = os.pathsep.join(dict.fromkeys([rec["root"], os.path.dirname(os.path.join(rec["root"], rec["main_file"]))]))
        try:
            for _ in range(6):
                offset = os.path.getsize(log_file(bot_id)) if os.path.isfile(log_file(bot_id)) else 0
                if database.DOCKER_AVAILABLE:
                    rec["container"] = await asyncio.to_thread(_launch_docker, rec, env)
                else:
                    python, extra = await asyncio.to_thread(_prepare_env, rec["id"], rec.get("allowed_pkgs", []), env)
                    paths = os.pathsep.join(x for x in (extra.get("PYTHONPATH"), inside_root) if x)
                    proc = _spawn(rec, python, {**env, **extra, "PYTHONPATH": paths})
                    PROCS[rec["id"]] = proc
                    rec["pid"] = proc.pid
                await asyncio.sleep(4)
                if await asyncio.to_thread(is_alive, rec):
                    break
                missing = _missing_package(bot_id, offset, rec.get("allowed_pkgs", []))
                await asyncio.to_thread(_kill, rec)
                if not missing:
                    advice = diagnose(tail_log(bot_id, 6000), rec["root"])
                    raise HostingError("the bot stopped right after starting:\n" + _error_summary(bot_id)
                                       + ("\n" + advice if advice else ""))
                rec["allowed_pkgs"] = rec.get("allowed_pkgs", []) + [missing]
            else:
                raise HostingError("too many missing packages, add them to requirements.txt")
        except Exception as e:
            await asyncio.to_thread(_kill, rec)
            rec.update(status="crashed", pid=None, container=None)
            database.save_bot(rec)
            with open(log_file(bot_id), "a", encoding="utf-8") as fh:
                fh.write(f"[hosting] start failed: {e}\n")
            raise e if isinstance(e, HostingError) else HostingError(str(e)[:400])
        rec.update(status="running", started_at=time.time())
        database.save_bot(rec)
        return rec


async def stop_bot(bot_id, status="stopped"):
    async with _lock(bot_id):
        rec = database.get_bot(bot_id)
        if not rec:
            return None
        await asyncio.to_thread(_kill, rec)
        if rec.get("status") == "pending_review":
            status = "pending_review"  # stopping must never skip the admin review of new code
        rec.update(status=status, pid=None, container=None)
        database.save_bot(rec)
        return rec


async def delete_bot(bot_id):
    await stop_bot(bot_id)
    database.delete_bot_record(bot_id)
    await asyncio.to_thread(shutil.rmtree, bot_dir(bot_id), True)
    await asyncio.to_thread(shutil.rmtree, env_dir(bot_id), True)


def shutdown_all():
    """Stop child processes on exit. Status stays 'running' so they relaunch on next start."""
    for bot_id in list(PROCS):
        rec = database.get_bot(bot_id)
        if rec:
            _kill(rec)


def tail_log(bot_id, chars=3000):
    path = log_file(bot_id)
    if os.path.islink(path) or not os.path.isfile(path):
        return "(no log yet)"
    with open(path, "rb") as fh:
        fh.seek(max(0, os.path.getsize(path) - chars * 2))
        text = fh.read().decode("utf-8", errors="ignore")
    rec = database.get_bot(bot_id) or {}
    for secret in (rec.get("bot_token"), database.BOT_TOKEN):
        if secret:
            text = text.replace(secret, "***TOKEN***")
    return text[-chars:] or "(empty)"


def _trim_log(bot_id):
    path = log_file(bot_id)
    if not os.path.islink(path) and os.path.isfile(path) and os.path.getsize(path) > database.HOST_LOG_MAX_MB * 1024 * 1024:
        with open(path, "rb+") as fh:
            fh.seek(-512 * 1024, os.SEEK_END)
            keep = fh.read()
            fh.seek(0)
            fh.write(keep)
            fh.truncate()


def proc_table(groups):
    """{process group: [processes, resident MB]} for the wanted groups, in one pass over /proc."""
    table = {g: [0, 0.0] for g in groups}
    if not table or not os.path.isdir("/proc"):
        return table
    page = os.sysconf("SC_PAGE_SIZE") / 1048576
    for entry in os.listdir("/proc"):
        if entry.isdigit():
            try:
                row = table.get(os.getpgid(int(entry)))
                if row is not None:
                    with open(f"/proc/{entry}/statm") as fh:
                        row[1] += int(fh.read().split()[1]) * page
                    row[0] += 1
            except (OSError, ValueError):
                pass
    return table


def _memory_mb(pid):
    """Resident memory of the bot's whole process group (Linux)."""
    total = 0
    for entry in os.listdir("/proc") if os.path.isdir("/proc") else []:
        if entry.isdigit():
            try:
                if os.getpgid(int(entry)) == pid:
                    with open(f"/proc/{entry}/statm") as fh:
                        total += int(fh.read().split()[1]) * os.sysconf("SC_PAGE_SIZE")
            except (OSError, ValueError):
                pass
    return total / 1048576


# ------------------------------ background jobs ------------------------------
async def billing_job(context):
    for rec in list(DB["hosted_bots"].values()):
        if rec.get("status") != "running" or rec["owner"] in database.ADMIN_IDS:
            continue
        before = database.hosting_seconds_of(rec["owner"])
        left = database.add_hosting_seconds(rec["owner"], -database.BILLING_TICK_SECONDS)
        if left <= 0:
            await stop_bot(rec["id"])
            await push(context.bot, rec["owner"], f"{pe('⏰')} Bot #{rec['id']} stopped: hosting time is over. Buy a plan to continue.")
        elif before > 3600 >= left:
            await push(context.bot, rec["owner"], f"{pe('⚠️')} Less than 1 hour of hosting time is left.")


async def health_job(context):
    usage = proc_table({r["pid"] for r in DB["hosted_bots"].values() if r.get("status") == "running" and r.get("pid")})
    for rec in list(DB["hosted_bots"].values()):
        if rec.get("status") != "running" or _lock(rec["id"]).locked():
            continue
        _trim_log(rec["id"])
        if rec.get("pid") and not rec.get("container") and usage.get(rec["pid"], [0, 0])[1] > database.HOST_MEMORY_MB:
            await stop_bot(rec["id"], "crashed")
            await push(context.bot, rec["owner"], f"{pe('⚠️')} Bot #{rec['id']} used more than {database.HOST_MEMORY_MB} MB and was stopped.")
            continue
        if await asyncio.to_thread(is_alive, rec):
            continue
        now = time.time()
        recent = [t for t in rec.get("restarts", []) if now - t < 3600]
        rec["restarts"] = recent + [now]
        rec["status"] = "crashed"
        database.save_bot(rec)
        if len(recent) < database.HOST_AUTO_RESTARTS:
            try:
                await start_bot(rec["id"])
                await push(context.bot, rec["owner"], f"{pe('♻️')} Bot #{rec['id']} crashed and was restarted automatically.")
                continue
            except HostingError as e:
                log.warning("auto restart #%s: %s", rec["id"], e)
        await push(context.bot, rec["owner"], f"{pe('⚠️')} Bot #{rec['id']} crashed. Open My Hosted Bots, check Terminal, fix the code.")


async def reconcile_on_startup(bot):
    for rec in list(DB["hosted_bots"].values()):
        if rec.get("status") not in ("running", "starting"):
            continue
        rec["status"] = "stopped"
        database.save_bot(rec)
        try:
            await start_bot(rec["id"])
        except HostingError as e:
            await push(bot, rec["owner"], f"{pe('⚠️')} Bot #{rec['id']} could not restart after server restart: {html.escape(str(e))}")


# ------------------------------ screens ------------------------------
def fmt_hms(seconds):
    seconds = max(0, int(seconds))
    return f"{seconds // 3600}h {(seconds % 3600) // 60}m"


def check_token(token):
    if not TOKEN_RE.match(token):
        return False, "Token format is wrong. Copy it again from @BotFather."
    if token.split(":")[0] == database.BOT_TOKEN.split(":")[0]:
        return False, "This is the hosting bot's own token. Use a different bot."
    try:
        with urllib.request.urlopen(f"https://api.telegram.org/bot{token}/getMe", timeout=15) as resp:
            data = json.loads(resp.read().decode())
        return (True, data["result"]) if data.get("ok") else (False, "Telegram rejected this token")
    except urllib.error.HTTPError:
        return False, "Telegram rejected this token"
    except Exception:
        return False, "Could not reach Telegram, try again"


def clear_flow(context):
    pending = context.user_data.pop("pending_bot", None)
    if pending and not database.get_bot(pending["id"]):
        shutil.rmtree(bot_dir(pending["id"]), ignore_errors=True)
    for key in ("pending_bot_token", "pending_bot_info", "host_target"):
        context.user_data.pop(key, None)


async def hosting_menu(message, uid, is_admin_user):
    note = "" if database.had_trial(uid) else f"\n├── {pe('🎁')} First approved bot gets {database.FREE_TRIAL_HOURS}h free"
    slots = "∞" if is_admin_user else database.FREE_MAX_SLOTS
    await reply_bq(message, f"{pe('🖥')} <b>{ff('TG BOT HOSTING')}</b>\n├── Wallet: {fmt_hms(database.hosting_seconds_of(uid))}\n"
                   f"├── Slots used: {database.active_slot_count(uid)}/{slots}{note}\n└── Python bots (.zip or .py)\n\n"
                   "শুরু করতে ➕ Add Bot চাপুন, তারপর ৩টা ধাপ অনুসরণ করুন।",
                   reply_markup=interface.kb(interface.HOSTING_MENU))


async def start_add_bot(message, context, uid, is_admin_user):
    if not is_admin_user and database.active_slot_count(uid) >= database.FREE_MAX_SLOTS:
        await reply_bq(message, f"{pe('⚠️')} Slot limit reached ({database.FREE_MAX_SLOTS}). Delete a bot first.")
        return
    clear_flow(context)
    context.user_data["state"] = "await_bot_token"
    await reply_bq(message, f"{pe('🤖')} <b>{ff('ADD BOT - STEP 1/3')}</b>\n├── Send the bot TOKEN from @BotFather\n├── উদাহরণ: <code>123456789:AAH...</code>\n└── বন্ধ করতে /cancel")


async def handle_hosting_text_state(update, context, state, text, uid, is_admin_user):
    m = update.message
    if state == "await_bot_token":
        token = text.strip()
        try:
            await m.delete()  # keep the token out of chat history
        except TelegramError:
            pass
        ok, info = await asyncio.to_thread(check_token, token)
        chat = m.chat
        if ok and any(b.get("bot_token") == token for b in DB["hosted_bots"].values()):
            ok, info = False, "This bot is already hosted here"
        if not ok:
            await push(context.bot, chat.id, f"{pe('❌')} {html.escape(str(info))}\nSend a valid token or /cancel")
            return True
        context.user_data.update(pending_bot_token=token, pending_bot_info=info, state="await_bot_zip")
        await push(context.bot, chat.id, f"{pe('✅')} <b>{ff('TOKEN OK - STEP 2/3')}</b>\n├── Bot: @{html.escape(str(info.get('username')))}\n"
                   f"└── Now upload a .zip or .py file (max {database.MAX_UPLOAD_MB} MB)")
        return True
    if state == "await_bot_admin_id":
        raw = text.strip()
        rec = context.user_data.get("pending_bot")
        if not rec:
            context.user_data["state"] = None
            await reply_bq(m, f"{pe('⚠️')} Session expired, start Add Bot again")
            return True
        if not raw.isdigit():
            await reply_bq(m, f"{pe('⚠️')} Send the numeric Telegram user id (use /id to see yours)")
            return True
        rec["bot_admin_id"] = int(raw)
        context.user_data.pop("pending_bot")
        context.user_data["state"] = None
        database.save_bot(rec)
        clear_flow(context)
        await reply_bq(m, f"{pe('✅')} <b>{ff('BOT REGISTERED')}</b>\n├── ID: #{rec['id']}\n└── Waiting for admin approval",
                       reply_markup=interface.kb(interface.HOSTING_MENU))
        await notify_review(context.bot, rec)
        return True
    if state == "await_bot_env":
        rec = database.get_bot(context.user_data.get("host_target"))
        if not rec or (rec["owner"] != uid and not is_admin_user):
            context.user_data["state"] = None
            return True
        env = dict(rec.get("env") or {})
        for line in text.splitlines():
            key, sep, value = line.partition("=")
            key = key.strip()
            if not sep or not ENV_KEY_RE.match(key) or key in ENV_BLOCKED:
                await reply_bq(m, f"{pe('❌')} Invalid line. Use KEY=value (capital letters)")
                return True
            if value.strip():
                env[key] = value.strip()
            else:
                env.pop(key, None)
        rec["env"] = env
        database.save_bot(rec)
        context.user_data["state"] = None
        await reply_bq(m, f"{pe('✅')} Saved: {html.escape(', '.join(env) or 'no variables')}\nRestart the bot to apply")
        return True
    return False


async def handle_bot_zip_upload(update, context, uid):
    m = update.message
    updating = context.user_data.get("state") == "await_bot_update"
    doc = m.document
    name = (doc.file_name or "") if doc else ""
    if not name.lower().endswith((".zip", ".py")):
        await reply_bq(m, f"{pe('⚠️')} Upload a .zip or .py file, or /cancel")
        return
    if doc.file_size and doc.file_size > database.MAX_UPLOAD_MB * 1024 * 1024:
        await reply_bq(m, f"{pe('⚠️')} File too large, max {database.MAX_UPLOAD_MB} MB")
        return
    old = None
    if updating:
        old = database.get_bot(context.user_data.get("host_target"))
        if not old or (old["owner"] != uid and uid not in database.ADMIN_IDS):
            context.user_data["state"] = None
            return
        bot_id = old["id"]
    else:
        if not context.user_data.get("pending_bot_token"):
            context.user_data["state"] = None
            await reply_bq(m, f"{pe('⚠️')} Session expired, start Add Bot again")
            return
        bot_id = database.new_bot_id()
    folder = bot_dir(bot_id)
    os.makedirs(folder, exist_ok=True)
    incoming = os.path.join(folder, "incoming")
    stage = os.path.join(folder, "stage")
    try:
        tg = await context.bot.get_file(doc.file_id)
        await tg.download_to_drive(incoming)
        info = await asyncio.to_thread(inspect_upload, incoming, name, stage)
        if old:
            await stop_bot(bot_id)
        final = os.path.join(folder, "src")
        shutil.rmtree(final, ignore_errors=True)
        os.replace(os.path.join(stage, "src"), final)
        info["root"] = os.path.normpath(os.path.join(final, os.path.relpath(info["root"], os.path.join(stage, "src"))))
        ext = os.path.splitext(name)[1].lower()
        upload = os.path.join(folder, "source" + ext)
        os.replace(incoming, upload)
    except (HostingError, TelegramError, OSError, RuntimeError, NotImplementedError) as e:
        if not old:
            shutil.rmtree(folder, ignore_errors=True)
        await reply_bq(m, f"{pe('❌')} <b>{ff('UPLOAD REJECTED')}</b>\n└── {html.escape(str(e)[:500])}")
        return
    finally:
        shutil.rmtree(stage, ignore_errors=True)
        if os.path.exists(incoming):
            os.remove(incoming)
    skipped = f"\n├── {pe('⚠️')} Skipped packages: {html.escape(', '.join(info['rejected_pkgs']))}" if info["rejected_pkgs"] else ""
    summary = (f"├── Main file: {html.escape(info['main_file'])}\n"
               f"├── Packages: {html.escape(', '.join(info['allowed_pkgs']) or 'none')}{skipped}")
    if old:
        old.update(info, upload=upload, name=name, status="pending_review", restarts=[])
        database.save_bot(old)
        context.user_data["state"] = None
        await reply_bq(m, f"{pe('✅')} <b>{ff('CODE UPDATED')}</b>\n{summary}\n└── New code needs admin approval")
        await notify_review(context.bot, old)
        return
    binfo = context.user_data.get("pending_bot_info") or {}
    context.user_data["pending_bot"] = dict(
        info, id=bot_id, owner=uid, name=name, upload=upload, status="pending_review", pid=None, container=None,
        log_path=None, created_at=time.time(), started_at=None, env={},
        bot_token=context.user_data.get("pending_bot_token"), bot_username=binfo.get("username"),
        bot_telegram_id=binfo.get("id"))
    context.user_data["state"] = "await_bot_admin_id"
    await reply_bq(m, f"{pe('✅')} <b>{ff('UPLOADED - STEP 3/3')}</b>\n{summary}\n└── Now send the numeric ADMIN user id for this bot")


def _review_kb(bot_id):
    return InlineKeyboardMarkup([[btn("✅ Approve", f"host_approve_{bot_id}", "success"),
                                  btn("❌ Reject", f"host_reject_{bot_id}", "danger")],
                                 [btn("📥 Download Source", f"host_source_{bot_id}")]])


def _review_text(rec):
    return (f"{pe('🤖')} <b>{ff('HOSTING REQUEST')}</b>\n├── Bot #{rec['id']} from <code>{rec['owner']}</code>\n"
            f"├── TG bot: @{html.escape(str(rec.get('bot_username') or '?'))}\n├── Main: {html.escape(rec['main_file'])}\n"
            f"└── Packages: {html.escape(', '.join(rec.get('allowed_pkgs', [])) or 'none')}")


async def notify_review(bot, rec):
    for aid in database.ADMIN_IDS:
        await push(bot, aid, _review_text(rec), _review_kb(rec["id"]))


async def my_bots(message, uid):
    mine = database.user_bots(uid)
    if not mine:
        await reply_bq(message, f"{pe('📂')} No hosted bots yet. Tap Add Bot.", reply_markup=interface.kb(interface.HOSTING_MENU))
        return
    rows = [[btn(f"#{r['id']} @{r.get('bot_username') or r.get('name', 'bot')[:20]} [{r['status']}]",
                 f"host_view_{r['id']}")] for r in mine]
    await reply_bq(message, f"{pe('📂')} <b>{ff('MY HOSTED BOTS')}</b>\n└── Tap a bot", reply_markup=InlineKeyboardMarkup(rows))


async def bot_detail(message, rec):
    i, status = rec["id"], rec["status"]
    rows = []
    if status == "running":
        rows.append([btn("⏹ Stop", f"host_stop_{i}", "danger"), btn("♻ Restart", f"host_restart_{i}", "primary")])
    elif status in ("stopped", "crashed", "queued"):
        rows.append([btn("▶ Start", f"host_start_{i}", "success")])
    rows.append([btn("📜 Terminal", f"host_log_{i}"), btn("🔄 Refresh", f"host_view_{i}")])
    rows.append([btn("📤 Update Code", f"host_update_{i}"), btn("⚙ Variables", f"host_env_{i}")])
    rows.append([btn("🗑 Delete", f"host_delete_{i}", "danger")])
    up = f"\n├── Uptime: {fmt_hms(time.time() - rec['started_at'])}" if status == "running" and rec.get("started_at") else ""
    await reply_bq(message, f"{pe('🤖')} <b>{ff('BOT #' + str(i))}</b>\n├── Status: {status}{up}\n"
                   f"├── Main: {html.escape(rec['main_file'])}\n"
                   f"├── Mode: {'Docker' if database.DOCKER_AVAILABLE else 'isolated venv'}\n"
                   f"└── Wallet: {fmt_hms(database.hosting_seconds_of(rec['owner']))}", reply_markup=InlineKeyboardMarkup(rows))


async def handle_hosting_callback(update, context, data, uid, is_admin_user):
    q = update.callback_query
    action, _, raw = data[len("host_"):].rpartition("_")
    rec = database.get_bot(raw) if raw.isdigit() else None
    if not rec or (rec["owner"] != uid and not is_admin_user):
        await q.answer("Not found", show_alert=True)
        return
    i = rec["id"]
    if action in ("approve", "reject", "source") and not is_admin_user:
        await q.answer("Admin only", show_alert=True)
        return
    if action == "view":
        await bot_detail(q.message, rec)
    elif action in ("start", "restart"):
        if rec["owner"] not in database.ADMIN_IDS and database.hosting_seconds_of(rec["owner"]) <= 0:
            await q.answer("No hosting time left. Buy a plan first.", show_alert=True)
            return
        await q.answer("Starting, please wait...")
        try:
            if action == "restart":
                await stop_bot(i)
            rec["restarts"] = []
            await start_bot(i)
        except HostingError as e:
            await reply_bq(q.message, f"{pe('❌')} {html.escape(str(e))}")
        await bot_detail(q.message, database.get_bot(i))
    elif action == "stop":
        await q.answer("Stopping...")
        await stop_bot(i)
        await bot_detail(q.message, database.get_bot(i))
    elif action == "delete":
        await reply_bq(q.message, f"{pe('⚠️')} Delete bot #{i} and all its files?",
                       reply_markup=interface.confirm_kb(f"host_delyes_{i}", f"host_view_{i}"))
    elif action == "delyes":
        await q.answer("Deleting...")
        await delete_bot(i)
        await reply_bq(q.message, f"{pe('🗑')} Bot #{i} deleted")
    elif action == "log":
        body = tail_log(i)
        while len(html.escape(body)) > 3500:
            body = body[200:]
        await interface._deliver(q.message.reply_text, f"<b>{ff('TERMINAL - BOT #' + str(i))}</b>\n<pre>{html.escape(body)}</pre>",
                          InlineKeyboardMarkup([[btn("🔄 Refresh", f"host_log_{i}"), btn("⬅ Back", f"host_view_{i}")]]),
                          parse_mode="HTML")
    elif action in ("update", "env"):
        clear_flow(context)
        context.user_data.update(host_target=i, state="await_bot_update" if action == "update" else "await_bot_env")
        hint = ("Upload the new .zip or .py file" if action == "update"
                else f"Send KEY=value lines. Empty value removes a key.\nNow set: {html.escape(', '.join(rec.get('env') or {}) or 'none')}")
        await reply_bq(q.message, f"{pe('✏️')} {hint}\n/cancel to stop")
    elif action == "source":
        path = rec.get("upload")
        if not path or os.path.islink(path) or not os.path.isfile(path):
            await q.answer("Source file not available", show_alert=True)
            return
        with open(path, "rb") as fh:
            await interface.send_doc(context.bot, q.message.chat_id, fh, f"Source of bot #{i}", os.path.basename(path))
    elif action == "reject":
        if rec["status"] != "pending_review":
            await q.answer("Already handled", show_alert=True)
            return
        await delete_bot(i)
        database.admin_log(uid, f"reject hosting #{i}")
        await reply_bq(q.message, f"{pe('❌')} Bot #{i} rejected")
        await push(context.bot, rec["owner"], f"{pe('❌')} Your bot #{i} was rejected by admin review")
    elif action == "approve":
        if rec["status"] != "pending_review":
            await q.answer("Already handled", show_alert=True)
            return
        rec["status"] = "stopped"
        database.save_bot(rec)
        database.admin_log(uid, f"approve hosting #{i}")
        if not database.had_trial(rec["owner"]):
            database.add_hosting_seconds(rec["owner"], database.FREE_TRIAL_HOURS * 3600)
            database.mark_trial_used(rec["owner"])
        if rec["owner"] not in database.ADMIN_IDS and database.hosting_seconds_of(rec["owner"]) <= 0:
            result = "approved. It can start after hosting time is bought."
        else:
            await q.answer("Approved, starting...")
            try:
                await start_bot(i)
                result = "approved and running"
            except HostingError as e:
                result = f"approved, but failed to start: {html.escape(str(e))}"
        await reply_bq(q.message, f"{pe('✅')} Bot #{i} {result}")
        if rec["owner"] != uid:
            await push(context.bot, rec["owner"], f"{pe('✅')} Bot #{i} {result}")


async def buy_hosting_plan(message, uid):
    rows = []
    for label, (hours, price) in database.HOSTING_PLANS.items():
        rows.append([btn(f"🪙 {label} - {price} Coins", f"x_plan_{label.replace(' ', '-')}", "primary")])
    if database.STARS_ENABLED:
        rows += [[btn(f"⭐ {label} - {stars} Stars (instant)", f"starbuy_host_{label}", "success")]
                 for label, (_, stars) in database.STAR_HOSTING_PLANS.items()]
    await reply_bq(message, f"{pe('💳')} <b>{ff('HOSTING PLANS')}</b>\n├── Coin plans: request যাবে, admin approve করবেন\n└── Stars plans: instant",
                   reply_markup=InlineKeyboardMarkup(rows))


async def pending_approvals(message):
    pending = [b for b in DB["hosted_bots"].values() if b["status"] == "pending_review"]
    if not pending:
        await reply_bq(message, f"{pe('✅')} No pending approvals", reply_markup=interface.kb(interface.HOSTING_ADMIN_MENU))
    for rec in pending[:15]:
        await reply_bq(message, _review_text(rec), reply_markup=_review_kb(rec["id"]))


async def all_hosted_bots(message):
    items = list(DB["hosted_bots"].values())
    rows = [[btn(f"#{r['id']} owner {r['owner']} [{r['status']}]", f"host_view_{r['id']}")] for r in items[-50:]]
    await reply_bq(message, f"{pe('🤖')} <b>{ff('ALL HOSTED BOTS')}</b>\n└── {len(items)} total",
                   reply_markup=InlineKeyboardMarkup(rows) if rows else interface.kb(interface.HOSTING_ADMIN_MENU))


async def hosting_stats(message):
    items = list(DB["hosted_bots"].values())
    count = lambda s: sum(b["status"] == s for b in items)
    free = shutil.disk_usage(database.DATA_DIR).free // 1048576
    await reply_bq(message, f"{pe('📶')} <b>{ff('HOSTING STATS')}</b>\n├── Total: {len(items)}\n├── Running: {count('running')}\n"
                   f"├── Crashed: {count('crashed')}\n├── Pending: {count('pending_review')}\n├── Free disk: {free} MB\n"
                   f"└── Docker: {'ON' if database.DOCKER_AVAILABLE else 'OFF'}", reply_markup=interface.kb(interface.HOSTING_ADMIN_MENU))


# ============================== web hosting (public links) ==============================
SLUG_RE = re.compile(r"targs-codex-[a-z0-9]{8}")
PORT = int(os.getenv("WEB_PORT") or os.getenv("PORT") or 8080)
HTTPS_PORT = int(os.getenv("HTTPS_PORT") or 443)
BIND = os.getenv("WEB_BIND", "0.0.0.0")
ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"
COMMON_PORTS = (3000, 3001, 4000, 4200, 5000, 5001, 5173, 7860, 8000, 8001, 8008, 8050, 8080, 8081, 8501, 8888, 9000)
PORT_RE = re.compile(r"(?i)(?:(?:localhost|127\.0\.0\.1|0\.0\.0\.0|\[::1?\]):|\bport[\s:=#]{1,4})(\d{4,5})")
PRIVATE_EXT = {".py", ".db", ".sqlite", ".sqlite3", ".session", ".env", ".pem", ".key", ".log", ".sh"}
MAX_BODY = 50 * 1048576
IDLE = 300

_server = None
on_address = None    # called when a new public address appears
on_permanent = None  # called when a website gets its permanent address
_links_on, _publisher = False, None
_tls_server = _tls = _cert_task = None
cert_ready = False
cert_note = ""
_total = None
_per_site = {}


# ------------------------------ addresses ------------------------------
def settings():
    return DB.setdefault("premium", {}).setdefault("web", {"domain": "", "url": ""})


def domain():
    return (settings().get("domain") or os.getenv("WEB_DOMAIN", "")).strip().lower().strip(".")


def base_url():
    """A fixed public address set by the admin."""
    return (settings().get("url") or os.getenv("PUBLIC_URL", "")).strip().rstrip("/")


def ip_address():
    """The server's public IP: set by the admin, else its own network address when that is public."""
    value = settings().get("ip") or os.getenv("PUBLIC_IP", "")
    if not value:
        found = lan_ip()
        value = found if ipaddress.ip_address(found).is_global else ""
    return value


def https_wanted():
    return os.getenv("WEB_HTTPS", "0") == "1"


def set_address(kind, value=""):
    value = value.strip().rstrip("/")
    if kind == "domain":
        value = value.lower().removeprefix("https://").removeprefix("http://")
        if not re.fullmatch(r"([a-z0-9-]+\.)+[a-z]{2,}", value):
            raise ValueError("send a domain like example.com")
        settings().update(domain=value, url="", ip="")
    elif kind == "url":
        if not re.fullmatch(r"https?://[A-Za-z0-9.\-:\[\]]+", value):
            raise ValueError("send an address like https://example.com")
        settings().update(url=value, domain="", ip="")
    elif kind == "ip":
        found = ipaddress.ip_address(value)
        if not found.is_global or found.version != 4:
            raise ValueError("send the public IPv4 address of this server")
        settings().update(ip=value, url="", domain="")
        request_certificate()
    elif kind == "off":
        settings().update(url="", domain="", ip="")
    else:
        raise ValueError("start with: ip, domain, url or off")
    save()


def lan_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))  # no packet is sent
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def links_of(slug):
    """Every address this website answers on, best first: [(label, address)]."""
    found = []
    if link_gateway.permanent_url(slug):
        found.append(("⭐ Permanent", link_gateway.permanent_url(slug) + "/"))
    if domain():
        found.append(("Your domain", f"https://{slug}.{domain()}/"))
    if base_url():
        found.append(("Your address", f"{base_url()}/{slug}/"))
    found += [(link_gateway.label(name), f"{address}/{slug}/") for name, address in link_gateway.live()]
    ip = ip_address()
    if ip and cert_ready:
        found.append(("HTTPS", f"https://{ip}{'' if HTTPS_PORT == 443 else f':{HTTPS_PORT}'}/{slug}/"))
    elif ip:
        found.append(("Public IP", f"http://{ip}{'' if PORT == 80 else f':{PORT}'}/{slug}/"))
    if not found:
        found.append(("Same Wi-Fi only", f"http://{lan_ip()}{'' if PORT == 80 else f':{PORT}'}/{slug}/"))
    return found


def url_of(slug):
    return links_of(slug)[0][1]


def is_public():
    return bool(domain() or base_url() or ip_address() or link_gateway.primary() or link_gateway.token())


def base_path(slug):
    """The sub-path a program is served under; empty when its address has a host name of its own."""
    return "" if domain() or link_gateway.token() else f"/{slug}"


def public_url(slug):
    """What a program is told its address is (env PUBLIC_URL)."""
    return link_gateway.planned_url(slug) or url_of(slug)


# ------------------------------ names and ports ------------------------------
def bots():
    return DB.get("premium", {}).get("bots", {})


def ensure_slug(rec):
    if not rec.get("slug"):
        used = {r.get("slug") for r in bots().values()}
        slug = None
        while not slug or slug in used:
            slug = "targs-codex-" + "".join(secrets.choice(ALPHABET) for _ in range(8))
        rec["slug"] = slug
        save()
    return rec["slug"]


def port_of(rec):
    """A fixed private port for this project, never shared with another one."""
    if not rec.get("port"):
        used = {r.get("port") for r in bots().values()} | {PORT}
        port = 20000 + int(rec["id"]) % 20000
        while port in used:
            port += 1
        rec["port"] = port
        save()
    return rec["port"]


_loopback = {}  # port -> the loopback address that answered


async def open_local(port, **kw):
    """Connect to a program on this machine, whether it listens on 127.0.0.1 or only on ::1 ("localhost")."""
    last = None
    for host in dict.fromkeys((_loopback.get(port, "127.0.0.1"), "127.0.0.1", "::1")):
        try:
            pair = await asyncio.wait_for(asyncio.open_connection(host, port, **kw), 2)
        except (OSError, asyncio.TimeoutError) as e:
            last = e
            continue
        _loopback[port] = host
        return pair
    raise last or OSError("nothing is listening")


async def is_open(port):
    try:
        _, writer = await open_local(port)
    except (OSError, asyncio.TimeoutError):
        return False
    writer.close()
    return True


async def busy_ports():
    """Common ports already taken before a program starts. Traffic is never sent to these."""
    found = await asyncio.gather(*(is_open(p) for p in COMMON_PORTS))
    return {p for p, used in zip(COMMON_PORTS, found) if used}


async def find_port(rec, session):
    """The port this program really listens on: the given one, else one it printed."""
    if session.port and await is_open(session.port):
        return session.port
    taken = {r.get("port") for r in bots().values() if r is not rec} | {PORT}
    pass
    taken |= {s.port for i, s in SESSIONS.items() if i != rec["id"]}
    for port in [port_of(rec), *sorted(session.ports)]:
        if 1024 <= port < 65536 and port not in taken and port not in session.busy and await is_open(port):
            session.port = port
            return port
    return None


# ------------------------------ responses ------------------------------
def web_page(title, note):
    return (f"<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
            f"<title>{title}</title><body style='font-family:system-ui;text-align:center;padding:20vh 20px'>"
            f"<h2>{title}</h2><p>{note}</p>").encode()


def reply(writer, status, body=b"", headers=(), kind="text/html; charset=utf-8", head=False):
    lines = [f"HTTP/1.1 {status}", f"Content-Type: {kind}", f"Content-Length: {len(body)}",
             "Connection: close", "X-Content-Type-Options: nosniff", "X-Targs-Origin: 1", *headers]
    writer.write(("\r\n".join(lines) + "\r\n\r\n").encode("latin-1"))
    if not head:
        writer.write(body)


def blocked_path(path):
    """Hidden files (.env, .git) and databases are never served, whatever the program does."""
    parts = [p for p in unquote(path).replace("\\", "/").split("/") if p]
    if any(p == ".." or (p.startswith(".") and p != ".well-known") for p in parts):
        return True
    return bool(parts) and os.path.splitext(parts[-1])[1].lower() in {".db", ".sqlite", ".sqlite3", ".session", ".env"}


async def serve_static(writer, rec, path, headers, method, extra, prefix=""):
    if method not in ("GET", "HEAD"):
        reply(writer, "405 Method Not Allowed", web_page("Not allowed", "This site only shows pages."))
        return
    root = os.path.dirname(os.path.join(project_of(rec), rec["main"]))
    name = unquote(path).lstrip("/")
    target = os.path.normpath(os.path.join(root, name))
    if target != root and not target.startswith(root + os.sep):
        target = root
    if os.path.isdir(target):
        if name and not path.endswith("/"):
            reply(writer, "301 Moved Permanently", headers=[f"Location: {prefix}{path}/", *extra])
            return
        target = os.path.join(target, "index.html")
    if not os.path.exists(target) and not os.path.splitext(target)[1]:
        target = os.path.join(root, "index.html")  # single page apps handle their own routes
    if os.path.splitext(target)[1].lower() in PRIVATE_EXT:
        target = ""
    try:
        if not os.path.isfile(target):
            raise OSError
        f = open_inside(rec, target)
    except (OSError, ValueError, PremiumError):
        reply(writer, "404 Not Found", web_page("404", "Page not found."), extra)
        return
    with f:
        st = os.fstat(f.fileno())
        tag = f'"{st.st_mtime_ns:x}-{st.st_size:x}"'
        kind = mimetypes.guess_type(target)[0] or "application/octet-stream"
        if target.endswith((".js", ".mjs")):
            kind = "text/javascript"
        textual = kind.startswith("text/") or kind in ("application/json", "image/svg+xml")
        if textual:
            kind += "; charset=utf-8"
        common = [f"ETag: {tag}", "Cache-Control: no-cache", f"Last-Modified: {formatdate(st.st_mtime, usegmt=True)}", *extra]
        if headers.get("if-none-match") == tag:
            reply(writer, "304 Not Modified", headers=common, kind=kind)
            return
        if textual and st.st_size < 2 * 1048576 and "gzip" in headers.get("accept-encoding", ""):
            body = await asyncio.to_thread(lambda: gzip.compress(f.read(), 5))
            reply(writer, "200 OK", body, ["Content-Encoding: gzip", "Vary: Accept-Encoding", *common], kind, method == "HEAD")
            return
        lines = ["HTTP/1.1 200 OK", f"Content-Type: {kind}", f"Content-Length: {st.st_size}",
                 "Connection: close", "X-Content-Type-Options: nosniff", "X-Targs-Origin: 1", *common]
        writer.write(("\r\n".join(lines) + "\r\n\r\n").encode("latin-1"))
        while method == "GET":
            chunk = await asyncio.to_thread(f.read, 65536)
            if not chunk:
                break
            writer.write(chunk)
            await asyncio.wait_for(writer.drain(), IDLE)


# ------------------------------ forwarding ------------------------------
async def read_head(reader, timeout):
    data = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout)
    lines = data.decode("latin-1").split("\r\n")
    return lines[0], [tuple(x.strip() for x in line.split(":", 1)) for line in lines[1:] if ":" in line]


async def pipe(source, sink):
    try:
        while True:
            chunk = await asyncio.wait_for(source.read(65536), IDLE)
            if not chunk:
                break
            sink.write(chunk)
            await sink.drain()
    except (OSError, asyncio.TimeoutError):
        pass


def wants_local_host(rec):
    """Django and front-end dev servers refuse unknown host names, so they are told "localhost"."""
    if os.path.basename(rec.get("main") or "") == "manage.py":
        return True
    if rec.get("runtime") != "npm":
        return False
    meta = package_info(rec)
    names = set({**(meta.get("dependencies") or {}), **(meta.get("devDependencies") or {})})
    return bool(names & {"vite", "webpack-dev-server", "@angular/cli", "react-scripts", "astro", "@vue/cli-service"})


async def forward(reader, writer, rec, port, method, target, headers, peer, prefix="", public_host=""):
    slug = rec["slug"]
    back_reader, back_writer = await open_local(port, limit=65536)
    upload = None
    try:
        names = dict((k.lower(), v) for k, v in headers)
        websocket = names.get("upgrade", "").lower() == "websocket"
        skip = {"connection", "keep-alive", "proxy-connection", "cookie", "x-forwarded-proto", "x-forwarded-host",
                "x-forwarded-prefix", "host", "x-targs-site", "x-targs-key", "x-targs-host"}
        host = public_host or names.get("host", "")
        local = wants_local_host(rec)
        out = [f"{method} {target} HTTP/1.1", f"Host: {f'localhost:{port}' if local else host}"]
        for k, v in headers:
            low = k.lower()
            if low in skip:
                continue
            if local and low in ("origin", "referer") and host:
                v = re.sub(r"^https?://" + re.escape(host), f"http://localhost:{port}", v)
            out.append(f"{k}: {v}")
        cookie = "; ".join(c for c in names.get("cookie", "").split("; ") if c and not c.startswith("tc_site="))
        if cookie:
            out.append(f"Cookie: {cookie}")
        secure = (public_host or writer.get_extra_info("ssl_object") or domain() or base_url().startswith("https")
                  or names.get("x-forwarded-proto") == "https" or link_gateway.primary().startswith("https"))
        out += [f"Connection: {'Upgrade' if websocket else 'close'}", f"X-Forwarded-Host: {host}",
                f"X-Forwarded-Proto: {'https' if secure else 'http'}", f"X-Forwarded-Prefix: {prefix}"]
        if "x-forwarded-for" not in names:
            out.append(f"X-Forwarded-For: {peer}")
        back_writer.write(("\r\n".join(out) + "\r\n\r\n").encode("latin-1"))
        upload = asyncio.ensure_future(pipe(reader, back_writer))
        while True:
            status, answer = await read_head(back_reader, IDLE)
            code = status.split(" ")[1] if " " in status else ""
            if code != "100":
                break
            writer.write((status + "\r\n\r\n").encode("latin-1"))
        lines = [status]
        for key, value in answer:
            low = key.lower()
            if low in ("server", "x-powered-by") or (low in ("connection", "keep-alive") and not websocket):
                continue
            if low == "location":  # a redirect to "localhost" means this website
                value = re.sub(r"^https?://(?:localhost|127\.0\.0\.1|0\.0\.0\.0|\[::1\]):%d(?=/|$)" % port, "", value) or "/"
            if prefix:  # keep redirects and cookies inside this project's own path
                if low == "location" and value.startswith("/") and not value.startswith(("//", f"/{slug}")):
                    value = f"/{slug}{value}"
                if low == "set-cookie":
                    value = re.sub(r"(?i);\s*(domain|path)=[^;]*", "", value) + f"; Path=/{slug}/"
            lines.append(f"{key}: {value}")
        lines.append("X-Targs-Origin: 1")
        if not websocket:
            lines.append("Connection: close")
            if prefix:
                lines.append(f"Set-Cookie: tc_site={slug}; Path=/; SameSite=Lax")
        writer.write(("\r\n".join(lines) + "\r\n\r\n").encode("latin-1"))
        await pipe(back_reader, writer)
    finally:
        if upload:
            upload.cancel()
        back_writer.close()


def route(path, headers):
    """Which project a request belongs to. Returns (slug, path inside the project, came from the address)."""
    host = headers.get("host", "").split(":")[0].lower()
    if domain() and host.endswith("." + domain()):
        label = host[:-len(domain()) - 1]
        return (label if SLUG_RE.fullmatch(label) else None), path, True
    first, slash, rest = path[1:].partition("/")
    first = first.split("?")[0]
    if SLUG_RE.fullmatch(first):
        inner = path[1 + len(first):]
        return first, inner, True
    # pages that ask for /style.css and similar: find the project from the page that asked
    ref = SLUG_RE.search(urlsplit(headers.get("referer", "")).path)
    if ref:
        return ref.group(), path, False
    cookie = re.search(r"(?:^|;\s*)tc_site=(targs-codex-[a-z0-9]{8})", headers.get("cookie", ""))
    return (cookie.group(1) if cookie and path != "/" else None), path, False


async def handle(reader, writer):
    global _total
    _total = _total or asyncio.Semaphore(300)
    slug = None
    try:
        first, pairs = await read_head(reader, 15)
        method, target, version = first.split(" ")
        headers = {k.lower(): v for k, v in pairs}
        if not target.startswith("/") or not version.startswith("HTTP/1."):
            raise ValueError
        head = method == "HEAD"
        if target.startswith("/.well-known/acme-challenge/"):  # certificate authority check
            name = target.rsplit("/", 1)[1]
            path = os.path.join(webroot(), ".well-known", "acme-challenge", name)
            if re.fullmatch(r"[A-Za-z0-9_-]{8,200}", name) and os.path.isfile(path):
                with open(path, "rb") as fh:
                    reply(writer, "200 OK", fh.read(4096), kind="text/plain", head=head)
            else:
                reply(writer, "404 Not Found", head=head)
            return
        site = headers.get("x-targs-site", "")
        edge = bool(SLUG_RE.fullmatch(site)) and hmac.compare_digest(
            headers.get("x-targs-key", "").encode("latin-1"), link_gateway.edge_key().encode())
        public_host = ""
        if edge:  # our own Worker: the website sits at the top of its own host name
            slug, inner, addressed, prefix = site, target, True, ""
            public_host = headers.get("x-targs-host", "")
            if inner == f"/{slug}" or inner.startswith((f"/{slug}/", f"/{slug}?")):
                inner = inner[len(slug) + 1:] or "/"
                inner = inner if inner.startswith("/") else "/" + inner
        else:
            slug, inner, addressed = route(target, headers)
            own_name = domain() and headers.get("host", "").split(":")[0].lower().endswith("." + domain())
            prefix = "" if own_name or not slug else f"/{slug}"
        if not slug:
            if target == "/":
                reply(writer, "200 OK", b"OK", kind="text/plain", head=head)
            else:
                reply(writer, "404 Not Found", web_page("404", "Nothing here."), head=head)
            return
        rec = next((r for r in bots().values() if r.get("slug") == slug), None)
        if not rec:
            reply(writer, "404 Not Found", web_page("404", "Nothing here."), head=head)
            return
        if addressed and prefix and (inner == "" or inner.startswith("?")):
            reply(writer, "301 Moved Permanently", headers=[f"Location: /{slug}/{inner}"])
            return
        pass
        session = SESSIONS.get(rec["id"])
        if rec["status"] != "running" or (rec.get("runtime") != "static" and not session):
            starting = rec["status"] in ("running", "installing")
            reply(writer, "503 Service Unavailable", web_page("Starting..." if starting else "Offline",
                  "Reload in a moment." if starting else "This site is not running now."), head=head)
            return
        if blocked_path(urlsplit("http://x" + inner).path):
            reply(writer, "404 Not Found", web_page("404", "Page not found."), head=head)
            return
        length = headers.get("content-length", "0")
        if not length.isdigit() or int(length) > MAX_BODY:
            reply(writer, "413 Payload Too Large", web_page("Too large", "The upload is too large."))
            return
        if _total.locked() or _per_site.get(slug, 0) >= 60:
            reply(writer, "503 Service Unavailable", web_page("Busy", "Too many visitors. Try again."), head=head)
            return
        async with _total:
            _per_site[slug] = _per_site.get(slug, 0) + 1
            try:
                if rec.get("runtime") == "static":
                    extra = [f"Set-Cookie: tc_site={slug}; Path=/; SameSite=Lax"] if prefix else []
                    await serve_static(writer, rec, urlsplit("http://x" + inner).path, headers, method, extra, prefix)
                    return
                port = await find_port(rec, session)
                if not port:
                    reply(writer, "503 Service Unavailable", web_page("Starting...", "Reload in a moment."), head=head)
                    return
                peer = (writer.get_extra_info("peername") or ["?"])[0]
                await forward(reader, writer, rec, port, method, inner or "/", pairs, peer, prefix, public_host)
            finally:
                _per_site[slug] -= 1
    except (ValueError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
        pass
    except (OSError, asyncio.TimeoutError) as e:
        log.debug("web %s: %s", slug, e)
    finally:
        try:
            await asyncio.wait_for(writer.drain(), 10)
        except (OSError, asyncio.TimeoutError):
            pass
        writer.close()


# ------------------------------ HTTPS for a bare IP address ------------------------------
# Let's Encrypt issues free certificates for IP addresses. They live about 6 days,
# so they are renewed every 3 days. Needs certbot 5.4+ and port 80 reachable.
def cert_root():
    return os.path.join(database.DATA_DIR, "https")


def webroot():
    return os.path.join(cert_root(), "webroot")


def certbot_command(ip):
    exe = shutil.which("certbot") or os.path.join(os.path.dirname(sys.executable), "certbot")
    if not os.path.isfile(exe):
        return None
    base = cert_root()
    return [exe, "certonly", "--non-interactive", "--agree-tos", "--register-unsafely-without-email",
            "--preferred-profile", "shortlived", "--webroot", "--webroot-path", webroot(), "--ip-address", ip,
            "--cert-name", "targs-ip", "--force-renewal", "--config-dir", os.path.join(base, "config"),
            "--work-dir", os.path.join(base, "work"), "--logs-dir", os.path.join(base, "logs")]


async def _load_tls(chain, key):
    global _tls, _tls_server, cert_ready
    if _tls is None:
        _tls = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
        _tls.minimum_version = ssl.TLSVersion.TLSv1_2
    _tls.load_cert_chain(chain, key)  # new visitors get the new certificate at once
    if _tls_server is None:
        _tls_server = await asyncio.start_server(handle, BIND, HTTPS_PORT, ssl=_tls, limit=65536)
    cert_ready = True


async def renew_certificate():
    """Get or renew the certificate when needed. Returns seconds until the next check."""
    global cert_ready, cert_note
    ip = ip_address()
    if not ip:
        cert_note = "no public IP: send 'ip 1.2.3.4' in Web Address"
        return 3600
    live = os.path.join(cert_root(), "config", "live", "targs-ip")
    chain, key = os.path.join(live, "fullchain.pem"), os.path.join(live, "privkey.pem")
    stamp = os.path.join(cert_root(), "issued_for")
    issued_for, age = "", 10 ** 9
    if os.path.isfile(chain) and os.path.isfile(stamp):
        with open(stamp) as fh:
            issued_for = fh.read()
        age = time.time() - os.path.getmtime(stamp)
    if issued_for == ip and age < 3 * 86400:
        await _load_tls(chain, key)
        cert_note = "active"
        return 3600
    os.makedirs(webroot(), exist_ok=True)
    command = certbot_command(ip)
    if not command:
        cert_note = "certbot is not installed (needs version 5.4 or newer)"
        return 3600
    proc = await asyncio.create_subprocess_exec(*command, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
    output = (await asyncio.wait_for(proc.communicate(), 600))[0].decode("utf-8", "replace")
    if proc.returncode == 0 and os.path.isfile(chain):
        with open(stamp, "w") as fh:
            fh.write(ip)
        await _load_tls(chain, key)
        cert_note = "active"
        log.info("https certificate ready for %s", ip)
        return 3600
    if issued_for == ip and age < 6 * 86400:  # the old one is still valid
        await _load_tls(chain, key)
    else:
        cert_ready = False
    cert_note = "failed: " + output.strip()[-250:]
    log.warning("https certificate %s", cert_note)
    return 6 * 3600  # the authority limits failed attempts


async def _cert_loop(wake):
    while True:
        try:
            wait = await renew_certificate()
        except (OSError, ssl.SSLError, asyncio.TimeoutError) as e:
            log.warning("https certificate: %s", e)
            wait = 6 * 3600
        try:
            await asyncio.wait_for(wake.wait(), wait)
        except asyncio.TimeoutError:
            pass
        wake.clear()


def request_certificate():
    if _cert_task:
        _cert_task[1].set()


def web_status():
    https = f"HTTPS: {cert_note or 'starting'}" if https_wanted() else "HTTPS: off (set WEB_HTTPS=1)"
    lines = "\n".join(f"{name}: {state}" for name, state in link_gateway.status_lines())
    return f"Link form: {url_of('targs-codex-xxxxxxxx')}\n{lines}\n{https}"


# ------------------------------ lifecycle ------------------------------
def tunnel_wanted():
    """WEB_TUNNEL: auto (default) opens tunnels unless there is another public address and no permanent links."""
    mode = os.getenv("WEB_TUNNEL", "auto").lower()
    if mode == "0":
        return False
    if mode == "1" or link_gateway.token():
        return True
    return not (domain() or base_url() or ip_address())


def running_sites():
    return [r["slug"] for r in bots().values() if r.get("slug") and r["status"] == "running"]


def link_origins():
    """Where the Worker may reach this server, best first."""
    found = [base_url()] if base_url().startswith("https://") else []
    # tunnl.gg has no header that skips its warning page, so a Worker cannot read through it
    return found + [address for name, address in link_gateway.live() if name != "tunnl"]


async def publish_links():
    """Bring the permanent links up to date. Returns the websites published for the first time."""
    if not link_gateway.token():
        return []
    if not link_gateway.WORKER_STATE["subdomain"] and time.time() >= link_gateway.WORKER_STATE["retry_at"]:
        try:
            await asyncio.to_thread(link_gateway.account)
        except (link_gateway.LinkError, KeyError, TypeError) as e:
            link_gateway.WORKER_STATE.update(note=str(e)[:200], retry_at=time.time() + 300)
            log.warning("permanent links: %s", e)
            return []
    every = {r["slug"] for r in bots().values() if r.get("slug")}
    return await link_gateway.sync(running_sites(), every, link_origins())


async def _publish_loop():
    while True:
        try:
            for slug in await publish_links():
                if on_permanent:
                    await on_permanent(slug)
        except Exception:  # a link problem must never stop hosting
            log.exception("permanent links")
        await asyncio.sleep(10)


ADDRESS_SETTLE = 15  # seconds: several services connect one after another, so tell owners once
_settling = False


async def _address_event():
    """The set of live addresses changed: tell owners when the address they use is a new one."""
    global _settling
    if _settling:
        return
    _settling = True
    try:
        await asyncio.sleep(ADDRESS_SETTLE)
    finally:
        _settling = False
    address = link_gateway.primary()
    if address and settings().get("last_tunnel") != address:
        settings()["last_tunnel"] = address
        save()
        if on_address:
            await on_address()


async def wait_address(seconds=25):
    """Give the tunnels a moment at startup, so programs get a working PUBLIC_URL."""
    for _ in range(seconds * 2):
        if not _links_on or link_gateway.primary() or link_gateway.token() or not tunnel_wanted():
            return
        await asyncio.sleep(0.5)


async def start_server():
    global _server
    try:
        _server = await asyncio.start_server(handle, BIND, PORT, limit=65536)
    except OSError as e:
        log.warning("web links are off: port %s is not free (%s). Set WEB_PORT.", PORT, e)
        return
    log.info("web server on port %s", PORT)
    if https_wanted():
        global _cert_task
        wake = asyncio.Event()
        _cert_task = (asyncio.ensure_future(_cert_loop(wake)), wake)
    global _links_on, _publisher
    link_gateway.on_change = _address_event
    _links_on = link_gateway.start(PORT, tunnel_wanted)
    if link_gateway.token():
        _publisher = asyncio.ensure_future(_publish_loop())
    if not _links_on and tunnel_wanted():
        log.warning("links work only on this Wi-Fi: pkg install cloudflared openssh")


def stop_server():
    global _server, _tls_server, _cert_task, cert_ready, _links_on, _publisher
    for server in (_server, _tls_server):
        if server:
            server.close()
    _server = _tls_server = None
    cert_ready = False
    if _cert_task:
        _cert_task[0].cancel()
        _cert_task = None
    if _publisher:
        _publisher.cancel()
        _publisher = None
    link_gateway.stop()
    _links_on = False


# ------------------------------ help for developers ------------------------------
DEVELOPER_PROMPT = """I will upload this project to a hosting server as a ZIP file. Check the whole project first, tell me what you found, then make only the changes needed below. Keep my features, file names and design. Give me every changed file complete, nothing omitted.

STEP 1 - CHECK
Say what this project is: (A) plain website HTML/CSS/JS, (B) web app or API (Python, Node.js, PHP, Ruby, Go), (C) background program or bot with no web page, (D) a mix. List the main file, libraries, database, secrets and any file paths.

STEP 2 - RULES FOR EVERY TYPE
1. One ZIP. Main file at the top folder, named main.py / app.py / index.js / server.js / index.php / index.html.
2. Python libraries in requirements.txt. Node libraries in package.json with a "start" script.
3. Do not include node_modules, venv, __pycache__ or .git. ZIP under 20 MB.
4. Read secrets from environment variables (os.getenv / process.env). Never write tokens in code. List the variable names for me.
5. Use only relative file paths inside the project. No root access, no system packages, no Docker.
6. Print errors to the console. Flush output in Python (print(..., flush=True)).

STEP 3 - IF IT IS (A) PLAIN WEBSITE
- index.html at the top folder (or in dist/ for a built React/Vite site: build it first and upload dist only).
- Link files with relative paths: "style.css", "img/a.png" (not "/style.css"). For Vite set base: "./".
- No server code and no secret keys inside the files.

STEP 4 - IF IT IS (B) WEB APP OR API
- A program that already runs on localhost usually needs no change.
- Listen on the port from env PORT and the host from env HOST:
  Python: app.run(host=os.getenv("HOST","127.0.0.1"), port=int(os.getenv("PORT","8000")))
  FastAPI: uvicorn.run(app, host=..., port=...)
  Node: app.listen(process.env.PORT || 8000, process.env.HOST || "127.0.0.1")
- The site may be served under a sub-path given in env BASE_PATH (empty or like /name). The server removes it before your app sees the request, so keep your routes unchanged. Build every link, form action, redirect, fetch() and static URL so it works there: use relative URLs in pages, or prefix BASE_PATH.
- The full public address is in env PUBLIC_URL. Use it for webhooks and share links.
- Debug mode and auto-reload off.
- Keep data in SQLite or files inside the project folder.

STEP 5 - IF IT IS (C) BOT OR BACKGROUND PROGRAM
- Keep it running in the foreground (polling loop). Do not use webhooks unless it also follows STEP 4.
- input() and getpass() are allowed: the question appears in Telegram and I answer there. Print a clear question ending with ":".

STEP 6 - IF IT IS (D) A MIX
One main file must start both the web part and the bot in one process. Follow STEP 4 for the web part.

STEP 7 - FINISH
Tell me: the main file, the environment variables to set, what you changed, what you could not test, and anything that will not work on a small server."""


# ============================== PREMIUM HOSTING ==============================
log = logging.getLogger("targs_code_bot")

LABEL = "💎 Premium Hosting"
TIERS = {  # rate = coins multiplier per running bot
    "basic": {"name": "Basic", "rate": 1, "bots": 1, "ram": 256, "disk": 200, "procs": 40},
    "pro":   {"name": "Pro",   "rate": 2, "bots": 3, "ram": 512, "disk": 500, "procs": 80},
    "max":   {"name": "Max",   "rate": 3, "bots": 5, "ram": 1024, "disk": 1024, "procs": 150},
    "admin": {"name": "Admin (unlimited)", "rate": 0, "bots": 0, "ram": 0, "disk": 0, "procs": 0},
}
RUNNERS = {".py": "python", ".js": "node", ".mjs": "node", ".cjs": "node", ".ts": "ts", ".sh": "bash",
           ".php": "php", ".rb": "ruby", ".go": "go", ".c": "c", ".cpp": "cpp", ".cc": "cpp", ".java": "java",
           ".jar": "jar", ".rs": "rust", ".lua": "lua", ".pl": "perl"}
EXECUTABLES = {"ts": ("node",), "c": ("cc", "clang", "gcc"), "cpp": ("c++", "clang++", "g++"), "java": ("java",),
               "jar": ("java",), "rust": ("rustc",), "lua": ("lua", "lua5.4", "lua5.3"), "npm": ("npm",), "site": ("npm",)}
COMPILED = ("c", "cpp", "rust")
INSTALL_HINT = {"node": "pkg install nodejs", "ts": "pkg install nodejs", "bash": "pkg install bash",
                "php": "pkg install php", "ruby": "pkg install ruby", "go": "pkg install golang",
                "c": "pkg install clang", "cpp": "pkg install clang", "java": "pkg install openjdk-21",
                "jar": "pkg install openjdk-21", "rust": "pkg install rust", "lua": "pkg install lua54",
                "perl": "pkg install perl", "npm": "pkg install nodejs", "site": "pkg install nodejs"}
SITE_TOOLS = ("vite", "react-scripts", "parcel", "webpack", "@vue/cli-service", "astro", "@angular/cli", "gatsby")
WEB_PACKAGES = SITE_TOOLS + ("next", "nuxt", "express", "fastify", "koa", "@remix-run/serve", "@nestjs/core")
PRIORITY = ["bot.py", "main.py", "app.py", "run.py", "index.js", "bot.js", "main.js", "app.js", "server.js",
            "index.ts", "bot.ts", "main.ts", "index.php", "bot.php", "main.php", "main.sh", "start.sh", "run.sh",
            "main.rb", "bot.rb", "main.go"]
SKIP = SKIP_DIRS | {".deps", ".home", "vendor"}
NODE_BUILTINS = {"fs", "path", "os", "http", "https", "crypto", "util", "events", "stream", "child_process", "url", "net"}
PROMPT_RE = re.compile(r"(?i)((enter|input|type|send|provide|paste)\b[^\n]*[:?>]|"
                       r"(phone|otp|code|password|token|api[ _]?id|api[ _]?hash|y/n)[^\n]*[:?\]\)]) *$")
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07]*\x07|\r(?!\n)")

PERCENT_RE = re.compile(r"\d\s*%")
SESSIONS = {}   # bot id -> Session
WAITING = {}    # user id -> bot id whose program is asking for input
LIVE = {}       # (chat id, bot id) -> task
_locks = {}
_install_gate = None
_code_tries = {}


class PremiumError(Exception):
    pass


# ------------------------------ data ------------------------------
def store():
    d = DB.setdefault("premium", {})
    for key, value in (("users", {}), ("codes", {}), ("bots", {}), ("tk_per_coin", 10), ("hours_per_coin", 24)):
        d.setdefault(key, value)
    return d


def is_admin(uid):
    return uid in database.ADMIN_IDS


def has_access(uid):
    return is_admin(uid) or str(uid) in store()["users"]


def account(uid):
    return store()["users"].setdefault(str(uid), {"coins": 0.0, "tier": "basic", "since": time.time()})


def coins(uid):
    return float(store()["users"].get(str(uid), {}).get("coins", 0))


def add_premium_coins(uid, amount):
    acc = account(uid)
    acc["coins"] = round(max(0.0, acc["coins"] + float(amount)), 6)
    save()
    return acc["coins"]


def tier_of(uid):
    if is_admin(uid):
        return TIERS["admin"]
    return TIERS[store()["users"].get(str(uid), {}).get("tier", "basic")]


def bots_of(uid):
    return [r for r in store()["bots"].values() if r["owner"] == uid]


def get_rec(bot_id):
    return store()["bots"].get(str(bot_id))


def running_bots(uid):
    return [r for r in bots_of(uid) if r["status"] in ("running", "installing")]


def folder_of(rec):
    """Private to the hosting bot: log, install stamp, temporary files."""
    return os.path.join(database.PREMIUM_ROOT, str(rec["owner"]), str(rec["id"]))


def box_of(rec):
    """The only folder a sandboxed program can see and write."""
    return os.path.join(folder_of(rec), "box")


def project_of(rec):
    return os.path.join(box_of(rec), "project")


def real_project(rec):
    return os.path.join(os.path.realpath(box_of(rec)), "project")


def inside(rec, path):
    """False for links that a hosted program created to reach other people's files."""
    return os.path.realpath(path).startswith(real_project(rec) + os.sep)


def open_inside(rec, path):
    """Open a project file and verify what was really opened."""
    f = open(path, "rb")
    real = os.path.realpath(f"/proc/self/fd/{f.fileno()}") if os.path.isdir("/proc/self/fd") else os.path.realpath(path)
    if not real.startswith(real_project(rec) + os.sep):
        f.close()
        raise PremiumError("That file points outside the project.")
    return f


def migrate():
    """Move projects saved by v11 (DATA_DIR/premium/<user>/<id>/project) to the new layout."""
    for rec in store()["bots"].values():
        old = os.path.join(database.DATA_DIR, "premium", str(rec["owner"]), str(rec["id"]))
        source = os.path.join(old, "project")
        if not os.path.isdir(source) or os.path.islink(source) or os.path.exists(project_of(rec)):
            continue
        os.makedirs(box_of(rec), exist_ok=True)
        shutil.move(source, project_of(rec))
        old_log = os.path.join(old, "run.log")
        if old_log != log_of(rec) and os.path.isfile(old_log) and not os.path.islink(old_log):
            shutil.move(old_log, log_of(rec))
        for name in (".deps", ".home"):  # libraries are installed again in the new place
            shutil.rmtree(os.path.join(old, name), ignore_errors=True)
        if os.path.exists(os.path.join(old, ".installed")):
            os.remove(os.path.join(old, ".installed"))


def log_of(rec):
    return os.path.join(folder_of(rec), "run.log")


def redeem(uid, code):
    now = time.time()
    tries = _code_tries[uid] = [t for t in _code_tries.get(uid, []) if now - t < 600]
    if len(tries) >= 5:
        raise PremiumError("Too many wrong codes. Wait 10 minutes.")
    c = store()["codes"].get(code.strip().upper())
    if not c or c["uses"] <= 0 or now > c["expires"] or uid in c["used_by"]:
        tries.append(now)
        raise PremiumError("This code is wrong, expired or already used.")
    c["uses"] -= 1
    c["used_by"].append(uid)
    from targs import order_desk
    order_desk.record("premium code", uid, f"{c['coins']:g} coins", "access code")
    return add_premium_coins(uid, c["coins"])


def create_code(code, amount, uses, days):
    code = secrets.token_hex(5).upper() if code.lower() == "auto" else code.upper()
    if not re.fullmatch(r"[A-Z0-9_-]{6,40}", code):
        raise ValueError("code needs 6-40 letters or numbers")
    if float(amount) < 0 or int(uses) < 1 or float(days) <= 0:
        raise ValueError("coins, uses and days must be positive")
    store()["codes"][code] = {"coins": float(amount), "uses": int(uses), "used_by": [],
                              "expires": time.time() + float(days) * 86400}
    save()
    return code


# ------------------------------ time and prices ------------------------------
def fmt_time(seconds):
    s = max(0, int(seconds))
    d, h, m = s // 86400, s % 86400 // 3600, s % 3600 // 60
    return f"{d}d {h}h {m}m" if d else f"{h}h {m}m"


def seconds_left(uid):
    """Time until the wallet is empty at the current number of running bots."""
    rate = tier_of(uid)["rate"]
    if not rate:
        return None
    return coins(uid) * store()["hours_per_coin"] * 3600 / (rate * max(1, len(running_bots(uid))))


def price_table(tier_key):
    d, rate = store(), TIERS[tier_key]["rate"]
    lines = []
    for taka in range(10, 101, 10):
        amount = taka / d["tk_per_coin"]
        lines.append(f"├── ৳{taka} = {amount:g} 💎 → {fmt_time(amount * d['hours_per_coin'] * 3600 / rate)}")
    return "\n".join(lines)


def charge(now=None):
    """Deduct coins for running time. Returns owners whose wallet is now empty."""
    now = now or time.time()
    empty = set()
    for rec in store()["bots"].values():
        if rec["status"] != "running":
            continue
        # capped so that server downtime is never billed
        elapsed = min(max(0.0, now - rec.get("billed_at", now)), 60.0)
        rec["billed_at"] = now
        rate = tier_of(rec["owner"])["rate"]
        if rate and elapsed:
            acc = account(rec["owner"])
            acc["coins"] = round(max(0.0, acc["coins"] - elapsed * rate / (store()["hours_per_coin"] * 3600)), 6)
            if acc["coins"] <= 0:
                empty.add(rec["owner"])
    return empty


# ------------------------------ files ------------------------------
def project_files(rec):
    root = project_of(rec)
    out = []
    if os.path.islink(root):
        return out
    for dirpath, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in SKIP)
        out += [os.path.relpath(os.path.join(dirpath, f), root) for f in sorted(files)
                if not os.path.islink(os.path.join(dirpath, f))]
    return out


def safe_path(rec, name):
    root = real_project(rec)
    path = os.path.realpath(os.path.join(root, name.strip().lstrip("/")))
    if not path.startswith(root + os.sep) or SKIP & set(os.path.relpath(path, root).split(os.sep)):
        raise PremiumError("That path is not allowed.")
    return path


def folder_mb(path):
    total = 0
    for dirpath, _, files in os.walk(path):
        for f in files:
            try:
                total += os.lstat(os.path.join(dirpath, f)).st_size
            except OSError:
                pass
    return total / 1048576


def runnable(files):
    return [f for f in files if os.path.splitext(f)[1].lower() in RUNNERS]


def _text_of(rec, name, limit=200_000):
    try:
        with open_inside(rec, os.path.join(project_of(rec), name)) as fh:
            return fh.read(limit).decode("utf-8", "replace")
    except (OSError, PremiumError):
        return ""


SERVER_CODE = re.compile(r"(?i)\b(flask|fastapi|django|bottle|sanic|tornado|aiohttp\.web|http\.server|streamlit|gradio|uvicorn|"
                         r"express|fastify|koa|createServer|sinatra|webrick|ListenAndServe|HttpServer|serve_forever|TcpListener)\b|"
                         r"\.listen\s*\(|\bweb\.run_app\b|\b(?:Bun|Deno)\.serve\b|\bnet/http\.server\b|\bgin\.(?:Default|New)\b")


CODE_PORT_RE = re.compile(r"""(?ix)(?: \.listen\(\s* | \bport\s*[=:]\s* | \bport\b[^\n]{0,30}?(?:\|\||\bor\b)\s*
                              | ListenAndServe(?:TLS)?\(\s*"[^":]*:
                              | ["'](?:127\.0\.0\.1|0\.0\.0\.0|localhost)?["']\s*,\s* ) ["']? (\d{4,5}) \b""")


def ports_in_code(rec):
    """Ports written in the main file, for programs that print nothing when they start."""
    text = _text_of(rec, rec["main"]) if rec.get("main") else ""
    return {int(p) for p in CODE_PORT_RE.findall(text) if 1024 <= int(p) < 65536}


def static_index(rec):
    """index.html of a plain website (no program to run), else None."""
    files = project_files(rec)
    index = next((p for p in ("index.html", "dist/index.html", "build/index.html", "public/index.html")
                  if p.replace("/", os.sep) in files), None)
    if not index or "package.json" in files and index == "index.html" and '"start"' in _text_of(rec, "package.json"):
        return None
    for name in runnable(files):
        if os.path.splitext(name)[1].lower() not in (".js", ".mjs", ".cjs", ".ts"):
            return None
        if index == "index.html" and re.search(r"require\(|createServer|\.listen\s*\(|process\.env|from ['\"](node:|http|express)",
                                                _text_of(rec, name)):
            return None
    return index.replace("/", os.sep)


def package_info(rec):
    """package.json of the project root, or {}."""
    try:
        meta = json.loads(_text_of(rec, "package.json") or "{}")
        return meta if isinstance(meta, dict) else {}
    except ValueError:
        return {}


def node_entry(rec, files):
    """What package.json says should run: a file, or "package.json" itself (npm start / npm run build)."""
    meta = package_info(rec)
    scripts = meta.get("scripts") if isinstance(meta.get("scripts"), dict) else {}
    start = str(scripts.get("start") or "").split()
    if len(start) == 2 and start[0] in ("node", "nodemon", "ts-node", "tsx") and os.path.normpath(start[1]) in files:
        return os.path.normpath(start[1])
    if start:
        return "package.json"
    main = meta.get("main")
    if isinstance(main, str) and os.path.normpath(main) in files:
        return os.path.normpath(main)
    packages = {**(meta.get("dependencies") or {}), **(meta.get("devDependencies") or {})}
    if "build" in scripts and set(packages) & set(SITE_TOOLS):
        return "package.json"
    return None


def procfile_entry(rec, files):
    lines = dict(line.split(":", 1) for line in _text_of(rec, "Procfile").splitlines() if ":" in line)
    for kind in ("worker", "bot", "web"):
        parts = lines.get(kind, "").split()
        if not parts:
            continue
        cand = None
        if parts[0].startswith("python") and "-m" in parts[1:-1]:
            module = parts[parts.index("-m") + 1].replace(".", os.sep)
            cand = next((c for c in (module + ".py", os.path.join(module, "__main__.py")) if c in files), None)
        elif parts[0].startswith(("python", "node")):
            cand = next((os.path.normpath(p) for p in parts[1:] if os.path.normpath(p) in files), None)
        elif parts[0] in ("gunicorn", "uvicorn"):
            target = next((p for p in parts[1:] if ":" in p and not p.startswith("-")), "")
            cand = target.split(":")[0].replace(".", os.sep) + ".py"
        if cand in files:
            return cand
    return None


def is_web(rec):
    if rec.get("runtime") == "site":
        return True
    if rec.get("runtime") == "npm":
        meta = package_info(rec)
        if set({**(meta.get("dependencies") or {}), **(meta.get("devDependencies") or {})}) & set(WEB_PACKAGES):
            return True
    if rec.get("main") and os.path.basename(rec["main"]) == "manage.py":
        return True
    if rec.get("runtime") in ("static", "php") and os.path.basename(rec["main"]).startswith("index."):
        return True
    names = runnable(project_files(rec))[:80]
    return any(SERVER_CODE.search(_text_of(rec, n)) for n in names if os.path.splitext(n)[1].lower() != ".sh")


def detect_main(rec):
    """The main file when it is clear, otherwise None (the user is then asked)."""
    index = static_index(rec)
    if index and "build" not in (package_info(rec).get("scripts") or {}):
        return index
    files = runnable(project_files(rec))
    if "manage.py" in files and "django" in _text_of(rec, "manage.py"):
        return "manage.py"
    found = procfile_entry(rec, files)
    if found:
        return found
    if os.path.isfile(os.path.join(project_of(rec), "package.json")):
        found = node_entry(rec, files)
        if found:
            return found
    if index:
        return index
    if len(files) == 1:
        return files[0]
    depth = min((f.count(os.sep) for f in files), default=0)
    top = [f for f in files if f.count(os.sep) == depth and os.path.basename(f) in PRIORITY]
    if len(top) == 1:
        return top[0]
    signs = {".py": r"run_polling\(|start_polling\(|infinity_polling\(|\.polling\(|client\.run\(|app\.run\(|run_until_disconnected\(|__name__\s*==",
             ".c": r"\bint\s+main\s*\(", ".cpp": r"\bint\s+main\s*\(", ".cc": r"\bint\s+main\s*\(",
             ".java": r"static\s+void\s+main\s*\(", ".rs": r"\bfn\s+main\s*\("}
    starters = [f for f in files if os.path.splitext(f)[1] in signs and re.search(signs[os.path.splitext(f)[1]], _text_of(rec, f))]
    return starters[0] if len(starters) == 1 else None


def import_upload(path, filename, rec):
    """Unpack an upload into a fresh project folder. Runs in a worker thread."""
    stage = os.path.join(folder_of(rec), "stage")
    shutil.rmtree(stage, ignore_errors=True)
    os.makedirs(stage)
    if filename.lower().endswith(".zip"):
        try:
            safe_extract(path, stage)
        except zipfile.BadZipFile:
            raise PremiumError("This is not a valid zip file.")
        except HostingError as e:
            raise PremiumError(str(e))
    else:
        shutil.copy(path, os.path.join(stage, os.path.basename(filename)))
    entries = [e for e in os.listdir(stage) if e != "__MACOSX"]
    source = os.path.join(stage, entries[0]) if len(entries) == 1 and os.path.isdir(os.path.join(stage, entries[0])) else stage
    os.makedirs(box_of(rec), exist_ok=True)
    shutil.rmtree(project_of(rec), ignore_errors=True)
    shutil.move(source, project_of(rec))
    shutil.rmtree(stage, ignore_errors=True)
    if not runnable(project_files(rec)) and not static_index(rec) and not package_info(rec).get("scripts"):
        raise PremiumError("No program file found. Supported: " + " ".join(sorted(RUNNERS)))


def merge_zip(path, rec):
    """Unpack a zip on top of the project; every target is checked so nothing lands outside."""
    stage = os.path.join(folder_of(rec), "stage")
    shutil.rmtree(stage, ignore_errors=True)
    try:
        try:
            safe_extract(path, stage)
        except zipfile.BadZipFile:
            raise PremiumError("This is not a valid zip file.")
        except HostingError as e:
            raise PremiumError(str(e))
        entries = [e for e in os.listdir(stage) if e != "__MACOSX"]
        source = stage
        if len(entries) == 1 and os.path.isdir(os.path.join(stage, entries[0])) and \
                not os.path.isdir(os.path.join(project_of(rec), entries[0])):
            source = os.path.join(stage, entries[0])
        count = 0
        for folder, _, files in os.walk(source):
            for f in files:
                item = os.path.join(folder, f)
                target = safe_path(rec, os.path.relpath(item, source))
                os.makedirs(os.path.dirname(target), exist_ok=True)
                shutil.move(item, target)
                count += 1
        return count
    finally:
        shutil.rmtree(stage, ignore_errors=True)
        if os.path.exists(path):
            os.remove(path)


# ------------------------------ code scan ------------------------------
RISKS = [
    (r"targs_code_data|\.targs_premium|/proc/(self|\d+|\{[^}]*\})/(environ|mem)|/data/data/com\.termux|/storage/emulated|/sdcard",
     "reads the hosting bot's data or the phone storage"),
    (r"stratum\+(tcp|ssl)://|xmrig|cryptonight|minerd\b", "crypto miner"),
    (r"/dev/tcp/|\bnc\b[^\n]*\s-e\s|os\.dup2\([^)]*fileno", "remote shell"),
    (r":\(\)\s*\{\s*:\|:&\s*\};:|while\s+(True|1)\s*:\s*os\.fork|\brm\s+-rf\s+(/|~|\$HOME)", "destroys files or floods the server"),
    (r"(exec|eval)\s*\(\s*(base64|zlib|marshal|codecs|bytes\.fromhex)|marshal\.loads", "hidden (encoded) code"),
    (r"(\.\./){2,}", "reaches outside its own folder"),
    (r"firebase-key|google-services\.json|serviceAccount.*\.json", "reads the hosting bot's secret files"),
]
RISK_RE = [(re.compile(pattern), reason) for pattern, reason in RISKS]


def scan_project(rec):
    """Simple warning signs for the admin. This is not an antivirus: clever malware can pass it."""
    found = []
    for name in project_files(rec)[:500]:
        path = os.path.join(project_of(rec), name)
        try:
            with open_inside(rec, path) as fh:
                data = fh.read(1_000_000)
        except (OSError, PremiumError):
            continue
        if data[:4] == b"\x7fELF" or data[:2] == b"MZ":
            found.append(f"{name}: ready-made binary program")
            continue
        if name.lower().endswith((".html", ".htm")) and re.search(rb"(?i)type\s*=\s*['\"]?password", data):
            found.append(f"{name}: has a password form (check it is not a fake login page)")
        if os.path.splitext(name)[1].lower() in RUNNERS and not name.endswith(".jar") or os.path.basename(name) == "package.json":
            text = data.decode("utf-8", "replace")
            found += [f"{name}: {reason}" for rx, reason in RISK_RE if rx.search(text)]
    return found[:12]


def needs_approval(rec):
    """Without a sandbox all user code is reviewed. With one, only code that shows warning signs."""
    if is_admin(rec["owner"]) or rec.get("approved"):
        return False
    return SANDBOX == "none" or bool(rec.get("flags"))


# ------------------------------ sandbox ------------------------------
def _sandbox_kind():
    want = os.getenv("PREMIUM_SANDBOX", "auto").lower()
    if want in ("auto", "bwrap") and shutil.which("bwrap"):
        try:
            if subprocess.run(["bwrap", "--ro-bind", "/", "/", "--unshare-pid", "--proc", "/proc", "true"],
                              capture_output=True, timeout=5).returncode == 0:
                return "bwrap"
        except (OSError, subprocess.TimeoutExpired):
            pass
    if want in ("auto", "docker") and database.DOCKER_AVAILABLE:
        return "docker"
    return "none"


SANDBOX = _sandbox_kind()
DOCKER_IMAGES = {"python": "python:3.12-slim", "node": "node:22-slim", "ts": "node:22-slim", "bash": "debian:stable-slim",
                 "php": "php:8-cli", "ruby": "ruby:3-slim", "go": "golang:1-alpine", "c": "gcc:14", "cpp": "gcc:14",
                  "java": "eclipse-temurin:21", "jar": "eclipse-temurin:21", "rust": "rust:1-slim", "perl": "perl:5-slim",
                  "npm": "node:22-slim", "site": "node:22-slim"}


def wrap(cmd, rec, env, cwd, name):
    """Make a command see only its own box folder (bwrap or Docker). Used for installs and runs."""
    folder = box_of(rec)
    if SANDBOX == "bwrap":
        out = ["bwrap", "--die-with-parent", "--unshare-pid", "--unshare-ipc", "--proc", "/proc", "--dev", "/dev",
               "--tmpfs", "/tmp"]
        for path in ("/usr", "/bin", "/sbin", "/lib", "/lib64", "/etc", "/opt", "/run/systemd/resolve",
                     sys.base_prefix, sys.prefix):
            out += ["--ro-bind-try", path, path]
        # hide the hosting bot's own folders, then expose only this bot
        for hidden in {database.BASE_DIR, database.DATA_DIR, database.PREMIUM_ROOT}:
            out += ["--tmpfs", hidden]
        return out + ["--bind", folder, folder, "--chdir", cwd, *cmd]
    if SANDBOX == "docker":
        tier = tier_of(rec["owner"])
        out = ["docker", "run", "--rm", "-i", "-t", "--name", name, "--cap-drop=ALL", "--security-opt=no-new-privileges",
               "-v", f"{folder}:{folder}", "-w", cwd]
        if tier["ram"]:
            out += [f"--memory={tier['ram']}m", f"--pids-limit={tier['procs']}", "--cpus=1"]
        if rec.get("slug"):
            out += ["-p", f"127.0.0.1:{port_of(rec)}:{port_of(rec)}"]
        for key in env:
            if key not in ("PATH", "PREFIX", "TMPDIR", "LD_LIBRARY_PATH", "LD_PRELOAD", "SHELL"):
                out += ["-e", key]
        if rec["runtime"] not in DOCKER_IMAGES:
            raise PremiumError(f"{rec['runtime']} is not supported in Docker mode. Set PREMIUM_SANDBOX=none or bwrap.")
        return out + [DOCKER_IMAGES[rec["runtime"]], *cmd]
    return cmd


def build_env(rec):
    home = os.path.join(box_of(rec), ".home")
    os.makedirs(home, exist_ok=True)
    env = child_env({"env": rec.get("env")}, home)
    for key in ("BOT_TOKEN", "TOKEN", "TELEGRAM_BOT_TOKEN", "ADMIN_ID", "ADMIN_IDS", "OWNER_ID"):
        if not (rec.get("env") or {}).get(key):
            env.pop(key, None)
    paths = [os.path.join(box_of(rec), ".deps", "python"), project_of(rec)]
    if rec.get("main"):
        paths.append(os.path.dirname(os.path.join(project_of(rec), rec["main"])))
    env.update(PYTHONPATH=os.pathsep.join(dict.fromkeys(paths)), FORCE_COLOR="0", NO_COLOR="1")
    if SANDBOX != "none":
        env.pop("PIP_CACHE_DIR", None)
    env.setdefault("PIP_BREAK_SYSTEM_PACKAGES", "1")
    port, host = str(port_of(rec)), web_host()
    env.update(PORT=port, HOST=host, FLASK_RUN_PORT=port, FLASK_RUN_HOST=host, UVICORN_PORT=port, UVICORN_HOST=host,
               STREAMLIT_SERVER_PORT=port, STREAMLIT_SERVER_HEADLESS="true", GRADIO_SERVER_PORT=port)
    if rec.get("slug"):
        env.update(PUBLIC_URL=public_url(rec["slug"]).rstrip("/"), BASE_PATH=base_path(rec["slug"]))
    return env


def interpreter(kind):
    if kind == "python":
        return "python" if SANDBOX == "docker" else sys.executable
    names = EXECUTABLES.get(kind, (kind,))
    if SANDBOX == "docker":
        return names[0]
    found = next((shutil.which(n) for n in names if shutil.which(n)), None)
    if not found:
        raise PremiumError(f"This server has no {names[0]}. Ask the admin to install it (Termux: {INSTALL_HINT[kind]}).")
    return found


def build_dir(rec):
    """Compiled output lives beside the project, so it is never mistaken for an uploaded binary."""
    path = os.path.join(box_of(rec), ".build")
    os.makedirs(path, exist_ok=True)
    return path


def run_dir(rec):
    """Where the program runs: the nearest folder above the main file that holds the project's settings."""
    root = os.path.normpath(project_of(rec))
    start = here = os.path.dirname(os.path.normpath(os.path.join(root, rec["main"])))
    markers = ("requirements.txt", "package.json", ".env", "Procfile", "composer.json", "go.mod", "Cargo.toml", "config.json")
    while here.startswith(root):
        if any(os.path.isfile(os.path.join(here, m)) for m in markers):
            return here
        here = os.path.dirname(here)
    return start


def java_class(rec, main):
    package = re.search(r"(?m)^\s*package\s+([\w.]+)\s*;", _text_of(rec, rec["main"]))
    name = os.path.splitext(os.path.basename(main))[0]
    return f"{package.group(1)}.{name}" if package else name


def run_command(rec):
    main = os.path.join(project_of(rec), rec["main"])
    kind = rec["runtime"]
    if kind in COMPILED:
        if kind == "rust" and os.path.isfile(os.path.join(run_dir(rec), "Cargo.toml")):
            return ["cargo" if SANDBOX == "docker" else shutil.which("cargo") or "cargo", "run", "--release"]
        return [os.path.join(build_dir(rec), "app")]
    exe = interpreter(kind)
    if kind == "npm":
        return [exe, "start"]
    if kind == "jar":
        return [exe, "-jar", main]
    if kind == "java":
        classes = os.path.join(build_dir(rec), "classes")
        return [exe, "-cp", classes, java_class(rec, main)] if os.path.isdir(classes) else [exe, main]
    if kind == "ts":
        here = os.path.dirname(main)
        while here.startswith(project_of(rec)):
            tsx = os.path.join(here, "node_modules", ".bin", "tsx")
            if os.path.isfile(tsx):
                return [tsx, main]
            here = os.path.dirname(here)
        return [exe, "--experimental-strip-types", main]
    if kind == "go":
        return [exe, "run", "."]
    if kind == "python":
        port, text = str(port_of(rec)), _text_of(rec, rec["main"])
        if os.path.basename(main) == "manage.py":
            return [exe, main, "runserver", f"{web_host()}:{port}", "--noreload"]
        if re.search(r"(?m)^\s*(import streamlit|from streamlit)", text):
            return [exe, "-m", "streamlit", "run", main, "--server.port", port, "--server.address", web_host(),
                    "--server.headless", "true", "--browser.gatherUsageStats", "false"]
        root = run_dir(rec)
        parts = os.path.splitext(os.path.relpath(main, root))[0].split(os.sep)
        packaged = len(parts) > 1 and all(os.path.isfile(os.path.join(root, *parts[:i], "__init__.py")) for i in range(1, len(parts)))
        if packaged and re.search(r"(?m)^\s*from \.", text):
            return [exe, "-m", ".".join(parts)]
    if kind == "php" and rec.get("slug") and os.path.basename(main) == "index.php":
        return [exe, "-S", f"{web_host()}:{port_of(rec)}", "-t", os.path.dirname(main)]
    framework, app_name = framework_without_run(rec)
    if framework:
        module = os.path.splitext(os.path.basename(main))[0]
        if framework == "flask":
            return [exe, "-m", "flask", "--app", f"{module}:{app_name}", "run", "--host", web_host(), "--port", str(port_of(rec))]
        return [exe, "-m", "uvicorn", f"{module}:{app_name}", "--host", web_host(), "--port", str(port_of(rec))]
    return [exe, main]


def web_host():
    return "0.0.0.0" if SANDBOX == "docker" else "127.0.0.1"


def framework_without_run(rec):
    """('flask'|'uvicorn', variable) for an app object that nothing starts, so the server starts it."""
    if rec["runtime"] != "python":
        return None, None
    text = _text_of(rec, rec["main"])
    found = re.search(r"(?m)^(\w+)\s*=\s*(Flask|FastAPI)\s*\(", text)
    if not found or re.search(r"\.run\s*\(|run_app\s*\(|serve\s*\(", text):
        return None, None
    return ("flask" if found.group(2) == "Flask" else "uvicorn"), found.group(1)


# ------------------------------ dependencies ------------------------------
def _manifest_dir(rec, name):
    main_dir = os.path.dirname(os.path.join(project_of(rec), rec["main"]))
    return main_dir if os.path.isfile(os.path.join(main_dir, name)) else project_of(rec)


def install_plan(rec):
    """List of (command, working folder) that installs what the project declares or imports."""
    kind, extra = rec["runtime"], rec.get("extra_pkgs", [])
    if kind == "python":
        where = _manifest_dir(rec, "requirements.txt")
        manifest = os.path.join(where, "requirements.txt")
        if os.path.lexists(manifest) and not inside(rec, manifest):
            raise PremiumError("requirements.txt points outside the project.")
        pkgs = parse_requirements(where)[0]
        framework = framework_without_run(rec)[0]
        django = os.path.basename(rec["main"]) == "manage.py"
        more = [*extra, *([framework] if framework else [])]
        if django and not any(p.lower().startswith("django") for p in pkgs):
            more.append("django")
        pkgs += [p for p in more if p not in pkgs]
        target = os.path.join(box_of(rec), ".deps", "python")
        steps = [([interpreter(kind), "-m", "pip", "install", "--no-input", "--disable-pip-version-check",
                   "--prefer-binary", "--upgrade", "--target", target, *pkgs], project_of(rec))] if pkgs else []
        if django:
            steps.append(([interpreter(kind), os.path.join(project_of(rec), rec["main"]), "migrate", "--noinput"], run_dir(rec), True))
        return steps
    steps = []
    here = os.path.dirname(os.path.join(project_of(rec), rec["main"]))
    if kind in ("c", "cpp"):
        ext = os.path.splitext(rec["main"])[1].lower()
        folder = os.path.dirname(rec["main"])
        others = [f for f in project_files(rec) if os.path.dirname(f) == folder and f.lower().endswith(ext) and f != rec["main"]
                  and not re.search(r"\bint\s+main\s*\(", _text_of(rec, f))]
        sources = [os.path.join(project_of(rec), f) for f in [rec["main"], *others]]
        steps.append(([interpreter(kind), "-O1", "-o", os.path.join(build_dir(rec), "app"), *sources, "-lm", "-pthread"], here))
    if kind == "rust":
        if not os.path.isfile(os.path.join(run_dir(rec), "Cargo.toml")):
            steps.append(([interpreter(kind), "-O", "-o", os.path.join(build_dir(rec), "app"),
                           os.path.join(project_of(rec), rec["main"])], here))
    if kind == "java":
        sources = [os.path.join(project_of(rec), f) for f in project_files(rec) if f.endswith(".java")]
        javac = "javac" if SANDBOX == "docker" else shutil.which("javac")
        if javac and (len(sources) > 1 or "package " in _text_of(rec, rec["main"])):
            steps.append(([javac, "-d", os.path.join(build_dir(rec), "classes"), *sources], here))
    if kind == "go":
        go = interpreter(kind)
        if not os.path.isfile(os.path.join(run_dir(rec), "go.mod")):
            steps.append(([go, "mod", "init", "app"], here, True))
        steps.append(([go, "mod", "tidy"], run_dir(rec), True))
    if kind in ("npm", "site"):
        npm = interpreter(kind)
        where = run_dir(rec)
        steps.append(([npm, "install", "--no-audit", "--no-fund"], where))
        if extra:
            steps.append(([npm, "install", "--no-audit", "--no-fund", *extra], where))
        meta = package_info(rec)
        if "build" in (meta.get("scripts") or {}):
            steps.append(([npm, "run", "build"], where, kind == "npm"))
    if kind in ("node", "ts"):
        where = _manifest_dir(rec, "package.json")
        npm = "npm" if SANDBOX == "docker" else shutil.which("npm")
        flags = ["--no-audit", "--no-fund"]
        if npm and os.path.isfile(os.path.join(where, "package.json")):
            steps.append(([npm, "install", *flags], where))
        if npm and extra:
            steps.append(([npm, "install", *flags, *extra], where))
        if npm and kind == "ts" and SANDBOX != "docker":
            steps.append(([npm, "install", *flags, "--no-save", "tsx"], where, True))
    if kind == "php" and os.path.isfile(os.path.join(project_of(rec), "composer.json")):
        composer = "composer" if SANDBOX == "docker" else shutil.which("composer")
        if composer:
            steps.append(([composer, "install", "--no-interaction"], project_of(rec)))
    return steps


def _fingerprint(steps, rec):
    parts = [json.dumps([s[0] for s in steps])]
    if rec["runtime"] in COMPILED + ("java", "site"):  # rebuild when any source file changes
        for name in project_files(rec)[:2000]:
            try:
                st = os.stat(os.path.join(project_of(rec), name))
                parts.append(f"{name}:{st.st_size}:{st.st_mtime_ns}")
            except OSError:
                pass
    for name in ("package.json", "composer.json", "requirements.txt"):
        path = os.path.join(_manifest_dir(rec, name), name)
        if os.path.isfile(path) and inside(rec, path):
            parts.append(_read(path))
    return "\n".join(parts)


def _install(rec, env):
    steps = install_plan(rec)
    stamp = os.path.join(folder_of(rec), ".installed")
    mark = _fingerprint(steps, rec)
    if os.path.isfile(stamp) and _read(stamp) == mark:
        return
    complete = True
    with open(log_of(rec), "a", encoding="utf-8") as logf:
        def run(cmd, cwd):
            logf.write("$ " + " ".join([os.path.basename(cmd[0]), *cmd[1:]])[:600] + "\n")
            logf.flush()
            full = wrap(cmd, rec, env, cwd, f"targs_install_{rec['id']}")
            if SANDBOX == "docker":
                full.remove("-t")
            try:
                return subprocess.run(full, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=logf, stderr=logf,
                                      timeout=900).returncode == 0
            except (subprocess.TimeoutExpired, OSError) as e:
                logf.write(f"{e}\n")
                return False

        for cmd, cwd, *optional in steps:
            if run(cmd, cwd) or optional and optional[0]:
                continue
            if "--target" in cmd:  # one library that cannot be built must not stop the whole project
                head = cmd[:cmd.index("--target") + 2]
                pkgs = cmd[len(head):]
                failed = install_each(head, pkgs, lambda c: run(c, cwd)) if len(pkgs) > 1 else pkgs
                if len(failed) < len(pkgs):
                    logf.write("[hosting] skipped (could not install): " + ", ".join(failed) + "\n")
                    complete = False
                    continue
            raise PremiumError("Build failed. See the log." if rec["runtime"] in COMPILED + ("java", "site")
                               else "Library installation failed.")
    if complete:
        with open(stamp, "w", encoding="utf-8") as fh:
            fh.write(mark)


def missing_dependency(rec, text):
    """Library named by a 'module not found' error that is not yet in the install list."""
    have = set(rec.get("extra_pkgs", []))
    if rec["runtime"] == "python":
        local = {os.path.splitext(os.path.basename(f))[0] for f in project_files(rec)} | {f.split(os.sep)[0] for f in project_files(rec)}
        for module in re.findall(r"ModuleNotFoundError: No module named '([A-Za-z0-9_]+)", text):
            pkg = IMPORT_TO_PKG.get(module, module.replace("_", "-").lower())
            if module == "google":  # "google" on its own is a different, useless package
                code = "".join(_text_of(rec, f) for f in runnable(project_files(rec))[:40])
                pkg = "google-genai" if "from google import genai" in code else "google-generativeai"
            if module not in local and pkg not in have:
                return pkg
    elif rec["runtime"] in ("node", "ts", "npm"):
        for name in re.findall(r"Cannot find (?:module|package) '([^']+)'", text):
            if name.startswith((".", "/", "node:")):
                continue
            pkg = "/".join(name.split("/")[:2 if name.startswith("@") else 1])
            if pkg not in have and pkg not in NODE_BUILTINS and re.fullmatch(r"(@[a-z0-9._-]+/)?[a-z0-9._-]+", pkg):
                return pkg
    return None


# ------------------------------ process session ------------------------------
class Session:
    def __init__(self, rec, proc, fd, app):
        self.id, self.proc, self.fd, self.app = rec["id"], proc, fd, app
        self.text = ""          # recent output of this run
        self.started = time.time()
        self.timer = None
        self.asked = None
        self.rewriting = False
        self.total = 0
        self.secrets = []
        self.window, self.written = time.time(), 0
        self.done = False
        self.port, self.ports, self.busy = None, set(), set()

    def on_output(self):
        try:
            data = os.read(self.fd, 4096)
        except BlockingIOError:
            return
        except OSError:
            data = b""
        if not data:
            self.app.create_task(finish(self.id))
            self.close_fd()
            return
        raw = data.decode("utf-8", "replace")
        tail = raw.replace("\r\n", "\n").rsplit("\n", 1)
        if len(tail) > 1 or "\r" in tail[-1]:  # a line rewritten with \r is a progress display
            self.rewriting = "\r" in tail[-1]
        chunk = ANSI_RE.sub("\n", raw).replace("\r\n", "\n")
        for secret in self.secrets:
            chunk = chunk.replace(secret, "******")
        self.text = (self.text + chunk)[-8000:]
        if len(self.ports) < 10:
            self.ports.update(int(p) for p in PORT_RE.findall(self.text[-len(chunk) - 40:]))
        self.total += len(chunk)
        now = time.time()
        if now - self.window > 10:
            self.window, self.written = now, 0
        self.written += len(chunk)
        rec = get_rec(self.id)
        if rec and self.written < 1_000_000:  # an output flood cannot fill the disk or slow the bot
            with open(log_of(rec), "a", encoding="utf-8") as fh:
                fh.write(chunk)
        if self.timer:
            self.timer.cancel()
        self.timer = asyncio.get_running_loop().call_later(1.5, self.check_prompt)

    def check_prompt(self):
        last = self.text.split("\n")[-1].rstrip(" ")
        if not last:
            lines = [x for x in self.text.split("\n") if x.strip()]
            last = lines[-1] if lines and PROMPT_RE.search(lines[-1]) else ""
        # progress bars and "Loading..." are not questions, unless they clearly ask for something
        progress = self.rewriting or last.endswith(("...", "…")) or PERCENT_RE.search(last)
        if last and (PROMPT_RE.search(last) or not progress) and (last, self.total) != self.asked:
            self.asked = (last, self.total)
            self.app.create_task(ask_input(self.app.bot, self.id, last))

    def write(self, text):
        if self.done or self.fd is None:
            raise PremiumError("The program is not running.")
        os.write(self.fd, text.encode() if isinstance(text, str) else text)

    def close_fd(self):
        if self.fd is not None:
            try:
                asyncio.get_running_loop().remove_reader(self.fd)
            except RuntimeError:
                pass
            try:
                os.close(self.fd)
            except OSError:
                pass
            self.fd = None

    def kill(self):
        self.done = True
        if self.timer:
            self.timer.cancel()
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(self.proc.pid, sig)
            except OSError:
                break
            try:
                self.proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                continue
        rec = get_rec(self.id)
        if rec:
            for pid in stray_processes(rec):
                try:
                    os.kill(pid, signal.SIGKILL)
                except OSError:
                    pass
        if SANDBOX == "docker":
            subprocess.run(["docker", "rm", "-f", f"targs_prem_{self.id}"], capture_output=True, timeout=30)


def working_folders():
    """(pid, working folder) of every process we may look at."""
    found = []
    for entry in os.listdir("/proc") if os.path.isdir("/proc") else []:
        if entry.isdigit() and int(entry) != os.getpid():
            try:
                found.append((int(entry), os.readlink(f"/proc/{entry}/cwd") + os.sep))
            except OSError:
                pass
    return found


def stray_processes(rec):
    """Processes still working inside this bot's folder."""
    root = os.path.realpath(box_of(rec)) + os.sep
    return [pid for pid, folder in working_folders() if folder.startswith(root)]


def _launch_project(cmd, cwd, env, disk_mb):
    """Start on a pseudo terminal, so input() and getpass() work as in a real terminal."""
    import pty, termios, fcntl, resource
    master, slave = pty.openpty()
    attrs = termios.tcgetattr(slave)
    attrs[3] &= ~termios.ECHO  # typed secrets never appear in the log
    termios.tcsetattr(slave, termios.TCSANOW, attrs)

    def prepare():
        os.setsid()
        fcntl.ioctl(0, termios.TIOCSCTTY, 0)
        os.nice(5)  # hosted programs never starve the hosting bot
        if disk_mb:
            limit = disk_mb * 1048576
            resource.setrlimit(resource.RLIMIT_FSIZE, (limit, limit))

    try:
        proc = subprocess.Popen(cmd, cwd=cwd, env=env, stdin=slave, stdout=slave, stderr=slave,
                                preexec_fn=prepare, close_fds=True)
    except OSError:
        os.close(master)
        raise
    finally:
        os.close(slave)
    os.set_blocking(master, False)
    return proc, master


def lock_of(bot_id):
    return _locks.setdefault(int(bot_id), asyncio.Lock())


def check_start(rec):
    uid, tier = rec["owner"], tier_of(rec["owner"])
    if not has_access(uid):
        raise PremiumError("Premium access was removed.")
    if not rec.get("main") or not os.path.isfile(os.path.join(project_of(rec), rec["main"])):
        raise PremiumError("Choose the main file first.")
    if not is_admin(uid):
        if coins(uid) <= 0:
            raise PremiumError("No Premium Coins left. Add coins to start.")
        if len([r for r in running_bots(uid) if r["id"] != rec["id"]]) >= tier["bots"]:
            raise PremiumError(f"Your {tier['name']} plan runs {tier['bots']} bot(s) at once. Stop one first.")
        if folder_mb(project_of(rec)) > tier["disk"]:
            raise PremiumError(f"Project is larger than your {tier['disk']} MB limit.")
        if needs_approval(rec):
            raise PremiumError("Waiting for admin approval.")


async def build_site(rec):
    """npm install + npm run build, then the output folder becomes a static website."""
    ensure_slug(rec)
    rec["status"] = "installing"
    save()
    try:
        env = build_env(rec)
        async with _install_gate:
            await asyncio.to_thread(_install, rec, env)
        base = os.path.dirname(rec["main"])
        index = next((p for d in ("dist", "build", "out") for p in [os.path.join(base, d, "index.html")]
                      if os.path.isfile(os.path.join(project_of(rec), p))), None)
        if not index:
            raise PremiumError("The build finished but made no dist/build/out index.html.")
    except Exception as e:
        rec["status"] = "crashed"
        save()
        with open(log_of(rec), "a", encoding="utf-8") as fh:
            fh.write(f"[hosting] {e}\n")
        raise e if isinstance(e, PremiumError) else PremiumError(str(e)[:300])
    rec.update(main=index, runtime="static", built="package.json" if not base else os.path.join(base, "package.json"))
    save()


async def start(app, bot_id):
    global _install_gate
    _install_gate = _install_gate or asyncio.Semaphore(2)  # protects the server from many installs at once
    async with lock_of(bot_id):
        rec = get_rec(bot_id)
        if not rec:
            raise PremiumError("Bot not found.")
        if bot_id in SESSIONS and SESSIONS[bot_id].proc.poll() is None:
            return rec
        check_start(rec)
        old = SESSIONS.pop(bot_id, None)
        if old:
            old.close_fd()
        if rec["runtime"] == "site":
            await build_site(rec)
        if rec["runtime"] == "static":
            ensure_slug(rec)
            rec.update(status="running", started_at=time.time(), billed_at=time.time())
            save()
            return rec
        if is_web(rec):
            ensure_slug(rec)
        rec["status"] = "installing"
        save()
        try:
            env = build_env(rec)
            async with _install_gate:
                await asyncio.to_thread(_install, rec, env)
            cwd = run_dir(rec)
            cmd = wrap(run_command(rec), rec, env, cwd, f"targs_prem_{bot_id}")
            tier = tier_of(rec["owner"])
            busy = await busy_ports()
            proc, fd = _launch_project(cmd, cwd, env, tier["disk"])
        except Exception as e:
            rec["status"] = "crashed"
            save()
            with open(log_of(rec), "a", encoding="utf-8") as fh:
                fh.write(f"[hosting] {e}\n")
            raise e if isinstance(e, PremiumError) else PremiumError(str(e)[:300])
        session = SESSIONS[bot_id] = Session(rec, proc, fd, app)
        session.busy = busy
        session.ports |= ports_in_code(rec)
        asyncio.get_running_loop().add_reader(fd, session.on_output)
        rec.update(status="running", started_at=time.time(), billed_at=time.time())
        save()
        return rec


async def stop(bot_id, status="stopped"):
    async with lock_of(bot_id):
        charge()
        session = SESSIONS.pop(bot_id, None)
        if session:
            await asyncio.to_thread(session.kill)
            session.close_fd()
        rec = get_rec(bot_id)
        if rec:
            rec["status"] = status
            if WAITING.get(rec["owner"]) == bot_id:
                WAITING.pop(rec["owner"])
            save()


async def explain(bot, rec, text):
    advice = diagnose(text, project_of(rec))
    if advice:
        await push(bot, rec["owner"], f"{pe('🩺')} <b>Bot #{rec['id']}</b>\n{html.escape(advice)}", controls(rec))


async def finish(bot_id):
    """The program ended by itself: install a missing library and restart, or report the result."""
    session = SESSIONS.get(bot_id)
    if not session or session.done:
        return
    session.done = True
    try:
        code = await asyncio.to_thread(session.proc.wait, 10)
    except subprocess.TimeoutExpired:
        await asyncio.to_thread(session.kill)
        code = -1
    charge()
    SESSIONS.pop(bot_id, None)
    session.close_fd()
    rec, app = get_rec(bot_id), session.app
    if not rec:
        return
    WAITING.pop(rec["owner"], None)
    rec["status"] = "finished" if code == 0 else "crashed"
    save()
    if code != 0:
        pkg = missing_dependency(rec, session.text)
        if pkg and len(rec.get("extra_pkgs", [])) < 25:
            rec["extra_pkgs"] = rec.get("extra_pkgs", []) + [pkg]
            save()
            await push(app.bot, rec["owner"], f"{pe('📦')} Bot #{bot_id}: installing missing library <code>{html.escape(pkg)}</code>...")
            await start_and_report(app, bot_id, rec["owner"])
            return
        now = time.time()
        rec["restarts"] = [t for t in rec.get("restarts", []) if now - t < 3600]
        if now - session.started > 120 and len(rec["restarts"]) < 3:  # it ran fine, then crashed
            rec["restarts"].append(now)
            save()
            await push(app.bot, rec["owner"], f"{pe('♻️')} Bot #{bot_id} crashed, restarting it.")
            await start_and_report(app, bot_id, rec["owner"])
            return
    if "dlopen failed" in session.text and "not accessible" in session.text:
        await push(app.bot, rec["owner"], f"{pe('⚠️')} Android blocks native libraries in this folder. "
                   "The admin should move the hosting bot into the Termux home folder.")
    title = "✅ Program finished" if code == 0 else f"❌ Program stopped with error (exit {code})"
    await send_console(app.bot, rec["owner"], rec, f"{title} - bot #{bot_id}", log_tail(rec, 2500))
    if code != 0:
        await explain(app.bot, rec, session.text)


def log_tail(rec, limit=3000):
    path = log_of(rec)
    if not os.path.isfile(path):
        return "(no output yet)"
    with open(path, "rb") as fh:
        fh.seek(max(0, os.path.getsize(path) - limit * 3))
        text = fh.read().decode("utf-8", "replace")
    for secret in (database.BOT_TOKEN,):
        text = text.replace(secret, "***") if secret else text
    return text[-limit:] or "(no output yet)"


# ------------------------------ messages ------------------------------
KEYS = {"enter": b"\r", "ctrlc": b"\x03", "up": b"\x1b[A", "down": b"\x1b[B", "space": b" "}


def controls(rec):
    i = rec["id"]
    static = rec.get("runtime") == "static"
    if rec["status"] in ("running", "installing") and static:
        rows = [[btn("⏹ Stop", f"pm_stop_{i}", "danger")]]
    elif rec["status"] in ("running", "installing"):
        rows = [[btn("⏹ Stop", f"pm_stop_{i}", "danger"), btn("♻ Restart", f"pm_restart_{i}", "primary")],
                [btn("⌨ Send Input", f"pm_input_{i}", "success"), btn("↩ Enter", f"pm_enter_{i}"), btn("⛔ Ctrl+C", f"pm_ctrlc_{i}")],
                [btn("⬆ Up", f"pm_up_{i}"), btn("⬇ Down", f"pm_down_{i}"), btn("␣ Space", f"pm_space_{i}")]]
    else:
        rows = [[btn("▶ Start", f"pm_start_{i}", "success")]]
    if rec.get("slug"):
        web = [(label, url) for label, url in links_of(rec["slug"]) if url.startswith("https://")]
        if web:
            top = [[InlineKeyboardButton("🌐 Open Website", url=web[0][1]), btn("🔗 All Links", f"pm_links_{i}", "primary")]]
            top += [[InlineKeyboardButton(f"↗ {label}", url=url) for label, url in web[at:at + 2]] for at in range(1, len(web), 2)]
            rows[:0] = top
    if not static:
        rows.append([btn("📺 Live View", f"pm_live_{i}"), btn("📄 Full Log", f"pm_log_{i}")])
    rows.append([btn("📁 Files", f"pm_files_{i}"), btn("⚙ Variables", f"pm_env_{i}")])
    rows.append([btn("🎯 Main File", f"pm_main_{i}"), btn("📊 Usage", f"pm_view_{i}"), btn("🗑 Delete", f"pm_del_{i}", "danger")])
    return InlineKeyboardMarkup(rows)


def console_html(title, text):
    """<pre> blocks have a one tap copy button in Telegram."""
    body = text[-3200:]
    while len(html.escape(body)) > 3600:
        body = body[200:]
    return f"<b>{html.escape(title)}</b>\n<pre>{html.escape(body)}</pre>"


async def send_console(bot, chat_id, rec, title, text):
    try:
        return await bot.send_message(chat_id, console_html(title, text), parse_mode=ParseMode.HTML,
                                      reply_markup=interface._strip_icons(controls(rec)))
    except TelegramError as e:
        log.warning("console send failed: %s", e)


async def ask_input(bot, bot_id, prompt):
    rec = get_rec(bot_id)
    if rec and rec["status"] == "running":
        WAITING[rec["owner"]] = bot_id
        await push(bot, rec["owner"], f"{pe('✏️')} <b>Bot #{bot_id} is waiting for input</b>\n<code>{html.escape(prompt[-300:])}</code>\n"
                   f"└── Just send your answer here. /cancel to ignore.", controls(rec))


async def live_view(bot, chat_id, bot_id, seconds=300, every=5):
    """One message that updates itself while the program runs."""
    rec = get_rec(bot_id)
    message = await send_console(bot, chat_id, rec, f"📺 Bot #{bot_id} - {rec['status']}", log_tail(rec, 1500))
    last = None
    for _ in range(int(seconds / every)):
        await asyncio.sleep(every)
        rec = get_rec(bot_id)
        if not rec or not message:
            return
        view = console_html(f"📺 Bot #{bot_id} - {rec['status']}", log_tail(rec, 1500))
        if view != last:
            last = view
            try:
                await bot.edit_message_text(view, chat_id=chat_id, message_id=message.message_id,
                                            parse_mode=ParseMode.HTML, reply_markup=interface._strip_icons(controls(rec)))
            except TelegramError as e:
                log.debug("live view: %s", e)
        if rec["status"] not in ("running", "installing"):
            return


def watch(app, chat_id, bot_id):
    old = LIVE.pop((chat_id, bot_id), None)
    if old:
        old.cancel()
    LIVE[(chat_id, bot_id)] = app.create_task(live_view(app.bot, chat_id, bot_id))


async def start_and_report(app, bot_id, chat_id):
    try:
        await start(app, bot_id)
    except PremiumError as e:
        rec = get_rec(bot_id)
        if rec:
            await send_console(app.bot, chat_id, rec, f"❌ {e}", log_tail(rec, 2500))
            await explain(app.bot, rec, log_tail(rec, 6000))
            if needs_approval(rec):
                await request_approval(app.bot, rec)
        return
    rec = get_rec(bot_id)
    if rec["runtime"] != "static":
        watch(app, chat_id, bot_id)
    app.create_task(announce(app.bot, chat_id, bot_id))


def link_text(rec):
    """Every address of a website, one branch each."""
    links = links_of(rec["slug"])
    out = ["🌐 <b>Your website links</b>"]
    for label, url in links:
        out.append(f"{label}\n<code>{html.escape(url)}</code>")
    if any("⚠️" in label for label, _ in links):
        out.append("⚠️ চিহ্নের লিংকে সার্ভিসটি আগে সতর্কতা পাতা দেখায়, সেখানে Enter/Continue চাপতে হয়")
    if link_gateway.token() and not link_gateway.permanent_url(rec["slug"]):
        out.append("⭐ স্থায়ী লিংক তৈরি হচ্ছে, হয়ে গেলে পাঠানো হবে")
    elif not link_gateway.token() and not (domain() or base_url()):
        if any("srv.us" in label for label, _ in links):
            out.append("⭐ srv.us-এর লিংকটি restart-এও একই থাকে, বাকিগুলো বদলায়")
        else:
            out.append("ℹ️ এই লিংকগুলো restart-এ বদলায়। স্থায়ী লিংক চালু করতে admin-কে বলুন")
    if not is_public():
        out.append("⚠️ শুধু একই Wi-Fi থেকে খুলবে, কোনো public লিংক এখনো চালু হয়নি")
    return "\n".join(out)


async def address_changed(bot):
    """A new public address means new links: send them to the owners of running websites."""
    for rec in list(store()["bots"].values()):
        if rec.get("slug") and rec["status"] == "running" and not link_gateway.permanent_url(rec["slug"]):
            await push(bot, rec["owner"], f"{pe('🔁')} Bot #{rec['id']} has a new address\n{link_text(rec)}", controls(rec))


async def permanent_ready(bot, slug):
    """Tell the owner once that the website has its permanent address."""
    for rec in list(store()["bots"].values()):
        if rec.get("slug") == slug:
            await push(bot, rec["owner"], f"{pe('⭐')} <b>Bot #{rec['id']}: স্থায়ী লিংক তৈরি</b>\n"
                       f"<code>{html.escape(link_gateway.permanent_url(slug))}/</code>\nপ্রথমবার খুলতে ১ মিনিট পর্যন্ত লাগতে পারে", controls(rec))


async def announce(bot, chat_id, bot_id, wait=90):
    """Send the link once the website really answers."""
    for _ in range(wait):
        rec, session = get_rec(bot_id), SESSIONS.get(bot_id)
        if not rec or rec["status"] != "running":
            return
        if rec["runtime"] == "static":
            break
        if not session:
            return
        if (rec.get("slug") or session.ports) and await find_port(rec, session):
            # a port opened by code that was not detected as a website: publish only reviewed projects
            if not rec.get("slug") and not (is_admin(rec["owner"]) or rec.get("approved")):
                return
            ensure_slug(rec)
            break
        await asyncio.sleep(1)
    else:
        rec = get_rec(bot_id)
        if rec and rec.get("slug"):
            await push(bot, chat_id, f"{pe('⚠️')} Bot #{bot_id} runs but no website answered yet. The app must listen on the "
                       "port in env PORT. Tap Developer Prompt in Premium Hosting.", controls(rec))
        return
    await push(bot, chat_id, f"{pe('✅')} Bot #{bot_id}\n{link_text(rec)}", controls(rec))


# ------------------------------ screens ------------------------------
def home_kb(uid):
    rows = []
    if has_access(uid):
        rows += [[btn("➕ Upload Project", "pm_new_0", "success"), btn("📂 My Premium Bots", "pm_list_0", "primary")],
                 [btn("📊 My Limits", "pm_limits_0"), btn("🔁 Change Plan", "pm_plans_0")]]
    rows.append([btn("📋 Developer Prompt", "pm_prompt_0", "primary")])
    rows.append([btn("💰 Price List", "pm_price_0"), btn("🔑 Redeem Code", "pm_redeem_0", "success")])
    if database.STARS_ENABLED:
        rows.append([btn(f"⭐ {n} 💎 = {n * database.PREMIUM_STARS_PER_COIN} Stars", f"pm_buy_{n}") for n in (1, 5)])
    rows.append([btn("💳 Buy with bKash/Nagad", "x_pay", "success"), btn("📘 How to use", "x_gd_premium")])
    if is_admin(uid):
        rows.append([btn("👑 Premium Admin", "pm_admin_0", "danger")])
    return InlineKeyboardMarkup(rows)


def summary(uid):
    tier = tier_of(uid)
    if is_admin(uid):
        return f"├── Plan: {tier['name']}\n└── No coin charge, no limits"
    left = seconds_left(uid)
    running = len(running_bots(uid))
    when = time.strftime("%d %b %H:%M", time.localtime(time.time() + left)) if running and left else "-"
    return (f"├── Plan: {tier['name']}\n├── Wallet: {coins(uid):.3f} 💎 (৳{coins(uid) * store()['tk_per_coin']:.2f})\n"
            f"├── Running: {running}/{tier['bots']}\n├── Time left: {fmt_time(left)}\n├── Stops at: {when}\n"
            f"└── Limits per bot: {tier['ram']} MB RAM, {tier['disk']} MB disk, {tier['procs']} processes")


async def home(message, uid):
    d = store()
    body = summary(uid) if has_access(uid) else "├── You do not have Premium access yet\n└── শুরু করতে কোড Redeem করুন বা Premium Coin কিনুন"
    await reply_bq(message, f"{pe('💎')} <b>{ff('PREMIUM HOSTING')}</b>\n├── 1 💎 = ৳{d['tk_per_coin']:g} = {d['hours_per_coin']:g} hours (Basic)\n"
                   f"├── Python, Node.js, TypeScript, PHP, Bash, Ruby, Go, C, C++, Java, Rust, Lua, Perl\n"
                   f"├── Websites and web apps get their own link\n{body}", reply_markup=home_kb(uid))


async def detail(message, rec):
    tier = tier_of(rec["owner"])
    session = SESSIONS.get(rec["id"])
    ram = f"{_memory_mb(session.proc.pid):.0f}" if session else "0"
    up = fmt_time(time.time() - rec["started_at"]) if session else "-"
    disk = await asyncio.to_thread(folder_mb, folder_of(rec))
    link = f"├── Link: <code>{html.escape(url_of(rec['slug']))}</code>\n" if rec.get("slug") else ""
    await reply_bq(message, f"{pe('🤖')} <b>{ff('PREMIUM BOT #' + str(rec['id']))}</b>\n{link}├── Name: {html.escape(rec['name'])}\n"
                   f"├── Status: {rec['status']}\n├── Main: {html.escape(rec.get('main') or 'not chosen')}\n├── Uptime: {up}\n"
                   f"├── RAM: {ram}/{tier['ram'] or '∞'} MB\n├── Disk: {disk:.1f}/{tier['disk'] or '∞'} MB\n"
                   + summary(rec["owner"]), reply_markup=controls(rec))


async def ask_main(message, context, rec):
    files = runnable(project_files(rec))[:60]
    if package_info(rec).get("scripts") and "package.json" not in files:
        files.insert(0, "package.json")
    context.user_data.update(state="await_pm_main", pm_bot=rec["id"], pm_choices=files)
    listing = "\n".join(f"├── {n}. {html.escape(f)}" for n, f in enumerate(files, 1))
    await reply_bq(message, f"{pe('🎯')} <b>Which file should run?</b>\n{listing}\n└── Send the number")


async def request_approval(bot, rec):
    warnings = html.escape("; ".join(rec.get("flags") or []) or "none found")
    for aid in database.ADMIN_IDS:
        await push(bot, aid, f"{pe('💎')} <b>Premium approval</b>\n├── Bot #{rec['id']} from <code>{rec['owner']}</code>\n"
                   f"├── Main: {html.escape(rec.get('main') or '?')}\n└── Warnings: {warnings}", InlineKeyboardMarkup([
                       [btn("✅ Approve", f"pm_approve_{rec['id']}", "success"), btn("❌ Reject", f"pm_reject_{rec['id']}", "danger")],
                       [btn("📦 Download", f"pm_zip_{rec['id']}")]]))


async def launch(message, context, rec, uid):
    """After upload or main file choice: start now, or send to the admin first when there is no sandbox."""
    ext = os.path.splitext(rec["main"])[1].lower()
    if os.path.basename(rec["main"]) == "package.json":
        rec["runtime"] = "npm" if (package_info(rec).get("scripts") or {}).get("start") else "site"
    else:
        rec["runtime"] = "static" if ext == ".html" else RUNNERS[ext]
    if is_web(rec):
        ensure_slug(rec)
    rec["flags"] = await asyncio.to_thread(scan_project, rec)
    save()
    if needs_approval(rec):
        await reply_bq(message, f"{pe('✅')} Bot #{rec['id']} saved. It starts after admin approval.")
        await request_approval(context.bot, rec)
        return
    what = "website" if rec["runtime"] == "static" else "bot"
    await reply_bq(message, f"{pe('🚀')} Starting {what} #{rec['id']} ({html.escape(rec['main'])}). Installing libraries if needed...")
    context.application.create_task(start_and_report(context.application, rec["id"], message.chat_id))


def code_changed(rec, uid):
    if rec.get("built"):  # build the website again from the new sources
        rec.update(main=rec.pop("built"), runtime="site")
    if not is_admin(uid):
        rec["approved"] = False
    save()


async def handle_upload(update, context):
    m, uid = update.message, update.effective_user.id
    state, doc = context.user_data.get("state"), update.message.document
    if not has_access(uid):
        context.user_data["state"] = None
        return
    if not doc:
        await reply_bq(m, f"{pe('⚠️')} Send it as a file (zip or program file), or /cancel")
        return
    if doc.file_size and doc.file_size > database.MAX_UPLOAD_MB * 1048576:
        await reply_bq(m, f"{pe('⚠️')} Telegram bots can receive up to {database.MAX_UPLOAD_MB} MB. Remove node_modules/venv and zip again.")
        return
    name = os.path.basename(doc.file_name or "main.py")
    if state == "await_pm_file":  # add or replace one file
        rec = get_rec(context.user_data.get("pm_bot"))
        if not rec or (rec["owner"] != uid and not is_admin(uid)):
            return
        temp = None
        try:
            handle, temp = tempfile.mkstemp(prefix=".incoming-", dir=folder_of(rec))  # one per upload
            os.close(handle)
            await (await context.bot.get_file(doc.file_id)).download_to_drive(temp)
            await stop(rec["id"])  # a running program cannot swap folders while we write
            if name.lower().endswith(".zip") and not m.caption:
                added = await asyncio.to_thread(merge_zip, temp, rec)
                code_changed(rec, uid)
                await reply_bq(m, f"{pe('✅')} Added {added} file(s) from the zip. Send more, or /cancel then Start.\n"
                               "└── To keep a zip as a file, send it with a caption (its path).")
                return
            path = safe_path(rec, m.caption or name)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            shutil.move(temp, path)
        except (PremiumError, TelegramError, OSError, RuntimeError, NotImplementedError) as e:
            await reply_bq(m, f"{pe('❌')} {html.escape(str(e)[:200])}")
            return
        finally:
            if temp and os.path.exists(temp):
                os.remove(temp)
        code_changed(rec, uid)
        await reply_bq(m, f"{pe('✅')} Saved {html.escape(m.caption or name)}. Send more files, or /cancel then Start.")
        return
    tier = tier_of(uid)
    if not is_admin(uid) and len(bots_of(uid)) >= tier["bots"] + 2:
        await reply_bq(m, f"{pe('⚠️')} Too many saved projects. Delete one first.")
        return
    rec = {"id": database.new_bot_id(), "owner": uid, "name": name[:60], "status": "stopped", "main": None,
           "runtime": None, "env": {}, "extra_pkgs": [], "approved": is_admin(uid), "created_at": time.time()}
    os.makedirs(folder_of(rec), exist_ok=True)
    incoming = os.path.join(folder_of(rec), "incoming")
    try:
        await (await context.bot.get_file(doc.file_id)).download_to_drive(incoming)
        await asyncio.to_thread(import_upload, incoming, name, rec)
    except (PremiumError, TelegramError, OSError, RuntimeError, NotImplementedError) as e:
        shutil.rmtree(folder_of(rec), ignore_errors=True)
        await reply_bq(m, f"{pe('❌')} {html.escape(str(e)[:300])}")
        return
    if os.path.exists(incoming):
        os.remove(incoming)
    store()["bots"][str(rec["id"])] = rec
    save()
    context.user_data["state"] = None
    rec["main"] = detect_main(rec)
    if not rec["main"]:
        await ask_main(m, context, rec)
        return
    await launch(m, context, rec, uid)


async def send_input(bot, bot_id, text):
    session = SESSIONS.get(bot_id)
    if not session:
        raise PremiumError("The program is not running.")
    if isinstance(text, str):
        value = text.rstrip("\r\n")
        # only the question being answered now decides whether the answer is secret
        asking = next((x for x in reversed(session.text[-500:].split("\n")) if x.strip()), "")
        if len(value) >= 4 and re.search(r"(?i)pass|otp|\bcode\b|token|secret|hash|\bpin\b", asking):
            session.secrets.append(value)
    session.write(text)


async def handle_text(update, context, text):
    """Premium text steps and program input. Returns True when the message was used."""
    m, uid = update.message, update.effective_user.id
    if text == LABEL:
        await home(m, uid)
        return True
    if text in interface.ALL_LABELS:
        return False
    state = context.user_data.get("state")
    if not state and uid in WAITING:
        state, context.user_data["pm_bot"] = "once", WAITING[uid]
    if not state or not (state.startswith("await_pm_") or state == "once"):
        return False
    rec = get_rec(context.user_data.get("pm_bot"))
    if rec and rec["owner"] != uid and not is_admin(uid):
        rec = None
    try:
        if state in ("once", "await_pm_input"):
            if not rec:
                raise PremiumError("Bot not found.")
            WAITING.pop(uid, None)
            await send_input(context.bot, rec["id"], text + "\r")
            try:
                await m.delete()  # it may be a password or OTP
            except TelegramError:
                pass
            await push(context.bot, m.chat_id, f"{pe('✅')} Sent to bot #{rec['id']}")
        elif state == "await_pm_redeem":
            balance = redeem(uid, text)
            context.user_data["state"] = None
            await reply_bq(m, f"{pe('✅')} <b>Code accepted</b>\n└── Wallet: {balance:.3f} 💎")
            await home(m, uid)
        elif state == "await_pm_upload":
            await reply_bq(m, f"{pe('📤')} Send your project as a file, or /cancel")
        elif state == "await_pm_main":
            choices = context.user_data.get("pm_choices", [])
            if not rec or not text.isdigit() or not 1 <= int(text) <= len(choices):
                raise PremiumError(f"Send a number from 1 to {len(choices)}.")
            rec["main"] = choices[int(text) - 1]
            context.user_data["state"] = None
            await stop(rec["id"])
            await launch(m, context, rec, uid)
        elif state == "await_pm_file":
            if not rec:
                raise PremiumError("Bot not found.")
            files = project_files(rec)
            word, _, arg = text.partition(" ")
            if word.lower() == "del":
                numbers = set()
                for part in arg.replace(",", " ").split():
                    first, dash, last = part.partition("-")
                    if not first.isdigit() or (dash and not last.isdigit()):
                        raise PremiumError("Use: del 2 5 7-10")
                    numbers.update(range(int(first), min(int(last or first), len(files)) + 1))
                numbers = sorted(n for n in numbers if 1 <= n <= len(files))
                if not numbers:
                    raise PremiumError("Use: del 2 5 7-10")
                await stop(rec["id"])
                for n in numbers:
                    os.remove(safe_path(rec, files[n - 1]))
                code_changed(rec, uid)
                await reply_bq(m, f"{pe('🗑')} Deleted {len(numbers)} file(s)")
            else:
                if not word.isdigit() or not 1 <= int(word) <= len(files):
                    raise PremiumError("Send a file number, 'del NUMBERS', or upload a file.")
                path = safe_path(rec, files[int(word) - 1])
                with open_inside(rec, path) as fh:
                    await interface.send_doc(context.bot, m.chat_id, fh, html.escape(files[int(word) - 1]), os.path.basename(path))
        elif state == "await_pm_env":
            if not rec:
                raise PremiumError("Bot not found.")
            env = dict(rec.get("env") or {})
            for line in text.splitlines():
                key, sep, value = line.partition("=")
                key = key.strip()
                if not sep or not ENV_KEY_RE.match(key) or key in ENV_BLOCKED:
                    raise PremiumError("Use KEY=value, one per line (capital letters).")
                if value.strip():
                    env[key] = value.strip()
                else:
                    env.pop(key, None)
            rec["env"] = env
            code_changed(rec, uid)
            context.user_data["state"] = None
            try:
                await m.delete()
            except TelegramError:
                pass
            if needs_approval(rec):
                await request_approval(context.bot, rec)
                note = "An admin must approve the change first. You will get the result here."
            else:
                note = "Press Restart to apply them."
            await push(context.bot, m.chat_id, f"{pe('✅')} <b>Variables saved</b>\n└── {note}", controls(rec))
        elif state.startswith("await_pm_admin_"):
            if not is_admin(uid):
                return False
            await admin_text(context, m, uid, state[len("await_pm_admin_"):], text.split())
            context.user_data["state"] = None
    except (PremiumError, ValueError, OSError) as e:
        await reply_bq(m, f"{pe('❌')} {html.escape(str(e)[:200])}\n└── Try again or /cancel")
    return True


async def admin_text(context, m, uid, action, parts):
    need = {"coins": 2, "revoke": 1, "code": 4, "web": 1, "price": 2}.get(action, 1)
    if len(parts) < need:
        raise ValueError(ADMIN_PROMPTS[action])
    if action == "coins":
        target, amount = int(parts[0]), float(parts[1])
        balance = add_premium_coins(target, amount)
        database.admin_log(uid, f"premium coins {target} {amount:g}")
        await reply_bq(m, f"{pe('✅')} {target} wallet: {balance:.3f} 💎")
        await push(context.bot, target, f"{pe('💎')} Premium wallet: {balance:.3f} 💎")
    elif action == "revoke":
        target = int(parts[0])
        for rec in bots_of(target):
            await stop(rec["id"])
        removed = store()["users"].pop(str(target), None)
        database.admin_log(uid, f"premium revoke {target}")
        await reply_bq(m, f"{pe('✅')} Access removed" if removed else f"{pe('ℹ️')} User had no access")
    elif action == "code":
        code = create_code(*parts)
        database.admin_log(uid, f"premium code {code}")
        await reply_bq(m, f"{pe('🔑')} Code: <code>{code}</code>\n└── {float(parts[1]):g} 💎, {parts[2]} use(s), {parts[3]} day(s)")
    elif action == "web":
        set_address(parts[0].lower(), parts[1] if len(parts) > 1 else "")
        database.admin_log(uid, f"web address {' '.join(parts)}")
        await reply_bq(m, f"{pe('✅')} New links look like:\n<code>{html.escape(url_of('targs-codex-xxxxxxxx'))}</code>\n└── Restart running web bots.")
    elif action == "price":
        tk, hours = float(parts[0]), float(parts[1])
        if tk <= 0 or hours <= 0:
            raise ValueError("both numbers must be positive")
        charge()
        store().update(tk_per_coin=tk, hours_per_coin=hours)
        save()
        await reply_bq(m, f"{pe('✅')} 1 💎 = ৳{tk:g} = {hours:g} hours")


ADMIN_PROMPTS = {"coins": "Send: user_id coins   (use a minus number to remove)", "revoke": "Send: user_id",
                 "code": "Send: CODE coins uses days   (CODE can be: auto)\nExample: auto 5 1 30",
                 "web": "Send one of:\nip 203.0.113.7   (no domain: https://IP/targs-codex-xxxxxxxx/)\ndomain yourdomain.com   (link: https://targs-codex-xxxxxxxx.yourdomain.com)\n"
                        "url https://host.yourdomain.com   (link: https://host.../targs-codex-xxxxxxxx/)\noff",
                 "price": "Send: taka_per_coin hours_per_coin\nExample: 10 24"}


async def on_callback(update, context, data):
    q = update.callback_query
    uid, message = q.from_user.id, q.message
    _, action, raw = data.split("_", 2)
    number = int(raw)
    if action == "price":
        await reply_bq(message, f"{pe('💰')} <b>{ff('PRICE LIST')}</b> (1 running bot)\n" + "\n".join(
            f"<b>{t['name']}</b>: {t['bots']} bot(s), {t['ram']} MB, {t['disk']} MB disk\n{price_table(k)}"
            for k, t in TIERS.items() if k != "admin") + "\n└── Coins are taken only while a bot runs")
    elif action == "prompt":
        await reply_bq(message, f"{pe('📋')} <b>Developer Prompt</b>\n└── Copy it, give it to your developer or AI with your "
                       "project, then upload the finished ZIP here.")
        for start_at in range(0, len(DEVELOPER_PROMPT), 3400):  # a code block copies with one tap
            await context.bot.send_message(message.chat_id, f"<pre>{html.escape(DEVELOPER_PROMPT[start_at:start_at + 3400])}</pre>",
                                           parse_mode=ParseMode.HTML)
        with io.BytesIO(DEVELOPER_PROMPT.encode()) as fh:
            await interface.send_doc(context.bot, message.chat_id, fh, "The whole prompt in one file", "developer_prompt.txt")
    elif action == "redeem":
        context.user_data["state"] = "await_pm_redeem"
        await reply_bq(message, f"{pe('🔑')} Send your Premium code")
    elif action == "buy":
        if database.STARS_ENABLED and number in (1, 5):
            await context.bot.send_invoice(chat_id=message.chat_id, title=f"{number} Premium Coin(s)",
                                           description="Premium Hosting running time", payload=f"pcoins:{number}",
                                           provider_token="", currency="XTR",
                                           prices=[_price(f"{number} coin", number * database.PREMIUM_STARS_PER_COIN)])
    elif action in ("admin", "acoins", "arevoke", "acode", "aprice", "aweb", "acodes", "ausers", "abots", "astopall"):
        if not is_admin(uid):
            await q.answer("Admin only", show_alert=True)
            return
        await admin_callback(context, message, action)
    elif not has_access(uid):
        await q.answer("You need Premium access first", show_alert=True)
    elif action == "new":
        context.user_data["state"] = "await_pm_upload"
        await reply_bq(message, f"{pe('📤')} Send a .zip project or one program file (max {database.MAX_UPLOAD_MB} MB)")
    elif action == "list":
        mine = bots_of(uid)
        rows = [[btn(f"#{r['id']} {r['name'][:24]} [{r['status']}]", f"pm_view_{r['id']}")] for r in mine[-40:]]
        await reply_bq(message, f"{pe('📂')} {len(mine)} premium bot(s)",
                       reply_markup=InlineKeyboardMarkup(rows) if rows else home_kb(uid))
    elif action == "limits":
        await reply_bq(message, f"{pe('📊')} <b>{ff('MY LIMITS')}</b>\n{summary(uid)}", reply_markup=home_kb(uid))
    elif action == "plans":
        rows = [[btn(f"{t['name']}: {t['bots']} bot, {t['ram']} MB, x{t['rate']} coin", f"pm_tier_{n}", "primary")]
                for n, (k, t) in enumerate(TIERS.items()) if k != "admin"]
        await reply_bq(message, f"{pe('🔁')} Choose a plan. Stop your bots before changing.", reply_markup=InlineKeyboardMarkup(rows))
    elif action == "tier":
        if is_admin(uid) or running_bots(uid):
            await q.answer("Stop your running bots first" if running_bots(uid) else "Admins have no limits", show_alert=True)
            return
        account(uid)["tier"] = list(TIERS)[min(number, 2)]
        save()
        await home(message, uid)
    else:
        await bot_action(context, q, uid, action, number)


def _price(label, amount):
    from telegram import LabeledPrice
    return LabeledPrice(label, amount)


async def admin_callback(context, message, action):
    d = store()
    if action == "admin":
        rows = [[btn("➕ Coins", "pm_acoins_0", "success"), btn("🚫 Revoke", "pm_arevoke_0", "danger")],
                [btn("🔑 Create Code", "pm_acode_0", "primary"), btn("📃 Codes", "pm_acodes_0")],
                [btn("👥 Users", "pm_ausers_0"), btn("🤖 All Bots", "pm_abots_0", "primary")],
                [btn("💰 Set Price", "pm_aprice_0"), btn("⏹ Stop All", "pm_astopall_0", "danger")],
                [btn("🌐 Web Address", "pm_aweb_0", "primary")]]
        await reply_bq(message, f"{pe('👑')} <b>{ff('PREMIUM ADMIN')}</b>\n├── Users: {len(d['users'])}\n"
                       f"├── Bots: {len(d['bots'])}, running: {sum(r['status'] == 'running' for r in d['bots'].values())}\n└── Sandbox: {SANDBOX}",
                       reply_markup=InlineKeyboardMarkup(rows))
    elif action == "acodes":
        lines = [f"├── <code>{c}</code> {v['coins']:g} 💎, {v['uses']} left" for c, v in list(d["codes"].items())[-40:]]
        await reply_bq(message, "\n".join(lines) or "No codes yet")
    elif action == "ausers":
        lines = [f"├── <code>{u}</code> {a['coins']:.3f} 💎 {a['tier']}" for u, a in list(d["users"].items())[-60:]]
        await reply_bq(message, "\n".join(lines) or "No premium users yet")
    elif action == "abots":
        rows = [[btn(f"#{r['id']} user {r['owner']} [{r['status']}]", f"pm_view_{r['id']}")] for r in list(d["bots"].values())[-60:]]
        await reply_bq(message, f"{len(d['bots'])} premium bot(s)", reply_markup=InlineKeyboardMarkup(rows) if rows else None)
    elif action == "astopall":
        for rec in list(d["bots"].values()):
            if rec["status"] in ("running", "installing"):
                await stop(rec["id"])
        await reply_bq(message, f"{pe('⏹')} All premium bots stopped")
    else:
        context.user_data["state"] = "await_pm_admin_" + action[1:]
        extra = f"\n└── Now: {html.escape(web_status())}" if action == "aweb" else ""
        await reply_bq(message, f"{pe('✏️')} {ADMIN_PROMPTS[action[1:]]}{extra}")


async def bot_action(context, q, uid, action, bot_id):
    message, app = q.message, context.application
    rec = get_rec(bot_id)
    if not rec or (rec["owner"] != uid and not is_admin(uid)):
        await q.answer("Not found", show_alert=True)
        return
    try:
        if action == "view":
            await detail(message, rec)
        elif action == "links":
            if rec.get("slug"):
                await push(context.bot, message.chat_id, link_text(rec), controls(rec))
            else:
                await q.answer("This project has no website", show_alert=True)
        elif action in ("start", "restart"):
            if not rec.get("main"):
                await ask_main(message, context, rec)
                return
            if needs_approval(rec):
                await launch(message, context, rec, uid)  # asks the admin again
                return
            if not is_admin(rec["owner"]) and not rec.get("approved"):
                rec["flags"] = await asyncio.to_thread(scan_project, rec)
                if needs_approval(rec):
                    await launch(message, context, rec, uid)
                    return
            check_start(rec)
            await q.answer("Starting...")
            if action == "restart":
                await stop(bot_id)
            rec["restarts"] = []
            app.create_task(start_and_report(app, bot_id, message.chat_id))
        elif action == "stop":
            await q.answer("Stopping...")
            await stop(bot_id)
            await detail(message, rec)
        elif action in KEYS:
            await send_input(context.bot, bot_id, KEYS[action])
            await q.answer("Sent")
        elif action == "input":
            context.user_data.update(state="await_pm_input", pm_bot=bot_id)
            await reply_bq(message, f"{pe('⌨️')} Everything you send now goes to bot #{bot_id}. /cancel to finish.")
        elif action == "live":
            watch(app, message.chat_id, bot_id)
        elif action == "log":
            if not os.path.isfile(log_of(rec)) or not os.path.getsize(log_of(rec)):
                await q.answer("No output yet", show_alert=True)
                return
            await send_console(context.bot, message.chat_id, rec, f"📜 Bot #{bot_id}", log_tail(rec, 3000))
            with open(log_of(rec), "rb") as fh:
                await interface.send_doc(context.bot, message.chat_id, fh, f"Full log of bot #{bot_id}", f"bot_{bot_id}_log.txt")
        elif action == "files":
            files = project_files(rec)
            context.user_data.update(state="await_pm_file", pm_bot=bot_id)
            listing = "\n".join(f"├── {n}. {html.escape(f)}" for n, f in enumerate(files[:200], 1))
            await reply_bq(message, f"{pe('📁')} <b>Files of bot #{bot_id}</b> ({len(files)})\n{listing}\n"
                           "├── Send a number to download it\n├── Send <code>del 2 5 7-10</code> to delete\n"
                           "├── Upload a file to add or replace (caption = path)\n└── Upload a ZIP without caption to unpack it into the project",
                           reply_markup=InlineKeyboardMarkup([[btn("📦 Download Project", f"pm_zip_{bot_id}", "primary")]]))
        elif action == "zip":
            target = os.path.join(folder_of(rec), "export.zip")

            def pack():
                with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
                    for f in project_files(rec):
                        try:
                            with open_inside(rec, os.path.join(project_of(rec), f)) as src:
                                z.writestr(f, src.read())
                        except (OSError, PremiumError):
                            continue

            await asyncio.to_thread(pack)
            with open(target, "rb") as fh:
                await interface.send_doc(context.bot, message.chat_id, fh, f"Project of bot #{bot_id}", f"bot_{bot_id}.zip")
            os.remove(target)
        elif action == "main":
            await ask_main(message, context, rec)
        elif action == "env":
            context.user_data.update(state="await_pm_env", pm_bot=bot_id)
            await reply_bq(message, f"{pe('⚙️')} Send KEY=value lines (example: BOT_TOKEN=...). Empty value removes.\n"
                           f"└── Now set: {html.escape(', '.join(rec.get('env') or {}) or 'none')}")
        elif action == "del":
            await reply_bq(message, f"{pe('⚠️')} Delete bot #{bot_id} and all its files?",
                           reply_markup=interface.confirm_kb(f"pm_delyes_{bot_id}", f"pm_view_{bot_id}"))
        elif action in ("delyes", "reject"):
            if action == "reject" and not is_admin(uid):
                return
            await stop(bot_id)
            store()["bots"].pop(str(bot_id), None)
            save()
            await asyncio.to_thread(shutil.rmtree, folder_of(rec), True)
            await reply_bq(message, f"{pe('🗑')} Bot #{bot_id} deleted")
            if action == "reject":
                await push(context.bot, rec["owner"], f"{pe('❌')} Premium bot #{bot_id} was rejected")
        elif action == "approve":
            if not is_admin(uid):
                return
            rec["approved"] = True
            database.admin_log(uid, f"premium approve #{bot_id}")
            await reply_bq(message, f"{pe('✅')} Bot #{bot_id} approved")
            await stop(bot_id)  # an older version may still be running
            app.create_task(start_and_report(app, bot_id, rec["owner"]))
    except PremiumError as e:
        await q.answer(str(e)[:190], show_alert=True)


# ------------------------------ jobs and lifecycle ------------------------------
async def tick_job(context):
    empty = charge()
    for uid in empty:
        for rec in running_bots(uid):
            await stop(rec["id"])
        await push(context.bot, uid, f"{pe('⏰')} Premium Coins are finished. Your premium bots were stopped.")
    usage = proc_table({s.proc.pid for s in SESSIONS.values()})
    folders = working_folders() if SESSIONS else []
    for bot_id, session in list(SESSIONS.items()):
        rec = get_rec(bot_id)
        if not rec or session.done:
            continue
        if session.proc.poll() is not None:
            context.application.create_task(finish(bot_id))
            continue
        tier = tier_of(rec["owner"])
        reason = None
        count, ram = usage.get(session.proc.pid, (0, 0))
        root = os.path.realpath(box_of(rec)) + os.sep
        if tier["procs"] and max(count, sum(f.startswith(root) for _, f in folders)) > tier["procs"]:
            reason = f"more than {tier['procs']} processes"
        elif tier["ram"] and ram > tier["ram"]:
            reason = f"RAM limit {tier['ram']} MB"
        elif tier["disk"] and time.time() - rec.get("disk_checked", 0) > 60:
            rec["disk_checked"] = time.time()
            if await asyncio.to_thread(folder_mb, folder_of(rec)) > tier["disk"] * 2:  # includes libraries
                reason = "disk limit"
        if reason:
            await stop(bot_id, "crashed")
            await push(context.bot, rec["owner"], f"{pe('⚠️')} Bot #{bot_id} stopped: {reason}")
        path = log_of(rec)
        if os.path.isfile(path) and os.path.getsize(path) > database.HOST_LOG_MAX_MB * 1048576:
            with open(path, "rb+") as fh:
                fh.seek(-262144, os.SEEK_END)
                keep = fh.read()
                fh.seek(0)
                fh.write(keep)
                fh.truncate()
    for uid in {r["owner"] for r in store()["bots"].values() if r["status"] == "running"}:
        left, acc = seconds_left(uid), account(uid) if not is_admin(uid) else None
        if acc is not None and left is not None and left < 3600 and not acc.get("warned"):
            acc["warned"] = True
            await push(context.bot, uid, f"{pe('⚠️')} Premium time ends in {fmt_time(left)}. Add coins to keep bots running.")
        elif acc is not None and left and left > 7200:
            acc["warned"] = False
    if any(r["status"] == "running" for r in store()["bots"].values()):
        save()


async def relaunch(app):
    await wait_address()
    for rec in list(store()["bots"].values()):
        if rec["status"] in ("running", "installing"):
            rec["status"] = "stopped"
            save()
            await start_and_report(app, rec["id"], rec["owner"])


def shutdown():
    """Status stays 'running', so the programs start again with the hosting bot."""
    charge()
    for session in list(SESSIONS.values()):
        session.kill()
    SESSIONS.clear()
    save()
