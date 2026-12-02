"""A recording as a backing track, kept in step with the scrolling tab.

The MIDI backing is generated from the same timeline as the notes and can be
told exactly where to be. A recording has its own clock, running in the sound
card, and the only control available is "start from here" -- so what is tested
here is the correcting, the switching, and the two limits that make the whole
feature honest: a recording cannot be slowed down, and its encoder padding
cannot be derived.
"""

import time
import threading

import pygame
import pytest

from pickhero.audio import syncmap, timestretch

from pickhero.audio.mp3_playback import (
    MIN_RESYNC_GAP_MS, RESYNC_MS, Mp3Player,
)
from pickhero.config import Config
from pickhero.tabs.timeline import NoteEvent, SongMetadata, Timeline
from pickhero.ui import scrolling
from pickhero.ui.scrolling import _get_font


def _break(at_s, jump_s, bars=4.0, gap_s=6.0):
    """A real `autosync.Break`, never a stand-in for one.

    The report's shape is what the app reads, so a fixture that invented its
    own tuple would go on passing after the real one changed -- which is how
    four tests here went green on a report nothing produced any more.
    """
    from pickhero.audio import autosync
    bar_s = None if bars is None else abs(jump_s) / bars
    return autosync.Break(at_s=at_s, before_s=at_s - gap_s, jump_s=jump_s,
                          bars=bars, bar_s=bar_s)
from pickhero.ui.scrolling import PlayingScreen


def _timeline():
    notes = [NoteEvent(timestamp_ms=1000.0, duration_ms=400.0, midi_note=40,
                       string=6, fret=0, measure=0)]
    return Timeline(notes, SongMetadata(title="Test", tempo=100))


class _FakeMusic:
    """pygame.mixer.music, with a clock the test drives."""

    def __init__(self):
        self.elapsed = 0
        self.started_at: list[float] = []
        self.playing = False

    def stop(self):
        self.playing = False

    def play(self, loops=0, start=0.0):
        self.started_at.append(start)
        self.playing = True
        self.elapsed = 0

    def get_pos(self):
        return self.elapsed if self.playing else -1

    def load(self, path):
        pass

    def unload(self):
        pass


@pytest.fixture
def music(monkeypatch, tmp_path):
    fake = _FakeMusic()
    monkeypatch.setattr(pygame.mixer, "music", fake)
    monkeypatch.setattr(pygame.mixer, "get_init", lambda: True)
    return fake


@pytest.fixture
def song_file(tmp_path):
    path = tmp_path / "backing.mp3"
    path.write_bytes(b"not really an mp3, but it exists")
    return path


class TestFollowingTheSong:
    def test_it_starts_from_the_position_it_is_given(self, music, song_file):
        player = Mp3Player(song_file)
        assert player.open()
        player.update(4000.0)
        assert music.started_at == [4.0]

    def test_small_drift_is_left_alone(self, music, song_file):
        """A re-seek is audible, so correcting an error nobody can hear costs
        more than the error does."""
        player = Mp3Player(song_file)
        player.open()
        player.update(0.0)
        music.elapsed = 1000
        player.update(1000.0 + RESYNC_MS / 2)
        assert len(music.started_at) == 1

    def test_real_drift_is_corrected(self, music, song_file):
        player = Mp3Player(song_file)
        player.open()
        player.update(0.0)
        music.elapsed = 1000
        player.update(1000.0 + RESYNC_MS * 2)
        assert len(music.started_at) == 2

    def test_it_will_not_correct_twice_in_quick_succession(self, music, song_file):
        """A file whose clock genuinely runs at a different rate would stutter
        continuously instead of drifting quietly, and quiet drift is the
        lesser fault."""
        player = Mp3Player(song_file)
        player.open()
        player.update(0.0)
        music.elapsed = 100
        player.update(100.0 + RESYNC_MS * 2)
        seeks = len(music.started_at)
        music.elapsed = 150
        player.update(150.0 + RESYNC_MS * 2)
        assert len(music.started_at) == seeks

    def test_it_corrects_again_once_the_gap_has_passed(self, music, song_file):
        player = Mp3Player(song_file)
        player.open()
        player.update(0.0)
        music.elapsed = 100
        player.update(100.0 + RESYNC_MS * 2)
        seeks = len(music.started_at)
        later = 100.0 + MIN_RESYNC_GAP_MS + 100
        music.elapsed = int(later)
        player.update(later + RESYNC_MS * 2)
        assert len(music.started_at) == seeks + 1

    def test_it_stays_silent_during_the_count_in(self, music, song_file):
        player = Mp3Player(song_file)
        player.open()
        player.update(-2000.0)
        assert music.started_at == []

    def test_a_missing_file_is_reported_not_raised(self, tmp_path):
        player = Mp3Player(tmp_path / "gone.mp3")
        assert not player.open()
        assert "not found" in player.error.lower()

    def test_pausing_remembers_where_the_song_was(self, music, song_file):
        player = Mp3Player(song_file)
        player.open()
        player.update(2000.0)
        music.elapsed = 500
        player.pause()
        assert player.position_ms() == pytest.approx(2500.0)


class TestBothBackingsAtOnce:
    """The player's own requirement, and the reason B does not cycle.

    Lining a recording up against the click means hearing both, then
    switching one off. A single control that goes off -> MIDI -> recording
    makes the state the job needs unreachable.
    """

    def _screen(self, tmp_path, monkeypatch):
        song = tmp_path / "backing.mp3"
        song.write_bytes(b"x")
        config = Config()
        config.set_mp3_path_for("song", str(song))
        monkeypatch.setattr(Mp3Player, "open", lambda self: True)
        monkeypatch.setattr(Mp3Player, "ready", property(lambda self: True))
        screen = PlayingScreen(_timeline(), config=config, song_key="song")
        return screen

    def test_the_two_are_switched_independently(self, tmp_path, monkeypatch):
        screen = self._screen(tmp_path, monkeypatch)
        before = screen._backing_muted
        screen._toggle_mp3_backing()
        assert screen._backing_muted == before

    def test_the_recording_remembers_being_switched_off(self, tmp_path, monkeypatch):
        screen = self._screen(tmp_path, monkeypatch)
        screen._toggle_mp3_backing()
        assert screen._config.mp3_backing_enabled is False


class TestPerSongSettings:
    def test_the_path_is_remembered_for_this_song_only(self):
        config = Config()
        config.set_mp3_path_for("song_a", "/music/a.mp3")
        assert config.mp3_path_for("song_a") == "/music/a.mp3"
        assert config.mp3_path_for("song_b") == ""

    def test_the_offset_has_no_global_fallback(self):
        """Encoder padding belongs to the file, not to the setup, so one
        song's value must never be borrowed by another."""
        config = Config()
        config.set_mp3_offset_for("song_a", -120.0)
        assert config.mp3_offset_for("song_a") == -120.0
        assert config.mp3_offset_for("song_b") == 0.0

    def test_a_positive_offset_makes_the_recording_sound_later(self):
        config = Config()
        config.set_mp3_offset_for("song", 200.0)
        screen = PlayingScreen(_timeline(), config=config, song_key="song")
        assert screen._mp3_ms(5000.0) == pytest.approx(4800.0)

    def test_the_offset_reaches_far_enough_for_a_real_intro(self):
        """Half a second was the MIDI backing's range and it is nowhere near
        enough here: a recording can have a count-in, an intro or studio
        silence before the first beat."""
        config = Config()
        screen = PlayingScreen(_timeline(), config=config, song_key="song")
        for _ in range(10):
            screen._adjust_mp3_offset(-1000.0)
        assert config.mp3_offset_for("song") == -10_000.0

    def test_the_offset_reaches_a_solo_four_minutes_into_a_track(self):
        """A tab is not always the whole song. A GP file holding only the solo
        has to be lined up against a recording that plays four minutes of
        music first, in either direction."""
        config = Config()
        screen = PlayingScreen(_timeline(), config=config, song_key="song")
        for _ in range(30):
            screen._adjust_mp3_offset(-10_000.0)
        assert config.mp3_offset_for("song") == -300_000.0

    def test_the_offset_is_still_clamped_somewhere(self):
        config = Config()
        screen = PlayingScreen(_timeline(), config=config, song_key="song")
        for _ in range(200):
            screen._adjust_mp3_offset(10_000.0)
        assert config.mp3_offset_for("song") == 480_000.0


class TestReachingTheOffsetWithTheKeys:
    """Three steps on one pair of keys, because the hands are on the guitar
    and a second pair would not be found."""

    def _screen(self, tmp_path, monkeypatch):
        config = Config()
        monkeypatch.setattr(Mp3Player, "open", lambda self: True)
        monkeypatch.setattr(Mp3Player, "ready", property(lambda self: True))
        return PlayingScreen(_timeline(), config=config, song_key="song")

    def _nudge(self, screen, mods):
        screen._nudge_backing(1, mods)

    def test_shift_moves_ten_milliseconds(self, tmp_path, monkeypatch):
        screen = self._screen(tmp_path, monkeypatch)
        self._nudge(screen, pygame.KMOD_SHIFT)
        assert screen._mp3_offset() == pytest.approx(10.0)

    def test_ctrl_moves_a_second(self, tmp_path, monkeypatch):
        screen = self._screen(tmp_path, monkeypatch)
        self._nudge(screen, pygame.KMOD_CTRL)
        assert screen._mp3_offset() == pytest.approx(1000.0)

    def test_ctrl_and_shift_together_move_ten_seconds(self, tmp_path, monkeypatch):
        """Tested before Ctrl alone, or the widest step is unreachable."""
        screen = self._screen(tmp_path, monkeypatch)
        self._nudge(screen, pygame.KMOD_CTRL | pygame.KMOD_SHIFT)
        assert screen._mp3_offset() == pytest.approx(10_000.0)

    def test_plain_keys_move_the_midi_backing_not_the_recording(
            self, tmp_path, monkeypatch):
        screen = self._screen(tmp_path, monkeypatch)
        self._nudge(screen, 0)
        assert screen._mp3_offset() == 0.0
        assert screen._backing_offset() == pytest.approx(10.0)

    def test_alt_moves_the_midi_backing_a_second(self, tmp_path, monkeypatch):
        screen = self._screen(tmp_path, monkeypatch)
        self._nudge(screen, pygame.KMOD_ALT)
        assert screen._backing_offset() == pytest.approx(1000.0)

    def test_the_midi_backing_reaches_ten_seconds(self, tmp_path, monkeypatch):
        screen = self._screen(tmp_path, monkeypatch)
        for _ in range(20):
            self._nudge(screen, pygame.KMOD_ALT)
        assert screen._backing_offset() == pytest.approx(10_000.0)


class TestTheOffsetIsReadable:
    """A number nobody can check against a player's time display is not a
    reading."""

    def test_milliseconds_while_it_is_a_sync(self):
        from pickhero.ui.scrolling import _offset_text
        assert _offset_text(-120.0) == "-120 ms"

    def test_seconds_while_it_is_an_intro(self):
        from pickhero.ui.scrolling import _offset_text
        assert _offset_text(2500.0) == "+2.50 s"

    def test_minutes_once_the_tab_is_only_the_solo(self):
        from pickhero.ui.scrolling import _offset_text
        assert _offset_text(-192_400.0) == "-3:12.4 min"


class TestSlowedPractice:
    """Practising slowly against the real recording, not against a click.

    Playing the file slower would drop its pitch four semitones, so a copy is
    stretched instead. Building one takes seconds, so what matters here is
    that the recording stays SILENT until the right copy is loaded -- playing
    on at full speed under a song running at 80 % puts it a bar out within
    seconds, which is worse than silence.
    """

    def _screen(self, tmp_path, monkeypatch, tempo):
        song = tmp_path / "backing.mp3"
        song.write_bytes(b"x")
        config = Config()
        config.set_mp3_path_for("song", str(song))
        config.set_tempo_factor_for("song", tempo)
        monkeypatch.setattr(Mp3Player, "open", lambda self: True)
        monkeypatch.setattr(Mp3Player, "ready", property(lambda self: True))
        screen = PlayingScreen(_timeline(), config=config, song_key="song")
        screen._playing = True
        return screen

    def test_it_plays_at_full_speed(self, tmp_path, monkeypatch):
        screen = self._screen(tmp_path, monkeypatch, 1.0)
        assert screen._mp3_plays()

    def test_it_is_silent_until_the_stretched_copy_is_there(
            self, tmp_path, monkeypatch):
        screen = self._screen(tmp_path, monkeypatch, 0.8)
        assert not screen._mp3_plays()

    def test_the_hud_says_it_is_being_fitted(self, tmp_path, monkeypatch):
        """Silence with no explanation reads as broken, and the player would go
        looking for a fault that is not there."""
        screen = self._screen(tmp_path, monkeypatch, 0.8)
        assert "80 % speed" in screen._mp3_hud_text()

    def test_the_stretched_copy_is_played_once_it_lands(
            self, tmp_path, monkeypatch):
        screen = self._screen(tmp_path, monkeypatch, 0.8)
        stretched = tmp_path / "backing_080.wav"
        stretched.write_bytes(b"x")
        screen._mp3_stretch_done = (0.8, screen._mp3_path(), str(stretched))
        screen._ensure_mp3_source()
        assert screen._mp3_plays()
        # A song millisecond costs a quarter more file milliseconds at 80 %,
        # or the recording would run away from the notes.
        assert screen._mp3_player.time_scale == pytest.approx(1.25)
        assert screen._mp3_player.path == stretched

    def test_going_back_to_full_speed_returns_to_the_original(
            self, tmp_path, monkeypatch):
        screen = self._screen(tmp_path, monkeypatch, 0.8)
        screen._mp3_stretch_done = (0.8, screen._mp3_path(),
                                    str(tmp_path / "backing_080.wav"))
        screen._ensure_mp3_source()
        screen._tempo_factor = 1.0
        screen._ensure_mp3_source()
        assert screen._mp3_player.path.name == "backing.mp3"
        assert screen._mp3_player.time_scale == pytest.approx(1.0)

    def test_a_file_that_cannot_be_stretched_is_named_on_screen(
            self, tmp_path, monkeypatch):
        screen = self._screen(tmp_path, monkeypatch, 0.8)
        screen._mp3_stretch_failed = (0.8, screen._mp3_path(),
                                      "cannot be slowed down (X) — "
                                      "convert it to OGG or WAV")
        assert "convert it" in screen._mp3_hud_text()
        assert not screen._mp3_plays()

    def test_a_new_recording_does_not_inherit_the_old_stretch(
            self, tmp_path, monkeypatch):
        """The stretch belongs to one file. Picking another one and getting the
        first one's audio would be silent-running nonsense."""
        screen = self._screen(tmp_path, monkeypatch, 0.8)
        screen._mp3_stretch_done = (0.8, str(tmp_path / "another.mp3"),
                                    str(tmp_path / "another_080.wav"))
        screen._ensure_mp3_source()
        assert not screen._mp3_plays()

    def test_the_tempo_key_does_not_wait_for_the_stretch(
            self, tmp_path, monkeypatch):
        """Seconds of work in the game loop is a frozen app, which this project
        has already shipped once (the seek that reopened the input device)."""
        ran_in = []
        monkeypatch.setattr(
            timestretch, "build",
            lambda path, tempo, cache, progress=None, plan=(), semitones=0,
            engine="wsola": ran_in.append(
                threading.current_thread()) or (tmp_path / "x.wav"))
        screen = self._screen(tmp_path, monkeypatch, 0.8)
        screen._ensure_mp3_source()
        screen._mp3_stretch_thread.join(timeout=5)
        assert ran_in and ran_in[0] is not threading.main_thread()

    def test_the_player_is_told_how_far_along_it_is(self, tmp_path, monkeypatch):
        """Five to twenty seconds of silence with nothing moving on screen is
        indistinguishable from a feature that does not work."""
        screen = self._screen(tmp_path, monkeypatch, 0.8)
        screen._mp3_stretch_progress = 0.42
        assert "42%" in screen._mp3_hud_text()

    def test_a_build_nobody_wants_any_more_is_abandoned(
            self, tmp_path, monkeypatch):
        """Stepping the tempo down three times must not build three copies
        before reaching the one that was asked for."""
        reports = []
        monkeypatch.setattr(
            timestretch, "build",
            lambda path, tempo, cache, progress=None, plan=(), semitones=0,
            engine="wsola":
                reports.append(progress(0.5)) or (tmp_path / "x.wav"))
        screen = self._screen(tmp_path, monkeypatch, 0.8)
        screen._ensure_mp3_source()
        screen._mp3_stretch_thread.join(timeout=5)
        assert reports == [True]

        reports.clear()
        screen._tempo_factor = 0.6           # the player moved on mid-build
        screen._mp3_stretch_wanted = None
        screen._start_mp3_stretch(0.8)
        screen._mp3_stretch_thread.join(timeout=5)
        assert reports == [False]

    def test_a_failed_speed_is_not_attempted_again_every_frame(
            self, tmp_path, monkeypatch):
        """Retrying a decode that cannot work would spawn a thread a frame."""
        screen = self._screen(tmp_path, monkeypatch, 0.8)
        screen._mp3_stretch_failed = (0.8, screen._mp3_path(), "no")
        started = []
        monkeypatch.setattr(screen, "_start_mp3_stretch",
                            lambda tempo: started.append(tempo))
        for _ in range(5):
            screen._ensure_mp3_source()
        assert started == []

    def test_a_missing_file_is_named_on_screen(self, tmp_path):
        config = Config()
        config.set_mp3_path_for("song", str(tmp_path / "moved.mp3"))
        screen = PlayingScreen(_timeline(), config=config, song_key="song")
        assert "not found" in screen._mp3_hud_text().lower()

    def test_a_song_with_no_recording_says_how_to_give_it_one(self):
        """It used to say nothing at all, so the key that assigns a recording
        was invisible and U looked as though it had been removed -- which is
        what the player reported. A feature that silently does nothing cannot
        be told apart from a broken one."""
        screen = PlayingScreen(_timeline(), config=Config(), song_key="song")
        text = screen._mp3_hud_text()
        assert "Shift+U" in text and "no backing track" in text.lower()


