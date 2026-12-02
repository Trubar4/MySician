"""How much audio the input hands over at once, and what scales with it.

*"Audio klingt immer noch schlecht"*, three builds running, and the answer
was in one line of his own run log that is not about sound at all:

    audio_clock_ratio   11.5813  (+10581.3 ms per second over 111 s
                                  measured, 1367 frame(s) skipped as gaps)
    audio_clock_pulled_ms  6250  worst error 78 ms (slack 25)

A ring supposedly delivering 9.6 s of audio over 111 s of song, on a run
with `dropped_buffers 0` and 492 strikes heard. Two counts in the same log
say what really happened: 1367 rejected frames over 137 s is **ten a
second**, and `worst_note_backlog 9` is **nine hops at once** -- so
PortAudio was handing over about 100 ms at a time where the app asked for
512 samples (11.6 ms). It had never been told what latency to negotiate, so
sounddevice's default `high` decided.

The stamp itself is innocent: a strike is stamped from the ring's own
sample counter and is exact whenever it arrives. What the block ruins is
everything the MAIN thread reads about audio time between two frames --
which is both of the clock loop's tolerances, and they were milliseconds
fitted against 11.6 ms of it.
"""

import pytest

import sounddevice as sd

from pickhero.audio import input as capture_input
from pickhero.audio.input import AudioCapture, MAX_DELIVERY_MS, _latency_ms
from pickhero.config import Config


class _FakeStream:
    """Enough of an InputStream to be opened and asked its latency."""

    opened: list[dict] = []

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        _FakeStream.opened.append(kwargs)
        self.latency = 0.1
        self.started = False

    def start(self):
        self.started = True


@pytest.fixture
def opened(monkeypatch):
    _FakeStream.opened = []
    monkeypatch.setattr(sd, "InputStream", _FakeStream)
    return _FakeStream.opened


def _capture():
    cap = AudioCapture(Config())
    cap._sample_rate = 44100
    return cap


class TestWhatTheStreamIsAskedFor:

    def test_the_app_asks_for_a_latency_at_all(self, opened):
        """It never used to, which is the whole of the fault."""
        _capture()._open_stream(None, 1, 44100, 512, "low")
        assert opened[0]["latency"] == "low"

    def test_the_setting_decides(self, opened):
        _capture()._open_stream(None, 1, 44100, 512, "high")
        assert opened[0]["latency"] == "high"

    def test_the_default_is_low(self):
        """A no-op where the blocks are already small (his Windows laptop
        reads `audio_clock_ratio 1.0009`) and the fix where they are not."""
        assert Config().audio.input_latency == "low"

    def test_the_stream_is_started(self, opened):
        cap = _capture()
        cap._open_stream(None, 1, 44100, 512, "low")
        assert cap._stream.started


class TestADeviceThatWillNotHaveIt:
    """A stream that does not open is a song with no input at all, which is
    a far worse answer than one with a bigger buffer."""

    def test_it_falls_back_to_the_device_default(self, monkeypatch):
        tries = []

        class Fussy(_FakeStream):
            def __init__(self, **kwargs):
                tries.append(kwargs)
                if "latency" in kwargs:
                    raise sd.PortAudioError("no")
                super().__init__(**kwargs)

        monkeypatch.setattr(sd, "InputStream", Fussy)
        cap = _capture()
        cap._open_stream(None, 1, 44100, 512, "low")
        assert len(tries) == 2
        assert "latency" not in tries[1]
        assert cap._stream.started

    def test_and_says_so(self, monkeypatch):
        """A request is not an outcome -- the rule `output.describe()`
        already follows for the mixer. A log that printed the request would
        name a buffer the device never gave it."""
        class Fussy(_FakeStream):
            def __init__(self, **kwargs):
                if "latency" in kwargs:
                    raise sd.PortAudioError("no")
                super().__init__(**kwargs)

        monkeypatch.setattr(sd, "InputStream", Fussy)
        cap = _capture()
        cap._open_stream(None, 1, 44100, 512, "low")
        assert cap.latency_asked == "low"
        assert cap.latency_used != "low"
        assert "low" in cap.latency_used

    def test_a_device_that_will_not_open_at_all_still_raises(self, monkeypatch):
        """Swallowing this would leave a screen with no input and nothing to
        say about it."""
        class Dead:
            def __init__(self, **kwargs):
                raise sd.PortAudioError("gone")

        monkeypatch.setattr(sd, "InputStream", Dead)
        with pytest.raises(sd.PortAudioError):
            _capture()._open_stream(None, 1, 44100, 512, "low")


