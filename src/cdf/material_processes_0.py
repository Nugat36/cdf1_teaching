"""
Material processes 0 -- sand pouring as Rhino.Geometry functions for Grasshopper.

Python versions of exercises/material-processes-0/sand_pouring_geometric.ghx:

* sand_ridge_along_curve           -- a sand ridge poured along a curve
                                      (constant radius and height)
* sand_ridge_along_curve_variable  -- several ridges along the same curve, one
                                      per (radius, height) pair
* sand_cones_at_points             -- sand cones of a given volume poured at points,
                                      unioned into piles

Use in a GHPython 3 component, for example:

    from cdf.material_processes_0 import sand_ridge_along_curve
    a = sand_ridge_along_curve(curve, radius, height)

where `curve` is a Curve input (Item Access) and `radius` / `height` are sliders.
"""

import math
import random
import Rhino
import Rhino.Geometry as rg

_BLEND_CONTINUITY = [
    rg.BlendContinuity.Position,
    rg.BlendContinuity.Tangency,
    rg.BlendContinuity.Curvature,
]


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _offset_curve(curve, distance, tolerance):
    """Offset a curve in World XY with sharp corners and return a single curve."""
    result = curve.Offset(
        rg.Plane.WorldXY, distance, tolerance, rg.CurveOffsetCornerStyle.Sharp
    )
    if not result:
        raise ValueError("Could not offset curve by {}.".format(distance))
    if len(result) > 1:
        result = rg.Curve.JoinCurves(result, tolerance)
    return result[0]


def _blend(curve_a, curve_b, continuity):
    """Blend from the end of curve_a to the start of curve_b (bulge 1, 1)."""
    index = max(0, min(2, int(continuity)))
    return rg.Curve.CreateBlendCurve(curve_a, curve_b, _BLEND_CONTINUITY[index], 1.0, 1.0)


def _flipped(curve):
    copy = curve.DuplicateCurve()
    copy.Reverse()
    return copy


def _loft(curve_a, curve_b, loft_type=rg.LoftType.Normal):
    breps = rg.Brep.CreateFromLoft(
        [curve_a, curve_b], rg.Point3d.Unset, rg.Point3d.Unset, loft_type, False
    )
    if not breps:
        raise ValueError("Loft failed.")
    return breps[0]


def _cap(curves, tolerance):
    """Join curves into a closed loop and fill it (planar if possible, else a patch)."""
    joined = rg.Curve.JoinCurves(curves, tolerance)
    if not joined:
        raise ValueError("Could not join cap curves.")
    loop = joined[0]
    planar = rg.Brep.CreatePlanarBreps(loop, tolerance)
    if planar:
        return planar[0]
    patch = rg.Brep.CreatePatch([loop], 10, 10, tolerance)
    if patch is None:
        raise ValueError("Could not fill cap curve.")
    return patch


def _ridge_brep(curve, heights, offset_left, offset_right, count, crest_width,
                continuity, tolerance):
    """
    Shared builder for the two curve functions.

    curve        : Rhino.Geometry.Curve -- pouring path (in World XY)
    heights      : list of float -- height per pour point (last value repeats)
    offset_left  : float -- base offset distance on the positive side
    offset_right : float -- base offset distance on the negative side
    """
    if curve is None:
        raise ValueError("curve must be provided.")
    if not heights:
        raise ValueError("At least one height must be given.")

    # Divide the curve into pour points and lift each one to its cone tip.
    params = curve.DivideByCount(int(count), True)
    tips = []
    for i, t in enumerate(params):
        point = curve.PointAt(t)
        h = heights[min(i, len(heights) - 1)]
        tips.append(rg.Point3d(point.X, point.Y, point.Z + h))

    # Crest: a curve through the tips, widened slightly so it can be capped.
    crest = rg.Curve.CreateInterpolatedCurve(tips, 3, rg.CurveKnotStyle.Chord)
    top_a = _offset_curve(crest, crest_width, tolerance)
    top_b = _offset_curve(crest, -crest_width, tolerance)

    # Base: the pouring curve offset to both sides.
    base_a = _offset_curve(curve, offset_left, tolerance)
    base_b = _offset_curve(curve, -offset_right, tolerance)

    # Rounded ends: blend the two sides together at the end and the start.
    base_end = _blend(base_a, _flipped(base_b), continuity)
    base_start = _blend(_flipped(base_a), base_b, continuity)
    top_end = _blend(top_a, _flipped(top_b), continuity)
    top_start = _blend(_flipped(top_a), top_b, continuity)

    parts = [
        _loft(base_a, top_a),                                  # side A
        _loft(base_b, top_b),                                  # side B
        _loft(base_end, top_end, rg.LoftType.Straight),        # end face
        _loft(base_start, top_start, rg.LoftType.Straight),    # start face
        _cap([base_end, base_start, base_a, base_b], tolerance),  # bottom
        _cap([top_end, top_start, top_a, top_b], tolerance),      # crest
    ]
    return list(rg.Brep.JoinBreps(parts, tolerance))


# ---------------------------------------------------------------------------
# 1. ridge along a curve
# ---------------------------------------------------------------------------


def sand_ridge_along_curve(
    curve,
    radius=19.0,
    height=25.0,
    count=10,
    crest_width=0.1,
    continuity=1,
    tolerance=0.001,
):
    """
    Build a sand ridge poured along a curve.

    curve       : Rhino.Geometry.Curve -- pouring path, lying in World XY
    radius      : float -- base half-width (offset to each side of the curve)
    height      : float -- height of the ridge above the curve
    count       : int   -- number of segments the curve is divided into
    crest_width : float -- half-width of the flat crest along the top
    continuity  : int   -- end blend continuity: 0 position, 1 tangency, 2 curvature
    tolerance   : float -- model tolerance for offsets and joins

    Returns a list of Rhino.Geometry.Brep (one closed Brep when the join succeeds).
    """
    return _ridge_brep(
        curve, [height], radius, radius, count, crest_width, continuity, tolerance
    )


# ---------------------------------------------------------------------------
# 2. ridge along a curve with varying widths / heights
# ---------------------------------------------------------------------------


def sand_ridge_along_curve_variable(
    curve,
    radii=None,
    heights=None,
    count=10,
    crest_width=0.1,
    continuity=1,
    tolerance=0.001,
):
    """
    Build several sand ridges along the same curve, one per (radius, height) pair.

    Each radius is used for both the left and the right side of its ridge, so
    radii [27, 18] with heights [22, 15] give a wide, tall ridge (r 27, h 22)
    and a narrower, lower one (r 18, h 15) poured along the same path.

    curve       : Rhino.Geometry.Curve -- pouring path, lying in World XY
    radii       : list of float -- base half-width of each ridge. Default [27, 18].
    heights     : list of float -- height of each ridge. Default [22, 15].
                  If radii and heights have different lengths, the last value of
                  the shorter list is repeated (Grasshopper "longest list").
    count       : int   -- number of segments the curve is divided into
    crest_width : float -- half-width of the crest along the top
    continuity  : int   -- end blend continuity: 0 position, 1 tangency, 2 curvature
    tolerance   : float -- model tolerance for offsets and joins

    Returns a list of Rhino.Geometry.Brep, one ridge per pair.
    """
    if radii is None:
        radii = [27.0, 18.0]
    if heights is None:
        heights = [22.0, 15.0]
    if not isinstance(radii, (list, tuple)):
        radii = [radii]
    if not isinstance(heights, (list, tuple)):
        heights = [heights]
    if not radii or not heights:
        raise ValueError("radii and heights must not be empty.")

    ridges = []
    for i in range(max(len(radii), len(heights))):
        radius = float(radii[min(i, len(radii) - 1)])
        height = float(heights[min(i, len(heights) - 1)])
        ridges.extend(
            _ridge_brep(
                curve, [height], radius, radius, count, crest_width, continuity,
                tolerance,
            )
        )
    return ridges


# ---------------------------------------------------------------------------
# 3. cones at points
# ---------------------------------------------------------------------------


def sand_cones_at_points(points, volumes, slope_angle=34.0, tolerance=0.001):
    """
    Pour a sand cone of a given volume at each point and union overlapping cones.

    points      : list of Rhino.Geometry.Point3d -- cone locations (Z is ignored,
                  every cone base sits on World XY at Z = 0)
    volumes     : list of float -- positive cone volume per point (model units cubed)
    slope_angle : float -- angle of repose of the sand, in degrees above horizontal
    tolerance   : float -- tolerance for the boolean union

    Returns a tuple (cones, breps, status):
        cones  : list of Rhino.Geometry.Brep -- individual capped cones
        breps  : list of Rhino.Geometry.Brep -- unioned result (the cones if the
                 union fails)
        status : str -- description of the union result
    """
    points = list(points or [])
    volumes = list(volumes or [])
    if len(points) != len(volumes):
        raise ValueError("points and volumes must have the same number of items.")

    slope = math.tan(math.radians(slope_angle))
    down = rg.Vector3d(0.0, 0.0, -1.0)

    cones = []
    for index, (point, volume) in enumerate(zip(points, volumes)):
        volume = float(volume)
        if not math.isfinite(volume) or volume <= 0.0:
            raise ValueError(
                "Volume at index {} must be positive and finite.".format(index)
            )

        # V = pi * r^2 * h / 3 with r = h / tan(slope)  ->  solve for h
        height = (3.0 * volume * slope * slope / math.pi) ** (1.0 / 3.0)
        radius = height / slope
        apex = rg.Point3d(point.X, point.Y, height)
        cone = rg.Cone(rg.Plane(apex, down), height, radius)
        if not cone.IsValid:
            raise ValueError("Could not create a valid cone for point {}.".format(index))
        cones.append(cone.ToBrep(True))

    union = rg.Brep.CreateBooleanUnion(cones, tolerance) if cones else None
    breps = [b for b in union if b is not None] if union else []

    if breps:
        status = "Solid union succeeded: {} Brep(s) from {} cone(s).".format(
            len(breps), len(cones)
        )
    elif cones:
        breps = cones
        status = "Warning: solid union failed; returning the {} cone(s).".format(
            len(cones)
        )
    else:
        status = "No cones to union."

    return cones, breps, status




def _normalize_time_phase(time_val):
    """Map a time slider value to morning (1), noon (2), or evening (3)."""
    if time_val is None:
        return None
    value = float(time_val)
    if not math.isfinite(value):
        raise ValueError("time must be a finite value from 1 to 3, or None.")
    return max(1, min(3, int(math.floor(value + 0.5))))


def _time_profile(time_phase):
    """Return assumed vibration settings for a dry-sand day-phase scenario."""
    profiles = {
        1: {"name": "Morning", "frequency_hz": 25.0, "acceleration_g": 0.6},
        2: {"name": "Noon", "frequency_hz": 35.0, "acceleration_g": 1.1},
        3: {"name": "Evening", "frequency_hz": 50.0, "acceleration_g": 2.0},
    }
    return profiles[time_phase]


def _make_noise_lattice(seed, divisions):
    """Create a deterministic smooth-noise lattice in [-1, 1]."""
    rng = random.Random(int(seed) + 5801)
    return [
        [rng.uniform(-1.0, 1.0) for _ in range(divisions + 1)]
        for _ in range(divisions + 1)
    ]


