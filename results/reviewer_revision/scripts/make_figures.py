"""Reviewer-revision figures. Every figure is drawn ONLY from a CSV that is written next to it (figures/<name>.csv),
which in turn is a subset/reshape of the reviewer_revision CSVs or of the frozen Stage-2/Stage-3 curve files.
Nothing is simulated. Outputs: results/reviewer_revision/figures/<name>.{csv,pdf,png}.

Not redrawn: adaptive-vs-frozen loss by objective (already panel D of Manuscript/figures/adaptive_next_evidence_selection.png);
fig5 shows only the NEW per-mechanism breakdown.
"""
from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

ROOT = Path(__file__).resolve().parents[3]
RR = ROOT / "results" / "reviewer_revision"
FIG = RR / "figures"
FIG.mkdir(exist_ok=True)

INK, INK2, GRID = "#191919", "#666666", "#e6e6e6"
METHOD_COLOR = {"AVOI": "#257de0", "Information Gain": "#f47230", "Lookahead-2": "#00b894", "Checklist": "#f2a600",
                "All Evidence": "#ee7fac"}
METHOD_MARK = {"AVOI": "o", "Information Gain": "s", "Lookahead-2": "D", "Checklist": "^", "All Evidence": "v"}
STATUS_GOOD, STATUS_CRIT, NEUTRAL = "#0aac23", "#dc3c3d", "#9c9c9c"
IAM4 = ["IAM-02-TERM-DISABLED", "IAM-03-PRIV-AUTHZ", "IAM-04-DORMANT", "IAM-06-ACCESS-REVIEW"]
CODE = {"AVOI": "AVOI", "B4-InformationGain": "Information Gain", "B7b-Lookahead2VOI": "Lookahead-2",
        "B1-FixedChecklist": "Checklist", "B0-AllEvidence": "All Evidence"}

plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 8, "axes.edgecolor": INK2, "axes.labelcolor": INK2,
                     "xtick.color": INK2, "ytick.color": INK2, "axes.titlesize": 8.5, "axes.titlecolor": INK,
                     "axes.spines.top": False, "axes.spines.right": False, "axes.grid": True, "grid.color": GRID,
                     "grid.linewidth": 0.6, "axes.axisbelow": True, "legend.frameon": False, "savefig.dpi": 300})


def save(fig, name, src: pd.DataFrame):
    src.to_csv(FIG / f"{name}.csv", index=False)
    for ext in ("pdf", "png"):
        fig.savefig(FIG / f"{name}.{ext}", bbox_inches="tight")
    plt.close(fig)
    print("wrote", name, len(src), "source rows")


