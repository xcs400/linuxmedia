#!/usr/bin/env bash
# spotify-debug.sh
# Lance Chromium en mode debug avec son profil dédié, ouvre Spotify
# (tu peux te connecter et interagir), puis affiche le titre en cours de lecture.
#
# Usage : bash ~/linuxmedia/spotify-debug.sh          (affichage continu, Ctrl+C pour arrêter)
#         bash ~/linuxmedia/spotify-debug.sh --once   (affiche une seule fois le titre)
#
# Chromium reste ouvert après l'arrêt du script.
# Variables facultatives : DEBUG_PORT (9222), DEBUG_PROFILE, BROWSER_BIN, NOW_PLAYING_INTERVAL (5 s)

set -u

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PORT="${DEBUG_PORT:-9222}"
PROFILE="${DEBUG_PROFILE:-$HOME/.config/chromium-debug}"
URL="https://open.spotify.com/"
LOG="$HOME/.cache/spotify-debug-browser.log"

log() { printf '[spotify-debug] %s\n' "$*"; }

# 1. Navigateur
BROWSER="${BROWSER_BIN:-}"
if [ -z "$BROWSER" ]; then
  for b in chromium chromium-browser google-chrome; do
    if command -v "$b" >/dev/null 2>&1; then BROWSER="$b"; break; fi
  done
fi
if [ -z "$BROWSER" ]; then
  log "Aucun navigateur trouvé (chromium ou google-chrome). Reconstruire l'image."
  exit 1
fi

# 2. Chromium en mode debug (ignoré s'il tourne déjà)
if curl -s --max-time 2 "http://127.0.0.1:$PORT/json/version" >/dev/null 2>&1; then
  log "Chromium en mode debug déjà ouvert sur le port $PORT"
else
  log "Lancement de $BROWSER (profil : $PROFILE)"
  mkdir -p "$PROFILE" "$(dirname "$LOG")"
  nohup "$BROWSER" --no-sandbox \
    --user-data-dir="$PROFILE" \
    --remote-debugging-port="$PORT" \
    "$URL" >"$LOG" 2>&1 &

  for _ in $(seq 1 30); do
    if curl -s --max-time 1 "http://127.0.0.1:$PORT/json/version" >/dev/null 2>&1; then break; fi
    sleep 1
  done
  if ! curl -s --max-time 2 "http://127.0.0.1:$PORT/json/version" >/dev/null 2>&1; then
    log "Le port debug $PORT ne répond pas. Voir $LOG"
    exit 1
  fi
  log "Chromium prêt. Connecte-toi à Spotify dans la fenêtre si besoin."
fi

# 3. Dépendances Node (puppeteer-core, défini dans package.json)
if [ ! -d "$DIR/node_modules/puppeteer-core" ]; then
  log "Installation des dépendances Node (première fois)"
  (cd "$DIR" && npm ci --omit=dev --no-audit --no-fund) || { log "npm ci a échoué"; exit 1; }
fi

# 4. Lecture du titre
export DEBUG_PORT="$PORT"
exec node "$DIR/spotify-now-playing.js" "$@"
