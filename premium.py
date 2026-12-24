"""TARGS CODE - Premium Hosting: run almost any long-running program, live console, Telegram input,
per-plan limits, coin billing by running time, access codes and admin control."""
import os, re, sys, html, json, time, shutil, signal, asyncio, logging, secrets, zipfile, subprocess
from telegram import InlineKeyboardMarkup
from telegram.constants import ParseMode
from telegram.error import TelegramError
import core
from core import DB, save
import hosting
import ui
from ui import pe, ff, btn, reply_bq, push

log = logging.getLogger("targs_code_bot")

LABEL = "💎 Premium Hosting"
TIERS = {  # rate = coins multiplier per running bot
    "basic": {"name": "Basic", "rate": 1, "bots": 1, "ram": 256, "disk": 200, "procs": 40},
    "pro":   {"name": "Pro",   "rate": 2, "bots": 3, "ram": 512, "disk": 500, "procs": 80},
    "max":   {"name": "Max",   "rate": 3, "bots": 5, "ram": 1024, "disk": 1024, "procs": 150},
    "admin": {"name": "Admin (unlimited)", "rate": 0, "bots": 0, "ram": 0, "disk": 0, "procs": 0},
}
RUNNERS = {".py": "python", ".js": "node", ".mjs": "node", ".cjs": "node", ".ts": "ts", ".sh": "bash",
           ".php": "php", ".rb": "ruby", ".go": "go"}
INSTALL_HINT = {"node": "pkg install nodejs", "ts": "pkg install nodejs", "bash": "pkg install bash",
                "php": "pkg install php", "ruby": "pkg install ruby", "go": "pkg install golang"}
PRIORITY = ["bot.py", "main.py", "app.py", "run.py", "index.js", "bot.js", "main.js", "app.js", "server.js",
            "index.ts", "bot.ts", "main.ts", "index.php", "bot.php", "main.php", "main.sh", "start.sh", "run.sh",
            "main.rb", "bot.rb", "main.go"]
SKIP = hosting.SKIP_DIRS | {".deps", ".home", "vendor"}
NODE_BUILTINS = {"fs", "path", "os", "http", "https", "crypto", "util", "events", "stream", "child_process", "url", "net"}
PROMPT_RE = re.compile(r"(?i)((enter|input|type|send|provide|paste)\b[^\n]*[:?>]|"
                       r"(phone|otp|code|password|token|api[ _]?id|api[ _]?hash|y/n)[^\n]*[:?\]\)]) *$")
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07]*\x07|\r(?!\n)")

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
    return uid in core.ADMIN_IDS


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
    return os.path.join(core.PREMIUM_ROOT, str(rec["owner"]), str(rec["id"]))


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
        old = os.path.join(core.DATA_DIR, "premium", str(rec["owner"]), str(rec["id"]))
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


def detect_main(rec):
    """The main file when it is clear, otherwise None (the user is then asked)."""
    files = runnable(project_files(rec))
    pkg = os.path.join(project_of(rec), "package.json")
    if os.path.isfile(pkg) and inside(rec, pkg):
        try:
            with open(pkg, encoding="utf-8") as fh:
                meta = json.load(fh)
            start = (meta.get("scripts") or {}).get("start", "").split()
            for cand in [meta.get("main")] + start[1:2]:
                if cand and os.path.normpath(cand) in files:
                    return os.path.normpath(cand)
        except (ValueError, OSError, AttributeError):
            pass
    if len(files) == 1:
        return files[0]
    depth = min((f.count(os.sep) for f in files), default=0)
    top = [f for f in files if f.count(os.sep) == depth and os.path.basename(f) in PRIORITY]
    return top[0] if len(top) == 1 else None


