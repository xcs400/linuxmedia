# linuxmedia

Bureau Linux (webtop) avec Google Chrome et Spotify, persistant entre les déploiements.

## Utilisation

    cp .env.example .env     # puis définir PASSWORD
    docker compose build
    docker compose up -d

Les paquets sont installés dans l'image. Le lanceur Spotify et le profil Chrome sont dans le volume `linux_config`, donc un `up -d`, un `pull` ou une recréation du conteneur ne demande plus de relancer de script.

Widevine : au premier lancement de Chrome, ouvrir `chrome://components` et lancer « Vérifier la mise à jour » sur Widevine.

## Diffuser le son sur le réseau local

Après le déploiement, lance dans le bureau :

    bash ~/linuxmedia/stream-icecast.sh

Le son du bureau est capturé par ffmpeg et poussé vers **Icecast** (port 8090) : autant d'auditeurs simultanés que voulu. Écoute depuis un autre appareil : `http://IP_DU_SERVEUR:8090/stream.mp3` (VLC : Média > Ouvrir un flux réseau, ou directement dans la page de contrôle).

Icecast est installé dans l'image (`icecast2`, config `icecast.xml`, logs dans `~/.cache/icecast`).

## pi-agent et pi-web

- `pi` : agent en ligne de commande, lance `pi` dans un terminal du bureau. Se connecter ensuite avec `/login` ou une clé API.
- `pi-web` : interface web sur le port `30141`, démarrée à l'ouverture du bureau. Accès : `http://IP_DU_SERVEUR:30141` (login `pi`, mot de passe = `PI_WEB_PASSWORD`).

Attention : pi-web peut exécuter des outils sur la machine. Ne l'expose qu'avec un mot de passe fort, sur un réseau de confiance (pas sur Internet en HTTP).

## Lecteur Spotify en mode debug

    bash ~/linuxmedia/spotify-debug.sh          # ouvre Chromium (profil dédié) et affiche le titre en cours
    bash ~/linuxmedia/spotify-debug.sh --once   # affiche le titre une seule fois

Connecte-toi à Spotify dans la fenêtre au premier lancement : le profil est conservé dans `~/.config/chromium-debug`. Le titre est aussi écrit dans `~/.config/spotify-now-playing.json`.

## Tout en un : spotify-hub.sh

    bash ~/linuxmedia/spotify-hub.sh

Lance Chromium (Spotify), le flux MP3 Icecast (port 8090, multi-clients) et la page de contrôle (port 8091) : `http://IP_DU_SERVEUR:8091/`. Ctrl+C arrête la page et le flux, Chromium reste ouvert.

Pour tout arrêter depuis un autre terminal (y compris les boucles de relance) :

    bash ~/linuxmedia/stop-hub.sh             # hub + flux audio ; Chromium reste ouvert
    bash ~/linuxmedia/stop-hub.sh --chromium  # ferme aussi Chromium (Spotify)

La page de contrôle propose :

- une colonne gauche « Bibliothèque » avec deux onglets (Artistes / Playlists) : les artistes suivis et les playlists sont lus depuis le panneau « Your Library » de Spotify (photos incluses) et mémorisés dans `spotify-library-cache.json` — le cache sert l'UI même si le panneau Spotify est fermé. Le bouton ↻ relit la bibliothèque ; un clic sur un élément ouvre l'artiste/la playlist dans Spotify **sans couper la lecture en cours** (navigation interne par clic SPA sur un vrai lien, avec reprise automatique en cas de repli) ;
- **playlists mémorisées** : quand une playlist est ouverte dans Spotify, ses titres sont enregistrés dans `playlists.json` (dans le dossier des enregistrements, à côté de `catalog.json`), avec le nom de la playlist. Dans l'onglet Catalogue, le menu « Tous les artistes / une playlist » filtre la liste sur les titres de cette playlist ;
- une box de recherche « What do you want to play? » : la recherche est faite par Spotify lui-même, un clic sur un résultat lance le titre ;
- lecture/pause, précédent/suivant, liste des titres de la page ouverte (les boutons « Show more » sont cliqués automatiquement pour afficher plus de titres) ;
- flux audio **permanent** : le son arrive automatiquement sur l'appareil qui ouvre la page (pas de bouton d'écoute). Le flux se relance tout seul côté serveur (Icecast et ffmpeg) et se reconnecte côté navigateur.

Note : ne laisse pas la page de contrôle ouverte dans un navigateur du bureau lui-même — le son jouerait en boucle (le flux capte aussi la lecture locale).

La page n'a pas de mot de passe : ne l'expose que sur ton réseau local.

## Tests

    bash ~/linuxmedia/test/test-hub-search.sh   # page, box de recherche, API (rapide)
    node  ~/linuxmedia/test/test-hub-play.js    # recherche + lecture + vérification du bon titre joué
    node  ~/linuxmedia/test/test-library.js     # bibliothèque (artistes/playlists, cache, photos, goto)

`test/test-inspect-track-page.js` est un outil de diagnostic du DOM (boutons Play d'une page de titre).

## Organisation du dépôt

- Racine : fichiers de production (`spotify-hub*`, `spotify-debug.sh`, `stream-icecast.sh` + `icecast.xml`, `login-spotify.js`, `setup-spotify.sh`, `spotify-now-playing.js`)
- `test/` : scripts de test de l'API et de l'interface
- `scripts/` : scripts temporaires de développement (exploration du DOM, clics manuels)

## Vérifier les niveaux des enregistrements

    bash ~/linuxmedia/analyze-recordings.sh          # analyse ~/recordings
    bash ~/linuxmedia/analyze-recordings.sh <dossier>

Affiche pour chaque MP3 le niveau moyen, le niveau max, le nombre d'échantillons à 0 dB (écrêtage) et un verdict (OK, faible, SATURÉ ?). Le détail est écrit dans `analyse.csv` du dossier.
