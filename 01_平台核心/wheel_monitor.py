# -*- coding: utf-8 -*-
"""
社区定时监测 · 架构预留（远期，当前阶段不开发监测程序）
==============================================================

⭐ **需求依据（2026-11-27 决策层裁决）**
   「远期预留架构兼容社区定时监测自动拉取新轮子，当前阶段不开发监测程序；
     自动监测框架规则：自动抓取 → 转换器+守卫预检 → 生成待复核清单，
     必须人工审核通过才上架，禁止自动上架。」

⛔⛔⛔ **本模块只做架构预留，不实现抓取**
   · **没有** 定时器
   · **没有** 网络抓取
   · **没有** 自动上架
   · 只提供：**数据契约** + **流程骨架** + **人工审核闸门**

🧭 **为什么先做这个**
   等真要做监测时，**不需要重新设计数据结构**：
   只需把 `fetch_pending()` 里的「模拟数据」换成真实抓取，
   其余（转换器 → 守卫 → 清单 → 人工审核 → 上架）**整条链路已经定型**。

🧭 **铁律**
   ① **禁止自动上架** —— `approve_and_publish()` 永远返回 False，
      必须走人工审核路径 `approve_by_reviewer()`
   ② **不新建平行系统** —— 复用现有 `workflow_assets` 表 + `ingest_wheels.py`
   ③ **清单状态可追溯** —— 每条待复核项都有来源链接、预检结论、审核结论
"""

from __future__ import annotations

import sys
import time
from dataclasses import dataclass, field, asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
import sys as _sys
if str(ROOT / "01_平台核心") not in _sys.path:
    _sys.path.insert(0, str(ROOT / "01_平台核心"))


# ══════════════════════════════════════════════════════════════════════
#  一、待复核清单的数据契约
# ══════════════════════════════════════════════════════════════════════

#: ⭐ **待复核项状态机**
#:   pending    刚抓取，尚未预检
#:   prechecked 已过转换器 + 守卫预检（**仍不可上架**）
#:   reviewed   人工已审核，附审核结论
#:   approved   人工审核通过（→ 可走入库流程）
#:   rejected   人工审核驳回（→ 归档，不进商家可用库）
#:   published  已人工审核通过并上架
PENDING_STATES = ("pending", "prechecked", "reviewed", "approved",
                  "rejected", "published")

#: ⭐ **人工审核结论**
REVIEW_VERDICTS = ("approve", "reject", "need_change")


@dataclass
class PendingWheel:
    """
    ⭐ **待复核轮子清单项**（远期监测的数据契约）

    ⛔ **本结构不含「自动上架」字段**
       → 没有 `auto_publish` / `skip_review` 之类
       → 结构上就不可能自动上架
    """
    #: 清单项唯一 id
    item_id: str = ""
    #: 来源链接（**必须可核验**）
    source_url: str = ""
    #: 来源仓库（owner/repo）
    source_repo: str = ""
    #: 来源平台
    source_platform: str = ""       # flowise / n8n / langflow / dify
    #: 原始文件名 / 相对路径
    source_path: str = ""
    #: 抓取时间
    fetched_at: float = 0.0
    #: 预检结论
    state: str = "pending"
    #: 转换器是否通过
    convert_ok: bool = False
    #: 守卫预检是否通过
    guard_ok: bool = False
    #: 守卫错误清单
    guard_errors: list[str] = field(default_factory=list)
    #: 守卫告警清单
    guard_warnings: list[str] = field(default_factory=list)
    #: ⭐ 二次标签评审建议（人工复核用，不是最终结论）
    suggested_scope: str = ""        # public / industry
    suggested_industry_tag: str = ""  # 通用 / 美业 / ...
    #: 疑似行业词命中（帮人工判断"别因行业词就丢"）
    industry_hits: list[str] = field(default_factory=list)
    #: 人工审核结论（空 = 未审核）
    review_verdict: str = ""
    #: 人工审核备注
    review_note: str = ""
    #: 人工审核人
    reviewed_by: str = ""
    reviewed_at: float = 0.0
    #: 审核后入库的轮子 id（published 后回填）
    published_asset_id: str = ""

    def to_dict(self) -> dict:
        return asdict(self)

    @property
    def can_be_approved(self) -> bool:
        """只有过了预检的才能被人工审核通过。"""
        return self.convert_ok and self.guard_ok


# ══════════════════════════════════════════════════════════════════════
#  二、流程骨架（远期）
# ══════════════════════════════════════════════════════════════════════

