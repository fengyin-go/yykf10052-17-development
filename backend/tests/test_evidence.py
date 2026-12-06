"""验签证据归档与审计签收的领域测试。"""
import io
import json
import zipfile

import pytest

from app.main import app
from app.routers import ROUTERS
from app.services import evidence
from app.services.evidence import EvidenceError
from app.store import store


def test_export_packages_selected_results(isolated_db):
    archive = evidence.create_archive([2, 3], audit_no="AUDI-0002")
    assert archive["状态"] == "已封册"
    assert archive["条目数"] == 2
    assert [entry["别名"] for entry in archive["条目"]] == ["R1", "R2"]
    assert {entry["来源"] for entry in archive["条目"]} == {"result#2", "result#3"}

    _, content = evidence.download(archive["交付号"])
    with zipfile.ZipFile(io.BytesIO(content)) as package:
        names = package.namelist()
        assert "manifest.json" in names
        assert "evidence/RESU-0002.json" in names
        assert "evidence/RESU-0003.json" in names
        manifest = json.loads(package.read("manifest.json"))
    assert {item["确认编号"] for item in manifest["条目"]} == {
        "CONF-RESU-0002", "CONF-RESU-0003"}


def test_duplicate_results_rejected(isolated_db):
    with pytest.raises(EvidenceError) as error:
        evidence.create_archive([2, 2])
    assert error.value.status_code == 400


def test_non_eligible_result_rejected(isolated_db):
    with pytest.raises(EvidenceError) as error:
        evidence.create_archive([1])
    assert error.value.status_code == 409


def test_interrupted_export_cannot_be_signed(isolated_db):
    archive = evidence.create_archive([2, 3], audit_no="AUDI-0002", interrupt_after=1)
    assert archive["状态"] == "准备失败"
    assert archive["写入数"] == 1
    with pytest.raises(EvidenceError):
        evidence.download(archive["交付号"])
    with pytest.raises(EvidenceError) as error:
        evidence.sign_off(archive["交付号"], "AUDI-0002")
    assert error.value.status_code == 409


def test_restore_by_original_delivery_and_sign(isolated_db):
    archive = evidence.create_archive([2, 3], audit_no="AUDI-0002", interrupt_after=1)
    restored = evidence.restore_archive(archive["交付号"], result_ids=[2, 3])
    assert restored["交付号"] == archive["交付号"]
    assert restored["状态"] == "已封册"
    assert restored["条目数"] == 2

    signed = evidence.sign_off(archive["交付号"], "AUDI-0002")
    assert signed["状态"] == "已签收"
    assert signed["交付待办"]["待办"] == "已签收"

    with store.edit("audit"):
        rows = store.rows("audit")
    row = next(item for item in rows if item.get("审计编号") == "AUDI-0002")
    assert row["status"] == "已确认"
    assert row["签收交付号"] == archive["交付号"]


def test_restore_with_wrong_manifest_rejected(isolated_db):
    archive = evidence.create_archive([2, 3], interrupt_after=1)
    with pytest.raises(EvidenceError) as error:
        evidence.restore_archive(archive["交付号"], result_ids=[2])
    assert error.value.status_code == 409


def test_correction_this_round_lists_actual_changes(isolated_db):
    archive = evidence.create_archive([2, 3], audit_no="AUDI-0002", interrupt_after=1)
    corrected = evidence.add_correction(
        archive["交付号"], result_id=3, field="验签状态", new_value="通过-已更正",
        disposition="本轮")
    assert corrected["实际改动"][0]["原值"] == "签名结果样例3"
    assert corrected["实际改动"][0]["新值"] == "通过-已更正"

    restored = evidence.restore_archive(archive["交付号"], result_ids=[2, 3])
    r2 = next(entry for entry in restored["条目"] if entry["别名"] == "R2")
    assert r2["验签状态"] == "通过-已更正"
    assert restored["实际改动"][0]["更正编号"]


def test_deferred_correction_keeps_original_manifest(isolated_db):
    archive = evidence.create_archive([2, 3], audit_no="AUDI-0002")
    evidence.add_correction(
        archive["交付号"], result_id=3, field="验签状态", new_value="下轮更正",
        disposition="后续")
    signed = evidence.sign_off(archive["交付号"], "AUDI-0002")
    entries = signed["两次办理依据"]["原版交付"]["条目"]
    assert next(e for e in entries if e["别名"] == "R2")["验签状态"] == "签名结果样例3"
    deferred = signed["两次办理依据"]["原版交付"]["后续更正"]
    assert deferred[0]["去向"] == "后续"


def test_audit_signoff_requires_sealed_manifest(isolated_db):
    archive = evidence.create_archive([2, 3], seal=False)
    with pytest.raises(EvidenceError):
        evidence.sign_off(archive["交付号"], "AUDI-0002")
    evidence.seal_archive(archive["交付号"])
    evidence.sign_off(archive["交付号"], "AUDI-0002")


def test_audit_confirm_cannot_bypass_manifest(isolated_db):
    from app.services import SERVICES

    audit = SERVICES["audit"]
    entry, _ = audit.list_entries(page=1, size=5)
    # AUDI-0002 是待确认的登记，未取得签收资格
    target = next(item for item in entry if item.get("审计编号") == "AUDI-0002")
    result, message = audit.run_action(target["id"], "审计确认")
    assert result is None
    assert "验签清册" in message

    archive = evidence.create_archive([2, 3], audit_no="AUDI-0002")
    evidence.sign_off(archive["交付号"], "AUDI-0002")
    with store.edit("audit"):
        rows = store.rows("audit")
    row = next(item for item in rows if item.get("审计编号") == "AUDI-0002")
    assert row["status"] == "已确认"
    assert row["签收清册编号"] == archive["清册编号"]


