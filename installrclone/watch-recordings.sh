#!/bin/bash
# watch-recordings.sh : surveille /config/recordings/ et déclenche la synchro NAS
# en cas de modification (ajout, modification, suppression, renommage).
set -e

RECORDINGS_DIR="/config/recordings"
BACKUP_SCRIPT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/backup-to-nas.sh"
LOG="/config/recordings/rclone-watch.log"
# état du polling (empreinte des fichiers) : hors de /config/recordings pour
# ne pas polluer le miroir exact
STATE_FILE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/.cache/watch-recordings.state"

mkdir -p "$RECORDINGS_DIR" "$(dirname "$STATE_FILE")"

echo "=== $(date) : watch-recordings.sh démarré (surveillance de $RECORDINGS_DIR) ===" >> "$LOG"

# Empreinte du contenu de /config/recordings : nom + taille de chaque fichier.
# Un fichier supprimé, renommé ou dont la taille change -> empreinte différente.
snapshot() {
  find "$RECORDINGS_DIR" -type f ! -name '*.log' -printf '%P %s\n' 2>/dev/null | sort | md5sum | cut -d' ' -f1
}

lance_backup() {
  echo "=== $(date) : Modification détectée, lancement de la synchro ===" >> "$LOG"
  bash "$BACKUP_SCRIPT"
}

if command -v inotifywait >/dev/null 2>&1; then
  echo "=== $(date) : mode inotifywait (temps réel) ===" >> "$LOG"
  while true; do
    inotifywait -r -e modify,create,delete,move "$RECORDINGS_DIR" >> "$LOG" 2>&1
    sleep 5
    lance_backup
  done
else
  echo "=== $(date) : mode polling (vérification toutes les 60 s) ===" >> "$LOG"
  # empreinte de référence, sans sauvegarde au démarrage
  PREV=$(snapshot)
  while true; do
    sleep 60
    CUR=$(snapshot)
    # 1) empreinte différente : ajout, suppression, renommage, taille modifiée
    # 2) ou fichier modifié dans les 60 dernières secondes : même taille mais
    #    contenu changé (retaggage) — l'empreinte ne le voit pas, l'heure si.
    # Les fichiers .log sont exclus des deux contrôles : ils sont écrits par la
    # synchro elle-même et déclencheraient une boucle infinie.
    if [ "$CUR" != "$PREV" ] || \
       find "$RECORDINGS_DIR" -type f -newermt "60 seconds ago" ! -name '*.log' 2>/dev/null | grep -q .; then
      PREV="$CUR"
      lance_backup
      PREV=$(snapshot)   # re-empreinte après la synchro (elle n'écrit que des .log)
    fi
  done
fi
