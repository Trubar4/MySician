"""Bar lines tracked on the recording, labelled by two coarse maps.

The tracker is the finest measurement in the app -- 12.5 ms against
Songsterr's own 149-point map, where the listening reads 42 and the DTW path
91 -- and it says nothing at all about WHICH bar each line is. That
labelling is translation-degenerate (a whole-bar shift is absorbed by the
fitted constant), so the only honest way to take it is where two independent
coarse maps agree about it, and to say so per song where they do not.

Four of these classes pin a decision that the measurement forced and the
obvious version of this feature gets wrong: the labelling is per bar rather
than one index shift, both gates decide rather than either, nothing is
stored when they disagree, and the tracker is never reached by `auto`.
"""

import re
import time
import types

import numpy as np
import pytest

from pickhero import run_log
from pickhero.audio import barsync
from pickhero.audio.syncmap import SyncMap
from pickhero.tabs.timeline import (MeasureInfo, NoteEvent, SongMetadata,
                                    Timeline)

BAR_MS = 2000.0


def _song(bars=16, bar_ms=BAR_MS):
    notes, measures = [], []
    for bar in range(bars):
        measures.append(MeasureInfo(index=bar, start_ms=bar * bar_ms,
                                    end_ms=(bar + 1) * bar_ms,
                                    beats=4, beat_type=4))
        for beat in range(4):
            notes.append(NoteEvent(
                timestamp_ms=bar * bar_ms + beat * bar_ms / 4,
                duration_ms=200.0, midi_note=40 + beat,
                string=6 - beat % 4, fret=beat, measure=bar))
    return Timeline(notes, SongMetadata(title="t", tempo=120),
                    measures=measures)


def _starts(song):
    return [m.start_ms for m in song.measures]


class TestTheLabellingIsPerBarAndMonotone:
    """Not one index shift, which is the version that writes itself.

    A shift is monotone by construction and wrong on real material: the
    tracker finds 68 bars where What's Up writes 80, 130 against Godsmack's
    138 and 193 against Kid Rock's 194. Per bar, a dropped bar costs that
    one bar its point; under a shift it costs every bar after it.
    """

    def test_a_clean_coarse_map_labels_every_bar(self):
        song = _song()
        times = [(i * BAR_MS + 1500.0) / 1000.0 for i in range(16)]
        pairs = barsync.label(_starts(song), times,
                              lambda ms: ms + 1500.0, BAR_MS / 2)
        assert len(pairs) == 16
        assert pairs[0] == (0.0, 1500.0)

    def test_a_dropped_bar_line_costs_that_bar_and_no_other(self):
        song = _song()
        times = [(i * BAR_MS + 1500.0) / 1000.0 for i in range(16)
                 if i != 7]
        pairs = barsync.label(_starts(song), times,
                              lambda ms: ms + 1500.0, BAR_MS / 2)
        assert len(pairs) == 15
        # Every bar that DID get a line got its own, not its neighbour's.
        for song_ms, rec_ms in pairs:
            assert rec_ms == pytest.approx(song_ms + 1500.0)

    def test_a_line_further_than_half_a_bar_is_refused(self):
        """Half a bar is the whole tolerance, and it can only ever bite
        where the tracker left a GAP: with a line per bar the nearest one is
        never further than half a bar, because at exactly half it becomes
        the neighbour's. So this is the dropped-bar case generalised -- the
        tracker heard every second bar, and the bars in between get nothing
        rather than their neighbour's line."""
        song = _song()
        times = [(i * BAR_MS + 1500.0) / 1000.0 for i in range(0, 16, 2)]
        pairs = barsync.label(_starts(song), times,
                              lambda ms: ms + 1500.0, BAR_MS / 2)
        assert len(pairs) == 8
        for song_ms, rec_ms in pairs:
            assert rec_ms == pytest.approx(song_ms + 1500.0)

    def test_two_bars_never_claim_one_line(self):
        """`SyncMap.song_at` interpolates over the points' recording
        positions, so a repeated recording time is not a map at all."""
        song = _song()
        times = [1.5, 1.6, 30.0]
        pairs = barsync.label(_starts(song), times,
                              lambda ms: 1550.0, BAR_MS / 2)
        taken = [rec for _, rec in pairs]
        assert len(taken) == len(set(taken))
        assert taken == sorted(taken)

    def test_a_coarse_map_that_goes_backwards_still_comes_out_forwards(self):
        """The listening really can answer backwards -- Godsmack's staircase
        and What's Up's +/-34 s. The points it produces may not."""
        song = _song()
        times = [(i * BAR_MS + 1500.0) / 1000.0 for i in range(16)]
        backwards = [s + 1500.0 for s in reversed(_starts(song))]
        order = iter(backwards)
        pairs = barsync.label(_starts(song), times,
                              lambda ms: next(order), BAR_MS / 2)
        assert [rec for _, rec in pairs] == sorted(rec for _, rec in pairs)

    def test_nothing_tracked_is_no_points_rather_than_a_raise(self):
        assert barsync.label(_starts(_song()), [], lambda ms: ms, 500.0) == []
        assert barsync.label([], [1.0], lambda ms: ms, 500.0) == []
        assert barsync.label(_starts(_song()), [1.0], lambda ms: ms, 0.0) == []


