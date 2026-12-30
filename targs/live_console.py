"""The terminal: every request, event and log line as a green tree, printed as it happens.

TERMINAL_COLOR=0 turns colour off, TERMINAL_LIVE=0 hides the request blocks,
TERMINAL_STATUS_SECONDS sets how often the status block is printed (0 = never).
"""
import os
import re
import sys
import time
import asyncio
import logging
import itertools
import contextvars
from telegram import Update
from telegram.ext import Application
from telegram.request import HTTPXRequest
from targs import database
from targs.database import DB

log = logging.getLogger("targs_code_bot")
GREENS = (34, 40, 46, 76, 82, 83, 48, 114, 118, 120, 156)      # only greens, a new one for every block
TOKEN_RE = re.compile(r"\d{6,12}:[A-Za-z0-9_-]{30,}|Bearer\s+\S+|ya29\.[\w.-]+")
CALLS = contextvars.ContextVar("targs_calls", default=None)    # Telegram calls made for the current request
STATS = {"started": time.time(), "requests": 0, "errors": 0, "shown": 0, "ping_ms": None}
_shade = itertools.cycle(GREENS)
_names = {"labels": set()}


def _flag(name, default="1"):
    return os.getenv(name, default).strip() not in ("0", "false", "off", "")


def colour_on():
    forced = os.getenv("TERMINAL_COLOR", "").strip()
    if forced:
        return forced not in ("0", "false", "off")
    return "NO_COLOR" not in os.environ and bool(getattr(sys.stdout, "isatty", lambda: False)())


def clean(value):
    """One safe line: no tokens, no terminal control characters from user text."""
    text = TOKEN_RE.sub("[hidden]", str(value))
    return "".join(c if c.isprintable() else " " for c in text)[:220]


def tree(rows):
    """rows: [(line, line below it or None), ...] drawn as one tree."""
    out = []
    for i, (main, sub) in enumerate(rows):
        first, last = i == 0, i == len(rows) - 1 and i > 0
        out.append(("┌─● " if first else "└─● " if last else "├─● ") + clean(main))
        if sub is not None:
            out.append(("   " if last else "│ ") + "└─● " + clean(sub))
    return "\n".join(out)


def block(rows):
    text = tree(rows)
    if colour_on():
        text = f"\033[1;38;5;{next(_shade)}m{text}\033[0m"
    try:
        print(text, flush=True)
    except (OSError, ValueError, UnicodeError):
        try:
            print(text.encode("ascii", "replace").decode(), flush=True)
        except (OSError, ValueError):
            pass


def now():
    return time.strftime("%H:%M:%S")


def event(title, rows):
    """Something changed (payment, restore, delivery): print it at once."""
    block([(f"{now()}  {title}", None)] + list(rows))


class TreeLogHandler(logging.Handler):
    def emit(self, record):
        try:
            lines = record.getMessage().splitlines() or [""]
            if record.exc_info:
                lines += logging.Formatter().formatException(record.exc_info).splitlines()
                kind, error = record.exc_info[0], record.exc_info[1]
                if kind is not None:    # the reason, readable without scrolling through the traceback
                    lines.insert(1, f"reason: {kind.__name__}: {error}")
            if len(lines) > 40:        # the end of a traceback is the part that matters
                lines = lines[:8] + [f"... {len(lines) - 36} lines left out ..."] + lines[-28:]
            rows = [(f"{now()}  {record.levelname}", None)]
            rows += [(line, None) for line in lines]
            block(rows)
        except Exception:  # printing must never stop the bot
            self.handleError(record)


def install():
    root = logging.getLogger()
    root.handlers = [TreeLogHandler()]
    root.setLevel(logging.INFO)
    logging.getLogger("httpx").setLevel(logging.WARNING)        # its INFO lines contain the bot token
    logging.getLogger("apscheduler").setLevel(logging.WARNING)  # one line per job run would hide everything else


class TimedRequest(HTTPXRequest):
    """Times every Telegram call, which is the network speed shown in the terminal."""

    async def do_request(self, url, method, *args, **kwargs):
        name, started, ok = url.rsplit("/", 1)[-1], time.perf_counter(), False
        try:
            result = await super().do_request(url, method, *args, **kwargs)
            ok = result[0] < 400
            return result
        finally:
            spent = int((time.perf_counter() - started) * 1000)
            if ok:
                STATS["ping_ms"] = spent
            calls = CALLS.get()
            if calls is not None:
                calls.append((name, spent, ok))


def labels(known):
    """The menu buttons, so that only their texts are printed and never what people type."""
    _names["labels"] = set(known)


def describe(update):
    if update.callback_query:
        return "button " + str(update.callback_query.data)
    if update.pre_checkout_query:
        return f"Stars checkout {update.pre_checkout_query.total_amount}"
    if update.chat_join_request:
        return "join request"
    if update.my_chat_member:
        return "bot added or removed in a chat"
    if any(getattr(update, n, None) for n in ("business_connection", "business_message", "edited_business_message")):
        return "auto reply chat"
    m = update.effective_message
    if m is None:
        return "update"
    if getattr(m, "successful_payment", None):
        return f"Stars paid {m.successful_payment.total_amount}"
    if getattr(m, "contact", None):
        return "phone number shared"
    if getattr(m, "document", None):
        return "file upload"
    if getattr(m, "photo", None):
        return "photo"
    text = getattr(m, "text", None) or ""
    if text.startswith("/"):
        return text.split()[0]
    if text in _names["labels"]:
        return "menu " + text
    return f"typed message ({len(text)} characters)" if text else "message"


