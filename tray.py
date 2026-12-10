"""Kilat — ikon dulang sistem + notifikasi Windows (#6)."""
import os
import threading

ICON = None


def start(base_dir, on_open, on_pause_all, on_resume_all, on_quit):
    """Mulakan ikon dulang. Pulangkan True jika berjaya (pystray tersedia)."""
    global ICON
    try:
        import pystray
        from PIL import Image
    except Exception:          # tiada pystray / tiada paparan
        return False
    try:
        ico = os.path.join(base_dir, "kilat.ico")
        img = Image.open(ico) if os.path.exists(ico) else Image.new("RGB", (64, 64), "#E6FF4A")
        menu = pystray.Menu(
            pystray.MenuItem("Buka Kilat", lambda: on_open(), default=True),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Jeda semua", lambda: on_pause_all()),
            pystray.MenuItem("Sambung semua", lambda: on_resume_all()),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Keluar", lambda: on_quit()),
        )
        ICON = pystray.Icon("Kilat", img, "Kilat — Pengurus Muat Turun", menu)
        threading.Thread(target=ICON.run, daemon=True).start()
        return True
    except Exception:
        ICON = None
        return False


def notify(title, message):
    if ICON is None:
        return
    try:
        ICON.notify(message[:240], title[:60])
    except Exception:
        pass


def set_tooltip(text):
    if ICON is not None:
        try:
            ICON.title = text[:120]
        except Exception:
            pass


def stop():
    global ICON
    if ICON is not None:
        try:
            ICON.stop()
        except Exception:
            pass
    ICON = None
