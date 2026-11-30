"""Square-lattice photonic-crystal holes as ONE polygon_z: n x n circular
holes in a host slab (compact form - the whole lattice is a single wire
item)."""


def pc_holes(genie, n, period, radius, thickness, hole_eps, z0):
    import math
    seg = max(8, int(radius * 40 / 1e-6) + 8)   # 8..~48 points per hole
    verts = []
    for i in range(int(n)):
        for j in range(int(n)):
            cx, cy = i * period, j * period
            if verts:
                verts.append((float("nan"), float("nan")))
            for k in range(seg):
                verts.append(
                    (cx + radius * math.cos(2 * math.pi * k / seg),
                     cy + radius * math.sin(2 * math.pi * k / seg)))
    genie.add_material(name="pc_holes_void", type="const")
    genie.set("material.pc_holes_void", eps=hole_eps)
    genie.add_geometry("pc_holes", "polygon_z")
    genie.set("geometry.pc_holes",
              material="pc_holes_void",
              vertices=verts,
              z_range=(z0, z0 + thickness))
