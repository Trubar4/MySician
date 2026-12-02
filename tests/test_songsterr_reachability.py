"""Four problems, one sentence, and the player sent to retype his query.

*"Die Songsterr Suche bringt auf Mac keine Ergebnisse."* The search answered
"No results found" -- which is also what it answers when the machine is
offline, when a proxy refuses, and when the HTTPS handshake cannot be
verified. For three of those, retyping the query cannot possibly help.

The commonest of them on macOS is not about this app at all: a python.org
build ships its own OpenSSL and looks for root certificates inside its own
framework rather than in the system keychain, and the file that puts them
there is installed by `Install Certificates.command`, which the installer
does not run. Until it is run, every HTTPS request from every Python program
on that machine fails verification.
"""

from __future__ import annotations

import ssl
import urllib.error
from pathlib import Path

import pygame
import pytest

from pickhero.tabs import downloader
from pickhero.ui.download_menu import DownloadMenuScreen


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.setattr(downloader, "last_error", "")


def _verify_error():
    exc = ssl.SSLCertVerificationError("unable to get local issuer")
    return urllib.error.URLError(exc)


class TestTheReasonIsReported:
    def test_a_failed_request_says_why(self, monkeypatch):
        def boom(url, timeout=10):
            raise urllib.error.URLError(OSError("Network is unreachable"))

        monkeypatch.setattr(downloader, "_urlopen", boom)
        assert downloader._fetch_json("https://x/y") is None
        assert "unreachable" in downloader.last_error

    def test_a_certificate_failure_is_named_as_itself(self, monkeypatch):
        """Not "URLError", which tells a player nothing. This is the one
        cause whose fix is a file already on their machine."""
        monkeypatch.setattr(downloader, "_urlopen",
                            lambda url, timeout=10: (_ for _ in ()).throw(
                                _verify_error()))
        downloader._fetch_json("https://x/y")
        assert "cannot verify HTTPS certificates" in downloader.last_error

    def test_an_http_code_is_the_code(self, monkeypatch):
        """HTTPError is a subclass of URLError and carries a `reason` of its
        own, so testing in the other order reports a 404 as a socket fault."""
        exc = urllib.error.HTTPError("u", 503, "nope", None, None)
        monkeypatch.setattr(downloader, "_urlopen",
                            lambda url, timeout=10: (_ for _ in ()).throw(exc))
        downloader._fetch_json("https://x/y")
        # The status, not a socket name. The WORDING moved to
        # `songsterr.status_reason`, so what is asserted is the property:
        # a code nobody wrote a sentence for still names itself.
        assert "503" in downloader.last_error
        assert "URLError" not in downloader.last_error

    def test_a_reply_that_is_not_json_is_its_own_problem(self, monkeypatch):
        monkeypatch.setattr(downloader, "_urlopen",
                            lambda url, timeout=10: b"<html>")
        assert downloader._fetch_json("https://x/y") is None
        assert "not JSON" in downloader.last_error

    def test_and_a_good_reply_clears_it(self, monkeypatch):
        """Or a successful search would report the last failure for ever."""
        monkeypatch.setattr(downloader, "last_error", "something old")
        monkeypatch.setattr(downloader, "_urlopen",
                            lambda url, timeout=10: b'{"a": 1}')
        assert downloader._fetch_json("https://x/y") == {"a": 1}
        assert downloader.last_error == ""


class TestTheTrustStore:
    def test_a_working_store_asks_for_no_fix(self):
        """This machine has one, so this is also the control: the advice
        must not appear where there is nothing wrong."""
        if downloader._no_trust_store():
            pytest.skip("this Python has no trust store either")
        assert downloader.trust_store_fix() == ()

    def test_and_the_context_is_left_alone(self):
        """A FALLBACK, never an override. Where the system store works it is
        used, so this cannot weaken a machine that was already fine."""
        if downloader._no_trust_store():
            pytest.skip("this Python has no trust store either")
        assert downloader._ssl_context() is None

    def test_verification_is_never_switched_off(self):
        """A search is not worth a connection nobody checked."""
        import inspect
        source = inspect.getsource(downloader)
        assert "CERT_NONE" not in source
        assert "_create_unverified" not in source
        assert "check_hostname = False" not in source

    def test_an_empty_store_names_the_macos_script_with_this_version(
            self, monkeypatch):
        """A path to copy rather than a thing to go and look for -- and the
        version is this process's own, because 3.12's script is in a folder
        named 3.12."""
        monkeypatch.setattr(downloader, "_no_trust_store", lambda: True)
        monkeypatch.setattr(downloader.sys, "platform", "darwin")
        said = " ".join(downloader.trust_store_fix())
        assert "Install Certificates.command" in said
        assert "%d.%d" % downloader.sys.version_info[:2] in said

    def test_and_says_something_else_everywhere_else(self, monkeypatch):
        """macOS advice printed on Windows is advice nobody can act on, which
        this project has already shipped once for ffmpeg."""
        monkeypatch.setattr(downloader, "_no_trust_store", lambda: True)
        monkeypatch.setattr(downloader.sys, "platform", "win32")
        said = " ".join(downloader.trust_store_fix())
        assert "Install Certificates" not in said
        assert "certifi" in said

    def test_the_fix_names_no_placeholder_in_brackets(self, monkeypatch):
        """A `<soundfont>.sf2` is what zsh answers with "no such file", and
        the player ran that line verbatim, as anybody would."""
        monkeypatch.setattr(downloader, "_no_trust_store", lambda: True)
        for platform in ("darwin", "win32"):
            monkeypatch.setattr(downloader.sys, "platform", platform)
            said = " ".join(downloader.trust_store_fix())
            assert "<" not in said and ">" not in said, platform


