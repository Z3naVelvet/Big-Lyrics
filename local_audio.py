import os
import threading
import time
from bisect import bisect_right
from pathlib import Path


class _MidiTimeline:
    def __init__(self, track_path):
        import mido

        midi_file = mido.MidiFile(track_path)
        division = midi_file.ticks_per_beat
        self._ticks_per_beat = division
        self._smpte_ms_per_tick = None
        if division & 0x8000:
            frames_per_second = (
                -(division >> 8)
                if division < 0
                else 256 - (division >> 8)
            )
            ticks_per_frame = division & 0xFF
            if frames_per_second not in (24, 25, 29, 30):
                raise ValueError("This MIDI file has an invalid SMPTE frame rate.")
            if frames_per_second == 29:
                frames_per_second = 29.97
            if ticks_per_frame == 0:
                raise ValueError("This MIDI file has an invalid SMPTE time division.")
            self._smpte_ms_per_tick = (
                1000 / (frames_per_second * ticks_per_frame)
            )
            self._duration_ms = 0.0
            total_ticks = 0
            for message in mido.merge_tracks(midi_file.tracks):
                self._duration_ms += (
                    message.time * self._smpte_ms_per_tick
                )
                total_ticks += message.time
            self._total_ticks = total_ticks
            self.duration_ms = max(0, round(self._duration_ms))
            return

        if division <= 0:
            raise ValueError("This MIDI file uses an unsupported time division.")

        self._segments = [(0.0, 0, 500000)]
        self._segment_times = [0.0]
        self._duration_ms = 0.0
        tick = 0
        tempo = 500000
        for message in mido.merge_tracks(midi_file.tracks):
            elapsed_ms = message.time * tempo / (division * 1000)
            self._duration_ms += elapsed_ms
            tick += message.time
            if message.type == "set_tempo":
                tempo = message.tempo
                self._segments.append((self._duration_ms, tick, tempo))
                self._segment_times.append(self._duration_ms)
        self._total_ticks = tick
        self.duration_ms = max(0, round(self._duration_ms))

    def tick_at(self, position_ms):
        if self._smpte_ms_per_tick is not None:
            return max(
                0,
                min(
                    self._total_ticks,
                    round(position_ms / self._smpte_ms_per_tick),
                ),
            )
        index = bisect_right(self._segment_times, position_ms) - 1
        start_ms, start_tick, tempo = self._segments[index]
        ticks = start_tick + round(
            (position_ms - start_ms) * self._ticks_per_beat * 1000 / tempo
        )
        return max(0, min(self._total_ticks, ticks))


def _audio_duration_ms(track_path):
    from mutagen import File as MutagenFile, MutagenError

    try:
        audio = MutagenFile(track_path)
    except (MutagenError, OSError) as error:
        raise ValueError(
            "Could not read the file duration: {}".format(error)
        ) from error
    if audio is None or not hasattr(audio, "info"):
        return None
    duration = getattr(audio.info, "length", None)
    if duration is None or duration <= 0:
        return None
    return round(duration * 1000)


_FLUIDSYNTH_DLL_DIRECTORY_HANDLES = []
_FLUIDSYNTH_DLL_DIRECTORIES = set()


def load_fluidsynth():
    if os.name == "nt":
        app_data = os.environ.get("APPDATA")
        if app_data:
            runtime_directory = (
                Path(app_data) / "BIG LYRICS" / "FluidSynth" / "bin"
            )
            library = runtime_directory / "libfluidsynth-3.dll"
            if library.is_file():
                directory = str(runtime_directory.resolve())
                normalized_directory = os.path.normcase(directory)
                if normalized_directory not in _FLUIDSYNTH_DLL_DIRECTORIES:
                    if hasattr(os, "add_dll_directory"):
                        _FLUIDSYNTH_DLL_DIRECTORY_HANDLES.append(
                            os.add_dll_directory(directory)
                        )
                    os.environ["PATH"] = (
                        directory + os.pathsep + os.environ.get("PATH", "")
                    )
                    _FLUIDSYNTH_DLL_DIRECTORIES.add(normalized_directory)

    import fluidsynth

    return fluidsynth