def _sample_noise_lattice(lattice, x, y):
    """Bilinearly sample a smoothstep-interpolated noise lattice."""
    divisions = len(lattice) - 1
    x = max(0.0, min(1.0, x)) * divisions
    y = max(0.0, min(1.0, y)) * divisions
    ix = min(divisions - 1, int(math.floor(x)))
    iy = min(divisions - 1, int(math.floor(y)))
    tx = x - ix
    ty = y - iy
    tx = tx * tx * (3.0 - 2.0 * tx)
    ty = ty * ty * (3.0 - 2.0 * ty)
    a = lattice[ix][iy] + (lattice[ix + 1][iy] - lattice[ix][iy]) * tx
    b = lattice[ix][iy + 1] + (
        lattice[ix + 1][iy + 1] - lattice[ix][iy + 1]
    ) * tx
    return a + (b - a) * ty


def _make_tap_strength_scales(seed, tap_count, minimum, maximum, randomize):
    """Create reproducible, bounded per-tap strength multipliers."""
    if not randomize:
        return [1.0] * tap_count
    rng = random.Random(int(seed) + 8671)
    return [
        rng.uniform(minimum, maximum)
        for _ in range(tap_count)
    ]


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

    margin = 0.04 * span
    min_sep = span * min(0.16, max(0.02, 0.45 / math.sqrt(max(count, 1))))
    pts = []

    for attempt in range(max(800, count * 80)):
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
    wall_fade_wavelengths,
    randomize_tap_strengths,
    vibration_frequency_hz,
    vibration_acceleration_g,
):
    """
    Build a deterministic vibration-inspired target and relax it into a
    mass-conserving static surface. Pattern responses to Gamma and frequency
    are phenomenological scalings, not calibrated granular constitutive laws.
    """
    base_plane = rg.Plane(rg.Point3d(0.0, 0.0, base_z), rg.Vector3d.ZAxis)
    bbox = boundary_curve.GetBoundingBox(True)
    dx_box = max(bbox.Max.X - bbox.Min.X, tolerance * 100.0)
    dy_box = max(bbox.Max.Y - bbox.Min.Y, tolerance * 100.0)
    span = math.hypot(dx_box, dy_box)

    vibration_mobility = max(
        0.0, min(1.5, (vibration_acceleration_g - 0.25) / 1.25)
    )
    frequency_scale = math.sqrt(vibration_frequency_hz / 35.0)
    acceleration_frequency_scale = max(
        0.75, min(1.25, 1.0 + 0.12 * (vibration_acceleration_g - 1.0))
    )
    eff_input_freq = max(
        0.5,
        min(
            20.0,
            float(frequency) * frequency_scale * acceleration_frequency_scale,
        ),
    )
    ripple_count = 2.6 * eff_input_freq + 3.0
    amp_mult = math.sqrt(max(vibration_acceleration_g, 0.02) / 1.1)
    eff_amp_ratio = max(0.02, min(1.0, float(amplitude) * amp_mult))
    cross_weight = 0.04 + 0.20 * vibration_mobility
    warp_strength = 0.35 + 0.70 * math.sqrt(
        max(vibration_acceleration_g, 0.0) / 1.1
    )
    tap_strength = 0.08 + 0.20 * vibration_acceleration_g
    tap_variation = min(0.70, 0.12 + 0.28 * vibration_mobility)
    tap_strength_min = 1.0 - tap_variation
    tap_strength_max = 1.0 + tap_variation
    noise_divisions = max(
        4,
        min(
            12,
            int(
                round(
                    3.0
                    + 2.0 * math.sqrt(vibration_frequency_hz / 25.0)
                    + vibration_mobility
                )
            ),
        ),
    )
    eff_tap_count = max(1, int(round(float(tap_count))))
    eff_tap_radius = max(span * 0.025, float(tap_size) * span)
    eff_wave_angle_deg = float(wave_angle_deg) % 180.0
    eff_wave_angle = math.radians(eff_wave_angle_deg)

    if wall_height > tolerance * 20.0:
        max_height = wall_height * 0.95
        base_limit = max_height - max(wall_height * 0.04, tolerance * 2.0)
        if base_height_input is not None and float(base_height_input) > 0.0:
            base_height = min(float(base_height_input), base_limit)
        else:
            base_height = wall_height * 0.30
    else:
        base_height = (
            float(base_height_input)
            if base_height_input is not None and float(base_height_input) > 0.0
            else span * 0.045
        )
        max_height = base_height + span * 0.14

    available_height = max(max_height - base_height, tolerance * 10.0)
    amp_height = available_height * eff_amp_ratio

    effective_slope = max(15.0, min(35.0, float(max_slope_deg)))
    max_tan = math.tan(math.radians(effective_slope - 0.05))

    resolution = max(10, min(160, int(resolution)))
    cell_size = max(dx_box, dy_box) / float(resolution)
    wavelength = span / max(ripple_count, 1.0)
    wall_fade_distance = max(
        cell_size * 2.0, wavelength * max(0.0, min(2.0, wall_fade_wavelengths))
    )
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
    tap_strength_scales = _make_tap_strength_scales(
        seed,
        len(tap_points),
        tap_strength_min,
        tap_strength_max,
        randomize_tap_strengths,
    )
    min_tap_strength_scale = min(tap_strength_scales) if tap_strength_scales else 1.0
    max_tap_strength_scale = max(tap_strength_scales) if tap_strength_scales else 1.0
    warp_rng = random.Random(int(seed) + 4099)
    warp_phases = [warp_rng.uniform(0.0, 2.0 * math.pi) for _ in range(3)]
    noise_lattice = _make_noise_lattice(int(seed) + int(time_val or 0), noise_divisions)

    inside = [[False] * ny for _ in range(nx)]
    raw_nodal = [[0.0] * ny for _ in range(nx)]
    wall_fade_grid = [[1.0] * ny for _ in range(nx)]

    k_wave = math.pi * ripple_count / max(span, tolerance)
    ca, sa = math.cos(eff_wave_angle), math.sin(eff_wave_angle)
    cx_ang = eff_wave_angle + math.radians(60.0)
    cc, sc = math.cos(cx_ang), math.sin(cx_ang)
    center_x = bbox.Center.X
    center_y = bbox.Center.Y

    for i in range(nx):
        px = x0 + i * cell_size
        for j in range(ny):
            py = y0 + j * cell_size
            pt = rg.Point3d(px, py, base_z)
            c_state = boundary_curve.Contains(pt, base_plane, tolerance)
            is_in = c_state in (rg.PointContainment.Inside, rg.PointContainment.Coincident)
            inside[i][j] = is_in
            if not is_in:
                continue

            if wall_fade_wavelengths > 0.0:
                closest_ok, closest_t = boundary_curve.ClosestPoint(pt)
                if not closest_ok:
                    raise ValueError(
                        "Could not measure distance from the sand grid to its boundary."
                    )
                wall_distance = pt.DistanceTo(boundary_curve.PointAt(closest_t))
                wall_ratio = min(1.0, max(0.0, wall_distance / wall_fade_distance))
                wall_fade_grid[i][j] = wall_ratio * wall_ratio * (
                    3.0 - 2.0 * wall_ratio
                )

            u = (px - center_x) / span
            v = (py - center_y) / span
            noise = (
                0.72
                * _sample_noise_lattice(
                    noise_lattice,
                    (px - bbox.Min.X) / dx_box,
                    (py - bbox.Min.Y) / dy_box,
                )
                + 0.18
                * math.sin(
                    2.0 * math.pi * (1.15 * u + 0.30 * v) + warp_phases[0]
                )
                * math.cos(
                    2.0 * math.pi * (0.85 * v - 0.20 * u) + warp_phases[1]
                )
                + 0.10
                * math.sin(
                    2.0 * math.pi * (0.55 * u - 0.95 * v) + warp_phases[2]
                )
            )
            v_coord = -px * sa + py * ca
            c_coord = -px * sc + py * cc
            phase_warp = warp_strength * noise
            tap_phase_warp = 0.0
            for tp, phase, strength_scale in zip(
                tap_points, tap_phases, tap_strength_scales
            ):
                dist = math.hypot(px - tp.X, py - tp.Y)
                falloff = math.exp(
                    -0.5 * (dist / max(eff_tap_radius, tolerance)) ** 2
                )
                tap_phase_warp += (
                    strength_scale * math.sin(phase) * falloff
                )
            tap_phase_warp /= math.sqrt(float(max(1, len(tap_points))))
            phase_warp += tap_strength * tap_phase_warp

            w_dir = math.sin(k_wave * v_coord + phase_warp)
            w_cross = math.sin(k_wave * c_coord + 0.55 * phase_warp)
            wave = 0.78 * w_dir + cross_weight * 0.42 * w_cross
            wave = max(-1.0, min(1.0, wave))
            nodal = 1.0 - abs(wave) ** 0.75
            raw_nodal[i][j] = nodal

    z_grid = [[base_height] * ny for _ in range(nx)]
    floor_min = max(base_height * 0.15, 0.0)
    inside_cells = [
        (i, j)
        for i in range(nx)
        for j in range(ny)
        if inside[i][j]
    ]
    if not inside_cells:
        raise ValueError(
            "The container boundary is too small for the selected grid resolution."
        )

    nodal_mean = sum(raw_nodal[i][j] for i, j in inside_cells) / float(
        len(inside_cells)
    )
    for i, j in inside_cells:
        z_grid[i][j] = base_height + amp_height * (
            raw_nodal[i][j] - nodal_mean
        ) * wall_fade_grid[i][j]

    target_volume = base_height * len(inside_cells)

    def restore_volume():
        lower = min(floor_min - z_grid[i][j] for i, j in inside_cells)
        upper = max(max_height - z_grid[i][j] for i, j in inside_cells)
        for _ in range(32):
            offset = 0.5 * (lower + upper)
            volume = sum(
                max(floor_min, min(max_height, z_grid[i][j] + offset))
                for i, j in inside_cells
            )
            if volume < target_volume:
                lower = offset
            else:
                upper = offset
        offset = 0.5 * (lower + upper)
        for i, j in inside_cells:
            z_grid[i][j] = max(
                floor_min, min(max_height, z_grid[i][j] + offset)
            )

    restore_volume()

    # Relax a static snapshot in-place; the pairwise transfers conserve sand.
    relaxation_neighbors = (
        (1, 0, cell_size),
        (0, 1, cell_size),
        (1, 1, cell_size * math.sqrt(2.0)),
        (1, -1, cell_size * math.sqrt(2.0)),
    )
    fill_neighbors = (
        (-1, 0),
        (1, 0),
        (0, -1),
        (0, 1),
        (-1, -1),
        (-1, 1),
        (1, -1),
        (1, 1),
    )
    relaxation_iterations = min(64, max(32, 24 + resolution // 4))
    relaxation_steps = 0
    relaxation_converged = False
    relaxation_epsilon = max(tolerance * 0.5, cell_size * max_tan * 1e-3)

    for step in range(1, relaxation_iterations + 1):
        for i, j in inside_cells:
            if i <= 0 or i >= nx - 1 or j <= 0 or j >= ny - 1:
                continue
            for di, dj, distance in relaxation_neighbors:
                ni, nj = i + di, j + dj
                if not inside[ni][nj]:
                    continue
                difference = z_grid[i][j] - z_grid[ni][nj]
                excess = abs(difference) - distance * max_tan
                if excess <= 0.0:
                    continue

                if difference > 0.0:
                    high_i, high_j = i, j
                    low_i, low_j = ni, nj
                else:
                    high_i, high_j = ni, nj
                    low_i, low_j = i, j

                transfer = min(
                    0.5 * excess,
                    z_grid[high_i][high_j] - floor_min,
                    max_height - z_grid[low_i][low_j],
                )
                if transfer > 0.0:
                    z_grid[high_i][high_j] -= transfer
                    z_grid[low_i][low_j] += transfer

        relaxation_steps = step
        max_excess = 0.0
        for i, j in inside_cells:
            if i <= 0 or i >= nx - 1 or j <= 0 or j >= ny - 1:
                continue
            for di, dj, distance in relaxation_neighbors:
                ni, nj = i + di, j + dj
                if inside[ni][nj]:
                    excess = (
                        abs(z_grid[i][j] - z_grid[ni][nj])
                        - distance * max_tan
                    )
                    max_excess = max(max_excess, excess)
        if max_excess <= relaxation_epsilon:
            relaxation_converged = True
            break

    restore_volume()
    max_grid_slope = 0.0
    for i, j in inside_cells:
        if i <= 0 or i >= nx - 1 or j <= 0 or j >= ny - 1:
            continue
        for di, dj, distance in relaxation_neighbors:
            ni, nj = i + di, j + dj
            if inside[ni][nj]:
                slope = math.degrees(
                    math.atan(abs(z_grid[i][j] - z_grid[ni][nj]) / distance)
                )
                max_grid_slope = max(max_grid_slope, slope)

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
                for di, dj in fill_neighbors:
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
        "width": dx_box,
        "depth": dy_box,
        "span": span,
        "eff_freq": eff_input_freq,
        "ripple_count": ripple_count,
        "eff_amplitude": eff_amp_ratio,
        "amp_height": amp_height,
        "eff_tap_count": eff_tap_count,
        "eff_tap_radius": eff_tap_radius,
        "tap_strength_scale_min": min_tap_strength_scale,
        "tap_strength_scale_max": max_tap_strength_scale,
        "vibration_frequency_hz": vibration_frequency_hz,
        "vibration_acceleration_g": vibration_acceleration_g,
        "vibration_amplitude_mm": (
            9806.65 * vibration_acceleration_g
            / (2.0 * math.pi * vibration_frequency_hz) ** 2
        ),
        "vibration_mobility": vibration_mobility,
        "eff_wave_angle_deg": eff_wave_angle_deg,
        "wall_fade_wavelengths": wall_fade_wavelengths,
        "effective_slope": effective_slope,
        "relaxation_steps": relaxation_steps,
        "relaxation_converged": relaxation_converged,
        "max_grid_slope": max_grid_slope,
        "relief_height": max(z_grid[i][j] for i, j in inside_cells)
        - min(z_grid[i][j] for i, j in inside_cells),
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
    boundary_curve, z_grid, meta, grain_size_mm, seed, tolerance, max_particles=6000
):
    """
    Build a granular particle representation of equal-sized quartz sand spheres
    packed in a 3D hexagonal close-packed (HCP) surface shell inside the container.
    Requested grain size is enlarged when needed to keep the particle count capped.
    """
    base_z = meta["base_z"]
    base_plane = rg.Plane(rg.Point3d(0.0, 0.0, base_z), rg.Vector3d.ZAxis)
    amp = rg.AreaMassProperties.Compute(boundary_curve)
    area = amp.Area if amp is not None else (meta["span"] ** 2) * 0.25

    unit_scale = _mm_to_model_units()
    d_quartz = float(grain_size_mm) * unit_scale
    max_height = max(max(row) for row in z_grid)
    particle_cell_volume = math.sqrt(3.0) * 0.5 * math.sqrt(2.0 / 3.0) * d_quartz ** 3
    estimated_particles = area * max_height / max(particle_cell_volume, 1e-18)
    target_particles = max(1, int(max_particles * 0.9))
    if estimated_particles > target_particles:
        scale_factor = (estimated_particles / float(target_particles)) ** (1.0 / 3.0)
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

    nz_max = max(1, int(math.ceil(max_height / dz)) + 1)

    rng = random.Random(int(seed) + 313)
    jitter = radius * 0.08
    centers = []

    for k in range(nz_max):
        if len(centers) >= max_particles:
            break
        pz_layer = base_z + radius + k * dz
        layer_ox = (0.5 * dx) if (k % 2 == 1) else 0.0
        layer_oy = (d_used / (2.0 * math.sqrt(3.0))) if (k % 2 == 1) else 0.0

        for j in range(ny):
            if len(centers) >= max_particles:
                break
            row_ox = (0.5 * dx) if (j % 2 == 1) else 0.0
            py = bbox.Min.Y + j * dy + layer_oy
            for i in range(nx):
                if len(centers) >= max_particles:
                    break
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
    time=2,
    frequency=10.0,
    amplitude=0.25,
    tap_count=3,
    tap_size=0.12,
    wave_angle=45.0,
    max_slope=35.0,
    seed=42,
    representation=0,
    resolution=160,
    grain_size_mm=0.35,
    base_height=None,
    tolerance=0.001,
    wall_fade=0.75,
    randomize_tap_strengths=1,
    vibration_frequency_hz=None,
    vibration_acceleration_g=None,
):
    """
    Generate a static final sand-ripple representation inside a container.

    The dry quartz-sand pattern is relaxed internally to a mass-conserving
    quasi-static surface; only the final geometry is returned (no animation or
    intermediate frames). Vibration inputs describe vertical sinusoidal base
    motion; day-phase defaults are scenarios, not measured conditions.

    container      : Rhino.Geometry.Brep (hollow wall frame / planar base) or closed Curve
    time           : slider value 1/2/3 or None -- 1 morning, 2 noon, 3 evening.
                     Preset vibration: 25 Hz/0.6 g, 35 Hz/1.1 g, 50 Hz/2.0 g.
                     These are assumed scenarios; None uses 35 Hz/1.1 g unless
                     explicit vibration inputs are connected.
    frequency      : float in [0.5, 20.0] -- spatial ripple density, not Hz (default 10)
    amplitude      : float in [0.02, 1.0] -- target relief fraction before relaxation (default 0.25)
    tap_count      : int -- number of localized tap-distortion centers (default 3)
    tap_size       : float in [0.05, 2.0] -- influence radius as a fraction of container span (default 0.12)
    wave_angle     : float -- dominant ridge-axis angle in degrees
    max_slope      : float -- effective repose/relaxation angle in degrees (15..35)
    seed           : int -- seed for tap placement, phases, and strength variation
    randomize_tap_strengths : int in [0, 1] -- vary tap strengths deterministically
                     from seed (0 equal; 1 varies the local phase perturbation)
    vibration_frequency_hz : float in [1, 200] -- vertical vibration frequency;
                     overrides the time preset when connected
    vibration_acceleration_g : float in [0, 5] -- peak base acceleration / gravity;
                     overrides the time preset when connected
    representation : int or str -- 0/'mesh' (constant-slope heightfield),
                     1/'voxel' (3D cubic grid), 2/'particle' (equal-sized quartz grains)
    resolution     : int -- grid resolution for mesh & voxel representations (10..160, default 160)
    grain_size_mm  : float -- quartz sand grain diameter in mm (0.05..15, default 0.35)
    base_height    : float or None -- mean initial sand thickness (auto if None)
    tolerance      : float -- geometric intersection and meshing tolerance
    wall_fade      : float in [0, 2] -- ripple fade distance from walls in wavelengths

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
    t_val = _normalize_time_phase(time)
    freq_val = 10.0 if frequency is None else max(0.5, min(20.0, float(frequency)))
    amp_val = 0.25 if amplitude is None else max(0.02, min(1.0, float(amplitude)))
    taps_val = 3 if tap_count is None else max(1, min(32, int(round(float(tap_count)))))
    tsize_val = 0.12 if tap_size is None else max(0.05, min(2.0, float(tap_size)))
    angle_val = 45.0 if wave_angle is None else float(wave_angle)
    slope_val = 35.0 if max_slope is None else float(max_slope)
    seed_val = 42 if seed is None else int(round(float(seed)))
    vibration_preset = (
        _time_profile(t_val)
        if t_val is not None
        else {"frequency_hz": 35.0, "acceleration_g": 1.1}
    )
    vibration_frequency_val = (
        vibration_preset["frequency_hz"]
        if vibration_frequency_hz is None
        else float(vibration_frequency_hz)
    )
    vibration_acceleration_val = (
        vibration_preset["acceleration_g"]
        if vibration_acceleration_g is None
        else float(vibration_acceleration_g)
    )
    if (
        not math.isfinite(vibration_frequency_val)
        or vibration_frequency_val < 1.0
        or vibration_frequency_val > 200.0
    ):
        raise ValueError("vibration_frequency_hz must be between 1 and 200 Hz.")
    if (
        not math.isfinite(vibration_acceleration_val)
        or vibration_acceleration_val < 0.0
        or vibration_acceleration_val > 5.0
    ):
        raise ValueError("vibration_acceleration_g must be between 0 and 5 g.")
    random_strength_value = (
        1.0
        if randomize_tap_strengths is None
        else float(randomize_tap_strengths)
    )
    if not math.isfinite(random_strength_value):
        raise ValueError("randomize_tap_strengths must be 0, 1, or None.")
    random_strengths_val = random_strength_value >= 0.5
    rep_mode = _normalize_representation(0 if representation is None else representation)
    res = max(10, min(160, int(round(float(160 if resolution is None else resolution)))))
    grain_mm = 0.35 if grain_size_mm is None else max(0.05, min(15.0, float(grain_size_mm)))
    tol = 0.001 if tolerance is None else max(1e-6, float(tolerance))
    wall_fade_val = (
        0.75 if wall_fade is None else max(0.0, min(2.0, float(wall_fade)))
    )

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
        wall_fade_wavelengths=wall_fade_val,
        randomize_tap_strengths=random_strengths_val,
        vibration_frequency_hz=vibration_frequency_val,
        vibration_acceleration_g=vibration_acceleration_val,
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
        rep_info = "Voxel mesh: {} cubes (size {:.3f}), {} verts, {} faces".format(
            n_vox, v_size, geometry.Vertices.Count, geometry.Faces.Count
        )
    else:
        geometry, n_grains, d_used, scale_f = _build_particle_mesh(
            boundary_curve=boundary,
            z_grid=z_grid,
            meta=meta,
            grain_size_mm=grain_mm,
            seed=seed_val,
            tolerance=tol,
        )
        unit_scale = _mm_to_model_units()
        d_used_mm = d_used / unit_scale
        scale_note = " (auto-scaled {:.1f}x)".format(scale_f) if scale_f > 1.01 else ""
        rep_info = (
            "Particle HCP: {} grains; requested {:.2f} mm, rendered {:.2f} mm{}; "
            "{} verts, {} faces"
        ).format(
            n_grains,
            grain_mm,
            d_used_mm,
            scale_note,
            geometry.Vertices.Count,
            geometry.Faces.Count,
        )

    if t_val is None:
        phase_str = "Manual"
    else:
        phase_str = "{} preset ({})".format(_time_profile(t_val)["name"], t_val)
    phase_str = "{} | random tap strengths={} | seed={}".format(
        phase_str, int(random_strengths_val), seed_val
    )

    unit_scale = _mm_to_model_units()
    doc = Rhino.RhinoDoc.ActiveDoc
    model_unit_name = str(doc.ModelUnitSystem) if doc is not None else "mm assumed"
    span_mm = meta["span"] / unit_scale
    width_mm = meta["width"] / unit_scale
    depth_mm = meta["depth"] / unit_scale
    status = (
        "{} | size {:.1f} x {:.1f} cm ({:.0f} x {:.0f} mm), span {:.1f} cm "
        "({:.0f} mm; {}) | vibration={:.1f} Hz, Gamma={:.2f}, "
        "displacement={:.3f} mm | f={:.1f} (~{:.0f} ridges), amp={:.2f} "
        "(relief {:.1f} mm), taps={} (r={:.2f} span, strength x{:.2f}..x{:.2f}), "
        "angle={:.0f} deg, "
        "repose={:.1f} deg, wall fade={:.2f} lambda, grid max={:.1f} deg, "
        "relaxation {} in {} passes | {}"
    ).format(
        phase_str,
        width_mm / 10.0,
        depth_mm / 10.0,
        width_mm,
        depth_mm,
        span_mm / 10.0,
        span_mm,
        model_unit_name,
        meta["vibration_frequency_hz"],
        meta["vibration_acceleration_g"],
        meta["vibration_amplitude_mm"],
        meta["eff_freq"],
        meta["ripple_count"],
        meta["eff_amplitude"],
        meta["relief_height"] / unit_scale,
        meta["eff_tap_count"],
        meta["eff_tap_radius"] / meta["span"],
        meta["tap_strength_scale_min"],
        meta["tap_strength_scale_max"],
        meta["eff_wave_angle_deg"],
        meta["effective_slope"],
        meta["wall_fade_wavelengths"],
        meta["max_grid_slope"],
        "converged" if meta["relaxation_converged"] else "iteration cap reached",
        meta["relaxation_steps"],
        rep_info,
    )

    return geometry, contours, tap_points, boundary, status
"""All-in-one Clay Snake Relief (CDF1 Assignment 4 - Group 5).

