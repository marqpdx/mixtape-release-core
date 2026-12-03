# earthlab/binding.py
"""Load the Contour binding (contour_binding.yaml): which model field, API key and
scaffold key each Shape field lands in. provisioning.py reads its vocabulary from here
and from the Shape, so no field list is hard-coded in Python."""

import json
from functools import lru_cache
from pathlib import Path

import yaml

BINDING_PATH = Path(__file__).with_name("contour_binding.yaml")

# Core's copies of the Contour Shapes. Contour is the source; this folder is refreshed by
# contour_shapes/sync_contour.py and pinned (PINS.json). When the education shelf is in the
# Heddle bundle (heddle/bundle.py), read it from there and retire this folder.
SHAPES_DIR = Path(__file__).with_name("contour_shapes")


@lru_cache(maxsize=1)
def load_binding() -> dict:
    with open(BINDING_PATH, encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def _as_list(value) -> list:
    if value is None:
        return []
    return list(value) if isinstance(value, (list, tuple)) else [value]


def model_fields(entity: str) -> set[str]:
    """Every model field the binding accounts for (bound, envelope, internal)."""
    b = load_binding()[entity]
    names: set[str] = set()
    for spec in list(b["bound"].values()) + list(b["envelope"].values()):
        names.update(_as_list(spec["model"]))
    names.update(b["internal"]["model"])
    return names


def api_keys(entity: str) -> set[str]:
    """Every API key the binding accounts for."""
    b = load_binding()[entity]
    keys: set[str] = set()
    for spec in list(b["bound"].values()) + list(b["envelope"].values()):
        keys.update(_as_list(spec.get("api")))
    keys.update(b["internal"]["api"])
    return keys


def scaffold_key(entity: str, shape_field: str) -> str | None:
    b = load_binding()[entity]
    spec = b["bound"].get(shape_field) or b["envelope"].get(shape_field)
    return spec.get("scaffold") if spec else None


@lru_cache(maxsize=None)
def shape(entity: str) -> dict:
    """The Shape (YAML) for 'course' or 'module'."""
    with open(SHAPES_DIR / "education" / f"{entity}.shape.yaml", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


@lru_cache(maxsize=None)
def schema(entity: str) -> dict:
    return json.loads((SHAPES_DIR / "education" / f"{entity}.schema.json").read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def envelope_schema() -> dict:
    return json.loads((SHAPES_DIR / "shared" / "composition_envelope.schema.json").read_text(encoding="utf-8"))
