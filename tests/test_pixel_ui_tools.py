"""Deterministic unit tests for extract_demo_bundle, audit_dom_parity rules, and visual_diff_report."""

import base64
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = ROOT / "skills/pixel-ui-qa/scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import audit_dom_parity  # noqa: E402


class PixelUiToolsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.work = Path(self.tmp.name)

    def _make_png_b64(self, color: tuple[int, int, int], size=(64, 64)) -> str:
        img = Image.new("RGB", size, color)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return base64.b64encode(buf.getvalue()).decode("ascii")

    def test_extract_demo_bundle_unpacks_subdocs_and_assets(self):
        b64 = self._make_png_b64((226, 90, 43))
        inner_html = (
            "<!DOCTYPE html><html><head><style>:root{--bg:#FEF7EE}"
            ".card{background:radial-gradient(circle,#fff,#fde);backdrop-filter:blur(12px);"
            "font-size:16px;border-radius:16px;}</style></head><body>"
            f'<img src="data:image/png;base64,{b64}" />'
            + ("<p>content padding</p>" * 120)
            + "</body></html>"
        )
        outer = (
            "<!DOCTYPE html><html><body><script>"
            f"const SRC_OWNER = {json.dumps(inner_html)};"
            "</script></body></html>"
        )
        demo_path = self.work / "demo.html"
        demo_path.write_text(outer, encoding="utf-8")
        out_dir = self.work / "extracted"

        res = subprocess.run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "extract_demo_bundle.py"),
                "--html",
                str(demo_path),
                "--out",
                str(out_dir),
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        summary = json.loads(res.stdout)
        self.assertTrue(summary["ok"])
        self.assertIn("SRC_OWNER", summary["subdocs"])
        self.assertEqual(summary["unique_assets"], 1)
        self.assertTrue((out_dir / "subdocs/SRC_OWNER.html").is_file())
        self.assertTrue((out_dir / "tokens_summary.md").is_file())

    def test_visual_diff_report_handles_bezel_and_notch_crop(self):
        # Reference: 400x880 with 20px dark frame + 60px top status bar on inner 360x800 canvas
        ref = Image.new("RGB", (400, 880), (20, 20, 20))
        d_ref = ImageDraw.Draw(ref)
        d_ref.rectangle([20, 20, 379, 859], fill=(254, 247, 238))
        d_ref.rectangle(
            [20, 20, 379, 79], fill=(240, 232, 220)
        )  # simulated status bar (~60/840)
        d_ref.rectangle(
            [50, 120, 350, 280], fill=(226, 90, 43)
        )  # orange hero card below top bar

        # Target: clean 360x780 bare H5 without bezel and without simulated status bar
        tgt = Image.new("RGB", (360, 780), (254, 247, 238))
        d_tgt = ImageDraw.Draw(tgt)
        d_tgt.rectangle(
            [30, 40, 330, 200], fill=(226, 90, 43)
        )  # identical card when aligned without fake notch

        ref_path = self.work / "ref.png"
        tgt_path = self.work / "tgt.png"
        out_png = self.work / "diff_3panel.png"
        metrics_path = self.work / "metrics.json"
        ref.save(ref_path)
        tgt.save(tgt_path)

        res = subprocess.run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "visual_diff_report.py"),
                "--ref",
                str(ref_path),
                "--target",
                str(tgt_path),
                "--auto-trim-bezel",
                "--crop-ref-top-frac",
                "0.072",
                "--out",
                str(out_png),
                "--metrics-out",
                str(metrics_path),
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        metrics = json.loads(res.stdout)
        self.assertGreater(metrics["global_ssim"], 0.92)
        self.assertLess(metrics["diff_pct"], 3.0)
        self.assertLess(metrics["ref_raw_size"][0], 400)
        self.assertLess(metrics["ref_raw_size"][1], 780)
        self.assertTrue(out_png.is_file())
        self.assertTrue(metrics_path.is_file())

    def test_audit_dom_parity_detects_chrome_and_notch_drift(self):
        ref = {
            "scopeSize": {"width": 390, "height": 844},
            "scopeBgColor": "rgb(254, 247, 238)",
            "rootGradients": [
                {"node": "div.bg", "backgroundImage": "radial-gradient(...)"}
            ],
            "topControls": [
                {
                    "node": "button.back",
                    "x": 4,
                    "y": 58,
                    "w": 44,
                    "h": 44,
                    "bg": "rgba(0, 0, 0, 0)",
                    "radius": "0px",
                    "shadow": "none",
                }
            ],
            "fixedOrSticky": [],
            "bottomOverlays": [],
            "dashedBordersCount": 0,
            "blurredCount": 2,
            "canvases": [],
        }
        target = {
            "scopeSize": {"width": 390, "height": 844},
            "scopeBgColor": "rgb(254, 247, 238)",
            "rootGradients": [],
            "topControls": [
                {
                    "node": "div.back",
                    "x": 12,
                    "y": 54,
                    "w": 36,
                    "h": 36,
                    "bg": "rgb(255, 255, 255)",
                    "radius": "50%",
                    "shadow": "0 2px 8px rgba(0,0,0,.1)",
                }
            ],
            "fixedOrSticky": [],
            "bottomOverlays": [
                {
                    "node": "div.extra-bar",
                    "text": "Extra",
                    "yTop": 780,
                    "h": 64,
                    "w": 390,
                }
            ],
            "dashedBordersCount": 1,
            "blurredCount": 0,
            "brokenImagesCount": 0,
            "dummySvgAvatarsCount": 1,
            "canvases": [],
        }
        findings = audit_dom_parity.compare_inventories(ref, target)
        categories = {f["category"] for f in findings}
        self.assertIn("topnav_chrome_mismatch", categories)
        self.assertIn("unrequested_chrome", categories)
        self.assertIn("flat_background_downgrade", categories)
        self.assertIn("missing_glassmorphism", categories)
        self.assertIn("hardcoded_demo_notch_padding", categories)
        self.assertIn("placeholder_fixture", categories)

    def test_audit_dom_parity_reports_wrapped_broken_images_and_symmetric_bottom_overlay(
        self,
    ):
        ref = {
            "scopeSize": {"width": 390, "height": 844},
            "scopeBgColor": "rgb(254, 247, 238)",
            "rootGradients": [],
            "topControls": [],
            "fixedOrSticky": [],
            "bottomOverlays": [
                {
                    "node": "div.floating-pill",
                    "text": "+ Add",
                    "yTop": 768,
                    "h": 48,
                    "w": 140,
                }
            ],
            "dashedBordersCount": 0,
            "blurredCount": 0,
            "brokenImagesCount": 0,
            "dummySvgAvatarsCount": 0,
            "canvases": [],
        }
        target = {
            "scopeSize": {"width": 390, "height": 844},
            "scopeBgColor": "rgb(254, 247, 238)",
            "rootGradients": [],
            "topControls": [],
            "fixedOrSticky": [],
            "bottomOverlays": [
                {
                    "node": "uni-view.floating-pill",
                    "text": "+ Add",
                    "yTop": 768,
                    "h": 48,
                    "w": 140,
                }
            ],
            "dashedBordersCount": 0,
            "blurredCount": 0,
            "brokenImagesCount": 2,
            "brokenImages": [
                {
                    "node": "uni-image.broken-card",
                    "broken": True,
                    "reason": "broken_wrapped_img",
                    "isSvgData": False,
                    "w": 120,
                    "h": 90,
                    "naturalW": 0,
                    "naturalH": 0,
                },
                {
                    "node": "uni-image.empty-card",
                    "broken": True,
                    "reason": "empty_wrapped_image",
                    "isSvgData": False,
                    "w": 120,
                    "h": 90,
                    "naturalW": 0,
                    "naturalH": 0,
                },
            ],
            "dummySvgAvatarsCount": 0,
            "canvases": [],
        }
        findings = audit_dom_parity.compare_inventories(ref, target)
        categories = {f["category"] for f in findings}
        self.assertNotIn("unrequested_chrome", categories)
        broken_findings = [f for f in findings if f["category"] == "broken_assets"]
        self.assertEqual(len(broken_findings), 1)
        self.assertEqual(broken_findings[0]["severity"], "P0")
        self.assertIn("broken_wrapped_img", broken_findings[0]["detail"])
        self.assertIn("empty_wrapped_image", broken_findings[0]["detail"])

    def test_audit_dom_parity_keeps_isolated_contexts_and_uni_image_checks(self):
        source = (SCRIPTS_DIR / "audit_dom_parity.py").read_text(encoding="utf-8")
        self.assertIn("def run_isolated_collect(", source)
        self.assertIn("browser.new_context(", source)
        self.assertIn("context.close()", source)
        self.assertIn("uni-image", audit_dom_parity.DOM_AUDIT_JS)
        self.assertIn("broken_wrapped_img", audit_dom_parity.DOM_AUDIT_JS)
        self.assertIn("empty_wrapped_image", audit_dom_parity.DOM_AUDIT_JS)
        self.assertIn("renderedImagesCount", audit_dom_parity.DOM_AUDIT_JS)
        self.assertIn("brokenImages", audit_dom_parity.DOM_AUDIT_JS)
        self.assertIn("cs.position === 'absolute'", audit_dom_parity.DOM_AUDIT_JS)

        contexts = []

        class _FakePage:
            def __init__(self, ctx):
                self.ctx = ctx

            def goto(self, url, **_kwargs):
                self.ctx.urls.append(url)

            def wait_for_timeout(self, _ms):
                pass

            def evaluate(self, _js, opts):
                return {"urls": list(self.ctx.urls), "scope": opts.get("scope")}

        class _FakeContext:
            def __init__(self, viewport):
                self.viewport = viewport
                self.urls = []
                self.closed = False

            def new_page(self):
                return _FakePage(self)

            def close(self):
                self.closed = True

        class _FakeBrowser:
            def new_context(self, **kwargs):
                ctx = _FakeContext(kwargs)
                contexts.append(ctx)
                return ctx

        browser = _FakeBrowser()
        ref_res = audit_dom_parity.run_isolated_collect(
            browser, "https://example.com/ref", ".phone", None, 10, 390, 844
        )
        tgt_res = audit_dom_parity.run_isolated_collect(
            browser, "https://example.com/tgt", None, None, 10, 390, 844
        )
        self.assertEqual(len(contexts), 2)
        self.assertTrue(all(ctx.closed for ctx in contexts))
        self.assertEqual(ref_res["urls"], ["https://example.com/ref"])
        self.assertEqual(tgt_res["urls"], ["https://example.com/tgt"])


if __name__ == "__main__":
    unittest.main()
