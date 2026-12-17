"""
OMEe Music - YouTube / YouTube Music to MP3 downloader (CustomTkinter UI)

Requirements:
    pip install customtkinter yt-dlp mutagen pillow
    FFmpeg must be installed and available on PATH (https://ffmpeg.org)

Run:
    python omee_music.py
"""

import atexit
import io
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
import urllib.parse
import urllib.request
from pathlib import Path

try:
    import customtkinter as ctk
    from mutagen.id3 import (APIC, COMM, ID3, ID3NoHeaderError, TALB, TDRC,
                             TIT2, TPE1, TPE2)
    from PIL import Image
    from yt_dlp import YoutubeDL
    from yt_dlp.version import __version__ as YTDLP_VERSION
except ImportError as exc:  # friendly message instead of a raw traceback
    msg = (f"Missing dependency: {exc.name}\n\n"
           "Install everything with:\n"
           "pip install customtkinter yt-dlp mutagen pillow")
    try:
        import tkinter
        from tkinter import messagebox
        _root = tkinter.Tk()
        _root.withdraw()
        messagebox.showerror("OMEe Music", msg)
    except Exception:
        print(msg)
    sys.exit(1)


APP_NAME = "OMEe Music"
COMMENT_TEXT = "OMEe Music"
OUTPUT_DIR = Path.home() / "Downloads" / APP_NAME
MAX_WORKERS = 4  # tracks downloaded at the same time
BITRATES = ["320 kbps", "256 kbps", "192 kbps", "128 kbps"]

_TEMP_DIRS = set()


def _cleanup_temp_dirs():
    for d in list(_TEMP_DIRS):
        shutil.rmtree(d, ignore_errors=True)


atexit.register(_cleanup_temp_dirs)


# --------------------------------------------------------------------------- #
# Helpers (no UI)
# --------------------------------------------------------------------------- #
class QuietLogger:
    """Silences yt-dlp output (also avoids crashes when stdout is None).

    Warnings/errors are kept so the real reason can be shown to the user.
    """

    def __init__(self):
        self.problems = []

    def debug(self, msg):
        pass

    def info(self, msg):
        pass

    def warning(self, msg):
        self.problems.append(str(msg))

    def error(self, msg):
        self.problems.append(str(msg))

    def last_problem(self):
        for p in reversed(self.problems):
            p = re.sub(r"^(ERROR|WARNING):\s*", "", p.strip())
            if p:
                return p
        return ""


def engine_age_days():
    """Days since this yt-dlp release (None if the version can't be parsed)."""
    import datetime
    m = re.match(r"(\d{4})\.(\d{2})\.(\d{2})", YTDLP_VERSION)
    if not m:
        return None
    try:
        released = datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None
    return (datetime.date.today() - released).days


if getattr(sys, "frozen", False):
    UPDATE_HINT = "Rebuild the app with the latest yt-dlp (pip install -U yt-dlp)."
else:
    UPDATE_HINT = "Click 'Update Engine (yt-dlp)', then restart the app and try again."

# yt-dlp YouTube client sets tried in order for each track (None = default).
CLIENT_PROFILES = [None, ["android_vr"], ["web_safari"], ["tv"], ["mweb"]]


def with_update_hint(reason):
    low = reason.lower()
    if "403" in low or "forbidden" in low:
        return (f"{reason}  ->  YouTube refused this track on every attempt. "
                "Wait a few minutes and run the same link again.")
    age = engine_age_days()
    keys = ("reloaded", "sign in", "unable to extract", "nsig", "player")
    if (age is None or age > 30) and any(k in low for k in keys):
        return f"{reason}  ->  {UPDATE_HINT}"
    return reason


_ILLEGAL_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def sanitize(name, max_len=100):
    name = _ILLEGAL_CHARS.sub("_", name or "")
    name = re.sub(r"\s+", " ", name).strip()
    name = name[:max_len].strip().rstrip(". ")
    return name or "Unknown"


def build_filename(title, artist):
    """Strict naming: 'title - artist.mp3'."""
    return f"{sanitize(title)} - {sanitize(artist)}.mp3"


def unique_path(folder, filename):
    target = Path(folder) / filename
    if not target.exists():
        return target
    n = 2
    while True:
        candidate = Path(folder) / f"{target.stem} ({n}){target.suffix}"
        if not candidate.exists():
            return candidate
        n += 1


