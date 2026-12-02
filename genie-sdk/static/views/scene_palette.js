import { scene } from "../modules/state.js";
/* Genie FDTD service — 场景画布色板单源（P2-6 审计, 2026-09 Round A 减绿定案）
 *
 * 本文件是两套场景渲染的画布色唯一来源：
 *   - scene3d.js  —— WebGL 3D 结构预览（THREE.Mesh* 材质色）
 *   - scene2d.js  —— Canvas 2D 等距投影降级（ctx.fillStyle/strokeStyle）
 * 非 module 经典脚本、纯 const 常量 + 注释（无函数、无执行副作用）。
 * 加载顺序由 index.html 保证：scene_palette.js → scene3d.js → scene2d.js；
 * 顶层 const SCENE_PALETTE 进入脚本级全局词法环境，后两文件直接可见。
 *
 * 与 CSS 设计系统（style.css :root）的关系纪律：
 *  - DOM 层颜色真源 = CSS token；画布层颜色真源 = 本文件。两层不互拷定义，
 *    有映射的色块在注释里注明对应 token；无映射的注明"画布自治"。
 *  - 色值一律 hex 数值（0xRRGGBB）。需要 CSS 字符串 / rgba 变体的消费方
 *    用各自类内极小 helper 派生（scene3d._cssRgba、scene2d._cssHex/_cssRgba），
 *    本文件不重复存字符串形态，杜绝双份漂移。
 *
 * Round A（有限色相 · 一蓝族 · 减绿）：对象按物理语义区分——
 *   几何 = 中性物料浅面（硅/聚合物料感, 无绿无彩虹）
 *   源   = 信号蓝（发蓝光 + 方向箭）   监视器 = 半透明全息青覆层
 *   PML 壳 = 吸波琥珀（物理吸收边界）  域边线/角点 = 中性灰蓝 + 强调蓝
 * 各色逐条在注释标注对应 :root --scene-* token（同值映射）。
 */

