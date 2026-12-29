#!/usr/bin/env bash
# analyze-recordings.sh
# Analyse en lot les enregistrements (.mp3) : niveau moyen, niveau max,
# et nombre d'échantillons à 0 dB (signe d'écrêtage).
#
# Usage : bash ~/linuxmedia/analyze-recordings.sh [dossier]
#   dossier par défaut : ~/recordings  (ou $RECORD_DIR)
#   Résultat affiché + enregistré dans <dossier>/analyse.csv

set -u

DIR="${1:-${RECORD_DIR:-$HOME/recordings}}"
CSV="$DIR/analyse.csv"

if ! command -v ffmpeg >/dev/null 2>&1; then
  echo "ffmpeg introuvable"; exit 1
fi
if [ ! -d "$DIR" ]; then
  echo "Dossier introuvable : $DIR"; exit 1
fi

echo "fichier;moyen_dB;max_dB;echantillons_0dB;verdict" > "$CSV"
printf '%-90s %10s %8s %14s  %s\n' "Fichier" "Moyen dB" "Max dB" "Échant. 0dB" "Verdict"

count=0; sat=0
while IFS= read -r -d '' f; do
  count=$((count+1))
  out=$(ffmpeg -nostdin -hide_banner -nostats -i "$f" -af volumedetect -f null - 2>&1)
  mean=$(printf '%s\n' "$out" | awk -F': ' '/mean_volume/ {print $2}' | awk '{print $1}')
  max=$(printf '%s\n' "$out" | awk -F': ' '/max_volume/ {print $2}' | awk '{print $1}')
  h0=$(printf '%s\n' "$out" | awk -F': ' '/histogram_0db/ {print $2}')
  if [ -z "$max" ]; then
    printf '%-90s %s\n' "$(basename "$f")" "illisible"
    echo "$(basename "$f");;;;illisible" >> "$CSV"
    continue
  fi
  h0=${h0:-0}
  if awk -v m="$max" -v h="$h0" 'BEGIN{exit !(m >= -0.1 || h > 0)}'; then
    verdict="SATURÉ ?"; sat=$((sat+1))
  elif awk -v m="$max" 'BEGIN{exit !(m < -60)}'; then
    verdict="SILENCE"
  elif awk -v m="$max" 'BEGIN{exit !(m < -6)}'; then
    verdict="faible"
  else
    verdict="OK"
  fi
  printf '%-90s %10s %8s %14s  %s\n' "$(basename "$f")" "$mean" "$max" "$h0" "$verdict"
  echo "$(basename "$f");$mean;$max;$h0;$verdict" >> "$CSV"
done < <(find "$DIR" -maxdepth 1 -type f -name '*.mp3' -print0 | sort -z)

echo
echo "$count fichier(s) analysé(s), $sat signalé(s) comme saturés."
echo "Détail : $CSV"
