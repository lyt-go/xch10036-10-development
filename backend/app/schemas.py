"""通用接口契约；模块字段由领域服务持有，不再为每个模块复制一份模型类。"""
from __future__ import annotations

from typing import Any, Generic, TypeVar

from pydantic import BaseModel, ConfigDict, Field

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
    # 允许调用方把签收人、签认时间、幂等键等上下文放在扁平字段中，
    # 由领域服务按别名归一化；也兼容显式 context 对象。
    model_config = ConfigDict(extra="allow")

    action: str
    remark: str | None = None
    context: dict[str, Any] = Field(default_factory=dict)

    def action_context(self) -> dict[str, Any]:
        """合并显式 context 与扁平扩展字段，交给领域服务做别名归一。"""
        merged: dict[str, Any] = {}
        if self.context:
            merged.update(self.context)
        for key, value in (self.model_extra or {}).items():
            if key in {"action", "remark"} or value is None:
                continue
            merged.setdefault(key, value)
        if self.remark and not merged.get("remark"):
            merged["remark"] = self.remark
        return merged
