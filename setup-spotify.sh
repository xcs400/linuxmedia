#!/usr/bin/env bash
# setup-spotify.sh
# Exécuté à chaque démarrage du conteneur (copié dans /custom-cont-init.d).
# Les paquets sont dans l'image (Dockerfile). Ce script ne fait que des réglages
# dans /config (volume persistant) : il est idempotent, on peut le relancer sans risque.
# Usage manuel possible : bash setup-spotify.sh

set -u

USER_HOME="/config"
DESKTOP="$USER_HOME/Desktop"
LAUNCHER="$DESKTOP/Spotify.sh"
OWNER_UID="${PUID:-1000}"
OWNER_GID="${PGID:-1000}"

log() { printf '[spotify-setup] %s\n' "$*"; }

if ! command -v google-chrome >/dev/null 2>&1; then
  log "google-chrome absent de l'image : lancer 'docker compose build' puis 'up -d'"
  exit 0
fi

mkdir -p "$DESKTOP"
cat > "$LAUNCHER" <<'LAUNCH'
#!/usr/bin/env bash
google-chrome --no-sandbox --app=https://open.spotify.com/ >/dev/null 2>&1 &
LAUNCH
chmod 755 "$LAUNCHER"
chown -R "$OWNER_UID:$OWNER_GID" "$DESKTOP"
log "Lanceur prêt : $LAUNCHER"

# Widevine : Chrome le télécharge lui-même au premier lancement, dans
# /config/.config/google-chrome (volume persistant). Pas de copie système nécessaire.
if find "$USER_HOME/.config/google-chrome" -name libwidevinecdm.so 2>/dev/null | grep -q .; then
  log "Widevine présent"
else
  log "Widevine pas encore téléchargé : ouvrir Chrome puis chrome://components > Widevine > Vérifier la mise à jour"
fi

# Mise à jour du dépôt linuxmedia à chaque démarrage (dépôt public, pas de token).
REPO_URL="https://github.com/xcs400/linuxmedia.git"
REPO_DIR="$USER_HOME/linuxmedia"
if [ -d "$REPO_DIR/.git" ]; then
  git -C "$REPO_DIR" pull --ff-only || log "pull impossible (modifications locales ?)"
else
  git clone "$REPO_URL" "$REPO_DIR" || log "clone impossible (réseau ?)"
fi
[ -d "$REPO_DIR" ] && chown -R "$OWNER_UID:$OWNER_GID" "$REPO_DIR"
log "Dépôt : $REPO_DIR"

# Widevine pour Chromium : copie depuis Google Chrome, refaite à chaque démarrage
# (la copie système est perdue quand le conteneur est recréé).
WV_FILE=$(find /opt/google/chrome "$USER_HOME/.config/google-chrome" -name libwidevinecdm.so 2>/dev/null | head -1)
if [ -n "$WV_FILE" ]; then
  WV_ROOT=$(dirname "$(dirname "$(dirname "$WV_FILE")")")
  if [ -f "$WV_ROOT/manifest.json" ]; then
    SUDO=""; [ "$(id -u)" -ne 0 ] && SUDO="sudo"
    for dir in /usr/lib/chromium /usr/lib/chromium-browser; do
      [ -d "$dir" ] || continue
      $SUDO rm -rf "$dir/WidevineCdm"
      $SUDO mkdir -p "$dir/WidevineCdm"
      $SUDO cp -r "$WV_ROOT/." "$dir/WidevineCdm/" && log "Widevine copié dans $dir"
    done
  else
    log "Widevine trouvé mais incomplet ($WV_ROOT) : copie ignorée"
  fi
else
  log "Widevine introuvable : ouvrir Chrome puis chrome://components pour le télécharger"
fi
