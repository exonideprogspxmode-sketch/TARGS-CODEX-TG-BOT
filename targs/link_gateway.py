"""Public addresses for hosted websites.

Several tunnels run side by side, so one failing service does not take a site offline.
With a free Cloudflare API token every website also gets a permanent address,
https://<slug>.<your-subdomain>.workers.dev : a small Worker that forwards visitors to
whichever tunnel is alive right now. The address stays the same after restarts.

Settings (.env):
  WEB_TUNNEL        auto (default), 1 always, 0 never
  LINK_PROVIDERS    srv.us,cloudflare,localhost.run,serveo,tunnl,pinggy
  LINK_KEY_DIR      where the SSH key of the links is kept (default ~/.targs_code)
  CF_API_TOKEN      Cloudflare token made from the "Edit Cloudflare Workers" template
  CF_ACCOUNT_ID     only needed when the token cannot list accounts
  CF_TUNNEL_TOKEN, CF_TUNNEL_HOSTNAME   a named tunnel on your own domain (optional)
"""
import os
import re
import json
import time
import shutil
import signal
import asyncio
import logging
import secrets
import subprocess
import urllib.error
import urllib.request
from targs import database, live_console
from targs.database import DB, save

log = logging.getLogger("targs_code_bot")

NAMES = {"named": "Cloudflare domain", "srv.us": "srv.us", "cloudflare": "Cloudflare", "localhost.run": "localhost.run",
         "serveo": "Serveo", "tunnl": "tunnl.gg", "pinggy": "Pinggy"}
ORDER = tuple(NAMES)    # services that show visitors no warning page come first
WARNED = ("serveo", "tunnl", "pinggy")    # their free links show a browser a warning page first
SSH_SERVICES = ("srv.us", "localhost.run", "serveo", "tunnl", "pinggy")
DEFAULT_PROVIDERS = "srv.us,cloudflare,localhost.run,serveo,tunnl,pinggy"
STABLE = ("named", "srv.us")    # the same address after a restart (srv.us: as long as the SSH key is the same)
CONNECT_TIMEOUT = 90            # a service that gives no address in this many seconds is started again
VERIFY_DELAYS = (3, 7, 15, 30)  # when a new address is tried out from this machine
RESOLV = "/etc/resolv.conf"     # Android has none, which stops some cloudflared builds
AGENT = "targs-link-check"
TUNNELS = {}            # service -> {"url", "note", "fails"}
on_change = None        # coroutine function, called when the set of live addresses changes
_procs, _tasks, _checks = {}, [], set()
_ANSI = re.compile(rb"\x1b\[[0-9;?]*[A-Za-z]")
_PATTERNS = {
    "cloudflare": re.compile(rb"https://(?!api\.)[a-z0-9-]+\.trycloudflare\.com"),
    "localhost.run": re.compile(rb"https://(?!(?:admin|www|docs)\.)(?:[a-z0-9-]+\.)+(?:lhr\.life|localhost\.run)\b"),
    "pinggy": re.compile(rb"https://[a-z0-9.-]+\.(?:pinggy-free\.link|pinggy\.link|pinggy\.online|free\.pinggy\.net)\b"),
    "tunnl": re.compile(rb"https://(?!(?:www|proxy)\.)[a-z0-9-]+\.tunnl\.gg\b"),
    "srv.us": re.compile(rb"https://[a-z0-9]{16,}\.srv\.us\b"),
    "serveo": re.compile(rb"https://(?!console\.)[a-z0-9-]+\.(?:serveousercontent\.com|serveo\.net)\b"),
}


def settings():
    return DB.setdefault("premium", {}).setdefault("web", {"domain": "", "url": ""})


# ============================ tunnels ============================
def available():
    """Services that can run on this machine, best first."""
    wanted = _wanted()
    found = []
    if shutil.which("cloudflared"):
        if os.getenv("CF_TUNNEL_TOKEN") and os.getenv("CF_TUNNEL_HOSTNAME"):
            found.append("named")
        if "cloudflare" in wanted:
            found.append("cloudflare")
    if shutil.which("ssh"):
        found += [w for w in SSH_SERVICES if w in wanted]
    return found


