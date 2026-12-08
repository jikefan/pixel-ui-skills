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
            [sys.executable, str(SCRIPTS_DIR / "extract_demo_bundle.py"), "--html", str(demo_path), "--out", str(out_dir)],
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
        d_ref.rectangle([20, 20, 379, 79], fill=(240, 232, 220))  # simulated status bar (~60/840)
        d_ref.rectangle([50, 120, 350, 280], fill=(226, 90, 43))  # orange hero card below top bar

        # Target: clean 360x780 bare H5 without bezel and without simulated status bar
        tgt = Image.new("RGB", (360, 780), (254, 247, 238))
        d_tgt = ImageDraw.Draw(tgt)
        d_tgt.rectangle([30, 40, 330, 200], fill=(226, 90, 43))  # identical card when aligned without fake notch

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
            "rootGradients": [{"node": "div.bg", "backgroundImage": "radial-gradient(...)"}],
            "topControls": [{"node": "button.back", "x": 4, "y": 58, "w": 44, "h": 44, "bg": "rgba(0, 0, 0, 0)", "radius": "0px", "shadow": "none"}],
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
            "topControls": [{"node": "div.back", "x": 12, "y": 54, "w": 36, "h": 36, "bg": "rgb(255, 255, 255)", "radius": "50%", "shadow": "0 2px 8px rgba(0,0,0,.1)"}],
            "fixedOrSticky": [],
            "bottomOverlays": [{"node": "div.extra-bar", "text": "Extra", "yTop": 780, "h": 64, "w": 390}],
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


if __name__ == "__main__":
    unittest.main()
