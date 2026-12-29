#!/usr/bin/env python3
"""
stream-audio.py : diffuse le son PulseAudio sur le réseau local en MP3.

Un seul processus ffmpeg lit la source audio et envoie le MP3 sur sa sortie.
Un serveur HTTP distribue ce flux à tous les clients connectés en même temps.
Chaque client a sa propre file : un client lent ou déconnecté ne bloque pas les autres.

Écoute : http://IP_DU_SERVEUR:PORT/stream.mp3
"""
import http.server
import os
import queue
import signal
import socketserver
import subprocess
import sys
import threading
import time

PORT = int(os.environ.get("STREAM_PORT", "8090"))
SOURCE = os.environ.get("STREAM_SOURCE", "output.monitor")
BITRATE = os.environ.get("STREAM_BITRATE", "192k")
TEST = os.environ.get("STREAM_TEST") == "1"  # source de test (bip) pour vérifier sans le son du bureau
CHUNK = 4096
QUEUE_SIZE = 256  # environ 1 Mo de tampon par client (~40 s d'audio à 192 kbps)

clients = set()
clients_lock = threading.Lock()
stop_event = threading.Event()
current_proc = None


def log(msg):
    print(f"[stream-audio] {msg}", flush=True)


def ffmpeg_command():
    if TEST:
        source_args = ["-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000"]
    else:
        source_args = ["-f", "pulse", "-thread_queue_size", "512", "-i", SOURCE]
    # aresample=async=1 recale les horodatages sur l'horloge du flux : évite les
    # avertissements "non monotonically increasing dts" du muxer MP3.
    return ["ffmpeg", "-hide_banner", "-loglevel", "error", *source_args,
            "-af", "aresample=async=1", "-ac", "2", "-c:a", "libmp3lame", "-b:a", BITRATE,
            "-f", "mp3", "pipe:1"]


def push(chunk):
    with clients_lock:
        for q in list(clients):
            try:
                q.put_nowait(chunk)
            except queue.Full:
                # Client trop lent : on abandonne le plus ancien morceau pour rester à jour
                try:
                    q.get_nowait()
                except queue.Empty:
                    pass
                try:
                    q.put_nowait(chunk)
                except queue.Full:
                    pass


def end_streams():
    with clients_lock:
        for q in list(clients):
            try:
                q.put_nowait(None)
            except queue.Full:
                pass


def encoder_loop():
    global current_proc
    while not stop_event.is_set():
        log("Démarrage de l'encodage MP3")
        try:
            current_proc = subprocess.Popen(ffmpeg_command(), stdout=subprocess.PIPE)
        except FileNotFoundError:
            log("ffmpeg introuvable")
            stop_event.wait(5)
            continue
        fd = current_proc.stdout.fileno()
        while True:
            data = os.read(fd, CHUNK)
            if not data:
                break
            push(data)
        current_proc.wait()
        log(f"ffmpeg arrêté (code {current_proc.returncode}), nouvelle tentative dans 2 s")
        stop_event.wait(2)


class Handler(http.server.BaseHTTPRequestHandler):
    server_version = "stream-audio"

    def _headers(self):
        self.send_response(200)
        self.send_header("Content-Type", "audio/mpeg")
        self.send_header("Cache-Control", "no-cache, no-store")
        self.send_header("Connection", "close")
        self.end_headers()

    def do_HEAD(self):
        if self.path.split("?")[0] not in ("/", "/stream.mp3"):
            self.send_error(404)
            return
        self._headers()

    def do_GET(self):
        if self.path.split("?")[0] not in ("/", "/stream.mp3"):
            self.send_error(404)
            return
        q = queue.Queue(maxsize=QUEUE_SIZE)
        with clients_lock:
            clients.add(q)
        log(f"Client connecté : {self.client_address[0]}")
        try:
            self._headers()
            while True:
                chunk = q.get()
                if chunk is None:
                    break
                self.wfile.write(chunk)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            with clients_lock:
                clients.discard(q)
            log(f"Client déconnecté : {self.client_address[0]}")

    def log_message(self, *args):
        pass  # silence les logs HTTP par défaut


class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def shutdown(*_):
    stop_event.set()
    end_streams()
    if current_proc and current_proc.poll() is None:
        current_proc.terminate()
    log("Arrêt")
    sys.exit(0)


def main():
    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)
    threading.Thread(target=encoder_loop, daemon=True).start()
    httpd = Server(("0.0.0.0", PORT), Handler)
    log(f"Flux prêt sur le port {PORT} : /stream.mp3 (plusieurs clients possibles)")
    httpd.serve_forever()


if __name__ == "__main__":
    main()
