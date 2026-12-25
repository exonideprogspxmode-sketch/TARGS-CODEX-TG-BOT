#!/usr/bin/env bash
# One command start for Termux (phone) and Linux servers:  bash start.sh
cd "$(dirname "$0")" || exit 1
if [ -n "$PREFIX" ] && command -v pkg >/dev/null; then
  command -v python >/dev/null || pkg install -y python
  command -v node >/dev/null || pkg install -y nodejs
  python -c "import Cryptodome" 2>/dev/null || pkg install -y python-pycryptodomex
  command -v cloudflared >/dev/null || pkg install -y cloudflared   # public links without a public IP
  command -v ssh >/dev/null || pkg install -y openssh               # backup link service
  termux-wake-lock 2>/dev/null
fi
case "$(pwd -P)" in /storage/*|/sdcard*) echo "WARNING: shared storage. Other apps can read .env and the database. Move the folder to Termux home (cd ~)." ;; esac
PY=$(command -v python3 || command -v python)
[ -f .env ] || { cp .env.example .env; echo "Fill BOT_TOKEN and ADMIN_IDS in .env, then run again."; exit 1; }
$PY -c "import telegram, pyzipper, apscheduler" 2>/dev/null || $PY -m pip install -r requirements.txt || exit 1
while true; do
  $PY bot.py && break        # normal exit (Ctrl+C) ends the loop
  code=$?
  [ $code -eq 130 ] && break
  echo "Bot stopped (exit $code). Restarting in 5 seconds, Ctrl+C to cancel."
  sleep 5
done
