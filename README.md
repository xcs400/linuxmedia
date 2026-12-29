# linuxmedia

Bureau Linux (webtop) avec Google Chrome et Spotify, persistant entre les déploiements.

## Utilisation

    cp .env.example .env     # puis définir PASSWORD
    docker compose build
    docker compose up -d

Les paquets sont installés dans l'image. Le lanceur Spotify et le profil Chrome sont dans le volume `linux_config`, donc un `up -d`, un `pull` ou une recréation du conteneur ne demande plus de relancer de script.

Widevine : au premier lancement de Chrome, ouvrir `chrome://components` et lancer « Vérifier la mise à jour » sur Widevine.
