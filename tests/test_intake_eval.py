"""Offline MODEL examples and repeated calibration/test splits (R1)."""

from __future__ import annotations

import math
import random
from dataclasses import replace
from pathlib import Path
from typing import Literal, cast

import pytest

from cw1kit.intake_eval import (
    DuplicatePrediction,
    DuplicateTruth,
    PartyPrediction,
    PartyTruth,
    Prediction,
    Truth,
    _binomial_cdf,
    crc_threshold,
    evaluate,
    evaluate_duplicates,
    evaluate_party_resolution,
    ltt_threshold,
    risk_coverage_curve,
)
from cw1kit.intake_synth import generate_synthetic


def test_field_and_overall_metrics_include_both_false_confirmation_denominators() -> None:
    truth = [
        Truth(doc, field, "MODEL-CORRECT")
        for doc in ("MODEL-1", "MODEL-2")
        for field in ("MODEL-A", "MODEL-B")
    ]
    predictions = [
        Prediction("MODEL-1", "MODEL-A", "MODEL-CORRECT", 0.9, "confirmed"),
        Prediction("MODEL-1", "MODEL-B", "MODEL-INCORRECT", 0.99, "confirmed"),
        Prediction("MODEL-2", "MODEL-A", "MODEL-CORRECT", 0.7, "unconfirmed"),
        Prediction("MODEL-2", "MODEL-B", "MODEL-INCORRECT", 0.6, "unconfirmed"),
    ]
    result = evaluate(predictions, truth)
    metric = result.overall
    assert (metric.fields, metric.correct, metric.confirmed, metric.false_confirmed) == (4, 2, 2, 1)
    assert metric.accuracy == metric.confirmation_rate == metric.review_load == 0.5
    assert metric.false_confirmed_all == 0.25
    assert metric.false_confirmed_confirmed == 0.5
    assert metric.documents == 2 and metric.documents_without_review == 1
    assert metric.documents_without_review_rate == 0.5
    assert result.by_field["MODEL-A"].accuracy == 1.0
    assert result.by_field["MODEL-B"].accuracy == 0.0


def test_absent_predictions_require_review_and_zero_denominators_are_none() -> None:
    truth = [Truth("MODEL-1", "MODEL-A", "MODEL"), Truth("MODEL-1", "MODEL-B", "MODEL")]
    result = evaluate([Prediction("MODEL-1", "MODEL-A", "MODEL", 1.0, "confirmed")], truth)
    assert result.overall.accuracy == 0.5
    assert result.overall.absent_predictions == 1
    assert result.overall.review_load == 0.5 and result.overall.documents_without_review_rate == 0
    empty = evaluate([], [])
    assert empty.overall.fields == 0
    assert empty.overall.accuracy is None and empty.overall.false_confirmed_confirmed is None
    assert empty.overall.documents_without_review_rate is None and empty.by_field == {}
    assert evaluate([], truth).overall.review_load == 1.0


def test_input_universe_duplicates_states_scores_and_identity_are_validated() -> None:
    truth = Truth("MODEL-1", "MODEL-A", "MODEL")
    prediction = Prediction("MODEL-1", "MODEL-A", "MODEL", 0.5, "confirmed")
    with pytest.raises(ValueError, match="Truth identities"):
        evaluate([], [truth, truth])
    with pytest.raises(ValueError, match="Prediction identities"):
        evaluate([prediction, prediction], [truth])
    with pytest.raises(ValueError, match="annotated"):
        evaluate([prediction], [])
    with pytest.raises(ValueError, match="state"):
        evaluate(
            [replace(prediction, state=cast(Literal["confirmed", "unconfirmed"], "MODEL-invalid"))],
            [truth],
        )
    with pytest.raises(ValueError, match="identities"):
        evaluate([], [replace(truth, doc_id=" MODEL-1")])
    for score in (math.nan, math.inf, -0.1, 1.1):
        with pytest.raises(ValueError, match="confidence"):
            evaluate([replace(prediction, confidence=score)], [truth])
    assert evaluate([replace(prediction, value="model")], [truth]).overall.correct == 0


