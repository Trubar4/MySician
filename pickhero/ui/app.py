"""PickHero application — PyGame game loop and state machine.

Two states: MENU (song selection) and PLAYING (scrolling display).
"""

from __future__ import annotations

import time
from pathlib import Path

import pygame

from pickhero import dashboard
from pickhero.audio import output as audio_output
from pickhero.audio.input import validate_device_index
from pickhero.config import Config
from pickhero.progress import ProgressTracker
from pickhero.tabs.loader import extract_backing_track, load_gp_file
from pickhero.ui.keys import ctrl_held
from pickhero.ui import clickable
from pickhero.ui.colors import set_theme
from pickhero.ui.calibration_menu import CalibrationMenuScreen
from pickhero.ui.latency_menu import LatencyMenuScreen
from pickhero.ui.scrolling import shift_held
from pickhero.ui.tuner_menu import TunerMenuScreen
from pickhero.ui.device_menu import DeviceMenuScreen
from pickhero.ui.download_menu import DownloadMenuScreen
from pickhero.ui.menu import MenuScreen
from pickhero.ui.settings_menu import SettingsMenuScreen
from pickhero.ui import scrolling
from pickhero.ui.scrolling import PlayingScreen


# Keys that must never fire twice from one hold. See _process_events: the
# global repeat is 300 ms then every 40 ms, and both of these cross screens
# that do different things with them.
#: Keys that may never arrive twice from ONE physical press. Two different
#: reasons, and the second one cost the player his songs.
#:
#: The toggles (escape, space) were here first: a repeat undoes what the
#: press just did, so an even number of them looks like a dead key.
#:
#: DELETE is not a toggle. It ARMS on the first press and DELETES on the
#: second, so a repeat is not an undo -- it is the confirmation, answered by
#: the key that asked the question. `set_repeat(300, 40)` makes that 25 a
#: second: measured on the real song list, **holding DEL for two seconds
#: removed five songs and all fifteen of their files**, tab, recording and
#: bar map alike. With the tuning filter on it walks the filtered list, which
#: is exactly what the player reported -- *"alle Songs mit Drop D Stimmung
#: sind weg... Alles weg MP3, GP, Map"*.
#: The keys a HELD press may fire more than once. Everything else is one
#: press, one action.
#:
#: This was the other way round -- a NEVER_REPEAT list of the keys caught
#: misbehaving -- and it grew four times: escape (left the song AND closed
#: the app), space (counted in and stopped again), DELETE (emptied a folder
#: of songs), and then Ctrl+V, which pasted a Songsterr link three times
#: into the search box on one 400 ms press.
#:
#: **The two failure modes are not equal, and that is the whole argument for
#: inverting it.** Forgetting a key on an opt-OUT list means a destroyed
#: song, a duplicated paste, a toggle that undoes itself. Forgetting one on
#: this list means a key that has to be pressed twice instead of held, which
#: nobody will ever report. So the list that may be wrong is the harmless
#: one.
#:
#: What is here is what a hand really holds down: moving a cursor or a
#: playhead, eating characters, and the three stepping pairs -- and those
#: are gated a second time at 150 ms by `_step_key_ready`, because 25 steps
#: a second walked the practice speed from 100 % to 50 % on one tap.
MAY_REPEAT = frozenset({
    pygame.K_LEFT, pygame.K_RIGHT, pygame.K_UP, pygame.K_DOWN,
    pygame.K_BACKSPACE,
    pygame.K_PAGEUP, pygame.K_PAGEDOWN,
    pygame.K_PLUS, pygame.K_MINUS, pygame.K_EQUALS,
    pygame.K_KP_PLUS, pygame.K_KP_MINUS,
})


