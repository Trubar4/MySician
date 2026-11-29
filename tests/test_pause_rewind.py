"""Coming back from a pause: a few onsets back, a silent second, best gilt.

*"Nach Pause beim wieder Anlaufen 3 Anschlaege zurueck und 1 Sekunde
einzaehlen. Wenn ich die Noten neu spiele ueberschreibt es sie und sonst
gilt der alte Wert."* — with *bester gilt* as the overwrite rule.

Two halves, tested apart. `_rewind_for_pause` is arithmetic over the
timeline and is driven directly; the verdict floor lives in the matcher and
is driven through `_record_match`, which is the one place a verdict is
written. The last class runs the real `toggle_play` and the real `update()`,
because what the first two cannot see is whether anything calls them.

The control is in the same class rather than in the old code, and
deliberately: `floor_until_ms` did not exist before, so "it fails on the
unfixed tree" cannot even be collected. What CAN be shown is that omitting
the floor is the old behaviour --
`test_without_a_floor_nothing_changes` is that run, and the rewound notes
go red in it. The two together are the before and after.
"""

import time

import pygame
import pytest

from pickhero.audio.detector import DetectedNote
from pickhero.audio.input import TimestampedNote
from pickhero.config import Config
from pickhero.matcher import MatchType, NoteMatcher
from pickhero.tabs.timeline import MeasureInfo, NoteEvent, SongMetadata, Timeline
from pickhero.ui.scrolling import (
    PAUSE_COUNT_IN_S,
    PAUSE_REWIND_LEAD_MS,
    PAUSE_REWIND_ONSETS,
    PlayingScreen,
)

BAR_MS = 2000.0


def _song(bars=8, strings_per_beat=1):
    """A bar of four onsets, `strings_per_beat` written notes on each."""
    notes, measures = [], []
    for bar in range(bars):
        measures.append(MeasureInfo(index=bar, start_ms=bar * BAR_MS,
                                    end_ms=(bar + 1) * BAR_MS))
        for beat in range(4):
            for s in range(strings_per_beat):
                notes.append(NoteEvent(
                    timestamp_ms=bar * BAR_MS + beat * 500.0,
                    duration_ms=400.0, midi_note=40 + s, string=6 - s,
                    fret=7, measure=bar))
    return Timeline(notes, SongMetadata(title="t", tempo=120),
                    measures=measures)


@pytest.fixture(autouse=True)
def _display():
    pygame.init()
    pygame.display.set_mode((640, 480))
    yield
    pygame.display.quit()
    pygame.quit()


def _screen(**kw):
    screen = PlayingScreen(_song(**kw), config=Config())
    screen._audio_enabled = False
    screen._matcher = NoteMatcher(screen._timeline)
    return screen


def _onsets(screen):
    return sorted({n.timestamp_ms for n in screen._timeline.notes})


def _record(screen, kind, first=0.0, last=None):
    """Put a verdict on notes the way the matcher really does.

    `_set_state` would leave the counters describing a run that never
    happened, and half of what the floor has to keep honest IS the counters.
    """
    for note in screen._timeline.notes:
        if first <= note.timestamp_ms < (last if last is not None else 1e12):
            screen._matcher._record_match(note, kind)


