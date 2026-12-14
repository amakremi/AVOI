"""QC: SHA-256 snapshot of every pre-existing artifact (results/ except reviewer_revision, config, src, experiments,
docs, tests, testbed, data/processed). Usage: hash_snapshot.py write|verify <snapshot.json>"""
import hashlib, json, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[3]
DIRS = ["results", "config", "src", "experiments", "docs", "tests", "testbed", "data/processed", "data/manifests"]
def files():
    for d in DIRS:
        for p in sorted((ROOT / d).rglob("*")):
            if p.is_file() and "reviewer_revision" not in p.parts and "__pycache__" not in p.parts:
                yield p
def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()
mode, out = sys.argv[1], Path(sys.argv[2])
cur = {str(p.relative_to(ROOT)).replace("\\", "/"): sha(p) for p in files()}
if mode == "write":
    out.write_text(json.dumps(cur, indent=0), encoding="utf-8"); print("files hashed:", len(cur))
else:
    ref = json.loads(out.read_text(encoding="utf-8"))
    changed = [k for k in ref if k in cur and cur[k] != ref[k]]
    missing = [k for k in ref if k not in cur]
    added = [k for k in cur if k not in ref]
    print(json.dumps({"reference_files": len(ref), "changed": changed, "missing": missing, "added": added}, indent=1))
