"""E4 - why adaptive re-ranking helped IAM-02, was neutral for IAM-01 and unfavourable for IAM-03 (no replay, no new scenarios).

Inputs (read-only): results/stage3/raw/wp1/fixed_horizon_rows.csv.gz, results/stage3/traces/wp1/fixed_horizon_*.jsonl.gz,
results/stage3/traces/adaptive_action_rankings.parquet, data/processed/iam_stage3_conf/{scenario_index.csv, ground_truth/}.
Latent mechanism: testbed.scenarios.generator.branching_mechanisms(scenario_index, frozen conf config) - a pure function;
it is checked against the oracle ground-truth labels before use. All per-cell statistics are DESCRIPTIVE.
"""
from __future__ import annotations

import gzip
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))
from testbed.scenarios.generator import branching_mechanisms, load_cfg  # noqa: E402
from avoi.bayes_risk import LossMatrix  # noqa: E402

OUT = ROOT / "results" / "reviewer_revision"
OBJ = {"IAM-01-MFA-PRIV": "mfa", "IAM-02-TERM-DISABLED": "termination", "IAM-03-PRIV-AUTHZ": "privileged_authz"}
STATUS = {"IAM-01-MFA-PRIV": "VALIDATED", "IAM-02-TERM-DISABLED": "VALIDATED", "IAM-03-PRIV-AUTHZ": "RESTRICTED"}
SEED, NB = 20270401, 5000   # config/stage3.yaml bootstrap seed


def mechanisms():
    cfg = load_cfg("config/scenario_generator_stage3_conf.yaml")
    idx = pd.read_csv(ROOT / "data/processed/iam_stage3_conf/scenario_index.csv")
    rows = []
    for _, r in idx.iterrows():
        m = branching_mechanisms(int(r["scenario_index"]), cfg)
        gt = json.loads((ROOT / f"data/processed/iam_stage3_conf/ground_truth/{r['scenario_id']}.json").read_text(encoding="utf-8"))["labels"]
        for o, key in OBJ.items():
            rows.append({"scenario_id": r["scenario_id"], "family": int(r["family_id"]), "objective": o, "mechanism": m[key], "y_oracle": int(gt[o])})
    return pd.DataFrame(rows)


def traces(policy, obj):
    name = "AVOI" if policy == "AVOI" else "Frozen-Order_AVOI"
    with gzip.open(ROOT / f"results/stage3/traces/wp1/fixed_horizon_{name}_{obj}.jsonl.gz", "rt", encoding="utf-8") as fh:
        return {json.loads(l)["episode_id"]: json.loads(l) for l in fh}


def boot_ci(diff: pd.Series, groups: pd.Series):
    g = pd.DataFrame({"d": diff.values, "g": groups.values}).groupby("g")["d"].agg(["sum", "count"])
    W = np.random.default_rng(SEED).multinomial(len(g), np.full(len(g), 1 / len(g)), size=NB)
    m = (W @ g["sum"].to_numpy()) / (W @ g["count"].to_numpy())
    return float(np.quantile(m, 0.025)), float(np.quantile(m, 0.975))


def comp(dec, y):
    return {"FA": float(((dec == "Assured") & (y == 0)).sum()), "FNA": float(((dec == "NotAssured") & (y == 1)).sum()), "HR": float((dec == "HumanReview").sum())}