class TestThreeStrokesBack:
    def test_it_lands_a_lead_before_the_third_last_onset(self):
        screen = _screen()
        screen._playback_ms = 4000.0
        was = screen._rewind_for_pause()
        assert was == 4000.0
        behind = [o for o in _onsets(screen) if o < 4000.0]
        assert screen._playback_ms == pytest.approx(
            behind[-PAUSE_REWIND_ONSETS] - PAUSE_REWIND_LEAD_MS)

    def test_the_first_note_is_not_due_the_instant_it_starts(self):
        """Landing ON the onset would have the note due before the picture
        has moved a pixel, and a strike during the hold is DROPPED."""
        screen = _screen()
        screen._playback_ms = 4000.0
        screen._rewind_for_pause()
        nxt = min(o for o in _onsets(screen) if o >= screen._playback_ms)
        assert nxt - screen._playback_ms >= 150.0, \
            "no room for the hit window after the countdown"

    def test_three_STROKES_not_three_written_notes(self):
        """A power chord is three written notes on one stroke. Counting
        notes would rewind a third of a second and call it three."""
        one = _screen(strings_per_beat=1)
        three = _screen(strings_per_beat=3)
        for s in (one, three):
            s._playback_ms = 4000.0
            s._rewind_for_pause()
        assert one._playback_ms == three._playback_ms

    def test_the_count_in_has_nothing_to_rewind_into(self):
        screen = _screen()
        screen._playback_ms = -1200.0
        assert screen._rewind_for_pause() is None
        assert screen._playback_ms == -1200.0

    def test_too_few_onsets_behind_it(self):
        screen = _screen()
        screen._playback_ms = 600.0          # two onsets behind
        assert screen._rewind_for_pause() is None
        assert screen._playback_ms == 600.0

    def test_a_chosen_position_is_left_alone(self):
        """`take_passage` lands a marked passage paused at the loop start.
        Rewinding out of it on the next SPACE is a key fighting the key
        before it."""
        screen = _screen()
        screen._playback_ms = 4000.0
        screen.seek(4000.0)
        assert screen._rewind_for_pause() is None
        assert screen._playback_ms == 4000.0

    def test_and_a_resume_does_not_spend_it(self):
        """Inverted deliberately. This asserted that the SECOND call rewinds
        -- the flag spent by one resume -- which is the rule the player
        overturned: *"ausser ich haette dazwischen Noten gespielt."* A
        resume is not playing, so with nothing struck in between the spot
        they chose is still theirs."""
        screen = _screen()
        screen.seek(4000.0)
        assert screen._rewind_for_pause() is None
        assert screen._rewind_for_pause() is None
        assert screen._playback_ms == 4000.0

    def test_it_never_leaves_a_live_loop(self):
        screen = _screen()
        screen._loop_start_ms = 3900.0
        screen._loop_end_ms = 6000.0
        screen._loop_enabled = True
        screen._playback_ms = 4000.0
        screen._rewind_for_pause()
        assert screen._playback_ms >= 3900.0, \
            "the loop would drag it back on the next frame anyway"

    def test_it_never_moves_forward(self):
        screen = _screen()
        for at in (700.0, 1100.0, 2600.0, 4000.0, 9000.0):
            screen._playback_ms = at
            screen._position_chosen = False
            screen._rewind_for_pause()
            assert screen._playback_ms <= at

    def test_it_is_counted(self):
        screen = _screen()
        screen._playback_ms = 4000.0
        screen._rewind_for_pause()
        screen._position_chosen = False
        screen._playback_ms = 6000.0
        screen._rewind_for_pause()
        assert screen._pause_rewinds == 2