class TestTheScreenSaysIt:
    def _searched(self, monkeypatch, results, reason="", tmp_path=None):
        monkeypatch.setattr("pickhero.ui.download_menu.find",
                            lambda q, *a, **k: list(results))
        monkeypatch.setattr(downloader, "last_error", reason)
        menu = DownloadMenuScreen(tmp_path or Path("."))
        menu._query = "nirvana"
        # What ENTER does, which is the only route to `_do_search`: the
        # state is set before the thread starts, and a failed search leaves
        # it where it was. Without this the status is never rendered at all
        # and the drawing test passes on anything.
        menu._searching = True
        menu._state = "status"
        menu._do_search()
        return menu

    def test_a_network_failure_is_not_reported_as_no_results(self,
                                                             monkeypatch):
        menu = self._searched(monkeypatch, [], reason="URLError: offline")
        assert "Could not reach Songsterr" in menu._status_msg
        assert "offline" in menu._status_msg

    def test_but_songsterr_really_having_nothing_still_says_so(self,
                                                               monkeypatch):
        """The sentence is kept for the case it was written for."""
        menu = self._searched(monkeypatch, [], reason="")
        assert "No results found" in menu._status_msg

    def test_the_fix_is_under_it_and_is_not_a_newline(self, monkeypatch):
        """`Font.render` is single-line: a "\\n" is a box, not a break. So
        the lines are a LIST, drawn wrapped the way `_render_done` already
        draws its notes."""
        monkeypatch.setattr(downloader, "_no_trust_store", lambda: True)
        monkeypatch.setattr(downloader.sys, "platform", "darwin")
        menu = self._searched(monkeypatch, [],
                              reason="cannot verify HTTPS certificates")
        assert "\n" not in menu._status_msg
        assert any("Install Certificates.command" in line
                   for line in menu._status_notes)

    def test_ctrl_c_copies_the_fix_and_not_just_the_headline(self,
                                                             monkeypatch):
        """It is the one line worth sending, and the player was reading this
        kind of thing off a photograph of his monitor."""
        monkeypatch.setattr(downloader, "_no_trust_store", lambda: True)
        monkeypatch.setattr(downloader.sys, "platform", "darwin")
        menu = self._searched(monkeypatch, [], reason="cannot verify")
        assert "Install Certificates.command" in menu.copy_text()

    def test_a_later_search_does_not_keep_the_old_lines(self, monkeypatch):
        """Stale news standing under a fresh message is a fault this project
        has shipped for the MP3 offset already."""
        monkeypatch.setattr(downloader, "_no_trust_store", lambda: True)
        monkeypatch.setattr(downloader.sys, "platform", "darwin")
        menu = self._searched(monkeypatch, [], reason="cannot verify")
        assert menu._status_notes
        monkeypatch.setattr(downloader, "_no_trust_store", lambda: False)
        monkeypatch.setattr(downloader, "last_error", "")
        menu._query = "something else"
        menu._do_search()
        assert not any("Install Certificates" in line
                       for line in menu._status_notes)

    def test_the_lines_really_reach_the_screen(self, monkeypatch):
        """A sentence nothing blits is a feature that ships doing nothing,
        which this project has now shipped five times."""
        pygame.init()
        pygame.display.set_mode((900, 600))
        monkeypatch.setattr(downloader, "_no_trust_store", lambda: True)
        monkeypatch.setattr(downloader.sys, "platform", "darwin")
        menu = self._searched(monkeypatch, [], reason="cannot verify")
        with_lines = pygame.Surface((900, 600))
        menu.render(with_lines)
        menu._status_notes = []
        without = pygame.Surface((900, 600))
        menu.render(without)
        assert pygame.image.tostring(with_lines, "RGB") != \
            pygame.image.tostring(without, "RGB")


