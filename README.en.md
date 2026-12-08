# Pixel UI Skills

[![Validate plugin package](https://github.com/jikefan/pixel-ui-skills/actions/workflows/validate.yml/badge.svg)](https://github.com/jikefan/pixel-ui-skills/actions/workflows/validate.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

Deterministic **pixel-level UI replication, DOM/computed-style parity auditing, and single-screen blind visual QA** workflows for AI coding agents.

[中文说明](README.md)

## Included Skill (`pixel-ui-qa`)

1. **Structure, Asset, Token & Motion Extraction** ([extract_demo_bundle.py](skills/pixel-ui-qa/scripts/extract_demo_bundle.py)): Unpacks multi-MB single-file interactive HTML prototypes (`SRC_*` sub-documents, base64 assets, CSS tokens), maps per-component DOM hierarchies and outer-vs-inner surface styles (`component_inventory.md`, optional `--probe-live`), and classifies views into `static_only` vs `motion_gated` (`motion_inventory.json`).
2. **Playwright DOM & Computed-Style Audit** ([audit_dom_parity.py](skills/pixel-ui-qa/scripts/audit_dom_parity.py)): Collects Reference and Target DOM geometry and `getComputedStyle` inside separate Playwright browser contexts, inspects wrapped `<uni-image>` / `opacity: 0` `<img>` blank containers, symmetrically tracks scoped `position: absolute` floating bottom chrome, and flags broken images, SVG placeholder avatars, flat-color downgrades, missing `backdrop-filter`, dim Canvas paints, hardcoded notch offsets, and capsule overlap hazards.
3. **Bezel/Notch-Normalized Perceptual Diff & Heatmaps** ([visual_diff_report.py](skills/pixel-ui-qa/scripts/visual_diff_report.py)): Trims device mockups and simulated OS status bars (`--crop-ref-top-frac`), computes Kotsarenko-Ramos YIQ perceptual diff + Gaussian SSIM across 5 layout zones (`TopNav / Hero / UpperCards / LowerCards / BottomDock`), and outputs a 3-panel comparison PNG (`Reference | Target | Diff Heatmap + Top-5 Defect Boxes`).
4. **Gated Interaction Recording & Keyframe Filmstrips** ([record_motion_keyframes.py](skills/pixel-ui-qa/scripts/record_motion_keyframes.py)): Triggered only for `motion_gated` components; uses non-blocking CDP frame capture plus `.webm`/`.webp` recording to compare `tap`, `multi_tap`, and `drag` motion curves, flagging static downgrades (`static_downgrade_of_motion`) and non-progressing multi-tap animations (`multi_tap_no_progression`).
5. **Schema-Exact Fixtures & 7-Dimension Default-FAIL Blind Critique** ([aesthetic-critique-checklist.md](skills/pixel-ui-qa/references/aesthetic-critique-checklist.md)): Requires contract-matching fixture schemas and clean route state isolation so data drift is separated from component UI defects, forbids self-certification by the coding agent, and limits independent reviewers to **one screen or one filmstrip per turn** starting from FAIL until `0 P0, 0 P1`.

## Validation

```bash
pip install -r requirements-dev.txt
python scripts/sync_manifests.py --check
python scripts/validate.py
python -m unittest discover -s tests -v
```
