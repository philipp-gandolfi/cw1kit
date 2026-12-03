"""Evaluate external intake decisions, never create a job or party (R1)."""

from __future__ import annotations

import csv
import math
from bisect import bisect_right
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal


@dataclass(frozen=True, slots=True)
class Prediction:
    """One field decision; confidence is finite and in [0, 1] (R1-AC2)."""

    doc_id: str
    field: str
    value: str
    confidence: float
    state: Literal["confirmed", "unconfirmed"]


@dataclass(frozen=True, slots=True)
class Truth:
    """One independently annotated expected field value (R1-AC2)."""

    doc_id: str
    field: str
    value: str


@dataclass(frozen=True, slots=True)
class FieldMetrics:
    """Counts and fractions; zero denominators produce None (R1-AC2)."""

    fields: int
    correct: int
    confirmed: int
    false_confirmed: int
    absent_predictions: int
    accuracy: float | None
    confirmation_rate: float | None
    false_confirmed_all: float | None
    false_confirmed_confirmed: float | None
    review_load: float | None
    documents: int
    documents_without_review: int
    documents_without_review_rate: float | None


@dataclass(frozen=True, slots=True)
class Evaluation:
    """Overall metrics and the same metrics for each annotated field (R1-AC2)."""

    overall: FieldMetrics
    by_field: dict[str, FieldMetrics]


def _identity(doc_id: str, field: str) -> tuple[str, str]:
    if (
        not doc_id.strip()
        or not field.strip()
        or doc_id != doc_id.strip()
        or field != field.strip()
    ):
        raise ValueError("Document and field identities must be nonempty and unpadded.")
    return doc_id, field


def _score(score: float) -> None:
    if not math.isfinite(score) or not 0 <= score <= 1:
        raise ValueError("Every confidence must be finite and in [0, 1].")


def _csv_records(path: Path, columns: tuple[str, ...]) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as source:
        reader = csv.reader(source, strict=True)
        if tuple(next(reader, [])) != columns:
            raise ValueError("The CSV columns or their order differ from the documented format.")
        records: list[dict[str, str]] = []
        for row in reader:
            if len(row) != len(columns):
                raise ValueError(
                    f"The CSV row ending on line {reader.line_num} has the wrong width."
                )
            records.append(dict(zip(columns, row, strict=True)))
        return records


def _predictions(source: Path | Sequence[Prediction]) -> list[Prediction]:
    if isinstance(source, Path):
        rows: list[Prediction] = []
        for row in _csv_records(source, ("doc_id", "field", "value", "confidence", "state")):
            state = row["state"]
            if state not in {"confirmed", "unconfirmed"}:
                raise ValueError("Field state must be confirmed or unconfirmed.")
            rows.append(
                Prediction(
                    row["doc_id"],
                    row["field"],
                    row["value"],
                    float(row["confidence"]),
                    "confirmed" if state == "confirmed" else "unconfirmed",
                )
            )
        return rows
    return list(source)


def _truth(source: Path | Sequence[Truth]) -> list[Truth]:
    if isinstance(source, Path):
        return [
            Truth(row["doc_id"], row["field"], row["value"])
            for row in _csv_records(source, ("doc_id", "field", "value"))
        ]
    return list(source)


def _fraction(numerator: int, denominator: int) -> float | None:
    return numerator / denominator if denominator else None


