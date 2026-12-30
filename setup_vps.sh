#!/usr/bin/env bash
# One command setup for an Ubuntu/Debian VPS with a public IP. No domain needed.
#   sudo bash setup_vps.sh
# Runs the bot 24/7 as its own user, links on port 80/443. HTTPS uses a free Let's Encrypt
# certificate for the IP address; running this accepts https://letsencrypt.org/repository/
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "Run with sudo: sudo bash setup_vps.sh"; exit 1; }
SRC="$(cd "$(dirname "$0")" && pwd)"
APP=/opt/targs_code_bot

apt-get update
apt-get install -y python3 python3-venv python3-pip nodejs npm php-cli bubblewrap curl
id targs >/dev/null 2>&1 || useradd --system --create-home --shell /usr/sbin/nologin targs

# code is copied, existing data (.env, database, projects) is kept
mkdir -p "$APP"
if [ "$SRC" != "$APP" ]; then
  cp -r "$SRC/targs" "$SRC/assets" "$APP/"
  cp "$SRC/main.py" "$SRC"/*.txt "$SRC"/*.sh "$SRC/.env.example" "$APP/"
  for f in "$SRC/firebase-key.json" "$SRC/google-services.json"; do [ -f "$f" ] && cp "$f" "$APP/"; done
fi
[ "$SRC" = "$APP" ] || [ -f "$APP/.env" ] || { [ -f "$SRC/.env" ] && cp "$SRC/.env" "$APP/.env"; } || cp "$SRC/.env.example" "$APP/.env"
for pair in WEB_PORT=80 HTTPS_PORT=443 WEB_HTTPS=1; do
  grep -q "^${pair%%=*}=" "$APP/.env" || echo "$pair" >> "$APP/.env"
done
chown -R targs:targs "$APP"
chmod 600 "$APP/.env"

[ -x "$APP/venv/bin/python" ] || sudo -H -u targs python3 -m venv "$APP/venv"
sudo -H -u targs "$APP/venv/bin/pip" install --upgrade pip
sudo -H -u targs "$APP/venv/bin/pip" install -r "$APP/requirements.txt" "certbot>=5.4" || {
  echo "Install failed. certbot 5.4 needs Python 3.10 or newer: use Ubuntu 22.04+ or Debian 12+."; exit 1; }

# let the non-root bot listen on ports 80 and 443
echo "net.ipv4.ip_unprivileged_port_start=80" > /etc/sysctl.d/90-targs.conf
sysctl --system >/dev/null
if command -v ufw >/dev/null && ufw status | grep -q "Status: active"; then ufw allow 80/tcp; ufw allow 443/tcp; fi

# Ubuntu 24.04+ blocks the sandbox (bwrap) unless it has this AppArmor profile
if [ "$(sysctl -n kernel.apparmor_restrict_unprivileged_userns 2>/dev/null || echo 0)" = 1 ]; then
  printf 'abi <abi/4.0>,\ninclude <tunables/global>\nprofile bwrap /usr/bin/bwrap flags=(unconfined) {\n  userns,\n}\n' > /etc/apparmor.d/bwrap
  apparmor_parser -r /etc/apparmor.d/bwrap || echo "WARNING: sandbox profile not loaded"
fi

cat > /etc/systemd/system/targs-bot.service <<UNIT
[Unit]
Description=TARGS CODE hosting bot
After=network-online.target
Wants=network-online.target

[Service]
User=targs
WorkingDirectory=$APP
Environment=PATH=$APP/venv/bin:/usr/local/bin:/usr/bin:/bin
ExecStart=$APP/venv/bin/python main.py
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable targs-bot

if grep -Eq "^BOT_TOKEN=.+" "$APP/.env"; then
  systemctl restart targs-bot
  echo "Running. Logs: journalctl -u targs-bot -f"
else
  echo "Now fill BOT_TOKEN and ADMIN_IDS:  nano $APP/.env"
  echo "Then start:  systemctl restart targs-bot"
fi
echo "Open ports 80 and 443 in your VPS provider's firewall panel too."
