"""Where the tab's music and the recording's music differ at the ENDS.

*"Ja der Laengencheck soll es vergleichen und mich warnen, wenn es
auseinanderlaeuft. Ist nur der erste und letzte Takt mehr/ oder wenige - kann
ich es mit einmal Syncen hinkriegen."*

The second sentence is the finding, and the first is what the measurement
refused. A difference at an END is not a length problem: a leading one is one
constant and one sync point sets it, a trailing one costs the sync nothing.
Only a difference in the middle means the two files are not the same
transcription -- so the length verdict keeps the whole written clock and the
ends are reported beside it.
"""
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

from pickhero.audio import autosync                        # noqa: E402
from pickhero.config import Config                         # noqa: E402
from pickhero.tabs.timeline import (MeasureInfo, NoteEvent,  # noqa: E402
                                    SongMetadata, Timeline)
from pickhero.ui.scrolling import PlayingScreen            # noqa: E402

BAR_MS = 2000.0


def _tab(bars=20, first_bar=0, last_bar=None, bar_ms=BAR_MS):
    """A tab of `bars` bars carrying notes in `first_bar`..`last_bar`."""
    last = bars - 1 if last_bar is None else last_bar
    notes = [NoteEvent(timestamp_ms=i * bar_ms, duration_ms=400.0,
                       midi_note=40, string=6, fret=3, measure=i)
             for i in range(first_bar, last + 1)]
    measures = [MeasureInfo(index=i, start_ms=i * bar_ms,
                            end_ms=(i + 1) * bar_ms) for i in range(bars)]
    return Timeline(notes, SongMetadata(title="t", tempo=120),
                    measures=measures)


def _audio(seconds, music=None, rate=8000, level=0.5):
    """`seconds` of silence with a tone over `music` = (from, to)."""
    samples = np.zeros(int(seconds * rate), dtype=np.float32)
    if music is None:
        music = (0.0, seconds)
    a, b = int(music[0] * rate), int(music[1] * rate)
    t = np.arange(b - a) / rate
    samples[a:b] = (level * np.sin(2 * np.pi * 220 * t)).astype(np.float32)
    return samples, rate


class TestWhereTheMusicIsInTheTab:
    def test_it_finds_the_first_and_last_note(self):
        start, end, lead, tail = autosync.music_span(
            _tab(bars=20, first_bar=2, last_bar=14))
        assert start == pytest.approx(4000.0)
        assert end == pytest.approx(14 * BAR_MS + 400.0)

    def test_it_counts_the_bars_with_no_note_at_each_end(self):
        _, _, lead, tail = autosync.music_span(
            _tab(bars=20, first_bar=2, last_bar=14))
        assert (lead, tail) == (2, 5)

    def test_a_full_tab_has_no_padding_at_all(self):
        _, _, lead, tail = autosync.music_span(_tab(bars=20))
        assert (lead, tail) == (0, 0)

    def test_a_tab_with_no_notes_says_nothing(self):
        bars = [MeasureInfo(index=i, start_ms=i * BAR_MS,
                            end_ms=(i + 1) * BAR_MS) for i in range(4)]
        empty = Timeline([], SongMetadata(title="t", tempo=120), measures=bars)
        assert autosync.music_span(empty) is None

    def test_it_reports_whatever_timeline_it_is_handed(self):
        """The caller decides whether this is the song or one part, and the
        difference is not small: the guitar of "Love Walked In" sits out 32
        bars at the start and 9 at the end while the band plays through
        both. A span taken from one track reports padding the file has not
        got -- which is why `_silent_tail` reads the file.
        """
        part = autosync.music_span(_tab(bars=20, first_bar=8, last_bar=11))
        whole = autosync.music_span(_tab(bars=20))
        assert part[2:] == (8, 8) and whole[2:] == (0, 0)


