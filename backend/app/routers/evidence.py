"""验签证据归档接口：导出证据包、补入更正、恢复交付、审计签收与依据回查。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import StreamingResponse

from app.schemas import EvidenceCorrectionPayload, EvidenceExportPayload, EvidenceSignPayload
from app.services import evidence

router = APIRouter(prefix="/api/evidence", tags=["验签证据归档"])


def _fail(error: evidence.EvidenceError) -> None:
    raise HTTPException(status_code=error.status_code, detail=error.message)


def _download(filename: str, content: bytes) -> StreamingResponse:
    return StreamingResponse(
        iter([content]), media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/eligible")
def eligible_results() -> dict[str, Any]:
    """可选作确认依据的签名结果（经办人从这里挑选 R1、R2 等结果）。"""
    return {"items": evidence.eligible_results()}


@router.get("")
def list_archives(
    status: str | None = Query(default=None),
    keyword: str | None = Query(default=None),
) -> dict[str, Any]:
    return {"items": evidence.list_archives(status=status, keyword=keyword)}


@router.get("/deliveries")
def list_deliveries() -> dict[str, Any]:
    """交付待办：签收结果回写到这里。"""
    return {"items": evidence.list_deliveries()}


@router.get("/by-manifest/{manifest_no}")
def get_by_manifest(manifest_no: str) -> dict[str, Any]:
    try:
        return evidence.get_by_manifest(manifest_no)
    except evidence.EvidenceError as error:
        _fail(error)


@router.get("/audits/{audit_no}/basis")
def audit_basis(audit_no: str) -> dict[str, Any]:
    """按审计号（含旧审计号）回查办理依据、原 R2 依据与旧清册编号。"""
    try:
        return evidence.audit_basis(audit_no)
    except evidence.EvidenceError as error:
        _fail(error)


@router.get("/audits/{audit_no}/file")
def audit_file(audit_no: str) -> StreamingResponse:
    try:
        filename, content = evidence.audit_file(audit_no)
    except evidence.EvidenceError as error:
        _fail(error)
    return _download(filename, content)


@router.post("/export")
def export_evidence(payload: EvidenceExportPayload) -> dict[str, Any]:
    try:
        return evidence.create_archive(
            payload.result_ids,
            audit_no=payload.audit_no,
            interrupt_after=payload.interrupt_after,
            seal=payload.seal,
        )
    except evidence.EvidenceError as error:
        _fail(error)


@router.post("/{delivery_no}/seal")
def seal(delivery_no: str) -> dict[str, Any]:
    try:
        return evidence.seal_archive(delivery_no)
    except evidence.EvidenceError as error:
        _fail(error)


@router.post("/{delivery_no}/restore")
def restore(delivery_no: str, payload: EvidenceCorrectionPayload | None = None) -> dict[str, Any]:
    try:
        return evidence.restore_archive(
            delivery_no, payload.result_ids if payload else None)
    except evidence.EvidenceError as error:
        _fail(error)


@router.post("/{delivery_no}/corrections")
def add_correction(delivery_no: str, payload: EvidenceCorrectionPayload) -> dict[str, Any]:
    try:
        return evidence.add_correction(
            delivery_no,
            result_id=int(payload.result_id),
            field=payload.field,
            new_value=payload.new_value,
            disposition=payload.disposition,
            confirmed=payload.confirmed,
        )
    except evidence.EvidenceError as error:
        _fail(error)


@router.post("/{delivery_no}/sign-off")
def sign_off(delivery_no: str, payload: EvidenceSignPayload) -> dict[str, Any]:
    try:
        return evidence.sign_off(delivery_no, payload.audit_no)
    except evidence.EvidenceError as error:
        _fail(error)


@router.get("/{delivery_no}")
def get_archive(
    delivery_no: str,
    manifest_no: str | None = Query(default=None),
) -> dict[str, Any]:
    try:
        return evidence.get_archive(delivery_no, manifest_no)
    except evidence.EvidenceError as error:
        _fail(error)


@router.get("/{delivery_no}/download")
def download(
    delivery_no: str,
    manifest_no: str | None = Query(default=None),
) -> StreamingResponse:
    try:
        filename, content = evidence.download(delivery_no, manifest_no)
    except evidence.EvidenceError as error:
        _fail(error)
    return _download(filename, content)
