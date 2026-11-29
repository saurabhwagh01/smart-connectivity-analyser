"""
Smart Internet Connectivity Analyser
AI Evaluation Script

Runs a chronological holdout evaluation without overwriting the
existing trained models.

* Prediction: the earliest 80% of records train, the latest 20% test.
* Anomaly thresholds (issue #40): the same latest 20% is the test set.
  The earlier 80% is split again chronologically into training records
  (the autoencoder and its scaler) and validation records (threshold
  calibration). Thresholds are chosen on validation errors only and then
  scored on the independent test set, so no test record influences the
  threshold it is evaluated with.

Run from the project root:
    python backend/evaluate_ai.py
"""

from pathlib import Path
import math
import json

import torch
import torch.nn as nn

from ai_engine import (
    FEATURES,
    SEQUENCE_LENGTH,
    ConnectivityPredictor,
    TransformerAutoencoder,
    load_network_data,
)
from anomaly_calibration import (
    DEFAULT_COMPARISON,
    InsufficientDataError,
    chronological_split,
    error_statistics,
    evaluate_on_test,
)

BASE_DIR = Path(__file__).resolve().parent.parent
RESULT_PATH = BASE_DIR / "backend" / "ai_evaluation_results.json"

TRAIN_RATIO = 0.80
# Share of the pre-test records held out to calibrate anomaly thresholds
# (0.25 of the first 80% = 20% of all records).
ANOMALY_VALIDATION_RATIO = 0.25
ANOMALY_MIN_TRAINING_RECORDS = 20
ANOMALY_MIN_VALIDATION_RECORDS = 5
SEED = 42


def load_complete_data():
    """Complete records in real chronological order.

    Reuses ``ai_engine.load_network_data()``, which orders records by
    their canonical UTC instant (then id), so stored timestamps with
    different UTC offsets or formats are still ordered correctly
    (issue #39). Text order of the timestamp column is not used.
    """

    return load_network_data()


def calculate_scaler(data):
    values = [item["values"] for item in data]
    means = []
    stds = []

    for index in range(len(FEATURES)):
        column = [row[index] for row in values]
        mean = sum(column) / len(column)

        variance = sum(
            (value - mean) ** 2 for value in column
        ) / len(column)

        std = math.sqrt(variance)

        if std < 1e-8:
            std = 1.0

        means.append(mean)
        stds.append(std)

    return {"mean": means, "std": stds}


def normalize(values, scaler):
    return [
        (value - scaler["mean"][i]) / scaler["std"][i]
        for i, value in enumerate(values)
    ]


def denormalize(value, scaler, feature_index):
    return (
        value * scaler["std"][feature_index]
        + scaler["mean"][feature_index]
    )


def create_sequences(data, scaler):
    normalized = [
        normalize(item["values"], scaler)
        for item in data
    ]

    sequences = []
    targets = []

    for i in range(len(normalized) - SEQUENCE_LENGTH):
        sequences.append(
            normalized[i:i + SEQUENCE_LENGTH]
        )
        targets.append(
            normalized[i + SEQUENCE_LENGTH][-1]
        )

    return sequences, targets


def train_predictor(train_data, epochs=100, learning_rate=0.001):
    scaler = calculate_scaler(train_data)

    sequences, targets = create_sequences(
        train_data, scaler
    )

    if len(sequences) < 10:
        raise RuntimeError(
            "Not enough training sequences."
        )

    x = torch.tensor(
        sequences, dtype=torch.float32
    )
    y = torch.tensor(
        targets, dtype=torch.float32
    )

    torch.manual_seed(SEED)

    model = ConnectivityPredictor()
    optimizer = torch.optim.Adam(
        model.parameters(),
        lr=learning_rate
    )
    loss_function = nn.MSELoss()

    model.train()
    final_loss = None

    for _ in range(epochs):
        optimizer.zero_grad()

        prediction = model(x)

        loss = loss_function(
            prediction, y
        )

        loss.backward()
        optimizer.step()

        final_loss = float(loss.item())

    return model, scaler, final_loss


