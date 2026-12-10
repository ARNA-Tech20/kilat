"""Kilat ⚡ — Pengurus Muat Turun Pantas.
Jalankan:  python kilat.py
UI moden (HTML) dipaparkan dalam tetingkap sendiri melalui pywebview (Edge WebView2).
"""
import base64
import json
import os
import secrets
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BASE = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)
import engine  # noqa: E402
import extras  # noqa: E402
import torrent  # noqa: E402,F401
import upnp  # noqa: E402
import post  # noqa: E402
import grab  # noqa: E402
import cloud  # noqa: E402
import remote  # noqa: E402
import telegram_bot  # noqa: E402
import tray  # noqa: E402
from engine import Manager  # noqa: E402

APP = "Kilat"
DATA_DIR = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), APP)
TOKEN = secrets.token_hex(16)
MGR = None
WINDOW = None
TRAY_OK = False
QUITTING = False


def open_path(p):
    if sys.platform.startswith("win"):
        os.startfile(p)  # noqa
    elif sys.platform == "darwin":
        subprocess.Popen(["open", p])
    else:
        subprocess.Popen(["xdg-open", p])


def reveal(path):
    if sys.platform.startswith("win") and path and os.path.exists(path):
        subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
    else:
        open_path(os.path.dirname(path) if path and os.path.isfile(path) else path)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    # --- utiliti
    def _send(self, code, body, ctype="application/json", cors=False):
        if not isinstance(body, (bytes, bytearray)):
            body = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if cors:
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()
        self.wfile.write(body)

    def _json(self):
        n = int(self.headers.get("Content-Length", 0) or 0)
        return json.loads(self.rfile.read(n) or b"{}") if n else {}

    def _authed(self):
        return self.headers.get("X-Kilat-Token") == TOKEN

    # --- laluan
    def do_OPTIONS(self):
        self._send(204, b"", cors=True)

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        if u.path in ("/", "/index.html"):
            html = open(os.path.join(BASE, "ui", "index.html"), encoding="utf-8").read()
            return self._send(200, html.replace("__TOKEN__", TOKEN).encode(), "text/html; charset=utf-8")
        if u.path == "/ping":
            return self._send(200, {"app": APP, "ok": True}, cors=True)
        if u.path == "/api/state":
            if not self._authed():
                return self._send(403, {"ok": False})
            q = urllib.parse.parse_qs(u.query)
            sel = (q.get("sel") or [""])[0]
            with MGR.lock:
                items = [d.info(detail=(d.id == sel)) for d in MGR.downloads]
                pending = list(MGR.pending)
            total = sum(i["speed"] for i in items)
            return self._send(200, {"downloads": items, "pending": pending, "settings": MGR.settings,
                                    "tools": extras.tools_status(), "total_speed": total,
                                    "upnp": upnp.STATE, "windows": sys.platform.startswith("win"),
                                    "remote": {"running": remote.STATE["running"], "error": remote.STATE["error"]},
                                    "telegram": dict(telegram_bot.STATE, paired=len(MGR.settings.get("tg_chats", [])),
                                                     pair=MGR.settings.get("tg_pair", "")),
                                    "tray": TRAY_OK, "has7z": bool(post.find_7z()),
                                    "active": sum(1 for i in items if i["status"] == "memuat")})
        self._send(404, {"ok": False})

    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        try:
            data = self._json()
        except Exception:
            return self._send(400, {"ok": False})

        if u.path == "/add":  # dari extension pelayar -> tunggu pengesahan pengguna
            url = data.get("url", "")
            if not valid_target(url):
                return self._send(400, {"ok": False}, cors=True)
            h = {}
            if data.get("referrer"):
                h["Referer"] = data["referrer"]
            if data.get("cookies"):
                h["Cookie"] = data["cookies"]
            p = {"id": str(time.time()), "url": url, "source": "pelayar",
                 "filename": data.get("filename", ""), "headers": h}
            with MGR.lock:
                MGR.pending.append(p)
            threading.Thread(target=match_pending, args=(p,), daemon=True).start()
            bring_front()
            return self._send(200, {"ok": True}, cors=True)

        if not self._authed():
            return self._send(403, {"ok": False})

        if u.path == "/api/add":
            urls = [x.strip() for x in data.get("url", "").split() if x.strip()]
            if not urls or not all(valid_target(x) for x in urls):
                return self._send(400, {"ok": False, "error": "Pautan tidak sah"})
            mirrors = urls[1:] + [m.strip() for m in data.get("mirrors", []) if m.strip()]
            headers = data.get("headers") or {}
            pid = data.get("pending_id")
            if pid:
                with MGR.lock:
                    p = next((x for x in MGR.pending if x["id"] == pid), None)
                    if p:
                        headers = p.get("headers") or headers
                        MGR.pending.remove(p)
            dl = MGR.add(urls[0], data.get("folder") or None, data.get("filename") or None, headers,
                         mirrors, data.get("engine", "auto"), data.get("start", True),
                         expect_hash=data.get("expect_hash", ""))
            return self._send(200, {"ok": True, "id": dl.id, "engine": dl.engine})

        if u.path == "/api/batch":          # (#8) pukal
            urls = grab.expand("\n".join(data.get("urls") or []))
            if not urls:
                return self._send(400, {"ok": False, "error": "Tiada pautan sah"})
            folder = data.get("folder") or None
            if data.get("subfolder"):
                folder = os.path.join(folder or MGR.settings["folder"], engine.safe_name(data["subfolder"]))
            extra = {"torrent_pick_files": False}
            ids = [MGR.add(x, folder, None, {}, [], data.get("engine", "auto"), data.get("start", True),
                           extra_opts=extra).id for x in urls]
            return self._send(200, {"ok": True, "count": len(ids)})

        if u.path == "/api/expand":
            return self._send(200, {"ok": True, "urls": grab.expand(data.get("text", ""))[:5000]})

        if u.path == "/api/grab":           # (#9) penangkap laman
            try:
                r = grab.grab(data.get("url", ""), data.get("exts") or None, int(data.get("depth", 0)),
                              bool(data.get("same_domain", True)))
                return self._send(200, {"ok": True, **r})
            except Exception as e:
                return self._send(200, {"ok": False, "error": str(e)[:200]})

        if u.path == "/api/playlist":       # (#10)
            try:
                return self._send(200, {"ok": True, **grab.playlist(data.get("url", ""))})
            except Exception as e:
                return self._send(200, {"ok": False, "error": str(e)[:200]})

        if u.path == "/api/refresh":        # (#2) segar pautan
            dl = MGR.get(data.get("id", ""))
            if not dl:
                return self._send(404, {"ok": False})
            try:
                dl.refresh(data.get("url", "").strip())
                if data.get("pending_id"):
                    with MGR.lock:
                        MGR.pending = [p for p in MGR.pending if p["id"] != data["pending_id"]]
                MGR.tick()
                MGR.save()
                return self._send(200, {"ok": True})
            except Exception as e:
                return self._send(200, {"ok": False, "error": str(e)[:200]})

        if u.path == "/api/hash":           # (#13)
            dl = MGR.get(data.get("id", ""))
            if not dl or not dl.path or not os.path.isfile(dl.path):
                return self._send(200, {"ok": False, "error": "Fail tidak dijumpai"})
            if data.get("expected") is not None:
                dl.expect_hash = data.get("expected", "")

            def job():
                try:
                    post.verify(dl, dl.expect_hash)
                    dl.post_note = ("✔ checksum sepadan" if dl.hash["ok"] else
                                    "✘ CHECKSUM TIDAK SEPADAN" if dl.hash["ok"] is False else "")
                except Exception as e:
                    dl.post_note = "⚠ " + str(e)[:120]
                MGR.save()
            threading.Thread(target=job, daemon=True).start()
            return self._send(200, {"ok": True})

        if u.path == "/api/remote":         # (#14)
            if "on" in data:
                MGR.settings["remote"] = bool(data["on"])
                remote.start(MGR) if MGR.settings["remote"] else remote.stop()
            if data.get("reset"):
                remote.ensure_creds(MGR, reset=True)
            MGR.save()
            return self._send(200, {"ok": True, **remote.info(MGR)})

        if u.path == "/api/telegram":       # (#15)
            if "token" in data:
                MGR.settings["tg_token"] = data["token"].strip()
                telegram_bot.poke()
            if data.get("unpair"):
                MGR.settings["tg_chats"] = []
            MGR.save()
            return self._send(200, {"ok": True})

        if u.path == "/api/dismiss":
            with MGR.lock:
                MGR.pending = [p for p in MGR.pending if p["id"] != data.get("id")]
            return self._send(200, {"ok": True})

        if u.path == "/api/action":
            do_action(data.get("action"), data.get("ids") or [])
            return self._send(200, {"ok": True})

        if u.path == "/api/settings":
            s = MGR.settings
            for k in ("folder", "engine", "video_quality", "seed_mode", "subs_langs"):
                if k in data:
                    s[k] = str(data[k])
            for k in ("autotune", "multi_ip", "replace_slow", "clipboard", "torrent_pick_files",
                      "torrent_preview", "trackers", "upnp", "subs", "subs_embed", "categorize",
                      "auto_extract", "delete_archive", "tray_on_close", "notify"):
                if k in data:
                    s[k] = bool(data[k])
            if "max_conns" in data:
                s["max_conns"] = max(1, min(32, int(data["max_conns"])))
            if "max_parallel" in data:
                s["max_parallel"] = max(1, min(10, int(data["max_parallel"])))
            old_port = s.get("bt_port")
            if "bt_port" in data:
                s["bt_port"] = max(1024, min(65535, int(data["bt_port"])))
            if s.get("upnp") and (old_port != s["bt_port"] or upnp.STATE["status"] in ("belum", "gagal")):
                threading.Thread(target=upnp.open_port, args=(int(s["bt_port"]),), daemon=True).start()
            MGR.save()
            return self._send(200, {"ok": True, "settings": s})

        if u.path == "/api/torrent_files":
            dl = MGR.get(data.get("id", ""))
            if dl is None or not hasattr(dl, "choose"):
                return self._send(404, {"ok": False})
            dl.choose(data.get("selected") or [f["index"] for f in dl.files])
            return self._send(200, {"ok": True})

        if u.path == "/api/add_torrent":
            try:
                raw = base64.b64decode(data.get("data", ""))
                if not raw.startswith(b"d"):
                    raise ValueError
            except Exception:
                return self._send(400, {"ok": False, "error": "Bukan fail .torrent yang sah"})
            tdir = os.path.join(DATA_DIR, "torrents")
            os.makedirs(tdir, exist_ok=True)
            name = engine.safe_name(os.path.basename(data.get("name") or "fail.torrent"))
            path = os.path.join(tdir, f"{int(time.time()*1000)}_{name}")
            with open(path, "wb") as f:
                f.write(raw)
            dl = MGR.add(Path(path).as_uri(), data.get("folder") or None, None, {}, [], "torrent",
                         data.get("start", True))
            return self._send(200, {"ok": True, "id": dl.id, "engine": dl.engine})

        if u.path == "/api/upnp":
            threading.Thread(target=upnp.open_port, args=(int(MGR.settings["bt_port"]),), daemon=True).start()
            return self._send(200, {"ok": True})

        if u.path == "/api/register_handlers":
            ok, msg = register_handlers()
            return self._send(200, {"ok": ok, "message": msg})

        if u.path == "/api/pickfolder":
            folder = None
            if WINDOW is not None:
                try:
                    import webview
                    r = WINDOW.create_file_dialog(webview.FOLDER_DIALOG, directory=MGR.settings["folder"])
                    folder = r[0] if r else None
                except Exception:
                    folder = None
            return self._send(200, {"ok": True, "folder": folder})

        self._send(404, {"ok": False})


