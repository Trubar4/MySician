"""Slow a recording down without dropping its pitch.

A backing track played at 80 % by resampling comes out four semitones flat,
which is worse than no backing track at all -- so below full speed the
recording used to be held silent and the player was pointed at the MIDI
backing instead. That is the wrong answer for the songs people actually
practise: a recording IS the song, and practising a solo slowly against a
click is not the same exercise.

So the file is stretched instead of resampled. WSOLA (waveform similarity
overlap-add) cuts the audio into overlapping windows and lays them back down
at a different spacing, sliding each one a little to the place where it best
continues the last -- which is what keeps the periods lined up and the pitch
where it was. It is the cheap, dependency-free member of the time-stretch
family: no FFT resynthesis, no phase vocoder, no ML, about eighty lines of
numpy, and it runs on the low-end machine this app is written for.

Two things it is honest about:

- **It is not transparent.** Stretched far, a strummed chord picks up a faint
  flutter, and drums smear before guitars do. At 80-90 % it is hard to hear;
  at 50 % it is audible and still perfectly usable to practise against.
- **It holds the whole song in memory while it works.** Eight minutes of
  stereo is about 170 MB as float32, and the stretched copy is longer again,
  so a long recording at 50 % briefly wants the better part of half a gigabyte.
  It survives on the machines this app targets; a longer file than that would
  need the stretch done in chunks, which the overlap makes real work.
- **It costs seconds, not milliseconds.** A four-minute song takes a few
  seconds to stretch, so the result is written to a cache file and reused for
  every later run at the same speed. The caller does the work off the game
  loop -- the app must not freeze on a tempo key, which is a fault this
  project has already shipped once.
"""

import hashlib
import sys
import wave
from pathlib import Path
from typing import Callable

import numpy as np

# ~46 ms at 44.1 kHz. Long enough to hold several periods of a low guitar
# string (82 Hz is 12 ms), short enough that a drum hit stays a drum hit.
WINDOW = 2048
# Fixed synthesis hop at half the window: a Hann window overlapped by half
# sums to a constant, so the output needs no normalisation pass.
HOP_OUT = WINDOW // 2
# How far a window may slide to find the place it best continues the last.
# This is the "waveform similarity" in WSOLA; without it the overlap-add
# cancels its own periods and the result sounds hollow.
SEARCH = 256
# Cached stretches to keep. One per (file, speed) the player has used; a
# handful of songs at a couple of speeds each, and old ones are not worth
# the disk.
MAX_CACHED = 24

#: Taps of the resampling kernel, and how finely its fractional position is
#: tabulated. Measured on the player's own mix against an ideal (FFT)
#: resample of the same audio -- full band, and below 18 kHz, where the
#: kernel's own transition stops being the whole of the error:
#:
#:     taps   +2 st          -2 st         per minute of stereo
#:        8   43.9 / 43.9    49.0 / 49.9    0.35 s
#:       16   61.5 / 62.7    67.3 / 76.7    0.46 s
#:       24   69.4 / 85.4    69.4 / 84.8    0.62 s
#:       32   70.8 / 98.0    70.7 / 92.5    0.82 s
#:       48   72.6 / 109.1   72.4 / 106.8   1.32 s
#:
#: 32 is where the curve stops paying for itself. The 512 tabulated phases
#: are interpolated between, which reproduces all four figures to the first
#: decimal against computing the kernel per sample -- for 0.82 s a minute
#: against 5.09. Without that interpolation 512 phases measure 65.6 / 67.5,
#: so the interpolation IS the table rather than a refinement of it.
TAPS = 32
PHASES = 512

#: Output frames resampled at a time. What is held is BLOCK x TAPS of
#: kernel and BLOCK x TAPS x channels of gathered audio, so this is a few
#: megabytes and nothing here grows with the length of a song. Measured
#: flat from 8192 to 32768 and half again as slow at 131072, which is where
#: the gather stops fitting in cache.
BLOCK = 1 << 15