def evaluate_predictor(
    model,
    scaler,
    all_data,
    train_count
):
    normalized = [
        normalize(item["values"], scaler)
        for item in all_data
    ]

    predictions = []
    actuals = []

    score_index = FEATURES.index(
        "connectivity_score"
    )

    model.eval()

    for i in range(
        len(normalized) - SEQUENCE_LENGTH
    ):
        target_index = i + SEQUENCE_LENGTH

        if target_index < train_count:
            continue

        sequence = torch.tensor(
            [normalized[i:i + SEQUENCE_LENGTH]],
            dtype=torch.float32
        )

        with torch.no_grad():
            prediction = model(
                sequence
            ).item()

        predicted_score = denormalize(
            prediction,
            scaler,
            score_index
        )

        actual_score = all_data[
            target_index
        ]["values"][score_index]

        predictions.append(
            predicted_score
        )
        actuals.append(
            actual_score
        )

    if not predictions:
        raise RuntimeError(
            "No unseen test sequences available."
        )

    absolute_errors = [
        abs(p - a)
        for p, a in zip(predictions, actuals)
    ]

    squared_errors = [
        (p - a) ** 2
        for p, a in zip(predictions, actuals)
    ]

    mae = (
        sum(absolute_errors)
        / len(absolute_errors)
    )

    rmse = math.sqrt(
        sum(squared_errors)
        / len(squared_errors)
    )

    actual_mean = (
        sum(actuals) / len(actuals)
    )

    ss_total = sum(
        (actual - actual_mean) ** 2
        for actual in actuals
    )

    ss_residual = sum(
        (actual - predicted) ** 2
        for actual, predicted
        in zip(actuals, predictions)
    )

    r2 = None

    if ss_total > 1e-12:
        r2 = 1 - (
            ss_residual / ss_total
        )

    return {
        "test_predictions": len(predictions),
        "mae": round(mae, 4),
        "rmse": round(rmse, 4),
        "r2": (
            None
            if r2 is None
            else round(r2, 4)
        )
    }


def train_anomaly_model(
    train_data,
    epochs=100,
    learning_rate=0.001
):
    scaler = calculate_scaler(train_data)

    normalized = [
        normalize(item["values"], scaler)
        for item in train_data
    ]

    inputs = torch.tensor(
        normalized,
        dtype=torch.float32
    ).unsqueeze(1)

    torch.manual_seed(SEED)

    model = TransformerAutoencoder()

    optimizer = torch.optim.Adam(
        model.parameters(),
        lr=learning_rate
    )

    loss_function = nn.MSELoss()

    model.train()

    for _ in range(epochs):
        optimizer.zero_grad()

        reconstructed = model(inputs)
        target = inputs[:, -1, :]

        loss = loss_function(
            reconstructed, target
        )

        loss.backward()
        optimizer.step()

    return model, scaler


def reconstruction_errors(
    model,
    scaler,
    data
):
    normalized = [
        normalize(item["values"], scaler)
        for item in data
    ]

    inputs = torch.tensor(
        normalized,
        dtype=torch.float32
    ).unsqueeze(1)

    model.eval()

    with torch.no_grad():
        reconstructed = model(inputs)

    target = inputs[:, -1, :]

    errors = torch.mean(
        (reconstructed - target) ** 2,
        dim=1
    )

    return [
        float(error)
        for error in errors
    ]


def evaluate_anomaly(
    development_data,
    test_data,
    epochs=100,
    strategies=DEFAULT_COMPARISON,
):
    """Train, calibrate and test the anomaly thresholds without leakage.

    ``development_data`` (everything before the test period) is split
    chronologically into training and validation records. The model and
    scaler see training records only, thresholds are calibrated on the
    validation errors only, and every threshold is then scored on
    ``test_data``, which played no part in choosing it.
    """

    try:
        anomaly_train, anomaly_validation = chronological_split(
            development_data,
            ANOMALY_VALIDATION_RATIO,
            ANOMALY_MIN_TRAINING_RECORDS,
            ANOMALY_MIN_VALIDATION_RECORDS,
        )
        skipped_reason = None
    except InsufficientDataError as error:
        # Too little data for a separate validation period: still report
        # the training-error baseline, but calibrate nothing.
        anomaly_train, anomaly_validation = list(development_data), []
        skipped_reason = str(error)

    model, scaler = train_anomaly_model(anomaly_train, epochs=epochs)

    train_errors = reconstruction_errors(model, scaler, anomaly_train)
    test_errors = reconstruction_errors(model, scaler, test_data)

    # Training-error baseline (kept for comparison with earlier results).
    sorted_errors = sorted(train_errors)
    threshold = sorted_errors[int(0.95 * (len(sorted_errors) - 1))]
    anomaly_count = sum(error > threshold for error in test_errors)

    metrics = {
        "training_records": len(anomaly_train),
        "validation_records": len(anomaly_validation),
        "test_records": len(test_data),
        "training_average_reconstruction_error":
            round(sum(train_errors) / len(train_errors), 6),
        "test_average_reconstruction_error":
            round(sum(test_errors) / len(test_errors), 6),
        "threshold_95_percentile":
            round(threshold, 6),
        "test_records_above_threshold":
            anomaly_count,
        "test_anomaly_rate_percent":
            round(100 * anomaly_count / len(test_errors), 2),
    }

    if skipped_reason is not None:
        metrics["threshold_calibration"] = {
            "available": False,
            "reason": skipped_reason,
        }
        return metrics

    validation_errors = reconstruction_errors(
        model, scaler, anomaly_validation
    )
    metrics["validation_average_reconstruction_error"] = round(
        sum(validation_errors) / len(validation_errors), 6
    )
    metrics["threshold_calibration"] = {
        "available": True,
        "calibrated_on": "validation",
        "evaluated_on": "test",
        "training_records": len(anomaly_train),
        "validation_records": len(anomaly_validation),
        "test_records": len(test_data),
        "validation_error_statistics": error_statistics(validation_errors),
        "test_error_statistics": error_statistics(test_errors),
        "strategies": evaluate_on_test(
            validation_errors, test_errors, strategies
        ),
    }
    return metrics


