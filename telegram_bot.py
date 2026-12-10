"""Kilat — bot Telegram peribadi (#15): kongsi pautan dari telefon (di mana-mana sahaja) terus ke PC.

Cara guna: buat bot dengan @BotFather, tampal token dalam Kilat → Tetapan → Telefon,
kemudian hantar kod pasangan kepada bot. Hanya chat yang dipasangkan boleh mengawal Kilat.
"""
import json
import os
import re
import secrets
import threading
import time
import urllib.parse
import urllib.request

from engine import SSL_CTX, human_size

API = os.environ.get("KILAT_TG_API", "https://api.telegram.org")
URL_RE = re.compile(r"(magnet:\?[^\s]+|https?://[^\s<>\"]+)", re.I)
STATE = {"status": "mati", "bot": "", "error": ""}
HOOKS = {}


class Bot(threading.Thread):
    def __init__(self, mgr):
        super().__init__(daemon=True)
        self.mgr = mgr
        self.offset = 0
        self.token = None
        self.wake = threading.Event()

    # ---------- API
    def call(self, method, params=None, timeout=35):
        url = f"{API}/bot{self.token}/{method}"
        data = json.dumps(params or {}).encode()
        req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
        ctx = SSL_CTX if url.startswith("https") else None
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
            out = json.load(r)
        if not out.get("ok"):
            raise IOError(out.get("description", "ralat Telegram"))
        return out["result"]

    def send(self, chat, text):
        try:
            self.call("sendMessage", {"chat_id": chat, "text": text, "disable_web_page_preview": True}, 15)
        except Exception:
            pass

    # ---------- gelung utama
    def run(self):
        while True:
            tok = (self.mgr.settings.get("tg_token") or "").strip()
            if not tok:
                STATE.update(status="mati", bot="", error="")
                self.wake.wait(3)
                self.wake.clear()
                continue
            if tok != self.token:
                self.token, self.offset = tok, 0
                try:
                    me = self.call("getMe", timeout=15)
                    STATE.update(status="hidup", bot=me.get("username", ""), error="")
                    if not self.mgr.settings.get("tg_pair"):
                        self.mgr.settings["tg_pair"] = f"{secrets.randbelow(10**6):06d}"
                        self.mgr.save()
                except Exception as e:
                    STATE.update(status="ralat", error=f"Token tidak sah atau tiada internet: {str(e)[:120]}")
                    self.token = None
                    self.wake.wait(20)
                    self.wake.clear()
                    continue
            try:
                ups = self.call("getUpdates", {"offset": self.offset, "timeout": 25,
                                               "allowed_updates": ["message"]})
                STATE["error"] = ""
            except Exception as e:
                STATE["error"] = str(e)[:120]
                time.sleep(5)
                continue
            for u in ups:
                self.offset = u["update_id"] + 1
                try:
                    self.handle(u.get("message") or {})
                except Exception as e:
                    chat = (u.get("message") or {}).get("chat", {}).get("id")
                    if chat:
                        self.send(chat, f"⚠️ {str(e)[:200]}")

    # ---------- mesej
    def handle(self, msg):
        chat = msg.get("chat", {}).get("id")
        if not chat:
            return
        text = (msg.get("text") or msg.get("caption") or "").strip()
        chats = self.mgr.settings.setdefault("tg_chats", [])
        if chat not in chats:
            code = re.sub(r"\D", "", text)
            if code and code == self.mgr.settings.get("tg_pair"):
                chats.append(chat)
                self.mgr.settings["tg_pair"] = f"{secrets.randbelow(10**6):06d}"   # kod sekali guna
                self.mgr.save()
                self.send(chat, "⚡ Dipasangkan dengan Kilat!\n\nKongsi atau tampal pautan fail, video YouTube, "
                                "magnet atau fail .torrent ke sini — PC akan terus muat turun.\n\n"
                                "Arahan: /status /jeda /sambung")
            else:
                self.send(chat, "🔒 Bot ini peribadi. Hantar kod pasangan 6 digit dari Kilat → Tetapan → Telefon.")
            return
        cmd = text.split()[0].lower() if text.startswith("/") else ""
        if cmd in ("/start", "/help"):
            return self.send(chat, "Hantar pautan / magnet / fail .torrent untuk muat turun ke PC.\n"
                                   "/status — senarai aktif\n/jeda — jeda semua\n/sambung — sambung semua")
        if cmd == "/status":
            return self.send(chat, HOOKS["status_text"]())
        if cmd in ("/jeda", "/pause"):
            HOOKS["action"]("pause_all", [])
            return self.send(chat, "❚❚ Semua muat turun dijeda.")
        if cmd in ("/sambung", "/resume"):
            HOOKS["action"]("resume_all", [])
            return self.send(chat, "▶ Semua muat turun disambung.")
        doc = msg.get("document")
        if doc and (doc.get("file_name", "").lower().endswith(".torrent")):
            f = self.call("getFile", {"file_id": doc["file_id"]}, 20)
            url = f"{API}/file/bot{self.token}/{f['file_path']}"
            ctx = SSL_CTX if url.startswith("https") else None
            with urllib.request.urlopen(url, timeout=30, context=ctx) as r:
                raw = r.read()
            r = HOOKS["add_torrent"](doc["file_name"], raw, chat)
            return self.send(chat, f"🧲 Torrent ditambah: {r.get('name') or doc['file_name']}")
        urls = [u.rstrip(").,;]") for u in URL_RE.findall(text)]
        if not urls:
            return self.send(chat, "Tiada pautan dijumpai. Hantar pautan bermula https:// atau magnet:")
        names = []
        for u in urls[:50]:
            r = HOOKS["add"](u, "telegram", chat)
            names.append(r.get("name") or u[:60])
        self.send(chat, "⚡ Dihantar ke PC:\n• " + "\n• ".join(names[:15]) +
                  (f"\n…dan {len(names)-15} lagi" if len(names) > 15 else "") + "\n\nSaya akan beritahu bila siap.")

    def notify(self, dl, ok=True):
        if not dl.tg_chat or not self.token:
            return
        if ok:
            extra = f"\n📁 {dl.category}" if dl.category else ""
            if dl.hash and dl.hash.get("ok") is False:
                extra += "\n⚠️ Checksum TIDAK sepadan"
            self.send(dl.tg_chat, f"✅ Siap: {dl.filename}\n{human_size(dl.size)}{extra}")
        else:
            self.send(dl.tg_chat, f"❌ Gagal: {dl.filename or dl.url[:60]}\n{dl.error[:200]}")


BOT = None


def start(mgr):
    global BOT
    if BOT is None:
        BOT = Bot(mgr)
        BOT.start()
    return BOT


def poke():
    if BOT:
        BOT.token = None
        BOT.wake.set()
