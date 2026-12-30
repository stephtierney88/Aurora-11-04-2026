"""Local Little Buddy cue desk for a supervised browser demonstration.

Only explicit caller events can advance it. No external app, account, audio or
capture privileges live here. A recorder provides its own start/stop handshake.
"""

from __future__ import annotations

from PIL import Image, ImageDraw

from aurora_avatar_markup import CueMailbox, MarkupBoard
from aurora_buddy_harbor import Harbor, SIZE, star, wrap
from aurora_buddy_lesson import AMBER, AQUA, BLUE, BOLD, DIM, INK, MONO, WHITE, font
from aurora_buddy_lesson_controls import mmss
from aurora_buddy_playback import require
from aurora_buddy_speech import Bubble, Reading, SpeechMailbox

SPAN = 180000
HOLD = 10500
# The strings are authored cues. Browser text never enters the action parser.
# Source links and the precise recording boundary are in aurora_buddy_browser_show.md.
FACTS = (
    (
        "OpenAI",
        "2015",
        "The first post",
        "OpenAI introduced itself on December 11, 2015.\n\nChatGPT arrived almost seven years later.",
    ),
    (
        "Whisper",
        "680,000",
        "Hours of audio",
        "Whisper learned from 680,000 hours of multilingual, multitask audio.\n\nThat’s over 77 years of nonstop listening!",
    ),
    (
        "ChatGPT",
        "Nov 30",
        "2022",
        "ChatGPT launched as a research preview in 2022.\n\nIts conversation format lets you ask follow-up questions.",
    ),
    (
        "Self-play",
        "180 years",
        "In one day",
        "OpenAI Five trained by playing against itself.\n\nIn 2018, it could play 180 years of games in a day.",
    ),
    (
        "CLIP",
        "Images",
        "Meet language",
        "What links a photo with a description?\n\nCLIP learned by matching images with text.",
    ),
    (
        "Coding",
        "Codex",
        "From words to code",
        "OpenAI introduced Codex in 2021.\n\nIt translated instructions in everyday language into code.",
    ),
    (
        "DALL·E",
        "Jan 5",
        "2021",
        "DALL·E and CLIP were introduced on the very same day.\n\nOne drew from words. The other connected words to pictures.",
    ),
    (
        "GPT-4",
        "Two",
        "Kinds of input",
        "In March 2023, OpenAI introduced GPT-4.\n\nIt could take images and text as input and reply in text.",
    ),
    (
        "Feedback",
        "Which?",
        "A human choice",
        "In a 2020 study, people compared summaries.\n\nTheir preferences helped train a model to make better summaries.",
    ),
    (
        "Teamwork",
        "Five",
        "Networks in a team",
        "OpenAI Five paired five neural networks as teammates.\n\nIn 2018 the team was already beating amateur human teams.",
    ),
    (
        "Speech",
        "Whisper",
        "Across languages",
        "Whisper can transcribe speech in different languages.\n\nIt can also translate speech into English.",
    ),
    (
        "The API",
        "June 11",
        "2020",
        "OpenAI introduced its API in June 2020.\n\nThat was more than two years before ChatGPT.",
    ),
    (
        "Classify",
        "Zero-shot",
        "A new label",
        "CLIP can compare a picture with descriptions of new categories.\n\nIt can pick a match without a training example for each label.",
    ),
    (
        "Images",
        "Tokens",
        "Words and pictures",
        "The original DALL·E used a sequence of tokens for text and images.\n\nIt predicted those tokens one at a time.",
    ),
    (
        "Code space",
        "14 KB",
        "Python context",
        "OpenAI’s 2021 Codex post described room for 14 KB of Python code.\n\nThe comparison for GPT-3 was 4 KB.",
    ),
    (
        "AI math",
        "24 × 365",
        "Back to the clock",
        "A 365-day year contains 8,760 hours.\n\nDivide 680,000 by that and you get about 77.6 years.",
    ),
)
NAMES = (
    "Gaze",
    "Ripple",
    "Comet",
    "Fly",
    "Brackets",
    "Glove",
    "Sweep",
    "Orbit",
    "Arc arrow",
    "Fireflies",
    "Trace",
    "Frame",
    "Figure 8",
    "Wand",
    "Trail",
    "Heart",
)
LABELS = {
    "waiting": "Open Chrome to start",
    "google": "Google search field",
    "results": "OpenAI result on Google",
    "challenge": "Browser check hidden",
    "official": "OpenAI introduction",
    "unavailable": "No approved browser view",
    "loading": "Waiting for Chrome",
    "fallback": "Local facts • page unavailable",
}
FIRST = (328, 597, 955, 691)
PICKS = ((303, 598, 739, 690), (764, 598, 1241, 690))
FIELD = (40, 100, 784, 444)


