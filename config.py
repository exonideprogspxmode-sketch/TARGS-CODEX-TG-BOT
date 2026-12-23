
import os,sys,shutil
BRAND="TARGS CODE"; DEVELOPER="TARGS CODE"; VERSION="TARGS CODE v9.2 (Premium UI + Command Fixes + User Profiles)"
BOT_TOKEN=os.getenv("BOT_TOKEN","9046386698:AAGZYrussLgAU_wRb2Vu2e0t1GC6dnk_L9g")
_admin_env=os.getenv("ADMIN_IDS","8324325656").strip()
ADMIN_IDS={int(x) for x in _admin_env.split(",") if x.strip().lstrip("-").isdigit()}
def validate_config():
    problems=[]
    if not BOT_TOKEN or BOT_TOKEN=="YOUR_BOT_TOKEN_HERE":
        problems.append("BOT_TOKEN is not set (export BOT_TOKEN=... or put it in your .env)")
    if not ADMIN_IDS:
        problems.append("ADMIN_IDS is not set or invalid (export ADMIN_IDS=123456789,987654321 with real Telegram user ids)")
    if problems:
        print(f"{BRAND} FATAL CONFIG ERROR:")
        for p in problems: print(f" - {p}")
        sys.exit(1)
        
DATA_FILE=os.getenv("DATA_FILE","targs_code_data.db")
PE_POOL=["5368324170671202286","5431449001532594346","5431897022456145283","5431734678639946365","5431650654698328523","5431417635110386105","5420323339723881652"]
USE_PREMIUM_EMOJI=os.getenv("USE_PREMIUM_EMOJI","1")!="0"
VIP_PRICE=int(os.getenv("VIP_PRICE","300"))
VIP_DAYS=int(os.getenv("VIP_DAYS","30"))
BROADCAST_CONCURRENCY=int(os.getenv("BROADCAST_CONCURRENCY","20"))
BROADCAST_DELAY=float(os.getenv("BROADCAST_DELAY","0.04"))
MAX_TICKETS_KEPT=500
MAX_LOGS_KEPT=300
STARS_ENABLED=os.getenv("STARS_ENABLED","1")!="0"
STAR_VIP_PRICE=int(os.getenv("STAR_VIP_PRICE","150"))
STAR_COIN_PACKS={
    "100 Coins":  (100, 25),
    "500 Coins":  (500, 100),
    "1500 Coins": (1500, 250),
}
STAR_HOSTING_PLANS={
    "7 Days":  (7*24, 120),
    "30 Days": (30*24, 350),
    "90 Days": (90*24, 900),
}
ADMIN_USERNAME=os.getenv("ADMIN_USERNAME","@targscodex")
HOSTING_ROOT=os.getenv("HOSTING_ROOT","hosted_bots")
TELEGRAM_FILE_DOWNLOAD_LIMIT_MB=20
MAX_UPLOAD_MB=min(int(os.getenv("MAX_UPLOAD_MB","20")),TELEGRAM_FILE_DOWNLOAD_LIMIT_MB)
FREE_TRIAL_HOURS=int(os.getenv("FREE_TRIAL_HOURS","3"))
FREE_MAX_SLOTS=int(os.getenv("FREE_MAX_SLOTS","2"))
HOSTING_PLANS={
    "7 Days":   (7*24, 150),
    "30 Days":  (30*24, 450),
    "90 Days":  (90*24, 1100),
}
HOST_CPU_SECONDS=int(os.getenv("HOST_CPU_SECONDS","3600"))
HOST_MEMORY_MB=int(os.getenv("HOST_MEMORY_MB","512"))
HOST_MAX_PROCESSES=int(os.getenv("HOST_MAX_PROCESSES","64"))
HOST_MAX_CONCURRENT_BOTS=int(os.getenv("HOST_MAX_CONCURRENT_BOTS","40"))
HOST_ENABLE_NPROC_LIMIT=os.getenv("HOST_ENABLE_NPROC_LIMIT","0")=="1"
HOST_HEALTHCHECK_SECONDS=int(os.getenv("HOST_HEALTHCHECK_SECONDS","120"))
HOST_PIP_ALLOWLIST={
    "python-telegram-bot","pytelegrambotapi","telebot","aiogram","pyrogram","telethon",
    "requests","httpx","aiohttp","python-dotenv","pytz","beautifulsoup4","lxml",
    "pillow","numpy","pandas","sqlalchemy","motor","pymongo","redis","apscheduler",
}
def _docker_available():
    if not shutil.which("docker"): return False
    try:
        import subprocess
        return subprocess.run(["docker","info"],capture_output=True,timeout=5).returncode==0
    except Exception:
        return False
DOCKER_AVAILABLE=_docker_available()
AUTOSAVE_MINUTES=int(os.getenv("AUTOSAVE_MINUTES","30"))
BACKUPS_DIR=os.getenv("BACKUPS_DIR","db_backups")
BACKUPS_KEEP=int(os.getenv("BACKUPS_KEEP","48"))
BILLING_TICK_SECONDS=int(os.getenv("BILLING_TICK_SECONDS","60"))
HOSTING_REQUIRES_ADMIN_APPROVAL=True
