#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
nettoie-doublons.py — Nettoie les doublons « (2) », « (3) »… de l'appli
( recordings + catalog.json ), en gardant le FICHIER LE PLUS GROS.

Groupes : « xxx.mp3 », « xxx (2).mp3 », « xxx (3).m4a »… = même base xxx.
Règle (demandée) : comparer les TAILLES de tous les fichiers du groupe,
garder le plus grand et le nommer « xxx.mp3 ».
  - si le plus grand est un .m4a, il garde l'extension .m4a : un contenu
    AAC renommé « .mp3 » serait illisible par le navigateur.
  - AVERTISSEMENT : la taille seule ne prouve pas que deux fichiers sont
    le même morceau (deux pistes différentes peuvent partager un nom,
    ex. « Piste 2 »). Relire d'abord la simulation.

Le perdant n'est PAS supprimé : déplacé vers /config/recordings-doublons/
(à vérifier puis effacer à la main).

Aussi mis à jour :
  - catalog.json        : entrées « xxx (2) » supprimées ; l'entrée « xxx »
                          garde le fichier survivant (id Spotify repris
                          si l'entrée de base n'en avait pas)
  - covers/             : pochette du gagnant renommée, pochettes des
                          perdants déplacées avec lui
  - import-musique.json : destination_pub reprise sur le fichier survivant
                          (sinon publish() recréerait le doublon depuis /flat)

Le serveur du hub est arrêté pendant l'opération puis relancé
(le flux Icecast 8090 continue, lui).

Usage :
    python3 nettoie-doublons.py          # SIMULATION : rien n'est modifié
    python3 nettoie-doublons.py --apply  # applique réellement
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time

# ---------------------------------------------------------------- config
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
REC_DIR = os.environ.get("RECORD_DIR", "/config/recordings")
CATALOG_PATH = os.path.join(REC_DIR, "catalog.json")
COVERS_DIR = os.path.join(REC_DIR, "covers")
IMPORT_JSON = os.path.join(SCRIPT_DIR, "import-musique.json")
HUB_SH = os.path.join(os.path.dirname(SCRIPT_DIR), "spotify-hub.sh")
QUAR_DIR = os.path.join(os.path.dirname(REC_DIR.rstrip("/")), "recordings-doublons")
AUDIO_EXT = (".mp3", ".m4a")

# « xxx (2).mp3 » → base « xxx », extension « .mp3 ». Ne matche ni
# « (incomplet) » ni « (pub) », ni un « (2) » au milieu du titre, ni les
# ANNÉES « (2014) » (4 chiffres = titre légitime, pas un doublon).
DUP_RE = re.compile(r"^(.*) \((\d{1,3})\)(\.\w+)$")
SUFFIX_TITRE = re.compile(r" \(\d{1,3}\)$")


# ---------------------------------------------------------------- hub
def hub_running():
    try:
        out = subprocess.run(["pgrep", "-f", r"node .*spotify-hub\.js"],
                             capture_output=True, text=True)
        return bool(out.stdout.strip())
    except OSError:
        return False


def stop_hub():
    """Arrête le serveur du hub ET sa boucle de relance (comme
    import-musique.py) : il ne faut pas qu'il lise recordings/catalog.json
    pendant le ménage."""
    subprocess.run(["pkill", "-f", r"bash .*spotify-hub\.sh"], capture_output=True)
    subprocess.run(["pkill", "-INT", "-f", r"node .*spotify-hub\.js"], capture_output=True)
    for _ in range(10):
        if not hub_running():
            return True
        time.sleep(0.5)
    return False


def start_hub():
    if not os.path.exists(HUB_SH):
        print("! %s introuvable : relance le hub à la main" % HUB_SH)
        return
    log = open(os.path.expanduser("~/.cache/spotify-hub-restart.log"), "a")
    subprocess.Popen(["bash", HUB_SH], stdout=log, stderr=log,
                     stdin=subprocess.DEVNULL, start_new_session=True)
    print("hub relancé")


