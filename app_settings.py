import json
import os
import re
import tempfile
from pathlib import Path


THEME_COLOR_KEYS = (
    "background",
    "panel",
    "foreground",
    "muted",
    "accent",
    "highlight",
    "visualizer",
    "border",
)

DEFAULT_SETTINGS = {
    "theme": "Matrix Green",
    "font_family": "",
    "font_override": False,
    "font_size": "Medium",
    "visualizer_style": "Equalizer bars",
    "sensitivity": 1.0,
    "smoothing": 0.72,
    "refresh_rate": 30,
    "particle_count": 80,
    "reduced_motion": False,
    "scanlines": False,
    "visualizer_overlay": False,
    "visualizer_overlay_geometry": "520x180+100+100",
    "window_geometry": "1080x760",
    "soundfont_path": "",
}

_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
_GEOMETRY_RE = re.compile(r"^\d+x\d+(?:[+-]\d+){0,2}$")
_VISUALIZER_STYLES = {
    "Equalizer bars",
    "Circular spectrum",
    "Waveform",
    "Particle visualizer",
    "Bouncing bars",
    "ASCII waveform",
    "Radial spectrum",
}
_FONT_SIZES = {"Small", "Medium", "Large", "Extra large"}
_REFRESH_RATES = {15, 30, 45, 60}
_PARTICLE_COUNTS = {40, 80, 120, 200}


def settings_directory():
    if os.name == "nt":
        root = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    else:
        root = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return root / "BIG LYRICS"


def settings_path():
    return settings_directory() / "settings.json"


def custom_themes_path():
    return settings_directory() / "custom_themes.json"


def _read_json(path):
    try:
        with open(path, "r", encoding="utf-8") as file:
            return json.load(file)
    except FileNotFoundError:
        return None
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise ValueError("Could not read {}: {}".format(path, error)) from error


