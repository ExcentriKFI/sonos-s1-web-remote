"""Sonos S1 Web Remote - a small local web server.

Open it from any browser on your home network (phone, tablet, PC). The Sonos players
still stream the music files from your network share themselves: this app only sends
commands to Sonos and shows your library with album covers.

Settings: edit the SETTINGS block below, or set the matching environment variables.
"""
import hashlib
import io
import json
import os
import re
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
from soco.data_structures import DidlMusicTrack, DidlResource

from library import TYPES, Library

# ---------------------------------------------------------------- SETTINGS
# Folder on THIS PC that you shared with Sonos (Settings > Manage Music Library in the S1 app).
# The album list, the tags and the covers are read from it. Example: r"D:\Music"
MUSIC_ROOT = os.environ.get("SONOS_MUSIC_ROOT", r"D:\Music")
# Optional: IP address of one Sonos player, used if automatic discovery fails. Example: "192.168.1.50"
SONOS_IP = os.environ.get("SONOS_IP", "")
# Optional: room to control (exact name as shown in the Sonos app). Empty = first room found.
SONOS_ROOM = os.environ.get("SONOS_ROOM", "")
# Port of the web page: http://<this-pc>:PORT
PORT = int(os.environ.get("SONOS_REMOTE_PORT", "8000"))
# Optional: name of the network share, needed only if you have several and the wrong one is used.
# Example: "Music" for \\MY-PC\Music. Empty = the share named like MUSIC_ROOT, else the first one.
SONOS_SHARE = os.environ.get("SONOS_SHARE", "")
# -------------------------------------------------------------------------

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(HERE, "cache")
STATIC = os.path.join(HERE, "static")
os.makedirs(CACHE, exist_ok=True)

app = Flask(__name__, static_folder=None)
_state = {"device": None, "share_prefix": None, "scan": 0.0}
library = Library(MUSIC_ROOT, os.path.join(CACHE, "library.json"))
SCAN_EVERY = 10  # seconds between two checks of the music folder (only while a page is open)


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
    """'x-file-cifs://PC/Share/' : how Sonos addresses the files of the library share."""
    if _state["share_prefix"] is None:
        shares = device().music_library.list_library_shares()
        if not shares:
            raise RuntimeError("no music library folder is set up in the Sonos app")
        wanted = (SONOS_SHARE or os.path.basename(os.path.normpath(MUSIC_ROOT))).lower()
        named = [x for x in shares if x.rstrip("/").split("/")[-1].lower() == wanted]
        _state["share_prefix"] = "x-file-cifs:" + (named or shares)[0].rstrip("/") + "/"
    return _state["share_prefix"]


def track_uri(rel):
    """Sonos address of a file, written the way Sonos itself writes it (lowercase %xx codes)."""
    quoted = urllib.parse.quote(rel, safe="/'(),!+", errors="replace")
    return share_prefix() + re.sub(r"%[0-9A-F]{2}", lambda m: m.group(0).lower(), quoted)


def scan(force=False):
    """Look for added, changed or removed albums (only changed files are read again)."""
    if not force and time.time() - _state["scan"] < SCAN_EVERY:
        return
    _state["scan"] = time.time()
    try:
        library.refresh()
    except OSError as e:
        print(f"Music folder not readable ({e}): previous list kept.")


def load_albums():
    scan()
    return [{"id": a["id"], "title": a["title"], "artist": a["artist"], "genre": a["genre"],
             "art": track_uri(a["tracks"][0]["rel"]), "artv": str(a["cover"])} for a in library.albums]


def didl(album, track):
    """Description of a track for the Sonos queue: it plays even if the file is not in the Sonos index."""
    uri = track_uri(track["rel"])
    mime = TYPES[os.path.splitext(track["rel"])[1].lower()]
    return DidlMusicTrack(title=track["title"], parent_id="A:TRACKS", item_id="S:" + uri[len("x-file-cifs:"):],
                          resources=[DidlResource(uri=uri, protocol_info=f"x-file-cifs:*:{mime}:*")],
                          creator=track["artist"] or album["artist"], album=album["title"])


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
    folder = os.path.dirname(path)
    try:  # a replaced cover has a new date, hence a new key: the old copy is no longer used
        dates = [os.path.getmtime(os.path.join(folder, f)) for f in os.listdir(folder) if f.lower().endswith((".jpg", ".jpeg", ".png"))]
        date = max(dates) if dates else os.path.getmtime(path)
    except OSError:
        abort(404)
    key = hashlib.sha1(f"{folder}|{size}|{date}".encode("utf-8", "surrogatepass")).hexdigest()
    max_age = 7 * 86400 if request.args.get("v") else 0  # no date in the address: always check again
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
    return send_file(cached, mimetype="image/jpeg", max_age=max_age)


# ---------------------------------------------------------------- API
@app.get("/api/albums")
def api_albums():
    scan(force=request.args.get("refresh") == "1")
    version = library.version  # read before the list: at worst, the page reloads once more than needed
    r = jsonify(load_albums())
    r.headers["X-Library"] = version
    return r


@app.get("/api/categories")
def api_categories():
    """Optional categories.json: {"Family": ["Genre", ...], ...}. Without it, the page shows one button per genre."""
    try:
        with open(os.path.join(HERE, "categories.json"), encoding="utf-8-sig") as fh:
            data = json.load(fh)
        return jsonify([[str(k), [str(g) for g in v]] for k, v in data.items()])
    except FileNotFoundError:
        return jsonify([])
    except (OSError, ValueError, AttributeError, TypeError) as e:
        print(f"categories.json ignored ({e})")
        return jsonify([])


@app.get("/api/tracks")
def api_tracks():
    album = library.by_id.get(request.args.get("id", ""))
    if album is None:
        abort(404)
    return jsonify([{"title": t["title"], "artist": t["artist"], "uri": track_uri(t["rel"])} for t in album["tracks"]])


@app.post("/api/play")
def api_play():
    body = request.get_json(force=True)
    album = library.by_id.get(body.get("id", ""))
    if album is None:
        abort(404)
    d = device()
    d.clear_queue()
    d.add_multiple_to_queue([didl(album, t) for t in album["tracks"]])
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
    scan()
    d = device()
    t = d.get_current_track_info()
    state = d.get_current_transport_info()["current_transport_state"]
    return jsonify({
        "room": d.player_name, "state": state, "volume": d.volume, "mute": d.mute,
        "title": t.get("title", ""), "artist": t.get("artist", ""), "album": t.get("album", ""),
        "uri": t.get("uri", ""), "position": to_s(t.get("position")), "duration": to_s(t.get("duration")),
        "index": int(t.get("playlist_position") or 1) - 1,
        "library": library.version,  # the page reloads the list when this changes
    })


@app.get("/api/queue")
def api_queue():
    q = device().get_queue(max_items=500)
    return jsonify([{"title": i.title, "artist": getattr(i, "creator", "") or "",
                     "uri": i.resources[0].uri if i.resources else ""} for i in q])


@app.post("/api/refresh")
def api_refresh():
    """"Look for new albums" button: check the folder right now (the Sonos index is not touched)."""
    before = {a["id"] for a in library.albums}
    scan(force=True)
    return jsonify(total=len(library.albums), pending=library.pending,
                   new=[a["title"] for a in library.albums if a["id"] not in before])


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
        print(f"WARNING: MUSIC_ROOT not found: {MUSIC_ROOT} - set it at the top of sonos_remote.py.")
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
