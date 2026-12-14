"""Import paths for server pure functions and the older research loader (research -> server is allowed, never the reverse)."""
from __future__ import annotations

import sys
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent
REPO = PACKAGE_DIR.parents[2]
SERVER_WORKER = REPO / "server" / "worker"
RESEARCH_CODE = REPO / "research" / "anomaly_detection" / "code"
CONTRACTS = REPO / "server" / "contracts"
PROTOCOL = PACKAGE_DIR / "protocol.json"


def ensure() -> None:
    for path in (SERVER_WORKER, RESEARCH_CODE):
        text = str(path)
        if text not in sys.path:
            sys.path.insert(0, text)


def load_protocol(path: str | Path | None = None) -> dict:
    import json

    return json.loads(Path(path or PROTOCOL).read_text(encoding="utf-8"))
