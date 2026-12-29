// test-audio-reconnect.js : vérifie la reconnexion automatique du flux navigateur
// et la relance serveur d'Icecast après une coupure.
// Usage : node test/test-audio-reconnect.js [http://127.0.0.1:8091]

const puppeteer = require("puppeteer-core");
const { execSync } = require("child_process");
const HUB = process.argv[2] || "http://127.0.0.1:8091";
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

(async () => {
  const browser = await puppeteer.connect({
    browserURL: "http://127.0.0.1:9222",
    defaultViewport: null,
  });
  const page = await browser.newPage();
  await page.goto(HUB, { waitUntil: "domcontentloaded" });
  await page.mouse.click(400, 300); // geste réel : débloque l'autoplay
  await sleep(4000);

  const before = await page.evaluate(() => {
    const a = document.querySelector("#player");
    return { paused: a.paused, t: a.currentTime };
  });
  console.log("avant coupure :", JSON.stringify(before));

  execSync("kill $(pgrep -x icecast2 | head -1)"); // coupe Icecast
  console.log("→ icecast tué");

  let healed = false;
  for (let i = 0; i < 10; i++) {
    await sleep(3000);
    const s = await page.evaluate(() => {
      const a = document.querySelector("#player");
      return { paused: a.paused, t: a.currentTime, rs: a.readyState };
    });
    console.log(`t+${(i + 1) * 3}s : ${JSON.stringify(s)}`);
    if (!s.paused && s.t > before.t + 1 && s.rs >= 2) {
      console.log("✅ navigateur reconnecté au flux tout seul");
      healed = true;
      break;
    }
  }
  if (!healed) console.log("❌ pas de reconnexion navigateur");

  await page.close();
  await browser.disconnect();
  process.exit(healed ? 0 : 1);
})().catch((e) => {
  console.error(e.message);
  process.exit(1);
});