def import_upload(path, filename, rec):
    """Unpack an upload into a fresh project folder. Runs in a worker thread."""
    stage = os.path.join(folder_of(rec), "stage")
    shutil.rmtree(stage, ignore_errors=True)
    os.makedirs(stage)
    if filename.lower().endswith(".zip"):
        try:
            hosting.safe_extract(path, stage)
        except zipfile.BadZipFile:
            raise PremiumError("This is not a valid zip file.")
        except hosting.HostingError as e:
            raise PremiumError(str(e))
    else:
        shutil.copy(path, os.path.join(stage, os.path.basename(filename)))
    entries = [e for e in os.listdir(stage) if e != "__MACOSX"]
    source = os.path.join(stage, entries[0]) if len(entries) == 1 and os.path.isdir(os.path.join(stage, entries[0])) else stage
    os.makedirs(box_of(rec), exist_ok=True)
    shutil.rmtree(project_of(rec), ignore_errors=True)
    shutil.move(source, project_of(rec))
    shutil.rmtree(stage, ignore_errors=True)
    if not runnable(project_files(rec)):
        raise PremiumError("No program file found. Supported: " + " ".join(sorted(RUNNERS)))


# ------------------------------ code scan ------------------------------
RISKS = [
    (r"targs_code_data|\.targs_premium|/proc/(self|\d+|\{[^}]*\})/(environ|mem)|/data/data/com\.termux|/storage/emulated|/sdcard",
     "reads the hosting bot's data or the phone storage"),
    (r"stratum\+(tcp|ssl)://|xmrig|cryptonight|minerd\b", "crypto miner"),
    (r"/dev/tcp/|\bnc\b[^\n]*\s-e\s|os\.dup2\([^)]*fileno", "remote shell"),
    (r":\(\)\s*\{\s*:\|:&\s*\};:|while\s+(True|1)\s*:\s*os\.fork|\brm\s+-rf\s+(/|~|\$HOME)", "destroys files or floods the server"),
    (r"(exec|eval)\s*\(\s*(base64|zlib|marshal|codecs|bytes\.fromhex)|marshal\.loads", "hidden (encoded) code"),
    (r"(\.\./){2,}", "reaches outside its own folder"),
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
        if os.path.splitext(name)[1].lower() in RUNNERS:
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
    if want in ("auto", "docker") and core.DOCKER_AVAILABLE:
        return "docker"
    return "none"


SANDBOX = _sandbox_kind()
DOCKER_IMAGES = {"python": "python:3.12-slim", "node": "node:22-slim", "ts": "node:22-slim", "bash": "debian:stable-slim",
                 "php": "php:8-cli", "ruby": "ruby:3-slim", "go": "golang:1-alpine"}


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
        for hidden in {core.BASE_DIR, core.DATA_DIR, core.PREMIUM_ROOT}:
            out += ["--tmpfs", hidden]
        return out + ["--bind", folder, folder, "--chdir", cwd, *cmd]
    if SANDBOX == "docker":
        tier = tier_of(rec["owner"])
        out = ["docker", "run", "--rm", "-i", "-t", "--name", name, "--cap-drop=ALL", "--security-opt=no-new-privileges",
               "-v", f"{folder}:{folder}", "-w", cwd]
        if tier["ram"]:
            out += [f"--memory={tier['ram']}m", f"--pids-limit={tier['procs']}", "--cpus=1"]
        for key in env:
            if key not in ("PATH", "PREFIX", "TMPDIR", "LD_LIBRARY_PATH", "LD_PRELOAD", "SHELL"):
                out += ["-e", key]
        return out + [DOCKER_IMAGES[rec["runtime"]], *cmd]
    return cmd


def build_env(rec):
    home = os.path.join(box_of(rec), ".home")
    os.makedirs(home, exist_ok=True)
    env = hosting.child_env({"env": rec.get("env")}, home)
    for key in ("BOT_TOKEN", "TOKEN", "TELEGRAM_BOT_TOKEN", "ADMIN_ID", "ADMIN_IDS", "OWNER_ID"):
        if not (rec.get("env") or {}).get(key):
            env.pop(key, None)
    env.update(PYTHONPATH=os.path.join(box_of(rec), ".deps", "python"), FORCE_COLOR="0", NO_COLOR="1")
    if SANDBOX != "none":
        env.pop("PIP_CACHE_DIR", None)
    env.setdefault("PIP_BREAK_SYSTEM_PACKAGES", "1")
    return env


def interpreter(kind):
    if kind == "python":
        return "python" if SANDBOX == "docker" else sys.executable
    exe = "node" if kind == "ts" else kind
    if SANDBOX == "docker":
        return exe
    found = shutil.which(exe)
    if not found:
        raise PremiumError(f"This server has no {exe}. Ask the admin to install it (Termux: {INSTALL_HINT[kind]}).")
    return found


def run_command(rec):
    main = os.path.join(project_of(rec), rec["main"])
    kind, exe = rec["runtime"], interpreter(rec["runtime"])
    if kind == "ts":
        return [exe, "--experimental-strip-types", main]
    if kind == "go":
        return [exe, "run", "."]
    return [exe, main]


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
        pkgs = hosting.parse_requirements(where)[0]
        pkgs += [p for p in extra if p not in pkgs]
        target = os.path.join(box_of(rec), ".deps", "python")
        return [([interpreter(kind), "-m", "pip", "install", "--no-input", "--disable-pip-version-check",
                  "--prefer-binary", "--upgrade", "--target", target, *pkgs], project_of(rec))] if pkgs else []
    steps = []
    if kind in ("node", "ts"):
        where = _manifest_dir(rec, "package.json")
        npm = "npm" if SANDBOX == "docker" else shutil.which("npm")
        flags = ["--no-audit", "--no-fund"]
        if npm and os.path.isfile(os.path.join(where, "package.json")):
            steps.append(([npm, "install", *flags], where))
        if npm and extra:
            steps.append(([npm, "install", *flags, *extra], where))
    if kind == "php" and os.path.isfile(os.path.join(project_of(rec), "composer.json")):
        composer = "composer" if SANDBOX == "docker" else shutil.which("composer")
        if composer:
            steps.append(([composer, "install", "--no-interaction"], project_of(rec)))
    return steps


def _fingerprint(steps, rec):
    parts = [json.dumps([s[0] for s in steps])]
    for name in ("package.json", "composer.json", "requirements.txt"):
        path = os.path.join(_manifest_dir(rec, name), name)
        if os.path.isfile(path) and inside(rec, path):
            parts.append(hosting._read(path))
    return "\n".join(parts)


def _install(rec, env):
    steps = install_plan(rec)
    stamp = os.path.join(folder_of(rec), ".installed")
    mark = _fingerprint(steps, rec)
    if os.path.isfile(stamp) and hosting._read(stamp) == mark:
        return
    with open(log_of(rec), "a", encoding="utf-8") as logf:
        for cmd, cwd in steps:
            logf.write("$ " + " ".join([os.path.basename(cmd[0]), *cmd[1:]]) + "\n")
            logf.flush()
            name = f"targs_install_{rec['id']}"
            full = wrap(cmd, rec, env, cwd, name)
            if SANDBOX == "docker":
                full.remove("-t")
            try:
                ok = subprocess.run(full, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=logf, stderr=logf,
                                    timeout=900).returncode == 0
            except (subprocess.TimeoutExpired, OSError) as e:
                logf.write(f"{e}\n")
                ok = False
            if not ok:
                raise PremiumError("Library installation failed.")
    with open(stamp, "w", encoding="utf-8") as fh:
        fh.write(mark)


def missing_dependency(rec, text):
    """Library named by a 'module not found' error that is not yet in the install list."""
    have = set(rec.get("extra_pkgs", []))
    if rec["runtime"] == "python":
        local = {os.path.splitext(os.path.basename(f))[0] for f in project_files(rec)} | {f.split(os.sep)[0] for f in project_files(rec)}
        for module in re.findall(r"ModuleNotFoundError: No module named '([A-Za-z0-9_]+)", text):
            pkg = hosting.IMPORT_TO_PKG.get(module, module.replace("_", "-").lower())
            if module not in local and pkg not in have:
                return pkg
    elif rec["runtime"] in ("node", "ts"):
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
        self.total = 0
        self.secrets = []
        self.window, self.written = time.time(), 0
        self.done = False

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
        chunk = ANSI_RE.sub("\n", data.decode("utf-8", "replace")).replace("\r\n", "\n")
        for secret in self.secrets:
            chunk = chunk.replace(secret, "******")
        self.text = (self.text + chunk)[-8000:]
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
        if last and (last, self.total) != self.asked:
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


def stray_processes(rec):
    """Processes still working inside this bot's folder."""
    root = os.path.realpath(box_of(rec)) + os.sep
    found = []
    for entry in os.listdir("/proc") if os.path.isdir("/proc") else []:
        if entry.isdigit() and int(entry) != os.getpid():
            try:
                if (os.readlink(f"/proc/{entry}/cwd") + os.sep).startswith(root):
                    found.append(int(entry))
            except OSError:
                pass
    return found


def process_count(pgid):
    total = 0
    for entry in os.listdir("/proc") if os.path.isdir("/proc") else []:
        if entry.isdigit():
            try:
                total += os.getpgid(int(entry)) == pgid
            except OSError:
                pass
    return total


def _spawn(cmd, cwd, env, disk_mb):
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
    if not rec.get("main"):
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
        rec["status"] = "installing"
        save()
        try:
            env = build_env(rec)
            async with _install_gate:
                await asyncio.to_thread(_install, rec, env)
            cwd = os.path.dirname(os.path.join(project_of(rec), rec["main"]))
            cmd = wrap(run_command(rec), rec, env, cwd, f"targs_prem_{bot_id}")
            tier = tier_of(rec["owner"])
            proc, fd = _spawn(cmd, cwd, env, tier["disk"])
        except Exception as e:
            rec["status"] = "crashed"
            save()
            with open(log_of(rec), "a", encoding="utf-8") as fh:
                fh.write(f"[hosting] {e}\n")
            raise e if isinstance(e, PremiumError) else PremiumError(str(e)[:300])
        session = SESSIONS[bot_id] = Session(rec, proc, fd, app)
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


def log_tail(rec, limit=3000):
    path = log_of(rec)
    if not os.path.isfile(path):
        return "(no output yet)"
    with open(path, "rb") as fh:
        fh.seek(max(0, os.path.getsize(path) - limit * 3))
        text = fh.read().decode("utf-8", "replace")
    for secret in (core.BOT_TOKEN,):
        text = text.replace(secret, "***") if secret else text
    return text[-limit:] or "(no output yet)"


# ------------------------------ messages ------------------------------
KEYS = {"enter": b"\r", "ctrlc": b"\x03", "up": b"\x1b[A", "down": b"\x1b[B", "space": b" "}


def controls(rec):
    i = rec["id"]
    if rec["status"] in ("running", "installing"):
        rows = [[btn("⏹ Stop", f"pm_stop_{i}", "danger"), btn("♻ Restart", f"pm_restart_{i}", "primary")],
                [btn("⌨ Send Input", f"pm_input_{i}", "success"), btn("↩ Enter", f"pm_enter_{i}"), btn("⛔ Ctrl+C", f"pm_ctrlc_{i}")],
                [btn("⬆ Up", f"pm_up_{i}"), btn("⬇ Down", f"pm_down_{i}"), btn("␣ Space", f"pm_space_{i}")]]
    else:
        rows = [[btn("▶ Start", f"pm_start_{i}", "success")]]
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
                                      reply_markup=ui._strip_icons(controls(rec)))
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
                                            parse_mode=ParseMode.HTML, reply_markup=ui._strip_icons(controls(rec)))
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
        return
    watch(app, chat_id, bot_id)


