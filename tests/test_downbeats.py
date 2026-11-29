"""Bar times tracked off the recording, and the four faults that cost a day.

Each of the first four classes pins something that was measured wrong on the
way here rather than reasoned about, and each fails on the code as it stood:

* the sample rate is not negotiable and claiming it is not enough -- a 48 kHz
  decode labelled 44100 makes every reported time 8.8 % wrong IN SILENCE,
  which is the one way this module could fail while looking like it worked;
* the DBN's cost is the tempo band's, not the recording's length, and a flat
  per-second forecast was out by a factor of five on a slow song;
* a fast decode must not promise a fast matrix multiply;
* and a countdown that reads 0 s with forty seconds to go is worse than none.
"""

import json
import math
import struct
import wave

import numpy as np
import pytest

from pickhero.audio import downbeats
from pickhero.audio.autosync import Cancelled
from pickhero.tabs.timeline import (MeasureInfo, NoteEvent, SongMetadata,
                                    Timeline)


def _tab(bars=8, bpm=120.0, beats=4):
    """A tab of plain bars at one tempo, which is all the tracker reads."""
    bar_ms = beats * 60000.0 / bpm
    measures = [MeasureInfo(index=i, start_ms=i * bar_ms,
                            end_ms=(i + 1) * bar_ms, beats=beats,
                            beat_type=4) for i in range(bars)]
    notes = [NoteEvent(timestamp_ms=m.start_ms, duration_ms=bar_ms / beats,
                       midi_note=48, string=5, fret=3) for m in measures]
    return Timeline(notes=notes, measures=measures,
                    metadata=SongMetadata(tempo=int(bpm)))


class TestTheSampleRateIsNotNegotiable:
    """The one fault that would be invisible.

    `SignalProcessor` fed a plain array RECORDS the rate it is handed and does
    not resample, so 48 kHz samples labelled 44100 are framed at the wrong
    time scale and every bar time comes back 8.8 % out -- with no error
    anywhere. A Windows or CoreAudio device at its own rate decodes to exactly
    that, so this is the normal path on the player's machines and not an edge
    case.
    """

    def test_a_48k_decode_is_resampled_to_44100(self, monkeypatch):
        src = np.sin(np.arange(48000 * 2) * 0.01).astype(np.float32)
        monkeypatch.setattr(downbeats, "__name__", downbeats.__name__)
        from pickhero.audio import autosync
        monkeypatch.setattr(autosync, "decode", lambda p: (src, 48000))
        out, rate = downbeats._load_audio("ignored.mp3")
        assert rate == 48000
        # Two seconds of audio, however it arrived.
        assert out.shape[0] == pytest.approx(44100 * 2, abs=2)

    def test_a_44100_decode_is_left_exactly_alone(self, monkeypatch):
        src = np.sin(np.arange(44100) * 0.01).astype(np.float32)
        from pickhero.audio import autosync
        monkeypatch.setattr(autosync, "decode", lambda p: (src, 44100))
        out, rate = downbeats._load_audio("ignored.mp3")
        assert rate == 44100
        assert np.array_equal(out, src)

    def test_the_resample_keeps_the_pitch(self, monkeypatch):
        """A resampler that changed the pitch would move every onset too."""
        hz, n = 440.0, 48000 * 4
        src = np.sin(2 * np.pi * hz * np.arange(n) / 48000).astype(np.float32)
        from pickhero.audio import autosync
        monkeypatch.setattr(autosync, "decode", lambda p: (src, 48000))
        out, _ = downbeats._load_audio("ignored.mp3")
        spec = np.abs(np.fft.rfft(out * np.hanning(len(out))))
        peak = np.fft.rfftfreq(len(out), 1.0 / 44100)[int(np.argmax(spec))]
        assert peak == pytest.approx(hz, abs=1.0)


