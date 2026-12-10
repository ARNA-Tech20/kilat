"""Kilat engine — muat turun berbilang sambungan.

Ciri:
  * Bersegmen (HTTP Range) + pembahagian dinamik (sambungan yang habis "curi" separuh kerja yang lain)
  * Keep-alive: sambungan TCP/TLS diguna semula, tiada handshake baharu setiap segmen
  * Multi-IP: sambungan diagih ke beberapa IP pelayan (CDN)
  * Multi-mirror: satu fail diambil dari beberapa pautan serentak
  * Ganti sambungan lembap secara automatik
  * Auto-tala bilangan sambungan (tambah selagi laju naik)
  * Sambung semula selepas jeda / PC ditutup
"""
import base64
import http.client
import json
import os
import re
import socket
import ssl
import statistics
import threading
import time
import urllib.parse
import urllib.request
import uuid

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")
CHUNK = 256 * 1024
MIN_SPLIT = 512 * 1024
RETRIES = 8
TIMEOUT = 20
RCVBUF = 4 * 1024 * 1024


def _ssl_ctx():
    ctx = ssl.create_default_context()
    for ca in (os.environ.get("SSL_CERT_FILE"), os.environ.get("REQUESTS_CA_BUNDLE")):
        if ca and os.path.exists(ca):
            try:
                ctx.load_verify_locations(ca)
            except Exception:
                pass
    try:
        import certifi
        ctx.load_verify_locations(certifi.where())
    except Exception:
        pass
    return ctx


SSL_CTX = _ssl_ctx()


# ------------------------------------------------------------------ utiliti
def human_size(n):
    if n is None:
        return "?"
    n = float(n)
    for u in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or u == "TB":
            return f"{n:.0f} {u}" if u == "B" else f"{n:.2f} {u}"
        n /= 1024


def human_time(s):
    if s is None or s < 0:
        return "—"
    s = int(s)
    h, r = divmod(s, 3600)
    m, s = divmod(r, 60)
    return f"{h}j {m:02d}m" if h else (f"{m}m {s:02d}s" if m else f"{s}s")


def safe_name(name):
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")
    return name[:200] or "muat_turun"


def unique_path(folder, name):
    base, ext = os.path.splitext(name)
    path, i = os.path.join(folder, name), 1
    while os.path.exists(path) or os.path.exists(path + ".part") or os.path.exists(path + ".aria2"):
        path = os.path.join(folder, f"{base} ({i}){ext}")
        i += 1
    return path


def filename_from(resp, url):
    cd = resp.getheader("Content-Disposition", "") or ""
    m = re.search(r"filename\*\s*=\s*[^']*''([^;]+)", cd, re.I)
    if m:
        return safe_name(urllib.parse.unquote(m.group(1).strip('" ')))
    m = re.search(r'filename\s*=\s*"?([^";]+)"?', cd, re.I)
    if m:
        return safe_name(m.group(1))
    path = urllib.parse.urlparse(url).path
    return safe_name(urllib.parse.unquote(os.path.basename(path)) or "muat_turun")


def proxy_for(scheme, host):
    try:
        if urllib.request.proxy_bypass(host):
            return None
    except Exception:
        pass
    p = urllib.request.getproxies().get(scheme)
    if not p:
        return None
    u = urllib.parse.urlparse(p if "://" in p else "http://" + p)
    return (u.hostname, u.port or 8080, u.username, u.password)


def resolve_ips(host, port, limit=4):
    try:
        socket.inet_pton(socket.AF_INET, host)
        return [host]
    except OSError:
        pass
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError:
        return [None]
    v4, v6 = [], []
    for fam, _, _, _, sa in infos:
        lst = v4 if fam == socket.AF_INET else v6
        if sa[0] not in lst:
            lst.append(sa[0])
    return (v4 or v6)[:limit] or [None]


# ------------------------------------------------------------------ sambungan
def _raw_sock(addr, port):
    s = socket.create_connection((addr, port), TIMEOUT)
    s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, RCVBUF)
    except OSError:
        pass
    return s