# ------------------------------ screens ------------------------------
def home_kb(uid):
    rows = []
    if has_access(uid):
        rows += [[btn("➕ Upload Project", "pm_new_0", "success"), btn("📂 My Premium Bots", "pm_list_0", "primary")],
                 [btn("📊 My Limits", "pm_limits_0"), btn("🔁 Change Plan", "pm_plans_0")]]
    rows.append([btn("💰 Price List", "pm_price_0"), btn("🔑 Redeem Code", "pm_redeem_0", "success")])
    if core.STARS_ENABLED:
        rows.append([btn(f"⭐ {n} 💎 = {n * core.PREMIUM_STARS_PER_COIN} Stars", f"pm_buy_{n}") for n in (1, 5)])
    if core.ADMIN_USERNAME:
        from telegram import InlineKeyboardButton
        rows.append([InlineKeyboardButton("💬 Buy with bKash/Nagad (contact admin)", url=f"https://t.me/{core.ADMIN_USERNAME}")])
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
    body = summary(uid) if has_access(uid) else "├── You do not have Premium access yet\n└── Redeem a code or buy Premium Coins"
    await reply_bq(message, f"{pe('💎')} <b>{ff('PREMIUM HOSTING')}</b>\n├── 1 💎 = ৳{d['tk_per_coin']:g} = {d['hours_per_coin']:g} hours (Basic)\n"
                   f"├── Python, Node.js, TypeScript, PHP, Bash, Ruby, Go\n{body}", reply_markup=home_kb(uid))


