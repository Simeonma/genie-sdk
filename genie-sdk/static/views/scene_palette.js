export const SCENE_PALETTE = {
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
    EDGE: 0x1E2A36,
    /* 不透明度也决定"深不深"：0.72 时 1px 线按 alpha 与白底混合，算出来是
     * 中灰（0.72×#1E2A36 + 0.28×白 ≈ #5C5C5C）。棱线要读作墨线，给到 0.92。 */
    EDGE_OPACITY: 0.92,
    /* 纯线框模式里棱线是唯一可见的东西 → 全不透明 */
    EDGE_OPACITY_WIRE: 1.0,
  },

  BC: {
    pml: 0xD9483B,        /* PML 红（2026-12-02 站长拍：与琥珀的源
                           * 分开；此前 0xC99A3F 琥珀）：PML 外扩壳 / 内边界框共用，
                           * 3D 里经 _lin 转线性，显示值 = 这个 hex */
    pec: 0x7FA6D2,        /* PEC 浅蓝：边界未显式设置时的引擎默认，画布语义
                           * 自治（与 --accent 同蓝族、更浅，非 CSS 直映） */
    pmc: 0x8B9FB6,        /* PMC 灰蓝（画布自治；原绿 0x4ade80 已去） */
    periodic: 0xC26E5E,   /* periodic 低色度红（画布自治，≠ CSS --danger） */
    bloch: 0x9E93C8,      /* bloch 低色度紫 */
    fallback: 0x1F62B0,   /* 未知名 BC 兜底 = --accent #1F62B0
                           *（logo 渐变二阶, index.html logo svg）的画布等价 */
  },

  DOMAIN: {
    EDGE: 0x14181D,       /* 域棱线 = 近黑（工作台的墨色，非纯 #000） */
    DOT: 0x14181D,        /* 角点（已随 BC 面退役，保留常量以免 2D 侧引用断） */
  },

  BG: {
    /* 2D 降级画布底色：不透明深海军蓝近黑（旧示波器风格线框自绘底，
     * 线框/网格亮色按此底调过——勿与 3D 透明浅底并值，勿并入 CSS token） */
    CANVAS_2D: 0x0A0E14,
  },

  /* ── 叠加网格线（agent mesh_preview），画布自治 ── */
  GRID: {
    MESH_PREVIEW: 0x7DD3FC, /* 3D agent mesh_preview 叠加网格线（亮天蓝 alpha 0.8） */
  },

  /* ── 源 / 监视器 / 轴向标记（色板是唯一主人；scene3d 经 _lin 转线性后显示
   *    值 = 这里的 hex；scene2d 直接取）── */
  MARKERS: {
    SOURCE: 0xE0921E,    /* 源：琥珀（圆点/注入面框/贴片/箭头）；与 PML 红分开 */
    MONITOR: 0x1F4E9E,   /* monitor：深蓝（点/面/体标记 + 标签） */
    AXIS: 0x3A424B,      /* HUD 坐标轴 + 轴标签：与域棱线同一墨色系（仪器角标），
                          * 比域棱浅一档以免抢主体 */
  },

  /* ── 结构高亮（选中描边 + 自发光）── */
  HIGHLIGHT: {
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
