import math
import random
import Rhino
import Rhino.Geometry as rg


def _blend_time(time_val, v_morning, v_noon, v_night):
    """Piecewise linear blend: 0.0 = morning, 0.5 = noon, 1.0 = night."""
    t = max(0.0, min(1.0, float(time_val)))
    if t <= 0.5:
        u = t / 0.5
        return v_morning + (v_noon - v_morning) * u
    u = (t - 0.5) / 0.5
    return v_noon + (v_night - v_noon) * u


def _mm_to_model_units():
    """Return scale factor to convert millimeters into active Rhino model units."""
    try:
        doc = Rhino.RhinoDoc.ActiveDoc
        if doc is not None:
            scale = Rhino.RhinoMath.UnitScale(
                Rhino.UnitSystem.Millimeters, doc.ModelUnitSystem
            )
            if math.isfinite(scale) and scale > 0.0:
                return scale
    except Exception:
        pass
    return 1.0


def _normalize_representation(rep):
    """Map int or string representation input to 'mesh', 'voxel', or 'particle'."""
    if isinstance(rep, str):
        key = rep.strip().lower()
        if key in ("0", "mesh", "cones", "heightfield"):
            return "mesh"
        if key in ("1", "voxel", "voxels"):
            return "voxel"
        if key in ("2", "particle", "particles", "sand", "quartz"):
            return "particle"
    else:
        idx = int(round(float(rep)))
        if idx == 0:
            return "mesh"
        if idx == 1:
            return "voxel"
        if idx == 2:
            return "particle"
    raise ValueError(
        "representation must be 0/'mesh', 1/'voxel', or 2/'particle'."
    )


def _extract_boundary(container, tolerance):
    """
    Extract the interior planar boundary curve, floor Z, and wall height
    from a wall Brep (hollow frame like the glass box), solid Brep, planar
    surface, or closed Curve.
    """
    items = []
    if isinstance(container, (rg.Brep, rg.Surface, rg.Extrusion, rg.Curve)):
        items = [container]
    elif hasattr(container, "__iter__") and not isinstance(container, (str, bytes)):
        items = [item for item in container if item is not None]
    else:
        raise ValueError("container must be a Brep, Surface, Extrusion, or closed Curve.")

    if not items:
        raise ValueError("container input is empty.")

    if len(items) == 1 and isinstance(items[0], rg.Curve):
        crv = items[0]
        if not crv.IsClosed:
            raise ValueError("Container curve must be closed.")
        bbox = crv.GetBoundingBox(True)
        base_z = bbox.Min.Z
        plane = rg.Plane(rg.Point3d(0.0, 0.0, base_z), rg.Vector3d.ZAxis)
        proj = rg.Curve.ProjectToPlane(crv, plane)
        if proj is None or not proj.IsClosed:
            raise ValueError("Could not project container curve onto horizontal plane.")
        return proj, base_z, 0.0

    breps = []
    for item in items:
        if isinstance(item, rg.Brep):
            breps.append(item)
        elif isinstance(item, (rg.Surface, rg.Extrusion)):
            b = item.ToBrep()
            if b is not None:
                breps.append(b)
    if not breps:
        raise ValueError("No valid Brep geometry found in container input.")

    bbox = rg.BoundingBox.Empty
    for b in breps:
        bbox.Union(b.GetBoundingBox(True))

    base_z = bbox.Min.Z
    wall_height = max(0.0, bbox.Max.Z - bbox.Min.Z)
    base_plane = rg.Plane(rg.Point3d(0.0, 0.0, base_z), rg.Vector3d.ZAxis)
    join_tol = max(tolerance * 10.0, 1e-4)

    closed_loops = []

    if wall_height <= tolerance * 20.0:
        raw_edges = []
        for b in breps:
            edges = b.DuplicateNakedEdgeCurves(True, False)
            if edges:
                raw_edges.extend(edges)
        joined = rg.Curve.JoinCurves(raw_edges, join_tol) if raw_edges else []
        for c in joined:
            if c is not None and c.IsClosed:
                proj = rg.Curve.ProjectToPlane(c, base_plane)
                if proj is not None and proj.IsClosed:
                    closed_loops.append(proj)
    else:
        for frac in (0.5, 0.72, 0.28):
            z_slice = base_z + wall_height * frac
            slice_plane = rg.Plane(rg.Point3d(0.0, 0.0, z_slice), rg.Vector3d.ZAxis)
            section_crvs = []
            for b in breps:
                rc, crvs, _ = rg.Intersect.Intersection.BrepPlane(b, slice_plane, tolerance)
                if rc and crvs:
                    section_crvs.extend(crvs)
            if not section_crvs:
                continue
            joined = rg.Curve.JoinCurves(section_crvs, join_tol)
            loops = []
            for c in joined:
                if c is not None and c.IsClosed:
                    proj = rg.Curve.ProjectToPlane(c, base_plane)
                    if proj is not None and proj.IsClosed:
                        loops.append(proj)
            if loops:
                closed_loops = loops
                break

    if not closed_loops:
        raise ValueError(
            "Could not extract a closed horizontal boundary from the container Brep."
        )

    scored = []
    for loop in closed_loops:
        amp = rg.AreaMassProperties.Compute(loop)
        area = amp.Area if amp is not None else 0.0
        centroid = amp.Centroid if amp is not None else loop.GetBoundingBox(True).Center
        if area > tolerance * tolerance:
            scored.append((area, loop, centroid))
    scored.sort(key=lambda x: x[0], reverse=True)

    if not scored:
        raise ValueError("Extracted container loops have zero area.")

    # Pick inner loop when wall Brep is a hollow frame (outer + inner wall)
    outer_area, outer_loop, _ = scored[0]
    for _, cand_loop, cand_centroid in scored[1:]:
        sample_pt = cand_loop.PointAtNormalizedLength(0.25)
        in_sample = (
            outer_loop.Contains(sample_pt, base_plane, tolerance)
            == rg.PointContainment.Inside
        )
        in_center = (
            outer_loop.Contains(cand_centroid, base_plane, tolerance)
            == rg.PointContainment.Inside
        )
        if in_sample or in_center:
            return cand_loop, base_z, wall_height

    return outer_loop, base_z, wall_height


