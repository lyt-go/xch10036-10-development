"""桥梁档案领域服务：字段、状态和动作来自业务配置，数据处理骨架由基类复用。

「封存档案」动作在状态流转前核对该桥关联的封存待办：巡检完工签认必须
全部有效（含代班凭据授权核验）；仍欠有效签字时拒绝封存，并在原因中给出
已受理旧签名与尚欠部位的负责接手人。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from app.services.base import BaseModuleService
from app.services.handover_domain import fmt_dt, parse_dt, seal_guard_message


class BridgeRegisterService(BaseModuleService):
    MODULE = "bridge_register"
    ENTITY = "桥梁档案"
    OPERATION_TERM = "确认建档"
    ACTION_HOLD = None
    LIST_FIELDS = ["桥梁编号", "桥梁名称", "结构类型", "跨度等级", "建成年代", "管养单位", "登记人", "备注说明"]
    REQUIRED_FIELDS = ["桥梁编号", "桥梁名称", "结构类型"]
    STATUS_ORDER = ["待登记", "已建档", "维修中", "已封存"]
    ACTION_RULES = {"确认建档": "已建档", "标记维修": "维修中", "封存档案": "已封存"}
    NEGATIVE_ACTIONS = []

    def _run_action(
        self,
        entry_id: int,
        action: str,
        context: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        entry = self.get_entry(entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"

        if action == "封存档案":
            check_at = parse_dt((context or {}).get("at") or (context or {}).get("now")
                                or (context or {}).get("signed_at"))
            reason = seal_guard_message(entry, now=check_at)
            if reason:
                # 业务拒绝：不改变档案状态，路由层按 ok=False 返回
                return None, reason

        result, message = super()._run_action(entry_id, action, context)
        if result is not None and action == "封存档案":
            result["封存签认核对"] = {
                "核对结论": "该桥全部巡检部位均有有效完工签认",
                "核对时间": fmt_dt(datetime.now()),
            }
        return result, message
