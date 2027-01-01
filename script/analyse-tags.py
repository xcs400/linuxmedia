#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
analyse-tags.py — Compare l'artiste du NOM DE FICHIER avec l'artiste des TAGS
pour tous les fichiers audio de /config/recordings.

But : repérer les fichiers mal rangés (compilations fourre-tout, artistes
inconnus, duos, variantes d'orthographe) AVANT toute correction.

Sortie :
  - analyse-tags.log      : liste lisible de TOUTES les discordances,
                            groupée par catégorie et par artiste
  - analyse-tags-dry.json : détail machine (pour --apply plus tard)

Usage :
    python3 analyse-tags.py            # analyse seule, génère le log
    python3 analyse-tags.py --apply    # applique les renommages proposés
                                       # (d'abord lire le log !)

--apply renomme les fichiers selon l'artiste du TAG (jamais d'écrasement :
suffixe " (n)" en cas de collision) et met à jour import-musique.json
lorsque le fichier y est référencé. Sans --apply : RIEN n'est modifié.
"""

import json
import os
import re
import sys
import time
import unicodedata
from mutagen import File

REC_DIR = os.environ.get("RECORD_DIR", "/config/recordings")
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
JSON_PATH = os.path.join(SCRIPT_DIR, "import-musique.json")
CATALOG_PATH = os.path.join(REC_DIR, "catalog.json")   # catalogue de l'appli
COVERS_DIR = os.path.join(REC_DIR, "covers")           # pochettes <fichier>.jpg
LOG_PATH = os.path.join(SCRIPT_DIR, "analyse-tags.log")
DRY_PATH = os.path.join(SCRIPT_DIR, "analyse-tags-dry.json")

# "artistes" de fichier qui sont en réalité des noms d'album/compilation :
# pour eux, le tag est TOUJOURS la bonne source.
COMPILES_PREFIXES = (
    "compile", "compilation", "divers", "cuba all stars",
    "generation cuba", "barrio latino", "5 legendas", "various",
    "artistes divers",
)
AUDIO_EXT = (".mp3", ".m4a")


def norm(s):
    s = unicodedata.normalize("NFD", (s or "").lower())
    return re.sub(r"[^a-z0-9]", "",
                  "".join(c for c in s if not unicodedata.combining(c)))


def clean_name(s):
    """Nom de fichier propre à partir d'un tag (UN SEUL tiret autorisé)."""
    s = (s or "").replace("\x00", " ").replace("-", " ")
    s = s.replace("/", " ").replace("\\", " ")
    s = re.sub(r'[<>:"|?*\x00-\x1f]', "", s)
    return re.sub(r"\s+", " ", s).strip().strip(".")


def tag_artist_of(path):
    try:
        audio = File(path, easy=True)
        v = (audio.tags.get("artist") if audio and audio.tags else None) or []
        return str(v[0]).strip() if v else ""
    except Exception:
        return ""


def tag_title_of(path):
    try:
        audio = File(path, easy=True)
        v = (audio.tags.get("title") if audio and audio.tags else None) or []
        return str(v[0]).strip() if v else ""
    except Exception:
        return ""


def categorize(file_artist, tag_artist):
    # 1. AUCUNE différence (casse/accents près) -> rien à faire,
    #    même si le nom ressemble à une compilation (ex : tag "Artistes divers"
    #    sur un fichier "Artistes divers - ..." : le tag n'apporte rien).
    if norm(file_artist) == norm(tag_artist):
        return None
    fl = file_artist.lower()
    if tag_artist.strip().isdigit():
        return "tag_pourri"       # tag inutilisable : on ne renomme PAS
    if any(fl.startswith(p) for p in COMPILES_PREFIXES):
        return "compilation"
    if fl == "artiste inconnu":
        return "inconnu"
    if "," in file_artist or "&" in file_artist or " feat" in fl \
            or " et " in fl or " y " in fl:
        return "duo_feat"
    if norm(tag_artist) and (norm(tag_artist) in norm(file_artist)
                             or norm(file_artist) in norm(tag_artist)):
        return "variante"
    return "tag_different"


def analyse():
    rows = []
    for f in sorted(os.listdir(REC_DIR)):
        if not f.lower().endswith(AUDIO_EXT) or " - " not in f:
            continue
        fa = f.split(" - ", 1)[0].strip()
        path = os.path.join(REC_DIR, f)
        ta = tag_artist_of(path)
        if not ta:
            continue
        cat = categorize(fa, ta)
        if cat is None:
            continue
        rows.append({
            "fichier": f,
            "artiste_fichier": fa,
            "artiste_tag": ta,
            "categorie": cat,
            "proposition": "%s - %s" % (clean_name(ta),
                                         f.split(" - ", 1)[1])
                           if cat in ("compilation", "inconnu", "variante",
                                      "duo_feat")
                           else None,
        })
    return rows


