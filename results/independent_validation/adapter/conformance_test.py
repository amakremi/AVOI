"""ADAPTER CONFORMANCE TEST - verifies the adapter, NOT AVOI. Its output is NOT independent validation evidence.

Exports the Stage-2 controlled-IAM IAM-02 data (author-generated; NOT independent) into the platform-neutral schema,
runs it through the complete adapter path (commit -> gate -> decide -> score) and requires EXACT reproduction of the
stored Stage-2 artefacts:
  - ObjectiveData identical to avoi.evaluation.stage2.domain_partitions (values, measurements, privacy, ids, groups)
  - original gate metrics / CIs / status identical to results/stage2/ADEQUACY_DECISIONS.json
  - operating-point values identical to results/reviewer_revision/operating_point_adequacy.csv (40/41, MCC CI low)
  - secondary thresholds (frozen tune() on validation) identical to the stored Stage-2 chosen thresholds
  - every primary confirmation decision row (AVOI, IG, Lookahead-2, Checklist, All Evidence, 20 Random seeds) identical
    to results/stage2/raw/raw/episodes_iam_IAM-02-TERM-DISABLED.csv.gz (decision, belief, n_acq, cost, delay, privacy, loss)
plus refusal tests (label leakage, missing attestation, out-of-order / repeated steps, tampered files, vocabulary).
Partitions use the Stage-2 family rule via the conformance-only override (the salted-hash rule is for independent data).
"""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
import time
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import iv_adapter as A  # noqa: E402
import iv_run as R  # noqa: E402
from avoi.evaluation import stage2 as S  # noqa: E402

ROOT = A.ROOT
CONF = HERE / "conformance"
STORE = ROOT / "data/processed/iam_stage2"
OBJ = A.OBJ


def export_stage2(dst: Path):
    files = sorted(p for p in (STORE / "evidence_store").glob("s2scn-*.json"))
    eps, labels = [], []
    for f in files:
        st = json.loads(f.read_text(encoding="utf-8"))
        obs = {}
        for sp in A.frozen_specs():
            o = st["observations"][sp.action_id]
            obs[sp.action_id] = {"outcome": o["outcome"], "records": o["records"], "bytes_read": o["bytes_read"],
                                 "acquisition_seconds": o["acquisition_seconds"], "privacy_categories": o["privacy_categories"],
                                 "raw_artifact_ref": o["raw_artifact_ref"], "timestamp_utc": o["timestamp_utc"], "scope": o["scope"],
                                 "parser": o["parser"]}
        eps.append({"episode_id": st["scenario_id"], "group_id": f"{int(st['family_id']):02d}", "assessment_time_utc": obs[A.frozen_specs()[0].action_id]["timestamp_utc"],
                    "assessment_time_ms": st["assessment_time_ms"], "observations": obs})
        gt = json.loads((STORE / "ground_truth" / f.name).read_text(encoding="utf-8"))
        labels.append({"episode_id": st["scenario_id"], "y": int(gt["labels"][OBJ]), "verifier_role": "testbed oracle (AUTHOR CODE - not independent)",
                       "verification_method": "testbed/oracle.py", "verified_utc": "n/a", "population_complete": True,
                       "evidence_ref": f"data/processed/iam_stage2/ground_truth/{f.name}"})
    ev = {"schema_version": A.EVIDENCE_SCHEMA, "objective_id": OBJ, "environment_id": "STAGE2-INTERNAL-controlled-iam-testbed (NOT independent)",
          "collector_version": "iam-collectors/1.0", "collector_code_sha256": A.sha256_file(ROOT / "testbed/evidence_collectors/collectors.py"),
          "episodes": eps}
    lb = {"schema_version": A.LABEL_SCHEMA, "objective_id": OBJ, "labels": labels}
    at = {"schema_version": A.ATTEST_SCHEMA, "purpose": "adapter_conformance",
          "criteria": {k: {"attested_true": False, "evidence": "Stage-2 data are author-generated (testbed/scenarios/generator.py) and oracle-labelled by author code"}
                       for k in ("I1", "I2", "I3", "I4", "I5", "I6")}}
    dst.mkdir(parents=True, exist_ok=True)
    for name, d in (("evidence_export.json", ev), ("labels_sealed.json", lb), ("attestation.json", at)):
        (dst / name).write_text(json.dumps(d), encoding="utf-8")
    pmap = {str(e["group_id"]): ("validation" if int(e["group_id"]) < 16 else "confirmation") for e in eps}
    return dst / "evidence_export.json", dst / "labels_sealed.json", dst / "attestation.json", pmap


