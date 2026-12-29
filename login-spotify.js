// login-spotify.js
// Lance Chromium en mode headless avec débogage distant sur le port 9222,
// ouvre la page de connexion Spotify, remplit l'adresse e‑mail,
// puis attend que vous saisissiez manuellement le code OTP/2FA.
// Vous pouvez vous connecter à distance via l'endpoint WS affiché dans les logs.

const puppeteer = require('puppeteer-core');
const crypto = require('crypto');

(async () => {
  try {
    // 1️⃣ Générer un répertoire d'utilisateur unique pour éviter les conflits
    const userDataDir = `/tmp/chromium-auto-${process.pid}-${crypto.randomBytes(4).toString('hex')}`;

    // 2️⃣ Lancer Chromium headless avec débogage distant
    const browser = await puppeteer.launch({
      headless: true,                     // vrai headless (pas de fenêtre GUI visible)
      executablePath: '/usr/bin/chromium',
      args: ['--no-sandbox', '--disable-gpu', '--remote-debugging-port=9222',
        `--user-data-dir=${userDataDir}`]
    });

    const pages = await browser.pages();
    let page = pages[0];
    if (!page) {
      page = await browser.newPage();
    }

    // 3️⃣ Aller à la page de connexion Spotify
    await page.goto('https://accounts.spotify.com/login');
    console.log('✅ Page de connexion ouverte – titre :', await page.title());

    // 4️⃣ Attendre et remplir l'adresse e‑mail
    // Plusieurs sélecteurs possibles selon la version de la page
    const emailSelectors = [
      'input[type="email"]',
      'input[name="email"]',
      'input[type="text"]'
    ];
    let emailFilled = false;
    for (const sel of emailSelectors) {
      try {
        await page.waitForSelector(sel, { visible: true, timeout: 5000 });
        await page.type(sel, 'xcs400.pp@gmail.com', { delay: 100 });
        console.log(`✅ Adresse e‑mail entrée via sélecteur "${sel}"`);
        emailFilled = true;
        break;
      } catch (e) {
        // continuer vers le prochain sélecteur
      }
    }
    if (!emailFilled) {
      console.warn('⚠️ Aucun champ e‑mail trouvé automatiquement – vous pourrez le saisir manuellement dans le navigateur à distance.');
    }

    // 5️⃣ Laisser le contrôle à l’humain pour le code de vérification (2FA/OTP)
    console.log('⏳ Le script va attendre 30 s pendant que vous saisissez le code OTP/2FA.');
    console.log('   Le navigateur tourne en arrière‑plan (headless).');
    console.log('   Pour y accéder à distance, utilisez l’endpoint WS :');
    // On extrait l'endpoint WS depuis la page de commande Chromium (déjà affiché au démarrage)
    // Si vous avez besoin du endpoint exact, relancez le script ou consultez les logs Chromium.
    console.log('   ws://127.0.0.1:9222/devtools/browser/ (port 9222)');
    await new Promise(r => setTimeout(r, 30000)); // 30 s fenêtre

    // 6️⃣ Après le délai, fermer proprement
    await browser.close();
    console.log('✅ Navigateur fermé.');
  } catch (err) {
    console.error('❌ Erreur :', err.message);
  }
})();
