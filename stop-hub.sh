#!/usr/bin/env bash
# stop-hub.sh : arrête tout ce qui tourne pour le hub Spotify — y compris les
# boucles de relance (spotify-hub.sh et stream-icecast.sh) qui, sinon,
# remettent automatiquement les serveurs en route.
#
# Usage : bash ~/linuxmedia/stop-hub.sh             # hub + flux audio (Icecast)
#         bash ~/linuxmedia/stop-hub.sh --chromium  # ferme aussi Chromium (Spotify)
#
# Par défaut Chromium reste ouvert (comme après Ctrl+C sur spotify-hub.sh) ;
# spotify-hub.sh le relance de toute façon s'il est fermé.

set -u

log() { printf '[stop-hub] %s\n' "$*"; }

# tue tous les process dont la ligne de commande contient le motif (SIGKILL),
# renvoie les PID arrêtés. S'exclut soi-même ($$) et son parent ($PPID) :
# la ligne de commande appelante peut contenir le motif (ex : depuis un
# terminal qui lance aussi spotify-hub.sh).
kill_pattern() {
  local pids
  pids=$(pgrep -f "$1" 2>/dev/null || true)
  pids=$(echo "$pids" | grep -vwE "^($$|$PPID)$" | grep -v '^$' || true)
  if [ -n "$pids" ]; then
    echo "$pids" | xargs -r kill -9 2>/dev/null
    echo "$pids"
  fi
}

stopped() { [ -n "$1" ] && log "  arrêté (pid $1)"; }

log "Arrêt du hub (boucles de relance comprises)…"

# 1. d'abord les BOUCLES, sinon elles relancent tout
stopped "$(kill_pattern 'bash .*spotify-hub\.sh')"   # boucle de relance node
stopped "$(kill_pattern 'stream-icecast\.sh')"        # boucle ffmpeg + icecast

# 2. puis les serveurs eux-mêmes
stopped "$(kill_pattern 'node .*spotify-hub\.js')"   # page de contrôle 8091
stopped "$(kill_pattern 'ffmpeg .*icecast://')"      # encodeur mp3
ICE=$(pgrep -x icecast2 || true)
[ -n "$ICE" ] && kill -9 $ICE 2>/dev/null && log "  arrêté : icecast2 ($ICE)"

# 3. Chromium en option
if [ "${1:-}" = "--chromium" ]; then
  CPIDS=$(pgrep -x chromium || true)
  if [ -n "$CPIDS" ]; then
    echo "$CPIDS" | xargs -r kill 2>/dev/null
    sleep 2
    CPIDS=$(pgrep -x chromium || true)
    [ -n "$CPIDS" ] && echo "$CPIDS" | xargs -r kill -9 2>/dev/null
    log "  arrêté : Chromium (Spotify)"
  fi
fi

sleep 1
log ""
if ss -ltn 2>/dev/null | awk '{print $4}' | grep -qE ':(8090|8091)$'; then
  log "ATTENTION : un port audio/hub écoute encore (8090/8091)"
else
  log "Ports 8090 et 8091 : libres"
fi
if pgrep -f 'spotify-hub\.js|stream-icecast\.sh' >/dev/null 2>&1; then
  log "ATTENTION : il reste des process hub"
else
  log "Plus aucun process hub"
fi
if pgrep -x chromium >/dev/null 2>&1; then
  log "Chromium : toujours ouvert (utilisez --chromium pour le fermer)"
else
  log "Chromium : fermé"
fi
