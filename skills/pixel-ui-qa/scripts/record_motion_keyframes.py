#!/usr/bin/env python3
"""Playwright motion & keyframe parity auditor for interactive UI animations.

Captures aligned time-series screenshots (plus optional WebM video and animated WebP)
across Reference and Target URLs under `tap`, `multi_tap`, `drag`, or `idle` actions,
computes intra-sequence motion energy, outer radial dispersion, and YIQ frame deltas,
and renders a 3-row filmstrip comparison PNG (`Reference | Target | YIQ Heatmap`).
"""

from __future__ import annotations

import argparse
import base64
import io
import json
import math
import re
import shutil
import sys
import tempfile
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import numpy as np
from PIL import Image, ImageDraw

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from visual_diff_report import (  # noqa: E402
    align_images,
    build_heatmap_image,
    compute_yiq_delta,
    find_top_hotspots,
    load_cjk_font,
    trim_outer_bezel,
)

DEFAULT_SAMPLE_MS = "0,180,450,900,1500"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Record interactive motion keyframes and audit Reference vs Target motion parity."
    )
    parser.add_argument(
        "--ref-url", help="Reference HTML/Demo URL (http://, https://, or file path)."
    )
    parser.add_argument(
        "--ref-frame", help="Optional iframe selector inside Reference URL."
    )
    parser.add_argument(
        "--ref-scope",
        help="Optional CSS container selector inside Reference (e.g. .phone).",
    )
    parser.add_argument(
        "--target-url", help="Target web/H5 URL (http://, https://, or file path)."
    )
    parser.add_argument(
        "--target-scope", help="Optional CSS container selector inside Target."
    )
    parser.add_argument(
        "--actions-json", help="Optional JSON action & target config path."
    )
    parser.add_argument(
        "--action",
        choices=["tap", "multi_tap", "drag", "idle"],
        default=None,
        help="Motion interaction type (default: tap).",
    )
    parser.add_argument("--ref-trigger", help="Trigger CSS selector inside Reference.")
    parser.add_argument("--target-trigger", help="Trigger CSS selector inside Target.")
    parser.add_argument(
        "--ref-trigger-pos",
        default=None,
        help="Optional click position `x,y` inside Reference trigger box (0<v<=1 fraction, >1 px).",
    )
    parser.add_argument(
        "--target-trigger-pos",
        default=None,
        help="Optional click position `x,y` inside Target trigger box (0<v<=1 fraction, >1 px).",
    )
    parser.add_argument(
        "--ref-setup",
        action="append",
        help="Optional pre-trigger click selector(s) in Reference (supports `@x,y` suffix or JSON list).",
    )
    parser.add_argument(
        "--target-setup",
        action="append",
        help="Optional pre-trigger click selector(s) in Target (supports `@x,y` suffix or JSON list).",
    )
    parser.add_argument(
        "--tap-count",
        type=int,
        default=None,
        help="Number of taps for multi_tap (default: 3).",
    )
    parser.add_argument(
        "--tap-interval-ms",
        type=int,
        default=None,
        help="Interval between multi-taps in ms (default: 250).",
    )
    parser.add_argument(
        "--drag-delta", help="Drag offset `dx,dy` in px (default: 120,-80)."
    )
    parser.add_argument(
        "--sample-ms",
        default=None,
        help=f"Comma-separated sampling offsets in ms (default: {DEFAULT_SAMPLE_MS}).",
    )
    parser.add_argument("--viewport-width", type=int, default=390)
    parser.add_argument("--viewport-height", type=int, default=844)
    parser.add_argument(
        "--ref-viewport-width",
        type=int,
        default=None,
        help="Optional Reference context viewport width (defaults to --viewport-width).",
    )
    parser.add_argument(
        "--ref-viewport-height",
        type=int,
        default=None,
        help="Optional Reference context viewport height (defaults to --viewport-height).",
    )
    parser.add_argument(
        "--wait-ms", type=int, default=1000, help="Post-load settle delay in ms."
    )
    parser.add_argument("--auto-trim-bezel", action="store_true")
    parser.add_argument("--crop-ref-top-frac", type=float, default=0.0)
    parser.add_argument("--crop-target-top-frac", type=float, default=0.0)
    parser.add_argument("--mask-top-frac", type=float, default=0.0)
    parser.add_argument("--yiq-threshold", type=float, default=0.06)
    parser.add_argument(
        "--out", required=True, help="Output 3-row filmstrip comparison PNG path."
    )
    parser.add_argument("--metrics-out", help="Optional output metrics JSON path.")
    parser.add_argument(
        "--frames-dir", help="Optional directory to save individual aligned frame PNGs."
    )
    parser.add_argument(
        "--video-dir",
        help="Optional directory to save reference_motion.webm & target_motion.webm.",
    )
    parser.add_argument(
        "--anim-out", help="Optional output animated WebP side-by-side preview path."
    )
    parser.add_argument("--title", default=None, help="Filmstrip banner title.")
    return parser.parse_args()


def _resolve_url(url: str) -> str:
    candidate = url.strip()
    if "://" not in candidate and Path(candidate).exists():
        candidate = Path(candidate).resolve().as_uri()
    parsed = urlparse(candidate)
    if parsed.scheme not in {"http", "https", "file"}:
        raise ValueError(f"Unsupported URL scheme: {url}")
    return candidate


def _parse_sample_ms(raw: str | list[int] | None) -> list[int]:
    if raw is None:
        raw = DEFAULT_SAMPLE_MS
    if isinstance(raw, list):
        vals = sorted({max(0, int(x)) for x in raw})
    else:
        vals = sorted(
            {max(0, int(part.strip())) for part in str(raw).split(",") if part.strip()}
        )
    return vals or [0, 180, 450, 900, 1500]


