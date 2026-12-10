"""Kilat — proses selepas siap: sahkan checksum (#13), susun ikut jenis (#5), ekstrak arkib (#11)."""
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tarfile
import zipfile

CATEGORIES = {
    "Video": "mp4 mkv avi mov webm m4v ts flv wmv 3gp mpg mpeg",
    "Muzik": "mp3 m4a flac wav aac ogg opus wma",
    "Dokumen": "pdf doc docx xls xlsx ppt pptx txt csv epub odt ods rtf md",
    "Gambar": "jpg jpeg png gif webp bmp svg heic tif tiff raw psd",
    "Program": "exe msi apk apks xapk dmg pkg deb rpm appimage bat",
    "Arkib": "zip rar 7z tar gz tgz xz bz2 iso img cab zst",
}
EXT2CAT = {e: c for c, exts in CATEGORIES.items() for e in exts.split()}
HASHES = {32: "md5", 40: "sha1", 64: "sha256", 128: "sha512"}
ARCHIVE = re.compile(r"\.(zip|7z|rar|tar|tgz|tar\.gz|tar\.xz|tar\.bz2)$", re.I)
LATER_PART = re.compile(r"(\.part0*[2-9]\d*\.rar|\.part0*1\d+\.rar|\.r\d\d|\.z\d\d|\.7z\.0*[2-9]\d*)$", re.I)
NO_WINDOW = 0x08000000 if sys.platform.startswith("win") else 0


def category_of(dl):
    if dl.kind == "torrent" and dl.path and os.path.isdir(dl.path):
        return "Torrent"
    name = (dl.filename or "").lower()
    if name.endswith((".tar.gz", ".tar.xz", ".tar.bz2")):
        return "Arkib"
    ext = os.path.splitext(name)[1].lstrip(".")
    if dl.kind == "video" and ext not in ("mp3", "m4a"):
        return "Video"
    return EXT2CAT.get(ext, "Lain-lain")


def file_hash(path, algo="sha256", progress=None):
    h = hashlib.new(algo)
    size = max(os.path.getsize(path), 1)
    done = 0
    with open(path, "rb") as f:
        while True:
            b = f.read(4 * 1024 * 1024)
            if not b:
                break
            h.update(b)
            done += len(b)
            if progress:
                progress(done / size)
    return h.hexdigest()


def verify(dl, expected=None):
    """Kira hash; jika ada checksum dijangka, bandingkan. Pulangkan dict hasil."""
    exp = (expected if expected is not None else dl.expect_hash or "").strip().lower()
    exp = re.sub(r"[^0-9a-f]", "", exp)
    algo = HASHES.get(len(exp), "sha256")
    if not dl.path or not os.path.isfile(dl.path):
        raise IOError("Fail tidak dijumpai untuk disahkan")
    val = file_hash(dl.path, algo, lambda f: setattr(dl, "post_note", f"mengira {algo.upper()}… {f*100:.0f}%"))
    dl.hash = {"algo": algo, "value": val, "ok": (val == exp) if exp else None, "expected": exp}
    if exp:
        dl.expect_hash = exp
    return dl.hash


