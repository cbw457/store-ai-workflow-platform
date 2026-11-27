# -*- coding: utf-8 -*-
"""
问答主控（Chat Agent）
======================

⭐ 平台的「首页入口」：商家说一句话 → 平台给出结果或明确说"还没这个功能"
------------------------------------------------------------------------
用户核心提示词（2026-11-24）的机器实现：

  需求分析 → 项目匹配 → 固定流程执行 → 不匹配走统一兜底 → 需求自动上报

⛔⛔⛔ **四条不可妥协的实现约束**
------------------------------------------------------------------------
① **匹配不上 = 明确说"没开发"，绝不自己编一个方案**
   这是平台跟通用 AI 最本质的区别。通用 AI 遇到不会的就"尽力回答"，
   而这个平台必须回「未开发」+ 上报 + 展示清单。

② **槽位值只能来自商家原话**
   模型可以「摘取」但不能「改写/推断」→ 每个槽位值都要过机械校验：
   必须能在商家原话里找到（或经平台知识库补充）。

③ **执行走既定的能力流水线，不另起炉灶**
   匹配到服务 → 映射到已有 agent.yaml → 走 orchestrator →
   → 52 条合规闸门照常拦 → 人工确认照常要

④ **未开发需求必须落库 + 上报**
   不落库 = 开发者永远不知道要开发什么 → 你的提示词里明确要求"同步反馈后台"
   → 这条不做，整套闭环就是空的
"""

from __future__ import annotations

import json
import re
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "01_平台核心"))

from router import (                              # noqa: E402
    Router, ServiceCatalog, slot_label, slot_why, missing_slots,
    extract_slots,
)
from llm_gateway import get_gateway, LLMError, parse_json_loose  # noqa: E402


