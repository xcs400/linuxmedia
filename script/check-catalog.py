#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
check-catalog.py — Vérifie la cohérence entre catalog.json et le dossier
des enregistrements (/config/recordings).

Deux contrôles de cohérence :

  1) catalogue -> disque : chaque entrée "fichier" du catalogue doit exister
     dans le dossier des enregistrements.
     Tolérance extension : si "x.mp3" est introuvable mais que "x.m4a"
     existe (ou l'inverse), il est signalé comme présent (extension
     différente).

  2) disque -> catalogue (LE CONTRAIRE) : chaque fichier .mp3 / .m4a du
     dossier doit être référencé dans le catalogue. Sinon : orphelin.
     Même tolérance .mp3 <-> .m4a. Si le catalogue référence la même
     piste avec l'autre extension ET que cette dernière existe aussi sur
     disque, il s'agit d'un DOUBLON sur disque (les 2 formats présents).

  3) doublons de CASSE : deux fichiers dont les noms ne diffèrent que par
     les majuscules/minuscules (ex. "Los desaparecidos.mp3" vs
     "Los Desaparecidos.mp3"). On garde le PLUS GROS (il contient
     probablement la pochette embarquée), les autres sont déplacés.

  4) playlists -> catalogue : chaque titre {artist, title} de
     playlists.json doit exister dans le catalogue. Un titre absent du
     catalogue est RECRÉÉ par --apply comme entrée en attente de grab :
       { id: null, vu: <maintenant>, coche: false, grab: false,
         fichier: null, pub: false }
     (Les playlists ne sont JAMAIS modifiées : elles référencent les
     titres, on recrée les identifications perdues.)

Usage :
    python3 check-catalog.py [dossier_recordings]         # contrôle seul
    python3 check-catalog.py [dossier] --apply            # corrige + nettoie
    python3 check-catalog.py [dossier] --checkplay         # lisibilité ffmpeg