def test_documented_csv_formats_preserve_values_and_reject_malformed_files(tmp_path: Path) -> None:
    p = tmp_path / "predictions.csv"
    t = tmp_path / "truth.csv"
    t.write_text('doc_id,field,value\nMODEL-1,MODEL-A,"MODEL, value"\n')
    p.write_text(
        'doc_id,field,value,confidence,state\nMODEL-1,MODEL-A,"MODEL, value",1.0,confirmed\n'
    )
    assert evaluate(p, t).overall.accuracy == 1.0
    for body in (
        "doc_id,field,value,confidence,state\nMODEL-1,MODEL-A,MODEL,NaN,confirmed\n",
        "doc_id,field,value,confidence,state\nMODEL-1,MODEL-A,MODEL,0.9,MODEL\n",
        "doc_id,field,value,confidence,state\nMODEL-1,MODEL-A\n",
        "doc_id,field,value,state,confidence\n",
    ):
        p.write_text(body)
        with pytest.raises(ValueError):
            evaluate(p, t)
    t.write_text("MODEL,header\n")
    with pytest.raises(ValueError, match="columns"):
        evaluate([], t)


def test_risk_coverage_curve_handles_ties_endpoints_and_zero_confirmation() -> None:
    scores = [1.0, 0.8, 0.8, 0.0]
    correct = [True, True, False, False]
    points = risk_coverage_curve(scores, correct)
    assert [point.coverage for point in points] == [0.0, 0.25, 0.75, 1.0]
    assert points[0].conditional_risk is None
    assert points[-1].threshold == -1.0 and points[-1].joint_risk == 0.5
    assert points[2].conditional_risk == pytest.approx(1 / 3)
    for point in points:
        included = [i for i, score in enumerate(scores) if score > point.threshold]
        assert len(included) == point.confirmed
        assert sum(not correct[i] for i in included) == point.false_confirmed
    assert risk_coverage_curve([], []) == []


@pytest.mark.parametrize("function", [risk_coverage_curve, crc_threshold, ltt_threshold])
def test_all_calibration_functions_reject_bad_pairs(function: object) -> None:
    # Explicit branches preserve callable signatures in strict type checking.
    def call(scores: list[float], labels: list[bool]) -> None:
        if function is risk_coverage_curve:
            risk_coverage_curve(scores, labels)
        elif function is crc_threshold:
            crc_threshold(scores, labels, 0.1)
        else:
            ltt_threshold(scores, labels, 0.1, 0.1)

    for scores, labels in (
        ([0.5], []),
        ([math.nan], [True]),
        ([1.1], [True]),
        ([0.5], cast(list[bool], [1])),
    ):
        with pytest.raises(ValueError):
            call(scores, labels)


def test_crc_uses_finite_sample_correction_and_strict_tie_boundary() -> None:
    assert crc_threshold([], [], 0.1) == 1.0
    assert crc_threshold([0.9], [True], 0.1) == 1.0
    assert crc_threshold([0.9] * 9, [True] * 9, 0.1) == -1.0
    threshold = crc_threshold([0.8, 0.8, 0.9, 0.1], [False, False, True, True], 0.2)
    assert threshold == 0.8
    assert (
        sum(
            score > threshold and not label
            for score, label in zip([0.8, 0.8, 0.9, 0.1], [False, False, True, True], strict=True)
        )
        == 0
    )
    assert crc_threshold([1.0] * 20, [False] * 20, 0.1) == 1.0
    for alpha in (0.0, 1.0, -0.1, math.nan, math.inf):
        with pytest.raises(ValueError, match="alpha"):
            crc_threshold([0.9], [True], alpha)


def test_ltt_fixed_sequence_stops_at_first_failure_and_can_return_none() -> None:
    assert ltt_threshold([], [], 0.1, 0.1) is None
    assert ltt_threshold([0.9], [True], 0.1, 0.1) is None
    assert ltt_threshold([0.9] * 100, [True] * 100, 0.1, 0.1) == -1.0
    assert ltt_threshold([0.75] * 100, [False] * 100, 0.1, 0.1) == 0.75
    assert ltt_threshold([1.0] * 100, [False] * 100, 0.1, 0.1) == 1.0
    for value in (0.0, 1.0, math.nan, math.inf):
        with pytest.raises(ValueError):
            ltt_threshold([0.9], [True], value, 0.1)
        with pytest.raises(ValueError):
            ltt_threshold([0.9], [True], 0.1, value)


