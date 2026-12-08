# -*- coding: utf-8 -*-
"""枚举常量与写入校验（设计文档 §12.2）。

- RecordIn：实时写入（M3 的 POST /api/records）用的 pydantic 模型，硬约束；
- soft_violations：业务软约束检查，导入时仅统计告警不拒行（保留注入异常，
  保证 A01 全量 24,000 行入库），实时写入时作为拒绝依据。
"""
from __future__ import annotations

from datetime import date
from typing import Optional

from pydantic import BaseModel, Field, field_validator

LANG_CODES = {"EN", "ES", "FR", "PT", "AR", "TH", "VI", "ID"}
TRANS_RESULTS = {"一次通过", "返修后通过", "未完成"}
DUB_RESULTS = TRANS_RESULTS | {"未开始"}
REVIEW_STATUSES = {"通过", "驳回", "未提交"}
REJECT_REASONS = {"文化适配", "字幕准确", "宗教敏感", "暴力镜头"}
# 实际数据含第四态“已上线”：存量批次（10 月前上线、11 月在架）的版本
LAUNCH_STATUSES = {"按期上线", "延期上线", "未上线", "已上线"}
ANOMALY_FLAGS = {"是", "否"}


class RecordIn(BaseModel):
    """单条业务记录（39 字段）。缺省 record_id/version_id 由服务端生成。"""

    record_id: Optional[str] = None
    stat_date: date
    drama_id: str = Field(min_length=1)
    drama_name: str = Field(min_length=1)
    genre: Optional[str] = None
    lang_code: str
    lang_name: Optional[str] = None
    market: Optional[str] = None
    currency: Optional[str] = None
    episode: int = Field(ge=1)
    version_id: Optional[str] = None
    inbound_date: Optional[date] = None
    planned_launch_date: Optional[date] = None
    actual_launch_date: Optional[date] = None
    cycle_days: Optional[int] = Field(default=None, ge=0)
    supplier_id: Optional[str] = None
    translator_id: Optional[str] = None
    dubber_id: Optional[str] = None
    trans_words: Optional[int] = Field(default=None, ge=0)
    dub_minutes: Optional[float] = Field(default=None, ge=0)
    labor_hours: Optional[float] = Field(default=None, ge=0)
    outsource_cost: Optional[float] = Field(default=None, ge=0)
    episode_cost: Optional[float] = Field(default=None, ge=0)
    trans_result: Optional[str] = None
    rework_rounds: int = Field(default=0, ge=0)
    dub_result: Optional[str] = None
    review_status: Optional[str] = None
    reject_reason: Optional[str] = None
    review_hours: Optional[float] = Field(default=None, ge=0)
    launch_status: Optional[str] = None
    viewers: int = Field(default=0, ge=0)
    complete_viewers: int = Field(default=0, ge=0)
    payers: int = Field(default=0, ge=0)
    revenue: float = Field(default=0, ge=0)
    comments: int = Field(default=0, ge=0)
    sentiment: Optional[float] = Field(default=None, ge=0, le=1)
    delay_minutes: int = Field(default=0, ge=0)
    anomaly_type: Optional[str] = None
    anomaly_flag: Optional[str] = None

    @field_validator("lang_code")
    @classmethod
    def _lang(cls, v: str) -> str:
        if v not in LANG_CODES:
            raise ValueError(f"lang_code 必须属于 {sorted(LANG_CODES)}")
        return v

    @field_validator("trans_result")
    @classmethod
    def _trans(cls, v):
        if v is not None and v not in TRANS_RESULTS:
            raise ValueError(f"trans_result 非法: {v}")
        return v

    @field_validator("dub_result")
    @classmethod
    def _dub(cls, v):
        if v is not None and v not in DUB_RESULTS:
            raise ValueError(f"dub_result 非法: {v}")
        return v

    @field_validator("review_status")
    @classmethod
    def _review(cls, v):
        if v is not None and v not in REVIEW_STATUSES:
            raise ValueError(f"review_status 非法: {v}")
        return v

    @field_validator("launch_status")
    @classmethod
    def _launch(cls, v):
        if v is not None and v not in LAUNCH_STATUSES:
            raise ValueError(f"launch_status 非法: {v}")
        return v


def soft_violations(rec: dict) -> list[str]:
    """业务软约束检查，返回违规规则代码列表（rec 为已类型转换的字段字典）。"""
    out: list[str] = []
    g = rec.get
    if g("inbound_date") and g("actual_launch_date") and g("inbound_date") > g("actual_launch_date"):
        out.append("date_order")
    if g("review_status") == "驳回" and not g("reject_reason"):
        out.append("reject_reason_missing")
    if g("review_status") != "通过":
        if g("launch_status") in ("按期上线", "延期上线", "已上线") or (g("revenue") or 0) > 0:
            out.append("launch_without_pass")
    if (g("payers") or 0) > (g("viewers") or 0):
        out.append("payers_gt_viewers")
    if (g("complete_viewers") or 0) > (g("viewers") or 0):
        out.append("complete_gt_viewers")
    if g("inbound_date") and g("actual_launch_date") and g("cycle_days") is not None:
        delta = (date.fromisoformat(g("actual_launch_date")) - date.fromisoformat(g("inbound_date"))).days
        if delta != g("cycle_days"):
            out.append("cycle_mismatch")
    if g("version_id") and g("drama_id") and g("lang_code") and g("episode") is not None:
        expect = f"{g('drama_id')}-{g('lang_code')}-{int(g('episode')):02d}"
        if g("version_id") != expect:
            out.append("version_id_mismatch")
    return out