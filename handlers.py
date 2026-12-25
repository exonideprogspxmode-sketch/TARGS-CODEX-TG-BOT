"""TARGS CODE v10 - Telegram update handlers."""

import html,asyncio,time,json,io,csv,os,logging
from telegram import InlineKeyboardMarkup
from telegram.ext import ApplicationHandlerStop
from telegram.error import TelegramError
import core
from core import (BRAND,DEVELOPER,VERSION,ADMIN_IDS,VIP_PRICE,VIP_DAYS,BROADCAST_CONCURRENCY,BROADCAST_DELAY,
                  STARS_ENABLED,STAR_VIP_PRICE,STAR_COIN_PACKS,STAR_HOSTING_PLANS,
                  DB,save,coins_of,add_coins,admin_log,new_file_code,is_vip,vip_expiry,grant_vip,
                  rate_file,rating_of,add_ticket,close_ticket,atomic_restore,
                  hosting_seconds_of,add_hosting_seconds,user_bots,log_star_payment,find_by_username)
import ui,hosting,features,premium,assistant,guardian
from ui import pe,ff,btn,reply_bq,push,main_inline,admin_inline,confirm_kb,rating_row
from features import is_admin,gate,check_joined,force_join_screen,deliver_file,shop_screen,do_generate,file_link,refer_link,safe_copy,send_stars_invoice,validate_channel,categories,category_of,short_key,QUERIES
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

async def show_main(message,uid,context=None):
    # v9.0: the bot's own persistent reply-keyboard is now the primary nav
    # (nested menus with Back buttons); admins get an extra bottom row.
    if context is not None: ui.reset_menu(context)
    admin=is_admin(uid)
    text=f"{pe()} <b>{ff('TARGS CODE')}</b>\n├── {pe()} {html.escape(DB['welcome'] or 'Welcome to the premium system')}\n├── {pe()} <b>Version:</b> {VERSION}\n└── {pe()} <b>Status:</b> Online"
    await reply_bq(message,text,reply_markup=ui.main_kb(admin))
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
    if is_new: DB["users"].append(u.id); save()
    payload=context.args[0] if context.args else None
    if payload and payload.startswith("file_"): context.user_data["pending_payload"]=payload
    if payload and payload.startswith("ref_") and is_new: context.user_data["pending_ref"]=payload
    if not await gate(update,context): return
    await apply_pending_referral(update,context)
    if context.user_data.get("pending_payload"): await process_pending(update,context); return
    await show_main(update.message,u.id,context)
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
        await reply_bq(update.message,f"{pe()} Ticket #{parts[1]} {'closed' if ok else 'not found'}",reply_markup=ui.main_kb(True))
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
    for k in ("pending_file","pending_price","send_target","pending_ban","pending_broadcast","pm_bot","pm_choices","as_item"):
        context.user_data.pop(k,None)
    hosting.clear_flow(context)

async def cancel_cmd(update,context):
    premium.WAITING.pop(update.effective_user.id,None)
    reset_flow(context); ui.reset_menu(context)
    await reply_bq(update.message,f"{pe('✅')} Cancelled",reply_markup=ui.main_kb(is_admin(update.effective_user.id)))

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
    elif cmd=="/help": await reply_bq(update.message,f"{pe()} <b>{ff('TARGS CODE HELP')}</b>\n├── /start Main Menu\n├── /gen Generate\n├── /bulk Bulk\n├── /id My ID\n├── /ping Ping\n└── /about About",reply_markup=main_inline(is_admin(update.effective_user.id),is_vip(update.effective_user.id)))
    elif cmd=="/about": await reply_bq(update.message,f"{pe()} <b>{ff('ABOUT TARGS CODE')}</b>\n├── Brand: {BRAND}\n├── Developer: {DEVELOPER}\n└── Version: {VERSION}")
    elif cmd=="/id":
        u=update.effective_user; await reply_bq(update.message,f"{pe()} <b>{ff('USER INFO')}</b>\n├── Name: {html.escape(u.full_name)}\n├── ID: <code>{u.id}</code>\n├── Coins: {coins_of(u.id)}\n└── Role: {'Admin' if is_admin(u.id) else 'User'}")
    elif cmd=="/ping":
        up=int(time.time()-START); await reply_bq(update.message,f"{pe()} <b>{ff('TARGS CODE PING')}</b>\n├── Status: Online\n└── Uptime: {up//3600}h {(up%3600)//60}m {up%60}s")
