"""TARGS CODE v10 - emoji engine + menus + message helpers (merged premium_emoji.py + menus.py + ui.py)."""
import os, re, json, asyncio, logging
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, ReplyKeyboardMarkup
from telegram.constants import ParseMode
from telegram.error import BadRequest, NetworkError, RetryAfter, TelegramError, TimedOut
from core import BASE_DIR, BRAND, DEVELOPER, USE_PREMIUM_EMOJI

log = logging.getLogger("targs_code_bot")

# ------------------------------ premium emoji ------------------------------
# Telegram rule: a custom emoji must wrap a real emoji. Each id is therefore
# used only together with the emoji it was made for (from emoji.json).
_EMOJI = {}
_custom_on = USE_PREMIUM_EMOJI


def load_emoji_map():
    _EMOJI.clear()
    try:
        with open(os.path.join(BASE_DIR, "emoji.json"), encoding="utf-8") as fh:
            for pack in json.load(fh).get("combined_packs", []):
                for item in pack.get("emojis", []):
                    char, eid = item.get("emoji"), str(item.get("id", ""))
                    if char and eid.isdigit():
                        _EMOJI.setdefault(char.rstrip("\ufe0f"), (char, eid))
    except Exception as e:
        log.warning("emoji.json not loaded: %s", e)
    return len(_EMOJI)


load_emoji_map()


def pe(char="🔹"):
    """A real emoji, upgraded to its premium version when one is known."""
    hit = _EMOJI.get(char.rstrip("\ufe0f"))
    if _custom_on and hit:
        return f'<tg-emoji emoji-id="{hit[1]}">{hit[0]}</tg-emoji>'
    return char


FANCY = str.maketrans(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789",
    "𝗔𝗕𝗖𝗗𝗘𝗙𝗚𝗛𝗜𝗝𝗞𝗟𝗠𝗡𝗢𝗣𝗤𝗥𝗦𝗧𝗨𝗩𝗪𝗫𝗬𝗭𝗮𝗯𝗰𝗱𝗲𝗳𝗴𝗵𝗶𝗷𝗸𝗹𝗺𝗻𝗼𝗽𝗾𝗿𝘀𝘁𝘂𝘃𝘄𝘅𝘆𝘇𝟬𝟭𝟮𝟯𝟰𝟱𝟲𝟳𝟴𝟵",
)


def ff(s):
    return s.translate(FANCY)


def bq(t):
    return f"<blockquote>{t.strip()}</blockquote>"


def footer():
    return f"\n\n{pe('👑')} <b>{ff(BRAND)}</b> | Developer: <b>{ff(DEVELOPER)}</b>"


def _strip_emoji(text):
    return re.sub(r"</?tg-emoji[^>]*>", "", text)


def _strip_icons(markup):
    if not isinstance(markup, InlineKeyboardMarkup):
        return markup
    rows = []
    for row in markup.inline_keyboard:
        new = []
        for b in row:
            extra = {k: v for k, v in (b.api_kwargs or {}).items() if k != "icon_custom_emoji_id"}
            new.append(InlineKeyboardButton(b.text, url=b.url, callback_data=b.callback_data, api_kwargs=extra))
        rows.append(new)
    return InlineKeyboardMarkup(rows)


async def _deliver(call, text, markup, **kw):
    """Send with retries. If Telegram rejects the message, retry without premium emoji."""
    global _custom_on
    plain = False
    for attempt in range(4):
        try:
            return await call(text, reply_markup=markup, **kw)
        except RetryAfter as e:
            wait = e.retry_after
            await asyncio.sleep(getattr(wait, "total_seconds", lambda: wait)() + 1)
        except BadRequest as e:
            if plain:
                raise
            plain = True
            if "emoji" in str(e).lower():
                _custom_on = False
                log.warning("premium emoji rejected by Telegram, switched off: %s", e)
            text, markup = _strip_emoji(text), _strip_icons(markup)
        except TimedOut:
            # the message may already be delivered, so do not send it twice
            log.warning("send timed out")
            return None
        except NetworkError:
            if attempt == 3:
                raise
            await asyncio.sleep(1 + attempt)
    return None


def _width(text):
    """Length the way Telegram counts it."""
    return len(text.encode("utf-16-le")) // 2