def cell(x, keys):
    n = len(x)
    da, df_ = x["decision_a"].to_numpy(), x["decision_f"].to_numpy()
    ca, cf = comp(da, x["y"].to_numpy()), comp(df_, x["y"].to_numpy())
    lo, hi = boot_ci(x["loss_a"] - x["loss_f"], x["family"]) if n > 1 else (np.nan, np.nan)
    return {**keys, "n_episodes": n, "n_violated": int((x["y"] == 0).sum()), "adaptive_loss": x["loss_a"].mean(), "frozen_loss": x["loss_f"].mean(),
            "difference_adaptive_minus_frozen": (x["loss_a"] - x["loss_f"]).mean(), "ci_low_descriptive": lo, "ci_high_descriptive": hi,
            "share_same_evidence_set": x["same_set"].mean(), "share_same_order": x["same_order"].mean(), "share_decision_differs": (da != df_).mean(),
            "n_adaptive_better": int((x["loss_a"] < x["loss_f"]).sum()), "n_frozen_better": int((x["loss_a"] > x["loss_f"]).sum()),
            "delta_false_assurances": ca["FA"] - cf["FA"], "delta_false_non_assurances": ca["FNA"] - cf["FNA"], "delta_human_reviews": ca["HR"] - cf["HR"],
            "adaptive_mean_acquisition_cost": x["cost_a"].mean(), "frozen_mean_acquisition_cost": x["cost_f"].mean(),
            "share_adaptive_final_decision_equals_decision_after_first_observation": x["final_equals_step1_decision_a"].mean(),
            "share_frozen_final_decision_equals_decision_after_first_observation": x["final_equals_step1_decision_f"].mean(),
            "distinct_second_actions_adaptive": x["second_action_adaptive"].nunique(), "distinct_second_actions_frozen": x["second_action_frozen"].nunique(),
            "modal_second_action_adaptive": x["second_action_adaptive"].mode().iloc[0], "modal_second_action_frozen": x["second_action_frozen"].mode().iloc[0]}


