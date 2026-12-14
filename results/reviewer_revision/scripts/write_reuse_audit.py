"""Phase 1: reuse audit. Written BEFORE any reviewer-revision computation was executed."""
import csv
from pathlib import Path
OUT = Path(__file__).resolve().parents[1] / "reuse_audit.csv"
S2, S3 = "results/stage2", "results/stage3"
R = [
# id, area, metric/artifact, scope, classification, source, derivation/plan, executed
("A01","E1","AUROC, AUPRC, PR skill, Brier, BSS, ECE, calibration slope/intercept + 95% group-bootstrap CIs","all Stage-2 (9) and Stage-3 (6) evidence models, adequacy-validation partition","EXISTING",f"{S2}/adequacy/*.json; {S3}/ADEQUACY_DECISIONS_STAGE3.json; {S3}/validation/*.json","reuse verbatim","n/a"),
("A02","E1","violated-class sensitivity, specificity, balanced accuracy, MCC (point) at the full-evidence Bayes operating point (NotAssured iff P(Y=1|E)<0.5, identical to the 10:2:1 NotAssured region)","all 15 models","EXISTING","same as A01 (adequacy.point_metrics)","reuse verbatim","n/a"),
("A03","E1","MCC 95% group-bootstrap CI","all 15 models","EXISTING","same as A01","reuse verbatim","n/a"),
("A04","E1","confusion counts (TP/FN/TN/FP) and event denominators","Stage-2 models: from per-episode predictions; Stage-3 models: rate x stored denominator (exact integers)","DERIVABLE",f"{S2}/adequacy/val_predictions_*.csv.gz; stored n_violated/n_satisfied","recount / back-calculate; integrality checked","yes"),
("A05","E1","sensitivity / specificity 95% CIs","all 15 models","DERIVABLE","counts from A04","Wilson score interval on event counts (denominators reported)","yes"),
("A06","E1","balanced-accuracy 95% CI","Stage-2 models + Stage-3 AIT (per-episode predictions saved); CERT-S3 analytic (sens=0, spec=1 in every resample)","DERIVABLE",f"{S2}/adequacy/val_predictions_*; {S3}/validation/wp2_ait_*_val_predictions.csv.gz","group bootstrap, same groups/seed/resamples as the adequacy policy","yes"),
("A07","E1","balanced-accuracy 95% CI","Stage-3 WP1 IAM-01/02/03","UNAVAILABLE (without replay)","per-episode validation predictions were not persisted for WP1","point estimate reported; CI marked n/a; not needed for gate decision","no"),
("A08","E1","full-evidence 3-way Bayes decision (Assured/NotAssured/HumanReview) UAR, FAA, coverage on validation","Stage-2 models, Stage-3 AIT","DERIVABLE","per-episode validation predictions","apply frozen 10:2:1 Bayes rule to calibrated posterior","yes"),
("A09","E1","full-evidence 3-way decision UAR/FAA on validation","Stage-3 CERT-INSIDER and WP1 IAM","REPLAY REQUIRED - NOT EXECUTED","CERT/WP1 validation posteriors were not persisted; would require deterministic model rebuild","not decision-relevant: CERT fails the revised gate on EXISTING metrics (A02/A03); WP1 statuses unchanged. CERT confirmation UAR/FAA (A11) reported descriptively instead","no"),
("A10","E1","AVOI policy-level validation UAR and coverage at the validation-tuned tau","Stage-2 IAM (6), Stage-3 WP1 (3)","EXISTING",f"{S2}/raw/tuning/tuning_iam_*.csv.gz; {S3}/raw/wp1/tuning.csv.gz","read row with chosen=True","n/a"),
("A11","E1","AVOI policy-level UAR / FAA with event counts","CERT-INSIDER confirmation partition (descriptive only, never used for gating)","DERIVABLE",f"{S3}/raw/wp2_cert/episodes_raw.csv.gz","recount from episode rows","yes"),
("A12","E1","AVOI policy-level validation UAR/coverage","Stage-3 CERT and AIT","REPLAY REQUIRED - NOT EXECUTED","WP2 tuning table not persisted","not needed for eligibility; see A09","no"),
("A13","E1","original vs revised eligibility (operating-point gate)","all 15 models","DERIVABLE","A01-A06 + frozen decisions","apply revised rule (protocol_manifest.json) to validation metrics only","yes"),
("A14","E1","effect of revised eligibility on confirmation results","Stage-2 IAM main table, Stage-3 CERT E2","DERIVABLE",f"{S2}/raw/raw/episodes_*; {S3}/raw/wp2_cert/episodes_*","re-apply gate_rows logic (HumanReview, zero acquisition) for any model whose status changes","yes"),
("B01","E2","mean acquisitions, autonomous coverage, Human Review rate, UAR, FAA, expected loss (10:2:1), normalized cost, privacy exposure + CIs","IAM validated (768 ep.), CERT (458 ep.)",
 "EXISTING",f"{S2}/tables/main_comparison_validated_models.csv; {S3}/tables/table_external_avoi_stage3.csv","reuse; recomputed once from episode rows only as a consistency check","n/a"),
("B02","E2","normalized delay","IAM validated, CERT","DERIVABLE","episode rows (column delay)","mean per method, group bootstrap","yes"),
("B03","E2","weighted acquisition burden B = 0.05*cost + 0.02*privacy + 0.02*delay (declared Stage-2 weights)","IAM validated, CERT","DERIVABLE","episode rows","per-episode, same definition as the frozen tuning objective J","yes"),
("B04","E2","combined terminal decision loss + acquisition burden (J)","IAM validated, CERT","DERIVABLE","episode rows","loss column already contains Human Review loss (=1 per HR) -> HR counted once","yes"),
("B05","E2","paired differences + Wilcoxon/McNemar for acquisitions, cost, loss, privacy, UAR","AVOI vs every comparator, IAM validated","EXISTING",f"{S2}/tables/statistics.csv","reuse","n/a"),
("B06","E2","paired differences (group bootstrap CI) for coverage, HR rate, FAA, delay, burden, combined J","AVOI vs IG, Lookahead-2, Checklist, All Evidence (+others), IAM validated and CERT","DERIVABLE","episode rows matched on objective/episode_id/group","boot_diff (5,000 group resamples, seed 20261103)","yes"),
("B07","E2","break-even burden weight at which AVOI and IG have equal combined objective","IAM validated","DERIVABLE","B03/B04","closed form from paired means","yes"),
("B08","E2","CERT E2 under revised eligibility","CERT-INSIDER confirmation","DERIVABLE",f"{S3}/raw/wp2_cert/episodes_raw.csv.gz","gate applied: every episode HumanReview, zero acquisition","yes"),
("C01","E3","false-assurance loss 5 / 20 (x0.5 / x2)","AVOI, Information Gain, Checklist (+Generic VOI, Confidence Threshold, Myopic) on 4 validated IAM objectives","EXISTING",f"{S2}/raw/raw/episodes_iam_* experiment=fa_sensitivity (tau re-tuned on validation)","filter to validated objectives","n/a"),
("C02","E3","false-assurance loss 5 / 20","Lookahead-2","REPLAY REQUIRED","not in fa_methods","replay with rebuilt (verified) Stage-2 models; tau re-tuned on validation","yes"),
("C03","E3","all loss/weight variations","All Evidence","DERIVABLE","stored final belief (trajectory independent of loss/weights; tau=None)","Bayes argmin of the varied loss matrix at the stored final belief","yes"),
("C04","E3","Human Review loss 0.5 / 1.5","AVOI, IG, Lookahead-2, Checklist","REPLAY REQUIRED","no existing data","replay; tau re-tuned on validation; loss reported under varied and reference matrices","yes"),
("C05","E3","acquisition-cost weight lambda 0.025 / 0.10","AVOI, IG, Lookahead-2, Checklist","REPLAY REQUIRED","only Stage-1 AVOI-only data (different, now-development data); Stage-2 has lambda=0 ablation only","replay","yes"),
("C06","E3","privacy weight mu 0 / 0.10","AVOI","EXISTING",f"{S2}/raw/raw/episodes_iam_* experiment=privacy","filter to validated objectives","n/a"),
("C07","E3","privacy weight mu 0 / 0.10","IG, Lookahead-2, Checklist (tau tuning depends on mu)","REPLAY REQUIRED","comparators not run in privacy sweep","replay","yes"),
("C08","E3","autonomous-risk threshold tau shifted -0.1 / +0.1 from each method's validation-tuned tau","AVOI, IG, Lookahead-2, Checklist","DERIVABLE",f"{S2}/raw/raw/curves_iam_* (81-point dense tau grid, aggregate counts)","sum counts over validated objectives; descriptive (no paired CI possible from aggregates)","yes"),
("C09","E3","reference configuration 10:2:1, lambda=0.05, mu=0.02, nu=0.02","AVOI, IG, Lookahead-2, Checklist","EXISTING (replayed once ONLY as verification)",f"{S2}/raw/raw/episodes_iam_* experiment=primary","replay must reproduce stored rows exactly, else replay results are discarded","yes"),
("C10","E3","Stage-1 sensitivity table (lambda, mu, FA, tau)","Stage-1 ungated, all IAM objectives","EXISTING (not used as primary evidence)","results/tables/table10_sensitivity.csv","cited as consistent supporting evidence only; data are now development data","n/a"),
("D01","E4","ranking-change rate, rank-reversal rate, action entropy, history permutation test","WP1 IAM-01/02/03 confirmation","EXISTING",f"{S3}/tables/table_adaptive_selection_stage3.csv; {S3}/confirmation/wp1/adaptivity_summary.json","reuse","n/a"),
("D02","E4","fixed-horizon adaptive vs frozen loss k=2,3 per objective and pooled","WP1","EXISTING",f"{S3}/tables/table_fixed_horizon_stage3.csv; results/final_report_v3 (git history)","reuse; pooled non-significant result preserved","n/a"),
("D03","E4","loss difference by latent mechanism","WP1 k=2,3","DERIVABLE",f"{S3}/raw/wp1/fixed_horizon_rows.csv.gz + testbed.scenarios.generator.branching_mechanisms(scenario_index, frozen conf config) (pure function, no scenario generated)","paired difference per mechanism, family-grouped bootstrap (descriptive)","yes"),
("D04","E4","loss difference by first observed evidence outcome; evidence-set equality; decision-type changes","WP1 k=2,3","DERIVABLE",f"{S3}/traces/wp1/fixed_horizon_*.jsonl.gz","read step 1 outcome and acquired-action sets","yes"),
("E01","E5","label provenance (IAM oracle, CERT answer key, AIT labelled lines)","all domains","EXISTING (documentation)","testbed/oracle.py; src/avoi/datasets/cert.py; src/avoi/datasets/ait_episodes.py; docs/DATASETS.md; docs/STAGE3_EXTERNAL_MODELS.md","tabulate; no new experiment","yes"),
("F01","Fig","adaptive vs frozen loss by objective","WP1","EXISTING (check)","Manuscript/figures/adaptive_next_evidence_selection.png","inspect; regenerate only if the panel is missing","see execution_log"),
("F02","Fig","operating-point safety and eligibility; UAR vs coverage; burden vs efficiency; parameter sensitivity","-","MISSING -> generate from new CSVs","-","matplotlib; CSV + PDF + PNG","yes"),
("U01","all","RESULTS.md / RESULTS(1).md in working tree","-","UNAVAILABLE in working tree","removed in commit 0bc8e9a; read-only from git history (results/final_report_v3/RESULTS.md)","read via git show; not restored","n/a"),
("U02","E5","independently verified organisational compliance-control outcomes for CERT/AIT","-","UNAVAILABLE","labels are answer keys / attack labels, not control outcomes","document as limitation","n/a"),
("U03","E3","auditor-elicited loss values and real acquisition costs","-","UNAVAILABLE","requires stakeholder elicitation","document as limitation","n/a"),
("U04","E1","prospective validation of the revised operating-point gate on independent data","-","UNAVAILABLE","gate defined after Stage-3 validation results were known; needs new data","document as limitation","n/a"),
("U05","E2/E5","CERT r6.1/r6.2, additional CERT micro-claims, AIT with adequate target support","-","UNAVAILABLE (new experiment)","not processed","document as limitation","n/a"),
]
with OUT.open("w", newline="", encoding="utf-8") as f:
    w = csv.writer(f)
    w.writerow(["item_id","reviewer_area","metric_or_artifact","scope","classification","source_artifacts","derivation_or_plan","executed"])
    w.writerows(R)
print("rows", len(R))
