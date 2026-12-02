"""Find the places where the tab and the recording agree, by listening.

Setting sync points by hand works and is what the other tools ask for -- Go
PlayAlong says two to five is usually enough -- but five points per song,
placed by ear, is a chore before every song rather than after the first. The
measurement that finds them already existed here as a diagnostic
(`tools/check_song_sync.py`); this is the same measurement with its answer
handed to the app instead of printed.

**Chroma, not onsets.** Note attacks do not survive a dense mix: matching them
put 133 of 343 strikes on the grid and the best offset jumped between -39 s and
+37 s at constant confidence. Comparing pitch-class energy instead gives a
smooth curve with residuals under 0.4 s.

**A pop song rhymes with itself**, so a lag search always finds something. A
window whose best lag beats its nearest rival by too little is dropped and
counted rather than averaged into a trend it would poison; and what survives
is fitted robustly, so an outlier that gets through cannot move the answer.
Nothing pretends to identify an outlier in advance.

**The points that come out are all measured.** The curve is thinned by
dropping the ones the straight line between their neighbours already predicts
to within `SIMPLIFY_MS` -- so what is stored is the fewest MEASURED places
that reproduce the measurement, not a model of it.
"""

from __future__ import annotations

from bisect import bisect_left
from pathlib import Path
from typing import Callable, Iterable, NamedTuple, Sequence

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

from pickhero.tabs.timeline import Timeline

# The analysis frame. 8192 at 44.1 kHz is 186 ms -- long enough to resolve a
# bass note's pitch class, short enough that a chord change is not smeared.
FRAME = 8192
HOP = 2048
# Windows this long are compared against the recording: long enough to carry a
# phrase, short enough that a real drift shows as a slope rather than a blur.
WINDOW_S = 20.0
STEP_S = 6.0
# How far the recording may be from where the tab says. Eight minutes would be
# the offset range the app allows, but a search that wide over a song that
# rhymes with itself is mostly a way of finding the wrong chorus; the manual
# offset is there for a tab that covers only the solo.
MAX_LAG_S = 40.0
# How far from the best lag a rival has to be to count as a rival at all.
RUNNER_UP_GUARD_S = 5.0
# A window whose best lag beats its rival by less than this is the song
# rhyming with itself. Fitted on the player's own files, where the good
# windows clear 0.03 and the three that matched the wrong chorus do not.
MIN_MARGIN = 0.012
# The CEILING on how far a window may sit from the fitted line, not the
# threshold itself. It was fitted against a wrong-chorus match, which lands 14
# to 28 s away -- so it is three seconds wide, and blind to a spike of one.
OUTLIER_S = 3.0
# The threshold is the scatter the SONG shows, because that is the only thing
# that says what a disagreement is. Bad Omens' "Like a Villain": nine of its
# twelve stored points sit within 52 ms of the fitted line (MAD 44 ms) and
# three are spikes of 175, 561 and 1349 ms -- 4, 13 and 31 times that scatter,
# and every one of them comfortably inside three seconds. Each poisons the two
# sections around it: the map then implies +22 %, -7.3 % and +9.3 %, one of
# them clamped at MAX_RATE, and the picture jumps by up to 1.35 s. Dropping
# the three brings the map's worst error from 1352 ms to 52 ms. The factor has
# to keep 52 ms and drop 175 ms, so anything from 1.2 to 4.0 works and 3.0 is
# the middle of what was measured.
SPIKE_FACTOR = 3.0
# ...and never rejects a reading nobody could see. 100 ms is where picture and
# sound stop reading as one event, and it is what keeps a song whose windows
# agree almost exactly from throwing away the one that agrees least.
SPIKE_FLOOR_S = 0.1
# How fast a recording of the same performance may run against the tab. The
# measured mismatch on a real song is about 1 %; this is five times that, and
# still nowhere near what a wrong match implies. Without a bound, a staircase
# of windows that each matched the WRONG repeat of a riff -- Godsmack's Awake
# stepped -17.9 s to +10.9 s in plateaus 8 s apart -- fits a straight line at
# -12 % perfectly, so the outlier filter finds nothing to drop and every one
# of them is stored as a sync point.
MAX_DRIFT_RATE = 0.05
# Two windows closer together than this cannot say anything about a rate: the
# offset moves in fractions of a second and the noise is comparable.
MIN_SLOPE_SPAN_S = 30.0
# A point the line between its neighbours already predicts this well is not
# worth storing. 25 ms is a quarter of the 100 ms where picture and sound
# stop reading as one event.
SIMPLIFY_MS = 25.0
# Two bar maps that never disagree by this much are ONE map: 100 ms is where
# picture and sound stop reading as one event, so a candidate within it of one
# already kept cannot place the picture anywhere a player could see. Songsterr
# writes its points to two decimals, and its re-uploads of one transcription
# differ from each other by exactly that 10 ms grid -- 28 of the 32 on the
# player's "Can't Stop", every pair of them within 10 ms. Measured on two real
# songs, the count sits on a PLATEAU from 25 ms to 100 ms (5 and 8 candidates
# either way) and only falls further at 250, where genuinely different maps
# start being merged. So the value is the reasoned end of a plateau rather
# than a number fitted to one song.
SAME_MAP_MS = 100.0
# Below this many usable windows there is no curve, only noise.
MIN_WINDOWS = 3
# A jump between two NEIGHBOURING windows that no drift can explain. They sit
# STEP_S apart and the fastest drift allowed is MAX_DRIFT_RATE, so drift can
# move them by at most 0.3 s; a second is three times that. Above it the tab
# and the recording are not the same piece of music at that moment -- a
# repeat one of them does not play, a bar the transcriber added, or a window
# that matched the wrong chorus. Measured on the player's own files: Godsmack
# jumps 13.1 s between 1:06 and 1:36, and What's Up swings +9.9, -34.4, -6.2,
# +21.1 across five windows.
BREAK_S = 1.0
# What a stretch between two breaks has to be before a line is fitted to it.
# Below this it is noise pretending to be a section: What's Up produces
# twenty "sections" of one window each, and a map built from those is worse
# than no map at all, because it looks measured.
MIN_SECTION_WINDOWS = 4
MIN_SECTION_S = 30.0
# What share of a song's windows has to survive before the answer is worth
# storing. Fitted on the three songs to hand and nothing more: Bon Jovi keeps
# 32 of 42 (76 %), Godsmack 29 of 47 (62 %), and What's Up -- four chords
# repeated for four minutes, where the windows match +9.9, -34.4, -6.2 and
# +21.1 s -- keeps 5 of 41 (12 %). A third is the gap between them. Below it
# the map is not thin, it is WRONG: What's Up's came out at -3.02 % drift and
# 5.1 s of correction, and it looked exactly as measured as the good ones.
MIN_USABLE_SHARE = 1.0 / 3.0
# How far the tab and the recording may differ in LENGTH before they are not
# the same transcription at all. Measured on the player's own files: his old
# Thunder tab is 6:21 at 156 BPM in 248 bars against a 4:40 recording -- 36 %
# apart -- and his new one is 4:40 in 91 bars at 78 BPM, matching to a tenth
# of a second. No offset, rate or map can bridge the first, and a whole
# session was spent on its sync before anyone compared the two numbers. Ten
# per cent is far outside the 5 % the drift model allows, so nothing this
# rejects could have been fitted anyway.
MAX_LENGTH_MISMATCH = 0.10
# How far the written tempo must be out before saying so is worth a line.
# NOT the same question as MAX_LENGTH_MISMATCH, which is where a tab stops
# being a transcription of this recording at all. This is where the number
# the player would type into Guitar Pro stops being the number already in
# the file: the suggestion is printed as whole BPM, so under about two per
# cent it rounds to what is written there and the line would name the value
# it is complaining about. 2 % of 140 BPM is 2.8, of 65 BPM is 1.3.
TEMPO_GAP_FLOOR = 0.02
# How far a window may sit from the constant before it is not agreeing with a
# made per-bar map. Wider than the map's own error -- measured at 80 to 92 ms
# median against the player's Thunder recording -- and far narrower than a
# wrong chorus, which is tens of seconds.
BAR_MAP_AGREE_S = 3.0
# How big a break has to be before it is music one of them has not got.
#
# NOT fitted -- reasoned, and it is the one threshold here that needs no
# recording to justify: music cannot be missing by two thirds of a bar. What
# a tab holds and a recording does not is a WHOLE number of bars, so anything
# under one is the break test firing on a reading at a section edge, and
# "0.7 bars are missing" sends the player looking for something that is not
# there.
#
# Measured on the player's own Dry County, where it separates the two cleanly:
# 5:21 is 0.69 bars, 8:45 is 0.63, and the one that matters -- 5:27 to 7:15 --
# is 6.88. The five other songs with a recording on this machine report no
# break at all, and Godsmack reports three of 3.9 to 6.0 bars, which is the
# case the WORDING has to cover rather than the threshold (see `Break.real`).
MIN_BREAK_BARS = 1.0

