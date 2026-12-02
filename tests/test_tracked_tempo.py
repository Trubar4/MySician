"""The one tempo answer that needs no labelling.

*"Whats up bleibt sehr schwierig. Kann es sein, dass ich ein besseres GP
brauche?"* -- and the answer is yes, but not about its LENGTH. Measured:

| song | written bar | tracked | apart |
|---|---|---|---|
| Thunder | 3076.9 ms | 3070 | +0.23 % |
| I'd Die For You | 1818.2 | 1810 | +0.45 |
| Kid Rock | 1607.1 | 1620 | -0.79 |
| Born To Be My Baby | 1846.2 | 1830 | +0.88 |
| **What's Up** | **3692.3** | **3570** | **+3.43** |

Four songs that sync inside 0.9 %, and the one song nothing in the app can
sync four times outside it: its written 65 BPM wants to be 67.

Every other use of the tracker needs to know WHICH tracked downbeat is tab
bar 1, which is translation-degenerate and needs a coarse map to break --
and What's Up is a four-chord loop, where there is no coarse map to be had.
A MEDIAN bar length does not care which bar is which, and that is the whole
reason this can answer the song the chroma machinery cannot.

Two classes pin something the obvious version gets wrong: the length ratio
`written_tempo_gap` uses reads 16 % on this song because eleven of its bars
carry no note at all, and the tracked answer has to win BOTH ways -- Kid
Rock's length ratio is over the floor on a tab whose tempo has just been
measured right.
"""

import json
import types

import pytest

from pickhero.audio import autosync, downbeats
from pickhero.tabs.timeline import (MeasureInfo, NoteEvent, SongMetadata,
                                    Timeline)


def _tab(bars=80, bar_ms=3692.3, tempo=65, beats=4, beat_type=4):
    notes = [NoteEvent(timestamp_ms=i * bar_ms, duration_ms=400.0,
                       midi_note=40, string=6, fret=3, measure=i)
             for i in range(bars)]
    measures = [MeasureInfo(index=i, start_ms=i * bar_ms,
                            end_ms=(i + 1) * bar_ms,
                            beats=beats, beat_type=beat_type)
                for i in range(bars)]
    return Timeline(notes, SongMetadata(title="t", tempo=tempo),
                    measures=measures)


def _tracked(bar_ms=3570.0, bars=68, beats_per_bar=4, first=4.15):
    return downbeats.Tracked(
        bar_times=tuple(first + i * bar_ms / 1000.0 for i in range(bars)),
        beat_times=(), beats_per_bar=beats_per_bar, bpm_band=(48.0, 92.0),
        audio_s=253.9, took_s=67.0, bars_written=80, from_cache=True)


class TestWhatTheRecordingsOwnBarsSay:
    """What's Up's shape, with the truth in hand."""

    def test_it_names_the_tempo_the_tab_should_be_written_at(self):
        found = downbeats.tempo_gap(_tab(), _tracked())
        assert found["written"] == pytest.approx(65.0, abs=0.1)
        assert found["wanted"] == pytest.approx(67.2, abs=0.2)
        assert found["ratio"] == pytest.approx(1.0343, abs=0.002)
        assert found["worth_saying"] is True

    def test_a_tab_written_right_says_nothing_worth_acting_on(self):
        """Born To Be My Baby: 1846.2 ms written against 1830 tracked."""
        found = downbeats.tempo_gap(
            _tab(bars=149, bar_ms=1846.2, tempo=130),
            _tracked(bar_ms=1830.0, bars=150))
        assert abs(found["ratio"] - 1.0) < autosync.TEMPO_GAP_FLOOR
        assert found["worth_saying"] is False

    def test_the_four_good_songs_are_all_inside_the_floor(self):
        """And the one bad one is outside it, which is what makes 2 % a
        plateau rather than a knife edge."""
        measured = [(3076.9, 3070.0, 78), (1818.2, 1810.0, 132),
                    (1607.1, 1620.0, 112), (1846.2, 1830.0, 130)]
        for written, tracked, bpm in measured:
            found = downbeats.tempo_gap(
                _tab(bars=100, bar_ms=written, tempo=bpm),
                _tracked(bar_ms=tracked, bars=100))
            assert not found["worth_saying"], (written, tracked)
        bad = downbeats.tempo_gap(_tab(), _tracked())
        assert bad["worth_saying"]


