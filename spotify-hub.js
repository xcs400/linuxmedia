#!/usr/bin/env node
// spotify-hub.js
// Serveur de contrôle : lit le titre en cours dans Spotify (Chromium en mode debug),
// expose une page web (titre, précédent / lecture / suivant, liste, écoute) et une API.
//
// Routes :
//   GET  /                  page de contrôle
//   GET  /api/state         titre, artiste, lecture, liste des titres
//   POST /api/playpause     lecture / pause
//   POST /api/next          titre suivant
//   POST /api/prev          titre précédent
//   POST /api/play?i=N      joue le titre N de la liste affichée

const http = require("http");
const fs = require("fs");
const path = require("path");
const puppeteer = require("puppeteer-core");

const DEBUG_PORT = process.env.DEBUG_PORT || "9222";
const HUB_PORT = Number(process.env.HUB_PORT || 8091);
const STREAM_PORT = process.env.STREAM_PORT || "8090";
const SPOTIFY = "https://open.spotify.com/";
const HTML = fs
  .readFileSync(path.join(__dirname, "spotify-hub.html"), "utf8")
  .replace("__STREAM_PORT__", STREAM_PORT);

let browser = null;
let state = { title: null, artist: null, playing: null, tracks: [], error: null, updated: null };
let busy = false;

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
      text('[data-testid="now-playing-widget"] a[href*="/track/"]');
    const artist =
      text('[data-testid="context-item-info-artist"]') ||
      text('[data-testid="now-playing-widget"] a[href*="/artist/"]');
    const playBtn = document.querySelector('[data-testid="control-button-playpause"]');
    const playing = playBtn ? playBtn.getAttribute("aria-label") === "Pause" : null;
    let fallback = document.title.replace(/\s*[•|-]\s*Spotify.*$/i, "").trim();
    if (/^spotify/i.test(fallback)) fallback = null;
    return { title: title || fallback, artist: artist || null, playing };
  });
}

function readTracklist(page) {
  return page.evaluate(() =>
    Array.from(document.querySelectorAll('[data-testid="tracklist-row"]'))
      .map((row, i) => ({
        i,
        title: row.querySelector('a[href*="/track/"]')?.textContent?.trim() || "",
        artist: Array.from(row.querySelectorAll('a[href*="/artist/"]'))
          .map((a) => a.textContent.trim())
          .join(", "),
      }))
      .filter((t) => t.title)
  );
}

async function refresh() {
  if (busy) return;
  busy = true;
  try {
    const page = await getSpotifyPage();
    const np = await readNowPlaying(page);
    const tracks = await readTracklist(page);
    state = { ...np, tracks, error: null, updated: new Date().toISOString() };
  } catch (e) {
    state = { ...state, error: e.message };
  } finally {
    busy = false;
  }
}

// Bouton de la barre de lecture du bas (évite les boutons de l'en-tête de page).
const PLAYPAUSE = '[data-testid="now-playing-bar"] [data-testid="control-button-playpause"]';
const PLAYPAUSE_ANY = '[data-testid="control-button-playpause"]';

async function isPlaying(page) {
  return page.evaluate((sel) => {
    const btn = document.querySelector(sel) || document.querySelector('[data-testid="control-button-playpause"]');
    return btn ? btn.getAttribute("aria-label") === "Pause" : false;
  }, PLAYPAUSE);
}

// Clic réel (souris) sur un bouton, plus fiable qu'un clic JavaScript avec l'interface Spotify.
async function clickButton(page, selector) {
  const handle = await page.$(selector) || await page.$(PLAYPAUSE_ANY);
  if (!handle) throw new Error(`Bouton introuvable (${selector}) : ouvre Spotify dans Chromium`);
  await handle.click();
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

// Ouvre la page d'un titre et clique le bouton vert "Play" (aria-label="Play").
// Remarque : la page reste sur le titre ensuite (revenir à la playlist recharge le lecteur et coupe la musique).
async function playTrackPage(page, href) {
  if (page.url() !== href) {
    await page.goto(href, { waitUntil: "domcontentloaded" });
    await new Promise((r) => setTimeout(r, 3000));
  }
  const clicked = await page.evaluate(() => {
    const candidates = Array.from(document.querySelectorAll('button[data-testid="play-button"]'))
      .filter((b) => b.getAttribute("aria-label") === "Play" && b.offsetParent !== null);
    const green = candidates.find((b) => /button-primary/.test(b.className)) || candidates[0];
    if (!green) return false;
    green.click();
    return true;
  });
  if (!clicked) throw new Error("Bouton vert Play introuvable sur la page du titre");
  await new Promise((r) => setTimeout(r, 2500));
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
      const href = await rows[i].evaluate((row) => row.querySelector('a[href*="/track/"]')?.href || null);
      if (href) {
        // Méthode fiable : ouvrir la page du titre, puis cliquer le gros bouton vert Play.
        await playTrackPage(page, href);
      } else {
        await rows[i].click({ clickCount: 2 });
        await new Promise((r) => setTimeout(r, 1500));
        if (!(await isPlaying(page))) await clickHeaderPlay(page);
      }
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

const server = http.createServer(async (req, res) => {
  const url = new URL(req.url, "http://localhost");

  if (req.method === "GET" && (url.pathname === "/" || url.pathname === "/index.html")) {
    return send(res, 200, "text/html; charset=utf-8", HTML);
  }
  if (req.method === "GET" && url.pathname === "/api/state") {
    return send(res, 200, "application/json", JSON.stringify(state));
  }
  if (req.method === "POST" && url.pathname.startsWith("/api/")) {
    try {
      await action(url.pathname.slice(5), url.searchParams);
      await new Promise((r) => setTimeout(r, 700)); // laisse Spotify se mettre à jour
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

server.listen(HUB_PORT, "0.0.0.0", () => {
  console.log(`[spotify-hub] Page de contrôle prête sur le port ${HUB_PORT}`);
});
