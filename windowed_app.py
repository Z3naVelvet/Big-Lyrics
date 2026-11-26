import filecmp
import os
import queue
import random
import re
import shutil
import sys
import tempfile
import threading
import time
import tkinter as tk
from bisect import bisect_right
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tkinter import (
    colorchooser,
    filedialog,
    font as tkfont,
    messagebox,
    simpledialog,
    ttk,
)
from urllib.parse import urlsplit
from xml.sax.saxutils import escape

import numpy as np
import psutil
import requests
from PIL import Image, ImageTk
from proctap import ProcessAudioCapture

from audio_analysis import BpmEstimator
from audio_library import AudioLibrary
from app_settings import (
    DEFAULT_SETTINGS,
    THEME_COLOR_KEYS,
    contrasting_text_color,
    custom_themes_path,
    load_custom_themes,
    load_settings,
    read_theme_export,
    save_custom_themes,
    save_settings,
    settings_path,
    validate_custom_theme,
    write_theme_export,
)
from local_audio import LocalAudioPlayer, load_fluidsynth
from lyrics_provider import lookup_lyrics, parse_lrc, read_lrc_file
from spotify_playback import PlaybackTimeline, SpotifyError, SpotifyWebAPI


THEMES = {
    "Matrix Green": {
        "background": "#07110d",
        "panel": "#0d1b14",
        "foreground": "#e6fff0",
        "muted": "#9db8a8",
        "accent": "#40f28a",
        "highlight": "#c4ffd8",
        "visualizer": "#30d976",
        "border": "#1e5536",
    },
    "Yuri Purple": {
        "background": "#10091b",
        "panel": "#1d102c",
        "foreground": "#f8edff",
        "muted": "#c1a8d1",
        "accent": "#d6a5ff",
        "highlight": "#ffc5e6",
        "visualizer": "#b879ed",
        "border": "#58356f",
    },
    "Teto Red": {
        "background": "#1a090d",
        "panel": "#2b1118",
        "foreground": "#fff0f2",
        "muted": "#d7aab2",
        "accent": "#ff5575",
        "highlight": "#ffb2c0",
        "visualizer": "#f23e66",
        "border": "#662536",
    },
    "Cyber Cyan": {
        "background": "#071319",
        "panel": "#0d2028",
        "foreground": "#e8fbff",
        "muted": "#a0c2ca",
        "accent": "#38dfff",
        "highlight": "#ff55d2",
        "visualizer": "#20cfff",
        "border": "#245166",
    },
    "Monochrome": {
        "background": "#111111",
        "panel": "#1c1c1c",
        "foreground": "#ffffff",
        "muted": "#b7b7b7",
        "accent": "#dddddd",
        "highlight": "#ffffff",
        "visualizer": "#b7b7b7",
        "border": "#454545",
    },
    "Gothic / Yuri": {
        "background": "#100812",
        "panel": "#201326",
        "foreground": "#f8eaf5",
        "muted": "#c7a8be",
        "accent": "#d59ad4",
        "highlight": "#ffc4dd",
        "visualizer": "#b66ad9",
        "border": "#523451",
        "font_family": "Georgia",
    },
    "Cyberpunk": {
        "background": "#05060d",
        "panel": "#101226",
        "foreground": "#eafaff",
        "muted": "#a3a8c8",
        "accent": "#00eaff",
        "highlight": "#ff35cb",
        "visualizer": "#287bff",
        "border": "#323c84",
        "font_family": "Consolas",
    },
    "Vaporwave": {
        "background": "#100b25",
        "panel": "#21143e",
        "foreground": "#fff0ff",
        "muted": "#c6b5e8",
        "accent": "#ff75d8",
        "highlight": "#55ffe1",
        "visualizer": "#748cff",
        "border": "#583b80",
        "font_family": "Bahnschrift",
    },
    "Retro Terminal": {
        "background": "#020b03",
        "panel": "#04160a",
        "foreground": "#a3ffad",
        "muted": "#70bd7a",
        "accent": "#47ff5b",
        "highlight": "#d0ffd4",
        "visualizer": "#37e848",
        "border": "#1e6428",
        "font_family": "Consolas",
    },
    "OLED Dark": {
        "background": "#000000",
        "panel": "#090909",
        "foreground": "#f5f5f5",
        "muted": "#a7a7a7",
        "accent": "#aaaaaa",
        "highlight": "#ffffff",
        "visualizer": "#dedede",
        "border": "#292929",
    },
    "Pastel / Kawaii": {
        "background": "#fff6f1",
        "panel": "#ffe9f0",
        "foreground": "#402d3c",
        "muted": "#765e70",
        "accent": "#d979a4",
        "highlight": "#f0ac86",
        "visualizer": "#9b82d4",
        "border": "#e6bfd0",
        "font_family": "Segoe UI",
    },
    "Horror Mode": {
        "background": "#080606",
        "panel": "#1b0c0d",
        "foreground": "#f5eaea",
        "muted": "#bb9999",
        "accent": "#bd2436",
        "highlight": "#ff4052",
        "visualizer": "#8f1528",
        "border": "#5c1e27",
        "font_family": "Georgia",
    },
    "Vintage": {
        "background": "#211a12",
        "panel": "#34291b",
        "foreground": "#f6e8ca",
        "muted": "#d0b991",
        "accent": "#d2a35d",
        "highlight": "#fff0c8",
        "visualizer": "#c28648",
        "border": "#735431",
        "font_family": "Georgia",
    },
}

LYRIC_SIZES = {
    "Small": 30,
    "Medium": 42,
    "Large": 56,
    "Extra large": 72,
}

SPOTIFY_TRACK_RE = re.compile(r"(?:track/)?([a-zA-Z0-9]{22})")
VISUALIZER_BARS = 48
SAMPLE_RATE = 48000
BLOCK_SIZE = 1024
WELCOME_SERVER_HOST = "127.0.0.1"
WELCOME_SERVER_SHUTDOWN_GRACE_SECONDS = 300
VISUALIZER_STYLES = (
    "Equalizer bars",
    "Circular spectrum",
    "Waveform",
    "Particle visualizer",
    "Bouncing bars",
    "ASCII waveform",
    "Radial spectrum",
)


def _welcome_page_handler(program_directory):
    class WelcomePageHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            resources = {
                "/": ("welcome.html", "text/html; charset=utf-8"),
                "/welcome": ("welcome.html", "text/html; charset=utf-8"),
                "/welcome.html": ("welcome.html", "text/html; charset=utf-8"),
                "/welcome.css": ("welcome.css", "text/css; charset=utf-8"),
            }
            resource = resources.get(urlsplit(self.path).path)
            if resource is None:
                self.send_error(404)
                return
            filename, content_type = resource
            try:
                content = (program_directory / filename).read_bytes()
            except OSError:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(content)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            try:
                self.wfile.write(content)
            except (BrokenPipeError, ConnectionResetError):
                return

    return WelcomePageHandler


def _shutdown_welcome_page_server(server):
    server.shutdown()
    server.server_close()


def _schedule_welcome_page_server_shutdown(server):
    timer = threading.Timer(
        WELCOME_SERVER_SHUTDOWN_GRACE_SECONDS,
        _shutdown_welcome_page_server,
        args=(server,),
    )
    timer.daemon = False
    timer.start()


def lyric_at_position(lyrics, timestamps, position_ms):
    index = bisect_right(timestamps, position_ms / 1000) - 1
    return lyrics[index][1] if index >= 0 else "..."


def audio_band_levels(samples, band_count=VISUALIZER_BARS):
    if samples.size == 0:
        return [0.0] * band_count

    mono = np.mean(samples, axis=1)
    if mono.size < 4:
        return [0.0] * band_count

    spectrum = np.abs(np.fft.rfft(mono * np.hanning(mono.size)))
    spectrum *= 2.0 / mono.size
    edges = np.geomspace(1, spectrum.size, band_count + 1).astype(int)
    levels = []
    for index in range(band_count):
        start = edges[index]
        end = max(start + 1, edges[index + 1])
        energy = float(np.sqrt(np.mean(np.square(spectrum[start:end]))))
        levels.append(min(1.0, np.sqrt(energy * 12.0)))
    return levels


def configure_tcl_tk_libraries():
    tcl_version = str(tk.TclVersion)
    library_root = os.path.join(sys.base_prefix, "tcl")
    tcl_library = os.path.join(library_root, "tcl{}".format(tcl_version))
    tk_library = os.path.join(library_root, "tk{}".format(tcl_version))
    if not os.environ.get("TCL_LIBRARY") and os.path.isfile(
        os.path.join(tcl_library, "init.tcl")
    ):
        os.environ["TCL_LIBRARY"] = tcl_library
    if not os.environ.get("TK_LIBRARY") and os.path.isfile(
        os.path.join(tk_library, "tk.tcl")
    ):
        os.environ["TK_LIBRARY"] = tk_library


NO_SOUNDFONT_OPTION = "No SoundFont (Windows synth)"
LOAD_SOUNDFONT_OPTION = "Load another SoundFont..."


def configure_windows_taskbar_identity():
    if sys.platform != "win32":
        return

    import ctypes

    set_app_user_model_id = (
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID
    )
    set_app_user_model_id.argtypes = [ctypes.c_wchar_p]
    set_app_user_model_id.restype = ctypes.c_long
    result = set_app_user_model_id("BigLyrics.Desktop")
    if result != 0:
        raise OSError(
            "Setting the Windows taskbar app identity failed "
            "(HRESULT 0x{:08X}).".format(result & 0xFFFFFFFF)
        )


def load_track_lyrics(info):
    result = lookup_lyrics(info)
    if not result:
        return None, None, "No synchronized or plain lyrics found."

    if result.get("synced"):
        parsed = parse_lrc(result["synced"])
        if parsed:
            return "synced", parsed, "Synchronized lyrics loaded."

    plain = result.get("plain")
    if plain:
        lines = [line.strip() for line in plain.splitlines() if line.strip()]
        if lines:
            return "plain", lines, "Plain lyrics available."

    return None, None, "The lyric provider returned no usable lyrics."


def track_info_from_api(track):
    artists = track.get("artists") or []
    album = track.get("album")
    try:
        duration = float(track.get("duration_ms") or 0) / 1000
    except (TypeError, ValueError):
        duration = 0
    return {
        "id": track.get("id"),
        "name": track.get("name") or "Unknown title",
        "artist": ", ".join(
            artist.get("name", "")
            for artist in artists
            if isinstance(artist, dict) and artist.get("name")
        )
        or "Unknown artist",
        "album": album.get("name", "") if isinstance(album, dict) else "",
        "duration": duration,
    }


def select_spotify_process_root(process_infos):
    spotify_processes = [
        info
        for info in process_infos
        if str(info.get("name", "")).casefold() in ("spotify", "spotify.exe")
        and isinstance(info.get("pid"), int)
        and isinstance(info.get("ppid"), int)
    ]
    if not spotify_processes:
        return None

    spotify_pids = {info["pid"] for info in spotify_processes}
    roots = [
        info for info in spotify_processes if info["ppid"] not in spotify_pids
    ]
    candidates = roots or spotify_processes
    return min(
        candidates,
        key=lambda info: (
            info.get("create_time")
            if isinstance(info.get("create_time"), (int, float))
            else float("inf"),
            info["pid"],
        ),
    )["pid"]


def spotify_process_root_pid():
    process_infos = []
    for process in psutil.process_iter(
        ["pid", "name", "ppid", "create_time"]
    ):
        try:
            process_infos.append(process.info)
        except psutil.Error:
            continue
    return select_spotify_process_root(process_infos)