class TestHowMuchArrivesAtOnce:

    def test_portaudios_own_answer_is_taken(self, opened):
        cap = _capture()
        cap._open_stream(None, 1, 44100, 512, "low")
        assert cap.delivery_ms == pytest.approx(100.0)

    def test_the_block_is_the_floor(self, monkeypatch):
        """Nothing can be delivered in less than one callback block, so a
        device reporting less than that has told us nothing."""
        class Tiny(_FakeStream):
            def __init__(self, **kwargs):
                super().__init__(**kwargs)
                self.latency = 0.0001

        monkeypatch.setattr(sd, "InputStream", Tiny)
        cap = _capture()
        cap._open_stream(None, 1, 44100, 512, "low")
        assert cap.delivery_ms == pytest.approx(512 * 1000.0 / 44100)

    def test_a_capture_that_never_started_still_answers(self):
        """`_audio_clock_slacks` asks this of whatever it is handed."""
        cap = AudioCapture(Config())
        assert cap.delivery_ms == 0.0
        assert cap.latency_used == ""


class TestTheReportedLatencyIsNotBelievedBlindly:
    """Everything downstream scales its tolerances by this, so a device
    reporting a silly number must not be able to make the clock loop blind."""

    class _Stream:
        def __init__(self, value):
            self.latency = value

    def test_seconds_become_milliseconds(self):
        assert _latency_ms(self._Stream(0.05)) == pytest.approx(50.0)

    def test_a_duplex_pair_reads_its_input_half(self):
        assert _latency_ms(self._Stream((0.02, 0.5))) == pytest.approx(20.0)

    @pytest.mark.parametrize("value", [0.4, 1e9, float("inf")])
    def test_anything_positive_is_capped(self, value):
        """One rule rather than two: a second "silly enough to ignore"
        bound would be two answers to one question."""
        assert _latency_ms(self._Stream(value)) == MAX_DELIVERY_MS

    @pytest.mark.parametrize(
        "value", [None, "soon", (), -0.1, 0.0, float("nan")])
    def test_nothing_unusable_gets_through(self, value):
        assert _latency_ms(self._Stream(value)) == 0.0

    def test_and_it_never_raises(self):
        class Rude:
            @property
            def latency(self):
                raise RuntimeError("no")

        assert _latency_ms(Rude()) == 0.0


class TestStartUsesIt:
    """The one caller, so the setting cannot be wired to nothing."""

    def test_start_passes_the_configured_latency(self, opened, monkeypatch):
        config = Config()
        config.audio.input_latency = "high"
        cap = AudioCapture(config)
        monkeypatch.setattr(cap, "_resolve_input_settings", lambda: (44100, 1))
        cap.start()
        assert opened[-1]["latency"] == "high"
        assert opened[-1]["blocksize"] == config.audio.hop_size


class TestAHalfOpenDeviceIsLetGo:

    def test_a_start_that_fails_closes_the_stream(self, monkeypatch):
        """A constructor that succeeded and a start() that did not leaves the
        device held -- and the retry would then fail for being busy rather
        than for the latency, which is a different fault with the same look.
        """
        closed = []

        class WontStart(_FakeStream):
            def start(self):
                if "latency" in self.kwargs:
                    raise sd.PortAudioError("no")
                super().start()

            def close(self):
                closed.append(self.kwargs.get("latency"))

        monkeypatch.setattr(sd, "InputStream", WontStart)
        cap = _capture()
        cap._open_stream(None, 1, 44100, 512, "low")
        assert closed == ["low"]
        assert cap._stream.started
        assert "low" in cap.latency_used and cap.latency_used != "low"