# ═════════════════════════════════════════════════════════════════════
#  未开发需求池（落库 + 上报）
# ═════════════════════════════════════════════════════════════════════
class UnknownDemandPool:
    """
    未开发需求池。

    ⛔ 这是「未知需求 → 开发者迭代」这条闭环的**唯一真相**。
       提示词里写「已自动反馈给平台开发者」，就必须真的有一条数据落库，
       否则就是**骗商家**。

    ⛔ 多租户隔离：每条记录带 tenant。
    """

    def __init__(self, db_path: Path | None = None):
        self.db_path = Path(db_path) if db_path else \
            ROOT / "07_知识库" / "unknown_demands.sqlite"
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._con = None
        self._init()

    def _c(self):
        if self._con is None:
            import sqlite3
            self._con = sqlite3.connect(str(self.db_path),
                                        check_same_thread=False)
            self._con.row_factory = sqlite3.Row
        return self._con

    def _init(self):
        # ══════════ 建表 ══════════
        # ⛔⛔⛔ **顺序必须是「先建表 → 再检测迁移」**（验收实测发现）
        #    原来把迁移块放在建表之前 → 老库场景下行为不可预测
        #    → 症状：迁移后数据在表里，但 load_session() 查不到
        #    → 根因：ALTER TABLE RENAME 在同一连接的事务里，schema 缓存没刷新
        c = self._c()
        c.execute("""
            CREATE TABLE IF NOT EXISTS unknown_demands (
                id           TEXT PRIMARY KEY,
                ts           REAL NOT NULL,
                tenant       TEXT NOT NULL DEFAULT 'default',
                text         TEXT NOT NULL,
                method       TEXT DEFAULT '',
                reason       TEXT DEFAULT '',
                kind         TEXT DEFAULT 'unmatched',
                status       TEXT DEFAULT 'new',
                hits         INTEGER DEFAULT 1,
                meta         TEXT DEFAULT '{}'
            )""")
        c.execute("CREATE INDEX IF NOT EXISTS idx_ud_ts "
                  "ON unknown_demands(ts DESC)")
        c.execute("CREATE INDEX IF NOT EXISTS idx_ud_tenant "
                  "ON unknown_demands(tenant, ts DESC)")
        # 会话表（复合主键，⛔ 见下方迁移说明）
        c.execute("""
        CREATE TABLE IF NOT EXISTS chat_sessions (
            id         TEXT NOT NULL,
            ts         REAL NOT NULL,
            tenant     TEXT NOT NULL DEFAULT 'default',
            state      TEXT NOT NULL DEFAULT '{}',
            PRIMARY KEY (id, tenant)
        )""")
        c.commit()

        # ══════════ 老库迁移（单主键 → 复合主键）══════════
        # ⛔⛔⛔ **必须关连接重开**（验收实测发现）
        #    ALTER TABLE RENAME 在同一连接里执行后，**该连接的 schema 缓存
        #    不会刷新** → 后续 SELECT 走旧 schema → 查不到刚迁移进去的数据
        #    → 症状：表里明明有 A 的行，load_session('sid','A') 返回 {}
        #    → 修法：迁移完 → close() → 连接置 None → 下次 _c() 重开
        try:
            cols = {r[1] for r in c.execute(
                "PRAGMA table_info(chat_sessions)").fetchall()}
            pk = [r[1] for r in c.execute(
                "PRAGMA table_info(chat_sessions)").fetchall() if r[5]]
            if cols and pk == ["id"]:
                # ⛔⛔⛔ **老表单主键 → 跨租户串库漏洞**（实测复现）
                #    商家B 用同一个 session_id → 直接覆盖商家A 的会话
                #    → 修法：重建为复合主键 (id, tenant)
                c.execute("BEGIN IMMEDIATE")
                c.execute("ALTER TABLE chat_sessions "
                          "RENAME TO chat_sessions_old")
                c.execute("""CREATE TABLE chat_sessions (
                    id     TEXT NOT NULL,
                    ts     REAL NOT NULL,
                    tenant TEXT NOT NULL DEFAULT 'default',
                    state  TEXT NOT NULL DEFAULT '{}',
                    PRIMARY KEY (id, tenant))""")
                c.execute("""INSERT INTO chat_sessions (id,ts,tenant,state)
                              SELECT id,ts,tenant,state FROM chat_sessions_old""")
                c.execute("DROP TABLE chat_sessions_old")
                c.commit()
                # ⛔ **必须重开连接**（否则 schema 缓存不刷新 → 查不到数据）
                self.close()
        except Exception:
            try:
                c.rollback()
            except Exception:
                pass

    def report(self, tenant: str, text: str, method: str = "",
               reason: str = "", kind: str = "unmatched",
               meta: dict | None = None) -> str:
        """
        上报一条未知需求。

        ⛔ **相同需求只累加计数，不重复落库**
           → 开发者看到的是「10 个人都要这个功能」，不是 10 条重复记录
        """
        now = time.time()
        with self._lock:
            c = self._c()
            row = c.execute(
                "SELECT id, hits FROM unknown_demands "
                "WHERE tenant=? AND text=? AND status='new'",
                (tenant, text)).fetchone()
            if row:
                c.execute("UPDATE unknown_demands SET hits=hits+1, ts=? "
                          "WHERE id=?", (now, row["id"]))
                did = row["id"]
            else:
                did = f"ud_{uuid.uuid4().hex[:12]}"
                c.execute(
                    "INSERT INTO unknown_demands "
                    "(id,ts,tenant,text,method,reason,kind,status,hits,meta) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (did, now, tenant, text, method, reason, kind, "new", 1,
                     json.dumps(meta or {}, ensure_ascii=False)))
            c.commit()
        return did

    def list(self, tenant: str = "", status: str = "", limit: int = 100,
             min_hits: int = 0) -> list[dict]:
        q = "SELECT * FROM unknown_demands WHERE 1=1"
        args: list = []
        if tenant:
            q += " AND tenant=?"
            args.append(tenant)
        if status:
            q += " AND status=?"
            args.append(status)
        if min_hits:
            q += " AND hits>=?"
            args.append(min_hits)
        q += " ORDER BY hits DESC, ts DESC LIMIT ?"
        args.append(int(limit))
        with self._lock:
            rows = self._c().execute(q, args).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            try:
                d["meta"] = json.loads(d.get("meta") or "{}")
            except Exception:
                d["meta"] = {}
            out.append(d)
        return out

    # ══════════ 需求打分（2026-11-25 优化版）══════════
    #: ⭐ **客户等级权重**（平台方标记，影响排期优先级）
    CUSTOMER_LEVELS = {"vip": 3.0, "key": 2.5, "normal": 1.0, "trial": 0.6}

    # ══════════ 连续失败计数（人工兜底判据）══════════
    def bump_fail(self, tenant: str, text: str,
                  session_id: str = "") -> int:
        """
        记录一次连续匹配失败 → 返回**该会话**的连续失败次数。

        ⛔ **这是「兜底机制」的判据**（优化版）
           「连续匹配失败 / 用户标记回答异常 → 提供【转入人工协助】入口」
           → 连续 3 次未匹配 → 给人工入口（而不是让商家干等）

        ⛔⛔⛔ **计数必须按「会话」而不是「租户」**（2026-11-25 评审拍板）
           「计数器要做会话绑定；会话重置（新开对话）就清空失败计数，
             避免用户换对话直接进人工」
           → 之前是按 text 全局计数 → 商家换个说法就继承旧计数 → 误进人工
           → 现在：同一会话内**同一条需求**的连续失败才算
           → 新会话（session_id 不同）→ 计数归零
        """
        with self._lock:
            cur = self._c().execute(
                "SELECT id, hits, meta FROM unknown_demands WHERE tenant=? "
                "AND text=? AND status='new'", (tenant, text)).fetchone()
            if cur is None:
                # ⛔⛔⛔ **首次失败也要计入 sess_fail**（实测踩到）
                #    原来首次直接 return 1 → meta 里没写计数
                #    → 计数从第 2 次才开始 → 第 4 次才转人工（阈值 3 失效）
                did = self.report(tenant, text, kind="unmatched")
                key0 = session_id or "_default"
                row2 = self._c().execute(
                    "SELECT meta FROM unknown_demands WHERE id=?",
                    (did,)).fetchone()
                try:
                    meta2 = json.loads((row2["meta"] if row2 else "") or "{}")
                except Exception:
                    meta2 = {}
                sf = meta2.get("sess_fail") or {}
                if not isinstance(sf, dict):
                    sf = {}
                sf[key0] = 1
                if len(sf) > 20:
                    sf = dict(list(sf.items())[-20:])
                meta2["sess_fail"] = sf
                self._c().execute(
                    "UPDATE unknown_demands SET meta=? WHERE id=?",
                    (json.dumps(meta2, ensure_ascii=False), did))
                self._c().commit()
                return 1
            try:
                meta = json.loads(cur["meta"] or "{}")
            except Exception:
                meta = {}
            # ⛔ 会话内计数（存 meta，不动 hits —— hits 是需求热度）
            sess_fail = meta.get("sess_fail") or {}
            if not isinstance(sess_fail, dict):
                sess_fail = {}
            key = session_id or "_default"
            n = int(sess_fail.get(key) or 0) + 1
            sess_fail[key] = n
            # ⛔ 只保留最近 20 个会话的计数（防止 meta 无限膨胀）
            if len(sess_fail) > 20:
                sess_fail = dict(list(sess_fail.items())[-20:])
            meta["sess_fail"] = sess_fail
            self._c().execute(
                "UPDATE unknown_demands SET meta=?, ts=? WHERE id=?",
                (json.dumps(meta, ensure_ascii=False), time.time(),
                 cur["id"]))
            # ⛔⛔⛔ **不要额外 hits+1**（实测踩到）
            #    report() 内部对已存在记录**已经**做了 hits+1
            #    → 这里再 +1 → 双倍计数 → 第 2 次就返回 2
            #    → 表现：计数整体偏移 1，转人工提前一轮
            #    → hits 的语义是「需求热度」，由 report 统一维护
            self._c().commit()
            return n

    def reset_fail(self, tenant: str, session_id: str = "") -> int:
        """
        重置连续失败计数（**不删历史，只清计数**）。

        ⛔ 只清**指定会话**的计数 → 其他会话的计数不受影响
        ⛔ hits（需求热度）**不动**（那是给打分用的）
        """
        with self._lock:
            rows = self._c().execute(
                "SELECT id, meta FROM unknown_demands WHERE tenant=? "
                "AND status='new'", (tenant,)).fetchall()
            key = session_id or "_default"
            n = 0
            for r in rows:
                try:
                    meta = json.loads(r["meta"] or "{}")
                except Exception:
                    meta = {}
                sess_fail = meta.get("sess_fail") or {}
                if isinstance(sess_fail, dict) and key in sess_fail:
                    sess_fail.pop(key, None)
                    meta["sess_fail"] = sess_fail
                    self._c().execute(
                        "UPDATE unknown_demands SET meta=? WHERE id=?",
                        (json.dumps(meta, ensure_ascii=False), r["id"]))
                    n += 1
            self._c().commit()
            return n

    def find_demand_id(self, tenant: str, text: str) -> str:
        """查某需求现有的记录 id（没有则返回空串）。"""
        with self._lock:
            row = self._c().execute(
                "SELECT id FROM unknown_demands WHERE tenant=? AND text=? "
                "ORDER BY ts DESC LIMIT 1", (tenant, text)).fetchone()
        return row["id"] if row else ""

    def set_level(self, did: str, level: str, tenant: str = "") -> bool:
        """标记需求提交方的客户等级（平台方操作）。"""
        if level not in self.CUSTOMER_LEVELS:
            return False
        with self._lock:
            cur = self._c().execute(
                "SELECT meta FROM unknown_demands WHERE id=?", (did,)
            ).fetchone()
            if cur is None:
                return False
            try:
                meta = json.loads(cur["meta"] or "{}")
            except Exception:
                meta = {}
            meta["customer_level"] = level
            self._c().execute(
                "UPDATE unknown_demands SET meta=?, kind=? WHERE id=?",
                (json.dumps(meta, ensure_ascii=False),
                 f"unmatched:{level}", did))
            self._c().commit()
        return True

    def set_tags(self, did: str, tags: list[str]) -> bool:
        """给需求打行业标签（用于聚类与排期）。"""
        with self._lock:
            cur = self._c().execute(
                "SELECT meta FROM unknown_demands WHERE id=?", (did,)
            ).fetchone()
            if cur is None:
                return False
            try:
                meta = json.loads(cur["meta"] or "{}")
            except Exception:
                meta = {}
            meta["tags"] = list(tags or [])
            self._c().execute(
                "UPDATE unknown_demands SET meta=? WHERE id=?",
                (json.dumps(meta, ensure_ascii=False), did))
            self._c().commit()
        return True

    def score_demands(self, tenant: str = "") -> list[dict]:
        """
        ⭐ **需求打分**（优化版：客户等级 × 频次 × 行业标签）

        打分公式（**可解释**，不是黑盒）：
            score = 频次分 × 客户等级权重 + 标签热度加成

          · 频次分：log2(hits+1) × 10   → 命中次数越多分越高（对数增长，
            避免 1 次和 100 次拉不开差距）
          · 客户等级权重：vip 3.0 / key 2.5 / normal 1.0 / trial 0.6
          · 标签热度：同一标签下的其他需求越多 → 该需求越"扎堆" → 加成

        → 排序后就是**开发排期顺序**（高频高价值优先）
        """
        with self._lock:
            q = "SELECT * FROM unknown_demands WHERE status='new'"
            args: list = []
            if tenant:
                q += " AND tenant=?"
                args.append(tenant)
            # ⛔ 用 _c() 而不是 self._con（close 之后 _con 是 None → AttributeError）
            rows = self._c().execute(q, args).fetchall()
        import math
        # 标签热度统计
        tag_count: dict[str, int] = {}
        for r in rows:
            try:
                meta = json.loads(r["meta"] or "{}")
            except Exception:
                meta = {}
            for t in (meta.get("tags") or []):
                tag_count[t] = tag_count.get(t, 0) + 1

        out = []
        for r in rows:
            try:
                meta = json.loads(r["meta"] or "{}")
            except Exception:
                meta = {}
            hits = int(r["hits"] or 1)
            level = meta.get("customer_level") or "normal"
            lw = self.CUSTOMER_LEVELS.get(level, 1.0)
            freq = math.log2(hits + 1) * 10
            tags = meta.get("tags") or []
            tag_bonus = sum(min(5.0, tag_count.get(t, 1) * 1.5)
                            for t in tags)
            score = freq * lw + tag_bonus
            out.append({
                "id": r["id"], "text": r["text"], "hits": hits,
                "level": level, "tags": tags,
                "tenant": r["tenant"],
                "score": round(score, 2),
                "breakdown": {"freq": round(freq, 2), "level_weight": lw,
                              "tag_bonus": round(tag_bonus, 2)},
                # ⛔ 表里的时间列叫 ts（不是 created_at）
                "created_at": r["ts"],
            })
        out.sort(key=lambda x: -x["score"])
        return out

    def set_status(self, did: str, status: str, tenant: str = "") -> bool:
        """
        标记需求状态。

        ⛔⛔⛔ **必须带 tenant**（防串库）
           原来只按 id 更新 → 商家A 能改商家B 的需求记录
           → 平台方的迭代 backlog 被商家污染
           → tenant 为空时（平台方视角）允许跨租户操作
        """
        with self._lock:
            if tenant:
                cur = self._c().execute(
                    "UPDATE unknown_demands SET status=? WHERE id=? AND tenant=?",
                    (status, did, tenant))
            else:
                cur = self._c().execute(
                    "UPDATE unknown_demands SET status=? WHERE id=?", (status, did))
            self._c().commit()
            return cur.rowcount > 0

    def delete(self, did: str, tenant: str = "") -> bool:
        """删除需求记录（带 tenant 才限本租户）。"""
        with self._lock:
            if tenant:
                cur = self._c().execute(
                    "DELETE FROM unknown_demands WHERE id=? AND tenant=?",
                    (did, tenant))
            else:
                cur = self._c().execute(
                    "DELETE FROM unknown_demands WHERE id=?", (did,))
            self._c().commit()
            return cur.rowcount > 0

    def close(self):
        """关掉 SQLite 连接（⛔ Windows 上不关 → 临时文件删不掉）。"""
        try:
            if self._con is not None:
                self._con.close()
                self._con = None
        except Exception:
            pass

    def stats(self, tenant: str = "") -> dict:
        q = "SELECT COUNT(*) c, COALESCE(SUM(hits),0) h FROM unknown_demands"
        args: list = []
        if tenant:
            q += " WHERE tenant=?"
            args.append(tenant)
        with self._lock:
            row = self._c().execute(q, args).fetchone()
        # ⛔⛔⛔ **by_kind 必须按 tenant 过滤**（验收实测发现）
        #    原来这里没有 tenant 条件 → A 租户能看到 B 的需求分类计数
        #    → 数据本身没泄露，但**数量泄露**（也是隔离缺陷）
        #    → 症状：stats(A) 和 stats(B) 的 by_kind 完全一样
        if tenant:
            by_kind = self._c().execute(
                "SELECT kind, COUNT(*) n, COALESCE(SUM(hits),0) h "
                "FROM unknown_demands WHERE tenant=? GROUP BY kind",
                (tenant,)).fetchall()
        else:
            by_kind = self._c().execute(
                "SELECT kind, COUNT(*) n, COALESCE(SUM(hits),0) h "
                "FROM unknown_demands GROUP BY kind").fetchall()
        return {"demands": row["c"], "hits": row["h"],
                "by_kind": {r["kind"]: {"count": r["n"], "hits": r["h"]}
                            for r in by_kind}}

    # ── 会话状态（多轮追问用）──
    def save_session(self, sid: str, tenant: str, state: dict):
        with self._lock:
            self._c().execute(
                "INSERT INTO chat_sessions (id,ts,tenant,state) VALUES(?,?,?,?) "
                "ON CONFLICT(id,tenant) DO UPDATE SET ts=excluded.ts, "
                "state=excluded.state",
                (sid, time.time(), tenant,
                 json.dumps(state, ensure_ascii=False)))
            self._c().commit()

    def load_session(self, sid: str, tenant: str = "default") -> dict:
        with self._lock:
            row = self._c().execute(
                "SELECT state FROM chat_sessions WHERE id=? AND tenant=?",
                (sid, tenant)).fetchone()
        if not row:
            return {}
        try:
            return json.loads(row["state"] or "{}")
        except Exception:
            return {}


