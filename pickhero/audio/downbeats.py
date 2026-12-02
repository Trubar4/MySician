"""Bar times read off the RECORDING by tracking its downbeats.

The sync problem this app keeps paying for is not note detection -- the notes
are in the GP file. It is **audio-to-score alignment**, and the thing that
finally worked was never accuracy: it was Songsterr's per-bar map, which is
one point per bar counted IN ORDER and therefore cannot land on the wrong
repeat. A windowed chroma search can do nothing else, which is why a song
that rhymes with itself defeats it (Godsmack's staircase, What's Up's four
chords, Dry County's unreadable vamp).

A downbeat tracker produces exactly that shape, locally and offline: one time
per bar, in order, from the audio alone. Measured against Songsterr's own
149-point map for "Born To Be My Baby", with the constant and the rate fitted
out (the player's MP3 and that video are different masters, so both differ
legitimately): **12.5 ms median, 42.1 ms at the 90th percentile, 102.9 ms
worst**. Outside truth, a different party, a different method, a different
signal path -- the first evidence about this app's sync that was not made of
this app's own chroma windows.

**The tab tells the tracker what it already knows.** Blind, the tracker went
to double tempo on What's Up (136 downbeats for 80 bars of a 65 BPM tab) and
had to discover that Kid Rock is in 3/4. Told the time signature and a tempo
band, it reads 68 and 193, and the DBN stage is three to six times faster
(49 -> 8.4 s, 73 -> 7.9 s, 84 -> 8.9 s on three real songs). The constraint
is both accuracy AND speed, which is rare enough to be worth saying.

**What this does NOT answer is the LABELLING** -- which tracked downbeat is
the tab's first bar. That is one integer, and it is not recoverable from a
line fit: a whole-bar shift is absorbed by the fitted constant, so on a
near-constant-tempo song every shift fits equally well (measured: the same
80 ms median at every shift from -3 to +3, and the search landing on its own
edge). Only musical content, or a person, can say which bar is which. This
module therefore reports TIMES and nothing about which bar they belong to.

**The weights are NON-COMMERCIAL ONLY.** madmom's downbeat BLSTM ensemble is
released under CC BY-NC-SA 4.0 (the `madmom-infer` CODE is BSD-2, which is
not the same thing). They are 3.2 MB, downloaded once from the upstream model
repository, sha256-pinned by `madmom_infer.models`, and cached outside this
tree -- nothing here vendors or redistributes them. That is fine for one
player's own practice and is a real constraint on anything wider, so it is
written down here rather than left in a licence file nobody opens.
"""

from __future__ import annotations

import json
import sys
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np

from pickhero.audio.autosync import (Cancelled, TEMPO_GAP_FLOOR,
                                     one_quarter_ms)
from pickhero.tabs.timeline import Timeline

# The activation frame rate the downbeat networks were trained at. Not a knob:
# the networks' own input is a spectrogram at this rate, and the DBN reads
# their output at it.
FPS = 100

# How far either side of the tab's own tempo the tracker may look. A tab whose
# written tempo is a few per cent out is the common case (measured: Parkway
# Drive 4 %, Eva Under Fire 1.9 %), and a quarter covers that with room.
BAND = 0.25

# The band may never reach twice its own floor. Double tempo is THE measured
# failure of this tracker -- blind, What's Up came back at 136 downbeats for
# 80 bars -- and a band spanning an octave lets the DBN choose either. So the
# ceiling is pulled under 2x the floor, which costs nothing: no real tab is
# that uncertain about its own tempo.
OCTAVE_GUARD = 1.9

# Outside this nothing is music the DBN can track, and a tab whose per-bar
# arithmetic lands outside it is a tab with a broken bar (a zero-length bar
# reads as an infinite tempo).
BPM_FLOOR, BPM_CEIL = 40.0, 240.0

# What each stage costs per second of audio, measured on a 277 s song: decode
# 1.40 s, features 4.23 s, each of the eight networks 3.36-3.74 s. Those three
# scale with the length of the recording and nothing else, which is what makes
# a forecast honest rather than a guess -- and it is RECALIBRATED from the
# stages that really ran, because the machine this was measured on is not the
# player's.
DECODE_S_PER_S = 0.0051
RESAMPLE_S_PER_S = 0.0045
FEATURES_S_PER_S = 0.0153
NET_S_PER_S = 0.0129
NETS = 8

