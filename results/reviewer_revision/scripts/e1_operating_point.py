"""E1 - operating-point adequacy (no replay).

Inputs (read-only): frozen adequacy decisions, stored validation metrics/CIs, stored per-episode validation predictions
(where persisted), stored validation tuning tables, CERT confirmation episode rows (descriptive only).
Output: results/reviewer_revision/operating_point_adequacy.csv (+ _robustness.csv).
The revised rule is fixed in results/reviewer_revision/protocol_manifest.json (E1_operating_point_gate).
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "src"))
from avoi import adequacy as AQ  # noqa: E402
from avoi.bayes_risk import LossMatrix  # noqa: E402

OUT = ROOT / "results" / "reviewer_revision"
S2, S3 = ROOT / "results" / "stage2", ROOT / "results" / "stage3"
POL = AQ.load_policy()
NB, SEED = POL["bootstrap"]["n_resamples"], POL["bootstrap"]["seed"]
LOSS = LossMatrix(10.0, 2.0, 1.0)
OP1_MIN_SENS, OP2_MCC_LO = 0.50, 0.0


def wilson(x: int, n: int, z: float = 1.959963984540054):
    if n == 0:
        return (float("nan"), float("nan"))
    p = x / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (max(0.0, c - h), min(1.0, c + h))


def op_bootstrap(y, p, groups, ref_prev):
    """Exact replica of avoi.adequacy.group_bootstrap's resampling sequence; additionally collects sens/spec/BA.
    Returns CIs and the MCC CI (used to verify the replica against the stored CI)."""
    y, p, groups = np.asarray(y, int), np.asarray(p, float), np.asarray(groups)
    ug = np.unique(groups)
    members = [np.flatnonzero(groups == g) for g in ug]
    rng = np.random.default_rng(SEED)
    vals = {k: [] for k in ("MCC", "sensitivity_violated", "specificity", "balanced_accuracy")}
    for _ in range(NB):
        pick = rng.integers(0, len(ug), len(ug))
        idx = np.concatenate([members[i] for i in pick])
        yy, pp = y[idx], p[idx]
        if len(np.unique(yy)) < 2:
            continue
        m = AQ.point_metrics(yy, pp, ref_prev, POL["ece_bins"])
        for k in vals:
            if not np.isnan(m[k]):
                vals[k].append(m[k])
    return {k: (float(np.quantile(v, 0.025)), float(np.quantile(v, 0.975))) for k, v in vals.items()}


def three_way(y, p):
    d = np.array([LOSS.bayes_decision(float(b)) for b in p])
    viol = np.asarray(y) == 0
    n_a = int((d == "Assured").sum())
    unsafe = int(((d == "Assured") & viol).sum())
    return {"fe_n_assured": n_a, "fe_n_unsafe": unsafe, "fe_UAR": unsafe / viol.sum() if viol.sum() else np.nan,
            "fe_FAA": unsafe / n_a if n_a else np.nan, "fe_coverage": float((d != "HumanReview").mean()),
            "fe_viol_notassured": int(((d == "NotAssured") & viol).sum()), "fe_viol_hr": int(((d == "HumanReview") & viol).sum())}


def tuning_point(path, objective=None, experiment="primary"):
    t = pd.read_csv(path)
    if objective is not None:
        t = t[t["objective"] == objective]
    if "experiment" in t:
        t = t[t["experiment"] == experiment]
    c = t[(t["method"] == "AVOI") & (t["chosen"] == True)]  # noqa: E712
    if c.empty:
        return {}
    tau = c["tau"].iloc[0]
    r = t[(t["method"] == "AVOI") & (t["chosen"].isna()) & (np.isclose(t["tau"].astype(float), float(tau)) if not pd.isna(tau) else t["tau"].isna())]
    if "target" in r:
        r = r[r["target"].isna()]
    r = r.iloc[0]
    return {"val_tuned_tau": float(tau), "val_policy_UAR": float(r["uar"]), "val_policy_coverage": float(r["coverage"])}


def row_from(meta, dec, metrics, ci, y=None, p=None, groups=None, ref_prev=None, tuning=None):
    nv, ns = int(metrics["n_violated"]), int(metrics["n_satisfied"])
    sens, spec = metrics["sensitivity_violated"], metrics["specificity"]
    if y is not None:
        pred_v = np.asarray(p) < 0.5
        viol = np.asarray(y) == 0
        tp, fn = int((pred_v & viol).sum()), int((~pred_v & viol).sum())
        tn, fp = int((~pred_v & ~viol).sum()), int((pred_v & ~viol).sum())
        count_source = "recounted from stored per-episode validation predictions"
    else:
        tp = int(round(sens * nv)) if nv and not np.isnan(sens) else 0
        tn = int(round(spec * ns)) if ns and not np.isnan(spec) else 0
        assert (nv == 0 or abs(tp - sens * nv) < 1e-6) and abs(tn - spec * ns) < 1e-6, meta
        fn, fp = nv - tp, ns - tn
        count_source = "back-calculated from stored rate x stored denominator (integral, exact)"
    r = {**meta, "original_status": dec["status"], "original_reason": dec["reason"], "original_failed_conditions": ";".join(dec["failed_conditions"]),
         "n_validation": int(metrics["n"]), "n_violated": nv, "n_satisfied": ns, "TP_violation_flagged": tp, "FN_violation_missed": fn,
         "TN": tn, "FP": fp, "count_source": count_source,
         "AUROC": metrics["AUROC"], "AUROC_ci_low": ci["AUROC"][0], "AUROC_ci_high": ci["AUROC"][1],
         "PR_skill": metrics["PR_skill"], "PR_skill_ci_low": ci["PR_skill"][0], "PR_skill_ci_high": ci["PR_skill"][1],
         "BSS": metrics["BSS"], "BSS_ci_low": ci["BSS"][0], "BSS_ci_high": ci["BSS"][1],
         "ECE": metrics["ECE"], "ECE_ci_low": ci["ECE"][0], "ECE_ci_high": ci["ECE"][1], "calibration_slope": metrics["calibration_slope"],
         "sensitivity_violated": tp / nv if nv else np.nan, "sens_wilson_low": wilson(tp, nv)[0], "sens_wilson_high": wilson(tp, nv)[1],
         "specificity": tn / ns if ns else np.nan, "spec_wilson_low": wilson(tn, ns)[0], "spec_wilson_high": wilson(tn, ns)[1],
         "balanced_accuracy": metrics["balanced_accuracy"], "MCC": metrics["MCC"], "MCC_ci_low": ci["MCC"][0], "MCC_ci_high": ci["MCC"][1]}
    r["BA_ci_low"] = r["BA_ci_high"] = r["sens_boot_low"] = r["sens_boot_high"] = np.nan
    r["MCC_ci_replica_matches_stored"] = ""
    if y is not None and nv > 0:
        b = op_bootstrap(y, p, groups, ref_prev)
        r.update({"BA_ci_low": b["balanced_accuracy"][0], "BA_ci_high": b["balanced_accuracy"][1],
                  "sens_boot_low": b["sensitivity_violated"][0], "sens_boot_high": b["sensitivity_violated"][1]})
        r["MCC_ci_replica_matches_stored"] = bool(np.allclose(b["MCC"], ci["MCC"], atol=1e-12))
        r.update(three_way(y, p))
    elif meta["model_key"] == "S3|cert|CERT-INSIDER":
        # sens = 0 and spec = 1 on the full sample imply sens = 0 and spec = 1 in every resample -> BA = 0.5 exactly
        r.update({"BA_ci_low": 0.5, "BA_ci_high": 0.5, "sens_boot_low": 0.0, "sens_boot_high": 0.0})
    r.update(tuning or {})
    # ---- revised gate
    op1 = (not np.isnan(r["sensitivity_violated"])) and r["sensitivity_violated"] >= OP1_MIN_SENS
    op2 = (not np.isnan(r["MCC_ci_low"])) and r["MCC_ci_low"] > OP2_MCC_LO
    r["OP1_sensitivity_ge_0.50"] = op1
    r["OP2_MCC_ci_low_gt_0"] = op2
    if dec["status"] != AQ.VALIDATED:
        r["revised_status"], r["revised_reason"] = dec["status"], dec["reason"] + " (unchanged)"
    elif op1 and op2:
        r["revised_status"], r["revised_reason"] = AQ.VALIDATED, "ALL_PRIMARY_AND_OPERATING_POINT_CONDITIONS_MET"
    else:
        failed = [n for n, ok in (("OP1", op1), ("OP2", op2)) if not ok]
        r["revised_status"], r["revised_reason"] = AQ.RESTRICTED, "OPERATING_POINT_INADEQUATE (" + "+".join(failed) + ")"
    r["status_changed"] = r["revised_status"] != dec["status"]
    return r


def main():
    rows = []
    # ------------------------------------------------------------ Stage 2 (9 models; IAM VALIDATED ones carry the main IAM claim)
    dec2 = json.loads((S2 / "ADEQUACY_DECISIONS.json").read_text(encoding="utf-8"))["decisions"]
    for f in sorted((S2 / "adequacy").glob("*.json")):
        rec = json.loads(f.read_text(encoding="utf-8"))
        dom, obj = rec["domain"], rec["objective"]
        dec = dec2[f"{dom}|{obj}"]
        assert dec["model_id"] == rec["decision"]["model_id"]
        vp = pd.read_csv(S2 / "adequacy" / f"val_predictions_{dom}_{obj}.csv.gz")
        m = rec["validation_primary"]["metrics"]
        mm = AQ.point_metrics(vp["y"].to_numpy(), vp["p_calibrated"].to_numpy(), rec["prevalence_satisfied_dev"], POL["ece_bins"])
        assert abs(mm["AUROC"] - m["AUROC"]) < 1e-12 or (np.isnan(mm["AUROC"]) and np.isnan(m["AUROC"])), (dom, obj)
        tun = tuning_point(S2 / "raw" / "tuning" / f"tuning_{dom}_{obj}.csv.gz")
        role = "main IAM comparison (manuscript Table: validated IAM)" if (dom == "iam" and dec["status"] == AQ.VALIDATED) else "not used for a manuscript claim"
        rows.append(row_from({"stage": "Stage 2", "domain": dom, "objective": obj, "model_key": f"S2|{dom}|{obj}", "model_id": dec["model_id"],
                              "manuscript_role": role}, dec, m, dec["ci"], vp["y"].to_numpy(), vp["p_calibrated"].to_numpy(),
                             vp["group"].to_numpy(), rec["prevalence_satisfied_dev"], tun))   # native dtype: np.unique order must match the original
    # ------------------------------------------------------------ Stage 3
    dec3 = json.loads((S3 / "ADEQUACY_DECISIONS_STAGE3.json").read_text(encoding="utf-8"))["decisions"]
    for obj in ("IAM-01-MFA-PRIV", "IAM-02-TERM-DISABLED", "IAM-03-PRIV-AUTHZ"):
        rec = json.loads((S3 / "validation" / f"wp1_{obj}.json").read_text(encoding="utf-8"))
        dec = dec3[f"iam|{obj}"]
        tun = tuning_point(S3 / "raw" / "wp1" / "tuning.csv.gz", objective=obj, experiment=None)
        rows.append(row_from({"stage": "Stage 3 WP1", "domain": "iam", "objective": obj, "model_key": f"S3|iam|{obj}", "model_id": dec["model_id"],
                              "manuscript_role": "RQ1 adaptive selection (branching IAM)"}, dec, dec["metrics"], dec["ci"], tuning=tun))
    for obj in ("AIT-EXFIL", "AIT-INTRUSION"):
        rec = json.loads((S3 / "validation" / f"wp2_ait_{obj}.json").read_text(encoding="utf-8"))
        dec = dec3[f"ait|{obj}"]
        vp = pd.read_csv(S3 / "validation" / f"wp2_ait_{obj}_val_predictions.csv.gz")
        y, p = vp["y"].to_numpy(), vp["p_target_calibrated"].to_numpy()
        rows.append(row_from({"stage": "Stage 3 WP2", "domain": "ait", "objective": obj, "model_key": f"S3|ait|{obj}", "model_id": dec["model_id"],
                              "manuscript_role": "RQ3 external adequacy (Restricted)"}, dec, dec["metrics"], dec["ci"], y, p,
                             vp["block"].astype(str).to_numpy(), rec["prevalence_satisfied_dev"]))
    dec = dec3["cert|CERT-INSIDER"]
    r = row_from({"stage": "Stage 3 WP2", "domain": "cert", "objective": "CERT-INSIDER", "model_key": "S3|cert|CERT-INSIDER", "model_id": dec["model_id"],
                  "manuscript_role": "RQ3 external adequacy + external efficiency (Table CERT)"}, dec, dec["metrics"], dec["ci"])
    # descriptive only: CERT confirmation policy-level safety (never used by the gate)
    ce = pd.read_csv(S3 / "raw" / "wp2_cert" / "episodes_raw.csv.gz")
    a = ce[ce["method"] == "AVOI"]
    nv, nas = int((a["y"] == 0).sum()), int((a["decision"] == "Assured").sum())
    un = int(((a["decision"] == "Assured") & (a["y"] == 0)).sum())
    r.update({"conf_descriptive_AVOI_n": len(a), "conf_descriptive_AVOI_n_violated": nv, "conf_descriptive_AVOI_unsafe": un,
              "conf_descriptive_AVOI_UAR": un / nv, "conf_descriptive_AVOI_n_assured": nas, "conf_descriptive_AVOI_FAA": un / nas,
              "conf_descriptive_AVOI_n_notassured": int((a["decision"] == "NotAssured").sum()),
              "conf_descriptive_AVOI_viol_to_HR": int(((a["decision"] == "HumanReview") & (a["y"] == 0)).sum()),
              "conf_descriptive_AVOI_viol_to_NotAssured": int(((a["decision"] == "NotAssured") & (a["y"] == 0)).sum())})
    rows.append(r)
    df = pd.DataFrame(rows)
    df.to_csv(OUT / "operating_point_adequacy.csv", index=False)

    # ------------------------------------------------------------ robustness of eligibility to the OP thresholds (validation only)
    rob = []
    for s_min in (0.3, 0.5, 0.7):
        for crit in ("MCC_lo>0", "MCC_lo>0.2", "BA_lo>0.5"):
            for _, r in df.iterrows():
                if r["original_status"] != AQ.VALIDATED:
                    st = r["original_status"]
                else:
                    op1 = r["sensitivity_violated"] >= s_min
                    if crit == "MCC_lo>0":
                        op2 = r["MCC_ci_low"] > 0
                    elif crit == "MCC_lo>0.2":
                        op2 = r["MCC_ci_low"] > 0.2
                    else:
                        op2 = (r["BA_ci_low"] > 0.5) if not pd.isna(r["BA_ci_low"]) else None
                    st = "n/a (BA CI unavailable)" if op2 is None else (AQ.VALIDATED if (op1 and op2) else AQ.RESTRICTED)
                rob.append({"OP1_min_sensitivity": s_min, "OP2_variant": crit, "model_key": r["model_key"], "original_status": r["original_status"],
                            "status_under_variant": st, "is_protocol_primary": (s_min == 0.5 and crit == "MCC_lo>0")})
    pd.DataFrame(rob).to_csv(OUT / "operating_point_adequacy_robustness.csv", index=False)
    cols = ["model_key", "original_status", "n_violated", "TP_violation_flagged", "sensitivity_violated", "sens_wilson_low", "specificity", "MCC", "MCC_ci_low",
            "BA_ci_low", "MCC_ci_replica_matches_stored", "OP1_sensitivity_ge_0.50", "OP2_MCC_ci_low_gt_0", "revised_status", "status_changed"]
    with pd.option_context("display.width", 250, "display.max_columns", 30):
        print(df[cols].to_string())


if __name__ == "__main__":
    main()