def _wanted():
    """The services the settings allow, installed or not."""
    if os.getenv("WEB_TUNNEL", "auto").lower() == "0":
        return []
    wanted = [w.strip() for w in os.getenv("LINK_PROVIDERS", DEFAULT_PROVIDERS).split(",")]
    if os.getenv("WEB_TUNNEL_BACKUP", "1") == "0":
        wanted = [w for w in wanted if w == "cloudflare"]
    return wanted


def key_dir():
    """Home, not the bot folder: ssh refuses a key that other apps can read (Android's Download folder)."""
    path = os.getenv("LINK_KEY_DIR", "").strip() or os.path.join(os.path.expanduser("~"), ".targs_code")
    try:
        os.makedirs(path, mode=0o700, exist_ok=True)
        if os.access(path, os.W_OK):
            return path
    except OSError:
        pass
    return database.DATA_DIR


def _ssh_key():
    """Our own key. These services accept any key, and srv.us gives the same address to the same key."""
    path = os.path.join(key_dir(), "ssh_link_key")
    old = os.path.join(database.DATA_DIR, "ssh_link_key")
    if not os.path.isfile(path) and old != path and os.path.isfile(old):
        try:
            shutil.copyfile(old, path)
            os.chmod(path, 0o600)
        except OSError:
            pass
    if not os.path.isfile(path) and shutil.which("ssh-keygen"):
        try:
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", path], capture_output=True, timeout=30)
        except (OSError, subprocess.TimeoutExpired):
            pass
    return path if os.path.isfile(path) else ""


def command(name, port):
    """(program, environment) for one service. Secrets travel in the environment, never on the command line."""
    env = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "PREFIX", "TMPDIR", "LANG", "LD_LIBRARY_PATH",
                                                        "LD_PRELOAD", "SSL_CERT_FILE", "SSL_CERT_DIR")
           or k.startswith(("ANDROID_", "TERMUX_"))}
    certs = os.path.join(env.get("PREFIX", ""), "etc", "tls", "cert.pem")
    if env.get("PREFIX") and os.path.isfile(certs):
        env.setdefault("SSL_CERT_FILE", certs)
    if name in ("cloudflare", "named") and TUNNELS.get(name, {}).get("proot"):
        program, env = _plain_command(name, port, env)
        env.pop("LD_PRELOAD", None)
        return ["proot", "-b", f"{_resolv_file()}:/etc/resolv.conf", *program], env
    return _plain_command(name, port, env)


def _resolv_file():
    path = os.path.join(key_dir(), "resolv.conf")
    with open(path, "w", encoding="ascii") as fh:
        fh.write("nameserver 1.1.1.1\nnameserver 8.8.8.8\n")
    return path


def _can_use_proot():
    return not os.path.isfile(RESOLV) and bool(shutil.which("proot"))


def _plain_command(name, port, env):
    if name == "cloudflare":
        # every other attempt after a failure uses http2, for networks that block QUIC (UDP)
        protocol = ["--protocol", "http2"] if TUNNELS.get(name, {}).get("missed", 0) % 2 else []
        return ["cloudflared", "tunnel", "--no-autoupdate", *protocol, "--url", f"http://127.0.0.1:{port}"], env
    if name == "named":
        env["TUNNEL_TOKEN"] = os.getenv("CF_TUNNEL_TOKEN", "")
        return ["cloudflared", "tunnel", "--no-autoupdate", "run"], env
    hosts = os.path.join(key_dir(), "ssh_known_hosts")
    ssh = ["ssh", "-T", "-o", "StrictHostKeyChecking=accept-new", "-o", f"UserKnownHostsFile={hosts}",
           "-o", "ServerAliveInterval=30", "-o", "ServerAliveCountMax=3", "-o", "ExitOnForwardFailure=yes",
           "-o", "BatchMode=yes"]
    key = _ssh_key()
    if key:
        ssh += ["-i", key, "-o", "IdentitiesOnly=yes"]
    if name == "srv.us":
        return ssh + ["-R", f"1:127.0.0.1:{port}", "srv.us"], env
    if name == "pinggy":
        return ssh + ["-p", "443", "-R", f"0:127.0.0.1:{port}", "free.pinggy.io"], env
    if name == "serveo":
        return ssh + ["-R", f"80:127.0.0.1:{port}", "serveo.net"], env
    if name == "tunnl":     # it prints its address only to a terminal
        return ["-tt" if part == "-T" else part for part in ssh] + ["-R", f"80:127.0.0.1:{port}", "proxy.tunnl.gg"], env
    return ssh + ["-R", f"80:127.0.0.1:{port}", "nokey@localhost.run"], env