class TestTheDbnCostIsTheBandsNotTheLengths:
    """Fitted at 0.024 s per second of audio on two fast songs, the DBN then
    took 29 s where 6 were forecast on a 65 BPM one. The Viterbi runs over a
    state space whose size is the square of the beat period, so a slow band is
    a vast state space -- and the closed form has to match madmom's own.
    """

    @pytest.mark.parametrize("beats,band,states", [
        (4, (98.0, 163.0), 4900),
        (3, (84.0, 140.0), 4959),
        (4, (49.0, 81.0), 19208),
        (4, (74.0, 122.0), 8580),
        (4, (60.0, 100.0), 13120),
    ])
    def test_the_closed_form_matches_the_measured_state_counts(
            self, beats, band, states):
        assert downbeats.dbn_states(beats, band) == states

    def test_it_matches_what_madmom_really_builds(self):
        """The forecast rests on this, so it is checked against the source."""
        pytest.importorskip("madmom_infer")
        from madmom_infer.features.downbeats import (
            DBNDownBeatTrackingProcessor)
        for beats, lo, hi in [(4, 98, 163), (3, 84, 140), (4, 49, 81)]:
            dbn = DBNDownBeatTrackingProcessor(
                beats_per_bar=[beats], min_bpm=lo, max_bpm=hi,
                fps=downbeats.FPS)
            real = dbn.hmms[0].transition_model.num_states
            assert downbeats.dbn_states(beats, (lo, hi)) == real

    def test_a_slow_band_is_forecast_four_times_the_arithmetic(self):
        """The fault itself, asserted where it lives. Measured: the same
        25390 frames took 6.86 s at 98-163 and 23.46 s at 49-81. The TOTAL
        only moves from 37 s to 55 s, because the decode, the spectrograms
        and the networks are indifferent to the band -- which is why a test
        on the total would have passed on the broken flat-rate forecast."""
        fast = downbeats._stage_costs(254.0, False, 4, (98.0, 163.0))
        slow = downbeats._stage_costs(254.0, False, 4, (49.0, 81.0))
        assert slow["dbn"] > 3.5 * fast["dbn"]
        for stage in ("decode", "features", "nets"):
            assert slow[stage] == pytest.approx(fast[stage])
        assert downbeats.forecast_s(254.0, band=(49.0, 81.0)) > \
            1.4 * downbeats.forecast_s(254.0, band=(98.0, 163.0))

    def test_the_forecast_is_near_what_the_run_really_cost(self):
        """Measured: 277 s at 98-163 took 39.4 s, 254 s at 49-81 took 61.4."""
        assert downbeats.forecast_s(277.0, band=(98.0, 163.0)) == \
            pytest.approx(39.4, rel=0.25)
        assert downbeats.forecast_s(254.0, band=(49.0, 81.0)) == \
            pytest.approx(61.4, rel=0.25)


class TestTheTempoBand:
    """What the tab tells the tracker, and the two bounds that matter."""

    def test_the_band_never_spans_an_octave(self):
        """Double tempo is the measured failure: blind, What's Up came back
        at 136 downbeats for 80 bars. A band reaching twice its own floor
        lets the DBN choose either, so the ceiling is pulled under it."""
        for bpm in (40, 55, 65, 80, 100, 130, 180, 230):
            lo, hi = downbeats.constraints(_tab(bpm=bpm)).bpm_band
            assert hi < 2.0 * lo, bpm

    def test_the_band_holds_the_tabs_own_tempo(self):
        for bpm in (55, 65, 100, 130, 180):
            lo, hi = downbeats.constraints(_tab(bpm=bpm)).bpm_band
            assert lo <= bpm <= hi, bpm

    def test_a_recording_that_is_shorter_widens_the_band_to_reach_it(self):
        """A tab written at the wrong tempo is the fault the band survives,
        and the recording's own LENGTH is the one piece of evidence about it
        that needs no measurement at all."""
        tab = _tab(bars=80, bpm=65.0)
        tab_s = tab.duration_ms / 1000.0
        con = downbeats.constraints(tab, recording_s=tab_s * 0.85)
        assert con.implied_bpm == pytest.approx(65.0 / 0.85, rel=0.01)
        assert con.bpm_band[1] >= con.implied_bpm

    def test_the_commonest_signature_wins_not_the_first_bar(self):
        tab = _tab(bars=10, beats=3)
        tab.measures[0] = MeasureInfo(index=0, start_ms=0.0, end_ms=1000.0,
                                      beats=4, beat_type=4)
        assert downbeats.constraints(tab).beats_per_bar == 3

    def test_a_tab_with_no_bars_still_answers(self):
        empty = Timeline(notes=[], measures=[], metadata=SongMetadata())
        con = downbeats.constraints(empty)
        assert con.beats_per_bar >= 1
        assert con.bpm_band[0] < con.bpm_band[1] < 2.0 * con.bpm_band[0]


