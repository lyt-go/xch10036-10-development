"""代班交接与完工签认领域逻辑。

业务规则（桥梁档案封存核对完工责任）：

1. 巡检任务的「指派技师」是固定登记值，代班调整不改变其对任务（含具体部位）
   的签认资格。
2. 代班交接凭据必须带明确日期窗口与检查部位，并关联到具体任务/桥梁；
   代班技师只能在实际接班时间内、对交接给自己的部位、办理本桥本任务的检查。
3. 完工提交按幂等键采信：断线重试返回同一次完工的采信结果，不产生第二份
   签认、不获得第二次关闭权限。
4. 完工受理后生成完工签认记录并落入桥梁封存待办，档案员可查当时签收人、
   部位与授权凭据；签认有效性按当前凭据状态实时核验（凭据撤销后原代班
   签名保留可核对，但不再构成有效签字）。
5. 桥梁封存前核对全部部位的有效签认；仍欠有效签字时拒绝封存，并给出
   尚欠部位当前负责接手的人（现行有效代班，否则回到固定指派技师）。
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from app.store import store

DELEGATION_MODULE = "delegation_handover"
SIGNOFF_MODULE = "completion_signoff"
SEAL_TODO_MODULE = "seal_todo"

# ---- 字段别名：兼容不同调用方使用的字段命名 ----

DELEGATION_FIELD_ALIASES: dict[str, list[str]] = {
    "交接编号": ["凭据编号", "代班编号", "交接单号", "代班凭据编号", "handover_no", "code"],
    "对应桥梁": ["桥梁", "桥梁名称", "bridge_name", "bridge"],
    "任务编号": ["关联任务", "巡检任务编号", "任务号", "task_no", "task_code"],
    "检查部位": ["部位", "交接部位", "检查位置", "parts", "location"],
    "原指派技师": ["指派技师", "原技师", "交班技师", "旧任技师", "固定技师", "original_assignee"],
    "代班技师": ["代班人", "接班人", "临时代班技师", "代班", "substitute", "actor_name"],
    "接班开始时间": ["开始时间", "接班开始", "交接开始时间", "代班开始时间", "start_at", "valid_from", "start"],
    "接班结束时间": ["结束时间", "接班结束", "交接结束时间", "代班结束时间", "end_at", "valid_to", "end"],
    "交接日期": ["交接时间", "交接日期时间", "handover_date"],
    "交接状态": ["凭据状态", "handover_status"],
    "撤销时间": ["撤销时刻", "revoked_at"],
    "撤销原因": ["撤销说明", "revoke_reason"],
    "凭据备注": ["备注说明", "备注", "remark", "notes"],
}

CONTEXT_KEY_ALIASES: dict[str, list[str]] = {
    "signer": [
        "signer", "operator", "actor", "submitter", "technician", "assignee",
        "name", "operator_name", "worker", "user", "username",
        "签收人", "签字人", "提交人", "办理人",
        "操作人", "技师", "代班技师", "代班人", "接班人", "旧任技师",
    ],
    "signed_at": [
        "signed_at", "sign_time", "signed_time", "signing_time", "acted_at",
        "operated_at", "occurred_at", "submitted_at", "submit_time",
        "timestamp", "time", "at", "date", "datetime", "sign_datetime",
        "签认时间", "签字时间", "签收时间", "完工时间",
        "提交时间", "操作时间", "办理时间", "时间", "日期",
    ],
    "idempotency_key": [
        "idempotency_key", "idempotency", "idem_key", "idempotencyKey",
        "request_id", "requestId", "request_key", "requestKey",
        "client_token", "token", "dedup_key", "unique_key", "key",
        "completion_id", "completion_token",
        "幂等键", "请求编号", "请求ID", "请求键", "去重键", "重试键", "完工凭证号",
    ],
    "parts": [
        "parts", "part", "part_name", "sections", "section", "locations",
        "location", "检查部位", "部位", "签字部位",
        "检查位置", "施工部位",
    ],
    "delegation_ref": [
        "delegation_id", "handover_id", "handover_no", "delegation_no",
        "delegation", "credential_id", "credential", "handover",
        "交接编号", "凭据编号", "代班编号", "交接凭据", "凭据",
    ],
    "reason": ["reason", "revoke_reason", "撤销原因", "原因"],
}


# ---- 基础解析工具 ----

def parse_dt(value: Any) -> datetime | None:
    """宽松解析日期时间；纯日期按当天 00:00 处理（结束边界另由窗口函数补到日末）。"""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value
    if hasattr(value, "year") and hasattr(value, "month") and hasattr(value, "day"):
        return datetime(value.year, value.month, value.day)
    text = str(value).strip()
    if not text:
        return None
    candidate = text.replace("T", " ").replace("Z", "")
    for fmt in (
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y-%m-%d",
        "%Y/%m/%d %H:%M:%S",
        "%Y/%m/%d %H:%M",
        "%Y/%m/%d",
        "%Y.%m.%d %H:%M:%S",
        "%Y.%m.%d",
    ):
        try:
            return datetime.strptime(candidate, fmt)
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(text.replace("Z", ""))
    except ValueError:
        return None


def is_date_only(value: Any) -> bool:
    text = str(value or "").strip().replace("/", "-").replace(".", "-")
    return bool(re.fullmatch(r"\d{4}-\d{1,2}-\d{1,2}", text))


def window_bound(value: Any, *, is_end: bool) -> datetime | None:
    """解析窗口边界；纯日期的结束边界取当天 23:59:59，保证「明确日期」覆盖整日班次。"""
    dt = parse_dt(value)
    if dt is None:
        return None
    if is_end and is_date_only(value):
        return dt.replace(hour=23, minute=59, second=59)
    return dt


def fmt_dt(dt: datetime | None) -> str:
    return dt.strftime("%Y-%m-%d %H:%M:%S") if dt else ""


def split_parts(value: Any) -> list[str]:
    """把「主梁、索塔/西部位」之类的部位串拆成去重后的部位令牌列表。"""
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        out: list[str] = []
        for item in value:
            out.extend(split_parts(item))
        return out
    text = str(value)
    tokens = re_split(text)
    seen: set[str] = set()
    result: list[str] = []
    for token in tokens:
        token = token.strip()
        if token and token not in seen:
            seen.add(token)
            result.append(token)
    return result


def re_split(text: str) -> list[str]:
    return [t for t in re.split(r"[、,，;/；\s]+", text) if t.strip()]


def norm_name(value: Any) -> str:
    return re.sub(r"\s+", "", str(value or "")).strip()


def part_covered(covered: Any, target: Any) -> bool:
    """判断 covered（凭据/签认上的部位集合）是否覆盖 target（要求的部位）。

    精确归一化相等优先，兼容「西部位」与「西」这类包含写法（较短串至少 2 个字符）。
    """
    targets = split_parts(target)
    covered_tokens = split_parts(covered)
    covered_norm = [norm_name(c) for c in covered_tokens if norm_name(c)]
    if not targets:
        return True
    for raw_target in targets:
        target_norm = norm_name(raw_target)
        if not target_norm:
            continue
        matched = False
        for cn in covered_norm:
            if cn == target_norm:
                matched = True
                break
            if len(cn) >= 2 and len(target_norm) >= 2 and (cn in target_norm or target_norm in cn):
                matched = True
                break
        if not matched:
            return False
    return True


# ---- 字段归一化 ----

def _as_text(value: Any) -> str:
    """把表单/JSON 中可能出现的列表（如多部位数组）归一为顿号连接的文本。"""
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        return "、".join(str(item).strip() for item in value if str(item or "").strip())
    return str(value)


def normalize_delegation_values(values: dict[str, Any]) -> dict[str, Any]:
    """把调用方传入的别名字段归一到凭据规范字段；规范字段已有值时不覆盖。"""
    normalized = dict(values or {})
    for key, value in list(normalized.items()):
        if isinstance(value, (list, tuple)):
            normalized[key] = _as_text(value)
    for canonical, aliases in DELEGATION_FIELD_ALIASES.items():
        if str(normalized.get(canonical) or "").strip():
            continue
        for alias in aliases:
            if alias in normalized and str(normalized[alias] or "").strip():
                normalized[canonical] = normalized[alias]
                break
    # 英文 status 若直接给了生命周期状态，也作为交接状态来源
    if not str(normalized.get("交接状态") or "").strip():
        raw_status = str(normalized.get("status") or "").strip()
        if raw_status in VALID_HANDOVER_STATUSES:
            normalized["交接状态"] = raw_status
    # 交接日期缺省时用接班开始日期补
    if not str(normalized.get("交接日期") or "").strip():
        start = str(normalized.get("接班开始时间") or "").strip()
        if start:
            normalized["交接日期"] = start[:10].replace("/", "-").replace(".", "-")
    return normalized


VALID_HANDOVER_STATUSES = {"待生效", "有效", "已撤销", "已到期"}


def normalize_completion_context(context: dict[str, Any] | None) -> dict[str, Any]:
    """从动作上下文（含扁平扩展字段）中提取完工签认参数。"""
    raw = dict(context or {})
    result: dict[str, Any] = {}
    for canonical, aliases in CONTEXT_KEY_ALIASES.items():
        for key in [canonical, *aliases]:
            if key in raw and raw[key] is not None and str(raw[key]).strip() != "":
                result[canonical] = raw[key]
                break
    # parts 允许直接传列表
    if isinstance(result.get("parts"), (list, tuple)):
        result["parts"] = "、".join(str(p) for p in result["parts"])
    return result


# ---- 代班凭据状态与授权核验 ----

def credential_revoked(cred: dict[str, Any]) -> bool:
    status = str(cred.get("交接状态") or cred.get("status") or "").strip()
    return status == "已撤销"


def credential_window(cred: dict[str, Any]) -> tuple[datetime | None, datetime | None]:
    start = window_bound(
        cred.get("接班开始时间") or cred.get("开始时间"), is_end=False
    )
    end = window_bound(
        cred.get("接班结束时间") or cred.get("结束时间"), is_end=True
    )
    return start, end


def credential_active_at(cred: dict[str, Any], at: datetime | None) -> tuple[bool, str]:
    """凭据在 at 时刻是否处于可授权状态：未撤销且在实际接班窗口内。"""
    if cred is None:
        return False, "无代班交接凭据"
    status = str(cred.get("交接状态") or cred.get("status") or "").strip()
    if status == "已撤销":
        revoked_at = cred.get("撤销时间") or ""
        return False, f"交接凭据 {cred.get('交接编号', '')} 已撤销{('（撤销时间：' + str(revoked_at) + '）') if revoked_at else ''}"
    if status == "已到期":
        return False, f"交接凭据 {cred.get('交接编号', '')} 已到期"
    start, end = credential_window(cred)
    moment = at or datetime.now()
    if start and moment < start:
        return False, f"尚未到实际接班时间（{fmt_dt(start)} 起）"
    if end and moment > end:
        return False, f"已超出实际接班时间（截止 {fmt_dt(end)}）"
    return True, ""


def find_authorization(
    task: dict[str, Any],
    signer: str,
    at: datetime | None,
    parts: list[str],
) -> tuple[dict[str, Any] | None, str]:
    """核验代班技师对任务的完工提交权限。

    成功返回凭据；失败返回 None 与可直接展示的越权原因。
    """
    bridge = str(task.get("对应桥梁", "")).strip()
    task_no = str(task.get("任务编号", "")).strip()
    assignee = str(task.get("指派技师", "")).strip()
    signer = str(signer or "").strip()

    person_creds = [
        c for c in store.rows(DELEGATION_MODULE)
        if norm_name(c.get("代班技师")) == norm_name(signer)
    ]
    if not person_creds:
        return None, (
            f"提交人「{signer}」不是任务 {task_no} 的固定指派技师「{assignee or '未登记'}」，"
            f"也没有以其为代班技师的代班交接凭据，越权提交已拒绝"
        )

    scoped: list[dict[str, Any]] = []
    for cred in person_creds:
        c_bridge = str(cred.get("对应桥梁", "")).strip()
        c_task = str(cred.get("任务编号", "")).strip()
        if c_bridge and c_bridge != bridge:
            continue
        if c_task and c_task != task_no:
            continue
        scoped.append(cred)

    if not scoped:
        cross_bridge = next(
            (str(c.get("对应桥梁", "")).strip() for c in person_creds
             if str(c.get("对应桥梁", "")).strip() and str(c.get("对应桥梁", "")).strip() != bridge),
            "",
        )
        if cross_bridge:
            return None, (
                f"代班交接凭据属于另一座桥「{cross_bridge}」，"
                f"不能办理「{bridge}」的任务 {task_no}，越权提交已拒绝"
            )
        linked = "、".join(sorted({str(c.get("任务编号", "")) for c in person_creds if c.get("任务编号")}))
        return None, f"代班凭据未关联任务 {task_no}（凭据关联任务：{linked or '无'}），越权提交已拒绝"

    window_failures: list[str] = []
    for cred in scoped:
        active, reason = credential_active_at(cred, at)
        if not active:
            window_failures.append(reason)
            continue
        missing_parts = [p for p in parts if not part_covered(cred.get("检查部位"), p)]
        if missing_parts:
            return None, (
                f"交接凭据 {cred.get('交接编号')} 明确交接部位为「{cred.get('检查部位')}」，"
                f"不包含提交部位「{'、'.join(missing_parts)}」，超出已交接范围，越权提交已拒绝"
            )
        return cred, ""

    return None, "；".join(window_failures) or "代班交接凭据当前不可用（已撤销或不在实际接班时间内），越权提交已拒绝"


# ---- 签认有效性实时核验 ----

def evaluate_signoff(
    signoff: dict[str, Any],
    task: dict[str, Any] | None = None,
    now: datetime | None = None,
) -> tuple[bool, str, dict[str, Any]]:
    """核验一条已受理签认在档案核对时点是否构成有效签字。

    返回 (是否有效, 说明, 依据快照)。已受理的旧签名始终保留在台账中，
    本函数只判断其当前签认资格。
    """
    task = task or store.find("inspection_task", int(signoff.get("任务id", 0) or 0)) or {}
    signer = str(signoff.get("签收人", "")).strip()
    assignee = str(task.get("指派技师", "")).strip()
    identity = str(signoff.get("签收身份", "")).strip()

    if identity == "指派技师" or (assignee and norm_name(signer) == norm_name(assignee)):
        return True, "固定登记指派技师签认，签认资格为登记值，不因代班调整改变", {
            "kind": "fixed_assignee", "指派技师": assignee,
        }

    cred = None
    if signoff.get("交接凭据id"):
        cred = store.find(DELEGATION_MODULE, int(signoff["交接凭据id"]))
    if cred is None and signoff.get("交接编号"):
        cred = store.find_by_field(DELEGATION_MODULE, "交接编号", str(signoff["交接编号"]))
    if cred is None:
        return False, "签认缺少代班交接凭据，无法核验代班签认资格（尚欠有效签字）", {
            "kind": "missing_credential",
        }

    signed_at = parse_dt(signoff.get("签认时刻") or signoff.get("签认时间"))
    start, end = credential_window(cred)
    if signed_at is not None:
        if start and signed_at < start:
            return False, f"签认时间 {fmt_dt(signed_at)} 早于接班开始时间 {fmt_dt(start)}", {"kind": "time_mismatch"}
        if end and signed_at > end:
            return False, f"签认时间 {fmt_dt(signed_at)} 晚于接班结束时间 {fmt_dt(end)}", {"kind": "time_mismatch"}

    if credential_revoked(cred):
        revoked_at = cred.get("撤销时间") or "未登记"
        return False, (
            f"代班凭据 {cred.get('交接编号')} 已撤销（撤销时间：{revoked_at}），"
            f"原签收人「{signer}」的旧签名已受理可核对，但不再构成有效签认"
        ), {"kind": "revoked", "credential_id": cred.get("id"), "交接编号": cred.get("交接编号")}

    active, reason = credential_active_at(cred, now or datetime.now())
    if not active:
        return False, f"代班凭据当前不可用：{reason}", {"kind": "inactive", "credential_id": cred.get("id")}

    missing_parts = [
        p for p in split_parts(signoff.get("检查部位"))
        if not part_covered(cred.get("检查部位"), p)
    ]
    if missing_parts:
        return False, f"签认部位「{'、'.join(missing_parts)}」不在凭据交接部位内", {"kind": "part_mismatch"}

    return True, (
        f"代班凭据 {cred.get('交接编号')} 在实际接班窗口内且部位相符，"
        f"签收人「{signer}」的签认有效"
    ), {"kind": "substitute", "credential_id": cred.get("id"), "交接编号": cred.get("交接编号")}


def resolve_responsible(
    task: dict[str, Any],
    part: str | None = None,
    now: datetime | None = None,
) -> tuple[str | None, str, dict[str, Any] | None]:
    """定位某任务/部位尚欠签时当前负责接手的人。

    优先取当前处于接班窗口、覆盖该部位的有效代班；否则回到固定登记指派技师。
    """
    bridge = str(task.get("对应桥梁", "")).strip()
    task_no = str(task.get("任务编号", "")).strip()
    assignee = str(task.get("指派技师", "")).strip()
    moment = now or datetime.now()

    candidates: list[dict[str, Any]] = []
    for cred in store.rows(DELEGATION_MODULE):
        if str(cred.get("对应桥梁", "")).strip() != bridge:
            continue
        c_task = str(cred.get("任务编号", "")).strip()
        if c_task and c_task != task_no:
            continue
        active, _ = credential_active_at(cred, moment)
        if not active:
            continue
        if part and not part_covered(cred.get("检查部位"), part):
            continue
        candidates.append(cred)

    if candidates:
        candidates.sort(
            key=lambda c: window_bound(c.get("接班开始时间"), is_end=False) or datetime.min,
            reverse=True,
        )
        cred = candidates[0]
        name = str(cred.get("代班技师", "")).strip()
        basis = (
            f"现行有效代班交接凭据 {cred.get('交接编号')}：{cred.get('代班技师')} "
            f"接班窗口 {cred.get('接班开始时间')} ~ {cred.get('接班结束时间')}，"
            f"交接部位「{cred.get('检查部位')}」"
        )
        return name, basis, cred

    if assignee:
        return assignee, f"无现行有效代班凭据，责任回到固定登记指派技师「{assignee}」（指派技师为固定登记值）", None
    return None, "任务未登记指派技师且无有效代班凭据，无法定位接手人", None


# ---- 完工受理：幂等采信 + 签认台账 + 封存待办 ----

def find_signoff_by_key(idempotency_key: str) -> dict[str, Any] | None:
    if not idempotency_key:
        return None
    for row in store.rows(SIGNOFF_MODULE):
        if str(row.get("幂等键") or "") == str(idempotency_key):
            return row
    return None


def find_task_signoffs(task_id: int) -> list[dict[str, Any]]:
    return [
        s for s in store.rows(SIGNOFF_MODULE)
        if int(s.get("任务id", -1)) == int(task_id)
    ]


def accept_completion(
    task: dict[str, Any],
    context: dict[str, Any],
    *,
    now: datetime | None = None,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None, str, bool]:
    """受理一次完工提交。

    返回 (更新后的任务 entry, 签认记录, 消息, 是否幂等重放)。
    权限拒绝时返回 (None, None, 原因, False)，且不写入任何台账。
    必须在 store.edit("inspection_task") 事务内调用。
    """
    ctx = normalize_completion_context(context)
    moment = now or datetime.now()
    task_id = int(task.get("id"))
    task_no = str(task.get("任务编号", ""))
    bridge_name = str(task.get("对应桥梁", ""))
    assignee = str(task.get("指派技师", "") or "").strip()

    signer = str(ctx.get("signer") or assignee or "").strip()
    if not signer:
        return None, None, "完工提交缺少签收人（指派技师未登记且未指定代班签收人），已拒绝", False

    signed_at = parse_dt(ctx.get("signed_at")) or moment
    parts_text = str(ctx.get("parts") or "").strip()
    parts = split_parts(parts_text) if parts_text else split_parts(task.get("检查部位"))
    if not parts:
        parts = [str(task.get("检查部位") or "全部部位")]
    parts_display = "、".join(parts)
    idem_key = str(ctx.get("idempotency_key") or "").strip()
    delegation_ref = str(ctx.get("delegation_ref") or "").strip()
    remark = str(context.get("remark") or ctx.get("reason") or "").strip()

    # 1) 幂等：同一幂等键的断线重试，返回同一次完工的采信结果
    if idem_key:
        existing = find_signoff_by_key(idem_key)
        if existing is not None:
            _apply_replay_to_task(task, existing)
            return task, existing, (
                f"完工请求 {idem_key} 已受理过（签认 {existing.get('签认编号')}），"
                f"断线重试按同一次完工采信结果返回，未重复签认、未获得第二份关闭权限"
            ), True

    # 2) 任务已关闭且已有签认：无新键的重复提交也回放最近一次采信
    prior = find_task_signoffs(task_id)
    if str(task.get("status")) == "已完成" and prior and not idem_key:
        latest = sorted(prior, key=lambda s: int(s.get("id", 0)))[-1]
        _apply_replay_to_task(task, latest)
        return task, latest, (
            f"任务 {task_no} 已完工关闭，返回已受理的完工签认 {latest.get('签认编号')}，"
            f"不重复关闭"
        ), True

    if str(task.get("status")) == "已完成" and prior and idem_key:
        # 带新幂等键对已关闭任务再次提交：拒绝授予第二份关闭权限
        return None, None, (
            f"任务 {task_no} 已完成关闭并已有完工签认，不能凭新请求获得第二份关闭权限；"
            f"如为断线重试，请携带原幂等键"
        ), False

    # 3) 授权核验
    cred: dict[str, Any] | None = None
    is_fixed = identity_is_fixed(signer, assignee)
    if is_fixed:
        identity = "指派技师"
        auth_basis = {"kind": "fixed_assignee", "指派技师": assignee}
    else:
        cred, reason = find_authorization(task, signer, signed_at, parts)
        if cred is None:
            return None, None, reason, False
        identity = "代班技师"
        auth_basis = {
            "kind": "substitute",
            "credential_id": cred.get("id"),
            "交接编号": cred.get("交接编号"),
            "交接窗口": f"{cred.get('接班开始时间')} ~ {cred.get('接班结束时间')}",
            "交接部位": cred.get("检查部位"),
            "受理时凭据状态": cred.get("交接状态") or cred.get("status"),
        }

    # 4) 落签认台账（同事务写入）
    signoff_rows = list(store.rows(SIGNOFF_MODULE))
    signoff_id = max((int(r.get("id", 0)) for r in signoff_rows), default=0) + 1
    signoff_no = f"SIGN-{task_no}-{signoff_id:03d}" if task_no else f"SIGN-{signoff_id:06d}"
    signoff = {
        "id": signoff_id,
        "签认编号": signoff_no,
        "任务id": task_id,
        "任务编号": task_no,
        "对应桥梁": bridge_name,
        "检查部位": parts_display,
        "签收人": signer,
        "签收身份": identity,
        "签认时间": fmt_dt(signed_at),
        "签认时刻": fmt_dt(signed_at),
        "交接凭据id": cred.get("id") if cred else None,
        "交接编号": cred.get("交接编号") if cred else delegation_ref or "",
        "幂等键": idem_key or f"AUTO-{task_id}-{signoff_id}",
        "受理状态": "已受理",
        "受理时签认有效": True,
        "完工说明": remark,
        "授权快照": auth_basis,
        "created_at": fmt_dt(moment),
    }
    signoff_rows.append(signoff)
    store.replace_module_rows(SIGNOFF_MODULE, signoff_rows)

    # 5) 完工结果落入桥梁封存待办
    bridge_row = next(
        (b for b in store.rows("bridge_register") if b.get("桥梁名称") == bridge_name),
        None,
    )
    todo_rows = list(store.rows(SEAL_TODO_MODULE))
    todo_id = max((int(r.get("id", 0)) for r in todo_rows), default=0) + 1
    responsible, responsible_basis, _ = resolve_responsible(task, parts[0] if parts else None, moment)
    todo = {
        "id": todo_id,
        "待办编号": f"SEAL-{todo_id:04d}",
        "对应桥梁": bridge_name,
        "桥梁编号": bridge_row.get("桥梁编号") if bridge_row else "",
        "任务id": task_id,
        "任务编号": task_no,
        "检查部位": parts_display,
        "签收人": signer,
        "签收身份": identity,
        "签认编号": signoff_no,
        "签认时间": signoff["签认时间"],
        "交接编号": signoff["交接编号"],
        "受理状态": "已受理",
        "处理状态": "待档案封存核对",
        "责任接手人": responsible or "",
        "接手依据": responsible_basis,
        "备注": "巡检完工结果已落入封存待办，供桥梁档案封存时核对完工责任",
        "created_at": fmt_dt(moment),
    }
    todo_rows.append(todo)
    store.replace_module_rows(SEAL_TODO_MODULE, todo_rows)

    # 6) 回写任务：状态机进入已完成，并固化当时签收人与部位
    task["status"] = "已完成"
    if "任务状态" in task:
        task["任务状态"] = "已完成"
    task["pending"] = False
    task["abnormal"] = False
    task["完工签认id"] = signoff_id
    task["最近签认编号"] = signoff_no
    task["完工签收人"] = signer
    task["完工签收身份"] = identity
    task["完工签认时间"] = signoff["签认时间"]
    task["完工部位"] = parts_display
    task["完工幂等键"] = idem_key
    task["完工交接编号"] = signoff["交接编号"]
    task["本次采信"] = {
        "签认编号": signoff_no,
        "签收人": signer,
        "部位": parts_display,
        "幂等重放": False,
    }

    message = (
        f"巡检任务 {task_no} 已完成，完工签认 {signoff_no} 已受理"
        f"（签收人：{signer}/{identity}；部位：{parts_display}），"
        f"完工结果已落入「{bridge_name}」封存待办"
    )
    return task, signoff, message, False


def identity_is_fixed(signer: str, assignee: str) -> bool:
    return bool(assignee) and norm_name(signer) == norm_name(assignee)


def _apply_replay_to_task(task: dict[str, Any], signoff: dict[str, Any]) -> None:
    """幂等重试时把任务视图指回原采信结果，但不新增任何关闭/签认。"""
    task["status"] = "已完成"
    if "任务状态" in task:
        task["任务状态"] = "已完成"
    task["pending"] = False
    task["完工签认id"] = signoff.get("id")
    task["最近签认编号"] = signoff.get("签认编号")
    task["完工签收人"] = signoff.get("签收人")
    task["完工签认时间"] = signoff.get("签认时间")
    task["完工部位"] = signoff.get("检查部位")
    task["完工幂等键"] = task.get("完工幂等键") or signoff.get("幂等键")
    task["本次采信"] = {
        "签认编号": signoff.get("签认编号"),
        "签收人": signoff.get("签收人"),
        "部位": signoff.get("检查部位"),
        "幂等重放": True,
    }


# ---- 桥梁封存待办核对报告 ----

def build_bridge_seal_report(
    bridge_name: str,
    *,
    now: datetime | None = None,
    bridge: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """生成桥梁档案关联的封存待办核对报告。

    说明每个巡检任务/部位的签认是否已有效、已受理旧签名的核对信息，
    以及尚欠签时负责接手的人；can_seal=False 时档案员不能封存。
    """
    moment = now or datetime.now()
    if bridge is None:
        bridge = next(
            (b for b in store.rows("bridge_register") if b.get("桥梁名称") == bridge_name),
            None,
        )
    if bridge is None:
        return {
            "bridge": None, "桥梁": bridge_name, "can_seal": False, "可封存": False,
            "seal_ready": False,
            "todos": [], "seal_todos": [], "封存待办": [],
            "blockers": [f"桥梁档案「{bridge_name}」不存在"],
            "blocking_reasons": [f"桥梁档案「{bridge_name}」不存在"],
            "封存阻断原因": [f"桥梁档案「{bridge_name}」不存在"],
            "summary": {}, "汇总": {}, "generated_at": fmt_dt(moment),
        }

    bridge_name = str(bridge.get("桥梁名称") or bridge_name)
    tasks = [
        t for t in store.rows("inspection_task")
        if str(t.get("对应桥梁", "")).strip() == bridge_name
    ]
    all_signoffs = store.rows(SIGNOFF_MODULE)

    todos: list[dict[str, Any]] = []
    blockers: list[str] = []
    required_parts_total = 0
    valid_parts_total = 0
    owing_parts_total = 0
    completed_tasks = 0

    for task in sorted(tasks, key=lambda t: int(t.get("id", 0))):
        task_no = str(task.get("任务编号", ""))
        task_status = str(task.get("status", ""))
        if task_status == "已完成":
            completed_tasks += 1

        task_signoffs = [
            s for s in all_signoffs
            if int(s.get("任务id", -1)) == int(task.get("id"))
            or str(s.get("任务编号", "")) == task_no
        ]
        evaluated_signoffs = []
        for s in sorted(task_signoffs, key=lambda x: int(x.get("id", 0))):
            valid, reason, basis = evaluate_signoff(s, task=task, now=moment)
            evaluated_signoffs.append({
                **s,
                "签认有效": valid,
                "valid": valid,
                "有效性说明": reason,
                "核验依据": basis,
            })

        required_parts = split_parts(task.get("检查部位")) or [str(task.get("检查部位") or "全部部位")]
        part_checks: list[dict[str, Any]] = []
        task_blocking = task_status != "已完成"

        for part in required_parts:
            required_parts_total += 1
            covering = [
                s for s in evaluated_signoffs
                if part_covered(s.get("检查部位"), part)
            ]
            valid_covering = [s for s in covering if s.get("签认有效")]
            if valid_covering:
                latest_valid = valid_covering[-1]
                valid_parts_total += 1
                part_checks.append({
                    "部位": part,
                    "part": part,
                    "签认有效": True,
                    "valid": True,
                    "签收人": latest_valid.get("签收人"),
                    "签认编号": latest_valid.get("签认编号"),
                    "签认时间": latest_valid.get("签认时间"),
                    "签收身份": latest_valid.get("签收身份"),
                    "交接编号": latest_valid.get("交接编号"),
                    "有效性说明": latest_valid.get("有效性说明"),
                    "已受理旧签名": _signature_summary(latest_valid),
                    "负责接手人": None,
                    "接手依据": None,
                })
                continue

            owing_parts_total += 1
            task_blocking = True
            old = covering[-1] if covering else (evaluated_signoffs[-1] if evaluated_signoffs else None)
            responsible, basis, _cred = resolve_responsible(task, part, moment)
            invalid_reason = None
            if old is not None:
                invalid_reason = old.get("有效性说明")
            part_checks.append({
                "部位": part,
                "part": part,
                "签认有效": False,
                "valid": False,
                "签收人": old.get("签收人") if old else None,
                "签认编号": old.get("签认编号") if old else None,
                "签认时间": old.get("签认时间") if old else None,
                "签收身份": old.get("签收身份") if old else None,
                "交接编号": old.get("交接编号") if old else None,
                "有效性说明": invalid_reason or "该部位尚无任何完工签认",
                "失效原因": invalid_reason,
                "已受理旧签名": _signature_summary(old) if old else None,
                "负责接手人": responsible,
                "接手依据": basis,
            })
            if task_status != "已完成":
                blockers.append(
                    f"任务 {task_no} 检查部位「{part}」尚未完工（任务状态：{task_status}），"
                    f"当前负责接手人：{responsible or '未登记'}"
                )
            elif old is not None:
                blockers.append(
                    f"任务 {task_no} 部位「{part}」仍欠有效签字：已受理旧签名"
                    f"（签收人：{old.get('签收人')}，签认编号：{old.get('签认编号')}，"
                    f"时间：{old.get('签认时间')}，凭据：{old.get('交接编号') or '固定指派'}）"
                    f"当前不构成有效签认（{invalid_reason}）；负责接手人：{responsible or '未登记'}"
                )
            else:
                blockers.append(
                    f"任务 {task_no} 部位「{part}」完工结果缺少签认，"
                    f"负责接手人：{responsible or '未登记'}"
                )

        all_parts_valid = bool(required_parts) and all(pc["签认有效"] for pc in part_checks)
        if task_status == "已完成" and all_parts_valid:
            sign_state = "有效"
        elif evaluated_signoffs:
            sign_state = "部分有效" if valid_parts_total and task_blocking else "欠签"
            if not any(pc["签认有效"] for pc in part_checks):
                sign_state = "欠签"
        else:
            sign_state = "无签认"

        primary_responsible = None
        primary_basis = None
        for pc in part_checks:
            if not pc["签认有效"] and pc.get("负责接手人"):
                primary_responsible = pc["负责接手人"]
                primary_basis = pc.get("接手依据")
                break
        if primary_responsible is None and part_checks:
            first = part_checks[0]
            primary_responsible = first.get("签收人") or str(task.get("指派技师", "")).strip() or None

        todo = {
            "task_id": int(task.get("id")),
            "任务id": int(task.get("id")),
            "任务编号": task_no,
            "对应桥梁": bridge_name,
            "任务状态": task_status,
            "检查部位": str(task.get("检查部位", "")),
            "部位核对": part_checks,
            "part_checks": part_checks,
            "签认记录": evaluated_signoffs,
            "signoffs": evaluated_signoffs,
            "latest_signoff": _signature_summary(evaluated_signoffs[-1]) if evaluated_signoffs else None,
            "签认状态": sign_state,
            "签认是否已有效": task_status == "已完成" and all_parts_valid,
            "signoff_valid": task_status == "已完成" and all_parts_valid,
            "负责接手人": primary_responsible,
            "接手依据": primary_basis,
            "blocking": task_blocking,
            "blockers": [b for b in blockers if task_no in b],
        }
        todos.append(todo)

    can_seal = not blockers
    summary = {
        "任务总数": len(tasks),
        "task_total": len(tasks),
        "已完工任务数": completed_tasks,
        "completed_task_total": completed_tasks,
        "应核部位数": required_parts_total,
        "required_part_total": required_parts_total,
        "有效签认部位数": valid_parts_total,
        "valid_part_total": valid_parts_total,
        "欠签部位数": owing_parts_total,
        "owing_part_total": owing_parts_total,
        "存在阻断": not can_seal,
    }
    report = {
        "bridge": bridge,
        "桥梁": bridge_name,
        "can_seal": can_seal,
        "可封存": can_seal,
        "seal_ready": can_seal,
        "summary": summary,
        "汇总": summary,
        "todos": todos,
        "seal_todos": todos,
        "封存待办": todos,
        "blockers": blockers,
        "blocking_reasons": blockers,
        "封存阻断原因": blockers,
        "generated_at": fmt_dt(moment),
    }
    return report


def _signature_summary(signoff: dict[str, Any] | None) -> dict[str, Any] | None:
    if not signoff:
        return None
    return {
        "签认编号": signoff.get("签认编号"),
        "签收人": signoff.get("签收人"),
        "签收身份": signoff.get("签收身份"),
        "签认时间": signoff.get("签认时间"),
        "检查部位": signoff.get("检查部位"),
        "交接编号": signoff.get("交接编号"),
        "受理状态": signoff.get("受理状态", "已受理"),
        "签认有效": signoff.get("签认有效"),
        "有效性说明": signoff.get("有效性说明"),
    }


def seal_guard_message(bridge: dict[str, Any], now: datetime | None = None) -> str | None:
    """桥梁封存动作的领域前置校验；通过返回 None，否则返回拒绝原因。"""
    report = build_bridge_seal_report(str(bridge.get("桥梁名称", "")), now=now)
    if report["can_seal"]:
        return None
    return "封存校验未通过：" + "；".join(report["blockers"]) + "。仍欠有效签字，不能封存档案"