class TestWhereTheMusicIsInTheRecording:
    def test_it_finds_the_music_inside_the_silence(self):
        samples, rate = _audio(20.0, music=(4.0, 15.0))
        start, end = autosync.audible_span(samples, rate)
        assert start == pytest.approx(4.0, abs=0.1)
        assert end == pytest.approx(15.0, abs=0.1)

    def test_a_silent_file_says_nothing(self):
        assert autosync.audible_span(np.zeros(8000, dtype=np.float32),
                                     8000) is None

    def test_an_empty_file_says_nothing(self):
        assert autosync.audible_span(np.zeros(0, dtype=np.float32),
                                     8000) is None
        assert autosync.audible_span(np.zeros(800, dtype=np.float32),
                                     0) is None

    def test_it_is_relative_to_the_recording_own_peak(self):
        """The question is where the music sits, not how loud the master was
        cut. A quiet rip and a hot one of the same performance have to come
        back with the same span.
        """
        loud = autosync.audible_span(*_audio(20.0, (4.0, 15.0), level=0.9))
        quiet = autosync.audible_span(*_audio(20.0, (4.0, 15.0), level=0.02))
        assert loud == quiet

    def test_the_floor_sits_on_a_plateau(self):
        """Measured over the eight recordings to hand at every floor from
        -50 to -35 dB, the start moves by at most 0.1 s on six of them and
        1.8 s on the one with a real fade-in. A fixed floor is only honest
        because of that.
        """
        samples, rate = _audio(40.0, music=(5.0, 30.0))
        spans = [autosync.audible_span(samples, rate, floor_db=db)
                 for db in (-50.0, -45.0, -40.0, -35.0)]
        assert max(s[0] for s in spans) - min(s[0] for s in spans) < 0.2
        assert max(s[1] for s in spans) - min(s[1] for s in spans) < 0.2


class TestTheTwoEndsTogether:
    def _ends(self, tab, samples, rate):
        return autosync.ends_gap(tab, samples, rate)

    def test_both_are_signed_the_tab_way_round(self):
        """Positive means the tab's music is the later of the two, at both
        ends, so the two numbers can be read without looking up which."""
        tab = _tab(bars=20, first_bar=3, last_bar=14)     # music 6.0-28.4 s
        ends = self._ends(tab, *_audio(40.0, music=(2.0, 35.0)))
        assert ends["lead_s"] == pytest.approx(4.0, abs=0.2)
        assert ends["tail_s"] == pytest.approx(-6.6, abs=0.2)

    def test_a_pair_that_lines_up_reads_zero_at_both_ends(self):
        tab = _tab(bars=20)                               # music 0-38.4 s
        ends = self._ends(tab, *_audio(40.0, music=(0.0, 38.4)))
        assert abs(ends["lead_s"]) < 0.2
        assert abs(ends["tail_s"]) < 0.2

    def test_it_says_nothing_about_a_recording_it_cannot_hear(self):
        assert autosync.ends_gap(_tab(), np.zeros(8000, dtype=np.float32),
                                 8000) is None


class TestTheEndsAreNotTheLength:
    """The counter-example, as a property rather than as a comment.

    The player's old What's Up tab is 80 bars, 295.4 s written, its music
    running 3.7 to 258.5 s because the last ten bars were never
    transcribed. Against the two recordings of it that exist:

                                   written clock       music span
      the 4:53 master (292.5 s)    0.96 % -- right     12.91 % -- false alarm
      the 4:13 cut    (253.9 s)   14.04 % -- right      0.34 % -- misses it

    So the span reading gets BOTH directions wrong, and these two tests pin
    that the verdict is taken over the clock.
    """

    def _find(self, monkeypatch, tab, samples, rate):
        rows = [(float(t), 0.0, 0.05) for t in range(0, 240, 6)]
        ends = autosync.ends_gap(tab, samples, rate)
        monkeypatch.setattr(
            autosync, "measure",
            lambda t, a, progress=None, tolerance_ms=25.0: (
                autosync.points_from_rows(rows), rows,
                (tab.duration_ms / 1000.0, len(samples) / rate), [], ends))
        return autosync.find(tab, "audio")

    def test_an_untranscribed_outro_is_not_a_different_transcription(
            self, monkeypatch):
        tab = _tab(bars=150, last_bar=124)   # 300 s written, music to 250 s
        found = self._find(monkeypatch, tab, *_audio(298.0))
        assert not found["wrong_length"], "a matching pair was refused"
        assert found["ends"]["tail_s"] < -40, found["ends"]
        assert found["points"]

    def test_and_a_cut_recording_is_still_named(self, monkeypatch):
        tab = _tab(bars=150, last_bar=124)   # the SAME tab
        found = self._find(monkeypatch, tab, *_audio(252.0))
        assert found["wrong_length"], "the span reading would hide this"
        assert found["length_gap"] > 0.1


