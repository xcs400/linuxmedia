#!/bin/bash
# backup-to-nas.sh : sauvegarde uniquement /config/recordings/ vers le NAS
set -e

LOG="/config/recordings/rclone-backup.log"
DEST="nas:freebox/linuxmedia/recordings"

mkdir -p /config/recordings

echo "=== $(date) : Démarrage sauvegarde rclone ===" >> "$LOG"

echo "--- Sauvegarde /config/recordings/ ---" >> "$LOG"
rclone copy /config/recordings/ "$DEST" --update --min-age 120s --exclude '**(incomplet)**' --exclude 'covers/**' --log-file="$LOG" >> "$LOG" 2>&1

echo "=== $(date) : Sauvegarde terminée ===" >> "$LOG"
