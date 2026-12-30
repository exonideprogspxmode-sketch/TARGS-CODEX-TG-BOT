#!/usr/bin/env bash
# One command start for Termux (phone) and Linux servers:  bash start.sh
cd "$(dirname "$0")" || exit 1
say() { printf '\033[1;32m┌─● %s\n└─● %s\033[0m\n' "$1" "$2"; }
if [ -n "$PREFIX" ] && command -v pkg >/dev/null; then
  command -v python >/dev/null || pkg install -y python
  command -v node >/dev/null || pkg install -y nodejs
  python -c "import Cryptodome" 2>/dev/null || pkg install -y python-pycryptodomex
  command -v cloudflared >/dev/null || pkg install -y cloudflared   # public links without a public IP
  command -v ssh >/dev/null || pkg install -y openssh               # backup link service
  command -v proot >/dev/null || pkg install -y proot               # gives cloudflared a DNS server on Android
  termux-wake-lock 2>/dev/null
fi
case "$(pwd -P)" in /storage/*|/sdcard*) say "WARNING: shared storage, other apps can read .env and the database" "move the folder to Termux home (cd ~)" ;; esac
PY=$(command -v python3 || command -v python)
[ -f .env ] || { cp .env.example .env; say "new .env file created" "fill BOT_TOKEN and ADMIN_IDS, then run again"; exit 1; }
$PY -c "import telegram, pyzipper, apscheduler" 2>/dev/null || $PY -m pip install -r requirements.txt || exit 1
while true; do
  $PY main.py && break        # normal exit (Ctrl+C) ends the loop
  code=$?
  [ $code -eq 130 ] && break
  say "bot stopped (exit $code)" "restarting in 5 seconds, Ctrl+C to cancel"
  sleep 5
done