def _parse_pos(raw: Any) -> tuple[float, float] | None:
    if raw is None or raw == "":
        return None
    if isinstance(raw, (list, tuple)) and len(raw) == 2:
        return (float(raw[0]), float(raw[1]))
    parts = [p.strip() for p in str(raw).split(",") if p.strip()]
    if len(parts) != 2:
        raise ValueError(f"Invalid position value: {raw!r}; expected x,y")
    return (float(parts[0]), float(parts[1]))


def _resolve_box_point(
    box: dict[str, float], pos: tuple[float, float] | None
) -> tuple[float, float]:
    w = float(box["width"])
    h = float(box["height"])
    x0 = float(box["x"])
    y0 = float(box["y"])
    if pos is None:
        return (x0 + w / 2.0, y0 + h / 2.0)
    px, py = pos
    ox = (w * px) if (0.0 < px <= 1.0) else px
    oy = (h * py) if (0.0 < py <= 1.0) else py
    min_x = x0 + (1.0 if w > 2.0 else 0.0)
    max_x = x0 + max(1.0, w - 1.0) if w > 2.0 else x0 + w
    min_y = y0 + (1.0 if h > 2.0 else 0.0)
    max_y = y0 + max(1.0, h - 1.0) if h > 2.0 else y0 + h
    return (min(max_x, max(min_x, x0 + ox)), min(max_y, max(min_y, y0 + oy)))


def _split_selector_with_pos(text: str) -> tuple[str, tuple[float, float] | None]:
    stripped = text.strip()
    m = re.match(r"^(.*?)@\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*$", stripped)
    if not m:
        return stripped, None
    sel = m.group(1).strip()
    if not sel:
        return stripped, None
    return sel, (float(m.group(2)), float(m.group(3)))


def _split_selector_string(text: str) -> list[str]:
    out: list[str] = []
    buf: list[str] = []
    bracket = 0
    paren = 0
    quote: str | None = None
    for ch in text:
        if quote:
            buf.append(ch)
            if ch == quote:
                quote = None
        elif ch in ("'", '"'):
            quote = ch
            buf.append(ch)
        elif ch == "[":
            bracket += 1
            buf.append(ch)
        elif ch == "]":
            bracket = max(0, bracket - 1)
            buf.append(ch)
        elif ch == "(":
            paren += 1
            buf.append(ch)
        elif ch == ")":
            paren = max(0, paren - 1)
            buf.append(ch)
        elif ch in (",", "\n", ";") and bracket == 0 and paren == 0:
            cur = "".join(buf)
            if ch == "," and re.search(r"@\s*-?\d+(?:\.\d+)?$", cur):
                buf.append(ch)
                continue
            item = cur.strip()
            if item:
                out.append(item)
            buf.clear()
        else:
            buf.append(ch)
    tail = "".join(buf).strip()
    if tail:
        out.append(tail)
    return out


def _parse_setup_steps(raw: Any) -> list[dict[str, Any]]:
    if not raw:
        return []
    items: list[Any] = []
    if isinstance(raw, str):
        stripped = raw.strip()
        if stripped.startswith("["):
            parsed = json.loads(stripped)
            items = parsed if isinstance(parsed, list) else [parsed]
        else:
            items = _split_selector_string(stripped)
    elif isinstance(raw, list):
        for entry in raw:
            if isinstance(entry, str) and entry.strip().startswith("["):
                parsed = json.loads(entry.strip())
                items.extend(parsed if isinstance(parsed, list) else [parsed])
            elif isinstance(entry, str):
                items.extend(_split_selector_string(entry))
            else:
                items.append(entry)

    steps: list[dict[str, Any]] = []
    for entry in items:
        if isinstance(entry, str) and entry.strip():
            sel, pos = _split_selector_with_pos(entry)
            steps.append(
                {
                    "type": "click",
                    "selector": sel,
                    "pos": pos,
                    "force": False,
                    "wait_ms": 320,
                }
            )
        elif isinstance(entry, dict) and entry.get("selector"):
            step_type = str(entry.get("type", "click")).lower()
            if step_type != "click":
                raise ValueError(f"Unsupported setup step type: {step_type}")
            sel, inline_pos = _split_selector_with_pos(str(entry["selector"]))
            pos = (
                _parse_pos(entry.get("pos"))
                if entry.get("pos") is not None
                else inline_pos
            )
            steps.append(
                {
                    "type": "click",
                    "selector": sel,
                    "pos": pos,
                    "force": bool(entry.get("force", False)),
                    "wait_ms": max(0, int(entry.get("wait_ms", 320))),
                }
            )
    return steps


def _parse_drag_delta(raw: Any) -> tuple[float, float]:
    if raw is None:
        return (120.0, -80.0)
    if isinstance(raw, (list, tuple)) and len(raw) == 2:
        return (float(raw[0]), float(raw[1]))
    parts = [p.strip() for p in str(raw).split(",") if p.strip()]
    if len(parts) != 2:
        raise ValueError(f"Invalid --drag-delta value: {raw!r}; expected dx,dy")
    return (float(parts[0]), float(parts[1]))


