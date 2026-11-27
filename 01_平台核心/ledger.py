# -*- coding: utf-8 -*-
"""
台账 + 知识库（Ledger + Knowledge）
====================================

两件事，一份实现：

1. **台账**：每一次运行的完整证据链（输入/产出/闸门/成本/耗时）
   → 平台的价值主张之一是「可解释」→ 必须有据可查

2. **知识库**：沉淀「哪套写法有效」+ 业务事实
   → 这是「每天不一样」和「沉淀」这对矛盾的解法所在

⛔⛔⛔ **知识库为什么不能只是"存起来供检索"**
------------------------------------------------------------------------
RAG 是「存了 → 下次检索出来用」。
反馈闭环是「跑了 → 记结果 → 下次据此调整」。

用户要的是后者：
  - 老板点「好/不好」→ 记到某个**维度组合**上
  - 跑满 N 轮 → **好组合自动加权** → 下次优先用
  - → 沉淀的是**「维度 × 效果」的关系**，不是某段具体文案

所以这里有两类数据，分开存：
  - `knowledge_docs`  ：业务事实（商品参数/产地/分级/售后口径/品牌调性）→ 商家录
  - `knowledge_scores`：效果反馈（维度组合 → 得分）→ 老板点出来

⛔ 多租户隔离：每条数据都带 tenant，查询必须带 tenant 条件。
   （商家的实拍照是隐私，串户 = 事故）
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from contextlib import closing, contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB = ROOT / "07_知识库" / "platform.sqlite"

DDL = """
-- ══════════ 运行台账 ══════════
CREATE TABLE IF NOT EXISTS agent_runs (
    run_id      TEXT PRIMARY KEY,
    agent_id    TEXT NOT NULL,
    tenant      TEXT NOT NULL DEFAULT 'default',
    status      TEXT NOT NULL,
    created_at  REAL NOT NULL,
    finished_at REAL,
    duration    REAL,
    cost_yuan   REAL DEFAULT 0,
    confirmed   INTEGER DEFAULT 0,
    payload     TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_runs_tenant ON agent_runs(tenant, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_runs_agent  ON agent_runs(agent_id, created_at DESC);

-- ══════════ 成品库（人工确认后才有）══════════
CREATE TABLE IF NOT EXISTS agent_artifacts (
    id          TEXT PRIMARY KEY,
    run_id      TEXT NOT NULL,
    tenant      TEXT NOT NULL DEFAULT 'default',
    agent_id    TEXT NOT NULL,
    kind        TEXT NOT NULL,
    title       TEXT NOT NULL DEFAULT '',
    content     TEXT NOT NULL DEFAULT '',
    meta        TEXT NOT NULL DEFAULT '{}',
    rating      INTEGER,              -- 老板点的好/不好：1=好 0=不好 NULL=没评价
    rating_dim  TEXT NOT NULL DEFAULT '',  -- 用了哪套维度组合
    created_at  REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_art_tenant ON agent_artifacts(tenant, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_art_run    ON agent_artifacts(run_id);

-- ══════════ 业务事实（商家录，可随时改）══════════
CREATE TABLE IF NOT EXISTS knowledge_docs (
    id          TEXT PRIMARY KEY,
    tenant      TEXT NOT NULL DEFAULT 'default',
    category    TEXT NOT NULL,        -- product / origin / grade / storage / after_sales / tone
    key         TEXT NOT NULL,        -- 商品名 / 品牌名
    value       TEXT NOT NULL DEFAULT '',
    extra       TEXT NOT NULL DEFAULT '{}',
    source      TEXT NOT NULL DEFAULT 'merchant',  -- merchant / platform / ocr
    confirmed   INTEGER NOT NULL DEFAULT 1,
    created_at  REAL NOT NULL,
    updated_at  REAL NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_kdoc
    ON knowledge_docs(tenant, category, key);

-- ══════════ 知识库版本历史（2026-11-25 验收裁决 2）══════════
-- ⛔⛔⛔ **变更留痕 + 覆盖前快照 + 可回滚**
--   原来 upsert_doc 直接 ON CONFLICT DO UPDATE 覆盖旧值
--   → 商家改了产地/等级 → 旧值**永远消失** → 纠纷时拿不出原始记录
--   → 现在每次覆盖前先快照旧版本到本表
--   → 可 list_versions() 看历史 / rollback_doc() 回滚
CREATE TABLE IF NOT EXISTS knowledge_versions (
    id          TEXT PRIMARY KEY,
    tenant      TEXT NOT NULL DEFAULT 'default',
    doc_id      TEXT NOT NULL,
    category    TEXT NOT NULL,
    key         TEXT NOT NULL,
    value       TEXT NOT NULL DEFAULT '',
    extra       TEXT NOT NULL DEFAULT '{}',
    source      TEXT NOT NULL DEFAULT '',
    confirmed   INTEGER NOT NULL DEFAULT 1,
    version     INTEGER NOT NULL DEFAULT 1,
    is_current  INTEGER NOT NULL DEFAULT 0,   -- 1=当前生效版本
    created_at  REAL NOT NULL,
    snapshot_at REAL NOT NULL,                -- 快照产生时间（=被覆盖的时刻）
    snapshot_reason TEXT NOT NULL DEFAULT ''  -- 为什么被覆盖（变更标签）
);
CREATE INDEX IF NOT EXISTS idx_kv_tenant
    ON knowledge_versions(tenant, category, key, version DESC);
CREATE INDEX IF NOT EXISTS idx_kv_doc ON knowledge_versions(doc_id);

-- ══════════ 知识库变更日志（谁在什么时候改了什么）══════════
CREATE TABLE IF NOT EXISTS knowledge_changes (
    id          TEXT PRIMARY KEY,
    tenant      TEXT NOT NULL DEFAULT 'default',
    doc_id      TEXT NOT NULL,
    category    TEXT NOT NULL,
    key         TEXT NOT NULL,
    action      TEXT NOT NULL,        -- upsert / rollback / delete
    old_value   TEXT NOT NULL DEFAULT '',
    new_value   TEXT NOT NULL DEFAULT '',
    label       TEXT NOT NULL DEFAULT '',   -- 变更标签（商家/OCR/导入/回滚）
    actor       TEXT NOT NULL DEFAULT 'merchant',
    confirmed   INTEGER NOT NULL DEFAULT 1, -- 0=高危待二次确认
    created_at  REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_kc_tenant
    ON knowledge_changes(tenant, created_at DESC);

-- ══════════ 效果反馈（维度组合 → 得分）══════════
-- ⛔ 这是「沉淀」的核心表：
--    每个文案变体记录它用了哪些维度（钩子类型/句式/卖点顺序）
--    老板评价后 → 加权 → 下次优先用好组合
CREATE TABLE IF NOT EXISTS knowledge_scores (
    id          TEXT PRIMARY KEY,
    tenant      TEXT NOT NULL DEFAULT 'default',
    dim_key     TEXT NOT NULL,        -- 维度组合的指纹（hash）
    dims        TEXT NOT NULL DEFAULT '{}',   -- 维度明细 JSON
    good        INTEGER NOT NULL DEFAULT 0,
    bad         INTEGER NOT NULL DEFAULT 0,
    updated_at  REAL NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_kscore ON knowledge_scores(tenant, dim_key);

-- ══════════ 经验条目（返修归纳）══════════
CREATE TABLE IF NOT EXISTS agent_lessons (
    id          TEXT PRIMARY KEY,
    tenant      TEXT NOT NULL DEFAULT 'default',
    pattern     TEXT NOT NULL,
    scope       TEXT NOT NULL DEFAULT 'global',
    weight      REAL NOT NULL DEFAULT 1.0,
    evidence    TEXT NOT NULL DEFAULT '[]',
    created_at  REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_lesson_tenant ON agent_lessons(tenant, created_at DESC);
"""


class Ledger:
    """台账 + 知识库（同一份 SQLite）。"""

    def __init__(self, db_path: Path | None = None):
        self._con = None
        self.db = Path(db_path) if db_path else DEFAULT_DB
        self.db.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init()

    def close(self):
        """
        关掉 SQLite 连接。

        ⛔⛔⛔ **Windows 上必须关**（实测踩到）
           不关 → 文件被锁 → 临时目录删不掉 → 测试直接崩
           → 正式环境也一样：升级/迁移时无法替换数据库文件
        """
        try:
            if getattr(self, "_con", None) is not None:
                self._con.close()
                self._con = None
        except Exception:
            pass

    def _conn(self):
        """
        ⛔⛔⛔ **必须缓存连接**（2026-11-25 实测踩到）
           原来每次调用都 `sqlite3.connect(...)` 新建一个连接
           → 调用方拿到的连接**没人关** → Windows 上文件被锁
           → 临时目录删不掉 → 测试崩；正式环境也无法替换数据库文件
           → 修法：连接缓存在 self._con，close() 真关

        ⛔⛔⛔ **必须 check_same_thread=False**（2026-11-26 实测踩到）
           真实 HTTP 服务用 `ThreadingHTTPServer` → **每请求一个新线程**
           → 连接在 A 线程创建、B 线程拿来用 → sqlite 直接抛：
             "SQLite objects created in a thread can only be used in
              that same thread"
           → 症状：`/api/runs` `/api/knowledge/docs` 等台账接口
             **在真浏览器里 500**，但单元测试全绿（测试同线程）
           → 修法：`check_same_thread=False`
           ⛔ **安全性**：本类的所有访问都在 `self._lock`（RLock）内
              → 访问是串行的 → 不会有并发写同一连接的问题
        """
        if getattr(self, "_con", None) is None:
            con = sqlite3.connect(str(self.db), timeout=20,
                                  check_same_thread=False)
            con.row_factory = sqlite3.Row
            self._con = con
        return self._con

    @contextmanager
    def _tx(self):
        """
        ⛔⛔⛔ **必须显式提交**（2026-11-23 实测踩到）
        原来用 `with self._tx() as con:` ——
        closing() 只**关连接**，**不提交事务** → 写进去的数据没落盘
        → 现象：upsert 返回 id（看着成功了）→ 立刻 get_doc 读回来是 None
        → 而且**不报错**，最坑的一类 bug

        修法：统一用这个上下文管理器，退出时 commit，异常时 rollback。
        """
        con = self._conn()
        try:
            with con:                      # ← with conn 才会 commit/rollback
                yield con
        finally:
            # ⛔⛔⛔ **不要在这里 close**（2026-11-25 实测踩到）
            #    原来每次事务结束都 close → 连接被关掉
            #    → ① 下次 _conn() 又新建（其实能用，但文件锁）
            #    → ② 现在 _conn() 是缓存的 → 关了就等于把缓存打死
            #    → 正确做法：只 commit/rollback，连接交给 close() 统一释放
            pass

    def _init(self):
        with self._lock, self._tx() as con:
            con.executescript(DDL)

    # ══════════ 运行台账 ══════════
    def save_run(self, rec) -> str:
        d = rec.to_dict() if hasattr(rec, "to_dict") else dict(rec)
        with self._lock, self._tx() as con:
            con.execute(
                """INSERT OR REPLACE INTO agent_runs
                   (run_id,agent_id,tenant,status,created_at,finished_at,
                    duration,cost_yuan,confirmed,payload)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (d["run_id"], d["agent_id"], d.get("tenant", "default"),
                 d.get("status", ""), d.get("started_at", 0),
                 d.get("finished_at", 0),
                 round((d.get("finished_at", 0) or time.time())
                       - d.get("started_at", time.time()), 3),
                 d.get("cost_yuan", 0) or 0, 1 if d.get("confirmed") else 0,
                 json.dumps(d, ensure_ascii=False)))
        return d["run_id"]

    def get_run(self, run_id: str, tenant: str = "default") -> dict | None:
        with self._lock, self._tx() as con:
            row = con.execute(
                "SELECT payload FROM agent_runs WHERE run_id=? AND tenant=?",
                (run_id, tenant)).fetchone()
        if not row:
            return None
        return json.loads(row["payload"])

    def list_runs(self, tenant: str = "default", agent_id: str = "",
                  limit: int = 50) -> list[dict]:
        q = "SELECT payload FROM agent_runs WHERE tenant=?"
        args: list = [tenant]
        if agent_id:
            q += " AND agent_id=?"
            args.append(agent_id)
        q += " ORDER BY created_at DESC LIMIT ?"
        args.append(limit)
        with self._lock, self._tx() as con:
            rows = con.execute(q, args).fetchall()
        out = []
        for r in rows:
            try:
                out.append(json.loads(r["payload"]))
            except Exception:
                pass
        return out

    # ══════════ 成品 ══════════
    def save_artifact(self, run_id: str, agent_id: str, kind: str,
                      title: str, content: str, tenant: str = "default",
                      meta: dict | None = None, rating: int | None = None,
                      rating_dim: str = "") -> str:
        aid = f"art_{uuid.uuid4().hex[:12]}"
        with self._lock, self._tx() as con:
            con.execute(
                """INSERT INTO agent_artifacts
                   (id,run_id,tenant,agent_id,kind,title,content,meta,rating,
                    rating_dim,created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (aid, run_id, tenant, agent_id, kind, title, content,
                 json.dumps(meta or {}, ensure_ascii=False),
                 rating, rating_dim, time.time()))
        return aid

    def rate_artifact(self, artifact_id: str, rating: int,
                      tenant: str = "default") -> dict:
        """老板点「好/不好」→ 记效果 + 更新维度权重。"""
        rating = 1 if rating else 0
        with self._lock, self._tx() as con:
            row = con.execute(
                "SELECT * FROM agent_artifacts WHERE id=? AND tenant=?",
                (artifact_id, tenant)).fetchone()
            if not row:
                return {"ok": False, "error": "成品不存在"}
            dim_key = row["rating_dim"] or ""
            dims = {}
            if dim_key:
                dr = con.execute(
                    "SELECT dims FROM knowledge_scores WHERE tenant=? AND dim_key=?",
                    (tenant, dim_key)).fetchone()
                dims = json.loads(dr["dims"]) if dr else {}
            con.execute("UPDATE agent_artifacts SET rating=? WHERE id=?",
                        (rating, artifact_id))
            if dim_key:
                con.execute(
                    """INSERT INTO knowledge_scores
                       (id,tenant,dim_key,dims,good,bad,updated_at)
                       VALUES (?,?,?,?,?,?,?)
                       ON CONFLICT(tenant,dim_key) DO UPDATE SET
                         good=good+?, bad=bad+?, updated_at=?""",
                    (f"ks_{uuid.uuid4().hex[:10]}", tenant, dim_key,
                     json.dumps(dims, ensure_ascii=False),
                     1 if rating else 0, 0 if rating else 1, time.time(),
                     1 if rating else 0, 0 if rating else 1, time.time()))
        return {"ok": True, "artifact_id": artifact_id, "rating": rating}

    def list_artifacts(self, tenant: str = "default",
                       limit: int = 50) -> list[dict]:
        with self._lock, self._tx() as con:
            rows = con.execute(
                """SELECT id,run_id,agent_id,kind,title,content,meta,rating,
                          rating_dim,created_at
                   FROM agent_artifacts WHERE tenant=?
                   ORDER BY created_at DESC LIMIT ?""",
                (tenant, limit)).fetchall()
        return [dict(r) for r in rows]

    # ══════════ 业务事实 ══════════
    # ══════════ 知识库变更留痕（2026-11-25 验收裁决 2）══════════
    # ⛔⛔⛔ **覆盖前必须快照**（裁决原文：「覆盖前自动快照，支持回滚」）
    #   原实现：ON CONFLICT DO UPDATE 直接覆盖 → 旧值永久消失
    #   新实现：覆盖前把旧值写入 knowledge_versions
    #          → list_versions() 看历史 / rollback_doc() 一键回滚
    #: ⛔ **高危类别**（改动会直接影响对外文案/合规判断）
    HIGH_RISK_CATEGORIES = {"origin", "grade", "after_sales", "storage"}

    # ══════════ 知识库变更留痕（2026-11-25 验收裁决 2）══════════
    # ⛔⛔⛔ **覆盖前必须快照**（裁决原文：「覆盖前自动快照，支持回滚」）
    #   原实现：ON CONFLICT DO UPDATE 直接覆盖 → 旧值永久消失
    #   新实现：覆盖前把旧值写入 knowledge_versions
    #          → list_versions() 看历史 / rollback_doc() 一键回滚
    #: ⛔ **高危类别**（改动会直接影响对外文案/合规判断）
    HIGH_RISK_CATEGORIES = {"origin", "grade", "after_sales", "storage"}

    def upsert_doc(self, category: str, key: str, value: str,
                   tenant: str = "default", extra: dict | None = None,
                   source: str = "merchant",
                   label: str = "", actor: str = "merchant",
                   need_confirm: bool = False) -> str:
        """
        写入业务事实（带版本留痕 + 快照 + 可回滚）。

        ⛔ **高危变更需要二次确认**（裁决 2）
           高危类别 = origin / grade / after_sales / storage
           （产地、等级、售后、储存 —— 错了会直接导致对外文案违规）

           need_confirm=True 且属高危 → **不写主表**
           → 只登记 confirmed=0 的待确认记录
           → 返回值带 "::NEEDS_CONFIRM" 标记，调用方须让商家点确认
           → 商家确认后再调一次 need_confirm=False
        """
        did = f"kd_{uuid.uuid4().hex[:12]}"
        t = time.time()
        high_risk = (category in self.HIGH_RISK_CATEGORIES)
        if need_confirm and high_risk:
            with self._lock, self._tx() as con:
                con.execute(
                    """INSERT INTO knowledge_changes
                       (id,tenant,doc_id,category,key,action,old_value,
                        new_value,label,actor,confirmed,created_at)
                       VALUES (?,?,?,?,?,?,?,?,?,?,0,?)""",
                    (f"kc_{uuid.uuid4().hex[:12]}", tenant, did, category,
                     key, "upsert", "", value, label or "待确认", actor, t))
                row = con.execute(
                    "SELECT id FROM knowledge_docs WHERE tenant=? "
                    "AND category=? AND key=?",
                    (tenant, category, key)).fetchone()
            return (row["id"] if row else did) + "::NEEDS_CONFIRM"

        with self._lock, self._tx() as con:
            # ① 查旧值（快照来源）
            old = con.execute(
                "SELECT id,value,extra,source,confirmed FROM knowledge_docs "
                "WHERE tenant=? AND category=? AND key=?",
                (tenant, category, key)).fetchone()
            # ② ⛔ 覆盖前快照（**不新增行**，只把旧当前行降级为历史）
            #    ⛔⛔⛔ **版本号语义（修正版）**
            #       knowledge_versions 每行 = **一个版本的内容**
            #       覆盖时：旧当前行 → is_current=0（它的值天然就是快照）
            #                再 INSERT 新版本行 → is_current=1
            #       → 首次: v1(当前)
            #       → 覆盖: v1(当前→历史) + v2(当前)   ✅ 版本号唯一，无重复行
            #       → 再覆盖: v2(→历史) + v3(当前)        ✅
            #    ⛔ 原 bug：覆盖时**额外 INSERT 一行快照** → 同版本号两行
            #       → 回滚时 `WHERE version=?` 会命中两行 → 歧义
            mv = con.execute(
                "SELECT MAX(version) mv FROM knowledge_versions "
                "WHERE tenant=? AND category=? AND key=?",
                (tenant, category, key)).fetchone()
            base_ver = int((mv["mv"] or 0))
            next_ver = base_ver + 1
            if old is not None:
                # ⛔ 旧当前行降级为历史（**这就是快照**）
                con.execute(
                    "UPDATE knowledge_versions SET is_current=0, "
                    "snapshot_reason='历史版本' "
                    "WHERE tenant=? AND category=? AND key=? AND is_current=1",
                    (tenant, category, key))
            # ③ 写主表
            con.execute(
                """INSERT INTO knowledge_docs
                   (id,tenant,category,key,value,extra,source,confirmed,
                    created_at,updated_at)
                   VALUES (?,?,?,?,?,?,?,1,?,?)
                   ON CONFLICT(tenant,category,key) DO UPDATE SET
                     value=excluded.value, extra=excluded.extra,
                     source=excluded.source, confirmed=1, updated_at=?""",
                (did, tenant, category, key, value,
                 json.dumps(extra or {}, ensure_ascii=False), source, t, t, t))
            row = con.execute(
                "SELECT id FROM knowledge_docs WHERE tenant=? AND category=? "
                "AND key=?", (tenant, category, key)).fetchone()
            doc_id = row["id"] if row else did
            # ④ 当前版本
            con.execute(
                """INSERT INTO knowledge_versions
                   (id,tenant,doc_id,category,key,value,extra,source,
                    confirmed,version,is_current,created_at,snapshot_at,
                    snapshot_reason)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (f"kv_{uuid.uuid4().hex[:12]}", tenant, doc_id, category, key,
                 value, json.dumps(extra or {}, ensure_ascii=False),
                 source, 1, next_ver, 1, t, t, "当前生效"))
            # ⑤ 变更日志
            con.execute(
                """INSERT INTO knowledge_changes
                   (id,tenant,doc_id,category,key,action,old_value,new_value,
                    label,actor,confirmed,created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,1,?)""",
                (f"kc_{uuid.uuid4().hex[:12]}", tenant, doc_id, category, key,
                 "upsert", (old["value"] if old else "") or "", value,
                 label or source, actor, t))
        return doc_id

    def list_versions(self, category: str, key: str,
                      tenant: str = "default") -> list[dict]:
        """列出某条事实的全部版本（新版本在前）。"""
        with self._lock, self._tx() as con:
            rows = con.execute(
                "SELECT * FROM knowledge_versions WHERE tenant=? "
                "AND category=? AND key=? ORDER BY version DESC",
                (tenant, category, key)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            try:
                d["extra"] = json.loads(d.get("extra") or "{}")
            except Exception:
                d["extra"] = {}
            out.append(d)
        return out

    def list_changes(self, tenant: str = "default",
                     limit: int = 100) -> list[dict]:
        """变更日志（谁在什么时候改了什么）。"""
        with self._lock, self._tx() as con:
            rows = con.execute(
                "SELECT * FROM knowledge_changes WHERE tenant=? "
                "ORDER BY created_at DESC LIMIT ?",
                (tenant, int(limit))).fetchall()
        return [dict(r) for r in rows]

    def rollback_doc(self, category: str, key: str, version: int,
                     tenant: str = "default",
                     actor: str = "merchant") -> bool:
        """回滚到指定历史版本（回滚本身也留痕，可再回滚）。"""
        with self._lock, self._tx() as con:
            row = con.execute(
                "SELECT * FROM knowledge_versions WHERE tenant=? AND "
                "category=? AND key=? AND version=?",
                (tenant, category, key, int(version))).fetchone()
            if row is None:
                return False
            t = time.time()
            cur = con.execute(
                "SELECT * FROM knowledge_docs WHERE tenant=? AND "
                "category=? AND key=?", (tenant, category, key)).fetchone()
            if cur is not None:
                # ⛔ 回滚前：把当前行降级为历史（**不新增行** → 版本号不重复）
                con.execute(
                    "UPDATE knowledge_versions SET is_current=0, "
                    "snapshot_reason='回滚前历史' "
                    "WHERE tenant=? AND category=? AND key=? AND is_current=1",
                    (tenant, category, key))
            con.execute(
                """UPDATE knowledge_docs SET value=?, extra=?, source=?,
                   confirmed=1, updated_at=?
                   WHERE tenant=? AND category=? AND key=?""",
                (row["value"] or "", row["extra"] or "{}",
                 row["source"] or "rollback", t,
                 tenant, category, key))
            con.execute(
                "UPDATE knowledge_versions SET is_current=0 "
                "WHERE tenant=? AND category=? AND key=?",
                (tenant, category, key))
            con.execute(
                "UPDATE knowledge_versions SET is_current=1 WHERE id=?",
                (row["id"],))
            con.execute(
                """INSERT INTO knowledge_changes
                   (id,tenant,doc_id,category,key,action,old_value,new_value,
                    label,actor,confirmed,created_at)
                   VALUES (?,?,?,?,?,'rollback',?,?,?,?,1,?)""",
                (f"kc_{uuid.uuid4().hex[:12]}", tenant, row["doc_id"],
                 category, key, (cur["value"] if cur else "") or "",
                 row["value"] or "", f"回滚到 v{version}", actor, t))
        return True

    def delete_doc(self, doc_id: str, tenant: str = "default") -> bool:
        """删除事实（删除前也快照 + 留痕，否则删了找不回）。"""
        with self._lock, self._tx() as con:
            row = con.execute(
                "SELECT * FROM knowledge_docs WHERE id=? AND tenant=?",
                (doc_id, tenant)).fetchone()
            if row is None:
                return False
            t = time.time()
            # ⛔ 删除前：把当前行降级为历史（**不新增行**）
            con.execute(
                "UPDATE knowledge_versions SET is_current=0, "
                "snapshot_reason='删除前历史' "
                "WHERE tenant=? AND category=? AND key=? AND is_current=1",
                (tenant, row["category"], row["key"]))
            con.execute(
                """INSERT INTO knowledge_changes
                   (id,tenant,doc_id,category,key,action,old_value,new_value,
                    label,actor,confirmed,created_at)
                   VALUES (?,?,?,?,?,'delete',?,'','删除','merchant',1,?)""",
                (f"kc_{uuid.uuid4().hex[:12]}", tenant, doc_id, row["category"],
                 row["key"], row["value"] or "", t))
            cur = con.execute(
                "DELETE FROM knowledge_docs WHERE id=? AND tenant=?",
                (doc_id, tenant))
            return cur.rowcount > 0

    def list_docs(self, tenant: str = "default",
                  category: str = "") -> list[dict]:
        q = "SELECT * FROM knowledge_docs WHERE tenant=?"
        args: list = [tenant]
        if category:
            q += " AND category=?"
            args.append(category)
        q += " ORDER BY category, key"
        with self._lock, self._tx() as con:
            rows = con.execute(q, args).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            try:
                d["extra"] = json.loads(d.get("extra") or "{}")
            except Exception:
                d["extra"] = {}
            out.append(d)
        return out

    def get_doc(self, category: str, key: str,
                tenant: str = "default") -> dict | None:
        with self._lock, self._tx() as con:
            row = con.execute(
                "SELECT * FROM knowledge_docs WHERE tenant=? AND category=? AND key=?",
                (tenant, category, key)).fetchone()
        return dict(row) if row else None

    # ══════════ 效果反馈 ══════════
    def score_dimensions(self, tenant: str = "default",
                         limit: int = 50) -> list[dict]:
        """按维度组合统计效果（沉淀的核心查询）。"""
        with self._lock, self._tx() as con:
            rows = con.execute(
                """SELECT dim_key,dims,good,bad,updated_at
                   FROM knowledge_scores WHERE tenant=?
                   ORDER BY (good-bad) DESC, updated_at DESC LIMIT ?""",
                (tenant, limit)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            total = d["good"] + d["bad"]
            d["rate"] = round(d["good"] / total, 3) if total else None
            d["total"] = total
            try:
                d["dims"] = json.loads(d.get("dims") or "{}")
            except Exception:
                d["dims"] = {}
            out.append(d)
        return out

    def dim_weight(self, dims: dict, tenant: str = "default") -> float:
        """
        查某组维度的历史表现，返回权重（0.2 ~ 1.8）。
        ⛔ 没有历史数据时返回 1.0（中性，不偏袒任何组合）
        """
        key = _dim_key(dims)
        with self._lock, self._tx() as con:
            row = con.execute(
                "SELECT good,bad FROM knowledge_scores WHERE tenant=? AND dim_key=?",
                (tenant, key)).fetchone()
        if not row:
            return 1.0
        good, bad = row["good"], row["bad"]
        total = good + bad
        if total < 2:          # ⛔ 样本太少不下结论（避免一次好评就锁死）
            return 1.0
        rate = good / total
        return round(0.2 + rate * 1.6, 3)

    # ══════════ 经验 ══════════
    def add_lesson(self, pattern: str, tenant: str = "default",
                   scope: str = "global", evidence: list | None = None,
                   weight: float = 1.0) -> str:
        lid = f"ls_{uuid.uuid4().hex[:12]}"
        with self._lock, self._tx() as con:
            con.execute(
                """INSERT INTO agent_lessons
                   (id,tenant,pattern,scope,weight,evidence,created_at)
                   VALUES (?,?,?,?,?,?,?)""",
                (lid, tenant, pattern, scope, weight,
                 json.dumps(evidence or [], ensure_ascii=False), time.time()))
        return lid

    def list_lessons(self, tenant: str = "default",
                     limit: int = 50) -> list[dict]:
        with self._lock, self._tx() as con:
            rows = con.execute(
                """SELECT * FROM agent_lessons WHERE tenant=?
                   ORDER BY weight DESC, created_at DESC LIMIT ?""",
                (tenant, limit)).fetchall()
        return [dict(r) for r in rows]

    # ══════════ 统计 ══════════
    def stats(self, tenant: str = "default") -> dict:
        with self._lock, self._tx() as con:
            runs = con.execute(
                "SELECT COUNT(*) c, COALESCE(SUM(cost_yuan),0) cost, "
                "COALESCE(SUM(confirmed),0) conf FROM agent_runs WHERE tenant=?",
                (tenant,)).fetchone()
            arts = con.execute(
                "SELECT COUNT(*) c, COALESCE(SUM(rating),0) good "
                "FROM agent_artifacts WHERE tenant=?", (tenant,)).fetchone()
            docs = con.execute(
                "SELECT COUNT(*) c FROM knowledge_docs WHERE tenant=?",
                (tenant,)).fetchone()
            scores = con.execute(
                "SELECT COUNT(*) c FROM knowledge_scores WHERE tenant=?",
                (tenant,)).fetchone()
        return {
            "runs": runs["c"], "cost_yuan": round(runs["cost"] or 0, 4),
            "confirmed": runs["conf"], "artifacts": arts["c"],
            "good_ratings": arts["good"], "docs": docs["c"],
            "dim_groups": scores["c"],
        }


def _dim_key(dims: dict) -> str:
    """维度组合的指纹（顺序无关）。"""
    import hashlib
    s = "|".join(f"{k}={v}" for k, v in sorted((dims or {}).items()))
    return hashlib.sha1(s.encode("utf-8")).hexdigest()[:16]


if __name__ == "__main__":
    lg = Ledger()
    print("=== 台账自检 ===")
    print("数据库:", lg.db)
    print("统计:", lg.stats())