def do_action(act, ids):
    items = [d for d in (MGR.get(i) for i in ids) if d]
    if act == "pause_all":
        items = [d for d in MGR.downloads if d.status in ("memuat", "menunggu")]
        act = "pause"
    if act == "resume_all":
        items = [d for d in MGR.downloads if d.status in ("dijeda", "ralat")]
        act = "resume"
    if act == "clear_done":
        for d in [d for d in MGR.downloads if d.status == "siap"]:
            MGR.remove(d)
    for d in items:
        if act == "pause":
            d.pause()
        elif act == "resume" and d.status in ("dijeda", "ralat"):
            d.status = "menunggu"
        elif act in ("remove", "delete"):
            MGR.remove(d, delete_file=(act == "delete"))
        elif act == "open" and d.path and os.path.exists(d.path):
            open_path(d.path)
        elif act == "folder":
            reveal(d.path if d.path and os.path.exists(d.path) else d.folder)
        elif act == "open_extracted" and d.extracted and os.path.isdir(d.extracted):
            open_path(d.extracted)
    if act == "open_default":
        os.makedirs(MGR.settings["folder"], exist_ok=True)
        open_path(MGR.settings["folder"])
    MGR.tick()
    MGR.save()


def add_from_phone(url, source, tg_chat=None):
    """Tambah dari telefon / Telegram: tiada dialog, torrent ambil semua fail."""
    url = (url or "").strip()
    if not valid_target(url):
        raise ValueError("Pautan tidak sah")
    dl = MGR.add(url, None, None, {}, [], "auto", True, source=source,
                 extra_opts={"torrent_pick_files": False}, tg_chat=tg_chat)
    return {"ok": True, "id": dl.id, "name": dl.filename or url[:80]}


