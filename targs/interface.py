"""Premium emoji, tree-style message layout, keyboards and safe sending."""
import os
import html
import re
import json
import unicodedata
import asyncio
import logging
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, ReplyKeyboardMarkup
from telegram.constants import ParseMode
from telegram.error import BadRequest, NetworkError, RetryAfter, TelegramError, TimedOut
from targs.database import BASE_DIR, BRAND, DEVELOPER, USE_PREMIUM_EMOJI

log = logging.getLogger("targs_code_bot")

# ------------------------------ premium emoji ------------------------------
# Telegram rule: a custom emoji must wrap a real emoji. Each id is therefore
# used only together with the emoji it was made for (from emoji.json).
_EMOJI = {}
_custom_on = USE_PREMIUM_EMOJI


def load_emoji_map():
    _EMOJI.clear()
    try:
        with open(os.path.join(BASE_DIR, "assets", "emoji.json"), encoding="utf-8") as fh:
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


# ------------------------------ tree layout ------------------------------
TREE_ON = os.getenv("TREE_STYLE", "1") != "0"
WRAP = 36                  # visible characters that fit one line of a phone chat
_CHILD = ("│ └─● ", "   └─● ", "│  └─● ")
_HEADS = ("┌─● ", "├─● ", "└─● ", "├── ", "└── ", "├ ", "└ ")
_PIECES = re.compile(r"<[^<>]+>|&#?\w+;| +|[^<>& ]+|[<>&]")


def _cells(word):
    """Roughly how wide a word looks: vowel signs sit on their letter, emoji take two places."""
    return sum(0 if unicodedata.category(c) in ("Mn", "Me", "Cf") else 2 if ord(c) >= 0x1F000 else 1 for c in word)


def _wrap(line, width=WRAP):
    """Break a long line at spaces, never inside a tag, a copyable code or a link."""
    rows, row, size, locked, space = [], [], 0, 0, ""
    for piece in _PIECES.findall(line):
        if piece.startswith("<") and piece.endswith(">") and len(piece) > 1:
            locked += -1 if piece.startswith(("</code", "</a")) else 1 if re.match(r"<(?:code|a)[ >]", piece) else 0
            row.append(space + piece)
            space = ""
        elif piece.isspace():
            space = piece
        else:
            wide = 1 if piece.startswith("&") else _cells(piece)
            counted = row and row[-1].strip().isdigit()      # "১ ঘণ্টা" and "24 hours" stay together
            if size and space and not locked and not counted and size + len(space) + wide > width:
                rows.append("".join(row))
                row, size, space = [], 0, ""
            row.append(space + piece)
            size += len(space) + wide
            space = ""
    rows.append("".join(row) + space)
    return rows


def treeify(text):
    """Every message as one unbroken tree: ┌─● first branch, ├─● the next ones, └─● the last.

    A line indented as "│ └─●" is the explanation under the branch above it. Blank lines keep the trunk,
    long lines continue beside it, and code blocks stay exactly as they are.
    """
    if not TREE_ON:
        return text
    nodes, inside = [], 0          # node: [kind, text, explanations]
    for line in text.split("\n"):
        opens = len(re.findall(r"<(?:pre)[ >]", line)) - len(re.findall(r"</pre>", line))
        if inside > 0 or line.lstrip().startswith("<pre"):
            nodes.append(["code", line, []])
            inside += opens
            continue
        inside += opens
        if not line.strip() or line.strip() == "│":
            nodes.append(["blank", "", []])
        elif line.startswith(_CHILD) and nodes and nodes[-1][0] == "branch":
            nodes[-1][2].append(line.split("└─● ", 1)[1])
        else:
            for head in _HEADS:
                if line.startswith(head):
                    line = line[len(head):]
                    break
            nodes.append(["branch", line, []])
    while nodes and nodes[0][0] == "blank":
        nodes.pop(0)
    while nodes and nodes[-1][0] == "blank":
        nodes.pop()
    branches = [i for i, node in enumerate(nodes) if node[0] == "branch"]
    out = []
    for i, (kind, body, notes) in enumerate(nodes):
        if kind == "code":
            out.append(body)
            continue
        if kind == "blank":
            out.append("│" if branches and i < branches[-1] else "")
            continue
        last = i == branches[-1]
        head = "└─● " if last else "┌─● " if i == branches[0] else "├─● "
        trunk = "   " if last else "│ "
        for n, row in enumerate(_wrap(body)):
            out.append((head if n == 0 else trunk + ("   " if notes == [] else "│  ")) + row)
        for note in notes:
            for n, row in enumerate(_wrap(note, WRAP - 5)):
                out.append(trunk + ("└─● " if n == 0 else "    ") + row)
    return "\n".join(out)


