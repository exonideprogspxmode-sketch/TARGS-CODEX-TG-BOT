"""Orders and money: payment requests, Stars, purchases, the admin's order center.

A payment request is written to the database first and delivered to the admin after that, so a
failed message, a wrong ADMIN_IDS value or a restart never loses it: it is retried until an admin
has it, and it is always listed under Orders.
"""
import os
import re
import html
import time
import hashlib
import secrets
import logging
from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import TelegramError
from targs import database, hosting_engine, interface, cloud_vault, live_console
from targs.database import DB, save, add_coins, add_hosting_seconds, grant_vip, is_vip, log_star_payment, coins_of
from targs.interface import pe, ff, btn, reply_bq, push, main_inline

log = logging.getLogger("targs_code_bot")

AMOUNTS = (10, 20, 30, 50, 100, 200, 500)          # taka
METHODS = {"bkash": "bKash", "nagad": "Nagad"}
NAMES = {**METHODS, "coin": "Shop Coins"}          # "coin": a hosting plan paid from the coin balance
TRX_RE = re.compile(r"[A-Z0-9]{8,20}")
NUMBER_RE = re.compile(r"(?:\+?88)?01[3-9]\d{8}")
MAX_PENDING = 3
OPEN_HOURS = 72              # how long a chosen amount waits for its TrxID, even across restarts
RESEND_SECONDS = 600         # an admin who could not be reached is tried again
REMIND_SECONDS = 6 * 3600    # one summary while requests are still waiting
PAGE = 8
ICON = {"pending": "⏳", "approved": "✅", "rejected": "❌", "reversed": "↩️"}
ADMIN_STATE = {}             # admin id -> "" when reachable, else the reason


def markup(*rows):
    return InlineKeyboardMarkup([list(r) for r in rows if r])


def is_admin(uid):
    return uid in database.ADMIN_IDS


def name_of(uid):
    p = DB["profiles"].get(str(uid), {})
    name = f"{p.get('first_name', '')} {p.get('last_name', '')}".strip()
    if p.get("username"):
        name = f"{name} @{p['username']}".strip()
    return name or "no name"


def day(ts):
    return time.strftime("%d %b %H:%M", time.localtime(ts or 0))


# ------------------------------ settings and prices ------------------------------
def pay():
    data = DB.setdefault("pay", {})
    data.setdefault("bkash", os.getenv("PAY_BKASH", "").strip())
    data.setdefault("nagad", os.getenv("PAY_NAGAD", "").strip())
    data.setdefault("rate", 0)          # shop coins per 1 taka; 0 = shop coins are not sold
    data.setdefault("requests", [])
    data.setdefault("next", 1)
    return data


def methods():
    return [m for m in METHODS if pay()[m]]


def wallets():
    found = [("p", "💎 Premium Coin (hosting)")]
    if pay()["rate"] > 0:
        found.append(("s", "💰 Shop Coin (paid files, VIP)"))
    return found


def coins_for(wallet, taka):
    if wallet == "p":
        return round(taka / hosting_engine.store()["tk_per_coin"], 6)
    return int(taka * pay()["rate"])


def unit(wallet):
    return "💎" if wallet == "p" else "hosting hours" if wallet == "h" else "Coins"


def what(r):
    """One short description of a request, for lists and cards."""
    if r["wallet"] == "h":
        return f"{r['label']} hosting ({r['price']} Coins)"
    return f"৳{r['taka']} {NAMES[r['method']]}"


def find(request_id):
    return next((r for r in pay()["requests"] if r["id"] == request_id), None)


def waiting():
    return [r for r in pay()["requests"] if r["status"] == "pending"]


# ------------------------------ purchase ledger ------------------------------
def record(kind, uid, item, paid):
    """Every purchase made with coins or codes, so it can be shown and restored later."""
    DB["orders"] = (DB["orders"] + [{"id": secrets.token_hex(6), "user": uid, "kind": kind, "item": str(item)[:80],
                                     "paid": str(paid), "ts": time.time()}])[-5000:]
    save()
    cloud_vault.poke()
    live_console.event("PURCHASE", [(f"user {uid}", name_of(uid)), (f"{kind}: {item}", f"paid {paid}")])


# ------------------------------ buying with bKash / Nagad ------------------------------
def open_order(uid):
    found = DB["pay_open"].get(str(uid))
    return found if found and time.time() - found.get("ts", 0) < OPEN_HOURS * 3600 else None


def forget_open(uid):
    if DB["pay_open"].pop(str(uid), None) is not None:
        save()


def _history_row():
    return [btn("📜 My Payments", "x_myp")]


async def pay_home(message, uid):
    if not methods():
        rows = [[btn("🎫 Support", "support", "primary")], _history_row()]
        if database.ADMIN_USERNAME:
            rows.insert(0, [InlineKeyboardButton("💬 Contact admin", url=f"https://t.me/{database.ADMIN_USERNAME}")])
        await reply_bq(message, f"{pe('💳')} <b>{ff('ADD MONEY')}</b>\n└── bKash/Nagad এখনো চালু হয়নি। Admin-কে জানান।",
                       reply_markup=InlineKeyboardMarkup(rows))
        return
    if len(wallets()) == 1:
        await pay_amounts(message, "p")
        return
    rows = [[btn(label, f"x_pw_{key}", "primary")] for key, label in wallets()]
    await reply_bq(message, f"{pe('💳')} <b>{ff('ADD MONEY')}</b>\n└── কী কিনবেন বেছে নিন",
                   reply_markup=InlineKeyboardMarkup(rows + [_history_row()]))


