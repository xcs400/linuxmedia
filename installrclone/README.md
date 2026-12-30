# Installation et sauvegarde rclone

Ce répertoire contient les scripts pour installer **rclone**, le configurer vers le NAS Freebox et sauvegarder automatiquement `/config/recordings/` dès qu'une modification est détectée.

## Fichiers

| Script | Rôle |
|--------|------|
| `install-rclone.sh` | Installe rclone via `apt` |
| `setup-rclone.sh` | Crée le remote SMB `nas` vers `smb://192.168.1.254/freebox/` |
| `backup-to-nas.sh` | Sauvegarde `/config/recordings/` vers `nas:freebox/linuxmedia/recordings` |
| `watch-recordings.sh` | Surveille `/config/recordings/` et lance le backup automatiquement |
| `start-background.sh` | Lance l'installation complète + watcher en arrière-plan |
| `stop-background.sh` | Arrête le watcher |

## Premier lancement

```bash
cd /config/linuxmedia/installrclone
bash start-background.sh
```

Cela :
1. Installe rclone s'il est absent
2. Crée la config `~/.config/rclone/rclone.conf` (remote `nas`)
3. Fait une première sauvegarde immédiate de `/config/recordings/`
4. Lance `watch-recordings.sh` en arrière-plan (surveillance continue)

## Sauvegarde manuelle

```bash
bash /config/linuxmedia/installrclone/backup-to-nas.sh
```

## Arrêter / redémarrer le watcher

```bash
# Arrêter
bash /config/linuxmedia/installrclone/stop-background.sh

# Redémarrer
nohup bash /config/linuxmedia/installrclone/watch-recordings.sh &
```

## Logs

- `/config/recordings/rclone-backup.log` : historique des sauvegardes
- `/config/recordings/rclone-watch.log` : historique du watcher

## Détails techniques

- Le remote `nas` pointe vers `192.168.1.254` (user `freebox`, mot de passe chiffré par rclone).
- Le backup ignore les fichiers de moins de 120s (`--min-age 120s`) pour éviter de copier un MP3 encore en cours d'enregistrement.
- Les fichiers `(incomplet)` et le dossier `covers/` sont exclus.
- Le watcher utilise `inotifywait` si disponible, sinon un polling toutes les 60 secondes.
