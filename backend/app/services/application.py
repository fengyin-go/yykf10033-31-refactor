"""贷款申请领域服务：支持受理申请后自动触发风险评估创建。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services import handover


class ApplicationService(BaseModuleService):
    MODULE = "application"
    ENTITY = "申请单"
    OPERATION_TERM = "受理申请"
    LIST_FIELDS = ["申请人", "身份证号", "贷款金额", "贷款期限", "贷款用途", "申请渠道", "申请日期", "备注说明"]
    REQUIRED_FIELDS = ["申请人", "身份证号", "贷款金额"]
    STATUS_ORDER = ["草稿", "待受理", "受理中", "已结清"]
    ACTION_RULES = {"受理申请": "受理中", "退回补充": "草稿", "标记结清": "已结清"}
    NEGATIVE_ACTIONS = []

    def run_action(
        self, entry_id: int, action: str, request_id: str | None = None
    ) -> tuple[dict[str, Any] | None, str]:
        if action != "受理申请":
            return super().run_action(entry_id, action)

        entry = self.get_entry(entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        target = self.ACTION_RULES[action]
        before = (entry.get("status"), entry.get("pending"), entry.get("abnormal"))
        entry["status"] = target
        entry["pending"] = target != self.STATUS_ORDER[-1]
        entry["abnormal"] = False

        from app.services.data_flow import flow_01_apply_to_risk_assess
        try:
            risk = flow_01_apply_to_risk_assess(entry_id, request_id)
        except Exception:
            # 草稿没写完：申请不进入受理中，避免出现“可交接但没有可复核风评”。
            entry["status"], entry["pending"], entry["abnormal"] = before
            handover.record_failure(entry_id)
            return None, "申请受理未完成：风评草稿写入失败，请重试"
        if risk is None:
            entry["status"], entry["pending"], entry["abnormal"] = before
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        return entry, f"{self.ENTITY}已{action}"
