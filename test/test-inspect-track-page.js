const puppeteer = require("puppeteer-core");
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

(async () => {
  const browser = await puppeteer.connect({
    browserURL: "http://127.0.0.1:9222",
    defaultViewport: null,
  });
  const pages = await browser.pages();
  const page = pages.find((p) => p.url().startsWith("https://open.spotify.com"));

  // Aller sur un titre précis
  const TRACK = "https://open.spotify.com/track/6PmYTGiMdiENbzzlvMz0K6"; // Pasaporte
  await page.goto(TRACK, { waitUntil: "domcontentloaded" });
  await sleep(4000);

  const info = await page.evaluate(() => {
    const h1 = document.querySelector("h1");

    // Tous les boutons play primaires visibles, avec leur position et leur contexte
    const btns = Array.from(
      document.querySelectorAll('button[data-testid="play-button"]')
    ).map((b, idx) => {
      // où se trouve le bouton ? quel ancêtre le contient ?
      const ancestors = [];
      let el = b.parentElement;
      while (el && ancestors.length < 8) {
        ancestors.push(
          el.getAttribute("data-testid") || el.tagName + "." + (el.className || "").toString().slice(0, 20)
        );
        el = el.parentElement;
      }
      const r = b.getBoundingClientRect();
      return {
        idx,
        aria: b.getAttribute("aria-label"),
        primary: /button-primary/.test(b.className),
        visible: b.offsetParent !== null,
        y: Math.round(r.top),
        ancestors: ancestors.slice(0, 5),
      };
    });

    return {
      url: location.href,
      h1: h1 ? h1.textContent.trim() : null,
      buttons: btns.filter((b) => b.visible && b.primary),
    };
  });

  console.log(JSON.stringify(info, null, 2));
  await browser.disconnect();
})().catch((e) => {
  console.error(e);
  process.exit(1);
});
