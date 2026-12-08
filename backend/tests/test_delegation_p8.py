"""代班交接凭据 + 完工签认 + 桥梁封存核对（P-8 场景）测试。

覆盖需求中的全部关键不变量：
- 代班凭据带明确日期窗口与部位，关联任务/桥梁；
- 代班技师在接班窗口内、对交接给自己的部位才能完工，越权/跨桥/撤销/超窗/越部位一律拒绝；
- 完工按幂等键采信，断线重试返回同一次结果，不产生第二份签认/关闭权限；
- 完工结果落入封存待办，档案员可查当时签收人与部位、核对旧签名、定位负责接手人；
- 代班撤销与完工冲突后旧签名保留可核对但签认失效，仍欠有效签字时禁止封存；
- 西部位的固定指派技师签认资格不因代班调整改变。

运行：cd backend && .venv/bin/pytest tests/test_delegation_p8.py -q
"""

from __future__ import annotations

import os
import sys
import tempfile
import uuid

# 独立临时库（单独运行本文件时生效；与其它测试同进程运行时复用会话库，
# 因此所有夹具均使用唯一编号，避免相互干扰）。
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
_tmpdir = tempfile.mkdtemp(prefix="test_p8_db_")
os.environ.setdefault("WORKBENCH_DB", os.path.join(_tmpdir, "workbench.sqlite3"))

import pytest

from app.store import store
from app.services.bridge_register import BridgeRegisterService
from app.services.delegation_handover import DelegationHandoverService
from app.services.handover_domain import build_bridge_seal_report, parse_dt
from app.services.inspection_task import InspectionTaskService


def uniq(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10]}"


def make_bridge(name: str | None = None) -> tuple[int, str]:
    name = name or f"P8测试桥-{uuid.uuid4().hex[:8]}"
    service = BridgeRegisterService()
    entry, missing = service.create_entry({
        "桥梁编号": uniq("BRID-P8"),
        "桥梁名称": name,
        "结构类型": "连续梁桥",
        "跨度等级": "大型",
        "建成年代": "2020年",
        "管养单位": "测试管养局",
        "登记人": "档案员-周",
    })
    assert entry is not None, missing
    entry, msg = service.run_action(entry["id"], "确认建档")
    assert entry is not None, msg
    return entry["id"], name


def make_task(bridge_name: str, *, task_no: str | None = None, parts: str = "西部位",
              assignee: str = "刘技师", status_flow: bool = True) -> tuple[int, str]:
    task_no = task_no or uniq("P8-TASK")
    service = InspectionTaskService()
    entry, missing = service.create_entry({
        "任务编号": task_no,
        "对应桥梁": bridge_name,
        "巡检类型": "专项检查",
        "计划日期": "2026-12-08",
        "检查部位": parts,
        "指派技师": assignee,
        "备注说明": "P-8 代班完工责任核对场景",
    })
    assert entry is not None, missing
    task_id = entry["id"]
    if status_flow:
        e, m = service.run_action(task_id, "派发任务")
        assert e is not None, m
        e, m = service.run_action(task_id, "开始执行")
        assert e is not None, m
    return task_id, task_no


def make_handover(bridge_name: str, task_no: str, *, dh_no: str | None = None,
                   assignee: str = "刘技师", substitute: str = "王代班",
                   parts: str = "西部位",
                   start: str = "2026-12-08",
                   end: str = "2026-12-08",
                   ) -> tuple[int, str]:
    dh_no = dh_no or uniq("DH-P8")
    service = DelegationHandoverService()
    entry, errors = service.create_entry({
        "交接编号": dh_no,
        "对应桥梁": bridge_name,
        "任务编号": task_no,
        "检查部位": parts,
        "原指派技师": assignee,
        "代班技师": substitute,
        "接班开始时间": start,
        "接班结束时间": end,
        "交接日期": "2026-12-08",
        "凭据备注": "带明确日期与部位的代班交接凭据",
    })
    assert entry is not None, errors
    return entry["id"], dh_no


