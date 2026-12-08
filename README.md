# Pixel UI Skills

[![Validate plugin package](https://github.com/jikefan/pixel-ui-skills/actions/workflows/validate.yml/badge.svg)](https://github.com/jikefan/pixel-ui-skills/actions/workflows/validate.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

面向 AI Coding Agent 的**确定性像素级 UI 复刻与独立盲审工作流**。专治「凭印象写样式」「私自添加冗余控件」「用粗糙色块代替贴图」「作者自审走马观花」「把设计稿假刘海写死破坏真机适配」五类高频退化问题。

[English](README.en.md)

## 核心能力 (`pixel-ui-qa`)

| 环节 | 自带工具 / 规范 | 解决什么问题 |
| :--- | :--- | :--- |
| **1. 先抽后写** | [extract_demo_bundle.py](skills/pixel-ui-qa/scripts/extract_demo_bundle.py) | 线性解析多 MB 单文件交互 HTML 原型，解出内嵌 `SRC_*` 子文档、去重贴图素材（含包体超限压缩候选）与 CSS Token / 渐变 / 毛玻璃表，防止模型凭印象重写或降维画色块 |
| **2. DOM 与计算样式对账** | [audit_dom_parity.py](skills/pixel-ui-qa/scripts/audit_dom_parity.py) | 基于 Playwright 对比参考稿与实际页面的真实 DOM 与 `getComputedStyle`，自动揪出私加底栏、胶囊膨胀、断图、SVG 占位头像、渐变/毛玻璃退化、硬编码假刘海与右上角胶囊冲突 |
| **3. 感知像素 Diff 与三联图** | [visual_diff_report.py](skills/pixel-ui-qa/scripts/visual_diff_report.py) | 自动裁除样机外壳与 Demo 假状态栏（`--crop-ref-top-frac`），输出 YIQ 感知像素差%、5 区分区 SSIM（`TopNav / Hero / UpperCards / LowerCards / BottomDock`）与 Top-5 缺陷黄框热力图 |
| **4. 单屏 Default-FAIL 盲审** | [aesthetic-critique-checklist.md](skills/pixel-ui-qa/references/aesthetic-critique-checklist.md) | **禁止写代码的代理给自己打 PASS**；强制独立评审者每次只审 1 屏三联图，从 FAIL 起审直到 6 维清零（`0 P0, 0 P1`） |

## 安装

### Claude Code / Codex / Antigravity Plugin

可直接将仓库添加为本地或 GitHub 插件来源，或将 `skills/pixel-ui-qa/` 复制到工作区 `.agents/skills/`（或 `.claude/skills/`）：

```bash
codex plugin marketplace add jikefan/pixel-ui-skills
codex plugin add pixel-ui@jikefan-pixel-ui-skills
```

### 运行环境要求

脚本依赖 Python 3.10+、Pillow、NumPy 与 SciPy；若使用 `audit_dom_parity.py` 采集浏览器实机样式，另需安装 `playwright`：

```bash
pip install -r requirements-dev.txt
pip install playwright && playwright install chromium
```

## 本地自检

```bash
python scripts/sync_manifests.py --check
python scripts/validate.py
python -m unittest discover -s tests -v
```