def _sample_tap_points(boundary_curve, base_plane, count, seed, span, tolerance):
    """Deterministically place excitation/tapping points strictly inside the sand zone."""
    rng = random.Random(int(seed))
    bbox = boundary_curve.GetBoundingBox(True)
    amp = rg.AreaMassProperties.Compute(boundary_curve)
    centroid = amp.Centroid if amp is not None else bbox.Center
    centroid = rg.Point3d(centroid.X, centroid.Y, base_plane.OriginZ)

    if count <= 1:
        if boundary_curve.Contains(centroid, base_plane, tolerance) == rg.PointContainment.Inside:
            return [centroid]

    margin = 0.08 * span
    min_sep = 0.16 * span
    pts = []

    for attempt in range(800):
        if len(pts) >= count:
            break
        x = rng.uniform(bbox.Min.X, bbox.Max.X)
        y = rng.uniform(bbox.Min.Y, bbox.Max.Y)
        pt = rg.Point3d(x, y, base_plane.OriginZ)
        if boundary_curve.Contains(pt, base_plane, tolerance) != rg.PointContainment.Inside:
            continue

        rc, t = boundary_curve.ClosestPoint(pt)
        if rc and pt.DistanceTo(boundary_curve.PointAt(t)) < margin and attempt < 500:
            continue

        if attempt < 600 and any(pt.DistanceTo(p) < min_sep for p in pts):
            continue
        pts.append(pt)

    while len(pts) < count:
        pts.append(centroid)
    return pts


