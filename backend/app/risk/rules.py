"""Deterministic transaction velocity and per-merchant amount-spike rules."""

from __future__ import annotations

from datetime import timedelta
from math import sqrt
from typing import Iterable

from app.config import (
    AMOUNT_ZSCORE_REVIEW_THRESHOLD,
    VELOCITY_REVIEW_COUNT,
    VELOCITY_WINDOW_MINUTES,
)
from app.models.schemas import RuleResult, Transaction
from app.infrastructure import telemetry


def _as_timestamp(value: Transaction | object):
    """Read a timestamp from a transaction-like object."""

    return value.timestamp if isinstance(value, Transaction) else value


def merchant_amount_z_score(amount: float, historical_amounts: Iterable[float]) -> float:
    """Calculate a population z-score, returning zero when history is insufficient."""

    values = [float(item) for item in historical_amounts]
    if len(values) < 2:
        return 0.0
    mean = sum(values) / len(values)
    variance = sum((item - mean) ** 2 for item in values) / len(values)
    deviation = sqrt(variance)
    return 0.0 if deviation == 0 else (float(amount) - mean) / deviation


@telemetry.tracked("scoring", "rules")
def evaluate_rules(transaction: Transaction, history: Iterable[Transaction] = ()) -> RuleResult:
    """Flag bursts and unusually large amounts using only current merchant history."""

    history_list = list(history)
    window_start = transaction.timestamp - timedelta(minutes=VELOCITY_WINDOW_MINUTES)
    merchant_history = [
        item
        for item in history_list
        if item.merchant_id == transaction.merchant_id
        and window_start <= item.timestamp <= transaction.timestamp
    ]
    merchant_amounts = [
        item.amount for item in history_list if item.merchant_id == transaction.merchant_id
    ]
    velocity_count = len(merchant_history) + 1
    z_score = merchant_amount_z_score(transaction.amount, merchant_amounts)
    velocity_flag = velocity_count >= VELOCITY_REVIEW_COUNT
    amount_spike_flag = z_score >= AMOUNT_ZSCORE_REVIEW_THRESHOLD
    flags: list[str] = []
    if velocity_flag:
        flags.append(f"{velocity_count} merchant transactions in {VELOCITY_WINDOW_MINUTES} minutes")
    if amount_spike_flag:
        flags.append(f"amount is {z_score:.1f} standard deviations above merchant history")
    return RuleResult(
        velocity_count=velocity_count,
        amount_z_score=round(z_score, 4),
        velocity_flag=velocity_flag,
        amount_spike_flag=amount_spike_flag,
        flags=flags,
    )