class TestTheRunLogNamesIt:
    """A tolerance that moves with the device cannot be looked up, and a run
    log that named only the device could not say how it delivers."""

    def test_the_line_carries_the_block_and_both_slacks(self):
        import io

        import pygame

        from pickhero.config import Config as C
        from pickhero.matcher import NoteMatcher
        from pickhero.tabs.loader import NoteEvent, SongMetadata
        from pickhero.tabs.timeline import Timeline
        from pickhero.ui.scrolling import PlayingScreen

        pygame.init()
        pygame.display.set_mode((320, 240))
        timeline = Timeline(
            [NoteEvent(timestamp_ms=0.0, duration_ms=100.0, midi_note=40,
                       string=6, fret=0, measure=0)],
            SongMetadata(title="t", tempo=120))
        screen = PlayingScreen(timeline, config=C(), song_key="t")
        screen._matcher = NoteMatcher(timeline, timing_window_ms=150.0)
        screen._audio_capture = _Burst()
        buffer = io.StringIO()
        screen._write_run_log(buffer)
        line = [ln for ln in buffer.getvalue().splitlines()
                if ln.startswith("input_delivery")][0]
        assert "100.0 ms at once" in line
        assert "latency device default (low was refused) (asked low)" in line
        assert "gap slack 400 ms" in line
        assert "pull slack 200 ms" in line

    def test_the_pulled_line_names_the_slack_that_decided(self):
        """`worst error 59 ms (slack 25)` on a device whose pull slack is 29.

        The worst error is only readable beside the threshold it was compared
        against, and that line printed the CONSTANT -- two readers of one
        answer, contradicting the `input_delivery` line two rows above it.
        The project has paid for exactly this once before, at `describe()`
        claiming a buffer for a mixer it had not opened.
        """
        import io

        import pygame

        from pickhero.config import Config as C
        from pickhero.matcher import NoteMatcher
        from pickhero.tabs.loader import NoteEvent, SongMetadata
        from pickhero.tabs.timeline import Timeline
        from pickhero.ui.scrolling import AUDIO_CLOCK_SLACK_MS, PlayingScreen

        pygame.init()
        pygame.display.set_mode((320, 240))
        timeline = Timeline(
            [NoteEvent(timestamp_ms=0.0, duration_ms=100.0, midi_note=40,
                       string=6, fret=0, measure=0)],
            SongMetadata(title="t", tempo=120))
        screen = PlayingScreen(timeline, config=C(), song_key="t")
        screen._matcher = NoteMatcher(timeline, timing_window_ms=150.0)
        screen._audio_capture = _Burst()
        buffer = io.StringIO()
        screen._write_run_log(buffer)
        line = [ln for ln in buffer.getvalue().splitlines()
                if ln.startswith("audio_clock_pulled_ms")][0]
        # _Burst hands over 100 ms at once, so the slack really applied is
        # 200 and the constant is 25. The premise of the test is that the two
        # differ at all.
        assert AUDIO_CLOCK_SLACK_MS != 200.0
        assert "(slack 200)" in line
        assert f"(slack {AUDIO_CLOCK_SLACK_MS:.0f})" not in line

    def test_and_on_a_small_block_it_is_the_floor(self):
        """The control: where the device delivers one hop, the constant IS
        the effective slack and the line must not change."""
        import io

        import pygame

        from pickhero.config import Config as C
        from pickhero.matcher import NoteMatcher
        from pickhero.tabs.loader import NoteEvent, SongMetadata
        from pickhero.tabs.timeline import Timeline
        from pickhero.ui.scrolling import AUDIO_CLOCK_SLACK_MS, PlayingScreen

        pygame.init()
        pygame.display.set_mode((320, 240))
        timeline = Timeline(
            [NoteEvent(timestamp_ms=0.0, duration_ms=100.0, midi_note=40,
                       string=6, fret=0, measure=0)],
            SongMetadata(title="t", tempo=120))
        screen = PlayingScreen(timeline, config=C(), song_key="t")
        screen._matcher = NoteMatcher(timeline, timing_window_ms=150.0)
        capture = _Burst()
        capture.delivery_ms = 11.6
        screen._audio_capture = capture
        buffer = io.StringIO()
        screen._write_run_log(buffer)
        line = [ln for ln in buffer.getvalue().splitlines()
                if ln.startswith("audio_clock_pulled_ms")][0]
        assert f"(slack {AUDIO_CLOCK_SLACK_MS:.0f})" in line


class _Burst:
    """A capture that answers the three questions the run log asks."""

    delivery_ms = 100.0
    latency_asked = "low"
    latency_used = "device default (low was refused)"

    def describe_device(self):
        return "stub"
