"""统一资源接口：查询、导出、登记和动作按模块 key 分派到领域服务。"""
from __future__ import annotations

import csv
import io
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

from app.schemas import ActionPayload, ActionResult, EntryPayload, PageResult
from app.services import service_for

router = APIRouter(prefix="/api", tags=["业务资源"])


def require_service(module: str):
    service = service_for(module)
    if service is None:
        raise HTTPException(status_code=404, detail=f"未知业务模块：{module}")
    return service


@router.get("/{module}", response_model=PageResult[dict])
def list_entries(
    module: str,
    request: Request,
    keyword: str | None = Query(default=None),
    status: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=200),
) -> PageResult[dict]:
    service = require_service(module)
    filters = {
        key: value.strip()
        for key, value in request.query_params.items()
        if key in service.LIST_FIELDS and value.strip()
    }
    items, total = service.list_entries(
        filters=filters, keyword=keyword, status=status, page=page, size=size)
    return PageResult(items=items, total=total, page=page, size=size)


@router.get("/{module}/export")
def export_entries(
    module: str,
    request: Request,
    keyword: str | None = Query(default=None),
    status: str | None = Query(default=None),
) -> StreamingResponse:
    service = require_service(module)
    filters = {
        key: value.strip()
        for key, value in request.query_params.items()
        if key in service.LIST_FIELDS and value.strip()
    }
    items, _ = service.list_entries(
        filters=filters, keyword=keyword, status=status, page=1, size=1_000_000)
    output = io.StringIO()
    output.write("\ufeff")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(["id", *service.LIST_FIELDS, "status"])
    for item in items:
        values = [item.get("id"), *(item.get(field, "") for field in service.LIST_FIELDS),
                  item.get("status", "")]
        writer.writerow([
            "'" + str(value) if str(value or "").startswith(("=", "+", "-", "@")) else value
            for value in values
        ])
    return StreamingResponse(
        iter([output.getvalue()]), media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{module}.csv"'},
    )


@router.get("/{module}/{entry_id}", response_model=dict)
def get_entry(module: str, entry_id: int) -> dict[str, Any]:
    service = require_service(module)
    entry = service.get_entry(entry_id)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"{service.ENTITY} {entry_id} 不存在或已归档")
    return entry


@router.post("/{module}", response_model=ActionResult)
def create_entry(module: str, payload: EntryPayload) -> ActionResult:
    service = require_service(module)
    entry, missing = service.create_entry(payload.values)
    if missing:
        return ActionResult(ok=False, message=f"缺少必填字段：{'、'.join(missing)}")
    return ActionResult(ok=True, message=f"{service.ENTITY}已登记", entry=entry)


@router.get("/application/{entry_id}/handover", response_model=dict)
def get_handover(entry_id: int, request_id: str | None = Query(default=None)) -> dict[str, Any]:
    """申请页恢复视图：谁接续、从哪个风评编号继续、已确认填写。"""
    from app.services import handover

    snapshot = handover.snapshot(entry_id, request_id)
    if snapshot is None:
        raise HTTPException(status_code=404, detail=f"申请单 {entry_id} 不存在或已归档")
    return snapshot


@router.get("/risk_assess/{entry_id}/handover", response_model=dict)
def get_risk_handover(entry_id: int, request_id: str | None = Query(default=None)) -> dict[str, Any]:
    """风评页恢复视图：凭风评编号找回原申请、交接凭据和已确认填写。"""
    from app.services import handover

    snapshot = handover.snapshot_by_risk(entry_id, request_id)
    if snapshot is None:
        raise HTTPException(status_code=404, detail=f"评估单 {entry_id} 没有可恢复的受理交接")
    return snapshot


@router.post("/{module}/{entry_id}/actions", response_model=ActionResult)
def run_action(module: str, entry_id: int, payload: ActionPayload) -> ActionResult:
    service = require_service(module)
    if module == "application":
        from app.services import handover

        try:
            entry, message = service.run_action(
                entry_id, payload.action.strip(), request_id=payload.request_id)
        except Exception:  # 风评草稿落库失败：明确回执，页面据此提示重试
            return ActionResult(
                ok=False,
                message="申请受理未完成：风评草稿写入失败，请重试",
                entry=service.get_entry(entry_id),
                handover=handover.handover_receipt(entry_id),
            )
        return ActionResult(
            ok=entry is not None,
            message=message,
            entry=entry,
            handover=handover.handover_receipt(entry_id),
        )
    entry, message = service.run_action(entry_id, payload.action.strip())
    return ActionResult(ok=entry is not None, message=message, entry=entry)


@router.post("/risk_assess/{entry_id}/draft", response_model=ActionResult)
def save_risk_draft(entry_id: int, payload: EntryPayload) -> ActionResult:
    """保存风评草稿：已确认内容按原申请编号留档，中断后可核对恢复。"""
    from app.services import handover

    risk = handover.save_draft_values(entry_id, payload.values)
    if risk is None:
        return ActionResult(ok=False, message=f"评估单 {entry_id} 不存在或已归档")
    return ActionResult(ok=True, message="评估单草稿已保存", entry=risk)
