"""Reloading the song list without restarting the app (F5).

A file copied into the songs folder while the app is open was invisible
until it was restarted. Rescanning is the easy half; what these pin down is
everything around it -- the search that must survive, the cursor that must
stay on the same SONG rather than the same row, and the fact that it says
what it found.
"""

import pygame
import pytest
from pathlib import Path

from pickhero.config import Config
from pickhero.ui.menu import MenuScreen


def _key(key):
    return pygame.event.Event(pygame.KEYDOWN, key=key, unicode="", mod=0)


def _typed(char):
    return pygame.event.Event(pygame.KEYDOWN, key=ord(char), unicode=char, mod=0)


@pytest.fixture
def songs(tmp_path):
    for name in ("alpha.gp5", "bravo.gp5", "charlie.gp5"):
        (tmp_path / name).write_bytes(b"x")
    return tmp_path


@pytest.fixture
def menu(songs):
    return MenuScreen(songs, config=Config())


class TestReloading:
    def test_a_file_added_while_the_app_runs_appears(self, menu, songs):
        (songs / "delta.gp5").write_bytes(b"x")
        menu.reload_files()
        assert any(p.name == "delta.gp5" for p in menu._files)

    def test_a_file_removed_disappears(self, menu, songs):
        (songs / "bravo.gp5").unlink()
        menu.reload_files()
        assert not any(p.name == "bravo.gp5" for p in menu._files)

    def test_it_says_what_it_found(self, menu, songs):
        (songs / "delta.gp5").write_bytes(b"x")
        note = menu.reload_files()
        assert "1 new" in note and "4 songs" in note

    def test_it_says_so_when_nothing_changed(self, menu):
        """A refresh that looks exactly like no refresh cannot be told apart
        from a dead key."""
        assert "nothing changed" in menu.reload_files()

    def test_a_deleted_file_is_counted_too(self, menu, songs):
        (songs / "alpha.gp5").unlink()
        assert "1 gone" in menu.reload_files()


class TestWhatMustSurviveIt:
    def test_the_search_is_kept(self, menu, songs):
        """Dropping a song in while hunting for one and coming back to an
        unfiltered list means typing it all again -- and the new file is very
        likely the one being searched for."""
        menu.handle_event(_key(pygame.K_f))
        for ch in "bra":
            menu.handle_event(_typed(ch))
        assert menu._search_text == "bra"
        (songs / "bravado.gp5").write_bytes(b"x")
        menu.reload_files()
        assert menu._search_text == "bra"
        assert {p.name for p in menu._display_files} == {"bravo.gp5", "bravado.gp5"}

    def test_the_cursor_stays_on_the_same_song_not_the_same_row(self, menu,
                                                                songs):
        """The list is sorted, so a file added above the cursor moves every
        row below it."""
        menu._selected = 2                       # charlie.gp5
        assert menu._display_files[menu._selected].name == "charlie.gp5"
        (songs / "aaa.gp5").write_bytes(b"x")    # sorts to the top
        menu.reload_files()
        assert menu._display_files[menu._selected].name == "charlie.gp5"

    def test_a_cursor_on_a_deleted_song_lands_somewhere_real(self, menu, songs):
        menu._selected = 2
        (songs / "charlie.gp5").unlink()
        menu.reload_files()
        assert 0 <= menu._selected < len(menu._display_files)

    def test_an_empty_folder_does_not_crash_the_cursor(self, menu, songs):
        for f in songs.glob("*.gp5"):
            f.unlink()
        menu.reload_files()
        assert menu._selected == 0 and menu._display_files == []


