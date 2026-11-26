from collections import deque
from math import ceil

import numpy as np


FRAME_RATE = 50
MIN_BPM = 60
MAX_BPM = 180


def estimate_bpm(bass_envelope, frame_rate=FRAME_RATE):
    if len(bass_envelope) < frame_rate * 4:
        return None

    envelope = np.asarray(bass_envelope, dtype=np.float64)
    onsets = np.maximum(0.0, np.diff(envelope))
    onsets -= np.mean(onsets)
    if float(np.dot(onsets, onsets)) < 1e-12:
        return None

    min_lag = max(1, ceil(frame_rate * 60 / MAX_BPM))
    max_lag = int(frame_rate * 60 / MIN_BPM)
    best_lag = None
    best_score = 0.0
    for lag in range(min_lag, min(max_lag, onsets.size - 1) + 1):
        earlier = onsets[:-lag]
        later = onsets[lag:]
        denominator = float(
            np.sqrt(np.dot(earlier, earlier) * np.dot(later, later))
        )
        if denominator <= 1e-12:
            continue
        score = float(np.dot(earlier, later) / denominator)
        if score > best_score:
            best_score = score
            best_lag = lag

    if best_lag is None or best_score < 0.12:
        return None
    return int(round(frame_rate * 60 / best_lag))


class BpmEstimator:
    def __init__(self, sample_rate=48000):
        self.sample_rate = sample_rate
        self.frame_size = sample_rate // FRAME_RATE
        self._window = np.hanning(self.frame_size)
        frequencies = np.fft.rfftfreq(self.frame_size, 1 / sample_rate)
        self._bass_bins = (frequencies >= 35) & (frequencies <= 160)
        self._pending = np.empty(0, dtype=np.float32)
        self._bass_envelope = deque(maxlen=FRAME_RATE * 8)
        self._estimates = deque(maxlen=3)
        self._last_estimate_at = 0.0
        self._last_signal_at = None
        self.bpm = None

    def reset(self):
        self._pending = np.empty(0, dtype=np.float32)
        self._bass_envelope.clear()
        self._estimates.clear()
        self._last_estimate_at = 0.0
        self._last_signal_at = None
        self.bpm = None

    def update(self, mono_samples, now):
        samples = np.asarray(mono_samples, dtype=np.float32).reshape(-1)
        if samples.size == 0:
            return self.bpm

        signal_level = float(np.sqrt(np.mean(np.square(samples))))
        if signal_level > 1e-5:
            self._last_signal_at = now
        elif self._last_signal_at is None or now - self._last_signal_at > 2.0:
            self.reset()
            return None

        pending = np.concatenate((self._pending, samples))
        frame_count = pending.size // self.frame_size
        for index in range(frame_count):
            start = index * self.frame_size
            frame = pending[start : start + self.frame_size]
            spectrum = np.abs(np.fft.rfft(frame * self._window))
            bass_energy = float(
                np.sqrt(np.mean(np.square(spectrum[self._bass_bins])))
                / self.frame_size
            )
            self._bass_envelope.append(bass_energy)
        self._pending = pending[frame_count * self.frame_size :]

        if now - self._last_estimate_at >= 0.5:
            self._last_estimate_at = now
            estimate = estimate_bpm(self._bass_envelope)
            if estimate is not None:
                self._estimates.append(estimate)
                self.bpm = int(round(float(np.median(self._estimates))))
        return self.bpm
