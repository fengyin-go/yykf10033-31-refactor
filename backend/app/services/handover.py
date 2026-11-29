"""申请受理 → 风评草稿的交接确认（共享责任）。

贷款申请受理与风险评估两条链路共用这一份交接判断，避免两边各写一套：

* ``begin_acceptance``  受理一开始先占住这笔业务：登记受理请求号、受理人和
  预分配的风评编号。同一申请随后再来受理请求（重试或重复送达）沿用同一条
  交接记录，因此不会写出第二份可复核风评。
* ``complete_handover`` 只有风评草稿真正落库、且状态可复核时，才把交接标记为
  “已交接”，并把风评编号回写到申请侧的恢复视图。未确认的交接不算受理成功。
* ``snapshot`` / ``snapshot_by_risk`` 供申请页和风评页在中断后恢复：凭受理
  请求号核对凭据，取回谁接续、从哪个风评编号继续填写，以及已经确认的填写内容。

交接记录放在 ``Store.handovers`` 这张内部台账里，不往申请或风评行上添字段，
已有记录的单号、字段和接口返回都保持原样。
"""
from __future__ import annotations

import datetime as _dt
import uuid
from typing import Any

import app.store as _store_mod

# 交接状态：受理请求已登记、风评草稿尚未落库 / 风评草稿可复核、交接完成
HANDOVER_PENDING = "受理中·待交接"
HANDOVER_COMPLETED = "已交接"
HANDOVER_FAILED = "受理失败·可重试"

# 风评处于这些状态时，才算“能够实际复核”的对应风评。
REVIEWABLE_STATUSES = ("草稿", "待复核", "已复核")


def _store():
    """获取当前数据仓库实例（支持 importlib.reload 后动态获取最新 store）。"""
    return _store_mod.store


def _today() -> str:
    return _dt.date.today().isoformat()


def new_request_id() -> str:
    """生成一次受理请求的凭据编号。"""
    return f"ACPT-{uuid.uuid4().hex[:12].upper()}"


def _ledger() -> dict[int, dict[str, Any]]:
    ledger = getattr(_store(), "handovers", None)
    if ledger is None:
        ledger = {}
        _store().handovers = ledger
    return ledger


def _record(application_id: int) -> dict[str, Any] | None:
    return _ledger().get(int(application_id))


def _linked_risk(record: dict[str, Any] | None) -> dict[str, Any] | None:
    """交接记录指向、且确实是本次受理写出的风评（不会被同号旧记录冒名顶替）。

    预分配编号可能正好撞上仓库里已有的旧记录，所以必须同时核对记录 ID
    和申请编号；``_草稿ID`` 是真正落库后回填的记录 ID。
    """
    if not record:
        return None
    record_id = record.get("_草稿ID") or record.get("_预分配") or record.get("风评编号")
    if record_id in (None, ""):
        return None
    try:
        risk = _store().find("risk_assess", int(record_id))
    except (TypeError, ValueError):
        return None
    if risk is None:
        return None
    if _application_of(risk) != int(record.get("申请编号", -1)):
        return None
    return risk


def _mark_written(record: dict[str, Any], risk: dict[str, Any]) -> None:
    record["_草稿ID"] = str(risk.get("id", ""))


def _expire_stale_draft(record: dict[str, Any]) -> None:
    """落库后未确认的草稿不算“可复核风评”，清成已退回，避免重复可复核单。"""
    stale = _linked_risk(record)
    if stale is not None and str(stale.get("status", "")) in REVIEWABLE_STATUSES:
        stale["status"] = "已退回"
        stale["pending"] = False
        stale["abnormal"] = True
        stale["备注说明"] = f"{stale.get('备注说明', '')}（保存中断，待重新受理）".strip()
        stale.pop("_待确认", None)
    record.pop("_草稿ID", None)


def _discard_unconfirmed(record: dict[str, Any]) -> None:
    """草稿落库后中断：立即作废，不能留在待办里显示为可复核。"""
    _expire_stale_draft(record)
    record.pop("_预分配", None)


def _reviewable(risk: dict[str, Any] | None) -> bool:
    return risk is not None and str(risk.get("status", "")) in REVIEWABLE_STATUSES


