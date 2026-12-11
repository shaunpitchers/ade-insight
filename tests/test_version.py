from __future__ import annotations

import re
from pathlib import Path

from ade_insight import __version__


def test_version_matches_pyproject():
    text = (Path(__file__).parents[1] / "pyproject.toml").read_text(encoding="utf-8")
    assert __version__ == re.search(r'^version = "([^"]+)"', text, re.MULTILINE).group(1)