class TestWhenTheRecordingRunsOut:
    """A backing track is often shorter than the practice loop around it."""

    def test_it_is_not_restarted_once_it_has_ended(self, music, song_file):
        player = Mp3Player(song_file)
        player.open()
        player.update(0.0)
        music.playing = False           # the mixer reached the end
        player.update(1000.0)
        started = len(music.started_at)
        player.update(2000.0)
        assert len(music.started_at) == started

    def test_looping_back_lets_it_play_again(self, music, song_file):
        player = Mp3Player(song_file)
        player.open()
        player.update(30_000.0)
        music.playing = False
        player.update(31_000.0)
        started = len(music.started_at)
        player.update(0.0)              # loop marker jumped back
        assert len(music.started_at) == started + 1

    def test_an_explicit_seek_always_plays_again(self, music, song_file):
        player = Mp3Player(song_file)
        player.open()
        player.update(0.0)
        music.playing = False
        player.update(1000.0)
        started = len(music.started_at)
        player.seek(5000.0)
        assert len(music.started_at) == started + 1


class TestFailureIsNamed:
    """A backing track that silently does not play is indistinguishable from
    a feature that does not work."""

    def test_a_decoder_that_cannot_seek_says_so(self, music, song_file, monkeypatch):
        player = Mp3Player(song_file)
        player.open()

        def refuse(loops=0, start=0.0):
            raise pygame.error("Position not implemented for music type")

        monkeypatch.setattr(music, "play", refuse)
        player.update(5000.0)
        assert "middle" in player.error

    def test_the_screen_shows_that_error(self, tmp_path, monkeypatch):
        song = tmp_path / "backing.mp3"
        song.write_bytes(b"x")
        config = Config()
        config.set_mp3_path_for("song", str(song))
        monkeypatch.setattr(Mp3Player, "open", lambda self: True)
        screen = PlayingScreen(_timeline(), config=config, song_key="song")
        screen._mp3_player.error = "This file cannot start from the middle"
        assert "middle" in screen._mp3_hud_text()


class TestPauseMeansSilence:
    """Pausing has to silence both backings or neither.

    Every route to the recording goes through Mp3Player.seek, and seeking
    STARTS playback. So nudging the offset on a paused song set the recording
    playing under a picture standing still -- which is precisely the state the
    offset is supposed to be judged in, and made it impossible to judge.
    """

    def _screen(self, tmp_path, monkeypatch, playing):
        song = tmp_path / "backing.mp3"
        song.write_bytes(b"x")
        config = Config()
        config.set_mp3_path_for("song", str(song))
        monkeypatch.setattr(Mp3Player, "open", lambda self: True)
        monkeypatch.setattr(Mp3Player, "ready", property(lambda self: True))
        started = []
        monkeypatch.setattr(Mp3Player, "seek",
                            lambda self, ms: started.append(ms))
        screen = PlayingScreen(_timeline(), config=config, song_key="song")
        screen._playing = playing
        screen._playback_ms = 5000.0
        return screen, started

    def test_nudging_the_offset_while_paused_makes_no_sound(self, tmp_path,
                                                            monkeypatch):
        screen, started = self._screen(tmp_path, monkeypatch, playing=False)
        screen._adjust_mp3_offset(-10.0)
        assert started == []

    def test_it_still_stores_the_value_while_paused(self, tmp_path, monkeypatch):
        """Silent is not the same as ignored -- the number has to move, or the
        key looks broken."""
        screen, _ = self._screen(tmp_path, monkeypatch, playing=False)
        screen._adjust_mp3_offset(-10.0)
        assert screen._config.mp3_offset_for("song") == -10.0

    def test_the_hud_shows_the_new_value_while_paused(self, tmp_path,
                                                      monkeypatch):
        screen, _ = self._screen(tmp_path, monkeypatch, playing=False)
        screen._adjust_mp3_offset(-30.0)
        assert "-30 ms" in screen._mp3_hud_text()

    def test_nudging_while_playing_moves_the_recording(self, tmp_path,
                                                       monkeypatch):
        """The whole point of the key: hear the shift as it is made."""
        screen, started = self._screen(tmp_path, monkeypatch, playing=True)
        screen._adjust_mp3_offset(-10.0)
        assert started == [pytest.approx(5010.0)]

    def test_seeking_while_paused_makes_no_sound(self, tmp_path, monkeypatch):
        screen, started = self._screen(tmp_path, monkeypatch, playing=False)
        screen.seek(9000.0)
        assert started == [-1.0]      # -1 is the player's "be quiet"

    def test_a_paused_song_keeps_the_recording_stopped(self, tmp_path,
                                                       monkeypatch):
        screen, _ = self._screen(tmp_path, monkeypatch, playing=False)
        assert not screen._mp3_plays()


class TestSeekingWhilePlaying:
    """Spulen must take the recording with it.

    play(start=...) itself was verified against SDL's own output -- a file
    whose pitch encodes its own timestamp, played from 5/10/15 s, comes out at
    the right pitch every time. So if a jump does not carry, the fault is in
    this path rather than in pygame.
    """

    def _screen(self, tmp_path, monkeypatch):
        song = tmp_path / "backing.mp3"
        song.write_bytes(b"x")
        config = Config()
        config.set_mp3_path_for("song", str(song))
        monkeypatch.setattr(Mp3Player, "open", lambda self: True)
        monkeypatch.setattr(Mp3Player, "ready", property(lambda self: True))
        seeks = []
        monkeypatch.setattr(Mp3Player, "seek", lambda self, ms: seeks.append(ms))
        notes = [NoteEvent(timestamp_ms=t, duration_ms=200.0, midi_note=40,
                           string=6, fret=0, measure=0)
                 for t in (1000.0, 20000.0)]
        screen = PlayingScreen(Timeline(notes, SongMetadata(title="T", tempo=100)),
                               config=config, song_key="song")
        screen._playing = True
        screen._playback_ms = 5000.0
        return screen, seeks

    def test_seeking_forward_moves_the_recording(self, tmp_path, monkeypatch):
        screen, seeks = self._screen(tmp_path, monkeypatch)
        screen.seek(12000.0)
        assert seeks == [pytest.approx(12000.0)]

    def test_seeking_back_moves_the_recording(self, tmp_path, monkeypatch):
        screen, seeks = self._screen(tmp_path, monkeypatch)
        screen.seek(2000.0)
        assert seeks == [pytest.approx(2000.0)]

    def test_the_offset_is_applied_to_the_jump(self, tmp_path, monkeypatch):
        screen, seeks = self._screen(tmp_path, monkeypatch)
        screen._config.set_mp3_offset_for("song", 250.0)
        screen.seek(12000.0)
        assert seeks == [pytest.approx(11750.0)]

    def test_an_arrow_key_reaches_the_recording(self, tmp_path, monkeypatch):
        """The key, not just the method underneath it."""
        screen, seeks = self._screen(tmp_path, monkeypatch)
        event = pygame.event.Event(pygame.KEYDOWN, key=pygame.K_RIGHT, mod=0)
        screen.handle_event(event)
        assert len(seeks) == 1 and seeks[0] > 5000.0


class TestTheOffsetIsVisible:
    """The one key whose whole job is to change a number must show it.

    Picking a file used to leave "Backing track: x.mp3" on screen for the rest
    of the session, and a note outranks the ordinary line -- so the offset the
    player was adjusting was never displayed at all.
    """

    def _screen(self, tmp_path, monkeypatch):
        song = tmp_path / "backing.mp3"
        song.write_bytes(b"x")
        config = Config()
        config.set_mp3_path_for("song", str(song))
        monkeypatch.setattr(Mp3Player, "open", lambda self: True)
        monkeypatch.setattr(Mp3Player, "ready", property(lambda self: True))
        monkeypatch.setattr(Mp3Player, "seek", lambda self, ms: None)
        return PlayingScreen(_timeline(), config=config, song_key="song")

    def test_the_offset_is_on_screen(self, tmp_path, monkeypatch):
        screen = self._screen(tmp_path, monkeypatch)
        screen._adjust_mp3_offset(-40.0)
        assert "-40 ms" in screen._mp3_hud_text()

    def test_choosing_a_file_leaves_no_note_behind(self, tmp_path, monkeypatch):
        screen = self._screen(tmp_path, monkeypatch)
        chosen = str(tmp_path / "backing.mp3")
        monkeypatch.setattr("pickhero.ui.scrolling.pick_audio_file",
                            lambda d=None: chosen)
        screen._choose_mp3_backing()
        screen._open_mp3_dialog()          # the key arms it, a frame later it opens
        assert screen._mp3_note == ""
        assert "+0 ms" in screen._mp3_hud_text()


    def test_a_note_gives_way_once_the_offset_moves(self, tmp_path, monkeypatch):
        screen = self._screen(tmp_path, monkeypatch)
        screen._mp3_note = "something from earlier"
        screen._adjust_mp3_offset(10.0)
        assert "10 ms" in screen._mp3_hud_text()


class TestTheFileChooserDoesNotLookLikeADeadKey:
    """Reported: several seconds of frozen app after Shift+U, and then the
    dialog opening again and again, each one needing to be cancelled."""

    def _screen(self, tmp_path, monkeypatch):
        config = Config()
        screen = PlayingScreen(_timeline(), config=config, song_key="song")
        monkeypatch.setattr("pickhero.ui.scrolling.pick_audio_file",
                            lambda d=None: str(tmp_path / "backing.mp3"))
        return screen

    def test_the_key_says_what_is_happening_before_anything_blocks(
            self, tmp_path, monkeypatch):
        screen = self._screen(tmp_path, monkeypatch)
        screen._choose_mp3_backing()
        assert "chooser" in screen._mp3_hud_text().lower()
        assert screen._mp3_dialog_due is True

    def test_it_does_not_open_until_that_has_been_drawn(self, tmp_path,
                                                        monkeypatch):
        """Opened from the key press itself, nothing is drawn in between and
        the app simply stops -- which is what a dead key looks like."""
        opened = []
        screen = self._screen(tmp_path, monkeypatch)
        monkeypatch.setattr(screen, "_open_mp3_dialog",
                            lambda: opened.append(1))
        screen._choose_mp3_backing()
        screen.update()
        assert opened == []                 # nothing drawn yet
        screen._mp3_dialog_armed = True     # what render() does
        screen.update()
        assert opened == [1]

    def test_the_keys_that_piled_up_while_it_blocked_are_dropped(
            self, tmp_path, monkeypatch):
        """Key repeat is 40 ms, so seconds of blocked frame are dozens of
        keydowns -- and each one reopened the chooser."""
        pygame.init()
        screen = self._screen(tmp_path, monkeypatch)
        def slow_dialog(d=None):
            for _ in range(12):
                pygame.event.post(pygame.event.Event(
                    pygame.KEYDOWN, key=pygame.K_u, mod=pygame.KMOD_LSHIFT))
            return str(tmp_path / "backing.mp3")
        monkeypatch.setattr("pickhero.ui.scrolling.pick_audio_file", slow_dialog)
        screen._open_mp3_dialog()
        assert pygame.event.get(pygame.KEYDOWN) == []

    def test_a_cancelled_dialog_clears_its_note_too(self, tmp_path, monkeypatch):
        """Otherwise "Opening the file chooser..." outranks the ordinary line
        for the rest of the session."""
        screen = self._screen(tmp_path, monkeypatch)
        monkeypatch.setattr("pickhero.ui.scrolling.pick_audio_file",
                            lambda d=None: None)
        screen._mp3_note = "Opening the file chooser..."
        screen._open_mp3_dialog()
        assert "chooser" not in screen._mp3_hud_text().lower()