# ---------------------------------------------------------------------------
# 受理侧：开始受理、确认交接
# ---------------------------------------------------------------------------
def begin_acceptance(application_id: int, request_id: str | None = None) -> dict[str, Any]:
    """登记（或续用）一笔受理的交接记录，返回该记录。

    同一申请已有未完成的交接时沿用原风评编号；已完成的交接直接复用，不重复建单。
    ``request_id`` 为本次受理请求的凭据，缺省时生成新凭据。
    """
    application_id = int(application_id)
    ledger = _ledger()
    record = ledger.get(application_id)
    request_id = (request_id or "").strip() or new_request_id()
    if record is None:
        record = {
            "申请编号": application_id,
            "状态": HANDOVER_PENDING,
            "受理请求号": request_id,
            "受理人": "风控专员·受理岗",
            "受理时间": _today(),
            "确认时间": "",
            "风评编号": "",
            "受理记录": [],
            "_预分配": None,
        }
        ledger[application_id] = record
    record.setdefault("受理记录", []).append({
        "受理请求号": request_id,
        "受理时间": _today(),
        "结果": "已接收",
    })
    return record


def complete_handover(
    application_id: int,
    request_id: str | None,
    writer: Any,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None, dict[str, Any]]:
    """落库风评草稿并确认交接，返回 (申请, 风评, 交接记录)。

    ``writer`` 负责真正把草稿写进仓库，入参是本次预分配的风评编号（字符串）。
    写失败会抛出；交接保持“待交接/可重试”，不会显示成已交接。
    """
    application_id = int(application_id)
    app = _store().find("application", application_id)
    if app is None:
        return None, None, {}
    record = begin_acceptance(application_id, request_id)
    previous_state = record.get("状态")
    previous_linked = _linked_risk(record)

    risk = _confirmed_draft(record)
    if risk is None:
        # 上一次写到一半留下的未确认草稿不算可复核风评，先作废再重写。
        _expire_stale_draft(record)
        risk_id = _next_risk_id(record)
        last_no = int(record.get("风评编号") or 0)
        if str(record.get("风评编号", "")).isdigit() and last_no >= risk_id:
            risk_id = last_no + 1
            record["_预分配"] = risk_id
        record["风评编号"] = str(risk_id)
        try:
            raise_draft_write_failure("before")
            risk = writer(str(risk_id))
            _mark_written(record, risk)
            raise_draft_write_failure("after")
        except Exception:
            # 已完成的交接不因后续重试失败被降级。
            keep_completed = previous_state == HANDOVER_COMPLETED and _reviewable(previous_linked)
            if keep_completed and previous_linked is not None:
                record["状态"] = HANDOVER_COMPLETED
                record["风评编号"] = str(previous_linked.get("id", ""))
                record["_草稿ID"] = str(previous_linked.get("id", ""))
            else:
                record["状态"] = HANDOVER_FAILED
                # 写了一半的草稿立即作废，风控重新打开待办时不会再看到可复核单。
                _discard_unconfirmed(record)
            raise
    if not _reviewable(risk):
        record["状态"] = HANDOVER_FAILED
        raise RuntimeError(
            f"申请#{application_id}的风评#{record.get('风评编号')}不处于可复核状态")

    record["状态"] = HANDOVER_COMPLETED
    record["风评编号"] = str(risk.get("id", record.get("风评编号")))
    record["_草稿ID"] = str(risk.get("id", ""))
    record.pop("_预分配", None)
    record["确认时间"] = _today()
    return app, risk, record


def _confirmed_draft(record: dict[str, Any]) -> dict[str, Any] | None:
    """只有已确认交接的草稿才能被重复受理复用。"""
    if record.get("状态") != HANDOVER_COMPLETED:
        return None
    return _linked_risk(record)


def _next_risk_id(record: dict[str, Any]) -> int:
    """预分配本次受理的风评编号；被别的交接占用时才顺延。"""
    if record.get("_预分配") is None:
        occupied = {int(row.get("id", 0)) for row in _store().rows("risk_assess")}
        for other_id, other in _ledger().items():
            if other_id == record.get("申请编号"):
                continue
            other_no = str(other.get("风评编号") or "")
            if other_no.isdigit():
                occupied.add(int(other_no))
        highest = max(occupied, default=0)
        record["_预分配"] = highest + 1
    return int(record["_预分配"])