class PinHTTP(http.client.HTTPConnection):
    def __init__(self, host, port, ip=None):
        super().__init__(host, port, timeout=TIMEOUT)
        self.ip = ip

    def connect(self):
        self.sock = _raw_sock(self.ip or self.host, self.port)


class PinHTTPS(http.client.HTTPSConnection):
    def __init__(self, host, port, ip=None):
        super().__init__(host, port, timeout=TIMEOUT, context=SSL_CTX)
        self.ip = ip

    def connect(self):
        sock = _raw_sock(self.ip or self.host, self.port)
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


class Source:
    """Satu laluan ke fail: (pautan, IP pelayan)."""

    def __init__(self, url, ip=None, headers=None):
        self.url = url
        u = urllib.parse.urlparse(url)
        self.scheme = u.scheme.lower()
        self.host = u.hostname
        self.port = u.port or (443 if self.scheme == "https" else 80)
        self.path = (u.path or "/") + ("?" + u.query if u.query else "")
        self.hosthdr = u.netloc.split("@")[-1]
        self.ip = ip
        self.headers = headers or {}
        self.fails = 0
        self.slow = 0
        self.bytes = 0
        self.proxy = proxy_for(self.scheme, self.host)

    @property
    def label(self):
        return self.host + (f" @ {self.ip}" if self.ip and self.ip != self.host else "")

    def new_conn(self):
        if self.proxy:
            ph, pp, user, pw = self.proxy
            hdr = {}
            if user:
                hdr["Proxy-Authorization"] = "Basic " + base64.b64encode(
                    f"{urllib.parse.unquote(user)}:{urllib.parse.unquote(pw or '')}".encode()).decode()
            if self.scheme == "https":
                c = http.client.HTTPSConnection(ph, pp, timeout=TIMEOUT, context=SSL_CTX)
                c.set_tunnel(self.host, self.port, hdr)
                return c, self.path
            c = http.client.HTTPConnection(ph, pp, timeout=TIMEOUT)
            return c, self.url
        cls = PinHTTPS if self.scheme == "https" else PinHTTP
        return cls(self.host, self.port, self.ip), self.path

    def request(self, conn, target, rng=None):
        h = {"Host": self.hosthdr, "User-Agent": UA, "Accept": "*/*",
             "Accept-Encoding": "identity", "Connection": "keep-alive"}
        h.update(self.headers)
        if rng:
            h["Range"] = rng
        conn.request("GET", target, headers=h)
        return conn.getresponse()


def open_follow(url, headers, rng=None):
    """GET dengan ikut redirect. Pulangkan (conn, resp, url_akhir)."""
    host0 = urllib.parse.urlparse(url).hostname
    for _ in range(10):
        hdr = dict(headers)
        if urllib.parse.urlparse(url).hostname != host0:
            hdr.pop("Cookie", None)
        src = Source(url, headers=hdr)
        conn, target = src.new_conn()
        resp = src.request(conn, target, rng)
        if resp.status in (301, 302, 303, 307, 308) and resp.getheader("Location"):
            loc = resp.getheader("Location")
            resp.close()
            conn.close()
            url = urllib.parse.urljoin(url, loc)
            continue
        return conn, resp, url
    raise IOError("Terlalu banyak redirect")


def probe(url, headers):
    """Pulangkan dict: final_url, filename, size, resumable."""
    conn, resp, final = open_follow(url, headers, "bytes=0-0")
    try:
        out = {"final_url": final, "filename": filename_from(resp, final)}
        m = re.search(r"/(\d+)", resp.getheader("Content-Range", "") or "")
        if resp.status == 206 and m:
            out.update(size=int(m.group(1)), resumable=True)
        else:
            if resp.status >= 400:
                raise IOError(f"HTTP {resp.status}")
            cl = resp.getheader("Content-Length")
            out.update(size=int(cl) if cl and cl.isdigit() else None, resumable=False)
        return out
    finally:
        resp.close()
        conn.close()


# ------------------------------------------------------------------ asas muat turun
class Segment:
    __slots__ = ("start", "end", "pos", "active", "rate")

    def __init__(self, start, end, pos=None):
        self.start, self.end = start, end
        self.pos = start if pos is None else pos
        self.active = False
        self.rate = 0.0

    @property
    def remaining(self):
        return max(0, self.end - self.pos + 1)


