import json
import os
import shutil
import tempfile
import uuid
from pathlib import Path
from urllib.parse import urlsplit

import requests

from app_settings import settings_directory


AUDIO_EXTENSIONS = {".mp3", ".wav", ".mid", ".midi"}
MAX_DOWNLOAD_BYTES = 250 * 1024 * 1024
BLOCKED_DOWNLOAD_HOSTS = {"youtube.com", "youtu.be", "soundcloud.com"}


def _blocked_host(hostname):
    hostname = (hostname or "").lower().rstrip(".")
    return any(
        hostname == blocked or hostname.endswith("." + blocked)
        for blocked in BLOCKED_DOWNLOAD_HOSTS
    )


class AudioLibrary:
    def __init__(self, directory=None):
        self.directory = Path(directory or settings_directory() / "collections")
        self.audio_directory = self.directory / "audio"
        self.index_path = self.directory / "collection.json"
        self.tracks = self._load()

    def _load(self):
        try:
            with self.index_path.open("r", encoding="utf-8") as file:
                payload = json.load(file)
        except FileNotFoundError:
            return []
        except (OSError, UnicodeError, json.JSONDecodeError) as error:
            raise ValueError(
                "Could not read audio collection {}: {}".format(
                    self.index_path, error
                )
            ) from error

        if not isinstance(payload, dict) or payload.get("version") != 1:
            raise ValueError("The saved audio collection has an unsupported format.")

        records = payload.get("tracks")
        if not isinstance(records, list):
            raise ValueError("The saved audio collection must contain a tracks list.")

        result = []
        root = self.audio_directory.resolve()
        for record in records:
            if not isinstance(record, dict):
                raise ValueError("Each saved audio track must be an object.")
            track_id = record.get("id")
            title = record.get("title")
            relative_path = record.get("path")
            bpm = record.get("bpm")
            if (
                not isinstance(track_id, str)
                or not isinstance(title, str)
                or not isinstance(relative_path, str)
                or (
                    bpm is not None
                    and (
                        isinstance(bpm, bool)
                        or not isinstance(bpm, int)
                        or not 1 <= bpm <= 300
                    )
                )
            ):
                raise ValueError("A saved audio track contains invalid fields.")
            path = (self.directory / relative_path).resolve()
            if (
                os.path.commonpath((str(root), str(path))) != str(root)
                or path.suffix.lower() not in AUDIO_EXTENSIONS
            ):
                raise ValueError("A saved audio track points outside the collection.")
            result.append(
                {
                    "id": track_id,
                    "title": title,
                    "path": str(path),
                    "format": path.suffix.lower().lstrip("."),
                    "bpm": bpm,
                }
            )
        return result

    def _save(self):
        self.directory.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": 1,
            "tracks": [
                {
                    "id": track["id"],
                    "title": track["title"],
                    "path": os.path.relpath(track["path"], self.directory),
                    "bpm": track.get("bpm"),
                }
                for track in self.tracks
            ],
        }
        handle, temporary_path = tempfile.mkstemp(
            prefix="collection_",
            suffix=".tmp",
            dir=str(self.directory),
        )
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as file:
                json.dump(payload, file, indent=2, ensure_ascii=False)
                file.write("\n")
            os.replace(temporary_path, self.index_path)
        finally:
            try:
                os.unlink(temporary_path)
            except FileNotFoundError:
                pass

    def _register_file(self, path, title):
        track = {
            "id": uuid.uuid4().hex,
            "title": title,
            "path": str(path.resolve()),
            "format": path.suffix.lower().lstrip("."),
            "bpm": None,
        }
        self.tracks.append(track)
        try:
            self._save()
        except OSError:
            self.tracks.pop()
            raise
        return track

    def import_file(self, source_path):
        source = Path(source_path)
        extension = source.suffix.lower()
        if extension not in AUDIO_EXTENSIONS:
            raise ValueError("Choose an MP3, WAV, MIDI, or MID file.")
        if not source.is_file():
            raise OSError("The selected audio file does not exist.")

        self.audio_directory.mkdir(parents=True, exist_ok=True)
        destination = self.audio_directory / (
            uuid.uuid4().hex + extension
        )
        shutil.copy2(str(source), str(destination))
        try:
            return self._register_file(destination, source.stem)
        except OSError:
            destination.unlink(missing_ok=True)
            raise

    def download_file(self, url):
        parsed = urlsplit(url.strip())
        if parsed.scheme != "https" or not parsed.hostname:
            raise ValueError("Use a direct HTTPS link to an audio file.")
        if parsed.username or parsed.password:
            raise ValueError("Do not include account credentials in the audio URL.")
        if _blocked_host(parsed.hostname):
            raise ValueError(
                "YouTube and SoundCloud links are not supported. "
                "Use a direct download link from a source that permits it."
            )
        extension = Path(parsed.path).suffix.lower()
        if extension not in AUDIO_EXTENSIONS:
            raise ValueError(
                "The direct link must end in .mp3, .wav, .mid, or .midi."
            )

        self.audio_directory.mkdir(parents=True, exist_ok=True)
        destination = self.audio_directory / (
            uuid.uuid4().hex + extension
        )
        handle, temporary_path = tempfile.mkstemp(
            prefix="download_",
            suffix=extension,
            dir=str(self.audio_directory),
        )
        os.close(handle)
        try:
            with requests.get(
                url,
                stream=True,
                timeout=(10, 30),
                allow_redirects=True,
            ) as response:
                final_url = urlsplit(response.url)
                if (
                    final_url.scheme != "https"
                    or not final_url.hostname
                    or _blocked_host(final_url.hostname)
                ):
                    raise ValueError(
                        "The download redirected to an unsupported destination."
                    )
                response.raise_for_status()
                content_type = response.headers.get("Content-Type", "").split(
                    ";", 1
                )[0].strip().lower()
                if content_type and not (
                    content_type.startswith("audio/")
                    or content_type == "application/octet-stream"
                    or content_type == "application/x-midi"
                ):
                    raise ValueError(
                        "The direct link did not return an audio file."
                    )
                content_length = response.headers.get("Content-Length")
                if content_length and int(content_length) > MAX_DOWNLOAD_BYTES:
                    raise ValueError("The audio file exceeds the 250 MB limit.")
                downloaded = 0
                with open(temporary_path, "wb") as file:
                    for chunk in response.iter_content(chunk_size=64 * 1024):
                        if not chunk:
                            continue
                        downloaded += len(chunk)
                        if downloaded > MAX_DOWNLOAD_BYTES:
                            raise ValueError("The audio file exceeds the 250 MB limit.")
                        file.write(chunk)
            if downloaded == 0:
                raise ValueError("The download was empty.")
            os.replace(temporary_path, destination)
            title = Path(parsed.path).stem or "Downloaded audio"
            try:
                return self._register_file(destination, title)
            except OSError:
                destination.unlink(missing_ok=True)
                raise
        finally:
            try:
                os.unlink(temporary_path)
            except FileNotFoundError:
                pass

    def save_bpm(self, track_id, bpm):
        if (
            isinstance(bpm, bool)
            or not isinstance(bpm, int)
            or not 1 <= bpm <= 300
        ):
            raise ValueError("The estimated BPM must be between 1 and 300.")
        for track in self.tracks:
            if track["id"] == track_id:
                track["bpm"] = int(bpm)
                self._save()
                return
        raise KeyError("The audio track is no longer in the collection.")
