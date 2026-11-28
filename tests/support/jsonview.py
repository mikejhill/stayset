"""Helpers for asserting on JSON-shaped payloads."""

from __future__ import annotations

import json
from typing import Any


class JsonView:
    """Helpers for asserting on JSON-shaped payloads."""

    @staticmethod
    def as_json(value: object) -> Any:  # noqa: ANN401 - JSON is untyped by nature
        """Round-trip through JSON, as an HTTP or file consumer would see it."""
        return json.loads(json.dumps(value))
