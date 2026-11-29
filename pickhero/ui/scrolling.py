"""Scrolling note display for the playing screen.

Renders 6 string lanes with notes scrolling right-to-left, synchronized
to a playback clock. Optionally captures audio and shows hit/miss feedback.
"""

from __future__ import annotations

import bisect
import functools
import math
import statistics
import threading
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path

import pygame

from pickhero.audio.midi_playback import BackingTrack, MidiPlayer
from pickhero.audio.mp3_playback import Mp3Player, pick_audio_file
from pickhero.audio import timestretch
from pickhero import config as config_module
from pickhero.config import (MAX_GATE_DB, MAX_LATENCY_OFFSET_MS,
                             MAX_MP3_RATE, MIN_GATE_DB, MIN_MP3_RATE, Config)
from pickhero.matcher import (FINE_MS, STRING_MIN_SAMPLES, MatchType,
                              NoteMatcher)
from pickhero.audio import midi_playback
from pickhero.audio import output
from pickhero.audio import syncmap
from pickhero.audio.syncmap import SyncMap
from pickhero import drill as drill_mod
from pickhero import practice_log
from pickhero import runs
from pickhero.progress import ProgressTracker
from pickhero.tabs.chords import name_chord
from pickhero.tabs.timeline import NoteEvent, Timeline
from pickhero.audio.note_utils import (
    freq_to_cents_deviation, is_standard_tuning, midi_to_name, tuning_name,
    tuning_notes,
)
from pickhero.ui.footer import wrap_on_bars as _wrap_on_bars
from pickhero.ui.keys import CTRL_MODS, ctrl_held, shift_held  # noqa: F401  (re-exported)
from pickhero.ui.colors import (
    OPEN_STRING_COLOR,
    STRING_COLORS,
    cycle_theme,
    dimmed,
    get_theme,
    lightened,
    unsure,
)
from pickhero.ui.feedback import FeedbackRenderer
from pickhero.ui import clickable
from pickhero.ui import help_search
from pickhero.ui import sheet
from pickhero.ui import strip
from pickhero.ui.stats_view import StatsOverlay

# Layout constants
LANE_TOP_MARGIN = 80
LANE_BOTTOM_MARGIN = 40
MIN_NOTE_WIDTH_PX = 20
NOTE_HEIGHT_FRACTION = 0.85
NOTE_CORNER_RADIUS = 4

# The six lanes form a fretboard band rather than filling the window: a lane
# stretched to 100 px reads as a spreadsheet row, not a string. Capped as a
# fraction of window height so it still scales with the display.
MAX_LANE_HEIGHT_FRACTION = 0.072

# Wound strings are visibly thicker than plain ones; drawing them at one
# weight loses the strongest cue for which lane is which. Index 0 = high e.
STRING_THICKNESS = (1, 2, 3, 4, 5, 6)

# The three lowest are wound and read as brass rather than steel. It is the
# cue that lets the low half of the board be told apart without reading
# anything, which is the whole point of drawing a fretboard instead of rows.
WOUND_STRINGS = 3
WOUND_TINT = (196, 158, 92)
PLAIN_TINT = (208, 212, 220)

# Bar line. Barely above the board and slightly COOLER than it, which is what
# makes it read as a line on the wood rather than as an object of its own.
# It was drawn as a lit nickel-silver wire and that was too loud: the eye went
# to it instead of to the notes, which is the opposite of what a landmark is
# for. A landmark is noticed when looked for and not otherwise.
BAR_LINE_COLOR = (52, 54, 66)

# No two bar lines closer together than this. A fast song puts bars a few
# pixels apart and the board turns into a picket fence behind the notes, so
# past this every second bar is drawn, then every fourth.
MIN_BAR_LINE_GAP_PX = 90

# How far the hit line stands proud of the board, top and bottom. Flush with
# the edge it is one more vertical among the fret wires; past it, it is the
# thing the board scrolls through.
HIT_LINE_OVERHANG_PX = 14

# Gap left between a sustain and the next note, as a fraction of note height.
# A capsule is drawn from the head's left edge to one radius before the next
# note's centre, so back-to-back notes abut instead of merging into a ribbon —
# without this, a run of eighths renders as one unbroken bar.
SUSTAIN_GAP_FRACTION = 0.18

# -- Technique marks -------------------------------------------------------
# Bends, slides and legato are drawn the way Yousician draws them: a white
# line inside the note showing what the pitch does, and a small dark disc
# above the note's leading edge naming the technique. Both stay within the
# note's own lane, which a six-lane layout requires -- a curve arcing out of
# the lane reads as a note on the neighbouring string.
TECHNIQUE_WIDTH_PX = 4
BADGE_RADIUS_HEADS = 0.3
BADGE_LIFT_HEADS = 0.75   # as a fraction of the badge radius
# Where inside the note the bend curve starts and how deep it goes, as
# fractions of the head.
BEND_BASE_FRACTION = 0.42       # below centre, so a rise has room
BEND_DEPTH_FRACTION = 0.42
BEND_INSET_FRACTION = 0.5       # keeps the curve off the rounded ends
BEND_MIN_WIDTH_HEADS = 0.9      # a bend on a staccato note still needs room
BEND_DEPTH_HEADS = 0.62
# A "full" bend in guitar notation is a whole step, i.e. two semitones. The
# drawn depth is measured against that, so 1/2 looks half as deep.
FULL_BEND_SEMITONES = 2.0
# Segments drawn between two written bend points, to smooth the pull.
BEND_CURVE_STEPS = 8
# Slides slant within their own lane: the target is on the same string, so
# there is no other axis to show direction on. Fraction of the head radius.
SLIDE_SLANT_FRACTION = 0.7
# Longest connector drawn, in head widths. A slide across two bars would
# otherwise stretch its slant out until it reads as a horizontal line.
SLIDE_SPAN_HEADS = 2.2
SLIDE_WIDTH_PX = 5
# A sliding note gives up part of its sustain so the connector has somewhere
# to be. Back to back notes otherwise leave a gap of a few pixels, and a
# connector squeezed into that is invisible however it is drawn.
SLIDE_GAP_FRACTION = 0.85
# Length of the stub drawn for a slide that has no note at the other end,
# as a multiple of head width.
SLIDE_STUB_HEADS = 0.7
# The hammer-on / pull-off arc bows up between the two fret numbers, the way
# tab notation ties them.
LEGATO_ARC_HEADS = 0.34
LEGATO_BASE_FRACTION = 0.3
LEGATO_ARC_STEPS = 12

# -- Muting ----------------------------------------------------------------
# A palm-muted note is choked short of whatever length the tab wrote for it,
# so drawing its full sustain promises a ring that will not happen. Capped at
# this many heads instead: long enough to tell a chug from a dead note, short
# enough that a muted riff reads as the stubs it sounds like.
PALM_MUTE_MAX_HEADS = 1.3
# How strongly a chord block tints the board under its notes. A tint and not
# a fill: the notes are the thing being read, and a solid slab under them
# would fight them for attention.
CHORD_BLOCK_ALPHA = 54
# Between the two grip cards.
CHORD_CARD_GAP = 10
# A palm-muted run is marked once, at its start, the way paper tab writes
# "P.M." and dashes it onward -- a disc over every note of a muted riff hides
# the music behind its own labelling. A silence longer than this starts a new
# run, so the badge comes back when the riff does.
PALM_MUTE_RUN_GAP_MS = 1200.0

# Left margin for notes that already passed the hit zone (ms)
LEFT_MARGIN_MS = 2000
# Right margin for notes not yet visible (ms)
RIGHT_MARGIN_MS = 500

# Difficulty filter: fret limit cycle values
FRET_LIMITS = [24, 12, 7, 5, 3]

# Scroll pacing. A song scrolls at ONE speed throughout, fast enough that its
# tightest passage still has room for full-size notes. Notes therefore never
# change size or width while playing — a fast song simply flies past. Varying
# the speed during a song was the obvious idea and the wrong one: easing the
# window visibly stretched and squeezed every note on screen, which is exactly
# what a player notices and what Yousician never does.
BASE_VISIBLE_WINDOW_MS = 8000.0
# Bounds on the derived window. The lower one keeps a minimum of lookahead;
# the upper one stops a sparse song from crawling.
MIN_VISIBLE_WINDOW_MS = 1500.0
# Look-ahead a player needs to read a fret number and get a finger there. Below
# this the display shrinks its notes to buy more time rather than scrolling
# faster; a dense tab otherwise arrives at several hundred pixels a second.
READABLE_WINDOW_MS = 4000.0
# The smallest fret digit worth calling readable, in pixels of type.
#
# This is the number the whole size question is really about. Measured on the
# app as it stood: a ONE-digit fret was drawn at 42 px and a TWO-digit one at
# 27 px -- 64 % of it -- because the head was 33 px wide and 49 px tall, and
# a number is wider than it is tall. "11 or 12?" in a fast solo is that 27 px.
#
# So the head's WIDTH is now sized for the widest label the song contains,
# not for a single digit. It costs look-ahead, and that is the honest trade:
# a number you cannot read is not worth the second of warning it bought.
MIN_FRET_DIGIT_PX = 34.0

# Smallest note head to shrink to, for a song whose frets are all one digit.
MIN_HEAD_PX = 26.0

# Turning a wanted digit size into the head width that produces it, given
# _fret_font's own arithmetic (width / digits / 0.55 * 0.9).
def _head_px_for_digits(digit_px: float, digits: int) -> float:
    return digit_px * 0.55 * max(1, digits) / 0.9

# The window is set from a low percentile of the note spacing rather than its
# minimum. Real tabs contain the odd near-simultaneous pair — grace notes,
# ties, sloppy transcription — and letting one of those decide the pacing
# shrinks every note in the song for the sake of two. Those few overlap
# slightly instead, which is the cheaper price by far.
SPACING_PERCENTILE = 10.0
# How far the manual speed control may go, and its step.
SCROLL_FACTOR_RANGE = (0.4, 2.5)
SCROLL_FACTOR_STEP = 0.1
# A press has to buy something a player can SEE. Measured over the guitar
# tracks of the four songs to hand, stepping the factor by 0.1 moves the
# window by 7-17 % while the trade is live -- and by 1.7 % at 0.7x -> 0.6x,
# where the head has already reached its floor and there is nothing left to
# spend. That step stored a new number, redrew nothing anybody could see, and
# was followed by a refusal at the next press, which is the "key that looks
# broken" this display has already been fixed for once. Anything from 2 to 7 %
# separates the live steps from the dead one.
SCROLL_FACTOR_MIN_GAIN = 0.05

# A DISCRETE SETTING IS NOT A SCRUB. `pygame.key.set_repeat(300, 40)` is one
# global setting for every key in the app, and 40 ms is 25 steps a second --
# which is right for an arrow key walking through a song and far too fast for
# a setting with eleven positions. Measured: the practice speed runs 50 % to
# 100 % in 5 % steps, so 700 ms of holding crosses the ENTIRE range, and the
# scroll factor's 22 positions take 1.14 s. On top of that, a frame that
# stalls drains every repeat that arrived during it in one go, so one press
# can land at the far end of the range -- which is exactly what the player
# reported: a short press showing 95 % for a moment and then 50 %.
#
# 150 ms a step walks the whole speed range in 1.5 s, which reads as a
# deliberate movement, and it is nine times a frame, so a burst drained in one
# frame applies once. The first press of a key is never delayed -- a key that
# feels dead is the fault this display has already been fixed for twice -- so
# only REPEATS are gated, and coming off the key clears the gate outright.
STEP_KEY_REPEAT_S = 0.15

# A rest is worth a key only when it is longer than the music writes rests for.
# Measured over every track of the four songs to hand: a guitar track's inner
# rests are either 4-6 s -- two bars, part of the music, and the player counts
# through them -- or 12 s and up, which is a section they do not play, with
# nothing at all in between. Bass and vocal tracks run to 44 and 100 s. So
# anything from 7 to 12 s picks out exactly the same rests on this material:
# the constant sits on a plateau rather than on a knife edge.
GAP_MIN_MS = 8000.0
# Landing ON the next note leaves no time to get the hand there. Three seconds
# is a bar and a half at 100 BPM -- long enough to read the fret and place the
# fingers, short enough not to be a second rest.
GAP_LEAD_IN_MS = 3000.0

# Hit-window presets cycled by G. Strikes scatter by more than the default
# window even on a metronomic exercise, so how strict this should be is a
# choice about how the app should feel, not a constant.
TIMING_WINDOW_PRESETS = (100.0, 150.0, 200.0, 250.0)

# How far the MIDI backing can be shifted against the notes, and its steps.
# Ten seconds is far more than a synth and a sound card need -- that is tens of
# milliseconds -- but the player asked for it, and the reason holds: the tab
# and the backing do not always start on the same beat, and a range chosen
# from what the hardware needs is a range chosen from the wrong thing.
MAX_BACKING_OFFSET_MS = 10_000.0
BACKING_OFFSET_STEP_MS = 10.0
# Ten seconds at 10 ms a press is a thousand presses, so the wide range needs
# a wide step to go with it.
BACKING_OFFSET_COARSE_MS = 1000.0

# The recording gets its own, far wider range. The MIDI backing is generated
# from the same timeline as the notes, so it only ever needs the tens of
# milliseconds a synth and a sound card add. A recording is a different piece
# of music that happens to contain the same song: it can have a count-in, an
# intro, a spoken word, or several seconds of studio silence before the first
# beat, and none of that is knowable in advance. Half a second was not enough
# to reach the first note of a real track.
# Eight minutes, because a tab is not always the whole song: a GP file holding
# only the solo has to be lined up against a recording that plays four minutes
# of music before it. Thirty seconds reached the first beat of a track and
# nothing further in.
MAX_MP3_OFFSET_MS = 480_000.0
# Three steps, because no single one serves all three jobs: 10 ms is what a
# sync is judged in, a second is what an intro is worth, and reaching four
# minutes at a second a press is four minutes of pressing.
MP3_OFFSET_STEP_MS = 10.0
MP3_OFFSET_COARSE_MS = 1000.0
MP3_OFFSET_JUMP_MS = 10_000.0

# When to stop believing the recording is following the song. A decoder that
# cannot seek into a file accepts play(start=...) without complaint and starts
# from the top anyway, so the only evidence is the gap that will not close --
# and "the backing ignores the arrow keys" is otherwise indistinguishable from
# "you were paused", which is a whole round trip to find out.
MP3_STUCK_DRIFT_MS = 250.0
# Long enough that the sync has had at least one correction attempt at it.
MP3_STUCK_FOR_MS = 3000.0

# A recording leads the picture because its clock is in the sound card and
# cannot be bent without a seek. That argument needs the clock to be RUNNING,
# and `_mp3_leads` never asked: a stream on a device that is not consuming it
# reports a position that stands still, the gap to the song grows, and past
# `SYNC_SNAP_MS` the picture is thrown back to it -- over and over, on every
# song. *"Beim nur laufen lassen ohne zu spielen springt es immer mal wieder
# zurueck und geht 2x durch manche Takte."* With `U` off it stopped, which is
# what says the dragging is this and nothing else.
#
# Both numbers are REASONED rather than fitted, and say so. There is nothing
# to fit them against: the fault has never been reproduced here, and the only
# honest claim is that a position which does not move is not a clock.
#
# A whole second, because `get_pos()` advances in the mixer's own steps --
# 46 ms at the shipped buffer -- so a single frame regularly reads the same
# millisecond twice and frame-by-frame would convict a healthy recording.
MP3_STALL_WINDOW_MS = 1000.0
# A quarter of real time. Generously below anything real: the practice speed
# is already divided out of `heard_ms`, and the loosest genuine case -- a pull
# saturated against a map that demands more than it may give -- does not slow
# `get_pos()` down at all. This is deliberately NOT `MP3_STUCK_DRIFT_MS`,
# which asks whether the recording is IN SYNC; borrowing it would convict a
# saturated pull, and the two questions are fixed in different places.
MP3_STALL_FRACTION = 0.25
# Above this much more than real time, something MOVED the recording -- a
# seek, a loop turn, a resume. That is not a reading of its clock either way,
# so the window restarts rather than answering.
MP3_STALL_SLACK_MS = 250.0

# The input level: the thresholds, the gate band, and the verdict on a run.
# Re-exported here because the tests and tools import them from this module,
# and because one definition is the whole point -- the live HUD advice and the
# completion screen must not grade the same run differently.
from pickhero.level import (  # noqa: E402
    CLIPPING_DB, LEVEL_DECAY_DB, NOISE_MARGIN_DB, PLAYING_WINDOW_DB,
    QUIET_MARGIN_DB, QUIET_PEAK_DB, ROOM_SAMPLES, ROOM_STEP, ROOM_WINDOW,
    quietest_stretch,
    SIGNAL_UNKNOWN_DB, gate_band, suggested_gate_db)

# Auto-sync confidence. Scatter does not invalidate the median — a player is
# simply not a metronome — it only means more strikes are needed before the
# median is trustworthy. Refuse outright only when the scatter is so wide that
# no systematic offset is visible in it at all.
AUTO_SYNC_MIN_SAMPLES = 8
# The spread thresholds that used to live here are gone on purpose. They were
# a second opinion on the samples the timing report already judges, and a
# second opinion is only ever a chance for the two to disagree. Both K and the
# HUD line now ask the report.


# 60 FPS is a 16.7 ms budget for everything a frame does -- and also one
# frame of the strike's journey from the capture thread to the matcher. The
# 60 Hz budget rather than what the machine really managed: a grace period
# that moved with the frame rate would make two runs of the same song
# incomparable. Defined twice for a while, with the same value and two
# comments, which is one answer with two owners.
FRAME_BUDGET_MS = 1000.0 / 60.0

# How far a gap between two pictures may sit from the usual one before it
# counts as uneven. A fifth is well past what the eye forgives on a moving
# note and well clear of the millisecond or so a timer costs to read.
FRAME_EVEN_FRACTION = 0.2

# The longest a single frame may move the song. Fifteen frames' worth: beyond
# that nothing was drawn and nothing was heard, so charging the song for it
# only teleports the picture.
MAX_FRAME_STALL_S = 0.25

#: How long the song stands still at a loop turn, in REAL seconds.
#: *"Beim Üben mit Drill brauche ich 1,5 Sekunden Pause, wenn der Loop wieder
#: auf Anfang springt."* -- and then, once it was in: *"Auch beim Loopen
#: brauche ich 1,5 Sekunden Pause."* So it belongs to the LOOP and not to the
#: drill, which is why it lives here rather than in `drill.py`: the hand has
#: to come off the last note of the passage and back to the first fret of it,
#: and that is true of any loop a passage is practised in. Real seconds,
#: because what it is for is a hand moving, and a hand does not get slower
#: because the practice speed did.
LOOP_BREATH_S = 1.5

#: Coming back from a pause, the song gives a few onsets back and stands
#: still for a moment before it starts again. *"Nach Pause beim wieder
#: Anlaufen 3 Anschlaege zurueck und 1 Sekunde einzaehlen."*
#:
#: Onsets rather than written notes: one power chord is three written notes
#: on one stroke, so three notes back would be a third of a second and three
#: strokes back is about a second of music -- which is what a player means by
#: three notes.
PAUSE_REWIND_ONSETS = 3
#: Silent, and one second of real time: the picture stands still with a
#: countdown on it, the way a loop turn already does. No clicks -- a count-in
#: worth hearing is counted in BEATS, and one second at 170 BPM is 2.8 of
#: them, which is not a bar anybody can count.
PAUSE_COUNT_IN_S = 1.0
#: The playhead lands this far BEFORE the onset it rewound to, and the reason
#: is measured rather than felt. Landing on the onset means the note is due
#: the instant the countdown ends -- and this player's own strikes run 13 to
#: 90 ms ahead of the written note, so the first one would be struck while
#: the picture was still held, where strikes are DROPPED. A quarter of a
#: second clears the hit window (150 ms by default) and gives the hand a
#: moving target to come in on.
PAUSE_REWIND_LEAD_MS = 250.0

#: The track picker's geometry. See track_menu_box.
TRACK_MENU_ROW_H = 28
TRACK_MENU_MIN_WIDTH = 300
TRACK_MENU_NOTE_H = 22

#: How many of a run's audio anchors the log spells out. A song with a held
#: arrow key takes one per seek and a hundred of them are a wall of text; the
#: last twenty are the ones near whatever the log is being read about, and the
#: count and the worst move are printed whole.
MAX_LOGGED_ANCHORS = 20

#: The most the pipeline term of the late window may grow to. Measured on a
#: real take: up to a 300 ms late window the furthest a strike ever reached
#: was exactly `timing_window` (150 ms) -- so the window decides patience and
#: nothing else. At 325 a strike credited a note 183 ms away and at 500 one
#: 322 ms away, through the chord-sibling rule. That is leniency, and it is
#: not what this term is for.
MAX_PIPELINE_GRACE_MS = 300.0

# When a recording is playing, IT is the clock and the picture is pulled to
# it. Two numbers decide how that pull feels.
#
# Past this the two describe different moments -- a seek, a loop turn, a
# recording that has just started -- and the picture jumps rather than
# creeping there over half a minute.
SYNC_SNAP_MS = 1500.0
# Otherwise the picture may be corrected by at most this fraction of the time
# that really passed, so it is never seen to jump. pygame's get_pos() moves
# in buffer-sized steps, and the slew limit is what smooths those into a
# scroll nobody can see move.
#
# 5 % for a year, on the argument that the mismatch being chased is about
# 1 % so five times that is plenty. That is true of a band drifting and
# false of a tab whose grid disagrees with the recording: on Trans-Siberian
# Orchestra's "Carol Of The Bells" the written intro runs 7.6 % fast against
# the recording for ten bars, so the picture fell behind by the difference
# for the whole of it and the error ACCUMULATED -- +1 ms at 5 s, -513 at 32,
# -1245 at 35, and back to 1 ms from 50 s on, which is where the player's
# "about a second behind, and in sync on the second run" comes from. A seek
# re-places the recording at `recording_at(song)` exactly, so it zeroes what
# had accumulated; nothing settles down.
#
# What it costs is a frame's worth of extra scroll: 15 % of 16.7 ms is 2.5 ms
# of song time, which at this app's scroll speeds is about one pixel. What it
# buys, simulated over the player's own stored maps: that song 1498 -> 114 ms
# (with the made-map bounds), Born To Be My Baby 62 -> 2, I'd Die For You
# 2 -> 1, and Godsmack -- whose map is the known-bad staircase -- unchanged
# at 3 snaps either way. A bad map is not made worse by tracking it faster.
SYNC_PULL_FRACTION = 0.15

# The INPUT device has a clock of its own too, and it is not the same one the
# song runs on. A strike is stamped from the ring buffer's sample counter
# (`written / sample_rate`); the song advances on `perf_counter`. Measured on
# the player's own Shinedown run, over a 60 s stretch with no anchor and no
# recording pull in it: the sample counter advanced 60 070 ms while the song
# clock advanced 60 436 ms -- **0.61 % apart**, about 6 ms of lag per second
# of playing.
#
# That is enough to lose a song. `_late_window_ms` + `timing_window` gave a
# 630 ms budget on that run; each block started at the designed ~430 ms and
# crossed 630 after about a minute, and from there every strike arrived to
# find its note already swept to MISS. Bars 60-67 read 718-860 ms and went
# almost entirely red; bars 68-71, right after a re-anchor reset it to 393,
# went almost entirely green. Same playing, same detector.
#
# The app cannot make a sound card keep the wall clock, so it tracks it --
# the same answer `_follow_recording` gives for the output side, and for the
# same reason. Nothing visible moves: the offset only decides where a strike
# lands, so this costs no scroll and no frame.
#
# Slack first, because the error is quantised. `elapsed_ms()` advances one
# callback block at a time (512 samples, 11.6 ms at 44.1 kHz) while the song
# clock moves smoothly, so the error carries a sawtooth of about one block.
# Chasing that would inject the quantisation back as jitter. Twice a block is
# under the smallest thing that matters here (a 200 ms hit window) and the
# real drift crosses it in four seconds.
AUDIO_CLOCK_SLACK_MS = 25.0
# And then it may be corrected by at most this fraction of the time that
# really passed. 10 % is sixteen times the 0.61 % being chased -- so an error
# that has already accumulated is gone in a few seconds -- and at 60 fps it
# is 1.7 ms a frame, well under the one callback block the measurement is
# quantised to. It is deliberately more generous than SYNC_PULL_FRACTION:
# there the pull moves the PICTURE and has to stay invisible, here it moves
# only the arithmetic that places a strike.
AUDIO_CLOCK_PULL_FRACTION = 0.10
#: A frame whose two clocks disagree by more than this about how long the
#: frame was did not measure a frame -- it measured a GAP. The sample counter
#: advances one callback block at a time (11.6 ms at 44.1 kHz and a 512 hop)
#: while the song clock moves smoothly, so a real reading is out by about one
#: block; a device drifting even 10 % is out by 1.7 ms on a 17 ms frame.
#: Anything past this spans something the loop never saw, and counting it is
#: how `audio_clock_ratio` came to report a 7.6 %/s drifting device on a run
#: whose own control says the clocks agreed throughout.
AUDIO_CLOCK_GAP_SLACK_MS = 50.0

# How much of a correction's own value a neighbouring correction is allowed
# to demand -- `SyncMap`'s own rate clamp, in the one place a keypress can
# run into it. Not a constant of its own: the bound IS the clamp, so this is
# the clamp read rather than a number fitted beside it.
CORRECTION_BEND = syncmap.MAX_RATE - 1.0

# How many per-section rates the panel lists before it gives the range
# instead. A measured map has 40 to 150 points; eight figures fit a line and
# a hundred and fifty do not, and a line drawn wider than the screen is
# centred, so both ends go.
MAX_SECTIONS_SHOWN = 8


def _sync_fits(report) -> bool:
    """Whether a measurement produced a map worth storing.

    The same test `_take_auto_sync` applies before it writes anything, said
    once so the fallback cannot disagree with the storing about what
    counts as having worked.
    """
    return bool(report.get("readable")) and len(report.get("points") or []) >= 2


def _replaces_correction(stored, here) -> bool:
    """Whether a new correction takes the place of a stored one.

    Only where keeping both would stop the NEW one being honoured. Between
    two corrections `SyncMap` bends the curve by at most `syncmap.MAX_RATE`,
    so a pair demanding more than `CORRECTION_BEND` of the gap is not two
    readings -- it is one the map cannot express, and the player's newest is
    the one to keep. Anything inside that bound is two residuals the map
    carries happily, so both stay.

    Derived rather than fitted: it is the clamp the evaluation already
    applies, asked before the fact instead of after.

    **It was a 30-second span for a day, and that cost the player an
    evening.** The span came in from the days when two hand points WERE the
    whole correction and the rate between them was the whole answer -- there
    a pair five seconds apart implied any speed at all. On a layer sitting
    over a map that already carries the rate it has no argument left, and
    measured it is brutal: five corrections at 10, 20, 30, 40 and 50 s
    collapse to **one**, the last pressed. That is *"da waren jetzt aber
    viele Korrekturen in der ersten Minute noetig"* -- each press deleting
    the one before it, with `mp3_corrections 1` in the log to show for a
    minute of work.
    """
    gap = abs(stored[0] - here[0])
    return abs(stored[1] - here[1]) >= CORRECTION_BEND * gap


# How many rows of music the page view shows at once, and how wide its
# playhead is drawn. Two rows because that is what a reader uses -- the one
# under the hand and the one arriving -- and everything past it was spending
# the room the HUD needed. Measured on a real engraving a row is 0.107 of
# the page against a staff band of 0.039, so a row is mostly the air above
# it and the count has to be in rows rather than in staves.
TAB_SYSTEMS_SHOWN = 2
TAB_PLAYHEAD_PX = 5

# ── The lead-in ─────────────────────────────────────────────────────────────
# How long before a row change the SECOND playhead starts running in from the
# left edge, so it lands on the new row's first note exactly when the music
# does.
#
# *"Bei langen Tönen schaue ich bereits nach links, verpasse dann aber oft um
# 150 ms den ersten Ton."* -- which is the whole fault: the eye has already
# moved and there is nothing there to read yet, so the entry is guessed. The
# left margin is the runway.
#
# A second, at 130 BPM a little over two beats: long enough to catch the eye
# and count into, short enough that it is not already crossing the screen
# while the hand still has work to do on the row above.
LEAD_IN_MS = 1000.0
# Quieter than the real one, in both weight and colour. It is not where the
# music IS; it is where the music is about to be, and a mark that shouts the
# same as the playhead would make two things to watch out of one.
LEAD_IN_DIM = 0.55
# ...and it BRIGHTENS as it comes, from nearly nothing to that.
#
# Measured, because the first version only moved: the runway is the left
# margin and nothing more -- 56 px at 1600 wide -- so a second of travel is
# a millimetre a frame. That is motion the eye can miss, which is the exact
# failure this exists to fix. Growing brightness over the same second is the
# half of the signal that does not depend on how wide the margin happens to
# be.
LEAD_IN_DIM_START = 0.18
# How long the page takes to slide up by a row, and the distance past which
# a move is not a page turn at all. Seeking across a song must not crawl.
TAB_GLIDE_S = 0.25
TAB_GLIDE_SNAP_PX = 1200.0
# Air between the last line of the HUD and the top of the music. The margin
# itself is measured -- see _hud_top_used. Fourteen px of it went back into
# the music: *"Mach die vertikalen Abstaende enger, damit alles groesser
# wird."* The HUD above it has a ground of its own nowhere, so the gap is
# the only thing keeping the two apart and twelve is enough to do it.
TAB_TOP_GAP = 12

# The three ways this screen can draw one song. Not three screens: the clock,
# the keys, the matcher and the offsets are the same in all of them, and this
# project has already paid for four readers of one plan.
VIEWS = ("standard", "hybrid", "tab")
# What the footer calls each one. Short, because it sits in a line of twelve
# entries and the long form is in the settings screen and the help.
VIEW_SHORT = {"standard": "Standard", "hybrid": "Hybrid", "tab": "Tab page"}
# What each sync source is called on screen. The words say what will HAPPEN
# when Ctrl+S is pressed, not what the setting is named in the file.
SYNC_SOURCE_WORDS = {
    "auto": "Songsterr's bar map, then listen if it does not fit",
    "listen": "listen only",
    "songsterr": "Songsterr's bar map only",
    "downbeats": "track the recording's own bar lines (slow, once per song)",
    "hand": "by hand only — Ctrl+S does nothing",
}
# How many tunings the one-line strip offers, and how far either side of the
# one being played. See tuning_segments for why it is one down and three up.
TUNINGS_SHOWN = 5
TUNINGS_BELOW = 1
TUNINGS_ABOVE = 3
VIEW_NAMES = {
    "standard": "Standard — the board scrolls",
    "hybrid": "Hybrid — the sheet holds still",
    "tab": "Tab page — engraved",
}
# Room either side of the sheet, so the first and last note of a row are not
# against the window edge.
# The sheet's left and right margin. A FRACTION of the width, not a fixed
# 24 px: *"damit meine Augen nicht ganz bis an den Rand fahren müssen"*. Three
# and a half percent is about 1.2 cm on a 1920-wide screen and a shade over
# 1 cm on a laptop -- inside the 1 to 2 cm asked for, and it scales with the
# screen instead of being right on one of them. The music narrows by exactly
# that much, which is the trade he offered.
SHEET_SIDE_PAD_FRACTION = 0.035
SHEET_SIDE_PAD = 24

# ── The nut ─────────────────────────────────────────────────────────────────
# The open-string names, drawn on the playhead, one per string. Called the
# NUT because that is the part of a guitar where the open strings are named
# and this is the same fact in the same order -- it just rides with the
# playhead instead of sitting at the top of the neck.
#
# It answers one question and it is the question a player asks constantly:
# *"damit man besser weiß, ob man auf Saite D oder G ist"*. The value never
# changes during a song, which is why it can sit still and be read at a
# glance rather than being another thing that moves.
#
# See-through on purpose. The notes underneath are the ones being PLAYED, and
# a label that hides them would take away more than it gives.
NUT_ALPHA = 165
NUT_RING_ALPHA = 220
# Of the lane height. Big enough for a letter and a sharp sign, small enough
# that two circles never touch.
NUT_RADIUS_FRACTION = 0.40
# A move longer than this many rows is a seek, not a page turn, and arrives
# rather than sliding. In ROWS because a row is whatever the head size makes
# it -- see _slide_sheet.
SHEET_SNAP_ROWS = 3.0
# How dark a string's core is against its highlight, on the sheet.
SHEET_STRING_CORE = 0.62
# The grip cards. They sit in the corner the music now reaches into, and
# what they cost there is MEASURED: on a 1920x1080 hybrid view the band they
# take is 112 px of the 905 the music has, which with the chord names' own
# taller strip made the head 21 % smaller and put half again as many notes
# on screen the moment Shift+C was pressed -- *"gleich viele Noten Platz
# finden und nicht mehr, weil alles kleiner wird"*. A tenth off was the
# first answer and 15 % is the player's.
CHORD_CARD_SCALE = 0.765
# Clear space a chord name needs after it on the sheet before the next one
# may be drawn. Below this the two read as one word.
SHEET_NAME_GAP = 10
# How much silence at the END of a tab is worth explaining. Below a few
# seconds it is the last chord ringing out; above it the export was padded
# to the end of the sheet and the clock stops matching the recording.
SILENT_TAIL_MS = 5000.0

# How a note's verdict is shown on an engraved page. PENDING is absent on
# purpose: a dot under every note not yet reached would bury the music under
# its own labelling, the same reason a palm mute is badged once per run.
_TAB_VERDICT_COLOURS = {
    MatchType.HIT: "feedback_hit",
    MatchType.CLOSE: "feedback_close",
    MatchType.MISS: "feedback_miss",
}

# The same three verdicts, as the one character a stored run keeps per note.
# Two maps of one thing, which this project normally refuses -- but they are
# maps to different alphabets and neither can be derived from the other; a
# colour cannot be written to disk and a letter cannot be blitted.
_RUN_VERDICT = {
    MatchType.HIT: "hit",
    MatchType.CLOSE: "close",
    MatchType.MISS: "miss",
}

# How long seeks have to stop arriving before the recording follows them.
# A held arrow key repeats every 40 ms and every repeat used to be a
# play(start=), which decodes the file up to that point -- 25 of them a
# second on the frame's own thread. The FIRST seek of a burst is still
# immediate, so a single press and a loop turn are as sharp as they were;
# only a run of them is collapsed into one.
MP3_SEEK_SETTLE_S = 0.15

# What Ctrl + arrow moves. Half a minute is a section of a song -- a verse, a
# chorus -- which is the unit somebody skipping through one actually thinks in.
SEEK_SECTION_MS = 30_000.0
# Pressing back from just after a bar line must reach the PREVIOUS bar, not
# stand still on the one just crossed.
BAR_SNAP_MARGIN_MS = 30.0


class _CachedFont:
    """A font that keeps the text surfaces it has already drawn.

    Measured on the playing screen: one frame rasterises **62 text surfaces**
    and that was **79 % of the whole frame** -- against 8 % for drawing the
    notes. The footer alone was 66 %, and the footer is the list of keyboard
    shortcuts, which never changes at all. Almost none of the rest changes
    either: the song title, the tempo, the tuning, the hit window. Only the
    clock does, once a second.

    So the surface is kept and blitted again. Wrapping the font rather than
    every call site means the ~180 `font.render(...)` calls in this file are
    untouched, and anything added later gets the cache without knowing.

    The cache is cleared wholesale when it grows past `MAX_ENTRIES` rather
    than evicted one at a time: the only text that really varies is the clock,
    a re-render costs a fraction of a millisecond, and an LRU here would be
    bookkeeping to save nothing.
    """

    MAX_ENTRIES = 256

    __slots__ = ("_font", "_cache")

    def __init__(self, font: pygame.font.Font) -> None:
        self._font = font
        self._cache: dict = {}

    def render(self, text, antialias=True, color=(255, 255, 255),
               background=None):
        if background is not None:
            # Rare, and a second key dimension for nothing.
            return self._font.render(text, antialias, color, background)
        key = (text, bool(antialias), tuple(color))
        surface = self._cache.get(key)
        if surface is None:
            if len(self._cache) >= self.MAX_ENTRIES:
                self._cache.clear()
            surface = self._font.render(text, antialias, color)
            self._cache[key] = surface
        return surface

    def __getattr__(self, name):
        # size(), get_height(), get_linesize() and the rest, unchanged.
        return getattr(self._font, name)


@functools.lru_cache(maxsize=96)
def _get_font(name: str, size: int, bold: bool = False) -> "_CachedFont":
    """Try to load a system font with fallbacks.

    Cached because SysFont is a font-file lookup every call, and the playing
    screen asks for the same handful of fonts on every frame -- and because
    the cache of drawn text lives on the object it returns, so handing back a
    fresh one each time would throw that away.
    """
    for family in (name, "Courier New", "monospace"):
        font = pygame.font.SysFont(family, size, bold=bold)
        if font:
            return _CachedFont(font)
    return _CachedFont(pygame.font.Font(None, size))


# Note heads, drawn once and blitted after that. A frame of a real song makes
# 48 rounded-rect calls -- 24 notes, fill and border -- and measured on the
# player's own song 46 of the 48 are the SAME size, because one head size is
# chosen for the whole song. Rounding is what costs: 24 heads drawn as rounded
# rects is 0.519 ms and the same 24 blitted is 0.056 ms.
#
# Cleared wholesale at the cap, the way the font cache is: the only thing that
# really varies is a colour mid-animation, redrawing one head is a fraction of
# a millisecond, and an LRU here would be bookkeeping to save nothing.
_HEAD_CACHE: dict = {}
_HEAD_CACHE_MAX = 256


_BLOCK_CACHE: dict = {}
_BLOCK_CACHE_MAX = 64


def _chord_block_surface(width: int, height: int, colour) -> pygame.Surface:
    """One chord block, tinted and outlined, ready to blit.

    Cached for the same reason the note heads are: an SRCALPHA surface per
    block per frame cost 2.0 ms of a 16.7 ms budget on a real song, which is
    an eighth of the frame spent allocating pictures that repeat. A song
    chooses one head size, so the blocks come in very few sizes too.
    """
    key = (width, height, tuple(colour))
    got = _BLOCK_CACHE.get(key)
    if got is not None:
        return got
    if len(_BLOCK_CACHE) >= _BLOCK_CACHE_MAX:
        _BLOCK_CACHE.clear()
    block = pygame.Surface((width, height), pygame.SRCALPHA)
    pygame.draw.rect(block, (*colour, CHORD_BLOCK_ALPHA),
                     block.get_rect(), border_radius=8)
    pygame.draw.rect(block, colour, block.get_rect(), 2, border_radius=8)
    _BLOCK_CACHE[key] = block
    return block


def _segments_width(font, segments) -> int:
    """How wide a row of (text, colour) segments comes out."""
    return sum(font.size(text)[0] for text, _ in segments)


def _wrap_segments(font, segments, width: int, sep: str = "  |  "):
    """Break (text, colour) segments into rows that fit, at the separators.

    The separator belongs to no entry, so it is emitted as its own segment in
    the ordinary text colour -- a bar drawn in the colour of the entry beside
    it reads as part of that entry.
    """
    rows, row, used = [], [], 0
    bar = (sep, "hud_text")
    for segment in segments:
        piece = ([bar, segment] if row else [segment])
        wanted = _segments_width(font, piece)
        if row and used + wanted > width:
            rows.append(row)
            row, used, piece = [], 0, [segment]
            wanted = _segments_width(font, piece)
        row += piece
        used += wanted
    if row:
        rows.append(row)
    return rows or [[]]


def _glide_step(target: float, value: float, frm: float, to: float,
                at: float, now: float,
                snap_px: float) -> tuple[float, float, float, float]:
    """One frame of a slide towards `target`. Returns (value, from, to, at).

    Pure arithmetic so both views that slide can share it and neither can
    drift from the other -- and so it can be tested by winding `now` rather
    than by waiting a quarter of a second per assertion.
    """
    if target != to:
        far = abs(target - to) > snap_px
        frm = target if far else value
        to = target
        at = now
    share = (now - at) / TAB_GLIDE_S
    if share >= 1.0:
        return to, frm, to, at
    eased = share * share * (3.0 - 2.0 * share)
    return frm + (to - frm) * eased, frm, to, at


def _head_surface(width: int, height: int, colour, border) -> pygame.Surface:
    """One note head, ready to blit. Same shape for every note.

    Transparent outside the rounded corners, so the board and the fret wires
    show through them exactly as they did when this was drawn in place.
    """
    key = (width, height, tuple(colour), tuple(border))
    got = _HEAD_CACHE.get(key)
    if got is not None:
        return got
    if len(_HEAD_CACHE) >= _HEAD_CACHE_MAX:
        _HEAD_CACHE.clear()
    head = pygame.Surface((width, height), pygame.SRCALPHA)
    try:
        head = head.convert_alpha()
    except pygame.error:
        pass                            # no display yet; the surface still works
    rect = pygame.Rect(0, 0, width, height)
    corner = height // 2
    pygame.draw.rect(head, colour, rect, border_radius=corner)
    pygame.draw.rect(head, border, rect, width=2, border_radius=corner)
    _HEAD_CACHE[key] = head
    return head


#: One translucent disc, kept because all six are identical and building six
#: SRCALPHA surfaces a frame is sixty a second for a picture that never
#: changes. Keyed on the two things that can change it.
_NUT_DISC_CACHE: dict[tuple, "pygame.Surface"] = {}


def _nut_disc(radius: int, fill, ring) -> "pygame.Surface":
    """The see-through disc a nut letter sits on."""
    key = (radius, tuple(fill), tuple(ring))
    got = _NUT_DISC_CACHE.get(key)
    if got is not None:
        return got
    if len(_NUT_DISC_CACHE) > 16:
        _NUT_DISC_CACHE.clear()
    size = 2 * radius + 2
    disc = pygame.Surface((size, size), pygame.SRCALPHA)
    try:
        disc = disc.convert_alpha()
    except pygame.error:
        pass                          # no display yet; the surface still works
    centre = (radius + 1, radius + 1)
    pygame.draw.circle(disc, (*fill, NUT_ALPHA), centre, radius)
    pygame.draw.circle(disc, (*ring, NUT_RING_ALPHA), centre, radius, 2)
    _NUT_DISC_CACHE[key] = disc
    return disc


def lead_in_x(playback_ms: float, arrive_ms: float, target_x: float,
              lead_ms: float = LEAD_IN_MS,
              from_x: float = 0.0) -> float | None:
    """Where the lead-in bar is, or None when there is not one to draw.

    It travels from the screen's edge to the new row's first note and gets
    there at `arrive_ms` -- the moment the music does. Everything about the
    feature is in that sentence: the player looking at an empty left margin
    sees the entry coming instead of guessing it.

    None rather than a position outside the window, so the caller has one
    thing to check and cannot draw a bar that has already arrived.
    """
    if lead_ms <= 0:
        return None
    start = arrive_ms - lead_ms
    if not (start <= playback_ms < arrive_ms):
        return None
    share = (playback_ms - start) / lead_ms
    return from_x + (target_x - from_x) * share


def nut_letters(tuning: dict[int, int] | None) -> list[str]:
    """Open-string names from the TOP row down, as the screen stacks them.

    `tuning_notes` reads low to high because that is the order a player
    tunes in. The lanes are drawn the other way up -- lane 0 is the high e --
    so the one place these two orders meet is here, once, rather than in
    every caller with a `5 - i` in it.
    """
    return list(reversed(tuning_notes(tuning))) if tuning else []


def clear_font_cache() -> None:
    """Drop every cached font and every surface drawn with one.

    Both belong to ONE pygame session. A Font kept across `pygame.quit()` is a
    dangling pointer and rendering with it segfaults -- verified, not assumed,
    and it is why this function exists rather than being left to chance. The
    app calls it when it starts a session; the test suite calls it between
    tests, several of which run an init/quit cycle of their own.

    The note heads go with them: a Surface outlives `pygame.quit()` no better
    than a Font does, and they are drawn with the theme's colours, which a
    theme change moves.
    """
    _get_font.cache_clear()
    _HEAD_CACHE.clear()
    _BLOCK_CACHE.clear()


def format_time(ms: float) -> str:
    """Format milliseconds as M:SS."""
    total_seconds = max(0, int(ms / 1000))
    minutes = total_seconds // 60
    seconds = total_seconds % 60
    return f"{minutes}:{seconds:02d}"


def _engraver_state() -> str:
    """Whether verovio is present AND able to engrave, in one line.

    Asked on a THREAD, because that is where the app engraves and verovio's
    resource path is thread-local: a check run on the main thread reports
    `ready` for a build whose pages all come back blank.
    """
    answer: list[str] = []
    thread = threading.Thread(target=lambda: answer.append(_engraver_check()),
                              daemon=True)
    thread.start()
    thread.join(60)
    return answer[0] if answer else "present but it never answered"


def _ink_pixels(surface: pygame.Surface) -> int:
    """How many pixels on this page are actually dark.

    A page that "loaded" is not a page that was drawn -- SDL's SVG loader
    managed 20 pixels of 1.2 million, and every check this project had
    passed on it.
    """
    import numpy as np
    from pygame import surfarray
    return int((surfarray.array3d(surface).mean(axis=2) < 100).sum())


def _engraver_check() -> str:
    """The check itself. Never call this on the main thread -- see above."""
    from pickhero.ui.tab_view import rasterise
    try:
        import verovio
    except Exception as exc:
        return f"absent ({type(exc).__name__})"
    try:
        verovio.setDefaultResourcePath(
            str(Path(verovio.__file__).parent / "data"))
        toolkit = verovio.toolkit()
        ok = toolkit.loadData(
            '<?xml version="1.0"?><score-partwise version="3.1">'
            '<part-list><score-part id="P1"><part-name>G</part-name>'
            '</score-part></part-list><part id="P1"><measure number="1">'
            "<attributes><divisions>1</divisions><time><beats>4</beats>"
            "<beat-type>4</beat-type></time></attributes>"
            "<note><rest/><duration>4</duration><type>whole</type></note>"
            "</measure></part></score-partwise>")
    except Exception as exc:
        return f"present but broken ({type(exc).__name__})"
    if not ok:
        return "present but its data files are missing"
    # The rasteriser is the other half and it is a separate package: the page
    # is engraved by verovio and drawn by resvg, and either can be absent.
    # Counted through the app's own path -- resvg to PNG, pygame to a
    # surface -- so this answers the question the tab view actually asks.
    try:
        surface = rasterise(toolkit.renderToSVG(1), 200)
        ink = _ink_pixels(surface)
    except Exception as exc:
        return f"no rasteriser ({type(exc).__name__})"
    return "ready" if ink else "the rasteriser drew nothing"


def _clock_text(ms: float) -> str:
    """A song position as a player reads it off a transport."""
    total = max(0, int(ms // 1000))
    return f"{total // 60}:{total % 60:02d}"


def _gap_text(ms: float) -> str:
    """How far outside the measured span, in the unit it is read in.

    Seconds up to a minute, then minutes and seconds -- the same rule as
    `_offset_text`, and for the same reason: "94 s" is not something
    anybody checks against a transport.
    """
    size = max(0.0, ms)
    if size < 60_000:
        return f"{size / 1000:.0f} s"
    total = int(size // 1000)
    return f"{total // 60}:{total % 60:02d} min"


def _offset_text(ms: float) -> str:
    """A backing offset in the unit it is actually judged in.

    Milliseconds while it is a sync, seconds while it is an intro, and minutes
    and seconds once the tab is only the solo of a longer recording -- where
    "-192.00 s" is a number nobody can check against a player's time display.
    """
    sign = "-" if ms < 0 else "+"
    size = abs(ms)
    if size < 1000:
        return f"{sign}{int(size)} ms"
    if size < 60_000:
        return f"{sign}{size / 1000:.2f} s"
    return f"{sign}{int(size // 60_000)}:{size % 60_000 / 1000:04.1f} min"


def _countdown_text(seconds: float) -> str:
    """How long a measurement has left, in the unit it is read in.

    Seconds under a minute, because "0:43" for a wait of that size is more
    digits than information. Minutes and seconds above it, because "75 s" is
    a number a player has to convert before it means anything -- and the
    downbeat tracker's whole run is 40 to 75 seconds, which straddles that.
    """
    seconds = max(0.0, float(seconds))
    if seconds < 60.0:
        return f"{seconds:.0f} s"
    return f"{int(seconds // 60)}:{int(seconds % 60):02d}"


#: The chord ladder Shift+C walks. Nothing, the blocks that say which notes
#: are one grip, and the grip cards on top of them.
CHORD_OFF, CHORD_BLOCKS, CHORD_CARDS = 0, 1, 2
CHORD_LEVEL_NAMES = {CHORD_OFF: "off",
                     CHORD_BLOCKS: "blocks only",
                     CHORD_CARDS: "grips and blocks"}


def chord_level(value) -> int:
    """What a stored chord-view setting means, whether bool or int.

    It was a bool for as long as the blocks could not be switched off, and
    `True` then meant "the cards as well". So `True` is the top of the ladder
    and `False` is the MIDDLE rung rather than the bottom -- the state it
    really named. Reading it as 1 and 0 would quietly take the blocks away
    from everyone who had the cards off, which is nearly everyone.
    """
    if isinstance(value, bool):
        return CHORD_CARDS if value else CHORD_BLOCKS
    try:
        return max(CHORD_OFF, min(CHORD_CARDS, int(value)))
    except (TypeError, ValueError):
        return CHORD_BLOCKS


#: Speed sections named on the completion screen before the rest are
#: counted rather than listed. Two is the ordinary case; a run with a dozen
#: is somebody walking the key, and a dozen lines would push the block off
#: the screen -- which is the fault that overlay has been fixed for once.
MAX_SPEED_LINES = 4


@dataclass
class _Layout:
    """Computed layout dimensions for current surface size."""

    screen_w: int
    screen_h: int
    lane_height: float
    note_h: float
    hit_zone_x: float
    usable_width: float
    pixels_per_ms: float
    visible_window_ms: float
    # Top of the fretboard band. Not the same as LANE_TOP_MARGIN: the band is
    # compact and centred in the area between the margins.
    lane_top: float = float(LANE_TOP_MARGIN)


def _technique_flags(note) -> str:
    """What the tab asks for at this note, in one field.

    One letter each, so a whole song's techniques fit in a column: b bend,
    s slide, h hammer-on or pull-off, d dead note, p palm mute, l let ring.
    A dash where the tab asks for nothing, because an empty cell in a
    tab-separated table is a column that has gone missing.
    """
    flags = ""
    if note.bend:
        flags += "b"
    if note.slide_to_next or note.slide_in or note.slide_out:
        flags += "s"
    if note.hammer_to_next:
        flags += "h"
    if note.dead:
        flags += "d"
    if note.palm_mute:
        flags += "p"
    if getattr(note, "let_ring", False):
        flags += "l"
    return flags or "-"


def track_menu_box(row_widths: list, rows: int) -> tuple[int, int]:
    """How big the track picker is, from the rows alone.

    **Deliberately blind to the merge line.** Pressing M adds a sentence
    under the list, and a panel sized from what it DRAWS would then grow
    under the cursor -- the feedback loop `test_a_second_frame_lays_nothing_out`
    caught when bars-per-row went into the footer, one screen along. The room
    for that line is always there, so the list never moves.
    """
    width = max(list(row_widths) + [TRACK_MENU_MIN_WIDTH]) + 56
    return width, TRACK_MENU_ROW_H * rows + 52 + TRACK_MENU_NOTE_H


HELP_COLUMNS = 3
HELP_TOP_PX = 56
HELP_BOTTOM_PAD_PX = 30
HELP_HEADING_PX = 24
HELP_BLOCK_GAP_PX = 8
HELP_STEP_PX = {"body": 20, "small": 17}


def help_block_height(items: int, size: str) -> int:
    """How tall one help block is: heading, its lines, and the gap after it."""
    return HELP_HEADING_PX + HELP_STEP_PX[size] * items + HELP_BLOCK_GAP_PX


def help_page_layout(heights: list[int], top: int, bottom: int,
                     columns: int = HELP_COLUMNS) -> list[list[tuple[int, int, int]]]:
    """Which help block goes on which page, in which column, at what y.

    Three columns held everything the day they were fitted, and then the
    page grew: at the default 1280x720 window three whole sections --
    "What you see", "Sound and scoring" and the entire sync block -- were
    drawn from y=581 to y=1425 against a bottom edge of 690. They were
    rendered, off the screen, with nothing on the page to say so, which is
    exactly the fault this project keeps writing up: a feature that cannot
    be seen is indistinguishable from one that is not there. It cost the
    player a round trip asking which key resets the audio, on a page that
    documents it.

    So a full third column starts a PAGE rather than running off the edge.
    Returns one list per page of (block index, column index, y).

    Whole blocks move, never halves of one -- a heading stranded at the
    foot of a column with its list carrying on elsewhere reads as two
    unrelated things. A block taller than a whole column is drawn anyway,
    at the top of one: shortening it is a decision for whoever wrote it,
    the same answer the footer gives a single entry wider than the screen.
    """
    pages: list[list[tuple[int, int, int]]] = []
    page: list[tuple[int, int, int]] = []
    col, y = 0, top
    for index, need in enumerate(heights):
        if y + need > bottom and y > top:
            col += 1
            if col >= columns:
                pages.append(page)
                page = []
                col = 0
            y = top
        page.append((index, col, y))
        y += need
    if page:
        pages.append(page)
    return pages


class PlayingScreen:
    """Scrolling tab display with playback clock and optional audio matching."""

    def __init__(self, timeline: Timeline, visible_beats: int = 4,
                 hit_zone_fraction: float = 0.20, config: Config | None = None,
                 backing_track: BackingTrack | None = None,
                 guide_track: BackingTrack | None = None,
                 progress_tracker: ProgressTracker | None = None,
                 song_key: str = "", song_path: str = "",
                 transpose: int = 0):
        self._timeline = timeline
        #: The song as it was WRITTEN. The same object unless this is the
        #: easier reading (Q), where `_timeline` holds a subset of these
        #: notes and this holds all of them. Every run of this song is
        #: recorded against THIS list, whichever reading was played: a
        #: verdict string is one character per note, and two readings
        #: counted separately would be two histories of one song.
        self._written_timeline = timeline
        self._visible_beats = visible_beats
        self._hit_zone_fraction = hit_zone_fraction
        self._config = config or Config()

        # Practice speed belongs to the song, not to the app. A song never
        # slowed down opens at full speed, whatever the last one needed.
        # The parameter, not self._song_key: that is not assigned until fifty
        # lines further down, and reading it here quietly gave every song the
        # speed of no song at all.
        getter = getattr(self._config, "tempo_factor_for", None)
        self._tempo_factor = (getter(song_key) if getter
                              else max(0.5, min(1.0, self._config.tempo_factor)))
        # And where in the SONG each speed was in force. A run played at two
        # speeds is two runs as far as reading it goes -- *"ich habe in der
        # Mitte das Tempo von 90 % auf 100 % geaendert"* -- and one
        # percentage over both is the average of a passage that worked and
        # one that did not. `(start_ms, factor)`, in song order.
        self._tempo_spans: list[tuple[float, float]] = [(0.0,
                                                         self._tempo_factor)]

        # Where the audio clock and the song clock were last agreed to be the
        # same moment. A strike is stamped in recorded time, which runs at
        # real speed; the song runs at a fraction of it. Multiplying one by
        # the other is only correct from a common origin, so changing the
        # practice speed has to move that origin -- otherwise every strike
        # after the change is mis-stamped by (elapsed x change), which grows
        # for the rest of the song and cannot be corrected by K.
        self._audio_anchor_ms: float = 0.0       # audio clock at the anchor
        self._audio_anchor_song_ms: float = 0.0  # song clock at the anchor
        # What the two clocks did between frames, and what tracking them
        # cost. Never reset by a seek or a loop: the question is what the
        # DEVICE did over the whole sitting.
        self._audio_clock_song_ms: float = 0.0
        self._audio_clock_heard_ms: float = 0.0
        self._audio_clock_pulled_ms: float = 0.0
        self._audio_clock_worst_ms: float = 0.0
        self._audio_clock_last_heard: float | None = None
        #: Frames thrown out by AUDIO_CLOCK_GAP_SLACK_MS. A ratio built from
        #: nothing is not a reading, so the log prints this beside it.
        self._audio_clock_gaps: int = 0
        # An anchor asked for, not yet taken. It is taken on the next frame,
        # where the two clocks really do describe the same instant -- see
        # _apply_audio_anchor.
        self._reanchor_due: bool = False
        # What every anchor this run did: (song_ms, new offset, how far it
        # moved). A value that is re-rolled at every seek cannot be debugged
        # from the one printed at the end.
        self._anchor_moves: list[tuple[float, float, float]] = []

        self._playback_ms: float = 0.0
        self._playing = False
        self._last_tick: float | None = None

        tempo = max(1, self._timeline.metadata.tempo)
        self._ms_per_beat = 60_000 / tempo
        self._visible_window_ms = BASE_VISIBLE_WINDOW_MS
        self._last_layout: _Layout | None = None
        self._scroll_speed_signature: tuple | None = None
        # One head size for the whole song, set with the scroll speed
        self._head_px: float | None = None
        self._head_h_px: float | None = None
        self._fret_digits: int = 2
        # Where the "PM" badges go. Computed from the whole song, not from the
        # notes currently on screen: a run crossing the edge of the view would
        # otherwise be re-labelled every time its first note scrolled off.
        self._palm_mute_starts = self._palm_mute_run_starts(self._timeline.notes)

        # Count-in state
        count_in_beats = max(0, self._config.count_in_beats)
        self._count_in_ms = count_in_beats * self._ms_per_beat
        self._last_count_in_beat: int = -1

        # Audio matching
        self._audio_capture = None  # AudioCapture, created on demand
        #: The passage being walked up the drill's ladder, or None.
        self._drill: drill_mod.Drill | None = None
        #: Real seconds left of the drill's breath at the top of a passage.
        #: Zero when nothing is being held.
        self._breath_s: float = 0.0
        #: Did a seek choose the current position, with nothing played
        #: since? Then a pause does not rewind off it -- see
        #: `_rewind_for_pause`. Set by `seek` AND by the rewind's own
        #: landing (which is the app choosing a spot in the same sense),
        #: spent by a strike.
        self._position_chosen: bool = False
        #: How many times the pause rewind fired, for the run log.
        self._pause_rewinds: int = 0
        self._matcher: NoteMatcher | None = None
        self._feedback = FeedbackRenderer()
        self._audio_enabled = True
        self._noise_gate_db: float = self._config.audio.noise_gate_db

        # Loop state
        # A ring of recent frame times, for the run log. Bounded: a long
        # session must not turn a diagnostic into a memory leak.
        # (when, name) for every chord change. Built once per song.
        self._chord_names: list[tuple[float, str]] = []
        self._frame_ms: list[float] = []
        # The gaps BETWEEN pictures, which is a different question from how
        # long one took to draw. See `record_frame_shown`.
        self._frame_intervals: list[float] = []
        self._frame_shown_at: float | None = None
        # A seek collapsed because more were still arriving, and when the
        # last one did. See _seek_mp3.
        # The file chooser blocks for seconds, so it is opened one frame
        # AFTER the key, once the note saying so has been drawn.
        self._mp3_dialog_due = False
        #: Measure this song's sync once the first frame is up. Set when the
        #: song opens with a recording and no sync points of its own.
        self._sync_on_open = False
        #: Settings changed and the sidecar has not caught up. Written on the
        #: next frame rather than inside the handler, so a measurement
        #: finishing does not stall a frame on file IO.
        self._sidecar_due = False
        self._mp3_dialog_armed = False
        self._mp3_pending_seek_ms: float | None = None
        self._mp3_last_seek_at = float("-inf")
        self._loop_start_ms: float | None = None
        self._loop_end_ms: float | None = None
        self._loop_enabled: bool = False

        # Progress tracking
        self._progress_tracker = progress_tracker
        # The practice diary: real seconds with the song running, and every
        # strike the microphone heard. Both survive a seek, a loop and a
        # tempo change, which the matcher's own counters do not -- it is reset
        # by all three.
        self._session_started = practice_log.now_iso()
        # When the run now being played BEGAN, in the runs file's own format.
        # Not the moment it is written: a run banked when the song is left
        # carries a timestamp minutes after the playing it describes, and a
        # player looking for "the one at half eight" would not find it.
        self._run_started = runs.now_iso()
        # What the last run BANKED this sitting said, so leaving does not
        # store a second copy of a run already kept.
        self._run_stored: str | None = None
        # The statistics at the moment the song was FINISHED. A seek off the
        # end clears `_song_completed` -- which is right for the completion
        # screen and wrong for the diary, because finishing a song and then
        # going back to practise a passage is the normal thing to do and used
        # to write `accuracy: null` for an evening that had just scored 84 %.
        self._finished_stats: dict | None = None
        self._session_seconds = 0.0
        self._session_strikes = 0
        #: Song-time of every strike this run, for `played.score`. A float
        #: each, a few hundred a song.
        self._heard_at: list[float] = []
        self._session_written = False
        self._song_key = song_key
        # Where the tab came from. Only the auto-sync wants it,
        # and only because a recording is the whole band.
        self._song_path = song_path
        # How far this song is being PLAYED from how it is written. The
        # timeline handed in has already been shifted, so this is only kept
        # to work back to the written tuning and to say so on screen.
        self._transpose = int(transpose)
        self._song_completed = False
        self._is_new_best = False
        self._recommendations: list[str] = []

        # MIDI backing track
        self._midi_player: MidiPlayer | None = None
        # The written part of the track being PLAYED, as a guide to hear.
        # A separate player rather than a second toggle on the same one,
        # because the two answer different questions -- "what does the band
        # play" and "what am I supposed to play" -- and a player learning a
        # solo wants the second without the first. The MIDI output is shared,
        # so this costs no extra device.
        self._guide_player: MidiPlayer | None = None
        self._guide_muted = True
        self._backing_muted = not self._config.backing_track_enabled
        # Off unless asked for: the whole point of the app is that the player
        # produces this part, and starting with it playing would teach the
        # wrong thing on the first run.
        self._guide_muted = not getattr(self._config, "guide_track_enabled", False)
        # A recording playing alongside the MIDI backing, not instead of it.
        # Hearing both at once is how the recording gets lined up against the
        # click, which is the only way its encoder padding can be found.
        self._mp3_player: Mp3Player | None = None
        self._mp3_muted = not getattr(self._config, "mp3_backing_enabled", True)
        self._mp3_note: str = ""
        # When the recording first fell behind, or None while it is keeping up.
        self._mp3_stuck_since_ms: float | None = None
        # Whether the recording's own position is really moving. See
        # MP3_STALL_WINDOW_MS. Innocent until a whole window says otherwise.
        self._mp3_not_advancing = False
        self._mp3_stall_heard_ms: float | None = None
        self._mp3_stall_real_s = 0.0
        # Practice speed below full needs a stretched copy of the recording,
        # which takes seconds to make. It is built on a thread and swapped in
        # when it is ready: the app must not freeze on a tempo key.
        self._mp3_stretch_thread: threading.Thread | None = None
        self._mp3_stretch_wanted: float | None = None
        # (speed, the recording it was made from, the stretched file). The
        # recording is part of the key because picking a new file mid-session
        # must not inherit the last one's stretch.
        self._mp3_stretch_done: tuple[float, str, str, float] | None = None
        self._mp3_stretch_failed: tuple[float, str, str, float] | None = None
        # How far the build has got, 0 to 1. A whole song is five to twenty
        # seconds of work and the player hears nothing for all of it -- "one
        # moment" with nothing moving is indistinguishable from broken.
        self._mp3_stretch_progress = 0.0
        # The build the loaded source was made for, so a rate change is seen
        # even though it leaves time_scale untouched.
        self._mp3_loaded_build: float | None = None
        # Which transpose the loaded copy was built for. The scale cannot
        # answer it -- a pitch shift leaves the length exactly alone, which
        # is the whole point of it.
        self._mp3_loaded_source_transpose: int = 0
        # The first of the two places the player lines the recording up at,
        # as (song ms, offset ms). Not remembered across songs: it describes
        # one act of syncing, not a setting.
        self._sync_anchor: tuple[float, float] | None = None
        self._sync_key_held: bool = False
        # What the last sync did, kept on screen rather than announced once:
        # the player is navigating a four-minute song between the two points
        # and an expiring note is gone long before the second one is set.
        self._sync_lines: list[str] = []
        self._key_gaps: list = []
        # How far the picture ever had to be pulled to stay with the
        # recording, and whether the recording ever led at all. A percentage
        # cannot be debugged and neither can a sync: these two say whether
        # the map was doing anything and how much was left over.
        self._worst_sync_pull_ms: float = 0.0
        self._mp3_led: bool = False
        # How much the player spooled. Not reset by a loop or a song end:
        # the question is what this sitting did.
        self._seeks: int = 0
        # How often the picture had to JUMP to stay with the recording. A
        # pull nobody can see is the design; a jump is a fault, and without a
        # count it is only ever a report.
        self._mp3_snaps: int = 0
        # Finding the sync points by listening. On a thread: a four-minute
        # song is a couple of seconds of arithmetic, and seconds in the game
        # loop is a frozen app -- a bill this project has paid three times.
        self._auto_sync_thread: threading.Thread | None = None
        # (fraction, what, seconds left, when that was said). The clock is
        # stored with it so the line can TICK: the downbeat tracker's last
        # stage is one opaque call of twenty-odd seconds, and a number that
        # stands still through it is what a frozen app looks like. Zero
        # seconds means "no forecast", which is every other source -- their
        # tail is a second or two and a countdown would be noise.
        self._auto_sync_progress: tuple[float, str, float | None, float] = (
            0.0, "", 0.0, 0.0)
        self._auto_sync_result: tuple | None = None
        # The engraved page view. Asked for on one frame and started on the
        # next, so the "engraving..." line is really on screen before the
        # work begins -- and the work itself runs on a thread, because
        # rasterising a whole song is seconds and seconds in the game loop
        # is a frozen app.
        # Which of the three views is up. A string rather than a pair of
        # flags: two booleans have four states and only three of them mean
        # anything, and the fourth is the bug that gets shipped.
        self._view: str = (getattr(config, "default_view", "standard")
                           if getattr(config, "default_view", "standard")
                           in VIEWS else "standard")
        # The chord extension, as a LADDER rather than two switches: the
        # blocks that say which notes are one grip, and the two grip cards
        # on top of them. Two booleans would have four states, three of them
        # meaningful and the fourth the bug that gets shipped -- the reason
        # `_tab_mode` is a property over `_view` and not a flag of its own.
        self._chord_level: int = chord_level(getattr(config, "chord_view",
                                                     CHORD_BLOCKS))
        #: The window the frames were drawn at, for the run log.
        self._frame_size: tuple[int, int] = (0, 0)
        self._chord_shapes: list = []
        #: Which grip sits at each moment, keyed by the rounded
        #: timestamp both block paths group on. Built with the rest.
        self._chord_shape_at: dict = {}
        # (rest starts, next note) for every stretch of the song with
        # nothing to play on THIS track. Built once per song, because it
        # is a walk over every note and this display has been bitten
        # twice by work that looked cheap until it ran once a frame.
        self._rests: list[tuple[float, float]] = []
        self._last_onset_ms: float | None = None
        self._tab_engraving = None
        self._tab_due: bool = self._view == "tab"
        self._tab_error: str = ""
        self._tab_zoom: int = 2
        self._tab_thread: threading.Thread | None = None
        self._tab_progress: float = 0.0
        # (engraving or "error", the zoom it was built for). Handed from the
        # thread to the main loop, which is the only place a pygame surface
        # may be converted for the display.
        self._tab_ready: tuple = (None, -1)
        # Where the page is scrolled to. Held between frames on purpose: the
        # page moves when the music leaves the screen, not continuously.
        # Where the page is, where it is sliding to, and when it started.
        # A float because a quarter of a second at 60 Hz is fifteen steps and
        # rounding each of them to a whole pixel is a stutter of its own.
        self._tab_scroll: float = 0.0
        self._tab_glide_from: float = 0.0
        self._tab_glide_to: float = 0.0
        self._tab_glide_at: float = 0.0
        # The sheet view: the rows as laid out, what they were laid out
        # FOR, and where the paper has slid to. Laid out once per song and
        # size rather than per frame -- it walks every bar of the song, which
        # is exactly the loop this display has had to move out of a frame
        # three times.
        self._sheet_rows: list = []
        # (top, room, pad, pitch, scroll, first row, rows showing,
        # rows) of the last hybrid frame -- what a click is read
        # against. None until one has been drawn.
        self._sheet_hit: tuple | None = None
        self._sheet_next: dict = {}
        self._sheet_key: tuple = ()
        # How wide a head is drawn here. Not its height -- see
        # `sheet.head_width_for`, and `_sheet_layout` is the only writer.
        self._sheet_head_w: float = sheet.MIN_HEAD_PX
        self._sheet_zoom: int = sheet.ZOOM_DEFAULT
        self._sheet_scroll: float = 0.0
        self._sheet_glide_from: float = 0.0
        self._sheet_glide_to: float = 0.0
        self._sheet_glide_at: float = 0.0
        # The strip along the bottom. The miniature is built ONCE per song
        # and size into a surface and blitted after that -- the page view
        # learnt the hard way what a loop over every note costs in a frame
        # (12.4 ms against a 16.7 ms budget). Only two things move: the
        # marker, and one dot when a note is judged.
        #
        # `_strip_marks` is the verdicts, drawn onto their own transparent
        # layer as they SETTLE, so a note is painted once and never looked at
        # again. `_strip_settled_ms` is how far along the song that has got.
        self._strip_base: pygame.Surface | None = None
        self._strip_base_key: tuple = ()
        self._strip_marks: pygame.Surface | None = None
        self._strip_settled_ms: float = 0.0
        self._strip_from_ms: float = 0.0
        self._strip_epoch: int = -1
        # Dragging the marker. The seek is what costs -- every one of them
        # decodes the recording up to that point -- so a drag moves the
        # marker and the song moves once, when the button comes up.
        self._strip_drag: bool = False
        self._strip_preview_ms: float | None = None
        # The right button draws a LOOP across the strip. The left one is
        # already spooling, and a modifier would want a hand the player does
        # not have free -- *"koennte ich das mit der Maus markieren (wie loop
        # beim spielen) und dann spielen klicken"*.
        self._strip_loop_from: float | None = None
        self._strip_loop_to: float | None = None

        # Several runs of this song, side by side. A MODE of this screen and
        # not a screen of its own: the timeline, the loop, the clock and the
        # seek are all here, and a comparison with its own would be a second
        # answer to where the song is.
        self._stats = StatsOverlay(self, _get_font)
        # Where the button that opens it came out. Recorded by the drawing
        # rather than computed twice, because it is right-aligned against a
        # clock whose width changes with the song -- and because it cannot be
        # clicked before it has been on screen.
        self._stats_button: pygame.Rect | None = None
        #: Where every underlined key word landed this frame. Rebuilt by the
        #: drawing, read by the mouse -- one answer, so a click cannot land on
        #: the neighbour of the word under the pointer.
        self._links = clickable.Links()
        # Whether the sync panel is open. Everything about lining sound up
        # against the notes lives in it, and none of it is needed while
        # playing -- which is what the screen is for.
        self._show_sync: bool = False
        #: The cached bar map's own video, read once per song. None means
        #: "not asked yet" and "" means "nothing to say" -- the panel is
        #: drawn every frame while it is open, and this costs a disk read.
        self._source_video: str | None = None
        self._source_video_link: str | None = None
        self._silent_tail_read: tuple[float, int] | None | str = "unread"
        # Which page of how many the tab view last drew, so the footer can
        # say it without the drawing having to reach the footer. The page
        # number comes from the clock and not from the layout, so unlike
        # bars-per-row it cannot feed back into the room it is measured in.
        self._tab_pages: tuple[int, int] = (0, 0)
        if backing_track is not None and len(backing_track) > 0:
            self._init_midi_player(backing_track)
        if guide_track is not None and len(guide_track) > 0:
            self._init_guide_player(guide_track)
        self._adopt_song_sidecar()
        self._adopt_audio_beside_tab()
        self._load_mp3_for_song()
        # A song opened with sync points already measured has to SHOW them.
        # They were stored and used all along -- the panel simply started
        # empty every time, so the player had no way to tell a synced song
        # from one nobody had touched. That is the "a feature that cannot be
        # seen working" fault, applied to the most expensive setting there is.
        if self._mp3_anchors() or self._mp3_corrections():
            self._describe_sync()
        else:
            # *"Ich hätte gerne, dass das beim ersten Öffnen automatisch
            # passiert. MP3 wird verknüpft, Barmap wird gelesen und
            # gesynct."* Opening it IS the first thing he does, and the
            # measurement needs nothing from him.
            #
            # Armed here, started on the first `update()` -- the same
            # pattern as the file chooser, and for the same reason: the
            # screen has not been drawn yet, so a measurement kicked off
            # from inside `__init__` says "listening to the recording…"
            # into a frame nobody has seen.
            self._sync_on_open = True

        # Difficulty filter
        self._max_fret: int = self._config.max_fret
        self._active_strings: list[bool] = list(self._config.active_strings)

        # Signal level meter
        self._signal_db: float = -120.0
        self._signal_db_smooth: float = -120.0
        # Loudest and quietest level heard recently, so the HUD can say what
        # to do about the input rather than only what it is.
        self._signal_peak_db: float = SIGNAL_UNKNOWN_DB
        self._signal_floor_db: float = 0.0
        # What the room sounds like, and the loudest thing this run has heard.
        # The peak above decays on purpose; this one does not, because a gate
        # is judged against the whole run rather than the last two seconds.
        self._room_samples: deque[float] = deque(maxlen=ROOM_WINDOW)
        # The quietest stretch found so far, and how many frames of
        # not-playing audio it was chosen from. It only ever goes DOWN within
        # a run, for the reason the automatic gate only ever comes down: a
        # room that rose would raise the gate with it, and a gate that
        # deletes a strike costs a note nothing downstream can recover, while
        # one that sits under the room costs spurious onsets the confidence
        # filter already throws away.
        self._room_quiet_db: float | None = None
        self._room_seen: int = 0
        self._loudest_db: float = SIGNAL_UNKNOWN_DB
        self._auto_gate: bool = bool(getattr(self._config.audio, "auto_gate", True))
        # Every level seen while the song ran, for the run log.
        self._level_samples: list[float] = []

        # Tuner display
        self._tuner_freq: float = 0.0
        self._tuner_confidence: float = 0.0
        self._tuner_freq_smooth: float = 0.0
        self._tuner_displayed_note: int = -1
        self._tuner_note_stable_frames: int = 0

        # Chord partial credit mode
        self._chord_partial_credit: bool = self._config.chord_partial_credit

        # Fret-number fonts, keyed by pixel size
        self._fret_fonts: dict[int, pygame.font.Font] = {}

        # Help overlay
        self._show_help: bool = False
        self._help_page: int = 0
        #: Where each tuning of the HUD strip landed, and what pressing it
        #: would transpose to. Rebuilt by the drawing and read by the mouse,
        #: so the two cannot disagree about which word is where.
        self._tuning_hits: list[tuple[pygame.Rect, int]] = []
        #: What is typed into the help page's search, or None while the box
        #: is shut. Empty string is a box that is open and empty, which is a
        #: different state: the page then says what to type.
        self._help_find: str | None = None
        self._show_timing: bool = False
        self._timing_export_note: str = ""
        self._run_log_note: str = ""
        # What just happened, for the few seconds it is still news. The run
        # log's own note was drawn ONLY on the completion screen, so pressing
        # D in the middle of a song wrote the file and said nothing at all --
        # which is what the player reported as "D does nothing". A feature
        # that cannot be seen working is indistinguishable from one that does
        # not work, and this project has now shipped that fault four times.
        self._status_note: str = ""
        self._status_note_until: float = 0.0
        # Which stepping key is being held, and when it last acted.
        self._step_key: int | None = None
        self._step_key_at: float = 0.0
        # What the picture's clock did against real time -- see the advance
        # in update(). Not reset by a seek or a loop: the question is what
        # the machine did over the whole sitting.
        self._clock_real_ms: float = 0.0
        self._clock_song_ms: float = 0.0
        self._clock_stalls: int = 0
        # Leaving a song reaches stop_audio more than once -- the app tears
        # the screen down and the state change calls it again -- and the
        # second call came after the recording was closed, so it wrote a
        # SECOND log missing every mp3 line. Two files a second apart, one
        # of them worse, is the run log arguing with itself.
        self._run_log_written: bool = False
        # Whether K has already been applied in this run. A residual after a
        # sync means something different to the player than an unmeasured one:
        # the first says "press K", the second says "press it again".
        self._sync_applied: bool = False

        # Track picker: [(index, label)], filled in by the app on load
        self._track_options: list[tuple[int, str]] = []
        self._track_index: int | None = None
        # The tracks this song is played as, most important first, and what
        # the picker has marked while it is open. Empty is the ordinary song.
        self._merge_tracks: list[int] = []
        self._merge_picked: list[int] = []
        # Copies the picker is leaving out, mapped to the track they copy,
        # and the names of every track in the file so the line can say
        # which. See _duplicate_line.
        self._hidden_tracks: dict[int, int] = {}
        self._track_names: dict[int, str] = {}
        # The easier reading, and what it would cost on THIS song. Both are
        # told to the screen rather than worked out here: the arithmetic
        # lives in tabs/simplify.py and the timeline arrives already made.
        self._simplified: bool = False
        self._simplify_drops: tuple[int, int] = (0, 0)
        self._track_menu_open: bool = False
        self._track_menu_cursor: int = 0

        # Wait mode
        self._wait_mode: bool = self._config.wait_mode
        self._wait_mode_frozen: bool = False

    def _note_passes_filter(self, note: NoteEvent) -> bool:
        """Check if a note passes the difficulty filter."""
        if note.fret > self._max_fret:
            return False
        if not self._active_strings[note.string - 1]:
            return False
        return True

    def _is_filter_active(self) -> bool:
        """Check if any difficulty filter is active."""
        return self._max_fret < 24 or not all(self._active_strings)

    def toggle_play(self) -> None:
        """Toggle play/pause. Restarts with count-in if at beginning or past end."""
        if self._playback_ms >= self._timeline.duration_ms and not self._playing:
            # Restart from beginning with count-in
            self._playback_ms = -self._count_in_ms if self._count_in_ms > 0 else 0.0
            self._last_count_in_beat = -1
            self._song_completed = False
            self._is_new_best = False
            self._weakest_sections = []
            self._recommendations = []
            if self._matcher:
                self._matcher.reset()
            self._feedback.reset()
        elif self._playback_ms == 0.0 and not self._playing and self._count_in_ms > 0:
            # Starting from the very beginning — add count-in
            self._playback_ms = -self._count_in_ms
            self._last_count_in_beat = -1
            self._song_completed = False
            self._is_new_best = False
            self._weakest_sections = []
            self._recommendations = []
        self._playing = not self._playing
        if self._playing:
            # A few onsets back, then stand still for a moment -- so coming
            # out of a pause means coming in ON the beat rather than guessing
            # where it is. Before everything else here, because every line
            # below works from `_playback_ms`.
            resumed_at = self._rewind_for_pause()
            # Playing from HERE re-judges from here, and only from here. What
            # is behind the playhead was already judged and is the record of
            # the run -- the thing the player goes back to look at. A seek no
            # longer throws it away; this is where it is spent, deliberately,
            # because the notes ahead are about to be played again.
            if self._matcher:
                self._matcher.forget_from(max(0.0, self._playback_ms),
                                          floor_until_ms=resumed_at)
                # The strikes go with the verdicts, or a passage
                # replayed would leave its old bars counted as played. The
                # rewound stretch keeps both: it really was played, and its
                # verdicts can now only improve.
                self._forget_heard_from(
                    max(0.0, resumed_at if resumed_at is not None
                        else self._playback_ms))
            # Only start audio capture when past count-in. If the stream is
            # already open -- which after a pause it now is -- re-anchoring is
            # the whole of what resuming needs, and it does not touch the
            # hardware. See _resume_audio.
            if self._audio_enabled and self._playback_ms >= 0:
                self._resume_audio()
            elif self._audio_enabled:
                # The count-in is starting. Open the input now so the room is
                # heard before the first note -- the automatic gate has no
                # other window, and this is the longest clean one a run gets.
                self._start_capture_only()
            if self._playback_ms >= 0:
                for player in self._midi_all():
                    player.seek(self._backing_ms(self._playback_ms))
            if self._mp3_player is not None and self._playback_ms >= 0:
                if self._mp3_plays() and self._mp3_pending_seek_ms is None:
                    if self._mp3_player.suspended and resumed_at is None:
                        self._mp3_player.set_suspended(False)
                    else:
                        # A rewind HAS to seek: unsuspending resumes the
                        # recording where it stood, which is the position the
                        # song just gave back. That is the one cost of this
                        # feature -- a seek decodes the file up to that point,
                        # where unsuspending costs nothing -- and it is why
                        # `mp3_worst_seek_ms` is worth reading after it.
                        self._seek_mp3(self._mp3_ms(self._playback_ms))
            if resumed_at is not None:
                # Last: the hold suspends the backing again, so it has to
                # come after the seek that put it in the right place.
                self._hold_breath(PAUSE_COUNT_IN_S)
            # LAST, not first: opening a device or starting a recording can
            # take a moment, and the clock must start when the song does. Set
            # before them, that moment is charged to the song and the picture
            # jumps forward by it on the very next frame.
            self._last_tick = time.perf_counter()
        else:
            self._last_tick = None
            # The input device stays OPEN. Closing it here and opening it
            # again on resume is a real device open on Windows -- the same
            # thing that made every arrow key freeze the app for seconds, and
            # the space bar was still doing it twice per pause. Strikes that
            # arrive while the song stands still are dropped on resume.
            for player in self._midi_all():
                player.pause()
            if self._mp3_player is not None:
                self._mp3_player.set_suspended(True)

    def _seek_target_ms(self, event: pygame.event.Event, direction: int) -> float:
        """Where one arrow key press lands, by modifier.

        A beat is the right step for placing a loop marker and useless for
        reaching the chorus of a four-minute song: at 273 ms a beat that is
        nine hundred presses, and with key repeat at 40 ms it is half a minute
        of holding the key while the picture scrolls past. So the same ladder
        the backing-track offset already uses -- plain, Shift, Ctrl -- with
        each step chosen from what it is FOR: a beat to place a loop, a BAR to
        walk a phrase, half a minute to reach a section.

        Shift snaps to the bar line rather than adding a fixed number of
        beats, so it stays on the bars through a time-signature change and
        lands where the tab is drawn rather than near it.
        """
        now = self._playback_ms
        if ctrl_held(event):
            return now + direction * SEEK_SECTION_MS
        if shift_held(event):
            starts = [m.start_ms for m in self._timeline.measures]
            if starts:
                # A margin, so pressing back from just after a bar line goes
                # to the PREVIOUS bar instead of standing still.
                if direction > 0:
                    later = [t for t in starts if t > now + BAR_SNAP_MARGIN_MS]
                    if later:
                        return later[0]
                else:
                    earlier = [t for t in starts if t < now - BAR_SNAP_MARGIN_MS]
                    if earlier:
                        return earlier[-1]
                    return 0.0
        return now + direction * self._ms_per_beat

    def position_ms(self) -> float:
        """Where the song is, in song milliseconds.

        Negative during the count-in, which callers that carry the position
        across a reload have to clamp rather than reproduce.
        """
        return self._playback_ms

    def seek(self, ms: float) -> None:
        """Seek to an absolute position in ms, clamped to [0, duration]."""
        # Counted, because the player has now identified seeking as what the
        # stutter follows -- and a run log that cannot say how much spooling
        # a run contained cannot correlate anything with it.
        self._seeks += 1
        # Going somewhere else ends the breath. Held, it would stand the song
        # still at wherever the arrow key landed -- a key that looks dead.
        if self._breath_s > 0.0:
            self._release_breath()
        was = self._playback_ms
        self._playback_ms = max(0.0, min(ms, self._timeline.duration_ms))
        # The player picked this spot, so the pause rewind must not move them
        # off it until they have PLAYED something here. `take_passage` lands a
        # marked passage with the song paused at the loop start, and rewinding
        # three onsets out of it on the next SPACE would be a key fighting the
        # one that was just pressed; and spooling with an arrow key while the
        # song runs is the same thing a frame later.
        self._position_chosen = True
        # Spooling FORWARD is not playing badly. The notes it jumps over were
        # never in front of the player, so they stay unreached rather than
        # being swept up as misses -- see `matcher.skip_to`.
        if self._matcher is not None and self._playback_ms > was:
            self._matcher.skip_to(self._playback_ms)
        # Reaching the last bar put the completion screen up and nothing took
        # it down again, so an arrow key moved the song under a picture that
        # went on showing the score -- the player had to leave and start over
        # to hear the last bars a second time, which is exactly when a
        # recording is being synced. Moving off the end is leaving the
        # completion screen; the run it scored has already been written.
        if self._song_completed and self._playback_ms < self._timeline.duration_ms:
            self._song_completed = False
        # The verdicts STAY. Seeking used to reset the matcher, so going back
        # to see how a passage was judged destroyed the answer on the way --
        # which is what `hits 0` in a run log taken after spooling has always
        # meant. They are spent by pressing play, and only from there
        # forward. The feedback effects are animations and do go: they belong
        # to a moment the song has left.
        self._feedback.reset()
        for player in self._midi_all():
            player.seek(self._backing_ms(self._playback_ms))
        if self._mp3_player is not None:
            self._seek_mp3(self._mp3_ms(self._playback_ms)
                           if self._mp3_plays() else -1.0)
        # The audio clock has to be told the song moved -- but NOT by closing
        # and reopening the input device, which is what this used to do. On
        # Windows that is a real device open, and doing it on every arrow key
        # and every loop turn froze the app for seconds at a time. Re-anchoring
        # is the same correction without touching the hardware.
        if self._audio_enabled and self._playing:
            self._reanchor_audio_clock()

    def is_playing(self) -> bool:
        return self._playing

    def set_tempo_factor(self, factor: float, by_hand: bool = True) -> None:
        """Set tempo scaling factor, clamped to [0.5, 1.0] and rounded to nearest 0.05.

        `by_hand` is false only when the DRILL is moving the speed up its own
        ladder. A hand on PgUp/PgDn ends the drill rather than fighting it:
        an automatic that silently undoes what you just set by hand is worse
        than one that was never offered -- the rule the automatic gate
        already follows for X and C.
        """
        if by_hand and self._drill is not None and not self._drill.finished:
            self._end_drill("Drill off — you set the speed yourself",
                            restore=False)
        factor = max(0.5, min(1.0, factor))
        factor = round(factor * 20) / 20  # round to nearest 0.05
        self._tempo_factor = factor
        # Both: the per-song value is what this song opens at next time, and
        # the plain one is what tools outside the app read to find out what
        # speed a take was played at.
        self._config.tempo_factor = factor
        setter = getattr(self._config, "set_tempo_factor_for", None)
        if setter is not None:
            setter(self._song_key, factor)
        self._config.save()
        # The song clock now runs at a different fraction of the audio clock,
        # so the point where the two were last equal has to be moved to now.
        self._reanchor_audio_clock()
        # The recording needs a copy stretched for the new speed. It stays
        # silent until that copy is there rather than playing on at a speed
        # the song has left.
        self._update_mp3()
        self._note_tempo_span(factor)
        if self._matcher:
            # Same rule as playing: the speed changes what comes next, not
            # what was already heard.
            self._matcher.forget_from(max(0.0, self._playback_ms))
            # The strikes go with the verdicts, or a passage
            # replayed would leave its old bars counted as played.
            self._forget_heard_from(max(0.0, self._playback_ms))
        self._feedback.reset()

    def _reanchor_audio_clock(self) -> None:
        """Ask for the two clocks to be agreed -- on the NEXT frame, not here.

        **Taken here, the anchor bakes in whatever happens between it and the
        moment the song clock restarts**, and that is the fault this defers.
        `elapsed_ms()` is the ring's sample counter, which runs in the
        capture thread in real time; `_playback_ms` only moves when a frame
        advances it. Pairing them at an arbitrary point in a seek or a resume
        pairs "audio time NOW" with "song time as of the last frame", and the
        difference is however long the slow work in between took.

        Measured on the player's own run (Bad Omens, 112 seeks): the offset
        was stable to +/-10 ms WITHIN each block -- that is the sync pull,
        which carries the anchor correctly -- and jumped at every re-anchor.
        The delay from a strike being stamped to the matcher seeing it came
        out at **280 ms** in one block, **455** in the next and **16** in the
        last. Sixteen is impossible: the onset collector alone waits 139 ms
        before it emits anything. So the anchor was not measuring the
        pipeline, it was measuring the seek.

        Both signs appear, which is what named the mechanism:

        - `toggle_play` anchors FIRST and starts the clock LAST (deliberately
          -- the recording's seek must not be charged to the song), so the
          resume work lands as extra lag: +168 ms at 2:14 on that run.
        - `seek()` anchors LAST, after the recording has been seeked, and the
          next frame then charges that same work to the song clock: -432 ms
          at 3:46, which is how a 16 ms pipeline got printed.

        At 409 ms (`hit_window` + `late_window`) the note is already swept to
        MISS before its strike arrives, so the block at 455 ms scored 11 % of
        its notes against 95 % for the block at 280.

        The strikes in hand are still dropped here: they were stamped before
        the change and belong to a moment the song has left.
        """
        if self._audio_capture is None or self._matcher is None:
            return
        self._audio_capture.get_notes()
        self._audio_capture.get_strike_windows()
        self._reanchor_due = True

    def _apply_audio_anchor(self) -> None:
        """Pair the clocks, at the one instant both describe the present.

        Called from `update()` after `_playback_ms` has been advanced for
        this frame and before anything is matched against it. Nothing slow
        sits between the two readings here, which is the whole point.
        """
        if not self._reanchor_due:
            return
        self._reanchor_due = False
        if self._audio_capture is None or self._matcher is None:
            return
        # Whatever the device heard while the slow work was going on belongs
        # to no moment in the song either.
        self._audio_capture.get_notes()
        self._audio_capture.get_strike_windows()
        self._audio_anchor_ms = self._audio_capture.elapsed_ms()
        self._audio_anchor_song_ms = self._playback_ms
        was = self._matcher.audio_offset_ms
        self._matcher.audio_offset_ms = (
            self._audio_anchor_song_ms
            - self._audio_anchor_ms * self._tempo_factor
            + self._sync_offset_song_ms()
        )
        self._anchor_moves.append((self._playback_ms,
                                   self._matcher.audio_offset_ms,
                                   self._matcher.audio_offset_ms - was))

    def _pause_audio_clock(self) -> None:
        """Forget where the device counter was, because the song clock stopped.

        The device stays open through a pause, a count-in, a drill's breath
        and a page being engraved, so its counter runs on while the song's
        does not. The gap is not time the song spent, and the next frame must
        not be handed it.
        """
        self._audio_clock_last_heard = None

    def _track_audio_clock(self, real_elapsed_s: float) -> None:
        """Keep the strike stamps on the song clock, sound card and all.

        A strike is stamped from the ring buffer's sample counter and the
        song runs on `perf_counter`, and the two are not the same clock.
        Measured on the player's own Shinedown run, over a 60 s stretch with
        no anchor and no recording pull in it: the counter advanced 60 070 ms
        against the song's 60 436 -- **0.61 %**, about 6 ms of lag a second.

        Nothing downstream survives that. `timing_window` + `late_window`
        gave a 630 ms budget on that run; each block began at the designed
        ~430 ms and crossed 630 after about a minute, and past it a strike
        arrives to find its note already swept to MISS. Bars 60-67 sat at
        718-860 ms and went almost entirely red; bars 68-71, which a
        re-anchor had just reset to 393, went almost entirely green. Same
        playing, same detector, one number in between -- which is also why
        pausing for a moment made it better: `_resume_audio` re-anchors.

        So the offset is nudged towards what an anchor would set, every
        frame, instead of waiting for the player to seek. `_apply_audio_anchor`
        stays what it is -- the answer for an EVENT, where the clocks really
        have jumped and the strikes in hand belong to a moment the song has
        left. This is for the slow walk in between, which no event explains
        and nothing was watching.

        - **It creeps, it never jumps.** A step is capped at
          `AUDIO_CLOCK_PULL_FRACTION` of the time that really passed, so a
          strike still in the queue can never be displaced wholesale.
        - **Slack first**, because `elapsed_ms()` advances one callback block
          at a time while the song clock moves smoothly. Inside
          `AUDIO_CLOCK_SLACK_MS` nothing is done, or the loop would chase
          that sawtooth and hand the quantisation back as jitter.
        - **Both directions.** A counter running fast places a strike in the
          future, which loses the note just as surely.
        - **The mp3 pull cannot fight it**: `_follow_recording` moves
          `_playback_ms` and `matcher.audio_offset_ms` by the same step, and
          the error here is the difference between them, so its contribution
          cancels exactly.
        """
        if self._audio_capture is None or self._matcher is None:
            return
        if self._reanchor_due or self._playback_ms < 0 or not self._playing:
            # An event owns the clocks this frame. The baseline goes with it:
            # the device stays open while the song is paused, or during the
            # count-in, or while a page is being engraved, so the counter
            # runs on and the song clock does not. Left standing, the next
            # frame charged the WHOLE of that gap to the audio side and one
            # frame to the song side -- which is how this run log came to
            # report `audio_clock_ratio 0.9325`, a 6.75 % drifting device,
            # on a run whose own control says the clocks were fine
            # (`audio_clock_pulled_ms 73`, worst error 39 ms, 0 % of strikes
            # over budget). A diagnostic measuring its own pauses is the
            # sixth instance of a tool measuring itself in this project, and
            # the tell was the same every time: a control that disagrees.
            self._pause_audio_clock()
            return
        heard = self._audio_capture.elapsed_ms()
        # A restarted capture is a NEW ring with the counter back at zero, so
        # the difference is not time that passed -- it is a different clock.
        if (self._audio_clock_last_heard is not None
                and heard >= self._audio_clock_last_heard):
            heard_gap = heard - self._audio_clock_last_heard
            song_gap = real_elapsed_s * 1000.0
            # ...and neither is a gap the loop was not awake for. Clearing
            # the baseline at every early return was the first fix and it
            # guarded the wrong door: `update()` returns above this call
            # while the song is PAUSED and during the drill's breath, so the
            # clear was never reached on the commonest case of all and the
            # next playing frame charged the whole pause to the audio side
            # and one frame to the song side. This closes the CLASS instead
            # of the two instances: any future early return, any stalled
            # frame the cap truncated, any device hiccup fails the same
            # comparison, because a frame in which the two clocks disagree
            # about the LENGTH OF THE FRAME is not a reading of either.
            if abs(heard_gap - song_gap) <= AUDIO_CLOCK_GAP_SLACK_MS:
                self._audio_clock_heard_ms += heard_gap
                self._audio_clock_song_ms += song_gap
            else:
                self._audio_clock_gaps += 1
        self._audio_clock_last_heard = heard
        wanted = (self._playback_ms - heard * self._tempo_factor
                  + self._sync_offset_song_ms())
        error = wanted - self._matcher.audio_offset_ms
        self._audio_clock_worst_ms = max(self._audio_clock_worst_ms, abs(error))
        if abs(error) <= AUDIO_CLOCK_SLACK_MS:
            return
        room = real_elapsed_s * 1000.0 * AUDIO_CLOCK_PULL_FRACTION
        step = max(-room, min(room, error))
        self._matcher.audio_offset_ms += step
        self._audio_anchor_song_ms += step
        self._audio_clock_pulled_ms += abs(step)

    def set_noise_gate_db(self, db: float) -> None:
        """Set the noise gate, clamped to the useful range and rounded.

        The clamp lives here and nowhere else, so every route to the gate --
        the X and C keys, the settings screen, a saved file -- lands in the
        same range. The ceiling used to be -20 dB, which is 30 dB inside the
        band where the gate deletes the quiet half of a song; see MAX_GATE_DB.
        """
        db = max(MIN_GATE_DB, min(MAX_GATE_DB, round(db)))
        self._noise_gate_db = db
        self._config.audio.noise_gate_db = db
        if self._audio_capture is not None:
            self._audio_capture.set_noise_gate_db(db)
        self._config.save()

    def update(self) -> None:
        """Advance playback clock by real elapsed time."""
        if self._sidecar_due:
            self._sidecar_due = False
            self.write_sidecar()

        if self._sync_on_open:
            # Once, and only once: a measurement that finds nothing leaves
            # the points empty, and re-arming here would measure again every
            # frame for the rest of the song.
            self._sync_on_open = False
            self._sync_after_new_recording()

        if self._mp3_dialog_armed:
            # The note has been on screen for a frame; now we may block.
            self._mp3_dialog_due = False
            self._mp3_dialog_armed = False
            self._open_mp3_dialog()

        if self._tab_due:
            # Drawn last frame, so the "engraving..." note is really on
            # screen. Before the paused branch below, because a paused song
            # is exactly when the page view gets opened.
            self._build_tab_engraving()
        if self._auto_sync_result is not None:
            self._take_auto_sync()
        if self._tab_ready[0] is not None:
            # The thread is done. Taking it here rather than there is not
            # tidiness: a surface must be convert()ed on the thread that
            # owns the display, or every blit re-converts it.
            self._take_tab_engraving()

        # Update signal level meter and tuner even when paused (so user can verify signal)
        # A running take has to be told when the audio-to-song mapping moves,
        # or its manifest describes a relationship the next seek has already
        # invalidated -- which is what put one of the player's own takes 3.7 s
        # out and made it read 31 % where the app's own offset reads 87 %.
        #
        # Above every early return, and that is the whole point of the
        # placement. Beside `_apply_audio_anchor` reads better and is
        # unreachable through a pause and through the drill's breath, which
        # both return before it -- and a pause is followed by a resume that
        # re-anchors, so those are the frames where the mapping is most likely
        # to have moved. Same fault as the audio clock's baseline, which was
        # also fixed inside a helper the early returns skip.
        self._mark_take_offset()

        if self._audio_capture is not None:
            raw_db = self._audio_capture.get_signal_db()
            self._signal_db = raw_db
            self._signal_db_smooth = self._signal_db_smooth * 0.7 + raw_db * 0.3
            self._track_levels(raw_db)
            freq, conf = self._audio_capture.get_tuner_data()
            self._tuner_freq = freq
            self._tuner_confidence = conf
            if freq > 0 and conf > 0.5:
                # Frequency jump guard: ignore wild jumps (> 50% change)
                if (self._tuner_freq_smooth > 0
                        and abs(freq - self._tuner_freq_smooth) / self._tuner_freq_smooth > 0.5):
                    # Wild jump — use very low alpha to dampen
                    alpha = 0.02
                else:
                    # Adaptive EMA: high confidence → faster, low → slower
                    alpha = 0.10 if conf > 0.8 else 0.03
                if self._tuner_freq_smooth > 0:
                    self._tuner_freq_smooth = self._tuner_freq_smooth * (1 - alpha) + freq * alpha
                else:
                    self._tuner_freq_smooth = freq
                # Note hysteresis: only change displayed note after 8 stable frames (~130ms)
                from pickhero.audio.note_utils import freq_to_midi
                candidate_note = freq_to_midi(self._tuner_freq_smooth)
                if candidate_note != self._tuner_displayed_note:
                    self._tuner_note_stable_frames += 1
                    if self._tuner_note_stable_frames >= 8:
                        self._tuner_displayed_note = candidate_note
                        self._tuner_note_stable_frames = 0
                else:
                    self._tuner_note_stable_frames = 0
            else:
                # Slow decay instead of instant reset
                self._tuner_freq_smooth *= 0.92
                if self._tuner_freq_smooth < 20.0:
                    self._tuner_freq_smooth = 0.0
                    self._tuner_displayed_note = -1
                    self._tuner_note_stable_frames = 0

        if not self._playing:
            # The input device stays open through a pause now, so whatever it
            # hears has to be thrown away here. Both queues are unbounded and
            # a strike window holds 341 ms of audio: a long pause with the
            # guitar in hand would otherwise fill memory with sound belonging
            # to no moment in the song.
            if self._audio_capture is not None:
                self._audio_capture.get_notes()
                self._audio_capture.get_strike_windows()
            # The device counter runs through a pause and the song clock does
            # not, so this frame is not a measurement of either -- and this
            # return is ABOVE _track_audio_clock, which is why clearing the
            # baseline inside it was not enough.
            self._pause_audio_clock()
            # Still worth a look: a stretched copy that lands while the song
            # is paused has to be swapped in, and the line that says how far
            # along it is has to keep moving. Pausing does not stop the work,
            # and _update_mp3 keeps the recording itself silent.
            self._update_mp3()
            return

        now = time.perf_counter()
        # The drill's breath at the top of a passage. *"Beim Ueben mit Drill
        # brauche ich 1,5 Sekunden Pause, wenn der Loop wieder auf Anfang
        # springt."* The picture stands still where the loop landed, the
        # backing is held rather than stopped, and nothing is matched -- the
        # same three things wait mode already does, driven by a clock instead
        # of by a pending note.
        #
        # BEFORE the clock is advanced rather than after, so a deliberate
        # hold never reaches `clock_lost_ms` and `clock_ratio`. Those two
        # exist to answer "did the picture keep real time", and a drill would
        # otherwise report the app losing twelve seconds a ladder. The real
        # seconds still count as practice: the player is sitting in front of
        # the passage with a guitar on.
        #
        # Strikes are DROPPED rather than pinned to the first note the way
        # wait mode pins them. The song stands still at the top of the
        # passage while the player moves their hand, so what the microphone
        # hears there is the hand and not the passage; pinning it would let
        # the first note be credited a second and a half early, which is a
        # hit window nobody chose. Both queues are drained for the reason the
        # paused branch drains them: a strike window holds 341 ms of audio.
        if self._breath_s > 0.0:
            if self._last_tick is not None:
                spent = min(now - self._last_tick, MAX_FRAME_STALL_S)
                self._breath_s = max(0.0, self._breath_s - spent)
                self._session_seconds += spent
            self._last_tick = now
            if self._audio_capture is not None:
                self._audio_capture.get_notes()
                self._audio_capture.get_strike_windows()
            self._pause_audio_clock()
            if self._breath_s <= 0.0:
                self._release_breath()
            self._update_mp3()
            return

        prev_ms = self._playback_ms
        # The first frame of a screen has no previous tick, so nothing has
        # elapsed yet -- and every reader of this below has to be able to say
        # so without a NameError.
        real_elapsed = 0.0
        if self._last_tick is not None:
            # A frame that took longer than this is a machine that stalled --
            # a decoder, a device open, the operating system. Advancing the
            # song by the whole of it scrolls a bar of music past uncredited
            # and lands the picture somewhere the player never saw, which is
            # the "it stands still and then jumps" they reported. Losing the
            # time is the cheaper of the two: the recording is pulled back
            # into line by the ordinary sync a frame later.
            raw_elapsed = now - self._last_tick
            real_elapsed = min(raw_elapsed, MAX_FRAME_STALL_S)
            # The picture's own clock, measured against the wall it is
            # supposed to be keeping. A player reporting the notes falling
            # behind the sound is reporting exactly this ratio, and without it
            # the app cannot be told apart from the recording running away.
            # Uncapped on one side, what was actually spent on the other, so
            # the difference is the time the cap discarded.
            self._clock_real_ms += raw_elapsed * 1000.0
            self._clock_song_ms += real_elapsed * 1000.0
            if raw_elapsed > MAX_FRAME_STALL_S:
                self._clock_stalls += 1
            self._playback_ms += real_elapsed * 1000.0 * self._tempo_factor
            # Playing ON is not evidence that anything was PLAYED, and this
            # line used to be the whole of it: one frame after an arrow key
            # the flag was gone, so seeking while the song ran gave no
            # protection at all and the next pause jumped back off the spot
            # the player had just chosen. The flag means "chose this spot and
            # has not played since", and only a STRIKE spends it -- see where
            # `_session_strikes` is counted. With audio off nothing can ever
            # say whether a note was played, so the clock answers there,
            # exactly as it did before; otherwise one arrow key really would
            # switch the rewind off for the rest of the song.
            if not self._audio_enabled:
                self._position_chosen = False
            # REAL seconds, not song time: at 70 % speed the song is shorter
            # than the time you spent on it, and it is the time you spent that
            # a practice diary is about.
            self._session_seconds += real_elapsed
            self._follow_recording(real_elapsed)
        self._last_tick = now

        # Wait mode: freeze if there are pending notes the player hasn't hit yet
        if (self._wait_mode and self._audio_enabled
                and self._playback_ms >= 0 and self._matcher is not None):
            if self._matcher.has_pending_notes_at(self._playback_ms):
                self._playback_ms = prev_ms
                self._last_tick = now
                self._wait_mode_frozen = True
                for player in self._midi_all():
                    player.pause()
            elif self._wait_mode_frozen:
                self._wait_mode_frozen = False
                for player in self._midi_all():
                    player.seek(self._backing_ms(self._playback_ms))

        # Count-in: play metronome clicks and start audio/midi when crossing 0
        if prev_ms < 0:
            # Play count-in clicks at beat boundaries
            if self._count_in_ms > 0 and self._midi_player is not None:
                beat_index = int((self._count_in_ms + self._playback_ms) / self._ms_per_beat)
                if beat_index > self._last_count_in_beat:
                    self._midi_player.play_click(100)
                    self._last_count_in_beat = beat_index

            # Crossed from negative to non-negative — song starts
            if self._playback_ms >= 0:
                if self._audio_enabled:
                    self._start_audio()
                for player in self._midi_all():
                    player.seek(0)

        # The one instant in the frame where song time and audio time both
        # describe the present: the clock has been advanced, wait mode has
        # settled it, and nothing has been matched against it yet.
        self._apply_audio_anchor()
        # ...and then the slow walk no event explains. After the anchor, so a
        # frame that has just re-paired the clocks is left alone, and before
        # anything is matched, so this frame's strikes use the corrected value.
        self._track_audio_clock(real_elapsed)

        # Process audio matching (only during actual song, not count-in)
        if (self._playback_ms >= 0
                and self._audio_enabled
                and self._audio_capture is not None
                and self._matcher is not None):
            detected = self._audio_capture.get_notes()
            for d in detected:
                d.timestamp_ms *= self._tempo_factor
            # While frozen in wait mode, pin detected timestamps to the frozen
            # playback position so matching hits the notes at the hit zone,
            # not future notes that drift ahead as real time passes.
            if self._wait_mode_frozen and detected:
                pinned_ts = self._playback_ms - self._matcher.audio_offset_ms
                for d in detected:
                    d.timestamp_ms = pinned_ts
            # Pinned timestamps carry no latency information -- nor any
            # information about how long a bend was held, since every reading
            # would claim the same millisecond.
            self._matcher.record_timing_samples = not self._wait_mode_frozen
            self._matcher.record_contour = not self._wait_mode_frozen
            struck = sum(1 for d in detected if d.note.is_onset)
            self._session_strikes += struck
            if struck:
                # Something was PLAYED since the spot was chosen, so it is no
                # longer a spot the player is merely standing on and the next
                # pause may give the last few strokes back. The one thing that
                # spends the flag: *"wenn ich mit Maus oder Pfeiltasten wohin
                # gefahren bin, dann darf die Pause keinen Sprung ausloesen,
                # ausser ich haette dazwischen Noten gespielt."*
                self._position_chosen = False
            # WHERE the microphone heard something, in song time. A count
            # cannot say which half of a song was played, and that is the
            # question: "habe nur die 2. Haelfte gespielt, kann ich dann auch
            # fuer den gespielten Teil eine Bewertung haben?"
            self._heard_at += [d.timestamp_ms + self._matcher.audio_offset_ms
                               for d in detected if d.note.is_onset]
            results = self._matcher.process_detected_notes(detected, self._playback_ms)
            # Per-string chord verdicts arrive ~380 ms after their strike, once
            # enough audio exists to tell a semitone apart. They can only
            # downgrade strings already credited by the pitch path above.
            results.extend(self._matcher.process_strike_windows(
                self._audio_capture.get_strike_windows()
            ))
            self._feedback.add_results(results, self._playback_ms)
            self._feedback.cleanup(self._playback_ms)

        # Advance MIDI backing track (only during actual song)
        if self._playback_ms >= 0:
            for player in self._midi_all():
                player.update(self._backing_ms(self._playback_ms))
        self._update_mp3()

        # Loop check — jump back to start marker when reaching end marker
        # (no count-in on loop)
        if (self._loop_enabled and self._loop_end_ms is not None
                and self._loop_start_ms is not None
                and self._playback_ms >= self._loop_end_ms):
            for player in self._midi_all():
                player.pause()
            self._playback_ms = self._loop_start_ms
            self._last_tick = time.perf_counter()
            # BEFORE forget_from, which is what spends the verdicts this pass
            # is scored on.
            self._drill_pass()
            if self._matcher:
                # The loop is a fresh pass over ITS OWN bars and nothing
                # else. A full reset here threw away everything played
                # before the loop was switched on, every few seconds.
                self._matcher.forget_from(self._loop_start_ms)
                # The strikes go with the verdicts, or a passage
                # replayed would leave its old bars counted as played.
                self._forget_heard_from(self._loop_start_ms)
            self._feedback.reset()
            for player in self._midi_all():
                player.seek(self._backing_ms(self._loop_start_ms))
            if self._mp3_player is not None and self._mp3_plays():
                self._mp3_player.seek(self._mp3_ms(self._loop_start_ms))
            if self._audio_enabled and self._playing:
                self._reanchor_audio_clock()
            # A moment to get the hand back to the top of the passage. Last,
            # after the backing has been seeked, so holding it holds it where
            # the loop landed.
            self._hold_breath()
            return

        if self._playback_ms >= self._timeline.duration_ms:
            self._playback_ms = self._timeline.duration_ms
            self._playing = False
            self._last_tick = None
            for player in self._midi_all():
                player.pause()
            if self._mp3_player is not None:
                self._mp3_player.pause()
            self._stop_audio()

            if not self._song_completed:
                if (self._audio_enabled
                        and self._matcher is not None
                        and self._progress_tracker is not None
                        and self._song_key):
                    # Audio-scored completion
                    stats = self._matcher.get_statistics()
                    if stats["total"] > 0:
                        weakest = self._matcher.get_weakest_sections()
                        self._is_new_best, self._recommendations = (
                            self._progress_tracker.record_detailed_result(
                                self._song_key, stats,
                                weakest, self._tempo_factor,
                            )
                        )
                        self._weakest_sections = weakest
                        self._song_completed = True
                        # The complete pass, banked HERE. `progress` has
                        # always recorded at this moment; the run history
                        # did not, and a seek back into the song then spent
                        # the very verdicts that made this score.
                        self._finished_stats = dict(stats)
                        self._write_run()
                    # Written whether or not anything scored: a run that
                    # scored nothing is the one most worth reading.
                    self._export_run_log()
                elif not self._audio_enabled:
                    # Auto-scroll (passive) completion
                    self._weakest_sections = []
                    self._song_completed = True

    def handle_event(self, event: pygame.event.Event):
        """Handle input.

        Returns 'menu' to go back, ('select_track', index) when a track was
        picked, else None.
        """
        if event.type == pygame.KEYUP:
            # Key repeat is 300 ms then 40 ms, and a KEYDOWN from a repeat is
            # indistinguishable from a real press. For most keys that is what
            # repeat is FOR; for Shift+S it is a disaster, because the two
            # presses mean different things -- the player's second point was
            # taken, the rate was set, and the repeat 40 ms later opened a new
            # point 1 on top of it. Which is exactly what they saw. Requiring
            # the key to come up is exact where a timeout would be a guess.
            if event.key == pygame.K_s:
                self._sync_key_held = False
            # Coming off a stepping key makes the next press instant again,
            # so two deliberate presses in quick succession both count. Exact
            # where the timer alone would be a guess -- the same reason the
            # sync key above waits for the key to come up.
            if event.key == self._step_key:
                self._step_key = None
            return None
        # The run comparison owns the keyboard and the mouse while it is up,
        # the way the track picker owns the keyboard. It answers False when
        # it is closed, so nothing below it changes.
        if self._stats.handle_event(event):
            return None
        if (event.type == pygame.MOUSEBUTTONDOWN and event.button == 1
                and self._stats_button is not None
                and self._stats_button.collidepoint(event.pos)):
            self._open_stats()
            return None
        # The strip along the bottom is the one thing on this screen the mouse
        # means anything to. It is checked before the keyboard gate below,
        # which returns None for every event that is not a key -- which is why
        # a pointer never reached this screen at all until now.
        # Clicking the sheet goes there. A plain jump and nothing else --
        # the play state is left exactly as it was, the same as a click on
        # the strip, because the two are the same gesture at two sizes.
        if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            # The tuning strip first: it is HUD text drawn OVER everything at
            # the top, so whatever is underneath must not answer for it.
            picked = self._tuning_click(event.pos)
            if picked is not None:
                return picked
            at = self._sheet_ms_at(event.pos)
            if at is not None:
                self.seek(at)
                return None
        if event.type in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEMOTION,
                          pygame.MOUSEBUTTONUP):
            return self._handle_strip_mouse(event)
        if event.type != pygame.KEYDOWN:
            return None

        # While the picker is open it owns the keyboard, so arrow keys move
        # the selection instead of seeking through the song
        if self._track_menu_open:
            return self._handle_track_menu_event(event)

        # A text box is a text box wherever it is asked about: while the help
        # page's search owns the letters, `h` is an h and `o` is an o. The
        # same rule the rename editor needed, and the reason it is here at
        # the top rather than beside the help key -- every letter below this
        # line is a shortcut.
        if self._help_find is not None:
            return self._help_typing(event)
        if (self._show_help
                and (event.key == pygame.K_SLASH or event.unicode == "/")):
            # The character as well as the key, because a slash is Shift+7
            # on a German keyboard and the key code is then whatever the
            # layout happens to send -- the same three-signal lesson as
            # `shift_held`.
            self._help_find = ""
            return None

        if event.key == pygame.K_SPACE:
            self.toggle_play()
        elif event.key == pygame.K_ESCAPE:
            self.stop_audio()
            return "menu"
        elif event.key == pygame.K_LEFT:
            self.seek(self._seek_target_ms(event, -1))
        elif event.key == pygame.K_RIGHT:
            self.seek(self._seek_target_ms(event, +1))
        elif event.key == pygame.K_HOME:
            self.seek(0)
        elif event.key == pygame.K_a:
            if shift_held(event):
                self._reopen_output()
            else:
                self._toggle_audio()
        elif (event.key in (pygame.K_PAGEUP, pygame.K_PAGEDOWN)
              and ctrl_held(event) and self._drill is not None
              and not self._drill.finished):
            # The one thing the ladder could not be told. Tested BEFORE the
            # plain keys, because an `if` chain is read in order -- and those
            # two END the drill by design, which is the right answer for a
            # hand on the speed and the wrong one for "this step is fine".
            self._drill_step(1 if event.key == pygame.K_PAGEUP else -1)
        elif event.key == pygame.K_PAGEDOWN:
            if self._step_key_ready(event.key):
                self.set_tempo_factor(self._tempo_factor - 0.05)
        elif event.key == pygame.K_PAGEUP:
            if self._step_key_ready(event.key):
                self.set_tempo_factor(self._tempo_factor + 0.05)
        elif event.key == pygame.K_i:
            self._set_loop_start(self._playback_ms)
        elif event.key == pygame.K_o:
            self._set_loop_end(self._playback_ms)
        elif event.key == pygame.K_p and shift_held(event):
            # P is the loop; Shift+P drills the loop. Tested first, because
            # a shifted key placed after its unshifted twin is never reached.
            self.drill_current_loop()
        elif event.key == pygame.K_p:
            self._toggle_loop()
        elif event.key == pygame.K_r:
            # The gate every other stepping key has had since the practice
            # speed walked from 100 % to 50 % on one press. R is the most
            # expensive step in the app -- it reloads the song and rebuilds
            # the stretched recording -- so a 40 ms repeat drained out of a
            # stalled frame walks the whole list and builds a copy for a
            # tuning nobody asked for. *"Es springt mit Sh+R und R von ganz
            # vorne nach ganz hinten, wenn ich so kurz tippe wie moeglich."*
            if not self._step_key_ready(event.key):
                return None
            return self._next_tuning(-1 if shift_held(event)
                                     else +1)
        elif (event.key == pygame.K_s and event.mod & pygame.KMOD_ALT
                and not shift_held(event)):
            # Tested before the bare S below, which would otherwise swallow
            # it: an elif chain is read in order, and Alt is neither Ctrl nor
            # Shift.
            self._cycle_sync_source()
        elif (event.key == pygame.K_s and ctrl_held(event)
                and not shift_held(event)):
            self._start_auto_sync()
        elif (event.key == pygame.K_s and not shift_held(event)
                and not ctrl_held(event)):
            self._toggle_sync_block()
        elif event.key == pygame.K_s and shift_held(event):
            if self._sync_key_held:
                return None                    # a repeat, not a second press
            self._sync_key_held = True
            if ctrl_held(event):
                self._clear_sync_rate()
            else:
                self._set_sync_point()
        elif event.key == pygame.K_b:
            # Asked for by the player, and the reason is the order he works
            # in: *"Zuerst uebe ich mit Sh+B und dann spaeter mit B, damit es
            # auch den Background hat."* The part he is learning came second
            # on the keyboard and first in the practice, so the unshifted key
            # is the guide now and the band is shifted.
            if shift_held(event):
                self._toggle_backing()
            else:
                self._toggle_guide_track()
        elif event.key == pygame.K_x:
            self._take_gate_by_hand()
            self.set_noise_gate_db(self._noise_gate_db - 5)
        elif event.key == pygame.K_c and shift_held(event):
            # Tested BEFORE the plain C below, which raises the noise gate:
            # an `elif` chain is read in order, so a shifted key placed after
            # its unshifted twin is never reached at all.
            self._step_chord_level()
        elif event.key == pygame.K_c:
            # C is the key that walked this player's gate to the old ceiling,
            # five decibels at a time, on advice the app kept repeating --
            # see gate_band. set_noise_gate_db is what bounds it.
            self._take_gate_by_hand()
            self.set_noise_gate_db(self._noise_gate_db + 5)
        elif event.key == pygame.K_t:
            if shift_held(event):
                self._cycle_view()
            else:
                self._cycle_theme()
        elif event.key == pygame.K_f:
            self._cycle_fret_limit()
        elif event.key == pygame.K_d:
            if shift_held(event):
                # D writes the log of THIS run; Shift+D shows every run there
                # has been. Both are the record of what happened, which is
                # why they share a letter.
                self._open_stats()
            else:
                self._export_run_log()
        elif event.key == pygame.K_F1:
            self._toggle_string(1)
        elif event.key == pygame.K_F2:
            self._toggle_string(2)
        elif event.key == pygame.K_F3:
            self._toggle_string(3)
        elif event.key == pygame.K_F4:
            self._toggle_string(4)
        elif event.key == pygame.K_F5:
            self._toggle_string(5)
        elif event.key == pygame.K_F6:
            self._toggle_string(6)
        elif event.key == pygame.K_z:
            if shift_held(event):
                self._toggle_steady_pace()
            else:
                self._toggle_vsync()
        elif event.key == pygame.K_q:
            # The only plain letter this screen had left, and it is given to
            # an ARRANGEMENT rather than to a mode of an existing key: `E` is
            # already Skip here, and one key meaning two things depending on
            # where you are is the fault this file has paid for three times.
            return ("simplify", not self._simplified)
        elif event.key == pygame.K_e:
            self._skip_rest()
        elif event.key == pygame.K_v:
            self._toggle_chord_mode()
        elif event.key == pygame.K_j:
            self._toggle_chord_verify()
        elif event.key == pygame.K_g and shift_held(event):
            # The tuner, on the tuning this song is being PLAYED in. Tested
            # BEFORE the plain G, because an `if` chain is read in order and
            # a shifted key placed after its unshifted twin is never reached
            # -- which is how the chord view once shipped inert.
            #
            # G rather than a letter of its own because every single letter
            # on this screen is taken: G is what opens the calibration
            # wizard from the song list -- the app's other "set the guitar
            # up" screen -- and the tuner already takes G as its own way
            # back out.
            return "tuner"
        elif event.key == pygame.K_g:
            self._cycle_timing_window()
        elif event.key == pygame.K_TAB:
            self._open_track_menu()
        elif event.key in (pygame.K_n, pygame.K_m):
            self._nudge_backing(1 if event.key == pygame.K_m else -1, event.mod)
        elif event.key == pygame.K_u:
            if ctrl_held(event):
                self._paste_songsterr_link()
            elif shift_held(event):
                self._choose_mp3_backing()
            else:
                self._toggle_mp3_backing()
        elif event.key in (pygame.K_PLUS, pygame.K_EQUALS, pygame.K_KP_PLUS):
            # Same key, the meaning of the view it is pressed in: on a page
            # there is no scroll speed to set and zoom is what it wants.
            if self._step_key_ready(event.key):
                if self._tab_mode:
                    self._zoom_tab(+1)
                elif self._view == "hybrid":
                    self._size_sheet(+1)
                else:
                    self._adjust_scroll_factor(SCROLL_FACTOR_STEP)
        elif event.key in (pygame.K_MINUS, pygame.K_KP_MINUS):
            if self._step_key_ready(event.key):
                if self._tab_mode:
                    self._zoom_tab(-1)
                elif self._view == "hybrid":
                    self._size_sheet(-1)
                else:
                    self._adjust_scroll_factor(-SCROLL_FACTOR_STEP)
        elif event.key == pygame.K_l:
            self._loop_weakest_section()
        elif event.key == pygame.K_h:
            self._step_help()
        elif event.key == pygame.K_y:
            if shift_held(event):
                self._export_timing_samples()
            else:
                self._show_timing = not self._show_timing
        elif event.key == pygame.K_w and shift_held(event):
            # Tested before the plain W, because an `if` chain is read in
            # order and a shifted key placed after its unshifted twin is
            # never reached -- which is how the chord view once shipped inert.
            self._toggle_take()
        elif event.key == pygame.K_w:
            self._toggle_wait_mode()
        elif event.key == pygame.K_k:
            if shift_held(event):
                self._reset_latency_offset()
            else:
                self._auto_sync_timing()
        elif event.key == pygame.K_COMMA:
            self._adjust_latency_offset(-10.0)
        elif event.key == pygame.K_PERIOD:
            self._adjust_latency_offset(10.0)

        return None

    def render(self, surface: pygame.Surface) -> None:
        """Draw the full playing screen, and anything over the top of it.

        Split in two because the body has three views and three returns, and
        the run comparison has to be drawn LAST in all of them. Three copies
        of one call is how a view quietly ends up without it -- the fault
        this file has already paid for at the strip, the footer and the help.
        """
        # Cleared here and nowhere else: every link on this screen is put
        # back by the drawing that owns it, so a word that stopped being
        # drawn stops being clickable in the same frame.
        self._links.clear()
        # Cleared with the links and for the same reason: a frame that does
        # not DRAW the tuning strip must not leave last frame's rects behind
        # for the mouse to hit.
        self._tuning_hits = []
        self._render_body(surface)
        self._stats.draw(surface)

    def _render_body(self, surface: pygame.Surface) -> None:
        """Draw the song itself, in whichever view is up."""
        t = get_theme()
        layout = self._layout(surface)
        if (self._last_layout is None
                or self._scroll_speed_signature != self._filter_signature()):
            # Needs a layout to know note size and width, and changes the
            # window it was built from — so redo it rather than draw one
            # frame at the stale speed.
            self._recompute_scroll_speed(layout)
            layout = self._layout(surface)
        self._last_layout = layout

        surface.fill(t.bg)
        if self._tab_mode:
            # The same song, the same clock, the same keys -- only drawn as
            # a page instead of a scrolling board. A second SCREEN would be
            # a second copy of the transport, the offsets and the loop, and
            # this project has already paid for four readers of one plan.
            self._draw_tab_page(surface, layout)
            # _draw_hud already puts the score up when the song is over.
            # Calling the overlay here as well drew it unconditionally --
            # it takes no decision of its own -- so the page view showed
            # nothing but the end of the song, every time.
            self._draw_hud(surface, layout)
            if self._show_help:
                self._draw_help_overlay(surface, layout)
            return
        if self._view == "hybrid":
            # The same notes the board draws, in the same colours, on a page
            # that does not move. Nothing here is a second copy of anything:
            # the chord cards, the HUD and the help are the ones the board
            # uses, because they never depended on the scrolling.
            self._draw_sheet(surface, layout)
            self._draw_chord_cards(surface, layout)
            self._draw_hud(surface, layout)
            if self._show_timing:
                self._draw_timing_overlay(surface, layout)
            if self._show_help:
                self._draw_help_overlay(surface, layout)
            if self._track_menu_open:
                self._draw_track_menu(surface)
            return
        self._draw_lanes(surface, layout)
        self._draw_loop_region(surface, layout)
        self._draw_hit_zone(surface, layout)
        # UNDER the notes: the block says "these belong together and this is
        # what it is called", the heads keep saying which string went right.
        if self._chord_marks:
            self._draw_chord_blocks(surface, layout)
        self._draw_notes(surface, layout)
        if self._chord_marks:
            self._draw_chord_names(surface, layout)
        self._draw_chord_cards(surface, layout)
        self._draw_hud(surface, layout)

        if self._show_timing:
            self._draw_timing_overlay(surface, layout)
        if self._show_help:
            self._draw_help_overlay(surface, layout)
        if self._track_menu_open:
            self._draw_track_menu(surface)

    # -- Pure math helpers (testable without display) --

    @property
    def _tab_mode(self) -> bool:
        """Kept as a name because half this file asks the question that way.

        There are three views now, and "the page or not the page" is still a
        real question for the keys that mean something different on paper.
        """
        return self._view == "tab"

    @_tab_mode.setter
    def _tab_mode(self, on: bool) -> None:
        self._set_view("tab" if on else "standard")

    def _cycle_view(self) -> None:
        """Shift+T walks all three, in the order they cost the eye.

        The scrolling board, the sheet that holds still, the engraved page.
        One key rather than three: a view is chosen by looking at it, so what
        it needs is a way to keep pressing until the right one is up.
        """
        self._set_view(VIEWS[(VIEWS.index(self._view) + 1) % len(VIEWS)])

    def _toggle_tab_mode(self) -> None:
        """Straight to the engraved page and straight back."""
        self._set_view("standard" if self._view == "tab" else "tab")

    def _set_view(self, view: str) -> None:
        self._view = view
        if view == "tab" and self._tab_engraving is None and not self._tab_error:
            # Not built here: the note below has to reach the screen first.
            self._tab_due = True
            self._say("Engraving the tab…")
        else:
            self._say(VIEW_NAMES[view])

    def _build_tab_engraving(self) -> None:
        """The one slow thing, on a thread.

        Three pages of a real song is 3.1 s -- the ENGRAVING is fast (0.2 s)
        and the rasterising is not, because SDL cannot draw verovio's output
        and resvg has to. Three seconds in the game loop is a frozen app,
        which this project has already shipped twice.
        """
        self._tab_due = False
        if self._tab_thread is not None and self._tab_thread.is_alive():
            return
        zoom = self._tab_zoom
        width = self._last_layout.screen_w if self._last_layout else 1280

        def report(fraction: float) -> bool:
            self._tab_progress = fraction
            # Stepping the zoom twice should not build the pages of the one
            # nobody wants any more.
            return self._tab_zoom == zoom

        def work() -> None:
            from pickhero.ui.tab_view import Cancelled, TabEngraving
            try:
                built = TabEngraving(self._timeline, zoom, width, report)
            except Cancelled:
                return                        # the zoom moved on; not a fault
            except Exception as exc:
                # Named rather than swallowed: without the engraver or its
                # rasteriser this is the only place the player finds out.
                self._tab_error = f"{type(exc).__name__}: {exc}"
                self._tab_ready = ("error", zoom)
                return
            self._tab_ready = (built, zoom)

        self._tab_progress = 0.0
        self._tab_thread = threading.Thread(target=work, daemon=True)
        self._tab_thread.start()

    def _take_tab_engraving(self) -> None:
        """Swap in a finished engraving, on the main thread.

        The pages are scaled and CONVERTED here rather than on the thread:
        convert() needs the display, and a surface converted anywhere else is
        one the display converts again on every blit.
        """
        ready, zoom = self._tab_ready
        self._tab_ready = (None, -1)
        if zoom != self._tab_zoom:
            return                            # built for a zoom nobody wants
        if ready == "error":
            self._tab_engraving = None
            self._say(f"The tab view needs the engraver — {self._tab_error}")
            return
        self._tab_engraving = ready
        if self._last_layout is not None:
            from pickhero.ui.tab_view import fit
            for page in ready.pages:
                fit(page, self._last_layout.screen_w)
        placed, written = ready.found()
        if placed < written:
            self._say(f"Engraved {placed} of {written} notes")

    def _zoom_tab(self, step: int) -> None:
        from pickhero.ui.tab_view import ZOOM_STEPS
        wanted = max(0, min(len(ZOOM_STEPS) - 1, self._tab_zoom + step))
        if wanted == self._tab_zoom:
            self._say("Already at the "
                      f"{'closest' if step > 0 else 'widest'} zoom")
            return
        self._tab_zoom = wanted
        self._tab_engraving = None
        self._tab_due = True
        self._say(f"Zoom {wanted + 1} of {len(ZOOM_STEPS)} — engraving…")

    def written_tuning(self) -> dict[int, int]:
        """The tuning the tab was WRITTEN in, whatever it is played in."""
        return {s: v - self._transpose
                for s, v in self._timeline.metadata.tuning.items()}

    def tuning_choices(self) -> list[tuple[str, int]]:
        """The tunings this song can be played in without moving a fret."""
        from pickhero.audio.note_utils import reachable_tunings
        return reachable_tunings(self.written_tuning())

    def _tuning_order(self) -> tuple[list[tuple[str, int]], int]:
        """The tunings this song steps through, lowest first, and where we
        are in them. One helper, so the line that ADVERTISES the key and the
        key itself can never name different tunings."""
        order = sorted(self.tuning_choices(), key=lambda pair: pair[1])
        here = next((i for i, (_, shift) in enumerate(order)
                     if shift == self._transpose), None)
        if here is None:
            here = next((i for i, (_, shift) in enumerate(order)
                         if shift == 0), 0)
        return order, here

    def tuning_step_label(self) -> str:
        """What R and Shift+R will do next, named rather than discovered.

        A key that walks a list nobody can see is a key you press to find out
        where it went -- and this one reloads the song and rebuilds the
        stretched recording, so finding out costs seconds. An end of the list
        says so instead of naming a tuning.
        """
        order, here = self._tuning_order()
        if len(order) < 2:
            return ""
        up = order[here + 1][0] if here + 1 < len(order) else "—"
        down = order[here - 1][0] if here > 0 else "—"
        return f"R \u2192 {up}    Shift+R \u2192 {down}"

    def _choose_tuning(self, shift: int):
        """Play the song at this transpose, named on screen. One answer for
        the key and for the mouse, so a click and a press cannot come to mean
        different things."""
        order, _here = self._tuning_order()
        name = next((n for n, s in order if s == shift), None)
        if name is None or shift == self._transpose:
            return None
        self._say(f"Playing in {name}"
                  + (f" — the recording moves {shift:+d} semitones with you"
                     if shift else " — as written"))
        return ("transpose", shift)

    def _tuning_click(self, pos) -> tuple[str, int] | None:
        """A click on the tuning strip, or None if it landed elsewhere."""
        for rect, shift in self._tuning_hits:
            if rect.collidepoint(pos):
                return self._choose_tuning(shift)
        return None

    def _next_tuning(self, step: int):
        """Play the same shapes on a differently tuned guitar (R).

        A player thinks in tunings, not in semitones, so this steps through
        the tunings the song can actually be played in -- the ones a uniform
        shift away, which are the ones where every fret number still holds.
        A tuning of a different SHAPE cannot be reached this way at all, and
        for such a song there is nothing to step through.

        It does NOT wrap. Ordered by pitch, the two ends are five semitones
        apart, so wrapping turns one press at the top of the list into a jump
        to the bottom of it -- a whole recording rebuilt for a tuning nobody
        asked for. R means higher and Shift+R means lower, all the way, and
        the end of the list is a sentence rather than a surprise.
        """
        order, here = self._tuning_order()
        if len(order) < 2:
            self._say("This tuning cannot be swapped without moving the frets")
            return None
        wanted = here + step
        if not 0 <= wanted < len(order):
            self._say(f"Already the {'highest' if step > 0 else 'lowest'} "
                      f"tuning this song can be played in ({order[here][0]})")
            return None
        return self._choose_tuning(order[wanted][1])

    def _tab_offset_for(self, page, row: int, page_h: float,
                        view_h: float) -> int:
        """Where to scroll the page so the row being played is the TOP one.

        The rule used to be "hold still while the current row is anywhere on
        screen, then move" -- which sounds right and did the opposite of what
        it was for. With a window two rows tall it showed rows in PAIRS: the
        playhead was in the top row for one row and in the bottom row for the
        next, so half the song was played with no sight of what was coming.
        Measured on Thunder before this was changed: OBEN, unten, OBEN, unten,
        every row, all the way down the page.

        The row IS the state now. The offset follows from which row is being
        played, so it holds by itself while the playhead crosses a row and
        steps exactly one row when it leaves -- and the row after the one in
        the hand is always the one underneath it.
        """
        top, _ = page.row_window(row, TAB_SYSTEMS_SHOWN)
        limit = max(0.0, page_h - view_h)
        target = max(0.0, min(limit, top * page_h))
        return int(self._glide_to(target))

    def _glide_to(self, target: float) -> float:
        """The page sliding up to `target`, rather than arriving there.

        A step is the cheapest thing to draw and the hardest thing to
        follow: the eye has no idea whether the page went up by one row or
        three, so it has to re-find the playhead every time. A quarter of a
        second of movement carries the eye with it and costs one page turn's
        worth of motion every four seconds -- which is not the continuous
        scrolling this view exists to avoid.

        Eased at both ends (`3t^2 - 2t^3`), because a slide that starts and
        stops abruptly reads as a jump with extra steps.

        A LONG move is not a page turn and is not glided: seeking half a
        song would otherwise crawl across the page for a quarter of a second
        while the music is already somewhere else.
        """
        (self._tab_scroll, self._tab_glide_from, self._tab_glide_to,
         self._tab_glide_at) = _glide_step(
            target, self._tab_scroll, self._tab_glide_from,
            self._tab_glide_to, self._tab_glide_at, time.monotonic(),
            TAB_GLIDE_SNAP_PX)
        return self._tab_scroll

    def _slide_sheet(self, target: float, snap_px: float) -> float:
        """The same slide, for the sheet -- and its own four numbers.

        Two views glide at once (switching between them must not make the
        other jump), so the state cannot be shared. The ARITHMETIC is, which
        is the half that could disagree.

        The snap distance is passed in rather than fixed: a row of the sheet
        is whatever the head size makes it, so "a move too long to be a page
        turn" has to be measured in rows, not in pixels.
        """
        (self._sheet_scroll, self._sheet_glide_from, self._sheet_glide_to,
         self._sheet_glide_at) = _glide_step(
            target, self._sheet_scroll, self._sheet_glide_from,
            self._sheet_glide_to, self._sheet_glide_at, time.monotonic(),
            snap_px)
        return self._sheet_scroll

    # -- The hybrid view: the board's notes on a page that holds still ----

    def _sheet_strip(self) -> float:
        """How tall a row's top strip is: bar numbers, or names as well.

        One answer, because the size of the head is derived from it and the
        drawing places the names in it -- two readings of this would put the
        chord names half over the top string.
        """
        return (sheet.CHORD_STRIP if self._chord_marks and self._chord_names
                else sheet.NUMBER_STRIP)

    def _sheet_head_px(self, room: int) -> float:
        """How big a note head is drawn here, and so how much room it needs.

        One number decides both, which is the point: on the scrolling board
        the only way to part two notes was to make everything move faster,
        and here it is the head size and nothing else. Starting from the room
        there actually is, so two rows fit on any window before anybody
        touches +/-.
        """
        return max(sheet.MIN_HEAD_PX,
                   sheet.head_for_room(float(room), strip=self._sheet_strip())
                   * sheet.ZOOM_STEPS[self._sheet_zoom])

    def _sheet_layout(self, width: int, head_px: float) -> list:
        """The song as rows, laid out once per song, size and filter.

        `head_px` is how TALL a head may be -- the vertical room, which is
        what +/- moves. How WIDE it is drawn is a different question with a
        different answer (`sheet.head_width_for`), because the thing that
        decides it is the music rather than the window: a bar holding one
        sixteenth needs sixteen minimum gaps of width whatever the screen
        is, so on a dense song a square head puts one bar on a line.

        Never per frame: this walks every bar of the song twice. A loop that
        looks cheap until it runs sixty times a second is the fault this
        display has had to fix three times.
        """
        key = (width, round(head_px, 1), self._filter_signature(),
               id(self._timeline))
        if key != self._sheet_key:
            notes = [n for n in self._timeline.notes
                     if self._note_passes_filter(n)]
            units = sheet.bar_units(self._timeline,
                                    passes=self._note_passes_filter)
            wide = sheet.head_width_for(units, float(width), head_px)
            self._sheet_head_w = wide
            self._sheet_rows = sheet.lay_out(
                self._timeline, float(width), wide,
                passes=self._note_passes_filter)
            # Where each slide, hammer-on and pull-off is GOING. Over the
            # whole song rather than the row, because the note a technique
            # points at is regularly the first one of the next row -- and
            # built here rather than per frame, because it walks every note.
            self._sheet_next = self._next_on_string(notes)
            self._sheet_key = key
        return self._sheet_rows

    def _size_sheet(self, step: int) -> None:
        """+/- in the hybrid view: bigger notes, fewer bars in sight."""
        wanted = max(0, min(len(sheet.ZOOM_STEPS) - 1,
                            self._sheet_zoom + step))
        if wanted == self._sheet_zoom:
            self._say("Sheet notes — that is as "
                      + ("big" if step > 0 else "small") + " as they go")
            return
        self._sheet_zoom = wanted
        # Laid out again at the new size, on the next frame that draws.
        self._sheet_key = ()
        self._say(f"Sheet notes {sheet.ZOOM_STEPS[wanted]:.2f}x — "
                  "bigger notes mean fewer bars on a row")

    def _draw_sheet(self, surface: pygame.Surface, layout: _Layout) -> None:
        """Two rows of music that do not move, and a playhead that does.

        The whole reason this view exists: with no hit line, a note's x owes
        nothing to the clock, so it can have the room it needs to be read at
        no cost in speed -- because there is no speed. What moves is the
        playhead, quickly through a sparse bar and slowly through a dense
        one, exactly as an engraved score has always been read.
        """
        t = get_theme()
        w, _ = surface.get_size()
        top, room = self._tab_room(layout)
        head = self._sheet_head_px(room)
        pad = self._sheet_pad(w)
        content_w = max(1, w - 2 * pad)
        rows = self._sheet_layout(content_w, head)
        if not rows:
            return

        current = sheet.row_at(rows, self._playback_ms)
        strip = self._sheet_strip()
        pitch = sheet.row_height(head, strip) + sheet.ROW_GAP
        # The row being played is the TOP one, so the row after it is always
        # underneath -- the page view had to learn this the hard way, where
        # "hold while it is anywhere on screen" showed rows in pairs and half
        # the song was played with no sight of what was coming.
        scroll = self._slide_sheet(current * pitch,
                                      SHEET_SNAP_ROWS * pitch)

        was = surface.get_clip()
        surface.set_clip(pygame.Rect(0, top, w, room))
        showing = sheet.rows_that_fit(room, head, self._sheet_strip()) + 1
        # What a click has to be read against. Kept from the frame that was
        # DRAWN rather than worked out again in the handler: `scroll` comes
        # out of the glide, and asking it a second time would step it.
        self._sheet_hit = (int(top), int(room), pad, pitch, scroll,
                           current, showing, rows)
        for index in range(current, min(len(rows), current + showing)):
            self._draw_sheet_row(surface, rows[index], pad,
                                 top + index * pitch - scroll, head,
                                 content_w, index == current, strip)
        self._draw_lead_in(surface, rows, current, pad,
                           top - scroll, pitch, head, strip)
        surface.set_clip(was)

        # Nothing is written across the top of the music. What the view is
        # and what +/- does to it are in the footer, beside the keys that do
        # them; a caption over the staff is a caption you read once.
        #
        # A crowded row is the exception, because it is the one thing the
        # layout could not do and the player would otherwise blame on his
        # eyes: some heads in this bar really are touching.
        if any(rows[i].crowded
               for i in range(current, min(len(rows), current + showing))):
            warn = _get_font("arial", 16).render(
                "this bar is too dense to part at this size — press -",
                True, t.feedback_close)
            surface.blit(warn, (w // 2 - warn.get_width() // 2, int(top) - 22))

    @staticmethod
    def _sheet_pad(screen_w: int) -> int:
        """The sheet's left and right margin, in pixels.

        A fraction of the width rather than a fixed number, because a
        margin is about the DISTANCE THE EYE TRAVELS and that is measured in
        centimetres on a real screen -- 24 px is comfortable on a laptop and
        a hairline on a desk monitor. Never below what it used to be, so no
        screen gets a narrower margin than before.

        Horizontal only, so it cannot feed back into the layout the way the
        footer once did: the pad changes how many bars fit on a row, and the
        row HEIGHT -- which is what decides the head size -- is untouched.
        """
        return max(SHEET_SIDE_PAD, int(screen_w * SHEET_SIDE_PAD_FRACTION))

    def _draw_sheet_row(self, surface: pygame.Surface, row, x0: int,
                        y: float, head: float, content_w: int,
                        active: bool, strip: float = sheet.NUMBER_STRIP
                        ) -> None:
        """One line of music: lanes, bar lines and numbers, notes, playhead."""
        t = get_theme()
        lane_h = sheet.LANE_HEADS * head
        lanes_top = y + strip
        band_h = 6 * lane_h

        # ONE board, not six bands. Alternating lanes are what made the old
        # scrolling display read as a table of rows rather than a fretboard,
        # and drawing them here brought that fault back AND left the strings
        # out altogether -- the player saw the bands and no strings at all.
        pygame.draw.rect(surface, t.lane_bg_even,
                         (x0, int(lanes_top), content_w, int(band_h)))
        # The strings, down the middle of each lane, thicker AND warmer
        # towards the low E -- the same two cues the scrolling board uses,
        # and the reason a lane can be told apart without reading anything.
        # A wound string is a dark core with a lighter highlight on top,
        # which is what makes it read as round rather than as a thick line.
        for i, width in enumerate(sheet.string_widths(lane_h)):
            sy = int(lanes_top + (i + 0.5) * lane_h)
            tint = WOUND_TINT if i >= 6 - WOUND_STRINGS else PLAIN_TINT
            # Brighter than the scrolling board's, and deliberately so. There
            # the lanes are half as tall and full of moving notes, so a dim
            # string is enough; here a row is taller, emptier and still, and
            # the strings carry the picture between one note and the next.
            # Measured off the first screenshot of this view: the top three
            # came out at (93, 95, 99) on a (26, 23, 22) board.
            pygame.draw.line(surface, dimmed(tint, SHEET_STRING_CORE),
                             (x0, sy), (x0 + content_w, sy), width)
            lift = max(1, width // 3)
            pygame.draw.line(surface, tint, (x0, sy - lift),
                             (x0 + content_w, sy - lift), lift)
        # Edges deliberately darker than the strings: drawn in the string
        # colour they read as a seventh string and a zeroth one.
        edge = dimmed(t.lane_line, 0.45)
        for edge_y in (lanes_top, lanes_top + band_h):
            pygame.draw.line(surface, edge, (x0, int(edge_y)),
                             (x0 + content_w, int(edge_y)), 2)
        self._draw_sheet_loop(surface, row, x0, lanes_top, band_h, content_w)

        # Bar lines and their numbers. A sheet with no bar numbers is a sheet
        # you cannot talk about -- "the run in bar 34" is how a player finds
        # the passage again, and how a loop gets set.
        number_font = _get_font("arial", 13)
        for step, bar_x in enumerate(row.bar_lines):
            x = int(x0 + bar_x)
            pygame.draw.line(surface, t.lane_line, (x, int(lanes_top)),
                             (x, int(lanes_top + band_h)), 1)
            number = number_font.render(str(row.first_bar + step + 1), True,
                                        t.hud_text)
            surface.blit(number, (x + 3, int(y + 2)))
        pygame.draw.line(surface, t.lane_line, (x0 + content_w, int(lanes_top)),
                         (x0 + content_w, int(lanes_top + band_h)), 1)

        if self._chord_marks:
            self._draw_sheet_chords(surface, row, x0, y, lanes_top, lane_h)

        # Every head first, every number second -- the same two passes the
        # board needs, and for the same reason: a head drawn after its
        # neighbour's number covers it, and in a fast run that is every
        # number but the last.
        marks = []
        for placed in row.notes:
            note = placed.note
            base = (OPEN_STRING_COLOR if note.fret == 0 and not note.dead
                    else STRING_COLORS.get(note.string, (180, 180, 180)))
            colour = self._sheet_note_colour(note, base)
            cy = lanes_top + (note.string - 0.5) * lane_h
            surface.blit(
                _head_surface(max(1, int(placed.width)), max(1, int(head)),
                              colour, t.note_border),
                (int(x0 + placed.x), int(cy - head / 2)))
            marks.append((note, x0 + placed.x, cy, placed.width, base))

        # Every marking OVER every head, the same two passes the board needs
        # and for the same reason: a head drawn after its neighbour's mark
        # covers it, and in a fast run that is every mark but the last.
        radius = head / 2
        for note, x, cy, width, base in marks:
            following = self._sheet_next.get((note.timestamp_ms, note.string))
            target_x = None
            if following is not None:
                # x_at clamps to the row, so a note that belongs to the next
                # row lands on this row's right edge -- which is what a
                # technique running off the end of a line should look like.
                target_x = x0 + row.x_at(following.timestamp_ms)
            # Nothing on the sheet is dimmed, marks included: the row behind
            # the playhead is the record of the run, and a badge that fades
            # once it is played takes half that record away.
            if note.slide_to_next or note.slide_in or note.slide_out:
                self._draw_slide(surface, note, x, cy, head, width,
                                 following, target_x, base, False)
            if (note.hammer_to_next and following is not None
                    and target_x is not None):
                self._draw_legato(surface, note, x, cy, head, width,
                                  following, target_x, base, False)
            if note.bend:
                self._draw_bend(surface, note, x, cy, head, width, base, False)
            # "PM" over the note that opens a muted run, unless that note is
            # already wearing a technique badge -- two discs in one place
            # read as neither, and which pitch the note does is the more
            # urgent of the two.
            badged = bool(note.bend or note.slide_to_next or note.slide_in
                          or note.slide_out)
            if ((note.timestamp_ms, note.string) in self._palm_mute_starts
                    and not badged):
                self._draw_badge(surface, "PM", x + width,
                                 self._badge_y(cy, head, head / 2), head,
                                 base, False)

        # Sized and centred on the head's own WIDTH, which is no longer its
        # height: a digit centred at x + head/2 would sit outside a narrow
        # head, and one sized for the height would not fit in it.
        #
        # The ROW's head width, never the row's narrowest note. The standing
        # rule is that a number may not be one size on one note and another
        # on the one beside it -- a size that varied inside a line would read
        # as emphasis the music never asked for. A row that is one bar too
        # dense to part at the song's size has a size of its own, and it
        # changes at the line break; see `sheet.lay_out`. Every other row is
        # the song's, so on almost every song this is the one number it has
        # always been.
        fret_font = self._fret_font(
            (row.head or self._sheet_head_w) / 2, radius, self._fret_digits)
        for note, x, cy, width, _base in marks:
            text = "X" if note.dead else str(note.fret)
            drawn = fret_font.render(text, True, t.note_text)
            if drawn.get_width() > width:
                continue
            tx = int(x + width / 2) - drawn.get_width() // 2
            ty = int(cy) - drawn.get_height() // 2
            outline = fret_font.render(text, True, (0, 0, 0))
            for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                surface.blit(outline, (tx + dx, ty + dy))
            surface.blit(drawn, (tx, ty))

        if active:
            # Its own colour and the full height of the row, the two things
            # the page view had to be told twice: a thin mark takes hunting
            # for, and one run down both rows says nothing about which row
            # the hand is on.
            x = int(x0 + row.x_at(self._playback_ms))
            pygame.draw.line(surface, t.tab_playhead, (x, int(y)),
                             (x, int(lanes_top + band_h)), TAB_PLAYHEAD_PX)
            # Only on the row being played: six letters on every row would
            # be a column of labelling down the page, and the question they
            # answer is about the hand, which is on one row at a time.
            self._draw_nut(surface, x, lanes_top, lane_h)

    def _draw_lead_in(self, surface: pygame.Surface, rows, current: int,
                      pad: int, top: float, pitch: float, head: float,
                      strip: float) -> None:
        """The second playhead, running in on the row that is coming next.

        *"Bei langen Tönen schaue ich bereits nach links, verpasse dann aber
        oft um 150 ms den ersten Ton."*

        The eye moves to the next row before the music does, and until now
        there was nothing there to read -- so the entry was guessed, and a
        guess is late. This runs in from the screen's edge through the left
        margin and reaches the row's first note at the moment the music
        does. The margin, which exists so the eye does not have to travel to
        the very edge, turns out to be exactly the runway this needs.

        Drawn INSIDE the rows' clip, so it cannot appear over the HUD; and
        quieter than the real playhead, because it is not where the music
        is.
        """
        following = current + 1
        if following >= len(rows):
            return                  # the last row has nothing after it
        row = rows[following]
        # The row's own first anchor, not the pad: a row whose first bar
        # starts with a rest has its first note further in, and THAT is the
        # moment being led to.
        target = pad + row.x_at(row.start_ms)
        x = lead_in_x(self._playback_ms, row.start_ms, target)
        if x is None:
            return
        t = get_theme()
        y = top + following * pitch
        lanes_top = y + strip
        band_h = 6 * sheet.LANE_HEADS * head
        # How far along the runway it is, from the same numbers that placed
        # it -- so the brightness and the position can never disagree.
        share = 1.0 if target <= 0 else max(0.0, min(1.0, x / target))
        glow = LEAD_IN_DIM_START + (LEAD_IN_DIM - LEAD_IN_DIM_START) * share
        pygame.draw.line(surface, dimmed(t.tab_playhead, glow),
                         (int(x), int(y)), (int(x), int(lanes_top + band_h)),
                         max(2, TAB_PLAYHEAD_PX - 2))

    def _draw_nut(self, surface: pygame.Surface, x: float,
                  lanes_top: float, lane_h: float) -> None:
        """The open-string names, on the playhead, one per string.

        The tuning does not change while a song runs, so this is the one
        thing on screen that can be read without watching it -- which is
        what makes it useful for the question it answers: *"bin ich auf
        Saite D oder G?"*

        Drawn over the music and see-through, because the notes underneath
        are the ones being played. A label that hid them would cost more
        than it gives.
        """
        letters = nut_letters(self._timeline.metadata.tuning)
        if len(letters) != 6 or lane_h <= 0:
            return
        t = get_theme()
        radius = max(7, int(NUT_RADIUS_FRACTION * lane_h))
        disc = _nut_disc(radius, t.lane_bg_even, t.hud_text)
        font = _get_font("arial", max(10, int(radius * 1.1)), bold=True)
        left = int(x) - radius - 1
        for i, letter in enumerate(letters):
            cy = int(lanes_top + (i + 0.5) * lane_h)
            surface.blit(disc, (left, cy - radius - 1))
            drawn = font.render(letter, True, t.hud_text)
            surface.blit(drawn, (int(x) - drawn.get_width() // 2,
                                 cy - drawn.get_height() // 2))

    def _drained(self, note, colour: tuple[int, int, int]):
        """The verdict's colour, drained where nothing actually checked it.

        *"Kannst du Dinge, die du nicht bewerten kannst grau machen? Es ist
        ok, wenn du sie vorerst als gueltig zaehlst ... aber ich wuerde gerne
        sehen, was du eigentlich nicht beurteilen konntest."* So the verdict
        keeps its hue and loses its conviction: a drained green is a chord
        string credited to a strum nobody could confirm, a drained red is a
        note whose window held a strike the detector could make nothing of.
        Both still count exactly as they did.

        One implementation for all three views. Three readers of this
        question would be three answers to it, which is the fault this
        project has paid for at the repeats, the transpose and the keys.
        """
        if self._matcher is not None and self._matcher.unreliable(note):
            return unsure(colour)
        return colour

    def _sheet_note_colour(self, note, base: tuple[int, int, int]):
        """A note's colour on the sheet. Nothing here is dimmed.

        The scrolling board dims a note the moment it is done with, because
        a note behind the hit line is in the way of the ones still coming.
        A sheet has no such moment: the row behind the playhead is the
        RECORD of how the run just went, and it is the one thing this view
        offers that a scrolling one never can. "Lass sie einfach in der
        Farbe der Bewertung stehen ohne abdunkeln."

        So a judged note wears its verdict at full strength and keeps it,
        and an unjudged one stays its own string's colour whether the
        playhead has passed it or not -- the playhead already says where
        the music is, and greying half the row to say it again cost the
        colours that mean something.
        """
        if self._audio_enabled and self._matcher is not None:
            name = _TAB_VERDICT_COLOURS.get(self._matcher.get_note_state(note))
            if name is not None:
                return self._drained(note, getattr(get_theme(), name))
        return base

    def sheet_chord_names(self, row, x0: int, width_of) -> list[tuple[int, str]]:
        """(x, label) for the chord names one row shows, left to right.

        Three rules, and each of them came from looking at the thing:

        - **Only where the chord CHANGES**, from the list built once per song
          -- the same list the scrolling board draws from, so the two views
          can never name a chord differently. The first build named every
          group, which on a song that strums sixteenths is twenty-four names
          across one row, each over the note heads.
        - **Plus the chord in force at the row's left edge.** A row whose
          chord started on the row above would otherwise sit in front of you
          for four seconds saying nothing. The scrolling board never needed
          this, because there the change itself scrolls past.
        - **Never one that would land on the one before it.** Measured on the
          player's own screenshot: three changes inside a bar came out as
          "DadA/EF#", which is worth less than one name.

        `width_of` measures a label, so the rule can be tested without a font
        and the drawing cannot use different widths from the decision.
        """
        at: dict[int, list] = {}
        for placed in row.notes:
            at.setdefault(int(round(placed.note.timestamp_ms)),
                          []).append(placed)
        moments = sorted(at)
        if not moments:
            return []
        changes = {int(round(when)): label for when, label in self._chord_names
                   if row.start_ms <= when < row.end_ms}
        if not any(when <= moments[0] for when in changes):
            carried = [label for when, label in self._chord_names
                       if when < row.start_ms]
            if carried:
                changes[moments[0]] = carried[-1]

        out: list[tuple[int, str]] = []
        written_to = 0
        for when in moments:
            label = changes.get(when)
            if label is None or len(at[when]) < 2:
                continue
            x = int(x0 + min(p.x for p in at[when]))
            if x < written_to:
                continue
            written_to = x + width_of(label) + SHEET_NAME_GAP
            out.append((x, label))
        return out

    def _draw_sheet_loop(self, surface: pygame.Surface, row, x0: int,
                         lanes_top: float, band_h: float,
                         content_w: int) -> None:
        """The looped stretch, shaded across the rows it covers.

        A loop silently repeating eight bars is the fret-filter trap in
        another costume: nothing else on the sheet would say why the
        playhead keeps going back. Drawn OVER the board and under the notes,
        so it reads as ground rather than as something played.
        """
        start, end = self._loop_start_ms, self._loop_end_ms
        if start is None and end is None:
            return
        t = get_theme()
        marker = (t.loop_marker if self._loop_enabled
                  else t.loop_marker_disabled)
        region = (t.loop_region if self._loop_enabled
                  else t.loop_region_disabled)
        if start is not None and end is not None:
            # Only the part of it that is on THIS row. x_at clamps, so a loop
            # that starts before the row shades from its left edge and one
            # that ends after it shades to the right -- which is what a
            # stretch running across a line break looks like.
            if end > row.start_ms and start < row.end_ms:
                left = int(x0 + row.x_at(start))
                right = int(x0 + row.x_at(end))
                if right > left:
                    band = pygame.Surface((right - left, int(band_h)),
                                          pygame.SRCALPHA)
                    band.fill(region)
                    surface.blit(band, (left, int(lanes_top)))
        for when in (start, end):
            if when is None or not row.holds(when):
                continue
            x = int(x0 + row.x_at(when))
            pygame.draw.line(surface, marker, (x, int(lanes_top)),
                             (x, int(lanes_top + band_h)), 3)

    def _draw_sheet_chords(self, surface: pygame.Surface, row, x0: int,
                           y: float, lanes_top: float,
                           lane_h: float) -> None:
        """The chord blocks and their names, on the sheet.

        Always drawn, like the board's. The grip CARDS need nothing from this
        view -- they are drawn by the
        board's own method, because "which grip is the hand on" never
        depended on the scrolling. Only the block and the name have to be
        told where the notes ended up.
        """
        t = get_theme()
        strip = lanes_top - y
        # As big as the staff allows, but never taller than the strip it is
        # drawn in -- the bar number lives at the top of that strip, and a
        # name sized off the lane alone sat straight on top of it.
        name_font = _get_font(
            "arial", max(14, min(int(lane_h * 0.62), int(strip) - 20)), True)

        groups: dict[int, list] = {}
        for placed in row.notes:
            groups.setdefault(int(round(placed.note.timestamp_ms)),
                              []).append(placed)
        for when in sorted(groups):
            group = groups[when]
            if len(group) < 2:
                continue
            if self._chord_shape_at.get(when) is None:
                continue
            strings = [p.note.string for p in group]
            left = min(p.x for p in group)
            right = max(p.x + p.width for p in group)
            rect = pygame.Rect(
                int(x0 + left), int(lanes_top + (min(strings) - 1) * lane_h),
                max(1, int(right - left)),
                max(1, int((max(strings) - min(strings) + 1) * lane_h)))
            surface.blit(
                _chord_block_surface(rect.width, rect.height,
                                     self._chord_block_colour(
                                         [p.note for p in group])),
                rect.topleft)

        # Sat on the floor of the strip, just above the staff, so the bar
        # number keeps the ceiling. Outlined like every other pale mark on
        # this screen: it sits over whatever happens to be behind it.
        for nx, label in self.sheet_chord_names(
                row, x0, lambda text: name_font.size(text)[0]):
            drawn = name_font.render(label, True, t.hud_text)
            shadow = name_font.render(label, True, (0, 0, 0))
            ny = int(lanes_top) - drawn.get_height() - 2
            for dx, dy in ((-2, 0), (2, 0), (0, -2), (0, 2)):
                surface.blit(shadow, (nx + dx, ny + dy))
            surface.blit(drawn, (nx, ny))

    def _draw_tab_page(self, surface: pygame.Surface, layout: _Layout) -> None:
        """The engraved page, the playhead, and how each note went."""
        from pickhero.ui.tab_view import fit
        t = get_theme()
        font = _get_font("arial", 18)
        w, h = surface.get_size()
        if self._tab_engraving is None:
            # The percentage is not decoration: this is seconds of work with
            # nothing on screen, which is indistinguishable from a dead key.
            message = (self._tab_error and
                       f"The tab view needs the engraver — {self._tab_error}"
                       or f"Engraving the tab… {self._tab_progress * 100:.0f} %")
            text = font.render(message, True, t.hud_text)
            surface.blit(text, (w // 2 - text.get_width() // 2, h // 2))
            return

        engraving = self._tab_engraving
        spot = engraving.at_ms(self._playback_ms)
        page = engraving.pages[spot[0] if spot else 0]
        # The page is as wide as the window allows, and scrolls vertically so
        # the playhead stays in view rather than the player hunting for it.
        top_margin, room = self._tab_room(self._layout(surface))
        fitted = fit(page, w)
        page_h = fitted.get_height()
        # TWO rows of music, not as many as fit. The page filled the window,
        # and the HUD -- which is text with no ground of its own -- was then
        # printed straight over the staff, which is what the player's
        # screenshot showed. Two rows is what a reader is actually using:
        # the one being played and the one coming. Everything else was paying
        # for itself in the only currency the corners had left.
        # The ROW the playhead is in, never the note's own height. A note's y
        # on a tab staff is the string it is written on, so following that
        # moved the page up and down by the string spacing on every note of
        # an arpeggio -- a centimetre, once a second, which is what the
        # player reported.
        row = page.system_index(spot[2] if spot else 0.0)
        _, window_h = page.row_window(row, TAB_SYSTEMS_SHOWN)
        view_h = max(1, min(room, int(window_h * page_h)))
        # Centred in what is left, so the space it gives back is shared
        # between the block at the top and the lines along the bottom rather
        # than all landing in one place.
        view_top = top_margin + (room - view_h) // 2
        offset = self._tab_offset_for(page, row, page_h, view_h)
        surface.blit(fitted, (0, view_top), (0, offset, w, view_h))

        if spot is not None:
            x = int(spot[1] * fitted.get_width())
            # The height of the ROW being played, not of the whole picture.
            # Fitted to the staff alone it was a short mark that took
            # hunting for; run down both rows it said nothing about which of
            # them the hand is on, which is the one thing a page view has to
            # answer and a scrolling one never has to ask.
            #
            # Its own colour, not the hit zone's. The scrolling board is
            # dark and takes a white line; this page is PAPER, and white on
            # paper is the one thing on screen that cannot be found. Blue
            # reads on the paper and on the dark surround either side of it.
            row_top, row_h = page.row_window(row, 1)
            y0 = int(row_top * page_h) - offset + view_top
            y1 = int((row_top + row_h) * page_h) - offset + view_top
            pygame.draw.line(surface, t.tab_playhead,
                             (x, max(view_top, y0)),
                             (x, min(view_top + view_h, y1)),
                             TAB_PLAYHEAD_PX)

        # How each note went, as a dot under its fret number. The page is a
        # picture and cannot be re-coloured, so the verdict is drawn ON it.
        if self._matcher is not None and page.placed:
            # Only the notes on screen. A page holds most of a song, and
            # walking all of them every frame cost 12.4 ms against a 16.7 ms
            # budget -- the loop-over-the-whole-song fault, for the fifth
            # time. page.placed is sorted by y, so this is two bisects.
            first = bisect.bisect_left(page.placed, (offset / page_h,))
            last = bisect.bisect_right(
                page.placed, ((offset + view_h) / page_h, 2.0, 1 << 30))
            notes = self._timeline.notes
            for y, x, position in page.placed[first:last]:
                colour = _TAB_VERDICT_COLOURS.get(
                    self._matcher.get_note_state(notes[position]))
                if colour is None:
                    continue
                pygame.draw.circle(
                    surface, getattr(t, colour),
                    (int(x * fitted.get_width()),
                     int(y * page_h) - offset + view_top + 13), 4)

        # No caption over the staff. Which page of how many rides in the
        # footer's +/- entry, beside the key that turns them.
        self._tab_pages = (page.number, len(engraving.pages))

    def _layout(self, surface: pygame.Surface) -> _Layout:
        """Compute layout from current surface dimensions."""
        w, h = surface.get_size()
        # Kept for the run log: these frame times are mostly fill and blit,
        # so they scale with the pixels, and a frame figure without the size
        # it was measured at cannot be compared with another machine's.
        self._frame_size = (w, h)
        # The strip along the bottom takes its band out of the music, and it
        # takes a CONSTANT one. Measuring it off the footer would put the
        # board's note height downstream of the footer's height -- and the
        # footer carries "N s ahead", which comes out of the note height. That
        # circle is the 44.4 -> 44.5 px loop this project has already caught
        # once; a constant cannot close it.
        lane_area = h - LANE_TOP_MARGIN - LANE_BOTTOM_MARGIN - strip.STRIP_BAND
        # Compact fretboard band, centred in the available area, instead of
        # six lanes stretched over the whole window
        lane_height = min(lane_area / 6, h * MAX_LANE_HEIGHT_FRACTION)
        lane_top = LANE_TOP_MARGIN + max(0.0, lane_area - 6 * lane_height) / 2
        note_h = lane_height * NOTE_HEIGHT_FRACTION
        hit_zone_x = w * self._hit_zone_fraction
        usable_width = w - hit_zone_x
        pixels_per_ms = usable_width / self._visible_window_ms if self._visible_window_ms > 0 else 1.0
        return _Layout(
            screen_w=w,
            screen_h=h,
            lane_height=lane_height,
            note_h=note_h,
            hit_zone_x=hit_zone_x,
            usable_width=usable_width,
            pixels_per_ms=pixels_per_ms,
            visible_window_ms=self._visible_window_ms,
            lane_top=lane_top,
        )

    @staticmethod
    def note_x(note_timestamp_ms: float, playback_ms: float,
               hit_zone_x: float, pixels_per_ms: float) -> float:
        """Calculate the x position of a note."""
        return hit_zone_x + (note_timestamp_ms - playback_ms) * pixels_per_ms

    @staticmethod
    def note_width(duration_ms: float, pixels_per_ms: float) -> float:
        """Calculate note rectangle width, enforcing minimum."""
        return max(duration_ms * pixels_per_ms, MIN_NOTE_WIDTH_PX)

    def _fret_font(self, radius: float, half_h: float | None = None,
                   digits: int = 2) -> pygame.font.Font:
        """Font sized to the room the head actually has, cached.

        Both dimensions, not just the radius. A head squeezed narrow by a
        dense song is still full height, and a number sized on the width
        alone throws that height away -- on a real 135 BPM song that is the
        difference between a 14 px digit and a 20 px one, in a note that was
        already hard to read.

        Cached because building a font per note per frame is far too slow.
        """
        by_width = radius * 2 * 0.9 / max(1, digits) / 0.55
        by_height = (half_h * 2 * 0.86) if half_h else radius * 1.1
        size = max(9, int(min(by_width, by_height)))
        font = self._fret_fonts.get(size)
        if font is None:
            # Bold. The digit sits on a saturated colour with a dark outline
            # around it, and a thin stroke is the first thing to disappear at
            # speed -- which is exactly when the fret number matters most.
            font = _get_font("consolas", size, True)
            self._fret_fonts[size] = font
        return font

    def _tightest_spacing_ms(self, from_ms: float, to_ms: float) -> float | None:
        """Smallest gap between consecutive notes on any one string in a range.

        Only same-string gaps count: notes in different lanes never crowd
        each other, and a six-string chord is one strum, not congestion.
        """
        notes = [n for n in self._timeline.get_notes_in_range(from_ms, to_ms)
                 if self._note_passes_filter(n)]
        gaps = self._neighbour_gaps(notes)
        return min(gaps.values()) if gaps else None

    def _spacing_percentile(self, percentile: float) -> float | None:
        """How often something happens in this song, in ms, near its densest.

        Measured between distinct onset times across ALL strings, not within
        each string: an arpeggio rotating over three strings looks roomy per
        string while the screen is in fact busy, and it is the screen that
        has to stay readable. Notes struck together are one event, so a
        six-string chord counts once rather than as five gaps of zero.

        A percentile rather than the minimum, so a couple of freak-close
        notes cannot set the pacing for everything else.
        """
        onsets = sorted({n.timestamp_ms for n in self._timeline.notes
                         if self._note_passes_filter(n)})
        if len(onsets) < 2:
            return None
        gaps = sorted(b - a for a, b in zip(onsets, onsets[1:]))
        idx = min(len(gaps) - 1, int(len(gaps) * percentile / 100.0))
        return gaps[idx]

    def _min_head_px(self, layout: _Layout, by_hand: bool = False) -> float:
        """How narrow a head may get before the fret number stops reading.

        A two-digit fret needs roughly twice the width of a one-digit one to
        show the same size of type, and the head was squeezed to a single
        digit's worth for every song. Never wider than the lane: past that the
        head would be wider than tall for no gain, and the height is free.

        `by_hand` is the floor for a slowdown the PLAYER asked for, and it is
        the older, harder one. `MIN_FRET_DIGIT_PX` was fitted for reading a
        number that is crossing the screen at 430 px/s -- the whole point of
        the "eleven or twelve" measurement -- and applying it to a tab the
        player is deliberately slowing down asks the wrong question. Measured:
        with the fast floor, every song containing a two-digit fret could not
        be slowed AT ALL, because its head was already sitting on it. That is
        most rock songs, and it is what the player was hitting.
        """
        if by_hand:
            return min(MIN_HEAD_PX, layout.note_h)
        wanted = _head_px_for_digits(MIN_FRET_DIGIT_PX, self._fret_digits)
        return min(max(MIN_HEAD_PX, wanted), layout.note_h)

    def _recompute_scroll_speed(self, layout: _Layout | None = None) -> None:
        """Pick this song's one scroll speed and one note size.

        Both are set per song rather than per frame: a speed that moves while
        the song plays makes every note on screen visibly stretch and squeeze,
        and a size that varies note by note is the same problem in miniature.

        Speed comes first. A tab can only be read so fast no matter how dense
        the music is, so once the tightest passage would push past that limit
        the notes shrink toward the smallest head that still shows a two-digit
        fret, instead of the tab scrolling faster and faster. That paragraph
        described the intent for a while before the code did it: heads stayed
        full size and dense songs simply scrolled quicker, down to 1.5 s of
        warning.
        """
        layout = layout or self._last_layout
        if layout is None or layout.usable_width <= 0:
            return

        # FIRST, because the head width is sized for it below. Every fret
        # number in the song is sized for the widest one in it, so they are
        # all the same size: sizing each to its own label makes a lone "5"
        # tower over the "15" beside it, which reads as emphasis the music
        # never asked for.
        frets = [len(str(n.fret)) for n in self._timeline.notes
                 if self._note_passes_filter(n)]
        self._fret_digits = max(frets) if frets else 2

        head = layout.note_h
        spacing = self._spacing_percentile(SPACING_PERCENTILE)

        # The window follows from the note size: however much time fits on
        # screen once every note has its room is how much gets shown.
        window = BASE_VISIBLE_WINDOW_MS
        if spacing and spacing > 0:
            per_head = head * (1.0 + SUSTAIN_GAP_FRACTION)
            window = spacing * layout.usable_width / per_head

            # Full-size notes on a dense song buy so little look-ahead that
            # the fret numbers arrive unreadable -- canon.gp5 came out at
            # 1.5 s of warning and 683 px/s, which is a note crossing the
            # screen faster than it can be read, never mind fingered. Trading
            # head size for time is the only currency available, and it is a
            # trade the display is allowed to make: what it must never do is
            # resize notes WHILE scrolling, and this is decided once per song.
            # The floor is the smallest head a two-digit fret still fits in.
            if window < READABLE_WINDOW_MS:
                needed = (spacing * layout.usable_width
                          / (READABLE_WINDOW_MS * (1.0 + SUSTAIN_GAP_FRACTION)))
                head = max(self._min_head_px(layout), min(head, needed))
                window = (spacing * layout.usable_width
                          / (head * (1.0 + SUSTAIN_GAP_FRACTION)))

        # Largest window in which every note still gets its full size.
        fit_window = window
        window = max(MIN_VISIBLE_WINDOW_MS, min(BASE_VISIBLE_WINDOW_MS, window))
        window = window / self._scroll_factor()
        window = max(MIN_VISIBLE_WINDOW_MS, window)

        # Slowing the tab down costs note size, and for a while this refused
        # to spend it: the window was clamped back to `fit_window`, so every
        # factor below 1.0 did NOTHING. Measured on three real songs, 0.4,
        # 0.6, 0.8 and 1.0 gave the identical window and the identical
        # pixels per second, with the head sitting at 44 px against a 26 px
        # floor -- room to spend that was simply never spent. Which is what
        # the player reported: "it sticks at 1 and ignores smaller".
        #
        # The rule it was protecting is real but narrower than it was read:
        # notes must not change size WHILE SCROLLING. This is decided once,
        # on a keypress, which is the same moment the automatic already
        # resizes them. And the app deciding to shrink notes is a different
        # thing from the player asking for it.
        # Only for a slowdown the player ASKED for. Without the factor test
        # this also fires when MIN_VISIBLE_WINDOW_MS lifts the window above
        # what the notes can fill -- a song so dense its notes must overlap --
        # and then recomputed the window straight back down through the floor,
        # to 167 ms. The suite caught it; the floor is not decoration.
        if (self._scroll_factor() < 1.0 and window > fit_window
                and spacing and spacing > 0):
            head = (spacing * layout.usable_width
                    / (window * (1.0 + SUSTAIN_GAP_FRACTION)))
            floor = self._min_head_px(layout, by_hand=True)
            if head < floor:
                # The end of the trade: past here a two-digit fret stops
                # reading, and an unreadable slow tab is worth nothing.
                head = floor
                window = (spacing * layout.usable_width
                          / (head * (1.0 + SUSTAIN_GAP_FRACTION)))
            window = max(MIN_VISIBLE_WINDOW_MS, window)

        self._visible_window_ms = window
        self._head_px = head
        # The head is squeezed HORIZONTALLY, by how close the notes sit in
        # time. Nothing squeezes it vertically -- the lane is as tall as it
        # ever was -- so a shrunken head leaves half its lane empty for
        # nothing. Measured on a real song at 135 BPM with sixteenths: the
        # head is at its 26 px floor inside a 56 px lane, 53 % of the height
        # unused. Keeping the full height costs no look-ahead at all, because
        # look-ahead is bought and sold in width.
        self._head_h_px = max(head, layout.note_h)
        self._chord_names = self._build_chord_names()
        from pickhero.tabs.chord_shapes import changes_in, shapes_in
        self._chord_shapes = changes_in(self._timeline)
        # Which grip sits at each moment, answered ONCE for the whole song.
        # `shapes_in`'s own docstring says why -- "built once per song... this
        # walks every note in the piece, which is exactly the kind of loop
        # this project has already had to move out of a frame three times" --
        # and both block paths were calling `shape_of` per group per FRAME
        # anyway. Harmless while the blocks were off by default; a permanent
        # per-frame cost from the moment the marking became always-on, and
        # the measurement that shipped with that change was taken on a
        # 167-note lead where there is almost no chord to find.
        #
        # It also makes the cards, the board's blocks and the sheet's blocks
        # read ONE answer. They did not: the cards come off `_chord_shapes`,
        # which is built from the written timeline, while the blocks re-derived
        # from the FILTERED notes on screen -- so a muted string could put a
        # different name on the block from the one on the card beside it.
        self._chord_shape_at = {int(round(when)): shape
                                for when, shape in shapes_in(self._timeline)}
        self._rests = self._build_rests()
        self._last_onset_ms = None
        self._scroll_speed_signature = self._filter_signature()

    def _build_rests(self) -> list[tuple[float, float]]:
        """(when the rest starts, when the next note is) for every long rest.

        Measured by the END of the notes before it, not by their onset. A note
        held for eight seconds is nothing to PLAY, so counting from the onset
        would find more rests -- and skipping over one would skip a note that
        is still sounding and still being scored, which costs the player the
        note. Measured on the four songs to hand, that is the only difference
        the two definitions make: three rests, every one of them a held note.

        The outro is deliberately NOT in here. It is the biggest hole in the
        material -- 52 s on one song's lead guitar, 37 s on its rhythm track --
        and there is no next note to skip to, so it is `_skip_offer`'s other
        answer rather than a rest.

        **Over the notes the SCREEN shows.** A note a filter hides is not a
        note the player can see, so a stretch where every note is hidden is
        a rest to them whatever the tab writes -- and the key said there was
        something coming. `_rewind_for_pause` has read it that way since it
        was built ("a note a filter hides is not an onset the player can see,
        so it cannot be one of the three they are counting back"); the rests
        never got the same rule. Measured on the player's own tab at a fret
        limit of 7, the last rest starts visibly at 156.0 s and the key only
        offered it from 174.5 -- 18.5 s of empty board it refused to skip.
        """
        notes = sorted((n for n in self._timeline.notes
                        if self._note_passes_filter(n)),
                       key=lambda n: n.timestamp_ms)
        rests: list[tuple[float, float]] = []
        sounding_to = 0.0
        for note in notes:
            if note.timestamp_ms - sounding_to >= GAP_MIN_MS:
                rests.append((sounding_to, note.timestamp_ms))
            sounding_to = max(sounding_to, note.end_ms)
        return rests

    def _nothing_left_ms(self) -> float:
        """When there is nothing left to PLAY, 0.0 for a track with no notes.

        The last onset the screen shows, plus the window a strike on it can
        still be delivered in -- `timing_window_ms + late_window_ms`, the
        same budget `strike_delay_budget` is written from, so the note's
        verdict is settled by the time this answers.

        It was the END of the last note's ring, and that is the right rule
        for an INNER rest (see `_build_rests`: skipping one would skip a note
        still sounding and still being scored) and the wrong one here. The
        last note is already struck and already judged; a ring is not
        something left to play. Measured on the player's own tab: the last
        onset is at 226.9 s, it stops sounding at 233.5 and the clock runs to
        235.6 -- so the key that jumps to the end of the song answered in the
        **last 2.1 s of it** and nowhere else, which is the "zu Ende springen
        klappt nicht" that was reported.

        The onset is cached, and the grace is not: the walk over every note
        is what had to come out of the frame -- it is asked twice a frame for
        the footer and once more by the help, and on a long song that was
        four million iterations over the eighty frames the scaling test
        times. `G` moves the grace mid-song, so adding it per call is what
        stops the cache from answering for a window nobody is using any more.
        """
        if self._last_onset_ms is None:
            self._last_onset_ms = max(
                (n.timestamp_ms for n in self._timeline.notes
                 if self._note_passes_filter(n)), default=0.0)
        if self._last_onset_ms <= 0.0:
            return 0.0
        return (self._last_onset_ms + self._config.timing_window_ms
                + self._late_window_ms())

    def _bar_ms_at(self, ms: float) -> float | None:
        """How long the bar at `ms` is, or None for a tab with no measures.

        Read off the BAR rather than from the tempo, so it follows a time
        signature change: 3/4 and 6/8 at one tempo are the same length of
        time and a different piece of music. Past the last bar line the last
        bar answers, because there is nothing else that could.
        """
        measures = getattr(self._timeline, "measures", None) or []
        if not measures:
            return None
        for measure in measures:
            if measure.start_ms <= ms < measure.end_ms:
                length = measure.end_ms - measure.start_ms
                return length if length > 0 else None
        length = measures[-1].end_ms - measures[-1].start_ms
        return length if length > 0 else None

    def _lead_in_to(self, note_ms: float) -> float:
        """Where to land so the player can count themselves into `note_ms`.

        The bar line of the bar BEFORE the one the note is in -- a point you
        can count from (1-2-3-4 and in), which a fixed number of seconds is
        not. A note sitting exactly on a bar line therefore gets one whole
        bar; one sitting mid-bar gets between one and two.

        **And one bar line FURTHER where the first does not clear
        `GAP_LEAD_IN_MS`.** A bar at 130 BPM is 1.8 s, where the constant this
        replaced was 3 -- less time to get the hand to the fret, which is a
        real cost and was reported as one. One extra step, never a loop: the
        fastest song to hand has 1.61 s bars and one step reaches 3.2 s, so
        nothing on this material needs a third, and three bars of counting is
        the player sitting idle rather than reading ahead.

        `GAP_LEAD_IN_MS` is the fallback for a tab that parsed without
        measure info, because a key that silently does nothing is worse than
        one that does less -- the same fallback the arrow keys' bar snap has.

        One reader, because three things want this answer: where E lands,
        whether a rest is still worth jumping to at all, and whether the HUD
        should offer the key. Two of them disagreeing would be a key that
        jumps backwards or one that is advertised and refuses.
        """
        starts = [m.start_ms
                  for m in getattr(self._timeline, "measures", None) or []]
        if not starts:
            return max(0.0, note_ms - GAP_LEAD_IN_MS)
        # The margin is what stops a note a hair under its own bar line --
        # which float arithmetic produces -- from being read as the bar
        # before and given two bars of lead-in instead of one.
        index = bisect.bisect_right(starts, note_ms + BAR_SNAP_MARGIN_MS) - 1
        if index <= 0:
            return 0.0
        index -= 1
        if index > 0 and note_ms - starts[index] < GAP_LEAD_IN_MS:
            index -= 1
        return starts[index]

    def _rest_at(self, ms: float) -> tuple[float, float] | None:
        """The long rest the given moment sits inside, if any."""
        for start, until in self._rests:
            if start <= ms < until:
                return (start, until)
        return None

    def _next_rest_after(self, ms: float) -> tuple[float, float] | None:
        """The first long rest whose landing point is still ahead of `ms`.

        A rest already within the lead-in is not worth jumping into: the jump
        would be backwards, or a fraction of a second forwards, and either is
        worse than doing nothing. Which is why this asks `_lead_in_to` rather
        than subtracting a constant -- the lead-in is a bar now, and a bar at
        50 BPM is 4.8 s where the old constant was 3, so a test that did not
        move with it would offer a jump that goes backwards.
        """
        for start, until in self._rests:
            if self._lead_in_to(until) > ms + 1.0:
                return (start, until)
        return None

    def _skip_rest(self) -> None:
        """Jump to shortly before the next note, over a long rest.

        The whole transport moves with it -- `seek` carries the MIDI backing,
        the recording and the audio clock's anchor -- because a picture that
        jumps while the recording plays on is the sync fault this project has
        already paid for several times over.
        """
        if not self._rests:
            if self._playback_ms >= self._nothing_left_ms() > 0:
                self._skip_to_end()
            else:
                self._say("No long rest in this track")
            return
        rest = self._next_rest_after(self._playback_ms)
        if rest is None:
            if self._playback_ms >= self._nothing_left_ms() > 0:
                self._skip_to_end()
            else:
                self._say("No rest ahead to skip")
            return
        start, until = rest
        target = self._lead_in_to(until)
        # A loop is a decision about where the song is allowed to be, and it
        # outranks this: jumping out of one would be undone by the loop itself
        # on the very next frame, which is a key that looks broken.
        if (self._loop_enabled and self._loop_end_ms is not None
                and target > self._loop_end_ms):
            self._say("Loop is on — the next rest is outside it (I/O)")
            return
        # Floored, because the lead-in is a bar now and a bar line can fall
        # BEFORE the rest it leads into -- which would otherwise report a
        # negative number of seconds skipped.
        skipped = max(0.0, target - max(self._playback_ms, start))
        self.seek(target)
        if skipped >= 1000.0:
            self._say(f"Skipped {skipped / 1000.0:.0f} s of rest")
        else:
            self._say("Jumped to the next note")

    def _skip_to_end(self) -> None:
        """Nothing left to play, so go to the end of the song.

        The outro is the biggest hole in the material -- 52 s on one song's
        lead guitar, 37 s on its rhythm track -- and `_build_rests`
        deliberately leaves it out because there is no next note to land in
        front of. Saying so while the player sits in it is still right;
        refusing to MOVE was not, and a picture scrolling through nothing
        looks exactly like a picture that has stopped.

        The notes it jumps over stay unreached rather than being swept up as
        misses: `seek` carries `matcher.skip_to` for every forward jump, and
        past the last note there are none to jump over anyway.
        """
        end = self._timeline.duration_ms
        if self._playback_ms >= end - 1.0:
            self._say("Already at the end of the song")
            return
        # A loop outranks this, the same as it outranks a rest jump: landing
        # outside one is undone by the loop on the very next frame.
        if (self._loop_enabled and self._loop_end_ms is not None
                and end > self._loop_end_ms):
            self._say("Loop is on — the end is outside it (I/O)")
            return
        skipped = (end - self._playback_ms) / 1000.0
        self.seek(end)
        if skipped >= 1.0:
            self._say(f"Skipped {skipped:.0f} s of outro — song over")
        else:
            self._say("Jumped to the end of the song")

    def _skip_offer(self) -> tuple[str, float] | None:
        """What E would do here: ("rest", s to the next note), ("end", s of
        song left), or None where it would do nothing.

        Only while the player is actually sitting in the hole. Announcing a
        rest before it arrives is noise on a line that is read at a glance,
        and the moment it is worth reading is the moment nothing is
        happening.

        One reader, because three things want this answer -- the footer
        entry, the help page and (through `_next_rest_after`) the key itself.
        A footer that lights up while the key refuses is the fault `K` and
        its HUD line have been held to since the timing report.
        """
        if self._playback_ms < 0 or not self._timeline.notes:
            return None
        rest = self._rest_at(self._playback_ms)
        if rest is not None:
            if self._lead_in_to(rest[1]) <= self._playback_ms + 1.0:
                return None
            return ("rest", (rest[1] - self._playback_ms) / 1000.0)
        done = self._nothing_left_ms()
        if done > 0 and self._playback_ms >= done:
            left = (self._timeline.duration_ms - self._playback_ms) / 1000.0
            if left < 1.0:
                return None
            return ("end", left)
        return None

    def _skip_label(self, offer: tuple[str, float] | None) -> str:
        """The footer's own words for `_skip_offer`.

        Every other entry in that footer carries the state of the thing it
        names and this one carried nothing, so a rest was one colour change
        among twelve. The sentence that used to say it -- "Rest: 29 s to the
        next note -- E skips ahead" -- was drawn in the left column and went
        with the HUD cleanup; the footer is where it belongs now.

        No dash where there is no offer, and that is not a style choice: a
        dash is the positive claim `U: MP3 —` makes, and the key may still
        have a rest AHEAD of here. `_skip_offer` deliberately speaks only
        while the player is sitting in the hole -- announcing a rest before
        it arrives is noise on a line read at a glance -- so the bare key is
        the honest third state. What must never happen is the other way
        round, the entry offering a jump the key then refuses, and that is
        one reader.
        """
        if offer is None:
            return "E: Skip"
        return f"E: {'Skip' if offer[0] == 'rest' else 'End'} {offer[1]:.0f} s"

    def _build_chord_names(self) -> list[tuple[float, str]]:
        """(when, name) for every chord CHANGE in the song.

        At the change, not on every beat: a name repeated over eight bars of
        the same chord is eight bars of noise, and the thing worth seeing is
        the moment the hand has to move.

        Built once per song. Naming a chord is cheap but it is not free, and
        this display has been bitten twice by work that looked cheap until it
        ran once a frame.
        """
        by_time: dict[float, list[int]] = {}
        for note in self._timeline.notes:
            if self._note_passes_filter(note) and not note.dead:
                by_time.setdefault(note.timestamp_ms, []).append(note.midi_note)
        out: list[tuple[float, str]] = []
        last = None
        for when in sorted(by_time):
            name = name_chord(by_time[when])
            if name is None or name == last:
                continue
            out.append((when, name))
            last = name
        return out

    def _chord_blocks_in_view(self, layout: _Layout):
        """(x, width, top, bottom, shape, notes) for each chord on screen.

        Grouped from the VISIBLE notes only, which is a couple of dozen, so
        this stays a per-frame cost that does not grow with the song -- the
        loop this project has had to move out of a frame three times.
        """
        view_start = self._playback_ms - LEFT_MARGIN_MS
        view_end = (self._playback_ms + self._visible_window_ms
                    + RIGHT_MARGIN_MS)
        notes = [n for n in self._timeline.get_notes_in_range(
            view_start, view_end) if self._note_passes_filter(n)]
        at: dict[int, list] = {}
        for note in notes:
            at.setdefault(int(round(note.timestamp_ms)), []).append(note)

        out = []
        for when in sorted(at):
            group = at[when]
            if len(group) < 2:
                continue
            shape = self._chord_shape_at.get(when)
            if shape is None:
                continue
            x = self.note_x(float(when), self._playback_ms,
                            layout.hit_zone_x, layout.pixels_per_ms)
            head = self._head_px if self._head_px is not None else layout.note_h
            width = max(2 * (head / 2), min(
                self.sustain_width(max(n.duration_ms for n in group),
                                   layout.pixels_per_ms),
                head * 4))
            if x + width < 0 or x > layout.screen_w:
                continue
            strings = [n.string for n in group]
            top = layout.lane_top + (min(strings) - 1) * layout.lane_height
            bottom = layout.lane_top + max(strings) * layout.lane_height
            out.append((x, width, top, bottom, shape, group))
        return out

    def _chord_block_colour(self, notes) -> tuple[int, int, int]:
        """What a whole chord's worth of verdicts looks like as one colour.

        The block cannot show six answers, so it shows the WORST of them --
        a chord with one string wrong is not a chord that went well. The
        per-string detail is not lost: the heads are drawn on top of this and
        keep their own colours, which is the whole reason the block goes
        underneath rather than instead.
        """
        t = get_theme()
        if not self._audio_enabled or self._matcher is None:
            return t.lane_line
        states = [self._matcher.get_note_state(n) for n in notes]
        if any(s is MatchType.PENDING for s in states):
            return t.lane_line
        if any(s is MatchType.MISS for s in states):
            return t.feedback_miss
        if any(s is MatchType.CLOSE for s in states):
            return t.feedback_close
        return t.feedback_hit

    def _draw_chord_blocks(self, surface: pygame.Surface,
                           layout: _Layout) -> None:
        """Draw each chord as ONE object with its name on it.

        **Always, not only with the grip cards up.** *"Kannst du es so bauen,
        dass in der nicht Chord-Ansicht beim Tab alles wie in der
        Chordansicht markiert wird, nur dass oben der Chord selbst
        wegfaellt."* This file argued the other way -- "cards and blocks are
        one idea, and two keys for two halves of an answer is how a panel
        ends up with settings nobody can find" -- and the player, who is the
        one reading it, says they are two things. The reasoning was not
        measured and was not his; one sentence from the person looking at
        the screen outranks it. `Shift+C` is the CARDS now, which is the
        half that costs room at the top.

        Six fret numbers spread down six lanes are not a shape. A block that
        spans the strings says "this is one grip" before a single number has
        been read, which is what the reference app's big coloured slabs do.

        It is a tint, not a fill: the notes are the thing being read and a
        solid slab under them would fight them for attention. The name sits
        at the block's LEADING edge, because that is the moment the hand has
        to be ready -- the same reason a note's leading edge is its time.
        """
        blocks = self._chord_blocks_in_view(layout)
        if not blocks:
            return
        t = get_theme()
        font = _get_font("arial", 22)
        for x, width, top, bottom, shape, notes in blocks:
            colour = self._chord_block_colour(notes)
            rect = pygame.Rect(int(x), int(top), max(1, int(width)),
                               max(1, int(bottom - top)))
            surface.blit(_chord_block_surface(rect.width, rect.height, colour),
                         rect.topleft)
            label = font.render(shape.name, True, t.note_text)
            shadow = font.render(shape.name, True, (0, 0, 0))
            # A white name over an amber string is invisible, which is the
            # same reason every technique line here carries a shadow.
            lx, ly = rect.left + 6, rect.top - label.get_height() - 2
            if ly < layout.lane_top:
                ly = rect.top + 4
            surface.blit(shadow, (lx + 1, ly + 1))
            surface.blit(label, (lx, ly))

    def _chord_now_and_next(self):
        """The grip being played and the one after it.

        The grip being PLAYED, not the nearest one: a chord is held until the
        next one starts, so the card must stay up for as long as the hand is
        on it. Bisect rather than a scan -- this runs sixty times a second
        over a list that grows with the song, which is exactly the loop this
        project has had to move out of a frame three times already.
        """
        shapes = self._chord_shapes
        if not shapes:
            return None, None
        i = bisect.bisect_right([w for w, _ in shapes], self._playback_ms) - 1
        now = shapes[i][1] if i >= 0 else None
        nxt = shapes[i + 1][1] if i + 1 < len(shapes) else None
        # Before the first chord there is nothing being played, so the first
        # one is what is COMING -- which is the more useful of the two while
        # the count-in runs.
        if now is None:
            return None, shapes[0][1]
        return now, nxt

    def _hud_left_x(self) -> int:
        """Where the top-left text column starts.

        Past the chord cards when they are up: they occupy the same corner,
        and the text is the half that can move. Drawn over each other neither
        can be read, which is what the player's screenshot showed.
        """
        if not self._chord_mode or not self._chord_shapes:
            return 12
        from pickhero.ui.chord_view import card_size
        return 12 + 2 * (card_size(CHORD_CARD_SCALE)[0] + CHORD_CARD_GAP) + 8

    @property
    def _chord_mode(self) -> bool:
        """Whether the grip CARDS are up. They are what costs room."""
        return self._chord_level >= CHORD_CARDS

    @property
    def _chord_marks(self) -> bool:
        """Whether the blocks and the chord names are drawn."""
        return self._chord_level >= CHORD_BLOCKS

    def _step_chord_level(self) -> None:
        """Shift+C: blocks -> grips and blocks -> nothing -> round again.

        *"Koennen wir die Chordsgruppierung in der Hybrid view auch ein und
        ausschaltbar machen?"* One key, because it is one idea.

        It steps UP the ladder rather than down, so that from the default --
        the blocks, which is what ships -- the FIRST press puts the grips up,
        which is what Shift+C has meant all along. Stepping down would have
        taken the marking away on a press whose whole history is "show me
        more", and a key that does the opposite of what it used to is worse
        than a key nobody can find.
        """
        self._chord_level = (self._chord_level + 1) % (CHORD_CARDS + 1)
        if hasattr(self._config, "chord_view"):
            self._config.chord_view = self._chord_level
            self._config.save()
        self._say(f"Chords: {CHORD_LEVEL_NAMES[self._chord_level]}")

    def _draw_chord_cards(self, surface: pygame.Surface,
                          layout: _Layout) -> None:
        """The grip now and the grip next, top left (Shift+C).

        Silent on a song with no chords in it -- a panel that is always there
        and usually empty is a panel nobody looks at.
        """
        if not self._chord_mode or not self._chord_shapes:
            return
        from pickhero.ui.chord_view import card_size, draw_diagram

        now, nxt = self._chord_now_and_next()
        if now is None and nxt is None:
            return
        # Both the SAME size. The second card was smaller to say "this one
        # is next", and the label already says that -- what the smaller one
        # actually did was make the grip you have to prepare the harder of
        # the two to read.
        w, h = card_size(CHORD_CARD_SCALE)
        x, y = 12, 6
        if now is not None:
            draw_diagram(surface, pygame.Rect(x, y, w, h), now, label="now")
        x += w + CHORD_CARD_GAP
        if nxt is not None:
            draw_diagram(surface, pygame.Rect(x, y, w, h), nxt, label="next",
                         dim=True)

    def _draw_chord_names(self, surface: pygame.Surface,
                          layout: _Layout) -> None:
        """The chord name above the board, where the chord changes."""
        if not self._chord_names:
            return
        t = get_theme()
        font = _get_font("arial", int(layout.lane_height * 0.62), True)
        view_start = self._playback_ms - LEFT_MARGIN_MS
        view_end = self._playback_ms + self._visible_window_ms + RIGHT_MARGIN_MS
        y = int(layout.lane_top) - HIT_LINE_OVERHANG_PX - font.get_height() - 4
        for when, name in self._chord_names:
            if when < view_start or when > view_end:
                continue
            x = int(self.note_x(when, self._playback_ms,
                                layout.hit_zone_x, layout.pixels_per_ms))
            if x < -80 or x > layout.screen_w:
                continue
            # Outlined, like every other white mark on this screen: it sits
            # over whatever the background happens to be at that moment.
            shadow = font.render(name, True, (0, 0, 0))
            for dx, dy in ((-2, 0), (2, 0), (0, -2), (0, 2)):
                surface.blit(shadow, (x + dx, y + dy))
            surface.blit(font.render(name, True, t.hud_text), (x, y))

    def _backing_ms(self, playback_ms: float) -> float:
        """Playback position as the backing track should hear it.

        A positive offset delays the backing, so it is subtracted from the
        position the player feeds it.
        """
        return playback_ms - self._backing_offset()

    def _backing_offset(self) -> float:
        """This song's offset, falling back to the global default."""
        getter = getattr(self._config, "backing_offset_for", None)
        if getter is None:
            return getattr(self._config, "backing_offset_ms", 0.0)
        return getter(self._song_key)

    def _nudge_backing(self, direction: int, mods: int) -> None:
        """N and M, with the modifier deciding which backing and how far.

        Both backings live on one pair of keys because the hands are on the
        guitar and a second pair would not be found. The order matters:
        Ctrl+Shift has to be tested before Ctrl, or the wider step can never
        be reached.
        """
        if mods & CTRL_MODS and mods & pygame.KMOD_SHIFT:
            self._adjust_mp3_offset(direction * MP3_OFFSET_JUMP_MS)
        elif mods & CTRL_MODS:
            self._adjust_mp3_offset(direction * MP3_OFFSET_COARSE_MS)
        elif mods & pygame.KMOD_SHIFT:
            self._adjust_mp3_offset(direction * MP3_OFFSET_STEP_MS)
        elif mods & pygame.KMOD_ALT:
            self._adjust_backing_offset(direction * BACKING_OFFSET_COARSE_MS)
        else:
            self._adjust_backing_offset(direction * BACKING_OFFSET_STEP_MS)

    def _adjust_backing_offset(self, delta_ms: float) -> None:
        """Shift the backing against the notes (N earlier, M later).

        Stored per song: how far the backing lags depends on how much the
        arrangement asks of the synth, so a value dialled in on one song is
        wrong on the next.
        """
        new = max(-MAX_BACKING_OFFSET_MS,
                  min(MAX_BACKING_OFFSET_MS, self._backing_offset() + delta_ms))
        setter = getattr(self._config, "set_backing_offset_for", None)
        if setter is not None:
            setter(self._song_key, new)
        else:
            self._config.backing_offset_ms = new
        self._config.save()
        for player in self._midi_all():
            player.seek(self._backing_ms(self._playback_ms))

    def set_simplify(self, simple: bool, drops: tuple[int, int],
                     written=None) -> None:
        """Say whether this song is the easier reading, and what it drops.

        `drops` is (notes an easier reading leaves out, notes written) of the
        FULL song, so the panel can answer "is it worth it here" before the
        song is reloaded -- on a solo the honest answer is "two notes", and
        a player is better off reading that than discovering it.
        """
        self._simplified = bool(simple)
        self._simplify_drops = drops
        # `written` is the song before the doublings were left out -- the same
        # NoteEvent objects, which is what lets `current_run` tell a note the
        # easier reading dropped from one the player simply missed.
        if written is not None:
            self._written_timeline = written

    def set_track_options(self, options: list[tuple[int, str]],
                          current: int | None,
                          merge: list | None = None,
                          hidden: dict | None = None,
                          names: dict | None = None) -> None:
        """Tell the screen which tracks exist, so it can offer them.

        `merge` is the tracks this song is being played as, most important
        first, or empty for the ordinary single-track song. `_track_index`
        stays the PRIMARY whichever it is, so the picker's `*` marks a row
        that exists -- what the merge changes is which rows carry a number.

        `hidden` is the copies left out of `options`, mapped to the track
        each one copies, and `names` names every track in the file. A row
        that simply vanishes is indistinguishable from a reader that stopped
        working, so the panel says what it left out and why.
        """
        self._track_options = list(options)
        self._track_index = current
        self._merge_tracks = [int(i) for i in (merge or [])]
        self._merge_picked = list(self._merge_tracks)
        self._hidden_tracks = {int(k): int(v) for k, v in (hidden or {}).items()}
        self._track_names = {int(k): str(v) for k, v in (names or {}).items()}
        self._track_menu_cursor = next(
            (i for i, (idx, _) in enumerate(self._track_options) if idx == current), 0
        )

    def run_track_id(self) -> int:
        """The track a run of this arrangement is recorded under.

        A merged part is not the notes of the track it leads with, so it
        cannot share that track's id: a stored run carries its track, and
        `runs.py` refuses to DRAW a run of another track against these notes
        -- which is exactly right here and only works if the two are told
        apart. See `tabs/merge.merged_track_id`.
        """
        if len(self._merge_tracks) >= 2:
            from pickhero.tabs.merge import merged_track_id
            return merged_track_id(int(self._merge_tracks[0]))
        return int(self._track_index or 0)

    def _open_track_menu(self) -> None:
        if len(self._track_options) > 1:
            self._track_menu_open = not self._track_menu_open
            if self._track_menu_open:
                self._merge_picked = list(self._merge_tracks)

    def _handle_track_menu_event(self, event: pygame.event.Event):
        """Arrow keys, M and Enter while the picker is open. Returns a result or None."""
        if event.type != pygame.KEYDOWN:
            return None
        count = len(self._track_options)
        if event.key in (pygame.K_ESCAPE, pygame.K_TAB):
            self._track_menu_open = False
        elif event.key in (pygame.K_UP, pygame.K_LEFT):
            self._track_menu_cursor = (self._track_menu_cursor - 1) % count
        elif event.key in (pygame.K_DOWN, pygame.K_RIGHT):
            self._track_menu_cursor = (self._track_menu_cursor + 1) % count
        elif event.key == pygame.K_m:
            # The press ORDER is the priority, which is the whole of what the
            # player asked for -- *"Spur 3 ist die Hauptspur"*. So a row is
            # appended rather than inserted, and pressing M again takes it
            # out, because a list you can only add to is one wrong press from
            # having to close the panel and start again.
            idx = self._track_options[self._track_menu_cursor][0]
            if idx in self._merge_picked:
                self._merge_picked.remove(idx)
            else:
                self._merge_picked.append(idx)
        elif event.key in (pygame.K_RETURN, pygame.K_KP_ENTER, pygame.K_SPACE):
            self._track_menu_open = False
            if len(self._merge_picked) >= 2:
                if self._merge_picked != self._merge_tracks:
                    return ("select_merge", list(self._merge_picked))
                return None
            chosen = self._track_options[self._track_menu_cursor][0]
            if chosen != self._track_index or self._merge_tracks:
                # Leaving a merge for a plain track is a change even when the
                # index is the one it led with.
                return ("select_track", chosen)
        return None

    def _draw_track_menu(self, surface: pygame.Surface) -> None:
        t = get_theme()
        font = _get_font("arial", 18)
        title = _get_font("arial", 15)
        rows = [label for _, label in self._track_options]
        # The merge line wins: it says what Enter will DO, where the hidden
        # copies are a standing fact about the file. One note row either way,
        # so neither can resize the panel -- see track_menu_box.
        note = self._merge_line() or self._duplicate_line()
        row_h = TRACK_MENU_ROW_H
        width, height = track_menu_box([font.size(r)[0] for r in rows], len(rows))
        x = int(surface.get_width() / 2 - width / 2)
        y = int(surface.get_height() / 2 - height / 2)

        pygame.draw.rect(surface, t.menu_bg, (x, y, width, height))
        pygame.draw.rect(surface, t.hud_accent, (x, y, width, height), 2)
        surface.blit(title.render("Track  (up/down, M combines, Enter, Esc)",
                                  True, t.hud_text), (x + 16, y + 12))
        for i, (idx, label) in enumerate(self._track_options):
            row_y = y + 40 + i * row_h
            if i == self._track_menu_cursor:
                pygame.draw.rect(surface, t.menu_selected_bg,
                                 (x + 8, row_y - 2, width - 16, row_h))
            # The PRIORITY, not a tick: 1) is the main part and every later
            # number only fills the bars nobody before it played. A tick
            # would say which tracks and not which wins, which is the one
            # thing about a merge that has to be readable.
            if idx in self._merge_picked:
                mark = f"{self._merge_picked.index(idx) + 1})"
            elif idx == self._track_index:
                mark = " * "
            else:
                mark = "   "
            surface.blit(font.render(f"{mark} {label}", True, t.hud_text),
                         (x + 16, row_y))
        # Both notes are drawn in a block whose room is reserved either way,
        # so pressing M or E cannot resize the panel the list is being read
        # in -- see track_menu_box.
        if note:
            surface.blit(self._fit_line(title, note, width - 32, t.hud_accent),
                         (x + 16, y + 40 + row_h * len(rows) + 4))

    def _merge_line(self) -> str:
        """What Enter will do with the marked rows, in words.

        A panel that shows marks and not their consequence is a panel the
        player has to press Enter to understand -- and Enter here reloads the
        song.
        """
        picked = self._merge_picked
        if not picked:
            return ""
        names = {idx: label for idx, label in self._track_options}
        if len(picked) < 2:
            return f"merge: {names.get(picked[0], picked[0])} — mark a second track with M"
        first = names.get(picked[0], picked[0])
        rest = ", ".join(str(names.get(i, i)) for i in picked[1:])
        return f"merge: {first} — empty bars filled from {rest}"

    def _duplicate_line(self) -> str:
        """Which identical copies the list is leaving out, in words.

        Two guitarists are regularly written down as two tracks of the same
        part -- note for note, 513 of them on the file this came from -- and
        a picker offering both asks a question with one answer. The copy is
        hidden; it is SAID, because a row that simply vanishes cannot be
        told apart from a reader that stopped working, and because the
        numbers then have a gap in them that nothing else would explain.
        """
        hidden = self._hidden_tracks
        if not hidden:
            return ""
        if len(hidden) == 1:
            copy, original = next(iter(hidden.items()))
            name = self._track_names.get(copy, "")
            return f"{copy + 1}. {name} hidden — same notes as {original + 1}."
        return f"{len(hidden)} identical copies hidden"

    def _cycle_timing_window(self) -> None:
        """Step through how much timing slack a hit gets (G)."""
        current = self._config.timing_window_ms
        nearest = min(TIMING_WINDOW_PRESETS, key=lambda p: abs(p - current))
        idx = (TIMING_WINDOW_PRESETS.index(nearest) + 1) % len(TIMING_WINDOW_PRESETS)
        self._config.timing_window_ms = TIMING_WINDOW_PRESETS[idx]
        self._config.save()
        if self._matcher is not None:
            self._matcher.timing_window_ms = self._config.timing_window_ms

    def _scroll_factor(self) -> float:
        lo, hi = SCROLL_FACTOR_RANGE
        return max(lo, min(hi, getattr(self._config, "scroll_speed_factor", 1.0)))

    def _adjust_scroll_factor(self, delta: float) -> None:
        """Speed the tab up or down by hand (+ / -), and remember it.

        A press that changes nothing is put back rather than stored. The
        factor used to walk all the way to 0.4 while the picture stood still,
        so the number on screen described a setting the display was not
        honouring -- and the key looked broken because it was.
        """
        lo, hi = SCROLL_FACTOR_RANGE
        current = self._scroll_factor()
        wanted = max(lo, min(hi, round(current + delta, 2)))
        before_window = self._visible_window_ms
        if wanted == current:
            self._say(f"Already at the {'slowest' if delta < 0 else 'fastest'}"
                      f" setting ({current:.1f}x)")
            return
        self._config.scroll_speed_factor = wanted
        self._recompute_scroll_speed()
        gained = abs(self._visible_window_ms - before_window)
        if gained < max(1.0, before_window * SCROLL_FACTOR_MIN_GAIN):
            self._config.scroll_speed_factor = current
            self._recompute_scroll_speed()
            if delta < 0:
                self._say("The notes are already as small as they may get — "
                          "this song cannot scroll slower and stay readable")
            else:
                self._say("The notes are already as big as the lane allows")
            return
        self._config.save()
        self._say(f"Tab speed {wanted:.1f}x — {self._head_px:.0f} px notes, "
                  f"{self._visible_window_ms / 1000:.1f} s ahead")

    def _filter_signature(self) -> tuple:
        """What the scroll speed depends on, so it is only redone when needed."""
        return (self._max_fret, tuple(self._active_strings))

    @staticmethod
    def _neighbour_gaps(notes: list[NoteEvent]) -> dict[tuple[float, int], float]:
        """Time to the NEXT note on the same string, in ms.

        This is what limits how long a note may be drawn: notes only collide
        within their own lane, and a note can only ever run into the one that
        follows it. It used to take the smaller of the gaps before and after,
        which is a note being shortened by something that had already
        finished -- and it is why a note held across two beats was still drawn
        for one. Measured on the player's own tab: a tied note of 1562 ms,
        490 px of sustain, cut to 98 px by an eighth note that came BEFORE it.
        Every long note following a quick one on its string was drawn short.
        """
        by_string: dict[int, list[float]] = {}
        for note in notes:
            by_string.setdefault(note.string, []).append(note.timestamp_ms)

        gaps: dict[tuple[float, int], float] = {}
        for string, stamps in by_string.items():
            unique = sorted(set(stamps))
            for first, following in zip(unique, unique[1:]):
                gaps[(first, string)] = following - first
        return gaps

    @staticmethod
    def _next_on_string(notes: list[NoteEvent]) -> dict[tuple[float, int], NoteEvent]:
        """The following note on the same string, for drawing slides to it."""
        by_string: dict[int, list[NoteEvent]] = {}
        for note in notes:
            by_string.setdefault(note.string, []).append(note)

        out: dict[tuple[float, int], NoteEvent] = {}
        for string, group in by_string.items():
            group.sort(key=lambda n: n.timestamp_ms)
            for note, following in zip(group, group[1:]):
                if following.timestamp_ms > note.timestamp_ms:
                    out[(note.timestamp_ms, string)] = following
        return out

    @staticmethod
    def _palm_mute_run_starts(notes) -> set[tuple[float, int]]:
        """Keys of the notes that OPEN a palm-muted run.

        One badge per run, not per note: a muted metal riff flags every note
        it contains, and a disc over each of them buries the music under its
        own labelling. Paper tab writes "P.M." once and dashes it onward for
        exactly that reason -- here the choked note bodies carry the run on
        from the badge.

        Marked on the lowest string of the stroke that starts the run. Palm
        muting is the picking hand resting on the strings, so it applies to
        the whole stroke rather than to one string of it, and one badge says
        that where three stacked ones only crowd the lanes.
        """
        by_string: dict[int, list] = {}
        for note in notes:
            by_string.setdefault(note.string, []).append(note)

        opening: dict[float, int] = {}
        for group in by_string.values():
            group.sort(key=lambda n: n.timestamp_ms)
            last_muted_ms: float | None = None
            for note in group:
                if note.dead:
                    # A dead stroke in the middle of a chug riff does not lift
                    # the picking hand off the strings, so it does not end the
                    # run -- treating it as a break re-badged every second note
                    # of the commonest metal rhythm there is.
                    continue
                if not note.palm_mute:
                    last_muted_ms = None
                    continue
                if (last_muted_ms is None
                        or note.timestamp_ms - last_muted_ms > PALM_MUTE_RUN_GAP_MS):
                    # Lowest string = highest number, and a chord's strings
                    # share one timestamp.
                    opening[note.timestamp_ms] = max(
                        opening.get(note.timestamp_ms, 0), note.string
                    )
                last_muted_ms = note.timestamp_ms
        return {(ts, string) for ts, string in opening.items()}

    @staticmethod
    def bend_label(semitones: float) -> str:
        """Bend depth in WHOLE steps: ½, 1, 1½, 2 ...

        Guitar notation counts steps, not semitones -- one semitone is a half
        bend, two is a whole one. Paper tab writes that whole bend as 'full',
        but it goes in a badge the size of a fingertip, and Yousician writes
        the number there for the same reason. ½ and 1 fit; 'full' does not.
        """
        halves = int(round(semitones))
        if halves <= 0:
            return ""
        whole, rest = divmod(halves, 2)
        if not whole:
            return "½"
        return f"{whole}½" if rest else str(whole)

    @staticmethod
    def _bend_points(
        note: NoteEvent, x: float, cy: float, width: float, height: float,
    ) -> list[tuple[float, float]]:
        """Screen points of the bend curve, left to right.

        `height` is how far a FULL bend (two semitones) rises above `cy`, so
        a half bend really does look half as deep. A deeper bend than that is
        squeezed to fit rather than drawn outside the note.

        Each written point is joined to the next by a smoothstep rather than a
        straight line: a bend is a continuous pull, and a polyline with visible
        kinks reads as a staircase of separate pitches.
        """
        curve = list(note.bend)
        # GP files routinely omit the starting point at (0, 0); without it the
        # curve begins in mid-air instead of at the fretted pitch.
        if curve and curve[0][0] > 0.0:
            curve.insert(0, (0.0, 0.0))
        if len(curve) < 2:
            return []
        deepest = max((v for _, v in curve), default=0.0)
        if deepest <= 0:
            return []
        rise = height / FULL_BEND_SEMITONES
        if deepest * rise > height:
            rise = height / deepest

        points: list[tuple[float, float]] = []
        for (p0, v0), (p1, v1) in zip(curve, curve[1:]):
            for step in range(BEND_CURVE_STEPS):
                f = step / BEND_CURVE_STEPS
                eased = f * f * (3 - 2 * f)
                pos = p0 + (p1 - p0) * f
                val = v0 + (v1 - v0) * eased
                points.append((x + pos * width, cy - val * rise))
        last_pos, last_val = curve[-1]
        points.append((x + last_pos * width, cy - last_val * rise))
        return points

    def _draw_technique_line(
        self, surface: pygame.Surface, points: list[tuple[float, float]],
        width: int, dim: bool,
    ) -> None:
        """A white technique line with a dark shadow under it.

        The shadow is not decoration. A white curve on a white-ish or yellow
        note is invisible, which is exactly what happened to the bend line on
        the amber string -- and a technique you cannot see is one you will not
        play.
        """
        pts = [(int(px), int(py)) for px, py in points]
        if len(pts) < 2:
            return
        t = get_theme()
        shadow = [(px + 1, py + 2) for px, py in pts]
        pygame.draw.lines(surface, t.note_border, False, shadow, width + 2)
        line = (190, 190, 200) if dim else (255, 255, 255)
        pygame.draw.lines(surface, line, False, pts, width)

    @staticmethod
    def _badge_y(cy: float, head: float, half_h: float | None = None) -> float:
        """Badge centre: clear of the note's top edge, not on the fret number.

        The top edge is the head's HEIGHT, which on a dense song is larger
        than its width -- measuring from the width would park the badge
        inside the note.
        """
        top = half_h if half_h is not None else head / 2
        return cy - top - head * BADGE_RADIUS_HEADS * BADGE_LIFT_HEADS

    def _draw_badge(
        self, surface: pygame.Surface, label: str, cx: float, cy: float,
        head: float, color: tuple[int, int, int], dim: bool,
    ) -> None:
        """The little dark disc naming a technique, as Yousician marks them.

        Sits above the note's leading edge so the fret number underneath stays
        whole, and takes its colour from the string so it still reads as
        belonging to that note.
        """
        radius = max(8, int(head * BADGE_RADIUS_HEADS))
        fill = dimmed(color, 0.25 if dim else 0.45)
        t = get_theme()
        pygame.draw.circle(surface, t.note_border, (int(cx), int(cy)), radius + 1)
        pygame.draw.circle(surface, fill, (int(cx), int(cy)), radius)
        ink = (170, 170, 180) if dim else (255, 255, 255)
        # Shrink to fit rather than spill: "SL" and "1½" are wider than "H",
        # and a label hanging over the edge of its disc looks like a mistake.
        for size in range(max(9, int(radius * 1.25)), 6, -1):
            font = _get_font("arial", size)
            text = font.render(label, True, ink)
            if text.get_width() <= radius * 1.7:
                break
        surface.blit(text, (int(cx) - text.get_width() // 2,
                            int(cy) - text.get_height() // 2))

    def _draw_bend(
        self, surface: pygame.Surface, note: NoteEvent, x: float, cy: float,
        head: float, capsule_w: float, color: tuple[int, int, int], dim: bool,
    ) -> None:
        """The bend curve, drawn INSIDE the note, plus a badge saying how far.

        Inside rather than above, which is how Yousician draws it and what
        this six-lane layout actually allows: an arc rising out of the note
        reaches into the neighbouring string's lane, where it reads as a note
        over there. Kept within the note body it cannot be misread, and the
        depth is carried by the badge -- 1/2, full, 1 1/2 -- which is the
        number a player looks for anyway.
        """
        radius = head / 2
        body = max(capsule_w, head)
        # Starts past the fret number rather than under it: the digit is what
        # tells you where to put the finger, and a line through it wins an
        # argument it should not be having.
        start = x + head
        width = max(body - head - radius * BEND_INSET_FRACTION,
                    head * BEND_MIN_WIDTH_HEADS)
        points = self._bend_points(
            note, start, cy + radius * BEND_BASE_FRACTION,
            width, head * BEND_DEPTH_HEADS,
        )
        if len(points) < 2:
            return
        self._draw_technique_line(surface, points, TECHNIQUE_WIDTH_PX, dim)

        label = self.bend_label(note.bend_semitones)
        if label:
            self._draw_badge(surface, label, x + head, self._badge_y(cy, head),
                             head, color, dim)

    def _draw_slide(
        self, surface: pygame.Surface, note: NoteEvent, x: float, cy: float,
        head: float, capsule_w: float, target: NoteEvent | None,
        target_x: float | None, color: tuple[int, int, int], dim: bool,
    ) -> None:
        """A slanted connector to where the finger is going, plus an SL badge.

        The target of a slide sits on the SAME string, so the lane cannot show
        direction the way a staff would. The connector is slanted within the
        lane instead: rising to the right means sliding up the neck. It spans
        the GAP between the two heads rather than their full separation --
        across a long gap the slant would flatten out to nothing, and the
        direction is the whole point of drawing it.
        """
        radius = head / 2
        slant = radius * SLIDE_SLANT_FRACTION

        if note.slide_to_next and target is not None and target_x is not None:
            # Ends just inside the target head and starts at the end of this
            # note's own body, so the whole connector lands in the gap the
            # shortened sustain left for it.
            end_x = target_x + radius * 0.5
            start_x = max(x + max(capsule_w, head) - radius * 0.5,
                          end_x - head * SLIDE_SPAN_HEADS)
            if end_x - start_x < 2:
                return
            # Up the neck is the higher fret. Comparing frets rather than
            # pitch keeps it right on tabs that slide across a string change.
            rise = slant if target.fret > note.fret else -slant
            self._draw_technique_line(
                surface, [(start_x, cy + rise), (end_x, cy - rise)],
                TECHNIQUE_WIDTH_PX, dim,
            )
            self._draw_badge(surface, "SL", x + head,
                             self._badge_y(cy, head), head, color, dim)
            return

        stub = head * SLIDE_STUB_HEADS
        if note.slide_out:
            start_x = x + max(capsule_w, head)
            rise = -slant if note.slide_out > 0 else slant
            self._draw_technique_line(
                surface, [(start_x, cy), (start_x + stub, cy + rise * 2)],
                TECHNIQUE_WIDTH_PX, dim,
            )
        if note.slide_in:
            rise = slant if note.slide_in > 0 else -slant
            self._draw_technique_line(
                surface, [(x - stub, cy + rise * 2), (x + radius, cy)],
                TECHNIQUE_WIDTH_PX, dim,
            )

    def _draw_legato(
        self, surface: pygame.Surface, note: NoteEvent, x: float, cy: float,
        head: float, capsule_w: float, target: NoteEvent,
        target_x: float, color: tuple[int, int, int], dim: bool,
    ) -> None:
        """The hammer-on / pull-off arc, with an H or P badge over the target.

        Which one it is follows from the frets: onto a higher fret is a
        hammer-on, back to a lower one is a pull-off. The arc bows upward
        between the two fret numbers, the way tab notation ties them.
        """
        radius = head / 2
        # Between the two fret numbers, not across them: the arc ties the
        # notes together, it does not have to cover them to say so.
        start_x = x + head
        end_x = target_x + radius * 0.4
        span = end_x - start_x
        if span < 4:
            return

        lift = min(head * LEGATO_ARC_HEADS, span * 0.35)
        base = cy + radius * LEGATO_BASE_FRACTION
        points = []
        for step in range(LEGATO_ARC_STEPS + 1):
            f = step / LEGATO_ARC_STEPS
            points.append((start_x + span * f, base - lift * (4 * f * (1 - f))))
        self._draw_technique_line(surface, points, TECHNIQUE_WIDTH_PX - 1, dim)

        label = "H" if target.fret > note.fret else "P"
        self._draw_badge(surface, label, end_x, self._badge_y(cy, head),
                         head, color, dim)

    @staticmethod
    def sustain_width(duration_ms: float, pixels_per_ms: float) -> float:
        """Length of a note's sustain body, with no minimum.

        Unlike note_width this may be zero: a short note is drawn as a bare
        circle, and padding it to a minimum length would turn every note into
        a capsule and destroy the short/long distinction.
        """
        return max(0.0, duration_ms * pixels_per_ms)

    # -- Drawing --

    def _draw_lanes(self, surface: pygame.Surface, layout: _Layout) -> None:
        """Draw the fretboard band: one panel, six strings across it."""
        t = get_theme()
        board_h = 6 * layout.lane_height
        # One uniform board, not alternating bands: the banding is what made
        # the old display read as a table of rows instead of a fretboard.
        pygame.draw.rect(
            surface, t.lane_bg_even,
            (0, int(layout.lane_top), layout.screen_w, int(board_h)),
        )
        # Fret wires FIRST, so the strings lie over them the way they do on a
        # guitar. They are the landmarks the eye was missing: without them the
        # notes float in an empty band and the only way to know where you are
        # is to read the number, which is the thing that is hard to read.
        self._draw_frets(surface, layout, board_h)

        # The strings themselves, down the middle of each lane. Thicker AND
        # warmer toward the low E: one weight and one colour throws away the
        # strongest cue for which lane is which.
        for i in range(6):
            y = int(layout.lane_top + (i + 0.5) * layout.lane_height)
            tint = WOUND_TINT if i >= 6 - WOUND_STRINGS else PLAIN_TINT
            width = STRING_THICKNESS[i]
            # A wound string is drawn as a dark core with a lighter highlight
            # on top, which is what makes it read as round rather than as a
            # thick line.
            pygame.draw.line(surface, dimmed(tint, 0.45), (0, y),
                             (layout.screen_w, y), width)
            pygame.draw.line(surface, tint, (0, y - max(0, width // 3)),
                             (layout.screen_w, y - max(0, width // 3)),
                             max(1, width // 2))
        # Edges of the board, deliberately DARKER than the strings. Drawn in
        # the string colour they read as a seventh and a zeroth string.
        edge_color = dimmed(t.lane_line, 0.45)
        for edge_y in (layout.lane_top, layout.lane_top + board_h):
            pygame.draw.line(
                surface, edge_color,
                (0, int(edge_y)), (layout.screen_w, int(edge_y)), 2,
            )

    def _draw_frets(self, surface: pygame.Surface, layout: _Layout,
                    board_h: float) -> None:
        """The bar lines, drawn as fret wires across the board.

        A real fretboard's wires do not move; these do, because the board is
        what scrolls. What they give is the same thing: somewhere for the eye
        to rest between notes, and a sense of where in the bar you are without
        reading anything.

        The BAR is what gets a wire. Every beat would be a picket fence behind
        the notes, and the bar is the unit a player counts in anyway.
        """
        measures = self._timeline.measures
        if not measures:
            return
        t = get_theme()
        view_start = self._playback_ms - LEFT_MARGIN_MS
        view_end = self._playback_ms + self._visible_window_ms + RIGHT_MARGIN_MS
        # On a light board the same near-invisible line really is invisible,
        # so there it is darkened instead of lightened.
        wire = (BAR_LINE_COLOR if sum(t.lane_bg_even) < 300
                else dimmed(t.lane_line, 0.75))
        top, bottom = int(layout.lane_top), int(layout.lane_top + board_h)

        # Thin them out rather than drawing a picket fence. Every second bar,
        # then every fourth: halving keeps the lines on real bar boundaries,
        # where a fixed pixel spacing would drift off the beat and stop
        # meaning anything.
        step = 1
        if len(measures) > 1:
            spacing = ((measures[1].start_ms - measures[0].start_ms)
                       * layout.pixels_per_ms)
            while spacing > 0 and spacing * step < MIN_BAR_LINE_GAP_PX:
                step *= 2

        for index, measure in enumerate(measures):
            if index % step:
                continue
            if measure.start_ms < view_start or measure.start_ms > view_end:
                continue
            x = int(self.note_x(measure.start_ms, self._playback_ms,
                                layout.hit_zone_x, layout.pixels_per_ms))
            if x < -4 or x > layout.screen_w + 4:
                continue
            pygame.draw.line(surface, wire, (x, top), (x, bottom), 1)

    def _draw_hit_zone(self, surface: pygame.Surface, layout: _Layout) -> None:
        """The line a note's LEADING edge has to reach, plus the slack around it.

        Drawing the tolerance band as well as the line answers the question
        every player asks first — how exactly do I have to hit it — without
        anyone having to explain the timing window.
        """
        t = get_theme()
        x = int(layout.hit_zone_x)
        top = int(layout.lane_top)
        bottom = int(layout.lane_top + 6 * layout.lane_height)
        height = bottom - top

        slack_px = self._config.timing_window_ms * layout.pixels_per_ms
        if slack_px >= 2:
            band = pygame.Surface((int(slack_px * 2), height), pygame.SRCALPHA)
            band.fill((*t.hit_zone, 28))
            surface.blit(band, (x - int(slack_px), top))
        # The same six letters as the sheet's, in the same place relative to
        # the music: the line where the note is due. Here it never moves,
        # which is the easier half of the job.
        self._draw_nut(surface, x, layout.lane_top, layout.lane_height)

        # It stands PROUD of the board, top and bottom. Ending flush with the
        # edge, the line is one more vertical among the fret wires; running
        # past it, it reads as the thing the board scrolls through -- and the
        # overhang is visible even where a long note covers the line itself.
        pygame.draw.line(surface, t.hit_zone,
                         (x, top - HIT_LINE_OVERHANG_PX),
                         (x, bottom + HIT_LINE_OVERHANG_PX), 3)

    def _draw_notes(self, surface: pygame.Surface, layout: _Layout) -> None:
        t = get_theme()
        # Visible time range with margins for long notes
        view_start = self._playback_ms - LEFT_MARGIN_MS
        view_end = self._playback_ms + self._visible_window_ms + RIGHT_MARGIN_MS

        notes = self._timeline.get_notes_in_range(view_start, view_end)

        neighbour_gap = self._neighbour_gaps(notes)
        next_on_string = self._next_on_string(notes)

        # Every head first, every marking second. A fast run puts the next
        # onset closer than a head is wide, and one loop drawing head-then-
        # number per note let the following head land on top of the number
        # that was already there -- so in exactly the passage the player has
        # to read fastest, every fret number but the last was half covered.
        # Two passes cost one list and change no geometry at all.
        marks: list[tuple] = []

        for note in notes:
            # Difficulty filter: skip notes that fail
            if not self._note_passes_filter(note):
                continue

            x = self.note_x(
                note.timestamp_ms, self._playback_ms,
                layout.hit_zone_x, layout.pixels_per_ms,
            )
            # A note may never occupy more room than it has before its
            # neighbour on the same string. Tab durations regularly overlap
            # the next note, and dense passages put onsets closer together
            # than a full-size head is wide — both drew notes on top of
            # each other.
            # One head size for the whole song, chosen with the scroll speed.
            # Sizing note by note would make notes visibly change as they
            # scroll, which is the thing this display must never do.
            head = self._head_px if self._head_px is not None else layout.note_h
            radius = head / 2
            # Half-height, which is the lane's business rather than the
            # music's. Equal to the radius on a song roomy enough to keep
            # full-size heads, so those stay round.
            half_h = (self._head_h_px if self._head_h_px is not None
                      else layout.note_h) / 2
            visual_gap = head * (SLIDE_GAP_FRACTION if note.slide_to_next
                                 else SUSTAIN_GAP_FRACTION)

            # A sustain still stops short of its neighbour, so a long tab
            # duration cannot run over the next note
            gap_ms = neighbour_gap.get((note.timestamp_ms, note.string))
            gap_px = (gap_ms * layout.pixels_per_ms
                      if gap_ms is not None else float("inf"))
            body = self.sustain_width(note.duration_ms, layout.pixels_per_ms)
            if note.let_ring:
                # "let ring" does not lengthen the written value -- a
                # let-ring eighth is still an eighth -- it says the string is
                # never damped, so the note sounds until something else is
                # played on it. That is exactly the neighbour gap, which is
                # already the cap for every other note.
                #
                # And if nothing ever is, it rings to the END OF THE SONG,
                # which is a length. The gap is None for the last note on a
                # string, and taking that as the cap made the body infinite:
                # every song whose last note on any string is let-ring
                # crashed the frame on `int(inf)`.
                body = gap_px if gap_ms is not None else max(
                    0.0, (self._timeline.duration_ms - note.timestamp_ms)
                    * layout.pixels_per_ms)
            capsule_w = min(body, gap_px) - visual_gap

            # Muted notes do not ring for the length the tab wrote. A dead
            # note is a click with no sustain at all, and a palm-muted one is
            # choked; drawing either at full length promises a ring that never
            # comes, and reading a chug as a held note is how a muted riff
            # ends up played wrong.
            if note.dead:
                capsule_w = min(capsule_w, 2 * radius)
            elif note.palm_mute:
                capsule_w = min(capsule_w, head * PALM_MUTE_MAX_HEADS)

            # Skip notes fully off-screen
            if x + max(capsule_w, 2 * radius) < 0 or x > layout.screen_w:
                continue

            # Centre of the string lane this note sits on
            cy = layout.lane_top + (note.string - 0.5) * layout.lane_height

            # Color: feedback color if matched, dimmed if past the hit zone
            # Grey for an open string: the lane already says which string it
            # is, so the colour can say the thing the position cannot.
            base_color = (OPEN_STRING_COLOR if note.fret == 0 and not note.dead
                          else STRING_COLORS.get(note.string, (180, 180, 180)))
            # A note is not OVER because the clock passed it. It is over when
            # the matcher has finished with it -- and the matcher cannot have
            # finished that soon: the strike is still inside the hit window
            # and the late window beyond it, and a chord verdict trails its
            # strike by ~380 ms by design. Dimming on the clock drew the whole
            # width of the window as "already missed", which is the dark flash
            # before the green the player reported as distracting. It was not
            # a glitch; it was the app showing a state it had no business
            # showing.
            verdict_colour = None
            if self._audio_enabled and self._matcher is not None:
                state = self._matcher.get_note_state(note)
                past_hit_zone = state is not MatchType.PENDING
                name = _TAB_VERDICT_COLOURS.get(state)
                if name is not None:
                    verdict_colour = getattr(t, name)
            else:
                # Nothing is coming to decide it, so the clock is the only
                # answer there is.
                past_hit_zone = note.timestamp_ms < self._playback_ms
            if self._audio_enabled:
                color = self._drained(note, self._feedback.get_note_color(
                    note, base_color, self._playback_ms, past_hit_zone,
                    verdict_colour,
                ))
            else:
                color = dimmed(base_color) if past_hit_zone else base_color

            # One shape for every note: a rounded rectangle, as round as its
            # HEIGHT allows. A short note is then a circle and a sustained
            # one a capsule, and the curvature is identical -- which is the
            # point. The note's LEADING EDGE is at its own time, so the
            # moment to play is when the start of the shape reaches the hit
            # line, not its middle, which put the cue half a note late.
            #
            # The corner used to be `min(radius, half_h)` -- half the head's
            # WIDTH. Since the head is squeezed sideways to buy look-ahead
            # while keeping the lane's height, that made every wide note less
            # rounded than the short ones beside it, and a long note read as
            # a box. The curvature is the height's business and nothing
            # else's; pygame clamps it to half the shorter side by itself, so
            # a head narrower than it is tall stays a capsule rather than
            # growing corners.
            draw_w = max(1, int(max(capsule_w, 2 * radius)))
            draw_h = max(1, int(2 * half_h))
            surface.blit(_head_surface(draw_w, draw_h, color, t.note_border),
                         (int(x), int(cy - half_h)))
            marks.append((note, x, cy, head, radius, half_h, capsule_w,
                          base_color, past_hit_zone))

        # Technique marks and the fret number go OVER every head, not only
        # over their own. They live inside the note rather than arcing out of
        # the lane, so drawing them underneath would hide them behind the
        # note they describe -- and drawing them before the NEXT note's head
        # hid them just as surely.
        for (note, x, cy, head, radius, half_h, capsule_w,
             base_color, past_hit_zone) in marks:
            following = None
            target_x = None
            if (note.slide_to_next or note.hammer_to_next
                    or note.slide_in or note.slide_out):
                following = next_on_string.get((note.timestamp_ms, note.string))
                if following is not None:
                    target_x = self.note_x(
                        following.timestamp_ms, self._playback_ms,
                        layout.hit_zone_x, layout.pixels_per_ms,
                    )
            if note.slide_to_next or note.slide_in or note.slide_out:
                self._draw_slide(surface, note, x, cy, head, capsule_w,
                                 following, target_x, base_color, past_hit_zone)
            if note.hammer_to_next and following is not None and target_x is not None:
                self._draw_legato(surface, note, x, cy, head, capsule_w,
                                  following, target_x, base_color, past_hit_zone)
            if note.bend:
                self._draw_bend(surface, note, x, cy, head, capsule_w,
                                base_color, past_hit_zone)

            # "PM" over the note that opens a muted run, unless that note is
            # already wearing a technique badge -- two discs in one place read
            # as neither, and which pitch the note does is the more urgent of
            # the two.
            has_technique_badge = bool(
                note.bend or note.slide_to_next or note.slide_in or note.slide_out
            )
            if ((note.timestamp_ms, note.string) in self._palm_mute_starts
                    and not has_technique_badge):
                self._draw_badge(surface, "PM", x + head,
                                 self._badge_y(cy, head, half_h), head,
                                 base_color, past_hit_zone)

            # Fret number centred in the head, sized to the head it sits in —
            # a fixed size spills out of the shrunken heads of a fast run.
            # A dead note shows the X the tab shows: its fret says where the
            # hand goes, not which note comes out, and printing the digit
            # invites the player to actually fret it.
            fret_font = self._fret_font(radius, half_h, self._fret_digits)
            fret_label = "X" if note.dead else str(note.fret)
            fret_text = fret_font.render(fret_label, True, t.note_text)
            if fret_text.get_width() <= 2 * radius:
                tx = int(x + radius) - fret_text.get_width() // 2
                ty = int(cy) - fret_text.get_height() // 2
                outline = fret_font.render(fret_label, True, (0, 0, 0))
                for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                    surface.blit(outline, (tx + dx, ty + dy))
                surface.blit(fret_text, (tx, ty))

    # Sizes the footer will try, largest first. A shortcut nobody can read
    # because the line ran off the window is a shortcut nobody has.
    FRAME_SAMPLES = 3600          # a minute of frames at 60 Hz
    FOOTER_FONT_SIZES = (14, 13, 12, 11, 10)

    # -- What the HUD says, as data, so it can be tested without a screen --

    def tuning_segments(self) -> list[tuple[str, str, int]]:
        """The tunings worth offering, as (notes, role, shift) low to high.

        The SHIFT is what makes the strip clickable: a choice you can press
        has to carry what it chooses, and deriving it a second time from the
        letters would be two readers of one list -- the fault this file has
        paid for at the repeats, at the transpose and at the shifted keys.

        Role is "played", "written", "both" or "other", and the drawing turns
        that into a colour and a star. One line, six letters a tuning, so the
        whole question "what is my guitar in, what was this written in, and
        what else can I play it as" is answered by looking rather than by
        pressing R to find out -- which reloads the song and costs seconds.

        The window is bounded by what a guitarist would actually do:

        - **At most one step DOWN**, because further down is a floppy string
          and a fret that buzzes, not a choice.
        - **Up to three steps UP**, ending at the standard-shaped tuning
          (EADGBE, or DADGBE for a song written in a drop shape) -- the top
          of the reachable list is that tuning by construction.
        - **Never more than five**, and the two that must survive the trim
          are the one being PLAYED and the one it was WRITTEN in. Anything
          else is a suggestion; those two are facts.
        """
        order, here = self._tuning_order()
        if not order:
            return []
        written = next((i for i, (_, shift) in enumerate(order) if shift == 0),
                       here)
        low, high = min(here, written), max(here, written)
        start = max(0, low - TUNINGS_BELOW)
        end = min(len(order) - 1, max(here + TUNINGS_ABOVE, high))
        while end - start + 1 > TUNINGS_SHOWN:
            # Trim the suggestions first, from whichever end has one to
            # spare; only if both facts cannot fit does anything real go.
            if start < low:
                start += 1
            elif end > high:
                end -= 1
            elif written > here:
                end -= 1
            else:
                start += 1

        base = self.written_tuning()
        out = []
        for i in range(start, end + 1):
            shift = order[i][1]
            notes = tuning_notes({s: v + shift for s, v in base.items()})
            if i == here and i == written:
                role = "both"
            elif i == here:
                role = "played"
            elif i == written:
                role = "written"
            else:
                role = "other"
            out.append(("".join(notes), role, shift))
        return out

    def _latency_line(self) -> tuple[str, str] | None:
        """The strike-timing offset (K), as (text, theme colour name).

        Shown even at zero with nothing measured yet: it used to vanish in
        exactly that state, which is the state Shift+K produces -- so the one
        key whose whole job is to put the offset back to zero looked like it
        had done nothing at all.

        **It used to be called "Sync:", and it sits in the SYNC panel one
        line under the recording's sync.** So the player read *"Sync: -108 ms
        — play on, still measuring"* as the recording still being lined up
        and reported the recording as out of sync. It is a different
        measurement of a different thing: how late HIS PLAYING reaches the
        app through the microphone and the sound card. Nothing here touches
        the recording. Two things called Sync in one panel is the panel's
        fault, not the player's.
        """
        offset = self._config.audio_latency_offset_ms
        if self._audio_enabled and self._matcher is not None:
            err = self._matcher.median_timing_error_ms()
            if err is not None:
                # Spread separates the two timing problems: a big error with
                # a small spread is latency and K fixes it; a big spread
                # means the strikes disagree with each other and no offset
                # can help.
                spread = self._matcher.timing_spread_ms()
                spread_text = f"  ±{int(spread):d} ms" if spread is not None else ""
                return (f"Your playing: {int(offset):+d} ms (K)  |  strikes "
                        f"{int(abs(err)):d} ms {'late' if err > 0 else 'early'}"
                        f"{spread_text} {self._sync_advice()}",
                        "hud_accent" if abs(err) > 20 else "hud_text")
        return (f"Your playing: {int(offset):+d} ms (K)  "
                f"{self._sync_advice()}", "hud_text")

    def sync_block_lines(self) -> list[tuple[str, str]]:
        """Everything about lining sound up against the notes, in one place.

        Six lines of it were spread down the left column and across the
        bottom, permanently, on a screen whose whole point is reading music.
        None of it is needed while playing and all of it is needed while
        syncing, which is what a panel behind a key is for.
        """
        out: list[tuple[str, str]] = []
        backing = self._backing_offset()
        if abs(backing) > 0.5:
            out.append((f"Backing: {int(backing):+d} ms (N/M)", "hud_accent"))
        mp3 = self._mp3_hud_text()
        if mp3:
            out.append((mp3, "hud_accent"))
        tail = self._silent_tail()
        if tail is not None:
            # The number the player keeps comparing against YouTube. A tab
            # padded out to the end of the sheet runs minutes past its last
            # note, and the clock says so with no explanation -- "Die
            # Songdauer passt noch immer nicht zusammen. Hab ich noch immer
            # das falsche GP?"
            last, bars = tail
            out.append((f"SYNC   this tab runs to "
                        f"{format_time(self._timeline.duration_ms)} but its "
                        f"last note is at {format_time(last)} — {bars} empty "
                        f"bars at the end", "hud_text"))
        out.append((f"SYNC   source: {SYNC_SOURCE_WORDS[self._sync_source()]}"
                    + (f"   |   Songsterr {self._songsterr_id()} stored"
                       if self._songsterr_id() else
                       "   |   no Songsterr link (Ctrl+U pastes one)")
                    + "   |   Alt+S changes it", "hud_accent"))
        source_video = self._source_video_line()
        if source_video:
            out.append((f"SYNC   {source_video}", "hud_text"))
        latency = self._latency_line()
        if latency:
            out.append(latency)
        standing = self._recording_sync_line()
        if standing:
            out.append((standing, "hud_text"))
        if self._auto_sync_line():
            out.append((self._auto_sync_line(), "hud_accent"))
        else:
            out += [(line, "hud_accent") for line in self._sync_lines]
            beyond = self._beyond_sync_line()
            if beyond:
                out.append((beyond, "feedback_close"))
        return out

    def _source_video_line(self) -> str:
        """Which recording Songsterr's bar map was timed against.

        The cheapest sync fix a song can have, and it was unreadable: the
        video id has been in the map cached beside the tab since the
        download screen first wrote one, `main_entry` says in its own
        docstring that it is *"the video to take"*, and nothing showed it.

        It is also the answer to *"wieso haben die Songs bei Songsterr mit
        MP3 Background nicht das gleiche Problem?"* -- their player plays
        that video, so there is no constant to find and nothing missing to
        bridge. `Ctrl+C` copies the screen, so the URL is reachable from
        here without a text field.

        Read ONCE per song: the panel is redrawn every frame while it is
        open and this touches the disk.
        """
        if self._source_video is None:
            self._source_video = ""
            if self._song_path:
                from pickhero.tabs import songsterr
                try:
                    self._source_video = songsterr.source_video_line_for(
                        self._song_path, len(self._timeline.measures))
                except Exception:              # noqa: BLE001
                    # A detail line is never worth losing the panel over,
                    # which is the rule `describe_tab` already follows.
                    self._source_video = ""
        return self._source_video

    def _recording_sync_line(self) -> str:
        """Where the RECORDING's sync stands, when nothing has just measured.

        The panel listed the source and the stored Songsterr id and stopped,
        which reads like everything is set -- and the player could not tell a
        song that had been measured from one that never had. He asked the
        question straight out: *"Ist das die bar map? Es ist leider nicht
        Sync."* Neither line was about the recording at all.

        So the state is said. Nothing here measures anything; it reports what
        is on disk, which is the one thing the panel could not do.
        """
        if self._auto_sync_thread is not None or self._sync_lines:
            return ""                      # a live answer outranks a stored one
        if not self._mp3_path():
            return ""                      # no recording, nothing to line up
        points = self._mp3_anchors()
        fixes = self._mp3_corrections()
        if not points and not fixes:
            return ("SYNC   the recording is NOT lined up yet — "
                    "Ctrl+S measures it")
        if not points:
            # Corrected by ear and never measured, which is a state of its
            # own: `Ctrl+S` would not replace anything, it would do the
            # measuring for the first time.
            return (f"SYNC   lined up by ear only: {len(fixes)} correction(s)"
                    f"   |   Ctrl+S measures it")
        covered = format_time(max(t for t, _ in points))
        by_ear = (f", {len(fixes)} correction(s) by ear" if fixes else "")
        # WHICH measurement, because the two are followed differently: a
        # made map may bend as far as a held bar needs, a found one may not.
        made = getattr(self._config, "mp3_map_is_made", None)
        how = ("made" if made and made(self._song_key) else "heard")
        return (f"SYNC   lined up ({how}): {len(points)} measured points "
                f"out to {covered}{by_ear}   |   Ctrl+S measures again")

    def _toggle_sync_block(self) -> None:
        """S: show what is going on with the sound, or put it away again."""
        self._show_sync = not self._show_sync
        self._say("Sync panel open (S)" if self._show_sync
                  else "Sync panel closed (S)")

    def _left_notes(self) -> list[tuple[str, str]]:
        """The short lines under the tuning: only what is NOT the default.

        Every one of these is a setting that changes how the song scores and
        that nothing else on screen would mention -- the fret filter left on
        by accident cost this project a session. A permanent line saying
        everything is normal is a line nobody reads.
        """
        out: list[tuple[str, str]] = []
        filter_text = self._filter_hud_text()
        if filter_text:
            out.append((filter_text, "hud_accent"))
        if self._chord_partial_credit != self._config._default_chord_partial_credit:
            out.append(("Chords: strict" if self._chord_partial_credit
                        else "Chords: easy", "hud_accent"))
        if not getattr(self._config, "chord_verify", True):
            out.append(("Strings: off (J)", "hud_accent"))
        # Loud when it happens, absent otherwise. A machine that loses
        # buffers loses notes at random, which looks exactly like bad
        # detection or bad playing and is neither.
        if (self._audio_enabled and self._audio_capture is not None
                and getattr(self._audio_capture, "dropped_buffers", 0)):
            out.append((f"Audio dropouts: {self._audio_capture.dropped_buffers}"
                        "  — close other programs", "feedback_miss"))
        # A recording nobody can see running is a recording nobody stops, and
        # it writes 88 kB a second. In the streak colour rather than the
        # accent: half this panel is already drawn in the accent, and this is
        # a state the player has switched on rather than a reading.
        take = self.take_line()
        if take:
            out.append((take, "feedback_streak"))
        return out

    def footer_segments(self) -> list[tuple[str, str]]:
        """The one line of keys that stays on screen, as (text, colour name).

        Everything else moved into H. Twenty-three shortcuts along the bottom
        of a screen you are trying to read music off are not a help system,
        they are wallpaper -- and the ones that matter while playing are the
        ones whose STATE you need to see, which is why each of these carries
        its value and lights up when it is not at rest.
        """
        meta = self._timeline.metadata
        pct = int(self._tempo_factor * 100)
        on = "hud_accent"
        off = "hud_text"

        # What the size BOUGHT, not just what it is set to. On the sheet that
        # is bars on a row, on the page which page of how many, on the board
        # the seconds of song in sight -- the number actually being traded,
        # in the entry for the key that trades it. All three used to be
        # captions across the top of the music, which is read once.
        if self._view == "hybrid":
            # Bars-per-row is NOT written here, tempting as it is. It comes
            # out of the layout, the layout is sized from the room left after
            # this footer, and a longer footer can need a second line -- so
            # the number would change the room it was measured in. Caught by
            # the test that says the sheet is laid out once: it was laid out
            # twice, at 44.4 px and then 44.5. The bar numbers are on the
            # screen anyway, which is where a player would count them.
            size = f"{sheet.ZOOM_STEPS[self._sheet_zoom]:.2f}x"
            sized = self._sheet_zoom != sheet.ZOOM_DEFAULT
        elif self._view == "tab":
            size = f"zoom {self._tab_zoom + 1}"
            if self._tab_pages[1]:
                size += f", page {self._tab_pages[0]}/{self._tab_pages[1]}"
            sized = self._tab_zoom != 2
        else:
            size = (f"{self._scroll_factor():.1f}x, "
                    f"{self._visible_window_ms / 1000.0:.1f} s ahead")
            sized = abs(self._scroll_factor() - 1.0) > 0.01

        def state(player, muted) -> str:
            if player is None:
                return "—"
            return "off" if muted else "on"

        backing = state(self._midi_player, self._backing_muted)
        guide = state(self._guide_player, self._guide_muted)
        # A dash where there is no file, the same as the other two: it is the
        # answer to "why does pressing it do nothing", and U looking removed
        # is a thing this player has already reported once.
        mp3 = ("U: MP3 —" if self._mp3_player is None
               else f"U: MP3 {'off' if self._mp3_muted else 'on'}")
        window = int(self._config.timing_window_ms)
        # The sync panel is shut, so anything urgent inside it has to reach
        # the outside somehow. One coloured word is the whole signal.
        sync_colour = ("feedback_close" if self._beyond_sync_line()
                       else on if self._show_sync else off)
        skip = self._skip_offer()
        return [
            ("SPACE: play/pause", on if self._playing else off),
            (f"PgDn/PgUp: Tempo {meta.tempo} BPM ({pct}%)",
             on if pct != 100 else off),
            (f"A: Audio {'on' if self._audio_enabled else 'off'}",
             on if self._audio_enabled else off),
            (f"B: My Part {guide}", on if guide == "on" else off),
            (f"Shift+B: Band {backing}", on if backing == "on" else off),
            (mp3, on if mp3.endswith("on") else off),
            (f"+/- Size ({size})", on if sized else off),
            (f"G: {window} ms",
             on if window != int(config_module.Config().timing_window_ms)
             else off),
            (f"Shift+C: Chords {CHORD_LEVEL_NAMES[self._chord_level]}",
             on if self._chord_level != CHORD_BLOCKS else off),
            (f"Shift+T: View {VIEW_SHORT[self._view]}", off),
            (self._skip_label(skip), on if skip else off),
            ("S: Sync", sync_colour),
            ("H: help", on if self._show_help else off),
        ] + (
            # Wait mode can stop the picture dead and said so nowhere a
            # player can read while playing: only in H and in the settings
            # screen, both of which are shut. It cost a week -- two run logs
            # of "the bar hangs, then moves briefly, then hangs", a laptop
            # restarted twice, and `wait_mode True` in both. And because it
            # is stored rather than per song, one accidental press holds
            # every song over every restart, which is why it read as a
            # machine fault rather than a setting.
            #
            # Only while it is ON, the same rule as Q beside it: an entry
            # that would say "off" on every song ever played is the
            # wallpaper this footer was cut down to remove, and "off" is
            # the state that needs no explaining. Appearing IS the signal.
            [("W: Wait on", on)]
            if self._wait_mode else []
        ) + ([("Q: Simple on", on)] if self._simplified else [])

    def _simplify_help(self) -> str:
        """What Q is set to AND what it is worth on this song."""
        drop, total = self._simplify_drops
        if not total:
            return "—"
        share = f"{100 * drop / total:.0f} %"
        if self._simplified:
            return f"on — {drop} of {total} notes left out ({share})"
        if not drop:
            return "off — nothing is doubled here"
        return f"off — would leave out {drop} of {total} ({share})"

    @staticmethod
    def _fit_line(font, text: str, width: int, colour) -> pygame.Surface:
        """Render a line, shrinking the middle away until it fits.

        Seventeen sync points do not fit across a window, and a line drawn
        wider than the screen is centred so BOTH ends are cut -- the first
        point and the last, which are the two that matter most.
        """
        surface = font.render(text, True, colour)
        if surface.get_width() <= width or len(text) < 8:
            return surface
        keep = len(text)
        while keep > 8:
            keep -= max(1, keep // 20)
            half = keep // 2
            shortened = text[:half] + " … " + text[-(keep - half):]
            surface = font.render(shortened, True, colour)
            if surface.get_width() <= width:
                break
        return surface

    def _footer_block(self, layout: _Layout, segments=None):
        """The footer's lines, its spacing, and where the block starts.

        Measured rather than assumed, and shared, because two callers need
        the same answer at different moments: the footer draws it, and the
        sheet and page views have to know how much room is left BEFORE they
        lay a row out. A constant was tried and the page ran into the keys.

        Segments rather than a string, because each entry carries its own
        colour: an entry lights up when the thing it names is not at rest,
        and that is the whole reason the line is worth the space it takes.
        """
        return self._footer_geometry(layout.screen_w, layout.screen_h, segments)

    def _footer_geometry(self, w: int, h: int, segments=None):
        """The same answer from a bare width and height.

        The strip along the bottom stacks on the footer and has to know where
        it starts before there is a layout to ask -- and a second copy of the
        wrapping would be two answers to one question, which is how the footer
        and the sync panel came to be drawn over each other.
        """
        segments = (self.footer_segments() if segments is None else segments)
        for size in self.FOOTER_FONT_SIZES:
            font = _get_font("arial", size)
            rows = _wrap_segments(font, segments, w - 16)
            if len(rows) == 1:
                break
        line_h = font.get_height() + 2
        return font, rows, line_h, h - 4 - line_h * len(rows)

    @property
    def links(self) -> clickable.Links:
        """The underlined keys a click may land on, for the App to ask.

        The run comparison owns the whole screen while it is up, so its
        footer's keys are the ones on offer -- the same rule its keyboard and
        mouse already follow, and the reason this is a property rather than
        the attribute.
        """
        return self._stats.links if self._stats.open else self._links

    def _blit_footer_lines(self, surface: pygame.Surface,
                           layout: _Layout) -> int:
        """Centre the footer, shrinking and WRAPPING until it fits.

        Shrinking alone was never enough: a line drawn wider than the screen
        is centred, which cuts BOTH ends -- measured on the player's own
        screenshot, the first entry and the last were simply not there, and
        a shortcut nobody can see is a shortcut nobody has.

        Returns the y the block STARTS at, because whatever stacks above it
        has to know where it ends.

        Every key word in it is underlined and clickable. The entry is parsed
        with its key LEADING, which is the convention this line has always
        followed -- so "E: Skip" is a button without anything being declared
        twice, and a thirteenth entry added later is one too.
        """
        t = get_theme()
        font, rows, line_h, top = self._footer_block(layout)
        y = top
        for row in rows:
            width = _segments_width(font, row)
            x = layout.screen_w // 2 - width // 2
            for text, colour in row:
                x += clickable.blit(surface, font, text, x, y,
                                    getattr(t, colour), self._links, lead=True)
            y += line_h
        return top

    def _tab_room(self, layout: _Layout) -> tuple[int, int]:
        """(top, height) of the space the page may use, clear of the text.

        The HUD is text with no ground of its own, so anything drawn under it
        is simply lost -- which is what the player's screenshot showed. The
        block above is a known number of lines; the one below is the footer
        plus whatever sync lines are standing, and both are measured here
        rather than guessed at.
        """
        _, _, _, footer_top = self._footer_block(layout)
        # The sync panel is NOT counted, deliberately. Counting it made the
        # music RE-FLOW when S was pressed: less room, a smaller head, more
        # bars on a row, different line breaks -- the page turned into a
        # different page while you were looking at it. It is an overlay
        # instead, drawn over the bottom of the sheet, which is the part you
        # are not reading while you are lining a recording up.
        #
        # What IS counted is the one-line status note above it, and a gap.
        bottom = footer_top - 18 - 6 - strip.STRIP_BAND
        top = self._hud_top_used() + TAB_TOP_GAP
        return top, max(1, bottom - top)

    # -- The strip along the bottom ---------------------------------------

    def _take_strip_loop(self) -> None:
        """Turn a right-drag across the strip into a loop, and go there.

        Three things happen and the fourth deliberately does not: the markers
        are set, the loop is switched on, and the song jumps to the start of
        the passage -- **but nothing starts playing.** *"Loop setzen,
        hinspringen, warten."* A view that began playing the moment the
        button came up would spend the first seconds of the passage while the
        fretting hand was still on its way to the mouse, and score them as
        missed.

        A drag shorter than `_enforce_min_loop` allows is left to that rule;
        a click without a drag is not a passage and does nothing at all,
        because the right button is also how a mouse gets put down.
        """
        first, last = self._strip_loop_from, self._strip_loop_to
        self._strip_loop_from = self._strip_loop_to = None
        if first is None or last is None or abs(last - first) < 1.0:
            return
        self.take_passage(min(first, last), max(first, last))

    def take_passage(self, start_ms: float, end_ms: float) -> None:
        """Loop this stretch, go to its start, and wait there.

        One implementation, because two things now mark a passage -- the
        strip under the song and the comparison of two runs -- and a second
        copy would be a second answer to what marking one means.
        """
        # The old END has to go first. `_set_loop_start` swaps the two when
        # the new start is past the end still standing, so marking a LATER
        # passage than the one already looped came out as a loop from the old
        # end to the new start -- a stretch nobody chose. Found by walking
        # from one mistake to the next one after it.
        self._loop_end_ms = None
        self._set_loop_start(start_ms)
        self._set_loop_end(end_ms)
        self._loop_enabled = True
        if self._playing:
            self.toggle_play()          # land with the hands free
        self.seek(self._loop_start_ms)
        self._say(self.passage_keys("Loop set"))

    def passage_keys(self, lead: str) -> str:
        """What to press once a passage has been marked.

        *"Zurueck geht es nicht -> ESC beendet den Song."* Landing a passage
        CLOSES the stats overlay -- rightly, because marking one is how you
        get to play it -- and the only thing on screen then was "SPACE plays
        it". So the two keys that carry on from there were reachable and
        unnamed, and the key under his finger was the one that leaves the
        song. One sentence, said by every path that marks a passage.
        """
        return f"{lead} — SPACE plays it · Shift+P drills it · Shift+D Stats"

    # -- the drill --------------------------------------------------------

    def start_drill(self, start_ms: float, end_ms: float,
                    where: str = "") -> None:
        """Walk this passage up the ladder: slow, twice clean, faster.

        Everything the drill needs was already here -- the loop, the practice
        speed, the wait-mode landing and a verdict per note. What is new is
        the SESSION over the top of them, which is `pickhero/drill.py`.
        """
        if self._drill is not None and not self._drill.finished:
            # Restore the speed from the drill being replaced, or the second
            # drill would remember the first one's ladder step as "normal".
            self.set_tempo_factor(self._drill.restore_tempo, by_hand=False)
        self._drill = drill_mod.Drill(
            start_ms=start_ms, end_ms=end_ms, where=where,
            restore_tempo=self._tempo_factor)
        self.take_passage(start_ms, end_ms)
        self.set_tempo_factor(self._drill.tempo, by_hand=False)
        self._say(f"Drill — SPACE plays it at "
                  f"{int(round(self._drill.tempo * 100))} %")

    def _drill_step(self, delta: int) -> None:
        """Move the drill's ladder step because the PLAYER said so.

        The speed moves through `set_tempo_factor(by_hand=False)`, or the
        drill would end itself on the very keypress that is meant to steer
        it -- which is the whole point of that flag.
        """
        if self._drill is None or self._drill.finished:
            return
        if not self._drill.move_step(delta):
            self._say("Drill — already at the "
                      + ("top" if delta > 0 else "bottom") + " of the ladder")
            return
        self.set_tempo_factor(self._drill.tempo, by_hand=False)
        self._say(f"Drill — {int(round(self._drill.tempo * 100))} %, "
                  f"{drill_mod.CLEAN_PASSES} clean passes from here")

    def has_loop(self) -> bool:
        """Is there a stretch set for `Shift+P` to walk up the ladder.

        One definition, because the stats overlay has to ask the same
        question before it decides what `Shift+P` is pointing AT -- and two
        readings of "is a loop set" is how one of them comes to drill
        something the other says is not there.
        """
        start, end = self._loop_start_ms, self._loop_end_ms
        return start is not None and end is not None and end > start

    def drill_current_loop(self) -> bool:
        """Walk the loop that is SET up the ladder. True when it started.

        *"Wie kann ich im Drill mit dem Zeiger wohin springen, um zu
        markieren?"* -- the keys for that already existed: the arrows move
        the playhead by a beat, a bar or thirty seconds, and `I` and `O` set
        the ends. What was missing is the one that drills what they marked,
        so this is a way IN to the ladder and not a second way to mark a
        passage: `start_drill` is the same call `Shift+N` makes in the stats
        overlay.

        It ANSWERS rather than only refusing, because the stats overlay
        covers this screen's status note: a refusal said here while that is
        up is a sentence nobody can see, which is exactly how this key came
        back as *"funktioniert nicht"*.
        """
        if not self.has_loop():
            self._say("Set a loop first — I and O, or right-drag the strip")
            return False
        start, end = self._loop_start_ms, self._loop_end_ms
        self.start_drill(start, end, self._bars_between(start, end))
        return True

    def _bars_between(self, start_ms: float, end_ms: float) -> str:
        """"bars 12-14" for a stretch of song, or empty where it has none."""
        measures = getattr(self._timeline, "measures", None) or []
        inside = [m.index for m in measures
                  if m.end_ms > start_ms and m.start_ms < end_ms]
        if not inside:
            return ""
        first, last = min(inside) + 1, max(inside) + 1
        return f"bar {first}" if first == last else f"bars {first}-{last}"

    def _end_drill(self, note: str = "", restore: bool = True) -> None:
        """Stop the drill and put the practice speed back.

        `restore` is false where the speed is the very thing being set by
        hand: putting it back there would undo the keypress that ended the
        drill, which is a key that looks broken.
        """
        if self._drill is None:
            return
        back = self._drill.restore_tempo
        self._drill = None
        # A breath left standing would hold a song with no drill in it.
        if self._breath_s > 0.0:
            self._release_breath()
        if restore and abs(back - self._tempo_factor) > 1e-6:
            self.set_tempo_factor(back, by_hand=False)
        if note:
            self._say(note)

    def _hold_breath(self, seconds: float = LOOP_BREATH_S) -> None:
        """Stand still where the song is for `seconds`.

        The recording is SUSPENDED rather than stopped: `pause` means the
        next start is a `play(start=)`, which decodes the file up to that
        point -- seconds of frozen picture four minutes into a song, and this
        happens at every turn of a loop a few seconds long. `set_suspended`
        costs nothing and its position stands still while it is held, so
        nothing has to be seeked again when the breath is over.

        The MIDI backing needs nothing: it only sounds where `update()` plays
        its events, and the breath returns before that.
        """
        self._breath_s = seconds
        for player in self._midi_all():
            player.pause()
        if self._mp3_player is not None:
            self._mp3_player.set_suspended(True)

    def _rewind_for_pause(self) -> float | None:
        """Give up to `PAUSE_REWIND_ONSETS` onsets back, at most a bar.

        Returns where we were. None when nothing was given back, and that is
        most of the reasons:

        * the count-in is running, so there is no run to rewind into;
        * a seek chose this spot and nothing has been played since, so a
          key must not undo the key before it;
        * there are not that many onsets behind the playhead yet;
        * the last bar holds no stroke at all -- a pause inside a rest, where
          there is nothing to count into and nothing to give back;
        * a loop is on and its start is already in front of the target --
          rewinding past it would be undone by the loop on the next frame.

        *"Wenn dazwischen leere Takte sind, dann macht das keinen Sinn.
        Spring max. einen Takt zurueck und wenn es geht mind. 3 Toene."*
        Three onsets back can be half a minute of rest -- the material to
        hand holds inner rests of 12 s and outros of 52 -- and giving that
        back is not giving a passage back, it is losing your place. So the
        bar is a CAP and three onsets is the aim: the earliest onset still
        inside the cap wins, which also means the landing is always ON a
        note rather than in a hole.

        Onsets are read off the notes the SCREEN shows: a note a filter hides
        is not an onset the player can see, so it cannot be one of the three
        they are counting back.
        """
        was = self._playback_ms
        if was <= 0.0:
            return None
        # Not spent here. A resume is not playing: seek, resume, play
        # nothing, pause, resume -- and the player still has not left the
        # spot they chose, so there is nothing to give back.
        if self._position_chosen:
            return None
        onsets = sorted({n.timestamp_ms for n in self._timeline.notes
                         if n.timestamp_ms < was
                         and self._note_passes_filter(n)})
        if len(onsets) < PAUSE_REWIND_ONSETS:
            return None
        # The hard floor: a place the song is not allowed to be. The cap is
        # softer -- it chooses which onsets are reachable, and the lead-in is
        # then allowed to step past it, because a quarter of a second is not
        # music and landing ON the onset would have the note due the instant
        # the countdown ends. That is what PAUSE_REWIND_LEAD_MS was measured
        # to prevent.
        floor = 0.0
        if self._loop_start_ms is not None and self._loop_enabled:
            floor = max(floor, self._loop_start_ms)
        cap = floor
        bar = self._bar_ms_at(was)
        if bar is not None:
            cap = max(cap, was - bar)
        reachable = [t for t in onsets[-PAUSE_REWIND_ONSETS:] if t >= cap]
        if not reachable:
            return None
        target = max(floor, reachable[0] - PAUSE_REWIND_LEAD_MS)
        if target >= was:
            return None
        self._playback_ms = target
        # A rewind CHOOSES this spot in exactly the sense a seek does -- the
        # app put the playhead here and the player has not played since -- so
        # it arms the same flag, and a strike spends it. Without that every
        # further resume rewound again from the spot the last one landed on:
        # measured, five pause/resumes with nothing played went 2.57 bars
        # back, and one press of space too early during the count-in cost a
        # whole bar. *"Ab und zu springt es weiter zurueck."*
        self._position_chosen = True
        self._pause_rewinds += 1
        return was

    def _release_breath(self) -> None:
        """Start the passage again: the backing, then the clocks.

        The anchor is ARMED here and taken on the next frame, which is the
        one instant where song time and audio time both describe the present.
        Without it every strike of the pass would be out by the whole breath.
        """
        self._breath_s = 0.0
        for player in self._midi_all():
            player.seek(self._backing_ms(self._playback_ms))
        if self._mp3_player is not None and self._mp3_plays():
            self._mp3_player.set_suspended(False)
        if self._audio_enabled and self._playing:
            self._reanchor_audio_clock()

    def _drill_marks(self) -> str:
        """The verdicts of the drilled passage, as run characters.

        Built through `runs.encode` rather than counted here, so the
        drill, the stored history and "most frequent errors" cannot come to
        mean different things by a mistake.
        """
        if self._matcher is None or self._drill is None:
            return ""
        marks = []
        for note in self._timeline.notes:
            if not (self._drill.start_ms <= note.timestamp_ms
                    < self._drill.end_ms):
                continue
            kind = _RUN_VERDICT.get(self._matcher.get_note_state(note))
            checked = kind is not None and not self._matcher.unreliable(note)
            marks.append((kind, checked))
        return runs.encode(marks)

    def _drill_pass(self) -> None:
        """Score the pass that has just ended, at the loop turn.

        Called BEFORE `forget_from` spends the verdicts, which is the whole
        reason this lives in the loop branch rather than anywhere tidier.
        """
        if self._drill is None or self._drill.finished:
            return
        step_before = self._drill.step
        wrong, judged = drill_mod.count(self._drill_marks())
        outcome = self._drill.record(wrong, judged)
        if outcome == drill_mod.NOTHING:
            self._say("Drill: nothing was heard that time — is the audio on?")
            return
        # The HUD line above the staff already says the passage, the speed
        # and how far along -- so what is left to SAY is what this one pass
        # was. A note repeating what is already on screen is the wallpaper
        # the HUD was cut down to remove.
        if outcome == drill_mod.WRONG:
            plural = "" if wrong == 1 else "s"
            self._say(f"{wrong} note{plural} wrong of {judged} — again")
            return
        if self._drill.finished:
            where = f"{self._drill.where} " if self._drill.where else ""
            self._end_drill(f"Drill done — {where}clean at 100 %")
            return
        if self._drill.step != step_before:
            self.set_tempo_factor(self._drill.tempo, by_hand=False)
            self._say(f"Clean — up to {int(round(self._drill.tempo * 100))} %")
            return
        self._say(f"Clean — {self._drill.clean} of "
                  f"{drill_mod.CLEAN_PASSES} at this speed")

    def _strip_rect(self, w: int, h: int) -> pygame.Rect:
        """The whole band: the numbers and the miniature side by side.

        Stacked on the MEASURED top of the footer rather than at a fixed
        height, because the footer wraps -- that is the fault this screen has
        already been fixed for twice, at the sync panel and at the completion
        overlay. What the band takes out of the music is a constant; where it
        is drawn is measured.
        """
        _, _, _, footer_top = self._footer_geometry(w, h)
        top = footer_top - strip.STRIP_GAP - strip.STRIP_HEIGHT
        return pygame.Rect(strip.STRIP_SIDE_PAD, top,
                           max(1, w - 2 * strip.STRIP_SIDE_PAD),
                           strip.STRIP_HEIGHT)

    def _strip_has_numbers(self) -> bool:
        """Whether a column is kept beside the miniature for the score.

        Asked of the AUDIO and not of the score, deliberately, even though it
        leaves the column blank until the first note is judged. The miniature
        starts where this column ends, so a column that appeared when the
        first verdict landed would slide the whole song sideways once, a bar
        into every run -- and take a drag in progress with it. The only thing
        that moves it now is `A`, which is a deliberate press.

        With audio off there is no score to come, so the miniature takes the
        whole width rather than reserving a sixth of it for a blank.
        """
        return self._audio_enabled and self._matcher is not None

    def _strip_mini_rect(self, w: int, h: int) -> pygame.Rect:
        """Just the miniature -- which is the part a click means something in.

        One implementation, asked by the drawing and by the mouse, so a click
        cannot land somewhere other than where the marker was.
        """
        rect = self._strip_rect(w, h)
        if self._strip_has_numbers():
            rect = pygame.Rect(rect.x + strip.STRIP_NUMBERS_W, rect.y,
                               max(1, rect.width - strip.STRIP_NUMBERS_W),
                               rect.height)
        return rect

    def _strip_reset(self) -> None:
        """Drop the painted verdicts; they are rebuilt from the matcher."""
        self._strip_marks = None
        self._strip_settled_ms = self._playback_ms
        self._strip_from_ms = self._playback_ms

    def _strip_base_surface(self, mini: pygame.Rect) -> pygame.Surface:
        """The song as dots, one per note, in its string's colour.

        Built once per song, size and filter. A four-minute song is a couple
        of thousand notes and this walks every one of them -- which is exactly
        the loop `_draw_tab_page` had to move out of the frame, and the reason
        the result is kept rather than recomputed.
        """
        key = (mini.width, mini.height, id(self._timeline),
               self._filter_signature())
        if self._strip_base is not None and self._strip_base_key == key:
            return self._strip_base
        t = get_theme()
        base = pygame.Surface((mini.width, mini.height))
        try:
            base = base.convert()
        except pygame.error:
            pass                    # no display yet; the surface still works
        base.fill(t.lane_bg_even)
        notes = [n for n in self._timeline.notes if self._note_passes_filter(n)]
        for x, y, string in strip.note_dots(notes, self._timeline.duration_ms,
                                            mini.width, mini.height):
            base.fill(STRING_COLORS[string],
                      (x, y - strip.DOT_PX // 2, strip.DOT_PX, strip.DOT_PX))
        self._strip_base = base
        self._strip_base_key = key
        # The verdicts were drawn against the old geometry, so they mean
        # nothing against this one.
        self._strip_reset()
        return base

    _STRIP_VERDICT = {
        MatchType.HIT: "feedback_hit",
        MatchType.CLOSE: "feedback_close",
        MatchType.MISS: "feedback_miss",
    }

    def _strip_verdict_colour(self, note) -> tuple[int, int, int] | None:
        if self._matcher is None:
            return None
        name = self._STRIP_VERDICT.get(self._matcher.get_note_state(note))
        if name is None:
            return None
        return self._drained(note, getattr(get_theme(), name))

    def _draw_strip(self, surface: pygame.Surface, layout: _Layout) -> None:
        """Where you are in the song, how it went, and the way to move.

        Three things in one band because they answer one glance: the miniature
        says where the playing is dense and where the run went wrong, the
        marker says where you are, and the numbers say how it is going.
        """
        t = get_theme()
        w, h = layout.screen_w, layout.screen_h
        rect = self._strip_rect(w, h)
        if rect.top <= 0 or rect.width < 40:
            return
        mini = self._strip_mini_rect(w, h)
        if self._strip_has_numbers():
            self._blit_strip_numbers(surface, rect)

        base = self._strip_base_surface(mini)
        surface.blit(base, mini.topleft)
        self._blit_strip_verdicts(surface, mini)
        self._blit_strip_loop(surface, mini)
        self._blit_strip_speed_changes(surface, mini)
        self._blit_strip_marker(surface, mini)
        pygame.draw.rect(surface, t.lane_line, mini, 1)

    def _blit_strip_verdicts(self, surface: pygame.Surface,
                             mini: pygame.Rect) -> None:
        """The dots that have been judged, recoloured.

        Two halves, and they are separate because they cost differently. A
        note far enough behind the playhead can no longer change its mind --
        the hit window, the late window, the chord verdict that trails its
        strike and the rescue that arrives after the note timed out are all
        inside `SETTLE_MS` -- so it is painted ONCE onto a layer and never
        looked at again. What is left is the last second of music, which is a
        handful of notes, and those are drawn fresh every frame because they
        are still moving.
        """
        if self._matcher is None or not self._audio_enabled:
            return
        if self._strip_epoch != self._matcher.verdict_epoch:
            # Verdicts were thrown away -- a seek's are not, but playing on
            # from a point spends everything ahead of it, and a loop turn
            # spends its own bars. The layer is rebuilt from what the matcher
            # ACTUALLY holds rather than cleared, so the part that survived
            # survives on screen too. One walk of the song per player action,
            # never per frame.
            self._strip_epoch = self._matcher.verdict_epoch
            self._strip_reset()

        rebuilding = self._strip_marks is None
        if rebuilding:
            marks = pygame.Surface(mini.size, pygame.SRCALPHA)
            try:
                marks = marks.convert_alpha()
            except pygame.error:
                pass                # no display yet; the surface still works
            self._strip_marks = marks
        duration = self._timeline.duration_ms
        settled_to = self._playback_ms - strip.SETTLE_MS

        def paint(note, target, origin):
            colour = self._strip_verdict_colour(note)
            if colour is None or not self._note_passes_filter(note):
                return
            x, y = strip.dot(note, duration, mini.width, mini.height)
            target.fill(colour, (origin[0] + x,
                                 origin[1] + y - strip.DOT_PX // 2,
                                 strip.DOT_PX, strip.DOT_PX))

        # Settled: painted once onto the layer, by the slice of song that has
        # crossed the line since the last frame. `get_notes_in_range` is a
        # bisect, so this never walks from the start of the song -- the loop
        # that did has now been found in this codebase three times, each one
        # arriving as "it stutters, and worse the longer the song has run".
        if rebuilding:
            # Everything the matcher still has a verdict for, once.
            for note in self._timeline.get_notes_in_range(0.0, float("inf")):
                paint(note, self._strip_marks, (0, 0))
        elif settled_to - self._strip_settled_ms > strip.JUMP_MS:
            # The clock jumped rather than ran. Step over it: nothing in there
            # was played, and walking it would be the loop that grows with the
            # song, found in this codebase three times already.
            self._strip_settled_ms = settled_to
            self._strip_from_ms = self._playback_ms
        elif settled_to > self._strip_settled_ms:
            for note in self._timeline.get_notes_in_range(
                    self._strip_settled_ms, settled_to):
                paint(note, self._strip_marks, (0, 0))
            self._strip_settled_ms = settled_to
        surface.blit(self._strip_marks, mini.topleft)

        # The tail that can still change its mind: bounded by SETTLE_MS of
        # music, never by the length of the song, and drawn fresh every frame
        # because a rescue may still turn one of them green.
        for note in self._timeline.get_notes_in_range(
                max(settled_to, self._strip_from_ms), self._playback_ms):
            paint(note, surface, mini.topleft)

    def _blit_strip_loop(self, surface: pygame.Surface,
                         mini: pygame.Rect) -> None:
        """Shade the looped stretch.

        A loop silently repeating eight bars is the fret-filter trap in
        another costume, and the strip is the one place that can say "this is
        the piece of the song you are going round in" by showing it.
        """
        t = get_theme()
        duration = self._timeline.duration_ms
        drawing = self._strip_loop_from is not None
        if drawing:
            first, last = self._strip_loop_from, self._strip_loop_to
            start, end = min(first, last), max(first, last)
        elif self._loop_start_ms is None or self._loop_end_ms is None:
            return
        else:
            start, end = self._loop_start_ms, self._loop_end_ms
        x0 = strip.x_for_ms(start, duration, mini.width)
        x1 = strip.x_for_ms(end, duration, mini.width)
        width = max(1, int(x1 - x0))
        shade = pygame.Surface((width, mini.height), pygame.SRCALPHA)
        shade.fill(t.loop_region if (self._loop_enabled or drawing)
                   else t.loop_region_disabled)
        surface.blit(shade, (mini.x + int(x0), mini.y))

    def _blit_strip_speed_changes(self, surface: pygame.Surface,
                                  mini: pygame.Rect) -> None:
        """A tick where the practice speed changed.

        The strip is where a run is read back, so the one thing that makes
        two halves of it incomparable belongs in the picture rather than only
        in the summary -- the same argument the loop shading was built on.
        In the streak colour, because it is a caveat about the dots beside it
        and not another reading of them.
        """
        if len(self._tempo_spans) < 2:
            return
        t = get_theme()
        duration = self._timeline.duration_ms
        for at, _factor in self._tempo_spans[1:]:
            x = mini.x + int(strip.x_for_ms(at, duration, mini.width))
            surface.fill(t.feedback_streak,
                         (max(mini.x, min(x, mini.right - 1)), mini.y,
                          1, mini.height))

    def _blit_strip_marker(self, surface: pygame.Surface,
                           mini: pygame.Rect) -> None:
        """Where the song is -- or, while dragging, where it would land."""
        t = get_theme()
        dragging = self._strip_preview_ms is not None
        ms = self._strip_preview_ms if dragging else self._playback_ms
        x = mini.x + int(strip.x_for_ms(max(0.0, ms),
                                        self._timeline.duration_ms,
                                        mini.width))
        colour = t.hud_accent if dragging else t.hit_zone
        surface.fill(colour, (max(mini.x, min(x, mini.right - 2)), mini.y - 2,
                              2, mini.height + 4))
        if dragging:
            # Where it WILL land, said in the unit the clock is read in. A
            # drag with nothing but a line to go on is a guess.
            font = _get_font("arial", 12)
            label = font.render(format_time(ms), True, t.hud_accent)
            lx = min(max(mini.x, x + 4), mini.right - label.get_width() - 2)
            surface.blit(label, (lx, mini.y - label.get_height() - 2))

    def _forget_heard_from(self, ms: float) -> None:
        """Drop the strikes from here on, with the verdicts they made."""
        self._heard_at = [at for at in self._heard_at if at < ms]

    def _note_tempo_span(self, factor: float) -> None:
        """Record that from HERE on the song is being played at `factor`.

        A map from song position to speed, LAST WRITER WINS -- the same shape
        as `forget_from`, and for the same reason: changing the speed after a
        seek back spends what was recorded beyond that point exactly as it
        spends the verdicts beyond it. Pressing the key twice at one position
        therefore leaves one span rather than two, and a drill walking its
        ladder at a loop start leaves one span however many rungs it climbs.
        """
        at = max(0.0, self._playback_ms)
        kept = [span for span in self._tempo_spans if span[0] < at]
        if kept and abs(kept[-1][1] - factor) < 1e-9:
            self._tempo_spans = kept      # already the speed in force here
            return
        self._tempo_spans = kept + [(at, factor)]

    def _scored_notes(self) -> list[tuple[float, bool, bool, bool]]:
        """Every written note as `(ms, reached, hit, close)`.

        Plain values rather than matcher objects, so `played.py` can be
        tested without a timeline -- and ONE reader, because the part-played
        score and the per-speed split asking the matcher separately is how
        two numbers on one screen come to disagree.
        """
        if self._matcher is None:
            return []
        out = []
        for note in self._timeline.notes:
            state = self._matcher.get_note_state(note)
            out.append((note.timestamp_ms,
                        state != MatchType.PENDING,
                        state == MatchType.HIT,
                        state == MatchType.CLOSE))
        return out

    def _tempo_sections(self) -> list:
        """The run split by the practice speed each stretch was played at.

        Empty for a run played at one speed throughout, which is most of
        them: a single section says nothing the score above it does not.
        """
        from pickhero import played as played_module
        if self._matcher is None or len(self._tempo_spans) < 2:
            return []
        starts = [m.start_ms for m in self._timeline.measures]
        sections = played_module.by_speed(self._scored_notes(),
                                          self._tempo_spans, starts)
        return sections if len(sections) > 1 else []

    def _played_part(self):
        """How the stretch that was actually played went.

        Over BARS the microphone heard a strike in, the ones that went wrong
        included -- see `pickhero/played.py` for why that, and why not "the
        bars that scored" and not a span from the first strike to the last.
        """
        from pickhero import played as played_module
        if self._matcher is None or not self._timeline.measures:
            return played_module.Played()
        starts = [m.start_ms for m in self._timeline.measures]
        return played_module.score(self._scored_notes(), self._heard_at,
                                   starts)

    def _blit_strip_numbers(self, surface: pygame.Surface,
                            rect: pygame.Rect) -> None:
        """82 % big, and what it is made of underneath.

        The split is free: `MatchType.CLOSE` has always meant the right note
        played off the beat, so "right notes" and "timing" fall out of what
        the matcher already counts. A single percentage cannot answer "was it
        my fingers or my timing", and those are practised differently.
        """
        t = get_theme()
        stats = self._matcher.get_statistics()
        overall, timing, right = strip.split_percentages(stats)
        if overall is None:
            return
        big = _get_font("consolas", 26)
        small = _get_font("arial", 12)
        drawn = big.render(f"{overall:.0f}%", True,
                           t.feedback_hit if overall >= 80 else t.hud_text)
        surface.blit(drawn, (rect.x, rect.y + (rect.height
                                               - drawn.get_height()) // 2))
        x = rect.x + drawn.get_width() + 10
        top = rect.y + (rect.height - 2 * (small.get_height() + 2)) // 2
        y = top
        for value, label in ((timing, "Timing"), (right, "Right Notes")):
            text = ("—" if value is None else f"{value:.0f}%") + "  " + label
            surface.blit(small.render(text, True, t.hud_text), (x, y))
            y += small.get_height() + 2

        # And what the part he actually PLAYED came to, beside them rather
        # than under them: the band is 37 px and a third line does not fit
        # in it. Said only where it differs from the number on the left --
        # a song played end to end has nothing here, and a line repeating
        # one already on screen is the wallpaper the HUD was cut down to
        # remove. The room is reserved either way, because a column that
        # appears when the first verdict lands slides the whole miniature
        # sideways, which this strip has been fixed for once already.
        part = self._played_part()
        if part.worth_saying:
            px = rect.x + strip.STRIP_NUMBERS_W - strip.STRIP_PLAYED_W
            surface.blit(small.render(f"{part.percent:.0f}%  Played",
                                      True, t.feedback_streak), (px, top))
            surface.blit(small.render(part.bars_text(), True, t.hud_text),
                         (px, top + small.get_height() + 2))

    def _sheet_ms_at(self, pos) -> float | None:
        """Which moment the player clicked on the sheet, or None if not on it.

        *"Klick auf Griffbrett in hybrid View, um an eine Stelle zu
        springen."* The sheet is the one view where this is worth having and
        the one where it is exact: x owes nothing to the clock there, so a
        pixel is not a time -- `Row.ms_at` reads back the very anchors the
        layout was built from, which is why a click lands where the playhead
        would have stood rather than near it.
        """
        if self._sheet_hit is None or self._view != "hybrid":
            return None
        top, room, pad, pitch, scroll, first, showing, rows = self._sheet_hit
        x, y = pos
        if not (top <= y < top + room) or not rows or pitch <= 0:
            return None
        index = int((y + scroll - top) // pitch)
        if not (first <= index < min(len(rows), first + showing)):
            return None            # the sliver of the row past the clip edge
        return rows[index].moment_at(x - pad)

    def _handle_strip_mouse(self, event) -> None:
        """Click and drag the strip to spool.

        The seek is what costs. Every one of them decodes the recording up to
        that point, and a dragged mouse produces an event a frame -- the same
        25 a second that made a held arrow key stutter for seconds at a time.
        So a drag only moves the MARKER, and the song moves once, when the
        button comes up.
        """
        layout = self._last_layout
        if layout is None:
            return None
        mini = self._strip_mini_rect(layout.screen_w, layout.screen_h)
        duration = self._timeline.duration_ms
        if event.type == pygame.MOUSEBUTTONDOWN:
            if event.button == 3 and mini.collidepoint(event.pos):
                at = strip.ms_for_x(event.pos[0] - mini.x, duration, mini.width)
                self._strip_loop_from = self._strip_loop_to = at
                return None
            if event.button != 1 or not mini.collidepoint(event.pos):
                return None
            # A plain click jumps straight away: waiting for the button to
            # come up would make the one-press case feel like a dead key.
            self._strip_drag = True
            self._strip_preview_ms = None
            self.seek(strip.ms_for_x(event.pos[0] - mini.x, duration,
                                     mini.width))
            return None
        if event.type == pygame.MOUSEMOTION:
            if self._strip_loop_from is not None:
                self._strip_loop_to = strip.ms_for_x(
                    event.pos[0] - mini.x, duration, mini.width)
            elif self._strip_drag:
                self._strip_preview_ms = strip.ms_for_x(
                    event.pos[0] - mini.x, duration, mini.width)
            return None
        if event.type == pygame.MOUSEBUTTONUP and event.button == 3:
            self._take_strip_loop()
            return None
        if event.type == pygame.MOUSEBUTTONUP and self._strip_drag:
            self._strip_drag = False
            target = self._strip_preview_ms
            self._strip_preview_ms = None
            # Only if the mouse really moved. A click seeks on the way down,
            # and doing it again on the way up would decode the recording
            # twice for one press.
            if target is not None and abs(target - self._playback_ms) > 1.0:
                self.seek(target)
        return None

    def _hud_top_used(self) -> int:
        """How far down the text at the top of the screen reaches.

        Measured, not a constant. It WAS a constant, fitted to a HUD with
        eight lines down the left and a caption across the middle; with
        three lines left and nothing in the middle it left 90 px of empty
        window above the music and took it off the bottom of the sheet. The
        block is now between two and six lines depending on what is not at
        its default, which is exactly what a constant cannot follow.
        """
        # Title, then the small lines: track, tunings, and whatever is off
        # its default. The right-hand column is shorter than this whenever
        # the left one is drawn at all.
        lines = 1 if self._timeline.metadata.track_name else 0
        lines += 1 if self.tuning_segments() else 0
        lines += len(self._left_notes())
        used = 38 + 16 * lines
        # The grip cards are in this corner too, and they are 160 px tall
        # against three lines of text. On the scrolling board they sat above
        # a lane band that starts halfway down the window; here the music
        # reaches into the corner, and the first thing the player saw was a
        # diagram over his top string.
        if self._chord_mode and self._chord_shapes:
            from pickhero.ui.chord_view import card_size
            used = max(used, 6 + card_size(CHORD_CARD_SCALE)[1])
        return used

    def _open_stats(self) -> None:
        """Put the run comparison up, and stop the clock while it is there.

        The overlay covers the music, so a song left running behind it is a
        run being scored through a screen nobody can see -- half a minute of
        red bought by reading a statistic.
        """
        if self._playing:
            self.toggle_play()
        self._stats.toggle()

    def _blit_stats_button(self, surface: pygame.Surface, font, right: int,
                           top: int, height: int) -> pygame.Rect:
        """The way in, where the player asked for it: *"zB rechts oben"*.

        Beside the clock rather than above the column under it, so nothing
        below moves -- the stacking in that corner is measured off the line
        above and a new first line would push every one of them down.
        """
        t = get_theme()
        label = font.render("Stats", True, t.hud_accent)
        rect = pygame.Rect(right - label.get_width() - 14, top,
                           label.get_width() + 14, height)
        pygame.draw.rect(surface, t.hud_accent, rect, 1, border_radius=4)
        surface.blit(label, (rect.x + 7,
                             rect.y + (rect.height - label.get_height()) // 2))
        return rect

    def _draw_hud(self, surface: pygame.Surface, layout: _Layout) -> None:
        """Everything around the music.

        Rebuilt to a rule the player wrote after living with the old one: a
        line earns its place by saying something that CHANGES and that
        nothing else on screen says. Six lines of sync arithmetic, a hit
        window, a scroll speed and a frame-pacing note were permanently on a
        screen whose whole job is to be read while both hands are busy. They
        are behind S, behind H, or gone.
        """
        t = get_theme()
        title_font = _get_font("arial", 20)
        big_font = _get_font("consolas", 20)
        hint_font = _get_font("arial", 14)

        meta = self._timeline.metadata
        w, h = layout.screen_w, layout.screen_h

        # Count-in overlay — large centred beat countdown.
        if self._playback_ms < 0 and self._count_in_ms > 0:
            beats = int(-self._playback_ms / self._ms_per_beat) + 1
            beats = min(beats, self._config.count_in_beats)
            countdown = _get_font("arial", 120).render(
                str(beats), True, t.hud_accent)
            surface.blit(countdown, (w // 2 - countdown.get_width() // 2,
                                     h // 2 - countdown.get_height() // 2))

        if self._song_completed:
            self._draw_completion_overlay(surface, layout)

        # -- Top left: what this is, and what the guitar has to be in ------
        # The column starts wherever the chord cards end: both want this
        # corner and the text is the half that can move.
        left = self._hud_left_x()
        title = meta.title or "Untitled"
        if meta.artist:
            title = f"{meta.artist} — {title}"
        surface.blit(title_font.render(title, True, t.hud_text), (left, 12))
        y = 38
        if meta.track_name:
            surface.blit(hint_font.render(f"Track: {meta.track_name}", True,
                                          t.hud_text), (left, y))
            y += 16
        y = self._blit_tuning_strip(surface, hint_font, left, y)
        for text, colour in self._left_notes():
            surface.blit(hint_font.render(text, True, getattr(t, colour)),
                         (left, y))
            y += 16

        # -- Top centre: nothing, unless something is not normal -----------
        # The tempo moved into the footer, where the key that changes it is.
        # A loop, though, silently repeats a section of the song and no other
        # line would mention it -- the fret-filter trap in another costume.
        # The drill REPLACES that line rather than sitting under it: it is a
        # loop too, and it says which bars, which speed and how far along --
        # everything the loop line says and more. Two lines for one state is
        # the wallpaper this HUD was cut down to remove.
        if self._drill is not None and not self._drill.finished:
            loop_info = self._drill.line()
        else:
            loop_info = self._loop_hud_text()
        if not self._loop_enabled:
            loop_info = ""
        if self._breath_s > 0.0:
            # Counted down rather than merely implied. A picture that stands
            # still is what a frozen app looks like, and this one stands
            # still on purpose -- at every loop turn, and now after every
            # pause, where there is no loop line to hang it off. On its own
            # line in that case: the countdown was drawn INSIDE the drill's
            # line and behind `_loop_enabled`, so the pause rewind would have
            # held the picture for a second with nothing on screen saying why.
            count = f"ready in {self._breath_s:.1f} s"
            loop_info = f"{loop_info} — {count}" if loop_info else count
        if loop_info:
            loop_surf = hint_font.render(loop_info, True, t.hud_accent)
            surface.blit(loop_surf, (w // 2 - loop_surf.get_width() // 2, 12))

        # -- Top right: the two numbers you glance at while playing --------
        # Stacked on the MEASURED height of the line above, never on a fixed
        # offset: the block used to draw two lines where one was counted for,
        # and the noise gate landed on top of the hit count.
        time_text = (f"{format_time(self._playback_ms)} / "
                     f"{format_time(self._timeline.duration_ms)}")
        time_surf = big_font.render(time_text, True, t.hud_text)
        surface.blit(time_surf, (w - time_surf.get_width() - 12, 12))
        self._stats_button = self._blit_stats_button(
            surface, hint_font, w - time_surf.get_width() - 20, 12,
            time_surf.get_height())
        right_y = 12 + time_surf.get_height() + 2

        # The score used to be here, as big as the clock. It is in the strip
        # along the bottom now, next to the two numbers it is MADE of -- and
        # a percentage in two places is exactly the wallpaper the player's own
        # rule was written against: a line earns its place by saying something
        # that changes and that nothing else on screen says. The strip says it
        # better, because "82 %" alone cannot answer "was it my fingers or my
        # timing".
        if self._audio_enabled and self._feedback.streak >= 3:
            # Beside the other number that says how it is going, rather than
            # across the top of the music where nothing else is now. Drawn
            # here rather than through draw_streak because that one centres
            # on the x it is given and this column is right-aligned.
            streak = hint_font.render(f"{self._feedback.streak}x streak",
                                      True, t.feedback_streak)
            surface.blit(streak, (w - streak.get_width() - 12, right_y))
            right_y += streak.get_height() + 4

        line_h = hint_font.get_height() + 4
        if self._audio_enabled:
            gate = hint_font.render(
                f"Gate: {int(self._noise_gate_db)} dB"
                + (" (auto)" if self._auto_gate else " (X/C)"),
                True, t.hud_accent)
            surface.blit(gate, (w - gate.get_width() - 12, right_y))
            right_y += line_h
        if self._audio_capture is not None:
            self._draw_signal_meter(surface, hint_font, w, right_y)
            right_y += line_h
            self._draw_tuner(surface, hint_font, w, right_y)
            right_y += line_h
            # What to DO about the level, when there is something to do.
            # Silent otherwise: a permanent "everything is fine" is a line
            # nobody reads, and the one time it changes nobody notices.
            advice = self._level_advice()
            if advice:
                drawn = hint_font.render(advice, True, t.feedback_close)
                surface.blit(drawn, (w - drawn.get_width() - 12, right_y))

        # -- Bottom: the keys, then the sync panel, then the status note ---
        # Drawn in that order because each stacks on the one below it. The
        # sync panel used to start at a fixed height and grow downward into
        # the keys, which is exactly what the player saw overlapping.
        self._draw_strip(surface, layout)
        footer_top = self._blit_footer_lines(surface, layout)
        note_y = self._blit_sync_block(surface, layout, hint_font, footer_top)

        note = self._status_note_text()
        if note:
            # The keys it names are clickable too. This is the line that
            # prompted the whole idea: *"Loop set over bars 12-14 - SPACE
            # plays it - Shift+P drills it"* is three buttons written down.
            width = hint_font.size(note)[0]
            clickable.blit(surface, hint_font, note, w // 2 - width // 2,
                           note_y, t.hud_accent, self._links)
        if self._mp3_dialog_due:
            # Drawn this frame, so the next update may block on the chooser.
            self._mp3_dialog_armed = True

    def _blit_tuning_strip(self, surface: pygame.Surface, font, left: int,
                           y: int) -> int:
        """The tunings on one line: played in blue, written with a star.

        A tab in Drop C played on a standard-tuned guitar is wrong on every
        single note and nothing else on screen says so -- the notes scroll by
        looking perfectly ordinary while every one of them scores red. The
        old line said it in words and took two rows to do it; this says it in
        six letters a tuning and answers "what else could I play this as" in
        the same glance, which used to cost a press of R and a reload.
        """
        t = get_theme()
        segments = self.tuning_segments()
        if not segments:
            return y
        x = left
        label = font.render("Tuning:  ", True, t.hud_text)
        surface.blit(label, (x, y))
        x += label.get_width()
        for notes, role, shift in segments:
            text = notes + ("*" if role in ("written", "both") else "")
            colour = (t.hud_accent if role in ("played", "both")
                      else t.hud_text)
            drawn = font.render(text + "   ", True, colour)
            surface.blit(drawn, (x, y))
            # Where this choice landed, so the MOUSE can take it. *"Mach die
            # Stimmung klickbar mit Maus bitte."* -- and the rects come off
            # the same walk that drew the words, because a second answer to
            # "where is this tuning" is a click landing on its neighbour.
            self._tuning_hits.append(
                (pygame.Rect(x, y, max(1, drawn.get_width() - 12),
                             font.get_height()), shift))
            x += drawn.get_width()
        return y + 16

    def _blit_sync_block(self, surface: pygame.Surface, layout: _Layout,
                         font, footer_top: int) -> int:
        """The sync panel above the footer (S), and where the room above it
        starts. Closed, it costs nothing and takes no room."""
        if not self._show_sync:
            return footer_top - 6 - 18
        t = get_theme()
        lines = self.sync_block_lines()
        w = layout.screen_w
        y = footer_top - 6 - 18 * len(lines)
        top = y
        # A ground of its own, because it is drawn OVER the music rather than
        # in room taken from it -- see _tab_room. Text with no ground on top
        # of a staff is the fault this file has already written up twice.
        panel = pygame.Surface((w, 18 * len(lines) + 8), pygame.SRCALPHA)
        panel.fill((*t.bg, 232))
        surface.blit(panel, (0, top - 4))
        for text, colour in lines:
            drawn = self._fit_line(font, text, w - 16, getattr(t, colour))
            surface.blit(drawn, (w // 2 - drawn.get_width() // 2, y))
            y += 18
        return top - 18

    def _playing_median_db(self) -> float | None:
        """The level while the guitar is sounding, or None with too little.

        The same reading the run log prints: the median of the hops within
        30 dB of the loudest, which is what separates the playing from the
        gaps between notes. Compared against the ROOM, it says whether the
        input can hear the instrument at all.
        """
        if len(self._level_samples) < ROOM_SAMPLES:
            return None
        loudest = max(self._level_samples)
        playing = [db for db in self._level_samples
                   if db > loudest - PLAYING_WINDOW_DB]
        return statistics.median(playing) if playing else None

    def _level_report(self):
        """What the input did over the WHOLE run, or None with nothing heard.

        `_level_advice` is about the last few seconds and is deliberately
        silent once the song stops. This is about the run, so it survives the
        song ending -- which is the gap the player found: the completion
        screen said nothing about the input while the run log beside it
        carried the four numbers that explain the score.
        """
        from pickhero import level as level_module
        return level_module.measure(self._level_samples, self.room_db(),
                                    self._noise_gate_db, self._auto_gate)

    def _level_advice(self) -> str:
        """What to do about the input level, or "" when nothing needs doing.

        "Gate: -65 dB" is a number, not an instruction. A player whose signal
        is too weak sees notes come back as the wrong note and has no way to
        know it is the level rather than their playing -- and the level is
        measurable, so it should not be guesswork.

        Judged on what has been HEARD over the last few seconds, not on the
        instant level: a guitar note decays, and a single quiet frame between
        strikes says nothing about the input.
        """
        # A song that is not running has nothing to measure. Saying anything
        # from a peak that has been decaying since the last note is worse than
        # saying nothing -- it sends the player after a fault that is not
        # there, which is exactly what it did on the completion screen.
        if not self._playing:
            return ""
        peak = self._signal_peak_db
        floor = self._signal_floor_db
        gate = self._noise_gate_db
        if peak <= SIGNAL_UNKNOWN_DB:
            return ""
        if peak >= CLIPPING_DB:
            return "Too loud — turn the interface down (it distorts the pitch)"
        if peak < QUIET_PEAK_DB:
            # The detector's own limit, not the gate's. Below this the strikes
            # keep coming and their pitch goes wrong, which reads as bad
            # playing and is not.
            return ("Input too quiet for reliable pitch — turn the interface "
                    "up (notes will come back as the wrong note)")
        # A room louder than any gate may exclude is not a level problem and
        # no key on this screen can fix it -- it is the wrong input. Measured
        # on the run that produced this rule: the internal microphone array of
        # a laptop, picked up as Windows' default recording device, read a
        # room of -37.3 dB against a playing median of -37.2 -- a tenth of a
        # decibel apart, the input sounding the same whether the guitar was
        # played or not, and 24 of its 25 strikes carrying no pitch at all.
        # The two rules above were both silent: the peak was -9.2 dB, neither
        # clipping nor quiet.
        #
        # The quantity is the DISTANCE between the room and the playing, and
        # the first version of this rule used the gate ceiling as a proxy for
        # it -- which convicted the player's Focusrite on the very next run:
        # room -50.4 dB against a playing median of -29.6, a healthy 21 dB
        # apart, told to check the device. A room merely above the gate
        # ceiling is a loud room, and a loud room with a real instrument in
        # front of the microphone is not this fault.
        #
        # Measured: the laptop microphone array read -37.3 room against -37.2
        # playing -- 0.1 dB. The Focusrite reads 20.8 dB. QUIET_MARGIN_DB is
        # the same 12 dB the gate band already uses for "clear of the room",
        # and it separates the two by eight decibels either way.
        room = self.room_db()
        playing = self._playing_median_db()
        if (room is not None and playing is not None
                and playing - room < QUIET_MARGIN_DB):
            return ("Input is hearing the room, not the guitar — wrong "
                    "device? Pick your interface with D in the song list")
        if self._auto_gate:
            # The gate is not the player's job any more. What is left here is
            # the interface's gain, which no gate can fix and only a hand on
            # the knob can -- the two cases above.
            return ""
        # One direction at a time, and only ever toward the band. X fires
        # while the gate is above it and C only while a real band exists to
        # raise the gate INTO, so following the advice always terminates --
        # the property the test asserts, because the wording is not the thing
        # that was broken.
        lowest, highest = gate_band(peak, floor)
        target = suggested_gate_db(peak, floor)
        if gate > highest:
            return (f"Gate {gate:.0f} dB is eating your notes — "
                    f"press X down to {target:.0f} dB")
        if lowest <= highest and gate < lowest:
            return (f"Background noise reaches the gate — "
                    f"press C up to {target:.0f} dB")
        return ""

    def _track_levels(self, db: float) -> None:
        """Keep the loudest and quietest recent level, for _level_advice.

        Decays back toward the present so a single loud accident does not
        silence the advice for the rest of the song. Only while the song is
        running: silence between takes is not a reading.
        """
        if db <= SIGNAL_UNKNOWN_DB:
            return
        if not self._playing or self._playback_ms < 0:
            # Not a reading of the playing -- a reading of the room, which is
            # what the gate has to clear and what nothing else can measure.
            # The count-in counts as room: the song is not running and the
            # player is not meant to be playing yet, which makes it the
            # longest clean window a run ever offers.
            self._room_samples.append(db)
            self._room_seen += 1
            # Re-searched every half stretch rather than every frame: the
            # answer cannot change by more than half a stretch of new audio,
            # and `room_db` is asked once a frame by the advice.
            if self._room_seen % ROOM_STEP == 0:
                found = quietest_stretch(self._room_samples)
                if found is not None and (self._room_quiet_db is None
                                          or found < self._room_quiet_db):
                    self._room_quiet_db = found
            return
        self._signal_peak_db = max(db, self._signal_peak_db - LEVEL_DECAY_DB)
        self._signal_floor_db = min(db, self._signal_floor_db + LEVEL_DECAY_DB)
        self._loudest_db = max(self._loudest_db, db)
        self._auto_gate_while_playing()
        # Kept for the run log, which is where a level problem is proved
        # rather than suspected. Bounded so a long session cannot grow it
        # without limit.
        if len(self._level_samples) < 40_000:
            self._level_samples.append(db)

    def room_db(self) -> float | None:
        """What the room measures, or None while too little has been heard.

        The quietest stretch of the not-playing audio, never the average of
        all of it -- see `level.quietest_stretch` for the run that taught the
        difference.

        The stretches already found are folded into `_room_quiet_db` as they
        pass, so the answer only ever comes down; the window itself is
        searched as well, because the newest audio may be quieter than
        anything a completed step has seen yet.
        """
        found = quietest_stretch(self._room_samples)
        if self._room_quiet_db is None:
            return found
        if found is None:
            return self._room_quiet_db
        return min(found, self._room_quiet_db)

    def _take_gate_by_hand(self) -> None:
        """Touching X or C switches the automatic off FOR THIS SONG.

        The next song must not silently undo an adjustment just made by hand,
        and a setting that will not stay set is worse than one that was never
        offered -- so the automatic stands down while this song is open.

        It used to stand down for ever, writing `auto_gate = False` into the
        settings file, and that is the fault the player found: one press of a
        key (on advice the app itself kept repeating, before `gate_band` was
        fixed) turned the feature off across every song from then on, and the
        only tell was four characters in brackets in the corner of the HUD.
        Three weeks later his gate sat 15 dB above where the room puts it and
        threw away 24 % of the audio. The durable off switch is the settings
        screen, which is a row that SAYS what it is set to -- which is the
        whole reason that screen exists.
        """
        if not self._auto_gate:
            return
        self._auto_gate = False
        self._say("Gate von Hand — Automatik aus fuer diesen Song "
                  "(O schaltet sie dauerhaft aus)")

    def _auto_gate_from_room(self) -> None:
        """Set the gate from the room, when a song starts.

        Derived every time rather than accumulated: a gate that only ever
        walks in one direction ends up wherever the last session left it, and
        the value that suits this interface at this gain is not something the
        player can judge by ear. Nothing is lost by putting it low -- swept
        over four real play-along takes, every gate from -80 dB up to the
        knee reads exactly the same number of notes, and a fully processed hop
        costs 2 % of its 11.6 ms, so there is no work to be saved either.
        """
        if not self._auto_gate:
            return
        room = self.room_db()
        if room is None:
            return
        wanted = min(room + NOISE_MARGIN_DB, MAX_GATE_DB)
        if round(wanted) != round(self._noise_gate_db):
            self.set_noise_gate_db(wanted)

    def _auto_gate_while_playing(self) -> None:
        """Lower a gate that is sitting inside the playing. Never raise one.

        The safety net for a room measured while the player happened to be
        noodling, or a gain turned down mid-session. It is one-sided because
        the two mistakes are not equals: a gate under the room costs spurious
        onsets, which the confidence filter and the candidate search already
        throw away, while a gate over the playing costs the strikes
        themselves, and a strike that never arrives cannot be recovered by
        anything downstream.

        `_loudest_db` only rises, so the level it demands only rises with it:
        once satisfied this can never fire again, and it cannot oscillate the
        way the ADVICE it replaces did.
        """
        if not self._auto_gate or self._loudest_db < QUIET_PEAK_DB:
            # Too quiet to judge a gate against -- that is the interface's
            # gain, which _level_advice names and no gate can fix.
            return
        highest = min(self._loudest_db - QUIET_MARGIN_DB, MAX_GATE_DB)
        if self._noise_gate_db > highest:
            self.set_noise_gate_db(highest)
            self._say(f"Gate automatisch auf {self._noise_gate_db:.0f} dB gesenkt")

    def _draw_signal_meter(self, surface: pygame.Surface, font: pygame.font.Font,
                           screen_w: int, y: int) -> None:
        """The live input level, and which quantity that is.

        It reads `_signal_db_smooth`, which keeps moving after the song ends
        -- so on the completion screen it is the ROOM with nobody playing,
        and it was labelled "Signal". The player read -61 dB there as his
        playing level, and so did I: his run log says the playing was -28.4
        dB with a -73.9 dB room, which is healthy. A meter that does not say
        what it is measuring is a meter that gets read as the wrong thing.
        """
        t = get_theme()
        db = self._signal_db_smooth

        bar_w = 100
        bar_h = 8
        db_min = -80.0
        db_max = -10.0

        # dB label
        db_display = max(db_min, min(db_max, db))
        what = "Signal" if self._playing and self._playback_ms >= 0 else "Room"
        label = f"{what}: {int(db_display)} dB"
        label_surf = font.render(label, True, t.hud_text)
        label_x = screen_w - label_surf.get_width() - 12
        surface.blit(label_surf, (label_x, y))

        # Bar position: to the left of the label
        bar_x = label_x - bar_w - 8
        bar_y = y + label_surf.get_height() // 2 - bar_h // 2

        # Bar background
        pygame.draw.rect(surface, t.signal_cold, (bar_x, bar_y, bar_w, bar_h))

        # Fill proportion
        fill_frac = max(0.0, min(1.0, (db - db_min) / (db_max - db_min)))
        fill_w = int(fill_frac * bar_w)

        if fill_w > 0:
            if db >= -30:
                color = t.signal_hot
            elif db >= self._noise_gate_db:
                color = t.signal_warm
            else:
                color = t.signal_cold
            pygame.draw.rect(surface, color, (bar_x, bar_y, fill_w, bar_h))

        # Bar border
        pygame.draw.rect(surface, t.hud_text, (bar_x, bar_y, bar_w, bar_h), 1)

        # Noise gate tick mark
        gate_frac = max(0.0, min(1.0, (self._noise_gate_db - db_min) / (db_max - db_min)))
        gate_x = bar_x + int(gate_frac * bar_w)
        pygame.draw.line(surface, t.hud_accent, (gate_x, bar_y - 2), (gate_x, bar_y + bar_h + 2), 1)

    def _draw_tuner(self, surface: pygame.Surface, font: pygame.font.Font,
                    screen_w: int, y: int) -> None:
        """Draw a compact tuner display with cents bar and note name."""
        t = get_theme()

        bar_w = 100
        bar_h = 8

        freq = self._tuner_freq_smooth

        if freq <= 0 or self._tuner_displayed_note < 0:
            # No pitch — show placeholder
            label = "Tuner: ---"
            label_surf = font.render(label, True, t.hud_text)
            surface.blit(label_surf, (screen_w - label_surf.get_width() - 12, y))
            return

        # Use hysteresis-stabilized note for the label, smoothed freq for cents
        midi_note, cents = freq_to_cents_deviation(freq)
        if midi_note < 0:
            return

        note_name = midi_to_name(self._tuner_displayed_note)
        # Recompute cents relative to the displayed note for consistency
        from pickhero.audio.note_utils import midi_to_freq as _mtf
        target_freq = _mtf(self._tuner_displayed_note)
        if target_freq > 0:
            import math
            cents = 1200 * math.log2(freq / target_freq)

        # Choose color based on cents deviation
        abs_cents = abs(cents)
        if abs_cents < 5:
            fill_color = t.tuner_in_tune
        elif abs_cents < 15:
            fill_color = t.tuner_close
        else:
            fill_color = t.tuner_off

        # Note name + cents label
        sign = "+" if cents >= 0 else ""
        label = f"{note_name} {sign}{int(cents)}\u00A2"
        label_surf = font.render(label, True, fill_color)
        label_x = screen_w - label_surf.get_width() - 12
        surface.blit(label_surf, (label_x, y))

        # Bar position: to the left of the label
        bar_x = label_x - bar_w - 8
        bar_y = y + label_surf.get_height() // 2 - bar_h // 2

        # Bar background
        pygame.draw.rect(surface, t.signal_cold, (bar_x, bar_y, bar_w, bar_h))

        # Fill indicator: center = in-tune, left = flat, right = sharp
        center_x = bar_x + bar_w // 2
        fill_offset = int((cents / 50.0) * (bar_w // 2))
        fill_offset = max(-bar_w // 2, min(bar_w // 2, fill_offset))

        if fill_offset >= 0:
            pygame.draw.rect(surface, fill_color,
                             (center_x, bar_y, fill_offset, bar_h))
        else:
            pygame.draw.rect(surface, fill_color,
                             (center_x + fill_offset, bar_y, -fill_offset, bar_h))

        # Bar border
        pygame.draw.rect(surface, t.hud_text, (bar_x, bar_y, bar_w, bar_h), 1)

        # Center tick mark (in-tune reference)
        pygame.draw.line(surface, t.hud_text,
                         (center_x, bar_y - 2), (center_x, bar_y + bar_h + 2), 1)

    def _draw_completion_overlay(self, surface: pygame.Surface, layout: _Layout) -> None:
        """Draw the song completion results overlay.

        Unconditional on purpose -- every caller decides whether the song is
        over. Forgetting that check is what made the page view show nothing
        but the score, so the callers are the thing to look at when this
        appears somewhere it should not.
        """
        t = get_theme()
        w, h = layout.screen_w, layout.screen_h

        # Semi-transparent dark overlay
        overlay = pygame.Surface((w, h), pygame.SRCALPHA)
        overlay.fill((0, 0, 0, 160))
        surface.blit(overlay, (0, 0))

        header_font = _get_font("arial", 48)
        stat_font = _get_font("consolas", 28)
        hint_font = _get_font("arial", 18)

        # Every line is STACKED on the measured height of the one above it,
        # never placed at an offset of its own. Fixed offsets are how "New
        # Best!" at +132 in the big font came to be drawn through the weakest
        # section at +140 in the small one -- the two were laid out on the
        # assumption that the other was absent. Same rule as the footer and
        # the sync panel: the block grows, it does not collide.
        lines: list[tuple[pygame.Surface, int]] = []

        def say(surface_line, gap: int = 4) -> None:
            lines.append((surface_line, gap))

        say(header_font.render("Song Complete!", True, t.hud_accent), 14)

        if self._audio_enabled and self._matcher is not None:
            # Accuracy stats
            stats = self._matcher.get_statistics()
            accuracy_text = (
                f"Accuracy: {stats['accuracy_percent']:.1f}%  "
                f"({stats['hits']}/{stats['total']})"
            )
            say(stat_font.render(accuracy_text, True, t.hud_text), 10)

            # And the same question asked only of the part he PLAYED.
            # *"Habe nur die 2. Haelfte des Songs gespielt. Ich brauche eine
            # Bewertung von dem was ich gespielt habe."* On his run that is
            # 54.6 % against 71.7 %: the song ran from the start while he
            # waited, so 75 notes crossed the playhead with nobody playing
            # and `get_statistics` counted every one of them as reached.
            #
            # Said only where it differs, and it NAMES the bars: a range
            # that is not the one you played is something you can see, where
            # a percentage on its own is not.
            part = self._played_part()
            if part.worth_saying:
                say(stat_font.render(
                    f"Played part: {part.percent:.1f}%  "
                    f"({part.hits}/{part.total})",
                    True, t.feedback_streak), 4)
                say(hint_font.render(
                    f"{part.bars_text()} — the other {part.skipped} notes "
                    f"went past with nothing played",
                    True, t.hud_text), 10)

            # And what the INPUT did, which until now only the run log
            # could say. *"Es stand nicht da, dass ich die Gitarre lauter
            # machen soll."* It did -- while the song was running, in 14 px
            # type, to somebody holding a guitar; `_level_advice` goes quiet
            # the moment the song stops, so the one screen where "why was it
            # 21 %" gets asked was the one screen with no answer on it.
            #
            # The numbers are printed whatever the verdict, including "fine":
            # ruling the input out is worth a line, and a verdict without the
            # measurement behind it is not checkable. Same arithmetic as the
            # run log, out of `pickhero/level.py`, so the two cannot grade
            # one run differently.
            report = self._level_report()
            if report is not None:
                say(hint_font.render(
                    report.headline(), True,
                    t.feedback_close if report.is_fault else t.hud_text), 4)
                say(hint_font.render(report.numbers(), True, t.hud_text), 10)

            # And where the practice speed CHANGED, the stretches are read
            # apart. *"In der Mitte das Tempo von 90 % auf 100 % geaendert.
            # Koennen wir das darstellen?"* -- on his run the 90 % half was
            # also the half where the sound broke up, so one percentage over
            # both answers neither question. Silent on a run played at one
            # speed, which is most of them.
            sections = self._tempo_sections()
            if sections:
                say(hint_font.render("Played at more than one speed:",
                                     True, t.hud_text), 8)
                for section in sections[:MAX_SPEED_LINES]:
                    say(hint_font.render(
                        f"{section.speed_text}: {section.percent:.1f} %  "
                        f"({section.hits}/{section.total}, "
                        f"{section.bars_text()})",
                        True, t.feedback_streak), 4)
                if len(sections) > MAX_SPEED_LINES:
                    say(hint_font.render(
                        f"and {len(sections) - MAX_SPEED_LINES} further "
                        f"changes — the run log has them all",
                        True, t.hud_text), 4)

            # How many strikes were HEARD at all, next to how many scored.
            # Without it a low percentage says only that something is wrong;
            # with it, it says which thing. Far fewer strikes than notes is
            # the microphone path; as many strikes as notes and a low score
            # is the matching, and they are fixed in different places.
            say(hint_font.render(self._heard_line(), True, t.hud_text))

            # And what the SCORE rests on. One strike credits a whole chord,
            # so a number that mixes "heard" with "credited to the strum"
            # cannot answer "was I really that good".
            credit = self._credit_line()
            if credit:
                say(hint_font.render(credit, True, t.hud_text))

            if self._is_new_best:
                say(stat_font.render("New Best!", True, (255, 220, 50)), 10)

            weak = getattr(self, "_weakest_sections", [])
            if weak:
                section = weak[0]
                weak_text = (
                    f"Weakest: bars {section[0]+1}-{section[1]+1} "
                    f"({section[2]:.0f}%) -- press L to loop"
                )
                say(hint_font.render(weak_text, True, t.feedback_close), 10)

            for rec in self._recommendations:
                say(hint_font.render(rec, True, t.hud_accent), 6)

            say(hint_font.render(
                "SPACE to replay  |  L to loop weak section  |  ESC to menu",
                True, t.hud_text), 8)

            # Where the run log went. A file written silently is a file
            # nobody sends, and this one is the whole point of writing it.
            if self._run_log_note:
                say(hint_font.render(self._run_log_note, True, t.hud_text))
        else:
            say(hint_font.render("SPACE to replay  |  ESC to menu",
                                 True, t.hud_text), 14)

        # Centred on the screen as a BLOCK, so a run with recommendations and
        # one without are both readable rather than one of them hanging off
        # the bottom edge.
        total = sum(line.get_height() + gap for line, gap in lines)
        y = max(12, (h - total) // 2)
        for line, gap in lines:
            surface.blit(line, (w // 2 - line.get_width() // 2, y))
            y += line.get_height() + gap

    def _heard_line(self) -> str:
        """What the ear did, said apart from what the scoring did."""
        if self._matcher is None:
            return ""
        trace = self._matcher.strike_trace
        strikes = [t for t in trace if t.outcome != "string_taken_back"]
        credited = sum(1 for t in strikes
                       if t.outcome in ("hit", "close", "dead", "chord"))
        taken_back = self._matcher.chord_strings_corrected
        line = (f"{len(strikes)} strikes heard, {credited} of them landed on "
                f"a written note")
        if taken_back:
            line += f"; {taken_back} strings taken back by the string check"
        return line

    def _credit_line(self) -> str:
        """What the score rests on, said apart from the score itself.

        A six-string chord is credited from ONE strike: the strum is heard,
        the fretting of the other five is not. The chord verifier is what
        polices that, and it can only convict a string whose partials are not
        masked by a lower one -- which in an open chord is most of them. So a
        percentage that mixes the two cannot answer "was I really that good",
        and a player who feels the score is too kind is reading something
        real. This says how much of it was actually heard.
        """
        if self._matcher is None:
            return ""
        proved = self._matcher.notes_proved
        strum = self._matcher.notes_by_strum
        if proved + strum == 0:
            return ""
        line = f"{proved} of them were heard as themselves"
        if strum:
            line += f", {strum} credited to a strum that was heard"
        rescued = self._matcher.rescued_notes
        if rescued:
            line += f" ({rescued} confirmed from the audio)"
        return line

    # -- Timing report (Y) --

    TIMING_VERDICTS = {
        "fine": ("Your timing is fine.",
                 "Nothing here needs fixing. The rest is the music."),
        "latency": ("Most of your error is LATENCY.",
                    "Every strike is late by about the same amount, which one "
                    "offset removes. Press K."),
        "mixed": ("You have BOTH latency and scatter.",
                  "Press K to take out the constant part; what is left is "
                  "spread, and that needs slower practice, not a setting."),
        "scatter": ("Most of your error is SCATTER.",
                    "Your strikes disagree with each other, so no offset can "
                    "fix it. Slow the song down (PgDn) or widen the hit "
                    "window (G) while you learn the part."),
        "per_string": ("Your strings register at DIFFERENT delays.",
                       "That is neither latency nor playing, and one global "
                       "offset cannot remove it. See the per-string list."),
    }

    def _draw_timing_overlay(self, surface: pygame.Surface, layout: _Layout) -> None:
        """Show WHICH timing problem this is, not just that there is one.

        A median and a spread are two numbers; the shape of the distribution
        is the diagnosis. One narrow hill away from zero is latency and K
        removes it. One wide hill over zero is the playing. Two hills, or a
        split between strings, is something structural that neither fixes.
        """
        t = get_theme()
        w, h = layout.screen_w, layout.screen_h
        overlay = pygame.Surface((w, h), pygame.SRCALPHA)
        overlay.fill((0, 0, 0, 248))
        surface.blit(overlay, (0, 0))

        title_font = _get_font("arial", 26)
        body_font = _get_font("arial", 16)
        small_font = _get_font("arial", 13)
        cx = w // 2

        surface.blit(title_font.render("Timing report", True, t.hud_accent),
                     (cx - title_font.size("Timing report")[0] // 2, 14))

        report = self._matcher.timing_report() if self._matcher is not None else None
        if report is None:
            lines = [
                "Not enough measurements yet.",
                "",
                "Play a while with audio on (A), then press Y again.",
                "Strikes are only measured where exactly one tab note can",
                "explain them, so a riff repeating one pitch contributes",
                "nothing until the offset is close enough to be unambiguous.",
            ]
            y = h // 2 - len(lines) * 11
            for line in lines:
                surf = body_font.render(line, True, t.hud_text)
                surface.blit(surf, (cx - surf.get_width() // 2, y))
                y += 22
            self._draw_timing_footer(surface, layout, small_font)
            return

        headline, advice = self.TIMING_VERDICTS[report["verdict"]]
        colour = t.feedback_hit if report["verdict"] == "fine" else t.feedback_close
        surf = body_font.render(headline, True, colour)
        surface.blit(surf, (cx - surf.get_width() // 2, 50))
        surf = small_font.render(advice, True, t.hud_text)
        surface.blit(surf, (cx - surf.get_width() // 2, 72))

        self._draw_timing_histogram(surface, report, 60, 108, w - 120, 200)
        self._draw_timing_numbers(surface, report, 60, 356, body_font, small_font)
        self._draw_timing_strings(surface, report, cx + 100, 356, body_font, small_font)
        self._draw_timing_footer(surface, layout, small_font)

    def _draw_timing_footer(self, surface, layout, font) -> None:
        t = get_theme()
        note = self._timing_export_note or "Y to close   |   Shift+Y to save the measurements to a file"
        surf = font.render(note, True, t.hud_accent)
        surface.blit(surf, (layout.screen_w // 2 - surf.get_width() // 2,
                            layout.screen_h - 26))

    def _draw_timing_histogram(self, surface, report, x, y, width, height) -> None:
        """Bars over the error axis, with zero and the median marked.

        Drawn against the ACTUAL range of the samples rather than a fixed
        axis, because the interesting cases differ by an order of magnitude:
        a well-synced player sits inside +-40 ms, an unsynced one is a
        hundred milliseconds away and would be a single bar at the edge.
        """
        t = get_theme()
        bars = report["histogram"]
        if not bars:
            return
        font = _get_font("arial", 12)
        peak = max(count for _, count in bars) or 1
        step = max(2.0, width / max(1, len(bars)))
        baseline = y + height

        for i, (low, count) in enumerate(bars):
            bx = x + i * step
            bh = (count / peak) * (height - 18)
            late = low >= 0
            colour = t.feedback_miss if late else t.hud_accent
            pygame.draw.rect(surface, colour,
                             (int(bx), int(baseline - bh), max(1, int(step - 2)), int(bh)))

        pygame.draw.line(surface, t.hud_text, (x, baseline), (x + width, baseline), 1)

        bin_ms = self._matcher.timing_bin_ms()
        lows = [low for low, _ in bars]
        axis_lo, axis_hi = lows[0], lows[-1] + bin_ms

        def position(value_ms: float) -> int | None:
            if not axis_lo <= value_ms <= axis_hi:
                return None
            frac = (value_ms - axis_lo) / max(1e-6, axis_hi - axis_lo)
            return int(x + frac * (len(bars) * step))

        def mark(value_ms: float, colour, label: str, row: int) -> None:
            mx = position(value_ms)
            if mx is None:
                return
            pygame.draw.line(surface, colour, (mx, y), (mx, baseline + 5), 2)
            surf = font.render(label, True, colour)
            surface.blit(surf, (mx - surf.get_width() // 2, y - 15 - row * 15))

        # A well-synced player has both marks in nearly the same place, and
        # their labels then print on top of each other -- exactly the case
        # where the picture is supposed to be reassuring.
        zero_x, median_x = position(0.0), position(report["median_ms"])
        crowded = (zero_x is not None and median_x is not None
                   and abs(zero_x - median_x) < 110)
        mark(0.0, t.hud_text, "on the beat", 0)
        mark(report["median_ms"], t.feedback_close,
             f"your middle {report['median_ms']:+.0f} ms", 1 if crowded else 0)

        left = font.render(f"{axis_lo:+.0f} ms (early)", True, t.hud_text)
        right = font.render(f"{axis_hi:+.0f} ms (late)", True, t.hud_text)
        surface.blit(left, (x, baseline + 8))
        surface.blit(right, (x + width - right.get_width(), baseline + 8))

    def _draw_timing_numbers(self, surface, report, x, y, font, small) -> None:
        t = get_theme()
        surface.blit(font.render("What the numbers say", True, t.hud_accent), (x, y))
        y += 26
        rows = [
            (f"{report['count']} strikes measured",
             f"{report['ambiguous']} more could not be told apart from a neighbour"),
            (f"Middle error {report['median_ms']:+.0f} ms",
             "positive = you register late, so you feel forced to play early"),
            (f"Scatter +/-{report['spread_ms']:.0f} ms",
             "how far a typical strike sits from your own middle"),
            (f"Typical error {report['mean_error_ms']:.0f} ms",
             f"would drop to {report['residual_ms']:.0f} ms if the middle were "
             f"compensated (K)"),
            (f"K removes {100 * report['explained_fraction']:.0f}% of it",
             "the rest is scatter, which no offset can touch"),
        ]
        for headline, detail in rows:
            surface.blit(font.render(headline, True, t.hud_text), (x, y))
            y += 19
            surface.blit(small.render(detail, True, dimmed(t.hud_text, 0.75)), (x + 12, y))
            y += 22

    def _draw_timing_strings(self, surface, report, x, y, font, small) -> None:
        t = get_theme()
        surface.blit(font.render("Per string", True, t.hud_accent), (x, y))
        y += 26
        by_string = report["by_string"]
        if not by_string:
            surface.blit(small.render("no measurements yet", True, t.hud_text), (x, y))
            return

        names = {1: "high E", 2: "B", 3: "G", 4: "D", 5: "A", 6: "low E"}
        for string, (median, count) in by_string.items():
            colour = STRING_COLORS.get(string, (180, 180, 180))
            pygame.draw.rect(surface, colour, (x, y + 4, 12, 12), border_radius=2)
            thin = count < STRING_MIN_SAMPLES
            ink = dimmed(t.hud_text, 0.6) if thin else t.hud_text
            label = f"{names.get(string, string):>6}  {median:+6.0f} ms   ({count})"
            surface.blit(font.render(label, True, ink), (x + 20, y))
            y += 22

        y += 6
        gap = report["string_gap_ms"]
        if gap > 0:
            if report["string_gap_real"]:
                note = f"Spread between strings: {gap:.0f} ms — more than chance"
                colour = t.feedback_close
            else:
                note = f"Spread between strings: {gap:.0f} ms — within chance"
                colour = dimmed(t.hud_text, 0.8)
            surface.blit(small.render(note, True, colour), (x, y))
            y += 18
        surface.blit(small.render(
            f"(a string needs {STRING_MIN_SAMPLES} strikes to count, and the gap "
            "has to beat the scatter)", True, dimmed(t.hud_text, 0.7)), (x, y))

    def _export_timing_samples(self) -> None:
        """Write the raw measurements next to the settings, as CSV.

        The report answers the common questions; a file answers the ones
        nobody thought to ask yet, and can be looked at away from the app.
        """
        if self._matcher is None or not self._matcher.timing_samples:
            self._timing_export_note = "Nothing measured yet — play a while first."
            return
        stamp = time.strftime("%Y%m%d_%H%M%S")
        song = "".join(c if c.isalnum() else "_" for c in (self._song_key or "song"))[:40]
        # Read through the module, not a name bound at import: the test suite
        # redirects the config directory, and a name captured at import time
        # would sail past that straight into the user's real home folder.
        directory = config_module.CONFIG_DIR
        path = directory / f"timing_{song}_{stamp}.csv"
        try:
            directory.mkdir(parents=True, exist_ok=True)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("delta_ms,string,midi_note,note_ms\n")
                for s in self._matcher.timing_samples:
                    fh.write(f"{s.delta_ms:.1f},{s.string},{s.midi_note},{s.note_ms:.1f}\n")
        except OSError as exc:
            self._timing_export_note = f"Could not write the file: {exc}"
            return
        self._timing_export_note = f"Saved {len(self._matcher.timing_samples)} measurements to {path}"

    def record_frame_ms(self, ms: float) -> None:
        """One frame's work, for the run log.

        "Slow and stuttering" is a feeling, and a feeling cannot say whether
        the display is behind, the machine is throttling, or the audio thread
        is stalling -- the same problem the score had before the log named
        strikes and notes separately. So the frames are counted here and the
        header reports the median and the worst tenth.

        Only while the song is running: a frame spent on the settings screen
        or a paused picture says nothing about whether the app can keep up.
        """
        if not self._playing:
            return
        self._frame_ms.append(ms)
        if len(self._frame_ms) > self.FRAME_SAMPLES:
            del self._frame_ms[:len(self._frame_ms) - self.FRAME_SAMPLES]

    def forget_frame_measurements(self) -> None:
        """Throw away the frame history, because it is about to stop being
        about one thing.

        `_frame_ms` and `_frame_intervals` are rolling windows of the last
        FRAME_SAMPLES frames -- a minute at 60 Hz. Flipping the pacing in
        the middle of that leaves the log averaging a minute that was half
        one mode and half the other, which cannot show a difference however
        large the difference is. The player pressed the switch repeatedly,
        read "no difference", and was right about the number and wrong about
        the world: the number could not have said anything else.

        So a change of pacing starts the measurement again, and
        `frame_intervals_measured` then doubles as how long the mode being
        reported has actually been running.
        """
        self._frame_ms.clear()
        self._frame_intervals.clear()
        self._frame_shown_at = None

    def record_frame_shown(self, at_s: float) -> None:
        """When a picture actually went out, so the GAPS can be counted.

        `record_frame_ms` answers "can this machine keep up" -- it times the
        work before the wait that pads a frame out. It cannot answer the
        other question the player asks, which is whether the pictures arrive
        EVENLY: a machine drawing in 4 ms of a 16.7 ms budget can still hand
        them over raggedly, and a note that hesitates and then jumps double
        reads as juddering however much headroom the log reports.

        **What this cannot see, and it matters.** Without vsync `flip`
        returns before the panel has shown anything, so a frame the DISPLAY
        held twice is invisible from in here. This measures the app's own
        cadence and nothing else -- which is exactly what makes it worth
        having: a ragged cadence is the app's fault and fixable without
        vsync, while a dead-even one says the remaining judder is the beat
        between the app's timer and a panel running at some other rate, and
        only vsync answers that.

        A gap across a pause is not an interval, so the timestamp is dropped
        whenever the song is not running rather than charged to the next
        frame as a stutter that never happened.
        """
        previous = self._frame_shown_at
        self._frame_shown_at = at_s if self._playing else None
        if previous is None or not self._playing:
            return
        self._frame_intervals.append((at_s - previous) * 1000.0)
        if len(self._frame_intervals) > self.FRAME_SAMPLES:
            del self._frame_intervals[
                :len(self._frame_intervals) - self.FRAME_SAMPLES]

    def _interval_line(self, fh) -> None:
        """How evenly the pictures arrived, against their own usual gap.

        Measured against the MEDIAN interval rather than against 16.7 ms: the
        question is whether this app hands frames over at a steady rate, and
        a steady 17.4 ms is a different report from an average 16.7 that is
        really 16.7 and 33.3 in turns. The second one is what juddering is.
        """
        intervals = sorted(self._frame_intervals)
        if not intervals:
            fh.write("frame_interval_ms\t(nothing measured)\n")
            return
        median = intervals[len(intervals) // 2]
        uneven = sum(1 for ms in intervals
                     if abs(ms - median) > median * FRAME_EVEN_FRACTION)
        fh.write(f"frame_interval_median\t{median:.2f}\n")
        fh.write(f"frame_interval_best_tenth\t{intervals[int(len(intervals) * 0.1)]:.2f}\n")
        fh.write(f"frame_interval_worst_tenth\t{intervals[int(len(intervals) * 0.9)]:.2f}\n")
        fh.write(f"frames_per_second_shown\t{1000.0 / median:.1f}\n"
                 if median > 0 else "frames_per_second_shown\t(no gap)\n")
        fh.write(f"frames_uneven_percent\t{100 * uneven / len(intervals):.0f}\n")
        fh.write(f"frame_intervals_measured\t{len(intervals)}\n")

    def _frame_line(self, fh) -> None:
        """Median and worst-tenth frame, and how many frames were late.

        60 FPS is a 16.7 ms budget. A median well under it with a fat tail is
        something arriving in bursts; a median over it is the drawing itself,
        and those are fixed in different places.

        **And what was being DRAWN, because the three views are not the same
        price.** Measured on a dense song at 1920x1080: the board is 6-9 ms
        and the sheet 12-15, so a bare `frame_ms_median 15.6` can be a sheet
        working exactly as designed or a board in trouble, and nothing in the
        log could say which. The window size for the same reason -- these
        figures are mostly fill and blit, which scale with the pixels. Same
        rule as the practice speed beside a take and the gate beside the
        percentage of audio it discarded: a number is only readable next to
        what it is a number of.
        """
        frames = sorted(self._frame_ms)
        if not frames:
            fh.write("frame_ms\t(nothing measured)\n")
            return
        late = sum(1 for ms in frames if ms > FRAME_BUDGET_MS)
        fh.write(f"frame_ms_median\t{frames[len(frames) // 2]:.1f}\n")
        fh.write(f"frame_ms_worst_tenth\t{frames[int(len(frames) * 0.9)]:.1f}\n")
        fh.write(f"frame_ms_worst\t{frames[-1]:.1f}\n")
        fh.write(f"frames_over_budget_percent\t{100 * late / len(frames):.0f}\n")
        fh.write(f"frames_measured\t{len(frames)}\n")
        size = self._frame_size
        fh.write(f"frames_drawing\t{self._view} view, chords "
                 f"{CHORD_LEVEL_NAMES[self._chord_level]}, "
                 f"{size[0]}x{size[1]}\n")

    def _step_key_ready(self, key: int) -> bool:
        """Whether a stepping key may act now, or is a repeat arriving too fast.

        The first press of a key always acts. While it stays down, repeats are
        honoured at most every `STEP_KEY_REPEAT_S`, so holding it walks the
        setting at a readable pace instead of crossing the whole range in
        two thirds of a second -- and a burst of repeats drained after a
        stalled frame moves it by one step, not by ten.
        """
        now = time.monotonic()
        if key != self._step_key or now - self._step_key_at >= STEP_KEY_REPEAT_S:
            self._step_key = key
            self._step_key_at = now
            return True
        return False

    STATUS_NOTE_SECONDS = 8.0

    def write_sidecar(self) -> None:
        """Put this song's settings back beside the tab. Never raises.

        On the way OUT of a song and after anything expensive -- a
        measurement, an anchor pinned by ear -- rather than on every
        keypress. The file is small, but a cloud folder that sees it change
        forty times a minute is a cloud folder fighting itself.
        """
        if not self._song_path or not self._song_key:
            return
        try:
            from pickhero.tabs import sidecar
            best = None
            try:
                from pickhero.progress import ProgressTracker
                best = ProgressTracker().get_best(self._song_key)
            except Exception:
                pass
            sidecar.write(self._song_path, self._song_key, self._config, best)
        except Exception:
            # A song that plays beats a note about why its settings could
            # not be written down.
            pass

    def say(self, text: str) -> None:
        """The public name for `_say`, so the App can report into it.

        Ctrl+C is handled once for every screen, and it answers in the place
        that screen already puts its notes.
        """
        self._say(text)

    def copy_text(self) -> str:
        """The song's whole HUD as text, sync panel included.

        The panel is where every number this project argues about lives --
        the sync points, the bar map, the offsets, the tuning -- and the
        player was reading them off a photograph of his monitor.
        """
        out = [f"Song: {self._song_key}"]
        try:
            out += [t for t, _role, _shift in self.tuning_segments()]
            out += [t for t, _ in self.sync_block_lines()]
            out += [t for t, _ in self._left_notes()]
            out += [t for t, _ in self.footer_segments()]
        except Exception:
            # A HUD that cannot describe itself must not take the key down
            # with it: half the lines copied beats a traceback.
            pass
        return "\n".join(line for line in out if line)

    def _say(self, text: str) -> None:
        """Put one line on screen for a few seconds.

        For what the live HUD cannot say by itself -- a file that was just
        written, a gate that just moved. It expires rather than being cleared
        by hand, because a status message that outlives its situation is the
        other half of the same fault.
        """
        self._status_note = text
        self._status_note_until = time.monotonic() + self.STATUS_NOTE_SECONDS

    def _status_note_text(self) -> str:
        """The note, while it is still news."""
        if self._status_note and time.monotonic() < self._status_note_until:
            return self._status_note
        return ""

    def _export_run_log(self) -> None:
        """Write everything the audio path did this run, as one text file.

        A percentage cannot be debugged. The same take that scored 35 % in
        the app scored 97 % when the identical detector and matcher were run
        over the recording offline, and nothing on screen could say which of
        the two dozen steps in between lost the notes -- whether they were
        never heard, heard as something else, heard at the wrong moment, or
        heard and then taken back by the string check. This file says which,
        strike by strike, so the next question is asked of evidence.
        """
        if self._matcher is None:
            self._run_log_note = "Nothing to write — audio was off (A)."
            self._say(self._run_log_note)
            return
        stamp = time.strftime("%Y%m%d_%H%M%S")
        song = "".join(c if c.isalnum() else "_" for c in (self._song_key or "song"))[:40]
        # Read through the module, not a name bound at import: the test suite
        # redirects the config directory.
        directory = config_module.CONFIG_DIR
        path = directory / f"run_{song}_{stamp}.txt"
        try:
            directory.mkdir(parents=True, exist_ok=True)
            with open(path, "w", encoding="utf-8") as fh:
                self._write_run_log(fh)
        except OSError as exc:
            self._run_log_note = f"Could not write the file: {exc}"
            self._say(self._run_log_note)
            return
        done = self._song_completed or self._playback_ms >= self._timeline.duration_ms
        where = "" if done else f" — up to {self._playback_ms / 1000:.0f} s"
        self._run_log_written = True
        self._run_log_note = f"Run written to {path}{where}"
        self._say(self._run_log_note)

    def _write_strike_delay(self, fh, matcher) -> None:
        """How stale the strikes really were, beside the budget they had.

        The two numbers this pair replaces were an assumption and a
        percentage. `late_window_ms` says what the app allows; nothing said
        what it needed, so a run whose strikes arrived 455 ms late looked
        exactly like one whose strikes arrived 280 ms late, and the 455 one
        scored 11 % of its notes against 95 %.

        `budget` is `hit_window + late_window`: past it `_mark_missed_notes`
        has already resolved the note, so the strike arrives to find nothing
        left to credit. **`over_budget_percent` is the number that matters**
        -- not because it is a percentage but because it is a percentage OF
        something the next line names.

        Same rule as strikes-heard beside notes-credited, and as the practice
        speed beside a take: a number is only readable next to what it is a
        number of.
        """
        delays = sorted(t.playback_ms - t.adjusted_ms
                        for t in matcher.strike_trace)
        if not delays:
            return
        budget = self._config.timing_window_ms + matcher.late_window_ms
        over = sum(1 for d in delays if d > budget)
        median = delays[len(delays) // 2]
        worst_tenth = delays[int(len(delays) * 0.9)]
        fh.write(f"strike_delay_median\t{median:.0f}\n")
        fh.write(f"strike_delay_worst_tenth\t{worst_tenth:.0f}\n")
        fh.write(f"strike_delay_budget\t{budget:.0f}"
                 f"\t{budget - worst_tenth:+.0f} ms spare at the worst tenth\n")
        fh.write(f"strike_delay_over_budget_percent"
                 f"\t{100 * over / len(delays):.0f}"
                 f"\t({over} of {len(delays)} strikes arrived after their note"
                 f" had been marked missed)\n")

    def _write_run_log(self, fh) -> None:
        """The body of the run log. Split out so a test can read it back."""
        matcher = self._matcher
        stats = matcher.get_statistics()
        capture = self._audio_capture
        ac = self._config.audio
        fh.write("# MySician run log\n")
        # WHICH BUILD wrote this. Three fixes in a row came back as "does
        # nothing" while their code was in the tree and under test, and each
        # was an older EXE -- without this line "is it fixed" and "did it
        # reach the machine" are the same question with no way to tell them
        # apart.
        from pickhero.build_info import build_stamp
        fh.write(f"build\t{build_stamp()}\n")
        fh.write(f"song\t{self._song_key}\n")
        fh.write(f"notes_written\t{len(self._timeline.notes)}\n")
        # How far the run actually got. D can be pressed at any moment, and a
        # log stopped a third of the way in has two thirds of its notes still
        # PENDING -- which reads as a catastrophic score to anybody who
        # divides hits by notes_written. A number is only readable next to
        # what it is a number of.
        pending = sum(1 for note in self._timeline.notes
                      if matcher.get_note_state(note) is MatchType.PENDING)
        fh.write(f"notes_reached\t{len(self._timeline.notes) - pending}\n")
        fh.write(f"notes_not_reached\t{pending}\n")
        fh.write(f"reached_ms\t{self._playback_ms:.0f}\n")
        fh.write(f"song_ms\t{self._timeline.duration_ms:.0f}\n")
        fh.write(f"played_to_the_end\t{bool(self._song_completed)}\n")
        # Only where there is something to say. A tab read whole is the
        # ordinary case, so a line reading 0 on almost every run is the
        # wallpaper the HUD was cut down to remove -- and the reason goes
        # beside the count, because the count alone sends the next report
        # back here knowing no more than the first one did.
        meta = self._timeline.metadata
        if meta.unreadable_notes or meta.unreadable_reasons:
            # Either, not the count: a reason that is not about a note --
            # a repeat this reader does not read, a bar that does not fill
            # its signature -- would otherwise never reach the log that
            # gets sent.
            fh.write(f"unreadable_notes\t{meta.unreadable_notes}"
                     f"\t{'; '.join(meta.unreadable_reasons)}\n")
        if self._loop_enabled and self._loop_start_ms is not None:
            fh.write(f"loop\t{self._loop_start_ms:.0f}-"
                     f"{'' if self._loop_end_ms is None else f'{self._loop_end_ms:.0f}'}"
                     f" ms (the same bars were played over and over)\n")
        fh.write(f"tempo_percent\t{int(self._tempo_factor * 100)}\n")
        if len(self._tempo_spans) > 1:
            # Which stretch of the song ran at which speed. `tempo_percent`
            # above is the speed at the END, and on a run that changed it
            # that number describes one half and is read as describing both.
            fh.write("tempo_sections\t" + "   ".join(
                f"{at / 1000:.0f}s:{int(round(f * 100))}%"
                for at, f in self._tempo_spans) + "\n")
        fh.write(f"hit_window_ms\t{self._config.timing_window_ms:.0f}\n")
        fh.write(f"sync_offset_ms\t{self._config.audio_latency_offset_ms:.0f}\n")
        fh.write(f"audio_offset_ms\t{matcher.audio_offset_ms:.1f}\n")
        fh.write(f"late_window_ms\t{matcher.late_window_ms:.0f}\n")
        self._write_strike_delay(fh, matcher)
        fh.write(f"audio_anchor_ms\t{self._audio_anchor_ms:.1f}\n")
        fh.write(f"audio_anchor_song_ms\t{self._audio_anchor_song_ms:.1f}\n")
        # Every anchor this run took, and how far each one moved the offset.
        # The offset that matters is the one in force when a strike arrives,
        # and a run with 112 seeks used a different one in every block: the
        # single value printed above cannot say that, and a whole session
        # went on reconstructing it by hand from the strike table.
        if self._anchor_moves:
            # The first anchor of a run moves the offset from nothing, which
            # is not a move; the worst is over the ones that re-set a value
            # already in use.
            moved = [abs(d) for _, _, d in self._anchor_moves[1:]]
            worst = f"\tworst move {max(moved):.0f} ms" if moved else ""
            fh.write(f"audio_anchors\t{len(self._anchor_moves)}{worst}\n")
            shown = self._anchor_moves[-MAX_LOGGED_ANCHORS:]
            fh.write("audio_anchor_at\t" + "  ".join(
                f"{ms / 1000:.0f}s:{off:.0f}ms({d:+.0f})"
                for ms, off, d in shown) + "\n")
        # The INPUT device's clock against the song's, which is the one
        # comparison the log never made -- and the one that decides whether a
        # strike reaches its note at all. A ratio over 1 means the sample
        # counter runs SLOW, so every strike is stamped earlier than it
        # happened and the lag grows for the whole song. On the run that found
        # this it was 1.0061: 6 ms a second, past the budget after a minute.
        # `pulled` is what the tracking loop put back; without it a feature
        # that cannot be seen working is indistinguishable from one that does
        # not work.
        if self._audio_clock_heard_ms > 1000.0:
            ratio = self._audio_clock_song_ms / self._audio_clock_heard_ms
            # Beside how much of the run it was measured over, and how many
            # frames were thrown out for spanning a gap. A ratio built from
            # four frames is not a reading, and a run with thousands of gaps
            # is a run where something kept stopping the song clock.
            fh.write(f"audio_clock_ratio\t{ratio:.4f}\t"
                     f"({(ratio - 1.0) * 1000:+.1f} ms per second"
                     f" over {self._audio_clock_song_ms / 1000:.0f} s"
                     f" measured, {self._audio_clock_gaps} frame(s) skipped"
                     f" as gaps)\n")
        fh.write(f"audio_clock_pulled_ms\t{self._audio_clock_pulled_ms:.0f}\t"
                 f"worst error {self._audio_clock_worst_ms:.0f} ms"
                 f" (slack {AUDIO_CLOCK_SLACK_MS:.0f})\n")
        fh.write(f"sample_rate\t{getattr(capture, '_sample_rate', ac.sample_rate)}\n")
        describe = getattr(capture, "describe_device", None)
        fh.write(f"input_device\t{describe() if describe else '(unknown)'}\n")
        dropped = getattr(capture, "dropped_buffers", 0)
        busy = getattr(capture, "dropped_while_busy", 0)
        # Said apart, because they mean opposite things. A dropout while a
        # background measurement is running costs nothing -- it does not use
        # the microphone and the player is not meant to be playing -- and the
        # same number during a run loses notes at random.
        fh.write(f"dropped_buffers\t{dropped}"
                 + (f"\t({busy} of them while measuring — those cost nothing)"
                    if busy else "") + "\n")
        # A take recorded during THIS run, because a log and a WAV that
        # describe the same playing are only usable together if one of them
        # says so. `start_sample` is in the manifest beside it.
        take = getattr(capture, "take", None)
        if take is not None:
            lost = (f", {take.dropped_blocks} block(s) LOST"
                    if take.dropped_blocks else "")
            fh.write(f"take\t{take.dir.name}\t{take.seconds:.0f} s{lost}\n")
        # The OUTPUT, which this log never mentioned. A run where the sound
        # went wrong and a run where it did not are otherwise identical here.
        fh.write(f"output_device\t{output.describe()}\n")
        # Apart from the line above, because they are different faults.
        # The app does not CHOOSE an output -- SDL takes the system
        # default when the mixer first opens and holds it for the whole
        # session -- so this cannot say which one is playing. What it
        # rules out is the worst case: a device the player is listening
        # through that SDL cannot see at all.
        fh.write(f"output_devices\t{output.describe_devices()}\n")
        # And the DEVICE's own rate beside the stream's. The two were
        # the fault that cost several sittings: the player's Scarlett
        # stood at 48 kHz while `output_device` printed 44100, both
        # true, and nothing said the OS was converting between them.
        # Its own line, because a stream rate and a device rate are
        # fixed in two different places.
        fh.write(f"output_device_rate\t{output.describe_device_rate()}\n")
        # The OTHER thing in this process that makes sound. A hum that
        # survives Shift+A is not the mixer, and a log naming only the mixer
        # cannot say that.
        fh.write(f"midi_output\t{midi_playback.output_name()}\n")
        # A stutter that clears when the song is PAUSED is a backlog, and
        # pausing is the one thing that drains these every frame without
        # doing anything else. If Shift+A does nothing while it stutters,
        # the main loop is not reading keys either -- which is a stalled
        # frame, not a bad mixer. These two numbers tell the two apart.
        fh.write(f"worst_note_backlog\t"
                 f"{getattr(capture, 'worst_note_backlog', 0)}\n")
        fh.write(f"worst_window_backlog\t"
                 f"{getattr(capture, 'worst_window_backlog', 0)}\n")
        # Whether the engraver is really in this build. It imports perfectly
        # happily without its 20 MB of data files and then renders an empty
        # page, and the EXE is the only place that question is settled -- so
        # the answer travels in the log rather than being assumed.
        fh.write(f"engraver\t{_engraver_state()}\n")
        fh.write(f"noise_gate_db\t{ac.noise_gate_db:.0f}"
                 f"\t{'auto' if self._auto_gate else 'von Hand'}\n")
        # The input level, in the same units the HUD shows (RMS of one hop).
        # A weak input does not lose strikes, it corrupts their PITCH -- which
        # looks exactly like bad playing from the score alone. Measured on the
        # player's own take: the loudest hop above -38 dB reads 91-96 %, at
        # -44 dB it is 83 %, at -50 dB 52 %. So these three numbers settle in
        # one reading what would otherwise be a round trip of guessing.
        report = self._level_report()
        if report is not None:
            fh.write(f"level_loudest_db\t{report.loudest:.1f}\n")
            fh.write(f"level_median_playing_db\t{report.median_playing:.1f}\n")
            fh.write(f"level_under_gate_percent"
                     f"\t{report.under_gate_percent:.0f}\n")
            # The room is measured while the song is NOT running, never as a
            # low percentile of the playing: across one session's reference
            # takes that percentile ran from -35 dB on a dense passage to
            # -94 dB on a sparse one against a recorded room of -73, so it
            # reports how busy the playing was. Without it there is no honest
            # gate to suggest, and none is printed.
            if report.room is None:
                fh.write("level_room_db\t(nicht gemessen)\n")
            else:
                low, high = report.band
                # Beside what it is a number of: the quietest stretch of
                # the not-playing audio, and how much of that there was to
                # choose from. A room measured over one count-in and a room
                # measured over a pause as well are different measurements,
                # and the value alone cannot say which this was.
                fh.write(f"level_room_db\t{report.room:.1f}"
                         f"\t(quietest {ROOM_SAMPLES} frames of"
                         f" {self._room_seen} not playing)\n")
                # A percentage of discarded audio is only readable next to
                # the value that would not have discarded it -- the same rule
                # as "up to 40 s" beside a half-finished run.
                fh.write(f"gate_suggested_db\t{report.suggested:.0f}"
                         f"\t(band {low:.0f} to {high:.0f}"
                         f"{', empty' if low > high else ''})\n")
                # The verdict, not two numbers eight lines apart. A room that
                # no permitted gate can clear is the wrong INPUT, and the run
                # that produced this rule read a room of -37.3 against a
                # playing median of -37.2 -- the input sounding the same
                # whether the guitar was played or not.
                if report.hears_the_room:
                    fh.write(f"input_hears_the_room\tyes"
                             f"\t(room {report.room:.1f} dB vs playing "
                             f"{report.median_playing:.1f} dB — check the "
                             f"device)\n")
            # The same sentence the completion screen shows, so a log and a
            # screenshot of one run cannot say different things about it.
            fh.write(f"level_verdict\t{report.verdict}"
                     f"\t{report.headline()}\n")
        else:
            fh.write("level_loudest_db\t(nothing measured)\n")
        fh.write(f"confidence_threshold\t{ac.confidence_threshold}\n")
        fh.write(f"onset_threshold\t{ac.onset_threshold}\n")
        fh.write(f"calibrated\t{bool(getattr(self._config, 'calibration', None))}\n")
        fh.write(f"chord_verify\t{getattr(self._config, 'chord_verify', True)}\n")
        fh.write(f"bend_check\t{getattr(self._config, 'bend_check', True)}\n")
        fh.write(f"chord_partial_credit\t{self._chord_partial_credit}\n")
        fh.write(f"max_fret\t{self._config.max_fret}\n")
        fh.write(f"active_strings\t{self._config.active_strings}\n")
        fh.write(f"wait_mode\t{self._wait_mode}\n")
        fh.write(f"hits\t{stats['hits']}\n")
        fh.write(f"close\t{stats['close']}\n")
        fh.write(f"misses\t{stats['misses']}\n")
        # What the score rests on. A six-string chord is credited from one
        # strike, so hits alone cannot say how much was actually heard.
        # Where the score comes from, split by how many strings the tab
        # writes at that instant. A chord is credited from one strike, so a
        # single number cannot say whether 80 % was played or strummed: on
        # the run that raised the question, single notes read 20 % and
        # four-string chords 94 %.
        from collections import Counter
        per_onset = Counter(n.timestamp_ms for n in self._timeline.notes)
        sizes: dict[int, list[int]] = {}
        for note in self._timeline.notes:
            state = matcher.get_note_state(note)
            if state is MatchType.PENDING:
                continue
            row = sizes.setdefault(per_onset[note.timestamp_ms], [0, 0])
            row[1] += 1
            if state in (MatchType.HIT, MatchType.CLOSE):
                row[0] += 1
        for size in sorted(sizes):
            green, total = sizes[size]
            fh.write(f"chord_of_{size}\t{green}/{total}"
                     f"\t{100 * green / total:.0f}%\n")
        fh.write(f"notes_heard_as_themselves\t{matcher.notes_proved}\n")
        fh.write(f"notes_credited_to_a_strum\t{matcher.notes_by_strum}\n")
        fh.write("notes_from_a_common_period\t"
                 f"{matcher.notes_from_common_period}\n")
        fh.write(f"strings_taken_back\t{matcher.chord_strings_corrected}\n")
        fh.write(f"chord_windows_judged\t{matcher.chord_verifications}\n")
        # And the half that was missing: how many strikes never got a window
        # at all, because the next onset arrived inside the 200 ms the
        # verifier needs. On dense strumming that is most of them -- and a
        # chord credited from one strike with NOTHING checking it is exactly
        # the *"bei Akkorden wird nur ein Ton erkannt und alles ist gruen"*
        # the player reports. One judged beside none dropped is a quiet
        # song; one judged beside thirty dropped is the answer.
        fh.write(f"windows_dropped_short\t"
                 f"{getattr(capture, 'windows_dropped_short', 0)}\n")
        fh.write(f"rescued_notes\t{matcher.rescued_notes}\n")
        # Where the rescues that did NOT happen were lost. Held but never
        # asked means the audio window never arrived (a strike too close to
        # the next one); asked but refused means the verifier could not find
        # the written note in the sound. Those are fixed in different places,
        # and a single "rescued 12" cannot tell them apart -- reconstructing
        # it by hand from the strike table is what the last report cost.
        held, asked = matcher.rescue_held, matcher.rescue_asked
        fh.write(f"rescue_held\t{held}\n")
        fh.write(f"rescue_no_window\t{max(0, held - asked)}\n")
        fh.write(f"rescue_asked\t{asked}\n")
        fh.write(f"rescue_already_credited\t{matcher.rescue_already_credited}\n")
        fh.write(f"rescue_refused\t{matcher.rescue_refused}\n")
        fh.write(f"bends_judged\t{matcher.bends_judged}\n")
        fh.write(f"bends_short\t{matcher.bends_short}\n")
        # The recording's own sync, so "it feels out" becomes a number. The
        # stretch itself keeps time to 2 ms a minute (tools/check_timestretch),
        # so anything felt here is drift or latency, not the tempo.
        player = self._mp3_player
        if player is not None:
            fh.write(f"mp3_worst_drift_ms\t{player.worst_drift_ms:.0f}\n")
            fh.write(f"mp3_resyncs\t{player.resyncs}\n")
            fh.write(f"mp3_worst_seek_ms\t"
                     f"{getattr(player, 'worst_seek_ms', 0.0):.0f}\n")
            fh.write(f"mp3_time_scale\t{player.time_scale:.3f}\n")
        anchors = self._mp3_anchors()
        sync = self._sync_map()
        # WHERE they came from, beside how many there are. It decides how
        # far one segment may bend (`syncmap.MADE_MIN_RATE`), so two logs
        # with the same point count can follow the recording very
        # differently -- and nothing else in the log could say which.
        fh.write(f"mp3_sync_points\t{len(anchors)}\t"
                 + self._sync_map_words(sync) + "\t"
                 + " ".join(f"{at / 1000:.0f}s:{off:+.0f}ms"
                            for at, off in anchors) + "\n")
        # One rate per gap between points. Two numbers pulling in OPPOSITE
        # directions is the whole reason this is a list: no single rate, and
        # no stretched copy of the recording, can express it.
        fh.write(f"mp3_sync_sections\t{len(sync.rates())}\t"
                 + " ".join(f"{(1 / rate - 1) * 100:+.2f}%"
                            for rate in sync.rates()) + "\n")
        # How far the picture had to be pulled to stay with the recording,
        # and how much of that the map was already doing. A large pull with
        # few points says where the next point belongs.
        # WHERE the points are, next to how many there are. Beyond the
        # outermost one the map extrapolates, and a song whose points stop
        # two thirds of the way through is a song whose last minute is a
        # guess -- which is exactly what "synced at the start, apart at the
        # end" looks like from the inside. Measured on the song that
        # prompted it: 5 of 41 windows readable, all of them before 2:48 of
        # a 4:03 song, and a fitted drift of 3 % where a real one is about 1.
        if anchors:
            covered = 100.0 * (anchors[-1][0] - anchors[0][0]) / max(
                1.0, self._timeline.duration_ms)
            fh.write(f"mp3_sync_covers\t{anchors[0][0] / 1000:.0f}"
                     f"-{anchors[-1][0] / 1000:.0f}s of "
                     f"{self._timeline.duration_ms / 1000:.0f}s"
                     f"\t{covered:.0f}%\n")
        # What the player corrected BY EAR, apart from what was measured.
        # The two are fixed in different places -- Ctrl+S measures the first
        # again and Shift+S adds to the second -- so a single count cannot
        # say which of them a reading of this log is about.
        fixes = self._mp3_corrections()
        fh.write(f"mp3_corrections\t{len(fixes)}\t"
                 + " ".join(f"{at / 1000:.0f}s:{off:+.0f}ms"
                            for at, off in fixes) + "\n")
        # A stretch of the tab written in another key. Not a sync fault and
        # no map can repair it, which is why it is said rather than fitted --
        # and why a log that carries it saves the session this cost by hand.
        if self._key_gaps:
            fh.write("key_gaps\t" + str(len(self._key_gaps)) + "\t"
                     + " ".join(f"{g.from_s:.0f}-{g.to_s:.0f}s:"
                                f"{g.semitones:+d}" for g in self._key_gaps)
                     + "\n")
        fh.write(f"mp3_worst_pull_ms\t{self._worst_sync_pull_ms:.0f}\n")
        fh.write(f"mp3_snaps\t{self._mp3_snaps}\n")
        fh.write(f"mp3_leads\t{'yes' if self._mp3_led else 'no'}\n")
        if self._mp3_not_advancing:
            fh.write("mp3_not_advancing\tyes\tthe recording's own position "
                     "stopped moving, so it was not allowed to lead\n")
        # A recording SHORTER than the tab stops while the song runs on, and
        # from the inside that is a backing track that broke. The tab is as
        # long as it is WRITTEN, so an outro the guitar sits out can leave
        # seconds of song after the last of the music -- which is also the
        # state that used to snap the picture back to the beginning.
        if self._mp3_player is not None and self._mp3_player.ended:
            fh.write(f"mp3_ran_out\tyes\tthe recording ended before the "
                     f"tab did ({self._timeline.duration_ms / 1000:.0f}s "
                     f"written)\n")
        fh.write(f"seeks\t{self._seeks}\n")
        # How often the pause rewind gave onsets back. A run with many
        # of them replayed that much of itself, so the score is the best
        # of several attempts at those stretches -- the same cost
        # `forget_from` already names, and a number is the only way to
        # see how much of it a run actually paid.
        fh.write(f"pause_rewinds\t{self._pause_rewinds}\n")
        self._frame_line(fh)
        self._interval_line(fh)
        # Which pacing this reading came from. Two logs that differ in the
        # one thing being tested are worth nothing if neither says which was
        # which -- and this session has already lost a day to exactly that.
        fh.write(f"vsync\t{self._config.display.vsync_outcome}\n")
        fh.write("pacing\t"
                 f"{'steady' if self._config.display.steady_pace else 'system timer'}\n")
        if self._clock_real_ms > 0:
            ratio = self._clock_song_ms / self._clock_real_ms
            fh.write(f"clock_real_s\t{self._clock_real_ms / 1000:.1f}\n")
            fh.write(f"clock_song_s\t{self._clock_song_ms / 1000:.1f}\n")
            fh.write(f"clock_ratio\t{ratio:.4f}\n")
            fh.write(f"clock_lost_ms\t"
                     f"{self._clock_real_ms - self._clock_song_ms:.0f}\n")
            fh.write(f"clock_stalls\t{self._clock_stalls}\n")
        fh.write(f"timing_samples\t{len(matcher.timing_samples)}\n")
        fh.write(f"timing_ambiguous\t{matcher.timing_ambiguous}\n")

        fh.write("\n# every strike the audio thread produced\n")
        fh.write("strike_ms\tadjusted_ms\tplayback_ms\tmidi\tconf"
                 "\tunpitched\tsubharm\toutcome\tnote_ms\tsemitones\n")
        for t in matcher.strike_trace:
            fh.write(
                f"{t.strike_ms:.1f}\t{t.adjusted_ms:.1f}\t{t.playback_ms:.1f}"
                f"\t{t.midi_note}\t{t.confidence:.2f}\t{int(t.unpitched)}"
                f"\t{int(t.subharmonic)}\t{t.outcome}"
                f"\t{'' if t.note_ms is None else f'{t.note_ms:.1f}'}"
                f"\t{'' if t.semitones is None else t.semitones}\n")

        # Every written note and what became of it -- with the BAR it is in,
        # the fret and what the tab asked for there. Milliseconds locate a
        # note for a machine and for nobody else: "practise bar 36 to 45" is
        # something a player can act on and "practise at 78341 ms" is not.
        # The fret and the technique are here for the same reason -- a run of
        # bends and a stretch across four frets fail for different causes and
        # are practised differently -- and because they make the log readable
        # WITHOUT the tab file beside it, which is what lets a log be handed
        # to anybody who does not have the song.
        starts = [m.start_ms for m in self._timeline.measures]
        written_at: dict[int, int] = {}
        for note in self._timeline.notes:
            key = int(round(note.timestamp_ms))
            written_at[key] = written_at.get(key, 0) + 1
        fh.write("\n# every written note and how it ended up\n")
        fh.write("note_ms\tbar\tstring\tfret\tmidi\ttech\tchord\tverdict\n")
        for note in sorted(self._timeline.notes,
                           key=lambda n: (n.timestamp_ms, -n.string)):
            # A tab that parsed without measure info has no bars to name,
            # and a "0" there would read as one. Same rule as the technique
            # column: a dash says the answer is missing, a number says it is
            # this one.
            bar = (bisect.bisect_right(starts, note.timestamp_ms + 1e-6)
                   if starts else "-")
            fh.write(f"{note.timestamp_ms:.1f}\t{bar}\t{note.string}"
                     f"\t{note.fret}\t{note.midi_note}"
                     f"\t{_technique_flags(note)}"
                     f"\t{written_at.get(int(round(note.timestamp_ms)), 1)}"
                     f"\t{matcher.get_note_state(note).value}\n")

    def _step_help(self) -> None:
        """H opens the help, walks its pages, and closes after the last one.

        One key rather than two, the way `Shift+T` walks the three views:
        the page is chosen by LOOKING at it, so what the key has to do is
        keep going until the right one is up. Opening always starts at page
        one -- a help page that remembers where you left it answers a
        question you are no longer asking.
        """
        if not self._show_help:
            self._show_help = True
            self._help_page = 0
        elif self._help_page + 1 < self._help_page_count():
            self._help_page += 1
        else:
            self._show_help = False
            self._help_page = 0

    def _help_typing(self, event: pygame.event.Event):
        """Every key while the help page's search box owns them.

        ESC and ENTER both shut the box and put the pages back -- two ways
        out because the player arrives at this screen with ESC under his
        finger and ENTER is what a text box means by "done". Neither leaves
        the song: ESC is the way back to the song list everywhere else, and
        falling through to that while typing would throw the run away.
        """
        if event.key in (pygame.K_ESCAPE, pygame.K_RETURN):
            self._help_find = None
            return None
        if event.key == pygame.K_BACKSPACE:
            # An empty box takes one more backspace to shut, so a key held
            # down to clear a query does not also close the search.
            self._help_find = self._help_find[:-1] or ""
            return None
        ch = event.unicode
        if ch and ch.isprintable() and ch not in ("\r", "\n", "\t"):
            self._help_find += ch
        return None

    def help_hits(self):
        """What the search has to show, or [] while nothing is typed."""
        if not self._help_find:
            return []
        return help_search.search(self._help_find, self.help_blocks())

    def _help_page_count(self) -> int:
        """How many pages the help needs at the window it is drawn in."""
        h = self._last_layout.screen_h if self._last_layout else 720
        pages = help_page_layout(
            [help_block_height(len(items), size)
             for _, items, size in self.help_blocks()],
            HELP_TOP_PX, h - HELP_BOTTOM_PAD_PX)
        return max(1, len(pages))

    def help_blocks(self) -> list[tuple[str, list, str]]:
        """The help page as data: (heading, items, text size).

        Data rather than drawing calls because this is now the ONE place
        every bound key is written down -- the footer carries the twelve
        worth watching while playing, and the rest live here. A test reads
        handle_event's own source against this, so adding a shortcut and
        forgetting to document it fails in the suite instead of shipping a
        key nobody can find.

        An item is one of three things: a line of text; a (colour, line)
        pair for a colour swatch; or a (label, value) pair, where the value
        is what that setting is RIGHT NOW. The last one is why this page is
        worth opening mid-song and not only once: "G: hit window" is a key,
        "±150 ms" is the answer to the question you opened the page with.
        """
        t = get_theme()
        meta = self._timeline.metadata
        return [
                ("Reading the Track", [
                "The number on each note is the fret to press (0 = open).",
                "A note's colour matches its row, so it names the string.",
                "Standard: the board scrolls right-to-left. Play as the",
                "  START of a note reaches the hit line, not its middle.",
                "  A note it is done with is dimmed out of the way.",
                "Hybrid: the sheet holds still and the playhead moves.",
                "  Nothing is dimmed — the row behind the playhead keeps",
                "  its verdict colours, so you can look back at the run.",
                "Tab page: the engraved score, a dot under each note.",
                ], "body"),

                ("The 6 Rows = 6 Guitar Strings", [
                (STRING_COLORS.get(s, (180, 180, 180)), label)
                for s, label in (
                    (1, "Row 1 (top)      = high E  (thinnest)"),
                    (2, "Row 2               = B"),
                    (3, "Row 3               = G"),
                    (4, "Row 4               = D"),
                    (5, "Row 5               = A"),
                    (6, "Row 6 (bottom) = low E  (thickest)"),
                )
                ], "body"),

                ("Techniques (badge above the note says which)", [
                "\u00bd  1  1\u00bd   BEND. Fret the note, then push the string until",
                "     the pitch rises. \u00bd is one fret, 1 is two. The white",
                "     curve inside the note draws the same thing.",
                "SL   SLIDE. Strike only the first note and slide into the",
                "     second. The bar between them rises to the right for",
                "     up the neck. A short stub is a slide off into nothing.",
                "H    HAMMER-ON. Strike the first note, then hammer the",
                "     finger down for the second without striking again.",
                "P    PULL-OFF. The same in reverse, lifting the finger.",
                "PM   PALM MUTE starts here and runs on until the notes",
                "     stop being drawn as short stubs. Rest the picking",
                "     hand on the strings; the pitch stays the written one.",
                "X    DEAD NOTE. Damp the string with the fretting hand and",
                "     strike it: a click, no pitch. Counts as played as long",
                "     as you strike it in time — there is no pitch to check.",
                "",
                "H, P and SL notes are not struck, so they score with the",
                "note they came from. Bends are scored leniently: the pitch",
                "has to land in the right region, not on the target exactly.",
                ], "body"),

                ("Scoring (colours change after you play)", [
                (t.feedback_hit, "Green \u2014 you played the correct note"),
                (t.feedback_close, "Yellow \u2014 close, off by 1 semitone"),
                (t.feedback_miss, "Red \u2014 missed, or not played in time"),
                (unsure(t.feedback_hit),
                 "Drained \u2014 that verdict rests on nothing about THIS"),
                (unsure(t.feedback_miss),
                 "  string. Green: credited because a strum was heard."),
                (unsure(t.feedback_close),
                 "  Red: something was struck and could not be read."),
                "It still counts the same. The colour only says how much",
                "the app could actually check \u2014 a drained red is not",
                "evidence that you played it wrong.",
                ], "body"),

            # Every key handle_event answers is here, because the footer is now
            # one line of the twelve worth watching WHILE playing. A key that is
            # bound and written down nowhere is a key nobody finds, and this
            # overlay is the only place left that can carry them all.
                ("Playing", [
                ("SPACE: play/pause — restarting gives back up to "
                 f"{PAUSE_REWIND_ONSETS} strokes, at most a bar, "
                 "then counts 1 s in",
                 "playing" if self._playing else "paused"),
                "HOME: restart     ESC: song list",
                "LEFT/RIGHT: a beat   Shift: a bar   Ctrl: 30 seconds",
                "The strip along the bottom is the whole song: click it to",
                "  jump, drag it to spool. Each dot is a note on its string,",
                "  and it turns green, yellow or red as you play it.",
                "RIGHT-drag the strip to mark a passage: it sets the loop and",
                "  goes there, and waits for SPACE.",
                "Going back does NOT erase how it went — playing on from a",
                "  point re-judges from there and keeps what is behind it.",
                ("PgDn/PgUp: practice speed, kept for this song",
                 f"{meta.tempo} BPM ({int(self._tempo_factor * 100)} %)"),
                ("A: audio on/off", "on" if self._audio_enabled else "off"),
                # One entry for the two, because a page that paginates is not
                # a page that may be filled without measuring -- the third
                # time in this file, and the suite caught it again.
                ("W: wait mode (holds for the right note)   "
                 "Shift+W: record the take",
                 ("on" if self._wait_mode else "off")
                 + (" · recording" if self.take_line() else "")),
                ("E: skip a long rest — lands a bar before the next note, "
                 "or at the end when nothing is left",
                 self._skip_label(self._skip_offer()).removeprefix("E: ")
                 if self._skip_offer() else "nothing to skip"),
                ("I/O: loop markers   P: loop   Shift+P: drill it",
                 (self._drill.line() if self._drill is not None
                  and not self._drill.finished
                  else self._loop_hud_text() or "no loop set")),
                "  In a drill Ctrl+PgUp/PgDn steps the speed yourself and "
                "the clean passes start again; plain PgUp/PgDn ends it.",
                "L: loop the weakest part",
                ("TAB: choose track (M combines two)", meta.track_name or "—"),
                ("Q: the easier reading — drops notes a lower string is "
                 "already sounding", self._simplify_help()),
                # On ONE line with H, deliberately. Three added lines put a
                # block onto a second page at 1080 and the suite said so --
                # a page that paginates is not a page that may be filled
                # without measuring, which this project has now paid for
                # three times.
                "H: this help      /: search it, by key or by word",
                ], "small"),

                ("What you see", [
                ("Shift+T: the board, the hybrid sheet or the tab page",
                 VIEW_SHORT[self._view]),
                "+/-: note size on the sheet and the page.  On the board",
                "  it is a trade: + pushes the notes further apart and shows",
                "  less of the song, - buys look-ahead by moving them in.",
                "CLICK the sheet to go there. It lands on the note you",
                "  pointed at, and leaves the song playing or paused as",
                "  it was.",
                ("Shift+C: the chords", CHORD_LEVEL_NAMES[self._chord_level]),
                "  grips and blocks, then the blocks alone, then neither",
                ("V: chord scoring", "one string is enough"
                 if self._chord_partial_credit else "every string"),
                ("T: theme", self._config.theme),
                # Every screen answers it, so it is written down on the one
                # screen that lists keys. A feature nobody can find is one
                # the player has not got -- and this one exists because he
                # was reading error messages off a photograph of his
                # monitor.
                ("Ctrl+C: copy everything on this screen to the clipboard",
                 "works on every screen"),
                ("F: fret limit", f"up to fret {self._max_fret}"),
                # Low string first, the order a guitarist names them in and
                # the reverse of the index: active_strings[0] is the high e.
                ("F1-F6: mute a string", "".join(
                    "EADGBe"[5 - i] if self._active_strings[i] else "·"
                    for i in (5, 4, 3, 2, 1, 0))),
                ("J: per-string chord check",
                 "on" if getattr(self._config, "chord_verify", True) else "off"),
                ("R / Shift+R: play the same shapes in another tuning",
                 next((n for n, role, _shift in self.tuning_segments()
                       if role in ("played", "both")), "—")),
                ], "small"),

                ("Sound and scoring", [
                ("B: your own part, as a guide",
                 "—" if self._guide_player is None
                 else "off" if self._guide_muted else "on"),
                ("Shift+B: the rest of the band", "—"
                 if self._midi_player is None
                 else "off" if self._backing_muted else "on"),
                ("Ctrl+U: paste a Songsterr link, so Ctrl+S can fall back",
                 f"song {self._songsterr_id()}" if self._songsterr_id()
                 else "none pasted"),
                ("U: recorded backing on/off     Shift+U: pick the file",
                 "—" if self._mp3_player is None
                 else "off" if self._mp3_muted else "on"),
                ("X/C: noise gate down / up",
                 f"{int(self._noise_gate_db)} dB"
                 + (" (auto)" if self._auto_gate else "")),
                ("G: hit window — how far off the beat still counts",
                 f"±{int(self._config.timing_window_ms)} ms"),
                ("Shift+G: tuner, on the tuning this song is played in",
                 " ".join(tuning_notes(self._timeline.metadata.tuning))),
                ("K: measure your timing offset     Shift+K: back to 0",
                 f"{int(self._config.audio_latency_offset_ms):+d} ms"),
                ",/.: nudge that offset by 10 ms",
                "Shift+A: reset the audio — silences the MIDI synth and",
                "  reopens the output, if the sound goes bad",
                "Y: timing report — which timing problem you actually have",
                "Shift+Y: save the raw measurements as a CSV",
                "D: save a full run log (what every strike did)",
                ("Z: vsync", getattr(self._config.display, "vsync_outcome",
                                     "off")),
                ("Shift+Z: steady frame pacing",
                 "on" if getattr(self._config.display, "steady_pace", False)
                 else "off"),
                ], "small"),

                ("Shift+D: every run of this song", [
                ("Kept beside the tab, so copying the songs folder carries",
                 "them"),
                "Pick two with SPACE or the mouse, ENTER stacks them.",
                "  +/- zoom into the song, UP/DOWN size the bars and",
                "  LEFT/RIGHT move along it — bar numbers appear once there",
                "  is room, and fret numbers once a dot is big enough.",
                "  RIGHT-drag either one to mark a passage.",
                "Two rows nobody played: the best each note has ever been,",
                "  and the mistakes you make in more than half your runs.",
                "N loops the next place that run went wrong, and waits —",
                "  press it again for the one after it.",
                "T is the trend: one column per bar, one row per evening,",
                "  newest on top. Read a column downwards to see whether a",
                "  bar is getting better. Right-drag the bars to loop them.",
                ], "small"),

                ("Shift+N: drilling a passage", [
                ("The ladder, from the stats overlay (Shift+D, then Shift+N",
                 (self._drill.line() if self._drill is not None
                  and not self._drill.finished else "no drill running")),
                "  on the place you want): 70 %, 80 %, 90 %, 100 %, and two",
                "  clean passes before each step up.",
                "A pass with a mistake repeats the step and never drops",
                "  below it; a pass where nothing was heard is not clean.",
                "A CLOSE is not a mistake here — the right note off the beat",
                "  is what the timing percentage answers for.",
                "PgUp/PgDn or P ends it and puts your own speed back.",
                ], "small"),

                ("S: lining the recording up", [
                ("S opens the sync panel at the bottom and closes it again",
                 "open" if self._show_sync else "shut"),
                "Everything below is in it, and none of it is on screen",
                "while it is shut — the entry turns yellow if it needs you.",
                ("N/M: MIDI backing earlier / later    Alt+N/M: by a second",
                 f"{int(self._backing_offset()):+d} ms"),
                "Shift+N / Shift+M: the recording, by 10 ms",
                "Ctrl+N / Ctrl+M: by a second    Ctrl+Shift: by ten seconds",
                "  (reaches 8 minutes, for a tab that is only the solo)",
                ("Alt+S: choose where this song\'s sync comes from",
                 SYNC_SOURCE_WORDS[self._sync_source()]),
                ("Ctrl+S: find the offsets by listening to the recording",
                 self._sync_span_label()),
                ("Shift+S: line it up HERE and correct the map there",
                 self._corrections_label()),
                "  The correction holds until the next one, and the measured",
                "  map carries the rest of the song exactly as it did.",
                "  Ctrl+Shift+S clears the lot.",
                "On the song list, O opens the settings screen — everything",
                "that is set once, with anything away from standard marked.",
                ], "small"),
        ]

    def help_lines(self) -> list[str]:
        """Every line of the help page as plain text, values included.

        One reader for three item shapes, so the test that checks every
        bound key is written down cannot disagree with what is drawn.
        """
        return [help_search.item_text(item)
                for _, items, _ in self.help_blocks() for item in items]

    def _sync_span_label(self) -> str:
        """What the automatic pass has measured, in one phrase."""
        points = len(self._sync_map().points) if self._sync_map() else 0
        if not points:
            return "not measured"
        return f"{points} points"

    def _draw_help_item(self, surface: pygame.Surface, item, font,
                        x: int, y: int, value_x: int) -> None:
        """One help line: a swatch, a label with its value, or prose.

        One implementation, because the pages and the search results draw
        the same items -- and a second copy is how the two would come to
        underline different words.
        """
        t = get_theme()
        if isinstance(item, tuple) and isinstance(item[0], tuple):
            colour, label = item
            pygame.draw.rect(surface, colour, (x, y + 3, 13, 13),
                             border_radius=2)
            surface.blit(font.render(label, True, t.hud_text), (x + 20, y))
        elif isinstance(item, tuple):
            label, value = item
            clickable.blit(surface, font, label, x, y, t.hud_text, self._links)
            surface.blit(font.render(value, True, t.hud_accent),
                         (x + value_x, y))
        else:
            clickable.blit(surface, font, item, x, y, t.hud_text, self._links)

    def _draw_help_search(self, surface: pygame.Surface, w: int, top: int,
                          bottom: int, fonts: dict, section_font) -> None:
        """The search box and what it found, in place of the pages.

        *"Wenn ich eine Taste eingebe, kommen die Befehle dieser Taste. Wenn
        ich ein Wort eingebe, wie drill, kommen die Befehle dazu."*

        One column rather than three: a result list is read top to bottom,
        and three columns of unrelated lines is the page it replaces.
        """
        t = get_theme()
        font, step = fonts["small"], HELP_STEP_PX["small"]
        query = self._help_find or ""
        hits = self.help_hits()

        box = pygame.Rect(30, top, w - 60, 30)
        pygame.draw.rect(surface, t.lane_bg_even, box, border_radius=4)
        pygame.draw.rect(surface, t.hud_accent, box, 1, border_radius=4)
        surface.blit(fonts["body"].render(f"/ {query}|", True, t.hud_accent),
                     (box.left + 8, box.top + 5))
        # What the box has found, beside the box. A count is the difference
        # between "nothing matches that" and "keep typing", and a search
        # that says neither looks broken on an unlucky word.
        said = ("type a key (N, Shift+P, PgDn) or a word (drill, tempo, "
                "stimmung)" if not query else
                f"{len(hits)} of {len(self.help_lines())} lines"
                if hits else "nothing on this page says that")
        surface.blit(font.render(said, True, t.hud_text),
                     (box.left + 8, box.bottom + 4))

        y = box.bottom + 4 + step + 6
        heading, value_x = "", 0
        for index, hit in enumerate(hits):
            if y + step > bottom - step:
                surface.blit(font.render(f"+ {len(hits) - index} more - "
                                         f"keep typing", True, t.hud_text),
                             (30, y))
                return
            if hit.heading != heading:
                heading = hit.heading
                surface.blit(section_font.render(heading, True, t.hud_accent),
                             (30, y))
                y += HELP_HEADING_PX
                # The value column is set per HEADING and over the labels
                # that HAVE a value, exactly as the pages do it. Measured
                # over every hit instead, one long line of prose pushed the
                # settings four hundred pixels off to the right.
                value_x = max(
                    (font.size(help_search.item_label(other.item))[0]
                     for other in hits if other.heading == heading
                     and isinstance(other.item, tuple)
                     and isinstance(other.item[0], str)), default=0) + 16
            self._draw_help_item(surface, hit.item, font, 46, y, value_x)
            y += step

    def _draw_help_overlay(self, surface: pygame.Surface, layout: _Layout) -> None:
        """Explain the track, the note colours, the techniques and the keys.

        Two columns. There is more to say than fits down one side of a 720 px
        window, and a help page whose last section falls off the bottom edge
        is worse than no help page.
        """
        t = get_theme()
        w, h = layout.screen_w, layout.screen_h

        overlay = pygame.Surface((w, h), pygame.SRCALPHA)
        overlay.fill((0, 0, 0, 236))
        surface.blit(overlay, (0, 0))

        title_font = _get_font("arial", 26)
        section_font = _get_font("arial", 18)
        fonts = {"body": _get_font("arial", 15), "small": _get_font("arial", 13)}
        steps = HELP_STEP_PX
        hint_font = fonts["small"]

        top, bottom = HELP_TOP_PX, h - HELP_BOTTOM_PAD_PX
        col_w = (w - 60) // HELP_COLUMNS
        columns = [30 + i * (col_w + 15) for i in range(HELP_COLUMNS)]

        blocks = self.help_blocks()
        pages = help_page_layout(
            [help_block_height(len(items), size) for _, items, size in blocks],
            top, bottom)
        page = max(0, min(self._help_page, len(pages) - 1))

        cx = w // 2
        searching = self._help_find is not None
        heading = ("Help" if searching or len(pages) < 2
                   else f"Help  {page + 1}/{len(pages)}")
        title_surf = title_font.render(heading, True, t.hud_accent)
        surface.blit(title_surf, (cx - title_surf.get_width() // 2, 12))

        if searching:
            self._draw_help_search(surface, w, top, bottom, fonts,
                                   section_font)
            hint = "ESC or ENTER closes the search"
            width = hint_font.size(hint)[0]
            clickable.blit(surface, hint_font, hint, cx - width // 2, h - 20,
                           t.hud_accent, self._links, lead=True)
            return

        for index, col, y in pages[page]:
            title, items, size = blocks[index]
            font, step = fonts[size], steps[size]
            x = columns[col]
            surface.blit(section_font.render(title, True, t.hud_accent), (x, y))
            y += HELP_HEADING_PX
            # Values in a column of their own, at the width of the widest
            # label in THIS block: a value tacked straight onto the end of
            # each line makes a ragged edge nobody can scan down.
            labels = [i[0] for i in items
                      if isinstance(i, tuple) and isinstance(i[0], str)]
            value_x = (max(font.size(text)[0] for text in labels) + 16
                       if labels else 0)
            for item in items:
                self._draw_help_item(surface, item, font, x, y, value_x)
                y += step

        # Not `lead`: this page is prose as well as keys, and its badge
        # letters start lines -- `X` is the dead note, `H` the hammer-on,
        # `P` the pull-off. A lone letter counts here only where the text
        # around it says it is a key.
        hint = ("H to close this help" if page + 1 >= len(pages)
                else f"H for page {page + 2} of {len(pages)}")
        width = hint_font.size(hint)[0]
        clickable.blit(surface, hint_font, hint, cx - width // 2, h - 20,
                       t.hud_accent, self._links, lead=True)

    # -- Difficulty filter --

    def _cycle_fret_limit(self) -> None:
        """Cycle through fret limit options."""
        try:
            idx = FRET_LIMITS.index(self._max_fret)
            self._max_fret = FRET_LIMITS[(idx + 1) % len(FRET_LIMITS)]
        except ValueError:
            self._max_fret = FRET_LIMITS[0]
        self._config.max_fret = self._max_fret
        self._config.save()
        self._reset_matcher_for_filter()

    def _toggle_string(self, string: int) -> None:
        """Toggle a string on/off in the difficulty filter."""
        idx = string - 1
        self._active_strings[idx] = not self._active_strings[idx]
        # Don't allow all strings to be off
        if not any(self._active_strings):
            self._active_strings[idx] = True
            return
        self._config.active_strings = list(self._active_strings)
        self._config.save()
        self._reset_matcher_for_filter()

    def _reset_matcher_for_filter(self) -> None:
        """Reset matcher when filter changes mid-song."""
        if self._matcher:
            self._matcher.reset()
            self._matcher.note_filter = self._note_passes_filter
        self._feedback.reset()

    def _filter_hud_text(self) -> str | None:
        """Return difficulty filter text for HUD, or None if default."""
        parts = []
        if self._max_fret < 24:
            parts.append(f"Fret: 0-{self._max_fret}")
        if not all(self._active_strings):
            strs = " ".join(
                str(i + 1) if on else "_"
                for i, on in enumerate(self._active_strings)
            )
            parts.append(f"Strings: {strs}")
        return "  |  ".join(parts) if parts else None

    # -- Theme --

    def _cycle_theme(self) -> None:
        """Toggle between dark and light theme."""
        name = cycle_theme()
        self._config.theme = name
        self._config.save()

    # -- Chord mode --

    def _toggle_chord_mode(self) -> None:
        """Toggle chord partial credit on/off."""
        self._chord_partial_credit = not self._chord_partial_credit
        self._config.chord_partial_credit = self._chord_partial_credit
        self._config.save()
        if self._matcher:
            self._matcher.chord_partial_credit = self._chord_partial_credit

    # -- Wait mode --

    def _toggle_take(self) -> None:
        """Shift+W: record what the detector hears, or finish the take.

        *"Koennen wir ein das Recording in die App einbauen, damit es auf
        beiden NBs geht?"* -- `tools/record_reference.py --play-along` needs a
        checkout, and the laptop that most needs to produce a take has only
        the EXE on it. See `audio/take.py` for why an in-app take is also the
        BETTER one: it shares the ring buffer's sample counter with every
        strike, so nothing has to be aligned afterwards.

        On a key, never automatically. 88 kB a second on every song is a few
        gigabytes over a week, and a take is wanted exactly when it is asked
        for.
        """
        from pickhero.audio.take import TakeRecorder, new_take_dir, takes_dir
        from pickhero.config import CONFIG_DIR

        capture = self._audio_capture
        if getattr(capture, "take", None) is not None:
            self._finish_take()
            return
        if capture is None or not capture.is_running():
            # Nothing is listening, so there is nothing to record. Said
            # rather than silently doing nothing: a key that answers is a key
            # somebody can act on.
            self._say("Take: no input is running — press A or start the song")
            return
        song = self._song_key or self._timeline.metadata.title or "take"
        try:
            recorder = TakeRecorder(
                new_take_dir(takes_dir(CONFIG_DIR), song),
                getattr(capture, "_sample_rate", 44100),
                song=song,
                tempo_percent=int(round(self._tempo_factor * 100)),
                device=(capture.describe_device()
                        if hasattr(capture, "describe_device") else ""),
                transpose=self._transpose,
                tuning=tuning_name(self._timeline.metadata.tuning) or "",
                start_sample=int(capture.elapsed_ms()
                                 * getattr(capture, "_sample_rate", 44100)
                                 / 1000.0),
                song_ms=self._playback_ms,
                # The mapping as the MATCHER has it, not as the two clocks
                # imply it: the matcher's offset already carries the player's
                # own `K` calibration, and a take placed without that is out
                # by exactly that much. It moves during a take, which is why
                # `note_offset` marks it every frame from here on.
                offset_ms=(self._matcher.audio_offset_ms
                           if self._matcher is not None else None))
        except Exception as exc:               # a full disk, a bad path
            # Named on screen. A recording that silently does not happen is
            # indistinguishable from a key that does nothing, which is the
            # fault this project has shipped five times.
            self._say(f"Take could not be started: {exc}")
            return
        capture.start_take(recorder)
        self._say("Recording this take — Shift+W again to finish")

    def _mark_take_offset(self) -> None:
        """Tell a running take where the audio-to-song mapping stands now."""
        capture = self._audio_capture
        take = getattr(capture, "take", None)
        if take is None or self._matcher is None:
            return
        rate = getattr(capture, "_sample_rate", 44100) or 44100
        take.note_offset(int(capture.elapsed_ms() * rate / 1000.0),
                         self._matcher.audio_offset_ms)

    def _finish_take(self) -> None:
        """Close the running take and say where it landed."""
        capture = self._audio_capture
        running = getattr(capture, "take", None)
        if running is None:
            return
        where = running.dir
        try:
            take = capture.stop_take()
        except Exception as exc:
            self._say(f"Take could not be finished: {exc}")
            return
        if not take:
            return
        lost = take.get("dropped_blocks", 0)
        hole = f" — {lost} block(s) LOST, do not score this one" if lost else ""
        self._say(f"Take written: {take['seconds']:.0f} s to {where}{hole}")

    def take_line(self) -> str:
        """What the HUD says while a take is running, or nothing.

        A recording nobody can see running is a recording nobody stops, and
        88 kB a second adds up. It names the key that ends it, for the same
        reason every other line here does.
        """
        # getattr, not an attribute: the HUD is asked for this line by every
        # frame of every test that stands a stub in for the capture, and a
        # status line that can raise takes the frame down with it.
        take = getattr(self._audio_capture, "take", None)
        if take is None:
            return ""
        return f"Recording take: {take.seconds:.0f} s (Shift+W stops)"

    def _toggle_wait_mode(self) -> None:
        """Toggle wait mode on/off."""
        self._wait_mode = not self._wait_mode
        self._config.wait_mode = self._wait_mode
        self._config.save()
        if not self._wait_mode:
            self._wait_mode_frozen = False

    # -- Latency sync --

    def _sync_offset_song_ms(self) -> float:
        """The latency compensation, in SONG milliseconds.

        `audio_latency_offset_ms` is a delay of the real world -- the sound
        card's buffer plus aubio's analysis window, both a fixed number of
        SAMPLES and both entirely indifferent to the practice speed. A strike
        is stamped in recorded time and then scaled into song time, so the
        compensation has to be scaled with it.

        It was not, and slow practice paid for it. Measured on a 70 % run with
        a -220 ms offset: every strike landed 114 ms before its note, 66 of
        which is this -- a third of the 200 ms hit window, spent before the
        player has played anything. At 50 % it would be 110 ms, over half.
        Slowing a song down is what you do when a passage is too hard, and it
        was quietly making the scoring harder.
        """
        return self._config.audio_latency_offset_ms * self._tempo_factor

    def _strike_delay_ms(self) -> float:
        """How long a strike takes to reach the matcher after the sound.

        **Derived from the things that make it, not fitted.** The base was
        the literal 150 with a comment saying it "covers the onset collector
        delay" -- and nothing anywhere printed either number, so whether it
        did was not a question the app could answer. Measured on a real run
        it was out: the delay is the collector's own wait plus a block plus a
        frame, which at 44.1 kHz and a 512 hop is

            (12 + 1) x 512 / 44100 = 151 ms, + one frame = ~168 ms

        against an assumed 150. Close, and close by luck rather than by
        arithmetic -- at a 48 kHz device or a different hop it moves, and at
        `COLLECT_FRAMES` it moves with a constant nobody would think to look
        at from here.

        One frame, because the strike is queued by the capture thread and
        drained by the next `update()`. The display's budget rather than the
        measured interval: a window that moved with the frame rate would make
        two runs of the same song incomparable, which is the one thing a
        diagnostic must not do.
        """
        # Imported here, not at the top: pulling audio/ in reaches
        # sounddevice and aubio, and this module is the one that must come up
        # on a machine where neither is installed.
        from pickhero.audio.input import OnsetPitchCollector
        capture = self._audio_capture
        rate = float(getattr(capture, "_sample_rate", 0)
                     or self._config.audio.sample_rate)
        hop = float(self._config.audio.hop_size)
        collector = (OnsetPitchCollector.COLLECT_FRAMES + 1) * hop / rate
        return collector * 1000.0 + FRAME_BUDGET_MS

    def _late_window_ms(self) -> float:
        """How long a written note is kept alive waiting for its strike.

        Two terms, and they are different KINDS of thing:

        - **the pipeline** (`_strike_delay_ms`), which is how late the
          evidence physically arrives. Capped at `MAX_PIPELINE_GRACE_MS`,
          because measured on the player's own take the strike's reach stays
          at exactly `timing_window` up to a 300 ms late window and grows
          past it -- at 325 a strike credited a note 183 ms away, at 500 one
          322 ms away. Under the cap this is pure PATIENCE: it decides
          whether the note was still PENDING, never how far a strike may
          look.
        - **a compensated input latency**, which moves `adjusted_ms` earlier
          by exactly that much and therefore has to keep the note alive by
          exactly that much. Not capped: it is arithmetic, and refusing to
          pay it back would make every strike late on a machine that needs
          a big offset -- which is the fault, not the guard against it.

        Floored at the 150 ms that shipped, so no device can end up with less
        grace than the value this was measured safe at.
        """
        pipeline = min(MAX_PIPELINE_GRACE_MS,
                       max(150.0, self._strike_delay_ms()))
        return pipeline + max(0.0, -self._sync_offset_song_ms())

    def _make_chord_verifier(self):
        """Per-string chord verifier, or None when the setting is off."""
        if not getattr(self._config, "chord_verify", True):
            return None
        from pickhero.audio.chord_verify import ChordVerifier
        return ChordVerifier()

    def _toggle_chord_verify(self) -> None:
        """Turn per-string chord verification on or off (key: J)."""
        self._config.chord_verify = not getattr(self._config, "chord_verify", True)
        self._config.save()
        if self._matcher is not None:
            self._matcher.chord_verifier = self._make_chord_verifier()

    def _adjust_latency_offset(self, delta_ms: float) -> None:
        """Shift the audio latency compensation and persist it.

        Negative values register strikes earlier (use when you feel forced
        to play ahead of the music to score hits).
        """
        target = self._config.audio_latency_offset_ms + delta_ms
        clamped = max(-MAX_LATENCY_OFFSET_MS, min(MAX_LATENCY_OFFSET_MS, target))
        delta_ms = clamped - self._config.audio_latency_offset_ms
        self._config.audio_latency_offset_ms = clamped
        self._config.save()
        if self._matcher is not None:
            # The stored value is real time; the matcher works in song time.
            self._matcher.audio_offset_ms += delta_ms * self._tempo_factor
            self._matcher.late_window_ms = self._late_window_ms()
            # Old measurements no longer reflect the new offset
            self._matcher.reset_timing_samples()

    def _sync_advice(self) -> str:
        """What the HUD says about K, decided the way K itself decides.

        Both read the same report and act on the same verdict, so the line can
        never offer a key that then does nothing -- which is what it did while
        the HUD kept its own spread thresholds and K had moved on to the
        report's. A player who presses an advertised key and sees no change
        learns to distrust the whole panel, not just that line.
        """
        if self._matcher is None:
            return ""
        report = self._matcher.timing_report(AUTO_SYNC_MIN_SAMPLES)
        if report is None:
            return "— play on, still measuring"
        if report["verdict"] == "scatter":
            return "— too scattered to sync"
        if report["verdict"] == "per_string":
            return "— strings differ, no one offset fixes it"
        if report["verdict"] == "fine":
            return "— synced" if self._sync_applied else "— nothing to sync"
        # latency or mixed: K can take the constant part off.
        if not self._sync_applied:
            return "— K to auto-sync"
        # One press removes the median it could see at the time. Whatever is
        # left shows up in the samples taken since, and saying so is the
        # difference between a tool that converges and one the player abandons
        # halfway, thinking it did all it could.
        return f"— {int(abs(report['median_ms'])):d} ms still left, K again"

    def _auto_sync_timing(self) -> None:
        """Cancel out the measured input latency (K key).

        Applies exactly what the timing report calls latency, and refuses
        everything else. The report already decides whether a median is an
        effect or a coincidence, and whether one offset could fix it at all,
        so deciding it a second time here by a looser rule can only produce
        the two answers disagreeing -- which is what happened: a measurement
        the report called scattered (a spread of +-75 ms, taken over notes
        carrying bends and slides) still passed this check because it had
        enough samples, and set an offset out of noise that then sat in the
        config for days, silently swallowing a third of the real latency.

        Whatever remains after a press is measurable in the samples that
        follow, because _adjust_latency_offset clears the old ones -- so K
        pressed again converges rather than double-counting.
        """
        if self._matcher is None:
            return
        report = self._matcher.timing_report(AUTO_SYNC_MIN_SAMPLES)
        if report is None:
            return
        # "mixed" is latency with loose playing on top: the offset still
        # removes the constant part, which is exactly what K is for. The rest
        # -- scatter, a per-string split, or a median inside its own noise --
        # is not something one offset can fix, and applying one anyway is a
        # guess dressed up as a measurement.
        if report["verdict"] not in ("latency", "mixed"):
            return
        # The report's median is song milliseconds; the offset is stored in
        # real ones, so that a speed change does not invalidate it.
        self._adjust_latency_offset(-report["median_ms"] / self._tempo_factor)
        self._sync_applied = True

    def _reset_latency_offset(self) -> None:
        """Put latency compensation back to zero (Shift+K).

        The way out when the offset no longer resembles anything real and
        every fresh measurement is taken against the wrong note.
        """
        self._adjust_latency_offset(-self._config.audio_latency_offset_ms)
        self._sync_applied = False

    # -- Loop weakest section --

    def _loop_weakest_section(self) -> None:
        """Set loop to weakest section from completion screen."""
        weak = getattr(self, "_weakest_sections", [])
        if not weak or not self._song_completed:
            return
        section = weak[0]
        start_measure, end_measure = section[0], section[1]
        # Get measure time ranges from timeline
        measures = self._timeline.measures
        if not measures or start_measure >= len(measures):
            return
        start_ms = measures[start_measure].start_ms
        end_idx = min(end_measure + 1, len(measures) - 1)
        end_ms = measures[end_idx].end_ms if end_idx < len(measures) else self._timeline.duration_ms
        self._loop_start_ms = start_ms
        self._loop_end_ms = end_ms
        self._loop_enabled = True
        self._song_completed = False
        self._is_new_best = False
        self._weakest_sections = []
        self.seek(start_ms)

    # -- Loop control --

    def _set_loop_start(self, ms: float) -> None:
        """Set loop start marker. Auto-swap if after end, auto-enable when both set."""
        self._loop_start_ms = ms
        if self._loop_end_ms is not None and self._loop_start_ms > self._loop_end_ms:
            self._loop_start_ms, self._loop_end_ms = self._loop_end_ms, self._loop_start_ms
        self._enforce_min_loop()
        if self._loop_start_ms is not None and self._loop_end_ms is not None:
            self._loop_enabled = True

    def _set_loop_end(self, ms: float) -> None:
        """Set loop end marker. Auto-swap if before start, auto-enable when both set."""
        self._loop_end_ms = ms
        if self._loop_start_ms is not None and self._loop_end_ms < self._loop_start_ms:
            self._loop_start_ms, self._loop_end_ms = self._loop_end_ms, self._loop_start_ms
        self._enforce_min_loop()
        if self._loop_start_ms is not None and self._loop_end_ms is not None:
            self._loop_enabled = True

    def _enforce_min_loop(self) -> None:
        """Ensure loop region is at least one beat long."""
        if self._loop_start_ms is not None and self._loop_end_ms is not None:
            if self._loop_end_ms - self._loop_start_ms < self._ms_per_beat:
                self._loop_end_ms = self._loop_start_ms + self._ms_per_beat

    def _toggle_loop(self) -> None:
        """Toggle loop off (keep markers), then clear markers on second press."""
        if self._drill is not None and not self._drill.finished:
            # The drill IS the loop. Switching the loop off is the way out of
            # it that needs no key of its own.
            self._end_drill("Drill off")
        if self._loop_enabled:
            self._loop_enabled = False
        elif self._loop_start_ms is not None or self._loop_end_ms is not None:
            self._loop_start_ms = None
            self._loop_end_ms = None
            self._loop_enabled = False
        # If everything is already None/False, do nothing

    def _loop_hud_text(self) -> str | None:
        """Return loop status text for HUD, or None if no markers."""
        if self._loop_start_ms is not None and self._loop_end_ms is not None:
            s = format_time(self._loop_start_ms)
            e = format_time(self._loop_end_ms)
            if self._loop_enabled:
                return f"LOOP {s} - {e}"
            return f"loop {s} - {e} (off)"
        if self._loop_start_ms is not None:
            return f"loop start: {format_time(self._loop_start_ms)}"
        if self._loop_end_ms is not None:
            return f"loop end: {format_time(self._loop_end_ms)}"
        return None

    def _draw_loop_region(self, surface: pygame.Surface, layout: _Layout) -> None:
        """Draw loop markers and shaded region between them."""
        if self._loop_start_ms is None and self._loop_end_ms is None:
            return

        t = get_theme()
        lane_top = int(layout.lane_top)
        lane_bottom = int(layout.lane_top + 6 * layout.lane_height)
        lane_h = lane_bottom - lane_top

        marker_color = t.loop_marker if self._loop_enabled else t.loop_marker_disabled
        region_color = t.loop_region if self._loop_enabled else t.loop_region_disabled

        # Draw shaded region between both markers
        if self._loop_start_ms is not None and self._loop_end_ms is not None:
            x_start = int(self.note_x(self._loop_start_ms, self._playback_ms,
                                      layout.hit_zone_x, layout.pixels_per_ms))
            x_end = int(self.note_x(self._loop_end_ms, self._playback_ms,
                                    layout.hit_zone_x, layout.pixels_per_ms))
            # Clamp to screen
            x_start = max(0, min(x_start, layout.screen_w))
            x_end = max(0, min(x_end, layout.screen_w))
            if x_end > x_start:
                overlay = pygame.Surface((x_end - x_start, lane_h), pygame.SRCALPHA)
                overlay.fill(region_color)
                surface.blit(overlay, (x_start, lane_top))

        # Draw start marker
        if self._loop_start_ms is not None:
            x = int(self.note_x(self._loop_start_ms, self._playback_ms,
                                layout.hit_zone_x, layout.pixels_per_ms))
            if 0 <= x <= layout.screen_w:
                pygame.draw.line(surface, marker_color, (x, lane_top), (x, lane_bottom), 2)
                # Right-pointing triangle at top
                pygame.draw.polygon(surface, marker_color, [
                    (x, lane_top), (x + 10, lane_top + 7), (x, lane_top + 14),
                ])

        # Draw end marker
        if self._loop_end_ms is not None:
            x = int(self.note_x(self._loop_end_ms, self._playback_ms,
                                layout.hit_zone_x, layout.pixels_per_ms))
            if 0 <= x <= layout.screen_w:
                pygame.draw.line(surface, marker_color, (x, lane_top), (x, lane_bottom), 2)
                # Left-pointing triangle at top
                pygame.draw.polygon(surface, marker_color, [
                    (x, lane_top), (x - 10, lane_top + 7), (x, lane_top + 14),
                ])

    # -- Audio control --

    def _toggle_audio(self) -> None:
        """Toggle audio capture on/off."""
        self._audio_enabled = not self._audio_enabled
        if self._audio_enabled:
            if self._playing:
                self._start_audio()
            else:
                # Start capture for signal monitoring even while paused
                self._start_capture_only()
        else:
            self._stop_audio()

    def _resume_audio(self) -> None:
        """Carry on capturing after a pause, without reopening anything.

        A pause used to stop the stream and a resume used to open a new one,
        which on Windows is a real device open and cost seconds every time the
        space bar was pressed -- exactly the fault "Seeking Must Not Reopen
        The Input Device" fixed for the arrow keys and never for the pause.

        It also threw the matcher away, so a run log lost every strike before
        the pause. Re-anchoring keeps both: the clock agrees with the song
        again and the strikes stamped while the picture stood still are
        dropped, because they belong to no moment in the song.
        """
        self._auto_gate_from_room()
        if self._audio_capture is None or self._matcher is None:
            self._start_audio()
            return
        if not getattr(self._audio_capture, "is_running", lambda: False)():
            self._start_audio()
            return
        self._reanchor_audio_clock()

    def _start_audio(self) -> None:
        """Start audio capture and create matcher."""
        try:
            from pickhero.audio.input import AudioCapture
            if self._audio_capture is None:
                self._audio_capture = AudioCapture(self._config)
            # start() builds a NEW stream and a new ring every time. Called on
            # a capture already running -- which is what happens when the
            # signal meter was switched on before the count-in -- the old
            # stream is never closed and goes on writing into the same ring,
            # so the sample counter advances at twice real time and every
            # strike after that is stamped further into the future.
            if getattr(self._audio_capture, "is_running", lambda: False)():
                # The stream has been open since the count-in began, which is
                # the whole point: the room can only be measured while the
                # song is not running, and before this it was opened here --
                # after the count-in -- so there was never anything to
                # measure and the automatic gate had nothing to go on.
                # Reusing it also saves a device open, which on Windows is
                # the freeze this project has now paid for three times.
                self._audio_capture.get_notes()
                self._audio_capture.get_strike_windows()
                self._audio_anchor_ms = self._audio_capture.elapsed_ms()
            else:
                self._audio_capture.stop()
                self._audio_capture.start()
                # A fresh stream restarts the sample counter, so the two
                # clocks agree here by construction.
                self._audio_anchor_ms = 0.0
            # The count-in has just been listened to; that is the room.
            self._auto_gate_from_room()
            self._audio_anchor_song_ms = self._playback_ms
            self._matcher = NoteMatcher(
                self._timeline,
                timing_window_ms=self._config.timing_window_ms,
                audio_offset_ms=(self._audio_anchor_song_ms
                                 - self._audio_anchor_ms * self._tempo_factor
                                 + self._sync_offset_song_ms()),
                chord_threshold_ms=self._config.chord_threshold_ms,
                note_filter=self._note_passes_filter if self._is_filter_active() else None,
                chord_partial_credit=self._chord_partial_credit,
                late_window_ms=self._late_window_ms(),
                chord_verifier=self._make_chord_verifier(),
                bend_check=getattr(self._config, "bend_check", True),
            )
            # Building a matcher walks the whole song (the bend plans and the
            # pitch ranges), and the counter above was read before that. Same
            # fault as the seek and the resume, third instance -- so it goes
            # through the same door: the next frame takes the anchor for real,
            # with both clocks current. Here it is a starting value, not the
            # answer.
            self._reanchor_due = True
            self._feedback.reset()
        except Exception as e:
            print(f"Audio start failed: {e}")
            self._audio_enabled = False

    def _start_capture_only(self) -> None:
        """Open the input without a matcher, to listen to the room.

        This is what makes the automatic gate possible: the room is what the
        microphone hears while the song is NOT running, and until the stream
        is open there is nothing to hear. Also what the signal meter needs.
        """
        try:
            from pickhero.audio.input import AudioCapture
            if self._audio_capture is None:
                self._audio_capture = AudioCapture(self._config)
            if getattr(self._audio_capture, "is_running", lambda: False)():
                return
            # start() builds a new stream and a new ring every time; called on
            # one already running, the old stream keeps writing into the same
            # ring and the sample counter advances at twice real time.
            self._audio_capture.stop()
            self._audio_capture.start()
        except Exception as e:
            print(f"Audio capture start failed: {e}")
            self._audio_enabled = False

    def _stop_audio(self) -> None:
        """Stop audio capture."""
        if self._audio_capture is not None:
            self._audio_capture.stop()

    def release_input(self) -> str:
        """Give the input device up, and say what this song is tuned to.

        The tuner opens an `AudioCapture` of its own, and `start()` builds a
        NEW stream and a new ring every time -- on a capture already running
        the old stream is never closed and goes on writing into the same
        ring, so the sample counter advances at twice real time and every
        strike after that is stamped into the future. That is not a taste
        decision about whether the song should keep running: two streams on
        one device is a fault this project has already paid for once, so the
        song PAUSES and the stream is closed.

        Nothing has to be undone on the way back. The next space bar reaches
        `_resume_audio`, which opens a fresh stream when there is none --
        the ordinary resume path, unchanged.

        The letters are the tuning being PLAYED, not the one the tab was
        written in: a Drop C song transposed up two is played on a guitar in
        Drop D, and that is the guitar in the player's hands.
        """
        if self._playing:
            self.toggle_play()
        self._stop_audio()
        return " ".join(tuning_notes(self._timeline.metadata.tuning))

    def current_run(self) -> runs.Run:
        """This sitting as the matcher judged it: one character per note.

        Read at the END of the run rather than kept as it goes, because the
        matcher is the one record and a second copy maintained alongside it
        would be a second answer to "how did that note go". `timeline.notes`
        copies the list, so this is asked once and never in a frame.
        """
        shown = {id(n) for n in self._timeline.notes}
        marks = []
        for note in self._written_timeline.notes:
            kind = None
            checked = False
            # A note the easier reading left out was never in front of the
            # player, so it gets the character for "never judged" -- which is
            # exactly what it was. That is what makes a run of the easier
            # reading comparable with a run of the whole song instead of
            # voiding the song's entire history: `fits` compares the note
            # count, and Q used to change it.
            if self._matcher is not None and id(note) in shown:
                kind = _RUN_VERDICT.get(self._matcher.get_note_state(note))
                checked = kind is not None and not self._matcher.unreliable(note)
            marks.append((kind, checked))
        return runs.make(runs.encode(marks), self._session_seconds,
                         int(round(self._tempo_factor * 100)),
                         self.run_track_id(),
                         started=self._run_started)

    def unbanked_run(self) -> "runs.Run | None":
        """This run, unless the history already holds exactly it.

        Two readers, one question. `_write_run` has always refused to store a
        run identical to the last one it stored; the stats list asked its own
        question and so showed the run TWICE the moment it was banked at the
        last bar -- two rows, the same bar, the same percentages, one of them
        labelled "not saved yet". Reported from a screenshot where the two
        were indistinguishable, because they were the same run.
        """
        run = self.current_run()
        if run.notes == self._run_stored or not runs.worth_keeping(run):
            return None
        return run

    def _write_run(self) -> None:
        """Bank the run as it stands, if it says anything new.

        Called at the two ends a run really has: reaching the last bar, and
        leaving the song. **The completed pass is the one worth keeping and
        the easiest to destroy** -- finishing a song and then going back to
        drill a passage is the ordinary thing to do, and `forget_from` spends
        every verdict from the seek onward, so what was left at the door was
        the drilling rather than the pass. Measured on the player's own
        files: a run that scored 84 % over 490 notes was stored as 128 notes
        of the bars he went back to, and `progress.json` held a score the
        history had no run for.

        A song opened and left without a note being judged writes nothing
        (`worth_keeping`), and neither does a second call saying exactly what
        the first one did -- leaving straight after the last bar is one run,
        not two.
        """
        if not self._song_path:
            return
        run = self.unbanked_run()
        if run is None:
            return
        try:
            runs.append(self._song_path, run)
        except Exception:
            # A history that cannot be written is a slower day, not a broken
            # song -- the sidecar's rule, one file along.
            pass
        self._run_stored = run.notes
        # Whatever is played from here is the NEXT run, and it starts now.
        self._run_started = runs.now_iso()

    def close_session(self) -> bool:
        """Write this sitting to the practice diary. Once, whenever it ends.

        Called when the player leaves the song and when the app shuts down --
        both, because either can be the end of a session and neither happens
        reliably. Idempotent for the same reason: leaving after finishing a
        song reaches this twice.
        """
        if self._session_written or not self._song_key:
            return False
        self._session_written = True
        self._write_run()
        # The score of the COMPLETED pass, which outlives the completion
        # screen: `_song_completed` is cleared by a seek off the end and by
        # looping the weakest section, so asking it here wrote `null` for
        # evenings that had finished the song minutes earlier.
        stats = self._finished_stats
        if stats is None and self._matcher is not None and self._song_completed:
            stats = self._matcher.get_statistics()
        session = practice_log.Session(
            started=self._session_started,
            song=self._song_key,
            seconds=round(self._session_seconds, 1),
            strikes=self._session_strikes,
            tempo_percent=int(round(self._tempo_factor * 100)),
            notes_hit=stats["hits"] if stats else None,
            notes_written=stats["total"] if stats else None,
            accuracy=(round(stats["accuracy_percent"], 1)
                      if stats and stats.get("total") else None),
        )
        try:
            return practice_log.append(session)
        except OSError:
            # A diary that cannot be written must not take the app down with
            # it; the playing is what matters and it has already happened.
            return False

    def stop_audio(self) -> None:
        """Public method to stop audio (called on state transitions)."""
        # The drill moves the practice speed through `set_tempo_factor`,
        # which STORES it per song -- so a song left in the middle of a
        # ladder would open at 70 % next time with nothing to say why.
        self._end_drill()
        # Leaving the song is the end of the run, and until now it wrote
        # nothing: only reaching the last bar did. A four-minute song is
        # almost never played to its end while something is being diagnosed,
        # so the one run worth reading was the one that produced no file. It
        # says how far it got -- that is what notes_reached is for.
        if (self._matcher is not None and not self._song_completed
                and not self._run_log_written):
            self._export_run_log()
        # Before the stream goes: a take is finished where the run is, so
        # leaving the song never leaves a half-written WAV with no manifest
        # beside it.
        self._finish_take()
        self.close_session()
        self._stop_audio()
        self._audio_enabled = False
        for player in self._midi_all():
            player.close()
        self._midi_player = None
        self._guide_player = None
        if self._mp3_player is not None:
            self._mp3_player.close()
            self._mp3_player = None

    # -- MIDI backing track --

    # -- Recorded backing track (MP3) --

    def _load_mp3_for_song(self) -> None:
        """Open the recording this song was given, if it still exists."""
        self._mp3_player = None
        path = self._mp3_path()
        if not path:
            return
        player = Mp3Player(path)
        if player.open():
            self._mp3_player = player
            # The file as it was made: build tempo 1.0. Without this the
            # source never counts as fitting, and the app rebuilds a copy of
            # a song that needed none.
            self._mp3_loaded_build = 1.0
            self._mp3_note = ""
        else:
            # Named rather than swallowed: a file that has been moved or
            # renamed otherwise looks exactly like a feature that does not
            # work, and the player would go looking in the wrong place.
            self._mp3_note = player.error or "Could not open the backing track"

    def _mp3_path(self) -> str:
        getter = getattr(self._config, "mp3_path_for", None)
        return getter(self._song_key) if getter else ""

    def _mp3_offset(self) -> float:
        getter = getattr(self._config, "mp3_offset_for", None)
        return getter(self._song_key) if getter else 0.0

    def _mp3_leads(self) -> bool:
        """Whether the recording is the clock and the picture follows it.

        It is, whenever it is really sounding. A recording has its own clock
        in the sound card and cannot be bent without a seek; the picture can
        be pulled by a fraction of a millisecond a frame and nobody sees it.
        So the correction goes on the cheap side -- which is also the only
        way a warped tab can be followed at all, since the alternative is
        seeking the audio every few seconds for the whole song.
        """
        player = self._mp3_player
        return bool(
            player is not None and player.ready and player.playing
            and not player.suspended and not self._mp3_muted
            and self._mp3_pending_seek_ms is None
            and self._playing and self._playback_ms >= 0)

    def _restart_mp3_stall_window(self, heard_ms: float | None) -> None:
        """Begin measuring the recording's own clock again from here."""
        self._mp3_stall_heard_ms = heard_ms
        self._mp3_stall_real_s = 0.0

    def _mp3_advancing(self, heard_ms: float, real_elapsed_s: float) -> bool:
        """Whether the recording's own position is really moving.

        The one thing `_mp3_leads` never asked, and the whole argument for
        letting the recording lead rests on it -- see MP3_STALL_WINDOW_MS.

        Innocent until a whole window convicts, and it can acquit again on
        the next one: this must not turn a recording that hiccupped once into
        one the picture ignores for the rest of the song.
        """
        self._mp3_stall_real_s += max(0.0, real_elapsed_s)
        if self._mp3_stall_heard_ms is None:
            self._restart_mp3_stall_window(heard_ms)
            return not self._mp3_not_advancing
        advance = heard_ms - self._mp3_stall_heard_ms
        wanted = self._mp3_stall_real_s * 1000.0 * self._tempo_factor
        if advance < -1.0 or advance > wanted + MP3_STALL_SLACK_MS:
            # Something moved the recording. Not a reading of its clock.
            self._restart_mp3_stall_window(heard_ms)
            return not self._mp3_not_advancing
        if self._mp3_stall_real_s * 1000.0 < MP3_STALL_WINDOW_MS:
            return not self._mp3_not_advancing
        self._mp3_not_advancing = advance < wanted * MP3_STALL_FRACTION
        self._restart_mp3_stall_window(heard_ms)
        return not self._mp3_not_advancing

    def _follow_recording(self, real_elapsed_s: float) -> None:
        """Pull the song clock towards where the recording actually is."""
        if not self._mp3_leads():
            # Nothing is sounding, so there is nothing to measure and the
            # next reading starts a window of its own. Without this, a pause
            # or a seek would be charged to the recording as a stall.
            self._restart_mp3_stall_window(None)
            return
        # What the MIXER says, not what this object remembers. `position_ms`
        # falls back to where the current play() started when the mixer has
        # nothing to report -- and the instant the recording runs out that is
        # exactly the state: `get_pos()` is already -1 while `playing` is
        # still True, because it is cleared in `_update_mp3`, which this
        # method runs BEFORE. One frame of believing both snapped the song
        # back to where the recording began. See `Mp3Player.heard_ms`.
        heard = self._mp3_player.heard_ms()
        if heard is None:
            self._restart_mp3_stall_window(None)
            return
        if not self._mp3_advancing(heard, real_elapsed_s):
            # A position that stands still is not a clock, so it may not drag
            # the picture. The song keeps its own time -- which is what it did
            # before any of this existed -- and `_update_mp3` still seeks the
            # recording where it can, so nothing is left unattended.
            return
        wanted = self._sync_map().song_at(heard)
        error = wanted - self._playback_ms
        if abs(error) < 1.0:
            return
        if abs(error) > SYNC_SNAP_MS:
            # Not drift: something moved. Creeping there would scroll half a
            # minute of music the player never asked for.
            #
            # Counted, because a snap is the picture JUMPING and the player
            # sees it. In normal playback it should never happen: past a
            # second and a half the map and the recording are describing
            # different moments, which is a map that was measured wrong.
            # On the song that found this, three snaps of up to 4.8 s.
            self._mp3_snaps += 1
            step = error
        else:
            room = real_elapsed_s * 1000.0 * SYNC_PULL_FRACTION
            step = max(-room, min(room, error))
        self._worst_sync_pull_ms = max(self._worst_sync_pull_ms, abs(error))
        self._mp3_led = True
        self._playback_ms = max(0.0, self._playback_ms + step)
        # The audio clock is anchored to song time, so moving song time moves
        # the anchor with it. Re-anchoring properly would throw away every
        # strike still queued, which is not something a frame may do.
        self._audio_anchor_song_ms += step
        if self._matcher is not None:
            self._matcher.audio_offset_ms += step

    def _sync_map(self) -> SyncMap:
        """Where this tab and this recording agree, and the lines between.

        Built fresh from the stored points every time it is asked for: they
        change while the player is placing them, and a map cached behind that
        is the kind of thing that answers yesterday's question.
        """
        made = getattr(self._config, "mp3_map_is_made", None)
        return SyncMap(self._mp3_anchors(), self._mp3_offset(),
                       self._mp3_corrections(),
                       made=bool(made and made(self._song_key)))

    def _mp3_ms(self, playback_ms: float) -> float:
        """Song position as the recording should hear it.

        A positive offset makes the recording sound LATER, so it is
        subtracted -- the same convention as the MIDI backing. With sync
        points set, the offset is what the map says HERE rather than one
        number for the whole song.
        """
        return self._sync_map().recording_at(playback_ms)

    def _song_still(self) -> bool:
        """Is the song NOT advancing -- paused, or holding its breath.

        Two states, one answer, because the recording cannot tell them apart
        and must not: a breath is the picture standing still on purpose, at a
        loop turn and after a pause, and `self._playing` is True throughout
        it. Asked as `_playing` alone, `_update_mp3` unsuspended the recording
        on the very next frame and it played the whole hold out against a
        picture that was not moving -- a second after a pause, a second and a
        half at every loop turn, and then twenty seconds of the pull creeping
        it back, because 1 s is under `SYNC_SNAP_MS` and never snaps.
        """
        return not self._playing or self._breath_s > 0.0

    def _mp3_plays(self) -> bool:
        """Whether the recording may sound at all right now.

        **Including whether the song is running at all.** Every caller here
        reaches `Mp3Player.seek`, and seeking STARTS playback -- so without
        this, nudging the offset on a paused song set the recording playing
        against a picture standing still, which is exactly the state the
        offset is meant to be judged in. Pausing has to mean silence for both
        backings or neither -- and so does a breath, which is the same state
        with `_playing` still True. See `_song_still`.

        And whether the file loaded is the one this practice speed needs. Below
        full speed that is a stretched copy, which takes seconds to build --
        until it is there the recording stays silent rather than playing on at
        the wrong speed, which would put it a bar out within seconds.
        """
        return (self._mp3_player is not None
                and self._mp3_player.ready
                and not self._mp3_muted
                and not self._song_still()
                and self._mp3_source_fits())

    def _seek_mp3(self, target_ms: float) -> None:
        """Move the recording, collapsing a burst of seeks into one.

        Seeking really means `play(start=)`, which decodes the file up to that
        point. One is fine; twenty-five a second -- which is what a held arrow
        key produces -- is a stuttering picture and a stuttering sound, on the
        frame's own thread.

        The first seek of a burst still happens at once, so a single press and
        a loop turn are unchanged. Inside the window the recording is held
        silent instead, because playing on from where it was is worse than
        nothing while the song is being scrubbed.
        """
        if self._mp3_player is None:
            return
        now = time.perf_counter()
        if now - self._mp3_last_seek_at >= MP3_SEEK_SETTLE_S:
            self._mp3_last_seek_at = now
            self._mp3_pending_seek_ms = None
            self._mp3_player.seek(target_ms)
            return
        self._mp3_pending_seek_ms = target_ms
        self._mp3_player.set_suspended(True)

    def _apply_pending_mp3_seek(self) -> bool:
        """Carry out a seek that was collapsed, once they have stopped."""
        if self._mp3_pending_seek_ms is None:
            return False
        now = time.perf_counter()
        if now - self._mp3_last_seek_at < MP3_SEEK_SETTLE_S:
            return True                    # still moving; stay silent
        target = self._mp3_pending_seek_ms
        self._mp3_pending_seek_ms = None
        self._mp3_last_seek_at = now
        self._mp3_player.seek(target)
        return False

    def _mp3_paused_only(self) -> bool:
        """True when the song standing still is the ONLY reason for silence.

        A breath counts, or `_update_mp3` would take the other branch and
        `pause()` the recording -- which STOPS it, so the next start is a
        `play(start=)` and a re-decode of the file, at every loop turn. That
        is the cost `set_suspended` exists to avoid.
        """
        return (self._song_still()
                and self._mp3_player is not None
                and self._mp3_player.ready
                and not self._mp3_muted
                and self._mp3_source_fits())

    def _mp3_scale(self) -> float:
        """File milliseconds per song millisecond at the current speed.

        Set by the practice speed ALONE, and the speed correction below does
        not belong in it: the file plays at real time, so this is what makes
        one real second advance the song by `tempo` seconds. A correction put
        here would change how fast the song scrolls, which is the one thing
        it must not do. It goes into the length of the BUILT copy instead.
        """
        return 1.0 / self._tempo_factor if self._tempo_factor > 0 else 1.0

    def _mp3_anchors(self) -> list[tuple[float, float]]:
        """The places the player lined this recording up, sorted."""
        getter = getattr(self._config, "mp3_anchors_for", None)
        return getter(self._song_key) if getter else []

    def _mp3_corrections(self) -> list[tuple[float, float]]:
        """What the player corrected by ear, on top of the measured map."""
        getter = getattr(self._config, "mp3_corrections_for", None)
        return getter(self._song_key) if getter else []

    def _mp3_build_tempo(self) -> float:
        """What `timestretch.build` has to be asked for.

        The PRACTICE SPEED and nothing else. The sync correction used to be
        multiplied in here, and that was the wrong lever twice over: it
        rebuilt the whole file for a percent (seconds of work, silence until
        it landed, a cache entry per attempt), and it could only ever apply
        ONE rate to a recording whose rate varies by a factor of three across
        a song. The correction is a warp of the tab now -- free, instant, and
        as detailed as the number of sync points -- so putting it in the file
        as well would apply it twice. See audio/syncmap.py.
        """
        return self._tempo_factor

    def _mp3_source_fits(self) -> bool:
        """Whether the loaded file plays this song at this speed AND rate.

        The scale alone cannot answer it: a rate correction changes the file
        while leaving the scale exactly where it was, so a check on the scale
        would report a fit and the correction would never be built.
        """
        if self._mp3_player is None:
            return False
        if abs(self._mp3_player.time_scale - self._mp3_scale()) >= 1e-6:
            return False
        if self._mp3_loaded_source_transpose != self._transpose:
            return False
        if self._mp3_loaded_build is None:
            # A source this screen did not load itself. All that is known is
            # what the player reports, which is the scale -- and since the
            # only thing that decides the file now is the practice speed,
            # that is the whole answer.
            return True
        return abs(self._mp3_loaded_build - self._mp3_build_tempo()) < 1e-6

    def _ensure_mp3_source(self) -> None:
        """Load the file this speed needs, building it if it does not exist.

        At full speed that is the recording itself. Below it, a copy stretched
        by `audio/timestretch.py` -- longer, same pitch, so a solo can be
        practised slowly against the real thing instead of against a click.
        The build takes seconds on a whole song, so it runs on a thread and is
        swapped in when it lands; the recording is silent until then and the
        HUD says why. Every result is cached, so the same song at the same
        speed is instant ever after.
        """
        if self._mp3_player is None or self._mp3_muted or self._mp3_source_fits():
            return
        wanted = self._mp3_build_tempo()
        # The same threshold `stretch` itself gives up at: below it the build
        # returns the audio unchanged, so spending five seconds on a copy of
        # the original would be work bought with nothing.
        #
        # AND the tuning, which this decided without for a while. The practice
        # speed is not the only thing that makes the recording a different
        # file: a song played in another tuning sounds a tone higher, so the
        # backing has to be shifted with it. At 100 % speed the test passed on
        # the speed alone, the original was loaded whatever the tuning, and
        # `_mp3_loaded_source_transpose` was then set to a shift that had NOT
        # been applied -- so the fit check agreed and it was never rebuilt.
        # The player heard the recording at its written pitch against a guitar
        # playing a tone above it, which is precisely what they reported.
        if abs(wanted - 1.0) < 1e-3 and not self._transpose:
            self._mp3_player.set_source(self._mp3_path(), self._mp3_scale())
            self._mp3_loaded_build = wanted
            self._mp3_loaded_source_transpose = self._transpose
            return
        if self._mp3_stretch_matches(self._mp3_stretch_done, wanted):
            self._mp3_player.set_source(self._mp3_stretch_done[2],
                                        self._mp3_scale())
            self._mp3_loaded_build = wanted
            self._mp3_loaded_source_transpose = self._transpose
            return
        if self._mp3_stretch_matches(self._mp3_stretch_failed, wanted):
            return                             # already said so on screen
        if self._mp3_stretch_wanted is not None:
            return                             # a build is already running
        self._start_mp3_stretch(wanted)

    def _mp3_stretch_matches(self, entry, tempo: float) -> bool:
        """Whether a build belongs to this recording, this speed AND this tuning.

        The tuning is the third of the three and was missing: a copy built at
        +2 was handed straight back for the written tuning, and the other way
        round, because the memo was keyed by speed and file only. The cache on
        disk had it right all along (`timestretch.cache_name` hashes the
        semitones); it was this one-entry memo in front of it that did not.
        """
        if not entry or entry[0] != tempo or entry[1] != self._mp3_path():
            return False
        return (entry[3] if len(entry) > 3 else 0) == self._transpose

    def _start_mp3_stretch(self, tempo: float) -> None:
        """Build the stretched copy off the game loop."""
        path = self._mp3_path()
        if not path:
            return
        self._mp3_stretch_wanted = tempo
        self._mp3_stretch_progress = 0.0
        # The recording moves with the player: a tab in Drop C played on a
        # Drop D guitar sounds a tone higher, so the backing has to. Pitch
        # shifting preserves the LENGTH exactly, so every sync point, the
        # offset and the whole map still describe this file.
        semitones = self._transpose
        # No sync plan any more: the practice speed is the only thing that
        # decides the file. The recording is left exactly as it was made and
        # the TAB is warped onto it. See _mp3_build_tempo.
        cache_dir = config_module.CONFIG_DIR / "stretched"

        def report(fraction: float) -> bool:
            self._mp3_stretch_progress = fraction
            # Stepping the tempo down three times should not build three
            # copies before reaching the one that was asked for.
            return abs(self._mp3_build_tempo() - tempo) < 1e-6

        def work() -> None:
            try:
                built = timestretch.build(Path(path), tempo, cache_dir,
                                          report, semitones=semitones)
                self._mp3_stretch_done = (tempo, path, str(built),
                                          semitones)
            except timestretch.Cancelled:
                pass                          # the speed moved on; not a fault
            except Exception as exc:
                # Not every format SDL can stream can also be decoded into
                # memory. Named rather than swallowed: "convert it" is a thing
                # the player can act on, silence is not.
                self._mp3_stretch_failed = (
                    tempo, path,
                    f"cannot be slowed down ({type(exc).__name__}) — "
                    f"convert it to OGG or WAV", semitones)
            finally:
                self._mp3_stretch_wanted = None

        self._mp3_stretch_thread = threading.Thread(target=work, daemon=True)
        self._mp3_stretch_thread.start()

    def _update_mp3(self) -> None:
        """Keep the recording where the song is, or silent if it may not play."""
        if self._mp3_player is None:
            return
        self._ensure_mp3_source()
        if self._apply_pending_mp3_seek():
            return                         # a seek is still being scrubbed
        if not self._mp3_plays():
            # WHY it may not sound decides what happens to it. A paused song
            # is held where it is; anything else -- muted, a different file
            # wanted, not ready -- really stops. Stopping for a pause is what
            # made the space bar cost a re-decode each way, and this runs
            # every frame, so it would undo the hold on the very next one.
            if self._mp3_paused_only():
                self._mp3_player.set_suspended(True)
            else:
                self._mp3_player.pause()
            self._mp3_stuck_since_ms = None
            return
        if self._mp3_player.suspended:
            self._mp3_player.set_suspended(False)
        target = self._mp3_ms(self._playback_ms)
        # When the recording leads, nothing here may seek it -- the picture is
        # what gets pulled. See _follow_recording.
        self._mp3_player.update(target, correct=not self._mp3_leads())
        self._track_mp3_drift(target)

    def _track_mp3_drift(self, target_ms: float) -> None:
        """Notice a recording that has stopped following the song."""
        if abs(self._mp3_player.drift_ms(target_ms)) <= MP3_STUCK_DRIFT_MS:
            self._mp3_stuck_since_ms = None
        elif self._mp3_stuck_since_ms is None:
            self._mp3_stuck_since_ms = self._playback_ms

    def _mp3_is_stuck(self) -> bool:
        """True once the gap has stayed open long enough to mean something."""
        if self._mp3_stuck_since_ms is None:
            return False
        return self._playback_ms - self._mp3_stuck_since_ms > MP3_STUCK_FOR_MS

    def _toggle_mp3_backing(self) -> None:
        """Turn the recorded backing on or off (key: U). Independent of B."""
        self._mp3_muted = not self._mp3_muted
        self._config.mp3_backing_enabled = not self._mp3_muted
        self._config.save()
        if self._mp3_player is not None:
            self._mp3_player.set_muted(self._mp3_muted)
        if not self._mp3_muted and not self._mp3_path():
            self._mp3_note = "No backing track chosen yet — Shift+U to pick one"

    def _choose_mp3_backing(self) -> None:
        """Ask for the file chooser -- next frame, not this one.

        The dialog is the operating system's, and on Windows the first one
        takes seconds to appear. Opened straight from the key press, nothing
        is drawn in between: the app simply stops, which is indistinguishable
        from a dead key. So the note goes up first and the dialog opens once
        it has actually been on screen.
        """
        if not self._song_key:
            self._mp3_note = "No song loaded"
            return
        self._mp3_note = "Opening the file chooser..."
        self._mp3_dialog_due = True
        self._mp3_dialog_armed = False

    def _open_mp3_dialog(self) -> None:
        """Actually show the chooser. Blocks until the player answers."""
        current = self._mp3_path()
        start_dir = str(Path(current).parent) if current else self._config.songs_dir
        try:
            chosen = pick_audio_file(start_dir)
        finally:
            self._mp3_note = ""
            # Every key repeat that arrived while the dialog held the app is
            # still in the queue, and each one would open it again. That is
            # exactly what happened: the chooser came back over and over and
            # had to be cancelled each time. Key repeat is 40 ms, so seconds
            # of a blocked frame are dozens of them.
            try:
                pygame.event.clear(pygame.KEYDOWN)
                pygame.event.clear(pygame.KEYUP)
            except Exception:
                pass
        if not chosen:
            # Cancelled, or no tkinter on this machine. The two look the same
            # from here and neither is an error worth shouting about.
            return
        # Sync points and the offset belong to (song, RECORDING), not to the
        # song alone: another rip has another intro and another encoder
        # padding, so points measured against the old file put the new one
        # out by seconds while looking like a synced song. Dropped only when
        # the path really changes -- re-picking the same file after moving it
        # must not throw the player's work away.
        replaced = bool(self._mp3_path()) and chosen != self._mp3_path()
        setter = getattr(self._config, "set_mp3_path_for", None)
        if setter is not None:
            setter(self._song_key, chosen)
            self._config.save()
        if replaced:
            self._forget_sync_for_new_recording()
        self._load_mp3_for_song()
        if self._mp3_player is not None:
            self._mp3_muted = False
            self._config.mp3_backing_enabled = True
            self._config.save()
            # No message on success. The ordinary line already names the file
            # AND the offset, and a note set here would sit on top of it for
            # the rest of the session -- which is exactly what hid the offset
            # from the one key that exists to change it.
            self._mp3_note = ""
            self._sync_after_new_recording()

    #: What SDL_mixer can decode, in the order worth trying. A file beside
    #: the tab under the tab's own name is this app's -- it is what the
    #: download screen writes and what `mp3_path_for` already falls back to
    #: after a move.
    AUDIO_BESIDE = (".mp3", ".ogg", ".flac", ".wav")

    def _adopt_song_sidecar(self) -> None:
        """Take what travelled with this song, where nothing is set here.

        The song list already does the settings when it scans -- a star has
        to show in the LIST -- but the practice record is not something the
        list reads, so it is picked up on the way in.
        """
        if not self._song_path or not self._song_key:
            return
        self._adopt_songsterr_id()
        try:
            from pickhero.progress import ProgressTracker
            from pickhero.tabs import sidecar
            if sidecar.adopt(self._song_path, self._song_key, self._config):
                self._config.save()
            sidecar.adopt_best(self._song_path, self._song_key,
                               ProgressTracker())
        except Exception:
            pass

    def _adopt_audio_beside_tab(self) -> str:
        """Take the recording sitting next to the tab, if none is assigned.

        *"Beim jetzigen Versuch wurden MP3, Barmap und GP geladen. Im Song
        hat das MP3 gefehlt und ich habe es von Hand zugewiesen."*

        The download screen writes the settings entry, and an entry written
        under a name that later changed -- a rename, a re-download that
        picked a different suffix -- is an entry that points nowhere while
        the file sits right there. **The file on disk outranks the note
        about it.** Same folder, same stem: that is the rule everything else
        here already follows, and it needs no settings to be correct.

        Returns the path it adopted, or "".
        """
        if not self._song_key or not self._song_path:
            return ""
        stored = self._mp3_path()
        if stored and Path(stored).exists():
            return ""                      # the player's choice stands
        # A stored path that leads NOWHERE is not a choice, it is a leftover.
        # This is where the rule got applied by halves: "the file on disk
        # outranks the note about it" was written and then only checked for
        # an EMPTY note. Renaming a tab before its first open carries the
        # note to the new song key with the old FILE NAME still inside it --
        # so the recording had moved, was sitting right beside the tab, and
        # the app reported it missing.
        tab = Path(self._song_path)
        for suffix in self.AUDIO_BESIDE:
            beside = tab.with_name(tab.stem + suffix)
            if not beside.is_file():
                continue
            setter = getattr(self._config, "set_mp3_path_for", None)
            if setter is None:
                return ""
            setter(self._song_key, str(beside))
            try:
                self._config.save()
            except OSError:
                # The recording still loads this session; only the
                # remembering failed, and a song that plays beats a note
                # about why it could not.
                pass
            return str(beside)
        return ""

    def _sync_after_new_recording(self) -> None:
        """Line the new recording up, without being asked.

        *"Wenn ich nur noch das MP3 laden und mit sh+U im Song verknüpfen
        muss und die Songsterr Sync schon im Song ist, dann reicht das."*

        Picking a recording and then having to press Ctrl+S is one key that
        exists only because nothing connected the two. The recording is new,
        it has no sync, and there is exactly one thing to do with it -- so it
        happens.

        **Only when there is nothing there.** A song that already carries
        sync points carries the player's own work in them: Shift+N/M
        nudges, Shift+S pins, an anchor set by ear in the middle of a song
        that drifts. Re-picking the same file must never throw that away,
        and re-picking is exactly what somebody does after moving the file.
        `_forget_sync_for_new_recording` has already cleared the points when
        the FILE genuinely changed, so an empty list here means there is
        nothing of his to lose.

        Sync by hand is a choice, not a gap, so it is left alone.
        """
        if self._mp3_anchors():
            return
        if self._sync_source() == "hand":
            return
        self._start_auto_sync()

    def _adopt_songsterr_id(self) -> int:
        """Take the song id out of the bar map beside the tab, if it is not
        stored yet. Returns the id now in force.

        The cache was written with `songId` in it from the first day, and
        nothing read it back -- so a tab carried to the other machine with
        its map arrived without the one number that says which song it is.
        `Ctrl+U` existed to type that number in by hand, for a song that was
        carrying it all along.
        """
        stored = self._songsterr_id()
        if stored or not self._song_path or not self._song_key:
            return stored
        from pickhero.tabs import songsterr
        raw = songsterr.load_cache(self._song_path)
        try:
            found = int((raw or {}).get("songId") or 0)
        except (TypeError, ValueError):
            return 0
        setter = getattr(self._config, "set_songsterr_for", None)
        if not found or setter is None:
            return 0
        setter(self._song_key, found)
        try:
            self._config.save()
        except OSError:
            pass                      # it still applies to this run
        return found

    def _bar_map_available(self) -> bool:
        """Whether this song has a per-bar map to reach for at all."""
        if self._songsterr_id():
            return True
        if not self._song_path:
            return False
        from pickhero.tabs import songsterr
        return songsterr.load_cache(self._song_path) is not None

    def _clear_mp3_note(self) -> None:
        """Drop a status message once it has been overtaken by events.

        A note outranks the ordinary line, so one left lying around silently
        replaces the live reading with old news.
        """
        self._mp3_note = ""

    def _reopen_output(self) -> None:
        """Close and reopen the audio output, keeping the song where it is.

        The player reported the sound turning flattering and quiet mid-
        session -- staying that way for every song afterwards, with the MIDI
        backing and no recording at all, while other applications were fine,
        until the app was restarted. That is a piece of state this process
        holds, and until now the only way to drop it was to lose the sitting.

        It is also the experiment that says WHERE -- and for a whole cycle it
        could not be, because it reached only the MIXER. There are TWO things
        in this process that make sound: the mixer, which plays the recording,
        and the MIDI synth, which plays the backing. A hum that survives
        leaving the song and dies only when the app is closed is what a synth
        still holding something sounds like, and no amount of reopening the
        mixer can touch it. So this now silences both, and SAYS which ones it
        reached: "reopened, MIDI synth silenced" against "reopened, no MIDI
        output" is the difference between two diagnoses.
        """

        # Before the mixer, because it is the half that has never been tried.
        # Not through the players: one that was dropped without being closed
        # still has its notes sounding, and reaching the PORT is the point.
        for player in self._midi_all():
            player.pause()
        had_midi = midi_playback.panic()
        if not output.reopen():
            self._say("Audio output could not be reopened"
                      + (" — MIDI synth silenced" if had_midi else ""))
            return
        # The mixer forgot the file along with everything else.
        self._mp3_loaded_build = None
        if self._mp3_player is not None:
            self._mp3_player.close()
            self._load_mp3_for_song()
            self._ensure_mp3_source()
            if self._mp3_plays():
                self._mp3_player.seek(self._mp3_ms(self._playback_ms))
        for player in self._midi_all():
            player.seek(self._backing_ms(self._playback_ms))
        # The rate the DEVICE runs at, where it is not the one we
        # play at. This key exists to make the sound sane again and
        # it cannot: no reopen reaches a conversion the OS is doing
        # on the other side of the stream, so the one useful thing
        # it can do is name it. Said FIRST, because it outranks
        # everything else on this line -- a device at another rate
        # makes the buffer and the format beside it unreadable.
        advice = output.rate_advice()
        if advice:
            self._say(advice)
            return
        self._say(f"Audio output reopened — {output.describe()}"
                  + ("; MIDI synth silenced" if had_midi
                     else "; no MIDI output to silence"))

    def _forget_sync_for_new_recording(self) -> None:
        """A different file needs its own sync, and says so.

        Keeping the old points would be worse than having none: they were
        measured against another recording and would put this one out by
        seconds while the panel still read "17 points".
        """
        had = len(self._mp3_anchors())
        for name, value in (("set_mp3_anchors_for", []),
                            ("set_mp3_rate_for", 1.0),
                            ("set_mp3_offset_for", 0.0)):
            setter = getattr(self._config, name, None)
            if setter is not None:
                setter(self._song_key, value)
        self._config.save()
        self._sync_lines = []
        self._mp3_loaded_build = None
        self._say("A different recording — its sync starts fresh"
                  + (f" ({had} points dropped)" if had else "")
                  + ". Ctrl+S measures it.")

    def _start_auto_sync(self) -> None:
        """Find this recording's sync points by listening to it (Ctrl+S).

        Setting five points by hand is what the other tools ask for and it
        works; doing it before every song does not. The measurement that
        finds them is the one `tools/check_song_sync.py` already made -- the
        tab's pitch classes against the recording's, window by window --
        with its answer handed to the map instead of printed.
        """
        # Whoever asked first, the song has now been measured on purpose.
        # Leaving this armed runs the whole measurement a SECOND time on the
        # next frame -- the thread from the first one has finished by then,
        # so the guard below does not catch it.
        self._sync_on_open = False
        if self._auto_sync_thread is not None and self._auto_sync_thread.is_alive():
            self._say("Already listening to the recording…")
            return
        path = self._mp3_path()
        if not path:
            self._say("No backing track — Shift+U to pick one")
            return
        # The FILE where there is one, so every track of the band is
        # matched against the recording rather than the one guitar being
        # practised. A recording is the whole arrangement, and one track of
        # it is most of the evidence thrown away.
        tab = Path(self._song_path) if self._song_path else self._timeline
        song_id = self._songsterr_id()
        source = self._sync_source()
        if source == "hand":
            self._say("This song is set to sync by hand (O → Sync source). "
                      "Shift+N/M to line it up, Shift+S to pin it")
            return
        if source == "songsterr" and not self._bar_map_available():
            # `_bar_map_available`, NOT a stored id. The two were different
            # questions and that cost the player a song: he carried a tab
            # and its `.songsterr.json` across by hand, the default set the
            # source to Songsterr because the CACHE was there, and this
            # refused because the ID was not -- so the measurement never ran
            # at all and every sync looked broken. One question, asked the
            # same way in both places.
            self._say("This song is set to use Songsterr, but no bar map is "
                      "here — copy a link and press Ctrl+U")
            return
        if source == "downbeats":
            # Said BEFORE the thread starts, because neither of these is a
            # measurement failing: one is a package that is not installed
            # and the other is a download nobody was told about, which is
            # indistinguishable from a hang.
            from pickhero.audio import downbeats
            missing = downbeats.available()
            if missing:
                self._say(f"Cannot track the bar lines — {missing}")
                return
            if not downbeats.weights_cached():
                self._say("Fetching 3.2 MB of beat-tracking weights, once "
                          "for this machine…")

        def report(fraction: float, what: str,
                   left: float | None = 0.0) -> bool:
            # The wall clock goes with it so the LINE can tick between
            # reports: the tracker's last stage says nothing for twenty-odd
            # seconds, and `left` is 0 for every source that has no forecast
            # at all. None is taken as 0 as well -- it reached here once and
            # took the app down, and a progress report is never worth a
            # crash whatever a producer hands it.
            self._auto_sync_progress = (fraction, what, left or 0.0,
                                        time.perf_counter())
            return self._auto_sync_thread is not None

        def work() -> None:
            from pickhero.audio import autosync
            try:
                if source == "downbeats":
                    # Chosen by the player, so it is the only thing tried.
                    # It is the FINEST measurement here -- 12.5 ms against
                    # Songsterr's own bar map, where the listening reads 42
                    # and the DTW path 91 -- and the slowest by a factor of
                    # fifty, which is why it is never reached by `auto`.
                    from pickhero.audio import barsync
                    found = barsync.measure(
                        self._whole_song_timeline(), path,
                        tab_path=self._song_path or None, progress=report)
                    self._auto_sync_result = ("ok", found["points"], found)
                    return
                if source == "songsterr":
                    # Asked for by name (Alt+S). The listening is finer where
                    # it works -- 8 to 16 ms against 80 to 92 on the player's
                    # own recording -- but "where it works" is a judgement
                    # this makes about itself, and a player who can hear that
                    # it did not outranks it.
                    # Chosen by the player, so it is the only thing tried.
                    # Falling back to the listening here would be the app
                    # deciding again -- which is the thing that was reported.
                    found = self._ask_songsterr(song_id, path, report, None)
                    self._auto_sync_result = ("ok", found["points"], found)
                    return
                if source == "auto" and self._bar_map_available():
                    # The MAP first, and the order was the other way round
                    # for a week. The listening is finer where it works --
                    # 8 to 16 ms against 80 to 92 on his Thunder recording
                    # -- but this runs by itself when a song opens, so the
                    # comparison is no longer "which is more accurate": the
                    # map is a file read beside the tab that cannot fail,
                    # and the listening is seconds of FFT that sometimes
                    # reads nothing at all.
                    #
                    # And it FALLS BACK, which the old default could not.
                    # Measured on two of his songs, one failure each:
                    # Parkway Drive's listening keeps 12 of 42 windows and
                    # stores nothing, Eva Under Fire's bar map agrees with
                    # 2 of 24. Neither measurement is right on its own, and
                    # a song nobody has decided about should get whichever
                    # one works. An explicit `listen` or `songsterr` is
                    # still obeyed alone -- falling back THERE would be the
                    # app deciding again, which is the thing he reported.
                    mapped = self._ask_songsterr(song_id, path, report, None)
                    if _sync_fits(mapped):
                        self._auto_sync_result = ("ok", mapped["points"],
                                                  mapped)
                        return
                    heard = autosync.find(tab, path, report)
                    if _sync_fits(heard):
                        self._auto_sync_result = ("ok", heard["points"], heard)
                        return
                    # Neither fits. The MAP's answer is reported, because it
                    # carries the break lines and the video that settles
                    # them -- and it says the listening was tried too, or a
                    # player reads "the bar map does not fit" and presses
                    # Alt+S for the thing that has already failed.
                    mapped["listening"] = heard
                    self._auto_sync_result = ("ok", mapped["points"], mapped)
                    return
                found = autosync.find(tab, path, report)
                self._auto_sync_result = ("ok", found["points"], found)
            except Exception as exc:
                # Named rather than swallowed: "the file cannot be decoded"
                # is a thing the player can act on; silence is not.
                self._auto_sync_result = (
                    "error", f"{type(exc).__name__}: {exc}", None)

        self._auto_sync_progress = (0.0, "reading the recording", 0.0,
                                    time.perf_counter())
        first = ("the recording's bar lines" if source == "downbeats"
                 else "the bar map" if source == "songsterr"
                 or (source == "auto" and self._bar_map_available())
                 else "the recording")
        self._sync_lines = [f"SYNC   reading {first}…"]
        # Seconds of FFT on a worker thread is enough to starve the audio
        # callback on a laptop, and the player reports dropouts here. Marking
        # the capture does not prevent them -- only the machine can do that --
        # but it makes the run log able to say that these particular ones were
        # harmless, which "130 dropped buffers" on its own cannot.
        if self._audio_capture is not None:
            self._audio_capture.busy = True
        self._auto_sync_thread = threading.Thread(target=work, daemon=True)
        self._auto_sync_thread.start()

    def _take_auto_sync(self) -> None:
        """Store what the listening found, on the main thread."""
        result, self._auto_sync_result = self._auto_sync_result, None
        self._auto_sync_thread = None
        if self._audio_capture is not None:
            self._audio_capture.busy = False
        if result is None:
            return
        if result[0] == "error":
            self._sync_lines = [f"SYNC   could not read the recording — "
                                f"{result[1]}"]
            return
        _, points, report = result
        # Kept for the run log: a tab in the wrong key is exactly the kind of
        # finding that has cost this project a session by hand three times,
        # and the log is what gets sent.
        self._key_gaps = list(report.get("key_gaps") or [])
        self._sync_lines = self._auto_sync_report_lines(points, report)
        self._say_break(report)
        if not report["readable"] or len(points) < 2:
            return
        # Written beside the tab as soon as they exist. These are minutes of
        # measurement, and losing them to a crash before the song is closed
        # is the one loss this whole sidecar exists to prevent.
        self._sidecar_due = True
        setter = getattr(self._config, "set_mp3_anchors_for", None)
        if setter is None:
            return
        # WHICH measurement these came from travels with them: a step in a
        # per-bar map is music and may bend the map as far as it has to, a
        # step in a searched one is a window that matched the wrong chorus.
        # A per-bar map, whichever of the two produced it: one point per
        # bar, written down or tracked rather than searched for, so a step in
        # it is the recording really holding a bar longer and the map may
        # bend as far as it has to. A searched point's step is a window that
        # matched the wrong chorus, which is what the tight clamp is for.
        from_what = str(report.get("source") or "")
        setter(self._song_key, points,
               **({"made": True} if from_what in ("songsterr", "downbeats")
                  else {}),
               **({"source": from_what} if from_what else {}))
        rate_setter = getattr(self._config, "set_mp3_rate_for", None)
        if rate_setter is not None:
            rate_setter(self._song_key, 1.0)
        # The nudge goes with them, and this was the whole of a song that
        # would not sync however it was measured. `base_offset_ms` is a
        # correction sitting ON TOP of the points, and these points were
        # measured against the recording itself without reference to it --
        # so a -3000 ms set by hand while the song had no map at all was
        # added to every one of them, putting the recording exactly three
        # seconds out from the first bar to the last. `Shift+S` has spent
        # it since the day it was written, and says why in as many words;
        # this path never did, which is one rule applied in one of the two
        # places it belongs.
        #
        # SAID rather than done quietly: a nudge dialled in to correct a
        # bias in the OLD map is real work, and the new measurement may or
        # may not carry the same bias. Dropping it is right -- carrying it
        # over assumes an answer nobody has -- but the player has to know
        # it went, or the first thing he does is wonder where it went.
        spent = self._mp3_offset()
        if spent:
            self._set_mp3_offset(0.0)
            self._sync_lines.append(
                f"SYNC   your {_offset_text(spent)} nudge was dropped — "
                f"the points measure the offset themselves")
        self._config.save()
        described = list(self._sync_lines)
        self._describe_sync()
        self._sync_lines = described + self._sync_lines

    def _say_break(self, report) -> None:
        """Put the headline on the HUD, not only in a panel nobody opened.

        `_sync_lines` is drawn by `S` and by nothing else, so a player who
        never presses it is never told his recording is missing eight bars
        -- which is the one finding here that means "go and get another
        file". The fifth time in this project that a feature could not be
        seen working; the note is news, the panel is the state behind it.

        Deliberately not the whole of it: one line that says WHAT and names
        the key that has the link.
        """
        from pickhero.audio import autosync
        # The key gap FIRST, because it is the more specific finding and the
        # more actionable one: a break says "this may be a different edit,
        # or your riff repeats", where this says which bars to transpose and
        # by how much. It is also the rarer -- one song of eight here.
        gaps = report.get("key_gaps") or []
        if gaps:
            self._say(self._key_gap_sentence(gaps[0]).split(" — ")[0]
                      + " — S says more")
            return
        breaks = report.get("breaks") or []
        real = [b for b in breaks if b.real]
        if real:
            worst = max(real, key=lambda b: abs(b.jump_s))
            side = "the tab has" if worst.jump_s < 0 else "the recording has"
            self._say(f"{format_time(worst.at_s * 1000)}: {side} "
                      f"{worst.bars:.1f} bars the other has not — S says "
                      f"which recording fits")
            return
        # The commoner case, and the one the player actually met: a vamp with
        # no landmarks, ten seconds of offset across it, and a map drawing a
        # line through the middle. "It syncs at the start and not at the end"
        # is what that feels like from the inside.
        vague = [b for b in breaks if not b.localised and b.bars is not None
                 and b.bars >= autosync.MIN_BREAK_BARS]
        if not vague:
            return
        worst = max(vague, key=lambda b: abs(b.jump_s))
        self._say(f"{format_time(worst.before_s * 1000)}–"
                  f"{format_time(worst.at_s * 1000)} could not be read and "
                  f"the offset moves {abs(worst.jump_s):.1f} s across it — "
                  f"S says what to do")

    def _silent_tail(self) -> tuple[float, int] | None:
        """(last note, empty bars after it), when a tab ends in silence.

        A Guitar Pro export is regularly padded out to the end of the sheet:
        the old What's Up tab is 80 bars of which the last ten carry nothing,
        so the clock reads 4:55 for four minutes and eighteen seconds of
        music. The player compared that against YouTube three times and
        concluded he had the wrong file.

        Over the whole FILE and not the track being played, because a guitar
        that sits out the outro is not a tab that ends in silence -- the band
        plays on. Measured on his own songs: read from the played track,
        "Love Walked In" reports 9 empty bars and 28 seconds of silence at
        the end where the FILE has none at all, so the one line that exists
        to end the "my clock does not match YouTube" confusion was delivering
        it instead. Nothing in the folder has a file-level tail any more; the
        old What's Up pair had ten bars of one, which is what it is for.

        Read ONCE per song: every track of the file is parsed for it, and
        this is asked from a panel redrawn every frame while it is open.
        """
        if self._silent_tail_read == "unread":
            self._silent_tail_read = None
            try:
                self._silent_tail_read = self._measure_silent_tail()
            except Exception:
                # A line about the clock is never worth the panel not coming
                # up. The same rule `scan_files` and `describe_tab` follow.
                self._silent_tail_read = None
        return self._silent_tail_read

    def _measure_silent_tail(self) -> tuple[float, int] | None:
        """`_silent_tail` without the memo, so the memo is the only cache."""
        song = self._whole_song_timeline()
        notes = song.notes
        bars = song.measures
        if not notes or len(bars) < 2:
            return None
        last = max(n.timestamp_ms + n.duration_ms for n in notes)
        empty = sum(1 for bar in bars if bar.start_ms >= last)
        if empty < 1 or song.duration_ms - last < SILENT_TAIL_MS:
            return None
        return last, empty

    def _sync_source(self) -> str:
        """Which measurement this song's sync comes from.

        A setting rather than a judgement the app makes per run: "the
        listening decides whether the listening worked" is a circle, and the
        player who can hear the answer was left outside it.
        """
        getter = getattr(self._config, "sync_source_for", None)
        return getter(self._song_key) if getter else "auto"

    def _cycle_sync_source(self) -> None:
        """Alt+S: choose where this song's sync comes from.

        A CHOICE, not a one-off override. The first build had Alt+S run the
        bar map once and Ctrl+S go on judging for itself, and the player
        read that exactly right: "Ich habe das Gefühl es entscheidet noch
        immer selbst." One setting, four answers, and Ctrl+S obeys it.
        """
        setter = getattr(self._config, "set_sync_source_for", None)
        if setter is None:
            return
        order = list(getattr(self._config, "SYNC_SOURCES",
                             ("auto", "listen", "songsterr", "hand")))
        here = order.index(self._sync_source())
        chosen = order[(here + 1) % len(order)]
        setter(self._song_key, chosen)
        self._config.save()
        warn = ("" if chosen != "songsterr" or self._songsterr_id()
                else " — but no link is stored, press Ctrl+U")
        self._say(f"Sync source: {SYNC_SOURCE_WORDS[chosen]}{warn}")

    def _songsterr_id(self) -> int:
        getter = getattr(self._config, "songsterr_for", None)
        return getter(self._song_key) if getter else 0

    def _ask_songsterr(self, song_id: int, audio_path, report, failed) -> dict:
        """Fit Songsterr's own per-bar map to this recording.

        Kept whole rather than merged into the listening's answer: the two
        are different measurements and a map half from each would be neither.
        The one that could not read the song hands over completely.
        """
        from pickhero.audio import autosync
        from pickhero.tabs import songsterr
        try:
            bars, meta = self._songsterr_bar_times(song_id)
        except songsterr.NotFound as exc:
            # Marked as Songsterr's answer, not left wearing the listening's.
            # "could not read this recording" would send the player looking
            # for a better recording when the fault is a 404.
            out = dict(failed or {})
            out.update(source="songsterr", readable=False, points=[],
                       songsterr_error=str(exc))
            return out
        found = autosync.align_to_bar_times(
            self._whole_song_timeline(), audio_path, bars, report)
        found["songsterr_title"] = str(meta.get("title") or "")
        if failed is not None:
            found["listening"] = failed
        return found

    def _songsterr_bar_times(self, song_id: int):
        """(timelines, metadata) for this song, from disk if it is there.

        The download screen writes the whole reply beside the tab, so a song
        fetched in the app syncs on a machine with no network at all -- and
        pressing Ctrl+S twice does not ask Songsterr twice. The network is
        still there for a song whose link was pasted in by hand, and what it
        answers is written to the same place, so that song is offline from
        the second press on.

        Main video first either way: it is the recording the tab was written
        from, and after an in-app download it is also the recording on disk.
        """
        from pickhero.tabs import songsterr
        if self._song_path:
            cached = songsterr.bar_times_from_cache(self._song_path)
            if cached is not None:
                return cached
        meta = songsterr.fetch_meta(song_id)
        entries = songsterr.fetch_entries(song_id, int(meta["revisionId"]))
        bars = songsterr.preferred_bar_times(entries)
        if not bars:
            raise songsterr.NotFound(
                f"song {song_id} has video points but none usable")
        if self._song_path:
            try:
                songsterr.save_cache(self._song_path, song_id, meta, entries)
            except OSError:
                # A read-only songs folder is a slower song, not a broken
                # one. The map is in hand; only the keeping of it failed.
                pass
        return bars, meta

    def _whole_song_timeline(self):
        """Every pitched track of the file as one timeline.

        A recording is the whole band, and matching one guitar track against
        it throws most of the evidence away -- the same reason the listening
        reads the FILE rather than the track being practised.
        """
        from pickhero.tabs.timeline import Timeline
        if not self._song_path:
            return self._timeline
        from pickhero.tabs.loader import list_tracks, load_gp_file
        merged = []
        for info in list_tracks(Path(self._song_path)):
            if info.get("is_percussion"):
                continue
            try:
                merged.append(load_gp_file(Path(self._song_path),
                                           track_index=info["index"]))
            except Exception:
                continue
        if not merged:
            return self._timeline
        return Timeline([n for t in merged for n in t.notes],
                        merged[0].metadata, measures=merged[0].measures)

    @staticmethod
    def _clipboard_text() -> str:
        """Whatever is on the clipboard, or "" when there is no way to ask.

        The search box needs the same thing, so the tkinter lives in
        `ui/clipboard.py` now and this stays as the name the tests and the
        key handler already use.
        """
        from pickhero.ui.clipboard import clipboard_text
        return clipboard_text()

    def _paste_songsterr_link(self) -> None:
        """Ctrl+U: take a Songsterr link off the clipboard.

        The clipboard because the app has no text field and building one for
        a URL somebody has just copied out of their browser is a screen
        nobody wants. The same tkinter the file chooser already uses.
        """
        from pickhero.tabs import songsterr
        from pickhero.ui import clipboard
        text = self._clipboard_text()
        song_id = songsterr.song_id_of(text)
        if not song_id:
            # "Copy a link first" is the right advice for an empty clipboard
            # and an accusation when the clipboard itself is the fault.
            why = clipboard.last_error
            self._say(f"Clipboard: {why}" if why and not text
                      else "Copy a Songsterr link first, then press Ctrl+U")
            return
        setter = getattr(self._config, "set_songsterr_for", None)
        if setter is None:
            return
        setter(self._song_key, song_id)
        self._config.save()
        self._say(f"Songsterr {song_id} — Ctrl+S will use its bar map if the "
                  f"listening cannot read this song")

    def _tracked_tempo_gap(self):
        """What the RECORDING's own bar lines say the tempo should be.

        Read off the tracked cache beside the tab, so it costs a file read
        and is there for every sync source once the tracker has run for this
        song at all -- it does not have to be the source in force. The
        tracker is the only measurement here that needs no labelling, which
        is why this can answer a song built from one repeating figure where
        the listening reads nothing.
        """
        path = self._mp3_path()
        if not path or not self._song_path:
            return None
        try:
            from pickhero.audio import downbeats
            tracked = downbeats.read_cache(
                downbeats.cache_path(self._song_path), Path(path))
            if tracked is None:
                return None
            return downbeats.tempo_gap(self._whole_song_timeline(), tracked)
        except Exception:
            # A tempo line is never worth a sync report that does not come
            # up. The same rule `scan_files` and `describe_tab` follow.
            return None

    def _tempo_gap_sentence(self, report, bars_match: bool) -> str:
        """What the written tempo would have to be, or "" where that cannot
        be said.

        ONE reader of that fact, because it is said in three places now --
        the tab that is a different transcription, the listening that
        worked, and the bar map. Three copies of one sentence is how one of
        them comes to name a different number.

        It used to be said only behind `wrong_length`, which is 10 % and
        means "go and get another file". Nothing answered the band between a
        percent and a tenth: measured on Parkway Drive, a tab written at
        140 BPM against a recording that wants 134.6 is 4 % apart, the map
        is stored and extrapolates 6.6 s past its coverage, and the one
        number the player could act on was computed and never printed.

        `bars_match` is Songsterr having timed the same number of bars this
        tab has, which rules the structural cause OUT: nothing is missing,
        so the whole difference is the tempo. Without it both causes are
        named, because the LENGTH cannot tell them apart -- What's Up looked
        like 16 % of tempo and is mostly eleven bars with no note in them.

        Where the recording's own bar lines have been tracked, THAT answers
        instead, and it answers both halves: one bar against one bar is the
        tempo and nothing else, so there is no either/or left to name.
        """
        from pickhero.audio import autosync
        # The tracked bar lines FIRST where they exist, because they are a
        # direct measurement of the thing being asked about where the length
        # ratio below is a subtraction of two numbers that are mostly
        # something else. Measured over the six songs here, the two disagree
        # by 0.3 to 12.9 points -- and the 12.9 is What's Up, whose ELEVEN
        # empty bars make the ratio read 16 % where the tempo is 3.4 % out.
        # It also removes the either/or outright: one bar against one bar
        # cannot be a section the recording has not got.
        #
        # And it wins BOTH ways: where it says the tempo is right, nothing
        # is said at all. Kid Rock's tracked bars read -0.79 % while its
        # length ratio reads -2.9 %, which is over the floor -- so without
        # this the app would name a tempo for a tab whose tempo had just
        # been measured correct. A direct measurement saying yes outranks a
        # subtraction saying maybe.
        tracked = self._tracked_tempo_gap()
        if tracked is not None:
            if (not tracked["worth_saying"]
                    or round(tracked["wanted"]) == round(tracked["written"])):
                return ""
            return (f"this recording's bars run "
                    f"{tracked['tracked_bar_ms'] / 1000.0:.2f} s against "
                    f"this tab's "
                    f"{tracked['written_bar_ms'] / 1000.0:.2f} s — the "
                    f"written {tracked['written']:.0f} BPM should be "
                    f"about {tracked['wanted']:.0f}")
        tempo = autosync.written_tempo_gap(
            self._timeline, report.get("recording_s", 0.0))
        if tempo is None:
            return ""
        off = abs(tempo["ratio"] - 1.0)
        if off <= autosync.TEMPO_GAP_FLOOR:
            return ""
        if round(tempo["wanted"]) == round(tempo["written"]):
            return ""              # it would name the value it complains of
        lengths = (f"this tab is {format_time(report.get('tab_s', 0) * 1000)}"
                   f" and the recording is "
                   f"{format_time(report.get('recording_s', 0) * 1000)}")
        wanted = (f"the written {tempo['written']:.0f} BPM should be about "
                  f"{tempo['wanted']:.0f}")
        if bars_match:
            return f"{lengths} — {wanted}"
        return (f"{lengths} — either {wanted}, or the tab has "
                f"{off * 100:.0f} % of music the recording does not")

    def _auto_sync_report_lines(self, points, report) -> list[str]:
        from pickhero.audio import autosync
        """What the listening found, in words a player can act on.

        "28 of 51 windows usable" is a number nobody can do anything with.
        Where the two stopped being the same piece of music is a PLACE to put
        a point, and whether the reading is worth storing at all is the one
        thing the old line never said -- it stored a map either way and the
        player found out four minutes later.
        """
        # Routed FIRST, not after the failure branches. A Songsterr answer
        # that failed used to come out wearing the listening's words -- "4 of
        # 40 windows agreed" when the truth was a 404 -- which sends the
        # player looking for a better recording over a broken link.
        if report.get("source") == "songsterr":
            return self._songsterr_report_lines(points, report)
        if report.get("source") == "downbeats":
            return self._downbeat_report_lines(points, report)
        if report.get("wrong_length"):
            said = self._tempo_gap_sentence(report, bars_match=False)
            if said:
                # The tab's bars are all one length, so its tempo is the one
                # thing wrong with it -- and the right tempo is a number to
                # act on, where "16 % apart" is not. No offset can repair a
                # rate, which is why one sync point fixes the start and the
                # two walk apart again immediately after it.
                # NAMED AS A GUESS, because the length can be off for two
                # reasons and this cannot tell them apart. What's Up looked
                # like 16 % of tempo and turned out to be mostly structure:
                # Songsterr times 72 bars where the tab has 80, so eight
                # bars of it are not in the recording at all, and only about
                # 3 % is really the tempo. Saying "the tab is 16 % too slow"
                # would have sent the player to change a tempo that is very
                # nearly right.
                return [
                    f"SYNC   {said}",
                    "SYNC   no offset or rate can repair either, so nothing "
                    "was stored. Songsterr's bar map can tell them apart "
                    "(Ctrl+U, then Alt+S)",
                ] + self._ends_lines(report, stored=False)
            # Said before anything else and in different words, because it is
            # the one finding here that means "go and get another file"
            # rather than "place a point". The player spent a session on
            # Thunder's sync with a tab a hundred seconds longer than the
            # recording, and nothing on screen ever compared the two numbers.
            # The LENGTH to go looking for, not only the two that do not
            # fit. Both halves can be the one to replace -- a tab of the
            # wrong arrangement or a rip of the wrong edit -- and in either
            # case the actionable number is "about this long", which is what
            # a player compares against a running time on YouTube or in
            # their own library. Thunder cost a whole session with a tab a
            # hundred seconds longer than the recording, and nothing on
            # screen ever named the length that would have fitted.
            return [
                f"SYNC   this tab is "
                f"{format_time(report['tab_s'] * 1000)} long and the "
                f"recording is {format_time(report['recording_s'] * 1000)} — "
                f"{report['length_gap'] * 100:.0f} % apart",
                f"SYNC   they are not the same transcription, and no sync "
                f"can bridge that. Nothing was stored — look for a recording "
                f"of about {format_time(report['tab_s'] * 1000)}, or a tab "
                f"of about {format_time(report['recording_s'] * 1000)}",
            ] + self._ends_lines(report, stored=False)
        if not report["readable"] or len(points) < 2:
            why = (f"{report['usable']} of {report['windows']} windows agreed"
                   + (f", {report['ambiguous']} could not tell one chorus "
                      f"from another" if report["ambiguous"] else ""))
            # FIRST, because where there is one it is the explanation rather
            # than a detail beside the failure. A tab in the wrong key is
            # exactly what an unreadable measurement looks like from here:
            # measured by rolling four real songs' chroma a semitone, the
            # usable share collapses from 32-42 windows to 3-10 -- and the
            # rotation test still reads the interval off what is left. The
            # commonest real case of this fault is a whole tab in the wrong
            # tuning, which is precisely the branch that used to return
            # before the answer was reached.
            return self._key_gap_lines(report) + [
                f"SYNC   could not read this recording against this tab — "
                f"{why}",
                "SYNC   nothing was stored. Shift+N/M to line it up by hand, "
                "Shift+S to pin it there",
            ] + self._ends_lines(report, stored=False)
        lines = []
        covered = report["covered"]
        span = (f", {format_time(covered[0] * 1000)}–"
                f"{format_time(covered[1] * 1000)} of "
                f"{format_time(report['song_s'] * 1000)} covered"
                if covered else "")
        lines += self._key_gap_lines(report)
        lines.append(
            f"SYNC   found by listening — {report['usable']} of "
            f"{report['windows']} windows{span}")
        # A CAVEAT and not a refusal: the points are stored and are carrying
        # the difference. What they cannot carry is the stretch outside their
        # coverage, where the map extrapolates -- so the cheapest repair for
        # a song whose written tempo is wrong is the tempo, not more points.
        said = self._tempo_gap_sentence(report, bars_match=False)
        if said:
            lines.append(f"SYNC   {said}")
        lines += self._ends_lines(report, stored=True)
        lines += self._break_lines(report)
        return lines

    def _key_gap_lines(self, report) -> list[str]:
        """Where this tab is written in another key from the recording.

        *"Das ist der einzige Song bei dem der Anfang 7-7-6-0 komplett
        schraeg klingt, also meine Gitarre um einen Viertelton anders als
        das MP3 ist."* The observation was right and the diagnosis was not:
        his guitar is at A=440 to within a cent and so is the recording, and
        the first ten bars of that tab are a WHOLE TONE low. Nothing on
        screen compared the two keys, so it took a session by hand -- the
        third tab/recording conflict in this file to be measured that way,
        after Thunder's length and Dry County's bars.

        Said in BARS, because a bar is what he transposes. And said as what
        it IS: the stretch the difference could be READ over, which is not
        the same as the stretch it covers. On his own song the run of
        windows reaches 0:21 where the fault runs to bar 10 at 0:31 -- the
        windows past it fall below the margin, and claiming an end the
        measurement does not have would send him to transpose seven bars of
        ten.
        """
        gaps = report.get("key_gaps") or []
        if not gaps:
            return []
        # A DISAGREEMENT names no interval. Measured by rolling whole songs'
        # chroma: where the fault covers the entire tab the lag map itself is
        # built from the handful of windows that survived, and on Kid Rock
        # those put three stretches at +1, -1 and +6 -- the strongest of them
        # (0.153) pointing the WRONG way. A number there would send him to
        # transpose a tab the wrong direction, which is worse than saying
        # less. Eight of the ten synthetic whole-song cases agree and are
        # named; two abstain, and in both the number would have been a coin
        # flip. Same rule as the tuning detector's two folds.
        if len({gap.semitones for gap in gaps}) > 1:
            where = ", ".join(f"{format_time(g.from_s * 1000)}–"
                              f"{format_time(g.to_s * 1000)}"
                              for g in gaps[:3])
            return [
                f"SYNC   parts of this tab are not in the recording's key "
                f"({where}) — but the readings disagree about how far, so "
                f"no number is worth acting on",
                "SYNC   check the tuning the tab is written in, and that "
                "this recording is the same key as the tab",
            ]
        lines = []
        for gap in gaps[:2]:
            lines.append(f"SYNC   {self._key_gap_sentence(gap)}")
        if len(gaps) > 2:
            lines.append(f"SYNC   and {len(gaps) - 2} more stretch"
                         f"{'es' if len(gaps) > 3 else ''} like it")
        lines.append(
            "SYNC   check the bars around it: a tab in the wrong key is not "
            "a sync problem and no point can repair it "
            "(tools/transpose_bars.py moves a bar range)")
        return lines

    def _key_gap_sentence(self, gap) -> str:
        """One key gap, in bars and semitones.

        One implementation, because the panel and the HUD note both say it
        and two of them is how one comes to name a different stretch.
        """
        from pickhero import played as played_module
        bars = [m.start_ms for m in self._timeline.measures]
        first = played_module.bar_of(gap.from_s * 1000.0, bars)
        last = played_module.bar_of(gap.to_s * 1000.0, bars)
        where = (f"bars {first}-{last}" if first and last and last > first
                 else f"bar {first}" if first
                 else f"{format_time(gap.from_s * 1000)}-"
                      f"{format_time(gap.to_s * 1000)}")
        side = "under" if gap.semitones > 0 else "over"
        n = abs(gap.semitones)
        return (f"{where} of this tab sit {n} semitone"
                f"{'s' if n != 1 else ''} {side} the recording — read over "
                f"{format_time(gap.from_s * 1000)}–"
                f"{format_time(gap.to_s * 1000)}, the stretch may run "
                f"further")

    def _ends_lines(self, report, stored: bool) -> list[str]:
        """Where the tab's music and the recording's music differ at the ENDS.

        *"Ja der Laengencheck soll es vergleichen und mich warnen, wenn es
        auseinanderlaeuft. Ist nur der erste und letzte Takt mehr/ oder
        wenige - kann ich es mit einmal Syncen hinkriegen."* The second
        sentence is the finding: a difference at an end is not a length
        problem at all. A LEADING one is one constant, so one sync point
        sets it; a TRAILING one costs the sync nothing, because the picture
        simply carries on past the last note. Only a difference in the
        middle means the two files are not the same transcription, and that
        is what the length verdict answers.

        The length check was NOT moved onto the music span, and the reason
        is measured rather than argued -- see the comment over
        `autosync.music_span`: on his own old What's Up pair that reading
        invents a 12.9 % fault against the matching recording and misses a
        40-second cut on the other. So this is said BESIDE the verdict and
        never instead of it.

        `stored` is whether a map was just stored. The leading number is the
        offset one sync point sets, and where a map was stored the points
        are already carrying it -- naming it there would be advice to fix
        something that is fixed. The trailing number is said either way,
        because it is the answer to "my picture stops while the music plays
        on" and no map changes it.
        """
        ends = report.get("ends")
        if not ends:
            return []
        from pickhero.audio import autosync
        lines = []
        lead, tail = ends["lead_s"], ends["tail_s"]
        if not stored and abs(lead) > autosync.ENDS_LEAD_S:
            # Signed the tab's way round: positive is a tab whose first note
            # comes after the music does.
            which = ("after this tab's first note" if lead > 0 else
                     "before this tab's first note")
            lines.append(
                f"SYNC   the recording's music starts {abs(lead):.1f} s "
                f"{which} — that is one constant, so one sync point "
                f"(Shift+N/M, then Shift+S) lines it up")
        if abs(tail) > autosync.ENDS_TAIL_S:
            if tail < 0:
                # The bar count is `_silent_tail`'s, which is in the same
                # panel -- one fact per sentence. What this one adds is the
                # comparison with the RECORDING, which that line cannot
                # make: a tab with no empty bars at all can still stop
                # before the music does.
                lines.append(
                    f"SYNC   this tab's music stops {abs(tail):.0f} s before "
                    f"the recording's. That costs the sync nothing, and it "
                    f"is why the picture runs out first")
            else:
                lines.append(
                    f"SYNC   this tab writes {tail:.0f} s of music past the "
                    f"end of the recording. At the END, so no point can "
                    f"repair it and none is needed")
        return lines

    def _break_lines(self, report) -> list[str]:
        """Where the tab and the recording stop being the same music.

        The old line said this in SECONDS and advised "check those places by
        ear", which points at a sync point -- and a sync point cannot bridge
        it: `SyncMap` clamps a segment's slope, so a ten-second step over a
        six-second gap is spread across the music rather than expressed.
        Measured on the player's own songs: the app named a place and
        nothing said what it meant, so "check by ear" was the whole of the
        advice for a thing no amount of ear can fix.

        Said in BARS, because that is the unit the difference really comes
        in, and under one bar it is not said at all -- music cannot be
        missing by two thirds of a bar.

        BOTH CAUSES, because nothing in the lag curve tells them apart. A
        recording that is a different edit and a tab whose riffs recur both
        produce a staircase that never comes back, and Godsmack's 3.9 bars
        at 3:58 is almost certainly a window matching the wrong repeat.
        Naming only the first would send him to replace a recording that is
        fine -- which is exactly what the first version of this line did to
        Dry County before `Break.real` learnt to require `localised`.

        And the LINK, because without it neither cause has an action behind
        it. Songsterr's points were timed against one particular upload --
        which is why their own player never shows this -- and that video's
        id has been in the map cached beside the tab all along. Audio from
        it settles the question either way: it syncs, or it breaks in the
        same places and the repeats were the answer.
        """
        from pickhero.audio import autosync
        real = [b for b in (report.get("breaks") or []) if b.real]
        if not real:
            return self._unreadable_stretch_lines(report)
        worst = max(real, key=lambda b: abs(b.jump_s))
        who = ("the tab has {n} bars this recording has not"
               if worst.jump_s < 0 else
               "this recording has {n} bars the tab has not")
        rest = [b for b in real if b is not worst]
        more = ("" if not rest else
                ", and " + ("one more at " if len(rest) == 1 else
                            f"{len(rest)} more at ")
                + ", ".join(format_time(b.at_s * 1000) for b in rest[:3]))
        # How wide the uncertainty is, where no window between is readable.
        # A jump localised to two minutes is not a place anybody can put a
        # point, and saying the time alone claims it is.
        # The stretches nobody could read are named in a clause rather than
        # given lines of their own: Godsmack has one real break and two of
        # them, and five lines about one song's sync is a panel nobody
        # finishes reading. They are not breaks (see `Break.real`), but a
        # player told about one place when there are three has been told the
        # wrong shape of problem.
        blind = len([b for b in (report.get("breaks") or [])
                     if not b.localised and b.bars is not None
                     and b.bars >= autosync.MIN_BREAK_BARS])
        unread = ("" if not blind else
                  f", and the offset moves across "
                  + ("another stretch" if blind == 1 else
                     f"{blind} more stretches")
                  + " nothing could be read in")
        out = [f"SYNC   {format_time(worst.at_s * 1000)} — "
               + who.format(n=f"{worst.bars:.1f}") + more + unread,
               "SYNC   either a different edit of the song, or a passage "
               "that repeats and the measurement matched the wrong repeat "
               "— no sync point can bridge either"]
        video = self._source_video_url()
        out.append(
            f"SYNC   audio from {video} — what Songsterr timed its points "
            f"against — would settle it" if video else
            "SYNC   no Songsterr link for this song, so no video to name "
            "— Ctrl+U pastes one")
        return out

    def _unreadable_stretch_lines(self, report) -> list[str]:
        """Where the offset moved across a stretch nothing could be read in.

        This is Dry County, and it is the commonest shape of "it syncs at
        the start and not at the end". A vamp over one chord has no
        landmarks, so no window in it can be placed; the offset either side
        differs by ten seconds; and what happened in between is a guess the
        map makes by drawing a line.

        NOT called a break, because it is not one -- see `Break.real`. What
        can honestly be said is that the map is interpolating there and how
        far it has to reach.

        And the bar map is the answer rather than a sync point, which is the
        useful half: Songsterr's points are one per BAR and need no readable
        window at all. On the same song the listening leaves this 108-second
        hole and the bar map follows the recording flat to 0.7 s end to end.
        """
        from pickhero.audio import autosync
        vague = [b for b in (report.get("breaks") or [])
                 if not b.localised and b.bars is not None
                 and b.bars >= autosync.MIN_BREAK_BARS]
        if not vague:
            return []
        worst = max(vague, key=lambda b: abs(b.jump_s))
        out = [f"SYNC   nothing is readable between "
               f"{format_time(worst.before_s * 1000)} and "
               f"{format_time(worst.at_s * 1000)}, and the offset moves "
               f"{abs(worst.jump_s):.1f} s across it — the map draws a "
               f"straight line through that"]
        if self._bar_map_available():
            out.append("SYNC   Songsterr's bar map needs no readable window "
                       "— one point per bar (Alt+S, then Ctrl+S)")
        else:
            out.append(f"SYNC   Shift+N/M and Shift+S pin a point by ear "
                       f"inside it, or paste a Songsterr link with Ctrl+U "
                       f"for a per-bar map")
        return out

    def _source_video_url(self) -> str:
        """Just the URL of the recording Songsterr timed against, or "".

        `_source_video_line` is the same fact in a sentence; the break line
        needs the bare link inside a sentence of its own. Both read
        `songsterr.video_url`, so they cannot name different videos.
        """
        if self._source_video_link is None:
            self._source_video_link = ""
            if self._song_path:
                from pickhero.tabs import songsterr
                try:
                    self._source_video_link = songsterr.video_url_for(
                        self._song_path)
                except Exception:              # noqa: BLE001
                    self._source_video_link = ""
        return self._source_video_link

    def _bar_map_tempo_lines(self, report) -> list[str]:
        """The tempo sentence, with the structural cause ruled out where the
        bar counts say so.

        Songsterr times one point per bar, so a map of this tab's own bar
        count is proof that no music is missing -- which is the half the
        listening can never establish. On Parkway Drive that turns "either
        the tempo or four per cent of missing music" into the tempo, full
        stop.
        """
        same = (report.get("bars") and
                report.get("bars") == report.get("measures"))
        said = self._tempo_gap_sentence(report, bars_match=bool(same))
        return [f"SYNC   {said}"] if said else []

    def _downbeat_report_lines(self, points, report) -> list[str]:
        """What tracking the recording's own bar lines did.

        Said as its own answer, never as the listening's: it is the finest
        measurement in the app -- 12.5 ms against Songsterr's own map, where
        the listening reads 42 and the DTW path 91 -- and the only one that
        can be refused for a reason that has nothing to do with the
        recording, which is that nobody could say which bar is which.
        """
        from pickhero.audio import barsync
        tracked = report.get("tracked_bars") or 0
        if tracked < 2:
            return ["SYNC   could not find the bar lines in this recording — "
                    f"{tracked} tracked",
                    "SYNC   nothing was stored. Alt+S picks another source"]
        heard = report.get("listening") or {}
        base = (f"SYNC   {tracked} bar lines tracked, this tab writes "
                f"{report['measures']}")
        # Said on EVERY branch, the refusals included, and that is the point
        # of it rather than tidiness: the tempo answer is read off the median
        # tracked bar and needs no labelling at all, so it is there exactly
        # when the labelling is not. What's Up is the song this feature
        # exists for and the song whose labelling is refused -- leaving it on
        # the success path only would have shipped a line nobody could see.
        said = self._tempo_gap_sentence(report, bars_match=False)
        tempo = [f"SYNC   {said}"] if said else []
        if not report.get("agree") and len(heard.get("points") or []) < 2:
            # The tracker worked and there is nothing to LABEL it with. The
            # bar lines are cached beside the tab either way, which is the
            # expensive half of the run.
            return self._key_gap_lines(report) + tempo + [
                base,
                f"SYNC   but nothing could say which tracked line is bar 1 — "
                f"the listening kept {heard.get('usable', 0)} of "
                f"{heard.get('windows', 0)} windows, so there is no second "
                f"opinion to agree with",
                "SYNC   nothing was stored. The bar lines are kept, so "
                "another source costs seconds — Alt+S"]
        share = f"{report['agree'] * 100:.0f} %"
        if report.get("needs_hand"):
            # PER SONG, and in the words that say which half failed. The
            # head is the anchor the whole labelling hangs off; the share is
            # how much of the song rests on one opinion. Godsmack's opening
            # agrees perfectly and its later bars do not, What's Up disagrees
            # from bar 1, and those are different sentences.
            bad = report.get("first_bad", -1)
            # Two sentences, because they are two states and "from bar 26"
            # is a lie about the second: the disagreement is FIRST there, not
            # from there onward. The head one really is from that bar, since
            # a wrong anchor carries through everything after it.
            if (report.get("head_agree") or 0.0) < 1.0:
                opening = ("the two disagree about the opening bars"
                           + (f", from bar {bad + 1}" if bad >= 0 else ""))
            else:
                opening = (f"they agree about only {share} of the bars"
                           + (f", the first disagreement at bar {bad + 1}"
                              if bad >= 0 else ""))
            return self._key_gap_lines(report) + tempo + [
                base,
                f"SYNC   the bar lines are right and the LABELLING is not: "
                f"{opening}, so which tracked line is bar 1 of THIS "
                f"song has to be said by hand",
                "SYNC   nothing was stored. The bar lines are kept, so "
                "another source costs seconds — Alt+S for the listening or "
                "Songsterr's bar map, Shift+N/M and Shift+S by hand"]
        lines = self._key_gap_lines(report)
        dropped = report.get("spikes") or 0
        refused = (f", {dropped} refused (no drift could put them there)"
                   if dropped else "")
        covered = report.get("covered")
        span = (f", {format_time(covered[0] * 1000)}–"
                f"{format_time(covered[1] * 1000)} of "
                f"{format_time(report.get('song_s', 0) * 1000)} covered"
                if covered else "")
        lines.append(
            f"SYNC   found by tracking the recording — {report['labelled']} "
            f"of {report['measures']} bars labelled{refused}{span}")
        lines.append(
            f"SYNC   the listening and the DTW path agree about {share} of "
            f"them, which is what says the labelling is right"
            + (" (cached, so this was seconds)"
               if report.get("from_cache") else ""))
        # The same caveat the other two sources carry: a map cannot repair a
        # written tempo, and outside its coverage it extrapolates.
        lines += tempo
        if report["labelled"] < report["measures"] * barsync.NEEDS_HAND:
            lines.append(
                "SYNC   the bars with no line of their own are interpolated "
                "over — the tracker finds fewer bars than a tab writes when "
                "the music stops")
        return lines

    def _songsterr_report_lines(self, points, report) -> list[str]:
        """What Songsterr's bar map did, said as its own answer.

        Never dressed up as the listening: it is a different measurement,
        five to ten times coarser where the listening works, and the player
        has to know which one is under his song.
        """
        if report.get("songsterr_error"):
            return [f"SYNC   Songsterr had nothing for this song — "
                    f"{report['songsterr_error']}",
                    "SYNC   nothing was stored. Shift+N/M to line it up by "
                    "hand, Shift+S to pin it there"]
        if report.get("wrong_bars"):
            offered = report.get("offered") or [report.get("bars", 0)]
            counts = " or ".join(str(n) for n in sorted(set(offered),
                                                        reverse=True))
            return [
                f"SYNC   Songsterr times {counts} bars and this tab has "
                f"{report['measures']} — your tab is a different revision of "
                f"it, or the repeats are written out differently",
                "SYNC   nothing was stored. Download the tab from Songsterr "
                "again, or line it up by hand with Shift+N/M and Shift+S"]
        if not report["readable"] or len(points) < 2:
            # The breaks come first here: "is this the same recording" is
            # the right question and the break line is the answer to it,
            # with the video that settles it.
            heard = report.get("listening") or {}
            also = ("" if not heard else
                    f", and the listening kept {heard.get('usable', 0)} of "
                    f"{heard.get('windows', 0)}")
            return (self._key_gap_lines(report) + self._break_lines(report)
                    + self._bar_map_tempo_lines(report) + [
                        f"SYNC   Songsterr's bar map does not fit this "
                        f"recording — {report['usable']} of "
                        f"{report['windows']} windows agreed with it{also}",
                        "SYNC   nothing was stored. Is this the same "
                        "recording the tab was made from?"])
        # A dropped bar line is a state, not a detail: Songsterr's bar 0 is
        # regularly the VIDEO's start rather than the first bar line, and
        # one such point is a second of correction spread over the music.
        dropped = report.get("spikes") or 0
        refused = (f", {dropped} bar line{'s' if dropped > 1 else ''} refused "
                   f"(no drift could put them there)" if dropped else "")
        # The map's shape with OUR residual on it, which is what closes the
        # gap this line used to announce: the bar times alone are 80-92 ms
        # against the listening's 8-16, and the windows that found the
        # constant have already measured that difference window by window.
        refined = report.get("refined") or 0
        how = ([f"SYNC   refined by {refined} of them — Songsterr's shape, "
                f"our residual on it, so the {report['scatter_ms']:.0f} ms "
                f"they disagreed by is taken out rather than averaged"]
               if refined else
               ["SYNC   not refined: too few windows to read the map's own "
                "error, so one constant is the whole of it"])
        return (self._key_gap_lines(report) + self._break_lines(report)
                + self._bar_map_tempo_lines(report)) + [
            f"SYNC   from Songsterr's {report['bars']} bar times, lined up "
            f"here at {report['constant_s']:+.2f} s — {report['usable']} of "
            f"{report['windows']} windows agree to "
            f"{report['scatter_ms']:.0f} ms{refused}",
        ] + how + [
            "SYNC   it does not care that a song repeats itself, which is "
            "what the listening cannot do. Shift+S corrects it by ear",
        ]

    def _auto_sync_line(self) -> str:
        """What the panel says while the measurement is running.

        The countdown is TICKED here rather than reported from the thread.
        The downbeat tracker's forecast is recalibrated as its stages finish,
        so it is only said when a stage ends -- and its last stage is one
        opaque Viterbi call of twenty-odd seconds. A number that stands still
        for twenty seconds is indistinguishable from a hang, which is the
        complaint that produced the forecast in the first place.
        """
        if self._auto_sync_thread is None:
            return ""
        fraction, what, left, at = self._auto_sync_progress
        line = f"SYNC   {what}… {fraction * 100:.0f} %"
        if not left or left <= 0.0 or at <= 0.0:
            return line
        # Floored at zero rather than going negative: a forecast that has run
        # out is a forecast that was low, and "about 0 s left" is the honest
        # thing to say about it.
        rest = max(0.0, left - (time.perf_counter() - at))
        return f"{line} — about {_countdown_text(rest)} left"

    def _set_sync_point(self) -> None:
        """Remember that the recording is right HERE, on top of the map.

        The offset can only say where the recording starts, and for a while
        this took exactly two points -- which is a straight line. The player's
        own measurements say that is not enough: their offset runs -260 ms at
        the start, -1330 ms at 2:57 and back to -260 ms at 4:18, so the best
        straight line corrects by nothing at all and leaves 1.07 s standing in
        the middle. A band that played without a click does not follow a line.

        What is stored is a CORRECTION -- a residual on top of whatever was
        measured -- and not a point in the measured list. *"Es ist einfach zu
        viel Handarbeit für mich."* Dropped into the measured list, one press
        either deleted a minute of the map (the 30-second rule) or was itself
        deleted by the map within five seconds (the contradiction rule). On
        top, the map keeps its shape everywhere and this bends only what the
        map got wrong -- which is what one press by ear can honestly claim.

        Between two corrections the bend is the straight line joining them;
        outside the outermost, it is held. See `SyncMap.correction_at`.
        """
        if self._mp3_player is None:
            self._say("No backing track — Shift+U to pick one")
            return
        # The nudge is exactly the residual the player just demonstrated, and
        # it sits on top of the TOTAL -- so the correction to store is what
        # is already in force here plus the nudge. On a song with no
        # correction yet those are the same number.
        sync = self._sync_map()
        here = (self._playback_ms,
                sync.correction_at(self._playback_ms) + self._mp3_offset())
        kept = [c for c in self._mp3_corrections()
                if not _replaces_correction(c, here)]
        dropped = len(self._mp3_corrections()) - len(kept)
        kept.append(here)
        kept.sort()
        setter = getattr(self._config, "set_mp3_corrections_for", None)
        if setter is None:
            return
        setter(self._song_key, kept)
        # The nudge has been spent: it is inside the correction now, and left
        # standing it would be applied a second time to the whole song --
        # including the parts the player had already got right.
        self._set_mp3_offset(0.0)
        self._config.save()
        self._describe_sync(replaced=dropped)
        self._mp3_loaded_build = None          # the plan changed

    def _toggle_vsync(self) -> None:
        """Hand the pictures to the panel on its beat, or back to the timer.

        A switch and not a decision, because the measurement says both
        halves are real and neither is free. The app hands over 60.0 pictures
        a second into a panel Windows calls 59, so one is periodically shown
        twice whatever we do about our own timing -- and vsync is the only
        thing that ends that. It also costs: SCALED fixes the drawing size,
        so the window letterboxes instead of relaying out, and a driver may
        refuse it altogether.

        Which of those matters more cannot be argued from here. It is one
        key so the same passage can be played both ways with `D` pressed
        after each, and the run log says which mode a reading came from.
        """
        dc = self._config.display
        dc.vsync = not dc.vsync
        self._config.save()
        self.forget_frame_measurements()
        self._say("Vsync on — the panel sets the pace (Z)" if dc.vsync
                  else "Vsync off — a software timer sets the pace (Z)")

    def _pacing_line(self) -> str:
        """What is timing the pictures, in the words the run log uses.

        The same two words as `pacing` and `vsync` in the log, deliberately:
        a screen that says one thing and a file that says another is how
        three measurements were taken of a switch nobody had turned on.
        """
        dc = self._config.display
        pace = "steady" if dc.steady_pace else "system timer"
        return (f"Pace: {pace} (Shift+Z)   |   vsync: {dc.vsync_outcome} (Z)")

    def _pacing_unusual(self) -> bool:
        """Whether either setting is away from its default, so it stands out.

        The default is the thing that has been measured for weeks; anything
        else is an experiment running, and an experiment the player has
        forgotten is running is worse than no experiment.

        Drawn in the streak colour rather than the HUD accent, because the
        accent IS the colour most of this panel is already in -- the player
        asked what "highlighted" was supposed to mean and answered the
        question at the same time: "the line is always blue".
        """
        dc = self._config.display
        return bool(dc.steady_pace or dc.vsync)

    def _toggle_steady_pace(self) -> None:
        """Wait for each frame precisely, or let the system time it.

        The other half of the pacing question, and the half that does not
        need the driver's permission: vsync is refused on this player's
        machines, and the jitter it would have cured is measurable without
        it -- 13.8 to 19.5 ms gaps against a 16.7 ms frame.

        A switch because it costs a busy wait. Only the last two
        milliseconds of each frame, about a tenth of one core, but a laptop
        on a battery is entitled to the choice.
        """
        dc = self._config.display
        dc.steady_pace = not dc.steady_pace
        self._config.save()
        self.forget_frame_measurements()
        self._say("Steady pace on — each frame is timed exactly (Shift+Z)"
                  if dc.steady_pace
                  else "Steady pace off — the system times the frames (Shift+Z)")

    def _beyond_sync_line(self) -> str:
        """Said only where the playhead is outside the measured span.

        It names HOW FAR outside, and nothing else. It used to offer
        `drift_seen_ms()` as the size of the guess, and that is the wrong
        quantity: the drift over the WHOLE measured span, quoted as the
        uncertainty over the few seconds being extrapolated.

        Measured on the player's own Californication, where the panel read
        2217 ms: the two windows that DO cover the opening were read at
        -3385 and -3443 ms against a map that extrapolates -3658 and -3655,
        so the guess there is 273 and 212 ms. Eight times smaller than the
        line claimed -- and the claim is what made a quarter of a second
        look like a stretch nobody could sync by hand.

        And the obvious replacement is wrong the other way. The local rate
        at that first point is 0.043 %, which over 34 s predicts 15 ms --
        eighteen times too small. The error comes from CURVATURE the map
        never saw, so no number computed from the stored points can bound
        it, and a line that prints one is guessing with a decimal point on
        it.

        What IS known is the distance, and that is what a player acts on: a
        few seconds outside is nothing, a minute outside is worth a point.
        So the line says how far out it is and which key closes it.

        Nothing is said inside the span, and nothing on a song with no
        points at all -- a single stored offset makes no claim to have been
        measured anywhere, so there is no edge to fall off.
        """
        covers = self._sync_map().covers()
        if covers is None:
            return ""
        first, last = covers
        if first <= self._playback_ms <= last:
            return ""
        if self._playback_ms < first:
            side, gap = "before", first - self._playback_ms
        else:
            side, gap = "past", self._playback_ms - last
        return (f"SYNC   {_gap_text(gap)} {side} the measured part "
                f"({_clock_text(first)}–{_clock_text(last)}) — nothing here "
                f"was readable, so the recording is extrapolated. "
                f"One Shift+S here pins it.")

    def _corrections_label(self) -> str:
        """How many corrections by ear this song carries, for the help page.

        Its own number rather than folded into the point count: a reader
        has to be able to tell what `Ctrl+S` would throw away from what it
        would replace.
        """
        fixes = self._mp3_corrections()
        if not fixes:
            return "none"
        return f"{len(fixes)} by ear"

    def _sync_map_words(self, sync) -> str:
        """Which measurement is under this song, for the run log.

        `SyncMap.made` decides how far a segment may bend and BOTH per-bar
        maps set it, so it can no longer say which one was used -- and the
        two are seven times apart in accuracy, measured against Songsterr's
        own map (tracked downbeats 12.5 ms, Songsterr's own points 80-92).
        A map stored before this was written down says so rather than
        guessing from the flag.
        """
        getter = getattr(self._config, "mp3_map_from", None)
        words = {
            "listen": "found by listening",
            "songsterr": "made (Songsterr's per-bar map)",
            "downbeats": "made (the recording's own tracked bar lines)",
        }
        named = words.get(getter(self._song_key) if getter else "", "")
        if named:
            return named
        return ("made (a per-bar map, which one was not recorded)"
                if sync.made else "found by listening")

    def _describe_sync(self, replaced: int = 0) -> None:
        """The two layers and what they add up to, kept on screen.

        Not a note that expires: the player spends minutes moving between
        points, and a message that is gone by then leaves them guessing which
        press the next one will be.

        The measured map and the corrections by ear are said APART, because
        they are fixed in different places: `Ctrl+S` measures the first again
        and `Shift+S` adds to the second, and a single count of "17 points"
        cannot say which of the two a player is looking at.
        """
        points = self._mp3_anchors()
        fixes = self._mp3_corrections()
        rates = self._sync_map().rates()
        lines: list[str] = []
        if points:
            # Where the points actually ARE. Beyond the outermost one the map
            # extrapolates, and a song whose points all sit in the first
            # minute is a song whose last four are a guess -- which the
            # panel has to say rather than leave to be discovered.
            lines.append(
                f"{len(points)} measured point(s)   "
                f"(measured {_clock_text(points[0][0])}"
                f"–{_clock_text(points[-1][0])} of "
                f"{_clock_text(self._timeline.duration_ms)})")
        if fixes:
            lines.append("by ear: " + "  ".join(
                f"{_clock_text(at)} {_offset_text(off)}"
                for at, off in fixes))
        if not lines:
            lines.append("nothing measured and nothing corrected yet")
        if rates:
            # Listed only while there are few of them. A measured map carries
            # 40 to 150 points, so one entry per gap is 149 figures across a
            # line that is centred when it overflows -- which cuts BOTH ends,
            # the fault the footer, the sync panel and the completion overlay
            # have each been fixed for once already. Past that, the range is
            # what a reader can act on: a song whose sections run -0.5 % to
            # +0.5 % is a band breathing, and one with a +11 % in it has a
            # point in the wrong place.
            spans = sorted((1 / rate - 1) * 100.0 for rate in rates)
            lines.append(
                f"{len(rates)} section(s): "
                + ("  ".join(f"{v:+.2f} %" for v in spans)
                   if len(spans) <= MAX_SECTIONS_SHOWN
                   else f"{spans[0]:+.2f} % to {spans[-1]:+.2f} %"))
        if fixes and not points and len(fixes) < 2:
            # With no map underneath, one correction is a constant and
            # nothing more -- the old "1 of 2" case, and still true there.
            lines.append("1 of 2 — now go somewhere else in the song, line "
                         "the recording up with Shift+N/M, Shift+S again")
        else:
            lines.append("Shift+S corrects here, Ctrl+Shift+S clears, "
                         "Ctrl+S measures again")
        if replaced:
            lines.append(f"replaced {replaced} correction(s) too close to "
                         f"agree with this one — the measured map is "
                         f"untouched")
        self._sync_lines = ["SYNC   " + lines[0]] + ["SYNC " + l
                                                     for l in lines[1:]]

    def _clear_sync_rate(self) -> None:
        """Back to the recording as it was made.

        The OFFSET goes too, which it did not until a song turned up whose
        whole sync was a hand-set nudge. Leaving it behind makes "clear"
        mean "clear most of it": the number that survives was dialled in
        against a map that no longer exists, and it is then the only thing
        placing the recording. This is what `_forget_sync_for_new_recording`
        already does for a file that changed, and it is the same question.
        It is also the one key that answers "how do I get rid of an offset
        I no longer want" without pressing Ctrl+M until it reaches zero.
        """
        self._sync_anchor = None
        self._sync_lines = []
        self._mp3_loaded_build = None
        for name, value in (("set_mp3_anchors_for", []),
                            ("set_mp3_offset_for", 0.0),
                            ("set_mp3_rate_for", 1.0)):
            setter = getattr(self._config, name, None)
            if setter is not None:
                setter(self._song_key, value)
        self._config.save()
        self._say("Recording sync cleared — measured points, corrections, "
                  "rate and offset")

    def _set_mp3_offset(self, offset_ms: float) -> None:
        """Store the recording's offset and move the recording to match."""
        new = max(-MAX_MP3_OFFSET_MS, min(MAX_MP3_OFFSET_MS, offset_ms))
        setter = getattr(self._config, "set_mp3_offset_for", None)
        if setter is None or not self._song_key:
            return
        setter(self._song_key, new)
        self._config.save()
        # Whatever the note said, the number is the news now.
        self._clear_mp3_note()
        if self._mp3_player is not None and self._mp3_plays():
            self._mp3_player.seek(self._mp3_ms(self._playback_ms))

    def _adjust_mp3_offset(self, delta_ms: float) -> None:
        """Shift the recording against the notes (Shift+N earlier, Shift+M later).

        Its own offset, not the MIDI one: an MP3 decoder emits encoder padding
        before the music and how much depends on the encoder that made the
        file, so nothing about the MIDI backing predicts it.

        On a paused song this only stores the number. Moving the recording
        would mean starting it, and a recording playing under a frozen picture
        tells the player nothing about whether the two line up -- which is the
        one question the key exists to answer. The value is dialled in while
        the song runs, and the HUD shows it either way.
        """
        if not self._song_key:
            return
        self._set_mp3_offset(self._mp3_offset() + delta_ms)

    def _mp3_hud_text(self) -> str:
        """What the HUD says about the recording, or "" when there is nothing."""
        if self._mp3_player is not None and self._mp3_player.error:
            # A failure while playing outranks whatever was said when the file
            # was chosen -- that message is now stale news.
            return f"Audio: {self._mp3_player.error}"
        if self._mp3_note:
            return self._mp3_note
        if self._mp3_player is None:
            # Not nothing. A song with no recording showed no line at all, so
            # the key that assigns one was invisible and U looked as though it
            # had been removed -- which is what the player reported. A feature
            # that silently does nothing cannot be told from a broken one.
            return "Audio: no backing track — Shift+U to pick one"
        name = Path(self._mp3_path()).name
        if self._mp3_muted:
            return f"Audio: off (U) — {name}"
        if self._mp3_is_stuck():
            return (f"Audio: not following the song — this file cannot be "
                    f"seeked into; try OGG or WAV — {name}")
        if self._mp3_stretch_matches(self._mp3_stretch_failed,
                                     self._mp3_build_tempo()):
            return f"Audio: {self._mp3_stretch_failed[2]} — {name}"
        if not self._mp3_source_fits():
            # Two different reasons for the same wait, and a line saying
            # "fitting to 100 % speed" would name neither.
            if abs(self._tempo_factor - 1.0) < 1e-6:
                what = "to this tuning"
            else:
                what = f"to {int(self._tempo_factor * 100)} % speed"
            return (f"Audio: fitting {what} "
                    f"— {self._mp3_stretch_progress:.0%} — {name}")
        # No rate here. It used to print the first sync segment's rate and
        # offer Shift+S, which was two lies in eight characters: the rate is
        # a CONSEQUENCE of the stored points rather than something that key
        # sets, and nothing is built from it any more -- the correction warps
        # the tab. A number that moves and changes nothing is worse than no
        # number. What the points cover is in the sync panel, where it can
        # say which stretch was measured.
        speed = ("  [sync point 1 set — line up near the end, Shift+S] "
                 if self._sync_anchor is not None else "")
        return (f"Audio: {_offset_text(self._mp3_offset())}{speed} "
                f"(Shift+N/M ±10ms, Ctrl ±1s, Ctrl+Shift ±10s) — {name}")

    def _midi_all(self) -> list:
        """Both MIDI players, in the order they were made.

        Everything that moves the song -- a seek, a pause, a loop turn, a
        tempo change -- has to reach BOTH or they drift apart, and a guide
        that is a bar out is worse than no guide. Going through one list is
        what stops a new transport call being added to only one of them.
        """
        return [p for p in (self._midi_player, self._guide_player) if p is not None]

    def _init_guide_player(self, guide_track: BackingTrack) -> None:
        """The written part of the track being played, as something to hear."""
        try:
            player = MidiPlayer(guide_track, role="guide")
            if player.open():
                player.set_muted(self._guide_muted)
                self._guide_player = player
            else:
                player.close()
        except Exception as exc:
            print(f"Guide track unavailable: {exc}")

    def _toggle_guide_track(self) -> None:
        """Hear the part you are meant to play, or stop hearing it (B)."""
        if self._guide_player is None:
            return
        self._guide_muted = not self._guide_muted
        self._guide_player.set_muted(self._guide_muted)
        self._config.guide_track_enabled = not self._guide_muted
        self._config.save()
        # It is seeked rather than simply unmuted: the cursor advanced while
        # it was silent, so unmuting alone would carry on from wherever the
        # song happens to be -- which is right -- but a mute leaves notes
        # hanging, and pause() is how they are let go.
        if self._guide_muted:
            self._guide_player.pause()
        else:
            self._guide_player.seek(self._backing_ms(self._playback_ms))

    def _init_midi_player(self, backing_track: BackingTrack) -> None:
        """Create and open MidiPlayer. Silently continues if MIDI unavailable."""
        try:
            player = MidiPlayer(backing_track)
            if player.open():
                player.set_muted(self._backing_muted)
                self._midi_player = player
            else:
                player.close()
        except Exception as e:
            print(f"MIDI player init failed: {e}")

    def _toggle_backing(self) -> None:
        """Hear the rest of the band, or stop hearing it (Shift+B)."""
        if self._midi_player is None:
            return
        self._backing_muted = not self._backing_muted
        self._midi_player.set_muted(self._backing_muted)