Single self-contained module that combines:
  1. Edge-starting, non-self-intersecting grid Snake route that fills most
     of the board, with random stamps sized at 0.5..2x the snake width
  2. Volumetric clay voxel engine with matched U-loop grooves and clay
     physics (displaced rim, soft slump, dry edge tearing)
  3. Pulled U-profile loop tool & tilted ball stamp display geometry
  4. Baked-shading crevice-coloured clay mesh, wooden frame, and optional
     Rhino Brep tool solids (for course carving components)

Grasshopper Python 3 usage (only requires numpy: add `# r: numpy` at top of GH):
    import cdf.material_processes_0 as mp
    clay, frame, tool, substrate, tools, paths, pts, head_pt, tail_pt, status = (
        mp.simulate_clay_snake(
            grid_size=grid_size,
            seed=seed,
            depth_inc=depth_inc,
            stamp_angle=stamp_angle,
            plasticity=plasticity,
            t=t,
            show_tool=show_tool,
        )
    )
"""
import math
import traceback
import numpy as np

try:
    import System
    import Rhino.Geometry as rg
    _HAS_RHINO = True
except Exception:
    System = None
    rg = None
    _HAS_RHINO = False

VERSION = (
    "v16 randomized filling snake, rounded matched U-loop, "
    "0.5..2x snake-width stamps, no self-intersection"
)

DEFAULTS = dict(
    size=100.0,           # mm, inner wooden box 100 x 100
    thick=18.0,           # mm, clay slab thickness
    res=0.30,             # mm, volumetric voxel size
    grid_size=10,         # N -> N x N x ceil(N / 2) grid (10->10x10x5, 7->7x7x4)
    depth_inc=0.5,        # normalized depth growth over the planned stamps
    stamp_angle=15.0,     # deg, max angular deviation of stamp from vertical
    plasticity=0.5,       # 0 dry/stiff ... 1 very soft
    seed=7,               # deterministic layout, path, stamp sizes & angles
    tool_max_depth=14.0,  # mm, max carving depth allowed by wire loop length
    attack_deg=10.0,      # deg, loop tool angle of attack
    sigma0=0.066,         # N/mm2 clay strength constant
    max_items=None,       # None = auto based on grid_size
)

# U-profile superellipse exponent (high = flat floor, steep walls)
PROFILE_N = 8

# Vertex colours (R, G, B)
COL_CLAY = (206, 196, 182)
COL_STAMP = (182, 74, 52)
COL_GROOVE_LIGHT = (255, 242, 122)
COL_GROOVE_DARK = (72, 0, 8)
COL_WOOD = (178, 140, 96)

STAMP_SIZE_MIN_WIDTH = 0.5
STAMP_SIZE_MAX_WIDTH = 2.0
STAMP_DEPTH_CAP = 4.0
LOOP_WIRE_RADIUS = 0.5
MAX_ANIMATION_FRAMES = 10000


# ================================================================ HELPERS
def _blur(a, sigma_cells):
    """Separable Gaussian blur with edge padding (pure numpy, no scipy)."""
    if sigma_cells < 0.3 or a.size == 0:
        return a
    m = int(math.ceil(3.0 * sigma_cells))
    k = np.exp(-0.5 * (np.arange(-m, m + 1) / sigma_cells) ** 2)
    k /= k.sum()
    out = a
    for axis in (0, 1):
        pad = [(0, 0)] * 2
        pad[axis] = (m, m)
        p = np.pad(out, pad, mode="edge")
        acc = np.zeros_like(out)
        n = out.shape[axis]
        for i, w in enumerate(k):
            sl = [slice(None)] * 2
            sl[axis] = slice(i, i + n)
            acc += w * p[tuple(sl)]
        out = acc
    return out


def _lerp_rgb(c0, c1, u):
    u = max(0.0, min(1.0, float(u)))
    return (
        int(round(c0[0] + (c1[0] - c0[0]) * u)),
        int(round(c0[1] + (c1[1] - c0[1]) * u)),
        int(round(c0[2] + (c1[2] - c0[2]) * u)),
    )


def grid_dims(P):
    """Derive 3D grid dimensions and physical tool/depth limits from grid_size."""
    N = max(4, min(20, int(round(float(P["grid_size"])))))
    nz_grid = (N + 1) // 2                     # 10 -> 5, 7 -> 4  (ceil(N / 2))
    size = float(P["size"])
    thick = float(P["thick"])
    cell = size / float(N)
    max_depth = min(float(P["tool_max_depth"]), 0.78 * thick)
    z_unit = max_depth / float(nz_grid)
    d0 = min(max_depth, max(2.8, 0.5 * z_unit))
    w0 = cell / 3.0
    w_max = min(0.58 * cell, w0 * 1.8)
    return dict(
        N=N,
        nz_grid=nz_grid,
        cell=cell,
        max_depth=max_depth,
        z_unit=z_unit,
        d0=d0,
        w0=w0,
        w_max=w_max,
    )


def _node_xy(node, cell):
    """Center coordinates (mm) of grid cell (gx, gy) inside [0, size]."""
    return np.array([(node[0] + 0.5) * cell, (node[1] + 0.5) * cell], dtype=float)


# ============================================================ CLAY VOXELS
class ClaySlab(object):
    """Volumetric clay bed: vox[x, y, z] is True where there is clay."""

    def __init__(self, size, thick, res):
        self.res = float(res)
        self.nx = self.ny = int(round(size / self.res))
        self.nz = int(round((thick + 8.0) / self.res))   # headroom for rims
        self.size = float(size)
        self.top0 = float(thick)
        self.xs = (np.arange(self.nx) + 0.5) * self.res
        self.ys = (np.arange(self.ny) + 0.5) * self.res
        self.zs = (np.arange(self.nz) + 0.5) * self.res
        kmax = int(round(thick / self.res))
        self._h = np.full((self.nx, self.ny), kmax * self.res, dtype=float)
        self.vox = None
        self.label = np.zeros((self.nx, self.ny), dtype=np.uint16)  # 0 clay, 1 stamp, 2+ leg
        self.sync_voxels()

    def sync_voxels(self):
        """Materialize the 3D boolean voxel array from current quantized heights."""
        self.vox = self.zs[None, None, :] < self._h[:, :, None]

    def height(self):
        return self._h.copy()

    def set_height(self, h):
        h_max = (self.nz - 1) * self.res
        self._h = np.floor(np.clip(h, 0.0, h_max) / self.res + 0.5) * self.res

    def boolean_difference(self, floor):
        """Remove clay above the tool surface without exceeding its depth."""
        cut_z = np.where(
            np.isfinite(floor),
            np.ceil(np.maximum(floor, 0.0) / self.res - 1e-12) * self.res,
            np.inf,
        )
        np.minimum(self._h, cut_z, out=self._h)


# ============================================================== TOOL OPS
def _tool_floor(slab, samples, top):
    """Sweep the same U-profile used by the visible loop wire through the clay."""
    res = slab.res
    floor = np.full((slab.nx, slab.ny), np.inf)
    X = slab.xs[:, None]
    Y = slab.ys[None, :]
    for (px, py, tx, ty, hw, d, el) in samples:
        if hw <= 1e-6 or d <= 1e-6:
            continue
        along_reach = max(LOOP_WIRE_RADIUS, 0.5 * res * max(el, 1.0))
        reach = hw + along_reach + res
        i0 = max(int((px - reach) / res), 0)
        i1 = min(int((px + reach) / res) + 2, slab.nx)
        j0 = max(int((py - reach) / res), 0)
        j1 = min(int((py + reach) / res) + 2, slab.ny)
        if i0 >= i1 or j0 >= j1:
            continue
        dx = X[i0:i1] - px
        dy = Y[:, j0:j1] - py
        u = dx * tx + dy * ty
        v = -dx * ty + dy * tx
        r = np.abs(v) / hw
        inside = (r < 1.0) & (np.abs(u) <= along_reach)
        rr = np.where(inside, r, 0.0)
        zb = np.where(
            inside,
            top - d * (1.0 - rr ** PROFILE_N) ** (1.0 / PROFILE_N),
            np.inf,
        )
        sub = floor[i0:i1, j0:j1]
        np.minimum(sub, zb, out=sub)
    return floor


def _ball_sweep_floor(slab, c_end, R, d, travel, top):
    """Ball stamp pushed along unit vector `d` (pointing down) stopping at `c_end`."""
    res = slab.res
    floor = np.full((slab.nx, slab.ny), np.inf)
    c_end = np.asarray(c_end, float)
    d = np.asarray(d, float)
    step = max(0.5 * res, 0.25 * R)
    taus = np.arange(0.0, max(travel, 0.0) + 0.5 * step, step)
    if len(taus) == 0:
        taus = np.array([0.0])
    for tau in taus:
        c = c_end - d * tau
        i0 = max(int((c[0] - R) / res), 0)
        i1 = min(int((c[0] + R) / res) + 2, slab.nx)
        j0 = max(int((c[1] - R) / res), 0)
        j1 = min(int((c[1] + R) / res) + 2, slab.ny)
        if i0 >= i1 or j0 >= j1:
            continue
        r2 = (slab.xs[i0:i1, None] - c[0]) ** 2 + (slab.ys[None, j0:j1] - c[1]) ** 2
        zb = np.where(r2 < R * R, c[2] - np.sqrt(np.maximum(R * R - r2, 0.0)), np.inf)
        sub = floor[i0:i1, j0:j1]
        np.minimum(sub, zb, out=sub)
    return floor


# ========================================================== CLAY PHYSICS
def _apply_clay_response(slab, before, kind, plasticity, rim_w, rng, label=2,
                         push=None, swept_mask=None):
    """Localized clay physics: displaced rim, soft slump, dry edge tearing."""
    res = slab.res
    after = slab.height()
    removed = np.clip(before - after, 0.0, None)
    cut = removed > 1e-6
    if not cut.any():
        if swept_mask is not None and swept_mask.any():
            slab.label[swept_mask] = label
        return

    p = float(plasticity)
    sl = (0.12 + 0.65 * p) if kind == "stamp" else (0.04 + 0.26 * p)
    pad = int(math.ceil(max(rim_w * 3.5, sl * 3.5, 3.0) / res)) + 2

    xs_idx, ys_idx = np.nonzero(cut)
    bi0 = max(int(xs_idx.min()) - pad, 0)
    bi1 = min(int(xs_idx.max()) + pad + 1, slab.nx)
    bj0 = max(int(ys_idx.min()) - pad, 0)
    bj1 = min(int(ys_idx.max()) + pad + 1, slab.ny)

    sub_after = after[bi0:bi1, bj0:bj1]
    sub_removed = removed[bi0:bi1, bj0:bj1]
    sub_cut = cut[bi0:bi1, bj0:bj1]
    A = sub_cut.astype(float)

    # 1) Displaced clay rim (stamping displaces more volume than carving)
    rim_frac = (0.22 + 0.45 * p) if kind == "stamp" else (0.025 + 0.075 * p)
    ring = _blur(A, rim_w / res) * (~sub_cut)
    ring = np.where(ring > 0.02, ring, 0.0)
    if push is not None and (push[0] != 0.0 or push[1] != 0.0):
        X = slab.xs[bi0:bi1, None]
        Y = slab.ys[None, bj0:bj1]
        cx = float(np.mean(np.broadcast_to(X, sub_cut.shape)[sub_cut]))
        cy = float(np.mean(np.broadcast_to(Y, sub_cut.shape)[sub_cut]))
        proj = (X - cx) * push[0] + (Y - cy) * push[1]
        half = float(np.max(np.abs(proj[sub_cut]))) + 1e-6
        u = np.clip((proj / half + 0.75) / 1.15, 0.0, 1.0)
        ring = ring * (u * u * (3.0 - 2.0 * u))

    rsum = float(ring.sum())
    if rsum > 0.0:
        vol = rim_frac * float(sub_removed.sum())
        rim = ring * (vol / rsum)
        # Soft saturation so rims look realistic and never stack above the frame
        max_rim_h = 1.4 + 1.4 * p
        avail = np.maximum(slab.top0 + max_rim_h - sub_after, 0.0)
        rim = avail * np.tanh(rim / np.maximum(avail, 1e-6))
    else:
        rim = np.zeros_like(sub_after)
    h = sub_after + rim

    # 2) Localized slump (softens freshly disturbed clay, preserves older grooves)
    local_w = np.clip(_blur(A, max(rim_w, 0.8) / res) * 2.4, 0.0, 1.0)
    if sl / res >= 0.3:
        h_blur = _blur(h, sl / res)
        h = h * (1.0 - local_w) + h_blur * local_w

    # 3) Tearing at cut edges in drier clay
    edge_blur = _blur(A, 0.7 / res)
    edge = np.clip(4.0 * edge_blur * (1.0 - edge_blur), 0.0, 1.0)
    noise = _blur(rng.standard_normal(h.shape), 0.9 / res) * 2.6
    h = h + (1.0 - p) * 0.45 * edge * noise

    h_full = after
    h_full[bi0:bi1, bj0:bj1] = np.clip(h, 0.0, (slab.nz - 1) * res)
    slab.set_height(h_full)

    if swept_mask is not None:
        slab.label[cut | swept_mask] = label
    else:
        slab.label[cut] = label


# ========================================================= GRID SNAKE AI
_DIRS = ((1, 0), (-1, 0), (0, 1), (0, -1))


def _in_bounds(n, N):
    return 0 <= n[0] < N and 0 <= n[1] < N


def _bfs_reachable(start, N, blocked, forbidden_first=None):
    """Return dict {cell: distance} for all cells reachable without hitting blocked."""
    dist = {start: 0}
    queue = [start]
    head = 0
    while head < len(queue):
        cur = queue[head]
        head += 1
        d0 = dist[cur]
        for dx, dy in _DIRS:
            if d0 == 0 and forbidden_first is not None and (dx, dy) == forbidden_first:
                continue
            nxt = (cur[0] + dx, cur[1] + dy)
            if not _in_bounds(nxt, N) or nxt in dist or nxt in blocked:
                continue
            dist[nxt] = d0 + 1
            queue.append(nxt)
    return dist


def _bfs_path(start, target, N, blocked, forbidden_first=None):
    """Shortest orthogonal path from start to target avoiding blocked cells."""
    parent = {start: None}
    queue = [start]
    head = 0
    while head < len(queue):
        cur = queue[head]
        head += 1
        if cur == target:
            path = []
            while cur is not None:
                path.append(cur)
                cur = parent[cur]
            path.reverse()
            return path
        for dx, dy in _DIRS:
            if cur == start and forbidden_first is not None and (dx, dy) == forbidden_first:
                continue
            nxt = (cur[0] + dx, cur[1] + dy)
            if not _in_bounds(nxt, N) or nxt in parent:
                continue
            if nxt in blocked and nxt != target:
                continue
            parent[nxt] = cur
            queue.append(nxt)
    return None


def _random_filling_path(start, N, target_count, rng, max_nodes=10000):
    """Find a randomized self-avoiding route while flood-fill preserves runway."""
    path = [start]
    used = {start}
    best = [start]
    visited_nodes = [0]

    def search():
        if len(path) > len(best):
            best[:] = path
        if len(path) >= target_count:
            return True
        visited_nodes[0] += 1
        if visited_nodes[0] > max_nodes:
            return False

        remaining = target_count - len(path) - 1
        options = []
        for direction in rng.permutation(_DIRS):
            dx, dy = int(direction[0]), int(direction[1])
            nxt = (path[-1][0] + dx, path[-1][1] + dy)
            if not _in_bounds(nxt, N) or nxt in used:
                continue

            blocked = used | {nxt}
            reachable = _bfs_reachable(nxt, N, blocked)
            free_after = len(reachable) - 1
            if free_after < remaining:
                continue

            free_degree = sum(
                _in_bounds((nxt[0] + sx, nxt[1] + sy), N)
                and (nxt[0] + sx, nxt[1] + sy) not in blocked
                for sx, sy in _DIRS
            )
            if remaining and free_degree == 0:
                continue
            lost_cells = max(0, N * N - len(blocked) - free_after)
            occupied_neighbors = sum(
                (nxt[0] + sx, nxt[1] + sy) in used for sx, sy in _DIRS
            )
            options.append(
                (
                    free_degree,
                    lost_cells,
                    max(0, occupied_neighbors - 1),
                    float(rng.random()),
                    nxt,
                )
            )

        options.sort(key=lambda item: item[:4])
        for _, _, _, _, nxt in options:
            path.append(nxt)
            used.add(nxt)
            if search():
                return True
            used.remove(nxt)
            path.pop()
            if visited_nodes[0] > max_nodes:
                return False
        return False

    search()
    return best


def _find_non_intersecting_path(
    start, target, prev_dir, N, visited, rng, min_future=0
):
    """Find a randomized path to a free target without trapping the remaining grid."""
    if not _in_bounds(start, N) or not _in_bounds(target, N) or target in visited:
        return None

    path = [start]
    used = set(visited)
    used.add(start)
    cur = start
    cur_dir = prev_dir
    max_steps = N * N

    for _ in range(max_steps):
        if cur == target:
            return path
        rev = (-cur_dir[0], -cur_dir[1]) if cur_dir is not None else None
        cands = []
        for d in _DIRS:
            if rev is not None and d == rev:
                continue
            nxt = (cur[0] + d[0], cur[1] + d[1])
            if not _in_bounds(nxt, N):
                continue
            if nxt in used:
                continue
            test_blocked = used | {nxt}
            reach = _bfs_reachable(
                nxt, N, test_blocked, forbidden_first=(-d[0], -d[1])
            )
            if target not in reach:
                continue
            free_after_target = len(reach) - 1 - int(nxt != target)
            if free_after_target < min_future:
                continue
            occupied_neighbors = sum(
                (nxt[0] + dx, nxt[1] + dy) in used for dx, dy in _DIRS
            )
            man = abs(target[0] - nxt[0]) + abs(target[1] - nxt[1])
            straight_bonus = -0.35 if (cur_dir is not None and d == cur_dir) else 0.0
            trap_penalty = 2.5 * max(0, occupied_neighbors - 1)
            score = man + straight_bonus + trap_penalty + float(rng.uniform(0.0, 1.85))
            cands.append((score, d, nxt))
        if not cands:
            break
        cands.sort(key=lambda x: x[0])
        _, cur_dir, cur = cands[0]
        path.append(cur)
        used.add(cur)

    rev0 = (-prev_dir[0], -prev_dir[1]) if prev_dir is not None else None
    fb = _bfs_path(start, target, N, set(visited), forbidden_first=rev0)
    if fb is None:
        return None
    blocked = set(visited)
    for nxt in fb[1:]:
        if nxt in blocked:
            return None
        blocked.add(nxt)
        reach = _bfs_reachable(nxt, N, blocked)
        free_after_target = len(reach) - 1 - int(nxt != target)
        if target not in reach or free_after_target < min_future:
            return None
    return fb


def _nodes_to_filleted_curve(nodes, cell, step_mm, fillet_r):
    """Convert orthogonal grid node sequence into a micro-filleted linear path."""
    raw = [_node_xy(n, cell) for n in nodes]
    corners = [raw[0]]
    for i in range(1, len(raw) - 1):
        v1 = raw[i] - corners[-1]
        v2 = raw[i + 1] - raw[i]
        l1 = float(np.linalg.norm(v1))
        l2 = float(np.linalg.norm(v2))
        if l1 < 1e-9 or l2 < 1e-9:
            continue
        if abs(np.dot(v1 / l1, v2 / l2) - 1.0) > 1e-4:
            corners.append(raw[i])
    corners.append(raw[-1])

    poly = [corners[0]]
    n_arc = 7
    for i in range(1, len(corners) - 1):
        A, B, C = corners[i - 1], corners[i], corners[i + 1]
        vin = B - A
        vout = C - B
        lin = float(np.linalg.norm(vin))
        lout = float(np.linalg.norm(vout))
        if lin < 1e-6 or lout < 1e-6:
            continue
        uin = vin / lin
        uout = vout / lout
        r = min(fillet_r, 0.42 * lin, 0.42 * lout)
        if r < 1e-4 or abs(np.dot(uin, uout)) > 0.99:
            poly.append(B)
            continue
        t_in = B - uin * r
        center = B - uin * r + uout * r
        v0 = t_in - center
        v1 = uin * r
        for j in range(n_arc + 1):
            ang = 0.5 * math.pi * j / float(n_arc)
            poly.append(center + v0 * math.cos(ang) + v1 * math.sin(ang))
    poly.append(corners[-1])

    pts = np.asarray(poly, dtype=float)
    seg = np.linalg.norm(np.diff(pts, axis=0), axis=1)
    keep = np.concatenate([[True], seg > 1e-6])
    pts = pts[keep]
    seg = np.linalg.norm(np.diff(pts, axis=0), axis=1)
    sa = np.concatenate([[0.0], np.cumsum(seg)])
    total_len = float(sa[-1])
    m = max(int(math.ceil(total_len / max(step_mm, 0.05))) + 1, 8)
    ss = np.linspace(0.0, total_len, m)
    pts = np.stack([np.interp(ss, sa, pts[:, 0]), np.interp(ss, sa, pts[:, 1])], axis=1)
    tang = np.gradient(pts, axis=0)
    norms = np.linalg.norm(tang, axis=1)[:, None]
    tang = tang / np.maximum(norms, 1e-12)
    return pts, tang


def _groove_dims_for_leg(P, G, k):
    """Width (mm) and depth (mm) of the snake on leg k (after k collected stamps)."""
    depth_steps = max(int(P.get("_depth_steps", 1)), 1)
    depth_progress = min(
        1.0,
        max(0.0, float(P["depth_inc"])) / 0.5 * k / float(depth_steps),
    )
    d_k = G["d0"] + (G["max_depth"] - G["d0"]) * depth_progress
    denom = max(G["max_depth"] - G["d0"], 1e-6)
    u = max(0.0, min(1.0, (d_k - G["d0"]) / denom))
    w_k = G["w0"] + (G["w_max"] - G["w0"]) * u
    return w_k, d_k


def _make_stamp_dict(P, G, pos, k, rng):
    """Create a stamp sized against the local snake width, then scale its depth."""
    top = float(P["thick"])
    p = float(P["plasticity"])

    snake_width, d_leg = _groove_dims_for_leg(P, G, k)
    size_factor = float(
        rng.uniform(STAMP_SIZE_MIN_WIDTH, STAMP_SIZE_MAX_WIDTH)
    )
    dia = snake_width * size_factor
    R = 0.5 * dia
    size_u = (size_factor - STAMP_SIZE_MIN_WIDTH) / (
        STAMP_SIZE_MAX_WIDTH - STAMP_SIZE_MIN_WIDTH
    )
    depth_cap = min(STAMP_DEPTH_CAP, max(1.8, 0.5 * d_leg))
    sv = min(R * (0.68 + 0.17 * size_u) * (0.85 + 0.15 * p), depth_cap)

    max_ang = max(0.0, min(70.0, float(P["stamp_angle"])))
    if max_ang <= 0.1:
        th = 0.0
        push_h = np.array([0.0, 0.0], dtype=float)
        d = np.array([0.0, 0.0, -1.0], dtype=float)
        travel = 0.0
        hl = 0.0
        kind = "food"
    else:
        tilt_deg = float(rng.uniform(0.0, max_ang))
        th = math.radians(tilt_deg)
        az = float(rng.uniform(0.0, 2.0 * math.pi))
        push_h = np.array([math.cos(az), math.sin(az)], dtype=float)
        d = np.array([math.sin(th) * push_h[0], math.sin(th) * push_h[1], -math.cos(th)], dtype=float)
        travel = sv / max(math.cos(th), 0.3)
        hl = 0.5 * sv * math.tan(th)
        kind = "hole"

    rc = math.sqrt(max(2.0 * R * sv - sv * sv, 0.01))
    pos = np.asarray(pos, dtype=float)
    c_end = np.array([pos[0] + push_h[0] * hl, pos[1] + push_h[1] * hl, top - sv + R], dtype=float)
    return dict(
        name="stamp %d" % (k + 1),
        kind=kind,
        dia=dia,
        size_factor=size_factor,
        R=R,
        depth=sv,
        vdepth=sv,
        rc=rc,
        d=d,
        push_h=push_h,
        c_end=c_end,
        hl=hl,
        travel=travel,
        pos=pos,
        tilt=th,
    )


def plan(params=None):
    """Generate a seeded, randomized, non-self-intersecting route across the grid."""
    P = dict(DEFAULTS)
    P.update(params or {})
    G = grid_dims(P)
    N = G["N"]
    cell = G["cell"]
    rng = np.random.default_rng(int(P["seed"]))

    if P.get("max_items") is None:
        max_items = max(8, min(32, int(round(1.7 * N))))
    else:
        max_items = max(1, int(P["max_items"]))

    target_fraction = float(rng.uniform(0.88, 0.94))
    target_count = max(2, min(N * N, int(round(target_fraction * N * N))))
    best_path = []
    for _ in range(12):
        edge = int(rng.integers(0, 4))
        along = int(rng.integers(1, max(2, N - 1)))
        starts = (
            (0, along),
            (N - 1, along),
            (along, 0),
            (along, N - 1),
        )
        candidate = _random_filling_path(
            starts[edge], N, target_count, rng, max_nodes=10000
        )
        if len(candidate) > len(best_path):
            best_path = candidate
        if len(best_path) >= target_count:
            break
    path_cells = best_path
    stamp_cells = []
    stamp_positions = []
    legs = []
    step_mm = float(P["res"]) * 0.8
    # Keep fillet_r > 0.5 * w_max so 90-deg turns never self-intersect in Brep lofts
    fillet_r = min(0.40 * cell, max(0.32 * cell, 0.55 * G["w_max"]))
    desired_leg_cells = max(3.0, 0.55 * N)
    stamp_count = max(
        1,
        min(
            max_items,
            target_count - 1,
            int(round((target_count - 1) / desired_leg_cells)),
        ),
    )
    stamp_indices = [
        int(round((i + 1) * (target_count - 1) / float(stamp_count)))
        for i in range(stamp_count)
    ]

    previous_index = 0
    for stamp_index in stamp_indices:
        target = path_cells[stamp_index]
        node_path = path_cells[previous_index : stamp_index + 1]
        if len(node_path) < 2 or len(node_path) != len(set(node_path)):
            raise RuntimeError("Planner produced an invalid snake leg.")
        if any(
            abs(a[0] - b[0]) + abs(a[1] - b[1]) != 1
            for a, b in zip(node_path, node_path[1:])
        ):
            raise RuntimeError("Planner produced a non-orthogonal snake step.")

        stamp_cells.append(target)
        stamp_positions.append(_node_xy(target, cell))
        pts, tang = _nodes_to_filleted_curve(node_path, cell, step_mm, fillet_r)
        legs.append((pts, tang))
        previous_index = stamp_index

    if len(path_cells) != len(set(path_cells)):
        raise RuntimeError("Planner produced a self-intersecting grid path.")
    if len(stamp_cells) != len(set(stamp_cells)) or any(
        stamp_cell not in path_cells for stamp_cell in stamp_cells
    ):
        raise RuntimeError("Planner placed a stamp on an invalid grid cell.")

    P["_depth_steps"] = max(stamp_count - 1, 1)
    P["_path_cells"] = tuple(path_cells)
    P["_stamp_cells"] = tuple(stamp_cells)
    stamp_rng = np.random.default_rng(int(P["seed"]) + 104729)
    imp = [
        _make_stamp_dict(P, G, position, k, stamp_rng)
        for k, position in enumerate(stamp_positions)
    ]
    P["_grid"] = G
    P["_tail"] = _node_xy(path_cells[0], cell)
    P["_head"] = _node_xy(path_cells[-1], cell)
    P["_coverage"] = round(100.0 * len(path_cells) / float(N * N), 1)
    return P, imp, legs


def leg_samples(P, legs, k, m=None, elong=1.0, f=1.0):
    """Tool samples (px, py, tx, ty, half_width, depth, elong) of leg k."""
    G = P.get("_grid") or grid_dims(P)
    pts, tang = legs[k]
    total_pts = len(pts)
    if m is None:
        m = total_pts
    m = max(1, min(m, total_pts))

    w_k, d_k = _groove_dims_for_leg(P, G, k)
    hw_k = 0.5 * w_k
    if k > 0:
        w_p, d_p = _groove_dims_for_leg(P, G, k - 1)
        hw_p = 0.5 * w_p
    else:
        hw_p, d_p = hw_k, d_k

    out = []
    for i in range(m):
        s = i / float(max(total_pts - 1, 1))
        if k == 0:
            u = min(s / 0.22, 1.0)
            u = u * u * (3.0 - 2.0 * u)
            hw = hw_k * (0.45 + 0.55 * u)
            d = d_k * (0.25 + 0.75 * u)
        else:
            b = min(s / 0.25, 1.0)
            b = b * b * (3.0 - 2.0 * b)
            hw = hw_p + (hw_k - hw_p) * b
            d = d_p + (d_k - d_p) * b
        out.append((
            float(pts[i][0]), float(pts[i][1]),
            float(tang[i][0]), float(tang[i][1]),
            float(hw), float(d), float(elong),
        ))
    return out


def u_profile(hw, d, top, n=28, up=6.0):
    """Closed U-shaped tool cross-section as (v, z) points (v across stroke)."""
    vs = [(-hw + 2.0 * hw * i / n) for i in range(n + 1)]
    low = [
        (v, top - d * (1.0 - min(abs(v) / max(hw, 1e-6), 1.0) ** PROFILE_N) ** (1.0 / PROFILE_N))
        for v in vs
    ]
    return [(-hw, top + up)] + low + [(hw, top + up)]


def tool_pose(result):
    """Pose of the active tool at the current step (for 3D display)."""
    last = result.get("last")
    if last is None:
        if not result.get("imp"):
            return None
        last = ("imp", 0, 0.0)
    kind, k, f = last
    P = result["P"]
    if kind == "imp":
        q = result["imp"][k]
        c = q["c_end"].copy()
        if f < 1.0:
            c = c - q["d"] * (q["travel"] + 4.0 * q["R"]) * (1.0 - f)
        return ("ball", c, q["R"], q["d"])
    legs = result["legs"]
    pts, _ = legs[k]
    m = max(int(round(len(pts) * f)), 2)
    sm = leg_samples(P, legs, k, m, 1.0, f)[-1]
    return ("loop", sm[0], sm[1], sm[2], sm[3], sm[4], sm[5])


def loop_tool_points(px, py, tx, ty, hw, dd, top, tilt_deg=42.0, n=28):
    """Return a pulled U-loop whose cutting edge follows the groove profile."""
    phi = math.radians(tilt_deg)
    axis = np.array(
        [tx * math.cos(phi), ty * math.cos(phi), math.sin(phi)],
        dtype=float,
    )
    axis /= max(float(np.linalg.norm(axis)), 1e-12)
    side = (-ty, tx)
    up = 6.0
    wire_clearance = LOOP_WIRE_RADIUS + 0.05
    profile = u_profile(hw, dd, top, n=max(8, n), up=up)
    out = [
        (
            px + side[0] * v,
            py + side[1] * v,
            z + wire_clearance,
        )
        for v, z in profile
    ]
    tip = (px, py, top + up + wire_clearance)
    return out, tip, axis, 0.0


def frame_mesh_data(P, wall=8.0, height=None):
    """Wooden frame around the clay slab (inner opening = slab size)."""
    S = float(P["size"])
    w = float(wall)
    H = float(P["thick"]) + 6.0 if height is None else float(height)
    bars = [
        (-w, -w, S + w, 0.0),
        (-w, S, S + w, S + w),
        (-w, 0.0, 0.0, S),
        (S, 0.0, S + w, S),
    ]
    verts, quads, cols = [], [], []

    def face(pts, f):
        base = len(verts)
        verts.extend(pts)
        quads.append((base, base + 1, base + 2, base + 3))
        col = (
            min(int(COL_WOOD[0] * f), 255),
            min(int(COL_WOOD[1] * f), 255),
            min(int(COL_WOOD[2] * f), 255),
        )
        cols.extend([col] * 4)

    for (x0, y0, x1, y1) in bars:
        face([(x0, y0, H), (x1, y0, H), (x1, y1, H), (x0, y1, H)], 1.00)
        face([(x0, y0, 0), (x1, y0, 0), (x1, y0, H), (x0, y0, H)], 0.80)
        face([(x1, y1, 0), (x0, y1, 0), (x0, y1, H), (x1, y1, H)], 0.70)
        face([(x0, y1, 0), (x0, y0, 0), (x0, y0, H), (x0, y1, H)], 0.85)
        face([(x1, y0, 0), (x1, y1, 0), (x1, y1, H), (x1, y0, H)], 0.75)
    return verts, quads, cols


def event_list(n_imp):
    """Story order: stamp 0 -> leg 0 -> stamp 1 -> leg 1 -> ..."""
    ev = []
    for k in range(n_imp):
        ev.append(("imp", k))
        ev.append(("leg", k))
    return ev


# ================================================================ BUILD
def build(params=None, progress=1.0):
    """Build at normalized float progress or integer frame index 0..20000."""
    P, imp, legs = plan(params)
    slab = ClaySlab(P["size"], P["thick"], P["res"])
    rng = np.random.default_rng(int(P["seed"]) + 101)
    top = float(P["thick"])
    p = float(P["plasticity"])
    elong = 1.0 / max(math.cos(math.radians(P["attack_deg"])), 0.5)

    events = event_list(len(imp))
    total = len(events)
    raw_progress = 0.5 if progress is None else float(progress)
    progress_hint = None
    integer_frame = (
        isinstance(progress, (int, np.integer))
        and not isinstance(progress, (bool, np.bool_))
    )
    if integer_frame or raw_progress > 1.0:
        requested_frame = int(round(raw_progress))
        frame = max(0, min(MAX_ANIMATION_FRAMES, requested_frame))
        prog = frame / float(MAX_ANIMATION_FRAMES)
        if frame != requested_frame:
            progress_hint = "Frame index clamped to 0..{}.".format(
                MAX_ANIMATION_FRAMES
            )
        else:
            progress_hint = "Frame {}/{}. Use an Integer t input and slider 0..{}.".format(
                frame, MAX_ANIMATION_FRAMES, MAX_ANIMATION_FRAMES
            )
    else:
        prog = max(0.0, min(1.0, raw_progress))
    x = prog * total
    done = int(x)
    frac = x - done
    if prog >= 1.0:
        done, frac = total, 0.0

    heads = []
    last = None
    for ev_i, (kind, k) in enumerate(events):
        if ev_i > done or (ev_i == done and frac <= 0.0):
            break
        f = 1.0 if ev_i < done else frac
        last = (kind, k, f)
        before = slab.height()

        if kind == "imp":
            q = imp[k]
            c = q["c_end"].copy()
            if f < 1.0:
                c = c - q["d"] * (q["travel"] + 4.0 * q["R"]) * (1.0 - f)
            fl = _ball_sweep_floor(slab, c, q["R"], q["d"], q["travel"] * f, top)
            slab.boolean_difference(fl)
            push = tuple(q["push_h"]) if q["travel"] > 1e-4 else None
            _apply_clay_response(
                slab, before, "stamp", p, max(0.8, 0.45 * q["R"]), rng, label=1, push=push
            )
        else:
            pts, _ = legs[k]
            m = max(int(round(len(pts) * f)), 2)
            samples = leg_samples(P, legs, k, m, elong, f)
            fl = _tool_floor(slab, samples, top)
            swept = fl <= (before + 0.05)
            slab.boolean_difference(fl)
            _apply_clay_response(
                slab, before, "leg", p, 0.55, rng, label=2 + k, swept_mask=swept
            )
            if f >= 1.0:
                slab.label[slab.label == 1] = 0
            heads.append(pts[min(m - 1, len(pts) - 1)])

    slab.sync_voxels()
    active_head = heads[-1] if heads else P["_tail"]
    return dict(
        H=slab.height(),
        label=slab.label,
        slab=slab,
        imp=imp,
        legs=legs,
        P=P,
        heads=heads,
        tail=P["_tail"],
        head=active_head,
        stage=(done, total),
        last=last,
        progress_hint=progress_hint,
    )


# ============================================================ MESH DATA
def _grid_mesh(result, stride=1, smooth=0.0):
    """Closed slab mesh from clay height: top surface + walls + base."""
    H = result["H"]
    lab = result["label"]
    res = result["slab"].res
    if smooth > 0.0:
        H = _blur(H, smooth / res)
    nx, ny = H.shape
    ix = list(range(0, nx, stride))
    iy = list(range(0, ny, stride))
    if ix[-1] != nx - 1:
        ix.append(nx - 1)
    if iy[-1] != ny - 1:
        iy.append(ny - 1)

    gx, gy = np.gradient(H, res, res)
    nrm = np.sqrt(gx * gx + gy * gy + 1.0)
    Lx, Ly, Lz = -0.45, 0.45, 0.77
    ndl = np.clip((-gx * Lx - gy * Ly + Lz) / nrm, 0.0, 1.0)
    fac = 0.30 + 0.85 * ndl

    verts, vl, vs = [], [], []
    for i in ix:
        for j in iy:
            verts.append(((i + 0.5) * res, (j + 0.5) * res, float(H[i, j])))
            vl.append(int(lab[i, j]))
            vs.append(float(fac[i, j]))

    NX, NY = len(ix), len(iy)
    quads = []
    for a in range(NX - 1):
        for b in range(NY - 1):
            quads.append((a * NY + b, (a + 1) * NY + b, (a + 1) * NY + b + 1, a * NY + b + 1))

    def vid(a, b):
        return a * NY + b

    border = (
        [(a, 0) for a in range(NX)]
        + [(NX - 1, b) for b in range(1, NY)]
        + [(a, NY - 1) for a in range(NX - 2, -1, -1)]
        + [(0, b) for b in range(NY - 2, 0, -1)]
    )
    base = {}
    for (a, b) in border:
        v = verts[vid(a, b)]
        base[(a, b)] = len(verts)
        verts.append((v[0], v[1], 0.0))
        vl.append(0)
        vs.append(0.80)
    for t in range(len(border)):
        a0, a1 = border[t], border[(t + 1) % len(border)]
        quads.append((vid(*a0), base[a0], base[a1], vid(*a1)))
    quads.append((base[(0, 0)], base[(NX - 1, 0)], base[(NX - 1, NY - 1)], base[(0, NY - 1)]))
    return verts, quads, vl, vs


def label_colour(l, n_legs=10):
    """Map label id to RGB: clay, active stamp, or progressive groove colour."""
    if l == 1:
        return COL_STAMP
    if l >= 2:
        u = (l - 2) / float(max(n_legs - 1, 1))
        return _lerp_rgb(COL_GROOVE_LIGHT, COL_GROOVE_DARK, u)
    return COL_CLAY


def mesh_data(result, stride=1, smooth=0.0):
    """Single mesh with baked lighting + depth-highlighted crevice colours."""
    verts, quads, vl, vs = _grid_mesh(result, stride, smooth)
    top = float(result["P"]["thick"])
    G = result["P"].get("_grid") or grid_dims(result["P"])
    max_d = max(G["max_depth"], 1e-6)
    n_legs = max(len(result["legs"]), 1)

    cols = []
    for v, l, f in zip(verts, vl, vs):
        if l >= 2:
            leg_u = (l - 2) / float(max(n_legs - 1, 1))
            depth_u = max(0.0, min(1.0, (top - v[2]) / max_d))
            color_u = 0.75 * depth_u + 0.25 * leg_u
            c = _lerp_rgb(COL_GROOVE_LIGHT, COL_GROOVE_DARK, color_u)
            ao = 1.0 - 0.35 * depth_u
        else:
            c = label_colour(l, n_legs)
            ao = 1.0
        cols.append((
            min(int(c[0] * f * ao), 255),
            min(int(c[1] * f * ao), 255),
            min(int(c[2] * f * ao), 255),
        ))
    return verts, quads, cols


def stats(result):
    H = result["H"]
    res = result["slab"].res
    P = result["P"]
    G = P.get("_grid") or grid_dims(P)
    top = float(P["thick"])
    removed = float(np.clip(top - H, 0, None).sum() * res * res)
    added = float(np.clip(H - top, 0, None).sum() * res * res)
    return dict(
        grid="%dx%dx%d" % (G["N"], G["N"], G["nz_grid"]),
        items=len(result["imp"]),
        coverage_pct=P.get("_coverage", 0.0),
        removed_mm3=round(removed),
        rim_mm3=round(added),
        max_depth=round(float(top - H.min()), 2),
        cap_depth=round(G["max_depth"], 2),
        max_rim=round(float(H.max() - top), 2),
        event="%d/%d" % result["stage"],
    )


# ========================================== RHINO / GRASSHOPPER BUILDERS
def _to_rhino_mesh(verts, faces, cols):
    m = rg.Mesh()
    for v in verts:
        m.Vertices.Add(float(v[0]), float(v[1]), float(v[2]))
    for c in cols:
        m.VertexColors.Add(System.Drawing.Color.FromArgb(int(c[0]), int(c[1]), int(c[2])))
    for face in faces:
        if len(face) == 3:
            m.Faces.AddFace(int(face[0]), int(face[1]), int(face[2]))
        else:
            m.Faces.AddFace(
                int(face[0]), int(face[1]), int(face[2]), int(face[3])
            )
    m.Normals.ComputeNormals()
    m.Compact()
    return m


def _colored_tool_mesh(verts, faces, color):
    return _to_rhino_mesh(verts, faces, [color] * len(verts))


def _sphere_tool_mesh(center, radius, color, lat_count=12, lon_count=20):
    center = np.asarray(center, dtype=float)
    verts = [(center[0], center[1], center[2] + radius)]
    for i in range(1, lat_count):
        phi = 0.5 * math.pi - math.pi * i / float(lat_count)
        ring_radius = radius * math.cos(phi)
        z = center[2] + radius * math.sin(phi)
        for j in range(lon_count):
            theta = 2.0 * math.pi * j / float(lon_count)
            verts.append((
                center[0] + ring_radius * math.cos(theta),
                center[1] + ring_radius * math.sin(theta),
                z,
            ))

    south = len(verts)
    verts.append((center[0], center[1], center[2] - radius))
    faces = []
    first_ring = 1
    for j in range(lon_count):
        j_next = (j + 1) % lon_count
        faces.append((0, first_ring + j, first_ring + j_next))
    for ring in range(lat_count - 2):
        a = 1 + ring * lon_count
        b = a + lon_count
        for j in range(lon_count):
            j_next = (j + 1) % lon_count
            faces.append((a + j, b + j, b + j_next, a + j_next))
    last_ring = 1 + (lat_count - 2) * lon_count
    for j in range(lon_count):
        j_next = (j + 1) % lon_count
        faces.append((south, last_ring + j_next, last_ring + j))
    return _colored_tool_mesh(verts, faces, color)


def _cylinder_tool_mesh(start, axis, radius, length, color, sides=16):
    start = np.asarray(start, dtype=float)
    axis = np.asarray(axis, dtype=float)
    axis /= max(float(np.linalg.norm(axis)), 1e-12)
    reference = np.array([0.0, 0.0, 1.0])
    if abs(float(np.dot(axis, reference))) > 0.95:
        reference = np.array([1.0, 0.0, 0.0])
    u = np.cross(axis, reference)
    u /= max(float(np.linalg.norm(u)), 1e-12)
    v = np.cross(axis, u)

    verts = []
    for offset in (0.0, float(length)):
        center = start + axis * offset
        for j in range(sides):
            theta = 2.0 * math.pi * j / float(sides)
            point = center + radius * (math.cos(theta) * u + math.sin(theta) * v)
            verts.append(tuple(point))
    start_center = len(verts)
    verts.append(tuple(start))
    end_center = len(verts)
    verts.append(tuple(start + axis * float(length)))

    faces = []
    for j in range(sides):
        j_next = (j + 1) % sides
        faces.append((j, j_next, sides + j_next, sides + j))
        faces.append((start_center, j_next, j))
        faces.append((end_center, sides + j, sides + j_next))
    return _colored_tool_mesh(verts, faces, color)


def _tube_tool_mesh(points, radius, color, sides=12):
    points = np.asarray(points, dtype=float)
    if len(points) < 3:
        return None

    verts = []
    count = len(points)
    for i, point in enumerate(points):
        tangent = points[(i + 1) % count] - points[(i - 1) % count]
        tangent /= max(float(np.linalg.norm(tangent)), 1e-12)
        reference = np.array([0.0, 0.0, 1.0])
        if abs(float(np.dot(tangent, reference))) > 0.95:
            reference = np.array([1.0, 0.0, 0.0])
        u = np.cross(tangent, reference)
        u /= max(float(np.linalg.norm(u)), 1e-12)
        v = np.cross(tangent, u)
        for j in range(sides):
            theta = 2.0 * math.pi * j / float(sides)
            ring_point = point + radius * (math.cos(theta) * u + math.sin(theta) * v)
            verts.append(tuple(ring_point))

    faces = []
    for i in range(count):
        next_i = (i + 1) % count
        for j in range(sides):
            next_j = (j + 1) % sides
            faces.append((
                i * sides + j,
                i * sides + next_j,
                next_i * sides + next_j,
                next_i * sides + j,
            ))
    return _colored_tool_mesh(verts, faces, color)


def _build_active_tool_meshes(result):
    """Build vertex-colored meshes for the active stamp or pulled loop tool."""
    pose = tool_pose(result)
    if pose is None:
        return []
    top = float(result["P"]["thick"])
    if pose[0] == "ball":
        _, c, R, d = pose
        up = -np.asarray(d, dtype=float)
        up /= max(float(np.linalg.norm(up)), 1e-12)
        center = np.asarray(c, dtype=float)
        return [
            _sphere_tool_mesh(center, float(R), (82, 132, 100)),
            _cylinder_tool_mesh(
                center + up * float(R),
                up,
                max(1.0, 0.45 * float(R)),
                55.0,
                (132, 88, 52),
            ),
        ]

    _, px, py, tx, ty, hw, dd = pose
    loop_points, tip, axis, length = loop_tool_points(px, py, tx, ty, hw, dd, top)
    tip = np.asarray(tip, dtype=float)
    axis = np.asarray(axis, dtype=float)
    ferrule_start = tip + axis * length
    loop_mesh = _tube_tool_mesh(
        loop_points, LOOP_WIRE_RADIUS, (176, 184, 188)
    )
    return [
        loop_mesh,
        _cylinder_tool_mesh(ferrule_start, axis, 1.6, 14.0, (150, 158, 162)),
        _cylinder_tool_mesh(
            ferrule_start + axis * 14.0, axis, 2.8, 55.0, (132, 88, 52)
        ),
    ]


def _build_course_tool_solids(result, spacing=3.0, build_breps=False):
    """Build paths, stamp points, and optionally Brep substrate + swept tool solids."""
    P = result["P"]
    imp = result["imp"]
    legs = result["legs"]
    top = float(P["thick"])
    size = float(P["size"])

    pts = [rg.Point3d(float(q["pos"][0]), float(q["pos"][1]), top) for q in imp]
    paths = []
    for k in range(len(legs)):
        l_pts, _ = legs[k]
        paths.append(
            rg.PolylineCurve([rg.Point3d(float(p[0]), float(p[1]), top) for p in l_pts])
        )

    if not build_breps:
        return None, [], paths, pts

    substrate = rg.Brep.CreateFromBox(
        rg.BoundingBox(0.0, 0.0, 0.0, size, size, top)
    )

    imp_breps = []
    for q in imp:
        c1 = rg.Point3d(float(q["c_end"][0]), float(q["c_end"][1]), float(q["c_end"][2]))
        if q["travel"] > 1e-4:
            d = q["d"]
            c0 = rg.Point3d(
                c1.X - float(d[0]) * float(q["travel"]),
                c1.Y - float(d[1]) * float(q["travel"]),
                c1.Z - float(d[2]) * float(q["travel"]),
            )
            rail = rg.LineCurve(c0, c1)
            pipe = rg.Brep.CreatePipe(
                rail, float(q["R"]), False, rg.PipeCapMode.Round, True, 0.01, 0.01
            )
            imp_breps.append(pipe[0] if pipe else rg.Sphere(c1, float(q["R"])).ToBrep())
        else:
            imp_breps.append(rg.Sphere(c1, float(q["R"])).ToBrep())

    leg_breps = []
    sp = max(0.8, float(spacing))
    for k in range(len(legs)):
        samples = leg_samples(P, legs, k)
        stp = max(1, int(round(sp / (0.8 * float(P["res"])))))
        idx = list(range(0, len(samples), stp))
        if idx[-1] != len(samples) - 1:
            idx.append(len(samples) - 1)
        secs = []
        for i in idx:
            px, py, tx, ty, hw, dd, _ = samples[i]
            nx, ny = -ty, tx
            pp = [
                rg.Point3d(px + v * nx, py + v * ny, z)
                for (v, z) in u_profile(hw, dd, top)
            ]
            pp.append(pp[0])
            secs.append(rg.PolylineCurve(pp))
        loft = rg.Brep.CreateFromLoft(
            secs, rg.Point3d.Unset, rg.Point3d.Unset, rg.LoftType.Normal, False
        )
        if loft:
            b = loft[0]
            capped = b.CapPlanarHoles(0.01)
            leg_breps.append(capped if capped else b)

    tools = []
    for kind, k in event_list(len(imp)):
        if kind == "imp" and k < len(imp_breps):
            tools.append(imp_breps[k])
        elif kind == "leg" and k < len(leg_breps):
            tools.append(leg_breps[k])

    return substrate, tools, paths, pts


# ============================================== SINGLE GH ENTRY POINT
def simulate_clay_snake(
    grid_size=10,
    seed=7,
    depth_inc=0.5,
    stamp_angle=15.0,
    plasticity=0.5,
    t=0.5,
    show_tool=True,
    res=0.30,
    build_breps=False,
):
    """
    Single Grasshopper entry point: builds clay relief mesh, wooden frame,
    active pulled tool / tilted stamp, paths, stamp points, Head/Tail, and
    optional Brep tool solids.

    Returns a 10-tuple:
        (clay, frame, tool, substrate, tools, paths, pts, head_pt, tail_pt, status)
    """
    if not _HAS_RHINO:
        raise RuntimeError(
            "simulate_clay_snake requires Rhino.Geometry (run inside Rhino/Grasshopper, "
            "or call build() / mesh_data() for headless numpy testing)."
        )

    try:
        P = dict(
            res=0.30 if res is None else max(0.15, float(res)),
            grid_size=10 if grid_size is None else int(round(float(grid_size))),
            depth_inc=0.5 if depth_inc is None else max(0.0, float(depth_inc)),
            stamp_angle=15.0 if stamp_angle is None else max(0.0, min(70.0, float(stamp_angle))),
            plasticity=0.5 if plasticity is None else max(0.0, min(1.0, float(plasticity))),
            seed=7 if seed is None else int(round(float(seed))),
        )
        prog = 0.5 if t is None else t
        show_t = True if show_tool is None else bool(show_tool)
        mk_breps = False if build_breps is None else bool(build_breps)

        result = build(P, prog)

        verts, quads, cols = mesh_data(result, stride=2, smooth=0.35)
        clay = _to_rhino_mesh(verts, quads, cols)

        fv, fq, fc = frame_mesh_data(result["P"])
        frame = _to_rhino_mesh(fv, fq, fc)

        tool = _build_active_tool_meshes(result) if show_t else []
        substrate, tools, paths, pts = _build_course_tool_solids(
            result, spacing=3.0, build_breps=mk_breps
        )

        top = float(result["P"]["thick"])
        head_pt = rg.Point3d(float(result["head"][0]), float(result["head"][1]), top)
        tail_pt = rg.Point3d(float(result["tail"][0]), float(result["tail"][1]), top)

        status = "%s\n%s  valid=%s  %s" % (
            VERSION, result["stage"], clay.IsValid, stats(result)
        )
        if result["progress_hint"]:
            status += "\n" + result["progress_hint"]
        return clay, frame, tool, substrate, tools, paths, pts, head_pt, tail_pt, status
    except Exception:
        return None, None, [], None, [], [], [], None, None, traceback.format_exc()