def classify_url(text):
    """Return ('single' | 'playlist', normalized_url). Raises ValueError."""
    text = (text or "").strip()
    if not text:
        raise ValueError("Please paste a YouTube link first.")

    # Bare playlist / album ID
    if re.fullmatch(r"(OLAK5uy_|PL)[A-Za-z0-9_-]+", text):
        return "playlist", f"https://www.youtube.com/playlist?list={text}"

    if not re.match(r"^https?://", text, re.I):
        text = "https://" + text
    parsed = urllib.parse.urlparse(text)
    host = (parsed.hostname or "").lower()
    if not (host in ("youtu.be", "youtube.com") or host.endswith(".youtube.com")):
        raise ValueError("That doesn't look like a YouTube / YouTube Music link.")

    query = urllib.parse.parse_qs(parsed.query)
    video_id = (query.get("v") or [None])[0]
    list_id = (query.get("list") or [None])[0]
    path = parsed.path.rstrip("/")

    if host == "youtu.be":
        vid = path.strip("/").split("/")[0]
        if not vid:
            raise ValueError("Couldn't find a video ID in that link.")
        return "single", f"https://www.youtube.com/watch?v={vid}"

    if path == "/playlist" or (list_id and not video_id and path == "/watch"):
        if not list_id:
            raise ValueError("Couldn't find a playlist ID in that link.")
        return "playlist", f"https://www.youtube.com/playlist?list={list_id}"

    if path == "/watch" and video_id:
        # A watch link means "this song" even if it carries a list= parameter.
        return "single", f"https://www.youtube.com/watch?v={video_id}"

    m = re.match(r"^/(?:shorts|live|embed)/([\w-]{11})", path)
    if m:
        return "single", f"https://www.youtube.com/watch?v={m.group(1)}"

    raise ValueError("Unsupported link. Use a song, album or playlist link.")


def first_text(*values):
    for v in values:
        if isinstance(v, str) and v.strip():
            return v.strip()
    return ""


def clean_artist(name):
    return re.sub(r"\s*-\s*Topic\s*$", "", name or "", flags=re.I).strip()


def extract_year(info):
    """Return a clean 4-digit release year (e.g. '2026') or ''."""
    for key in ("release_year", "release_date", "upload_date"):
        value = info.get(key)
        if value is None:
            continue
        m = re.match(r"\s*(\d{4})", str(value))
        if m and 1900 <= int(m.group(1)) <= 2100:
            return m.group(1)
    return ""


def clean_album_title(title):
    title = (title or "").strip()
    title = re.sub(r"^(Album|Single|EP)\s*-\s*", "", title, flags=re.I)
    return title.strip()


def build_metadata(info, playlist_title=""):
    title = first_text(info.get("track"), info.get("title"), "Unknown Title")
    artist = first_text(
        info.get("artist"),
        ", ".join(a for a in (info.get("artists") or []) if isinstance(a, str)),
        info.get("creator"),
        clean_artist(first_text(info.get("channel"), info.get("uploader"))),
        "Unknown Artist",
    )
    artist = clean_artist(artist) or "Unknown Artist"
    album = first_text(info.get("album"), clean_album_title(playlist_title), title)
    return {
        "title": title,
        "artist": artist,
        "album": album,
        "year": extract_year(info),
    }