def find_address(name, line):
    """The public address printed on this line of a service's output, or ''."""
    line = _ANSI.sub(b"", line)
    if name == "serveo" and b"orwarding" not in line:
        return ""
    if name == "localhost.run" and b"tunneled" not in line:     # its banner is full of help links
        return ""
    found = _PATTERNS.get(name) and _PATTERNS[name].search(line)
    return found.group().decode() if found else ""


def live():
    """[(service, address)] in order of preference. A link that fails its check is left out while another works."""
    up = [(n, TUNNELS[n]) for n in ORDER if TUNNELS.get(n, {}).get("url")]
    good = [(n, t) for n, t in up if t.get("fails", 0) == 0]
    return [(n, t["url"]) for n, t in (good or up)]


def primary():
    found = live()
    return found[0][1] if found else ""


def _changed():
    if on_change:
        asyncio.ensure_future(on_change())


def _set(name, address):
    state = TUNNELS.setdefault(name, {"url": "", "note": "", "fails": 0})
    if state["url"] == address:
        return
    state.update(url=address, fails=0, ok=None, note="connected" if address else state["note"])
    if address:
        log.info("public address (%s): %s", NAMES[name], address)
        if VERIFY_DELAYS:
            task = asyncio.ensure_future(_verify(name, address))
            _checks.add(task)
            task.add_done_callback(_checks.discard)
    _changed()


async def _verify(name, address):
    """Does a visitor's request really arrive? New addresses can need a little time."""
    for wait in VERIFY_DELAYS:
        await asyncio.sleep(wait)
        state = TUNNELS.get(name, {})
        if state.get("url") != address:
            return
        if await asyncio.to_thread(probe, address):
            state.update(ok=True, fails=0)
            _changed()
            return
    state = TUNNELS.get(name, {})
    if state.get("url") == address:
        state.update(ok=False, fails=1)
        _changed()


def _end(proc):
    """Stop a service. proot ignores the usual signal, so the program inside it is signalled with it."""
    if proc.returncode is not None:
        return
    try:
        if getattr(proc, "targs_group", False):
            os.killpg(proc.pid, signal.SIGTERM)
        else:
            proc.terminate()
    except OSError:
        pass


async def _run_once(name, port):
    """Run one service until it exits. It only makes outgoing connections, so no public IP is needed."""
    cmd, env = command(name, port)
    group = cmd[0] == "proot"
    proc = _procs[name] = await asyncio.create_subprocess_exec(
        *cmd, env=env, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
        start_new_session=group)
    proc.targs_group = group
    state = TUNNELS.setdefault(name, {"url": "", "note": "", "fails": 0})
    address, connected = "", False

    def give_up():
        if not connected:
            state["note"] = f"{CONNECT_TIMEOUT} সেকেন্ডেও লিংক দেয়নি. {state['note']}"[-200:]
            _end(proc)

    timer = asyncio.get_running_loop().call_later(CONNECT_TIMEOUT, give_up)
    try:
        while True:
            try:
                line = await proc.stdout.readline()
            except ValueError:          # a very long line without an end
                continue
            if not line:
                break
            if name in ("cloudflare", "named") and b"[::1]:53" in line:    # it cannot find any DNS server
                state["note"] = line.decode("utf-8", "replace").strip()[-160:]
                if not state.get("proot") and _can_use_proot():
                    state.update(proot=True, retry=True)
                    _end(proc)
                    continue
            if name in ("cloudflare", "named"):
                if name == "named":
                    address = "https://" + os.getenv("CF_TUNNEL_HOSTNAME", "").strip().strip("/")
                else:
                    address = find_address(name, line) or address
                if address and b"Registered tunnel connection" in line:
                    _set(name, address)
                    connected = True
                elif not state["url"] and (b"ERR" in line or b"failed" in line.lower()):
                    state["note"] = line.decode("utf-8", "replace").strip()[-160:]
            else:
                found = find_address(name, line)
                if found:
                    _set(name, found)
                    connected = True
                elif not state["url"] and line.strip():
                    state["note"] = _ANSI.sub(b"", line).decode("utf-8", "replace").strip()[-160:]
        await proc.wait()
        state["missed"] = 0 if connected else state.get("missed", 0) + 1
    finally:
        timer.cancel()
        _set(name, "")
        _end(proc)


