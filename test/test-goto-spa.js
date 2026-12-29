// test-goto-spa.js : déroule gotoSpa pas à pas pour comprendre où ça rate.
const puppeteer = require("puppeteer-core");
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

(async () => {
  const browser = await puppeteer.connect({
    browserURL: "http://127.0.0.1:9222",
    defaultViewport: null,
  });
  const pages = await browser.pages();
  const page = pages.find((p) => p.url().startsWith("https://open.spotify.com"));
  const PATH = "/artist/01C9OoXDvCKkGcf735Tcfo"; // Serge Gainsbourg

  const readState = () =>
    page.evaluate(() => {
      const btn = document.querySelector('[data-testid="control-button-playpause"]');
      return {
        playing: btn ? btn.getAttribute("aria-label") === "Pause" : null,
        url: location.pathname,
      };
    });

  // refermer le panneau pour tester le chemin complet
  await page.evaluate(() => {
    const b = Array.from(document.querySelectorAll("button")).find(
      (x) => x.getAttribute("aria-label") === "Minimize Your Library"
    );
    if (b) b.click();
  });
  await sleep(1500);
  console.log("départ :", JSON.stringify(await readState()));

  // étape 1 : lien présent ?
  const step1 = await page
    .evaluate((p) => !!document.querySelector(`a[href="${p}"]`), PATH)
    .catch(() => "erreur");
  console.log("1. lien présent sans panneau :", step1);

  // étape 2 : ouvrir le panneau
  const step2 = await page
    .evaluate(() => {
      const b = Array.from(document.querySelectorAll("button")).find(
        (x) =>
          x.getAttribute("aria-label") === "Expand Your Library" ||
          x.getAttribute("aria-label") === "Open Your Library"
      );
      if (!b) return "bouton introuvable";
      b.click();
      return "cliqué : " + b.getAttribute("aria-label");
    })
    .catch((e) => "erreur : " + e.message);
  console.log("2. ouverture panneau :", step2);
  await sleep(2500);

  // étape 3 : le lien est-il là maintenant ?
  const step3 = await page
    .evaluate((p) => {
      const a = document.querySelector(`a[href="${p}"]`);
      return a ? { trouvé: true, left: Math.round(a.getBoundingClientRect().left) } : { trouvé: false };
    }, PATH)
    .catch((e) => "erreur : " + e.message);
  console.log("3. lien après ouverture :", JSON.stringify(step3));

  // étape 4 : cliquer le lien réel
  if (step3 && step3.trouvé) {
    const step4 = await page
      .evaluate((p) => {
        const a = document.querySelector(`a[href="${p}"]`);
        if (!a) return "disparu";
        a.click();
        return "cliqué";
      }, PATH)
      .catch((e) => "erreur : " + e.message);
    console.log("4. clic du lien :", step4);
    await sleep(3000);
    const after = await readState();
    console.log("après clic :", JSON.stringify(after));
    console.log(
      after.url === PATH
        ? "✅ navigation SPA réussie" + (after.playing ? " ET lecture en cours" : " MAIS lecture arrêtée")
        : "❌ pas navigué"
    );
  }

  await browser.disconnect();
})().catch((e) => {
  console.error(e.message);
  process.exit(1);
});
