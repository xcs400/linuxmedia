const puppeteer = require("puppeteer-core");

const DEBUG_PORT = process.env.DEBUG_PORT || "9222";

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

  const result = await page.evaluate(() => {
    // 1. Trouver le span qui contient exactement "Pasaporte" (titre de piste)
    const titleSpan = Array.from(document.querySelectorAll('span'))
      .find(
        (s) =>
          s.textContent.trim() === "Pasaporte" &&
          s.closest('[data-encore-id="listRow"]')
      );

    if (!titleSpan) {
      return { error: "span 'Pasaporte' introuvable dans une listRow" };
    }

    // 2. Remonter à la listRow (ligne de piste)
    const listRow = titleSpan.closest('[data-encore-id="listRow"]');

    // 3. Le bouton play (flèche verte) dans cette même ligne
    const playBtn = listRow.querySelector('button[data-testid="play-button"]');

    if (!playBtn) {
      return {
        error: "bouton play introuvable dans la listRow",
        listRowOuterHTML: listRow.outerHTML,
      };
    }

    return {
      trackTitle: titleSpan.textContent,
      trackId: listRow.getAttribute("aria-labelledby") || null,
      playButton: {
        tag: playBtn.tagName,
        outerHTML: playBtn.outerHTML,
        attributes: {
          "data-testid": playBtn.getAttribute("data-testid"),
          "aria-label": playBtn.getAttribute("aria-label"),
          "data-encore-id": playBtn.getAttribute("data-encore-id"),
          class: playBtn.className,
        },
        selector: 'button[data-testid="play-button"]',
      },
      listRowSelector: '[data-encore-id="listRow"]',
    };
  });

  console.log(JSON.stringify(result, null, 2));

  await browser.disconnect();
})().catch((e) => {
  console.error(e);
  process.exit(1);
});
