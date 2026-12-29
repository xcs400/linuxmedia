FROM lscr.io/linuxserver/webtop:ubuntu-xfce

ENV DEBIAN_FRONTEND=noninteractive
ARG NODE_VERSION=22.20.0

# Paquets système, Google Chrome, ffmpeg, Node.js (requis par pi-agent et pi-web).
RUN apt-get update \
 && apt-get install -y --no-install-recommends wget curl ca-certificates git xz-utils pulseaudio-utils ffmpeg python3 icecast2 \
 && wget -q -O /tmp/chrome.deb https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb \
 && apt-get install -y --no-install-recommends /tmp/chrome.deb \
 && rm -f /tmp/chrome.deb \
 && ARCH="$(dpkg --print-architecture)" \
 && case "$ARCH" in amd64) NODE_ARCH=x64 ;; arm64) NODE_ARCH=arm64 ;; *) echo "Architecture non supportée: $ARCH" && exit 1 ;; esac \
 && wget -q -O /tmp/node.tar.xz "https://nodejs.org/dist/v${NODE_VERSION}/node-v${NODE_VERSION}-linux-${NODE_ARCH}.tar.xz" \
 && tar -xJf /tmp/node.tar.xz -C /usr/local --strip-components=1 \
 && rm -f /tmp/node.tar.xz \
 && npm install -g @agegr/pi-web@latest \
 && node --version \
 && rm -rf /var/lib/apt/lists/*

# Script de réglages exécuté à chaque démarrage du conteneur (root, avant le bureau).
COPY setup-spotify.sh /custom-cont-init.d/10-setup-spotify.sh
RUN chmod 755 /custom-cont-init.d/10-setup-spotify.sh
