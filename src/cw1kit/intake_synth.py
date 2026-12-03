"""Generate small, explicitly synthetic MODEL evaluation files (R1-AC2)."""

from __future__ import annotations

import csv
import random
from pathlib import Path


def generate_synthetic(
    directory: Path, seed: int = 1701, n_documents: int = 100
) -> tuple[Path, Path]:
    """Create reproducible predictions.csv/truth.csv without overwriting (R1-AC2).

    The three MODEL fields per document are for evaluator examples. For statistical
    calibration, select independent field units; do not infer independence from
    a real document merely because this generator samples independent errors.
    """
    if n_documents < 0:
        raise ValueError("The document count must be nonnegative.")
    directory.mkdir(parents=True, exist_ok=True)
    predictions = directory / "predictions.csv"
    truth = directory / "truth.csv"
    if predictions.exists() or truth.exists():
        raise FileExistsError("Evaluation files already exist; use a new directory.")
    rng = random.Random(seed)
    with (
        predictions.open("x", encoding="utf-8", newline="") as p_file,
        truth.open("x", encoding="utf-8", newline="") as t_file,
    ):
        p_writer = csv.writer(p_file)
        t_writer = csv.writer(t_file)
        p_writer.writerow(("doc_id", "field", "value", "confidence", "state"))
        t_writer.writerow(("doc_id", "field", "value"))
        for index in range(n_documents):
            doc_id = f"DOC-MODEL-{index:05d}"
            for field in ("MODEL_reference", "MODEL_location", "MODEL_service"):
                expected = f"MODEL-{field}-{index:05d}"
                score = rng.random()
                value = expected if rng.random() < score else f"MODEL-INCORRECT-{index:05d}"
                p_writer.writerow(
                    (
                        doc_id,
                        field,
                        value,
                        repr(score),
                        "confirmed" if score > 0.8 else "unconfirmed",
                    )
                )
                t_writer.writerow((doc_id, field, expected))
    return predictions, truth
