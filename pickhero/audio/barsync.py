"""Bar lines tracked on the RECORDING, labelled by two coarse maps.

Every other sync source in this app starts from the TAB and asks where each
stretch of it sits in the recording. This one starts from the recording: the
downbeat tracker says where its bar lines are (`audio/downbeats.py`), which
is a list of times with no idea which bar is which, and the only thing left
to decide is the LABELLING -- which tracked downbeat is tab bar 1.

**Why it is worth the forty seconds.** Measured against Songsterr's own
149-point map for Born To Be My Baby -- another party, another method, the
one referee here from outside this app's chroma machinery:

| | median |
|---|---|
| the listening's stored map | 42 ms |
| the DTW path | 91 ms |
| **tracked downbeats** | **12.5 ms** |

And the same measurement reproduced the "the recording runs about 1.2 %
slower throughout" that a chapter written weeks earlier had found by hand.

**The labelling is translation-degenerate, which is why it needs two
opinions.** A whole-bar index shift is absorbed by the fitted constant, so
no line fit can recover it: swept over k = -6..+6 the best fit lands on the
search edge on all six songs here. Only musical content -- or a person --
can say which bar is which. So a COARSE map labels the downbeats and the
downbeats supply the precision, and the labelling is trusted only where two
independent coarse maps agree about it. Within half a bar, over the six
songs with a tab and a recording:

| song | tracked / written | agree | head | first bad | labelled |
|---|---|---|---|---|---|
| Thunder | 90 / 91 | **100 %** | 100 % | -- | **90** |
| Born To Be My Baby | 150 / 149 | 99 % | 100 % | bar 106 | **148** |
| I'd Die For You | 147 / 147 | 98 % | 100 % | bar 111 | **147** |
| Kid Rock | 193 / 194 | 87 % | **88 %** | **bar 3** | refused |
| What's Up | 68 / 80 | 86 % | **88 %** | **bar 1** | refused |
| Godsmack | 130 / 138 | **68 %** | 100 % | bar 26 | refused |

Measured end to end through this module, 36-70 s a song, and it reproduces
the agreement shares the two coarse maps were compared at on their own.

**The disagreement is a signal and not noise:** Godsmack is the one song
every earlier measurement in this project names as unreadable by the
listening, and What's Up is the four-chord loop whose windows read +9.9,
-34.4, -6.2 and +21.1 s. So the consensus check refuses exactly the songs
that should be refused, and **three of the six are labelled with nothing
asked of the player at all**.

**Both gates earn their place on that table, which is why neither is
dropped.** Godsmack fails the share and passes the head; Kid Rock and
What's Up fail both. So a share-only rule would still refuse all three, and
a HEAD-only rule would label Godsmack off a listening that is known to be
wrong there -- which is the expensive mistake, because the head is the
anchor the whole labelling hangs off.

**It is NOT part of `auto`, deliberately.** `auto` runs by itself when a
song opens, and this is a 40-75 second compute plus a 3.2 MB one-off
download of weights that are licensed for non-commercial use only. A
default that spends either without being asked is the wrong default. It is
chosen per song with Alt+S, and the result is cached beside the tab, so it
is once per song.
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable, Sequence

import numpy as np

from pickhero.audio import autosync, downbeats, dtw
from pickhero.audio.autosync import Cancelled, SIMPLIFY_MS  # noqa: F401
from pickhero.audio.syncmap import SyncMap
from pickhero.tabs.timeline import Timeline

# How much of the song's bars the two coarse maps must agree about before the
# labelling is taken without asking. Reasoned rather than fitted, and the
# shares it sits between are the table above: 100, 99 and 98 % on the three
# songs whose listening is sound, 87, 86 and 68 % on the three this project
# has already written up as hard. Anything from 0.88 to 0.98 separates the
# same two groups, so this is not a knife edge -- but it is fitted against
# six songs and no more, and it is the constant to re-measure first if a
# song that should be labelled is refused.
NEEDS_HAND = 0.90

# Where the tracking ends and the coarse maps begin, as a share of the whole
# run. Measured: the tracking is 40-75 s, the decode and chroma about 1 s,
# the DTW path 0.5 s and the drift curve 0.1 s -- so everything after the
# tracker is rounding error, and a bar that crawled to 80 % and then jumped
# would be honest about the cost of each stage and useless as a countdown.
TRACK_SPAN = 0.80
CHROMA_SPAN = 0.12
PATH_SPAN = 0.05


def label(bar_starts_ms: Sequence[float], bar_times_s: Sequence[float],
          coarse_at: Callable[[float], float],
          tolerance_ms: float) -> list[tuple[float, float]]:
    """Pair each tab bar with the tracked downbeat that is its own.

    Returns `(song ms, recording ms)` for every bar a downbeat answers for.

    **Per bar, not one index shift.** A shift would be monotone by
    construction and is wrong on real material: the tracker finds 68 bars
    where What's Up writes 80 (ten of which carry no note at all), 130
    against Godsmack's 138 and 193 against Kid Rock's 194, so a single
    offset cannot hold across a song the tracker dropped a bar in the
    middle of. Per bar, a dropped bar costs that one bar its point and the
    map interpolates over it.

    **Monotone anyway, by refusing a downbeat that is not after the last
    one taken.** The map's inverse has to be a function -- `SyncMap.song_at`
    interpolates over the points' recording positions -- so two bars
    claiming one downbeat is not a map at all. Greedy: an early bar can take
    a downbeat its neighbour wanted, and then the neighbour gets no point,
    which is the same honest loss as a bar the tracker missed. With a coarse
    map right to within half a bar each bar's nearest downbeat is its own,
    so this does not bite on the songs measured; where it does, it costs a
    point rather than placing a wrong one.
    """
    times = np.asarray(list(bar_times_s), dtype=float) * 1000.0
    if len(times) == 0 or tolerance_ms <= 0:
        return []
    out: list[tuple[float, float]] = []
    after = -np.inf
    for start in bar_starts_ms:
        want = float(coarse_at(float(start)))
        found = float(times[int(np.argmin(np.abs(times - want)))])
        if abs(found - want) > tolerance_ms or found <= after:
            continue
        out.append((float(start), found))
        after = found
    return out


def _blank(timeline: Timeline) -> dict:
    """The report before anything has been measured."""
    return {
        "source": "downbeats",
        "readable": False, "points": [],
        "measures": len(list(timeline.measures)),
        "tracked_bars": 0, "labelled": 0,
        "agree": 0.0, "head_agree": 0.0, "first_bad": -1,
        "half_bar_ms": 0.0, "needs_hand": True, "spikes": 0,
        "covered": None, "song_s": timeline.duration_ms / 1000.0,
        "tab_s": timeline.duration_ms / 1000.0, "recording_s": 0.0,
        "key_gaps": [], "listening": None,
        "windows": 0, "usable": 0, "ambiguous": 0,
        "took_s": 0.0, "from_cache": False, "weights_fetched": False,
        # What the tracked bar lines say the written tempo should be. Read
        # off the MEDIAN bar, so it needs no labelling and is therefore the
        # one answer that survives a song the coarse maps cannot place.
        "tempo_gap": None,
        "bpm_band": (0.0, 0.0),
    }


def measure(timeline: Timeline, audio_path: str | Path,
            tab_path: str | Path | None = None,
            progress: Callable[[float, str, float], bool] | None = None,
            tolerance_ms: float = SIMPLIFY_MS,
            use_cache: bool = True) -> dict:
    """Track this recording's bar lines and label them against the tab.

    `timeline` is the WHOLE song -- every pitched track -- for the same
    reason the listening reads the file rather than the track being
    practised: a recording is the whole band, and one guitar line is most of
    the evidence thrown away. Its bar grid is the file's, so the bars being
    labelled are the bars the app draws.

    `progress(fraction, what, seconds_left)` may return False to abandon the
    run, which raises `Cancelled` -- the same exception the listening
    raises, so a caller already handling one handles both.
    """
    report = _blank(timeline)
    bar_starts = [m.start_ms for m in timeline.measures]
    if len(bar_starts) < 2:
        return report

    def say(base: float, span: float, what: str):
        if progress is None:
            return None
        return lambda f: progress(base + span * f, what, 0.0)

    tracked = downbeats.track(
        audio_path, timeline,
        (lambda f, what, left: progress(TRACK_SPAN * f, what, left))
        if progress else None,
        tab_path=tab_path, use_cache=use_cache)
    report.update(tracked_bars=tracked.bars, took_s=tracked.took_s,
                  from_cache=tracked.from_cache, bpm_band=tracked.bpm_band,
                  tempo_gap=downbeats.tempo_gap(timeline, tracked))
    if tracked.bars < 2:
        return report

    samples, rate = autosync.decode(audio_path)
    report["recording_s"] = (len(samples) / rate) if rate else 0.0
    rec, fps = autosync.chroma_of_audio(
        samples, rate, say(TRACK_SPAN, CHROMA_SPAN, "listening"))
    tab = autosync.chroma_of_timeline(timeline, fps)
    if len(rec) == 0 or len(tab) == 0:
        return report

    # The listening is the first coarse opinion, and the one the labelling
    # snaps with where the two agree: measured held out through the real
    # SyncMap it beats the DTW path's median by a factor of five to twenty
    # on every one of the six songs, and beats it against the outside
    # referee too (42 ms against 91). The DTW path is here to DISAGREE,
    # which is a different job from being right.
    rows = autosync.drift_curve(
        tab, rec, fps,
        say(TRACK_SPAN + CHROMA_SPAN, 1.0 - TRACK_SPAN - CHROMA_SPAN
            - PATH_SPAN, "comparing"))
    heard = autosync.read_report(rows, timeline)
    heard["points"] = autosync.points_from_rows(rows, tolerance_ms)
    heard["source"] = "listen"
    report.update(windows=heard["windows"], usable=heard["usable"],
                  ambiguous=heard["ambiguous"], listening=heard)
    # The chroma is in hand here and nowhere else, so the key check is free
    # -- and a tab written in another key is exactly what an unreadable
    # measurement looks like from the outside.
    report["key_gaps"] = autosync.key_check(tab, rec, fps, rows)
    if len(heard["points"]) < 2:
        # No coarse map at all, so there is nothing for the second opinion
        # to agree WITH. The downbeats are tracked and cached either way,
        # which is the expensive half: a later Ctrl+S costs seconds.
        return report

    found = dtw.map_of(tab, rec, fps,
                       progress=say(1.0 - PATH_SPAN, PATH_SPAN, "comparing"))
    if len(found) < 3:
        return report

    heard_map = SyncMap(heard["points"])
    half = dtw.half_bar_ms(bar_starts)
    agree = dtw.agreement(
        bar_starts, heard_map.recording_at,
        lambda ms: float(dtw.recording_at(found, ms / 1000.0)) * 1000.0,
        half)
    report.update(agree=agree["agree"], head_agree=agree["head_agree"],
                  first_bad=agree["first_bad"], half_bar_ms=half)
    # BOTH gates, and neither alone is enough. The share says how much of
    # the song rests on one opinion; the HEAD says whether the anchor the
    # whole labelling hangs off is safe, and Godsmack's opening agrees
    # perfectly while its later bars part company -- so a share-only rule
    # would label that song off a listening that is known to be wrong
    # there, and a head-only rule would label What's Up off one that is
    # wrong from bar 1.
    report["needs_hand"] = not (agree["head_agree"] >= 1.0
                                and agree["agree"] >= NEEDS_HAND)
    if report["needs_hand"]:
        return report

    pairs = label(bar_starts, tracked.bar_times, heard_map.recording_at, half)
    report["labelled"] = len(pairs)
    raw = [(song, song - rec_ms) for song, rec_ms in pairs]
    # The same repair the bar-map path makes, for the same reason: a tracker
    # that puts one bar line where no drift could put it is a point that
    # `SyncMap` would otherwise spread over the music at its own rate clamp.
    kept = autosync.without_spikes(raw)
    report["spikes"] = len(raw) - len(kept)
    points = [(round(a, 1), round(b, 1))
              for a, b in autosync.simplify(kept, tolerance_ms)]
    report["points"] = points
    report["readable"] = len(points) >= 2
    if points:
        report["covered"] = (points[0][0] / 1000.0, points[-1][0] / 1000.0)
    return report