class PlaybackWorker(threading.Thread):
    def __init__(self, client_id, events, commands, stop_event):
        super().__init__(daemon=True)
        self.client_id = client_id
        self.events = events
        self.commands = commands
        self.stop_event = stop_event

    def _emit(self, kind, **data):
        self.events.put({"kind": kind, **data})

    def _load(self, info):
        mode, lyrics, message = load_track_lyrics(info)
        timestamps = (
            [timestamp for timestamp, _line in lyrics]
            if mode == "synced" and lyrics
            else []
        )
        return mode, lyrics, timestamps, message

    def _handle_command(self, command, client, state):
        name = command[0]
        now = time.monotonic()
        if name == "refresh":
            if state["info"]:
                try:
                    (
                        state["lyric_mode"],
                        state["lyrics"],
                        state["timestamps"],
                        state["message"],
                    ) = self._load(state["info"])
                    state["plain_mode"] = False
                except (requests.RequestException, TypeError, ValueError) as error:
                    state["message"] = "Lyric refresh failed: {}".format(error)
        elif name == "plain":
            if state["lyric_mode"] == "plain":
                state["plain_mode"] = True
                state["message"] = (
                    "Showing plain lyrics approximately against playback progress."
                )
        elif name == "follow":
            state["manual"] = False
            state["info"] = None
            state["identity"] = None
            state["lyrics"] = None
            state["lyric_mode"] = None
            state["timestamps"] = []
            state["next_poll"] = 0
        elif name == "manual_track":
            match = SPOTIFY_TRACK_RE.search(command[1])
            if not match:
                state["message"] = "Enter a valid Spotify track URL or 22-character ID."
                return
            try:
                info = track_info_from_api(client.get_track(match.group(1)))
                mode, lyrics, timestamps, message = self._load(info)
                if mode == "plain":
                    lyrics = [
                        (index * 3.0, line)
                        for index, line in enumerate(lyrics)
                    ]
                    timestamps = [timestamp for timestamp, _line in lyrics]
                    mode = "manual"
                state.update(
                    {
                        "manual": True,
                        "manual_started": now,
                        "info": info,
                        "identity": info.get("id"),
                        "lyric_mode": mode,
                        "lyrics": lyrics,
                        "timestamps": timestamps,
                        "plain_mode": False,
                        "message": message,
                    }
                )
            except SpotifyError as error:
                state["message"] = str(error)
            except (requests.RequestException, TypeError, ValueError) as error:
                state["message"] = "Manual track lookup failed: {}".format(error)
        elif name == "import":
            _name, lyrics, path = command
            if not state["info"]:
                state["info"] = {
                    "name": os.path.splitext(os.path.basename(path))[0],
                    "artist": "Imported lyrics",
                    "duration": lyrics[-1][0] if lyrics else 0,
                }
                state["manual"] = True
            if state["manual"]:
                state["manual_started"] = now
            state.update(
                {
                    "lyric_mode": "synced",
                    "lyrics": lyrics,
                    "timestamps": [timestamp for timestamp, _line in lyrics],
                    "plain_mode": False,
                    "message": "Imported synchronized lyrics: {}".format(
                        os.path.basename(path)
                    ),
                }
            )

    def run(self):
        try:
            client = SpotifyWebAPI(self.client_id)
            client.connect()
        except SpotifyError as error:
            self._emit("disconnected", message="Spotify sign-in failed: {}".format(error))
            return

        self._emit(
            "connected",
            message=client.token_storage_warning or "Connected to Spotify.",
        )
        timeline = PlaybackTimeline()
        state = {
            "playback": None,
            "info": None,
            "identity": None,
            "lyric_mode": None,
            "lyrics": None,
            "timestamps": [],
            "plain_mode": False,
            "manual": False,
            "manual_started": 0.0,
            "message": "Waiting for Spotify playback...",
            "next_poll": 0.0,
        }

        while not self.stop_event.is_set():
            try:
                while True:
                    command = self.commands.get_nowait()
                    self._handle_command(command, client, state)
            except queue.Empty:
                pass

            now = time.monotonic()
            if not state["manual"] and now >= state["next_poll"]:
                try:
                    playback = client.get_current_playback()
                    timeline.update(playback, now)
                    state["playback"] = playback
                    state["next_poll"] = now + 2.0
                    track = playback.get("track")
                    identity = (
                        track.get("id")
                        or (track.get("name"), track.get("artist"))
                        if track
                        else None
                    )
                    if identity != state["identity"]:
                        state["identity"] = identity
                        state["info"] = track
                        state["plain_mode"] = False
                        if track:
                            try:
                                (
                                    state["lyric_mode"],
                                    state["lyrics"],
                                    state["timestamps"],
                                    state["message"],
                                ) = self._load(track)
                            except (
                                requests.RequestException,
                                TypeError,
                                ValueError,
                            ) as error:
                                state["lyric_mode"] = None
                                state["lyrics"] = None
                                state["timestamps"] = []
                                state["message"] = "Lyric lookup failed: {}".format(
                                    error
                                )
                        else:
                            state["lyric_mode"] = None
                            state["lyrics"] = None
                            state["timestamps"] = []
                            state["message"] = (
                                "No Spotify playback is currently available."
                            )
                except SpotifyError as error:
                    state["message"] = str(error)
                    retry_after = error.retry_after or 2.0
                    state["next_poll"] = now + max(2.0, retry_after)

            playback = state["playback"] or {}
            position_ms = (
                max(0, int((now - state["manual_started"]) * 1000))
                if state["manual"]
                else timeline.position_ms(now)
            )
            status = "manual" if state["manual"] else playback.get(
                "status", "connecting"
            )
            line = "Waiting for Spotify playback..."
            if state["info"]:
                if (
                    state["lyric_mode"] in ("synced", "manual")
                    and state["lyrics"]
                    and position_ms is not None
                ):
                    line = lyric_at_position(
                        state["lyrics"], state["timestamps"], position_ms
                    )
                elif (
                    state["lyric_mode"] == "plain"
                    and state["plain_mode"]
                    and state["lyrics"]
                    and position_ms is not None
                ):
                    duration_ms = max(
                        1, int(state["info"].get("duration", 0) * 1000)
                    )
                    line_index = min(
                        len(state["lyrics"]) - 1,
                        int(position_ms / duration_ms * len(state["lyrics"])),
                    )
                    line = state["lyrics"][line_index]
                elif state["lyric_mode"] == "plain":
                    line = "Plain lyrics available"
                else:
                    line = "No synchronized lyrics found"

            duration_ms = int(
                (state["info"] or {}).get("duration", 0) * 1000
            )
            progress = ""
            if position_ms is not None and duration_ms:
                progress = "{:02d}:{:02d} / {:02d}:{:02d}".format(
                    position_ms // 60000,
                    (position_ms // 1000) % 60,
                    duration_ms // 60000,
                    (duration_ms // 1000) % 60,
                )
            device = (
                ((playback.get("device") or {}).get("name") or "")
                if not state["manual"]
                else "Manual timer"
            )
            self._emit(
                "snapshot",
                status=status,
                title=(state["info"] or {}).get("name", ""),
                artist=(state["info"] or {}).get("artist", ""),
                line=line,
                progress=progress,
                device=device,
                lyric_mode=state["lyric_mode"],
                message=state["message"],
                has_info=bool(state["info"]),
            )
            self.stop_event.wait(0.1)


class WindowedLyricsApp:
    def __init__(self, root):
        self.root = root
        self.root.title("BIG LYRICS")
        self.settings_file = settings_path()
        self.themes_file = custom_themes_path()
        self.startup_warnings = []
        bundle_directory = getattr(sys, "_MEIPASS", None)
        self.resource_directory = (
            Path(bundle_directory)
            if bundle_directory
            else Path(__file__).resolve().parent
        )
        self.icon_path = self.resource_directory / "Big_lyrics_icon.ico"
        self.notification_icon_path = ""
        try:
            self.preferences = load_settings(self.settings_file)
        except (OSError, ValueError) as error:
            self.preferences = dict(DEFAULT_SETTINGS)
            self.startup_warnings.append(
                "Saved settings could not be loaded: {}".format(error)
            )
        try:
            self.custom_themes = load_custom_themes(
                self.themes_file,
                builtin_names=THEMES,
            )
        except (OSError, ValueError) as error:
            self.custom_themes = {}
            self.startup_warnings.append(
                "Custom themes could not be loaded: {}".format(error)
            )
        try:
            self.audio_library = AudioLibrary()
        except (OSError, ValueError) as error:
            self.audio_library = None
            self.startup_warnings.append(
                "Saved audio collection could not be loaded: {}".format(error)
            )
        try:
            if not self.icon_path.is_file():
                raise OSError("Icon file was not found: {}".format(self.icon_path))
            self.root.iconbitmap(str(self.icon_path))
            self.root.iconbitmap(default=str(self.icon_path))
            notification_icon = self.settings_file.parent / "notification_icon.png"
            notification_icon.parent.mkdir(parents=True, exist_ok=True)
            with Image.open(self.icon_path) as image:
                image.convert("RGBA").save(notification_icon, format="PNG")
            self.notification_icon_path = str(notification_icon)
        except (OSError, tk.TclError, ValueError) as error:
            self.startup_warnings.append(
                "Application icon could not be loaded: {}".format(error)
            )
        self.root.geometry(self.preferences["window_geometry"])
        self.root.minsize(760, 620)
        self.events = queue.Queue()
        self.commands = queue.Queue()
        self.stop_event = threading.Event()
        self._local_audio_active = threading.Event()
        self.local_audio_player = LocalAudioPlayer()
        self._local_track_id = None
        self._local_track_bpm_saved = None
        self._local_poll_after_id = None
        self._local_seek_dragging = False
        self._library_job_active = False
        self.soundfont_path = self.preferences.get("soundfont_path", "")
        self.soundfont_directory = self.settings_file.parent / "SoundFonts"
        self._prepare_saved_soundfont()
        self._animate_after_id = None
        self._process_events_after_id = None
        self._connect_after_id = None
        self._welcome_notification_after_id = None
        self._playback_animation_after_id = None
        self._playback_controls_height = 0
        self._welcome_server = None
        self._welcome_server_thread = None
        self.worker = None
        self._spotify_connected = False
        self.audio_levels = [0.0] * VISUALIZER_BARS
        self.audio_waveform = np.zeros(512)
        self.audio_status = "Looking for local playback or Spotify audio..."
        self.audio_lock = threading.Lock()
        self.bpm_estimator = BpmEstimator(SAMPLE_RATE)
        self.current_bpm = None
        self.heart_source = None
        self.heart_image_error = None
        try:
            self.heart_source = self._load_heart_source()
        except (OSError, tk.TclError) as error:
            self.heart_image_error = str(error)
            self.startup_warnings.append(
                "Heart background image could not be loaded: {}".format(error)
            )
        self._lyric_heart_frames = ()
        self._lyric_heart_frame_size = None
        self._lyric_background_item = None
        self._lyric_text_item = None
        self.display_levels = [0.0] * VISUALIZER_BARS
        self._visualizer_states = {}
        self.overlay_window = None
        self.overlay_canvas = None
        self._preferences_ready = False
        self._pending_settings_save = None
        self.current_theme = "Matrix Green"
        self.current_colors = THEMES[self.current_theme]
        self.font_families = sorted(
            set(tkfont.families(root)),
            key=str.casefold,
        )
        preferred_font = next(
            (
                family
                for family in ("Bahnschrift", "Segoe UI", "Arial", "System")
                if family in self.font_families
            ),
            self.font_families[0] if self.font_families else "TkDefaultFont",
        )
        saved_theme = self.preferences.get("theme", self.current_theme)
        if saved_theme not in THEMES and saved_theme not in self.custom_themes:
            saved_theme = self.current_theme
        self.theme_var = tk.StringVar(value=saved_theme)
        self.size_var = tk.StringVar(
            value=self.preferences.get("font_size", "Medium")
        )
        saved_font = self.preferences.get("font_family", "")
        self.font_var = tk.StringVar(
            value=saved_font if saved_font in self.font_families else preferred_font
        )
        self.font_override = self.preferences["font_override"]
        self.visualizer_var = tk.StringVar(
            value=self.preferences["visualizer_style"]
        )
        self.sensitivity_var = tk.DoubleVar(
            value=self.preferences["sensitivity"]
        )
        self.smoothing_var = tk.DoubleVar(value=self.preferences["smoothing"])
        self.refresh_rate_var = tk.IntVar(
            value=self.preferences["refresh_rate"]
        )
        self.particle_count_var = tk.IntVar(
            value=self.preferences["particle_count"]
        )
        self.reduced_motion_var = tk.BooleanVar(
            value=self.preferences["reduced_motion"]
        )
        self.scanlines_var = tk.BooleanVar(value=self.preferences["scanlines"])
        self.visualizer_overlay_var = tk.BooleanVar(
            value=self.preferences["visualizer_overlay"]
        )
        self.client_id_var = tk.StringVar(
            value=os.environ.get("SPOTIFY_CLIENT_ID", "").strip()
        )
        self.track_id_var = tk.StringVar()
        self.collection_var = tk.StringVar()
        self.soundfont_var = tk.StringVar()
        self._soundfont_choice_paths = {}
        self._collection_track_ids = []
        self.connection_var = tk.StringVar(value="Not connected")
        self.track_var = tk.StringVar(value="Waiting for Spotify")
        self.artist_var = tk.StringVar(value="")
        self.progress_var = tk.StringVar(value="")
        self.local_seek_position_var = tk.DoubleVar(value=0)
        self.local_seek_elapsed_var = tk.StringVar(value="0:00")
        self.local_seek_duration_var = tk.StringVar(value="0:00")
        self.bpm_var = tk.StringVar(
            value="Estimated BPM: waiting for audio..."
        )
        initial_message = (
            "\n".join(self.startup_warnings)
            if self.startup_warnings
            else "Connect to Spotify to begin."
        )
        self.message_var = tk.StringVar(value=initial_message)
        self.audio_var = tk.StringVar(value=self.audio_status)
        self.lyric_text = "Connect to Spotify to begin."
        self._offline = None
        self._last_snapshot = None
        self._make_widgets()
        self._refresh_soundfont_choices()
        self._refresh_audio_collection()
        self._apply_theme()
        self._apply_font(save=False)
        self._resize_lyrics()
        self._preferences_ready = True
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.root.bind("<Configure>", self._on_resize)
        self.audio_thread = threading.Thread(
            target=self._capture_audio,
            daemon=True,
        )
        self.audio_thread.start()
        if self.visualizer_overlay_var.get():
            self._open_visualizer_overlay()
        self._animate_after_id = self.root.after(40, self._animate)
        self._welcome_notification_after_id = self.root.after(
            600,
            self._show_welcome_notification,
        )
        self._process_events_after_id = self.root.after(
            100,
            self._process_events,
        )
        if self.client_id_var.get():
            self._connect_after_id = self.root.after(
                350,
                self.connect_spotify,
            )

    def _theme_data(self, name):
        if name in self.custom_themes:
            return self.custom_themes[name]
        return THEMES.get(name, THEMES["Matrix Green"])

    def _copy_soundfont_to_library(self, source_path):
        source = Path(source_path).expanduser().resolve()
        if source.suffix.lower() != ".sf2" or not source.is_file():
            raise ValueError("Choose an existing SoundFont (.sf2) file.")

        self.soundfont_directory.mkdir(parents=True, exist_ok=True)
        library = self.soundfont_directory.resolve()
        if source.parent == library:
            return source

        candidate = library / source.name
        suffix_number = 2
        while candidate.exists():
            if (
                candidate.stat().st_size == source.stat().st_size
                and filecmp.cmp(source, candidate, shallow=False)
            ):
                return candidate
            candidate = library / "{} ({}){}".format(
                source.stem,
                suffix_number,
                source.suffix,
            )
            suffix_number += 1

        handle, temporary_path = tempfile.mkstemp(
            prefix="soundfont_",
            suffix=".tmp",
            dir=str(library),
        )
        os.close(handle)
        try:
            shutil.copy2(source, temporary_path)
            os.replace(temporary_path, candidate)
        finally:
            try:
                os.unlink(temporary_path)
            except FileNotFoundError:
                pass
        return candidate

    def _prepare_saved_soundfont(self):
        if not self.soundfont_path:
            return

        saved_path = Path(self.soundfont_path).expanduser()
        if saved_path.suffix.lower() != ".sf2" or not saved_path.is_file():
            self.startup_warnings.append(
                "The saved SoundFont could not be found; MIDI will use the "
                "Windows synthesizer until another SoundFont is selected."
            )
            self.soundfont_path = ""
            self.preferences["soundfont_path"] = ""
            try:
                save_settings(self.preferences, self.settings_file)
            except OSError as error:
                self.startup_warnings.append(
                    "The missing SoundFont setting could not be cleared: {}".format(
                        error
                    )
                )
            return

        try:
            managed_path = self._copy_soundfont_to_library(saved_path)
        except (OSError, ValueError) as error:
            self.startup_warnings.append(
                "The saved SoundFont could not be copied to the managed library: "
                "{}".format(error)
            )
            self.soundfont_path = str(saved_path.resolve())
            return

        self.soundfont_path = str(managed_path)
        if self.preferences.get("soundfont_path") != self.soundfont_path:
            self.preferences["soundfont_path"] = self.soundfont_path
            try:
                save_settings(self.preferences, self.settings_file)
            except OSError as error:
                self.startup_warnings.append(
                    "The managed SoundFont path could not be saved: {}".format(
                        error
                    )
                )

    def _save_preferences(self):
        if not self._preferences_ready:
            return True
        self._pending_settings_save = None
        self.preferences.update(
            {
                "theme": self.theme_var.get(),
                "font_family": self.font_var.get(),
                "font_override": self.font_override,
                "font_size": self.size_var.get(),
                "visualizer_style": self.visualizer_var.get(),
                "sensitivity": round(self.sensitivity_var.get(), 2),
                "smoothing": round(self.smoothing_var.get(), 2),
                "refresh_rate": self.refresh_rate_var.get(),
                "particle_count": self.particle_count_var.get(),
                "reduced_motion": self.reduced_motion_var.get(),
                "scanlines": self.scanlines_var.get(),
                "visualizer_overlay": self.visualizer_overlay_var.get(),
                "soundfont_path": self.soundfont_path,
            }
        )
        if self.overlay_window is not None:
            self.preferences["visualizer_overlay_geometry"] = (
                self.overlay_window.geometry()
            )
        try:
            save_settings(self.preferences, self.settings_file)
        except OSError as error:
            self.message_var.set("Settings could not be saved: {}".format(error))
            return False
        return True

    def _make_widgets(self):
        self.header = tk.Frame(self.root, padx=24, pady=18)
        self.header.pack(fill="x")

        self.logo = tk.Label(
            self.header,
            text="BIG LYRICS",
            font=("Segoe UI", 21, "bold"),
            anchor="w",
        )
        self.logo.pack(side="left")
        self.connection_label = tk.Label(
            self.header,
            textvariable=self.connection_var,
            font=("Segoe UI", 10),
            anchor="e",
        )
        self.connection_label.pack(side="right")

        self.settings_panel = tk.Frame(self.root, padx=24, pady=10)
        self.settings_panel.pack(fill="x")
        self.style = ttk.Style(self.root)
        self.style.theme_use("clam")

        self.client_id_label = tk.Label(
            self.settings_panel,
            text="Spotify Client ID",
        )
        self.client_id_label.grid(row=0, column=0, sticky="w", padx=(0, 8))
        self.client_id_entry = ttk.Entry(
            self.settings_panel,
            textvariable=self.client_id_var,
            width=28,
            show="*",
        )
        self.client_id_entry.grid(row=0, column=1, sticky="ew", padx=(0, 12))
        self.connect_button = tk.Button(
            self.settings_panel,
            text="Connect",
            command=self.connect_spotify,
            padx=14,
            pady=6,
            relief="flat",
        )
        self.connect_button.grid(row=0, column=2, padx=(0, 22))
        self.theme_label = tk.Label(self.settings_panel, text="Theme")
        self.theme_label.grid(row=0, column=3, sticky="w", padx=(0, 6))
        self.theme_combo = ttk.Combobox(
            self.settings_panel,
            textvariable=self.theme_var,
            values=tuple(THEMES) + tuple(self.custom_themes),
            state="readonly",
            width=16,
        )
        self.theme_combo.grid(row=0, column=4, sticky="ew", padx=(0, 14))
        self.size_label = tk.Label(self.settings_panel, text="Size")
        self.size_label.grid(row=0, column=5, sticky="w", padx=(0, 6))
        self.size_combo = ttk.Combobox(
            self.settings_panel,
            textvariable=self.size_var,
            values=list(LYRIC_SIZES),
            state="readonly",
            width=11,
        )
        self.size_combo.grid(row=0, column=6, sticky="ew", padx=(0, 14))
        self.font_label = tk.Label(self.settings_panel, text="Font")
        self.font_label.grid(row=0, column=7, sticky="w", padx=(0, 6))
        self.font_combo = ttk.Combobox(
            self.settings_panel,
            textvariable=self.font_var,
            values=self.font_families,
            state="readonly",
            width=19,
        )
        self.font_combo.grid(row=0, column=8, sticky="ew")
        self.settings_panel.columnconfigure(1, weight=1)
        self.settings_panel.columnconfigure(8, weight=1)
        self.theme_combo.bind("<<ComboboxSelected>>", self._apply_theme)
        self.size_combo.bind("<<ComboboxSelected>>", self._apply_font)
        self.font_combo.bind("<<ComboboxSelected>>", self._font_changed)

        self.visualizer_controls = tk.Frame(self.root, padx=24, pady=8)
        self.visualizer_controls.pack(fill="x")
        self.visualizer_label = tk.Label(
            self.visualizer_controls,
            text="Visualizer",
        )
        self.visualizer_label.grid(row=0, column=0, sticky="w", padx=(0, 6))
        self.visualizer_combo = ttk.Combobox(
            self.visualizer_controls,
            textvariable=self.visualizer_var,
            values=VISUALIZER_STYLES,
            state="readonly",
            width=20,
        )
        self.visualizer_combo.grid(row=0, column=1, padx=(0, 12))
        self.visualizer_combo.bind(
            "<<ComboboxSelected>>",
            self._visualizer_changed,
        )
        self.custom_theme_button = tk.Button(
            self.visualizer_controls,
            text="Theme editor",
            command=self.open_theme_editor,
            padx=10,
            pady=5,
            relief="flat",
        )
        self.custom_theme_button.grid(row=0, column=2, padx=(0, 6))
        self.import_theme_button = tk.Button(
            self.visualizer_controls,
            text="Import theme",
            command=self.import_theme,
            padx=10,
            pady=5,
            relief="flat",
        )
        self.import_theme_button.grid(row=0, column=3, padx=(0, 6))
        self.export_theme_button = tk.Button(
            self.visualizer_controls,
            text="Export theme",
            command=self.export_theme,
            padx=10,
            pady=5,
            relief="flat",
        )
        self.export_theme_button.grid(row=0, column=4, padx=(0, 6))
        self.delete_theme_button = tk.Button(
            self.visualizer_controls,
            text="Delete custom",
            command=self.delete_custom_theme,
            padx=10,
            pady=5,
            relief="flat",
        )
        self.delete_theme_button.grid(row=0, column=5, padx=(0, 14))
        self.visualizer_overlay_check = tk.Checkbutton(
            self.visualizer_controls,
            text="Visualizer overlay",
            variable=self.visualizer_overlay_var,
            command=self._toggle_visualizer_overlay,
            padx=4,
        )
        self.visualizer_overlay_check.grid(row=0, column=6, sticky="w")

        self.visualizer_controls.grid_columnconfigure(7, weight=1)
        self.sensitivity_label = tk.Label(
            self.visualizer_controls,
            text="Sensitivity",
        )
        self.sensitivity_label.grid(row=1, column=0, sticky="w")
        self.sensitivity_scale = tk.Scale(
            self.visualizer_controls,
            from_=0.1,
            to=4.0,
            resolution=0.1,
            orient="horizontal",
            showvalue=True,
            variable=self.sensitivity_var,
            command=self._setting_changed,
            length=140,
            highlightthickness=0,
        )
        self.sensitivity_scale.grid(row=1, column=1, sticky="ew", padx=(0, 10))
        self.smoothing_label = tk.Label(
            self.visualizer_controls,
            text="Smoothing",
        )
        self.smoothing_label.grid(row=1, column=2, sticky="w")
        self.smoothing_scale = tk.Scale(
            self.visualizer_controls,
            from_=0.0,
            to=0.95,
            resolution=0.05,
            orient="horizontal",
            showvalue=True,
            variable=self.smoothing_var,
            command=self._setting_changed,
            length=140,
            highlightthickness=0,
        )
        self.smoothing_scale.grid(row=1, column=3, sticky="ew", padx=(0, 10))
        self.refresh_rate_label = tk.Label(
            self.visualizer_controls,
            text="FPS",
        )
        self.refresh_rate_label.grid(row=1, column=4, sticky="e", padx=(0, 5))
        self.refresh_rate_combo = ttk.Combobox(
            self.visualizer_controls,
            textvariable=self.refresh_rate_var,
            values=(15, 30, 45, 60),
            state="readonly",
            width=4,
        )
        self.refresh_rate_combo.grid(row=1, column=5, sticky="w", padx=(0, 8))
        self.refresh_rate_combo.bind(
            "<<ComboboxSelected>>",
            self._setting_changed,
        )
        self.particle_count_label = tk.Label(
            self.visualizer_controls,
            text="Particles",
        )
        self.particle_count_label.grid(
            row=1, column=6, sticky="e", padx=(0, 5)
        )
        self.particle_count_combo = ttk.Combobox(
            self.visualizer_controls,
            textvariable=self.particle_count_var,
            values=(40, 80, 120, 200),
            state="readonly",
            width=5,
        )
        self.particle_count_combo.grid(row=1, column=7, sticky="w")
        self.reduced_motion_check = tk.Checkbutton(
            self.visualizer_controls,
            text="Reduced motion",
            variable=self.reduced_motion_var,
            command=self._setting_changed,
            padx=4,
        )
        self.reduced_motion_check.grid(row=2, column=0, sticky="w")
        self.scanlines_check = tk.Checkbutton(
            self.visualizer_controls,
            text="CRT scanlines",
            variable=self.scanlines_var,
            command=self._setting_changed,
            padx=4,
        )
        self.scanlines_check.grid(row=2, column=1, sticky="w")

        self.track_controls = tk.Frame(self.root, padx=24, pady=8)
        self.track_controls.pack(fill="x")
        self.track_entry = ttk.Entry(
            self.track_controls,
            textvariable=self.track_id_var,
        )
        self.track_entry.pack(side="left", fill="x", expand=True, padx=(0, 10))
        self.track_entry.insert(0, "Spotify track URL or ID (manual timer)")
        self.track_entry.bind("<FocusIn>", self._clear_track_placeholder)
        self.load_track_button = tk.Button(
            self.track_controls,
            text="Load track",
            command=self.load_manual_track,
            padx=12,
            pady=5,
            relief="flat",
            state="disabled",
        )
        self.load_track_button.pack(side="left", padx=(0, 8))
        self.follow_button = tk.Button(
            self.track_controls,
            text="Follow Spotify",
            command=lambda: self._send_command(("follow",)),
            padx=12,
            pady=5,
            relief="flat",
            state="disabled",
        )
        self.follow_button.pack(side="left")

        self.collection_controls = tk.Frame(self.root, padx=24, pady=6)
        self.collection_controls.pack(fill="x")
        self.collection_label = tk.Label(
            self.collection_controls,
            text="Local collection",
        )
        self.collection_label.pack(side="left", padx=(0, 8))
        self.collection_combo = ttk.Combobox(
            self.collection_controls,
            textvariable=self.collection_var,
            state="readonly",
            width=28,
        )
        self.collection_combo.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.collection_combo.bind(
            "<<ComboboxSelected>>",
            self._on_audio_track_selected,
        )
        self.add_audio_button = tk.Button(
            self.collection_controls,
            text="Add files",
            command=self.import_audio_files,
            padx=10,
            pady=5,
            relief="flat",
        )
        self.add_audio_button.pack(side="left", padx=(0, 6))
        self.download_audio_button = tk.Button(
            self.collection_controls,
            text="Download link",
            command=self.download_audio_file,
            padx=10,
            pady=5,
            relief="flat",
        )
        self.download_audio_button.pack(side="left", padx=(0, 6))

        self.soundfont_controls = tk.Frame(self.root, padx=24, pady=4)
        self.soundfont_controls.pack(fill="x")
        self.soundfont_label = tk.Label(
            self.soundfont_controls,
            text="MIDI SoundFont",
        )
        self.soundfont_label.pack(side="left", padx=(0, 8))
        self.soundfont_combo = ttk.Combobox(
            self.soundfont_controls,
            textvariable=self.soundfont_var,
            state="readonly",
            width=38,
        )
        self.soundfont_combo.pack(side="left", fill="x", expand=True)
        self.soundfont_combo.bind(
            "<<ComboboxSelected>>",
            self._on_soundfont_selected,
        )

        self.playback_controls = tk.Frame(
            self.root,
            padx=24,
            pady=0,
            height=0,
        )
        self.playback_controls.pack(fill="x")
        self.playback_controls.pack_propagate(False)
        self.play_audio_button = tk.Button(
            self.playback_controls,
            text="Play",
            command=self.play_local_audio,
            padx=10,
            pady=5,
            relief="flat",
        )
        self.play_audio_button.pack(side="left", padx=(0, 6))
        self.pause_audio_button = tk.Button(
            self.playback_controls,
            text="Pause",
            command=self.pause_local_audio,
            padx=10,
            pady=5,
            relief="flat",
        )
        self.stop_audio_button = tk.Button(
            self.playback_controls,
            text="Stop",
            command=self.stop_local_audio,
            padx=10,
            pady=5,
            relief="flat",
        )

        self.track_panel = tk.Frame(self.root, padx=24, pady=16)
        self.track_panel.pack(fill="x", padx=24, pady=(18, 8))
        self.track_label = tk.Label(
            self.track_panel,
            textvariable=self.track_var,
            font=("Segoe UI", 15, "bold"),
        )
        self.track_label.pack()
        self.artist_label = tk.Label(
            self.track_panel,
            textvariable=self.artist_var,
            font=("Segoe UI", 11),
        )
        self.artist_label.pack(pady=(4, 0))
        self.progress_label = tk.Label(
            self.track_panel,
            textvariable=self.progress_var,
            font=("Segoe UI", 9),
        )
        self.progress_label.pack(pady=(5, 0))
        self.local_seek_controls = tk.Frame(self.track_panel)
        self.local_seek_elapsed_label = tk.Label(
            self.local_seek_controls,
            textvariable=self.local_seek_elapsed_var,
            width=8,
            anchor="e",
            font=("Segoe UI", 9),
        )
        self.local_seek_elapsed_label.pack(side="left", padx=(0, 8))
        self.local_seek_scale = tk.Scale(
            self.local_seek_controls,
            from_=0,
            to=1,
            resolution=1,
            orient="horizontal",
            showvalue=False,
            variable=self.local_seek_position_var,
            command=self._preview_local_seek,
            highlightthickness=0,
            bd=0,
        )
        self.local_seek_scale.pack(side="left", fill="x", expand=True)
        self.local_seek_scale.bind(
            "<ButtonPress-1>",
            self._begin_local_seek,
        )
        self.local_seek_scale.bind(
            "<ButtonRelease-1>",
            self._end_local_seek,
        )
        self.local_seek_duration_label = tk.Label(
            self.local_seek_controls,
            textvariable=self.local_seek_duration_var,
            width=8,
            anchor="w",
            font=("Segoe UI", 9),
        )
        self.local_seek_duration_label.pack(side="left", padx=(8, 0))
        self.local_seek_controls.pack_forget()
        self.bpm_label = tk.Label(
            self.track_panel,
            textvariable=self.bpm_var,
            font=("Segoe UI", 10, "bold"),
        )
        self.bpm_label.pack(pady=(4, 0))

        self.lyric_panel = tk.Frame(self.root, padx=30, pady=35)
        self.lyric_panel.pack(fill="both", expand=True, padx=24, pady=8)
        self.lyric_canvas = tk.Canvas(
            self.lyric_panel,
            height=300,
            highlightthickness=0,
            bd=0,
        )
        self.lyric_canvas.pack(expand=True, fill="both")
        self._lyric_background_item = self.lyric_canvas.create_image(
            0,
            0,
            anchor="center",
        )
        self._lyric_text_item = self.lyric_canvas.create_text(
            0,
            0,
            text=self.lyric_text,
            justify="center",
            width=900,
            font=(self.font_var.get(), LYRIC_SIZES[self.size_var.get()], "bold"),
        )
        self.lyric_canvas.bind("<Configure>", self._on_lyric_canvas_resize)

        self.visualizer_panel = tk.Frame(self.root, padx=18, pady=10)
        self.visualizer_panel.pack(fill="x", padx=24, pady=(8, 0))
        self.visualizer = tk.Canvas(
            self.visualizer_panel,
            height=112,
            highlightthickness=0,
            bd=0,
        )
        self.visualizer.pack(fill="x")
        self.audio_label = tk.Label(
            self.visualizer_panel,
            textvariable=self.audio_var,
            anchor="w",
            font=("Segoe UI", 9),
        )
        self.audio_label.pack(fill="x", pady=(5, 0))

        self.footer = tk.Frame(self.root, padx=24, pady=12)
        self.footer.pack(fill="x")
        self.message_label = tk.Label(
            self.footer,
            textvariable=self.message_var,
            anchor="w",
            justify="left",
        )
        self.message_label.pack(side="left", fill="x", expand=True)
        self.refresh_button = tk.Button(
            self.footer,
            text="Refresh lyrics",
            command=lambda: self._send_command(("refresh",)),
            padx=12,
            pady=7,
            relief="flat",
            state="disabled",
        )
        self.refresh_button.pack(side="right", padx=(8, 0))
        self.import_button = tk.Button(
            self.footer,
            text="Import .lrc",
            command=self.import_lrc,
            padx=12,
            pady=7,
            relief="flat",
        )
        self.import_button.pack(side="right", padx=(8, 0))
        self.plain_button = tk.Button(
            self.footer,
            text="Show plain lyrics",
            command=lambda: self._send_command(("plain",)),
            padx=12,
            pady=7,
            relief="flat",
            state="disabled",
        )
        self.plain_button.pack(side="right")

        self._panels = [
            self.header,
            self.settings_panel,
            self.visualizer_controls,
            self.track_controls,
            self.collection_controls,
            self.soundfont_controls,
            self.playback_controls,
            self.local_seek_controls,
            self.track_panel,
            self.lyric_panel,
            self.visualizer_panel,
            self.footer,
        ]
        self._labels = [
            self.logo,
            self.connection_label,
            self.client_id_label,
            self.theme_label,
            self.size_label,
            self.font_label,
            self.visualizer_label,
            self.sensitivity_label,
            self.smoothing_label,
            self.refresh_rate_label,
            self.particle_count_label,
            self.track_label,
            self.artist_label,
            self.progress_label,
            self.local_seek_elapsed_label,
            self.local_seek_duration_label,
            self.bpm_label,
            self.audio_label,
            self.message_label,
            self.collection_label,
            self.soundfont_label,
        ]
        self._buttons = [
            self.connect_button,
            self.load_track_button,
            self.follow_button,
            self.refresh_button,
            self.import_button,
            self.plain_button,
            self.custom_theme_button,
            self.import_theme_button,
            self.export_theme_button,
            self.delete_theme_button,
            self.add_audio_button,
            self.download_audio_button,
            self.play_audio_button,
            self.pause_audio_button,
            self.stop_audio_button,
        ]
        self._checks = [
            self.visualizer_overlay_check,
            self.reduced_motion_check,
            self.scanlines_check,
        ]
        self._scales = [
            self.sensitivity_scale,
            self.smoothing_scale,
            self.local_seek_scale,
        ]

    def _apply_theme(self, _event=None):
        self.current_theme = self.theme_var.get()
        theme = self._theme_data(self.current_theme)
        self.current_colors = theme
        self._apply_theme_data(theme)
        font_family = theme.get("font_family")
        if not self.font_override and font_family in self.font_families:
            self.font_var.set(font_family)
            self._apply_font(save=False)
        self.delete_theme_button.configure(
            state="normal" if self.current_theme in self.custom_themes else "disabled"
        )
        self._save_preferences()

    def _apply_theme_data(self, theme):
        self.current_colors = theme
        background = theme["background"]
        panel_color = theme["panel"]
        foreground = theme["foreground"]
        muted = theme["muted"]
        accent = theme["accent"]
        self.root.configure(bg=background)
        for label in self._labels:
            label.configure(
                bg=panel_color
                if label in (
                    self.track_label,
                    self.artist_label,
                    self.progress_label,
                    self.local_seek_elapsed_label,
                    self.local_seek_duration_label,
                    self.bpm_label,
                    self.audio_label,
                )
                else background,
                fg=foreground,
            )
        for panel in self._panels:
            panel.configure(bg=background)
        self.local_seek_controls.configure(bg=panel_color)
        for panel in (self.track_panel, self.lyric_panel, self.visualizer_panel):
            panel.configure(
                bg=panel_color,
                highlightbackground=theme["border"],
                highlightcolor=theme["border"],
                highlightthickness=1,
            )
        for button in self._buttons:
            button_text = contrasting_text_color(accent)
            button.configure(
                bg=accent,
                fg=button_text,
                activebackground=theme["highlight"],
                activeforeground=contrasting_text_color(theme["highlight"]),
                disabledforeground=button_text,
            )
        for widget in (
            self.client_id_label,
            self.theme_label,
            self.size_label,
            self.font_label,
            self.visualizer_label,
            self.sensitivity_label,
            self.smoothing_label,
            self.refresh_rate_label,
            self.particle_count_label,
            self.audio_label,
            self.message_label,
            self.connection_label,
            self.progress_label,
            self.local_seek_elapsed_label,
            self.local_seek_duration_label,
            self.bpm_label,
        ):
            widget.configure(fg=muted)
        if self.overlay_window is not None:
            self.overlay_window.configure(bg=panel_color)
            self.overlay_canvas.configure(bg=panel_color)
        for check in self._checks:
            check.configure(
                bg=background,
                fg=foreground,
                activebackground=background,
                activeforeground=theme["highlight"],
                selectcolor=panel_color,
            )
        for scale in self._scales:
            scale.configure(
                bg=background,
                fg=muted,
                troughcolor=panel_color,
                activebackground=accent,
            )
        self.visualizer.configure(bg=panel_color)
        self.lyric_canvas.configure(bg=panel_color)
        self.lyric_canvas.itemconfigure(
            self._lyric_text_item,
            fill=foreground,
        )
        self.style.configure(
            "TCombobox",
            fieldbackground=panel_color,
            background=panel_color,
            foreground=foreground,
            arrowcolor=accent,
            bordercolor=theme["border"],
        )
        self.style.map(
            "TCombobox",
            fieldbackground=[("readonly", panel_color)],
            selectbackground=[("readonly", panel_color)],
            selectforeground=[("readonly", foreground)],
        )
        self._draw_bars()

    def _apply_font(self, _event=None, save=True):
        size = LYRIC_SIZES.get(self.size_var.get(), LYRIC_SIZES["Medium"])
        self.lyric_canvas.itemconfigure(
            self._lyric_text_item,
            font=(self.font_var.get(), size, "bold")
        )
        self._resize_lyrics()
        if save:
            self._save_preferences()

    def _font_changed(self, _event=None):
        self.font_override = True
        self._apply_font()

    def _visualizer_changed(self, _event=None):
        self._draw_bars()
        self._save_preferences()

    def _setting_changed(self, _value=None):
        self._draw_bars()
        if isinstance(_value, str):
            if self._pending_settings_save is not None:
                self.root.after_cancel(self._pending_settings_save)
            self._pending_settings_save = self.root.after(
                350,
                self._save_preferences,
            )
        else:
            self._save_preferences()

    def _toggle_visualizer_overlay(self):
        if self.visualizer_overlay_var.get():
            try:
                self._open_visualizer_overlay()
            except tk.TclError as error:
                self.visualizer_overlay_var.set(False)
                self.message_var.set(
                    "Could not open visualizer overlay: {}".format(error)
                )
        else:
            self._destroy_visualizer_overlay()
        self._save_preferences()

    def _open_visualizer_overlay(self):
        if self.overlay_window is not None:
            return
        overlay = tk.Toplevel(self.root)
        overlay.title("BIG LYRICS - Visualizer")
        if self.icon_path.is_file():
            try:
                overlay.iconbitmap(str(self.icon_path))
            except tk.TclError as error:
                self.message_var.set(
                    "Could not set visualizer window icon: {}".format(error)
                )
        overlay.geometry(self.preferences["visualizer_overlay_geometry"])
        overlay.minsize(240, 100)
        overlay.attributes("-topmost", True)
        overlay.configure(bg=self.current_colors["panel"])
        overlay.protocol("WM_DELETE_WINDOW", self._close_visualizer_overlay)
        canvas = tk.Canvas(
            overlay,
            height=150,
            highlightthickness=0,
            bd=0,
            bg=self.current_colors["panel"],
        )
        canvas.pack(fill="both", expand=True)
        self.overlay_window = overlay
        self.overlay_canvas = canvas
        self._draw_bars()

    def _destroy_visualizer_overlay(self):
        if self.overlay_window is None:
            return
        self.preferences["visualizer_overlay_geometry"] = (
            self.overlay_window.geometry()
        )
        self._visualizer_states.pop(self.overlay_canvas, None)
        overlay = self.overlay_window
        self.overlay_window = None
        self.overlay_canvas = None
        overlay.destroy()

    def _close_visualizer_overlay(self):
        self._destroy_visualizer_overlay()
        self.visualizer_overlay_var.set(False)
        self._save_preferences()

    def _refresh_theme_options(self):
        self.theme_combo.configure(values=tuple(THEMES) + tuple(self.custom_themes))
        self.delete_theme_button.configure(
            state="normal" if self.theme_var.get() in self.custom_themes else "disabled"
        )

    def open_theme_editor(self):
        original_theme = self.theme_var.get()
        original_colors = self._theme_data(original_theme)
        colors = {key: original_colors[key] for key in THEME_COLOR_KEYS}
        custom_name = (
            original_theme
            if original_theme in self.custom_themes
            else "{} Custom".format(original_theme)
        )
        dialog = tk.Toplevel(self.root)
        dialog.title("Custom theme")
        dialog.transient(self.root)
        dialog.resizable(False, False)
        dialog.grab_set()

        name_var = tk.StringVar(value=custom_name)
        name_label = tk.Label(dialog, text="Theme name")
        name_label.grid(row=0, column=0, sticky="w", padx=12, pady=8)
        name_entry = ttk.Entry(dialog, textvariable=name_var, width=28)
        name_entry.grid(row=0, column=1, columnspan=2, sticky="ew", padx=12, pady=8)
        swatches = {}

        def update_preview():
            self._apply_theme_data(colors)
            self._draw_bars()

        def choose_color(key):
            selected = colorchooser.askcolor(
                color=colors[key],
                parent=dialog,
                title="Choose {}".format(key.replace("_", " ")),
            )[1]
            if selected:
                colors[key] = selected
                swatches[key].configure(bg=selected)
                update_preview()

        for row, key in enumerate(THEME_COLOR_KEYS, start=1):
            label = tk.Label(dialog, text=key.replace("_", " ").title())
            label.grid(row=row, column=0, sticky="w", padx=12, pady=4)
            value = tk.Label(dialog, text=colors[key], width=12, anchor="w")
            value.grid(row=row, column=1, sticky="w", padx=8)
            swatch = tk.Button(
                dialog,
                text="Choose",
                command=lambda color_key=key: choose_color(color_key),
                bg=colors[key],
                width=10,
            )
            swatch.grid(row=row, column=2, padx=12, pady=4)
            swatches[key] = swatch

        def cancel():
            self.theme_var.set(original_theme)
            self._apply_theme()
            dialog.destroy()

        def save():
            try:
                name, validated = validate_custom_theme(
                    name_var.get(),
                    colors,
                    builtin_names=THEMES,
                )
            except ValueError as error:
                messagebox.showerror("Invalid theme", str(error), parent=dialog)
                return

            old_name = (
                original_theme
                if original_theme in self.custom_themes
                else None
            )
            existing_name = next(
                (
                    item
                    for item in self.custom_themes
                    if item.casefold() == name.casefold()
                ),
                None,
            )
            if existing_name and existing_name != old_name:
                if not messagebox.askyesno(
                    "Replace custom theme?",
                    "A custom theme with that name already exists. Replace it?",
                    parent=dialog,
                ):
                    return

            updated = dict(self.custom_themes)
            if old_name and old_name != name:
                updated.pop(old_name, None)
            updated[name] = validated
            try:
                save_custom_themes(
                    updated,
                    self.themes_file,
                    builtin_names=THEMES,
                )
            except (OSError, ValueError) as error:
                messagebox.showerror(
                    "Could not save theme",
                    str(error),
                    parent=dialog,
                )
                return
            self.custom_themes = updated
            self._refresh_theme_options()
            self.theme_var.set(name)
            self._apply_theme()
            self.message_var.set("Saved custom theme: {}".format(name))
            dialog.destroy()

        buttons = tk.Frame(dialog)
        buttons.grid(
            row=len(THEME_COLOR_KEYS) + 1,
            column=0,
            columnspan=3,
            sticky="e",
            padx=12,
            pady=12,
        )
        tk.Button(buttons, text="Cancel", command=cancel).pack(
            side="right", padx=(8, 0)
        )
        tk.Button(buttons, text="Save theme", command=save).pack(side="right")
        dialog.protocol("WM_DELETE_WINDOW", cancel)
        name_entry.focus_set()

    def delete_custom_theme(self):
        name = self.theme_var.get()
        if name not in self.custom_themes:
            return
        if not messagebox.askyesno(
            "Delete custom theme",
            "Delete the custom theme {!r}?".format(name),
            parent=self.root,
        ):
            return
        updated = dict(self.custom_themes)
        del updated[name]
        try:
            save_custom_themes(
                updated,
                self.themes_file,
                builtin_names=THEMES,
            )
        except (OSError, ValueError) as error:
            messagebox.showerror("Could not delete theme", str(error), parent=self.root)
            return
        self.custom_themes = updated
        self._refresh_theme_options()
        self.theme_var.set("Matrix Green")
        self._apply_theme()
        self.message_var.set("Deleted custom theme: {}".format(name))

    def import_theme(self):
        path = filedialog.askopenfilename(
            parent=self.root,
            title="Import theme",
            filetypes=(("BIG LYRICS theme", "*.json"), ("All files", "*.*")),
        )
        if not path:
            return
        try:
            name, colors = read_theme_export(path, builtin_names=THEMES)
        except (OSError, ValueError) as error:
            messagebox.showerror("Invalid theme file", str(error), parent=self.root)
            return
        existing_name = next(
            (
                item
                for item in self.custom_themes
                if item.casefold() == name.casefold()
            ),
            None,
        )
        if existing_name and not messagebox.askyesno(
            "Replace custom theme?",
            "A custom theme with that name already exists. Replace it?",
            parent=self.root,
        ):
            return
        updated = dict(self.custom_themes)
        if existing_name:
            updated.pop(existing_name)
        updated[name] = colors
        try:
            save_custom_themes(
                updated,
                self.themes_file,
                builtin_names=THEMES,
            )
        except (OSError, ValueError) as error:
            messagebox.showerror(
                "Could not import theme",
                str(error),
                parent=self.root,
            )
            return
        self.custom_themes = updated
        self._refresh_theme_options()
        self.theme_var.set(name)
        self._apply_theme()
        self.message_var.set("Imported custom theme: {}".format(name))

    def export_theme(self):
        name = self.theme_var.get()
        path = filedialog.asksaveasfilename(
            parent=self.root,
            title="Export theme",
            defaultextension=".json",
            initialfile="{}.json".format(name),
            filetypes=(("BIG LYRICS theme", "*.json"),),
        )
        if not path:
            return
        colors = {
            key: self.current_colors[key]
            for key in THEME_COLOR_KEYS
        }
        try:
            write_theme_export(name, colors, path)
        except (OSError, ValueError) as error:
            messagebox.showerror("Could not export theme", str(error), parent=self.root)
            return
        self.message_var.set("Exported theme: {}".format(name))

    def _resize_lyrics(self):
        if not hasattr(self, "lyric_canvas"):
            return
        width = self.lyric_canvas.winfo_width()
        height = self.lyric_canvas.winfo_height()
        self.lyric_canvas.coords(
            self._lyric_background_item,
            width / 2,
            height / 2,
        )
        self.lyric_canvas.coords(
            self._lyric_text_item,
            width / 2,
            height / 2,
        )
        self.lyric_canvas.itemconfigure(
            self._lyric_text_item,
            width=max(260, min(width - 48, self.root.winfo_width() - 150)),
        )
        self._draw_lyric_background()

    def _on_lyric_canvas_resize(self, _event):
        self._resize_lyrics()

    def _on_resize(self, event):
        if event.widget is self.root:
            self._resize_lyrics()
            self._draw_bars()

    def _clear_track_placeholder(self, _event):
        if self.track_id_var.get() == "Spotify track URL or ID (manual timer)":
            self.track_id_var.set("")

    def connect_spotify(self):
        self._connect_after_id = None
        if self.worker and self.worker.is_alive():
            return
        client_id = self.client_id_var.get().strip()
        if not client_id:
            messagebox.showwarning(
                "Spotify Client ID",
                "Enter your Spotify Client ID first.",
                parent=self.root,
            )
            self.client_id_entry.focus_set()
            return
        self.stop_event.clear()
        self.worker = PlaybackWorker(
            client_id,
            self.events,
            self.commands,
            self.stop_event,
        )
        self.connection_var.set("Connecting...")
        self.message_var.set("Spotify sign-in will open in your browser.")
        self.connect_button.configure(state="disabled")
        self.worker.start()

    def _send_command(self, command):
        if self.worker and self.worker.is_alive():
            self.commands.put(command)
        elif command[0] == "follow":
            self.message_var.set("Connect to Spotify first.")

    def load_manual_track(self):
        track_id = self.track_id_var.get().strip()
        if track_id == "Spotify track URL or ID (manual timer)":
            track_id = ""
        if not track_id:
            messagebox.showwarning(
                "Manual track",
                "Enter a Spotify track URL or ID.",
                parent=self.root,
            )
            return
        self._send_command(("manual_track", track_id))

    def _refresh_soundfont_choices(self):
        options = [NO_SOUNDFONT_OPTION]
        choice_paths = {NO_SOUNDFONT_OPTION: ""}
        try:
            self.soundfont_directory.mkdir(parents=True, exist_ok=True)
            soundfont_files = sorted(
                self.soundfont_directory.glob("*.sf2"),
                key=lambda path: path.name.casefold(),
            )
        except OSError as error:
            soundfont_files = []
            self.message_var.set(
                "SoundFont library could not be opened: {}".format(error)
            )

        for path in soundfont_files:
            if path.is_file():
                options.append(path.name)
                choice_paths[path.name] = str(path.resolve())

        selected_path = ""
        if self.soundfont_path:
            selected_path = str(Path(self.soundfont_path).expanduser().resolve())
            if selected_path not in choice_paths.values():
                label = "External: {}".format(Path(selected_path).name)
                options.append(label)
                choice_paths[label] = selected_path

        options.append(LOAD_SOUNDFONT_OPTION)
        self._soundfont_choice_paths = choice_paths
        self.soundfont_combo.configure(values=options)
        selected_option = next(
            (
                option
                for option, path in choice_paths.items()
                if path == selected_path
            ),
            NO_SOUNDFONT_OPTION,
        )
        self.soundfont_var.set(selected_option)

    def _on_soundfont_selected(self, _event=None):
        option = self.soundfont_var.get()
        if option == LOAD_SOUNDFONT_OPTION:
            self._refresh_soundfont_choices()
            self.choose_soundfont()
            return

        if option not in self._soundfont_choice_paths:
            self._refresh_soundfont_choices()
            self.message_var.set("The selected SoundFont is unavailable.")
            return

        self._commit_soundfont_selection(
            self._soundfont_choice_paths[option]
        )

    def _commit_soundfont_selection(self, soundfont_path):
        previous_path = self.soundfont_path
        self.soundfont_path = soundfont_path
        if not self._save_preferences():
            self.soundfont_path = previous_path
            self.preferences["soundfont_path"] = previous_path
            self._refresh_soundfont_choices()
            return False

        fluid_available = True
        if soundfont_path:
            try:
                fluidsynth = load_fluidsynth()
                probe_synth = fluidsynth.Synth(samplerate=48000)
                probe_synth.delete()
            except (ImportError, OSError, RuntimeError):
                fluid_available = False
                message = (
                    "FluidSynth is unavailable. On Windows, MIDI uses the "
                    "built-in synthesizer, which ignores SoundFonts."
                )
                self.message_var.set(message)
                messagebox.showwarning(
                    "FluidSynth unavailable",
                    message,
                    parent=self.root,
                )

        playback_change = None
        if fluid_available:
            try:
                playback_change = self.local_audio_player.change_soundfont(
                    soundfont_path
                )
            except (OSError, RuntimeError, TypeError, ValueError) as error:
                self.soundfont_path = previous_path
                self.preferences["soundfont_path"] = previous_path
                settings_restored = self._save_preferences()
                self._refresh_soundfont_choices()
                message = "Could not change the active MIDI SoundFont: {}".format(
                    error
                )
                if not settings_restored:
                    message += " The previous setting could not be saved."
                self.message_var.set(message)
                messagebox.showerror(
                    "Could not change SoundFont",
                    message,
                    parent=self.root,
                )
                return False

        if not soundfont_path:
            message = (
                "MIDI continued at its current position with the Windows "
                "synthesizer."
                if playback_change == "changed"
                else "MIDI will use the Windows built-in synthesizer."
            )
        elif not fluid_available:
            message = (
                "FluidSynth is unavailable. On Windows, MIDI uses the "
                "built-in synthesizer, which ignores SoundFonts."
            )
        elif playback_change == "changed":
            message = "SoundFont changed at the current MIDI position: {}".format(
                Path(soundfont_path).name
            )
        else:
            message = "Selected MIDI SoundFont: {}".format(
                Path(soundfont_path).name
            )

        self.message_var.set(message)
        self._refresh_soundfont_choices()
        return True

    def _refresh_audio_collection(self):
        if self.audio_library is None:
            values = ()
            track_ids = []
            state = "disabled"
        else:
            selected = self.collection_combo.current()
            selected_id = (
                self._collection_track_ids[selected]
                if 0 <= selected < len(self._collection_track_ids)
                else None
            )
            values = []
            track_ids = []
            for track in self.audio_library.tracks:
                details = track["format"].upper()
                if track["bpm"] is not None:
                    details += ", {} BPM".format(track["bpm"])
                values.append("{} ({})".format(track["title"], details))
                track_ids.append(track["id"])
            state = "readonly"

        self._collection_track_ids = track_ids
        self.collection_combo.configure(values=values, state=state)
        button_state = (
            "normal"
            if self.audio_library is not None and not self._library_job_active
            else "disabled"
        )
        self.add_audio_button.configure(state=button_state)
        self.download_audio_button.configure(state=button_state)
        if self.audio_library is None or not values:
            self.collection_var.set("")
        else:
            selected_index = (
                track_ids.index(selected_id)
                if selected_id in track_ids
                else 0
            )
            self.collection_combo.current(selected_index)
        self._on_audio_track_selected()

    def _selected_audio_track(self):
        if self.audio_library is None:
            return None
        index = self.collection_combo.current()
        if index < 0 or index >= len(self._collection_track_ids):
            return None
        track_id = self._collection_track_ids[index]
        return next(
            (track for track in self.audio_library.tracks if track["id"] == track_id),
            None,
        )

    def _set_transport_buttons(self, state):
        for button in (
            self.play_audio_button,
            self.pause_audio_button,
            self.stop_audio_button,
        ):
            button.pack_forget()

        if state == "playing":
            self.pause_audio_button.pack(side="left", padx=(0, 6))
            self.stop_audio_button.pack(side="left")
        elif state == "paused":
            self.play_audio_button.configure(
                text="Resume",
                command=self.resume_local_audio,
            )
            self.play_audio_button.pack(side="left", padx=(0, 6))
            self.stop_audio_button.pack(side="left")
        elif state == "ready":
            self.play_audio_button.configure(
                text="Play",
                command=self.play_local_audio,
            )
            self.play_audio_button.pack(side="left")

    def _animate_playback_controls(self, visible):
        target_height = 42 if visible else 0
        if self._playback_animation_after_id is not None:
            self.root.after_cancel(self._playback_animation_after_id)
            self._playback_animation_after_id = None

        start_height = self._playback_controls_height
        if target_height == start_height:
            return
        if self.reduced_motion_var.get():
            self.playback_controls.configure(height=target_height)
            self._playback_controls_height = target_height
            return

        def animate(frame):
            progress = min(1.0, frame / 7.0)
            eased = (
                1.0 - (1.0 - progress) ** 3
                if visible
                else progress ** 3
            )
            height = round(
                start_height + (target_height - start_height) * eased
            )
            self.playback_controls.configure(height=height)
            self._playback_controls_height = height
            if frame < 7:
                self._playback_animation_after_id = self.root.after(
                    16,
                    lambda: animate(frame + 1),
                )
            else:
                self._playback_animation_after_id = None

        animate(1)

    def _sync_playback_controls(self):
        track = self._selected_audio_track()
        if track is None:
            self._set_transport_buttons("hidden")
            self._animate_playback_controls(False)
            return

        if self._local_audio_active.is_set() and self.local_audio_player.is_active():
            state = (
                "paused"
                if self.local_audio_player.is_paused()
                else "playing"
            )
        else:
            state = "ready"
        self._set_transport_buttons(state)
        self._animate_playback_controls(True)

    def _on_audio_track_selected(self, _event=None):
        selected_track = self._selected_audio_track()
        if self._local_track_id and (
            selected_track is None
            or selected_track["id"] != self._local_track_id
        ):
            self.stop_local_audio()
        self._sync_playback_controls()

    def import_audio_files(self):
        if self.audio_library is None:
            messagebox.showerror(
                "Audio collection unavailable",
                "The saved audio collection could not be loaded.",
                parent=self.root,
            )
            return
        paths = filedialog.askopenfilenames(
            parent=self.root,
            title="Add audio to local collection",
            filetypes=(
                ("Supported audio", "*.mp3 *.wav *.mid *.midi"),
                ("All files", "*.*"),
            ),
        )
        if paths:
            self._start_library_job(
                lambda: [
                    self.audio_library.import_file(path)
                    for path in paths
                ]
            )

    def download_audio_file(self):
        if self.audio_library is None:
            messagebox.showerror(
                "Audio collection unavailable",
                "The saved audio collection could not be loaded.",
                parent=self.root,
            )
            return
        if not messagebox.askyesno(
            "Confirm download rights",
            "Only use a direct HTTPS audio-file link from a source that "
            "permits downloading. You must have the rights to download and "
            "use the file. YouTube and SoundCloud links are not supported. "
            "Do you have permission to download this file?",
            parent=self.root,
        ):
            return
        url = simpledialog.askstring(
            "Download audio",
            "Direct HTTPS link to an MP3, WAV, MIDI, or MID file:",
            parent=self.root,
        )
        if url:
            self._start_library_job(
                lambda: [self.audio_library.download_file(url)]
            )

    def _start_library_job(self, operation):
        if self._library_job_active:
            return
        self._library_job_active = True
        self.add_audio_button.configure(state="disabled")
        self.download_audio_button.configure(state="disabled")
        self.message_var.set("Adding audio to the saved collection...")

        def run():
            tracks = []
            error_message = ""
            existing_ids = {
                track["id"] for track in self.audio_library.tracks
            }
            try:
                tracks = operation()
            except (OSError, ValueError, requests.RequestException) as error:
                error_message = str(error)
                tracks = [
                    track
                    for track in self.audio_library.tracks
                    if track["id"] not in existing_ids
                ]
            self.events.put(
                {
                    "kind": "library_job_done",
                    "tracks": tracks,
                    "error": error_message,
                }
            )

        threading.Thread(target=run, daemon=True).start()

    def choose_soundfont(self):
        path = filedialog.askopenfilename(
            parent=self.root,
            title="Choose MIDI SoundFont",
            filetypes=(("SoundFont files", "*.sf2"), ("All files", "*.*")),
        )
        if not path:
            self._refresh_soundfont_choices()
            return
        try:
            managed_path = self._copy_soundfont_to_library(path)
        except (OSError, ValueError) as error:
            self._refresh_soundfont_choices()
            messagebox.showerror(
                "Could not add SoundFont",
                str(error),
                parent=self.root,
            )
            return

        self._commit_soundfont_selection(str(managed_path))

    @staticmethod
    def _format_local_timestamp(position_ms):
        total_seconds = max(0, int(position_ms // 1000))
        hours, remainder = divmod(total_seconds, 3600)
        minutes, seconds = divmod(remainder, 60)
        if hours:
            return "{}:{:02d}:{:02d}".format(hours, minutes, seconds)
        return "{}:{:02d}".format(minutes, seconds)

    def _refresh_local_seek(self):
        if not self._local_audio_active.is_set():
            return
        if not self.local_seek_controls.winfo_manager():
            self.local_seek_controls.pack(
                fill="x",
                pady=(7, 0),
                before=self.bpm_label,
            )

        duration_ms = self.local_audio_player.duration_ms()
        position_ms = self.local_audio_player.position_ms()
        self.local_seek_elapsed_var.set(
            self._format_local_timestamp(position_ms)
        )
        if duration_ms is None:
            self.local_seek_duration_var.set("--:--")
            self.local_seek_scale.configure(to=1, state="disabled")
            self.local_seek_position_var.set(0)
            return

        self.local_seek_duration_var.set(
            self._format_local_timestamp(duration_ms)
        )
        self.local_seek_scale.configure(to=max(1, duration_ms), state="normal")
        if not self._local_seek_dragging:
            self.local_seek_position_var.set(position_ms)

    def _preview_local_seek(self, value):
        if self._local_seek_dragging:
            self.local_seek_elapsed_var.set(
                self._format_local_timestamp(float(value))
            )

    def _begin_local_seek(self, _event=None):
        self._local_seek_dragging = (
            self._local_audio_active.is_set()
            and self.local_audio_player.duration_ms() is not None
        )

    def _end_local_seek(self, _event=None):
        # Tk's Scale class binding can update the value after the widget-level
        # release binding. Defer the commit until idle and accept a click-to-seek
        # even if the drag flag was not set by an earlier motion event.
        if (
            self._local_audio_active.is_set()
            and self.local_audio_player.duration_ms() is not None
        ):
            self._local_seek_dragging = True
            self.root.after_idle(self._commit_local_seek)

    def _commit_local_seek(self):
        if not self._local_seek_dragging:
            return
        position_ms = self.local_seek_position_var.get()
        self._local_seek_dragging = False
        try:
            self.local_audio_player.seek(position_ms)
        except (OSError, RuntimeError, ValueError) as error:
            self.message_var.set("Could not seek local playback: {}".format(error))
            messagebox.showerror(
                "Could not seek local playback",
                str(error),
                parent=self.root,
            )
        else:
            self.message_var.set(
                "Local playback moved to {}.".format(
                    self._format_local_timestamp(position_ms)
                )
            )
        self._refresh_local_seek()

    def play_local_audio(self):
        track = self._selected_audio_track()
        if track is None:
            messagebox.showwarning(
                "Local collection",
                "Add or select a local audio file first.",
                parent=self.root,
            )
            return

        try:
            self.local_audio_player.play(track["path"], self.soundfont_path)
        except (OSError, RuntimeError, ValueError) as error:
            self._local_audio_active.clear()
            self._local_track_id = None
            self._sync_playback_controls()
            self.message_var.set("Could not load local audio: {}".format(error))
            messagebox.showerror(
                "Could not load local audio",
                str(error),
                parent=self.root,
            )
            return

        self._local_track_id = track["id"]
        self._local_track_bpm_saved = track["bpm"]
        self._local_audio_active.set()
        self._refresh_local_seek()
        self._offline = None
        self._reset_bpm()
        self._set_audio_status("Capturing local BIG LYRICS audio.")
        self.connection_var.set("Local playback")
        self.track_var.set(track["title"])
        self.artist_var.set("Local file")
        self.progress_var.set(track["format"].upper())
        self._set_lyric("Local file playback (lyrics are not synchronized).")
        message = "Playing local file: {}".format(track["title"])
        if self.local_audio_player.warning:
            message = "{} {}".format(message, self.local_audio_player.warning)
        self.message_var.set(message)
        self._sync_playback_controls()
        self._notify(
            "Local song loaded",
            "Your local file is ready and playing.",
        )
        if self._local_poll_after_id is not None:
            self.root.after_cancel(self._local_poll_after_id)
        self._local_poll_after_id = self.root.after(250, self._poll_local_audio)

    def _poll_local_audio(self):
        self._local_poll_after_id = None
        if self.local_audio_player.error:
            error = self.local_audio_player.error
            self.stop_local_audio()
            self.message_var.set("Local audio playback failed: {}".format(error))
            messagebox.showerror(
                "Local audio playback failed",
                error,
                parent=self.root,
            )
            return
        try:
            active = self.local_audio_player.is_active()
        except (OSError, RuntimeError) as error:
            self.stop_local_audio()
            self.message_var.set(
                "Could not check local playback status: {}".format(error)
            )
            messagebox.showerror(
                "Local playback error",
                str(error),
                parent=self.root,
            )
            return
        if active:
            self._refresh_local_seek()
            self._local_poll_after_id = self.root.after(
                250,
                self._poll_local_audio,
            )
            return
        self.local_audio_player.stop()
        self._local_audio_active.clear()
        self._local_track_id = None
        self._local_seek_dragging = False
        self.local_seek_controls.pack_forget()
        self._set_audio_status("Local song finished.")
        self._restore_playback_display()
        self._sync_playback_controls()

    def pause_local_audio(self):
        if not self._local_audio_active.is_set():
            return
        try:
            self.local_audio_player.pause()
        except (OSError, RuntimeError, ValueError) as error:
            messagebox.showerror(
                "Could not pause local audio",
                str(error),
                parent=self.root,
            )
            return
        self.message_var.set("Local playback paused.")
        self._refresh_local_seek()
        self._sync_playback_controls()

    def resume_local_audio(self):
        if not self._local_audio_active.is_set():
            self.play_local_audio()
            return
        try:
            self.local_audio_player.resume()
        except (OSError, RuntimeError, ValueError) as error:
            messagebox.showerror(
                "Could not resume local audio",
                str(error),
                parent=self.root,
            )
            return
        self.message_var.set("Local playback resumed.")
        self._refresh_local_seek()
        self._sync_playback_controls()

    def stop_local_audio(self):
        if self._local_poll_after_id is not None:
            self.root.after_cancel(self._local_poll_after_id)
            self._local_poll_after_id = None
        try:
            self.local_audio_player.stop()
        except (OSError, RuntimeError, ValueError) as error:
            messagebox.showerror(
                "Could not stop local audio",
                str(error),
                parent=self.root,
            )
            return
        self._local_audio_active.clear()
        self._local_track_id = None
        self._local_seek_dragging = False
        self.local_seek_controls.pack_forget()
        self._reset_bpm()
        self._set_audio_status("Local playback stopped.")
        self.message_var.set("Local playback stopped.")
        self._restore_playback_display()
        self._sync_playback_controls()

    def _restore_playback_display(self):
        if self._last_snapshot is not None:
            self._apply_snapshot(self._last_snapshot)
            return
        self.connection_var.set(
            "Connected to Spotify"
            if self._spotify_connected
            else "Not connected"
        )
        self.track_var.set("Waiting for Spotify")
        self.artist_var.set("")
        self.progress_var.set("")
        self._set_lyric("Connect to Spotify to begin.")

    def _show_welcome_notification(self):
        self._welcome_notification_after_id = None
        welcome_page = self.resource_directory / "welcome.html"
        if not welcome_page.is_file():
            self.message_var.set(
                "Welcome notification unavailable: welcome.html was not found."
            )
            return
        try:
            welcome_url = self._start_welcome_page_server()
        except (OSError, RuntimeError) as error:
            self.message_var.set(
                "Could not open the welcome page in a browser: {}".format(error)
            )
            return
        self._notify(
            "Thanks for installing BIG LYRICS!",
            "Open the welcome page or visit the project on GitHub.",
            actions=(
                ("Welcome page", welcome_url),
                ("GitHub", "https://github.com/Z3naVelvet"),
            ),
        )

    def _start_welcome_page_server(self):
        if self._welcome_server is None:
            server = ThreadingHTTPServer(
                (WELCOME_SERVER_HOST, 0),
                _welcome_page_handler(self.resource_directory),
            )
            thread = threading.Thread(
                target=server.serve_forever,
                daemon=True,
            )
            try:
                thread.start()
            except RuntimeError:
                server.server_close()
                raise
            self._welcome_server = server
            self._welcome_server_thread = thread
        return "http://{}:{}/welcome".format(
            WELCOME_SERVER_HOST,
            self._welcome_server.server_address[1]
        )

    def _notify(self, title, message, actions=()):
        try:
            from winotify import Notification

            notification = Notification(
                app_id="BIG LYRICS",
                title=title,
                msg=message,
                icon=(
                    escape(self.notification_icon_path, {'"': "&quot;"})
                    if self.notification_icon_path
                    else ""
                ),
                duration="short",
            )
            notification.tag = "big-lyrics"
            notification.group = "big-lyrics"
            for label, destination in actions:
                notification.add_actions(label=label, launch=destination)
            notification.show()
        except (ImportError, OSError, RuntimeError, ValueError) as error:
            self.message_var.set(
                "Windows notification unavailable: {}".format(error)
            )

    def import_lrc(self):
        path = filedialog.askopenfilename(
            parent=self.root,
            title="Import synchronized lyrics",
            filetypes=(("LRC lyrics", "*.lrc"), ("All files", "*.*")),
        )
        if not path:
            return
        try:
            lyrics = read_lrc_file(path)
        except (OSError, UnicodeError) as error:
            messagebox.showerror(
                "Could not import lyrics",
                str(error),
                parent=self.root,
            )
            return
        if not lyrics:
            messagebox.showwarning(
                "No timestamped lyrics",
                "That .lrc file contains no usable timestamped lines.",
                parent=self.root,
            )
            return
        if self.worker and self.worker.is_alive():
            self.commands.put(("import", lyrics, path))
        else:
            self._offline = {
                "title": os.path.splitext(os.path.basename(path))[0],
                "artist": "Imported lyrics",
                "lyrics": lyrics,
                "timestamps": [timestamp for timestamp, _line in lyrics],
                "started": time.monotonic(),
                "path": path,
            }
            self.message_var.set("Showing imported lyrics on a manual timer.")
            self._display_offline()

    def _display_offline(self):
        if not self._offline:
            return
        position_ms = int((time.monotonic() - self._offline["started"]) * 1000)
        self.track_var.set(self._offline["title"])
        self.artist_var.set(self._offline["artist"])
        self.progress_var.set("Manual timer")
        self._set_lyric(
            lyric_at_position(
                self._offline["lyrics"],
                self._offline["timestamps"],
                position_ms,
            )
        )

    def _process_events(self):
        latest_snapshot = None
        while True:
            try:
                event = self.events.get_nowait()
            except queue.Empty:
                break
            if event["kind"] == "connected":
                self._spotify_connected = True
                if not self._local_audio_active.is_set():
                    self.connection_var.set("Connected to Spotify")
                self.message_var.set(event["message"])
                self.refresh_button.configure(state="normal")
                self.load_track_button.configure(state="normal")
                self.follow_button.configure(state="normal")
            elif event["kind"] == "disconnected":
                self._spotify_connected = False
                self._last_snapshot = None
                if not self._local_audio_active.is_set():
                    self.connection_var.set("Not connected")
                self.message_var.set(event["message"])
                self.connect_button.configure(state="normal")
            elif event["kind"] == "snapshot":
                latest_snapshot = event
            elif event["kind"] == "library_job_done":
                self._library_job_active = False
                self.add_audio_button.configure(state="normal")
                self.download_audio_button.configure(state="normal")
                self._refresh_audio_collection()
                if event["tracks"]:
                    selected_id = event["tracks"][-1]["id"]
                    self.collection_combo.current(
                        self._collection_track_ids.index(selected_id)
                    )
                    self._on_audio_track_selected()
                    self.message_var.set(
                        "Added {} file(s) to the saved local collection.".format(
                            len(event["tracks"])
                        )
                    )
                if event["error"]:
                    self.message_var.set(
                        "Could not add audio: {}".format(event["error"])
                    )
        if latest_snapshot:
            self._last_snapshot = latest_snapshot
            if not self._local_audio_active.is_set():
                self._offline = None
                self._apply_snapshot(latest_snapshot)
        elif self._offline:
            self._display_offline()
        with self.audio_lock:
            audio_status = self.audio_status
            current_bpm = self.current_bpm
        self.audio_var.set(audio_status)
        self.bpm_var.set(
            "Estimated BPM: {}".format(current_bpm)
            if current_bpm is not None
            else "Estimated BPM: waiting for audio..."
        )
        if (
            current_bpm is not None
            and self._local_track_id
            and current_bpm != self._local_track_bpm_saved
        ):
            try:
                self.audio_library.save_bpm(self._local_track_id, current_bpm)
                self._refresh_audio_collection()
            except (KeyError, OSError) as error:
                self.message_var.set(
                    "Could not save local song analysis: {}".format(error)
                )
            self._local_track_bpm_saved = current_bpm
        if self.worker and not self.worker.is_alive():
            self.connect_button.configure(state="normal")
        self._process_events_after_id = self.root.after(
            100,
            self._process_events,
        )

    def _apply_snapshot(self, snapshot):
        self.connection_var.set(
            "Manual timer"
            if snapshot["status"] == "manual"
            else "Spotify {}".format(snapshot["status"].capitalize())
        )
        if snapshot["has_info"]:
            self.track_var.set(snapshot["title"])
            self.artist_var.set(snapshot["artist"])
        else:
            self.track_var.set("Waiting for Spotify")
            self.artist_var.set("")
        self.progress_var.set(
            " | ".join(
                part
                for part in (snapshot["progress"], snapshot["device"])
                if part
            )
        )
        if snapshot["line"] != self.lyric_text:
            self._set_lyric(snapshot["line"])
        if snapshot["message"] != self.message_var.get():
            self.message_var.set(snapshot["message"])
        self.plain_button.configure(
            state=(
                "normal"
                if snapshot["lyric_mode"] == "plain"
                else "disabled"
            )
        )

    def _set_lyric(self, text):
        self.lyric_text = text
        self.lyric_canvas.itemconfigure(self._lyric_text_item, text=text)

    def _capture_audio(self):
        while not self.stop_event.is_set():
            use_local_audio = self._local_audio_active.is_set()
            if use_local_audio:
                process_id = os.getpid()
            else:
                try:
                    process_id = spotify_process_root_pid()
                except psutil.Error as error:
                    self._set_audio_status(
                        "Could not inspect Spotify processes: {}".format(error)
                    )
                    self.stop_event.wait(1.0)
                    continue
            if process_id is None:
                self._reset_bpm()
                self._set_audio_status(
                    "Waiting for local playback or the Spotify desktop app."
                )
                self.stop_event.wait(1.0)
                continue

            source_name = "local BIG LYRICS" if use_local_audio else "Spotify desktop"
            capture = None
            try:
                capture = ProcessAudioCapture(
                    process_id,
                    on_data=self._receive_audio,
                )
                capture.start()
            except (ImportError, OSError, RuntimeError, ValueError) as error:
                if capture is not None:
                    capture.close()
                self._reset_bpm()
                self._set_audio_status(
                    "{} audio capture unavailable: {}".format(source_name, error)
                )
                self.stop_event.wait(2.0)
                continue

            self._set_audio_status("Capturing {} audio.".format(source_name))
            try:
                while (
                    not self.stop_event.is_set()
                    and psutil.pid_exists(process_id)
                    and self._local_audio_active.is_set() == use_local_audio
                ):
                    self.stop_event.wait(0.25)
            finally:
                capture.close()
                self._reset_bpm()

    def _receive_audio(self, pcm, _frames):
        try:
            samples = np.frombuffer(pcm, dtype=np.float32)
            if samples.size % 2:
                raise ValueError("Spotify audio chunk has an incomplete stereo frame.")
            samples = samples.reshape((-1, 2))
            if samples.size == 0:
                return
            levels = audio_band_levels(samples)
            mono = np.mean(samples, axis=1)
            bpm = self.bpm_estimator.update(mono, time.monotonic())
            waveform = np.interp(
                np.linspace(0, mono.size - 1, 512),
                np.arange(mono.size),
                mono,
            )
        except (TypeError, ValueError) as error:
            self._set_audio_status(
                "Audio capture returned invalid data: {}".format(error)
            )
            return

        with self.audio_lock:
            self.audio_levels = levels
            self.audio_waveform = waveform
            self.current_bpm = bpm
            source_name = (
                "local BIG LYRICS"
                if self._local_audio_active.is_set()
                else "Spotify desktop"
            )
            self.audio_status = "Capturing {} audio.".format(source_name)

    def _reset_bpm(self):
        self.bpm_estimator.reset()
        with self.audio_lock:
            self.current_bpm = None

    def _set_audio_status(self, status):
        with self.audio_lock:
            self.audio_status = status

    def _draw_bars(self):
        if not hasattr(self, "visualizer"):
            return
        self._draw_visualizer(self.visualizer)
        if self.overlay_canvas is not None:
            self._draw_visualizer(self.overlay_canvas)

    def _draw_visualizer(self, canvas):
        width = max(1, canvas.winfo_width())
        height = max(1, canvas.winfo_height())
        style = self.visualizer_var.get()
        particle_count = (
            self.particle_count_var.get()
            if style == "Particle visualizer"
            else VISUALIZER_BARS
        )
        scanlines = self.scanlines_var.get()
        layout = (style, particle_count, scanlines, width, height)
        state = self._visualizer_states.setdefault(
            canvas,
            {
                "items": [],
                "particles": [],
                "scanlines": [],
                "smoothed_levels": [0.0] * VISUALIZER_BARS,
            },
        )
        if state.get("layout") != layout:
            canvas.delete("all")
            state["items"] = []
            state["particles"] = []
            color = self.current_colors["visualizer"]
            if style in ("Equalizer bars", "Bouncing bars"):
                state["items"] = [
                    canvas.create_rectangle(
                        0, 0, 0, 0, outline="", fill=color
                    )
                    for _ in range(VISUALIZER_BARS)
                ]
            elif style == "Circular spectrum":
                state["items"] = [
                    canvas.create_line(0, 0, 0, 0, fill=color, width=2)
                    for _ in range(VISUALIZER_BARS)
                ]
            elif style == "Waveform":
                state["items"] = [
                    canvas.create_line(
                        0, 0, 0, 0, fill=color, width=2, smooth=True
                    )
                ]
            elif style == "Radial spectrum":
                state["items"] = [
                    canvas.create_polygon(
                        0,
                        0,
                        0,
                        0,
                        fill=color,
                        outline=self.current_colors["highlight"],
                        width=2,
                    )
                ]
            elif style == "ASCII waveform":
                state["items"] = [
                    canvas.create_text(
                        0,
                        0,
                        text="",
                        fill=color,
                        font=("Consolas", 12),
                    )
                ]
            elif style == "Particle visualizer":
                state["particles"] = [
                    {
                        "x": random.uniform(0, width),
                        "y": random.uniform(0, height),
                        "vx": random.uniform(-30, 30),
                        "vy": random.uniform(-35, 35),
                        "band": index % VISUALIZER_BARS,
                        "item": canvas.create_oval(
                            0, 0, 0, 0, fill=color, outline=""
                        ),
                    }
                    for index in range(particle_count)
                ]
                state["items"] = [
                    particle["item"] for particle in state["particles"]
                ]
            state["scanlines"] = []
            if scanlines:
                state["scanlines"] = [
                    canvas.create_line(
                        0,
                        y,
                        width,
                        y,
                        fill=self.current_colors["border"],
                        width=1,
                    )
                    for y in range(3, height, 5)
                ]
            state["layout"] = layout

        with self.audio_lock:
            levels = list(self.audio_levels)
            waveform = self.audio_waveform.copy()
        sensitivity = self.sensitivity_var.get()
        smoothing = self.smoothing_var.get()
        if self.reduced_motion_var.get():
            smoothing = max(smoothing, 0.88)
        target_levels = [min(1.0, level * sensitivity) for level in levels]
        self.display_levels = target_levels
        state["smoothed_levels"] = [
            old + (target - old) * (1.0 - smoothing)
            for old, target in zip(state["smoothed_levels"], target_levels)
        ]
        levels = state["smoothed_levels"]
        items = state["items"]
        particles = state["particles"]
        color = self.current_colors["visualizer"]
        if style in ("Equalizer bars", "Bouncing bars"):
            gap = 3
            bar_width = max(
                1,
                (width - gap * (VISUALIZER_BARS - 1)) / VISUALIZER_BARS,
            )
            clock = time.monotonic()
            for index, bar in enumerate(items):
                bar_height = max(2, levels[index] * (height - 12))
                if style == "Bouncing bars" and not self.reduced_motion_var.get():
                    bar_height *= 0.8 + 0.2 * (
                        0.5 + 0.5 * np.sin(clock * 5 + index * 0.48)
                    )
                x0 = index * (bar_width + gap)
                canvas.coords(
                    bar,
                    x0,
                    (height - bar_height) / 2,
                    x0 + bar_width,
                    (height + bar_height) / 2,
                )
                canvas.itemconfigure(bar, fill=color)
        elif style == "Circular spectrum":
            center_x = width / 2
            center_y = height / 2
            inner = min(width, height) * 0.2
            for index, item in enumerate(items):
                angle = 2 * np.pi * index / VISUALIZER_BARS - np.pi / 2
                outer = inner + levels[index] * min(width, height) * 0.34
                canvas.coords(
                    item,
                    center_x + inner * np.cos(angle),
                    center_y + inner * np.sin(angle),
                    center_x + outer * np.cos(angle),
                    center_y + outer * np.sin(angle),
                )
                canvas.itemconfigure(item, fill=color)
        elif style == "Radial spectrum":
            center_x = width / 2
            center_y = height / 2
            base = min(width, height) * 0.1
            scale = min(width, height) * 0.37
            points = []
            for index, level in enumerate(levels):
                angle = 2 * np.pi * index / VISUALIZER_BARS - np.pi / 2
                radius = base + level * scale
                points.extend(
                    (
                        center_x + radius * np.cos(angle),
                        center_y + radius * np.sin(angle),
                    )
                )
            canvas.coords(items[0], *points)
            canvas.itemconfigure(
                items[0],
                fill=color,
                outline=self.current_colors["highlight"],
            )
        elif style == "Waveform":
            points = []
            stride = max(1, waveform.size // max(2, width // 3))
            amplitude = min(1.0, sensitivity) * (height * 0.45)
            wave_samples = waveform[::stride]
            for index, sample in enumerate(wave_samples):
                points.extend(
                    (
                        index * width / max(1, wave_samples.size - 1),
                        height / 2 - float(sample) * amplitude,
                    )
                )
            canvas.coords(items[0], *points)
            canvas.itemconfigure(items[0], fill=color)
        elif style == "ASCII waveform":
            glyphs = " .:-=+*#%@"
            ascii_wave = "".join(
                glyphs[min(len(glyphs) - 1, int(level * (len(glyphs) - 1)))]
                for level in levels
            )
            canvas.coords(items[0], width / 2, height / 2)
            canvas.itemconfigure(items[0], text=ascii_wave, fill=color)
        elif style == "Particle visualizer":
            if not self.reduced_motion_var.get():
                dt = 1.0 / max(1, self.refresh_rate_var.get())
                for particle in particles:
                    particle["x"] += particle["vx"] * dt
                    particle["y"] += particle["vy"] * dt
                    if particle["x"] < 0 or particle["x"] > width:
                        particle["vx"] *= -1
                    if particle["y"] < 0 or particle["y"] > height:
                        particle["vy"] *= -1
            for particle in particles:
                level = levels[particle["band"]]
                radius = 1.5 + level * 5
                canvas.coords(
                    particle["item"],
                    particle["x"] - radius,
                    particle["y"] - radius,
                    particle["x"] + radius,
                    particle["y"] + radius,
                )
                canvas.itemconfigure(particle["item"], fill=color)
        for item in state["scanlines"]:
            coordinates = canvas.coords(item)
            canvas.coords(
                item,
                0,
                coordinates[1],
                width,
                coordinates[3],
            )
            canvas.itemconfigure(item, fill=self.current_colors["border"])

    def _animate(self):
        self._draw_bars()
        self._draw_lyric_background()
        rate = 15 if self.reduced_motion_var.get() else self.refresh_rate_var.get()
        self._animate_after_id = self.root.after(
            max(16, int(1000 / rate)),
            self._animate,
        )

    def _load_heart_source(self):
        image_path = self.resource_directory / "heart_background.png"
        return Image.open(image_path).convert("RGBA")

    def _draw_lyric_background(self):
        if (
            self._lyric_background_item is None
            or self.heart_source is None
        ):
            return

        width = self.lyric_canvas.winfo_width()
        height = self.lyric_canvas.winfo_height()
        if width <= 1 or height <= 1:
            return

        max_dimension = max(1, int(min(width, height) * 0.72))
        source_width, source_height = self.heart_source.size
        ratio = min(
            max_dimension / source_width,
            max_dimension / source_height,
        )
        base_size = (
            max(1, int(source_width * ratio)),
            max(1, int(source_height * ratio)),
        )
        if base_size != self._lyric_heart_frame_size:
            self._lyric_heart_frame_size = base_size
            self._lyric_heart_frames = tuple(
                self._make_lyric_heart_frame(base_size, index)
                for index in range(9)
            )

        with self.audio_lock:
            bpm = self.current_bpm
        frame_index = 4
        if bpm is not None and not self.reduced_motion_var.get():
            phase = (time.monotonic() * bpm / 60) % 1.0
            pulse = max(
                np.exp(-18 * phase),
                0.4 * np.exp(-((phase - 0.17) / 0.055) ** 2),
            )
            frame_index = round(pulse * 8)

        self.lyric_canvas.coords(
            self._lyric_background_item,
            width / 2,
            height / 2,
        )
        self.lyric_canvas.itemconfigure(
            self._lyric_background_item,
            image=self._lyric_heart_frames[frame_index],
        )
        self.lyric_canvas.tag_lower(self._lyric_background_item)
        self.lyric_canvas.tag_raise(self._lyric_text_item)

    def _make_lyric_heart_frame(self, base_size, frame_index):
        scale = 0.92 + frame_index * 0.02
        size = (
            max(1, round(base_size[0] * scale)),
            max(1, round(base_size[1] * scale)),
        )
        image = self.heart_source.resize(size, Image.Resampling.LANCZOS)
        alpha = image.getchannel("A")
        image.putalpha(alpha.point(lambda value: value // 2))
        return ImageTk.PhotoImage(image, master=self.root)

    def close(self):
        self.preferences["window_geometry"] = self.root.geometry()
        if self._pending_settings_save is not None:
            self.root.after_cancel(self._pending_settings_save)
            self._pending_settings_save = None
        if not self._save_preferences():
            if not messagebox.askyesno(
                "Settings could not be saved",
                "Close BIG LYRICS without saving the latest settings?",
                parent=self.root,
            ):
                return
        for attribute in (
            "_animate_after_id",
            "_process_events_after_id",
            "_connect_after_id",
            "_welcome_notification_after_id",
            "_local_poll_after_id",
            "_playback_animation_after_id",
        ):
            after_id = getattr(self, attribute)
            if after_id is not None:
                self.root.after_cancel(after_id)
                setattr(self, attribute, None)
        self.stop_event.set()
        self._local_audio_active.clear()
        try:
            self.local_audio_player.close()
        except (OSError, RuntimeError, ValueError) as error:
            messagebox.showerror(
                "Could not stop local audio",
                str(error),
                parent=self.root,
            )
        if self._welcome_server is not None:
            if self._welcome_server_thread and self._welcome_server_thread.is_alive():
                _schedule_welcome_page_server_shutdown(self._welcome_server)
            else:
                self._welcome_server.server_close()
        self._destroy_visualizer_overlay()
        self.root.destroy()


def run_windowed_app():
    configure_windows_taskbar_identity()
    configure_tcl_tk_libraries()
    root = tk.Tk()
    WindowedLyricsApp(root)
    root.mainloop()
