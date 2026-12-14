"""Data adapter for the AVOI independent prospective validation (protocol avoi-iv-1.0, objective IAM-02-TERM-DISABLED).

Maps a platform-neutral IAM evidence export (schema_evidence_export.json) and a sealed, independently verified
label file (schema_ground_truth.json) onto the FROZEN AVOI evidence model, gates and policies. Nothing here fits,
calibrates, re-weights or re-tunes anything on confirmation labels.

Library only; the sequenced command-line runner with a hash-chained ledger is iv_run.py.
"""
from __future__ import annotations

import hashlib
import itertools
import json
import math
import sys
from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd

IV = Path(__file__).resolve().parents[1]
ROOT = IV.parents[1]
sys.path.insert(0, str(ROOT / "src"))
from avoi import adequacy as AQ  # noqa: E402
from avoi.actions import ActionSpec  # noqa: E402
from avoi.agent import truncate  # noqa: E402
from avoi.bayes_risk import LossMatrix  # noqa: E402
from avoi.datasets.common import ObjectiveData  # noqa: E402
from avoi.datasets.iam import POL, action_catalogue, objective_config  # noqa: E402
from avoi.evaluation import stage2 as S  # noqa: E402

PROTOCOL = json.loads((IV / "PROTOCOL_FROZEN.json").read_text(encoding="utf-8"))
FREEZE = json.loads((IV / "protocol_freeze_record.json").read_text(encoding="utf-8"))
OBJ = PROTOCOL["objective"]["id"]
LOSS = LossMatrix(10.0, 2.0, 1.0)
LAM, MU, NU = 0.05, 0.02, 0.02
TH = PROTOCOL["frozen_elements"]["methods_and_primary_thresholds"]
PRIMARY_TAU = {"AVOI": TH["AVOI"]["tau"], "B4-InformationGain": TH["B4-InformationGain"]["tau"],
               "B7b-Lookahead2VOI": TH["B7b-Lookahead2VOI"]["tau"], "B1-FixedChecklist": TH["B1-FixedChecklist"]["tau"],
               "B0-AllEvidence": None, **{f"B2-Random[s{i}]": TH["B2-Random"]["tau"] for i in range(20)}}
DISPLAY = {"AVOI": "AVOI", "B4-InformationGain": "Information Gain", "B7b-Lookahead2VOI": "Lookahead-2",
           "B1-FixedChecklist": "Fixed Checklist", "B0-AllEvidence": "All Evidence", "B2-Random": "Random order (20 seeds)"}
COMPARATORS = ["B4-InformationGain", "B7b-Lookahead2VOI", "B1-FixedChecklist", "B0-AllEvidence", "B2-Random"]
PAIRED_SEED, NBOOT = 20270601, 5000
FORBIDDEN_KEYS = {"y", "label", "labels", "ground_truth", "truth", "violated", "compliant", "oracle", "is_violation", "verdict"}
EVIDENCE_SCHEMA = "avoi-iv-evidence-1.0"
LABEL_SCHEMA = "avoi-iv-labels-1.0"
ATTEST_SCHEMA = "avoi-iv-attestation-1.0"


class AdapterError(RuntimeError):
    pass


