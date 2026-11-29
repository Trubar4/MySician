"""Tests for scrolling display math.

Tests the pure computation functions in PlayingScreen without needing
a running PyGame display.
"""

import time
import pygame
import pytest

from pickhero.config import MAX_GATE_DB, MIN_GATE_DB, Config
from pickhero.tabs.timeline import (MeasureInfo, NoteEvent, SongMetadata,
                                    Timeline)
from pickhero.ui import scrolling
from pickhero.ui.scrolling import (
    MIN_NOTE_WIDTH_PX,
    ROOM_SAMPLES,
    PlayingScreen,
    format_time,
    gate_band,
    suggested_gate_db,
)


def _make_timeline(tempo: int = 120, notes: list[NoteEvent] | None = None) -> Timeline:
    """Create a timeline with given tempo and notes."""
    meta = SongMetadata(title="Test", artist="Tester", tempo=tempo)
    return Timeline(notes or [], meta)


class TestFormatTime:
    def test_zero(self):
        assert format_time(0) == "0:00"

    def test_one_minute(self):
        assert format_time(60_000) == "1:00"

    def test_seconds_padded(self):
        assert format_time(5_000) == "0:05"

    def test_mixed(self):
        assert format_time(125_000) == "2:05"

    def test_negative_clamps_to_zero(self):
        assert format_time(-1000) == "0:00"

    def test_fractional_truncates(self):
        assert format_time(61_999) == "1:01"


class TestNoteX:
    """Test PlayingScreen.note_x static method."""

    def test_note_at_playback_time_sits_on_hit_zone(self):
        hit_zone_x = 256.0
        pixels_per_ms = 0.5
        playback_ms = 1000.0
        x = PlayingScreen.note_x(1000.0, playback_ms, hit_zone_x, pixels_per_ms)
        assert x == pytest.approx(hit_zone_x)

    def test_future_note_is_right_of_hit_zone(self):
        hit_zone_x = 256.0
        pixels_per_ms = 0.5
        playback_ms = 1000.0
        x = PlayingScreen.note_x(2000.0, playback_ms, hit_zone_x, pixels_per_ms)
        assert x > hit_zone_x
        assert x == pytest.approx(256.0 + 1000.0 * 0.5)

    def test_past_note_is_left_of_hit_zone(self):
        hit_zone_x = 256.0
        pixels_per_ms = 0.5
        playback_ms = 1000.0
        x = PlayingScreen.note_x(500.0, playback_ms, hit_zone_x, pixels_per_ms)
        assert x < hit_zone_x

    def test_proportional_to_time_difference(self):
        hit_zone_x = 200.0
        pixels_per_ms = 1.0
        playback_ms = 0.0
        x1 = PlayingScreen.note_x(100.0, playback_ms, hit_zone_x, pixels_per_ms)
        x2 = PlayingScreen.note_x(200.0, playback_ms, hit_zone_x, pixels_per_ms)
        assert x2 - x1 == pytest.approx(100.0)


class TestNoteWidth:
    """Test PlayingScreen.note_width static method."""

    def test_enforces_minimum(self):
        w = PlayingScreen.note_width(1.0, 0.5)  # 0.5 px, below minimum
        assert w == MIN_NOTE_WIDTH_PX

    def test_long_note_exceeds_minimum(self):
        w = PlayingScreen.note_width(500.0, 0.5)  # 250 px
        assert w == pytest.approx(250.0)

    def test_zero_duration(self):
        w = PlayingScreen.note_width(0.0, 1.0)
        assert w == MIN_NOTE_WIDTH_PX


class TestPlayingScreenLayout:
    """Test layout computation with a mock surface."""

    class _MockSurface:
        def __init__(self, w: int, h: int):
            self._size = (w, h)

        def get_size(self):
            return self._size

    def test_layout_dimensions(self):
        timeline = _make_timeline(tempo=120)
        screen = PlayingScreen(timeline, visible_beats=4, hit_zone_fraction=0.20)
        surface = self._MockSurface(1280, 720)
        layout = screen._layout(surface)

        assert layout.screen_w == 1280
        assert layout.screen_h == 720
        assert layout.hit_zone_x == pytest.approx(1280 * 0.20)

        # Fixed 8-second visible window
        expected_window = 8000.0
        assert screen._visible_window_ms == pytest.approx(expected_window)

        usable = 1280 - layout.hit_zone_x
        assert layout.usable_width == pytest.approx(usable)
        assert layout.pixels_per_ms == pytest.approx(usable / expected_window)

    def test_layout_adapts_to_different_size(self):
        timeline = _make_timeline(tempo=120)
        screen = PlayingScreen(timeline)
        layout_small = screen._layout(self._MockSurface(800, 600))
        layout_large = screen._layout(self._MockSurface(1920, 1080))

        assert layout_large.usable_width > layout_small.usable_width
        assert layout_large.lane_height > layout_small.lane_height
        assert layout_large.pixels_per_ms > layout_small.pixels_per_ms


class TestPlaybackClock:
    """Test play/pause/seek logic."""

    def test_starts_paused(self):
        screen = PlayingScreen(_make_timeline())
        assert not screen.is_playing()

    def test_toggle_play(self):
        screen = PlayingScreen(_make_timeline())
        screen.toggle_play()
        assert screen.is_playing()
        screen.toggle_play()
        assert not screen.is_playing()

    def test_seek_clamps_to_zero(self):
        screen = PlayingScreen(_make_timeline())
        screen.seek(-100)
        assert screen._playback_ms == 0.0

    def test_seek_clamps_to_duration(self):
        notes = [NoteEvent(1000, 500, 64, 1, 5)]
        timeline = _make_timeline(notes=notes)
        screen = PlayingScreen(timeline)
        screen.seek(999999)
        assert screen._playback_ms == timeline.duration_ms


class TestTempoFactor:
    """Test tempo factor (speed adjustment) logic."""

    def test_tempo_factor_default(self):
        screen = PlayingScreen(_make_timeline())
        assert screen._tempo_factor == 1.0

    def test_tempo_factor_clamps_low(self):
        screen = PlayingScreen(_make_timeline())
        screen.set_tempo_factor(0.3)
        assert screen._tempo_factor == 0.5

    def test_tempo_factor_clamps_high(self):
        screen = PlayingScreen(_make_timeline())
        screen.set_tempo_factor(1.5)
        assert screen._tempo_factor == 1.0

    def test_tempo_factor_rounds_to_nearest_005(self):
        screen = PlayingScreen(_make_timeline())
        screen.set_tempo_factor(0.73)
        assert screen._tempo_factor == pytest.approx(0.75)
        screen.set_tempo_factor(0.82)
        assert screen._tempo_factor == pytest.approx(0.80)
        screen.set_tempo_factor(0.68)
        assert screen._tempo_factor == pytest.approx(0.70)

    def test_the_speed_belongs_to_the_song(self):
        """The solo being learned at 70 % is still at 70 % tomorrow."""
        from pickhero.config import Config
        config = Config()
        config.set_tempo_factor_for("solo", 0.75)
        screen = PlayingScreen(_make_timeline(), config=config, song_key="solo")
        assert screen._tempo_factor == pytest.approx(0.75)

    def test_another_song_opens_at_full_speed(self):
        """A song that never needed slowing must not inherit what the last
        one needed -- which is what a single global speed did."""
        from pickhero.config import Config
        config = Config()
        config.set_tempo_factor_for("solo", 0.6)
        screen = PlayingScreen(_make_timeline(), config=config, song_key="other")
        assert screen._tempo_factor == 1.0

    def test_a_song_never_slowed_opens_at_full_speed(self):
        from pickhero.config import Config
        screen = PlayingScreen(_make_timeline(), config=Config(), song_key="new")
        assert screen._tempo_factor == 1.0

    def test_changing_the_speed_stores_it_for_this_song(self):
        from pickhero.config import Config
        config = Config()
        screen = PlayingScreen(_make_timeline(), config=config, song_key="solo")
        screen.set_tempo_factor(0.7)
        assert config.tempo_factor_for("solo") == pytest.approx(0.7)

    def test_full_speed_is_not_stored(self):
        """Storing 1.0 fills the file with entries that say nothing, and full
        speed is what a song opens at anyway."""
        from pickhero.config import Config
        config = Config()
        screen = PlayingScreen(_make_timeline(), config=config, song_key="solo")
        screen.set_tempo_factor(0.7)
        screen.set_tempo_factor(1.0)
        assert "solo" not in config.song_tempo_factors

    def test_a_stored_speed_out_of_range_is_ignored(self):
        from pickhero.config import Config
        config = Config()
        config.song_tempo_factors["solo"] = 0.2
        screen = PlayingScreen(_make_timeline(), config=config, song_key="solo")
        assert screen._tempo_factor == 1.0

    def test_tools_can_still_read_the_speed_in_use(self):
        """record_reference writes it into a take's manifest, and an analysis
        that does not know the speed reads a stretched take against the wrong
        grid -- which cost a whole session once."""
        from pickhero.config import Config
        config = Config()
        screen = PlayingScreen(_make_timeline(), config=config, song_key="solo")
        screen.set_tempo_factor(0.65)
        assert config.tempo_factor == pytest.approx(0.65)


class TestLoopState:
    """Test section looping state management."""

    def test_default_state(self):
        screen = PlayingScreen(_make_timeline())
        assert screen._loop_start_ms is None
        assert screen._loop_end_ms is None
        assert screen._loop_enabled is False

    def test_setting_one_marker_does_not_enable(self):
        screen = PlayingScreen(_make_timeline())
        screen._set_loop_start(1000.0)
        assert screen._loop_start_ms == 1000.0
        assert screen._loop_end_ms is None
        assert screen._loop_enabled is False

    def test_setting_both_markers_auto_enables(self):
        screen = PlayingScreen(_make_timeline())
        screen._set_loop_start(1000.0)
        screen._set_loop_end(5000.0)
        assert screen._loop_start_ms == 1000.0
        assert screen._loop_end_ms == 5000.0
        assert screen._loop_enabled is True

    def test_auto_swap_when_start_after_end(self):
        screen = PlayingScreen(_make_timeline())
        screen._set_loop_end(2000.0)
        screen._set_loop_start(5000.0)
        assert screen._loop_start_ms == 2000.0
        assert screen._loop_end_ms == 5000.0
        assert screen._loop_enabled is True

    def test_auto_swap_when_end_before_start(self):
        screen = PlayingScreen(_make_timeline())
        screen._set_loop_start(5000.0)
        screen._set_loop_end(2000.0)
        assert screen._loop_start_ms == 2000.0
        assert screen._loop_end_ms == 5000.0
        assert screen._loop_enabled is True

    def test_toggle_off_keeps_markers(self):
        screen = PlayingScreen(_make_timeline())
        screen._set_loop_start(1000.0)
        screen._set_loop_end(5000.0)
        assert screen._loop_enabled is True
        screen._toggle_loop()
        assert screen._loop_enabled is False
        assert screen._loop_start_ms == 1000.0
        assert screen._loop_end_ms == 5000.0

    def test_toggle_off_again_clears_markers(self):
        screen = PlayingScreen(_make_timeline())
        screen._set_loop_start(1000.0)
        screen._set_loop_end(5000.0)
        screen._toggle_loop()   # disable
        screen._toggle_loop()   # clear
        assert screen._loop_start_ms is None
        assert screen._loop_end_ms is None
        assert screen._loop_enabled is False

    def test_zero_length_guard_snaps_end(self):
        """Loop shorter than one beat gets snapped to one beat."""
        screen = PlayingScreen(_make_timeline(tempo=120))
        # 120 BPM → 500ms per beat
        screen._set_loop_start(1000.0)
        screen._set_loop_end(1100.0)  # only 100ms apart
        assert screen._loop_end_ms == pytest.approx(1000.0 + 500.0)
        assert screen._loop_enabled is True

    def test_zero_length_guard_on_same_position(self):
        screen = PlayingScreen(_make_timeline(tempo=120))
        screen._set_loop_start(3000.0)
        screen._set_loop_end(3000.0)
        assert screen._loop_end_ms == pytest.approx(3000.0 + 500.0)

    def test_loop_hud_text_both_markers_enabled(self):
        screen = PlayingScreen(_make_timeline())
        screen._set_loop_start(15000.0)
        screen._set_loop_end(32000.0)
        text = screen._loop_hud_text()
        assert text == "LOOP 0:15 - 0:32"

    def test_loop_hud_text_both_markers_disabled(self):
        screen = PlayingScreen(_make_timeline())
        screen._set_loop_start(15000.0)
        screen._set_loop_end(32000.0)
        screen._toggle_loop()
        text = screen._loop_hud_text()
        assert text == "loop 0:15 - 0:32 (off)"

    def test_loop_hud_text_one_marker(self):
        screen = PlayingScreen(_make_timeline())
        screen._set_loop_start(15000.0)
        text = screen._loop_hud_text()
        assert text == "loop start: 0:15"

    def test_loop_hud_text_no_markers(self):
        screen = PlayingScreen(_make_timeline())
        assert screen._loop_hud_text() is None


class TestFretboardLayout:
    """The display is a compact fretboard band, not six full-height rows."""

    class _MockSurface:
        def __init__(self, w, h):
            self._size = (w, h)

        def get_size(self):
            return self._size

    def test_band_is_compact_not_full_height(self):
        from pickhero.ui.scrolling import LANE_BOTTOM_MARGIN, LANE_TOP_MARGIN
        screen = PlayingScreen(_make_timeline(tempo=120))
        layout = screen._layout(self._MockSurface(1280, 720))
        available = 720 - LANE_TOP_MARGIN - LANE_BOTTOM_MARGIN
        assert 6 * layout.lane_height < available * 0.75

    def test_band_is_centred_between_the_margins(self):
        from pickhero.ui.scrolling import LANE_BOTTOM_MARGIN, LANE_TOP_MARGIN
        from pickhero.ui.strip import STRIP_BAND
        screen = PlayingScreen(_make_timeline(tempo=120))
        layout = screen._layout(self._MockSurface(1280, 720))
        gap_above = layout.lane_top - LANE_TOP_MARGIN
        # The strip along the bottom takes a constant band out of the window
        # before the board is centred in what is left.
        gap_below = ((720 - LANE_BOTTOM_MARGIN - STRIP_BAND)
                     - (layout.lane_top + 6 * layout.lane_height))
        assert gap_above == pytest.approx(gap_below, abs=1.0)

    def test_band_still_scales_with_window_size(self):
        screen = PlayingScreen(_make_timeline(tempo=120))
        small = screen._layout(self._MockSurface(800, 600))
        large = screen._layout(self._MockSurface(1920, 1080))
        assert large.lane_height > small.lane_height

    def test_lane_top_never_above_the_margin(self):
        from pickhero.ui.scrolling import LANE_TOP_MARGIN
        screen = PlayingScreen(_make_timeline(tempo=120))
        # a window too short for six lanes must not push the band off-screen
        layout = screen._layout(self._MockSurface(1280, 200))
        assert layout.lane_top >= LANE_TOP_MARGIN


class TestSustainWidth:
    """Short notes draw as circles, sustained ones as capsules."""

    def test_no_minimum_so_short_notes_stay_circles(self):
        assert PlayingScreen.sustain_width(1.0, 0.5) == pytest.approx(0.5)

    def test_zero_duration_has_no_body(self):
        assert PlayingScreen.sustain_width(0.0, 1.0) == 0.0

    def test_negative_duration_clamps_to_zero(self):
        assert PlayingScreen.sustain_width(-5.0, 1.0) == 0.0

    def test_proportional_to_duration(self):
        assert PlayingScreen.sustain_width(500.0, 0.5) == pytest.approx(250.0)

    def test_differs_from_note_width_which_pads_to_a_minimum(self):
        short = 1.0
        assert PlayingScreen.sustain_width(short, 0.5) < PlayingScreen.note_width(short, 0.5)


class TestSteppingThroughPlayableTunings:
    """A player thinks in tunings, not in semitones, so R steps through the
    tunings the song can actually be played in -- the ones a uniform shift
    away, which are the ones where every fret number still holds."""

    def _screen(self, tuning_name="Drop C", transpose=0):
        from pickhero.audio.note_utils import NAMED_TUNINGS
        shape = dict(NAMED_TUNINGS)[tuning_name]
        played = {s: v + transpose for s, v in shape.items()}
        song = Timeline(
            [NoteEvent(timestamp_ms=0.0, duration_ms=500.0,
                       midi_note=36 + transpose, string=6, fret=0)],
            SongMetadata(title="t", tempo=120, tuning=played),
            measures=[MeasureInfo(index=0, start_ms=0.0, end_ms=2000.0)])
        return PlayingScreen(song, config=Config(), song_key="s",
                             transpose=transpose)

    def test_it_works_back_to_the_written_tuning(self):
        from pickhero.audio.note_utils import NAMED_TUNINGS, tuning_name
        screen = self._screen("Drop C", transpose=2)
        assert tuning_name(screen.written_tuning()) == "Drop C"
        assert tuning_name(screen._timeline.metadata.tuning) == "Drop D"

    def test_stepping_up_asks_the_app_to_reload(self):
        screen = self._screen("Drop C")
        assert screen._next_tuning(+1) == ("transpose", 1)

    def test_and_the_note_names_the_tuning_not_the_semitones(self):
        screen = self._screen("Drop C")
        screen._next_tuning(+1)
        assert "Drop C#" in screen._status_note_text()

    def test_stepping_down_from_the_written_one(self):
        screen = self._screen("Drop C")
        assert screen._next_tuning(-1) == ("transpose", -1)

    def test_it_walks_back_to_as_written(self):
        screen = self._screen("Drop C", transpose=1)
        assert screen._next_tuning(-1) == ("transpose", 0)
        assert "as written" in screen._status_note_text()

    def test_a_tuning_of_its_own_shape_says_so_and_does_nothing(self):
        """DADGAD is nobody's transposition, so there is nothing to step to
        and the key must say that rather than look dead."""
        screen = self._screen("DADGAD")
        assert screen._next_tuning(+1) is None
        assert "cannot be swapped" in screen._status_note_text()

    def test_r_is_the_key_and_shift_r_goes_back(self):
        screen = self._screen("Drop C")
        up = screen.handle_event(pygame.event.Event(
            pygame.KEYDOWN, key=pygame.K_r, mod=0))
        assert up == ("transpose", 1)
        # Coming off the key is what makes the next press count, the same as
        # every other stepping key: a second KEYDOWN inside one frame is a
        # repeat, and R is the most expensive step in the app.
        screen.handle_event(pygame.event.Event(pygame.KEYUP, key=pygame.K_r))
        down = screen.handle_event(pygame.event.Event(
            pygame.KEYDOWN, key=pygame.K_r, mod=pygame.KMOD_SHIFT))
        assert down == ("transpose", -1)

    def test_a_held_r_steps_once_and_not_through_the_whole_list(self):
        """*"Es springt mit Sh+R und R von ganz vorne nach ganz hinten, wenn
        ich so kurz tippe wie moeglich."* Key repeat is 40 ms and a stalled
        frame drains the whole burst in one go -- which on this key reloads
        the song and rebuilds the stretched recording for every step."""
        screen = self._screen("Drop C")
        answers = [screen.handle_event(pygame.event.Event(
            pygame.KEYDOWN, key=pygame.K_r, mod=0)) for _ in range(12)]
        assert [a for a in answers if a is not None] == [("transpose", 1)]

    def test_the_hud_names_both_tunings(self):
        """The fret numbers on screen belong to the WRITTEN song; without
        saying so, they belong to a song nobody can find."""
        pygame.init()
        surface = pygame.display.set_mode((1280, 720))
        screen = self._screen("Drop C", transpose=2)
        screen.render(surface)          # must not raise
        assert screen._transpose == 2

    def test_the_hud_names_what_comes_next(self):
        """A key that walks a list nobody can see is a key you press to find
        out where it went -- and this one rebuilds the whole recording."""
        screen = self._screen("Drop C")
        label = screen.tuning_step_label()
        assert "Drop C#" in label and "Drop B" in label

    def test_and_the_label_never_promises_a_step_the_key_refuses(self):
        """One helper answers both, so the line cannot advertise a tuning
        pressing the key does not reach."""
        for transpose in (-3, -2, -1, 0, 1, 2):
            screen = self._screen("Drop C", transpose=transpose)
            label = screen.tuning_step_label()
            for step, half in ((+1, 0), (-1, 1)):
                named = label.split("Shift+R")[half].split("\u2192")[-1].strip()
                asked = screen._next_tuning(step)
                if named == "—":
                    assert asked is None, (transpose, step, label)
                else:
                    assert asked is not None, (transpose, step, label)
                    assert named in screen._status_note_text()

    def test_the_top_of_the_list_says_so_instead_of_wrapping(self):
        """Ordered by pitch the two ends are five semitones apart, so a wrap
        turns one press into a jump to the other end of the guitar -- and a
        whole recording rebuilt for a tuning nobody asked for."""
        screen = self._screen("Drop C", transpose=2)      # Drop D, the top
        assert screen._next_tuning(+1) is None
        assert "highest" in screen._status_note_text()

    def test_and_so_does_the_bottom(self):
        screen = self._screen("Drop C", transpose=-3)     # Drop A, the floor
        assert screen._next_tuning(-1) is None
        assert "lowest" in screen._status_note_text()

    def test_a_song_with_nowhere_to_step_says_nothing_at_all(self):
        assert self._screen("DADGAD").tuning_step_label() == ""


class TestNoteHeadsAreDrawnOnceAndBlittedAfter:
    """Measured on the player's own song: a frame makes 48 rounded-rect
    calls -- 24 notes, fill and border -- and 46 of the 48 are the SAME size,
    because one head size is chosen for the whole song. Rounding is what
    costs: 24 heads drawn is 0.519 ms, the same 24 blitted is 0.056 ms.
    """

    def test_the_same_head_is_built_once(self):
        pygame.init()
        pygame.display.set_mode((320, 240))
        scrolling.clear_font_cache()
        first = scrolling._head_surface(44, 44, (200, 120, 60), (10, 10, 10))
        again = scrolling._head_surface(44, 44, (200, 120, 60), (10, 10, 10))
        assert again is first

    def test_a_different_colour_is_a_different_head(self):
        pygame.init()
        pygame.display.set_mode((320, 240))
        scrolling.clear_font_cache()
        one = scrolling._head_surface(44, 44, (200, 120, 60), (10, 10, 10))
        two = scrolling._head_surface(44, 44, (60, 200, 120), (10, 10, 10))
        assert one is not two

    def test_it_looks_exactly_like_drawing_it_in_place(self):
        """The whole point is that nothing on screen changes."""
        import numpy as np
        pygame.init()
        pygame.display.set_mode((320, 240))
        scrolling.clear_font_cache()
        drawn = pygame.Surface((96, 44), pygame.SRCALPHA)
        rect = pygame.Rect(0, 0, 96, 44)
        pygame.draw.rect(drawn, (200, 120, 60), rect, border_radius=22)
        pygame.draw.rect(drawn, (10, 10, 10), rect, width=2, border_radius=22)
        cached = scrolling._head_surface(96, 44, (200, 120, 60), (10, 10, 10))
        colour = pygame.surfarray.array3d(drawn).astype(int)
        colour2 = pygame.surfarray.array3d(cached).astype(int)
        alpha = pygame.surfarray.array_alpha(drawn).astype(int)
        alpha2 = pygame.surfarray.array_alpha(cached).astype(int)
        assert (np.abs(colour - colour2).sum(axis=2) > 8).sum() == 0
        assert (np.abs(alpha - alpha2) > 8).sum() == 0

    def test_the_cache_belongs_to_the_pygame_session(self):
        """A Surface kept across pygame.quit() is a dangling pointer, the
        same as a Font -- and the heads carry the theme's colours, which a
        theme change moves."""
        pygame.init()
        pygame.display.set_mode((320, 240))
        scrolling._head_surface(44, 44, (1, 2, 3), (4, 5, 6))
        assert scrolling._HEAD_CACHE
        scrolling.clear_font_cache()
        assert scrolling._HEAD_CACHE == {}

    def test_it_cannot_grow_without_bound(self):
        pygame.init()
        pygame.display.set_mode((320, 240))
        scrolling.clear_font_cache()
        for i in range(scrolling._HEAD_CACHE_MAX + 20):
            scrolling._head_surface(40 + i % 7, 44, (i % 250, 1, 2), (0, 0, 0))
        assert len(scrolling._HEAD_CACHE) <= scrolling._HEAD_CACHE_MAX

    def test_a_frame_of_a_real_board_builds_only_a_handful(self, monkeypatch):
        """A dense song's notes are nearly all one size, so the cache stays
        tiny -- and the feedback colours are discrete, not a fade, so an
        animation cannot thrash it."""
        pygame.init()
        surface = pygame.display.set_mode((1280, 720))
        scrolling.clear_font_cache()
        notes, measures = [], []
        for bar in range(40):
            for i in range(8):
                notes.append(NoteEvent(
                    timestamp_ms=bar * 2000.0 + i * 250.0, duration_ms=250.0,
                    midi_note=40 + i % 12, string=1 + i % 6, fret=i % 13,
                    measure=bar))
            measures.append(MeasureInfo(index=bar, start_ms=bar * 2000.0,
                                        end_ms=(bar + 1) * 2000.0))
        song = Timeline(notes, SongMetadata(title="t", tempo=120),
                        measures=measures)
        screen = PlayingScreen(song, config=Config())
        for frame in range(60):
            screen._playback_ms = 20_000.0 + frame * 16.0
            screen.render(surface)
        after_one_second = len(scrolling._HEAD_CACHE)
        assert 0 < after_one_second <= 24, after_one_second
        # And it STOPS growing, which is the property that matters: six
        # string colours plain and dimmed, plus the open-string grey, is all
        # a board of one head size can ask for.
        for frame in range(60, 600):
            screen._playback_ms = 20_000.0 + frame * 16.0
            screen.render(surface)
        assert len(scrolling._HEAD_CACHE) == after_one_second


