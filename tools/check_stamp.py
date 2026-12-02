"""Is a chord still stamped earlier than a single note?

`AudioCapture` stamps a strike from its own attack (`attack_start`) rather
than from the hop aubio's onset fired on, because that hop is one hop after a
strum and three or four after a single note. This is the measurement that
found it and the control that has to keep holding.

Usage:
    python tools/check_stamp.py
    python tools/check_stamp.py --env-win 16      # question the constant
    python tools/check_stamp.py --raw             # the onset hop, uncorrected

**The reference here is deliberately not the shipped estimator.** Checking the
correction with the rule that produced it would only say the rule agrees with
itself -- the twelfth measurement in this project to go wrong that way. Two
independent readings of the attack are used instead, both level crossings
rather than a walk:

    rel5   the envelope reaches 5 % of the way from the pre-attack level to
           the attack's peak. Biased: a strum's peak is larger, so the same
           fraction is a higher absolute level and is crossed later, which
           reads as "the chord was stamped earlier" with no detector involved.
    abs12  the envelope reaches 12 dB over the pre-attack level. Blind to how
           loud the attack ends up being, so it carries no such bias.

`moved` is how far the stamp was pulled from the onset hop, over the strikes
whose attack could be read at all. Single notes must
stay where they were: `STAMP_LATENCY_MS` is normalised to that population
because the timing report only ever measures it, so every `K` offset on every
machine was fitted against it. A strum is what moves.

Only isolated strikes are read (a gap of `GAP_MS` before, and never the first
of a file, so each has a real predecessor): a level crossing needs a
pre-attack level, and in a dense passage that is the note before.
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import wave
from collections import defaultdict
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pickhero.audio import input as audio_input
from pickhero.audio.input import RING_SECONDS, AudioCapture, _AudioRing
from pickhero.config import Config

HOP = 512
GAP_MS = 300.0
ENV_HOP_MS, ENV_WIN_MS = 0.5, 3.0

# Fitted on the takes below: the single-note population through the shipped
# estimator. The two groups must not part by more than this afterwards.
# Comfortably under the 23-27 ms the onset hop leaves (which is what --raw
# reads, and this control has to fail on) and over the 9 ms the corrected
# stamp leaves against the stricter of the two references. A record of
# 2026-11-30 with margin, not a fitted bound.
MAX_GAP_MS = 16.0

REFERENCE = ["20260814_160019", "20260821_114156",
             "20260823_134653", "20260823_141145"]
PLAY_ALONG = {
    "20261113_183934": "chord",
    "20261113_184013": "chord",
    "20261113_190742": "chord",
    "20261121_190952 Trans-Siberian Orchestra - Carol Of The Bells": "single",
    "20261122_154133 Trans-Siberian Orchestra - Carol Of The Bells": "single",
}


def read_mono(path: Path) -> tuple[np.ndarray, int]:
    with wave.open(str(path)) as handle:
        channels, rate = handle.getnchannels(), handle.getframerate()
        raw = handle.readframes(handle.getnframes())
    audio = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    if channels > 1:
        audio = audio.reshape(-1, channels)
        audio = audio[:, int(np.argmax((audio ** 2).sum(axis=0)))]
    return audio, rate


def strikes(audio: np.ndarray, rate: int) -> tuple[list, int, int]:
    """Every strike the real audio path produces, plus the correction counts."""
    config = Config()
    config.noise_gate_db = -80.0        # the gate is not what is measured here
    cap = AudioCapture(config)
    cap._sample_rate = rate
    cap.detector.sample_rate = rate
    cap.detector.reset()
    cap._onset_collector.reset()
    cap._ring = _AudioRing(int(rate * RING_SECONDS))
    out = []
    for i in range(0, len(audio) - HOP + 1, HOP):
        cap._audio_callback(audio[i:i + HOP].reshape(-1, 1), HOP, None, None)
        for strike in cap.get_notes():
            if strike.note.is_onset and strike.sample_pos is not None:
                out.append(strike)
        cap.get_strike_windows()
    return out, cap.stamps_corrected, cap.stamps_uncorrected


def envelope(audio: np.ndarray, rate: int) -> tuple[np.ndarray, int]:
    hop = max(1, int(ENV_HOP_MS / 1000.0 * rate))
    win = max(hop, int(ENV_WIN_MS / 1000.0 * rate))
    count = (len(audio) - win) // hop + 1
    idx = np.arange(count) * hop
    cumulative = np.concatenate(([0.0], np.cumsum(audio.astype(np.float64) ** 2)))
    return np.sqrt((cumulative[idx + win] - cumulative[idx]) / win), hop


def reference_attacks(env, hop, rate, onset_sample):
    """Where the attack began, by two readings that are not the shipped one."""
    def at(ms):
        return int(round((onset_sample + ms / 1000.0 * rate) / hop))
    low, pre, high = at(-80.0), at(-30.0), at(+60.0)
    if low < 0 or high >= len(env) or pre <= low:
        return None
    peak_i = at(-20.0) + int(np.argmax(env[at(-20.0):high]))
    peak, base = float(env[peak_i]), float(np.min(env[low:pre]))
    if peak <= base * 1.5:
        return None
    out = {}
    for name, level in (("rel5", base + 0.05 * (peak - base)),
                        ("abs12", base * 10.0 ** (12.0 / 20.0))):
        if level >= peak:
            return None
        j = peak_i
        while j > low and env[j] > level:
            j -= 1
        if j <= low:
            return None
        out[name] = j * hop * 1000.0 / rate
    return out


def group_of(take: dict) -> str | None:
    sizes = {len(shape) for shape in take.get("expected_midi") or []}
    if not sizes:
        return None
    if take.get("technique") == "palm_mute":
        return "palm-muted"
    return "single" if max(sizes) == 1 else "chord"


def walk(root: Path, raw: bool):
    rows = defaultdict(list)
    share = defaultdict(lambda: defaultdict(int))
    corrected = uncorrected = 0
    for session in REFERENCE:
        base = root / session
        if not (base / "manifest.json").exists():
            continue
        manifest = json.load(open(base / "manifest.json"))
        for take in manifest["takes"]:
            if take["id"].startswith("00_silence") or take.get("intentional_error"):
                continue
            group = group_of(take)
            if group is None:
                continue
            c, u = collect(base / take["file"], group, take["id"], rows,
                           raw, share)
            corrected += c
            uncorrected += u
    for session, group in PLAY_ALONG.items():
        base = root / session
        if not (base / "manifest.json").exists():
            continue
        manifest = json.load(open(base / "manifest.json"))
        for take in manifest.get("takes", []):
            c, u = collect(base / take["file"], group, session[:15], rows,
                           raw, share)
            corrected += c
            uncorrected += u
    return rows, corrected, uncorrected, share


def collect(path: Path, group: str, label: str, rows, raw: bool, share):
    """Rows for the readable strikes, and the correction share for ALL of them.

    Whether a strike was corrected is read off the stamp itself rather than
    from the capture's counters: those are per take, and the share has to be
    readable per gap -- a correction that fires on a sparse passage and
    abstains on a dense one would trade one bias for another.
    """
    if not path.exists():
        return 0, 0
    audio, rate = read_mono(path)
    found, corrected, uncorrected = strikes(audio, rate)
    env, hop = envelope(audio, rate)
    previous = None
    for strike in found:
        onset_ms = strike.sample_pos * 1000.0 / rate
        gap = None if previous is None else onset_ms - previous
        previous = onset_ms
        band = ("first" if gap is None else
                "dense" if gap < GAP_MS else "isolated")
        share[(group, band)][
            abs(strike.timestamp_ms - onset_ms) > 1e-6] += 1
        if gap is None or gap < GAP_MS:
            continue
        attacks = reference_attacks(env, hop, rate, strike.sample_pos)
        if attacks is None:
            continue
        stamp = onset_ms if raw else strike.timestamp_ms
        rows[group].append({"take": label, "gap": gap,
                            "moved": stamp - onset_ms,
                            **{k: stamp - v for k, v in attacks.items()}})
    return corrected, uncorrected


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", default="reference_recordings")
    parser.add_argument("--env-win", type=float, default=None,
                        help="question ATTACK_ENV_WIN_MS")
    parser.add_argument("--foot", type=float, default=None,
                        help="question ATTACK_FOOT_DB")
    parser.add_argument("--latency", type=float, default=None,
                        help="question STAMP_LATENCY_MS")
    parser.add_argument("--raw", action="store_true",
                        help="read the onset hop instead of the corrected stamp")
    args = parser.parse_args()
    if args.env_win is not None:
        audio_input.ATTACK_ENV_WIN_MS = args.env_win
    if args.foot is not None:
        audio_input.ATTACK_FOOT_DB = args.foot
    if args.latency is not None:
        audio_input.STAMP_LATENCY_MS = args.latency

    print(f"attack envelope window {audio_input.ATTACK_ENV_WIN_MS:.0f} ms, "
          f"foot {audio_input.ATTACK_FOOT_DB:.0f} dB, "
          f"stamp latency {audio_input.STAMP_LATENCY_MS:.1f} ms"
          + ("   [--raw: the onset hop]" if args.raw else ""))
    rows, corrected, uncorrected, share = walk(Path(args.root), args.raw)
    if not rows:
        print("no takes found")
        return 0
    total = corrected + uncorrected
    print(f"stamps read from their attack: {corrected} of {total} "
          f"({100.0 * corrected / total if total else 0.0:.0f} %)")
    print("  by group and by how far the strike before it was:")
    for group in ("single", "chord", "palm-muted"):
        parts = []
        for band in ("isolated", "dense", "first"):
            counts = share.get((group, band))
            if not counts:
                continue
            yes, no = counts.get(True, 0), counts.get(False, 0)
            if yes + no == 0:
                continue
            parts.append(f"{band} {100.0 * yes / (yes + no):3.0f} % of {yes + no}")
        if parts:
            print(f"    {group:10s} " + "   ".join(parts))
    print()

    print(f"  {'':10s} {'n':>4s}  {'rel5':>8s} {'abs12':>8s}   "
          f"{'moved [quartiles]':>23s}  of")
    medians = {}
    for group in ("single", "chord", "palm-muted"):
        found = rows.get(group) or []
        if len(found) < 4:
            print(f"  {group:10s} {len(found):4d}  too few")
            continue
        medians[group] = {k: statistics.median([r[k] for r in found])
                          for k in ("rel5", "abs12")}
        # Over the strikes that really were corrected: a median including
        # the abstentions is a median of two populations, and reads as though
        # nothing moved while the readings below say it did.
        shifted = [r["moved"] for r in found if abs(r["moved"]) > 1e-6]
        shifted.sort()
        moved = (f"{statistics.median(shifted):+5.1f} "
                 f"[{shifted[len(shifted)//4]:+5.1f},"
                 f"{shifted[3*len(shifted)//4]:+5.1f}]"
                 if shifted else "    --")
        print(f"  {group:10s} {len(found):4d}  " +
              " ".join(f"{medians[group][k]:+8.1f}" for k in ("rel5", "abs12")) +
              f"   {moved:>20s}  {len(shifted)}/{len(found)}")

    if "single" not in medians or "chord" not in medians:
        print("\nboth groups are needed")
        return 1
    print()
    worst = 0.0
    for key in ("rel5", "abs12"):
        gap = medians["chord"][key] - medians["single"][key]
        worst = max(worst, abs(gap))
        print(f"  chord minus single, {key:5s}: {gap:+6.1f} ms")
    print(f"\n  worst gap {worst:.1f} ms against a bound of {MAX_GAP_MS:.0f}")
    if worst > MAX_GAP_MS:
        print("  FAIL -- the two populations are stamped differently again")
        return 1
    print("  ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
