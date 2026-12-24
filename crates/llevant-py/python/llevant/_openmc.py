"""Read OpenMC geometry XML through Llevant’s MCNP input parser."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Optional, Union
from xml.etree import ElementTree

from ._llevant import LlevantError, Model, from_text


def _numbers(value: Optional[str], what: str) -> list[float]:
    if value is None:
        raise LlevantError(f"OpenMC XML: missing {what}")
    try:
        values = [float(item) for item in value.replace(",", " ").split()]
    except ValueError as exc:
        raise LlevantError(f"OpenMC XML: invalid {what}: {value!r}") from exc
    if not values or not all(math.isfinite(item) for item in values):
        raise LlevantError(f"OpenMC XML: invalid {what}: {value!r}")
    return values


def _format(values: list[float]) -> str:
    return " ".join(format(value, ".16g") for value in values)


def _gq(surface_id: int, coefficients: list[float]) -> str:
    return f"{surface_id} gq {_format(coefficients)}"


def _surface_card(element: ElementTree.Element) -> str:
    surface_id = int(element.attrib["id"])
    kind = element.attrib.get("type", "")
    values = _numbers(element.get("coeffs"), f"coefficients for surface {surface_id}")

    axis_plane = {"x-plane": "px", "y-plane": "py", "z-plane": "pz"}
    if kind in axis_plane:
        if len(values) != 1:
            raise LlevantError(
                f"OpenMC XML: {kind} surface {surface_id} needs one coefficient"
            )
        return f"{surface_id} {axis_plane[kind]} {_format(values)}"
    if kind == "plane":
        if len(values) != 4:
            raise LlevantError(
                f"OpenMC XML: plane surface {surface_id} needs four coefficients"
            )
        return f"{surface_id} p {_format(values)}"

    if kind in {"x-cylinder", "y-cylinder", "z-cylinder"}:
        if len(values) != 3:
            raise LlevantError(
                f"OpenMC XML: {kind} surface {surface_id} needs three coefficients"
            )
        a, b, radius = values
        if kind == "x-cylinder":
            coeffs = [
                0.0, 1.0, 1.0, 0.0, 0.0, 0.0, 0.0, -2 * a, -2 * b,
                a * a + b * b - radius * radius,
            ]
        elif kind == "y-cylinder":
            coeffs = [
                1.0, 0.0, 1.0, 0.0, 0.0, 0.0, -2 * a, 0.0, -2 * b,
                a * a + b * b - radius * radius,
            ]
        else:
            coeffs = [
                1.0, 1.0, 0.0, 0.0, 0.0, 0.0, -2 * a, -2 * b, 0.0,
                a * a + b * b - radius * radius,
            ]
        return _gq(surface_id, coeffs)

    if kind == "sphere":
        if len(values) != 4:
            raise LlevantError(
                f"OpenMC XML: sphere surface {surface_id} needs four coefficients"
            )
        x0, y0, z0, radius = values
        return _gq(
            surface_id,
            [
                1.0,
                1.0,
                1.0,
                0.0,
                0.0,
                0.0,
                -2 * x0,
                -2 * y0,
                -2 * z0,
                x0 * x0 + y0 * y0 + z0 * z0 - radius * radius,
            ],
        )

    if kind in {"x-cone", "y-cone", "z-cone"}:
        if len(values) != 4:
            raise LlevantError(
                f"OpenMC XML: {kind} surface {surface_id} needs four coefficients"
            )
        x0, y0, z0, r2 = values
        if kind == "x-cone":
            coeffs = [
                -r2,
                1.0,
                1.0,
                0.0,
                0.0,
                0.0,
                2 * x0 * r2,
                -2 * y0,
                -2 * z0,
                y0 * y0 + z0 * z0 - r2 * x0 * x0,
            ]
        elif kind == "y-cone":
            coeffs = [
                1.0,
                -r2,
                1.0,
                0.0,
                0.0,
                0.0,
                -2 * x0,
                2 * y0 * r2,
                -2 * z0,
                x0 * x0 + z0 * z0 - r2 * y0 * y0,
            ]
        else:
            coeffs = [
                1.0,
                1.0,
                -r2,
                0.0,
                0.0,
                0.0,
                -2 * x0,
                -2 * y0,
                2 * z0 * r2,
                x0 * x0 + y0 * y0 - r2 * z0 * z0,
            ]
        return _gq(surface_id, coeffs)

    if kind in {"quadric", "cylinder", "cone"}:
        if len(values) != 10:
            raise LlevantError(
                f"OpenMC XML: {kind} surface {surface_id} needs ten coefficients"
            )
        return _gq(surface_id, values)

    torus = {"x-torus": "tx", "y-torus": "ty", "z-torus": "tz"}
    if kind in torus:
        if len(values) != 6:
            raise LlevantError(
                f"OpenMC XML: {kind} surface {surface_id} needs six coefficients"
            )
        return f"{surface_id} {torus[kind]} {_format(values)}"

    raise LlevantError(
        f"OpenMC XML: surface {surface_id} uses unsupported type {kind!r}"
    )


def _read_material_data(
    path: Optional[Path],
) -> tuple[dict[int, float], dict[int, str]]:
    if path is None:
        return {}, {}
    try:
        root = ElementTree.parse(path).getroot()
    except (OSError, ElementTree.ParseError) as exc:
        raise LlevantError(
            f"OpenMC XML: could not read materials file {path}: {exc}"
        ) from exc
    if root.tag != "materials":
        raise LlevantError(f"OpenMC XML: expected a materials root in {path}")

    densities: dict[int, float] = {}
    names: dict[int, str] = {}
    for material in root.findall("material"):
        try:
            material_id = int(material.attrib["id"])
        except (KeyError, ValueError) as exc:
            raise LlevantError(f"OpenMC XML: invalid material id in {path}") from exc
        name = " ".join(material.get("name", "").split())
        if name:
            names[material_id] = name

        density = material.find("density")
        if density is None or density.get("value") is None:
            continue
        try:
            value = float(density.get("value", ""))
        except ValueError as exc:
            raise LlevantError(
                f"OpenMC XML: invalid material density in {path}"
            ) from exc
        units = density.get("units", "g/cm3").lower()
        if units in {"g/cm3", "g/cc"}:
            value = -value
        elif units == "kg/m3":
            value = -value / 1000.0
        elif units in {"atom/b-cm", "atom/barn-cm", "sum"}:
            pass
        elif units == "atom/cm3":
            value *= 1e-24
        else:
            raise LlevantError(
                f"OpenMC XML: material {material_id} uses unsupported density units "
                f"{units!r}"
            )
        densities[material_id] = value
    return densities, names


def _material_looks_from_materials(path: Optional[Path]) -> dict[int, str]:
    """Material colour specs from OpenMC's materials.xml RGB attributes."""
    if path is None:
        return {}
    try:
        root = ElementTree.parse(path).getroot()
    except (OSError, ElementTree.ParseError) as exc:
        raise LlevantError(
            f"OpenMC XML: could not read materials file {path}: {exc}"
        ) from exc
    if root.tag != "materials":
        raise LlevantError(f"OpenMC XML: expected a materials root in {path}")

    looks: dict[int, str] = {}
    for material in root.findall("material"):
        rgb_text = material.get("color")
        if rgb_text is None:
            continue
        try:
            material_id = int(material.attrib["id"])
            rgb = [int(value) for value in rgb_text.replace(",", " ").split()]
        except (KeyError, ValueError) as exc:
            raise LlevantError(
                f"OpenMC XML: invalid material RGB color in {path}"
            ) from exc
        if len(rgb) != 3 or any(value < 0 or value > 255 for value in rgb):
            raise LlevantError(
                f"OpenMC XML: invalid RGB for material {material_id} in {path}; "
                "expected three integers from 0 to 255"
            )
        looks[material_id] = f"colour=#{rgb[0]:02x}{rgb[1]:02x}{rgb[2]:02x}"
    return looks


