
import random,html,os,secrets,string,tempfile,asyncio,json
from telegram import InlineKeyboardMarkup,LabeledPrice
from telegram.constants import ParseMode
from telegram.error import RetryAfter,TimedOut,NetworkError
from config import BRAND,ADMIN_IDS,BROADCAST_CONCURRENCY,BROADCAST_DELAY
from database import DB,save,coins_of,is_vip,rating_of,touch_user
from ui import pe,ff,btn,bq,footer,reply_bq,rating_row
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
    batch=[]
    for i in range(1,total+1):
        fp=make_profile(); batch.append(fp)
        await reply_bq(message,format_profile(fp,i,total) if total>1 else format_profile(fp))
        if total>1: await asyncio.sleep(0.4)
    DB["total_generated"]+=total; save(); context.user_data["last_batch"]=batch
    return batch
async def bot_username(context):
    if "bot_username" not in context.bot_data:
        context.bot_data["bot_username"]=(await context.bot.get_me()).username
    return context.bot_data["bot_username"]
async def file_link(context,code): return f"https://t.me/{await bot_username(context)}?start=file_{code}"
async def refer_link(context,uid): return f"https://t.me/{await bot_username(context)}?start=ref_{uid}"
async def check_joined(context,user_id):
    if not DB["force_join"]: return []
    missing=[]; req=set(DB["join_requests"].get(str(user_id),[]))
    for ch in DB["channels"]:
        if str(ch["chat_id"]) in req: continue
        try:
            m=await context.bot.get_chat_member(ch["chat_id"],user_id)
            if m.status in ("member","administrator","creator","restricted"): continue
        except Exception: pass
        missing.append(ch)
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
    rows=[[btn(f"Join Channel {i}",None,"primary",url=ch["link"])] for i,ch in enumerate(missing,1)]
    rows.append([btn("Verify Join","verify_join","success")])
    msg=update.message or update.callback_query.message
    await msg.reply_text(bq(f"{pe()} <b>{ff('TARGS CODE - JOIN REQUIRED')}</b>\n├── {pe()} Join all channels below\n├── {pe()} Private channel: send join request\n└── {pe()} Then press Verify Join"+footer()),parse_mode=ParseMode.HTML,reply_markup=InlineKeyboardMarkup(rows))
async def gate(update,context):
    uid=update.effective_user.id; msg=update.message or update.callback_query.message
    # NEW (v9.1): keep a real profile (name/@username/first+last seen) for
    # every user that passes through here - previously DB["users"] was just
    # a bare list of numeric ids with nothing else saved anywhere.
    touch_user(update.effective_user)
    if uid in DB["banned"]:
        await reply_bq(msg,f"{pe()} <b>{ff('ACCESS DENIED')}</b>\n└── Banned by {BRAND} Admin"); return False
    if DB["maintenance"] and not is_admin(uid):
        await reply_bq(msg,f"{pe()} <b>{ff('MAINTENANCE MODE')}</b>\n└── {BRAND} under maintenance"); return False
    if not is_admin(uid):
        missing=await check_joined(context,uid)
        if missing: await force_join_screen(update,context,missing); return False
    return True
