"""巡检任务领域服务：字段、状态和动作来自业务配置，完工签认接入代班交接核验。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.domain import on_inspection_done
from app.services.handover_domain import accept_completion


# 完工类动作别名：统一走「签收人授权核验 + 幂等采信 + 封存待办」流程
COMPLETION_ACTIONS = {"完成任务", "完工提交", "提交完工", "完工签认", "提交完工签认"}


class InspectionTaskService(BaseModuleService):
    MODULE = "inspection_task"
    ENTITY = "巡检任务"
    OPERATION_TERM = "派发任务"
    ACTION_HOLD = None
    LIST_FIELDS = ["任务编号", "对应桥梁", "巡检类型", "计划日期", "检查部位", "指派技师", "任务状态", "备注说明"]
    REQUIRED_FIELDS = ["任务编号", "对应桥梁", "巡检类型"]
    STATUS_ORDER = ["待派发", "已派发", "执行中", "已完成"]
    ACTION_RULES = {
        "派发任务": "已派发",
        "开始执行": "执行中",
        "完成任务": "已完成",
        "完工提交": "已完成",
        "提交完工": "已完成",
        "完工签认": "已完成",
        "提交完工签认": "已完成",
    }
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

        if action in COMPLETION_ACTIONS:
            # accept_completion 内部完成授权核验、幂等去重、签认/待办落账，
            # 并在同一事务内回写 entry；权限拒绝时返回 None 且不改动状态。
            task, _signoff, message, _replay = accept_completion(entry, context or {})
            if task is None:
                return None, message
            # 链路 #7：巡检完成 → 桥梁档案跨模块引用（INSERT OR IGNORE，重试安全）
            on_inspection_done(task)
            return task, message

        result, message = super()._run_action(entry_id, action, context)
        if result is not None and "任务状态" in result:
            # 种子数据中「任务状态」是冗余展示字段，状态机流转后保持同步
            result["任务状态"] = result.get("status")
        return result, message

    def _post_action(self, entry: dict[str, Any], action: str, context: dict[str, Any] | None = None):
        if action == "完成任务":
            on_inspection_done(entry)