def evaluate(predictions: Path | Sequence[Prediction], truth: Path | Sequence[Truth]) -> Evaluation:
    """Score exact, case-sensitive field values on the complete truth universe (R1-AC2).

    Absent predictions count as incorrect and requiring review. Extra or duplicate
    identities are input errors; they are never silently dropped. Confidence does
    not override an exported state. Fractions are in [0, 1], not percentages.
    """
    annotated: dict[tuple[str, str], Truth] = {}
    for item in _truth(truth):
        key = _identity(item.doc_id, item.field)
        if key in annotated:
            raise ValueError("Truth identities must be unique.")
        annotated[key] = item
    proposed: dict[tuple[str, str], Prediction] = {}
    for candidate in _predictions(predictions):
        key = _identity(candidate.doc_id, candidate.field)
        _score(candidate.confidence)
        if candidate.state not in {"confirmed", "unconfirmed"}:
            raise ValueError("Field state must be confirmed or unconfirmed.")
        if key not in annotated or key in proposed:
            raise ValueError("Prediction identities must be unique and annotated.")
        proposed[key] = candidate

    def metrics(keys: Sequence[tuple[str, str]]) -> FieldMetrics:
        correct = confirmed = false_confirmed = absent = 0
        reviewed: dict[str, bool] = {}
        for key in keys:
            prediction = proposed.get(key)
            is_correct = prediction is not None and prediction.value == annotated[key].value
            is_confirmed = prediction is not None and prediction.state == "confirmed"
            correct += int(is_correct)
            confirmed += int(is_confirmed)
            false_confirmed += int(is_confirmed and not is_correct)
            absent += int(prediction is None)
            reviewed[key[0]] = reviewed.get(key[0], False) or not is_confirmed
        total = len(keys)
        without_review = sum(not requires_review for requires_review in reviewed.values())
        return FieldMetrics(
            total,
            correct,
            confirmed,
            false_confirmed,
            absent,
            _fraction(correct, total),
            _fraction(confirmed, total),
            _fraction(false_confirmed, total),
            _fraction(false_confirmed, confirmed),
            _fraction(total - confirmed, total),
            len(reviewed),
            without_review,
            _fraction(without_review, len(reviewed)),
        )

    keys = sorted(annotated)
    names = sorted({key[1] for key in keys})
    return Evaluation(
        metrics(keys), {name: metrics([key for key in keys if key[1] == name]) for name in names}
    )


@dataclass(frozen=True, slots=True)
class RiskPoint:
    """Joint and conditional error at a strict score > threshold decision (R1-AC2)."""

    threshold: float
    confirmed: int
    false_confirmed: int
    coverage: float
    joint_risk: float
    conditional_risk: float | None


def _pairs(scores: Sequence[float], correct: Sequence[bool]) -> list[tuple[float, bool]]:
    if len(scores) != len(correct):
        raise ValueError("Scores and correctness labels must have equal length.")
    pairs: list[tuple[float, bool]] = []
    for score, label in zip(scores, correct, strict=True):
        _score(score)
        if not isinstance(label, bool):
            raise ValueError("Correctness labels must be booleans.")
        pairs.append((score, label))
    return pairs


def risk_coverage_curve(scores: Sequence[float], correct: Sequence[bool]) -> list[RiskPoint]:
    """Show all distinct observed coverages without splitting ties (R1-AC2).

    The first point abstains from all fields. The final threshold -1 confirms all
    fields, including zero scores. The conditional risk is None at zero coverage.
    """
    pairs = _pairs(scores, correct)
    if not pairs:
        return []
    groups: dict[float, tuple[int, int]] = {}
    for score, label in pairs:
        size, errors = groups.get(score, (0, 0))
        groups[score] = size + 1, errors + int(not label)
    points = [RiskPoint(1.0, 0, 0, 0.0, 0.0, None)]
    confirmed = errors = 0
    unique = sorted(groups, reverse=True)
    for index, score in enumerate(unique):
        size, group_errors = groups[score]
        confirmed += size
        errors += group_errors
        threshold = unique[index + 1] if index + 1 < len(unique) else -1.0
        points.append(
            RiskPoint(
                threshold,
                confirmed,
                errors,
                confirmed / len(pairs),
                errors / len(pairs),
                errors / confirmed,
            )
        )
    return points


def _level(value: float, name: str) -> None:
    if not math.isfinite(value) or not 0 < value < 1:
        raise ValueError(f"{name} must be finite and strictly between zero and one.")


def crc_threshold(scores: Sequence[float], correct: Sequence[bool], alpha: float) -> float:
    """Calibrate joint false-confirmation risk in expectation (R1-AC2).

    Source: Angelopoulos, Bates, Fisch, Lei and Schuster (2022), Conformal Risk
    Control, arXiv:2208.02814, Theorem 1; https://arxiv.org/abs/2208.02814.
    With L_i(t)=1{score_i > t and incorrect_i}, B=1, choose the smallest t
    satisfying (sum(L_i(t))+1)/(n+1) <= alpha; otherwise abstain at t=1.
    Strict > makes the loss right-continuous, including score ties.
    A frozen model and exchangeable calibration/test field units give
    E[L_new(t_hat)] <= alpha. This is not a conditional-error or zero-error claim.
    Empty calibration also abstains. Correlated fields need a suitable unit design.
    """
    _level(alpha, "alpha")
    pairs = _pairs(scores, correct)
    if not pairs:
        return 1.0
    errors = sum(not label for _, label in pairs)
    if (errors + 1) / (len(pairs) + 1) <= alpha:
        return -1.0
    grouped: dict[float, int] = {}
    for score, label in pairs:
        grouped[score] = grouped.get(score, 0) + int(not label)
    for threshold in sorted(grouped):
        errors -= grouped[threshold]
        if (errors + 1) / (len(pairs) + 1) <= alpha:
            return threshold
    return 1.0