class TestBestGilt:
    """Replayed better it counts, replayed worse or not at all it does not."""

    def _rewound(self, kind=MatchType.HIT, at=4000.0):
        screen = _screen()
        _record(screen, kind, 0.0, at)
        screen._playback_ms = at
        was = screen._rewind_for_pause()
        screen._matcher.forget_from(screen._playback_ms, floor_until_ms=was)
        return screen, was

    def _rewound_notes(self, screen, was):
        return [n for n in screen._timeline.notes
                if screen._playback_ms <= n.timestamp_ms < was]

    def test_a_note_not_replayed_keeps_its_verdict(self):
        screen, was = self._rewound()
        notes = self._rewound_notes(screen, was)
        assert notes, "the fixture rewound over nothing"
        screen._matcher.process_detected_notes([], was + 5000.0)
        for n in notes:
            assert screen._matcher.get_note_state(n) is MatchType.HIT

    def test_replayed_better_it_is_overwritten(self):
        screen, was = self._rewound(kind=MatchType.MISS)
        notes = self._rewound_notes(screen, was)
        for n in notes:
            screen._matcher._record_match(n, MatchType.HIT)
            assert screen._matcher.get_note_state(n) is MatchType.HIT

    def test_replayed_worse_the_old_value_stands(self):
        screen, was = self._rewound()
        notes = self._rewound_notes(screen, was)
        for n in notes:
            screen._matcher._record_match(n, MatchType.CLOSE)
            assert screen._matcher.get_note_state(n) is MatchType.HIT, \
                "coming back in sloppily must not cost a note already right"

    def test_the_counters_say_the_same_as_the_states(self):
        screen, was = self._rewound()
        m = screen._matcher
        for n in self._rewound_notes(screen, was):
            m._record_match(n, MatchType.MISS)
        states = [m.get_note_state(n) for n in screen._timeline.notes]
        assert m.hits == sum(1 for s in states if s is MatchType.HIT)
        assert m.misses == sum(1 for s in states if s is MatchType.MISS)
        assert m.close == sum(1 for s in states if s is MatchType.CLOSE)

    def test_the_floor_stops_at_the_pause(self):
        """Beyond that point nothing has been played in this pass, so the
        ordinary rule applies and a note that is not played goes red."""
        screen = _screen()
        _record(screen, MatchType.HIT)             # the WHOLE song green
        screen._playback_ms = 4000.0
        was = screen._rewind_for_pause()
        screen._matcher.forget_from(screen._playback_ms, floor_until_ms=was)
        screen._matcher.process_detected_notes([], 20000.0)
        ahead = [n for n in screen._timeline.notes if n.timestamp_ms > was]
        assert ahead
        assert all(screen._matcher.get_note_state(n) is MatchType.MISS
                   for n in ahead)

    def test_a_plain_forget_from_clears_it(self):
        """A loop turn and a tempo change pass no floor, and they must not
        inherit one -- or a drill could never score a pass worse than the
        one before it."""
        screen, was = self._rewound()
        screen._matcher.forget_from(0.0)
        notes = self._rewound_notes(screen, was)
        for n in notes:
            screen._matcher._record_match(n, MatchType.MISS)
            assert screen._matcher.get_note_state(n) is MatchType.MISS

    def test_without_a_floor_nothing_changes(self):
        """The control: this is the behaviour every other replay has."""
        screen = _screen()
        _record(screen, MatchType.HIT, 0.0, 4000.0)
        screen._playback_ms = 2000.0
        screen._matcher.forget_from(2000.0)
        screen._matcher.process_detected_notes([], 20000.0)
        replayed = [n for n in screen._timeline.notes
                    if 2000.0 <= n.timestamp_ms < 4000.0]
        assert all(screen._matcher.get_note_state(n) is MatchType.MISS
                   for n in replayed)


class TestTheSpaceBarReallyDoesIt:
    def _playing(self):
        screen = _screen()
        screen.toggle_play()
        screen._playback_ms = 4000.0
        screen._position_chosen = False
        return screen

    def test_pause_then_play_rewinds_and_holds(self):
        screen = self._playing()
        screen.toggle_play()                   # pause
        screen.toggle_play()                   # play
        assert screen._playback_ms < 4000.0
        assert screen._breath_s == pytest.approx(PAUSE_COUNT_IN_S)

    def test_the_hold_is_one_second_not_the_loop_breath(self):
        screen = self._playing()
        screen.toggle_play()
        screen.toggle_play()
        assert screen._breath_s == 1.0

    def test_the_song_really_stands_still_for_it(self):
        screen = self._playing()
        screen.toggle_play()
        screen.toggle_play()
        at = screen._playback_ms
        for _ in range(3):
            screen._last_tick = time.perf_counter() - 0.05
            screen.update()
        assert screen._playback_ms == at
        assert screen._breath_s > 0.0

    def test_and_then_it_runs_again(self):
        screen = self._playing()
        screen.toggle_play()
        screen.toggle_play()
        at = screen._playback_ms
        for _ in range(40):
            screen._last_tick = time.perf_counter() - 0.1
            screen.update()
            if screen._breath_s <= 0.0:
                break
        assert screen._breath_s == 0.0
        screen._last_tick = time.perf_counter() - 0.1
        screen.update()
        assert screen._playback_ms > at

    def test_the_verdicts_behind_it_survive_the_resume(self):
        screen = self._playing()
        _record(screen, MatchType.HIT, 0.0, 4000.0)
        before = screen._matcher.hits
        screen.toggle_play()
        screen.toggle_play()
        for _ in range(40):
            screen._last_tick = time.perf_counter() - 0.1
            screen.update()
            if screen._breath_s <= 0.0:
                break
        screen._matcher.process_detected_notes([], 20000.0)
        assert screen._matcher.hits == before, \
            "the rewind spent verdicts it was meant to give back"

    def test_the_countdown_reaches_the_screen(self):
        """A picture standing still with nothing saying why is what a frozen
        app looks like -- and the countdown used to be drawn only inside the
        drill's line, behind `_loop_enabled`."""
        screen = self._playing()
        surface = pygame.Surface((640, 480))
        screen._breath_s = 0.0
        screen.render(surface)
        quiet = pygame.image.tostring(surface, "RGB")
        screen._breath_s = PAUSE_COUNT_IN_S
        screen.render(surface)
        counting = pygame.image.tostring(surface, "RGB")
        assert quiet != counting, "nothing on screen says it is holding"

    def test_a_seek_while_paused_is_not_rewound(self):
        screen = self._playing()
        screen.toggle_play()
        screen.seek(5000.0)
        screen.toggle_play()
        assert screen._playback_ms == 5000.0
        assert screen._breath_s == 0.0, "no count-in for a spot you chose"

    def test_starting_the_song_is_not_a_resume(self):
        screen = _screen()
        screen.toggle_play()
        assert screen._pause_rewinds == 0
        assert screen._breath_s == 0.0


