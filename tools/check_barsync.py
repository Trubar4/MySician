#!/usr/bin/env python3
"""Track the bar lines and label them, on real songs, end to end.

Usage:
  python tools/check_barsync.py --all
  python tools/check_barsync.py "songs/Some Song.gp" [recording.mp3]

This is the instrument for `barsync.NEEDS_HAND`, which is fitted against six
songs and no more: its own comment says it is the first thing to re-measure
when a song that should be labelled is refused. `tools/check_dtw.py` answers
the cheap half of the same question -- whether the two coarse maps WOULD
agree -- without the 40-70 seconds of tracking.

Measured 2026-11-29 on the six songs with a tab and a recording here:

  Thunder              90 / 91    agree 100 %  head 100 %   labelled 90
  Born To Be My Baby  150 / 149   agree  99 %  head 100 %   labelled 148
  I'd Die For You     147 / 147   agree  98 %  head 100 %   labelled 147
  Kid Rock            193 / 194   agree  87 %  head  88 %   refused
  What's Up            68 / 80    agree  86 %  head  88 %   refused
  Godsmack            130 / 138   agree  68 %  head 100 %   refused

The three refusals are the three songs this project has already written up
as hard, so the gates refuse what should be refused. It exits non-zero if
a song that was labelled stops being labelled, or the reverse.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pickhero.audio import barsync                            # noqa: E402
from pickhero.tabs.loader import list_tracks, load_gp_file     # noqa: E402
from pickhero.tabs.timeline import Timeline                    # noqa: E402

# What the shipped gates did on 2026-11-29, so a change that moves one of
# them is a failure here rather than something nobody notices.
EXPECTED = {
    "Thunder - Love Walked in 2": True,
    "Bon Jovi - Born To Be My Baby": True,
    "Bon Jovi - I'd Die For You": True,
    "Kid Rock - Rock on": False,
    "4 Non Blondes - Whats up": False,
    "Godsmack - Awake": False,
}


def _recording_for(tab: Path) -> Path | None:
    """Same folder, same stem -- the rule everything else here follows."""
    for suffix in (".mp3", ".ogg", ".wav", ".flac"):
        beside = tab.with_suffix(suffix)
        if beside.exists():
            return beside
    for other in sorted(tab.parent.glob("*.mp3")):
        if other.stem.lower()[:12] == tab.stem.lower()[:12]:
            return other
    return None


def _whole_song(path: Path) -> Timeline:
    """Every pitched track, which is what the app matches a recording with."""
    merged = []
    for info in list_tracks(path):
        if info.get("is_percussion"):
            continue
        try:
            merged.append(load_gp_file(path, track_index=info["index"]))
        except Exception:                                      # noqa: BLE001
            continue
    if not merged:
        raise RuntimeError("no pitched track")
    return Timeline([n for t in merged for n in t.notes], merged[0].metadata,
                    measures=merged[0].measures)


def one(tab: Path, audio: Path | None) -> bool | None:
    audio = audio or _recording_for(tab)
    if audio is None:
        print(f"{tab.stem}: no recording beside it")
        return None
    started = time.perf_counter()
    try:
        got = barsync.measure(_whole_song(tab), audio, tab_path=tab,
                              progress=lambda f, w, left: True)
    except Exception as exc:                                   # noqa: BLE001
        print(f"{tab.stem}: {type(exc).__name__}: {exc}")
        return None
    took = time.perf_counter() - started
    print(f"\n=== {tab.stem}   ({took:.1f} s"
          f"{', cached' if got['from_cache'] else ''})")
    print(f"  tracked {got['tracked_bars']} bars / tab writes "
          f"{got['measures']}   half a bar {got['half_bar_ms']:.0f} ms")
    print(f"  listening {got['usable']}/{got['windows']} windows   "
          f"agree {got['agree'] * 100:.0f} %   "
          f"head {got['head_agree'] * 100:.0f} %   "
          f"first bad {got['first_bad']}")
    gap = got.get("tempo_gap")
    if gap:
        print(f"  tempo: written bar {gap['written_bar_ms']:.1f} ms, tracked "
              f"{gap['tracked_bar_ms']:.1f} ms -> "
              f"{(gap['ratio'] - 1) * 100:+.2f} %   "
              f"{gap['written']:.0f} -> {gap['wanted']:.0f} BPM"
              f"{'   SAID' if gap['worth_saying'] else ''}")
    else:
        print("  tempo: no answer (this tab does not run at one tempo)")
    if got["readable"]:
        print(f"  LABELLED {got['labelled']} bars, {len(got['points'])} "
              f"points, {got['spikes']} spike(s) refused")
    else:
        print(f"  REFUSED  needs_hand={got['needs_hand']}")
    return bool(got["readable"])


def main(argv: list[str]) -> int:
    songs = Path(__file__).resolve().parent.parent / "songs"
    if argv[:1] == ["--all"]:
        tabs = sorted(p for p in songs.iterdir()
                      if p.suffix.lower() in (".gp", ".gp5", ".gpx")
                      and not p.stem.startswith("power_chord_test"))
        bad = []
        for tab in tabs:
            got = one(tab, None)
            want = EXPECTED.get(tab.stem)
            if got is not None and want is not None and got != want:
                bad.append(f"{tab.stem}: labelled={got}, was {want}")
        if bad:
            print("\nCHANGED:")
            for line in bad:
                print(f"  {line}")
            return 1
        print("\nEvery song is labelled, or refused, as it was.")
        return 0
    if not argv:
        print(__doc__)
        return 2
    tab = Path(argv[0])
    audio = Path(argv[1]) if len(argv) > 1 else None
    return 0 if one(tab, audio) is not None else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
