"""Kilat — mod torrent (BitTorrent melalui aria2 JSON-RPC).

Ciri: magnet & .torrent, pilih fail, tracker tambahan automatik, DHT/PEX/LPD,
kawalan seed, pratonton (kepala & ekor fail dahulu), peta kepingan, sambung semula.
"""
import base64
import json
import os
import re
import secrets
import shutil  # noqa: F401
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from engine import BaseDownload, SSL_CTX, open_follow, register, safe_name

TRACKER_LISTS = [
    "https://raw.githubusercontent.com/ngosang/trackerslist/master/trackers_best.txt",
    "https://cdn.jsdelivr.net/gh/ngosang/trackerslist@master/trackers_best.txt",
]
SEED_MODES = {  # nama -> pilihan aria2 setiap muat turun
    "tidak": {"seed-time": "0"},
    "nisbah1": {"seed-ratio": "1.0"},
    "30min": {"seed-ratio": "0.0", "seed-time": "30"},
    "selamanya": {"seed-ratio": "0.0"},
}
_NO_PROXY = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def is_torrent(url):
    u = url.lower()
    return u.startswith("magnet:") or urllib.parse.urlparse(u).path.endswith(".torrent")


def magnet_name(url):
    q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
    return (q.get("dn") or [""])[0] or None


def torrent_name(path):
    """Nama torrent dari medan info/name dalam fail .torrent (tanpa pustaka bencode)."""
    if not path:
        return None
    try:
        raw = open(path, "rb").read()
        i = raw.find(b"4:info")
        m = re.compile(rb"4:name(\d+):").search(raw, i if i >= 0 else 0)
        if m:
            n = int(m.group(1))
            return safe_name(raw[m.end():m.end() + n].decode("utf-8", "replace"))
    except OSError:
        pass
    base = os.path.basename(path)[:-8]
    return re.sub(r"^\d{10,}_", "", base) or None


def best_trackers(data_dir):
    """Senarai tracker awam terbaik, dikemas kini sekali sehari."""
    p = os.path.join(data_dir, "trackers.txt")
    fresh = os.path.exists(p) and time.time() - os.path.getmtime(p) < 86400
    if not fresh:
        for url in TRACKER_LISTS:
            try:
                with urllib.request.urlopen(url, timeout=6, context=SSL_CTX) as r:
                    txt = r.read().decode("utf-8", "replace")
                if "announce" in txt:
                    with open(p, "w", encoding="utf-8") as f:
                        f.write(txt)
                    break
            except Exception:
                continue
    try:
        return [t.strip() for t in open(p, encoding="utf-8") if t.strip()][:60]
    except OSError:
        return []


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class RPC:
    def __init__(self, port, secret):
        self.url = f"http://127.0.0.1:{port}/jsonrpc"
        self.secret = secret

    def __call__(self, method, *params):
        body = json.dumps({"jsonrpc": "2.0", "id": "k", "method": "aria2." + method,
                           "params": ["token:" + self.secret, *params]}).encode()
        req = urllib.request.Request(self.url, data=body, headers={"Content-Type": "application/json"})
        try:
            with _NO_PROXY.open(req, timeout=8) as r:
                out = json.load(r)
        except urllib.error.HTTPError as e:      # aria2 pulangkan 400 bersama mesej ralat
            out = json.load(e)
        if "error" in out:
            raise IOError(out["error"].get("message", "ralat aria2"))
        return out["result"]


