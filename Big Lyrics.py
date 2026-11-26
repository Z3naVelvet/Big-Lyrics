import os
import sys
import re
import time
import textwrap
import unicodedata
import shutil
import importlib.util
import subprocess
from bisect import bisect_right

# ==========================================
# TERMINAL SETUP
# ==========================================

os.system("")

# ==========================================
# INSTALL REQUIRED PACKAGES
# ==========================================

required = {
    "requests": "requests",
    "proctap": "proc-tap==1.1.1",
    "psutil": "psutil>=6.0",
    "PIL": "Pillow>=10.0",
    "mido": "mido>=1.3.2",
    "mutagen": "mutagen>=1.47.0",
}

missing = [
    package
    for module, package in required.items()
    if importlib.util.find_spec(module) is None
]

if missing:
    print("Installing required packages...")
    subprocess.run(
        [sys.executable, "-m", "pip", "install", *missing],
        check=True
    )

# ==========================================
# IMPORTS
# ==========================================

import requests

from lyrics_provider import lookup_lyrics, read_lrc_file
from spotify_playback import PlaybackTimeline, SpotifyError, SpotifyWebAPI

# ==========================================
# SPOTIFY CONFIGURATION
# ==========================================

def create_spotify_client():
    client_id = os.environ.get("SPOTIFY_CLIENT_ID", "").strip()
    if not client_id:
        client_id = input("Spotify Client ID: ").strip()
    client = SpotifyWebAPI(client_id)
    client.connect()
    return client


sp = None

# ==========================================
# THEMES
# ==========================================

THEMES = {
    "1": {
        "name": "Matrix Green",
        "color": "\033[92m",
        "accent": "\033[32m"
    },
    "2": {
        "name": "Yuri Purple",
        "color": "\033[95m",
        "accent": "\033[35m"
    },
    "3": {
        "name": "Teto Red",
        "color": "\033[91m",
        "accent": "\033[31m"
    },
    "4": {
        "name": "Cyber Cyan",
        "color": "\033[96m",
        "accent": "\033[36m"
    },
    "5": {
        "name": "Monochrome",
        "color": "\033[97m",
        "accent": "\033[37m"
    }
}

RESET = "\033[0m"
DIM = "\033[2m"
BOLD = "\033[1m"

# ==========================================
# TERMINAL UTILITIES
# ==========================================

def clear_screen():
    global _last_display_lines
    _last_display_lines = None
    print("\033[2J\033[H", end="", flush=True)


def invalidate_display():
    global _last_display_lines
    _last_display_lines = None


_last_display_lines = None


def terminal_size():
    size = shutil.get_terminal_size((100, 30))
    return size.columns, size.lines


def center_text(text, width):
    return text.center(width)


# ==========================================
# TEXT TO ASCII
# ==========================================

def text_to_big(name):

    characters = []

    name = unicodedata.normalize("NFKC", name)

    for char in name.upper():

        if char == " ":
            characters.append(["    "] * 5)
            continue

        if char not in letters:
            return None

        characters.append(letters[char].splitlines())

    if not characters:
        return ""

    height = max(len(char) for char in characters)

    result = [""] * height

    for char in characters:

        top = (height - len(char)) // 2
        bottom = height - len(char) - top

        padded = (
            [""] * top
            + char
            + [""] * bottom
        )

        for i in range(height):
            result[i] += padded[i] + " "

    return "\n".join(result)


# ==========================================
# ASCII SCALING
# ==========================================

def scale_ascii(art, scale=1):

    if scale <= 1:
        return art

    result = []

    for line in art.splitlines():

        enlarged = "".join(
            char * scale for char in line
        )

        for _ in range(scale):
            result.append(enlarged)

    return "\n".join(result)


# ==========================================
# WRAPPED ASCII TEXT
# ==========================================

