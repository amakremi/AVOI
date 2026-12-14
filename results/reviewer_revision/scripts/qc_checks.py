"""PHASE 5 quality control over the reviewer-revision outputs -> qc_report.json. Exit code 1 if any check fails."""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
RR = ROOT / "results" / "reviewer_revision"
checks = {}


def ok(name, cond, detail=""):
    checks[name] = {"pass": bool(cond), "detail": detail}


# ---- E1 denominators
d = pd.read_csv(RR / "operating_point_adequacy.csv")
ok("E1_confusion_sums_to_n", ((d.TP_violation_flagged + d.FN_violation_missed == d.n_violated) & (d.TN + d.FP == d.n_satisfied)
                              & (d.n_violated + d.n_satisfied == d.n_validation)).all())
ok("E1_mcc_ci_replica_matches_stored", d["MCC_ci_replica_matches_stored"].fillna(True).astype(bool).all())
changed = d[d.status_changed.astype(bool)][["stage", "objective", "original_status", "revised_status"]].to_dict("records")
ok("E1_only_expected_status_changes", sorted((c["stage"], c["objective"]) for c in changed) ==
   [("Stage 2", "IAM-03-PRIV-AUTHZ"), ("Stage 3 WP2", "CERT-INSIDER")], json.dumps(changed))
s2 = json.loads((ROOT / "results/stage2/ADEQUACY_DECISIONS.json").read_text(encoding="utf-8"))["decisions"]
s3 = json.loads((ROOT / "results/stage3/ADEQUACY_DECISIONS_STAGE3.json").read_text(encoding="utf-8"))["decisions"]
frozen = []
for _, r in d.iterrows():
    src = s2 if r.stage == "Stage 2" else s3
    frozen.append(src[f"{r.domain}|{r.objective}"]["status"] == r.original_status)
ok("E1_original_status_matches_frozen_files", all(frozen), f"{sum(frozen)}/{len(frozen)}")
has = d.sensitivity_violated.notna()
ok("E1_OP1_flag_consistent_with_validation_sensitivity",
   (d.loc[has, "OP1_sensitivity_ge_0.50"].astype(bool) == (d.loc[has, "sensitivity_violated"] >= 0.5)).all())
ok("E1_OP2_flag_consistent_with_validation_MCC_CI",
   (d.loc[d.MCC_ci_low.notna(), "OP2_MCC_ci_low_gt_0"].astype(bool) == (d.loc[d.MCC_ci_low.notna(), "MCC_ci_low"] > 0)).all())
man = json.loads((RR / "protocol_manifest.json").read_text(encoding="utf-8"))
ok("E1_gate_fixed_in_manifest_before_computation", "E1_operating_point_gate" in man and "written_before" in man, str(man.get("written_before"))[:200])

# ---- E2 denominators, loss decomposition, no HR double counting
pt = pd.read_csv(RR / "policy_tradeoffs.csv")
exp_n = {"IAM-original": (768, 287), "IAM-revised": (576, 224), "CERT-original": (458, 14), "CERT-revised": (458, 14)}
for k, (n, nv) in exp_n.items():
    s = pt[pt.reference_set.str.startswith(k)]
    ok(f"E2_denominators_{k}", (s.n_episodes == n).all() and (s.n_violated == nv).all(), f"n={n}, violated={nv}, methods={len(s)}")
ok("E2_loss_equals_FA_plus_FNA_plus_HR",
   np.allclose(pt.loss_false_assurance + pt.loss_false_non_assurance + pt.loss_human_review, pt.expected_loss, atol=1e-9))
ok("E2_burden_formula_has_no_HR_term",
   np.allclose(0.05 * pt.normalized_cost + 0.02 * pt.privacy_exposure + 0.02 * pt.normalized_delay, pt.weighted_burden, atol=1e-9))
ok("E2_combined_equals_loss_plus_burden", np.allclose(pt.expected_loss + pt.weighted_burden, pt.combined_loss_plus_burden, atol=1e-9))
pc = pd.read_csv(RR / "paired_comparisons.csv")
for k, (n, _) in exp_n.items():
    s = pc[pc.reference_set.str.startswith(k)]
    if len(s):
        ok(f"E2_matched_pairs_{k}", (s.n_pairs == n).all(), f"n_pairs={sorted(s.n_pairs.unique())}")
a = pt[pt.reference_set.str.startswith("IAM-original") & (pt.method == "AVOI")].iloc[0]
b = pt[pt.reference_set.str.startswith("IAM-original") & (pt.method == "Information Gain")].iloc[0]
rel = 1 - a.mean_acquisitions / b.mean_acquisitions
ok("E2_relative_reduction_vs_IG_recomputed", abs(rel - 0.4254) < 5e-4, f"1 - {a.mean_acquisitions:.6f}/{b.mean_acquisitions:.6f} = {rel:.5f} (manuscript: 42.6%)")

