"""Minimal but faithful EPCIS 2.0 (JSON/JSON-LD) models.

The simulator emits these documents, the ingest endpoint validates them, and the
UI renders their raw payloads as evidence. Fields we do not need are tolerated
and preserved in ``raw`` rather than rejected, which mirrors how real EPCIS
capture handles partner-specific extensions.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

EventType = Literal["ObjectEvent", "AggregationEvent", "TransactionEvent", "TransformationEvent"]


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


class _Party(BaseModel):
    model_config = ConfigDict(extra="allow")
    id: str = Field(..., description="GS1 URI, typically an SGLN")


class BizTransaction(BaseModel):
    model_config = ConfigDict(extra="allow")
    type: str
    bizTransaction: str


class EPCISEvent(BaseModel):
    """One EPCIS 2.0 event. ``extra`` keeps partner extensions available as evidence."""

    model_config = ConfigDict(extra="allow")

    type: EventType
    eventTime: str
    recordTime: str | None = None
    eventTimeZoneOffset: str = "+00:00"
    action: Literal["ADD", "OBSERVE", "DELETE"] | None = None
    bizStep: str | None = None
    disposition: str | None = None
    readPoint: _Party | None = None
    bizLocation: _Party | None = None
    epcList: list[str] = Field(default_factory=list)
    parentID: str | None = None
    childEPCs: list[str] = Field(default_factory=list)
    childQuantityList: list[dict[str, Any]] = Field(default_factory=list)
    inputEPCList: list[str] = Field(default_factory=list)
    outputEPCList: list[str] = Field(default_factory=list)
    sourceList: list[_Party] = Field(default_factory=list)
    destinationList: list[_Party] = Field(default_factory=list)
    bizTransactionList: list[BizTransaction] = Field(default_factory=list)

    @field_validator("eventTime", "recordTime")
    @classmethod
    def _parseable(cls, value: str | None) -> str | None:
        if value is None:
            return value
        try:
            datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:  # pragma: no cover - defensive
            raise ValueError(f"unparseable timestamp {value!r}") from exc
        return value


class EPCISDocument(BaseModel):
    model_config = ConfigDict(extra="allow")
    type: Literal["EPCISDocument", "EventList"] = "EventList"
    schemaVersion: str = "2.0"
    creationDate: str | None = None
    epcisBody: dict[str, Any] | None = None
    eventList: list[EPCISEvent] = Field(default_factory=list)

    def events(self) -> list[EPCISEvent]:
        if self.eventList:
            return self.eventList
        body = self.epcisBody or {}
        return [EPCISEvent(**item) for item in body.get("eventList", [])]