def make_ascii_lines(text, scale=1):

    columns, _ = terminal_size()

    max_chars = max(5, columns // (6 * scale))

    chunks = textwrap.wrap(
        text,
        width=max_chars,
        break_long_words=True,
        break_on_hyphens=False
    )

    result = []

    for chunk in chunks:

        art = text_to_big(chunk)

        if art:
            art = scale_ascii(art, scale)
            if result:
                result.append("")
            result.extend(art.splitlines())

    return result


# ==========================================
# CENTERED DISPLAY
# ==========================================

def display_ascii(
    text,
    theme,
    scale=1,
    subtitle=None
):

    columns, rows = terminal_size()

    art_lines = make_ascii_lines(text, scale)

    if not art_lines:
        art_lines = [text]

    if subtitle:
        art_lines.append("")
        art_lines.append(subtitle)

    art_height = len(art_lines)

    vertical_padding = max(
        0,
        (rows - art_height) // 2
    )

    color = theme["color"]
    frame = [""] * vertical_padding

    for line in art_lines:

        visible_width = len(line)

        padding = max(
            0,
            (columns - visible_width) // 2
        )

        frame.append(
            " " * padding
            + color
            + line
            + RESET
        )

    global _last_display_lines
    if _last_display_lines is None:
        output = "\033[2J\033[H" + "\n".join(frame) + "\n"
    else:
        changed_rows = []
        for index in range(max(len(_last_display_lines), len(frame))):
            line = frame[index] if index < len(frame) else ""
            if index >= len(_last_display_lines) or line != _last_display_lines[index]:
                changed_rows.append(
                    "\033[{};1H{}\033[K".format(index + 1, line)
                )
        output = "".join(changed_rows)
        if output:
            output += "\033[{};1H".format(len(frame) + 1)

    if output:
        sys.stdout.write(output)
        sys.stdout.flush()
    _last_display_lines = frame


# ==========================================
# INTRO SCREEN
# ==========================================

def intro_screen(info, theme):

    columns, rows = terminal_size()

    clear_screen()

    print("\n" * max(0, rows // 5))

    title = text_to_big("BIG LYRICS")

    if title:
        for line in title.splitlines():
            print(
                theme["color"]
                + line.center(columns)
                + RESET
            )

    print()

    print(
        BOLD + theme["accent"]
        + info["name"].center(columns)
        + RESET
    )

    print(
        DIM
        + f"By {info['artist']}".center(columns)
        + RESET
    )

    print()

    print(
        "SYNCHRONIZED LYRICS PLAYER".center(columns)
    )

    print()

    print(
        "Press ENTER when your song starts.".center(columns)
    )

    input()


# ==========================================
# CHARACTER CHECKER
# ==========================================

def find_missing_characters(lyrics):

    missing = set()

    for char in lyrics:

        if char.isspace():
            continue

        normalized = unicodedata.normalize(
            "NFKC", char
        ).upper()

        for c in normalized:

            if c not in letters:
                missing.add(c)

    if missing:

        print("\nUnsupported characters:")

        for char in sorted(missing):

            print(
                f"{repr(char)} - "
                f"Unicode: U+{ord(char):04X} - "
                f"{unicodedata.name(char, 'Unknown')}"
            )

    else:
        print("\nAll characters are supported!")

    return missing


# ==========================================
# SPOTIFY TRACK ID
# ==========================================

def get_spotify_id(url):

    match = re.search(
        r"(?:track/)?([a-zA-Z0-9]{22})",
        url
    )

    if not match:
        raise ValueError("Invalid Spotify URL or ID")

    return match.group(1)


# ==========================================
# TRACK INFORMATION
# ==========================================

def get_track_info(track_id):

    track = sp.get_track(track_id)

    return {
        "name": track["name"],
        "artist": track["artists"][0]["name"],
        "album": track["album"]["name"],
        "duration": round(
            track["duration_ms"] / 1000
        )
    }


# ==========================================
# GET LYRICS FROM LRCLIB
# ==========================================

def get_lyrics(info):

    response = requests.get(
        "https://lrclib.net/api/get",

        params={
            "track_name": info["name"],
            "artist_name": info["artist"],
            "album_name": info["album"],
            "duration": info["duration"]
        },

        headers={
            "User-Agent": "BigLyricsPlayer/2.0"
        },

        timeout=15
    )

    if response.status_code == 404:
        return None

    response.raise_for_status()

    data = response.json()

    return data.get("syncedLyrics")


# ==========================================
# PARSE TIMESTAMPS
# ==========================================

TIMESTAMP_RE = re.compile(
    r"\[(\d{1,3}):(\d{2}(?:\.\d{1,3})?)\]"
)


def parse_lyrics(lyrics):

    result = []

    for line in lyrics.splitlines():

        matches = list(TIMESTAMP_RE.finditer(line))

        if not matches:
            continue

        text = TIMESTAMP_RE.sub("", line).strip()

        if not text:
            continue

        for match in matches:

            minutes = int(match.group(1))
            seconds = float(match.group(2))

            timestamp = minutes * 60 + seconds

            result.append((timestamp, text))

    return sorted(result, key=lambda item: item[0])


# ==========================================
# KARAOKE PLAYBACK
# ==========================================

def play_lyrics(lyrics, info, theme, scale):

    start_time = time.monotonic()

    for index, (timestamp, line) in enumerate(lyrics):

        if index + 1 < len(lyrics):
            next_timestamp = lyrics[index + 1][0]
        else:
            next_timestamp = timestamp + 5

        remaining = timestamp - (
            time.monotonic() - start_time
        )

        if remaining > 0:
            time.sleep(remaining)

        display_ascii(
            line,
            theme,
            scale,
            subtitle=(
                f"{info['name']} - {info['artist']}"
            )
        )

        remaining = next_timestamp - (
            time.monotonic() - start_time
        )

        if remaining > 0:
            time.sleep(remaining)

    # ======================================
    # END SCREEN
    # ======================================

    columns, rows = terminal_size()

    clear_screen()

    print("\n" * max(0, rows // 3))

    ending = text_to_big("THE END")

    if ending:
        for line in ending.splitlines():
            print(
                theme["color"]
                + line.center(columns)
                + RESET
            )

    print()

    print(
        "Thanks for listening!".center(columns)
    )

    print()

    input("Press ENTER to exit...")


# ==========================================
# THEME SELECTION
# ==========================================

def select_theme():

    print("\nSELECT A THEME\n")

    for key, theme in THEMES.items():

        print(
            f"{key}. "
            + theme["color"]
            + theme["name"]
            + RESET
        )

    choice = input("\nTheme [1-5]: ").strip()

    return THEMES.get(choice, THEMES["1"])


# ==========================================
# SIZE SELECTION
# ==========================================

def select_size():

    print("\nSELECT ASCII SIZE\n")

    print("1. Small")
    print("2. Normal")
    print("3. Large")
    print("4. Gigantic")

    sizes = {
        "1": 1,
        "2": 2,
        "3": 3,
        "4": 4
    }

    choice = input("\nSize [1-4]: ").strip()

    return sizes.get(choice, 1)


# ==========================================
# SPOTIFY PLAYBACK INTERFACE
# ==========================================

def read_key():

    if os.name == "nt":
        import msvcrt

        if msvcrt.kbhit():
            return msvcrt.getwch().lower()
        return None

    import select

    try:
        ready, _, _ = select.select([sys.stdin], [], [], 0)
    except (OSError, ValueError):
        return None
    return sys.stdin.read(1).lower() if ready else None


def load_track_lyrics(info):

    result = lookup_lyrics(info)
    if not result:
        return None, None, "No synchronized or plain lyrics found."

    if result.get("synced"):
        parsed = parse_lyrics(result["synced"])
        if parsed:
            return "synced", parsed, "Synchronized lyrics loaded."

    plain = result.get("plain")
    if plain:
        lines = [line.strip() for line in plain.splitlines() if line.strip()]
        if lines:
            return "plain", lines, (
                "Only plain lyrics found. Press U to show them unsynchronized."
            )

    return None, None, "The lyric provider returned no usable lyrics."


def lyric_at_position(lyrics, timestamps, position_ms):

    index = bisect_right(timestamps, position_ms / 1000) - 1
    return lyrics[index][1] if index >= 0 else "..."


def run_spotify_session(client, theme, scale):

    timeline = PlaybackTimeline()
    poll_interval = 2.0
    next_poll = 0.0
    state = None
    info = None
    loaded_identity = None
    lyric_mode = None
    lyric_data = None
    lyric_timestamps = []
    plain_mode = False
    message = "Waiting for Spotify playback..."
    last_drawn = None
    last_event = ""

    print("\nSpotify connected. BIG LYRICS will follow the active Spotify player.")
    if client.token_storage_warning:
        print(client.token_storage_warning)
    elif not client.persistent_tokens:
        print(
            "Optional: install 'keyring' to securely save the Spotify refresh token. "
            "Without it, sign in again next launch."
        )
    print("Controls: R refresh lyrics | I import .lrc | U show plain lyrics | Q quit")

    while True:
        now = time.monotonic()
        if now >= next_poll:
            try:
                state = client.get_current_playback()
                events = timeline.update(state, now)
                next_poll = now + poll_interval
                if events:
                    last_event = ", ".join(events)

                track = state.get("track")
                if track:
                    identity = track.get("id") or (
                        track.get("name"), track.get("artist")
                    )
                    info = track
                    if identity != loaded_identity:
                        loaded_identity = identity
                        plain_mode = False
                        try:
                            lyric_mode, lyric_data, message = load_track_lyrics(info)
                            lyric_timestamps = (
                                [timestamp for timestamp, _line in lyric_data]
                                if lyric_mode == "synced" and lyric_data
                                else []
                            )
                        except requests.RequestException as error:
                            lyric_mode, lyric_data = None, None
                            lyric_timestamps = []
                            message = "Lyric lookup failed: {}".format(error)
                        except (ValueError, TypeError) as error:
                            lyric_mode, lyric_data = None, None
                            lyric_timestamps = []
                            message = "Lyric provider returned invalid data: {}".format(
                                error
                            )
                else:
                    message = "No Spotify playback is currently available."
            except SpotifyError as error:
                message = str(error)
                next_poll = now + max(
                    poll_interval, error.retry_after or poll_interval
                )

        position_ms = timeline.position_ms(now)
        if state and state.get("status") == "stopped":
            line = "Waiting for Spotify playback..."
        elif info and lyric_mode == "synced" and lyric_data and position_ms is not None:
            line = lyric_at_position(
                lyric_data, lyric_timestamps, position_ms
            )
        elif (
            info
            and lyric_mode == "plain"
            and plain_mode
            and lyric_data
            and position_ms is not None
        ):
            duration_ms = max(1, int(info.get("duration", 0) * 1000))
            line_index = min(
                len(lyric_data) - 1,
                int(position_ms / duration_ms * len(lyric_data)),
            )
            line = lyric_data[line_index]
        elif info and lyric_mode == "plain":
            line = "Plain lyrics available (press U)"
        elif info:
            line = "No lyrics found (press I to import .lrc)"
        else:
            line = "Waiting for Spotify..."

        status = state.get("status", "unknown") if state else "connecting"
        progress = ""
        if position_ms is not None and info:
            duration_ms = int(info.get("duration", 0) * 1000)
            progress = "{:02d}:{:02d}/{:02d}:{:02d}".format(
                position_ms // 60000,
                (position_ms // 1000) % 60,
                duration_ms // 60000,
                (duration_ms // 1000) % 60,
            )
        device = (state.get("device") or {}).get("name", "no active device") if state else ""
        subtitle = "Spotify {} | {} | {}".format(status.upper(), progress, device)
        if info:
            subtitle = "{} - {} | {}".format(
                info.get("name", "Unknown title"),
                info.get("artist", "Unknown artist"),
                subtitle,
            )
        mode_label = (
            "SYNCED"
            if lyric_mode == "synced"
            else "UNSYNCED"
            if plain_mode
            else "NO LYRICS"
        )
        subtitle += " | {} | R refresh, I import, U plain, Q quit".format(
            mode_label
        )
        if last_event:
            subtitle += " | {}".format(last_event)
        draw_key = (line, subtitle, message)
        if draw_key != last_drawn:
            display_ascii(
                line,
                theme,
                scale,
                subtitle=subtitle + " | " + message,
            )
            last_drawn = draw_key

        key = read_key()
        if key == "q":
            return
        if key == "r" and info:
            try:
                lyric_mode, lyric_data, message = load_track_lyrics(info)
                lyric_timestamps = (
                    [timestamp for timestamp, _line in lyric_data]
                    if lyric_mode == "synced" and lyric_data
                    else []
                )
                plain_mode = False
            except requests.RequestException as error:
                message = "Lyric refresh failed: {}".format(error)
        elif key == "u" and lyric_mode == "plain":
            plain_mode = True
            message = "Showing plain lyrics against Spotify position (unsynchronized)."
        elif key == "i":
            path = input("\nPath to an .lrc file (blank cancels): ").strip().strip('"')
            if path:
                try:
                    imported = read_lrc_file(path)
                    if not imported:
                        message = "That .lrc file contains no usable timestamped lines."
                    else:
                        lyric_mode = "synced"
                        lyric_data = imported
                        lyric_timestamps = [
                            timestamp for timestamp, _line in imported
                        ]
                        plain_mode = False
                        message = "Imported synchronized lyrics: {}".format(path)
                except (OSError, UnicodeError) as error:
                    message = "Could not import .lrc file: {}".format(error)
            last_drawn = None
            invalidate_display()
        time.sleep(0.1)


def run_manual_mode():

    global sp

    sp = create_spotify_client()
    url = input("\nSpotify URL or track ID: ")
    track_id = get_spotify_id(url)
    print("\nGetting track information...")
    info = get_track_info(track_id)
    print("\nSong: {}".format(info["name"]))
    print("Artist: {}".format(info["artist"]))

    print("\nSearching for synchronized and plain lyrics...")
    try:
        kind, lyrics, message = load_track_lyrics(info)
    except requests.RequestException as error:
        print("\nLyrics API error:", error)
        kind, lyrics, message = None, None, "Lyrics could not be retrieved."

    if not lyrics:
        print("\n" + message)
        choice = input("Import an .lrc file? [y/N]: ").strip().lower()
        if choice != "y":
            return
        path = input("Path to .lrc file: ").strip().strip('"')
        try:
            lyrics = read_lrc_file(path)
        except (OSError, UnicodeError) as error:
            print("\nCould not import .lrc file:", error)
            return
        if not lyrics:
            print("\nThat .lrc file contains no usable timestamped lines.")
            return
        kind = "synced"

    if kind == "plain":
        print("\nOnly unsynchronized lyrics are available.")
        if input("Show them with the legacy timer? [Y/n]: ").strip().lower() == "n":
            return
        lyrics = [(index * 3, line) for index, line in enumerate(lyrics)]

    all_lyrics = " ".join(entry[1] for entry in lyrics)
    if find_missing_characters(all_lyrics):
        print("\nSome characters are unsupported and may not display.")
    print("\nFound {} lyric lines!".format(len(lyrics)))
    theme = select_theme()
    scale = select_size()
    print("\nReady!")
    input("Press ENTER to continue...")
    intro_screen(info, theme)
    play_lyrics(lyrics, info, theme, scale)


# ==========================================
# MAIN
# ==========================================

def main():
    from windowed_app import run_windowed_app

    run_windowed_app()


# ==========================================
# START
# ==========================================

if __name__ == "__main__":
    main()