def record_failure(application_id: int) -> None:
    """草稿写失败后把交接标成可重试；预分配的风评编号保留。"""
    record = _record(application_id)
    if record is not None:
        record["状态"] = HANDOVER_FAILED


# ---------------------------------------------------------------------------
# 恢复视图：申请页、风评页各自取回同一份交接与已确认内容
# ---------------------------------------------------------------------------
def _application_risks(application_id: int) -> list[dict[str, Any]]:
    """该申请关联的风评：交接记录指向的 + 原有关联申请前缀命中的。"""
    record = _record(application_id)
    risks: list[dict[str, Any]] = []
    linked = _linked_risk(record)
    if linked is not None:
        risks.append(linked)
    prefix = f"申请#{application_id}-"
    for row in _store().rows("risk_assess"):
        if row in risks:
            continue
        if str(row.get("关联申请", "")).startswith(prefix):
            risks.append(row)
    return risks


def received_request_ids(record: dict[str, Any] | None) -> list[str]:
    """这笔受理已经接收过的所有请求号（重复送达也记录在案）。"""
    if not record:
        return []
    ids = [str(record.get("受理请求号", ""))]
    for item in record.get("受理记录", []):
        ids.append(str(item.get("受理请求号", "")))
    return [request_id for request_id in dict.fromkeys(ids) if request_id]


def _view(application_id: int, repo: dict[str, Any], request_id: str | None) -> dict[str, Any]:
    app = _store().find("application", application_id)
    record = _record(application_id)
    risks = _application_risks(application_id)
    linked = _linked_risk(record)
    risk = linked or (risks[0] if risks else None)
    verified: bool | None = None
    if request_id:
        verified = str(request_id) in received_request_ids(record)
    completed = bool(
        record and record.get("状态") == HANDOVER_COMPLETED and _reviewable(linked)
    )
    risk_no = str((linked or risk or {}).get("id", (record or {}).get("风评编号", "")))
    confirmed = confirmed_values(application_id)
    return {
        "application": app,
        "handover": record,
        "risk": risk,
        "risks": risks,
        "work_items": work_items(application_id),
        "confirmed": confirmed,
        "verified": verified,
        "can_handover": completed,
        "next_risk_no": risk_no if completed else "",
        "resume_hint": (
            f"由{record.get('受理人', '')}接续，从风评编号{risk_no}继续之前的填写"
            if record and risk_no else ""
        ),
        **repo,
    }


def snapshot(application_id: int, request_id: str | None = None) -> dict[str, Any] | None:
    """申请页恢复视图；申请不存在返回 None。"""
    if _store().find("application", int(application_id)) is None:
        return None
    return _view(int(application_id), {}, request_id)


def snapshot_by_risk(risk_no: int | str, request_id: str | None = None) -> dict[str, Any] | None:
    """风评页恢复视图：凭风评编号（记录 id）找回原申请和交接。"""
    risk = None
    for record in _ledger().values():
        if str(record.get("风评编号")) == str(risk_no):
            risk = _linked_risk(record)
            break
    if risk is None and str(risk_no).isdigit():
        risk = _store().find("risk_assess", int(risk_no))
    if risk is None:
        return None
    application_id = _application_of(risk)
    if application_id is None:
        return None
    return _view(application_id, {}, request_id)


def _application_of(risk: dict[str, Any]) -> int | None:
    """从风评的“关联申请”解析原申请编号（既有字段，无需新增列）。"""
    linked = str(risk.get("关联申请", ""))
    if linked.startswith("申请#"):
        head = linked.split("-", 1)[0].removeprefix("申请#")
        if head.isdigit():
            return int(head)
    return None


# ---------------------------------------------------------------------------
# 故障注入：模拟“保存风评时中断”，供恢复流程验证
# ---------------------------------------------------------------------------
_DRAFT_WRITE_FAILURES: list[str] = []


def fail_next_draft_write(when: str = "before") -> None:
    """让下一次草稿写入在 ``before``（落库前）或 ``after``（落库未确认）中断。"""
    _DRAFT_WRITE_FAILURES.append(when)


def raise_draft_write_failure(stage: str) -> None:
    if stage in _DRAFT_WRITE_FAILURES:
        _DRAFT_WRITE_FAILURES.remove(stage)
        raise RuntimeError(f"风评草稿保存中断（{stage}）")