def sha256_file(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


# ===================================================================================== frozen action specification
def frozen_specs() -> list[ActionSpec]:
    cfg, cat = objective_config(), action_catalogue()
    obj = next(o for o in cfg["objectives"] if o["id"] == OBJ)
    specs = [ActionSpec(a["id"], OBJ, cat[a["id"]]["source_type"], tuple(a["outcomes"].keys()),
                        tuple(POL[v] for v in a["outcomes"].values()), tuple(cat[a["id"]]["privacy"])) for a in obj["actions"]]
    if [s.action_id for s in specs] != PROTOCOL["frozen_elements"]["evidence_model"]["action_order"]:
        raise AdapterError("action order differs from the frozen protocol")
    return specs


# ===================================================================================== validation of inputs
def _walk_keys(x, path=""):
    if isinstance(x, dict):
        for k, v in x.items():
            yield k, f"{path}/{k}"
            yield from _walk_keys(v, f"{path}/{k}")
    elif isinstance(x, list):
        for i, v in enumerate(x):
            yield from _walk_keys(v, f"{path}[{i}]")


def validate_evidence(doc: dict) -> tuple[list[dict], list[dict]]:
    """Returns (accepted episodes, exclusions). Raises on file-level violations (label leakage, wrong objective/schema)."""
    if doc.get("schema_version") != EVIDENCE_SCHEMA:
        raise AdapterError(f"evidence schema_version must be {EVIDENCE_SCHEMA}")
    if doc.get("objective_id") != OBJ:
        raise AdapterError(f"evidence objective_id must be {OBJ}")
    for req in ("environment_id", "collector_version", "collector_code_sha256", "episodes"):
        if req not in doc:
            raise AdapterError(f"evidence export lacks {req}")
    leaks = [p for k, p in _walk_keys(doc) if str(k).lower() in FORBIDDEN_KEYS]
    if leaks:
        raise AdapterError(f"label-bearing field(s) in evidence export (labels must be in the sealed label file): {leaks[:5]}")
    specs = frozen_specs()
    ok, excl, seen = [], [], set()
    for ep in doc["episodes"]:
        eid = ep.get("episode_id")
        why = None
        if not eid or eid in seen:
            why = "missing_or_duplicate_episode_id"
        elif not ep.get("group_id"):
            why = "missing_group_id"
        elif not ep.get("assessment_time_utc"):
            why = "missing_assessment_time"
        else:
            obs = ep.get("observations") or {}
            for sp in specs:
                o = obs.get(sp.action_id)
                if o is None:
                    why = f"missing_action:{sp.action_id}"; break
                if o.get("outcome") not in sp.outcomes:
                    why = f"outcome_outside_frozen_vocabulary:{sp.action_id}={o.get('outcome')}"; break
                for f in ("records", "bytes_read", "acquisition_seconds"):
                    v = o.get(f)
                    if not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v) or v < 0:
                        why = f"invalid_measurement:{sp.action_id}.{f}"; break
                if why:
                    break
                if not isinstance(o.get("privacy_categories", []), list):
                    why = f"invalid_privacy_categories:{sp.action_id}"; break
        if eid:
            seen.add(eid)
        (excl.append({"episode_id": eid, "group_id": ep.get("group_id"), "reason": why}) if why else ok.append(ep))
    return ok, excl


def check_attestation(att: dict, mode: str) -> dict:
    """mode 'independent' requires I1..I6 all attested true; 'conformance' requires purpose == adapter_conformance."""
    if att.get("schema_version") != ATTEST_SCHEMA:
        raise AdapterError(f"attestation schema_version must be {ATTEST_SCHEMA}")
    crit = att.get("criteria", {})
    status = {k: bool(crit.get(k, {}).get("attested_true")) for k in ("I1", "I2", "I3", "I4", "I5", "I6")}
    if mode == "independent":
        if att.get("purpose") != "independent_validation" or not all(status.values()):
            raise AdapterError(f"independence not attested - refusing independent mode: {status}")
        for k in status:
            if not crit[k].get("evidence"):
                raise AdapterError(f"criterion {k} attested without supporting evidence description")
    elif mode == "conformance":
        if att.get("purpose") != "adapter_conformance":
            raise AdapterError("conformance mode requires purpose=adapter_conformance")
    else:
        raise AdapterError(mode)
    return status


def validate_labels(doc: dict, episode_ids: set[str], mode: str) -> dict[str, int]:
    """Validates the whole label file and RETURNS LABELS ONLY FOR episode_ids (e.g. the validation partition)."""
    if doc.get("schema_version") != LABEL_SCHEMA or doc.get("objective_id") != OBJ:
        raise AdapterError("label file schema/objective mismatch")
    out = {}
    for r in doc["labels"]:
        if r["episode_id"] in out:
            raise AdapterError(f"duplicate label {r['episode_id']}")
        if r.get("y") not in (0, 1):
            raise AdapterError(f"label y must be 0/1: {r['episode_id']}")
        if mode == "independent":
            for f in ("verifier_role", "verification_method", "verified_utc", "evidence_ref"):
                if not r.get(f):
                    raise AdapterError(f"label {r['episode_id']} lacks {f} (criterion I4)")
            if r.get("population_complete") is not True:
                raise AdapterError(f"label {r['episode_id']}: verification must cover the whole population (I4)")
        out[r["episode_id"]] = int(r["y"])
    missing = sorted(episode_ids - set(out))
    if missing:
        raise AdapterError(f"{len(missing)} accepted episodes have no label, e.g. {missing[:3]}")
    return {e: out[e] for e in sorted(episode_ids)}