def _stub(monkeypatch, song, *, tracked_s, heard_at, dtw_at,
          windows=40, usable=38):
    """`measure` with the audio, the tracker and both coarse maps stood in.

    What is being tested is the DECISION, which is arithmetic over three
    lists -- so none of this needs an audio device, madmom, or forty
    seconds. The two coarse maps are handed in as functions, which is
    exactly how `dtw.agreement` takes them.
    """
    from pickhero.audio import autosync, downbeats, dtw

    tracked = downbeats.Tracked(
        bar_times=tuple(tracked_s), beat_times=tuple(tracked_s),
        beats_per_bar=4, bpm_band=(100.0, 140.0), audio_s=60.0,
        took_s=41.0, bars_written=len(song.measures))
    monkeypatch.setattr(downbeats, "track",
                        lambda *a, **k: tracked)
    monkeypatch.setattr(autosync, "decode",
                        lambda p: (np.zeros(44100, dtype=np.float32), 44100))
    monkeypatch.setattr(autosync, "chroma_of_audio",
                        lambda s, r, prog=None: (np.ones((100, 12)), 21.5))
    monkeypatch.setattr(autosync, "chroma_of_timeline",
                        lambda t, fps: np.ones((100, 12)))
    monkeypatch.setattr(autosync, "drift_curve",
                        lambda *a, **k: [(0.0, 0.0, 0.5)])
    monkeypatch.setattr(autosync, "key_check", lambda *a, **k: [])
    monkeypatch.setattr(
        autosync, "read_report",
        lambda rows, tl=None: {"windows": windows, "usable": usable,
                               "ambiguous": 0, "readable": True,
                               "covered": None, "song_s": 60.0})
    # The listening's own points exist only so there IS a coarse map; the
    # map handed to `agreement` and to the snap is `heard_at`.
    pts = [(0.0, -1500.0), (30_000.0, -1500.0)]
    monkeypatch.setattr(autosync, "points_from_rows", lambda *a, **k: pts)
    monkeypatch.setattr(barsync, "SyncMap",
                        lambda points: types.SimpleNamespace(
                            recording_at=heard_at))
    monkeypatch.setattr(dtw, "map_of",
                        lambda *a, **k: np.zeros((10, 2)))
    monkeypatch.setattr(dtw, "recording_at",
                        lambda found, song_s: np.asarray(
                            dtw_at(np.asarray(song_s) * 1000.0)) / 1000.0)
    return tracked