async def _keep(name, port, wanted):
    """Restart a service that stops, waiting longer each time it fails quickly."""
    delay = 5
    while True:
        if wanted():
            started = time.time()
            try:
                await _run_once(name, port)
            except (OSError, ValueError) as e:
                TUNNELS.setdefault(name, {"url": "", "note": "", "fails": 0})["note"] = str(e)[:160]
            delay = 5 if time.time() - started > 300 else min(delay * 2, 600)
            if TUNNELS.get(name, {}).pop("retry", False):
                delay = 2
            log.info("%s link closed, next try in %ss. %s", NAMES[name], delay, TUNNELS.get(name, {}).get("note", ""))
        await asyncio.sleep(delay)


def probe(address):
    """True when a request to this public address really reaches our web server."""
    request = urllib.request.Request(address + "/", headers={"User-Agent": AGENT, "X-Pinggy-No-Screen": "1",
                                                             "serveo-skip-browser-warning": "1"})
    try:
        with urllib.request.urlopen(request, timeout=20) as reply:
            return reply.headers.get("X-Targs-Origin") == "1"
    except urllib.error.HTTPError as e:
        return e.headers.get("X-Targs-Origin") == "1"
    except (OSError, ValueError):
        return False


async def check_links(restart_after=3):
    """Test every address. One that keeps failing is closed so that it is opened again."""
    for name, state in list(TUNNELS.items()):
        address = state.get("url")
        if not address or name == "named":
            continue
        ok = await asyncio.to_thread(probe, address)
        if state.get("url") != address:
            continue
        before = state.get("fails", 0)
        state["fails"] = 0 if ok else before + 1
        state["ok"] = ok
        if bool(before) != bool(state["fails"]):
            _changed()
        if state["fails"] >= restart_after:
            state["note"] = "stopped answering, reopening"
            if name in _procs:
                _end(_procs[name])


async def _check_loop():
    while True:
        await asyncio.sleep(120)
        try:
            await check_links()
        except Exception:
            log.exception("link check")


def start(port, wanted):
    """Open every available service. 'wanted' says whether tunnels are needed right now."""
    stop()
    for name in available():
        gate = (lambda: True) if name == "named" else wanted
        _tasks.append(asyncio.ensure_future(_keep(name, port, gate)))
    opened = bool(_tasks)
    if opened:
        _tasks.append(asyncio.ensure_future(_check_loop()))
    _tasks.append(asyncio.ensure_future(_board_loop()))
    return opened


def stop():
    for task in [*_tasks, *_checks]:
        task.cancel()
    _tasks.clear()
    _checks.clear()
    for proc in _procs.values():
        _end(proc)
    _procs.clear()
    TUNNELS.clear()


# ============================ permanent links (Cloudflare Workers) ============================
WORKER_JS = r"""
const OFFLINE = `<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Offline</title><body style="font-family:sans-serif;text-align:center;padding:20vh 6vw">
<h2>This site is offline</h2><p>The project is not running right now. Please try again shortly.</p>`;

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const headers = new Headers(request.headers);
    headers.delete("host");
    headers.set("x-targs-site", env.SITE);
    headers.set("x-targs-key", env.KEY);
    headers.set("x-targs-host", url.host);
    headers.set("x-pinggy-no-screen", "1");
    headers.set("serveo-skip-browser-warning", "1");
    const safe = request.method === "GET" || request.method === "HEAD";
    for (const origin of JSON.parse(env.ORIGINS || "[]")) {
      if (!safe) {   // find a live link first, so that a form is never sent twice
        try {
          const test = await fetch(origin + "/", {method: "HEAD", headers: {"x-pinggy-no-screen": "1"}});
          if (!test.headers.get("x-targs-origin")) continue;
        } catch (error) {
          continue;
        }
      }
      try {
        const reply = await fetch(origin + url.pathname + url.search,
          {method: request.method, headers, body: safe ? undefined : request.body, redirect: "manual"});
        if (!safe || reply.headers.get("x-targs-origin")) return reply;
      } catch (error) {
        if (!safe) break;
      }
    }
    return new Response(OFFLINE, {status: 503,
      headers: {"content-type": "text/html; charset=utf-8", "retry-after": "20", "cache-control": "no-store"}});
  }
};
"""

WORKER_STATE = {"note": "", "account": "", "subdomain": "", "retry_at": 0.0}


