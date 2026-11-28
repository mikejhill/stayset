"""The app's packaged icons match the brand masters."""

from __future__ import annotations

from pathlib import Path
from typing import Final

import pytest

pytestmark = pytest.mark.unit

ROOT: Final = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("name", ["icon.svg", "stayset.ico"])
def test_packaged_copy_matches_the_brand_folder(name: str) -> None:
    """Run `poe brand` after editing docs/brand/icon.svg."""
    brand = (ROOT / "docs" / "brand" / name).read_bytes()
    packaged = (ROOT / "src" / "stayset" / "gui" / "assets" / name).read_bytes()
    assert packaged == brand
