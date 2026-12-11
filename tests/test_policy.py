"""Policy tests name unsafe writes without depending on PDF extraction."""

from decimal import Decimal

import pytest


@pytest.mark.parametrize(
    ("requirement", "expected"),
    [
        ("Ø10.000 +0.010/-0.000", (Decimal("10.000"), Decimal("0.000"), Decimal("0.010"))),
        ("Ø5.000 ±0.010", (Decimal("5.000"), Decimal("-0.010"), Decimal("0.010"))),
    ],
)
def test_diameter_grammar_uses_complete_requirement(requirement, expected):
    from am_cmm.service import diameter_requirement

    assert diameter_requirement(requirement) == expected


@pytest.mark.parametrize("requirement", ["Ø10 MAX 12", "4X Ø10 ±0.1", "10.000 ±0.01 depth 2", "Ø10 ±0.1 IN", "Ø10 ±-0.1", "Ø10 +0.1/-0.1 text"])
def test_unsupported_or_partial_requirement_never_authorizes_write(requirement):
    from am_cmm.service import diameter_requirement

    assert diameter_requirement(requirement) is None