def _compute_heightfield(
    boundary_curve,
    base_z,
    wall_height,
    time_val,
    frequency,
    amplitude,
    tap_count,
    tap_size,
    wave_angle_deg,
    max_slope_deg,
    seed,
    resolution,
    base_height_input,
    tolerance,
):
    """
    Build 2D heightfield inside boundary_curve:
      1. Blend morning/noon/night multipliers onto overall user parameters
      2. Superpose radial waves from tapping points (controlled by tap_size) + plate modes
      3. Accumulate sand along low-vibration nodal lines
      4. Enforce constant-slope sand relaxation (angle of repose < 35 deg)
    """
    base_plane = rg.Plane(rg.Point3d(0.0, 0.0, base_z), rg.Vector3d.ZAxis)
    bbox = boundary_curve.GetBoundingBox(True)
    dx_box = max(bbox.Max.X - bbox.Min.X, tolerance * 100.0)
    dy_box = max(bbox.Max.Y - bbox.Min.Y, tolerance * 100.0)
    span = math.hypot(dx_box, dy_box)

    # Morning (0) = medium/diagonal, Noon (0.5) = lowest/calm/aligned, Night (1) = highest/steep/crossed
    if time_val is not None:
        freq_mult = _blend_time(time_val, 1.00, 0.55, 1.75)
        amp_mult = _blend_time(time_val, 1.00, 0.50, 1.50)
        tap_mult = _blend_time(time_val, 0.80, 0.35, 1.50)
        cross_weight = _blend_time(time_val, 0.25, 0.00, 0.90)
        angle_shift = _blend_time(time_val, 0.0, -10.0, 15.0)
    else:
        freq_mult = 1.0
        amp_mult = 1.0
        tap_mult = 1.0
        cross_weight = 0.35
        angle_shift = 0.0

    eff_freq = max(0.5, float(frequency) * freq_mult)
    eff_amp_ratio = max(0.02, min(0.95, float(amplitude) * amp_mult))
    eff_tap_count = max(1, int(round(float(tap_count) * tap_mult)))
    eff_tap_radius = max(0.05, float(tap_size)) * span
    eff_wave_angle = math.radians(float(wave_angle_deg) + angle_shift)

    # Base sand height (auto-scaled to wall height if not explicitly given)
    if base_height_input is not None and float(base_height_input) > 0.0:
        base_height = float(base_height_input)
        max_height = wall_height * 0.95 if wall_height > base_height else base_height * 2.5
    elif wall_height > tolerance * 20.0:
        base_height = wall_height * 0.38
        max_height = wall_height * 0.92
    else:
        base_height = span * 0.045
        max_height = span * 0.14

    amp_height = min(base_height * eff_amp_ratio, max(0.01 * span, (max_height - base_height) * 0.92))

    # Sand Tectonics §2.3: vibration reduces the effective angle of repose below 35 deg
    effective_slope = max(10.0, min(34.9, float(max_slope_deg) - 3.5 * eff_amp_ratio))
    max_tan = math.tan(math.radians(effective_slope))

    # Build padded regular 2D grid covering boundary bounding box
    cell_size = max(dx_box, dy_box) / float(resolution)
    pad = cell_size * 2.0
    x0 = bbox.Min.X - pad
    y0 = bbox.Min.Y - pad
    nx = int(math.ceil((dx_box + 2.0 * pad) / cell_size)) + 1
    ny = int(math.ceil((dy_box + 2.0 * pad) / cell_size)) + 1

    tap_points = _sample_tap_points(
        boundary_curve, base_plane, eff_tap_count, seed, span, tolerance
    )
    rng = random.Random(int(seed) + 991)
    tap_phases = [rng.uniform(0.0, 2.0 * math.pi) for _ in tap_points]

    inside = [[False] * ny for _ in range(nx)]
    raw_nodal = [[0.0] * ny for _ in range(nx)]

    k_wave = math.pi * eff_freq / max(span, tolerance)
    ca, sa = math.cos(eff_wave_angle), math.sin(eff_wave_angle)
    cx_ang = eff_wave_angle + math.radians(75.0)
    cc, sc = math.cos(cx_ang), math.sin(cx_ang)

    inside_vals = []
    for i in range(nx):
        px = x0 + i * cell_size
        for j in range(ny):
            py = y0 + j * cell_size
            pt = rg.Point3d(px, py, base_z)
            c_state = boundary_curve.Contains(pt, base_plane, tolerance)
            is_in = c_state in (rg.PointContainment.Inside, rg.PointContainment.Coincident)
            inside[i][j] = is_in

            # Superpose radial waves from tapping points with tap_size falloff
            w_tap = 0.0
            for tp, phase in zip(tap_points, tap_phases):
                dist = math.hypot(px - tp.X, py - tp.Y)
                falloff = math.exp(-dist / (1.8 * eff_tap_radius))
                w_tap += math.cos(k_wave * dist + phase) * falloff
            w_tap /= float(len(tap_points))

            # Directional + crossed standing waves
            v_coord = -px * sa + py * ca
            c_coord = -px * sc + py * cc
            w_dir = math.cos(k_wave * v_coord)
            w_cross = math.cos(k_wave * c_coord)
            w_plate = (1.0 - 0.5 * cross_weight) * w_dir + 0.5 * cross_weight * w_cross

            wave = 0.60 * w_tap + 0.40 * w_plate

            # Nodal accumulation: calm zones (|wave| ~ 0) collect sand into ridges
            nodal = 1.0 - abs(wave)
            raw_nodal[i][j] = nodal
            if is_in:
                inside_vals.append(nodal)

    if not inside_vals:
        raise ValueError("Grid resolution too coarse: no sample points fell inside container.")

    v_min = min(inside_vals)
    v_max = max(inside_vals)
    v_mean = sum(inside_vals) / float(len(inside_vals))
    v_half = max((v_max - v_min) * 0.5, 1e-6)

    # Volume-conserving sand height initialization
    z_grid = [[base_height] * ny for _ in range(nx)]
    floor_min = base_height * 0.15
    for i in range(nx):
        for j in range(ny):
            norm = (raw_nodal[i][j] - v_mean) / v_half
            z_val = base_height + amp_height * norm
            z_grid[i][j] = max(floor_min, min(max_height, z_val))

    # Iterative mass-conserving Angle-of-Repose relaxation (constant-slope cone rule)
    neighbors = (
        (-1, 0, cell_size),
        (1, 0, cell_size),
        (0, -1, cell_size),
        (0, 1, cell_size),
        (-1, -1, cell_size * math.sqrt(2.0)),
        (-1, 1, cell_size * math.sqrt(2.0)),
        (1, -1, cell_size * math.sqrt(2.0)),
        (1, 1, cell_size * math.sqrt(2.0)),
    )

    for _ in range(32):
        delta_z = [[0.0] * ny for _ in range(nx)]
        max_excess = 0.0
        for i in range(1, nx - 1):
            for j in range(1, ny - 1):
                if not inside[i][j]:
                    continue
                zc = z_grid[i][j]
                for di, dj, dist in neighbors:
                    ni, nj = i + di, j + dj
                    if not inside[ni][nj]:
                        continue
                    diff = zc - z_grid[ni][nj]
                    limit = dist * max_tan
                    if diff > limit:
                        excess = diff - limit
                        if excess > max_excess:
                            max_excess = excess
                        transfer = excess * 0.12
                        delta_z[i][j] -= transfer
                        delta_z[ni][nj] += transfer
        for i in range(1, nx - 1):
            for j in range(1, ny - 1):
                if inside[i][j]:
                    z_grid[i][j] = max(
                        floor_min, min(max_height, z_grid[i][j] + delta_z[i][j])
                    )
        if max_excess < tolerance * 0.5:
            break

    # Extrapolate valid edge heights outward so glass-wall interpolation is seamless
    filled = [[inside[i][j] for j in range(ny)] for i in range(nx)]
    for _ in range(3):
        next_filled = [row[:] for row in filled]
        next_z = [row[:] for row in z_grid]
        for i in range(nx):
            for j in range(ny):
                if filled[i][j]:
                    continue
                acc = 0.0
                cnt = 0
                for di, dj, _ in neighbors:
                    ni, nj = i + di, j + dj
                    if 0 <= ni < nx and 0 <= nj < ny and filled[ni][nj]:
                        acc += z_grid[ni][nj]
                        cnt += 1
                if cnt > 0:
                    next_z[i][j] = acc / float(cnt)
                    next_filled[i][j] = True
        filled = next_filled
        z_grid = next_z

    meta = {
        "x0": x0,
        "y0": y0,
        "nx": nx,
        "ny": ny,
        "cell_size": cell_size,
        "base_z": base_z,
        "base_height": base_height,
        "wall_height": wall_height,
        "span": span,
        "eff_freq": eff_freq,
        "amp_height": amp_height,
        "eff_tap_count": eff_tap_count,
        "eff_tap_radius": eff_tap_radius,
        "eff_wave_angle_deg": math.degrees(eff_wave_angle),
        "effective_slope": effective_slope,
    }
    return z_grid, inside, tap_points, meta


