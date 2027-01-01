"""#107: canary images carry provenance and an SBOM.

The canary job only runs on a push to main, so a pull request cannot build it.
This checks the workflow still asks for both attestations.
"""

import re
from pathlib import Path

import pytest

CI = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "ci.yml"
pytestmark = pytest.mark.unit


def test_canary_build_asks_for_provenance_and_sbom() -> None:
    job = CI.read_text().split("\n  docker-canary:\n", 1)[1]
    job = re.split(r"\n  [\w-]+:\n", job, maxsplit=1)[0]
    builds = [
        step
        for step in job.split("\n      - ")
        if "uses: docker/build-push-action@" in step
    ]
    assert len(builds) == 1
    assert re.search(r"^ +push: true$", builds[0], re.M)
    assert re.search(r"^ +provenance: mode=max$", builds[0], re.M)
    assert re.search(r"^ +sbom: true$", builds[0], re.M)
