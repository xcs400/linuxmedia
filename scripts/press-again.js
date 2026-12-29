const puppeteer = require("puppeteer-core");

const DEBUG_PORT = process.env.DEBUG_PORT || "9222";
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
  console.log("Page :", page.url());

  const read = () =>
    page.evaluate(() => {
      const controlBtn = document.querySelector('[data-testid="control-button-playpause"]');
      const npTitle =
        document.querySelector('[data-testid="now-playing-widget"] a[href*="/track/"]')
          ?.textContent?.trim() ||
        document.querySelector('[data-testid="context-item-info-title"]')
          ?.textContent?.trim() ||
        null;
      return {
        label: controlBtn ? controlBtn.getAttribute("aria-label") : null,
        nowPlayingTitle: npTitle,
      };
    });

  console.log("Avant :", JSON.stringify(await read()));

  // Appuyer sur le bouton play/pause
  await page.evaluate(() => {
    const b = document.querySelector('[data-testid="control-button-playpause"]');
    if (b) b.click();
  });

  await sleep(2000);
  console.log("Après 1er appui :", JSON.stringify(await read()));

  // Si toujours "Pause" alors que rien ne joue (état coincé), appuyer encore
  const s1 = await read();
  if (s1.label === "Pause") {
    console.log("→ Affiche Pause, on appuie une 2e fois pour débloquer...");
    await page.evaluate(() => {
      const b = document.querySelector('[data-testid="control-button-playpause"]');
      if (b) b.click();
    });
    await sleep(2000);
    console.log("Après 2e appui :", JSON.stringify(await read()));
  }

  await browser.disconnect();
})().catch((e) => {
  console.error(e);
  process.exit(1);
});