class Daemon:
    """Satu proses aria2 dikongsi untuk semua torrent (satu port, satu DHT)."""
    _inst = None
    _lock = threading.Lock()

    @classmethod
    def get(cls, opts):
        with cls._lock:
            if cls._inst is None or cls._inst.proc.poll() is not None:
                cls._inst = cls(opts)
            return cls._inst

    @classmethod
    def stop(cls):
        with cls._lock:
            d, cls._inst = cls._inst, None
        if d:
            try:
                d.rpc("shutdown")             # simpan .aria2 & dht.dat dengan selamat
                d.proc.wait(8)
            except Exception:
                pass
            if d.proc.poll() is None:
                d.proc.terminate()

    def __init__(self, opts):
        from extras import find_tool, NO_WINDOW
        exe = find_tool("aria2c")
        if not exe:
            raise IOError("aria2c tidak dijumpai — jalankan setup.bat")
        data_dir = opts.get("data_dir") or os.path.expanduser("~")
        port, secret = free_port(), secrets.token_hex(12)
        self.bt_port = int(opts.get("bt_port") or 49681)
        args = [exe, "--enable-rpc=true", f"--rpc-listen-port={port}", f"--rpc-secret={secret}",
                "--rpc-listen-all=false", "--continue=true", "--max-concurrent-downloads=50",
                "--bt-save-metadata=true", "--pause-metadata=true", "--follow-torrent=true",
                "--enable-dht=true", "--bt-enable-lpd=true", "--enable-peer-exchange=true",
                f"--listen-port={self.bt_port}", f"--dht-listen-port={self.bt_port}",
                "--dht-file-path=" + os.path.join(data_dir, "dht.dat"),
                "--bt-max-peers=150", "--bt-request-peer-speed-limit=10M",
                "--file-allocation=none", "--auto-save-interval=10", "--bt-detach-seed-only=true",
                "--console-log-level=error", "--quiet=true", "--check-certificate=true",
                f"--stop-with-process={os.getpid()}"]
        ca = os.environ.get("SSL_CERT_FILE")
        if ca and os.path.exists(ca):
            args.append(f"--ca-certificate={ca}")
        self.proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                     creationflags=NO_WINDOW)
        self.rpc = RPC(port, secret)
        for _ in range(60):
            try:
                self.rpc("getVersion")
                return
            except Exception:
                if self.proc.poll() is not None:
                    raise IOError(f"aria2 gagal dimulakan — port torrent {self.bt_port} mungkin digunakan "
                                  "oleh app torrent lain. Tukar port dalam Tetapan.")
                time.sleep(0.1)
        raise IOError("aria2 tidak menjawab")


def bitfield_bins(hexbits, num_pieces, bins=160):
    """Tukar bitfield aria2 -> senarai pecahan siap bagi setiap 'bin' untuk peta kepingan."""
    if not hexbits or not num_pieces:
        return []
    bits = bin(int(hexbits, 16))[2:].zfill(len(hexbits) * 4)[:num_pieces]
    bins = min(bins, num_pieces)
    out = []
    for b in range(bins):
        a, z = b * num_pieces // bins, (b + 1) * num_pieces // bins
        seg = bits[a:max(z, a + 1)]
        out.append(round(seg.count("1") / len(seg), 2))
    return out