def main():
    torch.manual_seed(SEED)

    data = load_complete_data()

    print("=" * 60)
    print("SMART CONNECTIVITY ANALYSER - AI EVALUATION")
    print("=" * 60)

    print(f"Complete records: {len(data)}")

    train_count = int(
        len(data) * TRAIN_RATIO
    )

    train_data = data[:train_count]
    test_data = data[train_count:]

    print(f"Training records: {len(train_data)}")
    print(f"Unseen test records: {len(test_data)}")

    if len(train_data) <= SEQUENCE_LENGTH:
        raise RuntimeError(
            "Training portion is too small."
        )

    print()
    print("Training temporary Transformer + TCN...")

    predictor, predictor_scaler, final_loss = (
        train_predictor(train_data)
    )

    prediction_metrics = evaluate_predictor(
        predictor,
        predictor_scaler,
        data,
        train_count
    )

    prediction_metrics[
        "final_training_loss"
    ] = round(final_loss, 6)

    print()
    print("PREDICTION RESULTS")
    print("-" * 60)
    print(
        f"Test predictions: "
        f"{prediction_metrics['test_predictions']}"
    )
    print(
        f"MAE:  {prediction_metrics['mae']}"
    )
    print(
        f"RMSE: {prediction_metrics['rmse']}"
    )
    print(
        f"R2:   {prediction_metrics['r2']}"
    )

    print()
    print("Training temporary Transformer Autoencoder...")

    anomaly_metrics = evaluate_anomaly(train_data, test_data)
    calibration_results = anomaly_metrics["threshold_calibration"]

    print()
    print("ANOMALY RESULTS")
    print("-" * 60)
    print(
        f"Training average error: "
        f"{anomaly_metrics['training_average_reconstruction_error']}"
    )
    print(
        f"Test average error: "
        f"{anomaly_metrics['test_average_reconstruction_error']}"
    )
    print(
        f"95% threshold (training errors): "
        f"{anomaly_metrics['threshold_95_percentile']}"
    )
    print(
        f"Test records above threshold: "
        f"{anomaly_metrics['test_records_above_threshold']}/{len(test_data)}"
    )
    print(
        f"Test anomaly rate: "
        f"{anomaly_metrics['test_anomaly_rate_percent']}%"
    )

    if calibration_results["available"]:
        print()
        print(
            "Thresholds calibrated on validation, scored on test "
            f"({calibration_results['validation_records']} validation, "
            f"{calibration_results['test_records']} test records):"
        )
        for row in calibration_results["strategies"]:
            print(
                f"  {row['label']:<20} threshold={row['threshold']:.6f} "
                "validation above="
                f"{row['validation']['percent_above_threshold']:.1f}% "
                f"test above={row['test']['percent_above_threshold']:.1f}%"
            )
    else:
        print()
        print(f"Threshold calibration skipped: {calibration_results['reason']}")

    results = {
        "evaluation_type":
            "Chronological 80/20 holdout; anomaly thresholds calibrated "
            "on a separate validation period",
        "total_complete_records":
            len(data),
        "training_records":
            len(train_data),
        "unseen_test_records":
            len(test_data),
        "prediction_model":
            "Transformer + TCN",
        "anomaly_model":
            "Transformer Autoencoder",
        "prediction":
            prediction_metrics,
        "anomaly":
            anomaly_metrics,
        "note":
            "Existing trained models were not overwritten. "
            "Anomaly thresholds were calibrated on validation records "
            "and evaluated on the unseen test records. "
            "Anomaly precision, recall and F1 require "
            "labelled anomaly records and are not calculated."
    }

    RESULT_PATH.write_text(
        json.dumps(
            results,
            indent=2
        ),
        encoding="utf-8"
    )

    print()
    print("=" * 60)
    print("Evaluation completed.")
    print(
        f"Results saved to: {RESULT_PATH}"
    )
    print("=" * 60)


if __name__ == "__main__":
    main()