class TestWhatThePlayerReads:
    def _screen(self, tmp_path, tab=None):
        song = tmp_path / "backing.mp3"
        song.write_bytes(b"x")
        config = Config()
        config.set_mp3_path_for("song", str(song))
        return PlayingScreen(tab or _tab(), config=config, song_key="song")

    def _report(self, ends, readable=True, wrong_length=False):
        return {
            "points": [(0.0, 0.0), (100.0, 10.0)], "readable": readable,
            "share": 0.9, "windows": 40, "ambiguous": 0, "usable": 36,
            "breaks": [], "sections": 1, "sections_used": 1,
            "unreadable": [], "covered": (0.0, 240.0), "song_s": 240.0,
            "tab_s": 240.0, "recording_s": 240.0, "length_gap": 0.0,
            "wrong_length": wrong_length, "key_gaps": [], "ends": ends,
        }

    def _lines(self, tmp_path, ends, **kw):
        screen = self._screen(tmp_path)
        report = self._report(ends, **kw)
        return " ".join(screen._auto_sync_report_lines(report["points"],
                                                       report))

    def _ends(self, lead=0.0, tail=0.0, tail_bars=0):
        return {"tab_start_s": 0.0, "tab_end_s": 0.0, "rec_start_s": 0.0,
                "rec_end_s": 0.0, "lead_s": lead, "tail_s": tail,
                "lead_bars": 0, "tail_bars": tail_bars}

    def test_a_pair_that_lines_up_says_nothing_about_the_ends(self, tmp_path):
        lines = self._lines(tmp_path, self._ends(lead=-0.4, tail=1.1))
        assert "sync point" not in lines
        assert "past the end" not in lines

    def test_a_leading_difference_is_one_sync_point(self, tmp_path):
        """His own sentence: *"Ist nur der erste ... Takt mehr/ oder wenige -
        kann ich es mit einmal Syncen hinkriegen."*"""
        lines = self._lines(tmp_path, self._ends(lead=-3.1),
                            readable=False)
        assert "2.5 s" not in lines
        assert "3.1 s" in lines and "one sync point" in lines

    def test_it_says_which_way_round_the_lead_is(self, tmp_path):
        later = self._lines(tmp_path, self._ends(lead=3.1), readable=False)
        earlier = self._lines(tmp_path, self._ends(lead=-3.1), readable=False)
        assert "after this tab's first note" in later
        assert "before this tab's first note" in earlier

    def test_a_stored_map_is_already_carrying_the_lead(self, tmp_path):
        """Naming it where a map was stored is advice to fix something that
        is fixed: the points carry the constant."""
        lines = self._lines(tmp_path, self._ends(lead=-3.1), readable=True)
        assert "one sync point" not in lines

    def test_a_tab_whose_music_stops_early_is_explained(self, tmp_path):
        lines = self._lines(tmp_path, self._ends(tail=-33.2, tail_bars=10))
        assert "33 s before" in lines
        assert "costs the sync nothing" in lines

    def test_it_leaves_the_bar_count_to_the_line_that_owns_it(self, tmp_path):
        """`_silent_tail` is in the same panel and says "10 empty bars at
        the end". One fact per sentence."""
        lines = self._lines(tmp_path, self._ends(tail=-33.2, tail_bars=10))
        assert "10 bars" not in lines

    def test_a_tab_that_writes_past_the_recording_is_explained(self, tmp_path):
        lines = self._lines(tmp_path, self._ends(tail=8.1))
        assert "8 s of music past the end" in lines

    def test_a_tail_inside_the_noise_says_nothing(self, tmp_path):
        """Every correct pair here sits at 0.1 to 3.8 s."""
        lines = self._lines(tmp_path, self._ends(tail=3.8))
        assert "past the end" not in lines and "before the" not in lines

    def test_the_wrong_length_branch_says_where_the_gap_sits(self, tmp_path):
        """A 14 % clock gap with 8 s at the ends is a gap in the MIDDLE, and
        that is the one case that means "go and get another file". Said on
        BOTH of that branch's answers -- the tempo reading and the bare
        lengths -- or the half that ran would be the half with no ends.
        """
        report = self._report(self._ends(lead=3.0, tail=5.3),
                              readable=False, wrong_length=True)
        report["tab_s"], report["recording_s"] = 295.4, 253.9
        report["length_gap"] = 0.14
        screen = self._screen(tmp_path)
        lines = " ".join(screen._auto_sync_report_lines(report["points"],
                                                        report))
        assert "3.0 s" in lines and "one sync point" in lines
        assert "5 s of music past the end" in lines

    def test_a_report_with_no_ends_at_all_is_not_a_crash(self, tmp_path):
        lines = self._lines(tmp_path, None)
        assert "found by listening" in lines


