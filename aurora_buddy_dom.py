"""Read-only target observations from one owned, offline pointing card.

A CSS viewport has no desktop origin. This producer only supplies practice
coordinates to the shared target registry. No attachment to existing tabs.
"""

from __future__ import annotations

from contextlib import ExitStack, contextmanager
from pathlib import Path
from weakref import WeakKeyDictionary

from aurora_buddy_targets import CoordinateMap, Element, Identity, Rect, Snapshot, TargetLost

CARD = Path(__file__).resolve().parent / "aurora_validation_web" / "pointing-check.html"
ENGINES = ("chromium", "chrome", "msedge", "firefox", "webkit")
BUTTONS = {"preview": "Preview", "review": "Review"}
# Only pages created here can supply observations. Keep one live producer per page.
_OWNED = WeakKeyDictionary()


def practice_map(viewport, output):
    """Contain a CSS-pixel viewport in a fixed practice raster, including letterboxing."""
    w, h = viewport
    ow, oh = output
    if any(type(v) is not int or not 1 <= v <= 16384 for v in (w, h, ow, oh)):
        raise TargetLost("Invalid browser or practice dimensions.")
    scale = min(ow / w, oh / h)
    pw, ph = round(w * scale), round(h * scale)
    if not pw or not ph:
        raise TargetLost("The browser no longer fits the practice view.")
    x, y = (ow - pw) // 2, (oh - ph) // 2
    return CoordinateMap(
        "css-viewport", "practice", Rect(0, 0, w, h), Rect(x, y, x + pw, y + ph), Rect(0, 0, ow, oh)
    )


@contextmanager
def isolated_card(engine="chromium", *, viewport=(1280, 720), device_scale=1):
    """Own one throwaway headless process and context. The engine choice is explicit."""
    if engine not in ENGINES:
        raise ValueError("Select a supported practice browser.")
    if CARD.is_symlink() or not CARD.is_file() or CARD.resolve() != CARD:
        raise ValueError("The local pointing card is missing or redirected.")
    try:
        from playwright.sync_api import sync_playwright, Error
    except ImportError as exc:
        raise RuntimeError(
            "Install the optional requirements-worker-browser.txt for DOM practice."
        ) from exc
    with ExitStack() as stack:
        try:
            pw = stack.enter_context(sync_playwright())
            branded = engine in ("chrome", "msedge")
            driver = pw.chromium if branded else getattr(pw, engine)
            browser = driver.launch(headless=True, channel=engine if branded else None, timeout=15000)
            stack.callback(browser.close)
            context = browser.new_context(
                viewport=dict(width=viewport[0], height=viewport[1]),
                device_scale_factor=device_scale,
                offline=True,
                permissions=[],
                accept_downloads=False,
                service_workers="block",
            )
            stack.callback(context.close)
            context.set_default_timeout(2500)
            context.route(
                "**/*",
                lambda route: (
                    route.continue_()
                    if route.request.url == CARD.as_uri() and route.request.resource_type == "document"
                    else route.abort()
                ),
            )
            context.route_web_socket("**/*", lambda socket: socket.close())
            page = context.new_page()
            page.goto(CARD.as_uri(), wait_until="load", timeout=5000)
        except Error as exc:
            raise RuntimeError(
                f"Cannot start the offline {engine} card. Check the selected browser installation."
            ) from exc
        _OWNED[page] = None
        stack.callback(_OWNED.pop, page, None)
        yield page


