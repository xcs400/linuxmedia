#!/usr/bin/env node
// spotify-now-playing.js
// Se connecte à Chromium (mode debug) et lit le titre du morceau en cours
// dans la page Spotify. Le résultat est affiché et écrit dans un fichier JSON.
//
// Usage : node spotify-now-playing.js [--once]
// Variables : DEBUG_PORT (9222), NOW_PLAYING_INTERVAL (secondes, 5), NOW_PLAYING_FILE

const puppeteer = require("puppeteer-core");
const fs = require("fs");
const os = require("os");
const path = require("path");

const PORT = process.env.DEBUG_PORT || "9222";
const INTERVAL = Number(process.env.NOW_PLAYING_INTERVAL || 5) * 1000;
const OUT = process.env.NOW_PLAYING_FILE || path.join(os.homedir(), ".config", "spotify-now-playing.json");
const ONCE = process.argv.includes("--once");
const SPOTIFY = "https://open.spotify.com/";

async function getSpotifyPage(browser) {
  const pages = await browser.pages();
  let page = pages.find((p) => p.url().startsWith("https://open.spotify.com"));
  if (!page) {
    page = await browser.newPage();
    await page.goto(SPOTIFY, { waitUntil: "domcontentloaded" });
  }
  return page;
}

// Lit le titre dans la barre de lecture de Spotify.
// Si les sélecteurs changent, on se rabat sur le titre de l'onglet ("Titre • Artiste").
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

    return {
      title: title || fallback,
      artist: artist || null,
      playing,
      source: title ? "lecteur" : "onglet",
    };
  });
}

async function main() {
  let browser;
  try {
    browser = await puppeteer.connect({
      browserURL: `http://127.0.0.1:${PORT}`,
      defaultViewport: null,
    });
  } catch (e) {
    console.error(`Impossible de se connecter à Chromium sur le port ${PORT}. Lance spotify-debug.sh d'abord.`);
    process.exit(1);
  }

  let last = "";
  while (true) {
    try {
      const info = await readNowPlaying(await getSpotifyPage(browser));
      const key = JSON.stringify(info);
      if (key !== last) {
        last = key;
        const icon = info.playing === true ? "▶" : info.playing === false ? "⏸" : "•";
        const line = info.title
          ? `${icon} ${info.title}${info.artist ? " — " + info.artist : ""}`
          : `${icon} (rien en lecture)`;
        console.log(`${new Date().toLocaleTimeString("fr-FR")}  ${line}`);
        fs.mkdirSync(path.dirname(OUT), { recursive: true });
        fs.writeFileSync(OUT, JSON.stringify({ ...info, updated: new Date().toISOString() }, null, 2));
      }
    } catch (e) {
      console.error("Lecture impossible :", e.message);
    }
    if (ONCE) break;
    await new Promise((r) => setTimeout(r, INTERVAL));
  }
  browser.disconnect();
}

main();