# **The DBN is not a cost per second of audio, and treating it as one was
# wrong by a factor of five.** Fitted at 0.024 s/s on two fast songs, it then
# took 29 s where 6 were forecast on a 65 BPM one -- because the Viterbi runs
# over a state space whose size is the SQUARE of the beat period: a slow band
# is a long period is a vast state space. Measured over six combinations
# spanning 4x the states and 2.7x the frames, the cost is
# `frames x states x 4.9e-8` to within **4 %**:
#
#     frames  beats  band      states  measured  s/unit
#      27700      4   98-163     4900     6.86s  5.05e-8
#      32110      3   84-140     4959     7.45s  4.68e-8
#      25390      4    49-81    19208    23.46s  4.81e-8
#      25390      4   74-122     8580    11.06s  5.08e-8
#      12000      4    49-81    19208    11.31s  4.91e-8
#      27700      4   60-100    13120    17.28s  4.75e-8
#
# Building the state space itself is 0.02 s, so all of it is the inference.
DBN_S_PER_STATE_FRAME = 4.9e-8

# The download gets a slice of its own and is NOT in the time forecast: it is
# a network transfer, it cannot be predicted, and it happens once per machine.
# Where the weights are already cached that slice passes in milliseconds and
# the bar simply starts at 5 %, which is not the same thing as a bar that
# sticks. Everything after it is divided up by what each stage is FORECAST to
# cost, not by a fixed table: the DBN is a sixth of one song's run and nearly
# half of another's, so a fixed span would stand still through half the wait
# and then jump.
DOWNLOAD_SPAN = 0.05

# Bumped when what an entry MEANS changes, not when this code does -- the rule
# the song index already follows. A cached track written under other
# constraints is re-read rather than believed.
CACHE_VERSION = 1


@dataclass(frozen=True)
class Constraint:
    """What the TAB says, handed to the tracker so it need not discover it."""

    beats_per_bar: int
    bpm_band: tuple[float, float]
    bars_written: int
    tab_s: float
    # The tempo the recording's own LENGTH implies, where a recording was
    # offered. A tab written at the wrong tempo is the fault this band exists
    # to survive, and the length is the one piece of evidence about it that
    # needs no measurement at all.
    implied_bpm: float = 0.0
    tab_bpm: float = 0.0


@dataclass(frozen=True)
class Tracked:
    """Bar and beat times in the RECORDING's own clock, in seconds."""

    bar_times: tuple[float, ...]
    beat_times: tuple[float, ...]
    beats_per_bar: int
    bpm_band: tuple[float, float]
    audio_s: float
    took_s: float
    bars_written: int = 0
    from_cache: bool = False

    @property
    def bars(self) -> int:
        return len(self.bar_times)

    @property
    def bar_gap(self) -> float:
        """The median bar length the recording really has, in seconds."""
        if len(self.bar_times) < 2:
            return 0.0
        return float(np.median(np.diff(self.bar_times)))


def constraints(timeline: Timeline, recording_s: float = 0.0) -> Constraint:
    """Read the time signature and a tempo band off the tab.

    The signature is the COMMONEST one: a 4/4 song with two 2/4 bars in it is
    a 4/4 song, and the DBN can only hold one meter per hypothesis anyway.
    The tempo comes from each bar's own length rather than from the header,
    because a tab with tempo automations has a header that describes its first
    bar and nothing else.
    """
    measures = list(timeline.measures)
    sig = 4
    if measures:
        sig = Counter(m.beats for m in measures if m.beats > 0).most_common(1)
        sig = sig[0][0] if sig else 4
    bpms = [m.beats * 60000.0 / (m.end_ms - m.start_ms)
            for m in measures if m.end_ms > m.start_ms and m.beats > 0]
    tab_bpm = float(np.median(bpms)) if bpms else 0.0
    tab_s = timeline.duration_ms / 1000.0

    # A tab played against a recording of another length is running at another
    # tempo, and the ratio says which. Thunder's old tab was 27 % out, which
    # no band this narrow should swallow -- that song wants a different FILE,
    # and the length is how the app says so. But a few per cent is the common
    # case and belongs inside the band rather than outside it.
    implied = 0.0
    if tab_bpm > 0 and recording_s > 0 and tab_s > 0:
        implied = tab_bpm * tab_s / recording_s

    candidates = [b for b in (tab_bpm, implied) if b > 0]
    if candidates:
        lo = min(candidates) * (1.0 - BAND)
        hi = max(candidates) * (1.0 + BAND)
    else:
        lo, hi = 60.0, 180.0
    lo = max(BPM_FLOOR, min(lo, BPM_CEIL - 1.0))
    hi = min(BPM_CEIL, max(hi, lo + 1.0))
    hi = min(hi, lo * OCTAVE_GUARD)
    return Constraint(beats_per_bar=int(sig), bpm_band=(lo, hi),
                      bars_written=len(measures), tab_s=tab_s,
                      implied_bpm=implied, tab_bpm=tab_bpm)


