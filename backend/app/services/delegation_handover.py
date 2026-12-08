"""代班交接凭据领域服务，以及完工签认 / 封存待办台账的只读服务骨架。

代班交接凭据是桥梁档案封存核对完工责任的依据：每条凭据带明确日期窗口与
检查部位，关联具体巡检任务与桥梁；支持登记与撤销。完工授权与封存核对的
领域规则集中在 app.services.handover_domain。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from app.services.base import BaseModuleService
from app.services.handover_domain import (
    DELEGATION_MODULE,
    SIGNOFF_MODULE,
    SEAL_TODO_MODULE,
    fmt_dt,
    normalize_delegation_values,
    window_bound,
)
from app.store import store


REVOKE_ACTIONS = {"撤销代班", "撤销", "撤销交接", "撤销交接凭据"}
RESTORE_ACTIONS = {"恢复代班", "恢复凭据", "重新生效"}
VALID_STATUSES = {"待生效", "有效", "已撤销", "已到期"}


class DelegationHandoverService(BaseModuleService):
    MODULE = DELEGATION_MODULE
    ENTITY = "代班交接凭据"
    OPERATION_TERM = "登记交接凭据"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "交接编号", "对应桥梁", "任务编号", "检查部位",
        "原指派技师", "代班技师", "接班开始时间", "接班结束时间",
        "交接日期", "交接状态", "撤销时间", "撤销原因", "凭据备注",
    ]
    REQUIRED_FIELDS = [
        "交接编号", "对应桥梁", "任务编号", "检查部位",
        "原指派技师", "代班技师", "接班开始时间", "接班结束时间",
    ]
    STATUS_ORDER = ["待生效", "有效", "已撤销", "已到期"]
    ACTION_RULES = {
        "撤销代班": "已撤销",
        "撤销": "已撤销",
        "撤销交接": "已撤销",
        "撤销交接凭据": "已撤销",
        "恢复代班": "有效",
        "恢复凭据": "有效",
        "重新生效": "有效",
    }
    NEGATIVE_ACTIONS = ["撤销代班", "撤销", "撤销交接", "撤销交接凭据"]

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        values = normalize_delegation_values(values)
        missing = [
            field for field in self.REQUIRED_FIELDS
            if not str(values.get(field) or "").strip()
        ]
        if missing:
            return None, missing

        start = window_bound(values.get("接班开始时间"), is_end=False)
        end = window_bound(values.get("接班结束时间"), is_end=True)
        if start is None or end is None:
            return None, ["接班开始时间、接班结束时间需为明确日期（YYYY-MM-DD 或 YYYY-MM-DD HH:MM）"]
        if end < start:
            return None, ["接班结束时间早于接班开始时间，代班交接窗口无效"]

        bridge_name = str(values.get("对应桥梁") or "").strip()
        task_no = str(values.get("任务编号") or "").strip()
        task = store.find_by_field("inspection_task", "任务编号", task_no)
        if task is not None and str(task.get("对应桥梁", "")).strip() != bridge_name:
            return None, [
                f"代班凭据对应桥梁「{bridge_name}」与任务 {task_no} 所属桥梁"
                f"「{task.get('对应桥梁')}」不一致，不能跨桥交接"
            ]

        explicit_status = str(values.get("交接状态") or "").strip()
        if explicit_status in VALID_STATUSES:
            initial_status = explicit_status
        else:
            moment = datetime.now()
            if moment < start:
                initial_status = "待生效"
            elif moment > end:
                initial_status = "已到期"
            else:
                initial_status = "有效"

        rows = store.rows(self.MODULE)
        entry: dict[str, Any] = {"id": max((int(r.get("id", 0)) for r in rows), default=0) + 1}
        entry.update({field: values.get(field) for field in self.LIST_FIELDS})
        entry["status"] = initial_status
        entry["交接状态"] = initial_status
        entry["pending"] = initial_status not in ("有效", "已撤销")
        entry["abnormal"] = initial_status == "已撤销"
        rows.append(entry)
        return entry, []

    def _run_action(
        self,
        entry_id: int,
        action: str,
        context: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        entry, message = super()._run_action(entry_id, action, context)
        if entry is None:
            return entry, message
        ctx = context or {}
        if action in REVOKE_ACTIONS:
            entry["交接状态"] = "已撤销"
            revoked_at = (
                ctx.get("撤销时间") or ctx.get("signed_at")
                or ctx.get("acted_at") or fmt_dt(datetime.now())
            )
            entry["撤销时间"] = str(revoked_at)
            reason = ctx.get("撤销原因") or ctx.get("reason") or ctx.get("remark") or "代班撤销"
            entry["撤销原因"] = str(reason)
            entry["abnormal"] = True
            message = (
                f"代班交接凭据 {entry.get('交接编号')} 已撤销；"
                f"撤销后代班技师「{entry.get('代班技师')}」不得再办理任务 "
                f"{entry.get('任务编号')} 的完工签认，已受理的历史签名保留可核对"
            )
        elif action in RESTORE_ACTIONS:
            entry["交接状态"] = "有效"
            entry["撤销时间"] = ""
            entry["撤销原因"] = ""
            entry["abnormal"] = False
            message = f"代班交接凭据 {entry.get('交接编号')} 已恢复有效"
        return entry, message


class CompletionSignoffService(BaseModuleService):
    """完工签认台账（由巡检完工动作写入，通常通过专用核对接口读取）。"""

    MODULE = SIGNOFF_MODULE
    ENTITY = "完工签认"
    LIST_FIELDS = [
        "签认编号", "任务编号", "对应桥梁", "检查部位", "签收人", "签收身份",
        "签认时间", "交接编号", "受理状态",
    ]
    REQUIRED_FIELDS = ["签认编号", "任务编号", "签收人"]
    STATUS_ORDER = ["已受理", "有效", "失效"]
    ACTION_RULES = {}
    NEGATIVE_ACTIONS = []


class SealTodoService(BaseModuleService):
    """桥梁档案封存待办台账：完工结果落入待办后的档案核对清单。"""

    MODULE = SEAL_TODO_MODULE
    ENTITY = "封存待办"
    LIST_FIELDS = [
        "待办编号", "对应桥梁", "桥梁编号", "任务编号", "检查部位",
        "签收人", "签收身份", "签认编号", "签认时间", "交接编号",
        "处理状态", "责任接手人", "备注",
    ]
    REQUIRED_FIELDS = ["待办编号", "对应桥梁", "任务编号"]
    STATUS_ORDER = ["待档案封存核对", "核对通过", "已封存归档"]
    ACTION_RULES = {
        "核对通过": "核对通过",
        "标记已归档": "已封存归档",
    }
    NEGATIVE_ACTIONS = []