async def pay_amounts(message, wallet):
    buttons = [btn(f"৳{t} = {coins_for(wallet, t):g} {unit(wallet)}", f"x_pa_{wallet}_{t}", "success") for t in AMOUNTS]
    rows = [buttons[i:i + 2] for i in range(0, len(buttons), 2)] + [_history_row()]
    await reply_bq(message, f"{pe('💳')} <b>{ff('ADD MONEY')}</b>\n└── কত টাকা? নিচ থেকে বেছে নিন",
                   reply_markup=InlineKeyboardMarkup(rows))


async def pay_number(message, context, wallet, taka, method):
    uid, number = message.chat_id, pay()[method]
    saved = (open_order(uid) or {}).get("trx")
    order = {"wallet": wallet, "taka": taka, "method": method, "ts": time.time()}
    DB["pay_open"][str(uid)] = order
    save()
    context.user_data.update(state="await_x_trx", x_pay=dict(order))
    if saved:                                        # the TrxID was sent before the amount was chosen
        await submit(context, uid, message, order, saved)
        return
    await reply_bq(message, f"{pe('💳')} <b>{ff(METHODS[method].upper() + ' PAYMENT')}</b>\n"
                   f"① এই নম্বরে <b>Send Money</b> করুন:\n<code>{html.escape(number)}</code>\n"
                   f"② পরিমাণ: <b>৳{taka}</b> (পাবেন {coins_for(wallet, taka):g} {unit(wallet)})\n"
                   f"③ তারপর <b>Transaction ID (TrxID)</b> এখানে লিখে পাঠান\n\n"
                   f"<i>টাকা না পাঠিয়ে TrxID দিলে request বাতিল হবে। বন্ধ করতে /cancel</i>")


async def pay_submit(update, context, text):
    """A TrxID arrived. Returns after answering; the state stays until a valid one is sent."""
    uid, message = update.effective_user.id, update.message
    order = context.user_data.get("x_pay") or open_order(uid)
    if not order or "method" not in order:
        context.user_data["state"] = None
        await reply_bq(message, f"{pe('⚠️')} আবার 💳 Add Money থেকে শুরু করুন")
        return
    await submit(context, uid, message, order, text)


async def submit(context, uid, message, order, text):
    trx = re.sub(r"\s+", "", text or "").upper()
    if not TRX_RE.fullmatch(trx):
        await reply_bq(message, f"{pe('⚠️')} <b>TrxID ঠিক নেই</b>\n└── payment SMS থেকে শুধু TrxID কপি করে পাঠান (যেমন <code>BGH7X2K9QA</code>), অথবা /cancel")
        return
    data = pay()
    same = next((r for r in data["requests"] if r["trx"] == trx and r["status"] != "rejected"), None)
    if same:
        context.user_data.update(state=None, x_pay=None)
        forget_open(uid)
        if same["user"] == uid and same["status"] == "pending":
            await reply_bq(message, f"{pe('⏳')} এই TrxID আগেই জমা আছে\n└── Request #{same['id']} admin-এর অপেক্ষায়",
                           reply_markup=markup([btn("🔔 Admin-কে মনে করিয়ে দিন", f"x_remind_{same['id']}")]))
        else:
            await reply_bq(message, f"{pe('❌')} এই TrxID আগেই জমা হয়েছে। সমস্যা হলে 🎫 Support-এ জানান।")
        return
    if sum(1 for r in data["requests"] if r["user"] == uid and r["status"] == "pending") >= MAX_PENDING:
        context.user_data["state"] = None
        await reply_bq(message, f"{pe('⚠️')} আপনার {MAX_PENDING}টা request অপেক্ষায় আছে। admin দেখার পর আবার দিন।")
        return
    wallet, taka = order["wallet"], order["taka"]
    request = {"id": data["next"], "user": uid, "wallet": wallet, "taka": taka, "coins": coins_for(wallet, taka),
               "method": order["method"], "trx": trx, "status": "pending", "ts": time.time(), "notified": []}
    data["next"] += 1
    data["requests"].append(request)
    if len(data["requests"]) > 5000:
        old = next((r for r in data["requests"] if r["status"] != "pending"), None)
        if old:
            data["requests"].remove(old)
    context.user_data["state"] = None
    context.user_data.pop("x_pay", None)
    DB["pay_open"].pop(str(uid), None)
    database.flush()                                 # on disk before anything can fail
    cloud_vault.poke()
    reached = await tell_admins(context.bot, request)
    live_console.event("NEW PAYMENT REQUEST", [
        (f"#{request['id']} Tk {taka} {METHODS[request['method']]}", f"user {uid} {name_of(uid)}"),
        ("saved to database", "waiting for approval"),
        ("admin message", f"delivered to {len(reached)}" if reached else "NOT delivered, will retry")])
    rows = [_history_row()]
    note = "└── admin টাকা মিলিয়ে দেখলেই coin যোগ হবে, আপনি মেসেজ পাবেন"
    if not reached:
        note = ("├── admin-এর কাছে মেসেজ এখনই পৌঁছায়নি, তবে request জমা আছে\n"
                "└── বট বারবার পাঠাবে। জরুরি হলে Request নম্বরটা admin-কে জানান")
        if database.ADMIN_USERNAME:
            rows.insert(0, [InlineKeyboardButton("💬 Contact admin", url=f"https://t.me/{database.ADMIN_USERNAME}")])
    await reply_bq(message, f"{pe('✅')} <b>{ff('REQUEST RECEIVED')}</b>\n├── Request #{request['id']}\n"
                   f"├── ৳{taka}, TrxID <code>{trx}</code>\n{note}", reply_markup=InlineKeyboardMarkup(rows))


