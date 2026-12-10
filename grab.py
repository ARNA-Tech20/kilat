"""Kilat — muat turun pukal (#8), penangkap laman (#9), senarai playlist (#10)."""
import itertools
import os
import re
import urllib.parse
from html.parser import HTMLParser

from engine import open_follow

DEFAULT_EXTS = ("zip rar 7z iso exe msi apk pdf doc docx xls xlsx ppt pptx mp4 mkv avi mov webm mp3 "
                "flac m4a wav jpg jpeg png gif webp torrent epub").split()
PAT = re.compile(r"\[(\d+)-(\d+)(?::(\d+))?\]|\[([a-zA-Z])-([a-zA-Z])\]")
MAX_ITEMS = 5000


# ---------------------------------------------------------------- pukal
def expand(text):
    """'gambar[001-003].jpg' -> gambar001.jpg, gambar002.jpg, gambar003.jpg (boleh banyak corak)."""
    out = []
    for line in text.splitlines():
        line = line.strip()
        if not line or not re.match(r"^(https?://|magnet:\?)", line, re.I):
            continue
        parts, ranges, last = [], [], 0
        for m in PAT.finditer(line):
            parts.append(line[last:m.start()])
            if m.group(1) is not None:
                a, b, step = int(m.group(1)), int(m.group(2)), int(m.group(3) or 1)
                w = len(m.group(1)) if m.group(1).startswith("0") else 0
                rng = range(a, b + 1, step) if a <= b else range(a, b - 1, -step)
                ranges.append([str(i).zfill(w) for i in rng])
            else:
                a, b = ord(m.group(4)), ord(m.group(5))
                ranges.append([chr(c) for c in range(min(a, b), max(a, b) + 1)])
            last = m.end()
        parts.append(line[last:])
        if not ranges:
            out.append(line)
        else:
            for combo in itertools.product(*ranges):
                out.append("".join(p + (combo[i] if i < len(combo) else "") for i, p in enumerate(parts)))
                if len(out) >= MAX_ITEMS:
                    return out
    seen = set()
    return [u for u in out if not (u in seen or seen.add(u))]


# ---------------------------------------------------------------- penangkap laman
class _Links(HTMLParser):
    ATTRS = {"a": "href", "img": "src", "source": "src", "video": "src", "audio": "src",
             "link": "href", "embed": "src", "iframe": "src", "track": "src"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links = []
        self.title = ""
        self._in_title = False
        self._text_for = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        key = self.ATTRS.get(tag)
        if key and a.get(key):
            self.links.append([a[key], a.get("title") or a.get("alt") or "", tag])
            self._text_for = self.links[-1] if tag == "a" else None
        if tag == "img" and a.get("data-src"):
            self.links.append([a["data-src"], a.get("alt") or "", "img"])
        if tag == "title":
            self._in_title = True

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False
        if tag == "a":
            self._text_for = None

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        elif self._text_for is not None and not self._text_for[1]:
            self._text_for[1] = data.strip()[:120]


def _fetch_html(url, headers):
    conn, resp, final = open_follow(url, headers or {})
    try:
        ctype = (resp.getheader("Content-Type") or "").lower()
        if resp.status >= 400:
            raise IOError(f"HTTP {resp.status}")
        if "html" not in ctype and "xml" not in ctype:
            return None, final
        raw = resp.read(4_000_000)
        enc = re.search(r"charset=([\w-]+)", ctype)
        return raw.decode(enc.group(1) if enc else "utf-8", "replace"), final
    finally:
        resp.close()
        conn.close()


def _ext(u):
    p = urllib.parse.urlparse(u).path.lower()
    m = re.search(r"\.([a-z0-9]{1,5})$", p)
    return m.group(1) if m else ""


def grab(url, exts=None, depth=0, same_domain=True, headers=None, max_pages=25):
    exts = {e.lower().lstrip(".") for e in (exts or DEFAULT_EXTS) if e}
    host = urllib.parse.urlparse(url).hostname
    seen_pages, found, title = set(), {}, ""
    queue = [(url, 0)]
    while queue and len(seen_pages) < max_pages:
        page, d = queue.pop(0)
        if page in seen_pages:
            continue
        seen_pages.add(page)
        try:
            text, final = _fetch_html(page, headers)
        except Exception:
            if page == url:
                raise
            continue
        if text is None:
            continue
        p = _Links()
        try:
            p.feed(text)
        except Exception:
            pass
        if page == url:
            title = p.title.strip()
        # pautan dalam teks / skrip juga
        for m in re.finditer(r"https?://[^\s\"'<>\\)]+", text):
            p.links.append([m.group(0), "", "text"])
        for href, label, tag in p.links:
            if href.startswith(("javascript:", "mailto:", "#", "data:")):
                continue
            absu = urllib.parse.urljoin(final, href.strip()).split("#")[0]
            if absu.lower().startswith("magnet:"):
                found.setdefault(absu, {"url": absu, "name": label or "magnet", "ext": "magnet", "page": page})
                continue
            if not absu.startswith(("http://", "https://")):
                continue
            e = _ext(absu)
            if e in exts:
                name = urllib.parse.unquote(os.path.basename(urllib.parse.urlparse(absu).path))
                found.setdefault(absu, {"url": absu, "name": name, "label": label, "ext": e, "page": page})
            elif d < depth and tag == "a" and e in ("", "html", "htm", "php", "asp", "aspx") and \
                    (not same_domain or urllib.parse.urlparse(absu).hostname == host):
                queue.append((absu, d + 1))
        if len(found) >= MAX_ITEMS:
            break
    return {"title": title, "pages": len(seen_pages), "items": list(found.values())[:MAX_ITEMS]}


# ---------------------------------------------------------------- playlist (yt-dlp)
def is_playlist(url):
    u = urllib.parse.urlparse(url)
    h = (u.hostname or "").lower()
    q = urllib.parse.parse_qs(u.query)
    if "youtube.com" in h or "youtu.be" in h:
        return "list" in q or u.path.startswith("/playlist") or "/@" in u.path or u.path.startswith(("/c/", "/channel/"))
    return False


def playlist(url, limit=500):
    import yt_dlp
    opts = {"quiet": True, "no_warnings": True, "extract_flat": "in_playlist", "playlistend": limit,
            "skip_download": True}
    with yt_dlp.YoutubeDL(opts) as y:
        info = y.extract_info(url, download=False)
    items = []
    for e in info.get("entries") or []:
        if not e:
            continue
        u = e.get("url") or e.get("webpage_url") or ""
        if u and not u.startswith("http") and e.get("ie_key") == "Youtube":
            u = "https://www.youtube.com/watch?v=" + u
        elif not u and e.get("id"):
            u = "https://www.youtube.com/watch?v=" + e["id"]
        items.append({"url": u, "name": e.get("title") or u, "duration": e.get("duration"),
                      "ext": "video"})
    return {"title": info.get("title") or "Playlist", "items": items}