class App:
    """Main application with game loop."""

    def __init__(self, config: Config | None = None):
        self._config = config or Config.load()
        self._progress = ProgressTracker()
        self._running = False
        self._state = "menu"
        # What the window was last OPENED with, and whether the driver said
        # no. Kept as the request rather than the result, so a refusal does
        # not have the loop trying again sixty times a second.
        self._vsync_asked = False
        self._vsync_refused = False
        self._surface: pygame.Surface | None = None
        # When the next picture is due, on the monotonic clock. See
        # _wait_for_next_frame.
        self._next_frame_at: float | None = None
        self._load_error: str | None = None
        self._current_song_path: Path | None = None
        self._current_track_index: int | None = None
        # The tracks this song is being played as, most important first.
        self._current_merge: list = []
        self._merge_note: str | None = None
        #: (notes an easier reading would drop, notes written) for this song.
        self._simplify_drops: tuple[int, int] = (0, 0)
        # The last file's track list. See _tracks_of.
        self._tracks_cache_key: str | None = None
        self._tracks_cache: list[dict] = []
        # Which of its tracks are an exact copy of an earlier one, and of
        # which. See _duplicates_of -- it costs a note extraction per track,
        # so it is asked once per file.
        self._dupes_cache_key: str | None = None
        self._dupes_cache: dict[int, int] = {}
        self._menu: MenuScreen | None = None
        self._playing_screen: PlayingScreen | None = None
        self._device_menu: DeviceMenuScreen | None = None
        self._download_menu: DownloadMenuScreen | None = None
        self._calibration_menu: CalibrationMenuScreen | None = None
        self._latency_menu: LatencyMenuScreen | None = None
        self._tuner_menu: TunerMenuScreen | None = None
        self._settings_menu: SettingsMenuScreen | None = None
        # Where ESC goes from the device and calibration screens. They are
        # reachable from the song list AND from the settings screen, and
        # dropping the player somewhere they did not come from is how a menu
        # starts to feel like a maze.
        self._return_to = "menu"
        # Which no-repeat keys are physically down. See _process_events.
        self._held: set[int] = set()
        # And whether the NEXT escape on the song list closes the app. One
        # keystroke away from gone is too close for a key that is also the
        # way out of every other screen.
        self._quit_armed = False

    def run(self) -> None:
        """Initialize PyGame, run main loop, clean up."""
        # Apply saved theme
        set_theme(self._config.theme)

        # Validate saved audio device — fall back to default if unavailable
        if not validate_device_index(self._config.audio.device_index):
            print(
                f"Saved audio device #{self._config.audio.device_index} not available, "
                "falling back to system default."
            )
            self._config.audio.device_index = None
            self._config.save()

        # The stored output device, before anything opens the mixer. There is
        # no validating it first: SDL cannot be asked without a video system
        # up, and a name it does not know raises on init -- which ensure_mixer
        # answers by falling back to the system default and SAYING so, in
        # describe() and on the settings row. Silence is the one outcome this
        # must not produce.
        audio_output.set_output_device(self._config.audio.output_device)
        # **And the mixer is opened HERE, before `pygame.init()`.** That call
        # initialises every pygame module, the mixer among them, with
        # pygame's own defaults -- the system default device and a 512-frame
        # buffer -- and `ensure_mixer` then returns early for the rest of
        # the session because the mixer is already open. So until this line
        # the stored output name did nothing at all ("vor dem Sh+A kommt
        # nichts": Shift+A reopens, which is the only thing that ever
        # applied it), and the 2048 frames `output.py` exists to ask for
        # were never in force on any run. A starved output is what this
        # project went looking for a buffer for in the first place.
        #
        # A mixer that is already up is left alone by pygame.init(), so one
        # call here is one device open, on the right device, with our
        # buffer. It must never be why the app fails to start: a machine
        # with no output at all still has the picture, the input and the
        # scoring, which is why ensure_mixer answers False rather than
        # raising.
        audio_output.ensure_mixer()

        pygame.init()
        # Fonts and the surfaces drawn with them belong to this
        # session; one kept from a previous pygame.quit() would crash.
        scrolling.clear_font_cache()
        pygame.key.set_repeat(300, 40)  # 300ms delay, then repeat every 40ms
        pygame.display.set_caption("PickHero")

        surface = self._apply_display_mode()
        clock = pygame.time.Clock()

        songs_dir = self._config.songs_path()
        self._menu = MenuScreen(songs_dir, config=self._config,
                                progress=self._progress)
        self._state = "menu"
        self._running = True

        while self._running:
            # The window is reopened only when the ANSWER changes, not every
            # frame: set_mode tears the surface down and builds it again, and
            # doing that sixty times a second is a different bug.
            if self._config.display.vsync != self._vsync_asked:
                surface = self._apply_display_mode()
                # Asked for and not given is a thing the player has to hear.
                # Silence here reads as "it worked", and the next run log
                # would then be compared against a mode that never happened.
                if self._vsync_refused and self._playing_screen is not None:
                    self._playing_screen._say(
                        "Vsync: the graphics driver refused it — the "
                        "software timer is still setting the pace")
            frame_started = time.perf_counter()
            self._process_events(surface)
            surface = self._surface
            self._update()
            self._render(surface)
            pygame.display.flip()
            shown = time.perf_counter()
            # How long the work took, BEFORE the wait that pads it out to
            # 60 Hz. clock.get_fps() would report the padded rate and read a
            # healthy 60 right up to the moment the machine can no longer
            # keep up -- which is the one thing it is being asked about.
            if self._playing_screen is not None:
                self._playing_screen.record_frame_ms(
                    (shown - frame_started) * 1000.0)
                # And the moment the picture went out, which answers the
                # OTHER question: not whether the machine keeps up but
                # whether the pictures arrive evenly. Taken after the flip
                # and before the pad, so the gap it yields spans one whole
                # frame including the wait.
                self._playing_screen.record_frame_shown(shown)
            self._wait_for_next_frame(clock)

        # Closing the window ends a session as surely as pressing ESC does.
        if self._playing_screen is not None:
            self._playing_screen.close_session()
        self._write_dashboard()
        pygame.quit()

    @staticmethod
    def _write_dashboard() -> None:
        """Refresh the practice dashboard on the way out.

        On the way OUT rather than on the way in, and after `close_session`
        rather than before it: the sitting that just ended is written by that
        call, so a page built at startup is always one session stale -- it
        would never show the practising that had just been done, which is the
        practising anyone opens it to look at. Leaving a song reaches this
        too, so the page is current within a sitting and not only after one.

        Measured on generated logs: 1.5 ms at 100 sittings, 38 ms at 5000,
        224 ms at 20000 -- and all of it after the last frame, where there is
        nothing left to stutter.

        Nothing here may take the app down. A dashboard that fails to write is
        a page that is a day old; an exception on the way out is a crash on
        exit, which looks like data loss and is what the player would report.
        """
        try:
            dashboard.write()
        except Exception as exc:                    # noqa: BLE001
            print(f"Dashboard konnte nicht geschrieben werden: {exc}")

    # The ways of asking for vsync, in the order of what they cost. pygame
    # only offers it with SCALED, and the first shape of this asked ONCE --
    # SCALED with RESIZABLE -- took the driver's no for the whole answer and
    # reported vsync as impossible on a machine that had not been asked
    # properly. Dropping RESIZABLE costs a window that cannot be dragged
    # bigger, which is worth trying before giving up on the pacing entirely.
    #
    # Each carries the name the run log will print, because "asked" and
    # "got" turned out to be different things and a log that cannot tell
    # them apart sends the next reading to the wrong conclusion -- which is
    # exactly what happened on the first attempt.
    VSYNC_FLAGS = (
        (pygame.RESIZABLE | pygame.SCALED, "on, window resizable"),
        (pygame.SCALED, "on, window fixed size"),
    )

    # The frame this app aims for, and how much of the wait for it is spent
    # spinning rather than asleep. Two milliseconds is enough to cover what
    # a system timer gets wrong and is about a tenth of one core -- the cost
    # is the spin, so it is kept as short as it can be and still work.
    FRAME_S = 1.0 / 60.0
    SPIN_S = 0.002

    def _wait_for_next_frame(self, clock: "pygame.time.Clock") -> None:
        """Hold until the next frame is due.

        `clock.tick` asks the system to sleep for most of the wait, and
        Windows cannot sleep to the millisecond: measured on the player's
        machines the gaps between pictures run 13.8 to 19.5 ms against a
        16.7 ms frame, with 15 to 18 % of them more than a fifth away from
        the middle. A frame ready late misses its refresh and is held for
        two, which is judder and not blur.

        So the wait is taken in two parts when it is asked for: asleep until
        two milliseconds before the frame is due, then spinning. The spin is
        what costs, and it is kept to the last stretch where the sleep
        cannot be trusted.

        The due time walks forward by whole frames rather than from "now",
        so a frame that runs long is caught up rather than pushing every
        frame after it -- but a real STALL (a seek, an engraving) resets it,
        because catching up a lost half-second would run the picture flat
        out until it had.
        """
        if not self._config.display.steady_pace:
            clock.tick(60)
            return
        due, nap = self._frame_plan(time.perf_counter())
        if due is None:
            clock.tick(60)
            return
        if nap > 0:
            time.sleep(nap)
        while time.perf_counter() < due:
            pass
        self._next_frame_at = due + self.FRAME_S

    def _frame_plan(self, now: float) -> tuple[float | None, float]:
        """(the moment to wait for, how much of that to spend asleep).

        The arithmetic, kept apart from the waiting so it can be tested
        without a clock. The first version of the test replaced
        `time.perf_counter` for the whole process to get at this, which
        stopped the spin from ever finishing and hung the suite -- a real
        busy wait cannot be tested by freezing time, and it does not need
        to be: the loop is two lines and the decision is all of it.

        A due time of None means there is nothing to wait for: the first
        frame, or one arriving after a genuine stall.
        """
        due = self._next_frame_at
        if due is None or now - due > self.FRAME_S * 4:
            # A seek or an engraving loses half a second, and catching that
            # up would run the picture flat out until it had.
            self._next_frame_at = now + self.FRAME_S
            return None, 0.0
        return due, max(0.0, due - now - self.SPIN_S)

    def _apply_display_mode(
        self, size: tuple[int, int] | None = None
    ) -> pygame.Surface:
        """Open the window, with vsync when it is asked for and granted.

        One door for every mode change -- opening, resizing, and the key --
        because each of them can silently drop what the others set up.

        vsync needs SCALED in pygame: the window then has a FIXED drawing
        size and is letterboxed when it is dragged bigger, rather than the
        lanes being laid out again for the new room. That is a real cost and
        the reason this is a switch rather than the default. A driver may
        also refuse the request outright, which raises here and is caught:
        the window still has to open.
        """
        dc = self._config.display
        wanted = size or (dc.width, dc.height)
        self._vsync_asked = bool(dc.vsync)
        self._vsync_refused = False
        if self._vsync_asked:
            for flags, name in self.VSYNC_FLAGS:
                try:
                    self._surface = pygame.display.set_mode(
                        wanted, flags, vsync=1)
                    dc.vsync_outcome = name
                    return self._surface
                except pygame.error:
                    continue
            # Asked for and not given, by any of the ways there are of
            # asking. Said out loud rather than left to be discovered in a
            # run log that looks unchanged.
            self._vsync_refused = True
        dc.vsync_outcome = "refused" if self._vsync_refused else "off"
        self._surface = pygame.display.set_mode(wanted, pygame.RESIZABLE)
        return self._surface

    def _process_events(self, surface: pygame.Surface) -> None:
        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                self._running = False
                return

            # ONE PRESS IS ONE KEYDOWN. `set_repeat(300, 40)` is one global
            # setting for every key, and this file has now paid for it three
            # times: a short press on PgDn walking the practice speed from
            # 100 % to 50 %, escape leaving the song AND closing the app on
            # one hold, and space starting the count-in and then stopping it
            # again -- "es zählt von 2 auf 1 und stoppt. Ich drücke nochmals
            # space und es läuft."
            #
            # Space is the worst of the three, because the repeats arrive
            # while the frame is STALLED on loading the recording and are
            # then drained together: an even number of them and the song is
            # paused with no sign of why.
            #
            # Guarded here rather than on each screen, because this is the
            # one door every screen's events come through and a screen added
            # later would otherwise have to remember. See MAY_REPEAT for why
            # the list says which keys repeat rather than which do not.
            if event.type == pygame.KEYUP:
                self._held.discard(event.key)
            if event.type == pygame.KEYDOWN and event.key not in MAY_REPEAT:
                if event.key in self._held:
                    continue                  # the same press, still down
                self._held.add(event.key)

            if event.type == pygame.VIDEORESIZE:
                # Through the one door, so a resize cannot quietly drop
                # vsync -- and so the loop gets the new surface. Assigning
                # to the local `surface` here changed nothing at all: the
                # caller went on drawing to the one it already had.
                self._apply_display_mode((event.w, event.h))

            # An underlined key word is a button. Here rather than on each
            # screen, for the reason the key repeat guard and Ctrl+C are
            # here: this is the one door every screen's events come through
            # -- and the song list's own O, S, D, G and U are answered
            # BELOW, by this method, so a screen that dispatched its own
            # clicks would have five keys that work typed and not clicked.
            if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
                hit = self._link_at(event.pos)
                if hit is not None:
                    self._press_link(*hit)
                    continue

            self._dispatch(event)

    def _dispatch(self, event: pygame.event.Event) -> None:
        """One event to whatever is on screen, real or from a click."""
        # Ctrl+C, on every screen, before anything else can claim it.
        # *"Kannst du etwas bauen, damit ich Text am Screen markieren
        # und kopieren kann, oder wenigstens ein generelles Ctrl+C?"* --
        # asked after typing a 200-character error message back to be
        # diagnosed, read off a photograph of a monitor.
        #
        # Here rather than on each screen, for the same reason the key
        # repeat guard is here: this is the one door every screen's
        # events come through, and a screen added later would otherwise
        # have to remember.
        # No text-box exception: Ctrl+C is a MODIFIED key and no box on
        # any screen wants it. Guarding it behind "is anything being
        # typed" would have switched it off on the search screen, which
        # is the exact screen it was asked for.
        if (event.type == pygame.KEYDOWN and event.key == pygame.K_c
                and ctrl_held(event)):
            self._copy_screen()
            return

        if self._state == "menu":
            self._handle_menu_event(event)
        elif self._state == "playing":
            self._handle_playing_event(event)
        elif self._state == "device":
            self._handle_device_event(event)
        elif self._state == "download":
            self._handle_download_event(event)
        elif self._state == "calibration":
            self._handle_calibration_event(event)
        elif self._state == "latency":
            self._handle_latency_event(event)
        elif self._state == "tuner":
            self._handle_tuner_event(event)
        elif self._state == "settings":
            self._handle_settings_event(event)

    def _link_at(self, pos):
        """The underlined key word under `pos` on whatever is on screen."""
        links = getattr(self._current_screen(), "links", None)
        return links.at(pos) if links is not None else None

    def _press_link(self, key: int, mod: int) -> None:
        """A clicked key word: pressed, and then let go.

        The key-up matters as much as the key-down. `Shift+S` and `DEL` both
        wait for a finger to come off before a second press may mean
        something else -- one held DEL has already taken a folder of songs --
        and a click that never let go would arm them for ever.
        """
        screen = self._current_screen()
        # The screen never sees this click, so it cannot let go of its own
        # text box the way it does for any other click outside it -- and a
        # letter landing in the search box instead of on the key is exactly
        # the fault `is_typing` was written for.
        stop = getattr(screen, "stop_typing", None)
        if callable(stop) and not stop():
            # A text editor still owns the keys -- the rename box does, and
            # a click reaching past it would lose a half-typed name.
            return
        self._dispatch(clickable.press(key, mod))
        self._dispatch(clickable.release(key))

    def _current_screen(self):
        """Whatever is being drawn right now, or None."""
        return {
            "menu": self._menu,
            "playing": self._playing_screen,
            "device": self._device_menu,
            "download": self._download_menu,
            "calibration": self._calibration_menu,
            "latency": self._latency_menu,
            "tuner": self._tuner_menu,
            "settings": self._settings_menu,
        }.get(self._state)

    def _copy_screen(self) -> None:
        """Put the current screen's text on the clipboard.

        Selecting with the mouse would mean laying out every string as
        characters with hit boxes, in a window whose whole job is drawing
        music. The whole screen costs one key and answers the same need.

        A screen with nothing to say says so, rather than copying an empty
        string and looking like a key that does nothing.
        """
        from pickhero.ui.clipboard import put_clipboard
        screen = self._current_screen()
        getter = getattr(screen, "copy_text", None)
        text = getter() if callable(getter) else ""
        say = getattr(screen, "say", None)
        if not text:
            if callable(say):
                say("Nothing on this screen to copy")
            return
        lines = text.count("\n") + 1
        plural = "s" if lines != 1 else ""
        if put_clipboard(text):
            said = f"Copied {lines} line{plural} to the clipboard"
        else:
            # Named, not "could not reach it". The player reported the
            # clipboard going dead after the first copy and the app had one
            # sentence for every way that can happen.
            from pickhero.ui import clipboard
            said = f"Could not copy — {clipboard.last_error or 'no reason given'}"
        if callable(say):
            say(said)

    def _handle_menu_event(self, event: pygame.event.Event) -> None:
        # Shift+U reaches the tuner even with the search box open, and it has
        # to be tested BEFORE the guard below: while searching, every letter
        # belongs to the search, so a plain U types a "u" and the shifted one
        # would type a "U". Tuning up in the middle of hunting for a song is
        # exactly when this is wanted, and the search survives it -- the
        # tuner only changes which screen is drawn, so the list comes back
        # filtered the way it was left.
        #
        # Three signals, because ONE of them was not enough on the player's
        # machine: the key arrived carrying a capital "U" with no shift bit
        # in `event.mod` at all, and the letter went into the search box.
        # The event's own modifiers are the normal answer, the live keyboard
        # state catches a stale one, and the CHARACTER catches the rest --
        # a capital G is the request however the layout produced it. With
        # caps lock on the two swap over, which is the price and is small:
        # the letter is still typeable, with shift held.
        # ...but NOT while a song is being renamed. There the capital G is
        # a letter: Guns N' Roses starts with one, and a text box that
        # swallows a character is a text box the player cannot finish a name
        # in. Searching is the case this exception was built for and it
        # keeps it.
        if (event.type == pygame.KEYDOWN and event.key == pygame.K_g
                and shift_held(event) and not self._menu.is_renaming):
            self._open_tuner("menu")
            return
        # `is_typing`, not `is_searching`: the rename editor is a text box
        # too, and while it was not part of this test, `o` in the middle of
        # a name opened the settings screen.
        # Also check `is_tag_modal_open` to block hotkeys when tag dialogs are shown.
        if event.type == pygame.KEYDOWN and not self._menu.is_typing and not self._menu.is_tag_modal_open:
            if event.key == pygame.K_d:
                self._open_device_menu("menu")
                return
            if event.key == pygame.K_o:
                self._settings_menu = SettingsMenuScreen(self._config)
                self._state = "settings"
                return
            if event.key == pygame.K_s:
                songs_dir = self._config.songs_path()
                self._download_menu = DownloadMenuScreen(
                    songs_dir, config=self._config)
                self._state = "download"
                return
            # G tunes and C calibrates, which is the player's own naming:
            # "G for Tune and C for Calibrate". One key per action -- U was
            # a second way to the tuner and a second entry in the footer.
            if event.key == pygame.K_g:
                self._open_tuner("menu")
                return
            if event.key == pygame.K_c:
                self._open_calibration("menu")
                return

        if (event.type == pygame.KEYDOWN
                and event.key != pygame.K_ESCAPE and self._quit_armed):
            # Anything else means the player has moved on, so the next escape
            # starts from the beginning again. A screen that stays armed is a
            # trap set an hour ago.
            self._quit_armed = False
        result = self._menu.handle_event(event)
        if result == "escape":
            # Not on the first press. Escape is the way back out of the song,
            # the settings, the tuner and the device list, so the player
            # arrives on this screen with it already under their finger --
            # and one more press used to end the session.
            if self._quit_armed:
                self._running = False
            else:
                self._quit_armed = True
                self._menu.say("Press ESC again to close MySician")
        elif isinstance(result, Path):
            self._quit_armed = False
            self._load_song(result)

    def _handle_playing_event(self, event: pygame.event.Event) -> None:
        result = self._playing_screen.handle_event(event)
        if isinstance(result, tuple) and result[0] == "transpose":
            # A different tuning is a different set of pitches, so the whole
            # plan is rebuilt -- and the position is carried over, the same
            # as an instrument change, because you change tuning precisely
            # at the passage you were trying to play.
            setter = getattr(self._config, "set_transpose_for", None)
            if setter is not None:
                setter(self._current_song_path.stem, result[1])
                self._config.save()
            self._load_song(self._current_song_path,
                            self._current_track_index,
                            resume_at_ms=self._playing_screen.position_ms(),
                            merge=list(self._current_merge))
            return
        if isinstance(result, tuple) and result[0] == "select_track":
            # Stay where the song is. The screen is rebuilt from scratch, so
            # the position has to be carried over by hand.
            where = self._playing_screen.position_ms()
            self._remember_merge([])
            self._load_song(self._current_song_path, result[1],
                            resume_at_ms=where, merge=[])
            return
        if isinstance(result, tuple) and result[0] == "simplify":
            # The easier reading, remembered per song: a lead that sits out
            # the verses is the same tomorrow, and so is a chord voicing you
            # cannot yet reach.
            where = self._playing_screen.position_ms()
            setter = getattr(self._config, "set_simplify_for", None)
            if setter is not None:
                setter(self._current_song_path.stem, result[1])
                self._config.save()
            self._load_song(self._current_song_path,
                            self._current_track_index,
                            resume_at_ms=where,
                            merge=list(self._current_merge))
            return
        if isinstance(result, tuple) and result[0] == "select_merge":
            # Two tracks played as one part. Remembered per song, because it
            # is a property of the ARRANGEMENT and not of this sitting -- a
            # lead that sits out the verses sits out of them tomorrow too.
            where = self._playing_screen.position_ms()
            self._remember_merge(result[1])
            self._load_song(self._current_song_path, result[1][0],
                            resume_at_ms=where, merge=result[1])
            return
        if result == "tuner":
            # The song keeps everything -- its position, its verdicts, its
            # matcher -- and gives up only the input device, which the tuner
            # needs for itself. See PlayingScreen.release_input.
            letters = self._playing_screen.release_input()
            song = (self._current_song_path.stem
                    if self._current_song_path is not None else "")
            self._tuner_menu = TunerMenuScreen(self._config, letters, song)
            self._return_to = "playing"
            self._state = "tuner"
            return
        if result == "menu":
            self._playing_screen.stop_audio()      # writes the sitting
            # And the song's settings back beside the song, so copying the
            # songs folder to the other laptop carries the work with it.
            # Asked for rather than assumed: this is the teardown path, and
            # a screen that cannot write its settings must still be able to
            # be left.
            writer = getattr(self._playing_screen, "write_sidecar", None)
            if callable(writer):
                writer()
            self._playing_screen = None
            self._state = "menu"
            self._menu.scan_files()
            # Leaving a song is where "how long have I played today" gets
            # asked, and until now the page could only answer it after the
            # app was CLOSED -- so a player who had practised for ten minutes
            # was shown three, which reads as a diary that loses sittings
            # rather than as a page that is out of date. It costs 1.5 ms at
            # a hundred sittings, on a frame that is tearing a screen down
            # anyway, and it is written AFTER stop_audio for the same reason
            # it is written after close_session on the way out: that call is
            # what puts the sitting in the log.
            self._write_dashboard()

    def _open_device_menu(self, came_from: str, kind: str = "input") -> None:
        self._device_menu = DeviceMenuScreen(self._config, kind)
        self._return_to = came_from
        self._state = "device"

    def _open_calibration(self, came_from: str) -> None:
        self._calibration_menu = CalibrationMenuScreen(self._config)
        self._return_to = came_from
        self._state = "calibration"

    def _open_latency(self, came_from: str) -> None:
        """The latency wizard, on the tuning of the song under the cursor.

        The same reason the tuner opens that way: the list already shows the
        tuning on every row, so asking the player to dial it in again is
        asking for something the app has. It decides WHICH string to ask for
        -- never the low E, which `yinfast` folds to a third of its pitch.
        """
        from pickhero.audio.note_utils import tuning_for_notes
        letters, _song = self._menu.selected_tuning() if self._menu else ("", "")
        self._latency_menu = LatencyMenuScreen(
            self._config, tuning_for_notes(letters))
        self._return_to = came_from
        self._state = "latency"

    def _handle_latency_event(self, event: pygame.event.Event) -> None:
        result = self._latency_menu.handle_event(event)
        if result == "back":
            self._latency_menu = None
            self._state = self._return_to or "menu"

    def _handle_settings_event(self, event: pygame.event.Event) -> None:
        result = self._settings_menu.handle_event(event)
        if result == "back":
            # The song list shows the input device and the theme, both of
            # which may have just changed under it.
            self._menu.refresh_device_name()
            set_theme(self._config.theme)
            self._settings_menu = None
            self._state = "menu"
        elif result == "device":
            self._open_device_menu("settings")
        elif result == "output":
            self._open_device_menu("settings", "output")
        elif result == "calibration":
            self._open_calibration("settings")
        elif result == "latency":
            self._open_latency("settings")
        elif result == "songs":
            self._choose_songs_folder()

    def _choose_songs_folder(self) -> None:
        """Point the app at another songs folder, from inside the app.

        It could only be done with `--songs` on the command line, which on
        the laptop that has nothing but MySician.exe on it means it could
        not be done at all. Same chooser as the import.

        The path is stored ABSOLUTE. A relative one resolves against
        wherever the .exe was started from, which is how this app once died
        before drawing a frame -- see `Config.songs_path`.
        """
        from pickhero.ui.filepick import pick_folder
        chosen = pick_folder("Where your tabs are",
                             str(self._config.songs_dir))
        try:
            pygame.event.clear(pygame.KEYDOWN)
            pygame.event.clear(pygame.KEYUP)
        except Exception:
            pass
        if not chosen:
            return                        # cancelled, or no desktop to ask
        self._config.songs_dir = str(Path(chosen).resolve())
        self._config.save()
        if self._menu is not None:
            self._menu.say(self._menu.set_songs_dir(self._config.songs_path()))
        # Back to the list, because the answer to "did that work" is the
        # list of songs and not a settings row.
        self._settings_menu = None
        self._state = "menu"

    def _handle_device_event(self, event: pygame.event.Event) -> None:
        result = self._device_menu.handle_event(event)
        if result in ("back", "selected"):
            if result == "selected":
                # The song list names the INPUT device, so only that pick
                # changes what it has to redraw.
                self._menu.refresh_device_name()
            self._device_menu = None
            self._state = self._return_to

    def _handle_download_event(self, event: pygame.event.Event) -> None:
        result = self._download_menu.handle_event(event)
        if result in ("back", "downloaded"):
            if result == "downloaded":
                self._menu.scan_files()
            self._download_menu = None
            self._state = "menu"

    def _open_tuner(self, came_from: str) -> None:
        # Opened on the tuning of the song under the cursor. The list already
        # shows it on every row, so making the player dial it in again is
        # asking them for something the app has.
        letters, song = ("", "")
        if came_from == "menu":
            letters, song = self._menu.selected_tuning()
        self._tuner_menu = TunerMenuScreen(self._config, letters, song)
        self._return_to = came_from
        self._state = "tuner"

    def _handle_tuner_event(self, event: pygame.event.Event) -> None:
        if self._tuner_menu.handle_event(event) == "escape":
            # The input device is held open while this screen is up, and a
            # screen that keeps a device after it is gone is the fault this
            # project has now paid for three times.
            self._tuner_menu.close()
            self._tuner_menu = None
            self._state = self._return_to

    def _handle_calibration_event(self, event: pygame.event.Event) -> None:
        result = self._calibration_menu.handle_event(event)
        if result == "back":
            self._calibration_menu = None
            self._state = self._return_to
        elif result == "complete":
            # Save calibration results to config
            from datetime import datetime
            results = self._calibration_menu.get_results()
            self._config.calibration = {"strings": {}, "calibrated_at": datetime.now().isoformat()}
            for string_num, cal in results.items():
                self._config.set_string_calibration(string_num, cal)
            self._config.save()
            self._calibration_menu = None
            self._state = self._return_to

    def _tracks_of(self, path: Path) -> list[dict]:
        """The file's track list, parsed once and kept.

        Reading it means unpacking the whole file -- and for a GP6 container,
        decompressing it first. It was read TWICE per call below and again on
        every change of instrument, though a file's tracks cannot change
        while it is sitting there being played.
        """
        key = str(path)
        if self._tracks_cache_key != key:
            from pickhero.tabs.loader import list_tracks
            try:
                self._tracks_cache = list_tracks(path)
            except Exception:
                self._tracks_cache = []
            self._tracks_cache_key = key
        return self._tracks_cache

    def _playable_track_indices(self, path: Path) -> list[int]:
        """Tracks worth offering: the guitar ones, or everything if none."""
        tracks = self._tracks_of(path)
        guitars = [t["index"] for t in tracks
                   if t.get("is_guitar") and not t.get("is_percussion")]
        return guitars or [t["index"] for t in tracks]

    def _duplicates_of(self, path: Path) -> dict[int, int]:
        """Offered tracks that play exactly an earlier one, and which, cached.

        Measured over the songs to hand: 64-253 ms for a real GP8 file,
        once, on the same song open that already builds three timelines and
        a backing track. A file's tracks cannot change while it is sitting
        there being played, which is the rule `_tracks_of` already follows.
        """
        key = str(path)
        if self._dupes_cache_key != key:
            from pickhero.tabs.loader import duplicate_tracks
            try:
                self._dupes_cache = duplicate_tracks(
                    path, self._playable_track_indices(path))
            except Exception:
                self._dupes_cache = {}
            self._dupes_cache_key = key
        return self._dupes_cache

    def _hidden_tracks(self, path: Path, keep=()) -> dict[int, int]:
        """The copies to leave out of the picker, mapped to their original.

        *"Spuren, die ident sind, kannst du eine von beiden ausblenden."*
        The FIRST of a set stays -- a lower index is the one a stored track,
        a stored merge and every run in the history already point at.

        `keep` is never hidden: the track being played has to be in the list
        for the `*` to mark a row that exists, and a track of the live merge
        has to be there for its number to.
        """
        keeping = {int(i) for i in keep}
        return {hidden: first
                for hidden, first in self._duplicates_of(path).items()
                if hidden not in keeping}

    def _track_options(self, path: Path, keep=()) -> list[tuple[int, str]]:
        """(index, label) for every track worth offering.

        The label keeps the track's REAL number, so hiding a copy leaves a
        gap in them rather than renumbering what a merge and a run history
        are recorded under.
        """
        tracks = self._tracks_of(path)
        wanted = set(self._playable_track_indices(path))
        wanted -= set(self._hidden_tracks(path, keep))
        return [(t["index"], f"{t['index'] + 1}. {t['name']}")
                for t in tracks if t["index"] in wanted]

    def _render_load_error(self, surface: pygame.Surface) -> None:
        """Say why the last song refused to load, on the menu it fell back to."""
        if not getattr(self, "_load_error", None):
            return
        import pygame as _pg
        font = _pg.font.SysFont("arial", 15) or _pg.font.Font(None, 15)
        text = f"Could not load  {self._load_error}"
        surf = font.render(text[:160], True, (255, 120, 120))
        y = surface.get_height() - surf.get_height() - 8
        _pg.draw.rect(surface, (40, 10, 10),
                      (0, y - 4, surface.get_width(), surf.get_height() + 8))
        surface.blit(surf, (12, y))

    def _pin_new(self, song_key: str) -> None:
        """Freeze this song's NEW mark, if it has one and nothing said so yet.

        Never raises and never writes for a song that has already been
        played: see `Config.pin_new` for why only one direction is pinned.
        """
        try:
            record = self._progress.get_best(song_key)
            played = record is not None and record.attempts > 0
            if self._config.pin_new(song_key, played):
                self._config.save()
        except Exception:
            pass          # a settings file that will not write is not a
                          # reason a song cannot be opened

    def _remember_merge(self, tracks: list, song_key: str | None = None) -> None:
        """Store (or clear) a song's merge. Fewer than two tracks is no merge."""
        setter = getattr(self._config, "set_track_merge_for", None)
        if song_key is None and self._current_song_path is not None:
            song_key = self._current_song_path.stem
        if setter is None or not song_key:
            return
        setter(song_key, tracks)
        self._config.save()

    def _merged_timeline(self, path: Path, merge: list):
        """The merged plan, or None with a reason the caller can say.

        A merge that cannot be honoured falls back to its PRIMARY rather than
        to nothing: the player asked for that track plus a filler, and the
        track alone is most of what they asked for. Silence here would be a
        song that opens as a different track for a reason nobody can see.
        """
        from pickhero.tabs import merge as merge_mod
        parts = [load_gp_file(path, i) for i in merge]
        reason = merge_mod.refuse_reason(parts)
        if reason is not None:
            return None, reason
        return merge_mod.merge_by_bar(parts), None

    def _load_song(self, path: Path, track_index: int | None = None,
                   resume_at_ms: float | None = None,
                   merge: list | None = None) -> None:
        """Load a GP file and switch to playing state.

        `resume_at_ms` keeps the position across an instrument change. The
        tracks of one file share a clock -- bar 40 of the rhythm guitar is
        bar 40 of the lead -- so throwing the position away and starting at
        the first note again is not a fresh start, it is losing your place.
        Somebody comparing two versions of a passage changes track precisely
        BECAUSE they are at that passage.

        The screen being replaced is torn down FIRST. Changing instrument
        reaches this too, and it used to leave the old one holding the input
        stream and the MIDI output port -- so the new screen then opened a
        second of each, which on Windows is why changing track took longer
        than opening the song did. It also lost the sitting: close_session
        lives in stop_audio, and nothing called it on this path.
        """
        if self._playing_screen is not None:
            self._playing_screen.stop_audio()

        # Pin the NEW mark before the song can be played. `_load_song` is the
        # one door every song goes through, and it is reached before a single
        # attempt can be recorded -- so a song that is new right now stays
        # marked new however long it is practised, which is what the player
        # asked for: *"Es geht nur weg, wenn ich es von Hand entferne."*
        self._pin_new(path.stem)

        # Two tracks played as one part. Read from the song's own settings
        # when the caller has not said -- which is how OPENING a song picks
        # its merge up, while changing instrument by hand does not inherit
        # one. `_gpif_root` caches the parse, so loading two tracks of one
        # file is one unpack and two extractions.
        if merge is None:
            merge = (self._config.track_merge_for(path.stem)
                     if track_index is None else [])
        known = {t["index"] for t in self._tracks_of(path)}
        merge = [int(i) for i in merge if int(i) in known]
        if len(merge) < 2:
            merge = []

        try:
            if merge:
                timeline, refused = self._merged_timeline(path, merge)
                if timeline is None:
                    # Fall back to the PRIMARY, not to whatever the caller
                    # asked for before the merge -- the player asked for that
                    # track plus a filler, and the track alone is most of it.
                    # And forget the merge: kept, it would refuse again at
                    # every open, saying the same sentence for ever.
                    self._merge_note = f"tracks not combined: {refused}"
                    self._remember_merge([], path.stem)
                    track_index = merge[0]
                    merge = []
                    timeline = load_gp_file(path, track_index)
                else:
                    self._merge_note = None
            else:
                self._merge_note = None
                timeline = load_gp_file(path, track_index)
        except Exception as e:
            # Show it, do not just log it: returning to the menu in silence
            # looks like the song was ignored rather than that it failed.
            self._load_error = f"{path.name}: {type(e).__name__}: {e}"
            try:
                print(f"Error loading {path}: {e}")
            except UnicodeEncodeError:
                print(f"Error loading {path}: {type(e).__name__}")
            return
        self._load_error = None

        # Played on a guitar tuned somewhere else. The fret numbers do not
        # move -- Drop C and Drop D differ by a uniform tone, so the same
        # shapes are the same music a tone higher -- so this shifts what the
        # app expects to HEAR and nothing else. Applied here, before anything
        # downstream is built, so the matcher, the MIDI backing and the guide
        # track are all made from one transposed plan rather than each
        # applying the shift for itself.
        transpose = 0
        getter = getattr(self._config, "transpose_for", None)
        if getter is not None:
            transpose = getter(path.stem)
        timeline = timeline.transposed(transpose)

        # The easier reading, if this song is set to it: the same tab with
        # its octave doublings left out. Applied HERE, beside the transpose,
        # so the matcher and the picture are made from one plan -- and NOT
        # applied to the backing or the guide, which are extracted from the
        # file below and go on playing the song as it was written.
        from pickhero.tabs.simplify import how_much, simplified
        self._simplify_drops = how_much(timeline)
        simple = False
        getter = getattr(self._config, "simplify_for", None)
        if getter is not None:
            simple = getter(path.stem)
        written = timeline
        if simple:
            timeline = simplified(timeline)

        # Extract backing track (everything EXCEPT the track being played)
        # -- which for a merge is every track it was built from, or the
        # filler would be heard twice: once under the hands and once in the
        # backing.
        chosen = timeline.metadata.track_index
        playing = set(merge) if merge else {chosen}
        backing_track = None
        try:
            backing_track = extract_backing_track(
                path, exclude_track_indices=playing,
            )
        except Exception as e:
            print(f"Backing track extraction failed: {e}")

        # And the mirror of it: ONLY the track being played, so the part the
        # player is meant to produce can be heard while learning it. Built by
        # excluding every other track, which is the same extraction run the
        # other way round -- no second code path to keep in step.
        guide_track = None
        try:
            others = {t["index"] for t in self._tracks_of(path)} - playing
            if others or chosen is not None:
                guide_track = extract_backing_track(
                    path, exclude_track_indices=others,
                )
        except Exception as e:
            print(f"Guide track extraction failed: {e}")

        dc = self._config.display
        self._playing_screen = PlayingScreen(
            timeline,
            visible_beats=dc.visible_beats,
            hit_zone_fraction=dc.hit_zone_fraction,
            config=self._config,
            backing_track=backing_track,
            guide_track=guide_track,
            progress_tracker=self._progress,
            song_key=path.stem,
            song_path=str(path),
            transpose=transpose,
        )
        self._state = "playing"
        self._current_song_path = path
        self._current_track_index = timeline.metadata.track_index
        self._current_merge = list(merge)
        keep = [timeline.metadata.track_index, *merge]
        self._playing_screen.set_track_options(
            self._track_options(path, keep), timeline.metadata.track_index,
            merge, hidden=self._hidden_tracks(path, keep),
            names={t["index"]: t["name"] for t in self._tracks_of(path)},
        )
        self._playing_screen.set_simplify(simple, self._simplify_drops,
                                          written=written)
        # Both go on one line rather than one overwriting the other: a
        # status note expires, so the one that lost would simply never be
        # seen. Either on its own is the ordinary case.
        notes = [n for n in (self._merge_note,
                             timeline.metadata.unreadable_line()) if n]
        if notes:
            self._playing_screen.say("  —  ".join(notes))

        if resume_at_ms is not None:
            # Clamped, because the new track may be shorter than the old one.
            self._playing_screen.seek(
                max(0.0, min(resume_at_ms, timeline.duration_ms)))
        # Skip ahead so the first note is just entering the visible window
        elif timeline.notes:
            first_note_ms = timeline.notes[0].timestamp_ms
            seek_to = max(0.0, first_note_ms - self._playing_screen._visible_window_ms)
            if seek_to > 0:
                self._playing_screen.seek(seek_to)

    def _update(self) -> None:
        if self._state == "playing" and self._playing_screen is not None:
            self._playing_screen.update()
        elif self._state == "calibration" and self._calibration_menu is not None:
            self._calibration_menu.update()
        elif self._state == "latency" and self._latency_menu is not None:
            self._latency_menu.update()
        elif self._state == "tuner" and self._tuner_menu is not None:
            self._tuner_menu.update()

    def _render(self, surface: pygame.Surface) -> None:
        if self._state == "menu" and self._menu is not None:
            self._menu.render(surface)
            self._render_load_error(surface)
        elif self._state == "playing" and self._playing_screen is not None:
            self._playing_screen.render(surface)
        elif self._state == "device" and self._device_menu is not None:
            self._device_menu.render(surface)
        elif self._state == "download" and self._download_menu is not None:
            self._download_menu.render(surface)
        elif self._state == "calibration" and self._calibration_menu is not None:
            self._calibration_menu.render(surface)
        elif self._state == "latency" and self._latency_menu is not None:
            self._latency_menu.render(surface)
        elif self._state == "tuner" and self._tuner_menu is not None:
            self._tuner_menu.render(surface)
        elif self._state == "settings" and self._settings_menu is not None:
            self._settings_menu.render(surface)