# ---------------------------------------------------------------- Fig 1: operating-point safety and eligibility
def fig1():
    d = pd.read_csv(RR / "operating_point_adequacy.csv")
    d["label"] = d["stage"].str.replace("Stage ", "S").str.replace(" WP", "-WP") + "  " + d["objective"]
    d = d.iloc[::-1].reset_index(drop=True)
    src = d[["stage", "domain", "objective", "n_validation", "n_violated", "TP_violation_flagged", "sensitivity_violated",
             "sens_wilson_low", "sens_wilson_high", "MCC", "MCC_ci_low", "MCC_ci_high", "original_status", "revised_status"]]
    fig, axes = plt.subplots(1, 2, figsize=(7.2, 4.6), sharey=True, gridspec_kw={"wspace": 0.08})
    y = np.arange(len(d))

    def style(r):
        if r.original_status == "VALIDATED" and r.revised_status == "VALIDATED":
            return STATUS_GOOD, "o", "fill"
        if r.original_status == "VALIDATED" and r.revised_status != "VALIDATED":
            return STATUS_CRIT, "X", "fill"
        return NEUTRAL, "o", "none"

    for ax, (v, lo, hi, thr, title, xl) in zip(axes, [
            ("sensitivity_violated", "sens_wilson_low", "sens_wilson_high", 0.5,
             "A. Violated-class sensitivity at p<0.5\n(Wilson 95% CI)", "sensitivity (violations flagged / violations)"),
            ("MCC", "MCC_ci_low", "MCC_ci_high", 0.0, "B. MCC\n(group-bootstrap 95% CI)", "Matthews correlation coefficient")]):
        for i, r in d.iterrows():
            c, m, f = style(r)
            if pd.isna(r[v]):
                ax.text(0.02 if thr else -0.95, i, "n/a (0 violated)", va="center", fontsize=6.5, color=INK2)
                continue
            if pd.notna(r[lo]):
                ax.plot([r[lo], r[hi]], [i, i], color=c, lw=1.6, solid_capstyle="round")
            ax.scatter(r[v], i, s=34, marker=m, facecolor=c if f == "fill" else "white", edgecolor=c, lw=1.4, zorder=3)
        ax.axvline(thr, color=INK, lw=0.9, ls="--")
        ax.set_title(title, loc="left")
        ax.set_xlabel(xl)
        ax.grid(axis="y", visible=False)
    axes[0].set_xlim(-0.02, 1.02)
    axes[1].set_xlim(-1.0, 1.02)
    axes[0].set_ylim(-0.7, len(d) + 0.2)
    axes[0].text(0.51, len(d) - 0.35, "OP1 >= 0.50", fontsize=6.5, color=INK)
    axes[1].text(0.02, len(d) - 0.35, "OP2: CI low > 0", fontsize=6.5, color=INK)
    axes[0].set_yticks(y, [f"{lab}   [n_viol={int(n)}]" for lab, n in zip(d["label"], d["n_violated"])], fontsize=6.8)
    for i, r in d.iterrows():
        tag = "VALIDATED -> RESTRICTED" if (r.original_status == "VALIDATED" and r.revised_status != "VALIDATED") else r.revised_status
        axes[1].text(1.06, i, tag, va="center", fontsize=6.5, color=INK if "->" in tag else INK2,
                     fontweight="bold" if "->" in tag else "normal", transform=axes[1].get_yaxis_transform())
    h = [plt.Line2D([], [], marker="o", ls="", mfc=STATUS_GOOD, mec=STATUS_GOOD, label="validated under both gates"),
         plt.Line2D([], [], marker="X", ls="", mfc=STATUS_CRIT, mec=STATUS_CRIT, label="validated originally, restricted under revised gate"),
         plt.Line2D([], [], marker="o", ls="", mfc="white", mec=NEUTRAL, label="restricted / unsupported under original gate")]
    fig.legend(handles=h, loc="lower center", ncol=3, fontsize=6.8, bbox_to_anchor=(0.5, -0.06))
    fig.suptitle("Operating-point adequacy on the validation partitions (revised gate = original gate AND OP1 AND OP2; post hoc)",
                 fontsize=8.5, color=INK, x=0.02, ha="left", y=0.99)
    save(fig, "fig1_operating_point_eligibility", src)


# ---------------------------------------------------------------- Fig 2: UAR vs coverage
def wilson(k, n, z=1.959964):
    if n == 0:
        return np.nan, np.nan
    p = k / n
    den = 1 + z * z / n
    c = (p + z * z / (2 * n)) / den
    h = z * np.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return max(0.0, c - h), min(1.0, c + h)


