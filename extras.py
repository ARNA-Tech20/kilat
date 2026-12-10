"""Kilat extras: enjin aria2, video (yt-dlp), pengesan alat & clipboard."""
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse

from engine import BaseDownload, probe, register, unique_path, safe_name

APP_DIR = os.path.dirname(os.path.abspath(sys.executable if getattr(sys, "frozen", False) else __file__))
TOOLS_DIRS = [os.path.join(APP_DIR, "tools"), APP_DIR,
              os.path.join(getattr(sys, "_MEIPASS", APP_DIR), "tools")]
NO_WINDOW = 0x08000000 if sys.platform.startswith("win") else 0

VIDEO_HOSTS = ("youtube.com", "youtu.be", "facebook.com", "fb.watch", "instagram.com", "tiktok.com",
               "twitter.com", "x.com", "vimeo.com", "dailymotion.com", "twitch.tv", "reddit.com",
               "bilibili.com", "threads.net", "soundcloud.com")


def find_tool(name):
    exe = name + (".exe" if sys.platform.startswith("win") else "")
    for d in TOOLS_DIRS:
        p = os.path.join(d, exe)
        if os.path.isfile(p):
            return p
    return shutil.which(name)


def has_ytdlp():
    try:
        import yt_dlp  # noqa
        return True
    except Exception:
        return False


def tools_status():
    return {"aria2": bool(find_tool("aria2c")), "ytdlp": has_ytdlp(), "ffmpeg": bool(find_tool("ffmpeg"))}


def is_video_url(url):
    u = urllib.parse.urlparse(url)
    host = (u.hostname or "").lower()
    if re.search(r"\.(zip|rar|7z|exe|msi|iso|apk|pdf|dmg|tar|gz|xz|img|bin|docx?|xlsx?|pptx?)$", u.path, re.I):
        return False
    if any(host == h or host.endswith("." + h) for h in VIDEO_HOSTS):
        return True
    return bool(re.search(r"\.(m3u8|mpd)(\?|$)", u.path + ("?" if u.query else ""), re.I))


def pick_engine(url, engine, settings):
    from torrent import is_torrent
    import cloud
    if is_torrent(url):
        return "torrent"
    if cloud.detect(url):
        return "kilat"          # pautan awan: diselesaikan & dimuat turun oleh enjin Kilat
    if engine == "auto":
        engine = "video" if is_video_url(url) else settings.get("engine", "kilat")
    if engine == "aria2" and not find_tool("aria2c"):
        engine = "kilat"
    if engine == "video" and not has_ytdlp():
        engine = "kilat"
    return engine


