---
name: pixel-ui-qa
description: >-
  Deterministic pixel-level UI replication, style/DOM parity audit, and independent
  single-screen blind visual QA workflow for interactive HTML prototypes, design exports,
  and mobile/web frontends (H5, Hybrid WebView, Mini-Programs, Vue/React/uni-app). Use
  whenever the user asks for pixel-perfect alignment, 「像素级对齐」「UI 精修」「对比 Demo
  视觉验收」「还原设计稿」, or after implementing non-trivial UI views.
user-invocable: true
---

# Pixel-Level UI Replication & Blind Visual QA

把**交互式 HTML Demo / 设计稿**高保真还原到前端实现的确定性工程与视觉门禁工作流，专治「凭印象脑补 CSS」「私自加冗余控件」「粗糙色块替代贴图」「作者自审走马观花」「把原型假刘海写死破坏多端适配」「测试数据源契约不同或切页残留误当 UI 缺陷」以及「漏层拆错外壳底色或把交互动画降维成静态弹窗」七类高频翻车问题。

## 核心铁律（不可违背）

1. **先拆结构再抽取（Extract Structure + Assets + Motion First）**：动笔写页面或样式前，必须先运行 [extract_demo_bundle.py](./scripts/extract_demo_bundle.py)（交互原型建议加 `--probe-live`），产出资产、`tokens_summary.md`、逐组件结构与像素清单（`component_inventory.md`）以及交互/动效门禁分流表（`motion_inventory.json`）。写代码前必须逐一认领每个组件的「外层容器壳（背景/圆角/边框/投影）vs 内层舞台（透明/布局）」层级关系，禁止只抽全局散装 Token 造成外卡变透明或漏层，也禁止用简陋 CSS 矩形替代复杂贴图。
2. **零私加元素（Zero Unrequested Chrome）**：参考稿里没有的底栏、胶囊、角标、虚线框、粗阴影圆底，**默认全部视为 P1 缺陷**，严禁“顺手加上”。
3. **契约同构 Fixture 与干净状态（Schema-Exact Parity & State Isolation）**：Demo 只是精装修单态参考样板，真实实现要做到**同等输入下每个单组件结构、比例、材质与 Demo 1:1 一致**。视觉抓图不仅禁止单字 SVG 占位头像或空文案，还必须先对照组件实际消费字段名、枚举态、列表条数与真图资源构造 1:1 同构数据源；切换路由状态抓图前必须清空上下文（`about:blank` / 独立 Context）。严禁把 Mock 缺字段/条目数不同误当界面缺陷去反向魔改本就正确的 Model 逻辑，也禁止把合法 `deviations` 混为 P0/P1；须先剥离数据源差异，再判组件 UI 缺陷。
4. **先算 Diff 再看图**：静态页面每屏必须运行 [visual_diff_report.py](./scripts/visual_diff_report.py)（YIQ 感知 diff + 分区 SSIM + Top-5 热点框）和 [audit_dom_parity.py](./scripts/audit_dom_parity.py)（真实浏览器计算样式与多余元素对账）。
5. **按需激活交互与动画关键帧闭环（Static-Skip, Motion-Gated）**：依 `motion_inventory.json` 自动分流：若页面/组件为 `static_only`，仅执行静态闭环，避免冗余开销；只要检出点击弹层物理重力、多击渐进扩散、拖拽或连续动画（`motion_mode == "motion_gated"`），**严禁擅自降维成静态弹窗或单帧占位**（除非书面需求确认并记入 `deviations`），必须使用 [record_motion_keyframes.py](./scripts/record_motion_keyframes.py) 执行动作录屏与时间轴切片对账。
6. **独立盲审 + 每次只审 1 屏/组（Default-FAIL）**：写代码/修 UI 的执行方**严禁给自己签发视觉通过**；必须派独立评审者**每次仅审 1 屏三联图或 1 组 `<interaction>_filmstrip_compare.png`**，按 [aesthetic-critique-checklist.md](./references/aesthetic-critique-checklist.md) 从 `FAIL` 起审直至 `0 P0, 0 P1`。
7. **多端安全区与宿主胶囊适配（禁止写死 Demo 刘海）**：Demo 里的 `9:41` + 灵动岛高度（常见 `58px`）仅为样机外壳，**严禁**写死成静态 `top: 58px` 或固定占位留白；顶部须由真实 `statusBarHeight`（Web/H5 为 `0`）+ `env(safe-area-inset-top/bottom)` 动态驱动，若接入小程序/超级 App 自定义导航栏，右侧动作须依据胶囊坐标接口（如 `getMenuButtonBoundingClientRect()`）预留安全区；Diff/录屏对比时用 `--crop-ref-top-frac` 裁掉 Demo 状态栏，而不是往业务代码里硬塞假刘海。