def write_log(rows):
    from collections import Counter
    with open(LOG_PATH, "w", encoding="utf-8") as out:
        out.write("ANALYSE TAGS vs NOMS DE FICHIERS — %s\n"
                  % time.strftime("%Y-%m-%d %H:%M:%S"))
        out.write("dossier analysé : %s\n" % REC_DIR)
        out.write("discordances : %d\n\n" % len(rows))

        by_cat = Counter(r["categorie"] for r in rows)
        ordre = ["compilation", "inconnu", "variante", "duo_feat",
                 "tag_different", "tag_pourri"]
        titres = {
            "compilation": ("FICHIER = nom de compilation/album, TAG = vrai artiste "
                            "(renommage proposé)"),
            "inconnu": ('FICHIER = "Artiste inconnu", TAG = vrai artiste '
                        "(renommage proposé)"),
            "variante": ("VARIANTE d'orthographe entre fichier et tag "
                         "(renommage proposé : tag prioritaire)"),
            "duo_feat": ("DUO/FEAT : le fichier liste plusieurs artistes, le tag un "
                         "seul (renommage proposé : tag prioritaire)"),
            "tag_different": ("TAG COMPLETEMENT DIFFERENT (compil déguisée, "
                              "orchestre, inversions…) — À DÉCIDER À LA MAIN"),
            "tag_pourri": ("TAG POURRI (artiste = numéro) — aucun renommage"),
        }
        for cat in ordre:
            sub = [r for r in rows if r["categorie"] == cat]
            if not sub:
                continue
            out.write("=" * 78 + "\n")
            out.write("[%s] %d fichier(s) — %s\n"
                      % (cat.upper(), len(sub), titres[cat]))
            out.write("=" * 78 + "\n")
            # regroupé par artiste de fichier
            by_fa = {}
            for r in sub:
                by_fa.setdefault(r["artiste_fichier"], []).append(r)
            for fa in sorted(by_fa):
                out.write("\n--- %s (%d) ---\n" % (fa, len(by_fa[fa])))
                for r in sorted(by_fa[fa], key=lambda x: x["fichier"]):
                    out.write("    %-70s  tag : %s\n"
                              % (r["fichier"][:70], r["artiste_tag"]))
                    if r["proposition"]:
                        out.write("        -> DEVIENT : %s\n" % r["proposition"])
            out.write("\n")

        n_ren = sum(1 for r in rows if r["proposition"])
        out.write("=" * 78 + "\n")
        out.write("BILAN : %d discordances, dont %d renommages proposés "
                 "(catégories compilation / inconnu / variante / duo_feat)\n"
                 % (len(rows), n_ren))
        out.write("Les catégories TAG_DIFFERENT (%d) ne sont PAS renommées "
                  "automatiquement.\n"
                  % by_cat.get("tag_different", 0))
        out.write("Aucun fichier n'a été modifié (lancer avec --apply pour "
                  "appliquer).\n")
    with open(DRY_PATH, "w", encoding="utf-8") as out:
        json.dump(rows, out, ensure_ascii=False, indent=1)


def _load_catalog():
    if os.path.exists(CATALOG_PATH):
        try:
            with open(CATALOG_PATH, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {}


def _save_catalog(cat):
    tmp = CATALOG_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cat, f, ensure_ascii=False, indent=1)
    os.replace(tmp, CATALOG_PATH)


def _catalog_move_entry(cat, old_name, new_name, new_artist):
    """Déplace l'entrée du catalogue référençant old_name vers le nouvel
    artiste / nouveau fichier. Retourne True si modifié."""
    new_title = new_name.split(" - ", 1)[1] if " - " in new_name else None
    ext = os.path.splitext(new_name)[1]
    if new_title and new_title.lower().endswith(ext.lower()):
        new_title = new_title[: -len(ext)]
    for artist in list(cat.keys()):
        titres = cat[artist]
        for title in list(titres.keys()):
            e = titres[title]
            if e.get("fichier") != old_name:
                continue
            # trouvé : retirer de l'ancien emplacement
            del titres[title]
            if not titres:
                # clé artiste vide (plus aucune entrée) : on la retire
                del cat[artist]
            # poser au nouvel emplacement (conflit : on garde celle avec fichier)
            dest = cat.setdefault(new_artist, {})
            if new_title in dest and dest[new_title].get("fichier") \
                    and dest[new_title]["fichier"] != new_name:
                return False    # destination déjà prise : l'entrée reste orpheline
            dest[new_title] = e
            e["fichier"] = new_name
            return True
    return False


