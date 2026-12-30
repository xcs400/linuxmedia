#!/bin/bash
# start-background.sh : installe rclone, configure le remote NAS et lance le watcher en arrière-plan
set -e

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR"

echo "=== Démarrage de l'installation et de la sauvegarde rclone ==="

# 1. Installation de rclone
bash install-rclone.sh

# 2. Configuration du remote nas
bash setup-rclone.sh

# 3. Première sauvegarde immédiate
echo "=== Première sauvegarde immédiate ==="
bash backup-to-nas.sh

# 4. Lancer le watcher en arrière-plan (si pas déjà lancé)
if pgrep -f "watch-recordings.sh" > /dev/null 2>&1; then
  echo "watch-recordings.sh est déjà en cours d'exécution"
else
  nohup bash watch-recordings.sh > /dev/null 2>&1 &
  disown
  echo "watch-recordings.sh lancé en arrière-plan (PID $!)"
fi

echo "=== Installation terminée. Le backup automatique est actif ==="
