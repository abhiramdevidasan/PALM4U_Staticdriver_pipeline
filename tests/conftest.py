"""Shared test setup: paths, sys.path and a skip helper for data-dependent tests."""
import sys
from pathlib import Path

import pytest

SCRIPTS: Path = Path(__file__).resolve().parent.parent  # repository folder
ROOT: Path = SCRIPTS.parent  # project folder with the data (root = ".." in pipeline.toml)
# The author's v2 drivers; the data tests that use them are skipped when the folder is missing.
V2: Path = ROOT / "Working Folder" / "Static drivers v2"

if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))


def needs(*paths) -> pytest.MarkDecorator:
    """Skip the test unless every given path exists."""
    missing = [str(p) for p in paths if not Path(p).exists()]
    return pytest.mark.skipif(
        bool(missing), reason="missing test data: " + ", ".join(missing)
    )