def _write_json_atomic(path, data):
    path = Path(path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handle, temporary_path = tempfile.mkstemp(
            prefix=path.stem + "_",
            suffix=".tmp",
            dir=str(path.parent),
        )
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as file:
                json.dump(data, file, indent=2, ensure_ascii=False)
                file.write("\n")
            os.replace(temporary_path, path)
        finally:
            try:
                os.unlink(temporary_path)
            except FileNotFoundError:
                pass
    except OSError as error:
        raise OSError("Could not save {}: {}".format(path, error)) from error


def _valid_setting(name, value):
    if name in ("theme", "font_family", "soundfont_path"):
        return isinstance(value, str)
    if name == "font_size":
        return value in _FONT_SIZES if isinstance(value, str) else False
    if name == "visualizer_style":
        return isinstance(value, str) and value in _VISUALIZER_STYLES
    if name == "sensitivity":
        return isinstance(value, (int, float)) and 0.1 <= value <= 4.0
    if name == "smoothing":
        return isinstance(value, (int, float)) and 0.0 <= value <= 0.95
    if name == "refresh_rate":
        return isinstance(value, int) and value in _REFRESH_RATES
    if name == "particle_count":
        return isinstance(value, int) and value in _PARTICLE_COUNTS
    if name in (
        "font_override",
        "reduced_motion",
        "scanlines",
        "visualizer_overlay",
    ):
        return isinstance(value, bool)
    if name in ("window_geometry", "visualizer_overlay_geometry"):
        return isinstance(value, str) and bool(_GEOMETRY_RE.fullmatch(value))
    return False


def load_settings(path=None):
    path = Path(path or settings_path())
    payload = _read_json(path)
    result = dict(DEFAULT_SETTINGS)
    if payload is None:
        return result
    if not isinstance(payload, dict):
        raise ValueError("Settings file must contain a JSON object.")

    if "always_on_top" in payload:
        legacy_always_on_top = payload["always_on_top"]
        if not isinstance(legacy_always_on_top, bool):
            raise ValueError(
                "Invalid value for legacy setting 'always_on_top' in {}.".format(
                    path
                )
            )
        if "visualizer_overlay" not in payload:
            result["visualizer_overlay"] = legacy_always_on_top

    for name, value in payload.items():
        if name == "always_on_top":
            continue
        if name not in DEFAULT_SETTINGS:
            continue
        if name == "visualizer_style" and value == "Heartbeat":
            result[name] = DEFAULT_SETTINGS[name]
            continue
        if not _valid_setting(name, value):
            raise ValueError(
                "Invalid value for setting {!r} in {}.".format(name, path)
            )
        result[name] = value
    return result


def save_settings(settings, path=None):
    path = Path(path or settings_path())
    payload = {}
    for name, value in settings.items():
        if name in DEFAULT_SETTINGS and _valid_setting(name, value):
            payload[name] = value
    _write_json_atomic(path, payload)


def validate_custom_theme(name, colors, builtin_names=()):
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > 40:
        raise ValueError("Theme names must contain 1 to 40 characters.")
    normalized_name = name.strip()
    if any(normalized_name.casefold() == item.casefold() for item in builtin_names):
        raise ValueError("A custom theme cannot use a built-in theme name.")
    if not isinstance(colors, dict):
        raise ValueError("Theme colors must be provided as a JSON object.")
    missing = [key for key in THEME_COLOR_KEYS if key not in colors]
    if missing:
        raise ValueError("Theme is missing colors: {}.".format(", ".join(missing)))
    validated = {}
    for key in THEME_COLOR_KEYS:
        value = colors[key]
        if not isinstance(value, str) or not _COLOR_RE.fullmatch(value):
            raise ValueError(
                "Theme color {!r} must be a #RRGGBB hex value.".format(key)
            )
        validated[key] = value.lower()
    for text_key in ("foreground", "muted"):
        for background_key in ("background", "panel"):
            if contrast_ratio(
                validated[text_key],
                validated[background_key],
            ) < 4.5:
                raise ValueError(
                    "{} must have at least 4.5:1 contrast against {}.".format(
                        text_key.replace("_", " ").title(),
                        background_key,
                    )
                )
    return normalized_name, validated


def _relative_luminance(color):
    channels = [int(color[index : index + 2], 16) / 255 for index in (1, 3, 5)]
    linear = [
        channel / 12.92
        if channel <= 0.04045
        else ((channel + 0.055) / 1.055) ** 2.4
        for channel in channels
    ]
    return (
        0.2126 * linear[0]
        + 0.7152 * linear[1]
        + 0.0722 * linear[2]
    )


def contrast_ratio(first, second):
    luminances = sorted(
        (_relative_luminance(first), _relative_luminance(second)),
        reverse=True,
    )
    return (luminances[0] + 0.05) / (luminances[1] + 0.05)


def contrasting_text_color(background):
    black_contrast = contrast_ratio("#000000", background)
    white_contrast = contrast_ratio("#ffffff", background)
    return "#000000" if black_contrast >= white_contrast else "#ffffff"


def load_custom_themes(path=None, builtin_names=()):
    path = Path(path or custom_themes_path())
    payload = _read_json(path)
    if payload is None:
        return {}
    if not isinstance(payload, dict) or payload.get("version") != 1:
        raise ValueError("Custom theme file has an unsupported format.")
    themes = payload.get("themes")
    if not isinstance(themes, list):
        raise ValueError("Custom theme file must contain a themes list.")

    result = {}
    seen_names = set()
    for item in themes:
        if not isinstance(item, dict):
            raise ValueError("Each custom theme must be a JSON object.")
        name, colors = validate_custom_theme(
            item.get("name"),
            item.get("colors"),
            builtin_names,
        )
        if name.casefold() in seen_names:
            raise ValueError("Custom theme names must be unique.")
        seen_names.add(name.casefold())
        result[name] = colors
    return result


def save_custom_themes(themes, path=None, builtin_names=()):
    validated = []
    seen_names = set()
    for name, colors in themes.items():
        name, colors = validate_custom_theme(name, colors, builtin_names)
        if name.casefold() in seen_names:
            raise ValueError("Custom theme names must be unique.")
        seen_names.add(name.casefold())
        validated.append({"name": name, "colors": colors})
    _write_json_atomic(
        Path(path or custom_themes_path()),
        {"version": 1, "themes": validated},
    )


def read_theme_export(path, builtin_names=()):
    payload = _read_json(path)
    if not isinstance(payload, dict) or payload.get("version") != 1:
        raise ValueError("Theme file has an unsupported format.")
    return validate_custom_theme(
        payload.get("name"),
        payload.get("colors"),
        builtin_names,
    )


def write_theme_export(name, colors, path, builtin_names=()):
    name, colors = validate_custom_theme(name, colors, builtin_names)
    _write_json_atomic(
        Path(path),
        {"version": 1, "name": name, "colors": colors},
    )
