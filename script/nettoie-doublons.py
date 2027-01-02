#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
nettoie-doublons.py — Grand ménage des doublons « (2) », « (3) »… de
/config/recordings, du catalogue (catalog.json) et des références.

FAMILLES : tous les fichiers qui, une fois retirés les suffixes « (n) »,
donnent la même base « xxx.ext » — donc « xxx.mp3 », « xxx (2).mp3 »,
« xxx (2) (10).mp3 »… forment UNE seule famille (pas de chevauchement).
On garde le FICHIER LE PLUS GROS, nommé « xxx.ext » (si le gagnant est
un .m4a, il garde .m4a : un contenu AAC renommé « .mp3 » serait illisible).
Les perdants partent en QUARANTAINE (/config/recordings-doublons/),
jamais à la corbeille.

REPRISE APRÈS INTERRUPTION : tout est idempotent. Un run avorté (fichiers
déjà déplacés, catalogue non mis à jour) est réparé : le catalogue est
raccommodé à partir de l'état RÉEL du disque —
  - entrée pointant vers un fichier absent et la base existe → recalc sur
    la base ; titre « xxx (2) » fondu dans l'entrée « xxx » (id Spotify
    repris si l'entrée gardée n'en avait pas)
  - base absente aussi → entrée supprimée (le fichier est en quarantaine)

Aussi mis à jour : covers/ (pochette du gagnant renommée, pochettes des
perdants déplacées) et import-musique.json (destination_pub recalé, sinon
publish() recréerait le doublon depuis /flat).

Le hub est arrêté pendant l'opération puis relancé (le flux Icecast 8090
continue, lui).

Usage :
    python3 nettoie-doublons.py          # SIMULATION (rien n'est modifié)
    python3 nettoie-doublons.py --apply  # exécute
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
REC_DIR = os.environ.get("RECORD_DIR", "/config/recordings")
CATALOG_PATH = os.path.join(REC_DIR, "catalog.json")
COVERS_DIR = os.path.join(REC_DIR, "covers")
IMPORT_JSON = os.path.join(SCRIPT_DIR, "import-musique.json")
HUB_SH = os.path.join(os.path.dirname(SCRIPT_DIR), "spotify-hub.sh")
QUAR_DIR = os.path.join(os.path.dirname(REC_DIR.rstrip("/")), "recordings-doublons")
AUDIO_EXT = (".mp3", ".m4a")

# Suffixes 1 à 3 chiffres ; les ANNÉES « (2014) » sont des titres légitimes.
DUP_RE = re.compile(r"^(.*) \(\d{1,3}\)(\.\w+)$")
SUFFIX_TITRE = re.compile(r" \(\d{1,3}\)$")


# ---------------------------------------------------------------- utilitaires
def canon(f):
    """Retire TOUS les suffixes « (n) » : « x (2) (10).mp3 » → « x.mp3 »."""
    while True:
        m = DUP_RE.match(f)
        if not m:
            return f
        f = m.group(1) + m.group(2)


def titre_net(titre):
    while True:
        t = SUFFIX_TITRE.sub("", titre)
        if t == titre:
            return t
        titre = t


# ---------------------------------------------------------------- hub
def hub_running():
    try:
        out = subprocess.run(["pgrep", "-f", r"node .*spotify-hub\.js"],
                             capture_output=True, text=True)
        return bool(out.stdout.strip())
    except OSError:
        return False


def stop_hub():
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


# ---------------------------------------------------------------- familles
def familles():
    """{base canonique → [membres]} pour les familles avec au moins un suffixé."""
    par_base = {}
    for f in sorted(os.listdir(REC_DIR)):
        p = os.path.join(REC_DIR, f)
        if not os.path.isfile(p) or "(incomplet)" in f:
            continue
        if os.path.splitext(f)[1].lower() not in AUDIO_EXT:
            continue
        par_base.setdefault(canon(f), []).append(f)
    return {b: ms for b, ms in par_base.items()
            if len(ms) >= 2 and any(DUP_RE.match(m) for m in ms)}


