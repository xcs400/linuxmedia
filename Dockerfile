FROM lscr.io/linuxserver/webtop:ubuntu-xfce

ENV DEBIAN_FRONTEND=noninteractive

# Paquets système installés dans l'image : ils survivent aux recréations du conteneur.
RUN apt-get update \
 && apt-get install -y --no-install-recommends wget ca-certificates git pulseaudio-utils ffmpeg \
 && wget -q -O /tmp/chrome.deb https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb \
 && apt-get install -y --no-install-recommends /tmp/chrome.deb \
 && rm -rf /tmp/chrome.deb /var/lib/apt/lists/*

# Script de réglages exécuté à chaque démarrage du conteneur (root, avant le bureau).
COPY setup-spotify.sh /custom-cont-init.d/10-setup-spotify.sh
RUN chmod 755 /custom-cont-init.d/10-setup-spotify.sh