class CueClock:
    """A single countdown asset. Duplicate starts and stale time cannot renew it."""

    def __init__(self, seconds=180):
        require(type(seconds) is int and 1 <= seconds <= 300, "Choose 1 to 300 seconds.")
        self.duration = 1000 * seconds
        self.origin = None
        self.last = 0

    def update(self, ms):
        require(type(ms) is int and ms >= self.last, "A clock cannot go backwards.")
        self.last = ms

    def start(self, ms):
        self.update(ms)
        if self.origin is not None:
            return False
        self.origin = ms
        return True

    @property
    def left(self):
        return self.duration if self.origin is None else max(0, self.origin + self.duration - self.last)

    def draw(self, draw, x, y):
        color = AMBER if self.left <= 15000 else AQUA
        draw.rounded_rectangle((x - 165, y - 25, x, y + 25), 16, fill="#112b3d", outline=color, width=2)
        draw.ellipse((x - 148, y - 12, x - 124, y + 12), outline=color, width=2)
        draw.line((x - 136, y - 7, x - 136, y, x - 130, y + 3), fill=color, width=2)
        draw.text((x - 66, y), mmss(self.left), font=font(31, MONO), fill=color, anchor="mm")


def hit(x, y, box):
    a, b, c, d = box
    return a <= x < c and b <= y < d


def cue_set(index):
    # Coordinates follow this desk's own two panels. The browser never supplies commands.
    return (
        [("move", "swoop", 442, 340, 2730, -96, 10, 15), ("point_at", 793, 304)],
        [
            ("pulse", 657, 249, "ripple", "Gold", 55, 80, 3, 0),
            ("glove", 644, 268, "tap", "Sky", 62, 85, 4, 31),
        ],
        [("pulse", 292, 479, "comet", "Rainbow", 41, 83, 2, 0, 726, 188), ("look_at", "fact2_0")],
        [
            ("move", "triangle", 433, 366, 119, 3600),
            ("scope", 433, 366, "diamond", "Gold", 53),
            ("look_at", 433, 366),
        ],
        [("brackets", 672, 202, 925, 429), ("point_at", 795, 270)],
        [("glove", 679, 333, "stick", "Sky", 76, 75, 4, 12), ("move", "hover", 13, 9, 3, 34, 3800)],
        [("pulse", 263, 444, "sweep", "Mint", 34, 78, 2, -88, 649, 457), ("point_at", "fact6_0")],
        [
            ("move", "orbit", 416, 384, 108, 3600),
            ("scope", 416, 384, "orbit", "Mint", 45),
            ("look_at", 416, 384),
        ],
        [("arc_arrow", 473, 418, 668, 287, "Gold", 7), ("move", "bob", 1010)],
        [
            ("cloud", 672, 269, "fireflies", "Rainbow", 109, 85, 3, 25),
            ("glove", 460, 257, "wave", "Sky", 62),
        ],
        [("pulse", 230, 263, "arc", "Gold", 38, 91, 2, 96, 579, 283), ("point_at", "fact10_0")],
        [("corners", 673, 237, 932, 415), ("move", "swoop", 445, 405, 2990, -126, 2, 51)],
        [("move", "figure8", 430, 360, 148, 3550), ("look_at", 780, 307)],
        [("pointer", 679, 298, "wand", "Mint", 87, 70, 4, 43), ("move", "hop", 750)],
        [("pulse", 229, 530, "trail", "Gold", 46, 83, 2, 0, 700, 211), ("look_at", "fact14_0")],
        [("heart", 372, 180, 588, 477), ("glove", 654, 261, "wave", "Mint", 60)],
    )[index]