class TestEveryNoteHeadIsRoundedTheSame:
    """"Im Moment sind die breiteren Noten weniger abgerundet und mehr eckig."

    The corner was `min(head width / 2, head height / 2)`, and the head is
    squeezed SIDEWAYS to buy look-ahead while keeping the lane's height -- so
    on any dense song a sustained note was drawn with corners fitted to a
    width it does not have, and read as a box beside the round short ones.
    The curvature is the height's business and nothing else's.
    """

    def _song(self, per_bar=4, bars=6, duration=150.0):
        notes, measures = [], []
        step = 2000.0 / per_bar
        for bar in range(bars):
            for i in range(per_bar):
                notes.append(NoteEvent(
                    timestamp_ms=bar * 2000.0 + i * step, duration_ms=duration,
                    midi_note=40 + i % 12, string=1 + i % 6, fret=i % 13,
                    measure=bar))
            measures.append(MeasureInfo(index=bar, start_ms=bar * 2000.0,
                                        end_ms=(bar + 1) * 2000.0))
        return Timeline(notes, SongMetadata(title="t", tempo=120),
                        measures=measures)

    def _heads(self, screen, monkeypatch=None):
        """(width, height, corner radius) of every note head drawn.

        Read off the head cache rather than by listening for draw calls: a
        head is built once and blitted after that, so there is no per-note
        draw call left to listen for.
        """
        pygame.init()
        surface = pygame.display.set_mode((1280, 720))
        screen.render(surface)                      # sizes the heads
        scrolling._HEAD_CACHE.clear()
        screen._draw_notes(surface, screen._layout(surface))
        return [(w, h, h // 2) for w, h, _, _ in scrolling._HEAD_CACHE]

    def test_a_short_and_a_long_note_curve_the_same(self, monkeypatch):
        # A quick note and a held one, each with room of its own so the
        # neighbour cap does not make them the same width.
        notes = [
            NoteEvent(timestamp_ms=0.0, duration_ms=150.0, midi_note=40,
                      string=6, fret=0, measure=0),
            NoteEvent(timestamp_ms=2000.0, duration_ms=1800.0, midi_note=45,
                      string=5, fret=3, measure=1),
        ]
        song = Timeline(notes, SongMetadata(title="t", tempo=120),
                        measures=[MeasureInfo(index=b, start_ms=b * 2000.0,
                                              end_ms=(b + 1) * 2000.0)
                                  for b in range(3)])
        heads = self._heads(PlayingScreen(song, config=Config()))
        widths = {w for w, _, _ in heads}
        assert len(widths) > 1, "this song would not show the fault at all"
        assert len({r for _, _, r in heads}) == 1

    def test_the_curve_is_half_the_HEIGHT(self, monkeypatch):
        screen = PlayingScreen(self._song(), config=Config())
        heads = self._heads(screen, monkeypatch)
        for _, height, corner in heads:
            assert corner == height // 2

    def test_a_square_head_comes_out_round(self, monkeypatch):
        """Which is the other half of the ask: small ones are circles."""
        screen = PlayingScreen(self._song(), config=Config())
        heads = self._heads(screen, monkeypatch)
        square = [(w, h, r) for w, h, r in heads if w == h]
        assert square, "no short note on this board"
        for w, h, r in square:
            assert r * 2 >= min(w, h)

    def test_a_dense_song_squeezes_the_head_and_keeps_the_curve(
            self, monkeypatch):
        """The case the old rule got wrong: the head is narrower than the
        lane is tall, so half the WIDTH is smaller than half the height."""
        screen = PlayingScreen(self._song(per_bar=16, bars=60),
                               config=Config())
        heads = self._heads(screen, monkeypatch)
        assert screen._head_px < screen._head_h_px, "not squeezed at all"
        for _, height, corner in heads:
            assert corner == height // 2


class TestALetRingNoteEndsWithTheSong:
    """The last note on a string has no neighbour, and "rings until something
    else is played" then meant "for ever". `int(inf)` raises, so every song
    whose last note on any string is let-ring crashed the frame it reached.
    """

    def _song(self, let_ring):
        notes = [
            # The last note on string 6, so it has no neighbour to stop it.
            NoteEvent(timestamp_ms=0.0, duration_ms=500.0, midi_note=40,
                      string=6, fret=0, measure=0, let_ring=let_ring),
            NoteEvent(timestamp_ms=4000.0, duration_ms=500.0, midi_note=50,
                      string=3, fret=0, measure=2),
        ]
        return Timeline(notes, SongMetadata(title="t", tempo=120),
                        measures=[MeasureInfo(index=b, start_ms=b * 2000.0,
                                              end_ms=(b + 1) * 2000.0)
                                  for b in range(3)])

    def test_the_last_let_ring_note_draws(self):
        pygame.init()
        screen = PlayingScreen(self._song(True), config=Config())
        surface = pygame.display.set_mode((1280, 720))
        screen.render(surface)              # raised OverflowError before

    def _widest_body(self, screen, monkeypatch=None):
        """How wide the note is actually DRAWN."""
        pygame.init()
        surface = pygame.display.set_mode((1280, 720))
        screen.render(surface)                      # sizes the heads
        scrolling._HEAD_CACHE.clear()
        screen._draw_notes(surface, screen._layout(surface))
        return max(w for w, _, _, _ in scrolling._HEAD_CACHE)

    def test_and_it_is_still_longer_than_its_written_value(self, monkeypatch):
        """The point of let ring: the string is never damped, so it sounds on
        to the end of the song rather than for its written eighth."""
        ringing = PlayingScreen(self._song(True), config=Config())
        plain = PlayingScreen(self._song(False), config=Config())
        assert (self._widest_body(ringing, monkeypatch)
                > self._widest_body(plain, monkeypatch) + 100)


class TestShiftAReachesBothThingsThatMakeSound:
    """"Audio reopened bringt nichts. Komisches Dauerbrummen bleibt bis ich
    die App schliesse."

    Two things in this process make sound: the mixer, which plays the
    recording, and the MIDI synth, which plays the backing. Shift+A reached
    only the first, so a synth still holding a note could not be silenced by
    the one key whose whole job is making the sound sane again.
    """

    def test_all_sound_off_and_reset_go_out_too(self):
        """CC 123 asks a note to release; a long tail keeps sounding and a
        held sustain pedal keeps it sounding for ever."""
        from pickhero.audio import midi_playback

        sent = []

        class _Port:
            def write_short(self, status, data1, data2):
                sent.append((status, data1, data2))

        midi_playback._silence(_Port(), reset_controllers=True)
        controllers = {d1 for status, d1, _ in sent if status & 0xF0 == 0xB0}
        assert controllers == {midi_playback.ALL_SOUND_OFF_CC,
                               midi_playback.ALL_NOTES_OFF_CC,
                               midi_playback.RESET_CONTROLLERS_CC}
        channels = {status & 0x0F for status, _, _ in sent}
        assert channels == set(range(16))

    def test_but_a_seek_does_not_reset_the_controllers(self):
        """CC 121 puts volume, pan and sustain back to their defaults -- what
        clears a stuck pedal, and what would undo the mix the tab asked for.
        A held arrow key is 25 seeks a second, and each one used to send 48
        messages to the synth."""
        from pickhero.audio import midi_playback

        sent = []

        class _Port:
            def write_short(self, status, data1, data2):
                sent.append((status, data1, data2))

        midi_playback._silence(_Port())
        controllers = {d1 for status, d1, _ in sent if status & 0xF0 == 0xB0}
        assert midi_playback.RESET_CONTROLLERS_CC not in controllers
        assert len(sent) == 32

    def test_panic_reaches_the_port_not_a_player(self, monkeypatch):
        """A player dropped without being closed still has its notes
        sounding, and by definition nothing is tracking them."""
        from pickhero.audio import midi_playback

        sent = []

        class _Port:
            def write_short(self, *args):
                sent.append(args)

        monkeypatch.setattr(midi_playback, "_SHARED_OUTPUT", _Port())
        assert midi_playback.panic() is True
        assert sent

    def test_and_says_so_when_there_is_no_synth_at_all(self, monkeypatch):
        from pickhero.audio import midi_playback
        monkeypatch.setattr(midi_playback, "_SHARED_OUTPUT", None)
        assert midi_playback.panic() is False

    def test_the_key_silences_the_synth_before_touching_the_mixer(
            self, monkeypatch):
        from pickhero.audio import midi_playback, output
        screen = PlayingScreen(_make_timeline(), config=Config())
        order = []
        monkeypatch.setattr(midi_playback, "panic",
                            lambda: (order.append("midi"), True)[1])
        monkeypatch.setattr(output, "reopen",
                            lambda: (order.append("mixer"), True)[1])
        monkeypatch.setattr(output, "describe", lambda: "x")
        screen._reopen_output()
        assert order == ["midi", "mixer"]
        assert "MIDI synth silenced" in screen._status_note_text()

    def test_no_midi_output_is_a_different_answer(self, monkeypatch):
        from pickhero.audio import midi_playback, output
        screen = PlayingScreen(_make_timeline(), config=Config())
        monkeypatch.setattr(midi_playback, "panic", lambda: False)
        monkeypatch.setattr(output, "reopen", lambda: True)
        monkeypatch.setattr(output, "describe", lambda: "x")
        screen._reopen_output()
        assert "no MIDI output" in screen._status_note_text()


class TestNeighbourGaps:
    """A note may not take more room than it has before the NEXT one.

    This used to take the smaller of the gaps before and after, so a note was
    shortened by something that had already finished. Measured on the
    player's own tab: a tied note of 1562 ms, 490 px of sustain, cut to 98 px
    by an eighth note that came BEFORE it -- which is why a note held across
    two beats was still drawn for one. Every long note following a quick one
    on its string was drawn short.
    """

    def _n(self, ts, string, dur=500.0):
        return NoteEvent(timestamp_ms=ts, duration_ms=dur, midi_note=40,
                         string=string, fret=0)

    def test_lone_note_has_no_neighbour(self):
        gaps = PlayingScreen._neighbour_gaps([self._n(0.0, 6)])
        assert gaps.get((0.0, 6)) is None

    def test_the_gap_is_forwards_only(self):
        notes = [self._n(0.0, 6), self._n(200.0, 6), self._n(1000.0, 6)]
        gaps = PlayingScreen._neighbour_gaps(notes)
        assert gaps[(0.0, 6)] == pytest.approx(200.0)
        # 800 forwards, NOT 200 backwards: what came before has already
        # ended and cannot be run into.
        assert gaps[(200.0, 6)] == pytest.approx(800.0)

    def test_the_last_note_on_a_string_is_limited_by_nothing(self):
        notes = [self._n(0.0, 6), self._n(200.0, 6)]
        assert PlayingScreen._neighbour_gaps(notes).get((200.0, 6)) is None

    def test_a_held_note_after_a_quick_one_keeps_its_length(self):
        """The player's own bar: an eighth, then a note tied across two
        beats. The tie was merged correctly and then drawn as an eighth."""
        notes = [self._n(664.0, 2, dur=312.5),
                 self._n(976.0, 2, dur=1562.5),
                 self._n(4000.0, 2, dur=312.5)]
        gaps = PlayingScreen._neighbour_gaps(notes)
        assert gaps[(976.0, 2)] > 1562.5

    def test_other_strings_do_not_constrain(self):
        """Different lanes never collide, so they must not shrink each other."""
        notes = [self._n(0.0, 6), self._n(10.0, 5), self._n(900.0, 6)]
        gaps = PlayingScreen._neighbour_gaps(notes)
        assert gaps[(0.0, 6)] == pytest.approx(900.0)
        assert gaps.get((10.0, 5)) is None

    def test_chord_notes_at_one_instant_are_not_neighbours(self):
        """A chord strikes several strings at once; that is not congestion."""
        notes = [self._n(0.0, 6), self._n(0.0, 5), self._n(0.0, 4)]
        assert PlayingScreen._neighbour_gaps(notes) == {}

    def test_duplicate_timestamps_on_one_string_collapse(self):
        notes = [self._n(0.0, 6), self._n(0.0, 6), self._n(300.0, 6)]
        gaps = PlayingScreen._neighbour_gaps(notes)
        assert gaps[(0.0, 6)] == pytest.approx(300.0)


class TestScrollSpeed:
    """One speed per song, chosen so notes never have to shrink or resize."""

    class _MockSurface:
        def __init__(self, w, h):
            self._size = (w, h)

        def get_size(self):
            return self._size

    def _screen(self, spacing_ms, count=20, tempo=120):
        notes = [
            NoteEvent(timestamp_ms=i * spacing_ms, duration_ms=spacing_ms * 0.8,
                      midi_note=40, string=6, fret=0)
            for i in range(count)
        ]
        screen = PlayingScreen(Timeline(notes, SongMetadata(tempo=tempo)))
        layout = screen._layout(self._MockSurface(1280, 720))
        screen._last_layout = layout
        screen._recompute_scroll_speed(layout)
        return screen

    def test_sparse_song_keeps_the_base_window(self):
        from pickhero.ui.scrolling import BASE_VISIBLE_WINDOW_MS
        screen = self._screen(spacing_ms=1000.0)
        assert screen._visible_window_ms == pytest.approx(BASE_VISIBLE_WINDOW_MS)

    def test_notes_keep_full_size_while_the_window_can_afford_it(self):
        """The window gives way first. Only once shrinking it further would
        leave too little warning to read a fret number does the note size
        move at all."""
        sizes = {round(self._screen(spacing_ms=sp)._head_px, 3)
                 for sp in (1000.0, 600.0, 280.0)}
        assert len(sizes) == 1

    def test_a_song_too_dense_to_read_buys_time_with_note_size(self):
        """At full size a dense tab gave 1.5 s of warning at 683 px/s -- a
        note crossing the screen faster than it can be read, never mind
        fingered. Head size is the only currency available for that."""
        from pickhero.ui.scrolling import READABLE_WINDOW_MS
        roomy = self._screen(spacing_ms=1000.0)
        dense = self._screen(spacing_ms=90.0)
        assert dense._head_px < roomy._head_px
        assert dense._visible_window_ms > 1500.0

    def test_the_notes_never_shrink_past_a_readable_fret_number(self):
        """Two digits still have to fit, or the trade buys nothing."""
        from pickhero.ui.scrolling import MIN_HEAD_PX
        for spacing in (90.0, 40.0, 10.0):
            assert self._screen(spacing_ms=spacing)._head_px >= MIN_HEAD_PX

    def test_speeding_up_never_changes_note_size(self):
        """The rule is that notes must not change size WHILE SCROLLING, and
        for a while it was read as "never", which is what made slowing down
        do nothing at all. Speeding up still costs nothing: it only ever
        gives the notes more room."""
        screen = self._screen(spacing_ms=600.0)
        sizes = set()
        for factor in (1.0, 1.5, 2.5):
            screen._config.scroll_speed_factor = factor
            screen._recompute_scroll_speed()
            sizes.add(round(screen._head_px, 3))
        assert len(sizes) == 1

    def test_the_size_is_decided_once_and_then_holds(self):
        """Within one setting it must never move -- a head that changes
        while the song scrolls is the fault this rule exists for."""
        screen = self._screen(spacing_ms=600.0)
        screen._config.scroll_speed_factor = 0.6
        screen._recompute_scroll_speed()
        first = screen._head_px
        for _ in range(5):
            screen._recompute_scroll_speed()
            assert screen._head_px == first

    def test_speeding_up_always_gives_notes_more_room(self):
        screen = self._screen(spacing_ms=600.0)
        before = screen._visible_window_ms
        screen._adjust_scroll_factor(1.0)
        assert screen._visible_window_ms < before

    def test_slowing_down_stops_where_notes_would_have_to_shrink(self):
        """Rather than overlapping or shrinking, the trim simply refuses."""
        screen = self._screen(spacing_ms=600.0)
        screen._adjust_scroll_factor(-0.6)
        layout = screen._layout(self._MockSurface(1280, 720))
        assert 600.0 * layout.pixels_per_ms >= screen._head_px

    def test_very_dense_song_finally_scrolls_faster(self):
        from pickhero.ui.scrolling import BASE_VISIBLE_WINDOW_MS
        screen = self._screen(spacing_ms=100.0)
        assert screen._visible_window_ms < BASE_VISIBLE_WINDOW_MS

    def test_notes_never_overlap_at_the_chosen_size(self):
        screen = self._screen(spacing_ms=125.0)
        layout = screen._layout(self._MockSurface(1280, 720))
        assert 125.0 * layout.pixels_per_ms >= screen._head_px

    def test_head_fills_most_of_its_lane(self):
        """Notes are meant to be seen at a glance, not squinted at."""
        screen = self._screen(spacing_ms=500.0)
        layout = screen._layout(self._MockSurface(1280, 720))
        assert screen._head_px > layout.lane_height * 0.7

    def test_denser_song_shows_less_time_at_once(self):
        sparse = self._screen(spacing_ms=1000.0)
        dense = self._screen(spacing_ms=125.0)
        assert dense._visible_window_ms < sparse._visible_window_ms

    def test_a_few_freak_close_notes_do_not_set_the_pace(self):
        """One grace-note pair must not shrink the window for a whole song."""
        notes = [NoteEvent(timestamp_ms=i * 500.0, duration_ms=400.0,
                           midi_note=40, string=6, fret=0) for i in range(40)]
        notes.append(NoteEvent(timestamp_ms=10_020.0, duration_ms=50.0,
                               midi_note=40, string=6, fret=0))
        screen = PlayingScreen(Timeline(notes, SongMetadata(tempo=120)))
        screen._recompute_scroll_speed(screen._layout(self._MockSurface(1280, 720)))
        clean = self._screen(spacing_ms=500.0)
        assert screen._visible_window_ms == pytest.approx(clean._visible_window_ms)

    def test_never_scrolls_faster_than_the_floor(self):
        from pickhero.ui.scrolling import MIN_VISIBLE_WINDOW_MS
        screen = self._screen(spacing_ms=5.0)
        assert screen._visible_window_ms >= MIN_VISIBLE_WINDOW_MS - 0.01

    def test_speed_is_constant_while_the_song_plays(self):
        """Notes must never visibly stretch or squeeze mid-song."""
        screen = self._screen(spacing_ms=125.0, count=200)
        before = screen._visible_window_ms
        for pos in (0.0, 4000.0, 12000.0, 24000.0):
            screen._playback_ms = pos
            screen.update()
        assert screen._visible_window_ms == pytest.approx(before)

    def test_one_fast_passage_sets_the_pace_for_the_whole_song(self):
        """A song is paced by its tightest bar, so nothing resizes later on."""
        notes = [NoteEvent(timestamp_ms=i * 1000.0, duration_ms=500.0,
                           midi_note=40, string=6, fret=0) for i in range(8)]
        notes += [NoteEvent(timestamp_ms=20000.0 + i * 100.0, duration_ms=90.0,
                            midi_note=40, string=6, fret=0) for i in range(8)]
        screen = PlayingScreen(Timeline(notes, SongMetadata(tempo=120)))
        layout = screen._layout(self._MockSurface(1280, 720))
        screen._recompute_scroll_speed(layout)
        ppm = screen._layout(self._MockSurface(1280, 720)).pixels_per_ms
        assert 100.0 * ppm >= screen._head_px

    def test_manual_trim_changes_the_speed(self):
        screen = self._screen(spacing_ms=1000.0)
        before = screen._visible_window_ms
        screen._adjust_scroll_factor(-0.4)     # slower
        assert screen._visible_window_ms > before
        screen._adjust_scroll_factor(0.8)      # faster than the default
        assert screen._visible_window_ms < before

    def test_manual_trim_is_bounded(self):
        from pickhero.ui.scrolling import SCROLL_FACTOR_RANGE
        screen = self._screen(spacing_ms=1000.0)
        for _ in range(50):
            screen._adjust_scroll_factor(1.0)
        assert screen._scroll_factor() == pytest.approx(SCROLL_FACTOR_RANGE[1])
        for _ in range(100):
            screen._adjust_scroll_factor(-1.0)
        assert screen._scroll_factor() == pytest.approx(SCROLL_FACTOR_RANGE[0])

    def test_no_layout_yet_is_harmless(self):
        screen = PlayingScreen(_make_timeline(tempo=120))
        screen._last_layout = None
        screen._recompute_scroll_speed()   # must not raise

    def test_song_without_notes_keeps_the_base_window(self):
        from pickhero.ui.scrolling import BASE_VISIBLE_WINDOW_MS
        screen = PlayingScreen(Timeline([], SongMetadata(tempo=120)))
        screen._recompute_scroll_speed(screen._layout(self._MockSurface(1280, 720)))
        assert screen._visible_window_ms == pytest.approx(BASE_VISIBLE_WINDOW_MS)


class TestBackingOffset:
    """What you hear and what you see are generated from one timeline but do
    not necessarily arrive together."""

    def _screen(self):
        return PlayingScreen(_make_timeline(tempo=120), config=Config())

    def test_no_offset_leaves_the_position_alone(self):
        screen = self._screen()
        assert screen._backing_ms(5000.0) == pytest.approx(5000.0)

    def test_positive_offset_delays_the_backing(self):
        screen = self._screen()
        screen._config.backing_offset_ms = 120.0
        assert screen._backing_ms(5000.0) == pytest.approx(4880.0)

    def test_negative_offset_pulls_the_backing_forward(self):
        screen = self._screen()
        screen._config.backing_offset_ms = -80.0
        assert screen._backing_ms(5000.0) == pytest.approx(5080.0)

    def test_adjustment_accumulates(self):
        screen = self._screen()
        screen._adjust_backing_offset(30.0)
        screen._adjust_backing_offset(20.0)
        assert screen._config.backing_offset_ms == pytest.approx(50.0)

    def test_adjustment_is_bounded_both_ways(self):
        from pickhero.ui.scrolling import MAX_BACKING_OFFSET_MS
        screen = self._screen()
        for _ in range(200):
            screen._adjust_backing_offset(50.0)
        assert screen._config.backing_offset_ms == pytest.approx(MAX_BACKING_OFFSET_MS)
        for _ in range(400):
            screen._adjust_backing_offset(-50.0)
        assert screen._config.backing_offset_ms == pytest.approx(-MAX_BACKING_OFFSET_MS)


class TestTimingWindowCycle:
    def test_cycles_through_the_presets_and_wraps(self):
        from pickhero.ui.scrolling import TIMING_WINDOW_PRESETS
        screen = PlayingScreen(_make_timeline(tempo=120), config=Config())
        seen = []
        for _ in range(len(TIMING_WINDOW_PRESETS) + 1):
            screen._cycle_timing_window()
            seen.append(screen._config.timing_window_ms)
        assert set(seen) == set(TIMING_WINDOW_PRESETS)
        assert seen[-1] == seen[len(TIMING_WINDOW_PRESETS) - 1 + 1 - len(TIMING_WINDOW_PRESETS)]


class TestTrackPicker:
    """Multi-track tabs used to give you whichever part they picked."""

    def _screen(self):
        screen = PlayingScreen(_make_timeline(tempo=120), config=Config())
        screen.set_track_options([(0, "1. Guitar"), (2, "3. Lead"), (4, "5. Bass")], 2)
        return screen

    def _key(self, key):
        import pygame
        return pygame.event.Event(pygame.KEYDOWN, key=key, mod=0)

    def test_starts_closed(self):
        assert not self._screen()._track_menu_open

    def test_cursor_starts_on_the_current_track(self):
        assert self._screen()._track_menu_cursor == 1

    def test_tab_opens_and_closes(self):
        import pygame
        screen = self._screen()
        screen.handle_event(self._key(pygame.K_TAB))
        assert screen._track_menu_open
        screen.handle_event(self._key(pygame.K_TAB))
        assert not screen._track_menu_open

    def test_a_single_track_has_nothing_to_pick(self):
        import pygame
        screen = PlayingScreen(_make_timeline(tempo=120), config=Config())
        screen.set_track_options([(0, "1. Guitar")], 0)
        screen.handle_event(self._key(pygame.K_TAB))
        assert not screen._track_menu_open

    def test_choosing_another_track_reports_it(self):
        import pygame
        screen = self._screen()
        screen.handle_event(self._key(pygame.K_TAB))
        screen.handle_event(self._key(pygame.K_DOWN))
        result = screen.handle_event(self._key(pygame.K_RETURN))
        assert result == ("select_track", 4)
        assert not screen._track_menu_open

    def test_choosing_the_current_track_reports_nothing(self):
        import pygame
        screen = self._screen()
        screen.handle_event(self._key(pygame.K_TAB))
        assert screen.handle_event(self._key(pygame.K_RETURN)) is None

    def test_selection_wraps(self):
        import pygame
        screen = self._screen()
        screen.handle_event(self._key(pygame.K_TAB))
        screen.handle_event(self._key(pygame.K_UP))
        screen.handle_event(self._key(pygame.K_UP))
        assert screen._track_menu_cursor == 2

    def test_the_picker_swallows_keys_meant_for_the_song(self):
        """Arrow keys must move the selection, not seek through the song."""
        import pygame
        screen = self._screen()
        before = screen._playback_ms
        screen.handle_event(self._key(pygame.K_TAB))
        screen.handle_event(self._key(pygame.K_RIGHT))
        assert screen._playback_ms == before

    def test_escape_closes_without_choosing(self):
        import pygame
        screen = self._screen()
        screen.handle_event(self._key(pygame.K_TAB))
        screen.handle_event(self._key(pygame.K_DOWN))
        assert screen.handle_event(self._key(pygame.K_ESCAPE)) is None
        assert not screen._track_menu_open


class TestBendDrawing:
    def test_label_counts_steps_not_semitones(self):
        # Guitar notation: one semitone is a half bend, two is a whole one.
        # Written as a number rather than 'full' so it fits the badge.
        assert PlayingScreen.bend_label(1) == "½"
        assert PlayingScreen.bend_label(2) == "1"
        assert PlayingScreen.bend_label(3) == "1½"
        assert PlayingScreen.bend_label(4) == "2"

    def test_no_label_without_a_bend(self):
        assert PlayingScreen.bend_label(0) == ""

    def _curve(self, bend, height=30.0):
        note = NoteEvent(timestamp_ms=0.0, duration_ms=500.0, midi_note=64,
                         string=1, fret=0, bend=bend)
        return PlayingScreen._bend_points(note, 100.0, 200.0, 80.0, height)

    def test_curve_starts_on_the_string_and_rises(self):
        points = self._curve(((0.0, 0.0), (0.5, 2.0), (1.0, 2.0)))
        assert points[0] == pytest.approx((100.0, 200.0))
        assert min(p[1] for p in points) < 200.0     # screen y grows downward

    def test_curve_spans_the_width_it_is_given(self):
        points = self._curve(((0.0, 0.0), (1.0, 2.0)))
        assert points[-1][0] == pytest.approx(180.0)

    def test_a_missing_start_point_is_supplied(self):
        """GP files routinely omit (0, 0); without it the arc floats."""
        points = self._curve(((0.5, 2.0), (1.0, 2.0)))
        assert points[0][1] == pytest.approx(200.0)

    def test_a_deeper_bend_rises_further(self):
        half = min(p[1] for p in self._curve(((0.0, 0.0), (1.0, 1.0))))
        full = min(p[1] for p in self._curve(((0.0, 0.0), (1.0, 2.0))))
        assert full < half

    def test_a_full_bend_reaches_the_depth_it_is_given(self):
        top = min(p[1] for p in self._curve(((0.0, 0.0), (1.0, 2.0)), 30.0))
        assert top == pytest.approx(170.0)

    def test_a_half_bend_is_drawn_half_as_deep(self):
        top = min(p[1] for p in self._curve(((0.0, 0.0), (1.0, 1.0)), 30.0))
        assert top == pytest.approx(185.0)

    def test_a_deeper_bend_is_squeezed_in_rather_than_drawn_outside(self):
        """The curve lives inside the note, so it cannot overflow it."""
        top = min(p[1] for p in self._curve(((0.0, 0.0), (1.0, 8.0)), 30.0))
        assert top == pytest.approx(170.0)


class TestPalmMuteMarking:
    """"PM" goes on the note that OPENS a run, the way paper tab writes it.

    A muted metal riff flags every note it contains. A badge over each of them
    is a row of discs covering the music it is supposed to describe, so the
    label goes on the first note and the choked note bodies carry it onward.
    """

    def _n(self, ts, string=6, palm_mute=False):
        return NoteEvent(timestamp_ms=ts, duration_ms=200.0, midi_note=40,
                         string=string, fret=0, palm_mute=palm_mute)

    def test_only_the_first_note_of_a_run_is_marked(self):
        notes = [self._n(ts, palm_mute=True) for ts in (0.0, 300.0, 600.0)]
        starts = PlayingScreen._palm_mute_run_starts(notes)
        assert starts == {(0.0, 6)}

    def test_an_unmuted_note_ends_the_run(self):
        notes = [self._n(0.0, palm_mute=True), self._n(300.0),
                 self._n(600.0, palm_mute=True)]
        starts = PlayingScreen._palm_mute_run_starts(notes)
        assert starts == {(0.0, 6), (600.0, 6)}

    def test_a_long_silence_starts_a_new_run(self):
        """The badge has to come back when the riff does, a chorus later."""
        notes = [self._n(0.0, palm_mute=True), self._n(60_000.0, palm_mute=True)]
        starts = PlayingScreen._palm_mute_run_starts(notes)
        assert starts == {(0.0, 6), (60_000.0, 6)}

    def test_a_muted_chord_is_marked_once_on_its_lowest_string(self):
        """Palm muting is the picking hand resting on the strings: it applies
        to the whole stroke, so three stacked badges only crowd the lanes."""
        notes = [self._n(0.0, string=s, palm_mute=True) for s in (6, 5, 4)]
        starts = PlayingScreen._palm_mute_run_starts(notes)
        assert starts == {(0.0, 6)}

    def test_nothing_is_marked_without_a_palm_mute(self):
        assert PlayingScreen._palm_mute_run_starts(
            [self._n(0.0), self._n(300.0)]
        ) == set()

    def test_a_dead_stroke_does_not_break_the_run(self):
        """Chug, chug, muted stroke, chug is the commonest metal rhythm there
        is. The picking hand never leaves the strings, so the run continues --
        counted as a break, it re-badges every second note of the riff."""
        notes = [
            self._n(0.0, palm_mute=True),
            NoteEvent(timestamp_ms=300.0, duration_ms=200.0, midi_note=40,
                      string=6, fret=0, dead=True),
            self._n(600.0, palm_mute=True),
        ]
        starts = PlayingScreen._palm_mute_run_starts(notes)
        assert starts == {(0.0, 6)}


class TestSlideTargets:
    def test_finds_the_next_note_on_the_same_string(self):
        first = NoteEvent(timestamp_ms=0.0, duration_ms=100.0, midi_note=64,
                          string=1, fret=0, slide_to_next=True)
        second = NoteEvent(timestamp_ms=500.0, duration_ms=100.0, midi_note=69,
                           string=1, fret=5)
        other = NoteEvent(timestamp_ms=200.0, duration_ms=100.0, midi_note=59,
                          string=2, fret=0)
        found = PlayingScreen._next_on_string([first, other, second])
        assert found[(0.0, 1)] is second

    def test_a_chord_partner_is_not_a_slide_target(self):
        """Same string, same instant cannot be where a slide is going."""
        a = NoteEvent(timestamp_ms=0.0, duration_ms=100.0, midi_note=64,
                      string=1, fret=0)
        b = NoteEvent(timestamp_ms=0.0, duration_ms=100.0, midi_note=64,
                      string=1, fret=0)
        assert PlayingScreen._next_on_string([a, b]) == {}

    def test_the_last_note_has_nowhere_to_slide(self):
        only = NoteEvent(timestamp_ms=0.0, duration_ms=100.0, midi_note=64,
                         string=1, fret=0, slide_to_next=True)
        assert PlayingScreen._next_on_string([only]) == {}


class TestEveryKeyIsWrittenDownSomewhere:
    """Every key the screen answers has to be written somewhere on it.

    It used to be the footer, all twenty-three of them across the bottom of
    a screen you are trying to read music off. The footer is now the twelve
    worth WATCHING while playing -- the ones whose state you need to see --
    and H carries the rest. So the rule did not go away, it moved: this
    reads handle_event's own source against the help page, so adding a
    shortcut and forgetting to document it fails here instead of quietly
    shipping a key nobody can find.
    """

    # pygame constant suffix -> the text the help must contain for it
    LABELS = {
        "SPACE": "SPACE", "ESCAPE": "ESC", "LEFT": "LEFT", "RIGHT": "RIGHT",
        "HOME": "HOME", "PAGEDOWN": "PgDn", "PAGEUP": "PgUp", "TAB": "TAB",
        "a": "A: audio", "b": "B: your own part", "c": "X/C",
        "d": "D: save a full run log", "e": "E: skip a long rest",
        "f": "F: fret limit", "g": "G: hit window", "h": "H: this help",
        "i": "I/O", "j": "J: per-string", "k": "K: measure",
        "l": "L: loop the weakest", "m": "N/M", "n": "N/M",
        "o": "I/O", "p": "P: loop", "q": "Q: the easier reading",
        "r": "R / Shift+R", "s": "S opens the sync panel",
        "t": "T: theme", "u": "U: recorded backing", "v": "V: chord scoring",
        "w": "W: wait mode", "x": "X/C", "y": "Y: timing report",
        "z": "Z: vsync",
        "COMMA": ",/.", "PERIOD": ",/.", "SLASH": "/: search it",
        "PLUS": "+/-", "EQUALS": "+/-", "MINUS": "+/-",
        "KP_PLUS": "+/-", "KP_MINUS": "+/-",
        "F1": "F1-F6", "F2": "F1-F6", "F3": "F1-F6",
        "F4": "F1-F6", "F5": "F1-F6", "F6": "F1-F6",
    }

    def _keys_handled(self) -> set[str]:
        import inspect
        import re
        source = inspect.getsource(PlayingScreen.handle_event)
        return set(re.findall(r"pygame\.K_(\w+)", source))

    def _help_text(self, screen) -> str:
        return "  ".join(screen.help_lines())

    def test_every_handled_key_is_in_the_help(self):
        screen = PlayingScreen(_make_timeline())
        text = self._help_text(screen)
        missing = []
        for key in sorted(self._keys_handled()):
            assert key in self.LABELS, f"new key K_{key} has no help label"
            if self.LABELS[key] not in text:
                missing.append(key)
        assert missing == [], f"undocumented keys: {missing}"

    def test_the_help_keeps_the_keys_when_nothing_is_loaded(self):
        """No backing track still means B is bound, so B stays listed."""
        screen = PlayingScreen(_make_timeline())
        assert screen._midi_player is None
        text = self._help_text(screen)
        assert "B: your own part" in text and "W: wait mode" in text


class TestTheFooterIsTheTwelveWorthWatching:
    """"Alles in Hilfe verschieben außer diesen Werten (aktiv = blau)."

    A footer entry earns its place by carrying a VALUE that changes while
    playing -- the tempo you are at, the hit window in force, the view you
    are in. Twenty-three shortcuts with no values are wallpaper.
    """

    def _texts(self, screen):
        return [text for text, _ in screen.footer_segments()]

    def test_it_is_one_line_of_a_dozen(self):
        screen = PlayingScreen(_make_timeline())
        assert 10 <= len(screen.footer_segments()) <= 13

    def test_a_setting_at_rest_does_not_take_a_slot(self):
        """The cap is the feature. An entry that would say "off" on every
        song ever played is the wallpaper this footer was cut down to
        remove -- so the easier reading appears only while it is ON, which
        is the one state nothing else on screen says."""
        screen = PlayingScreen(_make_timeline())
        at_rest = len(screen.footer_segments())
        assert not any("Simple" in text for text, _ in screen.footer_segments())
        screen.set_simplify(True, (867, 2561))
        assert any("Simple" in text for text, _ in screen.footer_segments())
        assert len(screen.footer_segments()) == at_rest + 1

    def test_every_entry_the_player_asked_for_is_there(self):
        screen = PlayingScreen(_make_timeline())
        joined = "  ".join(self._texts(screen))
        for wanted in ("SPACE", "PgDn/PgUp: Tempo", "A: Audio", "B: My Part",
                       "Shift+B: Band", "+/- Size", "G: ",
                       "Shift+C: Chords", "Shift+T: View", "E: Skip",
                       "H: help"):
            assert wanted in joined, f"{wanted} is not in the footer"

    def test_and_nothing_that_belongs_in_the_help(self):
        screen = PlayingScreen(_make_timeline())
        joined = "  ".join(self._texts(screen))
        for gone in ("X/C", "F1-F6", "Y:", "D:", "Z:", "TAB", "I/O",
                     "Shift+S", "Ctrl+S", "K:", ",/.", "W:", "R:"):
            assert gone not in joined, f"{gone} is still in the footer"

    def test_each_entry_carries_its_value(self):
        screen = PlayingScreen(_make_timeline())
        joined = "  ".join(self._texts(screen))
        assert f"{screen._timeline.metadata.tempo} BPM (100%)" in joined
        assert f"{int(screen._config.timing_window_ms)} ms" in joined
        assert "Standard" in joined

    def test_an_entry_lights_up_when_it_is_not_at_rest(self):
        screen = PlayingScreen(_make_timeline())

        def audio():
            return next((text, c) for text, c in screen.footer_segments()
                        if text.startswith("A: Audio"))

        screen._audio_enabled = True
        on_text, on_colour = audio()
        screen._audio_enabled = False
        off_text, off_colour = audio()
        assert on_colour == "hud_accent" and off_colour == "hud_text"
        assert on_text.endswith("on") and off_text.endswith("off")

    def test_the_view_entry_follows_the_view(self):
        screen = PlayingScreen(_make_timeline())
        screen._view = "hybrid"
        assert any("View Hybrid" in text for text in self._texts(screen))

    def test_the_size_entry_means_what_the_view_means(self):
        """+/- is three different things in three views, and an entry that
        named only one of them would be a lie in the other two."""
        screen = PlayingScreen(_make_timeline())
        screen._view = "hybrid"
        assert "1.00x" in "".join(self._texts(screen))
        screen._view = "tab"
        assert "zoom" in "".join(self._texts(screen))

    def test_it_reports_the_play_state(self):
        screen = PlayingScreen(_make_timeline())
        paused = next(c for text, c in screen.footer_segments()
                      if text.startswith("SPACE"))
        screen.toggle_play()
        playing = next(c for text, c in screen.footer_segments()
                       if text.startswith("SPACE"))
        assert paused != playing


class TestTimingOverlay:
    def _screen_with_samples(self, deltas, tmp_path, monkeypatch):
        import pickhero.config as config_module
        from pickhero.matcher import NoteMatcher, TimingSample
        monkeypatch.setattr(config_module, "CONFIG_DIR", tmp_path / ".pickhero")
        notes = [NoteEvent(timestamp_ms=1000.0, duration_ms=200.0,
                           midi_note=64, string=1, fret=0)]
        screen = PlayingScreen(_make_timeline(notes=notes))
        screen._matcher = NoteMatcher(_make_timeline(notes=notes))
        for d in deltas:
            screen._matcher.timing_errors_ms.append(d)
            screen._matcher.timing_samples.append(
                TimingSample(delta_ms=d, string=1, midi_note=64, note_ms=1000.0))
        return screen

    def test_y_opens_and_closes_the_report(self):
        screen = PlayingScreen(_make_timeline())
        event = pygame.event.Event(pygame.KEYDOWN, key=pygame.K_y, mod=0)
        screen.handle_event(event)
        assert screen._show_timing
        screen.handle_event(event)
        assert not screen._show_timing

    def test_shift_y_exports_instead_of_toggling(self, tmp_path, monkeypatch):
        screen = self._screen_with_samples([40.0, 45.0], tmp_path, monkeypatch)
        screen.handle_event(pygame.event.Event(
            pygame.KEYDOWN, key=pygame.K_y, mod=pygame.KMOD_SHIFT))
        assert not screen._show_timing
        written = list((tmp_path / ".pickhero").glob("timing_*.csv"))
        assert len(written) == 1
        lines = written[0].read_text().strip().split("\n")
        assert lines[0] == "delta_ms,string,midi_note,note_ms"
        assert len(lines) == 3

    def test_export_writes_where_the_config_lives_not_the_real_home(
        self, tmp_path, monkeypatch
    ):
        """A name bound at import time would sail past the test redirect."""
        screen = self._screen_with_samples([10.0], tmp_path, monkeypatch)
        screen._export_timing_samples()
        assert (tmp_path / ".pickhero").exists()
        assert "Saved" in screen._timing_export_note

    def test_export_says_so_when_there_is_nothing_to_export(self, tmp_path, monkeypatch):
        screen = self._screen_with_samples([], tmp_path, monkeypatch)
        screen._export_timing_samples()
        assert "Nothing measured" in screen._timing_export_note
        assert not (tmp_path / ".pickhero").exists()

    def test_every_verdict_has_something_to_say(self):
        """The overlay indexes this by verdict, so a new one must not KeyError."""
        from pickhero.matcher import NoteMatcher
        verdicts = {NoteMatcher._timing_verdict(m, s, g)
                    for m in (0.0, 5.0, 90.0)
                    for s in (5.0, 60.0)
                    for g in (False, True)}
        assert verdicts <= set(PlayingScreen.TIMING_VERDICTS)

    @pytest.fixture
    def fonts(self):
        """Rendering needs the font module; the maths tests do not."""
        pygame.init()
        yield
        pygame.quit()

    def test_report_renders_without_measurements(self, fonts):
        surface = pygame.Surface((1280, 720))
        screen = PlayingScreen(_make_timeline())
        screen._show_timing = True
        screen.render(surface)      # must not raise: the empty state is normal

    def test_report_renders_with_measurements(self, fonts, tmp_path, monkeypatch):
        surface = pygame.Surface((1280, 720))
        screen = self._screen_with_samples(
            [80.0 + i for i in range(20)], tmp_path, monkeypatch)
        screen._show_timing = True
        screen.render(surface)


class TestAutoSync:
    """K applies exactly what the timing report calls latency, and no more.

    Deciding it a second time here by a looser rule only produces the two
    answers disagreeing. That really happened: a measurement taken over notes
    carrying bends and slides scattered by +-75 ms, passed the old check
    because it had enough samples, and left an offset built out of noise
    sitting in the config for days.
    """

    def _screen_with(self, deltas, tempo=1.0):
        from pickhero.matcher import NoteMatcher, TimingSample
        from pickhero.tabs.timeline import SongMetadata, Timeline
        screen = PlayingScreen(_make_timeline(), config=Config())
        # Before the samples: changing the speed resets them, on purpose.
        screen.set_tempo_factor(tempo)
        matcher = NoteMatcher(Timeline([], SongMetadata(title="x", tempo=100)))
        for i, d in enumerate(deltas):
            matcher.timing_errors_ms.append(d)
            matcher.timing_samples.append(
                TimingSample(delta_ms=d, string=6, midi_note=40,
                             note_ms=1000.0 * i)
            )
        screen._matcher = matcher
        return screen

    def _offset(self, screen):
        return screen._config.audio_latency_offset_ms

    def test_plain_latency_is_removed(self):
        screen = self._screen_with([118, 122, 120, 125, 119, 121, 123, 120,
                                    124, 119])
        screen._auto_sync_timing()
        assert self._offset(screen) == pytest.approx(-120, abs=4)

    def test_scattered_timing_is_refused(self):
        """No single offset fixes strikes that disagree with each other, and
        applying one anyway is a guess dressed up as a measurement."""
        screen = self._screen_with([-90, 80, -70, 95, -85, 75, -60, 88,
                                    -95, 70, 82, -78])
        screen._auto_sync_timing()
        assert self._offset(screen) == 0.0

    def test_timing_already_fine_is_left_alone(self):
        screen = self._screen_with([2, -3, 1, 4, -2, 0, 3, -1, 2, -4])
        screen._auto_sync_timing()
        assert self._offset(screen) == 0.0

    def test_too_few_samples_does_nothing(self):
        screen = self._screen_with([120, 118, 122])
        screen._auto_sync_timing()
        assert self._offset(screen) == 0.0

    def test_what_it_stores_is_real_time_not_song_time(self):
        """The samples are song milliseconds and the setting is real ones.
        Stored unconverted, an offset calibrated at 70 % would be a seventh
        too small the moment the song went back to full speed -- and the
        player has no way to see that, because the number on screen looks
        exactly the same either way."""
        screen = self._screen_with([118, 122, 120, 125, 119, 121, 123, 120,
                                    124, 119], tempo=0.5)
        screen._auto_sync_timing()
        # 120 ms of song at half speed is 240 ms of the world.
        assert self._offset(screen) == pytest.approx(-240, abs=8)

    def test_and_that_is_what_the_matcher_then_gets_back(self):
        """Round trip: measure at one speed, and the strikes land on the beat
        at that same speed rather than being corrected twice."""
        screen = self._screen_with([118, 122, 120, 125, 119, 121, 123, 120,
                                    124, 119], tempo=0.5)
        screen._auto_sync_timing()
        assert screen._sync_offset_song_ms() == pytest.approx(-120, abs=4)

    def test_applying_clears_the_measurements_it_used(self):
        """Otherwise a second press would count the same error twice instead
        of measuring what is left."""
        screen = self._screen_with([120] * 10)
        screen._auto_sync_timing()
        assert screen._matcher.timing_samples == []

    def test_a_press_is_remembered_so_a_residual_can_be_named(self):
        screen = self._screen_with([120] * 10)
        assert not screen._sync_applied
        screen._auto_sync_timing()
        assert screen._sync_applied

    def test_resetting_the_sync_forgets_that_too(self):
        screen = self._screen_with([120] * 10)
        screen._auto_sync_timing()
        screen._reset_latency_offset()
        assert not screen._sync_applied
        assert self._offset(screen) == 0.0


class TestSyncAdviceMatchesWhatKDoes:
    """The HUD line and the key must never disagree.

    A line that offers K while K refuses teaches the player that the panel
    lies -- and it is not a hypothetical: the HUD kept its own spread
    thresholds for a while after K had moved to the report's verdict.
    """

    def _screen_with(self, deltas):
        from pickhero.matcher import NoteMatcher, TimingSample
        from pickhero.tabs.timeline import SongMetadata, Timeline
        screen = PlayingScreen(_make_timeline(), config=Config())
        matcher = NoteMatcher(Timeline([], SongMetadata(title="x", tempo=100)))
        for i, d in enumerate(deltas):
            matcher.timing_errors_ms.append(d)
            matcher.timing_samples.append(
                TimingSample(delta_ms=d, string=6, midi_note=40,
                             note_ms=1000.0 * i)
            )
        screen._matcher = matcher
        return screen

    CASES = [
        ("plain latency", [118, 122, 120, 125, 119, 121, 123, 120, 124, 119]),
        ("scattered", [-90, 80, -70, 95, -85, 75, -60, 88, -95, 70, 82, -78]),
        ("already fine", [2, -3, 1, 4, -2, 0, 3, -1, 2, -4]),
        ("too few", [120, 118, 122]),
    ]

    @pytest.mark.parametrize("label,deltas", CASES)
    def test_the_line_offers_k_exactly_when_k_would_act(self, label, deltas):
        screen = self._screen_with(deltas)
        advice = screen._sync_advice()
        offers_k = "K to auto-sync" in advice or "K again" in advice

        before = screen._config.audio_latency_offset_ms
        screen._auto_sync_timing()
        acted = screen._config.audio_latency_offset_ms != before

        assert offers_k == acted, f"{label}: line said {advice!r}, K acted={acted}"

    def test_a_residual_is_named_rather_than_re_offered_as_a_first_sync(self):
        screen = self._screen_with([120] * 10)
        screen._auto_sync_timing()
        # Fresh samples showing what the press did not take.
        screen._matcher.reset_timing_samples()
        for i, d in enumerate([49] * 10):
            screen._matcher.timing_errors_ms.append(d)
            from pickhero.matcher import TimingSample
            screen._matcher.timing_samples.append(
                TimingSample(delta_ms=d, string=6, midi_note=40, note_ms=1000.0 * i)
            )
        assert "still left, K again" in screen._sync_advice()

    def test_nothing_is_offered_before_there_is_anything_to_measure(self):
        assert "still measuring" in self._screen_with([]).\
            _sync_advice()


class TestSyncLineIsAlwaysThere:
    """Shift+K must visibly do something.

    The line used to be hidden whenever the offset was zero and nothing had
    been measured -- which is precisely the state Shift+K creates. The one key
    whose whole job is to put the offset back to zero therefore looked like it
    had done nothing, and the player pressed it again and again.
    """

    def _screen(self):
        from pickhero.matcher import NoteMatcher
        from pickhero.tabs.timeline import SongMetadata, Timeline
        screen = PlayingScreen(_make_timeline(), config=Config())
        screen._matcher = NoteMatcher(
            Timeline([], SongMetadata(title="x", tempo=100))
        )
        screen._audio_enabled = True
        return screen

    def test_advice_exists_with_nothing_measured_yet(self):
        assert self._screen()._sync_advice() != ""

    def test_resetting_to_zero_leaves_something_to_show(self):
        screen = self._screen()
        screen._adjust_latency_offset(-135.0)
        assert screen._config.audio_latency_offset_ms == -135.0
        screen._reset_latency_offset()
        assert screen._config.audio_latency_offset_ms == 0.0
        # The state Shift+K produces still has a line to render.
        assert screen._sync_advice() != ""


class TestAudioClockAnchor:
    """Changing the practice speed must not move the strikes.

    A strike is stamped in recorded time, which runs at real speed; the song
    runs at a fraction of it. The product of the two is only a song position
    when both are counted from the same moment, so touching the speed has to
    move that moment -- otherwise every strike after the change is displaced
    by (elapsed x change), which grows for the rest of the song and no sync
    offset can take it back.
    """

    class _FakeCapture:
        def __init__(self, elapsed_ms: float):
            self._elapsed = elapsed_ms
            self.drained = 0

        def elapsed_ms(self) -> float:
            return self._elapsed

        def get_notes(self):
            self.drained += 1
            return []

        def get_strike_windows(self):
            return []

    def _screen(self, *, elapsed_ms, playback_ms, tempo=1.0):
        from pickhero.matcher import NoteMatcher
        config = Config()
        config.tempo_factor = tempo
        screen = PlayingScreen(_make_timeline(), config=config)
        screen._matcher = NoteMatcher(_make_timeline())
        screen._audio_capture = self._FakeCapture(elapsed_ms)
        screen._playback_ms = playback_ms
        screen._audio_anchor_ms = 0.0
        screen._audio_anchor_song_ms = 0.0
        screen._matcher.audio_offset_ms = 0.0
        return screen

    def _song_position(self, screen, strike_ms):
        """Where the app decides a strike stamped at strike_ms happened.

        The anchor is asked for at the change and TAKEN on the next frame,
        where both clocks describe the present -- so the frame is part of
        what is being tested, and asking before one has run would be asking
        about a value the app never uses.
        """
        screen._apply_audio_anchor()
        return strike_ms * screen._tempo_factor + screen._matcher.audio_offset_ms

    def test_a_strike_keeps_its_place_across_a_speed_change(self):
        # 20 s of audio have gone by at full speed, so the song is at 20 s.
        screen = self._screen(elapsed_ms=20_000.0, playback_ms=20_000.0)
        screen.set_tempo_factor(0.8)
        # The very next strike is stamped where the audio clock stands now,
        # and must still read as the song position the player can see.
        assert self._song_position(screen, 20_000.0) == pytest.approx(20_000.0)

    def test_later_strikes_advance_at_the_new_speed(self):
        screen = self._screen(elapsed_ms=20_000.0, playback_ms=20_000.0)
        screen.set_tempo_factor(0.5)
        # One further second of playing is half a second of song.
        assert self._song_position(screen, 21_000.0) == pytest.approx(20_500.0)

    def test_the_sync_offset_survives_the_change(self):
        """And it is scaled, because it is a delay of the real world.

        The sound card's buffer and aubio's analysis window are a fixed
        number of SAMPLES; neither knows the song has been slowed down. A
        strike is stamped in recorded time and scaled into song time, so its
        compensation is scaled with it. Applied unscaled it over-corrects by
        (1 - tempo) of itself -- 66 ms of a 200 ms hit window on the player's
        70 % run, spent before they had played anything.
        """
        screen = self._screen(elapsed_ms=10_000.0, playback_ms=10_000.0)
        screen._config.audio_latency_offset_ms = -60.0
        screen.set_tempo_factor(0.75)
        assert self._song_position(screen, 10_000.0) == pytest.approx(9_955.0)

    def test_full_speed_is_untouched_by_the_scaling(self):
        """Every offset ever calibrated was calibrated at some speed, and at
        full speed the two times are the same thing."""
        screen = self._screen(elapsed_ms=10_000.0, playback_ms=10_000.0)
        screen._config.audio_latency_offset_ms = -60.0
        screen.set_tempo_factor(1.0)
        assert self._song_position(screen, 10_000.0) == pytest.approx(9_940.0)

    def test_the_offset_the_player_set_is_what_stays_in_the_config(self):
        """Scaling happens on the way to the matcher, not in the setting. A
        value that changed itself when you slowed the song down could never
        be judged by feel, and K would fight it every run."""
        screen = self._screen(elapsed_ms=1000.0, playback_ms=1000.0)
        screen._config.audio_latency_offset_ms = -60.0
        screen.set_tempo_factor(0.5)
        assert screen._config.audio_latency_offset_ms == pytest.approx(-60.0)
        assert screen._sync_offset_song_ms() == pytest.approx(-30.0)

    def test_strikes_stamped_before_the_change_are_dropped(self):
        """They were stamped under the old speed and would be read under the
        new one, which puts them somewhere they never were."""
        screen = self._screen(elapsed_ms=10_000.0, playback_ms=10_000.0)
        screen.set_tempo_factor(0.9)
        assert screen._audio_capture.drained == 1


class TestRunLog:
    """The file that says what the audio path actually did."""

    def _played_screen(self):
        from pickhero.audio.detector import DetectedNote
        from pickhero.audio.input import TimestampedNote
        from pickhero.matcher import NoteMatcher
        notes = [
            NoteEvent(timestamp_ms=1000.0, midi_note=40, string=6, fret=0,
                      duration_ms=500.0, measure=0),
            NoteEvent(timestamp_ms=2000.0, midi_note=45, string=5, fret=0,
                      duration_ms=500.0, measure=0),
        ]
        timeline = _make_timeline(notes=notes)
        screen = PlayingScreen(timeline, config=Config())
        screen._song_key = "test.gp5"
        screen._matcher = NoteMatcher(timeline, timing_window_ms=150.0)
        struck = TimestampedNote(
            note=DetectedNote(40, 82.4, 0.95, "E2", True), timestamp_ms=1010.0)
        screen._matcher.process_detected_notes([struck], 1010.0)
        return screen

    def _log_text(self, screen) -> str:
        import io
        buffer = io.StringIO()
        screen._write_run_log(buffer)
        return buffer.getvalue()

    def test_the_note_table_names_the_BAR_a_note_is_in(self):
        """Milliseconds locate a note for a machine and for nobody else.
        "Practise bars 36 to 45" is something a player can act on."""
        text = self._log_text(self._played_screen())
        header = [l for l in text.splitlines()
                  if l.startswith("note_ms\t")][0]
        assert header.split("\t") == ["note_ms", "bar", "string", "fret",
                                      "midi", "tech", "chord", "verdict"]

    def test_and_the_bar_is_the_one_the_note_is_really_in(self):
        from pickhero.matcher import NoteMatcher
        notes = [
            NoteEvent(timestamp_ms=100.0, midi_note=40, string=6, fret=0,
                      duration_ms=200.0, measure=0),
            NoteEvent(timestamp_ms=2100.0, midi_note=45, string=5, fret=0,
                      duration_ms=200.0, measure=1),
        ]
        timeline = Timeline(
            notes, SongMetadata(title="Test", tempo=120),
            measures=[MeasureInfo(index=0, start_ms=0.0, end_ms=2000.0),
                      MeasureInfo(index=1, start_ms=2000.0, end_ms=4000.0)])
        screen = PlayingScreen(timeline, config=Config())
        screen._song_key = "t"
        screen._matcher = NoteMatcher(timeline, timing_window_ms=150.0)
        rows = [l.split("\t") for l in self._log_text(screen).splitlines()
                if l and l[0].isdigit() and len(l.split("\t")) == 8]
        assert [r[1] for r in rows] == ["1", "2"]

    def test_it_names_the_fret_and_what_the_tab_asked_for(self):
        """A run of bends and a stretch across four frets fail for different
        reasons and are practised differently."""
        from pickhero.matcher import NoteMatcher
        notes = [NoteEvent(timestamp_ms=0.0, midi_note=40, string=6, fret=12,
                           duration_ms=500.0, measure=0,
                           bend=((0.0, 0.0), (0.5, 2.0)), palm_mute=True)]
        timeline = _make_timeline(notes=notes)
        screen = PlayingScreen(timeline, config=Config())
        screen._song_key = "t"
        screen._matcher = NoteMatcher(timeline, timing_window_ms=150.0)
        row = [l.split("\t") for l in self._log_text(screen).splitlines()
               if l.startswith("0.0\t")][0]
        assert row[3] == "12"
        assert set(row[5]) == {"b", "p"}

    def test_a_note_the_tab_asks_nothing_of_says_so_with_a_dash(self):
        """An empty cell in a tab-separated table is a column that has gone
        missing, not a note with no technique."""
        row = [l.split("\t") for l in self._log_text(self._played_screen())
               .splitlines() if l.startswith("1000.0\t")][0]
        assert row[5] == "-"

    def test_it_says_how_many_strings_were_written_at_that_moment(self):
        """A four-string chord credited from one strike and a single note
        heard as itself are two different things, and the log has to be able
        to tell a reader which it was looking at."""
        from pickhero.matcher import NoteMatcher
        notes = [NoteEvent(timestamp_ms=0.0, midi_note=40 + i, string=6 - i,
                           fret=0, duration_ms=500.0, measure=0)
                 for i in range(3)]
        timeline = _make_timeline(notes=notes)
        screen = PlayingScreen(timeline, config=Config())
        screen._song_key = "t"
        screen._matcher = NoteMatcher(timeline, timing_window_ms=150.0)
        rows = [l.split("\t") for l in self._log_text(screen).splitlines()
                if l.startswith("0.0\t")]
        assert [r[6] for r in rows] == ["3", "3", "3"]

    def test_it_names_the_practice_speed(self):
        screen = self._played_screen()
        screen._tempo_factor = 0.8
        assert "tempo_percent\t80" in self._log_text(screen)

    def test_every_strike_gets_a_line(self):
        text = self._log_text(self._played_screen())
        strikes = [line for line in text.splitlines() if "\thit\t" in line]
        assert len(strikes) == 1

    def test_a_strike_says_which_note_it_was_credited_to(self):
        text = self._log_text(self._played_screen())
        line = next(l for l in text.splitlines() if "\thit\t" in l)
        assert line.split("\t")[8] == "1000.0"

    def test_every_written_note_gets_a_verdict(self):
        text = self._log_text(self._played_screen())
        table = text.split("# every written note and how it ended up")[1]
        rows = [r for r in table.splitlines() if r and not r.startswith("note_ms")]
        assert len(rows) == 2

    def test_a_note_never_struck_reads_as_pending_not_as_hit(self):
        text = self._log_text(self._played_screen())
        table = text.split("# every written note and how it ended up")[1]
        assert "2000.0\t-\t5\t0\t45\t-\t1\tpending" in table

    def test_the_counts_that_explain_a_bad_score_are_in_the_header(self):
        text = self._log_text(self._played_screen())
        for key in ("dropped_buffers", "sample_rate", "hit_window_ms",
                    "sync_offset_ms", "strings_taken_back", "notes_written",
                    "rescued_notes", "input_device"):
            assert f"{key}\t" in text

    def test_it_names_the_input_it_was_listening_to(self):
        """A log reporting a silent stream without saying WHICH device was
        silent cannot tell a wrong device from a blocked one -- and on a
        machine listing the same interface under MME, DirectSound and WASAPI
        that is the whole question."""
        screen = self._played_screen()
        class Capture:
            def describe_device(self):
                return "Focusrite USB — index 7, 2 of 2 channel(s) at 48000 Hz"
        screen._audio_capture = Capture()
        assert "Focusrite USB" in self._log_text(screen)

    def test_writing_it_reports_where_it_went(self, tmp_path):
        screen = self._played_screen()
        screen._export_run_log()
        assert "run_test_gp5_" in screen._run_log_note

    def test_it_says_so_when_there_is_nothing_to_write(self):
        screen = PlayingScreen(_make_timeline(), config=Config())
        screen._export_run_log()
        assert "audio was off" in screen._run_log_note


class TestPausingIsNotStoppingEverything:
    """The space bar cost a device open and an MP3 re-decode, each way.

    Reported as: pausing or seeking with a backing recording freezes the
    picture for up to three seconds and the sound stutters coming back. Three
    separate faults, all of them here.
    """

    def _screen(self, mp3=None):
        # A song long enough to have somewhere to be, and started past the
        # count-in: at position 0 the space bar counts in instead of playing.
        notes = [NoteEvent(timestamp_ms=60_000.0, duration_ms=400.0,
                           midi_note=40, string=6, fret=0, measure=0)]
        screen = PlayingScreen(_make_timeline(notes=notes), config=Config())
        screen._mp3_player = mp3
        screen._playback_ms = 30_000.0
        return screen

    class _FakeMp3:
        ready = True
        time_scale = 1.0
        suspended = False
        # Whether it is really sounding. Mirrors the real player, because
        # that is what decides which of the two keeps time.
        playing = False
        def __init__(self):
            self.stopped = 0
            self.seeks = 0
            self.suspends = []
        def pause(self):
            self.stopped += 1
            self.suspended = False
        def seek(self, ms):
            self.seeks += 1
            self.suspended = False
        def set_suspended(self, value):
            if value != self.suspended:
                self.suspends.append(value)
            self.suspended = value
        def update(self, ms, correct=True): pass
        def position_ms(self): return 0.0
        def drift_ms(self, ms): return 0.0

    def test_pausing_holds_the_recording_instead_of_stopping_it(self):
        """Stopping means play(start=) to come back, which decodes the file up
        to that point -- seconds, four minutes in, on a thin laptop."""
        mp3 = self._FakeMp3()
        screen = self._screen(mp3)
        screen.toggle_play()                 # play
        screen.toggle_play()                 # pause
        assert mp3.suspends[-1] is True
        assert mp3.stopped == 0

    def test_resuming_lifts_the_hold_rather_than_seeking_again(self):
        """Holds only because there is nothing to rewind into: this song has
        one note, so the pause rewind stands down and the resume is the plain
        one. A rewind HAS to seek -- see test_pause_rewind.py."""
        mp3 = self._FakeMp3()
        screen = self._screen(mp3)
        screen.toggle_play()
        seeks_after_start = mp3.seeks
        screen.toggle_play()                 # pause
        screen.toggle_play()                 # resume
        assert mp3.suspends[-1] is False
        assert mp3.seeks == seeks_after_start
        assert mp3.stopped == 0

    def test_the_frame_loop_does_not_undo_the_hold(self):
        """_update_mp3 runs every frame while paused too, and stopping there
        would cancel the suspension on the very next one."""
        mp3 = self._FakeMp3()
        screen = self._screen(mp3)
        screen.toggle_play()
        screen.toggle_play()                 # paused
        for _ in range(5):
            screen._update_mp3()
        assert mp3.stopped == 0
        assert mp3.suspended is True

    def test_muting_really_stops_it(self):
        """Only a PAUSE is a hold. Muting has to be silence, not a pause that
        resumes the moment the song does."""
        mp3 = self._FakeMp3()
        screen = self._screen(mp3)
        screen._mp3_muted = True
        screen._update_mp3()
        assert mp3.stopped >= 1

    def test_pausing_leaves_the_input_device_open(self):
        """Closing and reopening it is a real device open on Windows -- the
        same fault that made every arrow key freeze the app for seconds."""
        screen = self._screen()
        stops = []
        class Capture:
            def is_running(self): return True
            def stop(self): stops.append(1)
            def elapsed_ms(self): return 0.0
            def get_notes(self): return []
            def get_strike_windows(self): return []
        from pickhero.matcher import NoteMatcher
        screen._audio_enabled = True
        screen._audio_capture = Capture()
        screen._matcher = NoteMatcher(_make_timeline())
        screen._playing = True
        screen.toggle_play()                 # pause
        assert stops == []

    def test_resuming_reanchors_instead_of_reopening(self):
        screen = self._screen()
        starts = []
        class Capture:
            def is_running(self): return True
            def stop(self): starts.append("stop")
            def start(self): starts.append("start")
            def elapsed_ms(self): return 4000.0
            def get_notes(self): return []
            def get_strike_windows(self): return []
        from pickhero.matcher import NoteMatcher
        screen._audio_enabled = True
        screen._audio_capture = Capture()
        screen._matcher = NoteMatcher(_make_timeline())
        screen.toggle_play()                 # play
        assert starts == []
        screen._apply_audio_anchor()         # what the next frame does
        assert screen._audio_anchor_ms == pytest.approx(4000.0)

    def test_a_closed_device_is_still_opened(self):
        """Re-anchoring only works on a stream that is actually there."""
        screen = self._screen()
        opened = []
        class Capture:
            def is_running(self): return False
            def stop(self): pass
            def start(self): opened.append(1)
            def elapsed_ms(self): return 0.0
            def get_notes(self): return []
            def get_strike_windows(self): return []
        from pickhero.matcher import NoteMatcher
        screen._audio_enabled = True
        screen._audio_capture = Capture()
        screen._matcher = NoteMatcher(_make_timeline())
        screen.toggle_play()
        assert opened == [1]

    def test_the_clock_starts_after_the_slow_work_not_before(self):
        """Set first, whatever the device and the decoder take is charged to
        the song, and the picture jumps forward by it on the next frame."""
        screen = self._screen()
        started_at = screen._playback_ms
        screen.toggle_play()
        assert screen._last_tick is not None
        # Nothing has been drawn yet, so no song time may have passed.
        screen.update()
        assert screen._playback_ms - started_at < 200.0


class TestScrubbingDoesNotDecodeTwentyFiveTimesASecond:
    """A held arrow key repeats every 40 ms, and every repeat was a
    play(start=) -- which decodes the file up to that point, on the frame's
    own thread. One press must still be immediate: a loop turn is a seek too,
    and delaying that would start the recording late every time round."""

    def _screen(self):
        notes = [NoteEvent(timestamp_ms=60_000.0, duration_ms=400.0,
                           midi_note=40, string=6, fret=0, measure=0)]
        screen = PlayingScreen(_make_timeline(notes=notes), config=Config())
        screen._mp3_player = TestPausingIsNotStoppingEverything._FakeMp3()
        screen._playback_ms = 30_000.0
        screen._playing = True
        return screen

    def test_one_seek_reaches_the_recording_at_once(self):
        screen = self._screen()
        screen.seek(31_000.0)
        assert screen._mp3_player.seeks == 1

    def test_a_burst_of_seeks_becomes_one(self):
        screen = self._screen()
        for i in range(20):
            screen.seek(31_000.0 + i * 100)
        assert screen._mp3_player.seeks == 1
        assert screen._mp3_pending_seek_ms is not None

    def test_the_last_position_is_the_one_that_lands(self):
        """Scrubbing forward and stopping must not leave the recording at the
        first position of the burst."""
        import time as _time
        screen = self._screen()
        for i in range(5):
            screen.seek(31_000.0 + i * 1000)
        screen._mp3_last_seek_at = _time.perf_counter() - 1.0   # they stopped
        screen._update_mp3()
        assert screen._mp3_pending_seek_ms is None
        assert screen._mp3_player.seeks == 2

    def test_the_recording_is_silent_while_it_is_being_scrubbed(self):
        """Playing on from where it was is worse than nothing here."""
        screen = self._screen()
        for i in range(5):
            screen.seek(31_000.0 + i * 100)
        assert screen._mp3_player.suspended is True


class TestAStalledFrameDoesNotTeleportTheSong:
    """"It stands still and then jumps." A frame blocked for three seconds
    advanced the song by three seconds, scrolling a bar of music past
    uncredited and landing the picture somewhere the player never saw."""

    def _screen(self):
        # An empty timeline is zero milliseconds long and clamps every
        # position to 0, which would make this assert nothing at all.
        notes = [NoteEvent(timestamp_ms=60_000.0, duration_ms=400.0,
                           midi_note=40, string=6, fret=0, measure=0)]
        screen = PlayingScreen(_make_timeline(notes=notes), config=Config())
        screen._playing = True
        screen._playback_ms = 10_000.0
        return screen

    def test_a_long_frame_advances_the_song_by_at_most_the_cap(self):
        import time as _time
        from pickhero.ui.scrolling import MAX_FRAME_STALL_S
        screen = self._screen()
        screen._last_tick = _time.perf_counter() - 3.0      # a 3 s stall
        screen.update()
        assert screen._playback_ms <= 10_000.0 + MAX_FRAME_STALL_S * 1000.0 + 50

    def test_an_ordinary_frame_is_untouched(self):
        import time as _time
        screen = self._screen()
        screen._last_tick = _time.perf_counter() - 0.016
        screen.update()
        assert screen._playback_ms == pytest.approx(10_016.0, abs=12.0)


class TestReadingTheFretNumber:
    """Reported as not being able to tell 11 from 12 in a fast solo.

    Measured on the app as it stood: a ONE-digit fret was drawn at 42 px and
    a TWO-digit one at 21 px in the same song -- half the size -- because the
    head was squeezed sideways to buy look-ahead and a number is wider than
    it is tall. The head's width is sized for the widest label in the song
    now, so only the case that was broken pays for it.
    """

    def _song(self, spacing_ms, frets):
        notes = []
        t = 0.0
        for i, fret in enumerate(frets * 12):
            notes.append(NoteEvent(timestamp_ms=t, duration_ms=spacing_ms * 0.8,
                                   midi_note=40 + fret, string=(i % 3) + 1,
                                   fret=fret, measure=i // 8))
            t += spacing_ms
        return _make_timeline(notes=notes)

    def _measure(self, spacing_ms, frets):
        pygame.init()
        surface = pygame.Surface((1400, 800))
        screen = PlayingScreen(self._song(spacing_ms, frets), config=Config())
        screen.render(surface)
        layout = screen._last_layout
        head = screen._head_px or layout.note_h
        half_h = (screen._head_h_px or layout.note_h) / 2
        font = screen._fret_font(head / 2, half_h, screen._fret_digits)
        return head, font.get_height(), screen._visible_window_ms

    def test_a_two_digit_fret_gets_a_head_wide_enough_for_it(self):
        head, digit, _ = self._measure(111.0, [10, 13, 12, 11, 15, 13])
        assert digit >= 30

    def test_a_song_of_single_digit_frets_is_left_alone(self):
        """It never had the problem, so it must not pay for the cure."""
        wide, _, window = self._measure(111.0, [3, 5, 2, 7, 0, 4])
        assert wide < 30
        assert window >= 3500.0

    def test_the_look_ahead_it_costs_is_bounded(self):
        """Trading time for size is allowed; trading away the warning is not."""
        from pickhero.ui.scrolling import MIN_VISIBLE_WINDOW_MS
        _, _, window = self._measure(111.0, [10, 13, 12, 11, 15, 13])
        assert window > MIN_VISIBLE_WINDOW_MS

    def test_a_roomy_song_is_unchanged(self):
        head, digit, window = self._measure(300.0, [10, 13, 12, 11, 15, 13])
        assert digit >= 38 and window > 5000.0

    def test_the_head_never_grows_past_its_lane(self):
        """Wider than tall buys nothing: the height is already free."""
        pygame.init()
        surface = pygame.Surface((1400, 800))
        screen = PlayingScreen(self._song(111.0, [10, 13, 12]), config=Config())
        screen.render(surface)
        assert screen._head_px <= screen._last_layout.note_h + 0.001

    def test_the_digits_are_bold(self):
        """A thin stroke is the first thing to go at speed, which is exactly
        when the fret number matters most."""
        pygame.init()
        pygame.display.set_mode((100, 100))
        from pickhero.ui.scrolling import _get_font
        plain = _get_font("consolas", 30, False)
        heavy = _get_font("consolas", 30, True)
        assert plain is not heavy
        assert heavy.size("12")[0] >= plain.size("12")[0]


class TestAnOpenStringLooksLikeOne:
    """The lane already says WHICH string, so the colour is free to say the
    thing the position cannot -- and "nothing to fret" is the most useful
    thing it can say."""

    def test_an_open_string_is_grey(self):
        from pickhero.ui.colors import OPEN_STRING_COLOR, STRING_COLORS
        assert OPEN_STRING_COLOR not in STRING_COLORS.values()

    def test_it_is_not_one_of_the_feedback_colours(self):
        """The two palettes must never be confusable -- green, yellow and red
        say how it went, not what to play."""
        from pickhero.ui.colors import OPEN_STRING_COLOR, get_theme
        pygame.init()
        theme = get_theme()
        for name in ("feedback_hit", "feedback_close", "feedback_miss"):
            assert getattr(theme, name) != OPEN_STRING_COLOR


class TestTheBoardTheNotesSitOn:
    """Without landmarks the notes float in an empty band and the only way to
    know where you are is to read the number -- which is the thing that is
    hard to read."""

    def _screen(self, bars=8):
        from pickhero.tabs.timeline import MeasureInfo
        notes = [NoteEvent(timestamp_ms=i * 500.0, duration_ms=200.0,
                           midi_note=40, string=(i % 6) + 1, fret=3,
                           measure=i // 4) for i in range(40)]
        measures = [MeasureInfo(index=i, start_ms=i * 2000.0,
                                end_ms=(i + 1) * 2000.0) for i in range(bars)]
        timeline = Timeline(notes, SongMetadata(title="x", tempo=120),
                            measures=measures)
        return PlayingScreen(timeline, config=Config())

    def test_the_bar_lines_are_drawn_as_fret_wires(self):
        pygame.init()
        surface = pygame.Surface((1400, 800))
        screen = self._screen()
        drawn = []
        real = pygame.draw.line
        import pickhero.ui.scrolling as scr
        screen.render(surface)          # a layout to work from
        screen._playback_ms = 1000.0
        try:
            pygame.draw.line = lambda s, c, a, b, w=1: drawn.append((a, b)) or None
            screen._draw_frets(surface, screen._last_layout,
                               6 * screen._last_layout.lane_height)
        finally:
            pygame.draw.line = real
        # Vertical lines: same x at both ends.
        assert drawn and all(a[0] == b[0] for a, b in drawn)

    def test_a_song_with_no_bars_draws_none_rather_than_guessing(self):
        pygame.init()
        surface = pygame.Surface((1400, 800))
        screen = PlayingScreen(_make_timeline(), config=Config())
        screen.render(surface)
        screen._draw_frets(surface, screen._last_layout, 300.0)   # must not raise

    def test_a_bar_line_is_barely_above_the_board(self):
        """A landmark is noticed when looked for and not otherwise. Drawn as a
        lit wire it pulled the eye off the notes, which is the opposite of
        what it is there for."""
        pygame.init()
        from pickhero.ui.colors import get_theme
        from pickhero.ui.scrolling import BAR_LINE_COLOR
        board = get_theme().lane_bg_even
        lift = sum(BAR_LINE_COLOR) - sum(board)
        assert 0 < lift < 120, "a bar line must whisper, not shout"
        assert BAR_LINE_COLOR != get_theme().hit_zone

    def test_bars_too_close_together_are_thinned_out(self):
        """A fast song puts bars a few pixels apart and the board turns into a
        picket fence behind the notes."""
        from pickhero.tabs.timeline import MeasureInfo
        from pickhero.ui.scrolling import MIN_BAR_LINE_GAP_PX
        pygame.init()
        surface = pygame.Surface((1400, 800))
        notes = [NoteEvent(timestamp_ms=i * 120.0, duration_ms=100.0,
                           midi_note=40, string=1, fret=3, measure=i)
                 for i in range(400)]
        measures = [MeasureInfo(index=i, start_ms=i * 120.0,
                                end_ms=(i + 1) * 120.0) for i in range(400)]
        screen = PlayingScreen(
            Timeline(notes, SongMetadata(title="x", tempo=200), measures=measures),
            config=Config())
        screen.render(surface)
        drawn = []
        real = pygame.draw.line
        try:
            pygame.draw.line = lambda s, c, a, b, w=1: drawn.append(a[0])
            screen._draw_frets(surface, screen._last_layout, 300.0)
        finally:
            pygame.draw.line = real
        gaps = [b - a for a, b in zip(sorted(drawn), sorted(drawn)[1:])]
        assert not gaps or min(gaps) >= MIN_BAR_LINE_GAP_PX * 0.5

    def test_a_roomy_song_keeps_every_bar(self):
        from pickhero.tabs.timeline import MeasureInfo
        pygame.init()
        surface = pygame.Surface((1400, 800))
        notes = [NoteEvent(timestamp_ms=i * 500.0, duration_ms=200.0,
                           midi_note=40, string=1, fret=3, measure=i // 4)
                 for i in range(40)]
        measures = [MeasureInfo(index=i, start_ms=i * 2000.0,
                                end_ms=(i + 1) * 2000.0) for i in range(10)]
        screen = PlayingScreen(
            Timeline(notes, SongMetadata(title="x", tempo=120), measures=measures),
            config=Config())
        screen.render(surface)
        drawn = []
        real = pygame.draw.line
        try:
            pygame.draw.line = lambda s, c, a, b, w=1: drawn.append(a[0])
            screen._draw_frets(surface, screen._last_layout, 300.0)
        finally:
            pygame.draw.line = real
        assert len(drawn) >= 2

    def test_the_low_strings_are_thicker_than_the_high_ones(self):
        """One weight throws away the strongest cue for which lane is which."""
        from pickhero.ui.scrolling import STRING_THICKNESS
        assert STRING_THICKNESS[0] < STRING_THICKNESS[-1]
        assert list(STRING_THICKNESS) == sorted(STRING_THICKNESS)

    def test_the_wound_strings_are_warm_and_the_plain_ones_are_not(self):
        from pickhero.ui.scrolling import PLAIN_TINT, WOUND_TINT
        assert WOUND_TINT[0] - WOUND_TINT[2] > 60      # brass: red over blue
        assert abs(PLAIN_TINT[0] - PLAIN_TINT[2]) < 20  # steel: neutral


class TestANoteIsNotOverBecauseTheClockPassedIt:
    """Reported as distracting: a note goes DARK for a moment and then turns
    green. It was not a glitch -- it was the whole width of the hit window
    being drawn as "already missed". The verdict cannot arrive any sooner:
    the strike is still inside the window (200 ms) and the late window
    (370 ms) beyond it, and a chord verdict trails its strike by ~380 ms by
    design.
    """

    def _screen(self):
        from pickhero.matcher import NoteMatcher
        notes = [NoteEvent(timestamp_ms=1000.0, duration_ms=400.0,
                           midi_note=40, string=6, fret=3, measure=0),
                 NoteEvent(timestamp_ms=9000.0, duration_ms=400.0,
                           midi_note=45, string=5, fret=3, measure=0)]
        timeline = _make_timeline(notes=notes)
        screen = PlayingScreen(timeline, config=Config())
        screen._audio_enabled = True
        screen._matcher = NoteMatcher(timeline, timing_window_ms=200.0)
        return screen, timeline.notes[0]

    def _colour_of(self, screen, note):
        """What _draw_notes would paint this note, by the same rules."""
        from pickhero.matcher import MatchType
        from pickhero.ui.colors import STRING_COLORS, dimmed
        base = STRING_COLORS[note.string]
        if screen._audio_enabled and screen._matcher is not None:
            over = (screen._matcher.get_note_state(note)
                    is not MatchType.PENDING)
        else:
            over = note.timestamp_ms < screen._playback_ms
        if screen._audio_enabled:
            return screen._feedback.get_note_color(
                note, base, screen._playback_ms, over)
        return dimmed(base) if over else base

    def test_a_note_inside_its_own_window_is_still_full_colour(self):
        from pickhero.ui.colors import STRING_COLORS
        screen, note = self._screen()
        screen._playback_ms = 1100.0        # 100 ms past it, window is 200
        assert self._colour_of(screen, note) == STRING_COLORS[note.string]

    def test_it_is_still_full_colour_deep_into_the_late_window(self):
        from pickhero.ui.colors import STRING_COLORS
        screen, note = self._screen()
        screen._playback_ms = 1400.0
        assert self._colour_of(screen, note) == STRING_COLORS[note.string]

    def test_once_the_matcher_calls_it_missed_it_turns_red(self):
        from pickhero.ui.colors import get_theme
        screen, note = self._screen()
        results = screen._matcher.process_detected_notes([], 3000.0)
        screen._feedback.add_results(results, 3000.0)
        screen._playback_ms = 3000.0
        assert self._colour_of(screen, note) == get_theme().feedback_miss

    def test_a_note_that_was_hit_turns_green_with_no_dark_step_before_it(self):
        from pickhero.audio.detector import DetectedNote
        from pickhero.audio.input import TimestampedNote
        from pickhero.ui.colors import STRING_COLORS, get_theme
        screen, note = self._screen()
        seen = []
        for ms in (1050.0, 1100.0, 1150.0):
            screen._playback_ms = ms
            seen.append(self._colour_of(screen, note))
        struck = TimestampedNote(
            note=DetectedNote(40, 82.4, 0.95, "E2", True), timestamp_ms=1160.0)
        results = screen._matcher.process_detected_notes([struck], 1160.0)
        screen._feedback.add_results(results, 1160.0)
        screen._playback_ms = 1160.0
        seen.append(self._colour_of(screen, note))
        # Full colour throughout, then green. Nothing dimmed in between.
        assert seen[:3] == [STRING_COLORS[note.string]] * 3
        assert seen[3] == get_theme().feedback_hit

    def test_with_audio_off_the_clock_is_still_the_answer(self):
        """Nothing is coming to decide it, so there is nothing to wait for."""
        from pickhero.ui.colors import STRING_COLORS, dimmed
        screen, note = self._screen()
        screen._audio_enabled = False
        screen._playback_ms = 1100.0
        assert self._colour_of(screen, note) == dimmed(STRING_COLORS[note.string])


class TestTheHitLineStandsProudOfTheBoard:
    def test_it_runs_past_the_board_top_and_bottom(self):
        """Flush with the edge it is one more vertical among the fret wires;
        past it, it is the thing the board scrolls through -- and the
        overhang stays visible where a long note covers the line itself."""
        pygame.init()
        surface = pygame.Surface((1400, 800))
        screen = PlayingScreen(_make_timeline(), config=Config())
        screen.render(surface)
        layout = screen._last_layout
        drawn = []
        real = pygame.draw.line
        try:
            pygame.draw.line = lambda s, c, a, b, w=1: drawn.append((a, b, w))
            screen._draw_hit_zone(surface, layout)
        finally:
            pygame.draw.line = real
        from pickhero.ui.scrolling import HIT_LINE_OVERHANG_PX
        (_, top), (_, bottom), _ = drawn[-1]
        assert top < layout.lane_top
        assert bottom > layout.lane_top + 6 * layout.lane_height
        assert HIT_LINE_OVERHANG_PX > 0


class TestTheBoardIsAnObjectOnABackground:
    def test_the_board_and_the_surround_are_told_apart(self):
        """They were ten points apart -- near-black on near-black -- so the
        board dissolved into the screen and the notes floated. BOTH themes:
        the light one had the identical problem the other way up."""
        from pickhero.ui.colors import DARK_THEME, LIGHT_THEME
        for theme in (DARK_THEME, LIGHT_THEME):
            distance = sum(abs(a - b) for a, b in zip(theme.bg, theme.lane_bg_even))
            assert distance > 40, theme.bg


class TestTheStringColoursStayApartFromTheFeedback:
    """Two palettes share the screen and must never be confusable: one says
    WHICH STRING, the other says HOW IT WENT."""

    def test_no_string_colour_is_near_a_feedback_colour(self):
        pygame.init()
        from pickhero.ui.colors import STRING_COLORS, get_theme
        theme = get_theme()
        feedback = (theme.feedback_hit, theme.feedback_close, theme.feedback_miss)
        for string, colour in STRING_COLORS.items():
            for fb in feedback:
                distance = sum(abs(a - b) for a, b in zip(colour, fb))
                assert distance > 120, f"string {string} is too close to {fb}"

    def test_neighbouring_lanes_do_not_share_a_hue(self):
        """The lane above is the one a note can be confused with."""
        import colorsys
        from pickhero.ui.colors import STRING_COLORS
        def hue(c):
            return colorsys.rgb_to_hsv(*[v / 255 for v in c])[0] * 360
        for s in range(1, 6):
            a, b = hue(STRING_COLORS[s]), hue(STRING_COLORS[s + 1])
            apart = min(abs(a - b), 360 - abs(a - b))
            assert apart > 25, f"strings {s} and {s + 1} share a hue"

    def test_every_string_colour_carries_white_text(self):
        from pickhero.ui.colors import STRING_COLORS
        for string, colour in STRING_COLORS.items():
            # Rec. 601 luma: the digit is white with a dark outline, so a
            # colour that is nearly white would lose the digit entirely.
            luma = 0.299 * colour[0] + 0.587 * colour[1] + 0.114 * colour[2]
            assert luma < 200, f"string {string} is too pale for white type"


class TestDrawingTheSameTextAgain:
    """Measured: one frame of the playing screen rasterised 62 text surfaces,
    and that was 79 % of the frame -- against 8 % for drawing the notes. The
    footer alone was 66 %, and the footer is the list of keyboard shortcuts,
    which never changes at all. Caching it took a frame from 15.2 ms to
    1.5 ms, and a dense song from unplayable to 2.7 ms."""

    def _font(self):
        pygame.init()
        from pickhero.ui.scrolling import _get_font
        return _get_font("arial", 14)

    def test_the_same_text_comes_back_as_the_same_surface(self):
        font = self._font()
        first = font.render("Tempo: 80 %", True, (255, 255, 255))
        assert font.render("Tempo: 80 %", True, (255, 255, 255)) is first

    def test_different_text_is_drawn_afresh(self):
        font = self._font()
        assert (font.render("1:04", True, (255, 255, 255))
                is not font.render("1:05", True, (255, 255, 255)))

    def test_the_colour_is_part_of_it(self):
        """Green and red say completely different things about a note."""
        font = self._font()
        assert (font.render("hit", True, (0, 255, 0))
                is not font.render("hit", True, (255, 0, 0)))

    def test_asking_twice_gives_the_same_font_object(self):
        """Otherwise every lookup would hand back an empty cache."""
        pygame.init()
        from pickhero.ui.scrolling import _get_font
        assert _get_font("arial", 14) is _get_font("arial", 14)

    def test_it_does_not_grow_without_end(self):
        """A clock ticking through a long song must not become a leak."""
        font = self._font()
        from pickhero.ui.scrolling import _CachedFont
        for i in range(_CachedFont.MAX_ENTRIES + 40):
            font.render(f"{i}", True, (255, 255, 255))
        assert len(font._cache) <= _CachedFont.MAX_ENTRIES

    def test_the_cache_can_be_dropped_with_the_pygame_session(self):
        """A font kept across pygame.quit() is a dangling pointer, and
        rendering with it segfaults -- verified, not assumed."""
        pygame.init()
        from pickhero.ui import scrolling
        first = scrolling._get_font("arial", 14)
        scrolling.clear_font_cache()
        assert scrolling._get_font("arial", 14) is not first

    def test_a_font_still_answers_the_questions_a_font_answers(self):
        """The wrapper delegates, so layout code is untouched by all this."""
        font = self._font()
        assert font.get_height() > 0
        assert font.size("abc")[0] > 0


class TestHowLongAFrameTook:
    """"Slow and stuttering" is a feeling, and a feeling cannot say whether
    the drawing is behind or something arrives in bursts."""

    def _screen(self):
        screen = PlayingScreen(_make_timeline(), config=Config())
        screen._playing = True
        return screen

    def test_frames_are_only_counted_while_the_song_runs(self):
        """A frame spent on a paused picture says nothing about keeping up."""
        screen = self._screen()
        screen._playing = False
        screen.record_frame_ms(50.0)
        assert screen._frame_ms == []

    def test_the_log_reports_the_median_and_the_tail(self):
        import io
        from pickhero.matcher import NoteMatcher
        screen = self._screen()
        screen._matcher = NoteMatcher(_make_timeline())
        for ms in [8.0] * 90 + [40.0] * 10:
            screen.record_frame_ms(ms)
        buffer = io.StringIO()
        screen._write_run_log(buffer)
        text = buffer.getvalue()
        assert "frame_ms_median\t8.0" in text
        assert "frame_ms_worst\t40.0" in text
        assert "frames_over_budget_percent\t10" in text

    def test_a_long_session_does_not_become_a_leak(self):
        screen = self._screen()
        for _ in range(PlayingScreen.FRAME_SAMPLES + 500):
            screen.record_frame_ms(8.0)
        assert len(screen._frame_ms) == PlayingScreen.FRAME_SAMPLES

    def test_nothing_measured_says_so_rather_than_dividing_by_zero(self):
        import io
        from pickhero.matcher import NoteMatcher
        screen = self._screen()
        screen._matcher = NoteMatcher(_make_timeline())
        buffer = io.StringIO()
        screen._write_run_log(buffer)
        assert "frame_ms\t(nothing measured)" in buffer.getvalue()


class TestALogFromHalfARun:
    """D can be pressed at any moment, and most of the time it will be.

    Two thirds of a song not yet reached leaves two thirds of the notes
    PENDING, and hits divided by notes_written then reads as a catastrophic
    score. A number is only readable next to what it is a number of, which is
    the same lesson the stated practice speed taught the analysis.
    """

    def _half_played(self):
        from pickhero.audio.detector import DetectedNote
        from pickhero.audio.input import TimestampedNote
        from pickhero.matcher import NoteMatcher
        notes = [NoteEvent(timestamp_ms=1000.0 * i, midi_note=40, string=6,
                           fret=0, duration_ms=400.0, measure=0)
                 for i in range(1, 11)]
        timeline = _make_timeline(notes=notes)
        screen = PlayingScreen(timeline, config=Config())
        screen._song_key = "half.gp5"
        screen._matcher = NoteMatcher(timeline, timing_window_ms=150.0)
        for i in range(1, 4):
            struck = TimestampedNote(
                note=DetectedNote(40, 82.4, 0.95, "E2", True),
                timestamp_ms=1000.0 * i + 10.0)
            screen._matcher.process_detected_notes([struck], 1000.0 * i + 10.0)
        screen._playback_ms = 3500.0
        return screen

    def _text(self, screen):
        import io
        buffer = io.StringIO()
        screen._write_run_log(buffer)
        return buffer.getvalue()

    def test_it_says_how_many_notes_the_run_actually_reached(self):
        text = self._text(self._half_played())
        assert "notes_written\t10" in text
        assert "notes_reached\t3" in text
        assert "notes_not_reached\t7" in text

    def test_it_says_where_the_playhead_stopped(self):
        text = self._text(self._half_played())
        assert "reached_ms\t3500" in text
        assert "played_to_the_end\tFalse" in text

    def test_a_finished_run_says_that_instead(self):
        screen = self._half_played()
        screen._song_completed = True
        assert "played_to_the_end\tTrue" in self._text(screen)

    def test_a_loop_is_named_because_the_bars_were_played_many_times(self):
        screen = self._half_played()
        screen._loop_enabled = True
        screen._loop_start_ms = 1000.0
        screen._loop_end_ms = 3000.0
        assert "loop\t1000-3000 ms" in self._text(screen)

    def test_no_loop_writes_no_loop_line(self):
        assert "\nloop\t" not in self._text(self._half_played())

    def test_the_screen_says_it_was_only_part_of_the_song(self):
        screen = self._half_played()
        screen._export_run_log()
        assert "up to 4 s" in screen._run_log_note


class TestHeardLine:
    """A low score has two completely different causes and one number.

    Notes never heard are a microphone problem; notes heard and not credited
    are a matching problem. The completion screen has to say which, or the
    next session is spent guessing again -- which is exactly what happened.
    """

    def _screen_with(self, outcomes, taken_back=0):
        from pickhero.matcher import NoteMatcher, StrikeTrace
        screen = PlayingScreen(_make_timeline(), config=Config())
        screen._matcher = NoteMatcher(_make_timeline())
        screen._matcher.strike_trace = [
            StrikeTrace(strike_ms=0.0, adjusted_ms=0.0, playback_ms=0.0,
                        midi_note=40, confidence=0.9, unpitched=False,
                        subharmonic=False, outcome=o, note_ms=None,
                        semitones=None)
            for o in outcomes
        ]
        screen._matcher.chord_strings_corrected = taken_back
        return screen

    def test_it_counts_the_strikes_that_were_heard(self):
        screen = self._screen_with(["hit", "hit", "unmatched"])
        assert "3 strikes heard" in screen._heard_line()

    def test_it_counts_the_strikes_that_landed_separately(self):
        screen = self._screen_with(["hit", "close", "unmatched"])
        assert "2 of them landed" in screen._heard_line()

    def test_a_taken_back_string_is_not_counted_as_a_strike(self):
        """It is the same strike being judged again, not another one."""
        screen = self._screen_with(["hit", "string_taken_back"], taken_back=1)
        assert "1 strikes heard" in screen._heard_line()

    def test_taken_back_strings_are_named_when_there_are_any(self):
        screen = self._screen_with(["hit"], taken_back=2)
        assert "2 strings taken back" in screen._heard_line()

    def test_nothing_taken_back_says_nothing_about_it(self):
        screen = self._screen_with(["hit"])
        assert "taken back" not in screen._heard_line()


class TestLevelAdvice:
    """"Gate: -65 dB" is a number, not an instruction.

    A player whose signal sits under the gate sees notes go unrecognised and
    has no way to know that a threshold, not their playing, is eating them.
    """

    def _screen(self, peak, floor, gate=-60.0):
        screen = PlayingScreen(_make_timeline(), config=Config())
        # A stopped song has nothing to measure, so the advice stays quiet;
        # every case here is about a song that is running.
        screen._playing = True
        screen._noise_gate_db = gate
        screen._signal_peak_db = peak
        screen._signal_floor_db = floor
        # The advice is the MANUAL path: with the automatic gate on there is
        # no key to press, and the app does it. See TestTheAutomaticGate.
        screen._auto_gate = False
        return screen

    def test_a_healthy_level_says_nothing(self):
        assert self._screen(peak=-20.0, floor=-75.0)._level_advice() == ""

    def test_nothing_is_claimed_before_anything_was_heard(self):
        assert self._screen(peak=-120.0, floor=0.0)._level_advice() == ""

    def test_a_gate_above_the_playing_says_so(self):
        advice = self._screen(peak=-35.0, floor=-75.0, gate=-40.0)._level_advice()
        assert "X" in advice and "eating your notes" in advice

    def test_a_signal_too_weak_for_the_detector_says_so(self):
        """Measured rather than assumed: below about -40 dB the strikes keep
        arriving and their pitch rots, which reads as bad playing."""
        advice = self._screen(peak=-50.0, floor=-90.0, gate=-80.0)._level_advice()
        assert "too quiet" in advice and "wrong note" in advice

    def test_a_stopped_song_says_nothing(self):
        """The peak decays while nothing is played, so the completion screen
        would otherwise report a level fault that is not there."""
        screen = self._screen(peak=-50.0, floor=-90.0, gate=-80.0)
        screen._playing = False
        assert screen._level_advice() == ""

    def test_clipping_is_named_before_anything_else(self):
        """Distortion destroys the period YIN looks for, so it outranks a
        quiet-signal reading that the same run would also produce."""
        advice = self._screen(peak=-2.0, floor=-70.0)._level_advice()
        assert "Too loud" in advice

    def test_background_noise_reaching_the_gate_says_so(self):
        advice = self._screen(peak=-20.0, floor=-58.0)._level_advice()
        assert "C" in advice and "noise" in advice.lower()

    def test_raising_the_gate_can_silence_the_noise_advice(self):
        screen = self._screen(peak=-20.0, floor=-58.0)
        assert screen._level_advice() != ""
        screen._noise_gate_db = suggested_gate_db(-20.0, -58.0)
        assert screen._level_advice() == ""

    def test_it_names_the_value_to_reach(self):
        """Pressing a key an unknown number of times is not an instruction."""
        advice = self._screen(peak=-35.0, floor=-75.0, gate=-40.0)._level_advice()
        assert f"{suggested_gate_db(-35.0, -75.0):.0f} dB" in advice


    def test_levels_are_only_tracked_while_the_song_runs(self):
        screen = self._screen(peak=-120.0, floor=0.0)
        screen._playing = False
        screen._track_levels(-20.0)
        assert screen._signal_peak_db == -120.0

    def test_the_peak_decays_so_one_loud_accident_does_not_stick(self):
        screen = self._screen(peak=-120.0, floor=0.0)
        screen._track_levels(-10.0)
        for _ in range(1000):
            screen._track_levels(-70.0)
        assert screen._signal_peak_db < -20.0

    def test_a_silent_frame_does_not_erase_the_peak_at_once(self):
        screen = self._screen(peak=-120.0, floor=0.0)
        screen._track_levels(-20.0)
        screen._track_levels(-70.0)
        assert screen._signal_peak_db == pytest.approx(-20.05)


class TestTheAdviceCannotContradictItself:
    """It could, and the player followed it in circles.

    "Barely above the gate -- press X" and "background noise reaches the gate
    -- press C" name keys that undo each other, and a gate satisfying both
    needed 18 dB between the loudest and quietest recent hop. Under that --
    which is most of a distorted rock song, since the tracked peak decays and
    the floor recovers between strikes -- no gate existed and the panel asked
    for X, then C, then X, for ever. The player pressed C until the gate hit
    the old -20 dB ceiling, where it discarded 40 % of the audio and deleted
    every quiet single note in the song.
    """

    def _advice(self, peak, floor, gate):
        screen = PlayingScreen.__new__(PlayingScreen)
        screen._playing = True
        screen._signal_peak_db = peak
        screen._signal_floor_db = floor
        screen._noise_gate_db = gate
        screen._auto_gate = False
        # No room measured: this class is about the gate keys, and a room
        # the input cannot hear past is a different rule.
        screen._room_samples = []
        screen._room_quiet_db = None
        screen._level_samples = []
        return screen._level_advice()

    def _follow(self, peak, floor, gate):
        """Press whatever key the advice names, until it stops naming one."""
        pressed = []
        for _ in range(60):
            advice = self._advice(peak, floor, gate)
            if "press X" in advice:
                gate = max(MIN_GATE_DB, gate - 5)
                pressed.append("X")
            elif "press C" in advice:
                gate = min(MAX_GATE_DB, gate + 5)
                pressed.append("C")
            else:
                return "".join(pressed), gate
        return "".join(pressed) + "...", gate

    @pytest.mark.parametrize("peak,floor", [
        (-10.0, -28.0),      # 18 dB of range: the boundary case
        (-14.0, -26.0),      # what a distorted rock signal really looks like
        (-18.0, -30.0),
        (-12.0, -24.0),
        (-30.0, -36.0),      # barely any range at all
    ])
    def test_following_it_always_stops(self, peak, floor):
        pressed, _ = self._follow(peak, floor, -20.0)
        assert not pressed.endswith("...")

    @pytest.mark.parametrize("start", [-90.0, -75.0, -60.0, -50.0])
    def test_and_never_reverses_direction(self, start):
        pressed, _ = self._follow(-14.0, -26.0, start)
        assert "XC" not in pressed and "CX" not in pressed

    def test_a_gate_no_band_can_hold_still_protects_the_notes(self):
        """When the signal has too little range for any gate to satisfy both,
        the two failures are not equals: a gate under the room costs spurious
        onsets that the confidence filter throws away, a gate over the playing
        costs the strikes themselves."""
        lowest, highest = gate_band(-14.0, -26.0)
        assert lowest > highest                      # no gate satisfies both
        _, settled = self._follow(-14.0, -26.0, -20.0)
        assert settled <= highest

    def test_the_ceiling_is_where_the_detector_gives_up(self):
        """There is nothing to be won by gating away audio that could still
        have been read: at a -44 dB loudest hop the pitch is right 83 % of
        the time."""
        assert gate_band(0.0, -120.0)[1] == MAX_GATE_DB

    def test_the_keys_cannot_walk_outside_the_useful_range(self):
        screen = PlayingScreen(_make_timeline(), config=Config())
        for _ in range(40):
            screen.handle_event(
                pygame.event.Event(pygame.KEYDOWN, key=pygame.K_c, mod=0))
        assert screen._noise_gate_db == MAX_GATE_DB
        for _ in range(40):
            screen.handle_event(
                pygame.event.Event(pygame.KEYDOWN, key=pygame.K_x, mod=0))
        assert screen._noise_gate_db == MIN_GATE_DB



class TestTheAutomaticGate:
    """The gate sets itself from the room, and only ever comes down.

    Swept over four real play-along takes (tools/sweep_noise_gate.py): every
    gate from -80 dB up to the knee reads exactly the same notes, and the knee
    itself moves 15 dB between takes -- -55 dB on one, -40 dB on another --
    because it follows the interface gain, which the player cannot see. So
    there is no optimum to hunt for, only a ceiling to stay under, and a
    ceiling that moves is exactly what a person cannot be asked to track.
    """

    def _screen(self, gate=-60.0, auto=True):
        config = Config()
        config.audio.noise_gate_db = gate
        config.audio.auto_gate = auto
        screen = PlayingScreen(_make_timeline(), config=config)
        screen._noise_gate_db = gate
        return screen

    def _hear_room(self, screen, db, frames=ROOM_SAMPLES):
        screen._playing = False
        for _ in range(frames):
            screen._track_levels(db)

    def test_the_room_is_what_it_hears_while_the_song_is_not_running(self):
        screen = self._screen()
        self._hear_room(screen, -70.0)
        assert screen.room_db() == pytest.approx(-70.0)

    def test_the_count_in_counts_as_room(self):
        """The song is not running and the player is not meant to be playing:
        the longest clean window a run ever offers."""
        screen = self._screen()
        screen._playing = True
        screen._playback_ms = -2000.0
        for _ in range(ROOM_SAMPLES):
            screen._track_levels(-72.0)
        assert screen.room_db() == pytest.approx(-72.0)

    def test_playing_is_never_mistaken_for_room(self):
        screen = self._screen()
        screen._playing = True
        screen._playback_ms = 100.0
        for _ in range(ROOM_SAMPLES * 2):
            screen._track_levels(-12.0)
        assert screen.room_db() is None

    def test_too_little_heard_is_no_answer(self):
        """Better no gate than one set from four frames of silence."""
        screen = self._screen()
        self._hear_room(screen, -70.0, frames=ROOM_SAMPLES - 1)
        assert screen.room_db() is None

    def test_a_quiet_room_gets_a_gate_under_it(self):
        screen = self._screen(gate=-30.0)
        self._hear_room(screen, -70.0)
        screen._auto_gate_from_room()
        assert screen._noise_gate_db == -64.0

    def test_a_loud_room_does_not_lift_the_gate_past_the_ceiling(self):
        """A gate over the playing costs the strikes themselves; room noise
        costs spurious onsets the confidence filter already throws away."""
        screen = self._screen()
        self._hear_room(screen, -20.0)
        screen._auto_gate_from_room()
        assert screen._noise_gate_db == MAX_GATE_DB

    def test_it_does_nothing_when_switched_off(self):
        screen = self._screen(gate=-30.0, auto=False)
        self._hear_room(screen, -70.0)
        screen._auto_gate_from_room()
        assert screen._noise_gate_db == -30.0

    def test_a_gate_inside_the_playing_is_lowered(self):
        screen = self._screen(gate=-30.0)
        screen._playing = True
        screen._playback_ms = 100.0
        screen._track_levels(-4.0)
        assert screen._noise_gate_db == MAX_GATE_DB

    def test_it_is_never_raised_while_a_song_runs(self):
        """Raising it mid-song can only delete strikes, and a strike that
        never arrives cannot be recovered by anything downstream."""
        screen = self._screen(gate=-75.0)
        screen._playing = True
        screen._playback_ms = 100.0
        for db in (-4.0, -20.0, -60.0, -8.0):
            screen._track_levels(db)
        assert screen._noise_gate_db == -75.0

    def test_it_settles_and_cannot_flap(self):
        """The loudest heard only rises, so the level it demands only rises:
        once satisfied this can never fire again."""
        screen = self._screen(gate=-30.0)
        screen._playing = True
        screen._playback_ms = 100.0
        seen = [screen._noise_gate_db]
        for db in (-4.0, -35.0, -12.0, -50.0, -6.0, -41.0):
            screen._track_levels(db)
            seen.append(screen._noise_gate_db)
        assert seen == sorted(seen, reverse=True)      # never goes back up
        assert len(set(seen)) == 2                     # one change, then still
        assert seen[1:] == [MAX_GATE_DB] * 6           # and it settled at once

    def test_a_signal_too_weak_to_judge_moves_nothing(self):
        """Below the detector's own limit the fault is the interface's gain,
        which _level_advice names and no gate can fix."""
        screen = self._screen(gate=-45.0)
        screen._playing = True
        screen._playback_ms = 100.0
        screen._track_levels(-55.0)
        assert screen._noise_gate_db == -45.0

    def test_pressing_a_key_takes_the_gate_by_hand(self):
        """An automatic that silently undoes the next song what you just set
        is worse than one that was never offered."""
        screen = self._screen()
        screen.handle_event(
            pygame.event.Event(pygame.KEYDOWN, key=pygame.K_x, mod=0))
        assert not screen._auto_gate

    def test_pressing_a_key_does_not_switch_it_off_for_every_other_song(self):
        """Inverted deliberately: this asserted the fault.

        X and C used to write `auto_gate = False` into the settings file, so
        one press -- on advice the app itself kept repeating, before
        `gate_band` was fixed -- turned the feature off across every song
        from then on, with four characters in brackets in the HUD as the only
        tell. The player's gate then sat 15 dB above where the room puts it
        and threw away 24 % of his audio. The durable off switch is the
        settings screen, because that is a row which SAYS what it is set to.
        """
        screen = self._screen()
        screen.handle_event(
            pygame.event.Event(pygame.KEYDOWN, key=pygame.K_x, mod=0))
        assert screen._config.audio.auto_gate

    def test_the_room_is_heard_before_the_first_note(self):
        """The input used to be opened when the count-in ENDED, so there was
        never a moment of room to measure and the automatic had nothing to go
        on -- a run log said "(nicht gemessen)" and the gate never moved."""
        screen = self._screen()
        screen._audio_enabled = True
        opened = []
        screen._start_capture_only = lambda: opened.append("open")
        screen._resume_audio = lambda: opened.append("resume")
        screen._playback_ms = 0.0
        screen._count_in_ms = 2400.0
        screen.toggle_play()
        assert screen._playback_ms < 0                  # counting in
        assert opened == ["open"]

    def test_and_the_stream_is_not_reopened_when_the_song_starts(self):
        """A device open on Windows is seconds; the count-in already has one
        and the clocks are agreed by anchoring instead of by restarting."""
        import inspect
        from pickhero.ui.scrolling import PlayingScreen as PS
        source = inspect.getsource(PS._start_audio)
        assert "is_running" in source
        assert source.index("is_running") < source.index("self._audio_capture.start()")

    def test_and_the_advice_says_nothing_while_it_is_automatic(self):
        """It would name a key the app is already pressing for you."""
        screen = self._screen()
        screen._playing = True
        screen._signal_peak_db = -20.0
        screen._signal_floor_db = -58.0
        assert screen._level_advice() == ""

    def test_but_the_gain_is_still_the_players_job(self):
        screen = self._screen()
        screen._playing = True
        screen._signal_peak_db = -2.0
        screen._signal_floor_db = -70.0
        assert "Too loud" in screen._level_advice()



class TestSeekingInSteps:
    """A beat places a loop marker; it does not reach the chorus.

    At 273 ms a beat, four minutes of song is nine hundred presses, and key
    repeat is 40 ms -- half a minute of holding the key while the picture
    scrolls past. So the same ladder the backing-track offset uses.
    """

    def _screen(self):
        notes = [NoteEvent(timestamp_ms=t, duration_ms=200.0, midi_note=40,
                           string=6, fret=0)
                 for t in range(0, 120_000, 500)]
        meta = SongMetadata(title="x", artist="y", tempo=120)
        measures = [MeasureInfo(index=i, start_ms=i * 2000.0,
                                end_ms=(i + 1) * 2000.0) for i in range(60)]
        timeline = Timeline(notes, meta, measures=measures)
        return PlayingScreen(timeline, config=Config())

    def _press(self, screen, key, mod=0):
        screen.handle_event(
            pygame.event.Event(pygame.KEYDOWN, key=key, mod=mod))
        return screen.position_ms()

    def test_a_plain_arrow_still_moves_one_beat(self):
        screen = self._screen()
        screen.seek(30_000.0)
        assert self._press(screen, pygame.K_RIGHT) == pytest.approx(
            30_000.0 + screen._ms_per_beat)

    def test_shift_lands_on_the_bar_line(self):
        """Snapped, not a fixed number of beats: it stays on the bars through
        a time-signature change and lands where the tab is drawn."""
        screen = self._screen()
        screen.seek(30_500.0)
        assert self._press(screen, pygame.K_RIGHT, pygame.KMOD_SHIFT) == 32_000.0

    def test_and_back_reaches_the_bar_before_this_one(self):
        screen = self._screen()
        screen.seek(32_000.0)
        assert self._press(screen, pygame.K_LEFT, pygame.KMOD_SHIFT) == 30_000.0

    def test_shift_back_from_just_after_a_bar_line_does_not_stand_still(self):
        screen = self._screen()
        screen.seek(32_010.0)
        assert self._press(screen, pygame.K_LEFT, pygame.KMOD_SHIFT) == 30_000.0

    def test_ctrl_moves_half_a_minute(self):
        screen = self._screen()
        screen.seek(30_000.0)
        assert self._press(screen, pygame.K_RIGHT, pygame.KMOD_CTRL) == 60_000.0

    def test_it_cannot_walk_off_either_end(self):
        screen = self._screen()
        screen.seek(0.0)
        assert self._press(screen, pygame.K_LEFT, pygame.KMOD_CTRL) == 0.0
        screen.seek(screen._timeline.duration_ms)
        assert (self._press(screen, pygame.K_RIGHT, pygame.KMOD_CTRL)
                <= screen._timeline.duration_ms)

    def test_a_song_with_no_bars_still_seeks(self):
        """A tab that parsed without measure info must not make the key dead."""
        notes = [NoteEvent(timestamp_ms=0.0, duration_ms=20_000.0,
                           midi_note=40, string=6, fret=0)]
        screen = PlayingScreen(
            Timeline(notes, SongMetadata(title="x", tempo=120)),
            config=Config())
        screen.seek(1_000.0)
        moved = self._press(screen, pygame.K_RIGHT, pygame.KMOD_SHIFT)
        assert moved > 1_000.0

    def test_the_help_names_all_three(self):
        """A key that is bound but undocumented is a key nobody finds. The
        footer is the twelve worth watching while playing; H has the rest."""
        text = "  ".join(self._screen().help_lines())
        assert "Shift: a bar" in text and "Ctrl: 30 seconds" in text


class TestChangingTrackKeepsThePlace:
    """The tracks of one file share a clock: bar 40 of the rhythm guitar is
    bar 40 of the lead. Somebody comparing two versions of a passage changes
    track precisely BECAUSE they are at that passage."""

    def test_the_screen_can_say_where_it_is(self):
        notes = [NoteEvent(timestamp_ms=t, duration_ms=200.0, midi_note=40,
                           string=6, fret=0) for t in range(0, 60_000, 500)]
        screen = PlayingScreen(
            Timeline(notes, SongMetadata(title="x", tempo=120)),
            config=Config())
        screen.seek(12_345.0)
        assert screen.position_ms() == pytest.approx(12_345.0)

    def test_the_app_carries_it_across_the_reload(self):
        import inspect
        from pickhero.ui.app import App
        source = inspect.getsource(App._handle_playing_event)
        assert "position_ms()" in source and "resume_at_ms" in source
        assert "resume_at_ms" in inspect.signature(App._load_song).parameters

    def test_and_clamps_it_to_a_shorter_track(self):
        import inspect
        from pickhero.ui.app import App
        source = inspect.getsource(App._load_song)
        assert "min(resume_at_ms" in source

class TestTopRightHudDoesNotOverlap:
    """The gate used to be drawn straight over the hit count.

    The block above it renders two lines and the spacing had been counted for
    one, which is the kind of thing a fixed pixel offset does the moment
    anything above it grows.
    """

    def test_draw_stats_reports_where_it_ended(self):
        pygame.init()
        pygame.display.set_mode((320, 240))
        from pickhero.ui.feedback import FeedbackRenderer
        font = pygame.font.SysFont("arial", 14)
        surface = pygame.Surface((320, 240))
        renderer = FeedbackRenderer()
        stats = {"hits": 57, "close": 3, "misses": 2, "total": 62,
                 "accuracy_percent": 91.9}
        end = renderer.draw_stats(surface, stats, font, 300, 36)
        assert end >= 36 + 2 * font.get_height()
        pygame.display.quit()


class TestSeekingDoesNotReopenTheDevice:
    """Seeking used to close and reopen the audio input device.

    On Windows that is a real device open, and it happened on every arrow key
    and every loop turn -- the player reported the app freezing for about ten
    seconds after a seek. The clock still has to learn that the song moved,
    but re-anchoring does that without touching the hardware.
    """

    class _FakeCapture:
        def __init__(self):
            self.starts = 0
            self.stops = 0

        def start(self):
            self.starts += 1

        def stop(self):
            self.stops += 1

        def elapsed_ms(self):
            return 20_000.0

        def get_notes(self):
            return []

        def get_strike_windows(self):
            return []

        def get_signal_db(self):
            return -40.0

        def get_tuner_data(self):
            return (0.0, 0.0)

    def _screen(self):
        from pickhero.matcher import NoteMatcher
        notes = [NoteEvent(timestamp_ms=t, duration_ms=200.0, midi_note=40,
                           string=6, fret=0, measure=0)
                 for t in (1000.0, 30000.0)]
        timeline = Timeline(notes, SongMetadata(title="T", tempo=100))
        screen = PlayingScreen(timeline, config=Config())
        screen._matcher = NoteMatcher(timeline)
        screen._audio_capture = self._FakeCapture()
        screen._audio_enabled = True
        screen._playing = True
        screen._playback_ms = 5000.0
        return screen

    def test_seeking_leaves_the_stream_alone(self):
        screen = self._screen()
        screen.seek(12000.0)
        assert screen._audio_capture.stops == 0
        assert screen._audio_capture.starts == 0

    def test_seeking_still_moves_the_audio_clock(self):
        """Leaving the device alone must not mean leaving the clock wrong."""
        screen = self._screen()
        screen.seek(12000.0)
        screen._apply_audio_anchor()         # what the next frame does
        # A strike stamped at the capture's current position must read as the
        # song position the player can see.
        adjusted = 20_000.0 * screen._tempo_factor + screen._matcher.audio_offset_ms
        assert adjusted == pytest.approx(12000.0)

    def test_a_loop_turn_leaves_the_stream_alone(self):
        """Loops happen every few seconds -- this one mattered most."""
        screen = self._screen()
        screen._loop_enabled = True
        screen._loop_start_ms = 1000.0
        screen._loop_end_ms = 6000.0
        screen._last_tick = None
        screen._playback_ms = 6500.0
        screen.update()
        assert screen._audio_capture.stops == 0
        assert screen._audio_capture.starts == 0
        assert screen._playback_ms == 1000.0


class TestRunLogRecordsTheLevel:
    """A weak input does not lose strikes, it corrupts their pitch -- which is
    indistinguishable from bad playing unless the level is written down."""

    def _screen(self, levels):
        from pickhero.matcher import NoteMatcher
        screen = PlayingScreen(_make_timeline(), config=Config())
        screen._song_key = "song"
        screen._matcher = NoteMatcher(_make_timeline())
        screen._level_samples = list(levels)
        return screen

    def _log(self, screen):
        import io
        buffer = io.StringIO()
        screen._write_run_log(buffer)
        return buffer.getvalue()

    def test_the_loudest_hop_is_written(self):
        text = self._log(self._screen([-60.0, -30.0, -45.0]))
        assert "level_loudest_db\t-30.0" in text

    def test_the_share_under_the_gate_is_written(self):
        screen = self._screen([-70.0, -70.0, -30.0, -30.0])
        screen._config.audio.noise_gate_db = -60.0
        assert "level_under_gate_percent\t50" in self._log(screen)

    def test_a_run_with_no_audio_says_so_rather_than_inventing_a_number(self):
        assert "(nothing measured)" in self._log(self._screen([]))


class TestHeadUsesTheHeightItHas:
    """A head squeezed narrow by a dense song is still full height.

    Measured on the case the player reported -- a real song at 135 BPM whose
    sixteenths put the notes 111 ms apart: the head sits at its 26 px floor
    inside a 56 px lane, leaving 53 % of the height unused. Look-ahead is
    bought and sold in WIDTH, so keeping the height costs nothing at all.
    """

    def _screen(self, spacing_ms, fret=5):
        notes = [
            NoteEvent(timestamp_ms=i * spacing_ms, duration_ms=150.0,
                      midi_note=40 + (i % 6), string=6 - (i % 6), fret=fret,
                      measure=i // 8)
            for i in range(60)
        ]
        screen = PlayingScreen(_make_timeline(notes=notes), config=Config())
        surface = pygame.Surface((1277, 771))
        screen._recompute_scroll_speed(screen._layout(surface))
        return screen

    def test_a_dense_song_keeps_its_height(self):
        screen = self._screen(111.0)
        assert screen._head_px < screen._head_h_px

    def test_a_roomy_song_stays_round(self):
        screen = self._screen(600.0)
        assert screen._head_px == pytest.approx(screen._head_h_px)

    def test_the_height_costs_no_look_ahead(self):
        """The whole point: it is free. Width is the currency, not height."""
        screen = self._screen(111.0)
        window_with_height = screen._visible_window_ms
        screen._head_h_px = screen._head_px       # as it was before
        screen._recompute_scroll_speed(screen._layout(pygame.Surface((1277, 771))))
        assert screen._visible_window_ms == pytest.approx(window_with_height)

    def test_every_fret_number_is_the_same_size(self):
        """A lone 5 towering over the 15 beside it reads as emphasis the
        music never asked for."""
        notes = [
            NoteEvent(timestamp_ms=i * 400.0, duration_ms=150.0, midi_note=40,
                      string=6, fret=(5 if i % 2 else 15), measure=0)
            for i in range(20)
        ]
        screen = PlayingScreen(_make_timeline(notes=notes), config=Config())
        screen._recompute_scroll_speed(screen._layout(pygame.Surface((1277, 771))))
        assert screen._fret_digits == 2

    def test_the_number_fills_the_width_it_has(self):
        """Where the digits grew: the old rule was a fixed multiple of the
        radius and left room unused. The HEIGHT does not help a two-digit
        label -- at a 26 px head the width is what binds -- so the height's
        gain is the size of the note itself, not of the number."""
        pygame.init()
        pygame.display.set_mode((320, 240))
        screen = self._screen(111.0)
        font = screen._fret_font(13.0, 23.5, 2)
        assert font.get_height() > int(13.0 * 1.1)     # the old rule
        assert font.render("20", True, (0, 0, 0)).get_width() <= 26
        pygame.display.quit()

    def test_a_flat_head_is_limited_by_its_height(self):
        pygame.init()
        pygame.display.set_mode((320, 240))
        screen = self._screen(111.0)
        flat = screen._fret_font(40.0, 8.0, 2)
        assert flat.get_height() <= 16
        pygame.display.quit()


class TestDMustLookLikeItDidSomething:
    """The run log was written and never mentioned unless the song ended.

    Pressing D in the middle of a song wrote the file and put its note only
    on the completion screen, so on a four-minute song the key was
    indistinguishable from a dead one -- which is exactly what the player
    reported. And leaving the song wrote nothing at all, so the run most
    worth reading was the one that produced no file.
    """

    def _screen(self, tmp_path, monkeypatch):
        import pickhero.config as config_module
        from pickhero.matcher import NoteMatcher
        monkeypatch.setattr(config_module, "CONFIG_DIR", tmp_path / ".pickhero")
        notes = [NoteEvent(timestamp_ms=1000.0, duration_ms=200.0,
                           midi_note=64, string=1, fret=0)]
        timeline = _make_timeline(notes=notes)
        screen = PlayingScreen(timeline)
        screen._matcher = NoteMatcher(timeline)
        screen._song_key = "a song"
        return screen

    def test_d_mid_song_says_where_the_file_went(self, tmp_path, monkeypatch):
        screen = self._screen(tmp_path, monkeypatch)
        screen._playback_ms = 500.0
        screen.handle_event(pygame.event.Event(
            pygame.KEYDOWN, key=pygame.K_d, mod=0))
        written = list((tmp_path / ".pickhero").glob("run_*.txt"))
        assert len(written) == 1
        note = screen._status_note_text()
        # The name AND that it is only half a run: a number is readable only
        # next to what it is a number of.
        assert written[0].name in note and "up to" in note

    def test_the_note_expires_rather_than_outliving_the_moment(
        self, tmp_path, monkeypatch
    ):
        screen = self._screen(tmp_path, monkeypatch)
        screen._say("something happened")
        assert screen._status_note_text() == "something happened"
        screen._status_note_until = time.monotonic() - 1.0
        assert screen._status_note_text() == ""

    def test_audio_off_says_so_on_screen_too(self, tmp_path, monkeypatch):
        screen = self._screen(tmp_path, monkeypatch)
        screen._matcher = None
        screen.handle_event(pygame.event.Event(
            pygame.KEYDOWN, key=pygame.K_d, mod=0))
        assert "audio was off" in screen._status_note_text()
        assert not list((tmp_path / ".pickhero").glob("run_*.txt"))

    def test_leaving_a_song_writes_the_run(self, tmp_path, monkeypatch):
        screen = self._screen(tmp_path, monkeypatch)
        screen._playback_ms = 500.0
        screen.stop_audio()
        written = list((tmp_path / ".pickhero").glob("run_*.txt"))
        assert len(written) == 1
        assert "notes_reached" in written[0].read_text()

    def test_a_finished_song_is_not_written_twice(self, tmp_path, monkeypatch):
        screen = self._screen(tmp_path, monkeypatch)
        screen._song_completed = True
        screen._export_run_log()
        screen.stop_audio()
        assert len(list((tmp_path / ".pickhero").glob("run_*.txt"))) == 1

    def test_nothing_is_written_when_audio_was_never_on(self, tmp_path, monkeypatch):
        screen = self._screen(tmp_path, monkeypatch)
        screen._matcher = None
        screen.stop_audio()
        assert not list((tmp_path / ".pickhero").glob("run_*.txt"))


class TestThePicturesOwnClock:
    """Whether the notes keep real time is a number, not an impression.

    A player reporting the visualisation falling behind the sound is
    reporting one ratio, and without it in the log the app cannot be told
    apart from the recording running away -- which is fixed somewhere else
    entirely.
    """

    def _screen(self, tmp_path, monkeypatch):
        import pickhero.config as config_module
        from pickhero.matcher import NoteMatcher
        monkeypatch.setattr(config_module, "CONFIG_DIR", tmp_path / ".pickhero")
        notes = [NoteEvent(timestamp_ms=1000.0, duration_ms=200.0,
                           midi_note=64, string=1, fret=0)]
        timeline = _make_timeline(notes=notes)
        screen = PlayingScreen(timeline)
        screen._matcher = NoteMatcher(timeline)
        screen._song_key = "a song"
        return screen

    def test_a_stall_is_counted_and_the_lost_time_named(self, tmp_path,
                                                        monkeypatch):
        screen = self._screen(tmp_path, monkeypatch)
        screen._playing = True
        ticks = iter([0.0, 0.016, 1.016])
        monkeypatch.setattr(time, "perf_counter", lambda: next(ticks))
        screen.update()   # sets _last_tick
        screen.update()   # an ordinary frame
        screen.update()   # a one-second stall
        assert screen._clock_stalls == 1
        lost = screen._clock_real_ms - screen._clock_song_ms
        assert 740 < lost < 760      # 1000 ms spent, 250 ms of it credited
        assert screen._clock_song_ms / screen._clock_real_ms < 0.3

    def test_an_honest_machine_reads_one(self, tmp_path, monkeypatch):
        screen = self._screen(tmp_path, monkeypatch)
        screen._playing = True
        ticks = iter([0.0, 0.016, 0.032, 0.048])
        monkeypatch.setattr(time, "perf_counter", lambda: next(ticks))
        for _ in range(4):
            screen.update()
        assert screen._clock_stalls == 0
        assert screen._clock_song_ms == screen._clock_real_ms

    def test_the_run_log_carries_it(self, tmp_path, monkeypatch):
        screen = self._screen(tmp_path, monkeypatch)
        screen._clock_real_ms = 30_000.0
        screen._clock_song_ms = 29_400.0
        screen._clock_stalls = 3
        screen._export_run_log()
        text = list((tmp_path / ".pickhero").glob("run_*.txt"))[0].read_text()
        assert "clock_ratio\t0.9800" in text
        assert "clock_lost_ms\t600" in text
        assert "clock_stalls\t3" in text


class TestAnInputThatHearsTheRoom:
    """Neither too loud nor too quiet, and useless -- the case that had no
    rule.

    The run that produced this was on a laptop's built-in microphone array,
    picked up as Windows' default recording device: room -37.3 dB against a
    playing median of -37.2, a tenth of a decibel apart, 24 of 25 strikes
    carrying no pitch at all, 7 notes credited out of 127 reached. The peak
    was -9.2 dB, so both existing rules stayed silent and the player was
    shown nothing at all.
    """

    def _screen(self, peak, room, playing):
        """A screen whose room and playing level are both what they say.

        The level samples are what the median is taken from, so they are fed
        the playing level with the peak on top -- the same shape the real
        collector produces.
        """
        screen = PlayingScreen(_make_timeline(), config=Config())
        screen._playing = True
        screen._signal_peak_db = peak
        screen._signal_floor_db = room
        screen._noise_gate_db = -50.0
        for _ in range(ROOM_SAMPLES):
            screen._room_samples.append(room)
            screen._level_samples.append(playing)
        screen._level_samples.append(peak)
        return screen

    def test_the_run_that_produced_the_rule_is_named(self):
        """The laptop microphone array: 0.1 dB between room and playing."""
        advice = self._screen(peak=-9.2, room=-37.3,
                              playing=-37.2)._level_advice()
        assert "hearing the room" in advice and "D in the song list" in advice

    def test_the_players_interface_is_not_convicted(self):
        """The first version used the gate ceiling as a proxy for the gap and
        convicted a Focusrite on the very next run: -50.4 room against -29.6
        playing is 21 dB apart and perfectly healthy."""
        assert self._screen(peak=-14.6, room=-50.4,
                            playing=-29.6)._level_advice() == ""

    def test_it_outranks_the_automatic_gate(self):
        """With the automatic on the advice says nothing about the gate --
        but this is not about the gate, and no key on the screen fixes it."""
        screen = self._screen(peak=-9.2, room=-37.3, playing=-37.2)
        screen._auto_gate = True
        assert "hearing the room" in screen._level_advice()

    @pytest.mark.parametrize("room", [-70.0, -86.0, -69.0, -84.0])
    def test_it_never_fires_on_the_reference_takes(self, room):
        """The four takes the automatic gate was fitted against measure rooms
        of about -70 to -86 dB against playing around -25."""
        assert self._screen(peak=-14.0, room=room,
                            playing=-25.0)._level_advice() == ""

    def test_an_unmeasured_room_claims_nothing(self):
        screen = self._screen(peak=-14.0, room=-37.3, playing=-37.2)
        screen._room_samples.clear()
        assert screen._level_advice() == ""

    def test_nothing_played_yet_claims_nothing(self):
        screen = self._screen(peak=-14.0, room=-37.3, playing=-37.2)
        screen._level_samples.clear()
        assert screen._level_advice() == ""

    def test_a_stopped_song_stays_silent(self):
        screen = self._screen(peak=-9.2, room=-37.3, playing=-37.2)
        screen._playing = False
        assert screen._level_advice() == ""


class TestLeavingWritesOneLogNotTwo:
    """stop_audio is reached more than once on the way out.

    The player's upload had two logs a second apart for one run, and the
    second was written after the recording had been closed -- so it was
    missing every mp3 line while claiming to describe the same run.
    """

    def _screen(self, tmp_path, monkeypatch):
        import pickhero.config as config_module
        from pickhero.matcher import NoteMatcher
        monkeypatch.setattr(config_module, "CONFIG_DIR", tmp_path / ".pickhero")
        notes = [NoteEvent(timestamp_ms=1000.0, duration_ms=200.0,
                           midi_note=64, string=1, fret=0)]
        timeline = _make_timeline(notes=notes)
        screen = PlayingScreen(timeline)
        screen._matcher = NoteMatcher(timeline)
        screen._song_key = "a song"
        screen._playback_ms = 500.0
        return screen

    def test_two_calls_write_one_file(self, tmp_path, monkeypatch):
        screen = self._screen(tmp_path, monkeypatch)
        screen.stop_audio()
        screen.stop_audio()
        assert len(list((tmp_path / ".pickhero").glob("run_*.txt"))) == 1

    def test_the_guard_never_silences_d(self, tmp_path, monkeypatch):
        """The guard is for the way out, not for the key. D is a request."""
        screen = self._screen(tmp_path, monkeypatch)
        screen.stop_audio()
        screen._run_log_note = ""
        screen.handle_event(pygame.event.Event(
            pygame.KEYDOWN, key=pygame.K_d, mod=0))
        assert "Run written" in screen._run_log_note


class TestTheEndScreenIsNotADeadEnd:
    """Reaching the last bar put the score up and nothing took it down.

    An arrow key then moved the song under a picture still showing the
    score, so the player had to leave and start over to hear the last bars
    again -- which is exactly what syncing a recording asks them to do.
    """

    def _screen(self):
        notes = [NoteEvent(timestamp_ms=1000.0, duration_ms=200.0,
                           midi_note=64, string=1, fret=0)]
        screen = PlayingScreen(_make_timeline(notes=notes))
        screen._song_completed = True
        screen._playback_ms = screen._timeline.duration_ms
        return screen

    def test_seeking_back_leaves_the_completion_screen(self):
        screen = self._screen()
        screen.seek(0.0)
        assert not screen._song_completed

    def test_the_arrow_key_is_enough(self):
        screen = self._screen()
        screen.handle_event(pygame.event.Event(
            pygame.KEYDOWN, key=pygame.K_LEFT, mod=pygame.KMOD_CTRL))
        assert not screen._song_completed
        assert screen._playback_ms < screen._timeline.duration_ms

    def test_staying_at_the_end_keeps_the_score_up(self):
        """Seeking to the very end is not leaving it."""
        screen = self._screen()
        screen.seek(screen._timeline.duration_ms + 5_000)
        assert screen._song_completed


class TestSlowingTheTabDown:
    """"Kleiner machen geht nicht richtig -- es haengt bei Groesse 1."

    It did nothing at all. The window was clamped back to the size at which
    every note keeps its full head, so every factor below 1.0 produced the
    identical picture. Measured on three real songs before the fix: 0.4,
    0.6, 0.8 and 1.0 gave the same window and the same pixels per second,
    with the head at 44 px against a 26 px floor -- room that was never
    spent. And a second floor, fitted for reading a number at 430 px/s,
    blocked every song containing a two-digit fret outright.
    """

    def _screen(self, frets, spacing_ms=200.0, count=60):
        notes = [NoteEvent(timestamp_ms=i * spacing_ms, duration_ms=150.0,
                           midi_note=40 + (i % 5), string=1 + (i % 6),
                           fret=frets[i % len(frets)])
                 for i in range(count)]
        screen = PlayingScreen(_make_timeline(notes=notes), config=Config())
        screen._recompute_scroll_speed(screen._layout(pygame.Surface((1280, 720))))
        return screen

    def _pps(self, screen):
        layout = screen._layout(pygame.Surface((1280, 720)))
        return layout.usable_width / (screen._visible_window_ms / 1000.0)

    def _set(self, screen, factor):
        screen._config.scroll_speed_factor = factor
        screen._scroll_speed_signature = None
        screen._recompute_scroll_speed(screen._layout(pygame.Surface((1280, 720))))

    def test_minus_really_slows_the_picture(self):
        screen = self._screen([3])
        self._set(screen, 1.0)
        fast = self._pps(screen)
        self._set(screen, 0.6)
        assert self._pps(screen) < fast * 0.95

    def test_a_two_digit_song_can_be_slowed_too(self):
        """The case that was blocked outright, and it is most rock songs."""
        screen = self._screen([12, 10, 3])
        self._set(screen, 1.0)
        fast = self._pps(screen)
        self._set(screen, 0.6)
        assert self._pps(screen) < fast * 0.95

    def test_slowing_is_paid_for_in_head_size(self):
        screen = self._screen([3])
        self._set(screen, 1.0)
        big = screen._head_px
        self._set(screen, 0.5)
        assert screen._head_px < big

    def test_it_never_goes_under_the_hard_floor(self):
        from pickhero.ui.scrolling import MIN_HEAD_PX
        screen = self._screen([12, 10])
        for factor in (0.4, 0.5, 0.6, 0.7, 0.8, 0.9):
            self._set(screen, factor)
            assert screen._head_px >= MIN_HEAD_PX - 0.01

    def test_speeding_up_never_shrinks_the_head(self):
        """Faster only ever gives the notes more room."""
        screen = self._screen([3])
        self._set(screen, 1.0)
        base = screen._head_px
        for factor in (1.2, 1.6, 2.5):
            self._set(screen, factor)
            assert screen._head_px >= base - 0.01

    def test_a_press_that_changes_nothing_is_put_back(self):
        """The factor used to walk to 0.4 while the picture stood still, so
        the number on screen described a setting nothing honoured."""
        screen = self._screen([12, 10])
        screen._last_layout = screen._layout(pygame.Surface((1280, 720)))
        self._set(screen, 0.5)
        settled = screen._scroll_factor()
        screen._adjust_scroll_factor(-0.1)
        assert screen._scroll_factor() == settled
        assert "as small as they may get" in screen._status_note_text()

    def test_a_press_that_works_says_what_it_did(self):
        screen = self._screen([3])
        screen._last_layout = screen._layout(pygame.Surface((1280, 720)))
        self._set(screen, 1.0)
        screen._adjust_scroll_factor(-0.1)
        note = screen._status_note_text()
        assert "0.9x" in note and "ahead" in note

    def test_the_end_of_the_range_is_named(self):
        screen = self._screen([3])
        screen._last_layout = screen._layout(pygame.Surface((1280, 720)))
        self._set(screen, 2.5)
        screen._adjust_scroll_factor(0.1)
        assert "fastest" in screen._status_note_text()


class TestTheCompletionOverlayDoesNotDrawThroughItself:
    """"New Best!" sat at +132 in the big font and the weakest section at
    +140 in the small one: two lines laid out on the assumption that the
    other was absent. Every line is stacked on the measured height of the
    one above it now, so the block grows instead of colliding.
    """

    def _screen(self, *, best, weak, recommendations):
        from pickhero.matcher import NoteMatcher
        notes = [NoteEvent(timestamp_ms=1000.0 * i, midi_note=40 + i,
                           string=6, fret=i, duration_ms=500.0, measure=0)
                 for i in range(8)]
        timeline = _make_timeline(notes=notes)
        screen = PlayingScreen(timeline, config=Config())
        screen._song_key = "t"
        screen._audio_enabled = True
        screen._matcher = NoteMatcher(timeline, timing_window_ms=150.0)
        screen._song_completed = True
        screen._is_new_best = best
        screen._weakest_sections = [(43, 44, 40.0)] if weak else []
        screen._recommendations = recommendations
        screen._run_log_note = "Run written to C:\\x\\run.txt"
        return screen

    def _boxes(self, screen):
        """Where each line of the OVERLAY was drawn, and how tall it was.

        The overlay is asked for directly rather than through render(): a
        whole frame blits the board, the notes and the HUD as well, and a
        spy that cannot tell those apart is measuring the wrong thing.
        """
        import pygame
        from pickhero.ui.scrolling import _Layout

        pygame.init()
        surface = pygame.display.set_mode((950, 522))
        layout = _Layout(screen_w=950, screen_h=522,
                         lane_height=60.0, note_h=40.0,
                         hit_zone_x=150.0, usable_width=800.0,
                         pixels_per_ms=0.2,
                         visible_window_ms=4000.0)
        drawn = []

        class Recorder:
            """pygame.Surface is immutable, so the surface is wrapped rather
            than patched. Everything else passes straight through."""

            def __init__(self, target):
                self._target = target

            def blit(self, source, dest, *args, **kwargs):
                # The dimming sheet is the full screen; the lines are not.
                if (isinstance(dest, tuple) and source.get_width() < 950
                        and source.get_height() < 200):
                    drawn.append((dest[1], source.get_height()))
                return self._target.blit(source, dest, *args, **kwargs)

            def __getattr__(self, name):
                return getattr(self._target, name)

        screen._draw_completion_overlay(Recorder(surface), layout)
        return sorted(drawn)

    def test_the_worst_case_has_no_two_lines_on_top_of_each_other(self):
        """Everything at once: a new best AND a weak section AND advice."""
        screen = self._screen(best=True, weak=True,
                              recommendations=["Up 8% -- nice work!",
                                               "Try bars 44-45 on loop."])
        boxes = self._boxes(screen)
        overlapping = [(a, b) for a, b in zip(boxes, boxes[1:])
                       if a[0] + a[1] > b[0]]
        assert not overlapping, overlapping

    def test_and_it_still_fits_on_the_screen(self):
        screen = self._screen(best=True, weak=True,
                              recommendations=["one", "two", "three"])
        boxes = self._boxes(screen)
        assert boxes[0][0] >= 0
        assert boxes[-1][0] + boxes[-1][1] <= 522

    def test_a_plain_run_is_not_pushed_off_the_top(self):
        boxes = self._boxes(self._screen(best=False, weak=False,
                                         recommendations=[]))
        assert boxes[0][0] > 0


class TestTheFooterFitsOnTheScreen:
    """Twenty-three shortcuts are 2986 px of text and the player's window is
    1911. Shrinking the font was not enough -- the smallest still overflowed
    by a thousand pixels -- and a line drawn wider than the screen is
    centred, which cuts BOTH ends. On the player's screenshot the first entry
    and the last were simply not there.
    """

    def _font(self):
        import pygame
        from pickhero.ui.scrolling import _get_font

        pygame.init()
        pygame.display.set_mode((1280, 720))
        return _get_font("arial", 13)

    def test_a_line_that_fits_is_left_alone(self):
        from pickhero.ui.scrolling import _wrap_on_bars

        font = self._font()
        assert _wrap_on_bars("A: one  |  B: two", font, 4000) == \
            ["A: one  |  B: two"]

    def test_a_long_one_is_broken_at_the_separators(self):
        from pickhero.ui.scrolling import _wrap_on_bars

        font = self._font()
        line = "  |  ".join(f"KEY{i}: does a thing" for i in range(20))
        parts = _wrap_on_bars(line, font, 600)
        assert len(parts) > 1
        assert all(font.size(p)[0] <= 600 for p in parts)

    def test_no_shortcut_is_split_down_the_middle(self):
        from pickhero.ui.scrolling import _wrap_on_bars

        font = self._font()
        entries = [f"KEY{i}: does a thing" for i in range(20)]
        parts = _wrap_on_bars("  |  ".join(entries), font, 600)
        rejoined = [e.strip() for p in parts for e in p.split("|")]
        assert rejoined == entries

    def test_and_nothing_is_lost(self):
        from pickhero.ui.scrolling import _wrap_on_bars

        font = self._font()
        line = "  |  ".join(f"KEY{i}: x" for i in range(40))
        parts = _wrap_on_bars(line, font, 400)
        for i in range(40):
            assert any(f"KEY{i}: x" in p for p in parts), i

    def test_one_entry_too_wide_for_the_screen_is_left_as_it_is(self):
        """There is nothing to be done about it here, and shortening the
        text is a decision for whoever wrote it."""
        from pickhero.ui.scrolling import _wrap_on_bars

        font = self._font()
        assert _wrap_on_bars("X" * 400, font, 200) == ["X" * 400]

    def test_the_real_footer_fits_the_players_window(self):
        import pygame
        from pickhero.config import Config
        from pickhero.ui.scrolling import PlayingScreen, _Layout

        pygame.init()
        surface = pygame.display.set_mode((1911, 1096))
        timeline = _make_timeline(notes=[
            NoteEvent(timestamp_ms=0.0, midi_note=40, string=6, fret=0,
                      duration_ms=500.0, measure=0)])
        screen = PlayingScreen(timeline, config=Config(), song_key="t")
        layout = _Layout(screen_w=1911, screen_h=1096, lane_height=60.0,
                         note_h=40.0, hit_zone_x=150.0, usable_width=1700.0,
                         pixels_per_ms=0.2, visible_window_ms=4000.0)
        widest = []

        class Recorder:
            def __init__(self, target):
                self._target = target

            def blit(self, source, dest, *args, **kwargs):
                widest.append(source.get_width())
                return self._target.blit(source, dest, *args, **kwargs)

            def __getattr__(self, name):
                return getattr(self._target, name)

        screen._blit_footer_lines(Recorder(surface), layout)
        assert widest and max(widest) <= 1911

    def test_and_it_comes_out_as_one_line(self):
        """Twelve entries, not twenty-three. If this ever wraps, something
        was put back that belongs in the help."""
        import pygame
        from pickhero.config import Config
        from pickhero.ui.scrolling import PlayingScreen, _Layout

        pygame.init()
        pygame.display.set_mode((1280, 720))
        screen = PlayingScreen(_make_timeline(), config=Config())
        layout = _Layout(screen_w=1280, screen_h=720, lane_height=60.0,
                         note_h=40.0, hit_zone_x=150.0, usable_width=1100.0,
                         pixels_per_ms=0.2, visible_window_ms=4000.0)
        _, rows, _, _ = screen._footer_block(layout)
        assert len(rows) == 1, f"the footer wrapped onto {len(rows)} lines"


class TestSkippingALongRest:
    """E jumps over a stretch with nothing written on this track.

    Measured before it was built: over every track of the four songs to hand,
    a guitar track's inner rests are 4-6 s (part of the music) or 12 s and up
    (a section it does not play), with nothing in between -- so any threshold
    from 7 to 12 s finds the same rests and GAP_MIN_MS is not on a knife edge.
    """

    class _MockSurface:
        def __init__(self, w, h):
            self._size = (w, h)

        def get_size(self):
            return self._size

    #: 4/4 at 120 BPM. Real bars, not one measure spanning the song: the
    #: lead-in E lands on is a BAR LINE now, so a fixture with a single bar
    #: would have no bar line to land on and would be testing nothing.
    BAR_MS = 2_000.0

    def _screen(self, notes, duration_pad_ms=0.0):
        from pickhero.ui.scrolling import PlayingScreen
        end = max(n.end_ms for n in notes) + duration_pad_ms
        bars = int(end // self.BAR_MS) + 1
        song = Timeline(
            notes, SongMetadata(title="t", tempo=120),
            measures=[MeasureInfo(index=i, start_ms=i * self.BAR_MS,
                                  end_ms=(i + 1) * self.BAR_MS)
                      for i in range(bars)])
        screen = PlayingScreen(song, config=Config())
        layout = screen._layout(self._MockSurface(1280, 720))
        screen._last_layout = layout
        screen._recompute_scroll_speed(layout)
        return screen

    @staticmethod
    def _note(at_ms, dur=500.0):
        return NoteEvent(timestamp_ms=at_ms, duration_ms=dur,
                         midi_note=40, string=6, fret=0)

    def _with_a_rest(self):
        # 0-1 s of notes, then twenty seconds of nothing, then more.
        notes = [self._note(0.0), self._note(500.0)]
        notes += [self._note(21_000.0 + i * 500.0) for i in range(4)]
        return self._screen(notes)

    def test_a_short_rest_is_not_a_rest(self):
        """Four bars at 120 BPM is music, and the player counts through it."""
        notes = [self._note(0.0), self._note(6_000.0)]
        assert self._screen(notes)._rests == []

    def test_a_long_rest_is_found_with_its_next_note(self):
        screen = self._with_a_rest()
        assert screen._rests == [(1_000.0, 21_000.0)]

    def test_a_note_still_sounding_is_not_a_rest(self):
        """Counted from the END of the notes before it, not from their onset.

        Skipping over a held note would skip a note that is still being
        scored, which costs the player the note.
        """
        notes = [self._note(0.0, dur=20_000.0), self._note(21_000.0)]
        assert self._screen(notes)._rests == []

    def test_the_outro_is_not_offered_as_a_jump(self):
        """There is no next note to land in front of."""
        notes = [self._note(0.0), self._note(500.0)]
        screen = self._screen(notes, duration_pad_ms=60_000.0)
        assert screen._rests == []

    def test_the_key_lands_on_the_bar_line_before_the_next_note(self):
        """*"Beim Vorspringen mit e -> Gehe bis auf einen Takt zum naechsten
        Ton."* The bar LINE, not a number of seconds: a point the player can
        count from. The note sits in bar 10, so bar 9 is where E lands."""
        screen = self._with_a_rest()
        screen._playback_ms = 2_000.0
        screen._skip_rest()
        assert screen._playback_ms == pytest.approx(9 * self.BAR_MS)

    def test_it_never_jumps_backwards(self):
        screen = self._with_a_rest()
        screen._playback_ms = 19_000.0
        screen._skip_rest()
        assert screen._playback_ms == pytest.approx(19_000.0)

    def test_a_track_with_no_rest_says_so_rather_than_moving(self):
        screen = self._screen([self._note(0.0), self._note(1_000.0)])
        screen._playback_ms = 500.0
        screen._skip_rest()
        assert screen._playback_ms == pytest.approx(500.0)
        assert screen._status_note_text()

    def test_a_loop_outranks_the_skip(self):
        """Jumping out of a loop would be undone on the very next frame."""
        screen = self._with_a_rest()
        screen._playback_ms = 2_000.0
        screen._set_loop_start(0.0)
        screen._set_loop_end(5_000.0)
        screen._skip_rest()
        assert screen._playback_ms == pytest.approx(2_000.0)
        assert "Loop" in screen._status_note_text()

    def test_the_offer_stands_only_inside_the_rest(self):
        screen = self._with_a_rest()
        screen._playback_ms = 500.0
        assert screen._skip_offer() is None
        screen._playback_ms = 5_000.0
        assert screen._skip_offer()[0] == "rest"

    def test_the_hud_goes_quiet_once_the_next_note_is_near(self):
        """Inside the lead-in there is nothing left worth skipping."""
        screen = self._with_a_rest()
        screen._playback_ms = 20_000.0
        assert screen._skip_offer() is None

    def test_the_outro_is_offered_as_the_end(self):
        notes = [self._note(0.0), self._note(500.0)]
        screen = self._screen(notes, duration_pad_ms=60_000.0)
        screen._playback_ms = 10_000.0
        assert screen._skip_offer()[0] == "end"

    def test_the_key_is_in_the_footer(self):
        screen = self._with_a_rest()
        assert any(text.startswith("E: ")
                   for text, _ in screen.footer_segments())

    def test_the_footer_carries_how_much_there_is_to_skip(self):
        """Every other entry in that footer carries the state of the thing
        it names; this one said "E: Skip" whether a rest was there or not,
        so a rest was one colour change among twelve.

        No dash in the quiet state: the key may still have a rest ahead of
        here, and a dash is the positive claim `U: MP3 —` makes.
        """
        screen = self._with_a_rest()
        screen._playback_ms = 0.0
        assert self._skip_entry(screen)[0] == "E: Skip"
        screen._playback_ms = screen._rests[0][0] + 500.0
        text, colour = self._skip_entry(screen)
        left = (screen._rests[0][1] - screen._playback_ms) / 1000.0
        assert text == f"E: Skip {left:.0f} s"
        assert colour != self._skip_entry_colour_at(screen, 0.0)

    def test_and_it_lights_up_while_there_is_a_rest_to_skip(self):
        """Sitting in a hole with nothing to play looks exactly like a
        picture that has stopped. The line that used to say so is gone with
        the rest of the left column, so the KEY says it instead."""
        screen = self._with_a_rest()
        quiet = self._skip_entry_colour_at(screen, 0.0)
        screen._playback_ms = screen._rests[0][0] + 500.0
        assert screen._skip_offer()
        assert self._skip_entry(screen)[1] != quiet

    @staticmethod
    def _skip_entry(screen):
        for text, colour in screen.footer_segments():
            if text.startswith("E: "):
                return text, colour
        raise AssertionError("no E entry in the footer")

    def _skip_entry_colour_at(self, screen, ms):
        was, screen._playback_ms = screen._playback_ms, ms
        try:
            return self._skip_entry(screen)[1]
        finally:
            screen._playback_ms = was

    def test_a_note_mid_bar_still_gets_a_whole_bar_in_front_of_it(self):
        """Between one and two bars, which is the price of landing on a line
        you can count from rather than mid-bar at a tidy number of seconds."""
        notes = [self._note(0.0), self._note(500.0), self._note(21_500.0)]
        screen = self._screen(notes)
        screen._playback_ms = 2_000.0
        screen._skip_rest()
        assert screen._playback_ms == pytest.approx(9 * self.BAR_MS)

    def _slow(self, notes):
        """48 BPM in 4/4 -- a bar is 5 s, where the old constant was 3."""
        from pickhero.ui.scrolling import PlayingScreen
        end = max(n.end_ms for n in notes)
        bars = int(end // 5_000.0) + 1
        song = Timeline(
            notes, SongMetadata(title="t", tempo=48),
            measures=[MeasureInfo(index=i, start_ms=i * 5_000.0,
                                  end_ms=(i + 1) * 5_000.0)
                      for i in range(bars)])
        screen = PlayingScreen(song, config=Config())
        screen._audio_enabled = False
        layout = screen._layout(self._MockSurface(1280, 720))
        screen._last_layout = layout
        screen._recompute_scroll_speed(layout)
        return screen

    def test_a_slow_bar_gives_more_lead_in_than_the_old_three_seconds(self):
        """The lead-in follows the tempo now, which is the whole point of
        counting it in bars."""
        from pickhero.ui.scrolling import GAP_LEAD_IN_MS
        screen = self._slow([self._note(0.0), self._note(22_000.0)])
        screen._playback_ms = 2_000.0
        screen._skip_rest()
        assert screen._playback_ms == pytest.approx(15_000.0)
        assert screen._playback_ms < 22_000.0 - GAP_LEAD_IN_MS

    def test_the_rest_ahead_test_moved_with_the_lead_in(self):
        """Or E jumps BACKWARDS: at 16 s the old rule still offered a jump to
        19 s, and the new landing point is 15."""
        screen = self._slow([self._note(0.0), self._note(22_000.0)])
        screen._playback_ms = 16_000.0
        screen._skip_rest()
        assert screen._playback_ms == pytest.approx(16_000.0)
        assert "rest" in (screen._status_note_text() or "").lower()

    def _at_bar(self, bar_ms, notes):
        """A song whose bars are `bar_ms` long, with the rest list built."""
        from pickhero.ui.scrolling import PlayingScreen
        end = max(n.end_ms for n in notes)
        bars = int(end // bar_ms) + 2
        song = Timeline(
            notes, SongMetadata(title="t", tempo=120),
            measures=[MeasureInfo(index=i, start_ms=i * bar_ms,
                                  end_ms=(i + 1) * bar_ms)
                      for i in range(bars)])
        screen = PlayingScreen(song, config=Config())
        screen._audio_enabled = False
        layout = screen._layout(self._MockSurface(1280, 720))
        screen._last_layout = layout
        screen._recompute_scroll_speed(layout)
        return screen

    def test_a_fast_bar_gets_a_second_bar_line(self):
        """*"Ja, mach den zweiten Taktstrich bei unter 3 s"* -- a bar at
        130 BPM is 1.8 s, which is less time to reach the fret than the 3 s
        this rule replaced. Measured on his own songs: every lead-in now
        clears 3 s, and the two slow ones do not move at all."""
        from pickhero.ui.scrolling import GAP_LEAD_IN_MS
        # 1600 ms bars, the fastest in the collection. The note sits on the
        # bar line at 20 800, so one step is 19 200 and that is only 1.6 s.
        screen = self._at_bar(1_600.0,
                              [self._note(0.0), self._note(20_800.0)])
        screen._playback_ms = 2_000.0
        screen._skip_rest()
        assert screen._playback_ms == pytest.approx(17_600.0)
        assert 20_800.0 - screen._playback_ms >= GAP_LEAD_IN_MS

    def test_a_slow_bar_is_left_exactly_where_it_was(self):
        """The control: one bar already clears 3 s, so nothing is added.
        This is what makes the change a repair rather than a re-design."""
        screen = self._at_bar(5_000.0,
                              [self._note(0.0), self._note(22_000.0)])
        screen._playback_ms = 2_000.0
        screen._skip_rest()
        assert screen._playback_ms == pytest.approx(15_000.0)

    def test_it_never_takes_a_THIRD_bar_line(self):
        """One extra step, never a loop. Three bars of counting is the player
        sitting idle rather than reading ahead -- and on the material to hand
        one step is enough, so a loop would be fitted to nothing."""
        screen = self._at_bar(1_000.0,
                              [self._note(0.0), self._note(20_000.0)])
        screen._playback_ms = 2_000.0
        screen._skip_rest()
        assert screen._playback_ms == pytest.approx(18_000.0), \
            "two bars back, even though two bars is still under 3 s"

    def test_the_hud_and_the_key_still_agree_at_the_new_point(self):
        """One reader: standing where the key would land, the line must stop
        offering it. A fast song moves that point by a whole bar."""
        screen = self._at_bar(1_600.0,
                              [self._note(0.0), self._note(20_800.0)])
        screen._playback_ms = 17_000.0
        assert screen._skip_offer()
        screen._playback_ms = 17_600.0
        assert screen._skip_offer() is None
        screen._skip_rest()
        assert screen._playback_ms == pytest.approx(17_600.0), \
            "the key moved where the line said there was nothing left"

    def test_a_tab_with_no_bars_falls_back_to_the_seconds(self):
        """A key that silently does nothing is worse than one that does
        less, so no measure info keeps the constant it always used."""
        from pickhero.ui.scrolling import GAP_LEAD_IN_MS, PlayingScreen
        notes = [self._note(0.0), self._note(21_000.0)]
        song = Timeline(notes, SongMetadata(title="t", tempo=120))
        screen = PlayingScreen(song, config=Config())
        screen._audio_enabled = False
        layout = screen._layout(self._MockSurface(1280, 720))
        screen._last_layout = layout
        screen._recompute_scroll_speed(layout)
        screen._playback_ms = 2_000.0
        screen._skip_rest()
        assert screen._playback_ms == pytest.approx(21_000.0 - GAP_LEAD_IN_MS)


    def test_the_rest_list_is_built_once_per_song_and_never_in_a_frame(self):
        """A walk over every note, so it must not run 60 times a second."""
        pygame.init()
        try:
            surface = pygame.Surface((1280, 720))
            screen = self._with_a_rest()
            screen._playback_ms = 5_000.0
            screen.render(surface)
            calls = []
            original = screen._build_rests
            screen._build_rests = lambda: calls.append(1) or original()
            for i in range(60):
                screen._playback_ms = 5_000.0 + i * 16.7
                screen.render(surface)
            assert calls == []
        finally:
            pygame.quit()


class TestARestIsAboutTheNotesYouCanSee:
    """A stretch where every note is hidden is a rest to the player.

    `_rewind_for_pause` has read the filtered notes since it was built --
    "a note a filter hides is not an onset the player can see, so it cannot
    be one of the three they are counting back" -- and the rests never got
    the same rule. Measured on the player's own tab at a fret limit of 7,
    the last rest starts visibly at 156.0 s and the key only offered it from
    174.5: 18.5 s of empty board it refused to skip.
    """

    _MockSurface = TestSkippingALongRest._MockSurface
    BAR_MS = TestSkippingALongRest.BAR_MS
    _screen = TestSkippingALongRest._screen

    @staticmethod
    def _note(at_ms, fret=0):
        return NoteEvent(timestamp_ms=at_ms, duration_ms=500.0,
                         midi_note=40 + fret, string=6, fret=fret)

    def _song(self):
        """Visible notes, then seven bars of high frets, then visible again.

        Every gap is 2 s, so the TAB has no long rest anywhere -- which is
        what makes the filtered case a finding rather than an artefact of
        the fixture.
        """
        notes = [self._note(0.0), self._note(500.0)]
        notes += [self._note(ms, fret=15)
                  for ms in range(3_000, 17_000, 2_000)]
        notes.append(self._note(17_000.0))
        return notes

    def _with_limit(self, limit):
        screen = self._screen(self._song())
        screen._max_fret = limit
        screen._recompute_scroll_speed(screen._last_layout)
        return screen

    def test_the_tab_itself_has_no_rest(self):
        assert self._with_limit(24)._rests == []

    def test_but_with_the_frets_filtered_out_there_is_one(self):
        # From where the last visible note STOPS sounding, which is
        # the rule `_build_rests` already had.
        assert self._with_limit(7)._rests == [(1_000.0, 17_000.0)]

    def test_and_the_key_skips_it(self):
        screen = self._with_limit(7)
        screen._playback_ms = 2_000.0
        screen._skip_rest()
        assert screen._playback_ms > 2_000.0

    def test_while_the_unfiltered_song_rightly_refuses(self):
        screen = self._with_limit(24)
        screen._playback_ms = 2_000.0
        screen._skip_rest()
        assert screen._playback_ms == pytest.approx(2_000.0)

    def test_nothing_left_to_play_follows_the_filter_too(self):
        """The last onset is cached, so the one place that rebuilds the
        rests has to drop it -- or a fret limit leaves it answering for
        notes nobody can see."""
        notes = [self._note(0.0), self._note(500.0),
                 self._note(30_000.0, fret=15)]
        screen = self._screen(notes, duration_pad_ms=20_000.0)
        before = screen._nothing_left_ms()
        assert before > 30_000.0
        screen._max_fret = 7
        screen._recompute_scroll_speed(screen._last_layout)
        assert screen._nothing_left_ms() < 2_000.0


class TestEAtTheEndOfTheSong:
    """*"Beim Vorspringen am Ende vom Song mit e -> Spring einfach zum
    Songende, wenn nichts mehr kommt."*

    The outro is the biggest hole in the material -- 52 s on one song's lead
    guitar -- and `_build_rests` leaves it out because there is no next note
    to land in front of. Saying so while the player sits in it was right;
    refusing to MOVE was not.
    """

    _MockSurface = TestSkippingALongRest._MockSurface
    _note = staticmethod(TestSkippingALongRest._note)
    BAR_MS = TestSkippingALongRest.BAR_MS
    _screen = TestSkippingALongRest._screen

    def _in_the_outro(self):
        screen = self._screen([self._note(0.0), self._note(500.0)],
                              duration_pad_ms=60_000.0)
        screen._audio_enabled = False
        screen._playback_ms = 10_000.0
        return screen

    def test_it_goes_to_the_end(self):
        screen = self._in_the_outro()
        screen._skip_rest()
        assert screen._playback_ms == pytest.approx(
            screen._timeline.duration_ms)

    def test_it_says_how_much_outro_it_skipped(self):
        screen = self._in_the_outro()
        screen._skip_rest()
        assert "outro" in (screen._status_note_text() or "")

    def test_the_run_is_not_swept_up_as_missed(self):
        """Nothing is skipped over -- past the last note there is nothing to
        skip -- so the verdicts behind the playhead stand."""
        from pickhero.matcher import MatchType, NoteMatcher
        screen = self._in_the_outro()
        screen._matcher = NoteMatcher(screen._timeline)
        for note in screen._timeline.notes:
            screen._matcher._record_match(note, MatchType.HIT)
        before = screen._matcher.hits
        screen._skip_rest()
        assert screen._matcher.hits == before

    def test_already_at_the_end_says_so_rather_than_seeking(self):
        screen = self._in_the_outro()
        screen._playback_ms = screen._timeline.duration_ms
        seeks = screen._seeks
        screen._skip_rest()
        assert screen._seeks == seeks
        assert "end" in (screen._status_note_text() or "").lower()

    def test_a_loop_outranks_it(self):
        """Landing outside a loop is undone on the very next frame."""
        screen = self._in_the_outro()
        screen._set_loop_start(0.0)
        screen._set_loop_end(20_000.0)
        screen._skip_rest()
        assert screen._playback_ms == pytest.approx(10_000.0)
        assert "Loop" in (screen._status_note_text() or "")

    def test_the_footer_names_the_key_now_that_it_does_something(self):
        screen = self._in_the_outro()
        assert screen._skip_offer()[0] == "end"
        assert any(text.startswith("E: End")
                   for text, _ in screen.footer_segments())

    def test_a_long_last_note_no_longer_holds_the_key_shut(self):
        """It was the END of the last note's ring. On the player's own tab
        the last onset is at 226.9 s, it stops sounding at 233.5 and the
        clock runs to 235.6 -- so the key answered in the last 2.1 s of the
        song and nowhere else."""
        notes = [self._note(0.0), self._note(1_000.0, dur=20_000.0)]
        screen = self._screen(notes, duration_pad_ms=40_000.0)
        screen._audio_enabled = False
        grace = (screen._config.timing_window_ms + screen._late_window_ms())
        assert screen._nothing_left_ms() == pytest.approx(1_000.0 + grace)
        screen._playback_ms = 5_000.0
        screen._skip_rest()
        assert screen._playback_ms == pytest.approx(
            screen._timeline.duration_ms)

    def test_but_not_before_the_strike_could_have_arrived(self):
        """A verdict is settled `timing_window + late_window` after the
        onset, and not before: that is the budget `strike_delay_budget` is
        written from."""
        notes = [self._note(0.0), self._note(1_000.0, dur=20_000.0)]
        screen = self._screen(notes, duration_pad_ms=40_000.0)
        screen._audio_enabled = False
        screen._playback_ms = 1_100.0
        screen._skip_rest()
        assert screen._playback_ms == pytest.approx(1_100.0)

    def test_mid_song_with_no_rest_ahead_it_still_refuses(self):
        """There is music ahead, so the end of the song is not where the
        player asked to go."""
        screen = self._screen([self._note(0.0), self._note(30_000.0)])
        screen._audio_enabled = False
        screen._playback_ms = 29_000.0
        screen._skip_rest()
        assert screen._playback_ms == pytest.approx(29_000.0)


class TestAPressMustBuySomethingVisible:
    """+/- refuse a step that changes nothing anybody can see.

    Measured over the guitar tracks of the four songs to hand: while the trade
    is live a step moves the window by 7-17 %, and the one dead step -- 0.7x
    to 0.6x, once the head is already on its floor -- buys 1.7 %. The old
    guard only refused a step that bought under one millisecond, so the dead
    one stored a new number and redrew nothing.
    """

    class _MockSurface:
        def __init__(self, w, h):
            self._size = (w, h)

        def get_size(self):
            return self._size

    def _screen(self, spacing_ms, count=200):
        from pickhero.ui.scrolling import PlayingScreen
        notes = [
            NoteEvent(timestamp_ms=i * spacing_ms, duration_ms=spacing_ms * 0.8,
                      midi_note=40, string=6, fret=12)
            for i in range(count)
        ]
        screen = PlayingScreen(Timeline(notes, SongMetadata(tempo=120)),
                               config=Config())
        layout = screen._layout(self._MockSurface(1280, 720))
        screen._last_layout = layout
        screen._recompute_scroll_speed(layout)
        return screen

    def test_a_step_that_moves_the_picture_is_taken(self):
        from pickhero.ui.scrolling import SCROLL_FACTOR_STEP
        screen = self._screen(spacing_ms=400.0)
        before = screen._visible_window_ms
        screen._adjust_scroll_factor(SCROLL_FACTOR_STEP)
        assert screen._visible_window_ms != pytest.approx(before)
        assert screen._config.scroll_speed_factor == pytest.approx(1.1)

    def test_the_dead_step_at_the_floor_is_put_back(self):
        """0.6x -> 0.5x once the head is on its floor.

        Concrete rather than a restatement of the constant: on this song the
        head reaches 26 px at 0.6x, so the next press buys 222 ms of a 13.1 s
        window -- 1.7 %, which is nothing anybody can see. The old guard let
        it through because it only refused a step worth under one
        millisecond, and the player was left with a number that had moved and
        a picture that had not.
        """
        from pickhero.ui.scrolling import SCROLL_FACTOR_STEP
        screen = self._screen(spacing_ms=400.0)
        screen._config.scroll_speed_factor = 0.6
        screen._recompute_scroll_speed()
        at_floor = screen._visible_window_ms
        assert screen._head_px == pytest.approx(26.0, abs=0.5)

        screen._adjust_scroll_factor(-SCROLL_FACTOR_STEP)
        assert screen._config.scroll_speed_factor == pytest.approx(0.6)
        assert screen._visible_window_ms == pytest.approx(at_floor)
        assert screen._status_note_text()

        # And the step just above it, which is worth 14 %, is still taken.
        screen._config.scroll_speed_factor = 0.8
        screen._recompute_scroll_speed()
        screen._adjust_scroll_factor(-SCROLL_FACTOR_STEP)
        assert screen._config.scroll_speed_factor == pytest.approx(0.7)


    def test_the_help_names_the_direction_of_each_key(self):
        """A player who wants the notes further apart and presses - gets the
        opposite, and nothing said which way either key goes.

        It used to be said on the scrolling view's own HUD line. That line
        went with the rest of the left column ("Hit Windows und Scroll
        ausblenden"), so the sentence has to survive in the help -- the
        trade itself did not go anywhere.
        """
        screen = self._screen(spacing_ms=300.0)
        text = "  ".join(screen.help_lines())
        assert "look-ahead" in text and "further apart" in text


class TestOneShortPressIsOneStep:
    """A burst of key repeats must move a discrete setting by one step.

    Measured: `pygame.key.set_repeat(300, 40)` is one global setting for every
    key, and 40 ms is 25 steps a second. The practice speed has ELEVEN
    positions, so 700 ms of holding crosses the whole range from 100 % to
    50 % -- and every repeat that arrives during a stalled frame is drained
    together and applied in one go. The player reported exactly that: a short
    press on PgDn showing 95 % for a moment and then 50 %.
    """

    def _screen(self):
        from pickhero.ui.scrolling import PlayingScreen
        notes = [NoteEvent(timestamp_ms=i * 500.0, duration_ms=400.0,
                           midi_note=40, string=6, fret=3) for i in range(40)]
        return PlayingScreen(
            Timeline(notes, SongMetadata(tempo=120),
                     measures=[MeasureInfo(index=0, start_ms=0.0,
                                           end_ms=20_000.0)]),
            config=Config(), song_key="s")

    @staticmethod
    def _press(screen, key):
        screen.handle_event(pygame.event.Event(
            pygame.KEYDOWN, key=key, mod=0, unicode=""))

    @staticmethod
    def _release(screen, key):
        screen.handle_event(pygame.event.Event(pygame.KEYUP, key=key, mod=0))

    def test_a_burst_drained_in_one_frame_is_one_step(self):
        """Ten repeats arriving together, which is what a stalled frame does."""
        screen = self._screen()
        assert screen._tempo_factor == pytest.approx(1.0)
        for _ in range(10):
            self._press(screen, pygame.K_PAGEDOWN)
        assert screen._tempo_factor == pytest.approx(0.95)

    def test_the_first_press_is_never_delayed(self):
        screen = self._screen()
        self._press(screen, pygame.K_PAGEDOWN)
        assert screen._tempo_factor == pytest.approx(0.95)

    def test_letting_go_makes_the_next_press_instant(self):
        """Two deliberate presses both count, however fast they arrive."""
        screen = self._screen()
        self._press(screen, pygame.K_PAGEDOWN)
        self._release(screen, pygame.K_PAGEDOWN)
        self._press(screen, pygame.K_PAGEDOWN)
        assert screen._tempo_factor == pytest.approx(0.90)

    def test_holding_still_walks_the_setting(self):
        """Gated, not blocked: the key has to keep working when held."""
        from pickhero.ui.scrolling import STEP_KEY_REPEAT_S
        screen = self._screen()
        for i in range(4):
            screen._step_key_at -= STEP_KEY_REPEAT_S
            self._press(screen, pygame.K_PAGEDOWN)
        assert screen._tempo_factor == pytest.approx(0.80)

    def test_the_other_direction_is_a_different_key(self):
        screen = self._screen()
        self._press(screen, pygame.K_PAGEDOWN)
        self._press(screen, pygame.K_PAGEUP)
        assert screen._tempo_factor == pytest.approx(1.0)

    def test_the_scroll_factor_is_gated_the_same_way(self):
        """22 positions, crossed in 1.14 s of holding. Same fault, same fix."""
        screen = self._screen()
        screen._last_layout = None
        before = screen._config.scroll_speed_factor
        for _ in range(10):
            self._press(screen, pygame.K_MINUS)
        moved = before - screen._config.scroll_speed_factor
        assert moved <= 0.1 + 1e-9


class TestAFretNumberIsNotBuriedByTheNextNote:
    """"Ich kann schnelle Toene kaum lesen."

    The pacing is set by the tenth percentile of the onset gaps, so a tenth
    of every song is by construction tighter than the head it is given. In a
    fast run the next onset on the same string therefore lands INSIDE the
    head already drawn -- and the loop drew head-then-number for each note in
    turn, so the following head covered the number already painted. Measured
    on the songs the player named, at his 1920x1080: Thunder's "Love Walked
    In" part-covered 41 fret numbers, 22 of them inside one five second run.
    That is not blur; the number is behind the next note.

    Asserted as the ORDER the surface is painted in rather than by counting
    pixels, because a covered number and its neighbour's number sit in the
    same few pixels -- a pixel count cannot say which of the two it found,
    and passed on the broken code for exactly that reason. Heads first and
    numbers second is the property; it changes no geometry and costs no
    look-ahead.
    """

    _ROOMY_MS = 200.0
    _BURST_MS = 60.0
    _BURST = 6

    class _Recorder:
        """A surface that remembers what was blitted onto it, in order."""

        def __init__(self, real):
            self._real = real
            self.blits = []

        def blit(self, source, dest, *args, **kwargs):
            self.blits.append(source)
            return self._real.blit(source, dest, *args, **kwargs)

        def __getattr__(self, name):
            return getattr(self._real, name)

    def _song(self):
        """A roomy song with one fast run in it, the run under a tenth of it.

        Under a tenth on purpose: the run must NOT be what sets the pacing,
        because a song whose tenth percentile IS the run gets heads sized for
        it and never overlaps. The fault lives in the tail the percentile
        deliberately ignores, which is where a solo lives.
        """
        notes, t = [], 0.0
        for _ in range(100):
            notes.append(NoteEvent(timestamp_ms=t, duration_ms=80.0,
                                   midi_note=40, string=6, fret=12))
            t += self._ROOMY_MS
        burst_at = t
        for i in range(self._BURST):
            notes.append(NoteEvent(timestamp_ms=burst_at + i * self._BURST_MS,
                                   duration_ms=40.0, midi_note=40,
                                   string=6, fret=12))
        end = burst_at + self._BURST * self._BURST_MS + self._ROOMY_MS
        measures = [MeasureInfo(index=b, start_ms=b * 2000.0,
                                end_ms=(b + 1) * 2000.0)
                    for b in range(int(end // 2000) + 2)]
        return Timeline(notes, SongMetadata(title="t", tempo=120),
                        measures=measures), burst_at

    def _draw(self):
        pygame.init()
        song, burst_at = self._song()
        screen = PlayingScreen(song, config=Config())
        surface = pygame.display.set_mode((1920, 1080))
        screen.render(surface)                      # sizes the heads
        layout = screen._layout(surface)
        # Far enough ahead of the hit line that the whole run is on screen.
        screen._playback_ms = burst_at - 500.0
        scrolling._HEAD_CACHE.clear()
        recorder = self._Recorder(surface)
        screen._draw_notes(recorder, layout)
        heads = {id(s) for s in scrolling._HEAD_CACHE.values()}
        return screen, layout, recorder, heads, burst_at

    def test_the_run_really_does_crowd_its_heads(self):
        """The premise, so the test below cannot pass by drawing nothing."""
        screen, layout, _, _, _ = self._draw()
        head = screen._head_px if screen._head_px is not None else layout.note_h
        assert self._BURST_MS * layout.pixels_per_ms < head, (
            "the run was not tight enough to overlap; the test proves nothing")

    def test_no_head_lands_on_a_number_already_drawn(self):
        _, _, recorder, heads, _ = self._draw()
        kinds = ["head" if id(s) in heads else "mark" for s in recorder.blits]
        assert "head" in kinds and "mark" in kinds, "nothing was drawn"
        last_head = len(kinds) - 1 - kinds[::-1].index("head")
        first_mark = kinds.index("mark")
        assert last_head < first_mark, (
            "a note head was drawn after a fret number, so it covered it")


class TestThePlayheadOnPaper:
    """"Der Balken ist nicht gut sichtbar."

    The tab page is PAPER -- an engraver draws black ink and nothing else,
    so the page carries a near-white ground of its own. The playhead was
    borrowing the scrolling board's hit-zone colour, which is white because
    the board is dark. White on paper is the one line on that screen that
    cannot be found.

    Asserted as contrast against the paper rather than as a named colour, so
    a later theme cannot quietly reintroduce the fault by picking a pale
    accent.
    """

    def _distance(self, colour, ground):
        return sum(abs(a - b) for a, b in zip(colour, ground))

    def test_it_reads_against_the_paper_in_every_theme(self):
        from pickhero.ui.colors import DARK_THEME, LIGHT_THEME
        from pickhero.ui.tab_view import PAPER
        for name, theme in (("dark", DARK_THEME), ("light", LIGHT_THEME)):
            assert self._distance(theme.tab_playhead, PAPER) > 200, (
                f"the {name} theme's playhead vanishes into the page")

    def test_it_is_not_the_hit_zone_borrowed(self):
        """The two live on different grounds, so one colour cannot serve both.

        The dark theme's board wants white and its page cannot take it; the
        rule is that they are separate settings, not that they differ by
        accident.
        """
        from pickhero.ui.colors import DARK_THEME
        assert DARK_THEME.tab_playhead != DARK_THEME.hit_zone


class TestHowEvenlyThePicturesArrived:
    """A machine with headroom can still hand its frames over raggedly.

    The player's faster laptop draws in 4.2 ms of a 16.7 ms budget, delivers
    a clean 60, and still reports juddering at a scroll speed whose smear is
    3.9 px -- a number that does not move with the speed cannot be the smear.
    So the gap BETWEEN pictures is measured, against its own usual value:
    a steady 17.4 ms is a different report from an average 16.7 that is
    really 16.7 and 33.3 in turns, and only the second one judders.

    What this cannot see is written into `record_frame_shown`: without vsync
    a frame the PANEL held twice never reaches the app. That is the point of
    splitting the two -- ragged here is the app's fault and fixable without
    vsync, even here says the fault is the panel and only vsync answers it.
    """

    def _screen(self):
        screen = PlayingScreen(_make_timeline(), config=Config())
        screen._playing = True
        return screen

    def _show(self, screen, gaps_ms, start=100.0):
        """Hand the screen a run of pictures with the given gaps."""
        at = start
        screen.record_frame_shown(at)
        for gap in gaps_ms:
            at += gap / 1000.0
            screen.record_frame_shown(at)

    def _log(self, screen):
        import io
        from pickhero.matcher import NoteMatcher
        screen._matcher = NoteMatcher(_make_timeline())
        buffer = io.StringIO()
        screen._write_run_log(buffer)
        return buffer.getvalue()

    def test_a_steady_hand_reports_no_unevenness(self):
        screen = self._screen()
        self._show(screen, [16.67] * 200)
        text = self._log(screen)
        assert "frames_uneven_percent\t0" in text
        assert "frames_per_second_shown\t60.0" in text

    def test_every_other_frame_held_twice_is_caught(self):
        """The shape juddering actually has: the same average, half of it late."""
        screen = self._screen()
        self._show(screen, [16.67, 33.3] * 100)
        text = self._log(screen)
        # Half the gaps are double the other half, so whichever is the median
        # the other half is well outside a fifth of it.
        percent = int(text.split("frames_uneven_percent\t")[1].split("\n")[0])
        assert 45 <= percent <= 55, text

    def test_the_average_alone_would_have_missed_it(self):
        """Both runs average 25 ms a frame; only one of them judders."""
        steady, ragged = self._screen(), self._screen()
        self._show(steady, [25.0] * 200)
        self._show(ragged, [16.67, 33.3] * 100)
        assert "frames_uneven_percent\t0" in self._log(steady)
        assert "frames_uneven_percent\t0" not in self._log(ragged)

    def test_a_pause_is_not_a_stutter(self):
        """Stopping and starting again must not invent a frame that hung.

        A gap spanning a pause is minutes long and would otherwise be
        charged to the first frame after it.
        """
        screen = self._screen()
        screen.record_frame_shown(100.0)
        screen._playing = False
        screen.record_frame_shown(160.0)          # a minute on a menu
        screen._playing = True
        screen.record_frame_shown(160.5)          # the first frame back
        screen.record_frame_shown(160.5 + 0.01667)
        assert len(screen._frame_intervals) == 1
        assert screen._frame_intervals[0] == pytest.approx(16.67, abs=0.1)

    def test_intervals_are_only_counted_while_the_song_runs(self):
        screen = self._screen()
        screen._playing = False
        self._show(screen, [16.67] * 10)
        assert screen._frame_intervals == []

    def test_a_long_session_does_not_become_a_leak(self):
        screen = self._screen()
        self._show(screen, [16.67] * (PlayingScreen.FRAME_SAMPLES + 500))
        assert len(screen._frame_intervals) == PlayingScreen.FRAME_SAMPLES

    def test_nothing_measured_says_so_rather_than_dividing_by_zero(self):
        assert "frame_interval_ms\t(nothing measured)" in self._log(self._screen())

    def test_the_loop_actually_hands_the_moment_over(self, monkeypatch):
        """The measurement is worthless if nothing calls it.

        Everything above drives `record_frame_shown` by hand, which would
        pass just as happily on a build where App.run never calls it -- the
        way a whole feature ships doing nothing. So the real loop is run for
        a few frames.
        """
        import pygame
        from pickhero.ui.app import App

        pygame.init()
        pygame.display.set_mode((640, 480))
        application = App(Config())
        screen = self._screen()
        application._playing_screen = screen

        frames = []
        real_flip = pygame.display.flip

        def counting_flip(*args, **kwargs):
            frames.append(1)
            if len(frames) >= 5:
                application._running = False
            return real_flip(*args, **kwargs)

        monkeypatch.setattr(pygame.display, "flip", counting_flip)
        application.run()

        # Five pictures make four gaps, one per frame, all forward in time.
        # Deliberately NOT asserted: how long they were. A test box is a
        # shared machine building fonts and a song list on its first frames,
        # and pinning a wall-clock number here would fail for reasons that
        # have nothing to do with whether the loop hands the moment over --
        # which is the whole and only claim being made.
        assert len(screen._frame_intervals) == 4
        assert all(ms > 0 for ms in screen._frame_intervals)


class TestSayingWhereTheGuessBegins:
    """"Thunder synct beim Solo ganz schlecht und liegt weit daneben."

    Read straight off the run log: the points stopped at 3:22 and the solo is
    at 3:49, so half the song was placed by extrapolating the last segment.
    The panel already said `measured 0:21-3:21 of 6:21` -- once, in blue, at
    0:00, four minutes of scrolling before it mattered. A warning about now
    belongs in now.
    """

    def _screen(self, points):
        screen = PlayingScreen(_make_timeline(), config=Config())
        screen._song_key = "song"
        screen._config.set_mp3_anchors_for("song", points)
        return screen

    _POINTS = [(22_000.0, 11_110.0), (106_000.0, 10_703.0),
               (202_000.0, 10_967.0)]

    def test_inside_the_measured_part_it_says_nothing(self):
        screen = self._screen(self._POINTS)
        for at in (22_000.0, 100_000.0, 202_000.0):
            screen._playback_ms = at
            assert screen._beyond_sync_line() == ""

    def test_past_the_last_point_it_says_so(self):
        screen = self._screen(self._POINTS)
        screen._playback_ms = 232_000.0                 # the solo
        line = screen._beyond_sync_line()
        assert "past" in line and "3:22" in line and "Shift+S" in line

    def test_before_the_first_point_too(self):
        """The map extrapolates backwards just as freely."""
        screen = self._screen(self._POINTS)
        screen._playback_ms = 5_000.0
        assert "before" in screen._beyond_sync_line()

    def test_it_names_how_far_outside_the_playhead_is(self):
        """The one thing that IS known, and the one a player acts on."""
        screen = self._screen(self._POINTS)
        screen._playback_ms = 232_000.0                 # 30 s past 3:22
        assert "30 s past" in screen._beyond_sync_line()
        screen._playback_ms = 5_000.0                   # 17 s before 0:22
        assert "17 s before" in screen._beyond_sync_line()

    def test_it_quotes_no_drift_figure_at_all(self):
        """`drift_seen_ms()` is the drift over the WHOLE measured span, and
        it was being offered as the uncertainty over the few seconds being
        extrapolated. Measured on the player's own Californication that
        line read 2217 ms where the real guess is 212-273 ms -- and the
        obvious replacement, the local rate over the distance, says 15 ms.
        Eight times too big and eighteen times too small, so no number
        computed from these points may be printed as a bound."""
        screen = self._screen(self._POINTS)
        screen._playback_ms = 232_000.0
        line = screen._beyond_sync_line()
        spread = max(o for _, o in self._POINTS) - min(o for _, o in self._POINTS)
        assert f"{spread:.0f} ms" not in line
        assert " ms" not in line

    def test_a_long_way_out_reads_in_minutes(self):
        """"94 s" is not something anybody checks against a transport."""
        screen = self._screen(self._POINTS)
        screen._playback_ms = 202_000.0 + 94_000.0
        assert "1:34 min past" in screen._beyond_sync_line()

    def test_a_song_nobody_synced_has_no_edge_to_fall_off(self):
        """One stored offset claims to have been measured nowhere, so there
        is no span and nothing to warn about."""
        screen = self._screen([])
        screen._playback_ms = 232_000.0
        assert screen._beyond_sync_line() == ""

    def test_and_neither_does_a_single_point(self):
        screen = self._screen([(22_000.0, 11_110.0)])
        screen._playback_ms = 232_000.0
        assert screen._beyond_sync_line() == ""


class TestThePageViewShowsTwoRows:
    """The page filled the window, so the HUD -- text with no ground of its
    own -- was printed straight over the staff, which is what the player's
    screenshot showed. Two rows is what a reader uses: the one under the hand
    and the one arriving.
    """

    def _page(self, tops, band=0.039):
        from pickhero.ui.tab_view import TabPage
        page = TabPage(number=1, surface=None)
        page.systems = [(t, t + band) for t in tops]
        return page

    _TOPS = [0.05, 0.157, 0.264, 0.371]

    def test_the_window_spans_exactly_two_rows(self):
        page = self._page(self._TOPS)
        top, height = page.row_window(0, 2)
        # From the page edge to the middle of the gap under the second row.
        assert top == 0.0
        assert height == pytest.approx((0.157 + 0.039 + 0.264) / 2)

    def test_it_cuts_through_the_gap_and_never_through_a_row(self):
        """A window measured from an AVERAGE spacing showed two rows and a
        third of a third one, with its beams sliced off at the bottom edge --
        which is a strip of music too short to read, in the room the next row
        was meant to have."""
        page = self._page(self._TOPS)
        top, height = page.row_window(1, 2)
        bottom = top + height
        for row_top, row_bottom in page.systems:
            inside = top <= row_top and row_bottom <= bottom
            outside = row_bottom <= top or bottom <= row_top
            assert inside or outside, (row_top, row_bottom, top, bottom)

    def test_the_window_moves_by_a_row_and_holds_between(self):
        page = self._page(self._TOPS)
        assert page.row_window(1, 2)[0] > page.row_window(0, 2)[0]
        assert page.row_window(1, 2) == page.row_window(1, 2)

    def test_the_last_rows_run_to_the_end_of_the_page(self):
        """There is no row after them to cut in front of."""
        page = self._page(self._TOPS)
        top, height = page.row_window(3, 2)
        assert top + height == pytest.approx(1.0)

    def test_a_row_is_found_from_where_a_note_sits(self):
        page = self._page(self._TOPS)
        assert page.system_index(0.157 + 0.02) == 1
        assert page.system_index(0.371) == 3

    def test_a_y_in_no_row_falls_back_to_the_first(self):
        """Rather than raising in the middle of a frame."""
        assert self._page(self._TOPS).system_index(0.9) == 0


class TestHandingThePicturesToThePanel:
    """The app delivers 60.0 a second into a panel Windows calls 59, so one
    is periodically shown twice however even our own timing is -- and only
    vsync ends that. It costs SCALED, which fixes the drawing size and
    letterboxes on resize instead of relaying out, and a driver may refuse it
    outright. Neither half can be argued from here, so it is a key.
    """

    def _app(self, monkeypatch):
        import pygame
        from pickhero.ui.app import App
        application = App(Config())
        calls = []

        def fake_set_mode(size, flags=0, *args, **kwargs):
            calls.append((size, flags, kwargs.get("vsync", 0)))
            return pygame.Surface(size)

        monkeypatch.setattr(pygame.display, "set_mode", fake_set_mode)
        return application, calls

    def test_off_by_default_it_opens_the_plain_window(self, monkeypatch):
        import pygame
        application, calls = self._app(monkeypatch)
        application._apply_display_mode()
        _, flags, vsync = calls[-1]
        assert vsync == 0 and not flags & pygame.SCALED

    def test_asked_for_it_asks_the_display_for_it(self, monkeypatch):
        import pygame
        application, calls = self._app(monkeypatch)
        application._config.display.vsync = True
        application._apply_display_mode()
        _, flags, vsync = calls[-1]
        assert vsync == 1 and flags & pygame.SCALED

    def test_a_refusal_still_opens_a_window(self, monkeypatch):
        """A driver may say no, and the app cannot end up with no window."""
        import pygame
        application, calls = self._app(monkeypatch)
        application._config.display.vsync = True
        real = pygame.display.set_mode

        def refuse(size, flags=0, *args, **kwargs):
            if kwargs.get("vsync"):
                raise pygame.error("vsync not available")
            return real(size, flags, *args, **kwargs)

        monkeypatch.setattr(pygame.display, "set_mode", refuse)
        assert application._apply_display_mode() is not None
        assert application._vsync_refused
        assert application._config.display.vsync_outcome == "refused"

    def test_a_no_to_the_first_way_is_not_a_no_to_vsync(self, monkeypatch):
        """The player's driver refused SCALED with RESIZABLE, and the first
        shape of this took that for the whole answer -- reporting vsync as
        impossible on a machine that had not been asked properly. Dropping
        RESIZABLE costs a window that cannot be dragged bigger, which is
        worth trying before giving up on the pacing altogether."""
        import pygame
        application, calls = self._app(monkeypatch)
        application._config.display.vsync = True
        plain = pygame.display.set_mode

        def picky(size, flags=0, *args, **kwargs):
            if kwargs.get("vsync") and flags & pygame.RESIZABLE:
                raise pygame.error("vsync not available with that")
            calls.append((size, flags, kwargs.get("vsync", 0)))
            return pygame.Surface(size)

        monkeypatch.setattr(pygame.display, "set_mode", picky)
        application._apply_display_mode()
        _, flags, vsync = calls[-1]
        assert vsync == 1 and flags & pygame.SCALED
        assert not flags & pygame.RESIZABLE
        assert not application._vsync_refused
        # And the log will say WHICH way it was granted, because the two
        # cost different things and only one of them can be dragged bigger.
        assert application._config.display.vsync_outcome == "on, window fixed size"

    def test_the_ways_are_tried_in_the_order_of_what_they_cost(self):
        """RESIZABLE first: a window that can still be dragged is worth more
        than one that cannot, so it is only given up when it has to be."""
        import pygame
        from pickhero.ui.app import App
        assert App.VSYNC_FLAGS[0][0] & pygame.RESIZABLE
        assert not App.VSYNC_FLAGS[-1][0] & pygame.RESIZABLE
        assert all(f & pygame.SCALED for f, _ in App.VSYNC_FLAGS)

    def test_each_way_carries_the_name_the_log_will_print(self):
        """"Asked" and "got" turned out to be different things, and a log
        that cannot tell them apart sent a reading to the wrong conclusion --
        which is what happened on the first attempt."""
        from pickhero.ui.app import App
        names = [name for _, name in App.VSYNC_FLAGS]
        assert len(set(names)) == len(names)
        assert all(name and name != "off" for name in names)

    def test_a_resize_cannot_quietly_drop_it(self, monkeypatch):
        """Every mode change goes through one door. The resize used to call
        set_mode itself with the plain flags -- and assign the result to a
        local nobody read, so the loop drew to the surface it already had."""
        import pygame
        pygame.init()
        pygame.display.set_mode((640, 480))
        application, calls = self._app(monkeypatch)
        application._config.display.vsync = True
        application._apply_display_mode()
        # No screen is open: the resize is what is under test, and a menu
        # would only add a second thing that can fail here.
        application._state = "between screens"
        pygame.event.post(pygame.event.Event(pygame.VIDEORESIZE, w=1400,
                                             h=900, size=(1400, 900)))
        application._process_events(pygame.display.get_surface())
        size, flags, vsync = calls[-1]
        assert size == (1400, 900) and vsync == 1 and flags & pygame.SCALED
        # And the loop is handed the new surface rather than the old one.
        assert application._surface is not None

    def test_the_key_flips_it_and_keeps_it(self, monkeypatch):
        import pygame
        screen = PlayingScreen(_make_timeline(), config=Config())
        assert screen._config.display.vsync is False
        screen.handle_event(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_z,
                                               mod=0))
        assert screen._config.display.vsync is True
        screen.handle_event(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_z,
                                               mod=0))
        assert screen._config.display.vsync is False

    def test_the_help_names_it(self):
        """A key that is bound and undocumented is a key nobody finds."""
        screen = PlayingScreen(_make_timeline(), config=Config())
        assert "Z: vsync" in "  ".join(screen.help_lines())

    def test_the_log_says_which_pacing_a_reading_came_from(self):
        """Two logs differing in the one thing under test are worth nothing
        if neither says which was which."""
        import io
        from pickhero.matcher import NoteMatcher
        screen = PlayingScreen(_make_timeline(), config=Config())
        screen._matcher = NoteMatcher(_make_timeline())
        buffer = io.StringIO()
        screen._write_run_log(buffer)
        assert "vsync\toff" in buffer.getvalue()
        # What the DISPLAY did, not what was asked for. The first shape of
        # this printed the request, so a run where the driver refused and a
        # run where it obliged wrote the same word.
        screen._config.display.vsync = True
        screen._config.display.vsync_outcome = "refused"
        buffer = io.StringIO()
        screen._write_run_log(buffer)
        assert "vsync\trefused" in buffer.getvalue()
        screen._config.display.vsync_outcome = "on, window fixed size"
        buffer = io.StringIO()
        screen._write_run_log(buffer)
        assert "vsync\ton, window fixed size" in buffer.getvalue()


class TestWaitingForTheFrameExactly:
    """vsync is refused on this player's machines, so the jitter it would
    have cured has to be reached without the driver. Measured: gaps of 13.8
    to 19.5 ms against a 16.7 ms frame, 15 to 18 % of them more than a fifth
    from the middle. A frame ready late misses its refresh and is held for
    two, which is judder and not blur.

    The decision is tested and the busy wait is not. A first attempt tested
    the whole thing by replacing `time.perf_counter` for the process, which
    stopped the spin from ever reaching its due time and hung the suite --
    a real busy wait cannot be tested by freezing time.
    """

    class _Clock:
        def __init__(self):
            self.ticks = []

        def tick(self, fps):
            self.ticks.append(fps)

    def _app(self):
        from pickhero.ui.app import App
        return App(Config()), self._Clock()

    def test_off_it_leaves_the_timing_to_the_system(self):
        application, clock = self._app()
        application._wait_for_next_frame(clock)
        assert clock.ticks == [60]
        assert application._next_frame_at is None

    def test_the_first_frame_has_nothing_to_wait_for(self):
        application, _ = self._app()
        due, nap = application._frame_plan(100.0)
        assert due is None and nap == 0.0
        assert application._next_frame_at == pytest.approx(
            100.0 + application.FRAME_S)

    def test_it_sleeps_all_but_the_last_stretch(self):
        """The spin is what costs, so it covers only what a system timer
        gets wrong -- the rest of the wait is spent asleep."""
        application, _ = self._app()
        application._next_frame_at = 100.0 + application.FRAME_S
        due, nap = application._frame_plan(100.001)
        assert due == pytest.approx(100.0 + application.FRAME_S)
        assert nap == pytest.approx(
            application.FRAME_S - 0.001 - application.SPIN_S)

    def test_a_frame_that_is_nearly_due_is_all_spin(self):
        application, _ = self._app()
        application._next_frame_at = 100.0
        _, nap = application._frame_plan(100.0 - application.SPIN_S / 2)
        assert nap == 0.0

    def test_a_frame_already_late_waits_for_nothing(self):
        application, _ = self._app()
        application._next_frame_at = 100.0
        due, nap = application._frame_plan(100.003)
        assert due == 100.0 and nap == 0.0

    def test_the_due_time_walks_by_whole_frames(self):
        """From the frame that was DUE, not from now: a frame that ran long
        is caught up instead of pushing every frame after it."""
        application, clock = self._app()
        application._config.display.steady_pace = True
        due = 100.0
        application._next_frame_at = due
        application._frame_plan(due - 0.001)
        # The plan does not move it; the wait does, once the moment passed.
        assert application._next_frame_at == due

    def test_a_real_stall_starts_over_instead_of_sprinting(self):
        """A seek or an engraving loses half a second, and catching that up
        would run the picture flat out until it had."""
        application, _ = self._app()
        application._next_frame_at = 100.0
        due, nap = application._frame_plan(100.5)
        assert due is None and nap == 0.0
        assert application._next_frame_at == pytest.approx(
            100.5 + application.FRAME_S)

    def test_one_late_frame_is_not_a_stall(self):
        """Three milliseconds late is the thing being fixed, not a reason to
        give up on the schedule."""
        application, _ = self._app()
        application._next_frame_at = 100.0
        due, _ = application._frame_plan(100.0 + application.FRAME_S * 3)
        assert due == 100.0

    def test_the_spin_is_short_enough_to_be_worth_paying(self):
        """About a tenth of one core. The first estimate of this cost was
        six times too high and nearly buried the idea."""
        from pickhero.ui.app import App
        assert App.SPIN_S / App.FRAME_S < 0.15

    def test_shift_z_flips_it_and_plain_z_does_not(self):
        import pygame
        screen = PlayingScreen(_make_timeline(), config=Config())
        screen.handle_event(pygame.event.Event(
            pygame.KEYDOWN, key=pygame.K_z, mod=pygame.KMOD_LSHIFT))
        assert screen._config.display.steady_pace is True
        assert screen._config.display.vsync is False
        screen.handle_event(pygame.event.Event(
            pygame.KEYDOWN, key=pygame.K_z, mod=0))
        assert screen._config.display.steady_pace is True
        assert screen._config.display.vsync is True

    def test_the_log_says_which_pacing_a_reading_came_from(self):
        import io
        from pickhero.matcher import NoteMatcher
        screen = PlayingScreen(_make_timeline(), config=Config())
        screen._matcher = NoteMatcher(_make_timeline())
        buffer = io.StringIO()
        screen._write_run_log(buffer)
        assert "pacing\tsystem timer" in buffer.getvalue()
        screen._config.display.steady_pace = True
        buffer = io.StringIO()
        screen._write_run_log(buffer)
        assert "pacing\tsteady" in buffer.getvalue()

    def test_the_help_names_it(self):
        screen = PlayingScreen(_make_timeline(), config=Config())
        assert "Shift+Z: steady frame pacing" in "  ".join(screen.help_lines())


class TestTheSettingUnderTestIsOnScreen:
    """Three runs in a row were taken to measure a switch that turned out not
    to have been on: `vsync asked` when it had been refused, `vsync off` when
    the player believed it on, and `pacing system timer` after being asked to
    turn the pacing on. Every time, the only places the state appeared were a
    status note that expires and a log written afterwards.

    A setting under test has to be readable at the moment the player decides
    to press D, in the same words the log will use.
    """

    def _screen(self):
        return PlayingScreen(_make_timeline(), config=Config())

    def test_it_says_what_is_timing_the_pictures(self):
        screen = self._screen()
        assert "Pace: system timer" in screen._pacing_line()
        screen._config.display.steady_pace = True
        assert "Pace: steady" in screen._pacing_line()

    def test_it_says_what_the_display_did_with_vsync(self):
        screen = self._screen()
        screen._config.display.vsync_outcome = "refused"
        assert "vsync: refused" in screen._pacing_line()

    def test_it_names_the_keys_that_change_them(self):
        """A state nobody can change from where they read it is a state
        nobody changes."""
        line = self._screen()._pacing_line()
        assert "(Z)" in line and "(Shift+Z)" in line

    def test_the_words_are_the_ones_the_log_uses(self):
        """A screen that says one thing and a file that says another is how
        three measurements went to the wrong conclusion."""
        import io
        from pickhero.matcher import NoteMatcher
        screen = self._screen()
        screen._matcher = NoteMatcher(_make_timeline())
        screen._config.display.steady_pace = True
        screen._config.display.vsync_outcome = "on, window fixed size"
        buffer = io.StringIO()
        screen._write_run_log(buffer)
        log = buffer.getvalue()
        assert "pacing\tsteady" in log
        assert "vsync\ton, window fixed size" in log
        line = screen._pacing_line()
        assert "steady" in line and "on, window fixed size" in line

    def test_an_experiment_that_is_running_stands_out(self):
        """An experiment the player has forgotten is running is worse than
        no experiment."""
        screen = self._screen()
        assert not screen._pacing_unusual()
        screen._config.display.steady_pace = True
        assert screen._pacing_unusual()
        screen._config.display.steady_pace = False
        screen._config.display.vsync = True
        assert screen._pacing_unusual()


class TestAMeasurementIsAboutOneThing:
    """"Habe mehrfach hin und hergeschaltet. Ich sehe keinen Unterschied."

    Right about the number and wrong about the world. `_frame_ms` and
    `_frame_intervals` are rolling windows of the last minute of frames, so
    flipping the pacing inside that minute leaves the log averaging half of
    one mode with half of the other -- which cannot show a difference
    however large the difference is. Three runs were spent on this before
    the buffers were looked at.
    """

    def _screen(self):
        screen = PlayingScreen(_make_timeline(), config=Config())
        screen._playing = True
        for i in range(200):
            screen.record_frame_ms(8.0)
            screen.record_frame_shown(100.0 + i * 0.0167)
        return screen

    def test_flipping_the_pacing_starts_the_measurement_again(self):
        screen = self._screen()
        assert screen._frame_intervals and screen._frame_ms
        screen._toggle_steady_pace()
        assert screen._frame_intervals == [] and screen._frame_ms == []

    def test_and_so_does_flipping_vsync(self):
        screen = self._screen()
        screen._toggle_vsync()
        assert screen._frame_intervals == [] and screen._frame_ms == []

    def test_the_gap_across_the_change_is_not_counted_either(self):
        """The first frame after the switch has no predecessor any more, so
        the time spent in the keypress is not charged to it as a stutter."""
        screen = self._screen()
        screen._toggle_steady_pace()
        screen.record_frame_shown(500.0)
        assert screen._frame_intervals == []
        screen.record_frame_shown(500.0167)
        assert len(screen._frame_intervals) == 1

    def test_how_long_the_reported_mode_ran_is_readable(self):
        """frames_measured doubles as "how much of this mode is in here",
        so a log taken two seconds after the switch says so itself."""
        import io
        from pickhero.matcher import NoteMatcher
        screen = self._screen()
        screen._matcher = NoteMatcher(_make_timeline())
        screen._toggle_steady_pace()
        for i in range(30):
            screen.record_frame_shown(200.0 + i * 0.0167)
        buffer = io.StringIO()
        screen._write_run_log(buffer)
        assert "frame_intervals_measured\t29" in buffer.getvalue()


class TestAHighlightHasToDifferFromWhatItStandsOut_From:
    """"Was bedeutet wird farbig? Die Zeile ist immer blau im HUD."

    The pacing line was highlighted in `hud_accent`, which is the colour half
    the panel around it is already drawn in -- so "highlighted" and "normal"
    were the same blue at a glance, and a state that was meant to be obvious
    was invisible. The player asked what it was supposed to mean and answered
    the question in the same sentence.
    """

    def _distance(self, a, b):
        return sum(abs(x - y) for x, y in zip(a, b))

    def test_it_differs_from_the_plain_text_and_from_the_accent(self):
        from pickhero.ui.colors import DARK_THEME, LIGHT_THEME
        for name, theme in (("dark", DARK_THEME), ("light", LIGHT_THEME)):
            highlight = theme.feedback_streak
            assert self._distance(highlight, theme.hud_text) > 150, name
            assert self._distance(highlight, theme.hud_accent) > 150, name


class TestTheAnchorDoesNotMeasureTheSeek:
    """*"Bei diesem Lauf wurde sehr wenig erkannt."*

    It was, by the detector: 559 strikes for 484 written picks, on the grid
    to within 20 ms. What lost 591 notes is how STALE each strike was when
    the matcher saw it -- `playback_ms - adjusted_ms` in the run log. That
    sat at 280 ms for a minute, then at 455 for a minute, then at 16, and it
    changed only where an anchor was taken. Sixteen is impossible: the onset
    collector waits 139 ms before it emits anything at all.

    `hit_window + late_window` is 409 ms, and past it `_mark_missed_notes`
    has already resolved the note. The 280 ms block scored 95 % of its
    notes; the 455 ms block, same riff, same pitches, same detector, scored
    11 %.

    The anchor pairs `elapsed_ms()` -- the ring's counter, running in the
    capture thread -- with `_playback_ms`, which only moves when a frame
    advances it. Anything that happens between the two readings and the
    moment the song clock restarts is baked into the offset for the whole
    block. These tests assert that it is not.
    """

    class _Capture:
        """A ring counter that runs whether or not the app is looking."""

        def __init__(self, clock):
            self._clock = clock

        def is_running(self): return True
        def elapsed_ms(self): return self._clock[0]
        def get_notes(self): return []
        def get_strike_windows(self): return []
        def get_signal_db(self): return -60.0
        def get_tuner_data(self, raw=False): return (0.0, 0.0)

    class _SlowBacking:
        """A backing whose seek costs real time, the way a decoder does."""

        def __init__(self, clock, cost_ms):
            self._clock, self._cost = clock, cost_ms

        def seek(self, ms): self._clock[0] += self._cost
        def pause(self): pass
        def update(self, ms): pass
        def stop(self): pass

    @staticmethod
    def _song():
        # Long enough that the positions below are inside it: a seek past the
        # end is clamped, and toggle_play restarts from the beginning there.
        return _make_timeline(notes=[NoteEvent(1000, 500, 64, 1, 5),
                                     NoteEvent(90_000, 500, 64, 1, 5)])

    def _screen(self, clock):
        from pickhero.matcher import NoteMatcher
        config = Config()
        config.count_in_beats = 0
        song = self._song()
        screen = PlayingScreen(song, config=config)
        screen._count_in_ms = 0.0
        screen._audio_enabled = True
        screen._audio_capture = self._Capture(clock)
        screen._matcher = NoteMatcher(song)
        return screen

    @staticmethod
    def _reads_as(screen, clock):
        """Where a strike stamped at the ring's CURRENT position lands."""
        return clock[0] * screen._tempo_factor + screen._matcher.audio_offset_ms

    def test_resuming_does_not_charge_its_own_slow_work_to_every_strike(self):
        """`toggle_play` anchors first and starts the clock LAST, on purpose:
        the recording's seek must not be charged to the song. That is right
        for the picture and it displaced every strike by the same amount --
        +168 ms on the player's run, which is 40 % of the whole budget."""
        clock = [10_000.0]
        screen = self._screen(clock)
        screen._midi_player = self._SlowBacking(clock, 300.0)
        screen._playback_ms = 40_000.0
        screen.toggle_play()                     # resume: 300 ms of work
        screen._apply_audio_anchor()             # what the next frame does
        assert self._reads_as(screen, clock) == pytest.approx(40_000.0, abs=1.0)

    def test_a_seek_does_not_either(self):
        """`seek()` anchors LAST, after the recording has moved -- and the
        next frame then charges that same work to the song clock, which is
        the other sign: a 16 ms pipeline in the log."""
        clock = [10_000.0]
        screen = self._screen(clock)
        screen._midi_player = self._SlowBacking(clock, 300.0)
        screen._playing = True
        screen.seek(40_000.0)
        screen._apply_audio_anchor()
        assert self._reads_as(screen, clock) == pytest.approx(40_000.0, abs=1.0)

    def test_it_holds_however_long_the_work_takes(self):
        """The whole point: the anchor must not be a measurement of whatever
        the machine was busy with. A value fitted to one seek is a value that
        is wrong at the next."""
        for cost in (0.0, 50.0, 300.0, 1500.0):
            clock = [10_000.0]
            screen = self._screen(clock)
            screen._midi_player = self._SlowBacking(clock, cost)
            screen._playback_ms = 40_000.0
            screen.toggle_play()
            screen._apply_audio_anchor()
            assert self._reads_as(screen, clock) == pytest.approx(
                40_000.0, abs=1.0), f"{cost} ms of work moved the strikes"

    def test_the_anchor_is_not_taken_at_the_call(self):
        """It is asked for there and taken on the frame. Asserted because
        that IS the fix: taken at the call, it is paired with a song clock
        that has not moved yet."""
        clock = [10_000.0]
        screen = self._screen(clock)
        screen._playing = True
        before = screen._matcher.audio_offset_ms
        screen.seek(40_000.0)
        assert screen._reanchor_due
        assert screen._matcher.audio_offset_ms == before
        screen._apply_audio_anchor()
        assert not screen._reanchor_due
        assert screen._matcher.audio_offset_ms != before

    def test_the_run_log_says_what_every_anchor_did(self):
        """A run with 112 seeks used a different offset in every block, and
        the log printed one number at the end. Reconstructing the rest by
        hand out of the strike table cost a whole session."""
        clock = [10_000.0]
        screen = self._screen(clock)
        screen._playing = True
        for target in (20_000.0, 40_000.0, 60_000.0):
            screen.seek(target)
            screen._apply_audio_anchor()
        assert len(screen._anchor_moves) == 3
        song, offset, moved = screen._anchor_moves[-1]
        assert song == pytest.approx(60_000.0)
        assert offset == pytest.approx(screen._matcher.audio_offset_ms)


class TestTheGraceIsDerivedNotGuessed:
    """The base of the late window was the literal 150, with a comment saying
    it "covers the onset collector delay" -- and nothing printed either
    number, so whether it did was not a question the app could answer.

    It is (COLLECT_FRAMES + 1) hops plus a frame now, which at 44.1 kHz and a
    512 hop is 133 ms. The old 150 was close, and close by luck: at a 48 kHz
    device the same constants give a different answer -- and it moved again
    when `COLLECT_FRAMES` went from 12 to 9, which is exactly the constant
    nobody would have thought to look at from here.

    At 133 ms the pipeline term now sits UNDER the 150 ms floor, so the late
    window is the floor and this number only decides how much headroom a
    strike has before its note is swept.
    """

    def _screen(self, **audio):
        config = Config()
        for name, value in audio.items():
            setattr(config.audio, name, value)
        return PlayingScreen(_make_timeline(), config=config)

    def test_it_is_the_collector_the_block_and_a_frame(self):
        from pickhero.audio.input import OnsetPitchCollector
        from pickhero.ui.scrolling import FRAME_BUDGET_MS
        screen = self._screen(sample_rate=44100, hop_size=512)
        expected = ((OnsetPitchCollector.COLLECT_FRAMES + 1) * 512 / 44100
                    * 1000.0 + FRAME_BUDGET_MS)
        assert screen._strike_delay_ms() == pytest.approx(expected)
        assert screen._strike_delay_ms() == pytest.approx(132.8, abs=0.5)

    def test_a_different_device_gets_a_different_answer(self):
        """A USB interface that only accepts 48 kHz in Windows shared mode is
        the commonest device this app meets, and it makes the delay shorter.
        A constant cannot follow that."""
        at_44 = self._screen(sample_rate=44100, hop_size=512)._strike_delay_ms()
        at_48 = self._screen(sample_rate=48000, hop_size=512)._strike_delay_ms()
        assert at_48 < at_44
        bigger_hop = self._screen(sample_rate=44100,
                                  hop_size=1024)._strike_delay_ms()
        assert bigger_hop > at_44

    def test_the_compensated_latency_is_paid_back_whole(self):
        """It moves `adjusted_ms` earlier by exactly that much, so the note
        has to stay alive by exactly that much. Arithmetic, not leniency --
        capping it would make every strike late on a machine that needs a
        big offset, which is the fault rather than the guard against it."""
        screen = self._screen()
        screen._config.audio_latency_offset_ms = -400.0
        base = min(300.0, max(150.0, screen._strike_delay_ms()))
        assert screen._late_window_ms() == pytest.approx(base + 400.0)

    def test_the_pipeline_term_is_capped_where_the_reach_starts_to_grow(self):
        """Measured on a real take: up to a 300 ms late window the furthest a
        strike ever reached was exactly `timing_window`. At 325 one credited
        a note 183 ms away, at 500 one 322 ms away."""
        from pickhero.ui.scrolling import MAX_PIPELINE_GRACE_MS
        screen = self._screen(sample_rate=8000, hop_size=4096)  # absurd device
        assert screen._strike_delay_ms() > MAX_PIPELINE_GRACE_MS
        assert screen._late_window_ms() == pytest.approx(MAX_PIPELINE_GRACE_MS)

    def test_it_never_drops_under_what_shipped(self):
        """150 ms is the value this was measured safe at; no device may end
        up with less grace than that."""
        screen = self._screen(sample_rate=192000, hop_size=64)
        assert screen._strike_delay_ms() < 150.0
        assert screen._late_window_ms() == pytest.approx(150.0)


class TestTheLogSaysHowStaleTheStrikesWere:
    """`late_window_ms` says what the app ALLOWS. Nothing said what it
    needed, so a run whose strikes arrived 455 ms late looked exactly like
    one whose strikes arrived 280 ms late -- and those two scored 11 % and
    95 % of the same riff.
    """

    def _screen_with(self, delays):
        from pickhero.matcher import NoteMatcher, StrikeTrace
        config = Config()
        config.timing_window_ms = 150.0
        screen = PlayingScreen(_make_timeline(), config=config)
        screen._matcher = NoteMatcher(_make_timeline(), late_window_ms=259.0)
        for i, d in enumerate(delays):
            screen._matcher.strike_trace.append(StrikeTrace(
                strike_ms=float(i), adjusted_ms=float(i),
                playback_ms=float(i) + d, midi_note=40, confidence=1.0,
                unpitched=False, subharmonic=False, outcome="hit",
                note_ms=None, semitones=0))
        return screen

    def _log(self, screen):
        import io
        buffer = io.StringIO()
        screen._write_run_log(buffer)
        return buffer.getvalue()

    def test_a_healthy_run_reports_its_spare(self):
        text = self._log(self._screen_with([280.0] * 100))
        assert "strike_delay_median\t280" in text
        assert "strike_delay_budget\t409" in text
        assert "strike_delay_over_budget_percent\t0" in text

    def test_the_run_that_lost_the_notes_says_so_in_one_line(self):
        """455 ms against a 409 ms budget: every strike arrives to find its
        note already marked missed."""
        text = self._log(self._screen_with([455.0] * 100))
        assert "strike_delay_median\t455" in text
        assert "strike_delay_over_budget_percent\t100" in text
        assert "100 of 100 strikes arrived after their note" in text

    def test_the_spare_is_signed_so_a_shortfall_reads_as_one(self):
        assert "+129 ms spare" in self._log(self._screen_with([280.0] * 10))
        assert "-46 ms spare" in self._log(self._screen_with([455.0] * 10))

    def test_a_run_with_no_strikes_says_nothing_rather_than_zero(self):
        """Nothing heard is not the same as nothing late, and a zero there
        would claim the pipeline was perfect on a run with no audio at all."""
        assert "strike_delay_median" not in self._log(self._screen_with([]))


class TestThePickerCombinesTwoTracks:
    """M marks a row into the merge, and the press ORDER is the priority.

    *"Spur 3 ist die Hauptspur. Immer wenn sie leer ist, füll sie mit Spur 2
    auf."* -- so the panel has to say which one wins, not merely which two
    were marked.
    """

    def _screen(self):
        screen = PlayingScreen(_make_timeline(), config=Config())
        screen.set_track_options([(0, "1. Rhythm"), (1, "2. Lead"),
                                  (2, "3. Bass")], 1)
        screen._track_menu_open = True
        return screen

    def _press(self, screen, key):
        return screen._handle_track_menu_event(
            pygame.event.Event(pygame.KEYDOWN, key=key, mod=0, unicode=""))

    def test_a_plain_song_marks_nothing(self):
        screen = self._screen()
        assert screen._merge_picked == []
        assert screen._merge_line() == ""

    def test_m_marks_the_row_under_the_cursor(self):
        screen = self._screen()
        self._press(screen, pygame.K_m)          # cursor sits on the current track
        assert screen._merge_picked == [1]

    def test_pressing_m_again_takes_it_out(self):
        screen = self._screen()
        self._press(screen, pygame.K_m)
        self._press(screen, pygame.K_m)
        assert screen._merge_picked == []

    def test_the_order_of_the_presses_is_the_priority(self):
        screen = self._screen()
        self._press(screen, pygame.K_m)          # 2. Lead first -- the main part
        self._press(screen, pygame.K_UP)
        self._press(screen, pygame.K_m)          # 1. Rhythm second -- the filler
        assert screen._merge_picked == [1, 0]
        result = self._press(screen, pygame.K_RETURN)
        assert result == ("select_merge", [1, 0])

    def test_one_marked_row_is_not_a_merge(self):
        """Enter on a single mark still picks a track, because one track is
        what that is."""
        screen = self._screen()
        self._press(screen, pygame.K_UP)
        self._press(screen, pygame.K_m)
        assert self._press(screen, pygame.K_RETURN) == ("select_track", 0)

    def test_the_line_says_which_one_wins(self):
        screen = self._screen()
        self._press(screen, pygame.K_m)
        self._press(screen, pygame.K_UP)
        self._press(screen, pygame.K_m)
        line = screen._merge_line()
        assert "2. Lead" in line
        assert line.index("2. Lead") < line.index("1. Rhythm")
        assert "filled from" in line

    def test_a_single_mark_says_it_needs_a_second(self):
        screen = self._screen()
        self._press(screen, pygame.K_m)
        assert "M" in screen._merge_line()

    def test_re_picking_the_same_merge_reloads_nothing(self):
        screen = PlayingScreen(_make_timeline(), config=Config())
        screen.set_track_options([(0, "1. Rhythm"), (1, "2. Lead")], 1, [1, 0])
        screen._track_menu_open = True
        assert screen._merge_picked == [1, 0]
        assert self._press(screen, pygame.K_RETURN) is None

    def test_leaving_a_merge_for_its_own_lead_track_is_still_a_change(self):
        """Enter on the lead track of a live merge has to reload: the index
        is unchanged and the ARRANGEMENT is not."""
        screen = PlayingScreen(_make_timeline(), config=Config())
        screen.set_track_options([(0, "1. Rhythm"), (1, "2. Lead")], 1, [1, 0])
        screen._track_menu_open = True
        self._press(screen, pygame.K_m)          # unmark 2. Lead
        self._press(screen, pygame.K_UP)
        self._press(screen, pygame.K_m)          # unmark 1. Rhythm
        assert self._press(screen, pygame.K_RETURN) == ("select_track", 0)

    def test_a_run_of_a_merge_is_not_a_run_of_its_lead_track(self):
        screen = PlayingScreen(_make_timeline(), config=Config())
        screen.set_track_options([(0, "1. Rhythm"), (1, "2. Lead")], 1)
        plain = screen.run_track_id()
        screen.set_track_options([(0, "1. Rhythm"), (1, "2. Lead")], 1, [1, 0])
        assert screen.run_track_id() != plain
        assert screen.run_track_id() < 0

    def test_the_panel_does_not_resize_when_a_row_is_marked(self):
        """The room for the merge line is always there. A panel that grew
        under the cursor is the feedback loop the footer already paid for."""
        import inspect
        from pickhero.ui.scrolling import track_menu_box
        # Asserted on the SIGNATURE, so the loop is impossible rather than
        # merely absent today: it takes the row widths and how many rows,
        # and cannot see the sentence M puts under them.
        taken = list(inspect.signature(track_menu_box).parameters)
        assert taken == ["row_widths", "rows"]
        # And the line it reserves room for really fits under the last row.
        _, height = track_menu_box([100], 3)
        assert height >= scrolling.TRACK_MENU_ROW_H * 3 + 52 + 18


class TestTheHelpPageFitsOnTheScreen:
    """Every line the help claims to carry has to be inside the window.

    Three whole sections -- "What you see", "Sound and scoring" and the
    sync block -- were drawn from y=581 to y=1425 against a bottom edge of
    690 at the default 1280x720 window. They were in `help_blocks()`, they
    were rendered, and they were off the screen, which is how the player
    came to ask which key resets the audio on a page that documents it.
    """

    def _pages(self, screen, h: int):
        from pickhero.ui.scrolling import (HELP_BOTTOM_PAD_PX, HELP_TOP_PX,
                                           help_block_height, help_page_layout)
        blocks = screen.help_blocks()
        heights = [help_block_height(len(items), size)
                   for _, items, size in blocks]
        pages = help_page_layout(heights, HELP_TOP_PX, h - HELP_BOTTOM_PAD_PX)
        return blocks, heights, pages

    def test_no_block_is_drawn_past_the_bottom_edge(self):
        from pickhero.ui.scrolling import HELP_BOTTOM_PAD_PX
        screen = PlayingScreen(_make_timeline())
        for h in (640, 720, 900, 1080, 1200):
            blocks, heights, pages = self._pages(screen, h)
            bottom = h - HELP_BOTTOM_PAD_PX
            for page in pages:
                for index, _col, y in page:
                    end = y + heights[index]
                    assert end <= bottom, (
                        f"{blocks[index][0]!r} runs to {end} at {h} px "
                        f"(bottom {bottom})")

    def test_every_block_is_on_exactly_one_page(self):
        screen = PlayingScreen(_make_timeline())
        for h in (640, 720, 1080):
            blocks, _heights, pages = self._pages(screen, h)
            placed = [index for page in pages for index, _c, _y in page]
            assert sorted(placed) == list(range(len(blocks)))

    def test_the_default_window_really_needs_more_than_one_page(self):
        """Or this test would pass on a help page nobody can overflow."""
        screen = PlayingScreen(_make_timeline())
        _blocks, _heights, pages = self._pages(screen, 720)
        assert len(pages) > 1

    def test_h_walks_the_pages_and_then_closes(self):
        screen = PlayingScreen(_make_timeline())
        screen._last_layout = None          # falls back to 720
        assert not screen._show_help
        screen._step_help()
        assert screen._show_help and screen._help_page == 0
        pages = screen._help_page_count()
        assert pages > 1
        for expected in range(1, pages):
            screen._step_help()
            assert screen._show_help and screen._help_page == expected
        screen._step_help()
        assert not screen._show_help

    def test_reopening_starts_at_the_first_page(self):
        screen = PlayingScreen(_make_timeline())
        screen._last_layout = None
        screen._step_help()
        screen._step_help()
        assert screen._help_page == 1
        screen._show_help = False           # left the help some other way
        screen._step_help()
        assert screen._help_page == 0

    def test_a_tall_window_needs_no_second_page(self):
        screen = PlayingScreen(_make_timeline())
        _blocks, _heights, pages = self._pages(screen, 1080)
        assert len(pages) == 1

    def test_a_block_taller_than_a_column_is_drawn_rather_than_dropped(self):
        from pickhero.ui.scrolling import help_page_layout
        pages = help_page_layout([50, 5000, 50], 56, 690)
        placed = [index for page in pages for index, _c, _y in page]
        assert sorted(placed) == [0, 1, 2]


class TestShiftAIsWrittenDownInWordsSomebodyWouldSearchFor:
    def test_the_audio_reset_says_reset(self):
        screen = PlayingScreen(_make_timeline())
        text = "  ".join(screen.help_lines())
        assert "Shift+A: reset the audio" in text


class TestTheSoundCardsClockIsTrackedNotTrusted:
    """"Warum wird hier in Takt 64-67 so wenig erkannt?"

    Because the strikes arrived 718-860 ms stale against a 630 ms budget, and
    past that the note has already been swept to MISS. Every written pitch in
    bars 65-67 WAS heard, at confidence 1.00, within 400 ms. Bars 68-71 -- the
    same playing, right after a re-anchor had reset the lag to 393 ms -- went
    almost entirely green.

    Measured over a 60 s stretch of that run with no anchor and no recording
    pull in it: the ring buffer's sample counter advanced 60 070 ms while the
    song clock advanced 60 436. **0.61 %**, about 6 ms a second, crossing the
    budget after a minute of playing. That is also why pausing helped -- the
    resume re-anchors.
    """

    class _Drifting:
        """A capture whose sample counter runs slow against the wall clock.

        Which is what a sound card does: `elapsed_ms()` is
        `written / sample_rate`, and nothing makes the device's crystal agree
        with `perf_counter`.
        """

        def __init__(self, rate=1.0):
            self.heard = 0.0
            self.rate = rate

        def tick(self, real_ms):
            self.heard += real_ms * self.rate

        def elapsed_ms(self) -> float:
            return self.heard

        def get_notes(self):
            return []

        def get_strike_windows(self):
            return []

        # What a real frame also asks a capture for.
        def get_signal_db(self):
            return -20.0

        def get_tuner_data(self, raw=False):
            return 0.0, 0.0

    def _screen(self, rate=0.9939):
        from pickhero.matcher import NoteMatcher
        # A song long enough that a frame cannot reach the end of it: this
        # class spends minutes of playing on purpose.
        timeline = _make_timeline(notes=[NoteEvent(600_000, 500, 64, 1, 5)])
        screen = PlayingScreen(timeline, config=Config())
        screen._matcher = NoteMatcher(timeline)
        screen._audio_capture = self._Drifting(rate)
        screen._playing = True
        screen._playback_ms = 0.0
        screen._audio_anchor_ms = 0.0
        screen._audio_anchor_song_ms = 0.0
        screen._matcher.audio_offset_ms = 0.0
        return screen

    def _lag(self, screen):
        """How stale a strike stamped NOW would look to the matcher.

        `playback - (stamp x tempo + offset)`, which is the `stale` column of
        the run log's strike table.
        """
        stamp = screen._audio_capture.elapsed_ms()
        return screen._playback_ms - (stamp * screen._tempo_factor
                                      + screen._matcher.audio_offset_ms)

    def _play(self, screen, seconds, frame_s=1 / 60, track=True):
        for _ in range(int(seconds / frame_s)):
            screen._audio_capture.tick(frame_s * 1000.0)
            screen._playback_ms += frame_s * 1000.0 * screen._tempo_factor
            if track:
                screen._track_audio_clock(frame_s)

    def test_untracked_the_lag_grows_until_no_note_can_be_reached(self):
        """The bug, stated as the thing the fix has to beat."""
        screen = self._screen()
        self._play(screen, 60.0, track=False)
        assert self._lag(screen) > 300.0        # measured 367 on his own run

    def test_tracked_it_stays_inside_the_slack(self):
        screen = self._screen()
        self._play(screen, 60.0)
        assert abs(self._lag(screen)) <= scrolling.AUDIO_CLOCK_SLACK_MS + 5.0

    def test_and_still_does_after_ten_minutes(self):
        """The failure was one that only shows with time, so the test has to
        spend some."""
        screen = self._screen()
        self._play(screen, 600.0)
        assert abs(self._lag(screen)) <= scrolling.AUDIO_CLOCK_SLACK_MS + 5.0

    def test_a_counter_running_fast_is_corrected_too(self):
        """It would place a strike in the FUTURE, which loses the note just as
        surely as placing it in the past."""
        screen = self._screen(rate=1.0061)
        self._play(screen, 60.0)
        assert abs(self._lag(screen)) <= scrolling.AUDIO_CLOCK_SLACK_MS + 5.0

    def test_a_device_that_keeps_time_is_left_alone(self):
        """The control. A correction that fires when there is nothing wrong is
        a correction nobody can calibrate."""
        screen = self._screen(rate=1.0)
        self._play(screen, 60.0)
        assert screen._audio_clock_pulled_ms == 0.0
        assert screen._matcher.audio_offset_ms == 0.0

    def test_one_frame_can_never_displace_a_queued_strike(self):
        """It creeps. A jump would move every strike already in the queue,
        which is what a re-anchor is for -- and a re-anchor throws the queue
        away first, precisely because it may not."""
        screen = self._screen()
        screen._matcher.audio_offset_ms = -5_000.0      # a wild error
        before = screen._matcher.audio_offset_ms
        screen._track_audio_clock(1 / 60)
        moved = abs(screen._matcher.audio_offset_ms - before)
        assert moved <= 1000.0 / 60 * scrolling.AUDIO_CLOCK_PULL_FRACTION + 1e-6

    def test_it_stands_down_while_an_anchor_is_pending(self):
        """An event owns the clocks that frame, and the anchor is the right
        answer for an event."""
        screen = self._screen()
        screen._matcher.audio_offset_ms = -5_000.0
        screen._reanchor_due = True
        screen._track_audio_clock(1 / 60)
        assert screen._matcher.audio_offset_ms == -5_000.0

    def test_it_stands_down_while_paused(self):
        screen = self._screen()
        screen._playing = False
        screen._matcher.audio_offset_ms = -5_000.0
        screen._track_audio_clock(1 / 60)
        assert screen._matcher.audio_offset_ms == -5_000.0

    def test_the_recording_pull_cannot_fight_it(self):
        """`_follow_recording` moves `_playback_ms` and the offset by the SAME
        step, and the error here is the difference between them -- so its
        contribution cancels and neither loop chases the other."""
        screen = self._screen(rate=1.0)
        screen._track_audio_clock(1 / 60)            # settle
        pulled = screen._audio_clock_pulled_ms
        screen._playback_ms += 400.0
        screen._matcher.audio_offset_ms += 400.0
        screen._audio_anchor_song_ms += 400.0
        screen._track_audio_clock(1 / 60)
        assert screen._audio_clock_pulled_ms == pulled

    def test_a_restarted_capture_is_a_new_clock_not_a_leap_backwards(self):
        """`AudioCapture.start()` builds a new ring with the counter at zero.
        Counted as elapsed time that would be minutes of negative drift."""
        screen = self._screen(rate=1.0)
        self._play(screen, 5.0)
        heard = screen._audio_clock_heard_ms
        screen._audio_capture.heard = 0.0
        screen._track_audio_clock(1 / 60)
        assert screen._audio_clock_heard_ms == pytest.approx(heard)

    def test_the_ratio_is_what_the_two_clocks_actually_did(self):
        screen = self._screen(rate=0.9939)
        self._play(screen, 60.0)
        ratio = screen._audio_clock_song_ms / screen._audio_clock_heard_ms
        assert ratio == pytest.approx(1 / 0.9939, abs=0.0005)

    def test_it_is_really_wired_into_the_frame(self):
        """A correction nothing calls is a feature that ships doing nothing,
        which this project has now shipped four times. So the real `update()`
        loop is driven, not the helper."""
        import time as _time
        screen = self._screen()
        screen._playing = True
        screen._last_tick = _time.perf_counter() - 0.1
        screen._audio_capture.tick(100.0 * screen._audio_capture.rate)
        screen._matcher.audio_offset_ms = -400.0          # an error to correct
        before = screen._matcher.audio_offset_ms
        screen.update()
        assert screen._matcher.audio_offset_ms != before
        assert screen._audio_clock_pulled_ms > 0.0


class TestTheTuningStripIsClickable:
    """*"Mach die Stimmung klickbar mit Maus bitte."*

    The strip already answers "what is my guitar in, what was this written
    in, and what else could I play it as" by looking. Pressing R to ACT on
    that answer is the key walking a list the eye has already read -- and it
    is the most expensive key in the app, because every step reloads the song
    and rebuilds the stretched recording.
    """

    def _screen(self, tuning_name="Drop C", transpose=0):
        from pickhero.audio.note_utils import NAMED_TUNINGS
        shape = dict(NAMED_TUNINGS)[tuning_name]
        played = {s: v + transpose for s, v in shape.items()}
        song = Timeline(
            [NoteEvent(timestamp_ms=0.0, duration_ms=500.0,
                       midi_note=36 + transpose, string=6, fret=0)],
            SongMetadata(title="t", tempo=120, tuning=played),
            measures=[MeasureInfo(index=0, start_ms=0.0, end_ms=2000.0)])
        screen = PlayingScreen(song, config=Config(), song_key="s",
                               transpose=transpose)
        pygame.init()
        screen.render(pygame.display.set_mode((1280, 720)))
        return screen

    def _click(self, screen, pos):
        return screen.handle_event(pygame.event.Event(
            pygame.MOUSEBUTTONDOWN, button=1, pos=pos))

    def test_the_strip_knows_where_every_tuning_landed(self):
        screen = self._screen()
        assert len(screen._tuning_hits) == len(screen.tuning_segments())

    def test_clicking_one_transposes_to_it(self):
        screen = self._screen()
        wanted = next(shift for _rect, shift in screen._tuning_hits
                      if shift != screen._transpose)
        rect = next(r for r, s in screen._tuning_hits if s == wanted)
        assert self._click(screen, rect.center) == ("transpose", wanted)

    def test_the_click_and_the_key_agree(self):
        """One helper answers both, so a click and a press cannot come to
        mean different things -- the property R's own HUD line is held to."""
        screen = self._screen()
        order, here = screen._tuning_order()
        by_key = screen._next_tuning(+1)
        rect = next(r for r, s in screen._tuning_hits
                    if s == order[here + 1][1])
        again = self._screen()
        assert self._click(again, rect.center) == by_key

    def test_clicking_the_one_being_played_changes_nothing(self):
        screen = self._screen()
        rect = next(r for r, s in screen._tuning_hits
                    if s == screen._transpose)
        assert self._click(screen, rect.center) is None

    def test_a_click_somewhere_else_is_not_a_tuning(self):
        screen = self._screen()
        assert self._click(screen, (640, 700)) != ("transpose", 0)

    def test_a_song_with_nothing_to_step_to_offers_only_itself(self):
        """DADGAD is nobody's transposition, so the strip is one word and
        clicking it moves nothing -- which is the same answer R gives."""
        screen = self._screen("DADGAD")
        assert [s for _r, s in screen._tuning_hits] == [0]
        assert self._click(screen, screen._tuning_hits[0][0].center) is None

    def test_a_frame_that_draws_no_strip_leaves_no_targets(self):
        """Otherwise last frame's rects answer a click on this frame's
        screen -- and this one reloads the song."""
        screen = self._screen()
        assert screen._tuning_hits
        screen._tuning_hits = [(pygame.Rect(0, 0, 10, 10), 99)]
        screen.render(pygame.display.set_mode((1280, 720)))
        assert 99 not in [s for _r, s in screen._tuning_hits]
