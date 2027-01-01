"""#103: ui.css takes every colour from the DESIGN.md tokens."""

import re
from pathlib import Path

import pytest

pytestmark = [pytest.mark.unit]
ROOT = Path(__file__).parents[2]


def test_ui_css_colours_are_the_design_md_tokens():
    front_matter = (ROOT / "DESIGN.md").read_text().split("---")[1]
    tokens = dict(re.findall(r'^  ([\w-]+): "(#[0-9A-F]{6})"$', front_matter, re.M))
    css = (ROOT / "app/ui/static/ui.css").read_text()
    root, rules = css.split(":root {", 1)[1].split("}", 1)

    assert dict(re.findall(r"--([\w-]+): (#[0-9A-F]{6});", root)) == tokens
    assert re.findall(r"#[0-9A-Fa-f]{3,8}\b", rules) == []
