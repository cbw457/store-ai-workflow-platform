# -*- coding: utf-8 -*-
"""
做事清单（待办 · 运行中 · 历史任务）
====================================

⭐ 对应《需求基线》页面 2｜做事清单

  · 按状态分组：**待启动 / 执行中 / 已完成 / 异常**
  · 每条任务：任务名称、关联工具/行业包、时间、状态；可查看详情
  · 严格租户隔离（只看自己租户）
  · 只读，不改业务数据

⭐ **状态映射**（库里实际值 → 清单分组）
  · running            → 执行中
  · pending / queued   → 待启动
  · done / ok / success→ 已完成
  · failed / error     → 异常
  · blocked            → 异常（合规闸/付费墙拦截）
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KB = ROOT / "07_知识库"
PLATFORM_DB = KB / "platform.sqlite"

# ⭐ 商家端可见性过滤（单一事实源 · 2026-11-27）
from merchant_visibility import merchant_provenance  # noqa: E402

#: ⭐ **状态映射**（库值 → 清单分组）
STATUS_GROUPS = {
    "running": "running",
    "pending": "pending",
    "queued": "pending",
    "waiting": "pending",
    "done": "done",
    "ok": "done",
    "success": "done",
    "succeeded": "done",
    "failed": "error",
    "error": "error",
    "blocked": "error",
    "timeout": "error",
}

#: ⭐ **四个分组**（固定顺序）
GROUPS = ["pending", "running", "done", "error"]

GROUP_LABELS = {
    "pending": "待启动",
    "running": "执行中",
    "done": "已完成",
    "error": "异常",
}

#: ⭐ **智能体 → 中文任务名**（读智能体注册表，避免硬编码）
_AGENT_NAMES: dict[str, str] = {}
_AGENT_LOCK = threading.Lock()


def _agent_names() -> dict[str, str]:
    """⭐ 智能体中文名（带缓存；失败则回落 id）。"""
    global _AGENT_NAMES
    with _AGENT_LOCK:
        if _AGENT_NAMES:
            return _AGENT_NAMES
    out: dict[str, str] = {}
    try:
        # ⛔ 2026-11-25 实测踩到：`agent_registry` **没有** `list_agents`
        #   → ImportError 被 except 吞掉 → 中文名映射永远是空
        #   → 清单里显示 `daily_ops` / `groupon` 这种内部 ID
        #   → 商家完全看不懂
        # ✅ 正确 API：`get_registry().all()` 返回 AgentCard 对象
        from agent_registry import get_registry
        reg = get_registry()
        for card in reg.all():
            aid = getattr(card, "id", "") or ""
            if aid:
                out[aid] = (getattr(card, "name", "") or
                            getattr(card, "desc", "") or aid)
    except Exception:
        pass

    # ⛔ 兜底：直接从 agent.yaml 读 `name:`（注册表读不到时）
    if not out:
        try:
            import yaml
            tpl = ROOT / "03_智能体模板"
            for y in tpl.glob("*/agent.yaml"):
                try:
                    d = yaml.safe_load(y.read_text(encoding="utf-8")) or {}
                except Exception:
                    continue
                aid = str(d.get("id") or y.parent.name)
                nm = str(d.get("name") or "")
                if aid and nm:
                    out[aid] = nm
        except Exception:
            pass
    with _AGENT_LOCK:
        _AGENT_NAMES = out
    return out


def _task_title(payload: dict, agent_id: str) -> str:
    """
    ⭐ **任务名称**

    优先级：
      1) payload 里的 task_title / title
      2) inputs 里的商家原始诉求（截断）
      3) 智能体中文名
    """
    for k in ("task_title", "title", "name"):
        v = payload.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()[:40]
    inputs = payload.get("inputs") or payload.get("input") or {}
    if isinstance(inputs, dict):
        for k in ("text", "query", "message", "需求", "原文", "user_text"):
            v = inputs.get(k)
            if isinstance(v, str) and v.strip():
                return v.strip().replace("\n", " ")[:40]
    names = _agent_names()
    return names.get(agent_id, agent_id or "未命名任务")


def _pack_of(payload: dict, agent_id: str) -> str:
    """⭐ 关联行业包（payload 里的 pack_id / 来自能力包）。"""
    for k in ("pack_id", "pack"):
        v = payload.get(k)
        if isinstance(v, str) and v.strip():
            return v
    try:
        from pack_mount import get_mount
        pk = get_mount().get_pack_by_agent(agent_id) if hasattr(
            get_mount(), "get_pack_by_agent") else None
        if pk:
            return pk.get("id", "")
    except Exception:
        pass
    return ""


class TaskList:
    """
    ⭐ **做事清单**

    ⛔ 只读 `platform.sqlite` 的 `agent_runs`
    ⛔ 严格租户隔离（WHERE tenant = ?）
    """

    def __init__(self, db_path: Path | None = None):
        self.db_path = Path(db_path) if db_path else PLATFORM_DB
        self._local = threading.local()

    def _c(self) -> sqlite3.Connection:
        con = getattr(self._local, "con", None)
        if con is None:
            con = sqlite3.connect(str(self.db_path), timeout=10,
                                  check_same_thread=False)
            con.row_factory = sqlite3.Row
            self._local.con = con
        return con

    def close(self):
        try:
            con = getattr(self._local, "con", None)
            if con is not None:
                con.close()
                self._local.con = None
        except Exception:
            pass

    # ══════════════════════════════════════════════════════════════
    #  列表（按分组）
    # ══════════════════════════════════════════════════════════════
    def list(self, tenant: str, limit: int = 200) -> dict:
        """
        ⭐ **做事清单（按状态分组）**

        返回：`{"groups": {"pending": [...], "running": [...],
                          "done": [...], "error": [...]}}`
        """
        # ⛔ 租户必填 + 严格隔离
        if not tenant:
            return {"ok": False, "error": "必须指定租户"}

        try:
            rows = self._c().execute(
                "SELECT run_id, agent_id, status, created_at, finished_at, "
                "duration, payload FROM agent_runs "
                "WHERE tenant=? ORDER BY created_at DESC LIMIT ?",
                (tenant, int(limit))).fetchall()
        except Exception as e:
            return {"ok": False, "error": f"读取失败：{e}"}

        groups: dict[str, list] = {g: [] for g in GROUPS}
        names = _agent_names()

        for r in rows:
            try:
                payload = json.loads(r["payload"] or "{}")
            except Exception:
                payload = {}
            if not isinstance(payload, dict):
                payload = {}

            raw = str(r["status"] or "").lower()
            group = STATUS_GROUPS.get(raw, "error")
            agent_id = str(r["agent_id"] or "")
            created = float(r["created_at"] or 0)
            finished = float(r["finished_at"] or 0)

            item = {
                "run_id": r["run_id"],
                "title": _task_title(payload, agent_id),
                "agent_id": agent_id,
                "agent_name": names.get(agent_id, agent_id),
                "pack_id": _pack_of(payload, agent_id),
                "status": raw,
                "group": group,
                "group_label": GROUP_LABELS[group],
                "created_at": created,
                "finished_at": finished,
                "duration": float(r["duration"] or 0),
                "has_detail": bool(payload),
            }
            # ⛔ 输出只带必要字段，**不带 payload**（商家端不需要原始输入）
            groups[group].append(item)

        # 每个分组内按时间倒序；待启动/执行中优先
        for g in GROUPS:
            groups[g].sort(key=lambda x: -x["created_at"])

        return {
            "ok": True,
            "tenant": tenant,
            "groups": [
                {"key": g, "label": GROUP_LABELS[g],
                 "count": len(groups[g]), "items": groups[g]}
                for g in GROUPS
            ],
            "total": sum(len(v) for v in groups.values()),
        }

    # ══════════════════════════════════════════════════════════════
    #  详情
    # ══════════════════════════════════════════════════════════════
    def detail(self, tenant: str, run_id: str) -> dict:
        """
        ⭐ **任务详情**

        ⛔ 同样严格租户隔离（WHERE tenant=? AND run_id=?）
        """
        if not tenant:
            return {"ok": False, "error": "必须指定租户"}
        try:
            r = self._c().execute(
                "SELECT * FROM agent_runs WHERE tenant=? AND run_id=?",
                (tenant, run_id)).fetchone()
        except Exception as e:
            return {"ok": False, "error": f"读取失败：{e}"}
        if not r:
            return {"ok": False, "error": "任务不存在"}
        try:
            payload = json.loads(r["payload"] or "{}")
        except Exception:
            payload = {}
        if not isinstance(payload, dict):
            payload = {}

        agent_id = str(r["agent_id"] or "")
        raw = str(r["status"] or "").lower()
        group = STATUS_GROUPS.get(raw, "error")

        # ⛔ 只给商家该看的字段（**不给内部 notes / gate_result 细节**）
        outputs = payload.get("outputs") or {}
        reply = ""
        if isinstance(outputs, dict):
            reply = str(outputs.get("reply") or outputs.get("text")
                        or outputs.get("summary") or "")
        steps = payload.get("steps") or []
        simple_steps = []
        for s in steps:
            if isinstance(s, dict):
                simple_steps.append({
                    "name": str(s.get("name") or s.get("capability")
                                or s.get("step") or "步骤"),
                    "status": str(s.get("status") or ""),
                    "detail": str(s.get("detail") or s.get("desc") or "")[:120],
                })

        return {
            "ok": True,
            "task": {
                "run_id": r["run_id"],
                "title": _task_title(payload, agent_id),
                "agent_id": agent_id,
                "agent_name": _agent_names().get(agent_id, agent_id),
                "pack_id": _pack_of(payload, agent_id),
                "status": raw,
                "group": group,
                "group_label": GROUP_LABELS[group],
                "created_at": float(r["created_at"] or 0),
                "finished_at": float(r["finished_at"] or 0),
                "duration": float(r["duration"] or 0),
            },
            "reply": reply[:2000],
            "steps": simple_steps,
            # ⛔⛔⛔ **商家端只给最终业务结果**（2026-11-27 决策层裁决）
            #   → 分支决策 / 内部路由过程 / 审计日志 **不下发商家端**
            #   → 内部数据**落库原样保留**，中控管理员后台照常可查
            #   → 过滤规则单一事实源：merchant_visibility.py
            "provenance": merchant_provenance(payload.get("provenance") or {}),
        }


_TL: TaskList | None = None


def get_tasklist() -> TaskList:
    global _TL
    if _TL is None:
        _TL = TaskList()
    return _TL
