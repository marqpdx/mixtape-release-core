"""Refresh the Contour fixtures from the sibling puddlejump checkout and re-pin them.

    ../../../env/bin/python earthlab/tests/fixtures/contour/sync_fixtures.py   (from app/)

Core's CI cannot see Puddlejump, so the tests run on these copies. Contour is the source
(CLAUDE.md, Shared Work Between Agents): change Contour first, then run this."""
import hashlib, json, shutil, subprocess
from pathlib import Path

HERE = Path(__file__).parent
PJ = Path(__file__).resolve().parents[6] / "puddlejump"   # release/puddlejump
DRAFT = PJ / "reference/contour/_proposed/education-course-0.2.0"
SOURCES = {
    "education/course.shape.yaml": DRAFT / "education/course.shape.yaml",
    "education/course.schema.json": DRAFT / "education/course.schema.json",
    "education/module.shape.yaml": DRAFT / "education/module.shape.yaml",
    "education/module.schema.json": DRAFT / "education/module.schema.json",
    "shared/composition_envelope.schema.json": DRAFT / "shared/composition_envelope.schema.json",
    "course-one-scaffold.md": PJ / "zz/course-one-scaffold.md",
}
commit = subprocess.run(["git", "-C", str(PJ), "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
pins = {"puddlejump_commit": commit, "files": {}}
for name, src in SOURCES.items():
    shutil.copyfile(src, HERE / name)
    pins["files"][name] = {"source": str(src.relative_to(PJ)), "sha256": hashlib.sha256((HERE / name).read_bytes()).hexdigest()}
(HERE / "PINS.json").write_text(json.dumps(pins, indent=2) + "\n")
print("pinned", len(SOURCES), "files at puddlejump", commit)