def fig2():
    iam = pd.concat([pd.read_csv(ROOT / f"results/stage2/raw/raw/curves_iam_{o}.csv.gz") for o in IAM4])
    iam = iam[iam["experiment"] == "primary"]
    cert = pd.read_csv(ROOT / "results/stage3/raw/wp2_cert/curves.csv.gz")
    rows = []
    for scope, c in [("IAM-original (4 objectives, confirmation, pooled at common tau)", iam), ("CERT-original (confirmation)", cert)]:
        c = c[c["method"].isin(CODE)]
        g = c.groupby(["method", "tau"], as_index=False)[["n", "n_viol", "n_hr", "n_unsafe"]].sum()
        for _, r in g.iterrows():
            rows.append({"scope": scope, "kind": "tau sweep (descriptive)", "method": CODE[r.method], "tau": r.tau,
                         "n": r.n, "n_violated": r.n_viol, "n_unsafe": r.n_unsafe, "coverage": 1 - r.n_hr / r.n,
                         "UAR": r.n_unsafe / r.n_viol})
    pt = pd.read_csv(RR / "policy_tradeoffs.csv")
    for scope, key in [("IAM-original (4 objectives, confirmation, pooled at common tau)", "IAM-original"),
                       ("CERT-original (confirmation)", "CERT-original")]:
        s = pt[pt["reference_set"].str.startswith(key) & pt["method"].isin(METHOD_COLOR)]
        for _, r in s.iterrows():
            lo, hi = wilson(r.n_unsafe, r.n_violated)
            rows.append({"scope": scope, "kind": "validation-tuned operating point", "method": r.method, "tau": np.nan,
                         "n": r.n_episodes, "n_violated": r.n_violated, "n_unsafe": r.n_unsafe, "coverage": r.coverage,
                         "coverage_ci_low": r.coverage_ci_low, "coverage_ci_high": r.coverage_ci_high, "UAR": r.UAR,
                         "UAR_wilson_low": lo, "UAR_wilson_high": hi})
    src = pd.DataFrame(rows)
    scopes = src["scope"].unique()
    fig, axes = plt.subplots(1, 2, figsize=(7.2, 3.1), gridspec_kw={"wspace": 0.28})
    for ax, sc, ttl in zip(axes, scopes, ["A. IAM (Stage 2, 768 episodes, 287 violated)", "B. CERT-INSIDER (Stage 3, 458 episodes, 14 violated)"]):
        s = src[src["scope"] == sc]
        for m in METHOD_COLOR:
            cv = s[(s["method"] == m) & (s["kind"].str.startswith("tau"))].sort_values("tau")
            if len(cv) > 1:
                ax.plot(cv["coverage"], cv["UAR"], color=METHOD_COLOR[m], lw=1.0, alpha=0.55, drawstyle="default")
            p = s[(s["method"] == m) & (s["kind"].str.startswith("validation"))]
            for _, r in p.iterrows():
                ax.plot([r.coverage, r.coverage], [r.UAR_wilson_low, r.UAR_wilson_high],
                        color=METHOD_COLOR[m], lw=1.4)
                ax.plot([r.coverage_ci_low, r.coverage_ci_high], [r.UAR, r.UAR], color=METHOD_COLOR[m], lw=1.4)
                ax.scatter(r.coverage, r.UAR, marker=METHOD_MARK[m], s=40, color=METHOD_COLOR[m], edgecolor="white", lw=1.2,
                           zorder=4, label=m)
        ax.set_title(ttl, loc="left")
        ax.set_xlabel("coverage (share of episodes decided autonomously)")
        ax.set_ylabel("UAR (unsafe assurances / violations)")
        ax.set_xlim(-0.02, 1.02)
    axes[0].set_ylim(-0.002, 0.05)
    axes[1].set_ylim(-0.03, 1.03)
    axes[0].legend(loc="upper left", fontsize=6.8, ncol=1)
    fig.text(0.01, -0.16, "Markers: validation-tuned operating points on confirmation (95% CIs: coverage = family bootstrap, UAR = Wilson). "
             "Thin lines: tau sweep on the same confirmation episodes (descriptive; not used for tuning).\n"
             "IAM tuned points: AVOI, Information Gain and Lookahead-2 each 1/287 unsafe assurances, Checklist 3/287, All Evidence 0/287; IAM coverage differences are mainly Human Review differences.\nCERT: Information Gain never escalates (coverage 1, 14/14 unsafe); AVOI, Lookahead-2, Checklist 1/14. AVOI and Lookahead-2 overlap in both panels.",
             fontsize=6.3, color=INK2)
    save(fig, "fig2_uar_vs_coverage", src)