def _sample_z(z_grid, meta, x, y):
    """Bilinearly interpolate sand height above base_z at any (x, y)."""
    fx = (x - meta["x0"]) / meta["cell_size"]
    fy = (y - meta["y0"]) / meta["cell_size"]
    nx = meta["nx"]
    ny = meta["ny"]

    i0 = max(0, min(nx - 2, int(math.floor(fx))))
    j0 = max(0, min(ny - 2, int(math.floor(fy))))
    tx = max(0.0, min(1.0, fx - i0))
    ty = max(0.0, min(1.0, fy - j0))

    z00 = z_grid[i0][j0]
    z10 = z_grid[i0 + 1][j0]
    z01 = z_grid[i0][j0 + 1]
    z11 = z_grid[i0 + 1][j0 + 1]

    z0 = z00 + (z10 - z00) * tx
    z1 = z01 + (z11 - z01) * tx
    return z0 + (z1 - z0) * ty


def _build_top_surface_mesh(boundary_curve, z_grid, inside, meta, resolution, tolerance):
    """Create a boundary-conforming top ripple surface mesh."""
    top_mesh = None
    planar_breps = rg.Brep.CreatePlanarBreps(boundary_curve, tolerance)
    if planar_breps:
        mp = rg.MeshingParameters()
        mp.SimplePlanes = False
        mp.MaximumEdgeLength = meta["cell_size"]
        mp.MinimumEdgeLength = meta["cell_size"] * 0.35
        mp.GridAspectRatio = 1.0
        mp.RefineGrid = True
        mp.GridMinCount = resolution
        mp.GridMaxCount = resolution * 4
        pieces = rg.Mesh.CreateFromBrep(planar_breps[0], mp)
        if pieces:
            combined = rg.Mesh()
            for p in pieces:
                combined.Append(p)
            combined.Vertices.CombineIdentical(True, True)
            if combined.Vertices.Count >= 16:
                top_mesh = combined

    if top_mesh is None:
        top_mesh = rg.Mesh()
        nx, ny = meta["nx"], meta["ny"]
        v_map = {}
        for i in range(nx):
            for j in range(ny):
                if inside[i][j]:
                    px = meta["x0"] + i * meta["cell_size"]
                    py = meta["y0"] + j * meta["cell_size"]
                    v_map[(i, j)] = top_mesh.Vertices.Add(px, py, meta["base_z"])
        for i in range(nx - 1):
            for j in range(ny - 1):
                keys = ((i, j), (i + 1, j), (i + 1, j + 1), (i, j + 1))
                if all(k in v_map for k in keys):
                    top_mesh.Faces.AddFace(
                        v_map[keys[0]], v_map[keys[1]], v_map[keys[2]], v_map[keys[3]]
                    )

    top_mesh.FaceNormals.ComputeFaceNormals()
    if top_mesh.FaceNormals.Count > 0:
        avg_nz = sum(n.Z for n in top_mesh.FaceNormals) / float(top_mesh.FaceNormals.Count)
        if avg_nz < 0.0:
            top_mesh.Flip(True, True, True)

    base_z = meta["base_z"]
    for idx in range(top_mesh.Vertices.Count):
        v = top_mesh.Vertices[idx]
        z_local = _sample_z(z_grid, meta, float(v.X), float(v.Y))
        top_mesh.Vertices.SetVertex(idx, float(v.X), float(v.Y), base_z + z_local)

    top_mesh.Normals.ComputeNormals()
    top_mesh.Compact()
    return top_mesh


