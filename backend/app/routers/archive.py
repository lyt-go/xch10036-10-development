"""桥梁档案封存核对接口：封存待办报告、签认溯源、完工/撤销语义快捷动作。

档案员通过封存待办核对完工责任：
- 每个巡检任务/部位的签认是否已有效；
- 已受理的旧签名（签收人、部位、时间、交接凭据）仍可核对；
- 尚欠有效签字时当前负责接手的人；
- 仍欠有效签字时桥梁封存动作被领域服务拒绝。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query

from app.schemas import ActionPayload, ActionResult
from app.services import service_for
from app.services.handover_domain import (
    build_bridge_seal_report,
    evaluate_signoff,
    find_task_signoffs,
    parse_dt,
)
from app.store import store

router = APIRouter(prefix="/api", tags=["封存核对与代班交接"])


def _report_for_bridge(
    bridge_name: str | None,
    bridge_id: int | None,
    at: str | None,
) -> dict[str, Any]:
    moment = parse_dt(at) if at else None
    if bridge_id is not None:
        bridge = store.find("bridge_register", bridge_id)
        if bridge is None:
            raise HTTPException(status_code=404, detail=f"桥梁档案 {bridge_id} 不存在")
        return build_bridge_seal_report(str(bridge.get("桥梁名称", "")), now=moment, bridge=bridge)
    if not bridge_name:
        raise HTTPException(status_code=400, detail="需要提供桥梁名称（bridge/bridge_name）或桥梁 id（bridge_id）")
    report = build_bridge_seal_report(bridge_name, now=moment)
    if report.get("bridge") is None:
        raise HTTPException(status_code=404, detail=f"桥梁 '{bridge_name}' 不存在")
    return report


@router.get("/seal-todos")
def list_seal_todos(
    bridge: str | None = Query(default=None),
    bridge_name: str | None = Query(default=None),
    task_no: str | None = Query(default=None),
) -> dict[str, Any]:
    """封存待办台账清单（完工结果落入待办后的原始记录）。"""
    name = bridge or bridge_name
    rows = store.rows("seal_todo")
    if name:
        rows = [r for r in rows if str(r.get("对应桥梁", "")) == name]
    if task_no:
        rows = [r for r in rows if str(r.get("任务编号", "")) == task_no]
    return {"items": rows, "total": len(rows)}


@router.get("/seal-todo")
@router.get("/bridge_register/seal-todo")
def seal_todo_by_query(
    bridge: str | None = Query(default=None),
    bridge_name: str | None = Query(default=None),
    bridge_id: int | None = Query(default=None),
    at: str | None = Query(default=None, description="核对时点（可选，用于确定性核验）"),
) -> dict[str, Any]:
    """封存待办核对报告的查询参数入口（兼容 /api/seal-todo?bridge=...）。"""
    return _report_for_bridge(bridge or bridge_name, bridge_id, at)


@router.get("/seal-todo/bridge/{bridge_name}", operation_id="seal_todo_bridge_by_name")
@router.get("/seal_todo/bridge/{bridge_name}", operation_id="seal_todo_underscore_bridge_by_name")
@router.get("/bridge/{bridge_name}/seal-todo", operation_id="seal_todo_bridge_path")
@router.get("/cross/bridge/{bridge_name}/seal-todo", operation_id="seal_todo_cross_bridge")
@router.get("/archive/seal-todo/{bridge_name}", operation_id="seal_todo_archive_path")
def seal_todo_by_bridge_name(
    bridge_name: str,
    at: str | None = Query(default=None, description="核对时点（可选，用于确定性核验）"),
) -> dict[str, Any]:
    """按桥梁名称返回封存待办核对报告（多个等价路径便于档案员/测试接入）。"""
    return _report_for_bridge(bridge_name, None, at)


@router.get("/bridge_register/{bridge_id:int}/seal-todo")
def seal_todo_by_bridge_id(
    bridge_id: int,
    at: str | None = Query(default=None),
) -> dict[str, Any]:
    """按桥梁档案 id 返回封存待办核对报告。"""
    return _report_for_bridge(None, bridge_id, at)


@router.get("/inspection_task/{entry_id:int}/signoffs")
def task_signoffs(entry_id: int) -> dict[str, Any]:
    """查询某次巡检任务的全部完工签认（含幂等重试对应的同一次采信）。"""
    task = store.find("inspection_task", entry_id)
    if task is None:
        raise HTTPException(status_code=404, detail=f"巡检任务 {entry_id} 不存在")
    signoffs = find_task_signoffs(entry_id)
    items = []
    for signoff in sorted(signoffs, key=lambda s: int(s.get("id", 0))):
        valid, reason, basis = evaluate_signoff(signoff, task=task)
        items.append({
            **signoff,
            "签认有效": valid,
            "valid": valid,
            "有效性说明": reason,
            "核验依据": basis,
        })
    return {
        "task": {
            "id": task.get("id"),
            "任务编号": task.get("任务编号"),
            "对应桥梁": task.get("对应桥梁"),
            "检查部位": task.get("检查部位"),
            "指派技师": task.get("指派技师"),
            "status": task.get("status"),
        },
        "items": items,
        "total": len(items),
    }


@router.post("/inspection_task/{entry_id:int}/complete", response_model=ActionResult,
             operation_id="inspection_complete_shortcut")
@router.post("/inspection_task/{entry_id:int}/sign", response_model=ActionResult,
             operation_id="inspection_sign_shortcut")
def complete_task_shortcut(entry_id: int, payload: ActionPayload) -> ActionResult:
    """完工提交语义快捷入口：与通用动作接口 action=完成任务 完全一致。"""
    service = service_for("inspection_task")
    entry, message = service.run_action(entry_id, "完成任务", payload.action_context())
    return ActionResult(ok=entry is not None, message=message, entry=entry)


@router.post("/delegation_handover/{entry_id:int}/revoke", response_model=ActionResult)
def revoke_handover_shortcut(entry_id: int, payload: ActionPayload) -> ActionResult:
    """撤销代班交接凭据语义快捷入口。"""
    service = service_for("delegation_handover")
    action = payload.action.strip() or "撤销代班"
    if action not in service.ACTION_RULES or service.ACTION_RULES[action] != "已撤销":
        action = "撤销代班"
    entry, message = service.run_action(entry_id, action, payload.action_context())
    return ActionResult(ok=entry is not None, message=message, entry=entry)