class TestADiagnosticRunsWithoutATabParser:
    """The same fault one layer down, and the player met this one first.

    `tools/songsterr_fields.py` prints every key of every Songsterr reply --
    a pure network diagnostic, for the machine that cannot reach them. On his
    Mac it answered `ModuleNotFoundError: No module named 'guitarpro'`,
    because `pickhero/tabs/__init__.py` imported the GP loader eagerly and
    `downloader` imported one CONSTANT from it. So a tool whose whole subject
    is the network refused to run for want of a tab parser, in exactly the
    case where somebody reaches for it.

    Run in a subprocess, because by the time a test runs `guitarpro` is long
    since in `sys.modules` and re-importing it proves nothing.
    """

    #: Refuse guitarpro the way a machine without it does, then import.
    BLOCK = """
import sys
sys.path.insert(0, {root!r})


class Refuse:
    def find_module(self, name, path=None):
        return self if name.split(".")[0] == "guitarpro" else None

    def load_module(self, name):
        raise ImportError("No module named 'guitarpro'")


sys.meta_path.insert(0, Refuse())
{body}
print("ok")
"""

    def _run(self, body: str):
        import subprocess
        import sys as _sys
        root = str(Path(__file__).resolve().parent.parent)
        return subprocess.run(
            [_sys.executable, "-c", self.BLOCK.format(root=root, body=body)],
            capture_output=True, text=True, timeout=120)

    def test_guitarpro_really_is_refused(self):
        """Without this the whole class passes on a machine that has it."""
        done = self._run("import guitarpro")
        assert done.returncode != 0
        assert "guitarpro" in done.stderr

    @pytest.mark.parametrize("module", [
        "pickhero.tabs",
        "pickhero.tabs.timeline",
        "pickhero.tabs.songsterr",
        "pickhero.tabs.downloader",
    ])
    def test_the_network_modules_import(self, module):
        done = self._run(f"import {module}")
        assert done.returncode == 0, done.stderr
        assert done.stdout.strip().endswith("ok")

    def test_the_tool_itself_gets_past_its_imports(self):
        """What the player actually ran. It may fail at the NETWORK -- that
        is the machine's answer and the tool's subject -- but it may not fail
        for want of a parser it never uses."""
        done = self._run(
            "import importlib.util as u\n"
            "spec = u.spec_from_file_location('sf', "
            f"{str(Path(__file__).resolve().parent.parent / 'tools' / 'songsterr_fields.py')!r})\n"
            "mod = u.module_from_spec(spec)\n"
            "spec.loader.exec_module(mod)\n")
        assert done.returncode == 0, done.stderr

    def test_the_loader_still_needs_it(self):
        """The lazy import is not a way to open a tab without a parser. A
        name that answers anyway would be answering with nothing."""
        done = self._run("import pickhero.tabs as t\nt.load_gp_file")
        assert done.returncode != 0
        assert "guitarpro" in done.stderr

    def test_and_the_names_are_still_there(self):
        """PEP 562 only runs for a name the module does not have, so a typo
        in the tuple would make a public name silently vanish."""
        from pickhero import tabs
        for name in tabs.__all__:
            assert getattr(tabs, name) is not None


class TestAStatusCodeSaysWhatItMeans:
    """`403` is a number, and the screen it reaches is read by somebody who
    is not a developer -- so it sent the player to press the key again,
    which is the one thing that cannot help. Songsterr's own reply says it
    in words; the app says the same thing and names the route that is left.
    """

    def test_a_403_names_the_reason_and_not_the_number_alone(self):
        from pickhero.tabs.songsterr import status_reason

        said = status_reason(403)
        assert "songsterr.com" in said
        assert "licensed" in said
        # The number alone is what was there before.
        assert said != "Songsterr answered 403"

    def test_it_does_not_tell_the_player_to_try_again(self):
        """Retrying is what their reply asks nobody to do, and it is the
        one action a bare status code invites."""
        from pickhero.tabs.songsterr import status_reason

        said = status_reason(403).lower()
        for word in ("again", "retry", "once more"):
            assert word not in said, word

    def test_a_404_is_a_different_sentence(self):
        from pickhero.tabs.songsterr import status_reason

        assert status_reason(404) != status_reason(403)
        assert "404" in status_reason(404)

    def test_a_status_nobody_wrote_a_sentence_for_still_says_the_number(self):
        from pickhero.tabs.songsterr import status_reason

        assert "500" in status_reason(500)

    def test_the_bar_map_path_says_it(self):
        """`_get` raises NotFound, and `grab_song` prints that straight on
        the download screen."""
        import urllib.error
        from pickhero.tabs import songsterr

        def refuse(*a, **k):
            raise urllib.error.HTTPError(
                "https://www.songsterr.com/api/meta/1", 403, "Forbidden",
                {}, None)

        real = songsterr.urllib.request.urlopen
        songsterr.urllib.request.urlopen = refuse
        try:
            try:
                songsterr.fetch_meta(1)
            except songsterr.NotFound as exc:
                assert "songsterr.com" in str(exc)
            else:
                raise AssertionError("fetch_meta did not refuse")
        finally:
            songsterr.urllib.request.urlopen = real

    def test_and_the_SEARCH_says_the_same_sentence(self):
        """Two copies of this is how one of them comes to send the player
        somewhere else -- `_reason` reads the one implementation."""
        import urllib.error
        from pickhero.tabs import downloader, songsterr

        exc = urllib.error.HTTPError(
            "https://www.songsterr.com/api/songs", 403, "Forbidden", {}, None)
        assert downloader._reason(exc) == songsterr.status_reason(403)