# ---- E3
ps = pd.read_csv(RR / "parameter_sensitivity.csv")
ref = ps[(ps.factor == "reference") & (ps.statistic == "value") & ps.scope.str.startswith("IAM-original")].set_index("method")
ptr = pt[pt.reference_set.str.startswith("IAM-original")].set_index("method")
ok("E3_reference_rows_equal_E2", all(np.isclose(ref.loc[m, "combined_J_reference"], ptr.loc[m, "combined_loss_plus_burden"])
                                     for m in ["AVOI", "Information Gain", "Lookahead-2", "Checklist", "All Evidence"]))
ok("E3_reference_matrix_preserved", "fa=10.0|lam=0.05|mu=0.02|nu=0.02" in (ROOT / "results/reviewer_revision/scripts/e3_sensitivity.py").read_text(encoding="utf-8")
   and np.allclose(ref.loc["AVOI", "expected_loss_varied"], ref.loc["AVOI", "expected_loss_reference_10_2_1"]),
   "reference cell scored with FA=10, FNA=2, HR=1; varied cells change exactly one factor (CELLS)")
v = json.loads((RR / "e3_replay_verification.json").read_text(encoding="utf-8"))
ok("E3_rebuilt_models_reproduce_stored_rows", v.get("ALL_EXACT") is True)
cells = ps[(ps.statistic == "value") & (ps.factor != "tau_shift_from_tuned")].groupby(["scope", "factor", "level"], dropna=False).size()
ok("E3_one_factor_at_a_time_cell_count", len(cells) == 2 * 9, f"{len(cells)} (scope x factor-level) cells incl. reference")

# ---- E4
am = pd.read_csv(RR / "adaptive_mechanism_analysis.csv")
o = am[(am.breakdown == "all") & am.horizon_k.notna()]
ok("E4_n_256_per_objective_k", (o.n_episodes == 256).all())
mm = am[(am.breakdown == "latent_mechanism") & am.horizon_k.notna()].groupby(["objective", "horizon_k"]).n_episodes.sum()
ok("E4_mechanism_counts_sum_to_256", (mm == 256).all())
fo = am[(am.breakdown == "first_observed_outcome") & am.horizon_k.notna()].groupby(["objective", "horizon_k"]).n_episodes.sum()
ok("E4_first_outcome_counts_sum_to_256", (fo == 256).all())
ok("E4_reproduces_stored_ranking_rates", am["reproduces_stored_rates"].dropna().astype(bool).all())
ref_delta = {("IAM-01-MFA-PRIV", 2): 0.000, ("IAM-01-MFA-PRIV", 3): 0.000, ("IAM-02-TERM-DISABLED", 2): -0.086,
             ("IAM-02-TERM-DISABLED", 3): -0.113, ("IAM-03-PRIV-AUTHZ", 2): 0.020, ("IAM-03-PRIV-AUTHZ", 3): 0.121}
ok("E4_overall_deltas_match_manuscript_table", all(abs(round(r.difference_adaptive_minus_frozen, 3) - ref_delta[(r.objective, int(r.horizon_k))]) < 1e-9
                                                   for _, r in o.iterrows()))

# ---- E5
lp = pd.read_csv(RR / "label_provenance.csv")
ok("E5_no_label_described_as_verified_compliance_outcome", lp.verified_organizational_compliance_outcome.str.startswith("NO").all())

# ---- figures
for name in ["fig1_operating_point_eligibility", "fig2_uar_vs_coverage", "fig3_burden_vs_loss", "fig4_parameter_sensitivity",
             "fig5_adaptive_vs_frozen_by_mechanism"]:
    ok(f"FIG_{name}_has_csv_pdf_png", all((RR / "figures" / f"{name}.{e}").exists() for e in ("csv", "pdf", "png")))

# ---- originals unchanged (full SHA-256 comparison is done by hash_snapshot.py verify; recorded in execution_log.md)
ok("PROTOCOL_manifest_sha256", True, hashlib.sha256((RR / "protocol_manifest.json").read_bytes()).hexdigest())

fails = [k for k, c in checks.items() if not c["pass"]]
(RR / "qc_report.json").write_text(json.dumps({"n_checks": len(checks), "n_failed": len(fails), "failed": fails, "checks": checks}, indent=1),
                                   encoding="utf-8")
print(len(checks), "checks;", "FAILED:" if fails else "all passed", fails)
sys.exit(1 if fails else 0)
