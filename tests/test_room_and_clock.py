"""Two numbers that were measuring something other than what they name.

Both were read off the player's own Shinedown run
(`run_Shinedown___Monsters_20261004_162405.txt`), and in both cases the tell
was a control that disagreed:

- `level_room_db -27.4` with `input_hears_the_room yes` in the log, against
  "room -63 dB -- input level was fine" on the completion screen a few
  seconds later, from the same function. The room was the MEDIAN of a rolling
  five-second window of not-playing audio, and the last five seconds before a
  song starts is the end of the count-in -- exactly when a player brushes a
  string or checks their sound.

- `audio_clock_ratio 0.9238`, a device supposedly losing 76 ms a second,
  beside `audio_clock_pulled_ms 21` (worst error 29 ms), a flat
  `strike_delay_median 410` and **0 %** of strikes over budget. The fix for
  this shipped a week earlier and guarded the wrong door: it cleared the
  baseline inside `_track_audio_clock`, and `update()` returns ABOVE that
  call while the song is paused. `TestTheClockRatioDoesNotMeasureItsOwnPauses`
  went green on the broken code because it called the helper by hand -- so
  these drive the real `update()`.
"""

import pytest

from pickhero import level
from pickhero.config import Config
from pickhero.ui import scrolling
from pickhero.ui.scrolling import PlayingScreen
from pickhero.tabs.timeline import Timeline
from pickhero.tabs.loader import NoteEvent
from tests.test_scrolling import _make_timeline


def _long_timeline():
    """Long enough that 300 frames of update() do not reach the last bar --
    the completion path stops the audio and writes a run log."""
    return Timeline(notes=[
        NoteEvent(timestamp_ms=i * 1000.0, duration_ms=400.0,
                  midi_note=40, string=6, fret=0) for i in range(600)])


class _Capture:
    """A ring buffer's sample counter and nothing else."""

    def __init__(self, rate=1.0):
        self.heard = 0.0
        self.rate = rate

    def elapsed_ms(self):
        return self.heard

    def get_notes(self):
        return []

    def get_strike_windows(self):
        return []

    def get_signal_db(self):
        return -120.0

    def get_tuner_data(self, raw=False):
        return (0.0, 0.0)

    def stop(self):
        pass

    def feed(self, ms):
        """Audio arriving, as the main thread would see it."""
        self.heard += ms


class _BurstCapture(_Capture):
    """A ring that hands over `block_ms` at a time and nothing in between.

    Which is what PortAudio did on the player's Mac: the app asks for 512
    samples (11.6 ms) and `latency='high'` had it handing over about nine
    blocks at once. Measured two ways in one run log -- 1367 frames rejected
    by the gap filter over 137 s is ten a second, and `worst_note_backlog 9`
    is the same number from the other side.
    """

    def __init__(self, block_ms, rate=1.0):
        super().__init__(rate)
        #: What `_audio_clock_slacks` reads. A real capture gets this from
        #: the latency PortAudio reports; here it is the thing being tested.
        self.delivery_ms = block_ms
        self._block = block_ms
        self._pending = 0.0

    def feed(self, ms):
        self._pending += ms
        while self._pending >= self._block:
            self._pending -= self._block
            self.heard += self._block


class TestTheRoomIsTheQuietestStretch:
    """A room measured over a stretch the player was not quiet for is not one."""

    def test_too_little_is_not_a_room(self):
        assert level.quietest_stretch([-70.0] * (level.ROOM_SAMPLES - 1)) is None

    def test_the_quiet_half_wins_over_the_average(self):
        """Fails on a median of the whole window, which lands in between."""
        noisy = [-27.0] * level.ROOM_SAMPLES
        quiet = [-63.0] * level.ROOM_SAMPLES
        assert level.quietest_stretch(noisy + quiet) == pytest.approx(-63.0)
        assert level.quietest_stretch(quiet + noisy) == pytest.approx(-63.0)

    def test_one_quiet_frame_cannot_define_a_room(self):
        """Chosen by the stretch's own median, not by its minimum."""
        samples = [-27.0] * (level.ROOM_SAMPLES * 2)
        samples[level.ROOM_SAMPLES] = -120.0
        assert level.quietest_stretch(samples) == pytest.approx(-27.0)

    def test_the_newest_audio_is_always_in_a_stretch(self):
        """A run that stopped mid-step still has its last stretch measured."""
        n = level.ROOM_SAMPLES * 2 + level.ROOM_STEP - 1
        samples = [-20.0] * (n - level.ROOM_SAMPLES) + [-80.0] * level.ROOM_SAMPLES
        assert level.quietest_stretch(samples) == pytest.approx(-80.0)


