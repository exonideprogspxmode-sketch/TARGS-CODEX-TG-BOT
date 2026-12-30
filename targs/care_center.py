"""Looks after the bot: auto reply, health check, watchdog and backups."""
import os
import re
import sys
import glob
import time
import html
import shutil
import asyncio
import logging
import difflib
import platform
import threading
import traceback
import collections
from telegram import InlineKeyboardMarkup
from telegram.error import TelegramError
from targs import database
from targs.database import DB, save
from targs.interface import pe, ff, btn, reply_bq, push

log = logging.getLogger("targs_code_bot")

LABEL = "🤖 Auto Reply"
MODES = {"auto": "Only when you are offline", "away": "Always (you are away)", "off": "Off"}
TAG_BN, TAG_EN = "🤖 স্বয়ংক্রিয় উত্তর", "🤖 Automatic reply"
AWAY_DEFAULT = ("ধন্যবাদ মেসেজ করার জন্য। আমি এখন অফলাইনে আছি, দেখলেই উত্তর দেব।\n"
                "Thanks for your message. I am offline now and will answer when I am back.")
MAX_RULES, MAX_INBOX, KEEP_SECONDS = 200, 50, 3 * 86400
# never answered automatically, whatever the rules say
SENSITIVE = re.compile(r"(?i)\b(otp|password|passcode|pin|cvv|verification code|login code)\b|পাসওয়ার্ড|ওটিপি|পিন নম্বর|গোপন নম্বর")
BUILT_IN = (  # (words, Bengali answer, English answer); only for short messages
    (("assalamualaikum", "assalamu alaikum", "আসসালামু আলাইকুম", "সালাম", "salam"),
     "ওয়ালাইকুম আসসালাম। কীভাবে সাহায্য করতে পারি?", "Wa alaikum assalam. How can I help you?"),
    (("hi", "hello", "hey", "হাই", "হ্যালো", "নমস্কার"), "হ্যালো! কীভাবে সাহায্য করতে পারি?", "Hello! How can I help you?"),
    (("thanks", "thank you", "dhonnobad", "ধন্যবাদ"), "আপনাকেও ধন্যবাদ।", "You are welcome."),
    (("are you there", "online", "acho", "achen", "আছেন", "আছো", "আছ"),
     "আমি এখন অফলাইনে। আপনার কথা লিখে রাখুন, দেখেই উত্তর দেব।", "I am offline now. Leave your message and I will answer."),
)
_waiting = {}      # chat id -> task that will answer it
_last_reply = {}   # chat id -> time
_day_count = {}    # (chat id, day) -> automatic replies
_seen_owner = {}   # chat id -> last time the admin wrote there


def store():
    d = DB.setdefault("assistant", {})
    for key, value in (("connections", {}), ("rules", []), ("inbox", []), ("mode", "auto"), ("idle_minutes", 5),
                       ("delay", 15), ("away", ""), ("owner_active", 0), ("away_sent", {}), ("next_id", 1),
                       ("answered", 0)):
        d.setdefault(key, value)
    return d


def _next_id():
    d = store()
    d["next_id"] += 1
    return d["next_id"]


