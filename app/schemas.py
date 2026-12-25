# -*- coding: utf-8 -*-
"""API 请求/响应模型。"""
from __future__ import annotations

from typing import Literal
from pydantic import BaseModel, Field

MarkType = Literal["fraud", "sales", "one_ring", "other"]


class TokenRegisterItem(BaseModel):
    token_digest: str = Field(min_length=64, max_length=64, pattern=r"^[0-9a-fA-F]{64}$")
    issued_at: int | None = None


class TokenRegisterRequest(BaseModel):
    session_id: str = Field(min_length=8, max_length=80)
    tokens: list[TokenRegisterItem] = Field(min_length=1, max_length=20)


class ReportRequest(BaseModel):
    number: str = Field(min_length=3, max_length=32)
    mark_type: MarkType
    time_window: str = Field(min_length=1, max_length=40)
    token_digest: str = Field(min_length=64, max_length=64, pattern=r"^[0-9a-fA-F]{64}$")
    origin_region: str = Field(min_length=1, max_length=40)
    origin_carrier: str = Field(min_length=1, max_length=40)


class AppealRequest(BaseModel):
    number: str = Field(min_length=3, max_length=32)
    reason: str = Field(default="模拟申诉成立", max_length=200)


class CallRequest(BaseModel):
    caller: str = Field(min_length=3, max_length=32)
    callee: str = Field(default="1000", min_length=3, max_length=32)


class NodeInvalidateRequest(BaseModel):
    number: str = Field(min_length=3, max_length=32)
    version: int = Field(ge=1)


class SettingRequest(BaseModel):
    global_mode: Literal["block_confirmed", "block_all_suspect"] = "block_confirmed"
    whitelist: list[str] = Field(default_factory=list)
    segment_allow: list[str] = Field(default_factory=list)


class LoginRequest(BaseModel):
    username: str = Field(min_length=2, max_length=40)
    password: str = Field(min_length=4, max_length=80)


class ComplaintCreate(BaseModel):
    number: str = Field(min_length=3, max_length=32)
    category: Literal["fraud", "sales", "one_ring", "harassment", "other"]
    description: str = Field(min_length=5, max_length=1000)
    evidence_text: str = Field(default="", max_length=2000)
    contact: str = Field(default="", max_length=80)
    consent: bool = False


class AppealCreate(BaseModel):
    number: str = Field(min_length=3, max_length=32)
    reason: str = Field(min_length=5, max_length=500)
    evidence_text: str = Field(default="", max_length=2000)
    contact: str = Field(default="", max_length=80)
    consent: bool = False


class TicketUpdateRequest(BaseModel):
    status: Literal["OPEN", "TRIAGED", "INVESTIGATING", "RESOLVED", "REJECTED", "CLOSED"] | None = None
    assignee_user_id: int | None = Field(default=None, ge=1)
    resolution: str | None = Field(default=None, max_length=40)
    resolution_note: str | None = Field(default=None, max_length=500)
    note: str | None = Field(default=None, max_length=500)


class TicketResolveRequest(BaseModel):
    decision: Literal["maintain", "reject", "investigate", "close", "rollback"]
    note: str = Field(default="", max_length=500)
    expected_version: int | None = Field(default=None, ge=1)


class AppealDecisionRequest(BaseModel):
    note: str = Field(default="", max_length=500)
    expected_version: int | None = Field(default=None, ge=1)


class ProductSettingRequest(BaseModel):
    global_mode: Literal["block_confirmed", "block_all_suspect"] = "block_confirmed"
    whitelist: list[str] = Field(default_factory=list, max_length=50)
    segment_allow: list[str] = Field(default_factory=list, max_length=50)
    sla_minutes: int = Field(default=1440, ge=30, le=10080)
    complaint_rate_limit: int = Field(default=5, ge=1, le=50)
    auto_assign: bool = True
    evidence_required: bool = False
    retention_days: int = Field(default=180, ge=30, le=3650)


class OpenTicketUpdateRequest(BaseModel):
    status: Literal["TRIAGED", "INVESTIGATING", "RESOLVED", "REJECTED", "CLOSED"] | None = None
    assignee_id: int | None = Field(default=None, ge=1)
    note: str = Field(default="", max_length=500)


class OpenTicketResolveRequest(BaseModel):
    decision: Literal["maintain", "reject", "investigate", "close", "rollback"]
    note: str = Field(default="", max_length=500)
    expected_version: int | None = Field(default=None, ge=1)


class OpenRollbackRequest(BaseModel):
    number: str = Field(min_length=3, max_length=32)
    expected_version: int = Field(ge=1)
    reason: str = Field(min_length=5, max_length=500)
    operator_id: str = Field(min_length=2, max_length=40)
    appeal_id: int | None = Field(default=None, ge=1)


class WebhookCreateRequest(BaseModel):
    label: str = Field(min_length=2, max_length=60)
    url: str = Field(min_length=8, max_length=500)
    events: list[str] = Field(default_factory=list, max_length=20)
    secret: str = Field(default="", max_length=128)
    active: bool = True


class BillingPlanRequest(BaseModel):
    name: str = Field(default="基础版", min_length=2, max_length=60)
    monthly_fee: float = Field(default=0, ge=0, le=100000)
    included_units: int = Field(default=1000, ge=0, le=1000000)
    overage_price: float = Field(default=0.02, ge=0, le=100)


class QAReviewRequest(BaseModel):
    note: str = Field(default="", max_length=500)
