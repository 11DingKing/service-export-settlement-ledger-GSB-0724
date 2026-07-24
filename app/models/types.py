"""Precise decimal column types.

PostgreSQL's ``NUMERIC`` stores decimals exactly, but SQLite (used by the test
suite) stores ``NUMERIC`` as a float and silently loses precision. Since money
must never round-trip through a float, these ``TypeDecorator``s persist values as
text on non-Postgres backends and always hand back a :class:`~decimal.Decimal`.
"""
from __future__ import annotations

from decimal import Decimal

from sqlalchemy import Numeric, String
from sqlalchemy.types import TypeDecorator


class _PreciseDecimal(TypeDecorator):
    cache_ok = True
    impl = Numeric

    def __init__(self, precision: int, scale: int) -> None:
        self._precision = precision
        self._scale = scale
        super().__init__(precision=precision, scale=scale, asdecimal=True)

    def load_dialect_impl(self, dialect):
        if dialect.name == "postgresql":
            return dialect.type_descriptor(Numeric(self._precision, self._scale, asdecimal=True))
        # Store as text elsewhere to preserve exact decimal digits.
        return dialect.type_descriptor(String(64))

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        value = value if isinstance(value, Decimal) else Decimal(str(value))
        if dialect.name == "postgresql":
            return value
        return format(value, "f")

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        return value if isinstance(value, Decimal) else Decimal(value)


def MoneyType() -> _PreciseDecimal:
    return _PreciseDecimal(30, 10)


def RateType() -> _PreciseDecimal:
    return _PreciseDecimal(24, 8)