class BaseDownload:
    engine = "kilat"
    kind = "file"
    own_speed = False

    def __init__(self, url, folder, filename=None, headers=None, mirrors=None, opts=None, id=None):
        self.id = id or uuid.uuid4().hex[:10]
        self.url = url
        self.final_url = url
        self.mirrors = [m for m in (mirrors or []) if m and m != url]
        self.folder = folder
        self.filename = filename
        self.path = None
        self.headers = headers or {}
        self.opts = dict(max_conns=16, autotune=True, multi_ip=True, replace_slow=True)
        self.opts.update(opts or {})
        self.size = None
        self.resumable = False
        self.status = "menunggu"
        self.error = ""
        self.note = ""
        self.speed = 0.0
        self.active_conns = 0
        self.created = time.time()
        self.finished = None
        self.speed_history = []
        self._done = 0
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None
        # selepas siap
        self.expect_hash = ""        # checksum yang dijangka (pilihan)
        self.hash = None             # {"algo","value","ok"}
        self.post_done = False
        self.post_note = ""
        self.category = ""
        self.extracted = ""
        self.cloud = None            # nama penyedia awan
        self.mega = None
        self.source = ""             # pc / telefon / telegram / pelayar
        self.tg_chat = None
        self.notified = False

    # --- segar pautan (#2)
    def refresh(self, new_url):
        """Ganti pautan yang tamat tempoh dengan pautan baharu bagi fail yang SAMA, sambung dari tempat terakhir."""
        if self.engine not in ("kilat", "aria2"):
            raise ValueError("Segar pautan hanya untuk muat turun fail biasa")
        if self.is_running():
            self.pause()
            self._thread.join(10)
        target = new_url
        import cloud
        if cloud.detect(new_url):
            r = cloud.resolve(new_url)
            target = r["url"]
            if r.get("mega"):
                self.mega = r["mega"]
            self.cloud = r["provider"]
        p = probe(target, self.headers)
        if self.size and p["size"] and p["size"] != self.size:
            raise ValueError(f"Saiz fail berbeza ({human_size(p['size'])} vs {human_size(self.size)}) — "
                             "ini bukan fail yang sama")
        self.url, self.final_url = new_url, p["final_url"]
        self.error = ""
        self.status = "menunggu"
        return p

    # --- nilai
    @property
    def downloaded(self):
        if self.status == "siap" and self.size:
            return self.size
        return self._done

    @property
    def progress(self):
        return min(1.0, self.downloaded / self.size) if self.size else 0.0

    @property
    def eta(self):
        if not self.size or self.speed <= 1:
            return None
        return (self.size - self.downloaded) / self.speed

    # --- kawalan
    def start(self):
        if self.is_running():
            return
        self._stop.clear()
        self.error = ""
        self.status = "memuat"
        self._thread = threading.Thread(target=self._safe_run, daemon=True)
        self._thread.start()
        threading.Thread(target=self._meter, daemon=True).start()

    def pause(self):
        if self.status in ("memuat", "menunggu"):
            self._stop.set()
            self.status = "dijeda"

    def is_running(self):
        return bool(self._thread and self._thread.is_alive())

    def _end_stopped(self):
        if self.status != "menunggu":
            self.status = "dijeda"

    def _safe_run(self):
        try:
            self._run()
        except Exception as e:  # noqa
            if self._stop.is_set():
                self._end_stopped()
            else:
                self.status, self.error = "ralat", str(e)[:300] or e.__class__.__name__
        finally:
            self.speed = 0
            self.active_conns = 0
            self._after()

    def _run(self):
        raise NotImplementedError

    def _after(self):
        pass

    def _finished_ok(self):
        self.status, self.finished = "siap", time.time()

    def _meter(self):
        last_b, last_t, tick = self.downloaded, time.time(), 0
        while True:
            time.sleep(0.5)
            alive = self.is_running()
            tick += 1
            now, b = time.time(), self.downloaded
            dt = max(now - last_t, 1e-3)
            if not self.own_speed:
                inst = max(0.0, (b - last_b) / dt)
                self.speed = inst if self.speed == 0 else self.speed * 0.6 + inst * 0.4
            last_b, last_t = b, now
            self.speed_history.append(round(self.speed))
            del self.speed_history[:-120]
            try:
                self._on_tick(tick, dt)
            except Exception:
                pass
            if not alive:
                self.speed = 0
                break

    def _on_tick(self, tick, dt):
        pass

    # --- simpanan
    def to_dict(self):
        return {"engine": self.engine, "id": self.id, "url": self.url, "final_url": self.final_url,
                "mirrors": self.mirrors, "folder": self.folder, "filename": self.filename,
                "path": self.path, "headers": self.headers, "opts": self.opts, "size": self.size,
                "resumable": self.resumable, "done": self.downloaded,
                "status": "dijeda" if self.status in ("memuat", "menunggu") else self.status,
                "error": self.error, "created": self.created, "finished": self.finished,
                "expect_hash": self.expect_hash, "hash": self.hash, "post_done": self.post_done,
                "post_note": self.post_note, "category": self.category, "extracted": self.extracted,
                "cloud": self.cloud, "mega": self.mega, "source": self.source, "tg_chat": self.tg_chat}

    def load(self, d):
        self.final_url = d.get("final_url") or self.url
        self.path, self.size = d.get("path"), d.get("size")
        self.resumable = d.get("resumable", False)
        self.status, self.error = d.get("status", "dijeda"), d.get("error", "")
        self.created, self.finished = d.get("created", time.time()), d.get("finished")
        self._done = d.get("done", 0)
        self.expect_hash, self.hash = d.get("expect_hash", ""), d.get("hash")
        self.post_done = d.get("post_done", self.status == "siap")
        self.post_note, self.category = d.get("post_note", ""), d.get("category", "")
        self.extracted, self.cloud, self.mega = d.get("extracted", ""), d.get("cloud"), d.get("mega")
        self.source, self.tg_chat = d.get("source", ""), d.get("tg_chat")
        self.notified = self.status in ("siap", "ralat")

    def info(self, detail=False):
        out = {"id": self.id, "name": self.filename or self.url, "url": self.url, "engine": self.engine,
               "kind": self.kind, "size": self.size, "done": self.downloaded, "progress": self.progress,
               "speed": self.speed if self.status == "memuat" else 0, "eta": self.eta,
               "status": self.status, "error": self.error, "note": self.note,
               "conns": self.active_conns if self.status == "memuat" else 0,
               "mirrors": len(self.mirrors), "folder": self.folder, "path": self.path,
               "created": self.created, "finished": self.finished,
               "spark": self.speed_history[-40:],
               "hash": self.hash, "expect_hash": self.expect_hash, "post_note": self.post_note,
               "post_done": self.post_done, "category": self.category, "extracted": self.extracted,
               "cloud": self.cloud, "source": self.source}
        if detail:
            out["history"] = self.speed_history[-120:]
        return out


