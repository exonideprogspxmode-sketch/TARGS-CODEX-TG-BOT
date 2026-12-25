"""TARGS CODE v10 - hosting engine + hosting screens (merged hosting.py + hosting_handlers.py)."""
import os, re, ast, sys, json, html, time, shutil, signal, asyncio, logging, zipfile, subprocess
import urllib.error, urllib.parse, urllib.request
from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import TelegramError
import core
from core import DB
import ui
from ui import pe, ff, btn, reply_bq, push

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
    return os.path.join(core.HOSTING_ROOT, str(bot_id))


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
        if sum(i.file_size for i in infos) > core.MAX_UPLOAD_MB * 6 * 1024 * 1024:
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
            if name and (core.HOST_ALLOW_ANY_PKG or name in core.HOST_PIP_ALLOWLIST):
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
    env.setdefault("PIP_CACHE_DIR", os.path.join(core.HOST_ENV_ROOT, "pip_cache"))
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
    return os.path.join(core.HOST_ENV_ROOT, str(bot_id))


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
        create = [sys.executable, "-m", "venv"] + (["--system-site-packages"] if core.IS_TERMUX else []) + [venv]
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
    cmd = ["docker", "run", "-d", "--name", name, f"--memory={core.HOST_MEMORY_MB}m",
           f"--pids-limit={core.HOST_MAX_PROCESSES}", "--cpus=1", "--cap-drop=ALL",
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
        rec = core.get_bot(bot_id)
        if not rec:
            raise HostingError("bot not found")
        if rec["status"] == "pending_review":
            raise HostingError("still waiting for admin approval")
        if rec["status"] == "running" and await asyncio.to_thread(is_alive, rec):
            return rec
        if running_count() >= core.HOST_MAX_CONCURRENT_BOTS:
            raise HostingError("hosting is at full capacity, try again later")
        if not os.path.isfile(os.path.join(rec.get("root", ""), rec.get("main_file", ""))):
            raise HostingError("source files are missing, use Update Code to upload again")
        await asyncio.to_thread(_kill, rec)
        rec.update(status="starting", pid=None, container=None, log_path=log_file(bot_id))
        core.save_bot(rec)
        os.makedirs(bot_dir(bot_id), exist_ok=True)
        env = child_env(rec, rec["root"])
        inside_root = os.pathsep.join(dict.fromkeys([rec["root"], os.path.dirname(os.path.join(rec["root"], rec["main_file"]))]))
        try:
            for _ in range(6):
                offset = os.path.getsize(log_file(bot_id)) if os.path.isfile(log_file(bot_id)) else 0
                if core.DOCKER_AVAILABLE:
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
            core.save_bot(rec)
            with open(log_file(bot_id), "a", encoding="utf-8") as fh:
                fh.write(f"[hosting] start failed: {e}\n")
            raise e if isinstance(e, HostingError) else HostingError(str(e)[:400])
        rec.update(status="running", started_at=time.time())
        core.save_bot(rec)
        return rec


async def stop_bot(bot_id, status="stopped"):
    async with _lock(bot_id):
        rec = core.get_bot(bot_id)
        if not rec:
            return None
        await asyncio.to_thread(_kill, rec)
        rec.update(status=status, pid=None, container=None)
        core.save_bot(rec)
        return rec


async def delete_bot(bot_id):
    await stop_bot(bot_id)
    core.delete_bot_record(bot_id)
    await asyncio.to_thread(shutil.rmtree, bot_dir(bot_id), True)
    await asyncio.to_thread(shutil.rmtree, env_dir(bot_id), True)


def shutdown_all():
    """Stop child processes on exit. Status stays 'running' so they relaunch on next start."""
    for bot_id in list(PROCS):
        rec = core.get_bot(bot_id)
        if rec:
            _kill(rec)


def tail_log(bot_id, chars=3000):
    path = log_file(bot_id)
    if os.path.islink(path) or not os.path.isfile(path):
        return "(no log yet)"
    with open(path, "rb") as fh:
        fh.seek(max(0, os.path.getsize(path) - chars * 2))
        text = fh.read().decode("utf-8", errors="ignore")
    rec = core.get_bot(bot_id) or {}
    for secret in (rec.get("bot_token"), core.BOT_TOKEN):
        if secret:
            text = text.replace(secret, "***TOKEN***")
    return text[-chars:] or "(empty)"


def _trim_log(bot_id):
    path = log_file(bot_id)
    if not os.path.islink(path) and os.path.isfile(path) and os.path.getsize(path) > core.HOST_LOG_MAX_MB * 1024 * 1024:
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
        if rec.get("status") != "running" or rec["owner"] in core.ADMIN_IDS:
            continue
        before = core.hosting_seconds_of(rec["owner"])
        left = core.add_hosting_seconds(rec["owner"], -core.BILLING_TICK_SECONDS)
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
        if rec.get("pid") and not rec.get("container") and usage.get(rec["pid"], [0, 0])[1] > core.HOST_MEMORY_MB:
            await stop_bot(rec["id"], "crashed")
            await push(context.bot, rec["owner"], f"{pe('⚠️')} Bot #{rec['id']} used more than {core.HOST_MEMORY_MB} MB and was stopped.")
            continue
        if await asyncio.to_thread(is_alive, rec):
            continue
        now = time.time()
        recent = [t for t in rec.get("restarts", []) if now - t < 3600]
        rec["restarts"] = recent + [now]
        rec["status"] = "crashed"
        core.save_bot(rec)
        if len(recent) < core.HOST_AUTO_RESTARTS:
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
        core.save_bot(rec)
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
    if token.split(":")[0] == core.BOT_TOKEN.split(":")[0]:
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
    if pending and not core.get_bot(pending["id"]):
        shutil.rmtree(bot_dir(pending["id"]), ignore_errors=True)
    for key in ("pending_bot_token", "pending_bot_info", "host_target"):
        context.user_data.pop(key, None)


async def hosting_menu(message, uid, is_admin_user):
    note = "" if core.had_trial(uid) else f"\n├── {pe('🎁')} First approved bot gets {core.FREE_TRIAL_HOURS}h free"
    slots = "∞" if is_admin_user else core.FREE_MAX_SLOTS
    await reply_bq(message, f"{pe('🖥')} <b>{ff('TG BOT HOSTING')}</b>\n├── Wallet: {fmt_hms(core.hosting_seconds_of(uid))}\n"
                   f"├── Slots used: {core.active_slot_count(uid)}/{slots}{note}\n└── Python bots (.zip or .py)",
                   reply_markup=ui.kb(ui.HOSTING_MENU))


async def start_add_bot(message, context, uid, is_admin_user):
    if not is_admin_user and core.active_slot_count(uid) >= core.FREE_MAX_SLOTS:
        await reply_bq(message, f"{pe('⚠️')} Slot limit reached ({core.FREE_MAX_SLOTS}). Delete a bot first.")
        return
    clear_flow(context)
    context.user_data["state"] = "await_bot_token"
    await reply_bq(message, f"{pe('🤖')} <b>{ff('ADD BOT - STEP 1/3')}</b>\n├── Send the bot TOKEN from @BotFather\n└── /cancel to stop")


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
                   f"└── Now upload a .zip or .py file (max {core.MAX_UPLOAD_MB} MB)")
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
        core.save_bot(rec)
        clear_flow(context)
        await reply_bq(m, f"{pe('✅')} <b>{ff('BOT REGISTERED')}</b>\n├── ID: #{rec['id']}\n└── Waiting for admin approval",
                       reply_markup=ui.kb(ui.HOSTING_MENU))
        await notify_review(context.bot, rec)
        return True
    if state == "await_bot_env":
        rec = core.get_bot(context.user_data.get("host_target"))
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
        core.save_bot(rec)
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
    if doc.file_size and doc.file_size > core.MAX_UPLOAD_MB * 1024 * 1024:
        await reply_bq(m, f"{pe('⚠️')} File too large, max {core.MAX_UPLOAD_MB} MB")
        return
    old = None
    if updating:
        old = core.get_bot(context.user_data.get("host_target"))
        if not old or (old["owner"] != uid and uid not in core.ADMIN_IDS):
            context.user_data["state"] = None
            return
        bot_id = old["id"]
    else:
        if not context.user_data.get("pending_bot_token"):
            context.user_data["state"] = None
            await reply_bq(m, f"{pe('⚠️')} Session expired, start Add Bot again")
            return
        bot_id = core.new_bot_id()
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
        core.save_bot(old)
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
    for aid in core.ADMIN_IDS:
        await push(bot, aid, _review_text(rec), _review_kb(rec["id"]))


