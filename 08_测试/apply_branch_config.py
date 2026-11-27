# -*- coding: utf-8 -*-
"""
42 套预制规格 · 分支条件批量改造（2026-11-26 任务1）
=======================================================

⭐ **本次只改「分支条件表达式」和「分支出口 handle」**
  · 节点结构（id/type/顺序）→ **不变**
  · 提示词 → **不变**
  · 溯源标记 → **不变**
  · 行业挂载关系 → **不变**
  · 守卫规则 → **不变**
  · 存量 25 个社区轮子 → **本次不动**

⭐ **改什么**
  ① 分支条件：语义占位（`rating >= 4`）→ **平台变量引用**（`{{rating}} >= 4`）
  ② 分支出边：补 `source_handle`（分支 id）→ 让路由能区分出口
  ③ 补 `is_default` 默认兜底分支标记（E087 要求）
  ④ 必要时**新增入参 slot**（条件引用的变量必须有定义，否则 E086 拒收）

⭐ **不动的**
  · 25 个社区轮子（community_import）→ 分支配置完全保持原样
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "01_平台核心"))

from workflow_guard import validate_workflow                # noqa: E402
from workflow_registry import get_asset_store              # noqa: E402
from wheel_specs import WHEELS                             # noqa: E402

# ═════════════════════════════════════════════════════════════════════
#  改造映射表（只列要改的轮子；未列的**完全不动**）
# ═════════════════════════════════════════════════════════════════════
#: 每个条目：
#:   conditions  —— {分支 id: 新条件表达式}
#:   default     —— 默认兜底分支 id
#:   new_slots   —— 需要新增的入参（key, label, prompt）
#:   why         —— 改造理由（写进报告）
#: ⭐ **key 用「分支名称」（中文）** —— 最直观，不会像 id 那样错位
BRANCH_PLAN: dict[str, dict] = {
    # ──────────────────────────────────────────────
    # ① 差评回复分档（★ 任务书优先项）
    # ──────────────────────────────────────────────
    "cs_bad_review_reply": {
        "conditions": {
            "轻度": "{{rating}} >= 4",
            "中度": "{{rating}} == 3",
            "重度": "{{rating}} <= 2",
        },
        "default": "重度",
        "new_slots": [],
        "why": "差评回复按评分分档（轻度/中度/重度）",
    },
    # ──────────────────────────────────────────────
    # ② 活动阶段流转（★ 任务书优先项）
    # ──────────────────────────────────────────────
    "mkt_campaign_sequence": {
        "conditions": {
            "预热": "{{stage}} == 预热",
            "追单": "{{stage}} == 追单",
            "收尾": "{{stage}} == 收尾",
        },
        "default": "收尾",
        "new_slots": [
            {"key": "stage", "label": "活动阶段", "type": "text",
             "required": True, "prompt": "这次要走哪个阶段？（预热 / 追单 / 收尾）"},
        ],
        "why": "活动预热-追单-收尾按阶段流转",
    },
    # ──────────────────────────────────────────────
    # ③ 客群等级分流（★ 任务书优先项）
    # ──────────────────────────────────────────────
    "mkt_group_welcome": {
        "conditions": {
            "新客": "{{customer_type}} == 新客",
            "老客": "{{customer_type}} == 老客",
            "会员": "{{customer_type}} == 会员",
        },
        "default": "会员",
        "new_slots": [],
        "why": "社群欢迎语按客群分层（新客/老客/会员）",
    },
    # ──────────────────────────────────────────────
    # ④ 回访阶段分流（入参已存在）
    # ──────────────────────────────────────────────
    "cs_visit_sop": {
        "conditions": {
            "新客": "{{stage}} == 新客回访",
            "项目后": "{{stage}} == 项目后回访",
            "召回": "{{stage}} == 流失召回",
        },
        "default": "召回",
        "new_slots": [],
        "why": "回访 SOP 按阶段分流（新客/项目后/召回）",
    },
    # ──────────────────────────────────────────────
    # ⑤ 上新/清仓分流（入参已存在）
    # ──────────────────────────────────────────────
    "retail_season_clearance": {
        "conditions": {
            "上新": "{{action}} == 上新",
            "清仓": "{{action}} == 清仓",
        },
        "default": "清仓",
        "new_slots": [],
        "why": "换季文案按动作类型分流（上新/清仓）",
    },
}

#: ⛔ **明确不改的轮子**（记录原因，写进报告）
NOT_CHANGED = {
    "cs_store_faq": "条件依赖上游 LLM 输出（置信度字段），"
                    "引擎当前只输出 text/model，取不到结构化置信度 → "
                    "改后必然变量缺失 → 保持语义占位，走旧路径（行为不变）",
}


def _deep_copy(wf: dict) -> dict:
    import copy
    return copy.deepcopy(wf)


def apply_plan(spec: dict, plan: dict) -> dict:
    """
    ⭐ **把改造计划应用到一份规格副本**（不动原规格）

    返回改造后的 dict
    """
    wf = _deep_copy(spec)
    # ① 新增入参（若需要）
    _have = {str(s.get("key")) for s in (wf.get("slots") or [])}
    for ns in (plan.get("new_slots") or []):
        if ns["key"] not in _have:
            wf.setdefault("slots", []).append(dict(ns))
            _have.add(ns["key"])

    # ② 分支条件 + is_default + 出口 handle
    for node in (wf.get("nodes") or []):
        if str(node.get("type")) != "branch":
            continue
        branches = node.get("branches") or []
        # ⭐ 给每条分支补**稳定语义 id**（从名称派生，不复用 value）
        #   ⛔ 2026-11-26 实测踩到：用 value（l2/l3/l4）当 id
        #      → 条件映射表按语义 id（light/mid/heavy）写 → 匹配不上
        #      → 条件没被替换 → 动态路由 False（改造看似成功实则无效）
        _ids = []
        for i, br in enumerate(branches):
            # ⭐ id 用 value（预制规格里 value 就是下游节点 id → 天然唯一稳定）
            bid = str(br.get("value") or "").strip() or _slugify(
                br.get("name") or f"b{i}")
            if not bid:
                bid = f"b{i}"
            _base = bid
            _k = 1
            while bid in _ids:
                _k += 1
                bid = f"{_base}_{_k}"
            br["id"] = bid
            _ids.append(bid)
        # 应用新条件
        _cond = plan.get("conditions") or {}
        for br in branches:
            _bname = str(br.get("name") or "")
            if _bname in _cond:
                br["condition"] = _cond[_bname]
        # 标记默认兜底
        _default = plan.get("default")
        for br in branches:
            if str(br.get("name") or "") == _default:
                br["is_default"] = True
            elif "is_default" in br:
                br.pop("is_default", None)
        # 出边补 source_handle（按分支 value/name 对应 target）
        _target_by = _map_targets(branches, wf)
        for e in (wf.get("edges") or []):
            if str(e.get("from") or "") != str(node.get("id") or ""):
                continue
            _to = str(e.get("to") or "")
            _handle = _target_by.get(_to)
            if _handle:
                e["source_handle"] = _handle
    return wf


def _slugify(text: str) -> str:
    import re
    s = re.sub(r"[^A-Za-z0-9_]+", "_", str(text or "")).strip("_").lower()
    return s or "b"


def _map_targets(branches: list, wf: dict) -> dict:
    """
    建立「下游节点 id → 分支 id」映射。

    ⭐ 按 `branches[].value` 匹配下游节点 id（预制规格里 value 就是节点 id）
    """
    out: dict[str, str] = {}
    for br in branches:
        bid = str(br.get("id") or "")
        val = str(br.get("value") or "")
        if not val:
            continue
        for n in (wf.get("nodes") or []):
            if str(n.get("id") or "") == val:
                out[str(n.get("id") or "")] = bid
    return out


def main() -> int:
    store = get_asset_store()
    changed: list[str] = []
    failed: list[tuple[str, list[str]]] = []

    for spec in WHEELS:
        aid = str(spec.get("id") or "")
        plan = BRANCH_PLAN.get(aid)
        if not plan:
            continue
        # ① 改造副本
        new_wf = apply_plan(spec, plan)
        # ② 守卫校验（保存级 + 上架级）
        chk = dict(new_wf)
        chk["status"] = "draft"
        v = validate_workflow(chk, for_listing=True)
        if not v["ok"]:
            failed.append((aid, v["errors"]))
            print(f"  ❌ {aid}: {v['errors'][:2]}")
            continue
        # ③ 落盘（保留原 status / 溯源 / 行业）
        cur = store.load(aid)
        if not cur:
            failed.append((aid, ["库里找不到该轮子"]))
            continue
        for _k in ("status", "provenance", "output_provenance",
                   "industries", "scene", "tags", "created_at"):
            if _k in cur:
                new_wf[_k] = cur[_k]
        # 溯源里的 imported_at 保留
        if isinstance(cur.get("provenance"), dict):
            new_wf["provenance"] = dict(cur["provenance"])
        try:
            store.save(new_wf)
            changed.append(aid)
            print(f"  ✅ {aid:<26} {plan['why']}")
        except Exception as e:
            failed.append((aid, [str(e)]))
            print(f"  ❌ {aid}: {e}")

    print(f"\n改造完成 {len(changed)} 套，失败 {len(failed)} 套")
    if failed:
        print("\n失败明细：")
        for aid, errs in failed:
            print(f"  ❌ {aid}: {errs[:2]}")
        return 1
    print("\n未改动（保持语义占位，行为不变）：")
    for aid, why in NOT_CHANGED.items():
        print(f"  · {aid:<26} {why}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