# ---------------------------------------------------------------- analyse
def trouver_groupes():
    """base → [fichiers du groupe] (base + tous les « (n) » existants)."""
    groupes = {}
    for f in sorted(os.listdir(REC_DIR)):
        p = os.path.join(REC_DIR, f)
        if not os.path.isfile(p) or "(incomplet)" in f:
            continue
        ext = os.path.splitext(f)[1].lower()
        if ext not in AUDIO_EXT:
            continue
        m = DUP_RE.match(f)
        if not m:
            continue                      # base ou nom légitime : clé du groupe
        base = m.group(1)
        groupes.setdefault(base, [])
    # ajoute les fichiers de base existants + tous les (n)
    for base in list(groupes):
        membres = []
        for cand in (base + ".mp3", base + ".m4a"):
            if os.path.exists(os.path.join(REC_DIR, cand)):
                membres.append(cand)
        for f in os.listdir(REC_DIR):
            m = DUP_RE.match(f)
            if m and m.group(1) == base:
                membres.append(f)
        if len(membres) >= 2:             # un doublon au moins
            groupes[base] = sorted(set(membres))
        else:
            del groupes[base]             # doublon isolé sans base : on ne touche pas
    return groupes


def plan_groupe(base, membres):
    """Choisit le gagnant (plus gros) et calcule les actions."""
    tailles = {f: os.path.getsize(os.path.join(REC_DIR, f)) for f in membres}
    gagnant = max(tailles, key=tailles.get)
    ext_gagnant = os.path.splitext(gagnant)[1].lower()
    survivant = base + ext_gagnant        # .mp3 normalement ; .m4a si AAC
    perdants = [f for f in membres if f != gagnant]
    renomme = gagnant != survivant
    return gagnant, survivant, perdants, tailles, renomme


# ---------------------------------------------------------------- catalogue
def charger_catalogue():
    with open(CATALOG_PATH, encoding="utf-8") as fh:
        return json.load(fh)


def titre_net(titre):
    return SUFFIX_TITRE.sub("", titre)


def maj_catalogue(cat, actions):
    """Supprime les entrées des perdants, ajuste celle du gagnant.
    actions = liste de (gagnant, survivant, perdants)."""
    suppr = {p for _, _, ps in actions for p in ps}
    renommés = {g: s for g, s, _ in actions if g != s}
    touches = 0
    for artiste in list(cat):
        titres = cat[artiste]
        for titre in list(titres):
            e = titres[titre]
            f = e.get("fichier")
            if not f:
                continue
            if f in suppr:
                # entrée d'un perdant : son id Spotify peut intéresser l'entrée gardée
                cle = titre_net(titre)
                garde = titres.get(cle)
                if garde is not None and not garde.get("id") and e.get("id"):
                    garde["id"] = e["id"]
                del titres[titre]
                touches += 1
            elif f in renommés:
                e["fichier"] = renommés[f]
                cle = titre_net(titre)
                if cle != titre:
                    if cle in titres:
                        # l'entrée de base existe déjà : on garde la sienne,
                        # le gagnant remplace simplement son fichier
                        del titres[titre]
                    else:
                        titres[cle] = titres.pop(titre)   # promotion « X (2) » → « X »
                touches += 1
        if not titres:
            del cat[artiste]
    return touches


def maj_pochettes(actions):
    """Pochette du gagnant renommée, pochettes des perdants déplacées."""
    deplaces = 0
    for gagnant, survivant, perdants in actions:
        for perdant in perdants:
            src = os.path.join(COVERS_DIR, perdant + ".jpg")
            if os.path.exists(src):
                os.makedirs(os.path.join(QUAR_DIR, "covers"), exist_ok=True)
                os.rename(src, os.path.join(QUAR_DIR, "covers", perdant + ".jpg"))
                deplaces += 1
        if gagnant != survivant:
            src = os.path.join(COVERS_DIR, gagnant + ".jpg")
            dst = os.path.join(COVERS_DIR, survivant + ".jpg")
            if os.path.exists(src) and not os.path.exists(dst):
                os.rename(src, dst)
                deplaces += 1
    return deplaces


def maj_import_json(actions):
    """Reprise de destination_pub sur le survivant : sans ça, publish()
    recréerait le doublon depuis /config/flat au prochain run."""
    if not os.path.exists(IMPORT_JSON):
        return 0
    with open(IMPORT_JSON, encoding="utf-8") as fh:
        st = json.load(fh)
    cible = {}
    for gagnant, survivant, perdants in actions:
        for p in perdants:
            cible[p] = survivant
        if gagnant != survivant:
            cible[gagnant] = survivant
    touches = 0
    for e in st.get("fichiers", {}).values():
        dpub = e.get("destination_pub")
        if dpub and os.path.basename(dpub) in cible:
            e["destination_pub"] = os.path.join(REC_DIR, cible[os.path.basename(dpub)])
            e["publie"] = True
            e["publication_note"] = "doublon nettoyé : reprise sur le survivant"
            touches += 1
    if touches:
        tmp = IMPORT_JSON + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(st, fh, ensure_ascii=False, indent=1)
        os.replace(tmp, IMPORT_JSON)
    return touches


