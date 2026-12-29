#!/usr/bin/env node
// test-library.js : teste la colonne bibliothèque (artistes / playlists) du hub.
//   1. /api/library répond avec artistes + playlists
//   2. les items ont nom, lien, type corrects (et photos si disponibles)
//   3. /api/goto ouvre un artiste dans Spotify
//   4. le cache JSON existe sur disque
// Usage : node test/test-library.js [http://127.0.0.1:8091]

const fs = require("fs");
const path = require("path");
const HUB = process.argv[2] || "http://127.0.0.1:8091";
const CACHE = path.join(__dirname, "..", "spotify-library-cache.json");
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

let pass = 0, fail = 0;
const ok = (name, cond, detail) => {
  if (cond) { pass++; console.log(`PASS  ${name}${detail ? "  → " + detail : ""}`); }
  else { fail++; console.log(`FAIL  ${name}${detail ? "  → " + detail : ""}`); }
};

async function api(p, opts) {
  const r = await fetch(`${HUB}${p}`, opts);
  return r.json();
}

(async () => {
  console.log(`Tests bibliothèque : ${HUB}\n`);

  // 1. API library
  const lib = await api("/api/library", { cache: "no-store" });
  ok("/api/library répond", !!lib && Array.isArray(lib.artists) && Array.isArray(lib.playlists));
  const nA = lib.artists.length, nP = lib.playlists.length;
  ok("au moins un artiste", nA > 0, `${nA} artiste(s)`);
  ok("au moins une playlist", nP > 0, `${nP} playlist(s)`);

  // 2. structure des items
  const sample = [...lib.artists.slice(0, 3), ...lib.playlists.slice(0, 2)];
  for (const it of sample) {
    const valid =
      it.name && it.href &&
      /^https:\/\/open\.spotify\.com\/(artist|playlist)\//.test(it.href) &&
      (it.type === "artist") === it.href.includes("/artist/");
    ok(`item « ${it.name} » valide`, valid, it.img ? "photo ✓" : "sans photo");
  }
  const withImg = lib.artists.filter((a) => a.img).length;
  ok("photos présentes", withImg > 0, `${withImg}/${nA} artistes avec photo`);

  // 3. cache disque
  ok("cache JSON sur disque", fs.existsSync(CACHE));
  if (fs.existsSync(CACHE)) {
    const disk = JSON.parse(fs.readFileSync(CACHE, "utf8"));
    ok("cache cohérent", disk.artists.length >= nA - 1 && disk.playlists.length >= nP - 1,
       `${disk.artists.length} artistes / ${disk.playlists.length} playlists en cache`);
  }

  // 4. goto artiste
  const artist = lib.artists[0];
  const g = await api(`/api/goto?href=${encodeURIComponent(artist.href)}`, { method: "POST" });
  ok(`goto « ${artist.name} »`, g.ok, g.ok ? "accepté" : g.error);
  if (g.ok) {
    // la page artiste peut être lente à charger ses titres : on attend jusqu'à 20 s
    let st = { tracks: [] };
    for (let i = 0; i < 10; i++) {
      await sleep(2000);
      st = await api("/api/state", { cache: "no-store" });
      if (Array.isArray(st.tracks) && st.tracks.length > 0) break;
    }
    ok("page artiste chargée", Array.isArray(st.tracks) && st.tracks.length > 0,
       `${st.tracks.length} titres visibles`);
  }

  console.log(`\n===== RÉSULTAT : ${pass} PASS / ${fail} FAIL =====`);
  process.exit(fail ? 1 : 0);
})().catch((e) => {
  console.error("Erreur de test :", e);
  process.exit(1);
});