# How many tracked bars a tempo answer needs. The MEDIAN of eight bar
# lengths is already stable and anything fewer is not a song -- and unlike
# every other use of the tracker this needs no LABELLING at all, which is
# the whole reason it can answer a song the listening cannot read.
MIN_TEMPO_BARS = 8

# A tracked bar between these multiples of the median is a bar. The tracker
# drops one and doubles another on real material -- 68 bars where What's Up
# writes 80, 130 against Godsmack's 138 -- and a dropped bar is a gap of two
# bars that would drag the median with it.
TEMPO_BAR_BAND = (0.6, 1.6)


def tempo_gap(timeline: Timeline, tracked: "Tracked") -> dict | None:
    """What the written tempo would have to be to fit the recording's own
    tracked bar lines, or None where that cannot be said.

    **This is the one measurement here that needs no labelling**, and that
    is what makes it worth having: every other use of the tracker has to
    decide which tracked downbeat is tab bar 1, which is translation-
    degenerate and needs a coarse map to break -- and on a song built from
    one repeating figure there is no coarse map to be had. A MEDIAN bar
    length does not care which bar is which.

    So it answers the song the whole chroma machinery cannot. Measured over
    the six songs here that have a tab, a recording and a tracked cache:

    | song | written bar | tracked | apart |
    |---|---|---|---|
    | Thunder | 3076.9 ms | 3070 | **+0.23 %** |
    | I'd Die For You | 1818.2 | 1810 | +0.45 |
    | Kid Rock | 1607.1 | 1620 | -0.79 |
    | Born To Be My Baby | 1846.2 | 1830 | +0.88 |
    | Godsmack | 2142.9 | 2180 | (-1.70, abstains) |
    | **What's Up, the OLD tab** | **3692.3** | **3570** | **+3.43** |

    The songs that sync and can be answered sit inside 0.9 %, and the worst
    pair measured -- a tab of 80 bars at one written tempo against a 4:13
    cut of a 4:55 piece -- reads four times outside it. That pair has since
    been replaced by a transcription of the right edit, which carries the
    band's own tempo changes and is therefore refused here; the row is kept
    because it is what fitted the floor. Godsmack is in the table for the
    same reason and is NOT a reading: its tab has seven different bar
    lengths, so `one_quarter_ms` refuses it before this is reached.

    **What this is worth TODAY is a false alarm it stops.** Kid Rock's
    length ratio reads -2.90 %, over the floor, on a tab whose bars this
    puts within 0.79 % -- so without it the app names a tempo for a tab
    that is written right.

    **And the length ratio `written_tempo_gap` uses cannot say it.** It
    compares the tab's whole written clock against the whole file, and both
    ends carry padding: What's Up writes ELEVEN bars with no note in them,
    so that ratio reads 16 % where the tempo is 3.4 % out. Measured, the two
    disagree by 0.3 to 12.9 points over the same six songs, and the 12.9 is
    this song. One is a direct measurement of the thing being asked about
    and the other is a subtraction of two numbers that are mostly something
    else.

    The floor is `autosync.TEMPO_GAP_FLOOR` (2 %), reused rather than fitted
    -- and it sits in the middle of what was measured rather than on a knife
    edge: 0.88 % is the worst song that is written right and 3.43 % is the
    one that is not. The tracked times are stored to 10 ms, which on a 3.6 s
    bar is 0.3 %, so nothing below about a per cent is a reading at all
    either. This is the constant to re-measure first if a song that is
    written right is told it is not.
    """
    quarter = one_quarter_ms(timeline)
    if quarter is None or len(tracked.bar_times) < MIN_TEMPO_BARS:
        return None
    if tracked.beats_per_bar <= 0:
        return None
    gaps = np.diff(np.asarray(tracked.bar_times, dtype=float))
    gaps = gaps[gaps > 0]
    if len(gaps) < MIN_TEMPO_BARS - 1:
        return None
    middle = float(np.median(gaps))
    lo, hi = TEMPO_BAR_BAND
    use = gaps[(gaps > lo * middle) & (gaps < hi * middle)]
    if len(use) < MIN_TEMPO_BARS - 1:
        return None
    # Per BEAT on both sides, which is what makes a mixed-signature tab
    # answerable: the tracker counts the signature's own beats, and the tab's
    # quarter becomes one through its beat type.
    beats = list(timeline.measures)
    beat_type = next((m.beat_type for m in beats if m.beat_type), 4)
    written_beat_ms = quarter * 4.0 / beat_type
    tracked_beat_ms = float(np.median(use)) * 1000.0 / tracked.beats_per_bar
    if written_beat_ms <= 0 or tracked_beat_ms <= 0:
        return None
    ratio = written_beat_ms / tracked_beat_ms
    written_bpm = 60000.0 / written_beat_ms
    return {
        "written": written_bpm,
        "wanted": written_bpm * ratio,
        "ratio": ratio,
        "written_bar_ms": written_beat_ms * tracked.beats_per_bar,
        "tracked_bar_ms": tracked_beat_ms * tracked.beats_per_bar,
        "bars": int(len(use) + 1),
        "worth_saying": abs(ratio - 1.0) > TEMPO_GAP_FLOOR,
    }


