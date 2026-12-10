"""Kilat — kawalan jauh dari telefon dalam rangkaian rumah (#14).

Pelayan berasingan pada 0.0.0.0:<remote_port>, hanya hidup bila dihidupkan dalam Tetapan.
Log masuk dengan imbas kod QR (token) atau PIN 6 digit. Cubaan PIN salah disekat.
"""
import json
import os
import secrets
import socket
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

STATE = {"running": False, "port": None, "error": ""}
HOOKS = {}
_srv = None
_fails = {}
BASE = os.path.dirname(os.path.abspath(__file__))


def lan_ips():
    ips = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ips.append(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip not in ips and not ip.startswith("127."):
                ips.append(ip)
    except OSError:
        pass
    return [ip for ip in ips if not ip.startswith("127.")] or ["127.0.0.1"]


def ensure_creds(mgr, reset=False):
    s = mgr.settings
    if reset or not s.get("remote_pin"):
        s["remote_pin"] = f"{secrets.randbelow(10**6):06d}"
    if reset or not s.get("remote_token"):
        s["remote_token"] = secrets.token_urlsafe(24)
    mgr.save()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    mgr = None

    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json"):
        if not isinstance(body, (bytes, bytearray)):
            body = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _authed(self):
        tok = self.headers.get("X-Kilat-Remote", "")
        return bool(tok) and secrets.compare_digest(tok, self.mgr.settings.get("remote_token", ""))

    def _json(self):
        n = int(self.headers.get("Content-Length", 0) or 0)
        return json.loads(self.rfile.read(min(n, 1_000_000)) or b"{}") if n else {}

    def do_GET(self):
        p = urllib.parse.urlparse(self.path).path
        if p in ("/", "/index.html"):
            return self._send(200, open(os.path.join(BASE, "ui", "remote.html"), "rb").read(),
                              "text/html; charset=utf-8")
        if p == "/manifest.webmanifest":
            return self._send(200, {"name": "Kilat", "short_name": "Kilat", "start_url": "/",
                                    "display": "standalone", "background_color": "#0B0C0E",
                                    "theme_color": "#0B0C0E",
                                    "icons": [{"src": "/icon.png", "sizes": "128x128", "type": "image/png"}]},
                              "application/manifest+json")
        if p == "/icon.png":
            return self._send(200, open(os.path.join(BASE, "extension", "icon128.png"), "rb").read(), "image/png")
        if p == "/r/state":
            if not self._authed():
                return self._send(401, {"ok": False})
            return self._send(200, HOOKS["state"]())
        self._send(404, {"ok": False})

    def do_POST(self):
        p = urllib.parse.urlparse(self.path).path
        try:
            data = self._json()
        except Exception:
            return self._send(400, {"ok": False})
        ip = self.client_address[0]
        if p == "/r/login":
            f = _fails.get(ip, [0, 0])
            if f[0] >= 5 and time.time() - f[1] < 60:
                return self._send(429, {"ok": False, "error": "Terlalu banyak cubaan. Tunggu 1 minit."})
            if secrets.compare_digest(str(data.get("pin", "")), self.mgr.settings.get("remote_pin", "")):
                _fails.pop(ip, None)
                return self._send(200, {"ok": True, "token": self.mgr.settings["remote_token"]})
            _fails[ip] = [f[0] + 1 if time.time() - f[1] < 60 else 1, time.time()]
            return self._send(403, {"ok": False, "error": "PIN salah"})
        if not self._authed():
            return self._send(401, {"ok": False})
        if p == "/r/add":
            try:
                return self._send(200, HOOKS["add"](data.get("url", ""), "telefon"))
            except Exception as e:
                return self._send(400, {"ok": False, "error": str(e)[:200]})
        if p == "/r/action":
            HOOKS["action"](data.get("action"), [data.get("id")] if data.get("id") else [])
            return self._send(200, {"ok": True})
        self._send(404, {"ok": False})


def start(mgr):
    global _srv
    stop()
    ensure_creds(mgr)
    Handler.mgr = mgr
    port = int(mgr.settings.get("remote_port", 9615))
    try:
        _srv = ThreadingHTTPServer(("0.0.0.0", port), Handler)
        _srv.daemon_threads = True
        threading.Thread(target=_srv.serve_forever, daemon=True).start()
        STATE.update(running=True, port=port, error="")
    except OSError as e:
        STATE.update(running=False, port=port, error=f"Port {port} tidak dapat dibuka: {e}")


def stop():
    global _srv
    if _srv:
        try:
            _srv.shutdown()
            _srv.server_close()
        except Exception:
            pass
    _srv = None
    STATE.update(running=False)


def info(mgr):
    port = int(mgr.settings.get("remote_port", 9615))
    urls = [f"http://{ip}:{port}/" for ip in lan_ips()]
    qr = ""
    if mgr.settings.get("remote_token"):
        try:
            import qrcode
            import qrcode.image.svg
            img = qrcode.make(urls[0] + "#k=" + mgr.settings["remote_token"],
                              image_factory=qrcode.image.svg.SvgPathImage, box_size=8, border=2)
            qr = img.to_string(encoding="unicode")
        except Exception:
            qr = ""
    return {"running": STATE["running"], "error": STATE["error"], "urls": urls,
            "pin": mgr.settings.get("remote_pin", ""), "qr": qr}