# ===================================================================================== partitions
def assign_partitions(group_ids) -> dict[str, str]:
    P = PROTOCOL["partitioning"]
    out = {}
    for g in sorted(set(map(str, group_ids))):
        u = int(hashlib.sha256(f"{P['salt']}|{g}".encode()).hexdigest()[:12], 16) / 16 ** 12
        out[g] = "validation" if u < P["fraction_validation"] else "confirmation"
    return out


# ===================================================================================== ObjectiveData
def to_objective_data(episodes: list[dict], source_name: str) -> ObjectiveData:
    specs = frozen_specs()
    n, m = len(episodes), len(specs)
    values = np.zeros((n, m), dtype=int)
    sec, rec, byt = np.zeros((n, m)), np.zeros((n, m)), np.zeros((n, m))
    priv, prov = [], []
    for i, ep in enumerate(episodes):
        prow, vrow = [], []
        for j, sp in enumerate(specs):
            o = ep["observations"][sp.action_id]
            values[i, j] = sp.outcomes.index(o["outcome"])
            sec[i, j], rec[i, j], byt[i, j] = o["acquisition_seconds"], o["records"], o["bytes_read"]
            prow.append(list(o.get("privacy_categories", [])))
            vrow.append({"timestamp_utc": o.get("timestamp_utc", ""), "scope": o.get("scope", ep["episode_id"]),
                         "raw_artifact_ref": o.get("raw_artifact_ref", ""), "parser": o.get("parser", ""),
                         "collector": o.get("parser", ""), "assessment_time_ms": ep.get("assessment_time_ms")})
        priv.append(prow)
        prov.append(vrow)
    ids = np.array([f"{ep['episode_id']}|{OBJ}" for ep in episodes])
    groups = np.array([str(ep["group_id"]) for ep in episodes])
    full_pol = np.array([[specs[j].polarity[values[i, j]] for j in range(m)] for i in range(n)])
    conflict = (full_pol == 1).any(1) & (full_pol == -1).any(1) if n else np.zeros(0, bool)
    return ObjectiveData("iam_iv", OBJ, specs, ids, groups, {"conflict": conflict}, "categorical", values, sec, rec, byt,
                         priv, prov, source_name)


# ===================================================================================== frozen model
def frozen_dev() -> dict:
    """Deterministic rebuild of the frozen Stage-2 model; refuses to proceed unless the posterior fingerprint matches."""
    C = S.cfg()
    dev = S.develop("iam", OBJ, C)
    mdl = dev["primary"]
    K = FREEZE["evidence_model"]["K"]
    specs = frozen_specs()
    lines = []
    for combo in itertools.product(*[range(-1, k) for k in K]):
        ev = tuple((j, c) for j, c in enumerate(combo) if c >= 0)
        state = ";".join("-" if c < 0 else specs[j].outcomes[c] for j, c in enumerate(combo))
        lines.append(f"{state}\t{float(mdl.posterior(ev)).hex()}")
    fp = hashlib.sha256("\n".join(lines).encode()).hexdigest()
    if fp != FREEZE["evidence_model"]["posterior_fingerprint_sha256"] or mdl.model_id != FREEZE["evidence_model"]["model_id"]:
        raise AdapterError("rebuilt evidence model does not match the frozen fingerprint - run void")
    cm = json.loads((IV / "frozen_cost_model.json").read_text(encoding="utf-8"))
    if not (np.allclose(cm["C"], dev["cost"].C, rtol=0, atol=0) and np.allclose(cm["D"], dev["cost"].D, rtol=0, atol=0)):
        raise AdapterError("cost model differs from the frozen cost model")
    dev["_C"] = C
    dev["_fingerprint"] = fp
    return dev


