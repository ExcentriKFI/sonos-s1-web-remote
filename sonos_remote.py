"""Sonos S1 Web Remote - a small local web server.

Open it from any browser on your home network (phone, tablet, PC). The Sonos players
still stream the music files from your network share themselves: this app only sends
commands to Sonos and shows your library with album covers.

Settings: edit the SETTINGS block below, or set the matching environment variables.
"""
import hashlib
import io
import os
import socket
import sys
import threading
import time
import urllib.parse

import soco
from flask import Flask, abort, jsonify, request, send_file, send_from_directory
from mutagen import File as MFile
from mutagen.flac import FLAC
from PIL import Image

# ---------------------------------------------------------------- SETTINGS
# Folder on THIS PC that you shared with Sonos (Settings > Manage Music Library in the S1 app).
# Used only to read album covers. Example: r"D:\Music"
MUSIC_ROOT = os.environ.get("SONOS_MUSIC_ROOT", r"D:\Music")
# Optional: IP address of one Sonos player, used if automatic discovery fails. Example: "192.168.1.50"
SONOS_IP = os.environ.get("SONOS_IP", "")
# Optional: room to control (exact name as shown in the Sonos app). Empty = first room found.
SONOS_ROOM = os.environ.get("SONOS_ROOM", "")
# Port of the web page: http://<this-pc>:PORT
PORT = int(os.environ.get("SONOS_REMOTE_PORT", "8000"))
# -------------------------------------------------------------------------

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(HERE, "cache")
STATIC = os.path.join(HERE, "static")
os.makedirs(CACHE, exist_ok=True)

app = Flask(__name__, static_folder=None)
_lock = threading.Lock()
_state = {"device": None, "albums": None, "by_id": {}, "share_prefix": None}


# ---------------------------------------------------------------- Sonos
def device():
    """Group coordinator to control (discovery, else SONOS_IP)."""
    if _state["device"] is None:
        dev = None
        try:
            found = soco.discover(timeout=4) or set()
            coords = sorted((d for d in found if d.is_coordinator), key=lambda d: d.player_name)
            if SONOS_ROOM:
                named = [d for d in found if d.player_name.lower() == SONOS_ROOM.lower()]
                coords = [named[0].group.coordinator] if named else coords
            dev = coords[0] if coords else None
        except Exception:
            dev = None
        if dev is None and SONOS_IP:
            dev = soco.SoCo(SONOS_IP).group.coordinator
        if dev is None:
            raise RuntimeError("no Sonos player found (set SONOS_IP)")
        _state["device"] = dev
    return _state["device"]


def share_prefix():
    """'x-file-cifs://PC/Share/' : how Sonos addresses files of the (first) library share."""
    if _state["share_prefix"] is None:
        shares = device().music_library.list_library_shares()
        share = shares[0] if shares else ""
        _state["share_prefix"] = "x-file-cifs:" + share.rstrip("/") + "/"
    return _state["share_prefix"]


def load_albums(force=False):
    with _lock:
        if _state["albums"] is not None and not force:
            return _state["albums"]
        ml = device().music_library
        res = ml.get_albums(complete_result=True)
        albums, by_id = [], {}
        for a in res:
            art = a.album_art_uri or ""
            u = urllib.parse.parse_qs(urllib.parse.urlparse(art).query).get("u", [""])[0]
            item = {"id": a.item_id, "title": a.title or "", "artist": getattr(a, "creator", "") or "", "art": u}
            albums.append(item)
            by_id[a.item_id] = a
        _state["albums"], _state["by_id"] = albums, by_id
        return albums


# ---------------------------------------------------------------- covers
def local_path(cifs_uri):
    """Local file path from its Sonos address (x-file-cifs://...), restricted to MUSIC_ROOT."""
    pre = share_prefix()
    if not cifs_uri or not cifs_uri.lower().startswith(pre.lower()):
        return None
    rel = urllib.parse.unquote(cifs_uri[len(pre):]).replace("/", os.sep)
    p = os.path.normpath(os.path.join(MUSIC_ROOT, rel))
    root = os.path.normpath(MUSIC_ROOT)
    return p if p.startswith(root + os.sep) else None


