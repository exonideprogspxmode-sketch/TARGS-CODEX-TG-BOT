import html,os,time,logging,urllib.parse
from telegram import InlineKeyboardMarkup,InlineKeyboardButton
from telegram.error import TimedOut,NetworkError
from config import (ADMIN_IDS,ADMIN_USERNAME,HOSTING_ROOT,MAX_UPLOAD_MB,TELEGRAM_FILE_DOWNLOAD_LIMIT_MB,
                     FREE_TRIAL_HOURS,FREE_MAX_SLOTS,HOSTING_PLANS,STARS_ENABLED,STAR_HOSTING_PLANS,
                     HOSTING_REQUIRES_ADMIN_APPROVAL,DOCKER_AVAILABLE)
from database import (DB,save,new_bot_id,save_bot,get_bot,user_bots,active_slot_count,
                       hosting_seconds_of,add_hosting_seconds,delete_bot_record,admin_log,
                       had_trial,mark_trial_used)
from ui import pe,ff,btn,bq,footer,reply_bq
import hosting
import menus

log=logging.getLogger("targs_code_bot")
def fmt_hms(seconds):
    seconds=max(0,int(seconds)); h=seconds//3600; m=(seconds%3600)//60
    return f"{h}h {m}m"

async def hosting_menu(message,uid,is_admin_user):
    trial_note="" if hosting_seconds_of(uid)>0 or user_bots(uid) else f"\n├── New here? Your first bot gets a {FREE_TRIAL_HOURS}h free trial automatically"
    await reply_bq(message,f"{pe()} <b>{ff('TG BOT HOSTING')}</b>\n├── Wallet: {fmt_hms(hosting_seconds_of(uid))} left\n├── Slots used: {active_slot_count(uid)}/{FREE_MAX_SLOTS if not is_admin_user else '∞'}"+trial_note+"\n└── Other hosting types: coming later",reply_markup=menus.kb(menus.HOSTING_MENU))
    
async def start_add_bot(message,context,uid,is_admin_user):
    if not is_admin_user and active_slot_count(uid)>=FREE_MAX_SLOTS:
        await reply_bq(message,f"{pe()} <b>{ff('SLOT LIMIT REACHED')}</b>\n└── Max {FREE_MAX_SLOTS} hosted TG bots on the free plan. Stop/delete one first, or buy a plan.",reply_markup=menus.kb(menus.HOSTING_MENU)); return
    context.user_data["state"]="await_bot_zip"
    await reply_bq(message,f"{pe()} <b>{ff('UPLOAD YOUR BOT')}</b>\n├── Send a .zip of your Telegram bot's source (max {MAX_UPLOAD_MB} MB)\n├── I'll find the main file + requirements.txt automatically\n└── An admin must approve it before it runs (safety review)")