def complete(task_id: int, **context):
    return InspectionTaskService().run_action(task_id, "完成任务", context)


def signoffs_for(task_id: int):
    return [s for s in store.rows("completion_signoff") if int(s.get("任务id", -1)) == task_id]


class TestDelegationCredential:
    def test_credential_requires_dates_parts_and_matching_bridge(self):
        bridge_id, bridge_name = make_bridge()
        task_id, task_no = make_task(bridge_name)
        svc = DelegationHandoverService()

        # 缺少明确日期/部位/人员 → 登记被拒
        entry, missing = svc.create_entry({
            "交接编号": uniq("DH-BAD"), "对应桥梁": bridge_name, "任务编号": task_no,
        })
        assert entry is None
        assert "检查部位" in missing or "接班开始时间" in missing

        # 跨桥交接凭据 → 登记即拒绝
        other_id, other_name = make_bridge()
        bad, errors = svc.create_entry({
            "交接编号": uniq("DH-CROSS"), "对应桥梁": other_name, "任务编号": task_no,
            "检查部位": "西部位", "原指派技师": "刘技师", "代班技师": "王代班",
            "接班开始时间": "2026-12-08 08:00:00", "接班结束时间": "2026-12-08 20:00:00",
        })
        assert bad is None and any("跨桥交接" in e or "不一致" in e for e in errors)

        # 合法凭据登记成功，窗口覆盖当前班次时状态为有效
        dh_id, dh_no = make_handover(bridge_name, task_no)
        cred = store.find("delegation_handover", dh_id)
        assert cred["交接编号"] == dh_no
        assert cred["检查部位"] == "西部位"
        assert cred["status"] == "有效" or cred["交接状态"] == "有效"

        # 撤销动作留痕
        entry, msg = svc.run_action(dh_id, "撤销代班", {"撤销原因": "同一班代班调整"})
        assert entry is not None, msg
        assert entry["status"] == "已撤销"
        assert entry["撤销原因"] == "同一班代班调整"
        assert entry["撤销时间"]