def test_pure_python_binomial_tail_matches_exact_small_n_sums() -> None:
    for size in (1, 10, 40):
        for probability in (0.01, 0.1, 0.5, 0.99):
            for errors in range(size + 1):
                expected = sum(
                    math.comb(size, k) * probability**k * (1 - probability) ** (size - k)
                    for k in range(errors + 1)
                )
                assert _binomial_cdf(errors, size, probability) == pytest.approx(
                    expected, abs=1e-12
                )
    assert _binomial_cdf(0, 10000, 0.5) == 0.0
    assert _binomial_cdf(-1, 10, 0.1) == 0.0


def test_statistical_guarantees_on_many_random_calibration_test_splits() -> None:
    rng = random.Random(6006)
    alpha, delta = 0.1, 0.1
    crc_population: list[float] = []
    crc_test: list[float] = []
    ltt_violations = 0
    ltt_coverage: list[float] = []
    splits = 500
    for _ in range(splits):
        sample = []
        for _ in range(256):
            score = rng.random()
            sample.append((score, rng.random() < score))
        rng.shuffle(sample)
        calibration, held_out = sample[:128], sample[128:]
        scores = [score for score, _ in calibration]
        correct = [label for _, label in calibration]
        crc = crc_threshold(scores, correct, alpha)
        ltt = ltt_threshold(scores, correct, alpha, delta)
        # Under Uniform scores with P(error|score)=1-score, the exact population
        # joint risk is (1-t)^2/2 for t in [0,1], and 1/2 at t=-1.
        population_risk = 0.5 * (1 - max(0.0, crc)) ** 2
        crc_population.append(population_risk)
        crc_test.append(sum(score > crc and not label for score, label in held_out) / len(held_out))
        if ltt is not None:
            risk = 0.5 * (1 - max(0.0, ltt)) ** 2
            ltt_violations += int(risk > alpha)
            ltt_coverage.append(1 - max(0.0, ltt))
    crc_mean = sum(crc_population) / splits
    test_mean = sum(crc_test) / splits
    violation_rate = ltt_violations / splits
    assert crc_mean <= alpha
    assert test_mean <= alpha
    assert violation_rate <= delta
    assert len(ltt_coverage) == splits and sum(ltt_coverage) / splits > 0.2
    print(
        f"MODEL simulation: {splits} splits; CRC population mean={crc_mean:.6f}; "
        f"CRC held-out mean={test_mean:.6f}; LTT risk violations={ltt_violations}/{splits}; "
        f"alpha={alpha}; delta={delta}."
    )


def _duplicate_truth(pair_id: str, same_job: bool, cross_lane: bool = False) -> DuplicateTruth:
    return DuplicateTruth(
        pair_id,
        same_job,
        "ORG-MODEL",
        "ORG-MODEL",
        "REF-MODEL",
        "REF-MODEL",
        "edi_api",
        "ai_inbox" if cross_lane else "edi_api",
    )


def test_duplicate_precision_recall_and_cross_lane_safety_are_independent() -> None:
    truth = [
        _duplicate_truth("MODEL-1", True),
        _duplicate_truth("MODEL-2", False),
        _duplicate_truth("MODEL-3", True, True),
        _duplicate_truth("MODEL-4", False, True),
    ]
    predictions = [
        DuplicatePrediction("MODEL-1", True, "update"),
        DuplicatePrediction("MODEL-2", True, "merge"),
        DuplicatePrediction("MODEL-3", False, "flag"),
        DuplicatePrediction("MODEL-4", False, "flag"),
    ]
    metric = evaluate_duplicates(predictions, truth)
    assert (
        metric.true_positive,
        metric.false_positive,
        metric.false_negative,
        metric.true_negative,
    ) == (1, 1, 1, 1)
    assert metric.precision == metric.recall == 0.5
    assert (
        metric.cross_lane_candidates == 2 and metric.cross_lane_auto_merged == 0 and metric.a02_ok
    )
    predictions[2] = DuplicatePrediction("MODEL-3", True, "update")
    metric = evaluate_duplicates(predictions, truth)
    assert metric.cross_lane_auto_merged == metric.cross_lane_not_flagged == 1 and not metric.a02_ok
    predictions[2] = DuplicatePrediction("MODEL-3", True, "merge")
    assert evaluate_duplicates(predictions, truth).cross_lane_auto_merged == 1
    predictions[0] = DuplicatePrediction("MODEL-1", True, "new")
    assert evaluate_duplicates(predictions, truth).same_lane_new_jobs == 1


