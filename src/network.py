import threading
import socket
import json
import time
import http.server
import socketserver
import requests
import logging
import io
import wave
import numpy as np
from .config import SAMPLE_RATE

PORT = 5000
DISCOVERY_PORT = 5001
DISCOVERY_MSG = b"VOICE_INPUTTER_DISCOVERY"

class NetworkManager:
    def __init__(self, transcriber, logger, on_request=None):
        self.transcriber = transcriber
        # on_request(client_ip, ok, text_or_error): called after each LAN request.
        self.on_request = on_request
        self.logger = logger
        self.peers = {} # ip -> last_seen
        self.server_thread = None
        self.httpd = None
        self.discovery_thread = None
        self.running = False
        
        # Determine local IP
        self.local_ip = self.get_local_ip()

    def get_local_ip(self):
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
            s.close()
            return ip
        except:
            return "127.0.0.1"

    def start(self):
        self.running = True
        self.start_server()
        self.start_discovery()

    def stop(self):
        self.running = False
        # Server stop is tricky with socketserver, usually shutdown()
        if self.httpd: self.httpd.shutdown()

    # --- HTTP Server ---
    def start_server(self):
        handler = RequestHandlerFactory(self.transcriber, self.logger, self.on_request)
        self.httpd = ThreadedHTTPServer(("0.0.0.0", PORT), handler)
        self.server_thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.server_thread.start()
        self.logger.info(f"Network Server started on {self.local_ip}:{PORT}")

    # --- Discovery ---
    def start_discovery(self):
        self.discovery_thread = threading.Thread(target=self.discovery_loop, daemon=True)
        self.discovery_thread.start()

    def discovery_loop(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.bind(("", DISCOVERY_PORT))
        sock.settimeout(2.0)

        last_broadcast = 0
        
        while self.running:
            # Broadcast existence
            if time.time() - last_broadcast > 5.0:
                try:
                    msg = json.dumps({"ip": self.local_ip, "port": PORT}).encode()
                    sock.sendto(msg, ("<broadcast>", DISCOVERY_PORT))
                    last_broadcast = time.time()
                except Exception as e:
                    pass # Network might be down

            # Listen for others
            try:
                data, addr = sock.recvfrom(1024)
                if addr[0] == self.local_ip: continue # Ignore self
                
                try:
                    info = json.loads(data.decode())
                    self.peers[info['ip']] = time.time()
                except: pass
            except socket.timeout:
                pass
            
            # Cleanup old peers (30s timeout)
            now = time.time()
            self.peers = {ip: t for ip, t in self.peers.items() if now - t < 30}

    # --- Client ---
    def get_peers(self):
        return list(self.peers.keys())

    def send_audio_file(self, target_ip, filename):
        try:
            url = f"http://{target_ip}:{PORT}/transcribe"
            with open(filename, 'rb') as f:
                files = {"file": ("audio.wav", f, "audio/wav")}
                resp = requests.post(url, files=files, timeout=30)
            
            if resp.status_code == 200:
                return resp.text
            else:
                self.logger.error(f"Network error: {resp.status_code} - {resp.text}")
                return None
        except Exception as e:
            self.logger.error(f"Network send error: {e}")
            return None

    def send_audio(self, target_ip, audio_data):
        # Convert audio_data (list of numpy arrays) to bytes
        try:
            audio_array = np.concatenate(audio_data, axis=0)
            audio_int16 = (audio_array * 32767).astype(np.int16)
            
            # Create WAV in memory
            bio = io.BytesIO()
            with wave.open(bio, 'wb') as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(SAMPLE_RATE)
                wf.writeframes(audio_int16.tobytes())
            bio.seek(0)
            
            # Post
            url = f"http://{target_ip}:{PORT}/transcribe"
            files = {"file": ("audio.wav", bio, "audio/wav")}
            resp = requests.post(url, files=files, timeout=30)
            
            if resp.status_code == 200:
                return resp.text
            else:
                return None
        except Exception as e:
            self.logger.error(f"Network send error: {e}")
            return None

class ThreadedHTTPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    pass

def _multipart_file(body, content_type):
    """Return the bytes of the first uploaded file in a multipart/form-data body."""
    if "boundary=" not in content_type:
        return None
    boundary = b"--" + content_type.split("boundary=", 1)[1].strip().strip('"').encode()
    for part in body.split(boundary):
        header_end = part.find(b"\r\n\r\n")
        if header_end == -1 or b"filename=" not in part[:header_end]:
            continue
        content = part[header_end + 4:]
        # Each part ends with CRLF before the next boundary. Only strip that:
        # stripping every trailing \r, \n or - byte would cut real audio bytes.
        return content[:-2] if content.endswith(b"\r\n") else content
    return None


def RequestHandlerFactory(transcriber, logger, on_request=None):
    def report(ip, ok, text):
        if on_request:
            try:
                on_request(ip, ok, text)
            except Exception:
                pass

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            path = self.path.split("?", 1)[0].rstrip("/")
            # /transcribe: VoiceInputter PCs (multipart upload).
            # .../comfyui/generate-stt: the Android app (raw audio body),
            # e.g. http://<pc>:5000/api/comfyui/generate-stt
            if path != "/transcribe" and not path.endswith("/comfyui/generate-stt"):
                self.send_error(404)
                return
            try:
                length = int(self.headers.get("Content-Length") or 0)
                if length <= 0:
                    self._reply(400, "Empty request: no audio received.")
                    return
                body = self.rfile.read(length)
                content_type = self.headers.get("Content-Type") or ""
                if "multipart/form-data" in content_type:
                    audio = _multipart_file(body, content_type)
                    if not audio:
                        self._reply(400, "No audio file in the upload.")
                        return
                else:
                    audio = body  # raw audio (m4a, wav, ...)

                logger.info(f"LAN transcription request from {self.client_address[0]} ({len(audio)} bytes)")
                text = transcriber.transcribe_bytes(audio)
                if text:
                    self._reply(200, text)
                    report(self.client_address[0], True, text)
                else:
                    detail = getattr(transcriber, "last_error", None) or "No text recognized."
                    self._reply(500, f"Transcription failed: {detail}")
                    report(self.client_address[0], False, detail)
            except Exception as e:
                logger.error(f"Server error: {e}")
                self._reply(500, f"Server error: {e}")

        def _reply(self, code, text):
            data = text.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, format, *args):
            return # Suppress default logging

    return Handler