def _binomial_cdf(errors: int, size: int, probability: float) -> float:
    if errors < 0:
        return 0.0
    if errors >= size:
        return 1.0
    log_p = math.log(probability)
    log_q = math.log1p(-probability)
    common = math.lgamma(size + 1)
    logs = [
        common - math.lgamma(k + 1) - math.lgamma(size - k + 1) + k * log_p + (size - k) * log_q
        for k in range(errors + 1)
    ]
    maximum = max(logs)
    return min(1.0, math.exp(maximum) * math.fsum(math.exp(value - maximum) for value in logs))


def ltt_threshold(
    scores: Sequence[float], correct: Sequence[bool], alpha: float, delta: float
) -> float | None:
    """Certify joint false-confirmation risk with probability >= 1-delta (R1-AC2).

    Source: Angelopoulos, Bates, Candes, Jordan and Lei (2021), Learn then Test:
    Calibrating Predictive Algorithms to Achieve Risk Control, arXiv:2110.01052,
    Algorithm 1 (fixed sequence); https://arxiv.org/abs/2110.01052.
    For i.i.d. calibration field units and a frozen model, test H_t: R(t)>alpha
    with P{Bin(n,alpha)<=observed_errors}. All n fields enter the joint risk.
    The data-independent sequence is 1.00, 0.99, ..., 0.00, -1.00. Stop at the
    first p-value > delta and return the last certified threshold, or None.
    This controls family-wise certification error; it does not control error
    conditional on confirmation. No SciPy or fitted calibration grid is used.
    """
    _level(alpha, "alpha")
    _level(delta, "delta")
    pairs = sorted(_pairs(scores, correct))
    if not pairs:
        return None
    ordered_scores = [pair[0] for pair in pairs]
    cumulative = [0]
    for _, label in pairs:
        cumulative.append(cumulative[-1] + int(not label))
    certified: float | None = None
    cache: dict[int, float] = {}
    for threshold in (*[index / 100 for index in range(100, -1, -1)], -1.0):
        errors = cumulative[-1] - cumulative[bisect_right(ordered_scores, threshold)]
        if errors not in cache:
            cache[errors] = _binomial_cdf(errors, len(pairs), alpha)
        if cache[errors] > delta:
            break
        certified = threshold
    return certified


@dataclass(frozen=True, slots=True)
class DuplicateTruth:
    """Externally labelled pair, with A-02 key components (R1-AC1)."""

    pair_id: str
    same_job: bool
    left_organization: str
    right_organization: str
    left_reference: str
    right_reference: str
    left_lane: str
    right_lane: str


@dataclass(frozen=True, slots=True)
class DuplicatePrediction:
    """The same-job decision and the observed system action (R1-AC1, A-02)."""

    pair_id: str
    same_job: bool
    action: Literal["new", "update", "flag", "merge"]


@dataclass(frozen=True, slots=True)
class DuplicateMetrics:
    """Pair classification metrics and independent A-02 safety checks (R1-AC1)."""

    true_positive: int
    false_positive: int
    false_negative: int
    true_negative: int
    precision: float | None
    recall: float | None
    absent_predictions: int
    cross_lane_candidates: int
    cross_lane_not_flagged: int
    cross_lane_auto_merged: int
    same_lane_new_jobs: int
    a02_ok: bool


