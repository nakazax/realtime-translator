"""requirements.txt is what Databricks Apps installs; keep it deployable.

Apps applies Databricks-managed constraints (minimum versions) at install time.
An exact pin below such a minimum fails every deploy, so requirements.txt must
stay a list of lower bounds that mirrors pyproject.toml.
"""

import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _requirements() -> list[str]:
    lines = (ROOT / "requirements.txt").read_text().splitlines()
    return [line.strip() for line in lines if line.strip() and not line.lstrip().startswith("#")]


def test_requirements_match_pyproject():
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text())
    assert _requirements() == pyproject["project"]["dependencies"]


def test_requirements_have_no_exact_or_upper_pins():
    for requirement in _requirements():
        assert not re.search(r"==|<|~=|!=", requirement), (
            f"{requirement}: use a lower bound (>=) only, so pip can follow the "
            "Databricks-managed constraints"
        )
