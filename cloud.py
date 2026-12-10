"""Kilat — penyelesai pautan awan.

Tukar pautan perkongsian (Google Drive, Dropbox, OneDrive/SharePoint, MediaFire, Mega)
kepada pautan muat turun terus supaya enjin Kilat boleh guna berbilang sambungan.
"""
import base64
import html
import json
import random
import re
import struct
import urllib.parse
import urllib.request

from engine import SSL_CTX, open_follow, safe_name

GD_ID = re.compile(r"(?:/file/d/|/open\?id=|[?&]id=|/uc\?(?:[^#]*&)?id=)([\w-]{20,})")


def provider(url):
    h = (urllib.parse.urlparse(url).hostname or "").lower()
    if h.endswith("drive.google.com") or h.endswith("drive.usercontent.google.com") or (
            h == "docs.google.com" and "/file/" in url):
        return "Google Drive"
    if h.endswith("dropbox.com"):
        return "Dropbox"
    if h in ("1drv.ms", "onedrive.live.com") or h.endswith(".sharepoint.com"):
        return "OneDrive"
    if h.endswith("mediafire.com"):
        return "MediaFire"
    if h in ("mega.nz", "mega.co.nz", "www.mega.nz"):
        return "Mega"
    return None


def detect(url):
    return provider(url) is not None


def _get_text(url, headers=None, limit=600_000):
    conn, resp, final = open_follow(url, headers or {})
    try:
        if resp.status >= 400:
            raise IOError(f"HTTP {resp.status}")
        return resp.read(limit).decode("utf-8", "replace"), final, resp.getheader("Content-Type", "")
    finally:
        resp.close()
        conn.close()


# ---------------------------------------------------------------- Google Drive
def gdrive(url):
    m = GD_ID.search(url)
    if not m:
        if "/folders/" in url:
            raise IOError("Pautan folder Google Drive belum disokong — kongsi fail satu persatu")
        raise IOError("ID fail Google Drive tidak dijumpai dalam pautan")
    fid = m.group(1)
    direct = f"https://drive.usercontent.google.com/download?id={fid}&export=download&confirm=t"
    conn, resp, final = open_follow(direct, {}, "bytes=0-0")
    try:
        ctype = resp.getheader("Content-Type", "") or ""
        if resp.status in (200, 206) and "text/html" not in ctype:
            return {"url": direct}
        page = resp.read(400_000).decode("utf-8", "replace")
    finally:
        resp.close()
        conn.close()
    # halaman amaran "tidak dapat imbas virus" -> ambil borang
    form = re.search(r'<form[^>]+id="download-form"[^>]+action="([^"]+)"(.*?)</form>', page, re.S)
    if form:
        action = html.unescape(form.group(1))
        fields = dict(re.findall(r'<input[^>]+name="([^"]+)"[^>]+value="([^"]*)"', form.group(2)))
        return {"url": action + "?" + urllib.parse.urlencode(fields)}
    if "quota" in page.lower() or "too many users" in page.lower():
        raise IOError("Google Drive: kuota muat turun fail ini dah habis untuk hari ini — cuba esok")
    if "ServiceLogin" in page or "accounts.google.com" in page:
        raise IOError("Google Drive: fail ini peribadi — tukar perkongsian ke 'Sesiapa yang ada pautan'")
    raise IOError("Google Drive: tidak dapat mencari pautan muat turun")


# ---------------------------------------------------------------- Dropbox
def dropbox(url):
    u = urllib.parse.urlparse(url)
    q = dict(urllib.parse.parse_qsl(u.query))
    q["dl"] = "1"
    return {"url": urllib.parse.urlunparse(u._replace(query=urllib.parse.urlencode(q)))}


# ---------------------------------------------------------------- OneDrive / SharePoint
def onedrive(url):
    h = (urllib.parse.urlparse(url).hostname or "").lower()
    if h.endswith(".sharepoint.com"):
        u = urllib.parse.urlparse(url)
        q = dict(urllib.parse.parse_qsl(u.query))
        q["download"] = "1"
        return {"url": urllib.parse.urlunparse(u._replace(query=urllib.parse.urlencode(q)))}
    token = "u!" + base64.urlsafe_b64encode(url.encode()).decode().rstrip("=")
    return {"url": f"https://api.onedrive.com/v1.0/shares/{token}/root/content"}