class LinkError(Exception):
    pass


def token():
    return os.getenv("CF_API_TOKEN", "").strip()


def edge_key():
    """Proves to our web server that a request came from our own Worker."""
    web = settings()
    if not web.get("edge_key"):
        web["edge_key"] = secrets.token_urlsafe(24)
        save()
    return web["edge_key"]


def _api(method, path, data=None, kind="application/json"):
    base = os.getenv("CF_API_BASE", "").strip() or "https://api.cloudflare.com/client/v4"
    headers = {"Authorization": "Bearer " + token(), "User-Agent": AGENT}
    if data is not None:
        headers["Content-Type"] = kind
    request = urllib.request.Request(base + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=30) as reply:
            answer = json.load(reply)
    except urllib.error.HTTPError as e:
        try:
            said = json.load(e)["errors"][0]["message"]
        except (ValueError, KeyError, IndexError, TypeError):
            said = "request refused"
        raise LinkError(f"Cloudflare HTTP {e.code}: {str(said)[:160]}")
    except (OSError, ValueError) as e:
        raise LinkError(f"cannot reach Cloudflare ({type(e).__name__})")
    return answer.get("result")


def account():
    """(account id, workers.dev subdomain) for the token."""
    if WORKER_STATE["account"] and WORKER_STATE["subdomain"]:
        return WORKER_STATE["account"], WORKER_STATE["subdomain"]
    number = os.getenv("CF_ACCOUNT_ID", "").strip()
    if not number:
        found = _api("GET", "/accounts")
        if not found:
            raise LinkError("the token sees no account: set CF_ACCOUNT_ID")
        number = found[0]["id"]
    sub = (_api("GET", f"/accounts/{number}/workers/subdomain") or {}).get("subdomain")
    if not sub:
        raise LinkError("open Workers & Pages once in the Cloudflare dashboard to get your workers.dev subdomain")
    WORKER_STATE.update(account=number, subdomain=sub)
    return number, sub


def permanent_url(slug):
    """The fixed address of a published website, or '' until its Worker exists."""
    info = settings().get("workers", {}).get(slug)
    return f"https://{slug}.{info['sub']}.workers.dev" if info and token() else ""


def planned_url(slug):
    sub = WORKER_STATE["subdomain"]
    return permanent_url(slug) or (f"https://{slug}.{sub}.workers.dev" if sub and token() else "")


def _multipart(parts):
    edge = "----targs" + secrets.token_hex(12)
    body = b""
    for name, filename, kind, content in parts:
        body += (f"--{edge}\r\nContent-Disposition: form-data; name=\"{name}\""
                 + (f"; filename=\"{filename}\"" if filename else "") + f"\r\nContent-Type: {kind}\r\n\r\n").encode()
        body += content + b"\r\n"
    return body + f"--{edge}--\r\n".encode(), f"multipart/form-data; boundary={edge}"


def deploy(slug, origins):
    """Create or update the Worker of one website. Blocking: run it in a thread."""
    number, sub = account()
    meta = {"main_module": "worker.js", "compatibility_date": "2025-01-01", "bindings": [
        {"type": "plain_text", "name": "ORIGINS", "text": json.dumps(origins)},
        {"type": "plain_text", "name": "SITE", "text": slug},
        {"type": "secret_text", "name": "KEY", "text": edge_key()}]}
    body, kind = _multipart([("metadata", "", "application/json", json.dumps(meta).encode()),
                             ("worker.js", "worker.js", "application/javascript+module", WORKER_JS.encode())])
    _api("PUT", f"/accounts/{number}/workers/scripts/{slug}", body, kind)
    _api("POST", f"/accounts/{number}/workers/scripts/{slug}/subdomain", json.dumps({"enabled": True}).encode())
    return sub


def remove(slug):
    number, _ = account()
    try:
        _api("DELETE", f"/accounts/{number}/workers/scripts/{slug}")
    except LinkError as e:
        if "HTTP 404" not in str(e):
            raise


