#!/usr/bin/env bash
# spotify-hub.sh : lance tout en une seule commande.
#   - Chromium en mode debug, avec Spotify (connexion possible dans la fenêtre)
#   - flux audio MP3 via Icecast (multi-clients) sur le port 8090 :
#       http://IP_DU_SERVEUR:8090/stream.mp3
#   - page de contrôle sur le port 8091 : http://IP_DU_SERVEUR:8091/
#     (bibliothèque artistes/playlists, recherche « What do you want to play? »,
#      titre, précédent / lecture / suivant, liste des titres, écoute locale)
#
# Usage : bash ~/linuxmedia/spotify-hub.sh
# Ctrl+C arrête la page et le flux. Chromium reste ouvert.

set -u

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEBUG_PORT="${DEBUG_PORT:-9222}"
ICECAST_PORT="${ICECAST_PORT:-8090}"
HUB_PORT="${HUB_PORT:-8091}"
PROFILE="${DEBUG_PROFILE:-$HOME/.config/chromium-debug}"
CACHE="$HOME/.cache"
STREAM_PID=""

log() { printf '[spotify-hub] %s\n' "$*"; }
port_listening() { ss -ltn 2>/dev/null | awk '{print $4}' | grep -qE "[:.]$1$"; }
debug_up() { curl -s --max-time 2 "http://127.0.0.1:$DEBUG_PORT/json/version" >/dev/null 2>&1; }

cleanup() {
  [ -n "$STREAM_PID" ] && kill "$STREAM_PID" 2>/dev/null
  pkill -f "icecast2 -c $DIR/icecast.xml" 2>/dev/null
  log "Arrêt. Chromium reste ouvert."
}
trap cleanup EXIT INT TERM

mkdir -p "$CACHE"

# 1. Chromium en mode debug
if debug_up; then
  log "Chromium en mode debug déjà ouvert (port $DEBUG_PORT)"
else
  BROWSER="${BROWSER_BIN:-}"
  if [ -z "$BROWSER" ]; then
    for b in chromium chromium-browser google-chrome; do
      if command -v "$b" >/dev/null 2>&1; then BROWSER="$b"; break; fi
    done
  fi
  if [ -z "$BROWSER" ]; then
    log "Aucun navigateur trouvé. Reconstruire l'image."
    exit 1
  fi
  log "Lancement de $BROWSER (profil : $PROFILE)"
  mkdir -p "$PROFILE"
  nohup "$BROWSER" --no-sandbox \
    --user-data-dir="$PROFILE" \
    --remote-debugging-port="$DEBUG_PORT" \
    "https://open.spotify.com/" >"$CACHE/spotify-hub-browser.log" 2>&1 &
  for _ in $(seq 1 30); do debug_up && break; sleep 1; done
  if ! debug_up; then
    log "Chromium ne répond pas sur le port $DEBUG_PORT. Voir $CACHE/spotify-hub-browser.log"
    exit 1
  fi
fi

# 2. Flux audio (Icecast multi-clients, réutilisé s'il tourne déjà)
if port_listening "$ICECAST_PORT"; then
  log "Flux déjà actif sur le port $ICECAST_PORT"
else
  log "Démarrage du flux audio Icecast (port $ICECAST_PORT, log : $CACHE/spotify-hub-stream.log)"
  nohup bash "$DIR/stream-icecast.sh" >"$CACHE/spotify-hub-stream.log" 2>&1 &
  STREAM_PID=$!
fi

# 3. Dépendances Node (première fois seulement)
if [ ! -d "$DIR/node_modules/puppeteer-core" ]; then
  log "Installation des dépendances Node (première fois)"
  (cd "$DIR" && npm ci --omit=dev --no-audit --no-fund) || { log "npm ci a échoué"; exit 1; }
fi

# 4. Page de contrôle + lecture du titre (premier plan)
export DEBUG_PORT ICECAST_PORT HUB_PORT
log "Page de contrôle : http://IP_DU_SERVEUR:$HUB_PORT/   Flux (multi-clients) : http://IP_DU_SERVEUR:$ICECAST_PORT/stream.mp3"

# Un ancien serveur du hub peut encore occuper le port (instance précédente) :
# on l'arrête pour éviter un crash EADDRINUSE au démarrage.
free_hub_port() {
  if port_listening "$HUB_PORT"; then
    PID=$(ss -tlnp 2>/dev/null | grep ":$HUB_PORT " | grep -oP 'pid=\K[0-9]+' | head -1)
    if [ -n "${PID:-}" ] && tr '\0' ' ' < "/proc/$PID/cmdline" 2>/dev/null | grep -q "spotify-hub"; then
      log "Port $HUB_PORT occupé par un ancien serveur (pid $PID) → arrêt"
      kill "$PID" 2>/dev/null
      sleep 1
    elif [ -n "${PID:-}" ]; then
      log "ATTENTION : le port $HUB_PORT est occupé par un autre processus (pid $PID)"
    fi
  fi
}

# Le serveur est relancé automatiquement s'il meurt (crash, OOM…) :
# la page ouverte récupère toute seule en quelques secondes.

# Vérifie et installe les dépendances au premier lancement (idempotent) :
#   - rclone (binaire système pour sauvegarde NAS)
#   - ws (module Node pour WebSocket synchro multi-UI)
#   - config rclone (~/.config/rclone/rclone.conf)
if [ -f "$DIR/installrclone/ensure-runtime.sh" ]; then
  bash "$DIR/installrclone/ensure-runtime.sh" || log "ATTENTION : ensure-runtime.sh a échoué"
fi

# Lance le watcher de sauvegarde rclone en arrière-plan (surveillance auto de /config/recordings)
# uniquement s'il n'est pas déjà en cours.
if [ -f "$DIR/installrclone/watch-recordings.sh" ] && ! pgrep -f "watch-recordings.sh" > /dev/null 2>&1; then
  log "Lancement du watcher rclone en arrière-plan (surveillance de /config/recordings)…"
  nohup bash "$DIR/installrclone/watch-recordings.sh" > "$DIR/.cache/rclone-watch.log" 2>&1 &
  disown
fi

while true; do
  free_hub_port
  node "$DIR/spotify-hub.js"
  log "Serveur arrêté (code $?), relance dans 2 s — Ctrl+C pour tout arrêter"
  sleep 2
done
