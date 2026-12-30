#!/bin/bash
# ensure-runtime.sh : vérifie et installe les dépendances système/Node au premier lancement
# À appeler depuis spotify-hub.sh avant le lancement de node spotify-hub.js
set -e

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LOG="${DIR}/.cache/ensure-runtime.log"
mkdir -p "$DIR/.cache"

log() { echo "[$(date '+%H:%M:%S')] [ensure-runtime] $*" | tee -a "$LOG"; }

# ---------------------------------------------------------
# 1. rclone (binaire système)
# ---------------------------------------------------------
if ! command -v rclone >/dev/null 2>&1; then
  log "rclone absent, tentative d'installation via apt…"
  if apt-get update -qq && apt-get install -y -qq rclone; then
    log "rclone installé."
  else
    log "ATTENTION : impossible d'installer rclone (pas de droits apt ?). La sauvegarde NAS ne fonctionnera pas."
  fi
else
  log "rclone présent : $(rclone version | head -1)"
fi

# ---------------------------------------------------------
# 2. ws (dépendance Node pour WebSocket)
# ---------------------------------------------------------
if [ ! -d "$DIR/node_modules/ws" ]; then
  log "Module Node 'ws' absent, installation via npm…"
  if (cd "$DIR" && npm install ws --save --no-audit --no-fund); then
    log "Module 'ws' installé."
  else
    log "ERREUR : npm install ws a échoué. La synchro multi-UI ne fonctionnera pas."
    exit 1
  fi
else
  log "Module Node 'ws' présent."
fi

# ---------------------------------------------------------
# 3. Configuration rclone (si absente)
# ---------------------------------------------------------
CONFIG_DIR="${HOME}/.config/rclone"
CONFIG_FILE="${CONFIG_DIR}/rclone.conf"
if [ ! -f "$CONFIG_FILE" ]; then
  log "Création de la config rclone $CONFIG_FILE"
  mkdir -p "$CONFIG_DIR"
  cat > "$CONFIG_FILE" << 'EOF'
[nas]
type = smb
host = 192.168.1.254
user = freebox
pass = expresso
domain = WORKGROUP
EOF
else
  log "Config rclone déjà présente."
fi

log "Vérification des dépendances terminée."