def looks_like_trx(text):
    value = text.strip().upper()
    # same length range submit() actually accepts (TRX_RE); a longer TrxID sent before "Add
    # Money" was opened used to be silently ignored here even though submit() would take it.
    if not TRX_RE.fullmatch(value) or sum(c.isdigit() for c in value) < 1:
        return ""
    if sum(c.isalpha() for c in value) < 3:
        return ""
    if value in DB["coupons"] or value in hosting_engine.store()["codes"]:
        return ""
    return value


async def maybe_trx(update, context, text):
    """A bare TrxID with no open step (after a restart, or sent too early) must not be thrown away."""
    uid, message = update.effective_user.id, update.message
    trx = looks_like_trx(text)
    if not trx or not methods():
        return False
    order = open_order(uid)
    if order and "method" in order:
        await submit(context, uid, message, order, trx)
        return True
    DB["pay_open"][str(uid)] = {"trx": trx, "ts": time.time()}
    save()
    await reply_bq(message, f"{pe('💳')} <b>এটা কি payment-এর TrxID?</b>\n├── <code>{trx}</code>\n"
                   "└── হ্যাঁ হলে নিচে চাপুন, তারপর কত টাকা পাঠিয়েছেন বেছে নিন। Coupon বা code হলে 🏷 Coupon ব্যবহার করুন",
                   reply_markup=markup([btn("✅ হ্যাঁ, payment", "x_pay", "success")], _history_row()))
    return True


async def plan_request(bot, message, uid, label):
    """A hosting plan bought with coins: recorded and sent to the admin, who approves it with one tap."""
    if label not in database.HOSTING_PLANS:
        await reply_bq(message, f"{pe('❌')} Plan not found")
        return
    hours, price = database.HOSTING_PLANS[label]
    if coins_of(uid) < price:
        await reply_bq(message, f"{pe('⚠️')} Coin কম আছে\n├── লাগবে {price}, আছে {coins_of(uid)}\n└── 💳 Add Money থেকে নিন")
        return
    data = pay()
    if any(r["user"] == uid and r["wallet"] == "h" and r["status"] == "pending" for r in data["requests"]):
        await reply_bq(message, f"{pe('⏳')} আপনার একটা plan request আগেই অপেক্ষায় আছে", reply_markup=markup(_history_row()))
        return
    request = {"id": data["next"], "user": uid, "wallet": "h", "taka": 0, "coins": hours, "price": price, "label": label,
               "method": "coin", "trx": f"PLAN{int(time.time())}", "status": "pending", "ts": time.time(), "notified": []}
    data["next"] += 1
    data["requests"].append(request)
    database.flush()
    cloud_vault.poke()
    reached = await tell_admins(bot, request)
    live_console.event("NEW PLAN REQUEST", [(f"#{request['id']} {what(request)}", f"user {uid} {name_of(uid)}"),
                                            ("admin message", "delivered" if reached else "NOT delivered, will retry")])
    await reply_bq(message, f"{pe('✅')} <b>{ff('REQUEST RECEIVED')}</b>\n├── Request #{request['id']}: {html.escape(what(request))}\n"
                   "└── admin approve করলে coin কাটা হবে আর সময় যোগ হবে", reply_markup=markup(_history_row()))


# ------------------------------ telling the admin ------------------------------
def admin_card(request):
    uid = request["user"]
    phone = DB.get("phones", {}).get(str(uid), {})
    extra = f"├── Phone: {html.escape(phone['phone'])} ({html.escape(phone.get('country', ''))})\n" if phone else ""
    if request["wallet"] == "h":
        check = f"└── ⚠️ Approve করলে user-এর {request['price']} Coins কাটা হবে (আছে {coins_of(uid)})"
        ref = ""
    else:
        check = f"└── ⚠️ আগে নিজের {NAMES[request['method']]} app-এ TrxID আর টাকা মিলিয়ে নিন"
        ref = f"├── TrxID: <code>{request['trx']}</code>\n"
    return (f"{pe('💳')} <b>Payment request #{request['id']}</b> {ICON[request['status']]} {request['status']}\n"
            f"├── User: <code>{uid}</code> {html.escape(name_of(uid))}\n{extra}"
            f"├── {html.escape(what(request))}, {day(request['ts'])}\n{ref}"
            f"├── Gives: {request['coins']:g} {unit(request['wallet'])}\n{check}")


def review_kb(request):
    rid, status = request["id"], request["status"]
    first = {"pending": [btn("✅ Approve", f"x_aok_{rid}", "success"), btn("❌ Reject", f"x_ano_{rid}", "danger")],
             "rejected": [btn("♻ Re-open", f"x_areopen_{rid}", "primary")],
             "approved": [btn("↩ Reverse", f"x_arev_{rid}", "danger")]}.get(status, [])
    return markup(first, [btn("👤 Buyer", f"x_abuyer_{request['user']}"), btn("🧾 Orders", "x_aord")])


