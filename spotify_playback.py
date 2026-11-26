import base64
import hashlib
import importlib
import secrets
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlencode, urlsplit

import requests


AUTH_URL = "https://accounts.spotify.com/authorize"
TOKEN_URL = "https://accounts.spotify.com/api/token"
API_URL = "https://api.spotify.com/v1"
REDIRECT_URI = "http://127.0.0.1:8888/callback"
SCOPES = "user-read-playback-state user-read-currently-playing"
KEYRING_SERVICE = "BIG LYRICS Spotify"


class SpotifyError(Exception):
    def __init__(self, message, status_code=None, retry_after=None):
        super().__init__(message)
        self.status_code = status_code
        self.retry_after = retry_after


class SpotifyWebAPI:
    def __init__(self, client_id, session=None):
        if not client_id:
            raise SpotifyError("A Spotify client ID is required.")

        self.client_id = client_id.strip()
        self.session = session or requests.Session()
        self.access_token = None
        self.refresh_token = None
        self.token_expires_at = 0
        self.keyring = None
        self.persistent_tokens = False
        self.token_storage_warning = None
        self._load_keyring()

    def _load_keyring(self):
        try:
            keyring = importlib.import_module("keyring")
        except ImportError:
            return

        try:
            backend = keyring.get_keyring()
            if backend and backend.priority > 0:
                self.keyring = keyring
                self.persistent_tokens = True
        except (
            keyring.errors.KeyringError,
            OSError,
            RuntimeError,
            ValueError,
        ):
            self.keyring = None
            self.token_storage_warning = (
                "The system keychain is unavailable; the Spotify refresh token "
                "will not be saved."
            )

    def _load_refresh_token(self):
        if self.keyring is None:
            return None
        try:
            return self.keyring.get_password(KEYRING_SERVICE, self.client_id)
        except (self.keyring.errors.KeyringError, OSError, RuntimeError):
            self.persistent_tokens = False
            self.token_storage_warning = (
                "Could not read the Spotify refresh token from the system keychain; "
                "sign in again for this session."
            )
            return None

    def _save_refresh_token(self):
        if self.keyring is None or not self.refresh_token:
            return
        try:
            self.keyring.set_password(
                KEYRING_SERVICE, self.client_id, self.refresh_token
            )
        except (self.keyring.errors.KeyringError, OSError, RuntimeError):
            self.persistent_tokens = False
            self.token_storage_warning = (
                "Spotify authorized, but its refresh token could not be saved "
                "to the system keychain. Sign in again next launch."
            )

    def _delete_refresh_token(self):
        if self.keyring is None:
            return
        try:
            self.keyring.delete_password(KEYRING_SERVICE, self.client_id)
        except self.keyring.errors.PasswordDeleteError:
            pass
        except (self.keyring.errors.KeyringError, OSError, RuntimeError):
            self.persistent_tokens = False
            self.token_storage_warning = (
                "Could not remove the expired token from the system keychain; "
                "it will not be reused."
            )

    @staticmethod
    def _json(response):
        try:
            payload = response.json()
        except (ValueError, AttributeError) as error:
            raise SpotifyError(
                "Spotify returned an unexpected response."
            ) from error
        if not isinstance(payload, dict):
            raise SpotifyError("Spotify returned an unexpected response.")
        return payload

    def _token_request(self, data):
        try:
            response = self.session.post(TOKEN_URL, data=data, timeout=15)
        except requests.RequestException as error:
            raise SpotifyError(
                "Could not reach Spotify authentication. Check your connection."
            ) from error

        payload = self._json(response)
        if response.status_code >= 400:
            message = payload.get("error_description") or payload.get("error")
            raise SpotifyError(
                "Spotify authentication failed: {}".format(
                    message or "HTTP {}".format(response.status_code)
                ),
                status_code=response.status_code,
            )
        return payload

    def connect(self):
        self.refresh_token = self._load_refresh_token()
        if self.refresh_token:
            try:
                self._refresh_access_token()
                return
            except SpotifyError as error:
                if error.status_code != 400:
                    raise
                self._delete_refresh_token()
                self.refresh_token = None

        self._authorize()

    def _authorize(self):
        verifier = secrets.token_urlsafe(64)[:96]
        challenge = base64.urlsafe_b64encode(
            hashlib.sha256(verifier.encode("ascii")).digest()
        ).decode("ascii").rstrip("=")
        state = secrets.token_urlsafe(24)
        params = {
            "client_id": self.client_id,
            "response_type": "code",
            "redirect_uri": REDIRECT_URI,
            "scope": SCOPES,
            "state": state,
            "code_challenge_method": "S256",
            "code_challenge": challenge,
        }

        class CallbackHandler(BaseHTTPRequestHandler):
            def do_GET(handler):
                parsed = urlsplit(handler.path)
                values = parse_qs(parsed.query)
                if parsed.path != "/callback":
                    handler.send_error(404)
                    return

                handler.server.oauth_result = values
                body = (
                    b"Spotify authorization received. You can close this tab "
                    b"and return to BIG LYRICS."
                )
                handler.send_response(200)
                handler.send_header("Content-Type", "text/plain; charset=utf-8")
                handler.send_header("Content-Length", str(len(body)))
                handler.end_headers()
                handler.wfile.write(body)

            def log_message(self, _format, *_args):
                return

        try:
            server = HTTPServer(("127.0.0.1", 8888), CallbackHandler)
        except OSError as error:
            raise SpotifyError(
                "Could not start the local Spotify sign-in callback on "
                "127.0.0.1:8888. Close another app using that port and retry."
            ) from error

        server.timeout = 120
        server.oauth_result = None
        try:
            if not webbrowser.open("{}?{}".format(AUTH_URL, urlencode(params))):
                raise SpotifyError(
                    "Could not open a browser for Spotify sign-in. "
                    "Check your default browser and retry."
                )
            server.handle_request()
            result = server.oauth_result
        finally:
            server.server_close()

        if not result:
            raise SpotifyError("Spotify sign-in timed out.")
        if result.get("state", [None])[0] != state:
            raise SpotifyError("Spotify sign-in state did not match; authorization cancelled.")
        if result.get("error"):
            raise SpotifyError(
                "Spotify authorization was not granted: {}".format(
                    result["error"][0]
                )
            )
        code = result.get("code", [None])[0]
        if not code:
            raise SpotifyError("Spotify did not return an authorization code.")

        token = self._token_request(
            {
                "client_id": self.client_id,
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": REDIRECT_URI,
                "code_verifier": verifier,
            }
        )
        self._set_token(token)

    def _set_token(self, payload):
        access_token = payload.get("access_token")
        if not access_token:
            raise SpotifyError("Spotify did not return an access token.")
        granted_scopes = set(payload.get("scope", "").split())
        required_scopes = set(SCOPES.split())
        if granted_scopes and not required_scopes.issubset(granted_scopes):
            raise SpotifyError(
                "Spotify did not grant playback-state permissions. "
                "Authorize BIG LYRICS again and approve both requested permissions."
            )

        self.access_token = access_token
        if payload.get("refresh_token"):
            self.refresh_token = payload["refresh_token"]
        self.token_expires_at = time.monotonic() + int(
            payload.get("expires_in", 3600)
        )
        self._save_refresh_token()

    def _refresh_access_token(self):
        if not self.refresh_token:
            raise SpotifyError("Spotify sign-in is required.")
        payload = self._token_request(
            {
                "client_id": self.client_id,
                "grant_type": "refresh_token",
                "refresh_token": self.refresh_token,
            }
        )
        self._set_token(payload)

    def _refresh_or_authorize(self):
        if not self.refresh_token:
            raise SpotifyError(
                "Spotify sign-in has expired. Restart BIG LYRICS to sign in again."
            )
        try:
            self._refresh_access_token()
        except SpotifyError as error:
            if error.status_code != 400:
                raise
            self._delete_refresh_token()
            self.refresh_token = None
            self.access_token = None
            self._authorize()

    def _ensure_access_token(self):
        if self.access_token and time.monotonic() < self.token_expires_at - 30:
            return
        if self.refresh_token:
            self._refresh_or_authorize()
            return
        raise SpotifyError("Spotify sign-in has expired. Restart BIG LYRICS to sign in.")

    def _api_get(self, path):
        self._ensure_access_token()
        try:
            response = self.session.get(
                API_URL + path,
                headers={"Authorization": "Bearer " + self.access_token},
                timeout=10,
            )
        except requests.RequestException as error:
            raise SpotifyError(
                "Spotify playback is temporarily unavailable. Check your connection."
            ) from error

        if response.status_code == 401 and self.refresh_token:
            self._refresh_or_authorize()
            try:
                response = self.session.get(
                    API_URL + path,
                    headers={"Authorization": "Bearer " + self.access_token},
                    timeout=10,
                )
            except requests.RequestException as error:
                raise SpotifyError(
                    "Spotify playback is temporarily unavailable. Check your connection."
                ) from error

        if response.status_code >= 400:
            if response.status_code == 429:
                retry_after = response.headers.get("Retry-After")
                try:
                    retry_after = max(1.0, float(retry_after))
                except (TypeError, ValueError):
                    retry_after = 5.0
                raise SpotifyError(
                    "Spotify rate limit reached; pausing requests for {} seconds.".format(
                        int(retry_after)
                    ),
                    status_code=429,
                    retry_after=retry_after,
                )
            payload = self._json(response)
            if response.status_code == 401:
                raise SpotifyError(
                    "Spotify rejected the access token. Restart BIG LYRICS to sign in again.",
                    status_code=401,
                )
            if response.status_code == 403:
                raise SpotifyError(
                    "Spotify denied playback access. Confirm both playback read "
                    "permissions were granted and that your account is allowed "
                    "to use the developer app.",
                    status_code=403,
                )
            error = payload.get("error")
            message = error.get("message") if isinstance(error, dict) else None
            raise SpotifyError(
                "Spotify request failed: {}".format(
                    message or "HTTP {}".format(response.status_code)
                ),
                status_code=response.status_code,
            )
        return response

    def get_track(self, track_id):
        payload = self._json(self._api_get("/tracks/" + track_id))
        return payload

    def _playback_request(self):
        response = self._api_get("/me/player")
        if response.status_code == 204:
            return {
                "status": "stopped",
                "position_ms": None,
                "track": None,
                "device": None,
            }

        payload = self._json(response)
        item = payload.get("item")
        track = None
        if isinstance(item, dict):
            artists = item.get("artists") or []
            album_data = item.get("album")
            album = album_data.get("name", "") if isinstance(album_data, dict) else ""
            try:
                duration = float(item.get("duration_ms") or 0) / 1000
            except (TypeError, ValueError):
                duration = 0
            try:
                position_ms = int(payload.get("progress_ms"))
            except (TypeError, ValueError):
                position_ms = None
            track = {
                "id": item.get("id"),
                "name": item.get("name") or "Unknown title",
                "artist": ", ".join(
                    artist.get("name", "")
                    for artist in artists
                    if isinstance(artist, dict) and artist.get("name")
                ) or "Unknown artist",
                "album": album,
                "duration": duration,
                "type": item.get("type", "track"),
            }
        else:
            try:
                position_ms = int(payload.get("progress_ms"))
            except (TypeError, ValueError):
                position_ms = None
        device_data = payload.get("device")
        device = None
        if isinstance(device_data, dict):
            device = {
                "id": device_data.get("id"),
                "name": device_data.get("name") or "Unknown device",
                "type": device_data.get("type"),
            }
        return {
            "status": (
                "playing"
                if payload.get("is_playing")
                else "paused" if track else "stopped"
            ),
            "position_ms": position_ms,
            "track": track,
            "device": device,
        }

    def get_current_playback(self):
        return self._playback_request()