def guide(labels):
    """The buttons of a menu as a tree: each one with what happens when it is pressed."""
    items = [(label, MEANING[label]) for label in labels if label in MEANING]
    out = []
    for i, (label, why) in enumerate(items):
        last = i == len(items) - 1
        out.append(f"{'└' if last else '├'}─● {html.escape(label)}\n{'   ' if last else '│ '}└─● {why}")
    return "\n".join(out)


def command_tree(commands):
    out = []
    for i, (command, why) in enumerate(commands):
        last = i == len(commands) - 1
        out.append(f"{'└' if last else '├'}─● /{command}\n{'   ' if last else '│ '}└─● {why}")
    return "\n".join(out)


def flat(rows):
    return [label for row in rows for label in row]


def menu_text(title, name):
    """Heading of a sub menu plus the guide to its buttons."""
    rows = MENU_ROWS.get(name)
    body = guide(flat(rows)) if rows else "└── Pick an option"
    return f"{title}\n{body}"


async def reply_bq(message, text, reply_markup=None, **kw):
    parts = list(_chunks(treeify(text) + footer()))
    sent = None
    for i, part in enumerate(parts):
        sent = await _deliver(message.reply_text, bq(part), reply_markup if i == len(parts) - 1 else None,
                              parse_mode=ParseMode.HTML, **kw)
    return sent


async def edit_bq(message, text, reply_markup=None):
    """Replace a message's text in place; send a new one when Telegram cannot edit it."""
    try:
        return await _deliver(message.edit_text, bq(treeify(text) + footer()), reply_markup, parse_mode=ParseMode.HTML)
    except BadRequest as e:
        if "not modified" in str(e).lower():
            return message
    except (TelegramError, AttributeError) as e:
        log.debug("edit failed: %s", e)
    return await reply_bq(message, text, reply_markup=reply_markup)


async def push(bot, chat_id, text, reply_markup=None):
    """Notification to any chat. Never raises; returns the sent message or None.

    If Telegram refuses the message because of its buttons (e.g. "Reply markup is too
    long" - too many or too long URL buttons), the text is still delivered without them,
    so the user is never left with nothing at all.
    """
    async def call(body, **kw):
        return await bot.send_message(chat_id, body, **kw)
    try:
        return await _deliver(call, bq(treeify(text) + footer()), reply_markup, parse_mode=ParseMode.HTML)
    except BadRequest as e:
        if reply_markup is None:
            log.warning("push to %s failed: %s", chat_id, e)
            return None
        log.warning("push to %s: buttons refused (%s), resending as plain text", chat_id, e)
        try:
            return await _deliver(call, bq(treeify(text) + footer()), None, parse_mode=ParseMode.HTML)
        except TelegramError as e2:
            log.warning("push to %s failed even without buttons: %s", chat_id, e2)
            return None
    except TelegramError as e:
        log.warning("push to %s failed: %s", chat_id, e)
        return None


async def send_doc(bot, chat_id, document, caption, filename=None):
    async def call(cap, reply_markup=None):
        if hasattr(document, "seek"):
            document.seek(0)
        return await bot.send_document(chat_id, document=document, filename=filename,
                                       caption=cap, parse_mode=ParseMode.HTML)
    return await _deliver(call, bq(treeify(caption) + footer()), None)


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
        [btn("💳 Add Money", "x_pay", "success"), btn("🆕 New Files", "x_new", "primary")],
        [btn("📘 Guide", "x_guide")],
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
    rows = [[btn("🧾 Orders & Buyers", "x_aord", "success")]]
    rows += [[btn(label, "admin_" + key, "primary") for label, key in row] for row in items]
    rows.append([btn("💳 Payments", "x_apay", "success"), btn("☁ Firebase", "x_afb"), btn("📱 Phone Verify", "x_aphone")])
    rows.append([btn("⬅ Main Menu", "menu_main", "danger")])
    return InlineKeyboardMarkup(rows)