def _build_solid_sand_mesh(top_mesh, base_z):
    """Close the top sand surface with a flat bottom cap and vertical wall skirt."""
    solid = rg.Mesh()
    n_top = top_mesh.Vertices.Count

    for i in range(n_top):
        v = top_mesh.Vertices[i]
        solid.Vertices.Add(float(v.X), float(v.Y), float(v.Z))
    for i in range(n_top):
        v = top_mesh.Vertices[i]
        solid.Vertices.Add(float(v.X), float(v.Y), base_z)

    edge_counts = {}
    directed_edges = []
    for f in top_mesh.Faces:
        if f.IsQuad:
            verts = (f.A, f.B, f.C, f.D)
            solid.Faces.AddFace(f.A, f.B, f.C, f.D)
            solid.Faces.AddFace(f.D + n_top, f.C + n_top, f.B + n_top, f.A + n_top)
        else:
            verts = (f.A, f.B, f.C)
            solid.Faces.AddFace(f.A, f.B, f.C)
            solid.Faces.AddFace(f.C + n_top, f.B + n_top, f.A + n_top)

        m = len(verts)
        for k in range(m):
            u = verts[k]
            w = verts[(k + 1) % m]
            key = (u, w) if u < w else (w, u)
            edge_counts[key] = edge_counts.get(key, 0) + 1
            directed_edges.append((u, w, key))

    for u, w, key in directed_edges:
        if edge_counts[key] == 1:
            solid.Faces.AddFace(w, u, u + n_top, w + n_top)

    solid.Normals.ComputeNormals()
    solid.Compact()
    return solid


