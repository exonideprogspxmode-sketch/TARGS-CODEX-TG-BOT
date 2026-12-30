"""Everything a person does in Telegram: menus, buttons, commands, files, groups."""
import io
import re
import os
import html
import time
import shutil
import random
import string
import secrets
import asyncio
import logging
import tempfile
import zipfile
import hashlib
import json
import csv
import math
from collections import Counter, defaultdict, deque
from telegram import Update, ChatMember, InlineKeyboardMarkup, LabeledPrice, ReplyKeyboardMarkup, KeyboardButton
from telegram.ext import ContextTypes, ApplicationHandlerStop
from telegram.constants import ChatType, ParseMode
from telegram.error import RetryAfter, TimedOut, NetworkError, TelegramError, BadRequest, Forbidden
from targs import database
from targs import link_gateway
from targs import hosting_engine
from targs import interface
from targs import care_center
from targs import cloud_vault
from targs import order_desk
from targs.order_desk import AMOUNTS, METHODS, NUMBER_RE, pay, methods, wallets, pay_home, pay_amounts, pay_number, pay_submit, my_payments
from targs.database import BRAND, ADMIN_IDS, GROUP_MAX_PER_USER, GROUP_AUTO_DELETE_LINKS, GROUP_AUTO_DELETE_FILES, GROUP_DELETE_MENTIONS, GROUP_ABUSE_THRESHOLD, GROUP_ABUSE_WINDOW_SEC, GROUP_REPORT_TO_ADMINS, DB, save, coins_of, add_coins, is_vip, rating_of, touch_user, DEVELOPER, VERSION, VIP_PRICE, VIP_DAYS, BROADCAST_CONCURRENCY, BROADCAST_DELAY, STARS_ENABLED, STAR_VIP_PRICE, STAR_COIN_PACKS, STAR_HOSTING_PLANS, admin_log, new_file_code, vip_expiry, grant_vip, rate_file, add_ticket, close_ticket, atomic_restore, hosting_seconds_of, add_hosting_seconds, user_bots, find_by_username
from targs.interface import pe, ff, btn, bq, footer, reply_bq, push, rating_row, main_inline, admin_inline, confirm_kb



# ============================== SERVICES ==============================
log = logging.getLogger("targs_code_bot")

def is_admin(uid): return uid in ADMIN_IDS
DEVICES=[{"brand":"Xiaomi","model":"2312DRAABI","soc":"Dimensity 7200","gpu":"Mali-G610","res":"2400x1080","dpi":"440","ram":8192,"storage":262144},
{"brand":"OnePlus","model":"CPH2613","soc":"Snapdragon 8 Gen 2","gpu":"Adreno 740","res":"2772x1240","dpi":"450","ram":16384,"storage":524288},
{"brand":"Samsung","model":"SM-S918B","soc":"Snapdragon 8 Gen 2","gpu":"Adreno 740","res":"3088x1440","dpi":"500","ram":12288,"storage":524288}]
COUNTRIES=[{"country":"Bangladesh","city":"Dhaka","carrier":"Grameenphone","tz":"Asia/Dhaka","locale":"en_BD"},
{"country":"India","city":"Kolkata","carrier":"Jio","tz":"Asia/Kolkata","locale":"en_IN"},
{"country":"Indonesia","city":"Jakarta","carrier":"Telkomsel","tz":"Asia/Jakarta","locale":"id_ID"}]
def make_profile():
    d,c=random.choice(DEVICES),random.choice(COUNTRIES)
    return {**d,**c,"android":random.choice([("14",34),("13",33),("15",35)])}
def format_profile(fp,i=None,total=None):
    head=f"{pe()} <b>{ff('TARGS CODE DEVICE PROFILE')}</b>"+(f" <b>[{i}/{total}]</b>" if i else "")
    return f"{head}\n├── {pe()} <b>Model:</b> {fp['brand']} {fp['model']}\n├── {pe()} <b>SoC:</b> {fp['soc']} | <b>GPU:</b> {fp['gpu']}\n├── {pe()} <b>Display:</b> {fp['res']} @ {fp['dpi']} DPI\n├── {pe()} <b>RAM:</b> {fp['ram']} MB | <b>Storage:</b> {fp['storage']} MB\n├── {pe()} <b>Android:</b> {fp['android'][0]} / API-{fp['android'][1]}\n├── {pe()} <b>Network:</b> {fp['carrier']}\n└── {pe()} <b>Location:</b> {fp['city']}, {fp['country']} | {fp['locale']} | {fp['tz']}"
async def do_generate(message,total,context):
    total=max(1,min(int(total),50))
    batch=[make_profile() for _ in range(total)]
    DB["total_generated"]+=total; save(); context.user_data["last_batch"]=batch
    text="\n\n".join(format_profile(fp,i,total) if total>1 else format_profile(fp) for i,fp in enumerate(batch,1))
    kb=InlineKeyboardMarkup([[btn("🔁 Again",f"gen_{total}","success"),btn("📤 Export JSON","export","primary")]])
    await reply_bq(message,text,reply_markup=kb)
    return batch
async def bot_username(context):
    if "bot_username" not in context.bot_data:
        context.bot_data["bot_username"]=(await context.bot.get_me()).username
    return context.bot_data["bot_username"]
async def file_link(context,code): return f"https://t.me/{await bot_username(context)}?start=file_{code}"
async def refer_link(context,uid): return f"https://t.me/{await bot_username(context)}?start=ref_{uid}"
# ---------------- force join ----------------
# "in" / "out" / "kicked" = Telegram answered; "broken" = the bot itself cannot check this
# channel (admin must fix it); "retry" = a network problem just now.
NOT_THERE = ("user not found", "member not found", "participant_id_invalid", "user_id_invalid")
JOIN_STRICT = os.getenv("FORCE_JOIN_STRICT", "0") == "1"   # 1 = block users while a channel is misconfigured
_channel_alerts = {}


def channel_keys(channel):
    """Every way this channel can be named: saved id/@username and the numeric id."""
    return {str(v).strip().casefold() for v in (channel.get("chat_id"), channel.get("id")) if v}


def channel_name(channel, number=None):
    name = channel.get("title") or (str(channel.get("chat_id", "")) if str(channel.get("chat_id", "")).startswith("@") else "")
    return name or (f"Channel {number}" if number else str(channel.get("chat_id")))


def requested(user_id, channel):
    sent = {str(x).strip().casefold() for x in DB["join_requests"].get(str(user_id), [])}
    return bool(sent & channel_keys(channel))


def forget_request(user_id, channel):
    sent = DB["join_requests"].get(str(user_id))
    if not sent:
        return
    keys = channel_keys(channel)
    kept = [x for x in sent if str(x).strip().casefold() not in keys]
    if len(kept) != len(sent):
        DB["join_requests"][str(user_id)] = kept
        save()


async def member_state(bot, channel, user_id):
    try:
        member = await bot.get_chat_member(channel["chat_id"], user_id)
    except (BadRequest, Forbidden) as e:   # before TelegramError: BadRequest is also a NetworkError
        if any(sign in str(e).lower() for sign in NOT_THERE):
            return "out", ""
        return "broken", str(e)
    except TelegramError as e:
        return "retry", str(e)
    if member.status in ("member", "administrator", "creator"):
        return "in", ""
    if member.status == "restricted":
        return ("in" if getattr(member, "is_member", False) else "out"), ""
    return ("kicked" if member.status in ("kicked", "banned") else "out"), ""


async def channel_alert(bot, channel, reason):
    """Tell the admin what is wrong with a channel, at most every 6 hours."""
    key = str(channel.get("chat_id"))
    if time.time() - _channel_alerts.get(key, 0) < 6 * 3600:
        return
    _channel_alerts[key] = time.time()
    effect = "Users are blocked until this is fixed." if JOIN_STRICT else "Until then users are let through without this check."
    for admin in ADMIN_IDS:
        await push(bot, admin, f"{pe('⚠️')} <b>{ff('FORCE JOIN PROBLEM')}</b>\n├── Channel: {html.escape(channel_name(channel))}\n"
                   f"├── Telegram says: {html.escape(reason[:150])}\n├── Fix: make this bot an ADMIN of that channel "
                   f"with 'Invite Users via Link'\n└── {effect} Check with Channel List.")


async def check_joined(context,user_id):
    """Channels the user still has to join. Each has a "why" for the screen."""
    if not DB["force_join"] or not DB["channels"]: return []
    cache=context.bot_data.setdefault("join_ok",{})
    key=(user_id,tuple(str(c["chat_id"]) for c in DB["channels"]))
    if time.time()-cache.get(key,0)<60: return []
    async def check(channel):
        state, reason = await member_state(context.bot, channel, user_id)
        if state == "in":
            forget_request(user_id, channel)   # if they leave later they must join again
            return None
        if state == "kicked":   # removed from the channel: an old join request no longer counts
            return dict(channel, why="kicked")
        if state == "broken":
            await channel_alert(context.bot, channel, reason)
        if requested(user_id, channel):
            return None
        if state == "broken" and not JOIN_STRICT:
            return None
        return dict(channel, why=state)
    missing=[c for c in await asyncio.gather(*(check(c) for c in DB["channels"])) if c]
    if not missing:
        cache[key]=time.time()
        while len(cache)>5000: cache.pop(next(iter(cache)))
    return missing


async def channel_report(bot, channel):
    """(healthy, one line saying what works and what to fix)."""
    try:
        chat = await bot.get_chat(channel["chat_id"])
        me = await bot.get_me()
        member = await bot.get_chat_member(chat.id, me.id)
    except TelegramError as e:
        return False, f"Bot cannot open it ({str(e)[:100]}). Add the bot as ADMIN, or check the id."
    if member.status not in ("administrator", "creator"):
        return False, "Bot is not an ADMIN there, so joins cannot be checked. Make it admin."
    if member.status == "administrator" and not getattr(member, "can_invite_users", False):
        return False, "Turn on 'Invite Users via Link' for the bot, or join requests never reach it."
    return True, "OK: joins and join requests can be checked."


async def add_channel(bot, text):
    """Accepts @name, a t.me link, a -100 id, an id with an invite link, or a t.me/c/... post link.
    Returns (channel, healthy, report)."""
    chat_id = link = None
    for part in str(text).split():
        part = part.strip().rstrip("/")
        if part.startswith("-100") and part[1:].isdigit():
            chat_id = part
            continue
        if part.startswith("@"):
            chat_id, link = chat_id or part, link or f"https://t.me/{part[1:]}"
            continue
        match = re.match(r"(?:https?://)?(?:t|telegram)\.me/(.+)$", part)
        if not match:
            continue
        path = match.group(1)
        private = re.match(r"c/(\d+)", path)
        if private:
            chat_id = chat_id or f"-100{private.group(1)}"
        else:
            link = "https://t.me/" + path
            if not path.startswith(("+", "joinchat/")):
                chat_id = chat_id or "@" + path.split("/")[0]
    if not chat_id:
        raise ValueError("A private channel needs its id too. Example: -1001234567890 https://t.me/+AbCd\n"
                         "Easiest way: forward any post of that channel to me now.")
    title = ""
    try:
        chat = await bot.get_chat(chat_id)
        title = chat.title or ""
        number = str(chat.id)
        if not link and chat.username:
            link = f"https://t.me/{chat.username}"
    except TelegramError as e:
        chat, number = None, ""
        if not link:
            raise ValueError(f"I cannot reach that channel ({str(e)[:100]}). Make me ADMIN there first, then send it again.")
    if not link:   # make our own link; join requests are then seen at once
        try:
            made = await bot.create_chat_invite_link(chat.id, creates_join_request=True, name="Force join")
            link = made.invite_link
        except TelegramError as e:
            raise ValueError(f"I can see the channel but cannot make a join link ({str(e)[:100]}). "
                             "Turn on 'Invite Users via Link' for me, or send the id together with an invite link.")
    for old in DB["channels"]:
        if channel_keys(old) & {str(chat_id).casefold(), number}:
            DB["channels"].remove(old)
            break
    channel = {"chat_id": chat_id, "link": link, "id": number, "title": title}
    DB["channels"].append(channel)
    save()
    _channel_alerts.pop(str(chat_id), None)
    return (channel, *await channel_report(bot, channel))


def join_view(missing):
    lines, rows = [], []
    for number, channel in enumerate(missing, 1):
        name = channel_name(channel, number)
        note = {"kicked": " (you were removed from it)", "retry": " (could not check, try again)",
                "broken": " (cannot be checked now, admin has been told)"}.get(channel.get("why"), "")
        lines.append(f"{number}. <b>{html.escape(name[:60])}</b>{note}")
        if channel.get("link"):
            rows.append([btn(f"📢 Join {name[:30]}", None, "primary", url=channel["link"])])
    rows.append([btn("✅ Verify", "verify_join", "success")])
    text = (f"{pe('🔒')} <b>{ff('ONE STEP LEFT')}</b>\n"
            f"Join {'this channel' if len(missing) == 1 else 'these channels'} to use the bot:\n\n" + "\n".join(lines)
            + "\n\n<b>কীভাবে:</b>\n① নিচের বাটন চেপে join করুন\n② Private চ্যানেলে <b>Request to Join</b> চাপলেই চলবে\n"
              "③ তারপর <b>✅ Verify</b> চাপুন\n<i>আগে request পাঠিয়ে থাকলে আর কাজ না হলে, request বাতিল করে আবার পাঠান।</i>")
    return text, InlineKeyboardMarkup(rows)


async def force_join_screen(update,context,missing):
    text, keyboard = join_view(missing)
    msg=update.message or update.callback_query.message
    await reply_bq(msg,text,reply_markup=keyboard)


async def gate(update,context):
    uid=update.effective_user.id; msg=update.effective_message
    touch_user(update.effective_user)
    if uid in DB["banned"]:
        await reply_bq(msg,f"{pe('🚫')} <b>{ff('ACCESS DENIED')}</b>\nYou are banned from {BRAND}."); return False
    if DB["maintenance"] and not is_admin(uid):
        await reply_bq(msg,f"{pe('🛠')} <b>{ff('MAINTENANCE')}</b>\n{BRAND} is being updated. Please try again a little later."); return False
    if not is_admin(uid):
        missing=await check_joined(context,uid)
        if missing: await force_join_screen(update,context,missing); return False
        if need_phone(uid): await ask_phone(msg); return False
    return True


def _paid_zip(folder,src,name,password):
    zp=os.path.join(folder,"TARGS_CODE_"+os.path.splitext(name)[0]+".zip")
    import pyzipper
    with pyzipper.AESZipFile(zp,"w",compression=pyzipper.ZIP_DEFLATED,encryption=pyzipper.WZ_AES) as z:
        z.setpassword(password.encode()); z.write(src,arcname=name)
    return zp

async def send_stored(bot,chat_id,f,caption):
    """A photo/video file_id cannot be sent with send_document, so use the matching method."""
    kind=f.get("kind") or {"photo.jpg":"photo","voice.ogg":"voice"}.get(f.get("name"),"document")
    method=getattr(bot,"send_"+kind)
    await method(chat_id,**{kind:f["file_id"]},caption=caption,parse_mode=ParseMode.HTML)

async def deliver_file(update,context,code):
    """Returns True when the file reached the user."""
    f=DB["files"].get(code); msg=update.effective_message; uid=update.effective_user.id
    if not f:
        await reply_bq(msg,f"{pe('❌')} <b>{ff('FILE NOT FOUND')}</b>\n└── Link expired or removed"); return False
    price=int(f.get("price",0)); purchased=code in DB["purchases"].get(str(uid),[])
    if price>0 and not purchased and not is_admin(uid) and not is_vip(uid):
        kb=InlineKeyboardMarkup([[btn(f"✅ Buy - {price} Coins",f"confirm_buy_{code}","success")],[btn("❌ Cancel","shop_paid","danger")]])
        await reply_bq(msg,f"{pe('💎')} <b>{ff('TARGS CODE PAID FILE')}</b>\n├── File: {html.escape(f['name'])}\n├── Price: {price} Coins\n├── Your Coins: {coins_of(uid)}\n└── Confirm to unlock",reply_markup=kb); return False
    caption=bq(f"{pe('📁')} <b>{ff('TARGS CODE FILE')}</b>\n└── {html.escape(f['name'])}"+footer())
    try:
        # Telegram lets a bot download at most 20 MB; bigger files are sent directly.
        if price>0 and int(f.get("size") or 0)<=20*1024*1024:
            tg=await context.bot.get_file(f["file_id"])
            with tempfile.TemporaryDirectory() as td:
                name=os.path.basename(f["name"]) or "file"
                src=os.path.join(td,name); await tg.download_to_drive(src)
                password="TARGS-"+"".join(secrets.choice(string.ascii_uppercase+string.digits) for _ in range(8))
                zp=await asyncio.to_thread(_paid_zip,td,src,name,password)
                with open(zp,"rb") as fh:
                    await context.bot.send_document(msg.chat_id,document=fh,filename=os.path.basename(zp),caption=bq(f"{pe('📦')} <b>{ff('TARGS CODE FILE DELIVERED')}</b>\n├── File: {html.escape(f['name'])}\n└── ZIP Password: <code>{password}</code>"+footer()),parse_mode=ParseMode.HTML)
        else:
            await send_stored(context.bot,msg.chat_id,f,caption)
    except Exception as e:
        log.warning("delivery of %s failed: %s",code,e)
        try:
            await send_stored(context.bot,msg.chat_id,f,caption)
        except Exception:
            retry="Open 🛍 My Purchases and tap it again. You will not be charged twice." if purchased else "Please try the same link or button again in a minute."
            await reply_bq(msg,f"{pe('⚠️')} <b>Could not send the file</b>\n└── {retry}"); return False
    f["downloads"]=int(f.get("downloads",0))+1; save()
    up,down=rating_of(code)
    await reply_bq(msg,f"{pe('⭐')} <b>{ff('RATE THIS FILE')}</b>\n└── Was it useful?",reply_markup=InlineKeyboardMarkup([rating_row(code,up,down)]))
    return True