async def handle_bot_zip_upload(update,context,uid):
    m=update.message; context.user_data["state"]=None
    if not m.document or not m.document.file_name.lower().endswith(".zip"):
        await reply_bq(m,f"{pe()} Please upload a .zip file",reply_markup=menus.kb(menus.HOSTING_MENU)); return
    if m.document.file_size and m.document.file_size>MAX_UPLOAD_MB*1024*1024:
        await reply_bq(m,f"{pe()} File too large, max {MAX_UPLOAD_MB} MB",reply_markup=menus.kb(menus.HOSTING_MENU)); return
        
    bot_id=new_bot_id()
    os.makedirs(HOSTING_ROOT,exist_ok=True)
    zip_path=os.path.join(HOSTING_ROOT,f"upload_{bot_id}.zip")
    try:
        tg=await context.bot.get_file(m.document.file_id); await tg.download_to_drive(zip_path)
    except (TimedOut,NetworkError) as e:
        await reply_bq(m,f"{pe()} <b>{ff('DOWNLOAD FAILED')}</b>\n├── Telegram can only let a bot download files up to {TELEGRAM_FILE_DOWNLOAD_LIMIT_MB} MB\n└── {html.escape(str(e)[:150])}",reply_markup=menus.kb(menus.HOSTING_MENU)); return
    except Exception as e:
        await reply_bq(m,f"{pe()} <b>{ff('DOWNLOAD FAILED')}</b>\n└── {html.escape(str(e)[:150])}",reply_markup=menus.kb(menus.HOSTING_MENU)); return
    try:
        info=hosting.inspect_upload(zip_path,bot_id)
    except hosting.HostingError as e:
        await reply_bq(m,f"{pe()} <b>{ff('UPLOAD REJECTED')}</b>\n└── {html.escape(str(e))}",reply_markup=menus.kb(menus.HOSTING_MENU)); return
    finally:
        if os.path.exists(zip_path): os.remove(zip_path)
    if not info["main_file"]:
        await reply_bq(m,f"{pe()} <b>{ff('MAIN FILE NOT FOUND')}</b>\n└── Couldn't detect bot.py / main.py / app.py / run.py in the zip",reply_markup=menus.kb(menus.HOSTING_MENU)); return
    rec={"id":bot_id,"owner":uid,"root":info["root"],"main_file":info["main_file"],
         "allowed_pkgs":info["allowed_pkgs"],"rejected_pkgs":info["rejected_pkgs"],
         "status":"pending_review","pid":None,"container":None,"log_path":None,
         "created_at":time.time(),"started_at":None,"name":m.document.file_name}
    save_bot(rec)
    rej=f"\n├── Skipped (not in allowlist): {', '.join(info['rejected_pkgs'])}" if info["rejected_pkgs"] else ""
    await reply_bq(m,f"{pe()} <b>{ff('UPLOADED - PENDING REVIEW')}</b>\n├── Bot ID: #{bot_id}\n├── Main file: {html.escape(info['main_file'])}\n├── Packages: {', '.join(info['allowed_pkgs']) or 'none'}{rej}\n└── Waiting for admin approval",reply_markup=menus.kb(menus.HOSTING_MENU))
    for aid in ADMIN_IDS:
        try:
            await context.bot.send_message(aid,bq(f"{pe()} <b>{ff('NEW HOSTING REQUEST')}</b>\n├── Bot #{bot_id} from user <code>{uid}</code>\n├── Main: {html.escape(info['main_file'])}\n└── Packages: {', '.join(info['allowed_pkgs']) or 'none'}"+footer()),
                                           parse_mode="HTML",reply_markup=InlineKeyboardMarkup([[btn("✅ Approve & Start",f"host_approve_{bot_id}","success"),btn("❌ Reject",f"host_reject_{bot_id}","danger")]]))
        except Exception: pass

def _bot_row(rec):
    return [btn(f"#{rec['id']} {rec.get('name','bot')[:20]} [{rec['status']}]",f"host_view_{rec['id']}")]

async def my_bots(message,uid):
    mine=user_bots(uid)
    if not mine:
        await reply_bq(message,f"{pe()} <b>{ff('MY HOSTED BOTS')}</b>\n└── None yet. Tap Add Bot to upload one.",reply_markup=menus.kb(menus.HOSTING_MENU)); return
    await reply_bq(message,f"{pe()} <b>{ff('MY HOSTED BOTS')}</b>\n└── Tap a bot for controls",reply_markup=InlineKeyboardMarkup([_bot_row(r) for r in mine]))

