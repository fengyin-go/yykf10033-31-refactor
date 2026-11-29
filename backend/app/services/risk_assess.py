"""风险评估领域服务：受理交接完成后复核，复核通过自动触发审批流程创建。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services import handover


class RiskAssessService(BaseModuleService):
    MODULE = "risk_assess"
    ENTITY = "评估单"
    OPERATION_TERM = "复核评估"
    LIST_FIELDS = ["关联申请", "信用评分", "收入负债比", "抵押物估值", "评估结论", "评估人员", "评估日期", "备注说明"]
    REQUIRED_FIELDS = ["关联申请", "信用评分", "收入负债比"]
    STATUS_ORDER = ["草稿", "待复核", "已复核", "已退回"]
    ACTION_RULES = {"复核评估": "已复核", "退回重评": "草稿", "上报审批": "已复核"}
    NEGATIVE_ACTIONS = []

    def run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        entry = self.get_entry(entry_id)
        if entry is not None and action in ("复核评估", "上报审批"):
            blocked = self._check_handover(entry)
            if blocked:
                return None, blocked
            self._apply_confirmed_values(entry)
        result = super().run_action(entry_id, action)
        entry, _msg = result
        if entry is not None and action in ("复核评估", "上报审批") and entry.get("status") == "已复核":
            from app.services.data_flow import run_flow_for_action
            run_flow_for_action(self.MODULE, entry_id, entry.get("status", ""))
        return result

    @staticmethod
    def _check_handover(risk: dict[str, Any]) -> str | None:
        """完成交接才可凭原申请编号提交复核。

        只有经本次受理交接产生的风评才受此约束；历史样例风评没有交接台账，
        保持原有行为。中断恢复时草稿已落库但交接未确认的，同样不能提交复核。
        """
        application_id = _application_of(risk)
        if application_id is None:
            return None
        record = handover.record_for(application_id)
        if record is None:
            return None
        if record.get("状态") != handover.HANDOVER_COMPLETED:
            return f"申请#{application_id}尚未完成受理交接，不能提交复核"
        if str(record.get("风评编号", "")) != str(risk.get("id", "")):
            return (
                f"评估单应凭原申请#{application_id}的交接风评 "
                f"{record.get('风评编号', '')} 提交复核"
            )
        return None

    @staticmethod
    def _apply_confirmed_values(risk: dict[str, Any]) -> None:
        """恢复时把先前已确认的评分按原凭据写回（只补空值，不覆盖手填）。"""
        application_id = _application_of(risk)
        if application_id is None:
            return
        confirmed = handover.confirmed_values(application_id)
        for field, value in confirmed.items():
            if str(risk.get(field, "")).strip() in ("", "自动生成", "待评估"):
                risk[field] = value


def _application_of(risk: dict[str, Any]) -> int | None:
    """从风评的“关联申请”解析原申请编号；解析不到视为独立样例。"""
    linked = str(risk.get("关联申请", ""))
    if linked.startswith("申请#"):
        head = linked.split("-", 1)[0].removeprefix("申请#")
        if head.isdigit():
            return int(head)
    return None
