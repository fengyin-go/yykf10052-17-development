"""通用接口契约；模块字段由领域服务持有，不再为每个模块复制一份模型类。"""
from __future__ import annotations

from typing import Any, Generic, TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T")


class PageResult(BaseModel, Generic[T]):
    items: list[T]
    total: int
    page: int = 1
    size: int = 20


class ActionResult(BaseModel):
    ok: bool
    message: str
    entry: dict[str, Any] | None = None


class EntryPayload(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict)
    remark: str | None = None


class ActionPayload(BaseModel):
    action: str
    remark: str | None = None


class EvidenceExportPayload(BaseModel):
    result_ids: list[int] = Field(default_factory=list)
    audit_no: str | None = None
    interrupt_after: int | None = Field(default=None, description="模拟导出中断：只写入前 N 条")
    seal: bool = True


class EvidenceCorrectionPayload(BaseModel):
    result_ids: list[int] | None = None
    result_id: int | None = None
    field: str | None = None
    new_value: str | None = None
    disposition: str = "本轮"
    confirmed: bool = True


class EvidenceSignPayload(BaseModel):
    audit_no: str