class TestTheKey:
    def test_f5_reloads(self, menu, songs):
        (songs / "delta.gp5").write_bytes(b"x")
        menu.handle_event(_key(pygame.K_F5))
        assert any(p.name == "delta.gp5" for p in menu._files)

    def test_f5_does_not_select_or_leave(self, menu):
        assert menu.handle_event(_key(pygame.K_F5)) is None

    def test_it_works_while_searching_too(self, menu, songs):
        """The search box takes every letter, which is why this is F5."""
        menu.handle_event(_key(pygame.K_f))
        menu.handle_event(_typed("b"))
        (songs / "bravado.gp5").write_bytes(b"x")
        menu.handle_event(_key(pygame.K_F5))
        assert menu._search_active is True
        assert any(p.name == "bravado.gp5" for p in menu._display_files)

    def test_the_note_gives_way_to_the_next_key(self, menu):
        """It is for what just happened, not for the rest of the session."""
        menu.handle_event(_key(pygame.K_F5))
        assert menu._reload_note
        menu.handle_event(_key(pygame.K_DOWN))
        assert menu._reload_note == ""


def _shift(key):
    return pygame.event.Event(pygame.KEYDOWN, key=key, unicode="",
                              mod=pygame.KMOD_LSHIFT)


class TestFavourites:
    """M marks, Shift+M shows only the marked ones."""

    def test_m_stars_the_selected_song(self, menu):
        song = menu._display_files[menu._selected]
        menu.handle_event(_key(pygame.K_m))
        assert menu._config.is_favourite(song.stem)

    def test_m_again_takes_the_star_off(self, menu):
        song = menu._display_files[menu._selected]
        menu.handle_event(_key(pygame.K_m))
        menu.handle_event(_key(pygame.K_m))
        assert not menu._config.is_favourite(song.stem)

    def test_it_says_which_song_it_starred(self, menu):
        """A key that looks dead is a key nobody presses twice."""
        menu.handle_event(_key(pygame.K_m))
        assert "Favourite" in menu._reload_note

    def test_the_star_survives_the_session(self, menu):
        menu.handle_event(_key(pygame.K_m))
        assert menu._config.favourites          # written into the config

    def test_typing_m_into_the_search_does_not_star_anything(self, menu):
        """The search box owns every letter the moment it is open."""
        menu.handle_event(_key(pygame.K_f))
        menu.handle_event(_typed("m"))
        assert menu._config.favourites == []
        assert menu._search_text == "m"


class TestTheFavouritesFilter:
    def _star(self, menu, *stems):
        for stem in stems:
            menu._config.set_favourite(stem, True)
        menu._apply_filter()

    def test_shift_m_shows_only_the_starred_ones(self, menu):
        self._star(menu, "alpha", "charlie")
        menu.handle_event(_shift(pygame.K_m))
        assert {p.stem for p in menu._display_files} == {"alpha", "charlie"}

    def test_shift_m_again_shows_them_all(self, menu):
        self._star(menu, "alpha")
        menu.handle_event(_shift(pygame.K_m))
        menu.handle_event(_shift(pygame.K_m))
        assert len(menu._display_files) == 3

    def test_it_refuses_when_nothing_is_starred(self, menu):
        """A filter that empties the list looks exactly like a list that has
        lost its songs."""
        menu.handle_event(_shift(pygame.K_m))
        assert menu._favourites_only is False
        assert len(menu._display_files) == 3
        assert "No favourites" in menu._reload_note

    def test_the_search_and_the_star_filter_both_apply(self, menu):
        self._star(menu, "alpha", "bravo")
        menu.handle_event(_shift(pygame.K_m))
        menu.handle_event(_key(pygame.K_f))
        for ch in "alp":
            menu.handle_event(_typed(ch))
        assert [p.stem for p in menu._display_files] == ["alpha"]

    def test_unstarring_the_song_you_are_on_keeps_the_cursor_somewhere_real(
            self, menu):
        self._star(menu, "alpha", "bravo")
        menu.handle_event(_shift(pygame.K_m))
        menu.handle_event(_key(pygame.K_m))          # unstar the selected one
        assert 0 <= menu._selected < max(1, len(menu._display_files))
        assert len(menu._display_files) == 1

    def test_the_cursor_stays_on_its_song_when_the_filter_goes_on(self, menu):
        self._star(menu, "bravo", "charlie")
        menu._selected = [p.stem for p in menu._display_files].index("charlie")
        menu.handle_event(_shift(pygame.K_m))
        assert menu._display_files[menu._selected].stem == "charlie"

    def test_a_reload_does_not_lose_the_filter(self, menu, songs):
        self._star(menu, "alpha")
        menu.handle_event(_shift(pygame.K_m))
        (songs / "delta.gp5").write_bytes(b"x")
        menu.reload_files()
        assert menu._favourites_only is True
        assert [p.stem for p in menu._display_files] == ["alpha"]


