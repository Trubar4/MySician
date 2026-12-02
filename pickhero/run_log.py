"""The run log: one line per strike, and the header that explains a run.

**A percentage cannot be debugged**, which is why this file exists at all.
A run that scored 34.6 % in the app scored 97.4 % through the identical
detector and matcher over the same recording offline, and nothing on screen
could say which of the two dozen steps in between lost the notes.

It lived in `ui/scrolling.py` for a long time, 412 lines inside the class
that also draws three views, the HUD, the footer and the help page -- so the
file every diagnosis in this project depends on was buried in the drawing
code. It is a module now. Nothing about what it WRITES changed in the move:
the format is read back by `tools/coach.py` and by
`sweep_onset_threshold.py --run-log`, which treats a run log as a tab, and
both read the header by NAME rather than by column order.

`screen` is the source of truth and is read, never written. The screen keeps
its own `_write_run_log(fh)` as the seam, because a run log is written ABOUT
a screen and every caller and test already says so that way.
"""

from __future__ import annotations

import bisect

from pickhero.audio import midi_playback, output
from pickhero.level import ROOM_SAMPLES
from pickhero.matcher import MatchType

#: How many of a run's audio anchors the log spells out. A song with a held
#: arrow key takes one per seek and a hundred of them are a wall of text; the
#: last twenty are the ones near whatever the log is being read about, and the
#: count and the worst move are printed whole.
MAX_LOGGED_ANCHORS = 20


