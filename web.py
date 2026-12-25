"""Public links for Premium projects: one small web server that serves static sites and
forwards visitors to each running web program. Uses only the Python standard library."""
import os, re, ssl, sys, gzip, time, shutil, socket, asyncio, logging, secrets, mimetypes, ipaddress
from urllib.parse import unquote, urlsplit
from email.utils import formatdate
import core
from core import DB, save

log = logging.getLogger("targs_code_bot")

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
_tunnel = None
tunnel_url = ""
tunnel_note = ""
_tunnel_task = None
on_address = None  # called when a new public address appears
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
    return (settings().get("url") or os.getenv("PUBLIC_URL", "") or tunnel_url).strip().rstrip("/")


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


def url_of(slug):
    if domain():
        return f"https://{slug}.{domain()}/"
    if base_url():
        return f"{base_url()}/{slug}/"
    ip = ip_address()
    if ip and cert_ready:
        return f"https://{ip}{'' if HTTPS_PORT == 443 else f':{HTTPS_PORT}'}/{slug}/"
    return f"http://{ip or lan_ip()}{'' if PORT == 80 else f':{PORT}'}/{slug}/"


def is_public():
    return bool(domain() or base_url() or ip_address())


def base_path(slug):
    return "" if domain() else f"/{slug}"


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


async def is_open(port):
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection("127.0.0.1", port), 0.5)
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
    import premium
    taken |= {s.port for i, s in premium.SESSIONS.items() if i != rec["id"]}
    for port in [port_of(rec), *sorted(session.ports)]:
        if 1024 <= port < 65536 and port not in taken and port not in session.busy and await is_open(port):
            session.port = port
            return port
    return None


# ------------------------------ responses ------------------------------
def page(title, note):
    return (f"<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
            f"<title>{title}</title><body style='font-family:system-ui;text-align:center;padding:20vh 20px'>"
            f"<h2>{title}</h2><p>{note}</p>").encode()


def reply(writer, status, body=b"", headers=(), kind="text/html; charset=utf-8", head=False):
    lines = [f"HTTP/1.1 {status}", f"Content-Type: {kind}", f"Content-Length: {len(body)}",
             "Connection: close", "X-Content-Type-Options: nosniff", *headers]
    writer.write(("\r\n".join(lines) + "\r\n\r\n").encode("latin-1"))
    if not head:
        writer.write(body)


def blocked_path(path):
    """Hidden files (.env, .git) and databases are never served, whatever the program does."""
    parts = [p for p in unquote(path).replace("\\", "/").split("/") if p]
    if any(p == ".." or (p.startswith(".") and p != ".well-known") for p in parts):
        return True
    return bool(parts) and os.path.splitext(parts[-1])[1].lower() in {".db", ".sqlite", ".sqlite3", ".session", ".env"}


async def serve_static(writer, rec, path, headers, method, extra):
    import premium
    if method not in ("GET", "HEAD"):
        reply(writer, "405 Method Not Allowed", page("Not allowed", "This site only shows pages."))
        return
    root = os.path.dirname(os.path.join(premium.project_of(rec), rec["main"]))
    name = unquote(path).lstrip("/")
    target = os.path.normpath(os.path.join(root, name))
    if target != root and not target.startswith(root + os.sep):
        target = root
    if os.path.isdir(target):
        if name and not path.endswith("/"):
            reply(writer, "301 Moved Permanently", headers=[f"Location: {base_path(rec['slug'])}{path}/", *extra])
            return
        target = os.path.join(target, "index.html")
    if not os.path.exists(target) and not os.path.splitext(target)[1]:
        target = os.path.join(root, "index.html")  # single page apps handle their own routes
    if os.path.splitext(target)[1].lower() in PRIVATE_EXT:
        target = ""
    try:
        if not os.path.isfile(target):
            raise OSError
        f = premium.open_inside(rec, target)
    except (OSError, ValueError, premium.PremiumError):
        reply(writer, "404 Not Found", page("404", "Page not found."), extra)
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
                 "Connection: close", "X-Content-Type-Options: nosniff", *common]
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


