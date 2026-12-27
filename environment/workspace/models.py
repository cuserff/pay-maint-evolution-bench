from datetime import date, datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, field_validator


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Merchant(Record):
    merchant: str = Field(min_length=1)
    zone: str = "UTC"
    cutoff: int = Field(default=0, strict=True, ge=0, lt=1440)

    @field_validator("zone")
    @classmethod
    def known_zone(cls, value):
        try:
            ZoneInfo(value)
        except ZoneInfoNotFoundError as exc:
            raise ValueError("unknown time zone") from exc
        return value


class Payment(Record):
    merchant: str
    ref: str = Field(min_length=1)
    amount: int = Field(strict=True, gt=0, le=10**17)
    channel: str = "bank"


class Entry(Payment):
    at: datetime

    @field_validator("at")
    @classmethod
    def aware(cls, value):
        if value.utcoffset() is None:
            raise ValueError("timestamp requires offset")
        return value


class Batch(Record):
    batch: str = Field(min_length=1)
    settled: date
    lines: tuple[Payment, ...]
