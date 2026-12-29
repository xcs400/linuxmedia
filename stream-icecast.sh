#!/usr/bin/env bash
# stream-icecast.sh : diffuse le son PulseAudio sur le réseau via Icecast.
#
#   - démarre icecast2 si besoin (config icecast.xml, logs dans ~/.cache/icecast)
#   - ffmpeg capture la sortie PulseAudio et pousse le MP3 vers Icecast (boucle)
#
# Écoute : http://IP_DU_SERVEUR:8090/stream.mp3  (VLC, navigateur, autant de clients que voulu)
#
# Usage : bash ~/linuxmedia/stream-icecast.sh        (Ctrl+C pour arrêter)
# Variables facultatives : STREAM_SOURCE (output.monitor), STREAM_BITRATE (192k), STREAM_TEST=1 (bip de test)

set -u

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PORT=8090
SOURCE="${STREAM_SOURCE:-output.monitor}"
BITRATE="${STREAM_BITRATE:-192k}"
CONF="$DIR/icecast.xml"
LOGDIR="$HOME/.cache/icecast"
ICE_LOG="$HOME/.cache/icecast-daemon.log"

log() { printf '[stream-icecast] %s\n' "$*"; }
port_listening() { ss -ltn 2>/dev/null | awk '{print $4}' | grep -qE "[:.]$1$"; }

for cmd in ffmpeg icecast2; do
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

# Icecast : démarré si besoin, RELANCÉ automatiquement s'il plante.
ensure_icecast() {
  if port_listening "$PORT"; then return 0; fi
  mkdir -p "$LOGDIR"
  log "Démarrage d'Icecast (port $PORT, log : $ICE_LOG)"
  icecast2 -c "$CONF" >"$ICE_LOG" 2>&1 &
  for _ in $(seq 1 20); do port_listening "$PORT" && return 0; sleep 0.5; done
  return 1
}

ensure_icecast || { log "Icecast ne démarre pas : voir $ICE_LOG"; exit 1; }

IP=$(hostname -I 2>/dev/null | awk '{print $1}')
log "Diffusion : http://${IP:-IP_DU_SERVEUR}:${PORT}/stream.mp3 (multi-clients)"

# ffmpeg : capture PulseAudio → MP3 → Icecast (boucle : relance ffmpeg ET icecast en cas de panne)
while true; do
  ensure_icecast || log "Icecast ne redémarre pas, nouvelle tentative dans 2 s"
  if [ "${STREAM_TEST:-0}" = "1" ]; then
    SRC=(-f lavfi -i "sine=frequency=440:sample_rate=48000")
  else
    SRC=(-f pulse -thread_queue_size 512 -i "$SOURCE")
  fi
  ffmpeg -hide_banner -loglevel error "${SRC[@]}" \
    -af aresample=async=1 -ac 2 -c:a libmp3lame -b:a "$BITRATE" \
    -content_type audio/mpeg -f mp3 \
    "icecast://source:linuxmedia-source@127.0.0.1:${PORT}/stream.mp3"
  log "ffmpeg arrêté (code $?), nouvelle tentative dans 2 s"
  sleep 2
done
