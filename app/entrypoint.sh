#!/bin/sh
set -eu
PUID="${PUID:-1000}"
PGID="${PGID:-1000}"
mkdir -p "$STATE_DIR" "$CARDS_DIR" "$QBIT_PROFILE/qBittorrent/config" "$DATA_DIR/torrents"

# First start: qBittorrent only listens inside the container, only the panel is exposed.
conf="$QBIT_PROFILE/qBittorrent/config/qBittorrent.conf"
[ -f "$conf" ] || cat > "$conf" <<CONF
[LegalNotice]
Accepted=true

[BitTorrent]
Session\\DefaultSavePath=$DATA_DIR/torrents
Session\\Port=${BT_PORT:-51413}
Session\\Preallocation=false
Session\\QueueingSystemEnabled=false

[Preferences]
WebUI\\Address=127.0.0.1
WebUI\\LocalHostAuth=false
WebUI\\Port=8080
CONF

chown -R "$PUID:$PGID" "$STATE_DIR" "$CARDS_DIR" "$QBIT_PROFILE"
chown "$PUID:$PGID" "$DATA_DIR" "$DATA_DIR/torrents"
export HOME="$QBIT_PROFILE"
exec setpriv --reuid="$PUID" --regid="$PGID" --clear-groups python3 -B /app/run.py
