# HTML 原型抽取、状态栏归一化与 DOM 对账指南

## 1. 先抽后写：从单文件 HTML Demo 提取完整上下文

单文件产品交互原型常包含几十 MB 内容：多个由 JS 字符串转义保存的子 HTML 页面（例如 `SRC_OWNER`、`SRC_VISITOR`）以及上百张内嵌 `data:image/...;base64` 图片。直接用模型读全文件不仅超长截断，还极易丢失渐变色值、阴影和透明贴图。

先运行抽取脚本（若原型含复杂容器层与交互动效，建议加 `--probe-live` 实时采样组件像素盒）：

```bash
python3 skills/pixel-ui-qa/scripts/extract_demo_bundle.py \
  --html "/path/to/demo.html" \
  --out "./scratch/demo_extract" \
  --probe-live
```

输出产物：
- `subdocs/*.html`：可直接用浏览器/Playwright 打开对比的独立子页面；
- `component_inventory.md` & `.json`：按父子层级拆解的组件结构、外卡壳与内舞台表面样式、像素盒尺寸以及交互动画索引；
- `motion_inventory.json`：自动标记 `static_only`（免录屏）或 `motion_gated`（输出待核验交互触发器与采样时间点）；
- `readable/*.stripped.html` 与 `css/*.css`：剥离 base64 后的可读 HTML/CSS 源码；
- `assets/` & `assets_mp_ready/`：按 SHA-256 去重导出的图片素材；若指定 `--max-asset-bytes 25600`，超限位图会额外生成满足预算的压缩候选；
- `tokens_summary.md` & `manifest.json`：CSS 变量、渐变、毛玻璃、`box-shadow` 与 `px -> rpx` 刻度汇总。

---

## 2. 去掉手机外框与 Demo 假刘海的对齐参数

设计原型常自带黑色样机边框与硬编码 `9:41 + 灵动岛`（常见高度 `58px / 874px ≈ 0.066`），而真实代码必须按终端适配（H5 无状态栏留白、App/小程序按实机 `statusBarHeight` 与右侧胶囊安全区动态计算）。

因此对比 Demo 与 H5 时，在对比脚本里裁掉模拟外框与状态栏再对齐：

```bash
python3 skills/pixel-ui-qa/scripts/visual_diff_report.py \
  --ref ref_screen.png \
  --target h5_screen.png \
  --auto-trim-bezel \
  --crop-ref-top-frac 0.066 \
  --out screen_diff_3panel.png \
  --metrics-out screen_metrics.json \
  --title "Screen Visual Audit"
```

- `--auto-trim-bezel`：自动裁除桌面底色与外围深色样机边框（仅当至少三边检测到封闭边框或四周完整外边距时裁剪，不误伤无边框截图）。
- `--crop-ref-top-frac 0.066`（或 `--crop-target-top-frac`）：从参考图顶部裁去硬编码假状态栏，让双方从导航栏 `<` 第一行起齐平计算 Diff，绝不逼业务代码硬塞假刘海高度。
- 若只需屏蔽顶部状态栏区域的分数而不裁剪位移，可使用 `--mask-top-frac`。
- 热力图（Panel 3）自动框出 Top-5 最大差异区域 `[x, y, w, h]` 与 5 区分区 SSIM。

---

## 3. DOM 与计算样式自动对账（需本地安装 Playwright）

```bash
python3 skills/pixel-ui-qa/scripts/audit_dom_parity.py \
  --ref-url "http://127.0.0.1:18501/subdocs/main.html" \
  --ref-scope ".phone" \
  --target-url "http://127.0.0.1:18502/#/pages/target" \
  --out screen_dom_audit.json
```

默认检出 11 类常见结构性退化：
- `broken_assets`（包括传统 `<img>` `naturalWidth === 0`，以及 `<uni-image>` 等包装组件内部 `opacity: 0` 断图或无背景图/无有效 `<img>` 的纯白空框 `empty_wrapped_image`）
- `placeholder_fixture`（单字 SVG 占位头像）
- `unrequested_chrome`（多出来的底栏浮层 / 顶栏控件膨胀；已对 `--ref-scope` 内 `position: absolute` 且具实体表面的悬浮底栏做对称收录与去重）
- `sticky_bar_bloat`（吸顶/固定条高度超出参考稿 `>16px`）
- `topnav_chrome_mismatch`（把极简透明图标套成了白圆/黑胶囊）
- `unrequested_dashed_box`（多余虚线框）
- `flat_background_downgrade`（根背景渐变退化为纯色）
- `missing_glassmorphism`（丢失 `backdrop-filter`）
- `hardcoded_demo_notch_padding`（H5 下顶栏仍被硬编码顶部偏移压低）
- `mp_capsule_clearance_check`（提示右侧超距控件在小程序端的原生胶囊避让检查）
- `dim_canvas_render`（Canvas 亮像素与平均亮度明显低于参考稿）