class TestTheCountdown:
    """Three faults, each of which shipped in a first version."""

    def test_there_is_none_until_the_length_is_known(self):
        """It read "0 s left" with forty seconds to go, because a forecast
        over an unknown length is zero.

        This asserted `None` for a day, and `None` is what took the app down
        at the first report of every downbeat run -- the line that draws the
        countdown compares against 0.0, and every source without a forecast
        already passes 0.0. So "no forecast" is ONE value, not two, and the
        thing being pinned here is that nothing is CLAIMED before the length
        is known. The caller says nothing at zero.
        """
        seen = []
        prog = downbeats._Progress(
            lambda f, w, left: seen.append((f, w, left)) or True)
        prog.say("download", "reading the recording")
        assert seen and not seen[-1][2]

    def test_a_fast_decode_does_not_promise_a_fast_matrix_multiply(self):
        """On a 321 s song the decode ran in 0.8 s against a 1.6 s forecast,
        so the bar extrapolated it onto the eight networks and promised 21 s
        of a 45 s run. Reading a file and running a BLSTM are not the same
        machine."""
        seen = []
        prog = downbeats._Progress(
            lambda f, w, left: seen.append(left) or True)
        prog.learn(321.0, False, 3, (84.0, 140.0))
        whole = downbeats.forecast_s(321.0, False, 3, (84.0, 140.0))
        prog.did_read(actual=0.01)      # a very fast read indeed
        prog.say("decode", "reading the recording")
        left = seen[-1]
        # Everything but the decode is still in front of it.
        assert left == pytest.approx(whole - prog._costs["decode"], rel=0.05)

    def test_the_spans_are_this_runs_own(self):
        """A fixed table put the DBN in the last 16 % of the bar, which is
        right at 130 BPM and wrong at 65, where it is nearly half the wait --
        so the bar stood still at 84 % for 23 seconds."""
        fast = downbeats._Progress(None)
        fast.learn(254.0, False, 4, (98.0, 163.0))
        slow = downbeats._Progress(None)
        slow.learn(254.0, False, 4, (49.0, 81.0))
        assert fast._spans["dbn"][0] > slow._spans["dbn"][0] + 0.15

    def test_the_bar_covers_the_whole_run_and_only_moves_forward(self):
        seen = []
        prog = downbeats._Progress(
            lambda f, w, left: seen.append(f) or True)
        prog.learn(100.0, False, 4, (100.0, 160.0))
        prog.say("download", "fetching", 1.0)
        prog.say("decode", "reading", 1.0)
        prog.say("features", "tracking", 1.0)
        for i in range(downbeats.NETS):
            prog.say("nets", "tracking", (i + 1) / downbeats.NETS)
        prog.say("dbn", "bar lines", 0.0)
        prog.say("dbn", "bar lines", 1.0)
        assert seen == sorted(seen)
        assert seen[-1] == pytest.approx(1.0)
        assert 0.0 < seen[0] <= downbeats.DOWNLOAD_SPAN

    def test_saying_no_abandons_the_run(self):
        prog = downbeats._Progress(lambda f, w, left: False)
        with pytest.raises(Cancelled):
            prog.say("download", "fetching")