def _material_looks_from_plots(path: Optional[Path]) -> dict[int, str]:
    """Material colour specs from OpenMC's material-coloured plots."""
    if path is None:
        return {}
    try:
        root = ElementTree.parse(path).getroot()
    except (OSError, ElementTree.ParseError) as exc:
        raise LlevantError(
            f"OpenMC XML: could not read plots file {path}: {exc}"
        ) from exc
    if root.tag != "plots":
        raise LlevantError(f"OpenMC XML: expected a plots root in {path}")

    looks: dict[int, str] = {}
    for plot in root.findall("plot"):
        if plot.get("color_by", "cell").lower() != "material":
            continue
        for color in plot.findall("color"):
            try:
                material_id = int(color.attrib["id"])
            except (KeyError, ValueError) as exc:
                raise LlevantError(
                    f"OpenMC XML: invalid material color id in {path}"
                ) from exc
            rgb_text = color.get("rgb")
            if rgb_text is None:
                rgb_element = color.find("rgb")
                rgb_text = None if rgb_element is None else rgb_element.text
            try:
                rgb = [int(value) for value in (rgb_text or "").split()]
            except ValueError as exc:
                raise LlevantError(
                    f"OpenMC XML: invalid RGB for material {material_id} in {path}"
                ) from exc
            if len(rgb) not in {3, 4} or any(
                value < 0 or value > 255 for value in rgb
            ):
                raise LlevantError(
                    f"OpenMC XML: invalid RGB for material {material_id} in {path}"
                )
            red, green, blue = rgb[:3]
            # A Llevant view has one colour per material. When plots specify
            # different colours, keep the first material-coloured plot's value.
            looks.setdefault(material_id, f"colour=#{red:02x}{green:02x}{blue:02x}")
    return looks


def _parse_region(value: str, cell_id: int):
    """Parse OpenMC's Boolean region syntax and push complements to surfaces."""
    import re

    tokens = re.findall(r"\s*(~|[()|&]|[+-]?\d+)", value)
    if "".join(tokens) != re.sub(r"\s+", "", value):
        raise LlevantError(f"OpenMC XML: invalid region in cell {cell_id}: {value!r}")
    position = 0

    def peek() -> Optional[str]:
        return tokens[position] if position < len(tokens) else None

    def take() -> str:
        nonlocal position
        token = peek()
        if token is None:
            raise LlevantError(
                f"OpenMC XML: incomplete region in cell {cell_id}: {value!r}"
            )
        position += 1
        return token

    def primary():
        token = take()
        if token == "~":
            return ("not", primary())
        if token == "(":
            node = union()
            if take() != ")":
                raise LlevantError(
                    f"OpenMC XML: unmatched '(' in region of cell {cell_id}"
                )
            return node
        if token in {")", "|", "&"}:
            raise LlevantError(
                f"OpenMC XML: unexpected {token!r} in region of cell {cell_id}"
            )
        return ("surface", int(token))

    def intersection():
        nodes = []
        while peek() is not None and peek() not in {")", "|"
        }:
            if peek() == "&":
                take()
                if peek() is None or peek() in {")", "|", "&"
                }:
                    raise LlevantError(
                        f"OpenMC XML: incomplete intersection in cell {cell_id}"
                    )
            nodes.append(primary())
        if not nodes:
            raise LlevantError(
                f"OpenMC XML: empty intersection in region of cell {cell_id}"
            )
        node = nodes[0]
        for item in nodes[1:]:
            node = ("and", node, item)
        return node

    def union():
        nodes = [intersection()]
        while peek() == "|":
            take()
            nodes.append(intersection())
        node = nodes[0]
        for item in nodes[1:]:
            node = ("or", node, item)
        return node

    if not tokens:
        return None
    node = union()
    if position != len(tokens):
        raise LlevantError(
            f"OpenMC XML: unexpected {peek()!r} in region of cell {cell_id}"
        )

    def push_not(expr):
        if expr[0] == "surface":
            return ("surface", -expr[1])
        if expr[0] == "not":
            return expr[1]
        operator = "or" if expr[0] == "and" else "and"
        return (operator, push_not(expr[1]), push_not(expr[2]))

    def simplify(expr):
        if expr[0] == "not":
            return push_not(simplify(expr[1]))
        if expr[0] == "surface":
            return expr
        return (expr[0], simplify(expr[1]), simplify(expr[2]))

    return simplify(node)