class TestTheScreensRoom:
    """The same rule, through the screen that reads it."""

    def _screen(self):
        screen = PlayingScreen(_make_timeline(), config=Config())
        screen._playing = False
        screen._playback_ms = -2000.0
        return screen

    def _hear(self, screen, db, frames):
        for _ in range(frames):
            screen._track_levels(db)

    def test_a_brushed_string_in_the_count_in_does_not_become_the_room(self):
        """His run: -27 dB over the count-in, then genuine quiet.

        Fails on the rolling median, which reports the midpoint of the two.
        """
        self._hear(screen := self._screen(), -27.0, 150)
        self._hear(screen, -63.0, 150)
        assert screen.room_db() == pytest.approx(-63.0)

    def test_the_room_only_ever_comes_down(self):
        """A room that rose would raise the automatic gate with it, and a gate
        that deletes a strike costs a note nothing downstream can recover.
        """
        self._hear(screen := self._screen(), -70.0, 150)
        assert screen.room_db() == pytest.approx(-70.0)
        self._hear(screen, -20.0, level.ROOM_WINDOW * 2)
        assert screen.room_db() == pytest.approx(-70.0)

    def test_the_verdict_follows(self):
        """His run reproduced: `input_hears_the_room` was a false alarm.

        250 noisy frames against 100 quiet ones is the shape that made the
        rolling median land on -27.4 -- within QUIET_MARGIN_DB of a playing
        median of -24.9, which is what raised it.
        """
        self._hear(screen := self._screen(), -27.0, 250)
        self._hear(screen, -63.0, 100)
        screen._level_samples = [-8.4, -24.9, -24.9, -40.0]
        report = screen._level_report()
        assert not report.hears_the_room
        assert report.verdict != "room"


class TestTheClockRatioSurvivesAPause:
    """Driven through the real `update()`, because that is where it broke."""

    def _screen(self):
        screen = PlayingScreen(_long_timeline(), config=Config())
        screen._audio_enabled = False
        screen._matcher = type("M", (), {"audio_offset_ms": 0.0})()
        screen._playing = True
        screen._playback_ms = 1000.0
        screen._last_tick = None
        return screen

    def _run(self, screen, capture, frames, device_rate=1.0, step=0.0167):
        import time
        now = time.perf_counter()
        for _ in range(frames):
            now += step
            screen._last_tick = now - step
            if screen._playing:
                capture.feed(step * 1000.0 * device_rate)
            screen._update_now = now
            _patched_update(screen, now)

    def test_a_pause_is_not_a_drifting_device(self):
        screen = self._screen()
        capture = _Capture()
        screen._audio_capture = capture

        self._run(screen, capture, 60)            # a second of honest playing
        screen._playing = False
        self._run(screen, capture, 10)            # paused...
        capture.heard += 10_000.0                 # ...for ten seconds
        screen._playing = True
        self._run(screen, capture, 60)

        assert screen._audio_clock_heard_ms > 1000.0
        ratio = screen._audio_clock_song_ms / screen._audio_clock_heard_ms
        assert ratio == pytest.approx(1.0, abs=0.02)

    def test_a_device_that_really_drifts_is_still_reported(self):
        """The control: the fix must not make the measurement blind."""
        screen = self._screen()
        capture = _Capture()
        screen._audio_capture = capture
        self._run(screen, capture, 240, device_rate=0.95)
        ratio = screen._audio_clock_song_ms / screen._audio_clock_heard_ms
        assert ratio == pytest.approx(1.0 / 0.95, abs=0.01)

    def test_a_skipped_gap_is_counted_and_not_averaged_in(self):
        screen = self._screen()
        capture = _Capture()
        screen._audio_capture = capture
        self._run(screen, capture, 60)
        before = screen._audio_clock_gaps
        capture.heard += 5_000.0                  # the counter jumped
        self._run(screen, capture, 2)
        assert screen._audio_clock_gaps == before + 1


def _patched_update(screen, now):
    """`update()` with its perf_counter pinned, so a frame is exactly 16.7 ms.

    A real busy wait cannot be tested by freezing time -- but this loop only
    needs the frame LENGTH to be known, and that is one monkeypatch deep.
    """
    import pickhero.ui.scrolling as mod
    real = mod.time.perf_counter
    mod.time.perf_counter = lambda: now
    try:
        screen.update()
    finally:
        mod.time.perf_counter = real


