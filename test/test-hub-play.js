#!/usr/bin/env node
// test-hub-play.js : teste la lecture via l'API du hub spotify-hub.
// Vérifie surtout le bug « le play lance un autre titre » :
//   1. recherche « Pasaporte »  → joue le 1er résultat → vérifie que PASAPORTE joue
//   2. recherche « Pastilla de Menta » → joue le 1er résultat → vérifie le changement
//   3. re joue Pasaporte (déjà visité) → vérifie
//   4. playpause → vérifie l'état
// Usage : node test/test-hub-play.js [http://127.0.0.1:8091]

const HUB = process.argv[2] || "http://127.0.0.1:8091";
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

let pass = 0;
let fail = 0;

function ok(name, cond, detail) {
  if (cond) {
    pass++;
    console.log(`PASS  ${name}${detail ? "  → " + detail : ""}`);
  } else {
    fail++;
    console.log(`FAIL  ${name}${detail ? "  → " + detail : ""}`);
  }
}

async function api(path, opts) {
  const r = await fetch(`${HUB}${path}`, opts);
  return r.json();
}

async function getState() {
  return api("/api/state", { cache: "no-store" });
}

async function waitPlaying(title, timeoutMs = 25000) {
  const deadline = Date.now() + timeoutMs;
  let last = null;
  while (Date.now() < deadline) {
    const s = await getState();
    last = s;
    if (
      s.title &&
      s.title.toLowerCase().includes(title.toLowerCase()) &&
      s.playing
    ) {
      return { ok: true, state: s };
    }
    await sleep(1000);
  }
  return { ok: false, state: last };
}

async function searchAndPlay(query, resultIndex = 0) {
  console.log(`\n== Recherche « ${query} » ==`);
  const s = await api(`/api/search?q=${encodeURIComponent(query)}`);
  ok(`recherche « ${query} »`, s.ok && s.results && s.results.length > 0,
     s.ok ? `${s.results.length} résultats` : s.error);
  if (!s.ok || !s.results.length) return false;

  const t = s.results[resultIndex];
  console.log(`   résultat choisi : ${t.title} — ${t.artist}`);

  const p = await api(
    `/api/play-href?href=${encodeURIComponent(t.href)}&title=${encodeURIComponent(t.title)}`,
    { method: "POST" }
  );
  ok(`play-href « ${t.title} »`, p.ok, p.ok ? "accepté" : p.error);
  if (!p.ok) return false;

  const w = await waitPlaying(t.title);
  ok(`« ${t.title} » joue réellement`,
     w.ok,
     w.ok ? `barre : ${w.state.title}` : `barre : ${w.state ? w.state.title : "?"}`);
  return w.ok;
}

(async () => {
  console.log(`Tests du hub : ${HUB}\n`);

  // 1. Pasaporte
  await searchAndPlay("Pasaporte");

  // 2. Autre titre (change de contexte)
  await searchAndPlay("Pastilla de Menta");

  // 3. Retour au premier (page déjà visitée → autoplay probable)
  await searchAndPlay("Pasaporte");

  // 4. Play/pause
  console.log("\n== Play/Pause ==");
  const before = await getState();
  const r = await api("/api/playpause", { method: "POST" });
  ok("playpause", r.ok, r.ok ? "accepté" : r.error);
  if (r.ok) {
    await sleep(1500);
    const after = await getState();
    const changed = after.playing !== before.playing;
    ok("état basculé", changed, `avant=${before.playing} après=${after.playing}`);
    // on remet en lecture
    if (!after.playing) await api("/api/playpause", { method: "POST" });
    await sleep(1500);
  }

  console.log(`\n===== RÉSULTAT : ${pass} PASS / ${fail} FAIL =====`);
  process.exit(fail ? 1 : 0);
})().catch((e) => {
  console.error("Erreur de test :", e);
  process.exit(1);
});
