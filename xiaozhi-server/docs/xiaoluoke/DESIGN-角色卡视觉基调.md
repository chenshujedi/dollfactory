# doll-admin 角色卡 · 视觉基调

> 角色：小洛克精灵（doll_xiaoluoke）｜ 设计师：颜好看 ｜ 日期：2026-08-22
> 配套文件：`design-tokens.json` · `design-tokens.css` · `role-card.html`（可交互预览）
> P0 红线：无 emoji 图标（Lucide 锁定）· 无紫粉渐变 · 无空洞文案 · 无裸色值 · 非模板化 Hero

---

## 1. 设计定位

- **寄存器**：doll-admin 整体为「产品型（Product Register）」—— 后台工具，色彩克制、单一强调色、功能优先。
- **角色卡例外**：角色卡是**品牌露出点**，允许引入适量品牌色与精灵感（头像占位、星星/魔法图标、暖橙点缀），但**每屏强调色（--accent / --accent-warm）可见使用 ≤ 2 处**，避免 AI 模板味。
- **对标**：Notion / Linear 的后台克制感 + 洛克王国式明亮冒险气质，而非消费级花哨。

---

## 2. 主色 / 辅助色（禁止紫粉渐变）

| 角色 | Token | 值 | 用途 |
|------|-------|----|------|
| 品牌主色 | `--accent` | `#0C9FAB` 蓝绿 | 图标、边框、开关 ON、焦点环、头像底 |
| 主色·悬停 | `--accent-hover` | `#0A8B96` | hover 态 |
| 主色·按下 | `--accent-active` | `#087680` | active 态 |
| 按钮填充 | `--accent-strong` | `#0B7E8A` | 主按钮底（白字对比度 ≥4.5:1） |
| 辅助暖橙 | `--accent-warm` | `#FF8A3D` | 点缀 / 图标 / 下划线（≤2 处/屏） |
| 页面背景 | `--bg` | `#F4F8F9` 冷浅 | 非奶油米色（避免 AI 模板味） |
| 卡片底 | `--surface` | `#FFFFFF` | 角色卡容器 |
| 三级面 | `--surface-warm` | `#ECF6F7` | 标签 chip 底 |
| 主文本 | `--fg` | `#102A30` 深青墨 | 非纯黑 |
| 次文本 | `--fg-2` / `--muted` / `--meta` | `#34484E` / `#5A7178` / `#5E767C` | 层级递减，均 ≥4.5:1 |
| 边框 | `--border` / `--border-soft` | `#D9E7E9` / `#EAF2F3` | 默认 / 细分隔 |

**语义色**：`--success #1F9D6B` · `--warn #C98A1E` · `--danger #D6453F`（仅状态点 / 图标，不做大色块）。

**明暗双主题**：浅色为默认（家庭/儿童暖感）；`[data-theme="dark"]` 提供 admin 暗色（见 design-tokens.css）。

---

## 3. 字体（中文优先）

```
--font-display: "Noto Sans SC", "Source Han Sans SC", "PingFang SC", -apple-system, ... , sans-serif;
--font-body:    同上;
--font-mono:    "JetBrains Mono", "Fira Code", ui-monospace, monospace;  /* 角色ID / 音色参数 */
```

- 标题与正文同族中文黑体，保证中文字形一致。
- **字距规则**：ALL CAPS 标签（`ZìDòng` 等）`letter-spacing: 0.06em`；正文 `0`；≥32px 标题 `-0.01em`。
- **字号 8 级**：`--text-xs`(12) → `--text-4xl`(40)。
- 不绑定纯装饰衬线，避免「编辑排版风」AI 套路。

---

## 4. 图标方案（Lucide 锁定，尺寸 16 / 20 / 24px）

> ADR-005 已锁定 Lucide（MIT）。**禁止 emoji 作功能图标**。全项目统一一套，不混用。
> 尺寸约定：行内状态 `16px` · 按钮内 `20px` · 独立图标 `24px`。

| 用途 | Lucide 名称 | 语义 | 常用尺寸 | 出现位置 |
|------|-------------|------|----------|----------|
| 头像占位 | `sparkles` | 精灵 / 魔法属性 | 24 | 角色卡头像 |
| 角色管理 | `user-round` | 角色导航项 | 20 | 侧栏 |
| 音色 | `audio-lines` | TTS 音色 | 20 | 角色卡·音色行、侧栏 |
| 知识库 | `book-open` | 本地知识库开关 | 20 | 角色卡·知识库行、侧栏 |
| 对话记录 | `message-circle` | 聊天 / 接梗 | 20 | 侧栏、人设标签 |
| 冒险等级 | `compass` | 探索 / 等级 | 20 | 角色卡·元信息行 |
| 编辑 | `pencil`（`square-pen`） | 编辑人设 | 20 | 角色卡·操作按钮 |
| 高级设置 | `settings` | 设置 | 20 | 角色卡·操作按钮、侧栏 |
| 健康正向 | `shield-check` | 合规 / 边界 | 16 | 人设标签 chip |
| 元气正太 | `zap` | 活力 / 音色特质 | 16 | 人设标签 chip |
| 明星感 / 收藏 | `star` | 虚拟偶像属性 | 16/20 | 人设标签 / 侧栏标记 |
| 人设标签 | `tag` | 标签 | 16 | 人设标签 chip |
| 保存 | `save` | 保存 | 20 | 表单提交 |
| 成功 | `check` | 保存成功 / 在线 | 16/20 | 状态、toast |