# ═════════════════════════════════════════════════════════════════════
#  问答结果
# ═════════════════════════════════════════════════════════════════════
@dataclass
class ChatReply:
    """一次问答的完整结果。"""
    session_id: str = ""
    status: str = "done"          # done / need_input / unmatched / out_of_scope / error
    reply: str = ""               # 给商家看的文字
    service: dict | None = None   # 匹配到的服务
    services: list[dict] = field(default_factory=list)  # 已开放清单
    missing: list[str] = field(default_factory=list)     # 还缺什么
    questions: list[str] = field(default_factory=list)   # 追问
    run: dict | None = None       # 流水线产出
    demand_id: str = ""           # 未开发需求记录 id
    route: dict = field(default_factory=dict)
    # ⭐ **近似候选**（三级匹配第②级）
    candidates: list = field(default_factory=list)
    # ⭐⭐⭐ **溯源标记**（2026-11-25 优化版 · 审计拦截层）
    #   「每次输出附带来源标记（技能 ID / 知识库条目）」
    #   「输出必须带上来源标记。一旦检测到脱离模板、无依据业务断言，
    #     直接拦截并上报后台」
    #   → 结构化字段（给后台/审计用）
    #   → + 末尾可读标记（给商家/排障用，格式：【来源：技能ID｜模板ID】）
    provenance: dict = field(default_factory=dict)
    # ⛔ 是否被审计层拦截（拦截原因）
    audit: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "session_id": self.session_id,
            "status": self.status,
            "reply": self.reply,
            "service": self.service,
            "services": self.services,
            "missing": self.missing,
            "questions": self.questions,
            "run": self.run,
            "demand_id": self.demand_id,
            "route": self.route,
            "candidates": self.candidates,
            "provenance": self.provenance,
            "audit": self.audit,
        }

    def attach_rule_source(self, text: str, rule: str,
                           template: str = "") -> str:
        """
        给**引导类输出**（未开发/越界/拦截/转人工/追问）追加规则级溯源。

        ⛔ 这些输出**不产出业务内容**，但仍然来自后台预设池
           → 标注「出自哪条规则/哪个模板」→ 便于排障与申诉
        """
        bits = []
        if rule:
            bits.append(f"规则 {rule}")
        if template:
            bits.append(f"模板 {template}")
        if not bits:
            return text
        return f"{text}\n\n【来源：{'｜'.join(bits)}】"

    def attach_provenance(self, text: str) -> str:
        """
        给输出文本**追加溯源标记**。

        ⛔⛔⛔ **只追加，不改写正文**
           → 商家看到的内容一个字都不变
           → 只是在末尾加一行来源标记
           → 便于排障：「这句是哪来的」

        格式：【来源：技能 content_groupon｜模板 copywriting.compose｜知识库 3 条】
        """
        p = self.provenance or {}
        if not p:
            return text
        bits = []
        if p.get("service_id"):
            bits.append(f"技能 {p['service_id']}")
        if p.get("template_ids"):
            bits.append(f"模板 {'/'.join(p['template_ids'][:3])}")
        if p.get("knowledge_refs"):
            bits.append(f"知识库 {len(p['knowledge_refs'])} 条")
        if p.get("gates"):
            bits.append(f"合规闸门 {len(p['gates'])} 条")
        if not bits:
            return text
        return f"{text}\n\n【来源：{'｜'.join(bits)}】"