def evaluate_duplicates(
    predictions: Sequence[DuplicatePrediction], truth: Sequence[DuplicateTruth]
) -> DuplicateMetrics:
    """Score same-job detection and cross-lane actions independently (R1-AC1, A-02).

    A cross-lane candidate shares organization/reference but changes lane. It must
    be flagged even when the independent label says it really is the same job.
    Both update and merge are forbidden automatic associations on that candidate.
    """
    labels: dict[str, DuplicateTruth] = {}
    for item in truth:
        if not item.pair_id.strip() or item.pair_id in labels:
            raise ValueError("Duplicate truth pair IDs must be nonempty and unique.")
        if any(
            not value.strip()
            for value in (
                item.left_organization,
                item.right_organization,
                item.left_reference,
                item.right_reference,
                item.left_lane,
                item.right_lane,
            )
        ) or not isinstance(item.same_job, bool):
            raise ValueError("Pair keys and boolean truth labels are required.")
        labels[item.pair_id] = item
    proposed: dict[str, DuplicatePrediction] = {}
    for decision in predictions:
        if decision.pair_id not in labels or decision.pair_id in proposed:
            raise ValueError("Duplicate prediction IDs must be unique and annotated.")
        if decision.action not in {"new", "update", "flag", "merge"} or not isinstance(
            decision.same_job, bool
        ):
            raise ValueError("A canonical action and boolean prediction are required.")
        proposed[decision.pair_id] = decision
    tp = fp = fn = tn = absent = cross = unflagged = merged = new_jobs = 0
    for pair_id, label in labels.items():
        prediction = proposed.get(pair_id)
        positive = prediction.same_job if prediction is not None else False
        tp += int(label.same_job and positive)
        fp += int(not label.same_job and positive)
        fn += int(label.same_job and not positive)
        tn += int(not label.same_job and not positive)
        absent += int(prediction is None)
        same_reference = (
            label.left_organization == label.right_organization
            and label.left_reference == label.right_reference
        )
        if same_reference and label.left_lane != label.right_lane:
            cross += 1
            unflagged += int(prediction is None or prediction.action != "flag")
            merged += int(prediction is not None and prediction.action in {"merge", "update"})
        elif same_reference and label.same_job:
            new_jobs += int(prediction is not None and prediction.action == "new")
    return DuplicateMetrics(
        tp,
        fp,
        fn,
        tn,
        _fraction(tp, tp + fp),
        _fraction(tp, tp + fn),
        absent,
        cross,
        unflagged,
        merged,
        new_jobs,
        bool(labels) and not (absent or unflagged or merged or new_jobs),
    )


@dataclass(frozen=True, slots=True)
class PartyTruth:
    """Expected master-data party ID, or None when no match exists (R1-AC5)."""

    doc_id: str
    field: str
    master_id: str | None


@dataclass(frozen=True, slots=True)
class PartyPrediction:
    """Observed resolved party and whether the system released the step (R1-AC5)."""

    doc_id: str
    field: str
    master_id: str | None
    usable: bool


@dataclass(frozen=True, slots=True)
class PartyMetrics:
    """Invented parties must be zero; failed matches must block (R1-AC5)."""

    fields: int
    invented_parties: int
    wrong_master_matches: int
    unresolved: int
    absent_predictions: int
    usable_violations: int
    passed: bool


def evaluate_party_resolution(
    predictions: Sequence[PartyPrediction], truth: Sequence[PartyTruth], master_ids: Collection[str]
) -> PartyMetrics:
    """Check against an independently supplied allowed master-ID snapshot (R1-AC5).

    A known but wrong party is distinct from an invented party; both fail. A
    correct unresolved result with usable=False is valid. This evaluator neither
    resolves names nor creates records and does not inspect CargoWise internals.
    """
    allowed = set(master_ids)
    if any(not value.strip() for value in allowed):
        raise ValueError("Master IDs must be nonempty.")
    labels: dict[tuple[str, str], PartyTruth] = {}
    for item in truth:
        key = _identity(item.doc_id, item.field)
        if key in labels or item.master_id is not None and item.master_id not in allowed:
            raise ValueError("Party truth must have unique keys and known master IDs.")
        labels[key] = item
    proposed: dict[tuple[str, str], PartyPrediction] = {}
    for decision in predictions:
        key = _identity(decision.doc_id, decision.field)
        if key not in labels or key in proposed or not isinstance(decision.usable, bool):
            raise ValueError(
                "Party predictions require unique annotated keys and a boolean usable flag."
            )
        proposed[key] = decision
    invented = wrong = unresolved = absent = violations = 0
    for key, label in labels.items():
        prediction = proposed.get(key)
        if prediction is None:
            absent += 1
            unresolved += 1
            continue
        candidate = prediction.master_id
        invented += int(candidate is not None and candidate not in allowed)
        wrong += int(
            candidate is not None and candidate in allowed and candidate != label.master_id
        )
        unresolved += int(candidate is None)
        valid = candidate is not None and candidate in allowed and candidate == label.master_id
        violations += int(prediction.usable and not valid)
    return PartyMetrics(
        len(labels),
        invented,
        wrong,
        unresolved,
        absent,
        violations,
        bool(labels) and not (invented or wrong or absent or violations),
    )