class TestSubstituteAuthorization:
    def test_substitute_completion_within_window_accepted_and_seal_ready(self):
        _, bridge_name = make_bridge()
        task_id, task_no = make_task(bridge_name, parts="西部位")
        dh_id, dh_no = make_handover(bridge_name, task_no, substitute="王代班")

        entry, msg = complete(
            task_id, signer="王代班", signed_at="2026-12-08 10:30:00",
            idempotency_key=uniq("KEY-OK"), parts="西部位", delegation_ref=dh_no,
        )
        assert entry is not None, f"窗口内代班完工应受理: {msg}"
        assert entry["status"] == "已完成"
        assert entry["完工签收人"] == "王代班"
        assert entry["完工部位"] == "西部位"

        signs = signoffs_for(task_id)
        assert len(signs) == 1
        signoff = signs[0]
        assert signoff["签收人"] == "王代班"
        assert signoff["检查部位"] == "西部位"
        assert signoff["交接编号"] == dh_no
        assert signoff["受理状态"] == "已受理"

        # 完工结果落到封存待办，且能查到当时签收人与部位
        todos = [t for t in store.rows("seal_todo") if t.get("任务id") == task_id]
        assert len(todos) == 1
        assert todos[0]["签收人"] == "王代班"
        assert todos[0]["检查部位"] == "西部位"

        # 档案员核对报告：签认有效，可封存
        report = build_bridge_seal_report(bridge_name, now=parse_dt("2026-12-08 12:00:00"))
        assert report["can_seal"] is True, report["blockers"]
        todo = report["todos"][0]
        assert todo["签认是否已有效"] is True
        assert todo["部位核对"][0]["签认有效"] is True

        # 封存动作放行
        bridge = store.find_by_field("bridge_register", "桥梁名称", bridge_name)
        sealed, msg = BridgeRegisterService().run_action(
            bridge["id"], "封存档案", {"at": "2026-12-08 12:00:00"}
        )
        assert sealed is not None, f"有效签认齐全应可封存: {msg}"
        assert sealed["status"] == "已封存"

    def test_unknown_person_rejected(self):
        _, bridge_name = make_bridge()
        task_id, _ = make_task(bridge_name)
        before = len(signoffs_for(task_id))
        entry, msg = complete(task_id, signer="陌生人", signed_at="2026-12-08 10:00:00",
                             idempotency_key=uniq("KEY-X1"))
        assert entry is None
        assert "越权提交已拒绝" in msg
        assert store.find("inspection_task", task_id)["status"] == "执行中"
        assert len(signoffs_for(task_id)) == before

    def test_cannot_handle_another_bridge_task(self):
        _, bridge_a = make_bridge(name=f"跨桥A-{uuid.uuid4().hex[:8]}")
        _, bridge_b = make_bridge(name=f"跨桥B-{uuid.uuid4().hex[:8]}")
        task_a_id, task_a_no = make_task(bridge_a, parts="西部位")
        # 王代班只有 B 桥任务的交接凭据
        make_handover(bridge_b, uniq("P8-B-TASK"), substitute="王代班", parts="西部位")

        entry, msg = complete(task_a_id, signer="王代班", signed_at="2026-12-08 10:00:00",
                             idempotency_key=uniq("KEY-X2"))
        assert entry is None
        assert "另一座桥" in msg or "跨" in msg
        assert len(signoffs_for(task_a_id)) == 0

    def test_revoked_credential_rejects_completion(self):
        _, bridge_name = make_bridge()
        task_id, task_no = make_task(bridge_name)
        dh_id, _ = make_handover(bridge_name, task_no, substitute="王代班")
        DelegationHandoverService().run_action(dh_id, "撤销代班", {"撤销时间": "2026-12-08 09:00:00"})

        entry, msg = complete(task_id, signer="王代班", signed_at="2026-12-08 10:00:00",
                             idempotency_key=uniq("KEY-X3"))
        assert entry is None
        assert "已撤销" in msg
        assert len(signoffs_for(task_id)) == 0

    def test_outside_takeover_window_rejected(self):
        _, bridge_name = make_bridge()
        task_id, task_no = make_task(bridge_name)
        make_handover(
            bridge_name, task_no, substitute="王代班",
            start="2026-12-08 08:00:00", end="2026-12-08 09:00:00",
        )
        entry, msg = complete(task_id, signer="王代班", signed_at="2026-12-08 10:30:00",
                             idempotency_key=uniq("KEY-X4"))
        assert entry is None
        assert "接班时间" in msg
        assert len(signoffs_for(task_id)) == 0

    def test_parts_outside_handover_scope_rejected(self):
        _, bridge_name = make_bridge()
        task_id, task_no = make_task(bridge_name, parts="西部位、东部位")
        make_handover(bridge_name, task_no, substitute="王代班", parts="东部位")
        entry, msg = complete(
            task_id, signer="王代班", signed_at="2026-12-08 10:00:00",
            idempotency_key=uniq("KEY-X5"), parts="西部位",
        )
        assert entry is None
        assert "部位" in msg and "越权" in msg
        assert len(signoffs_for(task_id)) == 0