async def bot_detail(query,bot_id,uid,is_admin_user):
    rec=get_bot(bot_id)
    if not rec or (rec["owner"]!=uid and not is_admin_user):
        await query.answer("Not found",show_alert=True); return
    rows=[]
    if rec["status"]=="running": rows.append([btn("⏹ Stop","host_stop_"+str(bot_id),"danger")])
    elif rec["status"]in("stopped","queued","crashed"): rows.append([btn("▶ Start","host_start_"+str(bot_id),"success")])
    rows.append([btn("📜 Terminal (last 40 lines)","host_log_"+str(bot_id))])
    rows.append([btn("🗑 Delete","host_delete_"+str(bot_id),"danger")])
    crash_note="\n├── ⚠ Crashed - check Terminal below, fix the code, then tap Start again" if rec["status"]=="crashed" else ""
    txt=(f"{pe()} <b>{ff('BOT #'+str(bot_id))}</b>\n├── Status: {rec['status']}{crash_note}\n├── Main: {html.escape(rec['main_file'])}\n"
         f"├── Mode: {'Docker container' if rec.get('container') else 'isolated venv + resource limits'}\n"
         f"└── Owner wallet: {fmt_hms(hosting_seconds_of(rec['owner']))} left")
    await query.message.reply_text(bq(txt+footer()),parse_mode="HTML",reply_markup=InlineKeyboardMarkup(rows))

async def handle_hosting_callback(update,context,data,uid,is_admin_user):
    q=update.callback_query
    if data.startswith("host_view_"):
        await bot_detail(q,int(data.split("_")[2]),uid,is_admin_user); return True
    if data.startswith("host_start_") or data.startswith("host_stop_") or data.startswith("host_delete_") or data.startswith("host_log_"):
        bot_id=int(data.rsplit("_",1)[1]); rec=get_bot(bot_id)
        if not rec or (rec["owner"]!=uid and not is_admin_user):
            await q.answer("Not found",show_alert=True); return True
        if rec["status"]=="pending_review" and data.startswith("host_start_"):
            await q.answer("Still waiting for admin approval",show_alert=True); return True
        if data.startswith("host_start_"):
            if hosting_seconds_of(rec["owner"])<=0 and not is_admin_user:
                await q.answer("No hosting time left - buy a plan first",show_alert=True); return True
            try: hosting.start_bot(bot_id); await q.answer("Started")
            except hosting.HostingError as e: await q.answer(str(e)[:190],show_alert=True)
        elif data.startswith("host_stop_"):
            hosting.stop_bot(bot_id); await q.answer("Stopped")
        elif data.startswith("host_delete_"):
            if rec["status"]=="running": hosting.stop_bot(bot_id)
            delete_bot_record(bot_id); await q.answer("Deleted"); return True
        elif data.startswith("host_log_"):
            # PRIVACY: only the owner (or an admin) ever sees this bot's terminal output
            log=hosting.tail_log(bot_id)
            await q.message.reply_text(bq(f"{pe()} <b>{ff('TERMINAL - BOT #'+str(bot_id))}</b>\n<code>{html.escape(log[-3500:])}</code>"+footer()),parse_mode="HTML")
            return True
        await bot_detail(q,bot_id,uid,is_admin_user); return True
    if data.startswith("host_approve_") or data.startswith("host_reject_"):
        if not is_admin_user: await q.answer("Admin only",show_alert=True); return True
        bot_id=int(data.rsplit("_",1)[1]); rec=get_bot(bot_id)
        if not rec: await q.answer("Not found",show_alert=True); return True
        if data.startswith("host_reject_"):
            delete_bot_record(bot_id); admin_log(uid,f"reject hosting #{bot_id}")
            await q.message.reply_text(bq(f"{pe()} Bot #{bot_id} rejected and removed"+footer()),parse_mode="HTML")
            try: await context.bot.send_message(rec["owner"],bq(f"{pe()} <b>{ff('HOSTING REJECTED')}</b>\n└── Bot #{bot_id} was rejected by admin review"+footer()),parse_mode="HTML")
            except Exception: pass
            return True
        rec["status"]="stopped"; save_bot(rec)
        # BUG FIX (v9.1): trial eligibility is now a permanent per-user flag
        # (database.had_trial/mark_trial_used) instead of "do they currently
        # have more than one bot record" - the old check reset itself the
        # moment a user's only bot got rejected or deleted, letting them
        # re-roll the free trial indefinitely by re-uploading.
        if not had_trial(rec["owner"]):
            add_hosting_seconds(rec["owner"],FREE_TRIAL_HOURS*3600)
            mark_trial_used(rec["owner"])
        try:
            hosting.start_bot(bot_id)
            admin_log(uid,f"approve+start hosting #{bot_id}")
            await q.message.reply_text(bq(f"{pe()} Bot #{bot_id} approved and started"+footer()),parse_mode="HTML")
            try: await context.bot.send_message(rec["owner"],bq(f"{pe()} <b>{ff('HOSTING APPROVED')}</b>\n└── Bot #{bot_id} is now running"+footer()),parse_mode="HTML")
            except Exception: pass
        except hosting.HostingError as e:
            await q.message.reply_text(bq(f"{pe()} Approved but failed to start: {html.escape(str(e))}"+footer()),parse_mode="HTML")
        return True
    return False