def method_specs(C: dict) -> list:
    keep = set(PRIMARY_TAU)
    return [s for s in S.suite(C, LOSS, LAM, MU, NU, "main", 20) if s.name in keep]


# ===================================================================================== gates
def gate(dev: dict, data: ObjectiveData, y: np.ndarray, groups: np.ndarray) -> dict:
    """Original stage2-adequacy-1.0 gate + prospectively frozen operating-point gate on the VALIDATION partition."""
    C = dev["_C"]
    pol = C["adequacy"]
    ctx = S.partition_context(dev, data)
    mdl = ctx.models["primary"]
    p = np.array([mdl.posterior(tuple((j, int(ctx.codes[i, j])) for j in range(data.m))) for i in range(data.n)])
    ref = dev["prevalence_satisfied_dev"]
    m = AQ.point_metrics(y, p, ref, pol["ece_bins"])
    boot = AQ.group_bootstrap(y, p, groups, ref, pol["bootstrap"]["n_resamples"], pol["bootstrap"]["seed"],
                              pol["bootstrap"]["confidence"], pol["ece_bins"])
    gwv = int(len(set(groups[y == 0])))
    dec = AQ.decide(dev["primary"].model_id, m, boot, pol, dev["selection"]["selected_calibrator"], groups_with_violation=gwv)
    viol = y == 0
    tp = int(((p < 0.5) & viol).sum())
    op1 = (m["sensitivity_violated"] >= 0.50) if not np.isnan(m["sensitivity_violated"]) else False
    mcc_lo = boot["ci"]["MCC"][0]
    op2 = (not np.isnan(mcc_lo)) and mcc_lo > 0
    revised = dec.status if dec.status != AQ.VALIDATED else (AQ.VALIDATED if (op1 and op2) else AQ.RESTRICTED)
    return {"model_id": dec.model_id, "policy_versions": {"original": dec.policy_version, "revised": "stage2-adequacy-1.0 + operating-point-1.0"},
            "n": int(data.n), "n_violated": int(viol.sum()), "n_satisfied": int((~viol).sum()), "n_groups": boot["n_groups"],
            "groups_with_violation": gwv,
            "original_status": dec.status, "original_reason": dec.reason, "original_failed_conditions": list(dec.failed_conditions),
            "metrics": {k: (None if isinstance(v, float) and np.isnan(v) else v) for k, v in m.items()},
            "ci": {k: list(v) for k, v in boot["ci"].items()},
            "OP1_sensitivity_ge_0.50": bool(op1), "TP_violation_flagged": tp, "OP2_MCC_ci_low_gt_0": bool(op2), "MCC_ci_low": mcc_lo,
            "revised_status": revised,
            "revised_reason": dec.reason if dec.status != AQ.VALIDATED else ("ALL_CONDITIONS_MET" if revised == AQ.VALIDATED else "OPERATING_POINT_INADEQUATE"),
            "autonomous_assurance_permitted": revised == AQ.VALIDATED,
            "predictions": p}


# ===================================================================================== label-free decision rows
def decision_rows(dev: dict, data: ObjectiveData, taus: dict, threshold_set: str) -> pd.DataFrame:
    """Runs every method on the evidence WITHOUT labels and records its operating point at the given thresholds."""
    C = dev["_C"]
    ctx = S.partition_context(dev, data)
    cm = json.loads((IV / "frozen_cost_model.json").read_text(encoding="utf-8"))
    Cv, Dv = np.array(cm["C"]), np.array(cm["D"])
    cat = [set(cm["catalogue_privacy"][a]) for a in cm["actions"]]
    idx = np.arange(data.n)
    rows = []
    for spec in method_specs(C):
        trs = S.trajectories(ctx, spec, idx, None)
        tau = taus[spec.name]
        for tr, i in zip(trs, idx):
            op = truncate(tr, spec.cfg, tau, None)
            acts = [s["action_index"] for s in tr["steps"][:op["n_acquisitions"]]]
            pcat = set().union(*[cat[a] for a in acts]) if acts else set()
            rows.append({"episode_id": tr["episode_id"], "group": str(data.groups[i]), "method": spec.name, "threshold_set": threshold_set,
                         "tau": tau, "decision": op["decision"], "belief": op["belief"], "reason": op["reason"],
                         "n_acq": op["n_acquisitions"], "actions": "|".join(data.actions[a].action_id for a in acts),
                         "cost_inv": float(Cv[acts].sum()) if acts else 0.0, "delay_inv": float(Dv[acts].sum()) if acts else 0.0,
                         "privacy_inv": len(pcat) / 10.0,
                         "cost_meas": op["cost"], "delay_meas": op["delay"], "privacy_meas": len(op["privacy_categories"]) / 10.0,
                         "records": op["records"], "bytes": op["bytes"], "seconds": op["seconds"]})
    return pd.DataFrame(rows)