def _format_region(node) -> str:
    if node is None:
        return ""
    operator = node[0]
    if operator == "surface":
        return str(node[1])
    left = _format_region(node[1])
    right = _format_region(node[2])
    if operator == "and":
        if node[1][0] == "or":
            left = f"({left})"
        if node[2][0] == "or":
            right = f"({right})"
        return f"{left} {right}"
    if operator == "or":
        if node[1][0] == "and":
            left = f"({left})"
        if node[2][0] == "and":
            right = f"({right})"
        return f"{left}:{right}"
    raise AssertionError(f"unknown region node {operator!r}")


def _region(value: str, cell_id: int) -> str:
    return _format_region(_parse_region(value, cell_id))


def _check_skip_flags(element: ElementTree.Element, what: str) -> None:
    """Read optional OpenMC optimization flags; absent legacy flags mean false."""
    names = (
        "skip_parent_boundary_checks",
        "skip_ancestor_boundary_checks",
        "outer_skip_parent_boundary_checks",
        "outer_skip_ancestor_boundary_checks",
    )
    for name in names:
        value = element.get(name)
        if value is not None and value.lower() not in {"0", "1", "false", "true"}:
            raise LlevantError(
                f"OpenMC XML: invalid {name} value {value!r} on {what}"
            )
    # Llevant checks every ancestor boundary, so these OpenMC performance hints
    # do not change the geometry. Older XML omitted false-valued attributes.


def _child_values(
    element: ElementTree.Element, tag: str, cast, what: str, *, required: bool = True
):
    child = element.find(tag)
    if child is None or child.text is None:
        if required:
            raise LlevantError(f"OpenMC XML: {what} is missing {tag}")
        return None
    try:
        values = [cast(value) for value in child.text.replace(",", " ").split()]
    except ValueError as exc:
        raise LlevantError(f"OpenMC XML: invalid {tag} in {what}") from exc
    if cast is float and not all(math.isfinite(value) for value in values):
        raise LlevantError(f"OpenMC XML: invalid {tag} in {what}")
    return values


def _int_values(text: Optional[str], what: str) -> list[int]:
    if text is None:
        raise LlevantError(f"OpenMC XML: {what} is missing")
    try:
        return [int(value) for value in text.replace(",", " ").split()]
    except ValueError as exc:
        raise LlevantError(f"OpenMC XML: invalid {what}") from exc


def _plane_card(surface_id: int, normal: tuple[float, float, float], offset: float) -> str:
    return f"{surface_id} p {_format([*normal, offset])}"


def _cylinder_card(surface_id: int, x: float, y: float, radius: float) -> str:
    if radius <= 0 or not math.isfinite(radius):
        raise LlevantError("OpenMC XML: cylindrical lattice radii must be positive")
    return _gq(
        surface_id,
        [1.0, 1.0, 0.0, 0.0, 0.0, 0.0, -2 * x, -2 * y, 0.0,
         x * x + y * y - radius * radius],
    )


def _not_region(node):
    if node is None:
        return None
    if node[0] == "surface":
        return ("surface", -node[1])
    operator = "or" if node[0] == "and" else "and"
    return (operator, _not_region(node[1]), _not_region(node[2]))


def _joined(operator: str, regions: list):
    if not regions:
        return None

    def join(start: int, end: int):
        if end - start == 1:
            return regions[start]
        middle = (start + end) // 2
        return (operator, join(start, middle), join(middle, end))

    return join(0, len(regions))


def _transform_values(cell: ElementTree.Element, name: str, cell_id: int) -> Optional[list[float]]:
    value = cell.get(name)
    if value is None:
        child = cell.find(name)
        value = None if child is None else child.text
    if value is None:
        return None
    try:
        values = [float(item) for item in value.replace(",", " ").split()]
    except ValueError as exc:
        raise LlevantError(f"OpenMC XML: invalid {name} in cell {cell_id}") from exc
    if not all(math.isfinite(item) for item in values):
        raise LlevantError(f"OpenMC XML: invalid {name} in cell {cell_id}")
    return values


def _cell_transform(cell: ElementTree.Element, cell_id: int) -> str:
    """MCNP inline fill transform mapping a filled universe into its parent."""
    translation = _transform_values(cell, "translation", cell_id)
    rotation_values = _transform_values(cell, "rotation", cell_id)
    if translation is not None and len(translation) != 3:
        raise LlevantError(
            f"OpenMC XML: translation in cell {cell_id} needs three coordinates"
        )
    if translation is None:
        translation = [0.0, 0.0, 0.0]

    identity = [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]
    if rotation_values is None:
        parent_to_local = identity
    elif len(rotation_values) == 9:
        parent_to_local = [rotation_values[0:3], rotation_values[3:6], rotation_values[6:9]]
    elif len(rotation_values) == 3:
        # Same Euler convention as OpenMC Cell.rotation_matrix.
        phi, theta, psi = [-math.radians(value) for value in rotation_values]
        c3, s3 = math.cos(phi), math.sin(phi)
        c2, s2 = math.cos(theta), math.sin(theta)
        c1, s1 = math.cos(psi), math.sin(psi)
        parent_to_local = [
            [c1*c2, c1*s2*s3-c3*s1, s1*s3+c1*c3*s2],
            [c2*s1, c1*c3+s1*s2*s3, c3*s1*s2-c1*s3],
            [-s2, c2*s3, c2*c3],
        ]
    else:
        raise LlevantError(
            f"OpenMC XML: rotation in cell {cell_id} needs three angles or nine values"
        )
    if not all(math.isfinite(value) for row in parent_to_local for value in row):
        raise LlevantError(f"OpenMC XML: invalid rotation in cell {cell_id}")

    # OpenMC maps parent points to the fill with R * (p - translation).
    # MCNP's inline transform maps fill-local coordinates back to the parent.
    local_to_parent = [
        [parent_to_local[j][i] for j in range(3)] for i in range(3)
    ]
    # MCNP lists the auxiliary axes as columns (xx', yx', zx', xy', ...),
    # while OpenMC's serialized rotation matrix is row-major. Keep the
    # local-to-parent matrix but write it column-major for MCNP's TRCL/FILL.
    matrix = [
        local_to_parent[row][column]
        for column in range(3)
        for row in range(3)
    ]
    if rotation_values is None and translation == [0.0, 0.0, 0.0]:
        return ""
    return f" ({_format([*translation, *matrix])})"


