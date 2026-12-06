"""审计记录领域服务：字段、状态和动作来自业务配置，数据处理骨架由基类复用。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService


class AuditService(BaseModuleService):
    MODULE = "audit"
    ENTITY = "审计"
    OPERATION_TERM = "审计确认"
    ACTION_HOLD = None
    LIST_FIELDS = ["审计编号", "操作时间", "操作类型", "操作详情", "负责人", "附注"]
    REQUIRED_FIELDS = ["审计编号", "操作时间", "操作类型"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"审计确认": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def after_action(self, entry, action):
        pass

    def run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        # 审计记录只受理完整的可签收验签清册：直接点“审计确认”不能绕过
        # 证据归档签收；只有签收接口回写的审计才具备已确认资格。
        if action == "审计确认":
            entry = self.get_entry(entry_id)
            if entry is not None and not entry.get("签收清册编号"):
                return None, (
                    "审计记录只受理完整的可签收验签清册；"
                    "请先在验签证据归档中完成签收，由签收回写该审计登记")
        return super().run_action(entry_id, action)