async def buy_hosting_plan(message,uid):
    rows=[]
    for label,(hours,price) in HOSTING_PLANS.items():
        text=f"Hosting plan request: {label} ({hours}h) for user {uid}, price {price} coins"
        if ADMIN_USERNAME:
            url=f"https://t.me/{ADMIN_USERNAME}?text={urllib.parse.quote(text)}"
            rows.append([InlineKeyboardButton(f"{label} - {price} Coins (DM admin)",url=url)])
        else:
            rows.append([btn(f"{label} - {price} Coins (no admin contact set)",f"noop")])
    # NEW (v9.1): instant Telegram Stars purchase, no waiting on an admin DM.
    if STARS_ENABLED:
        for label,(hours,stars) in STAR_HOSTING_PLANS.items():
            rows.append([btn(f"⭐ {label} - {stars} Stars (instant)",f"starbuy_host_{label}","success")])
    await reply_bq(message,f"{pe()} <b>{ff('HOSTING PLANS')}</b>\n├── DM-admin plans need manual approval (no auto-payment)\n└── Stars plans activate instantly",reply_markup=InlineKeyboardMarkup(rows))

async def pending_approvals(message):
    pend=[b for b in DB["hosted_bots"].values() if b["status"]=="pending_review"]
    if not pend:
        await reply_bq(message,f"{pe()} <b>{ff('PENDING APPROVALS')}</b>\n└── None",reply_markup=menus.kb(menus.HOSTING_ADMIN_MENU)); return
    for rec in pend[:15]:
        await message.reply_text(bq(f"{pe()} Bot #{rec['id']} from <code>{rec['owner']}</code> | main: {html.escape(rec['main_file'])}"+footer()),parse_mode="HTML",
                                  reply_markup=InlineKeyboardMarkup([[btn("✅ Approve","host_approve_"+str(rec['id']),"success"),btn("❌ Reject","host_reject_"+str(rec['id']),"danger")]]))

async def all_hosted_bots(message):
    items=list(DB["hosted_bots"].values())
    if not items:
        await reply_bq(message,f"{pe()} <b>{ff('ALL HOSTED BOTS')}</b>\n└── None",reply_markup=menus.kb(menus.HOSTING_ADMIN_MENU)); return
    lines=[f"{pe()} <b>{ff('ALL HOSTED BOTS')}</b>"]
    for r in items[:40]:
        lines.append(f"├── #{r['id']} owner <code>{r['owner']}</code> [{r['status']}]")
    await reply_bq(message,"\n".join(lines),reply_markup=menus.kb(menus.HOSTING_ADMIN_MENU))

async def hosting_stats(message):
    items=list(DB["hosted_bots"].values())
    running=len([b for b in items if b["status"]=="running"])
    pending=len([b for b in items if b["status"]=="pending_review"])
    await reply_bq(message,f"{pe()} <b>{ff('HOSTING STATS')}</b>\n├── Total bots: {len(items)}\n├── Running: {running}\n├── Pending approval: {pending}\n└── Docker mode: {'ON' if DOCKER_AVAILABLE else 'OFF (subprocess fallback)'}",reply_markup=menus.kb(menus.HOSTING_ADMIN_MENU))
