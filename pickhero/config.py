"""User settings management.

Settings stored as JSON in the user's home directory.
"""

import json
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

CONFIG_DIR = Path.home() / ".pickhero"
CONFIG_FILE = CONFIG_DIR / "settings.json"

# Plausible bound for latency compensation. Kept here rather than in the UI so
# a stored runaway can be repaired on load, before any screen exists.
MAX_LATENCY_OFFSET_MS = 300.0

# The noise gate's useful range. The gate exists to stop the detector chasing
# room noise -- it is not a volume control, and one set ABOVE the level at
# which the DETECTOR itself gives up simply throws away strikes that could
# still have been read. The measured table behind QUIET_PEAK_DB says a strike
# whose loudest hop reaches -44 dB is still heard with the right pitch 83 % of
# the time, and the hops either side of that peak are quieter than the peak
# itself, so the gate stays a margin below it.
#
# The ceiling was -20 dB for one cycle and the HUD's own advice could walk a
# gate there five decibels at a time. At -20 dB a run of this song discarded
# 40 % of its audio: the distorted chorus survived and the clean verse was
# deleted, 54 % of single-note picks never producing a strike at all against
# 84 % of chord picks. A gate above the ceiling is that bug's residue rather
# than a choice, and is corrected on load.
# How far the recording's speed may be corrected against the tab. A real
# mismatch is around a percent -- 1.09 % on the song this was built for --
# so ten percent is far outside anything a tab and its recording produce,
# and a value past it means the two sync points were not what they looked
# like. Refusing is better than silently playing the song at the wrong
# speed, which is indistinguishable from a broken recording.
# The furthest a song may be shifted to suit a differently tuned guitar.
# Five semitones covers every pair inside a tuning family -- Drop A to Drop D,
# B Standard to Standard -- and past that the frets would want recomputing
# rather than the pitch shifting.
MAX_TRANSPOSE = 5

MIN_MP3_RATE = 0.9
MAX_MP3_RATE = 1.1

MAX_GATE_DB = -50.0
# Below this a gate is indistinguishable from no gate, and it is where the
# HUD's own level meter starts, so a marker outside it could not be drawn.
MIN_GATE_DB = -80.0


@dataclass
class StringCalibration:
    """Calibration data for a single guitar string."""
    midi_note: int        # detected MIDI note (e.g. 40 for E2)
    frequency: float      # median detected frequency (Hz)
    noise_floor_db: float  # noise floor measured before playing


@dataclass
class AudioConfig:
    """Audio capture and detection settings."""
    device_index: int | None = None  # None = system default
    #: Which audio OUTPUT the mixer opens, in SDL's own spelling, or "" for
    #: the system default. A NAME and not an index, because that is what
    #: `pygame.mixer.init(devicename=...)` takes and an index is not stable
    #: across a reboot or a device being unplugged.
    #:
    #: *"Ueber Focusrite kommt kein MP3 mehr auf dem Mac. Mit D habe ich das
    #: richtige Interface ausgewaehlt."* -- `D` is the INPUT, and until now
    #: there was no answer at all for the other half: SDL took the system
    #: default at the first `mixer.init()` and the whole session played to it.
    #:
    #: It lives in the audio block, so `song_settings()` leaves it where it
    #: is: a device name describes one machine's interface, and carrying it
    #: to the other laptop would silence that one while looking like a
    #: settings problem.
    output_device: str = ""
    sample_rate: int = 44100
    buf_size: int = 4096
    hop_size: int = 512
    confidence_threshold: float = 0.8
    # Measured, not guessed. At aubio's 0.3 an ARPEGGIO loses most of its
    # picks: a new note under a ringing chord is a small change in spectral
    # flux, so the onset never fires and the strike never reaches anything
    # downstream. On the player's own take, picks heard went 37 % -> 88 %
    # between 0.30 and 0.05, and the score of that passage 20 % -> 30 %. A
    # single-note line is indifferent (93-100 % at every value from 0.02 to
    # 0.40); only the count of spurious strikes moves, and those cost nothing
    # -- see tools/sweep_onset_threshold.py.
    onset_threshold: float = 0.05
    noise_gate_db: float = -60.0  # ignore signals below this dB level
    # Let the app set the gate from the room it can hear, rather than
    # leaving a number nobody can judge by ear. See MAX_GATE_DB and the
    # sweep in tools/sweep_noise_gate.py: the gate buys nothing anywhere
    # in its safe range, so there is no optimum to hunt for -- only a
    # ceiling to stay under, and that ceiling moves with the interface.
    auto_gate: bool = True
    #: Set only by the settings screen. X and C used to write `auto_gate`
    #: straight into the file, so a stored False cannot say whether anybody
    #: chose it -- see the repair in `Config.load` and `_take_gate_by_hand`.
    auto_gate_repaired: bool = False
    yin_tolerance: float = 0.15  # YIN dip threshold, NOT the confidence filter
    #: What PortAudio is asked to negotiate for the INPUT stream: "low" or
    #: "high". The app has always asked for 512-sample blocks and never said
    #: anything about the latency, so sounddevice's default -- "high" --
    #: decided, and on CoreAudio that is not a small number: measured on the
    #: player's Mac the ring advanced in about **100 ms bursts, ten a
    #: second** (1367 frames rejected by the clock loop's gap filter over
    #: 137 s, and `worst_note_backlog 9`, which is nine hops delivered at
    #: once). Two independent counts, one answer.
    #:
    #: 512 samples at 44.1 kHz is 11.6 ms, so the app was asking for one
    #: thing and being handed nine. What that costs is NOT the stamp -- a
    #: strike is stamped from the ring's own sample counter and is exact
    #: whenever it arrives -- it is everything the MAIN thread reads about
    #: audio time between frames, and both of the clock loop's slack
    #: constants were fitted against an 11.6 ms block (see
    #: AUDIO_CLOCK_SLACK_MS). The same run reported `audio_clock_ratio
    #: 11.5813`, which is not a reading of anything.
    #:
    #: "low" by default because it is a no-op where the blocks are already
    #: small -- the player's Windows laptop reads `audio_clock_ratio 1.0009`
    #: -- and the fix where they are not. What it risks is dropped buffers,
    #: which every run log counts, and the device may refuse it: a stream
    #: that will not open at the asked-for latency is opened at the device's
    #: own and SAYS so rather than failing.
    input_latency: str = "low"


