"""Buka port torrent pada router secara automatik (UPnP IGD)."""
import ipaddress
import threading

STATE = {"status": "belum", "detail": "", "port": None, "external_ip": ""}
_lock = threading.Lock()
_mapped = []


def _private(ip):
    try:
        a = ipaddress.ip_address(ip)
        return a.is_private or ip.startswith("100.") and a in ipaddress.ip_network("100.64.0.0/10")
    except ValueError:
        return False


def open_port(port):
    with _lock:
        STATE.update(status="mencuba", port=port, detail="")
        try:
            import miniupnpc
        except ImportError:
            STATE.update(status="tiada", detail="pustaka miniupnpc belum dipasang (jalankan setup.bat)")
            return STATE
        try:
            u = miniupnpc.UPnP()
            u.discoverdelay = 2000
            if u.discover() == 0:
                raise IOError("router tidak menjawab UPnP (mungkin dimatikan dalam tetapan router)")
            u.selectigd()
            ext = u.externalipaddress() or ""
            for proto in ("TCP", "UDP"):
                try:
                    u.deleteportmapping(port, proto)
                except Exception:
                    pass
                u.addportmapping(port, proto, u.lanaddr, port, "Kilat torrent", "")
                _mapped.append((u, port, proto))
            if ext and _private(ext):
                STATE.update(status="cgnat", external_ip=ext,
                             detail=f"Port dibuka pada router, tetapi ISP guna CGNAT ({ext}) — peer luar "
                                    "tetap tidak boleh sambung terus. Minta IP awam daripada ISP.")
            else:
                STATE.update(status="terbuka", external_ip=ext, detail=f"Port {port} TCP/UDP dibuka pada router")
        except Exception as e:
            msg = str(e)
            if msg in ("", "Success", "No UPnP device discovered") or "IGD" in msg:
                msg = ("router UPnP tidak dijumpai — hidupkan UPnP dalam tetapan router, atau buka port "
                       f"{port} (TCP & UDP) secara manual")
            STATE.update(status="gagal", detail=msg[:200])
        return STATE


def close_ports():
    for u, port, proto in _mapped:
        try:
            u.deleteportmapping(port, proto)
        except Exception:
            pass
    _mapped.clear()
