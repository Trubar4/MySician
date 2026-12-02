"""A strike is stamped from its own attack, not from the hop aubio fired on.

That hop is one hop after a strum and three or four after a single note, so
the two populations were stamped 24-34 ms apart with nothing in the playing to
say so -- about half of the 51 ms by which this player's chord strikes lead his
single notes. `tools/check_stamp.py` is the measurement on real takes; what is
held here is the arithmetic and the wiring.
"""
from __future__ import annotations

import numpy as np
import pytest

from pickhero.audio import input as audio_input
from pickhero.audio.input import (
    RING_SECONDS, STAMP_LATENCY_MS, AudioCapture, _AudioRing, attack_start,
)
from pickhero.audio.note_utils import midi_to_freq
from pickhero.config import Config

SR = 44100
HOP = 512


def pluck(midi, duration_s, sr=SR, seed=0, n_harm=14, level=0.3):
    """A plucked string: harmonics with an exponential decay, attack at t=0.

    Broadband on purpose. A pure sine makes any short-window envelope ripple
    at its own period, which is the fixture that sent the first version of
    this measurement to a wrong answer twice.
    """
    rng = np.random.default_rng(seed)
    t = np.arange(int(duration_s * sr)) / sr
    f0 = midi_to_freq(midi)
    point = 0.19 + 0.03 * (seed % 4)
    sig = np.zeros_like(t)
    for h in range(1, n_harm + 1):
        fh = f0 * h * np.sqrt(1 + 8e-5 * h * h)
        if fh > sr * 0.45:
            break
        sig += (abs(np.sin(np.pi * h * point)) * (1.0 / h ** 0.35)
                * np.exp(-t * (1.0 + 0.15 * h))
                * np.sin(2 * np.pi * fh * t + rng.uniform(0, 2 * np.pi)))
    return (sig * level / (np.abs(sig).max() + 1e-9)).astype(np.float32)


def take(midis, attack_s=1.0, spread_ms=0.0, tail_s=1.5, sr=SR):
    """Silence, then a strike whose first string attacks at `attack_s`."""
    out = np.zeros(int((attack_s + tail_s + 0.2) * sr), dtype=np.float32)
    for i, midi in enumerate(midis):
        start = int((attack_s + i * spread_ms / 1000.0) * sr)
        body = pluck(midi, tail_s, sr, seed=i)
        out[start:start + len(body)] += body
    return out, int(attack_s * sr)


def capture(audio, sr=SR, config=None):
    """Every strike the real audio path produces, and the windows with them."""
    cfg = config if config is not None else Config()
    cfg.noise_gate_db = -80.0
    cap = AudioCapture(cfg)
    cap._sample_rate = sr
    cap.detector.sample_rate = sr
    cap.detector.reset()
    cap._onset_collector.reset()
    cap._ring = _AudioRing(int(sr * RING_SECONDS))
    strikes, windows = [], []
    for i in range(0, len(audio) - HOP + 1, HOP):
        cap._audio_callback(audio[i:i + HOP].reshape(-1, 1), HOP, None, None)
        strikes += [s for s in cap.get_notes() if s.note.is_onset]
        windows += list(cap.get_strike_windows())
    return cap, strikes, windows


class TestWhereTheAttackBegan:
    def test_a_strike_after_silence(self):
        audio, attack = take([45])
        found = attack_start(audio, SR, attack + int(0.040 * SR))
        assert found is not None
        assert abs(found - attack) < 0.010 * SR

    @pytest.mark.parametrize("onset_ms", [11.0, 40.0])
    def test_the_onset_hop_may_be_either_side_of_the_peak(self, onset_ms):
        """A strum's onset hop is one hop after its attack, a note's is four.

        Both have to resolve, which is why nothing here assumes the distance.
        """
        audio, attack = take([45])
        pre = int(0.060 * SR)
        onset = attack + int(onset_ms / 1000.0 * SR)
        found = attack_start(audio[onset - pre:onset + int(0.060 * SR)],
                             SR, pre)
        assert found is not None
        assert abs((found - pre) + (onset - attack)) < 0.012 * SR

    def test_the_foot_is_never_after_the_attack(self):
        """The search ends at the attack's peak, not at the onset hop.

        Fails on the version that searched to the onset hop: the difference
        signal is dominated by the high partials and those decay fastest, so
        the envelope can be back near the floor by the time the onset fires,
        and the LAST point near the floor is then a few milliseconds before
        the onset rather than the foot -- which reads the attack 40 ms late.
        """
        audio, attack = take([45])
        pre = int(0.060 * SR)
        onset = attack + int(0.040 * SR)
        found = attack_start(audio[onset - pre:onset + int(0.060 * SR)],
                             SR, pre)
        assert found is not None
        assert found <= pre - 0.020 * SR, "the foot was read after the attack"

    def test_it_abstains_on_a_foot_further_back_than_any_strike(self, monkeypatch):
        """A foot over `ATTACK_MAX_BACK_MS` back belongs to the note before.

        The constant is lowered rather than exotic audio built for it: 55 ms
        is a safety bound over a measured 11-43 ms, so no plausible strike
        reaches it and a fixture that did would be testing the fixture.
        """
        audio, attack = take([45])
        pre = int(0.060 * SR)
        onset = attack + int(0.040 * SR)
        window = audio[onset - pre:onset + int(0.060 * SR)]
        assert attack_start(window, SR, pre) is not None
        monkeypatch.setattr(audio_input, "ATTACK_MAX_BACK_MS", 10.0)
        assert attack_start(window, SR, pre) is None

    def test_it_abstains_without_contrast(self):
        t = np.arange(int(0.12 * SR)) / SR
        audio = (0.2 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)
        assert attack_start(audio, SR, int(0.060 * SR)) is None

    def test_a_short_array_is_not_an_attack(self):
        assert attack_start(np.zeros(8, dtype=np.float32), SR, 4) is None


