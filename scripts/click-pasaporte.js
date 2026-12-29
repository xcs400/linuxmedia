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
    // Chercher le lien direct vers le track Pasaporte
    const trackLink = Array.from(document.querySelectorAll('a[href*="/track/"]')).find(
      (a) => /pasaporte/i.test(a.textContent || "")
    );

    if (!trackLink) {
      return { ok: false, error: "Lien track Pasaporte non trouvé" };
    }

    trackLink.click();

    return {
      ok: true,
      clicked: trackLink.outerHTML.slice(0, 500),
      href: trackLink.href,
      text: trackLink.textContent.trim(),
    };
  });

  console.log(JSON.stringify(result, null, 2));

  if (result.ok) {
    await new Promise((r) => setTimeout(r, 2000));

    const state = await page.evaluate(() => {
      const playBtn = document.querySelector('[data-testid="control-button-playpause"]');
      const title = document.querySelector('[data-testid="context-item-info-title"]');
      const artist = document.querySelector('[data-testid="context-item-info-artists"]');
      return {
        playButtonAriaLabel: playBtn ? playBtn.getAttribute("aria-label") : null,
        nowPlayingTitle: title ? title.textContent?.trim() : null,
        nowPlayingArtist: artist ? artist.textContent?.trim() : null,
      };
    });

    console.log("État après clic :", JSON.stringify(state, null, 2));
  }

  await browser.disconnect();
})().catch((e) => {
  console.error(e);
  process.exit(1);
});
