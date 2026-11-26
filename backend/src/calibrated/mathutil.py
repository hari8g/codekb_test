"""Small numeric helpers: logistic regression and calibration metrics."""

from __future__ import annotations

from typing import Any

import numpy as np


def sigmoid(z: Any) -> Any:
    return 1.0 / (1.0 + np.exp(-np.clip(z, -30, 30)))


def fit_logistic(
    x: np.ndarray, y: np.ndarray, l2: float = 1.0, steps: int = 800, lr: float = 0.2
) -> dict[str, Any]:
    """L2-regularised logistic regression on standardised features, by gradient descent.

    Returns {"mean", "std", "w", "b"} as plain lists so it can be stored as JSON.
    """
    x = np.asarray(x, dtype=np.float64)
    y = np.asarray(y, dtype=np.float64)
    mean = x.mean(axis=0)
    std = x.std(axis=0)
    std[std < 1e-9] = 1.0
    z = (x - mean) / std
    n, d = z.shape
    w = np.zeros(d)
    base = float(np.clip(y.mean(), 1e-4, 1 - 1e-4))
    b = float(np.log(base / (1 - base)))
    for _ in range(steps):
        p = sigmoid(z @ w + b)
        grad_w = z.T @ (p - y) / n + l2 * w / n
        grad_b = float(np.mean(p - y))
        w -= lr * grad_w
        b -= lr * grad_b
    return {"mean": mean.tolist(), "std": std.tolist(), "w": w.tolist(), "b": b}


def predict_logistic(model: dict[str, Any], x: np.ndarray) -> np.ndarray:
    x = np.asarray(x, dtype=np.float64)
    z = (x - np.asarray(model["mean"])) / np.asarray(model["std"])
    return sigmoid(z @ np.asarray(model["w"]) + model["b"])


def brier(p: np.ndarray, y: np.ndarray) -> float:
    return float(np.mean((np.asarray(p) - np.asarray(y)) ** 2))


def reliability(p: np.ndarray, y: np.ndarray, bins: int = 5) -> tuple[list[dict], float]:
    """Reliability table and expected calibration error.

    Each bin reports the mean predicted probability, the share that actually
    happened and how many items fell in it. ECE is the count-weighted gap.
    """
    p = np.asarray(p, dtype=np.float64)
    y = np.asarray(y, dtype=np.float64)
    edges = np.linspace(0.0, 1.0, bins + 1)
    table, ece = [], 0.0
    for i in range(bins):
        lo, hi = edges[i], edges[i + 1]
        mask = (p >= lo) & (p < hi) if i < bins - 1 else (p >= lo) & (p <= hi)
        count = int(mask.sum())
        if count == 0:
            table.append({"range": f"{lo:.1f} to {hi:.1f}", "count": 0, "predicted": None, "observed": None})
            continue
        predicted = float(p[mask].mean())
        observed = float(y[mask].mean())
        ece += count / len(p) * abs(predicted - observed)
        table.append(
            {
                "range": f"{lo:.1f} to {hi:.1f}",
                "count": count,
                "predicted": round(predicted, 3),
                "observed": round(observed, 3),
            }
        )
    return table, float(ece)


def auc(p: np.ndarray, y: np.ndarray) -> float | None:
    """Chance that a random positive is ranked above a random negative (ties count half)."""
    p = np.asarray(p, dtype=np.float64)
    y = np.asarray(y)
    n_pos, n_neg = int((y == 1).sum()), int((y == 0).sum())
    if n_pos == 0 or n_neg == 0:
        return None
    order = np.argsort(p, kind="stable")
    values = p[order]
    sorted_ranks = np.arange(1, len(p) + 1, dtype=np.float64)
    start = 0
    while start < len(values):
        end = start
        while end + 1 < len(values) and values[end + 1] == values[start]:
            end += 1
        sorted_ranks[start : end + 1] = (start + end + 2) / 2.0
        start = end + 1
    ranks = np.empty(len(p))
    ranks[order] = sorted_ranks
    return float((ranks[y == 1].sum() - n_pos * (n_pos + 1) / 2) / (n_pos * n_neg))