--apply effectue, DANS CET ORDRE :
  1. Corrige les entrées du catalogue dont le "fichier" n'existe pas mais
     dont l'autre extension est présente sur disque (champ "fichier" mis
     à jour).
  2. Doublons d'extension : garde le .m4a, DÉPLACE l'autre fichier
     (le .mp3) vers <dossier>-doublons/ (rien n'est détruit). Si le
     catalogue pointait sur le fichier déplacé, l'entrée est mise à
     jour vers le .m4a conservé.
  3. Doublons de casse : garde le plus gros fichier, DÉPLACE les autres
     vers <dossier>-doublons/. L'entrée du catalogue du fichier déplacé
     est supprimée si le gardé a déjà la sienne, sinon re-pointée sur
     le gardé.
  4. Orphelins restants : ajoute une entrée dans catalog.json au format
     de l'application : catalog[artiste][titre] =
       { id: null, vu: <maintenant>, coche: false, grab: true,
         fichier: <nom du fichier>, pub: false }
     artiste/titre découpés depuis le nom "Artiste - Titre.ext"
     (premier " - "). Sans séparateur : artiste "(sans artiste)".
  5. Titres des playlists absents du catalogue : recréés comme entrées
     "en attente de grab" (fichier: null). playlists.json n'est pas
     modifié.

  Sauvegarde préalable du catalogue : catalog.json.bak-check-<AAAAMMJJ-HHMMSS>
  NB : si spotify-hub.js tourne, le relancer après --apply : il garde les
  playlists en mémoire et pourrait réécrire l'ancienne version.

--checkplay : vérifie avec ffmpeg que chaque fichier audio du dossier est
  lisible (décodage complet : ffmpeg -v error -i <fichier> -f null -).
  Traitement UNITAIRE et RELANÇABLE :
    - un fichier à la fois ; si un fichier illisible est trouvé il est
      SUPPRIMÉ du disque et son entrée retirée du catalogue (catalogue
      sauvegardé immédiatement -> on peut couper/redémarrer quand on
      veut) ;
    - les fichiers déjà vérifiés OK sont mémorisés dans
      script/check-play-ok.txt et sautés au relancement ;
    - une ligne par fichier dans script/check-play.log (OK ou ERREUR).
  Sauvegarde préalable du catalogue : catalog.json.bak-play-<AAAAMMJJ-HHMMSS>
"""

import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
LOG_PATH = os.path.join(SCRIPT_DIR, "check-catalog.log")
PLAY_LOG = os.path.join(SCRIPT_DIR, "check-play.log")
PLAY_OK = os.path.join(SCRIPT_DIR, "check-play-ok.txt")

AUDIO_EXT = {".mp3", ".m4a"}


# ================================================================
# Utilitaires
# ================================================================

def autre_ext(nom):
    """x.mp3 -> x.m4a et inversement ; None sinon."""
    base, ext = os.path.splitext(nom)
    ext = ext.lower()
    if ext == ".mp3":
        return base + ".m4a"
    if ext == ".m4a":
        return base + ".mp3"
    return None


def coupe_artiste_titre(nom):
    """'Artiste - Titre.ext' -> (artiste, titre). Premier ' - ' comme borne."""
    base = os.path.splitext(nom)[0]
    if " - " in base:
        artiste, titre = base.split(" - ", 1)
        return artiste, titre
    return "(sans artiste)", base


def choisit_gardant_casse(noms, disque, cat_noms):
    """Parmi des fichiers ne différant que par la casse, choisit celui à garder :
    le plus gros (contient probablement la pochette). Départage à taille égale :
    celui référencé dans le catalogue, puis ordre alphabétique (stable)."""
    def poids(nom):
        return (os.path.getsize(disque[nom]),
                1 if nom in cat_noms else 0,
                nom)
    garder = max(noms, key=poids)
    return garder, sorted(n for n in noms if n != garder)


def deplace_sans_ecrase(src, dossier_dest):
    """Déplace src vers dossier_dest en évitant tout écrasement."""
    os.makedirs(dossier_dest, exist_ok=True)
    dest = os.path.join(dossier_dest, os.path.basename(src))
    n = 2
    while os.path.exists(dest):
        s, e = os.path.splitext(os.path.basename(src))
        dest = os.path.join(dossier_dest, f"{s} ({n}){e}")
        n += 1
    shutil.move(src, dest)
    return dest


def sauve_catalogue(catalog, catalog_path):
    with open(catalog_path, "w", encoding="utf-8") as f:
        json.dump(catalog, f, ensure_ascii=False, indent=2)


def fichier_lisible(chemin):
    """Décode entièrement le fichier avec ffmpeg. Retour (ok, message)."""
    try:
        r = subprocess.run(
            ["ffmpeg", "-v", "error", "-nostdin", "-i", chemin, "-f", "null", "-"],
            capture_output=True, text=True, timeout=600)
    except subprocess.TimeoutExpired:
        return False, "timeout (600 s)"
    except FileNotFoundError:
        return False, "ffmpeg introuvable"
    if r.returncode != 0:
        lignes = [l for l in (r.stderr or "").strip().splitlines() if l.strip()]
        return False, lignes[-1] if lignes else f"code retour {r.returncode}"
    return True, ""


# ================================================================
# --checkplay : lisibilité de chaque fichier (unitaire, relançable)
# ================================================================

def checkplay(rec_dir, catalog_path):
    if not shutil.which("ffmpeg"):
        print("ffmpeg introuvable dans le PATH.")
        sys.exit(1)

    with open(catalog_path, encoding="utf-8") as f:
        catalog = json.load(f)

    # index fichier -> (artiste, titre) pour retirer les entrées
    index = {}
    for artiste, pistes in catalog.items():
        if not isinstance(pistes, dict):
            continue
        for titre, infos in pistes.items():
            if isinstance(infos, dict) and infos.get("fichier"):
                index[infos["fichier"]] = (artiste, titre)

    fichiers = sorted(
        nom for nom in os.listdir(rec_dir)
        if os.path.isfile(os.path.join(rec_dir, nom))
        and os.path.splitext(nom)[1].lower() in AUDIO_EXT)

    # reprise : fichiers déjà vérifiés OK lors d'une exécution précédente.
    # Clé = nom + taille + mtime : un fichier ré-enregistré sous le même
    # nom est re-testé, un fichier inchangé est sauté.
    def cle(nom):
        st = os.stat(os.path.join(rec_dir, nom))
        return f"{nom}\t{st.st_size}\t{int(st.st_mtime)}"

    verifies = set()
    if os.path.isfile(PLAY_OK):
        with open(PLAY_OK, encoding="utf-8") as f:
            verifies = {l.strip() for l in f if l.strip()}
    a_faire = [n for n in fichiers if cle(n) not in verifies]

    horodatage = time.strftime("%Y%m%d-%H%M%S")
    sauvegarde = f"{catalog_path}.bak-play-{horodatage}"
    shutil.copy2(catalog_path, sauvegarde)

    print(f"checkplay : {len(fichiers)} fichier(s) audio, "
          f"{len(fichiers) - len(a_faire)} déjà vérifié(s), {len(a_faire)} à tester.")
    print(f"Log       : {PLAY_LOG}")
    print(f"Sauvegarde: {sauvegarde}")
    print("(relançable à tout moment : Ctrl-C puis relance, reprise où on s'est arrêté)")
    print()

    log = open(PLAY_LOG, "a", encoding="utf-8")
    ok_file = open(PLAY_OK, "a", encoding="utf-8")
    log.write(f"=== session {time.strftime('%Y-%m-%d %H:%M:%S')} : "
             f"{len(a_faire)} fichier(s) à tester ===\n")

    nb_ok = nb_err = nb_deplaces_verifies = 0
    try:
        for i, nom in enumerate(a_faire, 1):
            chemin = os.path.join(rec_dir, nom)
            lisible, msg = fichier_lisible(chemin)
            heure = time.strftime("%H:%M:%S")
            if lisible:
                nb_ok += 1
                log.write(f"[{heure}] OK      {nom}\n")
                log.flush()
                ok_file.write(cle(nom) + "\n")
                ok_file.flush()
            else:
                nb_err += 1
                print(f"[{heure}] ERREUR  {nom} : {msg}")
                log.write(f"[{heure}] ERREUR  {nom} : {msg}\n")
                # 1. retire l'entrée du catalogue (s'il y en a une)
                if nom in index:
                    artiste, titre = index[nom]
                    pistes = catalog.get(artiste, {})
                    if titre in pistes:
                        del pistes[titre]
                        if not pistes:
                            del catalog[artiste]
                        log.write(f"[{heure}] RETIRÉ  catalogue : {artiste} / {titre}\n")
                        print(f"          entrée catalogue retirée : {artiste} / {titre}")
                    sauve_catalogue(catalog, catalog_path)   # sauvegarde immédiate
                else:
                    log.write(f"[{heure}] ABSENT catalogue (orphelin), fichier seul supprimé\n")
                # 2. supprime le fichier du disque
                try:
                    os.remove(chemin)
                    log.write(f"[{heure}] SUPPRIMÉ {nom}\n")
                    print(f"          fichier supprimé : {nom}")
                except OSError as e:
                    log.write(f"[{heure}] ÉCHEC suppression {nom} : {e}\n")
                    print(f"          ÉCHEC suppression : {e}")
                log.flush()
            if i % 25 == 0 or i == len(a_faire):
                print(f"  progression : {i}/{len(a_faire)} "
                      f"({100 * i // len(a_faire)} %)  "
                      f"OK={nb_ok}  ERREUR={nb_err}", flush=True)
    except KeyboardInterrupt:
        print("\nInterrompu. Le script reprendra où il s'est arrêté au prochain lancement.")
        log.write("=== interrompu par l'utilisateur ===\n")
    finally:
        log.write(f"=== fin : OK={nb_ok} ERREUR={nb_err} "
                  f"(session {time.strftime('%Y-%m-%d %H:%M:%S')}) ===\n")
        log.close()
        ok_file.close()

    print()
    print(f"Session terminée : {nb_ok} OK, {nb_err} illisible(s) supprimé(s).")
    print(f"Log : {PLAY_LOG}")


# ================================================================
# Contrôle de cohérence catalogue <-> disque
# ================================================================

def coherence(rec_dir, apply_mode):
    catalog_path = os.path.join(rec_dir, "catalog.json")
    doublons_dir = os.path.join(
        os.path.dirname(os.path.abspath(rec_dir)),
        os.path.basename(os.path.normpath(rec_dir)) + "-doublons")

    with open(catalog_path, encoding="utf-8") as f:
        catalog = json.load(f)

    # Fichiers audio présents sur disque
    disque = {}
    for nom in os.listdir(rec_dir):
        chemin = os.path.join(rec_dir, nom)
        if os.path.isfile(chemin) and os.path.splitext(nom)[1].lower() in AUDIO_EXT:
            disque[nom] = chemin
    print(f"Disque    : {len(disque)} fichier(s) .mp3/.m4a")

    # ---- 1) catalogue -> disque ----
    ok = 0
    a_corriger = []   # (artiste, titre, infos, fichier_catalogue, fichier_disque)
    manquants = []    # introuvable quelle que soit l'extension

    nb_entrees = 0
    for artiste, pistes in catalog.items():
        if not isinstance(pistes, dict):
            continue
        for titre, infos in pistes.items():
            if not isinstance(infos, dict) or not infos.get("fichier"):
                continue
            nb_entrees += 1
            nom = infos["fichier"]
            if os.path.isfile(os.path.join(rec_dir, nom)):
                ok += 1
            else:
                alt = autre_ext(nom)
                if alt and os.path.isfile(os.path.join(rec_dir, alt)):
                    a_corriger.append((artiste, titre, infos, nom, alt))
                else:
                    manquants.append((nom, artiste, titre))
    print(f"Catalogue : {nb_entrees} entrée(s) avec 'fichier'")
    print()

    # ---- 2) disque -> catalogue ----
    cat_noms = {}
    for artiste, pistes in catalog.items():
        if not isinstance(pistes, dict):
            continue
        for titre, infos in pistes.items():
            if isinstance(infos, dict) and infos.get("fichier"):
                cat_noms[infos["fichier"]] = (artiste, titre)

    orphelins = []       # sur le disque, absent du catalogue (toute extension)
    doublons_disque = [] # (a_garder=.m4a, a_virer) : les 2 extensions sur disque
    for nom in disque:
        if nom in cat_noms:
            continue
        alt = autre_ext(nom)
        if alt and alt in cat_noms:
            if nom.lower().endswith(".m4a"):
                doublons_disque.append((nom, alt))       # nom=m4a à garder, alt=mp3 à virer
            else:
                doublons_disque.append((alt, nom))       # alt=m4a à garder, nom=mp3 à virer
        else:
            orphelins.append(nom)

    # ---- 3) doublons de casse : noms équivalents en minuscules ----
    groupes_casse = {}
    for nom in disque:
        groupes_casse.setdefault(nom.lower(), []).append(nom)
    doublons_casse = []   # (garder, [vires])
    for _cle, noms in groupes_casse.items():
        if len(noms) > 1:
            garder, vires = choisit_gardant_casse(noms, disque, cat_noms)
            doublons_casse.append((garder, vires))

    # ---- 4) playlists -> catalogue : titres à recréer ----
    playlists_path = os.path.join(rec_dir, "playlists.json")
    playlists = {}
    if os.path.isfile(playlists_path):
        with open(playlists_path, encoding="utf-8") as f:
            donnees = json.load(f)
        if isinstance(donnees, dict):
            playlists = donnees
    manquants_pl = []   # (nom_playlist, artiste, titre)
    for pid, pl in playlists.items():
        if not isinstance(pl, dict):
            continue
        for t in pl.get("tracks", []) or []:
            if not isinstance(t, dict):
                continue
            artiste, titre = t.get("artist"), t.get("title")
            if not (artiste in catalog and titre in catalog[artiste]):
                manquants_pl.append((pl.get("name") or pid, artiste, titre))

    # ---- affichage + log ----
    lignes = []

    def report(titre_txt, items, formateur):
        print(f"== {titre_txt} : {len(items)} ==")
        lignes.append(f"== {titre_txt} : {len(items)} ==")
        for it in items:
            txt = formateur(it)
            print(f"  {txt}")
            lignes.append(f"  {txt}")
        print()
        lignes.append("")

    print("--- Catalogue -> disque ---")
    print(f"OK : {ok}")
    report("À corriger dans le catalogue (extension .mp3 <-> .m4a)",
           a_corriger,
           lambda it: f"{it[3]!r} -> {it[4]} (artiste: {it[0]} / titre: {it[1]})")
    report("MANQUANTS sur le disque (aucune extension trouvée)",
           manquants, lambda it: f"{it[0]} (artiste: {it[1]} / titre: {it[2]})")

    print("--- Disque -> catalogue (le contraire) ---")
    report("DOUBLONS d'extension (les 2 sur disque) : garde .m4a, déplace l'autre",
           sorted(doublons_disque), lambda it: f"garde {it[0]}  |  déplace {it[1]}")
    report("DOUBLONS de casse : garde le plus gros (pochette), déplace l'autre",
           doublons_casse,
           lambda it: f"garde {it[0]} ({os.path.getsize(disque[it[0]])} o)  |  "
                      + " | ".join(f"déplace {v} ({os.path.getsize(disque[v])} o)" for v in it[1]))
    report("ORPHELINS (pas du tout dans le catalogue) : --apply les ajoute",
           sorted(orphelins), lambda n: n)
    report("Playlists -> catalogue : TITRES À RECÉER (absents du catalogue)",
           manquants_pl, lambda it: f"[{it[0]}] {it[1]} / {it[2]}")

    # ---- résumé ----
    print("=== RÉSUMÉ ===")
    print(f"Entrées du catalogue     : {nb_entrees}")
    print(f"  OK                     : {ok}")
    print(f"  à corriger (ext. diff) : {len(a_corriger)}")
    print(f"  manquantes             : {len(manquants)}")
    print(f"Fichiers sur disque      : {len(disque)}")
    print(f"  doublons (2 extensions): {len(doublons_disque)}")
    print(f"  doublons de casse      : {len(doublons_casse)}")
    print(f"  orphelins              : {len(orphelins)}")
    print(f"  titres playlists à recréer : {len(manquants_pl)}")

    # ---- application ----
    if apply_mode:
        actions = 0

        # sauvegarde du catalogue (une seule fois, avant toute modification)
        horodatage = time.strftime("%Y%m%d-%H%M%S")
        sauvegarde = f"{catalog_path}.bak-check-{horodatage}"
        shutil.copy2(catalog_path, sauvegarde)

        # 1. corrections d'extension dans le catalogue
        for artiste, titre, infos, _ancien, nouveau in a_corriger:
            infos["fichier"] = nouveau
            actions += 1
        if a_corriger:
            print(f"\n--apply : {len(a_corriger)} entrée(s) du catalogue corrigée(s) (extension).")

        # 2. doublons d'extension : garde le .m4a, déplace l'autre
        if doublons_disque:
            deplaces = 0
            entrees_maj = 0
            for garder, virer in doublons_disque:
                if virer in cat_noms:
                    artiste, titre = cat_noms[virer]
                    catalog[artiste][titre]["fichier"] = garder
                    entrees_maj += 1
                deplace_sans_ecrase(os.path.join(rec_dir, virer), doublons_dir)
                deplaces += 1
                lignes.append(f"[déplacé] {virer} -> {doublons_dir}/")
            print(f"--apply : {deplaces} doublon(s) déplacé(s) vers {doublons_dir}"
                  f" (le .m4a est gardé, {entrees_maj} entrée(s) du catalogue re-pointée(s)).")
            actions += deplaces

        # 3. doublons de casse : garde le plus gros, déplace les autres
        if doublons_casse:
            deplaces = 0
            entrees_retirees = 0
            entrees_repointees = 0
            for garder, vires in doublons_casse:
                # sécurité : ignore les fichiers déjà déplacés par l'étape 2
                noms_restants = [n for n in [garder] + list(vires)
                                 if os.path.isfile(os.path.join(rec_dir, n))]
                if len(noms_restants) <= 1:
                    continue
                garder, vires = choisit_gardant_casse(noms_restants, disque, cat_noms)
                for virer in vires:
                    if virer in cat_noms:
                        artiste, titre = cat_noms[virer]
                        pistes = catalog.get(artiste, {})
                        if garder in cat_noms:
                            # le gardé a déjà sa propre entrée -> retire celle du viré
                            if titre in pistes:
                                del pistes[titre]
                                if not pistes:
                                    del catalog[artiste]
                                entrees_retirees += 1
                                lignes.append(f"[casse-retiré] {artiste} / {titre} (gardé : {garder})")
                        else:
                            # re-pointe l'entrée du viré vers le gardé
                            if titre in pistes:
                                catalog[artiste][titre]["fichier"] = garder
                                entrees_repointees += 1
                                cat_noms[garder] = (artiste, titre)
                                lignes.append(f"[casse-repointé] {artiste} / {titre} -> {garder}")
                        del cat_noms[virer]
                    deplace_sans_ecrase(os.path.join(rec_dir, virer), doublons_dir)
                    deplaces += 1
                    lignes.append(f"[casse-déplacé] {virer} -> {doublons_dir}/ (gardé : {garder})")
            print(f"--apply : {deplaces} doublon(s) de casse déplacé(s) vers {doublons_dir}"
                  f" (le plus gros est gardé, {entrees_retirees} entrée(s) retirée(s),"
                  f" {entrees_repointees} re-pointée(s)).")
            actions += deplaces

        # 4. orphelins -> nouvelles entrées du catalogue
        if orphelins:
            maintenant = datetime.now(timezone.utc).isoformat(
                timespec="milliseconds").replace("+00:00", "Z")
            ajoutes = 0
            for nom in sorted(orphelins):
                artiste, titre = coupe_artiste_titre(nom)
                if artiste not in catalog or not isinstance(catalog.get(artiste), dict):
                    catalog[artiste] = catalog.get(artiste) or {}
                catalog[artiste][titre] = {
                    "id": None,
                    "vu": maintenant,
                    "coche": False,
                    "grab": True,
                    "fichier": nom,
                    "pub": False,
                }
                ajoutes += 1
                lignes.append(f"[ajouté] {artiste} / {titre} -> {nom}")
            print(f"--apply : {ajoutes} orphelin(s) ajouté(s) au catalogue.")
            actions += ajoutes

        # 5. titres des playlists absents du catalogue -> entrées "en attente"
        #    (recalculé ici : des clés ont pu être créées par les étapes 4)
        manquants_maj = []
        for pid, pl in playlists.items():
            if not isinstance(pl, dict):
                continue
            for t in pl.get("tracks", []) or []:
                if not isinstance(t, dict):
                    continue
                artiste, titre = t.get("artist"), t.get("title")
                if not artiste or not titre:
                    continue
                if not (artiste in catalog and titre in catalog[artiste]):
                    manquants_maj.append((artiste, titre))
        if manquants_maj:
            maintenant = datetime.now(timezone.utc).isoformat(
                timespec="milliseconds").replace("+00:00", "Z")
            crees = 0
            for artiste, titre in manquants_maj:
                if artiste not in catalog or not isinstance(catalog.get(artiste), dict):
                    catalog[artiste] = catalog.get(artiste) or {}
                catalog[artiste][titre] = {
                    "id": None,
                    "vu": maintenant,
                    "coche": False,
                    "grab": False,
                    "fichier": None,
                    "pub": False,
                }
                crees += 1
                lignes.append(f"[recréé] {artiste} / {titre} (en attente, depuis playlists)")
            print(f"--apply : {crees} titre(s) de playlists recréé(s) comme entrée(s) "
                  f"en attente de grab (playlists.json non modifié).")
            actions += crees

        # écriture du catalogue (seulement si quelque chose a changé)
        if a_corriger or doublons_disque or doublons_casse or orphelins or manquants_maj:
            sauve_catalogue(catalog, catalog_path)
        print(f"   sauvegarde : {sauvegarde}")
        if actions == 0:
            print("--apply : rien à faire, tout est déjà cohérent.")
    else:
        if a_corriger or doublons_disque or doublons_casse or orphelins or manquants_pl:
            print("\n(relance avec --apply pour corriger le catalogue,")
            print(" déplacer les doublons et recréer les titres manquants)")

    with open(LOG_PATH, "w", encoding="utf-8") as f:
        f.write("\n".join(lignes) + "\n")
    print(f"Détail : {LOG_PATH}")


# ================================================================
# Point d'entrée
# ================================================================

def main():
    opts = [a for a in sys.argv[1:] if a.startswith("--")]
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    apply_mode = "--apply" in opts
    checkplay_mode = "--checkplay" in opts
    rec_dir = args[0] if args else os.environ.get("RECORD_DIR", "/config/recordings")

    if not os.path.isdir(rec_dir):
        print(f"Dossier introuvable : {rec_dir}")
        sys.exit(1)
    catalog_path = os.path.join(rec_dir, "catalog.json")
    if not os.path.isfile(catalog_path):
        print(f"Catalogue introuvable : {catalog_path}")
        sys.exit(1)

    if checkplay_mode:
        checkplay(rec_dir, catalog_path)
    else:
        coherence(rec_dir, apply_mode)


if __name__ == "__main__":
    main()
