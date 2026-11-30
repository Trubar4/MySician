"""Slowing a recording down without taking its pitch with it.

The whole reason this module exists is that playing a file slower drops its
pitch -- 80 % speed is four semitones flat, which is not a backing track any
more. So the test that matters is not "is it the right length" but "is it
still the same note", and both are here.
"""

import numpy as np
import pytest

from pickhero.audio import timestretch


def _tone(seconds=4.0, freq=220.0, rate=44100):
    t = np.arange(int(rate * seconds)) / rate
    # Two partials, because a pure sine is the one signal every stretch
    # algorithm gets right and would prove nothing.
    return (0.4 * np.sin(2 * np.pi * freq * t)
            + 0.25 * np.sin(2 * np.pi * freq * 3 * t)).astype(np.float32)


def _dominant(samples, rate=44100):
    mono = samples[:, 0] if samples.ndim > 1 else samples
    spectrum = np.abs(np.fft.rfft(mono * np.hanning(len(mono))))
    return np.fft.rfftfreq(len(mono), 1 / rate)[int(np.argmax(spectrum))]


class TestThePitchSurvives:
    """A backing track four semitones flat is worse than no backing track."""

    @pytest.mark.parametrize("factor", [1.25, 1.5, 2.0])
    def test_the_note_is_unchanged(self, factor):
        out = timestretch.stretch(_tone(), factor)
        assert _dominant(out) == pytest.approx(220.0, abs=2.0)

    def test_resampling_would_have_failed_this_test(self):
        """The check has teeth: the obvious wrong implementation fails it.

        Stretching by repeating samples -- which is what playing the file
        slower does -- moves 220 Hz to 176 Hz, a major third down.
        """
        resampled = np.repeat(_tone(), 5)[::4]     # 1.25x longer, naively
        assert _dominant(resampled) < 200.0


class TestTheLength:
    @pytest.mark.parametrize("factor", [1.11, 1.25, 2.0])
    def test_it_comes_out_the_length_it_was_asked_for(self, factor):
        source = _tone()
        out = timestretch.stretch(source, factor)
        assert len(out) == pytest.approx(len(source) * factor, rel=0.01)

    def test_full_speed_is_left_alone(self):
        source = _tone(seconds=1.0)
        out = timestretch.stretch(source, 1.0)
        assert np.array_equal(out[:, 0], source)

    def test_something_too_short_to_stretch_is_returned_as_it_is(self):
        source = _tone(seconds=0.05)
        assert len(timestretch.stretch(source, 1.5)) == len(source)


class TestItStillSoundsLikeMusic:
    def test_the_loudness_is_kept(self):
        """Overlap-add with the windows in the wrong places cancels itself,
        and the give-away is a quieter result."""
        source = _tone()
        out = timestretch.stretch(source, 1.25)
        assert out.std() == pytest.approx(source.std(), rel=0.15)

    def test_nothing_comes_back_as_silence_or_nonsense(self):
        out = timestretch.stretch(_tone(), 1.5)
        assert np.isfinite(out).all()
        assert np.abs(out).max() > 0.1

    def test_a_stereo_file_stays_stereo(self):
        mono = _tone()
        stereo = np.stack([mono, np.roll(mono, 200)], axis=1)
        out = timestretch.stretch(stereo, 1.25)
        assert out.shape[1] == 2

    def test_the_two_sides_are_not_torn_apart(self):
        """Sliding the channels by different amounts would smear the image, so
        the similarity search runs on one summed signal."""
        mono = _tone()
        stereo = np.stack([mono, mono], axis=1)
        out = timestretch.stretch(stereo, 1.25)
        assert np.allclose(out[:, 0], out[:, 1])


