# Pixel UI Skills

[![Validate plugin package](https://github.com/jikefan/pixel-ui-skills/actions/workflows/validate.yml/badge.svg)](https://github.com/jikefan/pixel-ui-skills/actions/workflows/validate.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

Deterministic **pixel-level UI replication, DOM/computed-style parity auditing, and single-screen blind visual QA** workflows for AI coding agents.

[中文说明](README.md)

## Included Skill (`pixel-ui-qa`)

1. **Extract-First Asset & Token Unpacking** ([extract_demo_bundle.py](skills/pixel-ui-qa/scripts/extract_demo_bundle.py)): Unpacks multi-MB single-file interactive HTML prototypes (`SRC_*` embedded string documents + base64 images + CSS gradients/blurs/shadows/type scales) and optionally compresses raster images to mobile bundle budgets.
2. **Playwright DOM & Computed-Style Audit** ([audit_dom_parity.py](skills/pixel-ui-qa/scripts/audit_dom_parity.py)): Compares live DOM geometry and `getComputedStyle` between Reference and Target to catch unrequested bottom chrome, inflated top-nav pills, broken images, SVG placeholder avatars, flat-color background downgrades, missing `backdrop-filter`, dim Canvas paints, hardcoded prototype notch offsets, and capsule overlap hazards.
3. **Bezel/Notch-Normalized Perceptual Diff & Heatmaps** ([visual_diff_report.py](skills/pixel-ui-qa/scripts/visual_diff_report.py)): Trims device mockups and simulated OS status bars (`--crop-ref-top-frac`), computes Kotsarenko-Ramos YIQ perceptual diff + Gaussian SSIM across 5 layout zones (`TopNav / Hero / UpperCards / LowerCards / BottomDock`), and outputs a 3-panel comparison PNG (`Reference | Target | Diff Heatmap + Top-5 Defect Boxes`).
4. **Single-Screen Default-FAIL Blind Critique** ([aesthetic-critique-checklist.md](skills/pixel-ui-qa/references/aesthetic-critique-checklist.md)): Forbids self-certification by the coding agent and limits independent visual reviewers to **one screen per turn** starting from FAIL until `0 P0, 0 P1`.

## Validation

```bash
pip install -r requirements-dev.txt
python scripts/sync_manifests.py --check
python scripts/validate.py
python -m unittest discover -s tests -v
```