class TestARecordingThatWillNotFollow:
    """A decoder that cannot seek accepts play(start=...) without complaint
    and starts from the top anyway. The only evidence is the gap that never
    closes -- and without it, "the arrow keys do nothing to the backing" is
    indistinguishable from "you were paused"."""

    def _screen(self, tmp_path, monkeypatch, drift):
        song = tmp_path / "backing.mp3"
        song.write_bytes(b"x")
        config = Config()
        config.set_mp3_path_for("song", str(song))
        monkeypatch.setattr(Mp3Player, "open", lambda self: True)
        monkeypatch.setattr(Mp3Player, "ready", property(lambda self: True))
        monkeypatch.setattr(Mp3Player, "update",
                            lambda self, ms, correct=True: None)
        monkeypatch.setattr(Mp3Player, "drift_ms", lambda self, ms: drift)
        screen = PlayingScreen(_timeline(), config=config, song_key="song")
        screen._playing = True
        return screen

    def _run_for(self, screen, ms):
        for t in range(0, int(ms), 16):
            screen._playback_ms = float(t)
            screen._update_mp3()

    def test_a_gap_that_closes_says_nothing(self, tmp_path, monkeypatch):
        screen = self._screen(tmp_path, monkeypatch, drift=20.0)
        self._run_for(screen, 10_000)
        assert not screen._mp3_is_stuck()

    def test_a_gap_that_stays_open_is_named(self, tmp_path, monkeypatch):
        screen = self._screen(tmp_path, monkeypatch, drift=4000.0)
        self._run_for(screen, 10_000)
        assert screen._mp3_is_stuck()
        assert "cannot be seeked" in screen._mp3_hud_text()

    def test_it_waits_before_calling_it(self, tmp_path, monkeypatch):
        """A single frame behind is a re-seek waiting to happen, not a fault."""
        screen = self._screen(tmp_path, monkeypatch, drift=4000.0)
        self._run_for(screen, 1_000)
        assert not screen._mp3_is_stuck()

    def test_pausing_clears_it(self, tmp_path, monkeypatch):
        screen = self._screen(tmp_path, monkeypatch, drift=4000.0)
        self._run_for(screen, 10_000)
        screen._playing = False
        screen._update_mp3()
        assert not screen._mp3_is_stuck()


class TestTwoStepSizes:
    """One step cannot serve both jobs: 10 ms is what a sync is judged in,
    and reaching five seconds at 10 ms a press is five hundred presses."""

    def _screen(self, tmp_path, monkeypatch):
        song = tmp_path / "backing.mp3"
        song.write_bytes(b"x")
        config = Config()
        config.set_mp3_path_for("song", str(song))
        monkeypatch.setattr(Mp3Player, "open", lambda self: True)
        monkeypatch.setattr(Mp3Player, "ready", property(lambda self: True))
        monkeypatch.setattr(Mp3Player, "seek", lambda self, ms: None)
        return PlayingScreen(_timeline(), config=config, song_key="song")

    def _press(self, screen, key, mod):
        screen.handle_event(pygame.event.Event(pygame.KEYDOWN, key=key, mod=mod))

    def test_shift_moves_by_ten_milliseconds(self, tmp_path, monkeypatch):
        screen = self._screen(tmp_path, monkeypatch)
        self._press(screen, pygame.K_m, pygame.KMOD_LSHIFT)
        assert screen._config.mp3_offset_for("song") == 10.0

    def test_ctrl_moves_by_a_whole_second(self, tmp_path, monkeypatch):
        screen = self._screen(tmp_path, monkeypatch)
        self._press(screen, pygame.K_m, pygame.KMOD_LCTRL)
        assert screen._config.mp3_offset_for("song") == 1000.0

    def test_plain_n_and_m_still_move_the_midi_backing(self, tmp_path, monkeypatch):
        screen = self._screen(tmp_path, monkeypatch)
        self._press(screen, pygame.K_m, 0)
        assert screen._config.mp3_offset_for("song") == 0.0
        assert screen._backing_offset() == 10.0

    def test_seconds_are_shown_as_seconds(self, tmp_path, monkeypatch):
        """A five-digit millisecond count is not a number anyone reads."""
        screen = self._screen(tmp_path, monkeypatch)
        screen._adjust_mp3_offset(-4500.0)
        assert "-4.50 s" in screen._mp3_hud_text()

    def test_small_values_stay_in_milliseconds(self, tmp_path, monkeypatch):
        screen = self._screen(tmp_path, monkeypatch)
        screen._adjust_mp3_offset(-120.0)
        assert "-120 ms" in screen._mp3_hud_text()


class TestACorrectionThatDoesNotCorrect:
    """Reported as the recording stuttering now and then while playing, worse
    with a larger offset. Each re-seek is a decode up to that point, so a
    correction that has to be repeated every 1.5 s is a stutter bought with
    nothing."""

    def _stuck(self, music, song_file, monkeypatch):
        """A recording whose clock never moves, however often it is seeked."""
        player = Mp3Player(song_file)
        player.open()
        player.update(0.0)
        # position_ms is a method here, not a property.
        monkeypatch.setattr(player, "position_ms", lambda: 0.0)
        return player

    def test_a_drift_that_will_not_close_stops_being_chased(
            self, music, song_file, monkeypatch):
        from pickhero.audio import mp3_playback
        player = self._stuck(music, song_file, monkeypatch)
        before = len(music.started_at)
        at = 0.0
        for _ in range(400):                       # 40 seconds of song
            at += 100.0
            player.update(at)
        # Unchecked this is one seek every 1.5 s -- 26 of them.
        assert len(music.started_at) - before < 10
        assert player._resync_gap_ms > mp3_playback.MIN_RESYNC_GAP_MS

    def test_the_first_correction_still_happens_at_once(
            self, music, song_file, monkeypatch):
        player = self._stuck(music, song_file, monkeypatch)
        before = len(music.started_at)
        player.update(2000.0)
        assert len(music.started_at) == before + 1

    def test_holding_sync_puts_it_back_to_the_short_gap(
            self, music, song_file, monkeypatch):
        from pickhero.audio import mp3_playback
        player = self._stuck(music, song_file, monkeypatch)
        for at in (2000.0, 6000.0, 12000.0, 30000.0):
            player.update(at)
        assert player._resync_gap_ms > mp3_playback.MIN_RESYNC_GAP_MS
        monkeypatch.setattr(player, "position_ms", lambda: 40000.0)
        player.update(40000.0)                     # in sync again
        assert player._resync_gap_ms == mp3_playback.MIN_RESYNC_GAP_MS

    def test_how_long_the_seek_took_is_recorded(self, music, song_file,
                                                monkeypatch):
        """A decode deep into an MP3 is the stall the player sees, and without
        a number it cannot be told from the drift it was meant to cure."""
        import time as _t
        player = self._stuck(music, song_file, monkeypatch)
        real = player._start_at
        monkeypatch.setattr(player, "_start_at",
                            lambda ms: (_t.sleep(0.01), real(ms))[1])
        player.update(2000.0)
        assert player.worst_seek_ms >= 5.0


class TestAnAlreadySyncedSongSaysSo:
    """"Werden die Syncs gespeichert pro Song? Beim neu Oeffnen wird die
    Liste nicht mehr angezeigt."

    They were stored and used all along -- the panel simply started empty
    every time, so nothing on screen could tell a synced song from one nobody
    had touched. The most expensive setting in the app, invisible.
    """

    def _screen(self, points):
        config = Config()
        if points:
            config.set_mp3_anchors_for("song", points)
        return PlayingScreen(_timeline(), config=config, song_key="song")

    def test_opening_a_synced_song_shows_its_points(self):
        screen = self._screen([(0.0, -260.0), (177_000.0, -1330.0),
                               (258_000.0, -260.0)])
        panel = " ".join(screen._sync_lines)
        assert "0:00" in panel and "4:18" in panel
        assert "3 measured point(s)" in panel

    def test_a_song_nobody_synced_says_nothing(self):
        """A panel that is always there is a panel nobody reads."""
        assert self._screen([])._sync_lines == []

    def test_the_panel_sits_above_the_footer(self):
        """It used to start at a fixed height and grow DOWNWARD into the
        keyboard shortcuts, which is what the player saw overlapping."""
        pygame.init()
        surface = pygame.display.set_mode((1280, 720))
        screen = self._screen([(0.0, -260.0), (177_000.0, -1330.0)])
        layout = screen._layout(surface)
        screen._show_sync = True
        footer_top = screen._blit_footer_lines(surface, layout)
        # Every sync line has to end above where the footer begins.
        lines = len(screen.sync_block_lines())
        top = footer_top - 6 - 18 * lines
        assert lines >= len(screen._sync_lines)
        assert top + 18 * lines <= footer_top

    def test_a_very_long_line_is_cut_to_the_window(self):
        """Seventeen points do not fit across a window, and a line drawn
        wider than the screen loses BOTH ends -- the first point and the
        last, which are the two that matter most."""
        pygame.init()
        pygame.display.set_mode((1280, 720))
        screen = self._screen([(t * 12_000.0, t * 40.0) for t in range(17)])
        font = _get_font("arial", 14)
        for line in screen._sync_lines:
            assert screen._fit_line(font, line, 600, (255, 255, 255)
                                    ).get_width() <= 600


class TestADifferentRecordingNeedsItsOwnSync:
    """Sync points belong to (song, RECORDING), not to the song alone.

    Another rip has another intro and another encoder padding, so points
    measured against the old file put the new one out by seconds -- while the
    panel still reads "17 points" and everything looks synced.
    """

    def _screen(self, tmp_path, monkeypatch):
        song = tmp_path / "one.mp3"
        song.write_bytes(b"x")
        config = Config()
        config.set_mp3_path_for("song", str(song))
        config.set_mp3_anchors_for("song", [(0.0, -260.0),
                                            (177_000.0, -1330.0)])
        config.set_mp3_offset_for("song", -260.0)
        monkeypatch.setattr(Mp3Player, "open", lambda self: True)
        monkeypatch.setattr(Mp3Player, "ready", property(lambda self: True))
        return PlayingScreen(_timeline(), config=config, song_key="song")

    def test_picking_another_file_starts_the_sync_fresh(self, tmp_path,
                                                        monkeypatch):
        screen = self._screen(tmp_path, monkeypatch)
        other = tmp_path / "two.mp3"
        other.write_bytes(b"y")
        monkeypatch.setattr(scrolling, "pick_audio_file",
                            lambda start: str(other))
        screen._open_mp3_dialog()
        assert screen._mp3_anchors() == []
        assert screen._mp3_offset() == 0.0
        assert "starts fresh" in screen._status_note_text()

    def test_re_picking_the_same_file_keeps_the_work(self, tmp_path,
                                                     monkeypatch):
        """Moving a file and pointing at it again must not throw away the
        minutes that went into syncing it."""
        screen = self._screen(tmp_path, monkeypatch)
        same = screen._mp3_path()
        monkeypatch.setattr(scrolling, "pick_audio_file", lambda start: same)
        screen._open_mp3_dialog()
        assert len(screen._mp3_anchors()) == 2

    def test_the_first_recording_of_a_song_is_not_a_replacement(
            self, tmp_path, monkeypatch):
        config = Config()
        screen = PlayingScreen(_timeline(), config=config, song_key="song")
        first = tmp_path / "first.mp3"
        first.write_bytes(b"x")
        monkeypatch.setattr(scrolling, "pick_audio_file",
                            lambda start: str(first))
        screen._open_mp3_dialog()
        assert "starts fresh" not in (screen._status_note_text() or "")


class TestAutoSyncInsideTheApp:
    """Ctrl+S: find the points by listening, instead of setting five by hand.

    The measurement itself is tested in tests/test_autosync.py. What is
    tested here is that the app runs it off the game loop, says so while it
    runs, and stores what it finds.
    """

    def _screen(self, tmp_path, monkeypatch):
        song = tmp_path / "backing.mp3"
        song.write_bytes(b"x")
        config = Config()
        config.set_mp3_path_for("song", str(song))
        monkeypatch.setattr(Mp3Player, "open", lambda self: True)
        monkeypatch.setattr(Mp3Player, "ready", property(lambda self: True))
        return PlayingScreen(_timeline(), config=config, song_key="song")

    def _found(self, monkeypatch, points, windows=20, usable=18, breaks=(),
               wrong_length=False):
        """Stand in for the measurement, so the app's half is what is tested.

        The report is what the app now reads -- how much was readable, and
        where the two stopped being the same piece of music -- so that is
        what has to be faked, not the row list it was derived from.
        """
        from pickhero.audio import autosync
        readable = (usable >= windows * autosync.MIN_USABLE_SHARE
                    and not wrong_length)
        monkeypatch.setattr(autosync, "find", lambda tab, audio,
                            progress=None, tolerance_ms=25.0: {
            "points": points if readable else [],
            "readable": readable, "share": usable / max(1, windows),
            "windows": windows, "ambiguous": windows - usable,
            "breaks": list(breaks), "sections": 1, "sections_used": 1,
            "unreadable": [], "usable": usable,
            "covered": (0.0, 240.0), "song_s": 260.0,
            "tab_s": 381.5 if wrong_length else 260.0, "recording_s": 280.1,
            "length_gap": 0.27 if wrong_length else 0.0,
            "wrong_length": wrong_length,
        })

    def _run(self, screen):
        screen.update()
        if screen._auto_sync_thread is not None:
            screen._auto_sync_thread.join(30)
        screen._take_auto_sync()

    def test_it_does_not_run_in_the_frame(self, tmp_path, monkeypatch):
        """A four-minute song is seconds of arithmetic, and seconds in the
        game loop is a frozen app."""
        self._found(monkeypatch, [(0.0, -260.0), (177_000.0, -1330.0)])
        screen = self._screen(tmp_path, monkeypatch)
        screen._start_auto_sync()
        assert screen._auto_sync_thread is not None
        # A line while it runs, naming what is being read -- "listening" was
        # the word until `auto` started with the bar map, and the property
        # was never the word.
        assert "reading" in " ".join(screen._sync_lines)
        self._run(screen)

    def test_what_it_finds_is_stored(self, tmp_path, monkeypatch):
        points = [(0.0, -260.0), (177_000.0, -1330.0), (258_000.0, -260.0)]
        self._found(monkeypatch, points)
        screen = self._screen(tmp_path, monkeypatch)
        screen._start_auto_sync()
        self._run(screen)
        assert screen._mp3_anchors() == points
        assert screen._sync_map().offset_at(177_000.0) == pytest.approx(-1330.0)

    def test_and_the_panel_says_how_much_was_readable(self, tmp_path,
                                                      monkeypatch):
        """"Could not read it" and "needs no correction" are different
        answers, and the window count is what tells them apart."""
        self._found(monkeypatch, [(0.0, -260.0), (60_000.0, -300.0)],
                    windows=30, usable=22)
        screen = self._screen(tmp_path, monkeypatch)
        screen._start_auto_sync()
        self._run(screen)
        assert "22 of 30" in " ".join(screen._sync_lines)

    def test_a_tab_of_the_wrong_length_is_named_as_such(self, tmp_path,
                                                        monkeypatch):
        """The player spent a session on Thunder's sync with a tab 6:21 long
        against a 4:40 recording -- 248 bars at 156 BPM against 91 at 78, two
        different transcriptions -- and nothing on screen ever compared the
        two numbers. No offset, rate or map can bridge that."""
        self._found(monkeypatch, [(0.0, -260.0), (60_000.0, -300.0)],
                    windows=51, usable=42, wrong_length=True)
        screen = self._screen(tmp_path, monkeypatch)
        screen._start_auto_sync()
        self._run(screen)
        assert screen._mp3_anchors() == []
        panel = " ".join(screen._sync_lines)
        assert "not the same transcription" in panel
        assert "6:21" in panel and "4:40" in panel
        assert "27 %" in panel

    def test_a_reading_too_thin_to_trust_is_not_stored_at_all(
            self, tmp_path, monkeypatch):
        """Measured on What's Up -- four chords repeated for four minutes,
        where the windows match +9.9, -34.4, -6.2 and +21.1 s. It kept 5 of
        41 and stored a map claiming -3.02 % drift and 5.1 s of correction,
        and that map looked exactly as measured as a good one."""
        points = [(0.0, -260.0), (177_000.0, -1330.0)]
        self._found(monkeypatch, points, windows=41, usable=5)
        screen = self._screen(tmp_path, monkeypatch)
        screen._start_auto_sync()
        self._run(screen)
        assert screen._mp3_anchors() == []
        panel = " ".join(screen._sync_lines)
        assert "could not read this recording" in panel
        assert "Shift+S" in panel, "it does not say what to do instead"

    def test_and_where_the_two_part_company_is_named(self, tmp_path,
                                                     monkeypatch):
        """"29 of 47 windows" is a number nobody can act on.

        Said in BARS, with both causes and the link -- see `_break_lines`.
        The old line said seconds and "check those places by ear", which
        points at a sync point for a thing no sync point can bridge.
        """
        points = [(0.0, -260.0), (60_000.0, -300.0)]
        self._found(monkeypatch, points, windows=47, usable=29,
                    breaks=[_break(89.0, -8.8, bars=4.4)])
        screen = self._screen(tmp_path, monkeypatch)
        screen._start_auto_sync()
        self._run(screen)
        panel = " ".join(screen._sync_lines)
        assert "1:29" in panel and "4.4 bars" in panel
        assert "different edit" in panel and "wrong repeat" in panel, \
            "naming one cause sends him to replace a recording that is fine"

    def test_a_song_that_reads_cleanly_says_nothing_about_breaks(
            self, tmp_path, monkeypatch):
        points = [(0.0, -260.0), (60_000.0, -300.0)]
        self._found(monkeypatch, points, windows=42, usable=32)
        screen = self._screen(tmp_path, monkeypatch)
        screen._start_auto_sync()
        self._run(screen)
        panel = " ".join(screen._sync_lines)
        assert "bars" not in panel and "readable between" not in panel

    def test_a_recording_it_cannot_read_says_so(self, tmp_path, monkeypatch):
        self._found(monkeypatch, [], windows=30, usable=1)
        screen = self._screen(tmp_path, monkeypatch)
        screen._start_auto_sync()
        self._run(screen)
        assert screen._mp3_anchors() == []
        panel = " ".join(screen._sync_lines)
        assert "could not read this recording" in panel
        assert "1 of 30" in panel
        assert "nothing was stored" in panel

    def test_a_failure_is_named_not_swallowed(self, tmp_path, monkeypatch):
        from pickhero.audio import autosync

        def explode(*a, **k):
            raise RuntimeError("that file cannot be decoded")

        monkeypatch.setattr(autosync, "find", explode)
        screen = self._screen(tmp_path, monkeypatch)
        screen._start_auto_sync()
        self._run(screen)
        assert "cannot be decoded" in " ".join(screen._sync_lines)

    def test_with_no_recording_it_says_which_key_picks_one(self, tmp_path,
                                                           monkeypatch):
        config = Config()
        screen = PlayingScreen(_timeline(), config=config, song_key="song")
        screen._start_auto_sync()
        assert screen._auto_sync_thread is None
        assert "Shift+U" in screen._status_note_text()

    def test_ctrl_s_starts_it_and_shift_s_still_sets_a_point(self, tmp_path,
                                                             monkeypatch):
        self._found(monkeypatch, [(0.0, 0.0), (60_000.0, -100.0)])
        screen = self._screen(tmp_path, monkeypatch)
        screen.handle_event(pygame.event.Event(
            pygame.KEYDOWN, key=pygame.K_s, mod=pygame.KMOD_CTRL))
        assert screen._auto_sync_thread is not None
        self._run(screen)
        screen.handle_event(pygame.event.Event(
            pygame.KEYUP, key=pygame.K_s))
        screen._playback_ms = 200_000.0
        screen.handle_event(pygame.event.Event(
            pygame.KEYDOWN, key=pygame.K_s, mod=pygame.KMOD_SHIFT))
        # The measured map is untouched and the press is a correction on top
        # of it -- which is the whole of this change.
        assert len(screen._mp3_anchors()) == 2
        assert len(screen._mp3_corrections()) == 1


