"""Deterministic unit tests for extract_demo_bundle, audit_dom_parity, visual_diff_report, and record_motion_keyframes."""

from __future__ import annotations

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
import record_motion_keyframes  # noqa: E402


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

    def test_extract_demo_bundle_classifies_static_only_html(self):
        static_html = (
            "<!DOCTYPE html><html><head><style>"
            ".card{background:#fff;border-radius:16px;width:340px;transition:opacity .2s}"
            "@keyframes spin{to{transform:rotate(360deg)}}"
            "</style></head><body>"
            '<div class="shelf"><div class="card" data-key="about"><div class="list">Bio</div></div></div>'
            "</body></html>"
        )
        demo_path = self.work / "static_demo.html"
        demo_path.write_text(static_html, encoding="utf-8")
        out_dir = self.work / "static_out"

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
        self.assertEqual(summary["motion_mode"], "static_only")
        self.assertFalse(summary["has_motion"])
        self.assertEqual(summary["motion_triggers_count"], 0)
        self.assertGreaterEqual(summary["components_count"], 3)

        motion_inv = json.loads(
            (out_dir / "motion_inventory.json").read_text(encoding="utf-8")
        )
        self.assertEqual(motion_inv["motion_mode"], "static_only")
        self.assertFalse(motion_inv["has_motion"])
        self.assertTrue((out_dir / "component_inventory.json").is_file())
        self.assertTrue((out_dir / "component_inventory.md").is_file())

    def test_extract_demo_bundle_preserves_outer_inner_rules_and_motion_triggers(self):
        proto_html = """<!DOCTYPE html>
<html>
<head>
<style>
  .card { background: #fff; border-radius: 18px; width: 342px; box-shadow: 0 4px 16px rgba(0,0,0,.08); }
  .card > .stage { background: none!important; height: 184px; }
  .radar-fs { position: fixed; }
  @keyframes ringPulse { from { transform: scale(.8); } to { transform: scale(1.2); } }
</style>
</head>
<body>
  <div class="shelf">
    <div class="card" data-key="radar">
      <div class="stage"></div>
    </div>
  </div>
  <div class="radar-fs" id="radarHit"></div>
  <script>
    const sim = { ripples: [] };
    const MAX_RIPPLES = 4;
    function pushWaterRipple(x, y, t) {
      sim.ripples.push({ x, y, t });
      if (sim.ripples.length > MAX_RIPPLES) sim.ripples.shift();
    }
    function runPhysics() {
      const engine = Matter.Engine.create();
      engine.gravity.y = 1.2;
      Matter.Events.on(engine, "collisionStart", () => {});
      Matter.Runner.run(engine);
      requestAnimationFrame(runPhysics);
    }
    document.getElementById("radarHit").addEventListener("pointerdown", () => {
      document.body.classList.add("active");
    });
  </script>
</body>
</html>"""
        demo_path = self.work / "motion_demo.html"
        demo_path.write_text(proto_html, encoding="utf-8")
        out_dir = self.work / "motion_out"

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
        self.assertTrue(summary["has_motion"])
        self.assertEqual(summary["motion_mode"], "motion_gated")
        self.assertGreaterEqual(summary["motion_triggers_count"], 2)

        comp_inv = json.loads(
            (out_dir / "component_inventory.json").read_text(encoding="utf-8")
        )
        comps = comp_inv["subdocs"]["top_level"]["components"]
        by_node = {c["node"]: c for c in comps}
        self.assertIn("div.card", by_node)
        self.assertIn("div.stage", by_node)
        self.assertEqual(by_node["div.card"]["data_key"], "radar")
        self.assertEqual(by_node["div.card"]["width_hint"], "342px")
        self.assertTrue(by_node["div.card"]["matched_rules"]["outer"])
        self.assertEqual(
            by_node["div.card"]["matched_rules"]["outer"][0]["declarations"][
                "background"
            ],
            "#fff",
        )
        self.assertEqual(by_node["div.stage"]["parent"], "div.card")
        self.assertEqual(by_node["div.stage"]["height_hint"], "184px")
        self.assertTrue(by_node["div.stage"]["matched_rules"]["inner"])
        self.assertIn(
            "none!important",
            by_node["div.stage"]["matched_rules"]["inner"][0]["declarations"][
                "background"
            ],
        )

        comp_md = (out_dir / "component_inventory.md").read_text(encoding="utf-8")
        self.assertIn("motion_gated", comp_md)
        self.assertIn("outer:", comp_md)
        self.assertIn("inner:", comp_md)

        motion_inv = json.loads(
            (out_dir / "motion_inventory.json").read_text(encoding="utf-8")
        )
        self.assertTrue(motion_inv["has_motion"])
        self.assertEqual(motion_inv["motion_mode"], "motion_gated")
        categories = {
            t["category"] for t in motion_inv["subdocs"]["top_level"]["triggers"]
        }
        self.assertIn("modal_physics", categories)
        self.assertIn("multi_tap_canvas", categories)

    def _draw_ball_frame(self, cy: int, size=(200, 260)) -> Image.Image:
        img = Image.new("RGB", size, (254, 247, 238))
        draw = ImageDraw.Draw(img)
        draw.ellipse([72, cy - 28, 128, cy + 28], fill=(226, 90, 43))
        return img

    def _draw_ripple_frame(self, radii: list[int], size=(200, 260)) -> Image.Image:
        img = Image.new("RGB", size, (254, 247, 238))
        draw = ImageDraw.Draw(img)
        cx, cy = size[0] // 2, size[1] // 2
        for rad in radii:
            draw.ellipse(
                [cx - rad, cy - rad, cx + rad, cy + rad], outline=(226, 90, 43), width=8
            )
        return img

    def test_record_motion_detects_static_downgrade_of_motion(self):
        offsets = [0, 180, 450, 900]
        ref_frames = [self._draw_ball_frame(y) for y in (45, 98, 152, 206)]
        tgt_frames = [self._draw_ball_frame(45) for _ in offsets]
        heatmaps: list[Image.Image] = []

        metrics = record_motion_keyframes.evaluate_motion_pair(
            ref_frames,
            tgt_frames,
            offsets,
            action_type="tap",
            heatmaps_out=heatmaps,
        )
        categories = {f["category"]: f for f in metrics["findings"]}
        self.assertIn("static_downgrade_of_motion", categories)
        self.assertEqual(categories["static_downgrade_of_motion"]["severity"], "P0")
        self.assertFalse(metrics["passed"])
        self.assertGreaterEqual(metrics["max_ref_motion_pct"], 2.0)
        self.assertLess(metrics["max_tgt_motion_pct"], 0.6)

        filmstrip = record_motion_keyframes.compose_filmstrip(
            ref_frames,
            tgt_frames,
            metrics,
            title="Gravity Fall Parity",
            heatmaps=heatmaps,
        )
        self.assertGreater(filmstrip.width, 800)
        self.assertGreater(filmstrip.height, 780)

    def test_record_motion_detects_multi_tap_no_progression(self):
        offsets = [0, 180, 450, 900]
        ref_frames = [
            self._draw_ripple_frame([]),
            self._draw_ripple_frame([30]),
            self._draw_ripple_frame([30, 74]),
            self._draw_ripple_frame([30, 74, 92]),
        ]
        tgt_frames = [
            self._draw_ripple_frame([]),
            self._draw_ripple_frame([30]),
            self._draw_ripple_frame([30]),
            self._draw_ripple_frame([30]),
        ]
        metrics = record_motion_keyframes.evaluate_motion_pair(
            ref_frames,
            tgt_frames,
            offsets,
            action_type="multi_tap",
        )
        categories = {f["category"]: f for f in metrics["findings"]}
        self.assertIn("multi_tap_no_progression", categories)
        self.assertEqual(categories["multi_tap_no_progression"]["severity"], "P1")
        self.assertNotIn("static_downgrade_of_motion", categories)

    def test_record_motion_passes_synchronized_outer_ring_and_writes_filmstrip_and_webp(
        self,
    ):
        offsets = [0, 180, 450, 900]
        seq = [
            self._draw_ripple_frame([]),
            self._draw_ripple_frame([30]),
            self._draw_ripple_frame([30, 74]),
            self._draw_ripple_frame([30, 74, 92]),
        ]
        heatmaps: list[Image.Image] = []
        metrics = record_motion_keyframes.evaluate_motion_pair(
            seq,
            seq,
            offsets,
            action_type="multi_tap",
            heatmaps_out=heatmaps,
        )
        self.assertTrue(metrics["passed"])
        self.assertEqual(metrics["findings"], [])
        self.assertGreaterEqual(metrics["ref_outer_peak_pct"], 1.2)
        self.assertGreaterEqual(metrics["tgt_outer_peak_pct"], 1.2)
        self.assertGreaterEqual(metrics["ref_subsequent_motion_pct"], 1.2)
        self.assertGreaterEqual(metrics["tgt_subsequent_motion_pct"], 1.2)

        filmstrip_path = self.work / "motion_filmstrip.png"
        anim_path = self.work / "motion_preview.webp"
        panel = record_motion_keyframes.compose_filmstrip(
            seq,
            seq,
            metrics,
            title="Synchronized Ripple Pass",
            heatmaps=heatmaps,
            anim_out=anim_path,
        )
        panel.save(filmstrip_path, format="PNG")
        self.assertTrue(filmstrip_path.is_file())
        self.assertGreater(filmstrip_path.stat().st_size, 1000)
        self.assertTrue(anim_path.is_file())
        self.assertGreater(anim_path.stat().st_size, 500)
        with Image.open(anim_path) as anim_im:
            self.assertEqual(anim_im.format, "WEBP")
            self.assertEqual(getattr(anim_im, "n_frames", 1), 4)

    def test_extract_demo_bundle_ranks_trigger_hints_by_category(self):
        proto_html = """<!DOCTYPE html>
<html>
<head><style>.radar-fs{} .sign-fs{} .rd-pile{}</style></head>
<body>
  <button id="coverBtn">Cover</button>
  <button id="fpFsBadge">Badge</button>
  <div class="slot" data-key="radar"><div class="rd-pile"></div></div>
  <div class="slot" data-key="sign"><canvas id="signCanvas"></canvas><div id="signFsHit"></div></div>
  <div class="radar-fs" id="radarModal"></div>
  <script>
    const sim = { ripples: [] };
    function pushWaterRipple(x, y, t) {
      sim.ripples.push({ x, y, t });
      if (sim.ripples.length > 4) sim.ripples.shift();
    }
    const eng = Matter.Engine.create();
    Matter.Runner.run(eng);
    requestAnimationFrame(() => {});
    document.getElementById("radarModal").addEventListener("pointerdown", () => {
      document.body.classList.add("active");
    });
  </script>
</body>
</html>"""
        import extract_demo_bundle

        motion = extract_demo_bundle.detect_motion_specs(proto_html, "demo", "")
        by_cat = {t["category"]: t["trigger_hints"] for t in motion["triggers"]}

        self.assertTrue(by_cat["modal_physics"])
        self.assertNotIn("#coverBtn", by_cat["modal_physics"][:3])
        self.assertNotIn("#fpFsBadge", by_cat["modal_physics"][:3])
        self.assertTrue(
            any("radar" in h or "pile" in h for h in by_cat["modal_physics"][:3])
        )
        self.assertIn('[data-key="radar"]', by_cat["modal_physics"])

        self.assertTrue(
            any(
                "sign" in h or "canvas" in h or "hit" in h.lower()
                for h in by_cat["multi_tap_canvas"][:3]
            )
        )
        self.assertIn('[data-key="sign"]', by_cat["multi_tap_canvas"])

        self.assertTrue(
            any("pile" in h or "slot" in h for h in by_cat["drag_reorder"][:3])
        )

    def test_record_motion_parses_ref_viewport_trigger_pos_and_setup_steps(self):
        argv = [
            "record_motion_keyframes.py",
            "--ref-url",
            "https://example.com/ref",
            "--target-url",
            "https://example.com/tgt",
            "--viewport-width",
            "390",
            "--viewport-height",
            "844",
            "--ref-viewport-width",
            "1280",
            "--ref-viewport-height",
            "960",
            "--ref-trigger-pos",
            "0.18,0.08",
            "--target-trigger-pos",
            "24,14",
            "--ref-setup",
            ".slot[data-key='radar'] article.front@0.15,0.08",
            "--out",
            str(self.work / "out.png"),
        ]
        old_argv = sys.argv
        try:
            sys.argv = argv
            args = record_motion_keyframes.parse_args()
        finally:
            sys.argv = old_argv

        self.assertEqual(args.ref_viewport_width, 1280)
        self.assertEqual(args.ref_viewport_height, 960)
        self.assertEqual(args.viewport_width, 390)
        self.assertEqual(args.viewport_height, 844)
        self.assertEqual(
            record_motion_keyframes._parse_pos(args.ref_trigger_pos), (0.18, 0.08)
        )
        self.assertEqual(
            record_motion_keyframes._parse_pos(args.target_trigger_pos), (24.0, 14.0)
        )

        steps_inline = record_motion_keyframes._parse_setup_steps(args.ref_setup)
        self.assertEqual(len(steps_inline), 1)
        self.assertEqual(
            steps_inline[0]["selector"], ".slot[data-key='radar'] article.front"
        )
        self.assertEqual(steps_inline[0]["pos"], (0.15, 0.08))
        self.assertFalse(steps_inline[0]["force"])
        self.assertEqual(steps_inline[0]["wait_ms"], 320)

        steps_json = record_motion_keyframes._parse_setup_steps(
            json.dumps(
                [
                    {
                        "selector": ".slot[data-key='sign']",
                        "pos": [0.2, 0.1],
                        "force": True,
                        "wait_ms": 500,
                    }
                ]
            )
        )
        self.assertEqual(steps_json[0]["pos"], (0.2, 0.1))
        self.assertTrue(steps_json[0]["force"])
        self.assertEqual(steps_json[0]["wait_ms"], 500)

        box = {"x": 100.0, "y": 200.0, "width": 200.0, "height": 100.0}
        self.assertEqual(
            record_motion_keyframes._resolve_box_point(box, None), (200.0, 250.0)
        )
        self.assertEqual(
            record_motion_keyframes._resolve_box_point(box, (0.18, 0.08)),
            (136.0, 208.0),
        )
        self.assertEqual(
            record_motion_keyframes._resolve_box_point(box, (24.0, 14.0)),
            (124.0, 214.0),
        )


if __name__ == "__main__":
    unittest.main()