class TestTheSilentTailIsAboutTheFileAndNotTheTrack:
    """*A guitar that sits out the outro is not a tab that ends in silence.*

    `_silent_tail` read the track being PLAYED, so on the player's own
    "Love Walked In" it reported 9 empty bars and 28 seconds of silence at
    the end while the file has none at all -- the one line that exists to
    end the "my clock does not match YouTube" confusion was delivering it
    instead.
    """

    def _file(self, tmp_path, quiet_from, other_quiet_from=None):
        """A two-guitar GP5: `quiet_from` is where the first part stops."""
        import guitarpro as gp
        from gp_builder import REST, beat, guitar_track, write

        bars = 20
        def part(stop):
            return [("", [[(4, [(6, 3)])] if i < stop else [(4, REST)]
                          for i in range(bars)])]

        song = gp.Song()
        song.title, song.artist, song.album = "t", "MySician", "Diagnostics"
        song.tempo, song.tempoName = 120, ""
        song.measureHeaders, song.tracks = [], []
        first = guitar_track(song, part(quiet_from), name="Lead")
        song.tracks.append(first)
        # A second PITCHED track, mirroring the headers the first one made --
        # `guitar_track` appends them, so calling it twice would double the
        # song.
        second = gp.Track(song=song)
        second.number = 2
        second.name = "Rhythm"
        second.fretCount = 24
        second.channel.instrument = 30
        second.strings = list(first.strings)
        second.measures = []
        stop = bars if other_quiet_from is None else other_quiet_from
        for i, mirror in enumerate(first.measures):
            measure = gp.Measure(track=second, header=mirror.header)
            voice = gp.Voice(measure=measure)
            voice.beats = [beat(voice, 4, [(6, 5)] if i < stop else REST)]
            empty = gp.Voice(measure=measure)
            empty.beats = []
            measure.voices = [voice, empty]
            second.measures.append(measure)
        song.tracks.append(second)
        path = tmp_path / "two parts.gp5"
        write(song, path)
        return path

    def _screen(self, tmp_path, path):
        from pickhero.tabs.loader import load_gp_file
        song = tmp_path / "backing.mp3"
        song.write_bytes(b"x")
        config = Config()
        config.set_mp3_path_for("song", str(song))
        return PlayingScreen(load_gp_file(path, track_index=0), config=config,
                             song_key="song", song_path=str(path))

    def test_a_part_that_sits_out_the_outro_is_not_a_silent_tail(
            self, tmp_path):
        path = self._file(tmp_path, quiet_from=6)
        screen = self._screen(tmp_path, path)
        assert screen._silent_tail() is None, (
            "the played track stops early and the band plays on")

    def test_a_tab_that_really_ends_in_silence_still_says_so(self, tmp_path):
        """The control: without it the whole class passes on a `_silent_tail`
        that always answers None."""
        path = self._file(tmp_path, quiet_from=6, other_quiet_from=6)
        screen = self._screen(tmp_path, path)
        tail = screen._silent_tail()
        assert tail is not None, "a file that really ends in silence"
        assert tail[1] >= 10

    def test_it_reads_the_file_once(self, tmp_path):
        """Every track is parsed for it, and it is asked from a panel
        redrawn every frame while it is open."""
        path = self._file(tmp_path, quiet_from=6)
        screen = self._screen(tmp_path, path)
        reads = []
        real = screen._measure_silent_tail
        screen._measure_silent_tail = lambda: reads.append(1) or real()
        for _ in range(60):
            screen._silent_tail()
        assert len(reads) == 1, f"read {len(reads)} times"
