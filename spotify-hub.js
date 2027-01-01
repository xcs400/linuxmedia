#!/usr/bin/env node
// spotify-hub.js
//
// Serveur de contrôle : lit le titre en cours dans Spotify (Chromium en mode debug),
// expose une page web (bibliothèque artistes/playlists, recherche, titre,
// précédent / lecture / suivant, liste, écoute).
//
// Routes :
//   GET  /                  page de contrôle
//   GET  /api/state         titre, artiste, lecture, liste des titres
//   GET  /api/search?q=...  recherche Spotify, renvoie les titres trouvés
//   POST /api/playpause     lecture / pause
//   POST /api/next          titre suivant
//   POST /api/prev          titre précédent
//   POST /api/play?i=N      joue le titre N de la liste affichée
//   POST /api/play-href?href=...  joue un titre précis (lien /track/...)

const http = require("http");
const fs = require("fs");
const path = require("path");
const puppeteer = require("puppeteer-core");
const { spawn } = require("child_process");
const { WebSocketServer } = require("ws");

const DEBUG_PORT = process.env.DEBUG_PORT || "9222";
const HUB_PORT = Number(process.env.HUB_PORT || 8091);
const ICECAST_PORT = process.env.ICECAST_PORT || "8090";
const SPOTIFY = "https://open.spotify.com/";
// La page est relue à chaque chargement : une modification de spotify-hub.html
// s'applique au simple rechargement du navigateur, sans relancer le serveur.
function loadHtml() {
  return fs
    .readFileSync(path.join(__dirname, "spotify-hub.html"), "utf8")
    .replace("__STREAM_PORT__", ICECAST_PORT);
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

let browser = null;
let state = { title: null, artist: null, playing: null, tracks: [], error: null, updated: null };
let busy = false;
let searchLock = Promise.resolve();

async function getBrowser() {
  if (browser && browser.connected) return browser;
  browser = await puppeteer.connect({
    browserURL: `http://127.0.0.1:${DEBUG_PORT}`,
    defaultViewport: null,
  });
  browser.on("disconnected", () => (browser = null));
  return browser;
}

async function getSpotifyPage() {
  const b = await getBrowser();
  const pages = await b.pages();
  let page = pages.find((p) => p.url().startsWith("https://open.spotify.com"));
  if (!page) {
    page = await b.newPage();
    await page.goto(SPOTIFY, { waitUntil: "domcontentloaded" });
  }
  return page;
}

function readNowPlaying(page) {
  return page.evaluate(() => {
    const text = (sel) => document.querySelector(sel)?.textContent?.trim() || null;
    const title =
      text('[data-testid="context-item-info-title"]') ||
      text('[data-testid="now-playing-widget-v2"] a[href*="/track/"]');
    const artist =
      text('[data-testid="context-item-info-artist"]') ||
      text('[data-testid="now-playing-widget-v2-byline"]');
    const playBtn = document.querySelector('[data-testid="control-button-playpause"]');
    const playing = playBtn ? playBtn.getAttribute("aria-label") === "Pause" : null;
    let fallback = document.title.replace(/\s*[•|-]\s*Spotify.*$/i, "").trim();
    if (/^spotify/i.test(fallback)) fallback = null;
    const link =
      document.querySelector('[data-testid="now-playing-widget-v2"] a[href*="/track/"]') ||
      document.querySelector('[data-testid="context-item-info-title"]')?.closest("a");
    // Pochette du morceau en cours (barre de lecture Spotify)
    const cover =
      ['[data-testid="cover-art-image"] img', '[data-testid="now-playing-widget-v2"] img']
        .map((sel) => document.querySelector(sel)?.src)
        .find((src) => src && /^https?:/.test(src)) || null;
    // Position et durée (m:ss ou h:mm:ss) lues dans la barre de lecture Spotify
    const toSec = (t) => {
      if (!t) return null;
      const parts = t.trim().split(":").map(Number);
      return parts.some(isNaN) ? null : parts.reduce((acc, v) => acc * 60 + v, 0);
    };
    const position = toSec(document.querySelector('[data-testid="playback-position"]')?.textContent);
    const duration = toSec(document.querySelector('[data-testid="playback-duration"]')?.textContent);
    return { title: title || fallback, artist: artist || null, playing, href: link?.href || null, cover, position, duration };
  });
}

// Infos d'une page playlist. Discriminant : [data-testid="playlist-page"] (absent sur un artiste/album).
function readPlaylistInfo(page) {
  return page
    .evaluate(() => {
      const root = document.querySelector('[data-testid="playlist-page"]');
      if (!root) return null;
      const header = root.querySelector('[data-testid="entity-header"]') || root;
      const spans = Array.from(header.querySelectorAll("span"));
      const textOf = (re) => {
        const el = spans.find((x) => re.test(x.textContent));
        return el ? el.textContent.trim() : null;
      };
      const desc = Array.from(header.children).find(
        (c) => c.tagName === "DIV" && c.textContent.trim().length > 20
      );
      return {
        type: textOf(/^\s*public playlist|^\s*private playlist|^\s*playlist\s*$/i),
        name: header.querySelector('[data-testid="entityTitle"] h1')?.textContent.trim() || null,
        description: desc ? desc.textContent.trim() : null,
        creator: header.querySelector('[data-testid="creator-link"]')?.textContent.trim() || null,
        nbTitres: textOf(/\d+ songs?/),
        duree: textOf(/\d+ min \d+ sec/),
        cover: root.querySelector('[data-testid="playlist-image"] img')?.src || null,
      };
    })
    .catch(() => null);
}

// Nom de la page ouverte (en-tête d'une playlist), null si introuvable
function readPageTitle(page) {
  return page
    .evaluate(() => {
      const el = document.querySelector('[data-testid="entityTitle"]') || document.querySelector("h1");
      return el ? el.textContent.trim() : null;
    })
    .catch(() => null);
}

function readTracklist(page) {
  return page.evaluate(() =>
    Array.from(document.querySelectorAll('[data-testid="tracklist-row"]'))
      .map((row, i) => ({
        i,
        title: row.querySelector('a[href*="/track/"]')?.textContent?.trim() || "",
        href: row.querySelector('a[href*="/track/"]')?.href || null,
        artist: Array.from(row.querySelectorAll('a[href*="/artist/"]'))
          .map((a) => a.textContent.trim())
          .join(", "),
      }))
      .filter((t) => t.title)
  );
}

// Clique les boutons « Show more » / « See more » visibles pour afficher plus de
// titres dans la liste (Popular d'un artiste, résultats…). Ne clique PAS les
// liens « Show all » (discographie), qui mènent à d'autres pages.
async function expandTracklist(page) {
  for (let i = 0; i < 10; i++) {
    const clicked = await page
      .evaluate(() => {
        const btn = Array.from(document.querySelectorAll("button"))
          .filter((b) => b.offsetParent !== null)
          .find((b) =>
            /^(show more|see more|voir plus|afficher plus)$/i.test(b.textContent.trim())
          );
        if (!btn) return false;
        btn.click();
        return true;
      })
      .catch(() => false);
    if (!clicked) return;
    await sleep(700);
  }
}

// ================================================================
// CATALOGUE : seuls les titres réellement joués (lecture active) sont enregistrés.
// Les titres seulement affichés dans une liste ne sont pas ajoutés.
// Fichier persistant (volume /config) : artiste → titre → { id, vu, coche, grab, fichier, pub }
// ================================================================
const CATALOG_DIR = process.env.RECORD_DIR || path.join(process.env.HOME || "/config", "recordings");
const CATALOG_FILE = process.env.CATALOG_FILE || path.join(CATALOG_DIR, "catalog.json");
// Ancien emplacement (avant le passage dans recordings/) : migré automatiquement une fois
const OLD_CATALOG_FILE = path.join(process.env.HOME || "/config", ".config", "spotify-hub", "catalog.json");
if (!fs.existsSync(CATALOG_FILE) && fs.existsSync(OLD_CATALOG_FILE)) {
  fs.mkdirSync(path.dirname(CATALOG_FILE), { recursive: true });
  fs.copyFileSync(OLD_CATALOG_FILE, CATALOG_FILE);
  console.log(`[catalogue] migré : ${OLD_CATALOG_FILE} → ${CATALOG_FILE}`);
}
let catalog = {};
try {
  catalog = JSON.parse(fs.readFileSync(CATALOG_FILE, "utf8"));
} catch {
  catalog = {};
}
// Blacklist : titres retirés définitivement via l'icône poubelle (ne reviennent jamais dans le catalogue)
const BLACKLIST_FILE = path.join(CATALOG_DIR, "blacklist.json");
let blacklist = new Set();
try {
  const d = JSON.parse(fs.readFileSync(BLACKLIST_FILE, "utf8"));
  if (Array.isArray(d)) d.forEach((k) => blacklist.add(k));
} catch { blacklist = new Set(); }
function saveBlacklist() {
  fs.mkdirSync(path.dirname(BLACKLIST_FILE), { recursive: true });
  const tmp = BLACKLIST_FILE + ".tmp";
  fs.writeFileSync(tmp, JSON.stringify([...blacklist]));
  fs.renameSync(tmp, BLACKLIST_FILE);
}
function blKey(artist, title) { return `${artist}\u0000${title}`; }

// Versions : incrémentées à chaque sauvegarde, pour que le client sache si quelque chose a changé
let catalogVersion = 0;
function saveCatalog() {
  fs.mkdirSync(path.dirname(CATALOG_FILE), { recursive: true });
  const tmp = CATALOG_FILE + ".tmp";
  fs.writeFileSync(tmp, JSON.stringify(catalog, null, 2));
  fs.renameSync(tmp, CATALOG_FILE);
  catalogVersion++;
}

function isAdvertisement(title, artist) {
  return /^(advertisement|publicité)$/i.test(title || "") || /^(advertisement|publicité)$/i.test(artist || "");
}

// Nettoie un titre : « Highway to Hell • AC/DC » → « Highway to Hell » (même titre, même artiste)
function escapeRe(str) {
  return str.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}
function cleanTitle(title, artist) {
  if (!title) return title;
  let t = title.trim();
  if (artist) t = t.replace(new RegExp(`\\s*[•·]\\s*${escapeRe(artist)}\\s*$`, "i"), "");
  return t.trim();
}
function mergeEntry(into, from) {
  into.coche = !!(into.coche || from.coche);
  into.grab = !!(into.grab || from.grab);
  into.pub = !!(into.pub || from.pub);
  into.fichier = into.fichier || from.fichier;
  into.id = into.id || from.id;
  return into;
}
// Fusionne les doublons existants dans le catalogue (titres avec suffixe d'artiste)
function normalizeCatalog() {
  let changed = false;
  for (const artist of Object.keys(catalog)) {
    const titles = catalog[artist];
    for (const title of Object.keys(titles)) {
      // Entrée « grabbée » sans fichier (données anciennes) : elle n'est pas réellement enregistrée
      if (titles[title].grab && !titles[title].fichier) {
        titles[title].grab = false;
        changed = true;
      }
      const clean = cleanTitle(title, artist);
      if (!clean || clean === title) continue;
      changed = true;
      if (Object.hasOwn(titles, clean)) mergeEntry(titles[clean], titles[title]);
      else titles[clean] = titles[title];
      delete titles[title];
    }
  }
  return changed;
}

function addToCatalog(artist, title, href) {
  title = cleanTitle(title, artist);
  if (!artist || !title || isAdvertisement(title, artist)) return false;
  if (blacklist.has(blKey(artist, title))) return false;
  const byArtist = Object.hasOwn(catalog, artist) ? catalog[artist] : (catalog[artist] = {});
  if (Object.hasOwn(byArtist, title)) {
    if (!byArtist[title].id && href) {
      byArtist[title].id = href;
      return true;
    }
    return false;
  }
  byArtist[title] = { id: href || null, vu: new Date().toISOString(), coche: false, grab: false, fichier: null, pub: false };
  console.log(`[catalogue] nouveau : ${artist} - ${title}`);
  return true;
}

// Enregistre le titre en cours ET tous les titres affichés dans la liste ouverte.
function observeCatalog(np, tracks) {
  let changed = false;
  if (np.title && np.artist) changed = addToCatalog(np.artist, np.title, np.href) || changed;
  for (const t of tracks || []) {
    changed = addToCatalog(t.artist || np.artist || "Inconnu", t.title, t.href) || changed;
  }
  if (changed) saveCatalog();
}

// Décocher un titre enregistré : on efface son enregistrement, pour pouvoir le re-cocher et le regrabber
function clearRecording(entry) {
  if (!entry.grab && !entry.fichier) return;
  if (entry.fichier) {
    const file = path.join(RECORD_DIR, path.basename(entry.fichier));
    if (fs.existsSync(file)) fs.unlinkSync(file);
  }
  entry.grab = false;
  entry.fichier = null;
  entry.pub = false;
  delete entry.analyse;
}

function catalogEntry(artist, title) {
  if (!Object.hasOwn(catalog, artist) || !Object.hasOwn(catalog[artist], title)) return null;
  return catalog[artist][title];
}

// ================================================================
// PLAYLISTS : pour chaque playlist ouverte dans Spotify, on mémorise les titres
// qu'elle contient. Fichier séparé (playlists.json, même dossier que le catalogue) :
//   { "<id Spotify>": { id, href, name, updated, tracks: [{ artist, title }] } }
// Les titres restent aussi dans catalog.json : la playlist ne sert qu'à les regrouper.
// ================================================================
const PLAYLISTS_FILE = process.env.PLAYLISTS_FILE || path.join(CATALOG_DIR, "playlists.json");
let playlists = {};
try {
  const d = JSON.parse(fs.readFileSync(PLAYLISTS_FILE, "utf8"));
  if (d && typeof d === "object" && !Array.isArray(d)) playlists = d;
} catch {
  playlists = {};
}
let playlistsVersion = 0;
function savePlaylists() {
  fs.mkdirSync(path.dirname(PLAYLISTS_FILE), { recursive: true });
  const tmp = PLAYLISTS_FILE + ".tmp";
  fs.writeFileSync(tmp, JSON.stringify(playlists, null, 2));
  fs.renameSync(tmp, PLAYLISTS_FILE);
  playlistsVersion++;
}

// « https://open.spotify.com/playlist/ABC?si=… » → { id, href } ; sinon null
function playlistIdentity(url) {
  const m = /open\.spotify\.com\/playlist\/([A-Za-z0-9]+)/.exec(url || "");
  if (!m) return null;
  return { id: m[1], href: `https://open.spotify.com/playlist/${m[1]}` };
}

// Enregistre la playlist (métadonnées + titres affichés, en union : un titre n'est jamais retiré)
function observePlaylist(pageUrl, info, tracks, fallbackArtist) {
  const pl = playlistIdentity(pageUrl);
  if (!pl || !info || !info.name) return;
  const entry =
    playlists[pl.id] ||
    (playlists[pl.id] = { id: pl.id, href: pl.href, name: info.name, updated: null, tracks: [] });
  const metaOf = (e) => JSON.stringify([e.name, e.creator, e.description, e.cover, e.total, e.duree]);
  const before = metaOf(entry);
  Object.assign(entry, {
    name: info.name,
    // une valeur non lue (page encore en chargement) ne remplace pas la précédente
    creator: info.creator || entry.creator || null,
    description: info.description || entry.description || null,
    cover: info.cover || entry.cover || null,
    total: info.nbTitres || entry.total || null,
    duree: info.duree || entry.duree || null,
  });
  let changed = metaOf(entry) !== before;
  const seen = new Set(entry.tracks.map((t) => blKey(t.artist, t.title)));
  for (const t of tracks || []) {
    const artist = t.artist || fallbackArtist || "Inconnu";
    const title = cleanTitle(t.title, artist);
    if (!title || isAdvertisement(title, artist)) continue;
    const k = blKey(artist, title);
    if (seen.has(k)) continue;
    seen.add(k);
    entry.tracks.push({ artist, title });
    changed = true;
  }
  if (changed) {
    entry.updated = new Date().toISOString();
    savePlaylists();
    console.log(`[playlists] ${info.name} : ${entry.tracks.length} titre(s)`);
  }
}

// ================================================================
// GRAB : enregistrement des titres cochés dans le catalogue.
// Copie du flux Icecast (sans ré-encodage) vers RECORD_DIR.
// Séquentiel : un titre après l'autre, s'arrête quand plus aucun titre n'est coché et non enregistré.
// Tout contrôle de lecture (suivant, précédent, liste…) interrompt le grab (fichier marqué incomplet).
// ================================================================
const RECORD_DIR = process.env.RECORD_DIR || path.join(process.env.HOME || "/config", "recordings");
// Fichiers audio locaux acceptés : mp3 + m4a (les deux lisibles par le navigateur)
const AUDIO_RE = /\.(mp3|m4a)$/i;
// Décalage entre Spotify et Icecast, en ms (à calibrer une fois : le flux arrive en retard)
const GRAB_OFFSET_MS = Number(process.env.GRAB_OFFSET_MS || 0);
const CONTROL_ACTIONS = new Set(["playpause", "next", "prev", "play", "play-href", "goto"]);

const grabState = { running: false, stop: false, current: null, error: null };
let grabPromise = null;

function safeName(str) {
  return String(str).replace(/[\/\\:*?"<>|]/g, "_").trim().slice(0, 120);
}

function parseTime(t) {
  if (!t) return null;
  const parts = t.split(":").map(Number);
  if (parts.some((n) => Number.isNaN(n))) return null;
  return parts.reduce((acc, v) => acc * 60 + v, 0);
}

function readPosition(page) {
  return page
    .evaluate(() => {
      const t = (sel) => document.querySelector(sel)?.textContent?.trim() || "";
      return { position: t('[data-testid="playback-position"]'), duration: t('[data-testid="playback-duration"]') };
    })
    .catch(() => ({ position: "", duration: "" }));
}

function startRecording(file) {
  const proc = spawn(
    "ffmpeg",
    ["-hide_banner", "-loglevel", "error", "-y", "-i", `http://127.0.0.1:${ICECAST_PORT}/stream.mp3`, "-c", "copy", "-f", "mp3", file],
    { stdio: ["ignore", "ignore", "pipe"] }
  );
  proc.errText = "";
  proc.stderr.on("data", (d) => (proc.errText += d));
  return proc;
}

function stopRecording(proc) {
  return new Promise((resolve) => {
    if (!proc || proc.exitCode !== null) return resolve();
    proc.once("exit", () => resolve());
    proc.kill("SIGINT"); // SIGINT : ffmpeg finalise correctement le fichier MP3
    setTimeout(() => proc.exitCode === null && proc.kill("SIGKILL"), 5000);
  });
}

function renameIfExists(from, to) {
  if (fs.existsSync(from)) fs.renameSync(from, to);
  return to;
}

function pendingEntries() {
  const out = [];
  for (const artist of Object.keys(catalog).sort((a, b) => a.localeCompare(b, "fr")))
    for (const title of Object.keys(catalog[artist]).sort((a, b) => a.localeCompare(b, "fr"))) {
      const entry = catalog[artist][title];
      if (entry.coche && !entry.grab) out.push({ artist, title, entry });
    }
  return out;
}

// Titre suivant (sans rien modifier) :
//  - une coche faite depuis le dernier titre choisi passe en premier (la plus récente) ;
//  - sinon, on continue la liste à partir du dernier titre choisi, vers le bas, avec retour en haut.
// Le titre ainsi désigné est affiché d'une flèche rouge dans le Catalogue.
function chooseNext() {
  const pending = pendingEntries();
  if (!pending.length) return null;
  const since = grabState.lastPickAt || 0;
  const newer = pending.filter((p) => (p.entry.cocheAt || 0) > since);
  if (newer.length) return newer.reduce((a, b) => ((b.entry.cocheAt || 0) > (a.entry.cocheAt || 0) ? b : a));
  // Position de la liste (artiste, titre) : on prend le premier titre en attente après le dernier choisi
  const all = [];
  for (const artist of Object.keys(catalog).sort((a, b) => a.localeCompare(b, "fr")))
    for (const title of Object.keys(catalog[artist]).sort((a, b) => a.localeCompare(b, "fr")))
      all.push(`${artist}\u0000${title}`);
  const lastIdx = grabState.lastPickKey ? all.indexOf(grabState.lastPickKey) : -1;
  const after = pending.find((p) => all.indexOf(`${p.artist}\u0000${p.title}`) > lastIdx);
  return after || pending[0];
}

// Enregistre un titre. Retourne "ok", "incomplet" ou lève une erreur.
// Retrouve le lien d'un titre par la recherche Spotify (uniquement si le titre n'a pas de lien)
async function resolveLink(page, artist, title) {
  const q = encodeURIComponent(`${artist} ${title}`.replace(/\s+/g, " ").trim());
  await page.goto(`https://open.spotify.com/search/${q}/tracks`, { waitUntil: "domcontentloaded" });
  await sleep(3000);
  return page.evaluate((t) => {
    const norm = (str) =>
      str.toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "").replace(/[^a-z0-9]/g, "");
    const want = norm(t);
    const hit = Array.from(document.querySelectorAll('a[href*="/track/"]')).find((a) =>
      norm(a.textContent || "").includes(want)
    );
    return hit ? hit.href : null;
  }, title);
}

async function grabOne(artist, title, entry) {
  const page = await getSpotifyPage();
  if (!entry.id) {
    entry.id = await resolveLink(page, artist, title);
    saveCatalog();
    if (!entry.id) throw new Error("lien introuvable par la recherche Spotify (titre ignoré)");
  }
  fs.mkdirSync(RECORD_DIR, { recursive: true });
  const base = `${safeName(artist)} - ${safeName(title)}`;
  const tmpFile = path.join(RECORD_DIR, `${base}.mp3`);

  grabState.current = { artist, title, pub: false };
  saveCatalog();
  await playTrackPage(page, entry.id, title);

  // Décalage Icecast : on commence la copie quand le début du titre arrive sur le flux
  await sleep(GRAB_OFFSET_MS);
  const proc = startRecording(tmpFile);

  let seen = false;
  let pub = false;
  let ended = false;
  let lastNotPlaying = 0;
  const started = Date.now();
  try {
    while (!grabState.stop) {
      let delay = 1500;
      const np = await readNowPlaying(page);
      const pos = await readPosition(page);
      const dur = parseTime(pos.duration);
      const cur = parseTime(pos.position);
      const remaining = dur != null && cur != null ? dur - cur : null;
      if (remaining != null && remaining < 3) delay = 500; // fin de titre : polling rapide

      if (np && np.title && isAdvertisement(np.title, np.artist)) {
        if (!pub) {
          pub = true;
          grabState.current.pub = true;
        }
      } else if (np && np.title && title && np.title.toLowerCase().includes(title.toLowerCase())) {
        seen = true;
        if (np.playing === false && Date.now() - lastNotPlaying > 5000) {
          // Lecture mise en pause pendant l'enregistrement : on relance
          lastNotPlaying = Date.now();
          await clickButton(page, PLAYPAUSE).catch(() => {});
        }
      } else if (seen && np && np.title && !isAdvertisement(np.title, np.artist)) {
        ended = true; // le titre suivant a commencé : fin du morceau
        break;
      }

      if (seen && dur != null && cur != null && dur > 0 && cur >= dur - 0.5) {
        ended = true; // dernier titre de la liste : Spotify s'arrête à la fin
        break;
      }
      if (!seen && Date.now() - started > 60000) {
        throw new Error("le titre n'a pas démarré");
      }
      await sleep(delay);
    }
    if (ended) await sleep(GRAB_OFFSET_MS); // laisse arriver la fin du titre sur le flux
  } finally {
    await stopRecording(proc);
  }

  if (proc.errText && !fs.existsSync(tmpFile)) throw new Error(`ffmpeg : ${proc.errText.trim()}`);

  if (!ended) {
    // Interrompu par un contrôle : fichier marqué incomplet, titre non enregistré
    renameIfExists(tmpFile, path.join(RECORD_DIR, `${base} (incomplet).mp3`));
    return "incomplet";
  }
  const finalName = pub ? `${base} (pub).mp3` : `${base}.mp3`;
  const finalPath = renameIfExists(tmpFile, path.join(RECORD_DIR, finalName));
  entry.grab = true;
  entry.fichier = path.basename(finalPath);
  entry.pub = pub;
  saveCatalog();
  try {
    await tagRecording(artist, title, finalPath, entry);
  } catch (e) {
    console.error(`[tags] ${artist} - ${title} : ${e.message}`);
  }
  return "ok";
}


// ================================================================
// TAGS : après chaque grab, recherche sur MusicBrainz et pochette (Cover Art Archive).
// Seuls les champs vides du fichier sont remplis. La pochette est enregistrée à côté du fichier.
// ================================================================
const COVERS_DIR = path.join(RECORD_DIR, "covers");
const MB_UA = "spotify-hub/1.0 (usage personnel)";

const normTxt = (str) =>
  String(str || "").toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "").replace(/[^a-z0-9]/g, "");

const luceneEsc = (str) => String(str).replace(/["\\]/g, "\\$&");

// File d'attente globale : MusicBrainz autorise 1 req/s PAR IP. Deux recherches
// en parallèle (2 clics, 2 UI) violaient la limite → 503 en cascade, même pour
// des requêtes différentes. Tous les appels mbJson passent l'un après l'autre.
let mbQueue = Promise.resolve();
function mbJson(url) {
  const run = () => mbJsonOnce(url);
  const p = mbQueue.then(run, run);
  mbQueue = p.then(() => {}, () => {});
  return p;
}

async function mbJsonOnce(url) {
  // 503 = « serveur occupé, réessayez » : on réessaie avec backoff (3 essais)
  let lastErr = null;
  for (let attempt = 1; attempt <= 3; attempt++) {
    await sleep(1100); // MusicBrainz : une requête par seconde maximum
    console.log(`[mb] tentative ${attempt}/3 : ${url}`);
    const r = await fetch(url, { headers: { "User-Agent": MB_UA, Accept: "application/json" } });
    if (r.ok) return r.json();
    lastErr = new Error(`MusicBrainz ${r.status}`);
    if (r.status !== 503) break; // 404/400… : erreur définitive, pas la peine de réessayer
    await sleep(4000 * attempt); // backoff : 4 s, 8 s (throttling IP)
  }
  console.error(`[mb] échec après 3 tentatives : ${url} (${lastErr.message})`);
  throw lastErr;
}

async function findMusicBrainz(artist, title) {
  const wantTitle = normTxt(title);
  const firstArtist = artist.split(/,| and | & /i)[0].trim();
  const candidates = [artist, firstArtist].filter((v, i, a) => v && a.indexOf(v) === i);
  for (const a of candidates) {
    const q = `recording:"${luceneEsc(title)}" AND artist:"${luceneEsc(a)}"`;
    const data = await mbJson(
      `https://musicbrainz.org/ws/2/recording/?query=${encodeURIComponent(q)}&fmt=json&limit=10`
    );
    const wantArtist = normTxt(a);
    const rec = (data.recordings || []).find(
      (r) =>
        (r.score || 0) >= 90 &&
        normTxt(r.title) === wantTitle &&
        (r["artist-credit"] || []).some((c) => {
          const n = normTxt(c.name);
          return n && wantArtist && (n.includes(wantArtist) || wantArtist.includes(n));
        })
    );
    if (!rec) continue;
    const releases = rec.releases || [];
    const release =
      releases.find((rl) => rl["release-group"]?.["primary-type"] === "Album") || releases[0] || null;
    console.log(
      `[mb] trouvé : ${artist} - ${title} → mbid=${rec.id} | album=${release ? release.title : "–"} | année=${release && release.date ? release.date.slice(0,4) : "–"}`
    );
    return {
      mbid: rec.id,
      title: rec.title,
      artist: (rec["artist-credit"] || []).map((c) => c.name).join(", "),
      album: release ? release.title : null,
      year: release && release.date ? release.date.slice(0, 4) : null,
      releaseId: release ? release.id : null,
    };
  }
  console.log(`[mb] non trouvé sur MusicBrainz : ${artist} - ${title}`);
  return null;
}

async function fetchCover(releaseId) {
  const r = await fetch(`https://coverartarchive.org/release/${releaseId}/front-500`, {
    headers: { "User-Agent": MB_UA },
  });
  if (!r.ok) return null;
  return Buffer.from(await r.arrayBuffer());
}

function probeJson(file, args) {
  return new Promise((resolve) => {
    const proc = spawn("ffprobe", ["-v", "error", ...args, "-of", "json", file], { stdio: ["ignore", "pipe", "ignore"] });
    let out = "";
    proc.stdout.on("data", (d) => (out += d));
    proc.on("close", () => {
      try {
        resolve(JSON.parse(out));
      } catch {
        resolve({});
      }
    });
    proc.on("error", () => resolve({}));
  });
}

async function readTags(file) {
  const data = await probeJson(file, ["-show_entries", "format_tags"]);
  const tags = {};
  for (const [k, v] of Object.entries((data.format && data.format.tags) || {})) tags[k.toLowerCase()] = v;
  return tags;
}

async function hasEmbeddedCover(file) {
  const data = await probeJson(file, ["-show_entries", "stream=codec_type"]);
  return (data.streams || []).some((st) => st.codec_type === "video");
}

// Écrit les tags et la pochette sans réencoder l'audio (fichier temporaire puis remplacement)
function writeTags(file, toSet, coverPath) {
  return new Promise((resolve, reject) => {
    const tmp = `${file}.tagging.tmp`;
    const args = ["-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-i", file];
    if (coverPath) args.push("-i", coverPath);
    args.push("-map", "0:a", "-map_metadata", "0");
    if (coverPath) {
      args.push("-map", "1:v", "-disposition:v", "attached_pic",
        "-metadata:s:v", "title=Cover", "-metadata:s:v", "comment=Cover (front)");
    }
    args.push("-c", "copy");
    for (const [k, v] of Object.entries(toSet)) args.push("-metadata", `${k}=${v}`);
    args.push("-id3v2_version", "3", "-f", "mp3", tmp);
    const proc = spawn("ffmpeg", args, { stdio: ["ignore", "ignore", "pipe"] });
    let err = "";
    proc.stderr.on("data", (d) => (err += d));
    proc.on("close", (code) => {
      if (code === 0 && fs.existsSync(tmp)) {
        fs.renameSync(tmp, file);
        resolve();
      } else {
        if (fs.existsSync(tmp)) fs.unlinkSync(tmp);
        reject(new Error(`ffmpeg tags : ${err.trim() || code}`));
      }
    });
  });
}

const taggingNow = new Set();

async function tagRecording(artist, title, file, entry) {
  console.log(`[tags] début : ${artist} - ${title} (fichier ${file})`);
  const existing = await readTags(file);
  // Si le fichier a déjà un titre et un artiste, on cherche avec ceux-là (plus fiables)
  const srcArtist = existing.artist || artist;
  const srcTitle = existing.title || title;
  let info = null;
  try {
    info = await findMusicBrainz(srcArtist, srcTitle);
  } catch (e) {
    // Erreur réseau / 503 : ne PAS marquer « introuvable » — à retenter plus tard
    console.error(`[tags] ${artist} - ${title} : ${e.message}`);
    entry.tags = { status: "erreur", message: e.message, cover: false, date: new Date().toISOString() };
    saveCatalog();
    return;
  }
  if (!info) {
    const tagged = !!(existing.title && existing.artist);
    entry.tags = {
      status: tagged ? "fichier-tagué" : "introuvable",
      album: existing.album || null,
      year: existing.date ? existing.date.slice(0, 4) : null,
      cover: false,
      date: new Date().toISOString(),
    };
    saveCatalog();
    return;
  }

  // Champs : seulement ceux qui sont vides dans le fichier
  const toSet = {};
  const wanted = { title: info.title, artist: info.artist, album: info.album, date: info.year };
  for (const [k, v] of Object.entries(wanted)) if (v && !existing[k]) toSet[k] = v;

  // Pochette : téléchargée une fois, puis embarquée si le fichier n'en a pas
  fs.mkdirSync(COVERS_DIR, { recursive: true });
  const coverFile = path.join(COVERS_DIR, `${path.basename(file)}.jpg`);
  if (!fs.existsSync(coverFile) && info.releaseId) {
    try {
      const buf = await fetchCover(info.releaseId);
      if (buf) fs.writeFileSync(coverFile, buf);
    } catch (e) {
      console.error(`[tags] pochette : ${e.message}`);
    }
  }
  const coverPath = fs.existsSync(coverFile) ? coverFile : null;
  const embedCover = coverPath && !(await hasEmbeddedCover(file));

  if (Object.keys(toSet).length || embedCover) {
    await writeTags(file, toSet, embedCover ? coverPath : null);
  }
  entry.tags = {
    status: "ok",
    mbid: info.mbid,
    album: info.album,
    year: info.year,
    cover: !!coverPath,
    date: new Date().toISOString(),
  };
  saveCatalog();
}

async function grabLoop() {
  while (!grabState.stop) {
    const next = chooseNext();
    if (!next) break;
    grabState.lastPickAt = Date.now();
    grabState.lastPickKey = `${next.artist}\u0000${next.title}`;
    try {
      const result = await grabOne(next.artist, next.title, next.entry);
      if (result === "incomplet") break;
    } catch (e) {
      grabState.error = `${next.artist} - ${next.title} : ${e.message}`;
      next.entry.coche = false; // on ne retente pas en boucle
      saveCatalog();
    }
  }
  grabState.running = false;
  grabState.stop = false;
  grabState.current = null;
}

// Volume de Spotify (Chromium du serveur) : réglé par un clic sur sa barre de volume.
// Ne sert qu'au démarrage d'un grab (le volume de Spotify ne suit pas le lecteur local).
async function setSpotifyVolume(target) {
  const page = await getSpotifyPage();
  const bar = await page.evaluate(() => {
    const b = document.querySelector('[data-testid="volume-bar"]');
    if (!b) return null;
    const r = b.getBoundingClientRect();
    return { x: r.left, y: r.top + r.height / 2, w: r.width };
  });
  if (!bar || !bar.w) throw new Error("barre de volume Spotify introuvable");
  await page.mouse.click(bar.x + bar.w * (target / 100), bar.y);
  await new Promise((r) => setTimeout(r, 300));
  const now = await page.evaluate(() => {
    const sl = document.querySelector('[data-testid="volume-bar"] [role="slider"]');
    return sl ? Number(sl.getAttribute("aria-valuenow")) : null;
  });
  console.log(`[volume Spotify] réglé à ${target}% (lu : ${now ?? "?"}%)`);
  return now;
}

function startGrab() {
  if (grabState.running) return;
  grabState.running = true;
  grabState.stop = false;
  grabState.error = null;
  grabPromise = setSpotifyVolume(80)
    .catch((e) => console.error("[volume Spotify]", e.message))
    .then(() => grabLoop());
}

async function stopGrab() {
  if (!grabState.running) return;
  grabState.stop = true;
  await grabPromise;
}

function grabStatus() {
  let remaining = 0;
  let unlinked = 0;
  for (const artist of Object.keys(catalog))
    for (const title of Object.keys(catalog[artist])) {
      const e = catalog[artist][title];
      if (e.coche && !e.grab) remaining++;
    }
  const next = chooseNext();
  return {
    running: grabState.running,
    current: grabState.current,
    remaining,
    unlinked,
    error: grabState.error,
    next: next ? { artist: next.artist, title: next.title } : null,
  };
}

// ================================================================
// ANALYSE QUALITÉ : niveau, écrêtage, parts de silence. Résultat stocké dans le catalogue.
// ================================================================
const analyzeState = { running: false, done: 0, total: 0, error: null };

function analyzeFile(file) {
  return new Promise((resolve, reject) => {
    const proc = spawn(
      "ffmpeg",
      ["-nostdin", "-hide_banner", "-nostats", "-i", file,
       "-af", "volumedetect,silencedetect=noise=-50dB:d=1", "-f", "null", "-"],
      { stdio: ["ignore", "ignore", "pipe"] }
    );
    let err = "";
    proc.stderr.on("data", (d) => (err += d));
    proc.on("error", reject);
    proc.on("close", () => {
      const num = (re) => {
        const m = re.exec(err);
        return m ? Number(m[1]) : null;
      };
      // « -inf » = silence total : on le ramène à -91 dB
      const level = (name) => {
        const m = new RegExp(name + ":\\s*(-?[\\d.]+|-inf) dB").exec(err);
        if (!m) return null;
        return m[1] === "-inf" ? -91 : Number(m[1]);
      };
      const max = level("max_volume");
      if (max === null) return reject(new Error("analyse impossible (fichier illisible ?)"));
      const mean = level("mean_volume") ?? -91;
      const h0 = num(/histogram_0db:\s*(\d+)/) || 0;
      const d = /Duration: (\d+):(\d+):([\d.]+)/.exec(err);
      const duration = d ? Number(d[1]) * 3600 + Number(d[2]) * 60 + Number(d[3]) : null;
      let silence = 0;
      const re = /silence_duration:\s*([\d.]+)/g;
      let m;
      while ((m = re.exec(err))) silence += Number(m[1]);
      const silencePct = duration ? Math.round((silence / duration) * 100) : null;

      let verdict = "OK";
      if (max >= -0.1 || h0 > 0) verdict = "SATURÉ";
      else if (mean < -60) verdict = "SILENCE";
      else if (silencePct !== null && silencePct > 25) verdict = "TROP DE BLANC";
      else if (max < -6) verdict = "FAIBLE";
      resolve({ mean, max, h0, silencePct, verdict, date: new Date().toISOString() });
    });
  });
}

async function runAnalysis() {
  analyzeState.running = true;
  analyzeState.done = 0;
  analyzeState.error = null;
  try {
    fs.mkdirSync(RECORD_DIR, { recursive: true });
    const files = fs.readdirSync(RECORD_DIR).filter((f) => AUDIO_RE.test(f));
    analyzeState.total = files.length;
    const byFile = new Map();
    for (const artist of Object.keys(catalog))
      for (const title of Object.keys(catalog[artist]))
        if (catalog[artist][title].fichier) byFile.set(catalog[artist][title].fichier, catalog[artist][title]);
    for (const f of files) {
      try {
        const result = await analyzeFile(path.join(RECORD_DIR, f));
        if (byFile.has(f)) byFile.get(f).analyse = result;
      } catch (e) {
        analyzeState.error = `${f} : ${e.message}`;
      }
      analyzeState.done++;
    }
    saveCatalog();
  } catch (e) {
    analyzeState.error = e.message;
  } finally {
    analyzeState.running = false;
  }
}

// ================================================================
// SYNCHRO : les MP3 déposés à la main dans recordings/ entrent dans le catalogue.
// Nom attendu : "Artiste - Titre.mp3" (suffixe " (pub)" accepté). Lancé au démarrage et à chaque lecture du catalogue.
// ================================================================
function syncRecordings() {
  if (!fs.existsSync(RECORD_DIR)) return false;
  const known = new Set();
  const index = new Map();
  for (const artist of Object.keys(catalog))
    for (const title of Object.keys(catalog[artist])) {
      const e = catalog[artist][title];
      if (e.fichier) known.add(e.fichier);
      index.set(`${safeName(artist)} - ${safeName(title)}`, { artist, title, entry: e });
    }

  let changed = false;
  for (const f of fs.readdirSync(RECORD_DIR)) {
    const m2 = /^(.*?)( \(pub\))?\.(mp3|m4a)$/i.exec(f);
    if (!m2 || known.has(f) || f.includes("(incomplet)")) continue;
    const pub = !!m2[2];
    const base = m2[1];
    const hit = index.get(base);
    if (hit) {
      if (hit.entry.fichier) continue; // déjà lié à un autre fichier
      Object.assign(hit.entry, { grab: true, fichier: f, pub });
      known.add(f);
      changed = true;
      console.log(`[catalogue] lié : ${f}`);
      continue;
    }
    const idx = base.indexOf(" - ");
    const artist = idx > 0 ? base.slice(0, idx) : "Inconnu";
    const title = idx > 0 ? base.slice(idx + 3) : base;
    const mtime = new Date(fs.statSync(path.join(RECORD_DIR, f)).mtimeMs).toISOString();
    if (!Object.hasOwn(catalog, artist)) catalog[artist] = {};
    if (!Object.hasOwn(catalog[artist], title)) {
      catalog[artist][title] = { id: null, vu: mtime, coche: false, grab: true, fichier: f, pub };
      known.add(f);
      changed = true;
      console.log(`[catalogue] ajouté : ${artist} - ${title}`);
    }
  }
  return changed;
}

// ================================================================
// CONTRÔLE : les MP3 illisibles sont déplacés dans recordings/badformat/ et retirés du catalogue.
// Seuls les fichiers nouveaux ou modifiés sont contrôlés (pas de re-contrôle à chaque chargement).
// ================================================================
const BAD_DIR = path.join(RECORD_DIR, "badformat");
const checkedFiles = new Map(); // nom -> clé (taille + date) du dernier contrôle
let checkRunning = null;

async function isReadableMp3(file) {
  const data = await probeJson(file, ["-show_entries", "format=duration:stream=codec_type"]);
  const hasAudio = (data.streams || []).some((st) => st.codec_type === "audio");
  const duration = Number(data.format && data.format.duration);
  return hasAudio && duration > 0;
}

function quarantine(name) {
  fs.mkdirSync(BAD_DIR, { recursive: true });
  let target = path.join(BAD_DIR, name);
  if (fs.existsSync(target)) target = path.join(BAD_DIR, `${Date.now()}-${name}`);
  fs.renameSync(path.join(RECORD_DIR, name), target);
  const cover = path.join(COVERS_DIR, `${name}.jpg`);
  if (fs.existsSync(cover)) fs.unlinkSync(cover);
}

// Retire la référence à un fichier du catalogue (supprime les titres entrés seulement par le fichier)
function detachFile(name) {
  let changed = false;
  for (const artist of Object.keys(catalog))
    for (const title of Object.keys(catalog[artist])) {
      const e = catalog[artist][title];
      if (e.fichier !== name) continue;
      changed = true;
      if (!e.id && !e.coche) {
        delete catalog[artist][title];
      } else {
        Object.assign(e, { grab: false, fichier: null, pub: false });
        delete e.analyse;
        delete e.tags;
      }
    }
  for (const artist of Object.keys(catalog))
    if (Object.keys(catalog[artist]).length === 0) delete catalog[artist];
  return changed;
}

async function checkRecordings() {
  if (!fs.existsSync(RECORD_DIR)) return false;
  let changed = false;
  const recording = grabState.running && grabState.current
    ? `${safeName(grabState.current.artist)} - ${safeName(grabState.current.title)}`
    : null;
  for (const name of fs.readdirSync(RECORD_DIR)) {
    if (!AUDIO_RE.test(name) || name.includes("(incomplet)")) continue;
    const file = path.join(RECORD_DIR, name);
    const st = fs.statSync(file);
    if (recording && name.startsWith(recording)) continue; // enregistrement en cours
    if (Date.now() - st.mtimeMs < 30000) continue;        // fichier encore en écriture
    const key = `${st.size}-${st.mtimeMs}`;
    if (checkedFiles.get(name) === key) continue;
    if (await isReadableMp3(file)) {
      checkedFiles.set(name, key);
      continue;
    }
    console.log(`[contrôle] illisible : ${name} → badformat/`);
    if (detachFile(name)) changed = true;
    quarantine(name);
    checkedFiles.delete(name);
    changed = true;
  }
  return changed;
}

function runChecks() {
  if (!checkRunning) {
    checkRunning = checkRecordings()
      .catch((e) => {
        console.error("[contrôle]", e.message);
        return false;
      })
      .finally(() => (checkRunning = null));
  }
  return checkRunning;
}

async function refresh() {
  if (busy) return;
  busy = true;
  try {
    const page = await getSpotifyPage();
    const np = await readNowPlaying(page);
    // « Show more » / « See more » → affiche plus de titres dans la liste
    await expandTracklist(page);
    const tracks = await readTracklist(page);
    try {
      observeCatalog(np, tracks);
    } catch (e) {
      console.error("[catalogue]", e.message);
    }
    // Playlist ouverte : on mémorise ses titres dans playlists.json
    try {
      const pageUrl = page.url();
      if (playlistIdentity(pageUrl)) {
        const info = (await readPlaylistInfo(page)) || {};
        if (!info.name) info.name = await readPageTitle(page);
        observePlaylist(pageUrl, info, tracks, np.artist);
      }
    } catch (e) {
      console.error("[playlists]", e.message);
    }
    state = { ...np, tracks, error: null, updated: new Date().toISOString() };
  } catch (e) {
    state = { ...state, error: e.message };
  } finally {
    busy = false;
  }
}

// ================================================================
// RECHERCHE SPOTIFY
// Utilise la recherche de Spotify elle-même : la page ouverte dans Chromium
// navigue vers /search/<requête>/tracks, puis on lit les résultats.
// ================================================================
async function searchInner(query) {
  busy = true; // suspend le rafraîchissement pendant la navigation
  try {
    const page = await getSpotifyPage();
    const url = `${SPOTIFY}search/${encodeURIComponent(query)}/tracks`;
    await page.goto(url, { waitUntil: "domcontentloaded" });

    // Attendre que les lignes de résultats apparaissent (jusqu'à 20 s)
    const deadline = Date.now() + 20000;
    for (;;) {
      const n = await page.evaluate(
        () => document.querySelectorAll('[data-testid="tracklist-row"]').length
      );
      if (n > 0 || Date.now() > deadline) break;
      await sleep(500);
    }

    // « Show more » / « See more » → plus de résultats affichés
    await expandTracklist(page);

    const results = await page.evaluate(() =>
      Array.from(document.querySelectorAll('[data-testid="tracklist-row"]'))
        .slice(0, 30)
        .map((row) => ({
          title: row.querySelector('a[href*="/track/"]')?.textContent?.trim() || "",
          artist: Array.from(row.querySelectorAll('a[href*="/artist/"]'))
            .map((a) => a.textContent.trim())
            .join(", "),
          href: row.querySelector('a[href*="/track/"]')?.href || null,
        }))
        .filter((t) => t.title && t.href)
    );
    return results;
  } finally {
    busy = false;
  }
}

// Recherches sérialisées (une seule à la fois)
function doSearch(query) {
  const run = searchLock.then(() => searchInner(query));
  searchLock = run.catch(() => {});
  return run;
}

// ================================================================
// BIBLIOTHÈQUE (artistes + playlists) — lecture Spotify + cache JSON
// Le panneau « Your Library » n'est pas toujours ouvert : on mémorise
// donc tout dans spotify-library-cache.json (fusion, jamais de perte).
// ================================================================
const LIBRARY_CACHE_FILE = path.join(__dirname, "spotify-library-cache.json");
let library = { updated: null, artists: [], playlists: [] };
let libraryBusy = false;

function loadLibraryCache() {
  try {
    const d = JSON.parse(fs.readFileSync(LIBRARY_CACHE_FILE, "utf8"));
    if (d && Array.isArray(d.artists)) library = d;
  } catch {}
}
function saveLibraryCache() {
  try {
    fs.writeFileSync(LIBRARY_CACHE_FILE, JSON.stringify(library, null, 2));
  } catch (e) {
    console.error("[spotify-hub] Écriture cache bibliothèque :", e.message);
  }
}
loadLibraryCache();

async function refreshLibrary() {
  if (libraryBusy) return library;
  libraryBusy = true;
  try {
    const page = await getSpotifyPage();

    // Le panneau « Your Library » est-il déjà ouvert ?
    const wasOpen = await page.evaluate(() =>
      !!Array.from(document.querySelectorAll('button')).find(
        (b) => b.getAttribute("aria-label") === "Minimize Your Library"
      )
    );

    // Ouvrir le panneau si besoin
    if (!wasOpen) {
      await page.evaluate(() => {
        const btn = Array.from(document.querySelectorAll("button")).find(
          (b) => b.getAttribute("aria-label") === "Expand Your Library"
        );
        if (btn) btn.click();
      });
      await sleep(2500);
    }

    // Scroller le panneau pour charger toutes les cartes
    for (let i = 0; i < 20; i++) {
      await page.evaluate(() => {
        const host = Array.from(document.querySelectorAll("div"))
          .filter(
            (d) =>
              d.scrollHeight > d.clientHeight + 50 && d.clientHeight > 300
          )
          .sort((a, b) => b.clientHeight - a.clientHeight)[0];
        if (host) host.scrollTop = host.scrollHeight;
      });
      await sleep(400);
    }

    // Collecter : cartes du panneau + éléments de la sidebar (filet de sécurité)
    const items = await page.evaluate(() => {
      const seen = new Map();
      const add = (href, name, subtitle, img) => {
        if (!href || !name || seen.has(href)) return;
        seen.set(href, {
          type: href.startsWith("/artist/") ? "artist" : "playlist",
          name: name.trim(),
          subtitle: (subtitle || "").trim(),
          href: new URL(href, location.origin).href,
          img: img || null,
        });
      };
      // Panneau « Your Library » : cartes avec lien artist/playlist
      Array.from(document.querySelectorAll('[data-encore-id="card"]')).forEach(
        (c) => {
          const a = c.querySelector(
            'a[href*="/artist/"], a[href*="/playlist/"]'
          );
          if (!a) return;
          const img = c.querySelector("img");
          const sub = c.querySelector('[data-encore-id="cardSubtitle"]');
          add(
            a.getAttribute("href"),
            a.textContent,
            sub ? sub.textContent : "",
            img ? img.src : null
          );
        }
      );
      // Sidebar : éléments de librairie visibles
      Array.from(
        document.querySelectorAll('a[href*="/artist/"], a[href*="/playlist/"]')
      )
        .filter((a) => a.getBoundingClientRect().left < 320)
        .forEach((a) => {
          const card = a.closest('[data-encore-id="card"]') || a;
          const img = card.querySelector("img");
          const sub = card.querySelector('[data-encore-id="cardSubtitle"]');
          add(
            a.getAttribute("href"),
            a.textContent,
            sub ? sub.textContent : "",
            img ? img.src : null
          );
        });
      return Array.from(seen.values());
    });

    // Refermer le panneau s'il était fermé au départ
    if (!wasOpen) {
      await page.evaluate(() => {
        const btn = Array.from(document.querySelectorAll("button")).find(
          (b) => b.getAttribute("aria-label") === "Minimize Your Library"
        );
        if (btn) btn.click();
      });
    }

    // Fusion avec le cache existant (union par href, jamais de perte)
    const byHref = new Map();
    [...library.artists, ...library.playlists].forEach((i) =>
      byHref.set(i.href, i)
    );
    // une image absente lors de cette lecture ne remplace pas celle déjà connue
    items.forEach((i) => {
      const prev = byHref.get(i.href);
      byHref.set(i.href, { ...i, img: i.img || (prev && prev.img) || null });
    });
    const all = Array.from(byHref.values());
    library = {
      updated: new Date().toISOString(),
      artists: all.filter((i) => i.type === "artist"),
      playlists: all.filter((i) => i.type === "playlist"),
    };
    saveLibraryCache();
    return library;
  } finally {
    libraryBusy = false;
  }
}

// ================================================================
// CONTRÔLES
// ================================================================

// Bouton de la barre de lecture du bas (évite les boutons de l'en-tête de page).
const PLAYPAUSE = '[data-testid="now-playing-bar"] [data-testid="control-button-playpause"]';
const PLAYPAUSE_ANY = '[data-testid="control-button-playpause"]';

async function isPlaying(page) {
  return page.evaluate((sel) => {
    const btn = document.querySelector(sel) || document.querySelector('[data-testid="control-button-playpause"]');
    return btn ? btn.getAttribute("aria-label") === "Pause" : false;
  }, PLAYPAUSE);
}

// Clic sur un bouton de la barre de lecture (clic in-page : rapide et fiable).
async function clickButton(page, selector) {
  const clicked = await page
    .evaluate((sel) => {
      const btn =
        document.querySelector(sel) ||
        document.querySelector('[data-testid="control-button-playpause"]');
      if (!btn) return false;
      btn.click();
      return true;
    }, selector)
    .catch(() => false);
  if (!clicked) {
    throw new Error(`Bouton introuvable (${selector}) : ouvre Spotify dans Chromium`);
  }
}

// Bouton Play de l'en-tête de la page (playlist, album...), hors des lignes de la liste.
async function clickHeaderPlay(page) {
  const handle = await page.evaluateHandle(() => {
    return Array.from(document.querySelectorAll('[data-testid="play-button"]'))
      .find((el) => !el.closest('[data-testid="tracklist-row"]')) || null;
  });
  const el = handle.asElement();
  if (!el) throw new Error("Bouton Play de la page introuvable");
  await el.click();
}

// Lit le titre en cours de lecture + état dans la barre du bas.
async function readPlaying(page) {
  return page
    .evaluate(() => {
      const npw = document.querySelector('[data-testid="now-playing-widget-v2"]');
      const controlBtn = document.querySelector('[data-testid="control-button-playpause"]');
      return {
        title: npw ? npw.textContent.trim().slice(0, 150) : null,
        playing: controlBtn ? controlBtn.getAttribute("aria-label") === "Pause" : false,
      };
    })
    .catch(() => null);
}

// Ouvre la page d'un titre et lance sa lecture.
// Logique :
//   1. Navigation vers la page du titre. Spotify l'autoplay souvent tout seul.
//   2. Si le titre attendu joue déjà → rien à faire.
//   3. Sinon clic sur le bouton vert de la barre d'action du contenu
//      (main [data-testid="action-bar-row"]) — JAMAIS les boutons des cartes
//      d'albums/artistes similaires qui lancent un autre titre.
//   4. Vérification finale : le titre en lecture doit contenir le titre attendu.
async function playTrackPage(page, href, expectedTitle) {
  const clean = (u) => u.split("?")[0];
  if (clean(page.url()) !== clean(href)) {
    await page.goto(href, { waitUntil: "domcontentloaded" });
  }

  const match = (t) =>
    !expectedTitle || (t && t.toLowerCase().includes(expectedTitle.toLowerCase()));

  const deadline = Date.now() + 20000;
  while (Date.now() < deadline) {
    // Le titre attendu joue-t-il déjà (autoplay) ?
    const np = await readPlaying(page);
    if (np && np.playing && match(np.title)) {
      return { how: "autoplay" }; // déjà en lecture, ne surtout pas re-cliquer (sinon pause !)
    }

    const r = await page
      .evaluate(() => {
        const btn = document.querySelector(
          'main [data-testid="action-bar-row"] button[data-testid="play-button"]'
        );
        if (!btn || btn.offsetParent === null) return "wait";
        const label = btn.getAttribute("aria-label") || "";
        if (/^pause/i.test(label)) return "page-playing"; // cette page est déjà en lecture
        btn.click();
        return "clicked";
      })
      .catch(() => "wait"); // frame en cours de navigation → on réessaie

    if (r === "page-playing") {
      // La page affiche Pause : le titre de la page joue déjà… ou le widget
      // est encore en cours de rendu. On re-vérifie ; si ça ne matche pas
      // encore, on CONTINUE la boucle (pas d'échec prématuré) sans cliquer
      // (cliquer « Pause » couperait la lecture en cours).
      const np2 = await readPlaying(page);
      if (np2 && np2.playing && match(np2.title)) return { how: "already-playing" };
      await sleep(800);
      continue;
    }
    if (r === "clicked") {
      await sleep(2500);
      const np2 = await readPlaying(page);
      if (match(np2 ? np2.title : null)) return { how: "clicked" };
      throw new Error(
        `Mauvais titre lancé : « ${np2 ? np2.title : "?"} » au lieu de « ${expectedTitle} »`
      );
    }
    await sleep(600);
  }
  throw new Error("Impossible de lancer le titre (délai dépassé)");
}

// Navigation SANS couper la musique : on clique un VRAI lien rendu par Spotify
// (le routeur SPA intercepte le clic → pas de rechargement → la lecture continue).
// Si le lien n'est pas encore dans le DOM, on ouvre le panneau « Your Library »
// et on scrolle pour charger tous les liens. En dernier recours : rechargement
// complet, puis reprise automatique de la lecture si elle était active.
async function gotoSpa(page, href) {
  const path = new URL(href).pathname;
  const dbg = (m) => console.error(`[spotify-hub] gotoSpa ${path} : ${m}`);

  const findAndClick = () =>
    page
      .evaluate((p) => {
        const a = document.querySelector(`a[href="${p}"]`);
        if (!a) return false;
        a.click();
        return true;
      }, path)
      .catch(() => false);

  // 1. lien déjà présent dans la page ?
  if (await findAndClick()) {
    dbg("clic SPA direct (lien déjà présent)");
    return { how: "spa" };
  }

  // 2. ouvrir le panneau bibliothèque. La sidebar a 3 états, chacun son bouton :
  //    rail (icônes)   → « Open Your Library »   → élargit la sidebar
  //    sidebar élargie → « Expand Your Library » → ouvre le panneau (grille)
  //    panneau ouvert  → « Minimize Your Library »
  const clickLabel = (label) =>
    page
      .evaluate((l) => {
        const b = Array.from(document.querySelectorAll("button")).find(
          (x) => x.getAttribute("aria-label") === l
        );
        if (!b) return false;
        b.click();
        return true;
      }, label)
      .catch(() => false);

  let panelOpen = await page.evaluate(() =>
    !!Array.from(document.querySelectorAll("button")).find(
      (b) => b.getAttribute("aria-label") === "Minimize Your Library"
    )
  );
  if (!panelOpen) {
    if (!(await clickLabel("Expand Your Library"))) {
      // sidebar en mode rail → l'élargir d'abord, puis ouvrir le panneau
      const rail = await clickLabel("Open Your Library");
      dbg(rail ? "sidebar rail → élargie" : "bouton d'ouverture introuvable");
      if (rail) {
        await sleep(1200);
        await clickLabel("Expand Your Library");
      }
    } else {
      dbg("panneau ouvert (Expand Your Library)");
    }
    await sleep(2500);
  } else {
    dbg("panneau déjà ouvert");
  }

  // 3. la liste est virtualisée : les éléments hors écran ne sont pas dans le
  // DOM. On scroller PROGRESSIVEMENT jusqu'à trouver le lien.
  for (let i = 0; i < 20; i++) {
    await page
      .evaluate(() => {
        const hosts = Array.from(document.querySelectorAll("div"))
          .filter(
            (d) => d.scrollHeight > d.clientHeight + 50 && d.clientHeight > 100
          )
          .sort(
            (a, b) =>
              a.getBoundingClientRect().left - b.getBoundingClientRect().left
          )
          .slice(0, 3); // sidebar, panneau, contenu
        hosts.forEach((h) => {
          h.scrollTop = Math.min(
            h.scrollTop + Math.floor(h.clientHeight * 0.9),
            h.scrollHeight
          );
        });
      })
      .catch(() => {});
    if (await findAndClick()) {
      dbg(`lien trouvé à l'itération ${i} → clic SPA depuis le panneau`);
      return { how: "spa-library" };
    }
    await sleep(400);
  }
  dbg("lien introuvable après 20 itérations → fallback rechargement");
  return null; // introuvable
}

async function action(name, params) {
  const page = await getSpotifyPage();
  switch (name) {
    case "playpause":
      return clickButton(page, PLAYPAUSE);
    case "next":
      return clickButton(page, '[data-testid="control-button-skip-forward"]');
    case "prev":
      return clickButton(page, '[data-testid="control-button-skip-back"]');
    case "play": {
      const i = Number(params.get("i"));
      const rows = await page.$$('[data-testid="tracklist-row"]');
      if (!Number.isInteger(i) || i < 0 || i >= rows.length) throw new Error("Titre introuvable dans la liste");
      const rowInfo = await rows[i].evaluate((row) => ({
        href: row.querySelector('a[href*="/track/"]')?.href || null,
        title: row.querySelector('a[href*="/track/"]')?.textContent?.trim() || null,
      }));
      if (rowInfo.href) {
        await playTrackPage(page, rowInfo.href, rowInfo.title);
      } else {
        await rows[i].click({ clickCount: 2 });
        await sleep(1500);
        if (!(await isPlaying(page))) await clickHeaderPlay(page);
      }
      return;
    }
    case "play-href": {
      const href = params.get("href");
      if (!href || !/^https:\/\/open\.spotify\.com\/track\//.test(href)) {
        throw new Error("Lien de titre invalide");
      }
      const title = params.get("title") || null;
      await playTrackPage(page, href, title);
      return;
    }
    case "goto": {
      // Ouvre un artiste ou une playlist dans la fenêtre Spotify,
      // SANS arrêter la lecture en cours si possible (navigation SPA).
      const href = params.get("href");
      if (
        !href ||
        !/^https:\/\/open\.spotify\.com\/(artist|playlist)\//.test(href)
      ) {
        throw new Error("Lien invalide (artiste ou playlist uniquement)");
      }
      const wasPlaying = await isPlaying(page);

      const spa = await gotoSpa(page, href);
      if (spa) {
        await sleep(1500);
        // refermer le panneau bibliothèque s'il est resté ouvert par-dessus
        // la page (clic interne : la lecture continue)
        await page
          .evaluate(() => {
            const b = Array.from(document.querySelectorAll("button")).find(
              (x) => x.getAttribute("aria-label") === "Minimize Your Library"
            );
            if (b) b.click();
          })
          .catch(() => {});
        await sleep(1000);
        await expandTracklist(page);
        return;
      }

      // Fallback : rechargement complet (la lecture s'arrête) puis reprise
      await page.goto(href, { waitUntil: "domcontentloaded" });
      await sleep(2500);
      if (wasPlaying) {
        // reprend le titre qui jouait (la file est conservée par Spotify)
        await page
          .evaluate(() => {
            const btn = document.querySelector(
              '[data-testid="control-button-playpause"]'
            );
            if (btn && btn.getAttribute("aria-label") === "Play") btn.click();
          })
          .catch(() => {});
      }
      await expandTracklist(page);
      return;
    }
    default:
      throw new Error("Action inconnue");
  }
}

function send(res, code, type, body) {
  res.writeHead(code, { "Content-Type": type, "Cache-Control": "no-store" });
  res.end(body);
}

// ================================================================
// NOTATION DES TITRES : vote (heart / bof / ban) et compteurs démarré / terminé
// Fichier ratings.json (même dossier que le catalogue) :
//   { "<artiste>\u0000<titre>": { vote: "heart" | "bof" | "ban" | null, started: n, finished: n } }
// ================================================================
const RATINGS_FILE = process.env.RATINGS_FILE || path.join(CATALOG_DIR, "ratings.json");
let ratings = {};
try {
  const d = JSON.parse(fs.readFileSync(RATINGS_FILE, "utf8"));
  if (d && typeof d === "object" && !Array.isArray(d)) ratings = d;
} catch {
  ratings = {};
}
let ratingsVersion = 0;
function saveRatings() {
  fs.mkdirSync(path.dirname(RATINGS_FILE), { recursive: true });
  const tmp = RATINGS_FILE + ".tmp";
  fs.writeFileSync(tmp, JSON.stringify(ratings, null, 2));
  fs.renameSync(tmp, RATINGS_FILE);
  ratingsVersion++;
}
function ratingEntry(artist, title) {
  const k = blKey(artist, title);
  if (!ratings[k]) ratings[k] = { vote: null, started: 0, finished: 0 };
  return ratings[k];
}

const server = http.createServer(async (req, res) => {
  const url = new URL(req.url, "http://localhost");

  if (req.method === "GET" && url.pathname === "/favicon.ico") {
    const svg =
      '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16"><text y="13" font-size="13">\u{1F3BC}</text></svg>';
    return send(res, 200, "image/svg+xml", svg);
  }
  if (req.method === "GET" && (url.pathname === "/" || url.pathname === "/index.html")) {
    return send(res, 200, "text/html; charset=utf-8", loadHtml());
  }
  if (req.method === "GET" && url.pathname === "/api/state") {
    const { updated, ...rest } = state;
    const body = JSON.stringify(rest);
    const etag = '"' + require("crypto").createHash("sha1").update(body).digest("hex") + '"';
    if (req.headers["if-none-match"] === etag) {
      res.writeHead(304, { ETag: etag, "Cache-Control": "no-cache" });
      return res.end();
    }
    res.writeHead(200, { "Content-Type": "application/json", ETag: etag, "Cache-Control": "no-cache" });
    return res.end(body);
  }
  if (req.method === "GET" && url.pathname === "/api/library") {
    return send(res, 200, "application/json", JSON.stringify({ ok: true, ...library }));
  }
  if ((req.method === "GET" || req.method === "POST") && url.pathname === "/api/library/refresh") {
    try {
      const lib = await refreshLibrary();
      return send(res, 200, "application/json", JSON.stringify({ ok: true, ...lib }));
    } catch (e) {
      // Le panneau peut être absent → on sert le cache
      return send(
        res,
        200,
        "application/json",
        JSON.stringify({ ok: false, error: e.message, ...library })
      );
    }
  }
  if ((req.method === "GET" || req.method === "POST") && url.pathname === "/api/search") {
    const q = (url.searchParams.get("q") || "").trim();
    if (!q) {
      return send(res, 400, "application/json", JSON.stringify({ ok: false, error: "Requête vide" }));
    }
    try {
      const results = await doSearch(q);
      await refresh();
      return send(res, 200, "application/json", JSON.stringify({ ok: true, query: q, results }));
    } catch (e) {
      return send(res, 500, "application/json", JSON.stringify({ ok: false, error: e.message }));
    }
  }
  if (req.method === "GET" && url.pathname === "/api/ratings") {
    return send(res, 200, "application/json", JSON.stringify({ ok: true, ratings }));
  }
  if (req.method === "POST" && url.pathname === "/api/rating/vote") {
    const artist = url.searchParams.get("artist");
    const title = url.searchParams.get("title");
    const vote = url.searchParams.get("vote") || "";
    if (!artist || !title || !["heart", "bof", "ban", ""].includes(vote)) {
      return send(res, 400, "application/json", JSON.stringify({ ok: false, error: "paramètres invalides" }));
    }
    const e = ratingEntry(artist, title);
    e.vote = vote || null;
    saveRatings();
    return send(res, 200, "application/json", JSON.stringify({ ok: true, entry: e }));
  }
  if (req.method === "POST" && url.pathname === "/api/rating/event") {
    const artist = url.searchParams.get("artist");
    const title = url.searchParams.get("title");
    const type = url.searchParams.get("type");
    if (!artist || !title || !["started", "finished"].includes(type)) {
      return send(res, 400, "application/json", JSON.stringify({ ok: false, error: "paramètres invalides" }));
    }
    const e = ratingEntry(artist, title);
    e[type] += 1;
    saveRatings();
    return send(res, 200, "application/json", JSON.stringify({ ok: true, entry: e }));
  }
  if (req.method === "GET" && url.pathname === "/api/catalog/version") {
    return send(res, 200, "application/json", JSON.stringify({
      ok: true,
      catalog: catalogVersion,
      playlists: playlistsVersion,
      ratings: ratingsVersion,
      grab: grabStatus(),
      analysis: analyzeState,
    }));
  }
  if (req.method === "GET" && url.pathname === "/api/playlists") {
    return send(res, 200, "application/json", JSON.stringify({ ok: true, playlists: Object.values(playlists) }));
  }
  if (req.method === "GET" && url.pathname === "/api/catalog") {
    if (syncRecordings()) saveCatalog();
    return send(res, 200, "application/json", JSON.stringify({ ok: true, catalog, grab: grabStatus(), analysis: analyzeState }));
  }
  if (req.method === "GET" && url.pathname.startsWith("/covers/")) {
    const name = path.basename(decodeURIComponent(url.pathname.slice("/covers/".length)));
    const file = path.join(COVERS_DIR, name);
    if (!name.endsWith(".jpg")) return send(res, 404, "text/plain", "Introuvable");
    // Pochette absente du cache : on la prend dans le fichier MP3 (tag embarqué)
    if (!fs.existsSync(file)) {
      const src = path.join(RECORD_DIR, name.slice(0, -4));
      if (fs.existsSync(src)) {
        fs.mkdirSync(COVERS_DIR, { recursive: true });
        await new Promise((resolve) => {
          const proc = spawn("ffmpeg", ["-nostdin", "-loglevel", "error", "-y", "-i", src,
            "-map", "0:v:0", "-frames:v", "1", "-c:v", "mjpeg", "-q:v", "3", "-f", "image2", file],
            { stdio: "ignore" });
          proc.on("close", () => resolve());
          proc.on("error", () => resolve());
        });
        if (fs.existsSync(file) && fs.statSync(file).size === 0) fs.unlinkSync(file);
      }
    }
    if (!fs.existsSync(file)) return send(res, 404, "text/plain", "Introuvable");
    res.writeHead(200, { "Content-Type": "image/jpeg", "Cache-Control": "no-cache" });
    return fs.createReadStream(file).pipe(res);
  }
  if (req.method === "GET" && url.pathname.startsWith("/recordings/")) {
    const name = path.basename(decodeURIComponent(url.pathname.slice("/recordings/".length)));
    const file = path.join(RECORD_DIR, name);
    if (!AUDIO_RE.test(name) || !fs.existsSync(file)) return send(res, 404, "text/plain", "Introuvable");
    // Support des requêtes « Range » : indispensable pour avancer / reculer dans le lecteur
    const size = fs.statSync(file).size;
    const range = req.headers.range;
    const mime = name.toLowerCase().endsWith(".m4a") ? "audio/mp4" : "audio/mpeg";
    const base = { "Content-Type": mime, "Accept-Ranges": "bytes", "Cache-Control": "no-store" };
    const m = range && /^bytes=(\d*)-(\d*)$/.exec(range);
    if (m && (m[1] !== "" || m[2] !== "")) {
      let start;
      let end;
      if (m[1] === "") {
        // bytes=-N : les N derniers octets
        start = Math.max(0, size - Number(m[2]));
        end = size - 1;
      } else {
        start = Number(m[1]);
        end = m[2] === "" ? size - 1 : Math.min(Number(m[2]), size - 1);
      }
      if (start > end || start >= size) {
        res.writeHead(416, { "Content-Range": `bytes */${size}` });
        return res.end();
      }
      res.writeHead(206, {
        ...base,
        "Content-Range": `bytes ${start}-${end}/${size}`,
        "Content-Length": end - start + 1,
      });
      return fs.createReadStream(file, { start, end }).pipe(res);
    }
    res.writeHead(200, { ...base, "Content-Length": size });
    return fs.createReadStream(file).pipe(res);
  }
  if (req.method === "POST" && url.pathname === "/api/analyze") {
    if (!analyzeState.running) runAnalysis();
    return send(res, 200, "application/json", JSON.stringify({ ok: true, analysis: analyzeState }));
  }
  if (req.method === "POST" && url.pathname === "/api/grab/start") {
    startGrab();
    return send(res, 200, "application/json", JSON.stringify({ ok: true, grab: grabStatus() }));
  }
  if (req.method === "POST" && url.pathname === "/api/grab/stop") {
    await stopGrab();
    return send(res, 200, "application/json", JSON.stringify({ ok: true, grab: grabStatus() }));
  }
  if (req.method === "POST" && url.pathname === "/api/catalog/check") {
    const entry = catalogEntry(url.searchParams.get("artist"), url.searchParams.get("title"));
    if (!entry) return send(res, 404, "application/json", JSON.stringify({ ok: false, error: "Titre inconnu" }));
    const value = url.searchParams.get("value") === "1";
    if (!value) clearRecording(entry); // décocher un titre grabbé efface son enregistrement
    entry.coche = value;
    entry.cocheAt = value ? Date.now() : 0;
    saveCatalog();
    return send(res, 200, "application/json", JSON.stringify({ ok: true }));
  }
  // Tags absents : recherche MusicBrainz à la demande (lecteur)
  if (req.method === "POST" && url.pathname === "/api/tags") {
    const artist = url.searchParams.get("artist");
    const title = url.searchParams.get("title");
    const entry = catalogEntry(artist, title);
    if (!entry || !entry.fichier) return send(res, 404, "application/json", JSON.stringify({ ok: false, error: "Enregistrement inconnu" }));
    const key = `${artist}\u0000${title}`;
    if (taggingNow.has(key)) return send(res, 200, "application/json", JSON.stringify({ ok: true, busy: true }));
    const file = path.join(RECORD_DIR, path.basename(entry.fichier));
    if (!fs.existsSync(file)) return send(res, 404, "application/json", JSON.stringify({ ok: false, error: "Fichier absent" }));
    taggingNow.add(key);
    console.log(`[api/tags] requête : ${artist} - ${title}`);
    try {
      await tagRecording(artist, title, file, entry);
      console.log(`[api/tags] terminé : ${artist} - ${title} → ${entry.tags.status}`);
      return send(res, 200, "application/json", JSON.stringify({ ok: true, tags: entry.tags }));
    } catch (e) {
      console.error(`[api/tags] erreur : ${artist} - ${title} : ${e.message}`);
      return send(res, 500, "application/json", JSON.stringify({ ok: false, error: e.message }));
    } finally {
      taggingNow.delete(key);
    }
  }
  if (req.method === "POST" && url.pathname === "/api/catalog/touch") {
    const entry = catalogEntry(url.searchParams.get("artist"), url.searchParams.get("title"));
    if (!entry) return send(res, 404, "application/json", JSON.stringify({ ok: false, error: "Titre inconnu" }));
    if (!entry.grab) {
      entry.coche = true;
      entry.cocheAt = Date.now(); // devient le prochain titre à grabber (flèche rouge)
      saveCatalog();
    }
    return send(res, 200, "application/json", JSON.stringify({ ok: true }));
  }
  if (req.method === "POST" && url.pathname === "/api/catalog/check-artist") {
    const artist = url.searchParams.get("artist");
    if (!Object.hasOwn(catalog, artist)) {
      return send(res, 404, "application/json", JSON.stringify({ ok: false, error: "Artiste inconnu" }));
    }
    const value = url.searchParams.get("value") === "1";
    // Le groupe n'agit que sur les titres non grabbés : il ne supprime jamais un enregistrement
    for (const entry of Object.values(catalog[artist])) {
      if (entry.grab) continue;
      entry.coche = value;
      entry.cocheAt = value ? Date.now() : 0;
    }
    saveCatalog();
    return send(res, 200, "application/json", JSON.stringify({ ok: true }));
  }
  if (req.method === "POST" && url.pathname === "/api/catalog/delete") {
    const artist = url.searchParams.get("artist");
    const title = url.searchParams.get("title");
    const entry = catalogEntry(artist, title);
    if (!entry) {
      return send(res, 404, "application/json", JSON.stringify({ ok: false, error: "Titre inconnu" }));
    }
    if (entry.fichier) {
      const file = path.join(RECORD_DIR, path.basename(entry.fichier));
      if (fs.existsSync(file)) fs.unlinkSync(file);
      const cover = path.join(COVERS_DIR, `${entry.fichier}.jpg`);
      if (fs.existsSync(cover)) fs.unlinkSync(cover);
    }
    delete catalog[artist][title];
    if (Object.keys(catalog[artist]).length === 0) delete catalog[artist];
    saveCatalog();
    blacklist.add(blKey(artist, title));
    saveBlacklist();
    console.log(`[delete] retiré définitivement : ${artist} - ${title}${entry.fichier ? " (fichier supprimé)" : " (jamais grabé)"}`);
    return send(res, 200, "application/json", JSON.stringify({ ok: true }));
  }
  if (req.method === "POST" && url.pathname.startsWith("/api/")) {
    try {
      const name = url.pathname.slice(5);
      if (CONTROL_ACTIONS.has(name) && grabState.running) await stopGrab();
      await action(name, url.searchParams);
      await sleep(700); // laisse Spotify se mettre à jour
      await refresh();
      return send(res, 200, "application/json", JSON.stringify({ ok: true }));
    } catch (e) {
      return send(res, 500, "application/json", JSON.stringify({ ok: false, error: e.message }));
    }
  }
  send(res, 404, "text/plain", "Introuvable");
});

setInterval(refresh, 2000);
refresh();

// Bibliothèque : rafraîchissement en arrière-plan au démarrage (le cache sert l'UI immédiatement)
refreshLibrary().catch((e) =>
  console.error("[spotify-hub] Bibliothèque :", e.message)
);

if (normalizeCatalog()) saveCatalog();
if (syncRecordings()) saveCatalog();
saveCatalog();
console.log(`[catalogue] fichier : ${CATALOG_FILE} (${Object.keys(catalog).length} artistes)`);

// ================================================================
// WEBSOCKET : synchronisation du mini-lecteur Catalogue entre tous les UI
// ================================================================
let recState = {
  artist: null,
  title: null,
  playing: false,
  volume: 1.0,
  currentTime: 0,
  duration: 0,
  origin: null,     // { kind: "artist"|"playlist", key } : origine du titre joué
  mode: "mp3",      // mode de l'UI : "mp3" | "live"
  grabView: false   // mode Live : false = vue Spotify ; true = vue catalogue Grab
};
let wsClients = new Set();
let timeMaster = null; // ws du client « maître » de la position : le dernier
// qui a sélectionné un titre ou déplacé le curseur. Seule sa position est
// diffusée ; les autres clients ne renvoient que leur état local (ignoré).

function broadcastRecState(excludeWs, event = "state") {
  const payload = JSON.stringify({ type: "rec-state", event, ...recState });
  for (const client of wsClients) {
    if (client !== excludeWs && client.readyState === 1) {
      try { client.send(payload); } catch (e) { /* ignore */ }
    }
  }
}

function handleRecMessage(ws, msg) {
  switch (msg.type) {
    case "track":
      timeMaster = ws; // celui qui choisit le titre pilote la position
      recState.artist = msg.artist || null;
      recState.title = msg.title || null;
      recState.playing = true;
      recState.volume = msg.volume != null ? Number(msg.volume) : recState.volume;
      recState.currentTime = msg.currentTime != null ? Number(msg.currentTime) : 0;
      recState.duration = msg.duration != null ? Number(msg.duration) : 0;
      recState.origin = (msg.origin && msg.origin.key)
        ? { kind: msg.origin.kind === "playlist" ? "playlist" : "artist", key: msg.origin.key }
        : null;
      console.log(`[ws] titre : ${recState.artist} - ${recState.title} (volume ${(recState.volume * 100).toFixed(0)}%) ${wsClients.size} connecté(s)`);
      broadcastRecState(ws, msg.type);
      break;
    case "play":
      recState.playing = true;
      console.log(`[ws] lecture (${wsClients.size} connecté(s))`);
      broadcastRecState(ws, msg.type);
      break;
    case "pause":
      recState.playing = false;
      console.log(`[ws] pause (${wsClients.size} connecté(s))`);
      broadcastRecState(ws, msg.type);
      break;
    case "volume":
      recState.volume = msg.volume != null ? Number(msg.volume) : 1;
      console.log(`[ws] volume : ${(recState.volume * 100).toFixed(0)}% (${wsClients.size} connecté(s))`);
      broadcastRecState(ws, msg.type);
      break;
    case "mode":
      recState.mode = msg.mode === "live" ? "live" : "mp3";
      recState.grabView = !!msg.grabView;
      console.log(`[ws] mode : ${recState.mode}${recState.grabView ? " + grab" : ""} (${wsClients.size} connecté(s))`);
      broadcastRecState(ws, msg.type);
      break;
    case "seek":
      timeMaster = ws; // déplacer le curseur reprend la main sur la position
      recState.currentTime = msg.currentTime != null ? Number(msg.currentTime) : 0;
      recState.duration = msg.duration != null ? Number(msg.duration) : recState.duration;
      broadcastRecState(ws, msg.type);
      break;
    case "time":
      // Seul le maître pilote la position ; sinon deux clients qui jouent
      // le même fichier se corrigeraient mutuellement en boucle.
      if (timeMaster && ws !== timeMaster) return;
      if (!timeMaster) timeMaster = ws;
      recState.currentTime = msg.currentTime != null ? Number(msg.currentTime) : 0;
      recState.duration = msg.duration != null ? Number(msg.duration) : recState.duration;
      broadcastRecState(ws, msg.type);
      break;
  }
}

const wss = new WebSocketServer({ server, path: "/ws" });
wss.on("connection", (ws) => {
  wsClients.add(ws);
  ws.send(JSON.stringify({ type: "rec-state", event: "connect", ...recState }));
  console.log(`[ws] client connecté (${wsClients.size} au total)`);
  ws.on("message", (raw) => {
    try { handleRecMessage(ws, JSON.parse(raw.toString())); } catch (e) { /* ignore */ }
  });
  ws.on("close", (code) => {
    wsClients.delete(ws);
    if (timeMaster === ws) timeMaster = null;
    console.log(`[ws] client déconnecté (code ${code}, ${wsClients.size} restant)`);
  });
  ws.on("error", () => { wsClients.delete(ws); if (timeMaster === ws) timeMaster = null; });
});

server.listen(HUB_PORT, "0.0.0.0", () => {
  console.log(`[spotify-hub] Page de contrôle prête sur le port ${HUB_PORT}`);
  console.log(`[spotify-hub] WebSocket synchro sur ws://0.0.0.0:${HUB_PORT}/ws`);
});
