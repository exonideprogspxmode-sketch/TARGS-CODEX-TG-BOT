
import random,html
from telegram import InlineKeyboardButton,InlineKeyboardMarkup,KeyboardButton,ReplyKeyboardMarkup
from telegram.constants import ParseMode
from telegram.error import TimedOut,NetworkError,RetryAfter
import asyncio
from config import BRAND,DEVELOPER,PE_POOL,USE_PREMIUM_EMOJI
def pe():
    # v9.1: USE_PREMIUM_EMOJI=0 turns this off bot-wide from one place. Note
    # the "•" inner text is Telegram's own fallback glyph shown to viewers
    # without Telegram Premium - that's expected behaviour, not a bug.
    return f'<tg-emoji emoji-id="{random.choice(PE_POOL)}">•</tg-emoji>' if USE_PREMIUM_EMOJI else "•"
FANCY=str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789","𝗔𝗕𝗖𝗗𝗘𝗙𝗚𝗛𝗜𝗝𝗞𝗟𝗠𝗡𝗢𝗣𝗤𝗥𝗦𝗧𝗨𝗩𝗪𝗫𝗬𝗭𝗮𝗯𝗰𝗱𝗲𝗳𝗴𝗵𝗶𝗷𝗸𝗹𝗺𝗻𝗼𝗽𝗾𝗿𝘀𝘁𝘂𝘃𝘄𝘅𝘆𝘇𝟬𝟭𝟮𝟯𝟰𝟱𝟲𝟳𝟴𝟵")
def ff(s): return s.translate(FANCY)
def bq(t): return f"<blockquote>{t.strip()}</blockquote>"
def footer(): return f"\n\n{pe()} <b>{ff(BRAND)}</b> | {pe()} Developer: <b>{ff(DEVELOPER)}</b>"
async def reply_bq(message,text,**kw):
    for a in range(3):
        try: return await message.reply_text(bq(text+footer()),parse_mode=ParseMode.HTML,**kw)
        except RetryAfter as e: await asyncio.sleep(e.retry_after+1)
        except (TimedOut,NetworkError):
            if a==2: raise
            await asyncio.sleep(2*(a+1))
def btn(text,data,style=None,url=None):
    kw={"icon_custom_emoji_id":random.choice(PE_POOL)} if USE_PREMIUM_EMOJI else {}
    if style: kw["style"]=style
    return InlineKeyboardButton(text,url=url,api_kwargs=kw) if url else InlineKeyboardButton(text,callback_data=data,api_kwargs=kw)
def confirm_kb(yes_data,no_data="menu_main"):
    # SECURITY FEATURE: used before destructive admin actions (ban, restore db, broadcast)
    return InlineKeyboardMarkup([[btn("Yes, Confirm",yes_data,"danger"),btn("Cancel",no_data,"primary")]])
def rating_row(code,up,down):
    return [btn(f"👍 {up}",f"rate_up_{code}"),btn(f"👎 {down}",f"rate_down_{code}")]
def main_inline(admin=False,vip=False):
    rows=[[btn("Generate","gen_1","success"),btn("Bulk Generate","bulk_menu","primary")],
    [btn("Buy Paid File","shop_paid","danger"),btn("Free Files","shop_free","primary")],
    [btn("My Coins","my_coins","success"),btn("Refer and Earn","refer","primary")],
    [btn("Daily Bonus","daily"),btn("My Purchases","purchases")],
    [btn("VIP Membership" + (" (Active)" if vip else ""),"vip_info","success" if vip else "primary")],
    [btn("Export","export"),btn("My ID","my_id")],
    [btn("Search Files","search_files","primary"),btn("Categories","categories","primary")],
    [btn("Coupon Code","coupon","success"),btn("Support","support")],
    [btn("My Tickets","my_tickets"),btn("Leaderboard","leaderboard")],
    [btn("Help","help"),btn("About TARGS CODE","about")]]
    if admin: rows.append([btn("TARGS CODE Admin Panel","admin_panel","danger")])
    return InlineKeyboardMarkup(rows)
def admin_reply_kb():
    def rb(t,style=None):
        kw={"icon_custom_emoji_id":random.choice(PE_POOL)} if USE_PREMIUM_EMOJI else {}
        if style: kw["style"]=style
        return KeyboardButton(t,api_kwargs=kw)
    return ReplyKeyboardMarkup([[rb("TARGS CODE Admin Panel","danger")],[rb("Add File","success"),rb("Send Post to User","primary")],[rb("Broadcast Post","primary"),rb("Main Menu","success")]],resize_keyboard=True,is_persistent=True,input_field_placeholder="TARGS CODE Admin")
def admin_inline():
    # v9.1: emoji on every row for a consistent "premium" look with the
    # reply-keyboard menus. Safe to relabel freely here - callback_data (the
    # 2nd argument) drives the logic, never the button text.
    return InlineKeyboardMarkup([
    [btn("📥 Add File","admin_add_file","success"),btn("📋 File List","admin_file_list","primary")],
    [btn("🗑 Delete File","admin_delete_file","danger"),btn("➕ Add Channel","admin_add_channel","success")],
    [btn("📃 Channel List","admin_list_channel","primary"),btn("➖ Remove Channel","admin_remove_channel","danger")],
    [btn("✉ Send Post to User","admin_send_user","primary"),btn("📤 Send File to User","admin_send_user","primary")],
    [btn("📢 Broadcast Post","admin_broadcast","success"),btn("📤 Post to Channels","admin_post_channels","primary")],
    [btn("➕ Add Coins","admin_add_coins","success"),btn("➖ Remove Coins","admin_remove_coins","danger")],
    [btn("✏ Set Coins","admin_set_coins"),btn("🔍 User Control","admin_user_control","primary")],
    [btn("🚫 Ban User","admin_ban","danger"),btn("✅ Unban User","admin_unban","success")],
    [btn("👑 Grant VIP","admin_grant_vip","success"),btn("🖥 Grant Hosting","admin_grant_hosting","success")],
    [btn("📈 Statistics","admin_stats","primary"),btn("📤 Export Users","admin_export_users")],
    [btn("🧾 Export Report (CSV)","admin_export_report","primary")],
    [btn("🛠 Maintenance ON/OFF","admin_maintenance"),btn("🔐 Force Join ON/OFF","admin_forcejoin")],
    [btn("📝 Set Welcome","admin_welcome"),btn("🎁 Set Refer Bonus","admin_refer_bonus")],
    [btn("🎯 Set Daily Bonus","admin_daily_bonus"),btn("🧹 Clear Join Requests","admin_clear_req","danger")],
    [btn("💾 Backup Database","admin_backup","success"),btn("♻ Restore Database","admin_restore","danger")],
    [btn("🏷 Create Coupon","admin_create_coupon","success"),btn("🎫 Support Tickets","admin_tickets","primary")],
    [btn("📜 Admin Logs","admin_logs"),btn("❤ Health Check","admin_health","primary")],
    [btn("⬅ Back to Main Menu","menu_main","danger")]])