class TestP8RevokeConflictAndSeal:
    def test_conflict_accepted_old_signature_invalid_blocks_seal_and_retry_idempotent(self):
        bridge_id, bridge_name = make_bridge(name=f"A桥-P8冲突-{uuid.uuid4().hex[:8]}")
        task_id, task_no = make_task(bridge_name, task_no=uniq("P-8"), parts="西部位")
        dh_id, dh_no = make_handover(bridge_name, task_no, substitute="王代班", parts="西部位")
        idem_key = f"P8-RETRY-{uuid.uuid4().hex[:8]}"

        # 冲突前：旧任（代班王代班）在有效接班窗口内完工，结果被受理
        entry, msg = complete(
            task_id, signer="王代班", signed_at="2026-12-08 10:00:00",
            idempotency_key=idem_key, parts="西部位", delegation_ref=dh_no,
            remark="P-8 西部位检查完成",
        )
        assert entry is not None, msg
        first_signoffs = signoffs_for(task_id)
        assert len(first_signoffs) == 1
        original_signoff_id = first_signoffs[0]["id"]
        original_signoff_no = first_signoffs[0]["签认编号"]
        assert entry["完工签认id"] == original_signoff_id

        # 同一班代班撤销与完工提交冲突：撤销凭据（完工已先受理）
        revoke, rmsg = DelegationHandoverService().run_action(
            dh_id, "撤销代班",
            {"撤销时间": "2026-12-08 11:00:00", "撤销原因": "同一班代班调整"},
        )
        assert revoke is not None, rmsg

        # 档案员打开 A 桥封存待办核对报告
        report = build_bridge_seal_report(bridge_name, now=parse_dt("2026-12-08 11:30:00"))
        assert report["can_seal"] is False
        assert report["封存阻断原因"], "必须说明阻断原因"
        todo = report["todos"][0]
        # 待办必须说明签认是否已有效
        assert todo["签认是否已有效"] is False
        west = todo["部位核对"][0]
        assert west["部位"] == "西部位"
        assert west["签认有效"] is False
        # 已受理的旧签名仍可核对：签收人、部位、时间、凭据齐全
        old = west["已受理旧签名"]
        assert old is not None
        assert old["签收人"] == "王代班"
        assert old["检查部位"] == "西部位"
        assert old["签认编号"] == original_signoff_no
        assert dh_no in (old["交接编号"] or "")
        assert "已撤销" in (west["失效原因"] or "")
        # 能定位尚欠签时负责接手的人：无新代班 → 固定指派技师刘技师
        assert west["负责接手人"] == "刘技师"
        assert "固定登记指派技师" in west["接手依据"]
        # 签认记录列表保留旧签名
        assert len(todo["签认记录"]) == 1
        assert todo["签认记录"][0]["签认有效"] is False

        # 档案员尝试封存 A 桥 → 仍欠有效签字，拒绝
        bridge = store.find("bridge_register", bridge_id)
        sealed, seal_msg = BridgeRegisterService().run_action(
            bridge_id, "封存档案", {"at": "2026-12-08 11:30:00"}
        )
        assert sealed is None
        assert "不能封存" in seal_msg or "不能封存档案" in seal_msg
        assert "刘技师" in seal_msg
        assert store.find("bridge_register", bridge_id)["status"] == "已建档"

        # 旧任完工请求断线后用同一幂等键重试：核对同一次采信结果
        retry_entry, retry_msg = complete(
            task_id, signer="王代班", signed_at="2026-12-08 10:00:00",
            idempotency_key=idem_key, parts="西部位", delegation_ref=dh_no,
        )
        assert retry_entry is not None
        assert "同一次完工" in retry_msg or "幂等" in retry_msg
        assert retry_entry["完工签认id"] == original_signoff_id
        assert retry_entry["本次采信"]["幂等重放"] is True
        # 不得产生第二份签认 / 第二份关闭权限
        assert len(signoffs_for(task_id)) == 1
        key_matches = [s for s in store.rows("completion_signoff") if s.get("幂等键") == idem_key]
        assert len(key_matches) == 1

        # 带新幂等键对已关闭任务再次提交 → 拒绝第二份关闭
        second, second_msg = complete(
            task_id, signer="刘技师", signed_at="2026-12-08 12:00:00",
            idempotency_key=uniq("KEY-SECOND"), parts="西部位",
        )
        assert second is None
        assert "第二份关闭权限" in second_msg
        assert len(signoffs_for(task_id)) == 1

    def test_new_active_substitute_becomes_responsible_after_revocation(self):
        _, bridge_name = make_bridge()
        task_id, task_no = make_task(bridge_name, parts="西部位")
        dh1, _ = make_handover(bridge_name, task_no, substitute="王代班")
        complete(task_id, signer="王代班", signed_at="2026-12-08 10:00:00",
                  idempotency_key=uniq("KEY-OLD"), parts="西部位")
        DelegationHandoverService().run_action(dh1, "撤销代班")
        # 同一班调整后新代班赵代班接手西部位
        make_handover(bridge_name, task_no, dh_no=uniq("DH-NEW"), substitute="赵代班",
                      start="2026-12-08 11:00:00", end="2026-12-08 20:00:00")
        report = build_bridge_seal_report(bridge_name, now=parse_dt("2026-12-08 12:00:00"))
        west = report["todos"][0]["部位核对"][0]
        assert west["签认有效"] is False  # 旧王代班签名因撤销失效
        assert west["负责接手人"] == "赵代班"


