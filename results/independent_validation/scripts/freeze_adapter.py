"""Freeze the data adapter after a passing conformance test -> adapter/adapter_freeze_record.json.
iv_run.py refuses independent mode if any adapter file differs from this record."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

IV = Path(__file__).resolve().parents[1]
AD = IV / "adapter"
FILES = ["iv_adapter.py", "iv_run.py", "schema_evidence_export.json", "schema_ground_truth.json",
         "schema_independence_attestation.json", "outcome_mapping_IAM-02.md", "conformance_test.py"]


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def main():
    rep = json.loads((AD / "conformance" / "conformance_report.json").read_text(encoding="utf-8"))
    if not rep.get("all_pass"):
        raise SystemExit("conformance test has not passed - adapter not frozen")
    rec = {"frozen_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
           "protocol_sha256": json.loads((IV / "protocol_freeze_record.json").read_text(encoding="utf-8"))["protocol_sha256"],
           "conformance_all_pass": True, "conformance_checks": len(rep["checks"]),
           "conformance_report_sha256": sha(AD / "conformance" / "conformance_report.json"),
           "file_sha256": {f: sha(AD / f) for f in FILES},
           "independent_data_present_at_freeze": False}
    (AD / "adapter_freeze_record.json").write_text(json.dumps(rec, indent=1), encoding="utf-8")
    print(json.dumps(rec, indent=1))


if __name__ == "__main__":
    main()
