#!/usr/bin/env python3
"""Deterministic Playwright DOM & computed-style parity auditor for high-fidelity UI replication.

Captures structural & visual-token inventories from a Reference URL (HTML demo / iframe)
and an Implemented Target URL at a mobile viewport (390x844 @2x), flagging concrete issues:
- Unrequested fixed/sticky chrome bars at the top or bottom
- Top-nav control inflation (extra capsules, circles, borders, or shadows)
- Missing multi-stop gradients or backdrop-filter glassmorphism
- Dummy inline SVG 1-character placeholders or broken <img> elements
- Hardcoded prototype notch offsets on H5 viewports and capsule safe-zone overlaps
- Dim/low-luminance Canvas rendering
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

DOM_AUDIT_JS = r"""
(opts) => {
  const scope = (opts.scope && document.querySelector(opts.scope)) || document.body;
  const scopeRect = scope.getBoundingClientRect();
  const relTop = (r) => r.top - scopeRect.top;
  const relBottom = (r) => r.bottom - scopeRect.top;
  const isVisible = (el) => {
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' || parseFloat(cs.opacity || '1') === 0) {
      return false;
    }
    const r = el.getBoundingClientRect();
    return r.width > 1 && r.height > 1;
  };
  const shortClass = (el) => {
    const cls = typeof el.className === 'string' ? el.className.trim().split(/\s+/).slice(0, 3).join('.') : '';
    return el.tagName.toLowerCase() + (el.id ? '#' + el.id : '') + (cls ? '.' + cls : '');
  };
  const visibleText = (el) => (el.innerText || el.textContent || '').replace(/\s+/g, ' ').trim().slice(0, 48);

  const scopeCs = getComputedStyle(scope);
  const rootBgList = [];
  for (const el of [document.documentElement, document.body, scope, ...Array.from(scope.children).slice(0, 4)]) {
    if (!el) continue;
    const cs = getComputedStyle(el);
    if (cs.backgroundImage && cs.backgroundImage !== 'none') {
      rootBgList.push({ node: shortClass(el), backgroundImage: cs.backgroundImage.slice(0, 220) });
    }
  }

  const fixedOrSticky = [];
  const topControls = [];
  const bottomControls = [];
  const dashedBorders = [];
  const blurredNodes = [];
  const gradients = [];
  const images = [];
  const dummySvgPlaceholders = [];
  const canvases = [];
  const scopeH = Math.min(Math.max(scopeRect.height || 844, 700), window.innerHeight || 844);

  for (const el of scope.querySelectorAll('*')) {
    if (!isVisible(el)) continue;
    const r = el.getBoundingClientRect();
    const cs = getComputedStyle(el);
    const yTop = relTop(r);
    const yBot = relBottom(r);
    const txt = visibleText(el);

    if (cs.position === 'fixed' || cs.position === 'sticky') {
      fixedOrSticky.push({
        node: shortClass(el),
        position: cs.position,
        yTop: Math.round(yTop),
        yBot: Math.round(yBot),
        height: Math.round(r.height),
        width: Math.round(r.width),
        bg: cs.backgroundColor,
        text: txt,
      });
    }

    const isInteractive =
      el.tagName === 'BUTTON' ||
      el.getAttribute('role') === 'button' ||
      cs.cursor === 'pointer' ||
      el.tagName === 'H1';
    if (isInteractive && yTop >= 0 && yTop <= 115 && r.height <= 64 && r.width < 260) {
      topControls.push({
        node: shortClass(el),
        text: txt,
        x: Math.round(r.left - scopeRect.left),
        y: Math.round(yTop),
        w: Math.round(r.width),
        h: Math.round(r.height),
        bg: cs.backgroundColor,
        radius: cs.borderRadius,
        shadow: cs.boxShadow === 'none' ? 'none' : cs.boxShadow.slice(0, 80),
        color: cs.color,
        fontSize: cs.fontSize,
      });
    }

    const blurVal = cs.backdropFilter || cs.webkitBackdropFilter || 'none';
    const hasFloatingSurface =
      cs.backgroundColor !== 'rgba(0, 0, 0, 0)' ||
      blurVal !== 'none' ||
      cs.boxShadow !== 'none';
    const isBottomPosition =
      cs.position === 'fixed' ||
      cs.position === 'sticky' ||
      (Boolean(opts.scope) && cs.position === 'absolute' && hasFloatingSurface);
    const isViewportBottomOverlay =
      isBottomPosition &&
      yTop >= scopeH - 160 &&
      yBot <= scopeH + 40 &&
      r.height >= 36 &&
      r.width >= 120 &&
      txt.length > 0;
    if (isViewportBottomOverlay) {
      const roundedYTop = Math.round(yTop);
      const roundedHeight = Math.round(r.height);
      const isDuplicateBottom = bottomControls.some(
        (existing) =>
          existing.text === txt &&
          Math.abs(existing.yTop - roundedYTop) <= 6 &&
          Math.abs(existing.h - roundedHeight) <= 10
      );
      if (!isDuplicateBottom) {
        bottomControls.push({
          node: shortClass(el),
          text: txt,
          yTop: roundedYTop,
          h: roundedHeight,
          w: Math.round(r.width),
          bg: cs.backgroundColor,
          blur: blurVal,
        });
      }
    }

    if (cs.borderStyle === 'dashed' || cs.borderTopStyle === 'dashed' || cs.borderBottomStyle === 'dashed') {
      dashedBorders.push({ node: shortClass(el), text: txt, w: Math.round(r.width), h: Math.round(r.height) });
    }

    const bf = cs.backdropFilter || cs.webkitBackdropFilter || '';
    if (bf && bf !== 'none') {
      blurredNodes.push({ node: shortClass(el), backdropFilter: bf });
    }

    if (cs.backgroundImage && cs.backgroundImage.includes('gradient')) {
      gradients.push({ node: shortClass(el), yTop: Math.round(yTop), h: Math.round(r.height), value: cs.backgroundImage.slice(0, 180) });
    }
  }

  const brokenImageHosts = new Set();
  for (const img of scope.querySelectorAll('img')) {
    const host = img.closest('uni-image, picture');
    if (!(host ? isVisible(host) : isVisible(img))) continue;
    const rawAttrSrc = (img.getAttribute('src') || '').trim();
    const src = img.currentSrc || rawAttrSrc;
    const boxRect = (host || img).getBoundingClientRect();
    const isSvgData = src.startsWith('data:image/svg+xml');
    if (isSvgData && boxRect.width >= 32 && boxRect.height >= 32 && !src.includes('stroke')) {
      dummySvgPlaceholders.push({
        node: shortClass(host || img),
        w: Math.round(boxRect.width),
        h: Math.round(boxRect.height),
        srcPreview: src.slice(0, 90),
      });
    }
    if (!host || rawAttrSrc.length > 0) {
      const isBroken = img.complete && img.naturalWidth === 0;
      images.push({
        node: shortClass(host || img),
        broken: isBroken,
        reason: isBroken ? (host ? 'broken_wrapped_img' : 'broken_img') : '',
        isSvgData,
        w: Math.round(boxRect.width),
        h: Math.round(boxRect.height),
        naturalW: img.naturalWidth,
        naturalH: img.naturalHeight,
      });
      if (host && isBroken) {
        brokenImageHosts.add(host);
      }
    }
  }

  const hasBgUrlOrGradient = (el) => {
    const cs = getComputedStyle(el);
    const bg = cs.backgroundImage;
    return Boolean(
      bg &&
        bg !== 'none' &&
        bg !== 'initial' &&
        (bg.includes('url(') || bg.includes('gradient'))
    );
  };
  for (const uniImg of scope.querySelectorAll('uni-image')) {
    if (!isVisible(uniImg) || brokenImageHosts.has(uniImg)) continue;
    const r = uniImg.getBoundingClientRect();
    if (r.width < 16 || r.height < 16) continue;
    const hasRenderedImg = Array.from(uniImg.querySelectorAll('img')).some(
      (img) => img.complete && img.naturalWidth > 0
    );
    const hasRenderedBg =
      hasBgUrlOrGradient(uniImg) || Array.from(uniImg.querySelectorAll('*')).some(hasBgUrlOrGradient);
    if (!hasRenderedImg && !hasRenderedBg) {
      images.push({
        node: shortClass(uniImg),
        broken: true,
        reason: 'empty_wrapped_image',
        isSvgData: false,
        w: Math.round(r.width),
        h: Math.round(r.height),
        naturalW: 0,
        naturalH: 0,
      });
    }
  }

  for (const cv of scope.querySelectorAll('canvas')) {
    if (!isVisible(cv)) continue;
    const r = cv.getBoundingClientRect();
    let meanLuma = null;
    let brightPixels = 0;
    try {
      const ctx = cv.getContext('2d');
      if (ctx && cv.width > 0 && cv.height > 0) {
        const w = Math.min(cv.width, 240);
        const h = Math.min(cv.height, 240);
        const data = ctx.getImageData(0, 0, w, h).data;
        let sum = 0;
        const count = w * h;
        for (let i = 0; i < data.length; i += 4) {
          const luma = 0.299 * data[i] + 0.587 * data[i + 1] + 0.114 * data[i + 2];
          sum += luma;
          if (luma > 195) brightPixels++;
        }
        meanLuma = +(sum / Math.max(1, count)).toFixed(2);
      }
    } catch (_) {}
    canvases.push({
      node: shortClass(cv),
      w: Math.round(r.width),
      h: Math.round(r.height),
      pxW: cv.width,
      pxH: cv.height,
      meanLuma,
      brightPixels,
    });
  }

  return {
    scopeSize: { width: Math.round(scopeRect.width), height: Math.round(scopeRect.height) },
    scopeBgColor: scopeCs.backgroundColor,
    rootGradients: rootBgList.slice(0, 8),
    topControls: topControls.slice(0, 16),
    fixedOrSticky: fixedOrSticky.slice(0, 12),
    bottomOverlays: bottomControls.slice(0, 8),
    dashedBordersCount: dashedBorders.length,
    dashedBorders: dashedBorders.slice(0, 10),
    blurredCount: blurredNodes.length,
    gradientsCount: gradients.length,
    brokenImagesCount: images.filter((i) => i.broken).length,
    brokenImages: images.filter((i) => i.broken).slice(0, 10),
    renderedImagesCount: images.length,
    dummySvgAvatarsCount: dummySvgPlaceholders.length,
    dummySvgPlaceholders: dummySvgPlaceholders.slice(0, 6),
    canvases,
  };
}
"""


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Audit DOM & CSS parity between Reference and Target UI."
    )
    parser.add_argument(
        "--ref-url", help="Reference HTML/Demo URL (http:// or file://)."
    )
    parser.add_argument("--ref-frame", help="Optional iframe selector inside ref-url.")
    parser.add_argument(
        "--ref-scope",
        help="Optional CSS container selector inside Reference (e.g. .phone).",
    )
    parser.add_argument(
        "--target-url", required=True, help="Target web/H5 URL to audit."
    )
    parser.add_argument(
        "--target-scope", help="Optional CSS container selector inside Target."
    )
    parser.add_argument("--viewport-width", type=int, default=390)
    parser.add_argument("--viewport-height", type=int, default=844)
    parser.add_argument(
        "--capsule-safe-px",
        type=int,
        default=104,
        help="Right-side clearance width in px to flag potential mini-program capsule collisions.",
    )
    parser.add_argument(
        "--wait-ms", type=int, default=1500, help="Post-load settle delay in ms."
    )
    parser.add_argument("--out", help="Optional output JSON report path.")
    return parser.parse_args()


def collect_inventory(
    page, url: str, scope_sel: str | None, frame_sel: str | None, wait_ms: int
) -> dict[str, Any]:
    target_url = url
    if "://" not in target_url and Path(target_url).exists():
        target_url = Path(target_url).resolve().as_uri()
    parsed = urlparse(target_url)
    if parsed.scheme not in {"http", "https", "file"}:
        raise ValueError(f"Unsupported URL scheme: {target_url}")

    page.goto(target_url, wait_until="domcontentloaded", timeout=20000)
    page.wait_for_timeout(wait_ms)
    eval_ctx = page
    if frame_sel:
        iframe = page.locator(frame_sel).first
        iframe.wait_for(state="attached", timeout=10000)
        handle = iframe.element_handle()
        frame = handle.content_frame() if handle else None
        if frame is not None:
            eval_ctx = frame
    return eval_ctx.evaluate(DOM_AUDIT_JS, {"scope": scope_sel})


def compare_inventories(
    ref: dict[str, Any], target: dict[str, Any], capsule_safe_px: int = 104
) -> list[dict[str, str]]:
    findings: list[dict[str, str]] = []

    def add(sev: str, category: str, msg: str) -> None:
        findings.append({"severity": sev, "category": category, "detail": msg})

    if target.get("brokenImagesCount", 0) > 0:
        broken_preview = target.get("brokenImages", [])[:5]
        detail = f"Target has {target['brokenImagesCount']} broken <img> elements (naturalWidth == 0)."
        if broken_preview:
            detail += f" Details: {broken_preview}"
        add("P0", "broken_assets", detail)

    if target.get("dummySvgAvatarsCount", 0) > ref.get("dummySvgAvatarsCount", 0):
        add(
            "P1",
            "placeholder_fixture",
            f"Target uses {target['dummySvgAvatarsCount']} SVG placeholder avatars vs {ref.get('dummySvgAvatarsCount', 0)} in Reference; replace with realistic avatar fixtures before fidelity sign-off.",
        )

    if len(target.get("bottomOverlays", [])) > len(ref.get("bottomOverlays", [])):
        add(
            "P1",
            "unrequested_chrome",
            f"Target renders {len(target['bottomOverlays'])} bottom overlay(s) not present in Reference: {target['bottomOverlays']}",
        )

    ref_sticky_max_h = max(
        (
            x["height"]
            for x in ref.get("fixedOrSticky", [])
            if "toast" not in x["node"] and x["height"] < 300 and x.get("text")
        ),
        default=0,
    )
    tgt_sticky_max_h = max(
        (
            x["height"]
            for x in target.get("fixedOrSticky", [])
            if "toast" not in x["node"] and x["height"] < 300 and x.get("text")
        ),
        default=0,
    )
    if tgt_sticky_max_h > 0 and (
        ref_sticky_max_h == 0 or tgt_sticky_max_h > ref_sticky_max_h + 16
    ):
        add(
            "P1",
            "sticky_bar_bloat",
            f"Target sticky/fixed bar height ({tgt_sticky_max_h}px) noticeably exceeds Reference ({ref_sticky_max_h}px).",
        )

    if len(target.get("topControls", [])) > len(ref.get("topControls", [])) + 1:
        add(
            "P1",
            "topnav_bloat",
            f"Target TopNav has {len(target['topControls'])} controls vs {len(ref.get('topControls', []))} in Reference.",
        )

    ref_has_flat_nav = any(
        c["bg"] == "rgba(0, 0, 0, 0)" and c["radius"] == "0px"
        for c in ref.get("topControls", [])
    )
    tgt_boxed_nav = [
        c
        for c in target.get("topControls", [])
        if c["bg"] != "rgba(0, 0, 0, 0)"
        and (c["radius"] != "0px" or c["shadow"] != "none")
    ]
    if ref_has_flat_nav and tgt_boxed_nav:
        add(
            "P1",
            "topnav_chrome_mismatch",
            f"Reference uses minimal borderless/transparent TopNav controls, while Target wraps controls in pill/circle containers: {tgt_boxed_nav[:3]}",
        )

    if target.get("dashedBordersCount", 0) > ref.get("dashedBordersCount", 0):
        add(
            "P1",
            "unrequested_dashed_box",
            f"Target has {target['dashedBordersCount']} dashed border elements vs {ref.get('dashedBordersCount', 0)} in Reference.",
        )

    if (
        len(ref.get("rootGradients", [])) > 0
        and len(target.get("rootGradients", [])) == 0
    ):
        add(
            "P1",
            "flat_background_downgrade",
            f"Reference uses {len(ref['rootGradients'])} root background gradient layer(s), while Target fell back to flat solid background ({target.get('scopeBgColor')}).",
        )

    if ref.get("blurredCount", 0) > 0 and target.get("blurredCount", 0) == 0:
        add(
            "P1",
            "missing_glassmorphism",
            f"Reference has {ref['blurredCount']} backdrop-filter blur surfaces, Target has 0.",
        )

    tgt_w = int(target.get("scopeSize", {}).get("width") or 390)
    top_right_controls = [
        c
        for c in target.get("topControls", [])
        if c["y"] < 64 and (c["x"] + c["w"]) > (tgt_w - capsule_safe_px)
    ]
    if top_right_controls:
        add(
            "INFO",
            "capsule_clearance_check",
            f"Target places top-right controls at x_end > {tgt_w - capsule_safe_px}px: {top_right_controls[:2]}. Verify host capsule clearance (e.g. getMenuButtonBoundingClientRect()) on mini-program/super-app builds.",
        )

    min_nav_y = min(
        (c["y"] for c in target.get("topControls", []) if c["h"] >= 20), default=0
    )
    if min_nav_y >= 46:
        add(
            "P1",
            "hardcoded_demo_notch_padding",
            f"Target TopNav starts at y={min_nav_y}px on H5 viewport (likely hardcoded prototype status-bar offset). Drive top padding dynamically via statusBarHeight (0 on H5).",
        )

    for rc, tc in zip(ref.get("canvases", []), target.get("canvases", [])):
        if rc.get("meanLuma") and tc.get("meanLuma") is not None:
            if (
                tc["meanLuma"] < rc["meanLuma"] * 0.55
                and rc["brightPixels"] > 20
                and tc["brightPixels"] < rc["brightPixels"] * 0.4
            ):
                add(
                    "P1",
                    "dim_canvas_render",
                    f"Target Canvas ({tc['node']}) luminance/highlights noticeably dimmer than Reference (meanLuma {tc['meanLuma']} vs {rc['meanLuma']}, brightPixels {tc['brightPixels']} vs {rc['brightPixels']}).",
                )

    return findings


def run_isolated_collect(
    browser,
    url: str,
    scope_sel: str | None,
    frame_sel: str | None,
    wait_ms: int,
    viewport_width: int,
    viewport_height: int,
) -> dict[str, Any]:
    """Collect inventory in a dedicated browser context to avoid shared storage or SPA state."""
    context = browser.new_context(
        viewport={"width": viewport_width, "height": viewport_height},
        device_scale_factor=2,
    )
    try:
        page = context.new_page()
        return collect_inventory(page, url, scope_sel, frame_sel, wait_ms)
    finally:
        context.close()


def main() -> int:
    from playwright.sync_api import sync_playwright

    args = parse_args()
    report: dict[str, Any] = {}
    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            ref_inv = None
            if args.ref_url:
                ref_inv = run_isolated_collect(
                    browser,
                    args.ref_url,
                    args.ref_scope,
                    args.ref_frame,
                    args.wait_ms,
                    args.viewport_width,
                    args.viewport_height,
                )
                report["reference"] = ref_inv
            tgt_inv = run_isolated_collect(
                browser,
                args.target_url,
                args.target_scope,
                None,
                args.wait_ms,
                args.viewport_width,
                args.viewport_height,
            )
            report["target"] = tgt_inv
            if ref_inv is not None:
                report["findings"] = compare_inventories(
                    ref_inv, tgt_inv, args.capsule_safe_px
                )
        finally:
            browser.close()

    rendered = json.dumps(report, ensure_ascii=False, indent=2)
    if args.out:
        out_path = Path(args.out).resolve()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(rendered, encoding="utf-8")
    print(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