async def detail(message, rec):
    tier = tier_of(rec["owner"])
    session = SESSIONS.get(rec["id"])
    ram = f"{hosting._memory_mb(session.proc.pid):.0f}" if session else "0"
    up = fmt_time(time.time() - rec["started_at"]) if session else "-"
    disk = await asyncio.to_thread(folder_mb, folder_of(rec))
    await reply_bq(message, f"{pe('🤖')} <b>{ff('PREMIUM BOT #' + str(rec['id']))}</b>\n├── Name: {html.escape(rec['name'])}\n"
                   f"├── Status: {rec['status']}\n├── Main: {html.escape(rec.get('main') or 'not chosen')}\n├── Uptime: {up}\n"
                   f"├── RAM: {ram}/{tier['ram'] or '∞'} MB\n├── Disk: {disk:.1f}/{tier['disk'] or '∞'} MB\n"
                   + summary(rec["owner"]), reply_markup=controls(rec))


async def ask_main(message, context, rec):
    files = runnable(project_files(rec))[:60]
    context.user_data.update(state="await_pm_main", pm_bot=rec["id"], pm_choices=files)
    listing = "\n".join(f"├── {n}. {html.escape(f)}" for n, f in enumerate(files, 1))
    await reply_bq(message, f"{pe('🎯')} <b>Which file should run?</b>\n{listing}\n└── Send the number")