# Keep object identity in this document's JS realm. A locator alone would
# silently choose a replacement node the next time it was evaluated.
_READER = r"""() => {
    const doc = document, instances = new WeakMap();
    const controls = 'button,[role="button"],#review,#preview';
    const includesControl = node => node.matches?.(controls) || node.querySelector?.(controls);
    let next = 0, mutations = 0, epoch = 0;
    const interrupt = () => ++epoch;
    const observer = new MutationObserver(records => {
        for (const update of records) {
            // Ignore the independent reminder clock and other unrelated text.
            if (update.type === 'childList' && !update.target.closest?.(controls) &&
                    ![...update.addedNodes, ...update.removedNodes].some(includesControl)) continue;
            ++mutations;
            for (const gone of update.removedNodes) {
                instances.delete(gone);
                gone.querySelectorAll?.('button').forEach(node => instances.delete(node));
            }
            if (update.type === 'attributes' || update.target.closest?.('button')) {
                instances.delete(update.target);
                const owner = update.target.closest?.('button');
                if (owner) instances.delete(owner);
                if (update.type === 'attributes') {
                    update.target.querySelectorAll('button').forEach(node => instances.delete(node));
                }
            }
        }
    });
    observer.observe(doc, {subtree:true,childList:true,attributes:true,
        attributeFilter:['id','role','hidden','inert','aria-hidden','aria-label','aria-labelledby']});
    window.addEventListener('blur', interrupt);
    doc.addEventListener('visibilitychange', interrupt);
    function button(nodes, key) {
        const ids = doc.querySelectorAll('#' + key);
        if (nodes.length > 1 || ids.length > 1) return {ambiguous:true};
        const el = nodes[0];
        if (!el || el !== ids[0] || el.ownerDocument !== doc || !el.isConnected ||
            el.tagName !== 'BUTTON' || !el.matches('main > section > button')) return null;
        if (!instances.has(el)) instances.set(el, ++next);
        const r = el.getBoundingClientRect();
        if (!(r.width > 0 && r.height > 0)) return null;
        let visible = true, covered = false;
        for (let a=el; a; a=a.parentElement) {
            const css=getComputedStyle(a);
            if (css.visibility !== 'visible' || css.display === 'none' ||
                Number(css.opacity) === 0 || a.hidden || a.inert ||
                a.getAttribute('aria-hidden') === 'true') visible=false;
            if (a === el) continue;
            const b=a.getBoundingClientRect();
            if ((css.overflowX !== 'visible' && (r.left < b.left || r.right > b.right)) ||
                (css.overflowY !== 'visible' && (r.top < b.top || r.bottom > b.bottom))) covered=true;
        }
        for (const [x,y] of [[.5,.5],[.12,.2],[.88,.2],[.12,.8],[.88,.8]]) {
            const hit=doc.elementFromPoint(r.left+r.width*x,r.top+r.height*y);
            if (!hit || !el.contains(hit)) covered=true;
        }
        // A click-through cover is invisible to hit testing. On this small,
        // known card no unrelated visible item should intersect a button.
        for (const other of doc.body.querySelectorAll('*')) {
            if (other.contains(el) || el.contains(other)) continue;
            const box=other.getBoundingClientRect();
            if (!box.width || !box.height || box.right <= r.left || box.left >= r.right ||
                    box.bottom <= r.top || box.top >= r.bottom) continue;
            const css=getComputedStyle(other);
            if (css.visibility==='visible' && Number(css.opacity)>0) covered=true;
        }
        return {instance:epoch+':'+instances.get(el), bounds:[r.left,r.top,r.right,r.bottom],visible,covered};
    }
    return {
        stamp: () => doc.getElementsByTagName('*').length <= 128 ? [mutations,epoch] : null,
        read: ({stamp, groups}) => {
            if (doc !== document || stamp[0] !== mutations || stamp[1] !== epoch) return null;
            const v=window.visualViewport;
            return {width:innerWidth,height:innerHeight,ratio:devicePixelRatio,scroll:[scrollX,scrollY],
                zoom:v ? v.scale : 1, offset:v ? [v.offsetLeft,v.offsetTop] : [0,0],
                active:doc.visibilityState === 'visible' && doc.hasFocus(),
                items:Object.fromEntries(Object.entries(groups).map(([k,nodes])=>[k,button(nodes,k)]))};
        },
        stop: () => {
            observer.disconnect();
            window.removeEventListener('blur',interrupt);
            doc.removeEventListener('visibilitychange',interrupt);
        }
    };
}"""