async def tell_admins(bot, request):
    """Send the card to every admin who has not had it yet. Returns the admins who now have it."""
    have = set(request.get("notified", []))
    for admin in database.ADMIN_IDS:
        if admin not in have and await push(bot, admin, admin_card(request), review_kb(request)):
            have.add(admin)
    request["notified"] = sorted(have)
    request["tried_at"] = time.time()
    save()
    return [a for a in have if a in database.ADMIN_IDS]


async def retry_delivery(bot, now=None):
    """Nothing waits unseen: unsent payments and tickets go out again, old ones are reminded."""
    now = now or time.time()
    admins = database.ADMIN_IDS
    pending = waiting()
    for request in pending:
        if not admins <= set(request.get("notified", [])) and now - request.get("tried_at", 0) >= RESEND_SECONDS:
            if await tell_admins(bot, request):
                live_console.event("DELIVERY RETRY", [(f"payment #{request['id']}", "admin has it now")])
    for ticket in DB["tickets"]:
        if ticket.get("status") == "open" and "notified" in ticket and not ticket["notified"] \
                and now - ticket.get("tried_at", 0) >= RESEND_SECONDS:
            ticket["tried_at"] = now
            for admin in admins:
                text = (f"{pe('🎫')} <b>Ticket #{ticket['id']}</b>\n├── User: <code>{ticket['user']}</code>\n"
                        f"└── {html.escape(ticket['text'][:1500])}")
                if await push(bot, admin, text, markup([btn("↩ Reply", f"x_atr_{ticket['id']}", "success")])):
                    ticket["notified"].append(admin)
            save()
    old = [r for r in pending if now - r["ts"] >= REMIND_SECONDS]
    if old and now - DB.get("pay_reminded", 0) >= REMIND_SECONDS:
        DB["pay_reminded"] = now
        save()
        for admin in admins:
            await push(bot, admin, f"{pe('⏰')} <b>{len(old)}টা payment অপেক্ষায় আছে</b>\n└── Orders খুলে Approve বা Reject করুন",
                       markup([btn("🧾 Orders", "x_aord", "success")]))


async def retry_job(context):
    await retry_delivery(context.bot)


async def check_admins(bot):
    """A wrong id in ADMIN_IDS is silent otherwise: say so in the terminal and to the admins who do work."""
    for admin in database.ADMIN_IDS:
        try:
            await bot.get_chat(admin)
            ADMIN_STATE[admin] = ""
        except TelegramError as e:
            ADMIN_STATE[admin] = str(e)
    bad = [a for a, why in ADMIN_STATE.items() if why]
    if bad:
        log.warning("admin id cannot be reached: %s. Check ADMIN_IDS in .env and press Start in the bot.",
                    ", ".join(map(str, bad)))
        for admin in set(database.ADMIN_IDS) - set(bad):
            await push(bot, admin, f"{pe('⚠️')} <b>Admin ID-তে মেসেজ যাচ্ছে না</b>\n├── "
                       + ", ".join(f"<code>{a}</code>" for a in bad) + "\n└── .env-এর ADMIN_IDS ঠিক করুন, বা ওই account থেকে /start দিন")
    return bad


async def admin_notice(message):
    count = len(waiting())
    if count:
        await reply_bq(message, f"{pe('🔔')} <b>{count}টা payment আপনার অপেক্ষায়</b>",
                       reply_markup=markup([btn("🧾 Orders খুলুন", "x_aord", "success")]))


# ------------------------------ approve, reject, undo ------------------------------
def _move_coins(request, sign):
    if request["wallet"] == "h":
        add_coins(request["user"], -sign * request["price"])
        add_hosting_seconds(request["user"], sign * int(request["coins"] * 3600))
    elif request["wallet"] == "p":
        hosting_engine.add_premium_coins(request["user"], sign * request["coins"])
    else:
        add_coins(request["user"], sign * int(request["coins"]))


async def decide(bot, request_id, approve, by):
    """(done, line for the admin). Credit and status are written together, so it cannot pay twice."""
    request = find(request_id)
    if not request or request["status"] != "pending":
        return False, f"Already {request['status']}" if request else "Request not found"
    if approve and request["wallet"] == "h" and coins_of(request["user"]) < request["price"]:
        return False, f"User has only {coins_of(request['user'])} Coins, the plan costs {request['price']}"
    request.update(status="approved" if approve else "rejected", by=by, done=time.time())
    if approve:
        _move_coins(request, 1)
    database.admin_log(by, f"payment #{request_id} {request['status']} {request['taka']}tk")
    database.flush()
    cloud_vault.poke()
    if approve:
        note = (f"{pe('✅')} <b>{ff('PAYMENT APPROVED')}</b>\n├── Request #{request_id}: {html.escape(what(request))}\n"
                f"└── Added: {request['coins']:g} {unit(request['wallet'])}")
    else:
        note = (f"{pe('❌')} <b>{ff('PAYMENT REJECTED')}</b>\n├── Request #{request_id}: {html.escape(what(request))}\n"
                f"├── Ref: <code>{request['trx']}</code>\n└── তথ্য মিলিয়ে আবার দিন, বা 🎫 Support-এ screenshot পাঠান")
    reached = await push(bot, request["user"], note)
    live_console.event(f"PAYMENT {request['status'].upper()}", [
        (f"#{request_id} {what(request)}", f"user {request['user']}"),
        ("user message", "delivered" if reached else "not delivered, visible in My Payments")])
    extra = "" if reached else " (user-কে মেসেজ যায়নি; My Payments-এ দেখতে পাবেন)"
    return True, f"Request #{request_id} {request['status']}{extra}"