def _chunks(text, limit=3500):
    """Split long HTML: open tags are closed at each cut and opened again after it."""
    parts, stack, part, size = [], [], [], 0

    def cut():
        nonlocal part, size
        if size:
            parts.append("".join(part) + "".join(f"</{name}>" for name, _ in reversed(stack)))
        part, size = [tag for _, tag in stack], 0

    for number, line in enumerate(text.split("\n")):
        if size and size + _width(re.sub(r"<[^<>]+>", "", line)) + 1 > limit:
            cut()
        elif number:
            part.append("\n")
            size += 1 if size else 0
        for token in re.findall(r"<[^<>]+>|&#?\w+;|[^<&]+|[<&]", line):
            tag = re.match(r"<(/?)([\w-]+)", token)
            if tag:
                if not tag[1]:
                    stack.append((tag[2], token))
                elif stack and stack[-1][0] == tag[2]:
                    stack.pop()
                part.append(token)
                continue
            entity = len(token) > 1 and token.startswith("&") and token.endswith(";")
            while not entity and size + _width(token) > limit:
                room = max(1, (limit - size) // 2 if _width(token) > len(token) else limit - size)
                part.append(token[:room])
                size += _width(token[:room])
                token = token[room:]
                cut()
            part.append(token)
            size += 1 if entity else _width(token)
    cut()
    return parts or [text]


async def reply_bq(message, text, reply_markup=None, **kw):
    parts = list(_chunks(text + footer()))
    sent = None
    for i, part in enumerate(parts):
        sent = await _deliver(message.reply_text, bq(part), reply_markup if i == len(parts) - 1 else None,
                              parse_mode=ParseMode.HTML, **kw)
    return sent


async def push(bot, chat_id, text, reply_markup=None):
    """Notification to any chat. Never raises; returns the sent message or None."""
    async def call(body, **kw):
        return await bot.send_message(chat_id, body, **kw)
    try:
        return await _deliver(call, bq(text + footer()), reply_markup, parse_mode=ParseMode.HTML)
    except TelegramError as e:
        log.debug("push to %s failed: %s", chat_id, e)
        return None


async def send_doc(bot, chat_id, document, caption, filename=None):
    async def call(cap, reply_markup=None):
        if hasattr(document, "seek"):
            document.seek(0)
        return await bot.send_document(chat_id, document=document, filename=filename,
                                       caption=cap, parse_mode=ParseMode.HTML)
    return await _deliver(call, bq(caption + footer()), None)


# ------------------------------ inline buttons ------------------------------
def btn(text, data, style=None, url=None):
    kw = {"style": style} if style else {}
    first, _, rest = text.partition(" ")
    hit = _EMOJI.get(first.rstrip("\ufe0f"))
    if _custom_on and hit and rest:
        kw["icon_custom_emoji_id"] = hit[1]
        text = rest
    if url:
        return InlineKeyboardButton(text, url=url, api_kwargs=kw)
    return InlineKeyboardButton(text, callback_data=data, api_kwargs=kw)


def confirm_kb(yes_data, no_data="menu_main"):
    return InlineKeyboardMarkup([[btn("✅ Yes, Confirm", yes_data, "danger"), btn("❌ Cancel", no_data, "primary")]])


def rating_row(code, up, down):
    return [btn(f"👍 {up}", f"rate_up_{code}"), btn(f"👎 {down}", f"rate_down_{code}")]


def main_inline(admin=False, vip=False):
    rows = [
        [btn("🎲 Generate", "gen_1", "success"), btn("📦 Bulk Generate", "bulk_menu", "primary")],
        [btn("💎 Paid Files", "shop_paid", "danger"), btn("🎁 Free Files", "shop_free", "primary")],
        [btn("💰 My Coins", "my_coins", "success"), btn("🤝 Refer and Earn", "refer", "primary")],
        [btn("🎯 Daily Bonus", "daily"), btn("🛍 My Purchases", "purchases")],
        [btn("👑 VIP" + (" (Active)" if vip else ""), "vip_info", "success" if vip else "primary")],
        [btn("🖥 Hosting", "hosting_menu", "primary"), btn("🛡 Add to Group", "group_add", "success")],
        [btn("💎 Premium Hosting", "pm_home_0", "success")],
        [btn("🎫 Support", "support", "primary"), btn("📨 My Tickets", "my_tickets")],
        [btn("🏆 Leaderboard", "leaderboard"), btn("🏷 Coupon", "coupon")],
        [btn("❓ Help", "help"), btn("ℹ About", "about")],
    ]
    if admin:
        rows.append([btn("👑 Admin Panel", "admin_panel", "danger")])
    return InlineKeyboardMarkup(rows)


def admin_inline():
    items = [
        [("📥 Add File", "add_file"), ("📋 File List", "file_list")],
        [("🗑 Delete File", "delete_file"), ("➕ Add Channel", "add_channel")],
        [("📃 Channel List", "list_channel"), ("➖ Remove Channel", "remove_channel")],
        [("✉ Send to User", "send_user"), ("📢 Broadcast", "broadcast")],
        [("📤 Post to Channels", "post_channels"), ("🔍 User Control", "user_control")],
        [("➕ Add Coins", "add_coins"), ("➖ Remove Coins", "remove_coins"), ("✏ Set Coins", "set_coins")],
        [("🚫 Ban", "ban"), ("✅ Unban", "unban")],
        [("👑 Grant VIP", "grant_vip"), ("🖥 Grant Hosting", "grant_hosting")],
        [("📈 Statistics", "stats"), ("📤 Export Users", "export_users")],
        [("🧾 Report CSV", "export_report"), ("❤ Health Check", "health")],
        [("🛠 Maintenance", "maintenance"), ("🔐 Force Join", "forcejoin")],
        [("📝 Set Welcome", "welcome"), ("🎁 Refer Bonus", "refer_bonus")],
        [("🎯 Daily Bonus", "daily_bonus"), ("🧹 Clear Requests", "clear_req")],
        [("💾 Backup", "backup"), ("♻ Restore", "restore")],
        [("🏷 Create Coupon", "create_coupon"), ("🎫 Tickets", "tickets")],
        [("📜 Admin Logs", "logs"), ("🚨 Abuse Reports", "abuse_reports")],
        [("🛡 Group Stats", "group_stats")],
    ]
    rows = [[btn(label, "admin_" + key, "primary") for label, key in row] for row in items]
    rows.append([btn("⬅ Main Menu", "menu_main", "danger")])
    return InlineKeyboardMarkup(rows)


# ------------------------------ reply keyboards ------------------------------
BACK = "⬅ Back"
CANCEL = "❌ Cancel"
MAIN_USER = [
    ["🎲 Generate", "📦 Bulk Generate"], ["🛒 Shop", "💰 My Coins"], ["🖥 Hosting Server", "🎁 Refer & Earn"],
    ["🛡 Group Guard", "🎫 Support"], ["💎 Premium Hosting"], ["ℹ Help"],
]
HOSTING_MENU = [["➕ Add Bot (Upload Zip)"], ["📂 My Hosted Bots", "💳 Buy Hosting Plan"], [BACK]]
ADMIN_CATEGORIES = [
    ["📁 File Menu", "👥 User Menu"], ["📢 Broadcast Menu", "🖥 Hosting Menu (Admin)"], ["🤖 Auto Reply", "🩺 Doctor"],
    ["⚙ Settings Menu", "📊 Stats & Logs"], [BACK + " to Main Menu"],
]
FILE_MENU = [["📥 Add File", "📋 File List"], ["🗑 Delete File"], [BACK]]
USER_MENU = [["➕ Add Coins", "➖ Remove Coins", "✏ Set Coins"], ["🚫 Ban User", "✅ Unban User"],
             ["🔍 User Control", "👑 Grant VIP", "🖥 Grant Hosting"], [BACK]]
BROADCAST_MENU = [["✉ Send Post to User"], ["📢 Broadcast Post", "📤 Post to Channels"],
                  ["➕ Add Channel", "📃 Channel List", "➖ Remove Channel"], [BACK]]
HOSTING_ADMIN_MENU = [["⏳ Pending Bot Approvals", "🤖 All Hosted Bots"], ["📶 Hosting Stats"], [BACK]]
SETTINGS_MENU = [["📝 Set Welcome", "🎁 Set Refer Bonus", "🎯 Set Daily Bonus"],
                 ["🛠 Maintenance ON/OFF", "🔐 Force Join ON/OFF"], ["💾 Backup Database", "♻ Restore Database"],
                 ["🏷 Create Coupon"], [BACK]]
STATS_MENU = [["📈 Statistics", "📜 Admin Logs"], ["📤 Export Users", "🧾 Export Report (CSV)"],
              ["🎫 Support Tickets", "❤ Health Check"], ["🛡 Group Guard Stats", "🚨 Abuse Reports"], [BACK]]
GROUP_MENU = [["➕ Add to Group", "📋 My Protected Groups"], [BACK]]


def kb(rows):
    return ReplyKeyboardMarkup(rows, resize_keyboard=True, is_persistent=True)


def main_kb(is_admin):
    rows = [r[:] for r in MAIN_USER]
    if is_admin:
        rows.append(["👑 Admin Panel"])
    return kb(rows)


def push_menu(context, name):
    stack = context.user_data.setdefault("menu_stack", ["main"])
    if stack[-1] != name:
        stack.append(name)


def pop_menu(context):
    stack = context.user_data.setdefault("menu_stack", ["main"])
    if len(stack) > 1:
        stack.pop()
    return stack[-1]


def reset_menu(context):
    context.user_data["menu_stack"] = ["main"]


MENU_KB = {
    "main": None, "hosting": kb(HOSTING_MENU), "admin": kb(ADMIN_CATEGORIES), "file": kb(FILE_MENU),
    "user": kb(USER_MENU), "broadcast": kb(BROADCAST_MENU), "hosting_admin": kb(HOSTING_ADMIN_MENU),
    "settings": kb(SETTINGS_MENU), "stats": kb(STATS_MENU), "group": kb(GROUP_MENU),
}
ALL_LABELS = {label for rows in (MAIN_USER, HOSTING_MENU, ADMIN_CATEGORIES, FILE_MENU, USER_MENU, BROADCAST_MENU,
              HOSTING_ADMIN_MENU, SETTINGS_MENU, STATS_MENU, GROUP_MENU) for row in rows for label in row}
ALL_LABELS |= {"👑 Admin Panel", CANCEL}
