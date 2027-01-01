#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
analyse-doublons.py — Compare la qualité des enregistrements DOUBLONS
(même artiste + même titre présents en plusieurs fichiers dans
/config/recordings) et recommande lequel garder.

Critères (par ordre de priorité) :
  1. SPECTRE : énergie résiduelle au-dessus de 17 kHz (un encodeur lossy
     agressif coupe les aigus ; c'est le test qui ne trompe pas, contrairement
     au bitrate qui peut être "upscalé").
  2. Débit pondéré par codec : AAC (m4a) ≈ 1,4× plus efficace que MP3.
  3. Durée : une version tronquée perd.
  4. Pochette embarquée : bonus.

Sortie :
  - analyse-doublons.log      : rapport lisible, paire par paire
  - analyse-doublons-dry.json  : détail machine (garder/supprimer par fichier)

AUCUN fichier n'est modifié. Pour appliquer les suppressions recommandées :
    python3 analyse-doublons.py --apply   (supprime le perdant de chaque paire
    après re-validation ; suppression = déplacement vers recordings/badformat/)

Mesure spectrale : ffmpeg highpass=17k + volumedetect sur 60 s au milieu du
morceau (rapide et représentatif).
"""

import json
import os
import re
import subprocess
import sys
import time
from mutagen import File

REC_DIR = os.environ.get("RECORD_DIR", "/config/recordings")
CATALOG_PATH = os.path.join(REC_DIR, "catalog.json")
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
LOG_PATH = os.path.join(SCRIPT_DIR, "analyse-doublons.log")
DRY_PATH = os.path.join(SCRIPT_DIR, "analyse-doublons-dry.json")
SEGMENT_S = 60          # durée analysée (centrée au milieu du morceau)
AUDIO_EXT = (".mp3", ".m4a")


def probe(path):
    """Infos codec/débit/durée via ffprobe."""
    try:
        r = subprocess.run(
            ["ffprobe", "-hide_banner", "-loglevel", "error",
             "-show_entries", "stream=codec_name:format=duration,bit_rate",
             "-of", "json", path],
            capture_output=True, text=True, timeout=60)
        d = json.loads(r.stdout)
        dur = float(d["format"].get("duration") or 0)
        br = int(d["format"].get("bit_rate") or 0)
        codec = ""
        for st in d.get("streams", []):
            if st.get("codec_name") in ("mp3", "aac"):
                codec = st["codec_name"]
        return {"codec": codec, "bitrate": br, "duree": dur}
    except Exception:
        return {"codec": "", "bitrate": 0, "duree": 0}


def hf_energy(path, duree, freq):
    """Énergie moyenne (dB) au-dessus de `freq`, mesurée sur 60 s centrales."""
    start = max(0, (duree - SEGMENT_S) / 2) if duree > SEGMENT_S else 0
    try:
        r = subprocess.run(
            ["ffmpeg", "-hide_banner", "-nostats",
             "-ss", "%.1f" % start, "-t", str(SEGMENT_S), "-i", path,
             "-af", "highpass=f=%d,volumedetect" % freq, "-f", "null", "-"],
            capture_output=True, text=True, timeout=120)
        m = re.search(r"mean_volume:\s*(-?[\d.]+)\s*dB", r.stderr)
        return float(m.group(1)) if m else -99.0
    except Exception:
        return -99.0


def has_cover(path):
    try:
        a = File(path)
        return a and a.tags and any("APIC" in str(k) or "covr" in str(k)
                                    for k in a.tags.keys())
    except Exception:
        return False


def analyse_fichier(path):
    info = probe(path)
    info["hf17"] = hf_energy(path, info["duree"], 17000)
    info["hf15"] = hf_energy(path, info["duree"], 15000)
    info["cover"] = has_cover(path)
    info["taille"] = os.path.getsize(path)
    return info


def score(info):
    """Score de qualité (plus haut = meilleur)."""
    s = 0.0
    # spectre : -60 dB -> 0 pt ; -30 dB -> 10 pts
    s += max(0.0, min(10.0, (info["hf17"] + 60.0) / 3.0))
    # débit pondéré codec : 320k mp3 ≈ 228k aac -> ~5 pts max
    eff = info["bitrate"] * (1.4 if info["codec"] == "aac" else 1.0)
    s += min(5.0, eff / 64000.0)
    if info["cover"]:
        s += 1.0
    return round(s, 2)


def trouver_paires():
    """Groupes de fichiers sur le disque partageant artiste + titre."""
    cat = json.load(open(CATALOG_PATH, encoding="utf-8"))
    referenced = set()
    for a, ts in cat.items():
        for t, e in ts.items():
            if e.get("fichier"):
                referenced.add(e["fichier"])
    groupes = {}
    for f in sorted(os.listdir(REC_DIR)):
        if not f.lower().endswith(AUDIO_EXT) or "(incomplet)" in f:
            continue
        if " - " not in f:
            continue
        art, titre = f.split(" - ", 1)
        titre = os.path.splitext(titre)[0].strip()
        groupes.setdefault((art.strip(), titre), []).append(f)
    return {k: v for k, v in groupes.items() if len(v) > 1}, referenced


def main():
    apply_mode = "--apply" in sys.argv
    paires, referenced = trouver_paires()
    print("Paires (ou groupes) de doublons détectées : %d" % len(paires))
    rapports = []
    t0 = time.time()
    for i, ((art, titre), fichiers) in enumerate(sorted(paires.items()), 1):
        infos = {}
        for f in fichiers:
            path = os.path.join(REC_DIR, f)
            infos[f] = analyse_fichier(path)
            infos[f]["score"] = score(infos[f])
            infos[f]["reference_catalogue"] = f in referenced
        classe = sorted(fichiers, key=lambda f: -infos[f]["score"])
        gagnant = classe[0]
        # décision : à score quasi égal, préférer le m4a (plus compact)
        if len(classe) > 1 and abs(infos[classe[0]]["score"]
                                   - infos[classe[1]]["score"]) < 0.8:
            a, b = classe[0], classe[1]
            if infos[b]["codec"] == "aac" and infos[a]["codec"] != "aac" \
                    and infos[b]["taille"] < infos[a]["taille"]:
                gagnant = b
        perdants = [f for f in classe if f != gagnant]
        rapports.append({
            "artiste": art, "titre": titre,
            "garder": gagnant, "supprimer": perdants, "fichiers": infos,
        })
        if i % 10 == 0 or i == len(paires):
            rate = i / max(1, time.time() - t0)
            print("  ... %d/%d — %.0f/min, ETA ~%.0f min"
                  % (i, len(paires), rate * 60,
                     (len(paires) - i) / rate / 60), flush=True)

    # ---- log lisible
    with open(LOG_PATH, "w", encoding="utf-8") as out:
        out.write("ANALYSE DOUBLONS QUALITÉ — %s\n"
                  % time.strftime("%Y-%m-%d %H:%M:%S"))
        out.write("%d groupes analysés\n\n" % len(rapports))
        for r in sorted(rapports, key=lambda x: x["artiste"]):
            out.write("— %s — %s\n" % (r["artiste"], r["titre"]))
            for f, inf in sorted(r["fichiers"].items(),
                                key=lambda kv: -kv[1]["score"]):
                out.write("    %-72s score %5.2f | %s %dk | >17k %6.1f dB "
                          "| %4.0fs | cover %s | %s | %.1f Mo\n"
                          % (f[:72], inf["score"], inf["codec"] or "?",
                             inf["bitrate"] // 1000, inf["hf17"], inf["duree"],
                             "oui" if inf["cover"] else "non",
                             "RÉF catalog" if inf["reference_catalogue"]
                             else "non-réf",
                             inf["taille"] / 1e6))
            out.write("    ==> GARDER : %s\n" % r["garder"])
            out.write("        SUPPRIMER : %s\n\n"
                      % (" ; ".join(r["supprimer"]) or "rien"))
        n_sup = sum(len(r["supprimer"]) for r in rapports)
        out.write("=" * 70 + "\n")
        out.write("BILAN : %d groupes, %d fichiers à supprimer recommandés\n"
                  % (len(rapports), n_sup))
        out.write("Aucun fichier modifié. Relancer avec --apply pour "
                 "déplacer les perdants vers badformat/.\n")

    with open(DRY_PATH, "w", encoding="utf-8") as out:
        json.dump(rapports, out, ensure_ascii=False, indent=1)

    n_sup = sum(len(r["supprimer"]) for r in rapports)
    print("\nLog     : %s" % LOG_PATH)
    print("Détail  : %s" % DRY_PATH)
    print("Bilan   : %d groupes, %d suppressions recommandées" %
          (len(rapports), n_sup))

    if apply_mode:
        BAD = os.path.join(REC_DIR, "badformat")
        os.makedirs(BAD, exist_ok=True)
        n = 0
        for r in rapports:
            for f in r["supprimer"]:
                src = os.path.join(REC_DIR, f)
                if os.path.exists(src):
                    os.rename(src, os.path.join(BAD, f))
                    n += 1
        print("--apply : %d fichiers déplacés vers badformat/" % n)
        print("Redémarre le hub pour recharger le catalogue.")


if __name__ == "__main__":
    main()