def add_torrent_bytes(name, raw, tg_chat=None):
    tdir = os.path.join(DATA_DIR, "torrents")
    os.makedirs(tdir, exist_ok=True)
    path = os.path.join(tdir, f"{int(time.time()*1000)}_{engine.safe_name(name)}")
    with open(path, "wb") as f:
        f.write(raw)
    dl = MGR.add(Path(path).as_uri(), None, None, {}, [], "torrent", True, source="telegram",
                 extra_opts={"torrent_pick_files": False}, tg_chat=tg_chat)
    return {"ok": True, "id": dl.id, "name": dl.filename}


def phone_state():
    with MGR.lock:
        items = [{k: v for k, v in d.info().items() if k in (
            "id", "name", "size", "done", "progress", "speed", "eta", "status", "error", "category", "kind")}
            for d in MGR.downloads[:80]]
    return {"downloads": items, "total_speed": sum(i["speed"] for i in items)}


def status_text():
    act = [d for d in MGR.downloads if d.status in ("memuat", "menunggu", "seed", "pilih")]
    if not act:
        done = sum(1 for d in MGR.downloads if d.status == "siap")
        return f"Tiada muat turun aktif. ({done} siap dalam senarai)"
    lines = []
    for d in act[:15]:
        i = d.info()
        pct = f"{i['progress']*100:.0f}%" if i["size"] else engine.human_size(i["done"])
        lines.append(f"• {(d.filename or d.url)[:40]} — {pct}, {engine.human_size(i['speed'])}/s")
    tot = sum(d.info()["speed"] for d in act)
    return f"⚡ {len(act)} aktif · {engine.human_size(tot)}/s\n" + "\n".join(lines)


