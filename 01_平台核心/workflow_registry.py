# -*- coding: utf-8 -*-
"""
轮子资产仓库（2026-11-26 阶段二）
=================================

⭐ **职责**
  · 轮子**实体**：落盘在 `04_工作流/轮子/<id>/workflow.yaml` + `skill.yaml`
  · 轮子**索引**：sqlite（列表 / 筛选 / 状态 / 批量操作）
  · 上架 / 下线 / 绑定行业包 / 预览 / 测试运行

⛔⛔⛔ **六条硬约束**
──────────────────────────────────────────────────────────────
① **管理员专属**
   · 本模块只被 `09_中控后台` 调用（平台方授权 X-MC-Key，fail-closed）
   · ⛔ 商家端**只读**：能查、能调用，**不能创建/编辑/编排/上架**
   → G30 守卫会静态检查商家前端无写入入口

② **上架必过守卫**
   · `set_status(..., "listed")` **强制**跑 `validate_workflow(for_listing=True)`
   · ⛔ 校验不通过 → **拒绝上架**（抛 WorkflowValidationError）

③ **溯源不可删**
   · 保存时若旧资产有 provenance，新资产**必须**保留或重新填
   · ⛔ 不允许把溯源抹成空

④ **商家可见 = 已上架**
   · `list_for_merchant()` 只返回 `status='listed'`
   · ⛔ 草稿/测试中/已下线 → 商家完全看不到

⑤ **租户隔离不越权**
   · 商家调用走**权威 tenant**（服务端反查），资产侧不存商家数据
   · 素材产物落**该租户**的素材库（不共用）

⑥ **fail-closed**
   · 索引库异常 → 拒绝操作（不放行）
"""

from __future__ import annotations

import json
import re
import shutil
import sqlite3
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WF_DIR = ROOT / "04_工作流" / "轮子"
INDEX_DB = ROOT / "07_知识库" / "workflow_assets.sqlite"

from workflow_guard import (SCENES, SCENE_NAMES, STATUS_DRAFT,   # noqa: E402
                            STATUS_LISTED, STATUS_OFFLINE,
                            STATUS_TESTING, WorkflowValidationError,
                            build_skill_yaml, dump_yaml, load_yaml,
                            ensure_scope_fields, provenance_label,
                            validate_workflow)


INDEX_DDL = """
-- 轮子资产索引（实体在 yaml 里，这里只做检索与状态）
CREATE TABLE IF NOT EXISTS workflow_assets (
    id            TEXT PRIMARY KEY,
    name          TEXT NOT NULL,
    version       TEXT NOT NULL DEFAULT '1.0.0',
    scene         TEXT NOT NULL DEFAULT 'marketing',
    industries    TEXT NOT NULL DEFAULT '',      -- 逗号分隔
    tags          TEXT NOT NULL DEFAULT '',
    status        TEXT NOT NULL DEFAULT 'draft',
    prov_type     TEXT NOT NULL DEFAULT '',
    prov_source   TEXT NOT NULL DEFAULT '',
    prov_url      TEXT NOT NULL DEFAULT '',
    slot_count    INTEGER NOT NULL DEFAULT 0,
    required_slots TEXT NOT NULL DEFAULT '',
    node_count    INTEGER NOT NULL DEFAULT 0,
    desc          TEXT NOT NULL DEFAULT '',
    path          TEXT NOT NULL DEFAULT '',
    created_at    REAL NOT NULL DEFAULT 0,
    updated_at    REAL NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_wfa_status ON workflow_assets(status);
CREATE INDEX IF NOT EXISTS idx_wfa_scene ON workflow_assets(scene);
CREATE INDEX IF NOT EXISTS idx_wfa_industry ON workflow_assets(industries);

-- 需求收集看板（商家无匹配工作流时自动上报）
CREATE TABLE IF NOT EXISTS workflow_demands (
    id            TEXT PRIMARY KEY,
    ts            REAL NOT NULL,
    tenant        TEXT NOT NULL DEFAULT '',
    query         TEXT NOT NULL DEFAULT '',
    industry      TEXT NOT NULL DEFAULT '',
    scene_hint    TEXT NOT NULL DEFAULT '',
    hits          INTEGER NOT NULL DEFAULT 1,
    status        TEXT NOT NULL DEFAULT 'new',
    note          TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_wfd_ts ON workflow_demands(ts DESC);
CREATE INDEX IF NOT EXISTS idx_wfd_status ON workflow_demands(status);

-- 轮子执行记录（测试运行 + 商家调用留痕）
CREATE TABLE IF NOT EXISTS workflow_runs (
    id            TEXT PRIMARY KEY,
    ts            REAL NOT NULL,
    asset_id      TEXT NOT NULL DEFAULT '',
    tenant        TEXT NOT NULL DEFAULT '',
    mode          TEXT NOT NULL DEFAULT 'test',   -- test / merchant
    status        TEXT NOT NULL DEFAULT 'ok',
    detail        TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_wfr_asset ON workflow_runs(asset_id, ts DESC);
"""


