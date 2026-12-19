"""Offline, deterministic reconciliation. No external dependencies."""

from .core import Input, compare
from .rules import Rules, SheetError

__version__ = "1.0.0"
__all__ = ["Input", "Rules", "SheetError", "compare"]