class TestBothGatesDecide:
    """And neither alone is enough, which is what the six songs say.

    The share is how much of the song rests on one opinion; the HEAD is
    whether the anchor the whole labelling hangs off is safe. Godsmack's
    opening agrees perfectly and its later bars part company (67 % overall),
    so a share-only rule would label it off a listening known to be wrong
    there. What's Up disagrees from bar 1 at 88 % overall, so a head-only
    rule would label that one off a listening wrong from the first bar.
    """

    def _measure(self, monkeypatch, heard_at, dtw_at):
        song = _song()
        _stub(monkeypatch, song, dtw_at=dtw_at, heard_at=heard_at,
              tracked_s=[(i * BAR_MS + 1500.0) / 1000.0 for i in range(16)])
        return barsync.measure(song, "ignored.mp3", use_cache=False)

    def test_two_maps_that_agree_label_the_song(self):
        agree = lambda ms: np.asarray(ms, dtype=float) + 1500.0   # noqa: E731
        got = self._measure(monkeypatch=self.mp, heard_at=agree,
                            dtw_at=agree)
        assert not got["needs_hand"]
        assert got["readable"]
        assert got["labelled"] == 16
        assert got["agree"] == pytest.approx(1.0)

    def test_a_head_that_disagrees_refuses(self):
        """What's Up's shape: bar 1 already wrong."""
        heard = lambda ms: np.asarray(ms, dtype=float) + 1500.0  # noqa: E731

        def dtw_at(ms):
            ms = np.asarray(ms, dtype=float)
            # Bar 1 alone out by a whole bar: 15 of 16 is 94 %, which clears
            # the share gate, and one bad bar in the opening eight is what
            # the head gate exists to catch.
            return ms + 1500.0 + np.where(ms < BAR_MS, BAR_MS * 1.2, 0.0)

        got = self._measure(monkeypatch=self.mp, heard_at=heard,
                            dtw_at=dtw_at)
        assert got["agree"] > barsync.NEEDS_HAND
        assert got["head_agree"] < 1.0
        assert got["needs_hand"]
        assert got["points"] == []

    def test_a_share_that_disagrees_refuses_though_the_head_agrees(self):
        """Godsmack's shape: a perfect opening and a third of the song
        parting company afterwards."""
        heard = lambda ms: np.asarray(ms, dtype=float) + 1500.0  # noqa: E731

        def dtw_at(ms):
            ms = np.asarray(ms, dtype=float)
            return ms + 1500.0 + np.where(ms >= 10 * BAR_MS,
                                          BAR_MS * 1.2, 0.0)

        got = self._measure(monkeypatch=self.mp, heard_at=heard,
                            dtw_at=dtw_at)
        assert got["head_agree"] == pytest.approx(1.0)
        assert got["agree"] < barsync.NEEDS_HAND
        assert got["needs_hand"]
        assert got["points"] == []

    @pytest.fixture(autouse=True)
    def _mp(self, monkeypatch):
        self.mp = monkeypatch


class TestThePointsAreTheOnesTheAppStores:

    def test_the_map_puts_each_bar_on_its_tracked_line(self, monkeypatch):
        song = _song()
        # A recording that runs 1 % slow, which is the common real case.
        tracked = [(i * BAR_MS * 1.01 + 1500.0) / 1000.0 for i in range(16)]
        want = lambda ms: np.asarray(ms, dtype=float) * 1.01 + 1500.0  # noqa
        _stub(monkeypatch, song, tracked_s=tracked,
              heard_at=want, dtw_at=want)
        got = barsync.measure(song, "ignored.mp3", use_cache=False)
        assert got["readable"]
        found = SyncMap(got["points"], made=True)
        for i, m in enumerate(song.measures):
            assert found.recording_at(m.start_ms) == pytest.approx(
                tracked[i] * 1000.0, abs=25.0)

    def test_a_bar_line_no_drift_could_place_is_refused(self, monkeypatch):
        """The same repair the bar-map path makes, for the same reason: one
        line in the wrong place is a second of correction spread over the
        music at the map's own rate clamp."""
        song = _song()
        tracked = [(i * BAR_MS + 1500.0) / 1000.0 for i in range(16)]
        tracked[8] -= 0.9          # inside half a bar, far outside any drift
        want = lambda ms: np.asarray(ms, dtype=float) + 1500.0  # noqa: E731
        _stub(monkeypatch, song, tracked_s=tracked,
              heard_at=want, dtw_at=want)
        got = barsync.measure(song, "ignored.mp3", use_cache=False)
        assert got["spikes"] >= 1
        assert got["labelled"] == 16