def plan_famille(base, membres):
    tailles = {f: os.path.getsize(os.path.join(REC_DIR, f)) for f in membres}
    gagnant = max(tailles, key=tailles.get)          # le plus gros
    survivant = base                                 # canonique « xxx.ext »
    perdants = [f for f in membres if f != gagnant]
    return gagnant, survivant, perdants, tailles


# ---------------------------------------------------------------- exécution
def appliquer(plans):
    """Déplace les perdants, renomme le gagnant — idempotent + avancement."""
    os.makedirs(QUAR_DIR, exist_ok=True)
    total = sum(len(ps) for _, _, ps, _t in plans)
    fait = deja = 0
    octets = 0.0
    t0 = time.time()
    for gagnant, survivant, perdants, _t in plans:
        for p in perdants:
            src = os.path.join(REC_DIR, p)
            if not os.path.exists(src):               # déjà traité (run avorté)
                deja += 1
                continue
            octets += os.path.getsize(src)
            shutil.move(src, os.path.join(QUAR_DIR, p))
            fait += 1
            if fait % 100 == 0:
                duree = max(1.0, time.time() - t0)
                reste = (total - fait - deja) * duree / fait / 60
                print("  … %d/%d mis à l'abri — %.0f/min, reste ~%.0f min, %.1f Go"
                      % (fait, total, fait / duree * 60, reste, octets / 1e9),
                      flush=True)
        if gagnant != survivant:
            src = os.path.join(REC_DIR, gagnant)
            if os.path.exists(src):
                os.rename(src, os.path.join(REC_DIR, survivant))
                print("  renommé : « %s » → « %s »" % (gagnant, survivant), flush=True)
    print("  déplacements : %d fait(s), %d déjà traité(s) — %.1f Go"
          % (fait, deja, octets / 1e9))
    return fait


# ---------------------------------------------------------------- catalogue
def maj_catalogue(cat):
    """Raccommode le catalogue selon l'état RÉEL du disque :
    - fichier présent → rien à faire
    - fichier absent + base canonique présente → recalc sur la base,
      titre « (n) » fondu dans l'entrée propre (id repris si utile)
    - fichier absent + suffixé + base absente → entrée supprimée"""
    recales = supprimes = 0
    for artiste in list(cat):
        titres = cat[artiste]
        for titre in list(titres):
            e = titres[titre]
            f = e.get("fichier")
            if not f or os.path.exists(os.path.join(REC_DIR, f)):
                continue
            c = canon(f)
            base_presente = os.path.exists(os.path.join(REC_DIR, c))
            if not (DUP_RE.match(f) or base_presente):
                continue          # pas un doublon (déplacé à la main, etc.)
            propre = titre_net(titre)
            if base_presente:
                if propre != titre and propre in titres:
                    garde = titres[propre]
                    if not garde.get("id") and e.get("id"):
                        garde["id"] = e["id"]
                    del titres[titre]
                    supprimes += 1
                else:
                    e["fichier"] = c
                    if propre != titre:
                        titres[propre] = titres.pop(titre)
                    recales += 1
            else:
                del titres[titre]                      # doublon fantôme
                supprimes += 1
        if not titres:
            del cat[artiste]
    return recales, supprimes


def maj_pochettes():
    """Pochette d'un fichier absent : renommée si la base existe,
    sinon déplacée en quarantaine. Piloté par le contenu de covers/."""
    deplacees = renommees = 0
    if not os.path.isdir(COVERS_DIR):
        return 0, 0
    for jpg in sorted(os.listdir(COVERS_DIR)):
        if not jpg.endswith(".jpg"):
            continue
        audio = jpg[:-len(".jpg")]
        if os.path.exists(os.path.join(REC_DIR, audio)):
            continue                                   # pochette encore valable
        c = canon(audio)
        if os.path.exists(os.path.join(REC_DIR, c)):
            os.rename(os.path.join(COVERS_DIR, jpg),
                      os.path.join(COVERS_DIR, c + ".jpg"))
            renommees += 1
        else:
            os.makedirs(os.path.join(QUAR_DIR, "covers"), exist_ok=True)
            shutil.move(os.path.join(COVERS_DIR, jpg),
                        os.path.join(QUAR_DIR, "covers", jpg))
            deplacees += 1
    return renommees, deplacees