class TestReachingTheTunerWhileSearching:
    """A letter belongs to the search box while it is open, so G types a "g"
    -- and tuning up in the middle of hunting for a song is exactly when the
    tuner is wanted. Shift+G is heard first, and the search survives it.
    """

    def _app(self, tmp_path):
        import pygame
        from pickhero.config import Config
        from pickhero.ui.app import App
        from pickhero.ui.menu import MenuScreen

        config = Config()
        config.songs_dir = str(tmp_path)
        app = App.__new__(App)
        app._config = config
        app._menu = MenuScreen(tmp_path, config=config)
        app._state = "menu"
        app._return_to = "menu"
        app._tuner_menu = None
        app._quit_armed = False
        app._held = set()
        opened = []
        app._open_tuner = lambda came_from: opened.append(came_from)
        return app, opened, pygame

    def test_shift_g_opens_it_with_the_search_box_open(self, tmp_path):
        app, opened, pygame = self._app(tmp_path)
        app._menu.handle_event(pygame.event.Event(
            pygame.KEYDOWN, key=pygame.K_f, unicode="f", mod=0))
        assert app._menu.is_searching
        app._handle_menu_event(pygame.event.Event(
            pygame.KEYDOWN, key=pygame.K_g, unicode="G",
            mod=pygame.KMOD_SHIFT))
        assert opened == ["menu"]

    def test_and_the_search_is_still_there_afterwards(self, tmp_path):
        app, opened, pygame = self._app(tmp_path)
        for key, ch in ((pygame.K_f, "f"), (pygame.K_r, "r"),
                        (pygame.K_o, "o")):
            app._menu.handle_event(pygame.event.Event(
                pygame.KEYDOWN, key=key, unicode=ch, mod=0))
        before = app._menu._search_text
        assert before == "ro"
        app._handle_menu_event(pygame.event.Event(
            pygame.KEYDOWN, key=pygame.K_g, unicode="G",
            mod=pygame.KMOD_SHIFT))
        assert app._menu.is_searching
        assert app._menu._search_text == before

    def test_a_capital_G_with_no_shift_bit_still_reaches_it(self, tmp_path):
        """What the player's machine actually sent: the key arrived carrying
        a capital "G" and `event.mod` had no shift bit in it at all, so the
        letter went into the search box. The character is the request."""
        app, opened, pygame = self._app(tmp_path)
        app._menu.handle_event(pygame.event.Event(
            pygame.KEYDOWN, key=pygame.K_f, unicode="f", mod=0))
        app._handle_menu_event(pygame.event.Event(
            pygame.KEYDOWN, key=pygame.K_g, unicode="G", mod=0))
        assert opened == ["menu"]
        assert app._menu._search_text == ""

    def test_every_way_a_keyboard_can_say_shift(self, tmp_path):
        app, opened, pygame = self._app(tmp_path)
        for mod in (pygame.KMOD_SHIFT, pygame.KMOD_LSHIFT, pygame.KMOD_RSHIFT,
                    pygame.KMOD_LSHIFT | pygame.KMOD_NUM):
            opened.clear()
            app._handle_menu_event(pygame.event.Event(
                pygame.KEYDOWN, key=pygame.K_g, unicode="G", mod=mod))
            assert opened == ["menu"], mod

    def test_a_plain_g_still_types_into_the_search(self, tmp_path):
        """Otherwise the letter would be unreachable, which is worse than
        having to hold shift for the tuner."""
        app, opened, pygame = self._app(tmp_path)
        app._menu.handle_event(pygame.event.Event(
            pygame.KEYDOWN, key=pygame.K_f, unicode="f", mod=0))
        app._handle_menu_event(pygame.event.Event(
            pygame.KEYDOWN, key=pygame.K_g, unicode="g", mod=0))
        assert opened == []
        assert app._menu._search_text == "g"