export const SCENE_PALETTE = {
  /* ── 材料调色板（2026-12-01 站长拍 A：换干净色）──
   * 用户定案：几何体颜色 = 材料颜色；材料可在脚本/表单里自定义 color
   * （材料库材料自带预设色，G46 2026-10-30），未定义时按材料名稳定散列
   * 取本表一色（同名同色，跨模型稳定）。
   * 选色纪律（A 拍）：高饱和纯色 + 明度拉开（L≈38-78%），十色相绕色轮
   * 等距分布、只留一块中性 slate——旧版「中明度中饱和灰调粉彩」整板发闷
   * （站长判难看）已弃。 */
  MATERIALS: [
    0x2563EB,  /* 钴蓝 */
    0x0891B2,  /* 青 */
    0x0D9488,  /* 水鸭绿 */
    0x16A34A,  /* 翠绿 */
    0xF59E0B,  /* 琥珀 */
    0xF97316,  /* 橙 */
    0xDC2626,  /* 朱红 */
    0xDB2777,  /* 玫红 */
    0x7C3AED,  /* 紫 */
    0x475569,  /* 石板（板内唯一中性） */
  ],

  STRUCTURE: {
    /* 结构棱线（2026-10-21 用户："再深一点"）：从 #7E91A6/0.45 压到近墨蓝，
     * 浅底上才读得出"实体的轮廓"，而不是一层若有若无的灰纱。 */
    EDGE: 0x1E2A36,
    /* 不透明度也决定"深不深"：0.72 时 1px 线按 alpha 与白底混合，算出来是
     * 中灰（0.72×#1E2A36 + 0.28×白 ≈ #5C5C5C）。棱线要读作墨线，给到 0.92。 */
    EDGE_OPACITY: 0.92,
    /* 纯线框模式里棱线是唯一可见的东西 → 全不透明 */
    EDGE_OPACITY_WIRE: 1.0,
  },

  BC: {
    pml: 0xD9483B,        /* PML 红（= --scene-pml，2026-12-02 站长拍：与琥珀的源
                           * 分开；此前 0xC99A3F 琥珀）：PML 外扩壳 / 内边界框共用，
                           * 3D 里经 _lin 转线性，显示值 = 这个 hex */
    pec: 0x7FA6D2,        /* PEC 浅蓝：边界未显式设置时的引擎默认，画布语义
                           * 自治（与 --accent 同蓝族、更浅，非 CSS 直映） */
    pmc: 0x8B9FB6,        /* PMC 灰蓝（画布自治；原绿 0x4ade80 已去） */
    periodic: 0xC26E5E,   /* periodic 低色度红（画布自治，≠ CSS --danger） */
    bloch: 0x9E93C8,      /* bloch 低色度紫 */
    fallback: 0x1F62B0,   /* 未知名 BC 兜底 = --accent / --scene-edge-dot #1F62B0
                           *（logo 渐变二阶, index.html logo svg）的画布等价 */
  },

  DOMAIN: {
    EDGE: 0x14181D,       /* 域棱线 = 近黑（工作台的墨色，非纯 #000） */
    DOT: 0x14181D,        /* 角点（已随 BC 面退役，保留常量以免 2D 侧引用断） */
  },

  /* ── 背景 / 标签（3D 透明底色, 露 #scene-panel CSS 渐变；无雾，Q64 ②）── */
  BG: {
    /* 2D 降级画布底色：不透明深海军蓝近黑（旧示波器风格线框自绘底，
     * 线框/网格亮色按此底调过——勿与 3D 透明浅底并值，勿并入 CSS token） */
    CANVAS_2D: 0x0A0E14,
    /* 3D 标签卡底色（label sprite 圆角卡填充, 用方叠加 alpha 0.82）：
     * Round A 由黑 0x080c16 改 L2 白浮层 #F4F8FC（= --scene-label-bg）——
     * 浅底场景里黑卡是重块, 白卡 + 深墨更贴 L1/L2 三层面身份 */
    /* 标签卡文字墨（= --scene-label-ink #1C2A38）：白卡上深墨, ≥4.5:1；
     * 边框光晕仍取对象色（着色点/源/监视器色）作强调 */
  },

  /* ── 叠加网格线（agent mesh_preview），画布自治 ── */
  GRID: {
    MESH_PREVIEW: 0x7DD3FC, /* 3D agent mesh_preview 叠加网格线（亮天蓝 alpha 0.8） */
  },

  /* ── 源 / 监视器 / 轴向标记（色板是唯一主人；scene3d 经 _lin 转线性后显示
   *    值 = 这里的 hex；scene2d 直接取）── */
  MARKERS: {
    /* 2026-12-02 站长拍（Q65，覆盖 2026-10-21 的"源玫粉 / 监视器青"）：源 = 琥珀，
     * monitor = 深蓝。3D 里源/监视器的材质一律走 _lin（sRGB→线性），否则
     * 渲染器输出编码会把 hex 洗浅（0x1F4E9E 原样传会显示成 #6197CF 的中蓝）。 */
    SOURCE: 0xE0921E,    /* 源：琥珀（圆点/注入面框/贴片/箭头/标签）；比 PML 的
                          * 0xC99A3F 更饱和，不至于和吸收边界壳混成一家 */
    MONITOR: 0x1F4E9E,   /* monitor：深蓝（点/面/体标记 + 标签） */
    AXIS: 0x3A424B,      /* HUD 坐标轴 + 轴标签：与域棱线同一墨色系（仪器角标），
                          * 比域棱浅一档以免抢主体 */
  },

  /* ── 结构高亮（选中描边 + 自发光）── */
  HIGHLIGHT: {
    /* 2026-10-21 改：旧的 --accent #1F62B0 落在蓝色实体上等于没有对比，
     * 描边读不出来。改用**琥珀橙**：与材料调色板（蓝/绿/金/灰）、源(蓝)、
     * 监视器(青) 都不同色相，1px 线在任何底色上都跳得出来；也符合"仪器
     * 光标"的语汇（示波器游标 = 橙）。 */
    SELECT: 0xE8833A,
    SELECT_EMISSIVE: 0.22,
  },

  LIGHTS: {
    AMBIENT: 0xFFFFFF,     /* 环境光（中性白，托底不提亮） */
    KEY: 0xFFFFFF,         /* 主方向光（左上，定明暗与投影方向） */
    FILL: 0xE6EEF7,        /* 补光（冷白，压右后方暗部） */
    RIM: 0xFFFFFF,         /* 轮廓光（背后，勾边缘） */
    HEMI_SKY: 0xFFFFFF,    /* 半球光 天空侧（白） */
    HEMI_GROUND: 0xB9C6D6, /* 半球光 地面侧（冷灰：物体底面自然变暗） */
  },

  /* ── 黑（关闭/透明态共用）：clearColor alpha=0 的透明底色、
   * emissive 归零——不可见语义，非着色色板 */
  BLACK: 0x000000,
};
