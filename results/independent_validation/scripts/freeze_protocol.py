"""Freeze record for the independent-validation protocol (PROTOCOL_FROZEN.json).

1. Checks every frozen value stated in the protocol against the repository artefacts it was taken from
   (model id, thresholds, loss matrix, weights, adequacy thresholds, Stage-2 operating-point values).
2. Rebuilds the frozen IAM-02 evidence model deterministically and checks it reproduces the stored Stage-2
   adequacy-validation predictions exactly.
3. Fingerprints the frozen model: calibrated posterior P(Y=1|E) for every partial-evidence state
   (prod_j (K_j + 1) = 1,296 states) and the frozen cost-model vectors.
4. Writes protocol_freeze_record.json with SHA-256 of the protocol, code, configs and fingerprint.

Uses NO independent data (none exists) and NO confirmation label of any study.
"""
from __future__ import annotations

import hashlib
import itertools
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "src"))
from avoi.evaluation import stage2 as S  # noqa: E402

OUT = ROOT / "results" / "independent_validation"
OBJ = "IAM-02-TERM-DISABLED"
FROZEN_FILES = [
    "src/avoi/agent.py", "src/avoi/bayes_risk.py", "src/avoi/costs.py", "src/avoi/adequacy.py", "src/avoi/actions.py",
    "src/avoi/avoi.py", "src/avoi/models/tan.py", "src/avoi/datasets/common.py", "src/avoi/datasets/iam.py",
    "src/avoi/evaluation/engine.py", "src/avoi/evaluation/stage2.py", "src/avoi/evaluation/labels.py",
    "config/assurance_objectives.yaml", "config/evidence_actions.yaml", "config/loss_matrix.yaml", "config/hyperparameters.yaml",
    "config/model_adequacy.yaml", "config/stage2.yaml",
    "results/stage2/ADEQUACY_DECISIONS.json", "results/stage2/EXPERIMENT_FREEZE_STAGE2.json",
    "results/stage2/raw/tuning/tuning_iam_IAM-02-TERM-DISABLED.csv.gz",
    "results/stage2/adequacy/val_predictions_iam_IAM-02-TERM-DISABLED.csv.gz",
]


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def check_protocol_values(P: dict) -> dict:
    fz = P["frozen_elements"]
    dec = json.loads((ROOT / "results/stage2/ADEQUACY_DECISIONS.json").read_text(encoding="utf-8"))["decisions"][f"iam|{OBJ}"]
    loss = yaml.safe_load((ROOT / "config/loss_matrix.yaml").read_text(encoding="utf-8"))
    pol = yaml.safe_load((ROOT / "config/model_adequacy.yaml").read_text(encoding="utf-8"))
    t = pd.read_csv(ROOT / "results/stage2/raw/tuning/tuning_iam_IAM-02-TERM-DISABLED.csv.gz")
    t = t[(t["experiment"] == "primary") & (t["condition"] == "fa=10.0|lam=0.05|mu=0.02|nu=0.02") & (t["chosen"] == True)]  # noqa: E712
    t = t.drop_duplicates("method")
    tau = {m: (None if pd.isna(v) else float(v)) for m, v in zip(t["method"], t["tau"])}
    th = fz["methods_and_primary_thresholds"]
    op = pd.read_csv(ROOT / "results/reviewer_revision/operating_point_adequacy.csv")
    op = op[op["model_key"] == f"S2|iam|{OBJ}"].iloc[0]
    c = {
        "model_id": fz["evidence_model"]["model_id"] == dec["model_id"],
        "stage2_status_VALIDATED": dec["status"] == "VALIDATED",
        "calibrator": dec["calibrator"] == "none",
        "loss_matrix": all(float(loss["primary"][k]) == v for k, v in fz["loss_matrix"].items()),
        "weights": all(float(loss["preference_weights"][k]) == v for k, v in fz["preference_weights"].items()),
        "tau_AVOI": tau["AVOI"] == th["AVOI"]["tau"],
        "tau_IG": tau["B4-InformationGain"] == th["B4-InformationGain"]["tau"],
        "tau_LA2": tau["B7b-Lookahead2VOI"] == th["B7b-Lookahead2VOI"]["tau"],
        "tau_Checklist": tau["B1-FixedChecklist"] == th["B1-FixedChecklist"]["tau"],
        "tau_AllEvidence_none": tau["B0-AllEvidence"] is None and th["B0-AllEvidence"]["tau"] is None,
        "tau_Random_all_seeds": all(tau[f"B2-Random[s{i}]"] == th["B2-Random"]["tau"] for i in range(20)),
        "adequacy_policy_version": pol["policy_version"] == "stage2-adequacy-1.0",
        "adequacy_support": pol["primary"]["support"] == {"min_violated_cases": 20, "min_satisfied_cases": 20, "min_groups": 10, "min_groups_with_violation": 5},
        "adequacy_discrimination": pol["primary"]["discrimination"] == {"auroc_ci_lower_gt": 0.5, "pr_skill_ci_lower_gt": 0.0},
        "adequacy_calibration": pol["primary"]["calibration"] == {"bss_gt": 0.0, "ece_le": 0.1, "slope_min": 0.5, "slope_max": 1.5},
        "adequacy_bootstrap": pol["bootstrap"]["n_resamples"] == 5000 and pol["bootstrap"]["seed"] == 20261103,
        "stage2_OP1_sensitivity_40_of_41": int(op["TP_violation_flagged"]) == 40 and int(op["n_violated"]) == 41,
        "stage2_OP2_MCC_ci_low_0.943": abs(float(op["MCC_ci_low"]) - 0.9431568717924372) < 1e-12,
        "stage2_revised_status_VALIDATED": op["revised_status"] == "VALIDATED",
    }
    return {"checks": c, "all_pass": all(c.values()), "stage2_tau_found": tau}