class TestTheCacheMakesItOncePerSong:
    """Forty seconds is worth keeping, and keeping it in the wrong place or
    under the wrong key is worse than not keeping it."""

    def _tracked(self):
        return downbeats.Tracked(
            bar_times=(1.0, 3.0, 5.0), beat_times=(1.0, 2.0, 3.0),
            beats_per_bar=4, bpm_band=(100.0, 160.0), audio_s=7.0,
            took_s=40.0, bars_written=3)

    def test_it_round_trips(self, tmp_path):
        audio = tmp_path / "take.mp3"
        audio.write_bytes(b"x" * 2048)
        path = tmp_path / "song.downbeats.json"
        downbeats.write_cache(path, audio, self._tracked())
        back = downbeats.read_cache(path, audio)
        assert back is not None and back.from_cache
        assert back.bar_times == (1.0, 3.0, 5.0)
        assert back.beats_per_bar == 4

    def test_a_different_recording_is_refused(self, tmp_path):
        audio = tmp_path / "take.mp3"
        audio.write_bytes(b"x" * 2048)
        path = tmp_path / "song.downbeats.json"
        downbeats.write_cache(path, audio, self._tracked())
        audio.write_bytes(b"x" * 4096)          # another rip, another size
        assert downbeats.read_cache(path, audio) is None

    def test_copying_the_file_keyed_on_mtime_would_have_cost_forty_seconds(
            self, tmp_path):
        """Keyed on the modification time, carrying the songs folder to the
        other laptop would re-spend the whole measurement. Size, then."""
        import os
        audio = tmp_path / "take.mp3"
        audio.write_bytes(b"x" * 2048)
        path = tmp_path / "song.downbeats.json"
        downbeats.write_cache(path, audio, self._tracked())
        os.utime(audio, (1, 1))
        assert downbeats.read_cache(path, audio) is not None

    def test_a_stale_version_is_re_read_rather_than_believed(self, tmp_path):
        audio = tmp_path / "take.mp3"
        audio.write_bytes(b"x" * 2048)
        path = tmp_path / "song.downbeats.json"
        downbeats.write_cache(path, audio, self._tracked())
        data = json.loads(path.read_text())
        data["version"] = downbeats.CACHE_VERSION + 1
        path.write_text(json.dumps(data))
        assert downbeats.read_cache(path, audio) is None

    def test_a_broken_cache_is_a_track_to_compute_again(self, tmp_path):
        audio = tmp_path / "take.mp3"
        audio.write_bytes(b"x" * 2048)
        path = tmp_path / "song.downbeats.json"
        path.write_text("{not json at all")
        assert downbeats.read_cache(path, audio) is None

    def test_writing_where_it_cannot_write_does_not_raise(self, tmp_path):
        audio = tmp_path / "take.mp3"
        audio.write_bytes(b"x" * 16)
        downbeats.write_cache(tmp_path / "no" / "such" / "dir.json", audio,
                              self._tracked())

    def test_the_cache_sits_beside_the_tab_and_keeps_a_second_dot(self):
        """A tab called `foo.bar.gp` must not cache as `foo.downbeats.json`,
        which is the name a different song would take. This passes on a
        single `with_suffix` too -- that only replaces the last suffix -- and
        fails on the `with_suffix("").with_suffix(...)` this was first
        written as. Asserted as the property, since two spellings are right
        and a third is not.
        """
        got = downbeats.cache_path("/songs/foo.bar.gp")
        assert got.name == "foo.bar.downbeats.json"
        assert str(got.parent) == "/songs"
        assert downbeats.cache_path("/songs/plain.gp").name == \
            "plain.downbeats.json"
        assert downbeats.cache_path(None) is None


