"""Local playback/annotation/review test with the checked-in synthetic WAV."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

from playwright.sync_api import expect, sync_playwright


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--chromium", required=True)
    args = parser.parse_args()
    here = Path(__file__).resolve().parent
    fixture = here.parents[1] / "tests" / "fixtures" / "v6" / "audio-lab-v6-reference.wav"
    external = []
    with sync_playwright() as playwright, playwright.chromium.launch(
        executable_path=args.chromium, args=["--no-sandbox"]
    ) as browser:
        tab = browser.new_page(accept_downloads=True, viewport={"width": 390, "height": 844})
        tab.on("request", lambda request: external.append(request.url) if request.url.startswith(("http:", "https:")) else None)
        tab.goto((here / "index.html").as_uri())
        expect(tab.locator("#peer")).to_be_disabled()
        tab.locator("#audioFile").set_input_files(str(fixture))
        expect(tab.locator("#status")).to_contain_text("جاهز")
        assert tab.evaluate("document.documentElement.scrollWidth <= innerWidth")
        tab.locator("#recording").fill("clip-001")
        tab.locator("#annotator").fill("reviewer-a")
        tab.locator("#label").fill("<وسم>")
        tab.locator("#start").fill("0.75")
        tab.locator("#end").fill("1.55")
        tab.locator("#hz").fill("55")
        tab.locator("#timing").fill("20")
        tab.locator("#add").click()
        expect(tab.locator("#marks")).to_contain_text("<وسم>")
        tab.locator("#marks").get_by_role("button", name="استمع").click()
        expect(tab.locator("audio")).to_have_js_property("paused", False)
        expect(tab.locator("audio")).to_have_js_property("paused", True)
        tab.locator("#lock").click()
        expect(tab.locator("#peer")).to_be_enabled()
        expect(tab.locator("#add")).to_be_disabled()
        with tab.expect_download() as item:
            tab.locator("#export").click()
        first = json.loads(item.value.path().read_text())
        assert first["stage"] == "locked" and first["audioSha256"] == sha256(fixture.read_bytes()).hexdigest()
        assert first["marks"][0]["startMs"] == 750
        assert first["marks"][0]["frequencyHz"] == 55
        assert first["marks"][0]["timingUncertaintyMs"] == 20

        def upload(field, doc):
            tab.locator(field).set_input_files({"name": "annotations.json", "mimeType": "application/json",
                                               "buffer": json.dumps(doc).encode()})

        upload("#peer", {**first, "annotatorId": "reviewer-b", "audioSha256": "0" * 64})
        expect(tab.locator("#status")).to_contain_text("لا يطابق")
        upload("#peer", first)
        expect(tab.locator("#status")).to_contain_text("لا يطابق")
        comparison = {**first, "annotatorId": "reviewer-b",
                      "marks": [{**first["marks"][0], "id": "comparison-001", "label": "نوتة مستقرة",
                                 "evidence": "عودة إلى الاستقرار", "frequencyHz": 56}]}
        upload("#peer", comparison)
        expect(tab.locator("#peerInfo")).to_contain_text("1 وسمًا")
        tab.locator("#myMark").select_option(first["marks"][0]["id"])
        expect(tab.locator("#peerDetails")).to_contain_text("56 Hz · ±20 ms · عودة إلى الاستقرار")
        expect(tab.locator("#ownDetails")).to_contain_text("55 Hz")
        tab.locator("#verdict").select_option("disagree")
        tab.locator("#reviewReason").fill("اختلفت التسمية")
        tab.locator("#saveReview").click()
        expect(tab.locator("#decisions")).to_contain_text("اختلفت التسمية")
        with tab.expect_download() as item:
            tab.locator("#export").click()
        second = json.loads(item.value.path().read_text())
        assert second["marks"] == first["marks"] and len(second["decisions"]) == 1
        upload("#resume", second)
        expect(tab.locator("#status")).to_contain_text("تمت استعادة")
        expect(tab.locator("#decisions")).to_contain_text("اختلفت التسمية")
        assert not external, external
        print(f"{browser.version}: playback, binding, blind lock, invalid import rejection, review, restore and no external requests.")


if __name__ == "__main__":
    main()