def dbn_states(beats_per_bar: int, band: tuple[float, float]) -> int:
    """How many states the DBN's Viterbi will run over.

    Closed form rather than built and measured: madmom's `BarStateSpace` is
    one state per frame of every whole beat period in the band, times the
    beats in a bar -- so it is `beats_per_bar * sum(min_int..max_int)`, and
    that reproduced all six measured state counts exactly.
    """
    lo, hi = band
    if lo <= 0 or hi <= 0:
        return 0
    short = int(round(60.0 * FPS / max(lo, hi)))
    long = int(round(60.0 * FPS / min(lo, hi)))
    if long < short:
        short, long = long, short
    periods = (short + long) * (long - short + 1) // 2
    return max(1, int(beats_per_bar)) * periods


def _stage_costs(audio_s: float, resample: bool, beats_per_bar: int,
                 band: tuple[float, float]) -> dict:
    """What every stage of this particular run should cost, in seconds."""
    audio_s = max(0.0, audio_s)
    frames = audio_s * FPS
    return {
        "decode": audio_s * (DECODE_S_PER_S
                             + (RESAMPLE_S_PER_S if resample else 0.0)),
        "features": audio_s * FEATURES_S_PER_S,
        "nets": audio_s * NET_S_PER_S * NETS,
        "dbn": frames * dbn_states(beats_per_bar, band)
        * DBN_S_PER_STATE_FRAME,
    }


def forecast_s(audio_s: float, resample: bool = False,
               beats_per_bar: int = 4,
               band: tuple[float, float] = (100.0, 160.0)) -> float:
    """How long tracking this recording should take, in seconds.

    The download is deliberately left out: it is a network transfer that
    happens once per machine, and a countdown that includes it would be a
    countdown about somebody's connection.
    """
    return sum(_stage_costs(audio_s, resample, beats_per_bar, band).values())