QUERIES={}  # short key -> search words, so Next/Previous keep the search

def short_key(text):
    return hashlib.sha1(text.encode()).hexdigest()[:10]

def categories():
    return sorted({str(f.get("category") or "Others") for f in DB["files"].values()}) or ["Others"]

def category_of(key):
    return next((c for c in categories() if short_key(c)==key),None)

async def shop_screen(message,paid,page=0,category=None,query=None):
    items=[(c,f) for c,f in DB["files"].items() if (int(f.get("price",0))>0)==paid]
    if category: items=[x for x in items if str(x[1].get("category") or "Others")==category]
    if query: items=[x for x in items if query.lower() in x[1]["name"].lower()]
    items.sort(key=lambda x:-int(x[1].get("downloads",0)))
    title="BUY PAID FILE" if paid else "FREE FILES"
    per=10; total_pages=max(1,(len(items)+per-1)//per); page=max(0,min(page,total_pages-1))
    page_items=items[page*per:(page+1)*per]
    if not page_items:
        await reply_bq(message,f"{pe('📂')} <b>{ff('TARGS CODE '+title)}</b>\n└── No file here yet. Try another category or 🔍 Search.",reply_markup=InlineKeyboardMarkup([[btn("⬅ Back","menu_main","danger")]])); return
    rows=[[btn((f"{f['name'][:26]} - {f['price']} Coins" if paid else f["name"][:33]),f"file_{c}","primary" if paid else "success")] for c,f in page_items]
    nav=[]
    kind="paid" if paid else "free"; keep=""
    if category: keep="_c"+short_key(category)
    elif query:
        keep="_q"+short_key(query); QUERIES[keep[2:]]=query
        while len(QUERIES)>500: QUERIES.pop(next(iter(QUERIES)))
    if page>0: nav.append(btn("⬅ Previous",f"shop_{kind}_{page-1}{keep}","primary"))
    if page<total_pages-1: nav.append(btn("➡ Next",f"shop_{kind}_{page+1}{keep}","primary"))
    if nav: rows.append(nav)
    rows.append([btn("⬅ Back","menu_main","danger")])
    await reply_bq(message,f"{pe('📂')} <b>{ff('TARGS CODE '+title)}</b>\n├── {len(items)} files, page {page+1} of {total_pages}\n└── Tap a file to get it",reply_markup=InlineKeyboardMarkup(rows))

# ---------------- Telegram Stars (XTR) in-app payments (v9.1, NEW) ----------
# Telegram's own digital-goods payment rail: currency="XTR", empty
# provider_token, no external payment gateway or bKash/Nagad integration
# needed. invoice_payload encodes what to credit once payment succeeds.
async def send_stars_invoice(context,chat_id,title,description,stars_price,payload):
    await context.bot.send_invoice(chat_id=chat_id,title=title,description=description,
        payload=payload,provider_token="",currency="XTR",
        prices=[LabeledPrice(title,stars_price)])

async def safe_copy(context,chat_id,from_chat_id,message_id,retries=1):
    """SECURITY/RELIABILITY FIX: honor Telegram flood-control (RetryAfter) instead
    of letting it count as a silent failure during broadcast/channel posts."""
    for attempt in range(retries+1):
        try:
            await context.bot.copy_message(chat_id=chat_id,from_chat_id=from_chat_id,message_id=message_id)
            return True
        except RetryAfter as e:
            if attempt>=retries: return False
            wait=e.retry_after
            await asyncio.sleep(getattr(wait,"total_seconds",lambda:wait)()+1)
        except (TimedOut,NetworkError):
            if attempt>=retries: return False
            await asyncio.sleep(1.5)
        except Exception:
            return False
    return False


# ============================ Group Guard ============================
# in-memory rate windows: uid -> deque of timestamps
_abuse_hits: dict[int, deque] = defaultdict(deque)

LINK_RE = re.compile(
    r"(?i)("
    r"https?://[^\s]+|"
    r"t\.me/[^\s]+|"
    r"telegram\.me/[^\s]+|"
    r"tg://[^\s]+"
    r")"
)

def _ensure_group_db():
    DB.setdefault("groups", {})          # chat_id_str -> {owner, title, added_at, members_note}
    DB.setdefault("user_groups", {})     # uid_str -> [chat_id, ...]
    DB.setdefault("abuse_reports", [])   # list of report dicts
    DB.setdefault("group_settings", {})  # chat_id_str -> flags

def user_group_count(uid: int) -> int:
    _ensure_group_db()
    return len(DB["user_groups"].get(str(uid), []))

def can_add_group(uid: int) -> bool:
    if uid in ADMIN_IDS:
        return True
    return user_group_count(uid) < GROUP_MAX_PER_USER

def register_group(chat_id: int, owner_id: int, title: str = ""):
    _ensure_group_db()
    cid = str(chat_id)
    DB["groups"][cid] = {
        "owner": owner_id,
        "title": title or cid,
        "added_at": int(time.time()),
    }
    ug = DB["user_groups"].setdefault(str(owner_id), [])
    if chat_id not in ug and str(chat_id) not in [str(x) for x in ug]:
        ug.append(chat_id)
    save()

def unregister_group(chat_id: int):
    _ensure_group_db()
    cid = str(chat_id)
    rec = DB["groups"].pop(cid, None)
    if rec:
        owner = rec.get("owner")
        if owner is not None:
            ug = DB["user_groups"].get(str(owner), [])
            DB["user_groups"][str(owner)] = [x for x in ug if int(x) != int(chat_id)]
    save()

def is_group_registered(chat_id: int) -> bool:
    _ensure_group_db()
    return str(chat_id) in DB["groups"]

def is_group_admin(member: ChatMember) -> bool:
    return member.status in ("administrator", "creator")

async def user_is_chat_admin(context, chat_id: int, user_id: int) -> bool:
    if user_id in ADMIN_IDS:
        return True
    cache = context.bot_data.setdefault("admin_cache", {})
    hit = cache.get((chat_id, user_id))
    if hit and time.time() - hit[0] < 60:
        return hit[1]
    try:
        result = is_group_admin(await context.bot.get_chat_member(chat_id, user_id))
    except Exception:
        return True  # unsure: do not delete a possible admin's message
    cache[(chat_id, user_id)] = (time.time(), result)
    return result

def record_hit(uid: int) -> int:
    """Return number of hits in current window after recording one."""
    now = time.time()
    q = _abuse_hits[uid]
    q.append(now)
    cutoff = now - GROUP_ABUSE_WINDOW_SEC
    while q and q[0] < cutoff:
        q.popleft()
    return len(q)

def make_report(uid: int, chat_id: int, reason: str, detail: str = ""):
    _ensure_group_db()
    rep = {
        "uid": uid,
        "chat_id": chat_id,
        "reason": reason,
        "detail": detail[:500],
        "ts": int(time.time()),
    }
    DB["abuse_reports"].append(rep)
    # keep last 200
    if len(DB["abuse_reports"]) > 200:
        DB["abuse_reports"] = DB["abuse_reports"][-200:]
    save()
    return rep

async def notify_admins_report(context, rep: dict):
    if not GROUP_REPORT_TO_ADMINS:
        return
    text = (
        f"{pe()} <b>{ff('OFFICIAL ABUSE REPORT')}</b>\n"
        f"├── {pe()} User: <code>{rep['uid']}</code>\n"
        f"├── {pe()} Chat: <code>{rep['chat_id']}</code>\n"
        f"├── {pe()} Reason: {html.escape(rep['reason'])}\n"
        f"└── {pe()} Detail: {html.escape(rep.get('detail') or '-')}"
    )
    for aid in ADMIN_IDS:
        try:
            await push(context.bot, aid, text)
        except Exception as e:
            log.debug("report notify fail %s: %s", aid, e)

async def handle_group_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """
    Group message filter. Returns True if message was handled (deleted / reported).
    Call this early for group/supergroup messages.
    """
    msg = update.effective_message
    chat = update.effective_chat
    user = update.effective_user
    if not msg or not chat or not user:
        return False
    if chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        return False

    uid = user.id
    chat_id = chat.id
    # Anonymous admins and the linked channel's auto-forwards are never moderated
    if msg.sender_chat and (msg.sender_chat.id == chat_id or msg.is_automatic_forward):
        return False
    if uid in ADMIN_IDS:
        return False
    flags = DB.get("group_settings", {}).get(str(chat_id), {})
    text = msg.text or msg.caption or ""
    entities = list(msg.entities or []) + list(msg.caption_entities or [])
    link_types = ("url", "text_link") + (("mention",) if GROUP_DELETE_MENTIONS else ())
    has_link = flags.get("links", GROUP_AUTO_DELETE_LINKS) and (bool(LINK_RE.search(text)) or any(e.type in link_types for e in entities))
    has_media = flags.get("files", GROUP_AUTO_DELETE_FILES) and any([msg.document, msg.photo, msg.video, msg.audio,
                                                 msg.voice, msg.video_note, msg.animation, msg.sticker])
    if not has_link and not has_media:
        return False  # normal chat: no API call needed
    if await user_is_chat_admin(context, chat_id, uid):
        return False

    deleted = False
    reason = None
    detail = ""

    try:
        await msg.delete()
        deleted = True
        reason = "unauthorized_link" if has_link else "unauthorized_file"
        detail = text[:200] if has_link else "media/document"
        log.info("removed %s in %s: %s", reason, chat_id, detail[:80])
    except Exception as e:
        log.warning("cannot delete in %s (give the bot Delete Messages permission): %s", chat_id, e)

    if not deleted:
        return False

    # Abuse tracking
    hits = record_hit(uid)
    if hits == GROUP_ABUSE_THRESHOLD:
        rep = make_report(uid, chat_id, "rate_limit_exceeded", f"{hits} moderated actions in {GROUP_ABUSE_WINDOW_SEC}s; last={reason}")
        await notify_admins_report(context, rep)
        try:
            notice = await push(context.bot, chat_id, (
                    f"{pe()} <b>{ff('RATE LIMIT')}</b>\n"
                    f"└── {pe()} User <code>{uid}</code> exceeded moderation limit — reported to {BRAND} admins."
                ))
            if notice and context.job_queue:
                context.job_queue.run_once(_delete_later, 30, data=(chat_id, notice.message_id))
        except Exception:
            pass
    else:
        # soft notice (optional, avoid spam — only occasional)
        if hits in (3, 7, 12):
            try:
                warn = await push(context.bot, chat_id, (
                    f"{pe()} <b>{ff('GROUP GUARD')}</b>\n"
                        f"├── {pe()} Links & files from non-admins are removed\n"
                        f"└── {pe()} Only admins may post media/links"
                ))
                if warn and context.job_queue:
                    context.job_queue.run_once(_delete_later, 20, data=(chat_id, warn.message_id))
            except Exception:
                pass

    return True


async def _delete_later(context):
    try:
        await context.bot.delete_message(*context.job.data)
    except Exception:
        pass


GROUP_HELP = ("/groupsettings links on|off\n/groupsettings files on|off\n"
              "/groupsettings welcome Hello {name}, welcome to {group}\n/groupsettings welcome off")


async def group_settings_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Each group chooses what is removed and how new members are greeted. Group admins only."""
    msg, chat, user = update.message, update.effective_chat, update.effective_user
    if chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        await reply_bq(msg, f"{pe('🛡')} <b>{ff('GROUP SETTINGS')}</b>\n└── Send these inside your group:\n{html.escape(GROUP_HELP)}")
        return
    anonymous = bool(msg.sender_chat and msg.sender_chat.id == chat.id)
    if not anonymous and user.id not in ADMIN_IDS:
        try:  # unlike moderation, "not sure" means no here
            if not is_group_admin(await context.bot.get_chat_member(chat.id, user.id)):
                return
        except TelegramError:
            return
    _ensure_group_db()
    flags = DB["group_settings"].setdefault(str(chat.id), {})
    parts = msg.text.split(None, 2)
    key = parts[1].lower() if len(parts) > 1 else ""
    value = parts[2].strip() if len(parts) > 2 else ""
    if key in ("links", "files") and value.lower() in ("on", "off"):
        flags[key] = value.lower() == "on"
    elif key == "welcome" and value:
        flags["welcome"] = "" if value.lower() == "off" else value[:700]
    elif key:
        await reply_bq(msg, f"{pe('ℹ️')} {html.escape(GROUP_HELP)}")
        return
    save()
    state = lambda name, default: "ON" if flags.get(name, default) else "OFF"
    await reply_bq(msg, f"{pe('🛡')} <b>{ff('GROUP SETTINGS')}</b>\n├── Remove links: {state('links', GROUP_AUTO_DELETE_LINKS)}\n"
                   f"├── Remove files: {state('files', GROUP_AUTO_DELETE_FILES)}\n"
                   f"├── Welcome: {'ON' if flags.get('welcome') else 'OFF'}\n└── Change:\n{html.escape(GROUP_HELP)}")


async def welcome_members(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg, chat = update.effective_message, update.effective_chat
    text = DB.get("group_settings", {}).get(str(chat.id), {}).get("welcome")
    people = [u for u in (msg.new_chat_members or []) if not u.is_bot]
    if not text or not people:
        return
    names = ", ".join(html.escape(u.first_name or str(u.id)) for u in people[:10])
    body = html.escape(text).replace("{name}", names).replace("{group}", html.escape(chat.title or "the group"))
    sent = await push(context.bot, chat.id, body)
    if sent and context.job_queue:
        context.job_queue.run_once(_delete_later, 120, data=(chat.id, sent.message_id))


# ---- User-facing: Add bot to my groups ----
async def start_add_to_group(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Show instructions + deep-link style add button."""
    uid = update.effective_user.id
    msg = update.effective_message
    if not can_add_group(uid):
        await reply_bq(
            msg,
            f"{pe()} <b>{ff('GROUP LIMIT')}</b>\n"
            f"├── {pe()} Max {GROUP_MAX_PER_USER} groups per user\n"
            f"└── {pe()} Remove the bot from an old group first",
        )
        return
    me = await context.bot.get_me()
    # Telegram add-to-group URL
    add_url = f"https://t.me/{me.username}?startgroup=guard&admin=delete_messages+restrict_members+ban_users"
    kb = InlineKeyboardMarkup([
        [btn("➕ Add to Group (open Telegram)", "noop", url=add_url)],
        [btn("📋 My Protected Groups", "group_my_list", "primary")],
        [btn("⬅ Back", "menu_main", "danger")],
    ])
    await reply_bq(
        msg,
        f"{pe()} <b>{ff('ADD BOT TO GROUP')}</b>\n"
        f"├── {pe()} Limit: {user_group_count(uid)}/{GROUP_MAX_PER_USER}\n"
        f"├── {pe()} After adding, grant Delete Messages permission\n"
        f"├── {pe()} Links & non-admin files auto-deleted\n"
        f"└── {pe()} Excess spam is auto-reported to admins",
        reply_markup=kb,
    )


async def my_groups_list(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    msg = update.effective_message or (update.callback_query and update.callback_query.message)
    _ensure_group_db()
    ids = DB["user_groups"].get(str(uid), [])
    if not ids:
        await reply_bq(msg, f"{pe()} <b>{ff('MY GROUPS')}</b>\n└── {pe()} No groups yet. Use Add to Group.")
        return
    lines = [f"{pe()} <b>{ff('MY PROTECTED GROUPS')}</b>"]
    for cid in ids:
        rec = DB["groups"].get(str(cid), {})
        title = html.escape(str(rec.get("title") or cid))
        lines.append(f"├── {pe()} <code>{cid}</code> — {title}")
    if lines:
        lines[-1] = lines[-1].replace("├──", "└──", 1)
    await reply_bq(msg, "\n".join(lines))


async def on_my_chat_member(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Track when bot is added/removed from a group."""
    mcm = update.my_chat_member
    if not mcm:
        return
    chat = mcm.chat
    if chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        return
    old = mcm.old_chat_member.status
    new = mcm.new_chat_member.status
    actor = mcm.from_user
    # Added
    if new in ("member", "administrator") and old in ("left", "kicked"):
        if actor and not can_add_group(actor.id):
            try:
                await push(context.bot, chat.id, (
                    f"{pe()} <b>{ff('GROUP LIMIT')}</b>\n"
                        f"└── {pe()} Owner reached max {GROUP_MAX_PER_USER} groups. Leaving."
                ))
                await context.bot.leave_chat(chat.id)
            except Exception as e:
                log.warning("leave over-limit group: %s", e)
            return
        register_group(chat.id, actor.id if actor else 0, chat.title or "")
        try:
            await push(context.bot, chat.id, (
                    f"{pe()} <b>{ff('TARGS CODE GROUP GUARD ON')}</b>\n"
                    f"├── {pe()} Links will be auto-deleted\n"
                    f"├── {pe()} Non-admin files will be removed\n"
                    f"└── {pe()} Please grant Delete Messages permission"
                ))
        except Exception:
            pass
    # Removed
    elif new in ("left", "kicked") and old in ("member", "administrator"):
        unregister_group(chat.id)


# ==================== payments, tickets, new files, daily bonus, guide, report ====================
STREAK_ON = os.getenv("DAILY_STREAK", "1") != "0"


def markup(*rows):
    return InlineKeyboardMarkup([list(r) for r in rows if r])


async def payment_settings(message):
    data = pay()
    await reply_bq(message, f"{pe('💳')} <b>{ff('PAYMENT SETTINGS')}</b>\n├── bKash: {html.escape(data['bkash'] or 'off')}\n"
                   f"├── Nagad: {html.escape(data['nagad'] or 'off')}\n├── Shop coin per ৳1: {data['rate'] or 'not sold'}\n"
                   f"└── Pending requests: {len(order_desk.waiting())}",
                   reply_markup=markup([btn("Set bKash", "x_aset_bkash"), btn("Set Nagad", "x_aset_nagad")],
                                       [btn("Set Shop Coin Rate", "x_arate")], [btn("🧾 Orders & Buyers", "x_aord", "success")]))


# ============================ tickets ============================
def ticket_kb(ticket_id):
    return markup([btn("↩ Reply", f"x_atr_{ticket_id}", "success"), btn("✅ Close", f"x_atc_{ticket_id}")])


def find_ticket(ticket_id):
    return next((t for t in DB["tickets"] if t.get("id") == ticket_id), None)


async def ticket_reply(update, context, text):
    """The admin's answer to a ticket; photos and files are copied as they are."""
    m = update.message
    ticket = find_ticket(context.user_data.pop("x_ticket", None))
    context.user_data["state"] = None
    if not ticket:
        await reply_bq(m, f"{pe('⚠️')} Ticket not found")
        return
    head = f"{pe('📨')} <b>{ff('SUPPORT REPLY')}</b>\nTicket #{ticket['id']}"
    if text:
        sent = await push(context.bot, ticket["user"], f"{head}\n└── {html.escape(text[:3000])}")
    else:
        sent = await push(context.bot, ticket["user"], head)
        if sent:
            try:
                await context.bot.copy_message(chat_id=ticket["user"], from_chat_id=m.chat_id, message_id=m.message_id)
            except TelegramError as e:
                log.warning("ticket reply copy failed: %s", e)
                sent = None
    if not sent:
        await reply_bq(m, f"{pe('❌')} Could not deliver (the user may have blocked the bot). Ticket stays open.")
        return
    database.close_ticket(ticket["id"], text[:1000] or "(file)")
    await reply_bq(m, f"{pe('✅')} Reply sent, ticket #{ticket['id']} answered")


def open_ticket_rows(limit=8):
    open_ones = [t for t in DB["tickets"] if t.get("status") == "open"][-limit:]
    return [[btn(f"↩ Reply #{t['id']}", f"x_atr_{t['id']}", "success")] for t in open_ones]


# ============================ new / popular files ============================
def file_rows(codes):
    rows = []
    for code in codes:
        f = DB["files"][code]
        price = f" - {f['price']} Coins" if int(f.get("price", 0)) else " - Free"
        rows.append([btn(f"{f['name'][:28]}{price}", f"file_{code}", "primary")])
    return rows


async def show_files(message, uid, popular=False):
    codes = list(DB["files"])
    if popular:
        codes.sort(key=lambda c: -int(DB["files"][c].get("downloads", 0)))
    else:
        codes.reverse()
    on = uid in DB.setdefault("subs", [])
    switch = [btn("📊 Popular" if not popular else "🆕 New", "x_pop" if not popular else "x_new"),
              btn("🔕 Alerts off" if on else "🔔 Alerts on", "x_sub", "primary")]
    title = "POPULAR FILES" if popular else "NEW FILES"
    body = "└── ফাইলে চাপ দিলেই পাবেন" if codes else "└── এখনো কোনো ফাইল নেই"
    await reply_bq(message, f"{pe('📂')} <b>{ff(title)}</b>\n{body}",
                   reply_markup=InlineKeyboardMarkup(file_rows(codes[:8]) + [switch]))


async def toggle_alerts(message, uid):
    subs = DB.setdefault("subs", [])
    if uid in subs:
        subs.remove(uid)
        text = "Alerts বন্ধ হলো"
    else:
        subs.append(uid)
        text = "Alerts চালু হলো। নতুন ফাইল এলে জানাব।"
    save()
    await reply_bq(message, f"{pe('🔔')} {text}")


async def _announce(bot, code):
    f = DB["files"].get(code)
    if not f:
        return
    price = f"{f['price']} Coins" if int(f.get("price", 0)) else "Free"
    text = f"{pe('🆕')} <b>{ff('NEW FILE')}</b>\n├── {html.escape(f['name'])}\n└── {price}"
    keyboard = markup([btn("📥 Get it", f"file_{code}", "success")], [btn("🔕 Alerts off", "x_sub")])
    for uid in list(DB.get("subs", [])):
        if uid not in DB["banned"]:
            await push(bot, uid, text, keyboard)
            await asyncio.sleep(0.05)       # stay far below Telegram's send limit


def announce(context, code):
    if DB.get("subs"):
        context.application.create_task(_announce(context.bot, code))


# ============================ daily bonus streak ============================
def claim_daily(uid):
    """(claimed now, coins added, days in a row). One claim per calendar day."""
    today = time.strftime("%Y-%m-%d")
    yesterday = time.strftime("%Y-%m-%d", time.localtime(time.time() - 86400))
    last = DB["last_daily"].get(str(uid))
    streaks = DB.setdefault("streak", {})
    if last == today:
        return False, 0, streaks.get(str(uid), 1)
    days = streaks.get(str(uid), 0) + 1 if last == yesterday else 1
    base = DB["daily_bonus"]
    amount = base + (base * min(days - 1, 6)) // 10 if STREAK_ON else base
    DB["last_daily"][str(uid)] = today
    streaks[str(uid)] = days
    add_coins(uid, amount)
    return True, amount, days


# ============================ guide and sample bot ============================
GUIDE = {
    "files": ("📁 ফাইল নেওয়া",
              "① 🛒 Shop বা 🆕 New Files খুলুন\n② Free ফাইলে চাপ দিলেই পাবেন\n③ Paid ফাইলে Buy চাপুন, coin কাটবে\n"
              "④ পরে আবার নামাতে 🛍 My Purchases (টাকা লাগবে না)\n\nZIP password ফাইলের সাথেই লেখা থাকে।"),
    "coins": ("💰 Coin ও payment",
              "ফ্রি coin: 🎯 Daily Bonus (টানা এলে বেশি), 🤝 Refer, 🏷 Coupon\n\nকিনতে: 💳 Add Money → পরিমাণ → নম্বরে Send Money → TrxID পাঠান।\n"
              "admin মিলিয়ে দেখলে coin যোগ হবে। অবস্থা দেখতে 📜 My Payments।"),
    "host": ("🖥 Hosting (Python বট)",
             "① @BotFather থেকে বটের token নিন\n② 🖥 Hosting Server → ➕ Add Bot → token দিন\n③ .py বা .zip ফাইল পাঠান\n"
             "④ admin approve করলে চালু হবে\n\nবন্ধ হলে 📂 My Hosted Bots → Terminal দেখুন। প্রথমবার 📦 Sample Bot দিয়ে চেষ্টা করুন।"),
    "premium": ("💎 Premium Hosting",
                "① 💳 Add Money বা 🔑 Redeem Code দিয়ে 💎 নিন\n② ➕ Upload Project → ফাইল বা zip পাঠান\n③ কোন ফাইল চলবে জিজ্ঞেস করলে নম্বর দিন\n"
                "④ ⚙ Variables-এ <code>BOT_TOKEN=...</code> দিন, তারপর Restart\n\nপ্রোগ্রাম কিছু জানতে চাইলে এখানেই উত্তর লিখুন (⌨ Send Input)। বটের error দেখতে 📄 Full Log।"),
    "group": ("🛡 Group Guard",
              "① 🛡 Group Guard → ➕ Add to Group\n② বটকে admin করে Delete Messages অনুমতি দিন\n③ গ্রুপে /groupsettings লিখে link/file মোছা চালু-বন্ধ করুন"),
    "help": ("🎫 সমস্যা হলে",
             "🎫 Support চাপুন, একটা মেসেজে সমস্যা লিখুন (screenshot-ও চলবে)। উত্তর এই বটেই আসবে।\nআটকে গেলে /cancel, তারপর /start।"),
}


async def guide(message, topic=None):
    rows = [[btn(GUIDE[a][0], f"x_gd_{a}", "primary"), btn(GUIDE[b][0], f"x_gd_{b}", "primary")]
            for a, b in (("files", "coins"), ("host", "premium"), ("group", "help"))]
    rows.append([btn("📦 Sample Bot", "x_sample", "success")])
    if topic in GUIDE:
        title, body = GUIDE[topic]
        text = f"<b>{title}</b>\n\n{body}"
    else:
        text = f"{pe('📘')} <b>{ff('HOW TO USE')}</b>\n└── কোনটা জানতে চান বেছে নিন"
    await reply_bq(message, text, reply_markup=InlineKeyboardMarkup(rows))


SAMPLE_BOT = '''"""A tiny echo bot. No library to install. The token comes from BOT_TOKEN."""
import json, os, time, urllib.parse, urllib.request

TOKEN = os.environ.get("BOT_TOKEN", "").strip()
if not TOKEN:
    raise SystemExit("BOT_TOKEN is not set. Add it in Variables, then Restart.")
API = f"https://api.telegram.org/bot{TOKEN}/"


def call(method, **params):
    data = urllib.parse.urlencode(params).encode()
    with urllib.request.urlopen(API + method, data=data, timeout=70) as reply:
        return json.load(reply)["result"]


offset = 0
print("Bot started", flush=True)
while True:
    try:
        for update in call("getUpdates", offset=offset, timeout=50):
            offset = update["update_id"] + 1
            message = update.get("message") or {}
            text = message.get("text")
            if not text:
                continue
            answer = "Hello! I am running." if text.startswith("/start") else f"You said: {text}"
            call("sendMessage", chat_id=message["chat"]["id"], text=answer)
    except Exception as error:
        # the request address contains the token, so only the error type is printed
        print("error:", type(error).__name__, flush=True)
        time.sleep(5)
'''

SAMPLE_README = """Sample bot
1. Get a token from @BotFather.
2. Hosting Server: Add Bot, send the token, then send this zip.
   Premium Hosting: Upload Project with this zip, add BOT_TOKEN=... in Variables, Restart.
3. Send /start to your bot.
Change the line that begins with 'answer =' to make your own replies.
"""


async def send_sample(context, chat_id):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("bot.py", SAMPLE_BOT)
        z.writestr("README.txt", SAMPLE_README)
    await context.bot.send_document(chat_id, document=buffer.getvalue(), filename="sample_bot.zip",
                                    caption="📦 Sample bot. এটা Hosting-এ আপলোড করে চেষ্টা করুন।")


# ============================ admin daily report ============================
def report_text():
    day = time.time() - 86400
    profiles = DB.get("profiles", {}).values()
    requests = pay()["requests"]
    paid = sum(r["taka"] for r in requests if r["status"] == "approved" and r.get("done", 0) >= day)
    stars = sum(p["stars"] for p in DB["star_payments"] if p["ts"] >= day)
    bots = DB["hosted_bots"].values()
    free = shutil.disk_usage(database.DATA_DIR).free // 1048576
    return (f"{pe('📊')} <b>{ff('DAILY REPORT')}</b> (last 24h)\n"
            f"<b>Users</b>\n├── Total: {len(DB['users'])}\n├── New: {sum(1 for p in profiles if p.get('first_seen', 0) >= day)}\n"
            f"├── Active: {sum(1 for p in profiles if p.get('last_seen', 0) >= day)}\n"
            f"└── Countries: {', '.join(f'{c} {n}' for c, n in Counter(v['country'] for v in DB.get('phones', {}).values()).most_common(5)) or 'no verified numbers'}\n"
            f"<b>Money</b>\n├── bKash/Nagad approved: ৳{paid}\n├── Stars: {stars}\n"
            f"└── Waiting for you: {sum(1 for r in requests if r['status'] == 'pending')}\n"
            f"<b>Needs attention</b>\n├── Open tickets: {sum(1 for t in DB['tickets'] if t.get('status') == 'open')}\n"
            f"├── Bots to approve: {sum(1 for b in bots if b.get('status') == 'pending_review')}\n"
            f"└── Free disk: {free} MB" + ("  ⚠️ কম" if free < 500 else ""))


async def report_job(context):
    """Once a day, after 9 in the evening (phone's clock)."""
    now = time.localtime()
    today = time.strftime("%Y-%m-%d", now)
    if now.tm_hour < 21 or DB.get("report_day") == today:
        return
    DB["report_day"] = today
    save()
    for admin in ADMIN_IDS:
        await push(context.bot, admin, report_text())


async def report_cmd(update, context):
    if is_admin(update.effective_user.id):
        await reply_bq(update.message, report_text())


# ============================ routing ============================
async def on_callback(update, context, data):
    q = update.callback_query
    uid, message = q.from_user.id, q.message
    parts = data.split("_")
    action = parts[1]
    if action.startswith("a"):
        if not is_admin(uid):
            await q.answer("Admin only", show_alert=True)
        elif await order_desk.admin_action(update, context, parts):
            pass
        elif action == "arestore":
            await reply_bq(message, f"{pe('⚠️')} <b>Firebase থেকে ডাটা ফিরিয়ে আনবেন?</b>\n└── cloud-এ যা আছে তা বটের ডাটার উপর বসবে",
                           reply_markup=markup([btn("✅ Yes, restore", "x_arestoreyes", "danger"), btn("⬅ Cancel", "x_afb")]))
        elif action == "arestoreyes":
            ok, line = await cloud_vault.restore_now(context.bot)
            await reply_bq(message, f"{pe('✅' if ok else '❌')} {html.escape(line)}")
        elif action == "afb":
            await cloud_vault.cloud_cycle(context.bot, everything=True)
            await reply_bq(message, cloud_vault.cloud_status(), reply_markup=markup([btn("🔄 Sync now", "x_afb", "primary")],
                                                                             [btn("♻ Restore from Firebase", "x_arestore", "danger")]))
        elif action == "aphone":
            modes = ("off", "optional", "required")
            DB["phone_mode"] = modes[(modes.index(phone_mode()) + 1) % 3]
            database.flush()
            await reply_bq(message, f"{pe('📱')} Phone verification: <b>{DB['phone_mode']}</b>\n"
                           "off = চাওয়া হবে না, optional = ইচ্ছা হলে (/verify), required = না দিলে ব্যবহার করা যাবে না",
                           reply_markup=markup([btn("📱 Change", "x_aphone", "primary")]))
        elif action == "apay":
            await payment_settings(message)
        elif action == "aset" and parts[2] in METHODS:
            context.user_data.update(state="await_x_setno", x_method=parts[2])
            await reply_bq(message, f"{pe('✏️')} {METHODS[parts[2]]} নম্বর পাঠান (01XXXXXXXXX), বন্ধ করতে <code>off</code>")
        elif action == "arate":
            context.user_data["state"] = "await_x_rate"
            await reply_bq(message, f"{pe('✏️')} ৳1 = কত Shop Coin? শুধু সংখ্যা পাঠান (0 = বিক্রি বন্ধ)")
        elif action == "atr":
            context.user_data.update(state="await_x_reply", x_ticket=int(parts[2]))
            ticket = find_ticket(int(parts[2]))
            shown = html.escape(ticket["text"][:800]) if ticket else "?"
            await reply_bq(message, f"{pe('✏️')} <b>Ticket #{parts[2]}</b>\n{shown}\n\nউত্তর লিখে পাঠান (ছবিও চলবে), বন্ধ করতে /cancel")
        elif action == "atc":
            ok = database.close_ticket(int(parts[2]))
            await reply_bq(message, f"{pe('✅')} Ticket #{parts[2]} closed" if ok else "Ticket not found")
        return
    if action == "pay":
        await pay_home(message, uid)
    elif action == "remind":
        await order_desk.remind(context.bot, message, uid, int(parts[2]))
    elif action == "plan":
        await order_desk.plan_request(context.bot, message, uid, parts[2].replace("-", " "))
    elif action == "pw" and parts[2] in dict(wallets()):
        await pay_amounts(message, parts[2])
    elif action in ("pa", "pm") and parts[2] in dict(wallets()) and int(parts[3]) in AMOUNTS:
        wallet, taka = parts[2], int(parts[3])
        choices = methods()
        if action == "pm" and parts[4] in choices:
            await pay_number(message, context, wallet, taka, parts[4])
        elif len(choices) == 1:
            await pay_number(message, context, wallet, taka, choices[0])
        elif choices:
            await reply_bq(message, f"{pe('💳')} ৳{taka}: কোনটা দিয়ে পাঠাবেন?",
                           reply_markup=markup([btn(METHODS[m], f"x_pm_{wallet}_{taka}_{m}", "primary") for m in choices]))
        else:
            await pay_home(message, uid)
    elif action == "myp":
        await my_payments(message, uid)
    elif action in ("new", "pop"):
        await show_files(message, uid, popular=action == "pop")
    elif action == "sub":
        await toggle_alerts(message, uid)
    elif action == "guide":
        await guide(message)
    elif action == "gd":
        await guide(message, parts[2])
    elif action == "sample":
        await send_sample(context, message.chat_id)
    else:
        await q.answer("This button is old. Open the menu again.", show_alert=True)


async def on_text(update, context, state, text):
    uid, m = update.effective_user.id, update.message
    if state == "await_x_trx":
        await pay_submit(update, context, text)
        return
    if not is_admin(uid):
        context.user_data["state"] = None
        return
    if await order_desk.admin_text(update, context, state, text):
        return
    if state == "await_x_reply":
        await ticket_reply(update, context, text)
    elif state == "await_x_setno":
        method = context.user_data.get("x_method")
        value = re.sub(r"[\s-]", "", text)
        if method not in METHODS or not (value.lower() == "off" or NUMBER_RE.fullmatch(value)):
            await reply_bq(m, f"{pe('⚠️')} সঠিক নম্বর দিন (01XXXXXXXXX) অথবা off, না হলে /cancel")
            return
        pay()[method] = "" if value.lower() == "off" else value
        context.user_data["state"] = None
        database.admin_log(uid, f"set {method} number")
        database.flush()
        await payment_settings(m)
    elif state == "await_x_rate":
        if not text.isdigit() or int(text) > 100000:
            await reply_bq(m, f"{pe('⚠️')} শুধু সংখ্যা পাঠান (0 = বন্ধ), না হলে /cancel")
            return
        pay()["rate"] = int(text)
        context.user_data["state"] = None
        database.flush()
        await payment_settings(m)
    else:
        context.user_data["state"] = None


# ========================= phone verification =========================
# Telegram itself vouches for the number: the user taps a "share contact" button.
# No SMS, no Firebase Auth, no cost. The calling code gives the country.
DIAL = dict(item.split(":") for item in (
    "1:US/Canada 7:Russia/Kazakhstan 20:Egypt 27:South-Africa 30:Greece 31:Netherlands 32:Belgium 33:France 34:Spain "
    "39:Italy 40:Romania 41:Switzerland 43:Austria 44:UK 45:Denmark 46:Sweden 47:Norway 48:Poland 49:Germany 51:Peru "
    "52:Mexico 54:Argentina 55:Brazil 56:Chile 57:Colombia 58:Venezuela 60:Malaysia 61:Australia 62:Indonesia "
    "63:Philippines 64:New-Zealand 65:Singapore 66:Thailand 81:Japan 82:South-Korea 84:Vietnam 86:China 90:Turkey "
    "91:India 92:Pakistan 93:Afghanistan 94:Sri-Lanka 95:Myanmar 98:Iran 212:Morocco 213:Algeria 216:Tunisia "
    "233:Ghana 234:Nigeria 249:Sudan 251:Ethiopia 254:Kenya 255:Tanzania 256:Uganda 351:Portugal 353:Ireland "
    "358:Finland 380:Ukraine 673:Brunei 852:Hong-Kong 855:Cambodia 856:Laos 880:Bangladesh 886:Taiwan 960:Maldives "
    "961:Lebanon 962:Jordan 964:Iraq 965:Kuwait 966:Saudi-Arabia 967:Yemen 968:Oman 971:UAE 973:Bahrain 974:Qatar "
    "975:Bhutan 977:Nepal 998:Uzbekistan").split())
SHARE_LABEL = "📱 Share my number"


def country_of(phone):
    digits = re.sub(r"\D", "", phone or "")
    for size in (3, 2, 1):
        if digits[:size] in DIAL:
            return DIAL[digits[:size]].replace("-", " ")
    return "Unknown"


def phone_mode():
    return DB.get("phone_mode") or "off"


def need_phone(uid):
    return phone_mode() == "required" and not is_admin(uid) and str(uid) not in DB.get("phones", {})


async def ask_phone(message, required=True):
    keyboard = ReplyKeyboardMarkup([[KeyboardButton(SHARE_LABEL, request_contact=True)], [interface.CANCEL]],
                                   resize_keyboard=True, one_time_keyboard=True)
    why = "বট ব্যবহার করতে একবার নম্বর verify করুন।" if required else "চাইলে নম্বর verify করে রাখতে পারেন।"
    await reply_bq(message, f"{pe('📱')} <b>{ff('PHONE VERIFICATION')}</b>\n{why}\n\n"
                   f"├── নিচের <b>{SHARE_LABEL}</b> বাটন চাপুন\n├── টাইপ করা লাগবে না, SMS আসবে না\n"
                   "└── নম্বর আর দেশ শুধু admin দেখতে পারে (মুছতে /removephone)", reply_markup=keyboard)


def save_phone(uid, phone):
    number = "+" + re.sub(r"\D", "", phone)
    record = {"phone": number, "country": country_of(number), "ts": int(time.time())}
    DB.setdefault("phones", {})[str(uid)] = record
    save()
    return record


# ============================== COMMANDS AND BUTTONS ==============================
log=logging.getLogger("targs_code_bot")
START=time.time()

def resolve_user_token(token):
    """NEW (v9.1): every admin "send user id" prompt used to require the
    raw numeric Telegram id, because nothing else was ever saved about a
    user. Now that database.touch_user records @username too, admins can
    target someone by @username as well. Returns an int id or None."""
    token=token.strip()
    if token.lstrip("-").isdigit(): return int(token)
    if token.startswith("@"): return find_by_username(token)
    return None

def profile_name(uid):
    p=DB["profiles"].get(str(uid))
    if not p: return ""
    name=(p.get("first_name","")+" "+p.get("last_name","")).strip()
    uname=f" (@{p['username']})" if p.get("username") else ""
    return f"{name}{uname}".strip()

def check_spam(context,uid,limit=10,window=10,cooldown=25):
    """SPAM COOLDOWN (v9.0): a non-admin who exceeds the limit gets exactly one
    "please wait" message, then total silence (no replies at all) until the
    cooldown passes - instead of repeating the warning on every message."""
    now=time.time()
    muted=context.bot_data.setdefault("muted_until",{})
    if now<muted.get(uid,0): return "silent"
    hits=context.bot_data.setdefault("rate",{}).setdefault(uid,[])
    hits[:]=[t for t in hits if now-t<window]; hits.append(now)
    if len(hits)>limit:
        muted[uid]=now+cooldown; return "warn"
    return False

def rate_limited(context,uid,limit=25,window=10):
    # kept for the callback-query path (Telegram already debounces those via
    # q.answer, so a plain boolean check is enough there)
    if uid in ADMIN_IDS: return False
    now=time.time(); hits=context.bot_data.setdefault("button_rate",{}).setdefault(uid,[])
    hits[:]=[t for t in hits if now-t<window]; hits.append(now)
    return len(hits)>limit

def refer_text(uid,link):
    return (f"{pe('🤝')} <b>{ff('REFER AND EARN')}</b>\n"
            f"Share your link. Each new user gives you <b>{DB['refer_bonus']} Coins</b>.\n\n"
            f"<code>{link}</code>\n<i>(লিংকে চাপ দিলেই কপি হবে)</i>\n\n"
            f"└── Your referrals: {len(DB['referrals'].get(str(uid),[]))}")

def support_text():
    return (f"{pe('🎫')} <b>{ff('SUPPORT')}</b>\n"
            "Write your problem in one message. A screenshot or file is fine too.\n\n"
            "├── Payment problem: send the screenshot and transaction ID\n"
            "├── Bot problem: send the bot number and the error\n"
            "└── বন্ধ করতে /cancel")

def help_text():
    return (f"{pe('❓')} <b>{ff('HELP')}</b>\nকোন command দিলে কী হয়:\n"
            f"{interface.command_tree(interface.USER_COMMANDS)}\n\n<b>বাটন ও তার কাজ</b>\n"
            f"{interface.guide(interface.flat(interface.MAIN_USER))}")

async def show_main(message,uid,context=None):
    # v9.0: the bot's own persistent reply-keyboard is now the primary nav
    # (nested menus with Back buttons); admins get an extra bottom row.
    if context is not None: interface.reset_menu(context)
    admin=is_admin(uid)
    text=(f"{pe('👋')} <b>{ff('TARGS CODE')}</b>\n{html.escape(DB['welcome'] or 'Welcome to the premium system')}\n\n"
          f"{interface.guide(interface.flat(interface.MAIN_USER) + (['👑 Admin Panel'] if admin else []))}\n\n"
          f"<i>Version {VERSION}</i>")
    await reply_bq(message,text,reply_markup=interface.main_kb(admin))
async def process_pending(update,context):
    p=context.user_data.pop("pending_payload",None)
    if p and p.startswith("file_"): await deliver_file(update,context,p[5:])

async def apply_pending_referral(update,context):
    """BUG FIX (v9.1): referral coins used to be credited in /start BEFORE the
    force-join/ban/maintenance gate even ran - a banned user, or one who never
    actually joins any required channel, still earned (and granted) the
    referral bonus simply by opening a ref_ link. Now the bonus is only
    credited once the new user actually clears the gate (and, if force-join
    is on, after they successfully verify)."""
    payload=context.user_data.pop("pending_ref",None)
    if not payload: return
    u=update.effective_user
    try:
        ref=int(payload[4:])
        if ref!=u.id and str(u.id) not in DB["referred_by"]:
            DB["referred_by"][str(u.id)]=ref; DB["referrals"].setdefault(str(ref),[]).append(u.id); save()
            add_coins(ref,DB["refer_bonus"]); add_coins(u.id,DB["refer_bonus"])
            try: await push(context.bot,ref,f"{pe()} <b>{ff('REFERRAL BONUS')}</b>\n└── +{DB['refer_bonus']} Coins")
            except Exception: pass
    except Exception: pass

async def start(update,context):
    if update.effective_chat.type!="private":
        await reply_bq(update.message,f"{pe('🛡')} Group Guard is here. Give me Delete Messages permission."); return
    reset_flow(context)
    u=update.effective_user; is_new=u.id not in DB["users"]
    if is_new and await cloud_vault.restore_user(u.id): is_new=False
    if u.id not in DB["users"]: DB["users"].append(u.id); save()
    payload=context.args[0] if context.args else None
    if payload and payload.startswith("file_"): context.user_data["pending_payload"]=payload
    if payload and payload.startswith("ref_") and is_new: context.user_data["pending_ref"]=payload
    if not await gate(update,context): return
    await apply_pending_referral(update,context)
    if context.user_data.get("pending_payload"):
        await show_main(update.message,u.id,context); await process_pending(update,context); return
    await show_main(update.message,u.id,context)
    if is_admin(u.id): await order_desk.admin_notice(update.message)
async def closeticket_cmd(update,context):
    """BUG FIX (v9.1): this was previously matched inside text_handler via
    `text.lower().startswith("/closeticket")`, but text_handler is only
    registered on `filters.TEXT & ~filters.COMMAND` - Telegram tags any
    message starting with "/" as a command, so that branch could NEVER run.
    /closeticket silently did nothing at all. Now a real, properly
    registered CommandHandler."""
    if not is_admin(update.effective_user.id):
        await reply_bq(update.message,f"{pe()} <b>{ff('ADMIN ONLY')}</b>"); return
    parts=update.message.text.split(maxsplit=2)
    if len(parts)>=2 and parts[1].isdigit():
        reply=parts[2] if len(parts)>2 else None
        ok=close_ticket(int(parts[1]),reply)
        await reply_bq(update.message,f"{pe()} Ticket #{parts[1]} {'closed' if ok else 'not found'}",reply_markup=interface.main_kb(True))
        if ok and reply:
            # NEW (v9.1): the ticket's own user never used to get the admin's
            # reply pushed to them - they'd only see it if they happened to
            # open "My Tickets" again themselves.
            t=next((t for t in DB["tickets"] if t.get("id")==int(parts[1])),None)
            if t:
                try: await push(context.bot,t["user"],f"{pe()} <b>{ff('TICKET REPLY')}</b>\n├── Ticket #{parts[1]}\n└── {html.escape(reply)}")
                except Exception: pass
    else:
        await reply_bq(update.message,f"{pe()} Usage: /closeticket ID reply-text")

def reset_flow(context):
    context.user_data["state"]=None
    for k in ("pending_file","pending_price","send_target","pending_ban","pending_broadcast","pm_bot","pm_choices","as_item","x_pay","x_method","x_ticket"):
        context.user_data.pop(k,None)
    hosting_engine.clear_flow(context)

async def cancel_cmd(update,context):
    hosting_engine.WAITING.pop(update.effective_user.id,None)
    order_desk.forget_open(update.effective_user.id)
    reset_flow(context); interface.reset_menu(context)
    await reply_bq(update.message,f"{pe('✅')} Cancelled",reply_markup=interface.main_kb(is_admin(update.effective_user.id)))

async def myorders_cmd(update,context):
    if await gate(update,context): await my_payments(update.message,update.effective_user.id)

async def orders_cmd(update,context):
    """/orders opens the order center, /order <TrxID|number|user> finds one."""
    if not is_admin(update.effective_user.id): await reply_bq(update.message,f"{pe()} <b>{ff('ADMIN ONLY')}</b>"); return
    reset_flow(context)
    words=update.message.text.split(maxsplit=1)
    if len(words)==2 and words[0].split("@")[0].lower()=="/order": await order_desk.search(update.message,words[1])
    else: await order_desk.center(update.message)

async def paysupport_cmd(update,context):
    await reply_bq(update.message,f"{pe('💳')} Payment problem? Tap Support and describe it. Include the date and amount of Stars.")

async def refund_cmd(update,context):
    """/refund <user_id> <telegram_payment_charge_id>"""
    if not is_admin(update.effective_user.id): return
    parts=update.message.text.split()
    if len(parts)!=3 or not parts[1].isdigit():
        await reply_bq(update.message,f"{pe('ℹ️')} Usage: /refund user_id charge_id"); return
    try:
        await context.bot.refund_star_payment(user_id=int(parts[1]),telegram_payment_charge_id=parts[2])
    except TelegramError as e:
        await reply_bq(update.message,f"{pe('❌')} Refund failed: {html.escape(str(e))}"); return
    admin_log(update.effective_user.id,f"refund {parts[1]} {parts[2]}")
    await reply_bq(update.message,f"{pe('✅')} Refunded. Remove the granted coins/VIP/time manually.")

async def unknown_cmd(update,context):
    """BUG FIX (v9.1): an unrecognized /command used to get NO reply at all
    (filters.ALL & ~filters.COMMAND and filters.TEXT & ~filters.COMMAND both
    exclude it, and no catch-all existed) - confusing silence for users who
    mistype a command. Registered last so it only fires when nothing more
    specific matched."""
    await reply_bq(update.message,f"{pe()} <b>{ff('UNKNOWN COMMAND')}</b>\n└── Try /help for the command list")

async def simple_cmd(update,context):
    cmd=update.message.text.split()[0].lower().split("@")[0]
    if update.effective_chat.type!="private" and cmd!="/ping": return
    if cmd=="/admin":
        if not is_admin(update.effective_user.id): await reply_bq(update.message,f"{pe()} <b>{ff('ADMIN ONLY')}</b>"); return
        await show_admin(update.message); return
    if cmd=="/emojiid":
        context.user_data["state"]="await_emojiid"
        await reply_bq(update.message,f"{pe()} <b>{ff('EMOJI ID')}</b>\n└── Send any Premium Emoji"); return
    if not await gate(update,context): return
    if cmd=="/gen": await do_generate(update.message,1,context)
    elif cmd=="/bulk": await bulk_menu(update.message)
    elif cmd=="/help": await reply_bq(update.message,help_text(),reply_markup=main_inline(is_admin(update.effective_user.id),is_vip(update.effective_user.id)))
    elif cmd=="/about": await reply_bq(update.message,f"{pe()} <b>{ff('ABOUT TARGS CODE')}</b>\n├── Brand: {BRAND}\n├── Developer: {DEVELOPER}\n└── Version: {VERSION}")
    elif cmd=="/id":
        u=update.effective_user; await reply_bq(update.message,f"{pe()} <b>{ff('USER INFO')}</b>\n├── Name: {html.escape(u.full_name)}\n├── ID: <code>{u.id}</code>\n├── Coins: {coins_of(u.id)}\n└── Role: {'Admin' if is_admin(u.id) else 'User'}")
    elif cmd=="/ping":
        up=int(time.time()-START); await reply_bq(update.message,f"{pe()} <b>{ff('TARGS CODE PING')}</b>\n├── Status: Online\n└── Uptime: {up//3600}h {(up%3600)//60}m {up%60}s")
async def bulk_menu(message):
    kb=InlineKeyboardMarkup([[btn("📦 5x","gen_5","primary"),btn("📦 10x","gen_10","primary")],[btn("📦 20x","gen_20","success"),btn("📦 50x","gen_50","success")],[btn("⬅ Back","menu_main","danger")]])
    await reply_bq(message,f"{pe()} <b>{ff('TARGS CODE BULK')}</b>\n└── Select quantity",reply_markup=kb)
async def show_admin(message):
    await order_desk.admin_notice(message)
    await reply_bq(message,f"{pe()} <b>{ff('TARGS CODE ADMIN PANEL')}</b>\n├── Users: {len(DB['users'])} | Files: {len(DB['files'])}\n├── Channels: {len(DB['channels'])} | Banned: {len(DB['banned'])}\n├── Maintenance: {'ON' if DB['maintenance'] else 'OFF'} | Force Join: {'ON' if DB['force_join'] else 'OFF'}\n└── Select an option",reply_markup=admin_inline())
async def on_join_request(update,context):
    req=update.chat_join_request; user=req.from_user
    keys={str(req.chat.id)}|({f"@{req.chat.username}".casefold()} if req.chat.username else set())
    channel=next((c for c in DB["channels"] if channel_keys(c)&keys),None)
    if channel is None: return   # a request for some other group is none of our business
    saved=DB["join_requests"].setdefault(str(user.id),[])
    saved.extend(k for k in keys if k not in saved)
    if not channel.get("id"): channel["id"]=str(req.chat.id)
    if not channel.get("title"): channel["title"]=req.chat.title or ""
    save()
    if not DB["force_join"]: return
    context.bot_data.get("join_ok",{}).clear()
    missing=await check_joined(context,user.id)
    target=getattr(req,"user_chat_id",None) or user.id
    if missing:
        text,keyboard=join_view(missing)
        await push(context.bot,target,f"{pe('✅')} Request received.\n\n{text}",keyboard)
    else:
        await push(context.bot,target,f"{pe('✅')} <b>{ff('VERIFIED')}</b>\nRequest received. You can use the bot now.",
                   InlineKeyboardMarkup([[btn("▶ Continue","verify_join","success")]]))

async def verify_join(update,context):
    q=update.callback_query; uid=q.from_user.id
    if uid in DB["banned"] or (DB["maintenance"] and not is_admin(uid)):
        await gate(update,context); return
    context.bot_data.get("join_ok",{}).pop((uid,tuple(str(c["chat_id"]) for c in DB["channels"])),None)
    missing=await check_joined(context,uid)
    if missing:
        names=", ".join(channel_name(c,i) for i,c in enumerate(missing,1))
        await q.answer(f"Not joined yet: {names}"[:190],show_alert=True)
        text,keyboard=join_view(missing)
        await interface.edit_bq(q.message,text,keyboard)   # joined channels disappear from the same message
        return
    await interface.edit_bq(q.message,f"{pe('✅')} <b>{ff('VERIFIED')}</b>\nThank you for joining. Welcome!",None)
    if need_phone(uid): await ask_phone(q.message); return
    await reply_bq(q.message,f"{pe('🏠')} <b>{ff('MAIN MENU')}</b>\nThe keyboard is ready below.",reply_markup=interface.main_kb(is_admin(uid)))
    await reply_bq(q.message,"Choose what you want to do:",reply_markup=main_inline(is_admin(uid),is_vip(uid)))
    await apply_pending_referral(update,context)
    await process_pending(update,context)

async def callback(update,context):
    try:
        await _route_callback(update,context)
    finally:
        try: await update.callback_query.answer()
        except TelegramError: pass  # already answered with an alert

async def _route_callback(update,context):
    q=update.callback_query; uid=q.from_user.id; data=q.data
    if q.message is None or q.message.chat.type!="private": return
    if not hasattr(q.message,"reply_text"):   # Telegram no longer lets the bot use a very old message
        await q.answer("মেনুটা পুরনো হয়ে গেছে, /start দিন",show_alert=True); return
    if rate_limited(context,uid):
        await q.answer("Too fast. Wait a few seconds.",show_alert=True); return
    if data=="verify_join":
        await verify_join(update,context); return
    if data.startswith("as_"):
        await care_center.on_callback(update,context,data); return
    if data.startswith("admin_") or data=="admin_panel":
        if not is_admin(uid): await q.answer("Admin only",show_alert=True); return
        await admin_callback(update,context,data); return
    if uid in DB["banned"]: await q.answer("You are banned",show_alert=True); return
    if data.startswith("x_"):
        if not await gate(update,context): return
        await on_callback(update,context,data); return
    if data.startswith("pm_"):
        if not await gate(update,context): return
        if data=="pm_home_0": await hosting_engine.home(q.message,uid)
        else: await hosting_engine.on_callback(update,context,data)
        return
    if data=="hosting_menu":
        if await gate(update,context): await hosting_engine.hosting_menu(q.message,uid,is_admin(uid))
        return
    if data in ("group_add","group_my_list"):
        if await gate(update,context):
            await (start_add_to_group if data=="group_add" else my_groups_list)(update,context)
        return
    if data=="ticket_open": data="support"
    if data=="help_menu": data="help"
    if data=="about_menu": data="about"
    if data.startswith("host_"):
        if not await gate(update,context): return
        await hosting_engine.handle_hosting_callback(update,context,data,uid,is_admin(uid)); return
    if data=="noop": return
    if not await gate(update,context): return
    if data=="menu_main": await reply_bq(q.message,f"{pe()} <b>{ff('TARGS CODE MAIN MENU')}</b>",reply_markup=main_inline(is_admin(uid),is_vip(uid)))
    elif data.startswith("gen_"): await do_generate(q.message,int(data[4:]),context)
    elif data=="bulk_menu": await bulk_menu(q.message)
    elif data=="shop_paid": await shop_screen(q.message,True)
    elif data=="shop_free": await shop_screen(q.message,False)
    elif data.startswith("file_"): await deliver_file(update,context,data[5:])
    elif data.startswith("rate_up_") or data.startswith("rate_down_"):
        up=data.startswith("rate_up_"); code=data.split("_",2)[2]
        r=rate_file(code,uid,up); await q.answer("Thanks for rating!")
        try: await q.edit_message_reply_markup(InlineKeyboardMarkup([rating_row(code,r["up"],r["down"])]))
        except Exception: pass
    elif data=="vip_info":
        rows=[[btn(f"Extend - {VIP_PRICE} Coins" if is_vip(uid) else f"Buy VIP - {VIP_PRICE} Coins","buy_vip","success")]]
        if STARS_ENABLED: rows.append([btn(f"⭐ Buy VIP - {STAR_VIP_PRICE} Stars (instant)","starbuy_vip","success")])
        rows.append([btn("⬅ Back","menu_main","danger")])
        if is_vip(uid):
            exp=vip_expiry(uid); left=max(0,math.ceil((exp-time.time())/86400))
            await reply_bq(q.message,f"{pe('👑')} <b>{ff('VIP MEMBERSHIP')}</b>\n├── Status: Active ✅\n├── Days left: {left}\n└── Every paid file is free for you",reply_markup=InlineKeyboardMarkup(rows))
        else:
            await reply_bq(q.message,f"{pe('👑')} <b>{ff('VIP MEMBERSHIP')}</b>\n├── Price: {VIP_PRICE} Coins for {VIP_DAYS} days\n├── Benefit: every paid file without coins\n└── Your coins: {coins_of(uid)}",reply_markup=InlineKeyboardMarkup(rows))
    elif data=="buy_vip":
        if coins_of(uid)<VIP_PRICE: await q.answer(f"Not enough coins. Need {VIP_PRICE}, you have {coins_of(uid)}. Get more: Daily Bonus, Refer, Coupon or Buy Coins.",show_alert=True); return
        add_coins(uid,-VIP_PRICE); grant_vip(uid,VIP_DAYS); order_desk.record("vip",uid,f"{VIP_DAYS} days",f"{VIP_PRICE} Coins")
        await reply_bq(q.message,f"{pe()} <b>{ff('VIP ACTIVATED')}</b>\n├── Days: {VIP_DAYS}\n└── Balance: {coins_of(uid)} Coins",reply_markup=main_inline(is_admin(uid),True))
    elif data=="starbuy_vip":
        if not STARS_ENABLED: await q.answer("Stars payments are disabled",show_alert=True); return
        await send_stars_invoice(context,q.message.chat_id,f"{BRAND} VIP Membership",
            f"{VIP_DAYS} days of VIP - skip coins on every paid file",STAR_VIP_PRICE,"vip:stars")
    elif data=="buy_coins_stars":
        if not STARS_ENABLED: await q.answer("Stars payments are disabled",show_alert=True); return
        rows=[[btn(f"⭐ {label} - {stars} Stars",f"starbuy_coins_{label}","success")] for label,(coins,stars) in STAR_COIN_PACKS.items()]
        rows.append([btn("⬅ Back","my_coins","danger")])
        await reply_bq(q.message,f"{pe()} <b>{ff('BUY COINS WITH STARS')}</b>\n└── Instant, no admin wait",reply_markup=InlineKeyboardMarkup(rows))
    elif data.startswith("starbuy_coins_"):
        label=data[len("starbuy_coins_"):]
        if label not in STAR_COIN_PACKS: await q.answer("Pack not found",show_alert=True); return
        coins,stars=STAR_COIN_PACKS[label]
        await send_stars_invoice(context,q.message.chat_id,f"{BRAND} - {label}",f"{coins} coins for your {BRAND} wallet",stars,f"coins:{label}")
    elif data.startswith("starbuy_host_"):
        label=data[len("starbuy_host_"):]
        if label not in STAR_HOSTING_PLANS: await q.answer("Plan not found",show_alert=True); return
        hours,stars=STAR_HOSTING_PLANS[label]
        await send_stars_invoice(context,q.message.chat_id,f"{BRAND} Hosting - {label}",f"{hours} hours of bot hosting time",stars,f"hosting:{label}")
    elif data.startswith("confirm_buy_"):
        code=data[12:]; f=DB["files"].get(code)
        if not f: await q.answer("File not found",show_alert=True); return
        price=int(f["price"])
        if code in DB["purchases"].get(str(uid),[]): await deliver_file(update,context,code); return
        if is_vip(uid) or is_admin(uid): await deliver_file(update,context,code); return
        if coins_of(uid)<price: await q.answer(f"Not enough coins. Need {price}, you have {coins_of(uid)}. Get more: Daily Bonus, Refer, Coupon or Buy Coins.",show_alert=True); return
        add_coins(uid,-price); DB["purchases"].setdefault(str(uid),[]).append(code); save(); order_desk.record("file",uid,f.get("name",code),f"{price} Coins")
        await reply_bq(q.message,f"{pe('✅')} <b>{ff('PURCHASE SUCCESS')}</b>\n├── Paid: {price} Coins\n├── Balance: {coins_of(uid)} Coins\n└── Sending your file now...")
        await deliver_file(update,context,code)

    elif data.startswith(("shop_paid_","shop_free_")):
        parts=data.split("_"); keep=parts[3] if len(parts)>3 else ""
        await shop_screen(q.message,parts[1]=="paid",int(parts[2]),category=category_of(keep[1:]) if keep.startswith("c") else None,
                          query=QUERIES.get(keep[1:]) if keep.startswith("q") else None)
    elif data=="categories":
        await reply_bq(q.message,f"{pe()} <b>{ff('TARGS CODE CATEGORIES')}</b>\n└── Select category",reply_markup=InlineKeyboardMarkup([[btn(c[:40],f"cat_{short_key(c)}","primary")] for c in categories()[:90]]+[[btn("⬅ Back","menu_main","danger")]]))
    elif data.startswith(("cat_","catpaid_","catfree_")):
        kind,_,key=data.partition("_"); cat=category_of(key)
        if cat is None: await q.answer("This category no longer exists",show_alert=True); return
        if kind!="cat": await shop_screen(q.message,kind=="catpaid",0,category=cat); return
        await reply_bq(q.message,f"{pe()} <b>{html.escape(ff(cat[:60]))}</b>\n└── Select type",reply_markup=InlineKeyboardMarkup([[btn("💎 Paid Files",f"catpaid_{key}","danger"),btn("🎁 Free Files",f"catfree_{key}","success")],[btn("⬅ Back","categories","danger")]]))
    elif data=="search_files":
        context.user_data["state"]="await_search"; await reply_bq(q.message,f"{pe('🔍')} <b>{ff('SEARCH FILES')}</b>\n├── Type part of the file name\n└── বন্ধ করতে /cancel")
    elif data=="coupon":
        context.user_data["state"]="await_coupon"; await reply_bq(q.message,f"{pe('🏷')} <b>{ff('COUPON CODE')}</b>\n├── Type your coupon code\n└── বন্ধ করতে /cancel")
    elif data=="support":
        context.user_data["state"]="await_support"; await reply_bq(q.message,support_text())
    elif data=="my_tickets":
        mine=[t for t in DB["tickets"] if t["user"]==uid][-10:]
        if not mine: await reply_bq(q.message,f"{pe('📨')} <b>{ff('MY TICKETS')}</b>\n└── No tickets yet. Use 🎫 Support to ask something.")
        else:
            lines=[f"{pe()} <b>{ff('MY TICKETS')}</b>"]
            for t in mine:
                lines.append(f"├── #{t['id']} [{t['status'].upper()}]: {html.escape(t['text'][:60])}"+(f"\n│    Reply: {html.escape(t['reply'][:150])}" if t.get("reply") else ""))
            await reply_bq(q.message,"\n".join(lines))
    elif data=="leaderboard":
        top=sorted(DB["referrals"].items(),key=lambda x:-len(x[1]))[:10]
        lines=[f"{pe()} <b>{ff('TOP REFERRERS')}</b>"]+([f"{ {1:'🥇',2:'🥈',3:'🥉'}.get(i,f'{i}.')} <code>{u}</code> — {len(v)} referrals" for i,(u,v) in enumerate(top,1)] or ["└── No referrals yet. Be the first!"])
        await reply_bq(q.message,"\n".join(lines))
    elif data=="my_coins":
        rows=[[btn("⭐ Buy Coins with Stars (instant)","buy_coins_stars","success")]] if STARS_ENABLED else []
        kb=InlineKeyboardMarkup(rows+list(main_inline(is_admin(uid),is_vip(uid)).inline_keyboard)) if rows else main_inline(is_admin(uid),is_vip(uid))
        await reply_bq(q.message,f"{pe('💰')} <b>{ff('MY COINS')}</b>\n├── Balance: <b>{coins_of(uid)}</b> Coins\n├── Referrals: {len(DB['referrals'].get(str(uid),[]))}\n└── Purchases: {len(DB['purchases'].get(str(uid),[]))}\n\nআরও কয়েন: 🎯 Daily Bonus, 🤝 Refer, 🏷 Coupon",reply_markup=kb)
    elif data=="refer":
        link=await refer_link(context,uid)
        await reply_bq(q.message,refer_text(uid,link))
    elif data=="daily":
        claimed,amount,days=claim_daily(uid)
        if not claimed: await q.answer(f"You already claimed today's bonus ({days} days in a row). Come back tomorrow.",show_alert=True)
        else: await reply_bq(q.message,f"{pe('🎯')} <b>{ff('DAILY BONUS')}</b>\n├── Added: +{amount} Coins\n├── Balance: {coins_of(uid)} Coins\n├── Days in a row: {days} 🔥\n└── কাল আবার নিলে streak থাকবে")
    elif data=="purchases":
        bought=[c for c in DB["purchases"].get(str(uid),[]) if c in DB["files"]]
        if not bought: await reply_bq(q.message,f"{pe('🛍')} <b>{ff('MY PURCHASES')}</b>\n└── Nothing yet. Files you buy stay here.")
        else: await reply_bq(q.message,f"{pe('🛍')} <b>{ff('MY PURCHASES')}</b>\n└── Tap a file to download it again (free)",reply_markup=InlineKeyboardMarkup([[btn(DB["files"][c]["name"][:35],f"file_{c}","success")] for c in bought]))
    elif data=="export":
        batch=context.user_data.get("last_batch",[])
        if not batch: await q.answer("Generate first",show_alert=True)
        else: await context.bot.send_document(q.message.chat_id,document=json.dumps(batch,indent=2,default=str).encode(),filename="targs_code_profiles.json")
    elif data=="my_id":
        u=q.from_user; await reply_bq(q.message,f"{pe()} <b>{ff('USER INFO')}</b>\n├── ID: <code>{u.id}</code>\n└── Coins: {coins_of(uid)}")
    elif data=="help": await reply_bq(q.message,help_text(),reply_markup=main_inline(is_admin(uid),is_vip(uid)))
    elif data=="about": await reply_bq(q.message,f"{pe()} <b>{ff('ABOUT TARGS CODE')}</b>\n├── Developer: {DEVELOPER}\n└── Version: {VERSION}")

async def admin_callback(update,context,data):
    q=update.callback_query
    # SECURITY FIX: ask for explicit confirmation before destructive actions
    if data=="admin_ban":
        context.user_data["state"]="await_ban"; await reply_bq(q.message,f"{pe()} <b>{ff('TARGS CODE ADMIN')}</b>\n└── Send user ID to ban"); return
    if data=="admin_restore":
        await reply_bq(q.message,f"{pe()} <b>{ff('RESTORE DATABASE - WARNING')}</b>\n├── This REPLACES all current data\n└── Confirm before uploading the backup file",reply_markup=confirm_kb("admin_restore_confirm")); return
    if data=="admin_restore_confirm":
        context.user_data["state"]="await_restore"
        await reply_bq(q.message,f"{pe()} <b>{ff('TARGS CODE ADMIN')}</b>\n└── Upload backup .db file now"); return
    if data=="admin_ban_confirm":
        t=context.user_data.pop("pending_ban",None)
        if t is None:
            await reply_bq(q.message,f"{pe()} Nothing to confirm",reply_markup=admin_inline()); return
        if t not in DB["banned"]: DB["banned"].append(t); save()
        admin_log(q.from_user.id,f"ban {t}")
        await reply_bq(q.message,f"{pe()} <b>{ff('USER BANNED')}</b>\n└── <code>{t}</code>",reply_markup=admin_inline()); return
    if data in ("admin_maintenance","admin_forcejoin","admin_clear_req","admin_backup"): admin_log(q.from_user.id,data)
    if data=="admin_panel": await show_admin(q.message); return
    states={"admin_add_file":"await_file_upload","admin_delete_file":"await_delete_file","admin_add_channel":"await_channel","admin_remove_channel":"await_remove_channel","admin_send_user":"await_send_user_id","admin_broadcast":"await_broadcast_post","admin_post_channels":"await_channel_post","admin_add_coins":"await_add_coins","admin_remove_coins":"await_remove_coins","admin_set_coins":"await_set_coins","admin_user_control":"await_user_control","admin_unban":"await_unban","admin_welcome":"await_welcome","admin_refer_bonus":"await_refer_bonus","admin_daily_bonus":"await_daily_bonus","admin_create_coupon":"await_create_coupon","admin_grant_vip":"await_grant_vip","admin_grant_hosting":"await_grant_hosting"}
    prompts={"await_file_upload":"Upload any file now","await_delete_file":"Send file code from File List link (after file_)","await_channel":"Send the channel: @username, or -100id with its invite link, or just forward a post from that channel. The bot must be ADMIN there.","await_remove_channel":"Send channel number","await_send_user_id":"Send target user ID, then send any post/file","await_broadcast_post":"Send any post/file/photo/video to broadcast to all users","await_channel_post":"Send any post/file to post in all force-join channels","await_add_coins":"Send: user_id amount","await_remove_coins":"Send: user_id amount","await_set_coins":"Send: user_id amount","await_user_control":"Send user ID","await_unban":"Send user ID to unban","await_welcome":"Send welcome text","await_refer_bonus":"Send refer bonus amount","await_daily_bonus":"Send daily bonus amount","await_create_coupon":"Send: CODE amount max_uses days  Example: TARGS100 100 50 7","await_grant_vip":"Send: user_id days  Example: 123456789 30","await_grant_hosting":"Send: user_id hours  Example: 123456789 24"}
    if data in states:
        context.user_data["state"]=states[data]
        await reply_bq(q.message,f"{pe()} <b>{ff('TARGS CODE ADMIN')}</b>\n└── {prompts[states[data]]}"); return
    if data=="admin_file_list": await show_file_list(q.message,context,admin_inline())
    elif data=="admin_list_channel": await show_channel_list(q.message,admin_inline(),context.bot)
    elif data in ("admin_stats",): await show_statistics(q.message,admin_inline())
    elif data=="admin_maintenance": DB["maintenance"]=not DB["maintenance"]; save(); await show_admin(q.message)
    elif data=="admin_forcejoin": DB["force_join"]=not DB["force_join"]; save(); await show_admin(q.message)
    elif data=="admin_clear_req": DB["join_requests"]={}; save(); await reply_bq(q.message,f"{pe()} Join requests cleared",reply_markup=admin_inline())
    elif data=="admin_backup": await send_backup(q.message,context)
    elif data=="admin_tickets": await show_tickets(q.message,admin_inline())
    elif data=="admin_logs": await show_admin_logs(q.message,admin_inline())
    elif data=="admin_health": await show_health(q.message,admin_inline(),context)
    elif data in ("admin_group_stats","admin_abuse_reports"):
        await (show_group_stats if data=="admin_group_stats" else show_abuse_reports)(q.message,admin_inline())
    elif data=="admin_broadcast_go": await run_broadcast(q.message,context,q.from_user.id)
    elif data=="admin_export_users": await export_users(q.message,context)
    elif data=="admin_export_report": await export_report(q.message,context)

# ---- shared admin display helpers (used by both the legacy inline panel and
# the new reply-keyboard category menus, so the logic lives in one place) ----
async def show_group_stats(m,markup=None):
    nu=sum(len(v) for v in DB["user_groups"].values())
    await reply_bq(m,f"{pe('🛡')} <b>{ff('GROUP GUARD STATS')}</b>\n├── Protected groups: {len(DB['groups'])}\n├── User-group links: {nu}\n└── Abuse reports: {len(DB['abuse_reports'])}",reply_markup=markup)

async def show_abuse_reports(m,markup=None):
    lines=[f"{pe('🚨')} <b>{ff('ABUSE REPORTS')}</b>"]+([f"├── uid={r.get('uid')} chat={r.get('chat_id')} · {html.escape(str(r.get('reason')))}" for r in DB["abuse_reports"][-15:]] or ["└── None yet"])
    await reply_bq(m,"\n".join(lines),reply_markup=markup)

async def run_broadcast(m,context,admin_id):
    job=context.user_data.pop("pending_broadcast",None)
    if not job: await reply_bq(m,f"{pe('ℹ️')} Nothing to broadcast"); return
    targets=[u for u in DB["users"] if u not in DB["banned"]]
    await reply_bq(m,f"{pe('📢')} Broadcast started for {len(targets)} users")
    async def run():
        sem=asyncio.Semaphore(BROADCAST_CONCURRENCY); ok=fail=0
        async def send_one(user_id):
            nonlocal ok,fail
            async with sem:
                if await safe_copy(context,user_id,job[0],job[1]): ok+=1
                else: fail+=1
                await asyncio.sleep(BROADCAST_DELAY)  # keeps the total rate under Telegram limits
        await asyncio.gather(*(send_one(u) for u in targets))
        admin_log(admin_id,f"broadcast ok={ok} fail={fail}")
        await reply_bq(m,f"{pe('✅')} <b>{ff('BROADCAST DONE')}</b>\n├── Success: {ok}\n└── Failed: {fail}",reply_markup=admin_inline())
    context.application.create_task(run())

async def show_file_list(m,context,markup=None):
    if not DB["files"]: await reply_bq(m,f"{pe()} <b>{ff('FILE LIST')}</b>\n└── No file",reply_markup=markup); return
    lines=[f"{pe()} <b>{ff('TARGS CODE FILE LIST')}</b>"]
    for code,f in list(DB["files"].items())[:30]:
        up,down=rating_of(code)
        lines.append(f"├── <b>{html.escape(f['name'])}</b> | {f['price']} Coins | DL {f.get('downloads',0)} | 👍{up} 👎{down}\n│ Code: <code>{code}</code>\n│ <code>{await file_link(context,code)}</code>")
    await reply_bq(m,"\n".join(lines),reply_markup=markup)

async def show_channel_list(m,markup=None,bot=None):
    lines=[f"{pe('📢')} <b>{ff('FORCE JOIN CHANNELS')}</b>",f"Force join is {'ON' if DB['force_join'] else 'OFF'}",""]
    for i,c in enumerate(DB["channels"],1):
        lines.append(f"{i}. <b>{html.escape(channel_name(c,i))}</b> (<code>{html.escape(str(c['chat_id']))}</code>)")
        if bot:
            ok,report=await channel_report(bot,c)
            lines.append(f"    {'✅' if ok else '⚠️'} {html.escape(report)}")
    if not DB["channels"]: lines.append("No channel added yet.")
    await reply_bq(m,"\n".join(lines),reply_markup=markup)

async def show_statistics(m,markup=None):
    await reply_bq(m,f"{pe()} <b>{ff('STATISTICS')}</b>\n├── Users: {len(DB['users'])}\n├── Files: {len(DB['files'])}\n├── Channels: {len(DB['channels'])}\n├── Banned: {len(DB['banned'])}\n├── VIP members: {len(DB['vip'])}\n├── Hosted bots: {len(DB['hosted_bots'])}\n├── Generated: {DB['total_generated']}\n└── Purchases: {sum(len(v) for v in DB['purchases'].values())}",reply_markup=markup)

async def send_backup(m,context):
    tmp=os.path.join(database.DATA_DIR,"backup_export.db")
    try:
        database.snapshot(tmp)
        with open(tmp,"rb") as fh: await interface.send_doc(context.bot,m.chat_id,fh,f"{pe('💾')} <b>{ff('TARGS CODE BACKUP')}</b>","targs_code_backup.db")
    finally:
        if os.path.exists(tmp): os.remove(tmp)

async def show_tickets(m,markup=None):
    tickets=DB["tickets"][-10:]
    lines=[f"{pe()} <b>{ff('SUPPORT TICKETS')}</b>"]+([f"├── #{t['id']} [{t['status'].upper()}] <code>{t['user']}</code>: {html.escape(t['text'][:250])}" for t in tickets] or ["└── No ticket"])
    lines.append("└── Reply: tap the button below")
    await reply_bq(m,"\n".join(lines),reply_markup=markup)
    rows=open_ticket_rows()
    if rows: await reply_bq(m,f"{pe('↩')} Open tickets: tap to reply",reply_markup=InlineKeyboardMarkup(rows))

async def show_admin_logs(m,markup=None):
    lines=[f"{pe()} <b>{ff('ADMIN LOGS')}</b>"]+([f"├── <code>{l['admin']}</code> {html.escape(l['action'])} ({time.strftime('%Y-%m-%d %H:%M',time.localtime(l.get('ts',0)))})" for l in DB["logs"][-15:]] or ["└── No log"])
    await reply_bq(m,"\n".join(lines),reply_markup=markup)

async def assistant_cmd(update,context):
    if not is_admin(update.effective_user.id): await reply_bq(update.message,f"{pe()} <b>{ff('ADMIN ONLY')}</b>"); return
    reset_flow(context); await care_center.home(update.message)

async def doctor_cmd(update,context):
    if not is_admin(update.effective_user.id): await reply_bq(update.message,f"{pe()} <b>{ff('ADMIN ONLY')}</b>"); return
    await reply_bq(update.message,care_center.doctor(bool(context.job_queue)))

async def links_cmd(update,context):
    """Every way of publishing a website: which one works, and why the others do not."""
    if not is_admin(update.effective_user.id): await reply_bq(update.message,f"{pe()} <b>{ff('ADMIN ONLY')}</b>"); return
    lines=link_gateway.status_lines()
    link_gateway.show_board(lines)
    body="\n".join(f"├── <b>{html.escape(name)}</b>\n│ └─● {html.escape(state)}" for name,state in lines)
    await reply_bq(update.message,f"{pe('🌐')} <b>{ff('WEBSITE LINKS')}</b>\n{body}")

async def show_health(m,markup=None,context=None):
    await reply_bq(m,care_center.doctor(context is None or bool(context.job_queue)),reply_markup=markup)

async def export_users(m,context):
    await context.bot.send_document(m.chat_id,document="\n".join(map(str,DB["users"])).encode(),filename="targs_code_users.txt")

async def export_report(m,context):
    buf=io.StringIO(); w=csv.writer(buf)
    # v9.1: name/@username/first-seen/last-seen now come from database.touch_user
    # (previously DB["users"] was a bare id list - this data didn't exist anywhere).
    w.writerow(["user_id","name","username","first_seen","last_seen","coins","hosting_hours_left","referrals","purchases","vip_until","banned","phone","country"])
    for u in DB["users"]:
        su=str(u); p=DB["profiles"].get(su,{})
        name=(p.get("first_name","")+" "+p.get("last_name","")).strip()
        if name[:1] in ("=","+","-","@"): name="'"+name
        fs=time.strftime("%Y-%m-%d",time.localtime(p["first_seen"])) if p.get("first_seen") else ""
        ls=time.strftime("%Y-%m-%d %H:%M",time.localtime(p["last_seen"])) if p.get("last_seen") else ""
        w.writerow([u,name,p.get("username",""),fs,ls,coins_of(u),round(hosting_seconds_of(u)/3600,2),len(DB["referrals"].get(su,[])),len(DB["purchases"].get(su,[])),DB["vip"].get(su,""),u in DB["banned"],"'"+DB["phones"][su]["phone"] if su in DB.get("phones",{}) else "",DB.get("phones",{}).get(su,{}).get("country","")])
    await interface.send_doc(context.bot,m.chat_id,buf.getvalue().encode("utf-8-sig"),f"{pe('📈')} <b>{ff('SALES REPORT')}</b>","targs_code_report.csv")

async def show_wallet(m,uid):
    h=hosting_seconds_of(uid); hh=h//3600; hm=(h%3600)//60
    rows=[]
    if STARS_ENABLED:
        rows.append([btn("⭐ Buy Coins","buy_coins_stars","success"),btn("⭐ Buy VIP","starbuy_vip","success")])
    kb=InlineKeyboardMarkup(rows) if rows else None
    await reply_bq(m,f"{pe('💰')} <b>{ff('MY WALLET')}</b>\n"
                   f"<b>Balance</b>\n├── Coins: {coins_of(uid)}\n├── Hosting time: {hh}h {hm}m\n└── VIP: {'Active ✅' if is_vip(uid) else 'Not active'}\n\n"
                   f"<b>Activity</b>\n├── Referrals: {len(DB['referrals'].get(str(uid),[]))}\n├── Purchases: {len(DB['purchases'].get(str(uid),[]))}\n"
                   f"├── Hosted bots: {len(user_bots(uid))}\n└── Coupons used: {len(DB['used_coupons'].get(str(uid),[]))}",reply_markup=kb)

async def admin_content_capture(update,context):
    # Runs in group -1: captures ANY post type when a user is mid-upload.
    uid=update.effective_user.id if update.effective_user else None
    if not uid or not update.message: return
    if (update.message.text or "").strip() in interface.ALL_LABELS:
        reset_flow(context); return  # a menu button always leaves the current step
    any_state=context.user_data.get("state")
    if any_state=="await_channel" and is_admin(uid) and not update.message.text:
        context.user_data["state"]=None
        await admin_text_state(update,context,"await_channel","")
        raise ApplicationHandlerStop
    if any_state in ("await_pm_upload","await_pm_file") and not update.message.text:
        if await gate(update,context): await hosting_engine.handle_upload(update,context)
        raise ApplicationHandlerStop
    if any_state in ("await_bot_zip","await_bot_update"):
        if uid in DB["banned"] or (DB["maintenance"] and not is_admin(uid)):
            reset_flow(context); return
        await hosting_engine.handle_bot_zip_upload(update,context,uid)
        raise ApplicationHandlerStop
    state=any_state if is_admin(uid) else None
    if state not in ("await_broadcast_post","await_channel_post","await_send_user_content","await_file_upload","await_restore"):
        return
    m=update.message
    if state=="await_file_upload":
        file_id=name=None; kind="document"; media=m.document or (m.photo[-1] if m.photo else None) or m.video or m.audio or m.voice
        if m.document: file_id,name=m.document.file_id,m.document.file_name or "document"
        elif m.photo: file_id,name,kind=m.photo[-1].file_id,"photo.jpg","photo"
        elif m.video: file_id,name,kind=m.video.file_id,m.video.file_name or "video.mp4","video"
        elif m.audio: file_id,name,kind=m.audio.file_id,m.audio.file_name or "audio.mp3","audio"
        elif m.voice: file_id,name,kind=m.voice.file_id,"voice.ogg","voice"
        if file_id:
            context.user_data["pending_file"]={"file_id":file_id,"name":name,"kind":kind,"size":media.file_size or 0}; context.user_data["state"]="await_file_price"
            await reply_bq(m,f"{pe()} <b>{ff('FILE RECEIVED')}</b>\n├── {html.escape(name)}\n└── Send price: 0 = Free, example 100")
            raise ApplicationHandlerStop
        return

    if state=="await_restore":
        context.user_data["state"]=None
        if not m.document:
            await reply_bq(m,f"{pe()} Please upload the backup .db file",reply_markup=admin_inline()); raise ApplicationHandlerStop
        # SECURITY FIX: download to a temp path and validate before touching the live DB
        tmp_path=database.DATA_FILE+".incoming"
        try:
            tg=await context.bot.get_file(m.document.file_id); await tg.download_to_drive(tmp_path)
            ok,msg=atomic_restore(tmp_path)
            if ok:
                admin_log(uid,"restore_db")
                await reply_bq(m,f"{pe()} <b>{ff('DATABASE RESTORED')}</b>\n└── Restart bot recommended",reply_markup=admin_inline())
            else:
                await reply_bq(m,f"{pe()} <b>{ff('RESTORE REJECTED')}</b>\n└── {html.escape(msg)}",reply_markup=admin_inline())
        except Exception as e:
            await reply_bq(m,f"{pe()} <b>{ff('RESTORE FAILED')}</b>\n└── {html.escape(str(e)[:150])}",reply_markup=admin_inline())
        finally:
            if os.path.exists(tmp_path):
                try: os.remove(tmp_path)
                except Exception: pass
        raise ApplicationHandlerStop
    context.user_data["state"]=None
    if state=="await_send_user_content":
        target=context.user_data.pop("send_target",None)
        ok=await safe_copy(context,target,m.chat_id,m.message_id,retries=1)
        if ok: await reply_bq(m,f"{pe()} <b>{ff('SENT TO USER')}</b>\n└── User: <code>{target}</code>",reply_markup=admin_inline())
        else: await reply_bq(m,f"{pe()} Failed to deliver to that user")
    elif state=="await_channel_post":
        ok=0
        for ch in DB["channels"]:
            if await safe_copy(context,ch["chat_id"],m.chat_id,m.message_id,retries=1): ok+=1
        await reply_bq(m,f"{pe()} <b>{ff('POSTED TO CHANNELS')}</b>\n└── Success: {ok}/{len(DB['channels'])}",reply_markup=admin_inline())
    elif state=="await_broadcast_post":
        context.user_data["pending_broadcast"]=(m.chat_id,m.message_id)
        await reply_bq(m,f"{pe('📢')} Send this post to {len(DB['users'])} users?",reply_markup=confirm_kb("admin_broadcast_go","admin_panel"))
    raise ApplicationHandlerStop

MENU_TITLES={"hosting":"TG BOT HOSTING","admin":"ADMIN PANEL","file":"FILE MENU","user":"USER MENU",
             "broadcast":"BROADCAST MENU","group":"GROUP GUARD","hosting_admin":"HOSTING MENU (ADMIN)","settings":"SETTINGS MENU","stats":"STATS & LOGS"}

async def _show_menu(m,name,uid,admin):
    if name=="hosting": await hosting_engine.hosting_menu(m,uid,admin); return
    if name not in interface.MENU_KB or interface.MENU_KB.get(name) is None:
        await show_main(m,uid,None); return
    await reply_bq(m,interface.menu_text(f"{pe()} <b>{ff(MENU_TITLES.get(name,'MENU'))}</b>",name),reply_markup=interface.MENU_KB[name])

# v9.1: every label here now carries a matching emoji (ui.py) for a
# consistent "premium" look across every admin screen, not just the top
# level. Prompts mention @username now that database.touch_user/
# find_by_username make that resolvable (see resolve_user_token above).
ADMIN_SIMPLE_STATES={"➕ Add Coins":("await_add_coins","Send: user_id_or_@username amount"),"➖ Remove Coins":("await_remove_coins","Send: user_id_or_@username amount"),
    "✏ Set Coins":("await_set_coins","Send: user_id_or_@username amount"),"🚫 Ban User":("await_ban","Send user ID or @username to ban"),
    "✅ Unban User":("await_unban","Send user ID or @username to unban"),"🔍 User Control":("await_user_control","Send user ID or @username"),
    "👑 Grant VIP":("await_grant_vip","Send: user_id_or_@username days"),"🖥 Grant Hosting":("await_grant_hosting","Send: user_id_or_@username hours"),
    "➕ Add Channel":("await_channel","Send the channel: @username, or -100id with its invite link, or just forward a post from that channel. The bot must be ADMIN there."),"➖ Remove Channel":("await_remove_channel","Send channel number"),
    "✉ Send Post to User":("await_send_user_id","Send target user ID or @username, then send any post/file"),
    "📢 Broadcast Post":("await_broadcast_post","Send any post/file/photo/video to broadcast"),
    "📤 Post to Channels":("await_channel_post","Send any post/file to post in all channels"),
    "📝 Set Welcome":("await_welcome","Send welcome text"),"🎁 Set Refer Bonus":("await_refer_bonus","Send amount"),
    "🎯 Set Daily Bonus":("await_daily_bonus","Send amount"),"🏷 Create Coupon":("await_create_coupon","Send: CODE amount max_uses days"),
    "📥 Add File":("await_file_upload","Upload any file now"),"🗑 Delete File":("await_delete_file","Send file code to delete")}

async def handle_menu_text(update,context,text,uid,admin):
    m=update.message
    # ---------------- top-level user menu ----------------
    if text=="🎲 Generate":
        if not await gate(update,context): return True
        await do_generate(m,1,context); return True
    if text=="📦 Bulk Generate":
        if not await gate(update,context): return True
        await bulk_menu(m); return True
    if text=="🛒 Shop":
        if not await gate(update,context): return True
        await reply_bq(m,f"{pe()} <b>{ff('SHOP')}</b>\n└── Choose",reply_markup=InlineKeyboardMarkup([[btn("💎 Paid Files","shop_paid","danger"),btn("🎁 Free Files","shop_free","primary")],[btn("📂 Categories","categories","primary"),btn("🔍 Search","search_files","primary")]])); return True
    if text=="💰 My Coins":
        if not await gate(update,context): return True
        await show_wallet(m,uid); return True
    if text=="🖥 Hosting Server":
        if not await gate(update,context): return True
        interface.push_menu(context,"hosting"); await hosting_engine.hosting_menu(m,uid,admin); return True
    if text=="🎁 Refer & Earn":
        if not await gate(update,context): return True
        link=await refer_link(context,uid)
        await reply_bq(m,refer_text(uid,link)); return True
    if text=="🎫 Support":
        context.user_data["state"]="await_support"
        await reply_bq(m,support_text()); return True
    if text in ("💳 Add Money","🆕 New Files","📘 Guide","📦 Sample Bot"):
        if not await gate(update,context): return True
        if text=="💳 Add Money": await pay_home(m,uid)
        elif text=="🆕 New Files": await show_files(m,uid)
        elif text=="📘 Guide": await guide(m)
        else: await send_sample(context,m.chat_id)
        return True
    if text=="💳 Payments" and admin:
        await payment_settings(m); return True
    if text=="🧾 Orders & Buyers" and admin:
        await order_desk.center(m); return True
    if text=="ℹ Help":
        await reply_bq(m,help_text(),reply_markup=main_inline(is_admin(uid),is_vip(uid))); return True

    if text=="🛡 Group Guard":
        if not await gate(update,context): return True
        interface.push_menu(context,"group")
        await reply_bq(m,f"{pe()} <b>{ff('GROUP GUARD')}</b>\n├── Auto-delete links from non-admins\n├── Auto-delete files from non-admins\n├── Max 3 groups per user\n└── Abuse is auto-reported",reply_markup=interface.kb(interface.GROUP_MENU)); return True
    if text=="➕ Add to Group":
        if not await gate(update,context): return True
        await start_add_to_group(update,context); return True
    if text=="📋 My Protected Groups":
        if not await gate(update,context): return True
        await my_groups_list(update,context); return True

    # ---------------- hosting submenu (any user) ----------------
    if text=="➕ Add Bot (Upload Zip)": await hosting_engine.start_add_bot(m,context,uid,admin); return True
    if text=="📂 My Hosted Bots": await hosting_engine.my_bots(m,uid); return True
    if text=="💳 Buy Hosting Plan": await hosting_engine.buy_hosting_plan(m,uid); return True

    # ---------------- generic back ----------------
    if text==interface.CANCEL: await cancel_cmd(update,context); return True
    if text==interface.BACK:
        prev=interface.pop_menu(context); await _show_menu(m,prev,uid,admin); return True
    if admin and text==interface.BACK+" to Main Menu":
        interface.reset_menu(context); await show_main(m,uid,None); return True

    if not admin: return False
    # ---------------- admin top ----------------
    if text=="👑 Admin Panel":
        interface.push_menu(context,"admin"); await reply_bq(m,interface.menu_text(f"{pe()} <b>{ff('ADMIN PANEL')}</b>","admin"),reply_markup=interface.kb(interface.ADMIN_CATEGORIES)); await order_desk.admin_notice(m); return True
    category_push={"📁 File Menu":"file","👥 User Menu":"user","📢 Broadcast Menu":"broadcast",
                   "🖥 Hosting Menu (Admin)":"hosting_admin","⚙ Settings Menu":"settings","📊 Stats & Logs":"stats"}
    if text in category_push:
        name=category_push[text]; interface.push_menu(context,name)
        await reply_bq(m,interface.menu_text(f"{pe()} <b>{ff(MENU_TITLES[name])}</b>",name),reply_markup=interface.MENU_KB[name]); return True

    # ---------------- admin category actions ----------------
    if text=="📋 File List": await show_file_list(m,context,interface.kb(interface.FILE_MENU)); return True
    if text=="📃 Channel List": await show_channel_list(m,interface.kb(interface.BROADCAST_MENU),context.bot); return True
    if text=="📈 Statistics": await show_statistics(m,interface.kb(interface.STATS_MENU)); return True
    if text=="📜 Admin Logs": await show_admin_logs(m,interface.kb(interface.STATS_MENU)); return True
    if text=="📤 Export Users": await export_users(m,context); return True
    if text=="🧾 Export Report (CSV)": await export_report(m,context); return True
    if text=="🎫 Support Tickets": await show_tickets(m,interface.kb(interface.STATS_MENU)); return True
    if text=="❤ Health Check": await show_health(m,interface.kb(interface.STATS_MENU),context); return True
    if text=="🩺 Doctor": await show_health(m,None,context); return True
    if text==care_center.LABEL: await care_center.home(m); return True
    if text=="🛡 Group Guard Stats": await show_group_stats(m,interface.kb(interface.STATS_MENU)); return True
    if text=="🚨 Abuse Reports": await show_abuse_reports(m,interface.kb(interface.STATS_MENU)); return True
    if text=="⏳ Pending Bot Approvals": await hosting_engine.pending_approvals(m); return True
    if text=="🤖 All Hosted Bots": await hosting_engine.all_hosted_bots(m); return True
    if text=="📶 Hosting Stats": await hosting_engine.hosting_stats(m); return True
    if text=="🛠 Maintenance ON/OFF":
        DB["maintenance"]=not DB["maintenance"]; save()
        await reply_bq(m,f"{pe()} Maintenance: {'ON' if DB['maintenance'] else 'OFF'}",reply_markup=interface.kb(interface.SETTINGS_MENU)); return True
    if text=="🔐 Force Join ON/OFF":
        DB["force_join"]=not DB["force_join"]; save()
        await reply_bq(m,f"{pe()} Force Join: {'ON' if DB['force_join'] else 'OFF'}",reply_markup=interface.kb(interface.SETTINGS_MENU)); return True
    if text=="💾 Backup Database": await send_backup(m,context); return True
    if text=="♻ Restore Database":
        await reply_bq(m,f"{pe()} <b>{ff('RESTORE DATABASE - WARNING')}</b>\n├── This REPLACES all current data\n└── Confirm before uploading the backup file",reply_markup=confirm_kb("admin_restore_confirm")); return True
    if text in ADMIN_SIMPLE_STATES:
        state,prompt=ADMIN_SIMPLE_STATES[text]
        context.user_data["state"]=state
        await reply_bq(m,f"{pe()} <b>{ff('TARGS CODE ADMIN')}</b>\n└── {prompt}"); return True
    return False

async def text_handler(update,context):
    uid=update.effective_user.id; text=(update.message.text or "").strip(); admin=is_admin(uid)
    if uid in DB["banned"]: return
    if context.user_data.get("state")=="await_emojiid":
        ids=[e.custom_emoji_id for e in (update.message.entities or []) if e.type=="custom_emoji"]
        context.user_data["state"]=None
        await reply_bq(update.message,f"{pe()} <b>{ff('PREMIUM EMOJI ID')}</b>\n"+("\n".join(f"├── <code>{i}</code>" for i in ids) or "└── No premium emoji found")); return
    if text in interface.ALL_LABELS: reset_flow(context)
    if DB["maintenance"] and not admin:
        await gate(update,context); return
    state=context.user_data.get("state") or ""
    if text==hosting_engine.LABEL or state.startswith("await_pm_") or (not state and uid in hosting_engine.WAITING):
        if not await gate(update,context): return
        if await hosting_engine.handle_text(update,context,text): return

    state=context.user_data.get("state") or ""
    if state.startswith("await_x_"):
        if not await gate(update,context): return
        await on_text(update,context,state,text); return

    if admin:
        # legacy text labels from the old admin_reply_kb(), kept working
        if text=="TARGS CODE Admin Panel": await show_admin(update.message); return
        if text=="Main Menu": await show_main(update.message,uid,context); return
        state=context.user_data.get("state")
        if state and state not in ("await_search","await_coupon","await_support","await_bot_token","await_bot_admin_id","await_bot_env","await_bot_zip","await_bot_update"):
            await admin_text_state(update,context,state,text); return
        if await handle_menu_text(update,context,text,uid,True): return
    else:
        # SPAM COOLDOWN (v9.0): one warning, then silence until cooldown passes.
        sp=check_spam(context,uid,limit=12,window=10,cooldown=25)
        if sp=="warn":
            await reply_bq(update.message,f"{pe()} Too fast - please wait a bit before sending more."); return
        if sp=="silent": return
        if await handle_menu_text(update,context,text,uid,False): return

    state=context.user_data.get("state")
    if state in ("await_bot_token", "await_bot_admin_id", "await_bot_env"):
        handled = await hosting_engine.handle_hosting_text_state(update, context, state, text, uid, admin)
        if handled:
            return
    if state in ("await_search","await_coupon","await_support"):
        context.user_data["state"]=None
        if not await gate(update,context): return
        if state=="await_search":
            await shop_screen(update.message,True,0,query=text); await shop_screen(update.message,False,0,query=text)
        elif state=="await_coupon":
            code=text.strip().upper(); c=DB["coupons"].get(code)
            if not c: await reply_bq(update.message,f"{pe('❌')} <b>Wrong coupon code</b>\n└── Check the spelling, then open 🏷 Coupon again")
            elif code in DB["used_coupons"].get(str(uid),[]): await reply_bq(update.message,f"{pe('❌')} You already used this coupon")
            elif c["used"]>=c["max_uses"]: await reply_bq(update.message,f"{pe('❌')} This coupon has been fully used up")
            elif time.time()>c["expiry"]: await reply_bq(update.message,f"{pe('❌')} This coupon has expired")
            else:
                c["used"]+=1; DB["used_coupons"].setdefault(str(uid),[]).append(code); save(); bal=add_coins(uid,c["amount"])
                await reply_bq(update.message,f"{pe()} <b>{ff('COUPON APPLIED')}</b>\n├── +{c['amount']} Coins\n└── Balance: {bal}")
        else:
            await submit_ticket(update,context,uid,text)
        return
    if not await gate(update,context): return
    if await order_desk.maybe_trx(update,context,text): return
    await reply_bq(update.message,f"{pe()} <b>{ff('TARGS CODE MENU')}</b>\n└── Use the keyboard below",reply_markup=interface.main_kb(admin))

async def submit_ticket(update,context,uid,text,attachment=False):
    m=update.message
    tid=add_ticket(uid,text or "(file)")
    shown=html.escape(text[:1500])+("…" if len(text)>1500 else "") or "(no text)"
    ticket=DB["tickets"][-1]; ticket.update(notified=[],tried_at=time.time())
    for aid in ADMIN_IDS:
        try:
            if await push(context.bot,aid,f"{pe()} <b>{ff('NEW SUPPORT TICKET')}</b>\n├── Ticket: #{tid}\n├── User: <code>{uid}</code>\n└── {shown}",ticket_kb(tid)):
                ticket["notified"].append(aid); save()
            if attachment: await safe_copy(context,aid,m.chat_id,m.message_id,retries=1)
        except TelegramError as e: log.warning("ticket %s not delivered to admin %s: %s",tid,aid,e)
    await reply_bq(m,f"{pe('✅')} <b>{ff('SUPPORT SENT')}</b>\n├── Ticket #{tid}\n└── An admin will reply here soon")

async def contact_handler(update,context):
    """The "share my number" button. Only a user's own contact counts."""
    uid=update.effective_user.id; m=update.message; c=m.contact
    if uid in DB["banned"]: return
    if c.user_id!=uid:
        await reply_bq(m,f"{pe('⚠️')} <b>নিজের নম্বর দিন</b>\n└── contact বেছে পাঠাবেন না, নিচের {SHARE_LABEL} বাটন চাপুন"); return
    record=save_phone(uid,c.phone_number)
    await reply_bq(m,f"{pe('✅')} <b>{ff('NUMBER VERIFIED')}</b>\n└── Country: {html.escape(record['country'])}",reply_markup=interface.main_kb(is_admin(uid)))
    if not await gate(update,context): return
    await apply_pending_referral(update,context)
    await process_pending(update,context)

async def verify_cmd(update,context):
    uid=update.effective_user.id
    if uid in DB["banned"]: return
    record=DB.get("phones",{}).get(str(uid))
    if record: await reply_bq(update.message,f"{pe('✅')} Verified: {html.escape(record['country'])}\n└── মুছতে /removephone"); return
    await ask_phone(update.message,phone_mode()=="required")

async def removephone_cmd(update,context):
    removed=DB.get("phones",{}).pop(str(update.effective_user.id),None)
    if removed: save()
    await reply_bq(update.message,f"{pe('✅')} নম্বর মুছে ফেলা হয়েছে" if removed else f"{pe('ℹ️')} কোনো নম্বর রাখা নেই")

async def firebase_cmd(update,context):
    if not is_admin(update.effective_user.id): return
    await cloud_vault.cloud_cycle(context.bot,everything=True)
    await reply_bq(update.message,cloud_vault.cloud_status())

async def media_handler(update,context):
    """Photos, files, voice etc. that no upload step claimed. Silence here looked like a broken bot."""
    uid=update.effective_user.id; m=update.message
    if uid in DB["banned"]: return
    state=context.user_data.get("state")
    group=m.media_group_id  # an album arrives as several messages: answer it once
    if group and group==context.user_data.get("last_album"):
        if group==context.user_data.get("ticket_album"):
            for aid in ADMIN_IDS:
                await safe_copy(context,aid,m.chat_id,m.message_id,retries=1)
        return
    if group: context.user_data["last_album"]=group
    if state!="await_support" and check_spam(context,uid,limit=8,window=10,cooldown=25)=="silent": return
    if not await gate(update,context): return
    if state=="await_x_trx":
        caption=(m.caption or "").strip()
        if caption: await pay_submit(update,context,caption); return
        await reply_bq(m,f"{pe('⚠️')} <b>TrxID লিখে পাঠান</b>\n└── screenshot নয়, শুধু Transaction ID টাইপ বা কপি করুন"); return
    if state=="await_x_reply" and is_admin(uid):
        await ticket_reply(update,context,""); return
    if state=="await_support":
        context.user_data["state"]=None
        if group: context.user_data["ticket_album"]=group
        await submit_ticket(update,context,uid,(m.caption or "").strip(),attachment=True); return
    if state and (state in ("await_search","await_coupon","await_bot_token","await_bot_admin_id","await_bot_env")
                  or state in ("await_pm_code","await_pm_main","await_pm_env","await_pm_input")):
        await reply_bq(m,f"{pe('⚠️')} <b>Text is needed here</b>\n└── Type your answer, or send /cancel"); return
    await reply_bq(m,f"{pe('ℹ️')} <b>I was not expecting a file here</b>\n"
                   "├── Payment screenshot or problem? Open 🎫 Support first, then send it\n"
                   "└── To host a project, open 🖥 Hosting or 💎 Premium Hosting, then upload",
                   reply_markup=InlineKeyboardMarkup([[interface.btn("🎫 Support","support","primary")],[interface.btn("🏠 Menu","menu_main")]]))

# ---------------- Telegram Stars (XTR) payments (v9.1, NEW) ----------------
async def precheckout(update,context):
    """Telegram requires every invoice to be explicitly approved within 10s."""
    q=update.pre_checkout_query
    if q.from_user.id in DB["banned"]:
        await q.answer(ok=False,error_message="Your account cannot buy right now. Please contact support."); return
    if DB["maintenance"] and not is_admin(q.from_user.id):
        await q.answer(ok=False,error_message="The bot is under maintenance. Please try again later."); return
    payload=q.invoice_payload
    kind=payload.split(":",1)[0] if ":" in payload else ""
    if kind not in ("vip","coins","hosting","pcoins"):
        await q.answer(ok=False,error_message="This offer is no longer valid."); return
    valid={"vip":{"stars":STAR_VIP_PRICE},"coins":{k:v[1] for k,v in STAR_COIN_PACKS.items()},"hosting":{k:v[1] for k,v in STAR_HOSTING_PLANS.items()},"pcoins":{str(n):n*database.PREMIUM_STARS_PER_COIN for n in (1,5)}}
    if valid[kind].get(payload.split(":",1)[1])!=q.total_amount:
        await q.answer(ok=False,error_message="The price changed, please open the shop again."); return
    await q.answer(ok=True)

async def successful_payment(update,context):
    """Credits the wallet only AFTER Telegram confirms the Star payment went
    through - never before, so there is no way to get coins/VIP/hosting time
    without actually paying."""
    sp=update.message.successful_payment; uid=update.effective_user.id
    payload=sp.invoice_payload; stars=sp.total_amount
    kind,_,label=payload.partition(":"); charge=sp.telegram_payment_charge_id
    text,keyboard=order_desk.credit_stars(uid,kind,label,stars,payload,charge)  # once per charge id
    if text:
        await reply_bq(update.message,text,reply_markup=keyboard)
        return
    # Precheckout rejects unknown offers, but a real payment is never swallowed silently.
    for aid in ADMIN_IDS:
        try: await context.bot.send_message(aid,f"⚠ Unrecognized Star payment from {uid}: {payload} ({stars} Stars) - refund manually if needed.")
        except Exception: pass
    await reply_bq(update.message,f"{pe()} <b>{ff('PAYMENT RECEIVED')}</b>\n└── Admin notified to credit this manually")

async def admin_text_state(update,context,state,text):
    m=update.message
    if state=="await_send_user_id":
        target=resolve_user_token(text)
        if target is None:
            await reply_bq(m,f"{pe()} Send a numeric user ID or a known @username"); return
        context.user_data["send_target"]=target; context.user_data["state"]="await_send_user_content"
        name=profile_name(target)
        await reply_bq(m,f"{pe()} <b>{ff('SEND TO USER')}</b>\n├── Target: <code>{target}</code>{' ('+html.escape(name)+')' if name else ''}\n└── Now send any post, photo, video or file")
        return
    if state.startswith("await_as_"):
        await care_center.on_text(update,context,state,text); return
    if state in ("await_file_upload","await_restore"):
        await reply_bq(m,f"{pe('📤')} Send it as a file, or /cancel"); return
    context.user_data["state"]=None
    try:
        if state=="await_file_price":
            context.user_data["pending_price"]=max(0,int(text)); context.user_data["state"]="await_file_category"
            await reply_bq(m,f"{pe()} <b>{ff('FILE CATEGORY')}</b>\n└── Send category: ZIP / APK / PDF / Course / Tools / Others")
        elif state=="await_file_category":
            price=context.user_data.pop("pending_price",0); pending=context.user_data.pop("pending_file")
            code=new_file_code()  # SECURITY FIX: collision-checked file code
            DB["files"][code]={**pending,"price":price,"downloads":0,"category":text.strip().title() or "Others"}; save()
            await reply_bq(m,f"{pe()} <b>{ff('FILE SAVED')}</b>\n├── {html.escape(pending['name'])} | {price} Coins | {html.escape(text)}\n└── <code>{await file_link(context,code)}</code>",reply_markup=admin_inline())
            announce(context,code)
        elif state=="await_create_coupon":
            code,amount,max_uses,days=text.split(); code=code.upper()
            if min(int(amount),int(max_uses),int(days))<1: raise ValueError("amount, max_uses and days must be 1 or more")
            DB["coupons"][code]={"amount":int(amount),"max_uses":int(max_uses),"used":0,"expiry":time.time()+int(days)*86400}; save()
            await reply_bq(m,f"{pe()} <b>{ff('COUPON CREATED')}</b>\n├── Code: <code>{code}</code>\n├── Amount: {amount} Coins\n└── Max Uses: {max_uses} | Days: {days}",reply_markup=admin_inline())
        elif state=="await_delete_file":
            if DB["files"].pop(text.split("file_")[-1].strip(),None): save(); await reply_bq(m,f"{pe()} File deleted",reply_markup=admin_inline())
            else: await reply_bq(m,f"{pe()} Code not found")
        elif state=="await_channel":
            origin=getattr(m,"forward_origin",None)
            forwarded=getattr(origin,"chat",None)
            try: channel,ok,report=await add_channel(context.bot,str(forwarded.id) if forwarded else text)
            except ValueError as e:
                context.user_data["state"]="await_channel"
                await reply_bq(m,f"{pe('❌')} <b>{ff('CHANNEL NOT SAVED')}</b>\n{html.escape(str(e))}\n\nSend again, or /cancel"); return
            await reply_bq(m,f"{pe('✅')} <b>{ff('CHANNEL SAVED')}</b>\n├── {html.escape(channel_name(channel))}\n"
                           f"├── Link: {html.escape(channel['link'])}\n└── {'✅' if ok else '⚠️'} {html.escape(report)}",reply_markup=admin_inline())
        elif state=="await_remove_channel":
            idx=int(text)-1
            if not (0<=idx<len(DB["channels"])):
                await reply_bq(m,f"{pe()} <b>{ff('INVALID NUMBER')}</b>\n└── Send a number from Channel List (1-{len(DB['channels'])})",reply_markup=admin_inline()); return
            r=DB["channels"].pop(idx); save(); await reply_bq(m,f"{pe()} Removed {html.escape(str(r['chat_id']))}",reply_markup=admin_inline())
        elif state in ("await_add_coins","await_remove_coins","await_set_coins"):
            raw_target,raw_amount=text.split()
            target=resolve_user_token(raw_target)
            if target is None: raise ValueError("unknown user - send a numeric ID or a known @username")
            amount=int(raw_amount)
            if state=="await_add_coins": bal=add_coins(target,amount)
            elif state=="await_remove_coins": bal=add_coins(target,-amount)
            else: DB["coins"][str(target)]=max(0,amount); save(); bal=coins_of(target)
            await reply_bq(m,f"{pe()} <b>{ff('COINS UPDATED')}</b>\n├── User: <code>{target}</code>\n└── Balance: {bal}",reply_markup=admin_inline())
            try: await push(context.bot,target,f"{pe()} <b>{ff('COIN UPDATE')}</b>\n└── Balance: {bal} Coins")
            except Exception: pass
        elif state=="await_grant_vip":
            raw_target,days=text.split()
            target=resolve_user_token(raw_target)
            if target is None: raise ValueError("unknown user - send a numeric ID or a known @username")
            days=int(days)
            until=grant_vip(target,days); order_desk.record("vip",target,f"{days} days","given by admin")
            await reply_bq(m,f"{pe()} <b>{ff('VIP GRANTED')}</b>\n├── User: <code>{target}</code>\n└── Until: {time.strftime('%Y-%m-%d',time.localtime(until))}",reply_markup=admin_inline())
            try: await push(context.bot,target,f"{pe()} <b>{ff('VIP ACTIVATED')}</b>\n└── By admin, {days} days")
            except Exception: pass
        elif state=="await_grant_hosting":
            raw_target,hours=text.split()
            target=resolve_user_token(raw_target)
            if target is None: raise ValueError("unknown user - send a numeric ID or a known @username")
            hours=float(hours)
            left=add_hosting_seconds(target,int(hours*3600)); order_desk.record("hosting",target,f"{hours}h","given by admin")
            await reply_bq(m,f"{pe()} <b>{ff('HOSTING GRANTED')}</b>\n├── User: <code>{target}</code>\n└── Wallet now: {left//3600}h {((left%3600)//60)}m",reply_markup=interface.kb(interface.HOSTING_ADMIN_MENU))
            try: await push(context.bot,target,f"{pe()} <b>{ff('HOSTING TIME ADDED')}</b>\n└── +{hours}h by admin")
            except Exception: pass
        elif state=="await_user_control":
            t=resolve_user_token(text)
            if t is None: raise ValueError("unknown user - send a numeric ID or a known @username")
            name=profile_name(t)
            # NEW (v9.1): shows hosted-bot count + hosting wallet too, and the
            # saved profile name/@username (database.touch_user) when known.
            await reply_bq(m,f"{pe()} <b>{ff('USER CONTROL')}</b>\n├── ID: <code>{t}</code>{' - '+html.escape(name) if name else ''}\n├── Coins: {coins_of(t)}\n├── Banned: {t in DB['banned']}\n├── VIP: {is_vip(t)}\n├── Referrals: {len(DB['referrals'].get(str(t),[]))}\n├── Purchases: {len(DB['purchases'].get(str(t),[]))}\n├── Hosted bots: {len(user_bots(t))}\n└── Hosting wallet: {hosting_seconds_of(t)//3600}h",reply_markup=admin_inline())
        elif state in ("await_ban","await_unban"):
            t=resolve_user_token(text)
            if t is None: raise ValueError("unknown user - send a numeric ID or a known @username")
            if state=="await_ban":
                if t in ADMIN_IDS:
                    await reply_bq(m,f"{pe()} Cannot ban an admin account"); return
                # SECURITY FIX: confirm before actually banning
                context.user_data["pending_ban"]=t; name=profile_name(t)
                await reply_bq(m,f"{pe()} <b>{ff('CONFIRM BAN')}</b>\n└── Ban user <code>{t}</code>{' ('+html.escape(name)+')' if name else ''}?",reply_markup=confirm_kb("admin_ban_confirm")); return
            if t in DB["banned"]: DB["banned"].remove(t)
            save(); await reply_bq(m,f"{pe()} User {t} updated",reply_markup=admin_inline())
        elif state=="await_welcome": DB["welcome"]=text; save(); await reply_bq(m,f"{pe()} Welcome saved",reply_markup=admin_inline())
        elif state in ("await_refer_bonus","await_daily_bonus"):
            DB["refer_bonus" if state=="await_refer_bonus" else "daily_bonus"]=max(0,int(text)); save()
            await reply_bq(m,f"{pe()} Bonus updated",reply_markup=admin_inline())
    except Exception as e:
        context.user_data["state"]=state
        if state=="await_file_category": context.user_data.setdefault("pending_price",0)
        await reply_bq(m,f"{pe('❌')} <b>{ff('INVALID INPUT')}</b>\n├── {html.escape(str(e)[:120])}\n└── Try again or /cancel")
