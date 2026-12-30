"""Firebase Realtime Database: full backup, self restore and console control.

Two ways of working, picked by itself:
  private   the database rules are locked and firebase-key.json is present: everything below
  sealed    the database is open to everyone: only an encrypted backup is kept, under /targs_sealed.
            Strangers cannot read or forge it (they could still delete it), and nothing is obeyed from there.
Private layout under /targs:
  vault/users/u<id>   everything about one person (JSON text), vault/store/<name> everything shared
  vault/meta          which bot and which database copy wrote the vault
  users, payments, buyers, tickets, stats, status   readable views for the Firebase console
  admin/control       two-way settings,   admin/commands   one-off orders typed in the console
Hosted bot tokens, project variables, user code and auto-reply chats are never uploaded.
"""
import os
import re
import json
import time
import html
import hmac
import zlib
import asyncio
import base64
import hashlib
import logging
import secrets
import threading
import collections
import urllib.error
import urllib.parse
import urllib.request
from targs import database
from targs import live_console
from targs.database import DB, save
from targs.interface import pe, push

log = logging.getLogger("targs_code_bot")

# ========================= Firebase Realtime Database =========================
# Plain HTTPS with a service-account key: no extra library. Layout under /targs:
#   users, payments, tickets, stats, status   written by the bot
#   admin/control                            two-way settings
#   admin/commands                           one-off orders typed in the console
CLOUD = {"token": "", "expires": 0.0, "state": "off", "detail": "", "last_sync": 0.0, "checked": 0.0, "warned": 0.0}
_uploaded = {}                               # path -> digest of what the cloud already has
_wake = None                                 # set when the console changes something


class CloudError(Exception):
    pass


def cloud_key_path():
    return os.getenv("FIREBASE_KEY_FILE", "").strip() or os.path.join(database.BASE_DIR, "firebase-key.json")


def cloud_url():
    url = os.getenv("FIREBASE_URL", "").strip()
    if not url:
        try:
            with open(os.path.join(database.BASE_DIR, "google-services.json"), encoding="utf-8") as fh:
                url = json.load(fh)["project_info"]["firebase_url"]
        except (OSError, ValueError, KeyError, TypeError):
            url = ""
    url = url.rstrip("/")
    local = url.startswith("http://127.0.0.1:")          # only for tests
    return url if url.startswith("https://") or local else ""


def has_key():
    return os.path.isfile(cloud_key_path())


def cloud_configured():
    """A database address is enough (google-services.json or FIREBASE_URL); the key is optional."""
    return bool(cloud_url())


# ------------------------------ sealing: encryption for a database others can read ------------------------------
def _keys():
    """Made from the bot token (or VAULT_SECRET), so the backup opens again after all local files are lost."""
    secret = (os.getenv("VAULT_SECRET", "").strip() or database.BOT_TOKEN).encode()
    return tuple(hmac.new(secret, label, hashlib.sha256).digest() for label in (b"targs-vault-enc", b"targs-vault-mac"))


def _xor(data, key, nonce):
    stream = hashlib.shake_256(key + nonce).digest(len(data))
    return (int.from_bytes(data, "big") ^ int.from_bytes(stream, "big")).to_bytes(len(data), "big")


def seal(name, text):
    """Compress, encrypt and sign one value. The name is signed too, so values cannot be swapped around."""
    enc, mac = _keys()
    nonce = secrets.token_bytes(16)
    body = _xor(zlib.compress(text.encode()), enc, nonce)
    tag = hmac.new(mac, name.encode() + b"\0" + nonce + body, hashlib.sha256).digest()
    return base64.b64encode(nonce + body + tag).decode()


def unseal(name, blob):
    """The text back, or ValueError when it was changed by anyone else."""
    enc, mac = _keys()
    try:
        raw = base64.b64decode(blob, validate=True)
        nonce, body, tag = raw[:16], raw[16:-32], raw[-32:]
        if len(raw) < 49 or not hmac.compare_digest(tag, hmac.new(mac, name.encode() + b"\0" + nonce + body,
                                                                  hashlib.sha256).digest()):
            raise ValueError("not sealed by this bot")
        return zlib.decompress(_xor(body, enc, nonce)).decode()
    except (TypeError, zlib.error, UnicodeDecodeError) as e:
        raise ValueError(str(e))


def _blind(name):
    """A node name that tells a stranger nothing (no user ids)."""
    return hmac.new(_keys()[1], name.encode(), hashlib.sha256).hexdigest()[:24]


def _sealed_root():
    return "targs_sealed/" + _blind("bot:" + database.BOT_TOKEN.split(":")[0])


