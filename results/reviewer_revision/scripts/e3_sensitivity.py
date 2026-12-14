"""E3 - minimal one-factor-at-a-time parameter sensitivity on the Stage-2 VALIDATED IAM confirmation set.

  python e3_sensitivity.py verify    rebuild models, check exact reproduction of stored validation predictions and
                                     stored primary confirmation rows (AVOI, IG, Lookahead-2, Checklist)
  python e3_sensitivity.py replay    replay ONLY the missing cells (protocol_manifest.json E3) -> e3_replay_episodes.csv.gz
  python e3_sensitivity.py summarize combine EXISTING + DERIVED + REPLAYED cells -> parameter_sensitivity.csv

Never writes outside results/reviewer_revision/. Confirmation labels only score; tau is re-tuned on validation (S.tune).
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "src"))
from avoi.bayes_risk import LossMatrix  # noqa: E402
from avoi.evaluation import stage2 as S  # noqa: E402

OUT = ROOT / "results" / "reviewer_revision"
OBJ = ["IAM-02-TERM-DISABLED", "IAM-03-PRIV-AUTHZ", "IAM-04-DORMANT", "IAM-06-ACCESS-REVIEW"]   # frozen Stage-2 VALIDATED IAM
REF = {"fa": 10.0, "fr": 2.0, "hr": 1.0, "lam": 0.05, "mu": 0.02, "nu": 0.02}
REPLAY_METHODS = ["AVOI", "B4-InformationGain", "B7b-Lookahead2VOI", "B1-FixedChecklist"]
DISPLAY = {"AVOI": "AVOI", "B4-InformationGain": "Information Gain", "B7b-Lookahead2VOI": "Lookahead-2", "B1-FixedChecklist": "Checklist",
           "B0-AllEvidence": "All Evidence"}
# (factor, level, config overrides, methods to replay). Cells NOT listed here are EXISTING or DERIVABLE (see summarize()).
CELLS = [("false_assurance", 5.0, {"fa": 5.0}, ["B7b-Lookahead2VOI"]),
         ("false_assurance", 20.0, {"fa": 20.0}, ["B7b-Lookahead2VOI"]),
         ("human_review", 0.5, {"hr": 0.5}, REPLAY_METHODS),
         ("human_review", 1.5, {"hr": 1.5}, REPLAY_METHODS),
         ("lambda_cost", 0.025, {"lam": 0.025}, REPLAY_METHODS),
         ("lambda_cost", 0.10, {"lam": 0.10}, REPLAY_METHODS),
         ("mu_privacy", 0.0, {"mu": 0.0}, ["B4-InformationGain", "B7b-Lookahead2VOI", "B1-FixedChecklist"]),
         ("mu_privacy", 0.10, {"mu": 0.10}, ["B4-InformationGain", "B7b-Lookahead2VOI", "B1-FixedChecklist"])]
PRIMARY_COND = "fa=10.0|lam=0.05|mu=0.02|nu=0.02"


def stored(obj):
    d = pd.read_csv(ROOT / f"results/stage2/raw/raw/episodes_iam_{obj}.csv.gz", low_memory=False)
    return d[(d["start"] == "cold") & (d["shift"] == "none")]


def rebuild(obj, C):
    dev = S.develop("iam", obj, C)
    val = S.validate("iam", obj, dev, C)
    frozen = json.loads((ROOT / "results/stage2/ADEQUACY_DECISIONS.json").read_text(encoding="utf-8"))["decisions"][f"iam|{obj}"]
    vp = pd.read_csv(ROOT / f"results/stage2/adequacy/val_predictions_iam_{obj}.csv.gz")
    checks = {"model_id_matches_frozen": dev["primary"].model_id == frozen["model_id"],
              "status_matches_frozen": val["decision"].status == frozen["status"],
              "max_abs_diff_val_predictions": float(np.max(np.abs(val["primary"]["predictions"] - vp["p_calibrated"].to_numpy())))}
    return dev, checks


def run_cell(obj, dev, C, cfgv, methods):
    parts = S.domain_partitions("iam")[obj]
    vdata, vy, vg = parts["val"]
    cdata, cy, cg = parts["conf"]
    vctx, cctx = S.partition_context(dev, vdata), S.partition_context(dev, cdata)
    S.CONFLICT["flags"] = cdata.strata.get("conflict")
    loss = LossMatrix(cfgv["fa"], cfgv["fr"], cfgv["hr"])
    specs = [s for s in S.suite(C, loss, cfgv["lam"], cfgv["mu"], cfgv["nu"], "main", 0) if s.name in methods]
    chosen, _, _ = S.tune(vctx, specs, vy, vg, loss, cfgv["lam"], cfgv["mu"], cfgv["nu"], C)
    rows = []
    cidx = np.arange(cdata.n)
    for s in specs:
        trs = S.trajectories(cctx, s, cidx, None)
        rows += S.rows_at(trs, s, cidx, cy, cg, loss, [chosen[s.name]], extra={"objective": obj})
    return pd.DataFrame(rows)


def verify():
    C = S.cfg()
    rep = {}
    for obj in OBJ:
        t0 = time.time()
        dev, checks = rebuild(obj, C)
        new = run_cell(obj, dev, C, REF, REPLAY_METHODS)
        old = stored(obj)
        old = old[(old["experiment"] == "primary") & (old["condition"] == PRIMARY_COND) & (old["method"].isin(REPLAY_METHODS))]
        k = ["method", "episode_id"]
        m = old.merge(new, on=k, suffixes=("_old", "_new"))
        eq = {c: bool(np.allclose(m[f"{c}_old"].astype(float), m[f"{c}_new"].astype(float), atol=1e-12, equal_nan=True))
              for c in ("tau", "belief", "n_acq", "cost", "delay", "privacy", "loss")}
        eq["decision"] = bool((m["decision_old"] == m["decision_new"]).all())
        rep[obj] = {**checks, "rows_stored": len(old), "rows_replayed": len(new), "rows_matched": len(m), "identical": eq,
                    "seconds": round(time.time() - t0, 1)}
        print(obj, json.dumps(rep[obj]), flush=True)
    ok = all(v["model_id_matches_frozen"] and v["status_matches_frozen"] and v["max_abs_diff_val_predictions"] < 1e-12
             and v["rows_matched"] == v["rows_stored"] == v["rows_replayed"] and all(v["identical"].values()) for v in rep.values())
    rep["ALL_EXACT"] = ok
    (OUT / "e3_replay_verification.json").write_text(json.dumps(rep, indent=1), encoding="utf-8")
    print("ALL_EXACT", ok)


def replay():
    ver = json.loads((OUT / "e3_replay_verification.json").read_text(encoding="utf-8"))
    if not ver.get("ALL_EXACT"):
        raise SystemExit("replay refused: rebuilt models did not reproduce stored artifacts exactly")
    C = S.cfg()
    allrows = []
    for obj in OBJ:
        dev, _ = rebuild(obj, C)
        for factor, level, ov, methods in CELLS:
            t0 = time.time()
            df = run_cell(obj, dev, C, {**REF, **ov}, methods).assign(factor=factor, level=level, source="REPLAYED")
            allrows.append(df)
            print(obj, factor, level, methods, len(df), f"{time.time() - t0:.1f}s", flush=True)
    pd.concat(allrows, ignore_index=True).to_csv(OUT / "e3_replay_episodes.csv.gz", index=False, compression="gzip")


# ------------------------------------------------------------------------------------------------ summarize
def ref_loss(decision, y):
    return np.where(decision == "Assured", np.where(y == 0, 10.0, 0.0), np.where(decision == "NotAssured", np.where(y == 1, 2.0, 0.0), 1.0))


def varied_loss(decision, y, fa, hr):
    return np.where(decision == "Assured", np.where(y == 0, fa, 0.0), np.where(decision == "NotAssured", np.where(y == 1, 2.0, 0.0), hr))


def assemble():
    """One frame: factor, level, method, objective, episode_id, group, y, decision, n_acq, cost, privacy, delay, source."""
    keep = ["objective", "episode_id", "group", "y", "decision", "belief", "n_acq", "cost", "privacy", "delay", "method", "tau"]
    st = pd.concat([stored(o) for o in OBJ], ignore_index=True)
    prim = st[(st["experiment"] == "primary") & (st["condition"] == PRIMARY_COND)]
    frames = []
    # reference (EXISTING)
    for m in REPLAY_METHODS + ["B0-AllEvidence"]:
        frames.append(prim[prim["method"] == m][keep].assign(factor="reference", level=np.nan, source="EXISTING"))
    # FA: EXISTING for AVOI / IG / Checklist (tau re-tuned on validation in the original sweep)
    for fa in (5.0, 20.0):
        x = st[(st["experiment"] == "fa_sensitivity") & (st["condition"] == f"fa={fa}|lam=0.05|mu=0.02|nu=0.02")]
        for m in ("AVOI", "B4-InformationGain", "B1-FixedChecklist"):
            frames.append(x[x["method"] == m][keep].assign(factor="false_assurance", level=fa, source="EXISTING"))
    # mu: EXISTING for AVOI
    for mu in (0.0, 0.1):
        x = st[(st["experiment"] == "privacy") & (st["condition"] == f"fa=10.0|lam=0.05|mu={mu}|nu=0.02")]
        frames.append(x[x["method"] == "AVOI"][keep].assign(factor="mu_privacy", level=mu, source="EXISTING"))
    # All Evidence: DERIVABLE for every factor (trajectory independent of loss/weights; tau=None; decision = Bayes argmin)
    ae = prim[prim["method"] == "B0-AllEvidence"][keep]
    for factor, level, ov, _ in CELLS:
        c = {**REF, **ov}
        L = LossMatrix(c["fa"], c["fr"], c["hr"])
        frames.append(ae.assign(decision=[L.bayes_decision(float(b)) for b in ae["belief"]], factor=factor, level=level, source="DERIVED"))
    rp = pd.read_csv(OUT / "e3_replay_episodes.csv.gz", low_memory=False)
    frames.append(rp[keep + ["factor", "level", "source"]])
    df = pd.concat(frames, ignore_index=True)
    df["group"] = "iam:" + df["group"].astype(str)
    return df


def cfg_of(factor, level):
    c = dict(REF)
    key = {"false_assurance": "fa", "human_review": "hr", "lambda_cost": "lam", "mu_privacy": "mu"}.get(factor)
    if key:
        c[key] = level
    return c


def add_losses(x, c):
    x = x.copy()
    d, y = x["decision"].to_numpy(), x["y"].to_numpy()
    x["loss_varied"] = varied_loss(d, y, c["fa"], c["hr"])
    x["loss_ref"] = ref_loss(d, y)
    x["burden_varied"] = c["lam"] * x["cost"] + c["mu"] * x["privacy"] + c["nu"] * x["delay"]
    x["burden_ref"] = REF["lam"] * x["cost"] + REF["mu"] * x["privacy"] + REF["nu"] * x["delay"]
    x["J_varied"] = x["loss_varied"] + x["burden_varied"]
    x["J_ref"] = x["loss_ref"] + x["burden_ref"]
    x["assured"] = (x["decision"] == "Assured").astype(float)
    x["hr"] = (x["decision"] == "HumanReview").astype(float)
    x["viol"] = (x["y"] == 0).astype(float)
    x["unsafe"] = x["assured"] * x["viol"]
    return x


SUMCOLS = ["n", "viol", "unsafe", "assured", "hr", "n_acq", "cost", "privacy", "delay", "loss_varied", "loss_ref", "burden_varied", "J_varied", "J_ref"]


def mets(S_):
    n = S_["n"]
    with np.errstate(divide="ignore", invalid="ignore"):
        return {"coverage": 1 - S_["hr"] / n, "human_review_rate": S_["hr"] / n, "UAR": S_["unsafe"] / S_["viol"], "FAA": np.where(S_["assured"] > 0, S_["unsafe"] / np.where(S_["assured"] > 0, S_["assured"], 1), np.nan),
                "mean_acquisitions": S_["n_acq"] / n, "normalized_cost": S_["cost"] / n, "privacy_exposure": S_["privacy"] / n, "normalized_delay": S_["delay"] / n,
                "expected_loss_varied": S_["loss_varied"] / n, "expected_loss_reference_10_2_1": S_["loss_ref"] / n, "weighted_burden_varied": S_["burden_varied"] / n,
                "combined_J_varied": S_["J_varied"] / n, "combined_J_reference": S_["J_ref"] / n}


def gsum(x):
    g = x.assign(n=1.0).groupby("group")[SUMCOLS].sum()
    return g


def summarize():
    df = assemble()
    op = pd.read_csv(OUT / "operating_point_adequacy.csv")
    rev = set(op[(op["stage"] == "Stage 2") & (op["domain"] == "iam") & (op["revised_status"] == "VALIDATED")]["objective"])
    rows = []
    rng_seed = 20261103
    cells = [("reference", np.nan)] + [(f, l) for f, l, _, _ in CELLS]
    for scope, objs in (("IAM-original (4 objectives)", set(OBJ)), ("IAM-revised (operating-point gate)", rev)):
        for factor, level in cells:
            c = cfg_of(factor, level)
            sel = df[(df["factor"] == factor) & ((df["level"] == level) | (pd.isna(level) & df["level"].isna())) & df["objective"].isin(objs)]
            per = {m: add_losses(sel[sel["method"] == m], c) for m in REPLAY_METHODS + ["B0-AllEvidence"]}
            for m, x in per.items():
                if x.empty:
                    continue
                G = gsum(x)
                pt = mets({k: G[k].sum() for k in SUMCOLS})
                rows.append({"scope": scope, "factor": factor, "level": level, "method": DISPLAY[m], "comparison": "", "statistic": "value",
                             "source": ",".join(sorted(x["source"].unique())), "n_episodes": len(x), "n_violated": int(x["viol"].sum()),
                             "n_unsafe": int(x["unsafe"].sum()), **{k: float(v) for k, v in pt.items()}})
            a = per["AVOI"]
            for m in ("B4-InformationGain", "B7b-Lookahead2VOI", "B1-FixedChecklist", "B0-AllEvidence"):
                b = per[m]
                k = ["objective", "episode_id", "y", "group"]
                mm = a[k].merge(b[k], on=k)
                Ga, Gb = gsum(a.merge(mm, on=k)), gsum(b.merge(mm, on=k)).reindex(gsum(a.merge(mm, on=k)).index)
                W = np.random.default_rng(rng_seed).multinomial(len(Ga), np.full(len(Ga), 1 / len(Ga)), size=5000)
                pa, pb = mets({c_: Ga[c_].sum() for c_ in SUMCOLS}), mets({c_: Gb[c_].sum() for c_ in SUMCOLS})
                ba, bb = mets({c_: W @ Ga[c_].to_numpy() for c_ in SUMCOLS}), mets({c_: W @ Gb[c_].to_numpy() for c_ in SUMCOLS})
                r = {"scope": scope, "factor": factor, "level": level, "method": "AVOI", "comparison": f"AVOI - {DISPLAY[m]}", "statistic": "paired difference",
                     "n_episodes": len(mm)}
                for met in ("coverage", "UAR", "mean_acquisitions", "expected_loss_varied", "expected_loss_reference_10_2_1", "weighted_burden_varied",
                            "combined_J_varied"):
                    d = np.asarray(ba[met], float) - np.asarray(bb[met], float)
                    d = d[np.isfinite(d)]
                    est = float(pa[met] - pb[met])
                    lo, hi = (float(np.quantile(d, 0.025)), float(np.quantile(d, 0.975))) if d.size else (np.nan, np.nan)
                    r[met] = est; r[met + "_ci_low"] = lo; r[met + "_ci_high"] = hi
                    good_low = met not in ("coverage",)
                    if np.isnan(lo):
                        cls = "n/a"
                    elif hi < 0:
                        cls = "better" if good_low else "worse"
                    elif lo > 0:
                        cls = "worse" if good_low else "better"
                    else:
                        cls = "similar"
                    r[met + "_AVOI_is"] = cls
                rows.append(r)
    # tau shifts (DERIVABLE from dense-grid curve counts; descriptive)
    rows += tau_rows(rev)
    out = pd.DataFrame(rows)
    out.to_csv(OUT / "parameter_sensitivity.csv", index=False)
    v = out[out["statistic"] == "paired difference"]
    with pd.option_context("display.width", 250, "display.max_rows", 300):
        print(v[["scope", "factor", "level", "comparison", "mean_acquisitions", "expected_loss_varied", "expected_loss_varied_AVOI_is",
                 "combined_J_varied", "combined_J_varied_AVOI_is", "coverage_AVOI_is", "UAR_AVOI_is"]].round(4).to_string(index=False))


def tau_rows(rev):
    rows = []
    for scope, objs in (("IAM-original (4 objectives)", set(OBJ)), ("IAM-revised (operating-point gate)", rev)):
        for shift in (-0.1, 0.0, 0.1):
            for m in REPLAY_METHODS:
                acc = None
                for o in objs:
                    t = pd.read_csv(ROOT / f"results/stage2/raw/tuning/tuning_iam_{o}.csv.gz")
                    tau0 = float(t[(t["experiment"] == "primary") & (t["method"] == m) & (t["chosen"] == True)]["tau"].iloc[0])  # noqa: E712
                    tau = round(min(1.0, max(0.0, tau0 + shift)) / 0.0125) * 0.0125
                    cv = pd.read_csv(ROOT / f"results/stage2/raw/raw/curves_iam_{o}.csv.gz")
                    cv = cv[(cv["experiment"] == "primary") & (cv["method"] == m) & np.isclose(cv["tau"].astype(float), tau)]
                    assert len(cv) == 1, (o, m, tau)
                    acc = cv.iloc[0][["n", "n_viol", "n_assured", "n_hr", "n_unsafe", "loss_sum", "cost_sum", "privacy_sum", "delay_sum", "nacq_sum"]].astype(float) if acc is None else acc + cv.iloc[0][["n", "n_viol", "n_assured", "n_hr", "n_unsafe", "loss_sum", "cost_sum", "privacy_sum", "delay_sum", "nacq_sum"]].astype(float)
                n = acc["n"]
                rows.append({"scope": scope, "factor": "tau_shift_from_tuned", "level": shift, "method": DISPLAY[m], "comparison": "", "statistic": "value (aggregate curve counts, descriptive)",
                             "source": "DERIVED (results/stage2/raw/raw/curves_iam_*)", "n_episodes": int(n), "n_violated": int(acc["n_viol"]), "n_unsafe": int(acc["n_unsafe"]),
                             "coverage": 1 - acc["n_hr"] / n, "human_review_rate": acc["n_hr"] / n, "UAR": acc["n_unsafe"] / acc["n_viol"],
                             "FAA": acc["n_unsafe"] / acc["n_assured"] if acc["n_assured"] else np.nan, "mean_acquisitions": acc["nacq_sum"] / n,
                             "normalized_cost": acc["cost_sum"] / n, "privacy_exposure": acc["privacy_sum"] / n, "normalized_delay": acc["delay_sum"] / n,
                             "expected_loss_varied": acc["loss_sum"] / n, "expected_loss_reference_10_2_1": acc["loss_sum"] / n,
                             "weighted_burden_varied": (0.05 * acc["cost_sum"] + 0.02 * acc["privacy_sum"] + 0.02 * acc["delay_sum"]) / n,
                             "combined_J_varied": (acc["loss_sum"] + 0.05 * acc["cost_sum"] + 0.02 * acc["privacy_sum"] + 0.02 * acc["delay_sum"]) / n})
    return rows


if __name__ == "__main__":
    {"verify": verify, "replay": replay, "summarize": summarize}[sys.argv[1]]()