def _crop_top(img: Image.Image, frac: float) -> Image.Image:
    if frac <= 0.0:
        return img
    crop_y = min(img.height // 3, int(round(img.height * frac)))
    return img.crop((0, crop_y, img.width, img.height)) if crop_y > 0 else img


def _normalize_sequence_pairs(
    ref_raw: list[Image.Image],
    tgt_raw: list[Image.Image],
    *,
    auto_trim_bezel: bool = False,
    crop_ref_top_frac: float = 0.0,
    crop_target_top_frac: float = 0.0,
) -> tuple[list[Image.Image], list[Image.Image]]:
    aligned_refs: list[Image.Image] = []
    aligned_tgts: list[Image.Image] = []
    for ref_im, tgt_im in zip(ref_raw, tgt_raw):
        r = (
            trim_outer_bezel(ref_im.convert("RGB"))
            if auto_trim_bezel
            else ref_im.convert("RGB")
        )
        t = (
            trim_outer_bezel(tgt_im.convert("RGB"))
            if auto_trim_bezel
            else tgt_im.convert("RGB")
        )
        r = _crop_top(r, crop_ref_top_frac)
        t = _crop_top(t, crop_target_top_frac)
        r_al, t_al, _ = align_images(r, t)
        aligned_refs.append(r_al)
        aligned_tgts.append(t_al)

    common_w = min(im.width for im in aligned_refs + aligned_tgts)
    common_h = min(im.height for im in aligned_refs + aligned_tgts)
    norm_refs = [im.crop((0, 0, common_w, common_h)) for im in aligned_refs]
    norm_tgts = [im.crop((0, 0, common_w, common_h)) for im in aligned_tgts]
    return norm_refs, norm_tgts


def _locate_context(page, frame_sel: str | None):
    if not frame_sel:
        return page
    iframe = page.locator(frame_sel).first
    iframe.wait_for(state="attached", timeout=10000)
    handle = iframe.element_handle()
    frame = handle.content_frame() if handle else None
    if frame is None:
        raise RuntimeError(
            f"Unable to resolve iframe content_frame for selector: {frame_sel}"
        )
    return frame


def _get_visible_box(
    page, loc, viewport_width: int, viewport_height: int
) -> dict[str, float] | None:
    box = loc.bounding_box()
    if box is None:
        loc.scroll_into_view_if_needed(timeout=5000)
        page.wait_for_timeout(80)
        return loc.bounding_box()
    offscreen = (
        box["y"] < 0
        or box["x"] < 0
        or (box["y"] + box["height"]) > viewport_height
        or (box["x"] + box["width"]) > viewport_width
    )
    if offscreen:
        loc.scroll_into_view_if_needed(timeout=5000)
        page.wait_for_timeout(80)
        box = loc.bounding_box()
    return box


def _capture_single_side(
    browser,
    *,
    url: str,
    scope_sel: str | None,
    frame_sel: str | None,
    trigger_sel: str | None,
    trigger_pos: tuple[float, float] | None,
    setup_steps: list[dict[str, Any]],
    action_type: str,
    tap_count: int,
    tap_interval_ms: int,
    drag_delta: tuple[float, float],
    sample_ms: list[int],
    wait_ms: int,
    viewport_width: int,
    viewport_height: int,
    video_dest: Path | None,
) -> list[Image.Image]:
    """Run an interactive motion sequence in an isolated Playwright context and return raw PNG frames."""
    ctx_kwargs: dict[str, Any] = {
        "viewport": {"width": viewport_width, "height": viewport_height},
        "device_scale_factor": 2,
    }
    tmp_vid_dir: tempfile.TemporaryDirectory[str] | None = None
    if video_dest is not None:
        tmp_vid_dir = tempfile.TemporaryDirectory()
        ctx_kwargs["record_video_dir"] = tmp_vid_dir.name
        ctx_kwargs["record_video_size"] = {
            "width": viewport_width,
            "height": viewport_height,
        }

    context = browser.new_context(**ctx_kwargs)
    page_video = None
    frames: list[Image.Image] = []
    try:
        page = context.new_page()
        page_video = page.video
        page.goto(_resolve_url(url), wait_until="domcontentloaded", timeout=20000)
        page.wait_for_timeout(wait_ms)
        eval_ctx = _locate_context(page, frame_sel)

        for step in setup_steps:
            loc = eval_ctx.locator(step["selector"]).first
            loc.wait_for(state="attached", timeout=10000)
            box = _get_visible_box(page, loc, viewport_width, viewport_height)
            step_pos = step.get("pos")
            if step.get("force"):
                if box and step_pos is not None:
                    tx, ty = _resolve_box_point(box, step_pos)
                    loc.click(
                        force=True,
                        position={"x": tx - box["x"], "y": ty - box["y"]},
                    )
                else:
                    loc.click(force=True)
            elif box:
                tx, ty = _resolve_box_point(box, step_pos)
                page.mouse.click(tx, ty)
            else:
                loc.click(force=True)
            page.wait_for_timeout(step.get("wait_ms", 320))

        trigger_box = None
        if trigger_sel:
            trig = eval_ctx.locator(trigger_sel).first
            trig.wait_for(state="attached", timeout=10000)
            trigger_box = _get_visible_box(page, trig, viewport_width, viewport_height)

        scope_loc = eval_ctx.locator(scope_sel).first if scope_sel else None
        scope_clip = scope_loc.bounding_box() if scope_loc is not None else None
        cdp = context.new_cdp_session(page)

        def snap() -> None:
            clip = scope_clip
            if clip is None and scope_loc is not None:
                clip = scope_loc.bounding_box()
            try:
                cdp_args: dict[str, Any] = {"format": "png", "fromSurface": True}
                if clip is not None and clip["width"] > 1 and clip["height"] > 1:
                    cdp_args["clip"] = {
                        "x": float(clip["x"]),
                        "y": float(clip["y"]),
                        "width": float(clip["width"]),
                        "height": float(clip["height"]),
                        "scale": 2.0,
                    }
                raw_bytes = base64.b64decode(
                    cdp.send("Page.captureScreenshot", cdp_args)["data"]
                )
            except Exception:
                raw_bytes = (
                    scope_loc.screenshot(type="png", animations="allow", timeout=8000)
                    if scope_loc is not None
                    else page.screenshot(type="png", animations="allow", timeout=8000)
                )
            frames.append(Image.open(io.BytesIO(raw_bytes)).convert("RGB"))

        events: list[tuple[int, int, Any]] = []
        for idx, offset in enumerate(sample_ms):
            # Capture t=0 baseline before dispatching triggers at t=0; capture t>0 after triggers at same ms.
            prio = 0 if offset == 0 else 2
            events.append((offset, prio, ("snap", idx)))

        if action_type == "tap" and trigger_box:
            tx, ty = _resolve_box_point(trigger_box, trigger_pos)
            events.append((0, 1, ("click", tx, ty)))
        elif action_type == "multi_tap" and trigger_box:
            cx, cy = _resolve_box_point(trigger_box, trigger_pos)
            radius = min(
                22.0, max(4.0, min(trigger_box["width"], trigger_box["height"]) * 0.14)
            )
            min_x, max_x = (
                trigger_box["x"] + 3.0,
                trigger_box["x"] + trigger_box["width"] - 3.0,
            )
            min_y, max_y = (
                trigger_box["y"] + 3.0,
                trigger_box["y"] + trigger_box["height"] - 3.0,
            )
            for tap_idx in range(max(1, tap_count)):
                if tap_idx == 0:
                    tx, ty = cx, cy
                else:
                    angle = (2.0 * math.pi * tap_idx) / max(1, tap_count)
                    tx = min(max_x, max(min_x, cx + radius * math.cos(angle)))
                    ty = min(max_y, max(min_y, cy + radius * math.sin(angle)))
                events.append((tap_idx * max(1, tap_interval_ms), 1, ("click", tx, ty)))
        elif action_type == "drag" and trigger_box:
            cx, cy = _resolve_box_point(trigger_box, trigger_pos)
            dx, dy = drag_delta
            events.append((0, 1, ("drag_start", cx, cy)))
            steps = 6
            for s_idx in range(1, steps + 1):
                frac = s_idx / steps
                events.append(
                    (s_idx * 36, 1, ("drag_move", cx + dx * frac, cy + dy * frac))
                )
            events.append((steps * 36 + 20, 1, ("drag_end",)))

        events.sort(key=lambda item: (item[0], item[1]))
        t0 = time.monotonic()
        for offset_ms, _prio, payload in events:
            elapsed_ms = (time.monotonic() - t0) * 1000.0
            rem = offset_ms - elapsed_ms
            if rem > 2.0:
                page.wait_for_timeout(int(round(rem)))
            kind = payload[0]
            if kind == "snap":
                snap()
            elif kind == "click":
                page.mouse.click(payload[1], payload[2])
            elif kind == "drag_start":
                page.mouse.move(payload[1], payload[2])
                page.mouse.down()
            elif kind == "drag_move":
                page.mouse.move(payload[1], payload[2])
            elif kind == "drag_end":
                page.mouse.up()

        if video_dest is not None:
            page.wait_for_timeout(120)
    finally:
        context.close()
        if video_dest is not None and page_video is not None:
            try:
                src_vid = Path(page_video.path())
                if src_vid.exists():
                    video_dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src_vid, video_dest)
            except Exception:
                pass
        if tmp_vid_dir is not None:
            tmp_vid_dir.cleanup()

    return frames


