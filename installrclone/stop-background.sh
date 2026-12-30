#!/bin/bash
# stop-background.sh : arrête le watcher de sauvegarde rclone
set -e

echo "=== Arrêt du watcher rclone ==="

pkill -f "watch-recordings.sh" 2>/dev/null || echo "Aucun watcher en cours"

echo "=== Terminé ==="