class _WindowsMidiPlayer:
    def __init__(self, track_path):
        if os.name != "nt":
            raise RuntimeError(
                "MIDI playback without a SoundFont is only available on Windows."
            )

        import ctypes

        try:
            self._winmm = ctypes.WinDLL("winmm")
        except OSError as error:
            raise RuntimeError(
                "Windows MIDI playback is unavailable on this computer."
            ) from error

        self._ctypes = ctypes
        self._send_string = self._winmm.mciSendStringW
        self._send_string.argtypes = (
            ctypes.c_wchar_p,
            ctypes.POINTER(ctypes.c_wchar),
            ctypes.c_uint,
            ctypes.c_void_p,
        )
        self._send_string.restype = ctypes.c_uint
        self._get_error_string = self._winmm.mciGetErrorStringW
        self._get_error_string.argtypes = (
            ctypes.c_uint,
            ctypes.POINTER(ctypes.c_wchar),
            ctypes.c_uint,
        )
        self._get_error_string.restype = ctypes.c_int
        self._alias = "biglyrics_midi_{:x}".format(id(self))
        self._is_open = False
        self._position_at_start_ms = 0
        self._paused_position_ms = None
        self._started_at = None

        path = str(Path(track_path).resolve())
        self._send_command(
            'open "{}" type sequencer alias {}'.format(path, self._alias)
        )
        self._is_open = True
        self._send_command(
            "set {} time format milliseconds".format(self._alias)
        )
        # MCI volume is 0..1000. Some Windows MIDI drivers do not expose this
        # control, so keep it best-effort rather than preventing playback.
        try:
            self._send_command(
                "setaudio {} volume to 1000".format(self._alias)
            )
        except RuntimeError:
            pass

    def _send_command(self, command, output=None):
        if output is None:
            error_code = self._send_string(command, None, 0, None)
        else:
            error_code = self._send_string(
                command,
                output,
                len(output),
                None,
            )
        if error_code:
            message = self._ctypes.create_unicode_buffer(256)
            if self._get_error_string(error_code, message, len(message)):
                details = message.value
            else:
                details = "MCI error {}".format(error_code)
            raise RuntimeError(
                "Windows MIDI playback failed: {}".format(details)
            )

    def play(self):
        self._position_at_start_ms = 0
        self._paused_position_ms = None
        self._started_at = time.monotonic()
        self._send_command("play {}".format(self._alias))

    def pause(self):
        if self._started_at is None:
            raise RuntimeError("MIDI playback is not currently running.")
        position_ms = self._current_position_ms()
        self._send_command("pause {}".format(self._alias))
        self._paused_position_ms = position_ms
        self._started_at = None

    def resume(self):
        if self._paused_position_ms is None:
            raise RuntimeError("MIDI playback is not paused.")
        position_ms = self._paused_position_ms
        self._send_command("stop {}".format(self._alias))
        self._position_at_start_ms = position_ms
        self._started_at = time.monotonic()
        try:
            self._send_command(
                "play {} from {}".format(self._alias, position_ms)
            )
        except RuntimeError:
            self._started_at = None
            raise
        self._paused_position_ms = None

    def _current_position_ms(self):
        if self._started_at is None:
            return self._paused_position_ms or self._position_at_start_ms
        position = self._ctypes.create_unicode_buffer(32)
        self._send_command(
            "status {} position".format(self._alias),
            position,
        )
        return int(position.value)

    def position_ms(self):
        return self._current_position_ms()

    def seek(self, position_ms):
        was_playing = self._started_at is not None
        self._send_command("stop {}".format(self._alias))
        self._send_command(
            "seek {} to {}".format(self._alias, position_ms)
        )
        if was_playing:
            self._started_at = None
            self._send_command(
                "play {} from {}".format(self._alias, position_ms)
            )
            self._position_at_start_ms = position_ms
            self._started_at = time.monotonic()
            self._paused_position_ms = None
        else:
            self._position_at_start_ms = position_ms
            self._paused_position_ms = position_ms

    def is_playing(self):
        mode = self._ctypes.create_unicode_buffer(32)
        self._send_command(
            "status {} mode".format(self._alias),
            mode,
        )
        return mode.value.casefold() == "playing"

    def close(self):
        if not self._is_open:
            return
        try:
            self._send_command("stop {}".format(self._alias))
        finally:
            self._send_command("close {}".format(self._alias))
            self._is_open = False
            self._started_at = None
            self._paused_position_ms = None


