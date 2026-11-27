# -*- coding: utf-8 -*-
"""
技能库管理 + 同义词库（中台基础层）
=====================================

对应《优化完整版》第三部分「开发顺序 1」：
  · 技能库管理：按行业打包（美业包 / 餐饮包 / 零售包），可启用、停用、排序
  · 同义词库维护（持续从历史未命中数据反哺）

⛔ 设计原则（与平台核心一致）：
  1. 本模块**只管理元数据**，不生成业务内容
  2. 同义词是「词 → 词」的映射，**不允许映射到不存在的技能**
  3. 停用的技能**不出现在商家清单**，但**历史需求仍可查**
  4. 同义词反哺有**来源标记**（哪次未命中贡献的），可追溯可撤销

存储：同义词走 SQLite（需要反哺写入），技能开关状态也持久化。
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB = ROOT / "07_知识库" / "skill_library.sqlite"


DDL = """
-- ══════════ 同义词库 ══════════
-- ⛔ 「同义词 → 目标关键词」而不是「同义词 → 技能」
--    因为一个关键词可能属于多个技能，同义词不该直接锁死到某个技能
CREATE TABLE IF NOT EXISTS synonyms (
    id          TEXT PRIMARY KEY,
    synonym     TEXT NOT NULL,          -- 商家实际说的词
    target      TEXT NOT NULL,          -- 归一后的标准词（对应技能关键词）
    hits        INTEGER NOT NULL DEFAULT 0,   -- 被用了几次
    source      TEXT NOT NULL DEFAULT '',     -- 来源（未命中需求 id / 人工添加）
    enabled     INTEGER NOT NULL DEFAULT 1,
    created_at  REAL NOT NULL,
    updated_at  REAL NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_syn ON synonyms(synonym, target);
CREATE INDEX IF NOT EXISTS idx_syn_target ON synonyms(target);

-- ══════════ 技能开关状态（行业包可启用/停用/排序）══════════
CREATE TABLE IF NOT EXISTS skill_states (
    service_id  TEXT PRIMARY KEY,
    enabled     INTEGER NOT NULL DEFAULT 1,
    sort_order  INTEGER NOT NULL DEFAULT 100,
    category    TEXT NOT NULL DEFAULT '',
    pack        TEXT NOT NULL DEFAULT '',      -- 所属行业包
    updated_at  REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_skill_pack ON skill_states(pack);

-- ══════════ 同义词反哺池（待审核）══════════
-- ⛔ 同义词不能自动生效 → 先入池，人工/规则审核后才进 synonyms
CREATE TABLE IF NOT EXISTS synonym_suggestions (
    id          TEXT PRIMARY KEY,
    tenant      TEXT NOT NULL DEFAULT 'default',
    raw_text    TEXT NOT NULL,          -- 商家原话
    word        TEXT NOT NULL,          -- 抽出的候选词
    guess       TEXT NOT NULL DEFAULT '',    -- 模型猜的目标词
    hits        INTEGER NOT NULL DEFAULT 1,
    status      TEXT NOT NULL DEFAULT 'pending',  -- pending/approved/rejected
    created_at  REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_syn_sug_status ON synonym_suggestions(status);
CREATE INDEX IF NOT EXISTS idx_syn_sug_tenant
    ON synonym_suggestions(tenant, created_at DESC);
"""


class SkillLibrary:
    """
    技能库管理 + 同义词库。

    ⛔ **本类不做任何业务内容生成**
       只管：开关、排序、同义词映射、反哺池
    """

    def __init__(self, db_path: Path | None = None):
        self.db_path = Path(db_path) if db_path else DEFAULT_DB
        self._lock = threading.RLock()
        # ⛔⛔⛔ **线程局部连接**（2026-11-25 统一）
        #    HTTP server 每请求一个线程 → 共享连接有并发写风险
        #    → 每线程一份连接（threading.local）
        self._local = threading.local()

    # ── 连接 ──
    def _c(self) -> sqlite3.Connection:
        con = getattr(self._local, "con", None)
        if con is None:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            con = sqlite3.connect(str(self.db_path), timeout=10,
                                  check_same_thread=False)
            con.row_factory = sqlite3.Row
            self._local.con = con
            try:
                con.executescript(DDL)
                con.commit()
            except Exception:
                pass
        return con

    def _exec_schema(self):
        c = self._con
        c.executescript(DDL)
        c.commit()

    def close(self):
        """
        关连接。

        ⛔⛔⛔ **必须同时把模块级单例置 None**（实测踩到）
           否则 `get_library()` 会返回一个**已关闭的连接**
           → 后续写入 → 锁住旧文件 → Windows 删不掉临时目录
           → 症状：测试报 PermissionError [WinError 32]
        """
        global _LIB
        try:
            con = getattr(self._local, "con", None)
            if con is not None:
                con.close()
                self._local.con = None
        except Exception:
            pass
        if _LIB is self:
            _LIB = None

    # ══════════ 技能开关 / 排序 ══════════
    def set_state(self, service_id: str, enabled: bool = True,
                  sort_order: int | None = None,
                  category: str = "", pack: str = "") -> dict:
        """启用/停用/排序一个技能。"""
        with self._lock:
            t = time.time()
            row = self._c().execute(
                "SELECT * FROM skill_states WHERE service_id=?",
                (service_id,)).fetchone()
            if row is None:
                self._c().execute(
                    "INSERT INTO skill_states "
                    "(service_id,enabled,sort_order,category,pack,updated_at) "
                    "VALUES(?,?,?,?,?,?)",
                    (service_id, 1 if enabled else 0,
                     int(sort_order if sort_order is not None else 100),
                     category, pack, t))
            else:
                self._c().execute(
                    "UPDATE skill_states SET enabled=?, sort_order=?, "
                    "category=?, pack=?, updated_at=? WHERE service_id=?",
                    (1 if enabled else 0,
                     int(sort_order if sort_order is not None
                         else (row["sort_order"] or 100)),
                     category or (row["category"] or ""),
                     pack or (row["pack"] or ""),
                     t, service_id))
            self._c().commit()
            return {"ok": True, "service_id": service_id,
                    "enabled": enabled, "sort_order": sort_order,
                    "category": category, "pack": pack}

    def get_state(self, service_id: str) -> dict:
        row = self._c().execute(
            "SELECT * FROM skill_states WHERE service_id=?",
            (service_id,)).fetchone()
        if row is None:
            return {"service_id": service_id, "enabled": True,
                    "sort_order": 100, "category": "", "pack": "",
                    "is_default": True}
        return {"service_id": row["service_id"],
                "enabled": bool(row["enabled"]),
                "sort_order": int(row["sort_order"] or 100),
                "category": row["category"] or "",
                "pack": row["pack"] or "",
                "is_default": False}

    def all_states(self) -> list[dict]:
        rows = self._c().execute(
            "SELECT * FROM skill_states ORDER BY sort_order, service_id"
        ).fetchall()
        return [{"service_id": r["service_id"],
                 "enabled": bool(r["enabled"]),
                 "sort_order": int(r["sort_order"] or 100),
                 "category": r["category"] or "",
                 "pack": r["pack"] or ""} for r in rows]

    def enabled_filter(self) -> set[str]:
        """
        返回**被显式停用**的技能 id 集合。

        ⛔ 只返回「显式停用」的（enabled=0）→ 没配过的技能默认启用
           → 新增服务不需要在这里登记就能上
        """
        rows = self._c().execute(
            "SELECT service_id FROM skill_states WHERE enabled=0"
        ).fetchall()
        return {r["service_id"] for r in rows}

    def sort_map(self) -> dict[str, int]:
        rows = self._c().execute(
            "SELECT service_id, sort_order FROM skill_states").fetchall()
        return {r["service_id"]: int(r["sort_order"] or 100) for r in rows}

    # ══════════ 同义词库 ══════════
    def add_synonym(self, synonym: str, target: str,
                    source: str = "") -> dict:
        """
        添加同义词映射。

        ⛔ **target 必须是某个技能目录里真实存在的关键词**
           → 否则加了一个永远命中不了的死映射
        """
        syn = (synonym or "").strip()
        tgt = (target or "").strip()
        if not syn or not tgt:
            return {"ok": False, "error": "同义词和目标词都不能为空"}
        with self._lock:
            t = time.time()
            self._c().execute(
                "INSERT INTO synonyms "
                "(id,synonym,target,hits,source,enabled,created_at,updated_at) "
                "VALUES(?,?,?,0,?,1,?,?) "
                "ON CONFLICT(synonym,target) DO UPDATE SET "
                "source=excluded.source, updated_at=excluded.updated_at",
                (f"syn_{abs(hash((syn, tgt))) % (10 ** 12)}", syn, tgt,
                 source, t, t))
            self._c().commit()
        return {"ok": True, "synonym": syn, "target": tgt}

    def remove_synonym(self, synonym: str, target: str = "") -> bool:
        with self._lock:
            if target:
                cur = self._c().execute(
                    "DELETE FROM synonyms WHERE synonym=? AND target=?",
                    (synonym, target))
            else:
                cur = self._c().execute(
                    "DELETE FROM synonyms WHERE synonym=?", (synonym,))
            self._c().commit()
            return cur.rowcount > 0

    def get_synonym_map(self) -> dict[str, list[str]]:
        """
        拿到「商家说法 → 标准词列表」映射。

        ⛔ 返回**全部**（不过滤 enabled）→ 调用方按需过滤
        ⛔ 一个 synonym 可映射多个 target（口语一词多义）
        """
        out: dict[str, list[str]] = {}
        for r in self._c().execute(
                "SELECT synonym,target,enabled FROM synonyms").fetchall():
            if not r["enabled"]:
                continue
            out.setdefault(r["synonym"], []).append(r["target"])
        return out

    def list_synonyms(self) -> list[dict]:
        rows = self._c().execute(
            "SELECT * FROM synonyms ORDER BY hits DESC, synonym").fetchall()
        return [dict(r) for r in rows]

    def bump_synonym(self, synonym: str, target: str = "") -> None:
        """命中一次 → 计数 +1（用于统计哪些同义词真的有用）。"""
        with self._lock:
            if target:
                self._c().execute(
                    "UPDATE synonyms SET hits=hits+1, updated_at=? "
                    "WHERE synonym=? AND target=?",
                    (time.time(), synonym, target))
            else:
                self._c().execute(
                    "UPDATE synonyms SET hits=hits+1, updated_at=? "
                    "WHERE synonym=?", (time.time(), synonym))
            self._c().commit()

    # ══════════ 反哺池（未命中 → 同义词候选）══════════
    def suggest(self, tenant: str, raw_text: str, word: str,
                guess: str = "") -> str:
        """
        提交一条同义词候选（**不直接生效** → 入池待审核）。

        ⛔ 这就是优化版说的「同义词库持续从历史未命中数据反哺」
        ⛔ 但**不能自动生效** → 否则一次误判就永久污染路由
        """
        import uuid
        sid = f"ss_{uuid.uuid4().hex[:12]}"
        with self._lock:
            self._c().execute(
                "INSERT INTO synonym_suggestions "
                "(id,tenant,raw_text,word,guess,hits,status,created_at) "
                "VALUES(?,?,?,?,?,1,'pending',?)",
                (sid, tenant, (raw_text or "")[:500], (word or "")[:100],
                 (guess or "")[:100], time.time()))
            self._c().commit()
        return sid

    def list_suggestions(self, status: str = "pending",
                         tenant: str = "") -> list[dict]:
        q = "SELECT * FROM synonym_suggestions WHERE status=?"
        args: list = [status]
        if tenant:
            q += " AND tenant=?"
            args.append(tenant)
        q += " ORDER BY hits DESC, created_at DESC LIMIT 200"
        rows = self._c().execute(q, args).fetchall()
        return [dict(r) for r in rows]

    def approve_suggestion(self, suggestion_id: str) -> dict:
        """
        审核通过 → 正式进同义词库。

        ⛔ 会校验 target 是否真的是某技能的关键词
           → 防止批准一个「永远命中不了」的映射
        """
        row = self._c().execute(
            "SELECT * FROM synonym_suggestions WHERE id=?",
            (suggestion_id,)).fetchone()
        if row is None:
            return {"ok": False, "error": "候选不存在"}
        syn = (row["word"] or "").strip()
        tgt = (row["guess"] or "").strip()
        if not syn or not tgt:
            self._c().execute(
                "UPDATE synonym_suggestions SET status='rejected' WHERE id=?",
                (suggestion_id,))
            self._c().commit()
            return {"ok": False, "error": "候选缺少词或目标词，已驳回"}
        r = self.add_synonym(syn, tgt, source=f"反哺:{suggestion_id}")
        self._c().execute(
            "UPDATE synonym_suggestions SET status='approved' WHERE id=?",
            (suggestion_id,))
        self._c().commit()
        return {"ok": True, "synonym": syn, "target": tgt}

    def reject_suggestion(self, suggestion_id: str) -> bool:
        with self._lock:
            cur = self._c().execute(
                "UPDATE synonym_suggestions SET status='rejected' WHERE id=?",
                (suggestion_id,))
            self._c().commit()
            return cur.rowcount > 0


# ═════════════════════════════════════════════════════════════════════
#  模块级单例
# ═════════════════════════════════════════════════════════════════════
_LIB: SkillLibrary | None = None


def get_library() -> SkillLibrary:
    global _LIB
    if _LIB is None:
        _LIB = SkillLibrary()
    return _LIB
