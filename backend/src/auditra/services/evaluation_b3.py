"""Batch 3 offline evaluation metrics with exact false-pass, failure P/R/F1, and abstention handling."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable


@dataclass(frozen=True, slots=True)
class EvalPredictionCase:
    case_id: str
    rule_id: str
    ground_truth: str  # 'pass' | 'fail' | 'not_applicable'
    predicted: str | None  # 'pass' | 'fail' | 'not_applicable' | 'needs_review' | None (abstain/error)


@dataclass(frozen=True, slots=True)
class RuleEvalMetrics:
    rule_id: str
    total_cases: int
    exact_matches: int
    accuracy: float
    false_pass_count: int
    false_pass_rate: float
    failure_tp: int
    failure_fp: int
    failure_fn: int
    failure_precision: float | None
    failure_recall: float | None
    failure_f1: float | None
    abstention_count: int
    manual_review_rate: float


@dataclass(frozen=True, slots=True)
class Batch3EvalReport:
    total_cases: int
    overall_exact_accuracy: float
    overall_false_pass_rate: float
    overall_manual_review_rate: float
    failure_precision: float | None
    failure_recall: float | None
    failure_f1: float | None
    per_rule: dict[str, RuleEvalMetrics]


def compute_batch3_eval_metrics(cases: Iterable[EvalPredictionCase]) -> Batch3EvalReport:
    """Evaluate predictions strictly: abstentions (`needs_review`/`None`) count as failure recall misses."""
    case_list = list(cases)
    by_rule: dict[str, list[EvalPredictionCase]] = {}
    for c in case_list:
        by_rule.setdefault(c.rule_id, []).append(c)

    per_rule: dict[str, RuleEvalMetrics] = {}
    tot_exact = tot_fp_pass = tot_tp = tot_fp_fail = tot_fn = tot_abstain = 0
    tot_gt_fail = 0

    for rid, items in sorted(by_rule.items()):
        n = len(items)
        exact = 0
        false_pass = 0
        gt_fail_cnt = 0
        tp = fp = fn = abstain = 0

        for c in items:
            is_abstain = c.predicted in (None, "needs_review")
            if is_abstain:
                abstain += 1
            if c.predicted == c.ground_truth:
                exact += 1
            if c.ground_truth == "fail":
                gt_fail_cnt += 1
                if c.predicted == "pass":
                    false_pass += 1
                if c.predicted == "fail":
                    tp += 1
                else:
                    # Both wrong predictions AND abstentions count as recall misses!
                    fn += 1
            elif c.predicted == "fail":
                fp += 1

        prec = (tp / (tp + fp)) if (tp + fp) > 0 else None
        rec = (tp / (tp + fn)) if (tp + fn) > 0 else None
        f1 = (2 * prec * rec / (prec + rec)) if (prec is not None and rec is not None and (prec + rec) > 0) else None
        per_rule[rid] = RuleEvalMetrics(
            rule_id=rid,
            total_cases=n,
            exact_matches=exact,
            accuracy=(exact / n) if n else 0.0,
            false_pass_count=false_pass,
            false_pass_rate=(false_pass / gt_fail_cnt) if gt_fail_cnt else 0.0,
            failure_tp=tp,
            failure_fp=fp,
            failure_fn=fn,
            failure_precision=prec,
            failure_recall=rec,
            failure_f1=f1,
            abstention_count=abstain,
            manual_review_rate=(abstain / n) if n else 0.0,
        )
        tot_exact += exact
        tot_fp_pass += false_pass
        tot_gt_fail += gt_fail_cnt
        tot_tp += tp
        tot_fp_fail += fp
        tot_fn += fn
        tot_abstain += abstain

    total = len(case_list)
    g_prec = (tot_tp / (tot_tp + tot_fp_fail)) if (tot_tp + tot_fp_fail) > 0 else None
    g_rec = (tot_tp / (tot_tp + tot_fn)) if (tot_tp + tot_fn) > 0 else None
    g_f1 = (2 * g_prec * g_rec / (g_prec + g_rec)) if (g_prec and g_rec and (g_prec + g_rec) > 0) else None

    return Batch3EvalReport(
        total_cases=total,
        overall_exact_accuracy=(tot_exact / total) if total else 0.0,
        overall_false_pass_rate=(tot_fp_pass / tot_gt_fail) if tot_gt_fail else 0.0,
        overall_manual_review_rate=(tot_abstain / total) if total else 0.0,
        failure_precision=g_prec,
        failure_recall=g_rec,
        failure_f1=g_f1,
        per_rule=per_rule,
    )