async def forward(reader, writer, rec, port, method, target, headers, peer):
    slug = rec["slug"]
    back_reader, back_writer = await asyncio.wait_for(asyncio.open_connection("127.0.0.1", port, limit=65536), 5)
    upload = None
    try:
        names = dict((k.lower(), v) for k, v in headers)
        websocket = names.get("upgrade", "").lower() == "websocket"
        skip = {"connection", "keep-alive", "proxy-connection", "cookie", "x-forwarded-proto", "x-forwarded-host",
                "x-forwarded-prefix"}
        out = [f"{method} {target} HTTP/1.1", *(f"{k}: {v}" for k, v in headers if k.lower() not in skip)]
        cookie = "; ".join(c for c in names.get("cookie", "").split("; ") if c and not c.startswith("tc_site="))
        if cookie:
            out.append(f"Cookie: {cookie}")
        out += [f"Connection: {'Upgrade' if websocket else 'close'}", f"X-Forwarded-Host: {names.get('host', '')}",
                f"X-Forwarded-Proto: {'https' if writer.get_extra_info('ssl_object') or domain() or base_url().startswith('https') else 'http'}",
                f"X-Forwarded-Prefix: {base_path(slug)}"]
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
            if base_path(slug):  # keep redirects and cookies inside this project's own path
                if low == "location" and value.startswith("/") and not value.startswith(("//", f"/{slug}")):
                    value = f"/{slug}{value}"
                if low == "set-cookie":
                    value = re.sub(r"(?i);\s*(domain|path)=[^;]*", "", value) + f"; Path=/{slug}/"
            lines.append(f"{key}: {value}")
        if not websocket:
            lines.append("Connection: close")
            if base_path(slug):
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
        slug, inner, addressed = route(target, headers)
        if not slug:
            if target == "/":
                reply(writer, "200 OK", b"OK", kind="text/plain", head=head)
            else:
                reply(writer, "404 Not Found", page("404", "Nothing here."), head=head)
            return
        rec = next((r for r in bots().values() if r.get("slug") == slug), None)
        if not rec:
            reply(writer, "404 Not Found", page("404", "Nothing here."), head=head)
            return
        if addressed and base_path(slug) and (inner == "" or inner.startswith("?")):
            reply(writer, "301 Moved Permanently", headers=[f"Location: /{slug}/{inner}"])
            return
        import premium
        session = premium.SESSIONS.get(rec["id"])
        if rec["status"] != "running" or (rec.get("runtime") != "static" and not session):
            starting = rec["status"] in ("running", "installing")
            reply(writer, "503 Service Unavailable", page("Starting..." if starting else "Offline",
                  "Reload in a moment." if starting else "This site is not running now."), head=head)
            return
        if blocked_path(urlsplit("http://x" + inner).path):
            reply(writer, "404 Not Found", page("404", "Page not found."), head=head)
            return
        length = headers.get("content-length", "0")
        if not length.isdigit() or int(length) > MAX_BODY:
            reply(writer, "413 Payload Too Large", page("Too large", "The upload is too large."))
            return
        if _total.locked() or _per_site.get(slug, 0) >= 60:
            reply(writer, "503 Service Unavailable", page("Busy", "Too many visitors. Try again."), head=head)
            return
        async with _total:
            _per_site[slug] = _per_site.get(slug, 0) + 1
            try:
                if rec.get("runtime") == "static":
                    extra = [f"Set-Cookie: tc_site={slug}; Path=/; SameSite=Lax"] if base_path(slug) else []
                    await serve_static(writer, rec, urlsplit("http://x" + inner).path, headers, method, extra)
                    return
                port = await find_port(rec, session)
                if not port:
                    reply(writer, "503 Service Unavailable", page("Starting...", "Reload in a moment."), head=head)
                    return
                peer = (writer.get_extra_info("peername") or ["?"])[0]
                await forward(reader, writer, rec, port, method, inner or "/", pairs, peer)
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
    return os.path.join(core.DATA_DIR, "https")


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


def status():
    https = f"HTTPS: {cert_note or 'starting'}" if https_wanted() else "HTTPS: off (set WEB_HTTPS=1)"
    tunnel = f"\nTunnel: {tunnel_note or 'starting'}" if tunnel_wanted() else ""
    return f"Link form: {url_of('targs-codex-xxxxxxxx')}\n{https}{tunnel}"


# ------------------------------ lifecycle ------------------------------
def tunnel_wanted():
    """WEB_TUNNEL: auto (default) opens one only when there is no other public address; 1 always; 0 never."""
    mode = os.getenv("WEB_TUNNEL", "auto").lower()
    if mode == "0" or domain() or settings().get("url") or os.getenv("PUBLIC_URL"):
        return False
    return mode == "1" or not ip_address()