def _rename_cover(old_name, new_name):
    """Renomme la pochette associée (covers/<fichier>.jpg) si elle existe."""
    old_c = os.path.join(COVERS_DIR, old_name + ".jpg")
    if not os.path.exists(old_c):
        return False
    new_c = os.path.join(COVERS_DIR, new_name + ".jpg")
    if os.path.exists(new_c):
        os.remove(new_c)
    os.rename(old_c, new_c)
    return True


def apply(rows):
    """Applique les renommages proposés (catégories sûres uniquement).
    Synchronise TOUT ce qui référence le fichier :
      1. le fichier lui-même (recordings)
      2. import-musique.json (inventaire de l'import)
      3. catalog.json (catalogue de l'appli : artiste/titre/fichier)
      4. covers/<fichier>.jpg (pochette)
    """
    state = None
    if os.path.exists(JSON_PATH):
        try:
            with open(JSON_PATH, encoding="utf-8") as f:
                state = json.load(f)
        except Exception:
            state = None
    by_dest = {}
    for e in (state or {}).get("fichiers", {}).values():
        if e.get("destination_pub"):
            by_dest[os.path.basename(e["destination_pub"])] = e
    catalog = _load_catalog()
    cat_sync = cat_orphan = covers_sync = 0

    ok = skip = err = 0
    for r in rows:
        if not r["proposition"]:
            skip += 1
            continue
        old_path = os.path.join(REC_DIR, r["fichier"])
        if not os.path.exists(old_path):
            skip += 1
            continue
        # titre depuis le nom actuel (partie après " - ")
        titre = r["fichier"].split(" - ", 1)[1]
        base = "%s - %s" % (clean_name(r["artiste_tag"]), titre)
        if norm(os.path.splitext(base)[0]) == norm(os.path.splitext(r["fichier"])[0]):
            skip += 1              # le renommage ne change rien -> on saute
            continue
        final = base
        i = 2
        while os.path.exists(os.path.join(REC_DIR, final)):
            rac, ext = os.path.splitext(base)
            final = "%s (%d)%s" % (rac, i, ext)
            i += 1
        try:
            os.rename(old_path, os.path.join(REC_DIR, final))
            ok += 1
            # --- synchronisation de tout ce qui référence le fichier ---
            e = by_dest.get(r["fichier"])
            if e:
                e["nouveau_nom"] = final
                e["destination_pub"] = os.path.join(REC_DIR, final)
                e["artiste"] = clean_name(r["artiste_tag"])
                e.setdefault("historique", []).append(
                    {"ancien_nom": r["fichier"], "raison": "tag>%s"
                     % r["categorie"], "date": time.strftime("%Y-%m-%d")})
            if _catalog_move_entry(catalog, r["fichier"], final,
                                   clean_name(r["artiste_tag"])):
                cat_sync += 1
            else:
                cat_orphan += 1
            if _rename_cover(r["fichier"], final):
                covers_sync += 1
            print("renommé : %s" % final, flush=True)
        except OSError as ex:
            err += 1
            print("! ERREUR %s : %s" % (r["fichier"], ex), flush=True)
        if ok % 50 == 0 and ok:
            pass
    if state:
        tmp = JSON_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=1)
        os.replace(tmp, JSON_PATH)
    _save_catalog(catalog)
    print("\n== BILAN APPLY ==")
    print("  Fichiers renommés        : %d" % ok)
    print("  Non concernés/skippés    : %d" % skip)
    print("  Erreurs                  : %d" % err)
    print("  catalog.json synchronisé : %d entrées" % cat_sync)
    if cat_orphan:
        print("  ! entrées catalogue orphelines (destination occupée) : %d" % cat_orphan)
    print("  pochettes synchronisées   : %d" % covers_sync)
    print("  Redémarre le hub pour que l'appli recharge le catalogue.")


def main():
    apply_mode = "--apply" in sys.argv
    print("Analyse de %s…" % REC_DIR, flush=True)
    rows = analyse()
    write_log(rows)
    print("Log écrit     : %s" % LOG_PATH)
    print("Détail JSON   : %s" % DRY_PATH)
    if apply_mode:
        print("\n--apply : application des renommages proposés…")
        apply(rows)
    else:
        from collections import Counter
        c = Counter(r["categorie"] for r in rows)
        n_ren = sum(1 for r in rows if r["proposition"])
        print("\nDiscordances  : %d" % len(rows))
        for k in ("compilation", "inconnu", "variante", "duo_feat",
                  "tag_different", "tag_pourri"):
            if c.get(k):
                print("  %-14s : %d" % (k, c[k]))
        print("Renommages qui SERAIENT faits avec --apply : %d" % n_ren)
        print("(aucun fichier modifié pour l'instant)")


if __name__ == "__main__":
    main()