# --- Is this stretch of the tab in the recording's KEY? ------------------
#
# "Das ist der einzige Song bei dem der Anfang 7-7-6-0 komplett schraeg
# klingt" -- and the arithmetic to answer it was already here. The chroma of
# both sides is computed for the lag search; rotating the tab's twelve pitch
# classes and asking which rotation fits is a dozen more dot products.
#
# Measured on the player's own Carol Of The Bells, whose first ten bars were
# transcribed a whole tone low, against the SAME recording read with the
# corrected tab -- a pair of controls that differ by exactly the fault:
#
#     the fault      0-20 s, +2 semitones, 3 windows, margin 0.067
#     the corrected  nothing, anywhere
#
# and six other songs with a recording on this machine: nothing, anywhere.
#
# **The alignment is what gives this any discrimination at all, and that was
# worth measuring before it was built.** Comparing pitch-class HISTOGRAMS
# over a stretch -- no lag, no time detail -- reads the fault three times as
# strongly (margin 0.549) and is useless: Born To Be My Baby then reports 26
# of its 45 windows a fifth out, and Thunder 14 of 45 a tone out. A chord
# progression's pitch classes are nearly invariant under a rotation round the
# circle of fifths; only the TIMES tell one key from another.
KEY_WINDOW_S = 10.0
KEY_STEP_S = 5.0
# How far the lag may be from what the map says. The question is "at the
# place the map puts it, is this stretch in the recording's key" -- so a free
# search is not a wider version of this, it is a different question, and it
# measures worse: the fault's margin falls from 0.154 to 0.065 because
# rotation 0 finds a spurious match of its own somewhere else in the song.
KEY_LAG_S = 2.0
# TWO filters, answering two different questions -- and neither alone is
# enough, which is what makes both load-bearing.
#
# A RUN, because one window preferring another key is the song rhyming with
# itself: Godsmack has a pair at +7 whose margin is 0.085, above anything
# this fault produces, and it is two windows in a five-minute song.
KEY_MIN_WINDOWS = 3
# A MARGIN over the runner-up, because a run of weak readings is the chroma
# having nothing to say: Godsmack also has five consecutive windows agreeing
# on +4 at a margin of 0.006. The window is 0.017 (the worst thing rejected)
# to 0.062 (the weakest window of the fault's own run).
KEY_MARGIN = 0.035


def decode(path: str | Path, samplerate: int = 44100) -> tuple[np.ndarray, int]:
    """The whole recording as mono float32, through SDL.

    The same decoder the app plays it with, so a file this can read is a file
    the app can play and the other way round.
    """
    import pygame
    started = not pygame.mixer.get_init()
    if started:
        import os
        # No speakers are wanted here -- this only reads a file -- so SDL is
        # asked for the dummy driver, and only where the player has not named
        # one of their own.
        #
        # It is PUT BACK afterwards, which the first version did not do.
        # `SDL_AUDIODRIVER` is read from the environment at EVERY
        # `mixer.init()` in the process (measured: a second init with the
        # variable changed opens the other driver), so a decode that happened
        # before the mixer was open left the whole session on the dummy driver
        # -- every backing track, every click and every recording silent from
        # then on, with nothing anywhere to say why. The app opens the mixer
        # at song load now, so the window is narrow; a window that silences
        # the app for good is not one to leave standing.
        added = "SDL_AUDIODRIVER" not in os.environ
        if added:
            os.environ["SDL_AUDIODRIVER"] = "dummy"
        try:
            pygame.mixer.init(frequency=samplerate, size=-16, channels=2)
        finally:
            if added:
                os.environ.pop("SDL_AUDIODRIVER", None)
    rate = pygame.mixer.get_init()[0]
    try:
        arr = pygame.sndarray.array(
            pygame.mixer.Sound(str(path))).astype(np.float32) / 32768.0
    finally:
        if started:
            pygame.mixer.quit()
    if arr.ndim > 1:
        arr = arr.mean(axis=1)
    return arr, rate


def _class_matrix(samplerate: int) -> np.ndarray:
    """(12, bins): which pitch class each FFT bin belongs to.

    A matrix rather than twelve masked sums per frame -- the same arithmetic,
    and it is what makes this fast enough to run while the player waits.
    """
    freqs = np.fft.rfftfreq(FRAME, 1.0 / samplerate)
    midi = np.full(len(freqs), -1.0)
    audible = freqs > 25
    midi[audible] = np.round(12 * np.log2(freqs[audible] / 440.0) + 69)
    # E1 to E7: below is rumble, above is mostly cymbals and air.
    klass = np.where((midi >= 28) & (midi <= 100), midi % 12, -1)
    out = np.zeros((12, len(freqs)), dtype=np.float32)
    for k in range(12):
        out[k, klass == k] = 1.0
    return out


