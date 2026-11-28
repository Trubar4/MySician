#!/usr/bin/env python3
"""Would this song's bars be labelled the same way by two different maps?

Usage:
  python tools/check_dtw.py "songs/Some Song.gp" [recording.mp3]
  python tools/check_dtw.py --all

The labelling is the one thing the downbeat tracker cannot answer for
itself: a whole-bar shift is absorbed by the fitted constant, so no line fit
can recover which tracked downbeat is the tab's first bar. Two independent
coarse maps CAN -- where they agree, the labelling is taken; where they do
not, the song needs one hand anchor, and this is what says which.

It also prints the two maps head to head against the listening's own
consensus, which FAVOURS THE LISTENING by construction: the truth is made of
the listening's own windows. That is the circularity, and it is printed as
what it is rather than as a score.

Not a verdict on which map is better -- see the measurement in
pickhero/audio/dtw.py, which settles that: the listening wins the median on
every song by a factor of five to twenty, and wins the one referee from
outside the chroma machinery too.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pickhero.audio import autosync, dtw                      # noqa: E402
from pickhero.audio.syncmap import SyncMap                    # noqa: E402

# How much of the song the two maps have to agree about before the labelling
# of the LATER bars can be taken from either of them. Reasoned rather than
# fitted, and there is nothing yet to fit it against: the labelling it
# protects is not built. Measured on the six songs here the shares are 100,
# 99, 98, 88, 87 and 67 %, so anything from about 0.7 to 0.95 separates the
# same songs -- which is a plateau rather than a knife edge, and the reason
# this is a printed number beside the verdict rather than only a verdict.
# What really decides is `head_agree`, because the opening bars are what an
# anchor rests on.
NEEDS_HAND = 0.90


def _recording_for(tab: Path) -> Path | None:
    for suffix in (".mp3", ".ogg", ".wav", ".flac"):
        beside = tab.with_suffix(suffix)
        if beside.exists():
            return beside
    # Same folder, same stem is the rule everything else here follows, but
    # the tab's own name may differ from the recording's by more than the
    # extension, so fall back to the closest stem in the folder.
    for other in sorted(tab.parent.glob("*.mp3")):
        if other.stem.lower()[:12] == tab.stem.lower()[:12]:
            return other
    return None


def one(tab: Path, audio: Path | None) -> dict | None:
    audio = audio or _recording_for(tab)
    if audio is None or not audio.exists():
        print(f"{tab.name}: no recording beside it")
        return None
    from pickhero.tabs.loader import load_gp_file

    samples, rate = autosync.decode(audio)
    rec, fps = autosync.chroma_of_audio(samples, rate)
    tab_chroma = autosync.chroma_of_tab_file(tab, fps)
    if len(tab_chroma) == 0 or len(rec) == 0:
        print(f"{tab.name}: nothing to compare")
        return None

    rows = autosync.drift_curve(tab_chroma, rec, fps)
    points = autosync.points_from_rows(rows)
    listen = SyncMap(points) if len(points) >= 2 else None
    found = dtw.map_of(tab_chroma, rec, fps)
    walked = SyncMap(dtw.points_of(found), made=True)

    timeline = load_gp_file(tab)
    bars = [m.start_ms for m in timeline.measures]
    half = dtw.half_bar_ms(bars)
    if listen is None:
        print(f"{tab.name}: the listening read nothing -- "
              f"no second opinion to compare against")
        return None
    how = dtw.agreement(bars, listen.recording_at, walked.recording_at, half)

    if how["head_agree"] < 1.0:
        verdict = ("the two maps disagree over the OPENING bars -- "
                   "this song needs one hand anchor")
    elif how["agree"] >= NEEDS_HAND:
        verdict = "the two maps agree -- the labelling can be taken"
    else:
        verdict = (f"the opening agrees, so the anchor is safe; "
                   f"{how['bad']} later bar(s) disagree and would be "
                   f"labelled by whichever map is trusted")
    print(f"\n{tab.name}")
    print(f"  recording          {audio.name}")
    print(f"  bars               {how['bars']}, half a bar is "
          f"{half:.0f} ms")
    print(f"  listening          {len(points)} points, "
          f"{len(autosync.usable_rows(rows))} of {len(rows)} windows usable")
    print(f"  dtw                {len(walked.points)} points")
    where = ("every bar" if how["first_bad"] < 0
             else f"first disagreement at bar {how['first_bad'] + 1}")
    print(f"  agree within half a bar  {how['agree'] * 100:.0f} %   "
          f"({where})")
    print(f"  opening {len(bars) and min(len(bars), dtw.HEAD_BARS)} bars  "
          f"{how['head_agree'] * 100:.0f} %   "
          f"median gap {how['median_ms']:.0f} ms, "
          f"worst {how['worst_ms']:.0f} ms")
    print(f"  -> {verdict}")
    return dict(song=tab.name, **how)


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    if argv[0] == "--all":
        songs = Path(__file__).resolve().parent.parent / "songs"
        tabs = sorted(p for p in songs.iterdir()
                      if p.suffix.lower() in (".gp", ".gp5", ".gpx", ".gp4",
                                              ".gp3"))
        out = [one(t, None) for t in tabs]
        done = [o for o in out if o]
        if done:
            hand = sum(1 for o in done if o["head_agree"] < 1.0)
            print(f"\n{len(done)} song(s) compared, {hand} need a hand "
                  f"anchor over the opening bars")
        return 0
    tab = Path(argv[0])
    audio = Path(argv[1]) if len(argv) > 1 else None
    return 0 if one(tab, audio) else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="replace")
    raise SystemExit(main(sys.argv[1:]))