class TestWhatItSaysWhenItCannotLabel:
    """The bar lines are RIGHT and the labelling is not, which is a sentence
    no other source has to say -- and it has to be said per song, because
    four of the six songs measured need nothing at all."""

    def _lines(self, report):
        from pickhero.ui.scrolling import PlayingScreen
        screen = object.__new__(PlayingScreen)
        screen._timeline = _song()
        screen._config = types.SimpleNamespace()
        screen._song_path = ""
        return PlayingScreen._downbeat_report_lines(
            screen, report.get("points") or [], report)

    def _refused(self, **over):
        report = barsync._blank(_song())
        report.update(tracked_bars=16, agree=0.67, head_agree=1.0,
                      first_bad=25, needs_hand=True,
                      listening={"points": [(0.0, 0.0), (1.0, 0.0)],
                                 "usable": 38, "windows": 40})
        report.update(over)
        return self._lines(report)

    def test_it_says_the_bar_lines_are_right(self):
        said = " ".join(self._refused())
        assert "bar lines are right" in said
        assert "LABELLING is not" in said

    def test_it_names_the_bar_the_two_part_company_at(self):
        assert "bar 26" in " ".join(self._refused())

    def test_a_share_disagreement_says_FIRST_rather_than_FROM(self):
        """A head disagreement really does carry through everything after
        it; a share one is first at that bar and nowhere stated to continue.
        """
        share = " ".join(self._refused(head_agree=1.0, agree=0.67))
        assert "first disagreement at bar 26" in share
        head = " ".join(self._refused(head_agree=0.5, agree=0.95))
        assert "from bar 26" in head

    def test_it_says_the_tracking_is_kept_so_another_source_is_cheap(self):
        said = " ".join(self._refused())
        assert "bar lines are kept" in said
        assert "Alt+S" in said

    def test_a_head_disagreement_and_a_share_one_read_differently(self):
        head = " ".join(self._refused(head_agree=0.5, agree=0.95))
        share = " ".join(self._refused(head_agree=1.0, agree=0.67))
        assert "opening bars" in head
        assert "opening bars" not in share
        assert "only 67 %" in share

    def test_nothing_to_label_with_is_its_own_sentence(self):
        report = barsync._blank(_song())
        report.update(tracked_bars=16, agree=0.0,
                      listening={"points": [], "usable": 4, "windows": 40})
        said = " ".join(self._lines(report))
        assert "which tracked line is bar 1" in said
        assert "no second opinion" in said

    def test_a_tracker_that_found_nothing_says_that_instead(self):
        report = barsync._blank(_song())
        report.update(tracked_bars=0)
        said = " ".join(self._lines(report))
        assert "could not find the bar lines" in said

    def test_and_a_labelled_song_says_what_agreed(self):
        report = barsync._blank(_song())
        report.update(tracked_bars=16, labelled=16, agree=0.99,
                      head_agree=1.0, needs_hand=False, readable=True,
                      points=[(0.0, -1500.0), (30_000.0, -1500.0)],
                      covered=(0.0, 30.0))
        said = " ".join(self._lines(report))
        assert "found by tracking the recording" in said
        assert "16 of 16 bars labelled" in said
        assert "99 %" in said


def _screen(tmp_path, monkeypatch, source="downbeats", song_id=0):
    import pygame
    from pickhero.audio.mp3_playback import Mp3Player
    from pickhero.config import Config
    from pickhero.ui.scrolling import PlayingScreen
    pygame.init()
    pygame.display.set_mode((640, 480))
    tab = tmp_path / "song.gp5"
    tab.write_bytes(b"gp")
    (tmp_path / "song.mp3").write_bytes(b"x")
    config = Config()
    config.set_mp3_path_for("song", str(tmp_path / "song.mp3"))
    if song_id:
        config.set_songsterr_for("song", song_id)
    config.set_sync_source_for("song", source)
    monkeypatch.setattr(Mp3Player, "open", lambda self: True)
    # Put back by hand rather than with monkeypatch.undo(), which would also
    # undo whatever the TEST patched before calling this -- and the first
    # version of this helper did exactly that, so a test that stubbed the
    # tracker out silently ran the real one.
    opens = PlayingScreen._start_auto_sync
    monkeypatch.setattr(PlayingScreen, "_start_auto_sync", lambda self: None)
    screen = PlayingScreen(_song(), config=config, song_key="song",
                           song_path=str(tab))
    monkeypatch.setattr(PlayingScreen, "_start_auto_sync", opens)
    monkeypatch.setattr(PlayingScreen, "_whole_song_timeline",
                        lambda self: self._timeline)
    return screen


