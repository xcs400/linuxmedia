// test-recovery.js : reproduit le bug rapporté — page ouverte pendant un
// redémarrage complet du hub. La page doit récupérer seule :
//   1. le message « Serveur injoignable » doit disparaître après le retour du serveur
//   2. le flux audio doit reprendre sans recharger la page
// Usage : node test/test-recovery.js [http://127.0.0.1:8091]

const puppeteer = require("puppeteer-core");
const { execSync, spawn } = require("child_process");
const HUB = process.argv[2] || "http://127.0.0.1:8091";
const DIR = "/config/linuxmedia";
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function killHub() {
  // comme le Ctrl+C du script : tue le lanceur, le serveur, icecast et ffmpeg
  const pids = [];
  const grab = (cmd) => {
    try {
      return execSync(cmd).toString().trim().split("\n").filter(Boolean);
    } catch {
      return [];
    }
  };
  pids.push(...grab("pgrep -f 'bash spotify-hub.sh'"));
  pids.push(...grab("pgrep -f stream-icecast"));
  pids.push(...grab("pgrep -f 'ffmpeg.*mp3'"));
  pids.push(...grab("pgrep -x icecast2"));
  pids.push(...grab("ss -tlnp 2>/dev/null | grep 8091 | grep -oP 'pid=\\K[0-9]+'"));
  for (const p of pids) {
    try { process.kill(parseInt(p), "SIGTERM"); } catch {}
  }
}

function startHub() {
  const out = require("fs").openSync("/tmp/hub-recovery.log", "a");
  const child = spawn("bash", ["spotify-hub.sh"], {
    cwd: DIR,
    detached: true,
    stdio: ["ignore", out, out],
  });
  child.unref();
}

(async () => {
  const browser = await puppeteer.connect({
    browserURL: "http://127.0.0.1:9222",
    defaultViewport: null,
  });
  const page = await browser.newPage();
  await page.goto(HUB, { waitUntil: "domcontentloaded" });
  await page.mouse.click(400, 300); // geste réel : autoplay
  await sleep(4000);
  const before = await page.evaluate(() => ({
    err: document.querySelector("#error").textContent,
    paused: document.querySelector("#player").paused,
    t: document.querySelector("#player").currentTime,
  }));
  console.log("avant arrêt        :", JSON.stringify(before));

  console.log("→ arrêt complet du hub (comme Ctrl+C)");
  killHub();
  await sleep(3000);
  const down = await page.evaluate(() => ({
    err: document.querySelector("#error").textContent,
    title: document.querySelector("#title").textContent,
  }));
  console.log("pendant l'arrêt    :", JSON.stringify(down));

  console.log("→ relance du hub");
  startHub();
  const t0 = Date.now();

  let ok = false;
  for (let i = 0; i < 20; i++) {
    await sleep(2000);
    const s = await page.evaluate(() => ({
      err: document.querySelector("#error").textContent,
      title: document.querySelector("#title").textContent,
      paused: document.querySelector("#player").paused,
      t: document.querySelector("#player").currentTime,
    }));
    console.log(
      `t+${Math.round((Date.now() - t0) / 1000)}s :`,
      JSON.stringify(s)
    );
    // critères de succès : plus d'erreur, un titre chargé, et le flux qui progresse
    if (!s.err && s.title && !/injoignable/i.test(s.err) && !s.paused && s.t > 1) {
      console.log(`✅ page entièrement récupérée en ${Math.round((Date.now() - t0) / 1000)} s, sans rechargement`);
      ok = true;
      break;
    }
  }
  if (!ok) console.log("❌ la page ne récupère pas seule");

  await page.close();
  await browser.disconnect();
  process.exit(ok ? 0 : 1);
})().catch((e) => {
  console.error(e.message);
  process.exit(1);
});
