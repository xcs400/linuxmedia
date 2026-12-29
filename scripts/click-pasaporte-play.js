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

  console.log("Page Spotify :", page.url());

  const result = await page.evaluate(() => {
    // Chercher le bouton "Play Pasaporte" spécifiquement, visible
    const playPasaporte = Array.from(document.querySelectorAll('button[data-testid="play-button"]')).find(
      (b) => b.getAttribute("aria-label") === "Play Pasaporte" && b.offsetParent !== null
    );

    if (!playPasaporte) {
      return {
        ok: false,
        error: "Bouton 'Play Pasaporte' visible non trouvé",
      };
    }

    console.log("Avant clic - aria-label:", playPasaporte.getAttribute("aria-label"));

    playPasaporte.click();

    return {
      ok: true,
      clicked: {
        tag: playPasaporte.tagName,
        "data-testid": playPasaporte.getAttribute("data-testid"),
        "aria-label": playPasaporte.getAttribute("aria-label"),
        class: playPasaporte.className,
      },
    };
  });

  console.log(JSON.stringify(result, null, 2));

  if (result.ok) {
    await new Promise((r) => setTimeout(r, 2000));

    const state = await page.evaluate(() => {
      const controlBtn = document.querySelector('[data-testid="control-button-playpause"]');
      return {
        controlButtonAriaLabel: controlBtn ? controlBtn.getAttribute("aria-label") : null,
      };
    });

    console.log("État après clic sur Play Pasaporte :", JSON.stringify(state, null, 2));
  }

  await browser.disconnect();
})().catch((e) => {
  console.error(e);
  process.exit(1);
});
