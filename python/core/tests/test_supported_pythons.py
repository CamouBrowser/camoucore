"""The package installs only on the Pythons it names.

requires-python was open-ended (<4.0) and the classifiers named 3.15, on which
every generated launch failed: fpgen 1.3.0 decodes its one-character value
indexes with base64.b85decode, which 3.15 refuses as an incomplete group
(daijro/camoufox#1105). A Python is admitted when it is named, and named when
the suites have run on it.
"""

import re
import tomllib
from pathlib import Path

PROJECT = tomllib.loads((Path(__file__).resolve().parents[2] / "pyproject.toml").read_text())["project"]


def test_requires_python_admits_exactly_the_named_minors():
    bounds = re.fullmatch(r">=3\.(\d+),<3\.(\d+)", PROJECT["requires-python"])
    assert bounds, f'requires-python is not a closed range of 3.x minors: {PROJECT["requires-python"]}'
    lowest, ceiling = bounds.groups()
    named = [
        int(minor)
        for classifier in PROJECT["classifiers"]
        if (minor := classifier.removeprefix("Programming Language :: Python :: 3.")) != classifier
    ]
    assert named == list(range(int(lowest), int(ceiling)))