def _translation_transform(center: tuple[float, float, float]) -> str:
    return f" ({_format([*center, 1, 0, 0, 0, 1, 0, 0, 0, 1])})"


def _read_rectangular_lattice(element: ElementTree.Element, lattice_id: int) -> dict:
    what = f"lattice {lattice_id}"
    _check_skip_flags(element, what)
    dimensions = _child_values(element, "dimension", int, what)
    pitch = _child_values(element, "pitch", float, what)
    lower_left = _child_values(element, "lower_left", float, what)
    universes = _int_values(
        element.findtext("universes"), f"universe array in lattice {lattice_id}"
    )
    z_edges = _child_values(element, "z_edges", float, what, required=False)
    outer_text = element.findtext("outer")
    outer = None if outer_text is None else int(outer_text)

    axial_only = len(dimensions) == 3 and dimensions[0:2] == [0, 0]
    if axial_only:
        count = dimensions[2]
        if len(pitch) != 3 or len(lower_left) != 3 or count < 1:
            raise LlevantError(
                f"OpenMC XML: axial lattice {lattice_id} needs dimension 0 0 N and three coordinates"
            )
        if len(universes) != count:
            raise LlevantError(
                f"OpenMC XML: axial lattice {lattice_id} has {len(universes)} universes, expected {count}"
            )
        if (not all(math.isfinite(value) for value in pitch + lower_left)
                or pitch[2] <= 0):
            raise LlevantError(f"OpenMC XML: axial lattice {lattice_id} has invalid coordinates")
        if z_edges is not None and (
            len(z_edges) != count + 1
            or any(b <= a for a, b in zip(z_edges, z_edges[1:]))
        ):
            raise LlevantError(
                f"OpenMC XML: z_edges in lattice {lattice_id} must have N+1 increasing values"
            )
        return {
            "kind": "axial", "n": count, "pitch": pitch[2],
            "z0": lower_left[2], "z_edges": z_edges, "universes": universes,
            "outer": outer,
        }

    if len(dimensions) not in (2, 3) or len(pitch) != len(dimensions):
        raise LlevantError(
            f"OpenMC XML: lattice {lattice_id} must have two or three consistent dimensions"
        )
    if (len(lower_left) != len(dimensions) or any(size < 1 for size in dimensions)
            or not all(math.isfinite(value) for value in lower_left)):
        raise LlevantError(f"OpenMC XML: lattice {lattice_id} has invalid dimensions")
    if any(not math.isfinite(step) or step <= 0 for step in pitch):
        raise LlevantError(f"OpenMC XML: lattice {lattice_id} needs positive pitch")
    nx, ny = dimensions[:2]
    nz = dimensions[2] if len(dimensions) == 3 else 1
    if len(universes) != nx * ny * nz:
        raise LlevantError(
            f"OpenMC XML: lattice {lattice_id} has {len(universes)} universe entries, expected {nx * ny * nz}"
        )
    if z_edges is not None and (
        len(dimensions) != 3 or len(z_edges) != nz + 1
        or any(b <= a for a, b in zip(z_edges, z_edges[1:]))
    ):
        raise LlevantError(
            f"OpenMC XML: z_edges in lattice {lattice_id} need a three-dimensional lattice and N+1 increasing values"
        )
    return {
        "kind": "rect", "nx": nx, "ny": ny, "nz": nz,
        "pitch": pitch, "lower_left": lower_left, "z_edges": z_edges,
        "universes": universes, "outer": outer,
    }


def _hex_xml_order(n_rings: int, n_axial: int, orientation: str) -> list[tuple[int, int, int]]:
    """Coordinate order used by OpenMC HexLattice's XML universe array."""
    coords: list[tuple[int, int, int]] = []

    def valid(i: int, a: int) -> bool:
        return max(abs(i), abs(a), abs(-i-a)) < n_rings

    for z in range(n_axial):
        if orientation == "y":
            i, a = 0, n_rings - 1
            while True:
                coords.append((i, a, z))
                i += 2
                a -= 1
                if not valid(i, a):
                    a += i - 1
                    i = 1 - i
                    if not valid(i, a):
                        i += 2
                        a -= 1
                        if not valid(i, a):
                            break
        else:
            a, j = 1 - n_rings, n_rings - 1
            while True:
                coords.append((a, j, z))
                a += 1
                if not valid(a, j):
                    a = 1 - n_rings
                    j -= 1
                    if j == -n_rings:
                        break
                    while not valid(a, j):
                        a += 1
    return coords