# ------------------------------------------------------------------ aria2
@register
class Aria2Download(BaseDownload):
    engine = "aria2"
    own_speed = True
    READOUT = re.compile(r"\[#\w+ (\d+)B?/(\d+)B?\((\d+)%\)(?: CN:(\d+))?(?: SD:\d+)?(?: DL:(\d+)B?)?")

    def _run(self):
        exe = find_tool("aria2c")
        if not exe:
            raise IOError("aria2c tidak dijumpai — letak aria2c.exe dalam folder tools")
        if not self.path:
            p = probe(self.url, self.headers)
            self.final_url, self.size, self.resumable = p["final_url"], p["size"], p["resumable"]
            if not self.filename:
                self.filename = p["filename"]
            os.makedirs(self.folder, exist_ok=True)
            self.path = unique_path(self.folder, self.filename)
            self.filename = os.path.basename(self.path)
        n = int(self.opts.get("max_conns", 16))
        args = [exe, "--continue=true", f"--max-connection-per-server={min(16, n)}", f"--split={n}",
                "--min-split-size=1M", "--file-allocation=none", "--console-log-level=error",
                "--summary-interval=1", "--human-readable=false", "--show-console-readout=true",
                "--enable-color=false", "--auto-file-renaming=false", "--allow-overwrite=true",
                "--max-tries=10", "--retry-wait=2", "--uri-selector=adaptive", "--stream-piece-selector=geom",
                "-d", self.folder, "-o", self.filename]
        ca = os.environ.get("SSL_CERT_FILE")
        if ca and os.path.exists(ca):
            args.append(f"--ca-certificate={ca}")
        for k, v in self.headers.items():
            args += ["--header", f"{k}: {v}"]
        args += [self.final_url] + self.mirrors
        proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                creationflags=NO_WINDOW)
        tail = ""

        def killer():
            self._stop.wait()
            if proc.poll() is None:
                proc.terminate()
        threading.Thread(target=killer, daemon=True).start()
        while True:
            chunk = proc.stdout.read1(4096) if hasattr(proc.stdout, "read1") else proc.stdout.read(512)
            if not chunk:
                break
            tail = (tail + chunk.decode("utf-8", "replace"))[-4000:]
            ms = list(self.READOUT.finditer(tail))
            if ms:
                m = ms[-1]
                self._done, total = int(m.group(1)), int(m.group(2))
                if total:
                    self.size = total
                self.active_conns = int(m.group(4) or 0)
                self.speed = float(m.group(5) or 0)
        rc = proc.wait()
        if self.status == "dijeda" or (self._stop.is_set()):
            self._end_stopped()
        elif rc == 0 and os.path.exists(self.path):
            self.size = os.path.getsize(self.path)
            self._finished_ok()
        else:
            lines = [ln for ln in re.split(r"[\r\n]+", tail) if ln.strip() and not ln.startswith("[#")]
            raise IOError(f"aria2 kod {rc}: " + (lines[-1][:200] if lines else ""))

    def info(self, detail=False):
        out = super().info(detail)
        out.update(tune="", replaced=0, reused=0, ips=0, resumable=True)
        return out


# ------------------------------------------------------------------ video (yt-dlp)
class _Paused(Exception):
    pass


@register
class VideoDownload(BaseDownload):
    engine = "video"
    kind = "video"
    own_speed = True

    def _run(self):
        import yt_dlp
        os.makedirs(self.folder, exist_ok=True)
        ff = find_tool("ffmpeg")
        q = self.opts.get("video_quality", "terbaik")
        cap = {"1080p": "[height<=1080]", "720p": "[height<=720]", "480p": "[height<=480]"}.get(q, "")
        if q == "audio":
            fmt = "ba[ext=m4a]/ba/b"
        elif ff:
            fmt = f"bv*{cap}+ba/b{cap}/b"
        else:
            fmt = f"b{cap}[acodec!=none][vcodec!=none]/b"
        self._phase = 0
        n = int(self.opts.get("max_conns", 16))

        def hook(d):
            if self._stop.is_set():
                raise _Paused()
            if d.get("filename"):
                self.filename = os.path.basename(d["filename"]).replace(".part", "")
            if d["status"] == "downloading":
                tot = d.get("total_bytes") or d.get("total_bytes_estimate")
                if tot:
                    self.size = int(tot)
                self._done = int(d.get("downloaded_bytes") or 0)
                self.speed = float(d.get("speed") or 0)
                fi, fc = d.get("fragment_index"), d.get("fragment_count")
                self.active_conns = min(n, fc) if fc else 1
                part = ("video" if self._phase == 0 else "audio") if ff and q != "audio" else "fail"
                self.note = f"{part}" + (f" · cebisan {fi}/{fc}" if fc else "")
            elif d["status"] == "finished":
                self._phase += 1

        def pp_hook(d):
            if d.get("status") == "started" and d.get("postprocessor") in ("Merger", "FFmpegMerger"):
                self.note = "menggabung video + audio…"

        opts = {"format": fmt, "paths": {"home": self.folder},
                "outtmpl": "%(title).120B [%(id)s].%(ext)s", "windowsfilenames": True,
                "concurrent_fragment_downloads": n, "http_chunk_size": 10 * 1024 * 1024,
                "continuedl": True, "retries": 10, "fragment_retries": 10,
                "quiet": True, "no_warnings": True, "noprogress": True, "noplaylist": True,
                "progress_hooks": [hook], "postprocessor_hooks": [pp_hook],
                "http_headers": {k: v for k, v in self.headers.items() if k in ("Referer", "Cookie")}}
        if ff:
            opts["ffmpeg_location"] = ff
            opts["merge_output_format"] = "mp4"
        if q == "audio" and ff:
            opts["postprocessors"] = [{"key": "FFmpegExtractAudio", "preferredcodec": "mp3"}]
        if self.opts.get("subs") and q != "audio":
            langs = [x.strip() for x in str(self.opts.get("subs_langs") or "ms,en").split(",") if x.strip()]
            opts.update(writesubtitles=True, writeautomaticsub=True,
                        subtitleslangs=langs + [x + "-.*" for x in langs], subtitlesformat="srt/vtt/best")
            pps = opts.setdefault("postprocessors", [])
            if ff:
                pps.append({"key": "FFmpegSubtitlesConvertor", "format": "srt"})
                if self.opts.get("subs_embed", True):
                    pps.append({"key": "FFmpegEmbedSubtitle", "already_have_subtitle": False})
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(self.url, download=True)
                rd = (info.get("requested_downloads") or [{}])[0]
                path = rd.get("filepath") or ydl.prepare_filename(info)
        except Exception as e:
            if self._stop.is_set() or isinstance(e, _Paused) or "_Paused" in repr(e):
                self._end_stopped()
                return
            msg = str(e).replace("ERROR: ", "")
            raise IOError(msg[:300])
        self.path = path
        self.filename = os.path.basename(path)
        if os.path.exists(path):
            self.size = os.path.getsize(path)
        self.note = ""
        self._finished_ok()

    def info(self, detail=False):
        out = super().info(detail)
        out.update(tune="", replaced=0, reused=0, ips=0, resumable=True)
        return out