async def launch(message, context, rec, uid):
    """After upload or main file choice: start now, or send to the admin first when there is no sandbox."""
    rec["runtime"] = RUNNERS[os.path.splitext(rec["main"])[1].lower()]
    rec["flags"] = await asyncio.to_thread(scan_project, rec)
    save()
    if needs_approval(rec):
        await reply_bq(message, f"{pe('✅')} Bot #{rec['id']} saved. It starts after admin approval.")
        for aid in core.ADMIN_IDS:
            await push(context.bot, aid, f"{pe('💎')} <b>Premium approval</b>\n├── Bot #{rec['id']} from <code>{rec['owner']}</code>\n"
                       f"├── Main: {html.escape(rec['main'])}\n└── Warnings: {html.escape('; '.join(rec['flags']) or 'none found')}", InlineKeyboardMarkup([
                           [btn("✅ Approve", f"pm_approve_{rec['id']}", "success"), btn("❌ Reject", f"pm_reject_{rec['id']}", "danger")],
                           [btn("📦 Download", f"pm_zip_{rec['id']}")]]))
        return
    await reply_bq(message, f"{pe('🚀')} Starting bot #{rec['id']} ({html.escape(rec['main'])}). Installing libraries if needed...")
    context.application.create_task(start_and_report(context.application, rec["id"], message.chat_id))