def _read_hex_lattice(element: ElementTree.Element, lattice_id: int) -> dict:
    what = f"hexagonal lattice {lattice_id}"
    _check_skip_flags(element, what)
    try:
        n_rings = int(element.attrib["n_rings"])
    except (KeyError, ValueError) as exc:
        raise LlevantError(f"OpenMC XML: invalid n_rings in lattice {lattice_id}") from exc
    center = _child_values(element, "center", float, what)
    pitch = _child_values(element, "pitch", float, what)
    values = _int_values(element.findtext("universes"), f"universe array in lattice {lattice_id}")
    orientation = element.get("orientation", "y")
    axial = len(center) == 3 or len(pitch) == 2
    try:
        n_axial = int(element.get("n_axial", "1")) if axial else 1
    except ValueError as exc:
        raise LlevantError(f"OpenMC XML: invalid n_axial in lattice {lattice_id}") from exc
    expected_rings = 1 + 3 * n_rings * (n_rings - 1)
    if n_rings < 1 or orientation not in {"x", "y"}:
        raise LlevantError(f"OpenMC XML: invalid ring count or orientation in lattice {lattice_id}")
    if len(values) != expected_rings * n_axial:
        raise LlevantError(
            f"OpenMC XML: hexagonal lattice {lattice_id} has {len(values)} universes, expected {expected_rings * n_axial}"
        )
    if len(center) != (3 if axial else 2) or len(pitch) != (2 if axial else 1):
        raise LlevantError(f"OpenMC XML: inconsistent center or pitch in lattice {lattice_id}")
    if any(value <= 0 for value in pitch) or not all(math.isfinite(v) for v in center):
        raise LlevantError(f"OpenMC XML: invalid center or pitch in lattice {lattice_id}")
    coords = _hex_xml_order(n_rings, n_axial, orientation)
    outer_text = element.findtext("outer")
    return {
        "n_rings": n_rings, "n_axial": n_axial if axial else None,
        "center": center, "pitch": pitch, "orientation": orientation,
        "entries": dict(zip(coords, values)),
        "outer": None if outer_text is None else int(outer_text),
    }


def _read_cylindrical_lattice(element: ElementTree.Element, lattice_id: int) -> dict:
    what = f"cylindrical lattice {lattice_id}"
    _check_skip_flags(element, what)
    center = _child_values(element, "center", float, what)
    radial = _child_values(element, "radial_edges", float, what)
    z_edges = _child_values(element, "z_edges", float, what, required=False)
    phi_edges = _child_values(element, "phi_edges", float, what, required=False)
    sector_counts = _child_values(element, "sector_counts", int, what, required=False)
    offsets = _child_values(element, "azimuthal_offsets", float, what, required=False)
    values = _int_values(element.findtext("universes"), f"universe array in lattice {lattice_id}")
    tile_lattices = _child_values(element, "tile_lattices", int, what, required=False)
    if len(center) != 2 or len(radial) < 2 or any(b <= a for a, b in zip(radial, radial[1:])):
        raise LlevantError(f"OpenMC XML: invalid center or radial edges in lattice {lattice_id}")
    if any(radius < 0 or not math.isfinite(radius) for radius in radial):
        raise LlevantError(f"OpenMC XML: invalid radial edges in lattice {lattice_id}")
    if phi_edges is not None:
        if len(phi_edges) < 2 or any(b <= a for a, b in zip(phi_edges, phi_edges[1:])):
            raise LlevantError(f"OpenMC XML: invalid phi_edges in lattice {lattice_id}")
        if not math.isclose(phi_edges[-1] - phi_edges[0], 2 * math.pi, abs_tol=1e-8):
            raise LlevantError(f"OpenMC XML: phi_edges in lattice {lattice_id} must span 2 pi")
        counts = [len(phi_edges) - 1] * (len(radial) - 1)
        ring_offsets = [phi_edges[0]] * len(counts)
    else:
        if sector_counts is None or offsets is None or len(sector_counts) != len(radial)-1 or len(offsets) != len(sector_counts):
            raise LlevantError(f"OpenMC XML: missing sector layout in lattice {lattice_id}")
        if any(count < 1 for count in sector_counts):
            raise LlevantError(f"OpenMC XML: sector counts in lattice {lattice_id} must be positive")
        counts, ring_offsets = sector_counts, offsets
    nz = 1 if z_edges is None else len(z_edges) - 1
    if z_edges is not None and (len(z_edges) < 2 or any(b <= a for a, b in zip(z_edges, z_edges[1:]))):
        raise LlevantError(f"OpenMC XML: invalid z_edges in lattice {lattice_id}")
    expected = nz * sum(counts)
    if len(values) != expected:
        raise LlevantError(
            f"OpenMC XML: cylindrical lattice {lattice_id} has {len(values)} universes, expected {expected}"
        )
    if tile_lattices is not None and len(tile_lattices) != expected:
        raise LlevantError(f"OpenMC XML: tile_lattices in lattice {lattice_id} has the wrong length")
    entries = []
    offset = 0
    for iz in range(nz):
        for ir, count in enumerate(counts):
            for iphi in range(count):
                if phi_edges is None:
                    width = 2 * math.pi / count
                    p0 = ring_offsets[ir] + iphi * width
                    p1 = p0 + width
                else:
                    p0, p1 = phi_edges[iphi], phi_edges[iphi + 1]
                fill = values[offset]
                child_lattice = -1 if tile_lattices is None else tile_lattices[offset]
                entries.append((iz, ir, iphi, p0, p1, fill, child_lattice))
                offset += 1
    outer_text = element.findtext("outer")
    return {
        "center": center, "radial": radial, "z_edges": z_edges,
        "entries": entries, "localize": element.get("localize_fills", "true").lower() != "false",
        "outer": None if outer_text is None else int(outer_text),
    }


def _read_geometry(path: Path) -> tuple[ElementTree.Element, list[ElementTree.Element]]:
    try:
        root = ElementTree.parse(path).getroot()
    except (OSError, ElementTree.ParseError) as exc:
        raise LlevantError(
            f"OpenMC XML: could not read geometry file {path}: {exc}"
        ) from exc
    if root.tag != "geometry":
        raise LlevantError(f"OpenMC XML: expected a geometry root in {path}")
    return root, root.findall("cell")


