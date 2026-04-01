from __future__ import annotations

from statistics import mean

from ping_service import PingResult


def calculate_jitter(response_times_ms: list[float]) -> float:
    if len(response_times_ms) < 2:
        return 0.0

    deltas = [
        abs(current - previous)
        for previous, current in zip(response_times_ms, response_times_ms[1:])
    ]
    return round(mean(deltas), 2)


def build_measurement_rows(result: PingResult) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []

    for sequence_number in range(result.sent):
        response_time = result.response_times_ms[sequence_number] if sequence_number < len(result.response_times_ms) else None
        rows.append(
            {
                "timestamp": result.timestamp,
                "host": result.host,
                "sequence": sequence_number + 1,
                "status": "success" if response_time is not None else "timeout",
                "response_time_ms": response_time,
            }
        )

    return rows


def summarize_result(result: PingResult) -> dict[str, object]:
    response_times = result.response_times_ms
    availability = round((result.received / result.sent) * 100, 2) if result.sent else 0.0

    return {
        "timestamp": result.timestamp,
        "host": result.host,
        "sent": result.sent,
        "received": result.received,
        "packet_loss_percent": round(result.packet_loss_percent, 2),
        "availability_percent": availability,
        "min_latency_ms": round(min(response_times), 2) if response_times else None,
        "avg_latency_ms": round(mean(response_times), 2) if response_times else None,
        "max_latency_ms": round(max(response_times), 2) if response_times else None,
        "jitter_ms": calculate_jitter(response_times),
    }