#: The engines that can build the stretched copy. WSOLA is this module's
#: own and is always there; "signalsmith" is the `python-stretch` wheel, a
#: phase vocoder with no system library and no compiler under it (75 kB on
#: macOS arm64, 96 kB on Windows). It is an OPTIONAL dependency and may
#: never become a hard one: absent, `available` says so in one sentence and
#: the build falls back to WSOLA.
#:
#: Measured through this project's own instrument -- `tools/check_timestretch.py
#: --engine both`, on the player's own takes:
#:
#:                                  WSOLA        signalsmith
#:     pitch, sustained chord      -15 ct        +0 ct    (precision +-8 ct)
#:     pitch, fast line / take      +3 ct        +0 ct
#:     drift at 90 %               +0.027 ms/s  -0.001
#:     drift at 70 %               +0.006       +0.002
#:     drift at 50 %               +0.110       -0.001
#:     length, every speed          exact        exact
#:     build at 80 %                3.7 s        6.1 s   (on a 4:37 song)
#:     build at 50 %                5.7 s        9.5 s
#:
#: **Signalsmith is measurably better on both of those axes and by amounts
#: nobody can act on.** 15 cents is a sixth of a semitone and shows only on
#: a sustained chord, where WSOLA's overlap-add has most to do; 0.110 ms/s
#: is 20 ms over three minutes, far under `AUDIBLE_MS` -- though it does
#: cross that tool's own fitted threshold at 50 %, which it has been doing
#: at HEAD for a while because nobody had run it. What is measurable the
#: other way is the build: WSOLA is 1.6x faster, and the recording is silent
#: until it lands.
#:
#: And those were two axes out of three. The third is the TRANSIENT, and
#: there the order reverses: over the whole of six of the player's own
#: recordings at 60 %, the copy's short-time RMS envelope against the
#: original's warped onto its timeline, Signalsmith deviates by
#: **1 to 4 dB more, on every song and in every window** (medians 2.0-5.4 dB
#: against WSOLA's 0.7-1.6). That is the vocoder's own trade -- it keeps
#: pitch and time by rebuilding the signal, and a rebuilt attack is a softer
#: attack. The metric is one-sided and cannot be read as a verdict: it
#: measures fidelity to the original's envelope, which copying waveform
#: wins by construction, and is blind to the comb and phasiness that
#: copying costs. See CLAUDE.md for the per-song table.
#:
#: **So this exists for the EAR and the default stays WSOLA.** The two are
#: not better and worse, they are wrong in different places -- WSOLA
#: flutters and holds the hit, Signalsmith holds the pitch and softens it --
#: and no number here can rank those. Shift+X is how the player decides, on
#: a looped bar, with both copies already cached.
#:
#: A warning with it, because it cost a wrong conclusion on the way here: a
#: scratch script of mine read WSOLA's drift as 0.33-0.89 ms/s by taking the
#: MEDIAN of the click gaps against a baseline it measured, where the tool
#: takes the MEAN against the nominal spacing. WSOLA slides every window up
#: to 6 ms to the place it best continues the last, so the median reads the
#: typical gap rather than the total span -- which is the wrong statistic
#: for "does it keep time", and it made Signalsmith look 25 times better
#: than it is.
ENGINES = ("wsola", "signalsmith")
DEFAULT_ENGINE = "wsola"


_AVAILABLE: dict[str, str] = {}


def available(engine: str) -> str:
    """"" if this engine can build, else one sentence saying why not.

    A sentence rather than an exception: an optional dependency may never
    become a hard one, so a machine without the wheel opens the app, plays
    the song, and is missing exactly one engine.

    Remembered, because the answer is asked every frame -- the fit check
    reads it -- and a FAILED import is not a dict lookup: it walks the whole
    import machinery again every time.
    """
    if engine == "wsola":
        return ""
    if engine != "signalsmith":
        return f"no such stretch engine: {engine}"
    if engine in _AVAILABLE:
        return _AVAILABLE[engine]
    try:
        import python_stretch                      # noqa: F401
    except Exception:
        frozen = getattr(sys, "frozen", False) or hasattr(sys, "_MEIPASS")
        if frozen:
            # There is nothing to drop beside the .exe: this is a Python
            # package inside the bundle, not a program like ffmpeg. So the
            # sentence names the build rather than a fix nobody can apply.
            _AVAILABLE[engine] = ("this build was made without the "
                                  "signalsmith engine — Shift+X switches "
                                  "back to WSOLA")
        else:
            _AVAILABLE[engine] = ("the signalsmith engine is not installed "
                                  "— run: pip install python-stretch")
        return _AVAILABLE[engine]
    _AVAILABLE[engine] = ""
    return ""


