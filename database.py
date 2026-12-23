import json,os,time,threading,sqlite3,secrets,shutil,glob
from config import DATA_FILE,MAX_TICKETS_KEPT,MAX_LOGS_KEPT,BACKUPS_DIR,BACKUPS_KEEP
_lock=threading.Lock()
DEFAULT={"channels":[],"join_requests":{},"users":[],"banned":[],"maintenance":False,"force_join":True,"welcome":"",
"total_generated":0,"coins":{},"files":{},"referrals":{},"referred_by":{},"purchases":{},"refer_bonus":50,"daily_bonus":10,
"last_daily":{},"coupons":{},"used_coupons":{},"tickets":[],"logs":[],
"vip":{},"ratings":{},"next_ticket_id":1,
"hosted_bots":{},"hosting_seconds":{},"next_bot_id":1,
"trial_used":[],"star_payments":[],
"profiles":{}}

def _conn(path=None):
    c=sqlite3.connect(path or DATA_FILE,timeout=30)
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("CREATE TABLE IF NOT EXISTS kv(k TEXT PRIMARY KEY,v TEXT)")
    return c
    
def load():
    try:
        c=_conn(); row=c.execute("SELECT v FROM kv WHERE k='db'").fetchone(); c.close()
        if row:
            d=json.loads(row[0])
            for k,v in DEFAULT.items(): d.setdefault(k,v)
            return d
    except Exception: pass
    return dict(DEFAULT)
    
DB=load()
def save():
    with _lock:
        c=_conn(); c.execute("INSERT OR REPLACE INTO kv(k,v) VALUES('db',?)",(json.dumps(DB),)); c.commit(); c.close()
        
def reload_db():
    global DB
    new=load(); DB.clear(); DB.update(new); return DB
    
def coins_of(uid): return int(DB["coins"].get(str(uid),0))
def add_coins(uid,amount):
    DB["coins"][str(uid)]=max(0,coins_of(uid)+int(amount)); save(); return coins_of(uid)
    
def admin_log(uid,action):
    DB["logs"].append({"admin":uid,"action":action,"ts":time.time()})
    DB["logs"]=DB["logs"][-MAX_LOGS_KEPT:]; save()
    
def add_ticket(uid,text):
    tid=DB.get("next_ticket_id",1)
    DB["tickets"].append({"id":tid,"user":uid,"text":text,"ts":time.time(),"status":"open","reply":None})
    DB["next_ticket_id"]=tid+1
    DB["tickets"]=DB["tickets"][-MAX_TICKETS_KEPT:]; save(); return tid
    
def close_ticket(tid,reply=None):
    for t in DB["tickets"]:
        if t.get("id")==tid:
            t["status"]="answered"
            if reply: t["reply"]=reply
            save(); return True
    return False
    
def new_file_code():
    for _ in range(20):
        code=secrets.token_urlsafe(8).replace("-","").replace("_","")[:10]
        if code and code not in DB["files"]: return code
        
    return secrets.token_hex(8)
    
def is_vip(uid):
    exp=DB["vip"].get(str(uid))
    return bool(exp and exp>time.time())
    
def vip_expiry(uid): return DB["vip"].get(str(uid))
def grant_vip(uid,days):
    now=time.time(); cur=DB["vip"].get(str(uid)) or now
    base=cur if cur>now else now
    DB["vip"][str(uid)]=base+days*86400; save(); return DB["vip"][str(uid)]
    
def rate_file(code,uid,up):
    r=DB["ratings"].setdefault(code,{"up":0,"down":0,"voters":{}})
    prev=r["voters"].get(str(uid))
    if prev=="up": r["up"]=max(0,r["up"]-1)
    if prev=="down": r["down"]=max(0,r["down"]-1)
    r["voters"][str(uid)]="up" if up else "down"
    r["up" if up else "down"]+=1
    save(); return r
    
def rating_of(code):
    r=DB["ratings"].get(code)
    if not r: return 0,0
    return r.get("up",0),r.get("down",0)
    
def validate_backup_file(path):
    try:
        c=sqlite3.connect(path,timeout=10)
        c.execute("PRAGMA quick_check").fetchone()
        row=c.execute("SELECT v FROM kv WHERE k='db'").fetchone()
        c.close()
        if not row: return False,"backup file has no TARGS CODE data row"
        data=json.loads(row[0])
        if not isinstance(data,dict) or "users" not in data:
            return False,"backup file does not look like a TARGS CODE database"
        return True,"ok"
    except Exception as e:
        return False,f"not a valid backup file: {e}"
        
def atomic_restore(tmp_path):
    ok,msg=validate_backup_file(tmp_path)
    if not ok: return False,msg
    with _lock:
        os.replace(tmp_path,DATA_FILE)
    reload_db()
    return True,"restored"
    
def hosting_seconds_of(uid): return int(DB["hosting_seconds"].get(str(uid),0))

def add_hosting_seconds(uid,seconds):
    DB["hosting_seconds"][str(uid)]=max(0,hosting_seconds_of(uid)+int(seconds)); save()
    return hosting_seconds_of(uid)
    
def new_bot_id():
    bid=DB.get("next_bot_id",1); DB["next_bot_id"]=bid+1; return bid
    
def had_trial(uid):
    return uid in DB["trial_used"]

def mark_trial_used(uid):
    if uid not in DB["trial_used"]:
        DB["trial_used"].append(uid); save()

def touch_user(tg_user):
    uid=tg_user.id; key=str(uid); now=time.time()
    p=DB["profiles"].get(key)
    data={"id":uid,"first_name":tg_user.first_name or "","last_name":tg_user.last_name or "",
          "username":tg_user.username or "","last_seen":now}
    if p:
        p.update(data)
    else:
        data["first_seen"]=now; DB["profiles"][key]=data
    save()
    
def find_by_username(username):
    username=username.lstrip("@").lower()
    for p in DB["profiles"].values():
        if p.get("username","").lower()==username: return p.get("id")
    return None
    
def log_star_payment(uid,kind,label,stars,payload):
    DB["star_payments"].append({"user":uid,"kind":kind,"label":label,"stars":stars,"payload":payload,"ts":time.time()})
    DB["star_payments"]=DB["star_payments"][-500:]; save()
    
def user_bots(uid):
    return [b for b in DB["hosted_bots"].values() if b["owner"]==uid]

def active_slot_count(uid):
    return len([b for b in user_bots(uid) if b["status"] in ("running","pending_review","queued","crashed")])

def save_bot(record):
    DB["hosted_bots"][str(record["id"])]=record; save()
    
def get_bot(bot_id):
    return DB["hosted_bots"].get(str(bot_id))

def delete_bot_record(bot_id):
    DB["hosted_bots"].pop(str(bot_id),None); save()

def rotating_backup():
    save()
    try:
        os.makedirs(BACKUPS_DIR,exist_ok=True)
        stamp=time.strftime("%Y%m%d_%H%M%S")
        dest=os.path.join(BACKUPS_DIR,f"targs_code_{stamp}.db")
        shutil.copy2(DATA_FILE,dest)
        snaps=sorted(glob.glob(os.path.join(BACKUPS_DIR,"targs_code_*.db")))
        for old in snaps[:-BACKUPS_KEEP]:
            try: os.remove(old)
            except Exception: pass
        return dest
    except Exception:
        return None
        