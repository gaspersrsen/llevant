"""llevant: fast, exact queries on MCNP and OpenMC geometry.

Load a model once, then query it::

    import llevant
    m = llevant.load("model.i")
    m.locate(0, 0, 0)               # where a point is
    m.classify(points)              # many points: numpy columns
    m.trace((0, 0, 0), (100, 0, 0)) # segments of a line
    m.slice(z=0)                    # an image (shown inline in Jupyter)
    m.volumes(h=1.0).by("material")

Cell, material and universe numbers retain their input IDs; lengths are in cm. The
command line is ``python -m llevant --help``.
"""

import json
import os
import subprocess
import sys
import tempfile
from os import PathLike
from pathlib import Path
from typing import Union

from ._llevant import (
    DEFAULT_PRECISION,
    NO_HIT,
    STATUS_NAMES,
    Cell,
    Cells,
    Changes,
    Classification,
    Diagnostic,
    Diff,
    Field,
    Fingerprints,
    Group,
    Hits,
    Image,
    Label,
    LlevantError,
    Model,
    Segment,
    Surface,
    Tracing,
    Volumes,
    from_text,
    load as _load,
    main as _native_main,
    set_threads,
    threads,
)

from ._openmc import (
    _openmc_xml_to_mcnp,
    _material_looks_from_materials,
    _material_looks_from_plots,
    load_openmc,
)


def load(
    path: Union[str, PathLike[str]],
    *,
    tolerance: float = 1e-8,
    world_half_size: float = 1e6,
    grid: str = "auto",
) -> Model:
    """Load an MCNP input or an OpenMC geometry.xml file."""
    path_obj = Path(path)
    options = {
        "tolerance": tolerance,
        "world_half_size": world_half_size,
        "grid": grid,
    }
    if path_obj.suffix.lower() == ".xml" or path_obj.is_dir():
        return load_openmc(path_obj, **options)
    return _load(path_obj, **options)


def _view_state_with_openmc_colors(model_path: Path, state_path):
    if model_path.is_dir():
        model_path = model_path / "geometry.xml"
    materials_path = model_path.with_name("materials.xml")
    plots_path = model_path.with_name("plots.xml")
    looks = _material_looks_from_materials(
        materials_path if materials_path.is_file() else None
    )
    # Plot-specific colors override material defaults, as they do in OpenMC.
    looks.update(_material_looks_from_plots(
        plots_path if plots_path.is_file() else None
    ))
    if not looks:
        return state_path

    target = Path(state_path) if state_path is not None else Path(f"{model_path}.view.json")
    if target.is_file():
        try:
            data = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise LlevantError(f"could not read view state {target}: {exc}") from exc
    else:
        data = {}
    if not isinstance(data, dict):
        raise LlevantError(f"invalid view state in {target}: expected a JSON object")

    materials = data.get("materials", {})
    if not isinstance(materials, dict):
        raise LlevantError(f"invalid material specs in view state {target}")
    existing_ids = set()
    for key in materials:
        text = str(key).strip()
        if text.lower().startswith("m"):
            text = text[1:]
        try:
            existing_ids.add(int(text))
        except ValueError:
            continue

    added = False
    for material_id, spec in looks.items():
        if material_id not in existing_ids:
            materials[str(material_id)] = spec
            added = True
    if added:
        data["materials"] = materials
        if data.get("colour_by") in {None, "cell"}:
            data["colour_by"] = "realistic"
        try:
            target.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        except OSError as exc:
            raise LlevantError(f"could not write view state {target}: {exc}") from exc
    return target


def _view_openmc_xml(argv: list[str]) -> int:
    """Run the viewer on XML using Llevant's standard-library XML reader."""
    xml_path = Path(argv[2])
    if xml_path.is_dir():
        xml_path = xml_path / "geometry.xml"

    state_index = None
    state_path = None
    for index, value in enumerate(argv[3:], start=3):
        if value == "--state" and index + 1 < len(argv):
            state_index = index
            state_path = Path(argv[index + 1])
            break
        if value.startswith("--state="):
            state_index = index
            state_path = Path(value.partition("=")[2])
            break
    if state_path is None:
        state_path = Path(f"{xml_path}.view.json")
    state_path = _view_state_with_openmc_colors(xml_path, state_path)

    materials_path = xml_path.with_name("materials.xml")
    if not materials_path.is_file():
        materials_path = None
    text = _openmc_xml_to_mcnp(xml_path, materials_path)

    with tempfile.TemporaryDirectory(prefix="llevant-openmc-") as temporary:
        deck_path = Path(temporary) / "geometry.i"
        deck_path.write_text(text, encoding="utf-8")
        forwarded = list(argv)
        forwarded[2] = str(deck_path)
        if state_index is None:
            forwarded += ["--state", str(state_path)]
        elif argv[state_index] == "--state":
            forwarded[state_index + 1] = str(state_path)
        else:
            forwarded[state_index] = f"--state={state_path}"
        return _native_main(forwarded)


def main(argv: list[str]) -> int:
    """Run Llevant's command line, including OpenMC geometry XML input."""
    if (
        len(argv) >= 3
        and argv[1] == "view"
        and (Path(argv[2]).suffix.lower() == ".xml" or Path(argv[2]).is_dir())
    ):
        return _view_openmc_xml(argv)
    return _native_main(argv)


def view(model=None, *, state=None, backend=None, detached=True):
    """Open the interactive viewer, detached from the calling process by default.

    The default starts a separate process and returns its ``Popen`` handle. In a
    notebook, the viewer therefore stays open when the kernel is restarted. Pass
    ``detached=False`` to run the viewer in this process and wait until its window
    closes. Without `model`, the viewer opens its start screen. `state`: view file
    to open and save to (default ``<model>.view.json``; needs `model`); `backend`:
    ``"auto"``, ``"gpu"`` or ``"cpu"``.
    """
    argv = ["view"]
    if model is not None:
        model_path = Path(model)
        state = _view_state_with_openmc_colors(model_path, state)
        argv.append(str(model_path))
    if state is not None:
        argv += ["--state", str(state)]
    if backend is not None:
        argv += ["--backend", backend]

    if not detached:
        if main(["llevant", *argv]) != 0:
            raise LlevantError("view failed (see the message above)")
        return None

    # Keep both the Python interpreter and GUI independent from a Jupyter
    # kernel's process group and standard streams. Add this package's import root
    # explicitly so a child launched from a notebook uses the same Llevant build.
    env = os.environ.copy()
    module_root = str(Path(__file__).resolve().parent.parent)
    env["PYTHONPATH"] = os.pathsep.join(
        item for item in (module_root, env.get("PYTHONPATH", "")) if item
    )
    process_options = {}
    if os.name == "nt":
        process_options["creationflags"] = (
            subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
        )
    else:
        process_options["start_new_session"] = True

    return subprocess.Popen(
        [sys.executable, "-m", "llevant", *argv],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
        env=env,
        **process_options,
    )


__all__ = [
    "DEFAULT_PRECISION",
    "NO_HIT",
    "STATUS_NAMES",
    "Cell",
    "Cells",
    "Changes",
    "Classification",
    "Diagnostic",
    "Diff",
    "Field",
    "Fingerprints",
    "Group",
    "Hits",
    "Image",
    "Label",
    "LlevantError",
    "Model",
    "Segment",
    "Surface",
    "Tracing",
    "Volumes",
    "from_text",
    "load",
    "load_openmc",
    "main",
    "set_threads",
    "threads",
    "view",
]