def fingerprint():
    C = S.cfg()
    dev = S.develop("iam", OBJ, C)
    val = S.validate("iam", OBJ, dev, C)
    vp = pd.read_csv(ROOT / f"results/stage2/adequacy/val_predictions_iam_{OBJ}.csv.gz")
    max_diff = float(np.max(np.abs(val["primary"]["predictions"] - vp["p_calibrated"].to_numpy())))
    data = S.domain_partitions("iam")[OBJ]["dev"][0]
    K = [len(a.outcomes) for a in data.actions]
    mdl = dev["primary"]
    rows = []
    for combo in itertools.product(*[range(-1, k) for k in K]):
        ev = tuple((j, c) for j, c in enumerate(combo) if c >= 0)
        p = float(mdl.posterior(ev))
        rows.append({"state": ";".join("-" if c < 0 else f"{data.actions[j].outcomes[c]}" for j, c in enumerate(combo)),
                     "p_satisfied": p, "p_hex": p.hex()})
    fp = pd.DataFrame(rows)
    cm = dev["cost"]
    cost = {"actions": [a.action_id for a in data.actions], "C": [float(x) for x in cm.C], "D": [float(x) for x in cm.D],
            "P": [float(x) for x in cm.P], "rec_max": float(cm.rec_max), "byte_max": float(cm.byte_max), "sec_max": float(cm.sec_max),
            "regime": cm.regime, "catalogue_privacy": {a.action_id: list(a.privacy_schema) for a in data.actions}}
    return {"model_id": mdl.model_id, "status_rebuilt": val["decision"].status, "max_abs_diff_vs_stored_val_predictions": max_diff,
            "n_states": len(fp), "K": K, "actions": [a.action_id for a in data.actions]}, fp, cost


def main():
    P = json.loads((OUT / "PROTOCOL_FROZEN.json").read_text(encoding="utf-8"))
    vals = check_protocol_values(P)
    print(json.dumps(vals["checks"], indent=1))
    if not vals["all_pass"]:
        raise SystemExit("protocol values do not match repository artefacts - not frozen")
    info, fp, cost = fingerprint()
    if info["max_abs_diff_vs_stored_val_predictions"] >= 1e-12 or info["model_id"] != P["frozen_elements"]["evidence_model"]["model_id"]:
        raise SystemExit(f"rebuilt model does not reproduce the frozen Stage-2 model: {info}")
    fp.to_csv(OUT / "frozen_model_fingerprint.csv", index=False)
    canon = "\n".join(f"{s}\t{h}" for s, h in zip(fp["state"], fp["p_hex"])).encode()
    (OUT / "frozen_cost_model.json").write_text(json.dumps(cost, indent=1), encoding="utf-8")
    rec = {
        "protocol": "PROTOCOL_FROZEN.json", "protocol_version": P["protocol_version"],
        "protocol_sha256": sha(OUT / "PROTOCOL_FROZEN.json"),
        "frozen_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "independent_data_present_at_freeze": False,
        "independent_labels_seen_at_freeze": False,
        "protocol_value_checks": vals["checks"],
        "evidence_model": {**info, "posterior_fingerprint_sha256": hashlib.sha256(canon).hexdigest(),
                           "fingerprint_file": "frozen_model_fingerprint.csv",
                           "fingerprint_canonicalisation": "sha256 of '\\n'.join(state + '\\t' + float.hex(P(Y=1|E))) over the itertools.product order of (-1 = unobserved, 0..K_j-1)"},
        "cost_model_file": "frozen_cost_model.json", "cost_model_sha256": sha(OUT / "frozen_cost_model.json"),
        "file_sha256": {f: sha(ROOT / f) for f in FROZEN_FILES},
    }
    (OUT / "protocol_freeze_record.json").write_text(json.dumps(rec, indent=1), encoding="utf-8")
    print(json.dumps({k: rec[k] for k in ("protocol_sha256", "frozen_utc")}, indent=1), json.dumps(info, indent=1))


if __name__ == "__main__":
    main()