class TestEscapeIsNotOneKeystrokeFromGone:
    """"ESC reagiert oft zu sensibel und ich fliege aus dem Song und die App
    schließt sich sofort."

    `pygame.key.set_repeat(300, 40)` is one global setting for every key, so
    holding escape for a third of a second fires it twice -- and the two
    presses land on two different screens: the first leaves the song, the
    second closes the app. One hold, and the player is out of the program.
    """

    def _app(self, tmp_path):
        import pygame
        from pickhero.config import Config
        from pickhero.ui.app import App
        from pickhero.ui.menu import MenuScreen

        pygame.init()
        pygame.display.set_mode((640, 480))
        config = Config()
        config.songs_dir = str(tmp_path)
        app = App.__new__(App)
        app._config = config
        app._menu = MenuScreen(tmp_path, config=config)
        app._state = "menu"
        app._return_to = "menu"
        app._tuner_menu = None
        app._running = True
        app._quit_armed = False
        app._held = set()
        return app, pygame

    def _press(self, app, pygame, key=None, mod=0):
        app._handle_menu_event(pygame.event.Event(
            pygame.KEYDOWN, key=key or pygame.K_ESCAPE, unicode="", mod=mod))

    def test_one_escape_on_the_song_list_does_not_close_the_app(self,
                                                                tmp_path):
        app, pygame = self._app(tmp_path)
        self._press(app, pygame)
        assert app._running is True
        assert "ESC again" in app._menu._reload_note

    def test_a_second_one_does(self, tmp_path):
        app, pygame = self._app(tmp_path)
        self._press(app, pygame)
        self._press(app, pygame)
        assert app._running is False

    def test_anything_else_in_between_disarms_it(self, tmp_path):
        """A screen that stays armed is a trap set an hour ago."""
        app, pygame = self._app(tmp_path)
        self._press(app, pygame)
        self._press(app, pygame, key=pygame.K_DOWN)
        self._press(app, pygame)
        assert app._running is True

    def test_and_opening_a_song_disarms_it(self, tmp_path):
        app, pygame = self._app(tmp_path)
        app._load_song = lambda path: None
        app._quit_armed = True
        app._menu.handle_event = lambda event: tmp_path / "x.gp"
        app._handle_menu_event(pygame.event.Event(
            pygame.KEYDOWN, key=pygame.K_RETURN, unicode="", mod=0))
        assert app._quit_armed is False


class TestOneHoldOfEscapeIsOnePress:
    """The repeat guard, at the one door every screen's events come
    through -- a screen added later would otherwise have to remember."""

    def _app(self, tmp_path, monkeypatch, events):
        import pygame
        from pickhero.config import Config
        from pickhero.ui.app import App

        pygame.init()
        pygame.display.set_mode((640, 480))
        config = Config()
        config.songs_dir = str(tmp_path)
        app = App.__new__(App)
        app._config = config
        app._menu = None
        app._state = "nowhere"
        app._running = True
        app._held = set()
        app._quit_armed = False
        seen = []
        app._handle_menu_event = lambda e: seen.append(e)
        monkeypatch.setattr(pygame.event, "get", lambda: list(events))
        return app, seen, pygame

    def test_a_repeat_while_the_key_is_down_is_dropped(self, tmp_path,
                                                       monkeypatch):
        import pygame
        pygame.init()
        down = pygame.event.Event(pygame.KEYDOWN, key=pygame.K_ESCAPE,
                                  unicode="", mod=0)
        app, seen, pygame = self._app(tmp_path, monkeypatch, [down, down, down])
        app._state = "menu"
        app._process_events(pygame.display.get_surface())
        assert len(seen) == 1, f"{len(seen)} escapes reached the screen"

    def test_but_a_second_real_press_gets_through(self, tmp_path, monkeypatch):
        import pygame
        pygame.init()
        down = pygame.event.Event(pygame.KEYDOWN, key=pygame.K_ESCAPE,
                                  unicode="", mod=0)
        up = pygame.event.Event(pygame.KEYUP, key=pygame.K_ESCAPE)
        app, seen, pygame = self._app(tmp_path, monkeypatch, [down, up, down])
        app._state = "menu"
        app._process_events(pygame.display.get_surface())
        assert len([e for e in seen if e.type == pygame.KEYDOWN]) == 2

    def test_space_does_not_repeat_either(self, tmp_path, monkeypatch):
        """The worst of the three: the repeats arrive while the frame is
        stalled on loading the recording and are then drained together, so
        an even number of them leaves the song paused with no sign of why.
        "Ich klicke space, es zählt von 2 auf 1 und stoppt." """
        import pygame
        pygame.init()
        down = pygame.event.Event(pygame.KEYDOWN, key=pygame.K_SPACE,
                                  unicode=" ", mod=0)
        app, seen, pygame = self._app(tmp_path, monkeypatch, [down] * 5)
        app._state = "menu"
        app._process_events(pygame.display.get_surface())
        assert len(seen) == 1, f"{len(seen)} spaces reached the screen"

    def test_other_keys_still_repeat(self, tmp_path, monkeypatch):
        """Only the toggles are guarded. The arrows and the tempo keys want
        their repeats, and taking them would be a different bug."""
        import pygame
        pygame.init()
        down = pygame.event.Event(pygame.KEYDOWN, key=pygame.K_DOWN,
                                  unicode="", mod=0)
        app, seen, pygame = self._app(tmp_path, monkeypatch, [down, down, down])
        app._state = "menu"
        app._process_events(pygame.display.get_surface())
        assert len(seen) == 3