async def my_bots(message, uid):
    mine = core.user_bots(uid)
    if not mine:
        await reply_bq(message, f"{pe('📂')} No hosted bots yet. Tap Add Bot.", reply_markup=ui.kb(ui.HOSTING_MENU))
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
                   f"├── Mode: {'Docker' if core.DOCKER_AVAILABLE else 'isolated venv'}\n"
                   f"└── Wallet: {fmt_hms(core.hosting_seconds_of(rec['owner']))}", reply_markup=InlineKeyboardMarkup(rows))


async def handle_hosting_callback(update, context, data, uid, is_admin_user):
    q = update.callback_query
    action, _, raw = data[len("host_"):].rpartition("_")
    rec = core.get_bot(raw) if raw.isdigit() else None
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
        if rec["owner"] not in core.ADMIN_IDS and core.hosting_seconds_of(rec["owner"]) <= 0:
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
        await bot_detail(q.message, core.get_bot(i))
    elif action == "stop":
        await q.answer("Stopping...")
        await stop_bot(i)
        await bot_detail(q.message, core.get_bot(i))
    elif action == "delete":
        await reply_bq(q.message, f"{pe('⚠️')} Delete bot #{i} and all its files?",
                       reply_markup=ui.confirm_kb(f"host_delyes_{i}", f"host_view_{i}"))
    elif action == "delyes":
        await q.answer("Deleting...")
        await delete_bot(i)
        await reply_bq(q.message, f"{pe('🗑')} Bot #{i} deleted")
    elif action == "log":
        body = tail_log(i)
        while len(html.escape(body)) > 3500:
            body = body[200:]
        await ui._deliver(q.message.reply_text, f"<b>{ff('TERMINAL - BOT #' + str(i))}</b>\n<pre>{html.escape(body)}</pre>",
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
            await ui.send_doc(context.bot, q.message.chat_id, fh, f"Source of bot #{i}", os.path.basename(path))
    elif action == "reject":
        if rec["status"] != "pending_review":
            await q.answer("Already handled", show_alert=True)
            return
        await delete_bot(i)
        core.admin_log(uid, f"reject hosting #{i}")
        await reply_bq(q.message, f"{pe('❌')} Bot #{i} rejected")
        await push(context.bot, rec["owner"], f"{pe('❌')} Your bot #{i} was rejected by admin review")
    elif action == "approve":
        if rec["status"] != "pending_review":
            await q.answer("Already handled", show_alert=True)
            return
        rec["status"] = "stopped"
        core.save_bot(rec)
        core.admin_log(uid, f"approve hosting #{i}")
        if not core.had_trial(rec["owner"]):
            core.add_hosting_seconds(rec["owner"], core.FREE_TRIAL_HOURS * 3600)
            core.mark_trial_used(rec["owner"])
        if rec["owner"] not in core.ADMIN_IDS and core.hosting_seconds_of(rec["owner"]) <= 0:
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
    for label, (hours, price) in core.HOSTING_PLANS.items():
        if core.ADMIN_USERNAME:
            text = urllib.parse.quote(f"Hosting plan request: {label} ({hours}h) for user {uid}, price {price} coins")
            rows.append([InlineKeyboardButton(f"{label} - {price} Coins (DM admin)",
                                              url=f"https://t.me/{core.ADMIN_USERNAME}?text={text}")])
    if core.STARS_ENABLED:
        rows += [[btn(f"⭐ {label} - {stars} Stars (instant)", f"starbuy_host_{label}", "success")]
                 for label, (_, stars) in core.STAR_HOSTING_PLANS.items()]
    await reply_bq(message, f"{pe('💳')} <b>{ff('HOSTING PLANS')}</b>\n├── Coin plans: admin approves manually\n└── Stars plans: instant",
                   reply_markup=InlineKeyboardMarkup(rows))


async def pending_approvals(message):
    pending = [b for b in DB["hosted_bots"].values() if b["status"] == "pending_review"]
    if not pending:
        await reply_bq(message, f"{pe('✅')} No pending approvals", reply_markup=ui.kb(ui.HOSTING_ADMIN_MENU))
    for rec in pending[:15]:
        await reply_bq(message, _review_text(rec), reply_markup=_review_kb(rec["id"]))


async def all_hosted_bots(message):
    items = list(DB["hosted_bots"].values())
    rows = [[btn(f"#{r['id']} owner {r['owner']} [{r['status']}]", f"host_view_{r['id']}")] for r in items[-50:]]
    await reply_bq(message, f"{pe('🤖')} <b>{ff('ALL HOSTED BOTS')}</b>\n└── {len(items)} total",
                   reply_markup=InlineKeyboardMarkup(rows) if rows else ui.kb(ui.HOSTING_ADMIN_MENU))


async def hosting_stats(message):
    items = list(DB["hosted_bots"].values())
    count = lambda s: sum(b["status"] == s for b in items)
    free = shutil.disk_usage(core.DATA_DIR).free // 1048576
    await reply_bq(message, f"{pe('📶')} <b>{ff('HOSTING STATS')}</b>\n├── Total: {len(items)}\n├── Running: {count('running')}\n"
                   f"├── Crashed: {count('crashed')}\n├── Pending: {count('pending_review')}\n├── Free disk: {free} MB\n"
                   f"└── Docker: {'ON' if core.DOCKER_AVAILABLE else 'OFF'}", reply_markup=ui.kb(ui.HOSTING_ADMIN_MENU))
