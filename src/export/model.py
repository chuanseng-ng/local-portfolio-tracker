"""What is exported, before it is written in either format."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

Kind = Literal["text", "amount", "date", "whole"]
Value = str | int | None  # as stored


@dataclass(frozen=True)
class Sheet:
    name: str
    file_name: str  # of its CSV file
    headings: Sequence[str]
    kinds: Sequence[Kind]  # of each column
    rows: Sequence[Sequence[Value]]