def _build_voxel_mesh(z_grid, inside, meta):
    """Build a face-culled 3D cubic voxel mesh matching the sand heightfield."""
    v = meta["cell_size"]
    half = 0.5 * v
    base_z = meta["base_z"]
    nx, ny = meta["nx"], meta["ny"]

    col_h = {}
    total_voxels = 0
    for i in range(nx):
        for j in range(ny):
            if inside[i][j]:
                nz = max(1, int(round(z_grid[i][j] / v)))
                col_h[(i, j)] = nz
                total_voxels += nz

    mesh = rg.Mesh()

    def add_quad(p0, p1, p2, p3):
        a = mesh.Vertices.Add(p0[0], p0[1], p0[2])
        b = mesh.Vertices.Add(p1[0], p1[1], p1[2])
        c = mesh.Vertices.Add(p2[0], p2[1], p2[2])
        d = mesh.Vertices.Add(p3[0], p3[1], p3[2])
        mesh.Faces.AddFace(a, b, c, d)

    for (i, j), nz in col_h.items():
        cx = meta["x0"] + i * v
        cy = meta["y0"] + j * v
        x0, x1 = cx - half, cx + half
        y0, y1 = cy - half, cy + half
        z_bot = base_z
        z_top = base_z + nz * v

        add_quad((x0, y0, z_top), (x1, y0, z_top), (x1, y1, z_top), (x0, y1, z_top))
        add_quad((x0, y0, z_bot), (x0, y1, z_bot), (x1, y1, z_bot), (x1, y0, z_bot))

        h_e = col_h.get((i + 1, j), 0)
        if nz > h_e:
            for k in range(h_e, nz):
                z0, z1 = base_z + k * v, base_z + (k + 1) * v
                add_quad((x1, y0, z0), (x1, y1, z0), (x1, y1, z1), (x1, y0, z1))

        h_w = col_h.get((i - 1, j), 0)
        if nz > h_w:
            for k in range(h_w, nz):
                z0, z1 = base_z + k * v, base_z + (k + 1) * v
                add_quad((x0, y1, z0), (x0, y0, z0), (x0, y0, z1), (x0, y1, z1))

        h_n = col_h.get((i, j + 1), 0)
        if nz > h_n:
            for k in range(h_n, nz):
                z0, z1 = base_z + k * v, base_z + (k + 1) * v
                add_quad((x1, y1, z0), (x0, y1, z0), (x0, y1, z1), (x1, y1, z1))

        h_s = col_h.get((i, j - 1), 0)
        if nz > h_s:
            for k in range(h_s, nz):
                z0, z1 = base_z + k * v, base_z + (k + 1) * v
                add_quad((x0, y0, z0), (x1, y0, z0), (x1, y0, z1), (x0, y0, z1))

    mesh.Normals.ComputeNormals()
    mesh.Compact()
    return mesh, total_voxels, v


def _unit_sphere_template(u_segs=6, v_segs=4):
    """Lightweight unit sphere (vertices, faces) with outward normals."""
    verts = [(0.0, 0.0, 1.0), (0.0, 0.0, -1.0)]
    rings = []
    for r in range(1, v_segs):
        phi = math.pi * float(r) / float(v_segs)
        z = math.cos(phi)
        rho = math.sin(phi)
        ring = []
        for c in range(u_segs):
            theta = 2.0 * math.pi * float(c) / float(u_segs)
            ring.append(len(verts))
            verts.append((rho * math.cos(theta), rho * math.sin(theta), z))
        rings.append(ring)

    faces = []
    first = rings[0]
    for c in range(u_segs):
        faces.append((0, first[c], first[(c + 1) % u_segs]))
    for r in range(len(rings) - 1):
        r0, r1 = rings[r], rings[r + 1]
        for c in range(u_segs):
            cn = (c + 1) % u_segs
            faces.append((r0[c], r1[c], r1[cn], r0[cn]))
    last = rings[-1]
    for c in range(u_segs):
        faces.append((1, last[(c + 1) % u_segs], last[c]))
    return verts, faces