class WorkflowAssetStore:
    """
    ⭐ **轮子资产仓库**

    ⛔ 线程安全（连接线程局部）
    ⛔ 所有写操作前**必过守卫**
    """

    def __init__(self, db_path: Path | None = None, asset_dir: Path | None = None):
        self.db_path = Path(db_path) if db_path else INDEX_DB
        self.asset_dir = Path(asset_dir) if asset_dir else WF_DIR
        self._local = threading.local()
        self._lock = threading.RLock()
        self._init()

    # ── 连接 ──
    def _c(self) -> sqlite3.Connection:
        con = getattr(self._local, "con", None)
        if con is None:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            con = sqlite3.connect(str(self.db_path), timeout=10,
                                  check_same_thread=False)
            con.row_factory = sqlite3.Row
            con.execute("PRAGMA journal_mode=WAL")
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

    def _init(self):
        con = self._c()
        con.executescript(INDEX_DDL)
        con.commit()
        self.asset_dir.mkdir(parents=True, exist_ok=True)

    # ══════════════════════════════════════════════════════════
    #  实体读写
    # ══════════════════════════════════════════════════════════
    def _dir_of(self, asset_id: str) -> Path:
        """轮子目录（id 已由守卫保证安全字符）。"""
        return self.asset_dir / asset_id

    def _wf_path(self, asset_id: str) -> Path:
        return self._dir_of(asset_id) / "workflow.yaml"

    def _skill_path(self, asset_id: str) -> Path:
        return self._dir_of(asset_id) / "skill.yaml"

    def load(self, asset_id: str) -> dict | None:
        """读轮子实体（workflow.yaml）。"""
        p = self._wf_path(asset_id)
        if not p.is_file():
            return None
        try:
            return load_yaml(p.read_text(encoding="utf-8"))
        except Exception:
            return None

    def load_skill(self, asset_id: str) -> dict | None:
        p = self._skill_path(asset_id)
        if not p.is_file():
            return None
        try:
            return load_yaml(p.read_text(encoding="utf-8"))
        except Exception:
            return None

    # ══════════════════════════════════════════════════════════
    #  保存（**必过守卫**）
    # ══════════════════════════════════════════════════════════
    def save(self, wf: dict, *, validate_strict: bool = False) -> dict:
        """
        ⭐ **保存轮子**

        ⛔ **保存前必过守卫**
          · `validate_strict=True` → 上架级校验（最严）
          · 默认 False → 保存级校验（结构性错误仍拒）
        ⛔ **溯源不可删**：旧资产有溯源 → 新资产必须保留
        ⛔ 校验不通过 → **不落盘**（抛 WorkflowValidationError）

        返回：`{"ok": True, "id": ..., "validation": {...}}`
        """
        wf = dict(wf or {})
        aid = str(wf.get("id") or "").strip()
        # ⛔ 溯源继承（不让抹掉）
        old = self.load(aid) if aid else None
        if old:
            old_prov = old.get("provenance") or {}
            new_prov = wf.get("provenance") or {}
            if old_prov.get("type") and not new_prov.get("type"):
                wf["provenance"] = old_prov

        # ⭐⭐⭐ **分类标签自动补齐**（2026-11-27 决策层裁决）
        #   → 缺省按 industries 推导（scope / industry_tag / note）
        #   → 只补缺省，不覆盖人工已填的分类
        #   → 存量自建路径 / 后台画布新建 / 转换器导入 **全部自动有分类**
        #   ⛔ 显式填了非法值 → 保留 → 由守卫报错（不静默修正）
        ensure_scope_fields(wf)

        v = validate_workflow(wf, for_listing=validate_strict)
        if not v["ok"]:
            raise WorkflowValidationError(v["errors"])

        # ⛔ 上架状态 → 必须过**上架级**校验
        #   ⭐ **2026-11-26 修正**：已上架的轮子改内容时也会走这里
        #     → 原逻辑用 for_listing=True 校验 → 而上架级要求 status=draft
        #     → **已上架轮子永远存不进去**（E080）
        #   → 修法：临时置 draft 校验（上架级其余要求全部生效），校验完还原
        if str(wf.get("status") or "") == STATUS_LISTED:
            _st = wf.get("status")
            wf["status"] = STATUS_DRAFT
            v2 = validate_workflow(wf, for_listing=True)
            wf["status"] = _st
            if not v2["ok"]:
                raise WorkflowValidationError(v2["errors"])

        wf.setdefault("created_at", time.time())
        wf["updated_at"] = time.time()
        wf.setdefault("status", STATUS_DRAFT)
        # ⛔ **过滤下划线开头的内部字段**（如执行期临时打的 `_asset_id`）
        #   → 绝不能把运行时标记写进资产文件
        if isinstance(wf.get("nodes"), list):
            wf["nodes"] = [
                {k: v for k, v in (n or {}).items()
                 if not str(k).startswith("_")}
                for n in wf["nodes"] if isinstance(n, dict)]

        d = self._dir_of(aid)
        d.mkdir(parents=True, exist_ok=True)
        self._wf_path(aid).write_text(dump_yaml(wf), encoding="utf-8")
        skill = build_skill_yaml(wf)
        self._skill_path(aid).write_text(dump_yaml(skill), encoding="utf-8")
        self._reindex(wf)
        return {"ok": True, "id": aid, "validation": v, "skill": skill}

    def delete(self, asset_id: str) -> bool:
        """删除轮子（连同实体文件）。"""
        d = self._dir_of(asset_id)
        if d.is_dir():
            shutil.rmtree(d, ignore_errors=True)
        con = self._c()
        cur = con.execute("DELETE FROM workflow_assets WHERE id=?",
                           (asset_id,))
        con.commit()
        return cur.rowcount > 0

    # ══════════════════════════════════════════════════════════
    #  索引
    # ══════════════════════════════════════════════════════════
    def _reindex(self, wf: dict) -> None:
        """把实体写进索引（列表/筛选用）。"""
        aid = str(wf.get("id") or "")
        prov = wf.get("provenance") or {}
        slots = wf.get("slots") or []
        required = [str(s.get("key")) for s in slots
                    if isinstance(s, dict) and s.get("required")]
        now = time.time()
        con = self._c()
        con.execute(
            "INSERT INTO workflow_assets (id,name,version,scene,industries,"
            "tags,status,prov_type,prov_source,prov_url,slot_count,"
            "required_slots,node_count,desc,path,created_at,updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(id) DO UPDATE SET name=excluded.name, "
            "version=excluded.version, scene=excluded.scene, "
            "industries=excluded.industries, tags=excluded.tags, "
            "status=excluded.status, prov_type=excluded.prov_type, "
            "prov_source=excluded.prov_source, prov_url=excluded.prov_url, "
            "slot_count=excluded.slot_count, "
            "required_slots=excluded.required_slots, "
            "node_count=excluded.node_count, desc=excluded.desc, "
            "path=excluded.path, updated_at=excluded.updated_at",
            (aid, str(wf.get("name") or ""), str(wf.get("version") or "1.0.0"),
             str(wf.get("scene") or "marketing"),
             ",".join(wf.get("industries") or []),
             ",".join(str(t) for t in (wf.get("tags") or [])),
             str(wf.get("status") or STATUS_DRAFT),
             str(prov.get("type") or ""), str(prov.get("source") or ""),
             str(prov.get("url") or ""), len(slots),
             ",".join(required), len(wf.get("nodes") or []),
             str(wf.get("desc") or ""),
             str(self._wf_path(aid).relative_to(ROOT)).replace("\\", "/"),
             now, now))
        con.commit()

    def list(self, *, scene: str = "", industry: str = "", status: str = "",
             keyword: str = "", scope: str = "", industry_tag: str = "",
             limit: int = 200,
             offset: int = 0) -> list[dict]:
        """
        ⭐ **列轮子**（管理端；带筛选）

        筛选维度：行业 / 场景 / 状态 / 关键词 / **归属池(scope)** / **行业标签**

        ⛔ **scope / industry_tag 不走独立列**
           → 分类字段存在 provenance JSON 里（与溯源同处一地）
           → ⛔ **不改表结构**（存量库零迁移风险）
           → 筛选在 Python 侧做（数据量小，可接受）
        """
        q = "SELECT * FROM workflow_assets WHERE 1=1"
        args: list = []
        if scene:
            q += " AND scene=?"
            args.append(scene)
        if status:
            q += " AND status=?"
            args.append(status)
        if industry:
            q += " AND (industries LIKE ? OR industries LIKE ?)"
            args.append(f"%{industry}%")
            args.append("%all%")
        if keyword:
            q += " AND (name LIKE ? OR tags LIKE ? OR desc LIKE ? OR id LIKE ?)"
            args.extend([f"%{keyword}%"] * 4)
        q += " ORDER BY updated_at DESC LIMIT ? OFFSET ?"
        args.extend([int(limit), int(offset)])
        rows = self._c().execute(q, args).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["industries"] = [x for x in (d.get("industries") or "").split(",")
                               if x]
            d["tags"] = [x for x in (d.get("tags") or "").split(",") if x]
            d["required_slots"] = [x for x in
                                   (d.get("required_slots") or "").split(",")
                                   if x]
            d["scene_name"] = SCENE_NAMES.get(d.get("scene") or "", "")
            d["prov_label"] = (f"【{d.get('prov_type')}·{d.get('prov_source')}】"
                               if d.get("prov_type") else "未标注")
            # ⭐ 分类字段（从资产 YAML 的 provenance 读出）
            _prov = self.load(d.get("id") or "").get("provenance") or {}
            d["scope"] = _prov.get("scope") or ""
            d["industry_tag"] = _prov.get("industry_tag") or ""
            d["scope_note"] = _prov.get("scope_note") or ""
            d["url_kind"] = _prov.get("url_kind") or ""
            # ⛔ scope / industry_tag 筛选（Python 侧）
            if scope and d["scope"] != scope:
                continue
            if industry_tag and d["industry_tag"] != industry_tag:
                continue
            out.append(d)
        return out

    def count(self, **kw) -> int:
        rows = self.list(limit=100000, **kw)
        return len(rows)

    def list_for_merchant(self, *, scene: str = "",
                          industry: str = "") -> list[dict]:
        """
        ⭐ **商家可见清单**（⛔ 只返回**已上架**）

        ⛔ 商家拿不到草稿/测试中/已下线
        ⛔ 不暴露溯源 url 等内部信息之外的敏感项（只给展示用字段）
        """
        rows = self.list(scene=scene, industry=industry,
                         status=STATUS_LISTED)
        out = []
        for r in rows:
            out.append({
                "id": r.get("id"), "name": r.get("name"),
                "desc": r.get("desc"), "scene": r.get("scene"),
                "scene_name": r.get("scene_name"),
                "industries": r.get("industries"),
                "tags": r.get("tags"),
                "required_slots": r.get("required_slots"),
                "slot_count": r.get("slot_count"),
                "prov_label": r.get("prov_label"),
            })
        return out

    # ══════════════════════════════════════════════════════════
    #  状态 / 行业包绑定
    # ══════════════════════════════════════════════════════════
    def set_status(self, asset_id: str, status: str) -> dict:
        """
        ⭐ **上架 / 下线**

        ⛔ **上架强制过上架级守卫**（不通过 → 拒绝）
        """
        if status not in (STATUS_DRAFT, STATUS_TESTING, STATUS_LISTED,
                          STATUS_OFFLINE):
            return {"ok": False, "error": f"非法状态：{status}"}
        wf = self.load(asset_id)
        if not wf:
            return {"ok": False, "error": "轮子不存在"}
        # ⭐ 分类标签自动补齐（存量老资产直接上架也不会被卡）
        ensure_scope_fields(wf)
        if status == STATUS_LISTED:
            v = validate_workflow(wf, for_listing=True)
            if not v["ok"]:
                return {"ok": False, "error": "守卫校验不通过，禁止上架",
                        "validation": v}
        wf["status"] = status
        wf["updated_at"] = time.time()
        self._wf_path(asset_id).write_text(dump_yaml(wf), encoding="utf-8")
        self._reindex(wf)
        return {"ok": True, "id": asset_id, "status": status}

    def bind_industries(self, asset_id: str, industries: list[str]) -> dict:
        """⭐ 绑定行业包（可多选）。"""
        wf = self.load(asset_id)
        if not wf:
            return {"ok": False, "error": "轮子不存在"}
        wf["industries"] = [str(x) for x in (industries or []) if x]
        wf["updated_at"] = time.time()
        self._wf_path(asset_id).write_text(dump_yaml(wf), encoding="utf-8")
        self._reindex(wf)
        return {"ok": True, "id": asset_id,
                "industries": wf["industries"]}

    def bulk(self, action: str, asset_ids: list[str],
             industries: list[str] | None = None) -> dict:
        """
        ⭐ **批量操作**

        支持：`offline`（批量下线）/ `bind`（批量绑定行业包）
        ⛔ 单条失败不影响其它（逐条返回结果）
        """
        results = []
        ok_n = 0
        for aid in (asset_ids or []):
            try:
                if action == "offline":
                    r = self.set_status(aid, STATUS_OFFLINE)
                elif action == "bind":
                    r = self.bind_industries(aid, industries or [])
                else:
                    r = {"ok": False, "error": f"未知批量操作：{action}"}
            except Exception as e:
                r = {"ok": False, "error": f"{type(e).__name__}: {e}"}
            results.append({"id": aid, **r})
            if r.get("ok"):
                ok_n += 1
        return {"ok": True, "total": len(asset_ids or []),
                "succeeded": ok_n, "results": results}

    # ══════════════════════════════════════════════════════════
    #  预览 / 测试运行
    # ══════════════════════════════════════════════════════════
    def preview(self, asset_id: str) -> dict:
        """⭐ 预览轮子（实体 + 派生 skill + 校验结论）。"""
        wf = self.load(asset_id)
        if not wf:
            return {"ok": False, "error": "轮子不存在"}
        v = validate_workflow(wf, for_listing=True)
        return {
            "ok": True,
            "workflow": wf,
            "skill": self.load_skill(asset_id) or build_skill_yaml(wf),
            "validation": v,
            "prov_label": provenance_label(wf),
        }

    def test_run(self, asset_id: str, inputs: dict | None = None,
                 tenant: str = "test") -> dict:
        """
        ⭐ **测试运行**

        ⛔ **不真的调 LLM**（避免烧 token）
           → 只做「链路结构检查 + 缺参识别」
        ⛔ 返回：缺哪些入参、链路是否连通、是否会命中审计节点
        """
        wf = self.load(asset_id)
        if not wf:
            return {"ok": False, "error": "轮子不存在"}
        inputs = inputs or {}
        slots = wf.get("slots") or []
        missing = [s for s in slots
                   if isinstance(s, dict) and s.get("required")
                   and not str(inputs.get(str(s.get("key")) or "") or "").strip()]
        nodes = wf.get("nodes") or []
        edges = wf.get("edges") or []
        node_ids = {str(n.get("id")) for n in nodes if isinstance(n, dict)}
        broken = [e for e in edges if isinstance(e, dict)
                  and (str(e.get("from")) not in node_ids
                       or str(e.get("to")) not in node_ids)]
        has_audit = any(isinstance(n, dict) and n.get("type") == "audit"
                        for n in nodes)
        cron_nodes = [n for n in nodes if isinstance(n, dict)
                      and n.get("type") == "cron"]
        v = validate_workflow(wf, for_listing=True)
        rec_id = f"wfr_{int(time.time() * 1000)}"
        try:
            con = self._c()
            con.execute(
                "INSERT INTO workflow_runs (id,ts,asset_id,tenant,mode,"
                "status,detail) VALUES (?,?,?,?,?,?,?)",
                (rec_id, time.time(), asset_id, tenant, "test",
                 "ok" if not missing and not broken else "warn",
                 f"missing={len(missing)} broken_edges={len(broken)}"))
            con.commit()
        except Exception:
            pass
        return {
            "ok": True,
            "asset_id": asset_id,
            "run_id": rec_id,
            "missing_slots": [{"key": s.get("key"), "label": s.get("label"),
                               "prompt": s.get("prompt")}
                              for s in missing],
            "missing_prompt": build_skill_yaml(wf).get(
                "missing_slots_prompt", ""),
            "broken_edges": broken,
            "has_audit": has_audit,
            "cron_nodes": [{"id": n.get("id"), "cron": n.get("cron"),
                             "timezone": n.get("timezone")}
                            for n in cron_nodes],
            "validation": v,
            "note": "测试运行为**结构检查**（不调用 LLM，不消耗 token）",
        }

    # ══════════════════════════════════════════════════════════
    #  需求收集看板
    # ══════════════════════════════════════════════════════════
    def report_demand(self, tenant: str, query: str,
                      industry: str = "", scene_hint: str = "") -> dict:
        """
        ⭐ **上报无匹配工作流的需求**（商家侧自动调用）

        ⛔ 同一 query 同一租户 → hits 累加（不重复堆行）
        """
        q = (query or "").strip()
        if not q:
            return {"ok": False, "error": "query 不能为空"}
        now = time.time()
        con = self._c()
        row = con.execute(
            "SELECT id, hits FROM workflow_demands WHERE tenant=? AND query=?",
            (tenant or "", q)).fetchone()
        if row:
            con.execute(
                "UPDATE workflow_demands SET hits=hits+1, ts=? WHERE id=?",
                (now, row["id"]))
            con.commit()
            return {"ok": True, "id": row["id"], "hits": int(row["hits"]) + 1,
                    "created": False}
        did = f"wfd_{int(now * 1000)}"
        con.execute(
            "INSERT INTO workflow_demands (id,ts,tenant,query,industry,"
            "scene_hint,hits,status,note) VALUES (?,?,?,?,?,?,1,'new','')",
            (did, now, tenant or "", q, industry or "", scene_hint or ""))
        con.commit()
        return {"ok": True, "id": did, "hits": 1, "created": True}

    def list_demands(self, *, status: str = "", keyword: str = "",
                     limit: int = 200) -> list[dict]:
        """⭐ 需求看板列表。"""
        q = "SELECT * FROM workflow_demands WHERE 1=1"
        args: list = []
        if status:
            q += " AND status=?"
            args.append(status)
        if keyword:
            q += " AND (query LIKE ? OR industry LIKE ?)"
            args.extend([f"%{keyword}%"] * 2)
        q += " ORDER BY ts DESC LIMIT ?"
        args.append(int(limit))
        rows = self._c().execute(q, args).fetchall()
        return [dict(r) for r in rows]

    def set_demand_status(self, demand_id: str, status: str,
                          note: str = "") -> bool:
        con = self._c()
        cur = con.execute(
            "UPDATE workflow_demands SET status=?, note=? WHERE id=?",
            (status, note, demand_id))
        con.commit()
        return cur.rowcount > 0

    def demand_stats(self) -> dict:
        rows = self._c().execute(
            "SELECT status, COUNT(*) c FROM workflow_demands GROUP BY status"
        ).fetchall()
        by_status = {r["status"]: int(r["c"]) for r in rows}
        total = sum(by_status.values())
        top = self._c().execute(
            "SELECT query, COUNT(*) c FROM workflow_demands "
            "GROUP BY query ORDER BY c DESC LIMIT 10").fetchall()
        return {"total": total, "by_status": by_status,
                "top": [{"query": r["query"], "hits": int(r["c"])}
                        for r in top]}


# ═════════════════════════════════════════════════════════════════════
#  模块级单例
# ═════════════════════════════════════════════════════════════════════
_STORE: WorkflowAssetStore | None = None
_STORE_LOCK = threading.Lock()


def get_asset_store() -> WorkflowAssetStore:
    global _STORE
    if _STORE is None:
        with _STORE_LOCK:
            if _STORE is None:
                _STORE = WorkflowAssetStore()
    return _STORE