# ------------------------------------------------------------------ clipboard (Windows)
FILE_EXT = re.compile(r"\.(zip|rar|7z|exe|msi|iso|apk|mp4|mkv|avi|mov|mp3|flac|pdf|dmg|tar|gz|xz|"
                      r"img|bin|docx?|xlsx?|pptx?)(\?|$)", re.I)


def read_clipboard():
    if not sys.platform.startswith("win"):
        return None
    import ctypes
    from ctypes import wintypes
    u32, k32 = ctypes.windll.user32, ctypes.windll.kernel32
    u32.GetClipboardData.restype = wintypes.HANDLE
    k32.GlobalLock.restype = ctypes.c_void_p
    k32.GlobalLock.argtypes = [wintypes.HANDLE]
    k32.GlobalUnlock.argtypes = [wintypes.HANDLE]
    if not u32.OpenClipboard(None):
        return None
    try:
        h = u32.GetClipboardData(13)  # CF_UNICODETEXT
        if not h:
            return None
        p = k32.GlobalLock(h)
        if not p:
            return None
        try:
            return ctypes.wstring_at(p)
        finally:
            k32.GlobalUnlock(h)
    finally:
        u32.CloseClipboard()


def watch_clipboard(mgr):
    last = None
    while True:
        time.sleep(1.0)
        if not mgr.settings.get("clipboard"):
            continue
        try:
            txt = (read_clipboard() or "").strip()
        except Exception:
            continue
        if txt == last:
            continue
        first, last = last is None, txt
        if first:
            continue
        is_magnet = txt.lower().startswith("magnet:?")
        is_link = bool(re.match(r"^https?://\S+$", txt)) and bool(
            FILE_EXT.search(txt) or is_video_url(txt) or txt.lower().split("?")[0].endswith(".torrent"))
        if not (is_magnet or is_link):
            continue
        with mgr.lock:
            if not any(p["url"] == txt for p in mgr.pending):
                mgr.pending.append({"id": str(time.time()), "url": txt, "source": "clipboard",
                                    "filename": "", "headers": {}})


__all__ = ["find_tool", "tools_status", "pick_engine", "is_video_url", "watch_clipboard", "safe_name"]


import torrent  # noqa: E402,F401  (daftar enjin torrent)