async def pay_decide(update, context, request_id, approve):
    q = update.callback_query
    done, line = await decide(context.bot, request_id, approve, q.from_user.id)
    if not done:
        await q.answer(line, show_alert=True)
        return
    await reply_bq(q.message, f"{pe('✅' if approve else '❌')} {line}",
                   reply_markup=markup([btn("⏳ Next", "x_alist_pending_0"), btn("🧾 Orders", "x_aord")]))


def reopen(request_id, by):
    request = find(request_id)
    if not request or request["status"] != "rejected":
        return False
    if any(r["trx"] == request["trx"] and r["status"] != "rejected" for r in pay()["requests"]):
        return False                                  # the same TrxID is already in use by another request
    request.update(status="pending", by=by)
    database.admin_log(by, f"payment #{request_id} re-opened")
    database.flush()
    cloud_vault.poke()
    return True


async def reverse(bot, request_id, by):
    """Take back a wrong approval. A balance never goes below zero."""
    request = find(request_id)
    if not request or request["status"] != "approved":
        return False
    request.update(status="reversed", by=by, done=time.time())
    _move_coins(request, -1)
    database.admin_log(by, f"payment #{request_id} reversed")
    database.flush()
    cloud_vault.poke()
    await push(bot, request["user"], f"{pe('↩')} Payment #{request_id} বাতিল করা হয়েছে\n└── সমস্যা মনে হলে 🎫 Support-এ জানান")
    return True


# ------------------------------ what the user sees ------------------------------
async def my_payments(message, uid):
    mine = [r for r in pay()["requests"] if r["user"] == uid][-8:]
    lines = [f"├── {ICON[r['status']]} #{r['id']} {html.escape(what(r))} <code>{r['trx']}</code> {r['status']}"
             for r in reversed(mine)]
    lines += [f"├── ⭐ {p['stars']} Stars, {html.escape(str(p['kind']))}, {day(p['ts'])}"
              for p in [p for p in DB["star_payments"] if p["user"] == uid][-5:]]
    lines += [f"├── 🛍 {html.escape(o['kind'])}: {html.escape(o['item'])} ({html.escape(o['paid'])})"
              for o in [o for o in DB["orders"] if o["user"] == uid][-5:]]
    rows = [[btn(f"🔔 #{r['id']} মনে করিয়ে দিন", f"x_remind_{r['id']}")] for r in mine if r["status"] == "pending"]
    rows.append([btn("💳 Add Money", "x_pay", "success")])
    await reply_bq(message, f"{pe('📜')} <b>{ff('MY PAYMENTS')}</b>\n" + ("\n".join(lines) if lines else "└── এখনো কোনো request নেই"),
                   reply_markup=InlineKeyboardMarkup(rows))


async def remind(bot, message, uid, request_id):
    request = find(request_id)
    if not request or request["user"] != uid or request["status"] != "pending":
        await reply_bq(message, f"{pe('ℹ️')} এই request আর অপেক্ষায় নেই। 📜 My Payments দেখুন।")
        return
    if time.time() - request.get("reminded_at", 0) < 3600:
        await reply_bq(message, f"{pe('⏳')} কিছুক্ষণ আগেই মনে করানো হয়েছে। ১ ঘণ্টা পর আবার পারবেন।")
        return
    request["reminded_at"], request["notified"] = time.time(), []
    reached = await tell_admins(bot, request)
    await reply_bq(message, f"{pe('🔔')} Admin-কে আবার পাঠানো হয়েছে" if reached else
                   f"{pe('⚠️')} এখন পাঠানো গেল না, বট আবার চেষ্টা করবে")


# ------------------------------ admin order center ------------------------------
def buyers():
    """Everyone who ever sent money, a payment request or bought anything. Newest first."""
    found = {}

    def row(uid, ts):
        item = found.setdefault(int(uid), {"user": int(uid), "taka": 0, "stars": 0, "items": 0, "pending": 0, "last": 0})
        item["last"] = max(item["last"], ts or 0)
        return item

    for r in pay()["requests"]:
        item = row(r["user"], r["ts"])
        item["taka"] += r["taka"] if r["status"] == "approved" else 0
        item["pending"] += r["status"] == "pending"
    for p in DB["star_payments"]:
        row(p["user"], p["ts"])["stars"] += p["stars"]
    for o in DB["orders"]:
        row(o["user"], o["ts"])["items"] += 1
    for key, codes in DB["purchases"].items():
        if codes:
            item = row(key, 0)
            item["items"] = max(item["items"], len(codes))
    for key, until in DB["vip"].items():
        row(key, 0)
    return sorted(found.values(), key=lambda i: (i["pending"], i["last"]), reverse=True)


def summary():
    requests = pay()["requests"]
    counts = {s: sum(1 for r in requests if r["status"] == s) for s in ICON}
    today = time.time() - 86400
    return {**counts, "buyers": len(buyers()),
            "taka": sum(r["taka"] for r in requests if r["status"] == "approved"),
            "today": sum(r["taka"] for r in requests if r["status"] == "approved" and r.get("done", 0) >= today),
            "stars": sum(p["stars"] for p in DB["star_payments"])}