class Desk:
    def __init__(self):
        self.timer = CueClock()
        self.mail = CueMailbox(clock=self.now)
        self.speech = SpeechMailbox(clock=self.now)
        self.board = MarkupBoard(clock=self.now, wall=self.now, continuous=True)
        self.board.place(131, 500)
        self.board.show_character(True)
        self.board.character = "Cinder owl"
        self.board.arm(self.mail.snapshot())
        self.projected = False
        self.projection_session = 0
        self.bubble = Bubble("Hi! I’m Cinder. Let’s explore the history of OpenAI.", clock=self.now)
        self.state = "standby"
        self.source = "waiting"
        self.received = []
        self.events = []
        self.seen = set()
        self.flights = 0
        self.ready = 0
        self.offer = None
        self.refused = 0
        self.last_flight = -2000
        self.wrapped = None

    def now(self):
        return self.timer.last / 1000

    def update(self, ms):
        self.timer.update(ms)
        if self.state in ("chrome", "search", "show") and self.timer.left == 0:
            self.state = "finish"
        if self.state == "finish" and ms >= self.timer.origin + self.timer.duration + 6000:
            self.wrap(True)
        return self.state == "wrapping" and ms >= self.wrapped + 2400

    def recorded(self, ms):
        require(self.state == "arming" and self.timer.start(ms), "No new recording request.")
        self.state = "chrome"
        self.events.append(["clock", ms])
        self.say("The three-minute clock is running.\n\nOpen Chrome and search for OpenAI.")

    def source_state(self, kind):
        require(kind in LABELS, "Unrecognized browser view.")
        self.source = kind
        if self.state == "search" and kind in ("results", "official", "fallback"):
            self.state = "show"
            self.events.append([kind, self.timer.last])

    def say(self, line):
        key = "say" + str(len(self.events))
        cue = self.speech.offer([key, "say", line, ""])
        if not cue["duplicate"]:
            self.bubble = Bubble(line, Reading(rate=24, hold=1.6), clock=self.now)

    def visual(self, prefix, actions):
        for j, action in enumerate(actions):
            result = self.mail.offer([prefix + "_" + str(j), *action])
            require(not result["duplicate"], "No replay.")
            long = (
                action[0] not in ("move", "face_set")
                or action[0] == "move"
                and action[1] in ("triangle", "orbit", "figure8")
            )
            require(
                self.board.consume(self.mail.snapshot(), hold_ms=9700 if long else None) == 1,
                "Cue admission failed.",
            )

    def pair(self):
        # Every topic can run at most once. Entirely determined by previous choices.
        available = [i for i in range(len(FACTS)) if i not in self.received]
        return (
            available[:1] + available[len(available) // 2 : len(available) // 2 + 1]
            if len(available) > 1
            else available
        )

    def choices(self):
        if self.state == "show" and self.ready <= self.timer.last:
            return self.pair()
        return []

    def wrap(self, timeout):
        if self.state != "finish":
            return
        self.state = "wrapping"
        self.wrapped = self.timer.last
        self.events.append(["cutoff" if timeout else "wrap", self.wrapped])
        self.say("Time’s up. Thanks for flying with me!")
        self.visual("end", [("face_set", "cheer"), ("move", "hop", 720)])

    def press(self, ms, x, y, token):
        self.update(ms)
        if token in self.seen:
            return None
        require(len(self.seen) < 256, "Click budget reached.")
        self.seen.add(token)
        if self.offer != (self.state, self.choices(), self.source):
            self.refused += 1
            return None
        if self.state == "show":
            if hit(x, y, FIELD) and ms - self.last_flight >= 1600 and self.flights < 36:
                self.last_flight = ms
                self.flights += 1
                if self.projected:
                    from aurora_buddy_desktop import map_point

                    tx, ty = map_point(x, y, FIELD)
                else:
                    tx, ty = round(x / 1.28), round(max(161, min(y, 350)) / 0.72)
                self.visual(
                    f"free{self.flights}",
                    [
                        ("move", "swoop", tx, ty, 1850, 44 if ty < 300 else -55, 6, self.flights),
                        ("look_at", 788, 334),
                    ],
                )
                self.events.append(["fly", ms, tx, ty])
                return "fly"
            for index, box in zip(self.choices(), PICKS):
                if hit(x, y, box):
                    self.visual(
                        f"fact{index}",
                        [
                            *cue_set(index),
                            ("face_set", ("curious", "cheer", "wink", "happy")[index % 4]),
                        ],
                    )
                    self.received.append(index)
                    self.events.append([FACTS[index][0], ms])
                    self.say(FACTS[index][3])
                    self.ready = ms + HOLD
                    return "fact"
        if hit(x, y, FIRST):
            if self.state == "standby":
                self.state = "arming"
                self.events.append(["record", ms])
                return "record"
            if self.state == "chrome":
                self.state = "search"
                self.source = "loading"
                self.events.append(["chrome", ms])
                return "chrome"
            if self.state == "search" and self.source in ("challenge", "unavailable"):
                self.source = "loading"
                self.events.append(["official page", ms])
                return "official"
            if self.state == "finish":
                self.wrap(False)
                return "wrap"
        self.refused += 1
        return None

    def frame(self, ms, view=None):
        self.update(ms)
        self.bubble.advance()
        c = Harbor("Moonrise", self.now(), show_star=False)
        c.d.rectangle((0, 0, 1280, 720), fill="#091629")
        star(c.d, 42, 44, 17, AQUA, 4)
        c.text(76, 42, "Cinder  /  Little Buddy", 28, WHITE, BOLD)
        c.text(530, 43, "CHROME   +   OPENAI", 19, DIM, MONO)
        is_rec = self.timer.origin is not None
        c.dot(895, 43, 7, "#ff836f" if is_rec else DIM)
        c.text(917, 42, "OBS REC" if is_rec else "OBS READY", 19, WHITE, MONO)
        self.timer.draw(c.d, 1243, 42)
        x, y, b, d = FIELD
        c.box(x, y, b - x, d - y, "#102647", "#35516d", 18, 2)
        c.text(x + 20, y + 25, LABELS[self.source], 18, AQUA, BOLD)
        c.text(b - 21, y + 25, "FLY HERE", 17, DIM, MONO, "rm")
        if self.source in ("google", "results", "official", "fallback") and view is not None:
            require(
                view.mode == "RGB" and view.width <= 744 and view.height <= 287,
                "Invalid browser frame.",
            )
            c.image.paste(view, (x + (b - x - view.width) // 2, y + 50 + (287 - view.height) // 2))
        else:
            c.text(482, 211, "OpenAI", 57, WHITE, BOLD, "mm")
            c.text(480, 280, "A flying field guide", 28, AQUA, BOLD, "mm")
            c.text(481, 370, "CINDER   /   LIVE", 18, DIM, MONO, "mm")
        c.box(808, 100, 434, 344, "#132941", "#35516d", 18, 2)
        if self.received:
            topic, metric, detail, _ = FACTS[self.received[-1]]
            badge = NAMES[self.received[-1]]
        else:
            topic, metric, detail, badge = (
                "The clock",
                mmss(self.timer.left),
                "A trivia flight",
                "Pick a tool",
            )
        c.text(1025, 146, topic.upper(), 20, BLUE, MONO, "mm")
        c.text(1025, 233, metric, 51, AMBER, BOLD, "mm")
        c.text(1025, 303, detail, 24, WHITE, BOLD, "mm")
        c.text(1025, 392, badge, 22, AQUA, BOLD, "mm")
        if not self.projected:
            c.ink(self.board.marks(), self.now())
            at, expression = self.board.character_frame(SIZE)
            c.actor((at[0] * 1.28, at[1] * 0.72), expression, self.now(), 161)
        c.box(39, 466, 1203, 109, "#12253c", "#489892", 22, 2)
        c.text(69, 519, "Cinder", 26, AQUA, BOLD)
        lines = wrap(self.bubble.text, 955, 26)
        for j, line in enumerate(lines):
            c.text(212, 520 + 33 * j - 16 * (len(lines) - 1), line, 26, WHITE, BOLD)
        if not self.bubble.done:
            c.d.polygon([(1194, 510), (1210, 520), (1194, 531)], fill=BLUE)

        def button(box, words):
            a, b, x, y = box
            c.box(a, b, x - a, y - b, "#1359ac", AQUA, 16, 2)
            c.text((a + x) / 2, (b + y) / 2, words, 25, WHITE, BOLD, "mm")

        options = self.choices()
        self.offer = (self.state, options, self.source)
        if self.state == "show":
            c.text(
                42,
                627,
                "READY" if options else "READ   " + mmss(max(0, self.ready - ms)),
                24,
                AQUA if options else AMBER,
                BOLD,
            )
            c.text(42, 666, f"{len(self.received)} facts    /    {self.flights} flights", 18, DIM, BOLD)
            for i, box in zip(options, PICKS):
                button(box, FACTS[i][0] + "   ·   " + NAMES[i])
            if not options:
                c.text(774, 642, "Click a spot in the left panel to fly there.", 25, BLUE, BOLD, "mm")
        elif self.state == "search" and self.source in ("challenge", "unavailable"):
            button(FIRST, "Open official OpenAI page")
        elif self.state == "search":
            msg = (
                "Search for OpenAI in Chrome on the left"
                if self.source == "google"
                else "Loading Chrome…"
            )
            c.text(640, 646, msg, 28, AQUA, BOLD, "mm")
        elif self.state == "wrapping":
            c.text(640, 646, "Stopping OBS    ·    Stop Skydive now", 28, AMBER, BOLD, "mm")
        elif self.state == "arming":
            c.text(640, 646, "Starting OBS…", 25, AQUA, BOLD, "mm")
        else:
            button(
                FIRST,
                {
                    "standby": "Start OBS  +  3 min clock",
                    "chrome": "Open Chrome",
                    "finish": "Wrap  +  Stop OBS",
                }[self.state],
            )
        return c.result()
