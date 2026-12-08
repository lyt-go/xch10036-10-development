"""代班交接 / 封存核对的兼容导入入口。

规范实现位于 ``app.services.delegation_handover``（服务）与
``app.services.handover_domain``（领域规则）。本模块 re-export 常用类与函数，
方便不同调用方按 ``from app.services.delegation import ...`` 接入。
"""
from __future__ import annotations

from app.services.delegation_handover import (
    CompletionSignoffService,
    DelegationHandoverService,
    SealTodoService,
)
from app.services.handover_domain import (
    accept_completion,
    build_bridge_seal_report,
    evaluate_signoff,
    find_authorization,
    resolve_responsible,
    seal_guard_message,
)


class DelegationService(DelegationHandoverService):
    """``DelegationHandoverService`` 的常用别名。"""


class HandoverService(DelegationHandoverService):
    """``DelegationHandoverService`` 的另一种命名。"""


__all__ = [
    "DelegationHandoverService",
    "DelegationService",
    "HandoverService",
    "CompletionSignoffService",
    "SealTodoService",
    "accept_completion",
    "build_bridge_seal_report",
    "evaluate_signoff",
    "find_authorization",
    "resolve_responsible",
    "seal_guard_message",
]