# ------------------------------ reply keyboards ------------------------------
BACK = "⬅ Back"
CANCEL = "❌ Cancel"
MAIN_USER = [
    ["🎲 Generate", "📦 Bulk Generate"], ["🛒 Shop", "💰 My Coins"], ["🖥 Hosting Server", "🎁 Refer & Earn"],
    ["💳 Add Money", "🆕 New Files"], ["🛡 Group Guard", "🎫 Support"], ["💎 Premium Hosting"], ["📘 Guide", "ℹ Help"],
]
HOSTING_MENU = [["➕ Add Bot (Upload Zip)"], ["📂 My Hosted Bots", "💳 Buy Hosting Plan"], ["📦 Sample Bot", "📘 Guide"], [BACK]]
ADMIN_CATEGORIES = [
    ["📁 File Menu", "👥 User Menu"], ["📢 Broadcast Menu", "🖥 Hosting Menu (Admin)"], ["🤖 Auto Reply", "🩺 Doctor"],
    ["⚙ Settings Menu", "📊 Stats & Logs"], ["🧾 Orders & Buyers", "💳 Payments"], [BACK + " to Main Menu"],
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


MENU_ROWS = {"main": MAIN_USER, "hosting": HOSTING_MENU, "admin": ADMIN_CATEGORIES, "file": FILE_MENU,
             "user": USER_MENU, "broadcast": BROADCAST_MENU, "hosting_admin": HOSTING_ADMIN_MENU,
             "settings": SETTINGS_MENU, "stats": STATS_MENU, "group": GROUP_MENU}
# what each button does, shown under it in every menu
MEANING = {
    "🎲 Generate": "একটা নতুন device profile বানিয়ে দেবে", "📦 Bulk Generate": "একসাথে অনেকগুলো profile দেবে",
    "🛒 Shop": "ফ্রি ও পেইড ফাইলের তালিকা খুলবে", "💰 My Coins": "আপনার coin আর রেফার লিংক দেখাবে",
    "🖥 Hosting Server": "নিজের Telegram বট চালানোর মেনু", "🎁 Refer & Earn": "বন্ধু আনলে দুজনেই coin পাবেন",
    "💳 Add Money": "bKash/Nagad দিয়ে coin কিনুন", "🆕 New Files": "নতুন আর জনপ্রিয় ফাইল",
    "🛡 Group Guard": "আপনার group থেকে spam সরাবে", "🎫 Support": "admin-কে সমস্যা লিখে পাঠান",
    "💎 Premium Hosting": "যেকোনো project চালান, coin দিয়ে", "📘 Guide": "ধাপে ধাপে বাংলায় শেখাবে",
    "ℹ Help": "সব command ও তার কাজ", "👑 Admin Panel": "শুধু admin: বট চালানোর সব কাজ",
    "➕ Add Bot (Upload Zip)": "বটের zip আপলোড করে চালু করুন", "📂 My Hosted Bots": "আপনার বটগুলো: চালু, বন্ধ, log",
    "💳 Buy Hosting Plan": "হোস্টিংয়ের সময় কিনুন", "📦 Sample Bot": "চেষ্টা করার জন্য নমুনা বট",
    "📁 File Menu": "ফাইল যোগ, দেখা, মোছা", "👥 User Menu": "coin, ban, VIP, user খোঁজা",
    "📢 Broadcast Menu": "সবাইকে মেসেজ, channel যোগ/বাদ", "🖥 Hosting Menu (Admin)": "বট অনুমোদন ও হোস্টিং হিসাব",
    "🤖 Auto Reply": "আপনি না থাকলে নিজে উত্তর দেবে", "🩺 Doctor": "বটের সব কিছু পরীক্ষা করবে",
    "⚙ Settings Menu": "বোনাস, welcome, backup, maintenance", "📊 Stats & Logs": "হিসাব, log, ticket, রিপোর্ট",
    "🧾 Orders & Buyers": "সব payment, approve/reject, সব ক্রেতা", "💳 Payments": "bKash/Nagad নম্বর ও coin-এর দাম",
    "📥 Add File": "বিক্রি বা ফ্রি করার নতুন ফাইল দিন", "📋 File List": "সব ফাইল ও তাদের লিংক",
    "🗑 Delete File": "ফাইল মুছুন", "➕ Add Coins": "কোনো user-কে coin দিন", "➖ Remove Coins": "coin কেটে নিন",
    "✏ Set Coins": "coin ঠিক একটা সংখ্যায় বসান", "🚫 Ban User": "user-কে বন্ধ করুন", "✅ Unban User": "আবার চালু করুন",
    "🔍 User Control": "একজন user-এর সব তথ্য", "👑 Grant VIP": "বিনা দামে VIP দিন", "🖥 Grant Hosting": "হোস্টিং সময় দিন",
    "✉ Send Post to User": "একজনকে পোস্ট পাঠান", "📢 Broadcast Post": "সব user-কে পোস্ট", "📤 Post to Channels": "সব channel-এ পোস্ট",
    "➕ Add Channel": "join করা বাধ্যতামূলক channel যোগ", "📃 Channel List": "channel-গুলো ও তাদের অবস্থা",
    "➖ Remove Channel": "channel বাদ দিন", "⏳ Pending Bot Approvals": "অনুমোদনের অপেক্ষায় থাকা বট",
    "🤖 All Hosted Bots": "সবার বট", "📶 Hosting Stats": "হোস্টিংয়ের হিসাব", "📝 Set Welcome": "স্বাগত লেখা বদলান",
    "🎁 Set Refer Bonus": "রেফারে কত coin", "🎯 Set Daily Bonus": "দৈনিক কত coin",
    "🛠 Maintenance ON/OFF": "কাজ চলাকালে বট বন্ধ রাখুন", "🔐 Force Join ON/OFF": "channel join বাধ্যতামূলক কি না",
    "💾 Backup Database": "ডাটার কপি ফাইল হিসেবে নিন", "♻ Restore Database": "আগের কপি থেকে ফিরিয়ে আনুন",
    "🏷 Create Coupon": "coin দেওয়ার code বানান", "📈 Statistics": "user, ফাইল, coin-এর হিসাব", "📜 Admin Logs": "admin কী কী করেছে",
    "📤 Export Users": "user ID-র তালিকা", "🧾 Export Report (CSV)": "সব user-এর রিপোর্ট ফাইল",
    "🎫 Support Tickets": "user-দের সমস্যা ও উত্তর", "❤ Health Check": "বটের অবস্থা", "🛡 Group Guard Stats": "group সুরক্ষার হিসাব",
    "🚨 Abuse Reports": "spam রিপোর্ট", "➕ Add to Group": "বটকে group-এ যোগ করুন", "📋 My Protected Groups": "আপনার group-গুলো",
    BACK: "আগের মেনুতে ফিরবে", BACK + " to Main Menu": "প্রথম মেনুতে ফিরবে", CANCEL: "চলমান কাজ বাতিল",
}
USER_COMMANDS = (("start", "মেইন মেনু খুলবে"), ("help", "সব command ও বাটনের কাজ"), ("myorders", "আপনার payment ও কেনাকাটা"),
                 ("verify", "ফোন নম্বর verify করা"), ("removephone", "নম্বর মুছে ফেলা"), ("id", "আপনার Telegram ID"),
                 ("groupsettings", "group-এর ভিতরে: সুরক্ষা সেটিং"), ("cancel", "চলমান ধাপ বাতিল"),
                 ("ping", "বট চালু আছে কি না"), ("paysupport", "payment নিয়ে সমস্যা"))
ADMIN_COMMANDS = (("admin", "admin panel"), ("orders", "সব payment ও ক্রেতা"), ("order", "খুঁজুন: /order TrxID বা user ID"),
                  ("report", "আজকের হিসাব"), ("firebase", "cloud ডাটাবেসের অবস্থা"), ("assistant", "নিজে থেকে উত্তর"),
                  ("doctor", "সব পরীক্ষা"), ("links", "সব লিংক-পদ্ধতির অবস্থা"),
                  # these two already worked when typed, but were missing here, so they never
                  # showed up in the bot's "/" command menu or in /help for admins
                  ("closeticket", "/closeticket ID [উত্তর] - টিকেট বন্ধ করুন"),
                  ("refund", "/refund user_id charge_id - Stars রিফান্ড"))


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
