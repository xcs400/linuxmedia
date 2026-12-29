#!/usr/bin/env bash
# test-hub-search.sh : teste l'interface spotify-hub (page + API).
# Usage : bash ~/linuxmedia/test-hub-search.sh [http://127.0.0.1:8091]
set -u
HUB="${1:-http://127.0.0.1:8091}"

echo "== Test du hub : $HUB =="
echo

# 1. Page web
code=$(curl -s -o /dev/null -w "%{http_code}" "$HUB/")
[ "$code" = "200" ] && echo "PASS  page / répond 200" || { echo "FAIL  page / répond $code"; exit 1; }
grep -q "What do you want to play?" <(curl -s "$HUB/") \
  && echo "PASS  la box de recherche est présente" \
  || echo "FAIL  box de recherche absente de la page"

# 2. API state
curl -s "$HUB/api/state" | grep -q '"title"' \
  && echo "PASS  /api/state répond" \
  || echo "FAIL  /api/state ne répond pas"

# 3. Recherche
echo
echo "-- Recherche « Pasaporte » --"
curl -s "$HUB/api/search?q=Pasaporte" > /tmp/test-search.json
python3 - <<'EOF'
import json
d = json.load(open("/tmp/test-search.json"))
if not d.get("ok"):
    print("FAIL  /api/search : ", d.get("error"))
    raise SystemExit(1)
print(f"PASS  /api/search → {len(d['results'])} résultats")
r = d["results"][0]
print(f"      premier résultat : {r['title']} — {r['artist']}")
print(f"      href : {r['href']}")
EOF

echo
echo "Les tests de lecture automatisée sont dans test/test-hub-play.js :"
echo "  node ~/linuxmedia/test/test-hub-play.js"