class TestTheStampTheAppProduces:
    def test_a_strike_is_stamped_from_its_attack(self):
        audio, attack = take([45])
        cap, strikes, _ = capture(audio)
        assert strikes, "no strike was produced at all"
        want = (attack * 1000.0 / SR) + STAMP_LATENCY_MS
        assert abs(strikes[0].timestamp_ms - want) < 12.0
        assert cap.stamps_corrected >= 1

    def test_the_onset_hop_is_kept_for_the_verification_window(self):
        """`sample_pos` is what the chord verifier's audio is cut from.

        Moving it would shift the window by the whole correction, past the
        `SKIP_MS` the verification was calibrated with -- so the stamp moves
        and the sample position does not.
        """
        audio, _ = take([45, 52, 57], spread_ms=20.0)
        _, strikes, windows = capture(audio)
        assert strikes and windows
        assert windows[0].sample_pos == strikes[0].sample_pos
        plain = AudioCapture.__dict__["_attack_stamp_ms"]
        try:
            AudioCapture._attack_stamp_ms = lambda self, pos, fallback: fallback
            _, _, before = capture(audio)
        finally:
            AudioCapture._attack_stamp_ms = plain
        assert before
        assert before[0].sample_pos == windows[0].sample_pos
        assert np.array_equal(before[0].audio, windows[0].audio)

    def test_an_unreadable_attack_keeps_the_onset_hop(self):
        cap, _, _ = capture(np.zeros(int(0.5 * SR), dtype=np.float32))
        onset = 10 * HOP
        cap._ring.push(np.zeros(onset + 4 * HOP, dtype=np.float32))
        assert cap._attack_stamp_ms(onset, 123.0) == 123.0
        assert cap.stamps_uncorrected >= 1

    def test_a_strike_with_no_sample_position_is_left_alone(self):
        cap, _, _ = capture(np.zeros(int(0.2 * SR), dtype=np.float32))
        assert cap._attack_stamp_ms(None, 77.0) == 77.0

    def test_too_little_audio_after_the_onset_leaves_the_stamp_alone(self):
        """A re-strike closes the previous strike early, so this really happens."""
        audio, attack = take([45])
        cap, _, _ = capture(audio)
        assert cap._attack_stamp_ms(cap._ring.written - 8, 55.0) == 55.0

    @pytest.mark.parametrize("rate", [44100, 48000])
    def test_it_works_at_the_rate_the_device_resolved(self, rate):
        audio, attack = take([45], sr=rate)
        _, strikes, _ = capture(audio, sr=rate)
        assert strikes
        want = (attack * 1000.0 / rate) + STAMP_LATENCY_MS
        assert abs(strikes[0].timestamp_ms - want) < 12.0

    def test_the_counters_belong_to_the_stream(self):
        """`start()` clears them, so a fresh stream carries no stale count.

        That method opens a device and cannot run here, so what is held is
        that it really does clear them -- read off its own source, the way
        the keyboard rules are.
        """
        import inspect
        source = inspect.getsource(AudioCapture.start)
        assert "self.stamps_corrected = 0" in source
        assert "self.stamps_uncorrected = 0" in source
        fresh = AudioCapture(Config())
        assert fresh.stamps_corrected == 0
        assert fresh.stamps_uncorrected == 0