class TestAFolderItCannotMakeIsNotACrash:
    """The app died before it drew a single frame.

        FileNotFoundError: 'C:\\Users\\Admin\\Downloads\\songs'
        PermissionError: [WinError 5] Zugriff verweigert: 'C:\\Users\\Admin'

    `songs_dir` is relative by default, so it resolves against wherever the
    app was STARTED from -- and a portable .exe is started from wherever it
    was downloaded to. Windows reported that folder as not found, and
    mkdir(parents=True) then walked up and tried to create the user's own
    home directory.
    """

    def test_a_folder_that_can_be_made_is_the_one_that_is_used(self, tmp_path):
        from pickhero.config import Config
        config = Config()
        config.songs_dir = str(tmp_path / "songs")
        assert config.songs_path() == tmp_path / "songs"
        assert config.songs_path().is_dir()

    def test_one_that_cannot_falls_back_beside_the_settings(self, tmp_path,
                                                            monkeypatch):
        """The one directory this app already knows it can write to, because
        it has been writing settings.json there all along."""
        import pickhero.config as config_module
        from pickhero.config import Config
        monkeypatch.setattr(config_module, "CONFIG_DIR", tmp_path / "cfg")
        config = Config()
        config.songs_dir = "/proc/nonexistent/songs"
        assert config.songs_path() == tmp_path / "cfg" / "songs"
        assert config.songs_path().is_dir()

    def test_and_neither_working_still_returns_a_path(self, tmp_path,
                                                      monkeypatch):
        """A screen saying "no songs here" is a screen; a traceback is not."""
        import pickhero.config as config_module
        from pickhero.config import Config
        monkeypatch.setattr(config_module, "CONFIG_DIR",
                            Path("/proc/also-nonexistent"))
        config = Config()
        config.songs_dir = "/proc/nonexistent/songs"
        assert config.songs_path() == Path("/proc/nonexistent/songs")

    def test_it_never_raises_whatever_the_folder_does(self, monkeypatch):
        from pickhero.config import Config

        def denied(self, *a, **k):
            raise PermissionError(5, "Zugriff verweigert")

        monkeypatch.setattr(Path, "mkdir", denied)
        Config().songs_path()          # must not raise

    def test_the_menu_shows_an_empty_list_rather_than_dying(self, monkeypatch,
                                                            tmp_path):
        from pickhero.config import Config
        from pickhero.ui.menu import MenuScreen

        def denied(self, *a, **k):
            raise PermissionError(5, "Zugriff verweigert")

        monkeypatch.setattr(Path, "mkdir", denied)
        menu = MenuScreen(tmp_path / "nope", config=Config())
        assert menu._files == []
        assert "Cannot read" in menu._reload_note

    def test_and_says_which_folder_and_why(self, monkeypatch, tmp_path):
        from pickhero.config import Config
        from pickhero.ui.menu import MenuScreen

        def denied(self, *a, **k):
            raise PermissionError(5, "Zugriff verweigert")

        monkeypatch.setattr(Path, "mkdir", denied)
        menu = MenuScreen(tmp_path / "downloads" / "songs", config=Config())
        assert "songs" in menu._reload_note
        assert "Zugriff verweigert" in menu._reload_note


