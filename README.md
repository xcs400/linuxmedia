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

    bash ~/linuxmedia/stream-audio.sh

Écoute depuis un autre appareil : `http://IP_DU_SERVEUR:8090/stream.mp3` (VLC : Média > Ouvrir un flux réseau). Une connexion à la fois.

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

Lance Chromium (Spotify), le flux MP3 (port 8090) et la page de contrôle (port 8091) : `http://IP_DU_SERVEUR:8091/`. Ctrl+C arrête la page et le flux, Chromium reste ouvert.

La liste des titres correspond à la playlist, l'album ou la liste affichée dans la fenêtre Chromium. Un double-clic sur un titre le lance.

La page n'a pas de mot de passe : ne l'expose que sur ton réseau local.