class TestItIsNeverReachedByAuto:
    """40-75 s of tracking plus a 3.2 MB one-off download of weights that
    are licensed for non-commercial use only, and `auto` runs by ITSELF when
    a song opens. A default that spends either without being asked is the
    wrong default, whatever its accuracy."""

    def test_the_tracker_is_not_in_auto(self, tmp_path, monkeypatch):
        from pickhero.audio import barsync as bs
        calls = []
        monkeypatch.setattr(bs, "measure",
                            lambda *a, **k: calls.append(a) or {})
        screen = _screen(tmp_path, monkeypatch, source="auto")
        screen._start_auto_sync()
        if screen._auto_sync_thread is not None:
            screen._auto_sync_thread.join(timeout=5)
        assert calls == []

    def test_but_it_is_one_of_the_sources_a_player_can_choose(self):
        from pickhero.config import Config
        assert "downbeats" in Config.SYNC_SOURCES

    def test_and_it_is_named_on_the_panel(self):
        from pickhero.ui.scrolling import SYNC_SOURCE_WORDS
        assert "downbeats" in SYNC_SOURCE_WORDS
        assert SYNC_SOURCE_WORDS["downbeats"]


class TestTheTrackerIsRefusedBeforeTheThreadStarts:
    """Neither of these is a measurement failing. One is a package that is
    not installed and the other is a download nobody was told about, which
    is indistinguishable from a hang."""

    def test_a_missing_package_is_one_sentence_and_no_thread(self, tmp_path,
                                                             monkeypatch):
        from pickhero.audio import downbeats
        monkeypatch.setattr(downbeats, "available",
                            lambda: "the beat tracker is not installed")
        screen = _screen(tmp_path, monkeypatch)
        screen._start_auto_sync()
        assert screen._auto_sync_thread is None
        assert "not installed" in screen._status_note_text()

    def test_a_first_run_says_the_weights_are_being_fetched(self, tmp_path,
                                                            monkeypatch):
        from pickhero.audio import barsync as bs, downbeats
        monkeypatch.setattr(downbeats, "available", lambda: "")
        monkeypatch.setattr(downbeats, "weights_cached", lambda: False)
        monkeypatch.setattr(bs, "measure", lambda *a, **k: barsync._blank(
            _song()))
        screen = _screen(tmp_path, monkeypatch)
        screen._start_auto_sync()
        if screen._auto_sync_thread is not None:
            screen._auto_sync_thread.join(timeout=5)
        assert "3.2 MB" in screen._status_note_text()