class TestWithAudioOffTheClockAnswers:
    """With nothing listening, the song running on is all there is to go by.

    These three pinned the rule for every case when it shipped, and they are
    the fallback now: a strike is what spends the flag, and with audio off no
    strike can ever arrive. Left as "never spent" the rewind would be switched
    off for the rest of the song by one arrow key -- which is the fault the
    clearing was written for, and it is still real where nothing is heard.
    `_screen` disables audio, so these read the fallback and not the rule;
    `TestItWaitsForANotePlayed` is the rule.
    """

    def test_a_seek_while_playing_is_spent_by_the_song_running_on(self):
        screen = _screen()
        screen.toggle_play()
        screen.seek(3000.0)
        assert screen._position_chosen
        screen._last_tick = time.perf_counter() - 0.05
        screen.update()
        assert not screen._position_chosen

    def test_so_a_pause_a_minute_later_still_rewinds(self):
        screen = _screen()
        screen.toggle_play()
        screen.seek(3000.0)
        for _ in range(3):
            screen._last_tick = time.perf_counter() - 0.05
            screen.update()
        at = screen._playback_ms
        screen.toggle_play()
        screen.toggle_play()
        assert screen._playback_ms < at
        assert screen._breath_s == pytest.approx(PAUSE_COUNT_IN_S)

    def test_but_a_seek_while_PAUSED_is_still_honoured(self):
        screen = _screen()
        screen.toggle_play()
        screen._playback_ms = 4000.0
        screen.toggle_play()                   # pause
        screen.seek(5000.0)
        screen.toggle_play()                   # play
        assert screen._playback_ms == 5000.0


class _FakeMp3:
    """The shape `_update_mp3` drives, recording what it was told to do."""

    ready = True
    time_scale = 1.0

    def __init__(self):
        self.suspended = False
        self.playing = False
        self.stopped = 0
        self.seeks = 0
        self.sounded_frames = 0

    def pause(self):
        self.stopped += 1
        self.suspended = False

    def seek(self, ms):
        self.seeks += 1
        self.suspended = False

    def set_suspended(self, value):
        self.suspended = value

    def update(self, ms, correct=True):
        # The real player only advances the mixer when it is not suspended.
        if not self.suspended:
            self.sounded_frames += 1

    def position_ms(self):
        return 0.0

    def heard_ms(self):
        return None

    def drift_ms(self, ms):
        return 0.0


