"""Refresh core's copies of the Contour Shapes from the sibling puddlejump checkout and re-pin them.

    ../../../env/bin/python earthlab/contour_shapes/sync_contour.py   (from app/)

Core runs on these copies until the education shelf is in the Heddle bundle (activation). Contour is the source
(CLAUDE.md, Shared Work Between Agents): change Contour first, then run this."""
import hashlib, json, shutil, subprocess
from pathlib import Path

HERE = Path(__file__).parent
PJ = Path(__file__).resolve().parents[4] / "puddlejump"   # release/puddlejump
DRAFT = PJ / "reference/contour/_proposed/education-course-0.2.0"
SOURCES = {
    "education/course.shape.yaml": DRAFT / "education/course.shape.yaml",
    "education/course.schema.json": DRAFT / "education/course.schema.json",
    "education/module.shape.yaml": DRAFT / "education/module.shape.yaml",
    "education/module.schema.json": DRAFT / "education/module.schema.json",
    "shared/composition_envelope.schema.json": DRAFT / "shared/composition_envelope.schema.json",
    "examples/course-one-scaffold.md": PJ / "courses/mindful-brilliance/the-craft-of-knowledge-course-one-foundations/the-craft-of-knowledge-course-one-foundations-scaffold.md",
}
commit = subprocess.run(["git", "-C", str(PJ), "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
pins = {"puddlejump_commit": commit, "files": {}}
for name, src in SOURCES.items():
    (HERE / name).parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, HERE / name)
    pins["files"][name] = {"source": str(src.relative_to(PJ)), "sha256": hashlib.sha256((HERE / name).read_bytes()).hexdigest()}
(HERE / "PINS.json").write_text(json.dumps(pins, indent=2) + "\n")
print("pinned", len(SOURCES), "files at puddlejump", commit)
