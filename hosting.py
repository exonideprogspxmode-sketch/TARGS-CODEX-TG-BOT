import os,re,sys,shutil,subprocess,time,zipfile,tempfile,signal,logging
from config import (HOSTING_ROOT,MAX_UPLOAD_MB,HOST_CPU_SECONDS,HOST_MEMORY_MB,HOST_MAX_PROCESSES,
                     HOST_PIP_ALLOWLIST,DOCKER_AVAILABLE,HOST_MAX_CONCURRENT_BOTS,HOST_ENABLE_NPROC_LIMIT)
from database import DB,save,new_bot_id,save_bot,get_bot,user_bots

log=logging.getLogger("targs_code_bot")
MAIN_FILE_PRIORITY=["bot.py","main.py","app.py","run.py"]
ENTRY_PATTERNS=[re.compile(p) for p in [
    r"run_polling\(", r"start_polling\(", r"Application\.builder\(", r"Updater\(",
    r"client\.run\(", r"bot\.polling\(", r"executor\.start_polling\(",
]]
class HostingError(Exception): pass
def _bot_dir(bot_id): return os.path.join(HOSTING_ROOT,str(bot_id))
def safe_extract(zip_path,dest):
    os.makedirs(dest,exist_ok=True)
    total=0
    with zipfile.ZipFile(zip_path) as z:
        for info in z.infolist():
            name=info.filename
            if name.startswith("/") or ".." in name.replace("\\","/").split("/"):
                raise HostingError(f"unsafe path in zip: {name}")
            target=os.path.realpath(os.path.join(dest,name))
            if not target.startswith(os.path.realpath(dest)+os.sep) and target!=os.path.realpath(dest):
                raise HostingError(f"zip entry escapes destination: {name}")
            total+=info.file_size
            if total>MAX_UPLOAD_MB*1024*1024*6:
                raise HostingError("archive too large when uncompressed")
        z.extractall(dest)
    return dest
    
def _candidate_root(dest):
    entries=[e for e in os.listdir(dest) if not e.startswith("__MACOSX")]
    if len(entries)==1 and os.path.isdir(os.path.join(dest,entries[0])):
        return os.path.join(dest,entries[0])
    return dest

def detect_main_file(root):
    for name in MAIN_FILE_PRIORITY:
        p=os.path.join(root,name)
        if os.path.isfile(p): return name
        
    for dirpath,_,files in os.walk(root):
        for f in files:
            if f.endswith(".py"):
                try:
                    with open(os.path.join(dirpath,f),encoding="utf-8",errors="ignore") as fh:
                        content=fh.read()
                except Exception:
                    continue
                if any(p.search(content) for p in ENTRY_PATTERNS):
                    return os.path.relpath(os.path.join(dirpath,f),root)
    return None

def _pkg_name(line):
    line=line.strip()
    if not line or line.startswith("#"): return None
    return re.split(r"[<>=!~;\[\s]",line,1)[0].strip().lower()
    
def detect_requirements(root):
    p=os.path.join(root,"requirements.txt")
    if not os.path.isfile(p): return [],[]
    with open(p,encoding="utf-8",errors="ignore") as fh:
        lines=[l for l in fh.read().splitlines() if l.strip()]
    allowed,rejected=[],[]
    for l in lines:
        name=_pkg_name(l)
        if not name: continue
        (allowed if name in HOST_PIP_ALLOWLIST else rejected).append(name)
    return allowed,rejected

def inspect_upload(zip_path,bot_id):
    dest=_bot_dir(bot_id)
    safe_extract(zip_path,dest)
    root=_candidate_root(dest)
    main_file=detect_main_file(root)
    allowed,rejected=detect_requirements(root)
    return {"root":root,"main_file":main_file,"allowed_pkgs":allowed,"rejected_pkgs":rejected}

def _venv_python(root):
    venv_dir=os.path.join(root,".targs_venv")
    exe=os.path.join(venv_dir,"bin","python") if os.name!="nt" else os.path.join(venv_dir,"Scripts","python.exe")
    return venv_dir,exe

def _write_allowed_requirements(root,allowed_pkgs):
    if not allowed_pkgs: return None
    path=os.path.join(root,".targs_allowed_requirements.txt")
    with open(path,"w") as f:
        f.write("\n".join(allowed_pkgs)+"\n")
    return path

def prepare_environment(root,allowed_pkgs,log_path):
    venv_dir,py=_venv_python(root)
    os.makedirs(os.path.dirname(log_path) or ".",exist_ok=True)
    with open(log_path,"a") as log:
        if not os.path.isdir(venv_dir):
            r=subprocess.run([sys.executable,"-m","venv",venv_dir],stdout=log,stderr=log,timeout=120)
            if r.returncode!=0: raise HostingError("failed to create isolated environment")
        if allowed_pkgs:
            r=subprocess.run([py,"-m","pip","install","--no-input","--disable-pip-version-check","-q",*allowed_pkgs],
                              stdout=log,stderr=log,timeout=600)
            if r.returncode!=0: raise HostingError("dependency install failed, check the log")
    return py

def _alive(rec):
    if rec.get("container"):
        try:
            p=subprocess.run(["docker","inspect","-f","{{.State.Running}}",rec["container"]],
                              capture_output=True,text=True,timeout=10)
            return p.returncode==0 and p.stdout.strip()=="true"
        except Exception:
            return False
    pid=rec.get("pid")
    if not pid: return False
    try:
        os.kill(pid,0); return True
    except ProcessLookupError:
        return False
    except Exception:
        return True
        