class DomTargets:
    """Scoped producer for the two known buttons. Read on the registry owner's thread."""

    def __init__(self, page, registry, *, output=(1280, 720), owner="little-buddy", view="lantern-night"):
        self.page, self.registry, self.output = page, registry, output
        self.revision = 0
        self.metrics = None
        self.closed = False
        self._check_page()
        if _OWNED[page] is not None:
            raise ValueError("This practice page already has a target producer.")
        self.view = registry.open("browser.dom", owner, view)
        _OWNED[page] = self.view
        self._reader = None
        self._events = [
            (page, "framenavigated"),
            (page, "frameattached"),
            (page, "crash"),
            (page, "close"),
            (page.context, "page"),
        ]
        try:
            for emitter, evt in self._events:
                emitter.on(evt, self._invalidate)
            self._reader = page.evaluate_handle(_READER)
        except BaseException:
            self.close()
            raise

    def _invalidate(self, *args):
        self.closed = True
        self.registry.close(self.view)
        if _OWNED.get(self.page) is self.view:
            _OWNED[self.page] = None

    def _check_page(self):
        if (
            self.closed
            or self.page not in _OWNED
            or self.page.is_closed()
            or self.page.url != CARD.as_uri()
            or self.page.context.pages != [self.page]
            or len(self.page.frames) != 1
        ):
            raise TargetLost("The original pointing card is no longer the only view.")

    def identity(self, key):
        if key not in BUTTONS:
            raise ValueError("Select Review or Preview on the practice card.")
        return Identity(self.view, "button", key)

    def _measure(self):
        """Read the same role matches in one layout pass or fail if the DOM changed mid-read."""
        stamp = self._reader.evaluate("reader => reader.stamp()")
        if stamp is None:
            raise TargetLost("The document exceeds the practice card limit.")
        with ExitStack() as handles:
            groups = {}
            for key, label in BUTTONS.items():
                group = self.page.get_by_role("button", name=label, exact=True).element_handles()
                for node in group:
                    handles.callback(node.dispose)
                groups[key] = group[:2]
            result = self._reader.evaluate(
                "(reader,args)=>reader.read(args)", dict(stamp=stamp, groups=groups)
            )
        if not result:
            raise TargetLost("The card changed during measurement. Select it again.")
        if result["zoom"] != 1 or any(result["offset"]):
            raise TargetLost("Reset pinch zoom before using this practice surface.")
        return result

    def observe(self):
        """Publish one full snapshot. A slow or interrupted read never leaves a stale binding active."""
        from playwright.sync_api import Error

        try:
            self._check_page()
            sampled = self.registry.clock()
            data = self._measure()
            self._check_page()
            mapping = practice_map((data["width"], data["height"]), self.output)
            elements, ambiguous = [], []
            for key, item in data["items"].items():
                if not item:
                    continue
                if item.get("ambiguous"):
                    ambiguous.append(self.identity(key))
                    continue
                elements.append(
                    Element(
                        key,
                        "button",
                        item["instance"],
                        Rect(*item["bounds"]),
                        visible=item["visible"],
                        obscured=item["covered"],
                    )
                )
            frame = Snapshot(
                self.view,
                self.revision + 1,
                sampled,
                mapping,
                tuple(elements),
                data["active"],
                tuple(ambiguous),
            )
            self.registry.publish(frame)
            self.revision = frame.revision
            self.metrics = dict(device_scale=data["ratio"], scroll=data["scroll"])
            return frame
        except Error as exc:
            self._invalidate()
            raise TargetLost("Browser observation interrupted. Reopen the practice card.") from exc
        except BaseException:
            self._invalidate()
            raise

    def close(self):
        """Retire only this generation. The caller retains ownership of its page and registry."""
        from playwright.sync_api import Error

        self._invalidate()
        for emitter, evt in self._events:
            emitter.remove_listener(evt, self._invalidate)
        self._events.clear()
        if self._reader:
            try:
                self._reader.evaluate("reader=>reader.stop()")
            except Error:
                pass  # Realm already destroyed by navigation or close.
            finally:
                reader = self._reader
                self._reader = None
                try:
                    reader.dispose()
                except Error:
                    if not self.page.is_closed():
                        raise