---

## 4. 契约同构数据源、状态隔离与常见框架坑排查

在视觉评审把布局差异归为代码 Bug 之前，先排除以下 3 类常见假阴性/假阳性：

1. **先查消费契约，再构造同构 Mock（避免改坏正确代码）**：
   - Demo HTML 只是精装修单态参考，真实组件应保证**同等输入下与 Demo 结构/视觉 1:1 一致**；
   - 若某屏出现卡片顺序不对、缺失卡片、条目总数少于 Demo 或时间/倒计时空缺，**先读前端组件和 Model 实际读取的字段键名、时间格式与默认序**，核对是否只是预览 Mock 漏键/拼错键名，禁止为迁就残缺 Mock 反向修改原本正确的默认排序或数据结构；
   - 若确属合法动态数据条数不同或已确认的 PRD 调整，先在 `deviations` 中剥离高度/条目数差异，再核查每个组件单体是否精确还原。
2. **一态一干净上下文（防连续切路由残留）**：
   - 复用同一 Tab 或同页 query 切换 `owner -> stage1 -> stage3 -> edit` 抓图前，必须先跳 `about:blank` 清理或新建独立浏览器 Context，防止前一状态的卡片或编辑器 DOM 节点残留在页面中（`audit_dom_parity.py` 默认分别打开独立 Context 采集 Reference 与 Target）。
3. **构建后排查跨组件样式隔离（`blurredCount === 0` 常见根因）**：
   - Vue / UniApp 编译时可能给看似未标 `scoped` 或引入公共 SCSS 的父组件样式加上 `[data-v-*]` 属性选择器，导致 `.glass`、`backdrop-filter` 或主题覆盖规则无法穿透子组件；发现 `blurredCount === 0` 或渐变丢失时，直接搜索构建产物 CSS 验证最终选择器作用域。

---

## 5. 按需交互动画录屏与关键帧切片（`motion_gated` 时触发）

当 `motion_inventory.json` 显示目标包含物理坠落、多击扩散或手势拖拽动画时，按剧本对 Reference 与 Target 执行同步交互录屏：

```bash
# 例 1：点击卡片空余头部（避开内部拦截点击的子标签）验证全屏重力坠落
python3 skills/pixel-ui-qa/scripts/record_motion_keyframes.py \
  --ref-url "/path/to/demo.html" --ref-frame "#fOwner" --ref-scope ".phone" \
  --ref-viewport-width 1440 --ref-viewport-height 1100 \
  --target-url "http://127.0.0.1:18502/#/pages/target" \
  --action tap --ref-trigger ".slot[data-key='radar'] article.front" --ref-trigger-pos "0.18,0.08" \
  --target-trigger ".target-radar-card" --sample-ms "0,180,450,900,1500" \
  --auto-trim-bezel --crop-ref-top-frac 0.066 \
  --out "./radar_filmstrip.png" --metrics-out "./radar_motion.json" --video-dir "./videos" --anim-out "./radar.webp"

# 例 2：先前置点击进入全屏再 3 连击，核验多次点击渐进外扩波纹
python3 skills/pixel-ui-qa/scripts/record_motion_keyframes.py \
  --ref-url "/path/to/demo.html" --ref-frame "#fOwner" --ref-scope ".phone" \
  --ref-viewport-width 1440 --ref-viewport-height 1100 \
  --target-url "http://127.0.0.1:18502/#/pages/target" \
  --ref-setup ".slot[data-key='sign'] article.front" --target-setup ".target-sign-card" \
  --action multi_tap --tap-count 3 --tap-interval-ms 260 \
  --ref-trigger "#hitZone" --target-trigger ".target-hit-zone" \
  --sample-ms "0,240,520,800,1400" \
  --auto-trim-bezel --crop-ref-top-frac 0.066 \
  --out "./sign_multitap_filmstrip.png" --metrics-out "./sign_motion.json"
```

实用技巧：
- 若子 HTML 依赖 `window.parent` 注入的全局常量，直接对顶层 Demo URL 传 `--ref-frame "#frameId"` 并配合 `--ref-viewport-width 1440`；
- 脚本默认采用非阻塞 CDP `Page.captureScreenshot` 突发采样，不会因网页字体等待卡死或漏掉中间物理动画帧；
- 若卡片内部存在抢事件的子控件（如话题胶囊堆 `.pp`），用 `--ref-trigger-pos "0.18,0.08"` 或 `@x,y` 后缀精确点击卡片外沿空白/标题区。
