#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
import-musique.py — Import à plat de la musique SMB vers /flat et /flatmedia

Source     : smb://192.168.1.254/Freebox/ImportMusic/Music (Artiste/Album/*.mp3)
Sortie     : /config/flat/Artiste - Titre.ext  (tout à plat, UN SEUL tiret)
            /config/flatmedia/Artiste - Album.jpg  (chaque Folder.jpg trouvé)
Publication : copie des .mp3 et .m4a de /config/flat vers /config/recordings
            (répertoire de l'appli de lecture) SANS JAMAIS ÉCRASER un fichier
            déjà présent. Mémorisé dans le JSON (champ "publie").
Conversion : les .wma (illisibles par le navigateur) sont convertis en .mp3
            320 kbps (qualité max) dans /config/flat, puis publiés.
            Mémorisé dans le JSON (champ "converti") : jamais refait.
Inventaire : import-musique.json (à côté du script)
            - l'album (sous-niveau de répertoire) y reste en commentaire
            - statut par fichier : pending / done / erreur / ignore
            - publication vers l'appli : champ "publie" / "destination_pub"

Relançable : à chaque lancement, le partage est re-scanné (la liste des
fichiers peut grossir), les NOUVEAUX fichiers sont ajoutés en "pending",
les fichiers déjà convertis ("done") sont conservés et sautés.

Comptage en fin d'exécution : réussis / déjà faits / restent à faire / erreurs.

Usage :
    python3 import-musique.py                # scan + copie (reprise auto)
    python3 import-musique.py --scan-only    # liste seulement, aucune copie
    python3 import-musique.py --no-scan      # utilise le dernier inventaire
    python3 import-musique.py --limit 10     # traite 10 fichiers (test)
    python3 import-musique.py --stats        # juste le bilan
    python3 import-musique.py --publish-only # publie flat -> recordings uniquement
    python3 import-musique.py --convert-wma  # convertit les .wma en .mp3 320k

Env surchargeables : SMB_HOST, SMB_SHARE, SMB_USER, SMB_PASSWORD,
                     FLAT_DIR (défaut /config/flat), FLATMEDIA_DIR (défaut /config/flatmedia)
"""

import argparse
import hashlib
import html
import json
import os
import re
import shutil
import subprocess
import sys
import time

# ---------------------------------------------------------------- config
SMB_HOST = os.environ.get("SMB_HOST", "192.168.1.254")
SMB_SHARE = os.environ.get("SMB_SHARE", "Freebox")
SMB_USER = os.environ.get("SMB_USER", "freebox")
SMB_PASSWORD = os.environ.get("SMB_PASSWORD", "expresso")
RACINE = "ImportMusic/Music"

FLAT_DIR = os.environ.get("FLAT_DIR", "/config/flat")
FLATMEDIA_DIR = os.environ.get("FLATMEDIA_DIR", "/config/flatmedia")
RECORD_DIR = os.environ.get("RECORD_DIR", "/config/recordings")

# Formats publiés vers l'appli (lisibles par le navigateur)
PUBLISH_EXTS = {".mp3", ".m4a"}

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
JSON_PATH = os.path.join(SCRIPT_DIR, "import-musique.json")
TMP_DIR = os.path.join(FLAT_DIR, ".import-tmp")

# ------------------------------------------------------------- confirmations
class Confirmations:
    """Confirmations interactives [O/n/a] — OUI par défaut (Entrée).
      - o / Entrée : oui pour CE fichier
      - a (« tout ») : oui pour tous les fichiers restants de la phase
      - n           : non — le fichier restera à traiter au prochain run
    Sans terminal (nohup, tube) ou --yes : on ne demande JAMAIS — un job
    d'arrière-plan ne doit pas se bloquer sur une question."""

    def __init__(self):
        self.interactif = False
        self.tout = set()          # phases confirmées en bloc (« a »)

    def configurer(self, force_yes=False):
        self.interactif = (not force_yes) and sys.stdin.isatty()
        self.tout = set()

    def demander(self, texte, phase=None):
        if not self.interactif or phase in self.tout:
            return True
        while True:
            try:
                r = input("%s [O/n/a] : " % texte).strip().lower()
            except EOFError:
                return True
            if r in ("", "o", "oui", "y", "yes"):
                return True
            if r in ("a", "t", "tout"):
                if phase:
                    self.tout.add(phase)
                return True
            if r in ("n", "non", "no"):
                return False
            print("  ? répondre O (oui), n (non) ou a (oui à tout)")


CONFIRM = Confirmations()

AUDIO_EXT = {".mp3", ".m4a", ".wma", ".flac", ".ogg", ".aac", ".opus", ".wv"}
LS_BATCH = 40          # nb de "ls" par process smbclient (scan)
GET_BATCH = 10         # nb de "get" par process smbclient (copie)
GET_TIMEOUT = 900      # secondes max pour un téléchargement spécial (mget)
BLOCKS_RE = re.compile(r"^\s*\d+ blocks of size \d+\.\s+\d+ blocks available\s*$",
                       re.M)


# ---------------------------------------------------------------- couche SMB
class SMBError(Exception):
    pass


def smb_run(cmds, timeout=900):
    """Exécute une liste de commandes smbclient dans UN process.
    Retourne la sortie (stdout+stderr)."""
    full = ["smbclient", "//%s/%s" % (SMB_HOST, SMB_SHARE),
            "-U", "%s%%%s" % (SMB_USER, SMB_PASSWORD),
            "--socket-options=TCP_NODELAY IPTOS_LOWDELAY",
            "-c", "; ".join(cmds)]
    try:
        p = subprocess.run(full, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise SMBError("timeout smbclient (%ds)" % timeout)
    return (p.stdout or "") + "\n" + (p.stderr or "")


def smb_run_retry(cmds, timeout=900, retries=3):
    last = None
    for attempt in range(1, retries + 1):
        try:
            return smb_run(cmds, timeout)
        except SMBError as e:
            last = e
            time.sleep(2 * attempt)
    raise SMBError("échec après %d essais : %s" % (retries, last))


def _check_path(p):
    """Caractères non gérables dans -c ..."""
    for bad in ('"', ";", "\n", "\r", "*"):
        if bad in p:
            raise SMBError("caractère non géré (%r) dans : %s" % (bad, p))


BAD_CHARS = '";\n\r*'


def smb_get_special(remote, local_dir, size_expected):
    """Télécharge un fichier dont le nom contient des caractères
    interdits du mode batch (`;` `"` etc.) via mget + joker '?'.
    Le fichier arrive sous son nom d'origine dans local_dir."""
    d, name = remote.rsplit("/", 1)
    mask = "".join("?" if c in BAD_CHARS else c for c in name)
    cmds = ['prompt', 'lcd "%s"' % local_dir, 'cd "%s"' % d,
            'mget "%s"' % mask]
    smb_run_retry(cmds, timeout=GET_TIMEOUT)
    dst = os.path.join(local_dir, name)
    if not os.path.exists(dst):
        raise SMBError("mget : fichier non arrivé (%s)" % mask)
    got = os.path.getsize(dst)
    if size_expected and got != size_expected:
        raise SMBError("taille incohérente après mget (%d != %d)"
                       % (got, size_expected))
    return dst


def parse_ls(output):
    entries = []
    for line in output.splitlines():
        m = re.match(r"^\s+(.+?)\s+([DNAHSR]+)\s+(\d+)\s+"
                     r"(Mon|Tue|Wed|Thu|Fri|Sat|Sun)\s", line)
        if not m:
            continue
        name, typ, size = m.group(1), m.group(2), int(m.group(3))
        if name in (".", ".."):
            continue
        entries.append((name, "D" in typ, size))
    return entries


def smb_ls_many(paths):
    """Liste plusieurs répertoires. Retourne {path: [entries]} ou {path: err}.
    Les chemins problematiques sont traités individuellement."""
    results, todo = {}, []
    for p in paths:
        try:
            _check_path(p)
            todo.append(p)
        except SMBError as e:
            results[p] = e
    for i in range(0, len(todo), LS_BATCH):
        chunk = todo[i:i + LS_BATCH]
        cmds = ['ls "%s/*"' % p for p in chunk]
        try:
            out = smb_run_retry(cmds, timeout=300)
            parts = BLOCKS_RE.split(out)
            # les morceaux vides en début/fin sont ignorés
            chunks = [c for c in parts if c.strip()]
            if len(chunks) == len(chunk):
                for p, c in zip(chunk, chunks):
                    results[p] = parse_ls(c)
                continue
            # nombre de réponses incohérent -> retomber fichier par fichier
        except SMBError:
            pass
        for p in chunk:
            try:
                out = smb_run_retry(['ls "%s/*"' % p], timeout=180)
                results[p] = parse_ls(out)
            except SMBError as e:
                results[p] = e
    return results


# ---------------------------------------------------------------- noms de fichiers
def clean_tag(s):
    """Nettoie pour un nom de fichier. Règle : UN SEUL tiret autorisé
    (le séparateur " - "), donc tout tiret du contenu devient espace."""
    if not s:
        return ""
    s = html.unescape(s)               # " & &#39; ... -> " & '
    s = s.replace("\x00", " ")
    s = s.replace("-", " ")
    s = s.replace("/", " ").replace("\\", " ")
    s = re.sub(r'[<>:"|?*\x00-\x1f]', "", s)
    s = re.sub(r"\s+", " ", s).strip().strip(".")
    return s


def strip_track_prefix(name):
    return re.sub(r"^\s*\d{1,3}[\s._\-]+\s*", "", name).strip()


def strip_tag_track(t):
    """Retire un numéro de piste au début d'un TITRE venu des tags,
    sans casser les vrais titres :
      - '06 Riquet'      -> 'Riquet'      (numéro zéro-paddé : 01..09, 001..)
      - '10 Riquet'      -> 'Riquet'      (2 chiffres + séparateur)
      - '10 Piste 10'    -> 'Piste 10'    (cas WMA sans titre réel)
      - '12th street rag', '2 times', '7 Rings'            -> inchangés
        (pas de séparateur après le nombre, ou 1 seul chiffre)
      - '10' (titre = numéro seul, ex. livre audio)        -> inchangé
    """
    m = re.match(r"^(?:0\d{0,2}|\d{2})[\s._\-]+\s*(\S.*)$", t)
    if m:
        return m.group(1).strip()
    m = re.match(r"^(\d{1,3})\s+(Piste|Track)\s+\1\b.*$", t, re.I)
    if m:
        return re.sub(r"^\d{1,3}\s+", "", t)
    return t


def unique_name(base, ext, used):
    name = "%s%s" % (base, ext)
    i = 2
    while name in used:
        name = "%s (%d)%s" % (base, i, ext)
        i += 1
    return name


# ---------------------------------------------------------------- état (mémoire)
def entry_id(path):
    return hashlib.sha1(path.encode("utf-8", "surrogateescape")).hexdigest()


def load_state():
    if os.path.exists(JSON_PATH):
        try:
            with open(JSON_PATH, "r", encoding="utf-8") as f:
                st = json.load(f)
            if isinstance(st, dict) and "fichiers" in st:
                return st
        except Exception as e:
            print("! JSON illisible (%s) : on repart de zéro" % e)
    return {"scan_le": None, "fichiers": {}}


def save_state(state):
    tmp = JSON_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=1)
    os.replace(tmp, JSON_PATH)


# ---------------------------------------------------------------- scan
def scan(state):
    print("== SCAN //%s/%s/%s ==" % (SMB_HOST, SMB_SHARE, RACINE))
    t0 = time.time()
    old = state.get("fichiers", {})
    new = {}
    to_list = [RACINE]           # queue BFS
    dirs_done = 0
    errors = 0

    while to_list:
        batch = to_list[:200]
        to_list = to_list[200:]
        res = smb_ls_many(batch)
        for path, val in res.items():
            dirs_done += 1
            if isinstance(val, Exception):
                errors += 1
                print("  ! ls %s : %s" % (path, val))
                continue
            rel = path[len(RACINE):].strip("/")
            parts = rel.split("/") if rel else []
            artiste = clean_tag(parts[0]) if parts else ""
            album = "/".join(parts[1:])
            for name, is_dir, size in val:
                full = path + "/" + name
                if is_dir:
                    to_list.append(full)
                    continue
                ext = os.path.splitext(name)[1].lower()
                if name.lower() == "folder.jpg":
                    typ = "cover"
                elif ext in AUDIO_EXT:
                    typ = "audio"
                else:
                    typ = "autre"
                eid = entry_id(full)
                e = {
                    "id": eid,
                    "source": full,
                    "dossier_artiste": artiste,
                    "album": album,          # sous-niveau => en commentaire
                    "nom_original": name,
                    "taille": size,
                    "type": typ,
                    "statut": "ignore" if typ == "autre" else "pending",
                    "artiste": None, "titre": None,
                    "nouveau_nom": None, "destination": None,
                    "erreur": None,
                }
                # mémoire : un fichier déjà converti (done) reste done,
                # les anciennes erreurs sont retentées (pending).
                # On reporte AUSSI la mémoire de conversion (converti,
                # destination_mp3…) et de publication (publie…) : sans ça,
                # chaque scan remettait les .wma « à convertir » et les
                # fichiers « à publier », d'où des doublons « (3) », « (4) »…
                if typ != "autre" and eid in old and old[eid]["statut"] == "done":
                    for k in ("statut", "artiste", "titre", "nouveau_nom",
                              "destination", "converti", "converti_note",
                              "destination_mp3", "nouveau_nom_mp3",
                              "publie", "destination_pub", "publication_note"):
                        if old[eid].get(k) is not None:
                            e[k] = old[eid][k]
                new[eid] = e

    # fusion : on garde la mémoire des fichiers déjà traités (même id = même chemin)
    state["fichiers"] = new
    state["scan_le"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    save_state(state)

    n = {t: sum(1 for e in new.values() if e["type"] == t)
         for t in ("audio", "cover", "autre")}
    print("Scan terminé en %.0fs : %d dossiers, %d fichiers"
          % (time.time() - t0, dirs_done, len(new)))
    print("  audio (mp3) : %d   covers (Folder.jpg) : %d   autres (ignorés) : %d"
          % (n["audio"], n["cover"], n["autre"]))
    if errors:
        print("  ! %d erreurs de listing" % errors)


# ---------------------------------------------------------------- lecture tags
def read_tags(path, fallback_artiste, fallback_titre):
    artiste, titre = "", ""
    try:
        from mutagen import File
        audio = File(path, easy=True)
        if audio is not None and audio.tags:
            try:
                artiste = str(audio.get("artist", [""])[0] or "")
            except Exception:
                pass
            try:
                titre = str(audio.get("title", [""])[0] or "")
            except Exception:
                pass
    except Exception:
        pass
    artiste = clean_tag(artiste)
    if not artiste or artiste.isdigit():
        # tag artiste absent ou corrompu (numéro de piste) -> dossier
        artiste = clean_tag(fallback_artiste) or "Artiste inconnu"
    titre = strip_tag_track(clean_tag(titre)) \
        or clean_tag(strip_track_prefix(fallback_titre))
    return artiste, titre


# ---------------------------------------------------------------- copie
def used_names_from_disk():
    used = set()
    for d in (FLAT_DIR, FLATMEDIA_DIR):
        if os.path.isdir(d):
            for f in os.listdir(d):
                if f != ".import-tmp":
                    used.add(f)
    return used


def process(state, limit=None):
    fichiers = state["fichiers"]
    done_before = sum(1 for e in fichiers.values() if e["statut"] == "done")
    pending = sorted((e for e in fichiers.values() if e["statut"] == "pending"),
                     key=lambda e: (e["type"] != "audio", e["source"]))
    if limit:
        pending = pending[:limit]
    total = len(pending)
    print("\n== COPIE : %d fichier(s) à traiter ==" % total)
    print("  déjà convertis (mémoire) : %d" % done_before)

    used = used_names_from_disk()
    ok = fail = refus = 0
    done_ids = set()

    # batches de téléchargement
    for b0 in range(0, total, GET_BATCH):
        batch = pending[b0:b0 + GET_BATCH]
        os.makedirs(TMP_DIR, exist_ok=True)
        jobs = []                     # (entrée, tmp, spécial)
        for e in batch:
            tmp = os.path.join(TMP_DIR, e["id"] + ".part")
            special = any(c in e["source"] for c in BAD_CHARS)
            try:
                if special:
                    # nom avec caractères interdits -> mget + joker '?'
                    got = smb_get_special(e["source"], TMP_DIR, e["taille"])
                    if os.path.exists(tmp):
                        os.remove(tmp)
                    os.rename(got, tmp)
                else:
                    _check_path(e["source"])
            except Exception as ex:
                e["statut"] = "erreur"
                e["erreur"] = str(ex)
                fail += 1
                print("\n  ! ERREUR %s -> %s" % (e["source"], ex))
                continue
            jobs.append((e, tmp, special))
        os.makedirs(TMP_DIR, exist_ok=True)
        taille = sum(e["taille"] for e, _, sp in jobs if not sp)
        cmds = ['get "%s" "%s"' % (e["source"], t)
                for e, t, sp in jobs if not sp]
        if cmds:
            try:
                smb_run_retry(cmds, timeout=max(600, int(taille / 2e6) + 300))
            except SMBError:
                pass  # on vérifie ci-dessous fichier par fichier

        for e, tmp, _sp in jobs:
            label = "%d/%d" % (min(b0 + len(jobs), total), total)
            print("\r%s  %s" % (label, e["source"][:100].ljust(100)),
                  end="")
            sys.stdout.flush()
            try:
                if not os.path.exists(tmp):
                    # le batch a échoué pour ce fichier -> retry individuel
                    try:
                        smb_run_retry(
                            ['get "%s" "%s"' % (e["source"], tmp)],
                            timeout=max(600, int(e["taille"] / 2e6) + 300))
                    except SMBError:
                        pass
                if not os.path.exists(tmp):
                    raise SMBError("téléchargement absent")
                got = os.path.getsize(tmp)
                if e["taille"] and got != e["taille"]:
                    raise SMBError("taille incohérente (%d != %d)"
                                   % (got, e["taille"]))
                if e["type"] == "audio":
                    fb = os.path.splitext(e["nom_original"])[0]
                    artiste, titre = read_tags(tmp, e["dossier_artiste"], fb)
                    if not artiste:
                        artiste = "Artiste inconnu"
                    base = "%s - %s" % (artiste, titre)
                    if not titre:
                        raise SMBError("titre vide (tags et nom inutilisables)")
                    ext = os.path.splitext(e["nom_original"])[1].lower() or ".mp3"
                    # DÉJÀ IMPORTÉ ? Le partage contient parfois le même album
                    # sous un chemin renommé (ex. dossier avec/sans préfixe
                    # « 02- »). La mémoire étant indexée par chemin source, ces
                    # fichiers repassaient « pending » et étaient recopiés en
                    # « (2) ». Même nom plat + même taille = même fichier :
                    # on réutilise l'import existant, pas de copie.
                    direct = os.path.join(FLAT_DIR, base + ext)
                    if e["taille"] and os.path.exists(direct) \
                            and os.path.getsize(direct) == e["taille"]:
                        os.remove(tmp)
                        e.update({"artiste": artiste, "titre": titre,
                                  "nouveau_nom": base + ext,
                                  "destination": direct,
                                  "statut": "done", "erreur": None,
                                  "note": "déjà importé (chemin source renommé)"})
                        used.add(base + ext)
                        done_ids.add(e["id"])
                        ok += 1
                        continue
                    # DÉJÀ PRÉSENT DANS RECORDINGS ? (morceau importé et publié,
                    # /flat nettoyé depuis) : on ne recrée RIEN — ni copie, ni,
                    # pour un .wma, conversion ultérieure.
                    # mp3/m4a : même nom ET même taille (copie d'octets identiques) ;
                    # wma : un mp3/m4a publié du même nom suffit (tailles incomparables).
                    pub_hit = None
                    if ext in PUBLISH_EXTS:
                        pub = os.path.join(RECORD_DIR, base + ext)
                        if os.path.exists(pub) and (not e["taille"] or os.path.getsize(pub) == e["taille"]):
                            pub_hit = pub
                    else:
                        for ext_eq in (".mp3", ".m4a"):
                            pub = os.path.join(RECORD_DIR, base + ext_eq)
                            if os.path.exists(pub):
                                pub_hit = pub
                                break
                    if pub_hit:
                        os.remove(tmp)
                        e.update({"artiste": artiste, "titre": titre,
                                  "nouveau_nom": base + ext, "destination": None,
                                  "statut": "done", "erreur": None,
                                  "publie": True,
                                  "destination_pub": pub_hit,
                                  "note": "déjà publié : pas de recopie"})
                        if ext == ".wma":
                            e.update({"converti": True,
                                      "destination_mp3": pub_hit,
                                      "nouveau_nom_mp3": os.path.basename(pub_hit)})
                        used.add(base + ext)
                        done_ids.add(e["id"])
                        ok += 1
                        continue
                    nom = unique_name(base, ext, used)
                    dest = os.path.join(FLAT_DIR, nom)
                    if not CONFIRM.demander("copier « %s » (%.1f Mo)"
                                            % (nom, e["taille"] / 1e6), "copie"):
                        os.remove(tmp)
                        refus += 1
                        continue
                    shutil.move(tmp, dest)
                    e.update({"artiste": artiste, "titre": titre,
                              "nouveau_nom": nom, "destination": dest,
                              "statut": "done", "erreur": None})
                else:  # cover
                    art = e["dossier_artiste"] or "Inconnu"
                    alb = e["album"] or ""
                    base = ("%s - %s" % (art, clean_tag(alb))).strip() if alb else art
                    direct = os.path.join(FLATMEDIA_DIR, base + ".jpg")
                    # même dédoublonnage que pour l'audio (dossier renommé)
                    if e["taille"] and os.path.exists(direct) \
                            and os.path.getsize(direct) == e["taille"]:
                        os.remove(tmp)
                        e.update({"artiste": art, "nouveau_nom": base + ".jpg",
                                  "destination": direct, "statut": "done",
                                  "erreur": None,
                                  "note": "déjà importé (chemin source renommé)"})
                        used.add(base + ".jpg")
                        done_ids.add(e["id"])
                        ok += 1
                        continue
                    nom = unique_name(base, ".jpg", used)
                    dest = os.path.join(FLATMEDIA_DIR, nom)
                    if not CONFIRM.demander("copier la pochette « %s »" % nom, "copie"):
                        os.remove(tmp)
                        refus += 1
                        continue
                    shutil.move(tmp, dest)
                    e.update({"artiste": art, "nouveau_nom": nom,
                              "destination": dest,
                              "statut": "done", "erreur": None})
                used.add(nom)
                done_ids.add(e["id"])
                ok += 1
            except Exception as ex:
                e["statut"] = "erreur"
                e["erreur"] = str(ex)
                fail += 1
                if os.path.exists(tmp):
                    try:
                        os.remove(tmp)
                    except OSError:
                        pass
                print("\n  ! ERREUR %s -> %s" % (e["source"], ex))
        save_state(state)   # mémoire mise à jour après chaque batch

    save_state(state)
    if refus:
        print("  refusés (restent à traiter) : %d" % refus)
    bilan(state, ok=ok, fail=fail, done_before=done_before)


def bilan(state, ok=None, fail=None, done_before=None, title="BILAN"):
    f = state["fichiers"]
    n_done = sum(1 for e in f.values() if e["statut"] == "done")
    n_pend = sum(1 for e in f.values() if e["statut"] == "pending")
    n_err = sum(1 for e in f.values() if e["statut"] == "erreur")
    n_ign = sum(1 for e in f.values() if e["statut"] == "ignore")
    print("\n" + "=" * 60)
    print(title)
    if ok is not None:
        print("  Réussis cette exécution : %d" % ok)
        print("  Erreurs cette exécution : %d" % fail)
    print("  Déjà faits (mémoire)    : %d" % n_done)
    print("  Restent à faire         : %d" % n_pend)
    print("  En erreur (total)       : %d" % n_err)
    print("  Ignorés (non mp3)       : %d" % n_ign)
    print("=" * 60)
    print("Inventaire : %s" % JSON_PATH)


def fix_names(state):
    """Corrige les fichiers déjà copiés dont le titre contient encore
    un numéro de piste (ex. 'Artiste - 06 Titre.mp3' -> 'Artiste - Titre.mp3').
    Renomme sur le disque et met à jour le JSON (le statut reste done)."""
    done = sorted((e for e in state["fichiers"].values()
                   if e["statut"] == "done" and e["type"] == "audio"
                   and e.get("titre")),
                  key=lambda e: e.get("destination") or "")
    used = used_names_from_disk()
    fixed = err = 0
    for e in done:
        dest = e.get("destination")
        if not dest or not os.path.exists(dest):
            continue
        t2 = strip_tag_track(e["titre"]).strip()
        if not t2 or t2 == e["titre"]:
            continue
        art = e.get("artiste") or e["dossier_artiste"]
        ext = os.path.splitext(dest)[1] or ".mp3"
        nom = unique_name("%s - %s" % (art, t2), ext, used)
        new_dest = os.path.join(FLAT_DIR, nom)
        if nom == e.get("nouveau_nom"):
            continue
        try:
            os.rename(dest, new_dest)
        except OSError as ex:
            print("! rename échoué %s : %s" % (dest, ex))
            err += 1
            continue
        used.discard(e.get("nouveau_nom"))
        used.add(nom)
        e["titre"] = t2
        e["nouveau_nom"] = nom
        e["destination"] = new_dest
        fixed += 1
    save_state(state)
    print("Noms corrigés : %d   (échecs : %d)" % (fixed, err))


# ---------------------------------------------------------------- hub
# Le serveur du hub (spotify-hub.js) surveille /config/recordings : il y
# importerait un fichier à MOITIÉ copié par publish() (contrôle d'intégrité
# → déplacement en badformat/). On l'arrête donc avant de publier, et on
# le relance après (spotify-hub.sh est idempotent : il réutilise Chromium
# et le flux Icecast s'ils tournent encore).
HUB_SH = os.path.join(os.path.dirname(SCRIPT_DIR), "spotify-hub.sh")
HUB_LOG = os.path.expanduser("~/.cache/spotify-hub-restart.log")

def hub_running():
    """True si le serveur du hub (node spotify-hub.js) tourne."""
    try:
        out = subprocess.run(["pgrep", "-f", r"node .*spotify-hub\.js"],
                             capture_output=True, text=True)
        return bool(out.stdout.strip())
    except OSError:
        return False

def stop_hub():
    """Arrête le serveur du hub ET sa boucle de relance (sinon elle le
    remettrait en route en 2 s). SIGINT partout : ffmpeg finalise le MP3
    en cours (« incomplet »), le hub le récupérera au redémarrage."""
    subprocess.run(["pkill", "-f", r"bash .*spotify-hub\.sh"], capture_output=True)
    subprocess.run(["pkill", "-INT", "-f", r"node .*spotify-hub\.js"],
                   capture_output=True)
    # ffmpeg de grab rendu orphelin par la mort du serveur : celui-là a
    # « -c copy » et le flux en ENTREE, contrairement au diffuseur Icecast
    subprocess.run(["pkill", "-INT", "-f", r"ffmpeg .*-c copy.*stream\.mp3"],
                   capture_output=True)
    for _ in range(10):          # on attend sa mort (max 5 s)
        if not hub_running():
            return True
        time.sleep(0.5)
    return False

def start_hub():
    """Relance spotify-hub.sh (idempotent), détaché du présent script."""
    if not os.path.exists(HUB_SH):
        print("! %s introuvable : relance le hub à la main" % HUB_SH)
        return
    os.makedirs(os.path.dirname(HUB_LOG), exist_ok=True)
    log = open(HUB_LOG, "a")
    subprocess.Popen(["bash", HUB_SH], stdout=log, stderr=log,
                     stdin=subprocess.DEVNULL, start_new_session=True)
    print("hub relancé : bash %s (log : %s)" % (HUB_SH, HUB_LOG))

def publish(state, verbose=True):
    """Copie les .mp3/.m4a de FLAT_DIR vers RECORD_DIR (appli de lecture),
    SANS ÉCRASER un fichier déjà présent. Statut mémorisé dans le JSON
    (champs "publie" / "destination_pub"), donc relançable.
    Le serveur du hub est arrêté le temps de la copie (reprise auto ensuite)."""
    os.makedirs(RECORD_DIR, exist_ok=True)
    entries = [e for e in state["fichiers"].values()
               if e["statut"] == "done" and e["type"] == "audio"
               and e.get("nouveau_nom")]
    entries.sort(key=lambda x: x.get("destination") or "")
    copie = deja_pub = doublon = non_publiable = 0

    # Y a-t-il vraiment des fichiers à copier ? (sinon on ne touche pas au hub)
    todo = 0
    for e in entries:
        conv = bool(e.get("converti") and e.get("destination_mp3")
                    and os.path.exists(e["destination_mp3"]))
        pub_nom = e["nouveau_nom_mp3"] if conv else e["nouveau_nom"]
        pub_src = e["destination_mp3"] if conv else e.get("destination")
        if os.path.splitext(pub_nom)[1].lower() not in PUBLISH_EXTS:
            continue
        dst = os.path.join(RECORD_DIR, pub_nom)
        if os.path.exists(dst) or not pub_src or not os.path.exists(pub_src):
            continue
        todo += 1
    hub_stopped = False
    if todo and hub_running():
        print("arrêt du serveur hub pour publier (%d fichier(s) à copier)…" % todo)
        hub_stopped = stop_hub()
        if not hub_stopped:
            print("! le hub ne s'arrête pas : publication quand même")
    try:
        for i, e in enumerate(entries, 1):
            conv = bool(e.get("converti") and e.get("destination_mp3")
                        and os.path.exists(e["destination_mp3"]))
            pub_nom = e["nouveau_nom_mp3"] if conv else e["nouveau_nom"]
            pub_src = e["destination_mp3"] if conv else e.get("destination")
            ext = os.path.splitext(pub_nom)[1].lower()
            if ext not in PUBLISH_EXTS:
                non_publiable += 1    # format illisible par le navigateur
                continue
            dst = os.path.join(RECORD_DIR, pub_nom)
            if e.get("publie") and os.path.exists(dst):
                deja_pub += 1
                continue
            if not pub_src or not os.path.exists(pub_src):
                continue               # fichier absent de flat
            if os.path.exists(dst):
                # n'écrase pas : un fichier du même nom existe déjà
                e["publie"] = True
                e["publication_note"] = "déjà présent (non écrasé)"
                doublon += 1
                continue
            if verbose:
                print("\r%d/%d  publie : %s" % (i, len(entries),
                                                 pub_nom[:90]), end="")
                sys.stdout.flush()
            shutil.copy2(pub_src, dst)
            e["publie"] = True
            e["destination_pub"] = dst
            e.pop("publication_note", None)
            copie += 1
            if i % 20 == 0:
                save_state(state)
    finally:
        save_state(state)
        if hub_stopped:
            start_hub()
    if verbose:
        print("\n== PUBLICATION vers %s ==" % RECORD_DIR)
        print("  Copiés cette exécution      : %d" % copie)
        print("  Déjà publiés (mémoire)      : %d" % deja_pub)
        print("  Déjà présents (non écrasés) : %d" % doublon)
        print("  Non publiables (.wma)       : %d" % non_publiable)


def convert_wma(state, limit=None, verbose=True):
    """Convertit les .wma déjà importés dans FLAT_DIR en .mp3 320 kbps
    (qualité max). Mémorisé dans le JSON (champ "converti") : relancer le
    script ne REFAIT JAMAIS une conversion déjà réussie."""
    if not shutil.which("ffmpeg"):
        print("! ffmpeg introuvable")
        sys.exit(1)
    todo = sorted((e for e in state["fichiers"].values()
                   if e["statut"] == "done" and e["type"] == "audio"
                   and os.path.splitext(e.get("nouveau_nom") or "")[1].lower() == ".wma"),
                  key=lambda x: x.get("destination") or "")
    if limit:
        todo = todo[:limit]
    flat_files = set(os.listdir(FLAT_DIR))
    conv = deja = err = refus = 0
    t0 = time.time()
    print("== CONVERSION WMA -> MP3 320 kbps : %d fichier(s) à traiter ==" % len(todo))
    for i, e in enumerate(todo, 1):
        dst_mp3 = e.get("destination_mp3")
        if e.get("converti") and dst_mp3 and os.path.exists(dst_mp3):
            deja += 1                 # déjà converti -> jamais refait
            continue
        src = e.get("destination")
        if not src or not os.path.exists(src):
            continue
        base = os.path.splitext(e["nouveau_nom"])[0]
        # ÉQUIVALENT DÉJÀ PRÉSENT ? Un mp3/m4a du même nom dans flat, ou
        # déjà publié dans recordings : la conversion serait un doublon.
        skip = None
        for ext_eq in (".mp3", ".m4a"):
            eq = os.path.join(FLAT_DIR, base + ext_eq)
            if os.path.exists(eq):
                e.update({"converti": True,
                          "destination_mp3": eq,
                          "nouveau_nom_mp3": base + ext_eq,
                          "converti_note": "équivalent %s déjà présent : conversion inutile" % ext_eq})
                skip = eq
                break
            pub = os.path.join(RECORD_DIR, base + ext_eq)
            if os.path.exists(pub):
                e.update({"converti": True,
                          "destination_mp3": pub,
                          "nouveau_nom_mp3": base + ext_eq,
                          "converti_note": "déjà publié : conversion inutile",
                          "publie": True, "destination_pub": pub})
                skip = pub
                break
        if skip:
            deja += 1
            continue
        nom, k = base + ".mp3", 2
        while nom in flat_files:
            nom, k = "%s (%d).mp3" % (base, k), k + 1
        dst = os.path.join(FLAT_DIR, nom)
        tmp = dst + ".part"
        if not CONFIRM.demander("convertir « %s » → « %s » (320k)"
                                % (os.path.basename(src), nom), "conversion"):
            refus += 1
            continue
        if verbose:
            print("[%d/%d] %s" % (i, len(todo), nom), flush=True)
        r = subprocess.run(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
             "-i", src, "-vn", "-c:a", "libmp3lame", "-b:a", "320k",
             "-id3v2_version", "3", "-f", "mp3", tmp],
            capture_output=True, text=True)
        if r.returncode != 0 or not os.path.exists(tmp):
            e["converti"] = False
            e["converti_erreur"] = (r.stderr or "échec ffmpeg").strip()[:200]
            err += 1
            print("  ! ERREUR %s : %s" % (nom, e["converti_erreur"]), flush=True)
            if os.path.exists(tmp):
                os.remove(tmp)
            continue
        os.replace(tmp, dst)
        flat_files.add(nom)
        e["converti"] = True
        e.pop("converti_erreur", None)
        e["nouveau_nom_mp3"] = nom
        e["destination_mp3"] = dst
        conv += 1
        if conv % 50 == 0:
            # publication intermédiaire (silencieuse, idempotente)
            publish(state, verbose=False)
            print("   ... publication intermédiaire effectuée", flush=True)
        if i % 10 == 0:
            save_state(state)
            rate = i / max(1, time.time() - t0)
            print("   ... %d/%d — %.0f fichiers/min, ETA ~%.0f min"
                  % (i, len(todo), rate * 60, (len(todo) - i) / rate / 60),
                  flush=True)
    save_state(state)
    print("== BILAN CONVERSION ==")
    print("  Convertis cette exécution : %d" % conv)
    print("  Déjà convertis (mémoire)  : %d" % deja)
    print("  Refusés (à retraiter)      : %d" % refus)
    print("  Erreurs                   : %d" % err)


# ------------------------------------------------- fusion des variantes d'artistes
# Même artiste, orthographes différentes -> un seul nom. Les fichiers sont
# renommés dans FLAT_DIR / FLATMEDIA_DIR et RECORD_DIR (sans écraser), le
# JSON est mis à jour. Relançable : rien n'est refait.
ARTIST_MERGES = {
    "Compay y Segundo": "Compay Segundo",
    "Afro-Cuban All Stars": "Afro Cuban All Stars",
    "Afrocuban all Stars": "Afro Cuban All Stars",
    "Bill Haley & the Comets": "Bill Haley & His Comets",
    "De Knight Freedman": "Bill Haley & His Comets",
    "Au P'Tit Bonheur": "Au P'tit Bonheur",
    "Kassav'": "Kassav",
    "Edmer Food Beat": "Elmer Food Beat",
    "Dr ALban": "Dr Alban",
    "Balkan beat box": "Balkan Beat Box",
    "Africando; Shoubou": "Africando",
    "Africando, Pape Seck": "Africando",
    "Africando, Medoune Diallo": "Africando",
    "Medoune Diallo": "Africando",
    "Alpha Blondy, The Wailers": "Alpha Blondy",
    "Emir Kusturica": "Emir Kustorica & No Smoking Orchestra",
    "Bob Marley & The Wailers": "Bob Marley",
    "Billy ze Kid": "Billy Ze Kick et les Gamins en folie",
    "El Niño y la Verdad, Elito Revé y su Charangón": "Elito Revé y su Charangón",
}

# Règles par famille (accent/apostrophe/casse ignorés) :
#   "Havana/Habana D...Primera" (± préfixe Alexander Abreu) -> Havana D' Primera
#   "Elito Reve..." (toutes variantes Jr/Revé)              -> Elito Revé y su Charangón
ARTIST_RULES = [
    (r"^(alexander\s+abreu\s+)?(havana|habana)\s*d\s*primera", "Havana D' Primera"),
    (r"^elito\s+reve", "Elito Revé y su Charangón"),
]


def _art_norm(s):
    import unicodedata
    s = unicodedata.normalize("NFD", s)
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", s.lower())).strip()


def merged_artist_name(art):
    """Nom fusionné si l'artiste est une variante, sinon None."""
    a = re.sub(r"\s+", " ", (art or "")).strip()
    if not a:
        return None
    if a in ARTIST_MERGES and ARTIST_MERGES[a] != a:
        return ARTIST_MERGES[a]
    n = _art_norm(a)
    for pat, new in ARTIST_RULES:
        if re.match(pat, n) and new != a:
            return new
    return None


def _rename_in_dir(old_path, new_basename, base_dir):
    """Renomme old_path -> base_dir/new_basename SANS ÉCRASER (suffixe (n)).
    Retourne le nom final utilisé."""
    final = new_basename
    i = 2
    while os.path.exists(os.path.join(base_dir, final)):
        racine, ext = os.path.splitext(new_basename)
        final = "%s (%d)%s" % (racine, i, ext)
        i += 1
    os.rename(old_path, os.path.join(base_dir, final))
    return final


def merge_artists(state, verbose=True):
    """Applique les fusions : renomme fichiers + JSON, sans écraser."""
    ok = 0
    entries = [e for e in state["fichiers"].values()
               if e.get("statut") == "done" and e.get("type") in ("audio", "cover")]
    entries.sort(key=lambda x: x.get("destination") or "")
    for e in entries:
        art = e.get("artiste") or ""
        new_art = merged_artist_name(art)
        if not new_art:
            continue
        try:
            # 1. fichier d'origine dans flat (et covers dans flatmedia)
            if e.get("destination") and os.path.exists(e["destination"]) \
                    and e.get("nouveau_nom") and " - " in e["nouveau_nom"]:
                rest = e["nouveau_nom"].split(" - ", 1)[1]
                final = _rename_in_dir(e["destination"],
                                      "%s - %s" % (new_art, rest),
                                      os.path.dirname(e["destination"]))
                e["nouveau_nom"] = final
                e["destination"] = os.path.join(os.path.dirname(e["destination"]), final)
            # 2. mp3 converti (wma -> mp3)
            if e.get("destination_mp3") and os.path.exists(e["destination_mp3"]) \
                    and e.get("nouveau_nom_mp3") and " - " in e["nouveau_nom_mp3"]:
                rest = e["nouveau_nom_mp3"].split(" - ", 1)[1]
                final = _rename_in_dir(e["destination_mp3"],
                                      "%s - %s" % (new_art, rest),
                                      os.path.dirname(e["destination_mp3"]))
                e["nouveau_nom_mp3"] = final
                e["destination_mp3"] = os.path.join(os.path.dirname(e["destination_mp3"]), final)
            # 3. copie publiée dans recordings
            if e.get("destination_pub") and os.path.exists(e["destination_pub"]):
                old_base = os.path.basename(e["destination_pub"])
                rest = old_base.split(" - ", 1)[1] if " - " in old_base else old_base
                final = _rename_in_dir(e["destination_pub"],
                                      "%s - %s" % (new_art, rest),
                                      os.path.dirname(e["destination_pub"]))
                e["destination_pub"] = os.path.join(os.path.dirname(e["destination_pub"]), final)
            e["artiste"] = new_art
            e["fusion_ancien_artiste"] = art
            ok += 1
            if verbose:
                print("fusion : %-45s -> %s" % (art, new_art), flush=True)
            if ok % 25 == 0:
                save_state(state)
        except Exception as ex:
            print("  ! ERREUR %s : %s" % (art, ex), flush=True)
    save_state(state)
    print("== BILAN FUSION ARTISTES ==")
    print("  Fusions effectuées : %d" % ok)


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description="Import à plat ImportMusic/Music")
    ap.add_argument("--scan-only", action="store_true",
                    help="scanne et construit le JSON, ne copie rien")
    ap.add_argument("--no-scan", action="store_true",
                    help="ne re-scanne pas (utilise le dernier inventaire)")
    ap.add_argument("--limit", type=int, default=None,
                    help="limite le nombre de fichiers traités (test)")
    ap.add_argument("--stats", action="store_true",
                    help="affiche juste le bilan et sort")
    ap.add_argument("--publish-only", action="store_true",
                    help="publie flat -> recordings sans toucher au SMB")
    ap.add_argument("--convert-wma", action="store_true",
                    help="convertit les .wma déjà importés en .mp3 320k puis publie")
    ap.add_argument("--merge-artists", action="store_true",
                    help="fusionne les variantes d'artistes (renommages flat/"
                         "recordings + JSON, sans écrasement)")
    ap.add_argument("--fix-names", action="store_true",
                    help="corrige les noms déjà copiés (retire les numéros "
                         "de piste laissés par erreur) puis sort")
    ap.add_argument("-y", "--yes", action="store_true",
                    help="pas de confirmation interactive")
    args = ap.parse_args()

    CONFIRM.configurer(force_yes=args.yes)

    def confirmer(texte, phase=None):
        return CONFIRM.demander(texte, phase)

    state = load_state()
    if args.stats:
        bilan(state, title="BILAN (aucune action)")
        return
    if args.fix_names:
        fix_names(state)
        bilan(state, title="BILAN APRÈS CORRECTION DES NOMS")
        return
    if args.merge_artists:
        merge_artists(state)
        return
    if args.convert_wma:
        convert_wma(state, limit=args.limit)
        publish(state)
        return
    if args.publish_only:
        publish(state)
        return

    for d in (FLAT_DIR, FLATMEDIA_DIR):
        if not os.path.isdir(d):
            try:
                os.makedirs(d)
            except Exception as ex:
                print("! Impossible de créer %s : %s" % (d, ex))
                sys.exit(1)

    if args.no_scan and not state.get("scan_le"):
        print("! Pas d'inventaire existant : scan obligatoire")
        sys.exit(1)

    if not args.no_scan:
        scan(state)

    if args.scan_only:
        bilan(state, title="INVENTAIRE (aucune copie)")
        return

    def nb_a_publier():
        n = 0
        for e in state["fichiers"].values():
            if e["statut"] != "done" or e["type"] != "audio" or not e.get("nouveau_nom"):
                continue
            conv = bool(e.get("converti") and e.get("destination_mp3")
                        and os.path.exists(e["destination_mp3"]))
            pub_nom = e["nouveau_nom_mp3"] if conv else e["nouveau_nom"]
            pub_src = e["destination_mp3"] if conv else e.get("destination")
            if os.path.splitext(pub_nom)[1].lower() not in PUBLISH_EXTS:
                continue
            dst = os.path.join(RECORD_DIR, pub_nom)
            if os.path.exists(dst) or not pub_src or not os.path.exists(pub_src):
                continue
            n += 1
        return n

    pending_size = sum(e["taille"] for e in state["fichiers"].values()
                       if e["statut"] == "pending")
    free = shutil.disk_usage(FLAT_DIR).free
    print("Reste à copier : %.2f Go — Libre : %.2f Go"
          % (pending_size / 1e9, free / 1e9))
    if pending_size > free * 0.95:
        print("! ATTENTION : espace libre insuffisant, copie annulée")
        sys.exit(1)
    # chaque phase demande confirmation [O/n] — Entrée = oui
    n_copie = sum(1 for e in state["fichiers"].values() if e["statut"] == "pending")
    if n_copie and confirmer("Copier %d fichier(s) depuis le partage ?" % n_copie,
                             "copie"):
        process(state, limit=args.limit)
    else:
        print("copie sautée")

    n_wma = sum(1 for e in state["fichiers"].values()
                if e["statut"] == "done" and e["type"] == "audio"
                and (e.get("nouveau_nom") or "").lower().endswith(".wma")
                and not (e.get("converti") and e.get("destination_mp3")
                         and os.path.exists(e["destination_mp3"])))
    if n_wma and confirmer("Convertir %d .wma en mp3 320k ?" % n_wma,
                           "conversion"):
        convert_wma(state, limit=args.limit)
    else:
        print("conversion sautée" if n_wma else "rien à convertir")

    n_pub = nb_a_publier()
    if n_pub and confirmer("Publier %d fichier(s) vers %s ?" % (n_pub, RECORD_DIR),
                          "publication"):
        publish(state)
    else:
        print("publication sautée" if n_pub else "rien à publier")


if __name__ == "__main__":
    main()