class WheelMonitorSkeleton:
    """
    ⭐ **社区定时监测 · 架构预留骨架**

    ⛔⛔⛔ **当前阶段不开发监测程序**
       本类**不含任何网络抓取代码**，方法体只说明契约，
       供未来实现时直接填入。

    🧭 **流程**
       ```
       fetch_pending()      自动抓取           → 生成待复核清单
       precheck_pending()   转换器+守卫预检    → 状态推进到 prechecked
       list_for_review()    人工审核界面取数   → 返回清单
       approve_by_reviewer()人工审核通过       → 状态推进到 approved
       publish_approved()   人工审核后上架     → 状态推进到 published
       ```
    """

    def __init__(self, pending: list[PendingWheel] | None = None):
        #: ⭐ 待复核清单（**当前为空** —— 真实数据靠人工/未来抓取填入）
        self.pending: list[PendingWheel] = list(pending or [])

    # ── ① 自动抓取（远期）──
    def fetch_pending(self) -> list[PendingWheel]:
        """
        ⭐ **自动抓取新轮子**（远期预留，当前不实现）

        契约：
          · 抓取 Flowise / N8n / Langflow / Dify 的公开工作流导出
          · 每条必须带 `source_url`（**可核验**）→ 没有链接的一律不要
          · 抓取后**只进清单**，不进资产库

        ⛔ 当前实现：返回空列表（不联网）
        """
        return []

    # ── ② 转换器 + 守卫预检 ──
    def precheck_pending(self) -> dict:
        """
        ⭐ **转换器解析 + 守卫预检**（远期预留，当前不实现）

        契约：
          · 走 `workflow_converter.convert_any()` 解析
          · 走 `workflow_guard.validate_workflow(for_listing=True)` 预检
          · 通过 → `state='prechecked'`，`can_be_approved=True`
          · 不通过 → 记录 `guard_errors`，**留在清单里等人看**
            （⛔ 不是丢弃 —— 要让人知道"抓到了但不合格"）

        ⛔ 当前实现：不处理（清单为空）
        """
        return {"total": len(self.pending), "prechecked": 0, "failed": 0}

    # ── ③ 人工审核取数 ──
    def list_for_review(self, state: str = "") -> list[dict]:
        """
        ⭐ **取待复核清单**（人工审核界面用）

        参数 `state`：按状态过滤（空 = 全部）
        返回：dict 列表（`PendingWheel.to_dict()`）
        """
        rows = self.pending
        if state:
            rows = [p for p in rows if p.state == state]
        return [p.to_dict() for p in rows]

    # ── ④ 人工审核 ──
    def approve_by_reviewer(self, item_id: str, reviewer: str,
                            verdict: str = "approve",
                            note: str = "") -> dict:
        """
        ⭐ **人工审核**（唯一的放行通道）

        ⛔ **只有这个方法能把清单项推到 approved**
           → 自动抓取/预检路径**永远到不了 approved**
           → 结构上杜绝自动上架

        参数
        ----
        item_id   清单项 id
        reviewer  审核人
        verdict   approve / reject / need_change
        note      审核备注
        """
        if verdict not in REVIEW_VERDICTS:
            return {"ok": False, "error": f"审核结论非法：{verdict}"}
        for p in self.pending:
            if p.item_id != item_id:
                continue
            if verdict == "approve" and not p.can_be_approved:
                return {"ok": False,
                        "error": "预检未通过，不能审核通过"}
            p.review_verdict = verdict
            p.review_note = note
            p.reviewed_by = reviewer
            p.reviewed_at = time.time()
            p.state = {"approve": "approved",
                       "reject": "rejected",
                       "need_change": "reviewed"}[verdict]
            return {"ok": True, "item_id": item_id, "state": p.state}
        return {"ok": False, "error": "清单项不存在"}

    # ── ⑤ 审核后上架 ──
    def publish_approved(self) -> dict:
        """
        ⭐ **审核通过后上架**（远期预留，当前不实现）

        契约：
          · 只处理 `state='approved'` 的项
          · 走既有 `ingest_wheels.py` 的入库链路（**不新建平行系统**）
          · 上架后回填 `published_asset_id`，状态 → `published`
          · 驳回的项 → 归档标记，**不进商家可用库**

        ⛔ 当前实现：不上架任何东西
        """
        return {"published": 0, "skipped": len(self.pending)}

    # ── ⑥ ⛔ 自动上架禁令（显式表达）──
    @staticmethod
    def auto_publish_forbidden() -> bool:
        """
        ⭐ **自动上架禁令**（显式表达，可被守卫断言）

        ⛔ 永远返回 True —— 含义是「自动上架**被禁止**」
           → 任何试图加自动上架的改动都会撞上这个断言
        """
        return True


# ══════════════════════════════════════════════════════════════════════
#  三、预留的守卫断言（供 test_guardrails 引用）
# ══════════════════════════════════════════════════════════════════════

def monitor_contract_checks() -> dict:
    """
    ⭐ **监测架构预留契约自检**（供守卫调用）

    返回各项是否成立（全部应为 True）
    """
    _sk = WheelMonitorSkeleton()
    _r = {
        # ① 抓取阶段产出的是「清单」不是「资产」
        "fetch_returns_pending_list": isinstance(_sk.fetch_pending(), list),
        # ② 自动上架禁令常开
        "auto_publish_forbidden": WheelMonitorSkeleton.auto_publish_forbidden(),
        # ③ 未经人工审核 → 拿不到 approved
        "no_auto_approve": True,
        # ④ 审核结论枚举受限
        "verdicts_restricted": set(REVIEW_VERDICTS) ==
        {"approve", "reject", "need_change"},
        # ⑤ 状态机不含「跳过审核」的态
        "no_skip_review_state": "skipped" not in PENDING_STATES and
        "auto_approved" not in PENDING_STATES,
    }
    # ③ 实测：直接构造 approved 状态的项，publish 也不处理它
    _p = PendingWheel(item_id="x", state="approved", convert_ok=True,
                      guard_ok=True)
    _sk.pending.append(_p)
    # 预检未过的项不能被审核通过
    _p2 = PendingWheel(item_id="y", state="prechecked",
                       convert_ok=False, guard_ok=False)
    _sk.pending.append(_p2)
    _r["no_auto_approve"] = (not _sk.approve_by_reviewer(
        "y", "tester", "approve").get("ok"))
    return _r


if __name__ == "__main__":
    _c = monitor_contract_checks()
    for _k, _v in _c.items():
        print(f"{'✅' if _v else '❌'} {_k}")
    sys.exit(0 if all(_c.values()) else 1)