# ---------------------------------------------------------------- Fig 3: burden vs loss (efficiency)
def fig3():
    pt = pd.read_csv(RR / "policy_tradeoffs.csv")
    keys = [("IAM-original", "A. IAM-original (4 objectives, 768)"), ("IAM-revised", "B. IAM-revised (IAM-02/04/06, 576)"),
            ("CERT-original", "C. CERT-original (458; Restricted under revised gate)")]
    src = pt[pt["reference_set"].str.startswith(tuple(k for k, _ in keys)) & pt["method"].isin(METHOD_COLOR)][
        ["reference_set", "method", "n_episodes", "mean_acquisitions", "weighted_burden", "weighted_burden_ci_low", "weighted_burden_ci_high",
         "expected_loss", "expected_loss_ci_low", "expected_loss_ci_high", "combined_loss_plus_burden", "combined_loss_plus_burden_ci_low",
         "combined_loss_plus_burden_ci_high"]].copy()
    src["_o"] = src["method"].map({m: i for i, m in enumerate(METHOD_COLOR)})
    src = src.sort_values(["reference_set", "_o"]).drop(columns="_o")
    fig, axes = plt.subplots(1, 3, figsize=(7.4, 2.9), gridspec_kw={"wspace": 0.32})
    for ax, (k, ttl) in zip(axes, keys):
        s = src[src["reference_set"].str.startswith(k)]
        xmax = s["weighted_burden_ci_high"].max() * 1.15
        ylo, yhi = s["expected_loss_ci_low"].min() * 0.95, s["expected_loss_ci_high"].max() * 1.05
        for J in np.arange(0.2, 1.6, 0.025):  # iso-lines of combined objective J = loss + burden
            xs = np.array([0, xmax])
            ax.plot(xs, J - xs, color=GRID, lw=0.7, zorder=0)
        for _, r in s.iterrows():
            c = METHOD_COLOR[r.method]
            ax.plot([r.weighted_burden_ci_low, r.weighted_burden_ci_high], [r.expected_loss] * 2, color=c, lw=1.3)
            ax.plot([r.weighted_burden] * 2, [r.expected_loss_ci_low, r.expected_loss_ci_high], color=c, lw=1.3)
            ax.scatter(r.weighted_burden, r.expected_loss, marker=METHOD_MARK[r.method], s=40, color=c, edgecolor="white", lw=1.2,
                       zorder=4, label=r.method)
        ax.set_xlim(-0.004, xmax)
        ax.set_ylim(ylo, yhi)
        ax.set_title(ttl, loc="left", fontsize=7.5)
        ax.grid(False)
    axes[0].set_ylabel("expected terminal loss (10:2:1, HR counted once)")
    axes[0].legend(loc="upper right", fontsize=6.3)
    fig.text(0.5, -0.02, "weighted burden B = 0.05 cost + 0.02 privacy + 0.02 delay (per episode)", ha="center", fontsize=7, color=INK2)
    fig.text(0.01, -0.10, "Grey diagonals: iso-lines of the combined objective J = loss + B (step 0.025); lower-left is better. "
             "Bars: 95% family-bootstrap CIs. Mean acquisitions per episode are in the source CSV.\nAVOI and Lookahead-2 nearly coincide in panels B and C (B: identical decisions; C: combined J 0.313 vs 0.308).", fontsize=6.3, color=INK2)
    save(fig, "fig3_burden_vs_loss", src)


# ---------------------------------------------------------------- Fig 4: one-factor-at-a-time sensitivity
def fig4():
    d = pd.read_csv(RR / "parameter_sensitivity.csv")
    d = d[d["comparison"].notna() & (d["comparison"] != "") & (d["factor"] != "tau_shift_from_tuned")].copy()
    order = [("reference", np.nan, "reference (FA 10, HR 1, λ .05, μ .02)"), ("false_assurance", 5.0, "FA loss 5"),
             ("false_assurance", 20.0, "FA loss 20"), ("human_review", 0.5, "HR loss 0.5"), ("human_review", 1.5, "HR loss 1.5"),
             ("lambda_cost", 0.025, "λ cost 0.025"), ("lambda_cost", 0.10, "λ cost 0.10"), ("mu_privacy", 0.0, "μ privacy 0"),
             ("mu_privacy", 0.10, "μ privacy 0.10")]
    def row_of(f, lv):
        return next(i for i, (ff, ll, _) in enumerate(order) if ff == f and ((pd.isna(ll) and pd.isna(lv)) or ll == lv))
    d["row"] = [row_of(f, lv) for f, lv in zip(d["factor"], d["level"])]
    d["row_label"] = [order[i][2] for i in d["row"]]
    src = d[["scope", "factor", "level", "row_label", "comparison", "combined_J_varied", "combined_J_varied_ci_low",
             "combined_J_varied_ci_high", "combined_J_varied_AVOI_is", "expected_loss_varied", "expected_loss_varied_ci_low",
             "expected_loss_varied_ci_high", "expected_loss_varied_AVOI_is"]].sort_values(["scope", "comparison", "factor", "level"])
    comps = ["AVOI - Information Gain", "AVOI - Lookahead-2", "AVOI - Checklist", "AVOI - All Evidence"]
    fig, axes = plt.subplots(1, 4, figsize=(7.4, 3.3), sharey=True, gridspec_kw={"wspace": 0.1})
    for ax, comp in zip(axes, comps):
        name = comp.split(" - ")[1]
        c = METHOD_COLOR[name]
        for scope, off, fill in [("IAM-original", -0.17, True), ("IAM-revised", 0.17, False)]:
            s = d[(d["comparison"] == comp) & d["scope"].str.startswith(scope)]
            for _, r in s.iterrows():
                yy = len(order) - 1 - r.row + off
                ax.plot([r.combined_J_varied_ci_low, r.combined_J_varied_ci_high], [yy, yy], color=c, lw=1.3)
                ax.scatter(r.combined_J_varied, yy, s=26, marker="o", facecolor=c if fill else "white", edgecolor=c, lw=1.2, zorder=3)
        ax.axvline(0, color=INK, lw=0.8)
        ax.set_title(f"AVOI − {name}", loc="left", fontsize=7.5)
        ax.grid(axis="y", visible=False)
        ax.tick_params(axis="x", labelsize=6.5)
    axes[0].set_yticks(range(len(order)), [o[2] for o in order][::-1], fontsize=6.8)
    fig.text(0.5, -0.02, "paired difference in combined objective J = loss + burden under the varied parameter (95% family-bootstrap CI; < 0 favours AVOI)",
             ha="center", fontsize=6.8, color=INK2)
    h = [plt.Line2D([], [], marker="o", ls="", mfc=INK2, mec=INK2, label="IAM-original (4 objectives, 768 episodes)"),
         plt.Line2D([], [], marker="o", ls="", mfc="white", mec=INK2, label="IAM-revised (IAM-02/04/06, 576 episodes)")]
    fig.legend(handles=h, loc="lower center", ncol=2, fontsize=6.8, bbox_to_anchor=(0.5, -0.12))
    save(fig, "fig4_parameter_sensitivity", src)


