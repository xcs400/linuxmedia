#!/bin/bash
# install-rclone.sh : installe rclone dans le conteneur (Home Assistant OS / Docker)
set -e

echo "[install-rclone] Vérification de rclone…"

if command -v rclone >/dev/null 2>&1; then
  echo "[install-rclone] rclone déjà installé : $(rclone version | head -1)"
  exit 0
fi

echo "[install-rclone] Installation de rclone via apt…"
apt-get update
apt-get install -y rclone

echo "[install-rclone] Installation terminée : $(rclone version | head -1)"