# ------------------------------ understanding ------------------------------
def words(text):
    text = (text or "").lower().translate(str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789"))
    return re.sub(r"[^a-z0-9\u0980-\u09ff]+", " ", text).split()


def is_bengali(text):
    return bool(re.search(r"[\u0980-\u09ff]", text))


def _same(word, key):
    if word == key:
        return True
    bengali = is_bengali(key)
    if len(key) >= (3 if bengali else 4) and word.startswith(key) and len(word) - len(key) <= 3:
        return True   # দাম -> দামটা, price -> prices
    return len(key) >= 4 and difflib.SequenceMatcher(None, word, key).ratio() >= 0.8


def score(message_words, phrase):
    """How strongly one keyword phrase is present; 0 when any of its words is missing."""
    keys = words(phrase)
    if not keys or not all(any(_same(w, k) for w in message_words) for k in keys):
        return 0
    return sum(len(k) for k in keys) + 3 * (len(keys) - 1)


def find_answer(text):
    """(answer, source) for a message, or (None, None) when the bot does not know."""
    found = words(text)
    if not found:
        return None, None
    best, answer = 0, None
    for rule in store()["rules"]:
        points = max((score(found, k) for k in rule["keys"]), default=0)
        if points > best:
            best, answer = points, rule["answer"]
    if answer:
        return answer, "rule"
    if len(found) <= 5:
        for keys, bengali, english in BUILT_IN:
            if any(score(found, k) for k in keys):
                banglish = any(k in ("acho", "achen", "dhonnobad", "salam", "assalamualaikum") for k in found)
                return (bengali if is_bengali(text) or banglish else english), "built-in"
    return None, None


def add_rule(keys_text, answer):
    keys = [k.strip() for k in re.split(r"[,|\n]", keys_text) if words(k)][:20]
    answer = answer.strip()[:1500]
    if not keys or not answer:
        raise ValueError("Write: words, more words => the answer")
    rules = store()["rules"]
    if len(rules) >= MAX_RULES:
        raise ValueError(f"Limit of {MAX_RULES} rules reached. Delete one first.")
    rule = {"id": _next_id(), "keys": keys, "answer": answer}
    rules.append(rule)
    save()
    return rule


# ------------------------------ connection and messages ------------------------------
def _can_reply(connection):
    rights = getattr(connection, "rights", None)
    if rights is not None:
        return bool(getattr(rights, "can_reply", False))
    return bool(getattr(connection, "can_reply", False))


async def on_connection(bot, connection):
    d = store()
    owner = connection.user.id
    if owner not in database.ADMIN_IDS:  # other people's chats are never read or answered
        d["connections"].pop(connection.id, None)
        return
    if not connection.is_enabled:
        d["connections"].pop(connection.id, None)
        save()
        await push(bot, connection.user_chat_id, f"{pe('🔌')} Auto Reply was disconnected from your account.")
        return
    d["connections"][connection.id] = {"owner": owner, "chat": connection.user_chat_id, "reply": _can_reply(connection)}
    save()
    state = "can reply for you" if _can_reply(connection) else "is connected but has NO reply permission. Turn on 'Reply to messages'"
    await push(bot, connection.user_chat_id, f"{pe('✅')} <b>{ff('AUTO REPLY CONNECTED')}</b>\n└── The bot {state}.",
               InlineKeyboardMarkup([[btn("⚙ Auto Reply Settings", "as_home", "primary")]]))


async def _connection(bot, connection_id):
    found = store()["connections"].get(connection_id)
    if found:
        return found
    try:  # connected while this server was offline
        await on_connection(bot, await bot.get_business_connection(connection_id))
    except (TelegramError, AttributeError) as e:
        log.debug("business connection: %s", e)
    return store()["connections"].get(connection_id)


def offline(chat_id, now=None):
    d, now = store(), now or time.time()
    if d["mode"] == "away":
        return True
    idle = d["idle_minutes"] * 60
    # active anywhere recently, or already talking in this chat -> the admin answers personally
    return now - d["owner_active"] >= idle and now - _seen_owner.get(chat_id, 0) >= max(idle, 1800)


def owner_wrote(chat_id):
    now = time.time()
    _seen_owner[chat_id] = now
    d = store()
    if now - d["owner_active"] > 30:
        d["owner_active"] = now
        save()
    task = _waiting.pop(chat_id, None)
    if task:
        task.cancel()


async def on_message(app, message):
    connection = await _connection(app.bot, message.business_connection_id)
    if not connection or getattr(message, "sender_business_bot", None):
        return
    sender, chat_id = message.from_user, message.chat.id
    if sender is None or getattr(sender, "is_bot", False):
        return
    if sender.id == connection["owner"]:
        owner_wrote(chat_id)
        return
    d = store()
    if d["mode"] == "off" or not connection["reply"] or not offline(chat_id):
        return
    old = _waiting.pop(chat_id, None)
    if old:
        old.cancel()
    _waiting[chat_id] = app.create_task(answer_later(app.bot, message, connection, d["delay"]))


async def answer_later(bot, message, connection, delay):
    """Wait a little: if the admin answers first, this task is cancelled."""
    chat_id = message.chat.id
    await asyncio.sleep(delay)
    _waiting.pop(chat_id, None)
    if offline(chat_id):
        await answer(bot, message, connection)


async def _send(bot, connection_id, chat_id, text):
    await bot.send_message(chat_id, text[:4000], business_connection_id=connection_id)


async def answer(bot, message, connection):
    d, now = store(), time.time()
    chat_id = message.chat.id
    text = message.text or message.caption or ""
    name = " ".join(x for x in (message.from_user.first_name, message.from_user.last_name) if x) or str(chat_id)
    day = (chat_id, int(now // 86400))
    if now - _last_reply.get(chat_id, 0) < 20 or _day_count.get(day, 0) >= 25:  # no loops, no spam
        reply, source = None, None
    elif SENSITIVE.search(text):
        reply, source = None, "sensitive"
    else:
        reply, source = find_answer(text)
    if reply is None and source is None and now - d["away_sent"].get(str(chat_id), 0) > 6 * 3600:
        reply, source = d["away"] or AWAY_DEFAULT, "away"
        d["away_sent"] = {k: v for k, v in d["away_sent"].items() if now - v < 6 * 3600}
        d["away_sent"][str(chat_id)] = now
    if reply:
        try:
            await _send(bot, message.business_connection_id, chat_id,
                        f"{reply}\n\n{TAG_BN if is_bengali(reply) else TAG_EN}")
        except TelegramError as e:
            log.warning("auto reply failed: %s", e)
            await push(bot, connection["chat"], f"{pe('⚠️')} Auto reply could not be sent: {html.escape(str(e)[:150])}")
            return
        _last_reply[chat_id] = now
        _day_count[day] = _day_count.get(day, 0) + 1
        d["answered"] += 1
        save()
    if source in ("rule", "built-in"):
        return
    await to_inbox(bot, message, connection, name, text or "[photo / file / voice]", source)


async def to_inbox(bot, message, connection, name, text, source):
    d, now = store(), time.time()
    chat_id = message.chat.id
    recent = any(i["chat"] == chat_id and now - i["ts"] < 600 for i in d["inbox"])
    item = {"id": _next_id(), "chat": chat_id, "conn": message.business_connection_id, "name": name[:60],
            "text": text[:500], "ts": now}
    d["inbox"] = [i for i in d["inbox"] if now - i["ts"] < KEEP_SECONDS][-(MAX_INBOX - 1):] + [item]
    save()
    if recent and source != "sensitive":
        return
    note = "\n└── It asks about a code or password, so nothing was sent." if source == "sensitive" else ""
    await push(bot, connection["chat"], f"{pe('📩')} <b>{html.escape(name[:40])}</b> wrote while you were away\n"
               f"{html.escape(text[:300])}{note}", _item_kb(item))


def _item_kb(item):
    return InlineKeyboardMarkup([[btn("✍ Answer", f"as_ans_{item['id']}", "success"),
                                  btn("✅ Done", f"as_done_{item['id']}")]])


async def intercept(update, context):
    """True for every business update: those never reach the normal bot handlers."""
    connection = getattr(update, "business_connection", None)
    message = getattr(update, "business_message", None)
    if connection is not None:
        await on_connection(context.bot, connection)
    elif message is not None:
        await on_message(context.application, message)
    elif not (getattr(update, "edited_business_message", None) or getattr(update, "deleted_business_messages", None)):
        return False
    return True


# ------------------------------ admin screens ------------------------------
def home_kb():
    mode = store()["mode"]
    mark = lambda m, title: btn(("● " if mode == m else "○ ") + title, f"as_mode_{m}", "success" if mode == m else None)
    return InlineKeyboardMarkup([
        [mark("auto", "Offline only"), mark("away", "Away"), mark("off", "Off")],
        [btn("➕ Add Rule", "as_add", "primary"), btn("📚 Rules", "as_rules")],
        [btn("📩 Inbox", "as_inbox", "primary"), btn("🧪 Test", "as_test")],
        [btn("💬 Away Message", "as_away"), btn("⏱ Timing", "as_timing")],
        [btn("📖 How to Connect", "as_help")],
    ])


async def home(message):
    d = store()
    live = [c for c in d["connections"].values() if c["owner"] in database.ADMIN_IDS]
    status = ("not connected yet, tap How to Connect" if not live
              else "connected" if any(c["reply"] for c in live) else "connected, reply permission is OFF")
    await reply_bq(message, f"{pe('🤖')} <b>{ff('AUTO REPLY')}</b>\n├── Account: {status}\n├── Mode: {MODES[d['mode']]}\n"
                   f"├── Offline after: {d['idle_minutes']} min without your messages\n├── Waits {d['delay']} s before answering\n"
                   f"├── Rules: {len(d['rules'])} | Inbox: {len(d['inbox'])} | Sent: {d['answered']}\n"
                   "└── Runs on your server, no AI service or outside API", reply_markup=home_kb())


HELP = ("1. @BotFather > /mybots > your bot > Bot Settings > turn on Business Mode (also named Secretary Mode)\n"
        "2. Telegram Settings > Chat Automation (or Telegram Business > Chatbots) > type your bot's username > Add\n"
        "3. Choose which chats the bot may see\n"
        "4. Give only 'Reply to messages' (and 'Mark as read' if you like). Do NOT give gift, Stars or profile rights\n"
        "Telegram lets a bot reply only in private chats where the person wrote in the last 24 hours.")


async def on_callback(update, context, data):
    q = update.callback_query
    uid, message = q.from_user.id, q.message
    if uid not in database.ADMIN_IDS:
        await q.answer("Admin only", show_alert=True)
        return
    d = store()
    action, _, arg = data[3:].partition("_")
    if action == "mode" and arg in MODES:
        d["mode"] = arg
        d["owner_active"] = 0
        save()
        await home(message)
    elif action == "home":
        await home(message)
    elif action == "help":
        await reply_bq(message, f"{pe('📖')} <b>{ff('CONNECT YOUR ACCOUNT')}</b>\n{html.escape(HELP)}")
    elif action in ("add", "away", "test", "timing"):
        context.user_data["state"] = "await_as_" + action
        prompt = {"add": "Send: words => answer\nExample: দাম, price, koto taka => আমাদের প্যাকেজ ৳১০ থেকে শুরু",
                  "away": "Send the message for questions the bot does not know (send - for the default)",
                  "test": "Send any message and see what would be answered",
                  "timing": "Send: offline_minutes wait_seconds\nExample: 5 15"}[action]
        await reply_bq(message, f"{pe('✏️')} {html.escape(prompt)}\n└── /cancel to stop")
    elif action == "rules":
        if not d["rules"]:
            await reply_bq(message, f"{pe('📚')} No rules yet. Tap Add Rule.", reply_markup=home_kb())
            return
        shown = d["rules"][-30:]
        lines = [f"├── #{r['id']} <b>{html.escape(', '.join(r['keys'])[:60])}</b>\n│   {html.escape(r['answer'][:80])}" for r in shown]
        buttons = [btn(f"🗑 #{r['id']}", f"as_del_{r['id']}", "danger") for r in shown]
        await reply_bq(message, f"{pe('📚')} <b>{ff('RULES')}</b> ({len(d['rules'])})\n" + "\n".join(lines),
                       reply_markup=InlineKeyboardMarkup([buttons[i:i + 4] for i in range(0, len(buttons), 4)]))
    elif action == "del":
        d["rules"] = [r for r in d["rules"] if str(r["id"]) != arg]
        save()
        await reply_bq(message, f"{pe('🗑')} Rule removed", reply_markup=home_kb())
    elif action == "inbox":
        if not d["inbox"]:
            await reply_bq(message, f"{pe('📭')} Inbox is empty", reply_markup=home_kb())
            return
        for item in d["inbox"][-8:]:
            await push(context.bot, message.chat_id, f"{pe('📩')} <b>{html.escape(item['name'])}</b> "
                       f"({time.strftime('%d %b %H:%M', time.localtime(item['ts']))})\n{html.escape(item['text'])}", _item_kb(item))
    elif action in ("ans", "done", "save"):
        item = next((i for i in d["inbox"] if str(i["id"]) == arg), None)
        if action == "save":
            saved = context.user_data.pop("as_last", None)
            if not saved:
                await q.answer("Nothing to save", show_alert=True)
                return
            add_rule(re.sub(r"[,|\n]+", " ", saved[0]), saved[1])
            await reply_bq(message, f"{pe('💾')} Saved. The bot will answer this itself next time.", reply_markup=home_kb())
        elif not item:
            await q.answer("Already handled", show_alert=True)
        elif action == "done":
            d["inbox"].remove(item)
            save()
            await q.answer("Removed")
        else:
            context.user_data.update(state="await_as_answer", as_item=item["id"])
            await reply_bq(message, f"{pe('✍️')} Send your answer to <b>{html.escape(item['name'])}</b>\n└── /cancel to stop")


async def on_text(update, context, state, text):
    m, d = update.message, store()
    step = state[len("await_as_"):]
    try:
        if step == "add":
            keys, sep, value = text.partition("=>")
            if not sep:
                raise ValueError("Write: words, more words => the answer")
            rule = add_rule(keys, value)
            context.user_data["state"] = None
            await reply_bq(m, f"{pe('✅')} Rule #{rule['id']} saved", reply_markup=home_kb())
        elif step == "away":
            d["away"] = "" if text.strip() == "-" else text.strip()[:1500]
            save()
            context.user_data["state"] = None
            await reply_bq(m, f"{pe('✅')} Away message saved", reply_markup=home_kb())
        elif step == "timing":
            parts = text.split()
            if len(parts) != 2 or not all(p.isdigit() for p in parts):
                raise ValueError("Send two numbers, example: 5 15")
            d["idle_minutes"], d["delay"] = min(1440, int(parts[0])), min(600, int(parts[1]))
            save()
            context.user_data["state"] = None
            await home(m)
        elif step == "test":
            if SENSITIVE.search(text):
                result = "Nothing is sent (code/password question). You get a notice."
            else:
                reply, source = find_answer(text)
                result = f"{source}:\n{reply}" if reply else f"Unknown. Away message is sent:\n{d['away'] or AWAY_DEFAULT}"
            await reply_bq(m, f"{pe('🧪')} {html.escape(result)}\n└── Send another, or /cancel")
        elif step == "answer":
            item = next((i for i in d["inbox"] if i["id"] == context.user_data.get("as_item")), None)
            context.user_data["state"] = None
            if not item:
                raise ValueError("That message is no longer in the inbox")
            await _send(context.bot, item["conn"], item["chat"], text)
            owner_wrote(item["chat"])
            d["inbox"].remove(item)
            save()
            context.user_data["as_last"] = (item["text"], text)
            await reply_bq(m, f"{pe('✅')} Sent to {html.escape(item['name'])}",
                           reply_markup=InlineKeyboardMarkup([[btn("💾 Save as rule", "as_save", "primary")]]))
    except ValueError as e:
        await reply_bq(m, f"{pe('❌')} {html.escape(str(e))}\n└── Try again or /cancel")
    except TelegramError as e:
        await reply_bq(m, f"{pe('❌')} Telegram refused: {html.escape(str(e)[:200])}\n└── Replies work only within 24 hours")


# ========================= health, watchdog and backups =========================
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
    path = os.path.join(database.DATA_DIR, "bot.lock")
    _lock_file = open(path, "a")
    try:
        fcntl.flock(_lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print(f"\033[1;32m┌─● {database.BRAND}: this bot is already running (lock: {path}).\n└─● Stop the other copy first.\033[0m")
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
    limit = limit or database._int("WATCHDOG_SECONDS", 300)
    if limit <= 0:
        return

    def watch():
        while True:
            time.sleep(30)
            if frozen(limit):
                log.critical("bot did not respond for %d s, restarting", limit)
                for step in (cleanup, database.flush):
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
    if not database._flag("AUTO_BACKUP") or now - state.get("sent_backup", 0) < 86400:
        return False
    path = os.path.join(database.DATA_DIR, "daily_backup.db")
    sent = False
    try:
        database.snapshot(path)
        for admin in database.ADMIN_IDS:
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
    ours = [f for f in frames if f.filename.startswith(database.BASE_DIR)]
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
    for secret in (database.BOT_TOKEN,):
        text = text.replace(secret, "***") if secret else text
    for admin in database.ADMIN_IDS:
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
    from targs import hosting_engine
    mark = lambda ok: "✅" if ok else "⚠️"
    backups = sorted(glob.glob(os.path.join(database.BACKUPS_DIR, "targs_code_*.db")))
    age = f"{(time.time() - os.path.getmtime(backups[-1])) / 3600:.1f} h ago" if backups else "none yet"
    free = shutil.disk_usage(database.DATA_DIR).free // 1048576
    hosted = list(DB["hosted_bots"].values())
    programs = list(hosting_engine.store()["bots"].values())
    tools = {"Node.js": "node", "npm": "npm", "PHP": "php", "Go": "go", "Java": "java", "C/C++": "cc", "Ruby": "ruby",
             "cloudflared (links)": "cloudflared", "ssh (backup links)": "ssh"}
    missing = [name for name, exe in tools.items() if not shutil.which(exe)]
    connected = [c for c in store()["connections"].values() if c["reply"]]
    lines = [
        f"├── Python {platform.python_version()}, bot memory {memory_mb():.0f} MB",
        f"├── {mark(job_queue)} Timers (JobQueue)" + ("" if job_queue else ': pip install "python-telegram-bot[job-queue]"'),
        f"├── {mark(free > 300)} Free disk {free} MB",
        f"├── {mark(bool(backups))} Local backup: {age}, {len(backups)} kept",
        f"├── {mark(not missing)} Missing tools: {', '.join(missing) or 'none'}",
        f"├── {mark(hosting_engine.SANDBOX != 'none')} Sandbox: {hosting_engine.SANDBOX}"
        + ("" if hosting_engine.SANDBOX != "none" else " (approve only code you have read)"),
        f"├── Hosted bots: {sum(b['status'] == 'running' for b in hosted)} running, "
        f"{sum(b['status'] == 'crashed' for b in hosted)} crashed",
        f"├── Premium: {sum(b['status'] == 'running' for b in programs)} running, "
        f"{sum(b['status'] == 'crashed' for b in programs)} crashed",
        f"├── Web: {hosting_engine.web_status()}",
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
