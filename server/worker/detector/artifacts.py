"""운영 산출물의 허용 경로와 내용 해시를 검사한다."""

from __future__ import annotations

import hashlib
from pathlib import Path


def verified_artifact_path(root: Path | None, relative_path: str, expected_hash: str,
                           suffixes: tuple[str, ...] = (".joblib",)) -> str | None:
    """`root` 안의 파일이고 확장자가 `suffixes` 중 하나이며 SHA-256이 `expected_hash`와 같을 때만 경로를 돌려준다.

    기본은 `.joblib`만(행 모델 경로 그대로). 시계열 산출물 `fit.json`은 `suffixes=(".json",)`로 부른다
    (model-version.md "시계열 모델" 절 — fit은 피클 없는 JSON).
    """
    if root is None or not isinstance(relative_path, str):
        return None
    try:
        base = root.resolve(strict=True)
        path = (base / relative_path).resolve(strict=True)
        if not path.is_relative_to(base) or not path.is_file() or path.suffix not in suffixes:
            return None
        digest = hashlib.sha256()
        with path.open("rb") as source:
            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(chunk)
        return str(path) if digest.hexdigest() == expected_hash else None
    except (OSError, ValueError):
        return None
