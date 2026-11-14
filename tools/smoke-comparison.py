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
        assert samples.count() == 20
        assert audio.count() == 40
        assert page.locator("#progress").inner_text() == "0 / 20 reviewed"

        first = samples.first
        sources = first.locator("audio").evaluate_all(
            "elements => elements.map(element => element.getAttribute('src'))"
        )
        for source in sources:
            assert (comparison_path.parent / source).resolve().is_file(), source
        for player in first.locator("audio").all():
            player.evaluate("element => { element.preload = 'metadata'; element.load(); }")
            player.evaluate(
                "element => new Promise((resolve, reject) => {"
                " if (Number.isFinite(element.duration) && element.duration > 0) resolve();"
                " else { element.addEventListener('loadedmetadata', resolve, {once: true});"
                " element.addEventListener('error', () => reject(element.error?.message), {once: true}); }"
                "})"
            )
            assert player.evaluate("element => element.duration") > 0

        first.locator("select").select_option("polly")
        first.locator("textarea").fill("More natural than the local baseline.")
        page.locator("#speed").select_option("1.25")
        assert audio.first.evaluate("element => element.playbackRate") == 1.25
        assert page.locator("#progress").inner_text() == "1 / 20 reviewed"

        page.reload(wait_until="domcontentloaded")
        first = page.locator("article.sample").first
        assert first.locator("select").input_value() == "polly"
        assert first.locator("textarea").input_value() == "More natural than the local baseline."
        assert page.locator("#progress").inner_text() == "1 / 20 reviewed"
        with page.expect_download() as download_info:
            page.locator("#export").click()
        download = download_info.value
        assert download.suggested_filename == "dense-reader-listening-review.json"
        review = json.loads(Path(download.path()).read_text(encoding="utf-8"))
        assert review["schema"] == "dense-reader-listening-review-v1"
        assert review["comparison"]["voice"] == "Joanna"
        assert review["reviews"]["sample-01"]["preference"] == "polly"
        assert not errors, errors

        if args.screenshot:
            args.screenshot.parent.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(args.screenshot), full_page=True)

        print("comparison ok: 20 samples, 40 audio sources, local review persistence")
        browser.close()


if __name__ == "__main__":
    main()