class TestWestPartFixedQualification:
    def test_west_part_fixed_assignee_qualification_unchanged_by_adjustment(self):
        _, bridge_name = make_bridge(name=f"西部位桥-{uuid.uuid4().hex[:8]}")
        task_id, task_no = make_task(
            bridge_name, task_no=uniq("P8-WEST"), parts="西部位", assignee="刘技师",
        )
        # 先有代班交接，随后撤销（代班调整）
        dh_id, _ = make_handover(bridge_name, task_no, substitute="王代班", parts="西部位")
        DelegationHandoverService().run_action(dh_id, "撤销代班", {"撤销时间": "2026-12-08 09:30:00"})
        # 再登记新的代班并撤销，模拟连续调整
        dh2, _ = make_handover(bridge_name, task_no, substitute="赵代班", parts="西部位",
                                start="2026-12-08 13:00:00", end="2026-12-08 18:00:00")
        DelegationHandoverService().run_action(dh2, "撤销代班", {"撤销时间": "2026-12-08 12:30:00"})

        # 西部位的固定指派技师刘技师签认资格不受代班调整影响，完工被受理且有效
        entry, msg = complete(
            task_id, signer="刘技师", signed_at="2026-12-08 12:45:00",
            idempotency_key=uniq("KEY-WEST-FIXED"), parts="西部位",
        )
        assert entry is not None, msg
        signoff = signoffs_for(task_id)[-1]
        assert signoff["签收身份"] == "指派技师"
        assert signoff["交接编号"] == ""

        report = build_bridge_seal_report(bridge_name, now=parse_dt("2026-12-08 13:00:00"))
        assert report["can_seal"] is True, report["blockers"]
        west = report["todos"][0]["部位核对"][0]
        assert west["部位"] == "西部位"
        assert west["签认有效"] is True
        assert west["签收人"] == "刘技师"
        assert "固定登记指派技师" in west["有效性说明"]

        sealed, seal_msg = BridgeRegisterService().run_action(
            store.find_by_field("bridge_register", "桥梁名称", bridge_name)["id"],
            "封存档案", {"at": "2026-12-08 13:00:00"},
        )
        assert sealed is not None, seal_msg