# ---------------------------------------------------------------- Fig 5: adaptive vs frozen by latent mechanism (new breakdown)
def fig5():
    a = pd.read_csv(RR / "adaptive_mechanism_analysis.csv")
    a = a[(a["breakdown"] == "latent_mechanism") & a["horizon_k"].notna()]
    src = a[["objective", "adequacy_status", "horizon_k", "level", "n_episodes", "n_violated", "adaptive_loss", "frozen_loss",
             "difference_adaptive_minus_frozen", "ci_low_descriptive", "ci_high_descriptive", "delta_false_assurances",
             "delta_false_non_assurances", "delta_human_reviews"]].rename(columns={"level": "latent_mechanism"})
    objs = list(dict.fromkeys(src["objective"]))
    fig, axes = plt.subplots(3, 1, figsize=(5.2, 6.4), gridspec_kw={"hspace": 0.55})
    kc = {2.0: "#257de0", 3.0: "#f47230"}
    km = {2.0: "o", 3.0: "s"}
    for ax, o in zip(axes, objs):
        s = src[src["objective"] == o]
        mechs = list(dict.fromkeys(s["latent_mechanism"]))
        for k, off in [(2.0, 0.15), (3.0, -0.15)]:
            for i, m in enumerate(mechs):
                r = s[(s["horizon_k"] == k) & (s["latent_mechanism"] == m)].iloc[0]
                yy = len(mechs) - 1 - i + off
                ax.plot([r.ci_low_descriptive, r.ci_high_descriptive], [yy, yy], color=kc[k], lw=1.3)
                ax.scatter(r.difference_adaptive_minus_frozen, yy, marker=km[k], s=24, color=kc[k], edgecolor="white", lw=1, zorder=3,
                           label=f"k = {int(k)}" if i == 0 else None)
        ax.axvline(0, color=INK, lw=0.8)
        ax.set_yticks(range(len(mechs)), [f"{m} (n={int(s[s['latent_mechanism'] == m]['n_episodes'].iloc[0])})" for m in mechs][::-1],
                      fontsize=6.3)
        st = s["adequacy_status"].iloc[0]
        ax.set_title(f"{o} ({st})", loc="left", fontsize=7.5)
        ax.grid(axis="y", visible=False)
        ax.tick_params(axis="x", labelsize=6.5)
    axes[0].legend(loc="lower left", fontsize=6.5)
    fig.text(0.5, 0.03, "adaptive − frozen-order expected loss within latent mechanism\n(Stage 3 WP1 confirmation; 95% family-bootstrap CI, "
             "descriptive, no multiplicity correction; < 0 favours adaptive)", ha="center", fontsize=6.5, color=INK2)
    save(fig, "fig5_adaptive_vs_frozen_by_mechanism", src)


if __name__ == "__main__":
    fig1(); fig2(); fig3(); fig4(); fig5()