class TestTheRecordingKeepsTimeAndThePictureFollows:
    """Which of the two is the clock decides everything else.

    A recording's clock is in the sound card and can only be bent by seeking,
    which is audible: following a warped tab that way would break the sound
    every few seconds for the whole song. The picture can be pulled by a
    fraction of a millisecond a frame and nobody sees it. So the correction
    goes on the cheap side.
    """

    def _screen(self, tmp_path, monkeypatch, at_ms=0.0):
        song = tmp_path / "backing.mp3"
        song.write_bytes(b"x")
        config = Config()
        config.set_mp3_path_for("song", str(song))
        monkeypatch.setattr(Mp3Player, "open", lambda self: True)
        monkeypatch.setattr(Mp3Player, "ready", property(lambda self: True))
        monkeypatch.setattr(Mp3Player, "playing", property(lambda self: True))
        monkeypatch.setattr(Mp3Player, "position_ms",
                            lambda self: self._fake_at)
        # The follow loop reads `heard_ms`, which is None whenever the mixer
        # has nothing to say -- so a fake recording has to answer THAT, or
        # these tests exercise a reader the app does not use.
        monkeypatch.setattr(Mp3Player, "heard_ms",
                            lambda self: self._fake_at)
        screen = PlayingScreen(_timeline(), config=config, song_key="song")
        screen._mp3_player._fake_at = at_ms
        screen._playing = True
        return screen

    def _sync(self, screen, points):
        screen._config.set_mp3_anchors_for("song", points)

    def test_it_only_leads_while_it_is_really_sounding(self, tmp_path,
                                                       monkeypatch):
        screen = self._screen(tmp_path, monkeypatch)
        assert screen._mp3_leads()
        screen._mp3_muted = True
        assert not screen._mp3_leads()
        screen._mp3_muted = False
        screen._playing = False
        assert not screen._mp3_leads()

    def test_the_picture_is_pulled_towards_the_recording(self, tmp_path,
                                                         monkeypatch):
        screen = self._screen(tmp_path, monkeypatch, at_ms=60_000.0)
        self._sync(screen, [(0.0, 0.0), (240_000.0, -2400.0)])
        screen._playback_ms = 60_000.0
        # The map says this recording runs ahead of the tab, so 60 s of
        # recording is only 59.4 s of song.
        wanted = screen._sync_map().song_at(60_000.0)
        assert wanted < screen._playback_ms
        # A 600 ms error, corrected at a fraction of the time that passes,
        # is seconds of playing -- invisible, and that is the point.
        #
        # The recording ADVANCES here, the way a real one does. Holding its
        # position still for fifteen seconds was convenient and is a state
        # the app now rules out: a position that does not move is not a clock
        # and may not drag the picture (see `_mp3_advancing`), so a fixture
        # that freezes it would be testing something the app refuses.
        step = 1000.0 / 60.0
        for _ in range(60 * 15):
            screen._mp3_player._fake_at += step
            screen._playback_ms += step
            screen._follow_recording(1 / 60)
        heard = screen._mp3_player._fake_at
        assert screen._playback_ms == pytest.approx(
            screen._sync_map().song_at(heard), abs=2.0)

    def test_and_never_faster_than_the_eye(self, tmp_path, monkeypatch):
        """A correction the player can SEE is worse than the error.

        Read off the constant rather than written down beside it: the whole
        property is that ONE frame's correction is a slew limit, and a test
        that pinned the number would have to be edited every time the number
        moves -- which is exactly when the property is worth checking.
        A frame's worth is a pixel or so at this app's scroll speeds.
        """
        from pickhero.ui.scrolling import SYNC_PULL_FRACTION
        screen = self._screen(tmp_path, monkeypatch, at_ms=60_000.0)
        self._sync(screen, [(0.0, 0.0), (240_000.0, -2400.0)])
        screen._playback_ms = 58_000.0       # well over a second out
        before = screen._playback_ms
        screen._follow_recording(1 / 60)
        room = 1000.0 / 60 * SYNC_PULL_FRACTION
        assert 0 < screen._playback_ms - before <= room + 1e-6
        # And the limit really is a limit: a frame may never move the
        # picture by a tenth of the error it is correcting.
        assert room < 2000.0 * 0.1

    def test_a_snap_is_counted_because_the_player_sees_it(self, tmp_path,
                                                          monkeypatch):
        """A pull nobody can see is the design; a jump is a fault. On the
        song that found this the picture jumped three times, by up to 4.8 s,
        because the measured map disagreed with the recording."""
        screen = self._screen(tmp_path, monkeypatch, at_ms=120_000.0)
        screen._playback_ms = 10_000.0
        assert screen._mp3_snaps == 0
        screen._follow_recording(1 / 60)
        assert screen._mp3_snaps == 1

    def test_an_ordinary_pull_is_not_a_snap(self, tmp_path, monkeypatch):
        screen = self._screen(tmp_path, monkeypatch, at_ms=60_000.0)
        self._sync(screen, [(0.0, 0.0), (240_000.0, -2400.0)])
        screen._playback_ms = 59_800.0
        screen._follow_recording(1 / 60)
        assert screen._mp3_snaps == 0

    def test_but_a_seek_snaps(self, tmp_path, monkeypatch):
        """Past a point the two are not drifting, they are describing
        different moments -- creeping there would scroll half a minute of
        music the player never asked for."""
        screen = self._screen(tmp_path, monkeypatch, at_ms=120_000.0)
        screen._playback_ms = 10_000.0
        screen._follow_recording(1 / 60)
        assert screen._playback_ms == pytest.approx(120_000.0, abs=1.0)

    def test_the_audio_clock_is_carried_with_it(self, tmp_path, monkeypatch):
        """Song time is what strikes are stamped against, so moving it
        without moving the anchor would put every strike out by the whole
        correction -- 2.6 s by the end of the song that prompted this."""
        from pickhero.matcher import NoteMatcher
        screen = self._screen(tmp_path, monkeypatch, at_ms=60_000.0)
        screen._matcher = NoteMatcher(screen._timeline)
        screen._matcher.audio_offset_ms = 0.0
        screen._audio_anchor_song_ms = 0.0
        screen._playback_ms = 59_500.0
        screen._follow_recording(1 / 60)
        moved = screen._playback_ms - 59_500.0
        assert moved > 0
        assert screen._matcher.audio_offset_ms == pytest.approx(moved)
        assert screen._audio_anchor_song_ms == pytest.approx(moved)

    def test_a_recording_that_has_run_out_does_not_move_the_picture(
            self, tmp_path, monkeypatch):
        """The fault that sent the song back to bar one fourteen seconds
        before the end.

        `get_pos()` goes to -1 the instant the file finishes while `playing`
        is still True -- it is cleared in `_update_mp3`, which the frame runs
        AFTER the pull. `position_ms` then answers with where the current
        play() STARTED, so for one frame the recording claimed to be sounding
        and to be back near the beginning, and the pull obeyed it: on the
        player's own 9:04 tab against a recording ending at 8:50,
        `mp3_snaps 1` and `mp3_worst_pull_ms 493299`.
        """
        screen = self._screen(tmp_path, monkeypatch, at_ms=3_000.0)
        # What the real object answers once the mixer has stopped.
        monkeypatch.setattr(Mp3Player, "heard_ms", lambda self: None)
        screen._playback_ms = 500_000.0
        screen._follow_recording(1 / 60)
        assert screen._playback_ms == 500_000.0
        assert screen._mp3_snaps == 0
        assert screen._worst_sync_pull_ms == 0.0

    def test_but_a_recording_the_mixer_is_still_playing_does(
            self, tmp_path, monkeypatch):
        """The control: a reading that IS a reading still pulls."""
        screen = self._screen(tmp_path, monkeypatch, at_ms=60_000.0)
        self._sync(screen, [(0.0, 0.0), (240_000.0, -2400.0)])
        screen._playback_ms = 59_500.0
        screen._follow_recording(1 / 60)
        assert screen._playback_ms != 59_500.0

    def test_heard_ms_is_none_exactly_when_the_mixer_is_silent(self):
        """Asserted on the real object, because that is what the app asks."""
        import types
        from pickhero.audio import mp3_playback as module

        player = Mp3Player.__new__(Mp3Player)
        player._scale = 1.0
        player._ready = True
        player._playing = True
        player._suspended = False
        player._origin_ms = 3_000.0
        pos = [12_000]
        fake = types.SimpleNamespace(
            mixer=types.SimpleNamespace(
                music=types.SimpleNamespace(get_pos=lambda: pos[0])))
        real, module.pygame = module.pygame, fake
        try:
            assert player.heard_ms() == pytest.approx(15_000.0)
            pos[0] = -1                      # the file has finished
            assert player.heard_ms() is None
            assert player.position_ms() == 3_000.0   # the old answer, kept
            pos[0] = 12_000
            player._suspended = True         # held by a paused song
            assert player.heard_ms() is None
            player._suspended = False
            player._playing = False
            assert player.heard_ms() is None
        finally:
            module.pygame = real

    def test_the_recording_is_never_corrected_while_it_leads(self, tmp_path,
                                                             monkeypatch):
        """A seek is the one thing that must not happen here."""
        asked = []
        monkeypatch.setattr(Mp3Player, "update",
                            lambda self, ms, correct=True: asked.append(correct))
        screen = self._screen(tmp_path, monkeypatch, at_ms=60_000.0)
        screen._playback_ms = 60_000.0
        screen._update_mp3()
        assert asked == [False]

    def test_and_is_corrected_when_it_does_not(self, tmp_path, monkeypatch):
        asked = []
        monkeypatch.setattr(Mp3Player, "update",
                            lambda self, ms, correct=True: asked.append(correct))
        screen = self._screen(tmp_path, monkeypatch, at_ms=60_000.0)
        monkeypatch.setattr(Mp3Player, "playing", property(lambda self: False))
        screen._playback_ms = 60_000.0
        screen._update_mp3()
        assert asked == [True]

    def test_a_song_with_no_points_is_untouched(self, tmp_path, monkeypatch):
        """Nothing about this may change a song nobody has synced."""
        screen = self._screen(tmp_path, monkeypatch, at_ms=60_000.0)
        screen._config.set_mp3_offset_for("song", -500.0)
        assert screen._mp3_ms(60_000.0) == pytest.approx(60_500.0)
        # The recording is exactly where the plain offset puts it, so there
        # is nothing to pull.
        screen._mp3_player._fake_at = screen._mp3_ms(60_000.0)
        screen._playback_ms = 60_000.0
        screen._follow_recording(1 / 60)
        assert screen._playback_ms == pytest.approx(60_000.0)


    # ---- a recording whose own clock has stopped --------------------
    #
    # *"Beim nur laufen lassen ohne zu spielen springt es immer mal wieder
    # zurueck und geht 2x durch manche Takte."* -- on every song, on the Mac,
    # where the output produced no sound at all. With `U` off it stopped,
    # which is what says the dragging is the pull and nothing else.
    #
    # `_mp3_leads` asked whether the recording was SOUNDING and never whether
    # its clock was RUNNING. A stream on a device that is not consuming it
    # reports a position that stands still; the gap to the song grows past
    # SYNC_SNAP_MS and the picture is thrown back to it, over and over.

    def _freeze(self, screen, seconds: float) -> None:
        """Run the loop with the recording's position standing still."""
        for _ in range(int(seconds * 60)):
            screen._playback_ms += 1000.0 / 60.0
            screen._follow_recording(1 / 60)

    def test_a_frozen_recording_stops_leading(self, tmp_path, monkeypatch):
        screen = self._screen(tmp_path, monkeypatch, at_ms=10_000.0)
        screen._playback_ms = 10_000.0
        self._freeze(screen, 1.5)
        assert screen._mp3_not_advancing
        # And the picture is not thrown back to it. Three more seconds of
        # song: a recording that led would have snapped it to 10 s.
        before = screen._playback_ms
        self._freeze(screen, 3.0)
        assert screen._playback_ms > before + 2_500.0

    def test_a_recording_that_really_runs_is_never_convicted(
            self, tmp_path, monkeypatch):
        """The control. It passes on the unfixed code, and without it this
        class would go green on a guard that refuses every recording."""
        screen = self._screen(tmp_path, monkeypatch, at_ms=10_000.0)
        screen._playback_ms = 10_000.0
        for _ in range(60 * 10):
            screen._mp3_player._fake_at += 1000.0 / 60.0
            screen._playback_ms += 1000.0 / 60.0
            screen._follow_recording(1 / 60)
        assert not screen._mp3_not_advancing

    def test_it_lets_go_again_once_the_position_moves(self, tmp_path,
                                                      monkeypatch):
        """A recording that hiccupped once must not be ignored for the rest
        of the song, so a window can acquit as well as convict."""
        screen = self._screen(tmp_path, monkeypatch, at_ms=10_000.0)
        screen._playback_ms = 10_000.0
        self._freeze(screen, 1.5)
        assert screen._mp3_not_advancing
        for _ in range(60 * 2):
            screen._mp3_player._fake_at += 1000.0 / 60.0
            screen._playback_ms += 1000.0 / 60.0
            screen._follow_recording(1 / 60)
        assert not screen._mp3_not_advancing

    def test_a_jump_is_not_a_reading_of_its_clock(self, tmp_path,
                                                  monkeypatch):
        """A seek, a loop turn or a resume moves the recording by far more
        than the time that passed. That is not evidence either way, so the
        window restarts rather than answering."""
        screen = self._screen(tmp_path, monkeypatch, at_ms=10_000.0)
        screen._playback_ms = 10_000.0
        for _ in range(60 * 3):
            screen._mp3_player._fake_at += 30_000.0
            screen._playback_ms += 1000.0 / 60.0
            screen._follow_recording(1 / 60)
        assert not screen._mp3_not_advancing

    def test_a_pause_is_not_charged_to_the_recording(self, tmp_path,
                                                     monkeypatch):
        """Nothing is sounding, so there is nothing to measure."""
        screen = self._screen(tmp_path, monkeypatch, at_ms=10_000.0)
        screen._playback_ms = 10_000.0
        screen._playing = False
        for _ in range(60 * 5):
            screen._follow_recording(1 / 60)
        assert not screen._mp3_not_advancing
        assert screen._mp3_stall_heard_ms is None

    def test_the_run_log_says_it(self, tmp_path, monkeypatch):
        """A guard that cannot be seen working is one nobody can confirm."""
        import io
        from pickhero.matcher import NoteMatcher
        screen = self._screen(tmp_path, monkeypatch, at_ms=10_000.0)
        screen._matcher = NoteMatcher(screen._timeline)
        screen._playback_ms = 10_000.0
        buffer = io.StringIO()
        screen._write_run_log(buffer)
        assert "mp3_not_advancing" not in buffer.getvalue()
        self._freeze(screen, 1.5)
        buffer = io.StringIO()
        screen._write_run_log(buffer)
        assert "mp3_not_advancing\tyes" in buffer.getvalue()


