#!/bin/bash
# backup-to-nas.sh : synchronise /config/recordings/ vers le NAS en MIROIR EXACT
#
# rclone sync : le NAS devient la copie exacte de /config/recordings/
#   - les fichiers nouveaux/modifiés sont copiés
#   - tout fichier en trop sur le NAS (absent de /config/recordings) est SUPPRIMÉ
#   - /config/recordings/ n'est JAMAIS modifié (sync = sens unique source -> dest)
set -e

LOG="/config/recordings/rclone-backup.log"
DEST="nas:freebox/linuxmedia/recordings"

mkdir -p /config/recordings

echo "=== $(date) : Démarrage synchronisation rclone (miroir) ===" >> "$LOG"

# --min-age 120s     : n'envoie pas un fichier en cours d'enregistrement
# --exclude '*.log'  : les logs de la synchro ne partent pas sur le NAS
# --delete-excluded  : ... et les éventuels .log restés sur le NAS sont purgés
rclone sync /config/recordings/ "$DEST" \
  --min-age 120s \
  --exclude '*.log' \
  --delete-excluded \
  --fast-list \
  --log-level INFO \
  --log-file="$LOG" >> "$LOG" 2>&1

echo "=== $(date) : Synchronisation terminée ===" >> "$LOG"