---

## 5. 角色卡布局建议

### 5.1 信息架构（自上而下）

```
┌──────────────────────────────────────────────┐
│  [头像 88px]   小洛克精灵  @xiaoluoke   [在线●] │  ← 头部：头像 + 姓名 + handle + 状态徽标
│                虚拟偶像精灵 · 家庭陪伴型         │
├──────────────────────────────────────────────┤
│  人设标签： [compass 冒险家] [zap 元气正太] [message-circle 接梗王] [shield-check 健康正向] │ ← chip 行（Lucide 图标 + 文字）
├──────────────────────────────────────────────┤
│  [audio-lines] 音色   zh_male_yuanqizhengtai · 元气正太 │ ← 键值行（dt 图标 + label / dd 值）
│  [book-open] 知识库    洛克王国档案            [────●] ON  │ ← 开关行（Lucide 无开关图标，用 CSS switch）
│  [compass] 冒险等级    Lv.7 · 见习大冒险家              │
├──────────────────────────────────────────────┤
│  [pencil] 编辑人设                    [settings] 高级设置   │ ← 操作按钮（主 + 幽灵）
└──────────────────────────────────────────────┘
```

### 5.2 组件规格

- **头像占位**：`88×88` 圆，`background: var(--accent)`（纯色，无渐变），内嵌 `sparkles` 白色 24px 图标；真实形象就绪后替换为 `<img>`。
- **姓名**：`--text-2xl` `--fg`；handle：`--text-sm` `--muted`；定位副标：`--text-sm` `--fg-2`。
- **状态徽标「在线」**：小圆点 `var(--success)` + 文字 `--muted`，非大色块。
- **人设标签 chip**：`--surface-warm` 底、`--fg-2` 字、`--radius-pill`、`padding: 4px 12px`、左 16px 图标；触摸态可加 `--border`。
- **键值行**：`dt` 用 20px 图标 + `--text-sm` `--fg-2`；`dd` 用 `--text-sm` `--fg`，音色参数用 `--font-mono`。
- **开关（知识库）**：CSS 自绘 switch（track 44×24，`--border` 关 / `--accent` 开；thumb 20px 白；`transition: var(--motion-fast) var(--ease-standard)`）；**必须 `:focus-visible` 焦点环 + `aria-checked`**。
- **按钮**：主按钮 `--accent-strong` 底 + `--accent-on` 字 + 左侧 20px 图标；幽灵按钮透明底 + `--border` + `--fg` 字。

### 5.3 状态矩阵（角色卡组件）

| 状态 | 表现 |
|------|------|
| Default | 静态展示，开关按 `rag_enabled` 实际值 |
| Hover | 按钮底色加深（`--accent-hover`）；chip 加 `--border` |
| Focus | `:focus-visible` 3px `--focus-ring`（按钮 / 开关 / 可聚焦项） |
| Active | 按钮 `--accent-active` |
| Disabled | `opacity: 0.5` + `pointer-events: none` |
| Loading | 保存时按钮内 `spinner`（Lucide `loader-circle` 旋转），禁用文字 |
| Error | 保存失败 inline 提示 `--danger` + 「重试」按钮 |
| Empty | 头像未上传显示 `sparkles` 占位；知识库未构建显示「未构建」灰态 + 引导 |
| Success | 保存成功 2s `toast`（Lucide `check`） |

---

## 6. 响应式

- **断点**：`≥1024px` 桌面（侧栏 240px + 主区）；`640–1023px` 平板（侧栏可收起）；`<640px` 手机（底部 TabBar 替代侧栏，角色卡单列）。
- **触摸目标**：所有按钮 / 开关 / 导航项 ≥ `44×44px`。
- **移动端**：角色卡 `padding` 收敛到 `--space-4`；人设标签 `flex-wrap`；操作按钮全宽堆叠。

---

## 7. P0 合规清单

- [x] 无 emoji 功能图标 —— 全量 Lucide，尺寸 16/20/24 统一
- [x] 无紫粉渐变 —— 主色蓝绿 `#0C9FAB` + 暖橙 `#FF8A3D`，纯色无渐变
- [x] 无空洞文案 —— 角色卡填充真实字段（小洛 / 元气正太 / 知识库 ON）
- [x] 无裸色值 —— 组件全部 `var(--token)`（见 design-tokens.css）
- [x] 非模板化 Hero —— 直接呈现可交互角色卡真实内容
- [x] 对比度 —— 正文 / 次文 / 三级文均 ≥4.5:1；白字按钮用 `--accent-strong`
- [x] 动效 —— ≤200ms，支持 `prefers-reduced-motion`
- [x] 无障碍 —— `:focus-visible` 焦点环、开关 `aria-checked`、图标按钮带 `aria-label`