class LocalAudioPlayer:
    def __init__(self):
        self._kind = None
        self._fluid_synth = None
        self._fluid_api = None
        self._fluid_stop = threading.Event()
        self._fluid_paused = threading.Event()
        self._fluid_thread = None
        self._fluid_lock = threading.Lock()
        self._fluid_soundfont_id = None
        self._fluid_soundfont_path = None
        self._midi_player = None
        self._track_path = None
        self._paused = False
        self._duration_ms = None
        self._midi_timeline = None
        self._position_anchor_ms = 0
        self._position_anchor_time = None
        self._paused_position_ms = None
        self._temporary_audio_path = None
        self.warning = None
        self.error = None

    def _set_position_anchor(self, position_ms, paused=False):
        self._position_anchor_ms = max(0, int(position_ms))
        self._position_anchor_time = (
            None if paused else time.monotonic()
        )
        self._paused_position_ms = (
            self._position_anchor_ms if paused else None
        )

    def _create_wav_seek_file(self, position_ms):
        import tempfile
        import wave

        handle, temporary_path = tempfile.mkstemp(
            prefix="biglyrics_seek_",
            suffix=".wav",
        )
        os.close(handle)
        try:
            with wave.open(self._track_path, "rb") as source:
                start_frame = min(
                    source.getnframes(),
                    int(position_ms * source.getframerate() / 1000),
                )
                source.setpos(start_frame)
                with wave.open(temporary_path, "wb") as target:
                    target.setparams(source.getparams())
                    while True:
                        frames = source.readframes(8192)
                        if not frames:
                            break
                        target.writeframesraw(frames)
                    target.writeframes(b"")
        except (EOFError, OSError, wave.Error) as error:
            try:
                os.unlink(temporary_path)
            except FileNotFoundError:
                pass
            raise RuntimeError(
                "Could not seek in this WAV file: {}".format(error)
            ) from error
        return temporary_path

    def _cleanup_temporary_audio(self):
        temporary_path = self._temporary_audio_path
        self._temporary_audio_path = None
        if temporary_path:
            try:
                os.unlink(temporary_path)
            except FileNotFoundError:
                pass

    def duration_ms(self):
        return self._duration_ms

    def position_ms(self):
        if self._kind is None:
            return 0
        if self._paused:
            if self._paused_position_ms is not None:
                return self._paused_position_ms
            return self._position_anchor_ms
        if self._kind == "system_midi" and self._midi_player:
            position_ms = self._midi_player.position_ms()
        else:
            elapsed_ms = (
                int((time.monotonic() - self._position_anchor_time) * 1000)
                if self._position_anchor_time is not None
                else 0
            )
            position_ms = self._position_anchor_ms + max(0, elapsed_ms)
        if self._duration_ms is not None:
            position_ms = min(position_ms, self._duration_ms)
        return max(0, position_ms)

    def play(self, track_path, soundfont_path=None):
        self.stop()
        self.error = None
        self.warning = None
        self._paused = False
        self._track_path = str(Path(track_path).expanduser().resolve())
        extension = Path(track_path).suffix.lower()
        if extension in (".mp3", ".wav"):
            import pygame

            try:
                self._duration_ms = _audio_duration_ms(track_path)
            except (EOFError, OSError, ValueError) as error:
                self.warning = (
                    "The file will play, but its duration could not be read "
                    "for seeking: {}".format(error)
                )
            if self._duration_ms is None and self.warning is None:
                self.warning = (
                    "The file will play, but its duration is unavailable, "
                    "so seeking is disabled."
                )
            try:
                self._initialize_mixer(pygame)
                pygame.mixer.music.load(track_path)
                pygame.mixer.music.set_volume(1.0)
                pygame.mixer.music.play()
            except pygame.error as error:
                raise RuntimeError(
                    "Could not play the selected audio file: {}".format(error)
                ) from error
            if not pygame.mixer.music.get_busy():
                raise RuntimeError("The selected audio file could not be played.")
            self._kind = "pygame"
            self._set_position_anchor(0)
            return

        if extension not in (".mid", ".midi"):
            raise ValueError("Choose an MP3, WAV, MIDI, or MID file.")
        try:
            self._midi_timeline = _MidiTimeline(track_path)
            self._duration_ms = self._midi_timeline.duration_ms
        except (EOFError, OSError, ValueError) as error:
            self._midi_timeline = None
            self._duration_ms = None
            self.warning = (
                "The MIDI will play, but seeking is unavailable: {}".format(
                    error
                )
            )
        if not soundfont_path:
            self._start_system_midi(track_path)
            self._set_position_anchor(0)
            return
        if (
            Path(soundfont_path).suffix.lower() != ".sf2"
            or not os.path.isfile(soundfont_path)
        ):
            raise ValueError("Choose an existing SoundFont (.sf2) for MIDI playback.")

        try:
            fluidsynth = load_fluidsynth()
        except (ImportError, OSError) as error:
            self._fallback_to_system_midi(track_path, error)
            return

        import pygame

        try:
            self._initialize_mixer(pygame)
        except pygame.error as error:
            raise RuntimeError(
                "Could not initialize MIDI audio output: {}".format(error)
            ) from error
        try:
            synth = fluidsynth.Synth(samplerate=48000, gain=0.6)
        except (ImportError, OSError, RuntimeError) as error:
            self._fallback_to_system_midi(track_path, error)
            return
        try:
            soundfont_id = synth.sfload(soundfont_path)
            if soundfont_id < 0:
                raise RuntimeError("FluidSynth could not load the selected SoundFont.")
            for channel in range(16):
                if synth.program_select(channel, soundfont_id, 0, 0) < 0:
                    raise RuntimeError(
                        "FluidSynth could not select the SoundFont on MIDI "
                        "channel {}.".format(channel + 1)
                    )
            if synth.play_midi_file(track_path) < 0:
                raise RuntimeError("FluidSynth could not load the MIDI file.")
        except (
            OSError,
            RuntimeError,
            TypeError,
            ValueError,
            pygame.error,
        ):
            synth.delete()
            raise
        self._fluid_synth = synth
        self._fluid_api = fluidsynth
        self._fluid_soundfont_id = soundfont_id
        self._fluid_soundfont_path = str(
            Path(soundfont_path).expanduser().resolve()
        )
        self._kind = "fluidsynth"
        self._fluid_stop.clear()
        self._fluid_paused.clear()
        self._set_position_anchor(0)
        self._fluid_thread = threading.Thread(
            target=self._stream_fluidsynth,
            args=(fluidsynth, pygame, synth),
            daemon=True,
        )
        self._fluid_thread.start()

    def _start_system_midi(self, track_path):
        midi_player = _WindowsMidiPlayer(track_path)
        try:
            midi_player.play()
        except RuntimeError:
            midi_player.close()
            raise
        self._midi_player = midi_player
        self._kind = "system_midi"

    def _fallback_to_system_midi(self, track_path, fluidsynth_error):
        try:
            self._start_system_midi(track_path)
        except RuntimeError as system_error:
            raise RuntimeError(
                "FluidSynth is unavailable and Windows MIDI playback also "
                "failed: {}".format(system_error)
            ) from fluidsynth_error
        self.warning = (
            "FluidSynth is unavailable; using the Windows synthesizer. "
            "The selected SoundFont was not used."
        )
        self._set_position_anchor(0)

    def change_soundfont(self, soundfont_path):
        if self._kind not in ("fluidsynth", "system_midi"):
            return None
        if not self._track_path or Path(self._track_path).suffix.lower() not in (
            ".mid",
            ".midi",
        ):
            return None

        selected_path = (
            str(Path(soundfont_path).expanduser().resolve())
            if soundfont_path
            else None
        )
        if selected_path and (
            Path(selected_path).suffix.lower() != ".sf2"
            or not os.path.isfile(selected_path)
        ):
            raise ValueError("Choose an existing SoundFont (.sf2) for MIDI playback.")

        if self._kind == "fluidsynth" and selected_path:
            if selected_path == self._fluid_soundfont_path:
                return None
            # FluidSynth can report the exact MIDI tick directly from its active
            # player.  Do not require the optional Mido timeline here: a MIDI
            # file can still be playable by FluidSynth even when Mido cannot
            # build our timeline representation.
            self._replace_fluidsynth_soundfont(selected_path)
            return "changed"
        if self._kind == "system_midi" and not selected_path:
            return None

        # Switching from FluidSynth to the Windows system synthesizer does not
        # need a Mido timeline: the active player's millisecond clock is enough
        # to preserve the approximate position in the new MCI player.
        if self._kind == "fluidsynth" and not selected_path:
            track_path = self._track_path
            position_ms = self.position_ms()
            was_paused = self._paused
            self.play(track_path, None)
            self._midi_player.seek(position_ms)
            self._set_position_anchor(position_ms)
            if was_paused:
                self.pause()
            return "changed"

        if self._midi_timeline is None or self._duration_ms is None:
            raise RuntimeError(
                "The MIDI timeline is unavailable, so its playback position "
                "cannot be preserved."
            )

        track_path = self._track_path
        position_ms = self.position_ms()
        was_paused = self._paused
        self.play(track_path, selected_path)
        self.seek(position_ms)
        if was_paused:
            self.pause()
        return "changed"

    def _replace_fluidsynth_soundfont(self, soundfont_path):
        import pygame

        synth = self._fluid_synth
        fluidsynth = self._fluid_api
        old_soundfont_id = self._fluid_soundfont_id
        if synth is None or fluidsynth is None or old_soundfont_id is None:
            raise RuntimeError("MIDI playback is not using a SoundFont.")
        position_ms = self.position_ms()
        position_tick = self._current_fluidsynth_tick(position_ms)
        was_paused = self._paused
        self._fluid_paused.set()

        new_soundfont_id = None
        new_player = None
        channel_states = []
        changed_channels = []
        missing_presets = False
        unload_warning = None
        try:
            with self._fluid_lock:
                channel_states = [
                    synth.program_info(channel) for channel in range(16)
                ]
                new_soundfont_id = synth.sfload(soundfont_path)
                if new_soundfont_id < 0:
                    raise RuntimeError(
                        "FluidSynth could not load the selected SoundFont."
                    )

                pygame.mixer.Channel(0).stop()
                for channel, (previous_id, bank, preset) in enumerate(
                    channel_states
                ):
                    if synth.all_sounds_off(channel) < 0:
                        raise RuntimeError(
                            "Could not release MIDI channel {}.".format(
                                channel + 1
                            )
                        )
                    changed_channels.append(
                        (
                            channel,
                            previous_id
                            if previous_id >= 0
                            else old_soundfont_id,
                            bank,
                            preset,
                        )
                    )
                    if (
                        synth.program_select(
                            channel,
                            new_soundfont_id,
                            bank,
                            preset,
                        )
                        < 0
                    ):
                        missing_presets = True
                        if (
                            synth.program_select(
                                channel,
                                new_soundfont_id,
                                0,
                                0,
                            )
                            < 0
                        ):
                            raise RuntimeError(
                                "The selected SoundFont has no usable preset "
                                "for MIDI channel {}.".format(channel + 1)
                            )

                new_player = self._prepare_fluidsynth_player(
                    synth,
                    fluidsynth,
                    position_tick,
                )
                self._replace_fluidsynth_player(
                    synth,
                    fluidsynth,
                    new_player,
                )
        except (OSError, RuntimeError, TypeError, ValueError, pygame.error) as error:
            rollback_error = None
            if new_player is not None and synth.player is not new_player:
                fluidsynth.delete_fluid_player(new_player)
            if new_soundfont_id is not None and new_soundfont_id >= 0:
                try:
                    with self._fluid_lock:
                        for channel, previous_id, bank, preset in reversed(
                            changed_channels
                        ):
                            if synth.program_select(
                                channel,
                                previous_id,
                                bank,
                                preset,
                            ) < 0:
                                raise RuntimeError(
                                    "Could not restore MIDI channel {}.".format(
                                        channel + 1
                                    )
                                )
                        if synth.sfunload(new_soundfont_id) < 0:
                            raise RuntimeError(
                                "Could not unload the failed SoundFont."
                            )
                except (OSError, RuntimeError, TypeError, ValueError) as error:
                    rollback_error = error

            if not was_paused and synth.player is not None:
                self._fluid_paused.clear()
            if rollback_error:
                raise RuntimeError(
                    "SoundFont change failed and playback could not be fully "
                    "restored: {}".format(rollback_error)
                ) from error
            if isinstance(error, RuntimeError):
                raise
            raise RuntimeError(
                "Could not change the MIDI SoundFont: {}".format(error)
            ) from error

        if not was_paused:
            with self._fluid_lock:
                resumed = fluidsynth.fluid_player_play(synth.player)
            if resumed < 0:
                self._fluid_paused.set()
                self._paused = True
                self._set_position_anchor(position_ms, paused=True)
                self.error = (
                    "The SoundFont changed, but MIDI playback could not resume."
                )
                raise RuntimeError(self.error)
            self._fluid_paused.clear()
        if synth.sfunload(old_soundfont_id) < 0:
            unload_warning = (
                "The new SoundFont is active, but the previous "
                "SoundFont could not be unloaded."
            )
        self._fluid_soundfont_id = new_soundfont_id
        self._fluid_soundfont_path = soundfont_path
        if missing_presets:
            self.warning = (
                "Some MIDI programs were missing in the selected "
                "SoundFont and were changed to its first preset."
            )
        else:
            self.warning = unload_warning
        self._set_position_anchor(position_ms, paused=was_paused)

    def _current_fluidsynth_tick(self, position_ms=None):
        """Return the active FluidSynth MIDI player's exact tick position.

        The old implementation depended on _MidiTimeline for SoundFont
        switching and FluidSynth pause.  That made a perfectly playable MIDI
        file fail to change SoundFonts whenever Mido could not construct the
        optional timeline.  FluidSynth already tracks the authoritative MIDI
        tick internally, so use that first and only fall back to the timeline
        when the installed FluidSynth binding does not expose the getter.
        """
        synth = self._fluid_synth
        fluidsynth = self._fluid_api
        player = getattr(synth, "player", None) if synth is not None else None
        if fluidsynth is not None and player is not None:
            getter = getattr(fluidsynth, "fluid_player_get_current_tick", None)
            if callable(getter):
                try:
                    tick = int(getter(player))
                    if tick >= 0:
                        return tick
                except (OSError, RuntimeError, TypeError, ValueError):
                    pass

            # pyFluidSynth intentionally does not bind every FluidSynth C API
            # function.  Its ctypes library handle is still available as _fl,
            # so use the native getter when the Python wrapper omits it.
            native_library = getattr(fluidsynth, "_fl", None)
            native_getter = (
                getattr(native_library, "fluid_player_get_current_tick", None)
                if native_library is not None
                else None
            )
            if native_getter is not None:
                try:
                    import ctypes

                    native_getter.argtypes = [ctypes.c_void_p]
                    native_getter.restype = ctypes.c_int
                    tick = int(native_getter(player))
                    if tick >= 0:
                        return tick
                except (AttributeError, OSError, RuntimeError, TypeError, ValueError):
                    pass

        if self._midi_timeline is not None:
            if position_ms is None:
                position_ms = self.position_ms()
            return self._midi_timeline.tick_at(position_ms)

        raise RuntimeError(
            "FluidSynth could not report the MIDI playback position, and "
            "no MIDI timeline is available as a fallback."
        )

    def _prepare_fluidsynth_player(self, synth, fluidsynth, position_tick):
        player = fluidsynth.new_fluid_player(synth.synth)
        if not player:
            raise RuntimeError("FluidSynth could not create a MIDI player.")
        try:
            if fluidsynth.fluid_player_add(
                player,
                self._track_path.encode(),
            ) < 0:
                raise RuntimeError("FluidSynth could not load the MIDI file.")
            if fluidsynth.fluid_player_seek(player, position_tick) < 0:
                raise RuntimeError("FluidSynth could not seek in the MIDI.")
        except (OSError, RuntimeError, TypeError, ValueError):
            fluidsynth.delete_fluid_player(player)
            raise
        return player

    def _replace_fluidsynth_player(self, synth, fluidsynth, new_player):
        old_player = synth.player
        if old_player:
            if fluidsynth.fluid_player_stop(old_player) < 0:
                raise RuntimeError("Could not stop the previous MIDI player.")
            if fluidsynth.fluid_player_join(old_player) < 0:
                raise RuntimeError("Could not wait for the previous MIDI player.")
            fluidsynth.delete_fluid_player(old_player)
        synth.player = new_player

    @staticmethod
    def _initialize_mixer(pygame):
        if not pygame.mixer.get_init():
            pygame.mixer.init(frequency=48000, size=-16, channels=2)

    def _stream_fluidsynth(self, fluidsynth, pygame, synth):
        try:
            channel = pygame.mixer.Channel(0)
            channel.set_volume(1.0)
            while not self._fluid_stop.is_set():
                if self._fluid_paused.is_set():
                    self._fluid_stop.wait(0.005)
                    continue
                with self._fluid_lock:
                    if self._fluid_paused.is_set():
                        continue
                    status = fluidsynth.fluid_player_get_status(synth.player)
                    if not channel.get_busy():
                        if self._fluid_paused.is_set():
                            continue
                        if status != fluidsynth.FLUID_PLAYER_PLAYING:
                            break
                        samples = synth.get_samples(2048)
                        channel.play(
                            pygame.mixer.Sound(buffer=samples.tobytes())
                        )
                self._fluid_stop.wait(0.005)
        except (
            OSError,
            RuntimeError,
            TypeError,
            ValueError,
            pygame.error,
        ) as error:
            self.error = str(error)
        finally:
            pygame.mixer.Channel(0).stop()

    def is_playing(self):
        if self._kind == "pygame":
            import pygame

            return not self._paused and pygame.mixer.music.get_busy()
        if self._kind == "fluidsynth":
            return bool(
                not self._paused
                and self._fluid_thread
                and self._fluid_thread.is_alive()
            )
        if self._kind == "system_midi":
            return not self._paused and self._midi_player.is_playing()
        return False

    def is_active(self):
        return self._kind is not None and (self._paused or self.is_playing())

    def is_paused(self):
        return self._paused

    def pause(self):
        if self._kind is None or self._paused:
            return
        position_ms = self.position_ms()
        if self._kind == "pygame":
            import pygame

            try:
                pygame.mixer.music.pause()
            except pygame.error as error:
                raise RuntimeError(
                    "Could not pause audio playback: {}".format(error)
                ) from error
        elif self._kind == "fluidsynth":
            import pygame

            position_tick = self._current_fluidsynth_tick(position_ms)
            self._fluid_paused.set()
            player = None
            try:
                with self._fluid_lock:
                    pygame.mixer.Channel(0).stop()
                    player = self._prepare_fluidsynth_player(
                        self._fluid_synth,
                        self._fluid_api,
                        position_tick,
                    )
                    self._replace_fluidsynth_player(
                        self._fluid_synth,
                        self._fluid_api,
                        player,
                    )
            except (OSError, RuntimeError, TypeError, ValueError, pygame.error) as error:
                if (
                    player is not None
                    and self._fluid_synth.player is not player
                ):
                    self._fluid_api.delete_fluid_player(player)
                self._fluid_paused.clear()
                raise RuntimeError(
                    "Could not pause MIDI playback: {}".format(error)
                ) from error
        elif self._kind == "system_midi":
            self._midi_player.pause()
        self._paused = True
        self._set_position_anchor(position_ms, paused=True)

    def resume(self):
        if self._kind is None or not self._paused:
            return
        position_ms = self._paused_position_ms or self._position_anchor_ms
        if self._kind == "pygame":
            import pygame

            try:
                pygame.mixer.music.unpause()
            except pygame.error as error:
                raise RuntimeError(
                    "Could not resume audio playback: {}".format(error)
                ) from error
        elif self._kind == "fluidsynth":
            with self._fluid_lock:
                resumed = self._fluid_api.fluid_player_play(
                    self._fluid_synth.player
                )
            if resumed < 0:
                raise RuntimeError("Could not resume MIDI playback.")
            self._fluid_paused.clear()
        elif self._kind == "system_midi":
            self._midi_player.resume()
        self._paused = False
        self._set_position_anchor(position_ms)

    def seek(self, position_ms):
        if self._kind is None:
            raise RuntimeError("No local audio file is loaded.")
        if self._duration_ms is None:
            raise RuntimeError("The duration of this file is unavailable.")

        position_ms = max(
            0,
            min(int(position_ms), max(0, self._duration_ms - 1)),
        )
        was_paused = self._paused
        if self._kind == "pygame":
            import pygame

            if Path(self._track_path).suffix.lower() == ".wav":
                temporary_path = self._create_wav_seek_file(position_ms)
                try:
                    pygame.mixer.music.stop()
                    pygame.mixer.music.load(temporary_path)
                    pygame.mixer.music.play()
                    if was_paused:
                        pygame.mixer.music.pause()
                except pygame.error as error:
                    try:
                        os.unlink(temporary_path)
                    except FileNotFoundError:
                        pass
                    raise RuntimeError(
                        "Could not seek in the local WAV file: {}".format(error)
                    ) from error
                self._cleanup_temporary_audio()
                self._temporary_audio_path = temporary_path
            else:
                if was_paused:
                    pygame.mixer.music.unpause()
                try:
                    pygame.mixer.music.set_pos(position_ms / 1000)
                except pygame.error:
                    # Some SDL_mixer/MP3 combinations reject set_pos(). Restart
                    # the already-loaded stream at the requested timestamp.
                    try:
                        pygame.mixer.music.stop()
                        pygame.mixer.music.play(start=position_ms / 1000)
                    except (TypeError, pygame.error) as error:
                        if was_paused:
                            pygame.mixer.music.pause()
                        raise RuntimeError(
                            "Could not seek in the local audio file: {}".format(error)
                        ) from error
                if was_paused:
                    pygame.mixer.music.pause()
        elif self._kind == "fluidsynth":
            self._seek_fluidsynth(position_ms, was_paused)
        elif self._kind == "system_midi":
            self._midi_player.seek(position_ms)
        self._set_position_anchor(position_ms, paused=was_paused)

    def _seek_fluidsynth(self, position_ms, was_paused):
        import pygame

        if self._midi_timeline is None:
            raise RuntimeError("The MIDI timeline is unavailable for seeking.")
        synth = self._fluid_synth
        fluidsynth = self._fluid_api
        if synth is None or fluidsynth is None:
            raise RuntimeError("MIDI playback is not using FluidSynth.")

        position_tick = self._midi_timeline.tick_at(position_ms)
        self._fluid_paused.set()
        new_player = None
        try:
            with self._fluid_lock:
                pygame.mixer.Channel(0).stop()
                new_player = self._prepare_fluidsynth_player(
                    synth,
                    fluidsynth,
                    position_tick,
                )
                self._replace_fluidsynth_player(
                    synth,
                    fluidsynth,
                    new_player,
                )
                if not was_paused and fluidsynth.fluid_player_play(
                    synth.player
                ) < 0:
                    self._paused = True
                    self._set_position_anchor(position_ms, paused=True)
                    raise RuntimeError("FluidSynth could not resume after seeking.")
        except (
            OSError,
            RuntimeError,
            TypeError,
            ValueError,
            pygame.error,
        ) as error:
            if new_player is not None and synth.player is not new_player:
                fluidsynth.delete_fluid_player(new_player)
            if not was_paused and not self._paused and synth.player is not new_player:
                self._fluid_paused.clear()
            raise RuntimeError(
                "Could not seek in MIDI playback: {}".format(error)
            ) from error
        if not was_paused:
            self._fluid_paused.clear()

    def stop(self):
        if self._kind == "pygame":
            import pygame

            try:
                pygame.mixer.music.stop()
                if self._temporary_audio_path:
                    pygame.mixer.music.unload()
            except pygame.error as error:
                raise RuntimeError(
                    "Could not stop audio playback: {}".format(error)
                ) from error
            self._cleanup_temporary_audio()
        elif self._kind == "fluidsynth":
            self._fluid_stop.set()
            self._fluid_paused.clear()
            import pygame

            if self._fluid_thread:
                self._fluid_thread.join()
            if self._fluid_synth.player:
                self._fluid_synth.play_midi_stop()
            try:
                pygame.mixer.Channel(0).stop()
            except pygame.error as error:
                raise RuntimeError(
                    "Could not stop MIDI audio output: {}".format(error)
                ) from error
            self._fluid_synth.delete()
        elif self._kind == "system_midi":
            self._midi_player.close()
        self._kind = None
        self._fluid_synth = None
        self._fluid_api = None
        self._fluid_soundfont_id = None
        self._fluid_soundfont_path = None
        self._fluid_thread = None
        self._midi_player = None
        self._track_path = None
        self._paused = False
        self._duration_ms = None
        self._midi_timeline = None
        self._position_anchor_ms = 0
        self._position_anchor_time = None
        self._paused_position_ms = None

    def close(self):
        self.stop()
        try:
            import pygame
        except ImportError:
            return
        if pygame.mixer.get_init():
            pygame.mixer.quit()
