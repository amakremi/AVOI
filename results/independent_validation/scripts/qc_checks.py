"""QC for results/independent_validation -> qc_report.json.
Checks that nothing frozen has drifted, that the conformance test passed, that no independent result is claimed,
and that pre-existing artefacts are unchanged (reviewer-revision snapshot)."""
from __future__ import annotations

import csv
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

IV = Path(__file__).resolve().parents[1]
ROOT = IV.parents[1]


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def main():
    c = {}
    fr = json.loads((IV / "protocol_freeze_record.json").read_text(encoding="utf-8"))
    c["protocol_unchanged_since_freeze"] = sha(IV / "PROTOCOL_FROZEN.json") == fr["protocol_sha256"]
    c["frozen_code_and_configs_unchanged"] = all(sha(ROOT / f) == h for f, h in fr["file_sha256"].items())
    c["frozen_cost_model_unchanged"] = sha(IV / "frozen_cost_model.json") == fr["cost_model_sha256"]
    c["all_protocol_value_checks_passed_at_freeze"] = all(fr["protocol_value_checks"].values())
    c["no_independent_data_at_protocol_freeze"] = fr["independent_data_present_at_freeze"] is False and fr["independent_labels_seen_at_freeze"] is False
    ar = json.loads((IV / "adapter" / "adapter_freeze_record.json").read_text(encoding="utf-8"))
    c["adapter_unchanged_since_freeze"] = all(sha(IV / "adapter" / f) == h for f, h in ar["file_sha256"].items())
    c["adapter_frozen_after_protocol"] = ar["protocol_sha256"] == fr["protocol_sha256"] and ar["frozen_utc"] > fr["frozen_utc"]
    cr = json.loads((IV / "adapter" / "conformance" / "conformance_report.json").read_text(encoding="utf-8"))
    c["conformance_all_29_pass"] = cr["all_pass"] is True and len(cr["checks"]) == 29 and sha(IV / "adapter" / "conformance" / "conformance_report.json") == ar["conformance_report_sha256"]
    P = json.loads((IV / "PROTOCOL_FROZEN.json").read_text(encoding="utf-8"))
    g = P["adequacy_gates"]["revised_operating_point_gate"]
    c["protocol_states_OP_gate_post_hoc_originally"] = "POST HOC" in g["disclosure_original_study"] and "PROSPECTIVE" in g["status_in_this_protocol"]
    c["protocol_burden_has_no_HR_term"] = "NO Human Review term" in P["frozen_elements"]["avoi_equations"]["acquisition_burden"]
    c["protocol_shadow_mode_rule"] = "DIAGNOSTIC SHADOW-MODE" in P["adequacy_gates"]["enforcement"]
    with (IV / "independence_audit.csv").open(encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    qual = [r for r in rows if r["verdict"] == "WOULD QUALIFY"]
    c["audit_no_available_candidate_qualifies"] = len(qual) == 1 and qual[0]["access_status"].startswith("NOT AVAILABLE") and \
        all(r["verdict"] != "WOULD QUALIFY" for r in rows if r["access_status"].startswith("available"))
    # no independent result files exist at top level
    c["no_independent_result_files"] = not any((IV / f).exists() for f in ("iv_results_per_method.csv", "iv_paired_differences.csv", "gate_decision.json", "ledger.jsonl"))
    dry = IV / "adapter" / "conformance" / "run_stage2_internal"
    c["dry_run_tables_bannered"] = "NOT independent validation" in (dry / "iv_tables.md").read_text(encoding="utf-8")
    led = [json.loads(x) for x in (dry / "ledger.jsonl").read_text(encoding="utf-8").splitlines()]
    c["dry_run_ledger_mode_conformance"] = led[0]["mode"] == "conformance"
    # wording: no claim that independent validation was performed
    bad = re.compile(r"(?<![Nn]o )independent validation (was|has been) (performed|conducted|completed)|(?<!not )independently validated")
    docs = ["manuscript_tables.md", "reviewer_response_evidence.md", "missing_resource_requirements.md", "README.md"]
    hits = {d: [m.group(0) for m in bad.finditer((IV / d).read_text(encoding="utf-8"))] for d in docs if (IV / d).exists()}
    c["no_claim_of_performed_independent_validation"] = not any(hits.values())
    # pre-existing artefacts unchanged
    out = subprocess.run([sys.executable, str(ROOT / "results/reviewer_revision/scripts/hash_snapshot.py"), "verify",
                          str(ROOT / "results/reviewer_revision/pre_revision_artifact_hashes.json")], capture_output=True, text=True)
    txt = out.stdout.strip()
    snap = json.loads(txt[txt.index("{"):])
    c["pre_existing_artifacts_unchanged"] = snap["changed"] == [] and snap["missing"] == []
    c["only_added_files_are_in_this_folder"] = all(a.startswith("results/independent_validation/") for a in snap["added"])
    rep = {"checks": c, "all_pass": all(c.values()), "snapshot_verify_output_head": txt[:400], "wording_hits": hits}
    (IV / "qc_report.json").write_text(json.dumps(rep, indent=1), encoding="utf-8")
    print(json.dumps(c, indent=1), "\nALL_PASS", rep["all_pass"])


if __name__ == "__main__":
    main()
