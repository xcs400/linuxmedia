const puppeteer = require("puppeteer-core");

// Lance la lecture d'un titre sur Spotify (Chromium en mode debug, port 9222).
// Usage : node play-pastilla-de-menta.js [nom du titre]
//   node play-pastilla-de-menta.js                      → Pastilla de Menta
//   node play-pastilla-de-menta.js "Pasaporte"          → n'importe quel titre

const DEBUG_PORT = process.env.DEBUG_PORT || "9222";
const TARGET_TITLE = process.argv[2] || "Pastilla de Menta";

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

(async () => {
  const browser = await puppeteer.connect({
    browserURL: `http://127.0.0.1:${DEBUG_PORT}`,
    defaultViewport: null,
  });

  const pages = await browser.pages();
  const page = pages.find((p) => p.url().startsWith("https://open.spotify.com"));
  if (!page) {
    console.error("Aucune page Spotify trouvée");
    process.exit(1);
  }

  console.log("Page Spotify :", page.url());

  // ================================================================
  // ÉTAPE 1 : Trouver le lien du titre
  // ================================================================
  const step1 = await page.evaluate((title) => {
    const trackLink = Array.from(document.querySelectorAll('a[href*="/track/"]')).find(
      (a) => new RegExp(title, "i").test(a.textContent || "")
    );
    if (!trackLink) return { ok: false, error: `Lien track "${title}" non trouvé` };
    return { ok: true, href: trackLink.href, text: trackLink.textContent.trim() };
  }, TARGET_TITLE);

  if (!step1.ok) {
    console.error(step1.error);
    await browser.disconnect();
    process.exit(1);
  }
  console.log("Étape 1 - Track trouvé :", JSON.stringify(step1));

  // ================================================================
  // ÉTAPE 2 : Naviguer vers la page du track (sélection)
  // ================================================================
  if (page.url() !== step1.href) {
    await page.goto(step1.href, { waitUntil: "domcontentloaded" });
    await sleep(3000);
  }
  console.log("Étape 2 - Page du track :", page.url());

  // ================================================================
  // ÉTAPE 3 : Cliquer sur le gros bouton vert "Play" de la page
  // (aria-label="Play" exact + classe button-primary + visible)
  // ================================================================
  const step3 = await page.evaluate(() => {
    const candidates = Array.from(
      document.querySelectorAll('button[data-testid="play-button"]')
    ).filter((b) => b.getAttribute("aria-label") === "Play" && b.offsetParent !== null);

    const green =
      candidates.find((b) => /button-primary/.test(b.className)) || candidates[0];

    if (!green) return { ok: false, error: "Bouton vert 'Play' introuvable" };

    green.click();
    return { ok: true, aria: green.getAttribute("aria-label"), class: green.className };
  }, TARGET_TITLE);

  if (!step3.ok) {
    console.error(step3.error);
    await browser.disconnect();
    process.exit(1);
  }
  console.log("Étape 3 - Clic bouton vert :", JSON.stringify(step3));

  // ================================================================
  // VÉRIFICATION : le titre joué doit être le nôtre
  // (now-playing-widget-v2 = barre de lecture actuelle de Spotify)
  // ================================================================
  await sleep(2500);

  const final = await page.evaluate(() => {
    const npw = document.querySelector('[data-testid="now-playing-widget-v2"]');
    const controlBtn = document.querySelector('[data-testid="control-button-playpause"]');
    return {
      nowPlaying: npw ? npw.textContent.trim().slice(0, 150) : null,
      controlLabel: controlBtn ? controlBtn.getAttribute("aria-label") : null,
    };
  });

  console.log("État final :", JSON.stringify(final, null, 2));

  if (
    final.controlLabel === "Pause" &&
    final.nowPlaying &&
    final.nowPlaying.toLowerCase().includes(TARGET_TITLE.toLowerCase())
  ) {
    console.log(`✅ "${TARGET_TITLE}" est en cours de lecture`);
  } else if (final.controlLabel === "Pause") {
    console.log(`⚠️  Lecture active mais titre joué = "${final.nowPlaying}"`);
  } else {
    console.log(`❌ Lecture non lancée (player = ${final.controlLabel})`);
  }

  await browser.disconnect();
})().catch((e) => {
  console.error(e);
  process.exit(1);
});
