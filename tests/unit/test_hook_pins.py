"""#107: the mypy hook installs its own packages, so its pins can drift from the lock.

Every pin in the hook must equal the one in requirements.txt. Only stub packages
(types-*) that the runtime lock does not list are exempt.
"""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
PIN = re.compile(r"^([A-Za-z0-9._-]+)(?:\[[^\]]*\])?==([^\s;\\]+)")
pytestmark = pytest.mark.unit


def normalize(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def locked_pins(requirements: str) -> dict[str, str]:
    matches = (PIN.match(line) for line in requirements.splitlines())
    return {normalize(m[1]): m[2] for m in matches if m}


def mypy_hook_pins(config: str) -> dict[str, str]:
    hook = config.split("- id: mypy\n", 1)[1]
    listing = hook.split("additional_dependencies:\n", 1)[1]
    pins: dict[str, str] = {}
    for line in listing.splitlines():
        if not line.strip() or line.strip().startswith("#"):
            continue
        item = re.match(r"""\s+- ["']?([^"'#\s]+)["']?\s*(#.*)?$""", line)
        if not item or item[1].endswith(":"):  # the list is over
            break
        pin = PIN.match(item[1])
        assert pin, f"mypy hook dependency is not pinned with ==: {item[1]}"
        pins[normalize(pin[1])] = pin[2]
    assert pins, "found no mypy hook dependencies to check"
    return pins


def drift(config: str, requirements: str) -> list[str]:
    locked = locked_pins(requirements)
    return [
        f"{name}: hook {version}, requirements.txt {locked.get(name, 'not listed')}"
        for name, version in mypy_hook_pins(config).items()
        if locked.get(name) != version
        and not (name.startswith("types-") and name not in locked)
    ]


def test_mypy_hook_pins_match_requirements() -> None:
    found = drift(
        (ROOT / ".pre-commit-config.yaml").read_text(),
        (ROOT / "requirements.txt").read_text(),
    )
    assert not found, "mypy hook pins drift:\n" + "\n".join(found)


def test_drift_is_reported() -> None:
    config = """\
      - id: mypy
        additional_dependencies:
          - "sqlalchemy[mypy]==2.0.0"
          - "fastapi==1.0.0"
          - "types-PyYAML==6.0.0"
          - "left-pad==1.0.0"
  - repo: https://example.invalid/next
"""
    requirements = (
        "sqlalchemy[asyncio]==2.0.1 \\\n    --hash=sha256:0\nfastapi==1.0.0\n"
    )
    assert drift(config, requirements) == [
        "sqlalchemy: hook 2.0.0, requirements.txt 2.0.1",
        "left-pad: hook 1.0.0, requirements.txt not listed",
    ]