def secondary_taus(dev: dict, data_val: ObjectiveData, y_val: np.ndarray, g_val: np.ndarray) -> dict:
    """Pre-specified SECONDARY thresholds: frozen tune() rule on the VALIDATION partition only."""
    C = dev["_C"]
    ctx = S.partition_context(dev, data_val)
    S.CONFLICT["flags"] = data_val.strata.get("conflict")
    chosen, _, _ = S.tune(ctx, method_specs(C), y_val, g_val, LOSS, LAM, MU, NU, C)
    return chosen


def enforce(rows: pd.DataFrame, revised_status: str) -> pd.DataFrame:
    """Enforced operational view: a non-VALIDATED model releases no autonomous decision and acquires nothing."""
    e = rows.copy()
    e["view"] = "enforced"
    if revised_status == AQ.VALIDATED:
        return e
    for c in ("ungated_decision", "ungated_n_acq"):
        e[c] = rows["decision" if c == "ungated_decision" else "n_acq"]
    e["decision"] = "HumanReview"
    e["reason"] = "MODEL_ADEQUACY_RESTRICTED" if revised_status == AQ.RESTRICTED else "MODEL_ADEQUACY_UNSUPPORTED"
    for c in ("n_acq", "cost_inv", "delay_inv", "privacy_inv", "cost_meas", "delay_meas", "privacy_meas", "records", "bytes", "seconds"):
        e[c] = 0
    e["actions"] = ""
    return e


# ===================================================================================== scoring and analysis
def score(rows: pd.DataFrame, labels: dict[str, int]) -> pd.DataFrame:
    s = rows.copy()
    s["y"] = s["episode_id"].str.rsplit("|", n=1).str[0].map(labels).astype(int)
    a, n, h = (s["decision"] == "Assured"), (s["decision"] == "NotAssured"), (s["decision"] == "HumanReview")
    s["loss_fa"] = np.where(a & (s["y"] == 0), 10.0, 0.0)
    s["loss_fna"] = np.where(n & (s["y"] == 1), 2.0, 0.0)
    s["loss_hr"] = np.where(h, 1.0, 0.0)
    s["loss"] = s["loss_fa"] + s["loss_fna"] + s["loss_hr"]
    return s


def _per_method(df: pd.DataFrame, method: str, scale: str) -> pd.DataFrame:
    x = df[df["method"].str.replace(r"\[s\d+\]", "", regex=True) == method].copy()
    for k, v in (("assured_f", "Assured"), ("notassured_f", "NotAssured"), ("hr_f", "HumanReview")):
        x[k] = (x["decision"] == v).astype(float)
    x["cost"], x["privacy"], x["delay"] = x[f"cost_{scale}"], x[f"privacy_{scale}"], x[f"delay_{scale}"]
    keys = ["episode_id", "group", "y"]
    agg = {c: (c, "mean") for c in ("loss", "loss_fa", "loss_fna", "loss_hr", "n_acq", "cost", "privacy", "delay", "assured_f", "notassured_f", "hr_f")}
    return x.groupby(keys, as_index=False).agg(**agg)   # Random: mean over the 20 seeds per episode; others: identity


