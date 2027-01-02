#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
nettoie-flat.py — Supprime de /config/flat tous les fichiers à suffixe
« (2) », « (3) »… : « xxx (2).mp3 » disparaît, « xxx.mp3 » reste.

Pas de hachage : la règle est le NOM. Un fichier « (n) » dont la base
n'existe pas (« orphelin ») est supprimé aussi — il est listé dans le
rapport pour vérification (sa source reste sur le partage SMB).

import-musique.json est mis à jour pour chaque fichier supprimé :
  - destination / destination_mp3 / nouveau_nom(*) repris sur le fichier
    de base s'il existe dans /flat
  - sinon : conversion remise à zéro (le .wma sera reconverti sous le nom
    de base, désormais libre) ou source marquée perdue

RIEN n'est touché dans /config/recordings (ni fichier, ni champs du JSON) :
les publications périmées seront recalées par nettoie-doublons.py quand
il nettoiera recordings.

Usage :
    python3 nettoie-flat.py            # SIMULATION (rien n'est modifié)
    python3 nettoie-flat.py --apply    # supprime réellement

À lancer IMPORT ARRÊTÉ (l'import garde son état en mémoire et écraserait
le JSON à sa prochaine sauvegarde).
"""

import argparse
import json
import os
import re

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
FLAT_DIR = os.environ.get("FLAT_DIR", "/config/flat")
IMPORT_JSON = os.path.join(SCRIPT_DIR, "import-musique.json")
# Suffixe de doublon : 1 à 3 chiffres. Les ANNÉES « (2014) » (4 chiffres)
# sont des titres légitimes, pas des doublons. Seul le groupe capturant
# est l'extension (utilisé par canon()).
SUFF = re.compile(r" \(\d{1,3}\)(\.(mp3|m4a|wma))$")


def canon(f):
    """Retire TOUS les suffixes « (n) » : « x (2) (3).mp3 » → « x.mp3 »."""
    while True:
        m = SUFF.search(f)
        if not m:
            return f
        f = f[:m.start()] + m.group(1)


def supprimes():
    """[(nom_supprimé, nom_de_base)] pour tous les fichiers à suffixe."""
    out = []
    for f in sorted(os.listdir(FLAT_DIR)):
        if SUFF.search(f):
            out.append((f, canon(f)))
    return out


def maj_import(paires):
    with open(IMPORT_JSON, encoding="utf-8") as fh:
        st = json.load(fh)
    m = {sup: base for sup, base in paires}
    touches = 0
    for e in st.get("fichiers", {}).values():
        dest = e.get("destination")
        if dest and os.path.basename(dest) in m:
            base = m[os.path.basename(dest)]
            surv = os.path.join(FLAT_DIR, base)
            if os.path.exists(surv):
                e["destination"] = surv
                e["nouveau_nom"] = base
                e["note"] = "doublon (n) supprimé : repris sur %s" % base
            else:
                e["note"] = "doublon (n) supprimé, base absente : source perdue"
            touches += 1
        dmp3 = e.get("destination_mp3")
        if dmp3 and os.path.basename(dmp3) in m:
            base = m[os.path.basename(dmp3)]
            surv = os.path.join(FLAT_DIR, base)
            if os.path.exists(surv) and os.path.splitext(base)[1].lower() != ".wma":
                e["destination_mp3"] = surv
                e["nouveau_nom_mp3"] = base
                e["converti_note"] = "doublon (n) supprimé : repris sur %s" % base
            else:
                # pas de base : le .wma sera reconverti, le nom de base est libre
                e["converti"] = False
                e.pop("destination_mp3", None)
                e.pop("nouveau_nom_mp3", None)
                e.pop("converti_note", None)
                e["note"] = "conversion à refaire sous le nom de base"
            touches += 1
    if touches:
        tmp = IMPORT_JSON + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(st, fh, ensure_ascii=False, indent=1)
        os.replace(tmp, IMPORT_JSON)
    return touches


def main():
    ap = argparse.ArgumentParser(description="Supprime les fichiers « (2) », « (3) »… de /flat")
    ap.add_argument("--apply", action="store_true", help="supprime réellement (défaut : simulation)")
    args = ap.parse_args()

    import subprocess
    if subprocess.run(["pgrep", "-f", "python3 -u import-musique"],
                      capture_output=True).stdout.strip():
        print("! Arrête d'abord l'import : son état mémoire écraserait le JSON.")
        raise SystemExit(1)

    paires = supprimes()
    if not paires:
        print("Aucun fichier à suffixe « (n) » dans %s." % FLAT_DIR)
        return
    espace = 0
    orphelins = 0
    for sup, base in paires:
        taille = os.path.getsize(os.path.join(FLAT_DIR, sup))
        espace += taille
        a_base = os.path.exists(os.path.join(FLAT_DIR, base))
        if not a_base:
            orphelins += 1
        print("%s  (%.1f Mo)%s" % (sup, taille / 1e6,
              "" if a_base else "  ← ORPHELIN (pas de « %s »)" % base))
    print("=" * 60)
    print("Fichiers à supprimer : %d | espace récupéré : %.1f Mo | orphelins : %d"
          % (len(paires), espace / 1e6, orphelins))

    if not args.apply:
        print("\nSIMULATION — relance avec --apply pour exécuter.")
        return

    for sup, _ in paires:
        os.remove(os.path.join(FLAT_DIR, sup))
    n = maj_import(paires)
    print("Supprimés. import-musique.json : %d entrée(s) recale(s)." % n)
    if orphelins:
        print("ATTENTION : %d orphelin(s) supprimé(s) sans fichier de base." % orphelins)


if __name__ == "__main__":
    main()