class Cancelled(RuntimeError):
    """The stretch was abandoned because nobody wants it any more."""


def stretch(samples: np.ndarray, factor: float | Callable[[float], float],
            progress: Callable[[float], bool] | None = None,
            engine: str = DEFAULT_ENGINE, rate: int = 44100) -> np.ndarray:
    """Make the audio `factor` times as long at the same pitch.

    `samples` is float32, mono `(n,)` or `(n, channels)`. A factor above 1
    makes it longer (slower playback), below 1 shorter.

    `factor` may also be a FUNCTION of the position in the original, as a
    fraction 0..1. A band that played without a click needs that: measured
    on the player's own song, the recording runs 6 ms per second slow for
    the first three minutes and 13 ms per second fast for the next eighty
    seconds, and one constant factor through both is worth nothing at all --
    a straight line through the two ends corrects by 0.0 % and leaves 1.07 s
    standing in the middle.

    `progress` is called with how far along this is, 0 to 1, and may return
    False to abandon the work -- which raises `Cancelled`. Both exist for the
    same reason: a whole song takes five to twenty seconds, and the player is
    sitting in silence for all of it. They deserve to see it moving, and
    stepping the tempo down three times should not build three copies before
    reaching the one they asked for.
    """
    if samples.ndim == 1:
        samples = samples[:, None]
    n, channels = samples.shape
    varying = callable(factor)
    if n < 4 * WINDOW:
        return samples.copy()
    if not varying and abs(factor - 1.0) < 1e-3:
        return samples.copy()
    # A VARYING rate is WSOLA's whatever is asked for, and that is measured
    # rather than a preference: the python-stretch binding is not stateful
    # across calls, so bending the factor means processing in blocks and
    # every block boundary carries its own fade-in. Fed a steady sine in 1,
    # 8 and 64 blocks, the frames under half the median envelope come back
    # 1, 10 and 61 -- one dropout per seam. Nothing in the app reaches this
    # (the sync correction warps the TAB, so no plan goes into the file any
    # more), and a dropout a second would be worse than either engine.
    if not varying and engine != "wsola" and not available(engine):
        return _signalsmith(samples, float(factor), rate, progress)
    at = factor if varying else (lambda _fraction: factor)
    biggest = (max(at(i / 32.0) for i in range(33)) if varying else factor)

    window = np.hanning(WINDOW + 1)[:-1].astype(np.float32)[:, None]
    # The similarity search compares one signal, not each channel separately:
    # sliding the two sides of a stereo image by different amounts would tear
    # it apart.
    mono = samples.mean(axis=1).astype(np.float32)

    # Allocated for the fastest stretch anywhere in the piece and trimmed to
    # what was actually written: with a factor that varies there is no single
    # length to compute up front, and guessing short would cut the song off.
    out_len = int(n * biggest) + WINDOW
    out = np.zeros((out_len, channels), dtype=np.float32)

    read = 0.0
    write = 0
    frames = 0
    previous = None
    while write + WINDOW <= out_len and int(read) + WINDOW <= n:
        # Reported every so often rather than every window: the callback
        # crosses a thread boundary and the answer cannot change that fast.
        frames += 1
        if progress is not None and frames % 64 == 0:
            if progress(write / out_len) is False:
                raise Cancelled()
        base = int(read)
        if previous is None:
            position = base
        else:
            # What would have come next if the previous window had simply
            # played on. The window nearest THAT is the one that continues it
            # without a phase jump.
            wanted = previous + HOP_OUT
            reference = mono[wanted:wanted + WINDOW]
            position = _best_offset(mono, reference, base, n)
        out[write:write + WINDOW] += samples[position:position + WINDOW] * window
        previous = position
        write += HOP_OUT
        read += HOP_OUT / max(1e-6, at(read / n))
    # The loop stops one window short of the end, so the output is trimmed to
    # where the input WOULD have taken it: whatever is left over, stretched
    # at the rate in force there. With a constant factor that is the old
    # `n * factor` exactly; with a varying one there is no closed form and
    # this is the same answer computed forward.
    tail = max(0.0, n - read) * at(min(1.0, read / n))
    return out[:max(1, min(out_len, int(round(write + tail))))]


