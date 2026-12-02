"""One monotone path through the whole song, on the chroma autosync builds.

WHAT THIS IS FOR, AND WHAT IT IS NOT
====================================
It is **not** a better sync map, and the measurement is unambiguous about
that. Over the six songs here that have a tab and a recording, both maps
evaluated through the app's own `SyncMap` and scored held out:

| song                | listening (med / p90 / worst) | DTW              |
|---------------------|-------------------------------|------------------|
| Thunder             | **0 / 12 / 23 ms**            | 170 / 441 / 513  |
| Born To Be My Baby  | **10 / 30 / 200**             | 154 / 260 / 485  |
| I'd Die For You     | **13 / 34 / 91**              | 99 / 225 / 355   |
| Kid Rock            | **12 / 33** / 19461           | 264 / 676 / 19163|
| What's Up           | **30 / 60 / 60**              | 252 / 321 / 334  |
| Godsmack            | **37** / 5753 / 8074          | 321 / **2098 / 2628** |

And against the one referee from OUTSIDE the chroma machinery -- Songsterr's
own 149-bar map for Born To Be My Baby -- the listening reads **42 ms** and
this reads **91**.

The reason is the evidence per reading: `drift_curve` correlates a TWENTY
SECOND window, which is 430 chroma rows, while this aligns row against row
at 46 ms resolution where a single frame's chroma is noisy. So DTW's
advantage is purely structural -- both axes may only move forward, so bar 50
can never land before bar 49 -- and that pays only where the listening is
WRONG, never where it is merely imprecise. Exactly as the table shows: this
wins the tail on Godsmack alone, the one song whose listening staircase is
on record as a line fitted through wrong-chorus matches.

Nor is the gap a calibratable offset: the systematic error is **per song**
(-66 to -321 ms), and with each song's own bias removed AND the path
smoothed over three seconds it still reads 30-232 ms.

What it IS for is a **second opinion about which bar is where**, which is a
labelling and needs only half a bar of accuracy. Measured, the two maps
agree within half a bar on 100 %, 99 %, 98 %, 88 % and 87 % of the bars of
five songs -- and on **67 %** of Godsmack's, which is the one song known to
need a hand anchor. The disagreement is the signal.
"""
from __future__ import annotations

from typing import Callable

import numpy as np

from pickhero.audio.autosync import (Cancelled, MAX_LAG_S, SIMPLIFY_MS,
                                     simplify)

# The weight is each step's TAB advance, so the total is one local cost per
# tab row whatever route is taken and the DP is unbiased along the axis the
# map is indexed by. Measured on the six real songs, fitted rate against
# the recordings' own length ratio:
#
#   song                shipped   equal weights   length ratio
#   Born To Be My Baby   0.9897      **0.8439**       0.9985
#   Thunder              0.9977      **0.9420**       1.0030
#   Godsmack             0.8865      **0.7476**       0.9680
#   (What's Up, I'd Die For You and Kid Rock move by under 0.002)
#
# So it is worth 1.5 to 15 points of rate on half the material and nothing
# on the other half. It canNOT be caught by a synthetic fixture: there the
# matching cell costs ~0 and every other costs ~1, so no weighting can
# bias the path -- which is why `tests/test_dtw.py` asserts the weights as
# a PROPERTY and says so. See the retraction below.
#
# RETRACTION: the first version of this comment credited the weighting with
# the fitted rate of 0.41 that the first run produced. That was the band
# offset entering the step shift with the wrong SIGN; both were wrong at
# once and the weight change alone moved nothing. Crediting whichever
# variable had just moved is the fault this project has written up four
# times, and it was committed here in the comment explaining the fix.
STEPS = ((1, 1, 1.0), (1, 2, 1.0), (2, 1, 2.0))

BIG = np.float32(1e18)

# One point per second before thinning. Finer buys nothing: the path's own
# resolution is one chroma row, 46 ms, and `simplify` drops whatever the
# line between two neighbours already predicts.
SAMPLE_S = 1.0