async def bulk_menu(message):
    kb=InlineKeyboardMarkup([[btn("📦 5x","gen_5","primary"),btn("📦 10x","gen_10","primary")],[btn("📦 20x","gen_20","success"),btn("📦 50x","gen_50","success")],[btn("⬅ Back","menu_main","danger")]])
    await reply_bq(message,f"{pe()} <b>{ff('TARGS CODE BULK')}</b>\n└── Select quantity",reply_markup=kb)
async def show_admin(message):
    await reply_bq(message,f"{pe()} <b>{ff('TARGS CODE ADMIN PANEL')}</b>\n├── Users: {len(DB['users'])} | Files: {len(DB['files'])}\n├── Channels: {len(DB['channels'])} | Banned: {len(DB['banned'])}\n├── Maintenance: {'ON' if DB['maintenance'] else 'OFF'} | Force Join: {'ON' if DB['force_join'] else 'OFF'}\n└── Select an option",reply_markup=admin_inline())
async def on_join_request(update,context):
    req=update.chat_join_request; uid=str(req.from_user.id); DB["join_requests"].setdefault(uid,[])
    for k in {str(req.chat.id),f"@{req.chat.username}" if req.chat.username else str(req.chat.id)}:
        if k not in DB["join_requests"][uid]: DB["join_requests"][uid].append(k)
    save()
    await push(context.bot,req.from_user.id,f"{pe('✅')} <b>{ff('JOIN REQUEST RECEIVED')}</b>\n└── Press Verify Join")

async def callback(update,context):
    try:
        await _route_callback(update,context)
    finally:
        try: await update.callback_query.answer()
        except TelegramError: pass  # already answered with an alert