def _der(data, at):
    """(tag, content, end) of one DER element."""
    tag, size = data[at], data[at + 1]
    at += 2
    if size & 0x80:
        count = size & 0x7F
        size = int.from_bytes(data[at:at + count], "big")
        at += count
    return tag, data[at:at + size], at + size


def _rsa_key(pem):
    """(modulus, private exponent) from a PKCS#8 private key."""
    der = base64.b64decode("".join(line for line in pem.splitlines() if "-----" not in line))
    _, outer, _ = _der(der, 0)
    _, _, at = _der(outer, 0)                 # version
    _, _, at = _der(outer, at)                # algorithm
    _, wrapped, _ = _der(outer, at)
    _, inner, _ = _der(wrapped, 0)
    _, _, at = _der(inner, 0)                 # version
    _, n, at = _der(inner, at)
    _, _, at = _der(inner, at)                # public exponent
    _, d, _ = _der(inner, at)
    return int.from_bytes(n, "big"), int.from_bytes(d, "big")


def rs256(pem, message):
    """RSASSA-PKCS1-v1_5 with SHA-256, so no crypto library has to be installed on the phone."""
    n, d = _rsa_key(pem)
    size = (n.bit_length() + 7) // 8
    info = bytes.fromhex("3031300d060960864801650304020105000420") + hashlib.sha256(message).digest()
    block = b"\x00\x01" + b"\xff" * (size - len(info) - 3) + b"\x00" + info
    return pow(int.from_bytes(block, "big"), d, n).to_bytes(size, "big")