def _indicators(x: pd.DataFrame) -> pd.DataFrame:
    v = (x["y"] == 0).astype(float)
    burden = LAM * x["cost"] + MU * x["privacy"] + NU * x["delay"]
    return pd.DataFrame({"group": x["group"].astype(str), "n": 1.0, "viol": v, "unsafe": x["assured_f"] * v, "assured": x["assured_f"],
                         "auto": 1 - x["hr_f"], "hr": x["hr_f"], "loss": x["loss"], "loss_fa": x["loss_fa"], "loss_fna": x["loss_fna"],
                         "loss_hr": x["loss_hr"], "nacq": x["n_acq"], "cost": x["cost"], "privacy": x["privacy"], "delay": x["delay"],
                         "burden": burden, "combined": x["loss"] + burden})


def _from_sums(Sm: dict) -> dict:
    def div(a, b):
        a, b = np.asarray(a, float), np.asarray(b, float)
        with np.errstate(invalid="ignore", divide="ignore"):
            return np.where(b > 0, a / np.where(b > 0, b, 1), np.nan)
    n = Sm["n"]
    return {"mean_acquisitions": div(Sm["nacq"], n), "UAR": div(Sm["unsafe"], Sm["viol"]), "FAA": div(Sm["unsafe"], Sm["assured"]),
            "coverage": div(Sm["auto"], n), "human_review_rate": div(Sm["hr"], n), "expected_loss": div(Sm["loss"], n),
            "loss_false_assurance": div(Sm["loss_fa"], n), "loss_false_non_assurance": div(Sm["loss_fna"], n),
            "loss_human_review": div(Sm["loss_hr"], n), "normalized_cost": div(Sm["cost"], n), "privacy_exposure": div(Sm["privacy"], n),
            "normalized_delay": div(Sm["delay"], n), "burden": div(Sm["burden"], n), "combined_loss_plus_burden": div(Sm["combined"], n)}


def wilson(k: float, n: float, z: float = 1.959963984540054) -> tuple[float, float]:
    if n <= 0:
        return (float("nan"), float("nan"))
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (max(0.0, c - h), min(1.0, c + h))


def analyze(scored: pd.DataFrame, scale: str = "inv") -> tuple[pd.DataFrame, pd.DataFrame]:
    """Per-method metrics with group-bootstrap CIs and paired AVOI - comparator differences (seed 20270601)."""
    methods = ["AVOI"] + COMPARATORS
    per = {m: _per_method(scored, m, scale) for m in methods}
    groups = sorted(set(scored["group"].astype(str)))
    W = np.random.default_rng(PAIRED_SEED).multinomial(len(groups), np.full(len(groups), 1 / len(groups)), size=NBOOT)
    G = {m: _indicators(per[m]).groupby("group").sum(numeric_only=True).reindex(groups, fill_value=0.0) for m in methods}
    rows, prs = [], []
    pts, bss = {}, {}
    for m in methods:
        g = G[m]
        pts[m] = {k: float(v) for k, v in _from_sums({c: g[c].sum() for c in g.columns}).items()}
        bss[m] = _from_sums({c: W @ g[c].to_numpy() for c in g.columns})
        nv, nu_, na = g["viol"].sum(), g["unsafe"].sum(), g["assured"].sum()
        r = {"method": m, "display": DISPLAY[m], "burden_scale": scale, "n_episodes": int(g["n"].sum()), "n_groups": len(groups),
             "n_violated": int(nv), "n_unsafe": float(nu_), "n_assured": float(na)}
        for k, v in pts[m].items():
            b = bss[m][k][np.isfinite(bss[m][k])]
            r[k] = v
            r[f"{k}_ci_low"], r[f"{k}_ci_high"] = (float(np.quantile(b, 0.025)), float(np.quantile(b, 0.975))) if b.size else (np.nan, np.nan)
        r["UAR_wilson_low"], r["UAR_wilson_high"] = wilson(nu_, nv)
        r["FAA_wilson_low"], r["FAA_wilson_high"] = wilson(nu_, na)
        rows.append(r)
    for c in COMPARATORS:
        if not (per["AVOI"][["episode_id", "y", "group"]].sort_values("episode_id").reset_index(drop=True)
                .equals(per[c][["episode_id", "y", "group"]].sort_values("episode_id").reset_index(drop=True))):
            raise AdapterError(f"episodes not matched for paired comparison AVOI vs {c}")
        for k in pts["AVOI"]:
            d = bss["AVOI"][k] - bss[c][k]
            d = d[np.isfinite(d)]
            pt = pts["AVOI"][k] - pts[c][k]
            lo, hi = (float(np.quantile(d, 0.025)), float(np.quantile(d, 0.975))) if d.size else (np.nan, np.nan)
            better_low = k not in ("coverage",)          # lower is better for every metric except coverage
            cls = "similar"
            if np.isfinite(lo) and (hi < 0 or lo > 0):
                cls = "better" if ((hi < 0) == better_low) else "worse"
            prs.append({"comparison": f"AVOI - {DISPLAY[c]}", "comparator": c, "metric": k, "burden_scale": scale,
                        "difference": pt, "ci_low": lo, "ci_high": hi, "AVOI_is": cls, "n_pairs": int(G["AVOI"]["n"].sum()),
                        "n_groups": len(groups)})
        nb = pts[c]["mean_acquisitions"]
        if nb > 0:
            with np.errstate(divide="ignore", invalid="ignore"):
                rr = bss["AVOI"]["mean_acquisitions"] / bss[c]["mean_acquisitions"] - 1
            rr = rr[np.isfinite(rr)]
            prs.append({"comparison": f"AVOI - {DISPLAY[c]}", "comparator": c, "metric": "relative_change_acquisitions", "burden_scale": scale,
                        "difference": pts["AVOI"]["mean_acquisitions"] / nb - 1, "ci_low": float(np.quantile(rr, 0.025)),
                        "ci_high": float(np.quantile(rr, 0.975)), "AVOI_is": "n/a", "n_pairs": int(G["AVOI"]["n"].sum()), "n_groups": len(groups)})
    return pd.DataFrame(rows), pd.DataFrame(prs)