def _build_particle_mesh(
    boundary_curve, z_grid, meta, grain_size_mm, seed, tolerance, max_particles=4200
):
    """
    Build a granular particle representation of equal-sized quartz sand spheres
    packed in a 3D hexagonal close-packed (HCP) surface shell inside the container.
    """
    base_z = meta["base_z"]
    base_plane = rg.Plane(rg.Point3d(0.0, 0.0, base_z), rg.Vector3d.ZAxis)
    amp = rg.AreaMassProperties.Compute(boundary_curve)
    area = amp.Area if amp is not None else (meta["span"] ** 2) * 0.25

    unit_scale = _mm_to_model_units()
    d_quartz = float(grain_size_mm) * unit_scale

    est_2layers = 2.0 * area / max(d_quartz * d_quartz * 0.866, 1e-12)
    if est_2layers > max_particles:
        scale_factor = math.sqrt(est_2layers / float(max_particles))
        d_used = d_quartz * scale_factor
    else:
        scale_factor = 1.0
        d_used = d_quartz

    radius = 0.5 * d_used
    dx = d_used
    dy = d_used * math.sqrt(3.0) * 0.5
    dz = d_used * math.sqrt(2.0 / 3.0)

    bbox = boundary_curve.GetBoundingBox(True)
    nx = int(math.ceil((bbox.Max.X - bbox.Min.X) / dx)) + 1
    ny = int(math.ceil((bbox.Max.Y - bbox.Min.Y) / dy)) + 1

    max_z = max(max(row) for row in z_grid)
    nz_max = max(1, int(math.ceil(max_z / dz)) + 1)

    rng = random.Random(int(seed) + 313)
    jitter = radius * 0.08
    centers = []

    for k in range(nz_max):
        pz_layer = base_z + radius + k * dz
        layer_ox = (0.5 * dx) if (k % 2 == 1) else 0.0
        layer_oy = (d_used / (2.0 * math.sqrt(3.0))) if (k % 2 == 1) else 0.0

        for j in range(ny):
            row_ox = (0.5 * dx) if (j % 2 == 1) else 0.0
            py = bbox.Min.Y + j * dy + layer_oy
            for i in range(nx):
                px = bbox.Min.X + i * dx + row_ox + layer_ox
                pt2d = rg.Point3d(px, py, base_z)
                if boundary_curve.Contains(pt2d, base_plane, tolerance) != rg.PointContainment.Inside:
                    continue

                rc, t = boundary_curve.ClosestPoint(pt2d)
                dist_wall = pt2d.DistanceTo(boundary_curve.PointAt(t)) if rc else radius
                if dist_wall < radius * 0.85:
                    continue

                z_surf = base_z + _sample_z(z_grid, meta, px, py)
                is_near_wall = dist_wall < d_used * 1.4
                if pz_layer > z_surf - radius * 0.25:
                    if k == 0 and z_surf > base_z:
                        pz = max(base_z + radius, z_surf - radius)
                    else:
                        continue
                elif (not is_near_wall) and (pz_layer < z_surf - 2.1 * dz):
                    continue
                else:
                    pz = pz_layer

                centers.append(
                    (
                        px + rng.uniform(-jitter, jitter),
                        py + rng.uniform(-jitter, jitter),
                        pz,
                    )
                )

    s_verts, s_faces = _unit_sphere_template(u_segs=6, v_segs=4)
    mesh = rg.Mesh()
    for cx, cy, cz in centers:
        offset = mesh.Vertices.Count
        for vx, vy, vz in s_verts:
            mesh.Vertices.Add(cx + vx * radius, cy + vy * radius, cz + vz * radius)
        for f in s_faces:
            if len(f) == 4:
                mesh.Faces.AddFace(
                    offset + f[0], offset + f[1], offset + f[2], offset + f[3]
                )
            else:
                mesh.Faces.AddFace(offset + f[0], offset + f[1], offset + f[2])

    mesh.Normals.ComputeNormals()
    mesh.Compact()
    return mesh, len(centers), d_used, scale_factor


def _extract_contours(top_mesh, base_z, tolerance):
    """Extract horizontal contour curves highlighting the sand ripple ridges."""
    bbox = top_mesh.GetBoundingBox(True)
    z_min = bbox.Min.Z
    z_max = bbox.Max.Z
    z_span = z_max - z_min
    if z_span <= tolerance * 5.0:
        return []
    interval = z_span / 12.0
    start = rg.Point3d(0.0, 0.0, max(base_z, z_min) + 0.01 * z_span)
    end = rg.Point3d(0.0, 0.0, z_max)
    crvs = rg.Mesh.CreateContourCurves(top_mesh, start, end, interval)
    return list(crvs) if crvs else []


