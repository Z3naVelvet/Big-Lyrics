# BIG LYRICS

BIG LYRICS is a windowed lyrics player that follows active Spotify playback,
displays synchronized lyrics, plays local audio files, and visualizes audio.

## Spotify setup

1. Create an app in the [Spotify Developer Dashboard](https://developer.spotify.com/dashboard).
2. Add this exact redirect URI to the app settings:
   `http://127.0.0.1:8888/callback`
3. Set `SPOTIFY_CLIENT_ID` in the environment, or enter the Client ID when
   prompted. Do not enter or store a client secret; BIG LYRICS uses Spotify's
   Authorization Code with PKCE flow.
4. Start BIG LYRICS and press **Connect**. Approve
   `user-read-playback-state` and `user-read-currently-playing` in the browser.
   The callback listens only on the local loopback interface.

Install dependencies from this folder with
`python -m pip install -r requirements.txt`. The app also installs missing
required Python packages when started.

The app uses Spotify's documented `GET /v1/me/player` endpoint, polling playback
state every two seconds and interpolating the reported position locally between
polls. Spotify's account playback state—not a BIG LYRICS timer—is the source of
truth for synchronized mode. Pauses, resumes, track changes, seeks, and reported
device changes reset or update that position. No playback-control permission is
requested. Local MP3/WAV and MIDI playback are separate from Spotify playback.

When the optional `keyring` Python package has a working system keychain backend,
the Spotify refresh token is stored there. Install it with
`python -m pip install keyring`. Without a working keychain, the token stays in
memory only and Spotify sign-in is required again on the next launch. The
client ID is not a secret.

Spotify's Web API reflects the active Spotify account/Connect player; it does
not inspect the desktop client's private process or guarantee that playback is
on the local computer. Device name/type are exposed when Spotify returns them.
A `204` response means no active playback is currently available. Development
mode apps currently require a Premium app-owner account and allow up to five
authorized users; other account, app-quota, endpoint, or permission restrictions
can still cause Spotify to return an error. BIG LYRICS displays those errors and
continues polling.

## Lyrics and controls

Lyrics are fetched independently from Spotify through LRCLIB. The app tries
timestamped lyrics first, then plain lyrics, and verifies artist, title, and
duration before accepting a candidate. Spotify track IDs are retained for
playback-change detection but LRCLIB lookup is based on track metadata; the
Spotify Web API does not provide lyrics. If only plain lyrics are available,
choose **Show plain lyrics** to display them in an explicitly unsynchronized
mode, positioned approximately using Spotify's current track progress.

The current LRCLIB API does not look up tracks by Spotify ID, so lyric matching
uses exact normalized artist/title and duration (within two seconds); album is
used to prefer among otherwise matching results. LRCLIB asks clients to identify
themselves in `User-Agent`. BIG LYRICS sends its name/version; optionally set
`BIG_LYRICS_CONTACT` to a public project URL or contact email to include it.
LRCLIB `429`/`503` responses are respected through their `Retry-After` delay.

While the window is open:

- **Refresh lyrics** reloads lyrics for the current track.
- **Import .lrc** loads a local timestamped lyrics file.
- **Show plain lyrics** displays available plain lyrics approximately against
  Spotify progress.
- Enter a Spotify track URL or ID and choose **Load track** to use the manual
  timer mode. **Follow Spotify** returns to the active player.
- Change **Theme**, **Size**, or **Font** at any time. Theme changes also update
  the displayed lyric text color; the font list is read from fonts installed on
  the current system.
- Choose any of the built-in themes, including Gothic / Yuri, Cyberpunk,
  Vaporwave, Retro Terminal, OLED Dark, Pastel / Kawaii, Horror Mode, and
  Vintage.
- Use **Theme editor** to preview and save custom palettes. **Import theme** and
  **Export theme** use validated JSON; built-in themes cannot be overwritten.
- Choose Equalizer bars, Circular spectrum, Waveform, Particle visualizer,
  Bouncing bars, ASCII waveform, or Radial spectrum. The bundled heart image
  remains behind the lyrics at 50% transparency and pulses to the estimated
  tempo, independently of the selected theme. The track panel shows estimated
  BPM from the active captured audio source; it follows tempo changes in the
  output and is not provided by Spotify metadata.
  Sensitivity, smoothing, refresh rate, particle count, reduced motion, and CRT
  scanlines are adjustable.
- **Visualizer overlay** opens a separate, resizable, always-on-top window
  containing only the visualizer. Its size and position are remembered; close
  it with the window's close button or turn off the setting.
- **Local collection** supports MP3, WAV, MID, and MIDI files. **Add files**
  copies selected files into `%APPDATA%\BIG LYRICS\collections\audio` and
  saves the collection index. Selecting a file reveals animated **Play**,
  **Pause**/**Resume**, **Stop**, and a seek slider with elapsed/total time;
  the animation follows the **Reduced motion** setting. BPM estimates from
  local playback are shown and saved with that collection entry.
  The visualizer captures the BIG LYRICS process while local playback is active
  and returns to Spotify process capture when local playback stops.
- **Download link** accepts direct HTTPS links ending in a supported audio
  extension, with a 250 MB limit. Only download files you have permission to
  use and links whose source explicitly permits downloading. YouTube and
  SoundCloud pages are not supported; BIG LYRICS does not extract or convert
  audio from streaming pages.
- SoundFonts loaded through **MIDI SoundFont** are copied into
  `%APPDATA%\BIG LYRICS\SoundFonts` and remembered for future runs. The selector
  can choose one saved SoundFont, load another, or use **No SoundFont**.
- MIDI with a selected `.sf2` SoundFont requires both the `pyfluidsynth` Python
  package and a native FluidSynth runtime DLL. On Windows, BIG LYRICS checks
  `%APPDATA%\BIG LYRICS\FluidSynth\bin` and adds it to the DLL search path.
  With **No SoundFont**, MIDI uses the Windows system synthesizer instead. If
  FluidSynth is unavailable, selecting a SoundFont shows a warning; playback
  falls back to the Windows synthesizer and reports that the SoundFont was not
  used.
- Selecting a different SoundFont while MIDI is playing keeps its current
  position, whether switching between SoundFonts or between FluidSynth and the
  Windows synthesizer. Switching to **No SoundFont** uses the active player's
  elapsed position and does not require the optional Mido timeline to be
  available. FluidSynth output uses a higher default synth gain; the Windows
  system MIDI volume is raised where the MIDI driver supports MCI volume.
- The local seek slider supports both dragging and click-to-seek. MP3 seeking
  falls back to restarting the stream at the requested timestamp on SDL_mixer
  builds that reject direct position changes.
- On startup, a Windows notification provides a button that opens the local
  `welcome.html` page (styled by `welcome.css`) in the default browser, and
  another to visit
  [the BIG LYRICS GitHub profile](https://github.com/Z3naVelvet). A second
  notification appears when a local song has loaded and started playing. The
  app window, mini visualizer window, and notifications use
  `Big_lyrics_icon.ico`.
- The local welcome page server remains available for five minutes after the
  app window closes so the startup notification can still open the page.

The visualizer captures only the active audio source's process audio (Spotify
desktop or BIG LYRICS local playback); it does not capture other PC audio,
record, or save audio. Keep the Spotify desktop app running to visualize Spotify
playback. Spotify Connect playback on a different device, or Spotify in a
browser, will not produce a waveform here. If process-specific capture is
unavailable, the app reports the problem in the window. On Windows, this uses
`proc-tap` WASAPI process-loopback capture.

Theme, font, visualizer, and window settings are saved under the user's
application configuration directory (`%APPDATA%\BIG LYRICS` on Windows).
Custom themes are stored separately from built-in themes. Imported custom
themes must use readable foreground and secondary-text contrast.

## Run and test

Run `python "Big Lyrics.py"` from this folder.

## Build a standalone Windows executable

Install the app dependencies and PyInstaller, then run:

```powershell
python -m pip install -r requirements.txt
python -m pip install pyinstaller
python -m PyInstaller --noconfirm --clean --onefile --windowed --name "BIG LYRICS" --icon "Big_lyrics_icon.ico" --add-data "Big_lyrics_icon.ico;." --add-data "heart_background.png;." --add-data "welcome.html;." --add-data "welcome.css;." --hidden-import=proctap.backends.windows --hidden-import=proctap._native --hidden-import=fluidsynth --hidden-import=winotify --exclude-module=torch --exclude-module=onnxruntime --exclude-module=matplotlib --exclude-module=networkx --exclude-module=sympy "Big Lyrics.py"
```

The one-file build is written to `dist\BIG LYRICS.exe`. It embeds the app,
Python dependencies, window/notification icon, heart image, and welcome page.
Settings and local collections remain in `%APPDATA%\BIG LYRICS`. MIDI playback
with a selected SoundFont requires the native FluidSynth runtime DLL on the
target computer; MIDI without a SoundFont uses the Windows system synthesizer.

Run the tests with:

```powershell
python -m unittest discover -s tests -v
```

The audio playback tests use mocked output backends; testing FluidSynth MIDI
requires the native runtime DLL in addition to the Python package.

Official references: [Spotify PKCE](https://developer.spotify.com/documentation/web-api/tutorials/code-pkce-flow),
[playback state](https://developer.spotify.com/documentation/web-api/reference/get-information-about-the-users-current-playback),
[scopes](https://developer.spotify.com/documentation/web-api/concepts/scopes),
[quota modes](https://developer.spotify.com/documentation/web-api/concepts/quota-modes),
and [LRCLIB API docs](https://lrclib.net/docs).
