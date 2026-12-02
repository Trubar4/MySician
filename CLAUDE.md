# PickHero — CLAUDE.md

## Project Overview

Desktop guitar practice app. Scrolling Guitar Pro tabs with real-time pitch detection and visual hit/miss feedback. Python, PyGame, aubio, pyguitarpro. The **playing** path must run on low-end hardware with no ML, no GPU and no network; learning a song may use all three -- see "Two Halves, And Only One Has To Be Cheap".

## Language & Stack

- **Python 3.10+**, Windows primary target
- **aubio** for pitch detection (YIN algorithm) and onset detection
- **sounddevice** for audio capture from USB audio devices
- **pyguitarpro** for reading GP3/GP4/GP5 tab files
- **pygame** for UI rendering (scrolling display, game loop)
- **pygame.mixer** for backing track / metronome playback
- No ML framework and no GPU **in the playing path**: the detector is signal processing only (no TensorFlow, no CREPE, no PyTorch in the audio
  callback). Learning a song is the other half -- `audio/downbeats.py` is a BLSTM ensemble and is allowed there. See "Two Halves, And Only One
  Has To Be Cheap".

## Two Halves, And Only One Has To Be Cheap

*"Fuer mich ist es ok, wenn Songs zum Syncen Internet brauchen. Ich muss ja sowieso alles laden. Nur spaeter beim Spielen/Ueben will ich
gerne offlinefaehig sein. Das gleiche gilt fuer ML Use. Beim Spielen muss es ohne gehen. Fuers Syncen ist mir alles recht."*

So the line was never "offline-first" and never "no ML". It is **which half**:

| | network | ML | GPU | has to keep a frame budget |
|---|---|---|---|---|
| **learning a song** -- download, measure the sync, build a stretched copy | yes | yes | if it ever helps | no: once per song, on a worker thread, with a countdown on screen |
| **playing it** -- the game loop, the detector, the matcher, every view | **never** | **never** | **never** | **yes, 60 times a second** |

- **A song that has been learnt is a FOLDER.** Tab, recording, bar map, sidecar, sync points, runs -- all beside each other under one name, so
  the practising itself asks nothing of anybody. That is what "offline-first" was always protecting, and it is untouched: the measurement
  happens once and what it produces is a file.
- **Nothing is ever uploaded, and that half of the rule does NOT move.** The old sentence was two rules in one: *fetch* and *send*. Only
  fetching is relaxed. No accounts, no cloud sync, no telemetry, nothing about the player's playing leaves their machine -- and Songsterr
  stays the only service fetched FROM, one-way, writing everything to disk beside the tab.
- **The detector is not the sync, and conflating them is what made the old rule wrong.** aubio YIN runs in the audio callback 86 times a
  second on a machine that is also drawing 60 frames; that is the constraint "no ML" was ever about, and it still holds absolutely.
  `audio/downbeats.py` is eight BLSTMs that run for 40 s once in a song's life. The two have nothing in common but the word.
- **An optional dependency may never become a hard one.** The tracker is `pip install`-able and is absent on a fresh machine: `available()`
  says so in one sentence rather than raising, the app opens, the song plays, and exactly one sync source is missing. Same for the network --
  a song whose sync was never measured is still a song to practise, with a per-song offset and `Shift+S`.
- **What this does NOT license is a model in the frame.** Anything that would have to be asked per note, per strike or per frame is still
  signal processing against a known answer, which is what `chord_verify.py` is and why it is allowed.


## Architecture

Three threads:
1. **Audio thread** — `sounddevice` callback captures audio, feeds to aubio pitch/onset detectors, pushes detected notes to a thread-safe queue
2. **Main thread** — PyGame event loop, renders scrolling UI, reads detected notes from queue, runs note matcher against timeline
3. **Playback thread** (optional) — pygame.mixer for backing track audio

Modules:
- `pickhero/audio/` — capture, detection, note utilities. No UI dependencies.
- `pickhero/tabs/` — GP file loading, timeline data structure, Songsterr downloader. No UI dependencies.
- `pickhero/ui/` — PyGame rendering, game loop, menus. Depends on audio and tabs.
- `pickhero/config.py` — user settings (audio device, noise gate, visual prefs). JSON file in user home dir.

## Key Conventions

- **Module independence:** audio/ and tabs/ must be testable without PyGame. No pygame imports outside ui/.
- **Thread safety:** audio thread communicates with main thread via `queue.Queue`. No shared mutable state.
- **Note representation:** use MIDI note numbers internally (0-127). Convert to name/octave only for display.
- **Timing:** all timestamps in milliseconds (float). Timeline positions are ms from song start.
- **Frequency → note:** use `round(12 * log2(freq / 440) + 69)` for MIDI note number. Standard A4 = 440 Hz.
- **Tolerance:** pitch match within ±1 semitone = "close" (yellow). Exact semitone = "hit" (green). Timing window configurable, default 150ms.
- **Guitar tuning:** standard E2-A2-D3-G3-B3-E4 (MIDI 40-45-50-55-59-64). Support alternate tunings from GP file header.

## aubio Configuration

```python
# Pitch detection — yinfast = YIN computed via FFT, cheap at large windows
pitch_detector = aubio.pitch("yinfast", buf_size=4096, hop_size=512, samplerate=44100)
pitch_detector.set_unit("Hz")
pitch_detector.set_tolerance(0.15)  # YIN dip threshold — NOT the confidence filter!

# Onset detection — short window for strike-timing precision
onset_detector = aubio.onset("default", buf_size=2048, hop_size=512, samplerate=44100)
onset_detector.set_threshold(0.3)  # adjust based on testing
```

- Pitch window 4096 covers ~7.6 periods of low E (82 Hz); 2048 octave-errors on bass strings
- `set_tolerance` on yin/yinfast is the dip threshold (aubio default 0.15). Setting it high
  (e.g. 0.8) makes YIN accept the first weak dip — harmonics instead of the fundamental.
  The confidence filter (`get_confidence() >= 0.8`) is a separate knob; never pass one as the other.
- 44100 Hz is the configured default, but AudioCapture probes the device and falls back to its
  actual rate (USB interfaces often only accept 48000 in Windows shared mode); detectors are
  rebuilt at the resolved rate
- Noise gate: ignore buffers below configurable dB level

## What This Project Keeps Learning

Everything below this section is the EVIDENCE: about 390 short chapters, one per fault, each carrying the measurement that
settled it and the constant it fitted. They are kept because this project does not ship a threshold it cannot re-fit, and a
number is worth nothing without the take it came from.

**This section is the part that generalises.** Each line is a fault that has now been made more than once, with how many times
the file records it. Read these first; they are what to check before building anything.

| how often | the lesson |
|---|---|
| **18x** | **Absence of evidence is not evidence.** The commonest thing in this signal path is nothing at all -- no pitch, no window, no strike. A rule may acquit on silence and may never convict on it. `chord_verify` marks a string wrong only on positive evidence of a WRONG pitch; the rescue only ever acquits; a drained verdict abstains from both sides of every count. |
| **16x** | **One plan, many readers.** Two pieces of code answering one question come to answer it differently, and the one that decides is never the one that does the work. Found at the repeats, the transpose, the shifted keys, the per-song settings, the capability check against the permission check, `FRAME_BUDGET_MS` defined twice, the room rule copied into the live HUD and the run log's own slack. The fix is always one implementation, never two that agree today. |
| **14x** | **A tool that measures itself.** Every single time, the tell was a CONTROL that came back wrong -- a damped take gaining notes, a known-good song reading 16 %, a sweep gated on the very value it was testing, a margin filter switching itself off and looking like an improvement, a drift read with the median where the span was the question, a gap filter rejecting exactly the frames that carried the audio. Before believing any measurement, check that its control can still fail -- and that the project has not already built the instrument. |
| **10x** | **A feature that cannot be seen working is indistinguishable from one that does not work.** `D` wrote a file and said nothing. The automatic gate shipped inert. The sync source decided in secret. The help page drew three sections off the bottom edge. Three measurements in a row were taken of settings that were not on. Whatever it does, say it -- on the screen where it applies, in the words the log will use. |
| **7x** | **Nothing inside the run-to-run spread is a finding.** On these machines a frame time swings by a factor of two in one condition; so does `frames_uneven_percent`. A single run of anything carries that, and a change has to clear it before it is a change. This rule was written down and then broken three times in the same session. |
| **7x** | **Tested and used by nobody.** `system_pitch`, `PAPER`, `_mp3_plan`, `Tracked.bar_gap`, `_rest_hud_text`, `MIN_SYNC_SPAN_MS`, `_mp3_rate` -- each had a test, a docstring and no caller. Delete it with the rule it existed for, or it will be read as live. |
| **5x** | **Whichever variable just moved gets the blame.** The frame cost was explained by the build, then the laptop, then the microphone; two of the three were refuted and the third was the one dismissed first. When two things moved, neither is the cause yet. |
| **6x** | **A threshold nobody fitted will one day answer the opposite of the measurement it is made of.** `check_song_sync.py` printed "in sync" at 2.9 s against a guessed 3 s while measuring -1.08 %; `QUIET_MARGIN_DB`, borrowed from the gate band, convicted a healthy Focusrite. Every constant in this project names what fitted it, or says that nothing did -- **and names the QUANTITY it is a threshold on**, because a bound fitted against a peak will one day be asked of a median. |
| **4x** | **A number is only readable next to what it is a number of.** Strikes heard beside notes credited. The practice speed beside a take. The suggested gate beside the percentage of audio the old one discarded. The view and the window size beside a frame time. A percentage on its own cannot be debugged. |
| **4x** | **A constant that changes nothing is a constant nobody can calibrate.** `onset_min_interval_ms` lasted an hour; the 80 ms hit window, the shorter chord card, the lowered `MIN_WINDOW_MS` and the DTW map were all built, measured and thrown away. Measuring away a candidate fix is half the value of measuring at all. |
| **5x** | **A rule applied in one of the two places it belongs will be found again from the other side.** `shift_held` reached ten shortcuts and not the song list. The spike filter reached the listening and not the bar map. The footer wrap reached the playing screen and not the song list. Raising `SYNC_PULL_FRACTION` reached the constant and not the four chapters and one code comment that quote it. Close the class, not the instance. |
| **4x** | **A status message must not outlive its situation**, and a setting under test must be readable AT the moment the measurement is taken. |
| **3x** | **Anything reachable only from a shell does not exist on the machine that needs it most.** The merge tool in `tools/`, the ffmpeg fetch, the songs folder -- all three had to move into the app, because the laptop that needs them has only the .exe. |
| **3x** | **A fixture that cannot contain the thing it controls for passes on anything.** A string/fret pairing that never met, a Nyquist test at a rate where nothing could alias, a 16 ms frame lateness under the floor it was meant to cross, and four syntheses in a row that could not hold a chord against a single note. Break the code on purpose; if the test still passes, the test is the bug. |

Two more that are stated once and are load-bearing everywhere:

- **Correct the cheap side.** A recording's clock is in the sound card and can only be bent by seeking, which is audible; the
  picture can be pulled a fraction of a millisecond a frame and nobody sees it. Every sync decision in this project follows from
  that one asymmetry.
- **Two halves, and only one has to be cheap.** Learning a song may use the network, ML and a GPU; playing it must use none of
  the three and must keep a frame budget sixty times a second. Most arguments about "no ML" and "offline-first" dissolve once it
  is clear which half is being talked about -- see the section above.

## Which Input Of The Interface The Guitar Is In

`_audio_callback` downmixed every channel "so the guitar is picked up no matter which interface input it is plugged into" — and
`_resolve_input_settings` asked for **mono first, then stereo**, which takes that chance away: Windows hands over input 1 alone and a guitar in
input 2 arrives as silence. A stream that opens, a meter that reads nothing, and no error to say why. The two halves of the file contradicted
each other and the resolver won.

- **Stereo is probed first now**, falling back to mono for a device that really has one input.
- **The channel is chosen, not averaged.** The mean would halve a guitar sitting in one input — 6 dB given away, where the pitch starts
  rotting below −38 dB and collapses under −44, so a quiet take gets blamed on the player or the detector. The channel with the most energy
  wins, held across buffers by an EMA so a rest cannot make it flap.
- **The run log names the input** (`input_device`: name, index, channels of how many, resolved rate). A log reporting a silent stream without
  saying WHICH device was silent cannot tell a wrong device from a blocked one — and on a machine listing the same interface under MME,
  DirectSound and WASAPI, that is the whole question.

## Chord Verification

Monophonic pitch detection cannot say which string of a chord was mis-fretted, so `audio/chord_verify.py` answers that separately, using the
tab as a prior. For each expected note it scores competing pitch hypotheses on the partials no other expected note produces.

- **Presumption of innocence.** A string is marked wrong only on positive evidence of a wrong pitch, never on absence of evidence for the right
  one. A string whose expected note is an octave or fifth of a lower string in the same chord can never be confirmed (its partials are a strict
  subset of one already sounding); judging it anyway means ranking noise, which is exactly how the first calibration produced false alarms.
  This also reproduces the familiar behaviour that omitting a string from an open chord still passes.
- **Wants 341 ms of audio after the strike**, so chord verdicts trail the pitch path by ~380 ms and can only downgrade what it already credited.
  `AudioCapture` keeps a ring buffer and emits one `StrikeWindow` per strike; the matcher applies verdicts in `process_strike_windows`.
- **The window ends at the next strike.** A window running into the following chord contains pitches the tab never expected there, and convicts
  strings that were played right — that is what made fast chord changes light up red. `_limit_pending_windows` trims to the gap actually
  available; under `MIN_WINDOW_MS` (200 ms, so chords closer than ~255 ms — eighths past about 118 BPM) the strike is dropped and gets no
  verdict at all. Two things keep a trimmed window honest: the analysis floor rises with `MIN_HZ_SECONDS / T`, since a short window cannot
  separate a semitone low down; and the intruder tier — the one that convicts a string whose expected note is masked — is allowed only at the
  full length, having been fitted there.
- **`MIN_WINDOW_MS` was stale for a whole cycle, and the sweep is what hid it.** Fitted at 280 ms when the analysis floor was a fixed 150 Hz;
  `MIN_HZ_SECONDS` then made shorter windows honest and nobody lowered the constant — and `sweep_chord_window.py` could not report the winnings
  because it gated on the very value it was meant to test, printing "below floor" with nothing judged. It lifts the floor for its own run now
  and reaches well below it. Re-measured: no false alarm from 190 ms up, the first at 180 ms. **Any constant a tool is supposed to question must
  not also gate that tool.**
- **Thresholds are calibrated, not guessed** — see `tools/analyze_reference.py`, `tools/sweep_chord_window.py` and `reference_recordings/`.
  Re-fit them with real takes rather than by feel; `tools/record_reference.py` records a labelled set including deliberately wrong takes, which
  the calibration needs. Current state on that set: 33 strings judged, 0 false alarms, 7/7 deliberate one-fret errors caught at the full window,
  and 0 false alarms at every length down to 190 ms.

## Chords That Produce No Pitch

A strummed chord regularly gives monophonic YIN no single period to lock onto, so a correctly played strum arrives carrying no pitch at
all. Measured over `reference_recordings/`: strikes with no confident pitch run at **16-20 % on one or two strings** and **38-55 % from four
strings up** — an open A minor produced none in five strikes. Scored on pitch alone those strums are red however well they were fretted,
which is the "chords are not recognised" the player reports. It is not a speed problem: a fast single-note riff detects 47 of 49 and fast
power chords 38 of 39.

- **An unpitched strike credits a written chord of `MIN_UNPITCHED_CHORD_STRINGS` (2) strings or more.** It was 3 for one cycle, on the argument
  that a pitchless strike is rare below three strings so crediting it would be leniency bought with nothing. The rate was right and the
  conclusion wrong: a two-string power chord goes pitchless on **16-20 %** of strikes, one in five of every chord in a metal song, and the
  question was never the rate but whether a wrong finger still shows. Re-measured through the real path (`tools/check_chord_credit.py`,
  power-chord takes now part of it): correct E5 **8/10 → 10/10**, G5 8/10 → 10/10, palm-muted E5 **16/20 → 20/20**, fast E5 76/78 → 78/78 — and
  every deliberate one-fret error still caught, the palm-muted wrong take convicting **more** strings (6 → 10), not fewer. A single written note
  stays uncredited: a lone note with no pitch is what a dead note is for, and that path already exists.
- **The fifth of a power chord can never be confirmed, and that is not the same as never being checked.** Its partials are a subset of the
  root's, so a correctly played fifth is unprovable — but a fifth on the wrong fret sounds a different pitch, whose own partials convict it
  normally. That is why crediting a two-string shape is safe, and it is what the four error takes in `check_chord_credit.py` hold in place.
- **This credits the strum, not the fretting.** The strike still goes to `chord_verify.py`, which reads the raw audio and convicts any string
  it can positively show wrong. That is what makes crediting safe, and it is the same presumption of innocence run one level up: the strum
  is assumed played until a partial says otherwise.
- **Verified end to end on the reference takes** by `tools/check_chord_credit.py` — real audio through `AudioCapture`, scored by the matcher,
  verdicts applied by the verifier. Correct chords go from 54 % credited to 100 %, while all three deliberate one-fret errors are still
  caught (3, 9 and 6 string verdicts) and a chord with a string left out still passes. Re-run it after touching either the credit or the
  verifier's thresholds; it exits non-zero when a correct take loses a string or an error slips through.
- For an error take the tab must be the CORRECT shape: the manifest records what was **played**, so telling the verifier to expect the wrong
  note asks it whether the error is the error it was given, and it rightly says no.

## A Dropped Buffer Used To Stop The Clock

Every strike is stamped from the ring buffer's sample counter, which is what keeps timestamps free of wall-clock jitter. `_audio_callback`
used to `return` on any sounddevice status flag — so an overflowed buffer was discarded AND the counter stayed where it was. From then on
every strike in the song was stamped 10.7 ms early per dropped buffer, and the error accumulated until nothing matched.

Measured on a real play-along take (`reference_recordings/20260818_205930`), scored against the tab:

| condition | strikes heard correctly |
|---|---|
| nothing dropped | 42 / 46 |
| 2 % dropped, counter frozen (the bug) | 17 / 46 |
| 2 % dropped, counter still advancing | 40 / 46 |

**The lost audio was never the problem; the stopped clock was.** A status flag means samples were lost BEFORE the callback, so the buffer in
hand is still good and is now processed like any other. Overflows are counted and shown in the HUD, because a machine that drops audio loses
notes at random — indistinguishable, without a number on screen, from bad detection or bad playing.

This is also the warning the "detection is the problem" chapter below needs: the player's app scored 24 % on a take whose audio the detector
reads at 91 %. Everything measured from inside the app is measured through this.

## The Two Clocks, And The Speed Between Them

A strike is stamped in **recorded time** (the sample counter, real speed). The song runs in **song time**, which at 80 % practice speed
advances at 0.8 of it. `song = recorded x tempo` is only a position when both are counted from the same instant, so anything that changes
`tempo`, or restarts the stream, has to move that instant: `_reanchor_audio_clock()` sets the anchor to now and rewrites
`matcher.audio_offset_ms` to `anchor_song - anchor_recorded x tempo + sync`. Without it, pressing PgDn mid-song displaces every later strike
by `elapsed x change` — growing for the rest of the song, and not something `K` can take back. Strikes already queued at the moment of the
change were stamped under the old speed and are dropped rather than read under the new one.

**The latency compensation is a real-world delay and has to be scaled too.** `audio_latency_offset_ms` is the sound card's buffer plus aubio's
analysis window — a fixed number of SAMPLES, indifferent to the practice speed — and was added to the song-time equation unscaled, so at 70 % it
over-corrected by 30 % of itself. Measured on the player's own 70 % run with a −220 ms offset: every strike landed **114 ms before its note**,
66 of that this bug — a third of the 200 ms hit window, spent before they had played anything; scaled it comes back to −48 ms, and at 50 % the
error would be 110 ms. Slowing a song down is what you do when a passage is too hard, and it was quietly making the scoring harder.
`_sync_offset_song_ms()` is the only reader; `K` measures in song time and divides before storing, so an offset calibrated at one speed holds at
every other.

`AudioCapture.start()` builds a **new** stream and a new ring every time. Called on a capture that is already running — which is what the
signal meter before the count-in does — the old stream is never closed and keeps writing into the same ring, so the counter advances at twice
real time. `_start_audio()` therefore always stops first.

**This is also why a diagnostic has to be told the practice speed.** A take played at 80 % is stretched against the written tab; read at
100 %, the first bar lines up and everything after it walks away. The player's own take read 22 % that way and **96 %** at the speed it was
played. `record_reference.py` now writes `tempo_percent` into the manifest (straight from the app's settings) and `analyze_play_along.py`
measures it when the manifest does not say.

## Seeking Must Not Reopen The Input Device

`seek()` and the loop restart used to close the sounddevice stream and open a new one, to give the matcher a fresh audio offset. On Windows
that is a real device open: the player reported the app freezing for about **ten seconds** after every arrow key, and a loop turn does the
same thing every few seconds. The offset was the only reason for it, and `_reanchor_audio_clock()` produces exactly that offset without
touching the hardware — see "The Two Clocks" above. Nothing else in a seek needs the stream restarted.

## When The Score Is Low, Say Which Half Is Low

A percentage cannot be debugged. The player's take scored **34.6 % in the app** and **97.4 %** through the identical detector and matcher run
over the recording offline — same audio, same song file, same hit window. Nothing on screen could say which of the two dozen steps in between
lost the notes, and the session before it was spent guessing at the wrong one.

Two things now answer that without another guess:

- **The completion screen names strikes heard next to notes credited** (`_heard_line`). Far fewer strikes than notes is the microphone path;
  as many strikes as notes with a low score is the matching. They are fixed in different places.
- **`D` writes a full run log** to `~/.pickhero/` (and every scored run writes one by itself). One line per strike — raw stamp, adjusted
  stamp, playback position, pitch, confidence, what became of it — plus every written note's final verdict, plus the header that explains a
  run: resolved sample rate, dropped buffers, gate, thresholds, tempo, offsets, filters. `matcher.strike_trace` is written only and never
  read back by the matcher.
- **It works from half a run, and says that it is half a run.** `D` is pressed at any moment and mostly will be: a song abandoned a third of
  the way in leaves two thirds of its notes PENDING, and hits over `notes_written` then reads as a catastrophe. So the header carries
  `notes_reached`, `notes_not_reached`, `reached_ms`, `played_to_the_end` and the loop, and the HUD says "up to 40 s". Same lesson as the
  stated practice speed: a number is only readable next to what it is a number of.

## What A Run Log Answered, First Time Out

The instrument paid for itself on the first run: **91.9 % (57/62)**, against 34.6 % on the run before it, with the log naming everything
that was previously a guess — gate -65 dB, 0 dropped buffers, 44100 Hz resolved, no fret filter, no muted string, 0 strings taken back by
the verifier, the clock anchored at 5.4 ms. Every candidate on the list was cleared by reading, not by trying things.

What it could NOT say is which change did it, because two things moved at once: the fixes, and the player regenerating the timing test
(their copy was the older 78-note build). The one difference nobody had considered is that the 34.6 % run had `record_reference.py`
capturing from the same interface at the same time.

**Measured since, and the recorder is innocent.** Two runs of the same song four minutes apart, one of them with `record_reference.py
--play-along` capturing from the same interface: the recorded run scored **98.4 %** (61/62) and the unrecorded control **88.7 %** (55/62,
six strings read a semitone flat in the eighth-note chords). Both logs show `dropped_buffers 0` and the same input level, so the second
stream costs neither audio nor clock. The 34.6 % run had a different cause, and the offline replay of that take reading 97.4 % says the
audio was never the problem.

The five notes still lost were all named by the log rather than inferred: a two-string power chord that arrived pitchless (fixed, see the
chord credit above) and two one-semitone misreads.

## The Rushing That Was Not There

Worth keeping as a warning about the reading, not about the playing.

A run scoring 91.9 % exported samples whose error **ramped** inside every fast passage — 0.8 % on quarters, 4.2 % on eighths, 9.2 % on the
eighth-note chords — resetting at each phrase. That is not a clock (a clock accumulates and never jumps back) and not scatter (it has a
direction), so it was written up as the player rushing, which is the oldest fault in the book and fits the shape exactly.

The next clean run, at 98.4 % with the input level fixed, shows **0.1 % over the same fifteen seconds**. Same player, same song, same
week.

So the ramp was almost certainly an artifact of unreliable pitches: when a strike is read as the wrong note it is attributed to whichever
neighbour it fits, and in a passage of repeating pitches the attribution slides along with it, which draws a ramp out of nothing. **A
timing sample is only worth as much as the pitch that anchored it** — so read `level_loudest_db` and the strikes-heard-vs-landed line in
the run log BEFORE believing anything the timing report says about playing. Whether the player rushes at all is currently unknown, and
the honest answer to give them is that it has not been measured.

## A Weak Input Does Not Lose Notes, It Renames Them

The obvious failure mode for a quiet signal is that strikes stop arriving. That is not what happens, and expecting it sends every
diagnosis the wrong way. Measured by attenuating the player's own play-along take in steps and reading it back through the real
detector — same audio, same code, only the gain changed:

| loudest hop (the number the HUD shows) | strikes produced | heard with the right pitch |
|---|---|---|
| -20 dB | 60 | 96 % |
| -32 dB | 56 | 96 % |
| -38 dB | 59 | 91 % |
| -44 dB | 58 | 83 % |
| -50 dB | 34 | 52 % |
| -56 dB | 5 | 9 % |

**The strike count barely moves until the very bottom; the pitch rots long before.** So a low-scoring run with plenty of strikes heard
is exactly what a weak input looks like — and also exactly what bad playing looks like, which is why the level is now written into the
run log (`level_loudest_db`, `level_median_playing_db`, `level_under_gate_percent`) rather than left to be guessed at. The knee is
around -38 dB and the collapse below -44, which is where `QUIET_PEAK_DB` comes from.

The HUD advice is bounded by the same measurement, and is **silent while the song is not running**: the peak decays once the playing
stops, so the completion screen used to report a level fault that was not there.

**Confirmed on the instrument.** The run before had 56 strikes heard and only 25 landing on a written note — the exact signature above,
strikes arriving with the wrong pitch. With the input turned up (`level_loudest_db` -10.2, median while playing -23.1) the same player,
same song, same code: **98.4 %, 61 of 62**, 45 timing samples, nothing ambiguous. The level was the whole of it.

## Neither Too Loud Nor Too Quiet, And Useless

The first run log the player ever produced from the EXE scored **7 of 127 notes reached**, and every number in it was noise except one line:

```
input_device   Mikrofonarray (2- Intel® Smart  — index default, 2 of 2 channel(s) at 44100 Hz
```

The laptop's built-in microphone array, picked up as Windows' DEFAULT recording device because no device had been chosen. The guitar was never in the signal path at all.

| | |
|---|---|
| room | **-37.3 dB** |
| median while playing | **-37.2 dB** |
| strikes in 59 s | 25 |
| **strikes carrying no pitch** | **24 of 25** |
| notes heard as themselves | 2 |

**A tenth of a decibel between the room and the playing.** The input sounded the same whether the guitar was played or not, which is the whole diagnosis in one comparison — and the app said nothing, because `_level_advice` had a rule for too loud (`peak >= CLIPPING_DB`) and one for too quiet (`peak < QUIET_PEAK_DB`) and the peak was **-9.2 dB**, comfortably between them. A room mic in a room with speakers in it produces loud peaks; that is not the same as hearing an instrument.

- **The threshold is the gate ceiling, not a number of its own.** A room needing `room + NOISE_MARGIN_DB` above `MAX_GATE_DB` is a room the detector cannot be protected from, whatever the player presses. That is a state, and it now has a sentence: *"Input is hearing the room, not the guitar — wrong device? Pick your interface with D in the song list."*
- **It outranks the automatic gate.** With the automatic on, `_level_advice` deliberately says nothing about the gate — but this is not about the gate, and there is no key on that screen which fixes it.
- **It never fires on the reference takes.** The four takes the automatic gate was fitted against measure rooms of about **-70 to -86 dB** — more than 13 dB of margin — and the empty-band case the gate advice already handles (a hot compressed signal, floor -26 dB) is a different quantity: the live floor BETWEEN strikes, not the room measured while the song is stopped.
- **The run log carries the verdict, not two numbers eight lines apart** (`input_hears_the_room`). The same rule as strikes-heard beside notes-credited.

**And the rest of that log was clean, which is the second half of the lesson.** `frames_over_budget_percent 0`, `mp3_worst_drift_ms 53`, `mp3_resyncs 0`, and the audio clock's 178-second leap between two strikes was a pause handled exactly as designed — the sample counter runs while the device stays open, and `_reanchor_audio_clock` put the offset back (the raw-to-adjusted offset is constant to 0.1 ms within each block either side of it). None of the app-side suspects for the picture/sound drift appear in it. **A wrong input device makes every other number in a run log unreadable**, so it has to be the first thing checked and the first thing the app is able to say.

## The Advice Was Telling Them To Press Two Keys That Undo Each Other

"It always shows me C and then X again. I am playing too quietly and too loudly." Both halves of that were true, and neither was about the
playing. `_level_advice` had two rules naming opposite keys — "barely above the gate, press X" (X lowers the gate 5 dB) and "background noise
reaches the gate, press C" (C raises it) — and a gate satisfying both needs `peak - floor >= QUIET_MARGIN_DB + NOISE_MARGIN_DB`, **18 dB**.
The tracked peak decays 3 dB/s and the floor recovers upward at the same rate, so between strikes a distorted rock signal is well inside 18 dB
and **no gate value exists**. Simulated over the player's own numbers: `X C X C X C…`, for ever.

C had no bound and the ceiling was **-20 dB**, so following the advice ratcheted the gate to the top in eight presses. What that cost, measured
on their run of a real song (1384 notes, 549 picks):

| | |
|---|---|
| audio discarded by the gate | **40 %** (8 % at -30 dB) |
| loudest hop / median while playing | -3.8 dB / -18.4 dB — the gate sat **1.6 dB under the median** |
| picks that produced a strike at all | 377 of 549 |
| **single-note picks heard** | **153 / 282 — 54 %** |
| **chord picks heard** | **224 / 267 — 84 %** |
| notes credited | 831 / 1384 — 60 % |

**The gate was set for the loudest thing in the song and it deleted the quietest.** Section by section the hit rate simply follows how many
strikes arrived: the clean single-note verses ran 0.39-0.56 strikes per pick and scored 11-30 %, the distorted chorus 0.78-1.07 and scored
55-89 %. A six-string strum survives a gate that a single clean note cannot reach, which is why the score looked like "chords work, solos do
not" and had nothing to do with either.

- **The gate has a band, and the band can be empty.** `gate_band()` returns above-the-room and below-the-playing, and `lowest > highest` is a
  real state — a hot, compressed signal has less than 18 dB to put a gate in. It has to be a state the advice can EXPRESS; being unable to say
  it is what made the panel ask for both keys.
- **When no gate satisfies both, the notes win.** A gate under the room costs spurious onsets, which the confidence filter and the candidate
  search already throw away. A gate over the playing costs the strikes themselves, and a strike that never arrives cannot be recovered by
  anything downstream. So X fires while the gate is above the band and C only while a real band exists to raise it INTO.
- **The property is asserted, not the wording.** Press whatever key the advice names, from any gate, over a grid of levels: it always stops,
  and never reverses direction. That is the thing that was broken; the sentence was only how it showed.
- **The ceiling is where the DETECTOR gives up** (`MAX_GATE_DB`, -50 dB). At a -44 dB loudest hop the pitch still comes back right 83 % of the
  time — see the table above — so there is nothing to be won by gating away audio that could still have been read. One clamp, in
  `set_noise_gate_db`, so the keys, the settings screen and a saved file all land in the same range; a stored gate above the ceiling is
  repaired on load, because it was only reachable through the bug.
- **The advice names the value to reach**, not just the key. `suggested_gate_db` puts it on the 5 dB grid the keys move in, and the run log
  prints the same number next to `level_under_gate_percent` — a percentage of discarded audio is only readable beside the value that would
  not have discarded it.

## The Gate Sets Itself, And Only Ever Downwards

"Can we build it so the gate adjusts itself?" Yes — but the measurement changed what it should adjust TO. Swept over the four real play-along
takes (`tools/sweep_noise_gate.py`, alignment and tempo fitted ONCE at -80 dB so a gate that deletes strikes cannot also choose the grid it is
judged against):

| gate | 20260824 | 20260818 | 20260819a | 20260819b |
|---|---|---|---|---|
| -80 … -55 dB | 43/62 | 42/62 | 27/62 | 44/62 |
| -50 dB | 43 | 40 | 27 | 41 |
| -40 dB | 42 | 41 | 27 | 35 |
| -30 dB | 39 | 24 | 12 | 16 |
| **-20 dB** | **24** | **0** | **0** | **0** |

**The response is flat across the whole safe range and then falls off a cliff**, and at -20 dB three of the four takes produce literally
nothing. So there is no optimum to hunt for — only a ceiling to stay under, which means a controller that hunts up and down is optimising
something with no gradient and can only do harm on the way up.

**The knee moves 15 dB between takes** — -55 dB on one, -40 dB on another — because it follows the interface gain, which is a knob on a box
the app cannot see. That is what makes this worth automating: not that the right value is hard to compute, but that it is different every
session and the player has no way to know it. And a gate costs nothing to keep low: a fully processed hop is **0.23 ms of its 11.6 ms**, so
there is no work being saved by discarding audio either.

- **The room is what the microphone hears while the song is NOT running**, including the count-in — the longest clean window a run offers,
  since the player is not meant to be playing yet. `gate = room + NOISE_MARGIN_DB`, capped at `MAX_GATE_DB`.
- **A low percentile of the PLAYING is not the room, and that was wrong for a day.** The run log estimated it as the quietest 2 % of the level
  samples. Measured across one session's takes, that percentile runs from **-35 dB on a dense passage to -94 dB on a sparse one**, against a
  recorded room of -73: it reports how busy the playing was. The log now prints the measured room or says `(nicht gemessen)`, and without one
  it suggests no gate at all.
- **Derived every song, not accumulated.** A value that only ever walks one way ends up wherever the last session left it.
- **Mid-song it can only ever come DOWN.** `_loudest_db` only rises, so the level it demands only rises with it: once satisfied the correction
  can never fire again, and it cannot flap the way the ADVICE it replaces did. Raising it mid-song could only delete strikes, and a strike that
  never arrives cannot be recovered by anything downstream.
- **Verified against the sweep it came from**: the rule picks -64, -78, -63 and -80 dB on the four takes and scores **43, 42, 27 and 44** —
  the best value in the entire sweep, on every take, not one note lost. `sweep_noise_gate.py` exits non-zero if that ever stops being true.
- **X or C switch the automatic off**, and so does the settings screen's own gate row. An automatic that silently undoes what you just set by
  hand is worse than one that was never offered. With it on, `_level_advice` says nothing about the gate at all — it would be naming a key the
  app is already pressing for you — and what is left there is the interface's GAIN, which no gate can fix and only a hand on the knob can.

## Ringing Strings Defeat Detection

Measured with one note per string at a time (a new note on a string physically stops the old one — a summed test that lets both ring is
the synthetic trap `CLAUDE.md` warns about, and it produced a wrong root cause before this was corrected):

| passage | sustain | pitch detected correctly |
|---|---|---|
| quarters moving ACROSS strings | damped | 8/8 |
| quarters moving ACROSS strings | left ringing | **3/8** |
| pedal riff, all on one string | left ringing | 8/8 |

A line that walks across the neck while the strings it left keep sounding is polyphony, and monophonic YIN reports one pitch for it. On one
string the problem cannot arise. The collector's `SKIP_FRAMES` is NOT the lever — sweeping it from 3 to 12 changes nothing, because the old
note is still physically present however long you wait.

Confirmed at the instrument, not only in simulation: the player reports that muting after every note makes far more of it register, and that the
first note registers reliably once the string is damped before the next one. Over the whole timing test the same split appears — **59 % with
everything left ringing, 100 % with each string damped as it is left**.

**The player's own takes do not show this at all, and that has to be said before anything is built on the table above.** Splitting every
written note in the three real play-along recordings by whether its predecessor shared its string:

| predecessor | pitch heard right |
|---|---|
| same string | 133 / 159 |
| **different string** | **40 / 40** |

Not one string change costs anything. The catch is that in `timing_test_100bpm.gp5` every string change sits in the SLOW opening section,
where the previous note has decayed long before the next arrives, while every fast passage stays on one string. So the takes cannot settle
it either way — they hold the easy half of the case and none of the hard half.

**Recorded and measured** (block 5 of `record_reference.py`, read by `tools/analyze_ringing.py`) — and the answer is not the one the
synthesis gave:

| line | exactly right | an octave out | a DIFFERENT note | no pitch at all | usable strikes |
|---|---|---|---|---|---|
| slow, damped | 12 | 0 | **0** | 3 | 80 % |
| slow, ringing | 7 | 4 | **0** | 2 | 85 % |
| fast, damped | 12 | 1 | **0** | 3 | 81 % |
| fast, ringing | 6 | 2 | **0** | 6 | **57 %** |

**Nothing ever comes back as a different note.** The synthetic 3-of-8 predicted wrong pitches and there are none — not one, in any take. What
ringing strings actually cost is strikes that carry **no pitch at all**, and only at speed: slow is untouched, fast loses 24 points. Octave
slips appear too, but the matcher grants octave equivalence on purpose, so they stay green and cost nothing on screen.

That changes the fix, and made the planned one wrong: there is no wrong pitch to correct, only nothing to credit. See "Rescuing A Strike
That Carries No Pitch" below.

**Two tools lied before they told the truth here, both by walking two lists in step.** `analyze_ringing.py` reported 16 % for the DAMPED
takes — the control, known to work — because one pitchless strike shifts every comparison after it; and the regression check then convicted
the rescue of inventing notes for the same reason. Both use Needleman-Wunsch now. **A tool whose control comes back broken is measuring
itself**, and neither number should have been believed for a moment.

## Rescuing A Strike That Carries No Pitch

A strike with no pitch is not evidence of nothing. On a line played across the strings without damping it is the commonest thing that
happens at speed, and the note was played — the ringing neighbours simply left monophonic YIN no single period to lock onto.

So when a strike arrives unpitched and a **single** note is written there, the matcher holds it (`_hold_for_rescue`) and asks
`ChordVerifier.confirms` whether that written pitch is present in the audio window. Confirmed, the note is credited.

- **It only ever acquits.** `verify` asks which of several expected notes each string played and can convict; `confirms` asks one question
  about one note and can only answer yes or stay silent. No intruder tier: with a single expected note there is no chord to be masked by, so
  "something else is louder" only says another string is still ringing, which is the premise rather than evidence.
- **A note already marked MISS can still be rescued.** The window trails its strike by ~380 ms by design, so the verdict arrives after the
  note has timed out; refusing it for being late would throw the evidence away for arriving exactly when it was always going to.
- **A chord is not rescued and a dead note is not either** — both already have their own rule, and neither needs audio.
- **Measured, with the damped takes as the control** (`tools/check_ringing_rescue.py`): fast ringing 8/14 → **12/14** (10/14 as first written up, which was
  the batched harness — see "Four Tools Batched What The App Interleaves"), and every damped take gains exactly **nothing**. A rescue firing on a damped take would be a note being invented, which is what that check exists to catch; it
  exits non-zero if one ever does. The chord takes and the play-along takes are unchanged.
- It closes about half the gap, not all of it (57 % → 71 %, against 81 % damped). The two strikes it cannot recover are the high A4, whose
  partials sit among the ringing lower strings' harmonics at a margin of 3-5 dB — too little to act on.

## An Arpeggio Comes Back As One Note, And It Is Not Any Of Them

The gate was fixed and the same song still scored 29 %. The run log said `level_under_gate_percent 0`, so nothing was being discarded — and
yet **53 of the 62 strikes that matched nothing written were flagged `subharmonic`**. That flag is the whole answer.

A subharmonic pitch is not a reading of one string. The detector folds it up from BELOW the guitar's range because several strings that are
ringing together share that period — so its value names the chord sounding in the room, not the note just struck. Reconstructed from the log
(a note rings until the next note on its own string, which the log gives):

| what was ringing | what came back |
|---|---|
| A2 + E3 + B3 | **A2** |
| G2 + D3 + B3 | **G2** |

Fifteen of the twenty-three testable cases are exactly the common period of the sounding set. It appears here and not in block 5 because
block 5 is a melodic LINE: consecutive notes are often dissonant and share no strong period. An arpeggio is the opposite — the tab writes
single notes that are meant to ring into a chord, and consonant intervals have a very strong missing fundamental. So the same passage that
sounds best is the one the detector reads worst.

- **Where the pitch says nothing, ask the audio.** A subharmonic matching nothing written is worth as much about the note just struck as no
  pitch at all, so it now goes where a pitchless strike already goes: `_hold_for_rescue`, and `ChordVerifier.confirms` reads the raw window
  and says whether the written pitch is really there. No new mechanism — the one built for ringing strings, offered a case it was never shown.
- **A subharmonic that DOES fit keeps its own rule.** It proves the strum outright and needs no audio; only the unmatched ones are held.
- **An ordinary wrong pitch stays wrong.** A clean reading of one string is evidence, and the presumption of innocence does not extend to
  ignoring it. The flag is what separates the two.
- **The controls are what make it safe, and they are not this song.** `check_ringing_rescue.py` (damped takes gain +0, +0) and
  `check_chord_credit.py` (every deliberate one-fret error still caught) both come back unchanged. `check_subharmonic_rescue.py` scores the
  four play-along takes through the real matcher with the rule on and off: nothing lost, one note gained.
- **That +1 is not the size of the effect and must not be quoted as one.** The timing test is single notes on one string, where the case
  barely arises; the player's own song is 53 unmatched subharmonic strikes, 51 of them sitting on a written note that missed. **The gain on
  that song is not measured** — there is no recording of it. Ask for `record_reference.py --play-along` before believing any number.
- **The control has to hold the rule against ITSELF.** The first version of `check_subharmonic_rescue.py` compared the rule against a matcher
  with no chord verifier at all, and reported a take losing a note to a rule that had not fired once — it was measuring the chord verdicts.
  `subharmonic_rescue=False` exists for that one purpose.

## The Onset Detector Never Heard The Arpeggio At All

With the gate fixed and the subharmonic rule shipped, the same song scored 29 %. The rule had fired 25 times and credited **nothing**, and the
reason was one line: `_hold_for_rescue` required **exactly one** pending written note. That was right for the case it was built for — a line
across the strings, where the tab writes one note at a time — and silently wrong for an arpeggio, whose written notes overlap by design. On the
player's take the window held two or three notes every single time. It now asks about the pending note whose own onset is NEAREST the strike;
holding one does not consume it, since `_apply_rescue` only credits a note still not HIT or CLOSE when the window lands.

That was worth +3 notes. The thing underneath it was worth ten times more, and it is not in the matcher at all.

**`onset_threshold` was 0.3 — aubio's default — and at that value the detector hears 37 % of the picks in an arpeggio.** A new note under a
ringing chord is a small change in spectral flux, so the onset never fires, and a strike that never arrives cannot be recovered by the matcher,
the verifier or any rescue. Swept over the player's own take (`tools/sweep_onset_threshold.py`):

| threshold | picks heard | right pitch |
|---|---|---|
| 0.40 | 29 % | 11 % |
| **0.30** (was) | **37 %** | 12 % |
| 0.15 | 57 % | 19 % |
| **0.05** (now) | **83 %** | 26 % |
| 0.02 | 87 % | 28 % |

**A single-note line is indifferent to all of it** — the timing-test takes read 93-100 % of their picks at every value from 0.02 to 0.40, and
only the count of spurious strikes moves. So the old value cost nothing on the material it was chosen against and most of the song on material
nobody had recorded.

Measured through the real matcher on that passage: **18 % → 39 %** from the threshold alone, **→ 44 %** with the rescue fix on top. On the four
timing-test takes with a fixed tab: 60/62 unchanged, **38 → 45**, **36 → 44**, 62 → 61. Every deliberate one-fret error is still caught, and
the palm-muted takes are unchanged.

- **`onset_min_interval_ms` was built, measured and removed in the same hour.** The theory was that a low threshold lets a decay re-trigger, so
  aubio's 50 ms minimum should rise. Above 100 ms it starts merging real chugs (the fast palm-mute take's 5th percentile gap is 75 ms), and at
  50 ms nothing needed fixing: every fixed-tab control passes. A knob that changes nothing is a knob nobody can calibrate.
- **A stored 0.3 is migrated**, the way a stored `buf_size` of 2048 is: there is no UI to set it, so the value came from the old default.

## The Rescue Was Asking A Question With Half The Facts

With the onset threshold fixed, the arpeggio's error budget is no longer about strikes arriving: 145 written picks, 134 strikes, **129 of them
on the grid**. Of the 86 notes that still failed, **53 are "a strike is there and its pitch is subharmonic"** and only 12 have no strike at all.
So the whole remaining question is what `ChordVerifier.confirms` does with those.

The funnel said 32 held, 24 asked, **8 confirmed** — and the reason for the 16 refusals is not what it looked like:

| why `confirms` said no | how many |
|---|---|
| the margin over the runner-up was under 8 dB | **14** |
| a different note won outright | 2 |

In those 14 the written note **won**, at -0.7 to -10.4 dB — practically the loudest thing in the window. It failed only because a rival
hypothesis a semitone or two away scored nearly as high.

**It scored high on partials that were not its own.** `confirms` passed `others=[]`, so every candidate could claim any partial in its bands,
including those of the strings still ringing. It was built for a line played across the strings, where the neighbours are decaying and it
hardly matters; in an arpeggio they are the loudest thing in the window.

- **The tab already knows what is ringing** — a note sounds until the next note on its own string — so the matcher passes it
  (`_sounding_beside`), and `_score` excludes those partials from every candidate. The same rule `verify` has always applied to the tones of a
  chord, now applied to the tones that happen to be sounding.
- **It cuts both ways, which is what makes it safe.** The written note's own score loses its shared partials too, and where its partials are
  entirely a subset of what is already ringing, it becomes unconfirmable and the rescue abstains. That is the presumption of innocence, not a
  loophole.
- **Measured: the arpeggio goes 43 % → 49 %**, rescues 8 → 16, on the player's own recording against the real tab. The chorus take is
  unchanged at 68 %, the damped control takes gain **+0**, every deliberate one-fret error is still caught, and no play-along take loses a
  note.

## Two Tools Measured Themselves, Again

Both were caught only because a control came back wrong, which is the third time in this project.

- **`MAX_QUEUED_WINDOWS` is 16, and every offline harness ignored it.** The app drains `get_strike_windows()` once a frame; the check tools
  pushed a whole take through `_audio_callback` and collected once at the end, so the queue dropped everything but the **last sixteen** strikes.
  On a 45-second take that is a quarter of them, and the verifier then appears to do nothing when it was never given anything to do — which is
  exactly what the first run of `check_subharmonic_rescue.py` reported. All four check tools now drain as they go.
- **`check_ringing_rescue.py` builds its tab out of the strikes** (`intended()` aligns what was detected against the line that was asked for),
  so a detector setting that changes how many strikes there are also changes the ground truth. Lowering the onset threshold made a DAMPED take
  appear to gain a note — the tool's own definition of inventing one. It pins `FITTED_ONSET_THRESHOLD` now: it tests the rescue, at the settings
  the rescue was fitted at, and cannot be read as a verdict on those settings.

## A Take Of The Chorus Could Not Be Read At All

The player recorded the section that was asked for and it came back reported as "the intro again". The recording was right; the alignment
could not express what it was. `best_offset_at` searched offsets from 0 to 30 s — where the SONG starts inside the recording — on the
assumption that a take always begins at the beginning. A take that starts in the MIDDLE of the song needs the opposite: an offset as negative
as the song is long. Forced into the only range it had, the search put a 45-second take of the last verse at the opening, where 48 of its 134
strikes happened to land, and every number after that was read against the wrong bars.

- **The search covers the whole song now**, and cheaply: the optimum always sits at some (strike − onset) difference, so those are the
  candidates. Histogram them at the match width, then search finely around the busiest few regions — eight, not one, because the true offset
  can lose the raw count to a dense passage that lines up with a different bar.
- **Re-read, the take is the chorus**: song 133-177 s, **153 of 153 strikes on the grid**, 555 written notes over 149 picks. The material
  that every chord question in this file needed and no recording had.
- **The old numbers for that take are void**, not merely imprecise. This is the second time a default in the alignment path turned a good
  recording into evidence of a broken detector, after `--play-along` guessed the song.

## A Take Is Only Worth Its Manifest, Part Two

`record_reference.py --play-along` took the song as an OPTIONAL argument defaulting to `timing_test_100bpm.gp5`. Run without it — which is how
it was explained to the player — it recorded 45 seconds of a completely different piece and wrote the timing test's name into the manifest.
Read against that tab the take scores **3 of 46 notes**, which looks precisely like a detector that has stopped working; read against the notes
reconstructed from the run log, **58 of its 60 strikes** land on the grid. The song argument is required now.

**A run log is a tab.** It prints every written note with its time, string and pitch, which is all that is needed to score a take of a song that
is not in `songs/` — `sweep_onset_threshold.py --run-log` reads one, and that is how the arpeggio above was measured at all.

## The Calibration Was Wrong And It Did Not Matter

Worth writing down because the obvious conclusion was the wrong one. The player's stored calibration had the A string at **54.87 Hz (A1, an
octave low)** and the high E at **109.83 Hz (A2 — the A string's pitch)**. `_correct_octave_jump` halves a frequency whose half lands within a
semitone of a calibrated string, so a clean A2 would be pushed below the guitar's range and come back flagged as a subharmonic. It looked like
the source of the subharmonic flood.

**Measured on the take, with and without that calibration: 29 subharmonic strikes either way, and one note different in sixty.** The halving
needs `confidence < 0.9` and the readings here are confident. So the calibration is a latent trap and should be re-run, but it explains none of
this — and a fix shipped for it would have been a fix for nothing.

## The Room Could Never Be Heard

The automatic gate shipped inert, and the run log said so in as many words: `level_room_db (nicht gemessen)`. The room is what the microphone
hears while the song is NOT running — and the input stream was opened by `_start_audio`, which runs when the count-in ENDS. There was never a
moment with the device open and the song stopped, so the estimate never reached its minimum sample count and the gate never moved.

- **The stream opens when the count-in BEGINS.** That is the window the design was written around; it just was not open yet.
- **And `_start_audio` reuses it instead of reopening.** A device open on Windows is seconds — the freeze this project has now paid for at
  seeks, at the pause and at the instrument change. The two clocks are agreed by anchoring to `elapsed_ms()` rather than by restarting the
  counter, which is what `_reanchor_audio_clock` already did for every other case.
- **A feature that cannot be seen working is indistinguishable from one that does not work**, and the only reason this was caught in a day is
  that the log prints `(nicht gemessen)` instead of quietly printing a number.

## Eighty Percent That Does Not Feel Like Eighty Percent

"I think it is better now, but not good. From what turns green I have the feeling I was far worse than the 80 % it shows." That reading is
correct, and the run log says why. Between two runs of the same song, twenty minutes apart, only the onset threshold changed:

| notes in the chord | written | at 0.30 | at 0.05 | gain |
|---|---|---|---|---|
| 1 | 282 | 18 % | **50 %** | +91 |
| 2 | 88 | 58 % | 81 % | +20 |
| 4 | 532 | 73 % | **91 %** | +97 |
| 5 | 290 | 78 % | 82 % | +14 |
| **6** | **192** | **55 %** | **94 %** | **+74** |
| | 1384 | 59 % | 81 % | +296 |

The single-note gain is the arpeggio and it is real — scored against the true tab on the player's own recording, that passage reads 43 %
where it read 18 %. **The chord gain is a different thing entirely**, and it is not a measurement of the playing.

**A four- to six-string chord is credited from ONE strike.** The strum is heard; the fretting of the other five strings is not, and monophonic
detection can never report a second chord tone to confirm them. `chord_verify.py` is what polices that, and it can only convict a string whose
partials are not a subset of a lower one — which in an open chord is most of them. Over the whole song it took back **6 strings**. So at
711 strikes instead of 359, nearly every written chord has a qualifying strike near it, and nearly every chord goes fully green.

- **The two are counted apart now and reported apart.** `notes_heard_as_themselves` and `notes_credited_to_a_strum` in the run log, and a line
  under the score: *"389 of them were heard as themselves, 729 credited to a strum that was heard"*. On the player's run that is the whole
  answer — two thirds of the green rests on strums, not on notes. A percentage that mixes them cannot answer "was I really that good", and a
  player who feels the score is too kind is reading something real. Confirmed on the next run by the app's own instrumentation: **220 heard,
  657 credited to a strum**, from 239 productive strikes.
- **The run log now splits the score by chord size**, which is the line that makes it obvious: on that run, single notes **20 %**,
  four-string chords **94 %**. The percentage was never a lie; it was adding two different things.
- **And it cannot be lowered by checking the strings, because a missing string is not measurable.** The takes recorded for exactly this
  question say so (`tools/check_missing_string.py`): scored against the CORRECT shape, a power chord's omitted fifth reads **-48 dB against
  -21 dB** for one that was played — 27 dB apart, plainly separable. The same test on a six-string E major, with the high e left out, reads
  **-37 dB against -45 dB at the tenth percentile of the played ones**: a **14 dB overlap**, and the omitted string scores HIGHER than the
  played one does in the correct take. In a full chord the high strings' own partials are buried under the harmonics of the low ones, so
  there is nothing left to measure. No threshold exists, and "a chord with a string left out still passes" is therefore not a policy that can
  simply be reversed.
- **The number was not lowered, because nothing measurable says by how much.** The takes that fitted the chord credit are ISOLATED chords with
  long gaps, where a verification window always arrives; in a dense song at 273 ms spacing it often does not. Tightening the credit is
  therefore unmeasurable with the recordings that exist — and this project does not ship a threshold it cannot re-fit. What is needed is a
  play-along recording of a strummed CHORUS, not another arpeggio.
- **Two candidate fixes were built and thrown away for changing nothing measurable.** Narrowing the hit window from 200 ms to 80 ms moves the
  arpeggio by one note (43 % → 42 %). Refusing to let a strum's own second onset trim its verification window — a real effect, since an
  isolated strum fires again 53 to 181 ms later — leaves the window count on that recording at exactly 109 either way. A constant that changes
  nothing is a constant nobody can calibrate, the same reason `onset_min_interval_ms` lasted an hour.

## The Key That Wrote The File And Said Nothing

"Mit D passiert nichts." It was doing its job perfectly and never saying so. `_run_log_note` was drawn **only inside
`_draw_completion_overlay`**, so pressing `D` in the middle of a song wrote the file and put its confirmation on a screen the player would not
see for another four minutes. The same fault, twice over: `_auto_gate_note` was assigned in two places and **read nowhere at all** — the
automatic gate moved silently every song.

- **A note that expires, over the footer.** `_say()` puts one line on screen for `STATUS_NOTE_SECONDS`; `_status_note_text()` returns it only
  while it is still news. Both halves matter — a status message that outlives its situation is the fault this project already shipped for the
  MP3 offset, and one that is never shown is this one.
- **Leaving the song writes the run too.** Until now only reaching the last bar did, and nobody plays four minutes to the end while something is
  being diagnosed — so the run most worth reading was reliably the one that produced no file. `stop_audio` writes it unless the song already
  finished (which wrote its own). It says how far it got; that is what `notes_reached` is for.
- **This is the fourth time.** A backing track that silently does not play, a `U` with no line to name `Shift+U`, an automatic gate that shipped
  inert with `(nicht gemessen)` as its only tell, and now this. **A feature that cannot be seen working is indistinguishable from one that does
  not work** — and here it cost a week of diagnosis, because the file the whole investigation depended on was never being produced.

## Does The Picture Keep Real Time?

"Bei Takt 9 liege ich mit der Visualisierung bereits 300 ms zurück. Bis Takt 17 sind es nochmals ca. 300 ms." At 132 BPM in 4/4 that is bar 9 at
14.5 s and bar 17 at 29.1 s — **a linear 2.1 %**, from the first bars, not something that starts later. Two mechanisms produce exactly that and
they are fixed in different places: the tab and the recording disagreeing (measured at −1.08 % for this song — see the chapter above), or the
app's own clock losing time.

The picture advances by `perf_counter` deltas capped at `MAX_FRAME_STALL_S` (250 ms), so **every stalled frame is song time discarded** — a
machine that stalls scrolls slower than the wall, and the recording, which keeps its own clock in the sound card, walks away from it. That is a
picture falling behind sound, and it had no number.

- **`clock_real_s`, `clock_song_s`, `clock_ratio`, `clock_lost_ms`, `clock_stalls`** in the run log. Uncapped elapsed on one side, what was
  actually credited on the other, so the difference IS the time the cap threw away. A ratio of 0.98 says the picture ran 2 % slow and names the
  stalls that did it; a ratio of 1.000 says the app is honest and the divergence is in the files or in the recording's own transport
  (`mp3_worst_drift_ms`, `mp3_resyncs`, `mp3_worst_seek_ms`).
- **Not reset by a seek or a loop.** The question is what the machine did over the whole sitting, not since the last arrow key.
- Same rule as strikes-heard beside notes-credited, and as `frame_ms_median` beside `frames_over_budget_percent`: a percentage cannot be
  debugged, and two causes that look identical on screen have to be counted apart.

## Timing Diagnosis

Two numbers cannot say which timing problem a player has, so `matcher.timing_report()` (shown by **Y**) keeps the samples apart and names
one of five answers: `fine`, `latency`, `scatter`, `mixed`, `per_string`.

- **The histogram is the diagnosis.** One narrow hill away from zero is latency and K removes it; one wide hill over zero is the playing and
  no offset touches it; a split between strings is the detector, and one global offset cannot fix that either. The axis always contains zero,
  because how far the group sits FROM the beat is the thing being shown.
- **Only a note that really sounded its written pitch, on a pick of its own, may be timed** (`_times_its_own_strike`). A dead note has no pitch;
  a bent or sliding one leaves its written pitch deliberately, and the collector reports the pitch it moved TO; a hammered, pulled or slid-into
  one is never picked, so any strike credited to it belongs elsewhere. A hammer-on SOURCE is picked normally and still counts. This cost real
  damage before it was enforced: a run over the technique test put 18 of its 24 samples on technique notes, scattered by ±75 ms, and `K` built
  an offset out of it that then sat in the config for days swallowing a third of the real latency. Under the rule those 24 samples become 6 —
  below the minimum — and `K` stays silent, which is the right answer. Real songs keep 88-92 % of their notes measurable.
- **`K` and the HUD line that advertises it read the same verdict.** They used to apply different thresholds to the same samples, so the line
  could offer a key that then did nothing — the failure that teaches a player the panel lies. One helper answers both, and the test asserts the
  property rather than the wording: the line offers `K` exactly when pressing `K` changes the offset.
- **Nothing is claimed inside its own noise.** A median built from loose strikes lands twenty-odd ms off the beat by chance, and two per-string
  medians of a couple of dozen samples differ by tens of ms the same way. Both are tested against the standard error of a median
  (`MEDIAN_SE_FACTOR`) before being called an effect — the same presumption of innocence the chord verifier runs on.
- **The search radius narrows as the offset becomes known** (`_search_radius_ms`). A wide search over a riff repeating one pitch finds two
  equally good candidates and rightly refuses, which cost 61 % of all strikes; narrowing brings them back (39 % → 98 % on the timing test).
  A song with no pitch variety at all still measures nothing, and that is the honest answer, not a bug.
- **Verified against injected faults** — `tools/simulate_timing.py` plays a song with a known latency, jitter or per-string delay and checks
  the report names it. Change any threshold and re-run it.

## Techniques (bends, slides, legato)

`NoteEvent` carries what the tab wrote: `bend` as ((position 0..1, semitones), ...), plus `slide_to_next`, `slide_in`, `slide_out` and
`hammer_to_next`. Extracted in `tabs/loader.py` — from pyguitarpro's already-normalised effects for GP3-5, and by hand from the GPIF XML for
GP6, GP7 and GP8 (`_parse_gpif_notes`).

- **Drawn inside the note, badge above it** — the way Yousician does it, and the only thing a six-lane layout allows: a curve arcing out of
  its lane reads as a note on the neighbouring string. The white technique line always gets a dark shadow (`_draw_technique_line`), because
  white on the amber string is invisible and an invisible technique will not be played.
- **Scored so the drawing is not a lie.** A bend accepts the whole region it covers (`_build_pitch_ranges`), so a correctly played technique is
  never marked wrong for leaving its written pitch. A hammered, pulled or slid-into note is never picked, so it inherits its source's verdict
  (`_legato_credit`); waiting for a strike on it could only ever end in a miss.
## How Far The Bend Went

"Judging how FAR a bend went needs a pitch contour the detector does not produce" was wrong in one word. The detector produces one every
~11.6 ms, the audio thread already sends it (`is_onset=False` readings on the same queue), and the matcher was throwing it away at the top of
`process_detected_notes`. Nothing new is measured; the readings are simply kept.

- **It can only ever turn green into yellow.** The player's ruling: a bend that arrives short is a note played imperfectly, not a note missed.
  A bend on a note already CLOSE or MISS is left alone — there is nothing left to take away.
- **Two questions, both of which the player named.** Did it get there (highest reading against the written top, within a quarter tone), and was
  it HELD (the tab says how long the bend stands at its top; touching the pitch on the way past is not holding it). The hold is only asked when
  the tab writes a hold worth the name — a bend across a sixteenth has no plateau.
- **Neither convicts on silence.** Too few readings inside the note returns "unknown" and the note keeps what it was given. Absence of evidence
  is the commonest thing in this signal path, and the chord verifier learned the same lesson the hard way.
- **The thresholds are measured now** (block 6, 2026-08-23, 18 bends). `tools/check_bends.py` prints the window each has to sit in — worst
  correct take against best deliberate error — and then runs the real matcher over the same audio: all 12 correct bends green, all 6
  deliberate errors yellow.
  - **Tolerance 50 cents, and it cannot be tightened.** The player's correct bends land 7 to 51 cents ABOVE the written top — every one of
    them overshoots. A 40-cent band starts marking their own good takes down; the deliberately shallow take misses by at least 63. Window
    50-63, and the guessed 50 turned out to sit in it.
  - **Hold 30 % of what the tab writes, as one unbroken run** (gap tolerated, below). Correct takes run 43-100 % of the written hold; the
    not-held take reaches 0 %. The guessed 50 % was too strict and would have marked down a real take.
  - **Both questions are one-sided.** Did it reach the top, and was it still up there. Overshoot is intonation, which nothing here was asked
    to judge — and judging it would convict the very takes recorded to prove the rule works.
- **Three things the recording changed, and each was a wrong answer first:**
  - **Only picks are bends.** The onset detector fires again during a note's decay; those ghosts came back as bends that never left the
    written pitch, and the first run of the tool duly reported that correct and shallow bends overlap so no threshold could work. A real pick
    peaks at −6 to −8.5 dB and every ghost at −21 to −49. The app never had this problem — it reads the contour over the note's WRITTEN
    window, out of the tab — but the tool did, and a tool whose control comes back broken is measuring itself.
  - **An octave error is not the bend collapsing.** During a vibratoed bend the detector throws out readings 9, 18 and 36 semitones below the
    written pitch. Left in, they read as the pitch falling off a cliff. `BEND_STRAY_SEMITONES` drops them.
  - **A hold is a run, not a count and not a span.** Counting frames on target marks vibrato down (only 37 % of a vibratoed bend's readings
    sit within a quarter tone — it is played by releasing and re-bending). A plain span from first to last lets a bend flicked up twice pass.
    The longest run with a tolerated gap of 250 ms tells all three apart, and from 250 ms upward the reading stops changing, so the value sits
    on a plateau rather than a knife edge.
- **Measured where the hold is looked for, too.** Looking only inside the written hold window sounds stricter and is weaker: a bend let go
  early takes the note with it, the window then holds no readings at all, and the rule abstains for want of evidence — which let two of three
  deliberately-not-held bends through. The run is measured anywhere in the note; what the tab asks for is a duration, not a place.
- **Wait mode stops the collection**, because it pins every timestamp to one instant and a contour whose readings all claim the same
  millisecond cannot say how long anything was held — the same reason timing samples stop there.

- **A sliding note gives up part of its sustain** so the connector has somewhere to be; back-to-back notes otherwise leave a few pixels.
- `tools/make_technique_test.py` writes a GP5 stating exactly which technique is where, so a wrong drawing is the app's fault.

## Handing The Tab To An Engraver

A classic tab — six lines, fret numbers, and stems saying how long each note is — is music ENGRAVING, and this project is not going to grow a notation engine. **verovio** does it, is Python, ships as a wheel, runs offline, and renders 150 bars in **90 ms**; its timemap gives the millisecond of every note and its SVG carries an id per note, which is what a playhead and per-note colouring need. What it cannot do is read Guitar Pro. `tabs/musicxml.py` is the bridge.

**The packaging question was asked first, and of a rendered page.** verovio carries 20 MB of fonts and schemas, imports perfectly happily without them, and then renders nothing — the exact class of fault this project keeps shipping. `tools/check_verovio.py` loads a tablature measure and fails unless the SVG really contains tablature AND becomes ink on a rasterised page — the second half was added after a page that passed every check turned out to be blank on screen; the Windows workflow runs it, and the EXE answers `--check-engraver` after it is built. The run log carries `engraver` (`ready` / `absent` / `present but its data files are missing`), because the EXE is the only place the answer counts.

Two things had to exist in the reader before the bridge could be honest:

- **`NoteEvent.duration_quarters`** — what the tab WROTE. Milliseconds cannot be read back into a note value: a tempo change or a triplet makes it ambiguous, and a stem is drawn from the written value or not at all.
- **`MeasureInfo.beats` / `beat_type`** — 3/4 and 6/8 at one tempo are the same length of time and a different piece of music.

Four things were measured rather than assumed, each after the export looked fine and the times did not:

- **An empty bar must be given its length.** A bar with no notes collapsed to nothing and moved every bar after it: Bon Jovi lost **42 s** over the song and the timing test 6, with every onset count still correct. A `<rest measure="yes"/>` fixes it, and a bar rest is reading the tab, not inventing.
- **`<forward>` is not honoured in the timemap; a rest is.** A bar padded with forwards renders at the right length and reports the wrong times — a playhead that drifts while the picture looks right.
- **But a rest cannot sit where a note is still sounding**, and guitar tab overlaps constantly: a let-ring bass note under a run of eighths. That is what VOICES are for, and each onset now goes into the first voice whose cursor has reached it.
- **The bar's tempo travels with it.** Without `<sound tempo>` verovio assumes 120 BPM and every position it reports is wrong by the ratio. And it is computed from this bar's start to the NEXT bar's start, not from its own `end_ms`: the GP3-5 reader sets `end_ms` from the last BEAT in the bar, so a sparsely filled bar reads short and its tempo comes out too fast.

**And then the timemap turned out to be the wrong thing to measure against.** Chasing a tail of mistimed onsets through four wrong theories — each one measured, each one refuted — the isolation test finally said it plainly:

| one bar: quarter, quarter REST, quarter, quarter | verovio reports |
|---|---|
| as standard notation | 0, 2, 3 — correct |
| **as tablature** | **0, 3, 4** |

**On a tab staff verovio mis-times rests**, advancing two quarters for one and overflowing the bar; `<forward>` is not honoured there either. So neither mechanism for silence survives a tablature staff, and every number its timemap reports for one is unreliable. Nothing in the export was wrong: the same document engraves correctly and reports wrongly.

**That costs nothing, because the timemap was a convenience and never the authority.** The app already knows when every note sounds — from its own timeline, which is the clock everything else in this project is anchored to. What is wanted from an engraver is the PICTURE. So each exported note carries an id of ours (`n<index into timeline.notes>`), verovio puts it on the `<g>` in the SVG, and `note_positions` reads the pixel coordinates back: **1314 of 1314 and 746 of 746 notes found on the player's own two songs**. Time comes from us, position comes from verovio, and neither is asked about the other.

**Four diagnostics in a row measured accumulated drift and called it a local fault** — per-bar error, first-divergence-in-order, onset counts per bar — because every one of them compared milliseconds against a clock that had already slipped. Comparing `qstamp` (quarters from the start, tempo-free) found the real first divergence in one run. When a measurement keeps blaming whatever it looks at, it is measuring itself.

## The Zoom That Made A Bigger Picture Of The Same Thing

`ui/tab_view.py` engraves the song once per song and zoom — 0.2 s for a whole one, and **1314 of 1314 and 746 of 746 notes placed** on the player's two songs at every zoom level — and answers one question per frame: where is the playhead. Two things it has to get right, and the first was wrong until it was measured:

- **Zoom is the PAGE WIDTH, not verovio's `scale`.** Stepping the scale makes a bigger bitmap of the identical layout, and once it is blitted to the window nothing whatsoever changes on screen. Measured, the page width moves a real song from **2.1 to 10.4 bars per line**, which is what a zoom is for. The test asserts how far through the document the music reaches rather than the page count — the same song can fit on one page at two zoom levels and be laid out completely differently, which is how the first version of the test passed a broken feature.
- **Positions are fractions of the page, never pixels.** A page whose viewBox is 24000 units wide rasterises to whatever SDL felt like — 1320 px here — and a mapping that ignores that is out by a factor of eighteen while looking entirely plausible.

The playhead interpolates between the notes either side of the moment while they sit on the same line of the same page, and snaps otherwise: one sliding diagonally across a line break is worse than one that steps.

**The completion overlay takes no decision of its own.** Every caller checks whether the song is over; the page view called it as well as `_draw_hud`, which already does, so the score was drawn over the page on every frame and the whole view looked like it showed nothing but the end of the song. One call, one guard, and the docstring now says which.

**It is a MODE of the playing screen, not a screen of its own** (`Shift+T`). A second screen would be a second copy of the transport, both offsets, the loop, the tempo and the run log — and this project has already paid for four readers of one plan. `+`/`-` mean zoom there and scroll speed on the board, which is the same key meaning what the view it is pressed in is about.

**Getting it inside the frame budget took two measurements and neither suspect was the one that mattered:**

| | per frame |
|---|---|
| first version | **12.4 ms** (budget 16.7; the scrolling view costs 3.2) |
| after slicing the verdict loop to the visible notes | 12.0 |
| **after `convert()` on the page** | **4.1** |

The loop over all 1314 notes was the obvious suspect and worth **0.4 ms**. The whole cost was the BLIT: an SVG loads as a 32-bit surface with an alpha channel the display does not share, and blitting the visible band cost **8.36 ms unconverted against 0.26 converted** (the page comes from resvg now, and the arithmetic is the same). Half a frame budget spent on a pixel format. The slice stays, because it is right and because the test that pins it is cheap — but the lesson is the older one: the thing that is slow is not the thing that looks expensive.

And every page is scaled during the build, while the "engraving…" note is on screen: left until a page is first looked at, the scaling costs **50 ms at the page turn**, three dropped frames exactly where the player is reading. Two or three pages is a tenth of a second, once.

## The Page That Loaded And Was Never Drawn

"Tab View ist unsichtbar." The page was engraved, the playhead moved, the verdict dots were on screen in the right places — and between them
was nothing at all. Every check the project had passed, because every one of them asked whether the SVG existed.

**SDL's SVG loader accepts verovio's output, reports a sensible size, and draws almost nothing**: measured on a real page, **20 ink pixels out
of 1.2 million**. A real rasteriser draws the same page at **11 %** ink. The claim written down here that "pygame can load it — no extra library
needed" was made on a surface that loaded, and never on one that had anything on it. That is this project's own recurring fault, committed in
the sentence that warns about it.

- **`check_verovio.py` fails unless the SVG becomes PIXELS**, and counts them through the app's own path. A check that stops at "the file
  parsed" is the check that passed this bug.
- **It costs a few hundred ms a page**, which is why the whole build moved off the game loop.

**And the obvious rasteriser was the wrong one, which only the Windows build could say.** cairosvg shipped first, the suite was green, and the
release build failed one step later: `no library called "cairo-2" was found`. cairosvg installs perfectly happily on Windows and then finds no
cairo, because cairo is a system library nobody has — and bundling it into the EXE is the same problem one layer down. **resvg-py** is one
self-contained 1.2 MB wheel with nothing underneath it. Measured on three real songs, it draws the same page and draws it faster:

| song | cairosvg | resvg | pixels strongly different |
|---|---|---|---|
| timing test | 195 ms, 19507 ink | **140 ms**, 18467 | 0.003 % |
| canon | 566 ms, 103132 | **329 ms**, 97272 | 0.051 % |
| Demo_v5 | 844 ms, 114930 | **327 ms**, 109378 | 0.035 % |

The differences are antialiasing. **A dependency that cannot be installed on the target platform is worse than no dependency**, and the only
reason this was caught in an hour is that the release workflow renders a page and counts its ink on the machine that matters.

## verovio's Resource Path Is Thread-Local

Rasterising three pages of a real song is **3.1 s** — verovio engraves in 0.2 s and the rasteriser spends the rest — and three seconds in the game
loop is a frozen app, which this project has already shipped twice. So `_build_tab_engraving` starts a thread, `_take_tab_engraving` picks the
result up on a later frame, and the "engraving… 40 %" note moves while it happens.

**And on that thread verovio silently stopped working.** Its default resource path is set at import, in the main thread, and is **thread-local**:
on any other thread the toolkit constructs without complaint, loads the score without complaint, and renders **212 characters of empty SVG**
against 21712 with the path set. Nothing raises. The only tell is a blank page — the same failure mode as the loader above, one layer down.

- **`engrave()` sets the path itself**, every time, on whatever thread is about to build a toolkit.
- **`_engraver_state()` and `tools/check_verovio.py` now run their check ON a thread**, because that is where the app engraves. Asked on the
  main thread, both report `ready` for a build whose every page is blank — a self-check that cannot see the fault it exists to catch.
- The test that pins it engraves on a thread and requires notes on the page; it fails on the unfixed code, which is the only thing that makes
  it worth having.
- **A surface must be `convert()`ed on the thread that owns the display**, so the pages are rasterised on the worker and scaled and converted
  in `_take_tab_engraving`. Converted anywhere else, the display converts them again on every blit — the 8.36 ms against 0.26 ms above.

## Three Guitar Pro Generations, One Parser

GP6 (`.gpx`), GP7 and GP8 (`.gp`) all store the same GPIF XML and differ only in what they wrap it in: GP7 and GP8 use a zip, GP6 uses a
container of its own — BCFZ compression around a BCFS sector image. `tabs/gpx.py` unwraps that container and hands the XML to the parser that
already existed, so there is no second loader and a fix for one generation is a fix for all three.

- **`.gpx` was not even in the song list.** `GP_EXTENSIONS` had never included it, so the files never appeared to be opened in the first
  place — the format work was the second half of the problem, not the first.
- **A real GP6 file stops one byte short of the length it declares.** The decompressor must accept that rather than treat it as damage:
  refusing it rejected **13 of alphaTab's 35 GP6 test files**, and the missing byte is padding inside the last 4 KB sector that no file's
  contents reach. alphaTab swallows the same end-of-stream exception for the same reason.
- **Verified against all 35 of those files** — every one decompresses, parses and loads through `load_gp_file`, yielding 843 notes with 6
  bends, 16 slides and 54 hammer-ons. The committed tests build containers by hand instead, since the files are not ours to vendor; what they
  hold still is the bit order and the sector arithmetic.
- **Both bit orders are needed and they are not interchangeable.** The chunk headers are most-significant-bit first, the offsets and lengths
  inside them least-significant first. Getting one backwards decompresses for a while and then collapses.
- **GPIF writes a bend value of 50 per semitone** (the unit GP5 used, kept through GP8) and a bend position as a percentage. A middle point
  with no position of its own sits **halfway**, not at zero — at zero the bend scoring would ask the player to hold a pitch before the string
  has been struck.
- **`list_tracks` reads GPIF too.** Without it the track picker was empty for every GP6/7/8 file, because the caller asked the GP3-5 parser,
  the exception was swallowed, and "no tracks" looks like a song with one track rather than like a format nobody read.

## The Page Wandered A Centimetre Once A Second

"Der Screen wandert alle Sekunde rauf und runter um 1 cm. Das ist sehr irritierend." Two separate causes, and each on its own is enough.

- **A note's y on a TAB staff is the STRING it is written on.** `at_ms` returned the note's own position, so an arpeggio rotating over three
  strings moved the playhead up and down by the string spacing, and the scroll rule dutifully followed it. `TabPage.systems` groups the
  placed notes into ROWS OF MUSIC — the six string lines of one staff sit a small even distance apart and the gap to the next row is several
  times that, so the break is found from the spacing the page itself uses rather than from a constant that would need refitting at every zoom.
  `at_ms` returns the system's band now, and "the same line" means the same band, so the playhead also interpolates across a whole system
  instead of snapping at every string change.
- **And the scroll rule moved on every frame.** Keeping the playhead at a fixed height means scrolling continuously, which cannot be read at
  all. `_tab_scroll_for` HOLDS its position while the current system is fully on screen and moves only when the music has left it.
- **The playhead is drawn across the system**, the way every notation app draws it. A short tick at the note's own height jumps between the
  strings even with the scrolling held still.
- **Rounding the y values to 1e-6 put a note a hair outside its own row**, which then became a band of its own and the page jumped to it. The
  band's edges are compared against the very values that made them, so they are not rounded at all.

## The Stutter Follows The SEEK, And Our Own State Is Innocent

The player narrowed it themselves, and every clause is a measurement: *"Der Haenger kommt immer erst wenn ich gespult habe. Es ist egal ob
Midi und MP3 ein sind oder nur MP3. U aus und B aus helfen nicht. Erst App zu loest das Problem. A aendert auch nichts. Andere Songs — gleiches
Problem."*

That rules out most of what had been suspected. It is not a stuck MIDI note (it happens with MP3 alone). It is not the mixer (`Shift+A` closes
and reopens it). It is not the input stream (`A`). It is not the song. Turning both backings OFF afterwards does not clear it, so whatever a
seek does is not undone by silence.

**And our own state is innocent, measured rather than assumed.** 200 seeks through a real `PlayingScreen`, in batches, counting objects,
threads and frame time after each:

| | after 0 | 50 | 100 | 150 | 200 seeks |
|---|---|---|---|---|---|
| live objects | 40576 | 40575 | 40575 | 40575 | 40575 |
| threads | 1 | 1 | 1 | 1 | 1 |
| frame median | 1.68 ms | 1.82 | 1.78 | 1.83 | 1.83 |

Nothing grows. So the fault is in what a seek does to a DEVICE, which is the half this machine cannot exercise — there is no MP3 decoder, no
MIDI port and no real mixer here.

- **What a seek touches on the audio side is `pygame.mixer.music.play(start=)` and the MIDI port**, and nothing else.
- **The controller reset was made a PANIC-only thing.** `_all_notes_off` had grown to 48 messages per call — CC 120, CC 123 and CC 121 on all
  sixteen channels — and it is called on every seek, which a held arrow key produces 25 times a second. CC 121 also puts volume, pan and
  sustain back to their defaults, so a seek could change how the backing SOUNDS; that is wrong on its own terms, quite apart from the traffic.
  A seek now sends 32 messages and never resets a controller; `panic()` and `close()` still send everything.
- **The run log counts `seeks`**, because the variable the player identified as the trigger was the one number the log could not report.

**This is not a diagnosis and must not be written up as one.** What is established is where it is NOT.

## Shift+A Could Not Reach The Thing That Was Humming

"Audio reopened bringt nichts. Starke Störgeräusche und komisches Dauerbrummen bleibt bis ich die App schließe."

**Two things in this process make sound**, and the key that exists to make the sound sane again reached one of them. `output.reopen()` closes
and reopens the MIXER, which plays the recording. The MIDI synth, which plays the backing, is a different device on a different port — so a
synth still holding a note could be silenced by nothing short of closing the app, which is exactly what the player described.

- **`Shift+A` silences the synth first, then reopens the mixer**, and says which of the two it reached. "reopened; MIDI synth silenced" against
  "reopened; no MIDI output to silence" is the difference between two diagnoses, and a key that reports only success can settle neither.
- **CC 123 was not enough on its own.** It asks a note to RELEASE: a patch with a long tail keeps sounding, and a stuck sustain pedal keeps it
  sounding for ever. `_silence` sends **CC 120 (All Sound Off)** and **CC 121 (Reset All Controllers)** as well, on all sixteen channels.
- **`panic()` is a module function, not a method.** A player dropped without being closed still has its notes sounding and by definition nothing
  is tracking them; reaching the PORT is the whole point.
- **The run log names `midi_output`**, because a log that names only the mixer cannot say that a hum surviving `Shift+A` is not the mixer.
- **This is still not a diagnosis.** The hum has never been reproduced here. What changed is that the one key meant to fix it can now reach
  both halves, and that its message says which half it reached — so the next report is evidence rather than another round of guessing.

## The Recording Was Already There, And It Was The Chorus

"Hab ich dir nicht schon vor ein paar Tagen ein Recording von Leave a light on gegeben?" Yes — three, on 2026-08-30, and asking for another was
a failure to look. Two of them name the song in their manifest; one is 45 s of the CHORUS (song 132.5-177.2 s, 557 written notes), which is
exactly the "play-along recording of a strummed CHORUS, not another arpeggio" the chord-credit chapter above says was needed and did not exist.

**Read with the rescue funnel, it named a hole nobody was looking for.** On that take 153 strikes arrive, **92 of them subharmonic (60 %)** —
and only **28** were ever held for rescue. The other 64 sat on a written CHORD, where `_hold_for_rescue` abstains by design, and were dropped
outright.

- **"It goes where a pitchless strike goes" was implemented for one of the two places it goes.** A pitchless strike is offered to
  `_unpitched_chord_credit` FIRST and only held for the audio when no chord explains it. The subharmonic path skipped straight to the hold, so
  on chord-written material — which is most of a rock song — it did nothing at all.
- **A subharmonic is if anything STRONGER evidence of a strum than silence is.** It exists only because several strings are sounding together
  and share a period, which is the very thing being credited. The matched-subharmonic path has said so since it was written ("the strum itself
  is proven"); the unmatched one now says it too.
- **Measured on the chorus take: 66.4 % → 69.5 %** (370 → 387 of 557), and the funnel goes 9 held / 3 confirmed → 28 held / 9 confirmed.
- **All three controls hold.** `check_chord_credit.py`: every correct chord still credited in full, every deliberate one-fret error still
  caught. `check_ringing_rescue.py`: the damped takes gain **+0**. `check_subharmonic_rescue.py`: no take loses a note, and one timing-test
  take gains two.

**And a second finding that is NOT fixed, written down so it is not rediscovered.** The 20-second take produced **one verification window for
177 strikes**. It runs at 9 strikes a second with a median gap of 107 ms, and `_limit_pending_windows` drops any window trimmed under
`MIN_WINDOW_MS`; only 1 % of its gaps clear 255 ms. So on dense strumming the chord verifier and the rescue are both inert — not wrong, absent.
Both takes also show a hard floor of 64 ms in their gap distribution, which is a re-trigger and not a pick. Whether that is worth a separate
onset rule is unmeasured; what is measured is that the evidence never arrives.

## Four Tools Batched What The App Interleaves

Asked to improve the arpeggio, the first measurement was of the measuring instrument, and it was wrong by a third.

The app drains both audio queues **every frame**. All four check tools pushed a whole take through `_audio_callback`, collected the strikes and
the windows into two lists, and then handed the matcher every strike followed by every window. Two bounded structures make that a different
program, and both drop the OLDEST entry: `AudioCapture.strike_queue` holds 16, and `NoteMatcher._pending_rescues` holds 32. So a 134-strike
take arrives with 70 holds and only the last 32 can still be answered.

| the same events, the same code, only the ORDER | notes credited |
|---|---|
| batched (what the tools did) | **46.0 %** |
| interleaved (what the app does) | **61.5 %** |

**The app was never at 46 %.** Every arpeggio figure written down before this — the 43 %, the 49 %, the "8 held / 3 confirmed" funnels — was
measured through the batched version and understates the rescue. `check_ringing_rescue.py`'s fast ringing take is 12/14, not the 10/14 in the
chapter above.

- **`tools/take_harness.py` is the one implementation**, returning `[("strike", …), ("window", …)]` in arrival order. Four copies of one
  capture loop is the "four readers of one plan" fault this project has already paid for at the repeats and at the transpose.
- **This is the fifth time a tool measured itself**, after `analyze_ringing.py`, `check_ringing_rescue.py`, the four drift diagnostics and the
  `MIN_WINDOW_MS` sweep that gated on the value it was testing. The tell each time was a control that came back wrong; here it was a funnel
  reporting 42 holds that were never asked about on a take whose gaps clear the window floor 83 % of the time.

## Acquitting Is Not Convicting, And They Had One Threshold

With the harness honest, the arpeggio's remaining loss is the verifier: 15 refusals, and instrumenting every one of them says why.

| why `confirms` said no | how many |
|---|---|
| **the written note WON and lost on the margin** | **10** |
| a different note won outright | 4 |
| the written note was masked and unscorable | 1 |

In those ten the written note is the strongest hypothesis in the window — −1.4, −6.0, −6.2, −6.3, −7.9, −8.3, −9.9, −11.8, −13.9, −18.0 dB —
and is refused because a rival **one or two semitones away** scores within 8 dB of it.

`MARGIN_DB` is 8 because at 5 dB `verify` mis-called a correctly played low E. But **`verify` and `confirms` ask different questions**, which
this file already said in as many words and the code did not: `verify` must CHOOSE which note a string played and can convict, so it must not
be talked into the wrong one; `confirms` only asks whether the written note is present and can never do anything but acquit. Borrowing the
conviction threshold for the acquittal is the same class of mistake as `MIN_WINDOW_MS` being fitted against a floor that had since moved.

- **`CONFIRM_MARGIN_DB` is 2.0, and it is fitted.** The two populations separate cleanly: over the arpeggio take the 54 rescues where the
  written note wins have a worst margin of **2.2 dB** (10th percentile 6.2, median 12.6), and over the DAMPED control takes — where a
  confirmation is by definition a note being invented, since nothing was left ringing — exactly one candidate wins, at **1.2 dB**. The window
  is 1.2 to 2.2.
- **The value sits at the top of that window because the two mistakes are not equal.** Refusing a real rescue costs one note of credit;
  accepting a false one turns a wrong note green, which is the thing the player has already said the score does too much of.
- **Everything else is untouched.** `present_db` still governs whether the note is loud enough to be there at all, and a rival that really wins
  is still refused — the rule only ever acquits.
- **Measured on the arpeggio: 61.5 % → 67.1 %** (99 → 108 of 161), rescues 44 → 54. The strummed chorus take goes 388 → 396. Every control
  holds at the shipped value: the damped takes gain **+0**, all **7/7** deliberate one-fret errors are still caught, the palm-muted wrong take
  stays at **0/57** green, and no play-along take loses a note.

**What is left is not detection.** Of the 53 notes still missing on that take, **23 have a strike in the window that was credited to a
NEIGHBOURING note** — and the tab writes 145 onset moments where 132 strikes were heard, so most of those are picks that were not played rather
than picks that were not read. Crediting them would be crediting notes on no evidence. Nine are subharmonic strikes the verifier still refuses
and eight have no strike within 650 ms.

## Counting The Rescues That Did Not Happen

A run of an acoustic arpeggio scored 24 %, and answering "why" meant reconstructing the funnel by hand out of the strike table: 95 strikes,
**53 of them subharmonic (56 %)**, 12 rescued. That is the arpeggio case this file already has a chapter on, and the numbers are in line with
it — but the interesting question, which of the two ways a rescue is lost, could not be read at all.

- **Held but never asked** means the audio window never arrived, because the next strike came too soon and `_limit_pending_windows` trimmed it
  away. **Asked but refused** means the verifier could not find the written note in the sound. They are fixed in completely different places.
- The run log carries `rescue_held`, `rescue_no_window`, `rescue_asked`, `rescue_already_credited` and `rescue_refused` now.
- **The first guess was wrong and the measurement said so.** Gaps between strikes on that take: 5th percentile 174 ms, median 314 ms, and
  **91 % of windows clear the 200 ms floor**. So the windows were arriving and the loss is in the verifier, which is where the next attempt
  belongs.

## The Rhythm Cannot Place A Take Of A Song That Repeats Itself

`best_offset_at` scored an alignment on TIMES alone, and the docstring said why in as many words: fitting on pitch would assume the answer to the
question being asked. That is right about the danger and wrong about the alternative, and Kid Rock's "Rock On" settles it. Its verse repeats one
rhythmic figure, so on a 45-second take of it the rhythm does not merely tie — **it actively prefers the wrong bars**. The true offset ranks
**93rd** by strikes-on-the-grid, 48 against the winner's 66; its pitch agreement is **61 of 72 against 12**. Read where the times point, the take
scores **30 %** of its written notes; read where the pitches point, **86 %**.

- **The candidates come from both histograms** — where strikes pile up on written onsets, and where they pile up on onsets whose pitch they
  carry. Without the second the true place is never even a candidate.
- **The times still answer; the pitches may only OVERRULE them**, and only by `ALIGN_PITCH_DOUBT` (3.0). Over the eight play-along takes the
  ratio is 1.00-1.05 where the two agree, 1.83-1.93 where the pitch answer is WORSE (and once 0.51), and 4.51 on the take the times cannot
  place. The window is 1.93 to 4.51. Same shape as `TEMPO_DOUBT_RATIO`, and for the same reason: a criterion that is usually right must not be
  replaced by one that is occasionally better.
- **The evidence is an F-measure, not a hit count.** Counting only the strikes that find a note of their own pitch is free in a dense passage:
  a chorus writing six strings a beat has some note of every pitch class at nearly every moment. Measured, that moved the arpeggio take from its
  true place at song −1 s into a chord section at 125 s, where 615 notes sit under its 134 strikes. Both directions — what share of the strikes
  landed on a note of their pitch, and what share of the notes written in the covered stretch got such a strike.
- **A subharmonic is not evidence about a note.** It names the chord sounding in the room, which is the same reason the matcher never scores
  one. Counted in, 62 % of the arpeggio take's strikes voted for that dense chorus; counted out, the true place wins two to one.
- **Every other take is unmoved**, which is what makes the change safe: all seven earlier play-along takes align exactly where they did.

## A Song Is As Long As It Is WRITTEN, Not As Long As Its Notes

"Whats up ist am Ende nicht mehr sync. Stimmt die Songlaenge nicht zum Tab?" The right question, and the answer is that the FILES agree and
the app did not:

| | |
|---|---|
| tab, 80 bars at a constant 3.69 s | **295.4 s** |
| recording | 292.5 s, music from 2.3 s to 291.0 s |
| what the app called the song's length | **243.5 s** |

`Timeline.duration_ms` was the end of the last NOTE. This tab's guitar sits out the outro, so fourteen written bars carry nothing — and the
app then agreed the song was over **fifty-two seconds before the music was**. The picture stops, the recording plays on, and from the inside
that is indistinguishable from a sync fault. It is the length of the written piece now, or the last note where that runs past the final bar
line (a let-ring note may, and a song is not over while something is still sounding).

Measured across the songs to hand: "What's Up" **+51.9 s**, Kid Rock +1.6 s, the other two exactly nothing. So it is rare and it is total when
it happens.

**And the auto-sync still cannot place this song**, which is the other half and is not fixed by this: 5 of 41 windows readable, and the
unreadable ones cluster at exactly ±4 and ±8 bars — 14.8 s and 29.5 s — because the verse is one four-chord loop. See the chapter below.

## A Song With Four Chords And Nothing Else

"Whats up ist am Ende nicht mehr sync." The run log named it and the offline measurement confirmed it: `mp3_sync_points 4`, the last at **178 s
of a 243 s song**, and sections reading `+0.80% +2.56% +3.51%`.

Measured without the app (`check_song_sync.py`): **5 of 41 windows readable**, all of them before 2:48, at a fitted drift of **−3.0 %** where a
real mismatch is about 1. The song is a four-chord loop repeating every eight bars, so the chroma matches equally well fourteen, twenty-eight and
forty-two seconds away — the lag table is a staircase of exactly those. This is the hardest possible case for auto-sync and it is not going to be
solved by a threshold.

- **What the app can honestly do is say where its points stop.** `mp3_sync_covers` in the run log: the span the points span, and it as a share of
  the song. Beyond the outermost point the map extrapolates a slope fitted on whatever was readable, and "synced at the start, apart at the end"
  is exactly what that looks like from the inside. The count of points alone cannot say it.
- **`MAX_DRIFT_RATE` was NOT lowered.** 3 % is inside it and wrong, which is an argument for tightening — and one counter-example is not a
  calibration. The Godsmack chapter set 5 % deliberately generous, and moving it on one song would be fitting to that song.
- **The fix for a song like this is a hand-placed point near the end** (`Shift+S`), which is what every other tool asks for too.
- **And the diagnosis was about the FILES, not the song** — see "A Pure Loop Carries No Information, And This Song Was Never One". That tab was
  80 bars at one tempo with eleven carrying no note, against a 4:13 cut of a 4:55 piece. With a transcription of the right edit the listening reads
  the same song at 27 of 46 windows and covers all of it, so nothing below this bullet should be read as a property of "What's Up".

## Is It The Files Or The App? Answer That First

"The picture and the backing drift apart" has three causes and they are fixed in three different places: the tab is wrong, the recording is a
different arrangement, or the app's playback loses time. `tools/check_song_sync.py` settles the first two **without the app**, so the third is
only ever suspected once the other two are ruled out.

On the song that prompted it (Bon Jovi, "I'd Die For You", a Songsterr download against an MP3 of the video):

| | |
|---|---|
| tab | 147 bars, every one explicitly 4/4, **one** tempo automation of 132 BPM, no repeats, no jumps, no fermatas |
| tab length | 267.3 s — exactly what the app shows |
| recording | 270.6 s, **132.51 BPM** measured, CBR 192 kbps with an Info header |
| tab against recording | **-1.08 %, i.e. 2.6 s over four minutes** |

So the files agree and the 21 s the player sees is made in the app. Three things that measurement had to survive first:

- **Beat tracking on a full band mix is not a measurement.** aubio's tempo gave 136 BPM, a phase fit 137.8, an onset cross-correlation 133.1 —
  three answers on one file, none reproducible. Autocorrelating the onset envelope gives 132.51 and the same value in every 40-second slice.
- **Onsets do not survive a dense mix; CHROMA does.** Matching note attacks put 133 of 343 strikes on the grid and the best offset jumped
  between -39 s and +37 s at constant confidence. Comparing pitch-class energy instead gives a smooth curve with residuals under 0.4 s.
- **A pop song rhymes with itself, so a lag search always finds something.** Three of seventeen windows matched the wrong chorus, 14 to 28 s
  away. The first version gated them out by a confidence threshold — which had to be fitted per song and was therefore measuring the song. It
  fits a robust line instead (median over pairwise slopes) and prints the residual per window: the outliers are named, counted, and cannot move
  the answer. **Nothing pretends to identify an outlier in advance.**

`mp3_worst_drift_ms` is updated on every frame, not only at a correction, so a run log can carry the answer for the remaining case.

## The Offset Says Where It Starts, Not How Fast It Runs

A recording gets a per-song offset, and an offset is a constant: it can put the first bar in the right place and nothing else. When the tab and the recording run at different speeds — 1.09 % on the song this was built for, 2.7 s over four minutes — the offset that is right at the start is wrong by two and a half seconds at the end, and there is no value that is right at both.

**Shift+S takes the two.** Line the recording up near the start, line it up near the end, and the line between them is the speed. From offsets `O1` at song `S1` and `O2` at `S2`, `rate = rate_old x (1 - (O2-O1)/(S2-S1))`, and the offset is rewritten so the first point the player demonstrated does not move.

- **It goes into the LENGTH of the built copy, never into `time_scale`.** The scale is what makes one real second advance the song by `tempo` seconds — put a correction there and the notes scroll at the wrong speed, which is the one thing this must not do. `_mp3_build_tempo()` is `tempo x rate`, so the practice speed and the correction both land in `timestretch.build` and nothing else changes.
- **Measured end to end on the player's own files**, tab against recording by chroma:

| | Wanderung | gesamt | groesster Rest |
|---|---|---|---|
| original | **-10.85 ms/s** | **-2.67 s** | 423 ms |
| after the correction | **+0.00 ms/s** | **+0.00 s** | 464 ms |

  The systematic walk is gone completely; what is left is the band's own tempo moving, which nothing can follow. **A repair, not a cure** — and the HUD and this file both say so rather than promising sync.
- **`_mp3_source_fits` could not see it.** A rate correction changes the file while leaving `time_scale` exactly where it was, so the old check reported a fit and the copy was never built. `_mp3_loaded_build` records what the loaded source was made for; where it is unknown (a source this screen did not load) the scale still answers, but only while no correction is wanted.
- **And the stretch cache would have served the wrong file.** `cache_name` put the tempo in the readable part rounded to whole percent and hashed only the path — fine while the speed moved in 5 % steps, silently wrong the moment corrections move in fractions of one: 0.9891 and 0.9932 both read `099` and shared a file, so a second attempt at syncing a recording would have played the first attempt's copy. The tempo is in the hash now.
- **Two points closer than `MIN_SYNC_SPAN_MS` (30 s) are refused**, and the first point is KEPT — the offset moves in 10 ms steps, so over five seconds one keypress is 0.2 %, a fifth of the whole effect invented by the last key pressed. A rate outside 0.9-1.1 is refused outright and named: a real mismatch is about a percent, and playing a song at 80 % of its speed is indistinguishable from a broken recording.
- **Below 0.1 % nothing is built.** That is the threshold `stretch` itself gives up at, so a build would return the audio unchanged — five seconds of work bought with nothing.

## Two Clocks, And The Recording Is The One That Cannot Bend

"Trotzdem sind die Aufnahmen in anderen Tools wie Songsterr oder GoPlayAlong perfekt gesynct. Meine Annahme: Es liegt bei uns." That is a
proof, and it is right. The chapter above measured the drift correctly and then drew a conclusion the measurement does not support: **that no
cure exists.** A varying rate has no single correction — but it has a piecewise one, and every tool that solves this problem uses exactly that.

- **Go PlayAlong**: sync mode drags beats onto the audio; *"For most songs, 2–5 sync points are usually enough"*; auto-sync fills in the beats
  between the points the player set. The audio is never touched.
- **alphaTab**: a sync point is `(barIndex, occurence, ratioPosition, millisecondOffset)` — a place in the score and the millisecond in the
  media where it happens.
- **Guitar Pro 8**: the audio track has anchors set by double-clicking above the waveform, stored in the file.

All three warp the SCORE onto the recording. None stretches the audio. Integrated over the drift curve measured on the player's own song, the
worst error over four minutes:

| | worst error |
|---|---|
| one offset (the offset keys alone) | **1313 ms** |
| one offset and one rate (what shipped) | 241 ms |
| 3 sync points | 107 ms |
| **5 sync points** | **90 ms** |
| 9 sync points | 27 ms |
| 17 sync points | 7 ms |

Five points cross the 100 ms where picture and sound stop reading as one event. That is the whole design: nothing is modelled, every point is
a piece of the truth, and the line between two of them is the least that can be claimed.

- **The correction is applied to the TAB, never to the recording.** A recording's clock is in the sound card and can only be bent by seeking,
  and a seek is audible: following a 1 % warp that way means breaking the sound every five seconds for the whole song. The picture can be
  pulled by a fraction of a millisecond a frame and nobody sees it. **Correct the cheap side** — and that inverts what this app did, which was
  to seek the recording whenever it drifted 90 ms from a tab that was itself wrong.
- **So while the recording sounds, IT keeps time** (`_mp3_leads`) and `_follow_recording` pulls the song clock towards `song_at(recording)`.
  The pull is limited to `SYNC_PULL_FRACTION` (15 %) of the time that really passed, which is fifteen times the authority needed to track a
  1 % mismatch and still about one pixel a frame; past `SYNC_SNAP_MS` (1.5 s) it jumps, because that is not drift but a seek or a loop turn.
  `Mp3Player.update(correct=False)` says the recording is not to be touched, and the pull carries the audio anchor and
  `matcher.audio_offset_ms` with it — moving song time without them would put every strike out by the whole correction, 2.6 s by the end of
  that song.
- **The stretched copy is for the practice speed and nothing else now.** The sync rate used to be multiplied into `_mp3_build_tempo`, which
  rebuilt the whole file for one percent — seconds of work, silence until it landed, a cache entry per attempt — to apply ONE rate to a
  recording whose rate varies by a factor of three. Warping the tab does it for free, and leaving it in the file as well would apply it twice.
- **`SyncMap` is exact in both directions** and the test asserts the round trip: the recording is a piecewise-linear function of song time, so
  the inverse is piecewise linear over the same points. A segment's slope is bounded to `MIN_RATE`/`MAX_RATE`, so two points set close
  together cannot imply a rate that runs the rest of the song away.
- **Outside the outermost points it extrapolates** rather than holding a value: a recording drifting at the last point is still drifting after
  it, and the slope is bounded so it cannot escape. A point near the end is still worth more than any extrapolation, which is what every tool
  that does this tells its users.
- **The run log carries `mp3_sync_points`, `mp3_sync_sections`, `mp3_worst_pull_ms` and `mp3_leads`.** A large pull with few points says where
  the next point belongs; `mp3_leads no` says the map was never in play at all, which is a different fault from a map that is wrong.

## The Panel Grew Downwards Into The Footer, And Vanished On Reopening

Two faults in the sync panel, and the second is this project's oldest one.

- **It was placed at a fixed height and grew DOWNWARD.** Three lines reached the keyboard shortcuts and drew over them. The footer is drawn
  FIRST now and reports the y it starts at; everything at the bottom of the screen stacks upward from there, so a fourth line pushes the block
  up instead of into the footer.
- **Seventeen points do not fit across a window.** A line drawn wider than the screen is centred, so BOTH ends are cut — the first point and
  the last, which are the two that matter most. `_fit_line` shrinks the MIDDLE away until it fits.
- **A song opened with points already measured showed nothing.** They were stored and used all along; the panel simply started empty every
  session, so nothing on screen could tell a synced song from one nobody had touched — the most expensive setting in the app, invisible. The
  panel is rebuilt on load when the song has anchors, and stays silent when it has none.

## The Score Was Drawn Through The Section It Names

Two lines of the completion overlay were placed at fixed offsets — "New Best!" at +132 in the 28 px font, the weakest section at +140 in the
18 px one — so a run that was both a personal best AND had a weak section drew one through the other, by **26 px**. Each line had been laid out
on the assumption that the other was absent.

Every line is stacked on the measured height of the one above it now, and the block is centred as a whole, so a run with three recommendations
and one with none are both readable instead of one of them hanging off the bottom edge. Same rule as the footer and the sync panel, which have
each been fixed for this once already. The test asserts the PROPERTY — no two lines overlap, in the case where every one of them is present —
rather than any particular position.

## A Run Log That Says The App Is Innocent

The player's log after a "Tonabsturz", with 31 seeks in it:

| | |
|---|---|
| `frame_ms_median` / `frames_over_budget_percent` | 7.7 ms / **2 %** |
| `clock_stalls` / `clock_ratio` | **0** / **1.0000** |
| `mp3_resyncs` / `mp3_worst_seek_ms` | **0** / **0** |
| `dropped_buffers` | **9** |

**The picture kept perfect time and the recording was never re-seeked once.** So the two mechanisms this app has for making sound go wrong
were both idle while the sound went wrong. What did happen is on the INPUT side: nine dropped buffers, against zero in every earlier log, and
one frame of 146 ms.

**And `hits 0` in that log is not a detection failure — it is a seek.** The strike table is empty and every reached note reads `miss` because
`seek()` calls `matcher.reset()`, which clears the trace and puts every note back to PENDING; the sweep then marks everything behind the
playhead as missed. A log taken straight after spooling describes what happened since the last seek and nothing before it. `seeks` is in the
header for exactly this reason: without it, that log looks like the detector died.

## A Song That Rhymes With Itself Beat The Median

"Bei diesem Song habe ich 3x gesehen, wie das Bild links/rechts springt." Godsmack's "Awake", and the run log named it in one line:
`mp3_worst_pull_ms 4759` against a `SYNC_SNAP_MS` of 1500 — the picture did not drift, it JUMPED, three times, because the sync map it was
following was wrong.

**The map was wrong in a way the outlier filter was built to miss.** The nineteen stored points walked from **-10.2 s to +17.9 s** over five
minutes, in plateaus about 8 s apart — a metal song whose riffs recur, so window after window matched the WRONG repeat. Re-measured here from
the player's own files: 47 windows, lags stepping from +10.9 s down to -17.9 s.

A straight line fits that staircase at **-12 %** almost perfectly. So the robust line found nothing to call an outlier and kept all of it, and
`SyncMap` then spread the nonsense across the song at its own clamp — `+11.11 %` appears four times in that log, which is `MAX_RATE` exactly.

- **A median is robust to a MINORITY of wrong readings; it is not robust to a majority.** Whole clusters, each consistent with the next, are a
  majority. Two things fix it and both are needed: the fitted slope is bounded to `MAX_DRIFT_RATE` (5 %, five times the ~1 % a real mismatch
  measures), and the OFFSET is chosen by consensus — the line the most windows sit within `OUTLIER_S` of — rather than by the median, which
  lands between two answers and belongs to neither.
- **Pairs closer than `MIN_SLOPE_SPAN_S` (30 s) are left out of the slope entirely.** The offset moves in fractions of a second and the noise
  is comparable, so a pair five seconds apart implies any rate at all.
- **Measured on the player's own files: 19 points spanning 28 seconds become 5 points spanning 1.2 s**, at a fitted drift of +1.9 %, with
  11 of 47 windows usable. That song repeats too much for the rest, and saying "11 of 47" is the honest answer.
- **The panel now says what the points COVER** (`measured 0:10–1:15 of 4:58`). Beyond the outermost point the map extrapolates, and a song
  whose points all sit in the first minute is a song whose last four are a guess.
- **`mp3_snaps` is in the run log.** A pull nobody can see is the design; a jump is a fault, and without a count it is only ever a report.

## Three Seconds Wide, And Blind To A Spike Of One

"Like a villain synced falsch." The run log had the whole answer in two lines. Twelve stored points, and the sections between them read
`-6.83% +11.11% +0.66% -0.15% +10.29% -3.14% +0.45% +2.93% -0.24% +0.53% -0.05%` — one of them clamped at `MAX_RATE` exactly.

Fitted, the song's real drift is **+0.17 %, smooth, and nine of the twelve points sit within 52 ms of it** (MAD 44 ms). The other three are
spikes:

| at | lag | off the line | times the scatter |
|---|---|---|---|
| 28 s | -1767 ms | **-1349 ms** | 31x |
| 70 s | +215 ms | **+561 ms** | 13x |
| 118 s | -89 ms | +175 ms | 4x |

Every one of them was kept, because `OUTLIER_S` is **3.0 s — sixty-eight times the scatter this song shows.** Each poisons the two sections
around it. Dropping the three takes the map's worst error from **1352 ms to 52 ms**.

- **The fixed threshold was fitted against the wrong case, and correctly so.** It exists to reject a window that matched the wrong chorus,
  which lands 14 to 28 s away — so it has to be seconds wide, and is then blind to everything smaller. A threshold set for the worst thing it
  must catch cannot also be the threshold for the commonest.
- **The scatter the song shows is the only thing that says what a disagreement is.** `spike_tolerance` is `3 x MAD` of the residuals, bounded
  below by 100 ms (where picture and sound stop reading as one event, so a reading nobody could see is never rejected) and above by the old
  `OUTLIER_S` (so a genuinely scattered song cannot grow its tolerance until a wrong chorus fits inside it). The factor has to keep 52 ms and
  drop 175 ms, so anything from 1.2 to 4.0 works and 3.0 is the middle of what was measured.
- **It is one filter improved, not a second one added.** A local rate bound between adjacent stored points would catch the same three spikes
  and would be two answers to one question — the reason `onset_min_interval_ms` lasted an hour.
- **All the controls hold**: the zero-drift synthetic control loses nothing (its scatter is 9 ms, so the floor governs and the tolerance never
  binds), the Godsmack staircase still collapses to one plateau, and a real 1 % drift is still followed to within 0.2 %.
- **A map measured before this is still wrong**, because the points are stored. `Ctrl+S` re-measures.

## One Stretch For The Speed And The Pitch, Not One Each

Playing a Drop C song on a Drop D guitar shifts the recording, and `build` did that as its own pass before stretching for the practice speed —
so a slowed-down transposed song went through WSOLA twice. It does not have to: a pitch shift IS a stretch by the pitch ratio read back at that
ratio, and reading back is uniform, so it leaves every sample's position as a FRACTION of the file exactly where it was and the rate curve
composes with it unchanged. One stretch by `ratio / tempo_factor`, then one resample by `ratio`.

| four minutes of audio, +2 semitones | before | after |
|---|---|---|
| 100 % speed | 7.9 s | 7.8 s |
| **80 % speed** | **14.1 s** | **11.0 s** |
| 70 % speed | 16.6 s | 13.6 s |

**At full speed it saves nothing, and that is the honest half.** There was only ever one stretch there; the eight seconds is the pitch shift
itself, and 56 % of it is the FFT cross-correlation at the heart of WSOLA. Searching a downsampled signal would cut that and would change which
offsets are chosen — measurable only by ear, on a build nobody here can listen to, and the player's verdict on the current one is "klingt noch
gut". Not built.

Verified exact rather than assumed: length lands within **1.0000x** of what the speed alone would give at 100, 80 and 70 %, and the pitch
within **0.1 cents** of what was asked for. The length matters as much as the pitch — an unchanged one means every sync point and every offset
still describes the file.

## A Key That Walks A List Nobody Can See

"Das Blättern mit R und Sh+R ist merkwürdig. Kannst du mir anzeigen, was als nächstes kommt." Both halves were real, and the second explains
the first.

A Drop C song reaches six tunings — Drop A, A#, B, C, C#, D — ordered by pitch. `R` stepped through them **and wrapped**, so one press at the
top jumped five semitones to the bottom: a whole recording rebuilt, seconds of silence, for a tuning nobody asked for.

- **It does not wrap.** `R` means higher and `Shift+R` means lower, all the way, and an end of the list is a sentence — the same rule as the
  zoom key and the scroll-speed floor.
- **The HUD names the next one in each direction** (`R -> Drop C#    Shift+R -> Drop B`), with an em dash where the list ends. A key you press
  to find out where it went is bad enough; this one reloads the song and rebuilds the stretched recording, so finding out costs seconds.
- **One helper answers both**, so the line cannot advertise a tuning the key refuses — the same property `K` and its HUD line are held to, and
  the test asserts it over every position in the list rather than asserting the wording.

## Three Ways A Keyboard Can Say Shift, And Only One Was Asked

`Shift+U` opens the tuner from the song list with the search box open, and it did not work on the player's machine: the key arrived carrying a
capital **"U"** with **no shift bit in `event.mod` at all**, so the guard fell through and the letter went into the search.

Three signals now, and any of them is the request: the event's own modifiers (the normal answer), the live keyboard state
(`pygame.key.get_mods()`, which catches a stale `event.mod`), and the CHARACTER — a capital U is what was typed, however the layout produced
it. With caps lock on the two swap over, which is the price and is small: the letter is still typeable with shift held.

`pygame.key.get_mods()` needs the video system and raises without it, so it is wrapped. **A key handler that can raise takes the app down with
it**, and it is asked on every keystroke in the song list.

## Which Build Is This? Nothing Could Say

Three fixes in a row came back as "does nothing" — `Shift+U` in the search box, `Shift+C` in the song, and the footer that would not wrap. All
three were in the tree, under test, and green. All three were an older EXE, and each one cost a round trip to establish, because **nothing in the
app could say which version was running**: "is it fixed" and "did it reach the machine" were the same question with no way to tell them apart.

- **`build.bat` stamps the build** with the short commit and the time, `pickhero.spec` carries the file into the EXE, and `build_info.py` reads
  it back. Running from a checkout there is no stamp, so the git HEAD is read STRAIGHT OFF THE FILESYSTEM — no subprocess, because this is asked
  while the window is coming up and a build stamp must never be why the app is slow to start or fails to start.
- **It is in the run log (`build`) and bottom-right in the song list.** The log is what gets sent; the list is what the player can read without
  playing anything.
- **Neither answer is a crash.** No stamp and no git gives "unknown build", which is itself information.

The stamp is generated, so it is gitignored: it describes one machine's build and never belongs in the tree.

## The Footer Was Wider Than The Screen, So Both Ends Were Gone

Twenty-three keyboard shortcuts are **2986 px** of text and the player's window is **1911**. `_blit_footer_lines` shrank the font until the
widest line fitted -- and when even the smallest still overflowed by a thousand pixels it drew it anyway, centred, which cuts BOTH ends. On the
player's screenshot the first entry and the last are simply not there, which is why a newly added key looked like a key that had never shipped.

It wraps at the `|` the entries already carry, so a shortcut is never broken across two lines and nothing is lost. A single entry wider than the
screen is left alone: shortening the text is a decision for whoever wrote it.

## One Helper For Every Way A Keyboard Says Shift

`Shift+U` needed three signals to work on the player's machine -- the event's modifiers, the live keyboard state, and the character -- because
the key arrived carrying a capital letter with **no shift bit in `event.mod` at all**. That was written up as a fix for one key, and it was not:
`Shift+C` then fell through to the plain `C` that raises the noise gate, for exactly the same reason, and every other shifted shortcut in the
playing screen was one report away from the same thing.

`shift_held(event)` is the one implementation now, used by all eleven of them and by the song list. **The class of fault is closed rather than
the two instances of it** -- which is what "one plan, four readers" means when the readers are keyboard shortcuts.

## The Diary Was Right And The Page Was Yesterday

"Wie lange habe ich heute gespielt? Davor waren es nur unter 3 min." Nothing was lost: the dashboard was rebuilt only when the APP closed, so
it described the state at the last close. Twelve sittings totalling 10.1 minutes read as three.

Leaving a song is where that question gets asked and is also where the sitting is written (`stop_audio` -> `close_session`), so the page is
rebuilt there too — 1.5 ms at a hundred sittings, on a frame that is tearing a screen down anyway, and after the write for the same reason the
one on the way out is. **A number that is right in the file and stale on the screen is indistinguishable from a diary that loses sittings.**

## Sync Points Belong To A RECORDING, Not To A Song

Seventeen points measured by ear or by Ctrl+S are the most expensive thing in a song's settings, and two ways of losing them were open.

- **Picking a different recording kept them.** Another rip has another intro and another encoder padding, so points measured against the old
  file put the new one out by seconds — while the panel still reads "17 points" and everything looks synced. Choosing a file at a DIFFERENT
  path now drops the points, the rate and the offset and says so; re-picking the same file after moving it keeps the work, because that is not
  a different recording.
- **`merge_stats.py` did not carry them.** A song measured on one machine had to be measured all over again on the other, which is the
  "a setting that moves house has to be followed into every reader" fault for the second time. `song_mp3_anchors` and `song_mp3_rates` travel
  now, under the same rule as the rest: an entry the receiving machine already has always wins.
- **Where they live:** `~/.pickhero/settings.json`, under `song_mp3_anchors`, keyed by the tab file's name without its extension. Written the
  moment a point is set, so nothing has to be saved by hand — and renaming the tab file starts the song over, which is what that key means.

## Sync Points Only Arrive If The Recording Does

`merge_stats.py` carries a song's sync points to the second machine, and they landed there useless: `song_mp3_paths` stores the ABSOLUTE path the
file chooser returned, so a settings file written on one computer points at a folder the other does not have. The app then reports the recording
as moved, and the most expensive setting in it sits beside a backing track that will not play.

- **A stored path that no longer exists falls back to a file of the same NAME in the songs folder.** Same name, same recording -- which is the
  rule the anchors already follow, since re-picking a file after moving it keeps the work. Nothing is dropped and nothing is written back: each
  machine keeps the path it was given, which is what lets the merge stay one-way and idempotent.
- **The name is split on both separators.** A backslash is not a separator on POSIX, so `Path(r"C:\x\take.mp3").name` is the whole string there
  -- and a settings file that travels between machines is the entire reason a name is being looked up at all.
- **A recording that is nowhere still reports its stored path**, so the app can name the file it cannot find. A path silently emptied is a
  backing track that vanished without a word.

## Five Points By Hand Before Every Song Is Not A Feature

Sync points work and the other tools ask for them, but placing five of them by ear before every song is a chore that will not be done twice.
The measurement that finds them already existed here as a diagnostic — `check_song_sync.py` compares the tab's pitch classes against the
recording's, window by window — so `audio/autosync.py` is the same measurement with its answer handed to the map instead of printed. **Ctrl+S**
runs it; `tools/check_song_sync.py --write-sync` does the same from the command line. It is one implementation, imported by both: two copies of
this would be two answers to one question.

- **The points that come out are all MEASURED.** The curve is thinned by Douglas-Peucker to the fewest windows whose straight lines still
  reproduce it to `SIMPLIFY_MS` (25 ms), so what is stored is a subset of what was read rather than a model of it. Measured on a synthesised
  recording with a known drift: 30 points at a 5 ms tolerance and 8 points at 25 ms give **the same worst error**, so the thinning costs
  nothing and the tolerance is not a knob anyone needs to turn.
- **The control that must read zero is what found the real bug.** A recording sitting exactly on the tab's grid came back saying **+50 ms with
  a scatter of only 10 ms** — a shift, not noise, and half the budget of the 100 ms this whole feature exists to get under. An analysis frame
  covers 8192 samples and was indexed by its FIRST one, so the recording's chroma reported everything half a frame early while the tab's
  chroma, built straight from note times, had no window at all. The two sides now describe the same stretch of time: recording frames are
  indexed by their centre, and the tab's chroma is smeared over the same span. The residual is **−25 ms**, stable across wildly different note
  envelopes, and it is left alone rather than tuned away — tuning it would be fitting to the synthesiser.
- **The lag resolution was coarser than the target.** The search stepped two analysis frames, which is 93 ms at 44.1 kHz and 186 ms on a
  stretched copy; measured, that quantisation alone left a **228 ms staircase**. Stepping one frame and finding the peak between samples with a
  parabola through three scores brings the worst error to **98 ms** and the scatter to ±9 ms.
- **End to end on that control: 710 ms of drift becomes 130 ms**, and 104 ms once the constant is nudged out with `Shift+N/M`. That is a
  synthetic control and must not be quoted as accuracy on real music — what it establishes is that the arithmetic recovers a drift it was never
  told about. The real number has to come from the player's own files, and `check_song_sync.py` prints the residual per window.
- **Two filters, answering different questions.** A window whose best lag beats its nearest rival by less than `MIN_MARGIN` could not tell one
  chorus from another; a window sitting further than `OUTLIER_S` from the robust line disagrees with all the others. Neither is a threshold on
  the correlation itself, which would have to be fitted per song and would then be measuring the song.
- **All the pitched tracks, not the one being practised.** A recording is the whole band, and matching a single guitar line against it throws
  away most of the evidence. Percussion is left out: a drum kit has no pitch classes, only noise across all twelve.
- **It runs on a thread with a percentage on screen**, because a four-minute song is a couple of seconds of arithmetic and seconds in the game
  loop is a frozen app — the bill this project has now paid at seeks, at the pause, at the instrument change and at the tab view.
- **"Could not read it" and "needs no correction" are different answers**, so the panel prints how many windows were usable next to how many
  there were. A feature that stays silent on failure is indistinguishable from one that does not work.

## The Band Did Not Play To A Click, And That Was The Wrong Conclusion

The player measured the picture against the recording bar by bar — and then measured it again at 70 % speed, where **the same bars were the same number of milliseconds out**. That one comparison settles what three sessions of guessing could not: anything the app loses (a stalled frame, a late resync) is proportional to REAL time, so at 70 % it would be 1.43x larger in song time. An offset that is unchanged in song milliseconds is a property of the FILES.

The app's own numbers say the same thing from the other side: `mp3_worst_drift_ms 53`, `mp3_resyncs 0`, `clock_ratio 0.9968` with all 1052 lost ms and all 7 stalls spent at startup. **The recording is played within 53 ms of where the song says it should be, and the picture keeps real time.** What is 1.7 s out is the tab against the music — which no clock in the app touches.

Re-measured on the chroma curve at a 6-second step:

| Abschnitt | lokale Wanderung |
|---|---|
| 0-60 s | -10.4 ms/s |
| 45-105 s | **-5.2** |
| 90-150 s | -7.0 |
| 135-195 s | **-17.7** |
| 180-240 s | -14.0 |

**The rate varies by a factor of three, so no single correction exists.** A 1995 rock band played to no click and the tab is a fixed grid at 132 BPM; the best possible stretch factor (+1.09 %) still leaves **423 ms** standing. That is worth having — it beats 2.7 s — but it is a repair, not a cure, and it must be offered as one.

- **The old verdict called this song "in sync".** `check_song_sync.py` compared the total drift against a guessed **3 seconds** and the song landed at 2.9 — so it printed "Tab und Aufnahme laufen zusammen" while measuring -1.08 %, and sent the whole investigation into the app. The threshold is `AUDIBLE_MS` (100 ms) now, which is where picture and sound stop reading as one event and is near the app's own 90 ms resync trigger. **A threshold nobody fitted is a threshold that will one day answer the opposite of the measurement it is made of.**
- **And the uniformity test measured itself first.** At `STEP_S = 15` a 60-second bucket held three windows, too few to fit, so the check fell back to a single bucket and reported a rate that triples as **steady**. The step is 6 s now and fewer than three buckets says "cannot tell" rather than "steady". Same lesson as `analyze_ringing.py` and `check_ringing_rescue.py`, for the fourth time.
- **The printed table is thinned, not the fit.** Every window is fitted; every fourth is shown, plus every outlier, because an outlier is the thing worth seeing.

## Leaving A Song Wrote The Log Twice

The player's upload had two logs one second apart for one run, and the second was **missing every mp3 line** while claiming to describe the same run. `stop_audio` is reached more than once on the way out — the screen is torn down and the state change calls it again — and by the second call the recording had been closed. `_run_log_written` guards the leaving path only: `D` is a request and must always produce a file.

## Every Bar Was Played Exactly Once

The player reported the picture and the backing recording drifting apart — synced at the start, about 25 s apart by 3:30, and **the same at 70 %
as at 100 %**. That last detail is the one that matters: practice speed stretches the picture and the stretched recording alike, so it cannot
open a growing gap. Something was missing from the song itself.

Searching the loader for `repeat`, `alternate ending`, `coda`, `segno`, `D.C.` returned **nothing at all**. Every bar was played once. A tab that
lines up with a recording only because it repeats is then shorter in the app than the music is, and the gap grows by the length of every repeat
that was skipped.

- **One plan, four readers.** The notes, the measure ranges and both backing-track extractions used to walk the bars themselves. `played_bars`
  answers "when is this written bar played" once and hands the same answer to all of them — four walks of their own is exactly how the picture
  and the backing would come to disagree, which is the same drift one level down.
- **The two formats are off by one from each other.** GP3-5 counts REPEATS (`repeatClose == 1` means go back once, so twice through); GPIF
  counts PASSES (`count="2"` means twice through). Read as a pass count, GP5's 1 means "play once" and a first/second-time ending never reaches
  its second bar. `Demo_v5.gp5` lost exactly one bar that way, which is how it was caught — so each format converts in its own reader and
  `BarRepeat.close_count` is documented as the number of times the section is PLAYED.
- **Bars are numbered by where they are PLAYED**, not where they are written. A repeated section is two passes on screen, and saying "bar 12"
  twice would make the weakest-section report name a place nobody can find.
- **Measured on the reference fixture**, which turns out to contain exactly the structure that was being dropped: `Demo_v5.gp5` opens with `|:`
  over bars 0-2 and a first/second-time ending. It now reads **771 notes over 52 bars against 729 over 49** — and bar 4, the second ending, was
  previously never played at all. The old number in the test was the bug written down. `canon.gp5`, which has no repeats, is unchanged to the
  note.
- **The GPIF side is verified by injection**: `|:` and `:|` added to bars 4-7 of a real file lengthens it by exactly four bars and 8.7 s, and the
  hand-built container in `tests/test_repeats.py` pins each convention.

## Playing A Drop C Song On A Drop D Guitar

"Wie schwierig ist es bei einem Lied die Stimmung anzupassen… im Idealfall muss man das Tab nicht anpassen, sondern nur die Tonhöhe des MP3s?"
The idea is right and the cheap half is cheaper than it looks: **Drop C and Drop D differ by a uniform two semitones, so the FRET NUMBERS DO
NOT MOVE.** The same shapes on a Drop D guitar are the same music a tone higher. The picture is untouched; what moves is the pitch the app
expects to HEAR and the pitch of the recording.

- **`Timeline.transposed(n)` shifts the notes and the tuning and nothing else.** Applied in `_load_song`, before the matcher, the MIDI backing
  and the guide track are built, so one transposed plan feeds all of them rather than each applying the shift for itself — the
  "four readers of one plan" fault this project has already paid for.
- **Only tunings of the same SHAPE can stand in for each other.** `uniform_shift` returns None for Drop C against Standard, because a Drop
  tuning has its sixth string lower relative to the others and no transposition expresses that. Moving a note to a different fret is a
  different operation and already exists (`tools/retune.py`). `reachable_tunings` is what the key steps through, so a player chooses a TUNING
  and never a number of semitones; DADGAD reaches only itself, and the key says so rather than looking dead.
- **`timestretch.pitch_shift` is the stretch we already had, read back at the pitch ratio.** The two length changes cancel exactly, and that
  matters more than it sounds: **an unchanged length means every sync point, the offset and the whole sync map still describe this file.**
  Nothing has to be measured again.
- **The shift is arithmetic and it is exact.** Measured against a sine of known pitch: +2, −2, +1, +5, −5 and +0.5 semitones all land within
  **0.23 cents**, a five-hundredth of a semitone. End to end on the player's own five-minute recording: built in **7.5 s**, length error
  **0 ms**, and the strongest pitch class moves 0 → 2 for +2 and 0 → 10 for −2, which is the whole point.
- **What it costs is not accuracy but the WSOLA artefacts the practice speed already has**, at a far smaller factor — a tone is 1.12 where
  50 % speed is 2.0. Whether that is acceptable on a full band mix is a question for ears, not for this file.
- **A shifted copy is a different cache entry**, because a transposed song quietly playing the untransposed copy is the fault the sync rate
  caused once already. `_mp3_source_fits` compares the transpose explicitly: the time scale cannot see it, since a pitch shift leaves the
  length exactly alone.
- **The HUD names both tunings** (`Tuning: Drop D … (written Drop C, +2 — R)`). The fret numbers on screen belong to the WRITTEN song, and
  without saying so they belong to a song nobody can find.

## Seven Strings On A Six-String App

Metal is written for seven and eight strings and this app plays six. The usual answer is "you need a seven-string"; the honest one is that the
notes usually fit anyway, because a seven-string in B standard and a six-string in **drop B share their lowest note**. `tools/retune.py`
rewrites the tab: every note keeps its exact MIDI pitch and only its string and fret change, which is arithmetic rather than arrangement.

Measured on the file that prompted it (I Prevail, "Blank Space", a real seven-string tab): both rhythm guitars, **1179 and 1884 notes, every
one of them fits**. The lead track loses four notes above the 24th fret and says which.

- **The tool checks its own claim.** It compares the multiset of pitches before and after: anything missing must have been reported as out of
  reach, and a pitch that appears where it did not before fails the run. A quietly transposed tab is worse than no tab.
- **A beat is placed as a whole, never note by note.** Two notes of one chord landed on the same string — impossible on a guitar, and
  undescribable in GP5: the played-strings byte has one bit per string, so one note is written and never read back and every byte after it is
  garbage. **The file would not open at all**, which is how it was found; reason alone had not.
- **A TIE has to follow the note it continues.** GP5 reconstructs a tied note's pitch from whatever that STRING was last playing, so a tie
  left behind when its predecessor moved reads back as a different note — one came out an octave low. The old-to-new string mapping is carried
  from beat to beat for exactly this.
- **The notes of a beat are written in string order**, because that is the order the reader walks them in.

## Muting (palm mutes, dead notes)

`NoteEvent.palm_mute` and `NoteEvent.dead` carry what the tab wrote; both come out of pyguitarpro AND out of the GP7 XML path, where they are
plain flags rather than a curve to reconstruct. They are separate axes — a chug riff mixes them — and neither implies the other.

- **A dead note has no pitch to check, so the strike IS the evidence.** Its written fret says where the fretting hand damps the string, not
  what will sound; scored against that pitch, every dead note in a tab was a miss however well it was played. `OnsetPitchCollector` now reports
  a strike that produced no pitch as `unpitched` instead of dropping it, and `_dead_note_credit` accepts any strike — pitched or not — for a
  written dead note. A muted strum across three strings is one stroke, not three.
- **A dead note never competes for a pitched strike.** It accepts any pitch, so left in the ordinary candidate list it swallows the strike meant
  for the real note beside it. It is held back and only catches strikes nothing else explains. It is also kept out of the timing report (its
  pitch never sounded, so the offset would be invented) and out of chord verification (the verifier would hunt for partials that were never
  there and convict a neighbour for their absence).
- **A palm mute does not change the pitch**, so scoring is untouched — the picking hand chokes the note, it does not transpose it. What changes
  is the drawing: the note is capped at `PALM_MUTE_MAX_HEADS` rather than ringing for its written length, because promising a ring that will not
  happen is how a chug gets read as a held note.
- **"PM" is badged once per run, not per note**, the way paper tab writes it and dashes it onward — a disc over every note of a muted riff buries
  the music under its own labelling. A dead stroke inside the run does not break it (the hand never leaves the strings); a silence longer than
  `PALM_MUTE_RUN_GAP_MS` does, so the badge comes back when the riff does.
- **A chug that comes back with no pitch is NOT credited — built, measured and removed in the same week.** The argument for crediting it was
  good: a palm mute is a note the tab TELLS the player to choke, a choked string sometimes gives YIN nothing to lock onto, and a chug riff runs
  too fast for the audio window that would otherwise confirm it (trimmed to the gap before the next strike, dropped under `MIN_WINDOW_MS`), so
  on exactly that passage no evidence can ever arrive. Every palm-muted take at the time was a power CHORD, where pitchless strikes really do
  run at 16-20 %.
- **Block 7 said the opposite for a single note.** On 87 correctly played chugs a strike arrives pitchless **3 times — 3.4 %**. On the take
  played a fret off, **3.5 %**: the same rate. So the leniency would have bought three notes in eighty-seven and paid by turning two wrong ones
  green, and being pitchless says nothing whatsoever about whether the fret was right. `tools/check_palm_mute.py` still reports the rate, and
  fails if it ever climbs back to a fifth of strikes — the point where the original premise would hold again.
- **What that recording did show is that a palm-muted low string is heard an OCTAVE above what was played** — 59 of 61 strikes. It costs
  nothing, because the matcher grants octave equivalence on purpose, and it is why scoring a chug take against the wrong tuning reads as zero
  rather than as an octave error.

## Reference Takes Are Only Worth Their Tuning

The block 7 chugs scored **0 of 87** the first time they were read, and nothing was wrong with the audio: the takes were played in drop D and
the manifest said E2. `record_reference.py` asked only for a UNIFORM tuning offset and told the player in as many words not to use a drop
tuning — which is not a thing to ask of someone who plays metal. They answered "standard", correctly, because five of their six strings were.

- **Ask for what varies, not for what is convenient to model.** The recorder now asks for the uniform offset AND for a dropped sixth string,
  and writes both into the manifest. Every tool reads `expected_midi` from there, so the fix reaches all of them at once.
- **A whole take set can be invalidated by one number** and it does not look like an error — it looks like the detector failing. The tell was
  that every strike came back exactly 10 semitones off, which is a tuning, not a mistake: real detection errors scatter.
- The existing session's manifest was corrected by hand rather than re-recorded (the audio is untouched, and the correction says so in a
  `corrected` field).

## A Tie Is One Note Written Twice

The player's screenshot: their tab holds a fret across two beats with a tie and a `let ring`, and the app drew **two notes side by side**. Both readers had half of it right and neither had the other half.

- **GPIF (GP6/7/8) played the continuation again.** `<Tie destination="true"/>` sits on the `<Note>` itself, not in the Properties block, and nothing read it — so the app asked for a pick the music does not contain, and every one of those was an unavoidable miss.
- **GP3-5 dropped it** (`note.type.value == 2`, skipped) **without lengthening the note it continues**, so a note held across two beats was drawn for one.
- **Neither made the note longer**, which is the whole point of a tie. `_extend_tied` finds the last event on that string and stretches it to cover the continuation; nothing is appended, because a tied note is not struck.

Measured on the player's own files: **Bon Jovi 850 → 746 notes** and **Papa Roach 1384 → 1314**. A hundred phantom picks in one song, every one of them scored as a miss, and the percentage they had been reading was built on top of that.

The control matters here as much as the fix: `tests/test_ties.py` builds the same file with the tie taken OFF and asserts it really is two notes of 2000 ms. Without it the class would pass on a loader that simply drops every second note.

**And the note was STILL drawn short, for a reason that had nothing to do with ties.** The player's file settles it: 1018 ties, no `LetRing` property anywhere — the "let ring" in the picture is a text annotation the file does not encode. The tie was merged perfectly (an eighth of 312 ms became 1562 ms, exactly the tied half note) and then the DRAWING threw it away. `_neighbour_gaps` returned `min(gap before, gap after)`, so a note was shortened by something that had already finished: 490 px of sustain cut to 98 px by an eighth note that came BEFORE it. A note can only ever run into the one that FOLLOWS it. Every long note after a quick one on its string was drawn short, in every song, since long before ties were touched — and the test pinned it, with `# backwards, not 800` written next to the assertion.

**A longer drawn note cannot push the picture and the sound apart, and it was worth measuring rather than asserting.** The drawn length is
read off the tab and touches no clock — not `_playback_ms`, not the audio anchor, not the recording's transport — so the only way it could
matter is by costing frames, and a stalled frame really is song time discarded (`clock_lost_ms`). Measured on 4000 notes of sixteenths, the
worst case there is: **1.72 ms a frame with every note plain, 2.34 ms with every note let-ring**, against a 16.7 ms budget. Six tenths of a
millisecond. What the player was seeing is the tab against the recording, which is the chapter above.

**And the last note on a string rang for ever.** With no neighbour to stop it the cap was `inf`, `int(inf)` raises, and the frame died — so
every song whose last note on any string is let-ring crashed when it reached it. It rings to the END OF THE SONG, which is a length.

**And "let ring" is a different thing that looks the same on screen.** The player's next screenshot showed the doubling gone and the note still short: a tie is one note written twice, but `let ring` does NOT change the written value — a let-ring eighth is still an eighth — it says the string is never damped, so the note sounds on until something else is played on it. Neither reader read it at all. It is `NoteEvent.let_ring` now, out of pyguitarpro's `effect.letRing` and GPIF's `<Property name="LetRing">`, and it changes the DRAWING only: the note is drawn up to the next note on its string, which is the cap every other note already has. Nothing about the scoring moves, because the pick is at the written moment either way.

## The Sound Went Bad And Only A Restart Fixed It

"Sobald der flatternde Sound (ist auch leiser) bei einem Song da ist, bleibt er auch bei jedem andern Song und auch bei nur Midi ohne mp3. Bei anderen Apps bleibt der Sound normal."

Every clause narrows it. It survives a song change, so it is not the file; it happens with no recording loaded, so it is not the time-stretch; other applications are unaffected, so it is not the sound card; a restart clears it, so it is **state this process holds**.

- **The mixer had no buffer of its own.** It was opened lazily in two places with pygame's defaults — 512 frames, 11.6 ms at 44.1 kHz — on a machine also running the aubio analysis thread, a WSOLA stretch and a 60 Hz game loop. A backing track is not a monitoring path and nobody can hear 46 ms of it, so there was nothing to be won by cutting it that fine, and a starved output is what "flattering" sounds like. `audio/output.py` owns the lifecycle and asks for 2048.
- **The run log named the input and said nothing about the output.** Device, rate, dropped buffers on one side; on the side the player was actually listening to, not a word. `output_device` now.
- **`Shift+A` reopens it, which is the experiment as much as the workaround.** If the sound comes back, the fault is the mixer; if it does not, it is the shared Windows device and no key in this app can reach it. Until now the only way to find out cost the whole sitting.

**This is not yet a diagnosis and must not be written up as one.** The buffer is the best-founded suspect and it has not been shown to be the cause — the fault has never been reproduced here, only reported.

## Three Things You Can Hear, Switched Separately

The MIDI backing is what the OTHER instruments play; `Shift+B` is the mirror of it — the written notes of the track being PLAYED, so the part
you are meant to produce can be heard while you learn it. They are separate toggles because they answer different questions, and somebody
learning a solo wants the second without the first.

- **Off by default.** Producing that part is the whole point of the app, and hearing it play itself on the first run would teach the wrong
  thing. The setting is remembered per player, not per song.
- **Built by running the same extraction the other way round** — the backing excludes the chosen track, the guide excludes every other one. No
  second code path to keep in step, and it costs no MIDI device: the output is shared.
- **`_midi_all()` is the only way the transport reaches them.** A seek, a pause, a loop turn, a tempo change has to move both or they drift
  apart, and a guide a bar out is worse than no guide. Going through one list is what stops the next transport call being added to only one.
- **A song without one says `—`**, the same as the backing, because a dash is the answer to "why does pressing it do nothing".

## Two Backing Tracks, Switched Separately

The MIDI backing is generated from the same timeline as the notes, so it cannot drift: it is told a position and plays the events at it. A
recording has its own clock, running in the sound card, and the only control available is "start from here" — so `mp3_playback.py` compares
where the song is with where the recording got to and corrects only past `RESYNC_MS` (90 ms), no more often than `MIN_RESYNC_GAP_MS`
(1.5 s). A re-seek is audible; correcting an error nobody can hear costs more than the error.

- **They are separate toggles (`B` and `U`), not one control cycling through both.** The player asked for it that way and the reason is the
  workflow: lining a recording up against the click means hearing BOTH, then switching one off. A control that goes off → MIDI → recording
  makes the state the job needs unreachable.
- **Its own per-song offset (`Shift+N`/`Shift+M`), with no global fallback.** An MP3 decoder emits encoder padding before the music and how
  much depends on the encoder that made the file, so nothing about one song's value predicts another's, and nothing about the MIDI offset
  predicts this one.
- **Its range is minutes, not milliseconds, and it needs three step sizes.** A recording is a different piece of music that happens to
  contain the same song, and the tab is not always the whole of it: a GP file holding only the solo has to be lined up against four minutes
  of music before it. `MAX_MP3_OFFSET_MS` is 8 minutes. `Shift+N`/`Shift+M` move 10 ms (what a sync is judged in), `Ctrl` a second (an
  intro), `Ctrl+Shift` ten seconds (reaching four minutes at a second a press is four minutes of pressing). The MIDI backing keeps its own
  offset on the plain keys, with `Alt` for a second — and its range is 10 s rather than the 400 ms it had, because 400 ms was chosen from
  what a synth and a sound card add, which is the wrong thing to choose it from: the tab and the backing do not always start on the same beat.
- **The offset reads in the unit it is judged in.** Milliseconds while it is a sync, seconds while it is an intro, minutes and seconds once
  the tab is only the solo — "-192.00 s" is not something anyone can check against a player's time display.
- **Practice speed is served by a stretched COPY of the file, not by playing it slower.** `pygame.mixer.music` plays at the recorded rate,
  and resampling to 80 % drops the pitch four semitones with it — so `audio/timestretch.py` makes a longer file at the same pitch (WSOLA:
  overlapping windows laid down at a new spacing, each slid to where it best continues the last) and `Mp3Player.set_source` is handed that
  instead. The player is told and reports SONG milliseconds throughout; the file's own time is `song × time_scale`, and `time_scale` is
  `1/tempo`. Every result is cached under `~/.pickhero/stretched/`, keyed by the file's size and mtime as well as the speed, so picking a
  different recording can never inherit the last one's stretch.
- **It keeps time, which is a different question from coming out the right length.** A file can be exactly 25 % longer and still put the
  beats in the wrong places. Measured with a click track at every speed: the spacing is off by **0.03 ms per second at worst — 5 ms over
  three minutes**. So when the recording feels out of sync, it is not the tempo; look at `mp3_worst_drift_ms` and `mp3_resyncs` in the run
  log, which say how far it actually wandered and how often it was pulled back. Individual transients scatter by up to 6 ms at 50 % speed,
  which is WSOLA sliding each window to where it best continues the last, and is the price of the pitch staying put.
- **Measured on the player's own guitar, not on a sine wave** (`tools/check_timestretch.py`): a chord, a fast line and a whole play-along
  take, at every speed from 90 % down to 50 %. The pitch moves by at most **15 cents** — a sixth of a semitone, and the size of the
  measurement's own precision — while the control column shows what merely playing the file slower would cost: **−182 cents at 90 % and
  −1200 at 50 %**. The length lands within 1 % everywhere. The check prints the width of its own correlation peak beside every reading,
  because on a sustained chord that peak is broad and a shift smaller than the width is not a reading at all.
- **It takes seconds, and the player has to be able to see them.** Measured: about 20 ms per second of stereo audio, so a four-minute song
  is five seconds here and plausibly three times that on a laptop, with the recording silent throughout. The first version said "one moment"
  and nothing moved, which is indistinguishable from a feature that does not work — and that is exactly how it came back. It shows the
  percentage now, and a build nobody wants any more is abandoned rather than finished: stepping the tempo down three times would otherwise
  build three copies before reaching the one that was asked for.
- **The recording is looked after while the song is PAUSED too.** `update()` returns early when not playing and the recording's update sat
  after that return, so a copy that landed during a pause was never swapped in and the progress line stood still until playback resumed.
  Pausing stops the music, not the work.
- **The stretch runs on a thread and the recording is silent until it lands.** A whole song is seconds of work, and seconds of work in the
  game loop is a frozen app — the fault this project already shipped once, when a seek reopened the input device. Playing on at the old speed
  meanwhile is not the lenient option either: it is a bar out within seconds. So the HUD says "fitting to 80 % speed" and the recording waits.
  A file SDL can stream but not decode into memory fails here and is named on screen ("convert it to OGG or WAV"), and a failed speed is not
  retried every frame.
- **Every failure is named on screen**: a file that has been moved, a decoder that cannot start from the middle of a file. A backing track
  that silently does not play is indistinguishable from a feature that does not work, and the player would go looking in the wrong place.
- **`play(start=)` really does seek — measured, not assumed.** A file whose pitch encodes its own timestamp, played from 5, 10 and 15 s
  with SDL's output captured to disk, comes back at the right pitch every time. So when a jump does not carry, the fault is in this app's
  path or in that particular file's decoder, and there is no point rewriting the transport. A decoder that cannot seek accepts
  `play(start=)` without complaint and starts from the top anyway, which is invisible — so a gap that stays open past
  `MP3_STUCK_DRIFT_MS` for `MP3_STUCK_FOR_MS` is named on screen rather than left to look like a dead key.
- **The file chooser is the operating system's, and the first one takes seconds.** Opened straight from the key press nothing is drawn in
  between, so the app just stops — indistinguishable from a dead key. The note goes up first and the dialog opens on the NEXT frame, once it
  has really been on screen. And every key repeat that arrived while it blocked was still in the queue afterwards, each one reopening it: the
  player had to cancel the same dialog over and over. Key repeat is 40 ms, so seconds of blocked frame are dozens of them; the keys are
  dropped when the dialog returns.
- **A song with no recording said nothing at all**, so the key that assigns one was invisible and `U` looked as though it had been removed.
  The line now names `Shift+U`. A feature that silently does nothing cannot be told apart from a broken one — the same rule as every named
  failure above.
- **A status message must never outlive its situation.** Picking a file set a note that outranks the ordinary HUD line, and nothing cleared
  it — so the offset the player was adjusting with `Shift+N`/`Shift+M` was never on screen at all, and the key looked dead. Notes are for
  what the live line cannot say, and they are dropped as soon as it can.
- **Pause silences it too, and that took a bug to notice.** Every route to the recording reaches `Mp3Player.seek`, and seeking STARTS
  playback — so nudging the offset on a paused song set the recording playing under a picture standing still, which is the one state the
  offset cannot be judged in. `_mp3_plays()` includes `self._playing` for that reason. Paused, `Shift+N`/`Shift+M` only store the value;
  the HUD shows it move regardless, so the key never looks dead.

## Skipping A Stretch With Nothing To Play

"Wie überspringe ich Leerstellen?" Measured first, over every track of the four songs to hand — because what a rest IS decides the constant:

| | inner rests >= 8 s | outro |
|---|---|---|
| the five guitar tracks | **1** (Kid Rock lead, 12.9 s) | 0 to 52 s |
| bass and vocal tracks | 2 to 5, running to 44 and 100 s | 17 to 67 s |

A guitar track's inner rests are either **4-6 s** — two bars, part of the music, and the player counts through them — or **12 s and up**,
which is a section it does not play, with nothing at all in between. So any threshold from 7 to 12 s picks out the same rests on this
material: `GAP_MIN_MS` sits on a plateau rather than on a knife edge.

- **`E` lands `GAP_LEAD_IN_MS` (3 s) before the next note**, not on it: there has to be time to read the fret and get the hand there.
- **The whole transport moves with it.** `seek` already carries the MIDI backing, the recording and the audio clock's anchor, so nothing new
  was needed — and a picture that jumps while the recording plays on is the sync fault this project has paid for several times.
- **A rest is measured from the END of the notes before it, not from their onset.** Counting from the onset finds three more rests on this
  material, every one of them a held note — and skipping over one would skip a note still sounding and still being scored.
- **The outro is the biggest hole and is deliberately not a jump.** 52 s on one song's lead guitar, 37 s on its rhythm track, and no next
  note to land in front of. It is ANNOUNCED instead ("Nothing left to play — 52 s of song to run"), because a picture scrolling through
  nothing looks exactly like a picture that has stopped.
- **A loop outranks it.** Jumping out of a loop would be undone by the loop itself on the very next frame, which is a key that looks broken.
- **The HUD says the rest is there and names the key**, only while the player is actually sitting in the hole. Announcing one before it
  arrives is noise on a line that is read at a glance.

## The Knob Had Two Ends And Named Neither

"Im Anhang ist ein Bild bei dem die Noten noch immer zu dicht sind." The layout is doing what it was built to do; the knob was turned the
other way and nothing said so. Measured across the factor range on the guitar tracks to hand:

| | 0.4x | 0.8x | 1.0x | 1.5x | 2.5x |
|---|---|---|---|---|---|
| Kid Rock lead, note pairs closer than one head | 5 % | 5 % | 5 % | **0 %** | 0 % |
| | 172 px/s | 220 | 275 | 412 | **683** |

**`-` is what makes the notes dense.** It buys look-ahead by pushing them closer together; `+` spreads them out by showing less of the song.
The HUD read `Scroll: 5.0 s ahead (0.8x, +/-)` — a number that sounds like a good thing, a factor, and two keys with no direction on either.
It names both ends now, and the head size, which is the thing being traded.

- **`SPACING_PERCENTILE` was measured and left alone.** Dropping it from 10 to 2 takes the Kid Rock tracks from 5 % and 4 % of pairs
  touching to 1 %, and costs a quarter to a third of the look-ahead — while changing **nothing at all** on the other three tracks, whose
  window is pinned elsewhere. That is a real trade with no free side, and the player already holds the knob; moving the default would spend
  every song's look-ahead on 3-4 points of density on some.
- **And one step of the knob was dead.** While the trade is live a step moves the window by 7-17 %; at 0.7x -> 0.6x, once the head is on its
  floor, it buys **1.7 %** — a number that moved and a picture that did not, followed by a refusal at the next press. The guard only refused
  a step worth under one MILLISECOND. It refuses anything under 5 % now, which is the middle of the gap between the live steps and the dead
  one. Same fault as "Slowing The Tab Down Did Nothing At All", one press further along.

## The Recording Kept The Tuning It Was Made In

"Wenn ich eine andere Stimmung wähle wird die Tonhöhe wohl nicht richtig angepasst. Es klingt zwar minimal anders, passt aber überhaupt
nicht zu den Tönen, die ich spiele." Correct, and it was one line. `_ensure_mp3_source` decided whether a copy had to be built from the
**practice speed alone**:

```python
if abs(wanted - 1.0) < 1e-3:        # "nothing to build"
    self._mp3_player.set_source(self._mp3_path(), ...)
    self._mp3_loaded_source_transpose = self._transpose
```

At 100 % speed that loads the ORIGINAL recording whatever the tuning — and then records the transpose it had **not** applied, so
`_mp3_source_fits` agreed and it was never rebuilt. The guitar sounds a tone above a backing at its written pitch, which is not a subtle
error and is exactly what was reported. The "minimal anders" is the tab, the MIDI backing and the guide track, all of which DID move.

- **The practice speed is not the only thing that makes the recording a different file.** The test is the speed AND the tuning.
- **And the memo in front of the cache had the same hole.** `_mp3_stretch_matches` compared `(tempo, path)` and not the transpose, so a copy
  built at +2 was handed straight back for the written tuning and the other way round. `timestretch.cache_name` hashes the semitones and had
  it right all along; it was the screen's own one-entry memo that did not — a second reader of one answer, disagreeing with the first.
- **Silent until the right copy lands**, the way a slowed-down song already is. Playing the unshifted file meanwhile is the one thing worse
  than silence, because it sounds like the feature working.
- The control is what makes it safe: at the written tuning and full speed, nothing is built and the original plays, exactly as before.

## Twenty-Five Steps A Second, For A Setting With Eleven Positions

"Ich drücke die Taste Bild ab einmal. Es zeigt kurz 95 % und springt dann auf 50 %. Drücke die Taste aber super kurz." Measured, and the
arithmetic is the whole diagnosis:

| | |
|---|---|
| `pygame.key.set_repeat(300, 40)` | a repeat every **40 ms** — 25 a second |
| practice speed | 50 % to 100 % in 5 % steps = **11 positions** |
| **holding PgDn to cross the entire range** | **700 ms** |
| scroll factor (22 positions) | 1.14 s |

One global repeat rate for every key in the app. That is right for an arrow key walking through a song, where the player is scrubbing, and
wrong for a discrete setting — and on top of it **a frame that stalls drains every repeat that arrived during it in one go**, so a single
press lands at the far end. The 95 % the player saw is the one frame that rendered between the first event and the burst.

- **Only REPEATS are gated, never the first press.** A key that feels dead is the fault this display has already been fixed for twice.
- **Coming off the key clears the gate**, so two deliberate presses both count. Exact where a timer alone would be a guess — the same reason
  `Shift+S` waits for its key to come up.
- **150 ms a step** walks the speed range in 1.5 s, which reads as a deliberate movement, and is nine times a frame, so a burst drained in
  one frame moves the setting by one step. The test presses the key ten times inside one frame and requires one step; it fails on the
  unfixed code, which is the only thing that makes it worth having.
- The scroll factor gets the same gate. It is the same fault, and two answers to one question is how this project has been bitten before.

## Two Complaints Pulling On One Knob, And Four Explanations That Were Wrong

*"Bei schnelleren Songs wird das Bild unscharf und ich kann Töne kaum erkennen"* -- after *"die Noten sind zu dicht"* the week
before. Two days went on this and the result is worth more than the fixes: **the complaint was never the frame pacing.** What
survives is the trade, one real drawing bug, two switches, and five refuted explanations.

**The knob cannot answer both, and that still holds.** Measured on the player's own tracks:

| | px/s | smear at 60 Hz | the notes |
|---|---|---|---|
| `-` 0.8x | 172 | 2.9 px | **denser** -- the complaint before this one |
| 1.0x | 275 | 4.6 px | |
| `+` 1.5x | 412 | 6.9 px | further apart |
| `+` 2.5x | 683 | 11.4 px | furthest apart |

Separation and smear are the SAME number in pixels, which is why he reports 1.5x as readable and worse at once. On the sheet
that trade dissolves, because there is no hit line -- see "A Sheet Has No Hit Line" below.

**And `-` does not reduce crowding at all**: the head is sized WITH the speed, so slower notes are smaller notes and the ratio
that decides whether two heads touch barely moves (47 crowded pairs at 0.6x, 47 at 1.0x on Thunder's lead).

### The one real bug: the fret number was behind the next note

`_draw_notes` drew head-then-number per note, so the following head landed on the number already painted -- in a fast run on one
string that is every number but the last. Heads in one pass, numbers in a second. **Asserted as the ORDER the surface is painted
in**, because a pixel count cannot say whether the white it found belongs to the covered number or to the neighbour, and a first
version of the test passed on the broken code for exactly that reason.

Measured per track, counting only pairs on ONE string (a head is never taller than its lane, so notes on different strings cannot
touch however busy the screen looks):

| track | pairs closer than a head | worst overlap | numbers part-covered |
|---|---|---|---|
| **Thunder lead** | 47 of 1813 | **61 % of a head** | **41, 22 of them in five seconds** |
| Bon Jovi distortion | 3 of 740 | 11 % | **0** |
| Kid Rock lead -- never complained about | 20 of 484 | 11 % | 5 |

**The COUNT does not discriminate** -- Kid Rock crowds its heads more often than Thunder. The severity and the clustering do. And
`_spacing_percentile(10.0)` means a tenth of every song is by construction tighter than its head: right for the look-ahead, and
it puts this fault exactly in the tail the percentile ignores, which is where a solo lives.

### Five explanations, each measured, each wrong

The frame cost on the player's two laptops ran 4.2 to 19.9 ms median, and it was attributed in turn to **persistence blur**, the
**build**, the **laptop**, and the **microphone** (with nothing to judge, `_draw_notes` asks the matcher for nothing). Two of
those were refuted outright; the microphone was dismissed and then turned out to be the only thing separating the slow runs from
the fast ones -- and that reading is itself unconfirmed, because `frame_ms` swings by a factor of two between runs on one machine
in one condition.

**That is the rule this chapter paid for three times in one session, and it is in the learnings section at the top: nothing
inside the run-to-run spread is a finding.** It was applied to `frame_ms` and then not applied to `frames_uneven_percent` an hour
later.

### What was built, and what it was worth

- **The gap BETWEEN pictures is measured** (`record_frame_shown` -> `frame_interval_median`, `frames_per_second_shown`,
  `frames_uneven_percent`). Unevenness against the run's OWN median, not against 16.7 ms: a steady 17.4 is a different report
  from an average 16.7 that is really 16.7 and 33.3 in turns, and only the second judders. A gap spanning a pause is dropped
  rather than charged to the first frame back. `record_frame_ms` times the WORK before `clock.tick` pads it, which is a different
  question and both are needed.
- **`Z` asks for vsync**, down a ladder -- `SCALED|RESIZABLE`, then `SCALED` alone -- because a no to one way of asking is not a
  no to vsync. **It is refused on this hardware by both ways**, which is established and closes that line of attack. Every mode
  change goes through one door (`_apply_display_mode`); the resize path used to call `set_mode` itself with the plain flags and
  assign the result to a local nobody read.
- **The log names the OUTCOME, not the request** (`on, window resizable` / `on, window fixed size` / `refused` / `off`), filled in
  by the window that actually opened, and deliberately NOT stored in the settings file: it belongs to this run on this machine.
  A run that LOOKED as though vsync worked was read that way until the player said the window could still be dragged bigger --
  which means the fallback ran and vsync was never on.
- **`Shift+Z` waits in two parts**: asleep until two milliseconds before the frame is due, then spinning. The spin is **a tenth of
  one core**, not the whole of it -- the first estimate said 60 % and nearly buried the idea, because it assumed the spin covered
  the entire wait. The due time walks forward by whole FRAMES so a long frame is caught up rather than pushing every later one,
  and a real stall resets it. The decision is split from the waiting (`_frame_plan`) and only the decision is tested: a busy wait
  cannot be tested by freezing time, and the first attempt hung the suite by trying.
- **Changing either setting throws the frame history away.** `_frame_ms` and `_frame_intervals` are rolling windows of a minute,
  so flipping the pacing inside that minute left the log averaging half of one mode with half of the other -- **the number could
  not have shown a difference however large it was**, and three runs were spent before the buffers themselves were looked at.
  `frame_intervals_measured` doubles as how long the mode has been running.
- **The HUD carries both settings, in the same words the log uses** (`Pace: steady (Shift+Z) | vsync: refused (Z)`), highlighted
  in the STREAK colour when either is away from default. Three measurements in a row were taken of settings that were not on,
  because the only places that showed them were a note that expires and a log written afterwards. **A setting under test must be
  readable AT the moment the measurement is taken.**

**Measured, both work:** vsync took unevenness from 12-18 % to 4, steady pacing from 4 to 2, and the jitter band from 2.9 ms to
2.0 -- reproducible, in the right direction, outside the spread.

**And the player still reported the same thing: *"Es ruckelt leicht und ist immer sehr schlierig. Geholfen hat nichts."*** The
pacing is within 2 ms of perfect and the complaint has not moved. What is left is `px/s ÷ refresh` -- 7.2 px at Bon Jovi's
432 px/s -- a property of a sample-and-hold display that no timing touches. **The judder hunt stops, by evidence rather than by
exhaustion.** The switches stay because they are right and cost nothing.

### The lever nobody had pulled, and where it was finally pulled

Head width and scroll speed were locked together (`window = spacing x usable_width / per_head`), so "the notes I have now,
narrower" could not be asked for. At 1.0x a 32 px head gives 66 % separation -- better than `+` delivers -- at 328 px/s instead of
492, a third less smear. It costs digit size (`MIN_FRET_DIGIT_PX` is 34 px because that is what a two-digit fret needs).

**It was never pulled on the scrolling board and it is what the sheet does**: there x owes nothing to the clock, so
`head_width_for` asks the MUSIC how wide a head may be and the ROOM how tall, and the two questions are answered separately. The
player confirmed `Shift+T` on the passage he could not read while it scrolled: no problem at all, because the page does not move.

## A Sheet Has No Hit Line

The scrolling view has one rule it cannot escape, and two days of this session were spent finding out that it cannot. **A note's x is its
time multiplied by a speed**, because the note has to arrive at the hit line at the moment it is played. So the distance between two notes
and the speed of the picture are THE SAME NUMBER, and every attempt to part the notes made the picture faster — which is the complaint that
started all this.

**The player found the way out, and it is not a knob.** A sheet that does not scroll has no hit line, so nothing has to reach a fixed point
at a fixed moment. **x is then free of time, and the PLAYHEAD carries the time instead** — running quickly through a sparse bar and slowly
through a dense one. The trade dissolves: every note can have the room it needs, at no cost in speed, because there is no speed.

`ui/sheet.py` is that arithmetic and nothing else — no drawing, so it is tested without a screen, and because two views will want the same
answer.

- **Proportional until it would overlap, then a floor.** Each gap is `max(gap_ms x per_ms, 1.18 heads)`. That single `max` is the whole
  idea: rhythm is visible wherever there is room for it, and legibility wins wherever there is not. A run of sixteenths therefore comes out
  EVENLY spaced rather than proportionally illegible, which is what an engraver does and what Songsterr does — read off the player's own
  screenshot of it, where a bar of sixteenths is visibly wider than the bar of crotchets beside it.
- **Rows are whole bars, justified to the line.** Bars are filled in until the next one would not fit, then the row is stretched to the full
  width rather than left ragged. A single bar too dense for a whole line is squeezed instead of dropped, and the row SAYS SO (`crowded`) —
  a silent overlap is the fault this view exists to end.
- **A note that is filtered out takes no room**, or a song with a fret limit is spaced for notes nobody can see.

The numbers this produces on the player's own songs are in the next section, measured on the real screens rather than on a
hypothetical 1200 px one.

### The view itself

Built. Two rows of music that do not move, the board's own coloured heads on them, and a playhead that runs unevenly across a line that
does not. Nothing in it is a second copy of anything: the clock, the keys, the matcher, the offsets, the chord cards, the HUD and the help
overlay are the ones the scrolling board uses, because none of them ever depended on the scrolling. Only the three things that need to know
where a note LANDED are new — the heads, the chord blocks, and the playhead.

- **The row in the hand is the top one**, so the row after it is always underneath and a line break is never a surprise. This is the rule
  the page view had to learn the hard way, one chapter down, and it was written here from the start rather than rediscovered.
- **It slides rather than jumps** (a quarter of a second, eased at both ends) — the same arithmetic the page view uses, extracted into
  `_glide_step` so the two cannot drift apart. The state is NOT shared: two views glide at once and switching between them must not make
  the other one jump. The snap distance is passed in, because a row of the sheet is whatever the head size makes it, so "too far to be a
  page turn" has to be counted in rows and not in pixels.
- **A note keeps the colour it lit up in, and NOTHING on the sheet is dimmed.** "Damit kann ich sogar super zurückschauen, wo Fehler
  waren" — and then, once it was on screen: "Die bereits passierten Noten werden ausgegraut. Lass sie einfach in der Farbe der Bewertung
  stehen ohne abdunkeln." The first build reused the board's colour path, which dims a note the moment it is done with — right there,
  because a note behind the hit line is in the way of the ones still coming, and wrong here, because on a sheet the row behind the
  playhead is the RECORD of the run and the only thing this view offers that a scrolling one never can. `_sheet_note_colour` does not
  dim: a judged note wears its verdict at full strength and keeps it, an unjudged one stays its own string's colour, and the playhead
  is what says where the music is.
- **The board under the notes is a fretboard, not a table.** The first build painted six alternating bands and no strings at all, which
  the player saw immediately: "Die Saiten am Griffbrett sind nicht mehr sichtbar." Alternating bands are exactly the look the scrolling
  view threw out — "the banding is what made the old display read as a table of rows instead of a fretboard" is a comment sitting in
  `_draw_lanes`, in this same file, and it was re-introduced anyway. One uniform panel now, with the six strings across it, thicker AND
  warmer towards the low E, and a wound string drawn as a dark core with a highlight so it reads as round rather than as a thick line.
  The thicknesses are the gauges of a light set (.010 to .046) divided by the first, scaled to the lane: **2 px for the high e against
  9 for the low E** on a 68 px lane. "Die tiefe Saite wesentlich dicker als die dünnste" is the strongest cue there is for which lane is
  which, and it works before a single fret number has been read.
- **Bar numbers and bar lines.** A sheet without them is a sheet you cannot talk about: "the run in bar 34" is how a passage gets found
  again and how a loop gets set.
- **The chords came along.** The grip cards are the board's own method, called unchanged. Only the BLOCK — the tint that says "these five
  notes are one grip" — had to be told where the notes ended up.

**The size is the one control, and +/- is it.** The head sets both how big a note is drawn AND how far apart two of them have to sit, so
one key moves legibility and bars-per-row together. The view OPENS at the size where two rows exactly fill the room there is
(`head_for_room`), which on the player's own machines is a **58 px head against 26 to 44 on the scrolling board**.

**The range goes down only, and the view opens at the top of it.** Two steps up were built, shipped and tried: "Verkleinern fühlt sich gut
an. Vergrößern macht keinen Sinn." They bought nothing the eye wanted and cost the row that shows what is coming, so they are gone rather
than left in as a way to make the view worse. What the five remaining steps do to Thunder's lead on the 1200 px screen — and this is the
answer to "can I set the bars per row with +/-":

| step | head | rows in sight | bars a row | row lasts | pairs closer than a head | tightest |
|---|---|---|---|---|---|---|
| 0.50x | 29 px | 3 | 6 | 8.9 s | 0 of 1620 | 35 px |
| 0.60x | 35 px | 3 | 5 | 7.5 s | 0 of 1592 | 42 px |
| 0.70x | 41 px | 2 | 4 | 6.1 s | 0 of 1549 | 49 px |
| 0.85x | 49 px | 2 | 3 | 4.5 s | 0 of 1486 | 61 px |
| **1.00x** | **58 px** | **2** | **3** | **4.4 s** | **0 of 1472** | **69 px** |

**Not one overlapping pair at any size, on either song.** The smallest step draws a 29 px head — still bigger than the 26 px floor the
scrolling view was pinned at — and parts every pair by at least 35 px, on the passage that started this whole session.

**Measured on the two songs this session is about, on the player's own screens, at the size the view opens at:**

| | head | rows | bars per row | row lasts | pairs on one string closer than a head | crowded rows |
|---|---|---|---|---|---|---|
| **Thunder lead**, 1920x1080 | 50 px | 84 | 3 | 4.5 s | **0 of 1486** | 0 |
| **Thunder lead**, 1920x1200 | 58 px | 86 | 3 | 4.4 s | **0 of 1472** | 0 |
| **Bon Jovi lead**, 1920x1080 | 50 px | 49 | 3 | 5.5 s | **0 of 1452** | 0 |
| **Bon Jovi lead**, 1920x1200 | 58 px | 49 | 3 | 5.5 s | **0 of 1452** | 0 |

**Thunder's solo had 47 overlapping pairs in the scrolling view, 30 of them inside five seconds. It has none here**, at a head bigger than
the scrolling view has ever drawn, with no speed spent — because there is no speed.

**The frame costs about two milliseconds more than the board's, and that is the whole story** — measured over 300 frames on Thunder's
lead at 1920x1200 with a matcher running, four runs:

| | median | worst tenth | worst |
|---|---|---|---|
| standard | 5.39 – 5.61 ms | 5.71 – 6.25 ms | 7.24 – 9.08 ms |
| hybrid | 7.17 – 7.30 ms | 7.52 – 7.69 ms | 9.19 – 10.65 ms |

**A retraction belongs here.** The first run of this measurement showed a 19.81 ms worst frame for the standard view against 7.58 for the
hybrid, and that went into this file as "the worst frame is two and a half times better". It was one outlier in one run: three further
runs put the standard view's worst at 7.24, 8.47 and 9.08. **Nothing inside the run-to-run spread is a finding** — this file's own rule,
written two chapters up after breaking it three times, and broken again here within the hour. The honest claim is the boring one: both
views sit at well under half the 16.7 ms budget, the hybrid costs about two milliseconds more, and the reason to prefer it is what is on
the screen and not what the profiler says.

The layout is built once per song, size and filter, never per frame; the drawing touches only the rows on screen. Both are held by tests,
because this display has had to move a loop out of the frame three times already.

**What it costs is a page turn every four to five seconds.** That is the trade, and it is the same one the tab view makes.

### Everything the board draws on a note

"Kann es sein, dass hammer-on, pull-off, bending etc. beim Hybrid fehlen?" It could, and they did. The sheet drew heads and fret numbers
and nothing else — no bend curves, no slide connectors, no legato arcs, no PM badges. **A view that leaves the techniques out is a view you
cannot practise a solo on**, which is the only thing this view was built for.

They cost almost nothing to add, because `_draw_slide`, `_draw_legato`, `_draw_bend` and `_draw_badge` take their geometry as arguments
and assume nothing about a scrolling board. What the sheet had to supply was the one thing it does differently: **where the technique is
going.** A hammer-on regularly points at the first note of the NEXT row, so `_sheet_next` is built over the whole song (with the layout,
not per frame — it walks every note), and `Row.x_at` clamps a target outside the row to that row's right edge. Which is what a technique
running off the end of a line should look like.

**Two things the sheet was quietly getting wrong, found while porting them.**

- **Note lengths.** The board chokes a palm-muted note to 1.3 heads and a dead one to a click, and lets a `let ring` note sound until the
  next note on its string; the sheet drew all of them at their written value. Its own comment says why that matters: *reading a chug as a
  held note is how a muted riff ends up played wrong*. And every note now leaves the same gap before its neighbour, without which a run of
  eighths renders as one unbroken ribbon. The numbers live in `sheet.py` as well as `scrolling.py` — this module may not import the
  drawing, since the drawing imports it — and a test asserts the two sets are equal, so they cannot drift apart in silence.
- **The loop was invisible.** The board shades the looped stretch; the sheet did not, so nothing said why the playhead kept going back to
  the same bar. The fret-filter trap in another costume. It shades across rows now, clamped by `x_at` at both ends, and a switched-off loop
  is shaded differently from a live one.

**Nothing is dimmed, marks included** — the same rule the heads follow. A badge that fades once its note is played takes half the record of
the run away, and the record is what the sheet is for.

The frame went from 4.5 ms to 5.2 ms median on Thunder's lead at 1920x1200, against a 16.7 ms budget.

### Three views, one key, one default

`Shift+T` walks all three — standard, hybrid, tab — because a view is chosen by LOOKING at it, so what the key has to do is keep going
until the right one is up. `O` → **View** sets which one a song opens in.

`_tab_mode` is a property over `_view` rather than a flag of its own. Two booleans have four states, three of them mean something, and the
fourth is the bug that gets shipped.

## The Screen Went Back To Being A Screen You Read Music Off

The player sent a screenshot of the hybrid view working and, in the same message, a list of what was in the way. Counted off that
screenshot: **eight lines down the left, two captions across the middle, six numbers down the right, and twenty-three keyboard shortcuts
across the bottom in two rows** — on a display whose entire purpose is to be read while both hands are on a guitar.

The rule he wrote, and it is a better one than the rule that produced the old HUD: **a line earns its place by saying something that
CHANGES and that nothing else on screen says.** Everything below follows from it.

### One line of keys, and each one carries its value

The footer is twelve entries now, and every one of them shows the state of the thing it names — the tempo you are at, the hit window in
force, the view you are in, the size you set — and **lights up when that is not at rest**. Twenty-three shortcuts with no values are not
a help system, they are wallpaper, and he read four of them.

The other thirty-odd keys moved into `H`, which is now the ONE place every bound key is written down. **The rule that every key is
documented did not go away, it moved**: `TestEveryKeyIsWrittenDownSomewhere` still reads `handle_event`'s own source, and now checks it
against `help_blocks()` — which had to be pulled out of the drawing to be readable at all. Adding a shortcut and forgetting to write it
down still fails in the suite.

### S, and everything about lining sound up

Six lines of sync arithmetic were permanently on the screen: the MIDI offset, the recording's offset, the strike-timing offset, the
fifteen sync points, the section rates, and the line telling you which keys change them. None of it is needed while playing; all of it is
needed while syncing. That is what a key is for. `S` opens it and `S` shuts it.

- **It is an OVERLAY, not room taken from the music.** The first build counted its lines in `_tab_room`, which is honest and wrong:
  less room means a smaller head, which means more bars on a row, which means different line breaks — so pressing `S` re-broke the music
  into a different page while you were looking at it. It draws over the bottom of the sheet instead, on a ground of its own, which is the
  part you are not reading while you line a recording up.
- **The warning built last session still gets out.** "The recording is guessed here, and it drifted 2128 ms where it was measured" is the
  one line that explains the picture at 3:49, and shutting it in a panel would make it invisible at exactly the moment it matters. The
  footer's `S: Sync` entry turns warning-coloured instead. One word is the whole signal.

### The tunings, on one line

`Tuning: CFA#D#GC  C#F#BEG#C#  DGCFAD  D#G#C#F#A#D#  EADGBE*` — the one being played in blue, the one it was written in starred. A tab in
Drop C played on a standard-tuned guitar is wrong on every single note and nothing else on screen says so.

The window is bounded by what a guitarist would actually do: **at most one step down** (further down is a floppy string, not a choice),
**up to three up**, ending at the standard-shaped tuning, and **never more than five**. The player's rule as written ("original in the
middle, one lower, three higher") does not survive contact with his own song — Bon Jovi is written in Standard, so there is nothing above
it and the original cannot be in the middle. What is invariant is the pair that must be there: **the tuning being PLAYED and the one it
was WRITTEN in are facts, everything else in the strip is a suggestion**, so the trim takes the suggestions first and only touches a fact
when both cannot fit.

### What went, and what was kept against instructions

Gone: the hit window, the scroll line, the frame-pacing line, the H/C/M breakdown beside the accuracy, the tempo caption in the middle,
and the view's own caption over the staff (bars-per-row, page number, zoom — all of it now beside the key that changes it).

Kept, and said out loud rather than done quietly:

- **The loop line, but only while a loop is on.** A loop silently repeating eight bars is the fret-filter trap in another costume, and no
  other line would mention it.
- **The streak**, moved to the right column under the accuracy rather than deleted — it is feedback, not chrome, and it only appears at
  three.
- **`S: Sync` in the footer**, which he did not list. A key nobody can find is a key nobody presses; that is this project's own rule.

### A second pass, from living with it

- **`U: MP3` was missing from the footer.** It is a sound you can hear or not, the same kind of switch as `B` and `Shift+B` beside it, and
  this player has already reported `U` looking removed once — when its line went quiet, the key looked unbound. A dash where there is no
  file, the same as the other two.
- **The help says what everything is set TO.** "G: hit window" is a key; "±150 ms" is the answer to the question you opened the page with.
  Every entry that names one setting now carries its current value in a column of its own — the view, the tempo, the gate, the fret limit,
  the muted strings, the tuning, each backing, the timing offset, the vsync outcome, whether the sync panel is open. It turns a page you
  read once into a page worth opening mid-song.
- **The grip cards were sitting on the top string.** On the scrolling board they hang above a lane band that starts halfway down the
  window; the sheet reaches into that corner. They are a tenth smaller now, and `_hud_top_used` counts them, so the music starts below
  them and the head shrinks to fit — the same measured-not-guessed fix the top margin needed one section up.
- **And the chord names on the sheet were unreadable.** The first build named every GROUP at 20 px, which on a song that strums sixteenths
  is twenty-four names across one row, each over the note heads. Three rules now, each from looking at the thing:
  - only where the chord **changes**, from the list built once per song — the same list the board draws from, so the two views can never
    name a chord differently;
  - **plus the chord in force at the row's left edge**, because a row whose chord started on the row above sits in front of you for four
    seconds saying nothing (the board never needed this: there the change itself scrolls past);
  - and **never a name that would land on the one before it** — measured on the player's screenshot, three changes inside a bar came out
    as "DadA/EF#", which is worth less than one name.

  The decision is `sheet_chord_names`, which takes a `width_of` callable rather than a font, so the rule is tested without a screen and
  the drawing cannot use different widths from the decision that placed them. The row's top strip grows from 20 px to 54 when the names
  are on, and `head_for_room` is told about it — otherwise the extra height is simply taken off the bottom row.

### Two things the cleanup found

- **The top margin was a constant.** `TAB_TOP_MARGIN = 150` was fitted to the old eight-line column. With three lines it left 90 px of
  empty window above the music and took it off the bottom row. It is measured now (`_hud_top_used`), the same fix `_tab_room` needed at
  the bottom for the same reason.
- **A feedback loop, caught by a test.** Putting bars-per-row in the footer's `+/-` entry made the footer longer, which can push it to a
  second line, which changes the room, which changes the head size, which changes bars-per-row. `test_a_second_frame_lays_nothing_out`
  failed with "laid out 2 times" — at 44.4 px and then 44.5. The number is not written there. The bar numbers are on the screen anyway,
  which is where a player would count them.

**And the frame got cheaper**, which was not the point but is worth recording: 300 frames of Thunder's lead at 1920x1200 went from a
5.4 ms median on the board and 7.2 on the sheet to **3.7 and 4.5**. Text is what this display spends its frame on — measured at 79 % of
one, in the chapter that built the font cache — so deleting forty text surfaces a frame is the cheapest millisecond in the file.

## Two Rows Of Music And Nothing Else

"Mir reichen 2 Zeilen des Tabs in der Mitte. Danach sollte oben und unten genug Platz sein für die Anzeigen, die aktuell reinlappen."
The page filled the window between a 56 px margin and a 104 px one, and the HUD — which is text with no ground of its own — was printed
straight over the staff. Both are right; neither could give way, because neither knew the other's size.

- **The room is measured now, from the things that take it.** `_footer_block` was split out of the footer drawing so two callers can ask
  the same question at different moments: the footer draws the block, and `_tab_room` asks how tall it came out BEFORE laying a page out.
  A constant was the obvious fix and it is the wrong one — the footer is between two and five lines depending on the window width, which
  is exactly what a constant cannot follow.
- **Two rows, taken from the rows the page actually has.** A median row spacing was tried first and measured 0.107 of the page over the
  whole song against 0.094 on the page being looked at, so the window showed two rows and a third of a third one with its beams sliced
  off at the bottom edge. `row_window` cuts through the MIDDLE of the gaps either side instead, so the boundary never falls through a row.
  The test asserts that property rather than the arithmetic: every row on the page is wholly inside the window or wholly outside it.
- **`system_pitch` went with it.** It was written for the median, replaced within the hour, and would have sat there tested and unused —
  which is the same thing `PAPER` was doing (see below) and the fault this file keeps writing up.
- **The playhead is the full height of what is shown, and 5 px wide.** Fitted to its own system it was a short mark in a tall picture and
  took hunting for, and hunting for the playhead is the one thing this view exists to spare.
- **The paper is white, and it is white in ONE place.** `PAPER` sat unused two screens above a hardcoded `background="#eeece7"` in
  `rasterise`, so the constant every comment in the file talks about was decoration and changing it changed nothing. The player asked for
  harder contrast; the reason for an off-white ground — paper does not glare — is a print argument and not a screen one.
- **And the tab label moved off the tempo.** Both wanted the centre of the top edge and the HUD is drawn second, so they read as one
  illegible line: the same complaint as the page over the staff, one row up.
**And the row stepping was wrong in a way only the player would notice.** The rule was "hold the page while the current row is anywhere
on screen, then move" — right for a window as tall as the page, and the exact opposite of what it is for with a window two rows tall. It
showed rows in PAIRS: the playhead sat in the top row for one row and in the BOTTOM row for the next, so half the song was played with
nothing visible underneath. Measured before it was changed, on Thunder, row by row: `OBEN, unten, OBEN, unten` all the way down the page.

**The row IS the state now** (`_tab_offset_for`). The offset follows from which row is being played, so it holds by itself while the
playhead crosses a row and steps exactly one row when it leaves — and the row after the one in the hand is always the one underneath it.
Same measurement after: `OBEN` seven times out of seven. `_tab_scroll_for` went with the old rule rather than sit there tested and unused.

**The price is named rather than hidden: the page now steps once a ROW instead of once every two**, about every four seconds on this song
against every eight. That is the trade the player asked for — a preview at every line break costs a page turn at every line break.


## The Songs Folder Killed The App Before It Drew A Frame

```
FileNotFoundError: 'C:\Users\Admin\Downloads\songs'
PermissionError: [WinError 5] Zugriff verweigert: 'C:\Users\Admin'
  pickhero/ui/menu.py line 162, in scan_files
```

`songs_dir` is **relative** by default, so it resolves against wherever the app was STARTED from — and a portable .exe is started from wherever
it was downloaded to. Windows reported that folder as not found, and `mkdir(parents=True)` then walked up and tried to create the player's
own home directory, which is denied. The app died before the first frame, on a machine where it had been running for weeks.

- **The folder is chosen in one place now** (`Config.songs_path`), and one that cannot be made falls back beside the settings file — the
  one directory this app already knows it can write to, because it has been writing `settings.json` there all along.
- **And `scan_files` never raises.** A folder it cannot read is an empty list and a line saying which folder and why. A screen saying "no
  songs here" is a screen; a traceback is not.

## No Offset Can Repair A Tempo

"Es ist schon am Start um ca. 3 Sekunden daneben. Mit einmaligem Anpassen und Syncpoint ergänzen, klappt es nur am Anfang. Danach läuft es
wieder auseinander. Der Song dauert bei YouTube 4:13 und das ist genau mein MP3. In der App zeigt es mir 4:55 an."

That last sentence is the whole diagnosis, and it is a subtraction. Measured on the file:

    80 bars, every one of them 3.692 s long, written tempo 65 BPM
    4:55 of tab against a 4:13 recording
    ratio 1.163 -- the tab is 16.3 % slow, and the record is really at 75.6 BPM

**An offset moves the whole song by a constant; it cannot repair a rate.** That is exactly what he described: one sync point lines the
start up, and forty-one seconds of error accumulate over the rest.

**And nothing in this app could fix it either.** Every bound here was fitted for a recording of the SAME performance:

| | bound | needed |
|---|---|---|
| `autosync.MAX_DRIFT_RATE` | 5 % | 16.3 % |
| `syncmap.MIN_RATE` / `MAX_RATE` | 10 % | 16.3 % |
| `config.MIN_MP3_RATE` / `MAX_MP3_RATE` | 10 % | 16.3 % |

A tab written at the wrong tempo is a different fault from a band drifting, and widening the bounds to swallow it would let back in the
thing they were fitted to reject -- Godsmack's staircase of wrong-chorus matches fits a straight line at −12 %.

**And the first version of this chapter got the cause wrong**, which is worth keeping. It read the 16.3 % as tempo and said so. Then
Songsterr's reply for the same song arrived: **it times 72 bars where the tab has 80**. Eight bars of that tab are not in the recording at
all, and once they are taken out only about 3 % is really the tempo — inside every bound above. Saying "the tab is 16 % too slow" would
have sent the player to change a tempo that is very nearly right.

Two causes, one number, and no way to tell them apart from lengths alone. **So the line names both** and says what could settle it.

**It is said rather than corrected**, as the numbers to act on. `written_tempo_gap` reads the bar grid: when every bar is the
same length the file is written at one tempo, and the ratio against the recording says what that tempo would have to be. "This tab is 4:55
and the recording is 4:13 — either the written 65 BPM should be about 76, or the tab has 16 % of music the recording does not." A file that
carries tempo CHANGES gets no answer at all, because one number cannot describe it and a wrong one would send the player to fix something
that is right.

**What can repair it is Songsterr's bar map**, which is per bar and absorbs any tempo error by construction — the panel says so, with the
two keys. This is the song that feature exists for.

## One Hold Of Escape Was One Press Too Many

"ESC reagiert oft zu sensibel und ich fliege aus dem Song und die App schließt sich sofort."

`pygame.key.set_repeat(300, 40)` is one **global** setting for every key, and this file has now paid for it three times: a short press on
PgDn walking the practice speed from 100 % to 50 %, escape leaving the song AND closing the app on one hold, and — reported later —
**space**: "Ich klicke space, es zählt von 2 auf 1 und stoppt. Ich drücke nochmals space und es läuft."

Space is the worst of the three, because the repeats arrive while the frame is STALLED on loading the recording and are then drained
together: an even number of them and the song is paused with no sign of why. Escape crosses two screens that do different things — in the
song it goes back to the list, on the list it closes the app — so holding it for **340 milliseconds** does both.

Two guards, and they fix different halves:

- **A toggle never repeats** (`NEVER_REPEAT`: escape and space), guarded in `App._process_events` rather than on each screen — it is the one door every screen's events come
  through, and a screen added later would otherwise have to remember. A KEYDOWN that arrives while escape is still physically down is
  dropped; the KEYUP re-arms it. Only the toggles: the arrows, the tempo and the size keys want their repeats, and taking those would be a
  different bug.
- **The song list does not close on the first press.** It says "Press ESC again to close MySician" and waits for a second, deliberate one.
  Anything else in between disarms it, because a screen that stays armed is a trap set an hour ago. Escape is the way back out of the
  song, the settings, the tuner and the device list, so the player arrives on that screen with it already under their finger.

## A Break Is Not An Outlier

"Ich lade den gleichen Song und das identische GP-File, habe aber Probleme, dass es Sync ist." Measured on the three songs to hand before
anything was touched:

| | usable windows | covered | what the map claimed |
|---|---|---|---|
| Bon Jovi | 32 of 42 (76 %) | 0:00–3:56 of 4:26 | -0.76 % drift, 2.1 s of correction |
| Godsmack | **11 of 47 (23 %)** | **0:00–1:26 of 4:56** | +1.91 % drift |
| What's Up | **5 of 41 (12 %)** | 0:00–3:08 of 4:20 | -3.02 % drift, 5.1 s of correction |

**And the filter throwing them away was the wrong one.** Not the margin filter, which drops a window that cannot tell one chorus from
another — that took 4, 12 and 17. The **outlier** filter took Godsmack from 35 to 11 and What's Up from 24 to 5, with its tolerance pinned
at the three-second ceiling, which means the readings genuinely disagreed by seconds.

**They disagreed because the curve has STEPS, not a slope** (Godsmack: `1:06 → +11.19 s`, `1:36 → −1.89 s`, thirteen seconds in thirty).
That is not a recording running fast; it is music one of them has and the other does not — a repeat, an added bar, or a window that matched
the wrong chorus. One straight line was fitted to the whole song, so everything after the first step was, correctly by its own logic, an
outlier: the line described the first minute and the remaining three and a half were extrapolated from it.

### What changed: three filters, not one line

Three filters, answering three different questions: the **margin** (this window could not tell one chorus from another), the **breaks** (the
two stopped being the same piece of music HERE, so stop fitting and start again), and the **residual within a section** (this one window
disagrees with the others around it).

A break is told from an outlier by what drift could do. Neighbouring windows are 6 s apart and drift is bounded at 5 %, so drift can move
them by 0.3 s; a jump past a second is not a speed. **And a break is the curve moving and STAYING moved** — a section shorter than four
readings and thirty seconds is folded back into the one beside it, because a one-window spike that comes straight back is an outlier and
splitting there strands the good readings after it. Measured: Bon Jovi's outro has five such spikes of about 14 s, and splitting at all of
them cost 12 readings and a minute and a half of coverage.

| | usable windows | covered | map vs its own readings |
|---|---|---|---|
| Bon Jovi | 32 of 42 | **0:00–3:55 (89 %)** | 3 ms median, 24 ms worst |
| Godsmack | **29 of 47** | **0:00–4:55 (100 %)** | 0 ms median, 24 ms worst |
| What's Up | 5 of 41 | — | **nothing stored** |

**What's Up is the important row.** Four chords repeated for four minutes; its windows match +9.9, −34.4, −6.2 and +21.1 s. It used to
store a map claiming −3.02 % drift and 5.1 s of correction, **and that map looked exactly as measured as a good one**. A reading that
keeps under a third of a song's windows is now refused outright and the panel says so, with what to do instead. Not thin — wrong. And
**where the two part company is named**, because "29 of 47 windows usable" is a number nobody can act on and "1:29 (−8.8 s)" is a place to
put a point.

### And the loudest finding was not in the algorithm at all

**Thunder's tab is 6:21 long and the recording is 4:40** — 248 bars at 156 BPM against a 4:40 file, 27 % apart. The tab the player replaced
it with is 4:40 in 91 bars at 78 BPM and matches the recording **to a tenth of a second**. Two different transcriptions of one song, and no
offset, rate or map can bridge that. A whole session went on Thunder's sync — the drifting solo, the extrapolation past 3:22, the `Shift+S`
workflow, two real bugs in `SyncMap` — and **nothing on screen ever compared the two numbers.** The check is one subtraction, and it is now
the first thing the listening says, in different words from every other verdict, because it is the only one that means "go and get another
file" rather than "place a point".

| tab | tab length | recording | apart |
|---|---|---|---|
| What's Up | 4:55 | 4:52 | 1 % |
| Bon Jovi | 4:27 | 4:30 | 1 % |
| Godsmack | 4:58 | 4:50 | 3 % |
| Kid Rock | 5:11 | 5:21 | 3 % |
| Thunder (old) | **6:21** | 4:40 | **27 %** |
| Thunder (new) | 4:40 | 4:40 | **0 %** |

With the right tab Thunder needs almost nothing from the map: **39 of 44 windows usable, 0:00–4:37 of 4:37 covered, offsets between −1.4 s
and −0.7 s** — seven hundred milliseconds of drift over the whole song against the 13 seconds the old tab implied.

**One more thing this found, in the reporting rather than the measurement.** A section can be big enough to fit and still hold a wrong match
at its edge: Thunder's first 36 s hold six readings, two at +1.2 s and four at −23.5 s. Comparing raw section endpoints reported a 24.9 s
break that the stored points do not contain, and **a break the map does not have is a line that lies**. Breaks are read off the readings the
map is built from.

### Taking Songsterr's own map — and what it turned out to be worth

The player gets almost all his tabs from Songsterr, so the obvious move was to take their per-bar map instead of measuring one. Their
replies for Thunder, read for real: `api/meta/2333598` gives a `revisionId` and `aiGenerated: true` (this tab was transcribed FROM the
audio, which is why it fits it), and `api/video-points/2333598/3088787/list` gives three entries of **91 points each** against a tab of
**91 bars**, with bar lengths of 3.02 to 3.18 s against a written 3.077 — real per-bar timing and not a tempo restated. The three videos
carry **the same curve shifted by a constant** (exactly −25.15 and −23.25 s on all 91 points), so the shape is the data and the video is
irrelevant: the constant belongs to whatever recording the player has, and is found by warping the tab through the map and measuring what is
left (`align_to_bar_times`), which reuses the listening rather than inventing a second way to compare two things.

**And then it lost.** Measured on the player's own Thunder recording, scored only on readings each map had NOT been fitted to — our own map
is built from these windows, so an in-sample number would have flattered it by a factor of five:

| | held-out half 0 | held-out half 1 |
|---|---|---|
| one offset, no map | 192 ms | 200 ms |
| **Songsterr, 91 bar times** | **80 ms** | **92 ms** |
| **our own listening** | **16 ms** | **8 ms** |

The prediction going in was that Songsterr's map would beat the measurement and make the DTW work unnecessary. **It is five to ten times
coarser**: their points are timestamps into a YouTube re-upload and their own transcription pipeline carries its own error, where chroma
correlation against the actual file has neither problem.

**And What's Up broke two things in it that Thunder could not have.** Thunder's three videos are one curve shifted, so any entry would do and
the first build took the longest. What's Up's six entries carry **three different timelines** — the main video 72 points over 253 s, the
backing tracks 78 over 278 s — which are different cuts of the piece, and **the longest is the wrong one**: the player's recording is 4:13.
So every candidate comes back from the fetch and each is tried against the recording; the one the windows agree about wins, because which is
the right video is a question only the recording can answer.

**The second thing it broke turned out to be a rule, not a revision.** None of the three timelines matched the tab's 80 bars, and the first
answer was "your tab is an older revision — download it again". He did, and got the same 80 bars:

    80 bars, of which bar 0 and bars 70-79 carry no note on ANY pitched track
    the last note is at 4:15, and the clock runs to 4:55
    Songsterr times the 72 that have music in them

A Guitar Pro export is regularly **padded out to the end of the sheet**, so a map of fewer bars than the tab is accepted when every bar past
it is empty (`_covers`) — and on What's Up that map then fits: it picks the 72-point main video over the 78-point backing one, **21 of 39
windows agree with it to 17 ms**, and the offsets run −0.1 s to +11.2 s, which is the 3.5 % the recording really runs at. Refusing on the
count alone threw away a map that was right. A map with MORE bars than the tab, or one that stops inside the music, is still refused rather
than stretched — stretching would be silent and wrong everywhere after the first difference — and the line names the counts on offer, because
"Songsterr times 72 or 78 bars and this tab has 80" is a thing to act on where "a different revision" is not. **And the clock explains
itself**: *"this tab runs to 4:55 but its last note is at 4:15 — 10 empty bars at the end"* is in the sync panel, because that number is the
one he compared against YouTube three times before concluding he had the wrong file.

**What it is for is the songs the listening cannot read at all.** A made map does not care that a song repeats itself, and a windowed search
can do nothing else. The panel never dresses one up as the other: it says which measurement is under the song, and that this one is the
coarser.

**And the player decides which measurement runs, not the app.** The first build made the bar map an automatic fallback — used when the
listening judged ITSELF unreadable and never otherwise — and then added `Alt+S` as a one-off override on top. He read that exactly right:
*"Ich habe das Gefühl es entscheidet noch immer selbst."* Asking the listening whether the listening worked is a circle with the player
outside it, and an override does not let him back in, it only lets him interrupt. So it is one setting with four answers, per song, which
`Ctrl+S` obeys: **auto** (the default — see "Two Measurements, One Failure Each", which later made it the MAP first and the listening as the
fallback), **listen only**, **Songsterr's bar map only**, and **by hand only**, where Ctrl+S does nothing and says so. `Alt+S` walks the four
and names the one it lands on; neither "only" answer falls back to the other, because falling back would be the app deciding again. The sync
panel names the source in force, the stored link and the key that changes them — it was written down only in the help page.

`Ctrl+U` takes the link off the clipboard, because the app has no text field and building one for a URL somebody has just copied out of their
browser is a screen nobody wants.

### One ENTER Fetches The Song, Not The Tab

*"Wenn wir beim Downloader explizit Songsterr nutzen (keine anderen Dienste) und dort das GP holen und die Youtube-ID und die Sync-Infos,
dann würde mir das einen Haufen Arbeit sparen. yt-dlp fände ich praktischer. Ich gebe die Daten nicht weiter und nutze sie nur lokal
offline."*

**Learning a new song was four jobs, and Songsterr answers all four with one reply.** The download screen fetched the tab and stopped;
the player then found an MP3 somewhere, pasted the Songsterr link back into the app with `Ctrl+U`, and pressed `Ctrl+S` hoping the
listening would read a song that repeats itself. On What's Up it does not — its windows read +9.9, −34.4, −6.2 and +21.1 s and mean none
of it. But `api/video-points` had been carrying the answer the whole time: a timestamp per measure **and the YouTube id of the recording
those timestamps were made against**. Three of the four jobs were being done by hand next to a reply that already contained them.

So `ENTER` on the download screen now fetches:

| what | where it lands | why there |
|---|---|---|
| the tab | `songs/<name>.gp5` | unchanged |
| every video's bar map | `songs/<name>.songsterr.json` | **beside the tab**, so copying the songs folder to the second laptop carries the sync with it — the same rule `mp3_path_for` already follows for the recording |
| the Songsterr id | settings, against the tab's stem | which is what `song_key` is, so `Ctrl+U` is not needed |
| the audio | `songs/<name>.mp3` | same stem, so `mp3_path_for` finds it after a move |

**The video is chosen by `feature: null`, not by length.** Songsterr marks the recording the tab was written from with a null feature;
everything else is a backing track, a live cut or somebody's cover, and those are *different recordings of the song* rather than the same
one shifted. Thunder hides this — its three videos carry one curve shifted by exactly −25.15 and −23.25 s, so any entry would do. What's
Up does not: **72 points over 253 s in the main video against 78 over 278 s in the backing ones**. The first build took the longest and
handed that song the backing track. `main_entry` takes the marked one; `candidates_for` puts it first and keeps the rest, because the
recording on disk is not always the video it was pulled from and the fit is what decides.

**And pulling the audio from that video collapses the hard part of the sync.** The bar map is in video time. Up to now the app had to
find the constant between video time and whatever MP3 the player owned, by listening — which is the step that fails on a repetitive song.
Take the audio from the video the points were made against and there is no constant to find; there is an MP3 encoder delay of about
26 ms, well inside what the fit reads anyway. The fit still runs rather than the offset being assumed to be zero, because the player may
already have had a recording or replaced the one that came down.

**ffmpeg is bundled, and that is not optional.** yt-dlp downloads what YouTube serves — m4a (AAC) or webm (Opus). The app plays through
SDL_mixer, which decodes MP3, OGG, FLAC and WAV, and *neither of YouTube's two formats is on that list*. Without ffmpeg the audio lands on
disk and silently will not play, which is this project's oldest failure mode wearing a new hat. `tools/fetch_ffmpeg.py` puts one in
`tools/` at build time and the spec bundles it; the second laptop gets the .exe and needs nothing installed. When the fetch fails the
build still succeeds and the download screen says **"ffmpeg was not found"** in words — `missing()` returns which half is absent, because
"ffmpeg was not found" and "this video is private" send the player to completely different places.

**Every step reports itself, and only the tab is required.** A song with no video on Songsterr is still a song to practise; it just syncs
the way it did before. So `grab_song` never raises for a missing piece — it returns a `Grab` whose `notes` say what came and what did
not, and the screen holds those lines until a key is pressed. A song that quietly arrived without its recording looks exactly like one
that arrived with it, until the player is standing in front of it with a guitar.

Two smaller things that were bugs waiting to be reported:

- **The finished download nudges the event loop.** Every state change on that screen is read inside `handle_event`, and `handle_event`
  only runs when pygame has an event. A player who takes his hands off the keyboard while a song downloads generates none, so the
  finished download would sit there until something was touched — indistinguishable from a hang. A posted `USEREVENT` closes it.
- **The bar map is read from disk before the network.** `_songsterr_bar_times` asks the cache first, so a song fetched in the app syncs
  with no network at all and pressing `Ctrl+S` twice does not ask Songsterr twice. A link pasted by hand still goes out — and what comes
  back is written to the same place, so that song is offline from the second press on.


### Three Things The First Download Round Got Wrong

The player ran it on three songs the day it shipped, and each one found something.

**1. `.gp5` was a lie on disk.** *"Why does it download a gp5 and when I use songsterr-downloader.com I get a gp?"* — because `download_gp5`
named every file `.gp5` whatever Songsterr actually held. It never broke anything, which is why it survived: the loader dispatches on the
file's **content** (`zipfile.is_zipfile`, then the GPX magic), so a Guitar Pro 7 file called `.gp5` opened perfectly. But it is the wrong
file to hand to Guitar Pro itself, and the extension is now taken from the source URL. The old test asserted the bug — it mocked a source
ending in `.gp` and then asserted the output was `test.gp5`.

**2. A failed download opened a browser at a page that does not exist.** `https://www.songsterr.com/a/wsa/{id}` is not a Songsterr URL.
Theirs are `<artist>-<title>-tab-s<id>`, and they redirect any slug with the right `-s<id>` tail to the right page — so the slug is built
from the search result, which already carries both names. And the reason is now **returned rather than swallowed**: `_source_of` says
whether Songsterr did not answer, has no revision, or **holds no Guitar Pro file for this tab at all** — not every tab on Songsterr has a
source file behind it. Those are the same empty result and completely different problems, and the first build reported all of them by
opening a window with nothing in it.

**3. "No audio: ffmpeg was not found" is half a message.** It names the missing thing and not the fix, to a player who is not a developer,
and it came straight back. What the fix IS depends on what he is running, and the .exe is the case that matters: there is no source tree in
it to run a script from — but `_search_folders` looks **beside the executable**, so `ffmpeg.exe` dropped next to `MySician.exe` works with
no rebuild at all. `missing()` says that sentence when frozen and `python tools/fetch_ffmpeg.py` when not. Telling somebody to `pip
install` inside an .exe is advice they cannot act on.

### The Download Says The Tuning. There Is No Author And No Date

*"Kannst du mir beim Herunterladen mit Songsterr noch mehr Details geben? Stimmung, Autor, Datum"* -- one of those three is a fact, and the
other two were measured rather than guessed at before anything was built.

**The tabs carry no author.** Over the player's eight files the GPIF `<Score>` block has `Words`, `Music`, `WordsAndMusic` and `Copyright`
**empty in all eight**, and `Tabber` says "Songsterr Downloader" -- the tool, not a person. The same story as the fingering (0 of 6193 notes)
and the chord names (0 of 5601 beats): the field exists and transcribers leave it blank.

**Nothing carries a date.** Not the Guitar Pro format, and not the cached Songsterr replies, which keep `songId, revisionId, title, artist,
entries` and whose entries hold `videoId, feature, status, points`.

So the screen says what is known:

- **The tuning, read out of the file that just landed** (`describe_tab`), through the same `describe_file` the song list uses -- one
  implementation, so the two can never disagree about what a song is tuned to. The NAME and the letters together ("Drop C (C G C F A D)"),
  where the song list shows the letters alone: a row is one of fifty and this is read once, about one song.
- **The written length in m:ss and the bar count.** That is the number he compares against YouTube before concluding he has the wrong tab, and
  it is the WRITTEN length -- a song is as long as its bars, not as long as its last note. Cross-checked against this file's own recorded
  numbers: Thunder 4:40 in 91 bars, What's Up 4:55 in 80, Bon Jovi 4:27.
- **The bar map's count BESIDE the tab's**, where they differ. A map whose count does not match is refused later, and the two numbers together
  are what says why.
- **`aiGenerated`, which is the closest thing their API has to an author** -- their own transcription from the audio against one somebody
  uploaded. Read only where the reply really carries a bool: **an absent field is not a person.**
- **The revision, and whether it is the newest.** The walk back for a revision that still has a file often lands on an older edit, and what
  landed is then not what Songsterr shows on its own site.
- **A date, where the server sends one.** `Last-Modified` on the file itself, said as what it is -- when the FILE last changed on their server,
  not when anybody transcribed it. `download_tab` returns it; empty where there is none, never the local file's own time, which is the moment
  of the download and tells the player nothing.

**And what cannot be answered from here gets a tool rather than a guess.** songsterr.com is unreachable from the machine this was written on,
so whether the live reply carries more than the four fields `save_cache` keeps is not knowable here. `tools/songsterr_fields.py` prints every
key of every reply -- meta, each revision of the walk, the video points -- on a machine that can reach it. If an author or a date is in there
it goes on the screen; if it is not, that is the answer and the screen stops promising one.

### DEL Deletes The Song, Not The File

*"Ich brauche eine Möglichkeit Tabs inkl. allem (außer History) zu löschen."*

A tab stopped being one file the day the download screen started writing a bar map and an MP3 beside it. Deleting it in Explorer leaves
both behind **and nine settings** — speed, recording path, offset, rate, Songsterr id, sync source, anchors, transpose, backing offset —
and `song_key` is the tab's STEM and nothing else, so the next song that takes the same name inherits all of it.

Two rules make it safe rather than merely thorough:

- **Only what sits beside the tab, under the tab's own name.** The recording the player picked out of his Downloads folder is his. The one
  this app downloaded is next to the tab and named after it. Same folder **and** same stem, or it is not touched — so `whatsup_original.mp3`
  and `AC-DC - Thunder (live).mp3` both survive a delete of `AC-DC - Thunder`.
- **The practice history stays.** `progress.py` and `practice_log.py` are a record of what he DID, and deleting a file does not undo an
  evening of playing it. He asked for that by name.

**The settings are found, not listed.** Every per-song setting is a dict named `song_something`, so `forget_song` walks the dataclass
fields. A hand-written list would be correct on the day it was written and silently wrong the first time a tenth was added — and the way
that failure shows up is a deleted song's sync landing on a different song months later, which nobody would trace back to here.

**DEL asks first, and the question counts the files.** It sits one row from the arrow keys and it cannot be undone, so the first press
names the song, says how many files will go, and says the history is kept; the second does it. **Any other key cancels** — and the armed
song is dropped on every keypress that is not DEL, so arming on one song, moving down, and pressing again asks about the new song rather
than deleting the old one. Not while the search box is open: there DEL is what somebody reaches for to fix a typo. Afterwards the list is
re-read **from the disk**, because a file that would not delete is still there and a list that quietly dropped it would be claiming a
delete that did not happen.

### Picking A Recording Is The Whole Job Now

*"Wenn ich nur noch das MP3 laden und mit sh+U im Song verknüpfen muss und die Songsterr Sync schon im Song ist, dann reicht das vorläufig auch."*

YouTube's bot check killed the audio half of the download — *"Sign in to confirm you're not a bot"* — and the answer to *"soll ich mich einloggen?"*
is no: `--cookies-from-browser` makes automated downloads run **as a named account**, and what gets restricted when the abuse machinery fires again
is his Gmail. So the recording goes back to being his, and the only thing that has to be automatic is what happens after he picks it.

**Shift+U now runs the sync, if there is none.** The recording is new, it has no sync points, and there is exactly one thing to do with it. Two
guards decide when it stays out of the way:

- **Points already there are the player's own work** — a Shift+N/M nudge, a Shift+S pin, an anchor set by ear in the middle of a song that drifts —
  and re-picking the same file is exactly what somebody does after moving it. `_forget_sync_for_new_recording` has already cleared them when the
  FILE genuinely changed, so an empty list means there is nothing of his to lose.
- **Sync by hand is a choice, not a gap.**

And no link needs pasting, which is the other half of what he asked for: the bar map is cached beside the tab at download time and
`_songsterr_bar_times` reads the disk before the network. `Ctrl+U` is now only for a tab that arrived some other way.

**One thing he asked for that was already true.** He asked for it to "take the Songsterr route". `auto` — the default — already does, and does it
better: it listens first (8–16 ms on his own Thunder recording) and falls back to the bar map (80–92 ms) only when the listening reads nothing.
Forcing Songsterr would make every song where the listening works five to ten times coarser to fix the songs where it does not. `Alt+S` is still
there for a song he can hear it got wrong.

### The Search Box Takes A Link

*"Kann ich in der Suche auch direkt den Songsterr Link eingeben, wenn ich dort meine Wunschversion gefunden habe, oder die ID?"*

He has already chosen his version over there. Searching for its name hands him the other four transcriptions of the same song to pick from again —
the work he did on Songsterr's own site being asked for a second time. So `find` reads three shapes:

| typed | what comes back |
|---|---|
| a Songsterr link | **one** answer, the song it names — searching for a URL's text finds nothing anyway |
| a bare number | **both**, the id first and marked ★ |
| anything else | the search, unchanged |

**A bare number is genuinely ambiguous and not rarely**: `2112` is a Songsterr id and a Rush album, `1979` is one and a Smashing Pumpkins single.
Reading it as an id only makes a song named after a number unfindable. Reading it as text only makes typing an id pointless. So it is both, in the
order that costs nothing to be wrong about.

A link Songsterr does not know comes back **empty**, never as the search's results wearing the link's clothes — that would have the player download
a song he did not ask for.

**And Ctrl+V, because a Songsterr URL is 60 characters of slug nobody types.** Without it, "paste a link" means reading it off the screen and
copying it in by hand, which is not pasting. The tkinter that does it moved to `ui/clipboard.py` so the search box and `Ctrl+U` share one seam. The
box draws the **tail** of a long query: the id lives on the end, and a caret that has walked off the right edge looks like a box that stopped
taking input.

### Two Things Called Sync In One Panel

The player opened the sync panel, read it, and reported the recording as out of sync:

```
SYNC   this tab runs to 4:55 but its last note is at 4:03 — 14 empty bars at the end
SYNC   source: listen, then Songsterr if that fails | Songsterr 2407981 stored | Alt+S changes it
Sync: -108 ms  — play on, still measuring
```

*"Ist das die bar map? Es ist leider nicht Sync."*

**Not one of those three lines is about the recording.** The first is the empty-bars explanation for the clock. The second is a setting. And the
third — the one he read as "still lining the recording up" — is the **strike-timing offset**, which measures how late HIS PLAYING arrives through
the microphone and the sound card, and which touches the recording not at all. It was called `Sync:` and it sat one line under the recording's own
sync in the same panel. Two different things called Sync, eight pixels apart. That is the panel's fault, not his: it is now `Your playing: +0 ms (K)`.

**And the panel could not say whether the recording was lined up at all.** It listed the source and the stored Songsterr id and stopped, which reads
like everything is set — so a song that had been measured and a song that never had looked identical. `_recording_sync_line` says which:

- no recording → nothing, there is nothing to line up
- a recording and no points → `the recording is NOT lined up yet — Ctrl+S measures it`
- points → `lined up: 3 sync points out to 4:12   |   Ctrl+S measures again`

A live measurement still outranks the stored count. This is the project's own rule turned on its own status panel: a state that cannot be read off
the screen is indistinguishable from a broken one, and the player spent a round asking the app a question the app was already holding the answer to.

### R Renames The Song, Not The File

*"Brauche eine Rename Song Möglichkeit in Taboverview."*

A tab from Songsterr arrives called `Thunder - Love Walked In v3`, and the player wants it tidy. But **the name is the song's identity**: `song_key`
IS the tab's stem. Renaming in Explorer leaves the speed, the recording, the sync points, the Songsterr id, the transpose **and the practice
history** behind under the old name — looking like a rename that wiped the setup, with the leftovers waiting to be inherited by the next song that
takes the old name.

So `R` moves all of it: the tab, the bar map, the audio beside it, every per-song setting, and the progress record. `Config.rename_song` walks the
dataclass fields exactly as `forget_song` does — a hand-written list would be wrong in the same way, and the failure shows up as one setting quietly
lost months later.

Three things it refuses to get wrong:

- **A name already taken moves nothing**, checked before the first `rename()`. A half-done rename leaves the tab under one name and its recording
  under another, which is worse than not renaming at all.
- **A character Windows refuses never reaches the box.** A colon is a rename that dies with an error nobody can read; the place to say so is the
  keypress, not the ENTER.
- **The editor owns every key while it is open.** Otherwise typing a name is a minefield — `d` in "Thunderstruck" arms the delete, `f` opens the
  search, ESC leaves the song list.

Afterwards the list is re-read from the disk and the cursor follows the song to its new name.

### A Text Box Is A Text Box, Wherever It Is Asked About

*"Während ich im Rename bin, darf ich gewisse Buchstaben nicht drücken. Mit O komme ich direkt in Settings."*

The song list's own handler gave the rename editor every key. **The App never got that far.** It consumes `D`, `O`, `S`, `G` and `U` before
handing the event on, guarded by `not self._menu.is_searching` — a test written when the search box was the only text field that existed. A second
text box arrived and was not part of it, so `o` in the middle of typing a name opened the settings screen.

The fix is not a longer condition, it is a better question: `is_typing` is true for **any** box that owns the letters, and the App asks that. A text
field added later is covered by being a text field rather than by somebody remembering to come back here.

One deliberate difference between the two boxes: **Shift+U reaches the tuner while searching and types a capital U while renaming.** Tuning up in
the middle of hunting for a song is exactly when that shortcut is wanted, and it was asked for. In a name it is a letter — **U2 is a band**, and a
box that swallows a character is one the player cannot finish a name in.

### Opening The Song Is The Whole Setup

*"Beim jetzigen Versuch wurden MP3, Barmap und GP geladen. Im Song hat das MP3 gefehlt und ich habe es von Hand zugewiesen. Danach hat der Sync
automatisch funktioniert. Ich hätte gerne, dass das beim ersten Öffnen automatisch passiert."*

Two halves had to be joined, and the first one is the more interesting failure.

**The download writes a settings entry pointing at the audio — and an entry is a NOTE ABOUT a file, not the file.** Rename the tab, re-download it
under a different suffix, carry the settings to a second machine: the entry now points at nothing while the recording sits right beside the tab
under the tab's own name. So `_adopt_audio_beside_tab` looks there when no recording is assigned. **Same folder, same stem** is the rule everything
else here already follows — it is what the download screen writes, and what `mp3_path_for` already falls back to after a move — and it needs no
settings to be correct. A recording the player chose himself is never replaced.

**And then it measures itself**, on the first `update()` rather than inside `__init__`: the screen has not been drawn yet, so a measurement started
from the constructor says *"listening to the recording…"* into a frame nobody has seen. Same pattern as the file chooser, same reason.

Two guards, both of which are bugs if they are missing:

- **Once.** A measurement that finds nothing leaves the points empty, and re-arming on that would measure again every single frame for the rest of
  the song.
- **`Ctrl+S` disarms it.** The first thread has finished by the time the next frame runs, so the already-running guard does not catch it, and the
  whole measurement runs a second time.

### A Bar Map That Is Consistently Early Is A Constant

Songsterr's map is 80–92 ms against this player's own recording where the listening is 8–16, and that error is **mostly a constant** — the map's
shape is right and its zero is not. `SyncMap` keeps `base_offset_ms` as a separate term on top of the points for exactly this: `Shift+M` moves the
recording 10 ms later, it is stored per song, and it survives the map being measured again. Seven presses is the answer to "70 ms too early", and
the reason it is the right answer rather than a workaround is that a constant error has a constant correction.

### The Rule Was Written Down And Then Applied By Halves

*"Jetzt habe ich vor dem ersten Öffnen ein Rename gemacht. Das MP3 wurde wieder nicht gefunden."*

One chapter earlier this project wrote **"the file on disk outranks the note about it"** and then checked it only for an EMPTY note. Here is the
sequence that exposed the other half:

1. the download writes `song_mp3_paths["Thunder v3"] = "<songs>/Thunder v3.mp3"`
2. `R` moves the file to `AC-DC - Thunder.mp3` and carries the entry to the new key — **with the old file name still inside it**
3. `mp3_path_for` finds nothing at that path, falls back to the same NAME in the songs folder, finds nothing there either, and hands back the dead
   path
4. `_adopt_audio_beside_tab` sees a non-empty answer and stands down

A note pointing nowhere is **not "no recording"** — it is a wrong one, and the two fail differently. The adoption now runs whenever the stored path
does not exist, and `rename_song` repoints the entry at the file it just moved. Both, because one is the correct fix and the other is the one that
holds when something else gets it wrong.

The one thing adoption must not fight is `mp3_path_for`'s own fallback — a settings file carried to a second machine points at a folder that is not
there, and finding the same name in the songs folder is a LIVE answer, not a leftover.

### A Tab Songsterr Will Not Hand Over Is Not A Dead End

*"Mit dem Songsterr Downloader konnte ich das GP downloaden selbst. Das kam auch bei den nächsten 3 anderen Songs."*

Four songs in a row answered `Songsterr holds no Guitar Pro file for this tab` while a third-party downloader fetched all four. **So the file
request is the part that fails, and it is one request out of three.** The bar map is a separate call and it still works.

So the download carries on. The bar map is fetched and written **next to where the tab would have gone**, and the screen says the NAME to give a
tab fetched somewhere else:

```
Songsterr holds no Guitar Pro file for this tab (revision 88 has: ...)
Its bar map (124 bars) is saved and waiting.
Fetch the tab yourself and save it in your songs folder as:
Billy Talent - Swallowed Up By The Ocean.gp5
Then the sync is already set up.
```

Same folder, same stem is the only rule anything here follows, so the useful thing to say is the name.

**And the message quotes the reply.** Reaching it means the revision WAS fetched and parsed and simply has no usable `source` — which is a
different thing from the network being down. Whether the field moved, was renamed, or is genuinely absent for these tabs is a question the reply
itself answers, so the keys it DID carry are named. That turns the next screenshot into the answer instead of another round of guessing at an API
nobody here can reach.

### The Newest Revision Has No File, And An Older One Does

The player sent the two replies for Papa Roach 14907 and they answer the question outright:

| revision | what it carries |
|---|---|
| 6688469 (latest) | `aiGenerated, artist, audioV4, audioV4Midi, audios, tracks[].hash` — **no `source` key at all** |
| 5981666 (`prevRevisionId`) | the same, plus **`"source": ""`** |

**Songsterr keeps these tabs in their own format** — a hash per track, an `audioV4` mix — and a Guitar Pro file exists only where somebody uploaded
one. That is why a third-party downloader can produce a `.gp` for a tab this app cannot fetch: it *builds* one from Songsterr's own data rather than
finding a file.

But every revision carries `prevRevisionId`, so **the history is walkable**. `_source_of` follows it up to `SOURCE_HOPS = 8` and takes the first
revision with a real `source`. Eight because the walk costs one request per hop and a tab edited daily for a fortnight is not the same tab any more
— past that the bar count moves, and a bar map whose count differs is refused anyway, which is the safety net this leans on.

**And the revision comes back with the URL, because the bar map has to come from the same one.** A file from revision N timed by a per-bar map from
revision N+6 is two different edits of the song pretending to be one, and the drift would read as a bad measurement rather than as a mismatch.
`grab_song` asks for the found revision's video points first and falls back to the latest, since an old revision may have none at all.

Two details that are the difference between working and nearly working: **`"source": ""` is not a file** — a key that is present and empty has to
fail the same test as a missing one — and the walk stops on a revision it has already seen, because a history that points at itself is a loop.

When the walk finds nothing it says how far it looked: *"8 revisions checked back to 4100000 (it has: aiGenerated, artist, audioV4…)"*. "No file"
said of one revision is a guess; said of eight it is a finding.

### Ctrl+C Copies The Screen

*"Kannst du etwas bauen, damit ich Text am Screen mit der Maus markieren und kopieren kann, oder wenigstens ein generelles Ctrl+C?"*

Asked after reading a 200-character error off a **photograph of his monitor** and typing it back here to be diagnosed. Mouse selection would mean
laying out every string as characters with hit boxes, in a window whose entire job is drawing music. Copying the whole screen costs one key and
answers the same need.

It lives in `App._process_events`, next to the key-repeat guard and for the same reason: **that is the one door every screen's events come
through**, and a screen added later would otherwise have to remember. Each screen offers a `copy_text()`; one without it says so rather than
copying an empty string and looking like a key that does nothing.

**No text-box exception.** The first version guarded it behind "is anything being typed" — which would have switched it off on the search screen,
the exact screen it was asked for. Ctrl+C is a modified key and no box on any screen wants it.

One thing the tkinter needs: its clipboard is emptied when the interpreter is destroyed, so the hidden window is kept alive for one `update()`
after the append. Without it the copy appears to work and the paste comes back empty.

### A Filter Box That Cannot Spell Metallica

*"Im Filter kann ich keine Favoriten setzen. Bitte Sh+M für Favorit und Str+M für kein Favorit. Möglich?"*

The keys are **Ctrl+M** and **Ctrl+Shift+M**, not the pair he named, for one concrete reason: **`Shift+M` is how a capital M is typed.** A filter box
where it means "favourite" cannot spell Metallica — the same lesson U2 taught the rename editor one chapter ago. A Ctrl combination produces no
character at all, so it works mid-word and steals nothing from the box. It also leaves `Shift+M` on the favourites-only filter, where it already
was: the alternative was one key meaning two things depending on mode, which is the fault this file has now paid for three times.

**Set and unset, not toggle.** `M` toggles, and a toggle is the wrong shape here: while the box is open the note under it is the last thing being
read, so pressing a toggle means finding out afterwards which way it went. Two keys that SAY what they do can be pressed without looking, and
pressing one twice is harmless — it answers *"Already a favourite"* rather than quietly undoing the press before it.

`_toggle_favourite` is now one line through `_set_favourite`, because two copies of the same work drift apart.

### The Default Moved Because The Ground Moved

*"Ich hätte gerne standardmäßig Songsterr map nehmen, wenn noch nichts hinterlegt ist. Wenn schon was da ist, dann lassen wir es so."*

A week earlier this file argued the opposite, with numbers: measured on the player's own Thunder recording the listening is **8-16 ms** and the bar
map is **80-92**, so `auto` — listen first, fall back — produced the better answer. That was right, and it is now wrong, because what the default
governs changed underneath it.

Back then the measurement ran when `Ctrl+S` was pressed: a deliberate act, worth waiting for the finer answer. It now runs **by itself when a song
opens**, and the comparison is no longer "which measurement is more accurate" but:

| | cost at song open | can it fail |
|---|---|---|
| bar map | a **file read** — cached beside the tab at download time | no |
| listening | **seconds of FFT** on a worker thread, as the player reaches for the space bar | yes, and it has: one of his songs reads +9.9, −34.4, −6.2 and +21.1 s |

**A default is what happens to somebody who has not decided.** Making that the slow answer that sometimes reads nothing, rather than the instant one
that is 80 ms out and corrected by seven presses of `Shift+M`, is the wrong way round. The finer measurement is still one keypress away.

Three boundaries keep it honest:

- **Only when there is a map to reach for.** Setting Songsterr on a song with no id would leave `Ctrl+S` refusing with *"no link is stored"* — worse
  than listening.
- **Only when the player has not decided.** `listen`, `songsterr` and `hand` are all choices and none is overwritten.
- **It is stored, not just used for the run**, so the panel names it and `Alt+S` can move it. A default nobody can see is a decision the app made in
  secret.

And it touches the source only. The 70 ms the player dialled in with `Shift+M` lives in a different setting from the points, and defaulting one must
never quietly reach into the other.

### The Songs Folder Is The Sync

*"Wie bekomme ich alle Songs von NB1 auf NB2 mit Syncs etc.? Ich könnte einen iCloud Link nutzen."*

Copying the songs folder carried the tab, its bar map and its recording — and left the expensive part behind. The practice speed, the **sync points**,
the Songsterr id, the transpose and the star all lived in one `settings.json` in the home folder, keyed by the tab's stem. The second laptop got the
songs and none of the work.

**Two machines writing one settings file is the problem, not the copying.** A cloud folder syncs files; it cannot merge two edits of one JSON, and
this app saves that file on almost every keypress. Last writer wins, and what loses is silent. Putting `settings.json` in iCloud would have looked
like a fix for a week and then eaten an evening of sync points.

So the split is by **scope, not by convenience**:

| lives with the SONG (`<name>.mysician.json`) | lives on the MACHINE (`settings.json`) |
|---|---|
| practice speed, sync points, both offsets, playback rate | audio device index |
| Songsterr id and sync source | calibration |
| transpose, favourite, best score | input latency offset |

That right-hand column is the same list `merge_stats.py` has always refused to carry: an audio device index and a sound-card latency describe an
interface, and moving them breaks the other computer's input while looking like a settings problem.

Three rules make it safe:

- **What this machine already has WINS.** Only settings with no local entry are taken. That is the rule `merge_stats.py` has always used, and one
  rule in the project beats two — a sync that silently overwrites what you just adjusted is worse than no sync.
- **The recording travels as a NAME, not a path.** `C:\Users\Admin\…` means nothing on the other laptop, and it is only adopted if a file of that
  name is really beside the tab — otherwise this would store a path to nothing, which the app reports as a moved recording.
- **Never a raise.** One unreadable sidecar must not break the song list, and a song that plays beats a note about why its settings could not be
  written down.

**It is written on the way out, not on the way through.** Leaving a song, finishing a measurement, a rename, a download — the expensive moments. A
cloud folder that sees a file change forty times a minute is a cloud folder fighting itself. The sync points are the exception that writes at once:
they are minutes of measurement, and losing them to a crash is the one loss this exists to prevent.

**And the list reads them when it scans**, not when a song is opened, because a star has to show in the LIST — *"my favourites are gone"* is what
copying the folder used to look like. `reload_files` owns its own note, so the count is folded into the line it returns rather than set behind its
back; a second writer of that note leaves stale news standing, which is exactly what the first version did.

`sidecar.song_fields` is the **fourth** reader of "every per-song setting" — with `forget_song`, `rename_song` and `merge_stats` — and four are only
safe because none of them writes the names down. The one that did was found this week with two settings missing.

### Two Rules About Text Boxes, Revised By Use

*"DEL sollte auch während filtern gehen. Rename: Es sollte möglich sein mit Pfeiltasten zu springen."*

**DEL was kept out of the search box on a theory, and the theory was wrong.** The reasoning written down at the time was "there DEL is what somebody
reaches for to fix a typo" — true of a browser address bar, false of THIS box, which edits with backspace and does nothing with DEL at all. And the
order somebody actually works in is *find the song, then delete it*: filtering down to one row is how you find it. The two-press confirm was already
the protection; the guard was protecting nothing. It now works there and the search hint says so.

**The rename editor could only grow and shrink at the end**, which meant fixing the FRONT of a name — and the names that need fixing are Songsterr's,
where the artist sits at the front — was "delete the whole thing and type it again". It has a caret now, and every key is what it is in any other
text field: arrows move, Home and End jump, Backspace eats behind, Delete eats in front. DEL is a text key in here and the song list's own DEL never
sees the event, because the editor owns every key while it is open.

The caret is drawn **where it is**, as a bar. The trailing `_` was honest while the editor could only append; with arrow keys it would claim the
cursor is somewhere it is not, which is worse than no cursor.

Two tests had to be inverted for this, and that is the point worth keeping: both asserted the old rule faithfully, so changing the behaviour showed
up as a failing suite rather than as a surprise months later.

### A Stick Is A Real Folder

*"Auf NB2 geht keiner der Wege mit OneDrive, iCloud oder Dropbox. Ich könnte das Trio GP, MP3, Songsterr.Map von Hand kopieren."*

Two corrections, one of them his and one of them mine.

**His trio is a quartet, and that is the whole answer.** Since the settings moved into `<name>.mysician.json`, a song IS its four files — tab, bar
map, recording, settings — all beside each other under one name. So `settings.json` and `progress.json` are no longer on the list of things to
carry: the per-song half of both already travels with the songs. What is genuinely left over is **the chronological sitting log**, and whatever
still sits in an older `settings.json` written before the sidecar existed.

**And an iCloud share link is not a folder.** `https://www.icloud.com/iclouddrive/…` is a web page; the app needs a path it can read *and write* —
sidecars, measurements, settings. A read-only pull would make the second laptop a spectator. The answer for a machine where no cloud client can be
installed is the thing that was always there: a USB stick is a real folder.

So `Ctrl+I` on the song list takes a folder and pulls out what is missing. The merge core moved from `tools/merge_stats.py` into
`pickhero/transfer.py` for one blunt reason: **`tools/` is not in the .exe, and the laptop that most needs to merge is the one with only the .exe on
it.** The command line is now a front end for the same code rather than a second copy of it — and `practice_log.write` came along with it, because
the tool had its own copy of the write loop and a format with two writers is a format that drifts.

The rules are the ones this project already had, said once more where they now live:

- **Running it twice changes nothing the second time.** Sittings are keyed by when they started and which song.
- **What this machine has WINS**, per setting and per file. A song already here keeps the copy being practised, whatever the other machine says.
- **Per FILE, not per song.** A sidecar arriving beside a tab we already have can only add settings we have not got, and the tab is left alone.
- **Nothing that belongs to the MACHINE moves** — audio device, calibration, latency — and the report says so out loud, because "what did it just do
  to my sound card" is the question this feature would otherwise raise.
- A `.bak` is left beside anything rewritten, which is why it runs in one step instead of asking first.

Both new modules are named in `pickhero.spec`. They are imported inside the functions that use them, so nothing in the static graph reaches them —
the verovio lesson — and this is the one feature that exists *for* the .exe-only laptop, so failing there and nowhere else would be the worst
possible place for it.

### "Every Song Has Four Files" Was A Promise, Not A State

*"Ab wann hat jeder Song 4 Files? Muss ich in jeden Song reingehen? Einmalig beim Öffnen der App wäre praktischer."*

He read the feature correctly and found the hole in it. The sidecar was written on the way OUT of a song, after a measurement, a rename or a
download — all the moments when something CHANGES. Which meant a folder of fifty songs practised before the feature existed had **no** sidecars at
all, and "every song has four files" would have come true one song at a time, in whatever order they happened to be played. Before copying anything
anywhere he would have had to visit every single one.

So the song list writes the missing ones when it scans. Two rules keep it honest:

- **Only where there is something to carry.** A song nobody has touched gets no file: an empty sidecar is clutter that also LIES — a file saying
  "settings live here" when they do not. That song is simply three files instead of four, and copying it loses nothing.
- **An existing sidecar is never rewritten.** It may have arrived from the other machine and be newer than anything here, and overwriting it on a
  scan would silently undo an import.

Which makes the scan two-way and idempotent: it adopts what the folder knows and this machine does not, and it writes what this machine knows and
the folder does not. Run it twice and the second run does nothing.

### The Songs Folder Could Only Be Changed From A Command Line

*"Import hat auf NB2 funktioniert. Wie kann ich jetzt den Standort-Ordner ändern?"*

With `--songs` — which on the laptop that has nothing but `MySician.exe` on it means it could not be done at all. The **third** time this exact gap
has surfaced in a week: the merge tool lived in `tools/` and so did not exist in the .exe, `ffmpeg` needed a script to fetch it, and now this. The
pattern is worth naming: **anything that can only be reached from a shell does not exist on the machine that most needs it.**

It is a row in the settings screen rather than a new key, because CLAUDE.md already says where this belongs — the place for anything set once that
then lives on invisibly — and because a row SHOWS the current folder while a keybinding shows nothing. The path is shortened from the **front**: the
half that identifies it is the end, and every one of these paths starts the same way.

Two details that are the difference between working and nearly working:

- **The stored path is absolute.** A relative one resolves against wherever the .exe was started from, which is how this app once died before
  drawing a single frame — `Config.songs_path` carries that scar already.
- **It returns to the song list.** The answer to "did that work" is the list of songs, not a settings row that says a path.

And because pointing at a new folder is an ordinary scan, a folder carried over from the other machine brings its sidecars in on arrival — the same
path as every other reload, rather than a second one written for this case.

### Born To Be My Baby: Nothing Downstream Was Broken

*"Bei Born to be my baby scheinen alle Syncs zu versagen. Kannst du das bitte mal analysieren?"*

Measured on the player's own three files, every part that could have been at fault was fine:

| | reads |
|---|---|
| the listening | 40 of 43 windows, 0 ambiguous, one section, no breaks |
| Songsterr's bar map | 43 of 43 windows, 68 ms scatter, 149 points against 149 measures |
| the two maps against each other | within ~100 ms across the whole song |
| the follow loop, simulated at 60 fps over the real map | worst error **17 ms**, **zero** snaps |

The song is a real find in one respect — the recording runs about **1.2 % slower than the tab throughout**, so the offset walks from −0.2 s to
**+2.6 s** over four and a half minutes, the largest warp this project has met. `SYNC_PULL_FRACTION` gives 150 ms/s of authority against the 12 ms/s
that needs, so the picture tracks it without a visible correction. That part works.

**The failure was one step before all of it, and it was a regression from three days earlier.** He carried the tab and its `.songsterr.json` across
by hand — no sidecar, so no stored song id. Then:

1. `_bar_map_available()` said yes, because the **cache** is there
2. so the new "undecided songs start on the bar map" default set the source to `songsterr`
3. and `_start_auto_sync` refused, because it asked a **different question**: is an **id** stored

The measurement never ran. Nothing was ever stored. Every attempt answered *"no link is stored"*. Two questions about the same thing, asked
differently in two places — and the one that decides was not the one that does the work.

Both halves are fixed, because one is the correct fix and the other holds when something else gets it wrong:

- the guard now asks `_bar_map_available()`, the same question the default asks
- **the song id is taken out of the cache**, where it has been written since the first day and nothing ever read it back. `Ctrl+U` existed to type
  in by hand a number the song was carrying all along.

The lesson is not about Songsterr. It is that **a capability check and a permission check that disagree produce a feature that silently does
nothing** — and the default I had just changed turned a latent disagreement into every sync on the song failing.

### Naming The String Is The Player Saying So

*"Können wir noch was einbauen, damit ich beim Stimmen die Saite wählen kann, falls die falsche erkannt wird."*

He asked for the case where the tuner picks the **wrong** string. The bigger half is the one he did not name: `nearest_string` returns **None** when
no target owns the reading, and a string far enough out that nothing owns it is exactly when a tuner is most needed. A fresh string four hundred
cents flat got no answer at all — the screen simply sat there saying "Play a string" while he was playing one.

`1` to `6` name a string, and with one named the catch window stops applying: naming it IS the player saying which one it is. Three details:

- **6 is the low E**, the way a guitarist counts and the way the rest of this app already numbers strings (`F1`–`F6`, `active_strings`). The pips are
  drawn low-first, so the numbers read left to right — and each one is **written under its pip**, because a tuner is read with a guitar in both hands
  and 6-is-the-low-E is a convention rather than something the screen would otherwise say.
- **The same key lets go.** The player who pressed 5 to escape a wrong guess presses 5 again to stop, without hunting for a second key. Letting go
  drops that string's reading, which was measured against a target that is no longer the question.
- **An octave is still refused.** The window is ±900 cents — wide enough for any string a person would actually try to tune, and stopping short of
  1200 keeps YIN's octave error out. A reading an octave up is the detector being wrong, not the string being wrong.

### The Nut Rides With The Playhead

*"Es geht darum, dass der Balken die aktuelle Stimmung der Saite anzeigt. Der Wert je Saite ändert sich während dem ganzen Song nicht. Es ist nur
eine zusätzliche Orientierung, damit man besser weiß, ob man auf Saite D oder G ist."*

**I read his first sketch as a progress bar and built a plan for one.** It was a drawing over a screenshot, not a feature, and it meant the opposite
of what I took it for: not something that CHANGES with the song, but the one thing on screen that never does. Six letters on the playhead saying
which string each lane is. He had to stop me — and the lesson is that a mock-up drawn over a screenshot says what it should LOOK like and nothing
about what it MEANS, so the meaning has to be asked for rather than inferred.

It is called the **nut** because that is the part of a guitar where the open strings are named, in exactly this order. This one rides with the
playhead instead of sitting at the top of the neck — moving in the hybrid view, standing still in the standard one, which is the easier half.

Three things it has to get right:

- **See-through.** The notes underneath are the ones being played, so a label that hid them would cost more than it gives.
- **Only the row being played**, in hybrid. Six letters on every row would be a column of labelling down the page, and the question they answer is
  about the hand, which is on one row at a time.
- **`nut_letters` is where the two orders meet.** `tuning_notes` reads low to high because that is how a player tunes; the lanes are drawn the other
  way up, lane 0 being the high e. Reversing it once here beats a `5 - i` in every caller.

All six discs are identical, so one is built and blitted six times — six SRCALPHA surfaces a frame is sixty a second for a picture that never
changes.

### A Margin Is Measured In Centimetres, Not Pixels

*"Links und rechts am Rand ein Abstand von 1-2 cm, damit meine Augen nicht ganz bis an den Rand fahren müssen."*

`SHEET_SIDE_PAD = 24` was comfortable on the laptop it was written on and a hairline on a desk monitor, because a margin is about **the distance the
eye travels** and that is a physical measurement. It is a fraction of the width now — 3.5 %, about 1.2 cm at 1920 — and never less than the 24 px it
used to be, so no screen ends up worse off.

The reason this is safe where the footer was not: **it is horizontal.** The footer once changed its own height by saying how many bars were on a row,
which changed the room, which changed the head size, which walked 44.4 → 44.5 px. This changes how many bars fit on a row and leaves the row HEIGHT
alone. The test asserts that on the signature rather than by grepping the source — `_sheet_pad` is a staticmethod taking a width and nothing else, so
it cannot see the layout it feeds. That makes the loop impossible rather than merely absent today.

### The Lead-In: Where The Eye Already Is

*"Bei langen Tönen schaue ich bereits nach links, verpasse dann aber oft um 150 ms den ersten Ton."*

The diagnosis is his, and it is exact. On a held note at the end of a row the eye has already moved to where the music is about to continue — and
until now there was **nothing there to read**. So the entry was guessed, and a guess is late. 150 ms late, measured by the person doing the guessing.

So a second, quieter playhead runs in on the row below and reaches that row's first note **at the moment the music does**. Nothing about it is
decoration: it exists so the entry can be read instead of counted.

Three decisions worth keeping:

- **It targets the row's first ANCHOR, not the margin.** A row whose first bar opens with a rest has its first note further in, and that is the
  moment being led to.
- **Always, at every row change.** A cue that only turns up sometimes is one that cannot be planned around — and planning the entry is the whole job.
- **`lead_in_x` returns None outside its window**, so the caller has one thing to check and a bar that has already landed cannot be left on screen.

**And a measurement that changed the design.** The first version only moved, and the runway is the left margin and nothing more — **56 px at 1600
wide**. A second of travel across that is about a millimetre a frame, which is motion the eye can miss: the exact failure the feature exists to fix.
So it brightens as it comes, from 0.18 to 0.55 of the playhead's colour, over the same second. The brightening is the half of the signal that does
not depend on how wide the margin happens to be — and the share that drives it is computed from the position that was already chosen, so the two
can never disagree.

### What this is not

It is still a windowed search, and a window has no idea what the window before it found. That is what lets one match the third chorus
while its neighbour matches the first. **A monotone path (DTW) cannot do that by construction**, and on the chroma this file already
computes it runs over a whole song in 5 s — measured. That is the next piece of work, and the reason this one stops here rather than
tuning thresholds further.

**What Songsterr actually does, since it is the benchmark:** nothing like this. `songsterr.com/api/video-points/{song}/{revision}/list`
returns **a timestamp per measure** into a YouTube video. It is a made map, not a found one — by hand, or born with their own
transcription. Go PlayAlong asks for "2 to 5 points" by hand; Soundslice has you tap `T` on every barline. Every tool that solves this
well solves it with a human somewhere in the loop, which is worth knowing before spending another week on the search.

## The Recording Is Only Synced Where Somebody Listened

"Thunder synct beim Solo ganz schlecht und liegt weit daneben." Read straight off the run log, and the app was already telling him in a
line nobody reads at the moment it matters:

```
mp3_sync_points   11   22s:+11110ms 34s:+11116ms 40s:+11016ms 52s:+10976ms 76s:+10769ms
                       106s:+10703ms 118s:+10757ms 142s:+10756ms 166s:+10897ms 178s:+10895ms 202s:+10967ms
mp3_sync_covers   22-202s of 382s   47 %
```

**The last point is at 3:22 and the solo is at 3:49.** Every note past 3:22 is placed by extrapolating the last measured section, over
half a song that was never listened to — and the offsets that WERE measured wander from +10703 to +11116 ms, 413 ms of real drift, with
section rates swinging from -1.64 % to +0.59 %. Extrapolating thirty seconds past the end of that is worth a fifth of a second at best
and much worse at the rates this song has shown. `mp3_worst_drift_ms` reached 153 in one of the runs.

**The automatic pass did not fail silently, it failed loudly and in the wrong place.** The panel says `found by listening — 28 of 51
windows usable` and `measured 0:21–3:21 of 6:21`, which is honest and complete. It is also printed once, in blue, next to ten other blue
lines, while the player is at 0:00 — and read at 3:49, where it is the only thing on screen that explains what he is seeing, it is not
on screen at all in any form that says "this applies to you NOW".

**The line is said where it applies now.** `_beyond_sync_line` speaks only while the playhead is outside `SyncMap.covers()`, in the
warning colour, and the size it offers is `drift_seen_ms()` — how far the recording wandered where somebody WAS listening. A modelled
bound would be a promise; this is a number the song has already produced. Nothing is said inside the span, and nothing on a song with a
single stored offset, which claims to have been measured nowhere and so has no edge to fall off.

**And then the key it points at turned out to be broken, which is why this chapter grew.** `Shift+S` was going to be the answer that
needed no code — until it was read:

- **`SyncMap` threw the stored offset away the moment one point existed.** `offset_at` returned the interpolation and ignored
  `base_offset_ms` entirely. So on every song that had ever been synced, `Shift+N`/`Shift+M` were DEAD: the HUD went on printing a number
  the player could change while the recording did not move a millisecond. The oldest fault in this file, in the one place nobody looked.
- **And `_set_sync_point` saved that dead number.** `here = (playback_ms, self._mp3_offset())` — the nudge, not the offset in force. On
  this player's song the map reads +11.0 s in the solo and the stored offset is +0, so the one press meant to rescue a drifting tail
  would have written a point saying zero: not a repair, a demolition. **The advice to press it was given before the code was read**, and
  it would have cost him his sync.
- **The offset is a nudge ON TOP of the map now**, and a point records the sum. Pressing spends the nudge — left standing it would apply
  a second time, to the whole song, including the parts already right. The workflow is what it always looked like from outside: nudge
  with `Shift+N`/`Shift+M` until it sits, then `Shift+S` to pin it there.

**A test helper had to change with it, and that is worth its own line.** `_mark` set the stored offset to an absolute value and pressed;
it only ever worked because the map discarded the number and the press saved it anyway. It nudges by the difference now, which is what a
hand does.

## Slowing The Tab Down Did Nothing At All

"Kleiner machen geht nicht richtig — es haengt meist bei Groesse 1 und ignoriert kleiner machen. Groesser machen geht, aber das macht den Bildlauf schneller."

Exactly right, and measured on three real songs before touching anything:

| Faktor | Papa Roach | Bon Jovi | timing test |
|---|---|---|---|
| 0.4 | 191 px/s | 432 px/s | 173 px/s |
| 0.6 | **191** | **432** | **173** |
| 0.8 | **191** | **432** | **173** |
| 1.0 | 191 | 432 | 173 |
| 2.5 | 477 | 683 | 433 |

Every factor below 1.0 produced the identical picture. `window = max(MIN, min(fit_window, window))` clamped the window back to the size at which every note keeps its full head — so the number on screen walked down to 0.4 while nothing moved, which is the "feature that cannot be seen working" fault in its purest form.

- **The rule it was protecting is real but was read too widely.** Notes must not change size WHILE SCROLLING. The trim happens on a keypress, which is the same moment the automatic already resizes them — and the app deciding to shrink notes is a different thing from the player asking it to.
- **Two floors, and the wrong one was in the way.** `MIN_FRET_DIGIT_PX` (34 px of type, so 41.6 px for a two-digit head) was fitted in "Eleven Or Twelve" for reading a number crossing the screen at 430 px/s. Applied to a tab the player is deliberately slowing down it asks the wrong question — and it meant **every song containing a two-digit fret could not be slowed at all**, because its head already sat on it. That is most rock songs. A hand-requested slowdown uses the older, harder `MIN_HEAD_PX` (26) instead.
- **Measured after: Papa Roach 191 → 112 px/s, Bon Jovi 432 → 270, the timing test 173 → 102.** Bon Jovi is the two-digit case that could not move at all before.
- **A press that changes nothing is put back and says so.** At the floor the key now answers "the notes are already as small as they may get" rather than storing a factor the display is not honouring.
- **Removing the clamp broke the speed floor and the suite caught it**, in the one case nobody would have played: a song so dense its notes must overlap had its window recomputed straight back down through `MIN_VISIBLE_WINDOW_MS`, to 167 ms. The trade only runs when the player actually asked to slow down.

## Making The Tuner Simpler Meant Taking Things Away

Three things it asked of the player that it did not need to.

- **It asked which tuning, and the app already knew.** The song list reads every file's open strings and shows them on the row; the tuner is
  opened from that list, with a song under the cursor. So it opens on THAT song's tuning and says where it came from
  (`from Papa Roach - Leave A Light On`). All sixteen named tunings render to distinct letter strings, so `tuning_for_notes` is a lookup and
  not a guess — a song in a tuning nobody named, or one not read yet, falls back to Standard exactly as before, and `LEFT`/`RIGHT` still
  override. Picking by hand drops the song's name from the line, because it would then be describing something no longer true.
- **It showed six bars, of which five never move.** Finding the one that does is what the little arrow beside them was for — a cue that only
  exists because the layout hid the answer. One string gets the screen now: its note at 96 px, one needle as wide as the window, and six small
  pips underneath for which strings are done. A tuner is about the string in your hand.
- **It reported cents, which is a measurement and not an instruction.** "−34 ¢" asks the player to know that negative means flat and that flat
  means turning the peg the tightening way. `advice()` says **"Too low — tighten"**, then "Hold it…" inside the band, then "In tune" once it
  has been held; the number stays underneath in small type for anyone who wants it. It is tested as a property — flat says tighten, sharp says
  loosen — rather than by its wording.

## A Tuner Must Not Believe The Calibration

The playing screen has always had a chromatic strip — nearest note, cents, a bar. That is the wrong instrument for tuning up: it says "you are playing a G#", not "your D string is 34 cents flat", and it cannot show which strings are already done. `ui/tuner_menu.py` is the other one, opened with `U` from the song list.

**No library is involved, and none is needed.** The pitch is aubio's, which the app has run since the first day, and a tuner is that pitch against a target: `1200 x log2(heard / target)`. The 16 tunings were already in `note_utils.NAMED_TUNINGS`. What a tuner has to get right is not the arithmetic but what it refuses to say.

- **It reads the RAW pitch** (`get_tuner_data(raw=True)`, `detector.last_freq_raw`). `_correct_octave_jump` halves a frequency whose half lands near a CALIBRATED string, and this player's stored calibration has the A string an octave low. Being wrong about the octave while playing costs one note; being wrong about it while tuning makes them detune the guitar to match.
- **The catch window is derived from the tuning, not fixed.** The test asserting that no reading can be owned by two strings failed on **DADGAD**, whose G and A sit a whole tone apart — a fixed 2-semitone window owned both, and the tuner would have named whichever it rounded to. It is half the closest pair in the chosen tuning now, capped at `CATCH_SEMITONES`. Every named tuning is checked at ±0.99, ±0.5 and 0 semitones from every string.
- **A pitch no string owns names nothing.** A tuner that guesses sends the player the wrong way, and further out with every turn.
- **In tune is a state that has to be HELD** (`STEADY_MS`, 400 ms). One frame inside the band is a string passing through the note on its way somewhere else, and going out again takes the tick back.
- **Rows read low string first**, the order a guitarist tunes in and the reverse of the string NUMBERS, where 1 is the high e.

## A Note Head Is Squeezed Sideways, Not Downwards

A dense song shrinks its note heads to buy look-ahead — see `_recompute_scroll_speed`. What was never noticed is that the squeeze is
entirely **horizontal**: look-ahead is bought and sold in width, while the lane is as tall as it ever was. Measured on the song the player
reported, a solo track at 135 BPM whose sixteenths sit 111 ms apart, in a 1277x771 window:

| | |
|---|---|
| head after shrinking | 26 px (the `MIN_HEAD_PX` floor) |
| lane height | 56 px |
| **vertical space unused** | **30 px, 53 %** |
| look-ahead at full-size heads | 2.0 s — unreadable |

So the head now carries its own height (`_head_h_px`), taken from the lane rather than from the music: full-size on a roomy song, where it
equals the width and the note stays round, and full height on a dense one, where it does not. **This costs no look-ahead whatsoever** — the
window is computed from the width alone, and the test asserts that rather than trusting it.

Two things worth keeping straight, because the first version of the write-up got them backwards:

- **The height makes the NOTE bigger, not the number.** At a 26 px head a two-digit fret is limited by the width, and more height does
  nothing for it. The digits grew from 14 px to 21 px for a different reason: the old rule sized them at a fixed `radius * 1.1` and left
  room unused, where `_fret_font` now fits them to the space that is actually there.
- **Every fret number in a song is sized for the widest label in it.** Sized to its own label instead, a lone "5" towers over the "15"
  beside it, which reads as emphasis the music never asked for.

## One Curve For Every Note

"Im Moment sind die breiteren Noten weniger abgerundet und mehr eckig." Exactly right, and it followed from the head being squeezed sideways.

The corner radius was `min(head width / 2, head height / 2)` — and since a dense song buys look-ahead by narrowing the head while it keeps the
lane's full height (see the chapter above), the width is the smaller of the two on every song that matters. So a sustained note got corners
fitted to a width it does not have, and read as a box beside the round short ones next to it.

- **The curvature is the HEIGHT's business and nothing else's.** One shape for every note now — a rounded rectangle with a corner of half the
  head height — so a short note is a circle, a held one is a capsule, and the curve where they meet is identical. pygame clamps the radius to
  half the shorter side by itself, so a head narrower than it is tall stays a capsule instead of growing corners.
- **The ellipse branch is gone with it.** A short note used to be drawn as an ellipse and a long one as a rect, which is two shapes to keep in
  agreement for no gain: a square rounded rect IS a circle.
- Measured on a real board: 44x44 corner 22 and 222x44 corner 22, one radius for both. The test asserts the property — every head on a board
  carrying both a quick note and a held one comes back with the same corner — and it fails on the old rule for the dense case, which is the one
  the player was looking at.

## Eleven Or Twelve

"In a fast solo I can barely see whether it says 11 or 12." Measured on the app as it stood, in the same song:

| | |
|---|---|
| a ONE-digit fret | **42 px** of type |
| a TWO-digit fret | **21 px** — half of it |
| the head it sits in | 33 px wide, 49 px tall |

A number is wider than it is tall, and the head is squeezed **sideways** to buy look-ahead (see the chapter above) — so the digit was limited
by the one dimension the song was spending. The height was already free and could not help.

- **The head's WIDTH is sized for the widest label the song contains**, the same rule the FONT already followed. `_fret_digits` is therefore
  computed before the head rather than after it — it was set at the end of `_recompute_scroll_speed` and read at the start, which would have
  resized every note one frame in, and a note that changes size while scrolling is the one thing this display must not do.
- **Only the broken case pays.** Measured: a fast two-digit song goes 21 px → **34 px** of type and 4.0 s → 2.5 s of look-ahead; a fast
  single-digit song and a roomy song are bit-for-bit unchanged. Trading time for size is allowed here; trading away the warning is not, so the
  floor is still `MIN_VISIBLE_WINDOW_MS`.
- **The digits are bold.** A thin stroke is the first thing to disappear at speed, which is exactly when the fret number matters most.
- **An open string is grey, whichever string it is.** The lane already says WHICH string — that is what the six lanes are for — so the colour
  is free to say something the position cannot, and "nothing to fret" is the most useful thing it can say. It is what makes a chord read at a
  glance: the open strings drop back and the shape the hand has to make stands out. Grey is neither a string colour nor a feedback colour, so
  the separation the palette is built on holds.
- **Fingering cannot be coloured, and the reason is worth writing down.** Guitar Pro DOES carry a left-hand and a right-hand finger per note.
  Both were `Fingering.open` — "not given" — on **6193 of 6193** notes in the player's own tabs. So the field exists and transcribers leave it
  empty; inferring it from fret position would be a guess dressed up as data, which is what this project refuses everywhere else.

## Practice Speed Belongs To The Song

`tempo_factor` was one number for the whole app, so the solo being learned at 70 % opened the next song at 70 % too, and the song you had
finished opened slowed down because something else needed it. `song_tempo_factors` keys it by song; anything not in there starts at full
speed, and full speed is never written (an entry saying 1.0 says nothing).

- **The plain `tempo_factor` stays**, because tools outside the app read it: `record_reference.py` writes it into a take's manifest, and an
  analysis that does not know the speed reads a stretched take against the wrong grid — which cost a whole session once.
- **And keeping it is exactly what then wrote the wrong number.** `practice_tempo()` went on reading the global value, so the first take
  recorded after this change said 80 % for a song played at 100 %, and `analyze_play_along.py` read that take at **13 %** instead of 91 % —
  which looks precisely like a detector that has stopped working. It reads `song_tempo_factors[key]` now, and a song with no entry of its own
  is **1.0**, not the global value: that is what the app opens it at. A setting that moves house has to be followed into every reader, and the
  writer outside the app is the one nobody looks at.
- **The analysis no longer believes the manifest either** (`check_tempo`). It measures the speed anyway and overrules a stated one that
  another speed beats by a quarter — 51 strikes explained against 33, where a correct speed is a sharp peak (46 against 40 at its neighbour).
  Same rule as everywhere else here: a tool that reports a number without checking the assumption underneath it is measuring itself.
- **The settings screen shows it as "per song", not as a value.** A global number that no longer decides anything is a lie on a screen whose
  entire job is saying what is set.

## The Chord View Was A Key And Not A Setting

"Shift+C fehlt auch im Settingsmenü." Right, and that screen exists for exactly this: anything set once and then living on invisibly. The chord
view was screen state, so it was forgotten at every song and could not be found anywhere — which is indistinguishable from a feature that does
not exist, and is how the player reasonably concluded it did not.

It is `Config.chord_view` now: a row on the settings screen, marked when it is not standard, and written back when `Shift+C` toggles it in the
song. The key and the row are the same setting, which is the rule every other pair on that screen already follows.

## A Setting You Cannot See Is A Setting You Cannot Undo

Forty-one keys are handled while a song runs. That is right for the ones the hands reach for with the guitar still on — play, wait mode,
tempo, loop, `K` — and wrong for the rest: a fret limit, a muted string, a noise gate is set once and then lives on, invisible, changing how
everything scores. A fret filter left switched on once made whole songs unplayable and nothing on screen said so.

`ui/settings_menu.py` (`O` from the song list) is therefore not a way to CHANGE those settings — the keys already were — it is a way to SEE
them.

- **Anything not on its standard value is marked**, in the accent colour and with a dot, and the header names them: "2 settings away from
  standard: Fret limit, Strings played". That line is the whole feature. The test that matters asserts a changed fret limit and a muted
  string appear in it, and that a fresh config produces nothing — a screen that always claims something is off teaches the player to ignore
  it.
- **`R` resets one row, not everything.** The value that needs undoing is usually one somebody changed by accident; losing the audio device
  and the calibration along with it is a punishment for having noticed.
- **Every row explains itself in terms of the guitar**, in one line, for the selected row only. A setting whose effect on the score is
  invisible is left where it is out of fear.
- **Saved as it is changed**, so there is no OK button to forget. The device and calibration screens are opened from here with ENTER and come
  back here, not to the song list — `App._return_to` exists for exactly that.
- **The strings row is six settings in one**, with a cursor of its own (left/right picks, ENTER mutes). `active_strings` is indexed by GP
  string number minus one, so index 0 is the HIGH e while a guitarist names the low E first; the row is drawn low-first and the test pins the
  mapping, because an off-by-one here mutes the wrong string and reads as a detection fault.

## Two Keys That Were Right For One Job And Useless For The Other

- **An arrow key moved one BEAT, and nothing else.** That is the right step for placing a loop marker and useless for reaching the chorus of a
  four-minute song: at 273 ms a beat that is nine hundred presses, and with key repeat at 40 ms it is half a minute of holding the key while
  the picture scrolls past. So the same ladder the backing-track offset already uses — plain, Shift, Ctrl — with each step chosen from what it
  is FOR: a beat to place a loop, a **bar** to walk a phrase, **30 s** to reach a section.
  - **Shift SNAPS to the bar line**, rather than adding a fixed number of beats. The timeline carries real measures, so this stays on the bars
    through a time-signature change and lands where the tab is drawn rather than near it. A margin either side, because pressing back from just
    after a bar line has to reach the PREVIOUS bar and not stand still on the one just crossed.
  - A tab that parsed without measure info falls back to the beat, because a key that silently does nothing is worse than one that does less.
- **Changing instrument threw the position away.** The tracks of one file share a clock — bar 40 of the rhythm guitar is bar 40 of the lead —
  so restarting at the first note is not a fresh start, it is losing your place. And somebody comparing two versions of a passage changes track
  precisely BECAUSE they are at that passage. `_load_song` takes `resume_at_ms`, clamped to the new track's length, since it may be shorter.
  The screen is rebuilt from scratch on that path, so the position has to be carried over by hand.

## Nine Out Of Ten Red Notes Are Not About The Playing

"Kannst du meine Logs je Song lesen und mir helfen — wie ein Gitarrenlehrer." The run log already holds what a teacher needs; what nobody had
done is ask what a red note is EVIDENCE of. Every missed note in three complete runs of two real songs, classified by joining it to the strike
that arrived nearest it:

| why the note failed | Leave A Light On | the same song again | Californication |
|---|---|---|---|
| subharmonic — an arpeggio read as one note | 72 % | 71 % | 65 % |
| a strike arrived carrying no pitch | 17 % | 10 % | 23 % |
| **a clean reading of a WRONG pitch** | **8 %** | **9 %** | **9 %** |
| an octave out (green on screen; counted here for completeness) | 2 % | 2 % | 1 % |
| no strike within the window at all | 0 % | 8 % | 2 % |

**So a report that simply listed the weakest bars would spend most of its advice on passages that were played correctly**, which is the worst
thing a teacher can do and is exactly what the first version of this did. `tools/coach.py` therefore reports only what it can stand behind:

- **A strike that never arrived** is the one unambiguous fault, and **a clean reading of a different pitch** names the interval it went wrong
  by. Those two are the playing.
- **Timing is honest even where the pitch is not**: a subharmonic strike proves something was struck at that moment, whatever the detector
  made of it. So the timing per bar is measured over every strike, not only over the readable ones.
- **Everything else is counted and named as unreadable**, and a passage whose failures are all unreadable says so in as many words rather than
  being ranked among the weak ones. Absence of evidence is the commonest thing in this signal path.
- **The trust check runs first and outranks everything.** A wrong input device makes every other number in a log meaningless — this project
  has spent whole sessions on playing that was never in the signal path — so `trustworthy()` reports the room microphone, the gate that ate
  the audio, a peak below where the pitch rots, and dropped buffers, before a single bar is named.

**And the log had to become self-contained first.** The note table was `note_ms string midi verdict`: milliseconds locate a note for a machine
and for nobody else, and everything else needed the tab file beside it. It now carries the **bar**, the **fret**, what the tab asked for
(`tech`: bend, slide, hammer, dead, palm mute, let ring) and how many strings were written at that moment — so "practise bars 36 to 45, frets
0 to 5, there is a slide in there" comes out of the log alone, and a log can be handed to anybody without the song.

## Two Kinds Of History, And They Answer Different Questions

`progress.py` keeps the BEST a song has ever been played — one record per song, overwritten as it improves. That answers "am I getting better
at this piece" and cannot answer "how much did I play this month", because it forgets everything except the peak. `practice_log.py` is the
other half: one line of JSON per session, appended, never rewritten, read by `tools/practice_report.py` for day, month, year and song totals.

- **The app does not draw it.** A diary rendered inside the app competes with the notes for screen space, and the format is deliberately one
  anything can read — the question behind it was "so I can build a dashboard".
- **Time is real seconds with the song running.** Not song time, which at 70 % practice speed is shorter than the time actually spent, and not
  wall-clock time, which counts the coffee taken with the app paused.
- **A struck note is a strike the microphone heard**, right or wrong. Zero when audio is off, with the minutes still counted — the playing
  happened either way. Both counters live on the SCREEN, not in the matcher: the matcher is reset by a seek, a loop and a tempo change, and a
  diary that forgets an hour because somebody pressed PgDn is worse than none.
- **A session with no score says so** rather than claiming 0 %. A sitting spent looping four bars has no accuracy, and a zero is a lie a
  dashboard would happily average in.
- **Written once, when the sitting ends** — leaving the song and closing the window both reach it, because either can be the end and neither
  happens reliably. Under `MIN_SESSION_SECONDS` nothing is written: opening a song to look at it is not practice.
- **The dashboard is generated, not live** (`pickhero/dashboard.py` → one HTML file). It follows the layout of the player's OWN Yousician
  dashboard, because that is the one they read without thinking — but with the charts drawn as plain SVG rather than pulled from a CDN: an
  offline-first practice app whose dashboard needs the internet to draw a bar chart is a contradiction. Everything is added up in Python and
  the browser only draws, so the arithmetic is testable and the drawing is checked by looking at it.
- **It rebuilds itself when the app closes, and it had to move into the package to do it.** `pickhero.spec` bundles `pickhero/` and nothing
  else, so a builder in `tools/` is simply absent on the machine running the EXE — which is the machine whose dashboard most needs to keep
  itself current. `tools/make_dashboard.py` is now the command line around it, so a fix reaches both at once. On the way OUT rather than on
  the way in, and AFTER `close_session()`: that call is what writes the sitting just finished, so a page built at startup is permanently one
  session stale and never shows the practising somebody just did. Measured: 1.5 ms at 100 sittings, 38 ms at 5000, 224 ms at 20000 — all of
  it after the last frame. A failure prints and is swallowed; an exception on the way out is a crash on exit, which looks like data loss.
- **The week view sums in the browser, so it is tested in one.** Every day of the current week with all three figures and the week's own
  total, arrows one week back and forward. It deliberately ignores the year chips and the metric switch above it: a week showing one number
  cannot answer "what did I actually do", and a week emptied by a chip being off looks broken rather than filtered. Backwards stops at the
  first week ever practised and forwards at this one, because a nav that walks into empty weeks tells the player nothing. Days are handled in
  UTC throughout — the log writes local calendar days and they are compared as strings, so a timezone must never be allowed to shift one.
- **Two machines, one player: `tools/merge_stats.py` brings the other one's history over.** The constraint that shaped it is that running it
  twice must change nothing the second time — nobody remembers whether they already merged, and a doubled history cannot be told apart from
  having practised twice as much. Sittings merge by (`started`, `song`), which two machines cannot both invent and the same file cannot bring
  twice. `progress.json` is a high score, not a statistic: the better record wins WHOLE (mixing one run's hits with another's accuracy
  describes a run that never happened) and `attempts` takes the larger rather than the sum, because a sum is exactly what cannot be done
  twice — the honest count of sittings is in the practice log.
- **What a sync must NOT carry is the interesting half.** `merge_stats.py` brings the per-song settings across — practice speed, backing
  track, both offsets, favourites — and deliberately leaves the audio device index, the calibration and the latency offset alone. Those
  describe an interface and a sound card, not a player; copying the whole `settings.json` is the obvious move and would break the other
  machine's input while looking like a settings problem. An entry the receiving machine already has always wins: it was set there, on that
  instrument, and a sync that silently overwrites what you just adjusted is worse than no sync.
- **A song name lands inside a `<script>` tag**, and a song called `</script>` closes it. The embedded JSON escapes `<` and `>`; the test that
  found that is the reason it is written down here.

## Profiled Again, And This Time It WAS The Notes

Asked to make the app faster, and the answer is only worth having with a profiler in front of it. A frame of the player's own song
(1314 notes, 1280x720), broken into its steps:

| | per frame | share |
|---|---|---|
| `_draw_notes` | **1.03 ms** | 39 % |
| `_draw_lanes` (board, strings, bar lines) | 0.46 | 20 % |
| `surface.fill` | 0.37 | 16 % |
| `_draw_hit_zone` | 0.12 | 5 % |
| `_draw_hud` | 0.11 | 5 % |
| **whole frame** | **2.27 ms** | of a 16.7 ms budget |

**Inside `_draw_notes` it is the ROUNDING.** A frame issues 48 rounded-rect calls — 24 notes, a fill and a border each — and **46 of the 48
are the same size**, because one head size is chosen for the whole song. Stubbing the calls out puts the floor at 0.39 ms, so 0.64 ms of that
1.03 is SDL drawing arcs. Measured directly: 24 heads drawn as rounded rects is **0.519 ms**, the same 24 blitted from a cached surface is
**0.056 ms**.

So `_head_surface` draws each head once and blits it after that. **`_draw_notes` 1.03 → 0.44 ms, the whole frame 2.27 → 1.88 ms (-17 %).**
The cache holds **14 entries** on a real board — six string colours plain and dimmed, plus the open-string grey — and stops growing, which the
test asserts over 600 frames rather than trusting. The feedback colours are discrete, not a fade, so an animation cannot thrash it; it is
cleared with the font cache, because a Surface outlives `pygame.quit()` no better than a Font does. The picture is **pixel-identical**: 0
pixels differ in colour and 0 in alpha against drawing it in place.

**Three things were measured and NOT built, which is half the value of profiling:**

- **Baking the background into a surface is a LOSS.** A full-screen blit is **0.63 ms** against **0.23 ms** for a fill. The obvious
  optimisation is the wrong way round.
- **Baking the board strip saves 0.17 ms and costs the layering.** The strings are drawn OVER the bar lines the way they lie on a guitar, and
  the bar lines move; a baked strip would have to go under them and the strings would end up beneath the wires.
- **Everything else is already healthy**, so nobody looks there again: loading a GP6 container 25 ms, `NoteMatcher` 0.7 ms, `PlayingScreen`
  0.3 ms, and the audio callback **0.24 ms of its 11.6 ms hop — 2 %**.

**And one measurement of mine was worthless, which is the recurring lesson.** Timing `_neighbour_gaps` over a whole song showed it growing to
2.3 ms at 5600 notes — except `_draw_notes` calls it with the VISIBLE notes, never all of them. I had measured a loop the app does not run.
A number is only worth what the call that produced it is.

## The Notes Were Never What Cost The Frame

The app ran "slow and stuttering" on a thin 14" laptop, and the obvious suspect on a scrolling display is the scrolling. It was not. Profiled over
60 frames of the playing screen:

| | share of one frame |
|---|---|
| **rasterising text** (62 surfaces a frame) | **79 %** |
| of which the footer alone | 66 % |
| drawing every note | 8 % |
| looking fonts up (uncached `SysFont`) | 6 % |

**The footer is the list of keyboard shortcuts. It never changes at all**, and almost none of the rest does either — the title, the tempo, the
tuning, the hit window. Only the clock moves, once a second. So `_CachedFont` keeps the surface and blits it again: **15.2 ms a frame → 1.5 ms**,
and a dense song (4200 notes of sixteenths) draws in 2.7 ms where the budget is 16.7.

- **Wrap the font, not the call sites.** The ~180 `font.render(...)` calls in `ui/` are untouched and anything added later is cached without
  knowing. `__getattr__` delegates `size()`, `get_height()` and the rest.
- **A font does not survive `pygame.quit()`** — it is a dangling pointer and rendering with it segfaults, which is verified rather than assumed
  (the test suite found it, because several tests run an init/quit cycle). Hence `clear_font_cache()`, called by `App.run` on init and by an
  autouse fixture between tests. A cache tied to a session has to be dropped with it.
- **The cache is cleared wholesale at `MAX_ENTRIES`**, not evicted one at a time. The only text that really varies is the clock, a re-render
  costs a fraction of a millisecond, and an LRU here would be bookkeeping to save nothing.
- **The run log now says how long a frame took** (`frame_ms_median`, `frame_ms_worst_tenth`, `frames_over_budget_percent`), measured BEFORE
  `clock.tick(60)` pads the frame out — `clock.get_fps()` reports the padded rate and reads a healthy 60 right up to the moment the machine can
  no longer keep up, which is the one thing it is being asked. A median under budget with a fat tail is something arriving in bursts; a median
  over it is the drawing. They are fixed in different places, which is the same reason strikes are named next to notes.

## Pausing Was Reopening The Device, And Seeking Was Redecoding The File

The player reported the picture freezing for up to three seconds on every space bar with a backing recording, the sound stuttering on the way
back, and the song then "jumping until it is in sync again". Three separate faults, and the first is a lesson this project had already written
down for the arrow keys and never applied to the pause.

- **Pausing closed the input device and resuming opened a new one.** That is the identical fault as "Seeking Must Not Reopen The Input
  Device" — a real device open on Windows, seconds of frozen app — except the space bar did it twice, once each way. It also threw the matcher
  away, so a run log lost every strike from before the pause. `_resume_audio()` re-anchors a stream that is still open and only opens one when
  there genuinely is none.
- **Pausing STOPPED the recording, so resuming was a `play(start=)`.** That decodes the file up to the point it starts from, which four
  minutes in is the seconds the player was watching. `Mix_PauseMusic` costs nothing, and `get_pos()` stands still while it is held — measured,
  because a clock that kept running would put the recording exactly the length of the pause out on resume. So a paused SONG suspends the
  recording; muting it, changing the file or jumping elsewhere still stops it. `_update_mp3` runs every frame while paused too, so it has to
  make the same distinction or it cancels the hold on the very next frame.
- **A held arrow key was 25 decodes a second.** Key repeat is 40 ms and every repeat seeked the recording. The FIRST seek of a burst is still
  immediate — a loop turn is a seek too, and delaying it would start the recording late every time round — and the rest are collapsed into one
  once they stop arriving (`MP3_SEEK_SETTLE_S`), with the recording held silent meanwhile.
- **And a stalled frame moved the song by the whole stall.** `_playback_ms` advanced by real elapsed time with no cap, so three seconds of
  blocked frame scrolled three seconds of music past uncredited and landed the picture somewhere the player never saw — the "it stands still
  and then jumps". Capped at `MAX_FRAME_STALL_S`; losing the time is the cheaper of the two, and the recording is pulled back into line by the
  ordinary sync a frame later.
- **Leaving the device open means draining what it hears.** Both capture queues are unbounded and a strike window holds 341 ms of audio, so a
  long pause with the guitar in hand would fill memory with sound belonging to no moment in the song. The paused branch of `update()` throws
  it away every frame.
- **The clock now starts AFTER the slow work of resuming, not before.** Set first, whatever the device and the decoder take is charged to the
  song and the picture jumps forward by it on the very next frame.

## Changing Instrument Took Longer Than Opening The Song

Which is the tell, because the two go through the same `_load_song`. Whatever is slower has to be something the FIRST open does not have — and
what it does not have is an old screen.

- **The screen being replaced was never torn down.** It went on holding the input stream and the MIDI output port, so the new one opened a
  second of each; on Windows that is a real device open, the cost this project has now paid three times (seeks, the pause, this). It also lost
  the sitting, because `close_session` lives in `stop_audio` and nothing on this path called it — an hour of practice quietly gone for having
  switched track.
- **The file was unpacked twice per open and twice again per change.** `_track_options` read the track list for the labels and
  `_playable_track_indices` read it again to ask which are guitars. For a GP6 container that is the BCFZ decompression, twice. It is read once
  now and kept, keyed by the file: a song's tracks cannot change while it sits there being played. Measured: 2 reads per open → 1, and per
  instrument change → 0.

## The Same File, Parsed Three Times For One Keypress

"Der Spurwechsel dauert noch immer sehr lange." The screen teardown and the double track-list read were fixed a week ago and it was still slow,
because the expensive thing was never those. `_load_song` reads the file for the NOTES, then again for the MIDI backing, then again for the guide
track — the same bytes, the same parse, three times, and a track change does all three afresh.

Measured on the player's own files, the cost is entirely in the XML parse and none of it in the unzipping:

| | GPIF | unzip | parse | whole track change |
|---|---|---|---|---|
| 4 Non Blondes | 3.9 MB | 5.0 ms | **150.8 ms** | 712 → **184 ms** |
| Kid Rock | 2.9 MB | 4.0 ms | **142.4 ms** | 494 → **138 ms** |
| Papa Roach | 0.4 MB | 0.6 ms | 10.1 ms | 60 → **24 ms** |

- **`_gpif_root` keeps the parsed document**, keyed by size and modification time — the same rule the song index uses, so a file that has not
  changed is not read again and one that HAS is read afresh rather than believed.
- **Nothing in the loader mutates the tree** (every `append` in that module is to a Python list), which is what makes one parse shareable and
  is asserted rather than assumed.
- **Two entries.** Nothing here works on more than one song at a time, and a stale tree would be far worse than a slow one.
- What is left is the three note extractions themselves, which are real work per track: 35 ms each on the biggest file.

## A Dropout While Measuring Is Not A Dropout While Playing

"Beim Syncen zeigt es ab und zu an, dass über 130 audio dropouts waren." `Ctrl+S` is seconds of FFT over the whole recording on a worker
thread, and on a laptop that is enough to starve the audio callback. But **the measurement does not use the microphone**, and the player is not
meant to be playing during it — so those dropouts cost nothing, while the same number during a run loses notes at random.

Counted together, a harmless number and a serious one look identical, which is the fault this project keeps paying for. `dropped_while_busy` is
counted apart and the run log says so: `dropped_buffers 130 (130 of them while measuring — those cost nothing)`.

**This is instrumentation, not a fix, and must not be written up as one.** That the sync thread is what starves the callback is the
best-founded suspect and has not been shown: it cannot be reproduced here, since this machine has no input device. The next log answers it.

## What Is In A Song, Without Opening It

The song list says how many instruments a file holds and how each is tuned. Both answers need the file unpacked — and for a GP6 container,
decompressed first — which is far too slow to do for a whole folder while the player waits for a list to appear. So `tabs/song_index.py` reads
it once and remembers.

- **Kept on disk**, keyed by the file's size and modification time. A file that has not changed is never opened again; one that HAS changed is
  read afresh rather than believed — the same rule as every other cache here.
- **Read on a thread, newest file first**, so the list is on screen from the first frame and fills itself in. A song copied in a minute ago is
  the one being looked for. While it runs the header says `reading songs… 12/240`, because rows that fill themselves in need explaining.
- **A song not yet read shows nothing, and is filtered OUT rather than in.** With the filter on, a row with no answer yet would read as an
  answer of "yes" and the count beside it would be wrong.
- **Only GUITAR tracks are counted.** A drum track's "tuning" is not a tuning, a bass has four strings and a piano none, so counting any of
  them makes the number answer a different question. A file holding no guitar says **"no guitar track"** in as many words, and one that would
  not parse says "could not be read" — three states that must never look alike, because a blank row already means "not read yet". The track
  picker INSIDE a song still falls back to offering everything, so such a file can still be opened; the list is answering a different question.
- **`ENTRY_VERSION` is bumped when what an entry MEANS changes**, not when the code does. It went to 2 here: entries written while non-guitar
  tracks were counted hold a number nobody asked for, and are re-read rather than believed.
- **The same tuning six times is said once.** Six guitar tracks in standard tuning is one answer, not six; past two distinct tunings the rest
  are counted (`+2`) rather than listed.
- **`TAB` steps through the tunings the folder actually contains** and back to all of them — built fresh on every press, so a song indexed
  since the last one can join, and never offering a tuning that would empty the list. Not a letter, because the search box takes those; and the
  same key that steps through a song's tracks once one is open, which is the same idea one level up.
- **Letters, not names.** `tuning_name` knows "Drop D", but an unnamed tuning has to fall back to the letters anyway, so the letters are the
  answer here and the name is left to the tuning HUD. They read low string first — "E A D G B E" — which is the order a player tunes in.
- **The row is laid out from the right edge inwards** and the song name is cut to what is left. A long title would otherwise run under the
  score, and the thing it collides with is the thing being compared.

## What Grew With The Length Of The Song

After the text cache the frame was fine and the app still stuttered "now and then while playing" — and worse the longer the song had been
running, which is the whole clue. Two loops started at the beginning of the song every time they ran, and both are asked once per STRIKE, so
the cost arrived in bursts exactly when the hands were busiest. Measured on 4200 notes of sixteenths:

| | at 5 s | at 60 s | at 150 s |
|---|---|---|---|
| `get_active_notes_at_time` (up to 5 per strike) | 13 µs | 144 µs | **374 µs** |
| after | 2.1 µs | 2.5 µs | **2.4 µs** |
| `_mark_missed_notes` (1 per strike) | — | — | **5.6 ms** |
| after | — | — | **0.023 ms** |

- **A note that is sounding cannot have started before the longest note in the song.** That bound turns "which notes are sounding" from a scan
  of everything so far into a slice, and it is exact rather than a guess — `_longest_ms` is computed once at construction.
- **The missed-note sweep only looks at what has gone past since the last look.** Nothing before the mark can still be PENDING: that loop is
  what resolves them, and a note only becomes PENDING again on `reset()` — which puts the mark back to zero. A song position that moves
  BACKWARDS without a reset also resets it, rather than trusting a mark that describes a different moment.
- **`Timeline.duration_ms` was a property that scanned every note**, called twice a frame. Cached at construction with the rest.
- **The MIDI seek copied every event up to the seek point.** `get_program_changes_before` did `self._events[:end]` and scanned it, to find
  the handful of instrument assignments — 0.87 ms three minutes into a full arrangement, per player, on every seek, and a held arrow key is 25
  of them a second. The program changes are picked out once at construction instead.
- **What was profiled and found healthy**, so nobody looks there twice: the audio callback takes **3 % of its 11.6 ms hop** (aubio's own
  `process` is nearly all of it); MIDI's per-frame `update` is 3 µs; the MP3's per-frame path is O(1) arithmetic — its cost is entirely in the
  seeks below. A whole frame of a dense song at 2.5 minutes, update and render together, is **3.2 ms of 16.7**.
- **The MP3's re-seek backs off when it is not working.** Each one decodes the file up to that point, so a correction repeated every 1.5 s is
  a stutter bought with nothing — and a bigger offset makes each attempt more expensive, which is what the player noticed. If the drift after
  a correction is no better than before it, the gap doubles up to `MAX_RESYNC_GAP_MS`; holding sync puts it straight back. `mp3_worst_seek_ms`
  in the run log says what a seek actually costs, because without it the stall cannot be told from the drift it was meant to cure.

## The Board The Notes Sit On

Compared side by side with the reference the player reads without thinking, the gap was not the notes — it was that ours had nowhere to sit.
Six lines in an empty band give the eye nothing to rest on, so the only way to know where you are is to READ the number, which is the thing
that is hard to read in the first place.

- **The bar lines are drawn across the board**, before the strings so the strings lie over them the way they do on a guitar. The bar, not the
  beat: every beat is a picket fence behind the notes, and the bar is the unit a player counts in anyway.
- **A bar line whispers.** It was drawn as a lit nickel-silver wire and that was too loud — the eye went to it instead of to the notes, which
  is the opposite of what a landmark is for. `BAR_LINE_COLOR` is barely above the board and slightly COOLER than it, so it reads as a line ON
  the wood rather than as an object of its own. A landmark is noticed when looked for and not otherwise.
- **And they are thinned out rather than drawn at any spacing.** A fast song puts bars a few pixels apart. Past `MIN_BAR_LINE_GAP_PX` every
  second bar is drawn, then every fourth — halving, so the lines stay on real bar boundaries, where a fixed pixel spacing would drift off the
  beat and stop meaning anything.
- **The three lowest strings are brass and visibly thicker** (`STRING_THICKNESS` 1-6, `WOUND_TINT`), each drawn as a dark core with a lighter
  highlight so it reads as round rather than as a thick line. That is the cue that tells the low half of the board apart without reading
  anything — which is the entire point of drawing a fretboard instead of six rows.
- **The hit line stands proud of the board**, top and bottom (`HIT_LINE_OVERHANG_PX`). Flush with the edge it is one more vertical among the
  fret wires; running past it, it reads as the thing the board scrolls THROUGH — and the overhang stays visible where a long note covers the
  line itself.
- **The board is an object lying on a background, and only reads as one if the two differ.** They were ten points apart, near-black on
  near-black, so the board dissolved into the screen and the notes floated. Dark warm wood on a cool grey now: the same relationship the
  reference uses (dark fretboard, bright surround) at the brightness a dark theme is chosen for.
- **The string palette was re-sampled from the reference itself**, and the check is what makes it safe: its RED sits at (248, 98, 98), within
  a few points of `feedback_miss`. A string that looks like a missed note is exactly the collision this project already fixed once, so that
  hue is not in the set and two colours of the same family stand in for it. Neighbouring lanes never share a hue, because the lane above is
  the one a note can be confused with — asserted, not eyeballed.

## A Chord Is A Shape, And Six Lanes Cannot Show One

"Schaffen wir alternativ eine ähnliche View zu dieser bei Akkorden?" — the reference app keeps two chord diagrams in the corner: the grip being
played and the one coming next. Six fret numbers spread down six lanes say which notes to play and nothing whatsoever about the shape the hand
has to make, which is why every songbook, every chord app and Yousician draw a grid.

**What the files carry was measured before anything was drawn**, across the player's own three songs:

| | Whats up | Kid Rock | Leave A Light On |
|---|---|---|---|
| moments with two strings or more | 100 of 280 | 12 of 444 | 251 of 533 |
| **of those, nameable** | **100 %** | 92 % | 96 % |
| **distinct grips in the whole song** | **3** | 7 | 13 |

- **The shape is always there.** Every note has a string and a fret, so the grid comes out of the tab itself — a reading of what is written,
  which is the line `chords.py` already walks.
- **A song's whole vocabulary is three to thirteen grips**, so it is built once per song (`changes_in`) and never in a frame. Measured on the
  board: 0.25 ms of a 16.7 ms budget.
- **Which FINGER is not available and is therefore not drawn.** Two of the three songs carry no fingering at all; the third gives a finger for
  **41 of 120 positions** and `finger="None"` for the rest. A diagram that colours the fingers on one song and greys them on the next teaches
  nothing, and colouring a guess would be the invention this project refuses everywhere else.
- **A GP file MAY carry the transcriber's own diagrams** (`DiagramCollection`, with muted and barred strings) and one of the three does, with
  15 items against the 13 shapes computed from the notes. Not read: a picture that is better on one song in three is worse than one that is the
  same everywhere.
- **The card shows the grip being PLAYED, not the nearest one.** A chord is held until the next one starts, so a card that flipped at the
  halfway point would take the shape away exactly while the hand is still on it.
- **Only the CHANGES are kept.** 241 chord moments in one song are 86 grip changes: showing the same grip again at every strum is eight bars of
  noise and buries the moment that actually needs preparing — the same rule the chord NAMES on the board already follow.
- **Silent on a song that has none.** Kid Rock writes 12 chords in 444 moments; a panel that is always there and usually empty is a panel
  nobody looks at.
- **The diagram lies the way the BOARD does**: strings across, low E at the bottom, frets left to right from the nut. A songbook prints the grid
  upright with the low string on the left, and this app draws a tab the other way everywhere else -- mixing the two orientations means rotating
  the picture in your head between one glance and the next. The name stays at the top, where a card is read from. `string_rows()` is the one
  implementation of where a string lands, and the test asserts the ORDER matches the lanes rather than any particular pixel.
- **The two cards share the top left corner with the HUD text, and the text is what moves.** Drawn over each other neither can be read: the
  player's screenshot has the song title, the track, the tuning and the sync line straight through the diagrams. `_hud_left_x()` starts the left
  column past the cards while they are up, and at 12 px when they are not, so nothing moves for a player who never turns this on.
- **Both cards are the SAME size, and bigger than the first version.** The second was smaller to say "this one is next" -- the label already says
  that, and being smaller made the grip you have to PREPARE the harder of the two to read. At 210x184 they still clear the board, which matters
  because each chord block writes its name just above itself and a card hanging into the lanes would cover it.
- **`Shift+C` is tested before the plain `C`** that raises the noise gate. An `elif` chain is read in order, so a shifted key placed after its
  unshifted twin is never reached — which is exactly how the first version of this shipped inert.

**And the blocks go UNDER the note heads, not instead of them.** The reference app draws a chord as one coloured slab and nothing else, which it
can afford because it does not report per-string feedback; this app spent a whole chapter learning to say WHICH string was wrong, and a slab
would throw that away. So the block is a tint that spans the strings of the grip with the name at its leading edge, and the heads keep their own
colours on top of it. Strictly more than six separate heads, never less.

- **The block shows the WORST verdict of its strings.** A chord with one string wrong is not a chord that went well, and the block cannot show
  six answers; the detail is on the heads.
- **Its name sits at the LEADING edge**, because that is the moment the hand has to be ready — the same reason a note's leading edge is its time.
- **One switch for both halves.** Cards and blocks are one idea, and two keys for two halves of an answer is how a panel ends up with settings
  nobody can find. **Off by default**: it is an extension to the normal view, not the view. — **Overturned by the player; see "The Marking Is
  Not The Cards".** The blocks and the names are always drawn now and `Shift+C` is the cards alone.
- **The blocks are cached surfaces**, for the same reason the note heads are: an SRCALPHA surface per block per frame cost **2.0 ms of a 16.7 ms
  budget** on a real song. Cached it is **0.94 ms** and the cache holds six entries, because a song chooses one head size and the blocks come in
  very few sizes with it.

## The Chord Name Is Not In The Tab Either

Guitar Pro has a field for it, and it is empty: **5601 beats in the player's own tab, not one chord name** — the same story as the fingering.
So `tabs/chords.py` reads it out of the notes, which is a reading of what is written rather than an invention, and that is the line it has to
stay on the right side of. A name that is wrong now and then teaches the player to distrust the line, and then it is worth nothing even when
it is right.

- **It abstains, and abstaining is the commonest answer.** A run of single notes has no chord. Two notes are a chord only when they are a
  fifth (a fourth counts — that is the same fifth inverted); calling a third "C" would be a claim about a note nobody played.
- **Three or more must match a quality EXACTLY** on pitch classes. The one exception is a seventh without its fifth, because guitarists drop
  it constantly and the shape is unambiguous. Dropping a note from a TRIAD leaves something that is not a triad, and naming it anyway is the
  guess this refuses to make.
- **Named over its bass** when the bass is not the root (`Em/B`), and where two readings fit, the one whose root is in the bass wins —
  C-E-G-A is `C6`, the same notes over A are `Am7`. Both are what a player would call it.
- **Drawn at the CHANGE, not on every beat.** A name repeated over eight bars of the same chord is eight bars of noise; the moment the hand
  has to move is the thing worth seeing. Built once per song, because this display has been bitten twice by work that looked cheap until it
  ran once a frame.

## A Note Is Not Over Because The Clock Passed It

The player reported a note going DARK for a moment and then turning green, and being distracted by it. It was not a glitch — it was the app
drawing a state it had no business showing.

`get_note_color` ended with `dimmed(base_color) if is_past else base_color`, and `is_past` was `note.timestamp_ms < playback_ms`. So a note
was dimmed the instant its written time crossed the hit line. The verdict cannot arrive that soon: the strike is still inside the hit window
(200 ms) and the late window (370 ms) beyond it, and a chord verdict trails its strike by ~380 ms by design. **The dark phase was the whole
width of the window, drawn as "already missed".**

- **The matcher decides, not the clock.** While it still has the note PENDING the note keeps its full colour; once it is resolved the feedback
  effect takes over and paints hit, close or miss. One definition inside `_draw_notes`, so the technique marks and badges follow the same rule
  rather than each deciding for itself.
- **With audio OFF the clock is still the answer**, because nothing is coming to decide it and there is nothing to wait for.
- The test asserts the PROPERTY rather than a colour: full colour at 50, 100 and 150 ms past the note, then green — with nothing dimmed in
  between.

## Nothing Here Grows With The Song, And That Is Asserted

Three loops that began at the start of the song have now been found in this codebase, each one arriving as "it stutters now and then". The
fretboard and the chord names add two more per-frame loops over per-song lists, so the property is measured rather than assumed:

| song | chord changes | bars | one frame at 60 s |
|---|---|---|---|
| 1.5 min | 200 | 52 | 8.84 ms |
| 6 min | 800 | 202 | 8.94 ms |
| **24 min** | **3200** | **802** | **8.93 ms** |

Sixteen times the song costs **1 %**, so the loops stay: a bisect for a hundred-element list would be bookkeeping to save nothing. Seeking is
0.002 ms and an eight-minute MP3 offset changes the frame not at all. `tests/test_scaling.py` holds all of it, including that
`_build_chord_names` runs **once per song and never in a frame**.

## Colour

Two palettes share the screen and must never be confusable: `STRING_COLORS` says WHICH STRING, `feedback_*` says HOW IT WENT. The plain
Rocksmith palette collided with all three feedback colours at once — green on "correct", red on "missed", yellow on "close" — so the A string
looked like a note played right. Strings are now pulled off those hues (A is teal, high E crimson, B amber) and the feedback colours are far
brighter than any string, so the two read as different KINDS of colour even where the hue is nearest. Keep that separation when adding
anything new.

## pyguitarpro Data Extraction

GP file → iterate tracks → find guitar track(s) → iterate measures → beats → notes:
```python
# Each note gives: note.value (fret), note.string (1-6), beat.start, beat.duration
# Convert to: (timestamp_ms, midi_note, string, fret, duration_ms)
```

Tempo changes: GP files can have tempo changes per measure. Track cumulative time, don't assume constant BPM.

## PyGame Rendering

- **Window:** 1280×720 default, resizable
- **Layout:** 6 horizontal lanes (one per string), notes scroll right-to-left
- **Note display:** rectangles on string lanes, width proportional to duration, fret number drawn on note
- **Scroll speed:** pixels_per_ms = lane_width / visible_window_ms. Derive from BPM.
- **Hit zone:** vertical line on left side of screen. Notes passing through it are "active" for matching.
- **Target FPS:** 60 (PyGame clock.tick)

## File Organization

Keep it flat and simple. Don't over-engineer packages:
```
pickhero/
├── __init__.py
├── __main__.py          # python -m pickhero entry point
├── main.py
├── config.py
├── dashboard.py         # the practice dashboard, written when the app closes
├── level.py             # what the input level did over a run, and the verdict
├── matcher.py           # note matching engine (hit/close/miss)
├── practice_log.py      # one line per session: minutes and notes struck
├── progress.py          # per-song progress tracking
├── runs.py              # every run of a song, one character per note
├── audio/
│   ├── __init__.py
│   ├── input.py
│   ├── detector.py
│   ├── chord_verify.py  # per-string chord checking (score-informed)
│   ├── take.py          # Shift+W: record what the detector hears, in the app
│   ├── midi_playback.py
│   ├── mp3_playback.py  # a recording as a backing track, kept in sync
│   └── note_utils.py
├── tabs/
│   ├── __init__.py
│   ├── gpx.py           # Guitar Pro 6 containers (BCFZ/BCFS) → GPIF XML
│   ├── loader.py
│   ├── timeline.py
│   └── downloader.py
└── ui/
    ├── __init__.py
    ├── app.py
    ├── calibration_menu.py  # Guitar calibration wizard
    ├── colors.py          # Theme system (dark/light)
    ├── scrolling.py
    ├── feedback.py
    ├── menu.py
    ├── settings_menu.py    # everything set once, and what it is set to
    ├── stats_view.py       # the list of runs, and two of them stacked
    ├── strip.py            # the bottom strip: where you are, how it went, spooling
    ├── device_menu.py
    └── download_menu.py
```

## Testing

- `tests/test_output_device.py` -- the output half: the devices SDL can see named on their own line, the picker (one
  screen for both kinds, and neither reading the other's setting), a named device that will not open falling back to the
  system default and SAYING so on the row, that the device's own rate is accepted (with the switch's other position, the
  format/channels asserted as never negotiable, and nothing downstream hardcoding 44100), that the mixer `App.run` plays
  through is the one this module opened -- driven through the real `run()`, with `pygame.init()` opening one by itself
  pinned as the premise -- that `describe()` claims the buffer only for a stream it opened, and that `autosync.decode` puts
  `SDL_AUDIODRIVER` back rather than silencing every later sound in the process. The ordering and the decode controls fail
  on the unfixed code
- `tests/test_cmd_key.py` -- Cmd as the modifier on a Mac, and the PROPERTY that nothing in `ui/` reads the Ctrl bit
  off an event by hand (parsed, with its own control that the check can fail); five of its twelve fail on the unfixed
  code and the seven that pass are the controls
- `tests/test_songsterr_reachability.py` -- why a search came back empty: the reason reported rather than swallowed, the
  certificate case named as itself, the fix carrying no placeholder, and that the lines really reach the screen. Nine of its
  seventeen fail on the unfixed code and the rest are controls -- including that verification is never switched off
- `tests/test_softsynth.py` -- the synth inside the app: the voices measured as spectra (the guide really is brighter, the
  drum carries no pitch, a high note does not alias at a rate where it could), the message handling driven through a fake
  mixer rather than skipped where there is no audio device, and that a mixer reopened at another rate throws the rendered
  notes away (the wiring test fails on the unfixed code; a rate that did not move is the control). Four of its rules were verified by breaking the code on purpose,
  and the fifth -- the Nyquist guard -- had to be rewritten after it passed with the guard removed
- `tests/test_macos.py` -- asking macOS instead of Tk: the three call sites never reaching tkinter (driven with a
  tkinter that raises on being touched, the way the real one aborts), the AppleScript escaping, and the non-darwin
  path unchanged; ten of its tests fail on the unfixed code and the fourteen that pass are the controls
- `tests/test_doctor.py` -- the machine check: that a raising check becomes a LINE rather than a traceback that hides the other
  eleven, and that exact digital silence is told apart from a quiet room. Three of its rules were verified by breaking the tool on
  purpose; the rest drive the real `run()`
- `tests/test_ends_gap.py` -- where the tab's music and the recording's music differ at the ENDS: the two readings of the
  player's own pair that made the length check keep the whole written clock (a matching recording refused and a 40-second cut
  missed, both asserted through the real `find`), the leading number said only where nothing was stored, and the empty-bars line
  reading the FILE rather than the played track -- which fails on the unfixed code, with a file that really ends in silence as
  the control
- `tests/test_unreadable_notes.py` — the GPIF `-1` fret (a muted string with no number), and that one note the reader cannot place no longer takes the whole track; 19 of its 23 fail on the unfixed code and the four that pass are the controls
- `tests/test_attack_stamp.py` — a strike stamped from its own attack rather than from the hop aubio's onset fired on:
  the arithmetic, the two sides of the onset hop a peak can be on, that the verification window's audio is bit-identical,
  and the abstentions. Four of its tests fail on the unfixed wiring; the chord/single difference itself is NOT held here,
  because a synthetic attack is instantaneous and fires on the same hop either way — `tools/check_stamp.py` holds it on real takes
- `tests/test_detector.py` — feed known sine waves to aubio, verify correct note detection
- `tests/test_tempo_sections.py` — the run split by the speed each stretch was played at, the strip tick, and that the completion screen says it
- `tests/test_level_report.py` — the verdict on a run's input level, the automatic gate surviving a keypress, and the clock
  ratio not counting pauses, plus the two faults a healthy 88 % run exposed: a room rule that convicted a Focusrite at
  10.2 dB separation and a quiet rule asked of the peak where the median was the question, each held against the live HUD
  as well as the report, since both had their own copy. Ten of its tests fail on the unfixed code
- `tests/test_take.py` — recording a take from inside the app: the real audio callback drives it, a stalled write loses blocks instead of blocking, the manifest is the shape the analysis tools already read, and the audio-to-song mapping is marked whenever it moves (driven through the real `update()`, including across a pause); ten of its tests fail on the unfixed code
- `tests/test_room_and_clock.py` — the room as the quietest stretch rather than the average of the count-in, and the clock ratio driven
  through the real `update()` (which is where the first fix missed it); nine of its ten fail on the unfixed code, and the tenth is the
  control. Plus the two tolerances read in BLOCKS rather than milliseconds, against a capture that hands over 100 ms at a time the way
  the player's Mac does: four of those eight fail on the unfixed rule, and two of the four that pass assert the old rule's own fault
- `tests/test_input_latency.py` — what the input stream is asked to negotiate, what it really opened with, and how much it hands over at
  once, and that the run log names the slack that DECIDED rather than the constant: the fall-back for a device that refuses it (and that a device which will not open at all still raises), the block as the floor,
  and that nothing unusable out of PortAudio reaches the tolerances derived from it
- `tests/test_chord_shape_cost.py` — that no frame derives a chord shape, that the map really holds them, and that the log names what it was drawing; seven of its eight fail on the unfixed code
- `tests/test_resampler.py` — what survives a resample and what arrives that was never played; seven of its tests fail on linear interpolation
- `tests/test_loader.py` — load a reference GP5 file, verify extracted notes match expected
- `tests/test_timeline.py` — verify timeline tick advancement, note activation windows
- `tests/test_downloader.py` — Songsterr search/download with mocked urllib responses
- `tools/check_power_chord_credit.py` — the conviction rate on dense power chords: a take scored against the tab a semitone away from the one it was played from, per block, with the isolated block as the control and both directions measured rather than one inferred. Exits non-zero if the score against its own tab drops or the gap to the wrong reading shrinks. `--right`/`--wrong` point it at any pair `tools/cut_passage.py` wrote
- `tests/test_cut_passage.py` — cutting a passage out of a real tab: that nothing moved, that a dotted value survives, that the `--offset` copy differs by exactly one semitone and by nothing else, and that the TUNING is not moved with the frets. Four of its tests fail on the first version of the tool, which moved both; its fixture builds its own Drop C source, and the class about the player's own Godsmack passage skips where that tab is not on the machine
- `tests/test_power_chord_test.py` — the power-chord test tab: its shape, one shape a bar (what makes it playable, and the premise that every repeat asks the verifier the same question), that a shape CHANGE is still attributable, and that the dense blocks really lose their window at the default tempo. `test_at_a_slow_tempo_nothing_is_dense` and `test_and_a_bar_really_does_repeat_it` are the controls, without which the density and the repeat assertions pass on any file at all
- `tests/test_strip.py` — the bottom strip: the arithmetic without a screen, and that the mouse really reaches it
- `tests/test_tab_view.py` — the engraved page: where its rows of music are (read off verovio's own system groups, not guessed
  from note heights), and that the playhead never walks backwards inside one row; six of its tests fail on the unfixed code
- `tests/test_track_twins.py` — a tuning nobody named being the one the tab is in, and the picker leaving out a track that is
  note for note an earlier one; four of its tests fail on the unfixed tuning strip, and the fixture builds its own GP5 rather than
  vendoring the player's file
- `tests/test_pause_rewind.py` — the pause rewind: the arithmetic, the verdict floor through the one place a verdict is written, and the real `toggle_play` and `update()`, plus that a second resume does not rewind again (two of those three fail on the unfixed line; the third, a strike in between, is the control). Its floor control is in the same file rather than in the old code — omitting the floor IS the old behaviour
- `tests/test_review.py` — what could not be judged, that a seek keeps the run, and the right-drag loop
- `tests/test_runs.py` — the stored runs, and the two synthetic ones, on strings and without a screen
- `tests/test_stats_view.py` — the list, picking two, and that marking a passage does not start playing
- Use `pytest`. Keep tests independent of audio hardware (mock sounddevice).

## Build & Run

```bash
pip install -r requirements.txt
python -m pickhero

# Package for distribution
pip install pyinstaller
pyinstaller pickhero.spec --noconfirm
# Or use build.bat on Windows
```

## The Strip Along The Bottom

*"Ich hätte gerne eine Anzeige am unteren Bildrand, wo ich im Song stehe. Hier könnten wir auch den %-Wert hinschreiben und aufteilen 82 %
(groß) und kleiner 90 % timing, 76 % Right Notes. Die Fortschrittsanzeige soll auch zum Spulen verwendet werden können. Sie ist wie eine
vereinfachte Miniatur des Tabs."*

One band across the bottom that is three things at once: where you are, how it went, and a way to move. `ui/strip.py` is the arithmetic and
nothing else -- no drawing, so it is tested without a screen, and because the drawing and the MOUSE need the same answers and must never
disagree about them. One implementation of "x is this millisecond" is what stops a click landing a bar away from where the marker was.

**The split was free, and that is the finding.** `MatchType.CLOSE` has meant *the right note played off the beat* since the matcher was
written, so the three numbers the player drew fall straight out of what `get_statistics()` already counts and nothing has to be measured
again:

| | |
|---|---|
| the big one | `hits / total` -- the right note, on time |
| Right Notes | `(hits + close) / total` |
| Timing | `hits / (hits + close)` -- of the right notes, how many landed |

Over what was REACHED, which is what `get_statistics` counts: a song abandoned at bar 9 reports the first nine bars. That is the honest half,
and the reason the numbers sit next to the clock, which says how far the run got. **`None` where the denominator is empty, never `0.0`** --
nothing played is not the same as everything missed, and a zero would claim it was, on the first bar of every run.

### Its height is a constant on purpose, and the reason is a loop this project has already paid for

The footer's height is MEASURED because it wraps. The strip's must not be, because the music's bottom margin is taken from it and the board's
note height from what is left -- and the footer already carries `N s ahead`, which comes out of that note height. A band sized from what the
strip DRAWS would close that circle, which is the 44.4 -> 44.5 px walk that `test_a_second_frame_lays_nothing_out` caught when bars-per-row
went into the footer.

So: what the band TAKES out of the music is a constant; where it is DRAWN is measured off the footer's top, because a band at a fixed height is
the fault this screen has been fixed for twice already, at the sync panel and at the completion overlay.

**The numbers column is a constant too, and that one was a real bug before it was a rule.** The miniature starts where the column ends, so a
column that appeared when the first verdict landed slid the whole song sideways, one bar into every run -- and would have taken a drag in
progress with it. It is asked of the AUDIO now, not of the score, and stays blank until there is something to say; the only thing that moves it
is `A`. Found by a verdict landing on the wrong pixel in a test, which is exactly what it would have looked like on screen.

**And its width was fitted by eye and was wrong.** At 168 px the miniature drew over the word "Notes". Measured at the sizes the strip actually
uses -- "100%" is 64 px of consolas 26, "100%  Right Notes" is 98 px of arial 12 -- it needs 186, and a test asserts the room rather than the
number, so a font change fails in the suite instead of on the player's screen.

### Nothing in it grows with the song

- **The miniature is built ONCE** per song, size and filter, into a surface that is then blitted. It walks every note -- which is the loop
  `_draw_tab_page` had to move out of the frame at 12.4 ms against a 16.7 ms budget. The dots are deduplicated by pixel, because a four-minute
  song puts dozens of notes on one pixel of one row. What survives the squeeze is DENSITY, which is what the miniature is for: a solo looks like
  a solo and a held chord looks like a gap, without reading anything.
- **The verdicts are painted once each, onto a layer of their own.** A note far enough behind the playhead can no longer change its mind -- the
  hit window, the late window, the chord verdict that trails its strike by ~380 ms and the rescue that arrives after the note timed out are all
  inside `SETTLE_MS` (1200 ms) -- so it is drawn and never looked at again. What is left is the last second of music, a handful of notes, redrawn
  each frame because a rescue may still turn one of them green.
- **A jump is stepped over rather than walked, and that is honest before it is cheap.** A seek puts every note back to PENDING and the sweep then
  marks everything behind the playhead missed -- `hits 0` in a run log is a seek, not a detection failure, which is the trap `seeks` is in the
  header for. Repainting from the start would fill the strip with a run nobody played, AND walk the whole song on every loop turn, which at a
  held arrow key is 25 walks a second. Past `JUMP_MS` (2 s) the watermark moves without painting.

**And the scaling test caught something that was not mine.** `test_a_song_four_times_as_long_draws_at_the_same_speed` failed at 1.90x against
its 1.6 budget, and the profile named a loop that was there already: `_last_note_end_ms()` walked every note in the song and is asked three
times a frame for the HUD's outro line -- **four million iterations over the eighty frames the test times**, dominating everything else. It was
sitting at 1.51x before this branch and the strip pushed it over. Computed once now: **1.51x -> 1.12x**, so the frame is materially better than
it was rather than merely not worse. **Fourth time this shape has been found here**, and it arrives the same way every time: "it stutters now
and then, and worse the longer the song has been running."

### The mouse had never reached this screen at all

`handle_event` returned `None` for every event that was not a key, so a pointer was dropped before anything could look at it. It is checked
before that gate now, and the strip is the only thing on the playing screen the mouse means anything to.

- **A click jumps straight away.** Waiting for the button to come up would make the one-press case feel like a dead key.
- **A drag moves the MARKER and not the song**, and the song moves once, when the button comes up. This is the property that matters and the
  test asserts it: every seek decodes the recording up to that point, and a dragged mouse fires an event a frame -- the same 25 a second that
  made a held arrow key stutter for seconds at a time. A second seek is skipped when the mouse did not really move.
- **A drag that leaves the strip goes on scrubbing**, clamped, because the mouse does not stop at an edge the hand cannot feel.
- **The preview says where it will land**, in the unit the clock is read in. A drag with nothing but a line to go on is a guess.

### What it draws

One dot per note, on its own string's row, low E at the bottom the way the board and the sheet already lie. It turns green, yellow or red as
the note is judged, so the strip is the record of the run as well as the position -- *"damit kann ich sogar super zurückschauen, wo Fehler
waren"*, one view further out. The looped stretch is shaded, because a loop silently repeating eight bars is the fret-filter trap in another
costume and the strip is the one place that can say so by showing it.

### Three corrections from living with it

- **The score is in one place now.** *"Prozentzahl rechts oben entfernen bitte."* It had been on screen twice for one build, and that was
  against his own rule -- *a line earns its place by saying something that CHANGES and that nothing else on screen says.* The top-right one
  was the duplicate: the strip carries the two numbers it is MADE of, and "82 %" on its own cannot answer "was it my fingers or my timing".
  The clock, the gate and the streak stay up there; only the percentage went.
- **The band is a fifth shorter and the rows sit together** (`STRIP_HEIGHT` 46 -> 37, `ROW_SPREAD` 0.66). *"Die Saiten naeher
  zusammenruecken, das ist bei Yousician auch so."* Spread over the whole height the six rows read as six separate lists of dots; clustered
  they read as ONE object, which is what a miniature is for -- and the margin it leaves is where the playhead and the loop shading are
  legible instead of buried among the notes. **Tighter is the ask; merged into a single ribbon is not**, so the test asserts the row pitch
  still clears `DOT_PX`: at 0.66 of 37 px the rows sit 4.1 px apart against a 3 px dot, so the six colours still say which string. The nine
  pixels come back to the music, since the band is what `_layout` and `_tab_room` take out of it.
- **It is in all three views, and that is now asserted rather than inferred.** *"Bitte in alle 3 Seiten einbauen."* It always was -- the
  strip is drawn from `_draw_hud`, which the board, the sheet and the page all call, which is the same reason the footer and the help
  overlay are not written three times. The test renders each of the three and requires ink in the band, because a view that grew a HUD of
  its own would break it silently and nothing on screen would say which one was missing it.

## What The App Could Not Actually Check

*"Kannst du Dinge, die du nicht bewerten kannst grau machen? Es ist ok, wenn du sie vorerst als gültig zählst, wie bisher auch, aber ich würde
gerne sehen, was du eigentlich nicht beurteilen konntest (zu schnell) oder nicht gehört hast (in einander klingen oder zu leise)."*

**Nothing new had to be measured, which is the finding.** Both answers were already in the matcher and being thrown away at the door:

- `_credit_proved` has separated "the written pitch was heard" from "a STRUM was heard and this string came with it" since the chapter on
  eighty percent that does not feel like eighty percent. That is the "zu schnell" case as well: a chord too close to the next one loses its
  verification window under `MIN_WINDOW_MS`, so it is credited to the strum and nothing convicts or clears the individual strings.
- The strikes that carry nothing a pitch can be read from — pitchless, or a subharmonic naming the chord in the room rather than the
  string — are already recognised at the two places that hand them to `_hold_for_rescue`. That is the "ineinander klingen" case exactly.

So `NoteMatcher.unreliable(note)` answers `"strum"`, `"unreadable"` or `None`, and the colour is **drained rather than replaced**: a note keeps
its hue and loses its conviction. A plain grey would have answered half the question and lost the other half — the verdict still counts, and
the player said so in the same sentence.

- **`unsure()` drains towards the colour's OWN luminance**, not towards a fixed grey, so a bright verdict and a dark one drain by the same
  amount instead of the dark one turning black. Tested as a property: the hue that dominates a verdict still dominates it drained, and the
  three drained verdicts are still three colours.
- **One helper, three views.** `_drained` is asked by the board, the sheet and the strip. Three readers of one question is the fault this
  project has paid for at the repeats, at the transpose and at the shifted keys.
- **A third answer the player asked for is deliberately absent, and it is worth writing down rather than quietly skipping.** "Zu leise"
  cannot be told from "not played" at the level of ONE note: both are silence where a strike should be. The evidence for it exists only for
  the RUN (`level_under_gate_percent`, `level_loudest_db`, `input_hears_the_room`), and inventing it per note would be a guess dressed as
  data. A test pins that a miss with nothing struck stays at full strength.

**And the strikes list is a second structure rather than a read of `strike_trace`.** That trace says of itself that nothing reads it back, and
that promise is worth more than the few hundred bytes saved by breaking it.

## Going Back Used To Destroy What It Went Back To Look At

*"Einen Rückblick, wie ich gespielt habe, sehe ich nun in der Progress bar. Können wir es so machen, dass ich zurückspringen kann und dann auch
in groß sehen, wie die Noten bewertet wurden? Sobald ich auf Play gehe, überschreibe ich die vorigen Werte."*

`seek()` called `matcher.reset()`. So the one action that asks "how did that passage go" was the action that deleted the answer — which is
exactly what `hits 0` in a run log taken after spooling has always meant, and this file has a chapter explaining that number rather than
fixing it.

- **A seek keeps every verdict now.** Nothing about moving the playhead is evidence about the playing.
- **`forget_from(ms)` is what spends them**, called when playing RESUMES, and only from the position. Practising four bars twice no longer
  costs the other four minutes. The price is named rather than hidden: a run that replays a passage is no longer one pass through the song,
  and its percentage is the best of several attempts at the parts repeated.
- **A loop turn forgets its own bars and nothing else.** It used to reset the whole matcher every few seconds, so looping four bars threw
  away everything played before the loop was switched on.
- **A tempo change does the same.** The speed changes what comes next, not what was already heard.

**And the board did not have the verdicts to show.** This is the half the tests missed and a rendered screenshot caught in one glance: the
board's colour came from `FeedbackRenderer`'s effects — which are ANIMATIONS, cleared on every seek — so after scrubbing back the sheet and
the strip carried the run and the board was painted in plain string colours. The record belongs to the matcher and the flash belongs to the
renderer; `get_note_color` takes the verdict as an argument now and falls back to it when its own effect has gone.

## Marking A Passage With The Mouse

*"Ich brauche auch noch eine Möglichkeit, um zu einer Passage zu springen, damit ich diese dann üben kann. Könnte ich das mit der Maus
markieren (wie loop beim spielen) und dann spielen klicken?"*

**The right button draws it.** Left-dragging the strip already spools, and a modifier wants a hand the player does not have free with a guitar
on. Two buttons, two meanings, nothing ambiguous — and the song does not move while the passage is being drawn.

- **It sets the markers, switches the loop on, and goes there — and does not start.** *"Loop setzen, hinspringen, warten."* A view that began
  playing the moment the button came up would spend the first seconds of the passage while the fretting hand was still on the mouse, and score
  them as missed. A song already running is paused, so landing always means landing with the hands free.
- **A right CLICK marks nothing.** The right button is also how a mouse gets put down.
- **The passage is shaded while it is being drawn**, in the live loop's own colour, so the thing being chosen is visible before it is chosen.

## Every Run Of A Song, Kept

*"Ich hätte gerne Vergleiche gemacht von mehreren Durchgängen des selben Songs."*

The app already knew how a run went — the matcher holds a verdict per note and the strip along the bottom draws them — and threw all of it away
the moment the song was left. `progress.py` kept the BEST a song had ever been played, one record overwritten as it improves, which by
construction cannot answer *"is this passage getting better"*: it forgets everything except the peak.

So a run is kept whole, as **one character per note of the timeline**, in `<name>.runs.json` **beside the tab** — *"Durchgänge liegen neben gp im
gleichen Ordner"* — which is the rule the sidecar, the bar map and the recording already follow, and which makes copying the songs folder carry
the history with it. `runs.py` is the arithmetic and the storage and no pygame, so the two synthetic runs below are tested on strings.

- **The case carries what nothing checked.** `h c m` are verdicts something stood behind; `H C M` are the same verdicts drained — a chord string
  credited to a strum nobody could confirm, a note whose window held a strike the detector could make nothing of — and `.` is never judged, which
  covers both "not reached" and "filtered out". It is the same distinction all three views drain the colour for, written down instead of drawn.
- **The counts come out of the string, not from beside it.** `Run.counts()` reads the characters, so the percentage in the list and the dots in
  the bar are the same arithmetic and cannot drift apart — and a synthetic run is counted by exactly the same rule as a real one.
- **A run of another TRACK is listed and not drawn.** It happened, so it belongs in the list; its verdicts describe notes that are not these
  notes, and drawing them against this song would put every dot in the wrong place. `note_count` and the track index are what say so.
- **It is written where the sitting is written** (`close_session`), so either route out of a song reaches it once, and a song opened and left
  without a note being judged writes nothing at all.
- **And it is a belonging of the tab.** `belongings()` is the one reader, so deleting a song takes its runs and renaming one carries them. The
  practice diary is a record of what the player DID and stays either way; these are per-note verdicts of a file that is about to stop existing,
  and the next song to take the name would inherit them.

### Two laptops, one history

*"Import bzw. Zusammenführen wäre sehr nett als Funktion."* The first build shipped the limit rather than the feature: an import is per FILE, so
a `.runs.json` already here kept its own and the other laptop's evenings were simply not taken. That is the right rule for everything else beside
a tab — a setting is one answer and "what this machine has wins" is what stops a sync undoing what you just adjusted — and it is the wrong rule
here, because **a history is a LIST, and two lists of different evenings have an obvious union.**

So the runs are the one belonging that MERGES. `Ctrl+I` pools them, and `tools/merge_stats.py` gets it for free, being a front end for the same
code.

- **Keyed by when it started AND what it says.** Two runs cannot share a microsecond, so the timestamp alone would do; carrying the verdicts as
  well makes the key stricter, and stricter fails the safe way. A doubled run would flatter the history; a dropped one is an evening gone, and
  this exists to stop that.
- **Sorted by TIME, not by which file was read second.** `common_errors` asks what the LAST run did, so after a merge the last run has to be the
  most recent evening. Getting this wrong would not crash anything — it would quietly report a mistake as still-being-made when the other laptop
  had already fixed it.
- **Idempotent**, because nobody remembers whether they already imported: running it twice adds nothing the second time. Same constraint as the
  sitting log, and the reason the key is a pair rather than a count.
- **Only where both sides have one.** A song this machine has never seen, or has never played, is copied whole by the ordinary file loop — the
  same answer by a cheaper route, and running both would count it twice.
- **A `.bak` is left beside it**, the way everything this import rewrites gets one.
- **The tab itself is still never replaced.** Merging the history and overwriting the song being practised are different things, and a test pins
  that the local `.gp5` comes through untouched.

### The two runs nobody played

- **Best ever** takes the best each note has ever been, over every run that fits. Not an evening that happened — it says so — but a real answer
  to *"is this song within reach at all"*: a passage red here was never once played, and a passage green here has been, on some evening, in one
  piece. At equal verdict the one that was actually HEARD wins over the one credited to a strum.
- **Most frequent errors** is *"wo ich in mehr als der Hälfte aller Durchgänge Fehler gemacht habe"*, and three rules stop it claiming what it
  cannot show:
  - **Only runs that reached the note vote on it.** A note nobody got to is not evidence either way, and counting it in the denominator would
    hide a passage at the end of a song that is wrong every single time it is reached.
  - **Only verdicts something stood behind.** *"Ja ausschließen"* — a drained verdict is the app saying it could not tell, so `H`, `C` and `M`
    abstain rather than vote, and they do not shrink the denominator either. The presumption of innocence the chord verifier runs on, one level
    up.
  - **Fixed is fixed.** A note the LAST run played right is dropped however many evenings it went wrong before.
  - **A CLOSE is not a Fehler.** It is the right note played off the beat, which is what the timing percentage answers for; counting it here
    would paint most of a run red and the word would stop meaning anything.

### The list, and two of them stacked

`Shift+D`, or the **Stats** button beside the clock — *"ein kleiner Statistics Knopf im Song (zB rechts oben)"*. A MODE of the playing screen,
not a screen of its own: the timeline, the loop, the clock and the seek are all here, and a comparison with its own would be a second answer to
where the song is. `ui/stats_view.py` owns the keyboard and the mouse while it is up, the way the track picker already does.

- **Opening it stops the clock.** The overlay covers the music, so a song left running behind it is a run being scored through a screen nobody
  can see — half a minute of red bought by reading a statistic. It also makes the one expensive frame free: opening builds a bar per row, which
  is **24.8 ms at 1400 notes and twelve runs**, and nobody sees a dropped frame in a paused song.
- **The bars are the strip's own drawing at another size.** `strip.dot` places a note here exactly as it does down there, so the miniature in the
  list and the miniature under the song are one object and cannot disagree. A drained verdict keeps its hue and loses its conviction here too.
- **`+`/`-` walk from the strip's height to the room there is**, both runs stacked — *"das Minimum ist die Progressbargröße, das Maximum die
  Größe der Standardansicht"*. Past twice the strip's height the six strings are drawn under the dots, for the reason the board draws a
  fretboard rather than a table of rows.
- **The frame is drawn round what is IN it**, in both modes. A border enclosing eight rows and six hundred pixels of nothing says the list failed
  to draw rather than that the player has played eight times.
- **Right-drag either bar to mark a passage**: loop, jump, wait. `take_passage` is one implementation, because two things now mark one — the
  strip under the song and this — and a second copy would be a second answer to what marking one means.
- **The run in progress is in the list before it is saved.** It is written when the song is LEFT, so without it the list would answer "how did
  that go" a song later than it was asked. Its line says it is not saved yet.

### Zooming in, because a whole song is a pixel a note

*"Wie kann ich beim Vergleichen nach rechts fahren? Pfeiltasten wären gut für links rechts, wenn ich etwas zoome."* He is right, and the
version before this could not be scrolled because it could not be zoomed: the whole song always filled the width. On a real song that is
**about a pixel between two notes**, which answers "where did it go wrong" and cannot answer "which note" — and "which" is what a comparison is
opened for.

**Two axes, two key pairs, because they answer different questions.** `+`/`-` is how BIG the bars are drawn, which is his own spec and is
unchanged. `UP`/`DOWN` zoom from the whole song down to a thirty-second of it, and `LEFT`/`RIGHT` move along it by a quarter of what is on
screen — a step the eye can follow across a picture that does not otherwise move.

- **It opens on the whole song, every time.** "Where" is asked before "which", and only the whole picture answers the first.
- **Zooming keeps the MIDDLE.** Zooming towards the left edge walks the thing being looked at off the screen, and the player would have to
  scroll back to it after every press.
- **A note outside the window is not placed at all**, rather than clamped to the edge. Clamping would pile every note before the view onto the
  left margin, which reads as a chord nobody played.
- **Bar lines and their numbers appear once there is room** (`BAR_TICK_PX`, `BAR_NUMBER_PX`). Without them a zoomed-in picture says a note went
  wrong and gives no way to NAME the place — and naming it is what turns "I keep getting this wrong" into a loop and a practice session.
  Thinned out below the spacing where they would be a picket fence behind the notes, which is what the board's own bar lines were thinned for.
- **The dot size is measured now, not fitted.** Two limits: vertically it must not close the gap between two string rows, horizontally it must
  not close the gap between two notes ON THE SAME ROW — the only place two dots can collide, since a row is a string. Taken at the tenth
  percentile of the gaps actually in the window, the same rule and the same reason as `_spacing_percentile` on the board. Zoomed out the
  horizontal limit binds and the dot stays small; zoomed in there is room and it grows, which is the whole point of zooming. Floored at twice
  `DOT_PX` at the overview, where a dot is allowed to touch its neighbour because what is being read there is density and colour.
- **The list rows are always the whole song.** A row is how the runs are told apart, and two rows showing different stretches would be a
  comparison nobody asked for.

**And `convert()` was 4.2 ms of a 5 ms bar.** An arrow press rebuilds two 1852x520 surfaces, and measured thirty times over: `Surface()` is
0.18 ms, `convert()` on top of it is **4.20 ms**, and asking for the display's format up front is **0.13 ms**. Same lesson as the tab page one
step earlier — the cost was never the drawing, it was the pixel format. **What that is worth per FRAME is deliberately not claimed**: the frame
after an arrow reads 12.8-13.0 ms over three runs against one earlier reading of 14.8, and nothing inside the run-to-run spread is a finding.
The operation is measured; the frame is not.

**And the percentage says what it is a percentage OF.** Two runs at 68 % are not the same evening when one covered the whole song and the other
gave up in the third bar, and side by side in a list nothing else says so — the bar shows it, but only to somebody already reading the bar. Each
line carries `judged N % of the notes` whenever that is under 98. Same rule as strikes-heard beside notes-credited, and as the practice speed
beside a take: a number is only readable next to what it is a number of.

**Measured on 1400 notes and twelve runs at 1920x1200**: the closed overlay costs nothing measurable (2.99 ms a frame, unchanged), the list
5.51 ms and the biggest comparison 5.70 ms, against a 16.7 ms budget. Every bar is built once per size and kept, and the loop over the song's
notes runs when a bar is built and never in a frame — which is the loop this codebase has now found growing with the song four times.

### N Walks The Places It Went Wrong

*"Ja bitte"* — to the offer that "Frequent errors" says a passage went badly and leaves the player to FIND it by reading pixels. On the
player's own song that row is 16 notes scattered over 12 places in four minutes, at about four pixels each in the whole-song view. The
statistic was there and the passage was not.

`N` loops the next one and waits: the same landing as a right-drag — loop set, jump, hands free, `SPACE` plays it — because `take_passage`
is one implementation and a second answer to "mark a passage" is how two of them come to mean different things.

- **Grouped by the tab's OWN bars**, not by a number of milliseconds. A bar is what a player counts in, what a loop is set in, and what
  the weakest-section report already names; it is read off the file rather than chosen here, the same reason the board's bar lines sit on
  real bar boundaries instead of at a pixel spacing. `error_nests` takes the verdict string and a bar number per note — integers and
  nothing else — so it is tested without a timeline and without a screen.
- **`NEST_BRIDGE_BARS` is reasoned, not fitted, and that is said out loud.** One clean bar between two wrong ones is part of the same
  passage to practise; two are two passages. There is nothing to fit it against — the run history starts the day it ships — so it is one
  constant to re-measure once a real history exists, and it is named rather than buried.
- **Only a MISS starts a nest.** A `CLOSE` is the right note played off the beat, which the timing percentage already answers, and a
  drained verdict (`M`) is the app saying it could not tell. Sending the player to practise a bar on either would be convicting on
  absence of evidence — the presumption of innocence this file runs on, one level up.
- **It walks the run being LOOKED at**: the row under the cursor in the list, the top one of a comparison. Including the two pretend runs,
  which is the point — "most frequent errors" is the row worth practising and it is the one that cannot say where its clusters are.
- **The overlay stays up and the comparison follows.** Closing it would make every step cost a `Shift+D`; and zoomed in, a nest three bars
  long is off screen more often than not, so the view is centred on it — the position only, never the zoom, which is the player's. In the
  whole-song view nothing moves, because the whole song is already shown.
- **The sentence is said in the overlay's own footer**, not only through `say()`: the panel covers the HUD, so the status note is behind
  it while this is up — a sentence nobody can see is the fault this project has now shipped four times. Room for it is reserved whether or
  not there is one, so pressing `N` cannot resize the panel the list is being read in.

**And it found a bug in the key it borrowed.** `take_passage` set the loop start before clearing the old end, and `_set_loop_start` swaps
the two when the new start is past an end still standing — so marking a LATER passage than the one already looped came out as a loop from
the old end to the new start, a stretch nobody chose. It was there for the right-drag too, and nobody had dragged twice.

### Clicking The Sheet Goes There

*"Klick auf Griffbrett in hybrid View, um an eine Stelle zu springen."*

The sheet is the one view where this is exact, and for the reason the view exists at all: **x owes nothing to the clock there**, so a
pixel is not a time and cannot simply be divided by a speed. `Row.ms_at` reads the click back through the very anchors the layout was
built from, which is what makes the mapping the inverse of the playhead rather than a second opinion about it — two mappings would
disagree by however much the layout squeezed a bar, which is most of a row on anything dense.

- **It snaps to the moment aimed at, not to the pixel** (`Row.moment_at`). Measured before it was changed: clicking the MIDDLE of a note
  head reads **68 to 328 ms past** that note, because a head is a hundred milliseconds wide in time and the note's own moment is its
  leading edge. So a click on a note landed just after it — the one place it is no use. The anchors are every onset the row gave room to
  plus the bar's own edges, so the nearest one is what the hand was aiming at. Nearest in X rather than in time, because the pixels are
  what the eye judged: on a squeezed bar two anchors far apart in time sit a few pixels apart.
- **It does not start or stop the song**, the same as a click on the strip — the two are one gesture at two sizes.
- **The geometry comes from the frame that was DRAWN** (`_sheet_hit`), not from working it out again in the handler: the scroll offset
  comes out of the glide, and asking it a second time would step it.
- The scrolling board is untouched. There a pixel really is a time, and nobody asked.

### Two Keys Meaning Two Things, And The Player Read It Right

*"Beim Vergleich bei + kann ich nicht mehr so weit zoomen, dass die Takte angezeigt werden."*

Measured first, and the bars were never missing: on his own song they appear from zoom step 2 (51 px apart), are numbered from step 3,
and at step 5 four and a half bars fill the width at 408 px apart. **They were on UP/DOWN.** `+`/`-` was the bar HEIGHT — his own spec,
and a key that meant something different from `+`/`-` in every other view of the app. That is the fault this file has now paid for at the
shifted shortcuts and at the scroll knob, and it is the reason a measurement that says "it works" still describes a broken feature.

- **`+`/`-` zooms now** — *"+/- innerhalb Stats Vergleich von 2 Durchgängen zoomt das Griffbrett"* — and the bar height moved to
  **UP/DOWN**, which keeps the setting he asked for. Not onto Shift: on a German keyboard `+` is unshifted and `Shift` gives `*`, so a
  shifted `+` is a key that does not exist on the machine this ships to.
- **The footer names both, with the position in each ladder**, because a knob whose ends are not named is the other half of the same
  fault.

### A Fret Number Fits In A Dot Or It Is Not Drawn

*"Können wir in der höchsten Zoom-Stufe nicht sogar alles anzeigen mit Bundnummern in Noten?"*

Two conditions, both measured rather than felt, and the dot is not made bigger to satisfy either:

- **`FRET_DIGIT_PX` is 11.** At that height a two-digit label is 12 px of type — six pixels a digit, which is the narrowest a digit can be
  and still have a stroke. Below it the number would be ink where a dot says more.
- **The label may take `LABEL_SHARE` (0.9) of the room between two notes on ONE string**, which is the same `row_gap` the dot was sized
  against. One measurement with two readers, so a number can never reach the note beside it — and `row_gap` was extracted out of
  `dot_size` for exactly that, rather than counted twice.
- **The ink is read off the colour actually PAINTED**, not off the note's string. They disagree constantly: the string colours sit at
  luminance 106-174 and the verdicts at 151-232, so a bright green wants black where its own string wanted white. `under` records what
  each layer put down, and a label is rendered once per (fret, ink) pair — two dozen frets and two inks against a couple of thousand notes.
- **Measured on the player's song**: numbers appear at zoom 4 and 5 (dot 15 and 22 px, gaps 25 and 50 px), and the bar is still built in
  1.9 ms. No new zoom steps were added — *"Nur Bundnummern, keine neuen Stufen."*

### How Many Runs For "Frequent Errors"

*"Wie viele Läufe brauche ich um häufige Fehler zu sehen?"* **Two** — and the row can stay away for much longer than that, which is the
half nothing on screen could say.

The rule needs a note wrong in more than half of the runs that REACHED it, and still wrong in the last. With two runs that means wrong in
both. What keeps it empty is the third rule: **a drained verdict abstains** (*"ja ausschließen"*), and on a strummed song most of the red
is exactly that — the run logs put it at 65-90 % across three complete runs of two real songs. So the player can miss the same bar three
evenings running and see no row at all, with nothing to say why.

- **The list says which rule kept it away**: not enough runs and how many there are, everything that kept going wrong went right last
  time, or "no note went wrong in over half of these runs — N of M could not be judged twice". The number of abstentions is the useful
  half and it was the one being left to be guessed at.
- **`_verdicts` is the rule, once.** The row and the sentence read the same generator, so the picture and the reason for the picture
  cannot disagree — the "four readers of one plan" fault, in the one place where being wrong would be invisible.
- **The room for the line is reserved whether or not there is one**, so the list does not jump the moment a second run lands.

### The Song List Takes The Mouse Wheel

*"Songübersicht: Können wir scrollen mit Mausrad erlauben?"* Three rows a notch, and it moves the **cursor** rather than a view of its
own: `_scroll_offset` is derived from the selection on every frame, so a wheel that only moved the view would be dragged straight back by
the next redraw — and everything else on that screen (ENTER, DEL, `R`, the tuner) acts on the selected song, so a list scrolled away from
its cursor answers a question nobody asked. It works with the search box open, because finding a song and browsing what the filter left
are the same job.

### The Run Worth Keeping Was The One Being Destroyed

*"Ich habe das Gefühl, dass nicht alle Durchgänge in den Statistiken gelandet sind."* He was right, and his own three files
said so without any guessing:

| | |
|---|---|
| `progress.json`, Kid Rock | 3 attempts — 46.3 %, 81.2 %, **83.9 %** over 490 notes |
| `<song>.runs.json` | **one** run, **128** of 490 notes judged |
| `practice_log.jsonl`, the same two sittings | `accuracy: null` |

Three files describing one evening, and each of them says something different. The timestamps settle it: the sitting began at
20:27:13, `progress` recorded 83.9 % at **20:32:30** — 317 s into a 311.8 s song, so at the last bar — and the run was stored at
20:35:01, after he had gone back and played the bars from 0:40 to 1:37 again.

**`forget_from` spends the verdicts from the seek onward, and the run was only ever written at the door.** So the complete pass
existed, was scored, went into `progress` — and was then overwritten by the drilling that follows finishing a song, which is the
most ordinary thing a player does. The one pass worth keeping is the easiest one in the app to destroy.

- **The run is banked where `progress` already records: at the last bar.** Leaving writes another only when the verdicts have
  CHANGED since (`_run_stored`), so finishing and walking away is one run rather than two.
- **And the diary asked a question that a seek answers wrongly.** `close_session` took its score from `_song_completed`, which is
  cleared by seeking off the end AND by pressing "loop the weakest section" on the completion screen — both of which happen
  seconds after a song is finished. `_finished_stats` is captured at the last bar instead, so an evening that scored 84 % stops
  writing `accuracy: null`.
- **`started` was the moment the run was SAVED**, not when it began: `runs.make` defaulted to `now` and the only caller ran at the
  door. On this sitting that is 20:35 for playing that started at 20:27. The screen carries the run's own start now, and banking a
  run sets the next one's — the next pass begins where the last was kept. `runs.now_iso` is the one owner of the format, because a
  file holding one local stamp beside one UTC stamp sorts by whichever digits are larger, and `common_errors` reads the LAST run
  off that sort.

The three sittings before the feature existed are genuinely gone and nothing can bring them back. Everything after this is kept.

### What A Run Log Says About Detection, And What It Cannot

*"Es wird unglaublich viel nicht erkannt oder es wird bei Powerchords nur ein Ton erkannt und alles wird grün."* Both halves are
in the log, and the first one is not what it feels like.

**On that run the app credited 84 % of what he reached** — 108 hits, 6 close, 14 missed, of 128 notes. And the 197 strikes are
**1.54 per written note**: the microphone was hearing MORE than the tab asks for, not less.

**Every single one of the 14 red notes had a strike within 300 ms.** Not one was silence. What the detector reported instead:

| the pitch that came back, against the note the tab writes there | of the 50 clean unmatched strikes |
|---|---|
| **a fourth or a fifth away** | **24** |
| nothing written within 300 ms | 11 |
| the same note, already credited to an earlier strike | 3 |
| everything else (a tone, a third, a sixth…) | 12 |

A fourth and a fifth are the interval between adjacent guitar strings and the two notes of a power chord. **Monophonic YIN is
reporting the neighbouring string** — the tab writes one voice of a chord and he sounds the whole thing. Only **2 of the 14** red
notes ever had their own pitch class heard at all, so this is not the matcher throwing a good reading away; the right pitch mostly
never arrived. That is the polyphony this file has measured twice before, on the material where it bites hardest.

**The chord half is visible too, in three numbers.** `chord_windows_judged 1`, `strings_taken_back 1`, on a run that reached two
written chords. The one chord the verifier got to judge, it convicted a string on. The other — five strings at 1:34 — was credited
green from a single strike carrying no pitch, and its verification window was killed by the strum's OWN second onset **93 ms
later**. Three onsets 93 ms apart for one strum, at `onset_threshold 0.05`.

- **So the log now counts the windows that never arrive** (`windows_dropped_short`), beside the ones that were judged. One judged
  and none dropped is a quiet song; one judged and thirty dropped is the whole answer, and until now the two were the same line.
- **What was NOT changed, and why.** The obvious move is to let a clean pitch a fourth away be held for the rescue, the way a
  subharmonic is. That is refused: *an ordinary wrong pitch stays wrong* is this file's own rule, and loosening it turns wrong
  notes green — which is the other half of what he reported in the same sentence. A rule that fixes one complaint by making the
  other worse is not a fix.
- **And nothing here licenses a threshold.** One song, two chords, no recording of what was actually played. Every chord constant
  in this file was fitted against `record_reference.py --play-along` takes, and the honest next step is one of those **on a song
  where the power chords are** — not another measurement of a log that cannot say what the hands did.

**Two things the log cleared on the way past.** `level_room_db -54.7` with the gate at `-50` by hand is not a setting mistake: the
automatic rule is `room + 6 dB` capped at `MAX_GATE_DB`, which lands on the same −50. His signal chain has a floor 15 to 30 dB
louder than the takes the gate was fitted against, and no value in the app reaches under that. And `build unknown build` — the
stamp did not survive into whatever he is running, so which version wrote this log is not knowable, which is the one question that
line exists to answer.

### The Same Run, Twice, And A Run Nobody Played

*"Diese beiden Runs schauen gleich aus."* They were the same run. Two faults sat next to each other in the banking that was built last session.

**Banking offered the run a second time.** `_write_run` has always refused to store a run identical to the last one it stored — and the stats list asked its OWN question, so the moment a run was banked at the last bar the live matcher put the very same verdicts up again, labelled "not saved yet". On his screenshot: `A 19:41 91 % T98 % R93 %` over `B 18:59 91 % T98 % R93 %`, the same bar drawn twice, one of them the banked run and the other the matcher it was read from. `unbanked_run()` is the screen's one answer now; `_write_run` and the list read it.

**And spooling to the last bar was banked as a run.** From his own files:

| | |
|---|---|
| `seeks` | **91** |
| `clock_song_s` / `song_ms` | **44.6 s** of a **208 s** song |
| `played_to_the_end` | True |
| verdicts | 135 hits, **1331 misses** |
| what `progress.json` recorded | an attempt at **9.2 %**, beside two real passes at 90 % |

He scrolled through the song; `_mark_missed_notes` marks every PENDING note behind the playhead as MISS, so the whole song went red and the completion path banked it. **Music a seek jumped over was never in front of the player.** `matcher.skip_to` carries the sweep's mark forward so those notes stay PENDING, which every reader already understands as not reached — `.` in the run history, nothing in the strip, and a score over what was actually played. A backward seek is `forget_from`'s business and is untouched.

- **The mark is carried to where the sweep's CUTOFF will be, not to the position.** Set to the position it sits ahead of the cutoff, which the sweep reads as the song having moved BACKWARDS — and it then starts again from zero and undoes the whole thing. The first version did exactly that and the test caught it.
- **Notes still inside the window at the seek target are judged normally.** They are in front of the player; only what was skipped is spared.

## What The Detector Does On A Real Metal Song

The first play-along takes of a song with power chords in it, recorded because the chapter above could only report a log and not what the hands did. Three takes of the same 60 seconds, read through the real detector against the tab reconstructed from the run log:

| take | picks heard | **right pitch** |
|---|---|---|
| played correctly, 18:46 | 100 % | **88 %** |
| **played deliberately wrong, 18:51** | 84 % | **7 %** |
| played correctly, 19:38 | 99 % | **98 %** |

**A twelve-fold separation, and it answers the complaint that started this.** *"Bei Powerchords wird nur ein Ton erkannt und alles wird grün"* is not what happens on this song: the wrong take scored **14 %** in the app and reads **7 %** at the detector. Of its verdicts, 360 are CLOSE against 82 hits — a one-fret error coming back as the neighbouring semitone, which is the app catching it rather than missing it.

**The noise gate is NOT the lever, and the run that suggested it was measuring two things.** Swept offline over all three takes at a fixed onset threshold:

| gate | correct 18:46 | wrong 18:51 | correct 19:38 |
|---|---|---|---|
| −80 … −45 dB | **88 %** right | **8 %** | **98 %** |
| −40 dB | 87 % | 1 % | 80 % |
| −30 dB | 66 % | 0 % | 0 % |

**Flat from −80 to −45 and then a cliff**, on every take — the same shape `sweep_noise_gate.py` found. So pressing `X` twice (−50 → −60 dB) changed `level_under_gate_percent` from 29 to 18 and changed what the detector reads **not at all**; the 88 % against 98 % is the two takes, not the gate. The app's scores either side (89.8 % and 91.3 %) sit inside his own run-to-run spread on correct takes. Nothing here is a finding about the gate, and saying otherwise would be the third time this file caught itself crediting whichever variable had just moved.

**And the tool that reads a run log as a tab could not read one.** `notes_from_run_log` matched the header line whole — and the log then grew `bar`, `fret`, `tech` and `chord` for the coach, so the one tool whose purpose is scoring a take of a song that is not in `songs/` had been inert since. It reads the header by NAME now. **A reader pinned to a column ORDER is a reader that stops working the next time the writer says more** — and this one failed silently, which is why nobody noticed.

### And The Stamp Made The Confusion It Was Built To End

*"Auf NB1 mache ich normal git pull und python -m pickhero — reicht das nicht?"* It does, and it was quietly reporting the wrong version while doing it.

`build.bat` writes the stamp **into the checkout** (`pickhero/_build_stamp.txt`, gitignored for exactly that reason), and `build_stamp()` preferred it wherever it was found. So any tree that had ever been built named the commit it was built at for ever after: pull, run from source, read `build` in the run log, and it says a version from days ago. **That is the "is it fixed or did it not reach the machine" question this whole feature exists to answer**, reintroduced by the feature.

- **The stamp only counts inside a built EXE.** `_frozen()` asks `sys.frozen` or `_MEIPASS` — does this process carry a stamp of its own, or is the file beside the module a leftover from a build run here.
- **A checkout asks git first and the stamp second**, because a source tree copied without its `.git` has nothing else to say and a stale answer beats "unknown build".
- **The test that pinned the bug said so in its docstring** — *"a bundle that also happens to sit in a git tree is still a bundle"* — which is true of an EXE and false of the tree it was built in. Inverted, and it fails on the old code.

## The Marker Built To Stop The Drift Drifted

*"Wie kann ich meine Beispielaufnahmen ins aktuelle Branch hochladen?"* — asked because the recorder had just told him to switch to a branch nobody was reading. Its own docstring says why that matters, having been written after it happened twice:

> A recording pushed to a branch nobody is reading is a recording that does not exist.

The fix at the time was `UPLOAD_BRANCH`, a file in the repo naming the branch, *"kept up to date by whoever is working on it"*. Nobody did. **It still named a branch from two sessions earlier**, so the hint printed a switch AWAY from the branch the recordings were wanted on — the same fault the marker exists to prevent, one level up, and worse than the checkout it replaced: the checkout was at least right this time.

- **The fallback was better than the thing it fell back from.** With no marker the tool takes the most recently committed `origin/claude/*` branch, which here is the right answer. A hand-kept file is only as fresh as somebody's memory, and it was competing with a fact the remote already holds.
- **So the marker is CHECKED rather than believed.** A work branch with newer commits than the one it names wins; the marker still decides a tie and the case where the remote lists nothing. Neither source is trusted outright, because a branch is a fact and a note about a branch is not.
- **Being overruled is said out loud** — *"UPLOAD_BRANCH still says 'X', which has older commits"*. A name nobody expected is worse than no name, and a silent correction is how the next stale marker goes unnoticed for a fortnight.
- **The rule is a pure function** (`pick_upload_branch`), so the nine cases are asserted without a git repo. What talks to git is the half that only lists refs.

## The Build File Nothing Ever Ran

`pickhero.spec` is Python, and the only machine that executes it is the one doing a Windows release. So when the ffmpeg bundling was added it went in six lines ABOVE `binaries = []`:

```python
for _ffmpeg in glob.glob(os.path.join("tools", "ffmpeg*")):
    binaries.append((_ffmpeg, "."))      # line 47
...
binaries = []                            # line 54
```

**Two faults in three lines, and the suite could not see either.** It raises `NameError` before PyInstaller reads a single module — and had it not raised, line 54 would have thrown the entry away, so ffmpeg would have been silently absent from the EXE and the downloaded audio would have landed on disk and not played. Which is this project's oldest failure mode, in the one file no test had ever opened.

- **The check is on the PROPERTY, not the line.** `tests/test_spec.py` parses the spec and requires every name it reads at module level to be bound above the line that reads it. Grepping for `binaries.append` would pass the next arrangement of the same mistake.
- **It fails on the unfixed spec** — verified, because a test that cannot fail is the thing it is meant to catch.
- **A file that only runs on the build machine is a file that is only tested there**, and "there" is a laptop belonging to somebody who is not writing the code. Everything in the tree that is Python gets read by something in the suite now.

**And the list of lazy imports in it was a hand-kept list, which is only ever as fresh as somebody's memory.** Six pickhero modules that are reached only from inside a function were missing from it — `autosync`, `build_info`, `recommendations`, `merge`, `youtube` and `chord_view` — one of them added by me a day earlier, in the same session that quoted the verovio lesson. So the rule is read off the TREE now: `tests/test_spec.py` walks every module, separates the imports that sit at module level from the ones that only ever run inside a function, and fails when one of the second kind is not named in the spec. Same shape as every other rule here that survived — the property, not the instance.

### The Workflow That Built The EXE Was Not The Build Script

*"Das habe ich nicht bestellt. Mit Github Action wird eine neue Exe generiert. Normalerweise muesste dort die neue Aufnahmefunktion
Sh+W mit dabei sein. Ich sehe keinen Grund warum ich heute noch NB1 brauche."*

He was right and I was wrong: `release.yml` builds on every push to `claude/**`, the run for the `Shift+W` commit finished green, and
the EXE was waiting as an artifact. **Sending him to a checkout was a worse answer than the one the repository already gives.**

**And checking that turned up two steps the workflow never had.** It runs `pyinstaller pickhero.spec` directly; `build.bat` does three
things first, and two of them matter:

| | build.bat | release.yml |
|---|---|---|
| write the build stamp | yes | **no** |
| fetch ffmpeg into `tools/` for the bundle | yes | **no** |
| `pip install --upgrade yt-dlp` | yes | covered by `requirements.txt` |

- **So every EXE GitHub Actions has ever produced reported `unknown build`** -- which is exactly the `build unknown build` in his run
  logs, and exactly the question the stamp exists to answer. The chapter that built it says *"is it fixed" and "did it reach the machine"
  are the same question without it*; the workflow then made them the same question again for the only builds he actually runs. In the
  same breath I asked him to verify that his log named commit `d62e49a`, which his log could not possibly do.
- **And the downloaded audio could never play.** The spec bundles `tools/ffmpeg*` and nothing in the workflow put one there, so
  `missing()` was telling the truth every time. It is `continue-on-error` because a build without ffmpeg is still a build, and the
  download screen already says in words which half is absent.
- **One writer of the stamp format now, not three.** `build.bat` wrote it with an inline `python -c` while `build_info.write_stamp` sat
  in the package tested and called by nothing -- the tested-and-unused fault this file has already written up for `system_pitch` and
  `PAPER`. `tools/stamp_build.py` is the one caller, used by the batch file and by the workflow.
- **The property is asserted, in the file that exists for this.** `tests/test_spec.py` was written because *"a file that only runs on
  the build machine is a file that is only tested there"* -- and then read the spec only. It reads the workflow too: the stamp must come
  BEFORE PyInstaller, `build.bat` must not write the stamp itself, and the two builds must agree about ffmpeg (see below). All of them
  fail on the unfixed files.
  No YAML parser: pyyaml is not in `requirements.txt`, and a test that skips itself catches nothing on the machine that matters.

**The lesson is the one the chapter above already states and I applied to one of the two files in the pair.** `pickhero.spec` and
`release.yml` are both build-machine-only code; reading one and not the other left the other free to drift, and it had drifted by two
steps. **Where a build exists in two places, a step added to one of them is a step missing from the other.**

**And one of the two steps I added was worth 37 MB and a red cross.** Fixing the drift was right; fetching ffmpeg as part of it was not.
Measured off the build artifacts, which carry their own size:

| run | commit | artifact |
|---|---|---|
| #259 | `d62e49a` | **43.4 MB** |
| **#260** | **`b7f739a`** (the fetch added) | **80.2 MB** |
| #262 | `e600a56` | 80.2 MB |

**Near half the .exe, for a feature that does not work.** YouTube's bot check killed the audio half of the download and the recording is
picked by hand -- that is its own chapter, two above this one -- so the ffmpeg that exists to transcode what YouTube serves transcodes
nothing. And when it works again, `youtube._search_folders` finds an `ffmpeg.exe` dropped BESIDE `MySician.exe` **with no rebuild at
all**, which is exactly the sentence `missing()` already prints at the player. So nothing fetches one now, in either build, and the spec
still bundles a `tools/ffmpeg*` that somebody put there on purpose. Back to 43 MB.

**The red cross beside that green run was the same step, and it is the better half of the story.** Every run from #260 on carried a
`failure` annotation -- *"Process completed with exit code 1"* -- while every step read `success`, because `continue-on-error` reports the
step as passed and leaves the annotation standing. The script exits 1 on exactly one path, the download FAILING, which cannot be what
happened: the file was plainly in the bundle. What exits 1 is the **last line of the path that SUCCEEDS**:

```python
print(f"ffmpeg: {size} MB → {TARGET}")      # U+2192, and the console is cp1252
```

**An arrow is in neither cp1252 (the runner's console) nor cp850 (a German one).** So the 88 MB landed on disk, the final print raised
`UnicodeEncodeError`, and the script exited 1 -- a bigger .exe and a build error, from one character, reported as two separate problems a
day apart. The tell that it was the arrow rather than the encoding in general is two steps later in the same job: `check_verovio.py`
printed an **em dash** and did not complain, because cp1252 has one.

- **The rule is about the tools the BUILD runs, and it is read off the build.** `tests/test_spec.py` collects the `tools/*.py` named in
  `release.yml` and `build.bat` and fails on any non-ASCII string one of them prints, so a step added later that runs a new tool comes
  under the rule by being a build step rather than by anybody remembering. `test_the_build_really_does_run_some_tools` is there because
  without it the rule passes by finding nothing.
- **The two builds are asserted to AGREE about ffmpeg rather than both to fetch it.** Whichever answer is right has to be the same in both
  files; the test fails naming the one that drifted. That is the lesson above, written so it survives the answer changing -- which it just
  did.
- **A diagnostic print cost a build step.** The project's own rule is that a feature which cannot be seen working is indistinguishable
  from one that does not work, so the prints stay; what goes is the assumption that a console can render them.

### A Folder Of Histories Looked Like An Empty Folder

*"Wenn ich im Sync\\songs nur die .mysician.json und die .runs.json ablege, geht es nicht. Da gp, mp3 und songsterr schon auf NB2 sind, sehe
ich keinen Grund, diese jedes Mal mitzukopieren."*

Both halves right. A tab is 0.4 to 3.9 MB and a recording is four to eight; the thing actually being moved is **one character per note** --
`MAX_RUNS` is 50, so a 1800-note song carries at most ~90 KB of history, and a sitting is one line of JSON. Carrying the megabytes back and
forth to move the kilobytes is the wrong shape.

**And the import could not read what he sent, for a reason that was never written down.** `import_songs` walked TABS (`find_songs`, which
globs `GP_EXTENSIONS`) and hung every belonging off the tab it found. A folder holding `<song>.runs.json` and nothing beside it therefore
held no songs, and the report said *"Nothing new"* -- the same sentence it says for a folder that really is empty. Two states, one line, and
the one that means "you did it right and I cannot see it" is the one that costs an evening.

- **A tab makes a song. So does a belonging whose tab is already HERE.** `songs_under` is keyed by STEM now, not by tab, and the second rule
  is the whole feature: the tabs are on the other computer already, which is the premise.
- **A stray file still cannot invent one.** A `.mp3` or a `.json` whose tab this machine has never seen is left alone -- nothing can say
  which song it is a belonging OF, and copying it into the songs folder would make a phantom the list has to explain.
- **`runs.path_for` answers about itself.** Given `Song.runs.json` it returns it rather than `Song.runs.runs.json`; `Path.stem` cannot see a
  two-part suffix, and the alternative was inventing a tab path that does not exist just to ask a question about a file already in hand.
- **A song is NEW when its TAB arrived.** Counting a folder of histories as "3 new songs" would be a count of something else, so the report
  says *"N files added beside songs you already have"* -- and `Report.anything` includes them, or an import that worked perfectly reports
  "Nothing new".

**`Ctrl+E` writes that folder**, mirroring `Ctrl+I` in every respect -- same chooser, same panel, same key-repeat drain -- and what it writes
is exactly what an import reads: `practice_log.jsonl`, `progress.json`, `settings.json`, and `songs/<stem>.runs.json` plus
`<stem>.mysician.json`. No tab, no recording, no bar map. The round trip is one test, because a format with two readers and no test between
them is how the sidecar and the practice log each drifted once.

**The date cutoff he asked for was measured away rather than built.** *"Idealerweise kann ich ein Datum wählen, bis zu dem es zurückgeht."*
The arithmetic says it buys nothing: the whole history over every song is **1-2 MB** against 4-8 MB for one recording, so "without MP3, gp and
songsterr" has already taken 99 % of it -- and the import is idempotent, so exporting the same evenings twice changes nothing the second time.
It would also have cost a trap: `runs.json` stamps in **UTC** and `practice_log.jsonl` in **local time**, so one chosen day compared as a
string against both loses a couple of hours at the boundary on one of them. Put to the player with the numbers, he took the version with no
filter at all.

**What is NOT built, said out loud:** `tools/merge_stats.py` gets no `--export`. It still does the sittings, the best scores and the settings
by hand and knows nothing about songs or runs, so an export from there would write a folder its own `--from` could not fully read back. Half a
front end is worse than one.

## The Anchor Was Measuring The Seek

*"Bei diesem Lauf wurde sehr wenig erkannt. Siehst du Gründe?"* The detector had almost nothing to do with it. On that run (Bad Omens, "Just
Pretend", Drop C, 1318 written notes, 56 % scored):

| | |
|---|---|
| written picks (a chord counted as one) | **484** |
| strikes the microphone produced | **559** |
| strike against the nearest written onset, in the worst section | **−6 to −23 ms** |
| `dropped_buffers` | 0, level −2.6 / −7.6 dB, room −54.9 |

More strikes than picks, on the grid. And 591 notes red.

**What lost them is how STALE each strike was when the matcher saw it** — `playback_ms − adjusted_ms`, which the log has carried per strike all
along and which nobody had ever subtracted:

| song time | staleness | strikes that matched nothing |
|---|---|---|
| 0:50–1:50 | **275–290 ms** | **0–8 %** |
| 2:20–3:20 | **452–455 ms** | **68–93 %** |

That is not a correlation. `hit_window` (150) + `late_window` (259) = **409 ms**, and past it `_mark_missed_notes` has already resolved the note:
the strike arrives to find its note marked MISS 45 ms ago. Same riff, same pitches, same detector, 95 % against 11 %.

**The offset was stable to ±10 ms WITHIN each block** — that is `_follow_recording`'s pull, which carries the anchor correctly and is innocent.
What jumped was the value each re-anchor SET: 29742 at 1:12, 46029 at 2:14, 62861 at 3:46, giving staleness of 280, 455 and **16** ms. Sixteen
is impossible — `OnsetPitchCollector` waited `COLLECT_FRAMES` (139 ms at the time at 48 kHz, 107 ms since) before it emits anything at all. **So the anchor was not measuring the
pipeline. It was measuring whatever the machine had just been busy with.**

- **`elapsed_ms()` is the ring's sample counter**, running in the capture thread in real time. **`_playback_ms` only moves when a frame advances
  it.** Pairing them anywhere but on the frame pairs "audio time NOW" with "song time as of the last frame", and everything in between is baked
  into the offset for the whole block.
- **Both signs appear, which is what named the mechanism.** `toggle_play` anchors FIRST and starts the clock LAST — deliberately, so the
  recording's seek is not charged to the song (that fix has its own chapter) — so the resume work lands as extra staleness: **+168 ms** at 2:14.
  `seek()` anchors LAST, after the recording has moved, and the next frame then charges that same work to the song clock: **−432 ms** at 3:46,
  which is how a 16 ms pipeline got printed. `_start_audio` is the third instance: it reads the counter, then builds a `NoteMatcher` over the
  whole song, then computes the offset from the reading it took before.
- **The anchor is asked for now and TAKEN on the next frame** (`_reanchor_audio_clock` arms, `_apply_audio_anchor` takes), at the one instant in
  `update()` where the clock has been advanced, wait mode has settled it, and nothing has been matched against it yet. One door for all four
  callers, so re-ordering a resume sequence later cannot reintroduce it.
- **Measured on the player's own strikes, replayed through the real matcher**: as it happened **737 of 1318 (56 %)**; with the staleness at the
  284 ms the healthy blocks showed, **1140 (86 %)**. The app's own count was 709, so the replay is faithful to within 4 %.
- **The test asserts the property, at four different costs of slow work** (0, 50, 300 and 1500 ms): a strike stamped at the ring's current
  position must read as the song position now, whatever the machine was doing. All five fail on the unfixed code.
- **The log carries every anchor now** (`audio_anchors`, `audio_anchor_at`), not just the last one. A run with 112 seeks used a different offset
  in every block and printed one number at the end; reconstructing the rest by hand out of the strike table is what this session was.

**And a correction to my own last write-up.** I told the player the decisive number was missing from the log and would have to be added. It was
not: `adjusted_ms − strike_ms` IS `audio_offset_ms`, in every row of a table that has been written since the run log existed. **A log can carry
an answer for months without anyone subtracting two of its columns** — which is the same fault as a feature that cannot be seen working, one
level up, and it cost the first half of this diagnosis.

### The Grace Period Was A Guess That Happened To Be Close

With the anchor reproducible, the other half of the 409 ms budget is worth reading rather than assuming. `_late_window_ms` was
`150.0 + max(0, -sync_offset)`, with a comment saying the base "covers the onset collector delay" — **and nothing anywhere printed either
number**, so whether it did was not a question the app could answer.

It is not a constant. It is three things that are all known:

```
(COLLECT_FRAMES + 1) x hop / rate   the collector's wait before it emits
                                    anything at all, plus the callback block
+ one frame                         queued by the capture thread, drained by update()
= 168 ms   at COLLECT_FRAMES 12, 44.1 kHz and a 512 hop, against an assumed 150
= 133 ms   at COLLECT_FRAMES 9, which is what ships
```

**It was eighteen milliseconds under at the commonest configuration, and close by luck rather than by arithmetic** — at a 48 kHz device
(which is what a USB interface gives in Windows shared mode) the same constants said 155, and `COLLECT_FRAMES` then moved to 9 and took it
to 133, from a file nobody would think to open from here. **That is the point of deriving it**: the constant moved and nothing had to be
re-fitted. Below the 150 ms floor the floor governs, so the late window is 150 either way and this number now only decides how much headroom
a strike has before its note is swept.

- **One frame at the DISPLAY's budget, not the measured interval.** A grace period that moved with the frame rate would make two runs of the
  same song incomparable, which is the one thing a diagnostic must not do.
- **The pipeline term is capped at `MAX_PIPELINE_GRACE_MS` (300) and the compensated latency is not**, because they are different kinds of
  thing. Measured on the player's take, at every late window **up to 300 the furthest a strike ever reached was exactly `timing_window`**
  (150 ms) — so under the cap the window decides PATIENCE and nothing else. At 325 a strike credited a note 183 ms away and at 500 one 322 ms
  away, through the chord-sibling rule. A compensated latency is arithmetic: it moves `adjusted_ms` earlier by exactly that much, so the note
  has to stay alive by exactly that much, and capping it would make every strike late on a machine that needs a big offset.
- **Floored at the 150 that shipped.** No device may end up with less grace than the value this was measured safe at.

**And on the run that prompted it, this changes nothing**, which is the honest half: at a 284 ms staleness the score is 1140 of 1318 at a
259 ms window and 1140 at 277. The player's own `K` calibration of −109 ms had already carried him over the line. **The window was never the
fault** — that was the anchor, and saying otherwise would be this file crediting whichever variable had just moved, for the fourth time.

**What it buys is that the next run answers the question instead of a session doing it by hand.** The log carries `strike_delay_median`,
`strike_delay_worst_tenth`, `strike_delay_budget` (with the spare, signed) and `strike_delay_over_budget_percent` — the share of strikes that
arrived to find their note already marked missed, next to the count it is a share of. On the run that started this it would have read
**`over_budget_percent 60`** on line four of the log.

**The measurement of the reach measured itself first, which is the sixth time.** `process_detected_notes` runs `_mark_missed_notes` at its
top, so the first probe attributed the sweep's results to the strike that happened to be in hand and reported a 7625 ms reach at every
setting — including the shipped one, where the real answer is a flat 150. The tell was a control that came back broken: a reach that does not
respond to the knob under test is not a reading of that knob.

## Two Tracks Played As One Part

*"Ich möchte 2 Spuren aus einem GP in eine neue kombinieren. Spur 3 ist die Hauptspur. Immer wenn sie leer ist, füll sie mit Spur 2 auf. Wo
beide Töne haben, gewinnt Spur 3."*

A lead guitar that sits out the verses is a track with holes in it, and the rhythm guitar is what fills them. The question the request leaves
open is what "gewinnt" wins, and that was measured before anything was built, on the player's own file (Bad Omens, "Just Pretend"):

| | |
|---|---|
| bars with a note on either track | 81 |
| bars the lead sits out entirely | **25** |
| bars only the lead plays | 14 |
| bars both of them play | 42 |
| **notes wanting the SAME STRING at the same millisecond** | **184** |

**That last row decides the rule.** A guitar cannot play two notes on one string, and GP5 cannot even write it down — the played-strings byte
has one bit per string, so one note is written, never read back, and every byte after it is garbage. `tools/retune.py` paid for that once with
a file that would not open at all. So note-by-note interleaving is not a stricter version of this feature, it is a broken one.

- **The bar is the unit.** A bar the primary plays is the primary's, whole; a bar it does not play at all is taken from the next track in the
  list. Nothing is ever interleaved inside a bar, so **no moment can end up with two notes on one string** — by construction, not by a check.
  On that file: 563 + 1318 notes in, 957 out, **0 collisions**.
- **The cost is named rather than hidden: in all 42 shared bars the filler's notes are dropped**, 8 of the lead's against 24 of the rhythm's in
  the chorus. That is exactly where a solo is *meant* to replace the riff — and it is also the shape a wrong merge has, and counting cannot tell
  the two apart. What can be told apart is a bar the primary barely touches, and there is **one** on this file (bar 132, one note against
  three). So the rule is right for this song and would be wrong for a tab where the lead answers the riff bar by bar; those numbers are how to
  tell, not a guarantee.
- **The press ORDER is the priority.** `M` in the track picker appends a row and `M` again takes it out, so the panel shows `1)` and `2)` and
  not a tick — a tick says which tracks and not which wins, which is the one thing about a merge that has to be readable. The panel also says
  what Enter will DO (`merge: Lead — empty bars filled from Rhythm`), because Enter here reloads the song.
- **The tuning is the one thing that must agree.** A `NoteEvent` carries its string and its fret and the picture is drawn from them, so merging
  a bass into a guitar puts fret numbers on the board that are perfectly readable and a lie about what to press. The refusal is not theoretical:
  the first end-to-end run of this picked tracks 0 and 2 of that file and track 2 is the **bass** — caught by the rule, not by me.
- **A refused merge falls back to its PRIMARY and forgets itself.** The player asked for that track plus a filler, and the track alone is most of
  what they asked for; silence would be a song that opens as a different track for a reason nobody can see. And a refusal that stayed stored
  would say the same sentence at every open for ever.
- **The backing excludes BOTH tracks**, or the filler is heard twice — once under the hands and once in the backing. One `playing` set feeds the
  backing and the guide, rather than each working it out.
- **A run of a merge is not a run of its lead track.** `merged_track_id` is negative, because a real index never is. A stored run carries its
  track and `runs.py` already refuses to DRAW a run of another track against these notes — which is exactly right here and only works if the two
  are told apart. `_track_index` stays the primary, so the picker's `*` still marks a row that exists.
- **Remembered per song** (`song_track_merges`), because it is a property of the ARRANGEMENT and not of this sitting: a lead that sits out the
  verses sits out of them tomorrow too. It is a dict named `song_something`, so `forget_song`, `rename_song`, the sidecar and `merge_stats` pick
  it up without anyone writing the name down — the fourth reader rule, which is the only reason four readers are safe.
- **`track_menu_box` cannot see the merge line.** The panel reserves the room whether or not there is a sentence, and the size is computed from
  the rows alone — asserted on the SIGNATURE, so the loop is impossible rather than merely absent today. A panel that grew under the cursor is
  the 44.4 → 44.5 px walk the footer already paid for.
- **`tabs/merge.py` is arithmetic and nothing else** — no file reading, no pygame — so the rule is tested on bare timelines, and so the app and
  any tool that wants it cannot have two ideas of what a merge is.

## A Mark That Only A Hand Can Remove

*"Brauche eine Möglichkeit, um Songs mit neu zu markieren, wie M für Favorit. Alle Songs, die ich noch nie gespielt habe, sollen ein Neu
haben. Es geht nur weg, wenn ich es von Hand entferne."*

Two halves, and they pull against each other. **Every never-played song has to be marked without anyone marking it** — a folder of fifty songs
must not have to be visited one at a time, which is the "four files" promise this project already broke once. And **the mark has to survive the
song being played**: it is not "songs I have not played", it is a list of what he still intends to learn, and only he says when one is off it.

A derived rule (`new = never played`) does the first and fails the second: the badge would vanish the moment he practised the song, which is
exactly what he said must not happen. A stored list does the second and needs the scan to decide for every song it has never seen — a scan that
invents state, and a sidecar beside every song in the folder to carry it.

- **The stored entry is an OVERRIDE and its absence is a question.** No entry means new exactly while nothing has been played; an entry means
  what it says. So the whole folder is marked on the first run with **nothing written at all**, and a hand-set value is honoured for ever.
- **What closes the gap is pinning at the door.** `_load_song` is the one route into a song and it is reached BEFORE a single attempt can be
  recorded, so a song that is new at that moment has `True` written then. Playing it afterwards changes the history and not the answer.
- **Only one direction is pinned.** "Not new" needs no entry: a song that has been played can never become unplayed, so the derivation goes on
  answering the same thing for ever — and writing it would put a file beside every song in the folder to say what was already known.
- **`Ctrl+N` and `Ctrl+Shift+N`, not a toggle and not a plain letter.** Ctrl for the reason `Ctrl+M` is: `Shift+N` is how a capital N is typed,
  and a filter box that cannot spell "Nirvana" is not a filter box. Set and unset rather than toggle, because while the box is open the note
  under it is the last thing being read, so a toggle means finding out afterwards which way it went. And the plain `N` stays the sort key — a
  shortcut that has been under the player's fingers for months is not worth taking for a mnemonic.
- **`Shift+N` shows only the new ones**, and refuses when nothing is: a filter that empties the list looks exactly like a list that has lost its
  songs. Tested before the plain `N`, because an `if` chain is read in order and a shifted key placed after its unshifted twin is never
  reached — which is how the chord view once shipped inert.
- **The badge is in the streak colour, beside the star, in the left column.** Not the accent: the star and half the header are already drawn in
  it, and a mark sharing its colour with the mark next to it says nothing the position did not. Left of the name, so the eye scans one edge and
  a long title can push neither off the screen.
- **It is a dict named `song_something`**, so `forget_song`, `rename_song`, the sidecar and `merge_stats` carry it without anyone writing the
  name down — and the mark travels to the other laptop, which is what stops that machine deciding it afresh with no history to go on.

### Two faults it uncovered, both of them older than it

- **`shift_held` could not be reached from the song list.** It was written in `scrolling.py` to close the class of fault where a key arrives
  carrying a capital letter with **no shift bit in `event.mod` at all** — and this file recorded it as "used by all eleven of them and by the
  song list", which was not true: the list's own `Shift+M` still asked `event.mod` by hand. **A helper that closes a class of fault only closes
  it where it can be reached**, so it lives in `ui/keys.py` now and both import it. `Shift+M` was fixed on the way past.
- **The song list's footer has been cut at both ends all along.** Measured: **2554 px of text on a 1920 window**, before a single entry was
  added to it — so the first shortcut and the last were simply not there. That is the fault the PLAYING screen has a chapter for, and the fix
  never reached this screen: `_wrap_on_bars` sat in `scrolling.py` where the list could not use it. It is `ui/footer.wrap_on_bars` now, one
  implementation for both, and the bottom of the song list stacks UPWARD from the footer the way the sync panel and the completion overlay were
  each fixed to do. Without it the new key would have been invisible on the very screen it lives on, which is this project's own definition of a
  feature that does not exist.

## The Easier Reading, And The Half Of It That Is Not Cheap

*"Kann man Tabs vereinfachen, ohne dass sie wirklich schlechter klingen beim mitspielen? Weißt du die Strategie von Yousician?"*

**Yousician arranges by hand and says so in the exercise name**: `basic` is a simplified version, `main` is the core without the tricky
details, `full` is what is on the recording — with a second axis for the ROLE (`basic riff`, `main melody`, `chords`, `lead`), up to six
exercises a song, and a filter for the easiest or hardest level. They are separate written arrangements, and the level does **not** move while
you play. Rocksmith is the other model: every PHRASE authored in about twenty levels, each phrase raised and lowered on its own as you play it.

**Measured on the player's own six songs before anything was built**, and the answer is that there are two axes and only one of them is cheap:

| | notes | picks | notes/pick | octave doublings | on the beat |
|---|---|---|---|---|---|
| Godsmack, "Awake" | 2561 | 883 | **2.90** | **34 %** | 35 % |
| 4 Non Blondes | 480 | 280 | 1.71 | 21 % | 39 % |
| Bon Jovi, "I'd Die For You" | 746 | 488 | 1.53 | 5 % | 50 % |
| Kid Rock | 490 | 444 | 1.10 | 5 % | 75 % |
| Thunder, "Love Walked In" | 167 | 163 | **1.02** | **1 %** | 29 % |

- **An octave doubling is a pitch class a LOWER string is already sounding at that moment**, and dropping one removes a note and **not one
  pick**. On the metal song that is 867 notes gone and 883 strums unchanged: the picking hand does what it did and the fretting hand holds a
  smaller shape. **729 of those changes are three strings becoming two** — the classic three-note power chord becoming the two-note one, which
  is the simplification every guitarist already knows.
- **The fifth is NOT that, and reading it as one was the first mistake here.** Measured together with the octaves they came to 60 % and looked
  like a free lunch; a power chord without its fifth is a single note. `chord_verify` cannot confirm either — their partials are a subset of a
  lower note's — but **"the app cannot hear it" and "the ear cannot hear it" are different claims**, and only the first is established.
- **The rhythm is untouched on purpose.** Thunder's solo is 1.02 notes a pick. There is no fat on it, and the only way to make it easier is to
  take PICKS away, which is a different arrangement rather than a reduction of this one — which is exactly what Yousician's `basic` is, and it
  is not this. **So the songs where this is nearly free are the ones that were not the problem**, and the fast solo the player actually
  struggles with gets two notes lighter. The footer says `Q: Simple —` there rather than pretending otherwise.

**Four properties, because nobody here can listen.** Nothing in `tabs/simplify.py` claims a sound; what it claims is that the result is a
SUBSET of what was written in which every moment keeps its pitch classes, keeps its bass, keeps its chord name, and the song keeps every one
of its picks. All four hold on all six songs, asserted rather than assumed — and `test_it_really_does_something_on_a_chord_song` is what stops
a rule that holds them by removing nothing.

- **The stroke nearly broke the headline, and the measurement is what caught it.** A full open chord loses its inner strings too, so strings
  6-5-3 is a sweep that has to MISS the fourth — harder than the chord it replaces. On Kid Rock that turned 0 gapped strums into **5**.
  Five moments in four hundred is small, and a headline that is false five times is what this project writes chapters about: the removals are
  taken from the OUTSIDE in now and each is kept only while what is left is one unbroken sweep. Cost: five notes. An open E major therefore
  comes down to four strings and not three.
- **Three things are never touched**, and each is a bug avoided rather than a nicety: a note carrying a technique (a bend is the music rather
  than the harmony), a note some earlier note hammers or slides INTO (the tab carries no link to it — `_legato_credit` walks to the next note
  on the string, so removing a target hands the credit to the wrong note), and a DEAD note (it sounds no pitch, so it can be neither a doubling
  nor the reason for one).
- **My own two expectations were wrong and the tests said so.** Three E's do not become two, they become **one**: the rule keeps the lowest
  instance of each pitch class and nothing else. And the fixture built to prove "one note removed" had three E's in it.
- **The backing and the guide are untouched.** They are extracted from the FILE, so the band plays the whole song while you play the reduction
  — which is the Yousician situation exactly: `basic` against the full recording.
- **`Q`, which was the only plain letter this screen had left.** Not a mode of an existing key: `E` is already Skip here, and one key meaning
  two things depending on where you are is the fault this file has paid for three times. It is remembered per song (`song_simplify`), it earns
  a footer slot **only while it is on** — an entry that would say "off" on every song ever played is the wallpaper the footer was cut down to
  remove — and `H` carries what it is worth on this song (`on — 867 of 2561 notes left out (34 %)`).
- **A run of the easier reading is not a run of the full song, and that needed no new code.** `Run.fits` already compares `note_count`, so the
  two are listed together and neither is drawn against the other's notes.

## The Filter Box Would Not Let Go

*"Brauche eine Möglichkeit, dass der Textfilter F aktiv ist und ich rausklicke und dann alle anderen Tasten funktionieren, ohne dass ich weiter
in den Filter schreibe. Rausklicken entweder per Maus oder mit Pfeiltasten fahren -> schon kann ich U für Stimmen, M für Favorit, Str+N für Neu
nutzen."*

**The two states were always separate and nothing ever put one down without the other.** `_search_text` is the filter; `_search_active` is only
"the box owns the letters". Every route out of the box cleared both — so a filtered list could not be tuned from (`U`), starred (`M`) or sorted
(`N`) without retyping the filter afterwards. The feature was three lines away the whole time and the state to hold it already existed.

- **A key that acts on the LIST lets go of the box** (`LIST_KEYS`: up, down, page up, page down, home, end), in one place rather than in six,
  because a navigation key added later would otherwise have to remember. `ENTER` is deliberately not in the set: it leaves the screen, so
  dropping the focus first would be a state nobody is ever in.
- **A click in the box takes the letters, a click anywhere else gives them back** — what every text field on every screen does, and the half
  that was asked for by name.
- **`F` RESUMES rather than clears.** Leaving to press `U` and coming back to narrow the filter further is the whole workflow; clearing would
  make the way out a one-way door.
- **`ESC` empties a filter that has been let go**, instead of reaching the quit prompt — a trap on the one screen the player arrives at with
  ESC already under their finger, and the second guard that key has needed.
- **The box says which state it is in.** The caret and the fill are the signal, and the way back is named (`bon   (F edits)`): a filter you
  cannot get back into is one you have to retype.

## The Help Page Documented A Key That Was Off The Screen

*"Mit welchem Knopf habe ich Audio resettet? Steht nicht in h."* It is `Shift+A`, it has been in `help_blocks()` all along, and both halves
of his sentence were right anyway.

**Three whole sections were drawn past the bottom edge.** `_draw_help_overlay` lays the blocks down three columns and moved to the next one
only `if col + 1 < len(columns)` -- so once the third column was full it simply carried on downwards, off the window, with nothing on the page
to say so. Measured at the default 1280x720, where the bottom edge is 690:

| window | what falls off |
|---|---|
| **1280x720** | **"What you see", "Sound and scoring", "S: lining the recording up"** -- y=581 to y=1425 |
| 1600x900 | the sync block |
| 1920x1080 and up | nothing |

`Shift+A` sits in "Sound and scoring", together with `Y`, `Shift+Y`, `D`, `Z`, `Shift+Z`, `G`, `K` and `X/C`, and the whole sync block went
with it. **A feature that cannot be seen working is indistinguishable from one that does not work** -- the same fault as the `D` that wrote a
file and said nothing, and here it cost a round trip asking about a key the page already documents.

- **A full third column starts a PAGE now**, and `H` walks them and closes after the last, the way `Shift+T` walks the three views: the page
  is chosen by LOOKING at it, so what the key has to do is keep going. The heading says `Help 1/2` and the footer names the next page rather
  than "Press H to close" on a page that is not the last.
- **The packing is pure arithmetic** (`help_page_layout`), because a block's height is its heading plus a fixed step per line and needs no
  font metrics -- so the property is asserted without a screen, at five window heights, and `test_the_default_window_really_needs_more_than_one_page`
  pins the premise. Without it the whole class would pass on a page nobody can overflow.
- **A block taller than a whole column is drawn anyway**, at the top of one. Shortening it is a decision for whoever wrote it -- the same
  answer the footer gives a single entry wider than the screen.
- **And the wording was the other half.** The line read `Shift+A: reopen the audio output`. Somebody looking for "reset" finds nothing, so it
  says `reset the audio` first and what that means second.

**What is NOT fixed, and it is the class rather than the instance.** `TestEveryKeyIsWrittenDownSomewhere` maps `pygame.K_*` to a label, so it
is keyed by KEY and not by COMBINATION: `"a": "A: audio"` covers `Shift+A` as far as the suite is concerned, and the same goes for `Shift+B`,
`Shift+C`, `Shift+D`, `Shift+R`, `Shift+S`, `Shift+T`, `Shift+U`, `Shift+Y` and `Shift+Z`. Every one of them could go undocumented without
anything turning red.


### Searching It, By Key Or By Word

*"Koennen wir in die Hilfe Schlagworte aufnehmen? Wenn ich eine Taste eingebe, kommen die Befehle dieser Taste. Wenn ich ein Wort eingebe, wie
drill, kommen die Befehle dazu."*

`/` opens a box on the help page. **The first half needs no text matching at all**: `clickable` already parses which keys each line names, so
that it can be clicked -- so a search for `N` asks that parser rather than looking for the letter n, which would hit every line with an n in
it. One reader for the buttons and the search, so the search can never offer a key the page does not itself treat as one.

- **A bare letter means every modifier.** *"Die Befehle dieser Taste"* is all of them, and N, Shift+N and Ctrl+N are three different commands
  on one key; `Shift+N` typed out means that one. `Strg` is `Ctrl`, because that is what his keyboard says.
- **`lead` is ON for the search where it is off for the DRAWING**, and the asymmetry is deliberate. The page must not underline a badge letter
  as a button -- `X` is the dead note, `P` the pull-off -- but in a search a letter at the front of a line is what the player meant, and "N
  loops the next place that run went wrong" is a command on N however it is written. A false hit costs one line he can read; a miss costs a
  command he cannot find.
- **A query that is BOTH is answered as both.** `TAB` is a key and "tab page" is a view; the same rule the song search follows for a bare
  number, where reading `2112` only as an id would make a song named after a number unfindable. Keys first.
- **German words reach an English page.** The help is written in English and the player is not, so `SYNONYMS` maps "tempo" to "practice speed"
  and "stimmung" to "tuning", matched on a prefix either way round so a plural needs no row of its own and a half-typed word already finds
  something. Umlauts are folded, since he types whichever spelling his keyboard gives him first.
- **A synonym that points at nothing is a search that silently finds nothing**, so the suite asserts that every target really appears on the
  page AND that every synonym really finds a line. That is what caught `"aufnahme" -> "recording"`: the key that switches it on says
  **recorded** backing, so the synonym missed the one line it was about. It is `record` now.
- **The box owns the letters while it is open**, guarded at the top of `handle_event` -- a text box is a text box wherever it is asked about,
  and every letter below that line is a shortcut. ESC and ENTER both shut it, and ESC while typing never leaves the song.
- **`/` is read as a CHARACTER as well as a key code**, because a slash is Shift+7 on a German keyboard -- the same three-signal lesson as
  `shift_held`.
- **It is documented on the same line as `H`.** Three added lines put a block onto a second page at 1080 and the suite said so: a page that
  paginates is not a page that may be filled without measuring, and this project has now paid for that three times.

## One Map Began Before Zero, And A Nudge Outlived Its Map

*"Warum ist der Song Californication mit dem Video bei Songsterr selbst perfekt sync? Mit Listen only ist es bei mir auch nicht Sync."*

**Songsterr plays the video their map was made for.** Their `video-points` are timestamps into one particular YouTube upload -- 55 entries for
this song, one per video -- so on their site there is nothing to measure and nothing that can be wrong. A player's own MP3 is a different file
with a different start (intro trim plus encoder padding, about 2.6 to 3.6 s here), so exactly ONE constant has to be found. That is the only
thing that can fail, and on this song it does not fail: measured through the app's own path, **48 of 51 windows at 95 ms of scatter**. The two
independent measurements agree to 1-180 ms across five minutes:

| song | listening | Songsterr | apart |
|---|---|---|---|
| 30 s | -3649 ms | -3399 ms | 250 |
| 150 s | -3063 | -3092 | 29 |
| 300 s | -1288 | -1289 | **1** |

So the alignment was never the problem. Two other things were, and neither is about Songsterr.

**One candidate map begins at -40.25 s and killed the other forty-three.** `replace_times` moves every note onto the map and `NoteEvent`
refuses a negative timestamp, so `align_to_bar_times` raised on the first such candidate before any good one had been tried -- and the source
was pinned to Songsterr, so nothing fell back to the listening either. The song had `mp3_sync_points 0` and no way to get any.

- **A uniformly shifted map IS the same map**, which is why `_from_zero` is a normalisation rather than a repair: the fit looks for one
  constant, so moving every bar by S moves that constant by -S and `start - (time + constant)` is unchanged to the millisecond. Asserted
  through the real `_fit_one` with the lags moved by whatever shift the normalisation chose, not by a number written into the test.
- **Only a map that really begins before zero is touched**, so all 38 candidates that worked before are bit-identical. That control is what
  the change rests on.

**And the hand offset outlived the map it was compensating for.** `base_offset_ms` is a nudge ON TOP of the points, and a -3000 ms dialled in
by hand while the song had no map at all was then added to every measured point -- **exactly three seconds out from the first bar to the last**,
which is why "listen only" was no better. `_set_sync_point` has spent the nudge since the day it was written and says why in as many words;
`Ctrl+S` and `Ctrl+Shift+S` never did.

| | points | rate | offset |
|---|---|---|---|
| picking a different recording | cleared | cleared | **cleared** |
| `Shift+S` | adds | -- | **spent** |
| **`Ctrl+S`** (was) | replaced | reset | **left standing** |
| **`Ctrl+Shift+S`** (was) | cleared | reset | **left standing** |

- **The measured points are absolute**, computed against the recording without reference to the nudge, so keeping it is double counting. It is
  dropped and **said out loud** (`your -3.00 s nudge was dropped -- the points measure the offset themselves`): a number dialled in to correct a
  bias in the OLD map is real work, dropping it is right because the new measurement may not carry the same bias, and a number that vanishes
  without a word is the next report.
- **`Ctrl+Shift+S` clears the offset too**, which makes "clear" mean clear and gives the one key that removes an offset nobody wants any more --
  the alternative was pressing `Ctrl+M` until it reached zero.
- **The property is asserted over every path that writes the sync**, not over the one that was reported. Same shape as `shift_held` reaching ten
  shortcuts and not the song list, and as the capability check that disagreed with the permission check on Born To Be My Baby: **a rule applied
  in one of the two places it belongs is a rule that will be found again from the other side.**

## Forty-Four Maps Of One Curve, And A Bar Line At The Video's Start

*"Obwohl songsterr bar map only, Ctrl+S: listening schnell bis 50 %, comparing bei 50 % bleibt haengen. Was wird compared und warum?"*

Nothing was hanging. **Each candidate map costs a full drift curve over the song** -- 3.5 s here, more on a laptop -- and Californication
offered **44 of them**, so `comparing` really was two and a half minutes of arithmetic. And the progress said 50 % throughout because the
arithmetic was wrong in a way only many candidates expose: `0.5 + 0.5 * (taken + 1) / n * f` restarts at a half for EVERY candidate and
reaches 51 % on the first of 44. A measurement doing exactly what it should, reading as a freeze.

**34 of those 44 are one curve shifted** -- Songsterr's own uploads of the same transcription against different videos. The fit's whole job
is to find one constant, so a map differing from another only by a constant is not a second answer to try, it is the same answer written
down again. `_distinct` keeps one of each SHAPE, first wins, so `candidates_for`'s ordering still decides.

| | candidates | after | run |
|---|---|---|---|
| Californication | 44 | **11** | 2.6 min -> **42 s** |
| Reckless | 3 | 3 | 8.6 s |

The bar says `comparing map 3 of 11` now and walks 50 % to 100 % once.

**And one bar line in the map is not a measurement.** Songsterr's bar 0 for Papa Roach's "Reckless" sits at **0.0 s** -- the video's start,
not the first bar line -- so that bar reads **1834 ms where every other bar of the song reads about 2970**. `SyncMap` clamps the segment to
`MAX_RATE` and spreads the rest over the music: the `+11.11 %` first section in the player's run log, and most of the 628 ms the picture was
pulled by.

`_without_spikes` refuses a point sitting further from the LINE BETWEEN ITS NEIGHBOURS than drift could carry it -- `MAX_DRIFT_RATE` over the
distance to each neighbour, floored at `SPIKE_FLOOR_S`. Both are bounds this module already carries; nothing is fitted here.

- **Worst first, then measured again.** One bad point drags the interpolation for the two beside it: on that song bar 1 also fails while bar 0
  is in, and passes the moment it is gone. So exactly one point goes, and it is the one that is wrong.
- **Dropping is the honest repair.** The line between the neighbours is what `simplify` already claims for a point it thinned away, and outside
  the outermost point `SyncMap` extrapolates. Nothing is invented; one reading is refused.
- **Measured: Reckless loses 1 of 71, Californication 2 of 127, and Bon Jovi -- the song that syncs well, and the control this rests on --
  loses none of 149.**

### Two Decimals Made Twenty-Eight Copies Of One Map

*"Es haengt wieder bei comparing 51% fuer 5 Minuten."*

**Nothing was hanging, and 51 % was exactly right.** `comparing map 1 of 32` at 51 % is where the bar belongs on the first of
thirty-two: the walk was fixed last session and it is doing what it says. What was wrong is the **32**.

Measured on his own two files (`Can't Stop`, 103 measures, 4444 notes):

| | |
|---|---|
| maps Songsterr offers | **56** |
| covering the tab | 56 |
| distinct to the MILLISECOND, which is what shipped | **32** |
| **of those, within 10 ms of each other** | **28** |
| drift curves, measured here | **75 s** -- and a laptop is two to four times that |

**`_distinct` rounded to the millisecond and Songsterr writes two decimals.** Its own re-uploads of one transcription land on
that 10 ms grid and differ from each other by exactly one unit of it, so each counted as a fresh answer worth a full drift curve
over the song. Every pair among those 28 is within **10 ms**; the four that genuinely differ sit up to **940 ms** apart and have
a different bar count as well.

- **`SAME_MAP_MS` is 100 ms, and the reason is what the map is FOR.** Two maps that never disagree by as much as the threshold
  where picture and sound stop reading as one event place the picture identically as far as anyone can see, so trying both is
  trying one twice. It is the WORST disagreement that decides, not the average, and a different bar count is never the same map.
- **It sits on a plateau, not on a knife edge**, which is why it is not a number fitted to this song. Swept over two real songs:

| tolerance | Can't Stop | Californication |
|---|---|---|
| to the millisecond (was) | 32 | 11 |
| 10 ms | 21 | 10 |
| **25 ms** | **5** | **8** |
| **100 ms** | **5** | **8** |
| 250 ms | 4 | 4 -- genuinely different maps start being merged |

- **The guarantee is asserted rather than reasoned.** First-wins clustering is not an equivalence relation: A and C can each sit
  within the tolerance of B and further from each other. What it does guarantee is that **everything dropped is within
  `SAME_MAP_MS` of something still being tried**, and that is the whole safety argument, so there is a test that builds a ladder
  of overlapping shapes and requires it of every one.
- **The control is the map, not the clock.** Run through the real `align_to_bar_times` on the two songs where a bar map AND a
  recording both exist, at the old rule and the new: Californication 11 candidates to 8 and Born To Be My Baby 1 to 1, with the
  **stored points identical to the tenth of a millisecond** in both. A faster answer that is a different answer would be no fix.
- **On his song: 32 maps to 5**, 75 s of arithmetic to 12 here, so 2.5-5 minutes on his laptop to 25-50 seconds.

**And the test that was meant to catch this had stopped testing it.** `TestTheProgressBarMovesThroughAllOfThem._maps` built its
candidates by scaling time by `1 + i * 0.003`, which over that fixture's 21.68 s span is **65 ms** -- under the new tolerance, so
all of them became one map and the class went green on a single candidate. It scales by 0.03 now AND asserts in the fixture that
`_distinct` really keeps them all. **A fixture that quietly stops producing its own case is worse than no test**, and the only
reason this one was caught is that it failed loudly the first time.

### Seventy Thousand Python Steps A Map

*"Ich habe bei mehreren Songs mehr als 5 min gewartet und es war immer bei 51 oder 52 % nach der Zeit."*

**That number refuted the chapter above while it was being written.** At 51-52 % the bar is inside candidate 1 or 2 of 32
(`0.5 + 0.5 * (d + f) / 32`), so five minutes buys not two of thirty-two maps. Thirty-two maps at the 2.35 s each measured
here is 75 s, and even four times slower it would have FINISHED in that time with the bar somewhere near 100. **Fewer
candidates was a real fix for a real waste and it does not explain his wait**, so it could not be the whole answer.

Counted rather than guessed, on his own "Can't Stop":

| | |
|---|---|
| windows per candidate | 41 |
| lags tried per window | **1722** (±40 s at 21.53 frames a second) |
| **Python-level iterations per candidate map** | **70 602** |
| each one | slices a 430x12 array and re-normalises it |

**`_norm` centres each pitch class over the window it is given, so the divisor changes with the lag -- and the NUMERATOR
does not need it.** `seg` is already centred, so `sum_t seg[t, p] == 0` and the window's own mean cancels out of the dot
product entirely. What is left is a cross-correlation divided by a norm, and the norm is a sum and a sum of squares, which
come off two cumulative sums of the whole recording in one pass (`_window_scales`). The sweep is then one `einsum`.

- **Measured: 2.4 s a candidate to 0.15 s -- 16x.** On his song the comparing phase goes **75 s to 0.9 s** here, and the
  two changes together take a laptop two to four times slower from **2.5-5 minutes to 2-4 seconds**.
- **The lag it picks is identical to within 0.1 ms** and the margin to 6e-5 -- float rounding, against a 25 ms
  simplification tolerance. Asserted against the old loop, which **lives on inside the test as the reference**: an
  optimisation that changes the answer is not an optimisation, and the control on the two songs with a real recording
  gives the same stored points to the tenth of a millisecond.
- **The SHAPE of the cost matters as much as its size, and it may be the half that explains five minutes.** Those 70 602
  iterations were tiny numpy calls that hold the GIL, on a worker thread beside a game loop drawing at 60 Hz; one einsum
  releases it for the whole sweep. That is reasoning and not a measurement -- the starvation cannot be reproduced on a
  machine with no display and no audio device -- so it is written down as the best-founded suspect for the gap between
  75 s of arithmetic and his five minutes, and **not** as the diagnosis.
- **It is 3.7 MB of peak allocation**, because `einsum` walks the strided view rather than copying it. Worth measuring
  before shipping: the obvious formulation of the same idea materialises 35 MB per window.

**And the test caught a regression the old loop could not have had.** A recording shorter than one 20-second window has no
valid lag, which the loop expressed by appending nothing and `sliding_window_view` expresses by RAISING -- so `Ctrl+S` on a
short recording would have died. The class asserts both empty cases beside the equivalence, which is why it was found
before it shipped rather than in a screenshot.

### And then the follow loop answered the question the player actually asked

*"Haben wir selbst Fehler in der Visualisierung?"* No, and this is the measurement rather than an assurance. `_follow_recording` simulated at
60 fps over each stored map, on his own two songs:

| | points | worst lag | snaps |
|---|---|---|---|
| Reckless, Songsterr's bar map | 39 | **206 ms** | 0 |
| **Reckless, the listening** | 17 | **0 ms** | 0 |
| Californication, Songsterr's bar map | 66 | 158 ms | 0 |
| **Californication, the listening** | 20 | **0 ms** | 0 |

**The same loop, the same song, the same recording: 0 ms on one map and 206 on the other.** So the picture follows perfectly what it is given,
and what it is given wobbles. At the time `SYNC_PULL_FRACTION` was 50 ms/s; a bar map that steps 200 ms between two bar lines 3 s apart demands
66 ms/s, so the picture never caught up -- which is *"haengt hinterher"*, and it is over `AUDIBLE_MS`. **That half is fixed: the pull is 15 %,
so 150 ms/s, and a demand of 66 is inside it** (see "The Map Was Right And The Picture Could Not Follow It"). The wobble itself is not.

**The wobble is Songsterr's own reading and cannot be filtered away**, which is the honest half. Compared against the listening on the same
song, their bar times are up to **345 ms** out around 2:10 -- systematic over several bars, not a spike, so no rule that refuses outliers can
reach it. The spike filter is correctly scoped at "no drift could do this" and stops there.

**So on both of these songs the answer is the listening**, and that is now a measured statement rather than a preference: `Alt+S` -> listen
only, `Ctrl+S`. It also puts a number against the default set two chapters up -- the bar map is instant and cannot fail, and on the player's
own songs it costs 200 ms of lag where the listening costs none.

## Two Numbers For The Same Guess, One Eight Times Too Big And One Eighteen Times Too Small

"Warum wird davor geraten? Es ist viel zu viel Arbeit das davor von Hand zu syncen." The panel read
`before the measured part (0:33-4:45) - the recording is guessed here, and it drifted 2217 ms where it was measured`,
and that number is the reason it looked like a stretch of work. It is the wrong quantity.

Reproduced exactly on his own Californication (41 of 51 windows, covered 0:23-4:55, first point 0:33, drift 2217 ms),
the four windows before the coverage read:

| window | offset read | margin | what happened to it |
|---|---|---|---|
| **0:00** | **3.385 s** | 0.025 | **refused as an outlier** |
| **0:06** | **3.443 s** | 0.067 | **refused as an outlier** |
| 0:12 | 28.66 s | 0.013 | the wrong part of the song, 25 s away |
| 0:18 | 28.66 s | 0.001 | not readable |
| 0:24 | 3.648 s | 0.083 | kept |

**The first two were readings**, at two and five times `MIN_MARGIN`. They were refused because they sit 374 and 290 ms
off the straight line fitted over 0-102 s, against a tolerance of 236 ms -- and the curve over that stretch is not
straight: it rises from 3.385 to a plateau at 3.65 and then falls. A single line through a whole section pushes its
bent ends out.

**So the size of the guess is measurable, and it is a quarter of a second.** Against those two refused readings the map
extrapolates -3658 and -3655 where they measured -3385 and -3443: **273 ms and 212 ms**. The line was claiming 2217.

- **`drift_seen_ms()` is the drift over the WHOLE measured span**, offered as the uncertainty over the 33 seconds being
  extrapolated. Eight times too big, and frightening in a way that sends the player to a workflow they do not need.
- **And the obvious replacement is wrong the other way.** The local rate at the first point is 0.043 %, which over 34 s
  predicts **15 ms** -- eighteen times too small. **The error comes from curvature the map never saw**, so no number
  computed from the stored points can bound it, and a line that prints one is guessing with a decimal point on it.
- **What is known is the distance**, and that is what a player acts on: a few seconds outside is nothing, a minute
  outside is worth a point. The line says how far out it is and which key closes it, and `_gap_text` reads it in the
  unit a transport is read in. The test asserts the PROPERTY -- that no millisecond figure appears at all -- rather
  than the wording.
- **One `Shift+S` closes it**, which is the practical answer and was buried under the number.

**A candidate fix for the filter was measured and NOT built.** Replacing the section-line residual with the
neighbour-based "no drift could do this" test that the bar map already uses (`_without_spikes`) gains Bon Jovi +2,
Born To Be My Baby +3, Thunder +3, Godsmack +1 -- and loses **Kid Rock -5** and What's Up -2, while still not rescuing
Californication's intro: the endpoint sits next to a wrong-chorus match and gets convicted instead of it, by 10 ms of
margin. A change that trades two songs for four is not a fix.

## Strumming Direction Is In The Format And In None Of The Tabs

"Ist eigentlich die Strumming Direction (Strumming Pattern) irgendwo in GPs enthalten?" Guitar Pro carries **two**
separate things, in GP3-5 and in GP6/7/8 alike:

- **Brush** -- `BeatEffect.stroke` (`BeatStroke`: direction and speed), GPIF `<Property name="Brush">`. The chord is
  spread over time, arrow up or down.
- **Pick stroke** -- `BeatEffect.pickStroke`, GPIF `<Property name="PickStroke">`. The n / V marks over the notes,
  which is what a player reads as a strumming pattern.

Counted over the player's eight tabs: **0 of 32 787 beats** carry either. `<AutoBrush/>` appears in all of them and is
a track-level playback setting, not per-beat data. `Effects.gp5` in `tests/fixtures/` has one of each, so the readers
work and the tabs are empty.

Same story as the fingering (0 of 6193) and the chord names (0 of 5601): **the field exists and transcribers do not
fill it in.** Deriving a strumming pattern from the note positions would be a guess dressed as data, which is the
invention this project refuses everywhere else.

## The Sound Card Keeps Its Own Time, And Nobody Was Watching It

"Warum wird hier in Takt 64-67 so wenig erkannt?" Not the detector. Every written pitch in bars 65-67 was heard at
**confidence 1.00**, within 400 ms of where the tab asks for it. What lost them is one column of the run log nobody had
read down:

| bar | written | right pitch found at | conf | **stale** |
|---|---|---|---|---|
| 65 | 208.0 s, MIDI 72 | -400 ms | 1.00 | **737** |
| 66 | 211.2 s, MIDI 69 | -420 ms | 1.00 | **774** |
| 66 | 212.8 s, MIDI 70 | -393 ms | 1.00 | **773** |
| 67 | 214.4 s, MIDI 70 | -43 ms | 1.00 | **860** |
| **68** | 219.2 s, MIDI 74 | +173 ms | 1.00 | **393** -> **hit** |
| 70 | 225.6 s, MIDI 70 | -100 ms | 1.00 | 436 -> hit |
| 71 | 228.8 s, MIDI 65 | -130 ms | 0.99 | 545 -> hit |

`strike_delay_budget` is 630 (`timing_window` + `late_window`). Past it `_mark_missed_notes` has already swept the note,
so the strike arrives to a note that no longer exists. Bars 60-67 sit at 718-860 and go almost entirely red; bars 68-71
sit at 393-545 and go almost entirely green. **Same playing, same detector, one number in between** -- and the number
is why pausing helped, which the player noticed before anything was measured: `_resume_audio` re-anchors.

**The lag is not constant, it WALKS.** Split by anchor block:

| block | song | stale start -> end | |
|---|---|---|---|
| 0 | 126-149 s | 435 -> 558 | +5.3 ms/s |
| **3** | **157-217 s** | **462 -> 829** | **+6.1 ms/s** |
| 4 | 219-230 s | 421 -> 574 | +14.5 ms/s |

Every block starts at ~430 -- exactly `late_window_ms`, the designed pipeline -- and leaves. Measured over block 3,
which contains no anchor and where the offset moved by **-0.8 ms** in sixty seconds:

| | |
|---|---|
| ring buffer's sample counter | **+60 070 ms** |
| song clock (`_playback_ms`) | **+60 436 ms** |
| **ratio** | **1.00610 (+0.61 %)** |

**A strike is stamped from `written / sample_rate` and the song runs on `perf_counter`, and those are two different
clocks.** The mp3 pull is innocent (the offset did not move), and `mp3_worst_drift_ms 58` with `mp3_resyncs 0` says the
OUTPUT device and `perf_counter` agree over the whole run -- so it is the input counter that is 0.61 % slow against both.

- **The app cannot make a sound card keep the wall clock, so it tracks it.** `_track_audio_clock` nudges the offset
  towards what an anchor would set, every frame. Same answer `_follow_recording` gives for the output side, and for the
  same reason.
- **`_apply_audio_anchor` stays what it is: the answer for an EVENT**, where the clocks really jumped and the strikes in
  hand belong to a moment the song has left. This is for the slow walk in between, which no event explains.
- **It creeps and never jumps.** A step is capped at `AUDIO_CLOCK_PULL_FRACTION` (10 %) of the time that really passed,
  so a queued strike cannot be displaced wholesale. 10 % is sixteen times the 0.61 % being chased, so an error that has
  accumulated is gone in a few seconds, and at 60 fps it is 1.7 ms a frame -- under the one callback block the measurement
  is quantised to. **It was argued for as "more generous than `SYNC_PULL_FRACTION`", and that comparison is dead**: the
  picture pull was later raised to 15 % and nobody came back here. The two are fitted against their own measurements and
  neither bounds the other -- which is why the stale sentence cost nothing, and why it is the comparison that goes rather
  than one of the numbers.
- **Slack first**, `AUDIO_CLOCK_SLACK_MS` (25 ms). `elapsed_ms()` advances one callback block at a time (512 samples,
  11.6 ms) while the song clock moves smoothly, so the error carries a sawtooth of about one block; chasing it would
  hand the quantisation back as jitter. Twice a block, and the real drift crosses it in four seconds.
- **Both directions.** A counter running fast places a strike in the FUTURE, which loses the note just as surely.
- **Wait mode comes right for free.** There `_playback_ms` is held while the audio clock runs on, and the tracking loop
  pulls the offset down to match -- which is what a strike arriving during the freeze should be credited at.
- **The run log carries `audio_clock_ratio` and `audio_clock_pulled_ms`**, because a correction that cannot be seen
  working is indistinguishable from one that does not work. That the loop is WIRED into the frame is asserted by driving
  the real `update()`, not the helper -- this project has shipped an unwired feature four times.

**What it is worth, on the player's own run: 29 % -> 40 %.** 126 of 393 strikes were over budget; 38 red notes had a
strike of the right pitch, in the right place, and only too late to be delivered. Concentrated in bars 54-67, which is
the stretch he asked about. That is an upper bound for this one mechanism and not a promise about the run: the other
183 misses have other causes.

**And no, it was not built in three days ago.** Nothing since `d77b029` (2026-09-19) touches `elapsed_ms()`,
`audio_offset_ms`, the frame clock or the late window -- the only change to any of it made the budget 17 ms MORE
generous. The drift is between a crystal and `perf_counter`, which no commit in this tree can reach. What the anchor
commit DID do is measure the block-to-block jumps (280/455/16 ms) and attribute all of them to the anchor; the walk
WITHIN a block was in that same data and nobody subtracted it. **The second half of a fault looks like a new fault**,
and the log said `build unknown build`, so which version produced it cannot be established either.

## The Same Interface, Two Entries, And Only One Of Them Keeps Time

"Das Problem war vor 3 Tagen noch nicht. Haben wir das eingebaut?" No. Four of the player's own run logs, read for the
one thing that decides whether a strike reaches its note -- how the delay from stamping to matching moves over a stretch
with no anchor in it:

| log | device | block | delay | drift |
|---|---|---|---|---|
| Kid Rock, 16.09 | **index 1** | 53-88 s | 194 -> 302 ms | **-0.06 ms/s** |
| Asking Alexandria, 23.09 | **index 1** | 183-247 s | 156 -> 267 ms | **+0.05 ms/s** |
| Any Given Sin, 23.09 | **index 1** | 90-206 s | 166 -> 285 ms | **+0.00 ms/s** |
| **Shinedown, 26.09** | **index 24** | 157-217 s | **355 -> 862 ms** | **+6.47 ms/s** |

Same Scarlett Solo in all four. Three entries of it hold the clock flat to within a twentieth of a millisecond per
second, over blocks of 35, 64 and 116 seconds. One drifts at **6.5 ms/s** and crosses the 630 ms budget after a minute.
The two 23.09 runs report `strike_delay_over_budget_percent 0`; the 26.09 run reports **32**.

**So it is a property of the host API, not of the code.** Nothing since 2026-09-19 touches `elapsed_ms()`,
`audio_offset_ms`, the frame clock or the late window, and a crystal is not something a commit can reach. What changed
is which entry of the interface was picked -- MME, DirectSound, WASAPI and WDM-KS are four devices as far as Windows is
concerned, and they do not behave the same.

- **The API is named now**, in the run log's `input_device` line and in the device picker. `describe_device` warned about
  exactly this case in its own docstring -- *"on a machine with the same interface listed several times over (MME,
  DirectSound, WASAPI) that is the whole question"* -- and then printed only the number. **"index 24" is not something a
  player can act on.**
- **The tracking loop stays**, and this is why it is worth having rather than a workaround: the drift is a device
  property the app cannot control, it was invisible until a number existed for it, and it costs nothing on an entry that
  keeps time (asserted -- a device at ratio 1.0 gets no correction at all). The cheaper fix is to pick the other entry,
  and the app can now say which one that was.
- **Read the delay's SLOPE, not the clock ratio.** `Δplayback / Δstrike` is polluted by the recording pull, which moves
  `_playback_ms` and `audio_offset_ms` together -- on the Asking Alexandria log it reads 0.993 while the delay is flat.
  The delay nets the pull out by construction, which is what makes it the honest measurement.

## How Much Was Played Today, Where The Day Is Spent

"Kann ich in der Songuebersicht rechts oben einen Zaehler haben, wie viele Minuten ich heute schon gespielt habe? Wie
viele Songs und wie viele Anschlaege?" Everything needed was already in `practice_log.Total` -- seconds, strikes,
sessions and the SET of songs. What was missing was `today()` and a screen that re-reads it.

- **Local days throughout**, because `now_iso` writes local time and a diary is read in the time you live in. Comparing
  a local stamp against a UTC "today" loses a couple of hours at either end of the day.
- **Re-read in `scan_files`**, which is what leaving a song calls -- and leaving a song is where the sitting was just
  written. **A number that is right in the file and stale on the screen is indistinguishable from a diary that loses
  sittings**, which this project already shipped once: the dashboard was rebuilt only on exit, so twelve sittings
  totalling 10.1 minutes read as three. Never per frame; it reads the whole log.
- **Two sittings on one song are one song.** "How many songs did I play today" is a count of songs; the sittings are
  counted separately and `Total` already carries both.
- **Silent on a day nobody has played.** A permanent "0 min - 0 songs - 0 strikes" is clutter on a screen that was cut
  down on purpose, and the first sitting makes it appear.
- **A broken diary is never why the song list fails**, and that the line really reaches the screen is asserted by
  rendering with it and without it -- a counter nothing blits is a feature that ships doing nothing.

## One Held Key Took A Folder Of Songs

*"Alle Songs mit Drop D Stimmung sind weg. Ich war in der Übersicht in diesem Filter als die App abgestürzt ist. Alles
weg MP3, GP, Map..."*

Reproduced on the real song list in one run, and it is not a crash:

```
before: 5 tabs, 15 files
after : 0 tabs, 0 files
left  : NOTHING
```

That is **one** `K_DELETE` KEYDOWN followed by the 42 repeats `set_repeat(300, 40)` produces in the next two seconds.
DEL **arms** on the first press and **deletes** on the second, so a repeat is not an undo the way it is for a toggle --
it is the confirmation, answered by the key that asked the question. Each pair takes a song and every file beside it;
the list re-reads and the next song slides under the cursor; the next pair takes that one. **With the tuning filter on
it walks the filtered list**, which is exactly the set that went.

`NEVER_REPEAT` held escape and space, added for three faults that were all toggles — *"a repeat undoes what the press
just did"*. **DELETE is the same mechanism and a different consequence, and the set was never widened to it.**

- **One press is one KEYDOWN** (`NEVER_REPEAT` now includes `K_DELETE`), guarded at the App, which is the one door
  every screen's events come through.
- **And `_delete_selected` requires the key to have been RELEASED.** Two locks on one door, because the first one is
  somewhere else: a screen is only ever as safe as whatever hands it events, and a tool, a test or a future dispatcher
  calling it directly must not be able to empty a folder with one finger. The rule is PHYSICAL rather than a timer —
  a stalled frame draining a burst of repeats cannot fake a KEYUP — which is the same reason the tempo gate waits for
  its key to come up.
- **The test presses DEL 43 times in a row and requires 15 files to still be there**, and it fails on the old code.

### And a delete is no longer final

`Path.unlink()` does **not** reach the Windows recycle bin, so DEL was the one irreversible key in the app — one row
from the arrow keys. A guard stops the fault it was written for; a copy survives the one nobody thought of, which is
the rule the import already follows when it leaves a `.bak` beside anything it rewrites.

- **A delete MOVES the files** into `~/.pickhero/deleted/<when> <song>/`, and `Ctrl+Z` puts the last one back. Ctrl
  rather than a plain letter for the reason `Ctrl+M` and `Ctrl+N` are: it produces no character, so the filter box
  cannot want it.
- **A move that fails leaves the file where it was.** That is the safe way for this to go wrong: a full disk makes DEL
  report a failure rather than destroy a song it could not keep a copy of.
- **An undo never overwrites a name that has been taken again** — that would be an undo destroying something newer
  than what it is undoing.
- **The per-song settings come back with it**, because the sidecar is one of the belongings and the scan adopts what
  the folder knows. The practice diary was never in there: *außer History*.
- **Bounded at `MAX_TRASH` (20)**, which is a few tens of megabytes and more than a mis-held key can now reach.

**Two faults my own first version had, and both are ones this file already has a name for.**

- **`TRASH_DIR = CONFIG_DIR / "deleted"` was computed at import**, so it captured the real home directory and the
  suite's `isolated_config` fixture could not redirect it — tests wrote into the player's own `~/.pickhero`. **A
  constant computed from another module's constant cannot be redirected**, which is the build stamp's fault exactly.
  It is `trash_root()` now.
- **And the trash turned up in the song list.** `Config.songs_path` falls back to the folder beside `settings.json`
  when the configured one cannot be made — and the trash lives under that same folder, so a deleted song walked
  straight back into the list. `scan_files` skips it.

## The Bottom Of The Song List Was Three Things On Fixed Offsets

*"Unten überlappt der Text im Screenshot."* The device line at `footer_top - 36`, the scoring hint at `- 20`: a 16 px
step for an 18 px font, so they were printed through each other before anything else went wrong. Then the footer was
taught to WRAP (2554 px of shortcuts on a 1920 window), and three lines of it reached up into both.

And `VISIBLE_ITEMS = 18` is a constant, so on a window short enough **the songs themselves were drawn through all of
it** — which is what the screenshot shows: "Audio: Mikrofon (Scarlett Solo USB)" printed across a song title, and
"▼ more" across the footer's own second line.

- **The block stacks upward on MEASURED heights**, each line by its own `get_height()`. The same rule the playing
  screen's footer, its sync panel and its completion overlay have each been fixed for once already.
- **The list gets the room that is left.** `_bottom_height` is asked BEFORE the list is laid out, so it can be given
  what remains instead of being drawn over it — and it is a CEILING, so a 1920x1080 window still shows all eighteen.
  Measured: 1280x720 shows 15 rows, 1352x776 shows 17, 1920x1080 shows 18, and none of them overlaps.
- **`_hint_text` is the one source**, pulled out of the drawing so the room and the drawing cannot read two different
  footers. Same seam as `_footer_block` on the playing screen, for the same reason.

## The Filter Was A Key That Walked A List Nobody Could See

*"Möchte alle Stimmungen als Mini Karte neben dem Suchfeld zum Anklicken mit der Maus. Das Blättern mit dem Kürzel nervt
mich etwas."*

TAB has cycled the tunings since the index was built, and its own docstring says why it is safe — it offers only what the
folder really contains, so it can never empty the list. What it could never say is **what the choices ARE.** With ten
tunings in the folder, reaching Drop C is three presses past three things nobody has, and every press costs a re-filter
to find out where you landed. That is the same fault as `R` walking the tunings in the song, one screen up: **a key you
press to find out where it went.**

- **Every tuning is a chip, and the chip carries its count.** `All 88  Standard 41  Drop D 20  Drop C 17 …` — which is
  the question the cycle never answered, and it is free: `SongIndex.tuning_counts` is the walk `tunings_present` was
  already doing with the counts thrown away at the end.
- **The name where there is one, the letters where there is not** (`tuning_label`). "Drop D" is read at a glance where
  "D A D G B E" has to be spelled out; three of this player's ten tunings have no name and show their letters, so the
  strip is deliberately mixed. `CLAUDE.md` says "letters, not names" for the song ROWS and that still holds — the row
  is a fact about one song and the chip is a choice among eleven, where 1264 px of chips against 1549 px of letters is
  the difference between one row and two. The rows still show the letters, and the status line still prints them beside
  the count, so the two spellings sit on screen together and teach each other.
- **Its own row under the search box, not beside it.** Beside the box is where the status line lives — the rename hint,
  `reading songs… 12/240`, the filter count — and a strip that collides with those only on some windows is worse than
  one that always works. Full width is also what buys a single row: measured on the player's own folder, eleven chips
  are **1264 px** against **1844 px at 1920** and **1524 at 1600**, but only **772 px** of room beside the box on a
  1280 window. At 1280 full-width it takes two rows and costs six song rows, which is why commonest-first matters: the
  wrap puts the tunings nobody has on the second row.
- **`ui/chips.py` is arithmetic and nothing else** — no drawing, no pygame — for the reason `strip.py` gives: the
  drawing and the MOUSE read one list of rects, and two answers to "where is this chip" is a click landing on the
  neighbour of the one under the pointer. Text widths come in as a callable, so the decision is tested without a screen
  and the drawing cannot measure differently from the layout that placed it.
- **A chip wider than the room is drawn anyway**, clamped and clipped. Shortening the text is a decision for whoever
  wrote it — the same answer the footer gives a single entry wider than the screen, and a chip silently dropped is a
  filter that cannot be reached at all.
- **The key STAYS.** Taking away a shortcut that works costs and buys nothing, and `test_the_key_and_the_chips_agree`
  walks TAB over the strip and requires the same tunings in the same order — the property `K` and its HUD line are
  held to, so the strip can never offer one the key refuses.
- **`list_top` was the constant 124** and is measured now. Third time in this file: `VISIBLE_ITEMS`, the footer, this.

**And it exposed an older bug, which is the second half of the value.** The footer grew by one entry (`TAB or a click`),
wrapped one line further on a 1280 window, and `test_at_every_window_size` went red by **4 px** — because the row count
reserved exactly 4 px for the `▼ more` line, which is a whole 18 px of type. So on a short window the arrow that says
the list continues was printed over the lines along the bottom while every song row was clear. It was there before any
of this and the test was checking the 4 px it was written against; it reserves the line's own height now, and the test
asks for the whole of it.

## A Score For The Part You Actually Played

*"Habe nur die 2. Hälfte des Songs gespielt. Kann ich dann auch für den gespielten Teil eine Bewertung haben? Es ist ok,
wenn ich keinen neuen Logs in Best mache, wenn ich nicht den ganzen Song spiele, ich brauche aber eine Bewertung von dem
was ich gespielt habe."*

His run reads **54.6 % (177/324)** and the log says why in one shape: bars 18-25 are `miss` all the way down, and the
first strike in the whole file lands at song **2:07**. He let the song run from the start and picked the guitar up in
the second half, so seventy-odd notes crossed the playhead with nobody playing -- and `get_statistics` counts everything
REACHED, which they were. Scored over the bars he played in, the same run is **69.7 % (177/254)**.

**A bar is "played" if the microphone heard a strike in it**, and every written note in such a bar counts -- the ones
that went wrong included. `pickhero/played.py` is that arithmetic and nothing else, so it is tested without a timeline
and without a screen. Two things it refuses, and both are what make the number honest:

- **NOT "a bar where something scored".** A bar played entirely wrong has no hit and no close, so scoring only the bars
  that went well would quietly drop the hardest ones and hand back a flattering number -- **the same fault as the one
  being fixed, the other way up**. The test that pins it scores a bar of nothing but misses at 0 % rather than leaving
  it out.
- **NOT a span from the first strike to the last.** One interval cannot say *"I played the intro and the solo and sat
  out the verse"*, and it would charge him for a section he deliberately skipped. Bars are what a player counts in,
  what a loop is set in, and what the weakest-section line already names.

A stray strike puts its bar in, **which is why the bars are NAMED and not only the percentage**: a range that is not
the one you played is something you can see, where a number on its own is not.

- **Bottom left while playing, beside the existing numbers rather than under them.** The band is 37 px and a third line
  of 14 px type does not fit in it. `STRIP_NUMBERS_W` went 190 → 280 and the room is reserved whether or not there is
  anything to say: **a column that appears when the first verdict lands slides the whole miniature sideways**, which
  this strip has been fixed for once already.
- **And on the completion screen**, under the accuracy, in the streak colour: `Played part: 69.7 % (177/254)` with the
  bars and how many notes went past untouched.
- **Silent where it says nothing new.** A song played end to end has `skipped == 0` and the two numbers are identical;
  a line repeating one already on screen is the wallpaper the HUD was cut down to remove.
- **`None` rather than `0.0` where nothing was played**, the rule the strip's own three numbers already follow: nothing
  played is not the same as everything missed.
- **The strikes are forgotten with the verdicts.** `forget_from` spends the verdicts from the seek onward when playing
  resumes, so `_forget_heard_from` drops the strikes at the same moment -- otherwise a replayed passage leaves its old
  bars counted as played while the notes in them are PENDING again.
- **The best score is untouched**, which he asked for in the same sentence. A run still records what it recorded; this
  is a second reading of it and never a replacement.

**And `tests/test_spec.py` caught the packaging on the way past**, which is what it was built for: `pickhero.played` is
imported inside the function that uses it, so nothing in the static graph reaches it and the EXE would have shipped
without it. Named in the spec now.

### And The Label Said The Thing The Rule Refuses

*"Die Bewertung scheint zu passen, denke ich."* It does, and one line of it did not. On his Shinedown run he played **bars 2-18 and
50-73** and sat out the 31 bars between -- and the line read `bars 2-73`, which is the whole song.

**`played.py`'s own docstring is the argument against its own label**: *"NOT a span from the first strike to the last. One interval
cannot say 'I played the intro and the solo and sat out the verse'"*. That is why the SCORE is per bar, correctly -- and `bars_text`
was `first-last` anyway, so the label said exactly the thing the rule refuses. Only the note count beside it (`the other 329 notes went
past with nothing played`) hinted otherwise, and a count is not a place.

- **`Played.bars` is the bars really scored**, and `bars_text` names the RUNS: `bars 2-18, 50-73`. `first_bar` and `last_bar` are
  properties over it, so everything that wants the ends still gets them.
- **The bars NAMED are where a note was scored, not where a strike landed.** A strike past the playhead would otherwise put a bar in
  the line holding nothing the player was ever shown.
- **`MAX_RUNS` is 4 and the rest are counted** (`bars 1, 3, 5, 7 and 3 more`). Somebody stopping and starting all evening would write a
  line wide enough to wrap, which is how the completion overlay has been pushed off the screen before.
- **`Section` keeps its span and that is right**: a practice-speed section is one contiguous stretch by construction, so its first and
  last ARE its extent. The fault was only ever in the one label that could hold a hole.

## Shift+W Records What The Detector Hears

*"Koennen wir ein das Recording in die App einbauen, damit es auf beiden NBs geht?"* -- `tools/record_reference.py --play-along` needs a
checkout, and the laptop that most needs to produce a take has nothing on it but `MySician.exe`. **Anything reachable only from a shell does
not exist on the machine that needs it most**: the fourth instance in this project, after the merge tool in `tools/`, the ffmpeg fetch and
the songs folder.

**And an in-app take is BETTER than the tool's, for a reason the tool cannot fix.** An external recorder opens its own stream, so its audio
carries its own clock and the alignment has to be SEARCHED for afterwards -- which is where every alignment fault in this file came from: the
take read as "the intro again", the 3-of-46 against a defaulted song, the manifest stating the wrong speed. `audio/take.py` records **the very
array the detector is handed**, stamped with the ring buffer's own sample counter, so `start_sample` makes a strike's timestamp an index into
the WAV. There is nothing left to fit.

- **It records the channel the capture CHOSE, not an average.** A second stream could pick the other input of the interface and nobody would
  know -- which is the fault `_resolve_input_settings` was fixed for once already. The test feeds a block with the guitar in input 2 and
  requires 0.5 back, not the 0.25 an average would give.
- **Never a write in the audio callback.** One `put_nowait` and no I/O; a worker thread drains it. A disk touched from the audio thread is
  dropped buffers, which is the one fault that loses notes at random.
- **Never a WAIT either.** The queue is bounded at `MAX_QUEUED_BLOCKS` (256, about three seconds), and a stalled write loses blocks rather
  than stalling the capture -- **counted, and written into the manifest**, because a take with a hole in it cannot be scored and has to say so
  rather than look complete. The test holds the write open and requires the feed loop to stay under a second.
- **A write that RAISES does not kill the worker.** A full disk is one counted block, not a thread that quietly stopped and a file that
  quietly stopped growing.

**Measured on this machine:** the worker costs **24 us a block** against the 86 blocks a second real time needs -- **477x headroom, 0.21 % of
one core** -- and nothing is dropped at real-time pacing. The audio callback goes from **0.26 ms to 0.45-0.7 ms of its 11.6 ms hop**, so 2 %
to 4-6 %. That is a real cost and it is reported as one; the control that matters is `dropped_buffers` in the next run log, which has read 0
on every run this week. The file is **86 kB/s** -- 21 MB for a four-minute song.

- **On a key, never automatically** (*"Nur auf Druck"*). 88 kB a second on every song is gigabytes over a week, and a take is wanted exactly
  when it is asked for. `MAX_SECONDS` (600) stops one left on by accident.
- **`Shift+W`, tested before the plain `W`**, or a shifted key placed after its unshifted twin is never reached -- which is how the chord view
  once shipped inert.
- **It says it is running**, in the streak colour under the tuning, and names the key that ends it. A recording nobody can see running is a
  recording nobody stops.
- **Leaving the song finishes it**, and so does the stream closing. A half-written WAV with no manifest beside it is not a take.
- **`~/.pickhero/recordings/<stamp> <song>/`, never beside the tab.** 21 MB next to the song would travel with every folder copy and
  `runs.belongings()` would take it along when the song is deleted -- neither of which is true of a diagnostic recording. The path is read at
  call time rather than captured at import, because **a constant computed from another module's constant cannot be redirected**, which is the
  fault the deleted-songs trash shipped with.
- **The manifest is the shape `analyze_play_along.py` already reads**, field for field. A format with two readers is a format that drifts, and
  this one has four more in `tools/check_*.py`.
- **The run log names the take** (`take <folder> <seconds>`), because a log and a WAV of the same playing are only usable together if one of
  them says so.

**`record_reference.py` keeps the 29 guided exercises.** They need the prompts, and they need the standing promise at the top of that file --
*"standalone on purpose, so it still runs when the detection stack is broken"* -- which a recorder living inside the app cannot have by
construction. This replaces `--play-along` and nothing else.

### A Take Carries A Mapping, Not A Reading Of One

*"Die Runs koennen nun auch mit NB2 aufgenommen werden"* -- and the two takes he sent found a bug in the recorder itself,
inside a day of shipping it. **`Shift+W` works**: 73.7 s and 69.8 s, `dropped_blocks 0` on both, `start_sample` written, the
tuning and the speed right. What was wrong is the one field the whole feature rests on.

The chapter above promised *"`start_sample` makes a strike's timestamp an index into the WAV. There is nothing left to fit."*
That is true only while nothing moves the mapping -- and `_reanchor_audio_clock` moves it at every seek, pause, resume, tempo
change and loop breath. **Pressing record before pressing play is the natural order, so the anchor fires AFTER the reading,
every time.** Measured on his own two takes, scored through the real path against the tab reconstructed from the run log:

| take | anchors in its run | manifest implies | app really used | manifest as written | app's own offset |
|---|---|---|---|---|---|
| 19:48 | **2**, worst move 8649 ms | -5930 ms | **-9675** | **31 %** (58/187) | **87 %** (152/175) |
| 19:50 | 1, before the take | -789 ms | -1052 | 95 % (174/184) | 90 % (164/183) |

The 3745 ms the first take is out is the second anchor's move **to the millisecond** -- so this is arithmetic, not a theory.

- **The manifest carries `song_at` now**: the app's own `audio_offset_ms`, marked whenever it MOVES, as
  `[[wav_sample, offset_ms], ...]`. `song_ms_at` is the one reader, so the five tools that read a manifest cannot each derive
  it differently.
- **The matcher's offset, not the two clocks.** `_playback_ms - ring_ms` omits `_sync_offset_song_ms()`, which is the player's
  own `K` calibration -- and that is the other 276 ms by which the SECOND take was out while looking fine. Storing what the
  app actually matched against means nothing has to be reconstructed.
- **`OFFSET_STEP_MS` is 20 ms**, a tenth of the hit window: fine enough that a mark is never why a strike misses, coarse
  enough that the recording pull and the sound-card tracking (174 and 20 ms over this run) write a handful of marks rather
  than one a frame. Bounded by `MAX_OFFSET_MARKS`.
- **An old manifest still reads as it always meant**: with no `song_at`, `offset_marks` derives the one mark
  `start_song_ms` implied. A take with no mapping at all returns `None` rather than placing every strike at bar one.
- **And the mark is taken ABOVE every early return, which is the whole of the placement.** Beside `_apply_audio_anchor`
  reads better and is unreachable through a pause and through the drill's breath -- both of which `update()` returns before,
  and a pause is followed by a resume that re-anchors. So a mark taken there is never taken across exactly the gap it exists
  to describe. **Same fault as the audio clock's baseline**, which was also first fixed inside a helper the early returns
  skip; the test for it drives the real `update()` through a pause, because a test that calls the helper cannot see a caller
  that does not call it.

### And The Rescue's Missing Windows Are Not A Threshold

The funnel on those two runs is `rescue_held 28 / 31` against `rescue_no_window 19 / 29`: two thirds of the holds are never
asked. The obvious fix was `MIN_WINDOW_MS` -- 200 ms, fitted for `verify`, which CONVICTS, where `confirms` can only
acquit. That is the same shape as `MARGIN_DB` against `CONFIRM_MARGIN_DB`, so it looked like the same fix.

**Swept on the real takes, and it buys nothing at all:**

| window floor | windows emitted | holds asked | notes credited, take 1 | take 2 |
|---|---|---|---|---|
| **200 ms** (shipped) | 127 / 127 | 11 / 4 | **152/175** | **164/183** |
| 160 ms | 160 / 147 | 14 / 4 | 152/175 | 164/183 |
| 120 ms | 176 / 172 | 14 / 7 | 152/175 | 164/183 |
| 100 ms | — | 14 / 7 | **152/175** | **164/183** |

**Forty-nine more windows arrive and not one more note is credited.** A constant that changes nothing is a constant nobody
can calibrate, the same reason `onset_min_interval_ms` lasted an hour and the 80 ms hit window was thrown away.

**And the reason is structural rather than a threshold, which is why no floor reaches it.** The gap to the next strike, for
the holds that get a window and the holds that lose one:

| | holds answered | holds lost |
|---|---|---|
| take 1 | 11, median gap **348 ms** | 21, median gap **70 ms** |
| take 2 | 4, median gap **406 ms** | 30, median gap **75 ms**, max **174** |

`SKIP_MS` (40) and `NEXT_STRIKE_GUARD_MS` (15) already eat 55 ms of any gap, so even a 120 ms floor needs 175 ms -- and
**every one of take 2's thirty lost holds is under that, with the largest at 174 ms.** A 70 ms gap is not a pick rate: this
file already measured *"a hard floor of 64 ms in the gap distribution, which is a re-trigger and not a pick"*. So most of
those holds are the detector's own second onset on one pick, and crediting them would be crediting a strike nobody played.
**The evidence does not arrive late, it does not exist.**

**What the takes DO say about detection, and it is the useful half.** Read at the offset the app really used, the detector
and matcher credit **87 %** and **90 %** of the notes he reached, where the app itself scored **78 %** both times. One
constant offset beats the app's moving one by about fifteen notes a take -- which is `audio_offset_ms` walking 122 ms over
the run (`-9662` to `-9784`), not detection. That is the gap worth the next session, and it is a clock, not a threshold.

## The Needle Was Steady And The Bottom String Was Missing

*"Das Stimmgerät ist sehr zappelig. Können wir es träger machen? Andere Stimmgeräte sind viel ruhiger."* The complaint is
real, the diagnosis in it is not, and measuring the proposed fix first is what caught that. Run the six open-string
reference takes through the real detector with the needle sampled once a frame the way the screen samples it:

| rule | frame-to-frame movement, median | 90th percentile |
|---|---|---|
| raw, no smoothing at all | 0.14 ¢ | 0.37 ¢ |
| **EMA 0.25 (what ships)** | **0.08 ¢** | **0.22 ¢ — 1.7 px on a 760 px needle** |
| EMA 0.05 | 0.07 | 0.15 |
| median of 15 + EMA | 0.07 | 0.18 |

**A slower needle would have been a fix for nothing.** The value barely moves. What the player is watching is the reading
APPEARING AND VANISHING, and there are two reasons for that.

**The bottom string of every tuning could not be tuned at all.** On a hot, clean take of the open low E (−11.5 dB peak)
yinfast returns **a third of the pitch on 301 of 301 confident readings** — 27.3 Hz against 82.4. `nearest_string` rightly
refuses it, so the needle never moved; and pressing `6` did not help either, because 27.3 against 82.4 is 1902 cents and
`LOCKED_CENTS` is 900. Swept across every algorithm aubio offers and every window from 4096 to 16384: `yin`, `yinfast`
and `yinfft` read it at **0–1 %** at any level. Only `fcomb` reads it (73 %), and `fcomb` sits 2–5 cents off `yinfast` on
the five strings both can read — which a tuner whose band is ±5 cents cannot spend.

- **So the reading is folded back up, and the fold is exact.** If the detector found the period of three cycles then
  `1200·log2(3f/target)` is the fundamental's cents to the last decimal: nothing is estimated and no bias is introduced,
  which is why this beats changing algorithm. Measured end to end through the real tuner on that take: **359 frames on
  string 6 at −21.0 cents**, agreeing with the A at −28.9, the D at −23.8 and the G at −17.6. That guitar was flat.
- **Only with the string NAMED, and that is the whole safety argument.** A reading of 27.5 Hz is the low E over three AND
  the A string over four, **two cents apart** — and the second really happens: on a weak take in the reference set the A
  string reads a quarter of its pitch on **237 consecutive** readings, so an automatic fold would show "E" to a player
  holding the A string and have them tune it down a fifth. That is the exact harm this file already warns about for the
  calibration's octave error.
- **A run-length rule was built and thrown away for changing nothing.** The honest take gives a run of 301 and the
  dishonest one a run of 237; no threshold separates them. A knob that changes nothing is a knob nobody can calibrate —
  the reason `onset_min_interval_ms` lasted an hour.
- **Four and five are not in the multiples**, for the arithmetic above: a reading there cannot be attributed to a string
  by any rule at all, so the tuner says nothing rather than guessing.

**And the high strings are the LEVEL, which the tuner said nothing about.** The same takes normalised to −12 dBFS, with
nothing else changed:

| | as recorded | normalised |
|---|---|---|
| D | 76 % of readings usable | 100 % |
| G | 71 % | 96 % |
| **B** (−40.8 dB peak) | **18 %** | **88 %** |
| **high e** (−43.9 dB) | **13 %** | **71 %** |

That is the knee this project already measured for the playing path — the pitch rots below −38 dB and collapses under
−44 — and the tuner is the one screen that never mentioned it. It does now.

**Both of the states that used to be invisible now have a sentence.** A confident reading no string owns said nothing at
all, so the screen went on reading "Play a string" while the player was playing one; it names the frequency and the key
to press. A weak input said nothing, so it looked like a tuner that does not work; it names the level and the floor.
`notes()` returns them rather than drawing them, so the rule is tested without a screen, and they stack UPWARD on
measured heights — the rule the footer, the sync panel and the completion overlay have each been fixed for once already.

## Which Tuning Is This? Ask For The Strings That Decide

*"Ich vergesse über Nacht oft, was ich als letztes als Tuning hatte."* The tuner asked the player which tuning they were in, and that is the one
thing they came to find out. The information is in the instrument: six open strings name a tuning outright. `D` on the tuner asks for them;
`audio/tuning_detect.py` is the arithmetic and nothing else -- no audio, no pygame, no clock -- so the whole rule is tested without a screen.

**It is a guided query rather than a listener, and the fold is why.** Through yinfast the low E comes back as a THIRD of its pitch on every
confident reading of a clean take, so a detector that simply listens cannot read the one string that matters most -- and multiplying a reading
back up is only safe when something else says which string it is. The app names the string it wants, which turns the fold into a hypothesis to
confirm. Same shape as `ChordVerifier.confirms`, and the same rule the tuner's own `1`-`6` already rest on.

- **It asks only the strings that decide**, and that is measured over the sixteen named tunings. The high three separate 10 of them (a Drop
  tuning moves string 6 and nothing else, so Standard and Drop D are identical up there), the low three separate 14, and no three separate all
  sixteen -- every minimum covering set contains string 6. Skipping any string every surviving candidate agrees about, the query needs **2.25
  questions on average and 4 at worst** (Drop D against DADGAD, which differ only on strings 2 and 1).
- **Which string it opens on was decided by the fold, not by the ask order, and the measurement overturned the design.** If a reading is half
  of pitch A it is also, to within two cents, a third of A+7 -- the tempered fifth against 3/2. So where a string's candidate pitches hold
  both A and A+7, a folded reading cannot be placed at all. Over the full set that is **strings 6, 5 and 4** -- (33, 40), (40, 47), (45, 52) --
  and it is impossible on 3, 2 and 1, whose pitches span under a fifth. Asked low-string-first, **all sixteen tunings open on a question a fold
  cannot answer**, and E2 over three reads as Drop A's A1 -- the commonest tuning there is, answered as the rarest.
- **Preferring a string with no such pair costs nothing, which is why it is done.** Same 2.25 average, same 4 at worst, and ambiguous questions
  **16 of 16 → 0**. The query opens on string 3 and drops back to the low strings once the candidates have narrowed and their own pair is gone.
  Measured end to end: every one of the sixteen is found **with every reading a third of its pitch**, and again with every reading an octave
  low.
- **The two folds do not outrank each other.** Reading them in order of multiple answers "Drop A" for Standard; the other order answers
  "Standard" for Drop A's own octave error. Neither is decidable from one reading, so both are weighed together and a disagreement **refuses**.
  A direct reading still outranks a fold, because a fold is only ever offered for a reading nothing else explains.
- **Five agreeing readings, unbroken.** One frame can be a harmonic or a neighbour still ringing, and narrowing on it is the expensive mistake:
  it sets the wrong targets for every string after it. A disagreeing reading resets the run rather than being averaged into it -- the rule the
  bend hold already uses -- and the screen draws the run as five pips, because a player holding a string with nothing moving has no way to know
  it is being heard.
- **A string more than half a semitone from every candidate pitch names nothing**, and the refusal says the frequency AND the note it would be
  chromatically, so the player sees what was heard without the detector claiming a tuning. A string **more than 30 cents out is accepted and
  said out loud**: it is still plainly that note, which is why it is accepted, and it is also the reason the next thing to do is tune.
- **Two tiers of targets.** The surviving candidates' pitches first; every pitch any named tuning uses on that string only when the first places
  nothing. Without the second tier a guitar whose strings are not all from one named tuning stalls on the first string that disagrees -- and
  with it, the reading that empties the candidate list is placed, and the strings after it are still named. It is a tier rather than the rule
  because the full set is where the fifth-pairs live.
- **A tuning nobody named is answered as its own letters**, which is what `reachable_tunings` already does and for the same reason: the letters
  are the fact and a name is a label. What it cannot reach is a string outside every named tuning's range for that string -- a seven-string
  tab's "pitched" tuning puts string 3 at A2, which no named six-string tuning uses there. Refused rather than placed on the nearest, and the
  tuner's own `LEFT`/`RIGHT` and `1`-`6` are what that player reaches for.
- **The answer is SET on the screen, not said.** A detector that names a tuning and leaves the tuner tuning to another one is the "feature that
  cannot be seen working" fault -- and the useful next thing after finding out is tuning up, which is already the screen it is on. The line
  beside it names which string gave which note (`Standard (6: E, 3: G)`), because the query usually asks two strings and "heard E G" is an
  answer nobody can check.
- **`S` gives up on a string that will not read**, and skipping the string that would have decided it leaves the answer as the two tunings still
  standing rather than whichever of them a guess would have landed on. **A manual key stands the query down** -- the rule `X` and `C` already
  follow for the automatic gate, because a key that looks dead is worse than one that ends something.

**And the fixture that could not have caught any of this.** Two classes in `tests/test_tuner.py` built the screen field by field through
`__new__`, so every new field broke them -- and worse, a fixture that cannot reach the app's own state is a test of something else. They call
the real constructor now with only the device stubbed out, which is the one thing a test has no business opening.

## The Tuner Inside The Song, And Why It Has To Stop The Song

*"Auf Stimmgerät wechseln innerhalb eines Songs -> mit richtiger Stimmung eingestellt."* `Shift+G`, and the only part of
it that was a decision is the letter: **every single letter a–z on the playing screen is taken**, and so is
Shift+A/B/C/D/K/M/N/R/S/T/U/Y/Z. `G` is what opens the calibration wizard from the song list — the app's other "set the
guitar up" screen — and the tuner already takes `G` as its own way back out. Tested BEFORE the plain `G`, because an `if`
chain is read in order and a shifted key placed after its unshifted twin is never reached, which is how the chord view
once shipped inert.

- **It opens on the tuning being PLAYED, not the one written.** A Drop C song transposed up two is played on a guitar in
  Drop D, and the guitar in the player's hands is what a tuner is about. The HUD has named both for months
  (`Tuning: Drop D … (written Drop C, +2 — R)`); this takes the first.
- **The song pauses and gives the input device up, and that is not a taste decision.** `AudioCapture.start()` builds a NEW
  stream and a new ring every time — on a capture already running the old stream is never closed and goes on writing into
  the same ring, so the sample counter advances at twice real time and every strike after that is stamped into the
  future. Two streams on one device is a fault this project has already paid for once.
- **Nothing about the run is thrown away.** It is not `stop_audio`, which writes the sitting and the run log and closes
  the backing track; going to tune up and coming back is one run, not two. Nothing has to be undone on the way back
  either: the next space bar reaches `_resume_audio`, which opens a fresh stream when there is none — the ordinary resume
  path, unchanged.

## The Wheel Moved A Cursor Nobody Could See

*"Mit dem Mausrad kann ich zwar scrollen, aber nicht so, dass sich Songs außerhalb des Bildschirms nach oben bewegen."*
Precisely right, and worse than it sounds. Reproduced on the real song list, 60 songs, 18 rows:

```
after wheel 1: selected   3  offset 0  first row 'Song 00'
after wheel 6: selected  18  offset 0  first row 'Song 00'   cursor on screen: False
```

**The list never moved at all, and past row 18 the highlight left the screen**, after which the wheel went on moving a
selection nobody could see. `_ensure_visible` is called by every key handler and was not called by the wheel's.

**And the comment sitting over that handler described a rule the code never had**: *"the scroll offset is derived from
the selection on every frame, so a wheel that only moved the view would be dragged straight back by the next redraw"*. It
is not derived every frame; it is a stored field that only `_ensure_visible` ever writes. The handler was written against
the documentation rather than against the code, which is a new shape of this project's oldest fault.

- **A scrollbar, because he asked for one and because it answers more than the arrows did.** Not only THAT the list
  continues but how far and in which direction. In the 60 px margin outside the list, so it never covers a song name, and
  absent entirely when everything fits — a bar that is always there and usually full-length is a decoration.
- **The thumb has a floor** (`SCROLLBAR_MIN_THUMB`), or at four hundred songs its true share of the track is a couple of
  pixels and it cannot be grabbed.
- **Dragging it moves the VIEW and leaves the cursor alone, which is the opposite of the wheel and deliberate.** A wheel
  notch is a way of browsing WITH the cursor; dragging the bar is a way of looking somewhere else. The next arrow key
  calls `_ensure_visible` and pulls the view back to the selection, which is what every list does. The grab records where
  on the thumb it was taken, or the thumb jumps under the pointer on the first pixel of movement.
- **A dragged offset is clamped in `render`.** `_ensure_visible` can never produce one past the end; a drag followed by a
  filter or a resize can, and the list would then draw nothing at all.
- **The "▲ more" / "▼ more" lines are gone**, because the bar says the same thing and more of it, and keeping both cost
  something real: the top arrow was drawn 20 px above the list, which on a folder with ten tunings runs straight through
  the chip strip, and the bottom one's reserved line was a song row.

## Sorted By Hand, And "Added" Is The File's Own Time

*"Kann ich eine Sortierung haben — zuletzt hinzugefügt? Ich hätte die Sortiervarianten gerne wie die Stimmungen zum
Anklicken."* Both, on a second labelled strip under the first.

- **"Added" is the file's modification time, and that is the only answer that works RETROACTIVELY.** A "first seen here"
  field would be correct from the day it shipped and would stamp every song already in the folder with today, which is a
  sort nobody could use on the first day. It is also the quantity the index already orders its background read by —
  *"newest first: a file just copied in is the one being looked for"* — so there is one idea of what "new in this folder"
  means and not two. **The price is named rather than hidden:** a song copied from the other laptop keeps its original
  date, because that is what the file says.
- **A file whose time cannot be read goes last and never raises.** An unreadable stat is not news, and a sort that raises
  is a song list that does not come up — the fault `scan_files` already carries a scar for.
- **`N` and the chips go through one setter.** The strip can never show an order the key does not produce, which is the
  property `K` and its HUD line are held to, and the test walks `N` over the whole ladder rather than asserting any
  wording.
- **Both strips are labelled.** Either would be self-evident alone; two unlabelled rows of pills under each other read as
  one strip, and "Added" beside "Drop D 20" says nothing about which question either answers.
- **"Recent" is when you last PLAYED it, "Added" is when the file arrived**, which is what the player asked and is why both
  chips exist: a song downloaded today and never opened sits at opposite ends of the two. The labels say it in one word each;
  the chip strip is where a reader finds out, because a sort nobody can name is the "key that walks a list nobody can see" one
  screen up.
- **And "Recent" put every song you have NEVER played at the top.** The key returned `(0, stamp)` for a played song and
  `(1, "")` for the rest -- which is how the accuracy key is written, and correct there because it sorts FORWARD. `reverse=True`
  turns the whole tuple round, so the flag inverts with it and sixty untouched songs came first. The flag is `1` for played now.
  **A key copied from a sort that reads the other way is a sort that reads backwards**, and the tell is a list whose top row is
  the one thing it is not about.
- **One `_draw_chips` for both**, because two copies of it is two ideas of what a chip looks like — the "four readers of
  one plan" fault at the size of a pill.

## The Ladder: Slow, Twice Clean, Faster

*"Was könnten wir machen, damit ich gezieltes Feedback bekomme und üben kann?"* — and the answer that needed the least new
machinery was already most of the way built. `error_nests` finds the bars that keep going wrong, `N` loops one of them and
lands with the hands free, the loop turn already re-judges its own bars, and the practice speed already moves in steps. What
was missing is the SESSION over the top of them: **70 %, 80 %, 90 %, 100 %, two clean passes before each step up** —
Rocksmith's riff repeater, assembled out of parts this app had.

`Shift+N` in the stats overlay, one key further than the `N` that merely loops, on the same nest. It goes through
`take_passage`, so there is one answer in the app to what marking a passage means.

- **A clean pass is no `runs.is_error` among the notes of the passage**, which makes the drill, "most frequent errors" and
  `N` mean the same thing by a mistake. A CLOSE is the right note played off the beat — the timing percentage answers for
  that, and counting it here would paint most of a run red. A DRAINED miss is the app saying it could not tell.
- **A pass where NOTHING was judged is not clean.** Audio off, a guitar not plugged in, a passage nobody played: crediting
  those would walk the ladder to 100 % without a note being heard. That is the presumption of innocence pointed the other
  way — absence of evidence does not acquit either.
- **A mistake repeats the step and never drops below it.** The clean counter goes back to zero; the speed does not. Stepping
  back is what Rocksmith's dynamic difficulty does, and it was offered and declined (*"nur wiederholen, nie zurück"*). What
  makes that a defensible choice rather than a soft one is that the speed keys stay live throughout — and pressing one ENDS
  the drill rather than fighting it, which is the rule the automatic gate already follows for `X` and `C`: an automatic that
  silently undoes what you just set by hand is worse than one that was never offered.
- **The pass is scored BEFORE `forget_from` spends its verdicts**, which is the whole reason `_drill_pass` sits inside the
  loop-turn branch rather than anywhere tidier. Scored one line later every pass would read as "nothing was heard", and the
  test that pins it says so in its name.
- **Leaving the song puts the speed back.** `set_tempo_factor` STORES the practice speed per song, so a song abandoned in the
  middle of a ladder would open at 70 % next time with nothing on screen to say why. `stop_audio` ends the drill; so does
  switching the loop off, which is the way out that needs no key of its own.
- **The HUD line REPLACES the loop line rather than sitting under it.** The drill is a loop too, and it says which bars, which
  speed and how far along — everything the loop line says and more. Two lines for one state is the wallpaper this HUD was cut
  down to remove, and the same rule trims what `_say` reports to what the top line cannot: what this one pass was.
- **`pickhero/drill.py` is arithmetic and nothing else** — no pygame, no matcher — so the ladder is tested on counts the way
  `runs.error_nests` is tested on strings. What that cannot cover is whether the loop turn really drives it, so the second
  half of the suite runs the real `update()`.

**What it costs, said rather than hidden:** each step moves the practice speed, which rebuilds the stretched recording. That is
seconds the first time a song is drilled at a given speed and free afterwards — `timestretch` caches by speed — but a drill on
a song with a recording spends four of those builds on its first run up the ladder.

**And how demanding "two clean passes" really is has NOT been measured against his own history**, because the history is on his
machine. The numbers that would settle it are on screen every pass (`N notes wrong of M`), which is deliberate: a bar that is
too easy or too strict shows itself in one sitting rather than needing another round of guessing.

## Is Bar 42 Getting Better

*"Fang mit (a) an, dann b"* -- and (b) is the question the whole run history was kept for and that nothing could ask it. The list has three
answers about an evening (the three percentages), and two pretend runs about all of them: **"best ever" keeps only every evening's PEAK** and
**"frequent errors" only what is still wrong TODAY**. Neither can say whether the bar that went wrong last week is going better this week,
because both throw the time axis away by construction.

`T` in the stats overlay is that axis: **one column per bar, one row per evening, newest at the top**, and the answer is read down a column.
Red at the bottom going green towards the top is a passage that was learnt; a column red the whole way up is the one to drill.

- **A cell is the share of its bar's judged notes that were not missed**, ramped through the palette's own three feedback colours -- red,
  the close yellow at a half, green -- so a cell reads the way a note reads and nothing new has to be learnt. **A ramp rather than bands,
  because a band needs a threshold and there is nothing to fit one against**: the run history starts the day it ships. Same honest state as
  `NEST_BRIDGE_BARS`.
- **A bar with nothing judged in it is BLANK, not zero.** Nobody reached it, or it holds no note of this track. A 0 % there would say the
  player got it wrong, and on a real history that is most of the right-hand side of the grid -- the staircase of where each evening stopped,
  which is itself worth seeing.
- **A bar nothing could check is DRAINED**, the same drain the board, the sheet and the strip already apply to one note. Binary -- any
  checked verdict in the bar is enough -- so again no threshold.
- **And a drained miss still counts against the bar, which is where `bar_scores` parts company with `is_error`.** The two answer different
  questions and this was wrong for one build. `is_error` asks what the player can ACT on, so a verdict nothing stood behind abstains:
  sending somebody to practise a bar on the strength of a strike the detector could make nothing of is convicting on absence of evidence.
  `bar_scores` asks how the bar SCORED, and `counts()` puts `M` in the misses -- the percentage under the song is built on exactly that. A
  trend that read the two differently would contradict the number printed beside it on the same row.
- **The row names the SPEED it was played at, and that is the half the grid cannot show.** A bar goes green at 70 % exactly as it does at
  100, so a column reading better upwards says nothing about whether the passage got easier or was simply slowed down -- and the drill moves
  the speed by itself, which makes that the commonest case rather than a rare one. `tempo_percent` has been stored with every run since the
  day runs were stored; nothing new is measured. It is drawn in the STREAK colour because it is a caveat about the colours beside it and not
  another reading of them, and **said only where it is news**: "100 %" on every row is the wallpaper this screen was cut down to remove.
- **The rows are in time order whatever the list is sorted by.** "Evenings down" only means something chronologically; sorted by score the
  grid would read as a player who improved and then collapsed. The two pretend runs are left out for the same reason: neither has a date.
- **ONE evening is drawn rather than refused.** A single row says which bars went wrong tonight, which is worth having on its own, and the
  trend fills in underneath it. Refusing it would make the picture appear out of nowhere on the second run -- a feature that cannot be seen
  working.
- **The grid is one surface, built when the runs or the room change and blitted after that.** Twelve rows over 150 bars is 1800 cells; drawn
  per frame that is the loop this display has had to move out of the frame three times already (the chord blocks, the note heads, the tab
  page). Measured at 1920x1200 on 150 bars and 12 runs: **1.65 ms a frame against the list's 2.06**, and **18.1 ms on the one frame that
  builds it** -- which is spent on a paused screen, because opening this overlay stops the clock.
- **`runs.bar_scores` and the two layout helpers are arithmetic and nothing else**, so the rule is tested on strings and the geometry without
  a screen -- the same seam as `error_nests` and `strip.py`. The drawing and the MOUSE read one list of columns, or a right-drag lands on the
  neighbour of the bar under the pointer.
- **The x axis is BARS, so a right-drag marks bars** rather than milliseconds, and clamps at the edges because the hand cannot feel them.
  It lands the way every other passage in this app lands: loop set, jump, hands free, SPACE plays it. `N` still walks the cursor row's
  mistakes, which is why entering the trend snaps the cursor onto a real evening -- left on "best ever" it would highlight no row and answer
  about a run that is not in the picture.

**And the help page overflowed again when three lines were added to it.** The stats overlay's keys had been living inside the "Playing" block,
which was already within 5 px of a whole column -- the same failure the drill hit a week ago, fixed the same way: its own block. A page that
paginates is not a page that may be filled without measuring.

## The Ladder Can Now Measure Its Own Demand

The drill shipped with *"two clean passes"* and this file said in as many words that it had not been fitted against anything, because the run
history starts the day it ships. That was honest and it left the player holding a constant with nothing beside it: **is two clean passes at
70 % a formality on these bars, or an evening?**

The evenings are on disk now, judged per note, so the drill's own rule run over them answers it before a note is played. `Shift+N` and the
plain `N` both say it: *"drilling bars 12-14 (clean in 1 of 3 runs) - SPACE plays it"*.

- **It MEASURES rather than decides.** `CLEAN_PASSES` is untouched at two. What changed is that the number nobody had fitted now has the
  player's own history printed next to it -- which is this file's rule about a percentage being readable only beside what it is a percentage
  of, applied to a constant.
- **One rule, two readers by sharing it.** `drill.clean_runs` is `drill.count` in a loop, so what the ladder demands of a pass and what the
  history reports about one are the same question. Two implementations is how they come to disagree, and here the disagreement would be a
  number quietly contradicting the ladder beside it.
- **A run that never reached the passage does not vote**, the same floor "frequent errors" refuses below -- and under two runs that reached it
  nothing is said at all, because one run is not a rate.
- **Said where the decision is made.** The sentence goes in the overlay's own footer and the status note, at the moment the player is choosing
  whether to work on that passage. The drill's HUD line already carries `1 of 2 clean`; a second count of the same shape beside it would be
  two numbers that look alike and mean different things.

## The Easier Reading Voided The Song's Whole History

*"Stats funktioniert nicht mehr. Kann keine Runs mehr auswählen und vergleichen. Best ever als Kombi und häufige Fehler sind jetzt auch
unsichtbar."* And then the sentence that found it: *"Bei manchen Songs gehts noch."*

**Song-dependent, which narrows it to one line.** Nothing in the day's commits touches `build`, `_pick`, `comparable` or `fits` — and all three
symptoms are one condition: `build` makes both pretend runs out of `[r for r in history if r.fits(note_count, track)]`, and `_pick` refuses
every row that does not fit. So a song where all three fail is a song where NOTHING fits, and `fits` compares two numbers: the note count and
the track.

**`Q` moves the note count.** The easier reading leaves the octave doublings out — 34 % of the notes on the metal song this was measured
against — so `len(timeline.notes)` drops the moment it is switched on, and every evening ever recorded of that song stops fitting at once.
Reproduced through the real screen: synthetics `[]`, nothing pickable, and each row labelled **"another track, or the tab has changed since"**,
which it was not. CLAUDE.md had written *"a run of the easier reading is not a run of the full song, and that needed no new code"* — true of the
drawing and false of the consequence.

- **A run is one character per WRITTEN note now, whichever reading was played**, with `.` where the easier reading dropped the note. Which is
  what it was: never in front of the player, and `.` is the character that already means exactly that. So the two readings share one history
  instead of being two histories of one song — and a run of the easier reading claims nothing about the notes it did not show, which is what
  makes "best ever" across them honest.
- **It costs no bookkeeping, because `simplified()` keeps the SAME NoteEvent objects.** `current_run` walks the written list and asks the
  matcher only about the notes the screen is showing; identity is the whole mapping. Measured: 48 written, 24 shown, 24 hits and 24 dots, in
  the right places.
- **One reader of "which song are these verdicts about."** `stats_view._song()` is the written timeline, used by all thirteen places that
  wanted it — the note count, the bars, the dots, the duration. The drawing and the mouse reading different ones would put a dot a bar away
  from where it was clicked.
- **And the track had two readers.** `run_track_id()` is what a run is RECORDED under — a merged part is not its lead track's notes, so it
  carries its own negative id — while `_rebuild` asked `_track_index`, which is the merge's PRIMARY. Two answers to one question, and the one
  that decided was not the one that writes. The same shape as the capability check that disagreed with the permission check on Born To Be My
  Baby, and it is fixed the same way: ask the writer.
- **The row says WHICH of the two it is, and the key that refuses it says the same sentence.** "played on another track" against "17 notes
  then, 1314 now — the tab has changed since". One `Entry.why`, read by both: two sentences for one reason is how one of them comes to blame
  the wrong thing, which is precisely what "another track" did to every song whose note count had moved.

**What it does not do is rescue a run recorded at the simplified length.** Those were stored before this and still carry the short count. What
comes back immediately is the other direction, which is the one that matters: the song's existing evenings fit again the moment Q is on.

## A Breath At The Top Of The Passage

*"Beim Üben mit Drill brauche ich 1,5 Sekunden Pause, wenn der Loop wieder auf Anfang springt."*

The loop turn has a comment saying `(no count-in on loop)` and it is right about CLICKS — a bar repeating every few seconds must not spend a bar
of them on every turn. It was read as an argument against a PAUSE too, and scoped to the drill on the grounds that an ordinary loop is one
somebody plays through. **The player, who is the one repeating the bar, came back the same day: *"Auch beim Loopen brauche ich 1,5 Sekunden
Pause."*** The hand has to come off the last note of the passage and back to the first fret of it whichever key set the loop, so every loop
turn stands still for `LOOP_BREATH_S` — and the constant moved out of `drill.py` into `scrolling.py` with it, because a pause that belongs to
the loop has no business living in the ladder's arithmetic.

- **Real seconds, not beats.** What it is for is a hand moving, and a hand does not get slower because the practice speed did.
- **Three things, all of which wait mode already does**: the picture holds, the backing is held, nothing is matched. Driven by a clock instead
  of by a pending note.
- **The recording is SUSPENDED, never stopped.** `pause` means the next start is a `play(start=)`, which decodes the file up to that point —
  seconds of frozen picture four minutes into a song, at every turn of a loop a few seconds long. `set_suspended` costs nothing and its position
  stands still while it is held, so nothing has to be seeked again afterwards.
- **Before the clock is advanced, not after.** A deliberate hold must never reach `clock_lost_ms` and `clock_ratio` — those two exist to answer
  *"did the picture keep real time"*, and a ladder would otherwise report the app losing twelve seconds. The real seconds still count as
  practice: the player is sitting in front of the passage with a guitar on.
- **Strikes are DROPPED rather than pinned** the way wait mode pins them. The song is standing still while the hand moves, so what the
  microphone hears there is the hand and not the passage; pinning it would let the first note be credited a second and a half early, which is a
  hit window nobody chose. Both queues are drained for the reason the paused branch drains them — a strike window holds 341 ms of audio.
- **The clocks are re-paired on the way out**, by arming the anchor and letting the next frame take it. Without that every strike of the pass is
  out by the whole breath.
- **It is counted down on screen** (`ready in 1.2 s`). A picture that stands still is what a frozen app looks like, and this one stands still on
  purpose every few seconds.
- **Anything that leaves ends it**: the drill finishing, the loop being switched off, an arrow key. A breath held through a seek would stand the
  song still wherever the key landed, which is a key that looks dead.
- **It was scoped on reasoning and widened on a report, which is the right way round and worth saying.** The reasoning was not measured and
  not the player's; one sentence from the person doing the looping outranks it.

## The Ladder Had No Way In And No Way To Say "Enough"

Three questions in one message, and each named a gap the drill shipped with.

**"Wie kann ich entscheiden, dass naechste Tempostufe fuer mich jetzt passt?"** He could not. `PgUp` ENDS the drill, deliberately — *"an
automatic that silently undoes what you just set by hand is worse than one that was never offered"* — which is the right answer for a hand on
the speed and leaves no way at all to say *"this step is fine, move on"*. **`Ctrl+PgUp` / `Ctrl+PgDn`** step the ladder and keep drilling.

- **The clean counter goes back to zero and nothing is credited.** The step is the player's to choose; the PASSES are a measurement, and
  `clean_runs` reads the same rule over the stored history to say how demanding two of them really are. Crediting a pass nobody played would
  make that number describe runs that never happened — the presumption of innocence this file runs on, pointed at the ladder itself.
- **Tested BEFORE the plain keys**, because an `if` chain is read in order, and with no drill running the Ctrl press falls through to the
  speed key it has always been.
- **An end of the ladder is a sentence**, not a dead key — the same rule as `R` walking the tunings and the scroll floor.

**"Wie kann ich mit dem Zeiger wohin springen, um zu markieren? Pfeiltasten waeren noch besser."** Half of that already existed and was
nowhere he would look: in the SONG the arrows move the playhead by a beat, a bar (`Shift`) or thirty seconds (`Ctrl`), and `I` and `O` set the
loop. What was missing is the key that drills what they marked — so **`Shift+P`** does, in the song and in the stats overlay, through the same
`start_drill` that `Shift+N` calls. P is the loop; Shift+P drills the loop.

**And the overlay got the arrows he asked for.** Right-drag has marked a passage since it was built, and a hand on a mouse is a hand off the
guitar. **`Shift+LEFT`/`Shift+RIGHT`** walk a bar cursor, **`I`** marks the start and **`O`** lands it — loop set, jump, hands free, `SPACE`
plays it, which is where every other passage in this app lands.

- **The same two letters as the song.** A third way to mark a passage would be a third answer to what marking one means; these are the
  existing two keys reaching one view further out.
- **The cursor starts where the SONG is**, not at bar one. The overlay was opened from somewhere and that somewhere is the passage being
  worked on; starting at the front would mean walking the whole way back every time.
- **One mapping and one drawing site.** Each mode records the rect it drew its bars in and over what stretch of song (`_bar_area`,
  `_bar_view`), and the cursor is drawn last, over whatever is there. Three drawing sites — one per mode — is how the line and the keys come
  to disagree about which bar is under the cursor, which is this project's oldest fault at the size of a vertical line. The trend lays its
  bars out as equal COLUMNS and says so by leaving the view `None`; the list and the comparison lay them out in time, so a zoomed comparison
  places the cursor where it really drew that bar.
- **Unshifted arrows still do exactly what they did** in all three modes, which is what the last test of the class pins.

**And the help page overflowed again** — four added lines put a block onto a second page at 1080, which is the player's own screen, so the
pagination would have cost him a second `H` on every look. Folded into one entry and one line instead. **A page that paginates is not a page
that may be filled without measuring**, for the second time in a week.

## The Way On Was Reachable And Unnamed

*"Aus den Stats komme ich nur mit rechter Maus in den Loop-Modus. Zurueck geht es nicht -> ESC beendet den Song."*

Landing a passage CLOSES the stats overlay, and that is right: marking one is how you get to play it, and the landing is deliberate — loop set,
jump, hands free. What was on screen afterwards was `Loop set over bars 12-14 - SPACE plays it`, and nothing else. So **the two keys that carry
on from there were both reachable and both unnamed** — `Shift+P` to drill the passage, `Shift+D` to go back to the stats — while the key under
his finger was `ESC`, which leaves the song.

- **One sentence, from one place.** `passage_keys()` is on the screen, so the right-drag on the strip, the right-drag in the overlay, `I`/`O`
  and `N` all say the same thing. Two sentences for one landing is how one of them comes to name a key the other does not.
- **The property is asserted, not the wording**: the key the line offers really drills what was just marked, which is the rule `K` and its HUD
  line have been held to since the timing report.
- **And the plain `N` now names `Shift+N`** rather than repeating "SPACE plays the loop", which the line above it already said. A line earns its
  place by saying something nothing else on screen says — his own rule, applied to a status note.

**Two of the four questions needed no code at all, and that is the other half of the report.** *"Wie komme ich in den Drill-Modus wenn ich den
Song direkt oeffne?"* — `Shift+D` opens the stats on the STORED evenings, which do not need today's run, and `N`/`Shift+N` walk them; or set a
loop by hand with the arrows and `I`/`O` and press `Shift+P`. Both already worked. **A feature that only the person who built it can find is
the same fault as one that does not work**, which is why the answer here was a sentence on screen rather than an explanation in chat.

## What The Chord View Costs The Notes

*"Chord oben: 15% kleiner. Fuege Bundnummer zum linkesten Finger hinzu. Die Tabview sollte moeglichst gleich gross sein, wie ohne Chords. Mach
die vertikalen Abstaende enger, damit alles groesser wird. Mir waere es recht, wenn gleich viele Noten Platz finden und nicht mehr, weil alles
kleiner wird."*

**He is reading a real effect and it is bigger than it looks.** Measured on a 1920x1080 hybrid view of a song at 160 BPM, the moment `Shift+C`
is pressed:

| | HUD band | room for music | row strip | head | bars a row | notes on screen |
|---|---|---|---|---|---|---|
| chords off | 54 | 905 | 20 | **59.8** | 2 | 96 |
| **chords on, before** | 166 | 793 | 54 | **47.1** | **3** | **144** |
| chords off, now | 54 | 925 | 20 | 61.7 | 2 | 96 |
| **chords on, now** | 142 | 837 | 42 | **52.3** | 3 | 144 |

The head is derived from the room, so **everything the chord view puts on the screen comes out of the notes** — and it was 180 px of the 905:
112 for the band the two cards take at the top, and 34 a row for the taller strip the names need. A 21 % smaller head means half again as many
bars fit, which is the complaint exactly: more music, drawn smaller, for pressing a key about chords.

- **The cards are 15 % smaller and their chrome scales with them.** Every length inside a card was absolute — the name band, the padding, the
  room for the open/muted marks — so taking 15 % off the card took **24 %** off the grid. `_chrome` reads the scale off the card's own height,
  which `card_size` is still the one definition of.
- **The grid starts below the name rather than inside it.** The header was `NAME_H + 12` and a 22 px name RENDERS about 27 px tall, so the top
  string's own cross was drawn through the name — visible on the player's screenshot at full size and worse at any smaller one. `header()` is
  one implementation, used by the drawing and by `grid_rect`.
- **The fret number is the leftmost FINGER's, under its own column.** It sat at the nut and appeared only when the shape was up the neck, which
  answers *"where does this diagram begin"*. The question a player holding the grip has is *"which fret is that dot on"*, and the two are the
  same number only in the first column. An open-position grip gets one now too, where it got none at all.
- **The vertical gaps went into the head**: `TAB_TOP_GAP` 26 -> 12, `ROW_GAP` 18 -> 12, the bottom gap 12 -> 6, and `CHORD_STRIP` 54 -> 42 —
  which was letting the chord name grow to 34 px, bigger than anything else on the screen and paid for twice over, once per row.

**And the half that was asked for and is NOT delivered, with the number that says why.** Bars-per-row is a step function of the head, swept on
the same song: 4 bars up to a head of 42, **3 from 43 to 57, 2 from 58 to 85**, 1 above. Chords on now reaches 52.3 and needs **58**. The gap is
81 px of room — and the cards' own band is 88. **So the card is the whole of what stands between three bars and two, and a card short enough to
close it would be 48 px tall**, which is a grid of five frets in 20 pixels. "Gleich viele Noten" is not reachable by shrinking the card; it is
reachable by pressing `+` once, at the cost of the second row no longer fitting whole.

## The Key Its Own Line Was Advertising

*"sh+P sollte den Drill starten (zB aus Stats mit 2er Vergleich). Das funktioniert nicht. Weder mit Mausklick noch mit Shortcut."*

Reproduced in one run, and the overlay was promising it in as many words. `_say_mark` writes *"bars 3-5 — O lands it, Shift+P drills it"* the
moment `I` is pressed — and `I` sets no loop. `Shift+P` called `drill_current_loop`, which looks at the SCREEN's loop, found none, and refused.

**And the refusal went to `_say`, which this panel is drawn over.** So the key did nothing and said nothing: the fifth time this project has
shipped a sentence nobody can see, and the second time in the same overlay.

- **Two things can be meant, tried in the order the player said them**: a start marked with `I` — which is the one thing `O` would otherwise
  have to finish — and the loop already set when the overlay was opened. `_take_bars` is the one implementation either way, so this is not a
  third answer to what marking a passage means.
- **With neither, the cursor line says what to press**, and it is the SAME line `_say_mark` already writes. Two sentences about one state is how
  one of them comes to name the wrong key.
- **It closes the overlay before drilling.** The drill lands with the hands free and puts its own line on the HUD, and both are behind this
  panel; `_take_bars` has closed for that reason since it was written, and a loop set before the overlay was opened needs it too.
- **`has_loop()` is one definition**, asked by the screen and by the overlay. Two readings of "is a loop set" is how one of them drills something
  the other says is not there — and `drill_current_loop` ANSWERS now rather than only refusing, so a caller whose own screen can show the
  sentence can say it where it will be read.
- **The key was never broken in the SONG**, which is why it took a report: pressed there, with a loop landed from the overlay, it drills and
  always did. Only the one place that advertises it could not do it.

### A Card Short Enough To Be Free Is Not A Diagram

*"Um wieviel groesser kannst du die Tabview noch machen in der chord Ansicht?"* -- measured over all eight songs in `songs/` before anything
was built, at both of his screens:

| | Kopf | Takte/Zeile @1080 | @1200 |
|---|---|---|---|
| chords off (the comparison) | 60.5 | 2 | 2 |
| **chords on, as it ships** | **52.3** | **3** | **2** |
| chords on, the names over the rows off | 55.4 | 3 | 2 |
| chords on, the cards out of the top band | 57.4 | 2 | 2 |
| both | 60.5 | 2 | 2 |

**On the 1200 px laptop the chord view already costs nothing** -- 2 bars a row with it and without, on 6 of 8 songs. On 1080 it costs one bar,
and 5.1 of the 8.2 px are the CARDS.

So the obvious move was a shorter card: name beside the grid, no footer row, 136 px down to 109. Swept instead of built, and the sweep killed
it:

| card height | 136 | 120 | 109 | 100 | 90 | 80 | 70 | **64** | 56 |
|---|---|---|---|---|---|---|---|---|---|
| Thunder, Bon Jovi, What's Up @1080 | 3 | 3 | 3 | 3 | 3 | 3 | 3 | **2** | 2 |
| head px | 52.3 | 53.5 | 54.2 | 54.9 | 55.6 | 56.3 | 57.0 | 57.4 | 57.4 |

**It is a step function and the step is at 64 px**, which is exactly where `max(text 70, 6 + card)` stops seeing the card at all. Every height
in between buys 1-5 px of head and **zero** bars on 7 of the 8 songs. And 64 px is a five-fret grid in about 25 pixels -- six strings 5 px
apart, which is not a diagram.

- **The band is full width, so there is nowhere else to put them.** The sheet's rows span the window; a notch cut into the top row only would
  re-break the music at every page turn, and a card over the music covers the row being played.
- **Not built, and the measurement is why** -- the same answer as `onset_min_interval_ms` and the 80 ms hit window. What would give the bar
  back is the cards not being there, and that is `Shift+C`.

## Every Shortcut Is A Button, And Nothing Else Is

*"Kann ich dafuer auch Tasten haben, die ich mit der Maus klicken kann in der Fussleiste? Du kannst auch die Word underlinen, dann sind es
"Links" bzw. klickbare Buttons. Das koennten wir generell bei jedem Tastenkuerzel ueberall machen."*

**Nothing new had to be declared, which is the whole shape of it.** The footers, the status note and the help page are already the one place
every bound key is written down -- that rule has its own test (`TestEveryKeyIsWrittenDownSomewhere`) and has been enforced for months. So the
key NAME in that text is the only thing a button needs: `ui/clickable.py` reads the lines the screens already draw, underlines the key words
in them, and hands a click back as a synthetic key press. A shortcut added later is clickable because it was written down.

- **The grammar is narrow rather than clever, and that is the entire safety argument.** The help page is full of capital letters that are not
  keys: `X` is the dead-note badge, `H` and `P` are the hammer-on and pull-off marks, `E` names a string, `M` leads "MIDI". So a lone letter
  counts only where the surrounding text says it is a key -- followed by a colon, carrying a modifier, slash-joined to another letter, or
  LEADING a footer entry. Named keys (`SPACE`, `PgDn`, `ESC`) count anywhere, because a word is unambiguous.
- **`lead` is for footer entries only**, where the convention has always been that the key comes first. Turned on for the help page it would
  make the dead-note badge press a key.
- **A hyphen either side disqualifies it.** `RIGHT-drag the strip` is the mouse button and not the key that seeks forward a beat; `F1-F6` is
  a range, not two buttons with four missing keys between them. Both were found by LOOKING at a rendered page, not by reasoning.
- **A modifier written once in front of a slashed pair belongs to both.** `Ctrl+PgUp/PgDn` is two Ctrl presses -- reading the second as a plain
  PgDn would END the drill the first one steps.
- **The property asserted is that it never invents a key.** The wording of these lines is nobody's contract, so the test walks every footer
  entry, every help line, the three stats footers and the three list screens, and requires every token it recognises to be a key that screen
  really answers. If the grammar starts offering an unbound one, the suite says so.

**The click comes in at the App, and it has to.** Five of the song list's own keys -- `O`, `S`, `D`, `G`, `U` -- are answered by
`_handle_menu_event` and `Ctrl+C` by `_dispatch`, so a screen dispatching its own clicks would have six shortcuts that work typed and not
clicked. `App._process_events` is the one door every screen's events come through, which is already where the key-repeat guard and `Ctrl+C`
live, and `_dispatch` was pulled out of the loop so a clicked key takes exactly the path a typed one does. A screen offers a `links` property;
anything without one is simply not clickable.

- **The key-up is sent too.** `Shift+S` and `DEL` both wait for a finger to come off before a second press may mean something else -- one held
  DEL has already taken a folder of songs -- and a click that never let go would arm them for ever.
- **A text box still owns its letters.** The screen never sees the click, so it cannot let go of its own box the way it does for any other
  click outside it: `stop_typing()` does that, and REFUSES while a song is being renamed, because a click reaching past that editor would lose
  a half-typed name.
- **The run comparison owns the screen while it is up**, so `PlayingScreen.links` is its overlay's -- the same rule its keyboard and its mouse
  already follow.
- **Rects and underlines come from one walk of the text**, so the drawing and the MOUSE cannot disagree about where a word landed. Same seam as
  `strip.py` and `chips.py`, and for the same reason.
- **The underline is drawn as a cached 1-px surface rather than with `pygame.draw.line`**, because the footer's own tests hand the drawing a
  recorder that is not a real Surface -- blitting is the one thing every caller here can do.

Measured on a dense song at 1920x1200: **3.8 ms a frame**, which is where this screen already was. The footer renders three pieces per entry
instead of one and they are all cache hits after the first frame.

## The Marking Is Not The Cards, And He Is The One Reading It

*"Kannst du es so bauen, dass in der nicht Chord-Ansicht beim Tab alles wie in der Chordansicht markiert wird, nur dass oben der Chord selbst
wegfaellt. Mir gefaellt die Darstellung naemlich besser."*

**This file argued the other way, in as many words**: *"One switch for both halves. Cards and blocks are one idea, and two keys for two halves
of an answer is how a panel ends up with settings nobody can find."* That reasoning was never measured and was never his, and the person
looking at the screen says they are two things. One sentence from him outranks it -- the same way round as the breath at the top of a loop,
which was scoped on reasoning and widened on a report.

So the **marking is always on** and `Shift+C` is the **cards**:

| | drawn when |
|---|---|
| the block under the notes, and its name at the leading edge | always, on the board and on the sheet |
| the chord name over the sheet's row | always |
| the two grip cards, top left | `Shift+C` |

- **The cards were always the half that costs room**, which is why this split is free: the sheet's own measurement says `_hud_top_used` drops
  from 142 px to 70 when they go, and the chapter above measured what that is worth -- a 52.3 px head becomes 57.4. The blocks and the names
  cost nothing at the top at all.
- **The row strip follows the SONG, not the key.** `_sheet_strip` asked `_chord_mode and self._chord_names`; it asks the names alone now, so a
  song with chords in it always gets the taller strip and a song without one never does. A song with no chords is bit-for-bit what it was.
- **Measured on the board, where the cards take no room from the music**: with the cards and without, every pixel of the lane band is
  identical. That is the test, because the obvious one -- compare the whole screen on the SHEET -- fails for the right reason: without the
  cards the head is bigger and the music is laid out differently, which is the prize rather than a fault.
- **The frame is unchanged**: 2.5-2.7 ms on the board and 3.5-3.8 on the sheet at 1920x1080, either way. The blocks were already cached
  surfaces, and six cache entries is what a song's head sizes come to.
- `Shift+C` says **Grips** now, in the footer, the help and the settings screen. "Chords on/off" was true of a key that switched both halves
  and is a lie about one that switches the cards.

## The Most Expensive Key In The App Had No Repeat Gate

*"Stimmung aendern -> Tastatur haengt wieder und es springt mit Sh+R und R von ganz vorne nach ganz hinten, wenn ich so kurz tippe wie
moeglich."*

Both halves are one fault and this file has a chapter on it already. `set_repeat(300, 40)` is **25 presses a second**, a stalled frame drains
the whole burst in one go, and `_step_key_ready` was given to `PgUp/PgDn` and `+/-` and **not to `R`** -- which is the one key where a step
reloads the song and rebuilds the stretched recording. So the burst walked the whole list and built a copy for every tuning on the way past,
which is the hang as well as the jump.

- **One press is one step now**, gated by the same helper, and the test presses R twelve times inside one frame and requires exactly one
  answer. It fails on the unfixed code.
- **This is the fourth key** to need it, after the practice speed, the scroll factor and the note size. The rule is not "remember the gate on
  expensive keys": it is that a stepping key through a list needs it, and `R` is the only one that was missed.

### And the strip is clickable, because the eye has already read it

*"Mach die Stimmung klickbar mit Maus bitte."* The strip has said what the choices are since it was built -- the tuning being played in blue,
the one it was written in starred, the reachable ones beside them. Pressing `R` to ACT on an answer the eye already has is the key walking a
list for no reason.

- **`tuning_segments()` carries the shift it would move to.** A choice you can click has to know what it chooses, and deriving it a second
  time from the letters would be two readers of one list.
- **The rects come off the same walk that draws the words**, so a click cannot land on the neighbour of the word under the pointer -- the seam
  `strip.py`, `chips.py` and `clickable.py` all use.
- **`_choose_tuning` answers the key and the mouse**, so a press and a click cannot come to mean different things. That is the property `K`
  and its HUD line have been held to since the timing report, and the test asserts it rather than the wording.
- **They are cleared with the links, every frame.** A frame that does not draw the strip must not leave last frame's rects for the mouse to
  hit, and this key is far too expensive to fire by accident.
- **The strip is tested BEFORE the sheet**, because it is HUD text drawn over everything at the top and whatever is underneath must not answer
  for it.

## Why The Recording Sounds Worse In The App Than In A Player

*"Warum ist die Playback-Qualitaet des MP3s in der App wesentlich schlechter als wenn ich das MP3 direkt ausserhalb mit einem Player
abspiele?"* Three suspects, measured on his own files before anything was built, and **two of the three are innocent**:

| | measured |
|---|---|
| WSOLA pushes a mastered mix past full scale and `_write_wav` clips it | **no** -- 0.000 % of samples over full scale on four songs at 80 %, 70 % and +2 semitones. The Hann overlap-add sums to one at this hop |
| 48 kHz through the 44.1 kHz mixer (three of his seven recordings are 48 k) | **clean** -- flat to 0.7 dB up to 20 kHz against the file decoded at its own rate |
| **the pitch shift's resampler** | **guilty: 21 dB SNR** |

**`_resample` is linear interpolation.** Against an ideal (FFT) resample of the same audio, on his own Bon Jovi mix: **21.0 dB SNR at +2
semitones and 24.9 dB at −2**, where a real resampler is 90 to 140. The bands say what that sounds like: −1.1 dB at 8-12 kHz, −2.1 at 12-16,
and at −2 semitones **+14.7 dB at 16-20 kHz**, which is aliasing folded back rather than anything in the music.

**But that fires only on a transposed recording, and he hears it at 100 % speed and the written tuning too** -- where `_ensure_mp3_source`
loads the file itself and builds nothing. So the resampler is a real fault and is **not** the one he is reporting.

- **What the app chooses and a standalone player does not is a second rate conversion.** Windows runs its shared mixer at the device's own
  rate, almost always 48000; `pre_init(44100)` makes the OS convert everything the app plays, on top of whatever SDL_mixer already did to the
  file -- so a 48 kHz recording went 48000 → (SDL) 44100 → (Windows) 48000 for nothing. `AUDIO_ALLOW_FREQUENCY_CHANGE` lets SDL open the
  device at ITS rate and report back what it got, which leaves one conversion, the same one any player does. **Shipped, reported worse by the
  player, and reverted three days later: see "Two Conversions By A Good Resampler Beat One By A Bad One".**
- **The format and the channel count stay fixed.** `pygame.sndarray` is what `timestretch._decode` reads, and a device that came back 8-bit or
  mono would change what that means.
- **`describe()` prints what was asked for beside what was got**, where they differ. The rate is a request now, so a log that printed only the
  answer could not say whether the device chose it or the app did -- and that is the whole question.
- **This is the best-founded suspect and it is NOT a diagnosis.** It has never been reproduced here -- there is no audio device on this
  machine -- and one clean resample is not obviously "wesentlich schlechter". What makes it worth doing anyway is that it costs nothing, that
  it is right on its own terms, and that the next run log then names the device's real rate instead of the app's wish.
- **Two of his seven recordings are 64 kbps** (Godsmack, Kid Rock). That sounds poor in every player and explains no difference between them.

### And the resampler is fixed, which was the one measured fault

*"Reparier den sampler bitte."* Done, and the number it replaces needed correcting first.

**The 21.0 dB written above is too harsh, and the method is why.** `_resample` maps output sample `n` to input position `n x ratio`, with
`ratio` irrational -- so comparing it against an FFT reference, whose own ratio is the rational `in_n / out_n`, measures the drift between two
grids on top of whatever the resampler did. Each segment is cut to exactly the length that makes the ratio rational now, and the resampler is
handed that same ratio. Re-measured at five places in the song, linear reads **27 to 30 dB** rather than one number, and **27 to 43 dB** over
three of his recordings. Same fault, a fairer figure -- and the chapter above had quoted one window of one method as though it were the answer.

**What is now there is a windowed sinc**, 32 taps, tabulated at 512 fractional positions and interpolated between them. Two things it has to
get right beyond the kernel shape, and each was measured rather than reasoned:

- **The cutoff follows the ratio** (`min(1, 1 / ratio)`). Reading faster than the file throws samples away, so everything above the new
  Nyquist has to go BEFORE it folds back down. That fold is the **+17.9 dB in 16-20 kHz** linear produced at -2 semitones, and no tap count
  fixes it: it is a missing filter, not a blunt one.
- **Every tabulated row sums to one**, so the gain at DC is exactly one whatever the fractional position -- and so is any interpolation
  between two rows. Measured with the normalisation taken out: a constant 0.5 comes back rippling by **0.061**, a dB of level moving at the
  fraction's own period, which is a tone of its own rather than the loss of one.

| | full band | below 18 kHz |
|---|---|---|
| linear (was), three songs x five places | **27 - 43 dB** | 27 - 43 dB |
| **windowed sinc, 32 taps** | 54 - 73 dB | **88 - 106 dB** |

**Two numbers, because they are two faults.** A windowed sinc rolls off across the top of its own band by construction; linear's error is the
same either way, and THAT is what says it was noise rather than a band edge. The band table says the rest: linear took 1.0 dB off 8-12 kHz
and 2.2 off 12-16 before any aliasing, which is a mix going dull.

- **The full-band figure is about the SONG, not about the resampler**, which is why `check_resampler.py` gates on the clear band and keeps the
  other as a loose sanity floor. Californication reads **53.7 dB** at +2 where Bon Jovi reads 70.8 -- and **101.6 against 98.0** below 18 kHz.
  It is the brighter master, so it has more sitting in the top two kilohertz for the transition to roll off. A floor fitted to the better of
  those two would fail a bright mix for being bright.
- **32 taps is where the curve stops paying for itself**, fitted rather than chosen: 8 taps read 43.9 / 43.9, 16 read 61.5 / 62.7, 24 read
  69.4 / 85.4, 32 read 70.8 / 98.0 and 48 read 72.6 / 109.1, at 0.35, 0.46, 0.62, 0.82 and 1.32 s a minute of stereo.
- **The phase table IS the fix for the cost, and the interpolation is the table.** Computing the kernel per output sample reads the same four
  figures and costs **5.09 s a minute** against 0.82. Without interpolating between neighbouring rows, 512 phases measure 65.6 / 67.5 -- so
  the interpolation is not a refinement of the table, it is what makes a table possible at all.
- **`np.take(..., mode="clip")` rather than `flat[taken]`** is 0.84 s a minute against 1.77 for the identical arithmetic. That one line is the
  difference between a resampler costing ten seconds on a transposed song and one costing two. The thing that is slow is not the thing that
  looks expensive, for the third time in this file.
- **What it costs, end to end on his own 4:30 song**: 8.2 -> 9.4 s at the written speed with +2 semitones, and 9.0 -> 11.7 s at 80 %. **At the
  written tuning nothing is built and this is never called**, so the common path is untouched -- 4.4 against 4.8 s at 80 % with no transpose,
  which is run-to-run spread on a build that does not reach this code.
- **The pitch is still exact**: +2, -2, +1, +5, -5 and +0.5 semitones land within **0.23 cents** on a sine of known pitch, and the length is
  unchanged to the sample -- which is what keeps every sync point and every offset describing the file.

**And this is still not the fault he reported**, which is the half worth keeping straight. He hears it at 100 % speed and the written tuning,
where no copy is built and this code never runs. The resampler was a real fault found while looking for his, it is fixed, and the mixer-rate
change above remains the best-founded suspect for what he is actually hearing.

## A Run Played At Two Speeds Is Two Runs

*"Habe hier nicht den ganzen Song gespielt, bzw. in der Mitte das Tempo von 90 % auf 100 % geaendert. Koennen wir das irgendwie darstellen in
der Auswertung? Was ich nicht gespielt habe, sollte nicht zaehlen und der Rest davor muesste auch nicht verloren sein."*

His run: **21.1 % over 1363 notes**, 344 strikes, 200 of them on a written note — and the strip shows the first two thirds red and the last
third green and yellow. One percentage over both, which is the average of a passage that did not work and one that did.

**Nothing before the change was ever lost, and that half needed no code.** `set_tempo_factor` spends the verdicts from the playhead FORWARD
(`forget_from`), and everything forward of the playhead is PENDING anyway — so the change is a no-op on what was already heard. The worry was
reasonable and the measurement says it is not happening.

**What was missing is that the two halves were added together.** `played.by_speed` splits the run by the speed each stretch was played at, and
the completion screen names them: `90 %: 8.4 % (34/405, bars 1-45)` over `100 %: 44.1 % (254/576, bars 46-80)`. Same rule as strikes-heard
beside notes-credited, one level further out.

- **The record is a map from song position to speed, last writer wins** (`_note_tempo_span`) — the same shape as `forget_from`, and for the
  same reason: changing the speed after a seek back spends what was recorded beyond that point exactly as it spends the verdicts beyond it.
  Pressing the key twice at one moment leaves one span, and a drill walking its ladder at a loop start leaves one however many rungs it climbs.
- **A section nobody reached is dropped rather than reported at zero**, the rule `Played.percent` already follows.
- **The strip ticks where the speed changed**, in the streak colour, because it is a caveat about the dots beside it rather than another reading
  of them — and the strip is where a run is read back. Drawn before the playhead, which is 2 px wide and would otherwise cover a tick set at the
  position the player is standing on.
- **`MAX_SPEED_LINES` is 4.** Two is the ordinary case; a dozen is somebody walking the key, and a dozen lines would push the completion block
  off the screen, which is the fault that overlay has been fixed for once already. The run log carries all of them (`tempo_sections`), beside
  `tempo_percent` — which is the speed at the END and, on a run that changed it, describes one half while being read as describing both.
- **`_scored_notes` is one reader.** The part-played score and the per-speed split asking the matcher separately is how two numbers on one
  screen come to disagree.

**And "what I did not play should not count" was already built and said nothing.** `played.py` scores the bars the microphone heard a strike
in — and with 344 strikes spread over the song nearly every bar qualified, so `worth_saying` was False and the line stayed off. That is the
rule working: he did not sit a section out, he played everywhere with a signal that was failing. Put to him, he said as much — the 90 % half is
the half he wants read apart, which is the split above and not a second rule about bars.

## The Speed Knob Also Changes Which File Is Playing

*"Ich habe gesehen, dass der Song irrtuemlich auf 90 % lief. Genau hier hatte ich die groessten Soundprobleme."*

That is not a coincidence waiting to be explained: **below 100 % the app does not play his recording at all.** It plays a WSOLA-stretched copy
built by `timestretch.build`; at 100 % and the written tuning nothing is built and the original file is handed to the mixer. So "the sound was
worst in the 90 % part" and "the 90 % part is the part that is not his file" are the same sentence.

**Measured on his own mix, and the measurement does NOT single out 90 %** — which is why this is written down as what it is rather than as a
diagnosis. One minute of Bon Jovi through the real `stretch`, the loudness envelope of the copy warped back onto the original's grid:

| speed | envelope RMS deviation | worst dip | over full scale | 16-22 kHz |
|---|---|---|---|---|
| **90 %** | **0.77 dB** | **-3.4 dB** | 0.000 % | **-1.6 dB** |
| 80 % | 0.60 dB | -2.4 dB | 0.000 % | -2.9 dB |
| 70 % | 0.91 dB | -3.7 dB | 0.000 % | -4.2 dB |
| 50 % | 1.09 dB | -7.6 dB | 0.000 % | -3.9 dB |

A real cost — the overlap-add wobbles the level by about a decibel and takes the top of the band down — and **80 % measures better than 90 % on
the envelope**, so nothing here says 90 % is where it breaks. What is established is that any speed under 100 % is a different file, which is
the first thing to check the next time the sound is reported bad: **read the speed on the footer before anything else.** Two of the three
"wesentlich schlechter" reports in this file could have been at a speed nobody had noticed, and the one before this is the player saying so
himself.

## Shift+C Became A Ladder

*"Koennen wir die Chordsgruppierung in der Hybrid view auch ein und ausschaltbar machen?"* — the other half of the switch split last session,
when the blocks were made permanent and `Shift+C` became the cards alone. Permanent was one step too far.

Three rungs on one key: **blocks -> grips and blocks -> nothing -> round again**. One value (`CHORD_OFF/BLOCKS/CARDS`), not two booleans: two
have four states, three of them meaningful and the fourth the bug that gets shipped — the reason `_tab_mode` is a property over `_view` and not
a flag of its own. `_chord_mode` and `_chord_marks` are properties over the rung.

- **It steps UP, not down.** From the default — the blocks, which is what ships — the FIRST press puts the grips up, which is what this key has
  meant since it existed. Stepping down would take the marking away on a press whose whole history is "show me more", and a key that does the
  opposite of what it used to is worse than a key nobody can find.
- **A stored `true` is the TOP of the ladder and a stored `false` is the MIDDLE rung.** `chord_view` was a bool while the blocks could not be
  switched off, so `False` meant the blocks alone and never nothing. Migrated as 2 and 1; read as 1 and 0 it would have taken the marking away
  from everyone who simply had the cards off, which is nearly everyone.
- **The settings row walks the same ladder through the same helper**, or the row and the key show different states and the screen whose whole
  job is saying what is set is the thing that lies.
- The test that matters is the third rung: with the chords off the board must come out **different from** the board with the blocks on, because
  "fewer pixels" is also what a block drawn in the wrong colour gives.

## One Keypress Switched The Gate's Automatic Off For Every Song, For Ever

*"Muesste sich das Gate nicht automatisch anpassen? Das haben wir doch umgebaut. Es stand nicht da, dass ich die Gitarre lauter machen
soll. Bedienerfehler?"*

Three faults and no operator error, and the run log settles all three.

- **The automatic was off, and a keypress had turned it off permanently.** His HUD read `Gate: -50 dB (X/C)`; `(X/C)` is the marker for
  "not automatic". `_take_gate_by_hand` ran on **every** press of X or C and wrote `auto_gate = False` into `settings.json` -- so one
  press, on the advice the app itself kept repeating before `gate_band` was fixed, switched the feature off across every song from then on.
  Four characters in brackets in the corner were the only tell. The cost on this run: `noise_gate_db -50 von Hand` against
  `gate_suggested_db -65`, and **`level_under_gate_percent 24`** -- a quarter of his audio discarded by a gate 15 dB above where the room
  puts it. X and C now stand the automatic down **for this song only**; the durable off switch is the settings screen, which is a row that
  SAYS what it is set to, and that is the whole reason that screen exists. A stored `False` is repaired once on load, under the same
  argument as the stored gate above the ceiling: a value only reachable through a bug cannot say that anybody chose it. The flag that makes
  it once is set by the settings row too, or a first-ever run that switches it off there would be undone on the next load.
- **"Turn the interface up" exists and the completion screen could not say it.** `_level_advice`'s first line is `if not self._playing:
  return ""` -- deliberately, because the tracked peak decays after the last note and it once reported a level fault that was not there. So
  the one screen where *"why was it 21 %"* gets asked was the one screen with no answer on it, while the run log beside it carried the four
  numbers that answer it. `pickhero/level.py` is that arithmetic, read by the log AND by the completion screen, so the two cannot grade one
  run differently -- with no new threshold: every bound is one the live advice already used. The numbers are printed whatever the verdict,
  **"fine" included**: ruling the input out is worth a line, and a verdict without its measurement is not checkable.
- **And the meter said "Signal" while showing the ROOM.** It reads `_signal_db_smooth`, which keeps moving after the song ends, so
  `Signal: -61 dB` on his completion screen was the room with nobody playing. **He read it as his playing level and so did I**, and told
  him his guitar was too quiet. The log says `level_loudest_db -15.9`, `level_median_playing_db -28.4`, `level_room_db -73.9` -- a healthy
  signal, 45 dB clear of its room. It says `Room:` now when the song is not running.

**The score itself was neither the level nor the gate.** Of 1363 written notes, **985 crossed the playhead before song 180 s with five
strikes heard in the whole stretch and nothing credited**; from 180 s on, 308 of 378 landed -- **81 %**. The 21.1 % is 81 % averaged with
three minutes of silence. The app's own `Played part` line says so (65.2 % over bars 41-153, the other 921 notes untouched) and is dragged
below the real figure by four stray strikes putting four unplayed bars in, which is the documented price of that rule.

**And `chord_of_2 0/192` is innocent**, which is worth writing down because it looks exactly like a rule that never fires: **176 of those
192 notes sit in bars he never played in.** A rate of zero over material nobody attempted is not a detection rate.

## A Diagnostic That Measured Its Own Pauses

The same log reads **`audio_clock_ratio 0.9325` -- a device losing 67.5 ms per second**, which would be ten times the worst drift this
project has ever measured. It is not real, and the control in the same log says so: `audio_clock_pulled_ms 73` with a worst error of
**39 ms**, `strike_delay_over_budget_percent 0`, `clock_ratio 1.0000`.

`_track_audio_clock` returns early while the song is paused, during the count-in, and on any frame an event owns the clocks -- and left
`_audio_clock_last_heard` standing over that return. The input device stays open the whole time, so the sample counter runs on while the
song clock does not, and **the first frame back charged the whole gap to the audio side and one frame to the song side.** Simulated: ten
seconds of pause inside two seconds of playing reports a ratio of **0.166**. His 0.9325 is about seven seconds of pauses and count-in over
a hundred seconds of playing, which is an ordinary run.

The baseline is dropped with the early return now, so a gap is not time that passed. **Sixth instance in this project of a tool measuring
itself**, after `analyze_ringing.py`, `check_ringing_rescue.py`, the four drift diagnostics, the `MIN_WINDOW_MS` sweep and the batched check
harness -- and the tell was the same every time: a control that disagrees. The test asserts both halves, because a fix that makes the
measurement blind is not a fix: a counter that really runs 5 % slow is still reported at 5 %.

## The Fix Guarded The Wrong Door

The next run read **`audio_clock_ratio 0.9238`** -- a device supposedly losing 76 ms a second -- on the build that carried the fix above. The
control in the same log disagrees exactly as it did before: `audio_clock_pulled_ms 21` over the whole run, worst error 29 ms against a 25 ms
slack, `strike_delay_median 410 / worst tenth 433` against a 580 ms budget, **0 % of strikes over budget**. A device losing 76 ms a second
would have the pull firing on every frame and `pulled_ms` in the tens of thousands.

**The clear was put inside `_track_audio_clock`, and `update()` returns above that call.** Two of them, in fact -- `if not self._playing`
(a pause, which is the commonest case there is) and the drill's breath -- so the baseline the fix exists to drop was never reached on either.
The chapter above says the fault was fixed and it was fixed in one of the three places it lives, which is the same shape as `shift_held`
reaching ten shortcuts and not the song list, and as the capability check that disagreed with the permission check on Born To Be My Baby.

**And the test went green on the broken code**, which is the part worth keeping. `TestTheClockRatioDoesNotMeasureItsOwnPauses` calls
`_track_audio_clock` by hand, so it exercised the guard and never the route the app takes to it. A test that drives the helper cannot see a
caller that does not call the helper -- the new ones drive the real `update()`.

- **The class is closed rather than the two instances.** `AUDIO_CLOCK_GAP_SLACK_MS` (50 ms): a frame in which the two clocks disagree about
  **the length of the frame** is not a reading of either, so it is counted as a gap and thrown away. The counter advances one callback block
  at a time (11.6 ms) while the song clock moves smoothly, and a device drifting 10 % is out by 1.7 ms on a 17 ms frame -- so nothing real is
  ever rejected, and any future early return, any frame the stall cap truncated, any stream restart fails the same comparison.
- **The two explicit clears stay as well**, because one is the correct fix and the other holds when something else gets it wrong. They go
  through `_pause_audio_clock`, so a fourth early return added later has one door to use.
- **The log says what the ratio is a ratio OF** -- how many seconds it was measured over and how many frames were skipped as gaps. A ratio
  built from four frames is not a reading, and thousands of gaps say something kept stopping the song clock.

## The Room Was Always The Last Five Seconds Before The Song, Which Is The Count-In

Two readings of one run, from the same function, a few seconds apart:

| | |
|---|---|
| the run log, written at the last bar | `level_room_db -27.4`, `input_hears_the_room yes`, `level_verdict room` |
| the completion screen, read afterwards | *"Input level was fine -- room -63 dB"* |

**Thirty-six decibels and an opposite verdict.** `_room_samples` was a rolling deque of 300 frames -- five seconds -- and the room was its
MEDIAN, so "the room" was whatever the last five seconds of not-playing audio happened to be. The stream opens when the count-in begins, so
on every run that is the end of the count-in: exactly the moment a player brushes a string, checks their sound, or lets the last attempt ring
out. Then the completion screen sat there collecting genuine silence and the same function answered -63.

- **The room is the QUIETEST contiguous stretch of the not-playing audio**, not the average of a stretch the player was not quiet for
  (`level.quietest_stretch`). A median WITHIN the stretch, so one frame of silence cannot define a room; chosen by that median rather than by
  a minimum, so a quiet frame inside a noisy stretch cannot win; searched every half stretch, so a quiet moment cannot fall between two
  windows and be missed.
- **The window is 15 s rather than 5**, so a count-in and a pause both have something to choose from.
- **It only ever comes DOWN within a run**, which is the rule the automatic gate already follows and now gets for free: a room that rose
  would raise the gate with it, and a gate that deletes a strike costs a note nothing downstream can recover, while one sitting under the
  room costs spurious onsets the confidence filter already throws away.
- **The log says what the number is a number of** -- the quietest 90 frames of however many were heard. A room measured over one count-in and
  a room measured over a pause as well are different measurements, and the value alone cannot say which.
- **It cost nothing on this run and that is luck, not design.** The suggested gate was `min(room + 6, MAX_GATE_DB)` and the ceiling won
  either way, so the gate landed on -50 with a false room and a true one. What it did produce is a verdict telling the player to check their
  interface on a run whose input was healthy (-8.4 dB loudest, -24.9 dB median, 45 dB clear of its real room) -- and the rule it fired is the
  one that exists to catch a laptop microphone, which is the most expensive wrong answer this screen can give.

## Every Frame Figure In This File Was Measured On The Sparsest Song In The Folder

*"Ja bitte, schau dir die Frames an."* His log: **`frame_ms_median 15.6`, `frames_over_budget_percent 34`**, `frame_interval_median 17.04`,
`frames_per_second_shown 58.7` -- against the **3.7 ms board and 4.5 ms sheet** written down two chapters up. A third of his frames miss their
refresh, and with vsync on a late frame is held for two.

Measured here, at 1920x1080, five repeats a condition because the spread on this box is over a millisecond:

| song | notes | board, chords off | board, blocks | sheet, chords off | sheet, blocks |
|---|---|---|---|---|---|
| Californication | 2714 | 6.3 | **9.0** | 12.5 | **15.2** |
| Godsmack, "Awake" | 2561 | 4.3 | 5.4 | 6.7 | 8.4 |
| Bon Jovi | 746 | 3.4 | 4.8 | 5.9 | 6.6 |
| **Thunder, lead** | **167** | **2.3** | **2.6** | **3.3** | **3.4** |

**The sheet costs about twice the board on a dense song, and his 15.6 is where a sheet with the blocks on sits.** Every figure this file
records for either view -- the 3.7 and 4.5 of the HUD cleanup, the 2.5-2.7 and 3.5-3.8 of the chord split -- came off **Thunder's lead, 167
notes**: the sparsest track in the folder, and the bottom row above says it is the one song where none of this is visible.

**So the claim that making the marking always-on cost nothing is false.** *"The frame is unchanged: 2.5-2.7 ms on the board and 3.5-3.8 on the
sheet at 1920x1080, either way"* -- true of Thunder, and **+0.8 to +2.7 ms** on every song that strums. The control could not show the effect,
which is this project's recurring fault in the one place it had just promised a measurement.

### What was actually wrong, and what is merely expensive

- **`shape_of` ran 22 to 64 times a FRAME**, in both block paths, against a promise in `shapes_in`'s own docstring: *"built once per song...
  this walks every note in the piece, which is exactly the kind of loop this project has already had to move out of a frame three times."*
  Harmless while the blocks were off by default; a permanent per-frame cost from the moment the marking became always-on. `_chord_shape_at`
  is that answer, built where `_chord_shapes` and `_chord_names` already are. **Exactly 64.0 -> 0.0 calls a frame on the sheet, worth 0.78 ms**
  -- and the frame's own run-to-run spread here is larger than that, so it is asserted as a COUNT and **not** claimed as a frame-time win.
- **It also made three readers agree, which is the better reason to keep it.** The grip cards come off `_chord_shapes`, built from the written
  timeline; the blocks re-derived from the FILTERED notes on screen. So a muted string could put a different name on the block from the one on
  the card beside it. One map now answers all three.
- **Two suspects were measured and are innocent**, which is half of what profiling is for. The block surface cache runs at **100 % hits**
  (0.01-0.03 ms a frame, 3-9 distinct widths against a 64-entry cache) -- so the `_BLOCK_CACHE_MAX` wholesale clear I went looking for does
  not happen. And the chord names cost 41 blits a frame on the sheet, which is nothing.
- **What is left is the blits, and that is the feature rather than a fault.** The sheet issues **1900-2000 blits a frame** on a dense song
  against the board's 640-710, and an SRCALPHA block spanning the strings is a large alpha-blended area. The sheet draws only 35 % more notes
  than the board (111 against 82) and costs twice as much, so the cost is the ROWS -- a full-width board, twelve string lines and the bar lines,
  per visible row.

### And the hypothesis this file left open is dead

*"One run settles it and it has not been done: NB1, this build, the interface plugged in, the guitar heard, D."* **This is that run**, and the
answer is no. Rendered with every note behind the playhead judged and with none:

| | verdicts off | verdicts on |
|---|---|---|
| board | 10.68 ms | 9.95 |
| sheet | 15.57 | 15.87 |

Inside the noise, both views. So *"those two are the only runs where the guitar was audible"* joins the build and the laptop as an explanation
that did not survive being measured -- the third one for this number. What separates his 15.6 from this file's 4.5 is **which view, on which
song, with which rung of `Shift+C`** -- and the log could not say any of the three.

**So the log says what it was drawing** (`frames_drawing`: the view, the chord rung, the window size). These times are mostly fill and blit, so
they scale with the pixels, and `frame_ms_median 15.6` is a sheet working exactly as designed OR a board in trouble. Same rule as the practice
speed beside a take and the suggested gate beside the percentage of audio it discarded: a number is only readable next to what it is a number of.

## A Recording That Runs Out Sent The Song Back To Bar One

*"Wenn ich 2 Tabs kombiniere, laeuft das Lied am Ende durch und startet wieder von Anfang."*

**The merge is innocent and his own run log names the real thing in two lines.** `merge_by_bar` takes the bar grid, the tempo and the
duration from the PRIMARY, so a merged song is exactly as long as the track it leads with -- and `Timeline` sorts, so nothing about the note
order changes either. What the log says instead:

| | |
|---|---|
| `song_ms` | **544238** -- the tab is 9:04 |
| `mp3_sync_covers` | 3-513s of 544s |
| `mp3_snaps` | **1** |
| `mp3_worst_pull_ms` | **493299** |

**A 493-second pull on a 544-second song.** The recording ends around 8:50 and the written piece runs to 9:04, so for the last fourteen
seconds there is a song and no recording -- and on the one frame where that changes, the picture jumped back to the beginning.

`pygame.mixer.music.get_pos()` goes to **-1** the instant the file finishes. `Mp3Player._playing` is still True, because it is only cleared
inside `update()`, which `PlayingScreen.update` calls **after** it pulls the picture. So between the two, `_mp3_leads()` says the recording
is the clock and `position_ms()` -- which falls back to `_origin_ms` whenever the mixer has nothing to say -- answers with **where the
current `play()` started**. One frame of believing both, and `_follow_recording` snapped the song there:

```
_playback_ms  500000  ->  3000        # reproduced in the suite, on the unfixed code
```

- **A frame the mixer has nothing to say about is not a reading, so it moves nothing.** `heard_ms()` is the position or **None**, and
  `_follow_recording` returns on None. `position_ms()` keeps its old answer, because a drift check does want a number -- the two callers
  want different things and were sharing one.
- **Exactly the rule `AUDIO_CLOCK_GAP_SLACK_MS` already applies to the input clock**, and the third time in this file that a diagnostic or a
  correction was fed a fallback value and treated it as a measurement.
- **`_mp3_leads()` was not the place.** It asks `player.playing`, which is true and will be false next frame; the fault is that the ANSWER
  was a lie, not that the question was asked.
- **The log says when the recording ran out** (`mp3_ran_out`), because a backing track that stops while the song plays on is
  indistinguishable from one that broke -- and "the tab is as long as it is WRITTEN" means an outro the guitar sits out leaves exactly this
  state. It is how the November Rain log would have named this in one line.
- The control is in the same class: a recording the mixer IS playing still pulls the picture, and the three earlier pull tests are unchanged.

## One Tempo For A Song That Has Twelve

*"Beim Song im Anhang passt das Tempo in der Hybrid View nicht. In den Takten 34-45 usw. faehrt der Progress-Bar innerhalb eines Taktes mal
langsamer und mal schneller. Das heisst kuerzere Noten und Pausen und laengere Noten koennen dieselbe Breite haben."*

Every word of that is a reading of one line. `lay_out` computed its spacing from `timeline.metadata.tempo` -- **the header tempo, once, for
the whole piece** -- while "November Rain" is written at a header 70 and PLAYS at twelve tempos between 70 and 91 BPM. So a crotchet was
`QUARTER_HEADS` heads wide only where the music really ran at 70, and an eighth came out:

| real tempo | an eighth is | in heads | against the 1.18 floor |
|---|---|---|---|
| 70 BPM (bar 1) | 429 ms | **1.30** | proportional |
| 76 BPM (bar 42) | 395 ms | **1.20** | proportional |
| **78 BPM (bar 34)** | **385 ms** | **1.17** | **floored** |
| 91 BPM (bar 142) | 330 ms | 1.00 | floored |

**The eighth note straddles `MIN_GAP_HEADS` at 77 BPM.** Bar 42 drew its eighths proportionally and bar 34 -- the same written rhythm, eight
bars away -- floored them to a sixteenth's width. Within one bar the floor then made a 197 ms sixteenth as wide as a 395 ms eighth, and the
playhead crossed that width in half the time. Which is what he was watching.

- **A note VALUE is the same width wherever it is written.** `quarter_ms(bar, fallback)` reads the bar's own length divided by the crotchets
  in it, so `per_ms` is per bar. `CLAUDE.md`'s own rule finally reaches this module: *"GP files can have tempo changes per measure. Track
  cumulative time, don't assume constant BPM."*
- **The bar's SIGNATURE, not a quarter of its length.** 3/4 and 6/8 are the same length of time and different music; six eighths really are
  three crotchets, and both come out at 500 ms where "a quarter of the bar" would say 375.
- **Measured on the song that reported it**: floored gaps on his rhythm track **205 of 466 -> 86**, and the worst speed ratio inside a bar
  **2.36x -> 1.82x**. The lead track goes 393 -> 319 and 4.72x -> 3.63x.
- **The cost is named**: 1.97 -> 1.87 bars a row on that track, because the fast sections are now drawn at their true width. No row became
  crowded.
- **Every song to hand lays out bit-identically**, Godsmack's seven bar lengths included -- its header tempo is close enough that no gap
  crossed the floor. That control is what says the change is a repair and not a re-design.
- **What was LEFT was written up here as the design and was not.** A sixteenth still got a floored width, so the playhead still ran 1.82x
  faster through one -- and the conclusion drawn was that parting them proportionally would cost bars a row and so was not something to move
  without being asked. The second half was right and the first was not his to accept: he came back with a screenshot of exactly that, and
  asking him first would have saved the round. See the chapter below.

## The Powerchord Was Detected Perfectly And Arrived 200 ms Early

*"Bei diesem Lied werden die Powerchords 1/3/3/0/0/0 nur extrem selten erkannt."* Scorpions, "Still Loving You". **It is not the shape and
it is not the detection.** Every one of the four 1/3/3 chords in that take came back at the RIGHT pitch at confidence 0.99-1.00. Sorted by
how far the strike landed from the written note, every three-string chord in the run:

| strike vs the written note | shape | green |
|---|---|---|
| -100.7 ms | 3/5/5 | **3/3** |
| -110.0 | 6/8/8 | 3/3 |
| -117.2 | 3/5/5 | 3/3 |
| -130.1 | 3/5/5 | 3/3 |
| -145.7 | 3/5/5 | 3/3 |
| -146.1 | 6/8/8 | 3/3 |
| **-156.3** | **1/3/3** | **0/3** |
| -164.4 | 3/5/5 | **0/3** |
| -170.1 | 1/3/3 | 0/3 |
| -171.7 | 5/7/7 | 0/3 |
| -204.2 | 1/3/3 | 0/3 |
| -228.3 | 1/3/3 | 0/3 |

**The line is at exactly -150 ms, which is `hit_window_ms`.** A 3/5/5 at -164 is as red as a 1/3/3 at -170; the four 1/3/3 chords simply
happen to be the ones he played earliest. `chord_of_3 18/36 50%` is that table.

- **Every chord strike in the take is EARLY**, -100 to -228 ms, where single notes sit at a median of -76. Seventy milliseconds of it is
  systematic and it is the whole difference between green and red.
- **And `K` cannot see any of it.** Every one of those strikes is flagged `subharm 1` -- a strum's common period folded up from below the
  guitar's range, which is what a power chord gives monophonic YIN -- and `_times_its_own_strike` rightly refuses a strike that did not
  sound the note's own written pitch. So the timing offset is fitted on single notes alone (-76) while the chords sit 65 ms past it, and the
  one key that sets an offset is blind to the population that needs it. **That is a measured hole, not a fix**: whether a strum's onset
  genuinely leads the beat, or whether this is one take of one player, needs more than one song, and this project does not ship a threshold
  it cannot re-fit.
- **What he can press today is `G`** -- the hit window. At 200 ms, ten of the twelve rows above land.
- **`chord_windows_judged 6` against `windows_dropped_short 261`** says the verifier is absent on this song too, so nothing downstream could
  have rescued them either.

## A Floor Per GAP Equalises The Notes It Is There To Part

*"Hier ändert sich bspw. im Takt im Anhangsbild noch immer die Geschwindigkeit des Balkens innerhalb einem Takt. Es müssten aber manche Töne
breiter sein. Niemand sagt, dass jeder Takt gleich viel Platz in der Breite haben muss."*

Reading the tempo per bar stopped a note value changing width from one bar to the NEXT. It did nothing about the second half, and the player
found it in one screenshot. Bar 38 of his November Rain, 4/4 at 78 BPM, at a 50 px head — the clean-guitar track he was actually looking at:

| | | | | | | | | | | |
|---|---|---|---|---|---|---|---|---|---|---|
| gap | 385 | 192 | 192 | 385 | 385 | 385 | 192 | 192 | 385 | 385 ms |
| proportional | 65 | 33 | 33 | 65 | 65 | 65 | 33 | 33 | 65 | 65 px |
| **drawn** | **65** | **59** | **59** | **65** | **65** | **65** | **59** | **59** | **65** | **65 px** |

**An eighth and a sixteenth 10 % apart for twice the duration**, so the playhead crossed the sixteenths **1.82x** faster than the eighths
beside them. `_widths` applied `MIN_GAP_HEADS` gap by gap, which is the one operation that flattens exactly the difference the floor exists to
protect: the short gap is lifted to the floor and the long one is left where it was.

- **The whole BAR is stretched instead**, until its shortest gap clears the floor, so every gap keeps its exact ratio and the playhead runs at
  one speed from bar line to bar line. Bar 38 comes out 118 against 59 — a true 2:1 — and grows from **626 px to 944 px**, which is the price
  he granted in the same sentence.
- **The stretch is `MIN_GAP_HEADS / QUARTER_HEADS x (crotchet / gap)` and is independent of the head size** — 0.91 for an eighth (nothing to
  do), 1.82 for a sixteenth, 2.72 for a triplet sixteenth, 3.63 for a thirty-second. That is what keeps `+`/`-` the lever for bars per row: the
  SHAPE of a bar is the same at every zoom and only its pixels change, so a smaller head still buys back the width this spends. Asserted, not
  reasoned.
- **`MAX_BAR_STRETCH` is 2.0 and it sits on a plateau.** Swept over 23 guitar tracks of 9 songs:

| cap | 1.82 | 1.9 | **2.0** | 2.2 | 2.5 | 2.72 |
|---|---|---|---|---|---|---|
| bars whose speed still varies >5 % | 47 | 47 | **47** | 46 | 46 | 25 |
| rows a single bar overflows | 5 | 6 | **6** | 25 | 55 | 55 |

  **Past 2.0 a bar wider than a whole line has to be SQUEEZED**, heads touch and the row is `crowded` — a worse picture than a bar whose
  playhead speed varies — and it buys one bar in nineteen hundred rows. Total rows are **identical at every cap**, so the cap costs no page
  turns whatsoever; everything below is the cost of the stretch itself.
- **What it is worth, over those 23 tracks: bars whose playhead speed varies by more than 5 % inside the bar, 719 → 47**, crowded rows 5 → 6,
  and **+11 % of rows** (1686 → 1879). The 47 that remain hold thirty-seconds or faster, where no stretch under the cap can part them — honest,
  and the row says so where it overflows.
- **On his own track, at his own 1280 window, the cost is zero at the size the view opens at:**

| zoom | head | bars a row | worst speed ratio in a bar |
|---|---|---|---|
| 0.50 | 29 px | 2.97 → 2.87 | 1.82 → **1.00** |
| 0.60 | 35 px | 2.87 → 2.66 | 1.82 → **1.00** |
| 0.70 | 41 px | 1.99 → **1.99** | 1.82 → **1.00** |
| 0.85 | 49 px | 1.97 → 1.77 | 1.82 → **1.00** |
| **1.00** | **58 px** | **1.00 → 1.00** | **1.82 → 1.00** |

- **A bar of ONE note value costs nothing, and that is the control the change rests on.** Where every gap is equal both rules give the
  identical width, so a run of sixteenths is unchanged to the pixel and `test_a_sixteenth_run_is_evenly_spaced` never moved. The whole effect
  lives in MIXED bars, which is where the complaint was.
- **The cap is also what keeps a degenerate bar drawable.** Two onsets a fraction of a millisecond apart really occur — three bars of that
  song's lead track have them — and without a bound they ask for a stretch of **10^13**. Past the cap a gap is floored individually, exactly as
  every gap used to be, so two heads can still never overlap however pathological the bar.
- **What was NOT built, and the reason is that it does not answer him.** Every engraver (Gourlay, Lilypond, MuseScore) spaces by a CONCAVE
  function of duration — a crotchet about twice a sixteenth rather than four times — which would cost a third of the width this does. It also
  leaves the playhead running at two speeds inside a bar by construction, which is the thing being reported. A compromise that keeps the fault
  is not a fix.

### And Then One Bar Owned A Whole Line

*"Es funktioniert, aber nun ist ab und zu nur noch ein Takt in einer ganzen Zeile, obwohl die Köpfe schmaler gemacht werden könnten und 2 Takte
Platz hätten."*

He is right twice over, and the first measurement of the change had missed it by reporting a mean. Counted properly over 17 guitar tracks of
7 songs at his own 1920 window:

| | rows holding ONE bar | rows in all |
|---|---|---|
| the floor, gap by gap | **22 of 1245** | 1245 |
| **proportional, as shipped** | **362 of 1418** | 1418 |

Godsmack's rhythm track goes from 0 one-bar rows to **82 of 110**. The mean (1.25 bars a row) hid it; the count does not.

**And the arithmetic says there is no lever inside the spacing.** With a bar's gaps in exact proportion its width is

    (bar duration / its shortest gap) x MIN_GAP_HEADS heads

so a 4/4 bar costs **16 x 1.18 heads the moment it contains ONE sixteenth**, whether it holds two notes or sixteen. At a 58 px head that is
1095 px, and two of them do not fit a 1786 px line. Every candidate between "stretch the bar" and "do not" was measured and all of them are
nothing:

| | one-bar rows | bars whose speed still varies |
|---|---|---|
| floor, gap by gap | 22 | 504 of 2608 |
| **cap the bar at half a line** | **320** | **475** |
| cap it at 0.40 of a line | 138 | 495 |
| floor only pairs on the SAME string | 334 | 0 |
| proportional (shipped) | 362 | 47 |

A partial stretch leaves the short gaps sitting on the floor, so the bar is **just as wide AND the speed varies again** — the cap buys nothing
in either direction. And flooring only same-string pairs (the board's own rule: notes in different lanes can never collide) saves no width
either, because a sixteenth run is on one string anyway.

**So the head is the only lever, and it does not have to be square — which is exactly what he said.** The scrolling board has squeezed a head
sideways for months, keeping the lane's full height to buy look-ahead. Here the two questions are simply asked of different things:

- **how TALL** a head may be is the VERTICAL room — two rows on the window, which is what `+`/`-` moves;
- **how WIDE** it may be is the MUSIC — the largest width at which a bar still shares a line with the bar after it.

`sheet.bar_units` measures every bar at a head of one pixel (every width in `lay_out` is linear in the head, which is what makes this
arithmetic rather than a search) and `head_width_for` divides the line by the pair at `PAIR_PERCENTILE`.

- **Measured over those 17 tracks: one-bar rows 362 -> 141, and the whole song comes out in 1224 rows against 1418** — fewer page turns than
  the 1245 of the floor rule it replaced. Californication's rhythm track goes 36 one-bar rows of 82 to **0 of 51**; Godsmack's 82 of 110 to
  **15 of 73**.
- **Nine of the seventeen keep the full 58 px head** and are bit-for-bit what they were. That is the control: a song that already fits is never
  narrowed.
- **`PAIR_PERCENTILE` is 0.90 and there is no plateau to hide behind**, so the sweep is written down rather than a number asserted:

| percentile | 0.80 | 0.85 | **0.90** | 0.95 | 1.00 |
|---|---|---|---|---|---|
| head width across the set | 47-58 | 47-58 | **45-58** | 41-58 | **30-58** |
| rows holding one bar | 198 | 173 | **125** | 80 | 6 |

  **1.00 lets the song's single densest bar set the head for the whole piece**, which is the pathology `MAX_BAR_STRETCH` exists to refuse one
  level down — one 32nd run and every note in the song is drawn at 30 px. 0.90 is the most music that can vote without one bar owning the
  answer.
- **The note is as TALL as it ever was**, which is the regression this could have shipped: handing the narrow number to `row_height` would have
  shrunk the music vertically too, and that is the one thing it exists not to do. A test pins the row pitch against the TALL head.
- **The fret number is sized and centred on the head's own WIDTH now.** `radius = head / 2` was both, so a digit centred at `x + head/2` would
  have sat outside a narrow head — and `_draw_sheet_row` **silently skips** a number wider than its head, so this would have quietly stopped
  saying which fret to press. Measured on the player's own songs at the narrowed head: **0 of 3625 numbers dropped**, worst label 44 px in a
  45 px head. It is the SONG's head width, never the row's narrowest note: a number that is one size on one row and another on the next is this
  display's one standing rule broken.
- **The layout costs 16 ms more** (`bar_units` walks the song a second time) on top of `lay_out`'s 38 ms, once per song, size and filter —
  never in a frame. The frame itself is unchanged at 5.1 ms median on Californication's rhythm track at 1920x1080.

## Coming Back From A Pause, On The Beat

*"Nach Pause beim wieder Anlaufen 3 Noten zurück und 1 Sekunde einzählen. Wenn ich die Noten neu spiele überschreibt es sie und sonst gilt
der alte Wert."*

**It makes an accidental finding deliberate, and that is the honest reason to build it.** The chapter above measured what his pause really
does: the re-anchor accounted for exactly the 2.56 s he stood still and corrected **nothing** — what changed between a passage scoring 0 of 48
and the same shapes scoring 12 of 12 three seconds later is that he came back in on the beat. The app was never recovering. This is that
recovery given a mechanism instead of being left to chance.

- **Three STROKES, not three written notes.** A drop-tuning power chord is three written notes on one stroke, so three notes back is a third
  of a second and three strokes back is about a second of music — which is what a player means. `PAUSE_REWIND_ONSETS` counts distinct onsets,
  and only among the notes the SCREEN shows: a note a fret filter hides is not one of the three anybody is counting back.
- **It lands `PAUSE_REWIND_LEAD_MS` (250) BEFORE that onset, and the number is measured rather than felt.** Landing on the onset puts the note
  due the instant the countdown ends — and this player's own strikes run 13 to 90 ms ahead of the written note, so the first one would be
  struck while the picture was still held, where strikes are **dropped**. A quarter of a second clears the hit window and gives the hand a
  moving target to come in on. The test asserts the room, not the constant.
- **Silent, one second, and it is the loop's own breath.** `_hold_breath` took a constant and now takes the length; everything else was already
  right there — the picture holds, the recording is suspended, both audio queues are drained, the clock is paused and the anchor is re-armed on
  release. No clicks: a count-in worth hearing is counted in BEATS, and one second at 170 BPM is 2.8 of them, which is not a bar anybody can
  count.
- **Bester gilt, which is what makes it safe to do on EVERY pause.** The rewound notes go PENDING like any replayed stretch, so a new strike can
  credit them — but their old verdict is remembered as a floor (`forget_from(floor_until_ms=...)`), and `_record_match`, the one place a verdict
  is written, refuses to record a worse one. Replay them better and the better verdict stands; replay them worse, or not at all, and the old one
  does. Without that the feature is a trap: he pauses for a reason that has nothing to do with those three chords, comes back in sloppily, and
  **loses three notes he had already played right.**
- **The floor stops at the pause position.** Nothing beyond it has been played in this pass. A floor that ran to the end of the song would
  quietly stop a drill from ever scoring a pass worse than the one before it — and `drill.count` reads exactly those verdicts. A plain
  `forget_from` (a loop turn, a tempo change) clears any floor it finds, so the two cannot leak into each other.
- **A position the player CHOSE is left alone.** `take_passage` lands a marked passage paused at the loop start, so rewinding three strokes out
  of it on the next SPACE would be one key undoing the key before it. `seek` sets `_position_chosen`, and a STRIKE spends it — see the section below. Same for the
  count-in, for a song with fewer than three strokes behind the playhead, and for a live loop whose start is already past the target — there the
  loop would drag it back on the next frame anyway, which is a key that looks broken.
- **The verdict it REPORTS is the one it recorded.** `_mark_missed_notes` proposed MISS and appended a `MatchResult` saying MISS; with a floor
  the recorded verdict can be better than the proposal, and the colour that flashes on screen has to agree with the colour that stays. Two
  readings of one verdict is how a note comes to flash red and then sit there green.
- **The one cost, named rather than hidden: every resume now SEEKS the recording.** Unsuspending resumes it where it stood, which is the position
  the song just gave back, so a rewind has to seek — and a seek decodes the file up to that point, which is the mechanism this project has
  already paid seconds of frozen picture for. On the player's own logs `mp3_worst_seek_ms` reads 0, so it is cheap there; the run log counts
  `pause_rewinds` beside it, because a run that gave twenty stretches back is a run whose score is the best of several attempts at them.
- **And the countdown had to be let out of the drill's line.** It was drawn inside `self._drill.line()` and behind `self._loop_enabled`, so a
  pause rewind would have stood the picture still for a second with **nothing on screen saying why** — which is what a frozen app looks like, and
  the fifth time in this file. It is its own line when there is no loop to hang it off, and a test renders the frame with and without the hold
  and requires them to differ.

### The Chosen Spot Was Spent By The Clock, One Frame After The Arrow Key

*"Wenn ich mit den Pfeiltasten wohin fahre im Song und dann 2x hintereinander Pause klicke, dann springt es automatisch weiter zurueck. Wenn
ich mit Maus oder Pfeiltasten wohin gefahren bin, dann darf die Pause keinen Sprung ausloesen, ausser ich haette dazwischen Noten gespielt."*

**The protection existed and lasted one frame.** `seek` sets `_position_chosen` and one line in the clock advance cleared it again as soon as
the song had run on — with a comment giving the reason, which was a real one: *"an arrow key while PLAYING would switch the rewind off for the
rest of the song."* True, and it made the flag worth nothing in the commonest case there is:

| | |
|---|---|
| arrow key, or a click on the strip | `_position_chosen = True` |
| the next frame, 17 ms later | `False` |
| SPACE, SPACE | rewinds off the spot that was just chosen |

- **The second half of his sentence is the better rule, and it is his: playing ON is not evidence that anything was PLAYED.** The flag means
  "chose this spot and has not played since", so the thing that spends it is a **strike** — the microphone heard a stroke, which is the same
  signal `played.py` already uses for which bars were played. One line, where `_session_strikes` is counted.
- **A resume is not playing either**, so `_rewind_for_pause` no longer spends it: seek, resume, play nothing, pause, resume — and the player
  has still not left the spot they chose. One owner clears the flag instead of two.
- **With audio off the clock still answers, exactly as before.** Nothing can ever say whether a note was played there, and left unspent one
  arrow key really would switch the rewind off for the rest of the song — which is the fault the clearing was written for, and it is still
  real where nothing is heard. Two states, no new constant.
- **The mouse needed nothing.** A click or a right-drag on the strip goes through `seek`, so it is covered by being a seek — the one door
  this already had.
- **A test had to be inverted**, which is how a rule change shows up as work rather than as a surprise months later:
  `test_and_the_pause_after_that_one_does_rewind` asserted that the second call rewinds, i.e. the flag spent by one resume. It is
  `test_and_a_resume_does_not_spend_it` now.
- **And two of my own new fixtures were vacuous, for a reason worth recording.** `_apply_audio_anchor` **drains both audio queues** on the
  frame after a resume or a seek, deliberately — strikes stamped while the clocks were disagreeing belong to no moment in the song. A test
  that queues its strike into that frame proves nothing either way, and one of the two was the control that a contour reading is not a
  strike. Seven of the eight tests fail on the unfixed code; the eighth is the control that the rewind still works once something has been
  played.

**What this does NOT do, said out loud because the temptation is obvious:** it does not fix the ±150 ms the chapter above measured. It gives him
a clean entry after a pause and nothing else; the wander within a passage is still unexplained, and whether it is his timing or a sync map with
no point between 72 and 113 s is still the open question there.

### And The Recording Played Through The Hold

*"Da hat was nicht geklappt. Nach der Pause bin ich um 1 Sek. versetzt und Bild und Ton sind nicht mehr Sync."* The number names the fault:
**1 second is exactly the countdown.**

`_update_mp3` runs on every frame of the hold -- the breath branch calls it deliberately, so a stretched copy that lands during a pause is
still swapped in -- and it ends with `if self._mp3_player.suspended: set_suspended(False)`. The gate in front of that is `_mp3_plays()`, which
asked **`self._playing`**, and `self._playing` is True right through a breath: the song is playing, only the clock is held. So `_hold_breath`
suspended the recording and the very next frame lifted it, and it played the whole second out against a picture that was not moving.

Then the pull put it back the slow way. One second is UNDER `SYNC_SNAP_MS` (1.5 s), so nothing snaps: `_follow_recording` creeps at
`SYNC_PULL_FRACTION` (then 5 % of real time, now 15 %), which is **twenty seconds of visible desync** for one press of the space bar -- seven
at today's value.

- **`_song_still()` is the one predicate**: paused, or holding its breath. Both are the picture standing still, and the recording cannot tell
  them apart and must not -- which `_mp3_plays`'s own docstring had already said in as many words (*"Pausing has to mean silence for both
  backings or neither"*) about the half it could express.
- **`_mp3_paused_only` had to learn it too**, or `_update_mp3` takes the other branch and `pause()`s the recording -- which STOPS it, so coming
  back is a `play(start=)` and a re-decode of the file, at every loop turn. That is the cost `set_suspended` exists to avoid.
- **It was in the LOOP breath from the day that shipped**, and that is the half worth keeping: the chapter above wrote *"three things, all of
  which wait mode already does: the picture holds, the backing is held, nothing is matched"* -- and the backing was not held. Nobody had looped
  a song with a recording loaded, so a 1.5 s version of this had been sitting there unreported. `test_the_loop_breath_had_the_same_fault`
  drives the real loop turn and fails on the old code, which is what says it was never mine alone.
- **The MIDI backing was always fine** and for a reason that does not generalise: `update()` returns before the loop that plays its events, so
  it needs no gate. The mixer has its own clock in the sound card, which is the whole difference -- the same asymmetry as every other sync
  chapter in this file.
- **A rewind really does seek the recording**, asserted now rather than reasoned, and the old test that said resuming never seeks says why it
  still holds: its fixture has one note, so there is nothing to rewind into.

## A Transport Key Counted In Notes, Where The Player Counts In Bars

*"Beim pausieren und fortsetzen, springen wir 3 Töne zurück. Wenn dazwischen leere Takte sind, dann macht das keinen Sinn. Spring max. einen
Takt zurück und wenn es geht mind. 3 Töne. Beim Vorspringen mit e -> Gehe bis auf einen Takt zum nächsten Ton. Beim Vorspringen am Ende vom Song
mit e -> Spring einfach zum Songende, wenn nichts mehr kommt."*

Three complaints, one cause: **both keys measured a distance in a unit the music does not use.** The pause rewind counted three ONSETS and `E`
counted three SECONDS, and a bar is what a player counts in -- which is why `LEFT`/`RIGHT` grew `Shift` to snap to a bar line two chapters
earlier, and why the weakest-section line names bars rather than milliseconds.

### Three onsets back can be two and a half minutes

Measured over all 28 tracks of the six songs to hand, taking every onset in turn as a plausible pause point:

| | |
|---|---|
| worst rewind, as shipped | **154.9 s** (Bon Jovi, "Born To Be My Baby", distortion guitar) |
| worst rewind, capped at a bar | **3.9 s** |
| median worst per track | 16.1 s -> **2.1 s** |
| pause points the cap shortens at all | **1276 of 12536 -- 10 %** |
| pause points it refuses outright | 197 -- 2 % |

**Ninety per cent of pauses are unchanged**, which is the control this rests on: on dense material three onsets are inside the bar anyway, and
`TestThreeStrokesBack` -- whose fixture is four onsets a bar -- does not move a millisecond. The ten per cent are the pauses that straddle a
rest, and there the old rule gave back a section the player had not been playing. Giving two and a half minutes back is not giving a passage
back, it is losing your place.

- **The bar is a CAP and three onsets is the AIM.** The earliest onset still inside the cap wins, so the landing is always ON a note rather
  than in a hole -- which is the half of the complaint that a plain time floor would not have fixed. One stroke inside the bar is one stroke
  back, not three.
- **No stroke in the bar at all means no rewind and no countdown.** That is a pause inside a rest: there is nothing to count into, and a
  picture standing still for a second with nothing to come in on is the frozen-app look this file has now shipped five times.
- **The cap is read off the BAR, not from the tempo**, so it follows a time signature change -- 3/4 and 6/8 at one tempo are the same length of
  time and a different piece of music, and `MeasureInfo` has carried `beats`/`beat_type` since the engraver needed them.
- **The lead-in may step past the cap.** `PAUSE_REWIND_LEAD_MS` is 250 ms and a quarter of a second is not music; clamped to the cap, an onset
  sitting exactly on the bar line would be due the instant the countdown ends, which is the thing that constant was measured to prevent. So the
  cap chooses which onsets are REACHABLE and the hard floor is still only the loop start and zero.
- **A tab with no measure info rewinds exactly as it always did.** A key that silently does nothing is worse than one that does less -- the same
  fallback the arrow keys' bar snap has, and the one test in that class which passes on the unfixed code.

### E lands on a bar line, which is a point you can count from

`GAP_LEAD_IN_MS` was 3 s and is now the bar line of the bar BEFORE the next note -- so a note on a bar line gets one whole bar and a note
mid-bar gets between one and two. **The number it replaces was not wrong, it was unreadable**: three seconds lands mid-bar at a tidy number of
milliseconds, and there is nothing there to count.

**And the first version made a fast song WORSE, which was named at the time and is now fixed.** One bar at 130 BPM is 1.8 s against the old
constant's 3.0 -- less time to get the hand to the fret, bought in exchange for landing somewhere countable. Put to the player with that
number: *"Ja, mach den zweiten Taktstrich bei unter 3 s"*. So where one bar does not clear `GAP_LEAD_IN_MS`, E steps back one more bar line:

| song | bar | one step | **as it ships** |
|---|---|---|---|
| 4 Non Blondes, "What's Up" (65 BPM) | 3.69 s | 3.7-6.9 s | **3.7-6.9 s** |
| Thunder, "Love Walked In" (78) | 3.08 s | 3.1-3.8 s | **3.1-3.8 s** |
| Godsmack, "Awake" (110) | 2.14 s | 2.1-2.2 s | **4.3-4.4 s** |
| **Kid Rock, "Rock On" (112)** | **1.61 s** | **1.6-2.9 s** | **3.2-4.6 s** |
| Bon Jovi, "I'd Die For You" (132) | 1.82 s | 1.8-3.4 s | **3.2-4.8 s** |

**All 35 long rests across the six songs now clear 3 s, and the two slow songs are bit-for-bit unchanged.** That second half is the control:
a bar that already clears the floor is never given a second one, so this is a repair of the fast case rather than a re-design.

- **One extra step, never a loop**, and the measurement is why rather than taste: the fastest song to hand has 1.61 s bars and one step
  reaches 3.2 s, so **nothing on this material needs a third** -- a loop would be fitted against no case at all. And three bars of counting
  is the player sitting idle rather than reading ahead. A test pins it at a 1000 ms bar, where two bars is STILL under 3 s and it stops
  anyway.
- **It is the same one reader**, so the rest-ahead test and the HUD line moved with it for free -- and that is asserted at the new landing
  point rather than inferred: standing exactly where the key would put you, the line stops offering it and the key stops moving.

- **One reader for the whole rule** (`_lead_in_to`), because three things want the answer: where `E` lands, whether a rest is still worth
  jumping to at all, and whether the HUD should offer the key. The second is not optional -- a bar at 50 BPM is 4.8 s where the constant was 3,
  so a test that did not move with it would have `E` jumping BACKWARDS. That is asserted directly, at the 16-second position where the old rule
  still offered a jump to 19 s and the new landing point is 15.
- **A bar line can fall BEFORE the rest it leads into**, now that the lead-in is longer than a second, so the "skipped N s of rest" figure is
  floored at zero rather than reporting a negative number of seconds.

### And at the end there was nothing to land in front of

`_build_rests` leaves the outro out on purpose, and says why: *"there is no next note to skip to, so it is announced and never offered as a
jump."* The announcing was right. **The refusing to MOVE was not** -- 52 s on one song's lead guitar, 37 on its rhythm track, and a picture
scrolling through nothing looks exactly like a picture that has stopped.

- **`E` seeks to the song's length**, which ends the song: the completion screen, the score, the run banked. Nothing is skipped over, because
  past the last note there is nothing to skip -- and `seek` carries `matcher.skip_to` for every forward jump anyway, so the question cannot
  arise.
- **A loop outranks it**, the same as it outranks a rest jump: landing outside one is undone on the very next frame.
- **Already at the end says so rather than seeking.** A seek decodes the recording up to that point, and spending that to go where you already
  are is the cost `MP3_SEEK_SETTLE_S` exists to avoid.
- **The HUD names the key now that it does something.** *"Nothing left to play — 52 s of song to run — E jumps to the end"*: the line was there
  and was a dead end, which is the one state this project refuses to leave on screen.

## It Was Not A Capodaster, And One Note Took Four Guitars

*"ValueError: fret must be >=0, got-1. Ev. das erste Lied mit Capodaster? Wenn ja, dann muessen wir uns dafuer was ueberlegen."*

The conditional does not fire: **there is no capo in that file.** `CapoFret` is 0 on all six staves, `PartialCapoFret` 0,
`PartialCapoStringFlags` `000000`. Measured on the upload (Bon Jovi, "My Guitar Lies Bleeding In My Arms"):

| | |
|---|---|
| frets written as `-1` | **10** |
| of those, carrying `<Property name="Muted"><Enable/></Property>` | **10 of 10** |
| muted notes in the file in total | **10** -- so every one |
| tracks that would not open | **4 of 6** |

They are **abgedaempfte Saiten**, and the shapes say so outright -- strings 3 and 1 fretted with the one between them damped,
which is how an octave grip is played:

| bar 5, guitar 1 | string 3 | string 2 | string 1 |
|---|---|---|---|
| | 10 | **X** | 8 |
| | 12 | **X** | 10 |
| | 14 | **X** | 12 |

plus three-string scratch strums and single muted clicks in bars 20, 24, 30, 87 and 102. GPIF writes `-1` for a fret the
transcriber left out, and the only note that happens on is an X, because an X has no number beside it. **Guitar Pro's own `Midi`
field for each of them is the open string MINUS ONE** -- it computes a pitch mechanically from a fret that means "none", which
is nonsense by design, since a muted note has no pitch.

- **A dead note with no fret becomes fret 0, and loses nothing.** The display already prints `"X"` for a dead note and never its
  number; the fret filter lets it through (an X has no fret that can be out of reach); MusicXML's `<fret>` must be non-negative,
  so the engraved page stays valid; and the guide track sounds the open string rather than a semitone below it. Every reader is
  better off, and none of them was ever going to show the number.
- **The control is the 801 muted notes across the player's six other songs: every one carries a real fret and not one is
  negative.** So this is a transcriber who left the number off, not a convention nobody had read -- and clamping a muted note
  that DOES have a fret would be inventing a hand position.
- **A negative fret on a note that is NOT muted is deliberately left alone.** That number would be shown, so a 0 invented there
  would put a wrong fret on screen. No file to hand contains one; what is known is only that the file cannot explain it.
- **All 34 tracks of the six existing songs load note for note identically**, which is what says this is a repair and not a
  change.

### One unreadable note is not worth a track, let alone four

The bigger half, and it generalises past this file. `NoteEvent` refuses a negative fret, a pitch outside MIDI and a string this
app does not have -- correctly: that invariant is what CAUGHT the `-1`. But it raised straight out of the loader, so **ten notes
of about 3800 cost four of the six guitars, and what the player saw was a traceback instead of a song.** That is the fault
`scan_files` was fixed for once already: *a folder it cannot read is an empty list and a line saying which folder and why. A
screen saying "no songs here" is a screen; a traceback is not.* The rule had never reached the note reader.

- **`_note_or_skip` wraps the only `NoteEvent(` construction in the package**, so it is the CLASS that is covered and not the one
  quirk that happened to be reported: every invariant NoteEvent has, and any added later, is a skipped note rather than a lost
  track. Both readers go through it -- GP3-5 and GPIF -- and both GPIF walks (the notes and the backing) share
  `_parse_gpif_notes`, so the `-1` rule reaches them too.
- **The two skips that were already silent are counted now.** The GPIF reader dropped a note on a string out of range and a pitch
  out of MIDI without a word, so one kind of unreadable note would have been counted and another not, and the number would have
  meant neither.
- **It is said, in the place it can be read.** `SongMetadata.unreadable_line()` is one sentence with the count AND the reason --
  *"1 note in this tab could not be read: fret must be >= 0, got -1"* -- said when the song opens and written to the run log
  (`unreadable_notes`). A count on its own sends the next report back here knowing no more than the first one did. **Silent only
  when there is nothing to say**, which is almost every song: a line reading 0 on every run is the wallpaper the HUD was cut down
  to remove.
- **It lives in the METADATA, not on the Timeline**, because `transposed`, `merge_by_bar` and `simplified` all copy the metadata
  forward with `replace`. A field of its own would have had to be added to each of the three, and the one that was forgotten
  would quietly report a song as read whole -- the "four readers of one plan" fault, in the one place where being wrong is
  invisible.
- **And it found something on a song he has been playing for weeks.** Of his 34 tracks exactly one says anything: "I'd Die For
  You", track 4 -- an Electric Grand Piano written on a **7-string** staff, whose two notes on the seventh string have been
  dropped in silence all along. Not a guitar track, so it costs him nothing; it is what the line is for.
- 19 of the 23 tests fail on the unfixed code. The four that pass are the controls.

## The Power Chords Read At 97 %, And All Of It Rests On One Rule

*"Das ist noch meine Aufnahme mit Powerchords fuer dich zum testen."* The recording every chord chapter in this file has asked for and
none had: 67.2 s of Marilyn Manson, "Sweet Dreams", through the Focusrite at DirectSound index 8, 0 dropped blocks, covering song
**125.7-192.5 s** -- 247 written notes, of which **53 are three-string power chords**. The run it came from is clean on every axis that
could make it unreadable: `level_verdict fine` (-10.6 dB loudest, -25.6 median, room -88.3), `dropped_buffers 0`,
`strike_delay_over_budget_percent 0`, `clock_ratio 1.0000`.

**The detector reads them, and the complaint's first half is not what happens.** Scored here through `take_harness` and the real matcher,
and by the app's own log on the same run:

| | this scoring | the app's own log |
|---|---|---|
| chords of 3 | **154 / 159 -- 97 %** | `chord_of_3 286/294 -- 97 %` |
| single notes | 70 / 88 -- 80 % | `chord_of_1 317/364 -- 87 %` |
| everything reached | 224 / 247 -- 91 % | 603 of 658 -- 92 % |

**The complaint's SECOND half is the real finding, and it is now measured rather than feared.** *"...und alles wird gruen."* Of the 154
green chord notes, **44 were heard as themselves and 110 were credited because the strum was proven** -- which is one string of each
power chord heard and two taken on trust. And switching the rules off one at a time says which one carries it:

| | singles | chords of 3 | strings taken back |
|---|---|---|---|
| as shipped | 70/88 | **154/159** | 2 |
| no unpitched chord credit | 70/88 | 150/159 | 1 |
| no subharmonic rescue | 70/88 | 150/159 | 1 |
| no chord verifier | 70/88 | 156/159 | 0 |
| no chord PARTIAL credit (the LAXER branch) | 70/88 | 154/159 | 2 |
| **no subharmonic STRUM credit** | 70/88 | **83/159** | 0 |

**One rule is the whole of it**: a subharmonic reading proves a strum, so the written chord is credited (`matcher.py`, the `strummed`
branch). Without it the power chords score **52 %** instead of 97. Everything else moves the number by four notes or fewer, and the
singles are **70/88 in all seven conditions** -- the control that says the measurement is clean, since none of these rules touches a
single note.

- **`chord_partial_credit=False` is the MORE lenient branch**, which is why it changes nothing: its `else` marks every sibling anyway.
  A switch read by its name rather than by its code.
- **The verifier COSTS two notes here and that is the point of it.** 76 windows judged against **462 dropped short**, so it is present on
  14 % of the strikes -- *"not wrong, absent"*, as the chorus chapter already measured.
- **This cannot be tightened on this material, by construction.** A power chord is root, fifth and octave; the fifth and the octave are
  partials of the root, so `chord_verify` can never confirm them -- which this file has said since the chord verification was fitted. The
  110 credited notes are credited on no evidence about those strings, and the only thing that can convict them is a wrong ROOT, which
  sounds a different pitch and convicts normally.

### The Scorpions Chapter's Open Question, On A Second Song

That chapter measured chord strikes landing 50-70 ms ahead of single notes and said in as many words that *"whether a strum's onset
genuinely leads the beat, or whether this is one take of one player, needs more than one song."* **This is the second song and it
replicates:**

| | n | strike against the written note |
|---|---|---|
| single notes, credited | 322 | **+65 ms** |
| of those, measurable by `K` | **250** | +64 |
| chords, credited | 85 | **+14 ms** |
| of those, measurable by `K` | **1** | -- |

**Chords lead singles by 51 ms**, where Scorpions read ~70. The absolute offset is the player and the song -- here both populations are
LATE, there both were early -- and the 50-70 ms gap between them is the thing that reproduces.

- **And the matcher's own view understates it.** Measured against each strike's NEAREST written onset, with the matcher taking no part,
  the lead is **100 ms** (chords -77, singles +22): the candidate search absorbs about half of it by crediting a chord strike to a
  neighbouring onset.
- **`K` still cannot see any of it: 84 of 85 chord strikes are flagged `subharm`**, and `_times_its_own_strike` rightly refuses a strike
  that did not sound the note's own pitch. So the offset is fitted on 250 single notes and the chords sit 51 ms away from it, invisible to
  the one key that sets an offset. The hole that chapter named is now confirmed on a second song.
- **What he pressed is what the chapter told him to press.** At his `hit_window_ms 200`, **0 of 85** chord strikes fall outside; at the
  150 ms default, **5 of 85** would. Raising the window is the whole reason this take scores 97 % where Scorpions scored 50.
- **Nothing is built from it, and the mechanism is NOT established.** Whether a strum's onset leads mechanically or the player anticipates
  a chord cannot be told apart from two takes. A measurement of the energy rise either side of each onset was made and **thrown away: its
  control came back at 114 ms for a single picked note**, which is impossible, so it was measuring itself and not the strum. Sixth time
  that tell has saved a wrong conclusion here.

### Two controls, both of which hold

- **Last session's `song_at` fix is worth nine points on this take.** It carries **100 marks**, because the run holds four anchors and 24
  seeks; scored against the single `start_song_ms` an older manifest would have carried, the same audio reads **82 %** where the marks give
  **91 %**.
- **A 55-second disagreement in the mapping is faithful rather than broken.** The take's first mark is -21922 ms where the body of it runs
  at -78907: he pressed `Shift+W` during a long PAUSE, where the ring counter runs on and `_playback_ms` does not, so the matcher's offset
  was stale by the length of the pause until the resume re-anchored it 1.25 s later. The mapping records exactly that, strikes during a
  pause are drained before they can be placed, and nothing in those 1.25 s was credited. **No code was changed for it**, because the
  recorder is right: the alternative -- seeding from the two clocks instead of from the matcher -- is the 276 ms error last session's
  chapter exists to document.

### What this recording cannot say, and the one that would

**It holds no deliberate error.** `intentional_error` is empty and `technique` is `free`, so every chord in it was played correctly --
which measures the leniency and cannot measure the conviction.

**And the first version of this section overstated the gap, which has to be corrected rather than quietly rewritten.** It said
`check_chord_credit.py` "has none on power-chord material". It has **four**: `21_E5_sharp`, `22_E5_flat`, `25_G5_sharp` and
`28_E5_palm_sharp`, every one of them a deliberate one-fret error, and all four still caught. What they are is the narrower statement:

| | the four error takes | this recording |
|---|---|---|
| strings in the shape | **2** (root and fifth) | **3** (root, fifth, octave) |
| spacing | isolated, long gaps | a dense song |
| verification windows | one per strike | **76 judged, 462 dropped short** |

So the uncovered case is not "power chords" -- it is **a wrong power chord where the verifier never gets its window**, which is 86 % of
the strikes in a real metal song and is exactly where the 110 credited-on-trust notes live. An isolated error take cannot reach it,
because an isolated strike always has a window.

The take that would is **the same material played one fret wrong**, dense enough that the windows are dropped. That is the only thing that
would license moving the credit in either direction.

### The Instrument For It Was Nearly Already There

*"Ich wuerde lieber mit einem Testfile ueben. Finde die gleiche Stelle nicht gut. Koennen wir eines davon nutzen?"* Right on both counts, and
the second is not just comfort: two takes of different bars are not a comparison, so "find the same sixty seconds again" is a confound in the
measurement rather than a chore beside it.

**And `timing_test_100bpm.gp5` already has power chords -- two blocks of them, "Quarter-note power chords" and "Eighth-note power chords - the
metal case".** Recommending a new file without reading the old one would have been building what already existed. What it gives, measured by
regenerating it at three tempos and reading the gaps off the written tab:

| tempo | eighth gap | windows that arrive |
|---|---|---|
| **100 BPM** | 300 ms | **16 of 16** |
| 120 BPM | 250 ms | 10 of 16 |
| 150 BPM | 200 ms | 10 of 16 |

A window needs a gap over **255 ms** (`MIN_WINDOW_MS + SKIP_MS + NEXT_STRIKE_GUARD_MS`), so 120 BPM is already the knee and the shipped file
at 100 is **entirely the covered case**. Past it the dense case appears and is **6 chord strikes, 12 notes** -- a measurement inside its own
noise -- and its shapes are two-string, which is what the four error takes already hold.

So `tools/make_power_chord_test.py`, and every decision in it is one the measurement needs rather than a preference:

- **Three strings, root + fifth + OCTAVE.** The two-string shape is covered; the player's own song writes three, and the octave is a partial
  of the root exactly as the fifth is, so it is credited on the same trust and has never been asked about.
- **Standard tuning**, so nothing is retuned between the two takes, and the whole shape slides: one fret higher moves the **root**, which is
  the only string a wrong power chord can be convicted on.
- **Four densities, and the file says which is which.** 6 isolated chords (gap 1714 ms), 8 quarters (429), 32 eighths (214) and 32 palm-muted
  eighths (214) -- **15 chords the verifier reaches, 63 it does not**, printed by the tool from the file it has just written. The isolated
  block is the control INSIDE the file: whatever the dense blocks do, a wrong chord has to be convicted where the window arrives.
- **78 chords and 234 notes in 29 s**, against the 53 chords and 159 notes of the song take, so the dense blocks alone carry more than the
  recording this came from.
- **Nothing above the 7th fret**, which is the timing test's own scar: the fret filter is a range the player can set, and a diagnostic whose
  notes it removes measures the filter.
- **One running root cycle across every block, not one per block.** Restarting it at a boundary put the same root either side of the join, and
  a shape CHANGE has to be attributable even where the repeats inside a bar deliberately are not. Found by the test, not by reading the code.
- **No root above the 4th fret**, so the wrong copy below still keeps its octave at or under the 7th. `note_filter` is handed to the MATCHER
  (`self._matcher.note_filter = self._note_passes_filter`), not only to the drawing, so a fret a player's filter hides is a note that is never
  scored -- and the wrong copy has to live under the same ceiling as the right one or the comparison loses notes on one side only.
- **The report is read off the written file through the app's own loader.** The first version took each strike's own note length for the gap to
  the next one, which is true of a run of eighths and wrong by a factor of four for an isolated chord followed by rests.
- **The tab is COMMITTED**, unlike the other three generators' output, and pinned byte-for-byte to its generator by a test. `tools/` does not
  exist inside the EXE, and this project has paid three times for a thing reachable only from a shell not existing on the machine that needs
  it most.

### The Wrong Copy Is A Second FILE, And That Is Better Than A Deliberate Error

*"Kannst du nicht ein 2. File machen mit dem Bund hoeher, damit ich es nicht selbst beim Spiel korrigieren muss und du vergleichst halt beide
mit dem gleichen GP?"*

**He asked for it to be easier and it is also more honest, which is why it replaces what I had asked him to do.** A deliberately mis-fretted
take is a hand fighting its own habit: it hesitates, it catches a neighbouring string, it is simply played worse. A chord convicted for being
sloppy says nothing about whether a SEMITONE is convicted, and that is the only question this file exists to ask. Read from a tab, the wrong
copy is played cleanly and the one thing reaching the verifier is the pitch.

So `--offset 1` writes `power_chord_test_140bpm_up1.gp5` beside the original, and **both takes are scored against the UNMOVED tab** -- which
is the shape `check_chord_credit.py` has always had (`take played`, `take whose shape the TAB writes`) and the rule this file already states:
*for an error take the tab must be the CORRECT shape.*

- **It moves the frets and nothing else, and that is asserted rather than intended.** Verified through the real loader: 234 notes both,
  identical timestamps, strings, durations and mute flags, `duration_ms` equal to the millisecond, and every pitch **exactly +1**. That is
  what lets one take's strikes be read against the other's tab with no re-alignment -- song time is the same moment in both files. A copy that
  moved the rhythm by a millisecond would have the comparison measuring the alignment instead.
- **A uniform shift keeps every interval**, so the wrong copy is still root + fifth + octave and not some other shape. Asserted, because a
  shift that broke the shape would be asking a different question.
- **UP, and down is refused rather than clamped.** The lowest root is fret 0, so a copy a fret flat cannot exist -- and silently clamping it to
  0 would write the RIGHT tab under a name saying it is the wrong one, which is the worst outcome available here.
- **The roots moved to make room for it**: nothing above the 4th fret, pitches 40 43 46 49 45 48, so one fret up still keeps the octave at or
  under the 7th. Every shape change at least 3 semitones, on both copies.
- **`--offset 0` is byte-identical to the file with no flag at all**, or the flag would be a second way of writing one tab.
- **Both tabs are committed and both are pinned byte-for-byte to the generator.** Two files that have to differ by exactly one semitone are
  two files nobody should be regenerating by hand on the machine that plays them.

**What I will be able to say when the two takes arrive, and what I will not.** The difference between the two scores IS the conviction rate,
per block, with the isolated block as the control inside each file. What it still cannot answer is the sentence above: it is a test file and
not his song.

**What it still cannot answer, said before any number comes out of it.** It is a test file, not a song: three strings on a clean
standard-tuned guitar is not drop C through a high-gain amp. It answers whether a wrong power chord is still convicted where the verifier
gets no window. It does not answer whether the player's own song scores honestly, and a figure from it must not be quoted as if it did.

### The Wrong Take Was Never Needed, And The Answer Is 35 % False Green

*"Pruefe selbst."* Two takes arrived (2026-11-13, 18:39:34 and 18:40:13, Focusrite at MME index 2, 0 dropped blocks,
`reference_recordings/20261113_18*`) and **both manifests say `song: power_chord_test_140bpm`** -- so both are the CORRECT tab,
played correctly. Neither is the up1 copy, which is of a piece with his not finding that file: `pickhero.spec` does not pack
`songs/`, so no test tab travels with the EXE.

**And the wrong take turned out to be unnecessary, which is the finding that made this cheap.** Scoring a CORRECT take against
the tab a semitone HIGHER is the same one-semitone discrepancy as scoring a wrong take against the correct tab -- either way
what was played and what the tab writes are one fret apart. So the measurement comes out of the recording already in hand,
twice, and `tools/check_power_chord_credit.py` is that:

| | correct tab | the tab a semitone higher |
|---|---|---|
| 18:40:13 | **96.2 % green** (0 yellow, 9 red) | **34.6 % green**, 121 yellow, 32 red |
| 18:39:34 | 88.9 % | 35.5 % |

**A third of a semitone-wrong power chord still goes green, and every one of those notes is strum credit** -- 81 of 81 and 83
of 83 come back `unreliable() == "strum"`, so not one was heard as itself. That is the hole the chord-credit chapters named and
could not size: *"the 110 credited notes are credited on no evidence about those strings."* Here it is 35 points of the score.

**Switching `_unpitched_chord_credit` off takes the wrong reading to 0.0 % and 0.4 % green**, and costs the correct take 3.5
and 9.4 points. So the whole leniency is that one rule, and the trade now has both its numbers: **about 4 to 9 points of real
credit buys 35 points of false credit.** It is NOT a licence to switch it off -- the rule was fitted against the isolated
reference takes, where it took a correct E5 from 8/10 to 10/10, and this is one test file in standard tuning.

**Per block, the verifier behaves exactly as designed, and the window is the whole of it** (18:40:13):

| block | gap to the next strike | correct | a semitone wrong |
|---|---|---|---|
| isolated | 1714 ms | 94.4 % | 50.0 % |
| **quarters** | **429 ms** | 100.0 % | **12.5 %** |
| **eighths** | **214 ms** | 97.9 % | **46.9 %** |
| palm-muted eighths | 214 ms | 93.8 % | 25.0 % |

**At 429 ms a wrong chord is convicted (12.5 % green); at 214 ms it is not (46.9 %)** -- and 429 ms is the one dense block
whose gap clears the 255 ms a window needs. 24 of 112 strikes were judged. That is the uncovered case, measured, with the
control in the same file.

- **The isolated block is the control and it reads 50 %, not 0.** An isolated three-string strum goes pitchless often enough
  that about half of them take the whole written chord green whatever was fretted, and the window arriving does not undo it:
  the verifier took back 24 strings of 234 on the wrong tab against **1** on the correct one. So it convicts where it looks
  and is not convicting the innocent -- it simply does not look at two thirds of the strikes.
- **Take 18:39:34's isolated block reads 16.7 % on the CORRECT tab** (3 of 18), so that block of that take is not evidence of
  anything -- he was not yet playing. Its mapping carries four marks with a 10-second jump, which is the pause case the
  recorder is built for, and the rest of the take scores 88.9 %, so the mapping is not what is wrong there. **The clean take
  is 18:40:13 and the figures above are read off it.**
- **The DIRECTION was the one thing this could not settle, and the next take settled it** -- see below.
- **And it is still a test file**: three strings, clean, standard tuning, 140 BPM. It answers whether a wrong power chord is
  convicted where the verifier gets no window. It does not say what his own song scores.
- **The check pins the trade from both sides.** `MIN_CORRECT` (85 %) fails if the credit is tightened until correct takes
  suffer; `MIN_GAP` (45 points) fails if it is loosened until a semitone wrong is credited more than it is today. Both are a
  record of 2026-11-13 with margin, named as such rather than dressed up as fitted bounds.

### The Error Direction Reads The Same, And One Block Does Not

*"Hier der andere Take."* `20261113_190742`, 30.7 s, `song: power_chord_test_140bpm_up1` -- **the real error take**: he played the
copy a fret higher, so read against the UNMOVED tab the played note sits a semitone ABOVE the written one, which is the direction
a mis-fretted hand actually produces. The chapter above could only measure the swap.

| | played a semitone BELOW (swapped, 18:40:13) | **played a semitone ABOVE (real, 19:07:42)** |
|---|---|---|
| green against the tab a semitone away | 34.6 % | **30.3 %** |
| of that green, credited to a strum | 81 of 81 | **70 of 71** |
| with `_unpitched_chord_credit` off | 0.0 % | **2.1 %** |
| green against the tab it WAS played from | 96.2 % | **91.9 %** |

**Four points apart, and the credit is the whole of it in both directions.** So the 35 % false green is a property of the rule and
not of which way the hand slipped, and the asymmetry the chapter above worried about -- that the partials are not provably
symmetric about the written pitch -- does not show up at this size. The 91.9 % is the control: he played the up1 copy cleanly, so
the take is sound and the 30.3 % is the leniency rather than the playing.

- **The tool reads which tab was played off the manifest** (`tabs_for`) instead of skipping anything that is not the correct copy,
  so an error take is scored against the tab it was NOT played from and both directions go through one implementation. It prints
  which direction it measured, because two takes that differ only in that are worth nothing if neither says which was which.
- **The quarters convict identically in all three takes -- 12.5 %** -- and that is the block whose 429 ms gap clears the window
  floor. The eighths, at 214 ms, read 46.9 / 53.1 / 49.0 %. Three takes, one answer each way: the window is what decides, not the
  direction.
- **One block disagrees and it is NOT explained.** The palm-muted eighths convict far better in the error direction: **9.4 %
  against 25.0 % and 27.1 %** on the same 214 ms gap. That is 15 points on one take per direction, which is one reading of each
  and therefore not a finding by this file's own rule -- it is written down so it is not rediscovered, and because a mechanism
  would have to be measured rather than reasoned (a muted string has fewer partials to argue about, and whether that favours one
  direction is exactly the kind of thing a plausible story gets wrong).
- **It is still a test file.** Three strings, clean, standard tuning, 140 BPM. What the three takes now establish is the shape of
  the trade and that the direction does not move it; what his own drop-tuned high-gain song scores is a different measurement.

### A Rule Carried In From The Timing Test Made The File Unplayable

*"Powerchords mit so schnellen Wechseln sind fuer mich nicht spielbar. Normalerweise ist es eher 5x der gleiche Chord bevor gewechselt wird.
Brauche 2 einfachere Files."*

**He is right and it is my rule, imported from a file that measures something else.** The generator changed shape on EVERY strike -- at 140 BPM
a different grip every **214 ms**, 32 times in a row -- because it carried over the timing test's constraint: no repeat of a pitch inside half a
second, since there is otherwise no telling "late against this one" from "early against the next". That belongs in `make_timing_test.py`, whose
whole subject is when a strike arrived. **This file measures CONVICTION**, and there the constraint buys nothing and costs the one thing the file
needs, which is somebody willing to play it twice.

- **Every repeat of a shape has the identical expected pitches**, so whichever repeat a strike is credited to, the verifier reads the same audio
  and asks the same question of the same three strings. Asserted directly rather than reasoned about
  (`test_every_repeat_asks_the_verifier_the_same_question`), because it is the premise the whole argument rests on.
- **Confirmed in the code rather than assumed, and that was the one thing worth checking first.** If the scoring path refused a strike that two
  identical pending notes equally explain, eight identical chords 214 ms apart would break the file completely. It does not: the refusal is
  `_unambiguous`, reached only from `_record_timing_sample`, and the scoring search takes the nearest pitch and refuses nothing on a tie
  (`matcher.py`, `best_dist`). `_unpitched_chord_credit` does not look at pitch at all.
- **And the timing report could not read this material in any case.** A strummed power chord comes back subharmonic, so
  `_record_timing_sample` finds nothing within a semitone of any written note and returns before `_unambiguous` is reached -- which is the hole
  the Scorpions and Manson chapters both measured. The constraint was protecting a reading that does not exist here.
- **One shape per bar**: 8 strikes at eighths, 4 at quarters, 1 in the isolated block. That brackets his "about five" from above, and it makes
  the BAR the unit -- which is the unit the run log already carries a column for, so the per-SHAPE breakdown the comparison wants reads straight
  off it.
- **What is given up is per-strike attribution INSIDE a bar**, and nothing else. For "how many of 234 notes went green" that costs nothing; for
  "which shape was convicted" the bar answers it, because a bar is one shape.
- **The density is untouched**, which is what makes this a repair rather than a redesign: window trimming depends on the GAP and not on the
  pitch. Both copies come out at the same 78 chords, 234 notes, 29 s and the same four gaps -- **15 chords the verifier reaches, 63 it does
  not** -- bit-for-bit the same report as before.
- **The change between bars still clears 3 semitones**, all 15 of them, so a strike landing near a bar line can still only explain one of the
  two shapes either side of it. That is the half of the old rule the measurement really needs.
- **140 BPM stays.** He named the CHANGES as the problem, not the picking rate -- and the tempo is the whole reason the windows are dropped, so
  slowing it down would have answered the complaint by deleting the measurement.
- **Four of the six new tests fail on the old generator**, and the two that pass are the controls: a bar really holding 8 strikes, and the 3
  semitones, both of which the old file satisfied as well.

## Dry County Is Not A Sync Problem, And The DTW Lost

*"Kannst du Songs besser syncen als die Tools die wir haben und die Songsterr-Map, wenn ich dir Song, Map und MP3 gebe? Aktuelle
Sync-Mlgk versagen."* Measured four ways on his own three files, and the answer to the headline question is **no**.

**The raw drift curve is not a drift at all, it is PLATEAUS** -- 95 windows, unfiltered:

| stretch | offset | windows | margin |
|---|---|---|---|
| 0:12-5:11 | **-2.40 s, flat** | 48 | 0.05-0.27 |
| 7:05-7:53 | **-13.67 s** | 9 | 0.06-0.23 |
| 8:23-8:35 | -14.29 s | 3 | |
| 8:41-9:05 | -16.21 s | 5 | |

The steps are **11.3 s and 12.0 s**, which at 160 BPM in 4/4 is 8 bars. `check_song_sync.py` fits one line through all of it and reports
**-2.65 % drift**, which is an artefact of fitting a line to a staircase -- the same shape as Godsmack, and the sections machinery already
handles it: 4 sections, 3 breaks, 20 points.

**What it cannot handle is the 108 seconds between the first two plateaus, and that stretch has no answer to find.** Every tab window from
5:17 to 5:47 matches the SAME place in the recording:

| tab window | lag | so the recording is at |
|---|---|---|
| 317.5 | -3.4 | **314.1** |
| 323.5 | -9.4 | **314.1** |
| 329.5 | -15.4 | **314.1** |
| 335.5 | -21.5 | **314.0** |
| 341.5 | -27.4 | **314.1** |
| 347.5 | -33.4 | **314.1** |

- **It is not a tempo error.** Reading the stretch with a 10, 6 and 4 s window -- short enough that a 10 % rate error cannot smear it --
  gives fitted slopes of 0.895, 0.975 and 1.236. A real rate is one number; three answers mean the readings are wrong matches.
- **It is not a missing section either.** Searching the WHOLE recording for each tab window, with no +/-40 s band, the best match anywhere
  in the file scores **0.18-0.27 with the runner-up 0.01 behind**, against 0.43 against 0.34 at 3:00. **The music there has no landmarks**:
  it is the long instrumental, a vamp over one chord, and chroma over a 20 s window of a vamp is the same everywhere in the vamp.
- **And "eight bars are missing" was WRONG** -- see "A Jump Across A Hole Is Not A Step" below, which records how and what it cost. It is
  accumulated tempo, his recording is fine, and the two sentences that follow are an artefact of the same unreadable gap rather than
  evidence of a cut.
- Tab 311.5 s maps to recording 309.1, and tab 425.3 to recording 411.6: the tab writes 113.8 s where the recording plays 102.5 --
  **11.3 s**. Cutting that out of the vamp makes the whole ten minutes read at ONE constant offset (windows agreeing **47 of 95 -> 54 of
  93**), and **where you cut makes no measurable difference** (52-54 at every position from 5:15 to 7:03). That last line should have been
  the warning rather than a footnote: **a cut whose POSITION does not matter is a cut the data cannot see**, which is exactly what a smooth
  drift looks like when it is forced into a step.
- **Songsterr says the same from the other side, and reading it properly overturns what this chapter first claimed.** Their thirty maps
  split **27 at 233 points and 3 at 241** -- and the ONE marked `feature: null`, which is the recording the tab was written FROM, carries
  **241, matching the tab's 241 bars exactly**, running to 586.3 s. So the tab is not the odd one out: the 233-point maps are the backing
  tracks and the alternative uploads, which really are missing those eight bars. **The player's own MP3 is one of those**, by arithmetic --
  it has 11.3 s less music than the tab, and the tab agrees with the main map. The first version of this said "26 of their 30 maps carry 233
  points and the tab has 241 bars", which took the majority for the truth and had the fault the wrong way round.
- **Which is also why Songsterr's own player never shows this problem**: it plays the video its map was made for, so there is no constant to
  find and no missing section to bridge. `https://youtu.be/Q-UWZg1d6BU` is that video here, its id has been in the cached bar map since the
  download screen first wrote one, and **`video_id_of` is read once inside the fit and shown to nobody**. Naming it is the cheapest fix this
  song has -- the matching audio makes the whole problem disappear, where no algorithm can.

### Four maps, scored on windows that can judge them

The truth is local consensus -- a reading no further than 1 s from the median of its own nine-window neighbourhood -- because a window that
passed `MIN_MARGIN` can still have matched the wrong chorus, and **five of this song's did**, at -33, -9.6, +30, +27 and +28 s. A truth taken
from the listening's own kept rows would not be independent of the thing being scored.

| | median | 90th percentile |
|---|---|---|
| one offset | 45 ms | 11 883 ms |
| **the listening, held out** (fitted on the even windows) | **15 ms** | **634 ms** |
| the listening, in-sample | 5 ms | 21 ms |
| Songsterr's bar map, 130 points | 166 ms | 622 ms |
| **DTW, monotone, the whole song** | **97 ms** | 738 ms |

**The DTW is the thing this file has named "the next piece of work" for months, and on this song it is six times worse than what ships.**
It is not a failed implementation: banded to +/-40 s with (1,1), (1,2) and (2,1) steps it runs the whole song in **1.5 s** and lands all
three plateaus correctly (+2.4 / +13.7 / +16.2), ramping monotonically through the vamp. Our own windowed search simply reads the readable
stretches more precisely, and no monotone path can invent an answer where the chroma has none. **So it is not being built**, and the
"what this is not" section above is answered rather than still open.

- **Two steps that advance the tab, never the textbook (0,1).** That move makes each cell depend on its neighbour in the SAME row, which is
  21.6 million Python iterations here; with every step advancing the tab the whole row is one vectorised minimum. The first version had the
  (0,1) move and a wrong backtrack: 10.8 s and 7798 pairs for 12559 tab frames.
- **The scratch implementation is not committed.** It measures worse than what ships, so shipping it would be adding a second answer to one
  question for a loss -- and the measurement is what this chapter is.

**And merged tracks (`M`) do not make syncing harder**, which was the third question: both paths read the FILE, not the played track
(`chroma_of_tab_file` walks every pitched track, the Songsterr path uses `_whole_song_timeline()`), the points live under `song_key` which is
the tab's stem, and `merge_by_bar` takes the bar grid, the tempo and the length from the primary. Nothing a merge changes is an input to
either measurement.

## A Jump Across A Hole Is Not A Step, And It Cost A Wrong Diagnosis

*"Würde mir unsere App jetzt auch sagen, dass ich eine andere Audioquelle benötige?"* The app said a PLACE and advised "check those
places by ear" — and the chapter above, and I to the player in as many words, said his Dry County rip was missing eight bars. **It is
not, and the measurement that settles it needed no new code and no new recording.**

Songsterr's own map for that tab, against the tab's own bar grid:

| | |
|---|---|
| map points / tab bars | **241 / 241** |
| biggest single-bar step | **−1.50 s** |
| what eight missing bars would be | **one step of 24 s** |
| total, bar 0 to bar 240 | −16.65 s, accumulated |
| across the unreadable 5:27–7:15 | −7.2 s over 110 s = **6.6 %** |

**There is no step anywhere.** The 16.6 s is tempo, and across that vamp the recording runs 6.6 % against the written grid — just outside
the 5 % `MAX_DRIFT_RATE` allows, so `breaks_in` is obliged to call it a break. And the fit of that map against **his own MP3** is flat to
**±0.7 s end to end** (69 of 92 windows, share 0.75), so his file is the same edit as the video. His recording was never wrong: the tab's
grid walks, and the bar map is what bridges it.

- **A break is only music when it is LOCALISED.** A jump measured across a stretch where nothing is readable is `unknown rate × gap` and
  proves nothing. Over `2 × STEP_S` the fastest allowed drift moves the readings 0.6 s, which no bar of any real song is shorter than, so
  a break of one bar over that gap cannot be drift; over a longer gap nobody knows what the rate was, and this refuses to guess. That one
  condition turns Dry County from a false accusation into silence.
- **And the two causes cannot be told apart anyway, so the line names both.** A recording that really is a different edit and a tab whose
  riffs recur produce the SAME shape — a staircase that never comes back. Godsmack's curve is four plateaus (+10.0, +11.2, −1.9, −9.5,
  −17.9) and this file already calls those wrong-repeat matches; Dry County's was one step of the same size. Naming only the first sends
  the player to replace a recording that is fine, which is precisely what happened.
- **Said in BARS, and under one bar not said at all.** `MIN_BREAK_BARS` is reasoned rather than fitted — rare in this file, and the whole
  reason it needs no recording to justify: music cannot be missing by two thirds of a bar. On Dry County it separates the three cleanly:
  0.69, 6.88, 0.63.
- **With the LINK, because without it there is nothing to do.** *"Ohne Link habe ich keine Lösung."* Songsterr's points were timed against
  one particular upload — which is why their own player never shows this — and that id has been in the map cached beside the tab since the
  download screen first wrote one. Audio from it settles the question either way: it syncs, or it breaks in the same places and the repeats
  were the answer. Where no map is stored, the line names `Ctrl+U` rather than saying nothing.
- **The case that is LEFT gets its own sentence, and it is Dry County's**: *"nothing is readable between 5:27 and 7:15, and the offset
  moves 10.3 s across it — the map draws a straight line through that"*, followed by the thing that actually fixes it, which is not a sync
  point: **Songsterr's bar map needs no readable window.** One point per bar.
- **The bar-map path had no break detection at all**, which made it the one place a recording that really was a different edit could never
  be named — it read "69 of 92 windows agree to 200 ms" and stored a map walking 16.6 s. It reads them off `usable_rows` now, never off the
  windows that agreed with the constant: with a 3 s agreement tolerance, those are the ones a break has by definition been removed from.
- **And it is SAID on the HUD, not only in the panel.** `_sync_lines` is drawn by `S` and by nothing else, so a player who never presses it
  is never told. Fifth time in this project that a feature could not be seen working.
- **Controls**: five of the six songs with a recording on this machine report no break at all, and Godsmack reports one — 3.9 bars at
  3:58 — with both causes named. `check_song_sync.py` reads the same arithmetic now instead of its own copy, and its output on Dry County is
  unchanged to the decimal.
- **One thing fixed in passing**: the old line printed the window's START where a stored point carries its CENTRE, so every break it ever
  named was ten seconds early.

**The lesson is not about breaks.** *"Where you cut makes no measurable difference"* is in the chapter above, in my own words, three lines
under the conclusion it refutes — **a cut whose position does not matter is a cut the data cannot see.** The second measurement that would
have caught it was one function call away for the whole week it stood there.

## A Passage Is A File, Or It Is A Confound

*"Nimm einen der geteilten Songs mit Drop C, such die richtige Stelle, transponiere sie up+1 oder original und dann spiele ich sie beide
durch."* The chord-credit chapters end on exactly this gap, in their own words: *"it is still a test file, not a song: three strings on a
clean standard-tuned guitar is not drop C through a high-gain amp."*

`tools/cut_passage.py` cuts a stretch of a real tab into its own GP5, and `--offset 1` writes the copy a fret higher. The passage chosen
is **Godsmack, "Awake", bars 103-116** -- the only Drop C song in `songs/`, and that passage is the uncovered case outright:

| | |
|---|---|
| tuning | **Drop C** (C G C F A D), the player's own |
| shape | **three-string power chords on strings 6/5/4** -- root, fifth, octave, the same shape as the test file |
| frets | 0, 1 and 5 -- three grips, so `--offset 1` gives 1, 2 and 6 and everything stays reachable |
| 138 strokes, all of them chords, 414 notes in 32.1 s | 297 of the notes palm-muted |
| gaps 134-536 ms | **81 of 137 windows dropped** (a window needs 255 ms) |

**It writes what the tab WROTE, and refuses rather than guesses.** `duration_quarters` is the note value; the passage's are 0.25, 0.5, 0.75
and 1.0 quarters and **every onset sits exactly on a sixteenth** (worst distance 0.0000), which is checked before anything is written. A
passage off the grid, bars of two lengths (one tempo is written, so a tempo change has to be the cut), or two notes of one stroke on one
string -- which GP5's played-strings byte cannot express, and which is the fault `retune.py` paid for with a file that would not open -- are
all refused with the reason.

- **The dotted eighth is why `gp_builder.beat` learned the dot.** Three quarters of a beat is how a chug riff is written, and writing it as
  a sixteenth plus a rest moves every onset after it.
- **And `guitar_track` learned a tuning**, because a Drop C passage written in standard tuning is the same fret numbers playing different
  music -- the one thing a cut must not do.
- **The offset moves the FRETS and not the tuning, which was a real bug in the first version.** A tuning moved with them puts the copy TWO
  semitones up while every fret still reads one higher, and a check that compares frets cannot see it. The verification compares **pitches**,
  and three of the tests fail on that version.
- **Verified through the real loader before the tool exits**: 414 notes both, identical timestamps, strings, durations and mute flags, and
  every pitch **exactly +1** -- 0 notes differing by anything else. That is what lets one take's strikes be read against the other's tab with
  no re-alignment, since song time is the same moment in both files.
- **Neither cut is committed, and that is a correction git made rather than a decision.** `.gitignore` keeps every `songs/*.gp` out because
  they are somebody's music, and the one exception it grants is `power_chord_test_*.gp5` with the reason written beside it: *"the generated
  diagnostic tabs are fixtures rather than somebody's music"*. Fourteen bars of a real Godsmack transcription are not that. So the pair is
  regenerated with one command on the machine that has the song, and `TestThePassageThisWasBuiltFor` **skips** rather than failing on a clone
  that has no Godsmack -- which it would have done in CI, since the SOURCE tab is ignored too. There is no byte-pinning for the same reason:
  the properties are asserted instead.
- **`check_power_chord_credit.py` takes the pair as `--right`/`--wrong`** rather than a second copy of itself. The per-block breakdown is
  skipped for a cut passage and says so by leaving the rows out: the test file was BUILT with four densities to cross the window floor
  inside one file, where a passage out of a song has one density, whatever it happens to be.

**What this still cannot answer until the takes arrive**, said before any number: whether the 30-35 % false green the test file measures
holds on real material. That is the whole point of the passage, and it is a measurement rather than a prediction.

## Tk Does Not Copy The Text, It Promises To Hand It Over

*"Nachdem ich erstmals mit Str+C den HUD kopiert habe, geht es nicht mehr aus dem Speicher in der App. Ich kann nichts anderes mehr
einfuegen - wie bspw. einen Songsterr Link. Ausserhalb der App gehen andere Str+C Speicher."*

Both halves of that are one mechanism. **Tk does not put text into the operating system's clipboard; it registers itself as the clipboard's
OWNER and serves the text when somebody asks for it.** Every call in `clipboard.py` built an interpreter and destroyed it again -- so after
a copy there was nobody left to serve, which is the text never reaching another app AND this app reading back nothing.

`root.update()` was put there for exactly this and cannot do it: it covers whoever happens to ask inside that one line, and the browser asks
a minute later.

- **The write keeps ONE hidden window for the life of the process.** Destroying it is what takes the text back off the clipboard, so it is
  not destroyed.
- **And the read must NOT use that window.** An interpreter that owns the selection answers `clipboard_get` out of its own copy without the
  system being asked at all -- so reusing the owner would hand back this app's own last copy for ever, whatever had been copied since. A
  throwaway interpreter never owns anything, which is the one thing the old shape had right.
- **A window that broke is replaced rather than dead for the session**, or one failed copy takes the key with it.
- **The reason is reported, not swallowed into `""`.** "No clipboard support", "the clipboard is empty" and "the clipboard holds something
  that is not text" were one return value and three different problems; `Ctrl+U` answered all of them with *"Copy a Songsterr link first"*,
  which is advice for one of the three and an accusation for the other two. `last_error` is read by all three keys now.
- **None of it is reproducible here** -- no tkinter and no desktop on this machine -- so what the tests pin is the SHAPE, through a stand-in
  for Tk: which window each half uses, that the owner survives a second copy, and that a copy cannot make later pastes read it back. The
  mechanism itself can only be confirmed at the player's.

## The Key List Was Cut Off Exactly Where The Answer Was

*"Was fuer ein Tab haelt Songsterr, wenn es kein GuitarPro ist und koennen wir das auch nutzen?"* -- asked with the download screen's own
failure line in front of him, which exists to answer precisely that:

```
Songsterr holds no Guitar Pro file for this tab - 1 revision checked back to 9687871
  (it has: aiGenerated, artist, artistId, audioV4, audioV4Generated, audioV4Meta, audioV4Midi, audios)
```

**Every one of those eight begins with `a`, because it was `sorted(revision)[:8]`.** `source` and `tracks` -- the only two keys that decide
anything -- fall off the end of a list that does not say it is truncated. The chapter that built this line said it *"turns the next
screenshot into the answer instead of another round of guessing at an API nobody here can reach"*, and the truncation defeated exactly that:
from his screenshot it is not knowable whether that revision carries `tracks[].hash` at all.

- **The two that decide are named by name, present or absent**, then the rest, then how many were left over.
- **And the notes were never wrapped.** They are blitted centred, so anything wider than the window loses BOTH ends -- and the end is where
  `tracks` and `source` now are. `footer.wrap_words` is the prose twin of `wrap_on_bars`, in the same module for the same reason: one place
  that knows how to make text fit. **Fourth time in this project**, after the playing screen's footer, the sync panel and the completion
  overlay.

**And the instruction it gives after that was half an instruction.** "Save it as `<name>.gp5`" is what a file from Songsterr would have been
called; a tab rebuilt by a third-party downloader is a `.gp`, and renaming it is pointless -- the loader dispatches on the file's CONTENT and
`.gp` has been in `GP_EXTENSIONS` all along. So the NAME is what is asked for, not the extension. And the bar COUNT goes with it, because
`_covers` refuses a map with more bars than the tab: measured on the player's own hand-fetched Disturbed file, **118 bars against a cached map
of 121** -- so the map he was told was "saved and waiting" would have been dropped in silence and the song would have fallen back to the
listening, which is the thing he was trying to get away from.

## Three Requests, One Sentence On Screen

*"Egal was ich ueber Songsterr laden will. Es wird nichts geladen, weder Gp, noch map noch mp3."* The first half of that is Songsterr's
answer and the second half was the screen's fault. A download is **three separate requests** -- the tab, the bar map, the audio -- and
`grab.notes` has said what became of each since the day `grab_song` was written to carry on after a missing tab. The failure branch printed
**`notes[0]` and threw the rest away.**

So a download that fetched the map and failed only on the tab looked **identical** to one that fetched nothing at all, and there was no way
to tell from the screen which had happened. On his own screenshot (Nirvana, "Come As You Are") the only line under the headline is
*"Songsterr is open in your browser"*: no bar-map line, which means the map really did fail -- and the reason was computed, appended, and
discarded one line later.

- **Every note is shown now**, headline first, then what became of the map and the audio, then what to do about it, then the browser line.
  Diagnosis, then remedy.
- **The bar count is not said twice.** `grab` reports `Bar map: 124 bars.` and the block below says `Its bar map (124 bars) is saved and
  waiting.`; where the block is printed, `grab`'s own line is dropped.
- **This is the same fault as `_fetch_json` returning `None` for four different problems**, one layer up: the reason existed and the screen
  reduced it to one. Said in this file's own words a chapter earlier -- *"Songsterr did not answer, has no revision, or holds no Guitar Pro
  file"* are three different problems -- and then the three sentences that distinguish them were printed one at a time.
- **Nothing covered the failure branch of `_do_download`** at all, which is why it survived three rounds of work on the screen it draws.
  Three of the six new tests fail on the old code and three are the controls.

**And the screenshot answers the open question from the chapter above.** `source: no, tracks: yes` -- the keys that decide, now named by name
rather than falling off the end of an alphabetical list. Songsterr holds this tab in their own format with a per-track hash and no Guitar Pro
file, on the newest revision and with no `prevRevisionId` to walk back to, so the walk honestly stops at one. That is their answer and no
amount of retrying changes it.

## A Rate Nothing Builds From Is A Number That Moves And Changes Nothing

The Audio line printed `[-1.64 % Shift+S]`, and it was wrong twice in eight characters. The rate is the FIRST SEGMENT of the stored sync
plan -- a consequence of the points rather than something `Shift+S` sets -- and **nothing has been built from it since the correction became
a warp of the tab**: `_mp3_rate()` had exactly two readers and both were this line and its sibling in the "fitting..." message.

Removed, and `_mp3_rate` with it rather than left tested and unused -- the fault this file has already written up for `system_pitch` and
`PAPER`. What the points COVER is in the sync panel, where it can also say which stretch was measured. `set_mp3_rate_for` stays: a settings
file written by an older build still carries a rate, and resetting it when a recording is picked is the repair.


## The Repeat Guard Was A List Of The Keys Already Reported

*"S -> songsterr, dann CTRL+V -> wenn ich nicht super schnell bin, wird der Text im Speicher 2x eingefuegt. Haben wir das mit den
Tastatur-Keys noch immer nicht durchgaengig abgefangen?"*

No, and the second half of his sentence is the better question. Reproduced through the real screen: `set_repeat(300, 40)` makes one
400 ms press of `Ctrl+V` **three events**, and the search box comes back holding the Songsterr URL three times over.

**`NEVER_REPEAT` held escape, space and DELETE -- and every one of those three was a REPORT, not a rule.** Escape left the song AND
closed the app on one hold; space counted in and stopped again; a held DELETE emptied a folder of songs. `Ctrl+V` is the fourth, and
the shape of the list guarantees a fifth.

**So the list says which keys MAY repeat.** `MAY_REPEAT` is the four arrows, Backspace, and the three stepping pairs -- what a hand
really holds down, and the steppers are gated a second time at 150 ms by `_step_key_ready`. Everything else is one press, one action.

- **The argument is that the two failure modes are not equal.** A key missing from an opt-OUT list destroys a song, duplicates a
  paste, or undoes the press before it. A key missing from this list has to be pressed twice instead of held, which nobody will ever
  report. **The list that is allowed to be wrong is the harmless one.**
- **It closes three faults nobody had reported yet**, which is what says it is a class and not an instance: a held `Shift+T` or
  `Shift+C` walked its ladder past the answer, a held `R` in the song list opened the rename editor and typed `rrr` into the name, and
  `D` wrote a run log every 40 ms -- which `coach.py` has a deduplication rule for, measured at **eight files of one sitting in twelve
  seconds**. That rule stays: the logs are on disk for ever and two deliberate presses still make two files.
- **The counter in the test is taken at `_dispatch`, not at the screen.** Five of the song list's keys -- `O`, `S`, `D`, `G`, `U` --
  are answered by the App itself and never reach the screen, so a count taken there reads 0 for them and the test passes on anything.
  The first version did exactly that and said so.
- Three of the eleven tests fail on the old rule; the other eight are the controls, including that a held arrow really does arrive
  five times at the same place the others are counted.

## The Default Was Nearly Moved On Two Songs, And The Third Refuted It

*"Bin mir nicht sicher. Wir brauchen mehr Tests."* He was right to stop it. I had put two options to him --
move the default back to the listening (A), or raise the pull for a bar-map-derived map (B) -- on the
strength of the two songs the chapter above measured, where the bar map cost 206 ms and 158 ms of follow
lag and the listening cost **0**. He sent a third song, and it reverses the recommendation.

**Parkway Drive, "From The Heart Of Darkness"** -- tab, cached bar map and his own recording, measured
through the app's own two paths:

| | windows | stored | worst follow lag |
|---|---|---|---|
| **the listening** | 12 of 42 usable (share 0.29, under `MIN_USABLE_SHARE`) | **nothing** | -- |
| **the bar map** | 17 of 43 | 42 points, covering 1:30-4:32 of 4:57 | **219 ms** |

**On his newest song the listening stores nothing at all.** A default of "listen first" would leave that
song with no sync whatsoever, where the bar map at least places the middle three minutes. So A is refused,
and the honest reason is that two songs were not a sample.

**What DOES reproduce is the bar map's lag: 206, 158 and now 219 ms over three songs**, all of them above
`AUDIBLE_MS`. That is a finding by this file's own rule -- three readings, one direction, one order of
magnitude.

### And on this song the lag is a symptom, not the fault

*"Die letzten beiden Songs, die ich gespielt habe, waren jeweils um fast eine Sekunde nicht Sync."* A second
is five times the follow lag, so the follow loop cannot be what he is seeing. Three clocks say what is:

| | |
|---|---|
| the tab, 173 bars at a constant 140 BPM | **296.6 s** |
| Songsterr's map for video `DEWN2vnSCAA` | **301.6 s** |
| his recording | **308.5 s** |

The tab's own bar grid walks **+6.75 s** away from Songsterr's bar times over the song -- a steady +1.7 %,
which is the tab written fast -- and his recording is another 2.3 % longer again. `align_to_bar_times` looks
for ONE constant between the map and the file; a 2.3 % rate is not a constant, which is exactly why only 17
of 43 windows agree and the coverage collapses to the middle. Outside it the map extrapolates, from +148 ms
at the start to **-6644 ms** at the end, and a second of error in the first ninety seconds is what that
looks like from the inside.

- **The app already says the fix, and it says it behind `S`**: *"Songsterr timed its points against
  youtu.be/DEWN2vnSCAA -- 173 bars, the same as this tab, so audio from THAT video needs almost no lining
  up."* Same master, no rate to find, and the whole problem goes.
- **And the app computes the tempo answer and never says it.** `written_tempo_gap` returns 140 BPM wanting
  to be **134.6** on this song -- correct, actionable, and gated behind `report["wrong_length"]`, which is
  `MAX_LENGTH_MISMATCH` at **10 %**. This song is 4 % apart, so the sentence never fires; and the bar-map
  path returns before reaching it in any case. The threshold was fitted against Thunder's 27 %, which is
  the "go and get another file" case, and nothing covers the band between a percent and a tenth.

### The pull curve, measured rather than argued

Option B is still the only lever that does not need a different recording, so it is measured on that stored
map rather than left as a proposal:

| pull | allows | worst lag | worst bend used |
|---|---|---|---|
| 2 % | 20 ms/s | 1516 ms | 20 ms/s |
| **5 %** (shipped) | 50 ms/s | **219 ms** | 50 ms/s |
| 7 % | 70 ms/s | 158 ms | 70 ms/s |
| **10 %** | 100 ms/s | **67 ms** | 100 ms/s |
| 15 % | 150 ms/s | 33 ms | 150 ms/s |
| 30 % | 300 ms/s | 31 ms | 300 ms/s |

**10 % is where the lag drops under `AUDIBLE_MS`, and 15 % is the knee.** The bend used equals the cap at
every value, which is the mechanism shown directly: the picture is already being pulled as hard as it is
allowed and still falls behind.

**It is NOT built**, for the reason the table cannot answer: what a 100 ms/s bend looks like on screen is
not measured anywhere, and 5 % was chosen to be invisible rather than to be sufficient. Raising it would
trade a lag nobody has complained about for a motion nobody has looked at -- and on this song the lag is a
consequence of the wrong recording, which costs nothing to fix.

### And the thinning idea was wrong by construction

The hypothesis before any of this was that a bar map is thinned at `SIMPLIFY_MS` (25 ms) and would follow
better thinned at `AUDIBLE_MS` (100). **Douglas-Peucker removes only deviations SMALLER than its tolerance**,
and the wobble measured on Reckless is *"up to 345 ms, systematic over several bars, not a spike"* -- which
survives any thinning that keeps the curve. It would have changed nothing, and the measurement that says so
was already in this file.

## The Two Paths Fail On Different Songs, And One Of Them Is The Default

*"Hier ist noch ein Beispiel."* Eva Under Fire, "Blow" -- tab, cached bar map and his own recording, both paths through the
app's own code:

| | windows | stored |
|---|---|---|
| **the listening** | **23 of 24**, 1 ambiguous | **7 points, 0:00-2:38 of 2:42** |
| the bar map | **2 of 24** | nothing |

**That is Parkway Drive exactly reversed**, where the listening stores nothing and the bar map places the middle three
minutes. Two songs, two paths, one failure each -- so neither measurement is the right default on its own, and the sample
that moved the default a week ago was one song.

**And the default now in the tree is the one that fails on this song.** An undecided song with a bar map available has its
source rewritten to `songsterr`, which by design never falls back (*"falling back would be the app deciding again, which is
the thing that was reported"*). So Eva Under Fire opens, measures, stores nothing, and the listening that reads it 23 of 24
is never asked. The player set no source, so this is not his choice being obeyed -- it is the app's.

**What that argues for, and it is not built:** `auto` reversed -- the bar map first, because it is a file read and cannot
fail, then the listening when the map does not fit -- as the default for an undecided song, with the two explicit choices
still obeyed with no fallback. That keeps his rule (*"Ich habe das Gefuehl es entscheidet noch immer selbst"*) exactly:
an explicit answer is final, an undecided song gets whichever measurement works. Not built, because changing a default on
two songs is what produced this one.

## A Tempo Nobody Could Act On, Printed Behind A Gate Nobody Reaches

*"Ja, hol die BPM-Zeile aus der 10-%-Schranke."* `written_tempo_gap` computes what a tab's written tempo would have to be
to fit the recording, correctly, and the line that says it sat behind `wrong_length` -- `MAX_LENGTH_MISMATCH`, **10 %**,
which means *"go and get another file"*. Nothing answered the band between a percent and a tenth. Measured on Parkway
Drive: 173 bars at a written **140 BPM** is 4:56 against a 5:08 recording, **4 % apart**, the map is stored, it
extrapolates **6.6 s** past its coverage -- and the one number he could type into Guitar Pro was computed on every run
and never printed.

- **It is a CAVEAT where the map was stored, not a refusal.** Inside the gate the points are carrying the difference, so
  the "nothing was stored" that belongs to a 27 % mismatch would be a lie. One line, appended; the surrounding lines
  already say what was stored.
- **`TEMPO_GAP_FLOOR` is 2 % and it is derived rather than fitted.** The suggestion is printed as whole BPM, so under
  about two per cent it rounds to the value already in the file and the line would name the number it is complaining
  about -- 2 % of 140 BPM is 2.8, of 65 BPM is 1.3. The rounding is ALSO checked, because the floor alone does not
  guarantee it at every tempo. Eva Under Fire reads **1.9 %** and says nothing, which is right: its listening stores
  seven good points.
- **The bar map rules the other cause OUT, which the listening can never do.** Songsterr times one point per bar, so a
  map of this tab's own bar count is proof that no music is missing -- and *"either the tempo or four per cent the
  recording has not"* becomes the tempo, full stop. The counts matching is the test and not the map's presence, because
  `_covers` accepts a shorter map whose remaining bars are empty.
- **One reader of the fact** (`_tempo_gap_sentence`), said in three places now. Three copies of one sentence is how one of
  them comes to name a different number.
- **And the bar-map path reported neither length**, so the feature would have silently done nothing on the one song it was
  asked for -- the fifth time in this file. `align_to_bar_times` carries `tab_s` and `recording_s` now; it decodes the
  recording anyway.

**A second gap in the same function, found by the new song rather than reasoned:** it abstained whenever the bars were not
all the same LENGTH, on the argument that the file then carries tempo changes. "Blow" is 84 bars of 4/4 and two of 2/4 at
a constant **126 BPM** -- so its bars come in two lengths and its tempo is one number, and the rule refused a song it
could answer. 3/4 against 6/8 is the same confusion. It compares the QUARTER now, and a real tempo change still moves that
and is still refused.

## The EXE Has No ffmpeg, So The Audio Half Never Reaches YouTube

*"Es wundert mich noch immer, dass ich den Download machen muss, obwohl das erste MP3 von unserer App automatisch geladen
wurde."* Not YouTube's bot check -- the download stops one step earlier, on this machine's own build, and the reason is a
comment in `release.yml`:

```
# ffmpeg is deliberately NOT bundled -- it is 37 MB of the EXE, and it
# serves one feature that does not currently work
```

`youtube.missing()` is checked BEFORE yt-dlp runs, so every EXE GitHub Actions has produced since reports **"ffmpeg was
not found -- put ffmpeg.exe next to MySician.exe"** and never asks YouTube anything. The bot check may also be waiting
behind it; nothing has got far enough to find out.

**The decision that produced this is now stale, and that is the finding.** It was dropped because the audio feature "does
not currently work" -- and the audio feature has since fixed a song outright: audio from the video Songsterr timed against
is what made From The Heart Of Darkness sync (*"Mit dem neuen Download laeuft Heart of the darkness Synchron"*). A feature
that repairs a sync nothing else can repair is worth 37 MB, or worth one file copy.

**It needs no rebuild either way**, which is why the cheap half is tried first: `_search_folders` looks beside the
executable, so `ffmpeg.exe` dropped next to `MySician.exe` works on the build he already has -- and that is the sentence
the screen already prints. What it does NOT print is where to get one, which is the "half a message" fault that chapter
fixed once already for a player who is not a developer.

## A Hand-Set Point Made The Whole Song Manual

*"Mir ist nie klar, ob ein manueller Sync mich zwingt den ganzen Song manuell zu syncen oder wann wir wieder auf die map achten."*

**Nothing in the design forces that, and the code did it anyway.** A point set with `Shift+S` joins the SAME list the measurement
filled, and between any two points the map interpolates -- so one correction by ear is local and the measured points carry the rest.
That is the answer to his question, and it was false near the point: `_set_sync_point` replaced everything within
`MIN_SYNC_SPAN_MS` (30 s), a rule written when a song's whole sync was two hand-set points and the correction between them was ONE
rate. A bar map puts a point every five seconds.

Measured on his own Parkway Drive map (42 points):

| `Shift+S` at | measured points deleted |
|---|---|
| 0:00 | 5 of 42 |
| **0:23** | **8 of 42** |
| 1:00 | 13 of 42 |

His own panel said `replaced 9 point(s) closer than 30 s to this one` after one press -- a minute of measurement for one correction,
at exactly the place a player corrects first, which is why pinning one point felt like being made to do the whole song.

- **Two kinds of point, two rules** (`_replaced_by`). A HAND point within 30 s is one correction made twice and the newer wins, which
  is the old rule where it was right. A MEASURED point is dropped only when it CONTRADICTS the new one.
- **"Contradicts" is derived, not fitted**: `SyncMap` clamps a segment's slope to `MAX_RATE`, so a pair demanding more than that is
  not two readings but a contradiction the map could not express anyway. On his map that drops 2 points where the span rule dropped 8.
- **Which anchors are HIS is stored** (`song_mp3_hand_anchors`), as its own `song_*` dict rather than a third element on each anchor:
  the pair is what `SyncMap`, the sidecar, the merge and every settings file already written expect. Being a `song_*` dict is what
  carries it through `forget_song`, `rename_song`, the sidecar and `merge_stats` without anyone writing the name down.
- **`set_mp3_anchors_for` prunes the marks**, so `Ctrl+S`, `Ctrl+Shift+S` and picking another recording drop them for free. A caller
  that forgot would leave a measured point wearing somebody's hand, and the next press 30 s away would delete it.
- **And the line says what it did**: `replaced N point(s) that disagreed with it — the rest of the map is untouched`.

## Two Measurements, One Failure Each, And The Default Could Only Pick One

*"Ja zu beidem."* The default set a week ago REWROTE an undecided song's source to `songsterr`, which by design never falls back. Two
of his songs, one failure each:

| | the listening | the bar map |
|---|---|---|
| Parkway Drive, "From The Heart Of Darkness" | 12 of 42 windows -- **stores nothing** | 17 of 43, 42 points |
| Eva Under Fire, "Blow" | 23 of 24, 7 points | **2 of 24 -- stores nothing** |

So neither is right alone, and the old default left Eva Under Fire with no sync at all while the panel said the player had chosen it.

- **`auto` takes the MAP first and falls back to the listening.** The map is a file read beside the tab and cannot fail; the listening
  is seconds of FFT that sometimes reads nothing -- and this runs by itself when a song opens, which is what made the instant answer
  the right first one. That half of last week's reasoning stands; what was wrong is that it was spent writing a setting instead of
  changing what `auto` means.
- **Nothing is written behind the player's back any more.** `_default_to_the_bar_map` is gone, so an undecided song stays `auto` and
  `Alt+S` still decides for a song he has an opinion about. An explicit `listen` or `songsterr` is still obeyed ALONE: falling back
  there would be the app deciding again, which is the thing he reported.
- **A stored `songsterr` is turned back into `auto` once, on load.** Most of them are the rewrite rather than a choice, and the
  migration is safe because `auto` now tries the same map first -- the only thing it gives back is the fallback. One flag, so a
  deliberate Alt+S choice stays, exactly as the automatic gate's repair is guarded.
- **When neither fits, the MAP's answer is reported** -- it carries the break lines and the video that settles them -- **and it says
  the listening was tried too** (`and the listening kept 4 of 40`). Without that the player reads "the bar map does not fit" and
  presses Alt+S for the thing that has already failed.
- **`_sync_fits` is one predicate**, used by the fallback and by the storing, so they cannot disagree about what counts as having
  worked.

## A Correction By Ear Belongs On TOP Of The Map, Not In It

*"Will ich das überhaupt? Eigentlich müsste die App prüfen, ob es dazwischen trotzdem die map nutzt oder nicht. Es ist einfach zu viel Handarbeit
für mich."*

He was right, and the thing he was questioning was a sentence of mine that was false. `Shift+S` dropped its point into the measured anchor list,
where one of two rules had to decide what to do about the neighbours — and **both are wrong, in opposite directions:**

| | what one press does to a bar map with a point every five seconds |
|---|---|
| the 30-second rule (before) | deletes **5 to 13 measured points** — a minute of measurement for one correction |
| the contradiction rule (after) | deletes nothing, and is itself undone within five seconds |

Simulated on the second, with a +350 ms correction at 0:20:

| song time | 0:15 | 0:18 | **0:20** | 0:22 | 0:25 |
|---|---|---|---|---|---|
| correction applied | 0 ms | 210 | **350** | 210 | **0** |

**A triangle five seconds wide.** The reason is arithmetic: a measured point five seconds away differing by 350 ms implies 7 %, under
`MAX_RATE`, so it is not a contradiction, it survives, and it pulls the correction straight back to the map's value. One `Shift+S` on a
bar-mapped song was worth nothing at all.

- **So the correction is a second LAYER.** `SyncMap` takes a third argument and `base_offset_ms` is generalised from one constant to several
  points: the map keeps its shape everywhere and the hand bends only the residual. Between two corrections the bend is the line joining them.
- **One correction is a constant over the whole song, which is exactly what the stored offset always was**, so this is a strict generalisation
  of it rather than a new kind of thing — and that is asserted, not reasoned: one correction and one `base_offset_ms` of the same size give the
  same answer at every millisecond of a real map.
- **Held outside the outermost correction, where the map EXTRAPOLATES.** The two layers do different things outside themselves and both are
  right: a recording drifting at the last measured point is still drifting after it, while a slope fitted to two observed residuals would
  invent drift the map underneath is already carrying. At the rate the player described (350 ms at 0:10, 120 ms at 1:10) an extrapolated
  correction reaches zero at 1:01 and keeps going.
- **Both layers are evaluated into ONE curve**, because the inverse has to be exact and the total is what the rate clamp must bound. One
  interpolation cannot express two different outside rules at its ends, so two **sentinels** an hour outside carry the true value there and the
  outer segments already have the right slope. Without them a song with corrections and no map extrapolated them, and **500 ms read as 1038 ms
  two minutes later** — which is how this was found.
- **`rates()` answers over the total and `covers()` only over the measured points.** The first is what the app is APPLYING (the run log's
  `mp3_sync_sections`, the panel's figures) and a correction is evidence about the recording too — the player heard it drift. The second is
  explicitly about where somebody measured, and a correction by ear is not that.
- **Re-measuring drops them, and says so**, the same rule the nudge already loses on that path: a correction describes a residual of the map it
  was set against, and the new measurement may not carry the same bias. Dropped in `set_mp3_anchors_for`, so `Ctrl+S`, `Ctrl+Shift+S` and
  picking another recording all do it for free.
- **The two are said APART** — on the panel, in the help page's own column, and in the run log (`mp3_corrections` beside `mp3_sync_points`).
  They are fixed in different places: `Ctrl+S` measures the first again and `Shift+S` adds to the second, and a single count of "17 points"
  cannot say which of them a player is looking at.
- **`_mp3_plan` was deleted rather than left tested and unused.** The rate stopped going into the stretched build a while ago, so it had no
  reader in the app at all and `rates()` answers the same question — the fault this file has already written up for `system_pitch` and `PAPER`.
- **`song_mp3_hand_anchors` goes with the rule it existed for**, and there is no migration: it shipped a week ago and cannot have been written
  yet.

## The Bar Map's Own Windows Already Measured Its Error

*"Schaffen wir es die Map zu nutzen und mit dem Listening und meinen Korrekturen zu kombinieren. Das Listening nimmt was es von mir und der map
hat und ergänzt nur?"*

Yes, and it needed no second measurement: **the listening has already run inside the bar-map fit.** `align_to_bar_times` warps the tab through
each candidate map and `drift_curve` reads the warped tab against the recording — and `_fit_one` then took the **median** of those per-window
lags and threw the rest away. The rest is the map's own error, window by window.

Scored on windows the curve was NOT fitted to (every other one, fitted on the rest):

| | one constant (as it was) | plus the residual curve |
|---|---|---|
| Parkway Drive | 91 ms median / 200 ms p90 | **4 ms / 9 ms** |
| Eva Under Fire | 88 / 148 | **8 / 16** |
| Dry County | 183 / 345 | **12 / 50** |

**A factor of 15 to 25, and all three under `AUDIBLE_MS` at the ninetieth percentile where the constant-only version is over it on every song.**
That is the 80-92 ms against 8-16 ms this file records for Songsterr's map against the listening — closed, on the bar-map path, out of numbers
that were already there.

- **TWO filters, because they answer different questions.** `BAR_MAP_AGREE_S` ties a window to THIS map's constant, which is what keeps a window
  past a break out: a 10 s residual there is the two files parting company, and letting it in would warp the map rather than refine it.
  `usable_rows` then drops what the listening itself refuses — a window that could not tell one chorus from another, and a spike within its own
  section.
- **Held outside the windows that measured it**, for the same reason the hand corrections are: the map underneath carries the drift where nobody
  could read anything.
- **It costs nothing to track and nothing in refused bar lines.** The follow loop's worst lag is unmoved (Parkway 237 → 237 ms, Eva 17 → 17,
  Dry County's 1.5 s is its break either way) and `_without_spikes` drops **17 of 149** bar lines on Dry County with the residual and 17 without.
  Points go 40 → 44, 23 → 25 and 132 → 138.
- **The panel's own claim had to be retracted with it.** It said *"coarser than listening (80–90 ms against 10)"*, which was true of one constant
  and is a lie about a refined map. It now says how many windows refined it and how much disagreement was taken out, and a report that carries
  no refinement says **"not refined"** rather than implying one.

**And the idea this replaced is refuted rather than shelved.** The plan was to seed `drift_curve`'s ±40 s lag search with the bar map as a prior,
so the listening would refine rather than search blind. Measured: restricting the choice to ±2 s of the map's prediction gains **one** window on
Parkway and four on Dry County. The first run of that probe said 31 of 43 against 17 — and that was `RUNNER_UP_GUARD_S` (5 s) leaving **no lag
outside the guard**, so `margin` came back as `score + 1` and every window passed. **The margin filter switching itself off, not the listening
improving: the ninth time in this project a measuring instrument has measured itself.** What the windows that fail actually fail is the margin,
and narrowing the search cannot help with that. The whole prize comes from warping the TAB, not from narrowing the SEARCH.

**Two numbers of my own were wrong and are corrected here.** I reported Eva Under Fire's bar map agreeing with 2 of 24 windows and Parkway
Drive's listening keeping 12 of 42 — both measured with ONE track where the app reads every pitched track (`chroma_of_tab_file`). Read as the app
reads them: Eva's bar map is **24 of 24** and Parkway's listening is 25 of 47 at a scatter of 2112 ms. The default that was changed on that
evidence still stands on its own argument (the map is a file read that cannot fail; the listening is seconds of FFT that sometimes reads nothing),
but the evidence given for it was not evidence.

## Five Corrections In One Minute, And One Survived

*"Da waren jetzt aber viele Korrekturen in der ersten Minute nötig. Jetzt passt es momentan. Können wir mir hier irgendwie etwas manuelle
Arbeit abnehmen?"* His log says `mp3_corrections 1 38s:+50ms` — **one**, for a minute of work, and that is not him giving up. It is a rule of
mine from the day before deleting each press as he made the next.

`_replaces_correction` dropped any stored correction within `MIN_SYNC_SPAN_MS` (30 s) of a new one. Simulated over what a player actually does
in the first minute of a song that drifts:

| pressed | kept under the 30 s span | kept under the bound below |
|---|---|---|
| 10s:+40  20s:+90  30s:+60  40s:+120  50s:+80 | **1** — `50s:+80` | **5** |
| 36s:-40  39s:+350  43s:+270  50s:+70 | **1** — `50s:+70` | 3 |

**The span came in from the days when two hand points WERE the whole correction**, and there it was right: the offset moves in 10 ms steps, so
a pair five seconds apart implied any speed at all and the last keypress would have invented the song's whole rate. On a layer sitting over a
map that already carries the rate, that argument is gone — and nobody re-derived it when the layer was built, the day before.

- **The bound is `SyncMap`'s own clamp, read rather than re-fitted.** Between two corrections the curve bends by at most `MAX_RATE`, so a pair
  demanding more than 10 % of the gap is not two readings: it is one the map cannot express, and keeping both would TRUNCATE the correction
  just demonstrated. Inside that bound both are residuals the map carries happily. `CORRECTION_BEND` is `syncmap.MAX_RATE - 1.0` and not a
  number of its own.
- **It is the same rule by a better route for the case the old one got right.** Two presses at one spot, and a wild correction half a second
  later, replace under both — which is why `test_a_pair_the_map_cannot_express_keeps_only_the_newer` passes on the unfixed code and is the
  control.
- **A 20-second disagreement is refused outright rather than clamped.** `test_an_impossible_pair_is_left_out_of_the_plan` asserted a section
  clamped to `MIN_RATE`; the older correction is simply dropped now, which says the same thing without storing a rate nobody demonstrated.
- **`MIN_SYNC_SPAN_MS` is deleted rather than left with no reader**, the fault this file has written up for `system_pitch`, `PAPER` and
  `_mp3_plan`.

**What this does NOT fix**, and it is the other half of his minute. His 42 stored points read `36s:-38ms  39s:+351ms  50s:+71ms` — a **389 ms
spike at 39 s**, which is both of the `+11.11 %` clamped sections in that log and most of `mp3_worst_pull_ms 609`. The picture is pulled at 5 %
of real time, so a 389 ms step needs eight seconds to track and is gone in three: it never arrives, and he corrects it by hand. `_without_spikes`
cannot see it after the thinning (its neighbours are 3 s and 11 s away, where `MAX_DRIFT_RATE` allows 550 ms), and applying the same test to the
kept ROWS instead drops **0 spikes on all four** of the songs here. So the filter that would catch it is unvalidated on anything I have, and the
next move is his current recording rather than a threshold.

## A Pull Writes The Ref, Never HEAD

The same log's first line: `build 4b2a0976 inspiring-wozniak-x09i60 2026-11-07 14:48 (checkout)`. **The sha is today's commit and the date is
a fortnight old**, so it reads as a player running a build from two weeks ago — and it nearly had me tell him to pull a branch he was already
running, with a sentence of mine built on a log I had misread.

`_from_git` took **`.git/HEAD`'s mtime**. A `git pull` that fast-forwards a branch writes `.git/refs/heads/<branch>`; HEAD is only touched when
somebody switches branch. Reproduced on this machine in one command: HEAD 11:03, the ref 16:13, the stamp 11:03.

- **The date comes from the file the SHA was read from.** One line, and it makes the two halves of the stamp describe the same moment.
- **And a fresh clone had no stamp at all.** Its refs are packed, so the loose read raised and the whole function returned `""` — `unknown
  build` on a tree somebody has just cloned, which is the one answer this module exists to avoid. `packed-refs` is read as the fallback, and
  stamped from `packed-refs` rather than HEAD: for a clone that file was written when the commit arrived, where HEAD's mtime can be far older.
- **Both are asserted on a `.git` built by hand with HEAD deliberately older than the ref**, because that is what a pull leaves behind and no
  real checkout here can be put into that state on purpose. Both fail on the unfixed code.

## The 389 ms Was Songsterr's Bar 22, And No Filter Of Ours Can Reach It

*"Ich hab ohne Gitarre gesynct. Um Bild und Ton zu syncen - brauche ich keine Gitarre."* Correct, and it retracts the first thing I said
about his log: the laptop microphone explains `hits 22`, and nothing at all about the sync. He sent the recording, and **it is the same
master I already had** — 308.50 s against 308.46, a 320 kbps rip of the 192 kbps one, agreeing to within encoder padding. Every number I
asked him for was already on this machine, and the stored points reproduce from it exactly: `0s:+52  5s:+25  10s:+58  17s:+25  22s:+48
36s:-38  39s:+351`.

**The excursion is in Songsterr's own map and it is not a spike.** Their bar 22 is timed at **1.270 s** where every other bar of that song
is 1.71-1.79 and the tab's own grid is a constant 1.714:

| bar | song | Songsterr's step | offset | what the line between its neighbours wants |
|---|---|---|---|---|
| 21 | 36.00 s | 1.730 s | −38 ms | +192 |
| **22** | **37.71 s** | **1.270 s** | **+406** | +156 — **dropped, correctly** |
| 23 | 39.43 s | 1.770 s | +351 | +356 |
| 24-31 | 41-52 s | 1.74-1.79 s | +305 → −2 | each within 25 ms of its neighbours' line |

`_without_spikes` convicts bar 22 and nothing else, which is right: bars 23-31 are each about **56 ms long against the tab's 1.714 s — 3 %**,
inside `MAX_DRIFT_RATE`, so the error walks back to zero over ten bars and no point in it is an outlier. **A one-bar fault that self-corrects
over ten is a plateau, and a filter that refuses outliers cannot see a plateau.** Convicting it would mean refusing 3 % drift, which is the
thing a bar map exists to follow.

**And the refinement cannot see it either, which is structural rather than a threshold.** `residual_curve` reads 20 s windows at a 6 s step; a
bump 17 s wide and 390 ms tall is averaged away by a window longer than itself. Measured — the refinement moves that point from **+382 to
+351**, and the windows either side of it read a flat −0.05 s.

**What a 5 s window says where it is confident at all** (margin over 0.08; 60-70 % of them are ambiguous or match the wrong repeat, which is
the Dry County warning holding):

| | 43.5 s | 44.4 | 45.4 | 46.4 |
|---|---|---|---|---|
| the recording | **+213** | **+196** | **+155** | **+144 ms** |
| the listening's stored map | +199 | +193 | +184 | +180 |
| **the bar map** | **+248** | **+226** | **+199** | **+172** |

So the bar map is 30-70 ms out there and reads **+335 at 40 s where the recording says +220** — and that 390 ms excursion, which the picture
is pulled across at 5 %/s, is both `+11.11 %` sections and most of the `mp3_worst_pull_ms 609` in his log.

**But "switch that song to the listening" is NOT the conclusion, and the measurement is what stopped it.** Scored held out — the listening
fitted on half the windows and read on the other half, truth being a confident window agreeing with its own neighbourhood to 300 ms:

| | median | p90 |
|---|---|---|
| the bar map as it ships | **101 ms** | **165 ms** |
| the listening, fit on the even windows | 89 | **3701** |
| the listening, fit on the odd windows | 110 | 168 |

**Over the whole song the two are even**, and the listening's tail is the worse of the two. The bar map's advantage is not accuracy, it is
that it never collapses. So the difference between them on this song is LOCAL — 36-52 s, where the bar map is wrong and the listening is
right — and the tool for a local error is the thing he was already using: `Shift+S`, which as of this morning no longer deletes the
correction before it.

- **A loose truth filter flattered the listening by a factor of three** (32-39 ms at a 1 s neighbourhood tolerance against 89-110 at 300 ms),
  because at 1 s it keeps windows the listening's own points were fitted beside. **Tenth time in this project that the measuring instrument
  needed measuring first**, and the tell was the same: the bar map's apparent worst error was at 196 s, where its own bar steps are a regular
  1.72-1.78 and the WINDOW reads −2392 between neighbours at −3690 and −3476. The window was the outlier.

### And one number from this morning has to be narrowed

The chapter above reports the residual refinement at **4 ms / 9 ms** held out on this song. That figure is right about what it measures —
re-measured on both rips it is **12-14 ms median, 26-28 ms p90** — and it measures `constant + residual`, the FITTED CURVE. The **stored
map** carries Songsterr's bar shape as well, and that reads **101 ms**. The refinement removes the constant's error (109 → 12 ms) and cannot
touch a bar line Songsterr placed wrongly. So the claim is "the refinement is worth a factor of eight on the constant", not "the stored bar
map is accurate to 9 ms" — and the second is what a reader would have taken from it.

## A Second Computer Fails Every Feature At Once

*"Ich habe nun mein Macbook Air. Was muss ich alles downloaden und installieren? Was bauen wir als erstes um, damit ich testen kann?"*

**Nothing needed porting, which was measured before it was answered.** Searched for `sys.platform`, `os.name`, `winreg`, `startfile`,
`APPDATA` and a drive letter: the whole package has **one** platform branch, `ffmpeg` against `ffmpeg.exe`, and it is already right.
`~/.pickhero`, the sidecars, the both-separator split in `mp3_path_for` -- all of it is POSIX-clean, and there is not a single
`subprocess` call anywhere in `pickhero/`. So the first move on a new machine is to start it, not to rewrite it.

**What the dependencies really need there, from PyPI rather than from memory:**

| | macOS arm64 |
|---|---|
| pygame, numpy, resvg-py | wheels |
| verovio | wheel, macOS 13+ |
| sounddevice | universal2 wheel, PortAudio bundled |
| pyguitarpro | sdist, pure Python |
| **aubio** | **no wheel at all -- one sdist, 0.4.9, from 2019** |

So the one install step nobody would guess is a **compiler** (`xcode-select --install`). And **python.org rather than Homebrew**, because
python.org bundles Tk and Homebrew's Python needs `brew install python-tk` -- Tk being the one dependency that is not a wheel, and the
only thing the clipboard keys and the file chooser have under them.

**And then it failed anyway, on the one thing a build measured HERE could not see.** This chapter first said *"built here to check the
rest of the fear was unfounded: aubio 0.4.9 compiles against numpy 2.4 on Python 3.11"* -- true, on Linux, with gcc, and worth nothing
about his machine:

| | |
|---|---|
| aubio declares its ufunc loops | `void (*)(char **, npy_intp *, npy_intp *, void *)` |
| numpy declares them, in **1.26 and 2.x alike** | `npy_intp **const** *` |
| gcc | a warning -- builds |
| **clang 16+** | **an error -- stops** |

So the compiler was installed and the install still died, with 75 lines of output whose last two name a function pointer. **Pinning numpy
does not help**, which is the first thing anybody would try: the `const` has been there since 1.26. What it really is is the const
qualification of two parameters -- ABI-identical, the same generated code -- so it is downgraded to a warning:
`CFLAGS="-Wno-error=incompatible-function-pointer-types"`.

- **The fix lives in the doctor's own advice** (`AUBIO_FIX`), named for aubio alone and asserted to be, because the compiler line on its
  own is half an answer to a player who is not a developer -- the same fault as *"ffmpeg was not found"* without the fix beside it.
- **The lesson is the one this file keeps paying for, in a new place: a control run on the wrong PLATFORM is not a control.** gcc and
  clang disagree about this exact diagnostic, so the only honest thing the Linux build established is that aubio's own sources are
  intact. Saying "it compiles" of a machine that was never asked is the same shape as the frame figures measured on the sparsest song in
  the folder.

### The doctor, and why it is a tool rather than a chapter

Every one of those fails the SAME way: the app starts, draws a frame, and quietly does nothing. That is this file's oldest lesson at the
scale of a whole machine -- *a feature that cannot be seen working is indistinguishable from one that does not work* -- and the first
session on a second computer is otherwise spent photographing a screen and typing the error back. `tools/doctor.py` answers twelve
questions in one pasteable report.

- **Nothing in it may raise.** A doctor that dies on the first missing dependency cannot report the other eleven, so every check catches
  everything, the reason is REPORTED rather than swallowed, and no dependency is imported at module level. Run with nothing installed at
  all it still prints twelve lines and names the fix on each.
- **It says what it MEASURED, not whether it passed.** "ok" with no number cannot be compared against the other machine, which is half of
  what this is for.
- **It goes through the app's own code wherever there is some** -- the input resolver, `output.describe()`, `_engraver_state()` on a
  thread, the clipboard seam -- so it can never pass something the app then fails. Two readers of one answer is how they come to disagree.
- **The microphone is checked twice on purpose.** The raw read says whether the DEVICE delivers anything; the capture path says what the
  resolver makes of it. A guitar in input 2 arriving as silence is a fault this project has shipped once, and only the independent read
  tells it from a device handing over nothing.
- **Exact zeros are the one rule with a number in it, and the only one worth a test.** A room never measures exactly zero, so digital
  silence is a refused permission, a muted input or an empty socket -- never quiet playing. `mic_verdict` is separate from the device for
  that reason, which is also the only way it can be tested on a machine with no audio device. Below `QUIET_PEAK_DB` it warns instead,
  reusing the knee measured by attenuating a real take rather than inventing a second threshold.
- **Retina is measured, not judged.** It prints the desktop size, the window size and the drawing surface size; equal window and surface
  on a 2x screen means the picture is being scaled up, and whether that reads as soft is for the eye in front of it. Two days went on a
  sharpness complaint that was neither the frame rate nor the machine, so the numbers come first and the verdict comes from him.

**Running it found five faults in it that reading it had not**, which is the whole argument for a tool over a checklist: `songs_path` is a
method and not a property (so the check raised, and the catch-all turned that into a line rather than a stack trace -- the rule paying for
itself on its first run); pygame's import banner landed in the middle of the report; four of the eight packages carry no `__version__` and
came back as `aubio ?`; the macOS advice printed on Linux; and the songs folder was reported as a relative path nobody could find.

**What is NOT built, and named so it is not mistaken for an oversight:** no Mac bundle (`build.bat` and `pickhero.spec` are Windows, and
running from a checkout needs neither), and no Cmd-for-Ctrl mapping -- the physical Ctrl key exists, and the real keyboard problem on a
MacBook Air is that **PgUp, PgDn, Home, End and Del do not exist at all**: the practice speed is fn+Up/Down and deleting a song is
fn+Delete. That works, it is awkward, and it is a measurement of his hands rather than of the code.

## Tk And SDL Cannot Share A Process, And The Except Clauses Were Decoration

*"Python crasht"* -- after eight green checks, the doctor's own clipboard probe killed it:

```
*** Terminating app due to uncaught exception 'NSInvalidArgumentException',
    reason: '-[SDLApplication macOSVersion]: unrecognized selector sent to instance'
    5  libtk8.6.dylib  GetRGBA
    6  libtk8.6.dylib  TkpGetColor
    19 _tkinter...so   _tkinter_create
```

**Tk asks `NSApp` for `macOSVersion`, and `NSApp` is SDL's.** pygame installs its own `NSApplication` subclass as the one
and only application object; `macOSVersion` is implemented by Tk's `TKApplication` and by nothing else, so the
Objective-C runtime raises -- with **no Python frame in the call stack to catch it** -- and `abort()` follows. So the
`try/except Exception` wrapped round all three Tk call sites was decoration on macOS, and `Ctrl+C`, `Ctrl+V`, `Ctrl+U`,
`Shift+U`, `Ctrl+I`, `Ctrl+E` and the settings screen's songs-folder row were each one keypress from killing the app with
no traceback Python could print.

**Nor is it an ordering problem**, which is the first fix anybody reaches for: whichever toolkit installs `NSApp` first,
the other one's selectors are missing from it. That half is reasoning rather than measurement -- what is measured is that
Tk second aborts.

So on darwin the three things Tk was for are asked of the system directly (`ui/macos.py`), and the rest of the tree is
untouched: Windows and Linux still open the Tk window, asserted rather than assumed.

- **`pbcopy` really writes the bytes to the pasteboard**, which is the one thing Tk never did. Tk registers as the
  clipboard's OWNER and serves the text on demand -- the whole reason `put_clipboard` has to keep a hidden window alive
  for the life of the process, and the reason `clipboard_text` must build a throwaway one or read back this app's own
  last copy. **On macOS there is nothing to own**, so there is no owner window and the read cannot come back stale. Both
  are asserted: `_owner` stays None, and a write followed by somebody else copying reads back the other copy.
- **`osascript` opens the system's own chooser**, in its own process, so it comes up in front without the `-topmost` hack
  Tk needed on Windows. `POSIX path of (...)` is not optional -- without it AppleScript answers
  `alias Macintosh HD:Users:...`, which is not a path anything here can open.
- **A song's own name reaches the AppleScript SOURCE**, so a name holding a quote would end the literal and leave the
  rest of it as script. `_quoted` escapes the backslash first and the quote second, and the test runs a hostile prompt
  through the real call and requires exactly two unescaped quotes in the script -- the payload present as TEXT.
- **Cancelled is "" and so is everything that went wrong**, which is the rule the Tk version already had: osascript exits
  -128 on a cancel, and the caller does the same thing about both.
- **A clipboard failure is still REPORTED** rather than swallowed. "no clipboard support", "the clipboard is empty" and
  "pbpaste failed" are three different problems, and `last_error` is what the next screenshot has to carry.
- **The subprocess is the first in `pickhero/`**, and `build_info`'s refusal to use one does not generalise: that is asked
  while the window is coming up, where this is a keypress that is already going to block on a human.

**And the doctor had to stop opening Tk before it could report this.** A diagnostic that is killed by the fault it exists
to find is worth nothing -- it had named the Tk/SDL collision as the likeliest Mac problem in its own docstring and then
aborted on it, eight checks in, taking the four checks after it with it. On darwin it asks for `pbcopy`, `pbpaste` and
`osascript` and then runs the same round trip through the app's own seam. The test puts a `tkinter` in `sys.modules`
that **raises on being touched at all**, the way the real one behaves, so "never reaches Tk" is a property rather than a
reading of the source.

**Ten of the twenty-four tests fail on the unfixed code, and the fourteen that pass are the controls** -- the `macos.py`
arithmetic, and the non-darwin path that must not change.

## The Fix It Named Was A Windows Download

The first clean doctor report off the Mac had one line that is advice nobody can act on:

```
[warn] ffmpeg      ffmpeg was not found -- run: python tools/fetch_ffmpeg.py
```

`fetch_ffmpeg.py` pulls gyan.dev's build, whose archive holds **`bin/ffmpeg.exe` and nothing else** -- so on a Mac that
command copies an ffmpeg already on PATH (fine) and otherwise downloads 80 MB to fail on "not in the archive". The
sentence exists precisely because *"ffmpeg was not found"* without the fix beside it came straight back from the player
once; it then named the wrong fix on the one platform where the fix is different.

- **`missing()` answers per platform**, so the DOWNLOAD SCREEN says it too. The doctor was printing `On a Mac: brew
  install ffmpeg` as a line of its own, which was right and in the wrong place: the app is where a player reads this.
- **The fetcher says so instead of spending the 80 MB.** A tool that cannot work here is a tool that says which one does.

**And the report could have died on a hyphen.** Every literal in `doctor.py` is cp850-safe and `tests/test_spec.py`
enforces it -- but the report also prints DATA: a device name, a song title, a package version, and `missing()`'s own em
dash. cp1252 holds one and cp850, the German Windows console's page, does not, so twelve computed answers would be
replaced by a traceback because of one character in a string nobody wrote here. `sys.stdout.reconfigure(errors="replace")`,
the same fix and the same reason as `coach.py`: **the literals are a rule that can be held and data is not, so the stream
forgives.** It bit neither machine yet -- the Mac's terminal is UTF-8 -- and the Windows laptops are what this tool is for.

## A Mac Holds Down A Different Key, And Cmd+C Was Raising The Noise Gate

*"2. du meinst a+c oder? geht beides nicht aktuell"* -- `Ctrl+C` and `Ctrl+V` on the MacBook. **The doctor had already
answered half of it**: `clipboard ok -- pbcopy and pbpaste, and a copy reads back`, which is the real round trip through
`ui/clipboard.py`. So the pasteboard works and the failure is the KEY.

**And `CLAUDE.md` had argued against the mapping on reasoning rather than on a measurement**: *"no Cmd-for-Ctrl
mapping -- the physical Ctrl key exists"*. The first report from that machine overturns it, the same way round as the
loop breath -- one sentence from the person holding the keyboard outranks an argument nobody measured.

**It is a repair rather than a new binding, which is the half worth saying.** A Cmd press sets `KMOD_META`, so
`ctrl_held` said no and the key fell THROUGH to its unshifted twin:

| on a Mac today | what it did |
|---|---|
| **Cmd+C** | **raised the noise gate** (the plain `C`) |
| Cmd+Z | toggled vsync |
| Cmd+S | opened the sync panel |
| Cmd+N | changed the sort order |

That is `Shift+C` falling through to the gate, with a different modifier -- a fault this project has already shipped
and fixed once.

**And the helper could only reach one keybinding, which is the third instance of the fault its own file warns about.**
`keys.py`'s docstring says *"a helper that closes a class of fault only closes it where it can be reached"* -- and
`ctrl_held` was reached from **1 of the 14** places that read Ctrl. The other thirteen asked `event.mod & KMOD_CTRL` by
hand, so teaching the helper about Cmd would have fixed `Ctrl+PgUp` and nothing else. All fourteen go through it now,
and the two hand-written `KMOD_SHIFT` reads in the song list went with them.

- **`CTRL_MODS` is public for the one caller that reads the LIVE modifiers** rather than an event's: `_nudge_backing`
  is handed `get_mods()`, so `ctrl_held` does not fit it and the mask does.
- **Only on darwin.** On Windows and Linux the Meta key is the Windows/Super key and means something else entirely.
- **The property is asserted over the SOURCE, not over the fourteen handlers** (`TestNobodyReadsCtrlByHand` parses
  `ui/*.py` for `event.mod & KMOD_CTRL`), because what has to hold is that a site added tomorrow comes under the helper
  by being a Ctrl reader rather than by anybody remembering. It carries its own control that the check can fail.
- Five of the twelve tests fail on the unfixed code; the seven that pass are the controls -- Ctrl still working, Meta
  still meaning nothing off darwin, and a bare letter still a bare letter.

**And a mechanical refactor nearly changed what a key MEANS.** Converting the thirteen sites, I rewrote
`_set_new(bool(event.mod & KMOD_SHIFT))` as `_set_new(not shift_held(event))` -- inverting it, to match `Ctrl+M`'s
own asymmetry. The screen's own footer settles it: `Ctrl+N: not new (Ctrl+Shift+N: new)`, so the original was right
and documented. **A refactor that reads one of two sites and makes them agree is a behaviour change**, and the only
thing that caught it was reading the footer rather than the sibling.

## A Synth Inside The App, Because A Port Is Only A Wire

*"Midi output B und Sh+B gehen nicht."* The chapter below diagnosed that correctly as a platform gap and then offered the wrong
remedy: Homebrew, fluidsynth, a 150 MB soundfont and a background process per sitting, for a player whose `brew` is not even
installed. **The player's own next sentence is what overturned it**, and it inverts the one judgement I had put in writing.

*"Ich benutze B und Shift+B, wenn ich etwas langsam uebe. In diesem Fall ist das MP3 kaum zu gebrauchen."*

| at 60 % practice speed | |
|---|---|
| the recording | a WSOLA copy: the level wobbles about 1 dB, the top of the band is 3-4 dB down, and he reports it as barely usable |
| **MIDI** | told a position, plays the events at it -- **exact at every speed, nothing is stretched** |

I had written that a simple synth would be *"worse than a real recording for the band"*. That is true at 100 % and **false at the
speed these keys are actually used**, which is the only speed they are used at. So an install-free synth is not a consolation
prize: it makes the better path reachable on every machine instead of on the one platform that happens to bundle a wavetable.

**The seam is one method.** `MidiPlayer`'s entire output surface is `write_short(status, data1, data2)`, so an object with that
method drops in where the port is opened and `BackingTrack`, `MidiPlayer`, `_midi_all()`, every transport call, `play_click`,
`_silence` and the `Shift+A` panic path are all untouched. `audio/softsynth.py` is a second kind of OUTPUT, not a second code
path through the app.

- **The real port wins wherever there is one.** The GS Wavetable Synth sounds better than anything here, so Windows is
  bit-for-bit what it was. The cost is named rather than hidden: the same key sounds different on the player's two laptops.
- **The guide sits in front and the band sits back**, because he runs both at once (*"sehr wohl B und Sh+B"*). One fixed balance
  rather than two volume rows -- a setting that ends up at zero looks exactly like a broken feature. The brightness carries it as
  much as the gain: the guide gets six harmonics and the band three, and the test measures the spectral centroid rather than
  asserting a number.
- **The role cannot be derived from the messages, so it is carried by the object.** The guide and the band are extracted by the
  same function with the track filter inverted, so the guide's notes arrive on the CHANNEL the band would have used.
  `MidiPlayer` gains a `role` and the synth hands out a tagged view per player -- which is also strictly better than a real
  port, where `_silence` on a shared device means a guide pause takes the band's notes with it.
- **A role-LESS message stops every part**, because that is what `panic()` sends: it writes to the shared object on purpose, so
  a player dropped without being closed cannot leave anything sounding. Getting it the other way round is a `Shift+A` that
  silences the band and leaves the hum.
- **Percussion is a noise burst, not a pitch.** A simple synth cannot fake a kit, and a pitched tone on the drum channel is
  *wrong* rather than merely thin.
- **No General MIDI set.** 128 sampled instruments are the soundfont this app does not bundle; brightness following the written
  instrument's family is the most that can honestly be derived from a program number.

### The keys are swapped, and the player asked for it

`B` is the guide and `Shift+B` is the band now. *"Zuerst uebe ich mit Sh+B und dann spaeter mit B, damit es auch den Background
hat."* The part he is learning came first in the practice and second on the keyboard; the unshifted key is the thing reached for
first. Six tests in `test_guide_track.py` read the other way round because of it -- a rule change showing up as a failing suite
rather than as a surprise months later.

### Measured, and one of the four measurements moved the design

| | |
|---|---|
| a warm twelve-voice chord | **0.021 ms** |
| **a COLD twelve-voice chord** | **6.95 ms of a 16.7 ms frame** |
| rendering one note | 0.65 - 1.06 ms (a drum 0.06) |

Half a frame, on exactly the frames where new pitches first appear -- which in a song is the opening bar of every section. That
is the loop this display has had to move out of the frame four times already (the chord blocks, the note heads, the tab page,
the strip), so `SoftSynth.warm` renders the track's own pitches at song load instead. The set is exact: the track knows every
note and every program change, so nothing is built that the song does not play.

| song | events | warm | sounds | MB | 40 notes: cold -> warm |
|---|---|---|---|---|---|
| What's Up | 1066 | 12 ms | 21 | 5.1 | 3.67 -> **0.07 ms** |
| Born To Be My Baby | 3315 | 23 ms | 40 | 10.4 | 7.97 -> **0.08** |
| Kid Rock | 1301 | 14 ms | 27 | 7.2 | 8.62 -> **0.09** |
| Godsmack | 1814 | 9 ms | 11 | 3.5 | 2.03 -> **0.07** |

Nine to twenty-three milliseconds, once, on the frame that already parses the GP file and builds the engraving. `MAX_SOUNDS` is
128 against the 11-40 a real song reaches, which is a ceiling of about 27 MB.

### Four tests were broken on purpose, and one of them could not fail

Three of the four named the right test straight away: the stolen-channel check, the role-less panic, and the gain applied at play
time. **The Nyquist test passed with its own guard removed** -- it asked for a G7 at 44.1 kHz, where six harmonics still fit
under the Nyquist frequency, so there was nothing to alias. It renders at 8 kHz now and asserts that every strong peak is a whole
multiple of the fundamental, which a folded partial is not. **Ninth time in this project that a control could not contain the
thing it controls for**, and the only reason it was caught is that breaking the code on purpose is a step rather than an
afterthought.

And one test found a real fault before it ever ran on a speaker: **`astype(np.int16)` does not clamp, it WRAPS.** The noise
branch was not normalised, `standard_normal` reaches about four sigma, and an over-full drum sample comes back with its sign
inverted rather than merely loud. `test_nothing_clips` asks only that nothing exceeds 1.0.

### A test that always skipped was never a control

`test_the_backing_still_plays_the_whole_song` asserted `len(after._events)` -- and `MidiPlayer` has never had an `_events`, so
that line could only ever have raised. It never ran: on a machine with no MIDI port both players were None and the skip above it
swallowed the whole test. The built-in synth is what woke it up, and it failed on its own bug in the same minute.

### And the doctor's own verdict had to change with it

No MIDI port was a WARNING, correctly, because there really was nothing at the other end of the wire. The question is now WHICH
synth rather than whether one exists, so the check says which -- and still warns where even the mixer will not open, because that
really is silence. **The advice it used to print named a placeholder in brackets** (`<soundfont>.sf2`), which the player ran
verbatim, as anybody would; a test asserts that no bracket appears in it.

### Why There Was No Port To Begin With

*"Midi output B und Sh+B gehen nicht."* Not a bug: **a clean Mac has no MIDI output port at all.** "Microsoft GS Wavetable
Synth" is a CoreMIDI-equivalent destination on every Windows box, which is why `B` has made a sound there since the first day;
on macOS one exists only where hardware or an app provides it, and Audio MIDI Setup's IAC bus is off by default and is a WIRE
rather than a synth, so enabling it would list a port that makes no sound. That is why the app carries its own synth.

- **The doctor had twelve checks and none was MIDI** -- the one output this app has that can be entirely absent on a platform.
  `check_midi` names the ports and the one the app WOULD pick; it lists and never opens, because opening takes the device and
  that is `_open_shared_output`'s job. A warning rather than a failure.
- **The first remedy written here was wrong and is kept as a warning**: it told a player whose `brew` is not installed to
  install fluidsynth and a soundfont and leave a process running, and offered `U` as the alternative -- for keys he uses at
  slow speeds, which is exactly where the stretched recording is unusable. A remedy has to fit the machine and the moment it
  is read on.
## Four Problems, One Sentence, And A Query To Retype

*"Die Songsterr Suche bringt auf Mac keine Ergebnisse."* The search answered **"No results found"**, which is also what it answers
when the machine is offline, when a proxy refuses, and when the HTTPS handshake cannot be verified. `_fetch_json`'s own docstring
said so in as many words -- *"Returns None on any error"* -- so for three of the four the player was being sent to retype a query,
which cannot possibly help. The same fault as `clipboard.py`'s three problems and one return value, and it is fixed the same way:
`downloader.last_error`.

**The likeliest of the four is not about this app at all.** A python.org build ships its own OpenSSL and looks for root
certificates inside its own framework rather than in the system keychain, and the file that puts them there is installed by
`Install Certificates.command`, **which the installer does not run**. Until it is run, `cert_store_stats()` reports zero
certificates and every HTTPS request from every Python program on the machine fails verification.

- **The trust store is asked SEPARATELY and first**, because it is a different question from reachability: a Python that can verify
  nothing cannot reach any https host, so the timeout is the symptom and the certificate is the cause. `_no_trust_store()` is the
  exact test and it costs nothing.
- **The fix is said on the DOWNLOAD SCREEN, not only in the doctor** -- that is the screen the player is standing in front of when
  it happens, and *"ffmpeg was not found"* without the fix beside it is a sentence that already came straight back once. It names
  the version this process is running, so the path is one to copy rather than a thing to go and look for. **No placeholder in
  brackets**, which is the mistake the fluidsynth advice made: he ran `<soundfont>.sf2` verbatim, as anybody would, and a test
  asserts that no bracket appears in either platform's wording.
- **certifi is a FALLBACK and never an override.** Where the system store works it is used, so this cannot weaken a machine that
  was already fine; where there is no store at all and certifi happens to be installed, the search works instead of explaining
  itself. **Verification is never switched off** -- a search is not worth a connection nobody checked, and a test greps the module
  for `CERT_NONE` and `_create_unverified` to keep it that way.
- **`HTTPError` is tested before `URLError`**, which it subclasses: in the other order a 404 is reported as a socket fault.
- **A good reply CLEARS the reason.** Otherwise a successful search reports the last failure for ever, which is the "status message
  that outlives its situation" fault this file has already paid for at the MP3 offset.
- **The lines are a LIST and not a `\n`.** `Font.render` is single-line, so a newline in the message is a box rather than a break
  -- and a centred line wider than the window loses BOTH ends, which is where a path and a command live. They are wrapped the way
  `_render_done` already wraps its notes, cleared on every new search, and `Ctrl+C` copies them: the one failure most worth sending
  is the one whose headline alone is useless.
- **The doctor gets a fourteenth check.** It had thirteen and not one of them asked whether the network works, on an app that makes
  four network calls to learn a song. On the machine this was written on it reports the agent proxy refusing the host, which is the
  right answer and is how the check was verified at all -- songsterr.com has never been reachable from here.

**What this does NOT establish is the cause on the player's machine.** It cannot be reproduced here, and the certificate story is
the best-founded suspect rather than a diagnosis. What changed is that the next report is a sentence naming one of four things
instead of "no results" -- and if it IS the trust store, the screen has already told him what to type.

## D Picks The Input, And For Months Nothing Picked The Other Half

*"Ueber Focusrite kommt kein MP3 mehr auf dem Mac. Wenn ich umstelle, kommt der Sound aus den NB Speakern. Wenn ich etwas ausserhalb der App
laufen lasse, kommt es ueber Focusrite. Mit D habe ich das richtige Interface ausgewaehlt."*

**`D` is the INPUT picker.** `ui/device_menu.py` lists `audio.input.list_audio_devices()` and writes `audio_device_index`, which the capture
reads and the mixer never sees. The app chooses **no output device at all**: `ensure_mixer()` calls `pygame.mixer.init()` with no `devicename`,
so SDL takes the system default -- and because `ensure_mixer` returns early once the mixer is open, **the device captured at the first open is
the one the whole session plays to.** `Shift+A` (`output.reopen()`) is the only thing in the app that lets go of it, which makes it both the
workaround and the experiment.

**And the run log could not say which device it was on.** `describe()` named the rate, the format, the channels and the buffer -- the same gap
the INPUT device was fixed for, where a log naming only "index 24" cannot tell a wrong device from a blocked one. So `device_names()` asks SDL
(`pygame._sdl2.audio.get_audio_device_names`) and `output_devices` is its own line in the log and its own line in the doctor.

- **It says what was on OFFER, never which is open, and must not pretend otherwise.** SDL has no way to ask, and the first name in that list is
  not the default on CoreAudio. What it answers is the worst case: an interface the player is listening through that SDL cannot see at all is
  the whole diagnosis, and one that IS in the list rules the same thing out.
- **Apart from `describe()`, on two lines.** A rate the device chose is a conversion and a device SDL cannot see is a driver; together they are
  also one line too wide for the status note `Shift+A` writes, which is the place that answer has to be readable, since a run log is written
  later.
- **SDL's own spelling**, because `pygame.mixer.init(devicename=...)` takes those strings and nothing else -- measured: a name SDL does not
  know raises `No such device`. So the same list is what the picker offers -- see the chapter below, which is what he asked for next.

**This is not a diagnosis.** It has never been reproduced here -- there is no audio device on this machine -- and the player's own sentence
reads two ways: an app stuck on a device the system has left, or an app that follows the default and is silent on that one interface. The next
run log parts them, which is what the line is for.

### The Decode Left The Whole Session On The Dummy Driver

Found by reading that path rather than by anybody reporting it. `autosync.decode` opens the mixer when it is not already open -- it only reads a
file, so it asked SDL for the `dummy` driver and set `SDL_AUDIODRIVER` to get it:

```python
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")   # and never put back
```

**`SDL_AUDIODRIVER` is read from the environment at EVERY `mixer.init()` in the process.** Measured: open the mixer with it set, quit, change
the variable, and the next init opens the other driver. So a decode that happened before the mixer was open left the whole run on the dummy
driver -- **every backing track, every click and every recording silent from then on**, with nothing anywhere to say why, and only closing the
app to clear it. It is put back now, and left alone where the player named a driver of their own.

The app opens the mixer at song load today (the built-in synth reaches `ensure_mixer()` from `MidiPlayer.open()`), so the window is narrow and
this is almost certainly not the fault above. A window that silences the app for good is not one to leave standing because it is narrow -- and
"only restarting the app clears it" is a sentence this project has already received twice.

## The Picker For The Other Half

*"Kannst du einen Output-Picker bauen?"* -- after the chapter above established that the app chose no output at all, and that `Shift+A` was both
the workaround and the only experiment available. `O` -> **Audio output** is that choice, stored as `audio.output_device`.

**It is ONE screen with both halves, not a second copy of it.** `DeviceMenuScreen(config, kind)` branches in four places -- the list, where the
cursor opens, what ENTER writes, and the title -- and nowhere else. Two copies of "arrow keys walk a list and ENTER picks" is how the two come to
disagree about what `R` does, which is the "four readers of one plan" fault at the size of a keypress.

**The two lists are not interchangeable and must not be.** An input is PortAudio's, carrying an index, a host API and a rate; an output is SDL's,
and the NAME is the whole of it -- `mixer.init(devicename=...)` takes that spelling and nothing else, so a name is what is stored rather than an
index. An index would also be the wrong thing to store: SDL renumbers its devices when one is plugged in.

- **A stored name that will not open FALLS BACK to the system default and says so.** A device unplugged since it was chosen is the commonest
  thing that happens to a name, and refusing outright would leave the player a silent app and one word to blame. **Silence is the one outcome
  this must not produce** -- which is the fault it was built for, pointed at itself.
- **The fall-back is said on the ROW, not in a note after the keypress.** A note expires (`STATUS_NOTE_SECONDS`) and this row is recomputed every
  frame, so `Focusrite — would not open, using system default` cannot outlive its situation. A row saying "Focusrite" while the laptop speakers
  are playing is the exact thing this row exists to stop, and that is the same lesson as the pacing switches: **a setting under test must be
  readable at the moment the measurement is taken, in the same words the measurement will use.**
- **It reopens at once rather than at the next restart.** A setting that takes effect later is indistinguishable from one that does nothing, which
  this project has shipped four times. The picker is reached from the settings screen and the song list and never from inside a song, so nothing
  is playing when it happens.
- **At startup the name is stored and NOT validated.** There is nothing to validate against: SDL cannot be asked for its devices before a video
  system is up, and a name it does not know raises on init -- which `ensure_mixer` already answers correctly. The input device's own
  `validate_device_index` check is the opposite case (PortAudio will answer at any time), so the two are deliberately not the same shape.
- **`describe()` names the device the app CHOSE, and nothing else.** `_opened` is set by the only code that passes a `devicename`, so where
  nothing was chosen it still reads `system default` rather than naming the first row of the list -- which is not the default on CoreAudio.
  **The app may name what it decided and may never name what SDL decided**, which is why `describe_devices()` stays a separate line saying what
  was on offer.
- **The name stays on this machine, by construction rather than by a rule.** `transfer.song_settings()` returns only the dataclass fields
  beginning with `song_`, so the whole `audio` block is machine-local already -- which is the same reason the device index and the calibration
  have never travelled. An interface is not a player.
- **The doctor says the choice is unmade** and names the row, rather than printing the default as though it were a decision.

**It still diagnoses nothing** -- the same two readings as the chapter above, neither reproducible here. What the picker adds is that one
keypress settles it from the player's side either way, and the next run log names what was chosen.

## The Synth Read The Rate Once, And Shift+A Can Change It

*"Sh+A hat es zurueckgesetzt. Jetzt kommt der Output, aber in sehr schlechter Qualitaet (MP3, und MIDI auch einzeln in schlechter Qualitaet mit
Rauschen)."*

The MIDI half of that is a bug and it is this project's own `ALLOW_RATE_CHANGE` biting one layer down. `SoftSynth.__init__` read
`pygame.mixer.get_init()` **once** -- correctly, at the time -- and `pygame.sndarray.make_sound` reads a raw array at whatever rate the mixer is
on NOW. `Shift+A` closes and reopens the mixer, and since the app lets SDL open at the device's own rate, a reopen onto another output comes back
at 48000 where it was 44100. Every cached note and every new one is then rendered against the old rate and played at the new one: **8.8 % sharp
and 8 % short**, on every voice at once, which is a hiss and a wrong pitch produced by the one key whose whole job is to make the sound sane again.

- **`_follow_the_mixer()` is ASKED, not told.** Wired to `reopen()` it would be one caller away from being missed; asked at the top of
  `_sound_for` and `warm`, any route that changes the rate is covered by being a route that changes the rate. The reopen is seconds of device
  work, so a `get_init()` beside it is free, and a note is about a millisecond to render again.
- **The cache is thrown away, not re-rendered eagerly.** Those sounds were built at the old rate and there is no telling which the song will
  reach; `warm` runs again at the next song load.
- **A rate that did not move keeps them**, which is the control: a reopen onto the same device must not cost a whole song's warm-up.
- **The channel count rides along**, for the same reason and in the same comparison.

**The MP3 half is NOT this and is not fixed here.** `pygame.mixer.music` is decoded and resampled by SDL_mixer, which has no idea what the synth
cached -- so the same report about the recording points at the rate-change decision itself: before it, a 44.1 kHz file reached a 48 kHz device
through **macOS's** converter, and after it through **SDL's**, which is a linear resampler unless it was built against libsamplerate. This project
has already measured what linear interpolation costs on real music (27-43 dB SNR, 1-2 dB off the top two octaves, see the resampler chapter), and
the earlier argument for the change -- *"one conversion instead of two"* -- counted the conversions and never asked whether they are the same
quality. **Two conversions by a good resampler beat one by a bad one.** That is a hypothesis with a mechanism and not a measurement: it has never
been heard here, and the ear it needs is the player's.

## The Switch Was The Cause In Both Of Its Positions, So It Was Not The Cause

*"Jetzt kommt der Output, aber in sehr schlechter Qualitaet"* — on `ALLOW_RATE_CHANGE = True`. Then, after it was taken back:
*"Klingt noch immer sehr schlecht. Vor dem Sh+A kommt nichts, danach schlechte Quali."* **A switch that is the cause cannot be the
cause in both of its positions**, and that one sentence is worth more than either of the arguments this constant was flipped on — both
of which turn out to be false, and both of which were mine.

- **True shipped on *"one conversion instead of two"***: asking for 44100 on a 48 kHz device supposedly makes the OS convert on top of
  whatever SDL already did. **`allowedchanges=0` hands back the spec that was ASKED for and converts INSIDE SDL**, so SDL resamples the
  recording at the device boundary with the rate pinned and in SDL_mixer with it free. The OS converts in neither case, and the count was
  one either way. **The switch cannot change what happens to the recording at all.**
- **False shipped on *"SDL's resampler is linear unless it was built against libsamplerate"***. Measured here, with the dummy driver, no
  audio device needed: a 44.1 kHz file loaded into a 48 kHz mixer and read back through `sndarray`, against an exact FFT resample of the
  same signal.

| | SNR against an exact resample |
|---|---|
| linear interpolation | **41.2 dB** |
| **SDL_mixer, SDL 2.28.4** | **57.7 dB**, flat to 0.1 dB up to 20 kHz |
| our own windowed sinc | 106.9 dB |

  Not transparent — about ten bits — and nothing like the 27-43 dB that was quoted for it. **SDL has had a sinc resampler since 2.0.7 and
  the claim was never checked**, in a file whose own rule is that a threshold nobody fitted will one day answer the opposite of the
  measurement it is made of.

**So it is True, for a third reason neither argument had: the app's OWN audio.** The built-in synth and the click are rendered AT the
mixer rate, so with the rate pinned SDL resamples them for nothing and with it free they go out untouched. Better for the synth, neutral
for the recording — and `get_init()[0]` is then **the device's real rate**, which is the one fact a run log could not previously carry.

- **It is only safe because nothing downstream hardcodes 44100**, and that is asserted rather than assumed: `timestretch` writes the
  mixer's rate into the WAV it builds and `autosync.decode` reads it back. A constant in either would play a stretched copy 8.8 % flat,
  which is the fault the synth had one layer down.
- **The format and the channels stay non-negotiable.** `pygame.sndarray` is what `_decode` hands the time-stretch, so a device coming
  back 8-bit or mono would change what that means.
- **And the real fault in both of those runs was underneath this.** See the chapter below: the mixer was not the one this module opened,
  so neither the device nor the buffer was ever what the log said it was.

## Nothing Opened The Mixer, And `pygame.init()` Did It Instead

*"Vor dem Sh+A kommt nichts, danach schlechte Quali."* Both halves are one line, and it is not in `output.py` at all.

**`pygame.init()` initialises every pygame module, the mixer among them** — with pygame's own defaults: the **system default device** and a
**512-frame buffer**. `App.run` stored the chosen output name and then called it. `ensure_mixer()` returns early once the mixer is open, so
for the rest of the session nothing could change either. Measured in one run here: `pygame.mixer.get_init()` is `None`, then
`(44100, -16, 2)` after `pygame.init()` and nothing else.

Three things were inert because of it, and each had shipped with a chapter saying it worked:

| | what it says | what was true |
|---|---|---|
| **the output picker** | the chosen device is opened at once | the system default was opened, whatever was stored |
| **`BUFFER = 2048`** | *"a backing track is not a monitoring path... `BUFFER` is the whole change"* | **512 frames**, on a machine also running aubio, a WSOLA stretch and a 60 Hz loop |
| **the run log's `output_device`** | the device, the rate and the buffer | it printed the CONSTANT beside a device nobody had opened |

- **`Shift+A` was the only thing that ever applied any of it**, which is exactly the shape of the report: nothing from the interface until
  the one key that closes and reopens the mixer, and the picker looking like a setting that does nothing. The player had already said so a
  week earlier — *"wenn ich umstelle, kommt der Sound aus den NB Speakern"* — and it was read as a device fault.
- **The fix is one call in the one place that owns startup**: `ensure_mixer()` before `pygame.init()`, which leaves an already-open mixer
  alone. One device open, on the right device, with the asked-for buffer.
- **And the class is closed rather than the instance.** `_ours` records whether the open stream is the one this module opened, and
  `describe()` may name `BUFFER` only then: SDL does not report the buffer it got, so for anybody else's mixer the number is unknowable and
  printing the constant is **a log asserting a value that was never true**. A future route that lets something else get there first says
  `buffer unknown — not opened by the app` instead of lying.
- **A starved 512-frame output is the best-founded suspect for the crackle**, and it is NOT a diagnosis: the fault has never been
  reproduced here (no audio device), and the player reports the sound still poor after a `Shift+A` that really did open the Scarlett at
  2048. What changed is that the setting now applies without a key, and the log stops claiming a buffer and a device it could not know.
- The ordering is asserted through the real `App.run`, because the fault was an ORDER and a test that calls the helper cannot see a caller
  that calls it too late. It fails on the unfixed code; the premise — that `pygame.init()` really does open the mixer — is pinned beside
  it, or a pygame that stopped doing so would leave the new call dead with nothing to say so.

## The Log Said 44100, The Device Said 48000, And Both Were True

*"Audio klingt immer noch schlecht (sowohl MP3 als auch midi)"* -- over three builds, and the run log said this on every one of
them:

```
output_device  Scarlett Solo USB, 44100 Hz, 16-bit, 2 ch, 2048 frame buffer (46 ms)
sample_rate    44100
```

`describe()` prints `" (asked 44100)"` only where the stream is NOT on the rate that was asked for, so the absence of that
suffix is a measurement: SDL asked for 44100 and got it. Every number in that log was right. **The Scarlett was running at
48 kHz**, set in macOS's Audio MIDI Setup, and CoreAudio had accepted 44100 without complaint and was resampling 44.1 -> 48
behind the stream. The log named one side of a conversion and could not say the conversion existed.

- **`ALLOW_RATE_CHANGE` cannot reach this in either position, which is why that switch was the cause in both of them and in
  neither.** It lets SDL open at the DEVICE's rate rather than the one asked for -- but an OS never refuses a rate, it
  converts, so SDL is granted its 44100 and has no reason to change. Flipping it was two days of work on a knob that was
  never connected to the fault.
- **The number was already on disk.** `sd.query_devices()` carries `default_samplerate` per device, which on CoreAudio and on
  WASAPI is the device's CURRENT nominal rate -- the 48000 nothing could see -- and `input.py` has been writing it into a
  `sample_rate` field since the device picker was built, read by nobody. **A log can carry an answer for weeks without anybody
  comparing two of its numbers**, which is the same fault as `adjusted_ms - strike_ms` being `audio_offset_ms` in every row of
  a table for months.
- **It is its own line** (`output_device_rate`, `Device runs at:` in the doctor), for the reason `describe_devices()` is its
  own: a stream rate and a device rate are fixed in two different places, and said as one sentence neither is readable in the
  status note.
- **`Shift+A` says it FIRST and instead of its usual line.** That key exists to make the sound sane again and here it cannot:
  no reopen reaches a conversion the OS is doing on the far side of the stream. The one useful thing it can do is name it, and
  naming it beside "reopened" would read as success.
- **The fix is named with the fault**, per platform -- Audio MIDI Setup on both the Input and the Output tab, or Windows'
  Default Format. *"The device runs at 48000"* on its own is half a message to somebody who is not a developer, which is the
  fault `missing()` already shipped once for ffmpeg.
- **Not knowing is said as not knowing.** A blank where a rate belongs reads as agreement, which is the fault being closed, so
  `device_rate()` returns a REASON rather than falling back to silence: PortAudio absent, PortAudio raising, no device matching
  the chosen name, no default to compare against. And it never advises a change on an unknown -- that would send a player to
  alter a setting that is already right.
- **One interface at two rates picks neither.** Windows lists the same device under MME, DirectSound and WASAPI; where those
  disagree about its rate, choosing one is ranking noise. It names both and abstains.
- **And it cannot raise**, because it is asked while a run log is being written and the log is what the whole diagnosis
  depends on.

**What narrowed it was the player's own sentence, and checking it rather than believing it.** *"Wie wir Midi ergaenzt haben,
hatten wir kein Problem."* The synth shipped on 2026-11-27 in `9cff8f8`; `App.run` had no `ensure_mixer()` before
`pygame.init()` until `b7f537a` the next day, so the mixer he heard it on was pygame's own:

| | 27.11., sound fine | after 28.11., sound bad |
|---|---|---|
| device | **system default** | **Scarlett, chosen with `O`** |
| buffer | **512 frames** | **2048** |
| rate / format / channels | 44100 / -16 / 2 | **identical** |

Two variables moved, so neither could be credited -- this file's own rule, for the fourth time -- but both were now one line
each to test, which is cheaper than the two A/B tests that had been on the table for three builds. The third suspect was the
device's own rate, and that was the answer.

**The general form, and it is the input device's lesson at the other end of the signal path:** a wrong input device makes every
other number in a run log unreadable, and so does a device running at another rate than the stream. Both have to be the first
thing the app is able to say.

## A Position That Does Not Move Is Not A Clock

*"Beim nur laufen lassen ohne zu spielen springt es immer mal wieder zurueck und geht 2x durch manche Takte."* -- on every song, on the Mac,
where the output produced no sound at all. Then the one-key test: **`U` aus und es springt nicht mehr.** That is the whole narrowing. Nothing
else in the app moves the song clock backwards during plain playback except a loop and a drill, so the dragging is `_follow_recording` and
nothing else.

**And `_mp3_leads` asked whether the recording was SOUNDING, never whether its clock was RUNNING.** The recording leads the picture because its
clock is in the sound card and cannot be bent without a seek -- that is the whole argument, and it needs the clock to be moving. A stream on a
device that is not consuming it reports a position that stands still, so the gap to the song grows at real time, passes `SYNC_SNAP_MS` after a
second and a half, and the picture is **thrown back to it**. Then it grows again. Over and over, on every song, which is exactly what a map
fault is not: a map belongs to one song.

- **The window is a second of REAL time, not a frame.** `get_pos()` advances in the mixer's own steps -- 46 ms at the shipped buffer -- so a
  single frame regularly reads the same millisecond twice, and frame by frame would convict a healthy recording.
- **Innocent until a whole window convicts, and a later window can acquit.** A recording that hiccupped once must not be ignored for the rest
  of the song.
- **A JUMP is not a reading either way.** A seek, a loop turn or a resume moves the recording by far more than the time that passed, so the
  window restarts rather than answering. A pause resets it too: nothing is sounding, so there is nothing to measure.
- **It is deliberately NOT `MP3_STUCK_DRIFT_MS`.** That asks whether the recording is IN SYNC, and borrowing it here would convict a pull
  saturated against a map demanding more than it may give -- which is the Carol Of The Bells case, where the recording's clock is running
  perfectly. Two questions, two places, the same lesson as `MARGIN_DB` against `CONFIRM_MARGIN_DB`.
- **Both numbers are reasoned and say so.** There is nothing to fit them against: the fault has never been reproduced here, and the only honest
  claim is that a position which does not move is not a clock. `MP3_STALL_FRACTION` is a quarter of real time, generously below anything real
  since the practice speed is already divided out of `heard_ms`.
- **When it fires the song keeps its own time**, which is what it did before any of this existed, and `_update_mp3` still seeks the recording
  where it can -- so nothing is left unattended. `mp3_not_advancing` is in the run log, because a guard that cannot be seen working is one
  nobody can confirm.

**A fixture had to be fixed with it, and it is the same lesson.** `test_the_picture_is_pulled_towards_the_recording` held the recording's
position still for fifteen seconds -- convenient, and a state the app now rules out -- so it was asserting the pull against a clock the app
refuses to follow. The recording advances in it now and the error comes from the map, which is what the test always meant.

**This is not a diagnosis of the Mac fault.** What is established is that the dragging is the pull, that the pull was believing a clock it had
never checked, and that a frozen recording can no longer move the picture. Why that Mac produces no output at all is a different question and
is still open.

## What NOT To Do

- Don't add ML-based pitch detection. aubio YIN is sufficient and runs everywhere. ML in the SYNC path is a different question and is
  allowed -- see "Two Halves, And Only One Has To Be Cheap".
- Don't create a web UI or Electron wrapper. This is a desktop app.
- Don't add accounts, cloud sync, or anything that **sends** the player's playing anywhere. Nothing is ever uploaded. **Fetching** is the other
  half: it is allowed while a song is being LEARNT, and once it is learnt, practising it must work with no network at all. See "Two Halves,
  And Only One Has To Be Cheap".
  **Songsterr is the one exception and it is one-way**: the download screen fetches a tab, its bar map and the audio of the recording
  that map was made against, and everything it fetches is written to disk beside the tab so the song works on a machine with no
  network from then on. Nothing is uploaded, nothing is accounted for, nothing is remembered anywhere but the player's own folder.
  Asked for by name: *"Wenn wir beim Downloader explizit Songsterr nutzen (keine anderen Dienste) ... Ich gebe die Daten nicht weiter
  und nutze sie nur lokal offline."* **Songsterr only** -- no second service, no search across the web.
- Don't over-abstract. Simple classes, no deep inheritance hierarchies. This is a ~3K LOC app, not a framework.
- Don't add **blind** polyphonic transcription ("here is audio, name every note") and don't add ML **to the detector**. aubio YIN is monophonic and stays the note detector.
  Verifying the notes the tab already predicts is a different problem and is allowed: `audio/chord_verify.py` checks each expected string against
  the partials no other chord tone can produce. That is signal processing against a known answer, costs ~1 ms per strike, and is what makes
  per-string right/wrong feedback possible.

## The Strip Named A Tuning The File Does Not Use

*"Mir zeigt es alle Spuren mit Drop A an, wenn ich sie der Reihe nach öffne."* Reproduced on his own file in one run, and the app was wrong
rather than the player. I Prevail, "There's Fear In Letting Go":

| # | track | tuning |
|---|---|---|
| 0, 1 | Rhythm, Lead | A E A D F# B (Drop A) |
| **2, 3** | **"Pitched" Lead, "Pitched" Rhythm** | **E B E A C# F#** — five semitones under Drop A |
| 4 | Clean | A E A D F# B |

**`reachable_tunings` listed only NAMED tunings**, and `NAMED_TUNINGS` bottoms out at Drop A. So for a tab in a tuning nobody named there was
no entry at **shift 0** — and `tuning_segments`, finding none, fell back to index 0 and starred the NEAREST named tuning as the one the file was
written in, in blue as the one being played. Both marks on a tuning the file does not use, on the one line whose whole job is to say what the tab
is in. The same order drives `R`, so the first press would have moved the song five semitones without the strip ever having named where it
started.

- **The written tuning is always in the list now, named where it has a name and spelled in LETTERS where it has none.** It is a fact about the
  file; everything else in that list is a suggestion. The strip reads `EBEAC#F#*  AEADF#B  A#FA#D#GC  BF#BEG#C#` for those two tracks, which is
  what they are.
- **The test that should have caught it was passing because of the bug.** `test_and_so_is_the_one_it_was_written_in` built its screen by setting
  the timeline to the WRITTEN tuning and then moving `_transpose` — but `_load_song` transposes the timeline, so the app's `metadata.tuning` is
  the tuning being PLAYED. Under that fixture the written tuning landed five semitones from where the test meant it, came out unnamed, and the
  written mark collapsed onto the played one. A fixture that cannot reach the app's own state is a test of something else.
- **Two more tests in that file asked for a Standard-shaped top of the list from a song written in C Standard**, which only held under the same
  misreading. They say what they mean now.

## Two Guitarists, One Part, Two Rows In The Picker

*"Spuren, die ident sind, kannst du eine von beiden ausblenden bitte."* On that file the Rhythm and the Lead guitar are **note for note the
same part** — same timestamps, pitches, strings and frets, 513 notes each — so the picker was asking a question with one answer, and a merge of
the two is a no-op: 513 notes in, 513 out, **0 bars filled**.

- **Identical means every field of every `NoteEvent`**, which is stricter than it sounds and is the only honest test: the midi pitch is the
  tuning plus the fret, so two tracks with the same notes are in the same tuning, and the comparison covers the bends, the slides and the mutes
  with them. `duplicate_tracks` is in the loader, because that is the one place that reads a file's tracks.
- **The FIRST of a set stays.** A lower index is what a stored track, a stored merge and every run in the history already point at.
- **And the track being played is never hidden**, nor one of the live merge: the picker's `*` has to mark a row that exists, which is the rule
  `_track_index` already follows for a merge.
- **The real track numbers are kept**, so hiding a copy leaves a GAP in them rather than renumbering what a run is recorded under.
- **It is said rather than done quietly** — `2. Lead Guitar hidden — same notes as 1.` under the list. A row that simply vanishes cannot be told
  apart from a reader that stopped working, and the gap in the numbers would otherwise be the only tell. Short on purpose: `_fit_line` shrinks the
  MIDDLE away, so a sentence too long for the narrowest panel comes back as "2. Lead Guitar hidden … ys exactly what 1. does", which says less
  than saying less. The merge line still wins while tracks are marked, because that one says what Enter will DO.
- **It costs a note extraction per offered track** — 64-253 ms for a real GP8 file, 119 ms for "What's Up", which also has a duplicate pair — so
  it is asked once per file and kept, the rule `_tracks_of` already follows. `canon.gp5` is 1038 ms, and that is the GP3-5 parse rather than this:
  `_gpif_root` caches a parsed GPIF document and nothing caches a parsed `guitarpro.Song`, so a GP5 song is still parsed three times on every open.
- **Not in the song list.** Its "5 instruments" counts guitar tracks and still counts both halves of a pair; answering otherwise means loading
  every track of every file in the folder, where the picker answers for one file the player has already opened.

**And what was NOT changed: a merge still refuses two different tunings.** *"Ich möchte nicht, dass unterschiedliche Stimmungen gemischt werden
können."* On that song the guitar is split by tuning rather than by rôle — Drop A plays 42 bars, the Drop E pair 34, and they overlap in 4 — so
the merge that would fill the holes is exactly the one that cannot be honoured, and the 30 bars it would add are not reachable without putting
fret numbers on the board that belong to another instrument.

## A Row Of Music Is Not A Guess About Note Heights

*"Der Balken springt nach Takt 117 nicht in die naechste Zeile zu Takt 118, sondern an den Anfang der Zeile zu 117, und die Zeile bewegt sich
nicht nach oben."* Two symptoms, one line of code, and it is not in the transport at all.

`_systems` INFERRED where the rows of music are, from where the notes landed: the six string lines of one tab staff sit a small even distance
apart, so the **median gap between note heights** is the string spacing and a break is three times it. That is true of a page of ordinary
guitar music and false of a page written on one string. Shinedown's "My Name" ends on eight bars of outro played on the B string alone — so
each of those rows contributes **one** note height instead of six, the median becomes the distance between ROWS, and three times it swallows
four of them.

Measured on the player's own file, page 3 of 3:

| | |
|---|---|
| rows verovio drew (`<g class="system">`) | **6** |
| rows the guess found | **4** |
| the last of them | **0.39 to 0.58 of the page** — four lines in one band |

**Both halves of his report follow from that one band.** `system_index` stops changing, so `_tab_offset_for` holds the page still; and `at_ms`
walks from the end of one line to the start of the next without ever leaving the band, so the playhead jumps back to the left edge. On screen
that is exactly "it goes back to the start of the line and the line does not move".

- **The engraver says where its systems are, so it is read rather than guessed.** `musicxml.system_bands` takes the staff-line paths inside
  each `<g class="system">`; `_systems` puts every note height in the row whose staff it is NEAREST.
- **The band kept is still the NOTES' own**, which is what `system_at` and `row_window` were fitted on. And nearest rather than inside,
  because a note's y is the BASELINE of its fret number and sits a hair below the string it is on — 0.0819 against a staff ending at 0.0787
  on that page. A note really can fall outside the staff it belongs to.
- **The inference stays as the fallback** for a page with no system groups, so a verovio that stops emitting them degrades to what shipped
  rather than to nothing.
- **It was never only the outro, which the sweep is what shows.** Over the whole song at every zoom, backwards jumps on the shipped code:
  0, 0, **2**, 1, **4**, **18** — and at the smallest zoom it found **43 rows where the page has 61**. Eighteen swallowed rows, eighteen
  places where the page stops and the playhead jumps. After the fix: **0 at every zoom**, and the row counts match the engraver's.
- The test that matters is his symptom as a property — the playhead never walks backwards inside one row, over a whole song written half on
  one string. All six of the new tests fail on the shipped code.

**And his first question had no bug behind it at all**, which is worth keeping beside this one: *"Bei Shinedown - My Name werden die Takte 116
und 117 wiederholt - warum?"* The file has **no repeat signs anywhere** (0 of 121 bars), each bar is played once, and the sheet puts every bar
in exactly one row. What repeats is the MUSIC: the outro is a two-bar figure written out four times. The app was showing the tab correctly and
drawing it wrongly, and only the second half was ours.

## A Setting That Can Stop The Picture, Said Nowhere On The Picture

Two run logs came in as *"die App läuft auf einmal nicht mehr rund, der Balken hängt, dann bewegt er sich kurz und hängt wieder"*, with a
laptop restarted twice and almost nothing else open. Both logs answer it on line 47: **`wait_mode True`**, and the strike table shows
`playback_ms` standing on **2398.2 for seventeen strikes in a row** against a first written note at 2400.0 ms. The timing test reached
**0 of 62 notes in 14.8 s**; the other run 29 of 834, with the clock stepping 2.7 → 220.6 → 1761.8 → 3517.9 → 5278.6 → 7049.4 → 8815.7 ms.
Each step is one note that got through. That is not a hang, it is wait mode working.

**And nothing on the screen said so.** `W` was in the help page and in the settings screen — both shut while playing. `wait_mode` lives in
`settings.json`, not per song, so one accidental press held **every** song over **every** restart, which is precisely why it read as a
machine fault. The app's own clock was exact in both runs (`clock_ratio 1.0000`, `clock_lost_ms 0`, `clock_stalls 0`).

- **`W: Wait on` is in the footer, and only while it is on.** The rule the footer already applies to `Q`: an entry that would say "off" on
  every song ever played is the wallpaper the footer was cut down to remove, and "off" is the state that needs no explaining. **Appearing is
  the signal.**
- **An always-visible `W: Wait off` was built first and measured away.** At his own 1280x729 it shrinks the footer's type from 11 px to
  10 px for a line that is "off" on every normal run; with the longer wording it wrapped to a **second** line, which takes a row of music
  out of the sheet. The test that caught the first version is `test_it_is_one_line_of_a_dozen` — the cap is the feature, and the cap had
  already been argued for in the file this entry was being added to.
- **The general rule, for the third time in this file**: a setting that changes what the app DOES has to be readable at the moment it is
  doing it, in the same words the run log uses. The first two were `pace`/`vsync` (three runs measured against settings nobody could read)
  and the automatic gate (`(nicht gemessen)` as its only tell).

The same two logs carry the second half of that sitting and it is worth keeping beside this one: `input_device Mikrofonarray (2- Intel®
Smart — MME, index default` in both, `input_hears_the_room yes`, `level_room_db -37.2` against `level_median_playing_db -29.4`. The guitar
was never in the signal path, so wait mode could never be released. Two faults, one report, and neither of them the laptop.

### Sorted By Pitch, And Two Measures Of It Disagree

*"Kannst du die Tuning Filter in der Uebersicht nach Tonhoehe sortieren? Start mit e Standard, dann drop d, usw."*

**His own example settles which measure, and the two obvious ones give different answers.** Over the sixteen named tunings:

| ordered by | first three |
|---|---|
| **the MEAN of the six open strings** | Standard, **Drop D**, DADGAD |
| the LOWEST string | Standard, **Eb Standard**, Drop D |

Eb Standard is a semitone under E on every string; Drop D moves one string by a tone and leaves five alone. By the bottom string alone Eb is higher (39 against 38); by the whole instrument Drop D is. **"Start mit e Standard, dann drop d" is only true of the mean**, so that is what `mean_pitch` is.

- **The pitch is STORED, not reconstructed.** The chip is keyed by the letters the song list shows, and letters carry no octave: "E A D G B E" is a standard guitar or a Nashville high-strung one. The index has the real numbers (it opened the file), so `SongInfo.pitch` carries the mean per guitar track and `ENTRY_VERSION` goes to **3** -- an entry written before this cannot be ordered at all, so those files are read again, on the thread, with `reading songs… 12/240` on the header as usual.
- **Reconstruction was measured and refused.** Walking up from the bottom string -- each letter at the lowest pitch at or above the previous, the bottom in [33, 44] -- reproduces **all sixteen** named tunings exactly, because every guitar tuning ascends and every bottom string sits in 33-40, which is narrower than an octave. It is still a guess: a high-strung tuning does not ascend. It lives in the TEST file, where a hand-built `SongInfo` has to supply a number the app gets from the file, and `test_the_reconstruction_these_fixtures_use_is_exact` is the control for every order asserted there.
- **A tuning with no pitch goes LAST.** A strip that opened with the entries nobody has re-read would read as a sort that is not working.
- **The cost is named and it is visible on his own folder.** Two of his three unnamed tunings really do sit above standard -- four of the six strings of "E A E A C# E" are higher than standard's -- so the strip opens on `F C F A# D# G 1` and `E A E A C# E 2` before `Standard 41`. That is pitch order doing exactly what was asked; the count on each chip is what says the two above it hold one song and two. Ordering by the bottom string would keep Standard first and break the Drop D half of the instruction, so there is no free version.
- **This overturns the commonest-first rule, and the reason that rule gave survives anyway**: *"standard tuning should not sit between two things nobody has"* -- on a folder with nothing tuned above standard it is still first. On a metal folder it will not be, which is the player's call and not a measurement.
- **One source, so the key cannot disagree with the strip.** `tunings_present` feeds the chips AND `TAB`, and `test_the_key_and_the_chips_agree` walks the key over the strip and requires the same tunings in the same order.

## What Recurs, Across Many Logs

*"Kann ich dir mal die Runs mehrerer Songs geben und du versuchst herauszufinden, was ich für wiederkehrende Muster als Schwäche habe?"*

He has **290 run logs over 22 playing days**, 20 August to 6 November, across about sixty songs. `coach.py` read one log at a time and grouped only by BAR — and a bar is a PLACE, which does not generalise across songs. Three things had to be fixed before the word "recurring" meant anything, and each is a measurement of his own folder rather than a worry.

- **The same sitting is in there several times.** `D` writes a file on request and is **not in `App.NEVER_REPEAT`** (which holds escape, space and DELETE), so a held key writes one every 40 ms — and pressing it twice during one run writes two logs of which the first is a **prefix** of the second, not a copy. Counted: eight files of 19 294 bytes within twelve seconds, five of 57 093, three of 50 032. Counted as evenings, one sitting would weigh eight. So the rule is the prefix, not a hash, and the **longest survives** because it saw the most. A log with no strikes is never collapsed: nothing in it can show it is the same evening, and guessing throws a sitting away.
- **Eleven weeks is not one instrument.** Over that span `onset_threshold` went 0.30 → 0.05 (+296 notes on one song), the audio anchor was fixed (29 % → 40 %), the gate stopped discarding 40 % of the audio, and the subharmonic rescue shipped. A "pattern" computed across that is largely the app improving. Runs are **banded** — at a `build` change, or at a gap of `BAND_GAP_DAYS` — and nothing is ever averaged across a band. The gap is the fallback because the stamp only became reliable late: every EXE the release workflow produced before it learnt to stamp reports `unknown build`, which is most of this history, and then only the calendar can separate September from November.
- **A RATE is about the detector; a DISTRIBUTION is about the hand.** How many notes came back red moves with every threshold. WHICH frets, WHICH strings and WHICH interval they were wrong by moves far less — a clean reading of a different pitch at high confidence is a finger, whatever the onset was set to. So every group is reported as a rate **relative to its own band**, never as a score. Same for timing: absolute offsets are not comparable across the anchor fix and the clock drift, but **chords against single notes within one run** is, and that is where the open 70 ms finding lives.

**The denominator is the presumption of innocence, in arithmetic.** A note whose failure the detector could not read might have been played right or wrong; counting it as a mistake convicts on absence of evidence and counting it as a success flatters. It is set aside from BOTH sides and the count is printed — on the measured split, that is 80–90 % of all red notes.

**And `trustworthy()` still outranks everything.** A run whose input heard the room is left OUT of the patterns rather than averaged in, and the exclusion is reported with its reason: a silently dropped evening looks like a tool that lost it.

**The groups themselves are what the log already carries per note** — `bar`, `fret`, `tech`, `chord`, `string` — and were being thrown away: fret region, which string, crossing strings against staying on one, chord size, technique, and for a clean wrong pitch the interval it went wrong by. One fret flat over and over is a hand that has drifted; scatter is reading the tab wrong, and the two are practised differently.

**Three bugs, and the tests found all three:**

- **Deduplication keyed by song alone collapsed two different EVENINGS** whose strike tables happened to agree. The prefix rule means "this run, written again", which can only happen inside one sitting, so it is keyed by song **and day**. Keyed by song it would have silently halved a song's history — the one failure this tool exists to prevent.
- **The fixture could not produce its own case.** `string = 1 + i % 6` is even exactly when `fret = (0,3,7,14)[i % 4]` is not 14, so string 3 never once met fret 14 and there was no planted fault to find. **A control that cannot contain the thing it is controlling for is a control that passes on anything** — the seventh instance in this file.
- **The new code was appended after the `if __name__` guard**, so running the script exited at that line before a single new function was defined. **Every unit test passed on it**, because importing a module is not running it. Only `main()` called through the same door the player uses catches that, which is why `TestTheWholeThingRunsFromTheCommandLine` is not decoration.

**`_expand` resolves wildcards in the tool**, because cmd.exe does not: `coach.py %USERPROFILE%\.pickhero\run_*.txt` arrives as one literal word with a star in it, and cmd is the shell this is run from.

### Three Faults The Player's Own 257 Logs Found, And A Fourth In What They Measured

The tool shipped and the first real report was unreadable in three different ways. Each was found by READING the output against the player's
folder rather than by reasoning about the code, and none of them had a test that could have caught it, because every test fixture was one
well-formed log.

- **The band baseline was summed out of ONE group.** Every picker may answer None -- `_fret_region` does for a log written before the fret
  column existed, `_technique` for every ordinary note -- so a total read off a group is a total over whatever that group happened to see. On
  his first band the fret group holds **1285** judgeable notes and the string group **20685**, so the report printed a 3 % baseline and then
  flagged every string row `+30 pts worse than this band` against a population sixteen times smaller than the rows above it. The true baseline
  there is **24 %** and the worst string is **+8**. `patterns()` counts the total once per note now, outside the groups -- and the intervals had
  the identical fault, read off the same group, so an old log reported no wrong intervals at all however many it held.
- **A log that does not say which build wrote it was ending a band.** `unknown build` and a missing field are both absence of evidence, and
  neither can contradict the build around it -- but an unstamped log between two stamped ones split **2026-09-07 into four bands** of 1, 6, 1
  and 2 sittings and 2026-09-09 into another four. **Fifteen bands where the history holds about five**, most of them too small for a group to
  clear `MIN_GROUP_NOTES`. A band takes the first build that really named itself, and two real builds still part.
- **The exclusion summary had one row per WORDING.** `trustworthy` writes the measurement into the sentence, so "43 % of the audio was below
  the noise gate" and "21 %" counted as two kinds: **forty rows, most of them 1x**, for one fault with forty readings. `_kind_of` groups them,
  and the test asserts it against `trustworthy`'s own source, so a sixth doubt cannot silently fall back to the forty-row behaviour.

**And then the corrected report convicted the player of the detector's own blind spot.** The wrong-pitch bucket -- the 8-9 % of red notes this
whole tool was built around, because it is the one thing a log can say about a finger -- came back on his latest band as **+5 twenty-seven
times, +4 twenty-six, -4 fifteen**, against **fourteen** of the one-fret error it exists to find. A fourth and a third are the interval between
adjacent guitar strings, which this file has measured twice as monophonic YIN reporting the string that was ringing beside the one struck (24 of
50 clean unmatched strikes on one run).

- **It is also a hand on the wrong string, which IS a fault, and the log holds nothing that parts the two.** So it is set aside from BOTH sides
  -- the rule the denominator already runs on -- rather than counted as either.
- **The set is read off the TUNING, not written down.** `midi - fret` is the open pitch of that string, so the notes carry it. Across the sixteen
  named tunings the adjacent gaps run **2, 3, 4, 5 and 7** -- nearly every interval this classifier can see -- so a hard-coded set would swallow
  the 2 and 3 semitones that are a plain wrong fret. Standard gives {4, 5}; a drop tuning's 7 never reaches the test at all, because
  `out of reach` has already taken anything past `REACH_SEMITONES` and that pair was therefore never counted as a fault.
- **A log with no fret column says nothing about its tuning and sets nothing aside**, which is the same abstention as the banding one chapter up.
- **It is NAMED rather than folded into the unreadable count**, because it is the one bucket a player might want to argue with: it holds their own
  wrong-string mistakes as well as the detector's.

### A Dead Note Has No Pitch To Be Wrong About, And It Cost A Recommendation

With the three faults above fixed, the clean report put the player's dead notes at **8 % of 129 against a 13 % baseline** -- better than his
average. The broken one had read **35 % against 8 %**, and that number had already been given to him as the one thing worth practising.

**`why` was comparing a strike against a pitch the tab never asked for.** A dead note's written fret says where the hand DAMPS the string, not
what will sound -- which the app itself knows: `_dead_note_credit` accepts any strike, pitched or not, and a dead note is held out of the
ordinary candidate list so it only catches strikes nothing else explains. So a red dead note with a strike beside it means the strike was
explained by the note next door, which says nothing either way. It is unreadable, and `nothing was struck` -- silence where a stroke was
written -- is still his.

- **The neighbouring-string rule is what made the size of it visible.** It swallowed most of those phantom wrong pitches on its way past,
  which is how a 35 % cell became 8 % and how the artefact showed itself at all. A fix for one fault exposing another is the cheapest kind
  of measurement there is.
- **`"d" in note["tech"]`, not `== "d"`.** The flags are a set of letters, so a dead note inside a chug run reads `dp`; compared as a whole
  word it would miss every one of them.
- **The recommendation was retracted to the player in the same message as the fix.** A finding built on a bug is worse than no finding, and
  this one had already sent him to practise the one technique he is above average at.

### And It Would Have Printed A Traceback Instead Of The Answer

`coach.py` held an en dash and an em dash, and **cp850 -- the German console's code page -- can encode neither.** The analysis would have run, computed every number, and died on the way out.

This is the `fetch_ffmpeg.py` arrow for the second time, and the rule written then did not reach it: `TestTheToolsTheBuildRunsPrintAscii` walks `print` calls for non-ASCII literals, and `coach.py` prints its whole report through one `print("\n".join(lines))` -- the dashes are built into the lines a dozen functions earlier, so there was nothing for that walk to find.

- **The rule for a tool the PLAYER runs is every string literal in the file**, which is stricter than it needs to be and costs only that `--` is written instead of a dash.
- **A `Usage:` line in the module docstring is what marks such a tool**, so one added to a guide later comes under the rule by documenting itself rather than by being remembered. Across all of `tools/` that currently selects exactly the files it should.
- **cp1252 HAS an em dash**, which is precisely why this survived unnoticed: the fault appears only on the console the player actually has.

**And the literals were only half of it.** A song NAME comes out of the log, and this player's own folder holds *"I Prevail - There's Fear In Letting Go"* with a **curly apostrophe (U+2019)** -- which cp1252 encodes and cp850 does not. So a finished analysis would have been replaced by a traceback because of one character in one title. `sys.stdout.reconfigure(errors="replace")` makes an unshowable character a question mark instead; a stream that cannot be reconfigured (a pipe, a captured stream) is not an error either. **Being strict about the literals is a rule you can hold; data is a rule you cannot, so the stream has to forgive.**

## A Real Song Convicts Twice As Well As The Test File Predicted

*"Anbei die Aufnahmen von Godsmack."* Two takes of the cut passage (bars 103-116, Drop C, three-string power chords on
strings 6/5/4, 414 notes in 32 s, gaps 134-536 ms so **81 of 137 verification windows are dropped**), one of each copy,
`dropped_blocks 0`, Focusrite at MME index 2. This is the measurement the chord-credit chapters named as missing: *"it is
still a test file, not a song: three strings on a clean standard-tuned guitar is not drop C through a high-gain amp."*

| | as played | a semitone wrong | gap |
|---|---|---|---|
| correct copy played | 85.3 % | **12.8 %** | **72.5 points** |
| up1 copy played (the error direction) | 85.5 % | **15.9 %** | 69.6 |
| *the test file, for comparison* | *96.2 / 91.9 %* | *34.6 / 30.3 %* | *62 / 62* |

**The false green is 13-16 % on real material against 30-35 % on the test file**, and the gap is ten points WIDER. So the
test file was the pessimistic case, not the optimistic one -- which is the opposite of what a clean standard-tuned
diagnostic would be expected to give, and is worth keeping as a warning about extrapolating from one.

- **What convicts is the PITCH, not the verifier.** 36 % of the strikes got a window and 87 % of the notes went red, so
  most of the conviction cannot be the verifier's. A drop-tuned power chord read a fret off comes back as a clean wrong
  pitch far more often than the test file's did.
- **With `_unpitched_chord_credit` off the wrong reading keeps 3.6 % and 9.4 %**, and the right one 79.5 % and 86.0 %. So
  the strum credit is still the whole of the leniency, as the test file said -- but on real material it buys **0 to 6
  points** of real credit where it cost 30-35 points of false green there and 13-16 here. **The trade is now measured on
  both kinds of material and it is NOT being moved**: the credit was fitted against isolated reference takes where it took
  a correct E5 from 8/10 to 10/10, and four takes do not overturn that. What is wanted before touching it is the same
  passage played with a string deliberately left out.
- **`check_power_chord_credit.py` takes a cut pair with `--right`/`--wrong`** and resolved a bare name against `songs/`
  even when the name already carried a directory, so a cut passage was looked for at `songs/songs/<name>.gp5`. `_resolve`
  is the one place that decides.

## The Offset The Score Cannot See

*"Einzelne Noten werden kaum mehr erkannt und powerchords sind fast nur noch gruen"*, and *"Noten werden gruen markiert,
bevor der Progressbalken dort ist und bevor ich sie gespielt habe."* He then found it himself -- **the timing offset had
to go to about -200 ms** -- and both of my hypotheses were refuted by measurement first, which is the only reason they
are written down.

- **The 200 ms hit window is innocent.** I had told him to raise `G` to 200 (the Scorpions chapter: his chord strikes land
  50-70 ms ahead of the beat), so a wider window swallowing neighbours was the obvious suspect. Swept on his own takes,
  the semitone-wrong reading is **flat at 12-16 % from 100 to 250 ms** while the right one climbs 70 % -> 85 %, and the
  gap is widest at exactly 200. The window is catching an early hand, not reaching for notes.
- **And the SCORE cannot find the offset on this material.** Nudging every strike from -300 to +300 ms moves the score by
  **11 points in total**, peaking at -25 ms -- so a sweep over a strummed take reports his offset as already optimal while
  he can see on screen that it is 175 ms out. The reason is the strum credit: one strike credits a whole written chord, and
  with chords 134 ms apart there is always a chord near enough, at any offset. **The eye is the better instrument here and
  the percentage is the worse one** -- which is the same finding as "eighty percent that does not feel like eighty
  percent", one level further in.
- **So a sweep tool must run on SINGLE-note material**, where the curve has a peak at all. On chords it would confidently
  report the wrong answer, which is worse than having no tool.
- **The offset does not touch the bar map or the listening**, which was his question. `audio_latency_offset_ms` has exactly
  one reader, `_sync_offset_song_ms()`, and it moves where a STRIKE lands in song time. `autosync` compares the recording's
  chroma against the tab's and `SyncMap` maps song time to recording time; neither reads it. **Third time these two have
  been confused**, after the sync panel had to rename its line to `Your playing: +0 ms (K)` for the same reason -- so the
  separation on screen is still not doing its job.

## Play Along With A Click, And The Offset Sets Itself

*"Timing offset Settings: Warum machen wir dafuer nicht einen konfig Button. Ich spiele Noten, wenn ich sie sehe und du
machst den Wert selbst."*

The second half is the feature and the first half had to be corrected before anything was built: **reacting to something
you SEE takes 150-250 ms.** A wizard that showed a note and timed the answer would fit the offset to his reaction time and
land further out than the whole hit window it exists to centre -- so the number would be wrong by more than the thing it
was setting. Playing ALONG with a steady pulse is anticipatory and lands within tens of milliseconds, which is why every
DAW's latency calibration works that way. So `O` -> **Timing offset** -> ENTER plays a click and he plays with it.

He had just spent an evening finding -200 ms by hand, on a song where the SCORE cannot find it: one strike credits a whole
written chord, so with chords 134 ms apart there is always a chord near enough at any offset, and sweeping +/-300 ms moves
the percentage by 11 points. That is the chapter above, and it is the argument for a wizard rather than a sweep.

- **Nothing in it judges its own measurement.** A click is one note per beat, which is a `Timeline`; the real `NoteMatcher`
  scores it and `timing_report` already decides whether a median is an effect or a coincidence, whether the spread is
  latency or the playing, and whether one offset could fix it at all. `K` reads that same verdict. A second rule here could
  only produce the two disagreeing -- which this project has already paid for, in the days when `K` applied a looser test
  than the report and set an offset out of noise.
- **It stores nothing unless the verdict is `latency` or `mixed`.** `scatter` is the playing and `per_string` is the
  detector, and no global offset touches either; a wizard that always produced a number would be a wizard that produces one
  from noise.
- **80 BPM, and the tempo is a CONSTRAINT rather than comfort.** Every click is the same pitch, and the matcher refuses a
  strike that two written notes explain equally well (`_unambiguous`) -- so the beat has to be longer than the window the
  candidate search looks in, `LATENCY_SEARCH_MS` (500) behind plus the hit window ahead. At 80 BPM that is **750 ms against
  650**, or 700 at the 200 ms window he actually runs. `spacing_clears_search` asserts it, and the control in the same class
  shows 120 BPM really would break it.
- **Four lead-in clicks are not scored**, so finding the beat is not measured as playing badly. Sixteen are, which is twelve
  seconds -- short enough to do twice, and twice the eight samples the report needs before it says anything.
- **The string is the one the detector can READ, and that is measured.** `yinfast` returns a THIRD of the open low E's pitch
  on **301 of 301** confident readings of the tuner's own reference takes, and a folded reading is a subharmonic that
  `_times_its_own_strike` rightly refuses -- so a wizard on the low E would collect nothing while looking like a broken
  detector. `STRING_PREFERENCE` is D, G, A, B, E, e, read off the same takes (D and G read 76 % and 71 % of their frames
  against the high e's 13 %), and nothing under A2. `1`-`6` override it, because the player is the one holding the guitar.
- **Every click note is plain**, asserted rather than intended: a dead, bent, slid or hammered note is refused by
  `_times_its_own_strike`, so a click tab carrying one would silently measure fewer samples than it played.

**And the one thing the screen does of its own is score the times the clicks REALLY went out**, because a click is fired by
the frame loop and goes out when a frame gets round to it. How much that is worth was measured rather than assumed, and
most of it is nothing:

| what the frame loop did | median, scored against the beats they were DUE on |
|---|---|
| every frame 16 ms late | +15.3 ms |
| one stalled frame of 200 ms | +7.3 |
| three stalls of 120 ms | +8.2 |
| **ragged, 0-100 ms throughout** | **+50.5 -- verdict `latency`** |

`FINE_MS` is 20, so the median absorbs the first three and the wizard would store nothing either way. What it does not
absorb is a frame loop that is ragged all the way through: that reads as **a whole offset of pure measurement artefact**,
stored and then shifting every strike in every song. On the player's own machines `frames_uneven_percent` is 6-18 % over a
2-3 ms band, so **this buys him nothing today** -- it is there because a worker thread really can make the loop ragged (the
sync measurement already costs 130 dropped buffers), and because the fire times cost one line.

- **The first version of that test was vacuous and the control is what caught it.** It used a uniform 16 ms lateness, which
  sits under `FINE_MS`, so it passed on an implementation that scored the nominal beats. **Eighth time in this file that a
  control could not contain the thing it was controlling for**, and the only reason it was found is that breaking the code
  on purpose was the next step rather than an afterthought.
- **The mixer's own buffer is NAMED and never subtracted** (`output.buffer_latency_ms()`, 46 ms at 2048 frames). It is the
  one part of the output path that is known; the driver and the OS mixer add more and nothing here can see it. Subtracting
  an unmeasured path would be a guess with a decimal point on it -- and the value is right as it stands, because what he
  calibrated is playing along to something heard through this mixer, which is the case it will be used in.
- **ENTER opens it and LEFT/RIGHT still set it by hand**, on the one row, because `opens` wins on ENTER alone. A setting
  whose only route is a wizard is a setting nobody can nudge by 10 ms.
- **The click is built, not shipped**: a 25 ms decaying 1800 Hz burst is four lines of arithmetic, where a `.wav` is one
  more thing `pickhero.spec` has to carry and one more thing to be absent inside the EXE. Its decay matters -- a
  rectangular burst clicks at BOTH ends, and a click with two moments has none.
- **A device that will not open says so and does not raise.** The rule `scan_files` and `describe_tab` already follow: a
  screen saying what went wrong is a screen, and a traceback is not.
- **And `output.py` has no module-level `import pygame`**, which the first version of `click_sound()` assumed it did. A bare
  `except Exception` swallowed the `NameError` and the wizard had a click that was silently `None` on a machine whose mixer
  opened fine. The excepts are narrowed to `pygame.error` and friends now, with the reason written beside them: an except
  for the DEVICE must not be wide enough to hide a mistake in the code.

### Retuning A Guitar To Calibrate A Sound Card

*"Warum muss ich die Gitarre extra drop c tunen, um das timing zu syncen?"* He did not have to, and the answer is a bug I
shipped the day before. The wizard took the string-4 pitch out of the SONG under the cursor and **wrote the tab at it**, so a
standard-tuned guitar against a Drop C song was asked for MIDI 48, played 50, and the screen said *"Not enough was heard"*.

**And the pitch is irrelevant to what is being measured, which is why this is pure loss.** The wizard times WHEN a strike
arrived, not what it was. Measured with the tab written at the pitch heard, over A2, C3, D3, G3, B3 and E4: **identical to a
tenth of a millisecond at every one of them.** So `latency.pitch_played` reads the pitch back off the strikes and the tab is
written at that.

- **The commonest reading, not the first.** One stray frame must not set the pitch for sixteen clicks.
- **Unpitched strikes do not vote** (they carry no pitch at all) and **nor do subharmonics** (they name a chord in the room
  rather than a string). Asserted with forty of each against three real ones.
- **A tie goes to the LOWER pitch.** A tie is the detector undecided, and the harmonic is the reading that is wrong.
- **The string hint stays and `1`-`6` still move it**, because reliability is still a real question -- not the low E, which
  `yinfast` folds to a third of its pitch on 301 of 301 readings, and not the top two, which read 18 % and 13 % of their
  frames at the level the reference takes were recorded at. **It recommends where it used to demand**, and the result line
  says which pitch it timed against, so "it heard one string sixteen times" and "it heard three different things" are two
  reports rather than one number.

### The Click Now Goes Out The Way The Backing Does

The same conversation found the second half: *"1a und 2 müssen wir nur 1x je Setup machen."* Right -- and the two are **not
independent**, which is what nothing on screen said.

At song time T the MIDI backing sounds the note written at `T - B`, so the player hears it B late and his strike lands B late
with it. The wizard fired its click **raw**, so it measured `output + input` and stored it in a slot whose correct value is
`B + output + input`. **Set a backing offset afterwards and the stored number is wrong by exactly B.**

So the click is fired at `at_ms + B` and **the tab is written at `fired - B`**. Two things ride on that line and they pull
opposite ways:

- the frame's own lateness is unpredictable and he cannot play to it, so he plays to what he HEARS and the fired time is the
  truth -- scoring against the nominal beat bakes half a frame of bias in, measured at **+50.5 ms** on a ragged loop;
- the backing offset is deliberate and constant and is **part of the answer**.

Subtracting B from the fire time keeps the jitter cancelling AND leaves B in the median, which is the only arrangement that is
right about both. Measured end to end: `B = 0` is unchanged (the control), `+80` moves the stored offset to -140, `-20` to -40,
and **`-60` against a 60 ms hand stores nothing at all** -- not a special case but the arithmetic, and the report then refuses a
median inside its own noise.

- **The GLOBAL offset, never a song's own override.** What this screen stores is one number per setup, so it has to be measured
  against the backing delay that is also per setup.
- **It is said rather than applied in silence** -- *"the click was delayed by the +80 ms backing offset, so this answer holds
  while that one does"*, and nothing at all when there is none.
- **A test of mine landed exactly on `FINE_MS`.** At `B = -40` against a 60 ms hand the median is 20 ms, which is not an effect
  by the report's own rule, and I read the refusal as a fault before reading the threshold. The case is kept as its own test,
  because a backing offset taking the total under the floor is a thing a player will meet.

**Where his 200 ms come from, measured -- and the first answer written here was wrong.** It said 168 of them were the app,
on the grounds that the collector waits `COLLECT_FRAMES` hops before it emits a pitch. **A strike is stamped at its ONSET frame,
so that wait does not move it by a microsecond**: 68 of 68 timestamps are identical at 12, 9, 7 and 5 collected frames. The
collector's wait is `_strike_delay_ms`, which is PATIENCE -- how long a note is kept alive waiting for evidence -- and its own
docstring says so.

Measured instead by feeding plucks at known sample positions through the real path: **the app stamps 26-32 ms late**, and that is
all it contributes. The other ~170 ms is the sound card in, the sound card out -- he calibrates against a click he HEARS, so the
output path is in there too -- and the driver. **So nothing in this app can shorten that number**, and this is the one place
where macOS could genuinely beat Windows shared-mode MME/DirectSound. Running the wizard on both laptops would say by how much;
nobody has.

His reaction time is not in there and must not be: playing along with a pulse is anticipatory rather than reactive, which is the
whole reason the wizard clicks instead of showing a note.

**The lesson is the method, not the number.** The wrong answer came from reading two things that sound alike as the same thing --
the delay before the pitch is EMITTED and the delay in the timestamp it carries -- and it stood here for weeks because nothing
had measured the stamping on its own. The same conflation has now been found three times in this file (the sync offset against
the playing offset twice, and this).

### Two Reasons To Store Nothing, And They Mean Opposite Things

The screen read *"The median is inside its own noise, so it is not an effect. Nothing was stored."* on a reading of 25 notes, median
−18 ms, spread ±23 — where the noise bound is `MEDIAN_SIGMAS x MEDIAN_SE_FACTOR x spread / sqrt(n)` = **17 ms** and the median is just
OUTSIDE it. What refused it is `FINE_MS`, the 20 ms floor.

The two sentences tell a player to do opposite things: **inside the noise means measure again**, more samples would resolve it; **under
the floor means you are done**, and measuring again can only waste a minute. One branch was saying the first for both.

## One Line Fitted Through A Staircase

*"Ja, zieh check_song_sync.py nach."* It fitted a single robust line to the whole song and reported the slope, so Dry
County -- whose tab holds bars the recording does not -- came back as **"Wanderung -26.5 ms pro Sekunde (-2.65 %)"**. That
is not a speed. It is eight bars, and no stretch factor can do anything about it.

The sections machinery that answers it has been in `autosync` for months, because the APP needs it; the tool fitted its
own line beside it, which is two answers to one question. It reads `read_report`, `usable_rows`, `sections` and
`breaks_in` now, and fits a line **per section**. On that song:

```
BRUECHE  (hier sind Tab und Aufnahme nicht dasselbe Stueck)
  zwischen 5:27 und 7:15: 10.3s -- der Tab hat Musik, die die Aufnahme nicht hat
    das sind 6.9 Takte (ein Takt dort: 1.50s)
    Die Stelle ist nur auf 108s eingegrenzt -- dazwischen
    ist kein Fenster lesbar, also kann niemand sagen WO genau.
ABSCHNITTE
  0:21-5:27   47 Fenster   -2.41s   +0.08 ms/s
  7:15-9:15   17 Fenster  -13.22s  -24.93 ms/s
```

- **A break is said in BARS**, read off the bar grid where the break is rather than averaged, because what a tab holds and
  a recording does not is a whole number of bars -- and a number of bars is something to act on where a number of seconds
  is not.
- **Under one bar it says so.** Music cannot be missing by two thirds of a bar: below one bar the break threshold has fired
  on a reading at a section edge, and printing "0.7 Takte fehlen" sends somebody looking for something that is not there.
- **The uncertainty is printed beside the size.** A 10.3 s break localised to 108 seconds is not a place anybody can put a
  sync point, and the old report could not express that at all. `breaks_with_span` is what adds the reading BEFORE the
  break to the one `breaks_in` names.
- **The residual per window survives**, measured against its own section's line rather than against one global one -- that
  listing is the property this tool exists for: an outlier is named and counted and cannot move the answer.

### The One Line That Makes The Sync Problem Disappear

*"Wie kriegen wir das Syncen besser hin? Es ist mir ein Raetsel wieso die Songs bei Songsterr mit MP3 Background nicht das gleiche Problem
haben."*

**Because their player plays the video their map was made FOR.** `video-points` are timestamps into one particular YouTube upload, so on
their site there is no constant to find and no missing section to bridge. A player's own MP3 is a different file with a different intro trim
and a different encoder padding -- and on Dry County it is a rip missing eight bars of the instrumental, which no algorithm can recover
because the music is not in the file.

**So the cheapest sync fix a song can have is naming that video, and it was unreadable.** The id has been in the bar map cached beside the tab
since the download screen first wrote one; `main_entry`'s own docstring has said for months that *"when the player downloads the audio, this
is the video to take"*; and **`video_id_of` was read once inside the fit and shown to nobody.** Dry County's is
`https://youtu.be/Q-UWZg1d6BU`.

- **`songsterr.source_video_line` is the one implementation**, read by the sync panel (`S`) and by the download screen -- where it matters
  most, because that is the moment the player has a tab and no recording and is about to go looking for one. Two sentences for one fact is
  how one of them comes to name a different video.
- **The bar counts are printed beside each other and NO verdict is drawn from them.** `_covers` already owns that decision and accepts a
  shorter map where every bar past it is empty, so a line calling 233-against-241 a mismatch would contradict the fit beside it. Only where
  the counts are EQUAL does it add the actionable half -- *"so audio from THAT video needs almost no lining up"* -- because that is the one
  case where the claim is safe.
- **Only the entry Songsterr MARKS may be called the tab's own recording.** `main_entry` falls back to the first usable timeline when nothing
  carries `feature: null`, and a backing track is a different performance -- the What's Up lesson, where taking the longest entry handed that
  song the wrong one. The line says `(a "backing" upload, not a marked main recording)` there rather than implying it is the real thing.
- **Read ONCE per song.** The panel is redrawn every frame while it is open and this touches the disk; a per-frame read is the loop this
  project has had to move out of a frame four times. `None` means not asked and `""` means nothing to say, so the memo distinguishes them.
- **A map it cannot read never takes the panel down**, the rule `describe_tab` and `scan_files` already follow.
- **`Ctrl+C` is what makes the URL usable** -- it copies the screen, so there is no need for a text field or a browser launch, and nothing
  about this reaches the network: it reads a file the player already has.
- **The wiring is asserted end to end through the real `grab_song`**, not by reading the source. A note nothing appends is a feature that
  ships doing nothing, which this project has shipped four times.
- **And `clickable` invents no key from it**, checked rather than assumed: `spans()` on the whole line returns nothing, because `be/Q` is not
  two slash-joined single letters and a hyphen either side disqualifies the rest. A URL that pressed `Q` would switch the easier reading on.

**One test of my own was wrong about its own premise** and is kept as a note in its docstring: it asserted ZERO disk reads over sixty calls on
a fixture that had never asked, so the first of the sixty did the read. The property is one read, not none.

## The Map Was Right And The Picture Could Not Follow It

*"Sync sehr schwierig zu erreichen. Musste haendisch nachsyncen."* -- and then, from the same song: *"Ich spiele durch bis zu Sekunde
32 mit dem Powerchord. Er kommt ca. 1 Sekunde hinter dem Bild. Ich spule mit Pfeiltasten zurueck und lasse laufen. Jetzt ist es
sync. Warum erst beim 2. Mal?"* He asked whether it was the machine or the clocks. It is neither, and his own run log says so on
four lines: `clock_ratio 1.0000`, `clock_stalls 0`, `frames_over_budget_percent 7`, `audio_clock_ratio 1.0009`.

**The bar map is right about the recording.** Re-measured here on his files (Trans-Siberian Orchestra, "Carol Of The Bells"), 28 of
31 windows agree to a scatter of **73 ms**. What it says is:

| | |
|---|---|
| tab bars 1-10 | **3.12 s** each, where Songsterr measures **2.90** -- by bar 10 the tab is **1.42 s** ahead |
| tab bar 11 | the recording holds it **6.08 s**, the tab writes 3.12 -- a **2.3 s step at one bar line** |

**Two bounds then stop the picture carrying that, and each is a bound fitted for a different quantity.**

- `SyncMap` clamps every segment to **+/-10 %**, so the step cannot be expressed at all: it is smeared over the twelve seconds to
  the next stored point, at the limit. The sections in his log say it outright -- `-9.09% -9.09% ... +11.11%`, four of them pinned.
- `_follow_recording` may correct by **5 % of the time that really passed**, chosen to be invisible against the ~1 % a band
  drifting produces. Against a tab whose written intro runs 7.6 % fast it is simply not enough authority, so the error accumulates
  for as long as the demand lasts.

**And the saturation is not a simulation -- it is in his own `Shift+W` take.** The recorder writes `audio_offset_ms` into the
manifest whenever it moves, and the pull moves it:

| stretch of the take | the offset walked at |
|---|---|
| 3.3 - 36.6 s | -2.46 % |
| 41.0 - 44.4 s | **-4.74 %** |
| **44.5 - 68.0 s** | **+4.98 %** |
| 70.3 - 118.4 s | +0.21 % |

**The limit is 5.00 %, and it sat on it for twenty-three seconds in one direction.** A correction loop pinned at its maximum is a
loop that is not keeping up, and nothing in the app said so.

### Why it is in sync the second time

Because the lag **accumulates from the start of the song**. Simulated over his stored map: +1 ms at 5 s, -226 at 25, **-513 at 32**,
-1245 at 35 -- and from **50 s on it is back to 1 ms**. The whole fault lives between 10 and 45 s, which is the stretch his tab's
intro disagrees with the recording over.

A seek re-places the recording at `recording_at(song)` **exactly**, so whatever had accumulated is gone; over the few seconds he
then replays, the map demands almost nothing. Seek back to 28 s and run to 32: **-165 ms instead of -513.** Nothing settles down
and nothing warms up -- the second run is simply shorter.

### What changed

- **`SyncMap` learns where its points came from** (`made`). The tight pair protects against a SEARCH: the listening slides a window
  along the recording, a window that matched the wrong chorus lands seconds away, and two points close together then imply any rate
  at all -- Godsmack's staircase is that fault and the clamp is its net. Songsterr's bar map cannot make that mistake. It is one
  timestamp per bar, written down rather than searched for, so **a step in it is music** and it gets `MADE_MIN_RATE` / `MADE_MAX_RATE`
  (0.5 to 2.0) instead.
- **2.0 is reasoned, and the reasoning is named rather than dressed as a fit**: a recording may hold a written bar for twice its
  length -- a fermata, a half-time bar -- and past that the tab and the recording are not the same piece of music, which `_covers`
  and the break lines already answer. The worst segment any real bar map here demands is **1.185** (this song); the other, Born To
  Be My Baby, has **0 of 43** segments outside the TIGHT pair. So this is headroom for the case that needed it and nothing else.
  It may not reach zero: `song_at` is interpolated over the points' recording positions, and a segment at rate 0 would stop the map
  being invertible.
- **The provenance travels with the points through ONE setter.** Set apart, a re-measurement that fell back to the listening would
  leave the old permission standing and bend the new map three times as far as it should. `song_mp3_made` is a `song_*` dict, so the
  sidecar, `forget_song`, `rename_song` and the merge carry it without anybody writing the name down.
- **`SYNC_PULL_FRACTION` 5 % -> 15 %.** What it costs is 2.5 ms of song time on a 16.7 ms frame, which at this app's scroll speeds
  is about one pixel. What it buys, over the stored maps to hand: this song **1498 -> 114 ms**, Born To Be My Baby **62 -> 2**,
  I'd Die For You 2 -> 1, and Godsmack -- whose map is the known-bad staircase -- **unchanged at 3 snaps**. A bad map is not made
  worse by tracking it faster.
- **Neither half is enough alone**, which is why both moved: at the shipped clamp no pull reaches under **960 ms**, and at the wider
  clamp the shipped pull still leaves **1447**.
- **The run log and the sync panel name which kind of map is under the song** (`made (Songsterr's per-bar map)` against `found by
  listening`). It decides how far a segment may bend, so two logs with the same point count can follow a recording very differently
  and nothing else could say which.

**And one candidate fix was built, measured and thrown away.** `_without_spikes` drops the three bar lines leading INTO the step
(+938, +1100, +1423 -- each one convicted because the line between its neighbours is broken by the step after it), which turns the
2.3 s step into a twelve-second ramp. Rescuing them looked obviously right and makes it **worse**: 1501 ms and a visible snap,
against 114 ms and none. **A ramp the loop can track beats a step it has to jump**, so the cascade is doing good work here by
accident and is left alone.

## A Bar Too Dense For The Song Gets Its Own Head

*"Ich dachte wir aendern in solchen Takten die Geschwindigkeit des Progressbars und machen die Koepfe so schmal, dass die Zahlen
gerade noch ohne Ueberlappung lesbar sind."*

Half of that already happens: on the sheet the playhead runs unevenly by construction (`Row.x_at` is piecewise linear over the
anchors), and a dense bar already takes proportionally more of its line. On the bar he sent a picture of it buys nothing, and the
measurement says why: **bars 86 and 87 of his song are 48 notes at 81 ms in a double bar, and every gap is the SAME** -- there is
nothing for a stretch to redistribute. The head is the only lever.

| | |
|---|---|
| what those bars need | **56.6 head widths** |
| the song's median bar | 15.6 |
| so `head_width_for`'s 90th percentile | never sees them -- two bars of 98 are the top 2 % |
| narrowing the whole song instead (percentile 0.98) | head 45.8 -> 23.8 px, **fret numbers 37 px of type -> 19** |
| at zoom 1.0, before | heads 32 px apart at a 46 px head -- **30 % overlap**, 3 of 48 rows `crowded` |

So a bar whose width at the song's head exceeds the line gets **its own, narrower head**, and nothing else changes. Every width in
`lay_out` is linear in the head, so the size that makes the bar exactly fill its line is arithmetic rather than a search.

- **Floored at `MIN_HEAD_PX`**, and the floor is about the NUMBERS: below it a two-digit fret no longer fits inside its own head and
  `_draw_sheet_row` silently drops it. **A bar whose frets cannot be read is not parted, it is gone.** Past the floor the row stays
  `crowded` and says so, exactly as before.
- **A narrowed bar is alone on its row**, so two head sizes are never side by side: the size changes only where the music does, at a
  line break. It would end up alone anyway -- it fills the line by construction -- but saying so is what makes it a rule rather than
  an accident of the arithmetic, and it is what keeps the standing rule intact (a number may not be one size on one note and another
  on the one beside it).
- **The note is squeezed SIDEWAYS, not shrunk.** The row keeps its height, which is what the scrolling board has done for months to
  buy look-ahead. Handing the narrow number to `row_height` would shrink the music vertically, which is the one thing this must not
  do.
- **Measured on his song: crowded rows 3 -> 0 at every zoom, the page count unchanged at 48 rows**, and only bars 77, 86 and 87 get
  a head of their own (43.3, 27.1 and 27.1 px). The tightest same-string pair goes from **13.8 px of overlap to 4.9 px of gap**, and
  the fret numbers in that bar come out at 22 px of type.
- **The control is in the class**: the same song with the floor raised to the song's own head is the old behaviour, and it has to
  come back `crowded` or the test passes on anything.

## Nineteen Semitones Is Not Twelve, And That Is The Whole Difference

*"9. Bund auf D-Saite wird praktisch nicht erkannt im schnellen Spiel."* Measured on his run, over the first two minutes:

| written | notes | green |
|---|---|---|
| **D string, fret 9** (B3) | 198 | **17 -- 9 %** |
| G string, fret 9 (E4), the same passage | 116 | **107 -- 92 %** |

The ostinato is B3 and E4, 162 ms apart. The detector reports **MIDI 40 (E2) on 179 strikes** -- and on **168 of those, the only
notes struck in the preceding 1.2 s were exactly those two**. E2 is their common period: B3 is its 3rd harmonic and E4 its 4th. A
textbook missing fundamental, and not a ringing low E -- that string was last struck a median of **53 seconds** earlier.

**Why one of the two is credited and the other is not: E4 is 24 semitones above E2 and B3 is 19.** The matcher grants octave
equivalence, 24 is two octaves and 19 is nothing. There is no policy in that, only arithmetic.

**And the `subharmonic` flag cannot see it, for a reason that is structural rather than a threshold.** The flag means *"folded up
from BELOW the guitar's range"* -- it was fitted on power chords on the low strings, where the common period lands under E2 and the
collector really does fold it. For a figure played at the 9th to 12th fret the common period lands **inside** the range, at the
guitar's own lowest note, so nothing folds and the reading looks like a clean confident E2.

**Nothing was built**, and the player chose that: a rule crediting a sub-multiple would buy ~119 of those 198 notes and would also
turn a pick that was never played green when its neighbours are still ringing. There is no recording of the passage to control it
with, and this project does not ship a threshold it cannot re-fit. `Shift+W` over that passage, played right and played a fret
wrong, is what would settle it -- the same shape as `check_power_chord_credit.py`.

**What it is NOT: `_hold_for_rescue` would gain nothing here even if the flag were widened.** At 162 ms between strikes no
verification window ever arrives -- his log reads `chord_windows_judged 7` against `windows_dropped_short 455` -- so the existing
subharmonic path would hold every one of them and answer none.

## Nineteen Semitones, Measured In Both Directions

*"Anbei der falsche Take - riecht das?"* It did, and it is the control the chapter above said was missing. Two takes of the same ten bars on
the same guitar through the same interface, one played as written and one played a fret high — which turns the sub-multiple idea from a
plausible story into a measurement.

**The reading is the common period of two written notes.** B3 on the D string and E4 on the G string are a perfect fourth apart, so both are
harmonics of E2 — B3 its third, E4 its fourth — and monophonic YIN locks onto the period they SHARE. On the player's own run that is 97
confident strikes reporting E2 and **185 of 338 missed notes being that one written B3**. Nineteen semitones is not a whole number of
octaves, so the octave equivalence the matcher already grants never saw it; 231 of 801 notes in that song are that one pitch.

| bars 12-21, 84 written notes | rule off | rule on |
|---|---|---|
| **played as written** | 31 / 84 | **49 / 84** |
| **the same bars played a fret high** | 12 / 84 | **12 / 84 — not one** |

Whole correct take, 378 notes reached: **54 % → 65 %**, 43 of them credited by a common period. The error take gains **zero**.

- **Two partners, and that is the whole safety argument.** A single mis-fretted string cannot be an exact sub-multiple of two different
  written pitches at once, where a missing fundamental is that by definition. Requiring one instead of two lets a stray reading through
  (+1 on the error take), and it is not an arbitrary tightening: the physics of the thing is the coincidence.
- **Exact at the semitone, and the error take is what says so.** Played a fret high the detector reported **C3 on 44 strikes** — one
  semitone from B2, which is half of the written B3 — so a ±1 semitone tolerance credits **46** of them and the rule is worth nothing. The
  two populations are completely disjoint at exactness and completely overlapping at a semitone.
- **The partners are the notes WRITTEN there, whatever their verdict; only the credit needs one still pending.** The first version looked
  for both among the PENDING notes and **fired not once** on the song it was built for — because the partner supplying the other harmonic
  is the note that WAS heard: B3 reads 26 % on this instrument and the E4 beside it 92 %, so by the time the E2 arrives its partner has been
  green for 160 ms. A harmonic coincidence is a property of the music and the scoring state has no business in it.
- **It is drained and counted apart** (`unreliable()` answers `"common_period"`, the run log says `notes_from_a_common_period`). The note's
  own pitch was never heard; what was heard is arithmetic about it, and the player asked to see which of the two a colour rests on.
- **Octave equivalence still gets first refusal, deliberately.** An E2 reading beside a pending E4 is credited to the E4, two octaves up —
  which is why 42 of the 97 readings in that run sat on an E4 already marked hit. Changing that would take credit away from notes that are
  green today, and the measurement above is with the existing order.
- **A dead note supplies no harmonic and a note the fret filter hides is not one the player was asked to play**, so neither counts as a
  partner. And the credit is asked BEFORE the dead-note credit, which accepts any pitch at all and would otherwise swallow a reading this
  accounts for exactly.
- **All four controls hold**: `check_ringing_rescue.py` damped takes +0, `check_chord_credit.py` every deliberate error still caught,
  `check_power_chord_credit.py` gaps 53 and 62 points, `check_subharmonic_rescue.py` no take loses a note. `tools/check_common_period.py`
  is the new one and it needs both takes — scored alone, a rule that credits everything looks perfect.
- **The sub-multiple set is 1/2 … 1/6.** Only 1/3 fires on real material (93 of 95 credits), which is the fourth-apart pair; 1/2 and 1/4 are
  octaves and already granted, so what is genuinely new is 19, 28 and 31 semitones.

**What it does NOT establish**, said before any of these numbers is quoted further: one passage, one player, one pair of takes. It is
measured in both directions, which is more than the chord credit had when it shipped, and it is not a general claim about every wrong fret —
a fret LOWER, or a different interval, would produce a different common period and has not been recorded.

## The Intro Was A Whole Tone Low, And It Was Not A Quarter Tone

*"Das ist der einzige Song bei dem der Anfang 7-7-6-0 komplett schräg klingt, also meine Gitarre um einen Viertelton anders als das MP3
ist."* The observation is right, the diagnosis in it is not, and measuring the proposed cause first is what caught that.

| | |
|---|---|
| his guitar, median of 5578 confident readings | **+1.0 cents** |
| the recording | **+2.1 cents** |

Both on A=440 to within a cent. **A quarter tone is 50.** And a quarter-tone error would scatter every pitch; the E4 beside the failing B3
reads 92 %.

**What is really wrong is two semitones, in ten bars.** Track 0, the clean guitar, is the only track with notes before 31 s and uses exactly
four pitches — **A3 D4 F4 E4**, written 7-7-6-0. The recording's first 3.2 s is **E4 G4 B3 F#4**, and A, D and F do not appear in it at all.
Each written pitch plus two semitones is one of them.

Confirmed from the other side with the player's own sync map applied, per ten seconds of chroma:

| | best rotation | at +0 |
|---|---|---|
| **0-10 s** | **+2 (+0.351)** | **−0.119** |
| 30-40 s onward | **+0 (+0.65, +0.41, +0.32, +0.28, +0.36 …)** | the same |

So the clean intro is a whole tone below the recording and the distorted body is in its key. That is a transcription fault in ten bars, not a
tuning, not the MP3, and not anything the app can score its way out of.

**It is the third tab/recording conflict measured by hand here** (Thunder's length, Dry County's bars, now the key) and the arithmetic is
already computed at `Ctrl+S` — both chroma curves exist. A rotation comparison per section costs milliseconds and would have said it in one
line.

### Moving Ten Bars Of One Track

`tools/transpose_bars.py` writes the corrected copy beside the original. On the song that prompted it:

```
python tools/transpose_bars.py "Trans-Siberian Orchestra - Carol Of The Bells.gp" \
    --track 0 --bars 1-10 --semitones 2
```

**77 notes moved; every other bar and every other track unchanged.** Re-measured against the recording, the intro goes from `best +2
(+0.351), at +0 −0.119` to **`best +0 (+0.332)`**, and 10-20 s from `+7 / −0.020` to **`+0 (+0.211)`** — the stretch that could not be read
before now reads, at the written pitch.

- **GPIF writes a pitch FOUR times over** — `Fret`, `Midi`, `ConcertPitch` and `TransposedPitch` — and the app reads the first two. A file
  that moved the fret and not the spelling would play correctly here and be wrong in Guitar Pro, which is the worst outcome available: a tab
  that looks right. All four are written, with the octave as `midi // 12` and sharps throughout, verified on 14 pitches of the player's own
  file across four octaves.
- **A note carrying only a fret is still moved.** The app derives the pitch from the fret and the string, so a file without the pitch blocks
  is valid and must not be refused — but `ConcertPitch` present with `Midi` absent IS refused, because there is then nothing to respell it
  from.
- **The claim is checked rather than asserted.** It reads the result back through the real loader and compares every pitch, string, duration
  and mute flag of every track: a quietly transposed tab is worse than no tab, which is the lesson `retune.py` already carries. The test
  class includes a control that the check can FAIL, because a check that cannot is the thing it exists to catch.
- **Nothing is overwritten and nothing is transposed that was not asked for** — not the tuning (that would be the same fret numbers playing
  different music), not another track, not a bar outside the range.

## Ctrl+S Compares The Two KEYS Now, Not Only The Two Clocks

*"Ja, baue den Tonart-Check in Ctrl+S ein."* The arithmetic was already there and was being thrown away: both chroma curves are computed for the lag
search, and a key difference is a **rotation of the twelve pitch classes**. Twelve more dot products per window, measured at **0.07 s on a five-minute
song** against the 0.12 s the lag search itself costs — so it runs on every measurement rather than behind a key nobody would press twice.

**The pair of controls is the whole argument, and it exists because the fix was shipped yesterday**: ONE recording read against two tabs that differ by
exactly the fault — his Carol Of The Bells as transcribed, and the copy `tools/transpose_bars.py` wrote with bars 1-10 moved up a tone.

| | reported |
|---|---|
| **the tab as transcribed** | **0:00-0:21, +2 semitones, 3 windows, margin 0.067** |
| the corrected copy | nothing, anywhere |
| the six other songs with a recording here | nothing, anywhere |

**The ALIGNMENT is what gives this any discrimination at all, and that was worth measuring before anything was built.** The obvious cheap test is to
compare pitch-class HISTOGRAMS over a stretch — no lag, no time detail — and it reads the fault three times as strongly (margin 0.549 against 0.067).
It is also useless: Born To Be My Baby then reports **26 of its 45 windows a fifth out** and Thunder 14 of 45 a tone out. A chord progression's pitch
classes are nearly invariant under a rotation round the circle of fifths, so only the TIMES tell one key from another. The strong version of the test
is the one that cannot be trusted.

- **The lag is NOT searched freely either.** The question is *"at the place the map puts it, is this stretch in the recording's key"*, so each rotation
  may move within `KEY_LAG_S` (2 s) of what the map says and no further. A free ±40 s search is not a wider version of that, it is a different
  question, and it measures worse: the fault's margin falls from 0.154 to 0.065 because rotation 0 finds a spurious match of its own elsewhere in the
  song.
- **TWO filters, and NEITHER alone is enough**, which is what makes both load-bearing. A **run** of `KEY_MIN_WINDOWS` (3) consecutive windows agreeing
  on one rotation, because one window preferring another key is the song rhyming with itself — Godsmack has a PAIR at +7 whose margin is **0.085**,
  above anything this fault produces. And a **margin** over the runner-up of `KEY_MARGIN` (0.035), because a run of weak readings is the chroma having
  nothing to say — Godsmack also has **five consecutive windows agreeing on +4 at a margin of 0.006**. The window is 0.017 (the worst thing rejected)
  to 0.062 (the weakest window of the fault's own run).
- **The window is 10 s where the lag search uses 20**, and the reason is the bar line the key changes at: a twenty-second window straddles it. Measured
  on this fault, the reading goes from one window at 12 s — which only the margin passes — to a run of three at 10 s. Shorter is worse in the other
  direction: at 6 s Godsmack produces a false positive (21-33 s, −5, margin 0.078) and the fault is lost.
- **One dissenting window does not make two faults.** `KEY_STEP_S` is half the window, so the stretches either side of a single dissenter meet exactly
  and are joined, while two dissenters leave a real hole and stay two. Measured on Kid Rock with an injected tone, where the window at 99.9 s reads a
  fourth while the eight around it read the tone.

**And the honest half: on the player's own song the LISTENING path reads nothing, at every window length tried from 6 to 20 s.** Only the bar-map path
finds it — which is the path `auto` takes there, so the check fires where it matters, but the reason is worth writing down rather than being
rediscovered. The bar map has already put the bar lines on the recording's grid, so a ten-second window matches sharply; the unwarped tab's own first
ten bars run **7.6 % fast** against the recording, so that window is internally distorted and no lag can straighten it. **This song combines two
faults in one stretch**, and the second is what hides the first.

**So the capability was measured apart from it, by injection** (`tools/check_key_check.py --inject`): a well-aligned stretch of a tab that IS in the
recording's key, rolled by a known interval, on five real songs through the listening path. **15 of 15 found, every sign right, no stray stretch
anywhere**, at margins of **0.128 to 0.264** — three to seven times the threshold. Same shape as `simulate_timing.py`: an injected fault with a known
answer, on real audio, through the real code.

- **It is said in BARS**, because a bar is what he transposes — and said as what it IS: the stretch the difference could be READ over, which is not the
  stretch it covers. On his own song the run reaches 0:21 where the fault runs to bar 10 at 0:31, so the line says *"bars 1-7 of this tab sit 2
  semitones under the recording — read over 0:00–0:20, the stretch may run further"*. Claiming an end the measurement does not have would send him to
  transpose seven bars of ten.
- **On the HUD as well as in the panel, and ahead of a break.** `_sync_lines` is drawn by `S` and by nothing else — the fifth time in this project that
  a feature could not be seen working — and a key gap is the more specific finding of the two: a break says *"this may be a different edit, or your
  riff repeats"*, where this names which bars to transpose and by how much.
- **In the run log** (`key_gaps`), because the log is what gets sent, and this is the **third** tab/recording conflict in this file to have been
  measured by hand — after Thunder's length and Dry County's bars.
- **`check_song_sync.py` reads the same function**, since that tool exists to answer "is it the files or the app" and a stretch written in another key
  is a file question no sync can touch. Two implementations would be two answers to one question.

### A Whole Tab In The Wrong Key, Which Is The Commonest Shape Of It

The chapter above was written about a fault in ten bars, and the commonest real one covers the whole file: a tab in the wrong tuning, or read with a capo
nobody wrote down. Measured by rolling four real songs' chroma a semitone and running the real `find`:

| | usable windows | what the panel said |
|---|---|---|
| in the recording's key | 32-42 of 42-50 | the map, stored |
| **a semitone out, whole tab** | **3-10 of 42-50** | **"could not read this recording against this tab"** |

**So the commonest case of this fault presents as an unreadable measurement** — and that branch of `_auto_sync_report_lines` returned BEFORE the key lines
were reached, so the app had the answer and buried it. The rotation test still reads the interval off the few windows that survived, at margins of 0.14
to 0.36. The key gap is said FIRST there now, because where there is one it is the explanation rather than a detail beside the failure.

**And where the readings disagree, no number is named.** On Kid Rock rolled a semitone the surviving windows put three stretches at **+1, −1 and +6**, and
the strongest of them (0.153) points the WRONG way — a number there would send the player to transpose a tab in the wrong direction, which is worse than
saying less. Eight of the ten synthetic whole-song cases agree and are named; two abstain, and in both the number would have been a coin flip. **The
strongest reading does not win**: a best-margin or majority rule is the ranking of noise this project refuses everywhere else, and the test asserts that
a 0.400 reading does not outvote a 0.040 one. What is still said is WHERE, and that it is a key rather than a sync problem.

`tools/check_key_check.py --inject` holds all of it: the whole-song roll on every song with a recording, three partial intervals each, and an abstention
counted as a pass rather than a miss.

### The Source Had Never Once Run

`Ctrl+S` on the downbeat source took the app down with a traceback, at the FIRST progress report, before the recording was even
decoded. So that source has never run end to end on a real machine, and every number written about it here came from the harness.

`_Progress._left()` returns the seconds remaining and **returned `None` while the recording's length was still unknown** -- with a
docstring arguing for it, because a countdown reading "0 s left" with forty seconds to go is worse than no countdown. The line that
draws it does `if left <= 0.0`, in another file, and `TypeError: '<=' not supported between instances of 'NoneType' and 'float'`.

- **There were two values meaning "say nothing" and only one of them was handled.** Every source without a forecast already passes
  `0.0`, which the line has always taken correctly. Adding a second sentinel for the same thing is how one of them goes unread, so
  `_left()` returns 0.0 now and the comment says what zero means.
- **And the line takes `None` anyway**, because one is the correct fix and the other holds when something else gets it wrong. A
  progress report is never worth a crash, whatever a producer hands it.
- **Every test of that countdown stubbed `downbeats.track` out**, so the real forecaster never met the real caller -- which is why 39
  green tests sat on top of a source that could not start. The new one takes what the REAL `_Progress` really says before `learn()`
  and hands it to the REAL line; it fails on the unfixed code, which is the only thing that makes it worth having.
- **The other sources are untouched**, which is why this was not reported sooner: `auto`, `listen` and `songsterr` all pass the 0.0
  default and never reach the None.

**The general shape, for the tenth time in this file: a test that stubs the producer cannot see the producer's contract.** The
earlier nine were tools measuring themselves; this is the same fault with a seam instead of a measurement, and the tell was the same
-- a control that could not contain the thing it was controlling for.



## The Warp Read More Windows And Drew A Worse Map

The bar-map path is 15 to 25 times more accurate than its own raw constant because `align_to_bar_times` moves every note onto the map and reads the
RESIDUAL, so no window is internally distorted. DTW supplies exactly that straightening with no bar map and no network, in 0.5 s. So the obvious move
was to pre-warp the tab with DTW and let the listening read what was left.

**It reads MORE windows and draws a WORSE map.** Usable windows went up on three songs of five and a song that stored nothing stored a map -- and
scored against two referees from OUTSIDE this app's chroma machinery it loses on every single one:

| | listening | the warp |
|---|---|---|
| vs Songsterr's own 149-bar map (Born To Be My Baby) | **41.9 ms** median | 52.5 (per bar) / 67.0 (per window) |
| vs the tracked downbeats, six songs, median distance | **26-118 ms** | 55-187 ms, worse by 1.1x to 5.7x |

- **The window count was a self-consistency measure and it was presented as an improvement.** After warping, every window shares one constant, so the
  robust line and the spike filter keep readings they previously dropped -- which says the readings AGREE, not that they are right. The player had
  already named this failure mode in as many words (*"wenn es das gleiche Werkzeug ist, dann kann keine neue Erkenntnis herauskommen"*), and the first
  thing measured after it was another instrument made of the same material.
- **The extra windows did not make the map better**: on the one song that gained eight, the error went 118 -> 134 ms, with a p90 of 5.7 to 8.0 SECONDS
  either way -- both maps putting windows on the wrong repeat.
- **Why: the points inherit DTW's own wobble.** DTW aligns row against row at 46 ms where `drift_curve` correlates 430 rows, so its per-bar noise is
  +/-100-300 ms, and `without_spikes` threw away 24 of 149 bar points. **A map can lend its SHAPE only when the shape is written down**, as Songsterr's
  is; a searched shape has nothing to lend.
- **So nothing was built** -- the same answer `onset_min_interval_ms`, the 80 ms hit window and the DTW map itself got.

## A Pure Loop Carries No Information, And This Song Was Never One

Built to find out whether the warp could rescue a song made of one repeating figure, and it answered a different and better question. A synthetic
four-chord loop over eighty bars of 3.69 s, with the truth in hand:

| | usable windows |
|---|---|
| the loop, 2.4 % drift | **0 of 47** |
| the loop, no drift at all | **0 of 47** |
| the loop, a curved drift | **0 of 47** |
| the same loop plus ONE non-repeating melody note a beat | **46 of 47**, 21 ms median |

**Zero, with no drift at all, by every method tried.** The margin filter is right to refuse every window: a window of a repeating figure genuinely
cannot tell one repeat from another, and no amount of pre-straightening puts information into a signal that has none. One note a beat that does not
repeat and the same song reads to 21 ms.

**And that is why "What's Up is four chords and nothing else" was a conclusion about a FILE rather than about the song.** This file has said twice that
it is *"the hardest possible case for auto-sync"* — measured on a tab of 80 bars at one tempo with eleven bars carrying no note at all, against a
**4:13** cut of a 4:55 piece. The player replaced both halves, and the same code reads the song straight away:

| | the old pair | **the new pair** |
|---|---|---|
| bars / notes | 80 / 4745 | **81 / 7316** |
| bar lengths | one (65 BPM throughout) | **five — the band's own tempo changes** |
| bars with no note at all | **11** | **1** |
| written length / last note | 4:55 / 4:18 | 4:54 / **4:52** |
| recording | **4:13** | **4:53** |
| the listening | **13 of 41 windows, nothing stored** | **27 of 46, 12 points, 0:00–4:50 of 4:50 covered** |
| section rates | — | 0.985 to 1.016 — a band drifting, nothing more |

**The transcription was not merely worse, it was of a different edit**, and the recording beside it was a cut forty seconds shorter than the piece.
Against that pair no sync could have worked and every diagnosis pointed at the chord loop, which was the one thing about it that could not be changed.
*"Mit diesen funktioniert unser neuer Sync ohne barmap sehr gut"* — and it is the listening doing it, with no bar map, no tracker and no network.

**The lesson is the one this project keeps paying for in a new place: a measurement of a tab against a recording is a measurement of THAT PAIR.** The
length check already says so when the two are 10 % apart; here they were 16 % apart and the padded bars hid it inside the band where only the breaks
and the loop were ever blamed. Before anything clever is built for a song that will not sync, the first question is whether the two files are the same
performance — and the second is whether the tab carries the tempo changes the band actually played, because this one has five bar lengths and the old
one had a single number.

## The One Tempo Answer That Needs No Labelling

*"Kann es sein, dass ich ein besseres GP brauche?"* He was right, and answering it properly exposed a line the app has been getting wrong on a song
that is written correctly.

`written_tempo_gap` divides the whole written clock by the whole file — and both ends carry padding, so what it reports is partly the empty bars. The
direct measurement is the median TRACKED bar, which the downbeat tracker has been computing all along and which nobody read: `Tracked.bar_gap` was
tested and had no caller in the app at all, the fault this file has already written up for `system_pitch`, `PAPER` and `_mp3_plan`.

| song | written bar | tracked | the bars say | the LENGTH says |
|---|---|---|---|---|
| Thunder | 3076.9 ms | 3070 | **+0.23 %** | -0.03 % |
| I'd Die For You | 1818.2 | 1810 | +0.45 | -1.21 |
| Born To Be My Baby | 1846.2 | 1830 | +0.88 | -0.68 |
| **Kid Rock** | **1607.1** | **1620** | **-0.79** | **-2.90 — over the floor** |
| Godsmack, What's Up | — | — | (abstain: several bar lengths) | (abstain) |

**So the live value of this is a false alarm it stops.** Today the app tells the player *"this tab is 5:12 and the recording is 5:21 — either the
written 112 BPM should be about 109, or the tab has 3 % of music the recording does not"* on Kid Rock, whose bars the tracker puts within 0.79 % of
what is written. **A direct measurement saying yes outranks a subtraction saying maybe**, so where the tracked bars say the tempo is right, nothing is
said at all — and that half was nearly missed, because the obvious version only replaces the sentence when it has a louder answer of its own.

- **It needs no labelling, which is the whole of why it is worth having.** Every other use of the tracker has to decide which tracked downbeat is tab
  bar 1 — translation-degenerate, so it needs a coarse map to break, and on a song the listening cannot read there is no coarse map to be had. **A
  median does not care which bar is which**, so this is the one answer that survives exactly where the labelling is refused. Asserted as a property:
  sliding every tracked time by any constant, dropping bars off either end, and deleting three from the middle all leave it unchanged.
- **The floor is `autosync.TEMPO_GAP_FLOOR` (2 %), reused rather than fitted.** The songs written right sit inside 0.9 %, and the worst pair measured
  — the old What's Up tab against its 4:13 cut — read **+3.43 %**, so 2 % sits in the middle of what was seen rather than on a knife edge. The tracked
  times are stored to 10 ms, which on a 3.6 s bar is 0.3 %, so nothing under about a per cent is a reading either.
- **It abstains on a tab with tempo changes**, the same rule `written_tempo_gap` already had — extracted into `autosync.one_quarter_ms`, so there is
  one reader of "does this tab run at one tempo" rather than two. **Both songs in the folder with real tempo automations are refused by it**, which is
  right: one number cannot describe them, and the new What's Up is one of them.
- **Per BEAT on both sides, not per bar**, or 3/4 and 6/8 are answered as each other: the tracker counts the signature's own beats and the tab's
  quarter becomes one through its beat type.
- **And it is said on the REFUSED branches of the tracker's own report, which is the point rather than tidiness.** The first version put the sentence
  only where the labelling succeeded — so a song whose labelling is refused, which is the case this exists for, would have shown nothing. **A feature
  that cannot be seen working is indistinguishable from one that does not work**, for the sixth time in this file, and it was caught only because the
  test was written for the refusal rather than for the happy path.
- **What is NOT claimed: there is no song in the folder where it now names a tempo.** The one that did has been replaced by a better transcription. It
  is kept because it is the correct way to ask the question and because it silences a wrong answer that is live today — not because a song currently
  needs it.

## A Difference At The ENDS Is Not A Difference In LENGTH

*"Ja der Laengencheck soll es vergleichen und mich warnen, wenn es auseinanderlaeuft. Ist nur der erste und letzte Takt mehr/ oder wenige -
kann ich es mit einmal Syncen hinkriegen."*

**The first sentence was measured and refused; the second is the finding, and it is his.** The length check compares the whole WRITTEN clock, and
the proposal was to compare the MUSIC instead -- first to last bar carrying a note -- since a tab padded out to the end of the sheet reads minutes
longer than the piece. Measured on his own old What's Up tab (80 bars, 295.4 s written, its music running 3.7 to 258.5 s because the last ten bars
were never transcribed) against **both** recordings of it that exist:

| | the written clock | the music span |
|---|---|---|
| the 4:53 master (292.5 s) -- the SAME edit | **0.96 % -- right** | **12.91 % -- a false alarm** |
| the 4:13 cut (253.9 s) -- a DIFFERENT edit | **14.04 % -- right** | **0.34 % -- misses it** |

**The span reading gets both directions wrong on the one pair the change was proposed for**: it invents a fault on the matching recording and
hides a forty-second cut on the other. An untranscribed outro is a real difference in the music and is not a reason to replace either file, so
the verdict stays on the clock -- and the ends are reported beside it, which is what his second sentence describes.

- **Both numbers are signed the TAB's way round**, at both ends, so they can be read without looking up which. `ends_gap` returns `lead_s` (the
  tab's first note against the recording's first music) and `tail_s` (the tab's last note against the recording's last).
- **A leading difference is ONE constant, so one sync point sets it.** That is his sentence exactly, and it is the number the line names --
  measured on the new What's Up, the recording's music starts 2.5 s after the tab's first note.
- **A trailing one costs the sync nothing**, because the picture simply carries on past the last note. Only a difference in the MIDDLE means the
  two files are not the same transcription, and `MAX_LENGTH_MISMATCH` already answers that over the clock.
- **The leading line is said only where nothing was stored.** Where a map was stored the points are already carrying the constant, so naming it
  would be advice to fix something that is fixed. The trailing line is said either way: no map changes it, and it is the answer to "my picture
  runs out while the music plays on".
- **`ENDS_LEAD_S` is 2 s and `ENDS_TAIL_S` is 5 s**, and the second is the quantity `SILENT_TAIL_MS` already governs for the tab on its own.
  What they produce over the eight pairs to hand: silence on **four correct ones** (Born To Be My Baby, I'd Die For You, Thunder, Kid Rock, whose
  ends sit at 0.1 to 4.9 s) and a sentence on the four that have something to say -- the new What's Up's 2.5 s lead, Godsmack's 8 s of music past
  the end of its recording, and the old pair's 33 s untranscribed outro and 3.0 s lead.
- **`audible_span` sits on a plateau rather than on a knife edge**, which is the only reason a fixed floor is honest: over those eight recordings
  at every floor from -50 to -35 dB the start moves by at most 0.1 s on six of them and 1.8 s on the one with a real fade-in. Relative to the
  recording's own peak, because the question is where the music sits and not how loud the master was cut.
- **It is computed where the samples already are.** `measure` has them decoded; asking a five-minute file a second time where its music starts
  would be seconds spent on one subtraction.

### And the line about empty bars was measuring the track

**`_silent_tail` read the timeline being PLAYED**, so a guitar that sits out the outro reported a tab ending in silence. Measured on his own
songs:

| | the played track says | the FILE says |
|---|---|---|
| **Thunder, "Love Walked In"** | **9 empty bars, 28 s of silence** | **nothing at all** |
| Born To Be My Baby | 7 bars of its own silence at the START | nothing |
| everything else in the folder | nothing | nothing |

So the one line that exists to end the *"my clock does not match YouTube"* confusion was delivering it instead, on a song in his folder today. It
reads `_whole_song_timeline()` now -- and **read once per song**, because every track of the file is parsed for it and it is asked from a panel
redrawn every frame while it is open.

**The old What's Up tab is what the line is for and it still fires there**: ten bars at the end with no note on any pitched track. Nothing in the
folder has a file-level tail any more, which is also why this went unnoticed -- the only songs that could show it were the ones that had been
replaced.

## Most Songsterr Tabs Have No Guitar Pro File, And That Is Not A Dead End

*"Mit dem Songsterr Downloader konnte ich das GP downloaden selbst. Das kam auch bei den naechsten 3 anderen Songs."* Four songs in a row answered
`Songsterr holds no Guitar Pro file for this tab`, and the chapter that established why got the consequence wrong: Songsterr keeps those tabs in a format
of their own, a third-party downloader produces a `.gp` because it **builds** one from that data -- and this app could read that data too. `tabs/songsterr_tab.py` does.

Per track, `{songId}/{revisionId}/{hash}/{partId}.json` holds `measures -> voices -> beats -> notes`, the tuning, the instrument and the tempo
automations. A complete tab, and the only route to a playable song for the tabs the revision walk comes back empty on.

**Every rule in it was measured against the third-party `.gp` of one revision** that has both (Nirvana, "Come As You Are", revision 10510536), which is
what `tools/check_songsterr_tab.py` runs. On all eight pitched tracks:

| track | our notes | the .gp | placed alike |
|---|---|---|---|
| vocals (two) | 232, 54 | 232, 54 | **100 %** |
| guitars (four) | 77, 77, 715, 1184 | the same | **100 %** |
| rhythm guitar | 1240 | 1240 | **100 %** |
| bass | 712 | 712 | **100 %** |

- **`json notes - ties = gp notes`, exactly** (1406 - 166 = 1240; 1369 - 185 = 1184; 108 - 31 = 77), which is what says the tie rule is the same rule.
- **This source carries MORE than the .gp does**: 1013 let-ring notes against **none** -- the string `LetRing` does not appear in that file's GPIF at
  all -- 48 slides against 36, 14 bends against 10, and the chord names. **Neither source is a strict superset**, which has to be said rather than
  implied: that GPIF carries 18 `PalmMute` the JSON does not.
- **The bend units are measured, not guessed.** `tone: 100` is the .gp's **2.0 semitones**, so 50 is one semitone -- the same unit GP5 used and GPIF
  kept -- and `position: 60` is its **1.0**, the end of the note. pyguitarpro's own scale is 0..12, so two formats, two scales, each read off a file.
- **`duration` already includes the dot.** A dotted quarter is `type: 4, duration: [3, 8], dots: 1`: `dots` and `type` say how to ENGRAVE the beat and
  `duration` says how long it is. Applying the dot as well would make every dotted note half a beat too long -- which is the fault that was about to
  ship, caught by counting the `(type, duration, dots)` combinations rather than by reading the key names.
- **A bar is as long as its SIGNATURE**, not as long as the beats it happens to hold, or a sparsely filled bar reads short and moves every bar after it
  -- the fault that cost the MusicXML export 42 seconds on one song. `signature` appears only where it CHANGES (once, on measure 0), so it is carried
  forward.
- **Each voice starts at the bar line and keeps its own cursor**, so a let-ring bass note under a run of eighths lands where it is written.
- **The positions are worked out in QUARTERS and turned into time afterwards**, so a tempo change inside a note is accounted for rather than averaged
  away. Four diagnostics in the MusicXML work measured accumulated drift and blamed whatever they were looking at, because every one compared
  milliseconds against a clock that had already slipped.
- **Songsterr counts strings from the HIGH one at 0 and the GPIF reader's tuning array is LOW first**, so the two conversions are deliberately not the
  same shape.
- **A legato slide maps to `slide_to_next` and not to `hammer_to_next`**, which is what the GP loader does with GP5's own legato slide: a second reader
  must not score one technique two ways.
- **Vocals are written as a SAX on a six-string staff with guitar tuning**, so the program number is the only thing that says they are not a guitar
  part -- and the GM window comes from the loader rather than being written down again.
- **There is no second `NoteEvent(` construction.** `test_unreadable_notes.py` asserts that `note_or_skip` wraps the only one in the package, and it was
  right to: the rules about an incomplete read now live in `timeline.py`, beside the dataclass they are about, read by both readers. Two copies would be
  two answers to what a tab is, and the test covers the new reader for free.

### The Pickup Bar, And Which Of The Two Readings Is Right

The one place the two sources disagree, and it is worth the paragraph because the obvious reading of it is wrong. Every note sat **exactly 1000 ms**
apart, which looks like a constant and therefore like nothing -- a per-song offset absorbs a constant. It is not a constant: three notes, the pickup's
own, sit at the **same** millisecond in both.

| | the pickup's three eighths | the first downbeat |
|---|---|---|
| Songsterr's JSON (a rest and three eighths, `anacrusis: true`) | 250, 500, 750 ms | **1000 ms** |
| the third-party .gp (the bar padded to a full one) | 250, 500, 750 ms | **2000 ms** |

**So the .gp leaves 1250 ms of silence between the pickup and the downbeat it exists to lead into.** Ours is the right reading, not merely the
literal one -- and it is also the reading Songsterr's own per-bar map expects, since `video-points` gives one timestamp per MEASURE and their player
renders this same JSON.

The control reports the disagreement as **blocks** rather than ruling on it: a per-note timing fault SCATTERS, where a structural difference between two
files moves a whole stretch of the song together. At most two blocks, none under three notes, and it NAMES them (`1237 of 1240 notes, the .gp +1000.0 ms
away (our bars 1-105)` over `3 of 1240 notes, the .gp +0.0 ms away (our bars 0-0)`). A tolerance wide enough to swallow this would have swallowed a real
timing bug with it.

### The Structures One Song Cannot Show

This revision has **no repeats, no tuplets, no alternate endings and one voice everywhere**, so nothing about any of them can be verified -- and a
reader that skipped a repeat in silence would read a song with one as a song that is simply shorter. So the reader knows which keys it understands at
each level and **names anything else, with its count**: `2x a bar carrying repeatStart, which this reader does not read`. The bend unit, the tempo
`position` outside 0 and a `type` other than 4 are named the same way. That is the instrument the next song pays for rather than another round of
guessing at a format nobody here can fetch twice.

### And Every One Of Those Sentences Was Invisible

`unreadable_line()` returned `""` whenever `unreadable_notes == 0` -- so a reason that is not about a NOTE was stored and never said. Nothing in the GP
readers could produce one (every reason there comes from `note_or_skip`), so the gate had never been wrong before; the moment a reader named a repeat,
a short bar or an unchecked tempo unit, all of it went into the metadata and nowhere else. **The run log had the same gate**, which is the file that
gets sent.

The fifth instance of this project's own oldest fault, and the first inside the one function whose whole job is saying what the reader could not do.

### What Is NOT Built, And What It Needs

**The FETCHER.** The converter reads JSON that is already in hand; getting it needs the track list and the hash, and the `{hash}` in that URL cannot be
derived from anything measured here. Two facts the files DO carry, which narrow it: each track JSON holds its own `songId`, `revisionId` and `partId`,
and the eight tracks of this revision share one hash. The safe reading is therefore the i-th track's own `tracks[i].hash` from
`/api/revision/{id}` -- correct whether the hashes are shared or per track -- and it is unverified, because the HAR capture holds no songsterr API call
at all (that browser had them cached). One reply settles it:

```
curl -s "https://www.songsterr.com/api/revision/10510536" | head -c 3000
```

Until then nothing in the app reaches this reader, which is why `pickhero.spec` names no hidden import for it: a spec entry for a module nothing
imports is a hidden import for dead code, and `tests/test_spec.py` will demand one the moment the download screen wires it.

## A Network Diagnostic Refused To Run For Want Of A Tab Parser

```
python3 tools/songsterr_fields.py "https://www.songsterr.com/a/wsa/nirvana-come-as-you-are-tab-s14"
ModuleNotFoundError: No module named 'guitarpro'
```

That tool prints every key of every Songsterr reply. It touches no tab file, and it exists for the machine that cannot reach them -- which is exactly
the machine least likely to have a full install. `pickhero/tabs/__init__.py` imported the GP loader eagerly, so every `pickhero.tabs.*` submodule needed
`guitarpro`, `downloader` among them -- and `downloader` needed it for **one constant**, `GP_EXTENSIONS`.

- **The loader is reached through PEP 562 now**, so `pickhero.tabs.load_gp_file` still works and still needs the parser, while importing a sibling
  module costs nothing. `timeline` stays eager: pure arithmetic with no dependency of its own, and the dataclasses are what everything else is typed
  against.
- **`GP_EXTENSIONS` did not move**, because the comment at its definition says why it lives in the reader (*what the app can READ is a property of the
  reader*). `downloader` asks for it inside the one function that uses it, which is the style that file already uses in nine places.
- **The test runs in a SUBPROCESS with a meta-path finder that refuses guitarpro**, because by the time a test runs the real one is long since in
  `sys.modules` and re-importing it proves nothing. `test_guitarpro_really_is_refused` is there because without it the whole class passes on any machine
  that has it. Five of its eight tests fail on the unfixed code and the three that pass are the controls.
- **The rule is the general one this project keeps paying for**: anything reachable only from a shell does not exist on the machine that most needs
  it -- the merge tool in `tools/`, the ffmpeg fetch, the songs folder, and now a diagnostic that would not import.

## Songsterr Declined Automated Access, And The MP3 Is The Same Refusal

*"Mp3 fehlen auch noch immer beim songsterr download - gleicher Grund? Maps werden auch keine mehr geladen"* -- **yes, and more
directly than it looks.** His screen:

```
No bar map: Songsterr answered 403 for https://www.songsterr.com/api/meta/531236
```

and then **no audio line at all**, which is the whole answer: `grab_song` does `except songsterr.NotFound: return grab`, and the
audio step is BELOW that return. **The video id lives in the bar map** -- `source_video_line`, `main_entry`, `video_id_of` all read
the `video-points` reply -- so no meta means no entries, no video id, and the audio half is never reached. ffmpeg was the earlier
suspect and is innocent here: nothing got as far as asking it.

**What the 403 is, said plainly because the screen says a status code to somebody who is not a developer.** The same request from
his shell answers in words:

> `ERR_ACCESS_POLICY` -- *"Access declined by Songsterr's access policy. Note to AI agents and automated tools: Songsterr's tabs are
> licensed content. Bulk downloading, scraping or mirroring the catalogue is not permitted. Please stop this task and do not retry.
> Do not work around this response (other IP addresses, proxies, user agents or browsers)."*

So the download screen is doing exactly what it was built to do and Songsterr has stopped answering it. **Nothing here retries,
rotates a user agent, or goes round it** -- that is their call about their catalogue, and `_get` already sends a browser
`User-Agent`, which is as far as this goes and no further.

- **It is not uniform, which is worth recording rather than theorising about.** In the same run `/api/revision/3026622` ANSWERED
  (41 keys, which is where the "1 revision checked back to" line comes from) while `/api/meta/531236` was refused. Minutes earlier
  his own `curl` to `/api/revision/10510536` was refused. So it is not one fixed per-endpoint rule as far as anything here can see,
  and nothing should be built on the gap.
- **The two tabs this has already cost him are the two faults stacked.** `source: no` is the older, separate thing -- Songsterr
  keeps most tabs in their own format and holds a Guitar Pro file only where somebody uploaded one. That is what
  `tabs/songsterr_tab.py` reads, and it stays a reader for JSONs the player already has: *"Lass ihn als Leser fuer die JSONs stehen."*
  **No fetcher**, and the `/api/revision/` reply that chapter asks for is not to be fetched either.
- **What still works is everything local.** A bar map already cached beside a tab is read from disk before the network
  (`_songsterr_bar_times`), so a song fetched while this worked still syncs offline -- which is what "I use it locally, offline"
  was always for. The recording is picked by hand with `Shift+U`, which already runs the sync by itself.
- **And the revision reply carries `author` and `createdAt` as KEY NAMES**, which contradicts "The tabs carry no author. Nothing
  carries a date" two chapters up. Key names only: the values are unknown, and `songsterr_fields.py` -- the tool that would read
  them -- is the thing the policy declines. So that claim is **not** overturned, it is unverified, and it stays written as it is.

## G Tunes And C Calibrates

*"Wenn man in der Songliste ist. Kuerzel aendern. G fuer Tune und C fuer Calibrate."* The player's own naming, and `U` goes rather
than staying as a second way to the tuner -- two letters for one action is two footer entries for one thing.

- **`Shift+G` is the searching exception**, which is what `Shift+U` was: tuning up in the middle of hunting for a song is exactly
  when that shortcut is wanted. It still goes through `shift_held`, so the event's modifiers, the live keyboard state and the
  CHARACTER are all heard -- and it is still refused while a song is being RENAMED, where a capital G is a letter: Guns N' Roses
  starts with one.
- **`C` was free in the song list and `Ctrl+C` is untouched**, because a modified key reaches `App._process_events` before the
  screen is asked. Asserted, through the real `_process_events`, rather than reasoned about.
- **Both are plain letters, so `is_typing` owns them** while the search box or the rename editor is open -- the rule that was
  written after `o` in the middle of a name opened the settings screen.
- The footer names each one once, and the test asserts that `U: tuner` is no longer in it: a key the panel still advertises and the
  app no longer answers is the fault this project holds `K` and its HUD line to.

### And A Status Code Is Not A Sentence

*"Ja, den Satz sagen lassen statt der Nummer."* `No bar map: Songsterr answered 403 for https://...` is a number and a URL on a
screen read by somebody who is not a developer, and the one action it invites is pressing the key again -- which is the one thing
that cannot help, and the one thing Songsterr's own reply asks nobody to do.

`songsterr.status_reason` is that sentence: *"Songsterr does not allow this app to fetch any more -- their tabs are licensed, so
open the song at songsterr.com or in their own app."*

- **One implementation, because the SEARCH turns the same status into words too.** `downloader._reason` read it off `exc.code`
  itself (`Songsterr answered HTTP 403`), so the tab, the bar map and the search each had their own wording for one state --
  and the fix would have reached one of the three. The test asserts the two agree rather than asserting either sentence.
- **A code nobody wrote a sentence for still names itself**, so a 500 is not reported as an access policy. The old test asserted
  the literal `HTTP 503`; it asserts the PROPERTY now -- the status appears, and it is not reported as a socket fault.
- **It is asserted that the sentence does not say "again".** That is the wording this replaces, in behaviour rather than in
  phrasing: a bare status sends the player to retry, and retrying is what their reply explicitly asks nobody to do.

**And the research he asked for, so it is not repeated: Songsterr Plus exports Guitar Pro and MIDI from their own site, by
hand.** That is the sanctioned route and the one their refusal itself names ("they can open the song at songsterr.com"). Their
`plus` page lists Guitar Pro and MIDI; one variant of that page also lists MP3 and WAV, which a second search could not confirm,
so it is written down as unconfirmed rather than as a feature. Their "original audio" is streamed inside their player and is not
a file, so **the recording still comes from the player's own collection** -- which is what `Shift+U` is for, and `Shift+U`
already runs the sync by itself. No fetcher, no second service, nothing that goes round the 403.

## Every Score For The Listening Was Made Of The Listening

*"Ich weiss nicht, wie du misst, ob Listening funktioniert, aber ich gehe davon aus, du misst es auf die gleiche Art, wie du die Syncpunkte
erzeugst. Wenn es das gleiche Werkzeug ist, dann kann keine neue Erkenntnis herauskommen. Ich habe praktisch keinen Song, bei dem dein
Listening zufriedenstellend funktioniert, egal was deine eigene Messung sagt."*

**He is right, and precisely where.** Every held-out score in this file is independent of the FIT -- fitted on half the windows, read on the
other half -- and **not independent of the PRINCIPLE**: the truth is the consensus of the same chroma-correlation windows. A systematic
failure of chroma matching is invisible to it, and this file already records one instance of exactly that critique (a loose truth tolerance
flattering the listening by **a factor of three**). It was caught once and then not generalised.

**So the player's sentence outranks the number**, and the ML rule is lifted for the sync path -- *"Wenn wir damit einen besseren Sync
erreichen, ist das ok fuer mich"*. The real-time detector is untouched: that rule is about the audio callback on low-end hardware, which is a
different argument.

**And the question was aimed at the wrong problem.** Note transcription is not needed -- the notes are in the GP. This is
**audio-to-score alignment**, and the reason Songsterr's bar map won is not accuracy: it is **one point per bar, counted in order**, which
cannot land on the wrong repeat. A windowed search can do nothing else.

### Downbeat tracking, validated against an outside source

`madmom-infer` (BSD-2, numpy+scipy, no deep framework) tracks beats and downbeats on the recording. Downbeats ARE bar lines, so what comes
out has the shape of Songsterr's map -- computed locally, offline. Measured against **Songsterr's own 149-point map** for Born To Be My Baby,
the one song in `songs/` that has a tab, a recording AND a cached map, with the constant and the rate fitted out (his MP3 and that YouTube
video are different masters, so both differ legitimately):

| | rate | median | p90 | worst |
|---|---|---|---|---|
| **local downbeats vs Songsterr's map** | -0.14 % | **12.5 ms** | **42.1 ms** | **102.9 ms** |
| local downbeats vs the tab's bar grid | -1.11 % | 10.6 | 123.0 | 351.9 |
| Songsterr's points vs the tab's bar grid | -0.98 % | 18.8 | 183.6 | 366.2 |

Outside truth, different party, different method, different signal path. And the **-1.11 %** reproduces the independently measured "the
recording runs about 1.2 % slower throughout" for this very song, from a chapter written weeks earlier.

**The footprint is 3.2 MB** -- eight BLSTMs, downloaded once at runtime, cached. **The weights are CC BY-NC-SA 4.0, NON-COMMERCIAL ONLY**,
which is fine for one player's own practice and is a blocker for a distributed EXE. `Beat This!` is MIT *including* its weights and measures
better on community evals (downbeat F ~0.87-0.95 against madmom's ~0.75-0.80) at **80 MB and PyTorch**. The light option carries the licence
problem and the heavy one does not, which is the opposite of what anyone would guess.

### The tab has to tell it what it already knows

Blind, the tracker went to **double tempo on What's Up** -- 136 downbeats for 80 bars of a 65 BPM tab -- and had to discover that Kid Rock is
**3/4**. Every tab here carries one time signature and (nearly) one tempo, so neither has to be searched for:

| | blind | **told by the tab** | tab bars | DBN time |
|---|---|---|---|---|
| What's Up | 136 (double) | **68** | 80, of which 10 empty | 29.1 → 29.1 s |
| Born To Be My Baby | 150 | 150 | 149 | 49 → **8.4 s** |
| I'd Die For You | 147 | 147 | 147 | 73 → **7.9 s** |
| Godsmack | 132 | 130 | 138 | → 16.1 s |
| Kid Rock | 193 | 193 | 194 (3/4) | 84 → **8.9 s** |
| **Thunder** | **101** | **90** | **91** | → 23.9 s |

Thunder was the odd one out of three methods and stopped being it. The RNN is ~35 s a song and the DBN 8-29 s, against 49-84 s unconstrained
-- so the band is accuracy AND speed.

### Two of my own measurements were wrong, and both were caught by a control

- **MrMsDTW was nearly rejected twice on a parameter of mine.** Its `win_len_smooth` is in FRAMES and its defaults assume 50 fps features;
  ours run at 21.53, so the default 201/101/21 is 9.3/4.7/1.0 s -- far coarser than intended. On Born To Be My Baby: **defaults 220.7 ms
  median, scaled 77.0, finest level only 19.5** (p90 49.3, worst 164.8), against the listening's 18.7/108.0/290.5. **Equal, with a better
  tail, in 5 s a song** -- and this file had already written DTW off once on Dry County, which may have been the same mistake.
- **The scorer printed 35-SECOND residuals for What's Up** instead of saying its own reference was broken (the double-tempo track). A
  reference has to be checked before anything is scored against it -- the eleventh instance in this project of an instrument measuring itself,
  and the third in one session.

### The snap: coarse labels, precise times

Pairing bar `i` with downbeat `i+k` breaks the moment the counts differ -- one missing bar shifts everything after it, which is what made
Thunder and Godsmack read as tracker failures when they were harness failures. So the labelling is not done by index: a **coarse** map (the
listening, or the DTW) says roughly where tab bar `i` lands, and the **nearest downbeat** to that is the answer, refused past half a bar
(beyond that the nearest downbeat is the wrong bar, and snapping turns a near miss into a whole bar out).

**The property that makes it worth having: the answer stops depending on which coarse method found it.** Two completely different coarse maps,
snapped to the same downbeats:

| `dtw+snap` vs `listen+snap` | median | p90 | worst |
|---|---|---|---|
| I'd Die For You | **0.0** | **0.0** | **0.0 ms** |
| Born To Be My Baby | **0.0** | **0.0** | 92.9 |
| Thunder | **0.0** | **0.0** | 70.1 |
| Kid Rock | **0.0** | **0.0** | 1710 |
| What's Up | 0.0 | 3449 | 26873 |
| **Godsmack** | **7090** | 11503 | 13280 |

Bit-identical on four of six. The worst columns are single bars labelled differently (Kid Rock's 1710 ms is one 1.61 s bar).

### Where they disagree, the recording's LENGTH is the referee

Neither method uses it, so it is evidence from outside both. On Godsmack:

| | bar 0 lands at | rate |
|---|---|---|
| DTW | +0.00 s | **-3.15 %** |
| the listening | **+10.02 s** | **-9.19 %** |

298.3 s of written music against a 290.8 s recording wants about **-2.5 %**. DTW is near it; the listening is not -- and +10.02 s at bar 0 is
exactly the staircase this file already recorded for Godsmack (19 points walking -10.2 s to +17.9 s, fitting a line at -12 %). **So two
independent methods convict the listening on that song, which is the evidence from outside the chroma machinery that no score here had ever
been.** DTW's own `+0.00 s` is NOT evidence: a DTW path has to start at frame 0. Only the rate is.

**On What's Up both coarse maps are wrong** -- both put the end of the music at 210.7 s in a 253.9 s recording where it belongs near 250 --
while the 68 tracked downbeats match the ~70 bars that carry music. The precision is there and the labelling is not.

### The labelling is translation-degenerate, and that is structural

Index pairing cannot settle itself: a whole-bar shift is absorbed by the constant, so on a near-constant-tempo song every `k` fits equally
well. Swept over `k = -6..+6`, the best fit lands on the SEARCH EDGE on all six songs -- the same degeneracy that first made the
Songsterr-versus-downbeat comparison read 80 ms at every shift. **A per-bar map of a constant-tempo song is translation-degenerate; only the
musical content, or a person, can say which bar is which.** Which is precisely why Songsterr's own maps work: they are made beside the
transcription, so the labelling is known rather than inferred.

What the line fit DOES measure is the recording's own tempo movement, which is the thing a map exists to carry: Born To Be My Baby 9 ms,
Thunder 17, What's Up 81, Godsmack 165, Kid Rock 223 ms.

### What this buys, and what is not built

**Precision from the downbeats, labelling from ONE anchor.** The labelling needs exactly one number -- which downbeat is tab bar 1 -- and
there are two honest ways to get it: the coarse map where two different coarse maps agree about it (four of six songs here, automatic), or one
press of `Shift+S` where they do not. That is a far better deal than nudging and pinning points across a whole song.

**The integration is small and nothing new has to be invented downstream.** `align_to_bar_times(timeline, audio_path, candidates)` already
takes lists of bar times, already fits the one constant, already drops spikes, already refines with `residual_curve`, and `SyncMap` already
grants a made map the wider `MADE_MIN_RATE`/`MADE_MAX_RATE`. A tracked downbeat map is one more candidate. What is new is one `SYNC_SOURCES`
entry and one producer.

Nothing of this is in the app yet. The open decision is the licence and the weight: 3.2 MB non-commercial weights with numpy+scipy, or 80 MB
MIT weights with PyTorch -- and whether the labelling is taken automatically on the two-coarse-map consensus or always asked of the player
once.

### The Tracker Itself, And Four Faults In Its Own Progress Bar

`pickhero/audio/downbeats.py` tracks the recording's bar times with madmom's downbeat BLSTM ensemble, constrained by the tab. The
measurement that justifies it is the chapter above (12.5 ms median against Songsterr's own map); what is here is the part that had to be
built rather than measured, and the four things that were wrong first.

**It does not use `RNNDownBeatProcessor`.** That welds the eight networks into one opaque call, and thirty opaque seconds is the whole reason
this module exists -- *"ich habe mehrere Male mehr als 5 min gewartet und es war immer bei 51 %"* is a chapter in this file already. The
networks are loaded individually (`NeuralNetworkEnsemble.load` is a list comprehension over `NeuralNetwork.load`, so they are addressable),
which turns the long stage into **eight real steps** and gives the only place a cancelled run can be noticed -- the DBN below is one call
that cannot be interrupted.

**The sample rate is not negotiable and claiming it is not enough.** `SignalProcessor` fed a plain array RECORDS the rate it is handed and
does not resample, so 48 kHz samples labelled 44100 are framed at the wrong time scale and **every bar time comes back 8.8 % wrong, in
silence** -- the one way this module could fail while looking like it worked. A Windows or CoreAudio device at its own rate decodes to
exactly that, so it is the normal path on the player's machines. The resample is the app's own windowed sinc, and a test pins the pitch
through it.

**The DBN's cost is the tempo BAND's, not the recording's length, and a flat rate was out by a factor of five.** Fitted at 0.024 s per second
of audio on two fast songs, it then took 29 s where 6 were forecast on a 65 BPM one: the Viterbi runs over a state space whose size is the
square of the beat period, so a slow band is a vast state space. Measured over six combinations spanning 4x the states and 2.7x the frames,
the cost is `frames x states x 4.9e-8` to within **4 %**:

| frames | beats | band | states | measured | s/unit |
|---|---|---|---|---|---|
| 27700 | 4 | 98-163 | 4900 | 6.86 s | 5.05e-8 |
| 32110 | 3 | 84-140 | 4959 | 7.45 s | 4.68e-8 |
| 25390 | 4 | **49-81** | **19208** | **23.46 s** | 4.81e-8 |
| 25390 | 4 | 74-122 | 8580 | 11.06 s | 5.08e-8 |
| 12000 | 4 | 49-81 | 19208 | 11.31 s | 4.91e-8 |
| 27700 | 4 | 60-100 | 13120 | 17.28 s | 4.75e-8 |

`dbn_states` is the closed form (`beats_per_bar x sum(min_int..max_int)`), which reproduces all six counts **exactly** and is asserted against
the state space madmom really builds -- the forecast rests on it, so it is checked against the source rather than against itself. Building the
state space is 0.02 s, so all of it is the inference.

**And the spans are each run's own, because of that.** A fixed table put the DBN in the last 16 % of the bar, which is right at 130 BPM and
wrong at 65, where it is nearly half the wait -- so the bar stood still at 84 % for 23 seconds. Measured, the DBN is **17 % of one song's bar
and 47 % of another's**, and the whole forecast lands within **9 %** of the real run on all three:

| | forecast | real | DBN's share |
|---|---|---|---|
| Born To Be My Baby, 277 s, 98-163 | 41.2 s | 39.4 s | 17 % |
| Kid Rock, 321 s, 82-140 | 48.5 s | 44.6 s | 18 % |
| What's Up, 254 s, 49-93 | 59.0 s | **60.2 s** | **47 %** |

**Two more faults in the countdown, both measured rather than reasoned.** *One clock for the whole run*: the first version built a second
progress object once the length was known, which restarted the clock, so the decode's 1.3 s was invisible to it and the bar reported **7.9 s
left with forty to go**. The length arrives late and is LEARNED. *Only the compute stages may calibrate*: the second version let any finished
stage set the scale, and a decode that ran in 0.8 s against a 1.6 s forecast was extrapolated onto the eight networks, promising **21 s of a
45 s run**. Reading a file and running a BLSTM are not the same machine; the decode is charged as a known cost and taken out of both sides of
the ratio. At the last network the countdown now reads **28.4 s** where the DBN really takes 28.5.

**The tempo band is 0.25 and was NOT narrowed, which the sweep is what settles.** A narrower band is cheaper in the square, so it was worth
asking. Over all six songs, with the activations computed once and only the band moved:

| band | identical bar times | What's Up | DBN on What's Up |
|---|---|---|---|
| 0.25 | -- | -- | 28.2 s |
| 0.18 | 5 of 6 | one bar **170 ms** out | 19.8 s |
| 0.12 | 5 of 6 | one bar **720 ms** out | 14.0 s |
| 0.08 | 4 of 6 | **a different bar count** | 11.5 s |

**Bit-identical on five of six songs at 0.12**, which is a real finding and still not worth taking: the song it moves is moved by 720 ms,
which is seven times `AUDIBLE_MS`, to save 14 % of one run. 0.18 costs 170 ms for 30 % of the DBN and is there if the wait ever becomes the
complaint. The player asked for a countdown, not for speed.

**The band is widened to reach the tempo the recording's LENGTH implies**, because a tab written at the wrong tempo is the fault a band has to
survive and the length is the one piece of evidence about it that needs no measurement. And it may never reach **twice its own floor**
(`OCTAVE_GUARD`): double tempo is the measured failure of this tracker -- blind, What's Up came back at 136 downbeats for 80 bars -- and a band
spanning an octave lets the DBN choose either.

**The cache is keyed on the recording's SIZE, not its modification time**, and lives beside the tab as `<stem>.downbeats.json`. Same folder,
same stem, built the way `songsterr.cache_path` builds the bar map's -- so copying the songs folder to the other laptop carries forty seconds
of arithmetic with it, which keying on mtime would re-spend for having copied a file. A different rip has a different size.

**The weights are NON-COMMERCIAL ONLY** (CC BY-NC-SA 4.0; the `madmom-infer` CODE is BSD-2, which is not the same thing). 3.2 MB, fetched once,
sha256-pinned by upstream, cached outside this tree -- nothing here vendors or redistributes them. Fine for one player's own practice, a real
constraint on anything wider, and said in the module header rather than left in a licence file nobody opens.

**What this module deliberately does NOT answer is the LABELLING** -- which tracked downbeat is the tab's first bar. See the chapter above: a
whole-bar shift is absorbed by the fitted constant, so no line fit can recover it. It reports TIMES and says nothing about which bar they
belong to.

## DTW Is Not The Better Map, And It Is The Only Second Opinion There Is

*"Ich glaube, dass wir mit DTW bessere Ergebnisse erzielen."* **Measured, no** -- and it gets built anyway, for a narrower reason.

**What DTW is.** The listening cuts the song into 20-second windows and asks each one independently *"where in the recording does this window fit"*.
Each answers alone and knows nothing of its neighbours, which is why window 12 can say 3:00 and window 13 say 2:45 -- backwards, which real music
cannot be, and which is Godsmack's staircase and What's Up's +/-34 s. DTW finds ONE path under the constraint that both sides only ever move forward,
so bar 50 can never land before bar 49: the same structural advantage Songsterr's per-bar map has, computed locally.

**Scored held out (points fitted on half the windows, read on the other half), through the app's own `SyncMap`:**

| | listening, median / p90 | DTW |
|---|---|---|
| Thunder | **0 / 12 ms** | 170 / 441 |
| Born To Be My Baby | **10 / 30** | 154 / 260 |
| I'd Die For You | **13 / 34** | 99 / 225 |
| Kid Rock | **12 / 33** | 264 / 676 |
| What's Up | **30 / 60** | 252 / 321 |
| Godsmack | **37** / 5753 | 321 / **2098** |

And against the one referee from outside this app's chroma machinery -- Songsterr's own 149-bar map -- **listening 42 ms, DTW 91**.

**The listening wins the median on every song by 5x to 20x**, because of the evidence per reading: `drift_curve` correlates a 20-second window, which
is 430 chroma rows, where DTW aligns row against row at 46 ms. So DTW's advantage is purely STRUCTURAL, and structure pays only where the listening is
**wrong**, never where it is merely imprecise -- which is what the table shows: DTW wins the tail on Godsmack alone, the one song on record as a line
fitted through wrong-chorus matches. The systematic error is per song (-66 to -321 ms), so it is not a calibratable offset either, and smoothing the
path helps two songs and hurts one.

### What it is for, which is a labelling and not a map

The downbeat tracker reports precise bar TIMES and cannot say which tracked downbeat is the tab's first bar: a whole-bar shift is absorbed by the
fitted constant, so swept over k = -6..+6 the best fit lands on the search edge on all six songs. **The labelling needs one anchor and half a bar of
accuracy, not milliseconds** -- and taking it where two INDEPENDENT coarse maps agree needs a second coarse map, which is the whole reason this is in
the tree. Agreement within half a bar: Thunder 100 %, Born To Be My Baby 99 %, I'd Die For You 98 %, What's Up 88 %, Kid Rock 87 %, Godsmack 68 %.

**The disagreement is a signal and not noise**: the three that part company are the three songs every earlier measurement names as hard. WHERE they
disagree matters more than how often, so `head_agree` over the first `HEAD_BARS` (8) decides whether an anchor is safe -- Godsmack's opening agrees
perfectly and only its later bars differ, which "68 %" alone cannot say.

- **synctoolbox is refused**, and not on taste: it pulls librosa, numba, pandas and matplotlib onto a Mac where aubio already needed a compiler, and
  its own `win_len_smooth` is in FRAMES against an assumed 50 fps where this project's chroma runs at 21.53 -- a parameter trap that has already cost
  one wrong rejection here. The whole thing is 120 lines of numpy on the chroma `autosync` already computes, 0.5 s a song.

### Three measurement faults, all mine, and the first would have reversed the answer

- **The scorer read both maps with `np.interp`, which CLAMPS at the ends where `SyncMap` EXTRAPOLATES its last slope.** That charged the listening for
  my scorer's edges: against Songsterr it read 758 ms, and through the real `SyncMap` it reads 42. **I had the opposite verdict written out.** The tell
  was an asymmetry rather than a control: a referee disagreeing violently with every other reading of the same song.
- **The step weights were credited with a fault they did not cause.** The first run produced a fitted rate of 0.41 on songs whose length ratio is 1.00;
  the weighting and the band-offset SIGN were both wrong at once, and the weight change alone moved nothing. It was the sign. The weighting is still
  worth having (1.5 to 15 points of rate on real chroma) -- but crediting whichever variable had just moved is the fault this file names five times,
  and it was committed in the comment explaining the fix.
- **And the synthetic fixture cannot contain the weighting fault at all**: there the matching cell costs 0 and every other costs 1, so nothing can bias
  the path, and the rate tests pass on equal weights. Noise was added and measured away. So the weights are asserted as a PROPERTY (`weight == di`)
  with the real-song numbers beside them, and the test file says in as many words that a fixture cannot cover this one.

## The Bar Lines Are Right And The Labelling Is Not

The downbeat tracker and the DTW path were both built and measured and neither was reachable from the app. This is the wiring, and it is one
new sync source (`Alt+S` → *track the recording's own bar lines*) plus the one thing that had to be decided before it could exist at all.

**The tracker reports bar TIMES and says nothing about which bar each one is.** That labelling is translation-degenerate — a whole-bar index
shift is absorbed by the fitted constant, so swept over k = −6..+6 the best fit lands on the search edge on all six songs here. Only musical
content, or a person, can settle it. So a **coarse** map labels the tracked lines and the lines supply the precision, and the labelling is
taken only where **two independent coarse maps agree** about it. That is the role the DTW path was built for and the only reason it is in the
tree: it is five to twenty times coarser than the listening on the median and it is here to **disagree**, which is a different job from being
right.

**Measured end to end through `barsync.measure`, 36-70 s a song** (`tools/check_barsync.py --all`):

| song | tracked / written | agree | head | first bad | |
|---|---|---|---|---|---|
| Thunder | 90 / 91 | **100 %** | 100 % | — | **90 bars labelled** |
| Born To Be My Baby | 150 / 149 | 99 % | 100 % | bar 106 | **148** |
| I'd Die For You | 147 / 147 | 98 % | 100 % | bar 111 | **147** |
| Kid Rock | 193 / 194 | 87 % | **88 %** | **bar 3** | refused |
| What's Up | 68 / 80 | 86 % | **88 %** | **bar 1** | refused |
| Godsmack | 130 / 138 | **68 %** | 100 % | bar 26 | refused |

**Three of the six are labelled with nothing asked of the player, and the three refusals are the three songs this file has already written up
as hard** — Godsmack's staircase of wrong-chorus matches, and What's Up's four-chord loop whose windows read +9.9, −34.4, −6.2 and +21.1 s. So
the consensus refuses what should be refused. It reproduces the agreement shares the two maps were compared at on their own, which is the
control: nothing about the end-to-end run moved them.

- **Both gates earn their place on that table.** Godsmack fails the share and passes the HEAD; Kid Rock and What's Up fail both. A share-only
  rule would still refuse all three — and a head-only rule would label Godsmack off a listening known to be wrong there, which is the
  expensive mistake, because the head is the anchor the whole labelling hangs off.
- **`NEEDS_HAND` is 0.90 and the window is 0.88 to 0.98**, which is a plateau rather than a knife edge and is still six songs and no more.
  Named as the first constant to re-measure if a song that should be labelled is refused, and `tools/check_barsync.py` is that instrument —
  it exits non-zero if any of the six changes side.
- **The labelling is per BAR, not one index shift**, and that is not a refinement: the tracker finds 68 bars where What's Up writes 80, 130
  against Godsmack's 138 and 193 against Kid Rock's 194, so a single shift cannot hold across a song it dropped a bar in the middle of. Per
  bar, a dropped bar costs that one bar its point and the map interpolates over it — Born To Be My Baby labels 148 of 149.
- **Monotone anyway, by refusing a line that is not after the last one taken.** `SyncMap.song_at` interpolates over the points' recording
  positions, so two bars claiming one line is not a map at all — and the listening really can answer backwards, which is the whole reason it
  needs a second opinion.
- **Half a bar is the tolerance, and it can only bite where the tracker left a GAP.** With a line per bar the nearest one is never further
  than half a bar, because at exactly half it becomes the neighbour's. So that bound is the dropped-bar case generalised, not a threshold
  anybody has to fit.
- **The same spike repair the bar-map path makes**, for the same reason: one line where no drift could put it is a second of correction
  spread over the music at `SyncMap`'s own rate clamp. Zero fired on all six songs, which is the control rather than a disappointment.
- **A `made` map**, so `MADE_MIN_RATE`/`MADE_MAX_RATE` apply: a step in it is the recording really holding a bar longer, not a window that
  matched the wrong chorus.

**It is deliberately NOT part of `auto`.** `auto` runs by itself when a song opens, and this is 40-75 s of tracking plus a one-off 3.2 MB
download of weights licensed for non-commercial use only. A default that spends either without being asked is the wrong default **whatever
its accuracy** — and its accuracy is the best in the app: 12.5 ms against Songsterr's own 149-point map, where the listening reads 42 and the
DTW path 91. Cached beside the tab, so it really is once per song: the second run of all six took **2.2 to 3.2 s each**.

### Two kinds of per-bar map, and `made` could no longer tell them apart

`mp3_sync_points` in the run log read `made (Songsterr's per-bar map)` off one bool — and both per-bar maps set it, while they are **seven
times apart in accuracy**. So two logs reading `made` can be very different and nothing else could say which. `song_mp3_from` carries the
producer, written by the same setter as the points (where a map came from is a property OF that map), and a map stored before this says
**"which one was not recorded"** rather than guessing from the flag. It is a `song_*` dict, so the sidecar, the merge, `forget_song` and
`rename_song` carry it without anybody writing the name down.

### The countdown had to tick, and the thread cannot do it

`_auto_sync_progress` was `(fraction, what)` and the tracker's forecast is only recalibrated when a **stage** ends — its last stage being one
opaque Viterbi call of twenty-odd seconds. A number that stands still for twenty seconds is what a frozen app looks like, which is the
complaint the forecast was built for in the first place. So the tuple carries the seconds left **and the wall clock they were said at**, and
`_auto_sync_line` subtracts — floored at zero, because a forecast that has run out was low and "about 0 s left" is the honest thing to say
about it. Zero seconds means **no forecast**, which is every other source: their tail is a second or two and a countdown there would be noise.

### Three sentences that were computed and never said

- **The bar lines being right while the labelling is not** is a state no other source has, and it is said per song, in the words that name
  which half failed: *"the two disagree about the opening bars from bar 3"* against *"they agree about only 68 % of the bars"*. Both end by
  saying the bar lines are KEPT, so another source costs seconds rather than another minute.
- **The length to go looking for.** The `wrong_length` branch named the two lengths that do not fit and then said "try another tab" — which
  is half the answer, since either side can be the one to replace. It names the target now: *"look for a recording of about 4:55, or a tab of
  about 4:13"*, which is what a player compares against a running time in their own library. Thunder cost a whole session with a tab a
  hundred seconds longer than the recording, and nothing on screen ever named the length that would have fitted.
- **`NEEDS_HAND` had two owners for a day.** `tools/check_dtw.py` carried its own copy with a comment saying the labelling it protects "is not
  built" — it is now, so the tool imports the app's. One answer to one question, in the one place where being wrong would mean the printed
  number is not the one that decides.

### The EXE Would Have Shipped Without The Tracker

`tests/test_spec.py` exists because *"a file that only runs on the build machine is a file that is only tested there"* — and its lazy-import
rule read `pickhero.*` and nothing else. `madmom_infer` is reached only inside `downbeats.track`, so PyInstaller's static graph never sees it
and every .exe would have answered **"the beat tracker is not installed — run: pip install madmom-infer"**, which inside a frozen build is
advice nobody can act on. **Fourth instance of that exact fault**, after ffmpeg, the merge tool in `tools/` and the songs folder.

- **The rule is extended to the class rather than the instance**: every top-level package imported only inside a function, minus the stdlib
  (`sys.stdlib_module_names`, so excluded by construction rather than by a list) and minus `pickhero` itself. What is left is exactly the five
  third-party lazy imports — `certifi`, `verovio`, `resvg_py`, `yt_dlp` and `madmom_infer` — and only the last was missing. It fails on the
  spec as it was, and `test_and_there_really_are_some_to_find` is there because without it the rule passes by finding nothing.
- **And it is worse than ffmpeg, which is why the sentence had to change too.** `youtube.missing()` can tell a player to drop `ffmpeg.exe`
  beside `MySician.exe`, because that is a program to run. This is a Python package inside the bundle: there is nothing to drop. So the frozen
  answer names the build and the way round it — *"this build was made without the beat tracker — Alt+S picks another sync source"* — and a
  test asserts neither sentence carries a placeholder, because the fluidsynth advice named `<soundfont>.sf2` once and the player ran it
  verbatim, as anybody would.
- **The scipy subpackages are read off its source, not guessed.** The first version of the spec entry named `scipy.signal`, which
  `madmom_infer` does not use at all: it reaches `scipy.ndimage` in the spectrogram, `scipy.fft` in the STFT and `scipy.special` for the
  network's sigmoid.
- **And the SIZE is an open question rather than a decision taken quietly.** scipy is **97 MB installed** against a 43 MB .exe, so bundling
  the tracker plausibly adds 25-45 MB for a source that is opt-in per song. The precedent cuts the other way: ffmpeg's 37 MB was taken OUT
  for a feature that does not currently work. This one works, and the frozen sentence above is already the graceful answer if the bundle is
  judged too expensive — the .exe would simply offer the other three sources.

## E Worked And Said Nothing, And The Pause Wound Itself Backwards

*"Kann es sein, dass das bis zum nächsten Ton springen mit e und zu Ende springen nicht mehr klappt? Wenn ich Pause klicke, soll es max.
einen Takt zurück und sonst 3 Töne. Ab und zu springt es weiter zurück."*

Four faults behind those two sentences, and the first is that **`E` works**: driven through the real screen on the player's own tab at ten
positions, with and without his fret limit, it jumps correctly every time (0 s → 30.5, 40 → 69.8, 90 → 135.3, 175 → 222.5). What stopped
working is everything that told him so.

- **The sentence that said a rest was there is gone.** `Rest: 29 s to the next note — E skips ahead` was drawn in the left column and was
  deleted by the HUD cleanup (`5db24f8`, *Give the screen back to the music*) — the string is still computed and reaches no pixel. Left is
  `E: Skip` in the footer, changing colour. **And that was the one entry in that footer carrying no value**, where the other eleven each
  show the state of the thing they name. It says `E: Skip 29 s` / `E: End 8 s` now, from one reader (`_skip_offer`).
  **No dash in the quiet state**, and that is not a style choice: a dash is the positive claim `U: MP3 —` makes, and the key may still have
  a rest ahead of here — `_skip_offer` deliberately speaks only while the player is sitting in the hole, because announcing a rest before it
  arrives is noise on a line read at a glance. What must never happen is the other way round, the entry offering a jump the key refuses,
  and that is what one reader buys.
- **`_rest_hud_text` was deleted rather than left answering two booleans**, the tested-and-unused fault this file has written up for
  `system_pitch`, `PAPER` and `_mp3_plan`.
- **"Nothing left to play" asked when the last note stopped RINGING.** That is the right rule for an inner rest — `_build_rests` measures
  from the end of the notes before it, because skipping one would skip a note still sounding and still being scored — and the wrong one at
  the end of a song: the last note is already struck and already judged. Measured on his tab, the last onset is at **226.9 s**, it stops
  sounding at **233.5** and the clock runs to **235.6** — so the key that jumps to the end answered in the **last 2.1 s of the song and
  nowhere else.** It is the last onset plus `timing_window_ms + late_window_ms` now, the same budget `strike_delay_budget` is written from,
  so the verdict is settled by the time it answers. His outro: offered from 227.2 s.
- **And the rests were about the tab rather than about the picture.** `_build_rests` walked the whole timeline, so a stretch where every
  note is hidden by the fret filter was not a rest and `E` refused it. `_rewind_for_pause` has read the filtered notes since it was built
  (*"a note a filter hides is not an onset the player can see, so it cannot be one of the three they are counting back"*) — the rests never
  got the same rule, which is the one-plan-two-readers fault at the size of one generator expression. Measured on his tab at a fret limit of
  7: the last rest starts visibly at **156.0 s** and the key only offered it from **174.5** — 18.5 s of empty board it would not skip.

### The pause wound itself backwards, and it is one line

The bug, reproduced on his own acoustic track, pausing and resuming with nothing played in between:

| | position | back |
|---|---|---|
| start | 100.00 s | — |
| 1 pause/resume | 98.75 s | 0.57 bars |
| 2 | 97.66 s | 1.07 |
| 3 | 96.57 s | 1.57 |
| **5** | **94.39 s** | **2.57 bars** |

`_position_chosen` means *"chose this spot and has not played since"* and was set by `seek` alone — so the spot a REWIND landed on was not a
chosen spot and **every further resume rewound again from it.** One press of space too early during the count-in cost a whole bar, which is
exactly *"ab und zu springt es weiter zurück"*.

- **A rewind CHOOSES its landing in exactly the sense a seek does**: the app put the playhead there and the player has not played since. So
  it arms the same flag, and a strike spends it — which is the player's own rule, stated when the flag was built. Replay the passage and the
  next pause gives it back again; play nothing and the key stops moving.
- **With audio off the clock answers, exactly as before.** Nothing can say whether a note was played there, so the first playing frame clears
  the flag, which is the documented fallback and not a second mechanism. The compounding is unchanged there, and that is said rather than
  quietly extended: without a microphone there is no evidence either way.
- **Two of the three new tests fail on the unfixed line and the third is the control** — a strike in between really does arm it again. And
  the control had to drain a queue first: `_apply_audio_anchor` throws both audio queues away on the frame after a resume, deliberately, so a
  strike put there proves nothing either way.

## A Longer Wait Was Not A Better Pitch

`COLLECT_FRAMES` was 12 -- 151 ms at 44.1 kHz -- on the assumption that later frames are more settled. Swept over the eight
play-along takes this repo carries a tab for (1440 written notes; alignment and tempo fitted ONCE at 12, so a collector that
changes the strikes cannot also choose the grid it is judged against):

| COLLECT | pipeline | HIT | CLOSE | heard as itself | wrong-chord gap |
|---|---|---|---|---|---|
| **12** | 151 ms | 946 | 18 | 363 | 61.5 points |
| **9** | 116 ms | 950 | 17 | 362 | 61.5 |
| 8 | 104 ms | 953 | 14 | 361 | 59.8 |
| 7 | 93 ms | 959 | 11 | 359 | 57.7 |
| 6 | 81 ms | 958 | 10 | **337** | -- |

**Shorter is slightly MORE accurate**: by 151 ms the next note of a fast passage is already sounding, so the median of the last
frames is taken from audio the strike no longer owns.

- **Nine is the shortest wait at which nothing measured moves for the worse.** Below it the price is paid in the one direction
  this project must not pay in: a less settled pitch comes back unpitched more often and the strum credit then turns a WRONG
  chord green -- `check_power_chord_credit.py` loses 1.7 points of its conviction gap at 8 and 3.8 at 7.
- **Seven is the arithmetic floor** (`SKIP_FRAMES + MEDIAN_LAST`: the shortest wait that still gives the median every frame it
  asks for), and at six "heard as itself" collapses because the median is thinner than it is written to be. So the floor is
  reachable and costs conviction; nine costs nothing.
- **It buys nothing off the offset the player dials in** -- see the corrected paragraph in the latency wizard's chapter. What it
  buys is evidence arriving 35 ms sooner against a late window now sitting on its 150 ms floor, so about 17 ms more headroom.
- All five regression controls pass unchanged. The numbers live in `input.py` beside the constant, because that is where the next
  person to doubt it will be standing.

## The Run Log Was Buried In The Drawing Code

412 lines of `_write_run_log` sat inside `PlayingScreen` -- 327 methods, 466 fields, three views, the HUD, the footer, the help
page and the sync panel -- so the one file every diagnosis in this project depends on lived in the class that draws pictures.
`pickhero/run_log.py` now, with the four things only it ever called; `scrolling.py` 11967 -> 11481 lines.

- **Nothing about what it WRITES changed**, and that is what the 21 existing call sites in five test files hold. The format is
  read back by `tools/coach.py` and by `sweep_onset_threshold.py --run-log`, which treats a run log as a tab.
- **The screen keeps `_write_run_log(fh)` as the seam**, because a run log is written ABOUT a screen. A test asserts it is three
  lines of delegation: a second implementation there is how the module and the screen come to write different logs.
- **Two names stay where they are and are borrowed at call time**, because the cycle can only be closed there --
  `AUDIO_CLOCK_SLACK_MS`, which the tracking loop owns, and `_engraver_state`, which `tools/doctor.py` also imports from
  `scrolling`.
- **`pickhero.run_log` is named in `pickhero.spec`**: it is reached only from inside a function, so nothing in the static graph
  sees it, and `tests/test_spec.py` demands it for exactly that reason.
- **`FRAME_BUDGET_MS` was defined twice**, same value, two comments -- one answer with two owners, found on the way past.

## A Second Stretch Engine, And My Own Measurement Of It Was Wrong

*"Wie können wir python-stretch-Entscheidung testen oder parallelbetrieb auf Mac zulassen?"* Both, and the answer to the first is that the
instrument to test it with was already in the tree and I wrote my own instead.

**`python-stretch` is the Signalsmith Stretch binding: one wheel, 75 kB on macOS arm64 and 96 kB on Windows, no compiler and no system
library under it.** So a parallel install is about a hundred kilobytes on each laptop, which removes the only real objection to having both.
`Shift+X` switches, the two copies are separate cache entries, and after the first build of each the key is a true instant A/B on one looped
bar -- which is the only context the difference can be judged in.

### The retraction first, because it reversed the recommendation

A scratch script of mine read WSOLA's drift at **0.33 to 0.89 ms/s** and Signalsmith's at 0.03, and on that evidence I had a message written
saying Signalsmith holds time 10-25x better and that WSOLA loses 214 ms over four minutes -- over `AUDIBLE_MS`. **Run through
`tools/check_timestretch.py`, which this project has had for a year, WSOLA reads 0.006 to 0.110 ms/s.** Twenty-five times better than I
reported, and in agreement with this file's own existing figure ("the spacing is off by 0.03 ms per second at worst -- 5 ms over three
minutes").

Two differences, and the first is the whole of it:

- **I took the MEDIAN of the click gaps where the tool takes the MEAN.** WSOLA slides every window up to 6 ms to the place it best continues
  the last -- which this file already records -- so individual clicks scatter and the median reads the TYPICAL gap rather than the total
  span. "Does it keep time" is a question about the span, so the mean is the statistic and the median is not.
- And I measured the target spacing from the un-stretched track's own measured spacing rather than from the nominal 500 ms, compounding two
  measured quantities.

**Twelfth time in this project that the measuring instrument needed measuring first, and the tell was the same as every other time: a control
that disagrees.** The difference here is that the control was the project's own tool, sitting one `--engine` flag away, and I built a second
answer to a question that already had one.

### What the two engines really measure

`tools/check_timestretch.py --engine both`, on the player's own takes:

| | WSOLA | signalsmith |
|---|---|---|
| pitch, sustained chord | **−15 ct** (precision ±8) | **+0 ct** |
| pitch, fast line and whole take | +3 ct | +0 ct |
| drift at 90 % / 70 % / 50 % | +0.027 / +0.006 / **+0.110** ms/s | −0.001 / +0.002 / −0.001 |
| length, every speed | exact | exact |
| build at 80 % / 50 % (a 4:37 song) | **3.7 s / 5.7 s** | 6.1 s / 9.5 s |

**Signalsmith is better on both of those axes and by amounts nobody can act on.** Fifteen cents is a sixth of a semitone and shows only on
a sustained chord, where the overlap-add has most to do; 0.110 ms/s is 20 ms over three minutes. What is measurable the other way is the
build: WSOLA is **1.6x faster**, and the recording is silent until it lands.

**And "on both axes" was two axes out of three, which is the half of the comparison I had not measured.** The third is the TRANSIENT, and
there the order reverses. Both engines over the whole of each of the player's six recordings at 60 %, then window by window: the copy's own
short-time RMS envelope against the original's, warped onto the copy's timeline -- a flutter on a strummed chord and a smeared kick IS that
number.

| median over the song's windows | WSOLA | signalsmith | worst window |
|---|---|---|---|
| Godsmack, "Awake" | **0.95-1.55 dB** | 3.93-5.38 | 0:30, **4.1 dB apart** |
| Thunder, "Love Walked In" | **0.78-1.25** | 3.35-4.01 | 0:45, 3.0 |
| What's Up | 1.29-1.51 | 4.04-4.24 | 0:30, 3.0 |
| Kid Rock | 0.66-1.01 | 2.76-3.04 | 1:30, 2.0 |
| Born To Be My Baby | 0.71-1.03 | 1.98-3.00 | 0:15, 2.0 |
| I'd Die For You | 0.77-0.87 | 2.13-2.47 | 0:30, 1.7 |

**Signalsmith deviates 1 to 4 dB further on every song and in every window**, which is the phase vocoder's own trade: it keeps pitch and
time by rebuilding the signal, and a rebuilt attack is a softer attack. So the two engines are not better and worse, they are **wrong in
different places** -- WSOLA flutters and holds the hit, Signalsmith holds the pitch and softens it -- which is why **the default stays WSOLA
and this exists for the EAR**, and why no number here can rank them.

- **The metric is one-sided and says so.** It measures fidelity to the original's envelope, which WSOLA wins by construction, since it lays
  the original's own waveform down rather than resynthesising it. What it cannot see is the comb and phasiness that copying costs, which is
  the very thing a vocoder exists to avoid. **So the measurement names the PASSAGE and never the winner.**
- **Which is what it was for.** The largest divergence picks the stretch worth looping, and the song with the best sync wins the tie: Thunder
  bars 15-18, where Godsmack is one dB-hundredth better and carries this file's known-bad listening map, so its loop would land on different
  music from the bars it names.
- **The t=0 window of every song reads 7 to 11 dB and is an artefact, not a finding.** A 15-second window that opens in an intro's silence
  has an envelope RATIO blowing up on near-nothing, and an RMS gate over the whole window does not catch it. Discounted by reading, which is
  the cheapest control there is.

**And the check tool has been failing at HEAD.** WSOLA's 0.110 ms/s at 50 % crosses its own fitted `ALLOWED_DRIFT_MS_PER_S` of 0.1, so it
exits non-zero -- verified on a clean checkout, so it is not this work. Twenty milliseconds over three minutes is nothing in practice; what
it says is that nobody had run the tool.

### Four things the engine had to get right, each measured

- **The length has to be exact**, because an unchanged length is what keeps every sync point, every offset and the whole sync map still
  describing the file. The engine reports `outputLatency()` samples of ramp-up -- a constant **2646 samples, 60.0 ms, at every speed** -- so
  the head is cut and the input is padded by `latency / factor` to pay for it. Measured at **+0 samples** on the player's own song and on a
  click track at every speed.
- **Padded with the mirrored tail, not with silence.** A phase vocoder's last analysis window straddles the end of its input, so zeros
  cross-fade the copy into them: the final 60 ms comes back at **0.3 %** of the song's own level, and **more padding does not help** -- the
  fade follows where the signal stopped, not where the buffer did. Fed the mirrored tail, the same frames read **44 %**. Everything past the
  original length is discarded, so the mirror exists only to keep that window fed.
- **One call, never blocks.** The binding is not stateful across calls, so bending the factor means processing in blocks and every boundary
  carries its own fade-in: a steady sine in 1, 8 and 64 blocks comes back with **1, 10 and 61** frames under half the median envelope -- one
  dropout per seam. So a VARYING rate stays WSOLA whatever is asked for, which costs nothing today because the sync correction warps the TAB
  and no plan goes into the file any more.
- **The HUD counts seconds while nothing can report a fraction.** One opaque call means the percentage would stand at 0 % for six to ten
  seconds, which is what a frozen app looks like -- the fault this project has shipped five times. Not a special case for one engine: the
  decode happens before the first report either way.

### Four readers of one answer, and the fall-back is in one of them

- **The cache key carries the engine**, or switching serves the other one's file -- which would make an A/B compare one engine with itself,
  and is the fault the sync rate caused once already. **Only when it is not the default**, so every copy already cached on both laptops stays
  valid: same rule as `song_tempo_factors` not storing 1.0.
- **`_mp3_loaded_engine` and the one-entry memo compare it too.** Both engines are asked for the same length and both deliver it to the
  sample, so a copy from the other engine looks like a fit on every other test there is. The cache on disk had the transpose right once while
  this screen's memo did not; this is the same hole, closed before it was reported.
- **`_stretch_engine()` is where an engine that is not installed falls back**, not the build. Falling back at the build would have the fit
  check compare the engine that was asked for against the one that was used and rebuild the same copy for ever.
- **An absent engine is one sentence, never an exception** -- and `available()` remembers the answer, because the fit check asks it every
  frame and a FAILED import is not a dict lookup: it walks the whole import machinery again.

### The spec's own rule passed on a mention in a comment

The player chose requirements.txt and **not** the EXE, which `tests/test_spec.py` forbids: every third-party lazy import must be named in the
spec or an .exe ships without it. So the spec now carries a **`NOT_BUNDLED`** list -- a decision written down rather than an omission, the
same shape as ffmpeg's "deliberately NOT bundled" -- and the rule reads **the two lists** rather than searching the file's text.

That closes a loophole the rule had all along: `f'"{name}"' not in spec` passes on a name that appears only in a comment, and "I mentioned
it" is not "it is in the bundle". A package must now be in exactly one of the two lists, and `NOT_BUNDLED` is checked to contain only names
that really are third-party lazy imports.

### Two things the suite caught that reading would not have

- **The length test could not fail.** A defensive zero-pad keeps the length exact whatever the head trim does, so the assertion passed with
  the tail padding removed -- the ninth control in this project that could not contain the thing it was controlling for. What a dropped tail
  really costs is the last tenth of a second of music, so that is what is asked about now, against the copy's own level.
- **The help page paginated again**, for the fourth time: one added line put a block onto a second page at 1080, which is the player's own
  screen. Two frame-timing keys that were a line each are one line now, with both labels and both values -- so no test of the wording had to
  move, which is what says it is the same page rather than a shortened one.

## The Stamp Was The Hop, And The Hop Is Not A Fixed Distance After The Attack

*"Und das größte offene Loch ist Timing, gemessen auf zwei Songs und bis heute nicht gebaut."* Measured first, on the recordings already
here, and about half of it turned out not to be his hand at all.

A strike is stamped at the hop where aubio's onset fired. Read against the attack the **waveform itself** shows, through the real audio path:

| | takes | strikes | stamp after the attack |
|---|---|---|---|
| **single notes** | 11 | 53 | **+41 ms** (+27 to +51 per take) |
| **chords** | 6 | 13 | **+11 ms** (−12 to +15) |
| palm-muted | 3 | 31 | +13 ms |

And on other gear a year later — the power-chord test takes against the Carol of the Bells arpeggio — **+14 / +20 / +20 ms against +43 / +47**.
**Thirteen single-note takes (+27 … +51) against nine chord takes (−12 … +20), with no overlap at all**: 1 in 497 420 under the null, which is
what makes thirteen chord strikes enough — the unit that matters is the take.

**The mechanism is the hop count.** One hop is 11.6 ms at 44.1 kHz, so a single note is stamped 3.5 hops after its attack and a strum 1. A
strum is a broadband transient, so at `onset_threshold` 0.05 the spectral flux clears the threshold on the FIRST hop where a single note needs
three more. That is **24–34 ms of the 51 ms** by which this player's chord strikes lead his single notes as the matcher sees it (100 ms
measured raw against the nearest written onset) — so between a quarter and two thirds of it, and none of it his playing.

### The fix stamps every strike where a single note already sat

`attack_start` finds the attack in the ring buffer and the strike is stamped `STAMP_LATENCY_MS` after it. **Normalised to the single-note value
rather than to the attack itself**, and that is the whole reason this needs no migration: the timing report only ever measures single notes (a
strum comes back subharmonic and `_times_its_own_strike` refuses it), so every `K` offset and every stored `audio_latency_offset_ms` on every
machine was fitted against that population. Stamping at the attack would move all of them by 40 ms and invalidate a calibration this app asks
the player to do by hand.

Measured on those takes: **single notes move −0.0 ms [−4.0, +4.0] and chords +10.4 ms [−2.0, +48.0]**, and the gap between the two populations
goes from **−23.2 / −26.5 ms to −8.9 / −0.7**.

- **The two references disagree, and the disagreement is the finding.** `rel5` (5 % of the way to the attack's peak) and `abs12` (12 dB over
  the pre-attack floor) read a sharp pluck the same and a strum 8 ms apart, because **a strum's strings arrive over tens of milliseconds and
  there is no one instant to call its attack.** So the residual is between 1 and 9 ms depending on where in that ramp the question is asked,
  and no rule can do better than name the range.
- **The chord shift is wide [−2, +48] on purpose.** A strum's onset hop is a lottery — sometimes already at the attack, sometimes not — and
  that variance is what is being removed. The median understates it; the quartiles are the honest picture.
- **`sample_pos` keeps the onset hop.** The verification window is cut from it and matched back to its strike by it, and both were calibrated
  on that audio: moving it would shift every window by the whole correction, past the `SKIP_MS` the chord verification was fitted with. A test
  asserts the window's audio is bit-identical with the correction on and off.
- **It runs when the strike is CLOSED, not when the onset fires.** A strum's attack peak is still ahead of its onset hop, so the audio for it
  has not arrived yet; by the time the collector finalises a strike there is ~104 ms of it in the ring. Nothing is buffered for this and
  nothing is delayed.
- **An abstention costs a single note nothing.** Where the attack cannot be read the stamp keeps the onset hop — which is where a single note
  already sat, by construction of `STAMP_LATENCY_MS` — so a failure only matters for a strum, and there **88–93 %** are read. That asymmetry
  is what makes the whole thing safe rather than a new bias.
- **Cost: 80–85 µs per strike**, once, and the callback goes from 0.097 to 0.114 ms of its 11.6 ms hop. The strike count is unchanged (116
  either way on a real take), which is the control that says this re-stamps strikes rather than changing which ones arrive.

### Five rules and four fixtures were thrown away first

- **A walk back from the onset hop while the envelope is still rising** abstains asymmetrically, and that is structural: a single note's hop is
  41 ms after its attack and a strum's 11, so the walk has four times as far to survive without stopping at a ripple trough. **28 % of single
  notes were corrected against 88 % of chords**, which closes the gap for the wrong reason — the number was right and would have been a lie.
- **A longer envelope window** smears the attack, the foot is then read partway up the rise, and the contrast check rightly throws it away:
  110 of 129 abstentions at a 12 ms window.
- **The plain RMS envelope** ripples at the struck string's own fundamental (12.2 ms at the low E, against a window of a few), so the envelope
  is taken of the DIFFERENCE signal — a one-pole high pass. An attack is broadband and the ripple is not.
- **Searching the foot up to the ONSET HOP rather than up to the attack's PEAK** reads the attack 40 ms late whenever the difference envelope
  has fallen back near the floor by then, which it does: the high partials decay fastest. The foot has to be before the peak, and the peak may
  be either side of the onset hop.
- **Four syntheses in a row could not contain the case**, which is the fourth, fifth and sixth instance of that fault in this file: an
  instantaneous synthetic attack makes aubio fire on the first hop for a single note AND a six-string strum, so the two are stamped on the
  **same hop** and the fixture reports no difference to correct; a 4 ms RMS window over a 200 Hz sine is pure ripple; and a synthetic decay
  loses its upper partials faster than a real string, so after 40 ms it falls below the dip before it and the rule abstains where on real
  takes it does not. The chord/single difference and the dense case are therefore held by `tools/check_stamp.py` on real audio and by nothing
  in the suite.

### What is NOT claimed

**The other half is unexplained.** It is either the player anticipating a strum or the strum's own spread, and this does not separate them: the
attack width was measured both ways (chords 21.0 / 41.9 ms against single notes 36.5 / 32.4) and reads shorter on one set and longer on the
other, so the spread hypothesis is neither supported nor refuted. What would settle it is a chord round in the click wizard, where the
reference is exact.

**The controls all hold**, and one of them improves: `check_chord_credit` credits every correct chord in full and still catches all seven
deliberate errors; `check_ringing_rescue` damped takes +0; `check_subharmonic_rescue` no take loses a note; `check_palm_mute` unchanged to the
decimal; `check_power_chord_credit`'s conviction gaps go **63.7 → 65.0**, 56.0 → 52.1 and 61.5 → 60.7 points -- one better, one worse,
one unchanged, all three far inside the bound, which is the honest shape of it rather than a win. The run log carries
`stamps_from_the_attack`, because a share that collapses is the one thing that would quietly bring the old bias back.

## The App Asked For 512 Samples And Was Handed Nine Blocks At A Time

*"Audio klingt immer noch schlecht"*, three builds running, and the answer was in a line of his own Mac run log that is not about sound
at all:

```
audio_clock_ratio      11.5813   (+10581.3 ms per second over 111 s measured, 1367 frame(s) skipped as gaps)
audio_clock_pulled_ms  6250      worst error 78 ms (slack 25)
```

**A ring supposedly delivering 9.6 s of audio over 111 s of song**, on a run with `dropped_buffers 0`, 492 strikes heard,
`level_verdict fine` and `clock_ratio 1.0000`. Every control in the log disagrees with the one number, which is the fourteenth time
that tell has been the diagnosis here.

**Two counts in the same log say what really happened**, and they are independent:

| | |
|---|---|
| 1367 rejected frames over 137 s | **9.96 a second → a 100 ms block** |
| `worst_note_backlog 9` | **nine hops delivered at once → 104 ms** |

`sd.InputStream` was given a `blocksize` and **never a `latency`**, so sounddevice's default -- `high` -- decided, and on CoreAudio that
is not a small number. The app asked for 11.6 ms and was handed about nine of them in a burst.

- **The stamp is innocent, and that is what makes the rest of it pure damage.** A strike is stamped from the ring's own sample counter
  and is exact whenever it arrives. What the block ruins is everything the MAIN thread reads about audio time *between* two frames.
- **The gap filter kept exactly the frames with no information in them.** `AUDIO_CLOCK_GAP_SLACK_MS` is 50 ms: at a 100 ms block the
  frame where audio ARRIVED reads 100 against a 17 ms frame and is rejected, while the four frames where none did read 0 against 17 and
  are accepted. So the ratio was built from the still frames. Hence 11.58 rather than 1.00.
- **And the pull chased a sawtooth four times its own slack.** `AUDIO_CLOCK_SLACK_MS` is 25 ms, written as "twice a block" when a block
  was 11.6. Against a 100 ms block it fired on nearly every frame and put **6.25 s of cumulative correction, worst error 78 ms**, into
  the one offset every strike is stamped against -- correcting a quantisation that had nothing behind it.

**Both constants are one quantity, and it is not a number of milliseconds.** They are multiples of the delivery block now
(`AUDIO_CLOCK_SLACK_BLOCKS` 2, `AUDIO_CLOCK_GAP_SLACK_BLOCKS` 4), with **the millisecond constants kept as FLOORS** -- so the machine
they were measured on is unchanged to the millisecond, and only a device that delivers more widens them. `_audio_clock_slacks` is the
one reader.

- **The block comes from PortAudio, not from an estimator.** The negotiated latency is an upper bound on how much can arrive at once,
  floored by the callback block (nothing is delivered in less than one) and **capped at `MAX_DELIVERY_MS` (150)**: everything
  downstream scales its tolerances by this, so a device reporting a silly number must not be able to make the clock loop blind. The
  player's Mac measured about 100, so the cap is headroom over the worst thing seen rather than a fitted bound -- and it is the ONLY
  rule, because a second "silly enough to ignore entirely" bound would be two answers to one question and would hand an obviously
  broken device the tighter tolerance of the two.
- **`input_latency` defaults to "low"**, which is a no-op where the blocks are already small -- his Windows laptop reads
  `audio_clock_ratio 1.0009` -- and the fix where they are not. What it risks is dropped buffers, which every run log already counts,
  so there is a settings row (**Input buffer**) to put it back and a number to judge it by.
- **A device that refuses the latency is opened at its own and SAYS so.** A stream that does not open is a song with no input at all,
  which is far worse than one with a bigger buffer; and a log printing the REQUEST would name a buffer the device never gave it -- the
  rule `output.describe()` already follows for the mixer.
- **`input_delivery` is its own run-log line**, beside `input_device` for the reason `output_device_rate` is: which device and how it
  delivers are two questions fixed in two places, and said as one sentence neither is readable. It carries both slacks, because a
  tolerance that moves with the device cannot be looked up.

**What is NOT claimed: that this shortens the ~200 ms he compensates by hand.** The ring's time base is correct relative to capture, so
a burst delays DELIVERY and not the stamp. Whether a smaller device buffer also shortens the real input path is plausible and
unmeasured; the click wizard on both laptops is what would say, and it has never been run.

**The lesson generalises past audio.** A constant written in absolute units for a quantity that is really *a multiple of something the
machine chooses* does not merely lose accuracy when that machine changes -- it inverts. The gap filter did not become imprecise at a
100 ms block; it started answering the exact opposite of the question it was written for. Three constants in this one loop are
reasoned against "one callback block" and two of them were written as milliseconds: both said 11.6 ms out loud and neither said
which machine's. `AUDIO_CLOCK_PULL_FRACTION` is the third and survived untouched, because a fraction of the time that passed is
already relative to nothing the device chooses.

## The Verdict Read The Peak And Named The Wrong Device

Two faults in one run log, both of them in the one screen whose whole job is saying what the input did. The player's run of
2026-12-02 through his Focusrite: **88 % (952 of 1084)**, 321 notes heard as themselves, misses spread evenly at 8-19 % per thirty
seconds. And `level_verdict room  Input was hearing the room, not the guitar -- wrong device? Pick your interface with D`.

**A loud room with a real instrument in front of the microphone is not that fault, and the rule's own docstring said so** -- it had
already been corrected once, from the gate ceiling to the DISTANCE between the room and the playing. What it then borrowed is
`QUIET_MARGIN_DB`, which says how far the loudest playing must clear the GATE. Every case on record:

| distance, playing - room | run | |
|---|---|---|
| **0.1 dB** | a laptop microphone array, 24 of its 25 strikes with no pitch | the fault the rule exists for |
| **10.2 dB** | **this run, 88 % scored** | **wrongly convicted** |
| 37.8 dB | the same guitar through the Focusrite the day before | fine |
| 40.2 dB | the built-in microphone: quiet, but hearing the instrument | fine |
| 50-66 dB | the four reference takes the automatic gate was fitted against | fine |

So the window is **0.1 to 10.2 dB** and the borrowed 12 sits outside it, on the wrong side. `ROOM_SEPARATION_DB` is 5.0, the middle
of what was measured rather than a knife edge -- and the low end of that window is real because **a distorted amp's own hiss IS a
-38 dB room**: his floor measured -38.4 with the song stopped, which is the hum of the rig and not a room, and only the distance can
tell the two apart. The most expensive wrong answer this screen can give is to send a player after their interface when the
interface is right.

**And the quiet rule was asked of the wrong statistic.** The table behind `QUIET_PEAK_DB` was made by attenuating a take in steps,
so its axis is the LOUDEST hop -- and the loudest hop alone passed a run that was useless:

| | the run before | what it produced |
|---|---|---|
| `level_loudest_db` | **-35.8** (above the -40 knee) | |
| `level_median_playing_db` | **-42.8** (past the collapse) | |
| verdict | **`fine`** | 102 of 135 strikes with no pitch (**76 %**), `chord_of_1` **13 %** against 75 % |

Asked of the MEDIAN the same bound is **strictly more sensitive**, because the median can only be at or below the loudest hop -- so
this subsumes the old rule rather than replacing its reasoning, and **no new number is fitted**. The control is that it changes
exactly one verdict over every run on record: the healthy medians run -7.6 to -29.7 dB, ten decibels clear of the knee. Clipping
stays a question about the peak, because that is what clips.

- **Both rules had TWO readers and only one would have been fixed.** `level.py`'s own docstring says *"the log and the completion
  screen read the same ones; two readers of this arithmetic is how the screen and the log come to disagree"* -- and `_level_advice`,
  the live HUD, carried its own copy of both. `hears_the_room` and `too_quiet` are functions in `level` now, asked by the HUD of the
  last few seconds and by the log of the whole run. Sixteenth instance.
- **The live quiet rule falls back to the peak until there is a median**, which is the older and less sensitive reading of the same
  bound -- so the first seconds of a run are no more trigger-happy than they were.
- **The run log printed a slack it had not used.** `audio_clock_pulled_ms 26 worst error 59 ms (slack 25)` on a device whose pull
  slack is **29**, and the `input_delivery` line two rows above it said so correctly. The constant was shipped into that line the day
  the slacks became device-relative, in the same commit as the chapter warning about exactly this. Same fault as `describe()`
  claiming `BUFFER` for a mixer it had not opened: **a log may name what decided and may never name a constant that did not.**
- **The control that caught my own mistake was the control.** `test_a_healthy_run_is_untouched` first asserted `verdict == "fine"`
  over five real runs, and the -3.8 dB one reads `loud` -- correctly, and it did before this. A control for a change to one rule
  belongs on that rule, not on the whole verdict.

## A Hundred And Fifty Section Rates On One Line

The sync panel printed one figure per gap between stored points. That was right when a song's whole sync was two or three hand-set
points, and a measured map stores **149 points on Born To Be My Baby, 127 on Californication, 71 on Reckless** -- so 148 figures on the
worst of the three. At about nine characters a figure that is a line roughly 1300 characters wide, and **a line drawn wider than the
screen is centred, so BOTH ends go**: the first section and the last, which are the two a reader wants. The footer, the sync panel and
the completion overlay have each been fixed for exactly that once already.

- **Past `MAX_SECTIONS_SHOWN` (8) it gives the RANGE instead**, which is what a reader can act on at that count: a song whose sections
  run -0.5 % to +0.5 % is a band breathing, and one with a `+11.11 %` in it has a point in the wrong place -- `MAX_RATE` exactly, which
  is how Godsmack's staircase and Reckless's bar 0 were both read off a log.
- **Eight is where a line still fits and is not fitted beyond that.** Anything from a handful to a dozen would do; what matters is that
  the two ends survive, which a centred overflow does not allow at any count.
- **And only the RANGE is sorted.** The first version sorted the figures and then took the two ends of that -- which costs the small case the
  one thing it is for: the Nth figure stopped being the Nth gap, so a reader who found a `+11 %` in it could not say WHERE. The run log's own
  `mp3_sync_sections` line is chronological and is the one that has ever been read positionally (*"`+11.11 %` appears four times in that log"*
  is a diagnosis in this file), so sorting here made two readers of one answer disagree about the order. The figures are in song order and
  `min`/`max` answer the range, which is the same two numbers by a route that does not reorder anything.
- **The test asserts the ORDER and nothing about the wording**: a map whose first section runs fast and whose second runs slow has to print
  `+` before `-`, which is exactly what sorting reverses. It fails on the sorted version, which is the only thing that makes it worth having.

## Somebody's Playing Does Not Belong In A Repository

`*.runs.json` was the one belonging beside a tab that git would have taken -- the bar map and the sidecar were already ignored, and the
runs were not. It is **one character per note of somebody's playing**, and the player asked for his songs to move between machines
*"ohne History"*: a repository is the one place that is not a machine.

The committed exception next to it is the pair of generated power-chord tabs, with the reason written beside them in `.gitignore`: a
diagnostic tab the tool must reproduce byte for byte is a fixture, where fourteen bars of a real transcription are somebody's music. Both
rules are in that file rather than in anybody's memory, because the first time anything in `songs/` is staged is the moment it is too
late to remember.