async def sync(running, existing, origins):
    """Keep one Worker per running website pointed at the live addresses; delete those of removed projects.

    running: slugs of running websites; existing: slugs of all projects; origins: live addresses.
    Returns the slugs that were published for the first time.
    """
    if not token() or time.time() < WORKER_STATE["retry_at"]:
        return []
    known = settings().setdefault("workers", {})
    new = []
    try:
        for slug in [s for s in known if s not in existing]:
            await asyncio.to_thread(remove, slug)
            known.pop(slug, None)
            save()
        for slug in running:
            if not origins or known.get(slug, {}).get("origins") == origins:
                continue
            first = slug not in known
            sub = await asyncio.to_thread(deploy, slug, list(origins))
            known[slug] = {"sub": sub, "origins": list(origins)}
            save()
            if first:
                new.append(slug)
        WORKER_STATE["note"] = ""
    except (LinkError, KeyError, TypeError) as e:
        WORKER_STATE.update(note=str(e)[:200], retry_at=time.time() + 300)
        log.warning("permanent links: %s", e)
    return new


def label(name):
    return ("⭐ " if name == "srv.us" else "") + NAMES[name] + (" ⚠️" if name in WARNED else "")


HINTS = (("[::1]:53", "DNS error: pkg install proot দিয়ে বট restart করুন"),
         ("quic", "UDP আটকে থাকতে পারে, পরের বার http2 দিয়ে চেষ্টা হবে"),
         ("permission denied", "সার্ভিসটি SSH key নেয়নি"),
         ("unprotected private key", "SSH key-এর permission খোলা: LINK_KEY_DIR ঠিক করুন"),
         ("certificate", "certificate error: pkg install ca-certificates দিন"),
         ("could not resolve", "নাম খুঁজে পাচ্ছে না: internet/DNS দেখুন"),
         ("connection refused", "সার্ভিসটি সংযোগ নিচ্ছে না"),
         ("timed out", "সার্ভিসে পৌঁছানো যাচ্ছে না (network বা port বন্ধ)"))


def hint(note):
    low = note.lower()
    return next((advice for sign, advice in HINTS if sign in low), "")


def _state_of(name):
    """What one method is doing, and why when it gives no link."""
    program, package = ("cloudflared", "cloudflared") if name in ("cloudflare", "named") else ("ssh", "openssh")
    if name not in _wanted() and name != "named":
        return "⛔ .env-এ বন্ধ (LINK_PROVIDERS / WEB_TUNNEL)"
    if not shutil.which(program):
        return f"❌ {program} নেই → pkg install {package}, তারপর বট restart"
    state = TUNNELS.get(name, {})
    if state.get("url"):
        if state.get("fails"):
            return "⚠️ পরীক্ষায় খোলেনি: " + state["url"]
        if not state.get("ok"):
            return "⏳ পরীক্ষা হচ্ছে: " + state["url"]
        extra = " (restart-এও একই থাকে)" if name in STABLE else " (browser-এ আগে warning পাতা)" if name in WARNED else ""
        return "✅ " + state["url"] + extra
    note = state.get("note", "")
    if not note or note == "connected":
        return "⏳ সংযোগের অপেক্ষায়"
    return "❌ " + (hint(note) + " | " if hint(note) else "") + note[-110:]


def status_lines():
    """Every method with its state, for the terminal and the admin."""
    methods = [n for n in ORDER if n != "named" or os.getenv("CF_TUNNEL_TOKEN")]
    lines = [(NAMES[name], _state_of(name)[:200]) for name in methods]
    if not token():
        permanent = "❌ বন্ধ → .env-এ CF_API_TOKEN দিন (তখন warning পাতা ছাড়া স্থায়ী লিংক)"
    elif WORKER_STATE["note"]:
        permanent = "⚠️ " + WORKER_STATE["note"]
    elif WORKER_STATE["subdomain"]:
        permanent = f"✅ *.{WORKER_STATE['subdomain']}.workers.dev"
    else:
        permanent = "⏳ চালু হচ্ছে (ওয়েবসাইট চালু হলে তৈরি হবে)"
    lines.append(("Permanent (Cloudflare Worker)", permanent))
    return lines


def show_board(lines=None):
    lines = lines or status_lines()
    working = sum(1 for _, text in lines if text.startswith("✅"))
    live_console.event(f"LINKS  {working} working", [(f"{name}: {text}", None) for name, text in lines])


async def _board_loop(every=15):
    """Print the whole list in the terminal each time something changes."""
    last = None
    while True:
        await asyncio.sleep(every)
        try:
            lines = status_lines()
            if lines != last:
                last = lines
                show_board(lines)
        except Exception as e:   # the terminal must never stop the links
            log.debug("link board: %s", e)