def code_changed(rec, uid):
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
    if doc.file_size and doc.file_size > core.MAX_UPLOAD_MB * 1048576:
        await reply_bq(m, f"{pe('⚠️')} Telegram bots can receive up to {core.MAX_UPLOAD_MB} MB. Remove node_modules/venv and zip again.")
        return
    name = os.path.basename(doc.file_name or "main.py")
    if state == "await_pm_file":  # add or replace one file
        rec = get_rec(context.user_data.get("pm_bot"))
        if not rec or (rec["owner"] != uid and not is_admin(uid)):
            return
        try:
            temp = os.path.join(folder_of(rec), "incoming_file")
            await (await context.bot.get_file(doc.file_id)).download_to_drive(temp)
            await stop(rec["id"])  # a running program cannot swap folders while we write
            path = safe_path(rec, m.caption or name)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            shutil.move(temp, path)
        except (PremiumError, TelegramError, OSError) as e:
            await reply_bq(m, f"{pe('❌')} {html.escape(str(e)[:200])}")
            return
        code_changed(rec, uid)
        await reply_bq(m, f"{pe('✅')} Saved {html.escape(m.caption or name)}. Send more files, or /cancel then Start.")
        return
    tier = tier_of(uid)
    if not is_admin(uid) and len(bots_of(uid)) >= tier["bots"] + 2:
        await reply_bq(m, f"{pe('⚠️')} Too many saved projects. Delete one first.")
        return
    rec = {"id": core.new_bot_id(), "owner": uid, "name": name[:60], "status": "stopped", "main": None,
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
    if text in ui.ALL_LABELS:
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
            number = arg if word.lower() == "del" else word
            if not number.isdigit() or not 1 <= int(number) <= len(files):
                raise PremiumError("Send a file number, 'del NUMBER', or upload a file.")
            if word.lower() == "del":
                await stop(rec["id"])
                os.remove(safe_path(rec, files[int(number) - 1]))
                code_changed(rec, uid)
                await reply_bq(m, f"{pe('🗑')} Deleted {html.escape(files[int(number) - 1])}")
            else:
                path = safe_path(rec, files[int(number) - 1])
                with open_inside(rec, path) as fh:
                    await ui.send_doc(context.bot, m.chat_id, fh, html.escape(files[int(number) - 1]), os.path.basename(path))
        elif state == "await_pm_env":
            if not rec:
                raise PremiumError("Bot not found.")
            env = dict(rec.get("env") or {})
            for line in text.splitlines():
                key, sep, value = line.partition("=")
                key = key.strip()
                if not sep or not hosting.ENV_KEY_RE.match(key) or key in hosting.ENV_BLOCKED:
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
            await push(context.bot, m.chat_id, f"{pe('✅')} Variables saved. Restart the bot to apply.", controls(rec))
        elif state.startswith("await_pm_admin_"):
            if not is_admin(uid):
                return False
            await admin_text(context, m, uid, state[len("await_pm_admin_"):], text.split())
            context.user_data["state"] = None
    except (PremiumError, ValueError, OSError) as e:
        await reply_bq(m, f"{pe('❌')} {html.escape(str(e)[:200])}\n└── Try again or /cancel")
    return True


async def admin_text(context, m, uid, action, parts):
    if action == "coins":
        target, amount = int(parts[0]), float(parts[1])
        balance = add_premium_coins(target, amount)
        core.admin_log(uid, f"premium coins {target} {amount:g}")
        await reply_bq(m, f"{pe('✅')} {target} wallet: {balance:.3f} 💎")
        await push(context.bot, target, f"{pe('💎')} Premium wallet: {balance:.3f} 💎")
    elif action == "revoke":
        target = int(parts[0])
        for rec in bots_of(target):
            await stop(rec["id"])
        removed = store()["users"].pop(str(target), None)
        core.admin_log(uid, f"premium revoke {target}")
        await reply_bq(m, f"{pe('✅')} Access removed" if removed else f"{pe('ℹ️')} User had no access")
    elif action == "code":
        code = create_code(*parts)
        core.admin_log(uid, f"premium code {code}")
        await reply_bq(m, f"{pe('🔑')} Code: <code>{code}</code>\n└── {float(parts[1]):g} 💎, {parts[2]} use(s), {parts[3]} day(s)")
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
    elif action == "redeem":
        context.user_data["state"] = "await_pm_redeem"
        await reply_bq(message, f"{pe('🔑')} Send your Premium code")
    elif action == "buy":
        if core.STARS_ENABLED and number in (1, 5):
            await context.bot.send_invoice(chat_id=message.chat_id, title=f"{number} Premium Coin(s)",
                                           description="Premium Hosting running time", payload=f"pcoins:{number}",
                                           provider_token="", currency="XTR",
                                           prices=[_price(f"{number} coin", number * core.PREMIUM_STARS_PER_COIN)])
    elif action in ("admin", "acoins", "arevoke", "acode", "aprice", "acodes", "ausers", "abots", "astopall"):
        if not is_admin(uid):
            await q.answer("Admin only", show_alert=True)
            return
        await admin_callback(context, message, action)
    elif not has_access(uid):
        await q.answer("You need Premium access first", show_alert=True)
    elif action == "new":
        context.user_data["state"] = "await_pm_upload"
        await reply_bq(message, f"{pe('📤')} Send a .zip project or one program file (max {core.MAX_UPLOAD_MB} MB)")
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
                [btn("💰 Set Price", "pm_aprice_0"), btn("⏹ Stop All", "pm_astopall_0", "danger")]]
        await reply_bq(message, f"{pe('👑')} <b>{ff('PREMIUM ADMIN')}</b>\n├── Users: {len(d['users'])}\n"
                       f"├── Bots: {len(d['bots'])}, running: {len(SESSIONS)}\n└── Sandbox: {SANDBOX}",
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
        for bot_id in list(SESSIONS):
            await stop(bot_id)
        await reply_bq(message, f"{pe('⏹')} All premium bots stopped")
    else:
        context.user_data["state"] = "await_pm_admin_" + action[1:]
        await reply_bq(message, f"{pe('✏️')} {ADMIN_PROMPTS[action[1:]]}")


async def bot_action(context, q, uid, action, bot_id):
    message, app = q.message, context.application
    rec = get_rec(bot_id)
    if not rec or (rec["owner"] != uid and not is_admin(uid)):
        await q.answer("Not found", show_alert=True)
        return
    try:
        if action == "view":
            await detail(message, rec)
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
                await ui.send_doc(context.bot, message.chat_id, fh, f"Full log of bot #{bot_id}", f"bot_{bot_id}_log.txt")
        elif action == "files":
            files = project_files(rec)
            context.user_data.update(state="await_pm_file", pm_bot=bot_id)
            listing = "\n".join(f"├── {n}. {html.escape(f)}" for n, f in enumerate(files[:200], 1))
            await reply_bq(message, f"{pe('📁')} <b>Files of bot #{bot_id}</b> ({len(files)})\n{listing}\n"
                           "├── Send a number to download it\n├── Send <code>del NUMBER</code> to delete\n"
                           "└── Upload a file to add or replace (caption = path)",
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
                await ui.send_doc(context.bot, message.chat_id, fh, f"Project of bot #{bot_id}", f"bot_{bot_id}.zip")
            os.remove(target)
        elif action == "main":
            await ask_main(message, context, rec)
        elif action == "env":
            context.user_data.update(state="await_pm_env", pm_bot=bot_id)
            await reply_bq(message, f"{pe('⚙️')} Send KEY=value lines (example: BOT_TOKEN=...). Empty value removes.\n"
                           f"└── Now set: {html.escape(', '.join(rec.get('env') or {}) or 'none')}")
        elif action == "del":
            await reply_bq(message, f"{pe('⚠️')} Delete bot #{bot_id} and all its files?",
                           reply_markup=ui.confirm_kb(f"pm_delyes_{bot_id}", f"pm_view_{bot_id}"))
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
            core.admin_log(uid, f"premium approve #{bot_id}")
            await reply_bq(message, f"{pe('✅')} Bot #{bot_id} approved")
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
    for bot_id, session in list(SESSIONS.items()):
        rec = get_rec(bot_id)
        if not rec or session.done:
            continue
        if session.proc.poll() is not None:
            context.application.create_task(finish(bot_id))
            continue
        tier = tier_of(rec["owner"])
        reason = None
        if tier["procs"] and max(process_count(session.proc.pid), len(stray_processes(rec))) > tier["procs"]:
            reason = f"more than {tier['procs']} processes"
        elif tier["ram"] and hosting._memory_mb(session.proc.pid) > tier["ram"]:
            reason = f"RAM limit {tier['ram']} MB"
        elif tier["disk"] and time.time() - rec.get("disk_checked", 0) > 60:
            rec["disk_checked"] = time.time()
            if await asyncio.to_thread(folder_mb, folder_of(rec)) > tier["disk"] * 2:  # includes libraries
                reason = "disk limit"
        if reason:
            await stop(bot_id, "crashed")
            await push(context.bot, rec["owner"], f"{pe('⚠️')} Bot #{bot_id} stopped: {reason}")
        path = log_of(rec)
        if os.path.isfile(path) and os.path.getsize(path) > core.HOST_LOG_MAX_MB * 1048576:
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
    if SESSIONS:
        save()


async def relaunch(app):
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
