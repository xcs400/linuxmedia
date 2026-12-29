#!/usr/bin/env bash
# stream-audio.sh
# Diffuse le son du bureau (sortie PulseAudio "output") sur le réseau local.
# Usage : bash ~/linuxmedia/stream-audio.sh          (Ctrl+C pour arrêter)
# Écoute : http://IP_DU_SERVEUR:8090/stream.mp3  (VLC, navigateur, lecteur réseau)
#
# Une seule connexion à la fois. Quand le client se déconnecte, le flux
# redémarre et attend le suivant.

set -u

PORT="${STREAM_PORT:-8090}"
SOURCE="${STREAM_SOURCE:-output.monitor}"
BITRATE="${STREAM_BITRATE:-192k}"

log() { printf '[stream-audio] %s\n' "$*"; }

if ! command -v ffmpeg >/dev/null 2>&1; then
  log "ffmpeg absent : reconstruire l'image (docker compose build) puis up -d"
  exit 1
fi

if ! pactl list short sources 2>/dev/null | awk '{print $2}' | grep -qx "$SOURCE"; then
  log "Source '$SOURCE' introuvable. Sources disponibles :"
  pactl list short sources 2>/dev/null
  log "Lance d'abord Chrome ou Chromium avec Spotify pour créer la sortie audio."
  exit 1
fi

IP=$(hostname -I 2>/dev/null | awk '{print $1}')
log "Flux prêt sur http://${IP:-IP_DU_SERVEUR}:${PORT}/stream.mp3"
log "Ctrl+C pour arrêter"

trap 'log "Arrêt"; exit 0' INT TERM

while true; do
  ffmpeg -hide_banner -loglevel warning \
    -f pulse -thread_queue_size 512 -i "$SOURCE" \
    -ac 2 -c:a libmp3lame -b:a "$BITRATE" \
    -f mp3 -content_type audio/mpeg \
    -listen 1 "http://0.0.0.0:${PORT}/stream.mp3"
  log "Client déconnecté, en attente d'un nouveau client..."
  sleep 1
done
