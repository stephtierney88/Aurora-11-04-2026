"""Offline checks only. The browser never attaches to the user's desktop or profile."""
from pathlib import Path
from playwright.sync_api import sync_playwright

PAGE = Path(__file__).resolve().parents[1] / "aurora_validation_web" / "pointing-check.html"


def check(page, width, height):
    page.set_viewport_size({"width": width, "height": height})
    page.goto(PAGE.as_uri())
    review = page.get_by_role("button", name="Review", exact=True)
    preview = page.get_by_role("button", name="Preview", exact=True)
    boxes = [b.bounding_box() for b in (preview, review)]
    assert boxes[0]["x"] + boxes[0]["width"] < boxes[1]["x"]
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert page.get_by_text("Target activations · 0").is_visible()
    page.locator("#start").click()
    assert not page.locator("#setup").is_visible()
    assert not page.locator("#start").is_visible()
    assert boxes == [b.bounding_box() for b in (preview, review)]
    assert "s left" in page.locator("#clock").inner_text()
    if width == 1280:
        page.clock.fast_forward(15100)
        assert page.get_by_text("Target activations · 0").is_visible()
    else:
        review.click()
        assert page.get_by_text("Target activations · 1").is_visible()
    assert page.locator("#clock").inner_text() == "Select Stop in Skydive now"
    assert "cannot stop Skydive" in page.locator("footer").inner_text()
    assert boxes == [b.bounding_box() for b in (preview, review)]
    return boxes


def check_title_collision(browser, card):
    """Measure the ambiguity without a live desktop or another paid request."""
    decoy = browser.new_page(offline=True)
    try:
        decoy.set_content("<h1>Review</h1>")
        decoy.bring_to_front()
        assert decoy.get_by_text("Review", exact=True).is_visible()
        assert decoy.get_by_role("button", name="Review", exact=True).count() == 0
        card.bring_to_front()
        intended = card.get_by_role("button", name="Review", exact=True)
        assert intended.count() == 1 and intended.bounding_box()
        assert card.get_by_text("Review", exact=True).is_visible()
        print("Separate pages share the same word. Only the intended page has the button.")
    finally:
        decoy.close()


if __name__ == "__main__":
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        try:
            page = browser.new_page(offline=True)
            requests = []
            page.on("request", lambda request: requests.append(request.url))
            page.clock.install()
            for size in ((1280, 720), (800, 600), (412, 800)):
                print(size, check(page, *size))
            check_title_collision(browser, page)
            assert set(requests) == {PAGE.as_uri()}
            print("Pass. Timer, local activation counter, stable layout, no outside requests.")
        finally:
            browser.close()
