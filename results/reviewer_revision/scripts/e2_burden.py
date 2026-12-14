"""E2 - complete acquisition and assurance burden (derived from stored confirmation episode rows; no replay).

Reference sets
  IAM-original : Stage-2 confirmation, 4 originally VALIDATED objectives (768 episodes)  -> manuscript Table (validated IAM)
  IAM-revised  : same, restricted to objectives still VALIDATED under the operating-point gate (E1)
  CERT-original: Stage-3 WP2 CERT-INSIDER confirmation (458 episodes), raw policies
  CERT-revised : CERT-INSIDER is RESTRICTED under the revised gate -> enforced view (all HumanReview, no acquisition)
Burden = 0.05*cost + 0.02*privacy + 0.02*delay; combined = realized 10:2:1 loss (incl. HumanReview) + burden.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "src"))
from avoi.evaluation import metrics as MT  # noqa: E402

OUT = ROOT / "results" / "reviewer_revision"
LAM, MU, NU = 0.05, 0.02, 0.02
SEED, NBOOT = 20261103, 5000
PRIMARY_COND = "fa=10.0|lam=0.05|mu=0.02|nu=0.02"
DISPLAY = {"B0-AllEvidence": "All Evidence", "B1-FixedChecklist": "Checklist", "B2-Random": "Random (20 seeds)", "B3-CheapestFirst": "Cheapest First",
           "B4-InformationGain": "Information Gain", "B5-GenericVOI": "Generic VOI", "B6-ConfidenceThreshold": "Confidence Threshold",
           "B7-MyopicCostSensitiveVOI": "Myopic Cost-Sensitive VOI", "B7b-Lookahead2VOI": "Lookahead-2", "AVOI": "AVOI"}
METHODS = list(DISPLAY)
KEYS = ["objective", "episode_id", "y", "group"]


def per_method(df, method):
    if method != "B2-Random":
        x = df[df["method"] == method].copy()
        for k, v in (("assured_f", "Assured"), ("notassured_f", "NotAssured"), ("hr_f", "HumanReview")):
            x[k] = (x["decision"] == v).astype(float)
        return x
    r = df[df["method_family"] == "B2-Random"].copy()
    for k, v in (("assured_f", "Assured"), ("notassured_f", "NotAssured"), ("hr_f", "HumanReview")):
        r[k] = (r["decision"] == v).astype(float)
    return r.groupby(KEYS, as_index=False).agg(loss=("loss", "mean"), n_acq=("n_acq", "mean"), cost=("cost", "mean"), privacy=("privacy", "mean"),
                                               delay=("delay", "mean"), assured_f=("assured_f", "mean"), notassured_f=("notassured_f", "mean"),
                                               hr_f=("hr_f", "mean"))


def indicators(x):
    v = (x["y"] == 0).astype(float)
    s = (x["y"] == 1).astype(float)
    burden = LAM * x["cost"] + MU * x["privacy"] + NU * x["delay"]
    return pd.DataFrame({"group": x["group"].astype(str), "n": 1.0, "viol": v, "unsafe": x["assured_f"] * v, "assured": x["assured_f"],
                         "auto": 1 - x["hr_f"], "hr": x["hr_f"], "false_na": x["notassured_f"] * s, "loss": x["loss"], "nacq": x["n_acq"],
                         "cost": x["cost"], "privacy": x["privacy"], "delay": x["delay"], "burden": burden, "combined": x["loss"] + burden})


def from_sums(S):
    def div(a, b):
        a, b = np.asarray(a, float), np.asarray(b, float)
        with np.errstate(invalid="ignore", divide="ignore"):
            r = np.where(b > 0, a / np.where(b > 0, b, 1), np.nan)
        return r
    n = S["n"]
    return {"coverage": div(S["auto"], n), "human_review_rate": div(S["hr"], n), "UAR": div(S["unsafe"], S["viol"]), "FAA": div(S["unsafe"], S["assured"]),
            "expected_loss": div(S["loss"], n), "loss_false_assurance": div(10 * S["unsafe"], n), "loss_false_non_assurance": div(2 * S["false_na"], n),
            "loss_human_review": div(1 * S["hr"], n), "mean_acquisitions": div(S["nacq"], n), "normalized_cost": div(S["cost"], n),
            "privacy_exposure": div(S["privacy"], n), "normalized_delay": div(S["delay"], n), "weighted_burden": div(S["burden"], n),
            "combined_loss_plus_burden": div(S["combined"], n)}


def summary(x):
    G = indicators(x).groupby("group").sum(numeric_only=True)
    pt = {k: float(v) for k, v in from_sums({c: G[c].sum() for c in G.columns}).items()}
    W = np.random.default_rng(SEED).multinomial(len(G), np.full(len(G), 1 / len(G)), size=NBOOT)
    bs = from_sums({c: W @ G[c].to_numpy() for c in G.columns})
    ci = {k: ((float(np.nanquantile(v, 0.025)), float(np.nanquantile(v, 0.975))) if np.isfinite(v).any() else (np.nan, np.nan)) for k, v in bs.items()}
    return pt, ci, int(len(x)), int(len(G)), {"n_violated": int(G["viol"].sum()), "n_unsafe": float(G["unsafe"].sum()), "n_assured": float(G["assured"].sum())}


def paired(a, b):
    m = a[KEYS].merge(b[KEYS], on=KEYS)
    ia = indicators(a.merge(m, on=KEYS)).groupby("group").sum(numeric_only=True)
    ib = indicators(b.merge(m, on=KEYS)).groupby("group").sum(numeric_only=True).reindex(ia.index)
    W = np.random.default_rng(SEED).multinomial(len(ia), np.full(len(ia), 1 / len(ia)), size=NBOOT)
    pa = from_sums({c: ia[c].sum() for c in ia.columns}); pb = from_sums({c: ib[c].sum() for c in ib.columns})
    da = from_sums({c: W @ ia[c].to_numpy() for c in ia.columns}); db = from_sums({c: W @ ib[c].to_numpy() for c in ib.columns})
    out = {}
    for k in pa:
        d = da[k] - db[k]
        d = d[np.isfinite(d)]
        if d.size == 0:
            out[k] = (float(pa[k] - pb[k]), np.nan, np.nan); continue
        out[k] = (float(pa[k] - pb[k]), float(np.quantile(d, 0.025)), float(np.quantile(d, 0.975)))
    # relative change in acquisitions (ratio of means), paired bootstrap
    if float(pb["mean_acquisitions"]) > 0:
        with np.errstate(divide="ignore", invalid="ignore"):
            r = da["mean_acquisitions"] / db["mean_acquisitions"] - 1
        r = r[np.isfinite(r)]
        out["relative_change_acquisitions"] = (float(pa["mean_acquisitions"] / pb["mean_acquisitions"] - 1), float(np.quantile(r, 0.025)), float(np.quantile(r, 0.975)))
    else:
        out["relative_change_acquisitions"] = (np.nan, np.nan, np.nan)   # comparator acquires nothing
    return out, len(m), len(ia)


def load_iam():
    files = sorted((ROOT / "results/stage2/raw/raw").glob("episodes_iam_*.csv.gz"))
    df = pd.concat([pd.read_csv(f, low_memory=False) for f in files], ignore_index=True)
    df = df[(df["experiment"] == "primary") & (df["condition"] == PRIMARY_COND) & (df["start"] == "cold") & (df["shift"] == "none")].copy()
    df["method_family"] = df["method"].str.replace(r"\[s\d+\]", "", regex=True)
    df["group"] = df["domain"] + ":" + df["group"].astype(str)
    return df


def load_cert():
    df = pd.read_csv(ROOT / "results/stage3/raw/wp2_cert/episodes_raw.csv.gz", low_memory=False)
    df["method_family"] = df["method"].str.replace(r"\[s\d+\]", "", regex=True)
    df["group"] = "cert:" + df["group"].astype(str)
    return df


def enforce_restricted(df):
    """gate_rows() semantics for a RESTRICTED model: HumanReview, zero acquisition, loss = l_H = 1."""
    e = df.copy()
    e["decision"] = "HumanReview"; e["loss"] = 1.0
    for c in ("n_acq", "cost", "delay", "privacy"):
        e[c] = 0.0
    return e


def main():
    op = pd.read_csv(OUT / "operating_point_adequacy.csv")
    s2 = op[op["stage"] == "Stage 2"].set_index("objective")
    iam = load_iam()
    orig_obj = sorted(s2[(s2["domain"] == "iam") & (s2["original_status"] == "VALIDATED")].index)
    rev_obj = sorted(s2[(s2["domain"] == "iam") & (s2["revised_status"] == "VALIDATED")].index)
    cert = load_cert()
    sets = {"IAM-original (4 objectives, frozen gate)": iam[iam["objective"].isin(orig_obj)],
            "IAM-revised (operating-point gate)": iam[iam["objective"].isin(rev_obj)],
            "CERT-original (frozen gate: VALIDATED)": cert,
            "CERT-revised (operating-point gate: RESTRICTED -> enforced)": enforce_restricted(cert)}
    trade, pairs = [], []
    for sname, d in sets.items():
        objs = ", ".join(sorted(d["objective"].unique()))
        meths = [m for m in METHODS if (d["method_family"] == m).any()]
        per = {m: per_method(d, m) for m in meths}
        for m in meths:
            pt, ci, n, ng, cnt = summary(per[m])
            row = {"reference_set": sname, "objectives": objs, "method": DISPLAY[m], "n_episodes": n, "n_groups": ng, **cnt}
            for k in pt:
                row[k] = pt[k]; row[k + "_ci_low"] = ci[k][0]; row[k + "_ci_high"] = ci[k][1]
            trade.append(row)
        a = per["AVOI"]
        block = []
        if "enforced" in sname:   # every method is HumanReview with zero acquisition by construction -> paired differences are identically 0
            continue
        for m in meths:
            if m == "AVOI":
                continue
            b = per[m]
            diffs, npair, ngrp = paired(a, b)
            mm = a.merge(b, on=KEYS, suffixes=("_a", "_b"))
            ba = LAM * mm["cost_a"] + MU * mm["privacy_a"] + NU * mm["delay_a"]
            bb = LAM * mm["cost_b"] + MU * mm["privacy_b"] + NU * mm["delay_b"]
            wil = {"weighted_burden": MT.wilcoxon_paired(ba.to_numpy(), bb.to_numpy()),
                   "combined_loss_plus_burden": MT.wilcoxon_paired((mm["loss_a"] + ba).to_numpy(), (mm["loss_b"] + bb).to_numpy()),
                   "normalized_delay": MT.wilcoxon_paired(mm["delay_a"].to_numpy(float), mm["delay_b"].to_numpy(float))}
            for k, (est, lo, hi) in diffs.items():
                w = wil.get(k)
                block.append({"reference_set": sname, "comparison": f"AVOI - {DISPLAY[m]}", "metric": k, "difference": est, "ci_low": lo, "ci_high": hi,
                              "n_pairs": npair, "n_groups": ngrp, "wilcoxon_p": w["p"] if w else np.nan,
                              "wilcoxon_rank_biserial_AVOI_minus_comp": w["effect_rank_biserial"] if w else np.nan,
                              "direction": ("AVOI lower" if hi < 0 else "AVOI higher" if lo > 0 else "CI includes 0")})
            # break-even: price per acquisition / burden multiplier at which combined objectives are equal
            dl, dn, db_ = diffs["expected_loss"][0], diffs["mean_acquisitions"][0], diffs["weighted_burden"][0]
            block.append({"reference_set": sname, "comparison": f"AVOI - {DISPLAY[m]}", "metric": "break_even_loss_units_per_acquisition",
                          "difference": (-dl / dn) if dn != 0 else np.nan, "n_pairs": npair, "n_groups": ngrp,
                          "direction": ("AVOI dominates: lower loss AND fewer acquisitions (no break-even)" if (dl <= 0 and dn < 0) else
                                        "AVOI combined objective lower iff each avoided acquisition is worth more than this many loss units (HumanReview = 1)" if dn < 0 else
                                        "AVOI acquires more; break-even not applicable")})
            block.append({"reference_set": sname, "comparison": f"AVOI - {DISPLAY[m]}", "metric": "break_even_burden_weight_multiplier",
                          "difference": (-dl / db_) if db_ != 0 else np.nan, "n_pairs": npair, "n_groups": ngrp,
                          "direction": "multiplier k on (lambda, mu, nu) at which AVOI and comparator combined objectives are equal (reference k = 1)"})
        bd = pd.DataFrame(block)
        for metric, g in bd[bd["wilcoxon_p"].notna()].groupby("metric"):
            bd.loc[g.index, "wilcoxon_p_holm"] = MT.holm(g["wilcoxon_p"].tolist())
        pairs.append(bd)
    pd.DataFrame(trade).to_csv(OUT / "policy_tradeoffs.csv", index=False)
    pd.concat(pairs, ignore_index=True).to_csv(OUT / "paired_comparisons.csv", index=False)

    # consistency check against the published Stage-2 table (frozen exporter, same seed/resampling)
    pub = pd.read_csv(ROOT / "results/stage2/tables/main_comparison_validated_models.csv")
    t = pd.DataFrame(trade)
    t = t[t["reference_set"].str.startswith("IAM-original")]
    chk = []
    for _, r in pub[pub["domain"] == "Controlled IAM"].iterrows():
        q = t[t["method"] == r["method"]].iloc[0]
        for col, k, d in (("mean_acquisitions", "mean_acquisitions", 3), ("expected_loss", "expected_loss", 3), ("UAR", "UAR", 3),
                          ("autonomous_coverage", "coverage", 3), ("normalized_cost", "normalized_cost", 4), ("human_review_rate", "human_review_rate", 3)):
            mine = f"{q[k]:.{d}f} [{q[k + '_ci_low']:.{d}f}, {q[k + '_ci_high']:.{d}f}]"
            chk.append(mine == r[col])
    print("published Stage-2 IAM validated table reproduced:", sum(chk), "/", len(chk))
    tt = pd.DataFrame(trade)
    with pd.option_context("display.width", 250, "display.max_columns", 30):
        print(tt[["reference_set", "method", "n_episodes", "coverage", "human_review_rate", "UAR", "FAA", "expected_loss", "mean_acquisitions",
                  "normalized_cost", "privacy_exposure", "normalized_delay", "weighted_burden", "combined_loss_plus_burden"]].round(4).to_string())


if __name__ == "__main__":
    main()
