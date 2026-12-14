"""Two environments: main (pandas 3) runs `-m "not generation_env"`, generation env (pandas 2) runs `-m generation_env`."""
import sys
from pathlib import Path

import pandas as pd
import pytest

REPO = Path(__file__).resolve().parents[4]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

PANDAS_MAJOR = int(pd.__version__.split(".")[0])


def pytest_configure(config):
    config.addinivalue_line("markers", "generation_env: needs the generation-only environment (pandas 2, copulas, numalogic)")


def pytest_collection_modifyitems(config, items):
    for item in items:
        if "generation_env" in item.keywords and PANDAS_MAJOR >= 3:
            item.add_marker(pytest.mark.skip(reason="generation-only environment (pandas 2) required"))
        if "generation_env" not in item.keywords and PANDAS_MAJOR < 3:
            item.add_marker(pytest.mark.skip(reason="main environment test"))