def same_objective_data(a, b) -> dict:
    return {"episode_ids": bool((a.episode_ids == b.episode_ids).all()), "groups": bool((a.groups.astype(int) == b.groups.astype(int)).all()),
            "values": bool((a.values == b.values).all()), "seconds": bool((a.seconds == b.seconds).all()),
            "records": bool((a.records == b.records).all()), "bytes": bool((a.bytes_ == b.bytes_).all()),
            "privacy": a.privacy == b.privacy, "actions": [s.action_id for s in a.actions] == [s.action_id for s in b.actions]}


def expect_error(fn, *args, **kw) -> str:
    try:
        fn(*args, **kw)
    except A.AdapterError as e:
        return f"refused: {str(e)[:140]}"
    return "NOT REFUSED"


def main():
    t0 = time.time()
    rep = {"title": "ADAPTER CONFORMANCE TEST - Stage-2 internal data - NOT independent validation", "checks": {}}
    ck = rep["checks"]
    run = CONF / "run_stage2_internal"
    if run.exists():
        shutil.rmtree(run)
    ev, lb, at, pmap = export_stage2(CONF / "inputs")

    # ---- ObjectiveData equivalence
    parts = S.domain_partitions("iam")[OBJ]
    doc = json.loads(ev.read_text(encoding="utf-8"))
    ok, excl = A.validate_evidence(doc)
    val = [e for e in ok if pmap[e["group_id"]] == "validation"]
    conf = [e for e in ok if pmap[e["group_id"]] == "confirmation"]
    ck["no_exclusions_on_stage2_export"] = len(excl) == 0 and len(ok) == 320
    eq_v, eq_c = same_objective_data(A.to_objective_data(val, "x"), parts["val"][0]), same_objective_data(A.to_objective_data(conf, "x"), parts["conf"][0])
    ck["objective_data_identical_validation"] = all(eq_v.values())
    ck["objective_data_identical_confirmation"] = all(eq_c.values())

    # ---- full sequenced path
    R.commit(run, str(ev), str(lb), str(at), "conformance", partition_override=pmap)
    dev = A.frozen_dev()
    ck["frozen_fingerprint_matches"] = dev["_fingerprint"] == A.FREEZE["evidence_model"]["posterior_fingerprint_sha256"]
    R.gate(run, dev)
    g = json.loads((run / "gate_decision.json").read_text(encoding="utf-8"))
    fz = json.loads((ROOT / "results/stage2/ADEQUACY_DECISIONS.json").read_text(encoding="utf-8"))["decisions"][f"iam|{OBJ}"]
    mk = ["AUROC", "PR_skill", "BSS", "ECE", "calibration_slope", "MCC", "sensitivity_violated", "n_violated", "n_satisfied"]
    ck["gate_metrics_identical_to_frozen"] = all(abs(g["metrics"][k] - fz["metrics"][k]) < 1e-12 for k in mk)
    ck["gate_CIs_identical_to_frozen"] = all(abs(g["ci"][k][i] - fz["ci"][k][i]) < 1e-12 for k in ("AUROC", "PR_skill", "MCC", "BSS", "ECE") for i in (0, 1))
    ck["original_status_VALIDATED_as_frozen"] = g["original_status"] == fz["status"] == "VALIDATED"
    op = pd.read_csv(ROOT / "results/reviewer_revision/operating_point_adequacy.csv")
    op = op[op["model_key"] == f"S2|iam|{OBJ}"].iloc[0]
    ck["OP_values_identical_to_reviewer_revision_E1"] = (g["TP_violation_flagged"] == int(op["TP_violation_flagged"]) and g["n_violated"] == int(op["n_violated"])
                                                         and abs(g["MCC_ci_low"] - float(op["MCC_ci_low"])) < 1e-12 and g["revised_status"] == op["revised_status"])
    sec = json.loads((run / "secondary_thresholds.json").read_text(encoding="utf-8"))
    tun = pd.read_csv(ROOT / "results/stage2/raw/tuning/tuning_iam_IAM-02-TERM-DISABLED.csv.gz")
    tun = tun[(tun["experiment"] == "primary") & (tun["condition"] == "fa=10.0|lam=0.05|mu=0.02|nu=0.02") & (tun["chosen"] == True)].drop_duplicates("method")  # noqa: E712
    st = {m: (None if pd.isna(t) else float(t)) for m, t in zip(tun["method"], tun["tau"])}
    ck["secondary_thresholds_identical_to_stage2_tuning"] = all(sec[m] == st[m] for m in sec)
    rep["secondary_thresholds"] = sec

    R.decide(run, dev)
    rows = pd.read_csv(run / "confirmation_decisions.csv.gz")
    prim = rows[rows["threshold_set"] == "primary_frozen_stage2"]
    stored = pd.read_csv(ROOT / f"results/stage2/raw/raw/episodes_iam_{OBJ}.csv.gz", low_memory=False)
    stored = stored[(stored["start"] == "cold") & (stored["shift"] == "none") & (stored["experiment"] == "primary")
                    & (stored["condition"] == "fa=10.0|lam=0.05|mu=0.02|nu=0.02") & stored["method"].isin(list(A.PRIMARY_TAU))]
    m = stored.merge(prim, on=["method", "episode_id"], suffixes=("_s", "_a"))
    ck["decision_rows_matched"] = len(m) == len(stored) == len(prim) == 192 * 25
    num = {c: bool(np.allclose(m[f"{c}_s"].astype(float), m[f"{c}_a"].astype(float), rtol=0, atol=1e-12)) for c in ("belief", "n_acq")}
    num["cost"] = bool(np.allclose(m["cost"], m["cost_meas"], rtol=0, atol=1e-12))
    num["delay"] = bool(np.allclose(m["delay"], m["delay_meas"], rtol=0, atol=1e-12))
    num["privacy"] = bool(np.allclose(m["privacy"], m["privacy_meas"], rtol=0, atol=1e-12))
    num["decision"] = bool((m["decision_s"] == m["decision_a"]).all())
    ck["decision_rows_identical_to_stored_stage2"] = all(num.values())
    rep["decision_row_field_identity"] = num

    R.score(run)
    sc = pd.read_csv(run / "confirmation_scored.csv.gz")
    sp = sc[sc["threshold_set"] == "primary_frozen_stage2"].merge(stored[["method", "episode_id", "loss", "y"]], on=["method", "episode_id"], suffixes=("", "_s"))
    ck["scored_loss_identical_to_stored"] = bool(np.allclose(sp["loss"], sp["loss_s"], atol=0)) and bool((sp["y"] == sp["y_s"]).all())
    ck["loss_equals_FA_plus_FNA_plus_HR"] = bool(np.allclose(sc["loss"], sc["loss_fa"] + sc["loss_fna"] + sc["loss_hr"], atol=0))
    per = pd.read_csv(run / "iv_results_per_method.csv")
    ck["per_method_loss_components_sum"] = bool(np.allclose(per["expected_loss"], per["loss_false_assurance"] + per["loss_false_non_assurance"] + per["loss_human_review"], atol=1e-12))
    ck["combined_equals_loss_plus_burden"] = bool(np.allclose(per["combined_loss_plus_burden"], per["expected_loss"] + per["burden"], atol=1e-12))
    ck["burden_has_no_HR_term"] = bool(np.allclose(per["burden"], 0.05 * per["normalized_cost"] + 0.02 * per["privacy_exposure"] + 0.02 * per["normalized_delay"], atol=1e-12))
    # direct recount of AVOI UAR on primary thresholds
    av = sc[(sc["threshold_set"] == "primary_frozen_stage2") & (sc["method"] == "AVOI")]
    uar = ((av["decision"] == "Assured") & (av["y"] == 0)).sum() / (av["y"] == 0).sum()
    pr = per[(per["method"] == "AVOI") & (per["threshold_set"] == "primary_frozen_stage2") & (per["burden_scale"] == "inv")].iloc[0]
    ck["AVOI_UAR_recount"] = abs(uar - pr["UAR"]) < 1e-12
    ck["ledger_steps_in_order"] = R.Ledger(run).steps() == R.STEPS

    # ---- refusal tests (each on a scratch copy)
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        leak = dict(doc); leak["episodes"] = [dict(doc["episodes"][0], label=1)] + doc["episodes"][1:]
        ck["refuses_label_field_in_evidence"] = expect_error(A.validate_evidence, leak).startswith("refused")
        att = json.loads(at.read_text(encoding="utf-8"))
        ck["refuses_independent_mode_without_attestation"] = expect_error(A.check_attestation, att, "independent").startswith("refused")
        att2 = dict(att, purpose="independent_validation", criteria={k: {"attested_true": True, "evidence": ""} for k in ("I1", "I2", "I3", "I4", "I5", "I6")})
        ck["refuses_attestation_without_evidence_text"] = expect_error(A.check_attestation, att2, "independent").startswith("refused")
        bad = json.loads(json.dumps(doc)); bad["episodes"][0]["observations"]["kc_disabled_accounts"]["outcome"] = "unknown_outcome"
        _, ex = A.validate_evidence(bad)
        ck["excludes_outcome_outside_vocabulary_pre_unseal"] = len(ex) == 1 and ex[0]["reason"].startswith("outcome_outside_frozen_vocabulary")
        r2 = td / "run_order"
        R.commit(r2, str(ev), str(lb), str(at), "conformance", partition_override=pmap)
        ck["refuses_decide_before_gate"] = expect_error(R.decide, r2, dev).startswith("refused")
        ck["refuses_repeated_commit"] = expect_error(R.commit, r2, str(ev), str(lb), str(at), "conformance", pmap).startswith("refused")
        ck["refuses_independent_mode_with_conformance_inputs"] = expect_error(R.commit, td / "r3", str(ev), str(lb), str(at), "independent", pmap).startswith("refused")
        r4 = td / "run_tamper"
        shutil.copytree(run, r4)
        d = pd.read_csv(r4 / "confirmation_decisions.csv.gz"); d.loc[0, "decision"] = "Assured"
        d.to_csv(r4 / "confirmation_decisions.csv.gz", index=False, compression="gzip")
        lines = (r4 / "ledger.jsonl").read_text(encoding="utf-8").splitlines()[:3]          # drop 'score' to retry scoring
        (r4 / "ledger.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
        ck["refuses_tampered_decisions_file"] = expect_error(R.score, r4).startswith("refused")
        r5 = td / "run_chain"
        shutil.copytree(run, r5)
        ls = (r5 / "ledger.jsonl").read_text(encoding="utf-8").splitlines()
        e = json.loads(ls[1]); e["revised_status"] = "RESTRICTED"; ls[1] = json.dumps(e, sort_keys=True)
        (r5 / "ledger.jsonl").write_text("\n".join(ls) + "\n", encoding="utf-8")
        ck["refuses_broken_ledger_chain"] = expect_error(R.Ledger, r5).startswith("refused")
        # shadow-mode labelling when the revised gate fails (synthetic status flip on a copy; adapter behaviour only)
        r6 = td / "run_shadow"
        shutil.copytree(run, r6)
        gd = json.loads((r6 / "gate_decision.json").read_text(encoding="utf-8")); gd["revised_status"] = "RESTRICTED"; gd["autonomous_assurance_permitted"] = False
        rows6 = pd.read_csv(r6 / "confirmation_decisions.csv.gz")
        enf = A.enforce(rows6, "RESTRICTED")
        ck["enforced_view_all_HR_zero_acq_when_restricted"] = bool((enf["decision"] == "HumanReview").all() and (enf["n_acq"] == 0).all())
        ck["primary_endpoints_not_tested_when_restricted"] = A.primary_endpoints(per, pd.read_csv(run / "iv_paired_differences.csv"), gd, True)["tested"] is False

    rep["checks"] = ck = {k: bool(v) for k, v in ck.items()}
    rep["all_pass"] = all(ck.values())
    rep["seconds"] = round(time.time() - t0, 1)
    rep["note"] = ("These checks show the adapter maps data onto the frozen model, gates and policies without altering them and enforces the "
                   "pre-specified sequence. The numbers in run_stage2_internal/ are Stage-2 internal results re-derived through the adapter; "
                   "they are NOT independent validation and must not be reported as such.")
    (CONF / "conformance_report.json").write_text(json.dumps(rep, indent=1, default=str), encoding="utf-8")
    print(json.dumps(ck, indent=1), "\nALL_PASS", rep["all_pass"], rep["seconds"], "s")


if __name__ == "__main__":
    main()