class TestTheCache:
    """A whole song takes seconds to stretch. Twice would be unforgivable."""

    def test_the_name_changes_with_the_speed(self, tmp_path):
        song = tmp_path / "a.ogg"
        song.write_bytes(b"x")
        assert (timestretch.cache_name(song, 0.8)
                != timestretch.cache_name(song, 0.9))

    def test_the_name_changes_when_the_recording_does(self, tmp_path):
        song = tmp_path / "a.ogg"
        song.write_bytes(b"x")
        before = timestretch.cache_name(song, 0.8)
        song.write_bytes(b"a different recording entirely")
        assert timestretch.cache_name(song, 0.8) != before

    def test_an_existing_stretch_is_not_built_again(self, tmp_path, monkeypatch):
        song = tmp_path / "a.ogg"
        song.write_bytes(b"x")
        cache = tmp_path / "cache"
        cache.mkdir()
        (cache / timestretch.cache_name(song, 0.8)).write_bytes(b"wav")
        monkeypatch.setattr(timestretch, "_decode",
                            lambda p: pytest.fail("decoded a cached file"))
        assert timestretch.build(song, 0.8, cache).exists()

    def test_it_writes_a_file_that_can_be_read_back(self, tmp_path, monkeypatch):
        import wave
        song = tmp_path / "a.ogg"
        song.write_bytes(b"x")
        source = np.stack([_tone(seconds=2.0)] * 2, axis=1)
        monkeypatch.setattr(timestretch, "_decode", lambda p: (source, 44100))
        built = timestretch.build(song, 0.5, tmp_path / "cache")
        with wave.open(str(built)) as handle:
            assert handle.getnchannels() == 2
            assert handle.getframerate() == 44100
            assert handle.getnframes() == pytest.approx(len(source) * 2, rel=0.01)

    def test_an_interrupted_build_leaves_no_usable_file_behind(
            self, tmp_path, monkeypatch):
        """A half-written file would look exactly like a cache hit ever after."""
        song = tmp_path / "a.ogg"
        song.write_bytes(b"x")
        cache = tmp_path / "cache"

        def explode(path, samples, rate):
            path.write_bytes(b"half a file")
            raise OSError("disk full")

        monkeypatch.setattr(timestretch, "_decode",
                            lambda p: (_tone(seconds=2.0), 44100))
        monkeypatch.setattr(timestretch, "_write_wav", explode)
        with pytest.raises(OSError):
            timestretch.build(song, 0.8, cache)
        assert not (cache / timestretch.cache_name(song, 0.8)).exists()

    def test_the_cache_does_not_grow_without_limit(self, tmp_path):
        cache = tmp_path / "cache"
        cache.mkdir()
        for i in range(timestretch.MAX_CACHED + 6):
            (cache / f"{i:03d}.wav").write_bytes(b"x")
        timestretch._prune(cache)
        assert len(list(cache.glob("*.wav"))) == timestretch.MAX_CACHED


class TestNearbySpeedsAreDifferentFiles:
    """The readable part of the name is rounded to whole percent.

    That was enough while the speed moved in 5 % steps. A per-song speed
    correction moves in fractions of one, so two corrections a third of a
    percent apart both read "099" -- and without the tempo in the hash they
    would share a file, so a second attempt at syncing a recording would
    silently play the copy built for the first.
    """

    def test_a_third_of_a_percent_apart_do_not_collide(self, tmp_path):
        f = tmp_path / "song.mp3"
        f.write_bytes(b"x" * 10)
        a = timestretch.cache_name(f, 0.9891)
        b = timestretch.cache_name(f, 0.9932)
        assert a != b
        assert a.split("_")[1] == b.split("_")[1] == "099"

    def test_the_same_speed_is_the_same_file(self, tmp_path):
        f = tmp_path / "song.mp3"
        f.write_bytes(b"x" * 10)
        assert (timestretch.cache_name(f, 0.9891)
                == timestretch.cache_name(f, 0.9891))


# ── The second engine ───────────────────────────────────────────────────────
# `python-stretch` (Signalsmith Stretch) builds the same copy a different
# way, behind Shift+X. It is an OPTIONAL dependency and the rules that matter
# are the ones that keep it from becoming a hard one, and the ones that keep
# a copy built by one engine from being served for the other.

needs_signalsmith = pytest.mark.skipif(
    bool(timestretch.available("signalsmith")),
    reason=timestretch.available("signalsmith") or "")


class TestAnEngineThatIsNotThereIsNotAFault:
    def test_wsola_is_always_available(self):
        assert timestretch.available("wsola") == ""

    def test_an_unknown_engine_says_so_rather_than_raising(self):
        assert "no such stretch engine" in timestretch.available("nope")

    def test_an_absent_engine_is_a_sentence_and_not_an_exception(self,
                                                                monkeypatch):
        """An optional dependency may never become a hard one: the app opens,
        the song plays, and exactly one engine is missing."""
        monkeypatch.setattr(timestretch, "_AVAILABLE", {})
        import builtins
        real = builtins.__import__

        def refuse(name, *args, **kwargs):
            if name == "python_stretch":
                raise ImportError("no")
            return real(name, *args, **kwargs)

        monkeypatch.setattr(builtins, "__import__", refuse)
        why = timestretch.available("signalsmith")
        assert why and "pip install python-stretch" in why

    def test_the_advice_carries_no_placeholder(self, monkeypatch):
        """The fluidsynth advice once named `<soundfont>.sf2` and the player
        ran it verbatim, as anybody would."""
        monkeypatch.setattr(timestretch, "_AVAILABLE", {})
        import builtins
        real = builtins.__import__

        def refuse(name, *args, **kwargs):
            if name == "python_stretch":
                raise ImportError("no")
            return real(name, *args, **kwargs)

        monkeypatch.setattr(builtins, "__import__", refuse)
        assert "<" not in timestretch.available("signalsmith")

    def test_a_build_falls_back_rather_than_refusing_the_song(self, tmp_path,
                                                              monkeypatch):
        """The caller says so on screen; the build just produces something
        playable."""
        monkeypatch.setattr(timestretch, "available",
                            lambda engine: "" if engine == "wsola" else "no")
        asked = []
        monkeypatch.setattr(timestretch, "_decode",
                            lambda path: (_tone()[:, None], 44100))
        monkeypatch.setattr(
            timestretch, "stretch",
            lambda s, f, p=None, engine="wsola", rate=44100:
                asked.append(engine) or s)
        built = timestretch.build(tmp_path / "x.mp3", 0.8, tmp_path / "c",
                                  engine="signalsmith")
        assert asked == ["wsola"]
        # ...and under the name WSOLA's copy would have had, so the next run
        # at the default engine finds it rather than building it again.
        assert built.name == timestretch.cache_name(tmp_path / "x.mp3", 0.8)