async def deliver_file(update,context,code):
    f=DB["files"].get(code); msg=update.message or update.callback_query.message; uid=update.effective_user.id
    if not f:
        await reply_bq(msg,f"{pe()} <b>{ff('FILE NOT FOUND')}</b>\n└── Link expired or removed"); return
    price=int(f.get("price",0)); purchased=code in DB["purchases"].get(str(uid),[])
    # NEW FEATURE: active VIP members skip payment on paid files
    vip_free=price>0 and is_vip(uid) and not purchased
    if price>0 and not purchased and not is_admin(uid) and not vip_free:
        kb=InlineKeyboardMarkup([[btn(f"Confirm Buy - {price} Coins",f"confirm_buy_{code}","success")],[btn("Cancel","shop_paid","danger")]])
        await reply_bq(msg,f"{pe()} <b>{ff('TARGS CODE PAID FILE')}</b>\n├── <b>File:</b> {html.escape(f['name'])}\n├── <b>Price:</b> {price} Coins\n├── <b>Your Coins:</b> {coins_of(uid)}\n└── Confirm to unlock",reply_markup=kb); return
    if price>0:
        await reply_bq(msg,f"{pe()} <b>{ff('PREPARING FILE')}</b>\n└── Creating password protected ZIP")
        tg=await context.bot.get_file(f["file_id"])
        with tempfile.TemporaryDirectory() as td:
            src=os.path.join(td,f["name"]); await tg.download_to_drive(src)
            password="TARGS-"+"".join(secrets.choice(string.ascii_uppercase+string.digits) for _ in range(8))
            zp=os.path.join(td,"TARGS_CODE_"+os.path.splitext(f["name"])[0]+".zip")
            import pyzipper
            with pyzipper.AESZipFile(zp,"w",compression=pyzipper.ZIP_DEFLATED,encryption=pyzipper.WZ_AES) as z:
                z.setpassword(password.encode()); z.write(src,arcname=f["name"])
            with open(zp,"rb") as fh:
                await context.bot.send_document(msg.chat_id,document=fh,filename=os.path.basename(zp),caption=bq(f"{pe()} <b>{ff('TARGS CODE FILE DELIVERED')}</b>\n├── <b>File:</b> {html.escape(f['name'])}\n└── <b>ZIP Password:</b> <code>{password}</code>\nTap password to copy"+footer()),parse_mode=ParseMode.HTML)
    else:
        await context.bot.send_document(msg.chat_id,document=f["file_id"],caption=bq(f"{pe()} <b>{ff('TARGS CODE FILE')}</b>\n└── {html.escape(f['name'])}"+footer()),parse_mode=ParseMode.HTML)
    if code not in DB["purchases"].get(str(uid),[]) and price==0: pass
    f["downloads"]=int(f.get("downloads",0))+1; save()
    # NEW FEATURE: rating prompt after delivery
    up,down=rating_of(code)
    await reply_bq(msg,f"{pe()} <b>{ff('RATE THIS FILE')}</b>\n└── Was it useful?",reply_markup=InlineKeyboardMarkup([rating_row(code,up,down)]))

async def shop_screen(message,paid,page=0,category=None,query=None):
    items=[(c,f) for c,f in DB["files"].items() if (int(f.get("price",0))>0)==paid]
    if category: items=[x for x in items if x[1].get("category","Others")==category]
    if query: items=[x for x in items if query.lower() in x[1]["name"].lower()]
    items.sort(key=lambda x:-int(x[1].get("downloads",0)))
    title="BUY PAID FILE" if paid else "FREE FILES"
    per=10; total_pages=max(1,(len(items)+per-1)//per); page=max(0,min(page,total_pages-1))
    page_items=items[page*per:(page+1)*per]
    if not page_items:
        await reply_bq(message,f"{pe()} <b>{ff('TARGS CODE '+title)}</b>\n└── No file found",reply_markup=InlineKeyboardMarkup([[btn("Back","menu_main","danger")]])); return
    rows=[[btn((f"{f['name'][:26]} - {f['price']} Coins" if paid else f["name"][:33]),f"file_{c}","primary" if paid else "success")] for c,f in page_items]
    nav=[]
    kind="paid" if paid else "free"
    if page>0: nav.append(btn("Previous",f"shop_{kind}_{page-1}","primary"))
    if page<total_pages-1: nav.append(btn("Next",f"shop_{kind}_{page+1}","primary"))
    if nav: rows.append(nav)
    rows.append([btn("Back","menu_main","danger")])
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
            await asyncio.sleep(e.retry_after+1)
        except (TimedOut,NetworkError):
            if attempt>=retries: return False
            await asyncio.sleep(1.5)
        except Exception:
            return False
    return False
