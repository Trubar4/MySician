# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec file for PickHero.

Build with:  pyinstaller pickhero.spec --noconfirm
Output:      dist/MySician.exe  (single-file, windowed)
"""

import glob
import os
import sys

from PyInstaller.utils.hooks import (
    collect_data_files,
    collect_dynamic_libs,
)

block_cipher = None

# ── Data files ──────────────────────────────────────────────────────────────
# sounddevice bundles the PortAudio shared library as package data.
# certifi provides the CA certificate bundle needed for HTTPS downloads
# (Songsterr search/download via urllib).
datas = []
datas += collect_data_files("sounddevice")
datas += collect_data_files("certifi")
# verovio ships ~20 MB of engraving data -- the music fonts and the schemas.
# Without them the toolkit imports and then renders nothing, which is the
# failure mode this project has learnt to check for rather than assume: a
# feature that only works in the development tree is a feature the player
# does not have.
datas += collect_data_files("verovio")
# The build stamp, written by build.bat just before this runs. Without it in
# the bundle the EXE cannot say which version it is, and "is it fixed" and
# "did it reach the machine" become the same question.
if os.path.exists(os.path.join("pickhero", "_build_stamp.txt")):
    datas += [(os.path.join("pickhero", "_build_stamp.txt"), "pickhero")]
# resvg rasterises the engraving. SDL's own SVG loader accepts verovio's
# output and draws 20 pixels of it, which is why this is here at all -- and
# it is resvg rather than cairosvg because cairosvg needs a cairo the Windows
# build has not got. It is one self-contained extension with no data files.

# ── Native binaries / C extensions ──────────────────────────────────────────
# aubio  — C pitch/onset detection library
# pygame — SDL2 + mixer + image + font shared libraries
# numpy  — C core (multiarray, umath, etc.) — sometimes missed by analysis
binaries = []
binaries += collect_dynamic_libs("aubio")
binaries += collect_dynamic_libs("pygame")
binaries += collect_dynamic_libs("numpy")
# verovio is a 17 MB abi3 extension beside a thin Python wrapper, and every
# import of it in this app is inside a function -- which is how it came to be
# missing from the EXE while the build and its own check both passed. Both
# halves are named explicitly rather than left to the import graph.
binaries += collect_dynamic_libs("verovio")
binaries += collect_dynamic_libs("resvg_py")

# ffmpeg, IF somebody put one in tools/ on purpose. Nothing fetches it any
# more: an ffmpeg.exe is 37 MB of this bundle -- it took the EXE from 43 to
# 80 MB the one week a build did fetch it -- and it serves one feature that
# does not currently work, since YouTube's bot check killed the audio half
# of the download and the recording is picked by hand. The app finds an
# ffmpeg.exe dropped BESIDE MySician.exe with no rebuild at all
# (`youtube._search_folders`), which is what the download screen already
# tells the player to do. `python tools/fetch_ffmpeg.py` before PyInstaller
# is the deliberate way to have one in here.
for _ffmpeg in glob.glob(os.path.join("tools", "ffmpeg*")):
    binaries.append((_ffmpeg, "."))

# ── VC++ Runtime ────────────────────────────────────────────────────────────
# Bundle the Visual C++ runtime so the exe works on machines without it.
# Python ships these DLLs in its install directory.
_python_dir = os.path.dirname(sys.executable)
for _pattern in ("vcruntime*.dll", "msvcp*.dll"):
    for _dll in glob.glob(os.path.join(_python_dir, _pattern)):
        binaries.append((_dll, "."))

# ── Deliberately NOT bundled ────────────────────────────────────────────────
# Third-party packages reached only from inside a function AND left out on
# purpose. `tests/test_spec.py` requires every such package to be in one of
# the two lists, so leaving one out is a decision that has to be written
# down rather than an omission -- which is how ffmpeg came to be missing
# from a build that passed, and how the beat tracker nearly did.
#
# The app has to work without each of these: an optional dependency may
# never become a hard one. Each names what is missing when it is absent.
NOT_BUNDLED = [
    # The Signalsmith time-stretch engine. Measured against the app's own
    # WSOLA with `tools/check_timestretch.py --engine both`, nothing
    # separates them on pitch, time or length by more than the measurement's
    # own precision, and WSOLA builds 1.6x faster -- so which one is
    # preferable is a question for ears, and until that has been answered on
    # a real pair of speakers the .exe ships with the engine this project
    # measured and shipped for a year. It is in
    # requirements.txt, so a checkout has it and both of the player's
    # laptops can A/B it with Shift+X; an .exe without it says so in one
    # sentence and stays on WSOLA.
    "python_stretch",
]

# ── Analysis ────────────────────────────────────────────────────────────────
a = Analysis(
    ["pickhero/main.py"],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=[
        # Audio capture & detection
        "aubio",
        "numpy",
        "sounddevice",
        # UI
        "pygame",
        "pygame.midi",
        # Tab loading — the pip package is "pyguitarpro", but the import is "guitarpro"
        "guitarpro",
        # SSL certs for urllib HTTPS requests (Songsterr downloader)
        "certifi",
        # The audio half of the Songsterr download. Imported inside the
        # function that uses it, so nothing in the static graph reaches it --
        # the same way verovio came to be missing from a build that passed.
        "yt_dlp",
        # Engraving. Imported lazily everywhere it is used, so nothing in the
        # static import graph reaches it.
        "verovio",
        "resvg_py",
        # The downbeat tracker behind the per-bar sync map. Its own imports
        # are lazy too (`madmom_infer.features.downbeats` is reached inside
        # `track`), so the submodules are named as well -- and unlike ffmpeg
        # there is nothing a player can drop beside the .exe to repair a
        # build that shipped without it.
        "madmom_infer",
        "madmom_infer.models",
        "madmom_infer.features.downbeats",
        # The three scipy subpackages it really reaches, read off its own
        # source rather than guessed -- the first version of this named
        # `scipy.signal`, which it does not use at all. `scipy.ndimage` is
        # in the spectrogram, `scipy.fft` in the STFT and `scipy.special`
        # in the network's sigmoid.
        "scipy.ndimage",
        "scipy.fft",
        "scipy.special",
        "pickhero.played",
        "pickhero.audio.take",
        "pickhero.audio.softsynth",
        "pickhero.ui.tab_view",
        "pickhero.tabs.musicxml",
        # Imported inside the functions that use them, so nothing in the
        # static graph reaches them -- the same way verovio came to be
        # missing from a build that passed. The import key (Ctrl+I) is the
        # one feature that exists FOR the .exe-only laptop, so it failing
        # there and nowhere else would be the worst possible place for it.
        "pickhero.transfer",
        "pickhero.ui.filepick",
        "pickhero.ui.clipboard",
        "pickhero.tabs.sidecar",
        "pickhero.tabs.remove",
        # The rest of the lazily-imported half, found by reading the tree
        # rather than by remembering: tests/test_spec.py fails when a
        # pickhero module that is only ever imported inside a function is
        # not named here.
        "pickhero.audio.autosync",
        "pickhero.audio.barsync",
        "pickhero.audio.downbeats",
        "pickhero.build_info",
        "pickhero.recommendations",
        "pickhero.run_log",
        "pickhero.tabs.merge",
        "pickhero.tabs.simplify",
        "pickhero.tabs.youtube",
        "pickhero.ui.chord_view",
        "pickhero.ui.macos",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name="MySician",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