def match_pending(p):
    """(#2) Jika pautan baharu dari pelayar ialah fail yang sama dengan muat turun yang gagal/dijeda,
    tawarkan untuk sambung menggunakan pautan ini."""
    try:
        info = engine.probe(p["url"], p.get("headers") or {})
    except Exception:
        return
    p["size"], p["name"] = info.get("size"), info.get("filename")
    for d in MGR.downloads:
        if d.engine in ("kilat", "aria2") and d.status in ("ralat", "dijeda") and d.size and \
                d.size == info.get("size") and d.downloaded > 0:
            same_name = (d.filename or "").split(" (")[0].rsplit(".", 1)[0] == (info.get("filename") or "").rsplit(".", 1)[0]
            p["match"] = {"id": d.id, "name": d.filename, "progress": d.progress, "same_name": same_name}
            if same_name:
                break


def events():
    """Notifikasi (dulang Windows + Telegram) bila muat turun siap / gagal."""
    while True:
        time.sleep(1)
        try:
            act = [d for d in MGR.downloads if d.status in ("memuat", "seed")]
            tray.set_tooltip(f"Kilat — {len(act)} aktif · {engine.human_size(sum(d.speed for d in act))}/s"
                             if act else "Kilat — tiada muat turun aktif")
            for d in list(MGR.downloads):
                if d.notified:
                    if d.status not in ("siap", "ralat"):
                        d.notified = False          # disambung semula
                    continue
                if d.status == "siap" and d.post_done:
                    d.notified = True
                    if MGR.settings.get("notify"):
                        extra = " · ⚠ checksum tidak sepadan" if d.hash and d.hash.get("ok") is False else ""
                        tray.notify("✅ Muat turun siap", f"{d.filename}\n{engine.human_size(d.size)}"
                                    + (f" → {d.category}" if d.category else "") + extra)
                    if telegram_bot.BOT:
                        telegram_bot.BOT.notify(d, True)
                elif d.status == "ralat":
                    d.notified = True
                    if MGR.settings.get("notify"):
                        tray.notify("❌ Muat turun gagal", f"{d.filename or d.url[:60]}\n{d.error[:120]}")
                    if telegram_bot.BOT:
                        telegram_bot.BOT.notify(d, False)
        except Exception:
            pass


