"""Request and response shapes. JSON uses camelCase; Python uses snake_case."""

from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PlainSerializer,
    PlainValidator,
    StrictInt,
    WithJsonSchema,
)
from pydantic.alias_generators import to_camel

from app.fees import parse_amount

BIGINT_MAX = 2**63 - 1  # largest value PostgreSQL BIGINT can hold

# Strict: true, 1.5 and "7" are rejected instead of silently coerced to an id.
# The upper bound turns an out-of-range id into a 400, not a database error.
EntityId = Annotated[StrictInt, Field(gt=0, le=BIGINT_MAX)]

# Money goes out as a string ("103.00") so no client parses it into a float.
Money = Annotated[Decimal, PlainSerializer(lambda d: f"{d:.2f}", return_type=str)]

# Money comes in as a JSON number or string and is validated by app.fees.
AmountInput = Annotated[
    Decimal,
    PlainValidator(parse_amount),
    WithJsonSchema(
        {
            "anyOf": [{"type": "string"}, {"type": "number"}],
            "description": "USD, 10.00 to 1000.00, at most 2 decimal places",
            "examples": ["100.00"],
        }
    ),
]


class TransferStatus(StrEnum):
    PENDING = "PENDING"
    PAID = "PAID"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class CreateTransferRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")  # a typo like "ammount" is an error, not ignored

    customer_id: EntityId = Field(alias="customerId")
    recipient_id: EntityId = Field(alias="recipientId")
    amount: AmountInput


class Transfer(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel, validate_by_name=True, serialize_by_alias=True
    )

    id: int
    customer_id: int
    recipient_id: int
    amount: Money
    fee: Money
    total: Money
    currency: Literal["USD"] = "USD"
    status: TransferStatus
    created_at: datetime
    updated_at: datetime


class TransferList(BaseModel):
    """Wrapped in an object so pagination fields can be added later without breaking clients."""

    model_config = ConfigDict(
        alias_generator=to_camel, validate_by_name=True, serialize_by_alias=True
    )

    customer_id: int
    count: int
    transfers: list[Transfer]
