#!/bin/bash
# watch-recordings.sh : surveille /config/recordings/ et déclenche le backup NAS en cas de modif
set -e

RECORDINGS_DIR="/config/recordings"
BACKUP_SCRIPT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/backup-to-nas.sh"
LOG="/config/recordings/rclone-watch.log"

mkdir -p "$RECORDINGS_DIR"

echo "=== $(date) : watch-recordings.sh démarré (surveillance de $RECORDINGS_DIR) ===" >> "$LOG"

if command -v inotifywait >/dev/null 2>&1; then
  echo "=== $(date) : mode inotifywait (temps réel) ===" >> "$LOG"
  while true; do
    inotifywait -r -e modify,create,delete,move "$RECORDINGS_DIR" >> "$LOG" 2>&1
    sleep 5
    echo "=== $(date) : Modification détectée, lancement du backup ===" >> "$LOG"
    bash "$BACKUP_SCRIPT"
  done
else
  echo "=== $(date) : mode polling (vérification toutes les 60 s) ===" >> "$LOG"
  while true; do
    sleep 60
    # Vérifie si au moins un fichier a été modifié dans /config/recordings/ depuis la
    # dernière vérification. Les fichiers .log sont exclus : ils sont écrits par le
    # backup lui-même et déclencheraient une boucle infinie de sauvegardes.
    if find "$RECORDINGS_DIR" -type f -newermt "60 seconds ago" ! -name '*.log' 2>/dev/null | grep -q .; then
      echo "=== $(date) : Modification détectée, lancement du backup ===" >> "$LOG"
      bash "$BACKUP_SCRIPT"
    fi
  done
fi
