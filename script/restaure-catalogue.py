#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
restaure-catalogue.py — Restaure dans catalog.json les entrées perdues.

Historique : les entrées du catalogue SANS fichier ("fichier": null) —
titres identifiés sur Spotify, en attente de grab, souvent "coche": true —
ont été supprimées par erreur entre le 1er et le 2 janvier. Ces instantanés
les contiennent encore :

  - catalog.json.bak-tags      (1er janv. 17h43, le plus complet : 7926 entrées)
  - catalog.json.bak-merge     (1er janv. 13h45)
  - "recordings (copy 1)/catalog.json" (1er janv. 00h54)

Règles de restauration :
  - une entrée déjà présente dans catalog.json est IGNORÉE (la version
    courante est plus récente) ;
  - entrée dont le fichier existe toujours sur disque -> restaurée telle
    quelle ;
  - entrée dont le fichier a disparu -> restaurée mais "fichier": null,
    "grab": false (l'identification Spotify et l'état "coche" sont gardés) ;
  - entrée "grab": true sans fichier -> "grab": false (comportement de
    normalizeCatalog de l'appli).

Sauvegarde préalable : catalog.json.bak-restore-<AAAAMMJJ-HHMMSS>

Usage :
    python3 restaure-catalogue.py [--dry]

Le hub doit être relancé après (il garde le catalogue en mémoire).
"""

import json
import os
import shutil
import sys
import time

REC_DIR = os.environ.get("RECORD_DIR", "/config/recordings")
CIBLE = os.path.join(REC_DIR, "catalog.json")
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
LOG_PATH = os.path.join(SCRIPT_DIR, "restaure-catalogue.log")

SOURCES = [
    os.path.join(REC_DIR, "catalog.json.bak-tags"),
    os.path.join(REC_DIR, "catalog.json.bak-merge"),
    os.path.join(os.path.dirname(REC_DIR), "recordings (copy 1)", "catalog.json"),
]


def charge_catalogue(fp):
    """catalog.json -> {(artiste, titre): entrée}"""
    entrees = {}
    with open(fp, encoding="utf-8") as f:
        cat = json.load(f)
    for artiste, titres in cat.items():
        if not isinstance(titres, dict):
            continue
        for titre, e in titres.items():
            if isinstance(e, dict):
                entrees[(artiste, titre)] = e
    return cat, entrees


def main():
    dry = "--dry" in sys.argv
    journal = []

    if not os.path.isfile(CIBLE):
        print(f"Introuvable : {CIBLE}")
        sys.exit(1)

    cat_cible, cles_cible = charge_catalogue(CIBLE)
    nb_avant = len(cles_cible)
    print(f"catalog.json courant : {nb_avant} entrées")

    sources_dispo = [s for s in SOURCES if os.path.isfile(s)]
    if not sources_dispo:
        print("Aucune source de restauration trouvée !")
        sys.exit(1)

    restaurees_fichier = 0    # restaurées avec leur fichier (existant sur disque)
    restaurees_attente = 0    # restaurées comme "en attente de grab" (fichier null)
    ignorees = 0

    for src in sources_dispo:
        if not os.path.isfile(src):
            continue
        _cat_src, cles_src = charge_catalogue(src)
        fraiches = 0
        for (artiste, titre), e in cles_src.items():
            if (artiste, titre) in cles_cible:
                continue  # déjà présent dans la cible (plus récent)
            e = json.loads(json.dumps(e))  # copie profonde indépendante
            fichier = e.get("fichier")
            if fichier and os.path.isfile(os.path.join(REC_DIR, fichier)):
                # le fichier existe toujours -> entrée complète
                restaurees_fichier += 1
                fraiches += 1
                journal.append(f"[fichier] {artiste} / {titre} (fichier: {fichier})")
            else:
                # pas de fichier (ou disparu) -> entrée d'attente
                e["fichier"] = None
                e["grab"] = False
                e.setdefault("id", None)
                e.setdefault("vu", None)
                e.setdefault("coche", False)
                e.setdefault("pub", False)
                restaurees_attente += 1
                fraiches += 1
                coche = " [COCHÉ]" if e.get("coche") else ""
                journal.append(f"[attente ] {artiste} / {titre}{coche}")
            # insertion dans la cible (structure + index)
            if artiste not in cat_cible or not isinstance(cat_cible.get(artiste), dict):
                cat_cible[artiste] = {}
            cat_cible[artiste][titre] = e
            cles_cible[(artiste, titre)] = e
        print(f"{src} : {len(cles_src)} entrées, {fraiches} restaurée(s)")

    nb_apres = len(cles_cible)
    print()
    print(f"Entrées : {nb_avant} -> {nb_apres}")
    print(f"  restaurées avec fichier    : {restaurees_fichier}")
    print(f"  restaurées en attente      : {restaurees_attente} "
          f"(dont cochées : voir log)")

    if dry:
        print("\n(--dry : rien n'a été écrit)")
    else:
        horodatage = time.strftime("%Y%m%d-%H%M%S")
        sauvegarde = f"{CIBLE}.bak-restore-{horodatage}"
        shutil.copy2(CIBLE, sauvegarde)
        with open(CIBLE, "w", encoding="utf-8") as f:
            json.dump(cat_cible, f, ensure_ascii=False, indent=2)
        print(f"Écrit. Sauvegarde : {sauvegarde}")

    with open(LOG_PATH, "w", encoding="utf-8") as f:
        f.write("\n".join(journal) + "\n")
    cochées = sum(1 for l in journal if "[COCHÉ]" in l)
    print(f"Détail : {LOG_PATH} ({cochées} entrée(s) cochée(s) pour grab)")


if __name__ == "__main__":
    main()
