"""The run log is a module, and the screen's method is the seam.

412 lines of it lived inside `PlayingScreen` -- the class that also draws
three views, the HUD, the footer and the help page -- so the one file every
diagnosis in this project depends on was buried in the drawing code.

What these tests hold is the MOVE, not the format: that the screen really
delegates, that the module is importable on its own, and that the names the
two still share have one owner each. The format itself is held by the dozens
of tests that read a log back, in test_scrolling.py and four other files.
"""

import io

from pickhero import run_log


class TestTheModuleStandsOnItsOwn:
    def test_it_imports_without_the_playing_screen(self):
        """`scrolling` imports this; the cycle is closed at call time, and
        nothing at module level may reach back into the UI."""
        import ast
        import pathlib
        source = pathlib.Path(run_log.__file__).read_text()
        tree = ast.parse(source)
        for node in tree.body:
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                names = [a.name for a in node.names]
                module = getattr(node, "module", "") or ""
                assert "pickhero.ui" not in module, names
                assert not any(n.startswith("pickhero.ui") for n in names)

    def test_the_two_names_it_borrows_are_borrowed_at_call_time(self):
        """`AUDIO_CLOCK_SLACK_MS` belongs to the tracking loop and
        `_engraver_state` is also imported by tools/doctor.py from there --
        so both stay in `scrolling` and neither is copied."""
        import pathlib
        source = pathlib.Path(run_log.__file__).read_text()
        assert "from pickhero.ui.scrolling import" in source
        assert "AUDIO_CLOCK_SLACK_MS = " not in source
        assert "def _engraver_state" not in source

    def test_max_logged_anchors_has_one_owner(self):
        """It moved with the only code that reads it; a copy left behind
        would be one answer with two owners, which is the fault
        FRAME_BUDGET_MS was carrying."""
        import pathlib

        from pickhero.ui import scrolling
        assert run_log.MAX_LOGGED_ANCHORS == 20
        screen_source = pathlib.Path(scrolling.__file__).read_text()
        assert "MAX_LOGGED_ANCHORS" not in screen_source


class TestTheScreenDelegates:
    def test_the_method_is_three_lines_of_delegation(self):
        """Not an assertion about style: a second implementation here is how
        the module and the screen come to write different logs."""
        import ast
        import pathlib

        from pickhero.ui import scrolling
        tree = ast.parse(pathlib.Path(scrolling.__file__).read_text())
        cls = next(n for n in tree.body
                   if isinstance(n, ast.ClassDef) and n.name == "PlayingScreen")
        fn = next(m for m in cls.body
                  if getattr(m, "name", "") == "_write_run_log")
        calls = [n for n in ast.walk(fn) if isinstance(n, ast.Call)]
        assert len(calls) == 1
        assert isinstance(calls[0].func, ast.Attribute)
        assert calls[0].func.attr == "write"
        assert fn.end_lineno - fn.lineno < 15


class TestTheHelpersThatMovedWithIt:
    def test_technique_flags_reads_what_the_tab_asks_for(self):
        """One letter each, so a whole song's techniques fit in a column."""
        from pickhero.tabs.timeline import NoteEvent
        plain = NoteEvent(timestamp_ms=0.0, midi_note=40, string=6, fret=0,
                          duration_ms=100.0)
        assert run_log._technique_flags(plain) == "-"
        muted = NoteEvent(timestamp_ms=0.0, midi_note=40, string=6, fret=0,
                          duration_ms=100.0, dead=True, palm_mute=True)
        assert run_log._technique_flags(muted) == "dp"

    def test_a_dash_rather_than_an_empty_cell(self):
        """An empty cell in a tab-separated table is a column that has gone
        missing, and `tools/coach.py` reads this one by name."""
        from pickhero.tabs.timeline import NoteEvent
        note = NoteEvent(timestamp_ms=0.0, midi_note=40, string=6, fret=0,
                         duration_ms=100.0)
        flags = run_log._technique_flags(note)
        assert flags and "\t" not in flags


class TestItStillWritesALog:
    def test_a_header_comes_out(self):
        """The format is held elsewhere; this only proves the move is wired."""
        from pickhero.config import Config
        from pickhero.matcher import NoteMatcher
        from pickhero.tabs.timeline import (NoteEvent, SongMetadata, Timeline)
        from pickhero.ui.scrolling import PlayingScreen
        timeline = Timeline(
            notes=[NoteEvent(timestamp_ms=0.0, midi_note=40, string=6,
                             fret=0, duration_ms=500.0)],
            metadata=SongMetadata(title="t", artist="a", tempo=120.0,
                                  tuning=[40, 45, 50, 55, 59, 64]))
        screen = PlayingScreen(timeline, config=Config())
        screen._song_key = "test.gp5"
        screen._matcher = NoteMatcher(timeline, timing_window_ms=150.0)
        fh = io.StringIO()
        screen._write_run_log(fh)
        text = fh.getvalue()
        assert text.startswith("# MySician run log")
        assert "\nsong\t" in text
        assert "\nnotes_written\t1\n" in text