class TestTheRecordingIsSilentWhileTheSongStandsStill:
    """*"Nach der Pause bin ich um 1 Sek. versetzt und Bild und Ton sind nicht
    mehr Sync."*

    `_update_mp3` runs every frame of the hold, and `_mp3_plays` asked
    `self._playing` -- which is True through a breath, so the next frame
    unsuspended the recording and it played the whole second out against a
    picture that was not moving. Then the pull crept it back at 5 %/s,
    because 1 s never reaches `SYNC_SNAP_MS`.

    Every test here fails on the code before this, the loop one included:
    the fault was in the loop breath from the day it shipped and nobody had
    looped a song with a recording loaded.
    """

    def _screen(self, mp3):
        screen = _screen()
        screen._mp3_player = mp3
        return screen

    def _breathe(self, screen, frames=6):
        for _ in range(frames):
            screen._last_tick = time.perf_counter() - 0.05
            screen.update()

    def test_it_does_not_sound_during_the_count_in(self):
        mp3 = _FakeMp3()
        screen = self._screen(mp3)
        screen.toggle_play()
        screen._playback_ms = 4000.0
        screen._position_chosen = False
        screen.toggle_play()                      # pause
        screen.toggle_play()                      # play: rewind + hold
        assert screen._breath_s > 0.0
        mp3.sounded_frames = 0
        self._breathe(screen)
        assert screen._breath_s > 0.0, "the fixture ran the hold out"
        assert mp3.sounded_frames == 0, \
            "the recording played while the picture stood still"

    def test_it_is_held_rather_than_stopped(self):
        """Stopping means `play(start=)` to come back, which re-decodes the
        file -- the cost `set_suspended` exists to avoid, at every loop turn."""
        mp3 = _FakeMp3()
        screen = self._screen(mp3)
        screen.toggle_play()
        screen._playback_ms = 4000.0
        screen._position_chosen = False
        screen.toggle_play()
        screen.toggle_play()
        stopped = mp3.stopped
        self._breathe(screen)
        assert mp3.stopped == stopped
        assert mp3.suspended is True

    def test_and_it_sounds_again_afterwards(self):
        mp3 = _FakeMp3()
        screen = self._screen(mp3)
        screen.toggle_play()
        screen._playback_ms = 4000.0
        screen._position_chosen = False
        screen.toggle_play()
        screen.toggle_play()
        for _ in range(40):
            screen._last_tick = time.perf_counter() - 0.1
            screen.update()
            if screen._breath_s <= 0.0:
                break
        assert screen._breath_s == 0.0
        mp3.sounded_frames = 0
        screen._last_tick = time.perf_counter() - 0.05
        screen.update()
        assert mp3.sounded_frames == 1

    def test_a_rewind_really_does_seek_the_recording(self):
        """The one cost of the feature, asserted rather than assumed: it has
        to move, because unsuspending resumes it where it stood."""
        mp3 = _FakeMp3()
        screen = self._screen(mp3)
        screen.toggle_play()
        screen._playback_ms = 4000.0
        screen._position_chosen = False
        before = mp3.seeks
        screen.toggle_play()
        screen.toggle_play()
        assert mp3.seeks > before

    def test_the_loop_breath_had_the_same_fault(self):
        """Not my instance -- the loop turn has held the picture since the
        drill shipped, and the recording played through every turn."""
        mp3 = _FakeMp3()
        screen = self._screen(mp3)
        screen._loop_start_ms = 1000.0
        screen._loop_end_ms = 3000.0
        screen._loop_enabled = True
        screen.toggle_play()
        screen._playback_ms = 3001.0
        screen._last_tick = time.perf_counter() - 0.02
        screen.update()                           # the turn holds its breath
        assert screen._breath_s > 0.0
        mp3.sounded_frames = 0
        self._breathe(screen)
        assert mp3.sounded_frames == 0


def _song_with_a_rest(bar_ms=BAR_MS, bars=8, played=(0, 1, 6, 7)):
    """Notes in `played` bars only, so the rest between them is empty.

    The material this is about: a guitar track's inner rests are 4-6 s (part
    of the music) or 12 s and up (a section it does not play).
    """
    notes, measures = [], []
    for bar in range(bars):
        measures.append(MeasureInfo(index=bar, start_ms=bar * bar_ms,
                                    end_ms=(bar + 1) * bar_ms))
        if bar not in played:
            continue
        for beat in range(4):
            notes.append(NoteEvent(
                timestamp_ms=bar * bar_ms + beat * (bar_ms / 4.0),
                duration_ms=bar_ms / 5.0, midi_note=40, string=6,
                fret=7, measure=bar))
    return Timeline(notes, SongMetadata(title="t", tempo=120),
                    measures=measures)