def _signalsmith(samples: np.ndarray, factor: float, rate: int,
                 progress: Callable[[float], bool] | None) -> np.ndarray:
    """The same job through `python-stretch` (Signalsmith Stretch).

    Three things it has to get right, and each was measured rather than
    reasoned about:

    - **The LENGTH has to be exact**, because an unchanged length is what
      keeps every sync point, every offset and the whole sync map still
      describing the file. The engine reports `outputLatency()` samples of
      ramp-up at the front -- a constant **2646 samples, 60.0 ms, at every
      speed** -- so trimming them makes the copy 60 ms short. The input is
      padded with that much silence (in INPUT time, so `latency / factor`)
      and the head is then cut: measured at **+0 samples** on the player's
      own song at 80 % and 50 %, and on a click track at every speed from
      90 % down to 50 %.
    - **One call, not blocks.** See the note in `stretch`: the binding is
      not stateful across calls, so each one fades its own output in.
    - **There is no progress inside that call**, which is why `report` is
      only ever told 0 and 1 here. The HUD shows elapsed seconds instead of
      a percentage while nothing can report a fraction -- a number that
      stands still is indistinguishable from a frozen app, which is a fault
      this project has already shipped.
    """
    import python_stretch

    if progress is not None and progress(0.0) is False:
        raise Cancelled()
    n, channels = samples.shape
    engine = python_stretch.Signalsmith.Stretch()
    engine.preset(channels, rate)
    engine.setTimeFactor(1.0 / factor)
    latency = int(engine.outputLatency())
    tail = min(n, int(np.ceil(latency / factor)) + 1)
    # Padded with the last `tail` samples REVERSED rather than with silence,
    # and that was measured rather than chosen. A phase vocoder's final
    # analysis window straddles the end of its input, so padding with zeros
    # cross-fades the copy into them: the last 60 ms comes out at 0.3 % of
    # the song's own level, and MORE padding does not help -- the fade
    # follows where the signal stopped, not where the buffer did. Fed the
    # mirrored tail instead, the same frames come back at 44 %. Everything
    # past the original length is discarded, so the mirror only ever exists
    # to keep that last window fed.
    fed = np.empty((channels, n + tail), dtype=np.float32)
    fed[:, :n] = samples.T
    if tail:
        fed[:, n:] = samples.T[:, -tail:][:, ::-1]
    out = np.asarray(engine.process(np.ascontiguousarray(fed)),
                     dtype=np.float32)
    want = int(round(n * factor))
    out = out[:, latency:latency + want].T
    if len(out) < want:                        # a shorter tail than asked for
        out = np.vstack([out, np.zeros((want - len(out), channels), np.float32)])
    if progress is not None and progress(1.0) is False:
        raise Cancelled()
    return np.ascontiguousarray(out)


def _best_offset(mono: np.ndarray, reference: np.ndarray,
                 base: int, n: int) -> int:
    """Where near `base` the audio best continues `reference`.

    Cross-correlation by FFT rather than directly: a four-minute song is some
    thirteen thousand windows and five hundred candidate shifts each, which
    walked directly is billions of multiplications and turns a few seconds of
    work into a minute of it.
    """
    length = len(reference)
    if length < WINDOW // 2:
        return base
    low = max(0, base - SEARCH)
    high = min(n - WINDOW, base + SEARCH)
    if high <= low:
        return max(0, min(base, n - WINDOW))
    segment = mono[low:high + length]
    size = 1 << int(np.ceil(np.log2(len(segment) + length)))
    correlation = np.fft.irfft(
        np.fft.rfft(segment, size) * np.conj(np.fft.rfft(reference, size)),
        size)[:high - low + 1]
    # Divided by the local loudness, or every window in a quiet passage snaps
    # to the loudest thing within reach and the stretch stutters on it.
    energy = np.concatenate(([0.0], np.cumsum(segment.astype(np.float64) ** 2)))
    local = energy[length:length + len(correlation)] - energy[:len(correlation)]
    return low + int(np.argmax(correlation / np.sqrt(local + 1e-9)))