class TestItNeedsNoLabellingAtAll:
    """The property the whole thing rests on: which bar is which is never
    asked, so the degeneracy that stops `barsync` labelling What's Up cannot
    reach this."""

    def test_sliding_every_tracked_bar_changes_nothing(self):
        plain = downbeats.tempo_gap(_tab(), _tracked())
        for shift in (-7.4, 0.3, 12.0):
            moved = _tracked(first=4.15 + shift)
            assert (downbeats.tempo_gap(_tab(), moved)["wanted"]
                    == pytest.approx(plain["wanted"], abs=1e-6))

    def test_and_so_does_dropping_bars_off_either_end(self):
        plain = downbeats.tempo_gap(_tab(), _tracked())
        fewer = downbeats.tempo_gap(_tab(), _tracked(bars=40))
        assert fewer["wanted"] == pytest.approx(plain["wanted"], abs=1e-6)

    def test_a_bar_the_tracker_dropped_does_not_drag_the_median(self):
        """A dropped bar is a gap of two, and the tracker really does drop
        them: 68 bars where What's Up writes 80."""
        times = list(_tracked().bar_times)
        for i in (10, 25, 40):
            del times[i]
        gappy = downbeats.Tracked(
            bar_times=tuple(times), beat_times=(), beats_per_bar=4,
            bpm_band=(48.0, 92.0), audio_s=253.9, took_s=67.0)
        found = downbeats.tempo_gap(_tab(), gappy)
        assert found["wanted"] == pytest.approx(67.2, abs=0.3)


class TestWhereItRefuses:

    def test_a_tab_with_tempo_changes_gets_no_answer(self):
        """Godsmack's own tab carries seven different bar lengths, so one
        number cannot describe it -- and a wrong one would send the player
        to change something that is right."""
        measures, at = [], 0.0
        for i in range(80):
            length = 3692.3 if i < 40 else 1846.0
            measures.append(MeasureInfo(index=i, start_ms=at,
                                        end_ms=at + length,
                                        beats=4, beat_type=4))
            at += length
        song = Timeline([], SongMetadata(title="t", tempo=65),
                        measures=measures)
        assert downbeats.tempo_gap(song, _tracked()) is None

    def test_too_few_tracked_bars_is_not_a_median(self):
        assert downbeats.tempo_gap(_tab(), _tracked(bars=4)) is None

    def test_and_a_tab_with_no_grid(self):
        assert downbeats.tempo_gap(_tab(bars=2), _tracked()) is None


class TestItIsPerBeatAndNotPerBar:
    """3/4 and 6/8 at one tempo are the same length of time and different
    music, and the tracker counts the signature's own beats."""

    def test_a_three_four_tab_is_answered_on_its_own_beat(self):
        # 3/4 at 120 BPM: a bar is 1500 ms, a beat 500.
        found = downbeats.tempo_gap(
            _tab(bars=100, bar_ms=1500.0, tempo=120, beats=3),
            _tracked(bar_ms=1500.0, bars=100, beats_per_bar=3))
        assert found["written"] == pytest.approx(120.0, abs=0.1)
        assert found["wanted"] == pytest.approx(120.0, abs=0.1)

    def test_six_eight_counts_eighths(self):
        # 6/8, a bar of 1500 ms: six eighths, so a beat is 250 ms.
        found = downbeats.tempo_gap(
            _tab(bars=100, bar_ms=1500.0, tempo=240, beats=6, beat_type=8),
            _tracked(bar_ms=1500.0, bars=100, beats_per_bar=6))
        assert found["written"] == pytest.approx(240.0, abs=0.5)
        assert abs(found["ratio"] - 1.0) < 1e-6