def thumbnail_candidates(info):
    urls = []
    if info.get("thumbnail"):
        urls.append(info["thumbnail"])
    thumbs = [t for t in (info.get("thumbnails") or []) if t.get("url")]
    thumbs.sort(key=lambda t: ((t.get("width") or 0) * (t.get("height") or 0),
                               t.get("preference") or 0), reverse=True)
    urls.extend(t["url"] for t in thumbs)
    vid = info.get("id")
    if vid:
        urls.append(f"https://i.ytimg.com/vi/{vid}/maxresdefault.jpg")
        urls.append(f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg")
    seen, result = set(), []
    for u in urls:
        if u not in seen:
            seen.add(u)
            result.append(u)
    return result[:8]


def fetch_bytes(url, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def make_square_cover(raw, max_side=1000):
    """Center-crop any image to 1:1 and return JPEG bytes."""
    img = Image.open(io.BytesIO(raw))
    img.load()
    img = img.convert("RGB")
    w, h = img.size
    side = min(w, h)
    left, top = (w - side) // 2, (h - side) // 2
    img = img.crop((left, top, left + side, top + side))
    if side > max_side:
        resample = getattr(getattr(Image, "Resampling", Image), "LANCZOS")
        img = img.resize((max_side, max_side), resample)
    out = io.BytesIO()
    img.save(out, "JPEG", quality=92)
    return out.getvalue()


def get_square_cover(info):
    for url in thumbnail_candidates(info):
        try:
            return make_square_cover(fetch_bytes(url))
        except Exception:
            continue
    return None


def tag_mp3(path, meta, cover):
    """Write ID3 tags. Encoding 1 (UTF-16) is valid in ID3v2.3 and v2.4."""
    try:
        tags = ID3(str(path))
    except ID3NoHeaderError:
        tags = ID3()
    for frame_id in ("TIT2", "TPE1", "TPE2", "TALB", "TDRC", "TYER", "COMM", "APIC"):
        tags.delall(frame_id)

    tags.add(TIT2(encoding=1, text=meta["title"]))
    tags.add(TPE1(encoding=1, text=meta["artist"]))
    tags.add(TPE2(encoding=1, text=meta["artist"]))
    tags.add(TALB(encoding=1, text=meta["album"]))
    if meta.get("year"):
        tags.add(TDRC(encoding=1, text=meta["year"]))
    tags.add(COMM(encoding=1, lang="eng", desc="", text=COMMENT_TEXT))
    if cover:
        tags.add(APIC(encoding=1, mime="image/jpeg", type=3, desc="Cover", data=cover))
    # v2.3 has no TDRC frame: convert it (to TYER) so every player shows the year.
    tags.update_to_v23()
    tags.save(str(path), v2_version=3)


def list_playlist(url):
    """Return (playlist_title, [track urls])."""
    logger = QuietLogger()
    opts = {
        "quiet": True, "no_warnings": True, "logger": logger,
        "extract_flat": "in_playlist", "skip_download": True,
    }
    info = None
    last_error = ""
    list_id = (urllib.parse.parse_qs(urllib.parse.urlparse(url).query).get("list")
               or [""])[0]
    candidates = [url, f"https://music.youtube.com/playlist?list={list_id}"]
    for candidate in candidates:
        try:
            with YoutubeDL(opts) as ydl:
                info = ydl.extract_info(candidate, download=False)
        except Exception as exc:
            last_error = str(exc)
            info = None
            continue
        if info and info.get("entries"):
            break
    if not info or not info.get("entries"):
        reason = last_error or logger.last_problem() or "no tracks were returned"
        reason = re.sub(r"^ERROR:\s*", "", reason.strip()).splitlines()[-1]
        raise RuntimeError(with_update_hint(f"Couldn't read playlist: {reason}"))
    items = []
    for entry in info.get("entries") or []:
        if not entry:
            continue
        title = (entry.get("title") or "")
        if title in ("[Private video]", "[Deleted video]"):
            continue
        link = entry.get("url") or entry.get("webpage_url")
        vid = entry.get("id")
        if not link or not str(link).startswith("http"):
            link = f"https://www.youtube.com/watch?v={vid}" if vid else None
        if link:
            items.append((link, title))
    return info.get("title") or "", items


# --------------------------------------------------------------------------- #
# UI
# --------------------------------------------------------------------------- #
class App(ctk.CTk):
    def __init__(self):
        super().__init__()
        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")

        self.title(APP_NAME)
        self.geometry("680x600")
        self.minsize(600, 540)

        self.msg_queue = queue.Queue()
        self._progress = {}
        self._progress_lock = threading.Lock()
        self._move_lock = threading.Lock()
        self.busy = False
        self.closing = False

        self._build_ui()
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.after(100, self.poll_queue)

        if not shutil.which("ffmpeg"):
            self.log("WARNING: FFmpeg was not found on PATH. MP3 conversion needs it.")
        self.log(f"Engine: yt-dlp {YTDLP_VERSION}")
        age = engine_age_days()
        if age is not None and age > 90:
            self.log(f"WARNING: this yt-dlp is {age} days old and probably can't "
                     f"download from YouTube anymore. {UPDATE_HINT}")
        self.log(f"Saving to: {OUTPUT_DIR}")

    def _build_ui(self):
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(5, weight=1)

        ctk.CTkLabel(self, text=APP_NAME,
                     font=ctk.CTkFont(size=32, weight="bold")).grid(
            row=0, column=0, padx=24, pady=(22, 2))
        ctk.CTkLabel(self, text="Songs, albums & playlists to MP3",
                     text_color="gray70").grid(row=1, column=0, pady=(0, 14))

        row = ctk.CTkFrame(self, fg_color="transparent")
        row.grid(row=2, column=0, padx=24, sticky="ew")
        row.grid_columnconfigure(0, weight=1)

        self.url_entry = ctk.CTkEntry(
            row, height=40, placeholder_text="Paste a YouTube / YouTube Music link")
        self.url_entry.grid(row=0, column=0, sticky="ew", padx=(0, 10))
        self.url_entry.bind("<Return>", lambda _e: self.start_download())

        self.quality_var = ctk.StringVar(value=BITRATES[0])
        self.quality_menu = ctk.CTkOptionMenu(
            row, values=BITRATES, variable=self.quality_var, width=120, height=40)
        self.quality_menu.grid(row=0, column=1)

        self.download_btn = ctk.CTkButton(
            self, text="Download", height=44,
            font=ctk.CTkFont(size=16, weight="bold"), command=self.start_download)
        self.download_btn.grid(row=3, column=0, padx=24, pady=(14, 10), sticky="ew")

        prog = ctk.CTkFrame(self, fg_color="transparent")
        prog.grid(row=4, column=0, padx=24, sticky="ew")
        prog.grid_columnconfigure(0, weight=1)
        self.progress = ctk.CTkProgressBar(prog, height=14)
        self.progress.set(0)
        self.progress.grid(row=0, column=0, sticky="ew")
        self.status_label = ctk.CTkLabel(prog, text="Ready", anchor="w",
                                         justify="left", wraplength=600)
        self.status_label.grid(row=1, column=0, sticky="ew", pady=(6, 0))

        self.console = ctk.CTkTextbox(self, state="disabled", wrap="word")
        self.console.grid(row=5, column=0, padx=24, pady=12, sticky="nsew")

        bottom = ctk.CTkFrame(self, fg_color="transparent")
        bottom.grid(row=6, column=0, padx=24, pady=(0, 20), sticky="ew")
        bottom.grid_columnconfigure((0, 1), weight=1)
        self.folder_btn = ctk.CTkButton(
            bottom, text="Open Download Folder", fg_color="gray30",
            hover_color="gray40", command=self.open_folder)
        self.folder_btn.grid(row=0, column=0, padx=(0, 6), sticky="ew")
        self.update_btn = ctk.CTkButton(
            bottom, text="Update Engine (yt-dlp)", fg_color="gray30",
            hover_color="gray40", command=self.start_update)
        self.update_btn.grid(row=0, column=1, padx=(6, 0), sticky="ew")

    # ---- thread-safe messaging ------------------------------------------- #
    def post(self, kind, payload=None):
        self.msg_queue.put((kind, payload))

    def poll_queue(self):
        try:
            while True:
                kind, payload = self.msg_queue.get_nowait()
                if kind == "log":
                    self.log(payload)
                elif kind == "status":
                    self.status_label.configure(text=payload)
                elif kind == "progress":
                    self.progress.set(max(0.0, min(1.0, payload)))
                elif kind == "busy":
                    self.set_busy(payload)
        except queue.Empty:
            pass
        if not self.closing:
            self.after(100, self.poll_queue)

    def log(self, text):
        self.console.configure(state="normal")
        self.console.insert("end", text + "\n")
        self.console.see("end")
        self.console.configure(state="disabled")

    def set_busy(self, busy):
        self.busy = busy
        state = "disabled" if busy else "normal"
        for w in (self.download_btn, self.update_btn, self.quality_menu):
            w.configure(state=state)

    def on_close(self):
        self.closing = True
        self.destroy()

    # ---- actions ---------------------------------------------------------- #
    def open_folder(self):
        try:
            OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
            if sys.platform.startswith("win"):
                os.startfile(str(OUTPUT_DIR))  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(OUTPUT_DIR)])
            else:
                subprocess.Popen(["xdg-open", str(OUTPUT_DIR)])
        except Exception as exc:
            self.log(f"Couldn't open folder: {exc}")

    def start_download(self):
        if self.busy:
            return
        raw = self.url_entry.get().strip()
        try:
            classify_url(raw)
        except ValueError as exc:
            self.status_label.configure(text=str(exc))
            return
        bitrate = int(self.quality_var.get().split()[0])
        self.set_busy(True)
        self.progress.set(0)
        self.status_label.configure(text="Starting...")
        threading.Thread(target=self.run_job, args=(raw, bitrate), daemon=True).start()

    def start_update(self):
        if self.busy:
            return
        self.set_busy(True)
        self.status_label.configure(text="Updating yt-dlp...")
        threading.Thread(target=self.run_update, daemon=True).start()

    # ---- workers ---------------------------------------------------------- #
    def run_update(self):
        try:
            if getattr(sys, "frozen", False):
                self.post("log", "Updater isn't available in a packaged build. "
                                 "Rebuild the app with the latest yt-dlp.")
                self.post("status", "Update not available")
                return
            self.post("log", "Running: pip install --upgrade yt-dlp")
            proc = subprocess.run(
                [sys.executable, "-m", "pip", "install", "--upgrade", "yt-dlp"],
                capture_output=True, text=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            out = (proc.stdout or "") + (proc.stderr or "")
            if proc.returncode != 0:
                tail = "\n".join(out.strip().splitlines()[-5:])
                self.post("log", f"Update failed:\n{tail}")
                self.post("status", "Update failed - see log")
            elif "Successfully installed" in out:
                self.post("log", "yt-dlp updated. Restart OMEe Music to use the new version.")
                self.post("status", "Updated - please restart the app")
            else:
                self.post("log", "yt-dlp is already up to date.")
                self.post("status", "Engine already up to date")
        except Exception as exc:
            self.post("log", f"Update error: {exc}")
            self.post("status", "Update failed")
        finally:
            self.post("busy", False)

    def run_job(self, raw_url, bitrate):
        temp_dir = None
        try:
            if not shutil.which("ffmpeg"):
                raise RuntimeError("FFmpeg not found. Install FFmpeg and add it to PATH.")

            kind, url = classify_url(raw_url)
            OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
            temp_dir = tempfile.mkdtemp(prefix="omee_")
            _TEMP_DIRS.add(temp_dir)

            playlist_title = ""
            if kind == "playlist":
                self.post("status", "Reading playlist...")
                playlist_title, items = list_playlist(url)
                if not items:
                    raise RuntimeError("No downloadable tracks found in that playlist.")
                self.post("log", f"Found {len(items)} tracks"
                                 + (f" in '{playlist_title}'" if playlist_title else ""))
            else:
                items = [(url, "")]

            total = len(items)
            self._progress = {i: 0.0 for i in range(total)}
            ok = 0
            failed = []  # (index, link, hint, reason)

            def short_reason(exc):
                lines = str(exc).replace("ERROR: ", "").strip().splitlines()
                return lines[-1] if lines else "unknown error"

            def run_batch(batch):
                """Download tracks in parallel. Returns (ok_count, failures)."""
                done_ok = 0
                fails = []
                workers = max(1, min(MAX_WORKERS, len(batch)))
                with ThreadPoolExecutor(max_workers=workers) as pool:
                    futures = {
                        pool.submit(self.process_track, link, temp_dir, bitrate,
                                    index, total, playlist_title): (index, link, hint)
                        for index, link, hint in batch
                    }
                    for fut in as_completed(futures):
                        index, link, hint = futures[fut]
                        try:
                            final = fut.result()
                            done_ok += 1
                            self.post("log", f"[{index + 1}/{total}] Saved: {final.name}")
                        except Exception as exc:
                            if self.closing:
                                continue
                            fails.append((index, link, hint, short_reason(exc)))
                        self.set_track_progress(index, 1.0, total)
                        self.post("status", f"{done_ok + len(fails)}/{len(batch)} processed")
                return done_ok, fails

            self.post("status", f"Downloading {total} track(s), {min(MAX_WORKERS, total)} at a time...")
            batch = [(i, link, hint) for i, (link, hint) in enumerate(items)]
            got, failed = run_batch(batch)
            ok += got
            if self.closing:
                return

            # Second pass: failures are often temporary, so retry them once.
            if failed:
                self.post("log", f"Retrying {len(failed)} failed track(s)...")
                time.sleep(4)
                for index, *_rest in failed:
                    self._progress[index] = 0.0
                got, failed = run_batch([(i, l, h) for i, l, h, _r in failed])
                ok += got
                if self.closing:
                    return
                for index, link, hint, reason in sorted(failed):
                    self.post("log", f"[{index + 1}/{total}] FAILED"
                                     + (f" ({hint})" if hint else "")
                                     + f": {with_update_hint(reason)}")

            self.post("progress", 1.0)
            self.post("status", f"Done: {ok}/{total} downloaded to {OUTPUT_DIR}")
            self.post("log", f"Finished. {ok} of {total} tracks saved.")
        except Exception as exc:
            self.post("status", f"Error: {exc}")
            self.post("log", f"Error: {exc}")
        finally:
            if temp_dir:
                shutil.rmtree(temp_dir, ignore_errors=True)
                _TEMP_DIRS.discard(temp_dir)
            self.post("busy", False)

    def set_track_progress(self, index, frac, total):
        with self._progress_lock:
            self._progress[index] = max(0.0, min(1.0, frac))
            overall = sum(self._progress.values()) / max(total, 1)
        self.post("progress", overall)

    def process_track(self, link, temp_root, bitrate, index, total, playlist_title):
        # Each track gets its own folder so parallel jobs never touch each
        # other's partial files.
        temp_dir = os.path.join(temp_root, f"t{index}")
        os.makedirs(temp_dir, exist_ok=True)

        def hook(d):
            if self.closing:
                raise RuntimeError("Cancelled")
            status = d.get("status")
            if status == "downloading":
                size = d.get("total_bytes") or d.get("total_bytes_estimate")
                done = d.get("downloaded_bytes") or 0
                frac = min(done / size, 1.0) if size else 0.0
                self.set_track_progress(index, frac * 0.8, total)
            elif status == "finished":
                self.set_track_progress(index, 0.85, total)

        def base_opts(retry):
            opts = {
                "format": "bestaudio[ext=m4a]/bestaudio/best",
                "outtmpl": os.path.join(temp_dir, "%(id)s.%(ext)s"),
                "noplaylist": True,
                "quiet": True,
                "no_warnings": True,
                "logger": QuietLogger(),
                "progress_hooks": [hook],
                "retries": 5,
                "fragment_retries": 5,
                "concurrent_fragment_downloads": 4,
                "postprocessors": [{
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": "mp3",
                    "preferredquality": str(bitrate),
                }],
            }
            if retry:
                # Smaller ranged requests dodge some 403 rejections, but are
                # slower, so only use them after a failure.
                opts["http_chunk_size"] = 10 * 1024 * 1024
            return opts

        # A 403 on the audio stream is usually specific to one YouTube client
        # type, so on failure retry the same track through other clients.
        info = None
        last_exc = None
        for attempt, client in enumerate(CLIENT_PROFILES):
            opts = base_opts(retry=attempt > 0)
            if client:
                opts["extractor_args"] = {"youtube": {"player_client": client}}
            try:
                with YoutubeDL(opts) as ydl:
                    info = ydl.extract_info(link, download=True)
                if info:
                    break
            except Exception as exc:
                if self.closing:
                    raise
                last_exc = exc
                info = None
                for leftover in Path(temp_dir).glob("*"):
                    try:
                        leftover.unlink()
                    except OSError:
                        pass
                time.sleep(1)
        if not info and last_exc:
            raise last_exc
        if not info:
            raise RuntimeError("No data returned for this track.")
        if info.get("entries"):  # defensive: a wrapper result
            entries = [e for e in info["entries"] if e]
            if not entries:
                raise RuntimeError("No data returned for this track.")
            info = entries[0]

        vid = info.get("id", "")
        mp3 = Path(temp_dir) / f"{vid}.mp3"
        if not mp3.exists():
            matches = list(Path(temp_dir).glob("*.mp3"))
            if not matches:
                raise RuntimeError("MP3 conversion failed (is FFmpeg working?).")
            mp3 = matches[0]

        self.set_track_progress(index, 0.9, total)
        meta = build_metadata(info, playlist_title)
        cover = get_square_cover(info)
        tag_mp3(mp3, meta, cover)

        with self._move_lock:  # two tracks may share a name
            dest = unique_path(OUTPUT_DIR, build_filename(meta["title"], meta["artist"]))
            shutil.move(str(mp3), str(dest))
        shutil.rmtree(temp_dir, ignore_errors=True)
        return dest


def glob_escape(text):
    return re.sub(r"([\[\]*?])", r"[\1]", text or "")


def main():
    app = App()
    app.mainloop()


if __name__ == "__main__":
    main()