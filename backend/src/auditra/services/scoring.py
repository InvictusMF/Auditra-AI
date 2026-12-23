"""Authoritative rational scoring engine for Batch 3 audits (exact Fraction arithmetic)."""

from __future__ import annotations

from fractions import Fraction
from typing import Iterable

from auditra.schemas.batch3 import RationalScoreDto, ScoreGradeLiteral


def format_fraction_pct_round_half_up(value: Fraction) -> str:
    """Round an exact non-negative rational percentage to 1 decimal place using ROUND_HALF_UP."""
    if value < 0:
        raise ValueError(f"Percentage cannot be negative: {value}")
    num_times_10 = value.numerator * 10
    den = value.denominator
    tenths = num_times_10 // den
    remainder = num_times_10 % den
    if 2 * remainder >= den:
        tenths += 1
    return f"{tenths // 10}.{tenths % 10}"


def grade_unrounded_percentage(value: Fraction) -> ScoreGradeLiteral:
    """Determine qualitative grade BEFORE rounding (`Excellent >=90, Good >=75, Needs improvement >=60, Poor <60`)."""
    if value >= Fraction(90, 1):
        return "Excellent"
    if value >= Fraction(75, 1):
        return "Good"
    if value >= Fraction(60, 1):
        return "Needs improvement"
    return "Poor"


def compute_rational_score(
    items: Iterable[tuple[int, str, bool]],
) -> RationalScoreDto:
    """Compute exact Coverage, Original, and Current scores from `(weight, outcome, verified_credit_granted)`.

    - `T = sum(weight for outcome != 'not_applicable')`
    - `P = sum(weight for outcome == 'pass')`
    - `F = sum(weight for outcome == 'fail')`
    - `V = sum(weight for outcome == 'fail' and verified_credit_granted)`
    """
    p = 0
    f = 0
    v = 0
    exempt = 0
    for weight, outcome, verified_credit in items:
        if weight < 1:
            raise ValueError(f"Rule weight must be >= 1, got {weight}")
        if outcome == "not_applicable":
            exempt += weight
        elif outcome == "pass":
            p += weight
        elif outcome == "fail":
            f += weight
            if verified_credit:
                v += weight
        else:
            raise ValueError(f"Unsupported scoring outcome: {outcome!r}")

    t = p + f
    if t == 0:
        return RationalScoreDto(
            total_scorable_weight_t=0,
            exempt_weight=exempt,
            passed_weight_p=0,
            failed_weight_f=0,
            verified_weight_v=0,
            coverage_numerator=0,
            coverage_score_display=None,
            original_score_num=0,
            original_score_den=1,
            original_score_display=None,
            original_grade=None,
            current_score_num=0,
            current_score_den=1,
            current_score_display=None,
            current_grade=None,
            is_unscorable=True,
        )

    cov_num = 100 * (p + f)
    orig_num = 100 * p
    curr_num = 100 * (p + v)

    cov_frac = Fraction(cov_num, t)
    orig_frac = Fraction(orig_num, t)
    curr_frac = Fraction(curr_num, t)

    return RationalScoreDto(
        total_scorable_weight_t=t,
        exempt_weight=exempt,
        passed_weight_p=p,
        failed_weight_f=f,
        verified_weight_v=v,
        coverage_numerator=cov_num,
        coverage_score_display=format_fraction_pct_round_half_up(cov_frac),
        original_score_num=orig_num,
        original_score_den=t,
        original_score_display=format_fraction_pct_round_half_up(orig_frac),
        original_grade=grade_unrounded_percentage(orig_frac),
        current_score_num=curr_num,
        current_score_den=t,
        current_score_display=format_fraction_pct_round_half_up(curr_frac),
        current_grade=grade_unrounded_percentage(curr_frac),
        is_unscorable=False,
    )
