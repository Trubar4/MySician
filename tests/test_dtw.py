"""The monotone path, and the two faults that collapsed it.

Both were found by a control rather than by reading the code, and each has a
test here that fails on the spelling that was wrong:

- the band offsets entered the step shift with the wrong SIGN, which drags
  the path two rows sideways per step and pins it to the band edge;
- the step weights were not normalised over the tab axis, so the (2,1) step
  was cheap per tab row and the path simply took it. That one canNOT be
  caught from here and the class below says why; the module carries the
  real-song measurement instead.

The 0.41 the first run produced was the SIGN, not the weights. Both were
wrong at once and the weight change alone moved nothing -- see the
retraction in the module.
"""
from __future__ import annotations

import numpy as np
import pytest

from pickhero.audio import dtw
from pickhero.audio.autosync import Cancelled
from pickhero.audio.syncmap import SyncMap

FPS = 21.533


def chroma(classes, hold: int = 6) -> np.ndarray:
    """A chroma matrix holding each pitch class for `hold` rows.

    Deliberately clean, and the limit that creates is stated in
    `TestTheWeightsAreNormalisedOverTheTabAxis`: here the matching cell
    costs 0 and every other costs 1, so no step weighting can bias the
    path. Noise was added to try to close that and measured away -- even
    with INDEPENDENT noise on each side, at every level from 0.3 to 1.5,
    the rate came back 1.050 either way. A fixture cannot contain this one.
    """
    out = np.zeros((len(classes) * hold, 12), dtype=np.float32)
    for i, k in enumerate(classes):
        out[i * hold:(i + 1) * hold, k % 12] = 1.0
    return out


def tune(n: int, seed: int = 7) -> list[int]:
    """A sequence with no short repeat, so a window has one honest answer."""
    rng = np.random.default_rng(seed)
    return [int(x) for x in rng.integers(0, 12, n)]


def stretched(a: np.ndarray, factor: float) -> np.ndarray:
    """The same content read back at another speed."""
    want = np.arange(0, len(a) * factor)
    src = np.clip((want / factor).astype(int), 0, len(a) - 1)
    return a[src]


def fitted_rate(found: np.ndarray) -> float:
    return float(np.polyfit(found[:, 0], found[:, 1], 1)[0])