class TestTheRecordingsOwnSpeed:
    """A tab is a fixed grid and a band is not.

    For a while this took exactly TWO sync points, which is a straight line.
    The player's own measurements say that is not enough: their offset runs
    -260 ms at the start, -1330 ms at 2:57 and back to -260 ms at 4:18, so
    the best straight line through the ends corrects by nothing at all and
    leaves 1.07 s standing in the middle. Every point is one more piece of
    the curve that can be followed.
    """

    def _screen(self, tmp_path, monkeypatch):
        song = tmp_path / "backing.mp3"
        song.write_bytes(b"x")
        config = Config()
        config.set_mp3_path_for("song", str(song))
        monkeypatch.setattr(Mp3Player, "open", lambda self: True)
        monkeypatch.setattr(Mp3Player, "ready", property(lambda self: True))
        return PlayingScreen(_timeline(), config=config, song_key="song")

    def _mark(self, screen, at_ms, offset_ms):
        """The player, at `at_ms`, nudging until the recording sits right.

        `offset_ms` is where the offset TRULY is here, which is what they
        measured. It is reached by nudging, because the stored offset is a
        nudge on top of whatever is already in force -- so the press has to
        be given the difference, exactly as a hand on Shift+N would arrive
        at it. Setting the stored offset to the absolute value and pressing
        was the old shape of this, and it only worked because the map threw
        the number away and `_set_sync_point` saved it anyway.
        """
        screen._playback_ms = at_ms
        already = screen._sync_map().offset_at(at_ms)
        screen._config.set_mp3_offset_for("song", offset_ms - already)
        screen._set_sync_point()

    def _in_force(self, screen):
        """What the map applies, as (song ms, offset ms) at its breakpoints.

        The player's presses land in the CORRECTION layer now, not in the
        measured anchor list, so a test that reads `_mp3_anchors()` is
        reading the layer underneath the thing it just did.
        """
        m = screen._sync_map()
        return [(t, m.offset_at(t)) for t in m._songs]

    def test_a_point_records_what_is_heard_not_what_is_stored(
        self, tmp_path, monkeypatch
    ):
        """The fault behind all of this, on the screen rather than the map.

        The player's song carries points around +11.0 s. Standing in the solo
        with the recording 200 ms out, they nudge and press -- and the point
        has to say what they were HEARING, roughly +11.2 s. It used to save
        the nudge alone, which on that song is a point saying +0.2 s where
        the map says +11.0: not a mended tail, a destroyed map.
        """
        screen = self._screen(tmp_path, monkeypatch)
        self._players_own(screen)
        screen._playback_ms = 300_000.0
        heard = screen._sync_map().offset_at(300_000.0)
        screen._config.set_mp3_offset_for("song", 200.0)      # the nudge
        screen._set_sync_point()
        assert (screen._sync_map().offset_at(300_000.0)
                == pytest.approx(heard + 200.0))

    def test_the_nudge_is_spent_once_the_point_holds_it(
        self, tmp_path, monkeypatch
    ):
        """Left standing it would be applied a second time, to the whole
        song, including the parts the player had already got right."""
        screen = self._screen(tmp_path, monkeypatch)
        self._players_own(screen)
        before = screen._sync_map().offset_at(0.0)
        screen._playback_ms = 300_000.0
        screen._config.set_mp3_offset_for("song", 200.0)
        screen._set_sync_point()
        assert screen._mp3_offset() == 0.0
        # And the part that was already right is still right.
        assert screen._sync_map().offset_at(0.0) == pytest.approx(before)

    def test_the_offset_keys_move_a_synced_song_at_all(
        self, tmp_path, monkeypatch
    ):
        """They were dead on every song that had ever been synced, while the
        HUD went on printing a number the player could change."""
        screen = self._screen(tmp_path, monkeypatch)
        self._players_own(screen)
        was = screen._mp3_ms(120_000.0)
        screen._adjust_mp3_offset(250.0)
        assert screen._mp3_ms(120_000.0) == pytest.approx(was - 250.0)

    def _players_own(self, screen):
        for at, off in ((0.0, -260.0), (177_000.0, -1330.0),
                        (258_000.0, -260.0)):
            self._mark(screen, at, off)

    def test_the_players_three_points_become_two_sections(
        self, tmp_path, monkeypatch
    ):
        screen = self._screen(tmp_path, monkeypatch)
        self._players_own(screen)
        rates = screen._sync_map().rates()
        assert len(rates) == 2
        # The two sections pull in OPPOSITE directions -- which is exactly
        # what a single number cannot say, and why a straight line through
        # the ends corrects by nothing at all.
        assert (rates[0] - 1.0) * (rates[1] - 1.0) < 0
        assert rates[0] == pytest.approx(1.0060, abs=1e-3)
        assert rates[1] == pytest.approx(0.9868, abs=1e-3)

    def test_two_points_are_still_one_straight_line(self, tmp_path, monkeypatch):
        screen = self._screen(tmp_path, monkeypatch)
        drift = 0.0109
        self._mark(screen, 10_000.0, 10_000.0 * drift)
        self._mark(screen, 250_000.0, 250_000.0 * drift)
        rate, = screen._sync_map().rates()
        assert rate == pytest.approx(1.0 - drift, abs=1e-4)

    def test_one_point_alone_changes_nothing(self, tmp_path, monkeypatch):
        """It cannot: a single place says where, never how fast.

        And held rather than extrapolated, so it is the same 500 ms at the
        start of the song and at the end -- which is exactly what the single
        stored offset used to be, and why one correction is a strict
        generalisation of it rather than a new kind of thing.
        """
        screen = self._screen(tmp_path, monkeypatch)
        self._mark(screen, 10_000.0, 500.0)
        assert screen._sync_map().rates() == ()
        assert screen._mp3_build_tempo() == 1.0
        for at in (0.0, 10_000.0, 250_000.0):
            assert screen._sync_map().offset_at(at) == pytest.approx(500.0)

    def test_a_measured_map_survives_a_point_set_by_hand(
        self, tmp_path, monkeypatch
    ):
        """*"Mir ist nie klar, ob ein manueller Sync mich zwingt den ganzen
        Song manuell zu syncen."* It did, near the point: the 30 s rule was
        written for two hand points and a bar map has one every five
        seconds, so one press deleted five to thirteen measured points on
        his own Parkway Drive."""
        screen = self._screen(tmp_path, monkeypatch)
        measured = [(float(i) * 5_000.0, -100.0) for i in range(20)]
        screen._config.set_mp3_anchors_for("song", measured)
        self._mark(screen, 42_000.0, -120.0)
        assert screen._mp3_anchors() == measured, "the map was touched"
        assert screen._mp3_corrections() == [(42_000.0, -20.0)]

    def test_and_the_correction_is_not_undone_five_seconds_later(
        self, tmp_path, monkeypatch
    ):
        """The fault the layer exists for, and the one a measurement found.

        With the correction dropped into the measured list, a bar map's own
        point five seconds away differs by 20 ms over 5 s -- 0.4 %, far
        under the clamp -- so it survives the contradiction test and pulls
        the correction back to the map's value. Measured on a map with a
        point every five seconds and a 350 ms correction: a triangle five
        seconds wide, 0 ms at 0:15, 350 at 0:20, 0 again at 0:25.
        """
        screen = self._screen(tmp_path, monkeypatch)
        screen._config.set_mp3_anchors_for(
            "song", [(float(i) * 5_000.0, -100.0) for i in range(20)])
        self._mark(screen, 20_000.0, 250.0)
        for at in (20_000.0, 25_000.0, 40_000.0, 90_000.0):
            assert screen._sync_map().offset_at(at) == pytest.approx(250.0), (
                f"the correction did not survive to {at / 1000:.0f} s")

    def test_two_corrections_bend_only_between_themselves(
        self, tmp_path, monkeypatch
    ):
        """*"Am Anfang ist das Bild 350 ms vor dem Tab... etwas später im
        gleichen Song ist wieder ein Abstand aber nur mehr 120 ms."*

        Between them the bend is the line joining them; outside, each is
        held, because a slope fitted to two observed residuals would invent
        drift the map underneath already carries.
        """
        screen = self._screen(tmp_path, monkeypatch)
        screen._config.set_mp3_anchors_for(
            "song", [(0.0, -100.0), (240_000.0, -100.0)])
        self._mark(screen, 10_000.0, -100.0 + 350.0)
        self._mark(screen, 70_000.0, -100.0 + 120.0)
        m = screen._sync_map()
        assert m.correction_at(10_000.0) == pytest.approx(350.0)
        assert m.correction_at(40_000.0) == pytest.approx(235.0)
        assert m.correction_at(70_000.0) == pytest.approx(120.0)
        # Held outside, not extrapolated: at the old rate it would reach
        # zero by 1:01 and keep going.
        assert m.correction_at(0.0) == pytest.approx(350.0)
        assert m.correction_at(240_000.0) == pytest.approx(120.0)

    def test_a_pair_the_map_cannot_express_keeps_only_the_newer(
        self, tmp_path, monkeypatch
    ):
        """400 ms apart over half a second is 80 %, where the curve bends by
        10 % -- so keeping both would truncate the correction just
        demonstrated. The newer is the one the player stands behind."""
        screen = self._screen(tmp_path, monkeypatch)
        self._mark(screen, 10_000.0, 0.0)
        self._mark(screen, 10_500.0, 400.0)
        assert screen._mp3_corrections() == [(10_500.0, 400.0)]

    def test_but_five_corrections_in_one_minute_all_survive(
        self, tmp_path, monkeypatch
    ):
        """*"Da waren jetzt aber viele Korrekturen in der ersten Minute
        noetig."* Under the 30-second span these five collapsed to ONE -- a
        minute of work and `mp3_corrections 1` in the log to show for it.
        Each is a residual the map carries happily; none contradicts its
        neighbour."""
        screen = self._screen(tmp_path, monkeypatch)
        want = [(10_000.0, 40.0), (20_000.0, 90.0), (30_000.0, 60.0),
                (40_000.0, 120.0), (50_000.0, 80.0)]
        for at, value in want:
            self._mark(screen, at, value)
        assert screen._mp3_corrections() == want

    def test_a_dense_map_gives_the_range_rather_than_150_figures(
        self, tmp_path, monkeypatch
    ):
        """A measured map carries 40 to 150 points, so one figure per gap is
        a line drawn wider than the screen -- which is centred, so BOTH ends
        go. The fault the footer and the sync panel have each had once."""
        screen = self._screen(tmp_path, monkeypatch)
        screen._config.set_mp3_anchors_for(
            "song", [(float(i) * 5_000.0, -100.0 - i) for i in range(40)])
        screen._describe_sync()
        line, = [l for l in screen._sync_lines if "section(s)" in l]
        assert "39 section(s)" in line and " to " in line
        assert line.count("%") == 2, "every section is still being listed"

    def test_but_a_handful_are_still_listed(self, tmp_path, monkeypatch):
        """Where they fit, the figures themselves are what says a band was
        breathing rather than a point being in the wrong place."""
        screen = self._screen(tmp_path, monkeypatch)
        screen._config.set_mp3_anchors_for(
            "song", [(0.0, -100.0), (60_000.0, -200.0), (120_000.0, -150.0)])
        screen._describe_sync()
        line, = [l for l in screen._sync_lines if "section(s)" in l]
        assert "2 section(s)" in line and line.count("%") == 2

    def test_and_they_are_listed_in_SONG_order(self, tmp_path, monkeypatch):
        """The Nth figure has to be the Nth gap, or a reader who finds a
        +11 % in it cannot say where it is -- and the run log's own
        mp3_sync_sections line is chronological, so sorting them here would
        be two readers of one answer disagreeing about the order."""
        screen = self._screen(tmp_path, monkeypatch)
        screen._config.set_mp3_anchors_for(
            "song", [(0.0, 0.0), (60_000.0, 600.0), (120_000.0, -600.0)])
        screen._describe_sync()
        line, = [l for l in screen._sync_lines if "section(s)" in l]
        first, second = line.split(": ")[1].split("  ")
        assert first.startswith("+") and second.startswith("-"), (
            f"the sections are not in song order: {line}")

    def test_and_re_measuring_drops_them(self, tmp_path, monkeypatch):
        """A correction describes a residual of the map it was set against,
        and a new measurement may not carry the same bias -- the argument
        the nudge already loses on that path."""
        screen = self._screen(tmp_path, monkeypatch)
        self._mark(screen, 10_000.0, 250.0)
        assert screen._mp3_corrections()
        screen._config.set_mp3_anchors_for(
            "song", [(0.0, -5.0), (60_000.0, -5.0)])
        assert screen._mp3_corrections() == []

    def test_an_impossible_pair_is_left_out_of_the_plan(
        self, tmp_path, monkeypatch
    ):
        """A real mismatch is about a percent; twenty seconds means the two
        cannot both be right, and playing the song at that speed is
        indistinguishable from a broken recording. It used to survive as a
        clamped section; refusing the older outright says the same thing
        without carrying a rate nobody demonstrated."""
        screen = self._screen(tmp_path, monkeypatch)
        self._mark(screen, 10_000.0, 0.0)
        self._mark(screen, 100_000.0, 20_000.0)
        assert screen._mp3_corrections() == [(100_000.0, 20_000.0)]
        assert not screen._sync_map().rates()

    def test_the_scroll_speed_is_never_touched(self, tmp_path, monkeypatch):
        """The correction goes into the file's length. In the scale it would
        change how fast the notes scroll, which is the one thing it must
        not do."""
        screen = self._screen(tmp_path, monkeypatch)
        before = screen._mp3_scale()
        self._players_own(screen)
        assert screen._sync_map().rates()
        assert screen._mp3_scale() == before

    def test_syncing_never_rebuilds_the_recording(self, tmp_path, monkeypatch):
        """The correction is a warp of the TAB, so the file is untouched.

        It used to be built into a stretched copy -- seconds of work and a
        cache entry for every attempt, to apply ONE rate to a recording whose
        rate varies by a factor of three across a song.
        """
        screen = self._screen(tmp_path, monkeypatch)
        assert screen._mp3_source_fits()
        self._players_own(screen)
        assert screen._mp3_source_fits()
        assert screen._mp3_build_tempo() == 1.0

    def test_clearing_puts_the_recording_back(self, tmp_path, monkeypatch):
        screen = self._screen(tmp_path, monkeypatch)
        self._players_own(screen)
        screen._clear_sync_rate()
        assert screen._mp3_anchors() == []
        assert screen._mp3_corrections() == []
        assert screen._sync_map().rates() == ()
        assert screen._mp3_build_tempo() == 1.0

    def test_it_survives_a_practice_speed_change(self, tmp_path, monkeypatch):
        """The practice speed is the only thing that decides the file now."""
        screen = self._screen(tmp_path, monkeypatch)
        self._players_own(screen)
        screen._tempo_factor = 0.7
        assert screen._mp3_build_tempo() == pytest.approx(0.7)
        assert screen._mp3_scale() == pytest.approx(1.0 / 0.7)
        # And the map still says the same thing about where the music is.
        assert screen._sync_map().offset_at(177_000.0) == pytest.approx(-1330.0)

    def test_the_panel_lists_every_point(self, tmp_path, monkeypatch):
        screen = self._screen(tmp_path, monkeypatch)
        self._players_own(screen)
        panel = " ".join(screen._sync_lines)
        assert "0:00" in panel and "2:57" in panel and "4:18" in panel
        assert "2 section" in panel

    def test_the_first_press_says_what_to_do_next(self, tmp_path, monkeypatch):
        screen = self._screen(tmp_path, monkeypatch)
        self._mark(screen, 12_000.0, 0.0)
        panel = " ".join(screen._sync_lines)
        assert "0:12" in panel and "Shift+S" in panel

    def test_the_panel_outlives_an_expiring_note(self, tmp_path, monkeypatch):
        screen = self._screen(tmp_path, monkeypatch)
        self._mark(screen, 12_000.0, 0.0)
        screen._status_note_until = time.monotonic() - 1.0
        assert screen._status_note_text() == ""
        assert screen._sync_lines

    def test_a_held_key_is_not_a_second_press(self, tmp_path, monkeypatch):
        """Key repeat is 300 ms then 40 ms, and a repeated KEYDOWN looks
        exactly like a real one."""
        screen = self._screen(tmp_path, monkeypatch)
        down = pygame.event.Event(pygame.KEYDOWN, key=pygame.K_s,
                                  mod=pygame.KMOD_SHIFT)
        screen._playback_ms = 10_000.0
        screen.handle_event(down)
        screen.handle_event(down)
        screen.handle_event(down)
        assert len(screen._mp3_corrections()) == 1

    def test_a_song_with_no_recording_says_so(self, tmp_path, monkeypatch):
        screen = self._screen(tmp_path, monkeypatch)
        screen._mp3_player = None
        screen._set_sync_point()
        assert "Shift+U" in screen._status_note_text()