def main():
    mech = mechanisms()
    # sanity: recomputed latent mechanism must be consistent with the oracle label (compliant mechanisms <-> Y=1)
    consist = mech.groupby(["objective", "mechanism"])["y_oracle"].agg(["mean", "count"]).reset_index()
    rows_fh = pd.read_csv(ROOT / "results/stage3/raw/wp1/fixed_horizon_rows.csv.gz")
    rows_fh["scenario_id"] = rows_fh["episode_id"].str.split("|").str[0]
    out = []
    ep_rows = []
    for obj in OBJ:
        ta, tf = traces("AVOI", obj), traces("Frozen", obj)
        for k in (2, 3):
            r = rows_fh[(rows_fh["objective"] == obj) & (rows_fh["horizon"] == k)]
            a, f = r[r["method"] == "AVOI"], r[r["method"] == "Frozen-Order AVOI"]
            m = a.merge(f, on=["episode_id", "scenario_id", "y", "objective"], suffixes=("_a", "_f")).merge(mech, on=["scenario_id", "objective"])
            assert len(m) == 256 and (m["y"] == m["y_oracle"]).all()
            sa = [[s["selected_action"] for s in ta[e]["steps"][:k]] for e in m["episode_id"]]
            sf = [[s["selected_action"] for s in tf[e]["steps"][:k]] for e in m["episode_id"]]
            m["same_set"] = [set(x) == set(y) for x, y in zip(sa, sf)]
            m["same_order"] = [x == y for x, y in zip(sa, sf)]
            m["first_action"] = [x[0] for x in sa]
            assert all(x[0] == y[0] for x, y in zip(sa, sf)), "first action must coincide (no history yet)"
            m["first_outcome"] = [ta[e]["steps"][0]["observed_outcome"] for e in m["episode_id"]]
            m["second_action_adaptive"] = [x[1] for x in sa]
            m["second_action_frozen"] = [y[1] for y in sf]
            # is the terminal decision already fixed by the first observation? (Bayes 10:2:1 decision after step 1 vs final)
            L = LossMatrix(10.0, 2.0, 1.0)
            m["decision_after_step1"] = [L.bayes_decision(float(ta[e]["states"][1]["belief"])) for e in m["episode_id"]]
            m["final_equals_step1_decision_a"] = m["decision_a"] == m["decision_after_step1"]
            m["final_equals_step1_decision_f"] = m["decision_f"] == m["decision_after_step1"]
            ep_rows.append(m.assign(horizon=k)[["objective", "horizon", "episode_id", "family", "mechanism", "y", "first_action", "first_outcome",
                                                "second_action_adaptive", "second_action_frozen", "decision_after_step1", "same_set", "same_order", "decision_a", "decision_f", "loss_a", "loss_f"]])
            base = {"objective": obj, "adequacy_status": STATUS[obj], "horizon_k": k}
            out.append(cell(m, {**base, "breakdown": "all", "level": "all"}))
            for lev, g in m.groupby("mechanism"):
                out.append(cell(g, {**base, "breakdown": "latent_mechanism", "level": lev}))
            for lev, g in m.groupby("first_outcome"):
                out.append(cell(g, {**base, "breakdown": "first_observed_outcome", "level": f"{m['first_action'].iloc[0]}={lev}"}))
    res = pd.DataFrame(out)

    # ranking-change / rank-reversal by mechanism and first outcome (k=3 adaptive traces; reproduces the stored rates first)
    rk = pd.read_parquet(ROOT / "results/stage3/traces/adaptive_action_rankings.parquet")
    rk = rk[rk["policy"] == "AVOI"].copy()
    rk["scenario_id"] = rk["episode_id"].str.split("|").str[0]
    rk = rk.merge(mech[["scenario_id", "objective", "mechanism"]], on=["scenario_id", "objective"])
    rk["rank_list"] = rk["ranking"].apply(lambda s: json.loads(s) if isinstance(s, str) else list(s))
    rk = rk.sort_values(["episode_id", "step"])
    chg = []
    for e, g in rk.groupby("episode_id"):
        prev = None
        for _, s in g.iterrows():
            if prev is not None:
                rem = [a for a in prev if a in s["rank_list"]]
                chg.append({"episode_id": e, "step": s["step"], "ranking_changed": rem != [a for a in s["rank_list"] if a in prev]})
            prev = s["rank_list"]
    chg = pd.DataFrame(chg)
    first = rk[rk["step"] == 1][["episode_id", "acquired_observation"]].rename(columns={"acquired_observation": "first_outcome"})
    rk = rk.merge(first, on="episode_id")
    stored = json.loads((ROOT / "results/stage3/confirmation/wp1/adaptivity_summary.json").read_text(encoding="utf-8"))
    rr = []
    for obj in OBJ:
        x = rk[rk["objective"] == obj]
        c = chg.merge(x[["episode_id", "step", "mechanism", "first_outcome"]], on=["episode_id", "step"])
        rev_all, chg_all = x["rank_reversal"].mean(), c["ranking_changed"].mean()
        repro = (abs(rev_all - stored[obj]["adaptive"]["rank_reversal_rate"]) < 1e-12, abs(chg_all - stored[obj]["adaptive"]["ranking_change_rate"]) < 1e-12)
        rr.append({"objective": obj, "adequacy_status": STATUS[obj], "breakdown": "all", "level": "all", "rank_reversal_rate_all_steps": rev_all,
                   "ranking_change_rate": chg_all, "n_steps": len(x), "reproduces_stored_rates": all(repro)})
        for col in ("mechanism", "first_outcome"):
            for lev, g in x.groupby(col):
                cc = c[c[col] == lev]
                rr.append({"objective": obj, "adequacy_status": STATUS[obj], "breakdown": col, "level": lev, "rank_reversal_rate_all_steps": g["rank_reversal"].mean(),
                           "rank_reversal_rate_steps_ge_2": g[g["step"] >= 2]["rank_reversal"].mean(), "ranking_change_rate": cc["ranking_changed"].mean(),
                           "n_steps": len(g)})
    rr = pd.DataFrame(rr)
    res["analysis"] = "fixed-horizon loss (adaptive vs frozen)"
    rr["analysis"] = "ranking change / rank reversal (adaptive AVOI, k=3 traces)"
    consist["analysis"] = "mechanism recomputation check: mean oracle label per mechanism"
    consist = consist.rename(columns={"mean": "share_Y1_oracle", "count": "n_episodes", "mechanism": "level"}).assign(breakdown="latent_mechanism")
    final = pd.concat([res, rr, consist], ignore_index=True)
    final.to_csv(OUT / "adaptive_mechanism_analysis.csv", index=False)
    pd.concat(ep_rows).to_csv(OUT / "adaptive_mechanism_episodes.csv.gz", index=False, compression="gzip")
    with pd.option_context("display.width", 250, "display.max_rows", 300, "display.max_colwidth", 60):
        print(consist.to_string(index=False))
        print(res[["objective", "horizon_k", "breakdown", "level", "n_episodes", "adaptive_loss", "frozen_loss", "difference_adaptive_minus_frozen",
                   "ci_low_descriptive", "ci_high_descriptive", "share_same_evidence_set", "share_decision_differs", "delta_false_assurances",
                   "delta_false_non_assurances", "delta_human_reviews"]].round(3).to_string(index=False))
        print(rr.round(3).to_string(index=False))


if __name__ == "__main__":
    main()
