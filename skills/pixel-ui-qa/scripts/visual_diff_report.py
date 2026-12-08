#!/usr/bin/env python3
"""Deterministic perceptual pixel diff, Gaussian SSIM, and 3-panel visual QA generator.

Outputs:
1. A crisp 3-panel side-by-side PNG (`Reference | Implemented Target | Perceptual Diff Heatmap + Top-5 Hotspots`)
2. JSON metrics: global SSIM, perceptual YIQ diff %, 5-zone breakdown (`TopNav`, `Hero`,
   `UpperCards`, `LowerCards`, `BottomDock`), and Top-5 largest mismatch bounding boxes.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFont
from scipy.ndimage import gaussian_filter, label

ZONES = [
    ("TopNav", 0.00, 0.12),
    ("Hero", 0.12, 0.36),
    ("UpperCards", 0.36, 0.62),
    ("LowerCards", 0.62, 0.86),
    ("BottomDock", 0.86, 1.00),
]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Compute SSIM / YIQ pixel diff & 3-panel heatmap.")
    parser.add_argument("--ref", required=True, help="Reference screenshot path.")
    parser.add_argument("--target", required=True, help="Implemented target screenshot path.")
    parser.add_argument("--out", required=True, help="Output 3-panel comparison PNG path.")
    parser.add_argument("--metrics-out", help="Optional output metrics JSON path.")
    parser.add_argument("--title", default="Visual Parity Audit", help="Banner title.")
    parser.add_argument(
        "--auto-trim-bezel",
        action="store_true",
        help="Trim outer backdrop + dark device frame ring from screenshots before aligning.",
    )
    parser.add_argument(
        "--crop-ref-top-frac",
        type=float,
        default=0.0,
        help="Crop simulated OS status-bar/notch header fraction from top of Reference before aligning.",
    )
    parser.add_argument(
        "--crop-target-top-frac",
        type=float,
        default=0.0,
        help="Crop simulated/safe-area top fraction from top of Target before aligning.",
    )
    parser.add_argument(
        "--mask-top-frac",
        type=float,
        default=0.0,
        help="Fraction of top height excluded from diff score after alignment.",
    )
    parser.add_argument(
        "--yiq-threshold",
        type=float,
        default=0.06,
        help="Perceptual YIQ delta threshold in [0..1] (default: 0.06).",
    )
    parser.add_argument(
        "--fail-below-ssim",
        type=float,
        default=None,
        help="Exit non-zero if global SSIM falls below threshold.",
    )
    parser.add_argument(
        "--max-diff-pct",
        type=float,
        default=None,
        help="Exit non-zero if perceptual diff % exceeds threshold.",
    )
    return parser.parse_args()


def load_cjk_font(size: int) -> ImageFont.ImageFont | ImageFont.FreeTypeFont:
    candidates = [
        "/System/Library/Fonts/STHeiti Medium.ttc",
        "/System/Library/Fonts/Hiragino Sans GB.ttc",
        "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
        "/System/Library/Fonts/Helvetica.ttc",
    ]
    for fp in candidates:
        if Path(fp).exists():
            try:
                return ImageFont.truetype(fp, size)
            except Exception:
                continue
    return ImageFont.load_default()


def trim_outer_bezel(img: Image.Image) -> Image.Image:
    """Trim uniform desktop canvas margin and/or dark device frame ring enclosing all 4 sides."""
    arr = np.asarray(img.convert("RGB"), dtype=np.int16)
    h, w, _ = arr.shape
    if h < 120 or w < 120:
        return img

    max_x = max(6, int(w * 0.08))
    max_y = max(6, int(h * 0.08))

    corner_rgb = arr[0, 0, :].astype(np.float32)

    def scan_edge(axis: int, reverse: bool, custom_limit: int | None = None) -> tuple[int, bool, bool]:
        limit = custom_limit if custom_limit is not None else (max_y if axis == 0 else max_x)
        total = h if axis == 0 else w
        hit_dark = False
        idx = 0
        while idx < limit:
            pos = (total - 1 - idx) if reverse else idx
            strip = arr[pos, :, :] if axis == 0 else arr[:, pos, :]
            mid = strip[len(strip) // 5 : (4 * len(strip)) // 5]
            std = float(mid.std(axis=0).mean())
            luma = float(mid.mean())
            matches_corner = float(np.abs(mid.mean(axis=0) - corner_rgb).max()) < 4.5
            if std < 14.0 and luma < 72.0:
                hit_dark = True
                idx += 1
            elif not hit_dark and std < 2.0 and matches_corner:
                idx += 1
            else:
                break
        return idx, hit_dark, idx >= 8

    top_edge, t_dark, t_margin = scan_edge(0, False)
    bot_edge, b_dark, b_margin = scan_edge(0, True)
    left_edge, l_dark, l_margin = scan_edge(1, False)
    right_edge, r_dark, r_margin = scan_edge(1, True)

    has_dark_ring = sum([t_dark, b_dark, l_dark, r_dark]) >= 3

    def has_perimeter_step(axis: int, pos: int) -> bool:
        if pos <= 0 or pos >= (h if axis == 0 else w):
            return False
        strip = arr[pos, w // 6 : (5 * w) // 6, :] if axis == 0 else arr[h // 6 : (5 * h) // 6, pos, :]
        diff_ratio = float((np.abs(strip - corner_rgb).max(axis=1) >= 4.0).mean())
        return diff_ratio >= 0.70

    has_top_lr_box = (
        all([t_margin, l_margin, r_margin])
        and has_perimeter_step(0, min(h - 1, top_edge + 3))
        and has_perimeter_step(1, min(w - 1, left_edge + 3))
        and has_perimeter_step(1, max(0, w - right_edge - 4))
    )
    if has_top_lr_box and not b_dark and bot_edge >= max_y:
        bot_edge, b_dark, b_margin = scan_edge(0, True, int(h * 0.25))

    has_all_side_margin = (
        has_top_lr_box
        and b_margin
        and has_perimeter_step(0, max(0, h - bot_edge - 4))
    )
    if not (has_dark_ring or has_all_side_margin):
        return img

    pad = 2
    l2 = min(left_edge + pad, w // 3)
    t2 = min(top_edge + pad, h // 3)
    r2 = max(w - right_edge - pad, l2 + 60)
    b2 = max(h - bot_edge - pad, t2 + 60)
    return img.crop((l2, t2, r2, b2))


def align_images(ref: Image.Image, target: Image.Image) -> tuple[Image.Image, Image.Image, dict[str, Any]]:
    """Scale reference width cleanly to target width and align overlapping top viewport."""
    rw, rh = ref.size
    tw, th = target.size
    if rw != tw:
        scaled_h = max(1, round(rh * (tw / rw)))
        ref_aligned = ref.resize((tw, scaled_h), Image.Resampling.LANCZOS)
    else:
        ref_aligned = ref

    common_h = min(ref_aligned.height, target.height)
    ref_crop = ref_aligned.crop((0, 0, tw, common_h)).convert("RGB")
    tgt_crop = target.crop((0, 0, tw, common_h)).convert("RGB")
    meta = {
        "ref_raw_size": [rw, rh],
        "target_raw_size": [tw, th],
        "compared_size": [tw, common_h],
        "height_delta_after_width_norm": ref_aligned.height - target.height,
    }
    return ref_crop, tgt_crop, meta


def compute_yiq_delta(ref_rgb: np.ndarray, tgt_rgb: np.ndarray) -> np.ndarray:
    """Kotsarenko & Ramos YIQ perceptual delta in [0..1] (same math used by pixelmatch)."""
    r1, g1, b1 = ref_rgb[..., 0] / 255.0, ref_rgb[..., 1] / 255.0, ref_rgb[..., 2] / 255.0
    r2, g2, b2 = tgt_rgb[..., 0] / 255.0, tgt_rgb[..., 1] / 255.0, tgt_rgb[..., 2] / 255.0
    dr, dg, db = r1 - r2, g1 - g2, b1 - b2
    y = 0.29889531 * dr + 0.58662247 * dg + 0.11448223 * db
    i = 0.59597799 * dr - 0.27417610 * dg - 0.32180189 * db
    q = 0.21147017 * dr - 0.52261711 * dg + 0.31114694 * db
    delta_sq = 0.5053 * y * y + 0.299 * i * i + 0.1957 * q * q
    return np.sqrt(np.clip(delta_sq, 0.0, 1.0))


def compute_ssim_map(ref_rgb: np.ndarray, tgt_rgb: np.ndarray) -> np.ndarray:
    """Compute per-pixel luminance SSIM map in [0..1] via Gaussian window (sigma=1.5)."""
    y1 = 0.299 * ref_rgb[..., 0] + 0.587 * ref_rgb[..., 1] + 0.114 * ref_rgb[..., 2]
    y2 = 0.299 * tgt_rgb[..., 0] + 0.587 * tgt_rgb[..., 1] + 0.114 * tgt_rgb[..., 2]
    c1 = (0.01 * 255.0) ** 2
    c2 = (0.03 * 255.0) ** 2
    mu1 = gaussian_filter(y1, sigma=1.5)
    mu2 = gaussian_filter(y2, sigma=1.5)
    mu1_sq, mu2_sq, mu1_mu2 = mu1 * mu1, mu2 * mu2, mu1 * mu2
    sigma1_sq = np.maximum(0.0, gaussian_filter(y1 * y1, sigma=1.5) - mu1_sq)
    sigma2_sq = np.maximum(0.0, gaussian_filter(y2 * y2, sigma=1.5) - mu2_sq)
    sigma12 = gaussian_filter(y1 * y2, sigma=1.5) - mu1_mu2
    num = (2.0 * mu1_mu2 + c1) * (2.0 * sigma12 + c2)
    den = (mu1_sq + mu2_sq + c1) * (sigma1_sq + sigma2_sq + c2)
    return np.clip(num / np.maximum(den, 1e-8), 0.0, 1.0)


def find_top_hotspots(diff_mask: np.ndarray, mask_top_px: int) -> list[dict[str, Any]]:
    """Dilate binary diff mask on coarse grid and extract Top-5 non-trivial defect regions."""
    h, w = diff_mask.shape
    step = 8
    gh, gw = max(1, h // step), max(1, w // step)
    small = diff_mask[: gh * step, : gw * step].reshape(gh, step, gw, step).mean(axis=(1, 3)) > 0.12
    if mask_top_px > 0:
        small[: min(gh, mask_top_px // step), :] = False

    labeled, num_features = label(small)
    boxes: list[dict[str, Any]] = []
    for fid in range(1, num_features + 1):
        ys, xs = np.where(labeled == fid)
        if len(ys) < 3:
            continue
        x0, x1 = int(xs.min()) * step, min(w, int(xs.max() + 1) * step)
        y0, y1 = int(ys.min()) * step, min(h, int(ys.max() + 1) * step)
        area = (x1 - x0) * (y1 - y0)
        density = float(diff_mask[y0:y1, x0:x1].mean())
        boxes.append(
            {
                "x": x0,
                "y": y0,
                "w": x1 - x0,
                "h": y1 - y0,
                "area": area,
                "diff_ratio": round(density, 3),
                "score": area * density,
            }
        )
    boxes.sort(key=lambda b: b["score"], reverse=True)
    for b in boxes[:5]:
        b.pop("score", None)
    return boxes[:5]


def build_heatmap_image(
    tgt_rgb: np.ndarray,
    yiq_delta: np.ndarray,
    diff_mask: np.ndarray,
    mask_top_px: int,
    hotspots: list[dict[str, Any]],
) -> Image.Image:
    base = (tgt_rgb * 0.35 + 255.0 * 0.65 * 0.12).astype(np.float32)
    heat = base.copy()
    severity = np.clip((yiq_delta - 0.03) / 0.25, 0.0, 1.0)
    overlay_r = np.where(diff_mask, 245.0, 255.0 * severity)
    overlay_g = np.where(diff_mask, 40.0, 140.0 * severity)
    overlay_b = np.where(diff_mask, 130.0, 30.0 * severity)
    alpha = np.where(diff_mask, 0.78, severity * 0.45)

    heat[..., 0] = base[..., 0] * (1.0 - alpha) + overlay_r * alpha
    heat[..., 1] = base[..., 1] * (1.0 - alpha) + overlay_g * alpha
    heat[..., 2] = base[..., 2] * (1.0 - alpha) + overlay_b * alpha
    if mask_top_px > 0:
        heat[:mask_top_px, :, :] = tgt_rgb[:mask_top_px, :, :] * 0.35

    img = Image.fromarray(np.clip(heat, 0, 255).astype(np.uint8), mode="RGB")
    draw = ImageDraw.Draw(img)
    font = load_cjk_font(max(16, img.width // 34))
    for idx, box in enumerate(hotspots, start=1):
        x0, y0, x1, y1 = box["x"], box["y"], box["x"] + box["w"], box["y"] + box["h"]
        draw.rectangle([x0, y0, x1, y1], outline=(255, 226, 70), width=max(3, img.width // 220))
        draw.rectangle([x0, max(0, y0 - 24), x0 + 54, max(24, y0)], fill=(255, 226, 70))
        draw.text((x0 + 6, max(2, y0 - 22)), f"#{idx}", fill=(24, 18, 12), font=font)
    return img


def compose_three_panel(
    ref_img: Image.Image,
    tgt_img: Image.Image,
    heat_img: Image.Image,
    title: str,
    metrics: dict[str, Any],
    mask_top_px: int,
) -> Image.Image:
    w, h = ref_img.size
    gap = max(20, w // 32)
    pad = max(24, w // 28)
    header_h = max(116, w // 6)
    total_w = pad * 2 + w * 3 + gap * 2
    total_h = header_h + h + pad

    canvas = Image.new("RGB", (total_w, total_h), (247, 243, 236))
    draw = ImageDraw.Draw(canvas)
    f_title = load_cjk_font(max(22, w // 24))
    f_sub = load_cjk_font(max(16, w // 38))

    zone_summary = " | ".join(f"{z['zone']}:{z['ssim']:.2f}" for z in metrics["zones"])
    draw.text((pad, 14), title, fill=(31, 27, 22), font=f_title)
    draw.text(
        (pad, 48),
        f"Global SSIM: {metrics['global_ssim']:.4f}   Perceptual Diff: {metrics['diff_pct']:.2f}%   [{zone_summary}]",
        fill=(185, 68, 28) if metrics["diff_pct"] > 12.0 else (72, 64, 54),
        font=f_sub,
    )

    labels = [
        ("1. Reference (Demo / Design)", ref_img, pad),
        ("2. Implemented Target", tgt_img, pad + w + gap),
        ("3. Perceptual Diff Heatmap (Top-5)", heat_img, pad + (w + gap) * 2),
    ]
    for label_txt, panel_img, px in labels:
        draw.text((px, header_h - 30), label_txt, fill=(85, 76, 65), font=f_sub)
        canvas.paste(panel_img, (px, header_h))
        if mask_top_px > 0:
            draw.line(
                [(px, header_h + mask_top_px), (px + w, header_h + mask_top_px)],
                fill=(226, 90, 43),
                width=2,
            )

    return canvas


def main() -> int:
    args = parse_args()
    ref_raw = Image.open(args.ref).convert("RGB")
    tgt_raw = Image.open(args.target).convert("RGB")

    if args.auto_trim_bezel:
        ref_raw = trim_outer_bezel(ref_raw)
        tgt_raw = trim_outer_bezel(tgt_raw)

    if args.crop_ref_top_frac > 0:
        crop_y = min(ref_raw.height // 3, int(round(ref_raw.height * args.crop_ref_top_frac)))
        ref_raw = ref_raw.crop((0, crop_y, ref_raw.width, ref_raw.height))
    if args.crop_target_top_frac > 0:
        crop_y = min(tgt_raw.height // 3, int(round(tgt_raw.height * args.crop_target_top_frac)))
        tgt_raw = tgt_raw.crop((0, crop_y, tgt_raw.width, tgt_raw.height))

    ref_img, tgt_img, align_meta = align_images(ref_raw, tgt_raw)
    ref_arr = np.asarray(ref_img, dtype=np.float32)
    tgt_arr = np.asarray(tgt_img, dtype=np.float32)

    h, w, _ = ref_arr.shape
    mask_top_px = max(0, min(h // 3, int(round(h * max(0.0, args.mask_top_frac)))))

    yiq = compute_yiq_delta(ref_arr, tgt_arr)
    ssim_map = compute_ssim_map(ref_arr, tgt_arr)
    diff_mask = yiq > args.yiq_threshold

    eval_slice = slice(mask_top_px, h)
    global_ssim = float(ssim_map[eval_slice, :].mean())
    diff_pct = float(diff_mask[eval_slice, :].mean() * 100.0)

    zone_metrics: list[dict[str, Any]] = []
    for z_name, r0, r1 in ZONES:
        y0 = max(mask_top_px, int(round(h * r0)))
        y1 = max(y0 + 1, int(round(h * r1)))
        zone_metrics.append(
            {
                "zone": z_name,
                "y_range": [y0, y1],
                "ssim": round(float(ssim_map[y0:y1, :].mean()), 4),
                "diff_pct": round(float(diff_mask[y0:y1, :].mean() * 100.0), 2),
            }
        )

    hotspots = find_top_hotspots(diff_mask, mask_top_px)
    heat_img = build_heatmap_image(tgt_arr, yiq, diff_mask, mask_top_px, hotspots)

    metrics = {
        "title": args.title,
        **align_meta,
        "mask_top_px": mask_top_px,
        "global_ssim": round(global_ssim, 4),
        "diff_pct": round(diff_pct, 2),
        "zones": zone_metrics,
        "top_hotspots": hotspots,
    }

    out_path = Path(args.out).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    panel = compose_three_panel(ref_img, tgt_img, heat_img, args.title, metrics, mask_top_px)
    panel.save(out_path, format="PNG")

    if args.metrics_out:
        m_path = Path(args.metrics_out).resolve()
        m_path.parent.mkdir(parents=True, exist_ok=True)
        m_path.write_text(json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")

    print(json.dumps(metrics, ensure_ascii=False))

    failed = False
    if args.fail_below_ssim is not None and global_ssim < args.fail_below_ssim:
        failed = True
    if args.max_diff_pct is not None and diff_pct > args.max_diff_pct:
        failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