def maj_import():
    """destination_pub recalé sur la base canonique (évite la résurrection
    du doublon par publish() au prochain run d'import)."""
    if not os.path.exists(IMPORT_JSON):
        return 0
    with open(IMPORT_JSON, encoding="utf-8") as fh:
        st = json.load(fh)
    touches = 0
    for e in st.get("fichiers", {}).values():
        dpub = e.get("destination_pub")
        if not dpub:
            continue
        b = os.path.basename(dpub)
        c = canon(b)
        if b == c and os.path.exists(dpub):
            continue                                   # propre et présent
        cible = os.path.join(REC_DIR, c)
        if os.path.exists(cible):
            e["destination_pub"] = cible
            e["publie"] = True
            e["publication_note"] = "doublon nettoyé : reprise sur la base"
        else:
            e.pop("publie", None)
            e.pop("destination_pub", None)
            e.pop("publication_note", None)
        touches += 1
    if touches:
        tmp = IMPORT_JSON + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(st, fh, ensure_ascii=False, indent=1)
        os.replace(tmp, IMPORT_JSON)
    return touches


# ---------------------------------------------------------------- principal
def main():
    ap = argparse.ArgumentParser(description="Nettoie les doublons (2), (3)… de recordings + catalogue")
    ap.add_argument("--apply", action="store_true",
                    help="applique réellement (défaut : simulation)")
    args = ap.parse_args()

    fam = familles()
    plans = [plan_famille(base, fam[base]) for base in sorted(fam)]

    print("%d famille(s) de doublons dans %s\n" % ((len(fam)), REC_DIR))
    espace = 0.0
    for gagnant, survivant, perdants, tailles in plans:
        print("« %s »" % survivant)
        for f in sorted(tailles, key=tailles.get, reverse=True):
            marque = "  ← GARDÉ" if f == gagnant else "  → quarantaine"
            extra = "  (renommé depuis « %s »)" % gagnant if f == gagnant and gagnant != survivant else ""
            print("  %10.1f Mo  %s%s%s" % (tailles[f] / 1e6, f, marque, extra))
            if f != gagnant:
                espace += tailles[f] / 1e6
    print("=" * 60)
    print("Familles : %d | perdants : %d | espace en quarantaine : %.1f Mo"
          % (len(plans), sum(len(ps) for _, _, ps, _t in plans), espace))

    # catalogue : combien d'entrées à raccommoder (état du disque, run avorté compris)
    with open(CATALOG_PATH, encoding="utf-8") as fh:
        cat = json.load(fh)
    a_recaler = 0
    for ts in cat.values():
        for t, e in ts.items():
            f = e.get("fichier")
            if f and not os.path.exists(os.path.join(REC_DIR, f)) \
                    and (DUP_RE.match(f) or os.path.exists(os.path.join(REC_DIR, canon(f)))):
                a_recaler += 1
    print("Catalogue : %d entrée(s) à raccommoder (dont run avorté)" % a_recaler)

    if not args.apply:
        print("\nSIMULATION — relance avec --apply pour exécuter.")
        return

    print("\n--apply : arrêt du hub…")
    if hub_running() and not stop_hub():
        print("! le hub ne s'arrête pas : abandon (rien n'est modifié)")
        return
    try:
        n_fichiers = appliquer(plans)
        recales, supprimes = maj_catalogue(cat)
        tmp = CATALOG_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(cat, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, CATALOG_PATH)
        renommees, deplacees = maj_pochettes()
        n_import = maj_import()
        print("catalogue    : %d recalc(s), %d entrée(s) doublon fondues/supprimées"
              % (recales, supprimes))
        print("pochettes    : %d renommée(s), %d en quarantaine" % (renommees, deplacees))
        print("import JSON  : %d destination_pub recalé(s)" % n_import)
    finally:
        start_hub()
    print("Terminé. Vérifie %s puis supprime-le quand tu es sûr." % QUAR_DIR)


if __name__ == "__main__":
    main()