@dataclass
class DisplayConfig:
    """Display and rendering settings."""
    width: int = 1280
    height: int = 720
    visible_beats: int = 16
    hit_zone_fraction: float = 0.20
    # Hand each picture to the panel on ITS beat instead of on a software
    # timer. Measured before this existed: the app delivers 60.0 pictures a
    # second into a display Windows calls 59, which shows one of them twice
    # at some interval nothing in the app can see -- and its own cadence
    # jitters by 3 ms on a 16.7 ms frame, 15 to 18 % of frames on one laptop
    # and 6 to 10 % on the other whose panel really is 60.
    #
    # Off by default and a KEY rather than a setting buried in a menu,
    # because it cannot be argued: pygame needs SCALED for it, which fixes a
    # logical size and letterboxes on resize instead of relaying out, and a
    # driver may refuse the request outright. It has to be tried on the
    # machine, both ways, with the run log open.
    vsync: bool = False
    # What the display ACTUALLY did with that request, filled in when the
    # window is opened. Not stored: it belongs to this run on this machine,
    # and the whole reason it exists is that "asked" and "got" turned out to
    # be different things nobody could tell apart from a log.
    vsync_outcome: str = field(default="off", repr=False)
    # Wait for the next frame precisely instead of asking the system to
    # sleep for it. Windows cannot sleep to the millisecond, which is where
    # the measured 3 ms of jitter comes from -- a frame ready late misses
    # its refresh and is held for two, and that is judder rather than blur.
    #
    # Costs a busy wait, but only the last two milliseconds of each frame:
    # about a tenth of one core, not the whole of it. The first estimate of
    # this cost was six times too high and nearly buried the idea.
    steady_pace: bool = False