# ---------------------------------------------------------------- exécution
def appliquer(actions):
    """Met les perdants à l'abri puis renomme le gagnant — avec avancement.
    shutil.move (pas os.rename) : fonctionne même si la quarantaine
    se retrouve un jour sur un autre système de fichiers."""
    os.makedirs(QUAR_DIR, exist_ok=True)
    total = sum(len(ps) for _, _, ps in actions)
    fait = 0
    octets = 0
    t0 = time.time()
    for gagnant, survivant, perdants in actions:
        for perdant in perdants:                      # perdants mis à l'abri d'abord
            src = os.path.join(REC_DIR, perdant)
            octets += os.path.getsize(src)
            shutil.move(src, os.path.join(QUAR_DIR, perdant))
            fait += 1
            if fait % 100 == 0 or fait == total:
                duree = max(1.0, time.time() - t0)
                reste = (total - fait) * duree / fait / 60
                print("  … %d/%d mis à l'abri — %.0f/min, reste ~%.0f min, %.1f Go" %
                      (fait, total, fait / duree * 60, reste, octets / 1e9), flush=True)
        if gagnant != survivant:
            os.rename(os.path.join(REC_DIR, gagnant),
                      os.path.join(REC_DIR, survivant))
            print("  renommé : « %s » → « %s »" % (gagnant, survivant), flush=True)


def main():
    ap = argparse.ArgumentParser(description="Nettoie les doublons (2), (3)… de recordings")
    ap.add_argument("--apply", action="store_true",
                    help="applique réellement (défaut : simulation)")
    args = ap.parse_args()

    groupes = trouver_groupes()
    if not groupes:
        print("Aucun doublon « (n) » détecté.")
        return
    print("%d groupe(s) de doublons dans %s\n" % (len(groupes), REC_DIR))

    actions = []
    for base in sorted(groupes):
        gagnant, survivant, perdants, tailles, renomme = plan_groupe(base, groupes[base])
        actions.append((gagnant, survivant, perdants))
        print("GROUPE « %s »" % base)
        for f in groupes[base]:
            marque = "  ← GARDÉ" if f == gagnant else ""
            if renomme and f == gagnant:
                marque += " (renommé « %s »)" % survivant
            print("  %10d o  %s%s" % (tailles[f], f, marque))
        for p in perdants:
            print("  %10d o  %s  → %s" % (tailles[p], p, QUAR_DIR))
        print()

    total_perdants = sum(len(ps) for _, _, ps in actions)
    espace = sum(os.path.getsize(os.path.join(REC_DIR, p))
                 for _, _, ps in actions for p in ps)
    print("=" * 60)
    print("Groupes : %d | fichiers mis à l'abri : %d (%.1f Mo)"
          % (len(actions), total_perdants, espace / 1e6))
    print("Les perdants sont DÉPLACÉS (pas supprimés) vers : %s" % QUAR_DIR)

    if not args.apply:
        print("\nSIMULATION — relance avec --apply pour exécuter.")
        return

    print("\n--apply : arrêt du hub…")
    arrete = stop_hub() if hub_running() else True
    if hub_running() and not arrete:
        print("! le hub ne s'arrête pas : abandon (rien n'est modifié)")
        return
    try:
        appliquer(actions)
        cat = charger_catalogue()
        n_cat = maj_catalogue(cat, actions)
        tmp = CATALOG_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(cat, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, CATALOG_PATH)
        n_covers = maj_pochettes(actions)
        n_import = maj_import_json(actions)
        print("catalogue : %d entrée(s) ajustée(s)" % n_cat)
        print("pochettes  : %d déplacée(s)/renommée(s)" % n_covers)
        print("import JSON: %d destination(s) reprise(s)" % n_import)
    finally:
        if arrete and os.path.exists(HUB_SH):
            start_hub()
    print("Terminé. Vérifie %s puis supprime-le quand tu es sûr." % QUAR_DIR)


if __name__ == "__main__":
    main()