def providers():
    """Link services that can run here, best first."""
    found = ["cloudflared"] if shutil.which("cloudflared") else []
    if shutil.which("ssh") and os.getenv("WEB_TUNNEL_BACKUP", "1") != "0":
        found.append("ssh")
    return found


def _tunnel_command(provider):
    if provider == "cloudflared":
        return ["cloudflared", "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{PORT}"]
    hosts = os.path.join(core.DATA_DIR, "ssh_known_hosts")
    return ["ssh", "-T", "-o", "StrictHostKeyChecking=accept-new", "-o", f"UserKnownHostsFile={hosts}",
            "-o", "ServerAliveInterval=30", "-o", "ExitOnForwardFailure=yes", "-o", "BatchMode=yes",
            "-R", f"80:127.0.0.1:{PORT}", "nokey@localhost.run"]


def _announce(address, provider):
    global tunnel_url, tunnel_note
    tunnel_url, tunnel_note = address, f"connected ({'cloudflared' if provider == 'cloudflared' else 'backup: localhost.run'})"
    log.info("public address: %s", tunnel_url)
    if on_address and settings().get("last_tunnel") != address:
        settings()["last_tunnel"] = address
        save()
        asyncio.ensure_future(on_address())


async def _tunnel_once(provider="cloudflared"):
    """Run one link program until it exits. It only makes outgoing connections, so no public IP is needed."""
    global _tunnel, tunnel_url, tunnel_note
    proc = _tunnel = await asyncio.create_subprocess_exec(
        *_tunnel_command(provider), stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
    address = ""
    try:
        while True:
            line = await proc.stdout.readline()
            if not line:
                break
            if provider == "cloudflared":
                found = re.search(rb"https://(?!api\.)[a-z0-9-]+\.trycloudflare\.com", line)
                if found:
                    address = found.group().decode()
                if address and not tunnel_url and b"Registered tunnel connection" in line:
                    _announce(address, provider)
                elif not tunnel_url and b"ERR" in line:
                    tunnel_note = line.decode("utf-8", "replace").strip()[-200:]
            else:
                found = re.search(rb"https://[a-z0-9-]+\.(?:lhr\.life|localhost\.run)\b", line)
                if found and b"admin.localhost.run" not in found.group() and found.group().decode() != tunnel_url:
                    _announce(found.group().decode(), provider)
                elif not tunnel_url and line.strip():
                    tunnel_note = line.decode("utf-8", "replace").strip()[-200:]
        await proc.wait()
    finally:
        tunnel_url = ""
        if proc.returncode is None:
            proc.terminate()


async def _tunnel_loop():
    """Keep a link alive: a service that drops quickly is swapped for the next one."""
    global tunnel_note
    delay, turn = 5, 0
    while True:
        started = time.time()
        available = providers()
        if tunnel_wanted() and available:
            provider = available[turn % len(available)]
            try:
                await _tunnel_once(provider)
            except (OSError, ValueError) as e:
                tunnel_note = str(e)[:200]
            if time.time() - started > 300:
                delay, turn = 5, 0   # it worked for a while: go back to the first choice
            else:
                delay, turn = min(delay * 2, 600), turn + 1
            log.warning("public address lost (%s), retrying in %ss. %s", provider, delay, tunnel_note)
        await asyncio.sleep(delay)


async def wait_address(seconds=25):
    """Give the tunnel a moment at startup, so programs get the right PUBLIC_URL."""
    for _ in range(seconds * 2):
        if not _tunnel_task or tunnel_url or not tunnel_wanted():
            return
        await asyncio.sleep(0.5)


async def start_server():
    global _server, _tunnel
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
    global _tunnel_task, tunnel_note
    if providers():
        _tunnel_task = asyncio.ensure_future(_tunnel_loop())
    elif tunnel_wanted():
        tunnel_note = "no link program installed (Termux: pkg install cloudflared openssh)"
        log.warning("links work only on this Wi-Fi: %s", tunnel_note)


def stop_server():
    global _server, _tunnel, _tls_server, _cert_task, cert_ready, _tunnel_task, tunnel_url
    for server in (_server, _tls_server):
        if server:
            server.close()
    _server = _tls_server = None
    cert_ready = False
    if _cert_task:
        _cert_task[0].cancel()
        _cert_task = None
    if _tunnel_task:
        _tunnel_task.cancel()
    if _tunnel and _tunnel.returncode is None:
        try:
            _tunnel.terminate()
        except ProcessLookupError:
            pass
    _tunnel = _tunnel_task = None
    tunnel_url = ""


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