@dataclass
class Config:
    """Application settings."""
    audio: AudioConfig = field(default_factory=AudioConfig)
    display: DisplayConfig = field(default_factory=DisplayConfig)
    songs_dir: str = "songs"
    # The speed the last song was practised at. Kept because tools outside
    # the app read it (record_reference writes it into a take's manifest, and
    # an analysis that does not know the speed reads a stretched take against
    # the wrong grid). What a song STARTS at comes from song_tempo_factors.
    tempo_factor: float = 1.0
    # {song key: speed}. Practice speed belongs to the piece, not to the app:
    # the solo you are learning at 70 % should still be at 70 % tomorrow, and
    # the song you have finished should not open slowed down because something
    # else needed it. Anything not in here starts at full speed.
    song_tempo_factors: dict = field(default_factory=dict)
    # The chord extension: grip diagrams and a block round each chord. A
    # setting rather than screen state, because the player looked for it in
    # the settings screen -- which is the right place for anything set once
    # and then living on invisibly.
    #: The chord ladder: 0 nothing, 1 the blocks that say which notes are
    #: one grip, 2 the grip cards as well. It was a bool while the blocks
    #: could not be switched off, so a stored one migrates below.
    chord_view: int = 1
    # Which engine builds the stretched copy of a recording for the practice
    # speed. "wsola" is the app's own and is always there; "signalsmith" is
    # the python-stretch wheel. Measured with the project's own instrument,
    # neither wins on pitch, time or length by more than the measurement's
    # own precision, and WSOLA builds 1.6x faster -- so this exists for the
    # EAR, the default stays WSOLA, and the two smear differently rather
    # than one being better. It is a setting rather than a replacement for
    # that reason -- and it lives on the
    # MACHINE rather than travelling with a song, which is also what makes
    # an A/B possible: the two laptops can sit on different engines while
    # being compared. See audio/timestretch.py.
    stretch_engine: str = "wsola"
    # Which of the three ways of drawing a song opens first: "standard"
    # (the scrolling board), "hybrid" (two rows that hold still while the
    # playhead moves) or "tab" (the engraved page). A setting rather than
    # screen state for the same reason the chord view is one: it is chosen
    # once and then lives on, and the place to change it is the screen that
    # SHOWS what is set.
    default_view: str = "standard"
    timing_window_ms: float = 150.0
    audio_latency_offset_ms: float = 0.0
    chord_threshold_ms: float = 50.0
    backing_track_enabled: bool = True
    # The written part of the track being played, as a guide to hear. Off by
    # default: producing that part is the whole point of the app, and hearing
    # it play itself on the first run would teach the wrong thing.
    guide_track_enabled: bool = False
    count_in_beats: int = 4
    theme: str = "dark"
    max_fret: int = 24
    active_strings: list[bool] = field(default_factory=lambda: [True] * 6)
    chord_partial_credit: bool = True
    # Check each string of a chord against the raw audio and mark the ones
    # proven to be on the wrong fret. Costs ~380 ms before a chord's verdict
    # settles, so it can be turned off for pure latency.
    chord_verify: bool = True
    # Judge how far a bend actually went, from the pitch contour the detector
    # already produces. It can only ever turn a bent note from green to
    # yellow -- a bend played short is a note played imperfectly, not a note
    # missed -- but its thresholds are not yet fitted to real playing, so it
    # is a switch rather than a fact of life.
    bend_check: bool = True
    # Manual scroll speed trim, on top of the speed derived from the song.
    # Above 1.0 scrolls faster, below 1.0 slower.
    scroll_speed_factor: float = 1.0
    # Shift the MIDI backing against the scrolling notes. Positive sounds
    # LATER. The two are generated from the same timeline, but what you hear
    # goes through a synth and a sound card while what you see does not.
    backing_offset_ms: float = 0.0
    # Per-song overrides for the above, keyed by song. How far the backing
    # lags depends on how busy the arrangement is, so one global value never
    # fits everything.
    song_backing_offsets: dict = field(default_factory=dict)
    # Recorded audio as a backing track, alongside the MIDI one rather than
    # instead of it: hearing both at once is how the recording gets lined up
    # against the click in the first place, and either can then be switched
    # off on its own.
    mp3_backing_enabled: bool = True
    # {song key: path to the recording}. Per song by nature -- there is no
    # sensible global default for "the audio of this song".
    song_mp3_paths: dict = field(default_factory=dict)
    # {song key: offset ms}. Positive sounds LATER. Separate from the MIDI
    # offset because an MP3 decoder emits encoder padding before the music
    # and how much depends on the encoder, so this cannot be derived.
    song_mp3_offsets: dict = field(default_factory=dict)
    # How fast the recording runs against the tab, per song. A tab is a fixed
    # grid; a band is not, so a downloaded tab and a recording of the real
    # performance walk apart -- measured at 1.09 % on the song that prompted
    # this, which is 2.7 s over four minutes. Set by lining the recording up
    # at two places and letting the app fit the line between them. 1.0 means
    # untouched, which is what every song starts at.
    song_mp3_rates: dict = field(default_factory=dict)
    # {song key: Songsterr song id}. Songsterr stores a timestamp per BAR
    # into a YouTube video, and a made map never fails on a song that
    # repeats itself -- which is exactly where listening does. Kept per song
    # because it belongs to the tab, not to the app.
    song_songsterr: dict = field(default_factory=dict)
    # {song key: "auto" | "songsterr" | "listen" | "hand"}. WHICH measurement
    # this song's sync comes from, decided by the player and not by the app.
    # "auto" takes Songsterr's bar map and falls back to the listening when
    # the map does not fit this recording; the other three do one thing and
    # say so. The default is auto only because a song nobody has decided
    # about has to do something.
    song_sync_source: dict = field(default_factory=dict)
    #: Set once on load, when every stored "songsterr" was turned back into
    #: "auto". See the repair in `load`.
    sync_source_repaired: bool = False
    # Where the player lined the recording up, per song, as
    # [[song ms, offset ms], ...]. A LIST because two points are a straight
    # line and a band that played without a click does not follow one:
    # measured on the player's own song, the offset runs -260 ms, -1330 ms
    # and back to -260 ms, so the best straight line corrects by nothing at
    # all and leaves 1.07 s standing in the middle.
    song_mp3_anchors: dict = field(default_factory=dict)
    # {song key: [[song ms, extra ms], ...]} -- what the player corrected BY
    # EAR, as a second layer on top of the measured anchors above. Not points
    # in the same list: dropped in there, one correction only removes the
    # measured points it CONTRADICTS, and a measured point five seconds away
    # differing by 350 ms implies 7 %, under the clamp -- so it survives and
    # pulls the correction back to the map's value within five seconds. See
    # `SyncMap.correction_at`. Dropped when the map is measured again, the
    # same rule the nudge follows: a correction for a bias in the OLD map
    # cannot be assumed to hold for a new one.
    song_mp3_corrections: dict = field(default_factory=dict)
    # {song key: True} when this song's anchors were MADE -- read off
    # Songsterr's per-bar map -- rather than FOUND by listening. The only
    # thing it decides is how far one segment of the map may bend: a
    # searched map can match the wrong chorus and a step in it is a fault,
    # a made one is a timestamp per bar and a step in it is music. See
    # `syncmap.MADE_MIN_RATE`. Written by the same setter as the anchors,
    # so the two can never describe different measurements.
    song_mp3_made: dict = field(default_factory=dict)
    # {song key: "listen" | "songsterr" | "downbeats"} -- WHICH measurement
    # produced this song's anchors. `song_mp3_made` says how far a segment
    # may bend and both per-bar maps answer it the same way; this says which
    # of the two it was, and they are not interchangeable: measured against
    # Songsterr's own 149-point map, the tracked downbeats land 12.5 ms away
    # and Songsterr's own points 80 to 92. Two logs reading `made` can
    # therefore be seven times apart and nothing else could say which.
    song_mp3_from: dict = field(default_factory=dict)
    # Semitones this song is PLAYED away from how it is written, per song.
    # A tab in Drop C played on a Drop D guitar is +2: the same fret numbers,
    # a tone higher. The frets never move, so the picture is untouched -- what
    # moves is the pitch the app expects to hear and the pitch of the
    # recording. Bounded to the tunings that are actually reachable this way.
    song_transpose: dict = field(default_factory=dict)
    # Two tracks of one file played as one part, per song: a list of track
    # indices, most important first. A lead guitar that sits out the verses
    # is a track with holes in it; the rhythm guitar fills them, bar by bar.
    # See `tabs/merge.py` for why the unit is a bar and not a note.
    song_track_merges: dict = field(default_factory=dict)
    # Whether this song still counts as NEW, where the player has said so by
    # hand. An entry is an OVERRIDE, not a record: a song with no entry is
    # new exactly while it has never been played. See `is_new`.
    song_new: dict = field(default_factory=dict)
    # Songs the player has asked for the easier reading of: the same tab with
    # its octave doublings left out. See `tabs/simplify.py` for what that
    # costs and what it deliberately does not touch.
    song_simplify: dict = field(default_factory=dict)
    wait_mode: bool = False
    sort_mode: str = "name_asc"
    # Song keys the player has starred. A list rather than a set because it
    # has to survive a trip through JSON, and in the order they were added --
    # which is a small record of what was being worked on when.
    favourites: list = field(default_factory=list)
    calibration: dict = field(default_factory=dict)

    # Store default for HUD comparison (not serialized)
    _default_chord_partial_credit: bool = field(default=True, repr=False)

    def is_favourite(self, song_key: str) -> bool:
        return song_key in (self.favourites or [])

    def forget_song(self, song_key: str) -> list[str]:
        """Drop every setting held against one song. Returns what it dropped.

        **Found rather than listed.** Every per-song setting in this class is
        a dict named `song_something` -- speed, recording, offset, rate,
        Songsterr id, sync source, anchors, transpose, backing offset, track
        merge. A hand-written list here would be correct on the day it was
        written and quietly wrong the first time another was added, leaving a deleted song's settings to land on the next song
        that happens to take its name. So the fields are walked.

        The practice history is NOT touched. It lives in its own files
        (`progress.py`, `practice_log.py`) and it is a record of what the
        player DID, which deleting a file does not undo.
        """
        dropped: list[str] = []
        if not song_key:
            return dropped
        for entry in fields(self):
            if not entry.name.startswith("song_"):
                continue
            held = getattr(self, entry.name, None)
            if isinstance(held, dict) and song_key in held:
                held.pop(song_key, None)
                dropped.append(entry.name)
        if song_key in (self.favourites or []):
            self.favourites.remove(song_key)
            dropped.append("favourites")
        return dropped

    def rename_song(self, old_key: str, new_key: str) -> list[str]:
        """Carry every per-song setting to a new name. Returns what moved.

        The mirror of `forget_song`, and found the same way rather than
        listed, for the same reason: a tenth per-song dict added later must
        not be the one setting a rename silently loses.

        An existing entry under the NEW name is overwritten -- the caller has
        already established that the new name's files are free, so anything
        left under it belongs to a song that is gone.
        """
        moved: list[str] = []
        if not old_key or not new_key or old_key == new_key:
            return moved
        for entry in fields(self):
            if not entry.name.startswith("song_"):
                continue
            held = getattr(self, entry.name, None)
            if isinstance(held, dict) and old_key in held:
                held[new_key] = held.pop(old_key)
                moved.append(entry.name)
        if old_key in (self.favourites or []):
            self.favourites[self.favourites.index(old_key)] = new_key
            moved.append("favourites")
        return moved

    def is_new(self, song_key: str, played: bool) -> bool:
        """Is this song still one the player has not started?

        *"Alle Songs, die ich noch nie gespielt habe, sollen ein Neu haben.
        Es geht nur weg, wenn ich es von Hand entferne."*

        Both halves of that, and they pull against each other: it has to be
        true of every never-played song WITHOUT anyone having marked them,
        and it must survive the song being played. So an entry here is an
        OVERRIDE and its absence is a question -- new exactly while nothing
        has been played. A song is pinned (`pin_new`) the moment it is
        opened, which is before it can gain an attempt, so playing it never
        takes the mark away.

        `played` is asked of the caller rather than looked up: the practice
        record lives in `progress.py` and this module knows nothing about
        it, which is what keeps the settings readable without it.
        """
        stored = self.song_new.get(song_key)
        if stored is not None:
            return bool(stored)
        return not played

    def set_new(self, song_key: str, new: bool) -> None:
        """Mark this song new, or take the mark off. By hand only.

        Stored either way and unconditionally, including a value that
        agrees with what would have been derived: an entry that was left
        out because it agreed today is an entry that silently stops
        agreeing the first time the song is played, which is the one thing
        this must not do.
        """
        if not song_key:
            return
        self.song_new[song_key] = bool(new)

    def pin_new(self, song_key: str, played: bool) -> bool:
        """Freeze a new song's mark before it can be played. True if it wrote.

        Only ever writes True, and only for a song that IS new and has no
        entry. "Not new" needs no pin: a song that has been played can never
        become unplayed, so the derivation will go on answering the same
        thing for ever -- and writing it would put an entry beside every
        song in the folder to say what was already known.
        """
        if not song_key or song_key in self.song_new:
            return False
        if played:
            return False
        self.song_new[song_key] = True
        return True

    def simplify_for(self, song_key: str) -> bool:
        """Is this song being played in its easier reading?"""
        return bool(self.song_simplify.get(song_key)) if song_key else False

    def set_simplify_for(self, song_key: str, simple: bool) -> None:
        """Ask for the easier reading, or go back to what was written.

        The full song is the default and is never written down: an entry
        saying "as written" says nothing, and would travel to the other
        laptop to say it again.
        """
        if not song_key:
            return
        if simple:
            self.song_simplify[song_key] = True
        else:
            self.song_simplify.pop(song_key, None)

    def track_merge_for(self, song_key: str) -> list:
        """The tracks this song is played as, most important first.

        Empty means the ordinary single-track song, which is nearly every
        song -- so a merge is never written for one (an entry saying "no
        merge" is a setting that would then travel to the other machine and
        say nothing).
        """
        if not song_key:
            return []
        stored = self.song_track_merges.get(song_key) or []
        try:
            return [int(i) for i in stored]
        except (TypeError, ValueError):
            return []

    def set_track_merge_for(self, song_key: str, tracks) -> None:
        """Remember a merge, or forget it when fewer than two tracks are given."""
        if not song_key:
            return
        chosen = [int(i) for i in (tracks or [])]
        if len(chosen) < 2:
            self.song_track_merges.pop(song_key, None)
        else:
            self.song_track_merges[song_key] = chosen

    def set_favourite(self, song_key: str, favourite: bool) -> None:
        """Star a song, or take the star off. Idempotent either way."""
        if not song_key:
            return
        if self.favourites is None:
            self.favourites = []
        if favourite and song_key not in self.favourites:
            self.favourites.append(song_key)
        elif not favourite and song_key in self.favourites:
            self.favourites.remove(song_key)

    def tempo_factor_for(self, song_key: str) -> float:
        """The speed this song was last practised at, or full speed."""
        try:
            value = float(self.song_tempo_factors[song_key])
        except (KeyError, TypeError, ValueError):
            return 1.0
        return value if 0.5 <= value <= 1.0 else 1.0

    def set_tempo_factor_for(self, song_key: str, factor: float) -> None:
        """Remember the speed for this song. Full speed is not remembered.

        Storing 1.0 would fill the file with entries that say nothing, and
        full speed is what a song opens at anyway.
        """
        if not song_key:
            return
        if factor >= 1.0:
            self.song_tempo_factors.pop(song_key, None)
        else:
            self.song_tempo_factors[song_key] = float(factor)

    def backing_offset_for(self, song_key: str) -> float:
        """This song's backing offset, or the global one if it has none."""
        if song_key and song_key in self.song_backing_offsets:
            return float(self.song_backing_offsets[song_key])
        return float(self.backing_offset_ms)

    def set_backing_offset_for(self, song_key: str, offset_ms: float) -> None:
        """Remember an offset for one song; without a key set the global one."""
        if song_key:
            self.song_backing_offsets[song_key] = float(offset_ms)
        else:
            self.backing_offset_ms = float(offset_ms)

    def songs_path(self) -> Path:
        """A songs folder that exists and can be written to. Never raises.

        `songs_dir` is a RELATIVE path by default, so it resolves against
        wherever the app was started from -- and a portable .exe is started
        from wherever it was downloaded to. On the player's machine that was
        `C:\\Users\\Admin\\Downloads`, which Windows reported as not
        found; `mkdir(parents=True)` then walked up and tried to create
        `C:\\Users\\Admin`, which is denied, and the app died before it
        drew a single frame:

            PermissionError: [WinError 5] Zugriff verweigert: 'C:\\Users\\Admin'

        So the folder is resolved HERE, once, and a folder that cannot be
        made falls back beside the settings file -- the one directory this
        app already knows it can write to, because it has been writing
        settings.json there all along.
        """
        wanted = Path(self.songs_dir).expanduser()
        for candidate in (wanted, CONFIG_DIR / "songs"):
            try:
                candidate.mkdir(parents=True, exist_ok=True)
                return candidate
            except OSError:
                continue
        # Neither could be made. Hand back the one that was asked for and let
        # the caller report an empty list -- a screen saying "no songs here"
        # is a screen; a traceback is not.
        return wanted

    def mp3_path_for(self, song_key: str) -> str:
        """The recording chosen for this song, or "" if there is none.

        The stored value is the absolute path the file chooser returned, so
        settings carried to a SECOND MACHINE point at a folder that is not
        there -- and the app then reports the recording as moved, with the
        sync points sitting uselessly beside it. `merge_stats.py` exists to
        carry exactly those points across, and this is what makes them
        arrive usable.

        So a stored path that no longer exists falls back to a file of the
        same NAME in the songs folder. Same name, same recording: that is
        the rule the anchors already follow -- re-picking a file after
        moving it keeps the work, because it is not a different recording --
        and it is why nothing here drops the sync points.

        Nothing is written back. Each machine keeps the path it was given,
        which is what lets the merge stay one-way and idempotent.
        """
        if not song_key:
            return ""
        stored = str(self.song_mp3_paths.get(song_key, "") or "")
        if not stored:
            return ""
        if Path(stored).exists():
            return stored
        # The file NAME, whichever machine wrote the path. A backslash is not
        # a separator on POSIX, so `Path(r"C:\\x\\take.mp3").name` is the whole
        # string there -- and the settings file travels between machines,
        # which is the entire point of looking a name up at all.
        name = stored.replace("\\", "/").rsplit("/", 1)[-1]
        beside = Path(self.songs_dir) / name
        return str(beside) if name and beside.exists() else stored

    #: What Ctrl+S does, in the order the settings screen walks them.
    #: "downbeats" is deliberately NOT part of "auto": it is 40-75 s of
    #: tracking plus a one-off 3.2 MB download of non-commercial weights, and
    #: "auto" runs by itself when a song opens.
    SYNC_SOURCES = ("auto", "listen", "songsterr", "downbeats", "hand")

    def sync_source_for(self, song_key: str) -> str:
        """Which measurement this song's sync comes from."""
        chosen = self.song_sync_source.get(song_key, "auto")
        return chosen if chosen in self.SYNC_SOURCES else "auto"

    def set_sync_source_for(self, song_key: str, source: str) -> None:
        if not song_key or source not in self.SYNC_SOURCES:
            return
        if source == "auto":
            self.song_sync_source.pop(song_key, None)
        else:
            self.song_sync_source[song_key] = source

    def songsterr_for(self, song_key: str) -> int:
        """This song's Songsterr id, or 0 if none was ever pasted."""
        try:
            return int(self.song_songsterr.get(song_key, 0) or 0)
        except (TypeError, ValueError):
            return 0

    def set_songsterr_for(self, song_key: str, song_id: int) -> None:
        """Remember (or, with 0, forget) where this tab came from."""
        if not song_key:
            return
        if song_id:
            self.song_songsterr[song_key] = int(song_id)
        else:
            self.song_songsterr.pop(song_key, None)

    def set_mp3_path_for(self, song_key: str, path: str) -> None:
        """Remember (or, with an empty path, forget) this song's recording."""
        if not song_key:
            return
        if path:
            self.song_mp3_paths[song_key] = str(path)
        else:
            self.song_mp3_paths.pop(song_key, None)

    def mp3_offset_for(self, song_key: str) -> float:
        """This song's recording offset. No global fallback on purpose --
        encoder padding belongs to the file, not to the setup."""
        if not song_key:
            return 0.0
        return float(self.song_mp3_offsets.get(song_key, 0.0))

    def set_mp3_offset_for(self, song_key: str, offset_ms: float) -> None:
        if song_key:
            self.song_mp3_offsets[song_key] = float(offset_ms)

    def mp3_anchors_for(self, song_key: str) -> list[tuple[float, float]]:
        """This song's sync points, sorted, as (song ms, offset ms)."""
        if not song_key:
            return []
        raw = self.song_mp3_anchors.get(song_key) or []
        points = []
        for entry in raw:
            try:
                points.append((float(entry[0]), float(entry[1])))
            except (TypeError, ValueError, IndexError):
                continue
        return sorted(points)

    def mp3_map_is_made(self, song_key: str) -> bool:
        """Whether this song's anchors came from a per-bar map."""
        return bool(song_key) and bool(self.song_mp3_made.get(song_key))

    def mp3_map_from(self, song_key: str) -> str:
        """Which measurement produced this song's anchors, or "" if unknown.

        Empty for every map stored before this was written down, which is
        most of them -- so a reader has to say "unknown" rather than guess
        from `made`, since both per-bar maps set that.
        """
        return str(self.song_mp3_from.get(song_key, "") or "")

    def set_mp3_anchors_for(self, song_key: str,
                            points: list[tuple[float, float]],
                            made: bool = False,
                            source: str = "") -> None:
        """Store them, or forget the song when there are none left.

        `made` travels with the points through this one setter rather than
        beside them, because where a map came from is a property OF that
        map: set apart, a re-measurement that fell back to the listening
        would leave the old answer standing and bend the new map three
        times as far as it should. Any correction set by ear goes with
        them too: see below.
        """
        if not song_key:
            return
        if points:
            self.song_mp3_anchors[song_key] = [
                [float(a), float(b)] for a, b in sorted(points)]
        else:
            self.song_mp3_anchors.pop(song_key, None)
        if points and made:
            self.song_mp3_made[song_key] = True
        else:
            self.song_mp3_made.pop(song_key, None)
        # Through the same setter and for the same reason: which measurement
        # a map came from is a property OF that map, and set apart it would
        # outlive the points it describes.
        if points and source:
            self.song_mp3_from[song_key] = str(source)
        else:
            self.song_mp3_from.pop(song_key, None)
        # A correction describes a residual of the map that was there when
        # it was set, so a NEW map invalidates it -- the same argument the
        # nudge already loses on this path, and for the same reason: the
        # new measurement may not carry the same bias, and carrying one over
        # assumes an answer nobody has. Dropping it HERE rather than at each
        # caller is what makes `Ctrl+S`, `Ctrl+Shift+S` and picking another
        # recording do it for free: all three go through this setter.
        self.song_mp3_corrections.pop(song_key, None)

    def mp3_corrections_for(self, song_key: str
                            ) -> list[tuple[float, float]]:
        """What the player corrected by ear, as (song ms, extra ms).

        Its own dict rather than a third element on each anchor, because the
        anchor format is read by `SyncMap`, the sidecar, the merge and a
        settings file written months ago, and a pair is what all of them
        expect.
        """
        if not song_key:
            return []
        out = []
        for entry in self.song_mp3_corrections.get(song_key) or []:
            try:
                out.append((float(entry[0]), float(entry[1])))
            except (TypeError, ValueError, IndexError):
                continue
        return sorted(out)

    def set_mp3_corrections_for(self, song_key: str,
                                points: list[tuple[float, float]]) -> None:
        if not song_key:
            return
        if points:
            self.song_mp3_corrections[song_key] = [
                [float(a), float(b)] for a, b in sorted(points)]
        else:
            self.song_mp3_corrections.pop(song_key, None)

    def transpose_for(self, song_key: str) -> int:
        """How far this song is played from how it is written, in semitones."""
        if not song_key:
            return 0
        try:
            value = int(self.song_transpose.get(song_key, 0))
        except (TypeError, ValueError):
            return 0
        return value if -MAX_TRANSPOSE <= value <= MAX_TRANSPOSE else 0

    def set_transpose_for(self, song_key: str, semitones: int) -> None:
        """Store it, or forget it when the song is played as written."""
        if not song_key:
            return
        semitones = max(-MAX_TRANSPOSE, min(MAX_TRANSPOSE, int(semitones)))
        if semitones == 0:
            self.song_transpose.pop(song_key, None)
        else:
            self.song_transpose[song_key] = semitones

    def mp3_rate_for(self, song_key: str) -> float:
        """This song's recording speed against the tab; 1.0 is untouched."""
        if not song_key:
            return 1.0
        try:
            rate = float(self.song_mp3_rates.get(song_key, 1.0))
        except (TypeError, ValueError):
            return 1.0
        return rate if MIN_MP3_RATE <= rate <= MAX_MP3_RATE else 1.0

    def set_mp3_rate_for(self, song_key: str, rate: float) -> None:
        """Store it, or forget it when it says nothing (1.0 is no setting)."""
        if not song_key:
            return
        rate = max(MIN_MP3_RATE, min(MAX_MP3_RATE, float(rate)))
        if abs(rate - 1.0) < 1e-6:
            self.song_mp3_rates.pop(song_key, None)
        else:
            self.song_mp3_rates[song_key] = rate

    def get_string_calibration(self, string: int) -> StringCalibration | None:
        """Return calibration for a string (1-6), or None if not calibrated."""
        strings = self.calibration.get("strings", {})
        data = strings.get(str(string))
        if data is None:
            return None
        return StringCalibration(**data)

    def set_string_calibration(self, string: int, cal: StringCalibration) -> None:
        """Store calibration for a string (1-6)."""
        if "strings" not in self.calibration:
            self.calibration["strings"] = {}
        self.calibration["strings"][str(string)] = asdict(cal)

    def is_calibrated(self) -> bool:
        """True if at least one string has been calibrated."""
        strings = self.calibration.get("strings", {})
        return len(strings) > 0

    def save(self):
        """Save settings to JSON file."""
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        data = asdict(self)
        data.pop("_default_chord_partial_credit", None)
        data.get("display", {}).pop("vsync_outcome", None)
        with open(CONFIG_FILE, "w") as f:
            json.dump(data, f, indent=2)

    @classmethod
    def load(cls) -> "Config":
        """Load settings from JSON file. Returns defaults if file doesn't exist."""
        if not CONFIG_FILE.exists():
            return cls()
        try:
            with open(CONFIG_FILE) as f:
                data = json.load(f)
            data.pop("_default_chord_partial_credit", None)
            audio_data = data.pop("audio", {})
            display_data = data.pop("display", {})
            # An older settings.json may carry it from before it was
            # runtime-only; it is never read from a file.
            display_data.pop("vsync_outcome", None)
            # Migration: 2048 was the old default and there is no UI to set
            # buf_size, so any stored 2048 came from the old default
            if audio_data.get("buf_size") == 2048:
                audio_data["buf_size"] = 4096
            # Migration: same for the old 100 ms timing window default
            if data.get("timing_window_ms") == 100.0:
                data["timing_window_ms"] = 150.0
            # Migration: 0.3 was the old onset threshold and there is no UI
            # to set it, so any stored 0.3 came from that default. It loses
            # most of the picks in an arpeggio -- see AudioConfig.
            if audio_data.get("onset_threshold") == 0.3:
                audio_data["onset_threshold"] = 0.05
            # Repair, once: a song nobody had decided about had its sync
            # source REWRITTEN to "songsterr" the first time it was opened,
            # so most stored values are the app's choice and not the
            # player's -- and "songsterr" never falls back, by design. On
            # Eva Under Fire the bar map agrees with 2 of 24 windows and the
            # listening with 23, so that song stored nothing at all and the
            # measurement that reads it was never asked.
            #
            # Safe because "auto" now tries the SAME map first: the only
            # thing this gives back is the fallback. The flag makes it
            # happen exactly once, so a deliberate Songsterr-only from
            # Alt+S stays.
            if not data.get("sync_source_repaired"):
                sources = data.get("song_sync_source")
                if isinstance(sources, dict):
                    data["song_sync_source"] = {
                        k: v for k, v in sources.items() if v != "songsterr"}
            data["sync_source_repaired"] = True
            # Repair: auto-sync used to be unbounded and could measure against
            # the wrong note in a repeating riff, walking the offset out to
            # values no real latency can explain. Anything past a plausible
            # range is a runaway, not a measurement — start over from zero.
            offset = data.get("audio_latency_offset_ms")
            if offset is not None and abs(offset) > MAX_LATENCY_OFFSET_MS:
                data["audio_latency_offset_ms"] = 0.0
            # Repair: same story for the noise gate, which had no bound on
            # the keys that move it and a ceiling 30 dB inside the range
            # where it deletes the quiet half of a song. See MAX_GATE_DB.
            gate = audio_data.get("noise_gate_db")
            if gate is not None:
                audio_data["noise_gate_db"] = max(MIN_GATE_DB,
                                                  min(MAX_GATE_DB, gate))
            # Repair, once: X and C used to write `auto_gate = False` into
            # this file, so one press turned the automatic off across every
            # song from then on with nothing but "(X/C)" in the HUD to say
            # so. The player's own file had it off for weeks and his gate
            # ended up 15 dB above where the room puts it, discarding 24 % of
            # the audio. A stored False can therefore not say whether anybody
            # chose it -- the same argument as the stored gate above the
            # ceiling, which was also only reachable through a bug. The flag
            # makes it happen exactly once, so a deliberate off from the
            # settings screen stays off.
            if (audio_data.get("auto_gate") is False
                    and not audio_data.get("auto_gate_repaired")):
                audio_data["auto_gate"] = True
            audio_data["auto_gate_repaired"] = True
            # The fret filter never survives a restart. It removes notes from
            # the song silently -- not drawn, not scored, not even counted as
            # missed -- so a limit left on from a previous session shows a
            # plausible-looking accuracy for a fraction of the music. It cost
            # a whole diagnostic run that way: a limit of 7 quietly deleted a
            # sixth of the test file and nothing on screen said the score was
            # measuring a filter. It stays a per-session choice (F), which is
            # the granularity a practice aid actually needs.
            data.pop("max_fret", None)
            # Palm-mute leniency was built, measured and removed the same
            # week: a single chug arrives with no pitch 3 % of the time, and
            # as often when the fret is wrong as when it is right. The
            # setting outlived it in anyone's saved file, and an unknown key
            # here would throw the whole config away.
            data.pop("palm_mute_credit", None)
            # Migration: the chord view was a bool while the blocks were
            # always drawn, so True meant "the cards as well" and False
            # meant the blocks alone -- the MIDDLE rung of the ladder it is
            # now, never the bottom one.
            # A value this build does not know -- an engine that was
            # removed, or a settings file hand-edited -- is the default
            # rather than a crash on the first tempo key.
            from pickhero.audio.timestretch import ENGINES
            if data.get("stretch_engine") not in ENGINES:
                data.pop("stretch_engine", None)
            if isinstance(data.get("chord_view"), bool):
                data["chord_view"] = 2 if data["chord_view"] else 1
            return cls(
                audio=AudioConfig(**audio_data),
                display=DisplayConfig(**display_data),
                **data,
            )
        except (json.JSONDecodeError, TypeError, KeyError):
            return cls()
