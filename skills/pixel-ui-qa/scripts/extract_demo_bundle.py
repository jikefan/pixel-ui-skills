#!/usr/bin/env python3
"""Extract embedded HTML sub-documents, raster/SVG assets, and CSS tokens from single-file HTML demos.

Safely handles 15MB+ self-contained interactive prototypes containing JSON-escaped sub-HTML
string literals (e.g. `const SRC_OWNER = "..."`) and hundreds of base64 data URIs without
regex backtracking. Audits static asset byte budgets (optional `--max-asset-bytes`) and emits
compressed candidates when raster images exceed mobile bundle thresholds.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import re
from pathlib import Path
from typing import Any

from PIL import Image

DATA_URI_PREFIX = "data:image/"
DEFAULT_MAX_ASSET_BYTES = 25600


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Extract assets & CSS tokens from a single-file HTML demo.")
    parser.add_argument("--html", required=True, help="Path to single-file prototype HTML.")
    parser.add_argument("--out", required=True, help="Output directory for extracted artifacts.")
    parser.add_argument(
        "--max-asset-bytes",
        type=int,
        default=DEFAULT_MAX_ASSET_BYTES,
        help="Static bundle byte ceiling per asset (default: 25600).",
    )
    return parser.parse_args()


def iter_embedded_html_strings(raw_html: str) -> list[tuple[str, str]]:
    """Scan JS string literals containing full HTML sub-documents."""
    decoder = json.JSONDecoder()
    results: list[tuple[str, str]] = []
    assign_pat = re.compile(
        r'(?:const|let|var|window\.)\s*([A-Za-z0-9_$.]+)\s*=\s*"(?:\\u003[cC]|<)(?:!DOCTYPE|html|div|style)'
    )
    seen_names: set[str] = set()
    for match in assign_pat.finditer(raw_html):
        name = match.group(1).split(".")[-1]
        quote_idx = raw_html.find('"', match.start())
        if quote_idx == -1:
            continue
        try:
            decoded, _end = decoder.raw_decode(raw_html, quote_idx)
        except json.JSONDecodeError:
            continue
        if not isinstance(decoded, str) or len(decoded) < 2000:
            continue
        safe_name = re.sub(r"[^A-Za-z0-9_-]+", "_", name)
        if safe_name in seen_names:
            safe_name = f"{safe_name}_{len(results)}"
        seen_names.add(safe_name)
        results.append((safe_name, decoded))
    return results


def strip_data_uris(html_text: str) -> tuple[str, list[dict[str, Any]]]:
    """Scan and replace `data:image/...;base64,...` strings cleanly in linear time."""
    out_parts: list[str] = []
    extracted: list[dict[str, Any]] = []
    pos = 0
    n = len(html_text)
    base64_chars = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/=_- \r\n")

    while pos < n:
        idx = html_text.find(DATA_URI_PREFIX, pos)
        if idx == -1:
            out_parts.append(html_text[pos:])
            break
        out_parts.append(html_text[pos:idx])
        marker = html_text.find(";base64,", idx, idx + 48)
        if marker == -1:
            out_parts.append(DATA_URI_PREFIX)
            pos = idx + len(DATA_URI_PREFIX)
            continue

        subtype = html_text[idx + len(DATA_URI_PREFIX) : marker].lower()
        b64_start = marker + len(";base64,")
        b64_end = b64_start
        while b64_end < n and html_text[b64_end] in base64_chars:
            b64_end += 1

        b64_payload = "".join(html_text[b64_start:b64_end].split())
        if len(b64_payload) < 16:
            out_parts.append(html_text[idx:b64_end])
            pos = b64_end
            continue

        ctx_before = html_text[max(0, idx - 90) : idx].replace("\n", " ").strip()
        extracted.append(
            {
                "subtype": subtype,
                "b64": b64_payload,
                "context": ctx_before[-80:],
            }
        )
        out_parts.append(f"data:image/{subtype};base64,<OMITTED:{len(extracted)}>")
        pos = b64_end

    return "".join(out_parts), extracted


def ext_from_subtype(subtype: str) -> str:
    if "svg" in subtype:
        return "svg"
    if "webp" in subtype:
        return "webp"
    if "jpeg" in subtype or "jpg" in subtype:
        return "jpg"
    if "gif" in subtype:
        return "gif"
    return "png"


def compress_to_budget(raw_bytes: bytes, ext: str, max_bytes: int, dest_base: Path) -> Path | None:
    """Create a bundle-budget-compliant copy when a raster asset exceeds limit."""
    if ext in {"svg", "gif"}:
        return None
    try:
        im = Image.open(io.BytesIO(raw_bytes))
    except Exception:
        return None

    scale = 1.0
    for _ in range(5):
        candidate = im
        if scale < 0.99:
            new_w = max(32, int(im.width * scale))
            new_h = max(32, int(im.height * scale))
            candidate = im.resize((new_w, new_h), Image.Resampling.LANCZOS)

        buf = io.BytesIO()
        if candidate.mode in {"RGBA", "LA", "PA"} or ext == "png":
            quant = candidate.convert("RGBA").quantize(colors=256, method=Image.Quantize.FASTOCTREE)
            quant.save(buf, format="PNG", optimize=True)
            out_path = dest_base.with_suffix(".png")
        else:
            candidate.convert("RGB").save(buf, format="JPEG", quality=80, optimize=True)
            out_path = dest_base.with_suffix(".jpg")

        if buf.tell() <= max_bytes:
            out_path.write_bytes(buf.getvalue())
            return out_path
        scale *= 0.78

    return None


def save_assets(
    items: list[dict[str, Any]],
    assets_dir: Path,
    budget_dir: Path,
    max_bytes: int,
    source_tag: str,
    seen_hashes: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for item in items:
        try:
            raw_bytes = base64.b64decode(item["b64"], validate=False)
        except Exception:
            continue
        if len(raw_bytes) < 24:
            continue

        digest = hashlib.sha256(raw_bytes).hexdigest()
        if digest in seen_hashes:
            existing = dict(seen_hashes[digest])
            existing["source_tag"] = source_tag
            existing["context"] = item["context"]
            records.append(existing)
            continue

        ext = ext_from_subtype(item["subtype"])
        idx = len(seen_hashes) + 1
        out_path = assets_dir / f"asset_{idx:03d}_{digest[:8]}.{ext}"
        out_path.write_bytes(raw_bytes)

        width, height = None, None
        if ext != "svg":
            try:
                with Image.open(io.BytesIO(raw_bytes)) as im:
                    width, height = im.size
            except Exception:
                pass

        budget_ready_path = None
        if len(raw_bytes) > max_bytes:
            candidate = compress_to_budget(
                raw_bytes, ext, max_bytes, budget_dir / f"asset_{idx:03d}_{digest[:8]}"
            )
            if candidate:
                budget_ready_path = str(candidate)

        rec = {
            "id": idx,
            "sha256": digest[:12],
            "file": str(out_path),
            "ext": ext,
            "bytes": len(raw_bytes),
            "exceeds_budget_limit": len(raw_bytes) > max_bytes,
            "compressed_file": budget_ready_path,
            "dimensions": [width, height] if width and height else None,
            "source_tag": source_tag,
            "context": item["context"],
        }
        seen_hashes[digest] = rec
        records.append(rec)
    return records


def extract_css_tokens(html_text: str, source_tag: str) -> dict[str, Any]:
    style_blocks = re.findall(r"<style[^>]*>(.*?)</style>", html_text, re.S)
    css = "\n".join(style_blocks)

    root_vars = re.findall(r"(--[A-Za-z0-9_-]+)\s*:\s*([^;}{]+)", css)
    unique_vars: dict[str, str] = {}
    for k, v in root_vars:
        if k not in unique_vars:
            unique_vars[k] = v.strip()[:160]

    gradients = sorted(
        {
            " ".join(g.split())[:220]
            for g in re.findall(r"(?:radial|linear|conic)-gradient\([^;}{]+\)", css)
        }
    )
    blurs = sorted(
        {
            " ".join(b.split())[:140]
            for b in re.findall(r"(?:backdrop-filter\s*:\s*[^;}{]+)", css)
        }
    )
    shadows = sorted(
        {
            " ".join(s.split())[:180]
            for s in re.findall(r"box-shadow\s*:\s*([^;}{]+)", css)
            if "none" not in s
        }
    )
    px_sizes = sorted({float(m) for m in re.findall(r"font-size\s*:\s*(\d+(?:\.\d+)?)px", css)})
    radii = sorted({m.strip()[:60] for m in re.findall(r"border-radius\s*:\s*([^;}{]+)", css)})
    keyframe_names = sorted(set(re.findall(r"@keyframes\s+([A-Za-z0-9_-]+)", css)))
    has_css_inset = len(re.findall(r"\binset\s*:", css))

    return {
        "source_tag": source_tag,
        "css_bytes": len(css),
        "css_vars": unique_vars,
        "gradients": gradients[:40],
        "backdrop_filters": blurs[:20],
        "box_shadows": shadows[:30],
        "font_sizes_px": px_sizes,
        "font_sizes_rpx_approx": [round(x * 2, 1) for x in px_sizes],
        "border_radii": radii[:25],
        "keyframes": keyframe_names[:30],
        "raw_css_inset_count": has_css_inset,
        "raw_css": css,
    }


def write_tokens_markdown(
    token_reports: list[dict[str, Any]], asset_records: list[dict[str, Any]], max_bytes: int, dest: Path
) -> None:
    lines: list[str] = [
        "# Demo Design Tokens & Asset Extraction Summary",
        "",
        f"- Extracted unique visual assets: **{len(asset_records)}**",
        f"- Exceeding `{max_bytes}` B asset limit: **{sum(1 for a in asset_records if a['exceeds_budget_limit'])}**",
        "",
        "## Mobile Viewport & Compatibility Hints",
        "- Typical prototype viewport is `375px`–`402px` wide; map to `750rpx` responsive grids cleanly where used.",
        "- Expand CSS `inset:` to `top / right / bottom / left` when targeting legacy iOS WebViews or mini-program runtimes.",
        "- Prefer extracted raster/SVG assets over plain CSS boxes for textured ribbons, maps, and miniature UI illustrations.",
        "",
    ]

    for rep in token_reports:
        lines.append(f"## Sub-document: `{rep['source_tag']}` ({rep['css_bytes']} CSS bytes)")
        if rep["css_vars"]:
            lines.append("### Key CSS Variables")
            for k, v in list(rep["css_vars"].items())[:25]:
                lines.append(f"- `{k}: {v}`")
        if rep["gradients"]:
            lines.append("### Gradients")
            for g in rep["gradients"][:15]:
                lines.append(f"- `{g}`")
        if rep["backdrop_filters"]:
            lines.append("### Backdrop Filters")
            for b in rep["backdrop_filters"][:10]:
                lines.append(f"- `{b}`")
        if rep["box_shadows"]:
            lines.append("### Shadows")
            for s in rep["box_shadows"][:12]:
                lines.append(f"- `{s}`")
        if rep["font_sizes_px"]:
            lines.append(
                f"### Typography Scale (`px` -> `2x`): `{list(zip(rep['font_sizes_px'], rep['font_sizes_rpx_approx']))[:16]}`"
            )
        lines.append("")

    if asset_records:
        lines.append("## Top Extracted Assets (Sorted by Bytes)")
        top_assets = sorted(asset_records, key=lambda x: x["bytes"], reverse=True)[:40]
        for a in top_assets:
            dim = f"{a['dimensions'][0]}x{a['dimensions'][1]}" if a["dimensions"] else "-"
            budget_flag = (
                f"OVER ({a['compressed_file'] or 'needs manual resize'})"
                if a["exceeds_budget_limit"]
                else "OK"
            )
            lines.append(
                f"- `#{a['id']:03d}` `{Path(a['file']).name}` ({a['bytes']} B, {dim}, {a['source_tag']}, Budget:{budget_flag}) ctx=`{a['context']}`"
            )
    dest.write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    args = parse_args()
    html_path = Path(args.html).resolve()
    out_dir = Path(args.out).resolve()
    for sub in ("subdocs", "readable", "css", "assets", "assets_mp_ready"):
        (out_dir / sub).mkdir(parents=True, exist_ok=True)

    raw_html = html_path.read_text(encoding="utf-8", errors="ignore")
    embedded = iter_embedded_html_strings(raw_html)

    seen_hashes: dict[str, dict[str, Any]] = {}
    all_assets: list[dict[str, Any]] = []
    token_reports: list[dict[str, Any]] = []

    top_stripped, top_img_items = strip_data_uris(raw_html)
    (out_dir / "readable" / "top_level.stripped.html").write_text(top_stripped, encoding="utf-8")
    all_assets.extend(
        save_assets(
            top_img_items,
            out_dir / "assets",
            out_dir / "assets_mp_ready",
            args.max_asset_bytes,
            "top_level",
            seen_hashes,
        )
    )
    top_tokens = extract_css_tokens(top_stripped, "top_level")
    (out_dir / "css" / "top_level.css").write_text(top_tokens.pop("raw_css"), encoding="utf-8")
    token_reports.append(top_tokens)

    subdoc_manifest: list[dict[str, Any]] = []
    for name, sub_html in embedded:
        sub_file = out_dir / "subdocs" / f"{name}.html"
        sub_file.write_text(sub_html, encoding="utf-8")
        stripped, img_items = strip_data_uris(sub_html)
        stripped_file = out_dir / "readable" / f"{name}.stripped.html"
        stripped_file.write_text(stripped, encoding="utf-8")
        assets = save_assets(
            img_items,
            out_dir / "assets",
            out_dir / "assets_mp_ready",
            args.max_asset_bytes,
            name,
            seen_hashes,
        )
        all_assets.extend(assets)
        tok = extract_css_tokens(stripped, name)
        (out_dir / "css" / f"{name}.css").write_text(tok.pop("raw_css"), encoding="utf-8")
        token_reports.append(tok)
        subdoc_manifest.append(
            {
                "name": name,
                "html_file": str(sub_file),
                "stripped_file": str(stripped_file),
                "raw_chars": len(sub_html),
                "asset_count": len(assets),
            }
        )

    write_tokens_markdown(
        token_reports, list(seen_hashes.values()), args.max_asset_bytes, out_dir / "tokens_summary.md"
    )
    manifest = {
        "source_html": str(html_path),
        "subdocs": subdoc_manifest,
        "unique_assets_count": len(seen_hashes),
        "assets": list(seen_hashes.values()),
        "token_reports": token_reports,
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        json.dumps(
            {
                "ok": True,
                "out_dir": str(out_dir),
                "subdocs": [s["name"] for s in subdoc_manifest],
                "unique_assets": len(seen_hashes),
                "oversized_assets": sum(1 for a in seen_hashes.values() if a["exceeds_budget_limit"]),
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