class TestStarringASongWhileFiltering:
    """*"Im Filter kann ich keine Favoriten setzen. Bitte Sh+M für Favorit
    und Str+M für kein Favorit."*

    The keys moved from what he asked for, for one concrete reason:
    **Shift+M is how a capital M is typed**, so a filter box where it means
    "favourite" cannot spell Metallica. A Ctrl combination produces no
    character at all and works mid-word -- the same lesson U2 taught the
    rename editor.

    And set/unset rather than toggle: while the box is open the note is the
    last thing being read, so a toggle means finding out afterwards which
    way it went. Two keys that SAY what they do can be pressed without
    looking.
    """

    def _menu(self, tmp_path, names=("AC-DC - Thunder", "Metallica - One")):
        from pickhero.config import Config
        from pickhero.ui.menu import MenuScreen
        for name in names:
            (tmp_path / f"{name}.gp5").write_bytes(b"x")
        config = Config()
        config.save = lambda: None
        screen = MenuScreen(tmp_path, config=config)
        screen.reload_files()
        return screen

    def _press(self, screen, key, mod=0, unicode=""):
        import pygame
        return screen.handle_event(pygame.event.Event(
            pygame.KEYDOWN, key=key, mod=mod, unicode=unicode))

    def test_ctrl_m_stars_the_selected_song(self, tmp_path):
        import pygame
        screen = self._menu(tmp_path)
        self._press(screen, pygame.K_m, mod=pygame.KMOD_LCTRL)
        assert screen._config.is_favourite("AC-DC - Thunder")

    def test_ctrl_shift_m_takes_the_star_off(self, tmp_path):
        import pygame
        screen = self._menu(tmp_path)
        screen._config.set_favourite("AC-DC - Thunder", True)
        self._press(screen, pygame.K_m,
                    mod=pygame.KMOD_LCTRL | pygame.KMOD_LSHIFT)
        assert not screen._config.is_favourite("AC-DC - Thunder")

    def test_both_work_with_the_filter_box_open(self, tmp_path):
        """Which is the whole request."""
        import pygame
        screen = self._menu(tmp_path)
        self._press(screen, pygame.K_f, unicode="f")
        assert screen._search_active
        self._press(screen, pygame.K_m, mod=pygame.KMOD_LCTRL)
        assert screen._config.is_favourite("AC-DC - Thunder")
        assert screen._search_active, "the filter was closed by starring"

    def test_a_capital_m_can_still_be_typed(self, tmp_path):
        """The reason the keys are not the ones he named. A filter box that
        cannot spell Metallica is not a filter box."""
        import pygame
        screen = self._menu(tmp_path)
        self._press(screen, pygame.K_f, unicode="f")
        screen._search_text = ""
        for key, ch in ((pygame.K_m, "M"), (pygame.K_e, "e"),
                        (pygame.K_t, "t")):
            self._press(screen, key, mod=pygame.KMOD_LSHIFT if ch.isupper()
                        else 0, unicode=ch)
        assert screen._search_text == "Met"
        assert not screen._config.is_favourite("AC-DC - Thunder")

    def test_pressing_it_twice_is_harmless(self, tmp_path):
        """A key that says what it does can be pressed without looking."""
        import pygame
        screen = self._menu(tmp_path)
        self._press(screen, pygame.K_m, mod=pygame.KMOD_LCTRL)
        self._press(screen, pygame.K_m, mod=pygame.KMOD_LCTRL)
        assert screen._config.is_favourite("AC-DC - Thunder")
        assert "Already a favourite" in screen._reload_note

    def test_and_unstarring_something_that_is_not_starred(self, tmp_path):
        import pygame
        screen = self._menu(tmp_path)
        self._press(screen, pygame.K_m,
                    mod=pygame.KMOD_LCTRL | pygame.KMOD_LSHIFT)
        assert "Not a favourite anyway" in screen._reload_note

    def test_plain_m_still_toggles(self, tmp_path):
        import pygame
        screen = self._menu(tmp_path)
        self._press(screen, pygame.K_m, unicode="m")
        assert screen._config.is_favourite("AC-DC - Thunder")
        self._press(screen, pygame.K_m, unicode="m")
        assert not screen._config.is_favourite("AC-DC - Thunder")

    def test_shift_m_still_filters(self, tmp_path):
        """It was not taken away, which is why Ctrl is used instead."""
        import pygame
        screen = self._menu(tmp_path)
        screen._config.set_favourite("AC-DC - Thunder", True)
        self._press(screen, pygame.K_m, mod=pygame.KMOD_LSHIFT)
        assert screen._favourites_only
        assert [p.stem for p in screen._display_files] == ["AC-DC - Thunder"]

    def test_starring_inside_the_favourites_filter_keeps_the_cursor_alive(
            self, tmp_path):
        """The song has just left the list it is being shown in."""
        import pygame
        screen = self._menu(tmp_path)
        screen._config.set_favourite("AC-DC - Thunder", True)
        self._press(screen, pygame.K_m, mod=pygame.KMOD_LSHIFT)
        self._press(screen, pygame.K_m,
                    mod=pygame.KMOD_LCTRL | pygame.KMOD_LSHIFT)
        assert screen._display_files == []
        assert screen._selected_path() is None       # and no crash

    def test_the_rename_editor_still_owns_the_key(self, tmp_path):
        """A text box that owns the letters owns them all."""
        import pygame
        screen = self._menu(tmp_path)
        self._press(screen, pygame.K_r, unicode="r")
        self._press(screen, pygame.K_m, mod=pygame.KMOD_LCTRL)
        assert not screen._config.is_favourite("AC-DC - Thunder")
        assert screen.is_renaming

    def test_the_hints_name_both_keys(self):
        import inspect
        from pickhero.ui import menu
        source = inspect.getsource(menu)
        searching = [line for line in source.splitlines()
                     if "Type to search" in line][0]
        assert "Ctrl+M: favourite" in searching, \
            "the one screen it was asked for does not mention it"
        assert "Ctrl+M / Ctrl+Shift+M" in source


