"""Finding the sync points by listening, instead of asking for five of them.

The control that matters is the one with NO drift at all: a recording sitting
exactly on the tab's grid must come back saying so. That control is what
caught the analysis window being counted from its first sample rather than its
middle -- a +50 ms shift with only 10 ms of scatter, which is a bias and not
noise, and half the budget of the 100 ms this exists to get under.
"""

import time
import numpy as np
import pytest

from pickhero.audio import autosync
from pickhero.audio.syncmap import SyncMap
from pickhero.tabs.timeline import (MeasureInfo, NoteEvent, SongMetadata,
                                    Timeline)

SR = 44100


def _song(seconds=90.0, per_second=4):
    """A tune with enough different pitches to be told apart from itself."""
    rng = np.random.default_rng(7)
    notes, measures = [], []
    step = 1000.0 / per_second
    for i in range(int(seconds * per_second)):
        notes.append(NoteEvent(
            timestamp_ms=i * step, duration_ms=step,
            midi_note=int(40 + rng.integers(0, 24)),
            string=1 + i % 6, fret=i % 12, measure=i // 4))
    for bar in range(int(seconds * per_second / 4)):
        measures.append(MeasureInfo(index=bar, start_ms=bar * 4 * step,
                                    end_ms=(bar + 1) * 4 * step))
    return Timeline(notes, SongMetadata(title="t", tempo=120),
                    measures=measures)


def _recording(timeline, truth: SyncMap, decay=2.0):
    """The same music, played where `truth` says the recording has it."""
    span = timeline.duration_ms / 1000.0 + 5.0
    out = np.zeros(int(span * SR) + SR, dtype=np.float32)
    clock = np.arange(len(out)) / SR
    for note in timeline.notes:
        start = truth.recording_at(note.timestamp_ms) / 1000.0
        stop = start + max(note.duration_ms / 1000.0, 0.2)
        a, b = int(start * SR), int(stop * SR)
        if a < 0 or b > len(out):
            continue
        freq = 440.0 * 2 ** ((note.midi_note - 69) / 12)
        seg = clock[a:b] - clock[a]
        envelope = np.exp(-seg * decay)
        for harmonic, amp in ((1, 1.0), (2, 0.5), (3, 0.3)):
            out[a:b] += (np.sin(2 * np.pi * freq * harmonic * seg)
                         * envelope * amp * 0.1).astype(np.float32)
    return out


def _rows(timeline, truth, decay=2.0):
    rec, fps = autosync.chroma_of_audio(_recording(timeline, truth, decay), SR)
    tab = autosync.chroma_of_timeline(timeline, fps)
    return autosync.drift_curve(tab, rec, fps)


def _signed_errors(timeline, truth, decay=2.0):
    rows = _rows(timeline, truth, decay)
    return [(-lag * 1000.0)
            - truth.offset_at((at + autosync.WINDOW_S / 2) * 1000.0)
            for at, lag in autosync.usable_rows(rows)]


class TestTheControlThatMustReadZero:
    """A recording exactly on the grid. Anything this reports is the
    measurement's own error, and there is nowhere else for it to come from."""

    def test_a_recording_with_no_drift_reads_no_drift(self):
        song = _song()
        errors = _signed_errors(song, SyncMap([(0.0, 0.0), (90_000.0, 0.0)]))
        assert len(errors) >= 5
        assert abs(float(np.median(errors))) < 50.0

    def test_and_the_answer_does_not_depend_on_how_long_notes_ring(self):
        """A shift that changes with the music is the two sides describing
        different stretches of time -- which is what the smoothing fixes."""
        song = SyncMap([(0.0, 0.0), (90_000.0, 0.0)])
        short = float(np.median(_signed_errors(_song(), song, decay=4.0)))
        long_ = float(np.median(_signed_errors(_song(), song, decay=0.5)))
        assert abs(short - long_) < 40.0

    def test_the_scatter_is_small_enough_to_be_worth_reading(self):
        errors = _signed_errors(_song(), SyncMap([(0.0, 0.0), (90_000.0, 0.0)]))
        assert float(np.std(errors)) < 30.0


class TestItFindsADriftThatIsReallyThere:

    def _truth(self):
        # Opposite directions, which is what no single rate can express.
        return SyncMap([(0.0, 0.0), (45_000.0, -450.0), (90_000.0, -150.0)])

    def test_the_points_follow_the_curve(self):
        song = _song()
        truth = self._truth()
        points, rows = (autosync.points_from_rows(_rows(song, truth)), None)
        assert len(points) >= 3
        found = SyncMap(points)
        worst = max(abs(found.offset_at(t) - truth.offset_at(t))
                    for t in range(0, 90_000, 1000))
        assert worst < 200.0

    def test_and_that_is_far_better_than_no_sync_at_all(self):
        song = _song()
        truth = self._truth()
        found = SyncMap(autosync.points_from_rows(_rows(song, truth)))
        nothing = max(abs(truth.offset_at(t)) for t in range(0, 90_000, 1000))
        worst = max(abs(found.offset_at(t) - truth.offset_at(t))
                    for t in range(0, 90_000, 1000))
        assert worst < nothing / 3


class TestTheSubFrameRefinement:
    """Without it the answer can only ever be a whole analysis frame."""

    def test_a_peak_between_two_samples_is_found(self):
        lags = np.array([-2, -1, 0, 1, 2])
        scores = np.array([0.0, 0.6, 1.0, 0.8, 0.0])
        assert 0.0 < autosync._refine(lags, scores, 2) < 0.5

    def test_a_symmetric_peak_stays_where_it_is(self):
        lags = np.array([-1, 0, 1])
        scores = np.array([0.5, 1.0, 0.5])
        assert autosync._refine(lags, scores, 1) == pytest.approx(0.0)

    def test_an_edge_is_left_alone(self):
        lags = np.array([0, 1, 2])
        scores = np.array([1.0, 0.5, 0.2])
        assert autosync._refine(lags, scores, 0) == 0.0

    def test_and_so_is_something_that_is_not_a_peak(self):
        lags = np.array([-1, 0, 1])
        scores = np.array([0.2, 0.3, 0.9])       # still climbing
        assert autosync._refine(lags, scores, 1) == 0.0


class TestWhatIsThrownAway:

    def _steady(self, seconds=120, rate=0.001):
        """A song's worth of windows on a straight line.

        A song's worth, because a section is only fitted once it is four
        readings and thirty seconds long -- below that a "section" is one
        reading calling itself a trend, and What's Up produces seventeen of
        them. So a fixture of four windows over eighteen seconds is not a
        short test, it is not a song.
        """
        return [(float(t), t * rate, 0.05) for t in range(0, seconds, 6)]

    def test_a_window_that_could_not_tell_two_choruses_apart(self):
        rows = self._steady()
        rows[2] = (rows[2][0], rows[2][1], 0.001)
        kept = autosync.usable_rows(rows)
        assert rows[2][0] not in [at for at, _ in kept]
        assert len(kept) == len(rows) - 1

    def test_a_window_that_matched_the_wrong_chorus(self):
        rows = self._steady()
        rows.insert(9, (rows[9][0] + 1.0, 20.0, 0.05))   # twenty seconds away
        kept = autosync.usable_rows(rows)
        assert all(abs(lag) < 1.0 for _, lag in kept)
        assert len(kept) == len(rows) - 1

    def test_too_few_windows_is_no_answer_rather_than_a_bad_one(self):
        assert autosync.usable_rows([(0.0, 0.0, 0.9), (6.0, 0.1, 0.9)]) == []
        assert autosync.points_from_rows([(0.0, 0.0, 0.9)]) == []


class TestThinningKeepsOnlyMeasuredPoints:

    def test_a_straight_line_needs_two_points(self):
        rows = [(t, -t * 0.01, 0.05) for t in range(0, 120, 6)]
        points = autosync.points_from_rows(rows)
        assert len(points) == 2

    def test_a_bend_keeps_the_bend(self):
        def lag(t):
            return -t * 0.01 if t <= 60 else -(120 - t) * 0.01
        rows = [(t, lag(t), 0.05) for t in range(0, 121, 6)]
        points = autosync.points_from_rows(rows)
        assert 3 <= len(points) <= 6
        # the corner is one of the MEASURED places, not an invention
        assert any(abs(at - (60 + autosync.WINDOW_S / 2) * 1000) < 1.0
                   for at, _ in points)

    def test_every_point_is_one_that_was_measured(self):
        rows = [(t, -np.sin(t / 20.0), 0.05) for t in range(0, 180, 6)]
        measured = {round((at + autosync.WINDOW_S / 2) * 1000.0, 1)
                    for at, _, _ in rows}
        assert all(at in measured for at, _ in autosync.points_from_rows(rows))

    def test_the_offset_is_the_negative_of_the_lag(self):
        """A recording that says this passage LATER than the tab has to be
        played from earlier in the file, which is a negative offset here."""
        rows = [(t, 0.5, 0.05) for t in range(0, 60, 6)]
        points = autosync.points_from_rows(rows)
        assert all(off == pytest.approx(-500.0) for _, off in points)


class TestASongThatRepeatsItself:
    """Godsmack's "Awake": a metal song whose riffs recur, so a window
    regularly matches the WRONG repeat. The lags came back in plateaus about
    8 s apart, stepping from +10.9 s down to -17.9 s over the song -- and a
    straight line fits that staircase at -12 % perfectly, so the outlier
    filter found nothing to drop and all nineteen were stored as sync points.
    The app then snapped the picture 4.8 s three times to follow them.

    A median is robust to a MINORITY of wrong readings. Whole clusters, each
    consistent with the next, are a majority.
    """

    def _staircase(self):
        """The shape the real song produced: plateaus a repeat-length apart,
        walking one way, with a small real drift inside each."""
        rows = []
        for i in range(24):
            at = i * 6.0
            plateau = -8.4 * (i // 4)          # a wrong repeat, every so often
            rows.append((at, 10.0 + plateau + at * 0.005, 0.05))
        return rows

    def test_the_fitted_drift_cannot_be_something_no_recording_does(self):
        rows = self._staircase()
        kept = autosync.usable_rows(rows)
        xs = [a for a, _ in kept]
        ys = [b for _, b in kept]
        slope, _ = autosync._robust_line(xs, ys)
        assert abs(slope) <= autosync.MAX_DRIFT_RATE

    def test_only_one_plateau_survives(self):
        """They cannot all be right: they disagree by whole repeat lengths."""
        kept = autosync.usable_rows(self._staircase())
        lags = [b for _, b in kept]
        assert lags, "everything was thrown away"
        assert max(lags) - min(lags) < 3.0, lags

    def test_and_it_is_the_one_most_windows_agree_on(self):
        kept = autosync.usable_rows(self._staircase())
        lags = [b for _, b in kept]
        # The first plateau holds four of the six groups' worth of readings.
        assert 9.0 < sum(lags) / len(lags) < 11.0

    def test_a_real_one_percent_drift_is_still_followed(self):
        """The bound must not eat the thing this exists to measure."""
        rows = [(i * 6.0, i * 6.0 * 0.01, 0.05) for i in range(30)]
        kept = autosync.usable_rows(rows)
        assert len(kept) == len(rows)
        slope, _ = autosync._robust_line([a for a, _ in kept],
                                         [b for _, b in kept])
        assert slope == pytest.approx(0.01, abs=0.002)

    def test_two_windows_too_close_together_say_nothing_about_a_rate(self):
        """The offset moves in fractions of a second and the noise is
        comparable, so a pair five seconds apart implies any rate at all."""
        rows = [(0.0, 0.0, 0.05), (5.0, 2.0, 0.05), (10.0, 0.1, 0.05),
                (60.0, 0.2, 0.05), (120.0, 0.3, 0.05)]
        slope, _ = autosync._robust_line([r[0] for r in rows],
                                         [r[1] for r in rows])
        assert abs(slope) <= autosync.MAX_DRIFT_RATE


class TestASpikeInAnOtherwiseGoodCurve:
    """Bad Omens, "Like a Villain". The recording really does drift against
    the tab -- 0.17 %, smooth, nine of the twelve stored points within 52 ms
    of the line. The other three sit 175, 561 and 1349 ms off it, which is 4,
    13 and 31 times the scatter and comfortably inside the three seconds the
    filter allowed. Each spike poisons the two sections around it: the stored
    map implied +22 %, -7.3 % and +9.3 %, one of them clamped at MAX_RATE.

    The wrong-chorus case is tens of seconds away, so the threshold fitted
    against it cannot see this at all.
    """

    def _like_a_villain(self):
        """The twelve points the app stored, read off the player's run log."""
        return [(10, -449), (28, -1767), (34, -444), (52, -326), (64, -344),
                (70, 215), (88, -368), (112, -260), (118, -89), (166, -203),
                (172, -172), (196, -183)]

    def _rows(self):
        return [(float(t), lag / 1000.0, 0.05)
                for t, lag in self._like_a_villain()]

    def test_the_three_spikes_are_dropped(self):
        kept = [int(at) for at, _ in autosync.usable_rows(self._rows())]
        assert kept == [10, 34, 52, 64, 88, 112, 166, 172, 196]

    def test_and_the_drift_that_is_really_there_survives(self):
        kept = autosync.usable_rows(self._rows())
        slope, _ = autosync._robust_line([a for a, _ in kept],
                                         [b for _, b in kept])
        assert slope == pytest.approx(0.0017, abs=0.0005)

    def test_what_the_spikes_cost_on_the_map(self):
        """The number that makes this worth fixing: a jump the size of a bar
        against an error nobody can see."""
        from pickhero.audio.syncmap import SyncMap

        clean = [(t, off) for t, off in self._like_a_villain()
                 if t not in (28, 70, 118)]
        xs = np.array([t for t, _ in clean], float)
        ys = np.array([o for _, o in clean], float)
        a, b = np.polyfit(xs, ys, 1)

        def worst(points):
            m = SyncMap([(t * 1000.0, off) for t, off in points], 0.0)
            return max(abs(m.offset_at(t * 1000.0) - (a * t + b))
                       for t in np.arange(0, 205, 0.5))

        assert worst(self._like_a_villain()) > 1300.0
        assert worst(clean) < 100.0

    def test_a_song_whose_windows_agree_exactly_loses_nothing(self):
        """The floor. Without it the tolerance collapses onto a scatter of
        nothing and the least-agreeing window of a clean song is thrown away
        for disagreeing by a millisecond."""
        rows = [(i * 6.0, 0.5 + (i % 3) * 0.001, 0.05) for i in range(20)]
        assert len(autosync.usable_rows(rows)) == len(rows)

    def test_and_the_ceiling_still_holds_for_a_scattered_song(self):
        """A song whose windows scatter by seconds must not have its
        tolerance grow to match: a wrong chorus is what that would admit."""
        assert autosync.spike_tolerance([-4.0, 4.0, -4.0, 4.0]) \
            == autosync.OUTLIER_S


class TestABreakIsNotAnOutlier:
    """The fault this whole pass exists to fix.

    A single line was fitted to the WHOLE song, so a tab that repeats a
    section the record does not made every window after the repeat look like
    an outlier. Measured on the player's own files before it was changed:
    Godsmack kept 11 of 47 windows and covered 0:00-1:26 of 4:56, with three
    and a half minutes extrapolated from a line fitted to the first minute.
    """

    def _run(self, seconds, lag_at, margin=0.05):
        return [(float(t), lag_at(t), margin) for t in range(0, seconds, 6)]

    def _stepped(self):
        """Two minutes at one offset, two at another ten seconds away."""
        return self._run(240, lambda t: 0.0 if t < 120 else 10.0)

    def test_a_step_is_found_and_named(self):
        found = autosync.breaks_in(
            [(at, lag) for at, lag, _ in self._stepped()])
        assert len(found) == 1
        at, by = found[0]
        assert at == 120.0
        assert by == pytest.approx(10.0)

    def test_drift_alone_is_never_a_break(self):
        """A recording running five per cent fast is the fastest this allows,
        and it must not read as the song changing."""
        rows = self._run(240, lambda t: t * autosync.MAX_DRIFT_RATE)
        assert autosync.breaks_in([(a, b) for a, b, _ in rows]) == []

    def test_both_sides_of_a_step_are_kept(self):
        kept = autosync.usable_rows(self._stepped())
        assert any(at < 120 for at, _ in kept)
        assert any(at >= 120 for at, _ in kept)
        assert len(kept) >= 30

    def test_and_the_map_that_comes_out_covers_the_whole_song(self):
        points = autosync.points_from_rows(self._stepped())
        assert points
        first, last = points[0][0], points[-1][0]
        assert first < 60_000 and last > 180_000

    def test_a_window_that_jumps_and_comes_back_is_still_an_outlier(self):
        """A break is the curve moving and STAYING moved. Splitting at a
        one-window spike stranded the good readings after it in a section too
        small to fit -- measured on Bon Jovi's outro, five such spikes cost
        twelve readings and a minute and a half of coverage."""
        rows = self._run(240, lambda t: 0.0)
        rows[20] = (rows[20][0], 14.0, 0.05)
        kept = autosync.usable_rows(rows)
        assert all(abs(lag) < 1.0 for _, lag in kept)
        assert len(kept) == len(rows) - 1

    def test_a_section_too_short_to_mean_anything_is_not_fitted(self):
        """Below four readings and thirty seconds a section is one reading
        calling itself a trend."""
        short = [(0.0, 0.0), (6.0, 0.0), (12.0, 0.0)]
        assert not autosync.big_enough(short)
        assert autosync.big_enough([(t * 6.0, 0.0) for t in range(6)])


class TestSayingWhatCouldNotBeRead:
    """"28 of 51 windows usable" is a number nobody can act on."""

    def _rows(self, seconds, lag_at, margin=0.05):
        return [(float(t), lag_at(t), margin) for t in range(0, seconds, 6)]

    def test_a_clean_song_is_readable_and_has_no_breaks(self):
        report = autosync.read_report(self._rows(240, lambda t: t * 0.001))
        assert report["readable"] and report["breaks"] == []
        assert report["covered"][0] == 0.0

    def test_a_stepped_song_names_where(self):
        report = autosync.read_report(
            self._rows(240, lambda t: 0.0 if t < 120 else 10.0))
        assert report["readable"]
        assert [b.at_s for b in report["breaks"]] == [
            120.0 + autosync.WINDOW_S / 2]

    def test_noise_is_not_readable_at_any_count(self):
        """What's Up: four chords for four minutes, windows matching +9.9,
        -34.4, -6.2 and +21.1 s. It used to store a map claiming -3.02 %
        drift, and that map looked exactly as measured as a good one."""
        import random
        random.seed(3)
        rows = self._rows(300, lambda t: random.uniform(-40, 40))
        report = autosync.read_report(rows)
        assert not report["readable"]
        assert report["share"] < autosync.MIN_USABLE_SHARE

    def test_and_a_thin_reading_is_not_readable_either(self):
        """Not thin: WRONG. A map from an eighth of a song looks as measured
        as one from three quarters."""
        rows = self._rows(300, lambda t: 0.0, margin=0.001)
        for i in range(0, 8):
            rows[i] = (rows[i][0], 0.0, 0.05)
        assert not autosync.read_report(rows)["readable"]

    def test_the_report_counts_what_the_margin_threw_away(self):
        rows = self._rows(240, lambda t: 0.0)
        rows[3] = (rows[3][0], 0.0, 0.001)
        assert autosync.read_report(rows)["ambiguous"] == 1


class TestATabOfTheWrongLength:
    """"Ich lade den gleichen Song und das identische GP-File" -- and on
    Thunder he did not. His old tab is 6:21 in 248 bars at 156 BPM; the
    recording is 4:40, and the tab he replaced it with is 4:40 in 91 bars at
    78 BPM, matching to a tenth of a second. A whole session went on the
    first one's sync before anything compared the two numbers.
    """

    def _find(self, monkeypatch, tab_s, rec_s, rows=None):
        rows = rows or [(float(t), 0.0, 0.05) for t in range(0, 240, 6)]
        monkeypatch.setattr(
            autosync, "measure",
            lambda tab, audio, progress=None, tolerance_ms=25.0: (
                autosync.points_from_rows(rows), rows, (tab_s, rec_s),
                [], None))
        return autosync.find("tab", "audio")

    def test_two_lengths_far_apart_are_not_one_song(self, monkeypatch):
        found = self._find(monkeypatch, 383.3, 280.1)
        assert found["wrong_length"] and not found["readable"]
        assert found["points"] == []
        assert found["length_gap"] == pytest.approx(0.269, abs=0.01)

    def test_the_matching_tab_is_read_normally(self, monkeypatch):
        found = self._find(monkeypatch, 280.0, 280.1)
        assert not found["wrong_length"] and found["readable"]
        assert found["points"]

    def test_the_bound_is_outside_what_drift_could_ever_be(self):
        """Anything this rejects could not have been fitted anyway."""
        assert autosync.MAX_LENGTH_MISMATCH > autosync.MAX_DRIFT_RATE

    def test_a_reading_the_windows_could_not_make_sense_of_still_says_so(
            self, monkeypatch):
        import random
        random.seed(5)
        noise = [(float(t), random.uniform(-40, 40), 0.05)
                 for t in range(0, 300, 6)]
        found = self._find(monkeypatch, 280.0, 280.1, noise)
        assert not found["readable"] and not found["wrong_length"]


class TestTheBreaksAreTheOnesTheMapHas:
    """A section can be big enough to fit and still hold a wrong match at its
    edge -- Thunder's first 36 s hold six readings, two at +1.2 s and the
    rest at -23.5 s. Comparing raw section endpoints reported a 24.9 s break
    the stored points do not have, and a break the map does not contain is a
    line that lies."""

    def test_a_wrong_match_at_a_section_edge_is_not_a_break(self):
        rows = [(float(t), 0.0, 0.05) for t in range(0, 240, 6)]
        rows[3] = (rows[3][0], -23.5, 0.05)       # one wrong match, early
        report = autosync.read_report(rows)
        assert report["breaks"] == []

    def test_but_a_real_step_still_is(self):
        rows = [(float(t), 0.0 if t < 120 else 10.0, 0.05)
                for t in range(0, 240, 6)]
        breaks = autosync.read_report(rows)["breaks"]
        # The window CENTRE, which is what a stored point carries and what
        # the player reads off his transport. The old UI line printed the
        # window's START and was ten seconds early on every break it named.
        assert [b.at_s for b in breaks] == [120.0 + autosync.WINDOW_S / 2]

    def test_every_reported_break_is_in_the_stored_points(self):
        rows = [(float(t), 0.0 if t < 120 else 10.0, 0.05)
                for t in range(0, 240, 6)]
        report = autosync.read_report(rows)
        points = autosync.points_from_rows(rows)
        for b in report["breaks"]:
            near = [offset for song_ms, offset in points
                    if abs(song_ms / 1000.0 - b.at_s) < 10]
            assert near, f"the map has nothing at {b.at_s}"


class TestATabWrittenAtTheWrongTempo:
    """"Es ist schon am Start um ca. 3 Sekunden daneben... Mit einmaligem
    Anpassen klappt es nur am Anfang. Danach läuft es wieder auseinander."

    That sentence is the diagnosis. An offset moves the whole song by a
    constant; it cannot repair a RATE. What's Up is 80 bars of 3.692 s at a
    written 65 BPM -- 4:55 -- against a 4:13 recording, so the tab runs 16.3 %
    slow and the record is really at 75.6. Every bound in this file was
    fitted for a recording of the same performance: the listening refuses to
    read past 5 %, the map bends by at most 10 %, and the stored rate is
    clamped to the same. None of them can express sixteen.
    """

    def _tab(self, bars=80, bar_ms=3692.3, tempo=65):
        notes = [NoteEvent(timestamp_ms=i * bar_ms, duration_ms=400.0,
                           midi_note=40, string=6, fret=3, measure=i)
                 for i in range(bars)]
        measures = [MeasureInfo(index=i, start_ms=i * bar_ms,
                                end_ms=(i + 1) * bar_ms) for i in range(bars)]
        return Timeline(notes, SongMetadata(title="t", tempo=tempo),
                        measures=measures)

    def test_it_names_the_tempo_the_recording_is_really_at(self):
        found = autosync.written_tempo_gap(self._tab(), 253.9)
        assert found["written"] == 65
        assert found["wanted"] == pytest.approx(75.6, abs=0.2)
        assert found["ratio"] == pytest.approx(1.163, abs=0.005)

    def test_a_tab_that_already_fits_says_nothing_worth_acting_on(self):
        found = autosync.written_tempo_gap(self._tab(), 295.4)
        assert abs(found["ratio"] - 1.0) < 0.01

    def test_a_bar_in_another_signature_is_not_a_tempo_change(self):
        """Eva Under Fire's "Blow": 84 bars of 4/4 and two of 2/4, all at a
        constant 126 BPM. Comparing the BARS made this abstain on a song it
        can answer -- so the comparison is per QUARTER. 3/4 against 6/8 is
        the same confusion.
        """
        measures, at, tempo = [], 0.0, 126.0
        quarter = 60_000.0 / tempo
        for i in range(86):
            beats = 2 if i in (40, 41) else 4
            length = quarter * beats
            measures.append(MeasureInfo(index=i, start_ms=at,
                                        end_ms=at + length, beats=beats,
                                        beat_type=4))
            at += length
        song = Timeline([], SongMetadata(title="t", tempo=126),
                        measures=measures)
        assert song.duration_ms == pytest.approx(at, abs=1.0)
        found = autosync.written_tempo_gap(song, at / 1000.0)
        assert found is not None
        assert found["ratio"] == pytest.approx(1.0, abs=0.001)

    def test_a_tab_with_tempo_changes_gets_no_single_answer(self):
        """One number cannot describe a file that changes tempo, and a wrong
        number here would send the player to fix something that is right."""
        # Half the song at half the speed, which is what a tempo change in
        # the file looks like from here. Built rather than patched: Timeline
        # hands out a COPY of its measures, so poking at that list changes
        # nothing and the test would pass on a broken reading.
        measures, at = [], 0.0
        for i in range(80):
            length = 3692.3 if i < 40 else 1846.0
            measures.append(MeasureInfo(index=i, start_ms=at,
                                        end_ms=at + length))
            at += length
        song = Timeline([], SongMetadata(title="t", tempo=65),
                        measures=measures)
        assert song.measures[41].start_ms != song.measures[1].start_ms * 41
        assert autosync.written_tempo_gap(song, 253.9) is None

    def test_and_a_song_too_short_to_have_a_grid(self):
        assert autosync.written_tempo_gap(self._tab(bars=2), 10.0) is None
        assert autosync.written_tempo_gap(self._tab(), 0.0) is None

    def test_no_bound_in_this_file_can_express_it(self):
        """Which is why it has to be SAID rather than corrected."""
        from pickhero.audio import syncmap
        needed = 0.163
        assert needed > autosync.MAX_DRIFT_RATE
        assert needed > (1.0 - syncmap.MIN_RATE)
        assert needed > (syncmap.MAX_RATE - 1.0)


class TestTheLagSweepWithoutThePythonLoop:
    """*"Ich habe bei mehreren Songs mehr als 5 min gewartet und es war immer
    bei 51 oder 52 %."*

    The lag sweep ran `for lag in range(-max_lag, max_lag)` inside a loop over
    windows -- **70 602 iterations per candidate map** on the player's "Can't
    Stop", each one slicing and re-normalising a 430x12 array. Two things
    were wrong with that and only one of them is the clock: it also held the
    GIL for 70 602 tiny numpy calls, on a worker thread beside a game loop
    drawing at 60 Hz.

    `seg` is centred per pitch class, so the window's own mean cancels and
    the whole sweep is a cross-correlation over a divisor that comes off two
    cumulative sums. Measured: **2.4 s a candidate to 0.15 s**.

    The loop it replaced lives on HERE, as the reference this is checked
    against. An optimisation that changes the answer is not an optimisation.
    """

    def _reference(self, tab, rec, fps):
        """`drift_curve` exactly as it was written, lag by lag."""
        width = int(autosync.WINDOW_S * fps)
        step = int(autosync.STEP_S * fps)
        max_lag = int(autosync.MAX_LAG_S * fps)
        guard = int(autosync.RUNNER_UP_GUARD_S * fps)
        rows = []
        for start in range(0, max(0, len(tab) - width), step):
            seg = autosync._norm(tab[start:start + width])
            lags, scores = [], []
            for lag in range(-max_lag, max_lag):
                at = start + lag
                if at < 0 or at + width > len(rec):
                    continue
                lags.append(lag)
                scores.append(
                    float((seg * autosync._norm(rec[at:at + width])).sum())
                    / 12)
            if not scores:
                continue
            scores_a, lags_a = np.array(scores), np.array(lags)
            best = int(np.argmax(scores_a))
            far = np.abs(lags_a - lags_a[best]) > guard
            runner = float(scores_a[far].max()) if far.any() else -1.0
            rows.append((start / fps,
                         (autosync._refine(lags_a, scores_a, best)
                          + autosync.FRAME_CENTRE_ROWS) / fps,
                         float(scores_a[best]) - runner))
        return rows

    def _pair(self, seed, seconds=90.0, drift=0.0):
        """A tab and a recording of it, offset by a few seconds."""
        fps = 21.53
        rng = np.random.default_rng(seed)
        n = int(seconds * fps)
        tab = np.abs(rng.standard_normal((n, 12))).astype(np.float32)
        shift = int(7 * fps)
        rec = np.zeros((n + shift, 12), dtype=np.float32)
        rec[shift:] = tab
        rec += 0.3 * np.abs(rng.standard_normal(rec.shape)).astype(np.float32)
        return tab, rec, fps

    @pytest.mark.parametrize("seed", [1, 2, 3])
    def test_it_reads_exactly_what_the_loop_read(self, seed):
        tab, rec, fps = self._pair(seed)
        mine = autosync.drift_curve(tab, rec, fps)
        theirs = self._reference(tab, rec, fps)
        assert len(mine) == len(theirs)
        for (at_a, lag_a, m_a), (at_b, lag_b, m_b) in zip(mine, theirs):
            assert at_a == at_b
            assert abs(lag_a - lag_b) < 0.001, "the lag moved by a millisecond"
            assert abs(m_a - m_b) < 1e-3, "the margin moved"

    def test_it_finds_the_offset_it_was_given(self):
        """The control: a recording seven seconds behind its tab reads +7."""
        tab, rec, fps = self._pair(11)
        rows = autosync.drift_curve(tab, rec, fps)
        assert rows
        lags = sorted(lag for _, lag, _ in rows)
        assert abs(lags[len(lags) // 2] - 7.0) < 0.2, lags[len(lags) // 2]

    def test_a_tab_shorter_than_one_window_reads_nothing(self):
        fps = 21.53
        tab = np.ones((int(5 * fps), 12), dtype=np.float32)
        rec = np.ones((int(60 * fps), 12), dtype=np.float32)
        assert autosync.drift_curve(tab, rec, fps) == []

    def test_a_recording_shorter_than_one_window_reads_nothing(self):
        """No lag is valid, so no window may invent a row."""
        fps = 21.53
        tab = np.ones((int(60 * fps), 12), dtype=np.float32)
        rec = np.ones((int(5 * fps), 12), dtype=np.float32)
        assert autosync.drift_curve(tab, rec, fps) == []

    def test_it_still_reports_and_can_be_cancelled(self):
        tab, rec, fps = self._pair(4)
        seen = []
        autosync.drift_curve(tab, rec, fps, lambda f: seen.append(f) or True)
        assert seen and seen[-1] == pytest.approx(1.0)
        with pytest.raises(autosync.Cancelled):
            autosync.drift_curve(tab, rec, fps, lambda f: False)

    def test_the_scales_are_the_divisor_norm_would_have_used(self):
        """Asserted against `_norm` itself, not against the arithmetic."""
        rng = np.random.default_rng(7)
        rec = np.abs(rng.standard_normal((300, 12))).astype(np.float32)
        width = 64
        scale = autosync._window_scales(rec, width)
        for at in (0, 5, 137, len(rec) - width):
            window = rec[at:at + width]
            wanted = np.linalg.norm(
                window - window.mean(axis=0, keepdims=True), axis=0) + 1e-9
            assert np.allclose(scale[at], 1.0 / wanted, rtol=1e-4)

    def test_it_is_faster_than_the_loop_it_replaced(self):
        """The whole point, asserted rather than measured once and trusted.

        Five times is far under the 16 measured here -- a busy machine is
        allowed to be slow, and a test that pins a ratio is a test that goes
        red on somebody else's laptop.
        """
        tab, rec, fps = self._pair(5, seconds=120.0)
        t0 = time.perf_counter()
        self._reference(tab, rec, fps)
        loop = time.perf_counter() - t0
        t0 = time.perf_counter()
        autosync.drift_curve(tab, rec, fps)
        mine = time.perf_counter() - t0
        assert mine * 5 < loop, f"{loop:.2f} s against {mine:.2f} s"


class TestABreakIsOnlyMusicWhenNothingElseExplainsIt:
    """A jump across an unreadable stretch is `unknown rate x gap`.

    Dry County is the case, and it was nearly shipped as the opposite. The
    listening reports 10.3 s between 5:27 and 7:15 with 108 seconds of
    unreadable vamp in between, and that went into this project's notes --
    and was told to the player -- as eight bars his recording has not got.

    Songsterr's own map for the same tab refutes it: 241 points against 241
    bars, biggest single-bar step 1.50 s where a missing eight bars would be
    24, and the whole 16.6 s is accumulated tempo at 6.6 % across that vamp
    against the 5 % the drift model allows. His recording was never wrong.
    """

    def _rows(self, lag_at, seconds=300, margin=0.05, skip=()):
        return [(float(t), lag_at(t), margin)
                for t in range(0, seconds, 6) if t not in skip]

    def _tab(self, bar_s=3.0, bars=120):
        from pickhero.tabs.timeline import NoteEvent, MeasureInfo, Timeline
        notes = [NoteEvent(timestamp_ms=i * bar_s * 1000, duration_ms=200.0,
                           midi_note=40, string=6, fret=0, measure=i)
                 for i in range(bars)]
        measures = [MeasureInfo(index=i, start_ms=i * bar_s * 1000,
                                end_ms=(i + 1) * bar_s * 1000)
                    for i in range(bars)]
        return Timeline(notes, measures=measures)

    def test_a_step_between_neighbours_is_music(self):
        rows = self._rows(lambda t: 0.0 if t < 120 else 9.0)
        breaks = autosync.read_report(rows, self._tab())["breaks"]
        assert [round(b.bars, 1) for b in breaks] == [3.0]
        assert breaks[0].real and breaks[0].localised

    def test_the_same_step_across_a_hole_is_not(self):
        """Identical jump, identical bars -- and nothing was readable for a
        hundred seconds either side, so nobody knows what the rate was."""
        # The hole sits BETWEEN the two lag values, which is the whole
        # case: the last reading before the step and the first after
        # it are 108 s apart.
        skip = tuple(range(120, 222, 6))
        rows = self._rows(lambda t: 0.0 if t < 120 else 9.0, skip=skip)
        breaks = autosync.read_report(rows, self._tab())["breaks"]
        assert len(breaks) == 1
        assert round(breaks[0].bars, 1) == 3.0, "it is still measured"
        assert not breaks[0].localised and not breaks[0].real

    def test_under_one_bar_is_a_reading_at_a_section_edge(self):
        """Music cannot be missing by two thirds of a bar. Dry County's two
        small steps are 0.69 and 0.63 bars."""
        rows = self._rows(lambda t: 0.0 if t < 120 else 2.0)
        breaks = autosync.read_report(rows, self._tab())["breaks"]
        assert breaks and breaks[0].localised
        assert round(breaks[0].bars, 2) == 0.67 and not breaks[0].real

    def test_a_tab_with_no_bar_grid_says_so_rather_than_counting(self):
        """None is not zero. Collapsing them would hide a real break."""
        rows = self._rows(lambda t: 0.0 if t < 120 else 9.0)
        breaks = autosync.read_report(rows)["breaks"]
        assert breaks and breaks[0].bars is None and not breaks[0].real

    def test_the_bar_is_read_where_the_break_is(self):
        """A tempo change must not make the count describe another part of
        the song: the same 9 s is 3 bars at 3 s and 6 at 1.5."""
        rows = self._rows(lambda t: 0.0 if t < 120 else 9.0)
        fast = autosync.read_report(rows, self._tab(bar_s=1.5))["breaks"]
        assert round(fast[0].bars, 1) == 6.0

    def test_which_side_has_the_music_is_the_sign(self):
        rows = self._rows(lambda t: 0.0 if t < 120 else -9.0)
        breaks = autosync.read_report(rows, self._tab())["breaks"]
        assert breaks[0].jump_s < 0 and round(breaks[0].bars, 1) == 3.0


class TestTheBarMapPathNamesBreaksToo:
    """It had none at all, which made it the one place a recording missing
    eight bars was never named: it read "69 of 92 windows agree to 200 ms"
    and stored a map walking 16.6 s.

    Read off `usable_rows`, NOT off the windows that agreed with the
    constant -- those are the ones a break has already been removed from.
    """

    def test_the_fit_reports_them(self):
        from pickhero.tabs.timeline import NoteEvent, MeasureInfo, Timeline
        bars, bar_s = 60, 3.0
        notes = [NoteEvent(timestamp_ms=i * bar_s * 1000, duration_ms=200.0,
                           midi_note=40, string=6, fret=0, measure=i)
                 for i in range(bars)]
        measures = [MeasureInfo(index=i, start_ms=i * bar_s * 1000,
                                end_ms=(i + 1) * bar_s * 1000)
                    for i in range(bars)]
        timeline = Timeline(notes, measures=measures)
        rows = [(float(t), 0.0 if t < 90 else 9.0, 0.05)
                for t in range(0, 180, 6)]
        report = autosync._fit_one(
            {"windows": 0, "usable": 0, "share": 0.0, "ambiguous": 0,
             "breaks": [], "readable": False, "spikes": 0, "covered": None,
             "song_s": 0.0, "points": [], "bars": 0},
            [m.start_ms for m in measures],
            [i * bar_s for i in range(bars)], rows, 25.0, timeline)
        assert [round(b.bars, 1) for b in report["breaks"]] == [3.0]

    def test_and_none_where_the_curve_is_flat(self):
        rows = [(float(t), 0.02, 0.05) for t in range(0, 180, 6)]
        report = autosync._fit_one(
            {"windows": 0, "usable": 0, "share": 0.0, "ambiguous": 0,
             "breaks": [], "readable": False, "spikes": 0, "covered": None,
             "song_s": 0.0, "points": [], "bars": 0},
            [0.0, 1000.0], [0.0, 1.0], rows, 25.0, None)
        assert report["breaks"] == []
