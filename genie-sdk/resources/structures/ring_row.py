"""A row of n coaxial rings (one geometry object per ring) - the
multi-object generation style."""


def ring_row(genie, n, period, r_outer, width, height, eps):
    genie.add_material(name="ring_row_si", type="const")
    genie.set("material.ring_row_si", eps=eps)
    for i in range(int(n)):
        nm = f"ring_{i}"
        genie.add_geometry(nm, "ring_z")
        genie.set("geometry." + nm,
                  material="ring_row_si",
                  center=(i * period, 0.0, 0.0),
                  inner_radius=max(0.0, r_outer - width),
                  outer_radius=r_outer,
                  height=height)