def _click_wav(path, seconds=8.0, bpm=120.0, rate=44100):
    """A click track, which has a beat and nothing else.

    The PHASE of the bar is deliberately not asserted anywhere: a bare click
    carries no cue for which beat is the first, so the tracker must choose
    one, and convicting it for choosing wrongly would be asking a question
    the audio cannot answer.
    """
    n = int(seconds * rate)
    out = np.zeros(n, dtype=np.float64)
    period = 60.0 / bpm
    for i in range(int(seconds / period)):
        at = int(i * period * rate)
        env = np.exp(-np.arange(900) / 120.0)
        tone = np.sin(2 * np.pi * 1800.0 * np.arange(900) / rate)
        out[at:at + 900] += env * tone * (1.0 if i % 4 else 1.6)
    out = np.clip(out, -0.9, 0.9)
    with wave.open(str(path), "wb") as fh:
        fh.setnchannels(1)
        fh.setsampwidth(2)
        fh.setframerate(rate)
        fh.writeframes(struct.pack("<%dh" % n,
                                   *(int(v * 32767) for v in out)))


@pytest.mark.skipif(not downbeats.weights_cached(),
                    reason="the 3.2 MB of weights are not on this machine, "
                           "and a suite must not fetch them")
class TestItReallyTracksRealAudio:
    """Through the real pipeline, because every other test here stubs it.

    Short on purpose -- eight seconds of audio is about a second of
    arithmetic -- and skipped rather than downloading, since a suite that
    needs the network is a suite that fails on a train.
    """

    def test_the_bars_come_out_at_the_written_spacing(self, tmp_path):
        wav = tmp_path / "click.wav"
        _click_wav(wav, seconds=10.0, bpm=120.0)
        tracked = downbeats.track(wav, _tab(bars=5, bpm=120.0),
                                  use_cache=False)
        assert tracked.bars >= 3
        # 4 beats at 120 BPM is 2 s. Only the SPACING is asserted.
        assert tracked.bar_gap == pytest.approx(2.0, abs=0.08)
        assert tracked.audio_s == pytest.approx(10.0, abs=0.1)
        assert len(tracked.beat_times) >= 4 * tracked.bars

    def test_the_second_run_is_the_cache_and_costs_nothing(self, tmp_path):
        wav = tmp_path / "click.wav"
        _click_wav(wav, seconds=10.0, bpm=120.0)
        tab = _tab(bars=5, bpm=120.0)
        fake_tab = tmp_path / "song.gp"
        fake_tab.write_bytes(b"not read, only named")
        first = downbeats.track(wav, tab, tab_path=fake_tab)
        assert not first.from_cache
        assert downbeats.cache_path(fake_tab).exists()
        again = downbeats.track(wav, tab, tab_path=fake_tab)
        assert again.from_cache
        assert again.bar_times == first.bar_times

    def test_the_progress_runs_from_a_fraction_to_one(self, tmp_path):
        wav = tmp_path / "click.wav"
        _click_wav(wav, seconds=8.0, bpm=120.0)
        seen = []
        downbeats.track(wav, _tab(bars=4, bpm=120.0),
                        progress=lambda f, w, left: seen.append(
                            (f, w, left)) or True,
                        use_cache=False)
        fracs = [f for f, _, _ in seen]
        assert fracs == sorted(fracs)
        assert fracs[-1] == pytest.approx(1.0)
        # The countdown says nothing before the decode and a real number
        # after it. "Nothing" is zero and not None: None reached the line
        # that draws it, which compares against 0.0, and took the app down
        # at the first report of every run.
        assert not seen[0][2]
        assert any(left > 0.0 for _, _, left in seen)
        assert any("net" in what for _, what, _ in seen)

    def test_it_can_be_abandoned_part_way(self, tmp_path):
        wav = tmp_path / "click.wav"
        _click_wav(wav, seconds=8.0, bpm=120.0)
        with pytest.raises(Cancelled):
            downbeats.track(wav, _tab(bars=4, bpm=120.0),
                            progress=lambda f, w, left: f < 0.3,
                            use_cache=False)