def primary_endpoints(per: pd.DataFrame, pairs: pd.DataFrame, gate_rec: dict, support_ok: bool) -> dict:
    """Hierarchical P1 -> P2 -> P3 exactly as pre-specified; not tested unless revised gate VALIDATED and support met."""
    if not gate_rec["autonomous_assurance_permitted"] or not support_ok:
        return {"tested": False, "reason": "revised gate not VALIDATED" if not gate_rec["autonomous_assurance_permitted"] else "confirmation support not met"}
    a = per[per["method"] == "AVOI"].iloc[0]
    p1 = bool(a["UAR_wilson_high"] <= 0.10)
    acq = pairs[(pairs["comparator"] == "B4-InformationGain") & (pairs["metric"] == "mean_acquisitions")].iloc[0]
    j = pairs[(pairs["comparator"] == "B4-InformationGain") & (pairs["metric"] == "combined_loss_plus_burden")].iloc[0]
    p2 = p1 and bool(acq["ci_high"] < 0)
    p3 = p2 and bool(j["ci_high"] < 0)
    return {"tested": True,
            "P1_safety": {"UAR": a["UAR"], "wilson_high": a["UAR_wilson_high"], "criterion": "<= 0.10", "met": p1},
            "P2_efficiency": {"tested": p1, "difference": acq["difference"], "ci": [acq["ci_low"], acq["ci_high"]], "met": p2},
            "P3_net_value": {"tested": p2, "difference": j["difference"], "ci": [j["ci_low"], j["ci_high"]],
                             "compensation_demonstrated": p3}}


def confirmation_support(scored: pd.DataFrame) -> dict:
    a = scored[scored["method"] == "AVOI"]
    nv, ns = int((a["y"] == 0).sum()), int((a["y"] == 1).sum())
    ng, ngv = a["group"].nunique(), a.loc[a["y"] == 0, "group"].nunique()
    return {"n_violated": nv, "n_satisfied": ns, "n_groups": int(ng), "groups_with_violation": int(ngv),
            "met": nv >= 40 and ns >= 40 and ng >= 15 and ngv >= 8}
