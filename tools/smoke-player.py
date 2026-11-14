from __future__ import annotations

import argparse
from pathlib import Path

from playwright.sync_api import sync_playwright


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("player", type=Path)
    parser.add_argument("--screenshot", type=Path)
    parser.add_argument("--screenshot-index", type=int)
    args = parser.parse_args()
    player_path = args.player.resolve()

    errors: list[str] = []
    print("launching browser", flush=True)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            executable_path=r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            headless=True,
        )
        page = browser.new_page(viewport={"width": 390, "height": 844})
        page.set_default_timeout(5_000)
        page.on("pageerror", lambda error: errors.append(str(error)))
        print("loading player", flush=True)
        page.goto(player_path.as_uri(), wait_until="domcontentloaded", timeout=10_000)
        print("checking document", flush=True)

        passage_count = page.locator(".passage").count()
        figure_count = page.locator("figure.visual").count()
        link_group_count = page.locator("details.links").count()
        assert passage_count > 0
        assert page.locator(".passage.active").count() == 1
        assert page.locator("#mode").input_value() == "manual"

        print("checking controls", flush=True)
        page.locator("#play").click()
        page.wait_for_timeout(200)
        assert page.locator("#play").inner_text() == "Pause"
        page.locator("#play").click()
        page.locator("#next").click()
        assert page.locator(".passage.active").get_attribute("data-index") == "1"

        page.locator("#audio").evaluate("audio => audio.dispatchEvent(new Event('ended'))")
        page.locator("#play").click()
        assert page.locator(".passage.active").get_attribute("data-index") == "2"
        page.locator("#play").click()

        page.locator("#previous").click()
        assert page.locator(".passage.active").get_attribute("data-index") == "2"
        page.locator("#previous").click()
        assert page.locator(".passage.active").get_attribute("data-index") == "1"
        page.locator("#play").click()

        page.locator("#mode").select_option("continuous")
        page.locator("#speed").select_option("1.25")
        page.locator("#audio").evaluate("audio => audio.dispatchEvent(new Event('ended'))")
        assert page.locator(".passage.active").get_attribute("data-index") == "2"
        assert page.locator("#audio").evaluate("audio => audio.playbackRate") == 1.25
        page.locator("#play").click()

        page.reload(wait_until="domcontentloaded")
        assert page.locator("#mode").input_value() == "continuous"
        assert page.locator("#speed").input_value() == "1.25"
        assert page.locator(".passage.active").get_attribute("data-index") == "2"

        assert not errors, errors
        if args.screenshot:
            if args.screenshot_index is not None:
                page.locator(f'.passage[data-index="{args.screenshot_index}"]').click()
                page.wait_for_timeout(600)
            args.screenshot.parent.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(args.screenshot), full_page=False)
        print(
            f"player ok: {passage_count} passages, {figure_count} inline figures, "
            f"{link_group_count} linked passages, mobile viewport"
        )
        browser.close()


if __name__ == "__main__":
    main()