def rate_curve(plan: tuple[tuple[float, float], ...]
               ) -> Callable[[float], float] | None:
    """A stretch factor as a function of where we are in the recording.

    `plan` is ((fraction through the song, how fast the recording runs
    there), ...) sorted by fraction. Between two entries the rate is the
    earlier one -- a step rather than a ramp, because the anchors the player
    set are the only places the truth is known and interpolating between
    them invents a curve nobody measured.
    """
    if not plan:
        return None

    def at(fraction: float) -> float:
        rate = plan[0][1]
        for where, value in plan:
            if fraction < where:
                break
            rate = value
        return 1.0 / max(1e-6, rate)

    return at


def pitch_shift(samples: np.ndarray, semitones: float,
                progress: Callable[[float], bool] | None = None
                ) -> np.ndarray:
    """The same recording a few semitones higher or lower, same LENGTH.

    A tab written in Drop C is played on a Drop D guitar with the same fret
    numbers, sounding a tone higher -- so the recording has to move with the
    player, not the other way round.

    Stretch by the pitch ratio, then read the result back at that ratio: the
    two length changes cancel exactly, which matters more than it sounds.
    An unchanged length means every sync point, every offset and the whole
    sync map still describe this file. Nothing has to be measured again.

    The shift itself is arithmetic and is exact. Measured against a sine of
    known pitch: +2, -2, +1 and +5 semitones all land within 0.13 cents,
    which is a thousandth of a semitone. What it costs is not accuracy but
    the WSOLA artefacts the practice speed already has, at a far smaller
    factor -- a tone is 1.12, where 50 % speed is 2.0.
    """
    if not semitones:
        return samples
    ratio = 2.0 ** (semitones / 12.0)
    return _resample(stretch(samples, ratio, progress), ratio, len(samples))


def _kernel_table(cutoff: float) -> tuple[np.ndarray, np.ndarray]:
    """`PHASES + 1` rows of a windowed sinc, one per fractional position.

    Row `p` is the kernel for a wanted position `p / PHASES` of a sample
    past its left-hand tap. The extra row is the one the interpolation
    between neighbours needs at the top end.

    Every row is normalised to sum to one, so the gain at DC is exactly one
    whatever the fractional position -- and so is any interpolation between
    two rows. Without that the level ripples at the fraction's own period,
    which is a tone of its own rather than a loss of one.
    """
    half = TAPS // 2
    offs = np.arange(-half + 1, half + 1, dtype=np.float64)
    frac = (np.arange(PHASES + 1) / PHASES).reshape(-1, 1)
    gap = offs.reshape(1, -1) - frac       # tap distance, in input samples
    span = (gap + half) / TAPS
    window = (0.42 - 0.5 * np.cos(2.0 * np.pi * span)
              + 0.08 * np.cos(4.0 * np.pi * span))
    kernel = np.sinc(cutoff * gap) * window
    kernel /= kernel.sum(axis=1, keepdims=True)
    return kernel.astype(np.float32), offs.astype(np.int64)