def write(fh, screen) -> None:
    """The body of the run log. Split out so a test can read it back."""
    # Imported here and not at the top: `scrolling` imports this module, so
    # the cycle can only be closed at call time. One name the playing screen
    # owns: the engraver probe, which `tools/doctor.py` also imports from
    # there.
    from pickhero.ui.scrolling import _engraver_state
    matcher = screen._matcher
    stats = matcher.get_statistics()
    capture = screen._audio_capture
    ac = screen._config.audio
    fh.write("# MySician run log\n")
    # WHICH BUILD wrote this. Three fixes in a row came back as "does
    # nothing" while their code was in the tree and under test, and each
    # was an older EXE -- without this line "is it fixed" and "did it
    # reach the machine" are the same question with no way to tell them
    # apart.
    from pickhero.build_info import build_stamp
    fh.write(f"build\t{build_stamp()}\n")
    fh.write(f"song\t{screen._song_key}\n")
    fh.write(f"notes_written\t{len(screen._timeline.notes)}\n")
    # How far the run actually got. D can be pressed at any moment, and a
    # log stopped a third of the way in has two thirds of its notes still
    # PENDING -- which reads as a catastrophic score to anybody who
    # divides hits by notes_written. A number is only readable next to
    # what it is a number of.
    pending = sum(1 for note in screen._timeline.notes
                  if matcher.get_note_state(note) is MatchType.PENDING)
    fh.write(f"notes_reached\t{len(screen._timeline.notes) - pending}\n")
    fh.write(f"notes_not_reached\t{pending}\n")
    fh.write(f"reached_ms\t{screen._playback_ms:.0f}\n")
    fh.write(f"song_ms\t{screen._timeline.duration_ms:.0f}\n")
    fh.write(f"played_to_the_end\t{bool(screen._song_completed)}\n")
    # Only where there is something to say. A tab read whole is the
    # ordinary case, so a line reading 0 on almost every run is the
    # wallpaper the HUD was cut down to remove -- and the reason goes
    # beside the count, because the count alone sends the next report
    # back here knowing no more than the first one did.
    meta = screen._timeline.metadata
    if meta.unreadable_notes or meta.unreadable_reasons:
        # Either, not the count: a reason that is not about a note --
        # a repeat this reader does not read, a bar that does not fill
        # its signature -- would otherwise never reach the log that
        # gets sent.
        fh.write(f"unreadable_notes\t{meta.unreadable_notes}"
                 f"\t{'; '.join(meta.unreadable_reasons)}\n")
    if screen._loop_enabled and screen._loop_start_ms is not None:
        fh.write(f"loop\t{screen._loop_start_ms:.0f}-"
                 f"{'' if screen._loop_end_ms is None else f'{screen._loop_end_ms:.0f}'}"
                 f" ms (the same bars were played over and over)\n")
    fh.write(f"tempo_percent\t{int(screen._tempo_factor * 100)}\n")
    if len(screen._tempo_spans) > 1:
        # Which stretch of the song ran at which speed. `tempo_percent`
        # above is the speed at the END, and on a run that changed it
        # that number describes one half and is read as describing both.
        fh.write("tempo_sections\t" + "   ".join(
            f"{at / 1000:.0f}s:{int(round(f * 100))}%"
            for at, f in screen._tempo_spans) + "\n")
    fh.write(f"hit_window_ms\t{screen._config.timing_window_ms:.0f}\n")
    fh.write(f"sync_offset_ms\t{screen._config.audio_latency_offset_ms:.0f}\n")
    fh.write(f"audio_offset_ms\t{matcher.audio_offset_ms:.1f}\n")
    fh.write(f"late_window_ms\t{matcher.late_window_ms:.0f}\n")
    _strike_delay(fh, screen, matcher)
    fh.write(f"audio_anchor_ms\t{screen._audio_anchor_ms:.1f}\n")
    fh.write(f"audio_anchor_song_ms\t{screen._audio_anchor_song_ms:.1f}\n")
    # Every anchor this run took, and how far each one moved the offset.
    # The offset that matters is the one in force when a strike arrives,
    # and a run with 112 seeks used a different one in every block: the
    # single value printed above cannot say that, and a whole session
    # went on reconstructing it by hand from the strike table.
    if screen._anchor_moves:
        # The first anchor of a run moves the offset from nothing, which
        # is not a move; the worst is over the ones that re-set a value
        # already in use.
        moved = [abs(d) for _, _, d in screen._anchor_moves[1:]]
        worst = f"\tworst move {max(moved):.0f} ms" if moved else ""
        fh.write(f"audio_anchors\t{len(screen._anchor_moves)}{worst}\n")
        shown = screen._anchor_moves[-MAX_LOGGED_ANCHORS:]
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
    if screen._audio_clock_heard_ms > 1000.0:
        ratio = screen._audio_clock_song_ms / screen._audio_clock_heard_ms
        # Beside how much of the run it was measured over, and how many
        # frames were thrown out for spanning a gap. A ratio built from
        # four frames is not a reading, and a run with thousands of gaps
        # is a run where something kept stopping the song clock.
        fh.write(f"audio_clock_ratio\t{ratio:.4f}\t"
                 f"({(ratio - 1.0) * 1000:+.1f} ms per second"
                 f" over {screen._audio_clock_song_ms / 1000:.0f} s"
                 f" measured, {screen._audio_clock_gaps} frame(s) skipped"
                 f" as gaps)\n")
    # The slack the WORST ERROR was really compared against, which is the
    # effective one and not the constant: on a device that hands over 14.7 ms
    # at once the pull slack is 29 ms, and this line printed 25 -- two readers
    # of one answer, disagreeing with the `input_delivery` line two above it.
    # A number is only readable beside the threshold that decided about it.
    fh.write(f"audio_clock_pulled_ms\t{screen._audio_clock_pulled_ms:.0f}\t"
             f"worst error {screen._audio_clock_worst_ms:.0f} ms"
             f" (slack {screen._audio_clock_slacks()[1]:.0f})\n")
    fh.write(f"sample_rate\t{getattr(capture, '_sample_rate', ac.sample_rate)}\n")
    describe = getattr(capture, "describe_device", None)
    fh.write(f"input_device\t{describe() if describe else '(unknown)'}\n")
    # How much audio that device hands over at once, beside what it was
    # ASKED for -- its own line, for the reason `output_device_rate` is:
    # which device and how it delivers are two questions, fixed in two
    # places, and said as one sentence neither is readable. The app asks
    # for 512 samples (11.6 ms) and on one machine was handed nine blocks
    # at a time, which is what made `audio_clock_ratio` unreadable and the
    # pull chase its own quantisation. The slacks derived from it are here
    # too: a tolerance that moves with the device cannot be looked up.
    asked = getattr(capture, "latency_asked", "") or "(not asked)"
    used = getattr(capture, "latency_used", "") or "(unknown)"
    gap_slack, pull_slack = screen._audio_clock_slacks()
    fh.write(f"input_delivery\t{getattr(capture, 'delivery_ms', 0.0):.1f} ms"
             f" at once\tlatency {used}"
             + (f" (asked {asked})" if used != asked else "")
             + f", gap slack {gap_slack:.0f} ms,"
             f" pull slack {pull_slack:.0f} ms\n")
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
             f"\t{'auto' if screen._auto_gate else 'von Hand'}\n")
    # The input level, in the same units the HUD shows (RMS of one hop).
    # A weak input does not lose strikes, it corrupts their PITCH -- which
    # looks exactly like bad playing from the score alone. Measured on the
    # player's own take: the loudest hop above -38 dB reads 91-96 %, at
    # -44 dB it is 83 %, at -50 dB 52 %. So these three numbers settle in
    # one reading what would otherwise be a round trip of guessing.
    report = screen._level_report()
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
                     f" {screen._room_seen} not playing)\n")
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
    fh.write(f"calibrated\t{bool(getattr(screen._config, 'calibration', None))}\n")
    fh.write(f"chord_verify\t{getattr(screen._config, 'chord_verify', True)}\n")
    fh.write(f"bend_check\t{getattr(screen._config, 'bend_check', True)}\n")
    fh.write(f"chord_partial_credit\t{screen._chord_partial_credit}\n")
    fh.write(f"max_fret\t{screen._config.max_fret}\n")
    fh.write(f"active_strings\t{screen._config.active_strings}\n")
    fh.write(f"wait_mode\t{screen._wait_mode}\n")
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
    per_onset = Counter(n.timestamp_ms for n in screen._timeline.notes)
    sizes: dict[int, list[int]] = {}
    for note in screen._timeline.notes:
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
    # How many strikes were stamped from their OWN attack rather than from
    # the hop aubio's onset fired on. That hop is one hop after a strum and
    # three or four after a single note, so the two were stamped 24-34 ms
    # apart with nothing in the playing to say so. Where the attack cannot
    # be read the stamp keeps the onset hop, which is where a single note
    # already sat -- so an abstention costs a single note nothing and only
    # matters for a strum. A share that collapses is the one thing that
    # would quietly bring the old bias back.
    stamped = getattr(capture, "stamps_corrected", 0)
    kept = getattr(capture, "stamps_uncorrected", 0)
    fh.write(f"stamps_from_the_attack\t{stamped} of {stamped + kept}"
             + (f" ({100.0 * stamped / (stamped + kept):.0f} %)"
                if stamped + kept else "") + "\n")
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
    player = screen._mp3_player
    if player is not None:
        fh.write(f"mp3_worst_drift_ms\t{player.worst_drift_ms:.0f}\n")
        fh.write(f"mp3_resyncs\t{player.resyncs}\n")
        fh.write(f"mp3_worst_seek_ms\t"
                 f"{getattr(player, 'worst_seek_ms', 0.0):.0f}\n")
        fh.write(f"mp3_time_scale\t{player.time_scale:.3f}\n")
    anchors = screen._mp3_anchors()
    sync = screen._sync_map()
    # WHERE they came from, beside how many there are. It decides how
    # far one segment may bend (`syncmap.MADE_MIN_RATE`), so two logs
    # with the same point count can follow the recording very
    # differently -- and nothing else in the log could say which.
    fh.write(f"mp3_sync_points\t{len(anchors)}\t"
             + _sync_map_words(screen, sync) + "\t"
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
            1.0, screen._timeline.duration_ms)
        fh.write(f"mp3_sync_covers\t{anchors[0][0] / 1000:.0f}"
                 f"-{anchors[-1][0] / 1000:.0f}s of "
                 f"{screen._timeline.duration_ms / 1000:.0f}s"
                 f"\t{covered:.0f}%\n")
    # What the player corrected BY EAR, apart from what was measured.
    # The two are fixed in different places -- Ctrl+S measures the first
    # again and Shift+S adds to the second -- so a single count cannot
    # say which of them a reading of this log is about.
    fixes = screen._mp3_corrections()
    fh.write(f"mp3_corrections\t{len(fixes)}\t"
             + " ".join(f"{at / 1000:.0f}s:{off:+.0f}ms"
                        for at, off in fixes) + "\n")
    # A stretch of the tab written in another key. Not a sync fault and
    # no map can repair it, which is why it is said rather than fitted --
    # and why a log that carries it saves the session this cost by hand.
    if screen._key_gaps:
        fh.write("key_gaps\t" + str(len(screen._key_gaps)) + "\t"
                 + " ".join(f"{g.from_s:.0f}-{g.to_s:.0f}s:"
                            f"{g.semitones:+d}" for g in screen._key_gaps)
                 + "\n")
    fh.write(f"mp3_worst_pull_ms\t{screen._worst_sync_pull_ms:.0f}\n")
    fh.write(f"mp3_snaps\t{screen._mp3_snaps}\n")
    fh.write(f"mp3_leads\t{'yes' if screen._mp3_led else 'no'}\n")
    # Which engine built the copy that is playing, and the setting beside it
    # where they differ -- an engine that is set and not installed falls back
    # to WSOLA, and a log naming only one of the two cannot say which of
    # those happened. Nothing is built at full speed and the written tuning,
    # so "original" is a third state rather than a missing answer.
    engine = screen._stretch_engine()
    wanted = getattr(screen._config, "stretch_engine", engine)
    built = (screen._mp3_loaded_engine
             if screen._mp3_loaded_build is not None
             and abs(screen._mp3_loaded_build - 1.0) > 1e-6
             else "original (nothing built)")
    fh.write(f"mp3_stretch_engine\t{built}"
             + (f"\tset to {wanted}" if wanted != engine else "") + "\n")
    if screen._mp3_not_advancing:
        fh.write("mp3_not_advancing\tyes\tthe recording's own position "
                 "stopped moving, so it was not allowed to lead\n")
    # A recording SHORTER than the tab stops while the song runs on, and
    # from the inside that is a backing track that broke. The tab is as
    # long as it is WRITTEN, so an outro the guitar sits out can leave
    # seconds of song after the last of the music -- which is also the
    # state that used to snap the picture back to the beginning.
    if screen._mp3_player is not None and screen._mp3_player.ended:
        fh.write(f"mp3_ran_out\tyes\tthe recording ended before the "
                 f"tab did ({screen._timeline.duration_ms / 1000:.0f}s "
                 f"written)\n")
    fh.write(f"seeks\t{screen._seeks}\n")
    # How often the pause rewind gave onsets back. A run with many
    # of them replayed that much of itself, so the score is the best
    # of several attempts at those stretches -- the same cost
    # `forget_from` already names, and a number is the only way to
    # see how much of it a run actually paid.
    fh.write(f"pause_rewinds\t{screen._pause_rewinds}\n")
    screen._frame_line(fh)
    screen._interval_line(fh)
    # Which pacing this reading came from. Two logs that differ in the
    # one thing being tested are worth nothing if neither says which was
    # which -- and this session has already lost a day to exactly that.
    fh.write(f"vsync\t{screen._config.display.vsync_outcome}\n")
    fh.write("pacing\t"
             f"{'steady' if screen._config.display.steady_pace else 'system timer'}\n")
    if screen._clock_real_ms > 0:
        ratio = screen._clock_song_ms / screen._clock_real_ms
        fh.write(f"clock_real_s\t{screen._clock_real_ms / 1000:.1f}\n")
        fh.write(f"clock_song_s\t{screen._clock_song_ms / 1000:.1f}\n")
        fh.write(f"clock_ratio\t{ratio:.4f}\n")
        fh.write(f"clock_lost_ms\t"
                 f"{screen._clock_real_ms - screen._clock_song_ms:.0f}\n")
        fh.write(f"clock_stalls\t{screen._clock_stalls}\n")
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
    starts = [m.start_ms for m in screen._timeline.measures]
    written_at: dict[int, int] = {}
    for note in screen._timeline.notes:
        key = int(round(note.timestamp_ms))
        written_at[key] = written_at.get(key, 0) + 1
    fh.write("\n# every written note and how it ended up\n")
    fh.write("note_ms\tbar\tstring\tfret\tmidi\ttech\tchord\tverdict\n")
    for note in sorted(screen._timeline.notes,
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


def _strike_delay(fh, screen, matcher) -> None:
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
    budget = screen._config.timing_window_ms + matcher.late_window_ms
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


def _sync_map_words(screen, sync) -> str:
    """Which measurement is under this song, for the run log.

    `SyncMap.made` decides how far a segment may bend and BOTH per-bar
    maps set it, so it can no longer say which one was used -- and the
    two are seven times apart in accuracy, measured against Songsterr's
    own map (tracked downbeats 12.5 ms, Songsterr's own points 80-92).
    A map stored before this was written down says so rather than
    guessing from the flag.
    """
    getter = getattr(screen._config, "mp3_map_from", None)
    words = {
        "listen": "found by listening",
        "songsterr": "made (Songsterr's per-bar map)",
        "downbeats": "made (the recording's own tracked bar lines)",
    }
    named = words.get(getter(screen._song_key) if getter else "", "")
    if named:
        return named
    return ("made (a per-bar map, which one was not recorded)"
            if sync.made else "found by listening")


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
