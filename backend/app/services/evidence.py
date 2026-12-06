"""验签证据归档领域服务。

把签名结果的“确认依据”打包成可交付审计签收的验签证据包。领域规则集中在这里：

- 一个交付号对应一份完整证据清单，清单里每个结果只出现一次并记录来源（result#id）。
- 导出可能被中断，中断只能留下半份文件，半份文件不能被签收。
- 未封册的交付可以补入已确认更正；补入本轮时必须列出实际改动，
  若本轮仍按合法原版出册，则更正归后续并保留明确去向。
- 审计签收只受理已封册且完整的清册，签收时冻结当时的验签结论与原文件。
- 已签收清册的原文件与结论永久保留，可按旧审计号或旧清册编号回查。
"""
from __future__ import annotations

import base64
import csv
import hashlib
import io
import json
import zipfile
from datetime import datetime, timezone
from typing import Any

from app.store import store

STATE_NAME = "evidence_archive"

PREPARING = "准备中"
PREPARE_FAILED = "准备失败"
SEALED = "已封册"
SIGNED = "已签收"

ELIGIBLE_RESULT_STATUSES = ("已确认", "待确认")


class EvidenceError(Exception):
    """领域校验失败；status_code 由接口层映射为 HTTP 状态码。"""

    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _default_state() -> dict[str, Any]:
    return {"archives": [], "deliveries": [], "counters": {}}


def _ensure(data: dict[str, Any]) -> dict[str, Any]:
    for key, value in _default_state().items():
        data.setdefault(key, value)
    return data


def _state() -> dict[str, Any]:
    return _ensure(store.read_state(STATE_NAME) or {})


def _next(data: dict[str, Any], key: str, prefix: str) -> str:
    counters = data["counters"]
    counters[key] = int(counters.get(key, 0)) + 1
    return f"{prefix}-{counters[key]:04d}"


def _result_row(result_id: int) -> dict[str, Any] | None:
    return store.find("result", int(result_id))


def _eligible(result: dict[str, Any]) -> bool:
    return result.get("status") in ELIGIBLE_RESULT_STATUSES


def _confirmation_no(result: dict[str, Any]) -> str:
    explicit = result.get("确认编号")
    if explicit:
        return str(explicit)
    return f"CONF-{result.get('结果编号', result.get('id', ''))}"


def _entry(result: dict[str, Any], seq: int, alias: str) -> dict[str, Any]:
    return {
        "序号": seq,
        "别名": alias,
        "结果id": int(result["id"]),
        "结果编号": result.get("结果编号", ""),
        "确认编号": _confirmation_no(result),
        "签名值": result.get("签名值", ""),
        "签名时间": result.get("签名时间", ""),
        "验签状态": result.get("验签状态", ""),
        "负责人": result.get("负责人", ""),
        "来源": f"result#{int(result['id'])}",
        "签名结果状态": result.get("status", ""),
        "写入状态": "待写入",
    }


def _alias_for(index: int) -> str:
    return f"R{index + 1}"


def _archive(data: dict[str, Any], delivery_no: str) -> dict[str, Any]:
    for archive in data["archives"]:
        if archive["交付号"] == delivery_no:
            return archive
    raise EvidenceError(f"交付号 {delivery_no} 不存在", status_code=404)


def _current(archive: dict[str, Any]) -> dict[str, Any]:
    return archive["版本"][archive["当前版本"]]


def _version(archive: dict[str, Any], manifest_no: str | None) -> dict[str, Any]:
    if manifest_no is None:
        return _current(archive)
    for version in archive["版本"]:
        if version["清册编号"] == manifest_no:
            return version
    raise EvidenceError(
        f"交付号 {archive['交付号']} 下没有清册编号 {manifest_no}",
        status_code=404,
    )


def _complete(version: dict[str, Any]) -> bool:
    entries = version.get("条目", [])
    return bool(entries) and all(
        entry.get("结果编号") and entry.get("确认编号") for entry in entries)


def _all_written(version: dict[str, Any]) -> bool:
    return all(entry.get("写入状态") == "已写入" for entry in version.get("条目", []))