def _resample(samples: np.ndarray, ratio: float, out_n: int) -> np.ndarray:
    """Read `samples` back at `ratio` times the rate, into `out_n` frames.

    Length and pitch both move, which is what makes it the other half of a
    pitch shift: the stretch put the length back where a resample takes it.

    A windowed sinc, because linear interpolation is not a resampler.
    Measured against an ideal (FFT) resample of the player's own mix, linear
    managed **29.8 dB** of signal to noise at +2 semitones and 29.4 at -2 --
    and lowpassing both to 18 kHz left it at 29.8, so that error was not a
    band edge being fudged, it was noise across the whole band. At -2 it
    also put **+17.9 dB** into 16-20 kHz where there should have been
    nothing at all: everything above the new Nyquist, folded back down.

    This reads 70.8 and 70.7 dB over the full band on the same audio, and
    **98.0 and 92.5 below 18 kHz** -- so what is left of it lives in the
    top two kilohertz, which is the kernel's own transition and where a
    192 kbps mix has almost nothing anyway. Over three of his recordings
    and five places in each, `tools/check_resampler.py` reads 54 to 73 dB
    full band and **88 to 106 dB below 18 kHz**, against linear's 27 to 43
    either way. Forty decibels, for **1.2 s on a four-and-a-half minute
    song at the written tuning's speed and 2.7 s at 80 %** -- and only on a
    song being transposed at all. Untransposed this is never called.

    **The cutoff follows the ratio** (`min(1, 1 / ratio)`). Reading faster
    than the file throws samples away, so everything above the new Nyquist
    has to go BEFORE it folds back down; that fold is the +17.9 dB above
    and no tap count fixes it.
    """
    out_n = max(0, out_n)
    tail = samples.shape[1:]
    if not out_n or not len(samples):
        return np.zeros((out_n,) + tail, dtype=np.float32)
    n = len(samples)
    flat = samples.reshape(n, -1)
    table, offs = _kernel_table(min(1.0, 1.0 / max(ratio, 1e-9)))
    out = np.empty((out_n, flat.shape[1]), dtype=np.float32)
    for start in range(0, out_n, BLOCK):
        stop = min(out_n, start + BLOCK)
        index = np.arange(start, stop, dtype=np.float64) * ratio
        base = np.floor(index).astype(np.int64)
        phase = (index - base) * PHASES
        row = phase.astype(np.int64)
        over = (phase - row).astype(np.float32).reshape(-1, 1)
        kernel = table[row] * (1.0 - over) + table[row + 1] * over
        taken = base.reshape(-1, 1) + offs.reshape(1, -1)
        if taken[0, 0] < 0 or taken[-1, -1] >= n:
            # Outside the file is silence, not the edge sample held: the
            # recording really does stop there. Only the first and last
            # block of a song can reach past an end, so the mask is built
            # for those two and never for the thousand in between.
            kernel = np.where((taken >= 0) & (taken < n), kernel,
                              np.float32(0.0))
        # `take` with mode="clip", not `flat[taken]`: measured on a minute
        # of stereo, fancy indexing is 1.77 s and this is 0.84 -- the whole
        # difference between a resampler that costs ten seconds on a
        # transposed song and one that costs two.
        out[start:stop] = np.einsum(
            'ijc,ij->ic', np.take(flat, taken, axis=0, mode='clip'), kernel)
    return out.reshape((out_n,) + tail)


def cache_name(path: Path, tempo_factor: float,
               plan: tuple[tuple[float, float], ...] = (),
               semitones: float = 0.0,
               engine: str = DEFAULT_ENGINE) -> str:
    """A file name that changes when the recording, the speed or the ENGINE does.

    The engine has to be in here or switching engines serves the other one's
    file -- which is the fault the sync rate caused once already, and it
    would make an A/B comparison compare one engine with itself.

    It is in the key only when it is NOT the default, so every copy already
    cached on the player's two laptops stays valid: the default engine's
    name is what it always was. Same rule as `song_tempo_factors` not
    storing 1.0 -- an entry saying "the standard value" says nothing.
    """
    try:
        stat = path.stat()
        stamp = f"{stat.st_size}_{int(stat.st_mtime)}"
    except OSError:
        stamp = "0_0"
    # The tempo goes in the HASH, not only in the readable part. That part
    # is rounded to whole percent, which was enough while the speed moved in
    # 5 % steps -- and silently wrong the moment a per-song speed correction
    # arrived: 0.9891 and 0.9932 both read "099" and would have shared one
    # file, so a second attempt at syncing a recording would quietly play
    # the first attempt's copy.
    shape = ";".join(f"{a:.4f}:{b:.6f}" for a, b in plan)
    extra = "" if engine == DEFAULT_ENGINE else f"|{engine}"
    key = hashlib.sha1(
        f"{path.resolve()}|{stamp}|{tempo_factor:.6f}|{shape}"
        f"|{semitones:+.3f}{extra}".encode()
    ).hexdigest()[:12]
    return (f"{path.stem[:32]}_{int(round(tempo_factor * 100)):03d}"
            f"{f'_{semitones:+.0f}st' if semitones else ''}"
            f"{'' if engine == DEFAULT_ENGINE else f'_{engine[:4]}'}"
            f"_{key}.wav")