def _openmc_xml_to_mcnp(geometry_path: Path, materials_path: Optional[Path]) -> str:
    root, cells = _read_geometry(geometry_path)
    densities, material_names = _read_material_data(materials_path)
    surface_elements = root.findall("surface")
    surfaces = {int(surface.attrib["id"]): _surface_card(surface) for surface in surface_elements}
    aliases = {
        int(alias.attrib["id"]): int(alias.attrib["target_id"])
        for alias in root.findall("surface_alias")
    }
    for alias_id in aliases:
        if alias_id in surfaces:
            raise LlevantError(f"OpenMC XML: surface alias {alias_id} duplicates a surface id")
        target_id = aliases[alias_id]
        seen = {alias_id}
        while target_id in aliases:
            if target_id in seen:
                raise LlevantError(f"OpenMC XML: cyclic surface alias at {alias_id}")
            seen.add(target_id)
            target_id = aliases[target_id]
        if target_id not in surfaces:
            raise LlevantError(
                f"OpenMC XML: surface alias {alias_id} targets missing surface {target_id}"
            )
        surfaces[alias_id] = str(alias_id) + surfaces[target_id][len(str(target_id)):]

    cells_by_id = {int(cell.attrib["id"]): cell for cell in cells}
    rect_elements = {int(item.attrib["id"]): item for item in root.findall("lattice")}
    hex_elements = {int(item.attrib["id"]): item for item in root.findall("hex_lattice")}
    cyl_elements = {int(item.attrib["id"]): item for item in root.findall("cylindrical_lattice")}
    lattice_elements = {**rect_elements, **hex_elements, **cyl_elements}
    lattice_ids = set(lattice_elements)
    universe_ids = {0} | {int(cell.get("universe", "0")) for cell in cells}
    fill_universe_ids = set()
    for cell in cells:
        _check_skip_flags(cell, f"cell {cell.get('id', '?')}")
        value = cell.get("fill")
        if value is not None:
            try:
                fill_id = int(value)
            except ValueError:
                continue
            if fill_id not in lattice_ids:
                fill_universe_ids.add(fill_id)
    rect_records = {lid: _read_rectangular_lattice(el, lid) for lid, el in rect_elements.items()}
    hex_records = {lid: _read_hex_lattice(el, lid) for lid, el in hex_elements.items()}
    cyl_records = {lid: _read_cylindrical_lattice(el, lid) for lid, el in cyl_elements.items()}
    referenced_universes = set()
    for record in rect_records.values():
        referenced_universes.update(record["universes"])
        if record["outer"] is not None:
            referenced_universes.add(record["outer"])
    for record in hex_records.values():
        referenced_universes.update(record["entries"].values())
        if record["outer"] is not None:
            referenced_universes.add(record["outer"])
    for record in cyl_records.values():
        referenced_universes.update(fill for _, _, _, _, _, fill, child in record["entries"] if child == -1)
        referenced_universes.update(child for _, _, _, _, _, fill, child in record["entries"] if child != -1)
        if record["outer"] is not None:
            referenced_universes.add(record["outer"])
    missing = (referenced_universes | fill_universe_ids) - universe_ids - lattice_ids
    if missing:
        raise LlevantError(
            "OpenMC XML: fills reference undefined universes or lattices: "
            + ", ".join(str(value) for value in sorted(missing))
        )

    next_cell = max(cells_by_id, default=0) + 1
    next_surface = max(surfaces, default=0) + 1
    next_universe = max(universe_ids | fill_universe_ids | lattice_ids, default=0) + 1
    lattice_universe = {lid: next_universe + index for index, lid in enumerate(sorted(lattice_ids))}
    generated_cells: list[str] = []
    generated_surfaces: list[str] = []

    def add_plane(normal: tuple[float, float, float], offset: float) -> int:
        nonlocal next_surface
        surface_id = next_surface
        next_surface += 1
        generated_surfaces.append(_plane_card(surface_id, normal, offset))
        return surface_id

    def add_cylinder(x: float, y: float, radius: float) -> int:
        nonlocal next_surface
        surface_id = next_surface
        next_surface += 1
        generated_surfaces.append(_cylinder_card(surface_id, x, y, radius))
        return surface_id

    def add_cell(universe: int, region, fill_id: int, transform: str = "") -> None:
        nonlocal next_cell
        region_text = _format_region(region)
        generated_cells.append(
            f"{next_cell} 0 {region_text} fill={fill_id}{transform} u={universe}"
        )
        next_cell += 1

    def fill_target(fill_id: int) -> int:
        return lattice_universe.get(fill_id, fill_id)

    def add_outer(universe: int, regions: list, outer: Optional[int]) -> None:
        if outer is not None:
            union = _joined("or", regions)
            add_cell(universe, _not_region(union), fill_target(outer))

    for lattice_id in sorted(rect_records):
        record = rect_records[lattice_id]
        if record["outer"] is not None and record["kind"] != "axial":
            raise LlevantError(
                f"OpenMC XML: rectangular lattice {lattice_id} has an outer universe; "
                "its out-of-range tile transforms are not supported"
            )
        universe = lattice_universe[lattice_id]
        tile_regions = []
        if record["kind"] == "axial":
            count, z_edges = record["n"], record["z_edges"]
            for iz, fill in enumerate(record["universes"]):
                low = z_edges[iz] if z_edges is not None else record["z0"] + iz * record["pitch"]
                high = z_edges[iz + 1] if z_edges is not None else low + record["pitch"]
                low_id, high_id = add_plane((0.0, 0.0, 1.0), low), add_plane((0.0, 0.0, 1.0), high)
                region = ("and", ("surface", low_id), ("surface", -high_id))
                center = (0.0, 0.0, 0.5 * (low + high))
                tile_regions.append(region)
                add_cell(universe, region, fill_target(fill), _translation_transform(center))
            if record["outer"] is not None:
                if z_edges is None:
                    low = record["z0"]
                    high = low + count * record["pitch"]
                    low_half = high_half = 0.5 * record["pitch"]
                else:
                    low, high = z_edges[0], z_edges[-1]
                    low_half = 0.5 * (z_edges[1] - z_edges[0])
                    high_half = 0.5 * (z_edges[-1] - z_edges[-2])
                low_id = add_plane((0.0, 0.0, 1.0), low)
                high_id = add_plane((0.0, 0.0, 1.0), high)
                add_cell(
                    universe,
                    ("surface", -low_id),
                    fill_target(record["outer"]),
                    _translation_transform((0.0, 0.0, low - low_half)),
                )
                add_cell(
                    universe,
                    ("surface", high_id),
                    fill_target(record["outer"]),
                    _translation_transform((0.0, 0.0, high + high_half)),
                )
        else:
            nx, ny, nz = record["nx"], record["ny"], record["nz"]
            pitch, lower = record["pitch"], record["lower_left"]
            for iz in range(nz):
                if record["z_edges"] is not None:
                    zlo, zhi = record["z_edges"][iz:iz + 2]
                elif len(pitch) == 3:
                    zlo, zhi = lower[2] + iz * pitch[2], lower[2] + (iz + 1) * pitch[2]
                else:
                    zlo = zhi = None
                for iy in range(ny):
                    ylo, yhi = lower[1] + iy * pitch[1], lower[1] + (iy + 1) * pitch[1]
                    for ix in range(nx):
                        xlo, xhi = lower[0] + ix * pitch[0], lower[0] + (ix + 1) * pitch[0]
                        faces = [
                            (add_plane((1, 0, 0), xlo), 1),
                            (add_plane((1, 0, 0), xhi), -1),
                            (add_plane((0, 1, 0), ylo), 1),
                            (add_plane((0, 1, 0), yhi), -1),
                        ]
                        region = _joined("and", [("surface", side * surface) for surface, side in faces])
                        if zlo is not None:
                            zlow, zhigh = add_plane((0, 0, 1), zlo), add_plane((0, 0, 1), zhi)
                            region = ("and", region, ("surface", zlow))
                            region = ("and", region, ("surface", -zhigh))
                        value_index = iz * nx * ny + (ny - 1 - iy) * nx + ix
                        fill = record["universes"][value_index]
                        center = (
                            0.5 * (xlo + xhi), 0.5 * (ylo + yhi),
                            0.0 if zlo is None else 0.5 * (zlo + zhi),
                        )
                        tile_regions.append(region)
                        add_cell(universe, region, fill_target(fill), _translation_transform(center))
        if record["kind"] != "axial":
            add_outer(universe, tile_regions, record["outer"])

    for lattice_id in sorted(hex_records):
        record = hex_records[lattice_id]
        if record["outer"] is not None:
            raise LlevantError(
                f"OpenMC XML: hexagonal lattice {lattice_id} has an outer universe; "
                "its out-of-range tile transforms are not supported"
            )
        universe = lattice_universe[lattice_id]
        cx, cy = record["center"][:2]
        pitch_xy = record["pitch"][0]
        base_angle = 0.0 if record["orientation"] == "x" else math.pi / 6
        tile_regions = []
        for (i, a, iz), fill in record["entries"].items():
            if record["orientation"] == "x":
                x = cx + (i + 0.5 * a) * pitch_xy
                y = cy + math.sqrt(0.75) * pitch_xy * a
            else:
                x = cx + math.sqrt(0.75) * pitch_xy * i
                y = cy + (0.5 * i + a) * pitch_xy
            z = 0.0
            if record["n_axial"] is not None:
                z = record["center"][2] + (iz + 0.5 - 0.5 * record["n_axial"]) * record["pitch"][1]
            region = None
            for side in range(6):
                angle = base_angle + side * math.pi / 3
                normal = (math.cos(angle), math.sin(angle), 0.0)
                surface_id = add_plane(normal, normal[0] * x + normal[1] * y + pitch_xy / 2)
                halfspace = ("surface", -surface_id)
                region = halfspace if region is None else ("and", region, halfspace)
            if record["n_axial"] is not None:
                zhalf = 0.5 * record["pitch"][1]
                low_id = add_plane((0, 0, 1), z - zhalf)
                high_id = add_plane((0, 0, 1), z + zhalf)
                region = ("and", region, ("surface", low_id))
                region = ("and", region, ("surface", -high_id))
            tile_regions.append(region)
            add_cell(universe, region, fill_target(fill), _translation_transform((x, y, z)))
        add_outer(universe, tile_regions, record["outer"])

    for lattice_id in sorted(cyl_records):
        record = cyl_records[lattice_id]
        universe = lattice_universe[lattice_id]
        cx, cy = record["center"]
        radial = record["radial"]
        z_edges = record["z_edges"]
        tile_regions = []
        for iz, ir, iphi, phi0, phi1, fill, child_lattice in record["entries"]:
            rlo, rhi = radial[ir], radial[ir + 1]
            parts = max(1, math.ceil((phi1 - phi0) / math.pi))
            region_parts = []
            for part in range(parts):
                start_phi = phi0 + (phi1 - phi0) * part / parts
                end_phi = phi0 + (phi1 - phi0) * (part + 1) / parts
                region = None
                if rlo > 0:
                    inner = add_cylinder(cx, cy, rlo)
                    region = ("surface", inner)
                outer = add_cylinder(cx, cy, rhi)
                outer_region = ("surface", -outer)
                region = outer_region if region is None else ("and", region, outer_region)
                if end_phi - start_phi < 2 * math.pi - 1e-10:
                    start_normal = (-math.sin(start_phi), math.cos(start_phi), 0.0)
                    end_normal = (-math.sin(end_phi), math.cos(end_phi), 0.0)
                    start_surface = add_plane(start_normal, start_normal[0] * cx + start_normal[1] * cy)
                    end_surface = add_plane(end_normal, end_normal[0] * cx + end_normal[1] * cy)
                    region = ("and", region, ("surface", start_surface))
                    region = ("and", region, ("surface", -end_surface))
                if z_edges is not None:
                    zlo, zhi = z_edges[iz:iz + 2]
                    low_id = add_plane((0, 0, 1), zlo)
                    high_id = add_plane((0, 0, 1), zhi)
                    region = ("and", region, ("surface", low_id))
                    region = ("and", region, ("surface", -high_id))
                region_parts.append(region)
            region = _joined("or", region_parts)
            tile_regions.append(region)
            target = child_lattice if child_lattice != -1 else fill
            if target == -1:
                raise LlevantError(f"OpenMC XML: cylindrical lattice {lattice_id} has an empty tile")
            if record["localize"]:
                if math.isclose(phi1 - phi0, 2 * math.pi, abs_tol=1e-10):
                    radius, phi_mid = 0.0, 0.0
                else:
                    radius, phi_mid = 0.5 * (rlo + rhi), 0.5 * (phi0 + phi1)
                x = cx + radius * math.cos(phi_mid)
                y = cy + radius * math.sin(phi_mid)
                z = 0.0 if z_edges is None else 0.5 * (z_edges[iz] + z_edges[iz + 1])
                transform = _translation_transform((x, y, z))
            else:
                transform = ""
            add_cell(universe, region, fill_target(target), transform)
        add_outer(universe, tile_regions, record["outer"])

    # A bounded OpenMC root universe has no cell outside its root regions.
    # Model that exterior as void so camera rays can approach the geometry
    # without stopping at an opaque top-level gap. The viewer hides void cells
    # by default; gaps inside the root universe remain gaps.
    root_regions = []
    root_covers_all_space = False
    for cell in cells:
        if int(cell.get("universe", "0")) != 0:
            continue
        region_text = cell.get("region", "").strip()
        if not region_text:
            root_covers_all_space = True
            break
        node = _parse_region(region_text, int(cell.attrib["id"]))
        if node is not None:
            root_regions.append(node)
    if root_regions and not root_covers_all_space:
        outside = _not_region(_joined("or", root_regions))
        if outside is not None:
            generated_cells.append(f"{next_cell} 0 {_format_region(outside)}")
            next_cell += 1

    cell_lines: list[str] = []
    known_universes = universe_ids | set(lattice_universe.values())
    all_space_surface: Optional[int] = None
    for cell_id, cell in sorted(cells_by_id.items()):
        universe_id = int(cell.get("universe", "0"))
        fill_value = cell.get("fill")
        region = _region(cell.get("region", ""), cell_id)
        if not region:
            if all_space_surface is None:
                all_space_surface = next_surface
                generated_surfaces.append(f"{all_space_surface} px 1000000000")
                next_surface += 1
            region = f"{all_space_surface}:-{all_space_surface}"
        fill_clause = ""
        material_value = cell.get("material")
        if cell.find("material") is not None:
            raise LlevantError(
                f"OpenMC XML: distributed materials in cell {cell_id} are not supported"
            )
        if fill_value is not None and material_value not in {None, "", "void", "0"}:
            raise LlevantError(f"OpenMC XML: cell {cell_id} has both a material and a fill")
        if fill_value is not None:
            try:
                fill_id = int(fill_value)
            except ValueError as exc:
                raise LlevantError(f"OpenMC XML: invalid fill id in cell {cell_id}: {fill_value!r}") from exc
            fill_id = fill_target(fill_id)
            if fill_id not in known_universes:
                raise LlevantError(
                    f"OpenMC XML: cell {cell_id} fills undefined universe or lattice {fill_id}"
                )
            fill_clause = f" fill={fill_id}{_cell_transform(cell, cell_id)}"

        if material_value is None or material_value in {"", "void", "0"}:
            material_clause = "0"
        else:
            try:
                material_id = int(material_value)
            except ValueError as exc:
                raise LlevantError(
                    f"OpenMC XML: invalid material id in cell {cell_id}: {material_value!r}"
                ) from exc
            if material_id == 0:
                material_clause = "0"
            else:
                density = densities.get(material_id, -1.0)
                material_clause = f"{material_id} {_format([density])}"
        universe_clause = f" u={universe_id}" if universe_id != 0 else ""
        cell_lines.append(f"{cell_id} {material_clause} {region}{fill_clause}{universe_clause}")

    return "\n".join([
        "c OpenMC geometry XML, read by llevant", "c Cells", *cell_lines,
        "c Generated OpenMC lattice cells", *generated_cells, "", "c Surfaces",
        *surfaces.values(), *generated_surfaces,
        "", "c OpenMC material names",
        *(f"m{material_id} $ {name}" for material_id, name in sorted(material_names.items())),
    ]) + "\n"

def load_openmc(
    geometry: Union[str, Path],
    *,
    materials: Optional[Union[str, Path]] = None,
    tolerance: float = 1e-8,
    world_half_size: float = 1e6,
    grid: str = "auto",
) -> Model:
    """Load an OpenMC geometry.xml file as a Llevant model.

    The reader supports OpenMC surfaces, nested universes, rectangular, hexagonal,
    and cylindrical lattices, transformed fills, Boolean region complements, and
    nonuniform axial edges. A sibling materials.xml supplies material densities and names. RGB colors from
    materials.xml are used by the desktop viewer; explicit plot colors override them.
    See the supported-input reference for remaining limits.
    """
    geometry_path = Path(geometry)
    if geometry_path.is_dir():
        geometry_path = geometry_path / "geometry.xml"

    if materials is None:
        candidate = geometry_path.with_name("materials.xml")
        materials_path = candidate if candidate.is_file() else None
    else:
        materials_path = Path(materials)

    text = _openmc_xml_to_mcnp(geometry_path, materials_path)
    return from_text(
        text,
        tolerance=tolerance,
        world_half_size=world_half_size,
        grid=grid,
    )


__all__ = ["load_openmc"]