def available() -> str:
    """Empty if the tracker can run, else one sentence saying why not.

    The sentence differs between a checkout and the .exe, and that is not
    cosmetic: `pip install` inside a frozen build is advice nobody can act
    on, which is the fault "ffmpeg was not found" shipped once already --
    and unlike ffmpeg there is no file to drop beside the executable, because
    this is a Python package rather than a program to run. So the frozen
    answer names the build and the way round it.
    """
    try:
        import madmom_infer  # noqa: F401
    except Exception as exc:  # pragma: no cover - depends on the install
        why = type(exc).__name__
        if getattr(sys, "frozen", False) or hasattr(sys, "_MEIPASS"):
            return (f"this build was made without the beat tracker ({why}) "
                    "-- Alt+S picks another sync source")
        return (f"the beat tracker is not installed ({why}) "
                "-- run: pip install madmom-infer")
    return ""


def weights_cached() -> bool:
    """Whether the 3.2 MB of model weights are already on this machine.

    Asked so the app can SAY that a first run will fetch them. A download
    nobody was told about is indistinguishable from a hang, which is the
    fault this project has shipped five times.
    """
    try:
        from madmom_infer import models
    except Exception:  # pragma: no cover - depends on the install
        return False
    try:
        root = models._cache_root()
        return all((root / f.relpath).exists()
                   for f in models._DOWNBEATS_BLSTM_FILES)
    except Exception:  # pragma: no cover - upstream internals moved
        return False


class _Progress:
    """The progress bar and the countdown, recalibrated as stages finish.

    A fixed forecast is wrong on anybody else's machine -- the player's two
    laptops differ by a factor of two on frame time alone -- so what is left
    is scaled by how the stages that have already run compared with their
    prediction. After one network of eight that is an honest estimate of the
    other seven, which are most of the run.

    Three things this got wrong first, each measured rather than reasoned:

    **One clock for the whole run.** The first version built a second
    `_Progress` once the recording's length was known, which restarted the
    clock: the decode had cost 1.3 s and the new clock had seen none of it,
    so the ratio came out tiny and the bar reported **7.9 s left with forty
    to go**. The length arrives late and is LEARNED, keeping the clock and
    everything already charged to it.

    **Only the COMPUTE stages may calibrate.** The second version let any
    finished stage set the scale, and on a 321 s song the decode ran in 0.8 s
    against a 1.6 s forecast -- so the bar extrapolated "twice as fast as
    predicted" onto the eight networks and promised **21 s of a 45 s run**.
    Reading a file and running a BLSTM are not the same machine. The decode
    is charged as a known cost and taken out of both sides of the ratio;
    everything calibrated against is arithmetic, and the spectrogram stage
    alone predicted the rest to within 1 % on both songs measured.

    **The spans are this run's own.** A fixed table put the DBN at the last
    16 % of the bar, which is right for a 130 BPM song and wrong for a 65 BPM
    one, where it is nearly half the wait -- so the bar stood still at 84 %
    for 23 seconds. They are divided by what each stage is forecast to cost.
    """

    def __init__(self, report) -> None:
        self._report = report
        self._audio_s = 0.0
        self._costs: dict[str, float] = {}
        self._spans: dict[str, tuple[float, float]] = {}
        self._compute_total = 0.0
        self._compute_spent = 0.0
        self._fixed_spent = 0.0
        self._fixed_actual = 0.0
        self._started = time.perf_counter()
        self._known = False

    def learn(self, audio_s: float, resample: bool, beats_per_bar: int,
              band: tuple[float, float]) -> None:
        """Set what this run is, which is only known once the file is read."""
        self._audio_s = max(0.0, audio_s)
        self._costs = _stage_costs(audio_s, resample, beats_per_bar, band)
        work = sum(self._costs.values())
        self._compute_total = work - self._costs["decode"]
        at = DOWNLOAD_SPAN
        self._spans = {"download": (0.0, DOWNLOAD_SPAN)}
        for stage in ("decode", "features", "nets", "dbn"):
            share = (self._costs[stage] / work) if work > 0 else 0.25
            width = (1.0 - DOWNLOAD_SPAN) * share
            self._spans[stage] = (at, at + width)
            at += width
        self._known = True

    def _left(self) -> float:
        """Seconds remaining, from the compute stages that really ran.

        **Zero means there is no forecast**, which is every frame before the
        recording has been decoded -- a countdown reading "0 s left" with
        forty seconds to go is worse than no countdown at all, so the caller
        says nothing at zero.

        It returned `None` for that for a day, and the app died on it at the
        first report: the line that draws the countdown compares against 0.0,
        and a source with no forecast at all already passes 0.0. Two values
        meaning "say nothing" is exactly how one of them goes unhandled --
        and the tests could not see it, because they stub `track` out, so the
        real forecaster never ran against the real caller.
        """
        if not self._known or self._compute_total <= 0:
            return 0.0
        scale = 1.0
        if self._compute_spent > 0.05:
            elapsed = time.perf_counter() - self._started - self._fixed_actual
            # One stage is a thin basis for a scale, so it is bounded: a
            # pathological first read must not promise ten minutes.
            scale = min(8.0, max(0.2, elapsed / self._compute_spent))
        left = (self._compute_total - self._compute_spent) * scale
        left += max(0.0, self._costs.get("decode", 0.0) - self._fixed_spent)
        return max(0.0, left)

    def say(self, stage: str, what: str, within: float = 1.0) -> None:
        """Report a position inside `stage` (0..1 of its own span)."""
        lo, hi = self._spans.get(stage, (0.0, DOWNLOAD_SPAN))
        frac = lo + (hi - lo) * min(1.0, max(0.0, within))
        if self._report is None:
            return
        if self._report(frac, what, self._left()) is False:
            raise Cancelled()

    def did_compute(self, stage: str, part: float = 1.0) -> None:
        """Charge the forecast for arithmetic that has now finished."""
        self._compute_spent += self._costs.get(stage, 0.0) * part

    def did_read(self, actual: float) -> None:
        """Charge the decode, which is I/O rather than arithmetic."""
        self._fixed_spent += self._costs.get("decode", 0.0)
        self._fixed_actual += max(0.0, actual)


