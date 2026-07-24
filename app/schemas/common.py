from datetime import date, datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, field_validator


class StrictDecimal(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)

    @field_validator("*", check_fields=False)
    @classmethod
    def no_floats(cls, v: Any) -> Any:
        if isinstance(v, float):
            raise ValueError("Float values are not allowed. Use string or integer.")
        return v


class DecimalSchema(BaseModel):
    model_config = ConfigDict(json_encoders={Decimal: str})

    def model_dump(self, **kwargs):
        d = super().model_dump(**kwargs)
        for k, v in d.items():
            if isinstance(v, Decimal):
                d[k] = str(v)
        return d