def _unit(a: np.ndarray) -> np.ndarray:
    """Rows scaled to unit length, so a dot product is a cosine."""
    return a / (np.linalg.norm(a, axis=1, keepdims=True) + 1e-9)


def path(tab: np.ndarray, rec: np.ndarray, band_rows: int,
         progress: Callable[[float], bool] | None = None) -> np.ndarray:
    """(tab row, recording row) along the cheapest monotone route.

    The band is centred on the diagonal SCALED by the two lengths, so a tab
    and a recording that differ in tempo do not spend the band's budget on
    that difference before the search has begun.
    """
    n, m = len(tab), len(rec)
    if n < 3 or m < 3 or band_rows < 1:
        return np.zeros((0, 2), dtype=np.int64)
    t, r = _unit(tab), _unit(rec)
    ratio = (m - 1) / (n - 1)
    width = 2 * band_rows + 1
    lo = np.round(np.arange(n) * ratio).astype(np.int64) - band_rows
    offsets = np.arange(width)
    # Only three rows of the accumulator are ever read, so it is rolled
    # rather than kept whole: on a ten-minute song the full table is 90 MB
    # of float32 and the backtrack needs none of it.
    rows = [np.full(width, BIG, dtype=np.float32) for _ in range(3)]
    came = np.zeros((n, width), dtype=np.uint8)

    def local(i: int) -> np.ndarray:
        j = lo[i] + offsets
        inside = (j >= 0) & (j < m)
        out = np.full(width, BIG, dtype=np.float32)
        out[inside] = 1.0 - (r[j[inside]] @ t[i])
        return out

    # The path may start anywhere in the first row's band: an intro the tab
    # does not write is the normal case rather than an anomaly, and with the
    # weights above the total is n local costs whichever cell it starts in.
    rows[0] = local(0)
    for i in range(1, n):
        cost = local(i)
        best = np.full(width, BIG, dtype=np.float32)
        pick = np.zeros(width, dtype=np.uint8)
        for s, (di, dj, w) in enumerate(STEPS):
            if i - di < 0:
                continue
            # Cell (i, j) with j = lo[i] + k has its predecessor at
            # (i - di, j - dj), which in that row sits at index
            # k + (lo[i] - lo[i - di]) - dj. So this row reads the previous
            # one shifted by `shift`; getting the sign of the band offset
            # wrong here drags the path sideways at every step and
            # collapses it onto the band edge -- measured, a constant offset
            # pinned at the band's own width and a fitted rate of 0.41 on
            # songs whose length ratio is 1.00.
            shift = dj - int(lo[i] - lo[i - di])
            cand = np.full(width, BIG, dtype=np.float32)
            if 0 <= shift < width:
                cand[shift:] = rows[(i - di) % 3][:width - shift]
            elif -width < shift < 0:
                cand[:width + shift] = rows[(i - di) % 3][-shift:]
            cand += w * cost
            take = cand < best
            best[take] = cand[take]
            pick[take] = s + 1
        rows[i % 3] = best
        came[i] = pick
        if progress is not None and i % 512 == 0 \
                and progress(i / n) is False:
            raise Cancelled()

    # ... and it may end anywhere in the last row's band, for the same
    # reason: an outro the tab does not write costs nothing here.
    k = int(np.argmin(rows[(n - 1) % 3]))
    out: list[tuple[int, int]] = []
    i = n - 1
    while i >= 0:
        out.append((i, int(lo[i] + k)))
        step = came[i][k]
        if step == 0:
            break
        di, dj, _ = STEPS[step - 1]
        k += int(lo[i] - lo[i - di]) - dj
        i -= di
    out.reverse()
    return np.array(out, dtype=np.int64)