def find_7z():
    try:
        from extras import find_tool          # folder tools di sebelah Kilat.exe (dibundel)
        t = find_tool("7z")
        if t:
            return t
    except Exception:
        pass
    cands = [os.path.join(os.path.dirname(os.path.abspath(__file__)), "tools", "7z.exe"),
             os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "7-Zip", "7z.exe"),
             os.path.join(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"), "7-Zip", "7z.exe")]
    for c in cands:
        if os.path.isfile(c):
            return c
    return shutil.which("7z") or shutil.which("7zz")


def _safe_members(names, dest):
    root = os.path.realpath(dest)
    for n in names:
        p = os.path.realpath(os.path.join(dest, n))
        if not (p == root or p.startswith(root + os.sep)):
            raise IOError(f"Arkib mengandungi laluan berbahaya: {n}")


def _flatten(dest):
    """Jika arkib hanya ada SATU folder utama, elak folder bersarang (Nama/Nama/...)."""
    try:
        items = os.listdir(dest)
        if len(items) == 1 and os.path.isdir(os.path.join(dest, items[0])):
            inner = os.path.join(dest, items[0])
            tmp = dest + ".__kilat_tmp"
            os.rename(inner, tmp)
            os.rmdir(dest)
            os.rename(tmp, dest)
    except OSError:
        pass
    return dest


def extract(path, dl=None):
    """Ekstrak ke folder bernama sama dengan arkib. Pulangkan laluan folder."""
    return _flatten(_extract(path, dl))


def _extract(path, dl=None):
    name = os.path.basename(path)
    stem = re.sub(r"(\.part0*1)?\.(zip|7z|rar|tar|tgz|tar\.gz|tar\.xz|tar\.bz2)(\.0*1)?$", "", name, flags=re.I)
    dest, i = os.path.join(os.path.dirname(path), stem), 1
    while os.path.exists(dest):
        dest = os.path.join(os.path.dirname(path), f"{stem} ({i})")
        i += 1
    low = name.lower()
    seven = find_7z()
    if seven:
        r = subprocess.run([seven, "x", "-y", "-p", f"-o{dest}", path], capture_output=True, text=True,
                           creationflags=NO_WINDOW)
        if r.returncode != 0:
            msg = (r.stderr or r.stdout or "").strip().splitlines()
            if any("password" in m.lower() or "Wrong password" in m for m in msg):
                raise IOError("Arkib berkata laluan — ekstrak secara manual")
            raise IOError("7-Zip: " + (msg[-1] if msg else f"kod {r.returncode}"))
        return dest
    os.makedirs(dest)
    try:
        if low.endswith(".zip"):
            with zipfile.ZipFile(path) as z:
                if any(i.flag_bits & 0x1 for i in z.infolist()):
                    raise IOError("Arkib berkata laluan — ekstrak secara manual")
                _safe_members(z.namelist(), dest)
                z.extractall(dest)
        elif low.endswith(".7z"):
            import py7zr
            with py7zr.SevenZipFile(path) as z:
                if z.needs_password():
                    raise IOError("Arkib berkata laluan — ekstrak secara manual")
                _safe_members(z.getnames(), dest)
                z.extractall(dest)
        elif re.search(r"\.(tar|tgz|tar\.gz|tar\.xz|tar\.bz2)$", low):
            with tarfile.open(path) as t:
                _safe_members(t.getnames(), dest)
                try:
                    t.extractall(dest, filter="data")
                except TypeError:
                    t.extractall(dest)
        elif low.endswith(".rar"):
            raise IOError("Fail RAR perlukan 7-Zip — pasang 7-Zip (setup.bat boleh pasangkan)")
        else:
            raise IOError("Jenis arkib tidak disokong")
    except Exception:
        shutil.rmtree(dest, ignore_errors=True)
        raise
    return dest


def _archive_parts(path):
    d, name = os.path.dirname(path), os.path.basename(path)
    base = re.sub(r"(\.part0*1\.rar|\.rar|\.zip|\.7z\.0*1)$", "", name, flags=re.I)
    out = [path]
    for f in os.listdir(d):
        if f != name and f.startswith(base) and LATER_PART.search(f):
            out.append(os.path.join(d, f))
    return out


def run(dl, mgr):
    s = mgr.settings
    notes = []
    try:
        # 1) sahkan checksum
        if dl.expect_hash and dl.path and os.path.isfile(dl.path):
            h = verify(dl)
            notes.append("✔ checksum sepadan" if h["ok"] else "✘ CHECKSUM TIDAK SEPADAN — fail mungkin rosak/diubah")
        # 2) susun ikut jenis (hanya jika disimpan dalam folder lalai)
        if s.get("categorize") and dl.path and os.path.exists(dl.path) and \
                os.path.normcase(os.path.abspath(dl.folder)) == os.path.normcase(os.path.abspath(s["folder"])):
            cat = category_of(dl)
            dest_dir = os.path.join(s["folder"], cat)
            os.makedirs(dest_dir, exist_ok=True)
            base, ext = os.path.splitext(os.path.basename(dl.path))
            if os.path.isdir(dl.path):
                base, ext = os.path.basename(dl.path), ""
            target, i = os.path.join(dest_dir, base + ext), 1
            while os.path.exists(target):
                target = os.path.join(dest_dir, f"{base} ({i}){ext}")
                i += 1
            shutil.move(dl.path, target)
            dl.path, dl.folder, dl.category = target, dest_dir, cat
            dl.filename = os.path.basename(target)
        # 3) ekstrak arkib
        if s.get("auto_extract") and dl.path and os.path.isfile(dl.path) and ARCHIVE.search(dl.path) \
                and not LATER_PART.search(dl.path) and not (dl.hash and dl.hash.get("ok") is False):
            dl.post_note = "mengekstrak…"
            dest = extract(dl.path, dl)
            dl.extracted = dest
            notes.append("diekstrak")
            if s.get("delete_archive"):
                for p in _archive_parts(dl.path):
                    try:
                        os.remove(p)
                    except OSError:
                        pass
                notes.append("arkib dipadam")
    except Exception as e:
        notes.append("⚠ " + str(e)[:160])
    finally:
        dl.post_note = " · ".join(notes)
        dl.post_done = True
        dl._post_running = False
        try:
            mgr.save()
        except Exception:
            pass