async def center(message):
    s = summary()
    await reply_bq(message, f"{pe('🧾')} <b>{ff('ORDERS AND BUYERS')}</b>\n"
                   f"├── ⏳ Waiting: {s['pending']}\n├── ✅ Approved: {s['approved']}, ❌ Rejected: {s['rejected']}\n"
                   f"├── 💵 Total ৳{s['taka']} (২৪ ঘণ্টায় ৳{s['today']}), ⭐ {s['stars']} Stars\n└── 👥 Buyers: {s['buyers']}",
                   reply_markup=markup(
                       [btn(f"⏳ Waiting ({s['pending']})", "x_alist_pending_0", "success")],
                       [btn("✅ Approved", "x_alist_approved_0"), btn("❌ Rejected", "x_alist_rejected_0")],
                       [btn("📜 All Requests", "x_alist_all_0"), btn("👥 All Buyers", "x_abuyers_0", "primary")],
                       [btn("🔎 Search", "x_afind"), btn("⭐ Check Stars", "x_astars")],
                       [btn("⚙ bKash / Nagad", "x_apay"), btn("🔄 Refresh", "x_aord")]))


def _pager(prefix, page, total):
    row = []
    if page > 0:
        row.append(btn("◀ Prev", f"{prefix}_{page - 1}"))
    if (page + 1) * PAGE < total:
        row.append(btn("Next ▶", f"{prefix}_{page + 1}"))
    return row


async def request_list(message, status, page):
    items = [r for r in reversed(pay()["requests"]) if status in ("all", r["status"])]
    rows = [[btn(f"{ICON[r['status']]} #{r['id']} {what(r)[:22]} {name_of(r['user'])[:20]}", f"x_aview_{r['id']}")]
            for r in items[page * PAGE:(page + 1) * PAGE]]
    rows += [_pager(f"x_alist_{status}", page, len(items)), [btn("🧾 Orders", "x_aord")]]
    await reply_bq(message, f"{pe('📜')} <b>{ff(status.upper())}</b>\n└── {len(items)}টা request" +
                   ("। একটায় চাপুন" if items else ""), reply_markup=markup(*rows))


async def request_view(message, request_id):
    request = find(request_id)
    if not request:
        await reply_bq(message, f"{pe('❌')} Request not found")
        return
    await reply_bq(message, admin_card(request), reply_markup=review_kb(request))


async def buyer_list(message, page):
    items = buyers()
    rows = [[btn(f"{'⏳' if i['pending'] else '👤'} {name_of(i['user'])[:22]} · ৳{i['taka']}" +
                 (f" ⭐{i['stars']}" if i["stars"] else ""), f"x_abuyer_{i['user']}")]
            for i in items[page * PAGE:(page + 1) * PAGE]]
    rows += [_pager("x_abuyers", page, len(items)), [btn("📄 Download full list", "x_abfile"), btn("🧾 Orders", "x_aord")]]
    await reply_bq(message, f"{pe('👥')} <b>{ff('ALL BUYERS')}</b>\n└── {len(items)} জন" +
                   ("। বিস্তারিত দেখতে চাপুন" if items else ""), reply_markup=markup(*rows))


def buyer_text(uid):
    key = str(uid)
    profile = DB["profiles"].get(key, {})
    phone = DB.get("phones", {}).get(key, {})
    premium = hosting_engine.store()["users"].get(key, {})
    vip = DB["vip"].get(key, 0)
    requests = [r for r in pay()["requests"] if r["user"] == uid]
    stars = [p for p in DB["star_payments"] if p["user"] == uid]
    orders = [o for o in DB["orders"] if o["user"] == uid]
    files = [DB["files"].get(c, {}).get("name", c) for c in DB["purchases"].get(key, [])]
    lines = [f"{pe('👤')} <b>{html.escape(name_of(uid))}</b>",
             f"├── ID: <code>{uid}</code>" + (" 🚫 banned" if uid in DB["banned"] else ""),
             f"├── Phone: {html.escape(phone.get('phone', 'not shared'))} {html.escape(phone.get('country', ''))}",
             f"├── Joined: {day(profile.get('first_seen'))}, last seen {day(profile.get('last_seen'))}",
             f"├── Coins: {coins_of(uid)}, 💎 {premium.get('coins', 0):g}",
             f"├── VIP: {'until ' + day(vip) if vip > time.time() else 'no'}",
             f"├── Hosting time left: {database.hosting_seconds_of(uid) // 3600}h",
             f"├── Paid: ৳{sum(r['taka'] for r in requests if r['status'] == 'approved')}, ⭐ {sum(p['stars'] for p in stars)}"]
    lines += [f"├── {ICON[r['status']]} #{r['id']} {html.escape(what(r))} <code>{r['trx']}</code> {day(r['ts'])}"
              for r in requests[-10:]]
    lines += [f"├── ⭐ {p['stars']} {html.escape(str(p['kind']))} {html.escape(str(p['label']))} {day(p['ts'])}" for p in stars[-5:]]
    lines += [f"├── 🛍 {html.escape(o['kind'])}: {html.escape(o['item'])} ({html.escape(o['paid'])}) {day(o['ts'])}"
              for o in orders[-10:]]
    lines.append(f"└── Files bought: {html.escape(', '.join(map(str, files[-15:])) or 'none')}")
    return "\n".join(lines)


async def buyer_view(message, uid):
    pending = [r for r in pay()["requests"] if r["user"] == uid and r["status"] == "pending"]
    rows = [[btn(f"⏳ Request #{r['id']} {what(r)[:30]}", f"x_aview_{r['id']}", "success")] for r in pending[:5]]
    rows += [[btn("➕ Coins", f"x_aucoins_{uid}", "primary"), btn("👑 VIP 30d", f"x_auvip_{uid}", "primary")],
             [btn("💬 Message", f"x_aumsg_{uid}"), btn("✅ Unban" if uid in DB["banned"] else "🚫 Ban", f"x_auban_{uid}", "danger")],
             [btn("👥 All Buyers", "x_abuyers_0"), btn("🧾 Orders", "x_aord")]]
    await reply_bq(message, buyer_text(uid), reply_markup=markup(*rows))