def chroma_of_audio(samples: np.ndarray, samplerate: int,
                    progress: Callable[[float], bool] | None = None,
                    ) -> tuple[np.ndarray, float]:
    """Pitch-class energy over time, and how many rows there are per second."""
    frames = max(0, (len(samples) - FRAME) // HOP)
    matrix = _class_matrix(samplerate)
    window = np.hanning(FRAME).astype(np.float32)
    out = np.zeros((frames, 12), dtype=np.float32)
    # In blocks, so one rfft call covers a second of audio rather than a frame
    # of it, and so the progress line moves.
    block = 256
    for start in range(0, frames, block):
        stop = min(frames, start + block)
        rows = np.lib.stride_tricks.sliding_window_view(
            samples, FRAME)[start * HOP:stop * HOP:HOP]
        mag = np.abs(np.fft.rfft(rows * window, axis=1))
        out[start:stop] = mag @ matrix.T
        if progress is not None and progress(stop / max(1, frames)) is False:
            raise Cancelled()
    out /= (out.sum(axis=1, keepdims=True) + 1e-9)
    return out, samplerate / HOP


# An analysis frame covers FRAME samples but is indexed by its FIRST one, so
# the recording's chroma reports every event half a frame early -- 93 ms at
# 44.1 kHz, against the 100 ms this whole feature exists to get under. The
# tab's chroma has no such window, so the two sides do not describe the same
# stretch of time and the answer comes out biased. Measured on a synthesised
# recording with NO drift at all -- a control that must read zero -- the bias
# was +50 ms with a scatter of only 10 ms: a shift, not noise.
FRAME_CENTRE_ROWS = FRAME / (2.0 * HOP)


def chroma_of_timeline(timeline: Timeline, fps: float) -> np.ndarray:
    """The tab as the same twelve bins.

    Every written note, at the moment the app itself will play it -- so this
    is measured against the app's own clock rather than against a re-reading
    of the file.
    """
    notes = [(n.timestamp_ms / 1000.0, max(n.duration_ms / 1000.0, 0.15),
              n.midi_note) for n in timeline.notes]
    if not notes:
        return np.zeros((0, 12), dtype=np.float32)
    span = max(t + d for t, d, _ in notes)
    out = np.zeros((int(span * fps) + 50, 12), dtype=np.float32)
    for start, duration, midi in notes:
        a = int(start * fps)
        b = min(len(out), int((start + duration) * fps))
        if 0 <= a < b:
            out[a:b, midi % 12] += 1.0
    # Smeared over the same span the recording's analysis window covers, so
    # both sides answer for the same stretch of time. Without it the sharp
    # tab and the smeared recording line up at whatever the music's own
    # envelope happens to favour.
    span = max(1, int(round(FRAME / HOP)))
    if span > 1:
        window = np.hanning(span + 2)[1:-1].astype(np.float32)
        window /= window.sum()
        padded = np.pad(out, ((span, span), (0, 0)), mode="edge")
        out = np.stack([np.convolve(padded[:, k], window, mode="same")
                        for k in range(12)], axis=1)[span:-span]
    out /= (out.sum(axis=1, keepdims=True) + 1e-9)
    return out


def chroma_of_tab_file(path: str | Path, fps: float) -> np.ndarray:
    """Every pitched track of the file, as one set of bins.

    A recording is the whole band, so aligning one guitar track against it
    throws away most of what is there to match. Percussion is left out: a
    drum kit has no pitch classes, only noise spread over all twelve.
    """
    from pickhero.tabs.loader import list_tracks, load_gp_file

    merged: list[Timeline] = []
    for info in list_tracks(Path(path)):
        if info.get("is_percussion"):
            continue
        try:
            merged.append(load_gp_file(Path(path), track_index=info["index"]))
        except Exception:                       # a track that will not parse
            continue
    if not merged:
        return np.zeros((0, 12), dtype=np.float32)
    notes = [note for timeline in merged for note in timeline.notes]
    return chroma_of_timeline(
        Timeline(notes, merged[0].metadata, measures=merged[0].measures), fps)


def _norm(a: np.ndarray) -> np.ndarray:
    a = a - a.mean(axis=0, keepdims=True)
    return a / (np.linalg.norm(a, axis=0, keepdims=True) + 1e-9)


def _refine(lags: np.ndarray, scores: np.ndarray, best: int) -> float:
    """The peak between two frames, by a parabola through three scores.

    Without this the answer can only ever be a whole frame -- 46 ms at
    44.1 kHz, and 186 ms at the rate a stretched copy is analysed. Measured
    on a synthesised recording with a known drift, that quantisation alone
    left a 228 ms staircase, which is twice the 100 ms this whole feature
    exists to get under. The correlation peak is smooth, so its top is worth
    asking for.
    """
    if best <= 0 or best >= len(scores) - 1:
        return float(lags[best])
    a, b, c = float(scores[best - 1]), float(scores[best]), float(scores[best + 1])
    bottom = a - 2.0 * b + c
    if bottom >= 0:                    # not a peak; take the sample itself
        return float(lags[best])
    shift = 0.5 * (a - c) / bottom
    if abs(shift) > 1.0:
        return float(lags[best])
    step = float(lags[best + 1] - lags[best])
    return float(lags[best]) + shift * step


def _window_scales(rec: np.ndarray, width: int) -> np.ndarray:
    """1 / (the norm `_norm` would divide by), for EVERY window of the
    recording, from two cumulative sums.

    `_norm` centres and scales each pitch class over the window it is given,
    so the divisor depends on where the window sits -- but it is only a sum
    and a sum of squares, and both come off a cumulative sum of the whole
    recording in one pass. Computed once per call and read for all 1722 lags
    of all 41 windows.
    """
    ones = np.zeros((1, rec.shape[1]), dtype=np.float64)
    c1 = np.concatenate([ones, np.cumsum(rec, axis=0, dtype=np.float64)])
    c2 = np.concatenate([ones, np.cumsum(np.square(rec, dtype=np.float64),
                                         axis=0)])
    n = max(0, len(rec) - width + 1)
    total = c1[width:width + n] - c1[:n]
    squares = c2[width:width + n] - c2[:n]
    spread = squares - total * total / width
    return 1.0 / (np.sqrt(np.maximum(spread, 0.0)) + 1e-9)


def _lag_scores(seg: np.ndarray, windows: np.ndarray, scale: np.ndarray,
                start: int, max_lag: int, last: int
                ) -> tuple[np.ndarray, np.ndarray]:
    """Every lag's score at once, which is the same arithmetic without the
    Python loop that used to run 70 602 times per candidate map.

    `seg` is centred per pitch class by `_norm`, so `sum_t seg[t, p] == 0` and
    the window's own MEAN cancels out of the dot product entirely. What is
    left is a cross-correlation over the raw recording, divided by the norm
    `_window_scales` already has:

        score(L) = sum_p ( sum_t seg[t, p] * rec[start + L + t, p] )
                   * scale[start + L, p] / 12

    Measured on the player's "Can't Stop": **2.4 s a candidate to 0.15 s**,
    the lag it picks identical to within 0.1 ms and the margin to 6e-5 --
    float rounding, against a 25 ms simplification tolerance and the 100 ms
    this whole feature exists to get under.

    And the shape of the cost matters as much as its size: the loop it
    replaces held the GIL for 70 602 tiny numpy calls, on a WORKER thread
    beside a game loop drawing at 60 Hz. One einsum releases it.
    """
    lo, hi = max(0, start - max_lag), min(last, start + max_lag - 1)
    if hi < lo:
        return np.empty(0), np.empty(0)
    # (lags, 12) -- einsum walks the strided view rather than copying it:
    # measured at 3.7 MB of peak allocation for a four-minute song.
    dots = np.einsum('lpt,tp->lp', windows[lo:hi + 1], seg)
    scores = (dots * scale[lo:hi + 1]).sum(axis=1) / 12
    return np.arange(lo - start, hi - start + 1), scores


class Cancelled(RuntimeError):
    """The measurement was abandoned because nobody wants it any more."""


def drift_curve(tab: np.ndarray, rec: np.ndarray, fps: float,
                progress: Callable[[float], bool] | None = None,
                ) -> list[tuple[float, float, float]]:
    """(tab seconds, lag seconds, margin) per window.

    The lag is where in the RECORDING this window of the tab was found, so a
    positive lag means the recording says it later than the tab does. The
    margin is how far the winner beat its nearest rival, which is the only
    thing that separates a reading from the song rhyming with itself.
    """
    width, step = int(WINDOW_S * fps), int(STEP_S * fps)
    max_lag, guard = int(MAX_LAG_S * fps), int(RUNNER_UP_GUARD_S * fps)
    starts = list(range(0, max(0, len(tab) - width), step))
    rows: list[tuple[float, float, float]] = []
    if not starts or len(rec) < width:
        # A recording shorter than one window has no valid lag at all, which
        # the loop this replaced expressed by simply appending nothing --
        # `sliding_window_view` says it by raising. Found by the test that
        # pins the two against each other, which is what it is for.
        return rows
    scale = _window_scales(rec, width)
    windows = sliding_window_view(rec, width, axis=0)
    for done, start in enumerate(starts):
        seg = _norm(tab[start:start + width])
        lags_a, scores_a = _lag_scores(seg, windows, scale, start, max_lag,
                                       len(rec) - width)
        if not len(scores_a):
            continue
        best = int(np.argmax(scores_a))
        far = np.abs(lags_a - lags_a[best]) > guard
        runner = float(scores_a[far].max()) if far.any() else -1.0
        rows.append((start / fps,
                     (_refine(lags_a, scores_a, best)
                      + FRAME_CENTRE_ROWS) / fps,
                     float(scores_a[best]) - runner))
        if progress is not None and progress((done + 1) / len(starts)) is False:
            raise Cancelled()
    return rows


class KeyGap(NamedTuple):
    """A stretch of the tab that is not in the recording's key.

    `semitones` is how far the tab sits BELOW the recording, so +2 means the
    written notes are a whole tone low and moving them up by two fixes it.
    Spelled the short way round the circle, so eleven semitones up is -1.
    """

    from_s: float
    to_s: float
    semitones: int
    margin: float
    windows: int


def key_check(tab: np.ndarray, rec: np.ndarray, fps: float,
              rows: Sequence[tuple[float, float, float]]) -> list[KeyGap]:
    """Which stretches of this tab are written in another key.

    A key difference is a rotation of the twelve pitch classes, so the test
    is the lag search's own arithmetic run at all twelve -- at the lag the
    MAP already found, within `KEY_LAG_S`, because the question is about the
    place the map puts this stretch and not about where else in the song it
    might fit.

    What comes back is in the TAB's own seconds, which on the listening path
    is song time and on the bar-map path is the warped axis the caller
    knows how to convert.

    The windows are shorter than the lag search's (`KEY_WINDOW_S` against
    `WINDOW_S`): this one does not have to pin a lag to a tenth of a second,
    and a window long enough for that straddles the bar line where the key
    changes. Measured on the fault this was built for, the reading goes from
    one window at 12 s to a run of three at 10 s.
    """
    kept = usable_rows(rows)
    if len(kept) < 2:
        # No map, no place to ask about. "Could not read it" and "needs no
        # correction" are different answers everywhere else here, and this
        # is the first of the two.
        return []
    xs = np.array([at for at, _ in kept])
    ys = np.array([lag for _, lag in kept])
    width = int(KEY_WINDOW_S * fps)
    step = max(1, int(KEY_STEP_S * fps))
    band = max(1, int(KEY_LAG_S * fps))
    if len(rec) < width or len(tab) < width:
        return []
    scale = _window_scales(rec, width)
    windows = sliding_window_view(rec, width, axis=0)
    read: list[tuple[float, int, float]] = []
    for start in range(0, len(tab) - width, step):
        at = start / fps
        # The window's own lag, in frames, from the map the search produced.
        # Flat outside the measured coverage, for the reason
        # `residual_at` holds a residual flat: a slope fitted elsewhere says
        # nothing about the stretch nobody could read.
        centre = int(round((float(np.interp(at, xs, ys))
                            - FRAME_CENTRE_ROWS / fps) * fps))
        best = np.full(12, -1.0)
        for rot in range(12):
            seg = _norm(np.roll(tab[start:start + width], rot, axis=1))
            _, scores = _lag_scores(seg, windows, scale, start + centre,
                                    band, len(rec) - width)
            if len(scores):
                best[rot] = float(scores.max())
        order = np.argsort(-best)
        read.append((at, int(order[0]), float(best[order[0]] - best[order[1]])))
    out: list[KeyGap] = []
    run: list[tuple[float, int, float]] = []

    def close(run):
        if len(run) < KEY_MIN_WINDOWS:
            return
        margin = max(m for _, _, m in run)
        if margin < KEY_MARGIN:
            return
        rot = run[0][1]
        out.append(KeyGap(from_s=run[0][0],
                          to_s=run[-1][0] + KEY_WINDOW_S,
                          semitones=rot if rot <= 6 else rot - 12,
                          margin=margin, windows=len(run)))

    for at, rot, margin in read:
        if rot and (not run or run[-1][1] == rot):
            run.append((at, rot, margin))
            continue
        close(run)
        run = [(at, rot, margin)] if rot else []
    close(run)
    return _joined(out)


def _joined(gaps: list[KeyGap]) -> list[KeyGap]:
    """One dissenting window does not make two faults.

    A single window reading something else breaks a run, so a forty-second
    error comes back as two stretches of it -- measured on Kid Rock with an
    injected tone, where the window at 99.9 s reads a fourth while the eight
    around it read the tone. Two lines about one fault is a panel saying the
    wrong shape of thing.

    Exactly ONE window is bridged and no more, and that falls out of the
    arithmetic rather than being chosen: the stretches either side of a
    single dissenter meet exactly (`KEY_STEP_S` is half `KEY_WINDOW_S`), so
    two dissenters leave a real hole and are left as two stretches.
    """
    out: list[KeyGap] = []
    for gap in gaps:
        last = out[-1] if out else None
        if (last is not None and last.semitones == gap.semitones
                and gap.from_s <= last.to_s + 1e-6):
            out[-1] = last._replace(to_s=gap.to_s,
                                    margin=max(last.margin, gap.margin),
                                    windows=last.windows + gap.windows)
            continue
        out.append(gap)
    return out



def _robust_line(xs: Sequence[float], ys: Sequence[float]
                 ) -> tuple[float, float]:
    """Slope and intercept of the line most windows agree on.

    Two things, and the second is what a median alone cannot do.

    The SLOPE is the median of pairwise slopes over pairs far enough apart to
    mean anything, and only over slopes a recording can actually have. A
    median is robust to a minority of wrong points; it is not robust to a
    majority, and a song that repeats produces exactly that -- whole clusters
    of windows matching the wrong repeat, each cluster consistent with the
    next, adding up to a "drift" of 12 %.

    The OFFSET is then the one the most windows sit near, not the median of
    them. Where half the readings are wrong the median lands between the two
    answers and belongs to neither; the largest agreeing group is an answer
    somebody measured.
    """
    if not xs:
        return 0.0, 0.0
    slopes = [(ys[j] - ys[i]) / (xs[j] - xs[i])
              for i in range(len(xs)) for j in range(i + 1, len(xs))
              if xs[j] - xs[i] >= MIN_SLOPE_SPAN_S]
    usable = [s for s in slopes if abs(s) <= MAX_DRIFT_RATE]
    slope = float(np.median(usable)) if usable else 0.0
    # Consensus on the offset: try the line through each reading in turn and
    # keep the one the most readings fall in with.
    offsets = [y - slope * x for x, y in zip(xs, ys)]
    best, agreed = float(np.median(offsets)), -1
    for candidate in offsets:
        count = sum(1 for o in offsets if abs(o - candidate) <= OUTLIER_S)
        if count > agreed:
            best, agreed = candidate, count
    # Centre it on the group it found, so the line sits in the middle of the
    # agreeing readings rather than on whichever one was tried first.
    inliers = [o for o in offsets if abs(o - best) <= OUTLIER_S]
    return slope, float(np.median(inliers)) if inliers else best


def spike_tolerance(residuals: Sequence[float]) -> float:
    """How far a window may sit from the line before it is not a reading.

    The scatter the song itself shows, measured as the median absolute
    residual, so it asks "does this window disagree with the others" rather
    than "is it more than N seconds out" -- which is a question only a fixed
    threshold has to answer, and which cannot be answered once for every song.

    Bounded at both ends: never below what nobody could see, never above what
    a wrong-chorus match implies.
    """
    if not residuals:
        return OUTLIER_S
    mad = float(np.median(np.abs(np.asarray(residuals, dtype=float))))
    return min(OUTLIER_S, max(SPIKE_FLOOR_S, SPIKE_FACTOR * mad))


def breaks_in(kept: Sequence[tuple[float, float]]
              ) -> list[tuple[float, float]]:
    """(when, by how much) the readings jump, in seconds.

    Not an outlier test. An outlier is one window that disagrees with the
    rest; a BREAK is the whole curve moving and staying moved, and the two
    need opposite treatment -- an outlier is dropped, a break is a place to
    stop fitting and start again.

    Told apart by what drift could do: neighbours are STEP_S apart and drift
    is bounded, so anything past that budget is not the recording running at
    a different speed, it is the two of them being different music.
    """
    out = []
    for (at, lag), (next_at, next_lag) in zip(kept, kept[1:]):
        budget = max(BREAK_S, MAX_DRIFT_RATE * (next_at - at))
        if abs(next_lag - lag) > budget:
            out.append((next_at, next_lag - lag))
    return out


class Break(NamedTuple):
    """One place the tab and the recording stop being the same music.

    `breaks_in` names the reading AFTER a break, which is all the MAP needs.
    Saying it to a player needs three more things, and each of them is the
    difference between a number and something to act on:

    - the reading BEFORE it, because the two together are how wide the
      uncertainty is -- a jump localised to two minutes is not a place
      anybody can put a sync point;
    - the size in BARS, because what a tab holds and a recording does not is
      a whole number of them;
    - which side has the music, which is the sign.
    """

    at_s: float          #: the first reading after the break, window centre
    before_s: float      #: the last reading before it, window centre
    jump_s: float        #: negative: the recording has less music here
    bars: float | None   #: how many of the tab's own bars that is
    bar_s: float | None  #: the length of one bar there

    @property
    def real(self) -> bool:
        """Whether this is music one of them has not got.

        TWO conditions, and the second was learnt the expensive way.

        A bar or more, because music cannot be missing by two thirds of one.

        And LOCALISED, because a jump measured across a stretch where nothing
        is readable is `unknown rate x gap` and proves nothing whatsoever.
        Dry County is the case: the listening reports 10.3 s between 5:27 and
        7:15 with 108 seconds of unreadable vamp in between, and that was
        written up -- in this project's own notes, and told to the player --
        as eight bars his recording has not got. Songsterr's own 241-point
        map for the same tab refutes it outright: 241 points against 241
        bars, and the BIGGEST single-bar step in it is 1.50 s where a missing
        eight bars would be 24. The whole 16.6 s is accumulated tempo, 6.6 %
        across that vamp against the 5 % the drift model allows -- just
        outside the bound, so `breaks_in` calls it a break.
        Over a gap of `2 x STEP_S` the fastest allowed drift moves the
        readings 0.6 s, which no bar of any real song is shorter than, so a
        break of one bar over that gap cannot be drift. Over a longer gap
        nobody knows what the rate was, and this refuses to guess.

        It still does NOT mean "the recording is a different edit". A tab
        whose riffs recur produces the same shape when a window matches the
        wrong repeat -- Godsmack's 3.9 bars at 3:58 is formally
        indistinguishable from 3.9 bars his rip has not got. Nothing in the
        lag curve tells those apart, so what is SAID has to name both.
        """
        return (self.bars is not None and self.bars >= MIN_BREAK_BARS
                and self.localised)

    @property
    def localised(self) -> bool:
        """Whether the two readings are neighbours.

        False when no window between them is readable -- Dry County's 108
        seconds of vamp with no landmarks. Then the jump is whatever the
        drift did across it, and `real` refuses to call it music. See there.
        """
        return self.at_s - self.before_s <= 2 * STEP_S + 1e-6


def bars_worth(timeline: Timeline, when_s: float,
               seconds: float) -> tuple[float, float] | None:
    """(bars, the length of one bar there) that much time is worth.

    The bar at that moment rather than an average, so a tempo change does not
    make the count describe a different part of the song. None where the tab
    has no bar grid at all, which is a reading the caller must not invent.
    """
    at = when_s * 1000.0
    lengths = [m.end_ms - m.start_ms for m in timeline.measures
               if m.end_ms > m.start_ms]
    if not lengths:
        return None
    here = [m.end_ms - m.start_ms for m in timeline.measures
            if m.start_ms <= at < m.end_ms and m.end_ms > m.start_ms]
    bar_ms = here[0] if here else float(np.median(lengths))
    return seconds * 1000.0 / bar_ms, bar_ms / 1000.0


def described_breaks(kept: Sequence[tuple[float, float]],
                     timeline: Timeline | None) -> list[Break]:
    """Every break with the span and the bar count the report needs.

    Positions are window CENTRES, which is what a stored point carries and
    what the player reads off his own transport.

    Without a bar grid the breaks are still returned, with `bars` as None.
    "I cannot count this in bars" and "there is no break here" are different
    answers, and collapsing them would hide a real one.
    """
    at_break = dict(breaks_in(kept))
    half = WINDOW_S / 2.0
    out: list[Break] = []
    for (before, _), (after, _) in zip(kept, kept[1:]):
        if after not in at_break:
            continue
        jump = at_break[after]
        worth = (bars_worth(timeline, before + half, abs(jump))
                 if timeline is not None else None)
        bars, bar_s = worth if worth is not None else (None, None)
        out.append(Break(at_s=after + half, before_s=before + half,
                         jump_s=jump, bars=bars, bar_s=bar_s))
    return out


def sections(kept: Sequence[tuple[float, float]]
             ) -> list[list[tuple[float, float]]]:
    """The readings split where they jump, longest run first in time order."""
    if not kept:
        return []
    at_break = {at for at, _ in breaks_in(kept)}
    out: list[list[tuple[float, float]]] = [[]]
    for reading in kept:
        if reading[0] in at_break and out[-1]:
            out.append([])
        out[-1].append(reading)
    return [part for part in out if part]


def big_enough(part: Sequence[tuple[float, float]]) -> bool:
    """Whether a section is worth fitting a line to."""
    return (len(part) >= MIN_SECTION_WINDOWS
            and part[-1][0] - part[0][0] >= MIN_SECTION_S)


def merged_sections(parts: Sequence[Sequence[tuple[float, float]]]
                    ) -> list[list[tuple[float, float]]]:
    """Fold each section too small to fit into the big one beside it.

    **A break is the curve moving and STAYING moved.** A single window that
    jumps and comes straight back is an outlier, and splitting there strands
    the good readings after it in a section too small to fit -- so they are
    thrown away with it.

    Measured on the player's own file: Bon Jovi's outro has five such jumps
    of about 14 s, each one window wide. Splitting at all of them cost 12
    readings and a minute and a half of coverage, and every one of the bad
    ones is dropped by the section's own spike filter anyway. Godsmack's
    real breaks survive this, because they are followed by four windows and
    thirty seconds that agree with each other.
    """
    out: list[list[tuple[float, float]]] = []
    for part in parts:
        if big_enough(part) or not out:
            out.append(list(part))
        else:
            out[-1] += list(part)
    # A run of small sections before the first big one has nothing to fold
    # into, so it is kept and judged on its own -- which usually drops it.
    if out and not big_enough(out[0]) and len(out) > 1:
        out[1] = out[0] + out[1]
        out.pop(0)
    return out


def usable_rows(rows: Iterable[tuple[float, float, float]]
                ) -> list[tuple[float, float]]:
    """Drop the windows that are not readings, and then the outliers.

    Three filters now, and they answer three different questions.

    - The **margin** says the window could not tell one chorus from another.
    - The **breaks** say the two stopped being the same piece of music here.
      This one is new, and it is what the whole thing was getting wrong: a
      single line was fitted to the entire song, so a tab that repeats a
      section the record does not made every window after the repeat look
      like an outlier. Measured on the player's own files: Godsmack kept 11
      of 47 windows and covered 0:00-1:26 of 4:56, with the remaining three
      and a half minutes extrapolated from a line fitted to the first.
    - The **residual**, WITHIN a section, says this one window disagrees with
      the others around it. Scaled to the scatter that section shows rather
      than fixed, because a fixed one has to be set for the worst case it
      must catch and is then blind to a spike of one second on a song whose
      windows agree to fifty milliseconds.

    A section too small to fit is dropped whole rather than fitted: four
    windows over thirty seconds is the least that can say anything, and
    below it a "section" is one reading calling itself a trend.
    """
    kept = [(at, lag) for at, lag, margin in rows if margin >= MIN_MARGIN]
    if len(kept) < MIN_WINDOWS:
        return []
    out: list[tuple[float, float]] = []
    for part in merged_sections(sections(kept)):
        if not big_enough(part):
            continue
        slope, intercept = _robust_line([a for a, _ in part],
                                        [b for _, b in part])
        residuals = [lag - (slope * at + intercept) for at, lag in part]
        tolerance = spike_tolerance(residuals)
        out += [(at, lag) for (at, lag), gap in zip(part, residuals)
                if abs(gap) <= tolerance]
    return out


def read_report(rows: Sequence[tuple[float, float, float]],
                timeline: Timeline | None = None) -> dict:
    """What the listening could and could not read, as numbers.

    Separate from the points because the app has to be able to SAY what
    happened. "28 of 51 windows usable" is a number nobody can act on; "the
    tab and the recording part company at 1:36" is a place to put a point.
    """
    by_margin = [(at, lag) for at, lag, margin in rows if margin >= MIN_MARGIN]
    parts = merged_sections(sections(by_margin))
    used = [part for part in parts if big_enough(part)]
    kept = usable_rows(rows)
    dropped = [(part[0][0], part[-1][0] + WINDOW_S)
               for part in parts if not big_enough(part)]
    windows = len(rows)
    share = len(kept) / windows if windows else 0.0
    return {
        "readable": bool(used) and share >= MIN_USABLE_SHARE,
        "share": share,
        "windows": len(rows),
        "ambiguous": len(rows) - len(by_margin),
        # From the readings the MAP is built on, not from the raw sections.
        # A section can be big enough to fit and still contain a wrong match
        # at its edge -- Thunder's first 36 s hold six readings, two at +1.2 s
        # and the rest at -23.5 s -- and comparing raw endpoints then reported
        # a 24.9 s break that the stored points do not have. A break the map
        # does not contain is a line that lies.
        "breaks": described_breaks(kept, timeline),
        "sections": len(parts),
        "sections_used": len(used),
        "unreadable": dropped,
        "usable": len(kept),
        "covered": ((kept[0][0], kept[-1][0] + WINDOW_S) if kept else None),
        "song_s": (rows[-1][0] + WINDOW_S) if rows else 0.0,
    }


def simplify(points: list[tuple[float, float]],
             tolerance_ms: float = SIMPLIFY_MS) -> list[tuple[float, float]]:
    """Drop the points the line between their neighbours already predicts.

    Douglas-Peucker, so what is kept is a subset of what was MEASURED --
    the curve is thinned, never smoothed into something nobody observed.
    """
    if len(points) < 3:
        return list(points)
    first, last = points[0], points[-1]
    run = last[0] - first[0]
    worst, index = -1.0, 0
    for i in range(1, len(points) - 1):
        at, value = points[i]
        predicted = (first[1] if run <= 0 else
                     first[1] + (at - first[0]) * (last[1] - first[1]) / run)
        gap = abs(value - predicted)
        if gap > worst:
            worst, index = gap, i
    if worst <= tolerance_ms:
        return [first, last]
    return (simplify(points[:index + 1], tolerance_ms)[:-1]
            + simplify(points[index:], tolerance_ms))


def points_from_rows(rows: Iterable[tuple[float, float, float]],
                     tolerance_ms: float = SIMPLIFY_MS
                     ) -> list[tuple[float, float]]:
    """The whole reduction: rows of the curve to sync points the app stores.

    A point is `(song ms, offset ms)`, and the offset is the NEGATIVE of the
    lag: a recording that says this passage later than the tab does has to be
    played from earlier in the file, which is what a negative offset means
    here.
    """
    kept = usable_rows(rows)
    if not kept:
        return []
    # The window's own middle, not its start: the lag was measured over the
    # whole 20 s and attributing it to the first frame would put every point
    # ten seconds early.
    middle = [(at + WINDOW_S / 2.0, lag) for at, lag in kept]
    thinned = simplify([(a * 1000.0, -b * 1000.0) for a, b in middle],
                       tolerance_ms)
    return [(round(a, 1), round(b, 1)) for a, b in thinned]


def bar_lag(song_ms: float, bar_starts: Sequence[float],
            bar_times: Sequence[float]) -> float:
    """Where a made map says this moment is, in seconds, before the constant.

    Piecewise linear between bar lines, which is what a per-bar map IS: the
    map knows where bar 34 begins and says nothing about the middle of it.
    """
    if not bar_starts or not bar_times:
        return 0.0
    last = min(len(bar_starts), len(bar_times)) - 1
    if last < 1:
        return float(bar_times[0]) - song_ms / 1000.0
    at = song_ms / 1000.0
    i = max(0, min(last - 1, bisect_left(bar_starts, song_ms) - 1))
    run = bar_starts[i + 1] - bar_starts[i]
    share = 0.0 if run <= 0 else (song_ms - bar_starts[i]) / run
    where = bar_times[i] + (bar_times[i + 1] - bar_times[i]) * share
    return where - at


def _covers(timeline: Timeline, bar_starts: Sequence[float],
            bar_times: Sequence[float]) -> bool:
    """Whether a map of this many bars describes this tab's whole MUSIC.

    Exactly as many bars is the easy case. Fewer is fine too when every bar
    past the map is EMPTY -- and that is not a corner case, it is What's Up:
    the tab is 80 bars of which the last ten carry no note on any pitched
    track, because the export pads the score out to the end of the sheet.
    Songsterr times the 72 that have music in them, and refusing on the
    count alone threw away a map that fits perfectly.

    More bars than the tab has is always wrong: there is nowhere to put
    them.
    """
    if len(bar_times) == len(bar_starts):
        return True
    if not bar_times or len(bar_times) > len(bar_starts):
        return False
    after = bar_starts[len(bar_times)]
    return all(note.timestamp_ms < after for note in timeline.notes)


def _from_zero(bar_times: Sequence[float]) -> list[float]:
    """The same map, moved so no bar sits before the recording starts.

    Songsterr offered 44 maps for one song and **six of them begin before
    zero**, one at -40.25 s. `replace_times` moves every note onto the map,
    `NoteEvent` refuses a negative timestamp, and the whole fit died on the
    first such candidate -- taking the other 38 with it before any of them
    was tried. The player's song was left with no sync map at all, and
    because its source was pinned to Songsterr there was no listening to
    fall back on either.

    **A uniformly shifted map IS the same map**, which is why this is a
    normalisation and not a repair: the whole job here is to find ONE
    constant between the map's clock and this recording's, so moving every
    bar by S moves the fitted constant by -S and `start - (time + constant)`
    comes out identical to the millisecond. Only a map that really begins
    before zero is touched, so every candidate that worked before is passed
    through unchanged -- which is the control this rests on.
    """
    first = min(bar_times) if bar_times else 0.0
    if first >= 0.0:
        return list(bar_times)
    return [t - first for t in bar_times]


def _distinct(candidates: list[list[float]]) -> list[list[float]]:
    """One SHAPE is one candidate, whatever constant it carries.

    Songsterr offered **44 maps** for the player's Californication and
    **34 of them are one curve shifted** -- their own uploads of the same
    transcription against different videos. The fit's whole job is to find
    one constant, so a map that differs from another only by a constant is
    not a second answer to try, it is the same answer written down again.

    That is not a saving of the cheap kind. Each candidate costs a full
    drift curve over the song -- 3.5 s here, and a laptop is slower -- so
    44 of them is minutes of a progress bar that looks stuck, which is
    exactly what came back: *"SYNC comparing bei 50 % bleibt haengen."*
    Measured: 44 candidates to 11, Reckless 3 to 3 (nothing lost).

    **And "the same shape" is not an exact comparison**, which cost a second
    round. The first version rounded to the millisecond, so Songsterr's own
    re-uploads of one transcription -- which land on its 2-decimal grid and
    differ from each other by exactly one unit of it -- each counted as a
    fresh answer. On the player's "Can't Stop" that is 56 offered, **32
    distinct to the millisecond, of which 28 sit within 10 ms of each
    other**: 32 drift curves, measured at 75 s here and two to four times
    that on his laptop, which is the "comparing 51 % for five minutes" he
    reported. Within `SAME_MAP_MS` the same song gives **5**, and 12 s.

    The first of a set wins, so `candidates_for`'s ordering still decides:
    the video Songsterr marks as the one the tab was written from stays at
    the front.
    """
    kept: list[list[float]] = []
    out: list[list[float]] = []
    for c in candidates:
        if not c:
            continue
        shape = [t - c[0] for t in c]
        if any(_same_map(shape, k) for k in kept):
            continue
        kept.append(shape)
        out.append(list(c))
    return out


def _same_map(a: Sequence[float], b: Sequence[float]) -> bool:
    """Whether these two shapes never disagree by as much as a player sees.

    Length first: a map of a different number of bars is a map of a different
    tab, whatever its bar lines say.
    """
    if len(a) != len(b):
        return False
    limit = SAME_MAP_MS / 1000.0
    return all(abs(x - y) <= limit for x, y in zip(a, b))


def without_spikes(points: list[tuple[float, float]]
                    ) -> list[tuple[float, float]]:
    """The map minus the bar lines no drift could put where they are.

    Songsterr's bar 0 for Papa Roach's "Reckless" sits at **0.0 s** -- the
    video's start, not the first bar line -- so that bar reads 1834 ms
    where every other bar of the song reads about 2970. `SyncMap` clamps
    the segment to `MAX_RATE` and spreads the remaining second over the
    music, which is the `+11.11 %` first section in the player's run log
    and the 628 ms the picture was pulled by.

    A point is refused when it sits further from the LINE BETWEEN ITS
    NEIGHBOURS than drift could carry it: the bound is `MAX_DRIFT_RATE`
    over the distance to each neighbour, floored at `SPIKE_FLOOR_S` so a
    disagreement nobody could see is never called one. Both are bounds
    this module already carries rather than numbers fitted here.

    **Worst first, then measured again**, because one bad point drags the
    interpolation for the two beside it: on that song bar 1 also fails
    while bar 0 is still in, and passes the moment it is gone. So exactly
    one point is dropped, which is the one that is wrong.

    Dropping is the honest repair. The line between the neighbours is what
    `simplify` would already have claimed for a point it thinned away, and
    outside the outermost point `SyncMap` extrapolates -- so nothing is
    invented, one reading is refused.

    Measured on the player's own files: Reckless loses **1** of 71 points,
    Californication **2** of 127, and Bon Jovi -- the song that syncs well
    and the control this rests on -- loses **none** of 149.
    """
    kept = list(points)
    while len(kept) >= 4:
        worst, margin = None, 0.0
        for i in range(len(kept)):
            if 0 < i < len(kept) - 1:
                a, b = i - 1, i + 1
            elif i == 0:
                a, b = 1, 2
            else:
                a, b = len(kept) - 3, len(kept) - 2
            span = kept[b][0] - kept[a][0]
            if span == 0:
                continue
            share = (kept[i][0] - kept[a][0]) / span
            want = kept[a][1] + (kept[b][1] - kept[a][1]) * share
            allow = max(SPIKE_FLOOR_S * 1000.0,
                        MAX_DRIFT_RATE * (abs(kept[i][0] - kept[a][0])
                                          + abs(kept[i][0] - kept[b][0])))
            over = abs(kept[i][1] - want) - allow
            if over > margin:
                worst, margin = i, over
        if worst is None:
            break
        kept.pop(worst)
    return kept


def align_to_bar_times(timeline: Timeline, audio_path: str | Path,
                       candidates,
                       progress: Callable[[float, str], bool] | None = None,
                       tolerance_ms: float = SIMPLIFY_MS) -> dict:
    """Fit a made per-bar map to the recording the player actually has.

    `candidates` is every per-bar timeline the service offered, because they
    are not the same song: What's Up's main video carries 72 points over
    253 s and its backing videos carry 78 over 278 s, and only one of them is
    the file in the player's folder. **Which one is a question only the
    recording can answer**, so each is tried and the one the windows agree
    about wins. A single list is accepted too, and treated as one candidate.

    The points are times in a VIDEO. If that video and this file are the same
    master they differ by ONE constant, so the whole job is to find a single
    number -- and how well the windows agree about it is a free check on
    whether this map belongs to this recording at all.
    """
    if candidates and not isinstance(candidates[0], (list, tuple)):
        candidates = [candidates]
    bar_starts = [m.start_ms for m in timeline.measures]
    report: dict = {
        "source": "songsterr", "bars": 0, "measures": len(bar_starts),
        "points": [], "readable": False, "windows": 0, "usable": 0,
        "ambiguous": 0, "breaks": [], "covered": None, "song_s": 0.0,
        "wrong_length": False, "sections": 0, "sections_used": 0,
        "unreadable": [], "share": 0.0, "wrong_bars": False,
        "spikes": 0, "refined": 0, "key_gaps": [],
        "offered": [len(c) for c in candidates],
        # The two lengths, because the panel's tempo line needs them on this
        # path too -- and without them it is a feature that silently does
        # nothing on the one song it was asked for. `recording_s` is filled
        # in once the file has been decoded, which happens below anyway.
        "tab_s": timeline.duration_ms / 1000.0,
        "recording_s": 0.0, "ends": None,
    }
    fitting = _distinct([_from_zero(c) for c in candidates
                         if _covers(timeline, bar_starts, c)])
    if not fitting or len(bar_starts) < 2:
        # A map with a different number of bars is a map of a different tab --
        # a newer revision, or the repeats written out differently. Said
        # rather than stretched over: stretching it would be silent and wrong
        # everywhere after the first difference.
        report["wrong_bars"] = True
        report["bars"] = max(report["offered"], default=0)
        return report

    samples, rate = decode(audio_path)
    report["recording_s"] = (len(samples) / rate) if rate else 0.0
    report["ends"] = ends_gap(timeline, samples, rate)
    if progress is not None and progress(0.05, "listening") is False:
        raise Cancelled()
    rec, fps = chroma_of_audio(
        samples, rate,
        (lambda f: progress(0.05 + 0.45 * f, "listening"))
        if progress else None)
    if len(rec) == 0:
        return report

    best = report
    for taken, bar_times in enumerate(fitting):
        tab = chroma_of_timeline(
            replace_times(timeline, bar_starts, bar_times), fps)
        if len(tab) == 0:
            continue
        # Through all of them, not back to 50 % at each one. The old form
        # was `0.5 + 0.5 * (taken + 1) / n * f`, which restarts at a half
        # for every candidate and reaches 51 % on the first of 44 -- so a
        # measurement doing exactly what it should read as a freeze. And
        # the word says WHICH candidate, because "comparing" alone cannot
        # say whether anything is moving.
        done, n = taken, len(fitting)
        rows = drift_curve(
            tab, rec, fps,
            (lambda f, d=done, k=n: progress(0.5 + 0.5 * (d + f) / k,
                                             f"comparing map {d + 1} of {k}"))
            if progress else None)
        found = _fit_one(report, bar_starts, bar_times, rows,
                         tolerance_ms, timeline, tab, rec, fps)
        if found["share"] > best["share"]:
            best = found
    return best


def _fit_one(base: dict, bar_starts, bar_times, rows, tolerance_ms,
             timeline: Timeline | None = None,
             tab: np.ndarray | None = None, rec: np.ndarray | None = None,
             fps: float = 0.0) -> dict:
    """One candidate map measured against the recording."""
    report = dict(base)
    report["bars"] = len(bar_times)
    good = [(at, lag) for at, lag, margin in rows if margin >= MIN_MARGIN]
    report["windows"] = len(rows)
    report["ambiguous"] = len(rows) - len(good)
    report["song_s"] = (rows[-1][0] + WINDOW_S) if rows else 0.0
    if len(good) < MIN_WINDOWS:
        return report

    # The constant every window should agree on, and how many actually do.
    lags = sorted(lag for _, lag in good)
    constant = lags[len(lags) // 2]
    agreed = [(at, lag) for at, lag in good
              if abs(lag - constant) <= BAR_MAP_AGREE_S]
    report["usable"] = len(agreed)
    report["share"] = len(agreed) / max(1, len(rows))
    # Read off the SAME filter the listening uses, not off `agreed`. A map
    # judged by one constant throws away every window past a break -- they
    # are more than BAR_MAP_AGREE_S from the median, which is what makes
    # them a break -- so asking `agreed` about breaks is asking a list the
    # breaks have already been removed from. Measured on Dry County: zero
    # breaks from `agreed`, the real 6.9-bar one from `usable_rows`.
    #
    # This path had NO break detection at all, which made it the one place a
    # recording missing eight bars was never named: it read "69 of 92
    # windows agree to 200 ms" and stored a map walking 16.6 s.
    report["breaks"] = described_breaks(usable_rows(rows), timeline)
    report["constant_s"] = constant
    report["scatter_ms"] = (
        1000.0 * float(np.median([abs(lag - constant) for _, lag in agreed]))
        if agreed else 0.0)
    report["readable"] = (len(agreed) >= MIN_WINDOWS
                          and report["share"] >= MIN_USABLE_SHARE)
    if agreed:
        report["covered"] = (agreed[0][0], agreed[-1][0] + WINDOW_S)
    if not report["readable"]:
        return report

    # The stored points are the MAP's own bar lines, corrected by the one
    # constant AND by what the windows say the map got wrong there -- so
    # what is kept is Songsterr's shape with our residual on it, not a
    # smoothing of either. Thinned the same way, because a bar the line
    # between its neighbours already predicts is not worth a point.
    # See `residual_curve` for what the refinement is worth, held out.
    #
    # A point is (song ms, offset ms) with the app's usual sign: the
    # recording is at song_ms - offset_ms. The map puts bar i at `time` in
    # the VIDEO and the video is at `time + constant` in this file, so the
    # offset is the song's own bar line minus that. Getting the constant's
    # sign wrong here reads as a map that is twice the constant out --
    # measured at 324 ms against readings the report claimed 76 ms of.
    xs, ys = residual_curve(rows, constant)
    report["refined"] = len(xs)
    raw = [(float(start),
            start - (time + constant + residual_at(time, xs, ys)) * 1000.0)
           for start, time in zip(bar_starts, bar_times)]
    kept = without_spikes(raw)
    report["spikes"] = len(raw) - len(kept)
    report["points"] = [(round(a, 1), round(b, 1))
                        for a, b in simplify(kept, tolerance_ms)]
    # The key check on the WARPED tab, which is the better instrument: the
    # map has already put the bar lines on the recording's grid, so a ten
    # second window matches sharply where the unwarped tab's own 7.6 % error
    # smears it. Measured on the fault this was built for, the reading goes
    # from one window the margin only just passes to a run of three.
    #
    # Its seconds are the warped axis, so they come back to song time
    # through the very map that warped them.
    if tab is not None and rec is not None and fps > 0:
        song_of = [start / 1000.0 for start in bar_starts]
        report["key_gaps"] = [
            gap._replace(
                from_s=float(np.interp(gap.from_s, bar_times, song_of)),
                to_s=float(np.interp(gap.to_s, bar_times, song_of)))
            for gap in key_check(tab, rec, fps, rows)]
    return report


def residual_curve(rows: Sequence[tuple[float, float, float]],
                   constant: float) -> tuple[list[float], list[float]]:
    """What the bar map got WRONG, window by window, in seconds.

    The listening has already run here: `align_to_bar_times` warps the tab
    through the candidate map and `drift_curve` reads the warped tab against
    the recording. `_fit_one` then took the MEDIAN of those lags and threw
    the rest away -- and the rest is the map's own error, already measured.

    Scored on windows it was NOT fitted to (every other one), the curve
    against the single constant:

        Parkway Drive   91 ms median / 200 ms p90  ->   4 ms /  9 ms
        Eva Under Fire  88 / 148                   ->   8 / 16
        Dry County     183 / 345                   ->  12 / 50

    which is the 80-92 ms against 8-16 ms this file records for Songsterr's
    map against the listening -- closed, on the bar-map path, out of numbers
    that were already there. The follow loop is unmoved by the extra detail
    (237 -> 237 ms worst on Parkway, 17 -> 17 on Eva), so it costs nothing
    to track.

    TWO filters, because they answer different questions. `BAR_MAP_AGREE_S`
    ties a window to THIS map's constant, which is what keeps a window past
    a break out -- a 10 s residual there would warp the map wildly rather
    than refine it. `usable_rows` then drops what the listening itself
    refuses: a window that could not tell one chorus from another, and a
    spike within its own section.
    """
    clean = set(usable_rows(rows))
    use = [(at, lag) for at, lag, margin in rows
           if margin >= MIN_MARGIN and abs(lag - constant) <= BAR_MAP_AGREE_S
           and (at, lag) in clean]
    # The window's own middle, not its start: the lag was measured over the
    # whole 20 s, and attributing it to the first frame would put every
    # correction ten seconds early. The same rule `points_from_rows` uses.
    return ([at + WINDOW_S / 2.0 for at, _ in use],
            [lag - constant for _, lag in use])


def residual_at(song_s: float, xs: Sequence[float],
                ys: Sequence[float]) -> float:
    """The residual here, held outside the windows that measured it.

    Flat rather than extrapolated, for the reason `SyncMap.correction_at`
    is: a slope fitted to a residual says nothing about the stretch nobody
    could read, and the map underneath is already carrying the drift there.
    """
    if not xs:
        return 0.0
    if song_s <= xs[0]:
        return ys[0]
    if song_s >= xs[-1]:
        return ys[-1]
    return float(np.interp(song_s, xs, ys))


def replace_times(timeline: Timeline, bar_starts: Sequence[float],
                  bar_times: Sequence[float]) -> Timeline:
    """The same music with every note moved to where the map says it is."""
    from pickhero.tabs.timeline import MeasureInfo, NoteEvent

    def moved(ms: float) -> float:
        return ms + bar_lag(ms, bar_starts, bar_times) * 1000.0

    notes = []
    for note in timeline.notes:
        when = moved(note.timestamp_ms)
        ends = moved(note.timestamp_ms + note.duration_ms)
        notes.append(NoteEvent(
            timestamp_ms=when, duration_ms=max(20.0, ends - when),
            midi_note=note.midi_note, string=note.string, fret=note.fret,
            measure=note.measure))
    last = bar_times[-1] + (bar_times[-1] - bar_times[-2]
                            if len(bar_times) > 1 else 3.0)
    measures = [
        MeasureInfo(index=i, start_ms=bar_times[i] * 1000.0,
                    end_ms=(bar_times[i + 1] if i + 1 < len(bar_times)
                            else last) * 1000.0)
        for i in range(len(bar_times))]
    return Timeline(notes, timeline.metadata, measures=measures)


# Where the MUSIC is, which is a different question from how long the file is.
# A Guitar Pro export is regularly padded out to the end of the sheet and a
# recording regularly fades, so both are longer than the music in them -- and
# a difference at the ENDS means something completely different from a
# difference in the middle. A trailing one costs the sync nothing (the picture
# simply carries on past the last note); a leading one is ONE constant, which
# is what a single sync point sets. Only a difference in the middle is the
# "go and get another file" case, and that is what MAX_LENGTH_MISMATCH
# answers over the whole written clock.
#
# THE LENGTH CHECK ITSELF IS NOT MOVED ONTO THIS SPAN, and the measurement is
# why. The player's old What's Up tab -- 80 bars, 295.4 s written, its music
# running 3.7 to 258.5 s because the last ten bars were never transcribed --
# against the two recordings of it that exist:
#
#                                  written clock       music span
#   the 4:53 master (292.5 s)      0.96 % -- right     12.91 % -- false alarm
#   the 4:13 cut    (253.9 s)     14.04 % -- right      0.34 % -- misses it
#
# The span reading gets BOTH directions wrong on the one pair the change was
# proposed for: it invents a fault on the matching recording and hides a
# 40-second cut on the other. An untranscribed outro is a real difference in
# the music and is not a reason to replace either file, so the written clock
# is the honest comparison and the ends are reported beside it.
AUDIBLE_FLOOR_DB = -45.0
# Frame length for that floor. 50 ms is far finer than the seconds this
# question is asked in, and short enough that a count-in beat is not averaged
# into the silence before it.
ENDS_FRAME_S = 0.05
# A leading difference worth a sentence. It is the offset one sync point
# sets, so the scale is what a player can hear as "the picture starts before
# the music": every correct pair here sits at 0.2 to 1.1 s and the two that
# really start apart at 2.5 and 3.1 s.
ENDS_LEAD_S = 2.0
# A trailing difference worth a sentence, which is the same quantity
# SILENT_TAIL_MS already governs for the tab on its own.
ENDS_TAIL_S = 5.0


def music_span(timeline: Timeline) -> tuple[float, float, int, int] | None:
    """(first note, last note's end, bars with no note at each end), in ms.

    Over whatever timeline it is handed, so the CALLER decides whether this
    is the song or one part -- and the difference is not small. Measured on
    the player's own files, the guitar of "Love Walked In" sits out 32 bars
    at the start and 9 at the end while the band plays through both, so a
    span taken from one track reports padding the file has not got.
    """
    notes = timeline.notes
    bars = list(timeline.measures)
    if not notes:
        return None
    start = min(note.timestamp_ms for note in notes)
    end = max(note.timestamp_ms + note.duration_ms for note in notes)
    ends = [bars[i + 1].start_ms if i + 1 < len(bars) else timeline.duration_ms
            for i in range(len(bars))]
    lead = sum(1 for stop in ends if stop <= start)
    tail = sum(1 for bar in bars if bar.start_ms >= end)
    return start, end, lead, tail


def audible_span(samples: np.ndarray, rate: int,
                 floor_db: float = AUDIBLE_FLOOR_DB
                 ) -> tuple[float, float] | None:
    """Where the music is in this recording, in seconds, or None if nowhere.

    Relative to the recording's own peak, because the question is where the
    music sits and not how loud the master was cut.

    It sits on a plateau rather than on a knife edge, which is the only
    reason a fixed floor is honest here: measured over the eight recordings
    to hand at every floor from -50 to -35 dB, the start moves by at most
    0.1 s on six of them and 1.8 s on the one with a real fade-in, and the
    end by at most 2.3 s on a four-minute file.
    """
    if rate <= 0 or len(samples) == 0:
        return None
    hop = max(1, int(rate * ENDS_FRAME_S))
    frames = len(samples) // hop
    if frames < 1:
        return None
    block = samples[:frames * hop].reshape(frames, hop).astype(np.float64)
    rms = np.sqrt((block * block).mean(axis=1))
    peak = float(np.abs(samples).max())
    if peak <= 0:
        return None
    loud = 20.0 * np.log10(np.maximum(rms, 1e-12) / peak)
    over = np.flatnonzero(loud > floor_db)
    if len(over) == 0:
        return None
    return float(over[0]) * ENDS_FRAME_S, float(over[-1] + 1) * ENDS_FRAME_S


def ends_gap(timeline: Timeline, samples: np.ndarray,
             rate: int) -> dict | None:
    """How far the tab's music and the recording's music differ at the ENDS.

    Both signed the same way round: POSITIVE means the tab's music is the
    later of the two. So a positive `lead_s` is a tab whose first note comes
    after the music does, and a negative `tail_s` is a tab whose music stops
    before the recording's.

    `lead_s` is the one that matters and it is the player's own reading of
    it: *"Ist nur der erste und letzte Takt mehr/ oder wenige - kann ich es
    mit einmal Syncen hinkriegen."* A leading difference is one constant, so
    one sync point sets it; a trailing one costs the sync nothing at all.
    """
    tab = music_span(timeline)
    rec = audible_span(samples, rate)
    if tab is None or rec is None:
        return None
    start, end, lead_bars, tail_bars = tab
    rec_start, rec_end = rec
    return {
        "tab_start_s": start / 1000.0, "tab_end_s": end / 1000.0,
        "rec_start_s": rec_start, "rec_end_s": rec_end,
        "lead_s": start / 1000.0 - rec_start,
        "tail_s": end / 1000.0 - rec_end,
        "lead_bars": lead_bars, "tail_bars": tail_bars,
    }


def measure(timeline: Timeline | str | Path, audio_path: str | Path,
            progress: Callable[[float, str], bool] | None = None,
            tolerance_ms: float = SIMPLIFY_MS
            ) -> tuple[list[tuple[float, float]],
                       list[tuple[float, float, float]],
                       tuple[float, float], list[KeyGap], dict | None]:
    """Measure this recording against this tab.

    Returns (points, rows, (tab seconds, recording seconds), key gaps, ends).
    The rows come back as well as the points, because "how many windows were
    usable" is the difference between a song this could not read and a song
    that is already in sync; the lengths, because two files of different
    lengths are not the same transcription and no map can bridge that; the
    key gaps, because the chroma is in hand here and nowhere else; and the
    ends, for the same reason -- the decoded samples are here and decoding a
    five-minute file a second time to ask where its music starts would be
    seconds spent on one subtraction.
    """
    def stage(share: float, base: float, span: float, what: str):
        if progress is None:
            return None
        return lambda fraction: progress(base + span * fraction, what)

    samples, rate = decode(audio_path)
    if progress is not None and progress(0.05, "listening") is False:
        raise Cancelled()
    rec, fps = chroma_of_audio(samples, rate, stage(1, 0.05, 0.45, "listening"))
    if isinstance(timeline, Timeline):
        tab = chroma_of_timeline(timeline, fps)
    else:
        tab = chroma_of_tab_file(timeline, fps)
    lengths = (len(tab) / fps, len(samples) / rate)
    # Before the early return, because the ends are the one thing worth
    # saying about a pair this could not read at all: a leading difference
    # is the single sync point that song then needs by hand.
    ends = (ends_gap(timeline, samples, rate)
            if isinstance(timeline, Timeline) else None)
    if len(tab) == 0 or len(rec) == 0:
        return [], [], lengths, [], ends
    rows = drift_curve(tab, rec, fps, stage(1, 0.5, 0.5, "comparing"))
    # Measured at 0.07 s on a five-minute song, against the 0.12 s the lag
    # search itself costs, so it runs on every measurement rather than
    # behind a key nobody would press twice.
    return (points_from_rows(rows, tolerance_ms), rows, lengths,
            key_check(tab, rec, fps, rows), ends)


def find_points(timeline: Timeline | str | Path, audio_path: str | Path,
                progress: Callable[[float, str], bool] | None = None,
                tolerance_ms: float = SIMPLIFY_MS
                ) -> tuple[list[tuple[float, float]],
                           list[tuple[float, float, float]]]:
    """Just the points and the rows, for the tools and the tests."""
    points, rows = measure(timeline, audio_path, progress, tolerance_ms)[:2]
    return points, rows


def find(timeline: Timeline | str | Path, audio_path: str | Path,
         progress: Callable[[float, str], bool] | None = None,
         tolerance_ms: float = SIMPLIFY_MS) -> dict:
    """The whole answer in one place: the points, and what to say about them.

    The app needs both, and it needs them to agree -- a report derived from a
    second measurement could disagree with the map that was stored.
    """
    points, rows, (tab_s, rec_s), key_gaps, ends = measure(
        timeline, audio_path, progress, tolerance_ms)
    report = read_report(
        rows, timeline if isinstance(timeline, Timeline) else None)
    report["key_gaps"] = key_gaps
    # Beside the length verdict and never instead of it -- see the comment
    # over `music_span`: a span comparison gets the player's own pair wrong
    # in both directions. What the ends say is WHERE a difference sits, and
    # a difference at an end is either free or one sync point.
    report["ends"] = ends
    report["tab_s"] = tab_s
    report["recording_s"] = rec_s
    longer = max(tab_s, rec_s, 1e-9)
    report["length_gap"] = abs(tab_s - rec_s) / longer
    # A tab of a different length is not a sync problem and no map can fix
    # it. Said before anything else, because it is the only finding here that
    # tells the player to go and get a different file.
    report["wrong_length"] = report["length_gap"] > MAX_LENGTH_MISMATCH
    if report["wrong_length"]:
        report["readable"] = False
    # The RATIO, which is the number that says what to do about it. A tab
    # whose bars are all the same length is written at one tempo, so a
    # uniform difference in length is that tempo being wrong -- and the
    # right tempo is a number the player can act on, where "27 % apart" is
    # not. Measured on What's Up: 80 bars of 3.692 s (65 BPM) against a 4:13
    # recording, so the tab is 16.3 % slow and the record is at 75.6.
    report["length_ratio"] = tab_s / rec_s if rec_s > 0 else 1.0
    report["points"] = points if report["readable"] else []
    # The tempo reading is left to the caller: `timeline` here is usually the
    # FILE, so every track of the band is matched, and the bar grid the
    # question is about belongs to the one timeline the app has open.
    return report


def one_quarter_ms(timeline: Timeline) -> float | None:
    """How long a crotchet is in this tab, or None if that has no answer.

    Measured per QUARTER rather than per bar, because those are not the same
    question: Eva Under Fire's "Blow" is 84 bars of 4/4 and two of 2/4 at a
    constant 126 BPM, so its bars come in two lengths and its tempo is a
    single number. 3/4 and 6/8 differ the same way. A real tempo change
    moves the quarter and is still refused -- then one number cannot
    describe the tab at all, and a wrong one would send the player to
    change something that is right.

    One reader of that fact, because two things ask it now: what the written
    tempo would have to be to fit the recording's LENGTH, and what it would
    have to be to fit the recording's own tracked bar lines.
    """
    bars = list(timeline.measures)
    if len(bars) < 3:
        return None
    quarters = []
    for a, b in zip(bars, bars[1:]):
        length = b.start_ms - a.start_ms
        in_quarters = (a.beats or 4) * 4.0 / (a.beat_type or 4)
        if length <= 0 or in_quarters <= 0:
            return None
        quarters.append(length / in_quarters)
    if max(quarters) - min(quarters) > 1.0:    # a millisecond of rounding
        return None
    return float(np.median(quarters))


def written_tempo_gap(timeline: Timeline, recording_s: float) -> dict | None:
    """What this tab's written tempo would have to be to fit the recording.

    None when the tab does not run at ONE tempo: then one number cannot
    describe the difference, and a wrong one would send the player to change
    something that is right.

    Measured per QUARTER rather than per bar, because those are not the same
    question. Eva Under Fire's "Blow" is 84 bars of 4/4 and two of 2/4 at a
    constant 126 BPM -- so its bars come in two lengths and its tempo is a
    single number, and comparing the bars made this abstain on a song it
    could have answered. 3/4 and 6/8 differ the same way. A real tempo
    change moves the quarter and is still refused.

    This is the fault no offset and no rate can repair. An offset moves the
    whole song by a constant; a sync map bends it by at most a tenth (see
    syncmap.MIN_RATE) and the listening refuses to read past a twentieth
    (MAX_DRIFT_RATE). All three bounds were fitted for a recording of the
    same performance, and a tab written at the wrong tempo is a different
    thing entirely -- which is why one sync point fixes the start and the
    two walk apart again immediately afterwards.
    """
    quarter = one_quarter_ms(timeline)
    if quarter is None or recording_s <= 0 or timeline.duration_ms <= 0:
        return None
    ratio = (timeline.duration_ms / 1000.0) / recording_s
    return {
        "written": timeline.metadata.tempo,
        "wanted": timeline.metadata.tempo * ratio,
        "ratio": ratio,
    }