def cover_bytes(track_path):
    """folder.jpg / cover.jpg / front.jpg (or the largest image) in the album folder, else embedded art."""
    d = os.path.dirname(track_path)
    try:
        imgs = [f for f in os.listdir(d) if f.lower().endswith((".jpg", ".jpeg", ".png"))]
    except OSError:
        imgs = []
    if imgs:
        imgs.sort(key=lambda f: (0 if f.lower().startswith(("folder", "cover", "front")) else 1,
                                 -os.path.getsize(os.path.join(d, f))))
        with open(os.path.join(d, imgs[0]), "rb") as fh:
            return fh.read()
    try:
        if track_path.lower().endswith(".flac"):
            pics = FLAC(track_path).pictures
            if pics:
                return pics[0].data
        else:
            t = MFile(track_path).tags
            for k in (t.keys() if t else []):
                if k.startswith("APIC"):
                    return t[k].data
    except Exception:
        pass
    return None


@app.get("/art")
def art():
    uri = request.args.get("u", "")
    size = max(64, min(int(request.args.get("s", 400)), 1200))
    path = local_path(uri)
    if not path:
        abort(404)
    key = hashlib.sha1(f"{os.path.dirname(path)}|{size}".encode("utf-8")).hexdigest()
    cached = os.path.join(CACHE, key + ".jpg")
    if not os.path.exists(cached):
        data = cover_bytes(path)
        if not data:
            return send_from_directory(STATIC, "placeholder.svg", max_age=3600)
        im = Image.open(io.BytesIO(data)).convert("RGB")
        w, h = im.size
        side = min(w, h)
        im = im.crop(((w - side) // 2, (h - side) // 2, (w + side) // 2, (h + side) // 2))
        if side > size:
            im = im.resize((size, size), Image.LANCZOS)
        im.save(cached, "JPEG", quality=86)
    return send_file(cached, mimetype="image/jpeg", max_age=7 * 86400)


# ---------------------------------------------------------------- API
@app.get("/api/albums")
def api_albums():
    return jsonify(load_albums(force=request.args.get("refresh") == "1"))


@app.get("/api/tracks")
def api_tracks():
    load_albums()
    album = _state["by_id"].get(request.args.get("id", ""))
    if album is None:
        abort(404)
    tracks = device().music_library.browse(album, max_items=1000)
    return jsonify([{"title": t.title, "artist": getattr(t, "creator", "") or "",
                     "uri": t.resources[0].uri if t.resources else ""} for t in tracks])


@app.post("/api/play")
def api_play():
    body = request.get_json(force=True)
    load_albums()
    album = _state["by_id"].get(body.get("id", ""))
    if album is None:
        abort(404)
    d = device()
    d.clear_queue()
    d.add_to_queue(album)
    d.play_from_queue(int(body.get("track", 0)))
    return jsonify(ok=True)


@app.post("/api/control")
def api_control():
    body = request.get_json(force=True)
    d = device()
    action = body.get("action")
    try:
        if action == "toggle":
            state = d.get_current_transport_info()["current_transport_state"]
            d.pause() if state == "PLAYING" else d.play()
        elif action == "next":
            d.next()
        elif action == "previous":
            d.previous()
        elif action == "volume":
            d.volume = max(0, min(100, int(body.get("value", d.volume))))
            if d.mute:
                d.mute = False
        elif action == "mute":
            d.mute = not d.mute
        elif action == "seek":
            s = int(body.get("value", 0))
            d.seek(f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}")
        elif action == "queue":
            d.play_from_queue(int(body.get("value", 0)))
    except soco.exceptions.SoCoUPnPException as e:
        return jsonify(ok=False, error=str(e)), 409
    return jsonify(ok=True)


def to_s(hms):
    try:
        h, m, s = (int(x) for x in (hms or "0:00:00").split(":"))
        return h * 3600 + m * 60 + s
    except ValueError:
        return 0


@app.get("/api/status")
def api_status():
    d = device()
    t = d.get_current_track_info()
    state = d.get_current_transport_info()["current_transport_state"]
    return jsonify({
        "room": d.player_name, "state": state, "volume": d.volume, "mute": d.mute,
        "title": t.get("title", ""), "artist": t.get("artist", ""), "album": t.get("album", ""),
        "uri": t.get("uri", ""), "position": to_s(t.get("position")), "duration": to_s(t.get("duration")),
        "index": int(t.get("playlist_position") or 1) - 1,
    })


@app.get("/api/queue")
def api_queue():
    q = device().get_queue(max_items=500)
    return jsonify([{"title": i.title, "artist": getattr(i, "creator", "") or "",
                     "uri": i.resources[0].uri if i.resources else ""} for i in q])


@app.post("/api/reindex")
def api_reindex():
    device().music_library.start_library_update()
    return jsonify(ok=True)


@app.get("/api/indexing")
def api_indexing():
    """Is Sonos indexing? When it is done, reload the album list and return the new total."""
    updating = device().music_library.library_updating
    out = {"updating": updating}
    if not updating and request.args.get("reload") == "1":
        before = len(_state["albums"] or [])
        out["albums"] = len(load_albums(force=True))
        out["before"] = before
    return jsonify(out)


@app.get("/api/eq")
def api_eq_get():
    d = device()
    return jsonify(bass=d.bass, treble=d.treble, loudness=d.loudness)


@app.post("/api/eq")
def api_eq_set():
    body = request.get_json(force=True)
    d = device()
    if "bass" in body:
        d.bass = max(-10, min(10, int(body["bass"])))
    if "treble" in body:
        d.treble = max(-10, min(10, int(body["treble"])))
    if "loudness" in body:
        d.loudness = bool(body["loudness"])
    return jsonify(bass=d.bass, treble=d.treble, loudness=d.loudness)


# ---------------------------------------------------------------- pages
@app.get("/")
def index():
    return send_from_directory(STATIC, "index.html", max_age=0)


@app.get("/<path:name>")
def static_files(name):
    return send_from_directory(STATIC, name)


def lan_ip():
    """This PC's address on the network that reaches the Sonos player."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        target = _state["device"].ip_address if _state["device"] else (SONOS_IP or "192.168.0.1")
        s.connect((target, 1400))
        return s.getsockname()[0]
    except OSError:
        return "?"
    finally:
        s.close()


@app.get("/api/info")
def api_info():
    return jsonify(phone_url=f"http://{lan_ip()}:{PORT}")


def warm_up():
    """Connect to Sonos in the background; retry while the network is not ready
    (at Windows start-up, Wi-Fi may come up after this app)."""
    if not os.path.isdir(MUSIC_ROOT):
        print(f"WARNING: MUSIC_ROOT not found: {MUSIC_ROOT} - album covers will not show.")
    while True:
        try:
            d = device()
            print(f"Sonos found: {d.player_name} ({d.ip_address})")
            print(f"Library share: {share_prefix()}")
            print(f"Library: {len(load_albums())} albums.")
            print(f"\n  Remote ready!\n  On this PC : http://localhost:{PORT}")
            print(f"  On a phone : http://{lan_ip()}:{PORT}   (same Wi-Fi)\n")
            if "--log" not in sys.argv:
                print("  Keep this window open (it can be minimized). Closing it stops the remote.")
            return
        except Exception as e:
            print(f"Sonos not reachable yet ({e.__class__.__name__}: {e}), retrying in 10 s...")
            _state["device"] = None
            time.sleep(10)


if __name__ == "__main__":
    from waitress import serve
    import webbrowser
    open_browser = "--open" in sys.argv
    # Already running? Just open the page.
    with socket.socket() as probe:
        if probe.connect_ex(("127.0.0.1", PORT)) == 0:
            if open_browser:
                webbrowser.open(f"http://localhost:{PORT}")
            sys.exit(0)
    if sys.stdout is None or "--log" in sys.argv:  # started without a window: log to a file
        sys.stdout = sys.stderr = open(os.path.join(CACHE, "remote.log"), "w", encoding="utf-8", buffering=1)
    else:
        sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)
    print(time.strftime("Started %Y-%m-%d %H:%M:%S"))
    threading.Thread(target=warm_up, daemon=True).start()
    if open_browser:
        threading.Timer(1.5, webbrowser.open, args=(f"http://localhost:{PORT}",)).start()
    serve(app, host="0.0.0.0", port=PORT, threads=8)
