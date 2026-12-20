#!/bin/sh
# À lancer en root dans le conteneur Debian, depuis le dossier qui contient app.py.
set -eu
export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get install -y -q qbittorrent-nox python3 tzdata

# Fuseau des plages horaires, par exemple : TZ_NAME=Europe/Paris sh install.sh
if [ -n "${TZ_NAME:-}" ]; then
  ln -sf "/usr/share/zoneinfo/$TZ_NAME" /etc/localtime
  echo "$TZ_NAME" > /etc/timezone
fi

id seed >/dev/null 2>&1 || useradd --system --create-home --home-dir /var/lib/seedbox --shell /usr/sbin/nologin seed
mkdir -p /opt/seedbox /data/torrents /var/lib/seedbox/qbt/qBittorrent/config
cp app.py auth.py services.py stats.py admin.html torrents.html storage.html style.css common.js login.html setup.html /opt/seedbox/
chown seed:seed /data /data/torrents
chmod 700 /var/lib/seedbox

# Interface qBittorrent limitée à la machine elle-même : seul notre panneau est exposé.
conf=/var/lib/seedbox/qbt/qBittorrent/config/qBittorrent.conf
[ -f "$conf" ] || cat > "$conf" <<'EOF'
[LegalNotice]
Accepted=true

[BitTorrent]
Session\DefaultSavePath=/data/torrents
Session\Port=51413
Session\Preallocation=false
Session\QueueingSystemEnabled=false

[Preferences]
WebUI\Address=127.0.0.1
WebUI\LocalHostAuth=false
WebUI\Port=8080
EOF
chown -R seed:seed /var/lib/seedbox

cat > /etc/systemd/system/qbittorrent.service <<'EOF'
[Unit]
Description=qBittorrent
After=network-online.target
Wants=network-online.target

[Service]
User=seed
ExecStart=/usr/bin/qbittorrent-nox --profile=/var/lib/seedbox/qbt
Restart=on-failure

[Install]
WantedBy=multi-user.target
EOF

cat > /etc/systemd/system/seedbox.service <<'EOF'
[Unit]
Description=Panneau seedbox
After=qbittorrent.service

[Service]
User=seed
ExecStart=/usr/bin/python3 /opt/seedbox/app.py
AmbientCapabilities=CAP_NET_BIND_SERVICE
Restart=always

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable --now qbittorrent seedbox

if [ ! -f /var/lib/seedbox/account.json ]; then
  token=$(runuser -u seed -- env PYTHONDONTWRITEBYTECODE=1 python3 /opt/seedbox/app.py newlink)
  echo "Crée ton compte (lien valable 24 h) : http://$(hostname -I | cut -d' ' -f1)/#$token"
fi