async def buyers_file(bot, chat_id):
    text = "\n\n".join(re.sub(r"<[^<>]+>", "", buyer_text(i["user"])) for i in buyers()) or "No buyers yet."
    await bot.send_document(chat_id, document=html.unescape(text).encode("utf-8"), filename="targs_buyers.txt",
                            caption="👥 All buyers. Keep it private.")


async def search(message, query):
    query = query.strip()
    upper = re.sub(r"\s+", "", query).upper().lstrip("#")
    hits = [r for r in pay()["requests"] if r["trx"] == upper or str(r["id"]) == upper or str(r["user"]) == upper]
    for request in hits[-5:]:
        await reply_bq(message, admin_card(request), reply_markup=review_kb(request))
    uid = database.find_by_username(query) if query.startswith("@") else int(upper) if upper.isdigit() else None
    if uid and (str(uid) in DB["profiles"] or uid in DB["users"]):
        await buyer_view(message, uid)
    elif not hits:
        await reply_bq(message, f"{pe('🔎')} কিছু পাওয়া যায়নি\n└── TrxID, request নম্বর, user ID বা @username দিন",
                       reply_markup=markup([btn("🔎 Search", "x_afind"), btn("🧾 Orders", "x_aord")]))


async def admin_action(update, context, parts):
    """Buttons of the order center. Returns False when the button is not one of ours."""
    q = update.callback_query
    uid, message, action = q.from_user.id, q.message, parts[1]
    number = int(parts[-1]) if parts[-1].isdigit() else 0
    if action == "aord":
        await center(message)
    elif action == "alist":
        await request_list(message, parts[2] if parts[2] in ICON else "all", number)
    elif action == "aview":
        await request_view(message, number)
    elif action in ("aok", "ano"):
        await pay_decide(update, context, number, action == "aok")
    elif action == "areopen":
        if reopen(number, uid):
            await request_view(message, number)
        else:
            await q.answer("Cannot re-open this request", show_alert=True)
    elif action == "arev":
        await reply_bq(message, f"{pe('⚠️')} Request #{number} বাতিল করলে দেওয়া coin ফেরত কাটা হবে",
                       reply_markup=markup([btn("✅ Yes, reverse", f"x_arevyes_{number}", "danger"), btn("🧾 Orders", "x_aord")]))
    elif action == "arevyes":
        if await reverse(context.bot, number, uid):
            await request_view(message, number)
        else:
            await q.answer("Only an approved request can be reversed", show_alert=True)
    elif action == "abuyers":
        await buyer_list(message, number)
    elif action == "abuyer":
        await buyer_view(message, number)
    elif action == "abfile":
        await buyers_file(context.bot, message.chat_id)
    elif action == "afind":
        context.user_data["state"] = "await_x_find"
        await reply_bq(message, f"{pe('🔎')} TrxID, request নম্বর, user ID বা @username পাঠান। বন্ধ করতে /cancel")
    elif action == "astars":
        await stars_report(context.bot, message)
    elif action == "acredit":
        await claim_stars(context.bot, message, parts[2], uid)
    elif action in ("aucoins", "aumsg"):
        context.user_data.update(state="await_x_ucoins" if action == "aucoins" else "await_x_umsg", x_target=number)
        await reply_bq(message, f"{pe('✏️')} " + ("কত coin যোগ হবে? (কমাতে -50)" if action == "aucoins" else "User-কে কী লিখবেন?")
                       + " বন্ধ করতে /cancel")
    elif action == "auvip":
        grant_vip(number, database.VIP_DAYS)
        record("vip", number, f"{database.VIP_DAYS} days", "given by admin")
        database.admin_log(uid, f"vip {number}")
        await push(context.bot, number, f"{pe('👑')} VIP চালু হয়েছে, {database.VIP_DAYS} দিন")
        await buyer_view(message, number)
    elif action == "auban":
        if number in DB["banned"]:
            DB["banned"].remove(number)
        elif not is_admin(number):
            DB["banned"].append(number)
        database.admin_log(uid, f"ban toggle {number}")
        database.flush()
        cloud_vault.poke()
        await buyer_view(message, number)
    else:
        return False
    return True


async def admin_text(update, context, state, text):
    """Typed answers for the order center. Returns False when the state is not ours."""
    uid, message = update.effective_user.id, update.message
    target = context.user_data.get("x_target")
    if state == "await_x_find":
        context.user_data["state"] = None
        await search(message, text)
    elif state == "await_x_ucoins":
        if not re.fullmatch(r"-?\d{1,7}", text) or not target:
            await reply_bq(message, f"{pe('⚠️')} শুধু সংখ্যা পাঠান, না হলে /cancel")
            return True
        context.user_data["state"] = None
        balance = add_coins(target, int(text))
        database.admin_log(uid, f"coins {target} {text}")
        database.flush()
        cloud_vault.poke()
        await push(context.bot, target, f"{pe('💰')} Coins: {int(text):+d}\n└── Balance: {balance}")
        await buyer_view(message, target)
    elif state == "await_x_umsg":
        context.user_data["state"] = None
        sent = target and await push(context.bot, target, f"{pe('💬')} <b>Admin</b>\n└── {html.escape(text[:1500])}")
        await reply_bq(message, f"{pe('✅')} পাঠানো হয়েছে" if sent else f"{pe('❌')} পাঠানো গেল না (user বট block করে থাকতে পারে)")
    else:
        return False
    return True