@register
class TorrentDownload(BaseDownload):
    engine = "torrent"
    kind = "torrent"
    own_speed = True
    KEYS = ["status", "totalLength", "completedLength", "downloadSpeed", "uploadSpeed", "uploadLength",
            "connections", "numSeeders", "seeder", "bitfield", "numPieces", "followedBy", "infoHash",
            "errorMessage", "errorCode", "bittorrent", "files", "dir"]

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.torrent_file = None
        if self.url.startswith("file:"):
            self.torrent_file = urllib.request.url2pathname(urllib.parse.urlparse(self.url).path)
        self.filename = self.filename or magnet_name(self.url) or torrent_name(self.torrent_file)
        self.selected = None          # None = semua
        self.files = []
        self.info_hash = ""
        self.seeders = self.peers = 0
        self.up_speed = 0.0
        self.uploaded = 0
        self.pieces = []
        self.phase = ""
        self._choose = threading.Event()
        self._finish_seed = False
        self._gid = None

    # ---------- simpanan
    def to_dict(self):
        d = super().to_dict()
        if self.status == "seed":
            d["status"] = "siap"
        if self.status == "pilih":
            d["status"] = "dijeda"
        d.update(torrent_file=self.torrent_file, selected=self.selected, info_hash=self.info_hash,
                 uploaded=self.uploaded,
                 files=[{k: f[k] for k in ("index", "path", "length", "selected")} for f in self.files])
        return d

    def load(self, d):
        super().load(d)
        self.torrent_file = d.get("torrent_file") or self.torrent_file
        self.selected, self.info_hash = d.get("selected"), d.get("info_hash", "")
        self.uploaded = d.get("uploaded", 0)
        self.files = [dict(f, done=0) for f in d.get("files", [])]

    # ---------- kawalan
    def pause(self):
        if self.status == "seed":               # henti seed = selesai
            self._finish_seed = True
            self._stop.set()
            return
        if self.status in ("memuat", "menunggu", "pilih"):
            self._stop.set()
            self._choose.set()
            self.status = "dijeda"

    def choose(self, indexes):
        self.selected = sorted({int(i) for i in indexes}) or None
        self._choose.set()

    # ---------- kerja
    def discard(self):
        """Dipanggil bila item dibuang dari senarai: buang juga dari aria2."""
        d = Daemon._inst
        if d and self._gid:
            for m in ("forceRemove", "removeDownloadResult"):
                try:
                    d.rpc(m, self._gid)
                except Exception:
                    pass
        self._gid = None

    def _run(self):
        data_dir = self.opts.get("data_dir") or os.path.expanduser("~")
        tdir = os.path.join(data_dir, "torrents")
        os.makedirs(tdir, exist_ok=True)
        os.makedirs(self.folder, exist_ok=True)

        # pautan http(s) ke fail .torrent -> muat turun dahulu
        if not self.torrent_file and self.url.lower().startswith("http"):
            self.note = "mengambil fail .torrent…"
            conn, resp, _ = open_follow(self.url, self.headers)
            try:
                if resp.status >= 400:
                    raise IOError(f"HTTP {resp.status}")
                path = os.path.join(tdir, self.id + ".torrent")
                with open(path, "wb") as f:
                    f.write(resp.read())
            finally:
                resp.close()
                conn.close()
            self.torrent_file = path

        rpc = Daemon.get(self.opts).rpc
        st = None
        if self._gid:
            try:
                st = rpc("tellStatus", self._gid, ["status"])
            except Exception:
                st = None
        if st and st["status"] in ("paused", "active", "waiting"):
            need_pick = False
            if st["status"] == "paused" and self.status != "pilih":
                rpc("unpause", self._gid)
        else:
            self._gid, need_pick = self._add(rpc, tdir)
        try:
            self._drive(rpc, tdir, need_pick)
        finally:
            self.up_speed = 0
            self.peers = self.seeders = 0

    def _add(self, rpc, tdir):
        opts = {"dir": self.folder}
        opts.update(SEED_MODES.get(self.opts.get("seed_mode", "tidak"), SEED_MODES["tidak"]))
        if self.opts.get("torrent_preview"):
            opts["bt-prioritize-piece"] = "head=24M,tail=4M"
        if self.opts.get("trackers", True):
            tr = best_trackers(self.opts.get("data_dir") or tdir)
            if tr:
                opts["bt-tracker"] = ",".join(tr)
        if self.selected:
            opts["select-file"] = ",".join(str(i) for i in self.selected)
        need_pick = self.selected is None and self.opts.get("torrent_pick_files", True)
        if self.torrent_file and os.path.exists(self.torrent_file):
            if need_pick:
                opts["pause"] = "true"
            data = base64.b64encode(open(self.torrent_file, "rb").read()).decode()
            return rpc("addTorrent", data, [], opts), need_pick
        if not self.url.startswith("magnet:"):
            raise IOError("Fail .torrent tidak dijumpai")
        self.phase = "metadata"
        self.note = "mencari peer & mengambil maklumat torrent…"
        return rpc("addUri", [self.url], opts), need_pick

    def _drive(self, rpc, tdir, need_pick):
        picked = not need_pick
        while not self._stop.is_set():
            st = rpc("tellStatus", self._gid, self.KEYS)
            # magnet: selepas metadata siap, aria2 cipta muat turun baharu (followedBy)
            if st.get("followedBy"):
                self._gid = st["followedBy"][0]
                self._save_metadata(st.get("infoHash"), tdir)
                self.phase = ""
                self.note = ""
                try:   # pilihan seed/pratonton tidak diwarisi daripada magnet -> kenakan semula
                    o = dict(SEED_MODES.get(self.opts.get("seed_mode", "tidak"), SEED_MODES["tidak"]))
                    if self.opts.get("torrent_preview"):
                        o["bt-prioritize-piece"] = "head=24M,tail=4M"
                    rpc("changeOption", self._gid, o)
                except Exception:
                    pass
                continue
            self._absorb(st)
            if st["status"] == "error":
                self._gid = None
                raise IOError(st.get("errorMessage") or f"aria2 kod {st.get('errorCode')}")
            if st["status"] == "removed":
                self._gid = None
                break
            if st["status"] == "paused" and self.phase != "metadata":
                if not picked:
                    picked = True
                    if len(self.files) > 1 and self.selected is None:
                        self.status, self.note = "pilih", "pilih fail yang mahu dimuat turun"
                        self._choose.clear()
                        while not self._choose.wait(0.5):
                            pass
                        if self._stop.is_set():
                            break
                        self.status, self.note = "memuat", ""
                        if self.selected:
                            rpc("changeOption", self._gid, {"select-file": ",".join(map(str, self.selected))})
                rpc("unpause", self._gid)
                continue
            if st["status"] == "complete":
                if not (st.get("bittorrent") or {}).get("info") and self.phase == "metadata":
                    self._stop.wait(0.3)
                    continue
                self._gid = None
                self._finished_ok()
                return
            if st.get("seeder") == "true" and st["status"] == "active":
                if self.opts.get("seed_mode", "tidak") == "tidak":
                    self.discard()                 # tiada seed: terus berhenti
                    self._finished_ok()
                    return
                if self.status != "seed":
                    self.status, self.note = "seed", ""
                    self.finished = self.finished or time.time()
            self._stop.wait(0.7)
        # dihentikan oleh pengguna
        if self._finish_seed or self.status == "seed":
            self.discard()
            self._finished_ok()
            return
        if self._gid:
            try:
                rpc("forcePause", self._gid)
            except Exception:
                pass
        self._end_stopped()

    def _save_metadata(self, info_hash, tdir):
        if not info_hash:
            return
        self.info_hash = info_hash
        src = os.path.join(self.folder, info_hash + ".torrent")
        if os.path.exists(src):
            dst = os.path.join(tdir, self.id + ".torrent")
            shutil.move(src, dst)
            self.torrent_file = dst           # sambung semula kemudian tanpa perlu metadata lagi

    def _absorb(self, st):
        bt = st.get("bittorrent") or {}
        name = (bt.get("info") or {}).get("name")
        if name:
            self.filename = safe_name(name)
            self.path = os.path.join(self.folder, self.filename)
        if st.get("infoHash"):
            self.info_hash = st["infoHash"]
        self.size = int(st.get("totalLength") or 0) or self.size
        self._done = int(st.get("completedLength") or 0)
        self.speed = float(st.get("downloadSpeed") or 0)
        self.up_speed = float(st.get("uploadSpeed") or 0)
        self.uploaded = int(st.get("uploadLength") or 0)
        self.peers = int(st.get("connections") or 0)
        self.seeders = int(st.get("numSeeders") or 0)
        self.active_conns = self.peers
        self.pieces = bitfield_bins(st.get("bitfield"), int(st.get("numPieces") or 0))
        files = []
        root = st.get("dir") or self.folder
        for f in st.get("files") or []:
            p = f.get("path") or ""
            if p.startswith("[METADATA]"):
                continue
            rel = os.path.relpath(p, root) if p else ""
            files.append({"index": int(f["index"]), "path": rel.replace("\\", "/"),
                          "length": int(f.get("length") or 0), "done": int(f.get("completedLength") or 0),
                          "selected": f.get("selected") == "true"})
        if files:
            self.files = files
            if len(files) == 1:
                self.path = os.path.join(root, files[0]["path"])

    def _finished_ok(self):
        self.size = self.size or self._done
        self.status, self.finished = "siap", self.finished or time.time()
        self.note = ""
        self.up_speed = 0

    @property
    def downloaded(self):
        return self._done

    @property
    def progress(self):
        if self.status in ("siap", "seed") and self.size:
            return 1.0
        return min(1.0, self._done / self.size) if self.size else 0.0

    def info(self, detail=False):
        out = super().info(detail)
        live = self.status in ("memuat", "seed", "pilih")
        out.update(tune="", replaced=0, reused=0, ips=0, resumable=True,
                   speed=self.speed if live else 0, conns=self.peers if live else 0,
                   seeders=self.seeders if live else 0, peers=self.peers if live else 0,
                   up=self.up_speed if live else 0, uploaded=self.uploaded,
                   ratio=round(self.uploaded / self.size, 2) if self.size else 0,
                   phase=self.phase, nfiles=len(self.files),
                   nsel=sum(1 for f in self.files if f["selected"]) if self.files else 0)
        if detail or self.status == "pilih":
            out["files"] = self.files[:2000]
        if detail:
            out["pieces"] = self.pieces
            out["info_hash"] = self.info_hash
        return out