class TestTheCountdownTicks:
    """The tracker's last stage is one opaque Viterbi call of twenty-odd
    seconds, and its forecast is only recalibrated when a stage ENDS. A
    number that stands still for twenty seconds is what a frozen app looks
    like, which is the complaint that produced the forecast in the first
    place -- so the ticking is the LINE's job, not the thread's.
    """

    def _screen(self, tmp_path, monkeypatch):
        screen = _screen(tmp_path, monkeypatch)
        screen._auto_sync_thread = object()      # "a run is in flight"
        return screen

    def test_it_counts_down_between_reports(self, tmp_path, monkeypatch):
        screen = self._screen(tmp_path, monkeypatch)
        now = time.perf_counter()
        screen._auto_sync_progress = (0.4, "tracking the beat", 40.0, now)
        first = screen._auto_sync_line()
        screen._auto_sync_progress = (0.4, "tracking the beat", 40.0,
                                      now - 10.0)
        later = screen._auto_sync_line()
        assert "40 s" in first
        assert "30 s" in later

    def test_what_the_real_forecaster_says_is_what_the_line_can_take(
            self, tmp_path, monkeypatch):
        """The two halves of this contract live in two files, and for a day
        they disagreed: `_Progress._left()` returned None before the
        recording's length was known, the line compared it with 0.0, and the
        app died on the FIRST report of every downbeat run -- before the
        decode, so the source had never once run.

        Every other test here stubs `track` out, so the real forecaster
        never met the real caller. This one takes what the real one really
        says and hands it to the real line.
        """
        from pickhero.audio import downbeats

        said: list[tuple[float, str, object]] = []
        prog = downbeats._Progress(
            lambda frac, what, left: said.append((frac, what, left)) or True)
        prog.say("download", "reading the recording", 1.0)   # before learn()
        assert said, "the forecaster reported nothing at all"
        _, _, left = said[0]

        screen = self._screen(tmp_path, monkeypatch)
        screen._auto_sync_progress = (0.1, "reading the recording", left,
                                      time.perf_counter())
        line = screen._auto_sync_line()        # raised TypeError on None
        assert "reading the recording" in line
        assert "left" not in line, "no length yet, so there is no forecast"

    def test_over_a_minute_reads_as_minutes(self, tmp_path, monkeypatch):
        screen = self._screen(tmp_path, monkeypatch)
        screen._auto_sync_progress = (0.1, "tracking the beat", 75.0,
                                      time.perf_counter())
        # Minutes and seconds, not "75 s" -- which is a number a player has
        # to convert, and the whole run is 40 to 75 seconds, which straddles
        # the boundary. Asserted as the FORM: the countdown has already
        # ticked by a fraction of a second by the time it is read, so a
        # literal "1:15" is a test of the clock rather than of the wording.
        assert re.search(r"about 1:1[0-5] left$", screen._auto_sync_line())

    def test_a_forecast_that_ran_out_says_zero_and_not_a_negative(
            self, tmp_path, monkeypatch):
        screen = self._screen(tmp_path, monkeypatch)
        screen._auto_sync_progress = (0.9, "finding the bar lines", 5.0,
                                      time.perf_counter() - 60.0)
        said = screen._auto_sync_line()
        assert "0 s left" in said
        assert "-" not in said.split("about")[-1]

    def test_a_source_with_no_forecast_shows_none(self, tmp_path,
                                                  monkeypatch):
        """Every other source's tail is a second or two, and a countdown
        there would be noise rather than news."""
        screen = self._screen(tmp_path, monkeypatch)
        screen._auto_sync_progress = (0.5, "listening", 0.0,
                                      time.perf_counter())
        assert "left" not in screen._auto_sync_line()

    def test_and_nothing_at_all_when_no_run_is_in_flight(self, tmp_path,
                                                         monkeypatch):
        screen = _screen(tmp_path, monkeypatch)
        screen._auto_sync_thread = None
        assert screen._auto_sync_line() == ""