def record_for(application_id: int) -> dict[str, Any] | None:
    """对外的交接记录读取（含未完成），供复核校验判断是否已完成交接。"""
    return _record(application_id)


def handover_receipt(application_id: int) -> dict[str, Any] | None:
    """接口回执里的交接摘要：谁接续、从哪个编号继续、是否可交接。"""
    record = _record(application_id)
    if record is None:
        return None
    linked = _linked_risk(record)
    complete = record.get("状态") == HANDOVER_COMPLETED and _reviewable(linked)
    risk_no = str((linked or {}).get("id", record.get("风评编号", "")))
    return {
        "状态": record.get("状态"),
        "受理请求号": record.get("受理请求号"),
        "受理人": record.get("受理人"),
        "风评编号": risk_no if complete or linked else "",
        "申请编号": record.get("申请编号"),
        "可交接": complete,
        "确认时间": record.get("确认时间", ""),
    }


# ---------------------------------------------------------------------------
# 风评草稿的已确认填写内容：与草稿分开存放，中断也不会丢
# ---------------------------------------------------------------------------
def save_confirmed_values(application_id: int, values: dict[str, Any]) -> dict[str, Any]:
    """记录风评页已经确认的填写内容（按原申请编号归档）。

    草稿保存成功的同时归档一份；中断恢复时凭原申请编号/受理请求号核对。
    """
    record = _ledger().get(int(application_id))
    if record is None:
        return {}
    confirmed = record.setdefault("已确认填写", {})
    for field, value in values.items():
        if str(value).strip():
            confirmed[field] = value
    return dict(confirmed)


def confirmed_values(application_id: int) -> dict[str, Any]:
    """取回先前已确认的填写内容，供中断恢复后按原凭据核对。"""
    record = _ledger().get(int(application_id))
    if record is None:
        return {}
    return dict(record.get("已确认填写", {}))


# 风评页可直接保存的业务字段；status/pending 等状态字段只能由动作流转。
DRAFT_FIELDS = ("信用评分", "收入负债比", "抵押物估值", "评估结论", "评估人员", "备注说明")


def save_draft_values(risk_id: int | str, values: dict[str, Any]) -> dict[str, Any] | None:
    """风评页保存草稿：只写用户明确提交的字段，不覆盖未提交的内容。

    草稿写成功后才按原申请编号归档为“已确认填写”；保存中断则撤回本次
    写入，此前确认过的值不受影响，恢复时仍可核对。
    """
    if not str(risk_id).isdigit():
        return None
    risk = _store().find("risk_assess", int(risk_id))
    if risk is None:
        return None
    values = {field: value for field, value in values.items() if field in DRAFT_FIELDS}
    application_id = _application_of(risk)
    if application_id is not None:
        record = _record(application_id)
        if record is not None and record.get("状态") != HANDOVER_COMPLETED:
            raise RuntimeError(f"申请#{application_id}尚未完成受理交接，不能保存该风评草稿")
    original = {field: risk.get(field) for field in values}
    try:
        raise_draft_write_failure("before")
        for field, value in values.items():
            if value is not None:
                risk[field] = value
        raise_draft_write_failure("after")
    except Exception:
        # 这次保存没有落成：撤回本次写到的字段，已确认内容保持上一次的值，
        # 恢复时仍能按原凭据核对。
        for field, value in original.items():
            risk[field] = value
        raise
    if application_id is not None:
        save_confirmed_values(application_id, values)
    return risk


def work_items(application_id: int) -> list[dict[str, Any]]:
    """风评待办视图：本次受理交接出来的风评排在最前。"""
    record = _record(application_id)
    linked = _linked_risk(record)
    items = []
    for risk in _application_risks(application_id):
        items.append({
            "风评编号": str(risk.get("id", "")),
            "状态": risk.get("status"),
            "待复核": str(risk.get("id", "")) == str((record or {}).get("风评编号", "")),
            "交接状态": (record or {}).get("状态") if risk is linked else "",
            "可复核": _reviewable(risk) and risk is linked,
        })
    if linked is not None:
        items.sort(key=lambda item: item["风评编号"] != str(linked.get("id", "")))
    return items