def _limit_resources():
    if os.name=="nt": return None
    import resource
    def _apply():
    
        resource.setrlimit(resource.RLIMIT_CPU,(HOST_CPU_SECONDS,HOST_CPU_SECONDS))
        mem=HOST_MEMORY_MB*1024*1024
        try: resource.setrlimit(resource.RLIMIT_AS,(mem,mem))
        except Exception: pass
        
        if HOST_ENABLE_NPROC_LIMIT:
            try: resource.setrlimit(resource.RLIMIT_NPROC,(HOST_MAX_PROCESSES,HOST_MAX_PROCESSES))
            except Exception: pass
        os.setsid()
    return _apply
    
def running_count():
    return len([b for b in DB["hosted_bots"].values() if b.get("status")=="running"])
    
def start_bot(bot_id):
    rec=get_bot(bot_id)
    if not rec: raise HostingError("bot not found")
    if rec["status"]=="running": return rec
    if running_count()>=HOST_MAX_CONCURRENT_BOTS:
        raise HostingError("hosting is at full capacity right now, try again later")
    root=rec["root"]; log_path=os.path.join(_bot_dir(bot_id),"run.log")
    used_docker=False
    if DOCKER_AVAILABLE:
        name=f"targs_host_{bot_id}"
        
        allowed_req=_write_allowed_requirements(root,rec.get("allowed_pkgs",[]))
        install_cmd="pip install --no-cache-dir -q -r .targs_allowed_requirements.txt 2>>/app/run.log" if allowed_req else "true"
        cmd=["docker","run","-d","--rm","--name",name,
             f"--memory={HOST_MEMORY_MB}m",f"--pids-limit={HOST_MAX_PROCESSES}","--cpus=1",
             "-v",f"{os.path.abspath(root)}:/app:rw","-w","/app","python:3.12-slim",
             "sh","-c",f"{install_cmd}; python {rec['main_file']} >> /app/run.log 2>&1"]
        try:
            p=subprocess.run(cmd,capture_output=True,text=True,timeout=60)
            if p.returncode==0:
                rec["container"]=name; rec["pid"]=None; used_docker=True
            else:
                log.warning(f"docker run failed for bot #{bot_id}, falling back to subprocess: {p.stderr[:300]}")
        except Exception:
            pass
    if not used_docker:
    
        py=prepare_environment(root,rec.get("allowed_pkgs",[]),log_path)
        logf=open(log_path,"a")
        proc=subprocess.Popen([py,rec["main_file"]],cwd=root,stdout=logf,stderr=logf,
                               preexec_fn=_limit_resources(),close_fds=True)
        rec["pid"]=proc.pid; rec["container"]=None
    rec["status"]="running"; rec["started_at"]=time.time(); rec["log_path"]=log_path
    save_bot(rec); return rec
    
def stop_bot(bot_id):
    rec=get_bot(bot_id)
    if not rec: raise HostingError("bot not found")
    if rec.get("container"):
        subprocess.run(["docker","stop","-t","5",rec["container"]],capture_output=True)
    elif rec.get("pid"):
        try:
            os.killpg(rec["pid"],signal.SIGTERM)
        except Exception:
            try: os.kill(rec["pid"],signal.SIGTERM)
            except Exception: pass
    rec["status"]="stopped"; rec["pid"]=None; rec["container"]=None
    save_bot(rec); return rec

def tail_log(bot_id,n=40):
    rec=get_bot(bot_id)
    if not rec or not rec.get("log_path") or not os.path.isfile(rec["log_path"]): return "(no log yet)"
    with open(rec["log_path"],encoding="utf-8",errors="ignore") as f:
        lines=f.readlines()
    return "".join(lines[-n:]) or "(empty)"

def enforce_billing(tick_seconds):
    from database import hosting_seconds_of,add_hosting_seconds
    stopped=[]
    for bot_id,rec in list(DB["hosted_bots"].items()):
        if rec.get("status")!="running": continue
        owner=rec["owner"]
        left=add_hosting_seconds(owner,-tick_seconds)
        if left<=0:
            try: stop_bot(bot_id)
            except Exception: pass
            stopped.append(rec)
    return stopped

def health_check():
    crashed=[]
    for bot_id,rec in list(DB["hosted_bots"].items()):
        if rec.get("status")!="running": continue
        if not _alive(rec):
            rec["status"]="crashed"; rec["pid"]=None; rec["container"]=None
            save_bot(rec); crashed.append(rec)
    return crashed

def reconcile_on_startup()
    results={"relaunched":[],"missing_source":[],"failed":[]}
    for bot_id,rec in list(DB["hosted_bots"].items()):
        if rec.get("status")!="running": continue
        if _alive(rec):
            continue
            
        if not os.path.isdir(rec.get("root","")):
            rec["status"]="stopped"; rec["pid"]=None; rec["container"]=None
            save_bot(rec); results["missing_source"].append(rec); continue
        try:
            start_bot(int(bot_id)); results["relaunched"].append(rec)
        except Exception as e:
            rec["status"]="stopped"; rec["pid"]=None; rec["container"]=None
            save_bot(rec); log.warning(f"reconcile: failed to relaunch bot #{bot_id}: {e}")
            results["failed"].append(rec)
    return results
    