def _wheel(y):
    return pygame.event.Event(pygame.MOUSEWHEEL, y=y, x=0, flipped=False)


class TestTheMouseWheel:
    """*"Songuebersicht: Koennen wir scrollen mit Mausrad erlauben?"*"""

    def _many(self, songs):
        for i in range(40):
            (songs / f"song{i:02d}.gp5").write_bytes(b"x")
        return MenuScreen(songs, config=Config())

    def test_a_notch_down_moves_the_cursor(self, songs):
        menu = self._many(songs)
        menu.handle_event(_wheel(-1))
        assert menu._selected == 3          # WHEEL_ROWS

    def test_and_back_up_again(self, songs):
        menu = self._many(songs)
        menu.handle_event(_wheel(-3))
        menu.handle_event(_wheel(+3))
        assert menu._selected == 0

    def test_it_stops_at_both_ends(self, songs):
        menu = self._many(songs)
        for _ in range(50):
            menu.handle_event(_wheel(-1))
        assert menu._selected == len(menu._display_files) - 1
        for _ in range(50):
            menu.handle_event(_wheel(+1))
        assert menu._selected == 0

    def test_it_moves_the_cursor_rather_than_a_view_of_its_own(self, songs):
        # The scroll offset is derived from the selection on every frame, so
        # a wheel that only moved the view would be dragged straight back.
        menu = self._many(songs)
        for _ in range(4):
            menu.handle_event(_wheel(-1))
        pygame.init()
        pygame.display.set_mode((1280, 800))
        menu.render(pygame.display.get_surface())
        assert menu._scroll_offset <= menu._selected
        assert menu._selected < menu._scroll_offset + 18
        pygame.display.quit()

    def test_it_works_while_the_search_box_is_open(self, songs):
        # Finding a song and browsing what the filter left are the same job.
        menu = self._many(songs)
        menu.handle_event(_key(pygame.K_f))
        menu.handle_event(_wheel(-1))
        assert menu._selected == 3

    def test_it_does_nothing_on_an_empty_folder(self, tmp_path):
        menu = MenuScreen(tmp_path, config=Config())
        menu.handle_event(_wheel(-1))
        assert menu._selected == 0