def capture_motion_frames(
    *,
    ref_url: str,
    target_url: str,
    ref_frame: str | None = None,
    ref_scope: str | None = None,
    target_scope: str | None = None,
    action_type: str = "tap",
    ref_trigger: str | None = None,
    target_trigger: str | None = None,
    ref_trigger_pos: tuple[float, float] | None = None,
    target_trigger_pos: tuple[float, float] | None = None,
    ref_setup: list[dict[str, Any]] | None = None,
    target_setup: list[dict[str, Any]] | None = None,
    tap_count: int = 3,
    tap_interval_ms: int = 250,
    drag_delta: tuple[float, float] = (120.0, -80.0),
    sample_ms: list[int] | None = None,
    viewport_width: int = 390,
    viewport_height: int = 844,
    ref_viewport_width: int | None = None,
    ref_viewport_height: int | None = None,
    wait_ms: int = 1000,
    auto_trim_bezel: bool = False,
    crop_ref_top_frac: float = 0.0,
    crop_target_top_frac: float = 0.0,
    video_dir: Path | str | None = None,
) -> tuple[list[Image.Image], list[Image.Image], dict[str, str]]:
    """Capture aligned Reference and Target motion sequences in separate isolated browser contexts."""
    from playwright.sync_api import sync_playwright

    offsets = sample_ms or [0, 180, 450, 900, 1500]
    vid_root = Path(video_dir).resolve() if video_dir else None
    ref_vid = (vid_root / "reference_motion.webm") if vid_root else None
    tgt_vid = (vid_root / "target_motion.webm") if vid_root else None
    eff_ref_vw = ref_viewport_width or viewport_width
    eff_ref_vh = ref_viewport_height or viewport_height

    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            ref_raw = _capture_single_side(
                browser,
                url=ref_url,
                scope_sel=ref_scope,
                frame_sel=ref_frame,
                trigger_sel=ref_trigger,
                trigger_pos=ref_trigger_pos,
                setup_steps=ref_setup or [],
                action_type=action_type,
                tap_count=tap_count,
                tap_interval_ms=tap_interval_ms,
                drag_delta=drag_delta,
                sample_ms=offsets,
                wait_ms=wait_ms,
                viewport_width=eff_ref_vw,
                viewport_height=eff_ref_vh,
                video_dest=ref_vid,
            )
            tgt_raw = _capture_single_side(
                browser,
                url=target_url,
                scope_sel=target_scope,
                frame_sel=None,
                trigger_sel=target_trigger,
                trigger_pos=target_trigger_pos,
                setup_steps=target_setup or [],
                action_type=action_type,
                tap_count=tap_count,
                tap_interval_ms=tap_interval_ms,
                drag_delta=drag_delta,
                sample_ms=offsets,
                wait_ms=wait_ms,
                viewport_width=viewport_width,
                viewport_height=viewport_height,
                video_dest=tgt_vid,
            )
        finally:
            browser.close()

    norm_refs, norm_tgts = _normalize_sequence_pairs(
        ref_raw,
        tgt_raw,
        auto_trim_bezel=auto_trim_bezel,
        crop_ref_top_frac=crop_ref_top_frac,
        crop_target_top_frac=crop_target_top_frac,
    )
    videos: dict[str, str] = {}
    if ref_vid and ref_vid.exists():
        videos["reference_video"] = str(ref_vid)
    if tgt_vid and tgt_vid.exists():
        videos["target_video"] = str(tgt_vid)
    return norm_refs, norm_tgts, videos


