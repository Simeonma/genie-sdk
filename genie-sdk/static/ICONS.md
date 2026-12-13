# ICONS — 图标规约 v4（唯一一份）

> 2026-12-03 更新：Study 族四枚（analysis / sweep / parameters / pso）落地，
> 全站 39 个素材文件 / 40 个键 + 7 枚 SVG 回退。归口 `views/previews.js`。
> 另有 `icons.js` 的 16px 线稿：2026-12-10 清掉零引用键后只剩 5 个键
> （`chev_down` / `run` / `stop` / `refresh` + 兜底 `geometry`）。
> 素材目录 `static/assets/icons/<key>.png`（透明底，最长边 160px）。
> 裁决 DECISIONS Q45（图标体系）/ Q66（Study 族无彩色）；缺口与待办 `docs/LEDGER.md`。

## 0. 验收（先看这条）

- **好看是第一验收项**，不是"能认出"。难看就是不合格，尺寸/规范都要让步。
- **按真实尺寸查**：树里 20px、工具栏 30px、卡头 22px。
  20px 是主战场——那棵树的图标槽只有 20px。
- 一律**透明底**、无文字、无投影到背景、无卡片外的容器。
- **放一起看**：和现有 39 枚并排，像不像同一套软件。
- 一个可量的旁证：内容像素的**暗像素占比**（亮度 <140 的份额）。低于 20% 在 16px
  里基本就是一团浅灰——第一轮 Study 图标只有 3.7%，被打回；落地那版是 36–63%。
  浅色纸面族（`file_*`）是例外，别拿这条卡它们。

## 1. 两套语言（不要混着用）

| 语言 | 用在哪 | 特征 |
|---|---|---|
| **3D 玻璃渲染** | 全部对象 + Study 四枚：材料 / 监视器 / 源 / 几何 / 分析 / 扫参 / 参数 / 优化 | 半透明玻璃、真实厚度与倒角、左上主光、顶面镜面高光条、轮廓细亮边、无落地阴影 |
| **16px 线稿** | 树的折叠箭头（`chev_down`）、脚本头与终端的三颗动作钮（`#run-py` run、`#term-stop` stop、`#term-reset` refresh）、以及还没素材的 7 个键 | 单色 currentColor、1.5 描边、无填充（渲染尺寸随所在槽位，树里 20px） |

**2026-12-03 起"按钮图标用线稿"这条已退役**：Analysis / Sweep / Parameters / PSO
以前借 `results` / `params` / `sweep` 线稿，现在都有 3D 素材。
`tree.js` 里那条"这些 key 走 iconEl"的旁路已删除——**树和工具栏同一个入口**。

**Run 主行动钮（2026-12-03 站长实机两轮定稿）**——工具栏 FDTD / MODE 的 Run 与
旁边的 Build 同款：钮不铺实心蓝底，图标 = 素材 `previewEl("play")`，结果态换
`switch_back`（`toolbar.js` 的 `runBtnRefresh`）。线稿三角 `iconEl("run")` 只在
脚本头 `#run-py` 一处，结果态同样换成 `switch_back`。

**结果态 Edit（2026-12-05，Q127）**：跑完仿真进入结果态后，Run 位置
（工具栏 `#submit` / 脚本头 `#run-py`）统一显示 `switch_back`（朝左三角），
按回编辑后恢复 `play` / 白三角 Run；结果态不留第二个 Run 入口。

## 2. 配色

- **对象族有自己的色相**：材料青绿（165–182°）、监视器深蓝（204–213°）、
  源琥珀（27–32°）、几何紫（240–255°）。族内必须一致。
- **文件 / 控制 / 视图**：界面 accent 蓝 `#1F62B0`，浅色纸面。
- **Study 族（Q66）不占色相**：石墨灰玻璃 `#A7B1BD`、深边 `#333C48`，
  唯一高饱和是发光点 `#3B82D6`。四族有色、一族无彩——这是区分手段，不是省事。
- 辅助色只允许一处强调；不要第二种装饰色。

## 3. 尺寸（全部在 `style.css` 一处）

`previewEl()` 出 `img.pv-img` 或内联 `svg`：

| 场景 | 选择器 | 尺寸 |
|---|---|---|
| 树 `.tree-ic.tree-pv` | `.tree-ic.tree-pv .pv-img` | **20** |
| 几何按钮 `#tb-geo-btns .tb-btn` | 兜底 `.pv-img` | 30 |
| 文件 / 材料 / 源 / 监视器 / 视图 / 场景工具条 | `.tb-btn .pv-img` 等 | 30（窄窗 ≤1199 自动 22）|
| 卡片头 `.obj-preview` | `.obj-preview .pv-img` | 22 |
| 3D 浮条 `.tool-btn` | `.tool-btn .pv-img` | 20 |
| 小按钮 `.mini.icon-btn` | 同上 | 15 |
| 空态 `.empty-ic` | 同上 | 34 / 44 |
| 兜底 `.pv-img` | `:root --icon-tb` | 30 |

新增容器**必须**补一条同尺寸规则，否则 `<img>` 会按原生 160px 撑开。

## 4. 素材从哪来

- 39 个 PNG：现有对象族 + 文件/控制/视图 + 2026-12-03 的 Study 四枚。
- 7 枚 SVG 回退（还没有成品素材）：`layout` / `params` / `domain` / `view_proj` /
  `view_wire` / `view_ruler` / `view_shot`。
- 缺图处置：`ellipse_z` 复用 `cylinder` 的素材（同一个概念，不画两枚）；
  `domain` 暂不做专属图。
- Study 四枚的出图流程与 prompt 存档在 `30-product/icon-review/`（工作区，不进仓）。

## 5. 接线纪律

- **一条路**：`previewEl(key)` 是唯一入口；有 PNG 出 `<img>`，没有才回退 SVG，
  彻底未知的 key 退到 `box`。不要在各模块里自己拼图片或 SVG。
- **死 key 不许复活**：`agent` / `file_script` / `mat_library` / `view_labels` 已删；
  `mon_mode` 有图无 API（还没有 mode 型监视器入口）；`edit_mode` 有图无引用。
- 新增 key 要在 `previews.js` 的 `ICON_SRC` 登记，并把素材放进 `assets/icons/`。
- 改素材只换文件，**不要在代码里对 PNG 做二次改色**——配色必须落在素材本身。

## 6. 不许

- 不许用"看起来像图标"的临时图形占位（宁可回退 SVG）。
- 不许为某个尺寸单独做一套图（一套素材 + CSS 尺寸解决）。
- 不许在图标里写字、加边框卡片、加发光雾。
- 不许在生成图里留白底当素材（切图必须去白底，但保留轮廓那圈亮边）。