def _at(song, ms):
    screen = PlayingScreen(song, config=Config())
    screen._audio_enabled = False
    screen._matcher = NoteMatcher(screen._timeline)
    screen._playback_ms = ms
    return screen


class TestNeverMoreThanABarBack:
    """*"Wenn dazwischen leere Takte sind, dann macht das keinen Sinn. Spring
    max. einen Takt zurueck und wenn es geht mind. 3 Toene."*

    Three onsets back is a distance in NOTES and the player counts in BARS,
    so on anything with a rest in it the two part company: the third-last
    onset can be four empty bars away. Every test in this class fails on the
    code before it -- the control is `TestThreeStrokesBack` above, whose
    fixture is four onsets a bar and where nothing changes at all.
    """

    def test_it_does_not_cross_an_empty_bar(self):
        """Bars 2-5 hold nothing, so the third-last onset is nine seconds
        back. Giving that back is not giving a passage back."""
        screen = _at(_song_with_a_rest(), 12_600.0)
        assert screen._rewind_for_pause() == 12_600.0
        assert screen._playback_ms == pytest.approx(
            12_000.0 - PAUSE_REWIND_LEAD_MS)

    def test_a_pause_inside_the_rest_gives_nothing_back(self):
        """No stroke in the last bar: nothing to count into, nothing to give
        back. Rewinding here landed in bar 1, five bars earlier."""
        screen = _at(_song_with_a_rest(), 8_000.0)
        assert screen._rewind_for_pause() is None
        assert screen._playback_ms == pytest.approx(8_000.0)
        assert screen._pause_rewinds == 0

    def test_it_takes_what_the_bar_holds_when_three_do_not_fit(self):
        """One stroke inside the cap is one stroke back, not three."""
        screen = _at(_song_with_a_rest(), 12_400.0)
        assert screen._rewind_for_pause() == 12_400.0
        assert screen._playback_ms == pytest.approx(
            12_000.0 - PAUSE_REWIND_LEAD_MS)

    def test_the_cap_is_read_off_the_bar_not_from_the_tempo(self):
        """So it follows a time signature change. 3/4 and 6/8 at one tempo
        are the same length of time and a different piece of music."""
        notes = [NoteEvent(timestamp_ms=t, duration_ms=200.0, midi_note=40,
                           string=6, fret=7)
                 for t in (1_000.0, 1_900.0, 3_000.0, 3_500.0)]

        def screen_with(bar_ms):
            measures = [MeasureInfo(index=i, start_ms=i * bar_ms,
                                    end_ms=(i + 1) * bar_ms)
                        for i in range(int(4_000.0 / bar_ms))]
            song = Timeline(notes, SongMetadata(title="t", tempo=120),
                            measures=measures)
            s = _at(song, 3_900.0)
            s._rewind_for_pause()
            return s._playback_ms

        assert screen_with(2_000.0) < screen_with(1_000.0), \
            "the longer bar has to give more back"

    def test_the_lead_in_may_step_past_the_cap(self):
        """A quarter of a second is not music. Landing ON the onset would
        have the note due the instant the countdown ends, which is the thing
        PAUSE_REWIND_LEAD_MS was measured to prevent."""
        notes = [NoteEvent(timestamp_ms=t, duration_ms=200.0, midi_note=40,
                           string=6, fret=7)
                 for t in (0.0, 1_000.0, 2_000.0)]
        measures = [MeasureInfo(index=0, start_ms=0.0, end_ms=2_000.0),
                    MeasureInfo(index=1, start_ms=2_000.0, end_ms=4_000.0)]
        song = Timeline(notes, SongMetadata(title="t", tempo=120),
                        measures=measures)
        screen = _at(song, 4_000.0)          # cap is exactly the onset
        screen._rewind_for_pause()
        assert screen._playback_ms == pytest.approx(
            2_000.0 - PAUSE_REWIND_LEAD_MS)
        assert 2_000.0 - screen._playback_ms >= 150.0, \
            "no room for the hit window after the countdown"

    def test_a_tab_with_no_bars_rewinds_as_it_always_did(self):
        """A key that silently does nothing is worse than one that does
        less, so no measure info means the old rule rather than no rewind."""
        notes = [NoteEvent(timestamp_ms=t, duration_ms=200.0, midi_note=40,
                           string=6, fret=7)
                 for t in (0.0, 4_000.0, 8_000.0, 12_000.0)]
        song = Timeline(notes, SongMetadata(title="t", tempo=120))
        screen = _at(song, 12_500.0)
        assert screen._rewind_for_pause() == 12_500.0
        assert screen._playback_ms == pytest.approx(
            4_000.0 - PAUSE_REWIND_LEAD_MS)

    def test_the_space_bar_really_honours_the_cap(self):
        """What the arithmetic cannot see is whether anything calls it."""
        screen = _at(_song_with_a_rest(), 0.0)
        screen.toggle_play()
        screen._playback_ms = 12_600.0
        screen._position_chosen = False
        screen.toggle_play()                      # pause
        screen.toggle_play()                      # play
        assert screen._playback_ms == pytest.approx(
            12_000.0 - PAUSE_REWIND_LEAD_MS)
        assert screen._breath_s == pytest.approx(PAUSE_COUNT_IN_S)

    def test_and_a_pause_in_the_rest_neither_rewinds_nor_counts_in(self):
        screen = _at(_song_with_a_rest(), 0.0)
        screen.toggle_play()
        screen._playback_ms = 8_000.0
        screen._position_chosen = False
        screen.toggle_play()
        screen.toggle_play()
        assert screen._playback_ms == pytest.approx(8_000.0)
        assert screen._breath_s == 0.0, \
            "a countdown into nothing is a picture standing still for no reason"