# ---------------------------------------------------------------- MediaFire
def mediafire(url):
    page, _, _ = _get_text(url)
    m = re.search(r'href="(https?://download\d*\.mediafire\.com/[^"]+)"', page)
    if m:
        return {"url": html.unescape(m.group(1))}
    m = re.search(r'data-scrambled-url="([^"]+)"', page)
    if m:
        return {"url": base64.b64decode(m.group(1)).decode()}
    if "File Removed" in page or "file-removed" in page:
        raise IOError("MediaFire: fail ini telah dipadam")
    raise IOError("MediaFire: butang muat turun tidak dijumpai")


# ---------------------------------------------------------------- Mega (fail awam)
def _b64url(s):
    s = s.replace("-", "+").replace("_", "/").replace(",", "")
    return base64.b64decode(s + "=" * (-len(s) % 4))


def mega_keys(key_b64):
    k = struct.unpack(">8I", _b64url(key_b64)[:32])
    aes = struct.pack(">4I", k[0] ^ k[4], k[1] ^ k[5], k[2] ^ k[6], k[3] ^ k[7])
    iv = struct.pack(">2I", k[4], k[5])
    return aes, iv


def mega_attr(at_b64, aes):
    from Crypto.Cipher import AES
    raw = AES.new(aes, AES.MODE_CBC, b"\0" * 16).decrypt(_b64url(at_b64))
    if not raw.startswith(b"MEGA"):
        raise IOError("Mega: kunci dalam pautan salah")
    return json.loads(raw[4:].rstrip(b"\0").decode("utf-8", "replace"))


MEGA_API = "https://g.api.mega.co.nz/cs"
MEGA_ERR = {-9: "fail tidak wujud / dipadam", -11: "akses ditolak", -16: "akaun pemilik disekat",
            -17: "kuota dilampaui", -18: "pelayan Mega sibuk, cuba sebentar lagi"}


def mega(url):
    m = re.search(r"/file/([\w-]+)#([\w,-]+)", url) or re.search(r"#!([\w-]+)!([\w,-]+)", url)
    if not m:
        if "/folder/" in url or "#F!" in url:
            raise IOError("Pautan folder Mega belum disokong — kongsi fail satu persatu")
        raise IOError("Pautan Mega tidak lengkap (perlu ada kunci selepas #)")
    fid, key = m.group(1), m.group(2)
    try:
        from Crypto.Cipher import AES  # noqa
    except ImportError:
        raise IOError("Mega perlukan pycryptodome — jalankan setup.bat")
    aes, iv = mega_keys(key)
    body = json.dumps([{"a": "g", "g": 1, "p": fid}]).encode()
    req = urllib.request.Request(f"{MEGA_API}?id={random.randint(0, 2**31)}", data=body,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=20, context=SSL_CTX) as r:
        out = json.load(r)
    res = out[0] if isinstance(out, list) else out
    if isinstance(res, int):
        raise IOError("Mega: " + MEGA_ERR.get(res, f"ralat {res}"))
    if "g" not in res:
        raise IOError("Mega: pautan muat turun tidak diberi (mungkin kuota pemindahan dilampaui)")
    name = mega_attr(res["at"], aes).get("n", "mega_fail")
    return {"url": res["g"], "filename": safe_name(name), "size": res.get("s"),
            "mega": {"key": aes.hex(), "iv": iv.hex()}}


def mega_decrypt(path, mega_info, progress=None):
    """Dekripsi fail Mega (AES-128-CTR) di tempat yang sama, sedikit demi sedikit."""
    from Crypto.Cipher import AES
    import os
    c = AES.new(bytes.fromhex(mega_info["key"]), AES.MODE_CTR,
                nonce=bytes.fromhex(mega_info["iv"]), initial_value=0)
    size = os.path.getsize(path)
    done = 0
    with open(path, "r+b") as f:
        while True:
            pos = f.tell()
            buf = f.read(8 * 1024 * 1024)
            if not buf:
                break
            f.seek(pos)
            f.write(c.decrypt(buf))
            done += len(buf)
            if progress:
                progress(done / max(size, 1))


RESOLVERS = {"Google Drive": gdrive, "Dropbox": dropbox, "OneDrive": onedrive,
             "MediaFire": mediafire, "Mega": mega}


def resolve(url):
    p = provider(url)
    if not p:
        return None
    r = RESOLVERS[p](url)
    r["provider"] = p
    return r