class TestTheStoredMapSaysWhichMeasurementMadeIt:
    """`made` decides how far a segment may bend and BOTH per-bar maps set
    it, so it can no longer say which one was used -- and the two are seven
    times apart in accuracy, measured against Songsterr's own map (tracked
    downbeats 12.5 ms, Songsterr's own points 80-92)."""

    def _stored(self, tmp_path, monkeypatch, source):
        screen = _screen(tmp_path, monkeypatch)
        screen._auto_sync_result = (
            "ok", [(0.0, -1500.0), (30_000.0, -1500.0)],
            {"source": source, "readable": True, "points":
             [(0.0, -1500.0), (30_000.0, -1500.0)],
             "key_gaps": [], "measures": 16, "tracked_bars": 16,
             "labelled": 16, "agree": 0.99, "head_agree": 1.0,
             "needs_hand": False, "covered": (0.0, 30.0), "song_s": 32.0,
             "usable": 38, "windows": 40, "spikes": 0, "tab_s": 32.0,
             "recording_s": 32.0, "bars": 16})
        screen._take_auto_sync()
        return screen

    def test_a_tracked_map_is_stored_as_made(self, tmp_path, monkeypatch):
        screen = self._stored(tmp_path, monkeypatch, "downbeats")
        assert screen._config.mp3_map_is_made("song")
        assert screen._config.mp3_map_from("song") == "downbeats"

    def test_and_the_log_names_which_of_the_two_it_was(self, tmp_path,
                                                       monkeypatch):
        screen = self._stored(tmp_path, monkeypatch, "downbeats")
        said = run_log._sync_map_words(screen, screen._sync_map())
        assert "tracked bar lines" in said
        assert "Songsterr" not in said

    def test_a_songsterr_map_still_says_songsterr(self, tmp_path,
                                                  monkeypatch):
        from pickhero.ui.scrolling import PlayingScreen
        # Its own report lines want a dozen keys of their own and are not
        # what this class is about; the storing is.
        monkeypatch.setattr(PlayingScreen, "_songsterr_report_lines",
                            lambda self, p, r: [])
        screen = self._stored(tmp_path, monkeypatch, "songsterr")
        assert screen._config.mp3_map_is_made("song")
        assert "Songsterr" in run_log._sync_map_words(screen, screen._sync_map())

    def test_a_listened_map_is_not_made(self, tmp_path, monkeypatch):
        screen = self._stored(tmp_path, monkeypatch, "listen")
        assert not screen._config.mp3_map_is_made("song")
        assert "listening" in run_log._sync_map_words(screen, screen._sync_map())

    def test_a_map_stored_before_this_says_so_rather_than_guessing(
            self, tmp_path, monkeypatch):
        """Every map written before the producer was recorded reads as made
        or not and nothing more, and both per-bar maps set that -- so the
        honest answer there is that it was not recorded."""
        screen = _screen(tmp_path, monkeypatch)
        screen._config.set_mp3_anchors_for(
            "song", [(0.0, -1500.0), (30_000.0, -1500.0)], made=True)
        assert screen._config.mp3_map_from("song") == ""
        assert "not recorded" in run_log._sync_map_words(screen, screen._sync_map())

    def test_the_setting_travels_with_the_song(self):
        """A `song_*` dict, so the sidecar, the merge, forget and rename
        carry it without anybody writing the name down -- the fourth-reader
        rule, which is the only reason four readers are safe."""
        from pickhero.config import Config
        from pickhero.tabs.sidecar import song_fields
        assert "song_mp3_from" in song_fields(Config())


class TestTheRefusalIsActionableInABuiltExe:
    """`pip install` inside a frozen build is advice nobody can act on --
    the fault "ffmpeg was not found" shipped once already. And unlike
    ffmpeg there is no file to drop beside the executable, because this is a
    Python package rather than a program to run, so the frozen sentence has
    to name the BUILD and the way round it instead."""

    def _refused(self, monkeypatch, frozen):
        import builtins
        from pickhero.audio import downbeats
        real = builtins.__import__

        def no_madmom(name, *a, **k):
            if name.startswith("madmom_infer"):
                raise ModuleNotFoundError(name)
            return real(name, *a, **k)

        monkeypatch.setattr(builtins, "__import__", no_madmom)
        monkeypatch.setattr(downbeats.sys, "frozen", frozen, raising=False)
        return downbeats.available()

    def test_a_checkout_is_told_to_install_it(self, monkeypatch):
        said = self._refused(monkeypatch, False)
        assert "pip install madmom-infer" in said

    def test_an_exe_is_not(self, monkeypatch):
        said = self._refused(monkeypatch, True)
        assert "pip install" not in said
        assert "made without the beat tracker" in said
        assert "Alt+S" in said

    def test_and_neither_sentence_has_a_placeholder_in_it(self, monkeypatch):
        """The fluidsynth advice named `<soundfont>.sf2` and the player ran
        that verbatim, as anybody would."""
        for frozen in (False, True):
            said = self._refused(monkeypatch, frozen)
            assert "<" not in said and ">" not in said