def simulate_water_ripples(
    container,
    time=0.5,
    frequency=5.0,
    amplitude=0.45,
    tap_count=4,
    tap_size=0.35,
    wave_angle=45.0,
    max_slope=33.0,
    seed=42,
    representation=0,
    resolution=40,
    grain_size_mm=0.35,
    base_height=None,
    tolerance=0.001,
):
    """
    Simulate vibration-induced water ripples in dry sand inside a container boundary.

    container      : Rhino.Geometry.Brep (hollow wall frame / planar base) or closed Curve
    time           : float in [0.0, 1.0] or None -- 0.0 morning, 0.5 noon, 1.0 night
                     (modulates overall frequency, amplitude, tap_count & wave crossing;
                      set None to use raw slider values without time modulation)
    frequency      : float -- overall vibration frequency (wave cycles across the zone)
    amplitude      : float in [0.05, 1.0] -- overall vibration strength / ripple depth
    tap_count      : int -- base number of excitation / tapping points
    tap_size       : float in [0.05, 1.0] -- influence radius of each tapping point
    wave_angle     : float -- primary wave direction in degrees
    max_slope      : float -- angle of repose in degrees (dry sand < 35 deg)
    seed           : int -- random seed for tapping point placement
    representation : int or str -- 0/'mesh' (constant-slope heightfield),
                     1/'voxel' (3D cubic grid), 2/'particle' (equal-sized quartz grains)
    resolution     : int -- grid resolution for mesh & voxel representations (10..120)
    grain_size_mm  : float -- quartz sand grain diameter in mm (default 0.35 mm)
    base_height    : float or None -- initial flat sand thickness (auto if None)
    tolerance      : float -- geometric intersection and meshing tolerance

    Returns a tuple (geometry, contours, tap_points, boundary, status):
        geometry   : Rhino.Geometry.Mesh -- 3D sand representation
        contours   : list of Rhino.Geometry.Curve -- ripple ridge contour curves
        tap_points : list of Rhino.Geometry.Point3d -- active excitation points
        boundary   : Rhino.Geometry.Curve -- extracted inner container boundary
        status     : str -- summary of active parameters and geometry output
    """
    if container is None:
        return (
            None,
            [],
            [],
            None,
            "Waiting for container input (connect your glass wall Brep or closed Curve).",
        )

    # Safe defaults if any GH input is left unconnected (None)
    t_val = None if time is None else max(0.0, min(1.0, float(time)))
    freq_val = 5.0 if frequency is None else max(0.5, float(frequency))
    amp_val = 0.45 if amplitude is None else max(0.02, min(1.0, float(amplitude)))
    taps_val = 4 if tap_count is None else max(1, int(round(float(tap_count))))
    tsize_val = 0.35 if tap_size is None else max(0.05, min(2.0, float(tap_size)))
    angle_val = 45.0 if wave_angle is None else float(wave_angle)
    slope_val = 33.0 if max_slope is None else float(max_slope)
    seed_val = 42 if seed is None else int(round(float(seed)))
    rep_mode = _normalize_representation(0 if representation is None else representation)
    res = max(10, min(120, int(round(float(40 if resolution is None else resolution)))))
    grain_mm = 0.35 if grain_size_mm is None else max(0.05, float(grain_size_mm))
    tol = 0.001 if tolerance is None else float(tolerance)

    boundary, base_z, wall_height = _extract_boundary(container, tol)
    z_grid, inside, tap_points, meta = _compute_heightfield(
        boundary_curve=boundary,
        base_z=base_z,
        wall_height=wall_height,
        time_val=t_val,
        frequency=freq_val,
        amplitude=amp_val,
        tap_count=taps_val,
        tap_size=tsize_val,
        wave_angle_deg=angle_val,
        max_slope_deg=slope_val,
        seed=seed_val,
        resolution=res,
        base_height_input=base_height,
        tolerance=tol,
    )

    top_mesh = _build_top_surface_mesh(boundary, z_grid, inside, meta, res, tol)
    contours = _extract_contours(top_mesh, base_z, tol)

    if rep_mode == "mesh":
        geometry = _build_solid_sand_mesh(top_mesh, base_z)
        rep_info = "Mesh (constant-slope heightfield): {} verts, {} faces".format(
            geometry.Vertices.Count, geometry.Faces.Count
        )
    elif rep_mode == "voxel":
        geometry, n_vox, v_size = _build_voxel_mesh(z_grid, inside, meta)
        rep_info = "Voxel: {} cubes (size {:.3f})".format(n_vox, v_size)
    else:
        geometry, n_grains, d_used, scale_f = _build_particle_mesh(
            boundary_curve=boundary,
            z_grid=z_grid,
            meta=meta,
            grain_size_mm=grain_mm,
            seed=seed_val,
            tolerance=tol,
        )
        if scale_f <= 1.01:
            rep_info = "Particle (quartz 1:1): {} equal grains (d = {:.2f} mm)".format(
                n_grains, grain_mm
            )
        else:
            rep_info = (
                "Particle (quartz {:.2f} mm, viewport scale {:.1f}x): "
                "{} equal grains (d = {:.3f} units)"
            ).format(grain_mm, scale_f, n_grains, d_used)

    if t_val is None:
        phase_str = "Manual"
    elif t_val < 0.25:
        phase_str = "Morning ({:.2f})".format(t_val)
    elif t_val < 0.75:
        phase_str = "Noon ({:.2f})".format(t_val)
    else:
        phase_str = "Night ({:.2f})".format(t_val)

    status = (
        "{} | freq={:.1f}, amp={:.2f}, taps={} (r={:.2f}), angle={:.0f} deg, AR={:.1f} deg | {}"
    ).format(
        phase_str,
        meta["eff_freq"],
        meta["amp_height"],
        meta["eff_tap_count"],
        meta["eff_tap_radius"],
        meta["eff_wave_angle_deg"],
        meta["effective_slope"],
        rep_info,
    )

    return geometry, contours, tap_points, boundary, status