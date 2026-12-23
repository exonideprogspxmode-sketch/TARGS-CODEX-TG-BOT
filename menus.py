"""
Nested reply-keyboard navigation (v9.0). Tap a category -> see that
category's buttons -> "Back" at the bottom returns to the previous screen.
The Admin Panel entry is always the last row of the main keyboard for admins.
"""
from telegram import ReplyKeyboardMarkup

BACK="⬅ Back"

MAIN_USER=[["🎲 Generate","📦 Bulk Generate"],
           ["🛒 Shop","💰 My Coins"],
           ["🖥 Hosting Server","🎁 Refer & Earn"],
           ["🎫 Support","ℹ Help"]]

HOSTING_MENU=[["➕ Add Bot (Upload Zip)"],
              ["📂 My Hosted Bots","💳 Buy Hosting Plan"],
              [BACK]]

ADMIN_CATEGORIES=[["📁 File Menu","👥 User Menu"],
                   ["📢 Broadcast Menu","🖥 Hosting Menu (Admin)"],
                   ["⚙ Settings Menu","📊 Stats & Logs"],
                   [BACK+" to Main Menu"]]

# v9.1: every sub-menu button now carries a matching emoji, same as the
# top-level MAIN_USER/HOSTING_MENU/ADMIN_CATEGORIES rows always did - a
# consistent "premium" look everywhere instead of only on the first screen.
# IMPORTANT: these exact strings are matched literally in handlers.py
# (ADMIN_SIMPLE_STATES keys + the `if text==...` checks in handle_menu_text)
# - change a label in BOTH places together or that button will stop working.
FILE_MENU=[["📥 Add File","📋 File List"],["🗑 Delete File"],[BACK]]
USER_MENU=[["➕ Add Coins","➖ Remove Coins","✏ Set Coins"],["🚫 Ban User","✅ Unban User"],
           ["🔍 User Control","👑 Grant VIP","🖥 Grant Hosting"],[BACK]]
BROADCAST_MENU=[["✉ Send Post to User"],["📢 Broadcast Post","📤 Post to Channels"],
                ["➕ Add Channel","📃 Channel List","➖ Remove Channel"],[BACK]]
HOSTING_ADMIN_MENU=[["⏳ Pending Bot Approvals","🤖 All Hosted Bots"],["📶 Hosting Stats"],[BACK]]
SETTINGS_MENU=[["📝 Set Welcome","🎁 Set Refer Bonus","🎯 Set Daily Bonus"],
               ["🛠 Maintenance ON/OFF","🔐 Force Join ON/OFF"],
               ["💾 Backup Database","♻ Restore Database"],["🏷 Create Coupon"],[BACK]]
STATS_MENU=[["📈 Statistics","📜 Admin Logs"],["📤 Export Users","🧾 Export Report (CSV)"],
            ["🎫 Support Tickets","❤ Health Check"],[BACK]]

def kb(rows): return ReplyKeyboardMarkup(rows,resize_keyboard=True,is_persistent=True)

def main_kb(is_admin):
    rows=[r[:] for r in MAIN_USER]
    if is_admin: rows.append(["👑 Admin Panel"])
    return kb(rows)

def push(context,name):
    stack=context.user_data.setdefault("menu_stack",["main"])
    stack.append(name)

def pop(context):
    stack=context.user_data.setdefault("menu_stack",["main"])
    if len(stack)>1: stack.pop()
    return stack[-1]

def reset(context):
    context.user_data["menu_stack"]=["main"]

MENU_KB={
    "main":None,  # filled in per-call since it depends on is_admin
    "hosting":kb(HOSTING_MENU),
    "admin":kb(ADMIN_CATEGORIES),
    "file":kb(FILE_MENU),
    "user":kb(USER_MENU),
    "broadcast":kb(BROADCAST_MENU),
    "hosting_admin":kb(HOSTING_ADMIN_MENU),
    "settings":kb(SETTINGS_MENU),
    "stats":kb(STATS_MENU),
}
