// test-library-scraper.js : déplie la sidebar Spotify "Your Library",
// scrolle jusqu'en bas pour tout charger, puis collecte artistes + playlists + photos.
const puppeteer = require("puppeteer-core");
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function scrapeLibrary(page) {
  // 1. Déployer la sidebar si repliée
  await page.evaluate(() => {
    const btn = Array.from(document.querySelectorAll("button")).find(
      (b) => b.getAttribute("aria-label") === "Expand Your Library"
    );
    if (btn) btn.click();
  });
  await sleep(1500);

  // 2. Trouver le conteneur scrollable de la liste et scroller jusqu'en bas
  for (let i = 0; i < 30; i++) {
    const done = await page.evaluate(() => {
      const link = document.querySelector(
        'a[href*="/artist/"], a[href*="/playlist/"]'
      );
      if (!link) return false;
      let host = null;
      let el = link.parentElement;
      while (el && el !== document.body) {
        if (el.scrollHeight > el.clientHeight + 10 && el.clientHeight > 100) {
          host = el;
          break;
        }
        el = el.parentElement;
      }
      if (!host) return true;
      host.scrollTop = host.scrollHeight;
      return false;
    });
    await sleep(400);
    if (done) break;
  }

  // 3. Collecter les éléments (cartes de la sidebar, colonne de gauche)
  return page.evaluate(() => {
    const seen = new Map();
    Array.from(
      document.querySelectorAll('a[href*="/playlist/"], a[href*="/artist/"]')
    )
      .filter((a) => a.getBoundingClientRect().left < 320)
      .forEach((a) => {
        const card = a.closest('[data-encore-id="card"]') || a;
        const img = card.querySelector("img");
        const subtitle = card.querySelector('[data-encore-id="cardSubtitle"]');
        const href = a.getAttribute("href") || "";
        const name = a.textContent.trim();
        if (!href || !name || seen.has(href)) return;
        const sub = subtitle ? subtitle.textContent.trim() : "";
        const isArtist = /^artist$/i.test(sub) || href.startsWith("/artist/");
        seen.set(href, {
          type: href.startsWith("/artist/") ? "artist" : "playlist",
          name,
          subtitle: sub,
          href: new URL(href, location.origin).href,
          img: img ? img.src : null,
        });
      });
    return Array.from(seen.values());
  });
}

(async () => {
  const browser = await puppeteer.connect({
    browserURL: "http://127.0.0.1:9222",
    defaultViewport: null,
  });
  const pages = await browser.pages();
  const page = pages.find((p) => p.url().startsWith("https://open.spotify.com"));
  console.log("Page :", page.url());

  const items = await scrapeLibrary(page);
  const artists = items.filter((i) => i.type === "artist");
  const playlists = items.filter((i) => i.type === "playlist");
  console.log(`\nTotal ${items.length} — ${artists.length} artistes, ${playlists.length} playlists\n`);
  console.log(JSON.stringify(items.slice(0, 12), null, 2));
  await browser.disconnect();
})().catch((e) => {
  console.error(e);
  process.exit(1);
});
