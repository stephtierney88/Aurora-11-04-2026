"""A short, offline DOM rehearsal with the real Buddy board and optional local PNG."""

from __future__ import annotations

from contextlib import closing
from io import BytesIO
import json
import sys
import time

from aurora_buddy_dom import BUTTONS, DomTargets, isolated_card
from aurora_buddy_guide import PracticeGuide
from aurora_buddy_targets import TargetLost, TargetRegistry

SIZE = (1280, 720)


class DomGuide(PracticeGuide):
    """One selection from the isolated browser document."""

    def __init__(self, page, target, *, clock=time.perf_counter, wall=time.time):
        if target not in BUTTONS:
            raise ValueError("Select Review or Preview.")
        source = DomTargets(page, TargetRegistry(clock=clock), output=SIZE)
        super().__init__(source, target, SIZE, clock=clock, wall=wall)


def _present(page, target, engine):
    """Dress only this disposable copy. Keep the original buttons and their activation counter."""
    page.evaluate(
        """([label, browser]) => {
        const find = sel => document.querySelector(sel);
        find("header").innerHTML='<b>✦ &nbsp; AURORA &nbsp; / &nbsp; LITTLE BUDDY</b><span></span>';
        find("header span").textContent = browser + '   /   Local practice';
        find("h1").textContent='Find the '+label+' button';
        find("#start").hidden = find("#setup").hidden = true;
        find("#clock").textContent='Tracking '+label;
        find("#note").textContent='Cinder follows the button as it moves. The arrow stops just outside the blue edge.';
        find("footer span").textContent='Lantern Night   /   Browser DOM';
        const css=document.createElement('style');
        css.textContent=`
          body{background:radial-gradient(ellipse at 24% 0%,#122843,#071223 83%);min-height:140vh}
          main{width:86%;max-width:1100px;padding:54px 0;color:#ecf5ff}
          header b{font-weight:700;font-size:15px;letter-spacing:.15em}
          header span{font-weight:500;word-spacing:.12em}
          h1{font-size:44px;letter-spacing:-.02em;margin:34px 0 31px}
          section{position:relative;min-height:292px;padding:16px 7% 16px 28%;justify-content:space-between;
            background:radial-gradient(ellipse at 13% 110%,#214869,transparent 70%),#102440}
          section button{width:30%;font-size:26px}
          .row{min-height:0;margin:32px 0 5px}
          #clock{font-size:19px}
          #clock:before{content:'';display:inline-block;width:9px;height:9px;background:#61e8c0;
            margin:0 11px 2px 0;border-radius:50%;box-shadow:0 0 14px #60e9c688}
          #note{font-size:17px}
          footer{font-size:15px;margin-top:26px;border-color:#30425d}
        `;
        document.head.append(css);
    }""",
        [
            BUTTONS[target],
            {
                "chromium": "Chromium",
                "chrome": "Chrome",
                "msedge": "Edge",
                "firefox": "Firefox",
                "webkit": "WebKit",
            }[engine],
        ],
    )


def _picture(page, guide):
    """Save only a stable local page and matching marks. Reject any race with layout."""
    from PIL import Image
    from aurora_avatar_raster import render_overlay

    prior = guide.update()
    content = page.screenshot(type="png", scale="css", timeout=2000)
    current = guide.update()
    if (
        prior["mark_revision"] != current["mark_revision"]
        or prior["source_bounds"] != current["source_bounds"]
        or current["source_viewport"] != (0, 0, *SIZE)
    ):
        raise TargetLost("The card moved while preparing the local frame.")
    with Image.open(BytesIO(content)) as image:
        result = render_overlay(guide.board, SIZE, background=image)
    guide._current()
    data = BytesIO()
    result.save(data, format="PNG")
    return data.getvalue()


def rehearse(engine="chromium", target="review", *, picture=False):
    """Measure the owned DOM through real layout changes and a same-label replacement."""
    samples = []

    def remember(step, row):
        layout = guide.link.status()
        if layout["targets"].get("button") != row:
            raise TargetLost("The measurement expired before readback.")
        samples.append(
            dict(
                step=step,
                **row,
                **guide.source.metrics,
                arrow=layout["smart_arrows"]["guide"],
                watching=layout["watching"],
            )
        )

    with isolated_card(engine) as page:
        _present(page, target, engine)
        version = page.context.browser.version
        with closing(DomGuide(page, target)) as guide:
            remember("initial", guide.start())
            page.evaluate("key => document.getElementById(key).style.transform='translateY(-25px)'", target)
            remember("moved", guide.update())
            # Let the owl finish its usual short turn toward the target.
            if picture:
                page.wait_for_timeout(155)
            png = _picture(page, guide) if picture else None
            page.evaluate("window.scrollTo(0, 62)")
            remember("scrolled", guide.update())
            page.evaluate("document.body.style.zoom='1.1'")
            remember("zoomed", guide.update())
            page.set_viewport_size(dict(width=1060, height=680))
            remember("resized", guide.update())
            if len({r["instance"] for r in samples}) != 1 or len(
                {r["mark_revision"] for r in samples}
            ) != len(samples):
                raise RuntimeError("Expected the same button to move at every step.")
            page.evaluate(
                "key => {const b=document.getElementById(key); b.replaceWith(b.cloneNode(true));}", target
            )
            try:
                guide.update()
            except TargetLost:
                # Confirm that the new same-name button is present while the old guide is gone.
                fresh = guide.source.registry.read(guide.source.identity(target))
                if fresh.instance == samples[-1]["instance"]:
                    raise RuntimeError("No replacement was detected.")
            else:
                raise RuntimeError("The guide followed a replacement.")
            end = guide.link.status()
            if (
                end["targets"]
                or end["watching"]
                or end["smart_arrows"]
                or end["revisions"]
                or end["pending"]
                or end["dropped"]
                or end["delivered"] != 3
                or page.locator("#hits").inner_text() != "Target activations · 0"
            ):
                raise RuntimeError("Unexpected cue, activation or remaining guide.")
            report = dict(
                status="passed",
                browser=engine,
                version=version,
                target=target,
                surface="practice",
                samples=samples,
                duplicate_suppressed=guide.duplicate_suppressed,
                delivered=end["delivered"],
                target_notice=end["target_notice"],
                activations=0,
                replacement_released=True,
                display_confirmed=False,
            )
    return report, png


def execute(engine, target, frame=None):
    """Exclusive output only after the session has passed and its browser has closed."""
    try:
        if frame is not None and (frame.exists() or frame.is_symlink() or frame.suffix.lower() != ".png"):
            raise ValueError("Choose a new PNG for the local DOM practice frame.")
        report, png = rehearse(engine, target, picture=frame is not None)
        if frame is not None:
            with frame.open("xb") as out:
                out.write(png)
        print(json.dumps(report, allow_nan=False))
        return 0
    except (RuntimeError, ValueError, OSError) as exc:
        message = (
            str(exc)
            if isinstance(exc, (RuntimeError, ValueError))
            else "Cannot open the card or save a new PNG."
        )
    except Exception:
        message = "Local browser practice was interrupted. No fallback was started."
    print(json.dumps(dict(error=message, display_confirmed=False)), file=sys.stderr)
    return 2
