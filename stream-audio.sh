#!/usr/bin/env bash
# stream-audio.sh
# Diffuse le son du bureau (sortie PulseAudio "output") sur le réseau local.
# Usage : bash ~/linuxmedia/stream-audio.sh          (Ctrl+C pour arrêter)
# Écoute : http://IP_DU_SERVEUR:8090/stream.mp3  (VLC, navigateur, lecteur réseau)
#
# Plusieurs clients peuvent écouter en même temps.
# Variables facultatives : STREAM_PORT, STREAM_SOURCE, STREAM_BITRATE.

set -u

PORT="${STREAM_PORT:-8090}"
SOURCE="${STREAM_SOURCE:-output.monitor}"
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

log() { printf '[stream-audio] %s\n' "$*"; }

for cmd in ffmpeg python3; do
  if ! command -v "$cmd" >/dev/null 2>&1; then
    log "$cmd absent : reconstruire l'image (docker compose build) puis up -d"
    exit 1
  fi
done

if [ "${STREAM_TEST:-0}" != "1" ] && ! pactl list short sources 2>/dev/null | awk '{print $2}' | grep -qx "$SOURCE"; then
  log "Source '$SOURCE' introuvable. Sources disponibles :"
  pactl list short sources 2>/dev/null
  log "Lance d'abord Chrome ou Chromium avec Spotify pour créer la sortie audio."
  exit 1
fi

IP=$(hostname -I 2>/dev/null | awk '{print $1}')
log "Adresse : http://${IP:-IP_DU_SERVEUR}:${PORT}/stream.mp3"

export STREAM_PORT="$PORT" STREAM_SOURCE="$SOURCE"
exec python3 "$DIR/stream-audio.py"
