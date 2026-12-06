"""签名结果领域服务：字段、状态和动作来自业务配置，数据处理骨架由基类复用。"""
from __future__ import annotations

from app.services.base import BaseModuleService


class ResultService(BaseModuleService):
    MODULE = "result"
    ENTITY = "签名结果"
    OPERATION_TERM = "结果确认"
    ACTION_HOLD = None
    LIST_FIELDS = ["结果编号", "签名值", "签名时间", "验签状态", "确认编号", "负责人", "附注"]
    REQUIRED_FIELDS = ["结果编号", "签名值", "签名时间"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"结果确认": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def after_create(self, entry):
        # 确认编号是验签证据追溯的主键之一；登记时缺省自动补齐。
        if not entry.get("确认编号"):
            entry["确认编号"] = f"CONF-{entry.get('结果编号', entry['id'])}"