# ------------------------------ Telegram Stars ------------------------------
def credit_stars(uid, kind, label, stars, payload, charge):
    """Give what was paid for, once per charge id. Returns (text, keyboard) for the buyer."""
    if any(p.get("charge_id") == charge for p in DB["star_payments"]):
        return None, None
    text = keyboard = None
    if kind == "pcoins" and label in ("1", "5"):
        balance = hosting_engine.add_premium_coins(uid, int(label))
        text = f"{pe('💎')} Paid: {stars} Stars\n└── Premium wallet: {balance:.3f} 💎"
    elif kind == "vip":
        grant_vip(uid, database.VIP_DAYS)
        text = f"{pe()} <b>{ff('VIP ACTIVATED')}</b>\n├── Paid: {stars} Stars\n└── Days: {database.VIP_DAYS}"
        keyboard = main_inline(is_admin(uid), True)
    elif kind == "coins" and label in database.STAR_COIN_PACKS:
        coins, _ = database.STAR_COIN_PACKS[label]
        balance = add_coins(uid, coins)
        text = f"{pe()} <b>{ff('COINS ADDED')}</b>\n├── Paid: {stars} Stars\n├── +{coins} Coins\n└── Balance: {balance}"
        keyboard = main_inline(is_admin(uid), is_vip(uid))
    elif kind == "hosting" and label in database.STAR_HOSTING_PLANS:
        hours, _ = database.STAR_HOSTING_PLANS[label]
        left = add_hosting_seconds(uid, int(hours * 3600))
        text = f"{pe()} <b>{ff('HOSTING TIME ADDED')}</b>\n├── Paid: {stars} Stars\n└── Wallet now: {left // 3600}h {(left % 3600) // 60}m"
        keyboard = interface.kb(interface.HOSTING_MENU)
    log_star_payment(uid, kind, label, stars, payload, charge)  # flushes the credit and the receipt in one write
    cloud_vault.poke()
    live_console.event("STARS PAYMENT", [(f"{stars} Stars, {kind} {label}", f"user {uid} {name_of(uid)}"),
                                         ("credited", "receipt saved")])
    return text, keyboard


def _short(charge):
    return hashlib.sha1(charge.encode()).hexdigest()[:12]


async def unclaimed_stars(bot):
    """Stars that Telegram received but the bot never credited (it was off for more than a day)."""
    seen = {p.get("charge_id") for p in DB["star_payments"]}
    incoming, refunded, offset = {}, set(), 0
    while offset < 5000:
        batch = (await bot.get_star_transactions(offset=offset, limit=100)).transactions
        for tx in batch:
            if getattr(tx, "receiver", None) is not None:
                refunded.add(tx.id)
            source = getattr(tx, "source", None)
            user, payload = getattr(source, "user", None), getattr(source, "invoice_payload", None)
            if user is not None and payload and tx.id not in seen:
                incoming[tx.id] = {"charge": tx.id, "user": user.id, "stars": tx.amount, "payload": payload}
        if len(batch) < 100:
            break
        offset += 100
    return [v for k, v in incoming.items() if k not in refunded]


async def stars_report(bot, message):
    try:
        found = await unclaimed_stars(bot)
    except (TelegramError, AttributeError) as e:
        await reply_bq(message, f"{pe('❌')} Stars হিসাব আনা গেল না: {html.escape(str(e)[:150])}")
        return
    if not found:
        await reply_bq(message, f"{pe('✅')} সব Stars payment-এর হিসাব মিলেছে", reply_markup=markup([btn("🧾 Orders", "x_aord")]))
        return
    lines = [f"├── {f['stars']} ⭐ {html.escape(f['payload'])} user <code>{f['user']}</code>" for f in found[:8]]
    rows = [[btn(f"✅ Credit {f['stars']}⭐ to {f['user']}", f"x_acredit_{_short(f['charge'])}", "success")] for f in found[:8]]
    await reply_bq(message, f"{pe('⚠️')} <b>{len(found)}টা Stars payment বটে যোগ হয়নি</b>\n" + "\n".join(lines) +
                   "\n└── আগে হাতে দিয়ে না থাকলে Credit চাপুন", reply_markup=markup(*rows, [btn("🧾 Orders", "x_aord")]))


async def claim_stars(bot, message, short, by):
    try:
        found = next((f for f in await unclaimed_stars(bot) if _short(f["charge"]) == short), None)
    except (TelegramError, AttributeError):
        found = None
    if not found:
        await reply_bq(message, f"{pe('ℹ️')} এটা আগেই যোগ হয়েছে, বা আর পাওয়া যাচ্ছে না")
        return
    kind, _, label = found["payload"].partition(":")
    text, keyboard = credit_stars(found["user"], kind, label, found["stars"], found["payload"], found["charge"])
    database.admin_log(by, f"credit stars {found['user']} {found['stars']}")
    if text:
        await push(bot, found["user"], text, keyboard)
    await reply_bq(message, f"{pe('✅')} Credited", reply_markup=markup([btn("⭐ Check again", "x_astars"), btn("🧾 Orders", "x_aord")]))