class _Capture:
    """A capture that hears whatever the test puts in it, once."""

    def __init__(self):
        self.pending: list[TimestampedNote] = []
        self.heard = 0.0

    def elapsed_ms(self):
        return self.heard

    def get_notes(self):
        notes, self.pending = self.pending, []
        return notes

    def get_strike_windows(self):
        return []

    def get_signal_db(self):
        return -120.0

    def get_tuner_data(self, raw=False):
        return (0.0, 0.0)

    def is_running(self):
        return True

    def stop(self):
        pass


def _strike(at_ms, onset=True):
    return TimestampedNote(
        note=DetectedNote(midi_note=40, frequency=82.4, confidence=1.0,
                          name="E2", is_onset=onset),
        timestamp_ms=at_ms)


class TestItWaitsForANotePlayed:
    """*"Wenn ich mit Maus oder Pfeiltasten wohin gefahren bin, dann darf die
    Pause keinen Sprung ausloesen, ausser ich haette dazwischen Noten
    gespielt."*

    The flag used to be spent by the song RUNNING ON, which is one frame
    after an arrow key -- so seeking while playing gave no protection at all
    and the report is exactly what follows: spool, press SPACE twice, and the
    song jumps back off the spot that was just chosen. Playing on is not
    evidence that anything was played; a strike is.
    """

    def _playing(self):
        screen = _screen()
        screen._audio_enabled = True
        screen._audio_capture = _Capture()
        screen.toggle_play()
        screen._position_chosen = False
        return screen

    def _frames(self, screen, n=3):
        for _ in range(n):
            screen._last_tick = time.perf_counter() - 0.05
            screen.update()

    def test_the_song_running_on_does_not_spend_it(self):
        screen = self._playing()
        screen.seek(3000.0)
        self._frames(screen)
        assert screen._position_chosen

    def test_so_pressing_pause_twice_does_not_jump_off_the_spot(self):
        screen = self._playing()
        screen.seek(3000.0)
        self._frames(screen)
        at = screen._playback_ms
        screen.toggle_play()                   # pause
        screen.toggle_play()                   # play
        assert screen._playback_ms == at
        assert screen._breath_s == 0.0

    def test_a_strike_spends_it(self):
        screen = self._playing()
        screen.seek(3000.0)
        self._frames(screen, 1)
        assert screen._position_chosen
        screen._audio_capture.pending = [_strike(screen._playback_ms)]
        self._frames(screen, 1)
        assert not screen._position_chosen

    def test_and_then_the_pause_does_give_the_strokes_back(self):
        screen = self._playing()
        screen.seek(3000.0)
        self._frames(screen, 1)
        screen._audio_capture.pending = [_strike(screen._playback_ms)]
        self._frames(screen)
        at = screen._playback_ms
        screen.toggle_play()
        screen.toggle_play()
        assert screen._playback_ms < at
        assert screen._breath_s == pytest.approx(PAUSE_COUNT_IN_S)

    def test_a_reading_that_is_not_a_strike_is_not_playing(self):
        """The contour readings arrive on the same queue every ~11.6 ms.

        Queued one frame on: the anchor armed by the seek throws the queue
        away on the very next frame, deliberately, so a strike put there
        would prove nothing either way.
        """
        screen = self._playing()
        screen.seek(3000.0)
        self._frames(screen, 1)
        screen._audio_capture.pending = [_strike(screen._playback_ms,
                                                 onset=False)]
        self._frames(screen)
        assert screen._position_chosen
        assert screen._session_strikes == 0

    def test_a_resume_is_not_playing_either(self):
        """Seek, resume, play nothing, pause, resume: still their spot."""
        screen = self._playing()
        screen.seek(3000.0)
        screen.toggle_play()                   # pause
        screen.toggle_play()                   # play
        self._frames(screen)
        at = screen._playback_ms
        screen.toggle_play()
        screen.toggle_play()
        assert screen._playback_ms == at

    def test_a_second_resume_does_not_rewind_again(self):
        """*"Ab und zu springt es weiter zurueck."*

        The flag was set by `seek` alone, so the spot a REWIND landed on was
        not a chosen spot and every further resume rewound again from it.
        One press of space too early during the count-in cost a whole bar.
        """
        screen = self._playing()
        self._frames(screen)
        screen._playback_ms = 5 * BAR_MS
        screen.toggle_play()
        screen.toggle_play()
        once = screen._playback_ms
        assert once < 5 * BAR_MS, "the first resume gives the strokes back"
        screen.toggle_play()
        screen.toggle_play()
        assert screen._playback_ms == once
        assert screen._pause_rewinds == 1

    def test_five_of_them_still_cost_one_bar_at_most(self):
        """Measured on the player's own tab before the fix: five pause and
        resumes with nothing played went 2.57 bars back."""
        screen = self._playing()
        self._frames(screen)
        screen._playback_ms = 5 * BAR_MS
        for _ in range(5):
            screen.toggle_play()
            screen.toggle_play()
        back = 5 * BAR_MS - screen._playback_ms
        assert back <= BAR_MS + PAUSE_REWIND_LEAD_MS
        assert screen._pause_rewinds == 1

    def test_but_a_strike_in_between_gives_them_back_again(self):
        """Playing the passage is what the floor exists for, so replaying it
        has to be able to happen twice."""
        screen = self._playing()
        self._frames(screen)
        screen._playback_ms = 5 * BAR_MS
        screen.toggle_play()
        screen.toggle_play()
        once = screen._playback_ms
        screen._breath_s = 0.0
        # One frame first: the anchor the resume armed drains both queues on
        # the next frame, so a strike put there proves nothing either way.
        self._frames(screen, 1)
        screen._audio_capture.pending = [_strike(screen._playback_ms)]
        self._frames(screen)
        at = screen._playback_ms
        screen.toggle_play()
        screen.toggle_play()
        assert screen._playback_ms < at
        assert screen._pause_rewinds == 2
        assert once != screen._playback_ms

    def test_the_mouse_is_the_same_key(self):
        """A click on the strip is a seek, so it is covered by being one."""
        screen = self._playing()
        self._frames(screen)
        screen.seek(5000.0)
        self._frames(screen)
        at = screen._playback_ms
        screen.toggle_play()
        screen.toggle_play()
        assert screen._playback_ms == at