def map_of(tab: np.ndarray, rec: np.ndarray, fps: float,
           band_s: float = MAX_LAG_S,
           progress: Callable[[float], bool] | None = None) -> np.ndarray:
    """(tab seconds, recording seconds), one row per tab row.

    `band_s` is `autosync.MAX_LAG_S` rather than a constant of its own: how
    far the recording may sit from the tab is one question and it already
    has an answer.
    """
    found = path(tab, rec, int(band_s * fps), progress)
    if len(found) == 0:
        return np.zeros((0, 2))
    # A (2,1) step skips a tab row, so the path does not answer for every
    # moment; the line between the rows it did visit does.
    want = np.arange(found[0, 0], found[-1, 0] + 1)
    return np.stack([want / fps,
                     np.interp(want, found[:, 0], found[:, 1]) / fps], axis=1)


def recording_at(found: np.ndarray, song_s: float | np.ndarray):
    """Where in the recording these song seconds are."""
    if len(found) == 0:
        return song_s
    return np.interp(song_s, found[:, 0], found[:, 1])


def points_of(found: np.ndarray, tolerance_ms: float = SIMPLIFY_MS
              ) -> list[tuple[float, float]]:
    """The map as the `(song ms, offset ms)` pairs the app stores.

    The offset is the negative of the lag, the same convention
    `autosync.points_from_rows` uses -- a recording that says a passage
    later than the tab does has to be played from earlier in the file.
    """
    if len(found) < 3:
        return []
    song = np.arange(found[0, 0], found[-1, 0], SAMPLE_S)
    rec = recording_at(found, song)
    thinned = simplify([(s * 1000.0, (s - r) * 1000.0)
                        for s, r in zip(song, rec)], tolerance_ms)
    return [(round(a, 1), round(b, 1)) for a, b in thinned]


# How many opening bars have to agree for the labelling's own anchor to be
# safe. Eight because that is two four-bar phrases -- enough that one wrong
# bar cannot carry the vote, and short enough to sit inside any song's first
# section. Not fitted against anything: the labelling it protects is not
# built yet, and this is the constant to re-measure once it is.
HEAD_BARS = 8


def agreement(bar_starts_ms, a_at, b_at, tolerance_ms: float) -> dict:
    """How far two coarse maps disagree about where each bar is.

    This is the only question the labelling asks of them -- which tracked
    downbeat is the tab's first bar -- and it needs half a bar, not
    milliseconds. Measured over the six songs here, the listening and the
    DTW path agree within half a bar on 100 %, 99 %, 98 %, 88 % and 87 % of
    five songs' bars and on **67 %** of Godsmack's, which is the one song on
    record as unreadable by the listening. So the disagreement is a signal
    and not noise.

    `a_at` and `b_at` each answer "where in the recording is this song
    millisecond", so this says nothing about which of the two is right --
    only whether they would label the bars the same way.
    """
    bars = list(bar_starts_ms)
    if not bars or tolerance_ms <= 0:
        return dict(bars=len(bars), agree=0.0, median_ms=0.0, worst_ms=0.0)
    gaps = np.array([abs(float(a_at(b)) - float(b_at(b))) for b in bars])
    ok = gaps <= tolerance_ms
    bad = [i for i, fine in enumerate(ok) if not fine]
    # WHERE they disagree, not only how often: the snap is per bar, so a
    # disagreement in the outro costs the outro's labelling and nothing
    # else, while one in the first bars costs the whole song. Reported
    # separately because 88 % with a 13.7 s worst and 87 % with a 1.3 s
    # worst read identically as a share and are not the same situation.
    head = ok[:min(len(ok), HEAD_BARS)]
    return dict(bars=len(bars),
                agree=float(ok.mean()),
                head_agree=float(head.mean()) if len(head) else 0.0,
                first_bad=bad[0] if bad else -1,
                bad=len(bad),
                median_ms=float(np.median(gaps)),
                worst_ms=float(gaps.max()))


def half_bar_ms(bar_starts_ms) -> float:
    """Half the song's median bar, which is what `agreement` is judged at.

    The median rather than each bar's own length: a 2/4 bar in the middle of
    a 4/4 song must not make the tolerance there half of what it is
    everywhere else, because a labelling is right or wrong about the whole
    song.
    """
    bars = list(bar_starts_ms)
    if len(bars) < 2:
        return 0.0
    return float(np.median(np.diff(np.asarray(bars, dtype=float)))) / 2.0