def valid_target(url):
    u = url.lower()
    return (u.startswith(("http://", "https://", "magnet:?"))
            or (u.startswith("file:") and u.endswith(".torrent")))


def register_handlers():
    """Jadikan Kilat pembuka pautan magnet: dan fail .torrent (Windows, untuk pengguna semasa)."""
    if not sys.platform.startswith("win"):
        return False, "Hanya untuk Windows"
    import winreg
    if getattr(sys, "frozen", False):
        cmd = f'"{sys.executable}" "%1"'
        icon = sys.executable
    else:
        pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
        cmd = f'"{pyw}" "{os.path.abspath(__file__)}" "%1"'
        icon = os.path.join(BASE, "kilat.ico")
    root = winreg.HKEY_CURRENT_USER
    try:
        with winreg.CreateKey(root, r"Software\Classes\magnet") as k:
            winreg.SetValueEx(k, "", 0, winreg.REG_SZ, "URL:Magnet Link")
            winreg.SetValueEx(k, "URL Protocol", 0, winreg.REG_SZ, "")
        with winreg.CreateKey(root, r"Software\Classes\magnet\DefaultIcon") as k:
            winreg.SetValueEx(k, "", 0, winreg.REG_SZ, icon)
        with winreg.CreateKey(root, r"Software\Classes\magnet\shell\open\command") as k:
            winreg.SetValueEx(k, "", 0, winreg.REG_SZ, cmd)
        with winreg.CreateKey(root, r"Software\Classes\Kilat.Torrent") as k:
            winreg.SetValueEx(k, "", 0, winreg.REG_SZ, "Fail Torrent (Kilat)")
        with winreg.CreateKey(root, r"Software\Classes\Kilat.Torrent\DefaultIcon") as k:
            winreg.SetValueEx(k, "", 0, winreg.REG_SZ, icon)
        with winreg.CreateKey(root, r"Software\Classes\Kilat.Torrent\shell\open\command") as k:
            winreg.SetValueEx(k, "", 0, winreg.REG_SZ, cmd)
        with winreg.CreateKey(root, r"Software\Classes\.torrent") as k:
            winreg.SetValueEx(k, "", 0, winreg.REG_SZ, "Kilat.Torrent")
        try:
            import ctypes
            ctypes.windll.shell32.SHChangeNotify(0x08000000, 0, None, None)
        except Exception:
            pass
        return True, "Kilat kini membuka pautan magnet dan fail .torrent"
    except OSError as e:
        return False, str(e)


def launch_targets():
    """Pautan magnet / fail .torrent yang dihantar oleh Windows semasa Kilat dibuka."""
    out = []
    for a in sys.argv[1:]:
        if a.lower().startswith("magnet:?"):
            out.append(a)
        elif a.lower().endswith(".torrent") and os.path.exists(a):
            out.append(Path(os.path.abspath(a)).as_uri())
    return out