class TestTheOutputDeviceIsSomethingTheAppOwns:
    """The sound went flattering and quiet mid-session and stayed that way
    for every song, with the MIDI backing and no recording at all, until the
    app was restarted. That is state this process holds -- and nothing in
    the app named it, measured it, or could drop it without losing the
    sitting."""

    def test_the_mixer_is_asked_for_a_buffer_of_its_own(self):
        """pygame 2 defaults to 512 frames, 11.6 ms, on a machine also
        running aubio, a WSOLA stretch and a 60 Hz loop. A backing track is
        not a monitoring path and nobody can hear 46 ms of it."""
        from pickhero.audio import output
        assert output.BUFFER >= 2048

    def test_it_describes_itself_for_the_run_log(self, monkeypatch):
        from pickhero.audio import output
        monkeypatch.setattr(pygame.mixer, "get_init", lambda: (44100, -16, 2))
        text = output.describe()
        assert "44100 Hz" in text and "2048 frame" in text and "46 ms" in text

    def test_a_closed_mixer_says_so_rather_than_guessing(self, monkeypatch):
        from pickhero.audio import output
        monkeypatch.setattr(pygame.mixer, "get_init", lambda: None)
        assert output.describe() == "(not open)"

    def test_shift_a_reopens_instead_of_toggling_the_input(
        self, tmp_path, monkeypatch
    ):
        """A is the input on/off and must stay that way."""
        song = tmp_path / "backing.mp3"
        song.write_bytes(b"x")
        config = Config()
        config.set_mp3_path_for("song", str(song))
        monkeypatch.setattr(Mp3Player, "open", lambda self: True)
        monkeypatch.setattr(Mp3Player, "ready", property(lambda self: True))
        screen = PlayingScreen(_timeline(), config=config, song_key="song")
        from pickhero.audio import output as out_mod
        monkeypatch.setattr(out_mod, "reopen", lambda: True)
        before = screen._audio_enabled
        screen.handle_event(pygame.event.Event(
            pygame.KEYDOWN, key=pygame.K_a, mod=pygame.KMOD_SHIFT))
        assert screen._audio_enabled == before
        assert "reopened" in screen._status_note_text()

    def test_a_failure_is_named_rather_than_silent(self, tmp_path, monkeypatch):
        song = tmp_path / "backing.mp3"
        song.write_bytes(b"x")
        config = Config()
        config.set_mp3_path_for("song", str(song))
        monkeypatch.setattr(Mp3Player, "open", lambda self: True)
        monkeypatch.setattr(Mp3Player, "ready", property(lambda self: True))
        screen = PlayingScreen(_timeline(), config=config, song_key="song")
        from pickhero.audio import output as out_mod
        monkeypatch.setattr(out_mod, "reopen", lambda: False)
        screen._reopen_output()
        assert "could not be reopened" in screen._status_note_text()


class TestTheLogSaysWhatTheSyncPointsCover:
    """"Synced at the start, apart at the end" is what extrapolation looks
    like from the inside. Beyond the outermost point the map has nothing
    measured to follow, and the count of points alone cannot say that.
    """

    def _log(self, anchors):
        import io
        from pickhero.matcher import NoteMatcher
        from pickhero.tabs.timeline import (MeasureInfo, NoteEvent,
                                            SongMetadata, Timeline)
        from pickhero.ui.scrolling import PlayingScreen
        from pickhero.config import Config

        timeline = Timeline(
            [NoteEvent(timestamp_ms=0.0, duration_ms=100.0, midi_note=40,
                       string=6, fret=0, measure=0)],
            SongMetadata(title="t", tempo=120),
            measures=[MeasureInfo(index=0, start_ms=0.0, end_ms=240_000.0)])
        screen = PlayingScreen(timeline, config=Config())
        screen._song_key = "t"
        screen._matcher = NoteMatcher(timeline, timing_window_ms=150.0)
        screen._mp3_anchors = lambda: list(anchors)
        buffer = io.StringIO()
        screen._write_run_log(buffer)
        return buffer.getvalue()

    def test_it_names_the_span_and_the_share(self):
        text = self._log([(10_000.0, -900.0), (170_000.0, -400.0)])
        line = [l for l in text.splitlines()
                if l.startswith("mp3_sync_covers")]
        assert line, text
        assert "10-170s of" in line[0]

    def test_a_song_with_no_points_says_nothing_rather_than_zero(self):
        assert "mp3_sync_covers" not in self._log([])


class TestARecordingCarriedToAnotherMachine:
    """The stored path is the absolute one the file chooser returned, so
    settings carried to a second machine point at a folder that is not
    there. `merge_stats.py` exists to carry the sync points across, and they
    arrive useless if the recording beside them cannot be found.
    """

    def _config(self, tmp_path, stored):
        from pickhero.config import Config

        config = Config()
        config.songs_dir = str(tmp_path)
        config.set_mp3_path_for("song", str(stored))
        return config

    def test_a_path_that_exists_is_used_as_it_stands(self, tmp_path):
        here = tmp_path / "take.mp3"
        here.write_bytes(b"x")
        assert self._config(tmp_path, here).mp3_path_for("song") == str(here)

    def test_a_path_from_the_other_machine_finds_the_file_by_name(
            self, tmp_path):
        (tmp_path / "take.mp3").write_bytes(b"x")
        config = self._config(tmp_path, r"C:\Users\Someone\Music\take.mp3")
        assert config.mp3_path_for("song") == str(tmp_path / "take.mp3")

    def test_and_the_sync_points_are_not_dropped_by_that(self, tmp_path):
        """Same name, same recording -- the rule the anchors already follow.
        Dropping them here would throw away the most expensive setting in
        the app for the sake of a drive letter."""
        (tmp_path / "take.mp3").write_bytes(b"x")
        config = self._config(tmp_path, r"C:\Users\Someone\Music\take.mp3")
        config.set_mp3_anchors_for("song", [(1000.0, -250.0)])
        config.mp3_path_for("song")
        assert config.mp3_anchors_for("song") == [(1000.0, -250.0)]

    def test_a_recording_that_is_nowhere_stays_what_it_was(self, tmp_path):
        """So the app can still name the file it cannot find. A path
        silently emptied is a backing track that vanished without a word."""
        config = self._config(tmp_path, r"C:\Users\Someone\Music\gone.mp3")
        assert config.mp3_path_for("song").endswith("gone.mp3")

    def test_a_song_with_no_recording_is_still_empty(self, tmp_path):
        from pickhero.config import Config

        config = Config()
        config.songs_dir = str(tmp_path)
        assert config.mp3_path_for("song") == ""


class TestTheRecordingFollowsTheTuning:
    """A song played in another tuning needs the recording shifted with it.

    The transpose is what makes a Drop C song playable on a Drop D guitar:
    the frets do not move, so the same shapes sound a tone higher and the
    backing has to. Two ways that was thrown away, both silent.
    """

    def _screen(self, tmp_path, monkeypatch, tempo=1.0, transpose=0):
        song = tmp_path / "backing.mp3"
        song.write_bytes(b"x")
        config = Config()
        config.set_mp3_path_for("song", str(song))
        config.set_tempo_factor_for("song", tempo)
        monkeypatch.setattr(Mp3Player, "open", lambda self: True)
        monkeypatch.setattr(Mp3Player, "ready", property(lambda self: True))
        screen = PlayingScreen(_timeline(), config=config, song_key="song",
                               transpose=transpose)
        screen._playing = True
        return screen

    def test_full_speed_in_another_tuning_still_needs_a_build(
            self, tmp_path, monkeypatch):
        """The whole bug in one line.

        "No stretch needed" was decided from the practice speed alone, so at
        100 % the original recording was loaded whatever the tuning -- and
        `_mp3_loaded_source_transpose` was then set to the transpose it had
        NOT applied, so the fit check agreed and it was never rebuilt. The
        player heard the recording at its written pitch against a guitar
        playing a tone higher.
        """
        screen = self._screen(tmp_path, monkeypatch, tempo=1.0, transpose=2)
        started = []
        screen._start_mp3_stretch = lambda tempo: started.append(tempo)
        screen._ensure_mp3_source()
        assert started, "a shifted copy was never asked for"
        # And it stays silent meanwhile rather than playing the written pitch
        # under a guitar that is no longer at it.
        assert not screen._mp3_plays()
        assert not screen._mp3_source_fits()

    def test_at_the_written_tuning_full_speed_still_needs_nothing(
            self, tmp_path, monkeypatch):
        """The control: without a shift there is nothing to build."""
        screen = self._screen(tmp_path, monkeypatch, tempo=1.0, transpose=0)
        started = []
        screen._start_mp3_stretch = lambda tempo: started.append(tempo)
        screen._ensure_mp3_source()
        assert started == []
        assert screen._mp3_player.path.name == "backing.mp3"

    def test_a_copy_built_for_another_tuning_is_not_served(
            self, tmp_path, monkeypatch):
        """The second way it was lost. The screen's memo of the last finished
        build was keyed by speed and file only, so the +2 copy was handed
        straight back for the written tuning and the other way round."""
        screen = self._screen(tmp_path, monkeypatch, tempo=0.8, transpose=2)
        other = tmp_path / "backing_080_+0st.wav"
        other.write_bytes(b"x")
        screen._mp3_stretch_done = (0.8, screen._mp3_path(), str(other), 0)
        started = []
        screen._start_mp3_stretch = lambda tempo: started.append(tempo)
        screen._ensure_mp3_source()
        assert started, "the +0 copy was served for a +2 song"

    def test_the_copy_built_for_this_tuning_is_served(
            self, tmp_path, monkeypatch):
        screen = self._screen(tmp_path, monkeypatch, tempo=0.8, transpose=2)
        mine = tmp_path / "backing_080_+2st.wav"
        mine.write_bytes(b"x")
        screen._mp3_stretch_done = (0.8, screen._mp3_path(), str(mine), 2)
        screen._ensure_mp3_source()
        assert screen._mp3_player.path == mine
        assert screen._mp3_plays()

    def test_the_build_is_asked_for_the_semitones_it_needs(
            self, tmp_path, monkeypatch):
        """What actually reaches timestretch.build."""
        import pickhero.audio.timestretch as timestretch
        screen = self._screen(tmp_path, monkeypatch, tempo=1.0, transpose=-2)
        asked = {}

        def fake_build(path, tempo, cache_dir, report, semitones=0.0,
                       engine="wsola"):
            asked["tempo"] = tempo
            asked["semitones"] = semitones
            return tmp_path / "built.wav"

        monkeypatch.setattr(timestretch, "build", fake_build)
        screen._start_mp3_stretch(screen._mp3_build_tempo())
        screen._mp3_stretch_thread.join(timeout=5)
        assert asked["semitones"] == -2
        assert screen._mp3_stretch_done[3] == -2


