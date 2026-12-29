# autoSpotify – Setup de l'environnement Spotify (DRM + Audio)

Ce guide décrit la procédure pour configurer un environnement de développement capable de lire du contenu protégé (Spotify Web Player avec DRM Widevine) avec un son fonctionnel dans un conteneur Linux.

## 🚀 Procédure d'installation

Pour configurer l'ensemble du système (dépendances, Google Chrome, Widevine CDM, PulseAudio et le lanceur Spotify), exécutez simplement le script de setup :

```bash
cd /config/Desktop/autoSpotify/
bash setup-spotify.sh
```

### Ce que fait le script :
1. **Dépendances** : Installe `pulseaudio`, `alsa-utils`, `wget`, `curl`, etc.
2. **Navigateur** : Installe **Google Chrome** (pour garantir la compatibilité Widevine).
3. **Widevine CDM** : Récupère et installe le module de déchiffrement Widevine pour permettre la lecture des contenus protégés (DRM).
4. **Audio** : Assure le démarrage de **PulseAudio**.
5. **Lanceur** : Crée un raccourci sur le bureau nommé `Spotify.sh` pour un lancement rapide en mode application.

---

## 🐳 Configuration Docker (docker-compose.yml)

Pour que le son fonctionne, le conteneur **doit** avoir accès au matériel audio du hôte et au serveur PulseAudio.

```yaml
services:
  linux-desktop:
    # ... (image, container_name, etc.)
    devices:
      - /dev/snd:/dev/snd        # Accès matériel ALSA

    group_add:
      - audio                    # Droits d'accès au groupe audio

    volumes:
      - linux_config:/config
      - linux_workspace:/workspace
      - /home/$(whoami)/.config/pulse:/config/.XDG/pulse # Partage du socket PulseAudio
```

---

## 🛠️ Utilisation et vérifications

### 1. Vérifier le son
Une fois le conteneur démarré, vérifiez que PulseAudio voit bien une sortie (sink) réelle :
```bash
docker exec -it linux-desktop pactl list short sinks
```
*Résultat attendu : une ligne commençant par `alsa_output...` (et non `auto_null`).*

### 2. Vérifier le DRM (Widevine)
Lancez le navigateur et allez sur la page de test (si téléchargée par le script) ou testez directement Spotify.
* Résultat attendu : Spotify se charge et la musique joue sans erreur DRM.

### 3. Lancement rapide de Spotify
Utilisez le lanceur créé sur le bureau :
```bash
~/Desktop/Spotify.sh
```
Ou via le terminal :
```bash
google-chrome --no-sandbox --app=https://open.spotify.com/
```

---
*Note : Si le son est grisé dans Chrome, utilisez le gestionnaire de tâches (`Shift+Esc`) et changez la destination vers la sortie ALSA détectée.*