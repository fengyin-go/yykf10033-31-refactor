"""受理 → 风评交接的回归测试。

覆盖：正常一次受理、风评保存中断、重复送达、复核门禁、恢复视图，
以及既有申请/风评字段不被交接改写。
"""
from __future__ import annotations

import importlib
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import app.seed as seed_mod
import app.store as store_mod


def _fresh():
    importlib.reload(seed_mod)
    importlib.reload(store_mod)
    from app.services import service_for
    from app.services import handover

    handover._DRAFT_WRITE_FAILURES.clear()
    return store_mod.store, service_for, handover


def _reviewable_risks(store, application_id, existing_ids=(8,)):
    """本次受理新产生的可复核风评（既有示例风评按编号排除）。"""
    prefix = f"申请#{application_id}-"
    return [
        row for row in store.rows("risk_assess")
        if str(row.get("关联申请", "")).startswith(prefix)
        and str(row.get("id")) not in {str(i) for i in existing_ids}
        and row.get("status") in ("草稿", "待复核", "已复核")
    ]


def test_normal_acceptance_keeps_fields_and_creates_reviewable_draft():
    store, service_for, handover = _fresh()
    before = dict(store.find("application", 6))
    entry, message = service_for("application").run_action(6, "受理申请", request_id="T-1")

    assert entry is not None and entry["status"] == "受理中"
    assert message == "申请单已受理申请"
    assert entry["申请人"] == before["申请人"]
    assert entry["贷款金额"] == before["贷款金额"]
    assert set(before).issubset(entry.keys())

    risks = _reviewable_risks(store, 6)
    assert len(risks) == 1
    draft = risks[0]
    assert draft["status"] == "草稿"
    assert draft["关联申请"] == "申请#6-王五"
    assert draft["信用评分"] == "自动生成"
    assert draft["备注说明"] == "由申请#6受理自动触发创建"

    receipt = handover.handover_receipt(6)
    assert receipt["可交接"] is True
    assert receipt["风评编号"] == str(draft["id"])
    assert receipt["受理请求号"] == "T-1"
    assert "接续" in handover.snapshot(6, "T-1")["resume_hint"]


def test_interrupted_draft_write_cannot_report_success():
    store, service_for, handover = _fresh()
    app = store.find("application", 4)
    status_before = app["status"]
    handover.fail_next_draft_write("before")

    entry, message = service_for("application").run_action(4, "受理申请", request_id="T-2")
    assert entry is None
    assert app["status"] == status_before
    receipt = handover.handover_receipt(4)
    assert receipt["可交接"] is False
    assert handover.snapshot(4, "T-2")["can_handover"] is False


def test_duplicate_delivery_yields_single_reviewable_draft():
    store, service_for, handover = _fresh()
    svc = service_for("application")
    first, _ = svc.run_action(4, "受理申请", request_id="A")
    count_after_first = len(_reviewable_risks(store, 4))
    second, _ = svc.run_action(4, "受理申请", request_id="A")
    third, _ = svc.run_action(4, "受理申请", request_id="B")

    assert first is not None and second is not None and third is not None
    # 既有示例风评 #4 仍是已复核；本次受理只允许新增一份，重复送达不再新增。
    assert len(_reviewable_risks(store, 4)) == count_after_first
    receipt = handover.handover_receipt(4)
    assert receipt["风评编号"] == str(handover._linked_risk(handover.record_for(4))["id"])
    assert receipt["受理请求号"] == "A"
    assert "B" in handover.received_request_ids(handover.record_for(4))


def test_review_requires_completed_handover_with_linked_risk():
    store, service_for, handover = _fresh()
    app_svc = service_for("application")
    risk_svc = service_for("risk_assess")

    # 未受理交接：原申请#8 的历史草稿不能提交复核
    svc = service_for("application")
    svc.run_action(8, "受理申请", request_id="H-8")
    # 先把交接回退成未完成，模拟草稿已落库但交接未确认
    handover.record_for(8)["状态"] = handover.HANDOVER_PENDING
    blocked, message = risk_svc.run_action(5, "复核评估")
    assert blocked is None and "交接" in message

    app_svc.run_action(6, "受理申请", request_id="R-1")
    linked = handover._linked_risk(handover.record_for(6))
    # 同申请名下的旧风评不能冒名复核，只能凭交接后的编号提交
    wrong, wrong_msg = risk_svc.run_action(8, "复核评估")
    assert wrong is None and "交接风评" in wrong_msg
    ok, _ = risk_svc.run_action(linked["id"], "复核评估")
    assert ok is not None and ok["status"] == "已复核"