class TestSayingItIsTheTempo:
    """"Mit einmaligem Anpassen klappt es nur am Anfang. Danach läuft es
    wieder auseinander." An offset moves the song by a constant and cannot
    repair a rate -- and the panel used to answer that with "27 % apart",
    which is true and useless."""

    def _screen(self, tmp_path, monkeypatch, bars=80, bar_ms=3692.3):
        from pickhero.tabs.timeline import (MeasureInfo, NoteEvent,
                                            SongMetadata, Timeline)
        song = tmp_path / "backing.mp3"
        song.write_bytes(b"x")
        config = Config()
        config.set_mp3_path_for("song", str(song))
        monkeypatch.setattr(Mp3Player, "open", lambda self: True)
        monkeypatch.setattr(Mp3Player, "ready", property(lambda self: True))
        notes = [NoteEvent(timestamp_ms=i * bar_ms, duration_ms=400.0,
                           midi_note=40, string=6, fret=3, measure=i)
                 for i in range(bars)]
        measures = [MeasureInfo(index=i, start_ms=i * bar_ms,
                                end_ms=(i + 1) * bar_ms) for i in range(bars)]
        timeline = Timeline(notes, SongMetadata(title="t", tempo=65),
                            measures=measures)
        return PlayingScreen(timeline, config=config, song_key="song")

    def _report(self, tab_s, rec_s):
        return {
            "points": [], "readable": False, "share": 0.9, "windows": 40,
            "ambiguous": 1, "usable": 36, "breaks": [], "sections": 1,
            "sections_used": 1, "unreadable": [], "covered": (0.0, 240.0),
            "song_s": tab_s, "tab_s": tab_s, "recording_s": rec_s,
            "length_gap": abs(tab_s - rec_s) / max(tab_s, rec_s),
            "wrong_length": True,
        }

    def test_it_names_both_lengths_and_both_causes(self, tmp_path,
                                                    monkeypatch):
        """It cannot tell them apart, so it must not pick one. What's Up
        looked like 16 % of tempo and turned out to be mostly structure --
        Songsterr times 72 bars where the tab has 80, so eight of them are
        not in the recording at all and only about 3 % is really tempo."""
        screen = self._screen(tmp_path, monkeypatch)
        lines = " ".join(screen._auto_sync_report_lines(
            [], self._report(295.4, 253.9)))
        assert "4:55" in lines and "4:13" in lines
        assert "65 BPM" in lines and "76" in lines
        assert "music the recording does not" in lines
        assert "either" in lines

    def test_and_says_what_can_actually_repair_it(self, tmp_path, monkeypatch):
        screen = self._screen(tmp_path, monkeypatch)
        lines = " ".join(screen._auto_sync_report_lines(
            [], self._report(295.4, 253.9)))
        assert "Ctrl+U" in lines and "Alt+S" in lines
        assert "nothing was stored" in lines

    def test_a_longer_recording_points_the_other_way(self, tmp_path,
                                                      monkeypatch):
        screen = self._screen(tmp_path, monkeypatch)
        # The tab is 4:55; a 6:40 recording makes the written tempo too
        # FAST. The ratio comes from the open timeline, never from the
        # report's own tab_s -- the bar grid is what the question is about.
        lines = " ".join(screen._auto_sync_report_lines(
            [], self._report(295.4, 400.0)))
        assert "6:40" in lines
        assert "48" in lines, "the tempo it would have to be"

    def test_a_tab_with_tempo_changes_falls_back_to_the_length_line(
            self, tmp_path, monkeypatch):
        """One number cannot describe a file that changes tempo, and naming
        a wrong one would send the player to fix something that is right."""
        from pickhero.tabs.timeline import MeasureInfo, SongMetadata, Timeline
        screen = self._screen(tmp_path, monkeypatch)
        measures, at = [], 0.0
        for i in range(80):
            length = 3692.3 if i < 40 else 1846.0
            measures.append(MeasureInfo(index=i, start_ms=at,
                                        end_ms=at + length))
            at += length
        screen._timeline = Timeline([], SongMetadata(title="t", tempo=65),
                                    measures=measures)
        lines = " ".join(screen._auto_sync_report_lines(
            [], self._report(295.4, 253.9)))
        assert "BPM" not in lines
        assert "not the same transcription" in lines


class TestTheTempoLineOutsideTheTenPerCentGate(TestSayingItIsTheTempo):
    """Parkway Drive: 173 bars at a written 140 BPM is 4:56 against a 5:08
    recording -- 4 % apart, so `wrong_length` never fired and the one number
    the player could act on was computed and never printed. The map IS
    stored there, and extrapolates 6.6 s past its coverage.
    """

    def _grid(self, screen, bars=173, tempo=140.0, beats=4):
        from pickhero.tabs.timeline import (MeasureInfo, SongMetadata,
                                            Timeline)
        bar_ms = 60_000.0 / tempo * beats
        measures = [MeasureInfo(index=i, start_ms=i * bar_ms,
                                end_ms=(i + 1) * bar_ms, beats=beats)
                    for i in range(bars)]
        screen._timeline = Timeline([], SongMetadata(title="t", tempo=tempo),
                                    measures=measures)
        return bars * bar_ms / 1000.0

    def _heard(self, tab_s, rec_s):
        """A reading that WORKED, which is the case the gate used to hide."""
        out = self._report(tab_s, rec_s)
        out.update({"readable": True, "wrong_length": False,
                    "points": [(0.0, -200.0), (240_000.0, -900.0)],
                    "covered": (90.0, 272.0),
                    "length_gap": abs(tab_s - rec_s) / max(tab_s, rec_s)})
        return out

    def test_a_readable_reading_still_names_the_tempo(self, tmp_path,
                                                      monkeypatch):
        screen = self._screen(tmp_path, monkeypatch)
        tab_s = self._grid(screen)
        lines = " ".join(screen._auto_sync_report_lines(
            [(0.0, -200.0), (240_000.0, -900.0)], self._heard(tab_s, 308.5)))
        assert "140 BPM" in lines and "135" in lines
        assert "found by listening" in lines

    def test_and_does_not_claim_nothing_was_stored(self, tmp_path,
                                                   monkeypatch):
        """Inside the gate the points are carrying the difference, so the
        refusal that belongs to a 27 % mismatch would be a lie here."""
        screen = self._screen(tmp_path, monkeypatch)
        tab_s = self._grid(screen)
        lines = " ".join(screen._auto_sync_report_lines(
            [(0.0, -200.0), (240_000.0, -900.0)], self._heard(tab_s, 308.5)))
        assert "nothing was stored" not in lines

    def test_under_the_floor_nothing_is_said(self, tmp_path, monkeypatch):
        """Eva Under Fire reads 1.9 % and its listening stores seven good
        points. A line there would be noise about a song that works."""
        screen = self._screen(tmp_path, monkeypatch)
        tab_s = self._grid(screen, bars=86, tempo=126.0)
        lines = " ".join(screen._auto_sync_report_lines(
            [(0.0, -200.0)], self._heard(tab_s, tab_s * 1.019)))
        assert "BPM" not in lines

    def test_nor_when_the_suggestion_rounds_to_what_is_written(
            self, tmp_path, monkeypatch):
        """The line prints whole BPM, so naming the value it is complaining
        about would be absurd."""
        screen = self._screen(tmp_path, monkeypatch)
        tab_s = self._grid(screen, bars=40, tempo=20.0)
        lines = " ".join(screen._auto_sync_report_lines(
            [(0.0, -200.0)], self._heard(tab_s, tab_s * 1.025)))
        assert "BPM" not in lines

    def _bar_map(self, tab_s, rec_s, bars=173, measures=173):
        return {
            "source": "songsterr", "points": [(0.0, -200.0),
                                              (240_000.0, -900.0)],
            "readable": True, "windows": 43, "usable": 17, "ambiguous": 0,
            "breaks": [], "sections": 1, "sections_used": 1, "unreadable": [],
            "covered": (90.0, 272.0), "song_s": tab_s, "share": 0.4,
            "wrong_bars": False, "wrong_length": False, "spikes": 0,
            "bars": bars, "measures": measures, "constant_s": -1.2,
            "scatter_ms": 180.0, "offered": [bars],
            "tab_s": tab_s, "recording_s": rec_s,
        }

    def test_a_bar_map_of_this_tabs_own_bars_rules_the_music_out(
            self, tmp_path, monkeypatch):
        """Songsterr times one point per bar, so a map of 173 bars against a
        173-bar tab is proof that no music is missing -- which turns "either
        the tempo or 4 % of missing music" into the tempo, full stop. The
        listening can never establish that."""
        screen = self._screen(tmp_path, monkeypatch)
        tab_s = self._grid(screen)
        lines = " ".join(screen._auto_sync_report_lines(
            [(0.0, -200.0)], self._bar_map(tab_s, 308.5)))
        assert "140 BPM" in lines and "135" in lines
        assert "music the recording does not" not in lines
        assert "either" not in lines

    def test_a_map_of_fewer_bars_leaves_both_causes_standing(
            self, tmp_path, monkeypatch):
        """`_covers` accepts a shorter map where every bar past it is empty,
        so the counts matching is the test and not the map's presence."""
        screen = self._screen(tmp_path, monkeypatch)
        tab_s = self._grid(screen)
        lines = " ".join(screen._auto_sync_report_lines(
            [(0.0, -200.0)], self._bar_map(tab_s, 308.5, bars=165)))
        assert "140 BPM" in lines
        assert "music the recording does not" in lines

    def test_the_bar_map_path_reports_both_lengths(self, monkeypatch):
        """Without them the sentence cannot be built at all, and the feature
        would silently do nothing on the one song it was asked for."""
        import numpy as np
        from pickhero.audio import autosync
        from pickhero.tabs.timeline import (MeasureInfo, SongMetadata,
                                            Timeline)
        measures = [MeasureInfo(index=i, start_ms=i * 1000.0,
                                end_ms=(i + 1) * 1000.0) for i in range(4)]
        song = Timeline([], SongMetadata(title="t", tempo=120),
                        measures=measures)
        monkeypatch.setattr(autosync, "decode", lambda path,
                            samplerate=44100: (np.zeros(44100 * 7), 44100))
        monkeypatch.setattr(autosync, "chroma_of_audio", lambda s, r,
                            progress=None: (np.zeros((100, 12)), 21.5))
        monkeypatch.setattr(autosync, "chroma_of_timeline",
                            lambda tl, fps: np.zeros((100, 12)))
        monkeypatch.setattr(autosync, "drift_curve", lambda tab, rec, fps,
                            progress=None: [(0.0, 1.0, 0.9)])
        report = autosync.align_to_bar_times(
            song, "audio.mp3", [0.0, 1.0, 2.0, 3.0])
        assert report["tab_s"] == pytest.approx(4.0, abs=0.1)
        assert report["recording_s"] == pytest.approx(7.0, abs=0.1)


class TestNoPathThatWritesTheSyncLeavesANudgeStanding:
    """`base_offset_ms` is a correction ON TOP of the points, so a stale one
    is added to every one of them.

    The player's Californication: a -3000 ms nudge dialled in by hand while
    the song had no map at all, and then a measured map arriving underneath
    it. Both measurements -- the listening and Songsterr's bar map -- agreed
    on that song to within 1 to 180 ms over five minutes, and the recording
    was still exactly three seconds out from the first bar to the last,
    because nothing spent the nudge.

    `Shift+S` has spent it since it was written and says why. `Ctrl+S` and
    `Ctrl+Shift+S` did not. So the property is asserted over every path that
    writes the sync rather than over the one that was reported.
    """

    def _screen(self, tmp_path, monkeypatch):
        song = tmp_path / "backing.mp3"
        song.write_bytes(b"x")
        config = Config()
        config.set_mp3_path_for("song", str(song))
        monkeypatch.setattr(Mp3Player, "open", lambda self: True)
        monkeypatch.setattr(Mp3Player, "ready", property(lambda self: True))
        screen = PlayingScreen(_timeline(), config=config, song_key="song")
        screen._config.set_mp3_offset_for("song", -3000.0)
        return screen

    def test_the_measurement_spends_it(self, tmp_path, monkeypatch):
        points = [(0.0, -3662.0), (150_000.0, -3063.0), (300_000.0, -1288.0)]
        TestAutoSyncInsideTheApp()._found(monkeypatch, points)
        screen = self._screen(tmp_path, monkeypatch)
        screen._start_auto_sync()
        TestAutoSyncInsideTheApp()._run(screen)
        assert screen._mp3_anchors() == points
        assert screen._mp3_offset() == 0.0
        # Every point, not just the first: the nudge was a flat error.
        for at, offset in points:
            assert screen._sync_map().offset_at(at) == pytest.approx(offset)

    def test_and_says_that_it_did(self, tmp_path, monkeypatch):
        """A number that vanishes without a word is the next report."""
        TestAutoSyncInsideTheApp()._found(
            monkeypatch, [(0.0, -3662.0), (300_000.0, -1288.0)])
        screen = self._screen(tmp_path, monkeypatch)
        screen._start_auto_sync()
        TestAutoSyncInsideTheApp()._run(screen)
        assert any("nudge" in line for line in screen._sync_lines)

    def test_a_song_with_no_nudge_says_nothing(self, tmp_path, monkeypatch):
        TestAutoSyncInsideTheApp()._found(
            monkeypatch, [(0.0, -260.0), (300_000.0, -1288.0)])
        screen = self._screen(tmp_path, monkeypatch)
        screen._config.set_mp3_offset_for("song", 0.0)
        screen._start_auto_sync()
        TestAutoSyncInsideTheApp()._run(screen)
        assert not any("nudge" in line for line in screen._sync_lines)

    def test_clearing_clears_the_offset_too(self, tmp_path, monkeypatch):
        screen = self._screen(tmp_path, monkeypatch)
        screen._config.set_mp3_anchors_for("song", [(0.0, -100.0),
                                                    (60_000.0, -200.0)])
        screen._clear_sync_rate()
        assert screen._mp3_anchors() == []
        assert screen._mp3_offset() == 0.0
        assert screen._sync_map().offset_at(30_000.0) == 0.0

    def test_pinning_a_point_still_spends_it(self, tmp_path, monkeypatch):
        """The rule that was already right, pinned so it stays that way."""
        screen = self._screen(tmp_path, monkeypatch)
        screen._playback_ms = 60_000.0
        screen._set_sync_point()
        assert screen._mp3_offset() == 0.0
        assert screen._sync_map().offset_at(60_000.0) == pytest.approx(-3000.0)

    def test_a_different_recording_drops_it(self, tmp_path, monkeypatch):
        screen = self._screen(tmp_path, monkeypatch)
        screen._forget_sync_for_new_recording()
        assert screen._mp3_offset() == 0.0