---

## 标准执行步骤（5 步闭环）

### Step 1：抽取 Demo 资产、组件结构清单与动效分流（写代码前）

若源材料是单文件交互 HTML Demo（含 JS 转义内嵌 `SRC_*` 字符串与 base64 图片）：

```bash
python3 skills/pixel-ui-qa/scripts/extract_demo_bundle.py \
  --html "/path/to/demo.html" \
  --out "./scratch/demo_extract" \
  --max-asset-bytes 25600 \
  --probe-live
```

检查输出清单：
- **`component_inventory.md` & `.json`**：先逐模块核对组件树与计算样式像素表，确认每一级容器是“白底/磨砂圆角外卡”还是“透明内舞台”、各子元素坐标/内边距/阴影如何组合，避免弄反内外层背景；
- **`motion_inventory.json`**：确认本次目标处于 `static_only` 还是 `motion_gated`，并登记每个交互组件触发器（`modal_physics`、`multi_tap_canvas`、`drag_reorder` 等）；若某平台确实受限需降维，必须先获确认并在 `deviations` 显式建账；
- **`tokens_summary.md` & `assets_mp_ready/`**：静态包体受限场景可直接采用预算压缩版或走 CDN；参照 `px -> rpx` 移植渐变、圆角、字号与毛玻璃；旧版 WebView 避免 `inset:` 简写。

### Step 2：按参考稿清理实现结构（先减后微调）

对照解出的 `css/*.css` 与 `readable/*.stripped.html`：
- 删掉参考稿不存在的多余悬浮底栏、厚重胶囊按钮、冗余角标、多余虚线边框；
- 检查叠加层定位（例如深色卡片内部标题栏应使用绝对定位叠在背景之上，而非挤占流式高度形成色带断层）；
- 将纹理织带、微缩图标、头像/背景光斑替换为真实抽取素材或多层 CSS 径向渐变。

### Step 3：本地构建并跑通 DOM/样式对账 + 3 联 Diff 图生成

1. 构建或启动本地前端预览服务（参考 [demo-extraction-cookbook.md](./references/demo-extraction-cookbook.md)），并确认两项前提：
   - 预览数据已对齐目标组件消费的精确字段名、完整列表条目数与真实资源，不同状态抓图前经过 `about:blank` 或独立浏览器 Context 彻底清状态；
   - 若遇到局部样式未生效（如 `blurredCount === 0` 或包装图片容器 `<uni-image>` 渲染空白），优先排查框架 `scoped` `[data-v-*]` 编译隔离以及封装 `<img>` 实机渲染状态，不要仅凭肉眼猜原因。