class TestTheCacheKeyCarriesTheEngine:
    """Or switching engines serves the other one's file -- which would make
    an A/B compare one engine with itself, and is the fault the sync rate
    caused once already."""

    def test_two_engines_are_two_files(self, tmp_path):
        song = tmp_path / "x.mp3"
        song.write_bytes(b"x")
        assert (timestretch.cache_name(song, 0.8, engine="wsola")
                != timestretch.cache_name(song, 0.8, engine="signalsmith"))

    def test_the_default_engine_keeps_the_name_it_always_had(self, tmp_path):
        """Every copy already cached on the player's two laptops stays valid.
        Same rule as `song_tempo_factors` not storing 1.0."""
        song = tmp_path / "x.mp3"
        song.write_bytes(b"x")
        plain = timestretch.cache_name(song, 0.8)
        assert plain == timestretch.cache_name(song, 0.8, engine="wsola")
        assert timestretch.DEFAULT_ENGINE not in plain

    def test_the_name_says_which_engine_built_it(self, tmp_path):
        song = tmp_path / "x.mp3"
        song.write_bytes(b"x")
        assert "sign" in timestretch.cache_name(song, 0.8,
                                                engine="signalsmith")


@needs_signalsmith
class TestSignalsmithKeepsTheClaimsWsolaKeeps:
    def test_the_length_is_exact(self):
        """An unchanged length is what keeps every sync point, every offset
        and the whole sync map still describing the file."""
        source = _tone(seconds=4.0)
        for factor in (1.25, 1.5, 2.0):
            out = timestretch.stretch(source, factor, None, "signalsmith")
            assert len(out) == int(round(len(source) * factor)), factor

    def test_and_the_end_of_the_copy_still_carries_MUSIC(self):
        """Which is the half the length alone cannot say, and the first
        version of this class could not fail.

        The engine reports 2646 samples of ramp-up -- a constant 60 ms at
        every speed -- so the head has to be cut; cutting it without feeding
        the extra input makes the copy 60 ms short, and the defensive pad
        that keeps the LENGTH right then fills that with silence. The length
        assertion above passes either way. What a dropped tail really costs
        is the last tenth of a second of the song, so that is what is asked
        about."""
        source = _tone(seconds=4.0)
        out = timestretch.stretch(source, 1.25, None, "signalsmith")
        # Against the copy's OWN level, so this says nothing about how loud
        # the take happened to be.
        last = float(np.sqrt(np.mean(out[-int(44100 * 0.02):, 0] ** 2)))
        whole = float(np.sqrt(np.mean(out[:, 0] ** 2)))
        assert last > 0.25 * whole, (last, whole)

    def test_the_pitch_is_unchanged(self):
        source = _tone()
        out = timestretch.stretch(source, 1.5, None, "signalsmith")
        assert abs(_dominant(out) - _dominant(source)) < 3.0

    def test_stereo_stays_stereo(self):
        mono = _tone()
        stereo = np.stack([mono, mono * 0.5], axis=1)
        out = timestretch.stretch(stereo, 1.25, None, "signalsmith")
        assert out.shape[1] == 2
        assert out.dtype == np.float32
        # and the channels are not swapped or summed
        assert abs(np.abs(out[:, 1]).max() / np.abs(out[:, 0]).max() - 0.5) < 0.1

    def test_it_reports_only_what_it_can_report(self):
        """One opaque call, so 0 and 1 and nothing between -- which is why
        the HUD counts seconds instead of showing a percentage that would
        stand still."""
        seen = []
        timestretch.stretch(_tone(), 1.25,
                            lambda f: seen.append(f) or True, "signalsmith")
        assert seen == [0.0, 1.0]

    def test_a_build_nobody_wants_is_abandoned_before_the_work(self):
        with pytest.raises(timestretch.Cancelled):
            timestretch.stretch(_tone(), 1.25, lambda f: False, "signalsmith")

    def test_a_varying_rate_is_wsola_whatever_is_asked_for(self):
        """Measured rather than preferred: the binding is not stateful across
        calls, so bending the factor means blocks and every block boundary
        carries its own fade-in -- a steady sine in 1, 8 and 64 blocks comes
        back with 1, 10 and 61 frames under half the median envelope."""
        source = _tone()
        asked = timestretch.stretch(source, lambda p: 1.5, None,
                                    "signalsmith")
        wsola = timestretch.stretch(source, lambda p: 1.5, None, "wsola")
        assert len(asked) == len(wsola)
        assert np.array_equal(asked, wsola)