class TestTheSlackFollowsTheDeliveryBlock:
    """A machine that hands over nine blocks at once broke both tolerances.

    From the player's own Mac run (`run_Trans_Siberian_Orchestra___Carol_Of_
    The__20261201_201907.txt`): `audio_clock_ratio 11.5813` -- a ring
    supposedly delivering 9.6 s of audio over 111 s of song, on a run with
    `dropped_buffers 0` and 492 strikes heard -- and `audio_clock_pulled_ms
    6250`, worst error 78 ms, on a device whose own clock was fine.

    Both numbers are one cause. `AUDIO_CLOCK_GAP_SLACK_MS` (50) and
    `AUDIO_CLOCK_SLACK_MS` (25) were fitted against 512 samples at 44.1 kHz,
    and at a 100 ms block the gap filter rejects exactly the frames where
    audio ARRIVED (100 against a 17 ms frame) and keeps the ones where none
    did (0 against 17) -- so the ratio is built from the frames that carry no
    information, and the pull chases a sawtooth a quarter of its own slack.

    The `*_BLOCKS = 0` control in each test is the old rule exactly, so every
    one of these is shown to fail on the code before the fix.
    """

    def _screen(self):
        """Started with the clocks already agreed, so the only error left to
        measure is the quantisation itself."""
        screen = PlayingScreen(_long_timeline(), config=Config())
        screen._audio_enabled = False
        screen._matcher = type("M", (), {"audio_offset_ms": 0.0})()
        screen._playing = True
        screen._playback_ms = 0.0
        screen._last_tick = None
        return screen

    _run = TestTheClockRatioSurvivesAPause._run

    def test_the_floors_are_what_a_small_block_gets(self):
        """The machine both constants were measured on is unchanged."""
        screen = self._screen()
        screen._audio_capture = _Capture()
        assert screen._audio_clock_slacks() == (
            scrolling.AUDIO_CLOCK_GAP_SLACK_MS, scrolling.AUDIO_CLOCK_SLACK_MS)

    def test_a_big_block_widens_both(self):
        screen = self._screen()
        screen._audio_capture = _BurstCapture(100.0)
        gap, pull = screen._audio_clock_slacks()
        assert gap == pytest.approx(100.0 * scrolling.AUDIO_CLOCK_GAP_SLACK_BLOCKS)
        assert pull == pytest.approx(100.0 * scrolling.AUDIO_CLOCK_SLACK_BLOCKS)

    def test_a_capture_that_says_nothing_still_answers(self):
        """A stub, an older capture, a stream that never opened: the floors."""
        screen = self._screen()
        screen._audio_capture = type("C", (), {"delivery_ms": "?"})()
        assert screen._audio_clock_slacks() == (
            scrolling.AUDIO_CLOCK_GAP_SLACK_MS, scrolling.AUDIO_CLOCK_SLACK_MS)

    def test_bursts_are_read_as_a_clock_and_not_as_gaps(self):
        """His 11.58. Fails on the old rule: nothing is ever accumulated."""
        screen = self._screen()
        capture = _BurstCapture(100.0)
        screen._audio_capture = capture
        self._run(screen, capture, 240)
        assert screen._audio_clock_heard_ms > 1000.0
        ratio = screen._audio_clock_song_ms / screen._audio_clock_heard_ms
        assert ratio == pytest.approx(1.0, abs=0.05)

    def test_the_old_rule_accumulated_nothing_at_all(self, monkeypatch):
        """The control, and it is the fault itself: with the tolerance in
        milliseconds the frames with the audio in them are the rejected ones.
        """
        monkeypatch.setattr(scrolling, "AUDIO_CLOCK_GAP_SLACK_BLOCKS", 0.0)
        screen = self._screen()
        capture = _BurstCapture(100.0)
        screen._audio_capture = capture
        self._run(screen, capture, 240)
        assert screen._audio_clock_heard_ms == 0.0
        assert screen._audio_clock_gaps > 20

    def test_the_quantisation_is_not_chased(self):
        """`audio_clock_pulled_ms 6250` on a run that needed none.

        The strike's own stamp comes from the ring's sample counter and is
        exact whenever it arrives, so a frame-loop reading that lags by part
        of a block is noise with nothing behind it -- and correcting it puts
        that noise into the one offset every strike is stamped against.
        """
        screen = self._screen()
        capture = _BurstCapture(100.0)
        screen._audio_capture = capture
        self._run(screen, capture, 240)
        assert screen._audio_clock_pulled_ms == pytest.approx(0.0, abs=1.0)

    def test_the_old_rule_chased_it_all_the_way(self, monkeypatch):
        monkeypatch.setattr(scrolling, "AUDIO_CLOCK_SLACK_BLOCKS", 0.0)
        screen = self._screen()
        capture = _BurstCapture(100.0)
        screen._audio_capture = capture
        self._run(screen, capture, 240)
        assert screen._audio_clock_pulled_ms > 100.0

    def test_a_real_drift_is_still_tracked_through_the_bursts(self):
        """The control that matters: the wider slack must not make the loop
        blind. A device losing 5 % is still corrected, and still reported.
        """
        screen = self._screen()
        capture = _BurstCapture(100.0)
        screen._audio_capture = capture
        self._run(screen, capture, 600, device_rate=0.95)
        ratio = screen._audio_clock_song_ms / screen._audio_clock_heard_ms
        assert ratio == pytest.approx(1.0 / 0.95, abs=0.02)
        assert screen._audio_clock_pulled_ms > 100.0
