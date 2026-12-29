#!/usr/bin/env bash
# spotify-webtop-setup.sh
# - installe les dépendances manquantes
# - installe Google Chrome si absent
# - récupère Widevine depuis Chrome et le copie dans Chromium (si ce n'est pas un snap)
# - vérifie PulseAudio
# - crée un lanceur Spotify sur le bureau
# Usage : bash spotify-webtop-setup.sh

set -u

log()  { printf '\033[1;34m[..]\033[0m %s\n' "$*"; }
ok()   { printf '\033[1;32m[OK]\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m[!!]\033[0m %s\n' "$*"; }
die()  { printf '\033[1;31m[KO]\033[0m %s\n' "$*"; exit 1; }

if [ "$(id -u)" -eq 0 ]; then SUDO=""; else SUDO="sudo"; fi
export DEBIAN_FRONTEND=noninteractive

CHROME_DEB_URL="https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb"
WV_REPO="https://github.com/proprietary/chromium-widevine.git"
WORKDIR="$HOME/Desktop/chromium-widevine"
LAUNCHER="$HOME/Desktop/Spotify.sh"
WV_ROOT=""
BROWSER=""

# 1. Dépendances de base
install_base() {
  log "Vérification des dépendances de base"
  local pkgs="wget curl git unzip ca-certificates pulseaudio-utils pulseaudio"
  local missing="" p
  for p in $pkgs; do
    dpkg -s "$p" >/dev/null 2>&1 || missing="$missing $p"
  done
  if [ -n "$missing" ]; then
    log "Installation :$missing"
    $SUDO apt-get update -qq || die "apt-get update a échoué"
    $SUDO apt-get install -y -qq $missing || die "installation des dépendances a échoué"
  fi
  ok "Dépendances de base présentes"
}

# 2. Google Chrome
install_chrome() {
  if command -v google-chrome >/dev/null 2>&1; then
    ok "Google Chrome déjà installé"
    return
  fi
  log "Installation de Google Chrome"
  wget -q -O /tmp/chrome.deb "$CHROME_DEB_URL" || die "téléchargement de Chrome impossible (réseau ?)"
  $SUDO apt-get install -y -qq /tmp/chrome.deb || die "installation de Chrome échouée"
  rm -f /tmp/chrome.deb
  ok "Google Chrome installé"
}

# 3. Trouver la bibliothèque Widevine et la racine de son dossier
find_widevine_lib() {
  find /opt/google/chrome "$HOME/.config/google-chrome" /root/.config/google-chrome \
       -name libwidevinecdm.so 2>/dev/null | head -n1
}

ensure_widevine_source() {
  local lib
  lib="$(find_widevine_lib)"
  if [ -z "$lib" ]; then
    log "Widevine absent : lancement bref de Chrome pour qu'il le télécharge (environ 60 s)"
    google-chrome --no-sandbox about:blank >/dev/null 2>&1 &
    local pid=$!
    sleep 60
    kill "$pid" 2>/dev/null
    sleep 2
    lib="$(find_widevine_lib)"
  fi
  if [ -z "$lib" ]; then
    die "Widevine introuvable. Ouvrez Google Chrome, allez sur chrome://components, cliquez sur « Vérifier la mise à jour » pour Widevine, puis relancez ce script."
  fi

  # Remonter depuis la bibliothèque jusqu'au dossier qui contient manifest.json
  local d
  d="$(dirname "$lib")"
  while [ "$d" != "/" ] && [ ! -f "$d/manifest.json" ]; do
    d="$(dirname "$d")"
  done
  if [ ! -f "$d/manifest.json" ]; then
    die "Impossible de trouver manifest.json au-dessus de $lib"
  fi
  WV_ROOT="$d"

  local ver
  ver="$(grep -o '"version": *"[^"]*"' "$WV_ROOT/manifest.json" | head -n1)"
  ok "Widevine trouvé dans $WV_ROOT ($ver)"
}

# 4. Copier Widevine dans Chromium (sauf snap)
install_widevine_chromium() {
  local chromium_bin
  chromium_bin="$(command -v chromium-browser || command -v chromium || true)"
  if [ -z "$chromium_bin" ]; then
    warn "Chromium n'est pas installé : Google Chrome sera utilisé"
    return 1
  fi
  if readlink -f "$chromium_bin" | grep -q snap; then
    warn "Chromium est un snap : Widevine ne peut pas y être installé. Google Chrome sera utilisé"
    return 1
  fi

  local dir copied=0
  for dir in /usr/lib/chromium /usr/lib/chromium-browser; do
    [ -d "$dir" ] || continue
    log "Copie de Widevine dans $dir/WidevineCdm"
    $SUDO rm -rf "$dir/WidevineCdm"
    $SUDO mkdir -p "$dir/WidevineCdm"
    if $SUDO cp -r "$WV_ROOT/." "$dir/WidevineCdm/"; then
      copied=1
    else
      warn "Copie vers $dir échouée"
    fi
  done
  [ "$copied" -eq 1 ] || { warn "Aucun dossier Chromium trouvé pour Widevine"; return 1; }

  # Vérification : la bibliothèque doit être à l'emplacement attendu
  if ls /usr/lib/chromium*/WidevineCdm/_platform_specific/linux_x64/libwidevinecdm.so >/dev/null 2>&1; then
    ok "Widevine installé dans Chromium"
    return 0
  fi
  warn "Widevine ne semble pas installé correctement dans Chromium"
  return 1
}

# 5. PulseAudio
check_audio() {
  log "Vérification de PulseAudio"
  if pactl info >/dev/null 2>&1; then
    ok "PulseAudio répond"
    return
  fi
  warn "PulseAudio ne répond pas : tentative de démarrage"
  if command -v start-pulseaudio-x11 >/dev/null 2>&1; then
    start-pulseaudio-x11 >/dev/null 2>&1
  fi
  pulseaudio --start --exit-idle-time=-1 >/dev/null 2>&1
  sleep 2
  if pactl info >/dev/null 2>&1; then
    ok "PulseAudio démarré"
  else
    warn "PulseAudio toujours KO : vérifiez PULSE_SERVER et les logs du conteneur"
  fi
}

# 6. Dépôt de test (page test-widevine.html)
fetch_test_page() {
  if [ -f "$WORKDIR/test-widevine.html" ]; then
    ok "Page de test présente"
    return
  fi
  log "Téléchargement de la page de test"
  git clone -q "$WV_REPO" "$WORKDIR" && ok "Page de test téléchargée" \
    || warn "Clonage impossible : la page de test ne sera pas disponible"
}

# 7. Lanceur Spotify sur le bureau
create_launcher() {
  mkdir -p "$(dirname "$LAUNCHER")"
  cat > "$LAUNCHER" <<EOF
#!/usr/bin/env bash
$BROWSER --no-sandbox --app=https://open.spotify.com/ >/dev/null 2>&1 &
EOF
  chmod +x "$LAUNCHER"
  ok "Lanceur créé : $LAUNCHER"
}

main() {
  install_base
  install_chrome
  ensure_widevine_source

  BROWSER="google-chrome"
  if install_widevine_chromium; then
    BROWSER="$(command -v chromium-browser || command -v chromium)"
  fi

  check_audio
  fetch_test_page
  create_launcher

  echo
  ok "Installation terminée. Navigateur utilisé : $BROWSER"
  echo "Test Widevine : $BROWSER --no-sandbox $WORKDIR/test-widevine.html &"
  echo "Puis vérifiez le test : il doit afficher « Widevine found! »."
  echo "Lancer Spotify : $LAUNCHER"
}

main "$@"