# ------------------------------------------------------------------ enjin Kilat
class Worker:
    def __init__(self, n):
        self.n = n
        self.rate = 0.0
        self.bytes = 0
        self.last_bytes = 0
        self.seg = None
        self.src = None
        self.conn = None
        self.conn_src = None
        self.target = None
        self.kick = False
        self.started = time.time()
        self.alive = True
        self.shift = 0
        self.reused = 0


class FileDownload(BaseDownload):
    engine = "kilat"

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.segments = []
        self.workers = []
        self.sources = []
        self.replaced = 0
        self.reused = 0
        self.tune_state = "naik"
        self._tune_prev = None
        self._errors = []

    @property
    def downloaded(self):
        if self.status == "siap" and self.size:
            return self.size
        if self.segments:
            return sum(s.pos - s.start for s in self.segments)
        return self._done

    def to_dict(self):
        d = super().to_dict()
        d["segments"] = [[s.start, s.end, s.pos] for s in self.segments]
        return d

    def load(self, d):
        super().load(d)
        self.segments = [Segment(*s) for s in d.get("segments", [])]

    def _part(self):
        return self.path + ".part"

    # --- persediaan
    def _resolve_cloud(self):
        import cloud
        if not cloud.detect(self.url):
            return self.url
        self.note = "membuka pautan " + (cloud.provider(self.url) or "awan") + "…"
        r = cloud.resolve(self.url)
        self.cloud = r["provider"]
        if r.get("mega"):
            self.mega = r["mega"]
        if r.get("filename") and not self.filename:
            self.filename = r["filename"]
        self.final_url = r["url"]
        self.note = ""
        return r["url"]

    def _decrypt_if_mega(self, path):
        if self.mega:
            import cloud
            self.note = "mendekripsi fail Mega…"
            cloud.mega_decrypt(path, self.mega, lambda f: setattr(self, "note", f"mendekripsi fail Mega… {f*100:.0f}%"))
            self.note = ""

    def _run(self):
        target = self._resolve_cloud()          # pautan awan diselesaikan semula setiap kali (token tamat)
        if self.size is None or not self.path:
            p = probe(target, self.headers)
            self.final_url = p["final_url"]
            self.size, self.resumable = p["size"], p["resumable"]
            if not self.filename:
                self.filename = p["filename"]
            os.makedirs(self.folder, exist_ok=True)
            self.path = unique_path(self.folder, self.filename)
            self.filename = os.path.basename(self.path)
        if self.resumable and self.size:
            self._run_segmented()
        else:
            self._run_single()

    def _build_sources(self):
        urls = [(self.final_url, self.headers)]
        self.note = ""
        bad = 0
        for m in self.mirrors:
            try:
                p = probe(m, {})
                if p["resumable"] and p["size"] == self.size:
                    urls.append((p["final_url"], {}))
                else:
                    bad += 1
            except Exception:
                bad += 1
        srcs = []
        for u, h in urls:
            s0 = Source(u, headers=h)
            ips = resolve_ips(s0.host, s0.port) if (self.opts["multi_ip"] and not s0.proxy) else [None]
            for ip in ips:
                srcs.append(Source(u, ip, h))
        self.sources = srcs
        if bad:
            self.note = f"{bad} mirror ditolak (saiz berbeza / tiada sokongan)"

    def _run_segmented(self):
        part = self._part()
        maxc = int(self.opts["max_conns"])
        start_n = min(4, maxc) if self.opts["autotune"] else maxc
        if not self.segments or not os.path.exists(part):
            n = max(1, min(start_n, self.size // MIN_SPLIT or 1))
            step = self.size // n
            self.segments = [Segment(i * step, (self.size - 1) if i == n - 1 else (i + 1) * step - 1)
                             for i in range(n)]
            with open(part, "wb") as f:
                f.truncate(self.size)
        for s in self.segments:
            s.active = False
        self._build_sources()
        self.workers, self._errors = [], []
        self.tune_state, self._tune_prev = ("naik" if self.opts["autotune"] else "tetap"), None
        for _ in range(start_n):
            self._spawn()
        while True:
            with self._lock:
                alive = [w for w in self.workers if w.alive]
            if not alive:
                break
            time.sleep(0.2)
        if self._stop.is_set():
            self._end_stopped()
        elif all(s.remaining == 0 for s in self.segments):
            self._decrypt_if_mega(part)
            os.replace(part, self.path)
            st = self.path + ".kilat"
            if os.path.exists(st):
                os.remove(st)
            self.segments = []
            self._finished_ok()
        else:
            self.status, self.error = "ralat", (self._errors[-1] if self._errors else "Tidak lengkap")

    def _spawn(self):
        with self._lock:
            if self._stop.is_set():
                return
            w = Worker(len(self.workers))
            self.workers.append(w)
        threading.Thread(target=self._worker, args=(w,), daemon=True).start()

    def _claim(self):
        with self._lock:
            for s in self.segments:
                if not s.active and s.remaining > 0:
                    s.active = True
                    return s
            act = [s for s in self.segments if s.active]
            if not act:
                return None
            avg = max(self.speed / max(len(act), 1), 64 * 1024)
            eta = lambda s: s.remaining / max(s.rate or avg, 1024)  # noqa: E731
            big = max(act, key=eta)
            rem = big.remaining
            # biasa: pecah segmen besar; pusingan akhir: pecah segmen yang paling lama lagi nak siap
            if rem >= 2 * MIN_SPLIT or (rem >= 128 * 1024 and eta(big) > 2.5):
                slow = big.rate and big.rate < avg * 0.5
                mid = big.pos + (rem // 4 if slow else rem // 2)   # sambungan lembap simpan bahagian kecil
                new = Segment(mid, big.end)
                big.end = mid - 1
                new.active = True
                self.segments.append(new)
                self.segments.sort(key=lambda s: s.start)
                return new
            return None

    def _pick_source(self, w):
        alive = ([s for s in self.sources if s.fails < 3 and s.slow < 2]
                 or [s for s in self.sources if s.fails < 3] or self.sources)
        return alive[(w.n + w.shift) % len(alive)]

    @staticmethod
    def _close(w):
        if w.conn:
            try:
                w.conn.close()
            except Exception:
                pass
        w.conn, w.conn_src = None, None

    def _worker(self, w):
        try:
            with open(self._part(), "r+b") as f:
                while not self._stop.is_set():
                    seg = self._claim()
                    if seg is None:
                        return
                    w.seg = seg
                    try:
                        ok = self._fetch(w, seg, f)
                    finally:
                        with self._lock:
                            seg.active = False
                        w.seg = None
                    if not ok:
                        return
        finally:
            self._close(w)
            w.alive = False

    def _fetch(self, w, seg, f):
        attempt = 0
        while not self._stop.is_set() and seg.remaining > 0:
            src = self._pick_source(w)
            w.src = src
            try:
                if w.conn is None or w.conn_src is not src:
                    self._close(w)
                    w.conn, w.target = src.new_conn()
                    w.conn_src = src
                else:
                    w.reused += 1
                    self.reused += 1
                resp = src.request(w.conn, w.target, f"bytes={seg.pos}-{seg.end}")
                if resp.status != 206:
                    if resp.status in (403, 404, 410):
                        src.fails += 3
                    raise IOError(f"HTTP {resp.status}")
                req_end = seg.end
                w.kick = False
                w.started = time.time()
                clean = True
                while True:
                    if self._stop.is_set() or w.kick:
                        clean = False
                        break
                    data = resp.read1(CHUNK)
                    if not data:
                        break
                    with self._lock:
                        allowed = seg.end - seg.pos + 1
                        if allowed <= 0:
                            clean = False
                            break
                        if len(data) > allowed:
                            data = data[:allowed]
                            clean = False
                        pos = seg.pos
                    f.seek(pos)
                    f.write(data)
                    with self._lock:
                        seg.pos += len(data)
                        w.bytes += len(data)
                        src.bytes += len(data)
                    if seg.pos > seg.end:
                        break
                if clean and seg.end == req_end and seg.remaining == 0:
                    resp.read()               # habiskan -> sambungan boleh diguna semula
                    if resp.will_close:
                        self._close(w)
                else:
                    self._close(w)
                if w.kick:
                    w.kick = False
                    w.shift += 1
                    src.slow += 1
                    self.replaced += 1
                    continue
                attempt = 0
                src.fails = 0
            except (OSError, http.client.HTTPException, ValueError) as e:
                self._close(w)
                if w.kick:                    # disentak oleh pemantau (sambungan tersekat)
                    w.kick = False
                    w.shift += 1
                    src.slow += 1
                    self.replaced += 1
                    continue
                if self._stop.is_set():
                    return True
                src.fails += 1
                w.shift += 1
                attempt += 1
                self._errors.append(str(e) or e.__class__.__name__)
                if attempt >= RETRIES:
                    return False
                time.sleep(min(0.5 * 2 ** attempt, 10))
        return True

    def _run_single(self):
        """Pelayan tiada sokongan Range: satu sambungan dari awal."""
        self.active_conns = 1
        self._done = 0
        self.segments = []
        conn, resp, _ = open_follow(self.final_url, self.headers)
        try:
            if resp.status >= 400:
                raise IOError(f"HTTP {resp.status}")
            with open(self._part(), "wb") as f:
                while not self._stop.is_set():
                    data = resp.read1(CHUNK)
                    if not data:
                        break
                    f.write(data)
                    self._done += len(data)
        finally:
            resp.close()
            conn.close()
        if self._stop.is_set():
            self._end_stopped()
        else:
            self.size = self.size or self._done
            self._decrypt_if_mega(self._part())
            os.replace(self._part(), self.path)
            self._finished_ok()

    # --- pemantau: kadar setiap sambungan, ganti yang lembap, auto-tala
    def _on_tick(self, tick, dt):
        with self._lock:
            ws = [w for w in self.workers if w.alive and w.seg is not None]
        for w in ws:
            r = (w.bytes - w.last_bytes) / dt
            w.last_bytes = w.bytes
            w.rate = r if w.rate == 0 else w.rate * 0.6 + r * 0.4
            if w.seg is not None:
                w.seg.rate = w.rate
        self.active_conns = len(ws) if self.segments else (1 if self.is_running() else 0)
        now = time.time()

        if self.opts["replace_slow"] and tick % 2 == 0 and len(ws) >= 3:
            med = statistics.median(w.rate for w in ws)
            for w in ws:
                if (now - w.started > 5 and w.seg and w.seg.remaining > MIN_SPLIT // 2
                        and med > 32 * 1024 and w.rate < med * 0.25):
                    w.kick = True
                    w.started = now
                    if w.rate < 2048 and w.conn and w.conn.sock:
                        try:
                            w.conn.sock.shutdown(socket.SHUT_RDWR)
                        except OSError:
                            pass

        if self.tune_state == "naik" and tick % 4 == 0 and self.segments:
            alive = sum(1 for w in self.workers if w.alive)
            maxc = int(self.opts["max_conns"])
            left = (self.size or 0) - self.downloaded
            if alive >= maxc or left < 4 * MIN_SPLIT * max(alive, 1):
                self.tune_state = "stabil"
            elif self._tune_prev is None or self.speed > self._tune_prev * 1.06:
                self._tune_prev = self.speed
                for _ in range(min(max(2, alive // 2), maxc - alive)):
                    self._spawn()
            else:
                self.tune_state = "stabil"

        if tick % 2 == 0 and self.path and self.segments and self.status != "siap":
            try:
                with open(self.path + ".kilat", "w") as fp:
                    json.dump(self.to_dict(), fp)
            except OSError:
                pass

    def info(self, detail=False):
        out = super().info(detail)
        alive = sum(1 for w in self.workers if w.alive) if self.is_running() else 0
        out.update(replaced=self.replaced, reused=self.reused, workers=alive,
                   tune=self.tune_state if self.is_running() else "",
                   ips=len({s.ip for s in self.sources if s.ip}) or (1 if self.sources else 0),
                   resumable=self.resumable)
        if detail:
            size = self.size or 1
            out["segments"] = [[s.start / size, (s.end + 1) / size, s.pos / size, s.active]
                               for s in self.segments]
            out["lanes"] = [{"n": w.n + 1, "rate": w.rate, "src": w.src.label if w.src else "",
                             "mirror": (self.sources.index(w.src) if w.src in self.sources else 0),
                             "reused": w.reused}
                            for w in self.workers if w.alive and w.seg is not None]
            out["sources"] = [{"label": s.label, "bytes": s.bytes, "fails": s.fails, "slow": s.slow}
                              for s in self.sources]
        return out


# ------------------------------------------------------------------ pengurus
ENGINES = {"kilat": FileDownload}


def register(cls):
    ENGINES[cls.engine] = cls
    return cls


class Manager:
    def __init__(self, data_dir):
        self.data_dir = data_dir
        os.makedirs(data_dir, exist_ok=True)
        self.db = os.path.join(data_dir, "downloads.json")
        self.cfg_path = os.path.join(data_dir, "settings.json")
        self.settings = {
            "folder": os.path.join(os.path.expanduser("~"), "Downloads", "Kilat"),
            "max_conns": 16, "autotune": True, "multi_ip": True, "replace_slow": True,
            "max_parallel": 3, "clipboard": True, "engine": "kilat", "port": 9614,
            "video_quality": "terbaik",
            # torrent
            "seed_mode": "tidak", "bt_port": 49681, "torrent_pick_files": True,
            "torrent_preview": False, "trackers": True, "upnp": True,
            # video
            "subs": False, "subs_langs": "ms,en", "subs_embed": True,
            # selepas siap
            "categorize": True, "auto_extract": False, "delete_archive": False,
            # aplikasi & telefon
            "tray_on_close": True, "notify": True,
            "remote": False, "remote_port": 9615, "remote_pin": "", "remote_token": "",
            "tg_token": "", "tg_chats": [], "tg_pair": ""}
        self.downloads = []
        self.pending = []          # dari extension / clipboard, tunggu pengesahan
        self.lock = threading.RLock()
        self.load()

    def load(self):
        if os.path.exists(self.cfg_path):
            try:
                self.settings.update(json.load(open(self.cfg_path, encoding="utf-8")))
            except Exception:
                pass
        if os.path.exists(self.db):
            try:
                for d in json.load(open(self.db, encoding="utf-8")):
                    cls = ENGINES.get(d.get("engine", "kilat"), FileDownload)
                    dl = cls(d["url"], d["folder"], d.get("filename"), d.get("headers"),
                             d.get("mirrors"), d.get("opts"), d["id"])
                    dl.load(d)
                    self.downloads.append(dl)
            except Exception:
                pass

    def save(self):
        with self.lock:
            data = [d.to_dict() for d in self.downloads]
        tmp = self.db + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.replace(tmp, self.db)
        with open(self.cfg_path, "w", encoding="utf-8") as f:
            json.dump(self.settings, f, indent=2)

    def opts(self):
        s = self.settings
        keys = ("max_conns", "autotune", "multi_ip", "replace_slow", "video_quality", "seed_mode",
                "bt_port", "torrent_pick_files", "torrent_preview", "trackers", "subs", "subs_langs",
                "subs_embed")
        return {k: s.get(k) for k in keys} | {"data_dir": self.data_dir}

    def add(self, url, folder=None, filename=None, headers=None, mirrors=None, engine="auto", start=True,
            source="pc", extra_opts=None, expect_hash="", tg_chat=None):
        from extras import pick_engine  # noqa
        eng = pick_engine(url, engine, self.settings)
        cls = ENGINES.get(eng, FileDownload)
        opts = self.opts() | (extra_opts or {})
        dl = cls(url, folder or self.settings["folder"], filename or None, headers, mirrors, opts)
        dl.source, dl.expect_hash, dl.tg_chat = source, (expect_hash or "").strip().lower(), tg_chat
        if not start:
            dl.status = "dijeda"
        with self.lock:
            self.downloads.insert(0, dl)
        self.tick()
        self.save()
        return dl

    def get(self, id):
        with self.lock:
            return next((d for d in self.downloads if d.id == id), None)

    def remove(self, dl, delete_file=False):
        dl.pause()
        if hasattr(dl, "discard"):
            threading.Thread(target=lambda: (dl._thread and dl._thread.join(5), dl.discard()),
                             daemon=True).start()
        with self.lock:
            if dl in self.downloads:
                self.downloads.remove(dl)
        if delete_file and dl.path:
            def rm():
                if dl._thread:
                    dl._thread.join(5)
                for p in (dl.path, dl.path + ".part", dl.path + ".kilat", dl.path + ".aria2"):
                    try:
                        if os.path.isdir(p):
                            import shutil
                            shutil.rmtree(p, ignore_errors=True)
                        elif os.path.exists(p):
                            os.remove(p)
                    except OSError:
                        pass
            threading.Thread(target=rm, daemon=True).start()

    def tick(self):
        for d in list(self.downloads):
            if d.status == "siap" and not d.post_done and not getattr(d, "_post_running", False):
                d._post_running = True
                import post
                threading.Thread(target=post.run, args=(d, self), daemon=True).start()
        with self.lock:
            running = sum(1 for d in self.downloads if d.is_running() and d.status != "seed")
            for d in reversed(self.downloads):
                if running >= int(self.settings["max_parallel"]):
                    break
                if d.status == "menunggu" and not d.is_running():
                    d.start()
                    running += 1