def _load_audio(path: str | Path) -> tuple[np.ndarray, int]:
    """The recording as 44.1 kHz mono float32, and the rate it arrived at.

    **The rate is not negotiable and claiming it is not enough.** The
    networks' own input is a spectrogram framed at `FPS` of 44100 Hz, and
    `SignalProcessor` fed a plain array merely RECORDS the rate it is handed
    -- it does not resample. So handing it 48 kHz samples labelled 44100
    (which is what a Windows or CoreAudio device at its own rate decodes to)
    makes every time it reports **8.8 % wrong, silently**, which is the one
    way this whole module could fail while looking like it worked. The
    resampler is the app's own windowed sinc, the one
    `tools/check_resampler.py` measures at 88-106 dB below 18 kHz.

    The rate comes back so the caller can say whether a resample happened:
    it is 3 % of the forecast, and it is the one stage that is not always
    there.
    """
    from pickhero.audio import autosync, timestretch

    samples, rate = autosync.decode(path)
    if rate != 44100 and rate > 0 and len(samples):
        out_n = int(round(len(samples) * 44100.0 / rate))
        # pylint: disable=protected-access
        samples = timestretch._resample(samples, rate / 44100.0, out_n)
    return np.ascontiguousarray(samples, dtype=np.float32), rate


def _features(samples: np.ndarray) -> np.ndarray:
    """The three-resolution spectrogram stack the networks were trained on.

    Spelled out rather than taken from `RNNDownBeatProcessor`, because that
    processor welds the eight networks into one opaque call -- and eight
    opaque seconds each is the whole reason this module exists: a measurement
    that cannot say how far along it is reads as a hang.
    """
    from madmom_infer.audio.signal import (FramedSignalProcessor, Signal)
    from madmom_infer.audio.spectrogram import (
        FilteredSpectrogramProcessor, LogarithmicSpectrogramProcessor,
        SpectrogramDifferenceProcessor)
    from madmom_infer.audio.stft import ShortTimeFourierTransformProcessor
    from madmom_infer.processors import ParallelProcessor, SequentialProcessor

    multi = ParallelProcessor([])
    for frame_size, bands in zip((1024, 2048, 4096), (3, 6, 12)):
        multi.append(SequentialProcessor((
            FramedSignalProcessor(frame_size=frame_size, fps=FPS),
            ShortTimeFourierTransformProcessor(),
            FilteredSpectrogramProcessor(num_bands=bands, fmin=30, fmax=17000,
                                         norm_filters=True),
            LogarithmicSpectrogramProcessor(mul=1, add=1),
            SpectrogramDifferenceProcessor(diff_ratio=0.5, positive_diffs=True,
                                           stack_diffs=np.hstack))))
    pre = SequentialProcessor((multi, np.hstack))
    return pre(Signal(samples, sample_rate=44100, num_channels=1))


