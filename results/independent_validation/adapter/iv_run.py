"""Sequenced runner for the AVOI independent validation (protocol avoi-iv-1.0). Every step appends to a hash-chained
ledger (ledger.jsonl) in the run directory and refuses to run unless its predecessor step is in the ledger.

  python iv_run.py commit  --run DIR --evidence E.json --labels L.json --attestation A.json [--mode independent|conformance]
        hashes the three files (labels are NOT read), validates evidence + attestation, applies pre-unseal exclusions,
        assigns partitions -> episode_flow.csv, partition_assignment.csv
  python iv_run.py gate    --run DIR      unseals VALIDATION labels only; both gates -> gate_decision.json;
                                          secondary thresholds (frozen tune() on validation) -> secondary_thresholds.json
  python iv_run.py decide  --run DIR      runs every method on CONFIRMATION evidence, label-free -> confirmation_decisions.csv.gz
  python iv_run.py score   --run DIR      unseals CONFIRMATION labels; scores the written decisions; pre-specified analysis
                                          -> iv_results_per_method.csv, iv_paired_differences.csv, iv_primary_endpoints.json,
                                             iv_tables.md, fig_iv1_gate.(pdf|png), fig_iv2_paired.(pdf|png)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import iv_adapter as A  # noqa: E402

STEPS = ["commit", "gate", "decide", "score"]


# ===================================================================================== ledger
class Ledger:
    def __init__(self, run: Path):
        self.path = run / "ledger.jsonl"
        self.entries = [json.loads(x) for x in self.path.read_text(encoding="utf-8").splitlines()] if self.path.exists() else []
        prev = "0" * 64
        for e in self.entries:
            body = {k: v for k, v in e.items() if k != "entry_sha256"}
            if e["prev_sha256"] != prev or hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest() != e["entry_sha256"]:
                raise A.AdapterError("ledger hash chain broken - run void")
            prev = e["entry_sha256"]
        self.head = prev

    def steps(self):
        return [e["step"] for e in self.entries]

    def require(self, step: str):
        i = STEPS.index(step)
        done = self.steps()
        if step in done:
            raise A.AdapterError(f"step '{step}' already recorded; steps are not repeatable")
        if i > 0 and STEPS[i - 1] not in done:
            raise A.AdapterError(f"step '{step}' requires '{STEPS[i - 1]}' first (ledger has {done})")

    def get(self, step: str) -> dict:
        return next(e for e in self.entries if e["step"] == step)

    def append(self, step: str, payload: dict):
        body = {"step": step, "utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "prev_sha256": self.head,
                "protocol_sha256": A.FREEZE["protocol_sha256"], **payload}
        body["entry_sha256"] = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(body, sort_keys=True) + "\n")
        self.entries.append(body)
        self.head = body["entry_sha256"]


def _check_hash(path: str, expected: str):
    if A.sha256_file(Path(path)) != expected:
        raise A.AdapterError(f"{path} changed since commit - run void")


def _load_split(run: Path, led: Ledger):
    c = led.get("commit")
    _check_hash(c["evidence_path"], c["evidence_sha256"])
    doc = json.loads(Path(c["evidence_path"]).read_text(encoding="utf-8"))
    ok, _ = A.validate_evidence(doc)
    part = pd.read_csv(run / "partition_assignment.csv", dtype=str)
    _check_hash(str(run / "partition_assignment.csv"), c["partition_sha256"])
    pmap = dict(zip(part["group_id"], part["partition"]))
    val = [e for e in ok if pmap[str(e["group_id"])] == "validation"]
    conf = [e for e in ok if pmap[str(e["group_id"])] == "confirmation"]
    return c, val, conf, doc


def _labels(c: dict, ids: set[str]) -> dict:
    _check_hash(c["labels_path"], c["labels_sha256"])
    return A.validate_labels(json.loads(Path(c["labels_path"]).read_text(encoding="utf-8")), ids, c["mode"])


ADAPTER_FILES = ["iv_adapter.py", "iv_run.py", "schema_evidence_export.json", "schema_ground_truth.json",
                 "schema_independence_attestation.json", "outcome_mapping_IAM-02.md"]


def verify_adapter_freeze(mode: str) -> dict:
    """Independent mode runs only with the adapter exactly as frozen after the conformance test (adapter_freeze_record.json)."""
    here = Path(__file__).resolve().parent
    cur = {f: A.sha256_file(here / f) for f in ADAPTER_FILES}
    rec_path = here / "adapter_freeze_record.json"
    if mode == "independent":
        if not rec_path.exists():
            raise A.AdapterError("adapter_freeze_record.json missing - adapter not frozen")
        rec = json.loads(rec_path.read_text(encoding="utf-8"))
        bad = [f for f in ADAPTER_FILES if rec["file_sha256"].get(f) != cur[f]]
        if bad or not rec.get("conformance_all_pass"):
            raise A.AdapterError(f"adapter differs from its frozen version (or conformance not passed): {bad}")
    return cur


# ===================================================================================== steps
def commit(run: Path, evidence: str, labels: str, attestation: str, mode: str, partition_override: dict | None = None):
    run.mkdir(parents=True, exist_ok=True)
    led = Ledger(run)
    led.require("commit")
    adapter_hashes = verify_adapter_freeze(mode)
    att = json.loads(Path(attestation).read_text(encoding="utf-8"))
    status = A.check_attestation(att, mode)
    doc = json.loads(Path(evidence).read_text(encoding="utf-8"))
    ok, excl = A.validate_evidence(doc)
    if partition_override is not None and mode != "conformance":
        raise A.AdapterError("partition override is permitted only in conformance mode")
    pmap = partition_override or A.assign_partitions([e["group_id"] for e in ok])
    flow = pd.DataFrame([{"episode_id": e["episode_id"], "group_id": e["group_id"], "status": "accepted", "reason": "",
                          "partition": pmap[str(e["group_id"])]} for e in ok] +
                        [{**x, "status": "excluded_pre_unseal", "partition": ""} for x in excl])
    flow.to_csv(run / "episode_flow.csv", index=False)
    pd.DataFrame(sorted(pmap.items()), columns=["group_id", "partition"]).to_csv(run / "partition_assignment.csv", index=False)
    led.append("commit", {"mode": mode, "attestation_status": status, "adapter_sha256": adapter_hashes,
                          "evidence_path": str(Path(evidence).resolve()),
                          "labels_path": str(Path(labels).resolve()), "attestation_path": str(Path(attestation).resolve()),
                          "evidence_sha256": A.sha256_file(Path(evidence)), "labels_sha256": A.sha256_file(Path(labels)),
                          "attestation_sha256": A.sha256_file(Path(attestation)),
                          "collector_code_sha256": doc["collector_code_sha256"], "environment_id": doc["environment_id"],
                          "n_accepted": len(ok), "n_excluded": len(excl),
                          "partition_rule": "override (conformance only)" if partition_override else A.PROTOCOL["partitioning"]["rule"],
                          "partition_sha256": A.sha256_file(run / "partition_assignment.csv"),
                          "episode_flow_sha256": A.sha256_file(run / "episode_flow.csv")})


def gate(run: Path, dev: dict | None = None):
    led = Ledger(run)
    led.require("gate")
    c, val, _, _ = _load_split(run, led)
    y = _labels(c, {e["episode_id"] for e in val})                       # VALIDATION labels only
    data = A.to_objective_data(val, c["environment_id"])
    yv = np.array([y[e["episode_id"]] for e in val])
    dev = dev or A.frozen_dev()
    g = A.gate(dev, data, yv, data.groups)
    pd.DataFrame({"episode_id": data.episode_ids, "group": data.groups, "y": yv, "p_satisfied": g.pop("predictions")}).to_csv(
        run / "validation_predictions.csv", index=False)
    (run / "gate_decision.json").write_text(json.dumps(g, indent=1, default=float), encoding="utf-8")
    sec = A.secondary_taus(dev, data, yv, data.groups)
    (run / "secondary_thresholds.json").write_text(json.dumps(sec, indent=1), encoding="utf-8")
    led.append("gate", {"gate_sha256": A.sha256_file(run / "gate_decision.json"), "original_status": g["original_status"],
                        "revised_status": g["revised_status"], "secondary_thresholds_sha256": A.sha256_file(run / "secondary_thresholds.json"),
                        "model_fingerprint": dev["_fingerprint"]})
    return dev


def decide(run: Path, dev: dict | None = None):
    led = Ledger(run)
    led.require("decide")
    c, _, conf, _ = _load_split(run, led)
    sec = json.loads((run / "secondary_thresholds.json").read_text(encoding="utf-8"))
    data = A.to_objective_data(conf, c["environment_id"])
    dev = dev or A.frozen_dev()
    rows = pd.concat([A.decision_rows(dev, data, A.PRIMARY_TAU, "primary_frozen_stage2"),
                      A.decision_rows(dev, data, sec, "secondary_validation_retuned")], ignore_index=True)
    rows.to_csv(run / "confirmation_decisions.csv.gz", index=False, compression="gzip")
    led.append("decide", {"decisions_sha256": A.sha256_file(run / "confirmation_decisions.csv.gz"), "n_rows": len(rows),
                          "labels_read": False})
    return dev


def score(run: Path):
    led = Ledger(run)
    led.require("score")
    c, _, conf, _ = _load_split(run, led)
    _check_hash(str(run / "confirmation_decisions.csv.gz"), led.get("decide")["decisions_sha256"])
    _check_hash(str(run / "gate_decision.json"), led.get("gate")["gate_sha256"])
    g = json.loads((run / "gate_decision.json").read_text(encoding="utf-8"))
    y = _labels(c, {e["episode_id"] for e in conf})                      # CONFIRMATION labels unsealed now
    rows = pd.read_csv(run / "confirmation_decisions.csv.gz")
    status = g["revised_status"]
    shadow = status != "VALIDATED"
    per_all, pair_all, out_rows = [], [], []
    for ts in ("primary_frozen_stage2", "secondary_validation_retuned"):
        r = rows[rows["threshold_set"] == ts]
        views = ([("enforced", A.enforce(r, status)), ("diagnostic_shadow_mode", r.assign(view="diagnostic_shadow_mode"))] if shadow
                 else [("autonomous", r.assign(view="autonomous"))])     # VALIDATED: enforced view == autonomous view
        for vname, v in views:
            s = A.score(v, y)
            out_rows.append(s)
            if vname == "enforced" and shadow:
                continue                       # all methods identical (HumanReview, no acquisition): reported as one line in tables
            for scale in ("inv", "meas"):
                per, pairs = A.analyze(s, scale)
                lab = {"threshold_set": ts, "view": vname,
                       "label": "DIAGNOSTIC SHADOW-MODE EVALUATION - not autonomous assurance" if shadow else "autonomous (revised gate VALIDATED)"}
                per_all.append(per.assign(**lab)); pair_all.append(pairs.assign(**lab))
    scored = pd.concat(out_rows, ignore_index=True)
    scored.to_csv(run / "confirmation_scored.csv.gz", index=False, compression="gzip")
    per = pd.concat(per_all, ignore_index=True)
    pairs = pd.concat(pair_all, ignore_index=True)
    per.to_csv(run / "iv_results_per_method.csv", index=False)
    pairs.to_csv(run / "iv_paired_differences.csv", index=False)
    sup = A.confirmation_support(scored[(scored["threshold_set"] == "primary_frozen_stage2")])
    pm = per[(per["threshold_set"] == "primary_frozen_stage2") & (per["burden_scale"] == "inv")]
    pp = pairs[(pairs["threshold_set"] == "primary_frozen_stage2") & (pairs["burden_scale"] == "inv")]
    ep = A.primary_endpoints(pm, pp, g, sup["met"])
    ep["confirmation_support"] = sup
    (run / "iv_primary_endpoints.json").write_text(json.dumps(ep, indent=1, default=float), encoding="utf-8")
    write_tables(run, g, per, pairs, ep, c)
    figures(run, g, pairs, c["mode"])
    led.append("score", {f: A.sha256_file(run / f) for f in ("iv_results_per_method.csv", "iv_paired_differences.csv",
                                                             "iv_primary_endpoints.json", "iv_tables.md")})


# ===================================================================================== reporting
def _f(x, d=3):
    return "n/a" if x is None or (isinstance(x, float) and not np.isfinite(x)) else f"{x:.{d}f}"


def write_tables(run: Path, g: dict, per: pd.DataFrame, pairs: pd.DataFrame, ep: dict, c: dict):
    banner = ("> **ADAPTER CONFORMANCE DRY RUN on Stage-2 INTERNAL data - NOT independent validation. Do not cite as results.**\n\n"
              if c["mode"] == "conformance" else "")
    L = [f"# Independent validation tables (protocol {A.PROTOCOL['protocol_version']})\n", banner,
         f"Environment: `{c['environment_id']}`; mode: {c['mode']}; evidence SHA-256 `{c['evidence_sha256'][:16]}...`\n",
         "## Table IV-A. Adequacy gates on the adequacy-validation partition\n",
         "The operating-point gate was a post hoc revision in the original study; here it was frozen prospectively before any data existed.\n",
         "| Quantity | Value | 95% CI | Threshold | Pass |", "|---|---|---|---|---|"]
    m, ci = g["metrics"], g["ci"]
    L += [f"| Episodes (violated / satisfied), groups (with violation) | {g['n_violated']} / {g['n_satisfied']}, {g['n_groups']} ({g['groups_with_violation']}) | | >=20 / >=20, >=10 (>=5) | {'yes' if 'sample_support' not in g['original_failed_conditions'] else 'no'} |",
          f"| AUROC (violation positive) | {_f(m.get('AUROC'))} | [{_f(ci['AUROC'][0])}, {_f(ci['AUROC'][1])}] | CI low > 0.50 | {'yes' if 'discrimination' not in g['original_failed_conditions'] else 'no'} |",
          f"| PR skill | {_f(m.get('PR_skill'))} | [{_f(ci['PR_skill'][0])}, {_f(ci['PR_skill'][1])}] | CI low > 0 | |",
          f"| Brier skill score | {_f(m.get('BSS'))} | | > 0 | {'yes' if 'calibration' not in g['original_failed_conditions'] else 'no'} |",
          f"| ECE (10 bins) | {_f(m.get('ECE'))} | | <= 0.10 | |",
          f"| Calibration slope | {_f(m.get('calibration_slope'))} | | [0.50, 1.50] | |",
          f"| **Original status** | **{g['original_status']}** ({g['original_reason']}) | | | |",
          f"| OP1 violated-class sensitivity | {_f(m.get('sensitivity_violated'))} ({g['TP_violation_flagged']}/{g['n_violated']}) | | >= 0.50 | {'yes' if g['OP1_sensitivity_ge_0.50'] else 'no'} |",
          f"| OP2 MCC | {_f(m.get('MCC'))} | [{_f(ci['MCC'][0])}, {_f(ci['MCC'][1])}] | CI low > 0 | {'yes' if g['OP2_MCC_ci_low_gt_0'] else 'no'} |",
          f"| **Revised status (governs)** | **{g['revised_status']}** ({g['revised_reason']}) | | | |", ""]
    for ts in ("primary_frozen_stage2", "secondary_validation_retuned"):
        p = per[(per["threshold_set"] == ts) & (per["burden_scale"] == "inv")]
        if p.empty:
            continue
        lab = p["label"].iloc[0]
        L += [f"## Table IV-B ({'PRIMARY: frozen Stage-2 thresholds' if ts.startswith('primary') else 'SECONDARY: thresholds re-tuned on validation'}). Confirmation results per method - {lab}\n",
              "Burden = 0.05 cost + 0.02 privacy + 0.02 delay on the platform-invariant (frozen development) scale; Human Review is counted only in the 10:2:1 loss. Group-bootstrap 95% CIs (seed 20270601); UAR and FAA with Wilson 95% CIs.\n",
              "| Method | Acquisitions | UAR (unsafe/violated) [Wilson] | FAA [Wilson] | Coverage | Human Review | Loss (FA + FNA + HR) | Cost | Privacy | Delay | Burden | Loss + burden |",
              "|---|---|---|---|---|---|---|---|---|---|---|---|"]
        for r in p.itertuples():
            L.append(f"| {r.display} | {_f(r.mean_acquisitions, 2)} [{_f(r.mean_acquisitions_ci_low, 2)}, {_f(r.mean_acquisitions_ci_high, 2)}] | "
                     f"{_f(r.UAR)} ({_f(r.n_unsafe, 1)}/{r.n_violated}) [{_f(r.UAR_wilson_low)}, {_f(r.UAR_wilson_high)}] | "
                     f"{_f(r.FAA)} [{_f(r.FAA_wilson_low)}, {_f(r.FAA_wilson_high)}] | {_f(r.coverage)} | {_f(r.human_review_rate)} | "
                     f"{_f(r.expected_loss)} ({_f(r.loss_false_assurance)} + {_f(r.loss_false_non_assurance)} + {_f(r.loss_human_review)}) | "
                     f"{_f(r.normalized_cost)} | {_f(r.privacy_exposure)} | {_f(r.normalized_delay)} | {_f(r.burden, 4)} | "
                     f"{_f(r.combined_loss_plus_burden)} [{_f(r.combined_loss_plus_burden_ci_low)}, {_f(r.combined_loss_plus_burden_ci_high)}] |")
        if g["revised_status"] != "VALIDATED":
            L.append("\nEnforced operational view (revised gate not VALIDATED): every method outputs HumanReview with 0 acquisitions; loss = 1.000, burden = 0, UAR = 0.")
        q = pairs[(pairs["threshold_set"] == ts) & (pairs["burden_scale"] == "inv")]
        L += ["", f"## Table IV-C ({ts}). Paired differences AVOI minus comparator (same episodes) - {lab}\n",
              "| Comparison | Acquisitions | Relative acquisitions | UAR | Coverage | Loss | Burden | Loss + burden |", "|---|---|---|---|---|---|---|---|"]
        for comp in q["comparison"].unique():
            z = q[q["comparison"] == comp].set_index("metric")

            def cell(k, d=3):
                if k not in z.index:
                    return "n/a"
                r = z.loc[k]
                tag = "" if r["AVOI_is"] in ("n/a", "similar") else f" ({r['AVOI_is']})"
                return f"{_f(r['difference'], d)} [{_f(r['ci_low'], d)}, {_f(r['ci_high'], d)}]{tag}"
            L.append(f"| {comp} | {cell('mean_acquisitions', 2)} | {cell('relative_change_acquisitions')} | {cell('UAR')} | {cell('coverage')} | "
                     f"{cell('expected_loss')} | {cell('burden', 4)} | {cell('combined_loss_plus_burden')} |")
        L.append("")
    L += ["## Pre-specified primary endpoints (hierarchical P1 -> P2 -> P3)\n", "```json", json.dumps(ep, indent=1, default=float), "```", ""]
    (run / "iv_tables.md").write_text("\n".join(L), encoding="utf-8")


def figures(run: Path, g: dict, pairs: pd.DataFrame, mode: str):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    INK, INK2, GRID = "#191919", "#666666", "#e6e6e6"
    GOOD, CRIT = "#0aac23", "#dc3c3d"
    COL = {"Information Gain": "#f47230", "Lookahead-2": "#00b894", "Fixed Checklist": "#f2a600", "All Evidence": "#ee7fac",
           "Random order (20 seeds)": "#008a17"}
    MARK = {"Information Gain": "s", "Lookahead-2": "D", "Fixed Checklist": "^", "All Evidence": "v", "Random order (20 seeds)": "P"}
    plt.rcParams.update({"font.size": 8.5, "axes.edgecolor": INK2, "axes.labelcolor": INK, "xtick.color": INK2, "ytick.color": INK2,
                         "font.family": "DejaVu Sans"})
    wm = "ADAPTER CONFORMANCE - Stage-2 internal data - NOT independent validation" if mode == "conformance" else None
    # Fig IV-1: gate quantities vs frozen thresholds
    m, ci = g["metrics"], g["ci"]
    items = [("AUROC", m.get("AUROC"), ci["AUROC"], 0.50, "CI low > 0.50"), ("PR skill", m.get("PR_skill"), ci["PR_skill"], 0.0, "CI low > 0"),
             ("MCC (OP2)", m.get("MCC"), ci["MCC"], 0.0, "CI low > 0"),
             ("Sensitivity, violated (OP1)", m.get("sensitivity_violated"), None, 0.50, ">= 0.50"),
             ("Brier skill score", m.get("BSS"), None, 0.0, "> 0")]
    fig, ax = plt.subplots(figsize=(6.6, 2.9))
    for k, (name, v, c, thr, rule) in enumerate(items):
        y = len(items) - 1 - k
        ok = (c[0] > thr) if c is not None else ((v >= thr) if "sensitivity" in name else (v > thr))
        col = GOOD if ok else CRIT
        if c is not None:
            ax.plot(c, [y, y], color=col, lw=2)
        ax.scatter([v], [y], s=46, color=col, edgecolor="white", lw=1.2, zorder=3, marker="o" if ok else "X")
        ax.plot([thr, thr], [y - 0.32, y + 0.32], color=INK, lw=1.2)
        ax.text(1.02, y, f"{'pass' if ok else 'FAIL'}  ({rule})", va="center", fontsize=7.5, color=INK, transform=ax.get_yaxis_transform())
    ax.set_yticks(range(len(items)))
    ax.set_yticklabels([x[0] for x in items][::-1])
    ax.set_xlim(-0.05, 1.05)
    ax.set_xlabel("Adequacy-validation value (dot), 95% group-bootstrap CI (bar)\nblack tick = frozen threshold", fontsize=8)
    ax.grid(axis="x", color=GRID, lw=0.6)
    ax.set_axisbelow(True)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    ax.set_title(f"Original gate: {g['original_status']}\nRevised operating-point gate (governs): {g['revised_status']}", fontsize=8.5, color=INK, loc="left")
    if wm:
        fig.text(0.5, 0.5, wm, ha="center", va="center", fontsize=10, color=CRIT, alpha=0.35, rotation=12)
    fig.tight_layout()
    fig.subplots_adjust(right=0.70)
    for ext in ("pdf", "png"):
        fig.savefig(run / f"fig_iv1_gate.{ext}", dpi=220)
    plt.close(fig)
    # Fig IV-2: paired differences (primary thresholds, platform-invariant burden)
    q = pairs[(pairs["threshold_set"] == "primary_frozen_stage2") & (pairs["burden_scale"] == "inv")]
    view = q["label"].iloc[0] if len(q) else ""
    mets = [("mean_acquisitions", "Acquisitions"), ("expected_loss", "Terminal loss (10:2:1)"), ("combined_loss_plus_burden", "Loss + burden")]
    fig, axes = plt.subplots(1, 3, figsize=(7.2, 2.7), sharey=True)
    comps = list(dict.fromkeys(q["comparison"]))
    for ax, (k, title) in zip(axes, mets):
        for i, comp in enumerate(comps):
            r = q[(q["comparison"] == comp) & (q["metric"] == k)].iloc[0]
            name = comp.replace("AVOI - ", "")
            y = len(comps) - 1 - i
            ax.plot([r["ci_low"], r["ci_high"]], [y, y], color=COL[name], lw=1.8)
            ax.scatter([r["difference"]], [y], color=COL[name], marker=MARK[name], s=40, edgecolor="white", lw=1.0, zorder=3)
        ax.axvline(0, color=INK, lw=0.9)
        ax.set_title(title, fontsize=8.5, color=INK)
        ax.grid(axis="x", color=GRID, lw=0.6)
        ax.set_axisbelow(True)
        for s in ("top", "right"):
            ax.spines[s].set_visible(False)
    axes[0].set_yticks(range(len(comps)))
    axes[0].set_yticklabels([c.replace("AVOI - ", "vs ") for c in comps][::-1])
    fig.supxlabel("AVOI minus comparator (paired, 95% group-bootstrap CI); < 0 favours AVOI", fontsize=8, color=INK2)
    fig.suptitle(f"Confirmation, frozen thresholds - {view}", fontsize=8.5, color=INK, x=0.01, ha="left")
    if wm:
        fig.text(0.5, 0.5, wm, ha="center", va="center", fontsize=10, color=CRIT, alpha=0.35, rotation=12)
    fig.tight_layout()
    for ext in ("pdf", "png"):
        fig.savefig(run / f"fig_iv2_paired.{ext}", dpi=220)
    plt.close(fig)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("step", choices=STEPS)
    ap.add_argument("--run", required=True)
    ap.add_argument("--evidence"); ap.add_argument("--labels"); ap.add_argument("--attestation")
    ap.add_argument("--mode", default="independent", choices=["independent", "conformance"])
    a = ap.parse_args()
    run = Path(a.run)
    if a.step == "commit":
        commit(run, a.evidence, a.labels, a.attestation, a.mode)
    else:
        {"gate": gate, "decide": decide, "score": score}[a.step](run)
    print(f"{a.step}: done; ledger head {Ledger(run).head[:16]}")


if __name__ == "__main__":
    main()