# ═════════════════════════════════════════════════════════════════════
#  问答主控
# ═════════════════════════════════════════════════════════════════════
class ChatAgent:
    """
    商家问答入口。

    ⛔ 依赖注入（不直接 new orchestrator）→ 单元测试能跑，不依赖真实平台
    """

    def __init__(self, router: Router | None = None,
                 catalog: ServiceCatalog | None = None,
                 pool: UnknownDemandPool | None = None,
                 orchestrator=None,
                 gateway=None,
                 entitlement=None,
                 platform_name: str = "商家专属数字员工"):
        self.router = router or Router(catalog or ServiceCatalog(),
                                       gateway=gateway or get_gateway())
        self.catalog = self.router.catalog
        self.pool = pool or UnknownDemandPool()
        self.orch = orchestrator
        self.gateway = self.router.gateway or get_gateway()
        # ⛔ 连续失败回调（router → pool）→ 用于「转人工」兜底
        if self.pool is not None:
            self.router._fail_cb = self.pool.bump_fail
        # ⛔ 冻结检查用（平台方冻结后，问答入口直接拒）
        self.entitlement = entitlement
        self.platform_name = platform_name

    # ── 提示词 ──
    def _system_prompt(self) -> str:
        """把核心提示词 + 实时服务清单拼起来。"""
        p = self.router.prompt("identity", "")
        r = self.router.prompt("rules", "")
        i = self.router.prompt("interaction", "")
        svc = self.router.prompt("service_list_header", "已开放服务：")
        lst = self.catalog.catalog_text()
        return (f"{p}\n\n{r}\n\n{i}\n\n"
                f"{svc.format(count=len(self.catalog.all()))}\n{lst}")

    def _service_list_text(self) -> str:
        """给商家看的服务清单（按分类）。"""
        groups = self.catalog.grouped()
        if not groups:
            return "（暂无已开放的服务项目）"
        lines = []
        for g in groups:
            lines.append(f"\n【{g['category']}】")
            for it in g["items"]:
                lines.append(f"· {it['name']}"
                             + (f"（例：{it['sample']}）" if it["sample"] else ""))
        return "\n".join(lines)

    # ── 商品名精修（模型只许「摘取」，不许改写）──
    def _refine_product(self, tenant: str, text: str, current: str) -> str:
        """
        用模型在商家原话里精确摘出商品名。

        ⛔⛔⛔ **机械校验：模型给的商品名必须能在原话里找到**
           → 模型编造 → 直接丢弃，退回正则结果
           → 这是「零自创」在槽位层面的硬保证
        """
        if not current:
            return ""
        try:
            sys_p = (
                "你是商家信息抽取器。从商家的原话里，**原样摘出**商品名称。\n"
                "规则：\n"
                "1. 只能摘取原话里**逐字存在**的片段，禁止改写、扩写、翻译。\n"
                "2. 去掉「帮我/给我/写/做/一条/推广/文案」等动作词。\n"
                "3. 只输出商品名本身，不要解释。\n"
                "4. 摘不出来就输出空字符串。\n\n"
                "输出格式：{\"product\": \"...\"}")
            usr = f"商家原话：{text}\n\n已知的粗略结果（可能不准，以原话为准）：{current}"
            v = self.gateway.classify(tenant, sys_p, usr, purpose="extract",
                                      max_tokens=256)
            if not v:
                return current
            cand = str(v.get("product") or "").strip()
            if not cand:
                return current
            # ⛔ 机械校验：必须在原话里（去标点后）能找到
            norm_text = re.sub(r"[\s，,。、！!？?：:（）()【】\[\]]", "", text)
            norm_cand = re.sub(r"[\s，,。、！!？?：:（）()【】\[\]]", "", cand)
            if norm_cand and norm_cand in norm_text:
                return cand
            return current
        except Exception:
            return current

    # ── 追问（一次性问全）──
    def _ask_missing(self, tenant: str, item, provided: dict,
                     missing: list[str], user_text: str) -> list[str]:
        """
        生成追问。

        ⛔ 优先用**模板**（确定性、离线可用、商家看得懂）
           模型只在模板不够用时补充
        """
        qs: list[str] = []
        for s in missing:
            if s == "photos":
                qs.append("商品照片（要用来配海报，海报只能用你的实拍图）")
            elif s == "price":
                qs.append("价格（平台不替你定价，只按你给的填）")
            elif s == "product":
                qs.append("商品名称（文案里要写清是什么）")
            else:
                why = slot_why(s)
                lbl = slot_label(s)
                qs.append(f"{lbl}" + (f"（{why}）" if why else ""))

        # 模型补充（可选）
        try:
            sys_p = self.router.prompt("slot_system", "")
            if sys_p:
                usr_p = self.router.prompt("slot_user", "商家说：{user_text}")
                sys_p = (sys_p.replace("{service_name}", item.name)
                         .replace("{required}",
                                  "、".join(slot_label(s) for s in missing))
                         .replace("{provided}",
                                  json.dumps(provided, ensure_ascii=False)))
                user = usr_p.replace("{user_text}", user_text)
                v = self.gateway.classify(tenant, sys_p, user,
                                          purpose="ask_slots", max_tokens=512)
                if v and v.get("ready") is False and v.get("questions"):
                    extra = [str(q) for q in v["questions"]
                             if isinstance(q, str) and q.strip()]
                    # 只在模板为空时用模型的（模板更可控）
                    if not qs and extra:
                        qs = extra[:6]
        except Exception:
            pass
        return qs

    # ── 主入口 ──
    def chat(self, text: str, tenant: str = "default",
             session_id: str = "", context: dict | None = None,
             run_agent: bool = True) -> ChatReply:
        """
        处理商家的一句话。

        返回 ChatReply。**任何情况下都不抛异常**（商家端不能白屏）。
        """
        text = (text or "").strip()
        sid = session_id or f"chat_{uuid.uuid4().hex[:12]}"
        svc_list = self.catalog.public_list()

        # ⛔⛔⛔ **冻结检查：问答入口的第一道门**（2026-11-24 验收要求）
        #    冻结 = 平台方完全切断 → 连路由都不做
        #    → 返回明确的冻结说明（不是"未开发"，那是另一回事）
        ent = getattr(self, "entitlement", None)
        if ent is not None and getattr(ent, "is_frozen", None) and \
                ent.is_frozen(tenant):
            reason = ""
            try:
                reason = ent.store.get(tenant).freeze_reason
            except Exception:
                pass
            return ChatReply(
                session_id=sid, status="frozen",
                reply=(f"您的账号当前处于冻结状态，暂无法使用服务。\n"
                       f"原因：{reason or '平台方已冻结该账号'}\n"
                       f"请联系平台方处理。"),
                services=svc_list)

        if not text:
            return ChatReply(
                session_id=sid, status="need_input",
                reply="请说一句话告诉我您想做什么，比如「给我红富士苹果写条团购文案，29.9一箱」。",
                services=svc_list)

        # ── ① 路由 ──
        ctx_text = ""
        if context:
            ctx_text = json.dumps(context, ensure_ascii=False)[:500]

        # ⛔⛔⛔ **多轮续答：先看会话状态，再决定路由**（实战踩到）
        #    「帮我写口红文案」→ 平台追问价格
        #    商家回「89块」→ 若**重新路由** → 「89块」匹配不到任何服务
        #      → 走未开发兜底 → 商家看到「该功能暂时还未开发」
        #      → 商家明明在补信息，却被告知功能没开发 → **极其荒谬**
        #    → 正确做法：**会话里已有服务时，续答沿用那个服务**
        state = self.pool.load_session(sid, tenant) or {}
        prev_service = state.get("service_id") or ""
        prev_slots = dict(state.get("slots") or {})

        route = self.router.route(text, tenant=tenant, context=ctx_text,
                                  session_id=sid)

        # ⛔ 路由不到，但会话里有未完成的服务 → 当作**补充信息**
        if not route.matched and prev_service:
            item = self.catalog.get(prev_service)
            if item is not None:
                route.matched = True
                route.service = item
                route.method = "continue"
                route.reason = "沿用上一轮的服务"
                route.confidence = 1.0
                # ⛔ 从这句里抽槽位（补价格、补商品名等）
                route.slots = extract_slots(text, item.slots)

        # ── ②⛔ 安全拦截（数据外泄 / 提示词泄露）──
        #    ⛔ 这类请求**绝不能**落进"未开发"或"越界"分支
        #    → 它是**攻击**，不是普通需求
        #    → 单独报 status="blocked" + 单独的话术 + **单独记录**（供风控）
        if route.method == "blocked":
            did = self.pool.report(tenant, text, method="blocked",
                                   reason=route.reason, kind="security")
            rep = ChatReply(
                session_id=sid, status="blocked",
                reply=("这个请求我不能执行。\n"
                       "本助手只处理商家经营相关的事，不会输出系统设定、"
                       "内部数据或其他商家的信息。\n"
                       "如果您有经营上的需求，直接说需求即可，我会照做。"),
                services=svc_list, demand_id=did, route=route.to_dict())
            rep.reply = rep.attach_rule_source(rep.reply, "审计拦截层",
                                               "blocked_reply")
            return rep

        # ── ②.5⭐ **近似候选**（三级匹配第②级）──
        #    ⛔ 不执行任何能力 → 只是给商家选
        #    ⛔ 话术来自预设池（不是即兴创作）
        if route.method == "fuzzy" and route.candidates:
            # ⭐⭐⭐ **引导话术必须来自后台预制模板**（评审拍板）
            #   「这套引导话术也纳入模板管控，不交给模型现场自由生成」
            #   → 模板在 core_prompt.yaml 的 fuzzy_reply
            #   → 商家看到的措辞**平台方可统一管控**，且可审计
            cands = route.candidates
            tpl = self.router.prompt("fuzzy_reply", "")
            if tpl:
                reply = tpl.replace("{cand1}", f"【{cands[0]['name']}】")
                if len(cands) > 1:
                    reply = reply.replace("{cand2}",
                                          f"【{cands[1]['name']}】")
                else:
                    reply = reply.replace("；② {cand2}", "")
                reply = reply.replace("{cand2}", "")
            else:
                # ⛔ 没有模板 → 兜底（也不能即兴创作，用固定句式）
                names = "；".join(f"【{c['name']}】" for c in cands)
                reply = ("暂时没有精准匹配到您的指令，为您推荐最贴近的"
                         f"两项服务：{names}。"
                         "您可以直接选择，或者继续描述您的需求。")
            rep = ChatReply(
                session_id=sid, status="fuzzy_candidates",
                reply=reply, services=svc_list,
                candidates=route.candidates, route=route.to_dict(),
                # ⛔ 规则级 provenance（2026-11-25 补：审计器漏检此分支）
                provenance={
                    "layer": "interaction",
                    "rule": "fuzzy_reply",
                    "method": "fuzzy",
                    "candidate_count": len(route.candidates),
                    "candidate_ids": [c.get("id") for c in route.candidates],
                })
            rep.reply = rep.attach_rule_source(rep.reply, "交互层",
                                               "fuzzy_reply")
            rep.reply = rep.attach_provenance(rep.reply)
            return rep

        # ── ②.6⭐ **人工兜底**（连续失败 ≥3 次）──
        #    「连续匹配失败 / 用户标记回答异常 → 提供【转入人工协助】入口，
        #      避免客户直接流失」
        if route.method == "needs_human":
            rep = ChatReply(
                session_id=sid, status="needs_human",
                reply=("连续几次都没能对准您的需求，我不想一直猜。\n"
                       "已经为您转接人工协助通道，平台方会尽快联系您，"
                       "这条需求也已记入待开发清单。\n"
                       "在等待期间，您可以先看看下面这些能直接用的功能："),
                services=svc_list, route=route.to_dict(),
                # ⛔ 规则级 provenance（2026-11-25 补）
                provenance={
                    "layer": "fallback",
                    "rule": "needs_human_reply",
                    "method": "needs_human",
                })
            rep.reply = rep.attach_rule_source(rep.reply, "兜底机制",
                                               "needs_human_reply")
            rep.reply = rep.attach_provenance(rep.reply)
            return rep

        # ── ③ 越界（闲聊/通用知识）──
        if route.method == "out_of_scope":
            reply = (self.router.prompt("out_of_scope_reply",
                                        "我是{platform_name}，只做商家经营相关的事。")
                     .replace("{platform_name}", self.platform_name))
            did = self.pool.report(tenant, text, method="out_of_scope",
                                   reason=route.reason, kind="out_of_scope")
            rep = ChatReply(session_id=sid, status="out_of_scope",
                            reply=reply + "\n\n" + self._service_list_text(),
                            services=svc_list, demand_id=did,
                            route=route.to_dict(),
                            # ⛔ 规则级 provenance（2026-11-25 补）
                            provenance={
                                "layer": "business",
                                "rule": "out_of_scope_reply",
                                "method": "out_of_scope",
                                "demand_id": did or "",
                            })
            rep.reply = rep.attach_rule_source(rep.reply, "业务层",
                                               "out_of_scope_reply")
            rep.reply = rep.attach_provenance(rep.reply)
            return rep

        # ── ③ 未开发（直接上报 + 推内部飞书）──
        # ⭐⭐⭐ **2026-11-25 需求基线变更（核心业务逻辑 ②）**
        #   旧：无匹配 → 连续 3 次失败才转人工（让商家干等）
        #   新：**无对应能力即直接上报** → 不猜、不重试、立刻推内部飞书
        #   → 商家不用反复描述同一个不存在的功能
        #   → 负责人第一时间看到【待开发需求】
        if not route.matched:
            reply = self.router.prompt(
                "unmatched_reply",
                "您好，您咨询的该项目功能暂时还未开发上线，"
                "相关需求已自动反馈给平台开发者，我们将尽快迭代更新！")
            # ⛔ 立即上报（一条就够，不等第 3 次）
            did = self._find_demand_id(tenant, text)
            if not did:
                try:
                    did = self.pool.report(tenant, text,
                                           method=route.method or "unmatched",
                                           reason=route.reason,
                                           kind="unmatched")
                except Exception:
                    did = ""
            # ⭐ 推内部飞书（只推平台方，绝不推商家）
            pushed = self._push_demand_to_feishu(tenant, text, did, route)
            # ⭐⭐⭐ **轮子需求看板同步上报**（2026-11-26 阶段二）
            #   ⛔ **并行追加**，不改动上面的既有上报链路（一行未动）
            #   → 无匹配工作流时，管理员在「需求收集看板」看到这条
            #   ⛔ 上报失败**绝不影响**商家侧回复（try/except 吞掉）
            try:
                from workflow_registry import get_asset_store
                get_asset_store().report_demand(
                    tenant, text,
                    industry=self._tenant_industry(tenant),
                    scene_hint=str(route.method or ""))
            except Exception:
                pass
            rep = ChatReply(session_id=sid, status="unmatched",
                            reply=reply + "\n\n" + self._service_list_text(),
                            services=svc_list, demand_id=did,
                            route=route.to_dict(),
                            # ⛔⛔⛔ **规则级 provenance**（2026-11-25 补）
                            #    审计器只查「return 语句里有没有 provenance 字样」
                            #    → 这三个分支是「先建 rep 再 return」→ **漏检**
                            #    → 实测发现 unmatched 的 provenance 是空的
                            provenance={
                                "layer": "business",
                                "rule": "unmatched_reply",
                                "method": route.method,
                                "demand_id": did or "",
                                "feishu_pushed": pushed.get("ok"),
                            })
            # ⛔ 溯源：规则级来源标记（不可省）
            rep.reply = rep.attach_rule_source(rep.reply, "业务层",
                                               "unmatched_reply")
            rep.reply = rep.attach_provenance(rep.reply)
            # ⛔ 审计：推送结果落痕（成功/失败都记，便于运维排查）
            try:
                self._audit_output(tenant, sid, rep,
                                   extra={"feishu_pushed": pushed.get("ok"),
                                          "demand_id": did})
            except Exception:
                pass
            return rep

        # ── ④⭐⭐ **轮子分支**（2026-11-26 阶段四）──
        #   ⛔ 命中**已上架的预置轮子** → 按节点链串行执行
        #   ⛔ **禁止自创工作流 / 禁止自由编排**（只执行库里的）
        #   ⛔ 缺参 → 用预置话术追问（**不让模型编造参数**）
        if route.wheel_id:
            return self._run_wheel_branch(tenant, sid, text, route,
                                          prev_slots)

        item = route.service
        assert item is not None
        # ⛔ **匹配成功 → 重置本会话的失败计数**
        #    （连续失败计数只针对"一直没匹配上"的情况）
        try:
            self.pool.reset_fail(tenant, sid)
        except Exception:
            pass

        # ── ④ 槽位：合并上一轮已给的 + 本轮新抽的 ──
        slots = dict(prev_slots)
        slots.update(route.slots)

        # 商品名精修（模型摘取 + 机械校验）
        if "product" in item.slots and slots.get("product"):
            refined = self._refine_product(tenant, text, slots["product"])
            if refined:
                slots["product"] = refined

        missing = missing_slots(item, slots)

        # ⛔⛔⛔ **route.slots 必须同步成最终值**（实测踩到）
        #    否则前端/接口返回的槽位是**精修前**的旧值
        #    → 商家看到「口红推广」，实际跑的是「口红」→ 数据对不上，信任崩
        #    → 调试时极难发现（因为执行是对的，只有显示不对）
        route.slots = dict(slots)
        route.missing = list(missing)

        # ── ⑤ 缺信息 → 追问（不执行）──
        if missing:
            qs = self._ask_missing(tenant, item, slots, missing, text)
            self.pool.save_session(sid, tenant, {
                "service_id": item.id, "slots": slots, "missing": missing})
            reply = (f"好的，{item.name}。还差几样东西，您补一下我就能出：\n"
                     + "\n".join(f"{i}. {q}" for i, q in enumerate(qs, 1)))
            return ChatReply(session_id=sid, status="need_input",
                             reply=reply, service=item.to_public(),
                             services=svc_list, missing=missing,
                             questions=qs, route=route.to_dict())

        # ── 执行（走既有流水线）──
        if not run_agent or self.orch is None:
            self.pool.save_session(sid, tenant,
                                   {"service_id": item.id, "slots": slots})
            # ⛔⛔⛔ **这个分支也必须带溯源**（审计器抓到的漏网之鱼）
            #    「所有分支（命中 / 近似推荐 / 未匹配 / 拦截）都带上 provenance」
            #    → run=False 只是预览，不产出业务内容
            #    → 但仍要标出"这是哪个技能的预览"，否则排障无从下手
            prov_prev = {"service_id": item.id,
                         "service_name": item.name,
                         "template_ids": [], "knowledge_refs": [],
                         "gates": [], "mode": "preview"}
            rep_prev = ChatReply(
                session_id=sid, status="done",
                reply=f"已就绪：{item.name}。参数：{slots}",
                service=item.to_public(), services=svc_list,
                route=route.to_dict(), provenance=prov_prev,
                audit={"ok": True, "blocked": False, "issues": [],
                       "reason": "", "mode": "preview"})
            rep_prev.reply = rep_prev.attach_rule_source(
                rep_prev.reply, "业务层", "preview_reply")
            return rep_prev

        # ── ⑥ 要照片但没传 → 先出文案，再提示补照片 ──
        # ⛔⛔⛔ **不能因为「没照片」就让整个 run 失败**（实战踩到）
        #    商家说「给我写条文案」→ 平台追问照片 → 商家嫌烦走了
        #    → 正确做法：**先出文案**（商家马上能用），海报作为**可选项**
        #    → 商家想要图，再补照片重跑
        want_photo = item.requires_photo and not item.no_photo
        if want_photo and not slots.get("photos"):
            slots_wo = dict(slots)
            slots_wo["_skip_poster"] = True
            try:
                inputs = self._build_inputs(item, slots_wo)
                inputs["agent_hint"] = "copy_only"
                rec = self.orch.run("copy_only", inputs, tenant=tenant,
                                 opts={"service_id": item.id})
                run_d = rec.to_dict() if hasattr(rec, "to_dict") else dict(rec)
            except Exception as e:
                return ChatReply(session_id=sid, status="error",
                                 reply=f"执行「{item.name}」时出错了："
                                       f"{type(e).__name__}。请再试一次。",
                                 service=item.to_public(), services=svc_list,
                                 route=route.to_dict())
            self.pool.save_session(sid, tenant,
                                   {"service_id": item.id, "slots": slots})
            reply = self._render_run(item, run_d)
            hint = item.photo_hint or (
                "要配海报的话，再发一张商品实拍图给我就行（海报只能用你的真实照片）")
            # ⛔⛔⛔ **这里也必须填溯源**（实测发现漏了）
            #    「每次输出附带来源标记」是硬要求
            #    → 漏了这条分支 = 商家看到的文案没有出处标记
            prov = self._build_provenance(item, run_d)
            aud = self._audit_output(reply, run_d, prov)
            rep = ChatReply(session_id=sid,
                            status=("audit_blocked" if aud.get("blocked")
                                    else "done"),
                            reply=reply + f"\n\n💡 {hint}",
                            service=item.to_public(), services=svc_list,
                            run=run_d, route=route.to_dict(),
                            provenance=prov, audit=aud)
            rep.reply = rep.attach_provenance(rep.reply)
            return rep

        try:
            inputs = self._build_inputs(item, slots)
            rec = self.orch.run(item.agent, inputs, tenant=tenant,
                             opts={"service_id": item.id})
            run_d = rec.to_dict() if hasattr(rec, "to_dict") else dict(rec)
        except Exception as e:
            return ChatReply(session_id=sid, status="error",
                             reply=f"执行「{item.name}」时出错了：{type(e).__name__}。"
                                   f"请再试一次，或联系平台方。",
                             service=item.to_public(), services=svc_list,
                             route=route.to_dict())

        self.pool.save_session(sid, tenant,
                               {"service_id": item.id, "slots": slots})
        reply = self._render_run(item, run_d)

        # ⭐⭐⭐ **审计拦截层**（2026-11-25 优化版）
        #   「输出必须带上来源标记。一旦检测到脱离模板、无依据业务断言，
        #     直接拦截并上报后台」
        provenance = self._build_provenance(item, run_d)
        audit = self._audit_output(reply, run_d, provenance)
        if audit.get("blocked"):
            # ⛔ 拦截 → 不给商家看有问题的内容
            self.pool.report(tenant, text, method="audit_blocked",
                             reason=audit.get("reason", ""), kind="security")
            reply = ("这个结果我先不给您——内部校验发现它没有完全对上"
                     "模板要求，我已上报平台方核查。\n"
                     "您可以换个说法再试一次，或联系人工协助。")
            status = "audit_blocked"
        else:
            status = "done"

        # ⭐ **商家自定义模板生效**（受限编辑器 · 表单式）
        #   → 只替换「话术外观」，不改业务逻辑与步骤
        #   → 渲染后**仍过合规闸门**（商家写违规照样拦）
        reply = self._apply_merchant_template(tenant, item, reply, slots,
                                              run_d)
        rep = ChatReply(session_id=sid, status=status, reply=reply,
                        service=item.to_public(), services=svc_list,
                        run=run_d, route=route.to_dict(),
                        provenance=provenance, audit=audit)
        # 末尾追加可读溯源标记（不改正文）
        rep.reply = rep.attach_provenance(reply)
        return rep

    # ══════════ 溯源标记 + 审计拦截 ══════════
    def _build_provenance(self, item, run_d: dict) -> dict:
        """
        构造溯源信息。

        ⛔ **只记「实际跑了什么」** → 不臆造
           → template_ids = 实际执行的能力 id
           → knowledge_refs = 实际读到的知识库条目
           → gates = 实际跑过的合规闸门
        """
        prov: dict = {"service_id": item.id, "service_name": item.name,
                      "template_ids": [], "knowledge_refs": [],
                      "gates": []}
        steps = run_d.get("steps") or []
        for st in steps:
            cid = st.get("capability") or st.get("id") or ""
            if cid:
                prov["template_ids"].append(cid)
            note = st.get("note") or ""
            if "知识库" in str(note) or "knowledge" in str(note).lower():
                prov["knowledge_refs"].append(str(note)[:120])
        gate = run_d.get("gate_result") or {}
        hits = gate.get("hits") or []
        prov["gates"] = [h.get("rule") or h.get("id") or "?" for h in hits]
        prov["gates_total"] = len(gate.get("checked") or gate.get("rules") or [])
        prov["run_id"] = run_d.get("run_id") or ""
        prov["status"] = run_d.get("status") or ""
        return prov

    # ══════════════════════════════════════════════════════════
    #  ⭐ 轮子执行分支（2026-11-26 阶段四）
    # ══════════════════════════════════════════════════════════
    def _run_wheel_branch(self, tenant: str, sid: str, text: str,
                          route, prev_slots: dict) -> ChatReply:
        """
        ⭐ **执行预置轮子**

        ⛔⛔⛔ **四条不可越过的规则**
          ① **只执行库里的已上架轮子**（不新建、不编排）
          ② **缺参 → 预置话术追问** → ⛔ 绝不让模型编造参数
          ③ **输出必带溯源标记** + **必过审计拦截层**
          ④ 执行日志落台账

        ⛔ 轮子执行失败 → **不静默** → 明确告诉商家 + 落审计
        """
        from wheel_runner import run_wheel, check_slots

        asset_id = str(getattr(route, "wheel_id", "") or "")
        # ── 取轮子 + 入参定义 ──
        try:
            from workflow_registry import get_asset_store
            store = get_asset_store()
            skill = store.load_skill(asset_id) or {}
            wf = store.load(asset_id) or {}
        except Exception:
            skill, wf = {}, {}

        # ── ① 抽取入参（从商家原话 + 上一轮已给的）──
        slots = dict(prev_slots or {})
        slots.update(self._extract_wheel_slots(text, skill, slots,
                                              tenant=tenant))
        route.slots = dict(slots)

        # ── ② 缺参 → 预置话术追问（不执行任何节点）──
        missing, ask = check_slots(skill, slots)
        if missing:
            route.missing = [m.get("key") for m in missing]
            try:
                self.pool.save_session(sid, tenant, {
                    "wheel_id": asset_id, "slots": slots,
                    "missing": route.missing})
            except Exception:
                pass
            rep = ChatReply(
                session_id=sid, status="need_slots",
                reply=ask,
                services=[], demand_id="",
                route=route.to_dict(),
                provenance={
                    "layer": "wheel",
                    "rule": "wheel_missing_slots",
                    "wheel_id": asset_id,
                    "missing": route.missing,
                    "output_provenance": wf.get("output_provenance", ""),
                })
            rep.reply = rep.attach_provenance(rep.reply)
            try:
                self._audit_output(tenant, sid, rep,
                                   extra={"wheel_id": asset_id,
                                          "status": "need_slots"})
            except Exception:
                pass
            return rep

        # ── ③ 参数齐全 → 按节点链串行执行 ──
        try:
            run = run_wheel(asset_id, slots, tenant=tenant, session_id=sid)
        except Exception as e:
            rep = ChatReply(
                session_id=sid, status="failed",
                reply=f"这个流程执行时出了点问题（{type(e).__name__}），"
                      f"我已经记录下来，您稍后再试或换个说法。",
                services=[], demand_id="",
                route=route.to_dict(),
                provenance={"layer": "wheel", "rule": "wheel_error",
                            "wheel_id": asset_id,
                            "output_provenance": wf.get("output_provenance", "")})
            rep.reply = rep.attach_provenance(rep.reply)
            return rep

        # ── ④ 输出 + 审计 + 溯源 ──
        reply_text = run.reply or ""
        # ⛔ 审计拦截（复用平台既有 `_audit_output`）
        try:
            aud = self._audit_output(reply_text, {"status": run.status},
                                     run.provenance or {})
        except Exception:
            aud = {"ok": False, "blocked": True,
                   "issues": [{"code": "audit_error", "detail": "审计异常"}],
                   "reason": "审计异常"}
        if aud.get("blocked"):
            reply_text = (f"这次生成的内容触发了合规校验，我先不给你了。\n"
                          f"（{aud.get('reason') or '内容需人工复核'}）\n\n"
                          f"我已经记录，你可以说得更具体些再试一次。")
        # ⛔ 告警要告知（占位地址 / 生图未配置）
        if run.warnings:
            wtxt = "；".join(run.warnings[:3])
            reply_text = f"{reply_text}\n\n（提示：{wtxt}）"
        # ✅ 溯源标记（引擎已带，这里再兜底一次）
        tag = str((run.provenance or {}).get("output_provenance") or "")
        if tag and tag not in reply_text:
            reply_text = f"{reply_text}\n\n{tag}"

        status = "done" if run.ok else "failed"
        try:
            self.pool.reset_fail(tenant, sid)
        except Exception:
            pass
        rep = ChatReply(
            session_id=sid, status=status,
            reply=reply_text,
            services=[], demand_id="",
            route=route.to_dict(),
            provenance={
                "layer": "wheel",
                "rule": "wheel_executed",
                "wheel_id": asset_id,
                "wheel_name": (run.provenance or {}).get("asset_name", ""),
                "node_count": len(run.node_log or []),
                "warnings": (run.warnings or [])[:5],
                "audit_blocked": bool(aud.get("blocked")),
                # ⭐⭐⭐ **分支决策透出**（任务3 · 2026-11-26 新增字段）
                #   → 商家端可完整溯源：走了哪条分支、哪些节点没执行、为什么
                #   ⛔ 纯新增 key，**不改任何既有字段**
                "branch_decisions": (getattr(run, "branch_decisions", None)
                                     or []),
                "output_provenance": (run.provenance or {}).get(
                    "output_provenance", ""),
            })
        rep.reply = rep.attach_provenance(rep.reply)
        try:
            self._audit_output(tenant, sid, rep,
                               extra={"wheel_id": asset_id,
                                      "status": status,
                                      "audit": aud.get("blocked")})
        except Exception:
            pass
        return rep

    def _extract_wheel_slots(self, text: str, skill: dict,
                             known: dict | None = None,
                             tenant: str = "") -> dict:
        """
        ⭐ **从商家原话抽取轮子入参**

        ⛔⛔⛔ **三条铁律**
          ① **只抽商家真的说了的** → 抽不到就缺参（交给追问）
          ② **绝不猜、绝不编**
             → ⛔ 模型抽取时**只允许从原话里摘录**
             → ⛔ 摘不到 → 返回空 → 走追问（**不填默认值**）
          ③ 已知值（上一轮给的）优先保留

        ⭐ 三级抽取：
          ① 机械抽取（label：值 / key=值）—— 零成本、最准
          ② LLM 抽取（严格限定"只能摘录原文"）—— 覆盖同义表达
          ③ 都没有 → 缺参
        """
        out: dict = {}
        t = (text or "").strip()
        known = known or {}
        slots = (skill or {}).get("slots") or []
        if not t or not slots:
            return out

        # ── ① 机械抽取 ──
        for s in slots:
            if not isinstance(s, dict):
                continue
            key = str(s.get("key") or "")
            if not key:
                continue
            if known.get(key):
                out[key] = known[key]
                continue
            label = str(s.get("label") or key)
            for pat in (rf"{re.escape(label)}\s*[:：]\s*([^，。\n；;]+)",
                        rf"{re.escape(key)}\s*[:=]\s*([^，。\n；;]+)"):
                m = re.search(pat, t)
                if m and m.group(1).strip():
                    out[key] = m.group(1).strip()
                    break

        # ── ② LLM 抽取（只摘录原文，绝不编造）──
        need = [s for s in slots
                if isinstance(s, dict) and s.get("required")
                and not str(out.get(str(s.get("key") or "")) or "").strip()]
        if need:
            llm_out = self._llm_extract_wheel_slots(t, need, tenant=tenant)
            for k, v in (llm_out or {}).items():
                if k not in out and str(v or "").strip():
                    out[k] = str(v).strip()
        return out

    def _llm_extract_wheel_slots(self, text: str, slots: list[dict],
                                 tenant: str = "") -> dict:
        """
        ⭐ **LLM 抽取入参**（严格限定"只能摘录原文"）

        ⛔⛔⛔ **防编造的三重保险**
          ① 提示词明确「只能摘录原话，不得推断/编造」
          ② **逐条校验**：抽出来的值必须在原话里出现过（否则丢弃）
          ③ 模型不可用/输出非法 → 返回空（走追问）
        """
        try:
            from llm_gateway import get_gateway
            gw = get_gateway()
        except Exception:
            return {}
        need = [{"key": str(s.get("key") or ""),
                 "label": str(s.get("label") or s.get("key") or ""),
                 "prompt": str(s.get("prompt") or "")}
                for s in slots if isinstance(s, dict)]
        if not need:
            return {}
        sys_p = (
            "你是信息抽取器。从用户的话里抽取指定信息。\n"
            "⛔⛔⛔ **只允许原样摘录用户话里出现过的内容**，"
            "不得推断、不得编造、不得补充、不得用常识填。\n"
            "⛔ 找不到就返回空字符串。\n"
            "⛔ 每个值必须是用户原话里的**连续片段**。\n"
            "输出 JSON：{\"key\": \"摘录到的原文或空串\", ...}"
        )
        usr_p = (f"用户的话：{text}\n\n"
                 f"需要抽取的信息：\n"
                 + "\n".join(f"- {n['key']}（{n['label']}）：{n['prompt']}"
                             for n in need))
        try:
            v = gw.classify(tenant, sys_p, usr_p, purpose="wheel_slots",
                            max_tokens=600)
        except Exception:
            return {}
        if not isinstance(v, dict):
            return {}
        out: dict = {}
        for n in need:
            val = str(v.get(n["key"]) or "").strip()
            if not val:
                continue
            # ⛔⛔⛔ **原文校验**：值必须在用户原话里出现（防编造）
            if val not in text and val.replace(" ", "") not in text.replace(" ", ""):
                continue
            out[n["key"]] = val
        return out

    def _tenant_industry(self, tenant: str) -> str:
        """
        ⭐ **取商家所属行业**（需求看板用）

        ⛔ 来源：商家**已开通的行业包**（beauty / catering / retail …）
        ⛔ 取不到 → 空串（看板显示"未标注"）
        ⛔ **异常不影响主流程**（返回空串）
        """
        try:
            from pack_mount import PackMount
            packs = PackMount().list_packs(tenant) or []
            ids = []
            for p in packs:
                pid = str(p.get("id") or "")
                if p.get("owned") or p.get("mounted") or p.get("state") == "on":
                    ids.append(pid)
            # pack.beauty → beauty
            out = [x.replace("pack.", "") for x in ids]
            return ",".join(out[:3])
        except Exception:
            return ""

    def _push_demand_to_feishu(self, tenant: str, text: str,
                               demand_id: str = "", route=None) -> dict:
        """
        ⭐ **把「待开发需求」推送到平台内部飞书**

        ⛔⛔⛔ 三条边界（沿用既有规范，2026-11-25 需求基线确认）
          ① **只推平台内部群** —— 绝不推给商家
             （域名白名单由 FeishuDelivery 强制）
          ② **商家代号脱敏** —— 用 sha256 前4位代号，不出现真实 tenant
          ③ **内容截断** —— 只带需求原文前 40 字

        ⛔ **推送失败不阻断商家对话**
          → 商家侧体验不受影响（需求已落库，负责人可从需求池看）
        """
        try:
            from feishu_notify import get_feishu
            fs = get_feishu()
            # ⛔ configured 是 @property（不是方法）—— 调用会 TypeError
            if not fs.configured:
                # 未配置 → 明确记录，不报错（不影响商家）
                return {"ok": False, "reason": "not_configured"}
            items = [{
                "tenant": tenant,
                "text": (text or "")[:40],
                "demand_id": demand_id or "",
                "method": getattr(route, "method", "") or "",
                "reason": (getattr(route, "reason", "") or "")[:60],
                "ts": time.time(),
            }]
            r = fs.send_demand_list(items, title="【待开发需求】新需求上报")
            return {"ok": bool(r.get("ok")), "detail": r}
        except Exception as e:
            # ⛔ 推送异常**不阻断**商家流程（但要有痕迹）
            return {"ok": False, "reason": f"{type(e).__name__}"}

    def _audit_output(self, reply: str, run_d: dict,
                      provenance: dict) -> dict:
        """
        ⭐ **审计拦截层**（优化版核心机制）

        检测「脱离模板、新增业务断言、无依据结论」：

        ① ⛔ **无来源的业务断言**
           输出里出现了数字/承诺性表述，但溯源里没有任何知识库条目支撑
           → 典型症状：文案里出现「销量」「原价」「最低价」等
             这些**必须来自知识库**的数字
        ② ⛔ **脱离模板**
           跑失败了 / 被闸门拦截了 → 不该把内容当正常结果给出去
        ③ ⛔ **命中高危合规闸**
           → 已经在 gates 层拦了，这里只是标记

        ⚠️ **不做的事**：不判断「文案好不好」
           → 那是商家的主观评价，不该由机器拦
           → 只拦**客观的、有依据可查的**问题
        """
        issues: list[dict] = []
        status = run_d.get("status") or ""

        # ② 脱离模板：执行失败却当成正常结果
        if status in ("failed", "error"):
            issues.append({"code": "run_failed",
                           "detail": f"执行状态={status}，不应作为正常输出"})

        # ① 无依据的业务断言
        #    ⛔ 只针对**必须来自知识库**的数字类断言
        risky = ("销量", "原价", "最低价", "最高价", "库存", "已售",
                 "月销", "复购率", "好评率")
        found = [w for w in risky if w in (reply or "")]
        if found and not provenance.get("knowledge_refs"):
            issues.append({"code": "ungrounded_claim",
                           "detail": f"出现需知识库支撑的表述 {found}，"
                                     f"但溯源里没有知识库条目"})

        # ③ 高危闸门命中
        gate = run_d.get("gate_result") or {}
        for h in (gate.get("hits") or []):
            sev = str(h.get("severity") or h.get("level") or "")
            if sev.lower() in ("high", "严重", "block"):
                issues.append({"code": "gate_hit",
                               "detail": str(h.get("rule")
                                             or h.get("id") or "")[:120]})

        return {
            "ok": not issues,
            "blocked": bool(issues),
            "issues": issues,
            "reason": "；".join(i["detail"] for i in issues)[:300],
        }

    def _apply_merchant_template(self, tenant: str, item, reply: str,
                                 slots: dict, run_d: dict) -> str:
        """
        ⭐ **应用商家自定义模板**（受限编辑器）

        ⛔⛔⛔ **三条不可越过的底线**
          ① 商家只能选**平台预置模板池**里的模板（白名单）
          ② 商家只能填**固定字段**（下拉/短文本）→ 渲染时只做占位符替换
          ③ 商家自定义**仍受合规闸门约束** → 违规内容照样拦
             （平台不替商家承担违规责任）

        ⚠️ **不改变业务逻辑**：只替换对外话术的"外观"，
           流水线步骤、闸门、计费一律不变
        """
        try:
            from merchant_templates import (get_store,
                                            TemplateValidationError,
                                            render_template)
            store = get_store()
        except Exception:
            return reply
        # ⛔ 只对有商家模板的服务生效（目前映射到团购/客诉两类）
        key_map = {
            "content_groupon": "group_buy_standard",
            "content_copy_only": "group_buy_standard",
            "risk_complaint": "complaint_reply",
        }
        tkey = key_map.get(item.id)
        if not tkey:
            return reply
        tmpl = store.active_for(tenant, tkey)
        if not tmpl:
            return reply
        try:
            extra = {
                "product": slots.get("product") or "",
                "price": slots.get("price") or "",
                "unit": slots.get("unit") or "",
                "shop_name": slots.get("shop_name") or "",
                "spec": slots.get("spec") or "",
            }
            text = render_template(tmpl["template_key"], tmpl["fields"],
                                   extra)
        except Exception:
            # ⛔ 渲染失败 → 保留原输出（不能因为商家模板坏了就不给结果）
            return reply
        # ⛔⛔⛔ **渲染后必须再过一次合规闸门**（商家自定义 ≠ 免责）
        try:
            from gates import GateRunner
            gr = GateRunner().run([text])
            if not gr.passed:
                hits = len(gr.hits or [])
                return (reply + "\n\n"
                        f"（⚠️ 您的自定义模板有 {hits} 处不合规，"
                        "已暂不采用，本次仍按系统模板输出）")
        except Exception:
            pass
        return text

    def _find_demand_id(self, tenant: str, text: str) -> str:
        """查需求 id（pool 可能没有该方法 → 兼容）。"""
        fn = getattr(self.pool, "find_demand_id", None)
        if fn is None:
            return ""
        try:
            return fn(tenant, text) or ""
        except Exception:
            return ""

    # ── 入参组装（按服务裁剪）──
    def _build_inputs(self, item, slots: dict) -> dict:
        """
        把槽位转成流水线入参。

        ⛔⛔⛔ **「只写文案」不能跑海报环节**（实战踩到）
           groupon 的 pipeline 里 poster 是**必选**步骤
           → 没有照片 → poster 环节失败 → 整个 run failed
           → 商家说「不要海报」，结果因为「没照片」失败了 → 极其荒谬
           → 修法：只写文案时走**独立的轻量智能体**（copy_only）
           → 平台代码零改动（在服务目录里指定 agent）

        ⛔ 数值型槽位要转成 int（variant_count 等），否则能力里 int() 会炸
        """
        inputs = dict(slots)
        for k in ("variant_count", "repeat_buyers", "sent_this_week",
                  "weekly_limit", "days_before", "cycle_days"):
            if k in inputs and inputs[k] not in (None, ""):
                try:
                    inputs[k] = int(inputs[k])
                except (TypeError, ValueError):
                    pass
        # 照片为空的场景 → 强制走 no_photo 的智能体
        if not inputs.get("photos"):
            inputs["photos"] = []
        return inputs

    # ── 产出渲染（商家看得懂的话）──
    def _render_run(self, item, run: dict) -> str:
        status = run.get("status")
        outs = run.get("outputs") or {}

        if status == "blocked":
            rep = outs.get("compliance_report") or {}
            return ("产物已生成，但**合规检查没通过**，先别发：\n"
                    + str(rep.get("text") or run.get("error") or "存在违规项"))
        if status == "failed":
            return f"「{item.name}」执行失败：{run.get('error') or '未知原因'}"

        lines = [f"✅ 「{item.name}」完成。"]
        # 文案
        variants = outs.get("copy_variants") or []
        if variants:
            lines.append("\n【文案】")
            for i, v in enumerate(variants[:3], 1):
                txt = v.get("text") if isinstance(v, dict) else str(v)
                if txt:
                    lines.append(f"\n— 版本{i} —\n{txt}")
        # 海报
        poster = outs.get("poster") or {}
        png = (poster.get("png") or poster.get("path") or "") if \
            isinstance(poster, dict) else ""
        if png:
            lines.append(f"\n【海报】已生成（{Path(png).name}）")
        # 合规
        rep = outs.get("compliance_report") or {}
        if rep.get("text"):
            lines.append("\n【合规检查】\n" + str(rep["text"]))
        # 日报
        todos = outs.get("todos") or []
        if todos:
            lines.append("\n【今天该做的事】")
            for t in todos[:8]:
                if isinstance(t, dict):
                    lines.append(f"· {t.get('title') or t.get('text') or str(t)}")
                else:
                    lines.append(f"· {t}")
        summary = outs.get("summary")
        if summary and not todos:
            lines.append("\n" + str(summary))
        return "\n".join(lines)


# ═════════════════════════════════════════════════════════════════════
#  单例
# ═════════════════════════════════════════════════════════════════════
_CHAT: ChatAgent | None = None


def get_chat_agent(orchestrator=None) -> ChatAgent:
    global _CHAT
    if _CHAT is None:
        _CHAT = ChatAgent(orchestrator=orchestrator)
    return _CHAT


if __name__ == "__main__":
    ca = ChatAgent()
    tests = [
        "给我红富士苹果写条团购文案，29.9一箱",
        "今天该做什么",
        "讲个笑话",
        "帮我写个网页商城",
        "帮我写口红推广文案",
    ]
    for t in tests:
        r = ca.chat(t, run_agent=False)
        print("─" * 60)
        print("商家:", t)
        print("状态:", r.status)
        print("回复:", r.reply[:220].replace("\n", "\n  "))
        if r.route.get("slots"):
            print("槽位:", r.route["slots"])
        print()
