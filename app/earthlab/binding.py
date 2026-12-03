# earthlab/binding.py
"""Load the Contour binding (contour_binding.yaml): which model field, API key and
scaffold key each Shape field lands in. provisioning.py reads its vocabulary from here
and from the Shape, so no field list is hard-coded in Python."""

from functools import lru_cache
from pathlib import Path

import yaml

BINDING_PATH = Path(__file__).with_name("contour_binding.yaml")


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