def evaluate_motion_pair(
    ref_frames: list[Image.Image],
    tgt_frames: list[Image.Image],
    sample_ms: list[int] | None = None,
    *,
    action_type: str = "tap",
    yiq_threshold: float = 0.06,
    mask_top_frac: float = 0.0,
    heatmaps_out: list[Image.Image] | None = None,
) -> dict[str, Any]:
    """Compute per-frame visual diff, inter-frame motion %, outer dispersion, and parity findings."""
    if not ref_frames or len(ref_frames) != len(tgt_frames):
        raise ValueError("ref_frames and tgt_frames must be non-empty and equal length")

    norm_refs, norm_tgts = _normalize_sequence_pairs(ref_frames, tgt_frames)
    offsets = (
        list(sample_ms)
        if sample_ms and len(sample_ms) == len(norm_refs)
        else [i * 250 for i in range(len(norm_refs))]
    )

    ref_arrs = [np.asarray(im, dtype=np.float32) for im in norm_refs]
    tgt_arrs = [np.asarray(im, dtype=np.float32) for im in norm_tgts]
    h, w, _ = ref_arrs[0].shape
    mask_top_px = max(0, min(h // 3, int(round(h * max(0.0, mask_top_frac)))))
    eval_slice = slice(mask_top_px, h)

    cy, cx = h / 2.0, w / 2.0
    radius = 0.32 * min(w, h)
    yy, xx = np.ogrid[:h, :w]
    outer_mask = ((xx - cx) ** 2 + (yy - cy) ** 2) > (radius**2)
    if mask_top_px > 0:
        outer_mask[:mask_top_px, :] = False

    ref_frame_deltas_pct: list[float] = []
    tgt_frame_deltas_pct: list[float] = []
    ref_outer_list: list[float] = []
    tgt_outer_list: list[float] = []
    frame_records: list[dict[str, Any]] = []

    for idx in range(len(norm_refs)):
        yiq_pair = compute_yiq_delta(ref_arrs[idx], tgt_arrs[idx])
        diff_mask = yiq_pair > yiq_threshold
        diff_pct = round(float(diff_mask[eval_slice, :].mean() * 100.0), 2)
        hotspots = find_top_hotspots(diff_mask, mask_top_px)

        if heatmaps_out is not None:
            heatmaps_out.append(
                build_heatmap_image(
                    tgt_arrs[idx], yiq_pair, diff_mask, mask_top_px, hotspots
                )
            )

        ref_delta = 0.0
        tgt_delta = 0.0
        ref_outer = 0.0
        tgt_outer = 0.0
        if idx >= 1:
            ref_step_mask = (
                compute_yiq_delta(ref_arrs[idx - 1], ref_arrs[idx]) > yiq_threshold
            )
            tgt_step_mask = (
                compute_yiq_delta(tgt_arrs[idx - 1], tgt_arrs[idx]) > yiq_threshold
            )
            ref_delta = round(float(ref_step_mask[eval_slice, :].mean() * 100.0), 2)
            tgt_delta = round(float(tgt_step_mask[eval_slice, :].mean() * 100.0), 2)
            ref_frame_deltas_pct.append(ref_delta)
            tgt_frame_deltas_pct.append(tgt_delta)

            if outer_mask.any():
                ref_vs_0 = compute_yiq_delta(ref_arrs[0], ref_arrs[idx]) > yiq_threshold
                tgt_vs_0 = compute_yiq_delta(tgt_arrs[0], tgt_arrs[idx]) > yiq_threshold
                ref_outer = round(float(ref_vs_0[outer_mask].mean() * 100.0), 2)
                tgt_outer = round(float(tgt_vs_0[outer_mask].mean() * 100.0), 2)
            ref_outer_list.append(ref_outer)
            tgt_outer_list.append(tgt_outer)

        frame_records.append(
            {
                "index": idx,
                "ms": offsets[idx],
                "diff_pct": diff_pct,
                "ref_delta_pct": ref_delta,
                "tgt_delta_pct": tgt_delta,
                "ref_outer_pct": ref_outer,
                "tgt_outer_pct": tgt_outer,
                "hotspots": hotspots,
            }
        )

    max_ref_motion_pct = round(max(ref_frame_deltas_pct, default=0.0), 2)
    max_tgt_motion_pct = round(max(tgt_frame_deltas_pct, default=0.0), 2)
    mean_ref_motion_pct = round(
        float(np.mean(ref_frame_deltas_pct)) if ref_frame_deltas_pct else 0.0, 2
    )
    mean_tgt_motion_pct = round(
        float(np.mean(tgt_frame_deltas_pct)) if tgt_frame_deltas_pct else 0.0, 2
    )

    ref_outer_peak_pct = round(max(ref_outer_list, default=0.0), 2)
    tgt_outer_peak_pct = round(max(tgt_outer_list, default=0.0), 2)

    ref_subseq_list = ref_frame_deltas_pct[1:] if len(norm_refs) >= 3 else []
    tgt_subseq_list = tgt_frame_deltas_pct[1:] if len(norm_refs) >= 3 else []
    ref_subsequent_motion_pct = round(max(ref_subseq_list, default=0.0), 2)
    tgt_subsequent_motion_pct = round(max(tgt_subseq_list, default=0.0), 2)

    diff_vals = [f["diff_pct"] for f in frame_records]
    worst_frame_diff_pct = round(max(diff_vals, default=0.0), 2)
    mean_frame_diff_pct = round(float(np.mean(diff_vals)) if diff_vals else 0.0, 2)

    findings: list[dict[str, str]] = []
    if max_ref_motion_pct >= 2.0 and max_tgt_motion_pct < 0.6:
        findings.append(
            {
                "severity": "P0",
                "category": "static_downgrade_of_motion",
                "detail": (
                    f"Reference exhibits active motion across frames (max_ref_motion_pct={max_ref_motion_pct}%), "
                    f"while Target remains effectively frozen (max_tgt_motion_pct={max_tgt_motion_pct}%)."
                ),
            }
        )

    if action_type == "multi_tap" and len(norm_refs) >= 3:
        if (ref_subsequent_motion_pct >= 1.2 or ref_outer_peak_pct >= 1.2) and (
            tgt_subsequent_motion_pct < 0.35 or tgt_outer_peak_pct < 0.35
        ):
            findings.append(
                {
                    "severity": "P1",
                    "category": "multi_tap_no_progression",
                    "detail": (
                        f"Reference shows progressive/outer multi-tap expansion (subsequent={ref_subsequent_motion_pct}%, "
                        f"outer_peak={ref_outer_peak_pct}%), while Target stalls or stays trapped in center "
                        f"(subsequent={tgt_subsequent_motion_pct}%, outer_peak={tgt_outer_peak_pct}%)."
                    ),
                }
            )

    if worst_frame_diff_pct > 25.0:
        findings.append(
            {
                "severity": "P1",
                "category": "motion_keyframe_visual_drift",
                "detail": f"Worst aligned keyframe YIQ diff is {worst_frame_diff_pct}% (> 25.0% threshold).",
            }
        )

    return {
        "action_type": action_type,
        "yiq_threshold": yiq_threshold,
        "frame_count": len(norm_refs),
        "compared_size": [w, h],
        "mask_top_px": mask_top_px,
        "sample_ms": offsets,
        "ref_frame_deltas_pct": ref_frame_deltas_pct,
        "tgt_frame_deltas_pct": tgt_frame_deltas_pct,
        "max_ref_motion_pct": max_ref_motion_pct,
        "max_tgt_motion_pct": max_tgt_motion_pct,
        "mean_ref_motion_pct": mean_ref_motion_pct,
        "mean_tgt_motion_pct": mean_tgt_motion_pct,
        "ref_outer_peak_pct": ref_outer_peak_pct,
        "tgt_outer_peak_pct": tgt_outer_peak_pct,
        "ref_subsequent_motion_pct": ref_subsequent_motion_pct,
        "tgt_subsequent_motion_pct": tgt_subsequent_motion_pct,
        "worst_frame_diff_pct": worst_frame_diff_pct,
        "mean_frame_diff_pct": mean_frame_diff_pct,
        "frames": frame_records,
        "findings": findings,
        "passed": len(findings) == 0,
    }


def _save_anim_webp(
    ref_frames: list[Image.Image],
    tgt_frames: list[Image.Image],
    metrics: dict[str, Any],
    dest: Path,
) -> None:
    w, h = ref_frames[0].size
    gap = max(12, w // 24)
    banner_h = max(34, w // 10)
    f_lbl = load_cjk_font(max(13, w // 24))
    step_diffs = [
        metrics["sample_ms"][i] - metrics["sample_ms"][i - 1]
        for i in range(1, len(metrics["sample_ms"]))
        if metrics["sample_ms"][i] > metrics["sample_ms"][i - 1]
    ]
    step_ms = int(round(sum(step_diffs) / len(step_diffs))) if step_diffs else 250
    duration = max(180, step_ms)

    anim_pages: list[Image.Image] = []
    for k, (r_im, t_im) in enumerate(zip(ref_frames, tgt_frames)):
        frame_info = metrics["frames"][k]
        page = Image.new("RGB", (w * 2 + gap, h + banner_h), (247, 243, 236))
        draw = ImageDraw.Draw(page)
        draw.text(
            (8, 8),
            f"T{k} ({frame_info['ms']}ms)  Diff: {frame_info['diff_pct']:.2f}%  |  Ref vs Target",
            fill=(31, 27, 22),
            font=f_lbl,
        )
        page.paste(r_im.convert("RGB"), (0, banner_h))
        page.paste(t_im.convert("RGB"), (w + gap, banner_h))
        anim_pages.append(page)

    dest.parent.mkdir(parents=True, exist_ok=True)
    anim_pages[0].save(
        dest,
        format="WEBP",
        save_all=True,
        append_images=anim_pages[1:],
        duration=duration,
        loop=0,
    )


def compose_filmstrip(
    ref_frames: list[Image.Image],
    tgt_frames: list[Image.Image],
    metrics: dict[str, Any],
    title: str = "Motion & Keyframe Parity Audit",
    heatmaps: list[Image.Image] | None = None,
    mask_top_px: int = 0,
    anim_out: Path | str | None = None,
) -> Image.Image:
    """Render 3-row filmstrip comparison PNG (Reference / Target / YIQ Heatmap) and optional WebP."""
    norm_refs, norm_tgts = _normalize_sequence_pairs(ref_frames, tgt_frames)
    n = len(norm_refs)
    w, h = norm_refs[0].size
    eff_mask_top = mask_top_px or int(metrics.get("mask_top_px", 0))

    if heatmaps is None or len(heatmaps) != n:
        heatmaps = []
        for idx in range(n):
            ref_arr = np.asarray(norm_refs[idx], dtype=np.float32)
            tgt_arr = np.asarray(norm_tgts[idx], dtype=np.float32)
            yiq = compute_yiq_delta(ref_arr, tgt_arr)
            diff_mask = yiq > float(metrics.get("yiq_threshold", 0.06))
            hotspots = metrics["frames"][idx].get("hotspots") or find_top_hotspots(
                diff_mask, eff_mask_top
            )
            heatmaps.append(
                build_heatmap_image(tgt_arr, yiq, diff_mask, eff_mask_top, hotspots)
            )

    pad = max(16, w // 20)
    col_gap = max(12, w // 24)
    row_gap = max(32, w // 10)
    left_label_w = max(116, w // 3)
    col_header_h = max(44, w // 8)
    findings = metrics.get("findings", [])
    status_lines = 1 + min(3, len(findings))
    header_h = max(92, 54 + status_lines * 24)

    total_w = pad * 2 + left_label_w + n * w + (n - 1) * col_gap
    total_h = header_h + col_header_h + 3 * h + 2 * row_gap + pad

    canvas = Image.new("RGB", (total_w, total_h), (247, 243, 236))
    draw = ImageDraw.Draw(canvas)
    f_title = load_cjk_font(max(20, min(28, w // 14)))
    f_sub = load_cjk_font(max(13, min(18, w // 20)))
    f_small = load_cjk_font(max(12, min(15, w // 24)))

    passed = bool(metrics.get("passed", len(findings) == 0))
    badge_txt = "PASS" if passed else "FAIL"
    badge_bg = (34, 139, 78) if passed else (196, 48, 43)
    draw.rectangle([pad, 14, pad + 78, 44], fill=badge_bg)
    draw.text((pad + 14, 19), badge_txt, fill=(255, 255, 255), font=f_sub)
    draw.text((pad + 92, 15), title, fill=(31, 27, 22), font=f_title)

    summary_line = (
        f"Action: {metrics['action_type']}  |  "
        f"Max Motion Ref/Tgt: {metrics['max_ref_motion_pct']:.2f}% / {metrics['max_tgt_motion_pct']:.2f}%  |  "
        f"Outer Peak: {metrics['ref_outer_peak_pct']:.2f}% / {metrics['tgt_outer_peak_pct']:.2f}%  |  "
        f"Worst Diff: {metrics['worst_frame_diff_pct']:.2f}%"
    )
    draw.text((pad, 52), summary_line, fill=(72, 64, 54), font=f_sub)
    for idx, f_item in enumerate(findings[:3]):
        draw.text(
            (pad, 78 + idx * 22),
            f"[{f_item['severity']}] {f_item['category']}: {f_item['detail'][:140]}",
            fill=(185, 48, 32),
            font=f_small,
        )

    y_col_hdr = header_h
    y_rows = [
        y_col_hdr + col_header_h,
        y_col_hdr + col_header_h + h + row_gap,
        y_col_hdr + col_header_h + 2 * (h + row_gap),
    ]
    row_titles = [
        "Row 1:\nReference",
        "Row 2:\nTarget",
        "Row 3:\nYIQ Heatmap",
    ]
    for ry, r_txt in zip(y_rows, row_titles):
        draw.text((pad, ry + max(8, h // 10)), r_txt, fill=(58, 50, 42), font=f_sub)

    for k in range(n):
        cx = pad + left_label_w + k * (w + col_gap)
        f_meta = metrics["frames"][k]
        draw.text(
            (cx, y_col_hdr + 2),
            f"T{k} ({f_meta['ms']}ms)  Diff:{f_meta['diff_pct']:.2f}%",
            fill=(31, 27, 22),
            font=f_small,
        )
        delta_txt = (
            "Baseline"
            if k == 0
            else f"ΔRef:{f_meta['ref_delta_pct']:.2f}% / ΔTgt:{f_meta['tgt_delta_pct']:.2f}%"
        )
        draw.text((cx, y_col_hdr + 22), delta_txt, fill=(95, 84, 72), font=f_small)

        canvas.paste(norm_refs[k], (cx, y_rows[0]))
        canvas.paste(norm_tgts[k], (cx, y_rows[1]))
        canvas.paste(
            heatmaps[k].resize((w, h), Image.Resampling.NEAREST)
            if heatmaps[k].size != (w, h)
            else heatmaps[k],
            (cx, y_rows[2]),
        )
        if eff_mask_top > 0:
            for ry in y_rows:
                draw.line(
                    [(cx, ry + eff_mask_top), (cx + w, ry + eff_mask_top)],
                    fill=(226, 90, 43),
                    width=2,
                )

    if anim_out is not None:
        _save_anim_webp(norm_refs, norm_tgts, metrics, Path(anim_out).resolve())

    return canvas


def main() -> int:
    args = parse_args()
    cfg: dict[str, Any] = {}
    if args.actions_json:
        cfg = json.loads(Path(args.actions_json).resolve().read_text(encoding="utf-8"))

    ref_url = args.ref_url or cfg.get("ref_url")
    target_url = args.target_url or cfg.get("target_url")
    if not ref_url or not target_url:
        raise SystemExit(
            "Both --ref-url and --target-url are required (via CLI or --actions-json)."
        )

    ref_frame = args.ref_frame if args.ref_frame is not None else cfg.get("ref_frame")
    ref_scope = args.ref_scope if args.ref_scope is not None else cfg.get("ref_scope")
    target_scope = (
        args.target_scope if args.target_scope is not None else cfg.get("target_scope")
    )
    action_type = args.action or cfg.get("action") or cfg.get("action_type") or "tap"
    ref_trigger = (
        args.ref_trigger if args.ref_trigger is not None else cfg.get("ref_trigger")
    )
    target_trigger = (
        args.target_trigger
        if args.target_trigger is not None
        else cfg.get("target_trigger")
    )
    ref_trigger_pos = _parse_pos(
        args.ref_trigger_pos
        if args.ref_trigger_pos is not None
        else cfg.get("ref_trigger_pos")
    )
    target_trigger_pos = _parse_pos(
        args.target_trigger_pos
        if args.target_trigger_pos is not None
        else cfg.get("target_trigger_pos")
    )
    ref_setup = _parse_setup_steps(
        args.ref_setup if args.ref_setup is not None else cfg.get("ref_setup")
    )
    target_setup = _parse_setup_steps(
        args.target_setup if args.target_setup is not None else cfg.get("target_setup")
    )
    tap_count = (
        args.tap_count if args.tap_count is not None else int(cfg.get("tap_count", 3))
    )
    tap_interval_ms = (
        args.tap_interval_ms
        if args.tap_interval_ms is not None
        else int(cfg.get("tap_interval_ms", 250))
    )
    drag_delta = _parse_drag_delta(
        args.drag_delta if args.drag_delta is not None else cfg.get("drag_delta")
    )
    sample_ms = _parse_sample_ms(
        args.sample_ms if args.sample_ms is not None else cfg.get("sample_ms")
    )
    ref_vw = (
        args.ref_viewport_width
        if args.ref_viewport_width is not None
        else cfg.get("ref_viewport_width")
    )
    ref_vh = (
        args.ref_viewport_height
        if args.ref_viewport_height is not None
        else cfg.get("ref_viewport_height")
    )
    title = args.title or cfg.get("title") or "Motion & Keyframe Parity Audit"

    ref_frames, tgt_frames, videos = capture_motion_frames(
        ref_url=ref_url,
        target_url=target_url,
        ref_frame=ref_frame,
        ref_scope=ref_scope,
        target_scope=target_scope,
        action_type=action_type,
        ref_trigger=ref_trigger,
        target_trigger=target_trigger,
        ref_trigger_pos=ref_trigger_pos,
        target_trigger_pos=target_trigger_pos,
        ref_setup=ref_setup,
        target_setup=target_setup,
        tap_count=tap_count,
        tap_interval_ms=tap_interval_ms,
        drag_delta=drag_delta,
        sample_ms=sample_ms,
        viewport_width=args.viewport_width,
        viewport_height=args.viewport_height,
        ref_viewport_width=int(ref_vw) if ref_vw is not None else None,
        ref_viewport_height=int(ref_vh) if ref_vh is not None else None,
        wait_ms=args.wait_ms,
        auto_trim_bezel=args.auto_trim_bezel,
        crop_ref_top_frac=args.crop_ref_top_frac,
        crop_target_top_frac=args.crop_target_top_frac,
        video_dir=args.video_dir,
    )

    heatmaps: list[Image.Image] = []
    metrics = evaluate_motion_pair(
        ref_frames,
        tgt_frames,
        sample_ms,
        action_type=action_type,
        yiq_threshold=args.yiq_threshold,
        mask_top_frac=args.mask_top_frac,
        heatmaps_out=heatmaps,
    )
    if videos:
        metrics["videos"] = videos

    if args.frames_dir:
        f_dir = Path(args.frames_dir).resolve()
        f_dir.mkdir(parents=True, exist_ok=True)
        for idx, (r_im, t_im, h_im) in enumerate(zip(ref_frames, tgt_frames, heatmaps)):
            ms_val = sample_ms[idx] if idx < len(sample_ms) else idx
            r_im.save(f_dir / f"ref_t{idx}_{ms_val}ms.png", format="PNG")
            t_im.save(f_dir / f"target_t{idx}_{ms_val}ms.png", format="PNG")
            h_im.save(f_dir / f"heatmap_t{idx}_{ms_val}ms.png", format="PNG")

    filmstrip = compose_filmstrip(
        ref_frames,
        tgt_frames,
        metrics,
        title=title,
        heatmaps=heatmaps,
        mask_top_px=metrics["mask_top_px"],
        anim_out=args.anim_out,
    )
    out_path = Path(args.out).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    filmstrip.save(out_path, format="PNG")
    metrics["filmstrip"] = str(out_path)
    if args.anim_out:
        metrics["anim_out"] = str(Path(args.anim_out).resolve())

    if args.metrics_out:
        m_path = Path(args.metrics_out).resolve()
        m_path.parent.mkdir(parents=True, exist_ok=True)
        m_path.write_text(
            json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    print(json.dumps(metrics, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