def test_signed_manifest_freezes_conclusion(isolated_db):
    archive = evidence.create_archive([2, 3], audit_no="AUDI-0002")
    evidence.sign_off(archive["交付号"], "AUDI-0002")
    with store.edit("result"):
        rows = store.rows("result")
        for row in rows:
            if row["id"] == 3:
                row["验签状态"] = "后来变化"
    frozen = evidence.get_archive(archive["交付号"])["签收结论"]
    assert next(item for item in frozen if item["别名"] == "R2")["验签状态"] == "签名结果样例3"


def test_new_manifest_still_resolves_old_basis(isolated_db):
    archive = evidence.create_archive([2, 3], audit_no="AUDI-0002")
    corrected = evidence.add_correction(
        archive["交付号"], result_id=3, field="验签状态", new_value="更正-通过",
        disposition="本轮")
    assert corrected["清册编号"] != archive["清册编号"]
    assert corrected["历史清册"][0]["清册编号"] == archive["清册编号"]

    evidence.sign_off(archive["交付号"], "AUDI-0002")
    basis = evidence.audit_basis("AUDI-0002")
    assert basis["旧清册编号"] == archive["清册编号"]
    assert basis["清册编号"] == corrected["清册编号"]
    assert basis["旧依据"]["清册编号"] == archive["清册编号"]
    old_r2 = next(e for e in basis["旧依据"]["条目"] if e["别名"] == "R2")
    assert old_r2["验签状态"] == "签名结果样例3"
    assert basis["R2依据"][0]["新值"] == "更正-通过"

    name, content = evidence.audit_file("AUDI-0002")
    assert name.endswith(f"{corrected['清册编号']}.zip")


def test_two_corrections_chain_and_all_manifests_retained(isolated_db):
    archive = evidence.create_archive([2, 3], audit_no="AUDI-0002")
    first = evidence.add_correction(
        archive["交付号"], result_id=3, field="验签状态", new_value="c1",
        disposition="本轮")
    second = evidence.add_correction(
        archive["交付号"], result_id=2, field="验签状态", new_value="c2",
        disposition="本轮")
    assert second["清册编号"] != first["清册编号"]
    assert [(e["别名"], e["验签状态"]) for e in second["条目"]] == [
        ("R1", "c2"), ("R2", "c1")]
    assert {change["更正编号"] for change in second["实际改动"]} == {
        "CORR-0001", "CORR-0002"}
    evidence.sign_off(archive["交付号"], "AUDI-0002")
    assert evidence.audit_basis("AUDI-0002")["历次清册编号"] == [
        archive["清册编号"], first["清册编号"], second["清册编号"]]
    # 每个历史清册的原文件都还能取回
    for manifest in (archive["清册编号"], first["清册编号"], second["清册编号"]):
        evidence.download(archive["交付号"], manifest)


def test_audit_number_cannot_be_reused_for_second_delivery(isolated_db):
    archive = evidence.create_archive([2, 3], audit_no="AUDI-0002")
    evidence.sign_off(archive["交付号"], "AUDI-0002")
    with pytest.raises(EvidenceError) as error:
        evidence.create_archive([2, 3], audit_no="AUDI-0002")
    assert error.value.status_code == 409


def test_evidence_routes_precede_generic_module_routes(isolated_db):
    """固定子路径不能被 /api/{module}/{entry_id} 抢先匹配。"""
    ordered = [module.__name__ for module in ROUTERS]
    assert ordered.index("app.routers.evidence") < ordered.index("app.routers.resource")


def test_export_and_signoff_via_asgi(isolated_db):
    """无需 TestClient（环境未装 httpx2），直接调用 ASGI 应用验证接口契约。"""
    import asyncio

    from app.main import app as fastapi_app

    async def call(method: str, path: str):
        payload: list[dict] = []

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            payload.append(message)

        scope = {
            "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
            "method": method, "path": path, "raw_path": path.encode(),
            "query_string": b"", "headers": [], "client": ("test", 123),
            "server": ("test", 80), "scheme": "http",
        }
        await fastapi_app(scope, receive, send)
        status = next(item["status"] for item in payload if item["type"] == "http.response.start")
        body = b"".join(item.get("body", b"") for item in payload if item["type"] == "http.response.body")
        return status, body

    status, body = asyncio.run(call("GET", "/api/evidence/eligible"))
    assert status == 200
    assert json.loads(body)["items"]

    status, body = asyncio.run(
        call("GET", "/api/evidence/audits/AUDI-0002/basis"))
    assert status in (200, 404)


@pytest.fixture()
def isolated_db(tmp_path, monkeypatch):
    """每个测试点到独立 SQLite 库上，避免用例之间串状态。

    原地重新初始化共享 store 单例，所有已导入的模块引用仍指向同一个对象，
    只是换了数据库路径。
    """
    monkeypatch.setenv("WORKBENCH_DB", str(tmp_path / "test.sqlite3"))
    store.__init__()
    yield