async def _route_callback(update,context):
    q=update.callback_query; uid=q.from_user.id; data=q.data
    if q.message is None or q.message.chat.type!="private": return
    if rate_limited(context,uid):
        await q.answer("Too fast. Wait a few seconds.",show_alert=True); return
    if data=="verify_join":
        missing=await check_joined(context,uid)
        if missing: await q.answer("Not joined yet",show_alert=True); await force_join_screen(update,context,missing)
        else:
            await reply_bq(q.message,f"{pe()} <b>{ff('VERIFIED')}</b>\n└── Welcome",reply_markup=main_inline(is_admin(uid),is_vip(uid)))
            await apply_pending_referral(update,context)
            await process_pending(update,context)
        return
    if data.startswith("as_"):
        await assistant.on_callback(update,context,data); return
    if data.startswith("admin_") or data=="admin_panel":
        if not is_admin(uid): await q.answer("Admin only",show_alert=True); return
        await admin_callback(update,context,data); return
    if uid in DB["banned"]: await q.answer("You are banned",show_alert=True); return
    if data.startswith("pm_"):
        if not await gate(update,context): return
        if data=="pm_home_0": await premium.home(q.message,uid)
        else: await premium.on_callback(update,context,data)
        return
    if data=="hosting_menu":
        if await gate(update,context): await hosting.hosting_menu(q.message,uid,is_admin(uid))
        return
    if data in ("group_add","group_my_list"):
        if await gate(update,context):
            await (features.start_add_to_group if data=="group_add" else features.my_groups_list)(update,context)
        return
    if data=="ticket_open": data="support"
    if data=="help_menu": data="help"
    if data=="about_menu": data="about"
    if data.startswith("host_"):
        await hosting.handle_hosting_callback(update,context,data,uid,is_admin(uid)); return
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
            exp=vip_expiry(uid); left=max(0,int((exp-time.time())//86400))
            await reply_bq(q.message,f"{pe()} <b>{ff('VIP MEMBERSHIP')}</b>\n├── Status: Active\n└── Days left: {left}",reply_markup=InlineKeyboardMarkup(rows))
        else:
            await reply_bq(q.message,f"{pe()} <b>{ff('VIP MEMBERSHIP')}</b>\n├── Price: {VIP_PRICE} Coins / {VIP_DAYS} days\n└── Benefit: skip coins on every paid file",reply_markup=InlineKeyboardMarkup(rows))
    elif data=="buy_vip":
        if coins_of(uid)<VIP_PRICE: await q.answer(f"Need {VIP_PRICE} coins, you have {coins_of(uid)}",show_alert=True); return
        add_coins(uid,-VIP_PRICE); grant_vip(uid,VIP_DAYS)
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
        if coins_of(uid)<price: await q.answer(f"Need {price} coins, you have {coins_of(uid)}",show_alert=True); return
        add_coins(uid,-price); DB["purchases"].setdefault(str(uid),[]).append(code); save()
        await reply_bq(q.message,f"{pe()} <b>{ff('PURCHASE SUCCESS')}</b>\n├── Paid: {price} Coins\n└── Balance: {coins_of(uid)} Coins")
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
        await reply_bq(q.message,f"{pe()} <b>{ff(html.escape(cat[:60]))}</b>\n└── Select type",reply_markup=InlineKeyboardMarkup([[btn("💎 Paid Files",f"catpaid_{key}","danger"),btn("🎁 Free Files",f"catfree_{key}","success")],[btn("⬅ Back","categories","danger")]]))
    elif data=="search_files":
        context.user_data["state"]="await_search"; await reply_bq(q.message,f"{pe()} <b>{ff('SEARCH FILES')}</b>\n└── Send file name keyword")
    elif data=="coupon":
        context.user_data["state"]="await_coupon"; await reply_bq(q.message,f"{pe()} <b>{ff('COUPON CODE')}</b>\n└── Send your coupon code")
    elif data=="support":
        context.user_data["state"]="await_support"; await reply_bq(q.message,f"{pe()} <b>{ff('TARGS CODE SUPPORT')}</b>\n└── Send your message, admin will reply")
    elif data=="my_tickets":
        mine=[t for t in DB["tickets"] if t["user"]==uid][-10:]
        if not mine: await reply_bq(q.message,f"{pe()} <b>{ff('MY TICKETS')}</b>\n└── No tickets yet")
        else:
            lines=[f"{pe()} <b>{ff('MY TICKETS')}</b>"]
            for t in mine:
                lines.append(f"├── #{t['id']} [{t['status'].upper()}]: {html.escape(t['text'][:60])}"+(f"\n│    Reply: {html.escape(t['reply'][:150])}" if t.get("reply") else ""))
            await reply_bq(q.message,"\n".join(lines))
    elif data=="leaderboard":
        top=sorted(DB["referrals"].items(),key=lambda x:-len(x[1]))[:10]
        lines=[f"{pe()} <b>{ff('TOP REFERRERS')}</b>"]+([f"{i}. <code>{u}</code> - {len(v)} referrals" for i,(u,v) in enumerate(top,1)] or ["└── No data yet"])
        await reply_bq(q.message,"\n".join(lines))
    elif data=="my_coins":
        rows=[[btn("⭐ Buy Coins with Stars (instant)","buy_coins_stars","success")]] if STARS_ENABLED else []
        kb=InlineKeyboardMarkup(rows+list(main_inline(is_admin(uid),is_vip(uid)).inline_keyboard)) if rows else main_inline(is_admin(uid),is_vip(uid))
        await reply_bq(q.message,f"{pe()} <b>{ff('MY COINS')}</b>\n├── Balance: {coins_of(uid)} Coins\n├── Referrals: {len(DB['referrals'].get(str(uid),[]))}\n└── Purchases: {len(DB['purchases'].get(str(uid),[]))}",reply_markup=kb)
    elif data=="refer":
        link=await refer_link(context,uid)
        await reply_bq(q.message,f"{pe()} <b>{ff('REFER AND EARN')}</b>\n├── Link:\n<code>{link}</code>\n├── Bonus: {DB['refer_bonus']} Coins\n└── Referrals: {len(DB['referrals'].get(str(uid),[]))}")
    elif data=="daily":
        today=time.strftime("%Y-%m-%d")
        if DB["last_daily"].get(str(uid))==today: await q.answer("Already claimed today",show_alert=True)
        else:
            DB["last_daily"][str(uid)]=today; save(); bal=add_coins(uid,DB["daily_bonus"])
            await reply_bq(q.message,f"{pe()} <b>{ff('DAILY BONUS')}</b>\n├── +{DB['daily_bonus']} Coins\n└── Balance: {bal}")
    elif data=="purchases":
        bought=[c for c in DB["purchases"].get(str(uid),[]) if c in DB["files"]]
        if not bought: await reply_bq(q.message,f"{pe()} <b>{ff('MY PURCHASES')}</b>\n└── No purchase yet")
        else: await reply_bq(q.message,f"{pe()} <b>{ff('MY PURCHASES')}</b>\n└── Tap to download again",reply_markup=InlineKeyboardMarkup([[btn(DB["files"][c]["name"][:35],f"file_{c}","success")] for c in bought]))
    elif data=="export":
        batch=context.user_data.get("last_batch",[])
        if not batch: await q.answer("Generate first",show_alert=True)
        else: await context.bot.send_document(q.message.chat_id,document=json.dumps(batch,indent=2,default=str).encode(),filename="targs_code_profiles.json")
    elif data=="my_id":
        u=q.from_user; await reply_bq(q.message,f"{pe()} <b>{ff('USER INFO')}</b>\n├── ID: <code>{u.id}</code>\n└── Coins: {coins_of(uid)}")
    elif data=="help": await reply_bq(q.message,f"{pe()} <b>{ff('TARGS CODE HELP')}</b>\n└── Use inline menu buttons",reply_markup=main_inline(is_admin(uid),is_vip(uid)))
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
    prompts={"await_file_upload":"Upload any file now","await_delete_file":"Send file code from File List link (after file_)","await_channel":"Send @username or t.me link, or for a private channel BOTH its numeric id (-100xxxx) AND https://t.me/+invite","await_remove_channel":"Send channel number","await_send_user_id":"Send target user ID, then send any post/file","await_broadcast_post":"Send any post/file/photo/video to broadcast to all users","await_channel_post":"Send any post/file to post in all force-join channels","await_add_coins":"Send: user_id amount","await_remove_coins":"Send: user_id amount","await_set_coins":"Send: user_id amount","await_user_control":"Send user ID","await_unban":"Send user ID to unban","await_welcome":"Send welcome text","await_refer_bonus":"Send refer bonus amount","await_daily_bonus":"Send daily bonus amount","await_create_coupon":"Send: CODE amount max_uses days  Example: TARGS100 100 50 7","await_grant_vip":"Send: user_id days  Example: 123456789 30","await_grant_hosting":"Send: user_id hours  Example: 123456789 24"}
    if data in states:
        context.user_data["state"]=states[data]
        await reply_bq(q.message,f"{pe()} <b>{ff('TARGS CODE ADMIN')}</b>\n└── {prompts[states[data]]}"); return
    if data=="admin_file_list": await show_file_list(q.message,context,admin_inline())
    elif data=="admin_list_channel": await show_channel_list(q.message,admin_inline())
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

async def show_channel_list(m,markup=None):
    lines=[f"{pe()} <b>{ff('CHANNEL LIST')}</b>"]+([f"{i}. {html.escape(str(c['chat_id']))}" for i,c in enumerate(DB["channels"],1)] or ["└── No channel"])
    await reply_bq(m,"\n".join(lines),reply_markup=markup)

async def show_statistics(m,markup=None):
    await reply_bq(m,f"{pe()} <b>{ff('STATISTICS')}</b>\n├── Users: {len(DB['users'])}\n├── Files: {len(DB['files'])}\n├── Channels: {len(DB['channels'])}\n├── Banned: {len(DB['banned'])}\n├── VIP members: {len(DB['vip'])}\n├── Hosted bots: {len(DB['hosted_bots'])}\n├── Generated: {DB['total_generated']}\n└── Purchases: {sum(len(v) for v in DB['purchases'].values())}",reply_markup=markup)

async def send_backup(m,context):
    tmp=os.path.join(core.DATA_DIR,"backup_export.db")
    try:
        core.snapshot(tmp)
        with open(tmp,"rb") as fh: await ui.send_doc(context.bot,m.chat_id,fh,f"{pe('💾')} <b>{ff('TARGS CODE BACKUP')}</b>","targs_code_backup.db")
    finally:
        if os.path.exists(tmp): os.remove(tmp)

async def show_tickets(m,markup=None):
    tickets=DB["tickets"][-10:]
    lines=[f"{pe()} <b>{ff('SUPPORT TICKETS')}</b>"]+([f"├── #{t['id']} [{t['status'].upper()}] <code>{t['user']}</code>: {html.escape(t['text'][:80])}" for t in tickets] or ["└── No ticket"])
    lines.append("└── Reply: use Send Post to User, then close with /closeticket ID reply-text")
    await reply_bq(m,"\n".join(lines),reply_markup=markup)

async def show_admin_logs(m,markup=None):
    lines=[f"{pe()} <b>{ff('ADMIN LOGS')}</b>"]+([f"├── <code>{l['admin']}</code> {html.escape(l['action'])} ({time.strftime('%Y-%m-%d %H:%M',time.localtime(l.get('ts',0)))})" for l in DB["logs"][-15:]] or ["└── No log"])
    await reply_bq(m,"\n".join(lines),reply_markup=markup)

async def assistant_cmd(update,context):
    if not is_admin(update.effective_user.id): await reply_bq(update.message,f"{pe()} <b>{ff('ADMIN ONLY')}</b>"); return
    reset_flow(context); await assistant.home(update.message)

async def doctor_cmd(update,context):
    if not is_admin(update.effective_user.id): await reply_bq(update.message,f"{pe()} <b>{ff('ADMIN ONLY')}</b>"); return
    await reply_bq(update.message,guardian.doctor(bool(context.job_queue)))

async def show_health(m,markup=None,context=None):
    await reply_bq(m,guardian.doctor(context is None or bool(context.job_queue)),reply_markup=markup)

async def export_users(m,context):
    await context.bot.send_document(m.chat_id,document="\n".join(map(str,DB["users"])).encode(),filename="targs_code_users.txt")

async def export_report(m,context):
    buf=io.StringIO(); w=csv.writer(buf)
    # v9.1: name/@username/first-seen/last-seen now come from database.touch_user
    # (previously DB["users"] was a bare id list - this data didn't exist anywhere).
    w.writerow(["user_id","name","username","first_seen","last_seen","coins","hosting_hours_left","referrals","purchases","vip_until","banned"])
    for u in DB["users"]:
        su=str(u); p=DB["profiles"].get(su,{})
        name=(p.get("first_name","")+" "+p.get("last_name","")).strip()
        if name[:1] in ("=","+","-","@"): name="'"+name
        fs=time.strftime("%Y-%m-%d",time.localtime(p["first_seen"])) if p.get("first_seen") else ""
        ls=time.strftime("%Y-%m-%d %H:%M",time.localtime(p["last_seen"])) if p.get("last_seen") else ""
        w.writerow([u,name,p.get("username",""),fs,ls,coins_of(u),round(hosting_seconds_of(u)/3600,2),len(DB["referrals"].get(su,[])),len(DB["purchases"].get(su,[])),DB["vip"].get(su,""),u in DB["banned"]])
    await ui.send_doc(context.bot,m.chat_id,buf.getvalue().encode("utf-8-sig"),f"{pe('📈')} <b>{ff('SALES REPORT')}</b>","targs_code_report.csv")

async def show_wallet(m,uid):
    h=hosting_seconds_of(uid); hh=h//3600; hm=(h%3600)//60
    rows=[]
    if STARS_ENABLED:
        rows.append([btn("⭐ Buy Coins","buy_coins_stars","success"),btn("⭐ Buy VIP","starbuy_vip","success")])
    kb=InlineKeyboardMarkup(rows) if rows else None
    await reply_bq(m,f"{pe()} <b>{ff('MY WALLET')}</b>\n├── Shop Coins: {coins_of(uid)}\n├── Hosting Time: {hh}h {hm}m\n├── VIP: {'Active' if is_vip(uid) else 'No'}\n├── Referrals: {len(DB['referrals'].get(str(uid),[]))}\n├── Purchases: {len(DB['purchases'].get(str(uid),[]))}\n├── Hosted bots: {len(user_bots(uid))}\n└── Coupons used: {len(DB['used_coupons'].get(str(uid),[]))}",reply_markup=kb)

async def admin_content_capture(update,context):
    # Runs in group -1: captures ANY post type when a user is mid-upload.
    uid=update.effective_user.id if update.effective_user else None
    if not uid or not update.message: return
    if (update.message.text or "").strip() in ui.ALL_LABELS:
        reset_flow(context); return  # a menu button always leaves the current step
    any_state=context.user_data.get("state")
    if any_state in ("await_pm_upload","await_pm_file") and not update.message.text:
        if await gate(update,context): await premium.handle_upload(update,context)
        raise ApplicationHandlerStop
    if any_state in ("await_bot_zip","await_bot_update"):
        if uid in DB["banned"] or (DB["maintenance"] and not is_admin(uid)):
            reset_flow(context); return
        await hosting.handle_bot_zip_upload(update,context,uid)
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
        tmp_path=core.DATA_FILE+".incoming"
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
    if name=="hosting": await hosting.hosting_menu(m,uid,admin); return
    if name not in ui.MENU_KB or ui.MENU_KB.get(name) is None:
        await show_main(m,uid,None); return
    await reply_bq(m,f"{pe()} <b>{ff(MENU_TITLES.get(name,'MENU'))}</b>\n└── Pick an option",reply_markup=ui.MENU_KB[name])

# v9.1: every label here now carries a matching emoji (ui.py) for a
# consistent "premium" look across every admin screen, not just the top
# level. Prompts mention @username now that database.touch_user/
# find_by_username make that resolvable (see resolve_user_token above).
ADMIN_SIMPLE_STATES={"➕ Add Coins":("await_add_coins","Send: user_id_or_@username amount"),"➖ Remove Coins":("await_remove_coins","Send: user_id_or_@username amount"),
    "✏ Set Coins":("await_set_coins","Send: user_id_or_@username amount"),"🚫 Ban User":("await_ban","Send user ID or @username to ban"),
    "✅ Unban User":("await_unban","Send user ID or @username to unban"),"🔍 User Control":("await_user_control","Send user ID or @username"),
    "👑 Grant VIP":("await_grant_vip","Send: user_id_or_@username days"),"🖥 Grant Hosting":("await_grant_hosting","Send: user_id_or_@username hours"),
    "➕ Add Channel":("await_channel","Send @username or t.me link, or for a private channel BOTH its numeric id (-100xxxx) AND https://t.me/+invite"),"➖ Remove Channel":("await_remove_channel","Send channel number"),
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
        ui.push_menu(context,"hosting"); await hosting.hosting_menu(m,uid,admin); return True
    if text=="🎁 Refer & Earn":
        if not await gate(update,context): return True
        link=await refer_link(context,uid)
        await reply_bq(m,f"{pe()} <b>{ff('REFER AND EARN')}</b>\n├── Link:\n<code>{link}</code>\n├── Bonus: {DB['refer_bonus']} Coins\n└── Referrals: {len(DB['referrals'].get(str(uid),[]))}"); return True
    if text=="🎫 Support":
        context.user_data["state"]="await_support"
        await reply_bq(m,f"{pe()} <b>{ff('SUPPORT')}</b>\n└── Send your message, admin will reply"); return True
    if text=="ℹ Help":
        await reply_bq(m,f"{pe()} <b>{ff('HELP')}</b>\n├── Use the keyboard buttons below\n└── /ping /about /id also work"); return True

    if text=="🛡 Group Guard":
        if not await gate(update,context): return True
        ui.push_menu(context,"group")
        await reply_bq(m,f"{pe()} <b>{ff('GROUP GUARD')}</b>\n├── Auto-delete links from non-admins\n├── Auto-delete files from non-admins\n├── Max 3 groups per user\n└── Abuse is auto-reported",reply_markup=ui.kb(ui.GROUP_MENU)); return True
    if text=="➕ Add to Group":
        if not await gate(update,context): return True
        await features.start_add_to_group(update,context); return True
    if text=="📋 My Protected Groups":
        if not await gate(update,context): return True
        await features.my_groups_list(update,context); return True

    # ---------------- hosting submenu (any user) ----------------
    if text=="➕ Add Bot (Upload Zip)": await hosting.start_add_bot(m,context,uid,admin); return True
    if text=="📂 My Hosted Bots": await hosting.my_bots(m,uid); return True
    if text=="💳 Buy Hosting Plan": await hosting.buy_hosting_plan(m,uid); return True

    # ---------------- generic back ----------------
    if text==ui.CANCEL: await cancel_cmd(update,context); return True
    if text==ui.BACK:
        prev=ui.pop_menu(context); await _show_menu(m,prev,uid,admin); return True
    if admin and text==ui.BACK+" to Main Menu":
        ui.reset_menu(context); await show_main(m,uid,None); return True

    if not admin: return False
    # ---------------- admin top ----------------
    if text=="👑 Admin Panel":
        ui.push_menu(context,"admin"); await reply_bq(m,f"{pe()} <b>{ff('ADMIN PANEL')}</b>\n└── Pick a category",reply_markup=ui.kb(ui.ADMIN_CATEGORIES)); return True
    category_push={"📁 File Menu":"file","👥 User Menu":"user","📢 Broadcast Menu":"broadcast",
                   "🖥 Hosting Menu (Admin)":"hosting_admin","⚙ Settings Menu":"settings","📊 Stats & Logs":"stats"}
    if text in category_push:
        name=category_push[text]; ui.push_menu(context,name)
        await reply_bq(m,f"{pe()} <b>{ff(MENU_TITLES[name])}</b>",reply_markup=ui.MENU_KB[name]); return True

    # ---------------- admin category actions ----------------
    if text=="📋 File List": await show_file_list(m,context,ui.kb(ui.FILE_MENU)); return True
    if text=="📃 Channel List": await show_channel_list(m,ui.kb(ui.BROADCAST_MENU)); return True
    if text=="📈 Statistics": await show_statistics(m,ui.kb(ui.STATS_MENU)); return True
    if text=="📜 Admin Logs": await show_admin_logs(m,ui.kb(ui.STATS_MENU)); return True
    if text=="📤 Export Users": await export_users(m,context); return True
    if text=="🧾 Export Report (CSV)": await export_report(m,context); return True
    if text=="🎫 Support Tickets": await show_tickets(m,ui.kb(ui.STATS_MENU)); return True
    if text=="❤ Health Check": await show_health(m,ui.kb(ui.STATS_MENU),context); return True
    if text=="🩺 Doctor": await show_health(m,None,context); return True
    if text==assistant.LABEL: await assistant.home(m); return True
    if text=="🛡 Group Guard Stats": await show_group_stats(m,ui.kb(ui.STATS_MENU)); return True
    if text=="🚨 Abuse Reports": await show_abuse_reports(m,ui.kb(ui.STATS_MENU)); return True
    if text=="⏳ Pending Bot Approvals": await hosting.pending_approvals(m); return True
    if text=="🤖 All Hosted Bots": await hosting.all_hosted_bots(m); return True
    if text=="📶 Hosting Stats": await hosting.hosting_stats(m); return True
    if text=="🛠 Maintenance ON/OFF":
        DB["maintenance"]=not DB["maintenance"]; save()
        await reply_bq(m,f"{pe()} Maintenance: {'ON' if DB['maintenance'] else 'OFF'}",reply_markup=ui.kb(ui.SETTINGS_MENU)); return True
    if text=="🔐 Force Join ON/OFF":
        DB["force_join"]=not DB["force_join"]; save()
        await reply_bq(m,f"{pe()} Force Join: {'ON' if DB['force_join'] else 'OFF'}",reply_markup=ui.kb(ui.SETTINGS_MENU)); return True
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
    if text in ui.ALL_LABELS: reset_flow(context)
    if DB["maintenance"] and not admin:
        await gate(update,context); return
    state=context.user_data.get("state") or ""
    if text==premium.LABEL or state.startswith("await_pm_") or (not state and uid in premium.WAITING):
        if not await gate(update,context): return
        if await premium.handle_text(update,context,text): return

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
        handled = await hosting.handle_hosting_text_state(update, context, state, text, uid, admin)
        if handled:
            return
    if state in ("await_search","await_coupon","await_support"):
        context.user_data["state"]=None
        if not await gate(update,context): return
        if state=="await_search":
            await shop_screen(update.message,True,0,query=text); await shop_screen(update.message,False,0,query=text)
        elif state=="await_coupon":
            code=text.strip().upper(); c=DB["coupons"].get(code)
            if not c: await reply_bq(update.message,f"{pe()} Invalid coupon")
            elif code in DB["used_coupons"].get(str(uid),[]): await reply_bq(update.message,f"{pe()} Coupon already used")
            elif c["used"]>=c["max_uses"]: await reply_bq(update.message,f"{pe()} Coupon limit finished")
            elif time.time()>c["expiry"]: await reply_bq(update.message,f"{pe()} Coupon expired")
            else:
                c["used"]+=1; DB["used_coupons"].setdefault(str(uid),[]).append(code); save(); bal=add_coins(uid,c["amount"])
                await reply_bq(update.message,f"{pe()} <b>{ff('COUPON APPLIED')}</b>\n├── +{c['amount']} Coins\n└── Balance: {bal}")
        else:
            tid=add_ticket(uid,text)
            for aid in ADMIN_IDS:
                try: await push(context.bot,aid,f"{pe()} <b>{ff('NEW SUPPORT TICKET')}</b>\n├── Ticket: #{tid}\n├── User: <code>{uid}</code>\n└── {html.escape(text)}")
                except Exception: pass
            await reply_bq(update.message,f"{pe()} <b>{ff('SUPPORT SENT')}</b>\n├── Ticket #{tid}\n└── Admin will reply soon")
        return
    if not await gate(update,context): return
    await reply_bq(update.message,f"{pe()} <b>{ff('TARGS CODE MENU')}</b>\n└── Use the keyboard below",reply_markup=ui.main_kb(admin))

# ---------------- Telegram Stars (XTR) payments (v9.1, NEW) ----------------
async def precheckout(update,context):
    """Telegram requires every invoice to be explicitly approved within 10s."""
    q=update.pre_checkout_query
    payload=q.invoice_payload
    kind=payload.split(":",1)[0] if ":" in payload else ""
    if kind not in ("vip","coins","hosting","pcoins"):
        await q.answer(ok=False,error_message="This offer is no longer valid."); return
    valid={"vip":{"stars":STAR_VIP_PRICE},"coins":{k:v[1] for k,v in STAR_COIN_PACKS.items()},"hosting":{k:v[1] for k,v in STAR_HOSTING_PLANS.items()},"pcoins":{str(n):n*core.PREMIUM_STARS_PER_COIN for n in (1,5)}}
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
    if any(p.get("charge_id")==charge for p in DB["star_payments"]): return  # already credited
    log_star_payment(uid,kind,label,stars,payload,charge)
    if kind=="pcoins" and label in ("1","5"):
        bal=premium.add_premium_coins(uid,int(label))
        await reply_bq(update.message,f"{pe('💎')} Paid: {stars} Stars\n└── Premium wallet: {bal:.3f} 💎")
    elif kind=="vip":
        grant_vip(uid,VIP_DAYS)
        await reply_bq(update.message,f"{pe()} <b>{ff('VIP ACTIVATED')}</b>\n├── Paid: {stars} Stars\n└── Days: {VIP_DAYS}",reply_markup=main_inline(is_admin(uid),True))
    elif kind=="coins" and label in STAR_COIN_PACKS:
        coins,_=STAR_COIN_PACKS[label]; bal=add_coins(uid,coins)
        await reply_bq(update.message,f"{pe()} <b>{ff('COINS ADDED')}</b>\n├── Paid: {stars} Stars\n├── +{coins} Coins\n└── Balance: {bal}",reply_markup=main_inline(is_admin(uid),is_vip(uid)))
    elif kind=="hosting" and label in STAR_HOSTING_PLANS:
        hours,_=STAR_HOSTING_PLANS[label]; left=add_hosting_seconds(uid,int(hours*3600))
        await reply_bq(update.message,f"{pe()} <b>{ff('HOSTING TIME ADDED')}</b>\n├── Paid: {stars} Stars\n└── Wallet now: {left//3600}h {((left%3600)//60)}m",reply_markup=ui.kb(ui.HOSTING_MENU))
    else:
        # Shouldn't happen (precheckout already rejected unknown kinds), but
        # never silently swallow a real Star payment if it does.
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
        await assistant.on_text(update,context,state,text); return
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
        elif state=="await_create_coupon":
            code,amount,max_uses,days=text.split(); code=code.upper()
            DB["coupons"][code]={"amount":int(amount),"max_uses":int(max_uses),"used":0,"expiry":time.time()+int(days)*86400}; save()
            await reply_bq(m,f"{pe()} <b>{ff('COUPON CREATED')}</b>\n├── Code: <code>{code}</code>\n├── Amount: {amount} Coins\n└── Max Uses: {max_uses} | Days: {days}",reply_markup=admin_inline())
        elif state=="await_delete_file":
            if DB["files"].pop(text.split("file_")[-1].strip(),None): save(); await reply_bq(m,f"{pe()} File deleted",reply_markup=admin_inline())
            else: await reply_bq(m,f"{pe()} Code not found")
        elif state=="await_channel":
            chat_id=link=None
            for p in text.split():
                if p.startswith("@"): chat_id,link=p,f"https://t.me/{p[1:]}"
                elif p.startswith("https://t.me/"):
                    link=p; tail=p.rstrip("/").split("/")[-1]
                    if not tail.startswith("+") and not chat_id: chat_id=f"@{tail}"
                elif p.startswith("-100"): chat_id=p
            if not link: raise ValueError
            # BUG FIX (v9.1): a private channel added with ONLY its invite
            # link (no numeric -100 id given) used to fall back to storing the
            # invite-link TEXT itself as "chat_id" - not a valid Telegram chat
            # identifier, so get_chat_member would throw on every single
            # check and the channel would show as "not joined" forever, even
            # for users who genuinely joined. Reject that case up front with
            # clear instructions instead of silently saving a broken channel.
            if not chat_id:
                await reply_bq(m,f"{pe()} <b>{ff('CHANNEL NOT SAVED')}</b>\n├── An invite link alone isn't enough for a private channel\n├── Also send its numeric id (looks like <code>-1001234567890</code>)\n└── Example: <code>-1001234567890 {html.escape(link)}</code>",reply_markup=admin_inline()); return
            # BUG FIX (v9.1): validate the bot actually has access to this
            # chat RIGHT NOW, instead of finding out only when users start
            # complaining that "verify join" never passes.
            ok,msg=await validate_channel(context,chat_id)
            DB["channels"].append({"chat_id":chat_id,"link":link}); save()
            status="✅" if ok else "⚠"
            await reply_bq(m,f"{pe()} <b>{ff('CHANNEL SAVED')}</b>\n├── {html.escape(str(chat_id))}\n└── {status} {html.escape(msg)}",reply_markup=admin_inline())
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
            until=grant_vip(target,days)
            await reply_bq(m,f"{pe()} <b>{ff('VIP GRANTED')}</b>\n├── User: <code>{target}</code>\n└── Until: {time.strftime('%Y-%m-%d',time.localtime(until))}",reply_markup=admin_inline())
            try: await push(context.bot,target,f"{pe()} <b>{ff('VIP ACTIVATED')}</b>\n└── By admin, {days} days")
            except Exception: pass
        elif state=="await_grant_hosting":
            raw_target,hours=text.split()
            target=resolve_user_token(raw_target)
            if target is None: raise ValueError("unknown user - send a numeric ID or a known @username")
            hours=float(hours)
            left=add_hosting_seconds(target,int(hours*3600))
            await reply_bq(m,f"{pe()} <b>{ff('HOSTING GRANTED')}</b>\n├── User: <code>{target}</code>\n└── Wallet now: {left//3600}h {((left%3600)//60)}m",reply_markup=ui.kb(ui.HOSTING_ADMIN_MENU))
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