2. 对目标页的**每个关键状态**分别运行：
   - **DOM & 计算样式审计**：
     ```bash
     python3 skills/pixel-ui-qa/scripts/audit_dom_parity.py \
       --ref-url "<ref_url>" --ref-scope ".phone" \
       --target-url "<target_url>" --out "<screen>_dom_audit.json"
     ```
   - **像素级 Diff + 分区 SSIM + Top-5 热点图**：
     ```bash
     python3 skills/pixel-ui-qa/scripts/visual_diff_report.py \
       --ref "<ref_raw.png>" --target "<target_raw.png>" \
       --auto-trim-bezel --crop-ref-top-frac 0.066 \
       --out "<screen>_diff_3panel.png" \
       --metrics-out "<screen>_metrics.json" \
       --title "<Screen Name>"
     ```

    - **动态交互关键帧录屏与胶片对比**（仅当 `motion_inventory.json` 为 `motion_gated` 时执行，详见 [demo-extraction-cookbook.md](./references/demo-extraction-cookbook.md)）：
      ```bash
      python3 skills/pixel-ui-qa/scripts/record_motion_keyframes.py \
        --ref-url "<demo_or_ref_url>" --ref-frame "<optional_iframe>" --ref-scope ".phone" \
        --target-url "<target_url>" --action "<tap|multi_tap|drag>" \
        --ref-trigger "<ref_selector>" --target-trigger "<target_selector>" \
        --auto-trim-bezel --crop-ref-top-frac 0.066 \
        --out "<interaction>_filmstrip_compare.png" \
        --metrics-out "<interaction>_motion.json" \
        --video-dir "<motion_videos_dir>" --anim-out "<interaction>.webp"
      ```

### Step 4：独立评审者「单屏 / 单交互组 Default-FAIL 盲审」

- 调度独立上下文评审者，按 [aesthetic-critique-checklist.md](./references/aesthetic-critique-checklist.md) 逐屏或逐交互胶片审查。
- **硬限制**：每次仅检查 **1 屏**（`<screen>_diff_3panel.png` + `metrics` + `dom_audit`）或 **1 组动效切片**（`<interaction>_filmstrip_compare.png` + `motion.json`），禁止一次读多屏走马观花。
- 结合 Panel 3 中的 `#1..#5` 黄色热点框、5 区分区 SSIM 以及帧间运动/多击扩散遥测：先核查所有差异中是否存在「Mock 缺字段/条目数不同或已获批的 `deviations`」，剥离数据源假警报；余下任何 `P0` 或 `P1`（含把物理/多击动画降维成静态弹窗、单组件结构/材质/适配缺陷），立即打回修复代码 → 重新构建 → 重跑 Step 3，直至 `0 P0, 0 P1`。

### Step 5：多端构建与收敛收尾

全部屏幕达到 `0 P0, 0 P1` 后，跑完工程侧静态检查（lint、资源体积检查、单测、生产构建），再输出每屏最终三联对比图、SSIM / Perceptual Diff % 数据及（如有）人工明确豁免的 `deviations`。

---

## 自带脚本与文档

- [scripts/extract_demo_bundle.py](./scripts/extract_demo_bundle.py)：线性拆解多 MB 单文件 HTML Demo，输出子文档、去重图片、包体压缩建议、CSS Token、逐组件层级像素清单（`component_inventory.md`）及动效触发器分流（`motion_inventory.json`）。
- [scripts/audit_dom_parity.py](./scripts/audit_dom_parity.py)：Playwright 实机采集 DOM 与 `getComputedStyle`，检出冗余控件、包装断图、占位头像、渐变/毛玻璃退化、硬编码假刘海与胶囊安全区冲突。
- [scripts/visual_diff_report.py](./scripts/visual_diff_report.py)：去外框、裁状态栏后计算 YIQ 感知像素差、5 区分区 SSIM、Top-5 缺陷热点黄框并拼接三联对比图。
- [scripts/record_motion_keyframes.py](./scripts/record_motion_keyframes.py)：按需针对交互动画录制 `.webm` / 动图 `.webp` 与时间轴关键帧胶片对比图，定量核查物理坠落、拖拽回弹与连续点击外扩波纹（检出 `static_downgrade_of_motion`、`multi_tap_no_progression`）。
- [references/aesthetic-critique-checklist.md](./references/aesthetic-critique-checklist.md)：7 维审美与动效批判清单 & 单屏 Default-FAIL 盲审协议。
- [references/demo-extraction-cookbook.md](./references/demo-extraction-cookbook.md)：参数细节、交互录屏剧本配置与多端适配排查手册。
