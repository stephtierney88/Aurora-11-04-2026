"""Display-only cues for a single, explicitly launched local stdin session.

The caller supplies bounded UTF-8 JSON lines. No provider, command interpreter,
desktop control, account data, network listener or installation-wide inbox.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import heapq
import json
import math
import time

from aurora_avatar_markup import CueMailbox, validate_hold
from aurora_buddy_speech import SpeechMailbox, parse_say

MAX_PENDING = 16
MAX_DELAY_MS = 5000
EXTENDED_DELAY_MS = 20000
MAX_LINE = 104000
MAX_LATE = 1.0


@dataclass(order=True, frozen=True)
class ScheduledCue:
    due: float
    order: int
    channel: str = field(compare=False)
    args: tuple = field(compare=False, repr=False)
    received: float = field(compare=False)
    hold_ms: int | None = field(compare=False, default=None)


def parse_offer(row, *, continuous=False, surface="practice"):
    """The same cue parsers as Aurora. Timing is a relative offset within one batch."""
    if type(row) is not dict:
        raise ValueError("Use an object for each cue.")
    delay = row.get("after_ms", 0)
    limit = EXTENDED_DELAY_MS if continuous and "visual" in row else MAX_DELAY_MS
    if type(delay) is not int or not 0 <= delay <= limit:
        raise ValueError(f"Use a delay of 0 to {limit} milliseconds.")
    keys = set(row) - {"after_ms"}
    if keys-{"surface","hold_ms"} == {"id", "visual"} and type(row["visual"]) is list:
        if row.get("surface",surface)!=surface:
            raise ValueError("The projection changed. Check status before sending a new cue.")
        raw = [row["id"], *row["visual"]]
        if len(raw)>2 and raw[1] in ("shape", "revise") and type(raw[-1]) is dict:
            raw[-1] = json.dumps(raw[-1], allow_nan=False)
        key, action, values = CueMailbox.parse(raw)
        if "hold_ms" in row:
            if not continuous:
                raise ValueError("Long playback requires --continuous at launch.")
            validate_hold(action,values,row["hold_ms"])
        elif action == "move" and values[0] == "route" and values[-1] > 4200:
            raise ValueError("Use a longer visual hold for a route over 4200 ms.")
        return delay, "visual", (key, action, *values), row.get("hold_ms")
    if "id" in keys and keys <= {"id", "text", "emote"}:
        body = {k: row[k] for k in ("text", "emote") if k in row}
        return delay, "speech", parse_say([row["id"], json.dumps(body, allow_nan=False)]), None
    raise ValueError("Use an ID and either visual arguments or text and an optional emote.")


class DirectLink:
    """One controller. Retain reservations for skipped cues so late retries cannot replay them."""
    def __init__(self, buddy, board, *, clock=time.monotonic, wall=time.time):
        self.buddy = buddy
        self.board = board
        self.clock, self.wall = clock, wall
        self.visual = CueMailbox(clock=wall)
        self.speech = SpeechMailbox(clock=wall)
        self.pending = []
        self._reserved = {"visual": {}, "speech": {}}
        self._serial = 0
        self.closed = False
        self.generation = 0
        self.surface = "practice"
        self._viewport = (1280,720)
        self.dropped = 0
        self.delivered = 0

    @property
    def viewport(self):
        return self._viewport

    @viewport.setter
    def viewport(self, size):
        size = tuple(size)
        if size != self._viewport:
            self.board.release_targets("Viewport changed. Select the target again.")
            self._viewport = size
        # A new cue may arrive after a resize but before the next paint.
        if len(size) == 2 and all(0 < edge < math.inf for edge in size):
            self.board.motion.viewport = size

    def snapshot(self):
        return {"visual_cues": self.visual.snapshot(), "buddy_cues": self.speech.snapshot()}

    def arm(self):
        if self.closed:
            raise ValueError("Link closed.")
        self.disarm()
        self.buddy.arm(self.speech.snapshot())
        self.board.arm(self.visual.snapshot())

    def disarm(self):
        self.generation += 1
        self.dropped += len(self.pending)
        self.pending.clear()
        self.board.disarm()
        self.buddy.disarm()

    def change_surface(self, projected):
        """Called by the operator's pad. No old practice target may reach the desktop."""
        surface = "primary" if projected else "practice"
        if self.surface==surface:
            return
        self.surface = surface
        self.generation += 1
        speech = [item for item in self.pending if item.channel=="speech"]
        self.dropped += len(self.pending)-len(speech)
        self.pending = speech
        heapq.heapify(self.pending)
        if projected and self.board.listening and not self.closed:
            self.board.arm(self.visual.snapshot())
        else:
            self.board.disarm()

    def close(self):
        if not self.closed:
            self.disarm()
            self.closed = True

    def submit(self, request, *, received=None, generation=None):
        """Validate the entire batch before reservation. Evaluate each cue again at delivery."""
        if self.closed or not self.buddy.epoch:
            raise ValueError("Link paused. Only the operator can resume it.")
        if generation is not None and generation!=self.generation:
            raise ValueError("The operator changed the link.")
        if type(request) is not dict:
            raise ValueError("Use a JSON object.")
        entries = request["cues"] if set(request)=={"cues"} else [request]
        if type(entries) is not list or not 1 <= len(entries) <= MAX_PENDING:
            raise ValueError("Supply 1 to 16 cues.")
        now = self.clock()
        stamp = self.wall() if received is None else received
        age = self.wall()-stamp
        if not math.isfinite(age) or not 0 <= age < MAX_LATE:
            raise ValueError("Offer expired before admission.")
        reservations = {"visual": {}, "speech": {}}
        planned, result = [], []
        for entry in entries:
            delay, channel, args, hold = parse_offer(entry, continuous=self.board.continuous,
                                                     surface=self.surface)
            key, action, *values = args
            box = self.speech if channel=="speech" else self.visual
            identity = delay, action, box._identity(tuple(values)), hold
            used = self._reserved[channel]
            if key in reservations[channel]:
                raise ValueError("Use each cue ID once per channel in a batch.")
            duplicate = key in used
            if duplicate and used[key]!=identity:
                raise ValueError("Cue ID already used with different contents or timing.")
            if not duplicate:
                if channel=="visual" and not self.board.listening:
                    raise ValueError("Enable visual cues on the pad first.")
                planned.append((now - age + delay/1000., channel, args, hold))
            reservations[channel][key] = identity
            result.append(dict(id=key, channel=channel, decision="duplicate" if duplicate else "scheduled"))
        if len(self.pending)+len(planned)>MAX_PENDING:
            raise ValueError("Wait for the earlier gestures. Nothing scheduled.")
        for channel, items in reservations.items():
            if len(self._reserved[channel].keys() | items.keys())>2048:
                raise ValueError("Cue ID limit reached. End this session.")
        for channel, items in reservations.items():
            self._reserved[channel].update(items)
        for due, channel, args, hold in planned:
            self._serial += 1
            heapq.heappush(self.pending, ScheduledCue(due,self._serial,channel,args,stamp,hold))
        return result

    def _take_speech(self, key):
        for item in self.pending:
            if item.channel == "speech" and item.args[0] == key:
                self.pending.remove(item)
                heapq.heapify(self.pending)
                return item
        return None

    def cancel_speech(self, key):
        """Retire only the named pending caption. Its reservation remains consumed."""
        if self._take_speech(key) is not None:
            self.dropped += 1

    def advance(self, *, defer_speech=None):
        """Run only timely cues, and never resume pending work across a local takeover."""
        if defer_speech is not None:
            # Live Ink must finish committing the editable mark and checking its
            # target before starting a caption, even when its clock just crossed due.
            held = self._take_speech(defer_speech)
            generation = self.generation
            try:
                return self._advance_due()
            finally:
                if held is not None:
                    if generation == self.generation and not self.closed:
                        heapq.heappush(self.pending, held)
                    else:
                        self.dropped += 1
        return self._advance_due()

    def _advance_due(self):
        result = []
        while self.pending and self.pending[0].due<=self.clock():
            item = heapq.heappop(self.pending)
            visual = item.channel=="visual"
            decision = "skipped"
            if self.clock()-item.due>=MAX_LATE:
                decision = "late"
            elif (self.closed or not self.buddy.epoch or
                  item.received <= (self.board._cutoff if visual else self.buddy.cutoff) or
                  visual and (not self.board.listening or self.board.dragging)):
                decision = "interrupted"
            elif visual:
                offered = self.visual.offer(item.args)
                if not offered["duplicate"] and self.board.consume(self.visual.snapshot(),hold_ms=item.hold_ms):
                    decision = "accepted"
            else:
                offered = self.speech.offer(item.args)
                if not offered["duplicate"]:
                    self.buddy.receive(self.speech.snapshot())
                    decision = self.buddy.events[-1][2]
            if decision in ("accepted", "queued", "started"):
                self.delivered += 1
            else:
                self.dropped += 1
            result.append(dict(id=item.args[0],channel=item.channel,decision=decision))
        return result

    def bind_target(self, reference, binding):
        """Only an in-process source can attach to an already admitted shape."""
        if self.closed or not self.buddy.epoch:
            raise ValueError("Link paused.")
        self.board.bind_target(reference, binding, surface=self.surface, viewport=self.viewport)

    def status(self):
        targets, arrows = self.board.tracked_layouts(self.viewport)
        watch, move = self.board.motion.watch, self.board.motion.move
        return dict(source="codex-stdio", listening=bool(self.buddy.epoch) and not self.closed,
                    targets=targets,
                    surface=self.surface,continuous=self.board.continuous,
                    viewport=self.viewport, smart_arrows=arrows,
                    visual=self.board.listening, character=self.board.character,
                    voice_enabled=self.buddy.voice.enabled, reduced_motion=self.board.reduced,
                    pending=len(self.pending), delivered=self.delivered, dropped=self.dropped,
                    revisions={m.cue_id:m.revision for m in self.board.suggestions},
                    watching=(watch.target.name or watch.target.point) if watch else None,
                    movement=move.kind if move else None, target_notice=self.board.target_notice,
                    speech_started=self.buddy.accepted, speech_waiting=len(self.buddy.waiting),
                    display_confirmed=False, audio_confirmed=False)


