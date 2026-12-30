#!/bin/bash
# setup-rclone.sh : crée la configuration du remote SMB "nas" vers la Freebox
set -e

CONFIG_DIR="${HOME}/.config/rclone"
CONFIG_FILE="${CONFIG_DIR}/rclone.conf"

mkdir -p "$CONFIG_DIR"

if [ ! -f "$CONFIG_FILE" ]; then
  echo "[setup-rclone] Création de $CONFIG_FILE"
  cat > "$CONFIG_FILE" << 'EOF'
[nas]
type = smb
host = 192.168.1.254
user = freebox
pass = expresso
domain = WORKGROUP
EOF
else
  echo "[setup-rclone] $CONFIG_FILE existe déjà (inchangé)"
fi

echo "[setup-rclone] Remotes détectés :"
rclone listremotes

if rclone listremotes | grep -q "^nas:$"; then
  echo "[setup-rclone] Remote 'nas' OK"
else
  echo "[setup-rclone] ATTENTION : remote 'nas' introuvable après écriture du config"
  exit 1
fi