class TestItRecoversAnOffsetItWasNotTold:
    """The sign test. Fails on the band-offset sign that was wrong."""

    @pytest.mark.parametrize("lead_rows", [0, 20, 60, 120])
    def test_a_recording_with_an_intro_is_found_where_it_is(self, lead_rows):
        tab = chroma(tune(120))
        rec = np.concatenate([np.zeros((lead_rows, 12), dtype=np.float32),
                              tab.copy()])
        found = dtw.map_of(tab, rec, FPS, band_s=10.0)
        assert len(found) > 0
        # In the middle of the song, where neither free end can flatter it.
        mid = found[len(found) // 2]
        want = mid[0] + lead_rows / FPS
        assert abs(mid[1] - want) < 0.5, f"{mid[1]:.2f} s, wanted {want:.2f}"

    def test_the_path_does_not_sit_on_the_band_edge(self):
        """What the wrong sign produced: a constant offset at ±the band."""
        tab = chroma(tune(150))
        rec = tab.copy()
        band_s = 8.0
        found = dtw.map_of(tab, rec, FPS, band_s=band_s)
        offsets = found[:, 1] - found[:, 0]
        assert np.abs(offsets).max() < band_s / 2, (
            f"offsets reach {np.abs(offsets).max():.1f} s of a "
            f"{band_s:.1f} s band")


class TestTheWeightsAreNormalisedOverTheTabAxis:
    """The weighting is asserted as a PROPERTY and not by behaviour.

    The rate tests below pass on equal weights, and that is not a gap that
    can be closed here: a synthetic fixture's matching cell costs 0 while
    every other costs 1, so the weighting has nothing to bias. On the six
    real songs it is worth 1.5 to 15 points of rate -- Born To Be My Baby
    reads 0.9897 against 0.8439, Thunder 0.9977 against 0.9420 -- and that
    measurement lives in the module, beside the weights it is about.

    The rate tests are here for the other fault, the band-offset sign,
    which they do catch: ten of these tests fail on it.
    """

    @pytest.mark.parametrize("factor", [1.0, 1.05, 0.95])
    def test_a_recording_at_another_speed_reads_that_speed(self, factor):
        tab = chroma(tune(160))
        rec = stretched(tab, factor)
        found = dtw.map_of(tab, rec, FPS, band_s=10.0)
        assert abs(fitted_rate(found) - factor) < 0.02, (
            f"read {fitted_rate(found):.4f}, played {factor:.4f}")

    def test_the_weights_really_are_one_local_cost_per_tab_row(self):
        """The property the rate test rests on, asserted directly."""
        for di, _dj, weight in dtw.STEPS:
            assert weight == float(di), (di, weight)


class TestThePathOnlyEverMovesForward:

    def test_the_recording_never_goes_backwards(self):
        tab = chroma(tune(200))
        # The same four-bar loop four times over, which is what makes the
        # listening answer backwards. This may not.
        loop = tune(20)
        rec = chroma(loop * 10)
        found = dtw.map_of(tab, rec, FPS, band_s=20.0)
        if len(found):
            assert np.all(np.diff(found[:, 1]) >= -1e-9)

    def test_every_tab_row_is_answered(self):
        """A (2,1) step skips a tab row; the map must still answer for it."""
        tab = chroma(tune(100))
        rec = stretched(tab, 0.92)
        found = dtw.map_of(tab, rec, FPS, band_s=10.0)
        rows = np.round(found[:, 0] * FPS).astype(int)
        assert np.all(np.diff(rows) == 1)


class TestItRefusesRatherThanRaises:

    @pytest.mark.parametrize("n_tab,n_rec", [(0, 100), (100, 0), (2, 2),
                                             (1, 500)])
    def test_too_little_to_compare_is_an_empty_map(self, n_tab, n_rec):
        tab = np.zeros((n_tab, 12), dtype=np.float32)
        rec = np.zeros((n_rec, 12), dtype=np.float32)
        assert len(dtw.map_of(tab, rec, FPS)) == 0

    def test_a_band_of_nothing_is_an_empty_map(self):
        tab = chroma(tune(50))
        assert len(dtw.map_of(tab, tab.copy(), FPS, band_s=0.0)) == 0

    def test_recording_at_answers_even_with_no_map(self):
        empty = np.zeros((0, 2))
        assert dtw.recording_at(empty, 12.5) == 12.5


class TestTheProgressLine:

    def test_it_moves_and_ends_before_one(self):
        seen: list[float] = []
        tab = chroma(tune(400))
        dtw.map_of(tab, tab.copy(), FPS, band_s=5.0,
                   progress=lambda f: seen.append(f) or True)
        assert seen, "nothing reported at all"
        assert seen == sorted(seen)
        assert 0.0 < seen[0] and seen[-1] <= 1.0

    def test_saying_no_stops_it(self):
        tab = chroma(tune(400))
        with pytest.raises(Cancelled):
            dtw.map_of(tab, tab.copy(), FPS, band_s=5.0,
                       progress=lambda _f: False)


class TestThePointsAreTheOnesTheAppStores:

    def test_a_syncmap_built_from_them_follows_the_path(self):
        tab = chroma(tune(200))
        rec = np.concatenate([np.zeros((40, 12), dtype=np.float32),
                              stretched(tab, 1.02)])
        found = dtw.map_of(tab, rec, FPS, band_s=10.0)
        held = SyncMap(dtw.points_of(found), made=True)
        probes = np.linspace(found[0, 0], found[-1, 0], 400)
        err = np.array([abs(held.recording_at(s * 1000.0) / 1000.0
                            - float(dtw.recording_at(found, s))) * 1000.0
                        for s in probes])
        # The median and the ninetieth, because the WORST is not the
        # thinning: measured on this fixture it is 139 ms at a 5 ms
        # tolerance with 48 points and 153 ms at 100 ms with 2, so it does
        # not respond to the tolerance at all. It is the path's own one-to-
        # three-row jitter at 46 ms a row -- the same thing that puts this
        # map at 100-300 ms on real songs, and the reason it is a second
        # opinion about bars rather than a map.
        assert np.median(err) < 25.0, f"median {np.median(err):.0f} ms"
        assert np.percentile(err, 90) < 60.0, \
            f"p90 {np.percentile(err, 90):.0f} ms"

    def test_the_offset_is_the_negative_of_the_lag(self):
        """A recording that says a passage LATER gets a negative offset."""
        tab = chroma(tune(120))
        rec = np.concatenate([np.zeros((60, 12), dtype=np.float32),
                              tab.copy()])
        points = dtw.points_of(dtw.map_of(tab, rec, FPS, band_s=10.0))
        assert points
        middle = points[len(points) // 2]
        assert middle[1] < -1000.0, middle

    def test_a_map_of_nothing_has_no_points(self):
        assert dtw.points_of(np.zeros((0, 2))) == []


class TestTheAgreementIsAboutLabellingAndNotAboutAccuracy:

    def test_one_map_against_itself_agrees_everywhere(self):
        bars = [i * 2000.0 for i in range(40)]
        same = lambda ms: ms - 500.0          # noqa: E731
        how = dtw.agreement(bars, same, same, dtw.half_bar_ms(bars))
        assert how["agree"] == 1.0
        assert how["head_agree"] == 1.0
        assert how["first_bad"] == -1
        assert how["worst_ms"] == 0.0

    def test_a_whole_bar_apart_agrees_nowhere(self):
        bars = [i * 2000.0 for i in range(40)]
        how = dtw.agreement(bars, lambda ms: ms,
                            lambda ms: ms + 1500.0,
                            dtw.half_bar_ms(bars))
        assert how["agree"] == 0.0
        assert how["bad"] == 40

    def test_a_late_disagreement_leaves_the_opening_safe(self):
        """The distinction the share alone cannot make."""
        bars = [i * 2000.0 for i in range(40)]
        how = dtw.agreement(
            bars, lambda ms: ms,
            lambda ms: ms + (0.0 if ms < 60000.0 else 9000.0),
            dtw.half_bar_ms(bars))
        assert how["head_agree"] == 1.0
        assert how["agree"] < 1.0
        assert how["first_bad"] == 30

    def test_an_early_disagreement_is_named_as_one(self):
        bars = [i * 2000.0 for i in range(40)]
        how = dtw.agreement(
            bars, lambda ms: ms,
            lambda ms: ms + (9000.0 if ms < 6000.0 else 0.0),
            dtw.half_bar_ms(bars))
        assert how["head_agree"] < 1.0
        assert how["agree"] > 0.9, "the share alone would call this fine"

    def test_no_bars_and_no_tolerance_answer_rather_than_raise(self):
        assert dtw.agreement([], lambda ms: ms, lambda ms: ms, 500.0)["agree"] \
            == 0.0
        assert dtw.agreement([0.0, 1.0], lambda ms: ms, lambda ms: ms,
                             0.0)["agree"] == 0.0


class TestHalfABarIsTheSongsMedian:

    def test_one_odd_bar_does_not_move_it(self):
        bars = [0.0, 2000.0, 4000.0, 5000.0, 7000.0, 9000.0, 11000.0]
        assert dtw.half_bar_ms(bars) == 1000.0

    def test_fewer_than_two_bars_has_no_answer(self):
        assert dtw.half_bar_ms([]) == 0.0
        assert dtw.half_bar_ms([1000.0]) == 0.0