class TestTheSentenceThePlayerReads:
    """Which answer wins, and the control that nothing else moved."""

    def _screen(self, tmp_path, tab, cache=None, audio=b"x" * 64):
        from pickhero.ui.scrolling import PlayingScreen
        song = tmp_path / "song.gp"
        song.write_bytes(b"not read here")
        mp3 = tmp_path / "song.mp3"
        mp3.write_bytes(audio)
        if cache is not None:
            downbeats.write_cache(downbeats.cache_path(song), mp3, cache)
        screen = object.__new__(PlayingScreen)
        screen._timeline = tab
        screen._song_path = str(song)
        screen._config = types.SimpleNamespace()
        screen._mp3_path = lambda: str(mp3)
        screen._whole_song_timeline = lambda: tab
        return screen, PlayingScreen

    def test_the_tracked_answer_replaces_the_either_or(self, tmp_path):
        """What's Up: the length says 16 % and eleven of its bars carry no
        note at all. The bars say 3.4 %, and one bar against one bar cannot
        be a section the recording has not got."""
        screen, cls = self._screen(tmp_path, _tab(), cache=_tracked())
        said = cls._tempo_gap_sentence(
            screen, {"tab_s": 295.4, "recording_s": 253.9}, bars_match=False)
        assert "67" in said
        assert "3.57" in said and "3.69" in said
        assert "either" not in said
        assert "76" not in said

    def test_a_measurement_saying_yes_outranks_a_subtraction_saying_maybe(
            self, tmp_path):
        """Kid Rock's length ratio is -2.9 %, over the floor, on a tab whose
        tempo the tracked bars put at -0.79 %. Without this the app names a
        tempo for a tab that is written right."""
        tab = _tab(bars=194, bar_ms=1607.1, tempo=112)
        screen, cls = self._screen(
            tmp_path, tab, cache=_tracked(bar_ms=1620.0, bars=193))
        said = cls._tempo_gap_sentence(
            screen, {"tab_s": 311.8, "recording_s": 321.0}, bars_match=False)
        assert said == ""

    def test_with_no_cache_the_length_answer_is_unchanged(self, tmp_path):
        """The control. Nothing about a song nobody has tracked moves."""
        screen, cls = self._screen(tmp_path, _tab(), cache=None)
        said = cls._tempo_gap_sentence(
            screen, {"tab_s": 295.4, "recording_s": 253.9}, bars_match=False)
        assert "76" in said and "either" in said

    def test_a_cache_that_cannot_be_read_is_not_a_crash(self, tmp_path):
        screen, cls = self._screen(tmp_path, _tab(), cache=None)
        downbeats.cache_path(screen._song_path).write_text("{oh no")
        said = cls._tempo_gap_sentence(
            screen, {"tab_s": 295.4, "recording_s": 253.9}, bars_match=False)
        assert "76" in said

    def test_and_a_tempo_gap_that_raises_is_not_either(
            self, tmp_path, monkeypatch):
        screen, cls = self._screen(tmp_path, _tab(), cache=_tracked())
        monkeypatch.setattr(downbeats, "tempo_gap",
                            lambda *a: 1 / 0)
        assert cls._tracked_tempo_gap(screen) is None


class TestItIsSaidWhereTheLabellingFails:
    """The one song this answers is the one song whose labelling is refused,
    so the success path alone would have shipped a line nobody could see --
    which is this project's own oldest fault."""

    def _lines(self, tmp_path, over):
        from pickhero.ui.scrolling import PlayingScreen
        from pickhero.audio import barsync
        tab = _tab()
        song = tmp_path / "song.gp"
        song.write_bytes(b"x")
        mp3 = tmp_path / "song.mp3"
        mp3.write_bytes(b"y" * 64)
        downbeats.write_cache(downbeats.cache_path(song), mp3, _tracked())
        screen = object.__new__(PlayingScreen)
        screen._timeline = tab
        screen._song_path = str(song)
        screen._config = types.SimpleNamespace()
        screen._mp3_path = lambda: str(mp3)
        screen._whole_song_timeline = lambda: tab
        report = barsync._blank(tab)
        report.update(tracked_bars=68, recording_s=253.9, tab_s=295.4)
        report.update(over)
        return PlayingScreen._downbeat_report_lines(
            screen, report.get("points") or [], report)

    def test_a_refused_labelling_still_names_the_tempo(self, tmp_path):
        said = "\n".join(self._lines(tmp_path, {
            "agree": 0.86, "head_agree": 0.88, "first_bad": 0,
            "needs_hand": True,
            "listening": {"points": [(0.0, 0.0), (1.0, 0.0)],
                          "usable": 13, "windows": 41}}))
        assert "LABELLING is not" in said
        assert "67" in said

    def test_and_so_does_a_run_with_no_coarse_map_at_all(self, tmp_path):
        said = "\n".join(self._lines(tmp_path, {
            "agree": 0.0, "needs_hand": True,
            "listening": {"points": [], "usable": 0, "windows": 41}}))
        assert "which tracked line is bar 1" in said
        assert "67" in said

    def test_and_a_labelling_that_worked(self, tmp_path):
        said = "\n".join(self._lines(tmp_path, {
            "agree": 0.99, "head_agree": 1.0, "needs_hand": False,
            "readable": True, "labelled": 78,
            "points": [(0.0, 0.0), (100.0, 10.0)],
            "listening": {"points": [(0.0, 0.0), (1.0, 0.0)],
                          "usable": 40, "windows": 41}}))
        assert "67" in said