def _money(uid):
    wallets = DB.get("premium", {}).get("users", {})
    return (DB["coins"].get(str(uid), 0), round(wallets.get(str(uid), {}).get("coins", 0), 3),
            DB["vip"].get(str(uid), 0) > time.time())


def _income():
    since = time.time() - 86400
    requests = DB.get("pay", {}).get("requests", [])
    return (sum(1 for r in requests if r["status"] == "pending"),
            sum(r["taka"] for r in requests if r["status"] == "approved" and r.get("done", 0) >= since),
            sum(p["stars"] for p in DB["star_payments"] if p["ts"] >= since))


def request_block(number, what, user, before, calls, spent):
    failed = [c for c in calls if not c[2]]
    errors = [c[0] for c in failed if c[1] is None]
    sent = [c for c in calls if c[1] is not None]
    counts = {}
    for name, _, _ in sent:
        counts[name] = counts.get(name, 0) + 1
    uid = getattr(user, "id", None)
    who = f"{getattr(user, 'first_name', '')} @{getattr(user, 'username', None) or '-'} ({uid})" if uid else "unknown"
    status = f"FAILED: {', '.join(errors)}" if errors else "OK, but a send failed" if failed else "OK"
    rows = [(f"{now()}  REQUEST #{number}: {what}", f"from {who}"),
            (f"status: {status}", "result: " + (", ".join(f"{n} x{c}" for n, c in counts.items()) or "nothing sent")),
            (f"network: Telegram {sum(c[1] for c in sent) // len(sent) if sent else STATS['ping_ms'] or '?'} ms",
             f"request took {spent} ms")]
    if uid:
        after = _money(uid)
        change = f"  (was {before[0]})" if before and before[0] != after[0] else ""
        rows.append((f"coins {after[0]}{change}  premium {after[1]:g}", f"VIP {'yes' if after[2] else 'no'}"))
    pending, taka, stars = _income()
    rows.append((f"payments waiting {pending}  |  last 24h Tk {taka}, {stars} Stars", f"users {len(DB['users'])}"))
    return rows


class ConsoleApplication(Application):
    """Application that prints one block for every request it handles."""

    async def process_update(self, update):
        if not isinstance(update, Update) or not _flag("TERMINAL_LIVE"):
            return await super().process_update(update)
        calls = []
        token = CALLS.set(calls)
        what = describe(update)
        user = None if what == "auto reply chat" else update.effective_user
        before = _money(user.id) if user else None
        started = time.perf_counter()
        try:
            await super().process_update(update)
        finally:
            CALLS.reset(token)
            STATS["requests"] += 1
            try:
                block(request_block(STATS["requests"], what, user, before, calls,
                                    int((time.perf_counter() - started) * 1000)))
            except Exception as e:  # the terminal must never break the bot
                log.debug("console: %s", e)

    async def process_error(self, update, error, *args, **kwargs):
        STATS["errors"] += 1
        calls = CALLS.get()
        if calls is not None:
            calls.append((type(error).__name__, None, False))
        return await super().process_error(update, error, *args, **kwargs)


def memory_mb():
    try:
        with open("/proc/self/status") as fh:
            return next(int(line.split()[1]) // 1024 for line in fh if line.startswith("VmRSS"))
    except (OSError, StopIteration, ValueError, IndexError):
        return 0


def status_rows(cloud):
    up = int(time.time() - STATS["started"])
    pending, taka, stars = _income()
    today = time.time() - 86400
    active = sum(1 for p in DB["profiles"].values() if p.get("last_seen", 0) >= today)
    running = sum(1 for b in DB["hosted_bots"].values() if b.get("status") == "running")
    running += sum(1 for b in DB.get("premium", {}).get("bots", {}).values() if b.get("status") == "running")
    tickets = sum(1 for t in DB["tickets"] if t.get("status") == "open")
    fresh, STATS["shown"] = STATS["requests"] - STATS["shown"], STATS["requests"]
    return [(f"{now()}  STATUS  up {up // 3600}h {up % 3600 // 60}m", f"memory {memory_mb()} MB"),
            (f"network: Telegram {STATS['ping_ms'] if STATS['ping_ms'] is not None else '?'} ms",
             f"requests {STATS['requests']} (+{fresh}), errors {STATS['errors']}"),
            (f"users {len(DB['users'])}, active today {active}", f"running bots {running}, open tickets {tickets}"),
            (f"payments waiting {pending}", f"last 24h Tk {taka}, {stars} Stars"),
            (f"Firebase: {cloud}", f"version {database.VERSION}")]


async def status_loop(bot, cloud_state):
    """A status block at a steady pace, with a fresh network measurement each time."""
    every = database._int("TERMINAL_STATUS_SECONDS", 30)
    if every <= 0:
        return
    while True:
        await asyncio.sleep(max(5, every))
        try:
            await bot.get_me()
        except Exception:
            STATS["ping_ms"] = None
        try:
            block(status_rows(cloud_state()))
        except Exception as e:
            log.debug("status: %s", e)