class TestWhatABreakIsSaidToBe(TestAutoSyncInsideTheApp):
    """"Würde mir die App auch sagen, dass ich eine andere Audioquelle
    brauche?"

    It said a time and "check those places by ear", which points at a sync
    point -- and `SyncMap` clamps a segment's slope, so a ten-second step
    over a six-second gap is spread across the music rather than expressed.
    No amount of ear fixes it.

    And without a LINK there is nothing to do about it either: "ohne Link
    habe ich keine Lösung." Songsterr's points were timed against one
    particular upload, which is why their own player never shows this, and
    that video's id has been in the map cached beside the tab all along.
    """

    def _panel(self, tmp_path, monkeypatch, breaks, **kw):
        points = [(0.0, -260.0), (60_000.0, -300.0)]
        self._found(monkeypatch, points, windows=47, usable=29,
                    breaks=breaks, **kw)
        screen = self._screen(tmp_path, monkeypatch)
        screen._start_auto_sync()
        self._run(screen)
        return " ".join(screen._sync_lines)

    def test_it_is_said_in_bars(self, tmp_path, monkeypatch):
        """Seconds are a number; bars are the unit the difference comes in."""
        panel = self._panel(tmp_path, monkeypatch,
                            [_break(89.0, -8.8, bars=4.4)])
        assert "4.4 bars" in panel

    def test_and_names_which_side_has_the_music(self, tmp_path, monkeypatch):
        mine = self._panel(tmp_path, monkeypatch,
                           [_break(89.0, -8.8, bars=4.4)])
        theirs = self._panel(tmp_path, monkeypatch,
                             [_break(89.0, +8.8, bars=4.4)])
        assert "the tab has 4.4 bars this recording has not" in mine
        assert "this recording has 4.4 bars the tab has not" in theirs

    def test_under_a_bar_is_not_said_at_all(self, tmp_path, monkeypatch):
        """Music cannot be missing by two thirds of a bar."""
        panel = self._panel(tmp_path, monkeypatch,
                            [_break(89.0, -1.0, bars=0.7)])
        assert "bars" not in panel

    def test_a_jump_across_a_hole_is_not_called_music(self, tmp_path,
                                                      monkeypatch):
        """Dry County. It is `unknown rate x gap`, and saying otherwise sent
        the player to replace a recording that was never wrong."""
        panel = self._panel(tmp_path, monkeypatch,
                            [_break(435.0, -10.3, bars=6.9, gap_s=108.0)])
        assert "bars" not in panel
        assert "nothing is readable between" in panel
        assert "10.3 s" in panel

    def test_both_causes_are_named(self, tmp_path, monkeypatch):
        """Nothing in the lag curve tells a different edit from a window
        that matched the wrong repeat. Godsmack's 3.9 bars and Dry County's
        are the same shape."""
        panel = self._panel(tmp_path, monkeypatch,
                            [_break(89.0, -8.8, bars=4.4)])
        assert "different edit" in panel and "wrong repeat" in panel

    def test_the_link_is_given_where_there_is_one(self, tmp_path,
                                                  monkeypatch):
        import json
        from pickhero.tabs import songsterr
        tab = tmp_path / "song.gp5"
        tab.write_bytes(b"x")
        (tmp_path / "song.songsterr.json").write_text(json.dumps({
            "songId": 1, "revisionId": 2, "title": "t", "artist": "a",
            "entries": [{"videoId": "Q-UWZg1d6BU", "feature": None,
                         "points": [0.0, 3.0, 6.0]}]}))
        assert songsterr.video_url_for(tab) == "youtu.be/Q-UWZg1d6BU"

    def test_and_names_the_key_that_gets_one_where_there_is_not(
            self, tmp_path, monkeypatch):
        panel = self._panel(tmp_path, monkeypatch,
                            [_break(89.0, -8.8, bars=4.4)])
        assert "Ctrl+U" in panel, "a line with nothing to act on"

    def test_the_hud_says_it_without_opening_the_panel(self, tmp_path,
                                                       monkeypatch):
        """`_sync_lines` is drawn by S and by nothing else, so a player who
        never presses it is never told. The fifth time in this project that
        a feature could not be seen working."""
        points = [(0.0, -260.0), (60_000.0, -300.0)]
        self._found(monkeypatch, points, windows=47, usable=29,
                    breaks=[_break(89.0, -8.8, bars=4.4)])
        screen = self._screen(tmp_path, monkeypatch)
        said = []
        screen._say = said.append
        screen._start_auto_sync()
        self._run(screen)
        assert said and "4.4 bars" in said[0] and "1:29" in said[0]

    def test_and_says_the_hole_too(self, tmp_path, monkeypatch):
        """The commoner case, and the one the player actually met."""
        points = [(0.0, -260.0), (60_000.0, -300.0)]
        self._found(monkeypatch, points, windows=47, usable=29,
                    breaks=[_break(435.0, -10.3, bars=6.9, gap_s=108.0)])
        screen = self._screen(tmp_path, monkeypatch)
        said = []
        screen._say = said.append
        screen._start_auto_sync()
        self._run(screen)
        assert said and "10.3 s" in said[0]

    def test_a_clean_song_says_nothing_at_all(self, tmp_path, monkeypatch):
        points = [(0.0, -260.0), (60_000.0, -300.0)]
        self._found(monkeypatch, points, windows=42, usable=32)
        screen = self._screen(tmp_path, monkeypatch)
        said = []
        screen._say = said.append
        screen._start_auto_sync()
        self._run(screen)
        assert not said


class TestWhereTheMapCameFromTravelsWithIt:
    """A step in a per-bar map is music; a step in a searched one is a fault.

    *"Sync sehr schwierig zu erreichen. Musste haendisch nachsyncen."* On the
    player's Trans-Siberian Orchestra file the bar map is right -- 28 of 31
    windows, 73 ms of scatter -- and says the recording holds a bar of the
    intro for 6.08 s where the tab writes 3.12. The clamp could not express
    that, so it smeared a 2.3 s step across twelve seconds and the picture
    fell a second behind over the whole intro.
    """

    def _screen(self, tmp_path, monkeypatch):
        song = tmp_path / "backing.mp3"
        song.write_bytes(b"x")
        config = Config()
        config.set_mp3_path_for("song", str(song))
        monkeypatch.setattr(Mp3Player, "open", lambda self: True)
        monkeypatch.setattr(Mp3Player, "ready", property(lambda self: True))
        return PlayingScreen(_timeline(), config=config, song_key="song")

    STEP = [(0.0, 0.0), (18_700.0, 745.0), (31_170.0, -1556.0)]

    def test_the_screen_asks_the_config_which_kind_it_has(
        self, tmp_path, monkeypatch
    ):
        screen = self._screen(tmp_path, monkeypatch)
        screen._config.set_mp3_anchors_for("song", self.STEP)
        assert not screen._sync_map().made
        screen._config.set_mp3_anchors_for("song", self.STEP, made=True)
        assert screen._sync_map().made

    def test_and_it_changes_where_the_picture_is_put(
        self, tmp_path, monkeypatch
    ):
        """The flag is not bookkeeping: it is what places the recording."""
        screen = self._screen(tmp_path, monkeypatch)
        middle = (18_700.0 + 31_170.0) / 2
        screen._config.set_mp3_anchors_for("song", self.STEP)
        found = screen._mp3_ms(middle)
        screen._config.set_mp3_anchors_for("song", self.STEP, made=True)
        made = screen._mp3_ms(middle)
        assert abs(found - made) > 500.0

    def test_clearing_the_points_clears_it(self, tmp_path, monkeypatch):
        """Both go through the one setter, so a song whose map was dropped
        cannot keep the permission that map carried -- and every caller that
        clears the anchors (a new recording, Ctrl+Shift+S) gets it free."""
        screen = self._screen(tmp_path, monkeypatch)
        screen._config.set_mp3_anchors_for("song", self.STEP, made=True)
        screen._config.set_mp3_anchors_for("song", [])
        assert not screen._config.mp3_map_is_made("song")
        assert not screen._sync_map().made

    def test_re_measuring_by_ear_takes_it_back(self, tmp_path, monkeypatch):
        """The failure the setter's shape prevents: a bar map replaced by a
        listening result would otherwise leave the old permission standing
        and bend the new map three times as far as it should."""
        screen = self._screen(tmp_path, monkeypatch)
        screen._config.set_mp3_anchors_for("song", self.STEP, made=True)
        screen._config.set_mp3_anchors_for("song", self.STEP)
        assert not screen._sync_map().made

    def test_it_travels_with_the_song(self, tmp_path, monkeypatch):
        """Named `song_something`, so the sidecar, the merge, forget_song and
        rename_song all carry it without anybody writing the name down."""
        from pickhero.tabs import sidecar
        screen = self._screen(tmp_path, monkeypatch)
        screen._config.set_mp3_anchors_for("song", self.STEP, made=True)
        assert "song_mp3_made" in sidecar.song_fields(screen._config)
        carried = sidecar.collect("song", screen._config)
        assert carried["settings"].get("song_mp3_made") is True

    def test_a_song_nobody_measured_is_treated_as_the_riskier_kind(
        self, tmp_path, monkeypatch
    ):
        """Every song synced before the flag existed has no entry, and the
        tight clamp is the safe answer for those."""
        screen = self._screen(tmp_path, monkeypatch)
        screen._config.song_mp3_anchors["song"] = [list(p) for p in self.STEP]
        assert not screen._sync_map().made


class TestWhichEngineStretchedTheRecording:
    """Shift+X picks between the app's own WSOLA and Signalsmith.

    Both engines are asked for the same length and both deliver it to the
    sample, which is the whole point of them -- so a copy from the other
    engine looks like a fit on every other test there is. Nothing but the
    engine itself can say, which is why it is tracked in three places: the
    cache name on disk, this screen's one-entry memo, and the fit check.
    """

    def _screen(self, tmp_path, monkeypatch, tempo=0.8, engine="wsola"):
        song = tmp_path / "backing.mp3"
        song.write_bytes(b"x")
        config = Config()
        config.set_mp3_path_for("song", str(song))
        config.set_tempo_factor_for("song", tempo)
        config.stretch_engine = engine
        monkeypatch.setattr(Mp3Player, "open", lambda self: True)
        monkeypatch.setattr(Mp3Player, "ready", property(lambda self: True))
        monkeypatch.setattr(Config, "save", lambda self: None)
        screen = PlayingScreen(_timeline(), config=config, song_key="song")
        screen._playing = True
        return screen

    def _press(self, screen, shift=True):
        # The CHARACTER is one of the three signals `shift_held` reads -- a
        # capital X is what was typed, however the layout produced it -- so
        # an unshifted press has to carry a lower-case one or it is a shifted
        # press with the modifier missing, which is the case that rule exists
        # for.
        return screen.handle_event(pygame.event.Event(
            pygame.KEYDOWN, key=pygame.K_x,
            mod=pygame.KMOD_LSHIFT if shift else 0,
            unicode="X" if shift else "x"))

    def test_the_key_switches_the_engine(self, tmp_path, monkeypatch):
        screen = self._screen(tmp_path, monkeypatch)
        monkeypatch.setattr(timestretch, "available", lambda engine: "")
        self._press(screen)
        assert screen._config.stretch_engine == "signalsmith"
        self._press(screen)
        assert screen._config.stretch_engine == "wsola"

    def test_the_plain_key_still_lowers_the_gate(self, tmp_path, monkeypatch):
        """An `elif` chain is read in order, so a shifted key placed after its
        unshifted twin is never reached -- which is how the chord view once
        shipped inert."""
        screen = self._screen(tmp_path, monkeypatch)
        before = screen._noise_gate_db
        self._press(screen, shift=False)
        assert screen._noise_gate_db == before - 5
        assert screen._config.stretch_engine == "wsola"

    def test_an_engine_that_is_not_installed_says_so_and_does_not_switch(
            self, tmp_path, monkeypatch):
        """An optional dependency may never become a hard one, and a key that
        silently does nothing is worse than one that says why."""
        screen = self._screen(tmp_path, monkeypatch)
        monkeypatch.setattr(
            timestretch, "available",
            lambda engine: "" if engine == "wsola" else "not installed")
        self._press(screen)
        assert screen._config.stretch_engine == "wsola"
        assert "not installed" in (screen._status_note_text() or "")

    def test_a_copy_from_the_other_engine_is_not_a_fit(self, tmp_path,
                                                       monkeypatch):
        screen = self._screen(tmp_path, monkeypatch)
        monkeypatch.setattr(timestretch, "available", lambda engine: "")
        screen._mp3_player._scale = screen._mp3_scale()
        screen._mp3_loaded_build = 0.8
        screen._mp3_loaded_source_transpose = 0
        screen._mp3_loaded_engine = "wsola"
        assert screen._mp3_source_fits()
        screen._config.stretch_engine = "signalsmith"
        assert not screen._mp3_source_fits()

    def test_nor_is_it_a_hit_in_the_memo_in_front_of_the_cache(
            self, tmp_path, monkeypatch):
        """The cache on disk has it right; it was this one-entry memo that
        did not, for the transpose, once already."""
        screen = self._screen(tmp_path, monkeypatch)
        monkeypatch.setattr(timestretch, "available", lambda engine: "")
        entry = (0.8, screen._mp3_path(), "x.wav", 0, "wsola")
        assert screen._mp3_stretch_matches(entry, 0.8)
        screen._config.stretch_engine = "signalsmith"
        assert not screen._mp3_stretch_matches(entry, 0.8)

    def test_the_engine_reaches_the_build(self, tmp_path, monkeypatch):
        monkeypatch.setattr(timestretch, "available", lambda engine: "")
        screen = self._screen(tmp_path, monkeypatch, engine="signalsmith")
        asked = []
        monkeypatch.setattr(
            timestretch, "build",
            lambda path, tempo, cache, progress=None, plan=(), semitones=0,
            engine="wsola": asked.append(engine) or (tmp_path / "x.wav"))
        screen._ensure_mp3_source()
        screen._mp3_stretch_thread.join(timeout=5)
        assert asked == ["signalsmith"]

    def test_an_engine_that_cannot_build_is_never_asked_for(self, tmp_path,
                                                            monkeypatch):
        """The fall-back is in ONE place -- `_stretch_engine` -- or the fit
        check compares the engine that was asked for against the one that was
        used and rebuilds the same copy for ever."""
        screen = self._screen(tmp_path, monkeypatch, engine="signalsmith")
        monkeypatch.setattr(
            timestretch, "available",
            lambda engine: "" if engine == "wsola" else "not installed")
        assert screen._stretch_engine() == "wsola"

    def test_the_hud_counts_seconds_while_nothing_can_report_a_fraction(
            self, tmp_path, monkeypatch):
        """Signalsmith is one opaque call, so its percentage would stand at
        0 % for six to ten seconds -- which is what a frozen app looks like.
        Not a special case for one engine: the decode happens before the
        first report either way."""
        screen = self._screen(tmp_path, monkeypatch)
        screen._mp3_stretch_progress = 0.0
        screen._mp3_stretch_since = time.perf_counter() - 4.0
        assert "4 s" in screen._mp3_hud_text()
        screen._mp3_stretch_progress = 0.42
        assert "42%" in screen._mp3_hud_text()

    def test_the_footer_names_it_only_when_it_is_not_the_default(
            self, tmp_path, monkeypatch):
        """The rule W and Q already follow: an entry that would say "wsola"
        on every song ever played is the wallpaper this footer was cut down
        to remove, and this footer has already cost a row of music once by
        wrapping to a second line."""
        monkeypatch.setattr(timestretch, "available", lambda engine: "")
        screen = self._screen(tmp_path, monkeypatch)
        assert not [e for e, _ in screen.footer_segments() if "Stretch" in e]
        screen._config.stretch_engine = "signalsmith"
        named = [e for e, _ in screen.footer_segments() if "Stretch" in e]
        assert named and "signalsmith" in named[0]