def _activations(features: np.ndarray, prog: _Progress | None) -> np.ndarray:
    """Average the eight networks, reporting after each one.

    `NeuralNetworkEnsemble` runs them in a `ParallelProcessor` and averages,
    which is the same arithmetic and gives nothing to report from. Loading
    them individually is what turns thirty opaque seconds into eight steps
    -- and it is also the only place a cancelled measurement can be noticed,
    since the DBN below is one call that cannot be interrupted.
    """
    from madmom_infer.ml.nn import NeuralNetwork
    from madmom_infer.models import downbeats_blstm

    files = downbeats_blstm()
    total = np.zeros((features.shape[0], 3), dtype=np.float64)
    for i, path in enumerate(files):
        net = NeuralNetwork.load(path)
        total += net(features)
        if prog is not None:
            prog.did_compute("nets", 1.0 / NETS)
            prog.say("nets", f"tracking the beat (net {i + 1} of {NETS})",
                     (i + 1) / float(NETS))
    # The networks answer [non-beat, beat, downbeat] and the DBN wants the
    # last two, which is what `RNNDownBeatProcessor`'s own final step does.
    return np.delete(total / len(files), obj=0, axis=1)


def _fetch_weights(prog: _Progress | None) -> None:
    """Make sure the weights are here, saying so while they arrive.

    3.2 MB is a few seconds on a good line and a minute on a bad one, once
    per machine -- and a silent minute at 0 % is the fault this file has a
    chapter about.
    """
    if weights_cached():
        return
    from madmom_infer import models

    files = models._DOWNBEATS_BLSTM_FILES  # pylint: disable=protected-access
    for i, one in enumerate(files):
        models.download(one)
        if prog is not None:
            prog.say("download",
                     f"fetching the beat model ({i + 1} of {len(files)})",
                     (i + 1) / float(len(files)))


def track(audio_path: str | Path, timeline: Timeline,
          progress: Callable[[float, str, float], bool] | None = None,
          tab_path: str | Path | None = None,
          use_cache: bool = True) -> Tracked:
    """Track this recording's bar times, constrained by the tab.

    `progress(fraction, what, seconds_left)` is called as it goes and may
    return False to abandon the run, which raises `Cancelled` -- the same
    exception `autosync` raises, so a caller already handling one handles
    both.
    """
    audio_path = Path(audio_path)
    cache = cache_path(tab_path)
    if use_cache:
        found = read_cache(cache, audio_path)
        if found is not None:
            return found

    missing = available()
    if missing:
        raise RuntimeError(missing)

    started = time.perf_counter()
    prog: _Progress | None = None
    if progress is not None:
        prog = _Progress(progress)
        prog.say("download", "reading the recording", 1.0)

    _fetch_weights(prog)
    read_started = time.perf_counter()
    samples, src_rate = _load_audio(audio_path)
    audio_s = len(samples) / 44100.0
    # Before the forecast, because the DBN's cost is the tempo band's and the
    # band comes from the tab (and from this recording's length).
    con = constraints(timeline, audio_s)
    if prog is not None:
        # Learned rather than re-measured: the clock has been running since
        # before the decode and the decode is now charged to it, so the
        # countdown's very first number is already calibrated.
        prog.learn(audio_s, src_rate != 44100, con.beats_per_bar,
                   con.bpm_band)
        prog.did_read(time.perf_counter() - read_started)
        prog.say("decode", "reading the recording", 1.0)

    features = _features(samples)
    if prog is not None:
        prog.did_compute("features")
        prog.say("features", "tracking the beat", 1.0)

    act = _activations(features, prog)

    if prog is not None:
        prog.say("dbn", "finding the bar lines", 0.0)
    from madmom_infer.features.downbeats import DBNDownBeatTrackingProcessor

    dbn = DBNDownBeatTrackingProcessor(
        beats_per_bar=[con.beats_per_bar],
        min_bpm=con.bpm_band[0], max_bpm=con.bpm_band[1], fps=FPS)
    beats = dbn(act)
    if prog is not None:
        prog.did_compute("dbn")
        prog.say("dbn", "finding the bar lines", 1.0)

    bars = beats[beats[:, 1] == 1][:, 0] if len(beats) else np.empty(0)
    tracked = Tracked(
        bar_times=tuple(float(t) for t in bars),
        beat_times=tuple(float(t) for t in beats[:, 0]) if len(beats) else (),
        beats_per_bar=con.beats_per_bar, bpm_band=con.bpm_band,
        audio_s=audio_s, took_s=time.perf_counter() - started,
        bars_written=con.bars_written)
    if use_cache:
        write_cache(cache, audio_path, tracked)
    return tracked