def bring_front():
    if WINDOW is not None:
        try:
            WINDOW.restore()
            WINDOW.show()
        except Exception:
            pass


def scheduler():
    n = 0
    while True:
        time.sleep(0.5)
        n += 1
        try:
            MGR.tick()
            if n % 10 == 0:
                MGR.save()
        except Exception:
            pass


NOPROXY = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def already_running(port):
    try:
        with NOPROXY.open(f"http://127.0.0.1:{port}/ping", timeout=1) as r:
            return b"Kilat" in r.read()
    except Exception:
        return False


def shutdown():
    for d in MGR.downloads:
        if d.status in ("memuat", "menunggu", "pilih", "seed"):
            d.pause()
    for d in MGR.downloads:
        if d._thread:
            d._thread.join(4)
    MGR.save()
    torrent.Daemon.stop()
    upnp.close_ports()
    remote.stop()
    tray.stop()


def main():
    global MGR, WINDOW, TRAY_OK
    MGR = Manager(DATA_DIR)
    port = int(MGR.settings.get("port", 9614))
    targets = launch_targets()
    if already_running(port):
        for t in targets:   # hantar ke Kilat yang sedang berjalan
            try:
                NOPROXY.open(urllib.request.Request(f"http://127.0.0.1:{port}/add",
                             data=json.dumps({"url": t}).encode(),
                             headers={"Content-Type": "application/json"}), timeout=3)
            except Exception:
                pass
        if not targets:
            webbrowser.open(f"http://127.0.0.1:{port}/")
        return
    for t in targets:
        MGR.pending.append({"id": str(time.time()), "url": t, "source": "pelayar", "filename": "", "headers": {}})
    if MGR.settings.get("upnp"):
        threading.Thread(target=upnp.open_port, args=(int(MGR.settings["bt_port"]),), daemon=True).start()
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    threading.Thread(target=scheduler, daemon=True).start()
    threading.Thread(target=extras.watch_clipboard, args=(MGR,), daemon=True).start()
    threading.Thread(target=events, daemon=True).start()
    remote.HOOKS.update(state=phone_state, add=add_from_phone, action=do_action)
    telegram_bot.HOOKS.update(add=add_from_phone, add_torrent=add_torrent_bytes, action=do_action,
                              status_text=status_text)
    telegram_bot.start(MGR)
    if MGR.settings.get("remote"):
        remote.start(MGR)
    url = f"http://127.0.0.1:{port}/"
    if "--server" in sys.argv:          # mod tanpa tetingkap (untuk ujian)
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            shutdown()
        return
    try:
        import webview
        WINDOW = webview.create_window("Kilat — Pengurus Muat Turun", url, width=1240, height=780,
                                       min_size=(940, 600), background_color="#0B0C0E")

        def on_closing():
            # tutup tetingkap = sembunyi ke dulang (muat turun diteruskan)
            if TRAY_OK and MGR.settings.get("tray_on_close") and not QUITTING:
                WINDOW.hide()
                tray.notify("Kilat masih berjalan", "Muat turun diteruskan di latar. Klik ikon ⚡ untuk buka.")
                return False
            return True
        WINDOW.events.closing += on_closing

        def quit_app():
            global QUITTING
            QUITTING = True
            tray.stop()
            WINDOW.destroy()
        TRAY_OK = tray.start(BASE, on_open=lambda: (WINDOW.show(), WINDOW.restore()),
                             on_pause_all=lambda: do_action("pause_all", []),
                             on_resume_all=lambda: do_action("resume_all", []), on_quit=quit_app)
        webview.start()
    except ImportError:
        # tiada pywebview: buka sebagai tetingkap "app" Edge/Chrome
        for b in ("msedge", "chrome", "google-chrome", "chromium"):
            exe = shutil.which(b)
            if exe:
                subprocess.Popen([exe, f"--app={url}", "--window-size=1240,780"])
                break
        else:
            webbrowser.open(url)
        print("Kilat berjalan di", url, "— tutup tetingkap ini untuk keluar.")
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            pass
    shutdown()


if __name__ == "__main__":
    main()