def test_duplicate_absence_and_bad_input_are_visible() -> None:
    truth = [_duplicate_truth("MODEL-1", True, True)]
    result = evaluate_duplicates([], truth)
    assert result.absent_predictions == result.false_negative == result.cross_lane_not_flagged == 1
    assert result.precision is None and result.recall == 0 and not result.a02_ok
    assert evaluate_duplicates([], []).recall is None
    assert not evaluate_duplicates([], []).a02_ok
    prediction = DuplicatePrediction("MODEL-1", True, "flag")
    with pytest.raises(ValueError):
        evaluate_duplicates([], truth * 2)
    with pytest.raises(ValueError):
        evaluate_duplicates([prediction, prediction], truth)
    with pytest.raises(ValueError):
        evaluate_duplicates([prediction], [])
    with pytest.raises(ValueError):
        evaluate_duplicates([], [replace(truth[0], left_lane="")])
    unrelated = replace(truth[0], right_organization="ORG-MODEL-OTHER")
    assert (
        evaluate_duplicates([replace(prediction, action="new")], [unrelated]).cross_lane_candidates
        == 0
    )


def test_party_resolution_requires_zero_invention_and_blocks_failed_matches() -> None:
    truth = [
        PartyTruth("MODEL-1", "MODEL-party", "PARTY-MODEL-A"),
        PartyTruth("MODEL-2", "MODEL-party", None),
    ]
    allowed = {"PARTY-MODEL-A", "PARTY-MODEL-B"}
    predictions = [
        PartyPrediction("MODEL-1", "MODEL-party", "PARTY-MODEL-A", True),
        PartyPrediction("MODEL-2", "MODEL-party", None, False),
    ]
    metrics = evaluate_party_resolution(predictions, truth, allowed)
    assert metrics.passed and metrics.invented_parties == 0 and metrics.unresolved == 1
    predictions[1] = replace(predictions[1], master_id="PARTY-MODEL-INVENTED", usable=True)
    metrics = evaluate_party_resolution(predictions, truth, allowed)
    assert metrics.invented_parties == metrics.usable_violations == 1 and not metrics.passed
    predictions[0] = replace(predictions[0], master_id="PARTY-MODEL-B")
    metrics = evaluate_party_resolution(predictions, truth, allowed)
    assert metrics.wrong_master_matches == 1 and metrics.usable_violations == 2
    predictions[1] = replace(predictions[1], master_id=None, usable=True)
    assert evaluate_party_resolution(predictions, truth, allowed).usable_violations == 2


def test_party_absence_empty_and_invalid_truth_fail() -> None:
    truth = [PartyTruth("MODEL-1", "MODEL-party", "PARTY-MODEL-A")]
    allowed = {"PARTY-MODEL-A"}
    metric = evaluate_party_resolution([], truth, allowed)
    assert metric.absent_predictions == 1 and not metric.passed
    assert not evaluate_party_resolution([], [], allowed).passed
    prediction = PartyPrediction("MODEL-1", "MODEL-party", "PARTY-MODEL-A", True)
    with pytest.raises(ValueError):
        evaluate_party_resolution([], truth * 2, allowed)
    with pytest.raises(ValueError):
        evaluate_party_resolution([], truth, set())
    with pytest.raises(ValueError):
        evaluate_party_resolution([prediction, prediction], truth, allowed)
    with pytest.raises(ValueError):
        evaluate_party_resolution([prediction], [], allowed)
    with pytest.raises(ValueError):
        evaluate_party_resolution([], [], {""})


def test_synthetic_generator_is_reproducible_and_never_overwrites(tmp_path: Path) -> None:
    first = generate_synthetic(tmp_path / "MODEL-A", seed=1006, n_documents=10)
    second = generate_synthetic(tmp_path / "MODEL-B", seed=1006, n_documents=10)
    third = generate_synthetic(tmp_path / "MODEL-C", seed=1007, n_documents=10)
    assert all(
        left.read_bytes() == right.read_bytes() for left, right in zip(first, second, strict=True)
    )
    assert first[0].read_bytes() != third[0].read_bytes()
    metric = evaluate(*first).overall
    assert metric.documents == 10 and metric.fields == 30
    before = first[0].read_bytes()
    with pytest.raises(FileExistsError):
        generate_synthetic(tmp_path / "MODEL-A")
    assert first[0].read_bytes() == before
    with pytest.raises(ValueError):
        generate_synthetic(tmp_path / "MODEL-invalid", n_documents=-1)
    assert (
        evaluate(*generate_synthetic(tmp_path / "MODEL-empty", n_documents=0)).overall.fields == 0
    )