# ---------------------------------------------------------------------------
# the cache, so it is once per song
# ---------------------------------------------------------------------------
CACHE_SUFFIX = ".downbeats.json"


def cache_path(tab_path: str | Path | None) -> Path | None:
    """`<tab stem>.downbeats.json`, beside the tab.

    Same folder, same stem, built the same way `songsterr.cache_path` builds
    the bar map's -- the rule the bar map, the recording and the sidecar all
    follow, so copying the songs folder to the other laptop carries forty
    seconds of arithmetic with it. One convention rather than two, which is
    the whole reason it is spelled this way: a single `with_suffix` would
    give the same answer here (it replaces only the last suffix), but the
    `with_suffix("").with_suffix(...)` this was first written as does NOT --
    it cached `foo.bar.gp` as `foo.downbeats.json`, under the same name a
    different song would take.
    """
    if tab_path is None:
        return None
    tab = Path(tab_path)
    return tab.with_name(tab.stem + CACHE_SUFFIX)


def read_cache(path: Path | None, audio_path: Path) -> Tracked | None:
    """A track computed earlier for THIS recording, or None.

    Never raises: an unreadable cache is a track to compute again, and a
    forty-second measurement is not worth losing a song over.
    """
    if path is None or not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if int(data.get("version", 0)) != CACHE_VERSION:
            return None
        if data.get("recording") != audio_path.name:
            return None
        # Size, NOT the modification time. A recording copied from the other
        # laptop keeps its size and gets a new mtime, and re-spending forty
        # seconds because a file was copied is the opposite of what a cache
        # beside the tab is for. A different rip has a different size.
        if int(data.get("recording_bytes", -1)) != audio_path.stat().st_size:
            return None
        bars = tuple(float(t) for t in data["bars"])
        beats = tuple(float(t) for t in data.get("beats", ()))
        if len(bars) < 2:
            return None
        band = data.get("bpm_band") or (0.0, 0.0)
        return Tracked(
            bar_times=bars, beat_times=beats,
            beats_per_bar=int(data.get("beats_per_bar", 4)),
            bpm_band=(float(band[0]), float(band[1])),
            audio_s=float(data.get("audio_s", 0.0)),
            took_s=float(data.get("took_s", 0.0)),
            bars_written=int(data.get("bars_written", 0)),
            from_cache=True)
    except Exception:
        return None


def write_cache(path: Path | None, audio_path: Path,
                tracked: Tracked) -> None:
    """Store the track beside the tab. Never raises, for the same reason."""
    if path is None or len(tracked.bar_times) < 2:
        return
    try:
        path.write_text(json.dumps({
            "version": CACHE_VERSION,
            "recording": audio_path.name,
            "recording_bytes": audio_path.stat().st_size,
            "beats_per_bar": tracked.beats_per_bar,
            "bpm_band": list(tracked.bpm_band),
            "audio_s": round(tracked.audio_s, 3),
            "took_s": round(tracked.took_s, 2),
            "bars_written": tracked.bars_written,
            "bars": [round(t, 4) for t in tracked.bar_times],
            "beats": [round(t, 4) for t in tracked.beat_times],
        }, indent=1), encoding="utf-8")
    except Exception:
        pass