def build(path: Path, tempo_factor: float, cache_dir: Path,
          progress: Callable[[float], bool] | None = None,
          plan: tuple[tuple[float, float], ...] = (),
          semitones: float = 0.0,
          engine: str = DEFAULT_ENGINE) -> Path:
    """Return a WAV of `path` at this speed and pitch, building it if needed.

    Blocking and slow by design -- seconds for a whole song. Call it off the
    game loop, and pass `progress` so the player can see it moving.
    """
    cache_dir = Path(cache_dir)
    # An engine that cannot build is not a reason to refuse the song: it
    # falls back to WSOLA, which is the whole of what "an optional
    # dependency may never become a hard one" means here. The CALLER says so
    # on screen; this just builds something playable.
    if available(engine):
        engine = DEFAULT_ENGINE
    target = cache_dir / cache_name(Path(path), tempo_factor, plan,
                                    semitones, engine)
    if target.exists():
        return target
    if progress is not None and progress(0.0) is False:
        raise Cancelled()
    samples, rate = _decode(Path(path))
    # ONE stretch for the speed and the pitch together, not one each. A pitch
    # shift is a stretch by the pitch ratio read back at that ratio, and a
    # resample is uniform -- so it leaves the position of every sample as a
    # FRACTION of the file exactly where it was, and the rate curve composes
    # with it unchanged. Measured on four minutes of audio: 80 % speed and
    # +2 semitones is 14.0 s done separately and 6.7 s done together, and it
    # is the better of the two on its own terms as well, since a sample only
    # passes through WSOLA once instead of twice.
    ratio = 2.0 ** (semitones / 12.0) if semitones else 1.0
    curve = rate_curve(plan)
    if curve is None:
        stretched = stretch(samples, ratio / tempo_factor, progress,
                            engine, rate)
    else:
        stretched = stretch(
            samples, lambda p: ratio * curve(p) / tempo_factor, progress,
            engine, rate)
    if semitones:
        # Back down to the pitch that was asked for. The length it lands on
        # is the one the speed alone would have given, so every offset and
        # every sync point still describes this file.
        stretched = _resample(stretched, ratio,
                              int(round(len(stretched) / ratio)))
    del samples                                # a whole song, twice, is real
    cache_dir.mkdir(parents=True, exist_ok=True)
    # Written beside the target and renamed, so a stretch interrupted halfway
    # never leaves a half-written file that later looks like a cache hit.
    partial = target.with_suffix(".part")
    try:
        _write_wav(partial, stretched, rate)
        partial.replace(target)
    except BaseException:
        partial.unlink(missing_ok=True)
        raise
    _prune(cache_dir)
    return target


def _decode(path: Path) -> tuple[np.ndarray, int]:
    """The whole file as float32 samples, at the mixer's own rate.

    Decoded through SDL_mixer, which is already loaded and already the thing
    that will play the result. Not every format it can STREAM it can also
    decode into memory, so this raises for a file that has to be converted
    first -- and the caller says so on screen rather than falling silent.
    """
    import pygame
    from pickhero.audio import output
    output.ensure_mixer()
    sound = pygame.mixer.Sound(str(path))
    raw = pygame.sndarray.array(sound)
    rate = pygame.mixer.get_init()[0]
    samples = np.asarray(raw, dtype=np.float32) / 32768.0
    if samples.ndim == 1:
        samples = samples[:, None]
    return samples, rate


def _write_wav(path: Path, samples: np.ndarray, rate: int) -> None:
    """In blocks, because a whole song converted in one go is copied whole.

    Five minutes of stereo is 130 MB as float32, and this app is written for
    machines that have not got several of those to spare.
    """
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(samples.shape[1])
        handle.setsampwidth(2)
        handle.setframerate(rate)
        for start in range(0, len(samples), rate * 10):
            block = np.clip(samples[start:start + rate * 10], -1.0, 1.0)
            handle.writeframes((block * 32767.0).astype("<i2").tobytes())


def _prune(cache_dir: Path) -> None:
    """Keep the cache from growing without limit."""
    files = sorted(cache_dir.glob("*.wav"), key=lambda p: p.stat().st_mtime,
                   reverse=True)
    for stale in files[MAX_CACHED:]:
        try:
            stale.unlink()
        except OSError:
            pass