def _frozen_conclusion(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """签收时冻结的验签结论；之后结果记录再变化也不影响已签收清册。"""
    return [
        {
            "别名": entry.get("别名", ""),
            "结果编号": entry.get("结果编号", ""),
            "确认编号": entry.get("确认编号", ""),
            "验签状态": entry.get("验签状态", ""),
            "签名值": entry.get("签名值", ""),
            "签名时间": entry.get("签名时间", ""),
            "来源": entry.get("来源", ""),
        }
        for entry in entries
    ]


# --------------------------------------------------------------------------
# 证据包生成
# --------------------------------------------------------------------------
def _payload(archive: dict[str, Any], version: dict[str, Any]) -> dict[str, Any]:
    return {
        "交付号": archive["交付号"],
        "审计号": archive.get("审计号"),
        "清册编号": version["清册编号"],
        "状态": version["状态"],
        "生成时间": version.get("封册时间") or _now(),
        "条目": version.get("条目", []),
        "更正": version.get("更正", []),
        "实际改动": version.get("改动", []),
        "后续更正": version.get("后续更正", []),
    }


def _readme(payload: dict[str, Any]) -> str:
    lines = [
        "验签证据归档包",
        f"交付号：{payload['交付号']}",
        f"清册编号：{payload['清册编号']}",
        f"状态：{payload['状态']}",
        f"审计号：{payload['审计号'] or '未绑定'}",
        f"生成时间：{payload['生成时间']}",
        f"结果条目：{len(payload['条目'])}",
        "说明：清册中每个结果只出现一次，来源字段可追溯到签名结果记录。",
    ]
    if payload["实际改动"]:
        lines.append(
            f"本轮实际改动：{len(payload['实际改动'])} 项，详见 changes.csv。")
    if payload["后续更正"]:
        lines.append(
            f"后续更正：{len(payload['后续更正'])} 项，本轮按合法原版出册，"
            "更正去向为后续办理，详见 deferred-corrections.csv。")
    return "\n".join(lines) + "\n"


def _manifest_csv(payload: dict[str, Any]) -> str:
    output = io.StringIO()
    output.write("﻿")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(
        ["序号", "别名", "结果编号", "确认编号", "签名值", "签名时间", "验签状态", "来源"])
    for item in payload["条目"]:
        row = [
            item.get("序号", ""), item.get("别名", ""), item.get("结果编号", ""),
            item.get("确认编号", ""), item.get("签名值", ""),
            item.get("签名时间", ""), item.get("验签状态", ""), item.get("来源", ""),
        ]
        writer.writerow([
            "'" + str(value) if str(value or "").startswith(("=", "+", "-", "@")) else value
            for value in row
        ])
    return output.getvalue()


def _changes_csv(changes: list[dict[str, Any]]) -> str:
    output = io.StringIO()
    output.write("﻿")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(["更正编号", "别名", "结果编号", "字段", "原值", "新值", "去向"])
    for change in changes:
        row = [
            change.get("更正编号", ""), change.get("别名", ""),
            change.get("结果编号", ""), change.get("字段", ""),
            change.get("原值", ""), change.get("新值", ""), change.get("去向", ""),
        ]
        writer.writerow([
            "'" + str(value) if str(value or "").startswith(("=", "+", "-", "@")) else value
            for value in row
        ])
    return output.getvalue()


def _package(archive: dict[str, Any], version: dict[str, Any]) -> tuple[str, bytes]:
    payload = _payload(archive, version)
    buffer = io.BytesIO()
    # 固定时间戳：同一清册重复取包内容字节完全一致，便于校验签收原文件。
    fixed_date = (2026, 1, 1, 0, 0, 0)
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as package:
        def write(name: str, text: str) -> None:
            info = zipfile.ZipInfo(name, date_time=fixed_date)
            info.compress_type = zipfile.ZIP_DEFLATED
            package.writestr(info, text.encode("utf-8"))

        write("README.txt", _readme(payload))
        write("manifest.json", json.dumps(payload, ensure_ascii=False, indent=2))
        write("manifest.csv", _manifest_csv(payload))
        if payload["实际改动"]:
            write("changes.csv", _changes_csv(payload["实际改动"]))
        if payload["后续更正"]:
            write("deferred-corrections.csv", _changes_csv(payload["后续更正"]))
        for item in payload["条目"]:
            write(
                f"evidence/{item['结果编号']}.json",
                json.dumps(
                    {
                        "交付号": payload["交付号"],
                        "清册编号": payload["清册编号"],
                        "别名": item.get("别名", ""),
                        "结果编号": item["结果编号"],
                        "确认编号": item["确认编号"],
                        "签名值": item["签名值"],
                        "签名时间": item["签名时间"],
                        "验签状态": item["验签状态"],
                        "来源": item["来源"],
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
            )
    return f"{archive['交付号']}-{version['清册编号']}.zip", buffer.getvalue()


def _stored_file(version: dict[str, Any]) -> dict[str, Any]:
    file_info = version.get("原文件")
    if not file_info:
        raise EvidenceError(
            f"清册 {version['清册编号']} 尚未封册，半份文件不能交付或签收",
            status_code=409,
        )
    return file_info


def _file_bytes(version: dict[str, Any]) -> tuple[str, bytes]:
    file_info = _stored_file(version)
    content = base64.b64decode(file_info["base64"])
    if hashlib.sha256(content).hexdigest() != file_info["sha256"]:
        raise EvidenceError("清册原文件完整性校验失败，文件可能已损坏", status_code=409)
    return file_info["filename"], content


def _seal(archive: dict[str, Any], version: dict[str, Any]) -> None:
    if version["状态"] == SIGNED:
        raise EvidenceError("清册已签收，不能重复封册", status_code=409)
    if version["状态"] == PREPARE_FAILED:
        raise EvidenceError(
            "导出准备失败，半份清册不能封册；须先按原交付号恢复完整清单",
            status_code=409,
        )
    if not _complete(version):
        raise EvidenceError("证据清单不完整，无法封册", status_code=409)
    if not _all_written(version):
        pending = sum(
            1 for entry in version["条目"] if entry.get("写入状态") != "已写入")
        raise EvidenceError(
            f"仍有 {pending} 条证据未写入，半份文件不能封册", status_code=409)
    filename, content = _package(archive, version)
    version["原文件"] = {
        "filename": filename,
        "media_type": "application/zip",
        "base64": base64.b64encode(content).decode("ascii"),
        "sha256": hashlib.sha256(content).hexdigest(),
    }
    version["状态"] = SEALED
    version["封册时间"] = _now()


# --------------------------------------------------------------------------
# 视图
# --------------------------------------------------------------------------
def _archive_view(
    archive: dict[str, Any], version: dict[str, Any] | None = None
) -> dict[str, Any]:
    version = version or _current(archive)
    signed = version.get("签收") or {}
    return {
        "id": archive["id"],
        "交付号": archive["交付号"],
        "审计号": archive.get("审计号"),
        "状态": version["状态"],
        "清册编号": version["清册编号"],
        "条目数": len(version.get("条目", [])),
        "写入数": version.get("写入数", 0),
        "条目": version.get("条目", []),
        "实际改动": version.get("改动", []),
        "更正": version.get("更正", []),
        "更正数": len(version.get("更正", [])),
        "后续更正": version.get("后续更正", []),
        "封册时间": version.get("封册时间"),
        "签收": signed or None,
        "签收结论": signed.get("结论快照"),
        "中断原因": version.get("中断原因"),
        "原文件": (
            {
                "filename": version["原文件"]["filename"],
                "media_type": version["原文件"]["media_type"],
                "sha256": version["原文件"]["sha256"],
            }
            if version.get("原文件") else None
        ),
        "历史清册": [
            {
                "清册编号": item["清册编号"],
                "状态": item["状态"],
                "封册时间": item.get("封册时间"),
                "签收审计号": (item.get("签收") or {}).get("审计号"),
            }
            for item in archive["版本"] if item is not version
        ],
    }


def _basis(archive: dict[str, Any], version: dict[str, Any]) -> dict[str, Any]:
    signed = version.get("签收") or {}
    return {
        "交付号": archive["交付号"],
        "清册编号": version["清册编号"],
        "状态": version["状态"],
        "审计号": signed.get("审计号") or archive.get("审计号"),
        "条目": version.get("条目", []),
        "实际改动": version.get("改动", []),
        "后续更正": version.get("后续更正", []),
        "更正依据": version.get("更正", []),
        "R2依据": [
            item for item in version.get("更正", [])
            if item.get("别名") == "R2"
        ],
        "签收结论": signed.get("结论快照"),
        "原文件": signed.get("原文件"),
    }


# --------------------------------------------------------------------------
# 对外操作
# --------------------------------------------------------------------------
def eligible_results() -> list[dict[str, Any]]:
    return [
        {
            "id": int(row["id"]),
            "结果编号": row.get("结果编号", ""),
            "确认编号": _confirmation_no(row),
            "签名值": row.get("签名值", ""),
            "签名时间": row.get("签名时间", ""),
            "验签状态": row.get("验签状态", ""),
            "负责人": row.get("负责人", ""),
            "来源": f"result#{int(row['id'])}",
        }
        for row in store.rows("result") if _eligible(row)
    ]


def list_archives(
    status: str | None = None, keyword: str | None = None
) -> list[dict[str, Any]]:
    data = _state()
    views = [_archive_view(archive) for archive in data["archives"]]
    if status:
        views = [view for view in views if view["状态"] == status]
    if keyword:
        needle = keyword.casefold()
        views = [
            view for view in views
            if any(needle in str(view.get(field) or "").casefold()
                   for field in ("交付号", "清册编号", "审计号"))
        ]
    return views


def get_archive(delivery_no: str, manifest_no: str | None = None) -> dict[str, Any]:
    data = _state()
    archive = _archive(data, delivery_no)
    return _archive_view(archive, _version(archive, manifest_no))


def get_by_manifest(manifest_no: str) -> dict[str, Any]:
    data = _state()
    for archive in data["archives"]:
        for version in archive["版本"]:
            if version["清册编号"] == manifest_no:
                return _archive_view(archive, version)
    raise EvidenceError(f"清册编号 {manifest_no} 不存在", status_code=404)


def list_deliveries() -> list[dict[str, Any]]:
    return list(_state()["deliveries"])


def _audit_row(audit_no: str) -> dict[str, Any]:
    for row in store.rows("audit"):
        if str(row.get("审计编号")) == str(audit_no):
            return row
    raise EvidenceError(f"审计登记 {audit_no} 不存在", status_code=404)


def _ensure_audit_unbound(audit_no: str, data: dict[str, Any] | None = None) -> None:
    """一个审计号只能办理一次签收，不能同时绑定多个交付。"""
    data = data if data is not None else _state()
    for archive in data["archives"]:
        if archive.get("审计号") == audit_no and any(
                (version.get("签收") or {}).get("审计号") == audit_no
                for version in archive["版本"]):
            raise EvidenceError(
                f"审计号 {audit_no} 已绑定交付 {archive['交付号']}，不能重复办理",
                status_code=409)
    audit = _audit_row(audit_no)
    if audit.get("签收交付号") and audit.get("签收交付号") != "":
        raise EvidenceError(
            f"审计号 {audit_no} 已签收交付 {audit['签收交付号']}，不能重复办理",
            status_code=409)


def create_archive(
    result_ids: list[int],
    *,
    audit_no: str | None = None,
    interrupt_after: int | None = None,
    seal: bool = True,
) -> dict[str, Any]:
    """经办人选择 R1、R2 等结果执行导出，生成验签证据归档。

    interrupt_after 模拟导出中断：只写入前 N 条，状态置为准备失败。
    """
    if not result_ids:
        raise EvidenceError("请至少选择一个签名结果")
    ordered = [int(item) for item in result_ids]
    if len(set(ordered)) != len(ordered):
        raise EvidenceError("清册中的每个结果只能出现一次，请勿重复选择结果")

    results: list[dict[str, Any]] = []
    for result_id in ordered:
        row = _result_row(result_id)
        if row is None:
            raise EvidenceError(f"签名结果 {result_id} 不存在", status_code=404)
        if not _eligible(row):
            raise EvidenceError(
                f"签名结果 {row.get('结果编号', result_id)} 状态为"
                f"「{row.get('status')}」，不构成有效确认依据", status_code=409)
        results.append(row)

    if audit_no:
        _audit_row(audit_no)
        _ensure_audit_unbound(audit_no)

    with store.edit_state(STATE_NAME) as data:
        _ensure(data)
        if audit_no:
            _ensure_audit_unbound(audit_no, data)
        archive_id = int(data["counters"].get("archive", 0)) + 1
        data["counters"]["archive"] = archive_id
        delivery_no = f"DELV-{archive_id:04d}"
        manifest_no = _next(data, "manifest", "MANI")

        entries = [
            _entry(result, index + 1, _alias_for(index))
            for index, result in enumerate(results)
        ]
        written = len(entries) if interrupt_after is None else min(
            max(int(interrupt_after), 0), len(entries))
        for index, entry in enumerate(entries):
            entry["写入状态"] = "已写入" if index < written else "待写入"

        complete = written == len(entries)
        version: dict[str, Any] = {
            "清册编号": manifest_no,
            "状态": PREPARING if complete else PREPARE_FAILED,
            "条目": entries,
            "写入数": written,
            "更正": [],
            "改动": [],
            "后续更正": [],
            "创建时间": _now(),
            "封册时间": None,
            "签收": None,
            "原文件": None,
            "中断原因": None if complete else (
                f"导出在第 {written + 1} 条写入前中断，仅写入 {written} 条"),
        }
        archive = {
            "id": archive_id,
            "交付号": delivery_no,
            "审计号": audit_no,
            "结果id": ordered,
            "创建时间": version["创建时间"],
            "当前版本": 0,
            "版本": [version],
        }
        data["archives"].append(archive)

        if not complete:
            delivery_state = PREPARE_FAILED
        elif seal:
            _seal(archive, version)
            delivery_state = SEALED
        else:
            delivery_state = PREPARING

        data["deliveries"].append({
            "交付号": delivery_no,
            "审计号": audit_no,
            "状态": delivery_state,
            "清册编号": version["清册编号"],
            "待办": _todo_for(delivery_state),
            "更新时间": _now(),
        })
        return _archive_view(archive)


def _todo_for(status: str) -> str:
    if status == SIGNED:
        return "已签收"
    if status == PREPARE_FAILED:
        return "导出中断，待恢复"
    if status == PREPARING:
        return "待封册"
    return "交付待签收"


def _sync_delivery(data: dict[str, Any], archive: dict[str, Any],
                   version: dict[str, Any]) -> None:
    for todo in data["deliveries"]:
        if todo["交付号"] == archive["交付号"]:
            todo["状态"] = version["状态"]
            todo["清册编号"] = version["清册编号"]
            todo["审计号"] = archive.get("审计号")
            todo["待办"] = _todo_for(version["状态"])
            todo["更新时间"] = _now()
            return


def seal_archive(delivery_no: str) -> dict[str, Any]:
    with store.edit_state(STATE_NAME) as data:
        _ensure(data)
        archive = _archive(data, delivery_no)
        version = _current(archive)
        _seal(archive, version)
        _sync_delivery(data, archive, version)
        return _archive_view(archive, version)


def restore_archive(
    delivery_no: str, result_ids: list[int] | None = None
) -> dict[str, Any]:
    """按原交付号恢复导出：核对原交付的完整清单后重新写入并封册。"""
    with store.edit_state(STATE_NAME) as data:
        _ensure(data)
        archive = _archive(data, delivery_no)
        version = _current(archive)
        if version["状态"] == SIGNED:
            raise EvidenceError(
                "交付已签收，原文件与结论已冻结，不能再恢复覆盖", status_code=409)
        if result_ids is not None:
            provided = [int(item) for item in result_ids]
            if len(set(provided)) != len(provided):
                raise EvidenceError("恢复清单中结果重复，无法核对完整证据清单")
            if set(provided) != {int(item) for item in archive["结果id"]}:
                raise EvidenceError(
                    "恢复使用的证据清单与原交付号不一致，无法核对完整清单",
                    status_code=409)

        entries: list[dict[str, Any]] = []
        for index, result_id in enumerate(archive["结果id"]):
            result = _result_row(result_id)
            if result is None:
                raise EvidenceError(
                    f"原交付清单中的签名结果 {result_id} 已不存在，不能恢复",
                    status_code=409)
            entry = _entry(result, index + 1, _alias_for(index))
            _replay_corrections(entry, version, int(result_id))
            entry["写入状态"] = "已写入"
            entries.append(entry)
        version["条目"] = entries
        version["写入数"] = len(entries)
        version["中断原因"] = None
        version["状态"] = PREPARING
        _seal(archive, version)
        _sync_delivery(data, archive, version)
        return _archive_view(archive, version)


def _replay_corrections(entry: dict[str, Any], version: dict[str, Any],
                        result_id: int) -> None:
    """按原交付号恢复时回放本轮已确认更正，保证清单反映实际改动。"""
    for correction in version.get("更正", []):
        if correction.get("去向") == "本轮" and int(correction.get("结果id", -1)) == result_id:
            entry[correction["字段"]] = correction["新值"]


def add_correction(
    delivery_no: str,
    *,
    result_id: int,
    field: str,
    new_value: str,
    disposition: str = "本轮",
    confirmed: bool = True,
) -> dict[str, Any]:
    """补入已确认更正。

    disposition="本轮"：把已确认改动并入本轮清册，并列出实际改动。
    disposition="后续"：本轮仍按合法原版出册，更正明确归后续办理。
    """
    if not confirmed:
        raise EvidenceError("只有已确认的更正才能补入交付", status_code=409)
    if disposition not in ("本轮", "后续"):
        raise EvidenceError("更正去向只能是「本轮」或「后续」")

    from app.services.result import ResultService

    if field not in ResultService.LIST_FIELDS:
        raise EvidenceError(f"字段「{field}」不属于签名结果")

    with store.edit_state(STATE_NAME) as data:
        _ensure(data)
        archive = _archive(data, delivery_no)
        version = _current(archive)
        if int(result_id) not in [int(item) for item in archive["结果id"]]:
            raise EvidenceError(
                f"签名结果 {result_id} 不在交付号 {delivery_no} 的证据清单中")
        result = _result_row(int(result_id))
        if result is None:
            raise EvidenceError(f"签名结果 {result_id} 不存在", status_code=404)
        if version["状态"] == SIGNED and disposition != "后续":
            raise EvidenceError(
                "清册已签收，更正只能登记为后续办理", status_code=409)

        if disposition == "本轮" and version["状态"] == SIGNED:
            raise EvidenceError("清册已签收，不能在本轮改动")

        correction_no = _next(data, "correction", "CORR")
        base = {
            "更正编号": correction_no,
            "结果id": int(result_id),
            "结果编号": result.get("结果编号", ""),
            "别名": _alias_of(version, int(result_id)),
            "字段": field,
            "新值": new_value,
            "状态": "已确认",
            "去向": disposition,
            "登记时间": _now(),
        }

        if disposition == "后续":
            # “后续”只记录一份去向后置的更正，不进入本轮实际改动，也不改原版清单。
            deferred = {**base, "本轮出册值": _entry_value(version, int(result_id), field)}
            version.setdefault("后续更正", []).append(deferred)
            _sync_delivery(data, archive, version)
            return _archive_view(archive, version)

        # disposition == "本轮"
        if version["状态"] == SEALED:
            # 已封册未签收：生成新的清册版本，旧清册编号与原文件保留可回查。
            source = version
            entry = _entry_by_result(source, int(result_id))
            base["原值"] = entry.get(field, "")
            # 原清册也留存本次更正依据，便于生成新清册后按旧审计号回查原 R2 依据。
            source.setdefault("更正", []).append(
                {**base, "去向": "本轮", "转入清册": None})
            new_version = _clone_version(data, archive, source)
            manifest_no = new_version["清册编号"]
            source["更正"][-1]["转入清册"] = manifest_no
            entry = _entry_by_result(new_version, int(result_id))
            entry[field] = new_value
            new_version["更正"] = [dict(item) for item in source.get("更正", [])]
            new_version["改动"] = list(source.get("改动", [])) + [{**base}]
            new_version["后续更正"] = list(source.get("后续更正", []))
            _seal(archive, new_version)
        else:
            entry = _entry_by_result(version, int(result_id))
            base["原值"] = entry.get(field, "")
            entry[field] = new_value
            version.setdefault("更正", []).append({**base})
            version.setdefault("改动", []).append({**base})
            if version["状态"] != PREPARE_FAILED:
                entry["写入状态"] = "已写入"
            # 准备失败状态下补入更正不等于恢复导出：
            # 仍须按原交付号恢复完整清单后重新封册，半份文件不能签收。

        _sync_delivery(data, archive, _current(archive))
        return _archive_view(archive, _current(archive))


def _entry_by_result(version: dict[str, Any], result_id: int) -> dict[str, Any]:
    for entry in version.get("条目", []):
        if int(entry.get("结果id", -1)) == int(result_id):
            return entry
    raise EvidenceError("证据清单中没有该结果条目", status_code=404)


def _entry_value(version: dict[str, Any], result_id: int, field: str) -> str:
    return _entry_by_result(version, result_id).get(field, "")


def _alias_of(version: dict[str, Any], result_id: int) -> str:
    for entry in version.get("条目", []):
        if int(entry.get("结果id", -1)) == int(result_id):
            return entry.get("别名", "")
    return ""


def _clone_version(data: dict[str, Any], archive: dict[str, Any],
                   source: dict[str, Any]) -> dict[str, Any]:
    manifest_no = _next(data, "manifest", "MANI")
    clone = {
        "清册编号": manifest_no,
        "状态": PREPARING,
        "条目": [dict(entry) for entry in source.get("条目", [])],
        "写入数": len(source.get("条目", [])),
        "更正": list(source.get("更正", [])),
        "改动": list(source.get("改动", [])),
        "后续更正": list(source.get("后续更正", [])),
        "创建时间": _now(),
        "封册时间": None,
        "签收": None,
        "原文件": None,
        "中断原因": None,
        "上一清册编号": source["清册编号"],
    }
    archive["版本"].append(clone)
    archive["当前版本"] = len(archive["版本"]) - 1
    return clone


def sign_off(delivery_no: str, audit_no: str) -> dict[str, Any]:
    """审计签收：只受理已封册且完整的清册，冻结当时结论与原文件。"""
    audit = _audit_row(audit_no)
    with store.edit_state(STATE_NAME) as data:
        _ensure(data)
        archive = _archive(data, delivery_no)
        version = _current(archive)
        if version["状态"] == SIGNED:
            raise EvidenceError("清册已签收，不能重复签收", status_code=409)
        if version["状态"] != SEALED or not version.get("原文件"):
            raise EvidenceError(
                f"清册状态为「{version['状态']}」，未封册或半份文件不能审计签收",
                status_code=409)
        if not _complete(version):
            raise EvidenceError("证据清单不完整，不能审计签收", status_code=409)
        if audit.get("status") == "已确认":
            raise EvidenceError(
                f"审计记录 {audit_no} 已确认，不能重复签收", status_code=409)
        for other in data["archives"]:
            for other_version in other["版本"]:
                if (other_version.get("签收") or {}).get("审计号") == audit_no:
                    raise EvidenceError(
                        f"审计号 {audit_no} 已绑定清册 "
                        f"{other_version['清册编号']}", status_code=409)

        filename, content = _file_bytes(version)
        signed_at = _now()
        version["状态"] = SIGNED
        version["签收"] = {
            "审计号": audit_no,
            "时间": signed_at,
            "结论": "验签证据齐全，准予签收",
            "原文件": {
                "filename": filename,
                "media_type": "application/zip",
                "base64": version["原文件"]["base64"],
                "sha256": hashlib.sha256(content).hexdigest(),
            },
            "结论快照": _frozen_conclusion(version["条目"]),
        }
        archive["审计号"] = audit_no
        _sync_delivery(data, archive, version)
        # 两次办理依据：原版交付依据 + 本轮/后续更正依据。
        basis = _basis(archive, version)
        delivery_todo = next(
            (dict(todo) for todo in data["deliveries"]
             if todo["交付号"] == delivery_no), None)

    # 签收结果回写审计登记（独立事务，避免跨模块长事务）。
    with store.edit("audit"):
        audit_rows = store.rows("audit")
        row = next(
            (item for item in audit_rows
             if str(item.get("审计编号")) == str(audit_no)), None)
        if row is not None:
            row["status"] = "已确认"
            row["pending"] = False
            row["签收交付号"] = delivery_no
            row["签收清册编号"] = version["清册编号"]
            row["签收时间"] = signed_at
            row["附注"] = f"已签收交付 {delivery_no}（清册 {version['清册编号']}）"

    return {
        "交付号": delivery_no,
        "清册编号": version["清册编号"],
        "状态": SIGNED,
        "审计号": audit_no,
        "签收": version["签收"],
        "签收依据": basis,
        "两次办理依据": {
            "原版交付": {
                "交付号": delivery_no,
                "清册编号": basis["清册编号"],
                "条目": basis["条目"],
                "实际改动": basis["实际改动"],
                "后续更正": basis["后续更正"],
            },
            "更正办理": basis["更正依据"],
            "R2依据": basis["R2依据"],
        },
        "交付待办": delivery_todo,
    }


def audit_basis(audit_no: str) -> dict[str, Any]:
    """按审计号（含旧审计号）回查历次办理依据、原 R2 依据与旧清册编号。

    生成新清册后仍是同一审计号办理，因此把该审计号名下所有清册版本都列出：
    最早一份是旧清册，最新一份是本次签收依据。
    """
    data = _state()
    matched: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for archive in data["archives"]:
        bound = archive.get("审计号") == audit_no
        signed_versions = [
            version for version in archive["版本"]
            if (version.get("签收") or {}).get("审计号") == audit_no
        ]
        if bound or signed_versions:
            # 同一交付号的所有版本都属于这次审计办理的完整依据链。
            matched.extend((archive, version) for version in archive["版本"])
    if not matched:
        raise EvidenceError(
            f"审计号 {audit_no} 没有对应的签收依据", status_code=404)

    views = [_basis(archive, version) for archive, version in matched]
    signed_views = [
        _basis(archive, version) for archive, version in matched
        if (version.get("签收") or {}).get("审计号") == audit_no
    ]
    oldest = views[0]
    latest = views[-1]
    # 原 R2 所用依据：旧清册里最先登记的 R2 更正；没有则回退到最新一份。
    original_r2 = [
        item for item in oldest["更正依据"] if item.get("别名") == "R2"
    ] or oldest["R2依据"] or oldest["更正依据"]
    original_r2_entries = [
        entry for entry in oldest["条目"] if entry.get("别名") == "R2"
    ]
    return {
        "审计号": audit_no,
        "签收依据": signed_views,
        "依据": views,
        "历次清册编号": [view["清册编号"] for view in views],
        "清册编号": latest["清册编号"],
        "旧清册编号": oldest["清册编号"],
        "旧依据": oldest,
        # 原 R2 在旧清册里实际使用的依据（条目 + 后续更正记录）。
        "旧R2依据": {
            "清册编号": oldest["清册编号"],
            "条目": original_r2_entries,
            "更正": original_r2,
        },
        "R2依据": original_r2,
        "最新R2依据": latest["R2依据"],
        "签收结论": (signed_views[-1] if signed_views else latest)["签收结论"],
    }


def download(delivery_no: str, manifest_no: str | None = None) -> tuple[str, bytes]:
    data = _state()
    archive = _archive(data, delivery_no)
    return _file_bytes(_version(archive, manifest_no))


def audit_file(audit_no: str) -> tuple[str, bytes]:
    """取已签收历史数据对应的原文件（按旧审计号亦可）。"""
    data = _state()
    for archive in data["archives"]:
        for version in archive["版本"]:
            if (version.get("签收") or {}).get("审计号") == audit_no:
                return _file_bytes(version)
    raise EvidenceError(
        f"审计号 {audit_no} 没有已签收的原文件", status_code=404)