def test_interrupted_after_write_recovers_and_never_duplicates_reviewable():
    store, service_for, handover = _fresh()
    svc = service_for("application")
    handover.fail_next_draft_write("after")
    entry, _ = svc.run_action(6, "受理申请", request_id="I-1")
    assert entry is None
    assert handover.handover_receipt(6)["可交接"] is False
    stale = [r for r in _reviewable_risks(store, 6)]
    assert stale == []  # 写了一半的草稿不能算可复核

    # 风控重新打开待办后再次受理：只补一份可复核草稿
    entry, _ = svc.run_action(6, "受理申请", request_id="I-2")
    assert entry is not None
    risks = _reviewable_risks(store, 6)
    assert len(risks) == 1
    receipt = handover.handover_receipt(6)
    assert receipt["可交接"] is True
    assert receipt["风评编号"] == str(risks[0]["id"])


def test_confirmed_values_survive_interruption_from_both_pages():
    store, service_for, handover = _fresh()
    svc = service_for("application")
    risk_svc = service_for("risk_assess")
    svc.run_action(6, "受理申请", request_id="C-1")
    risk_id = handover.handover_receipt(6)["风评编号"]

    # 风评页先确认一次分值（保存成功），再保存下一次时中断
    handover.save_draft_values(risk_id, {"信用评分": "A级-725分"})
    handover.fail_next_draft_write("before")
    try:
        handover.save_draft_values(risk_id, {"信用评分": "B级-600分"})
    except RuntimeError:
        pass  # 草稿写入中断，接口会回执失败
    # 本次中断的保存被撤回，上一次已确认的分值仍在
    assert store.find("risk_assess", int(risk_id))["信用评分"] == "A级-725分"

    # 从申请页恢复：交接仍可交接，凭原凭据核对已确认分值
    from_app = handover.snapshot(6, "C-1")
    assert from_app["verified"] is True
    assert from_app["confirmed"]["信用评分"] == "A级-725分"
    assert from_app["can_handover"] is True
    assert from_app["next_risk_no"] == risk_id

    # 从风评页恢复：同一份已确认内容
    from_risk = handover.snapshot_by_risk(risk_id, "C-1")
    assert from_risk["verified"] is True
    assert from_risk["confirmed"]["信用评分"] == "A级-725分"

    # 恢复后凭原申请编号提交复核，先前确认的分值按原凭据写回
    entry, _ = risk_svc.run_action(int(risk_id), "复核评估")
    assert entry is not None
    assert entry["信用评分"] == "A级-725分"


def test_existing_seed_rows_not_rewritten_by_handover():
    store, service_for, handover = _fresh()
    app_before = dict(store.find("application", 4))
    risk_before = dict(store.find("risk_assess", 4))
    service_for("application").run_action(4, "受理申请", request_id="K-1")

    app_after = store.find("application", 4)
    risk_after = store.find("risk_assess", 4)
    # 已有申请的业务字段与返回结构完全不变（交接另存内部台账）。
    assert app_after == app_before
    assert risk_after == risk_before


def test_draft_save_cannot_touch_status_or_skip_handover():
    store, service_for, handover = _fresh()
    svc = service_for("application")
    svc.run_action(6, "受理申请", request_id="S-1")
    risk_id = handover.handover_receipt(6)["风评编号"]

    # 状态字段不能通过草稿接口改写
    saved = handover.save_draft_values(risk_id, {"status": "已复核", "信用评分": "A级-730分"})
    assert saved is not None and saved["status"] == "草稿"
    assert saved["信用评分"] == "A级-730分"

    # 未完成受理交接的风评不能保存草稿
    handover.record_for(6)["状态"] = handover.HANDOVER_PENDING
    try:
        handover.save_draft_values(risk_id, {"信用评分": "B级-600分"})
        raise AssertionError("应当拒绝保存")
    except RuntimeError as exc:
        assert "交接" in str(exc)
    assert store.find("risk_assess", int(risk_id))["信用评分"] == "A级-730分"
