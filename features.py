"""TARGS CODE v10 - user services + Group Guard (merged services.py + group_guard.py)."""
import re, os, html, time, random, string, secrets, asyncio, logging, tempfile, hashlib
from collections import defaultdict, deque
from telegram import Update, ChatMember, InlineKeyboardMarkup, LabeledPrice
from telegram.ext import ContextTypes
from telegram.constants import ChatType, ParseMode
from telegram.error import RetryAfter, TimedOut, NetworkError, TelegramError
from core import (BRAND, ADMIN_IDS, GROUP_MAX_PER_USER, GROUP_AUTO_DELETE_LINKS, GROUP_AUTO_DELETE_FILES,
                  GROUP_DELETE_MENTIONS, GROUP_ABUSE_THRESHOLD, GROUP_ABUSE_WINDOW_SEC, GROUP_REPORT_TO_ADMINS,
                  DB, save, coins_of, is_vip, rating_of, touch_user)
from ui import pe, ff, btn, bq, footer, reply_bq, push, rating_row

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
async def check_joined(context,user_id):
    if not DB["force_join"] or not DB["channels"]: return []
    req=set(DB["join_requests"].get(str(user_id),[]))
    cache=context.bot_data.setdefault("join_ok",{})
    key=(user_id,tuple(str(c["chat_id"]) for c in DB["channels"]))
    if time.time()-cache.get(key,0)<60: return []
    async def joined(ch):
        if str(ch["chat_id"]) in req: return True
        try:
            m=await context.bot.get_chat_member(ch["chat_id"],user_id)
        except TelegramError as e:
            log.warning("join check failed for %s: %s",ch["chat_id"],e); return False
        if m.status=="restricted": return bool(getattr(m,"is_member",False))
        return m.status in ("member","administrator","creator")
    results=await asyncio.gather(*(joined(c) for c in DB["channels"]))
    missing=[c for c,ok in zip(DB["channels"],results) if not ok]
    if not missing: cache[key]=time.time()
    return missing
async def validate_channel(context,chat_id):
    """BUG FIX (v9.1): previously a channel was saved with zero validation, so
    two very common admin mistakes broke force-join silently and permanently:
    (1) the bot was never added as admin/member of the channel, so every
    get_chat_member call later threw and the channel showed as "not joined"
    forever, even for users who HAD joined; (2) a private channel was added
    using only its https://t.me/+invite link (no real chat_id derivable from
    an invite hash), which then got stored as the "chat_id" itself - not a
    valid Telegram chat identifier, so it always failed too. Call this right
    when the admin adds a channel and surface the problem immediately instead
    of leaving it to be discovered via confused users later.
    Returns (ok, message)."""
    if not chat_id or "://" in str(chat_id):
        return False,("This looks like an invite link, not a chat id. For a private channel you must also "
                       "send its numeric id (looks like -100xxxxxxxxxx) alongside the link - e.g. "
                       "'-1001234567890 https://t.me/+AbCdEf'. Forward any message from the channel to "
                       "@userinfobot or similar to find that id.")
    try:
        chat=await context.bot.get_chat(chat_id)
    except Exception as e:
        return False,f"Can't see this chat at all ({html.escape(str(e)[:150])}). Double-check the id/username."
    try:
        me=await context.bot.get_me()
        member=await context.bot.get_chat_member(chat.id,me.id)
        if member.status not in ("administrator","creator","member"):
            return False,"The bot can see this chat but isn't a member of it yet."
        if member.status=="member":
            return True,("⚠ The bot is only a regular member here, not an admin. get_chat_member on OTHER users "
                          "may still fail depending on the channel's privacy settings - making the bot an "
                          "admin is strongly recommended so join-verification works reliably.")
        return True,"ok - bot has admin access, verification will work."
    except Exception as e:
        return False,(f"The bot can't check its own membership here ({html.escape(str(e)[:150])}). "
                       f"Add the bot to this chat (ideally as admin) before relying on force-join for it.")

async def force_join_screen(update,context,missing):
    rows=[[btn(f"📢 Join Channel {i}",None,"primary",url=ch["link"])] for i,ch in enumerate(missing,1)]
    rows.append([btn("✅ Verify Join","verify_join","success")])
    msg=update.message or update.callback_query.message
    await reply_bq(msg,f"{pe('📢')} <b>{ff('TARGS CODE - JOIN REQUIRED')}</b>\n├── Join all channels below\n├── Private channel: send a join request\n└── Then press Verify Join",reply_markup=InlineKeyboardMarkup(rows))
async def gate(update,context):
    uid=update.effective_user.id; msg=update.effective_message
    # NEW (v9.1): keep a real profile (name/@username/first+last seen) for
    # every user that passes through here - previously DB["users"] was just
    # a bare list of numeric ids with nothing else saved anywhere.
    touch_user(update.effective_user)
    if uid in DB["banned"]:
        await reply_bq(msg,f"{pe('🚫')} <b>{ff('ACCESS DENIED')}</b>\n└── Banned by {BRAND} Admin"); return False
    if DB["maintenance"] and not is_admin(uid):
        await reply_bq(msg,f"{pe()} <b>{ff('MAINTENANCE MODE')}</b>\n└── {BRAND} under maintenance"); return False
    if not is_admin(uid):
        missing=await check_joined(context,uid)
        if missing: await force_join_screen(update,context,missing); return False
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
            await reply_bq(msg,f"{pe('⚠️')} Could not send the file. You will not be charged again, tap it in My Purchases to retry."); return False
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
        await reply_bq(message,f"{pe()} <b>{ff('TARGS CODE '+title)}</b>\n└── No file found",reply_markup=InlineKeyboardMarkup([[btn("⬅ Back","menu_main","danger")]])); return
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
    await reply_bq(message,f"{pe()} <b>{ff('TARGS CODE '+title)}</b>\n├── Total: {len(items)} | Page {page+1}/{total_pages}\n└── Select a file",reply_markup=InlineKeyboardMarkup(rows))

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
    if hits >= GROUP_ABUSE_THRESHOLD:
        rep = make_report(uid, chat_id, "rate_limit_exceeded", f"{hits} moderated actions in {GROUP_ABUSE_WINDOW_SEC}s; last={reason}")
        await notify_admins_report(context, rep)
        try:
            await push(context.bot, chat_id, (
                    f"{pe()} <b>{ff('RATE LIMIT')}</b>\n"
                    f"└── {pe()} User <code>{uid}</code> exceeded moderation limit — reported to {BRAND} admins."
                ))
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