class TestHttpApiContract:
    def test_http_flow_generic_actions_and_seal_todo_endpoint(self):
        pytest.importorskip("httpx")
        try:
            from fastapi.testclient import TestClient
            from app.main import app
        except Exception as exc:  # pragma: no cover
            pytest.skip(f"TestClient 不可用: {exc}")

        client = TestClient(app)
        bridge_name = f"HTTP-A桥-{uuid.uuid4().hex[:8]}"
        resp = client.post("/api/bridge_register", json={"values": {
            "桥梁编号": uniq("BRID-HTTP"), "桥梁名称": bridge_name, "结构类型": "斜拉桥",
        }})
        assert resp.json()["ok"] is True
        bridge_id = resp.json()["entry"]["id"]
        client.post(f"/api/bridge_register/{bridge_id}/actions", json={"action": "确认建档"})

        task_no = uniq("P8-HTTP")
        resp = client.post("/api/inspection_task", json={"values": {
            "任务编号": task_no, "对应桥梁": bridge_name, "巡检类型": "专项检查",
            "检查部位": "西部位", "指派技师": "刘技师",
        }})
        assert resp.json()["ok"] is True
        task_id = resp.json()["entry"]["id"]

        resp = client.post("/api/delegation_handover", json={"values": {
            "交接编号": uniq("DH-HTTP"), "对应桥梁": bridge_name, "任务编号": task_no,
            "检查部位": "西部位", "原指派技师": "刘技师", "代班技师": "王代班",
            "接班开始时间": "2026-12-08 00:00:00", "接班结束时间": "2026-12-08 23:59:59",
        }})
        assert resp.json()["ok"] is True, resp.text
        dh_id = resp.json()["entry"]["id"]

        # 扁平上下文字段提交完工
        idem = uniq("HTTP-KEY")
        resp = client.post(f"/api/inspection_task/{task_id}/actions", json={
            "action": "完成任务",
            "signer": "王代班",
            "signed_at": "2026-12-08 10:00:00",
            "idempotency_key": idem,
            "parts": "西部位",
        })
        body = resp.json()
        assert body["ok"] is True, body["message"]

        # 撤销凭据制造冲突
        resp = client.post(f"/api/delegation_handover/{dh_id}/actions", json={
            "action": "撤销代班", "撤销原因": "HTTP 场景代班撤销",
        })
        assert resp.json()["ok"] is True

        # 档案员核对报告（多路径之一）
        resp = client.get(f"/api/seal-todo/bridge/{bridge_name}", params={"at": "2026-12-08 12:00:00"})
        assert resp.status_code == 200, resp.text
        report = resp.json()
        assert report["can_seal"] is False
        assert report["todos"][0]["部位核对"][0]["负责接手人"] == "刘技师"

        # 等价查询入口
        resp_q = client.get("/api/seal-todo", params={"bridge": bridge_name, "at": "2026-12-08T12:00:00"})
        assert resp_q.status_code == 200 and resp_q.json()["can_seal"] is False
        resp_id = client.get(f"/api/bridge_register/{bridge_id}/seal-todo", params={"at": "2026-12-08T12:00:00"})
        assert resp_id.status_code == 200 and resp_id.json()["桥梁"] == bridge_name
        resp_alias = client.get(f"/api/bridge_register/seal-todo", params={"bridge_name": bridge_name})
        assert resp_alias.status_code == 200, resp_alias.text

        # 封存被拒（HTTP 200 + ok=False 的业务拒绝约定）
        resp = client.post(f"/api/bridge_register/{bridge_id}/actions",
                           json={"action": "封存档案", "context": {"at": "2026-12-08 12:00:00"}})
        seal_body = resp.json()
        assert seal_body["ok"] is False
        assert "不能封存" in seal_body["message"]

        # 同幂等键重试 → 同一签认
        resp = client.post(f"/api/inspection_task/{task_id}/actions", json={
            "action": "完成任务", "context": {
                "signer": "王代班", "signed_at": "2026-12-08 10:00:00",
                "idempotency_key": idem, "parts": "西部位",
            },
        })
        retry_body = resp.json()
        assert retry_body["ok"] is True
        assert "同一次完工" in retry_body["message"] or "幂等" in retry_body["message"]

        signoffs = client.get(f"/api/inspection_task/{task_id}/signoffs").json()
        assert signoffs["total"] == 1

        # 封存待办台账列表可查当时签收人/部位
        todos = client.get("/api/seal-todos", params={"bridge": bridge_name}).json()
        assert todos["total"] == 1
        assert todos["items"][0]["签收人"] == "王代班"
        assert todos["items"][0]["检查部位"] == "西部位"
