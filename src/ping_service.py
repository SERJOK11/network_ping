from __future__ import annotations

import locale
import platform
import re
import subprocess
from dataclasses import dataclass
from datetime import datetime
from math import ceil


@dataclass
class PingResult:
    host: str
    timestamp: str
    sent: int
    received: int
    packet_loss_percent: float
    response_times_ms: list[float]
    raw_output: str
    success: bool


def _decode_output(raw_output: bytes) -> str:
    if platform.system().lower() == "windows":
        encodings = ["oem", "cp866", locale.getpreferredencoding(False), "cp1251", "utf-8"]
    else:
        encodings = [locale.getpreferredencoding(False), "utf-8"]
    for encoding in encodings:
        try:
            return raw_output.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw_output.decode("utf-8", errors="replace")


def _build_ping_command(host: str, count: int, timeout_ms: int) -> list[str]:
    system_name = platform.system().lower()
    if system_name == "windows":
        return ["ping", "-n", str(count), "-w", str(timeout_ms), host]

    timeout_seconds = max(1, ceil(timeout_ms / 1000))
    return ["ping", "-c", str(count), "-W", str(timeout_seconds), host]


def _extract_response_times(output: str) -> list[float]:
    patterns = [
        re.compile(r"time[=<]\s*(\d+(?:[.,]\d+)?)\s*ms", re.IGNORECASE),
        re.compile(r"время[=<]?\s*(\d+(?:[.,]\d+)?)\s*мс", re.IGNORECASE),
    ]
    response_times: list[float] = []

    for line in output.splitlines():
        normalized_line = line.replace("<", "=")
        matched = False
        for pattern in patterns:
            match = pattern.search(normalized_line)
            if match:
                response_times.append(float(match.group(1).replace(",", ".")))
                matched = True
                break
        if matched:
            continue

        if re.search(r"(time|время)\s*[=<]\s*1\s*(ms|мс)", normalized_line, re.IGNORECASE):
            response_times.append(1.0)

    return response_times


def _extract_packet_stats(output: str, requested_count: int, received: int) -> tuple[int, int, float]:
    windows_match = re.search(
        r"(?:sent|отправлено)\s*=\s*(\d+).*?(?:received|получено)\s*=\s*(\d+).*?(?:lost|потеряно)\s*=\s*(\d+).*?(\d+)%",
        output,
        re.IGNORECASE | re.DOTALL,
    )
    if windows_match:
        sent = int(windows_match.group(1))
        received_packets = int(windows_match.group(2))
        packet_loss = float(windows_match.group(4))
        return sent, received_packets, packet_loss

    linux_match = re.search(
        r"(\d+)\s+packets transmitted,\s+(\d+)\s+(?:packets )?received.*?(\d+(?:[.,]\d+)?)%\s+packet loss",
        output,
        re.IGNORECASE | re.DOTALL,
    )
    if linux_match:
        sent = int(linux_match.group(1))
        received_packets = int(linux_match.group(2))
        packet_loss = float(linux_match.group(3).replace(",", "."))
        return sent, received_packets, packet_loss

    sent = requested_count
    packet_loss = round(((sent - received) / sent) * 100, 2) if sent else 100.0
    return sent, received, packet_loss


def run_ping(host: str, count: int = 4, timeout_ms: int = 1000) -> PingResult:
    command = _build_ping_command(host, count, timeout_ms)
    completed = subprocess.run(
        command,
        capture_output=True,
        text=False,
        check=False,
    )

    combined_output = completed.stdout + completed.stderr
    decoded_output = _decode_output(combined_output)
    response_times = _extract_response_times(decoded_output)
    sent, received, packet_loss = _extract_packet_stats(decoded_output, count, len(response_times))

    return PingResult(
        host=host,
        timestamp=datetime.now().isoformat(timespec="seconds"),
        sent=sent,
        received=received,
        packet_loss_percent=packet_loss,
        response_times_ms=response_times,
        raw_output=decoded_output,
        success=received > 0,
    )
