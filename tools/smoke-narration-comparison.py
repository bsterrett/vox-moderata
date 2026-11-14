from __future__ import annotations

import argparse
import json
from pathlib import Path

from playwright.sync_api import sync_playwright


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("comparison", type=Path)
    parser.add_argument("--screenshot", type=Path)
    args = parser.parse_args()
    comparison_path = args.comparison.resolve()

    errors: list[str] = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            executable_path=r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            headless=True,
        )
        page = browser.new_page(viewport={"width": 390, "height": 844})
        page.set_default_timeout(5_000)
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(comparison_path.as_uri(), wait_until="domcontentloaded", timeout=10_000)

        samples = page.locator("article.sample")
        audio = page.locator("audio")
        assert samples.count() == 4
        assert audio.count() == 8
        assert page.locator("#progress").inner_text() == "0 / 4 reviewed"
        for source in audio.evaluate_all(
            "elements => elements.map(element => element.getAttribute('src'))"
        ):
            assert (comparison_path.parent / source).resolve().is_file(), source
        for player in audio.all():
            player.evaluate("element => { element.preload = 'metadata'; element.load(); }")
            player.evaluate(
                "element => new Promise((resolve, reject) => {"
                " if (Number.isFinite(element.duration) && element.duration > 0) resolve();"
                " else { element.addEventListener('loadedmetadata', resolve, {once: true});"
                " element.addEventListener('error', () => reject(element.error?.message), {once: true}); }"
                "})"
            )
            assert player.evaluate("element => element.duration") > 0

        first = samples.first
        first.locator("select").select_option("prepared")
        first.locator("textarea").fill("The range is now unambiguous.")
        assert page.locator("#progress").inner_text() == "1 / 4 reviewed"
        page.reload(wait_until="domcontentloaded")
        first = page.locator("article.sample").first
        assert first.locator("select").input_value() == "prepared"
        assert first.locator("textarea").input_value() == "The range is now unambiguous."
        with page.expect_download() as download_info:
            page.locator("#export").click()
        review = json.loads(Path(download_info.value.path()).read_text(encoding="utf-8"))
        assert review["schema"] == "dense-reader-narration-review-v1"
        assert review["reviews"]["sample-04"]["preference"] == "prepared"
        assert not errors, errors

        if args.screenshot:
            args.screenshot.parent.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(args.screenshot), full_page=True)
        print("narration comparison ok: 4 cases, 8 decodable audio files, review persistence")
        browser.close()


if __name__ == "__main__":
    main()