def _b64(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=")


def _new_token():
    try:
        with open(cloud_key_path(), encoding="utf-8") as fh:
            key = json.load(fh)
        uri = key.get("token_uri") or "https://oauth2.googleapis.com/token"
        now = int(time.time())
        claims = {"iss": key["client_email"], "aud": uri, "iat": now, "exp": now + 3600,
                  "scope": "https://www.googleapis.com/auth/userinfo.email https://www.googleapis.com/auth/firebase.database"}
        unsigned = b".".join(_b64(json.dumps(part).encode()) for part in ({"alg": "RS256", "typ": "JWT"}, claims))
        assertion = unsigned + b"." + _b64(rs256(key["private_key"], unsigned))
    except (OSError, ValueError, KeyError, IndexError, TypeError) as e:
        raise CloudError(f"firebase-key.json cannot be used ({type(e).__name__}). Download a new key from Firebase.")
    body = urllib.parse.urlencode({"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                                   "assertion": assertion.decode()}).encode()
    try:
        with urllib.request.urlopen(urllib.request.Request(uri, data=body), timeout=20) as reply:
            answer = json.load(reply)
    except urllib.error.HTTPError as e:
        raise CloudError(f"Google refused the key (HTTP {e.code}). Check the phone's date and time, or make a new key.")
    except (OSError, ValueError) as e:
        raise CloudError(f"cannot reach Google ({type(e).__name__})")
    CLOUD.update(token=answer["access_token"], expires=time.time() + int(answer.get("expires_in", 3600)) - 120)


def _call(method, path, value=None, auth=None, query=""):
    """One REST request. Raises CloudError; never puts a token in the message."""
    if auth is None:
        auth = has_key()
    for attempt in (1, 2):
        headers = {"Content-Type": "application/json"}
        if auth:
            if time.time() >= CLOUD["expires"]:
                _new_token()
            headers["Authorization"] = "Bearer " + CLOUD["token"]
        data = None if method in ("GET", "DELETE") else json.dumps(value).encode()
        request = urllib.request.Request(f"{cloud_url()}/{path}.json{query}", data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=20) as reply:
                return json.load(reply)
        except urllib.error.HTTPError as e:
            if e.code == 401 and auth and attempt == 1:
                CLOUD["expires"] = 0.0
                continue
            raise CloudError(f"Firebase answered HTTP {e.code} for {path}")
        except (OSError, ValueError) as e:
            raise CloudError(f"cannot reach Firebase ({type(e).__name__})")


def public_access():
    """What a stranger can do with /targs without any key: "", "read", "write" or "read and write"."""
    found = []
    for word, method, path in (("read", "GET", "targs/admin"), ("write", "PUT", "targs/admin/probe")):
        try:
            _call(method, path, True, auth=False)
        except CloudError as e:
            if "HTTP 401" in str(e) or "HTTP 403" in str(e):
                continue
            raise
        found.append(word)
    if "write" in found:
        try:
            _call("DELETE", "targs/admin/probe")
        except CloudError:
            pass
    return " and ".join(found)


RULES_HELP = ('Firebase console > Realtime Database > Rules:\n{"rules": {".read": false, ".write": false}}\n'
              "তারপর Publish চাপুন। বট তার key দিয়ে ঠিকই কাজ করবে।")


async def _tell_admins(bot, text):
    for admin in database.ADMIN_IDS:
        await push(bot, admin, text)


async def cloud_safe(bot, force=False):
    """Choose private or sealed mode, or say why neither works. Re-checked every 15 minutes."""
    if not cloud_configured():
        CLOUD.update(state="off", detail="FIREBASE_URL or google-services.json is missing")
        return False
    age = time.time() - CLOUD["checked"]
    if not force and CLOUD["state"] == "on" and age < 900:
        return True
    if not force and CLOUD["state"] == "locked" and age < 300:
        return False
    try:
        open_to = await asyncio.to_thread(public_access)
        usable = has_key() or open_to == "read and write"
        if usable and not open_to:
            await asyncio.to_thread(_call, "GET", "targs/status")    # proves the key is accepted
    except CloudError as e:
        CLOUD.update(state="error", detail=str(e))
        return False
    CLOUD["checked"] = time.time()
    if not usable:
        CLOUD.update(state="locked", detail="the rules are locked and there is no firebase-key.json")
        return False
    sealed = bool(open_to)
    if sealed != CLOUD.get("sealed"):
        _uploaded.clear()
    CLOUD.update(state="on", sealed=sealed, detail=f"anyone on the internet can {open_to} this database" if sealed else "")
    if sealed and DB.get("fb_sealed_told") != cloud_url():
        DB["fb_sealed_told"] = cloud_url()
        save()
        await _warn_open(bot, open_to)
    return True


async def _warn_open(bot, open_to):
    """Say once what an open database means, and whether readable data is already lying in it."""
    try:
        nodes = await asyncio.to_thread(_call, "GET", "targs", query="?shallow=true") or {}
    except CloudError:
        nodes = {}
    readable = sorted(set(nodes) & {"users", "buyers", "payments", "tickets", "vault"})
    text = (f"{pe('☁️')} <b>Firebase চালু: encrypted backup</b>\n"
            f"Database সবার জন্য খোলা (যে কেউ {open_to} করতে পারে)\n"
            "তাই বট শুধু encrypt করা backup রাখছে: অন্য কেউ পড়তে বা নকল করতে পারবে না, তবে মুছে দিতে পারবে\n"
            "Console থেকে control আর পড়ার মতো তালিকা পেতে rules বন্ধ করে firebase-key.json দিন")
    if readable:
        text += f"\n🚨 আগের পড়া-যায় এমন ডাটা আছে: /targs/{', '.join(readable)}. Console থেকে মুছে দিন"
    await _tell_admins(bot, text)


def _user_rows():
    wallets = DB.get("premium", {}).get("users", {})
    rows = {}
    for uid in DB["users"]:
        key = str(uid)
        profile = DB["profiles"].get(key, {})
        phone = DB.get("phones", {}).get(key, {})
        rows[key] = {
            "name": f"{profile.get('first_name', '')} {profile.get('last_name', '')}".strip(),
            "username": profile.get("username", ""), "language": profile.get("lang", ""),
            "first_seen": int(profile.get("first_seen", 0)), "last_seen": int(profile.get("last_seen", 0)),
            "coins": DB["coins"].get(key, 0), "premium_coins": round(wallets.get(key, {}).get("coins", 0), 3),
            "vip_until": int(DB["vip"].get(key, 0)), "banned": uid in DB["banned"],
            "phone": phone.get("phone", ""), "country": phone.get("country", ""),
        }
    return rows


def _snapshot():
    payments = {str(r["id"]): dict(r, ts=int(r["ts"])) for r in DB.get("pay", {}).get("requests", [])}
    tickets = {str(t["id"]): t for t in DB["tickets"]}
    from targs import order_desk
    buyers = {f"u{b['user']}": dict(b, name=order_desk.name_of(b["user"]), last=int(b["last"])) for b in order_desk.buyers()}
    return {"users": _user_rows(), "payments": payments, "tickets": tickets, "buyers": buyers}


def _stats(users):
    countries = collections.Counter(u["country"] for u in users.values() if u["country"])
    return {"users": len(users), "verified": sum(countries.values()), "countries": dict(countries),
            "open_tickets": sum(1 for t in DB["tickets"] if t.get("status") == "open"),
            "pending_payments": sum(1 for r in DB.get("pay", {}).get("requests", []) if r["status"] == "pending")}


async def upload(everything=False):
    """Send only what changed since the last upload."""
    if everything:
        _uploaded.clear()
    snapshot = _snapshot()
    sent = 0
    for node, rows in snapshot.items():
        changed = {}
        for key, row in rows.items():
            digest = hashlib.sha1(json.dumps(row, sort_keys=True, default=str).encode()).digest()
            if _uploaded.get((node, key)) != digest:
                changed[key] = (row, digest)
        keys = list(changed)
        for at in range(0, len(keys), 300):
            part = keys[at:at + 300]
            await asyncio.to_thread(_call, "PATCH", f"targs/{node}", {k: changed[k][0] for k in part})
            _uploaded.update({(node, k): changed[k][1] for k in part})
            sent += len(part)
    await asyncio.to_thread(_call, "PATCH", "targs/status", {"online_at": int(time.time()), "version": database.VERSION})
    await asyncio.to_thread(_call, "PUT", "targs/stats", _stats(snapshot["users"]))
    CLOUD["last_sync"] = time.time()
    return sent


# ------------------------------ vault: full backup and self restore ------------------------------
USER_MAPS = ("profiles", "coins", "vip", "purchases", "hosting_seconds", "referrals", "referred_by", "last_daily",
             "used_coupons", "phones", "streak", "join_requests")
USER_LISTS = ("users", "banned", "trial_used", "subs")
JOINED = ("purchases", "used_coupons", "referrals", "join_requests")     # lists that are added together
SHARED = ("files", "channels", "welcome", "refer_bonus", "daily_bonus", "maintenance", "force_join", "phone_mode",
          "total_generated", "pay", "star_payments", "orders", "tickets", "next_ticket_id", "next_bot_id", "coupons",
          "ratings", "groups", "user_groups", "abuse_reports", "logs")


def _premium():
    store = DB.setdefault("premium", {})
    for key, value in (("users", {}), ("codes", {}), ("bots", {}), ("tk_per_coin", 10), ("hours_per_coin", 24)):
        store.setdefault(key, value)
    return store


def _everyone():
    ids = {int(u) for u in DB["users"]}
    for keys in (DB["coins"], DB["vip"], DB["purchases"], DB["hosting_seconds"], _premium()["users"]):
        ids |= {int(k) for k in keys if str(k).lstrip("-").isdigit()}
    return ids


def user_record(uid):
    key = str(uid)
    record = {name: DB[name][key] for name in USER_MAPS if key in DB.get(name, {})}
    record["in"] = [name for name in USER_LISTS if uid in DB.get(name, [])]
    wallet = _premium()["users"].get(key)
    if wallet:
        record["premium"] = wallet
    return record


def apply_user(uid, record):
    """Put one person's saved data back. The saved balances win; bought items are added together."""
    key = str(uid)
    for name in USER_MAPS:
        if name not in record:
            continue
        value, local = record[name], DB.setdefault(name, {}).get(key)
        if name in JOINED and isinstance(value, list):
            value = value + [x for x in (local or []) if x not in value]
        DB[name][key] = value
    for name in record.get("in", []):
        if name in USER_LISTS and uid not in DB.setdefault(name, []):
            DB[name].append(uid)
    if record.get("premium"):
        _premium()["users"][key] = record["premium"]


def shared_data():
    out = {name: DB.get(name) for name in SHARED if DB.get(name) is not None}
    store = _premium()
    out["premium_public"] = {k: store[k] for k in ("codes", "tk_per_coin", "hours_per_coin")}
    return out


def _union(saved, local, key):
    have = {key(x) for x in saved}
    return saved + [x for x in local if key(x) not in have]


def apply_shared(name, value):
    local = DB.get(name)
    if name == "premium_public":
        store = _premium()
        store["codes"].update(value.get("codes", {}))
        store.update({k: value[k] for k in ("tk_per_coin", "hours_per_coin") if k in value})
    elif name == "pay":
        local = local or {}
        requests = list(value.get("requests", []))
        known = {(r["user"], r["trx"]) for r in requests}
        number = max([r["id"] for r in requests] + [value.get("next", 1) - 1])
        for extra in local.get("requests", []):           # made after the data was lost
            if (extra["user"], extra["trx"]) not in known:
                number += 1
                requests.append(dict(extra, id=number))
        DB["pay"] = {**local, **value, "requests": requests, "next": number + 1}
    elif name == "tickets":
        merged = list(value)
        known = {(t["user"], int(t["ts"])) for t in merged}
        number = max([t["id"] for t in merged] + [0])
        for extra in local or []:
            if (extra["user"], int(extra["ts"])) not in known:
                number += 1
                merged.append(dict(extra, id=number))
        DB["tickets"] = merged
        DB["next_ticket_id"] = max(number + 1, DB.get("next_ticket_id", 1))
    elif name in ("star_payments", "orders", "logs", "abuse_reports"):
        key = {"star_payments": lambda x: x.get("charge_id") or (x.get("user"), x.get("ts")),
               "orders": lambda x: x["id"]}.get(name, lambda x: json.dumps(x, sort_keys=True))
        DB[name] = sorted(_union(list(value), local or [], key), key=lambda x: x.get("ts", 0))
    elif name == "channels":
        DB[name] = _union(list(value), local or [], lambda c: str(c.get("chat_id")))
    elif name in ("next_ticket_id", "next_bot_id", "total_generated"):
        DB[name] = max(value, local or 0)
    elif isinstance(value, dict):
        DB[name] = {**(local or {}), **value}
    elif name in SHARED:
        DB[name] = value


def _bot_id():
    return database.BOT_TOKEN.split(":")[0]


async def _get(path):
    return await asyncio.to_thread(_call, "GET", path)


async def _meta(sealed):
    if not sealed:
        return await _get("targs/vault/meta")
    blob = await _get(_sealed_root() + "/meta")
    try:
        return json.loads(unseal("meta", blob)) if blob else None
    except ValueError:
        log.warning("firebase: the backup note was changed by someone else and is ignored")
        return None


async def _rows(kind, sealed):
    """{key: saved JSON text} of 'users' or 'store'. Sealed values that fail their signature are left out."""
    if not sealed:
        return await _get(f"targs/vault/{kind}") or {}
    found, bad = {}, 0
    for node, blob in (await _get(f"{_sealed_root()}/{kind}") or {}).items():
        try:
            item = json.loads(unseal(f"{kind}/{node}", blob))
            found[item["k"]] = item["v"]
        except (ValueError, KeyError, TypeError):
            bad += 1
    if bad:
        log.warning("firebase: %s changed or foreign backup entries ignored", bad)
    return found


async def restore(bot, sealed=None):
    """Bring everything saved in Firebase into the local database. Returns a line saying what came back."""
    sealed = CLOUD.get("sealed", False) if sealed is None else sealed
    shared = await _rows("store", sealed)
    people = await _rows("users", sealed)
    for name, text in shared.items():
        apply_shared(name, json.loads(text))
    for key, text in people.items():
        apply_user(int(key[1:]), json.loads(text))
    database.flush()
    _uploaded.clear()
    line = f"restored {len(people)} users and {len(DB.get('pay', {}).get('requests', []))} payment requests from Firebase"
    if people or shared:
        live_console.event("RESTORED FROM FIREBASE", [(f"users {len(people)}", "coins, VIP, purchases"),
                                                      ("payments and settings", "done")])
        await _tell_admins(bot, f"{pe('♻️')} <b>Firebase থেকে ডাটা ফিরিয়ে আনা হলো</b>\n└── {html.escape(line)}")
    return line


async def check_vault(bot):
    """A new, emptied or repaired local database takes the saved data back before it may upload anything."""
    sealed = CLOUD.get("sealed", False)
    meta, source = await _meta(sealed), sealed
    if not meta and not sealed:       # the rules were open before: take the sealed backup over
        meta, source = await _meta(True), True
    if meta:
        if str(meta.get("bot")) != _bot_id():
            raise CloudError("this database holds another bot's data, so nothing is read or written")
        if meta.get("lineage") != DB.get("lineage"):
            await restore(bot, source)
            DB["lineage"] = meta.get("lineage")
            database.flush()
    else:
        _uploaded.clear()                 # the cloud copy is gone: send everything again
        if not DB.get("lineage"):
            await restore(bot, sealed)    # the note may be gone while the data is still there
    if not DB.get("lineage"):
        DB["lineage"] = secrets.token_hex(8)
        database.flush()


async def upload_vault():
    """Save what changed. The data goes first and the meta note last."""
    sealed = CLOUD.get("sealed", False)
    people = {f"u{uid}": json.dumps(user_record(uid), ensure_ascii=False, sort_keys=True) for uid in _everyone()}
    shared = {name: json.dumps(value, ensure_ascii=False, sort_keys=True) for name, value in shared_data().items()}
    sent = 0
    for node, rows in (("users", people), ("store", shared)):
        changed = {k: v for k, v in rows.items()
                   if _uploaded.get(("vault", sealed, node, k)) != hashlib.sha1(v.encode()).digest()}
        keys = list(changed)
        for at in range(0, len(keys), 300):
            part = {k: changed[k] for k in keys[at:at + 300]}
            if sealed:
                body = {_blind(k): seal(f"{node}/{_blind(k)}", json.dumps({"k": k, "v": v}, ensure_ascii=False))
                        for k, v in part.items()}
                await asyncio.to_thread(_call, "PATCH", f"{_sealed_root()}/{node}", body)
            else:
                await asyncio.to_thread(_call, "PATCH", f"targs/vault/{node}", part)
            _uploaded.update({("vault", sealed, node, k): hashlib.sha1(v.encode()).digest() for k, v in part.items()})
            sent += len(part)
    if sent:
        meta = {"bot": _bot_id(), "lineage": DB["lineage"], "saved_at": int(time.time()), "users": len(people)}
        if sealed:
            await asyncio.to_thread(_call, "PUT", _sealed_root() + "/meta", seal("meta", json.dumps(meta)))
        else:
            await asyncio.to_thread(_call, "PUT", "targs/vault/meta", meta)
    CLOUD["saved"] = len(people)
    return sent


async def restore_user(uid):
    """Someone unknown here may be known to the cloud: bring their coins, VIP and purchases back."""
    if CLOUD["state"] != "on" or not DB.get("lineage"):
        return False
    try:
        if CLOUD.get("sealed"):
            node = _blind(f"u{uid}")
            text = await asyncio.wait_for(_get(f"{_sealed_root()}/users/{node}"), 6)
            text = json.loads(unseal(f"users/{node}", text))["v"] if text else None
        else:
            text = await asyncio.wait_for(_get(f"targs/vault/users/u{uid}"), 6)
        if not text:
            return False
        apply_user(uid, json.loads(text))
    except (CloudError, ValueError, asyncio.TimeoutError) as e:
        log.warning("restore of one user failed: %s", e)
        return False
    save()
    live_console.event("USER RESTORED", [(f"user {uid}", "data found in Firebase")])
    return True


async def restore_now(bot):
    """The admin's Restore button."""
    if not await cloud_safe(bot, force=True):
        return False, CLOUD["detail"] or "Firebase is not ready"
    try:
        meta = await _meta(CLOUD.get("sealed", False))
        if not meta:
            return False, "Firebase has no saved data yet"
        if str(meta.get("bot")) != _bot_id():
            return False, "this database holds another bot's data"
        line = await restore(bot)
        DB["lineage"] = meta.get("lineage")
        database.flush()
    except (CloudError, ValueError) as e:
        return False, str(e)
    return True, line


def poke():
    """Something important changed: upload now instead of at the next minute."""
    if _wake is not None:
        _wake.set()


def _whole(low, high):
    def check(value):
        if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
            raise ValueError
        return value
    return check


def _switch(value):
    if not isinstance(value, bool):
        raise ValueError
    return value


def _words(value):
    if not isinstance(value, str) or len(value) > 800:
        raise ValueError
    return value


def _number(value):
    if value in ("", "off"):
        return "off"
    if not isinstance(value, str) or not re.fullmatch(r"(?:\+?88)?01[3-9]\d{8}", value):
        raise ValueError
    return value


def _phone_mode(value):
    if value not in ("off", "optional", "required"):
        raise ValueError
    return value


# console name -> (where it lives in DB, how to check it)
SETTINGS = {
    "maintenance": (("maintenance",), _switch), "force_join": (("force_join",), _switch),
    "welcome": (("welcome",), _words), "daily_bonus": (("daily_bonus",), _whole(0, 100000)),
    "refer_bonus": (("refer_bonus",), _whole(0, 100000)), "phone_verify": (("phone_mode",), _phone_mode),
    "bkash": (("pay", "bkash"), _number), "nagad": (("pay", "nagad"), _number),
    "shop_coin_rate": (("pay", "rate"), _whole(0, 100000)),
}


def _local(path):
    node = DB
    for part in path[:-1]:
        node = node.setdefault(part, {})
    value = node.get(path[-1])
    if path[-1] in ("bkash", "nagad"):
        return value or "off"                 # Firebase drops empty strings' meaning
    if value is None:
        return {"rate": 0, "phone_mode": "off"}.get(path[-1], "")
    return value


def _store(path, value):
    node = DB
    for part in path[:-1]:
        node = node.setdefault(part, {})
    node[path[-1]] = "" if path[-1] in ("bkash", "nagad") and value == "off" else value


async def sync_settings(bot, remote):
    """Two-way: a change made in the console wins; otherwise the bot's value is shown there."""
    seen = DB.setdefault("fb_seen", {})
    update, changes = {}, []
    for name, (path, check) in SETTINGS.items():
        local, value = _local(path), remote.get(name)
        if value is not None and value != seen.get(name) and value != local:
            try:
                value = check(value)
            except ValueError:
                changes.append(f"⚠️ {name}: wrong value in Firebase, kept the old one")
                update[name] = local
                seen[name] = local
                continue
            _store(path, value)
            seen[name] = value
            changes.append(f"{name} → {str(value)[:60]}")
        elif value != local:
            update[name] = local
            seen[name] = local
        else:
            seen[name] = local
    if changes:
        database.flush()
        await _tell_admins(bot, f"{pe('☁️')} <b>Changed from Firebase</b>\n" + "\n".join("├── " + html.escape(c) for c in changes))
    if update:
        await asyncio.to_thread(_call, "PATCH", "targs/admin/control", update)
    return changes


async def _broadcast(bot, text):
    for uid in list(DB["users"]):
        if uid not in DB["banned"]:
            await push(bot, uid, html.escape(text))
            await asyncio.sleep(0.06)


async def _obey(bot, order):
    """Run one console order and say what happened."""
    action = order.get("action")
    text = str(order.get("text") or "").strip()[:3000]
    if action in ("approve", "reject"):
        from targs import order_desk
        number = order.get("order")
        if isinstance(number, str) and number.isdigit():
            number = int(number)
        done, line = await order_desk.decide(bot, number, action == "approve", 0)
        if not done:
            raise ValueError(line)
        return line
    if action == "broadcast":
        if not text:
            raise ValueError("text is missing")
        asyncio.get_running_loop().create_task(_broadcast(bot, text))
        return f"broadcast started for {len(DB['users'])} users"
    user, amount = order.get("user"), order.get("amount")
    if isinstance(user, str) and user.isdigit():
        user = int(user)
    if not isinstance(user, int) or user not in DB["users"]:
        raise ValueError("user must be the ID of someone who started the bot")
    if action in ("add_coins", "add_premium_coins"):
        if isinstance(amount, bool) or not isinstance(amount, (int, float)) or not 0 < abs(amount) <= 1_000_000:
            raise ValueError("amount must be a number")
        if action == "add_coins":
            return f"coins are now {database.add_coins(user, int(amount))}"
        from targs import hosting_engine
        return f"premium coins are now {hosting_engine.add_premium_coins(user, amount):.3f}"
    if action in ("ban", "unban"):
        if action == "ban" and user in database.ADMIN_IDS:
            raise ValueError("an admin cannot be banned")
        if action == "ban" and user not in DB["banned"]:
            DB["banned"].append(user)
        if action == "unban" and user in DB["banned"]:
            DB["banned"].remove(user)
        save()
        return action + "ned"
    if action == "message":
        if not text:
            raise ValueError("text is missing")
        if not await push(bot, user, html.escape(text)):
            raise ValueError("could not deliver")
        return "sent"
    raise ValueError("unknown action")


async def run_commands(bot, commands):
    """Obey every new order in the console. Old, finished orders are never allowed to block new
    ones: nothing is ever deleted from Firebase on its own, so the node only grows, and taking a
    blind first-50 slice of it would eventually bury real orders under a pile of old ones that
    already finished. We instead pick the un-finished ones first, and quietly clean up old
    finished ones so the node (and every future download of it) stays small."""
    finished = DB.setdefault("fb_done", [])
    pending = [(key, order) for key, order in commands.items()
               if isinstance(order, dict) and not order.get("status") and re.fullmatch(r"[\w-]{1,60}", key)]
    for key, order in pending[:50]:
        if key in finished:
            status, result = "done", "already done"
        else:
            finished.append(key)              # recorded first: an order can never run twice
            del finished[:-1000]
            database.flush()
            try:
                status, result = "done", await _obey(bot, order)
            except ValueError as e:
                status, result = "failed", str(e)
            database.flush()
            database.admin_log(0, f"firebase {order.get('action')} {order.get('user', '')} {status}")
            await _tell_admins(bot, f"{pe('☁️')} Firebase order <code>{html.escape(key)}</code>: {status}, {html.escape(result)}")
        await asyncio.to_thread(_call, "PATCH", f"targs/admin/commands/{key}",
                                {"status": status, "result": result, "done_at": int(time.time())})
    stale = time.time() - 86400
    old = [key for key, order in commands.items()
           if isinstance(order, dict) and order.get("status") and order.get("done_at", 0) and order["done_at"] < stale]
    for key in old[:20]:                      # a few per cycle is enough; never block new orders on this
        try:
            await asyncio.to_thread(_call, "DELETE", f"targs/admin/commands/{key}")
        except CloudError as e:
            log.warning("firebase: could not clean up old command %s: %s", key, e)
            break


async def cloud_cycle(bot, everything=False):
    """Check safety, read the console, then upload. Returns False when nothing was done."""
    if not await cloud_safe(bot, force=everything):
        return False
    try:
        await check_vault(bot)                          # first: never upload over data that must come back
        if CLOUD.get("sealed"):                         # an open database is only a locked box, never a remote control
            if everything or time.time() - CLOUD.get("full", 0) > 6 * 3600:
                _uploaded.clear()                       # repair anything a stranger changed
                CLOUD["full"] = time.time()
            await upload_vault()
            CLOUD["last_sync"] = time.time()
        else:
            admin = await asyncio.to_thread(_call, "GET", "targs/admin") or {}
            await sync_settings(bot, admin.get("control") or {})
            await run_commands(bot, admin.get("commands") or {})
            await upload(everything)
            await upload_vault()
    except (CloudError, ValueError) as e:
        CLOUD.update(detail=str(e))
        log.warning("firebase: %s", e)
        return False
    CLOUD["detail"] = ""
    return True


def _listen(loop, wake):
    """Real-time: Firebase streams an event the moment something under /targs/admin changes."""
    while not loop.is_closed():
        try:
            if CLOUD["state"] == "on" and not CLOUD.get("sealed") and has_key():
                if time.time() >= CLOUD["expires"]:
                    _new_token()
                request = urllib.request.Request(f"{cloud_url()}/targs/admin.json", headers={
                    "Accept": "text/event-stream", "Authorization": "Bearer " + CLOUD["token"]})
                with urllib.request.urlopen(request, timeout=90) as stream:   # keep-alive every 30 s
                    for line in stream:
                        if line.startswith((b"event: put", b"event: patch")):
                            loop.call_soon_threadsafe(wake.set)
                        elif line.startswith((b"event: auth_revoked", b"event: cancel")):
                            CLOUD["expires"] = 0.0
                            break
        except (CloudError, OSError, RuntimeError):
            pass
        time.sleep(15)


async def cloud_loop(app):
    """Runs for the life of the bot: at once after a console change, otherwise every minute."""
    global _wake
    if not cloud_configured():
        return
    _wake = asyncio.Event()
    threading.Thread(target=_listen, args=(asyncio.get_running_loop(), _wake), daemon=True).start()
    while True:
        _wake.clear()
        try:
            await cloud_cycle(app.bot)
        except Exception:                                  # a sync problem must never stop the bot
            log.exception("firebase sync")
        await asyncio.sleep(3)                             # several edits in a row become one pass
        try:
            await asyncio.wait_for(_wake.wait(), 60)
        except asyncio.TimeoutError:
            pass


def cloud_status():
    icon = {"on": "✅ connected", "off": "⚪ not set up", "locked": "🔒 rules locked, key needed", "error": "⚠️ error"}
    last = time.strftime("%d %b %H:%M:%S", time.localtime(CLOUD["last_sync"])) if CLOUD["last_sync"] else "never"
    mode = "-"
    if CLOUD["state"] == "on":
        mode = "encrypted backup" if CLOUD.get("sealed") else "private: backup, lists, control"
    text = (f"{pe('☁️')} <b>FIREBASE</b>\n├── State: {icon.get(CLOUD['state'], CLOUD['state'])}\n├── Mode: {mode}\n"
            f"├── Database: {html.escape(cloud_url() or 'not set')}\n"
            f"├── Key file: {'found' if has_key() else 'not needed for backup'}\n"
            f"├── Saved users: {CLOUD.get('saved', 0)}\n└── Last upload: {last}")
    if CLOUD["detail"]:
        text += f"\n\n{html.escape(CLOUD['detail'])}"
    if CLOUD["state"] == "off":
        text += "\n\ngoogle-services.json ফাইলটা main.py-এর পাশে রেখে বট restart করুন"
    if CLOUD["state"] == "locked" or CLOUD.get("sealed"):
        text += ("\n\nপুরো সুবিধা পেতে:\n① Firebase console > Project settings > Service accounts > Generate new private key\n"
                 "② নাম <code>firebase-key.json</code> দিয়ে বটের ফোল্ডারে রাখুন\n③ " + html.escape(RULES_HELP))
    return text
