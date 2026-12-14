"""Small invented PROCESS frames (no customer values)."""
from __future__ import annotations

import numpy as np
import pandas as pd


def process_frame(seed: int = 0, minutes: int = 120, per_minute: int = 6, keys=(("DB.READER", "P_A"), ("DB.WRITER", "P_B")),
                  start: str = "2000-01-03 09:00:00", extras: bool = True) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    base = pd.Timestamp(start)
    records = []
    tx = 0
    for minute in range(minutes):
        for _ in range(per_minute):
            tx += 1
            moment = base + pd.Timedelta(minutes=minute) + pd.Timedelta(milliseconds=int(rng.integers(0, 50_000)))
            first = None
            for position, (adapter, process) in enumerate(keys):
                elapsed = float(np.round(rng.lognormal(6 + position, 0.3)))
                begin = moment if first is None else first + pd.Timedelta(milliseconds=int(rng.integers(1, 30)))
                end = begin + pd.Timedelta(milliseconds=elapsed)
                records.append({"transactionId": f"T{tx}", "processId": process,
                                "dependProcessId": None if position == 0 else keys[position - 1][1],
                                "processHubId": "H1", "adapterType": adapter, "channelId": "C1", "status": "S",
                                "startTime": begin, "endTime": end, "successCount": 10.0, "errorCount": 0.0,
                                "totalCount": 10.0 if adapter.startswith("DB") else 500.0, "retryCount": 0.0})
                first = end
    frame = pd.DataFrame(records)
    if extras:
        extra = [
            {"transactionId": "X1", "processId": "P_A", "dependProcessId": None, "processHubId": "H1", "adapterType": "DB.READER",
             "channelId": "C1", "status": "F", "startTime": base + pd.Timedelta(minutes=5, seconds=3),
             "endTime": base + pd.Timedelta(minutes=6, seconds=1), "successCount": 0.0, "errorCount": 1.0, "totalCount": 1.0,
             "retryCount": 0.0},
            {"transactionId": "X2", "processId": "P_A", "dependProcessId": None, "processHubId": "H1", "adapterType": "DB.READER",
             "channelId": "C1", "status": "N", "startTime": base + pd.Timedelta(minutes=7, seconds=3), "endTime": pd.NaT,
             "successCount": np.nan, "errorCount": np.nan, "totalCount": 0.0, "retryCount": 0.0},
            {"transactionId": "X3", "processId": "P_A", "dependProcessId": None, "processHubId": "H1", "adapterType": "DB.READER",
             "channelId": "C1", "status": "S", "startTime": base + pd.Timedelta(minutes=9, seconds=3),
             "endTime": base + pd.Timedelta(minutes=9, seconds=1), "successCount": 1.0, "errorCount": 0.0, "totalCount": 1.0,
             "retryCount": 0.0},
            {"transactionId": "X4", "processId": None, "dependProcessId": None, "processHubId": "H1", "adapterType": "DB.READER",
             "channelId": "C1", "status": "S", "startTime": base, "endTime": base, "successCount": 1.0, "errorCount": 0.0,
             "totalCount": 1.0, "retryCount": 0.0},
            {"transactionId": "X5", "processId": "P_A", "dependProcessId": None, "processHubId": "H1", "adapterType": "DB.READER",
             "channelId": "C1", "status": "S", "startTime": pd.NaT, "endTime": pd.NaT, "successCount": 1.0, "errorCount": 0.0,
             "totalCount": 1.0, "retryCount": 0.0},
        ]
        frame = pd.concat([frame, pd.DataFrame(extra)], ignore_index=True)
    frame["startTime"] = pd.to_datetime(frame["startTime"])
    frame["endTime"] = pd.to_datetime(frame["endTime"])
    frame["elapsed_ms"] = (frame["endTime"] - frame["startTime"]).dt.total_seconds() * 1000
    frame["day"] = frame["startTime"].dt.strftime("%Y-%m-%d")
    for column in ("adapterType", "status", "processId", "dependProcessId", "processHubId", "channelId"):
        frame[column] = frame[column].astype("category")
    return frame