def read_requests(stream):
    """Split raw byte chunks without blocking a Tk callback or holding a buffered IO lock."""
    from aurora_buddy_speech import read_object
    pending = bytearray()
    for _ in range(4096):
        while b"\n" not in pending:
            chunk = stream.read(4096)
            if not chunk:
                if pending:
                    raise ValueError("Incomplete final request.")
                return
            pending.extend(chunk)
            if len(pending)>MAX_LINE and b"\n" not in pending[:MAX_LINE]:
                raise ValueError("Direct cue line is too long.")
        line, _, pending = pending.partition(b"\n")
        if len(line)+1>MAX_LINE:
            raise ValueError("Direct cue line is too long.")
        yield read_object(line.decode("utf-8"),limit=MAX_LINE)
    raise ValueError("Direct session line limit reached.")


class Stdio:
    """Private to this child. Only the Tk thread consumes input or mutates the session."""
    def __init__(self, source, sink, link):
        from queue import Queue
        from threading import Event, Thread
        self.source, self.sink = source, sink
        self.link = link
        self.incoming = Queue(maxsize=8)
        self.outgoing = Queue(maxsize=32)
        self.halt = Event()
        self.reason = "closed"
        # A blocking read on an idle console cannot be cancelled portably. The
        # direct CLI owns both raw handles until this dedicated process exits.
        self.reader = Thread(target=self._read, name="Buddy direct input", daemon=True)
        self.writer = Thread(target=self._write, name="Buddy direct replies", daemon=True)

    def start(self):
        self.writer.start()
        self.reader.start()

    def _stop(self, reason):
        self.reason = reason
        self.halt.set()

    def _read(self):
        from queue import Full
        try:
            for request in read_requests(self.source):
                if self.halt.is_set():
                    return
                if set(request)=={"stop"} and request["stop"] is True:
                    self._stop("stopped")
                    return
                self.incoming.put_nowait((self.link.wall(),self.link.generation,request))
            self._stop("end of input")
        except Full:
            self._stop("input backlog")
        except (ValueError, OSError, RecursionError):
            self._stop("invalid input")
        finally:
            self.halt.set()

    def _write(self):
        try:
            while True:
                data = self.outgoing.get()
                if data is None:
                    return
                while data:
                    n = self.sink.write(data)
                    if not n:
                        raise OSError("Output unavailable")
                    data = data[n:]
        except (OSError, ValueError):
            self._stop("output lost")

    def reply(self, event, **fields):
        from queue import Full
        packet = dict(event=event, **fields)
        try:
            self.outgoing.put_nowait((json.dumps(packet, separators=(",",":"),allow_nan=False)+"\n").encode("ascii"))
        except Full:
            self._stop("output backlog")

    def close(self):
        from queue import Full
        self.halt.set()
        if self.writer.is_alive():
            try:self.outgoing.put(None,timeout=.1)
            except Full:pass
            self.writer.join(timeout=.4)
        if self.reader.is_alive():
            self.reader.join(timeout=.05)