class PlaybackTimeline:
    def __init__(self, seek_threshold_ms=2500):
        self.seek_threshold_ms = seek_threshold_ms
        self.state = None
        self.anchor_position_ms = None
        self.anchor_time = None

    def position_ms(self, now=None):
        if self.anchor_position_ms is None:
            return None
        if self.state and self.state.get("status") == "playing":
            now = time.monotonic() if now is None else now
            return max(
                0,
                int(self.anchor_position_ms + (now - self.anchor_time) * 1000),
            )
        return self.anchor_position_ms

    def update(self, state, now=None):
        now = time.monotonic() if now is None else now
        events = []
        track = state.get("track")
        position = state.get("position_ms")
        if position is not None:
            position = max(0, int(position))
        previous = self.state

        if previous:
            old_track = previous.get("track") or {}
            new_track = track or {}
            old_identity = old_track.get("id") or (
                old_track.get("name"), old_track.get("artist")
            )
            new_identity = new_track.get("id") or (
                new_track.get("name"), new_track.get("artist")
            )
            if old_identity != new_identity:
                events.append("track_changed")

            if previous.get("status") == "paused" and state.get("status") == "playing":
                events.append("resumed")
            elif previous.get("status") == "playing" and state.get("status") == "paused":
                events.append("paused")

            old_device = previous.get("device") or {}
            new_device = state.get("device") or {}
            if (
                old_device.get("id") != new_device.get("id")
                or old_device.get("name") != new_device.get("name")
            ):
                if old_device or new_device:
                    events.append("device_changed")

            estimated = self.position_ms(now)
            if (
                estimated is not None
                and position is not None
                and old_identity == new_identity
                and abs(position - estimated) > self.seek_threshold_ms
            ):
                events.append("seeked")

        if state.get("status") == "stopped" or position is None:
            self.anchor_position_ms = None
            self.anchor_time = None
        else:
            self.anchor_position_ms = position
            self.anchor_time = now
        self.state = state
        return events
