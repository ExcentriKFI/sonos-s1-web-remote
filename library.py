"""Local library: the album list is read straight from the music folder.

A file is read again only when it is new or changed (date or size); everything else comes from a
cache. Sonos plays the files by address, so its own music library index does not have to be up to date.
"""
import hashlib
import json
import os
import re
import threading
import time
from collections import Counter

from mutagen import File as MFile

TYPES = {".flac": "audio/flac", ".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".ogg": "application/ogg", ".wav": "audio/wav"}
IMAGES = (".jpg", ".jpeg", ".png")
SKIP = {"$RECYCLE.BIN", "System Volume Information"}  # Windows folders at the root of a drive
SETTLE = 20  # seconds: a file modified just now may still be copying


def _first(tags, key):
    try:
        v = tags.get(key) if tags else None
        return str(v[0]).strip() if v else ""
    except Exception:
        return ""


def _number(text):
    m = re.match(r"\s*(\d+)", text)
    return int(m.group(1)) if m else 0


def read_tags(path):
    try:
        f = MFile(path, easy=True)
    except Exception:
        f = None
    t = f.tags if f is not None else None
    return {"title": _first(t, "title"), "artist": _first(t, "artist"), "album": _first(t, "album"),
            "albumartist": _first(t, "albumartist"), "genre": _first(t, "genre"),
            "track": _number(_first(t, "tracknumber")), "disc": _number(_first(t, "discnumber"))}


class Library:
    def __init__(self, root, cache_file):
        self.root, self.cache_file = root, cache_file
        self.lock = threading.Lock()
        self.version = ""   # fingerprint of the list: changes whenever the list changes
        self.albums = []    # [{id, title, artist, genre, cover, tracks: [{rel, title, artist}]}]
        self.by_id = {}
        self.pending = 0    # files too recent to be read, maybe still copying
        self.images = {}    # folder -> date of its most recent image (cover)
        try:
            with open(cache_file, encoding="utf-8") as fh:
                saved = json.load(fh)
            self.files = saved["files"] if saved["root"] == root else {}
        except (OSError, ValueError, KeyError, TypeError):
            self.files = {}  # rel -> {"m": date, "s": size, "t": tags}

    def _walk(self, images):
        stack = [""]
        while stack:
            rel = stack.pop()
            with os.scandir(os.path.join(self.root, rel)) as entries:
                for e in entries:
                    r = f"{rel}/{e.name}" if rel else e.name
                    if e.is_dir():
                        if e.name not in SKIP:
                            stack.append(r)
                    elif os.path.splitext(e.name)[1].lower() in TYPES:
                        yield r, e.stat()
                    elif e.name.lower().endswith(IMAGES):
                        images[rel] = max(images.get(rel, 0), e.stat().st_mtime_ns)

    def refresh(self):
        """Scan the folder; return True if the list changed. Raises OSError (old list kept) if it can't be read."""
        with self.lock:
            files, images, changed, pending, now = {}, {}, False, 0, time.time()
            for rel, st in self._walk(images):
                old = self.files.get(rel)
                if old and old["m"] == st.st_mtime_ns and old["s"] == st.st_size:
                    files[rel] = old
                elif abs(now - st.st_mtime) < SETTLE:
                    pending += 1
                    if old:
                        files[rel] = old
                else:
                    files[rel] = {"m": st.st_mtime_ns, "s": st.st_size, "t": read_tags(os.path.join(self.root, rel))}
                    changed = True
            self.pending = pending
            changed = changed or len(files) != len(self.files)
            if changed:
                self.files = files
                tmp = self.cache_file + ".tmp"
                with open(tmp, "w", encoding="utf-8") as fh:
                    json.dump({"root": self.root, "files": files}, fh, ensure_ascii=False)
                os.replace(tmp, self.cache_file)
            if changed or not self.version or images != self.images:
                self.images = images
                self._group()
                content = "".join(f"{r}|{f['m']}|{f['s']};" for r, f in sorted(files.items())) + repr(sorted(images.items()))
                self.version = hashlib.sha1(content.encode("utf-8", "surrogatepass")).hexdigest()[:12]
            return changed

    def _group(self):
        groups = {}
        for rel, f in self.files.items():
            t, folder = f["t"], os.path.dirname(rel)
            title = t["album"] or os.path.basename(folder) or "Unknown album"
            # Same album title + same album artist = one album, even over several folders (box sets);
            # without an album artist, rely on the top-level folder.
            key = (title.casefold(), t["albumartist"].casefold() or "folder:" + rel.split("/")[0].casefold())
            groups.setdefault(key, []).append((rel, t, title))
        albums = []
        for key, tracks in groups.items():
            tracks.sort(key=lambda p: (p[1]["disc"], os.path.dirname(p[0]).casefold(), p[1]["track"], p[0].casefold()))
            rel0, t0, title0 = tracks[0]
            artists = {p[1]["artist"] for p in tracks}
            genres = Counter(p[1]["genre"] for p in tracks if p[1]["genre"])
            albums.append({
                "id": hashlib.sha1("|".join(key).encode("utf-8", "surrogatepass")).hexdigest()[:16],
                # cover date: part of the image address, so phones reload a replaced cover
                "cover": self.images.get(os.path.dirname(rel0)) or self.files[rel0]["m"],
                "title": title0,
                "artist": t0["albumartist"] or (artists.pop() if len(artists) == 1 else "Various Artists"),
                "genre": genres.most_common(1)[0][0] if genres else "",
                "tracks": [{"rel": r, "title": t["title"] or os.path.splitext(os.path.basename(r))[0], "artist": t["artist"]}
                           for r, t, _ in tracks]})
        self.albums, self.by_id = albums, {a["id"]: a for a in albums}