class TestGTunesAndCCalibrates:
    """The player's own naming -- "G for Tune and C for Calibrate". One key
    per action, so the footer names one way to each and the tuner no longer
    answers to two letters.
    """

    def _app(self, tmp_path):
        import pygame
        from pickhero.config import Config
        from pickhero.ui.app import App
        from pickhero.ui.menu import MenuScreen

        config = Config()
        config.songs_dir = str(tmp_path)
        app = App.__new__(App)
        app._config = config
        app._menu = MenuScreen(tmp_path, config=config)
        app._state = "menu"
        app._return_to = "menu"
        app._tuner_menu = None
        app._quit_armed = False
        app._held = set()
        went = []
        app._open_tuner = lambda came_from: went.append(("tuner", came_from))
        app._open_calibration = lambda came_from: went.append(
            ("calibration", came_from))
        return app, went, pygame

    def _press(self, app, pygame, key, mod=0, unicode=""):
        app._handle_menu_event(pygame.event.Event(
            pygame.KEYDOWN, key=key, mod=mod, unicode=unicode))

    def test_g_opens_the_tuner(self, tmp_path):
        app, went, pygame = self._app(tmp_path)
        self._press(app, pygame, pygame.K_g, unicode="g")
        assert went == [("tuner", "menu")]

    def test_c_opens_the_calibration(self, tmp_path):
        app, went, pygame = self._app(tmp_path)
        self._press(app, pygame, pygame.K_c, unicode="c")
        assert went == [("calibration", "menu")]

    def test_u_is_no_longer_a_second_way_to_the_tuner(self, tmp_path):
        app, went, pygame = self._app(tmp_path)
        self._press(app, pygame, pygame.K_u, unicode="u")
        assert went == []

    def test_ctrl_c_is_still_copy_and_not_the_calibration(self, tmp_path):
        """A modified key reaches the App's own handler first, so the one
        plain letter this took over must not have taken Ctrl+C with it."""
        from pickhero.ui.app import App

        app, went, pygame = self._app(tmp_path)
        pygame.init()
        copied = []
        app._copy_screen = lambda: copied.append(True)
        pygame.event.post(pygame.event.Event(
            pygame.KEYDOWN, key=pygame.K_c, mod=pygame.KMOD_LCTRL,
            unicode=""))
        App._process_events(app, pygame.Surface((10, 10)))
        assert copied == [True]
        assert went == []

    def test_neither_fires_while_something_is_being_typed(self, tmp_path):
        """Both are plain letters, so the search box and the rename editor
        own them -- which is what `is_typing` is for."""
        app, went, pygame = self._app(tmp_path)
        app._menu.handle_event(pygame.event.Event(
            pygame.KEYDOWN, key=pygame.K_f, unicode="f", mod=0))
        assert app._menu.is_searching
        for key, ch in ((pygame.K_g, "g"), (pygame.K_c, "c")):
            self._press(app, pygame, key, unicode=ch)
        assert went == []
        assert app._menu._search_text == "gc"

    def test_the_footer_names_both_and_names_them_once(self, tmp_path):
        """A key nobody can find is a key nobody presses -- and two letters
        for the tuner is what this change removes."""
        from pickhero.config import Config
        from pickhero.ui.menu import MenuScreen

        config = Config()
        config.songs_dir = str(tmp_path)
        text = MenuScreen(tmp_path, config=config)._hint_text()
        assert "G: tuner" in text
        assert "C: calibrate" in text
        assert "U: tuner" not in text
