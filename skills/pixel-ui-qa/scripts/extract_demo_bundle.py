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
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from PIL import Image

DATA_URI_PREFIX = "data:image/"
DEFAULT_MAX_ASSET_BYTES = 25600

SURFACE_PROPS = frozenset(
    {
        "background",
        "background-color",
        "background-image",
        "border",
        "border-color",
        "border-radius",
        "box-shadow",
        "backdrop-filter",
        "-webkit-backdrop-filter",
        "padding",
        "gap",
        "position",
        "z-index",
        "overflow",
        "opacity",
    }
)
DIM_PROPS = frozenset(
    {"width", "height", "min-width", "max-width", "min-height", "max-height"}
)
INDEXED_CSS_PROPS = SURFACE_PROPS | DIM_PROPS
CONTAINER_TAGS = frozenset(
    {"nav", "header", "main", "section", "article", "aside", "footer", "div", "canvas"}
)
VOID_TAGS = frozenset(
    {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr",
    }
)
LAYOUT_MARKERS = (
    "nav",
    "topbar",
    "hero",
    "sticky",
    "quota",
    "shelf",
    "slot",
    "card",
    "front",
    "back",
    "slab",
    "pile",
    "stage",
    "modal",
    "scrim",
    "sheet",
    "dock",
    "tabbar",
    "fs",
    "radar",
    "sign",
    "persona",
    "job",
    "crumb",
    "list",
    "cover",
)
OUTER_MARKERS = frozenset(
    {
        "nav",
        "topbar",
        "hero",
        "sticky",
        "quota",
        "shelf",
        "slot",
        "card",
        "modal",
        "scrim",
        "sheet",
        "dock",
        "tabbar",
        "fs",
        "radar",
        "sign",
    }
)
INNER_MARKERS = frozenset(
    {
        "front",
        "back",
        "slab",
        "pile",
        "stage",
        "persona",
        "job",
        "crumb",
        "list",
        "cover",
    }
)
AT_CONTAINER_PREFIXES = ("@media", "@supports", "@layer", "@container", "@document")
TRANSPARENT_VALUES = frozenset(
    {"none", "transparent", "rgba(0,0,0,0)", "rgba(0, 0, 0, 0)"}
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Extract assets & CSS tokens from a single-file HTML demo."
    )
    parser.add_argument(
        "--html", required=True, help="Path to single-file prototype HTML."
    )
    parser.add_argument(
        "--out", required=True, help="Output directory for extracted artifacts."
    )
    parser.add_argument(
        "--max-asset-bytes",
        type=int,
        default=DEFAULT_MAX_ASSET_BYTES,
        help="Static bundle byte ceiling per asset (default: 25600).",
    )
    parser.add_argument(
        "--probe-live",
        action="store_true",
        help="Optionally probe subdoc HTML files in headless Chromium to capture live boxes and computed styles.",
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
    base64_chars = frozenset(
        "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/=_- \r\n"
    )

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


def compress_to_budget(
    raw_bytes: bytes, ext: str, max_bytes: int, dest_base: Path
) -> Path | None:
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
            quant = candidate.convert("RGBA").quantize(
                colors=256, method=Image.Quantize.FASTOCTREE
            )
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
    px_sizes = sorted(
        {float(m) for m in re.findall(r"font-size\s*:\s*(\d+(?:\.\d+)?)px", css)}
    )
    radii = sorted(
        {m.strip()[:60] for m in re.findall(r"border-radius\s*:\s*([^;}{]+)", css)}
    )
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


def _split_top_level(text: str, sep: str) -> list[str]:
    parts: list[str] = []
    buf: list[str] = []
    paren = 0
    bracket = 0
    quote: str | None = None
    i = 0
    while i < len(text):
        ch = text[i]
        if quote:
            buf.append(ch)
            if ch == "\\" and i + 1 < len(text):
                i += 1
                buf.append(text[i])
            elif ch == quote:
                quote = None
        elif ch in ("'", '"'):
            quote = ch
            buf.append(ch)
        elif ch == "(":
            paren += 1
            buf.append(ch)
        elif ch == ")":
            paren = max(0, paren - 1)
            buf.append(ch)
        elif ch == "[":
            bracket += 1
            buf.append(ch)
        elif ch == "]":
            bracket = max(0, bracket - 1)
            buf.append(ch)
        elif ch == sep and paren == 0 and bracket == 0:
            part = "".join(buf).strip()
            if part:
                parts.append(part)
            buf.clear()
        else:
            buf.append(ch)
        i += 1
    tail = "".join(buf).strip()
    if tail:
        parts.append(tail)
    return parts


def _parse_css_declarations(body: str) -> tuple[dict[str, str], bool, bool]:
    decls: dict[str, str] = {}
    has_important = False
    for raw_decl in _split_top_level(body, ";"):
        if ":" not in raw_decl:
            continue
        prop, val = raw_decl.split(":", 1)
        prop_l = prop.strip().lower()
        if prop_l not in INDEXED_CSS_PROPS:
            continue
        val_clean = " ".join(val.strip().split())
        if "!important" in val_clean.lower():
            has_important = True
        decls[prop_l] = val_clean[:220]

    bg_val = (decls.get("background") or decls.get("background-color") or "").lower()
    bg_core = re.sub(r"\s*!important\b", "", bg_val).strip()
    shadow_core = re.sub(
        r"\s*!important\b", "", decls.get("box-shadow", "").lower()
    ).strip()
    is_transparent_reset = bg_core in TRANSPARENT_VALUES or (
        not bg_core and shadow_core == "none"
    )
    return decls, has_important, is_transparent_reset


def _parse_css_surface_rules(css_text: str) -> list[dict[str, Any]]:
    cleaned = re.sub(r"/\*.*?\*/", "", css_text, flags=re.S)
    rules: list[dict[str, Any]] = []

    def scan_block(start: int, end: int) -> None:
        i = start
        header_start = start
        quote: str | None = None
        while i < end:
            ch = cleaned[i]
            if quote:
                if ch == "\\" and i + 1 < end:
                    i += 2
                    continue
                if ch == quote:
                    quote = None
                i += 1
                continue
            if ch in ("'", '"'):
                quote = ch
                i += 1
                continue
            if ch == ";":
                header_start = i + 1
                i += 1
                continue
            if ch == "{":
                header = cleaned[header_start:i].strip()
                depth = 1
                j = i + 1
                inner_q: str | None = None
                while j < end and depth > 0:
                    cj = cleaned[j]
                    if inner_q:
                        if cj == "\\" and j + 1 < end:
                            j += 2
                            continue
                        if cj == inner_q:
                            inner_q = None
                    elif cj in ("'", '"'):
                        inner_q = cj
                    elif cj == "{":
                        depth += 1
                    elif cj == "}":
                        depth -= 1
                    j += 1
                body_end = j - 1 if depth == 0 else j
                header_l = header.lower()
                if header_l.startswith("@"):
                    if header_l.startswith(AT_CONTAINER_PREFIXES):
                        scan_block(i + 1, body_end)
                elif header:
                    decls, has_imp, is_reset = _parse_css_declarations(
                        cleaned[i + 1 : body_end]
                    )
                    if decls:
                        for sel in _split_top_level(header, ","):
                            norm_sel = " ".join(sel.split())
                            if (
                                not norm_sel
                                or norm_sel == "*"
                                or "::" in norm_sel
                                or ":before" in norm_sel
                                or ":after" in norm_sel
                            ):
                                continue
                            rules.append(
                                {
                                    "selector": norm_sel,
                                    "declarations": decls,
                                    "important": has_imp,
                                    "has_not": ":not(" in norm_sel,
                                    "transparent_reset": is_reset,
                                }
                            )
                i = j
                header_start = j
                continue
            i += 1

    scan_block(0, len(cleaned))
    return rules


def _tokenize_ident(ident: str) -> list[str]:
    snake = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", ident).lower()
    return [tok for tok in re.split(r"[-_\s]+", snake) if tok]


def _matched_markers(id_val: str, classes: list[str]) -> set[str]:
    idents = ([id_val] if id_val else []) + classes
    hits: set[str] = set()
    for ident in idents:
        low = ident.lower()
        tokens = set(_tokenize_ident(ident))
        for marker in LAYOUT_MARKERS:
            if marker == "fs":
                if "fs" in tokens:
                    hits.add(marker)
            elif marker in low or marker in tokens:
                hits.add(marker)
    return hits


def _match_compound_selector(compound: str, node: dict[str, Any]) -> bool:
    sel = compound.strip()
    if not sel or sel == "*":
        return False
    if ":has(" in sel:
        return False

    not_args: list[str] = []

    def _collect_not(match: re.Match[str]) -> str:
        not_args.append(match.group(1))
        return ""

    sel = re.sub(r":not\(([^()]+)\)", _collect_not, sel)
    for neg in not_args:
        for sub in _split_top_level(neg, ","):
            if _match_compound_selector(sub, node):
                return False

    is_args: list[str] = []

    def _collect_is(match: re.Match[str]) -> str:
        is_args.append(match.group(1))
        return ""

    sel = re.sub(r":(?:is|where)\(([^()]+)\)", _collect_is, sel)
    for grp in is_args:
        if not any(
            _match_compound_selector(sub, node) for sub in _split_top_level(grp, ",")
        ):
            return False

    sel = re.sub(r":[A-Za-z0-9_-]+(?:\([^()]*\))?", "", sel).strip()
    if not sel or sel == "*":
        return False

    attrs_required = re.findall(
        r"\[([A-Za-z0-9_-]+)(?:=[\"']?([^\"'\]]*)[\"']?)?\]", sel
    )
    sel_no_attr = re.sub(r"\[[^\]]*\]", "", sel)
    tag_match = re.match(r"^([A-Za-z][A-Za-z0-9_-]*)", sel_no_attr)
    req_tag = tag_match.group(1).lower() if tag_match else None
    req_ids = re.findall(r"#([A-Za-z0-9_-]+)", sel_no_attr)
    req_classes = re.findall(r"\.([A-Za-z0-9_-]+)", sel_no_attr)
    if req_tag is None and not req_ids and not req_classes and not attrs_required:
        return False

    if req_tag and node["tag"] != req_tag:
        return False
    if any(rid != node["id"] for rid in req_ids):
        return False
    node_classes = node["classes_set"]
    if any(cls not in node_classes for cls in req_classes):
        return False
    node_attrs = node["attrs"]
    for attr_name, attr_val in attrs_required:
        if attr_name not in node_attrs:
            return False
        if attr_val and node_attrs[attr_name] != attr_val:
            return False
    return True


def _split_selector_chain(selector: str) -> list[tuple[str | None, str]]:
    tokens: list[tuple[str | None, str]] = []
    buf: list[str] = []
    paren = 0
    bracket = 0
    quote: str | None = None
    pending_comb: str | None = None
    i = 0
    while i < len(selector):
        ch = selector[i]
        if quote:
            buf.append(ch)
            if ch == quote:
                quote = None
        elif ch in ("'", '"'):
            quote = ch
            buf.append(ch)
        elif ch == "(":
            paren += 1
            buf.append(ch)
        elif ch == ")":
            paren = max(0, paren - 1)
            buf.append(ch)
        elif ch == "[":
            bracket += 1
            buf.append(ch)
        elif ch == "]":
            bracket = max(0, bracket - 1)
            buf.append(ch)
        elif paren == 0 and bracket == 0 and (ch == ">" or ch.isspace()):
            if buf:
                tokens.append((pending_comb, "".join(buf)))
                buf.clear()
                pending_comb = None
            if ch == ">":
                pending_comb = ">"
            elif pending_comb is None:
                pending_comb = " "
        else:
            if ch in ("+", "~") and paren == 0 and bracket == 0:
                return []
            buf.append(ch)
        i += 1
    if buf:
        tokens.append((pending_comb, "".join(buf)))
    return tokens


def _selector_matches_chain(
    selector: str, node: dict[str, Any], ancestors: list[dict[str, Any]]
) -> bool:
    chain = _split_selector_chain(selector)
    if not chain:
        return False
    _, target_part = chain[-1]
    if not _match_compound_selector(target_part, node):
        return False
    if len(chain) == 1:
        return True

    anc_idx = len(ancestors) - 1
    for idx in range(len(chain) - 2, -1, -1):
        comb = chain[idx + 1][0]
        _, part = chain[idx]
        if comb == ">":
            if anc_idx < 0 or not _match_compound_selector(part, ancestors[anc_idx]):
                return False
            anc_idx -= 1
        else:
            found = False
            while anc_idx >= 0:
                if _match_compound_selector(part, ancestors[anc_idx]):
                    found = True
                    anc_idx -= 1
                    break
                anc_idx -= 1
            if not found:
                return False
    return True


def _classify_rule_layer(
    rule: dict[str, Any], markers: set[str], has_captured_parent: bool
) -> str:
    if rule["transparent_reset"]:
        return "inner"
    is_inner_marker = bool(markers & INNER_MARKERS) and not bool(
        markers & OUTER_MARKERS
    )
    if is_inner_marker and (
        has_captured_parent or ">" in rule["selector"] or " " in rule["selector"]
    ):
        return "inner"
    return "outer"


class _ComponentHTMLParser(HTMLParser):
    def __init__(self, css_rules: list[dict[str, Any]]) -> None:
        super().__init__(convert_charrefs=True)
        self.css_rules = css_rules
        self.dom_stack: list[dict[str, Any]] = []
        self.components: list[dict[str, Any]] = []

    def _process_element(
        self, tag: str, attrs_list: list[tuple[str, str | None]], push: bool
    ) -> None:
        tag_l = tag.lower()
        attrs = {k.lower(): (v or "") for k, v in attrs_list}
        id_val = attrs.get("id", "").strip()
        classes = [c for c in attrs.get("class", "").split() if c]
        node_label = f"{tag_l}{'#' + id_val if id_val else ''}{'.' + '.'.join(classes[:3]) if classes else ''}"
        node_ctx = {
            "tag": tag_l,
            "id": id_val,
            "classes": classes,
            "classes_set": set(classes),
            "attrs": attrs,
            "node_label": node_label,
            "captured_idx": None,
        }

        if tag_l in CONTAINER_TAGS:
            markers = _matched_markers(id_val, classes)
            data_key = attrs.get("data-key") or attrs.get("data-card-key") or None
            role = attrs.get("role") or None
            if markers or data_key is not None or role == "dialog":
                parent_node = None
                parent_idx = None
                for anc in reversed(self.dom_stack):
                    if anc["captured_idx"] is not None:
                        parent_node = anc["node_label"]
                        parent_idx = anc["captured_idx"]
                        break

                outer_rules: list[dict[str, Any]] = []
                inner_rules: list[dict[str, Any]] = []
                width_hint: str | None = None
                height_hint: str | None = None

                inline_decls, inline_imp, inline_reset = _parse_css_declarations(
                    attrs.get("style", "")
                )
                if "width" in inline_decls:
                    width_hint = inline_decls["width"]
                if "height" in inline_decls:
                    height_hint = inline_decls["height"]

                for rule in self.css_rules:
                    if not _selector_matches_chain(
                        rule["selector"], node_ctx, self.dom_stack
                    ):
                        continue
                    decls = rule["declarations"]
                    if not width_hint and "width" in decls:
                        width_hint = decls["width"]
                    if not height_hint:
                        height_hint = (
                            decls.get("height")
                            or decls.get("min-height")
                            or decls.get("max-height")
                        )
                    layer = _classify_rule_layer(rule, markers, parent_idx is not None)
                    entry = {
                        "selector": rule["selector"],
                        "declarations": decls,
                        "important": rule["important"],
                        "has_not": rule["has_not"],
                        "transparent_reset": rule["transparent_reset"],
                    }
                    if layer == "inner":
                        inner_rules.append(entry)
                    else:
                        outer_rules.append(entry)

                if inline_decls:
                    inline_entry = {
                        "selector": "[inline-style]",
                        "declarations": inline_decls,
                        "important": inline_imp,
                        "has_not": False,
                        "transparent_reset": inline_reset,
                    }
                    if inline_reset or (
                        bool(markers & INNER_MARKERS)
                        and not bool(markers & OUTER_MARKERS)
                    ):
                        inner_rules.append(inline_entry)
                    else:
                        outer_rules.append(inline_entry)

                surface_role = (
                    "inner_surface"
                    if (
                        (inner_rules and not outer_rules)
                        or (
                            parent_idx is not None
                            and bool(markers & INNER_MARKERS)
                            and not bool(markers & OUTER_MARKERS)
                        )
                    )
                    else "outer_container"
                )
                comp_idx = len(self.components)
                node_ctx["captured_idx"] = comp_idx
                self.components.append(
                    {
                        "index": comp_idx,
                        "node": node_label,
                        "tag": tag_l,
                        "depth": len(self.dom_stack),
                        "parent": parent_node,
                        "parent_index": parent_idx,
                        "data_key": data_key,
                        "role": role,
                        "surface_role": surface_role,
                        "width_hint": width_hint,
                        "height_hint": height_hint,
                        "matched_rules": {
                            "outer": outer_rules,
                            "inner": inner_rules,
                        },
                    }
                )

        if push and tag_l not in VOID_TAGS:
            self.dom_stack.append(node_ctx)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._process_element(tag, attrs, push=True)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._process_element(tag, attrs, push=False)

    def handle_endtag(self, tag: str) -> None:
        tag_l = tag.lower()
        for idx in range(len(self.dom_stack) - 1, -1, -1):
            if self.dom_stack[idx]["tag"] == tag_l:
                del self.dom_stack[idx:]
                break


def extract_component_structure(
    html_text: str, source_tag: str, css_text: str
) -> dict[str, Any]:
    """Parse HTML container hierarchy and match outer vs inner CSS layout/surface rules."""
    effective_css = css_text
    if not effective_css:
        effective_css = "\n".join(
            re.findall(r"<style[^>]*>(.*?)</style>", html_text, re.S)
        )
    css_rules = _parse_css_surface_rules(effective_css)
    parser = _ComponentHTMLParser(css_rules)
    parser.feed(html_text)
    parser.close()

    outer_count = sum(len(c["matched_rules"]["outer"]) for c in parser.components)
    inner_count = sum(len(c["matched_rules"]["inner"]) for c in parser.components)
    return {
        "source_tag": source_tag,
        "components_count": len(parser.components),
        "indexed_css_rules_count": len(css_rules),
        "outer_rules_count": outer_count,
        "inner_rules_count": inner_count,
        "live_probed": False,
        "components": parser.components,
    }


CATEGORY_HINT_KEYWORDS: dict[str, tuple[str, ...]] = {
    "modal_physics": (
        '[data-key="radar"]',
        "radar",
        "pile",
        "physics",
        "matter",
        "-fs",
    ),
    "multi_tap_canvas": (
        '[data-key="sign"]',
        "hit",
        "canvas",
        "ripple",
        "sign",
        "star",
    ),
    "drag_reorder": ("pile", "pp", "slot", "drag", "reorder"),
    "interactive_modal": (
        "slot[data-key",
        "-fs",
        "modal",
        "sheet",
        "open",
        "data-key",
    ),
    "css_animation": ("-fs", "modal", "open", "canvas", "card"),
}
SECONDARY_HINT_WORDS = ("close", "badge", "count", "hint", "mode")


def _collect_trigger_candidates(
    html_body: str, scripts: str, css_clean: str
) -> list[str]:
    candidates: set[str] = set()
    combined = html_body + "\n" + scripts

    for m in re.finditer(
        r"data-(?:card-)?key\s*=\s*[\"']([A-Za-z0-9_-]+)[\"']", combined
    ):
        val = m.group(1)
        candidates.add(f'[data-key="{val}"]')

    for m in re.finditer(
        r"((?:\.slot|slot)\[data-key=[\"']([A-Za-z0-9_-]+)[\"']\])", combined
    ):
        candidates.add(f'.slot[data-key="{m.group(2)}"]')

    for m in re.finditer(
        r"<[^>]+\bclass\s*=\s*[\"'][^\"']*\bslot\b[^\"']*[\"'][^>]*\bdata-(?:card-)?key\s*=\s*[\"']([A-Za-z0-9_-]+)[\"']",
        html_body,
    ):
        candidates.add(f'.slot[data-key="{m.group(1)}"]')

    id_pat = r"(#[A-Za-z0-9_-]*(?:Fs|fs|Hit|Open|Btn|Close|Sheet|Modal|Radar|Pile|Sign|Star|Canvas|Ripple|Drag|Slot|Pp|Physics|Matter)[A-Za-z0-9_-]*)"
    candidates.update(re.findall(id_pat, combined))

    for m in re.finditer(r"\bid\s*=\s*[\"']([A-Za-z0-9_-]+)[\"']", html_body):
        ident = m.group(1)
        if re.search(
            r"(?:Fs|fs|Hit|Open|Btn|Sheet|Modal|Radar|Pile|Sign|Star|Canvas|Ripple|Drag|Slot|Pp|Physics|Matter)",
            ident,
        ):
            candidates.add(f"#{ident}")

    candidates.update(
        re.findall(
            r"(\.[A-Za-z0-9_-]+(?:-fs|-modal|-sheet|-hit|-pile|-canvas|-ripple)\b)",
            combined + "\n" + css_clean,
        )
    )
    candidates.update(
        re.findall(
            r"(\.[A-Za-z0-9_-]*(?:pile|slot|reorder|drag|(?<![a-zA-Z])pp(?![a-z]))[A-Za-z0-9_-]*)",
            html_body + "\n" + css_clean,
        )
    )
    for m in re.finditer(r"<canvas\b([^>]*)>", html_body, re.I):
        attrs = m.group(1)
        cid = re.search(r"\bid\s*=\s*[\"']([A-Za-z0-9_-]+)[\"']", attrs)
        ccls = re.search(r"\bclass\s*=\s*[\"']([A-Za-z0-9_-]+)", attrs)
        if cid:
            candidates.add(f"canvas#{cid.group(1)}")
        elif ccls:
            candidates.add(f"canvas.{ccls.group(1)}")
        else:
            candidates.add("canvas")

    return sorted(candidates)


def _rank_trigger_hints(
    candidates: list[str], category: str, limit: int = 8
) -> list[str]:
    keywords = CATEGORY_HINT_KEYWORDS.get(category, ())

    def score(cand: str) -> tuple[int, int, int, str]:
        low = cand.lower()
        rel = sum(
            (len(keywords) - idx + 1) * 10
            for idx, kw in enumerate(keywords)
            if kw in low
        )
        secondary_penalty = -6 if any(w in low for w in SECONDARY_HINT_WORDS) else 0
        has_rel = 1 if rel > 0 else 0
        return (-has_rel, -(rel + secondary_penalty), len(cand), cand)

    ranked = sorted(candidates, key=score)
    primary = [c for c in ranked if score(c)[0] < 0]
    fallback = [
        c
        for c in ranked
        if score(c)[0] == 0 and not any(w in c.lower() for w in SECONDARY_HINT_WORDS)
    ]
    remainder = [c for c in ranked if c not in primary and c not in fallback]
    return (primary + fallback + remainder)[:limit]


def detect_motion_specs(
    html_text: str, source_tag: str, css_text: str
) -> dict[str, Any]:
    """Scan CSS and JS motion signals to classify static-only vs motion-gated surfaces."""
    effective_css = css_text or "\n".join(
        re.findall(r"<style[^>]*>(.*?)</style>", html_text, re.S)
    )
    css_clean = re.sub(r"/\*.*?\*/", "", effective_css, flags=re.S)
    scripts = "\n".join(
        re.findall(r"<script[^>]*>(.*?)</script>", html_text, re.S | re.I)
    )
    html_body = re.sub(r"<style[^>]*>.*?</style>", "", html_text, flags=re.S | re.I)

    keyframe_names = sorted(
        set(re.findall(r"@keyframes\s+([A-Za-z0-9_-]+)", css_clean))
    )
    css_animations = [
        m.group(1).strip()
        for m in re.finditer(r"animation(?:-name)?\s*:\s*([^;}{]+)", css_clean, re.I)
        if not re.sub(r"\s*!important\b", "", m.group(1).strip().lower()).startswith(
            "none"
        )
    ]
    css_transitions = [
        m.group(1).strip()
        for m in re.finditer(r"transition\s*:\s*([^;}{]+)", css_clean, re.I)
        if not re.sub(r"\s*!important\b", "", m.group(1).strip().lower()).startswith(
            "none"
        )
    ]

    raf_count = len(re.findall(r"\brequestAnimationFrame\s*\(", scripts))

    physics_patterns = {
        "Matter": r"\bMatter\b",
        "Matter.Engine": r"\bMatter\.Engine\b",
        "collisionStart": r"\bcollisionStart\b",
        "Runner.run": r"\bRunner\.run\b",
        "gravity": r"\bgravity\b",
        "velocity": r"\bvelocity\b",
    }
    physics_signals = [
        name for name, pat in physics_patterns.items() if re.search(pat, scripts)
    ]

    multi_tap_patterns = {
        "ripples.push": r"ripples\.push\b",
        "max_ripples": r"\bmax_ripples\b",
        "clickCount": r"\bclickCount\b",
        "tapCount": r"\btapCount\b",
        ".length >": r"\.length\s*>",
        "pushWaterRipple": r"\bpushWaterRipple\b",
    }
    multi_tap_signals = [
        name
        for name, pat in multi_tap_patterns.items()
        if re.search(pat, scripts, re.I if name == "max_ripples" else 0)
    ]

    gesture_patterns = {
        "pointerdown": r"\bpointerdown\b",
        "touchstart": r"\btouchstart\b",
        "draggable": r"draggable\s*=\s*[\"']?true[\"']?|\bondragstart\b",
        "reordering": r"\breordering\b",
    }
    gesture_signals = [
        name
        for name, pat in gesture_patterns.items()
        if re.search(pat, scripts)
        or (name in {"draggable", "reordering"} and re.search(pat, html_body))
    ]

    modal_signals: list[str] = []
    if re.search(r"classList\.add\(\s*['\"](?:active|open)['\"]\s*\)", scripts):
        modal_signals.append("classList.add('active'|'open')")
    fs_classes = sorted(
        set(re.findall(r"\b([A-Za-z0-9_-]+-fs|[a-z]+Fs)\b", html_body + "\n" + scripts))
    )
    if fs_classes:
        modal_signals.extend(fs_classes[:6])

    has_js_modal_anim = bool(modal_signals and (keyframe_names or css_animations))
    has_motion = bool(
        raf_count > 0
        or physics_signals
        or multi_tap_signals
        or gesture_signals
        or has_js_modal_anim
    )
    mode = "motion_gated" if has_motion else "static_only"

    trigger_candidates = _collect_trigger_candidates(html_body, scripts, css_clean)

    triggers: list[dict[str, Any]] = []
    if physics_signals:
        triggers.append(
            {
                "id": f"{source_tag}:modal_physics",
                "category": "modal_physics",
                "interaction_type": "tap",
                "signals": physics_signals
                + (["requestAnimationFrame"] if raf_count else []),
                "trigger_hints": _rank_trigger_hints(
                    trigger_candidates, "modal_physics"
                ),
                "recommended_sample_ms": [0, 180, 450, 900, 1500],
            }
        )
    if multi_tap_signals:
        triggers.append(
            {
                "id": f"{source_tag}:multi_tap_canvas",
                "category": "multi_tap_canvas",
                "interaction_type": "multi_tap",
                "signals": multi_tap_signals,
                "trigger_hints": _rank_trigger_hints(
                    trigger_candidates, "multi_tap_canvas"
                ),
                "recommended_sample_ms": [0, 180, 450, 900, 1500],
            }
        )
    if gesture_signals:
        triggers.append(
            {
                "id": f"{source_tag}:drag_reorder",
                "category": "drag_reorder",
                "interaction_type": "drag",
                "signals": gesture_signals,
                "trigger_hints": _rank_trigger_hints(
                    trigger_candidates, "drag_reorder"
                ),
                "recommended_sample_ms": [0, 150, 350, 700],
            }
        )
    if has_js_modal_anim:
        triggers.append(
            {
                "id": f"{source_tag}:interactive_modal",
                "category": "interactive_modal",
                "interaction_type": "tap",
                "signals": modal_signals,
                "trigger_hints": _rank_trigger_hints(
                    trigger_candidates, "interactive_modal"
                ),
                "recommended_sample_ms": [0, 160, 420, 900],
            }
        )
    if has_motion and (
        raf_count > 0
        or (
            keyframe_names
            and not (physics_signals or multi_tap_signals or has_js_modal_anim)
        )
    ):
        triggers.append(
            {
                "id": f"{source_tag}:css_animation",
                "category": "css_animation",
                "interaction_type": "observe",
                "signals": (["requestAnimationFrame"] if raf_count else [])
                + keyframe_names[:6],
                "trigger_hints": _rank_trigger_hints(
                    trigger_candidates, "css_animation"
                ),
                "recommended_sample_ms": [0, 300, 700, 1200],
            }
        )

    return {
        "source_tag": source_tag,
        "has_motion": has_motion,
        "mode": mode,
        "counts": {
            "keyframes": len(keyframe_names),
            "css_animations": len(css_animations),
            "css_transitions": len(css_transitions),
            "request_animation_frame": raf_count,
            "physics_signals": len(physics_signals),
            "multi_tap_signals": len(multi_tap_signals),
            "gesture_signals": len(gesture_signals),
            "modal_signals": len(modal_signals),
        },
        "signals": {
            "keyframes": keyframe_names[:20],
            "physics": physics_signals,
            "multi_tap": multi_tap_signals,
            "gesture": gesture_signals,
            "modal_open": modal_signals,
        },
        "triggers": triggers,
    }


LIVE_PROBE_JS = r"""
() => {
  const tags = new Set(['NAV','HEADER','MAIN','SECTION','ARTICLE','ASIDE','FOOTER','DIV','CANVAS']);
  const markers = ['nav','topbar','hero','sticky','quota','shelf','slot','card','front','back','slab','pile','stage','modal','scrim','sheet','dock','tabbar','fs','radar','sign','persona','job','crumb','list','cover'];
  const out = [];
  for (const el of document.querySelectorAll('*')) {
    if (!tags.has(el.tagName)) continue;
    const id = el.id || '';
    const cls = typeof el.className === 'string' ? el.className.trim().split(/\s+/).filter(Boolean) : [];
    const key = el.getAttribute('data-key') || el.getAttribute('data-card-key');
    const role = el.getAttribute('role');
    const idLow = id.toLowerCase();
    const clsLow = cls.join(' ').toLowerCase();
    const rawStr = id + ' ' + cls.join(' ');
    const lowStr = idLow + ' ' + clsLow;
    const hasMarker = markers.some(m => m === 'fs' ? (/(^|[-_\s])fs($|[-_\s])/.test(lowStr) || /[a-z0-9]Fs\b/.test(rawStr)) : (idLow.includes(m) || clsLow.includes(m)));
    if (!hasMarker && !key && role !== 'dialog') continue;
    const r = el.getBoundingClientRect();
    const cs = getComputedStyle(el);
    const node = el.tagName.toLowerCase() + (id ? '#' + id : '') + (cls.length ? '.' + cls.slice(0, 3).join('.') : '');
    out.push({
      node,
      data_key: key,
      live: {
        x: Math.round(r.left),
        y: Math.round(r.top),
        w: Math.round(r.width),
        h: Math.round(r.height),
        backgroundColor: cs.backgroundColor,
        backgroundImage: cs.backgroundImage === 'none' ? 'none' : cs.backgroundImage.slice(0, 140),
        borderRadius: cs.borderRadius,
        boxShadow: cs.boxShadow === 'none' ? 'none' : cs.boxShadow.slice(0, 120),
        backdropFilter: cs.backdropFilter || cs.webkitBackdropFilter || 'none',
        padding: cs.padding,
        position: cs.position,
        zIndex: cs.zIndex,
        overflow: cs.overflow,
      },
    });
  }
  return out;
}
"""


def probe_live_subdocs(
    targets: list[tuple[str, Path]], structures: dict[str, dict[str, Any]]
) -> None:
    """Enrich key component nodes with live computed boxes and surface styles via Chromium."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        for struct in structures.values():
            struct["live_probe_error"] = "playwright.sync_api not available"
        return

    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            for tag, html_file in targets:
                struct = structures.get(tag)
                if not struct:
                    continue
                context = browser.new_context(
                    viewport={"width": 390, "height": 844}, device_scale_factor=2
                )
                try:
                    page = context.new_page()
                    page.goto(
                        html_file.resolve().as_uri(),
                        wait_until="domcontentloaded",
                        timeout=15000,
                    )
                    page.wait_for_timeout(600)
                    live_items = page.evaluate(LIVE_PROBE_JS)
                    for item in live_items:
                        item["used"] = False
                    by_key_node: dict[tuple[str | None, str], list[dict[str, Any]]] = {}
                    by_node: dict[str, list[dict[str, Any]]] = {}
                    for item in live_items:
                        by_key_node.setdefault(
                            (item["data_key"], item["node"]), []
                        ).append(item)
                        by_node.setdefault(item["node"], []).append(item)
                    matched = 0
                    for comp in struct["components"]:
                        bucket = by_key_node.get(
                            (comp["data_key"], comp["node"])
                        ) or by_node.get(comp["node"])
                        if bucket:
                            while bucket and bucket[0]["used"]:
                                bucket.pop(0)
                            if bucket:
                                chosen = bucket.pop(0)
                                chosen["used"] = True
                                comp["live_style"] = chosen["live"]
                                matched += 1
                    dynamic_extra = [
                        {
                            "node": item["node"],
                            "data_key": item["data_key"],
                            "live_style": item["live"],
                        }
                        for item in live_items
                        if not item["used"]
                        and item["live"]["w"] > 0
                        and item["live"]["h"] > 0
                    ]
                    struct["live_probed"] = True
                    struct["live_matched_count"] = matched
                    if dynamic_extra:
                        struct["live_dynamic_components"] = dynamic_extra[:60]
                except Exception as exc:
                    struct["live_probe_error"] = str(exc)[:180]
                finally:
                    context.close()
        finally:
            browser.close()


def _format_rule_summary(rule: dict[str, Any]) -> str:
    decls = "; ".join(f"{k}: {v}" for k, v in rule["declarations"].items())
    return f"`{rule['selector']}` -> `{decls}`"


def write_component_inventory_markdown(
    structures: dict[str, dict[str, Any]],
    motions: dict[str, dict[str, Any]],
    dest: Path,
) -> None:
    lines = ["# Demo Component Structure & Motion Inventory", ""]
    for tag, struct in structures.items():
        motion = motions.get(tag, {})
        mode = motion.get("mode", "static_only")
        triggers = motion.get("triggers", [])
        lines.extend(
            [
                f"## Sub-document: `{tag}`",
                f"- Motion mode: **{mode}** (`has_motion={motion.get('has_motion', False)}`, triggers: **{len(triggers)}**)",
                f"- Components captured: **{struct['components_count']}** (outer rules: {struct['outer_rules_count']}, inner rules: {struct['inner_rules_count']}, live probed: `{struct.get('live_probed', False)}`)",
                "",
                "### Component DOM Tree (`parent -> child`)",
            ]
        )
        if not struct["components"]:
            lines.append("- _(no container components matched)_")
        else:
            children_map: dict[int | None, list[dict[str, Any]]] = {}
            for comp in struct["components"]:
                children_map.setdefault(comp.get("parent_index"), []).append(comp)

            def render_branch(parent_idx: int | None, indent: int) -> None:
                for comp in children_map.get(parent_idx, []):
                    pad = "  " * indent
                    dims = []
                    if comp.get("width_hint"):
                        dims.append(f"w={comp['width_hint']}")
                    if comp.get("height_hint"):
                        dims.append(f"h={comp['height_hint']}")
                    live = comp.get("live_style")
                    if live:
                        dims.append(
                            f"box=({live['x']},{live['y']} {live['w']}x{live['h']})"
                        )
                    meta_bits = [comp["surface_role"]]
                    if comp.get("data_key"):
                        meta_bits.append(f"data-key={comp['data_key']}")
                    if dims:
                        meta_bits.append(" ".join(dims))
                    lines.append(f"{pad}- `{comp['node']}` ({', '.join(meta_bits)})")
                    for r in comp["matched_rules"]["outer"][:6]:
                        lines.append(f"{pad}  - outer: {_format_rule_summary(r)}")
                    for r in comp["matched_rules"]["inner"][:6]:
                        lines.append(f"{pad}  - inner: {_format_rule_summary(r)}")
                    if live:
                        lines.append(
                            f"{pad}  - live: `bg={live['backgroundColor']} radius={live['borderRadius']} pos={live['position']} z={live['zIndex']} overflow={live['overflow']}`"
                        )
                    render_branch(comp["index"], indent + 1)

            render_branch(None, 0)

        dyn_nodes = struct.get("live_dynamic_components") or []
        if dyn_nodes:
            lines.extend(["", "### Live-Rendered Dynamic Containers"])
            for item in dyn_nodes[:25]:
                live = item["live_style"]
                dk = f" data-key={item['data_key']}" if item.get("data_key") else ""
                lines.append(
                    f"- `{item['node']}`{dk} box=({live['x']},{live['y']} {live['w']}x{live['h']}) `bg={live['backgroundColor']} radius={live['borderRadius']} pos={live['position']}`"
                )

        lines.extend(["", "### Triggered Interactive Animations"])
        if not triggers:
            lines.append("- _(static_only: no gated motion triggers detected)_")
        else:
            for trig in triggers:
                lines.append(
                    f"- `{trig['id']}` (`{trig['category']}`, interaction=`{trig['interaction_type']}`, sample_ms=`{trig['recommended_sample_ms']}`) signals={trig['signals']} hints={trig['trigger_hints']}"
                )
        lines.append("")
    dest.write_text("\n".join(lines), encoding="utf-8")


def write_tokens_markdown(
    token_reports: list[dict[str, Any]],
    asset_records: list[dict[str, Any]],
    max_bytes: int,
    dest: Path,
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
        lines.append(
            f"## Sub-document: `{rep['source_tag']}` ({rep['css_bytes']} CSS bytes)"
        )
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
            dim = (
                f"{a['dimensions'][0]}x{a['dimensions'][1]}" if a["dimensions"] else "-"
            )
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
    (out_dir / "readable" / "top_level.stripped.html").write_text(
        top_stripped, encoding="utf-8"
    )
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
    top_raw_css = top_tokens.pop("raw_css")
    (out_dir / "css" / "top_level.css").write_text(top_raw_css, encoding="utf-8")
    token_reports.append(top_tokens)

    subdoc_manifest: list[dict[str, Any]] = []
    analysis_inputs: list[tuple[str, str, str, Path]] = []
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
        sub_raw_css = tok.pop("raw_css")
        (out_dir / "css" / f"{name}.css").write_text(sub_raw_css, encoding="utf-8")
        token_reports.append(tok)
        analysis_inputs.append((name, stripped, sub_raw_css, sub_file))
        subdoc_manifest.append(
            {
                "name": name,
                "html_file": str(sub_file),
                "stripped_file": str(stripped_file),
                "raw_chars": len(sub_html),
                "asset_count": len(assets),
            }
        )

    if not analysis_inputs:
        analysis_inputs.append(("top_level", top_stripped, top_raw_css, html_path))

    structures: dict[str, dict[str, Any]] = {}
    motions: dict[str, dict[str, Any]] = {}
    for tag, stripped_doc, css_doc, _doc_path in analysis_inputs:
        structures[tag] = extract_component_structure(stripped_doc, tag, css_doc)
        motions[tag] = detect_motion_specs(stripped_doc, tag, css_doc)

    if args.probe_live:
        probe_live_subdocs(
            [(tag, doc_path) for tag, _, _, doc_path in analysis_inputs], structures
        )

    has_motion = any(m["has_motion"] for m in motions.values())
    motion_mode = "motion_gated" if has_motion else "static_only"
    components_count = sum(s["components_count"] for s in structures.values())
    motion_triggers_count = sum(len(m["triggers"]) for m in motions.values())

    (out_dir / "component_inventory.json").write_text(
        json.dumps(
            {"source_html": str(html_path), "subdocs": structures},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    (out_dir / "motion_inventory.json").write_text(
        json.dumps(
            {
                "has_motion": has_motion,
                "motion_mode": motion_mode,
                "triggers_count": motion_triggers_count,
                "subdocs": motions,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    write_component_inventory_markdown(
        structures, motions, out_dir / "component_inventory.md"
    )

    write_tokens_markdown(
        token_reports,
        list(seen_hashes.values()),
        args.max_asset_bytes,
        out_dir / "tokens_summary.md",
    )
    manifest = {
        "source_html": str(html_path),
        "subdocs": subdoc_manifest,
        "unique_assets_count": len(seen_hashes),
        "assets": list(seen_hashes.values()),
        "token_reports": token_reports,
        "has_motion": has_motion,
        "motion_mode": motion_mode,
        "components_count": components_count,
        "motion_triggers_count": motion_triggers_count,
    }
    (out_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(
        json.dumps(
            {
                "ok": True,
                "out_dir": str(out_dir),
                "subdocs": [s["name"] for s in subdoc_manifest],
                "unique_assets": len(seen_hashes),
                "oversized_assets": sum(
                    1 for a in seen_hashes.values() if a["exceeds_budget_limit"]
                ),
                "has_motion": has_motion,
                "motion_mode": motion_mode,
                "components_count": components_count,
                "motion_triggers_count": motion_triggers_count,
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
