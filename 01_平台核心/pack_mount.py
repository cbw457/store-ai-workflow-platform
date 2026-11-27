# -*- coding: utf-8 -*-
"""
行业包挂载体系（平台底座 · 主线 A4）
=====================================

对应《优化完整版》：「行业包挂载体系：包启停、绑定租户、推荐技能与模板」

⛔ 原则
  1. **浅示范包**：美业 / 餐饮 / 零售 —— 够用即可，不做深度定制
     （深度行业功能靠真实商家反馈迭代 —— 用户原话）
  2. **不绕过既有守卫**：包只影响「技能可见性 + 推荐 + 权益」
     → 路由/溯源/闸门/权限语义**完全不变**
  3. **包绑定租户**：一个租户可同时挂多个包（跨行业经营常见）
  4. **停用包 → 其技能不参与路由**（复用 skill_library 的停用语义）

包的三种状态：
  · available  —— 平台已提供，未绑定任何租户
  · bound      —— 已绑定到至少一个租户
  · retired    —— 平台侧下线（不再可绑定）
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PACK_DIR = ROOT / "02_能力包"
DEFAULT_DB = ROOT / "07_知识库" / "pack_mount.sqlite"

#: ⭐ **浅示范包**（首发三套）
DEMO_PACKS = ["pack_beauty", "pack_catering", "pack_retail"]


@dataclass
class PackInfo:
    id: str = ""
    dirname: str = ""          # ⭐ 目录名（pack.beauty ↔ pack_beauty 不一致）
    name: str = ""
    version: str = ""
    summary: str = ""
    icon: str = "📦"
    source: str = "official"
    requires: str = ""          # 权益位（feat.pack_xxx）
    provides: list[str] = field(default_factory=list)
    agents: list[str] = field(default_factory=list)
    min_platform: str = ""
    demo: bool = False           # 是否浅示范包
    state: str = "available"     # available / bound / retired
    bound_tenants: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "id": self.id, "dirname": self.dirname,
            "name": self.name, "version": self.version,
            "summary": self.summary, "icon": self.icon, "source": self.source,
            "requires": self.requires, "provides": self.provides,
            "agents": self.agents, "min_platform": self.min_platform,
            "demo": self.demo, "state": self.state,
            "bound_tenants": self.bound_tenants,
            "bound_count": len(self.bound_tenants),
        }


DDL = """
-- 行业包 → 租户绑定
CREATE TABLE IF NOT EXISTS pack_bindings (
    pack_id     TEXT NOT NULL,
    tenant      TEXT NOT NULL,
    enabled     INTEGER NOT NULL DEFAULT 1,
    bound_at    REAL NOT NULL,
    note        TEXT DEFAULT '',
    PRIMARY KEY (pack_id, tenant)
);
CREATE INDEX IF NOT EXISTS idx_pb_tenant ON pack_bindings(tenant);

-- 包停用状态（平台侧：包本身可临时下线）
CREATE TABLE IF NOT EXISTS pack_states (
    pack_id     TEXT PRIMARY KEY,
    enabled     INTEGER NOT NULL DEFAULT 1,
    updated_at  REAL NOT NULL
);

-- 包的推荐技能与模板（运营可调）
CREATE TABLE IF NOT EXISTS pack_recommendations (
    pack_id     TEXT NOT NULL,
    kind        TEXT NOT NULL,      -- service / template
    ref_id      TEXT NOT NULL,
    sort_order  INTEGER NOT NULL DEFAULT 100,
    enabled     INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (pack_id, kind, ref_id)
);
"""


class PackMount:
    """行业包挂载体系。"""

    def __init__(self, db_path: Path | None = None):
        self.db_path = Path(db_path) if db_path else DEFAULT_DB
        # ⛔⛔⛔ **线程局部连接**（2026-11-25 实测踩到）
        #    HTTP server **每请求一个线程** → 共享连接会抛
        #    "SQLite objects created in a thread can only be used in
        #     that same thread"
        #    → 修法：threading.local() 每线程一份连接
        self._local = threading.local()
        self._init()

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

    def close(self):
        try:
            con = getattr(self._local, "con", None)
            if con is not None:
                con.close()
                self._local.con = None
        except Exception:
            pass

    def _init(self):
        self._c().commit()

    # ══════════════════════════════════════════════════════════════
    #  读取包清单
    # ══════════════════════════════════════════════════════════════
    def scan_packs(self) -> list[PackInfo]:
        """扫描 02_能力包 下的 manifest.yaml。"""
        out: list[PackInfo] = []
        if not PACK_DIR.exists():
            return out
        for d in sorted(PACK_DIR.iterdir()):
            if not d.is_dir() or d.name.startswith("_"):
                continue
            mf = d / "manifest.yaml"
            if not mf.exists():
                continue
            info = self._read_manifest(mf, d.name)
            if info:
                out.append(info)
        return out

    def _read_manifest(self, mf: Path, dirname: str) -> PackInfo | None:
        try:
            import yaml
            data = yaml.safe_load(mf.read_text(encoding="utf-8")) or {}
        except Exception:
            return None
        # ⛔⛔⛔ 兜底 id 的算法（2026-11-25 实测踩到）
        #   原来：`f"pack.{dirname}"` → 目录名是 pack_beauty → 得到
        #         **pack.pack_beauty**（双前缀）→ 权益位 feat.pack_beauty
        #         匹配不上 → 包绑不上（G11 守卫当场抓到）
        #   → 正确：目录名**去掉 pack_ 前缀**再加 pack.
        #   → pack_beauty → pack.beauty ✅
        _base = dirname[5:] if dirname.startswith("pack_") else dirname
        pid = str(data.get("id") or f"pack.{_base}")
        return PackInfo(
            id=pid,
            dirname=dirname,
            name=str(data.get("name") or dirname),
            version=str(data.get("version") or "0.0.0"),
            summary=str(data.get("summary") or ""),
            icon=str(data.get("icon") or "📦"),
            source=str(data.get("source") or "official"),
            requires=str(data.get("requires") or ""),
            provides=list(data.get("provides") or []),
            agents=list(data.get("agents") or []),
            min_platform=str(data.get("min_platform") or ""),
            demo=dirname in DEMO_PACKS,
        )

    # ══════════════════════════════════════════════════════════════
    #  清单（带状态与绑定信息）
    # ══════════════════════════════════════════════════════════════
    def list_packs(self, tenant: str = "") -> list[dict]:
        """
        列出全部包。

        ⛔ 若给了 tenant → 额外标 `available_for_me`（该租户是否可用）
          可用 = 包已启用 且 (未绑定 或 已绑定给该租户)
        """
        con = self._c()
        states = {r["pack_id"]: bool(r["enabled"]) for r in
                  con.execute("SELECT * FROM pack_states").fetchall()}
        binds: dict[str, list[str]] = {}
        for r in con.execute(
                "SELECT pack_id, tenant FROM pack_bindings "
                "WHERE enabled=1").fetchall():
            binds.setdefault(r["pack_id"], []).append(r["tenant"])

        out = []
        for p in self.scan_packs():
            if not states.get(p.id, True):
                p.state = "retired"
            elif p.id in binds:
                p.state = "bound"
            else:
                p.state = "available"
            p.bound_tenants = binds.get(p.id, [])
            d = p.to_dict()
            if tenant:
                mine = tenant in p.bound_tenants
                d["available_for_me"] = (p.state != "retired") and (
                    not p.bound_tenants or mine)
                d["bound_to_me"] = mine
            out.append(d)
        return out

    def get_pack(self, pack_id: str, tenant: str = "") -> dict | None:
        for p in self.list_packs(tenant):
            if p["id"] == pack_id:
                return p
        return None

    # ══════════════════════════════════════════════════════════════
    #  启停
    # ══════════════════════════════════════════════════════════════
    def set_pack_enabled(self, pack_id: str, enabled: bool) -> dict:
        """平台侧：包启用/下线。"""
        self._c().execute(
            "INSERT INTO pack_states (pack_id, enabled, updated_at) "
            "VALUES(?,?,?) ON CONFLICT(pack_id) DO UPDATE SET "
            "enabled=excluded.enabled, updated_at=excluded.updated_at",
            (pack_id, 1 if enabled else 0, time.time()))
        self._c().commit()
        return {"ok": True, "pack_id": pack_id, "enabled": bool(enabled)}

    def set_binding_enabled(self, pack_id: str, tenant: str,
                            enabled: bool) -> dict:
        """商家侧：挂载/卸载包（绑定记录本身可停用）。"""
        if enabled:
            self._c().execute(
                "INSERT INTO pack_bindings "
                "(pack_id,tenant,enabled,bound_at) VALUES(?,?,1,?) "
                "ON CONFLICT(pack_id,tenant) DO UPDATE SET enabled=1",
                (pack_id, tenant, time.time()))
        else:
            self._c().execute(
                "UPDATE pack_bindings SET enabled=0 "
                "WHERE pack_id=? AND tenant=?", (pack_id, tenant))
        self._c().commit()
        return {"ok": True, "pack_id": pack_id, "tenant": tenant,
                "enabled": bool(enabled)}

    # ══════════════════════════════════════════════════════════════
    #  绑定（需权益校验 —— 付费墙在服务端）
    # ══════════════════════════════════════════════════════════════
    def bind(self, pack_id: str, tenant: str, entitlement=None,
             force: bool = False) -> dict:
        """
        ⭐ **绑定行业包到租户**

        ⛔ 付费墙：包的 `requires` 权益位必须在租户的套餐里
           → **服务端校验**（不是 UI 藏按钮）
        ⛔ 已下线的包不能绑定
        """
        pk = self.get_pack(pack_id, tenant)
        if not pk:
            return {"ok": False, "error": f"行业包不存在：{pack_id}"}
        if pk["state"] == "retired":
            return {"ok": False, "error": f"行业包已下线：{pack_id}"}

        # ⛔ 权益校验（服务端）—— **付费墙必须真生效**
        #   ⚠️⚠️⚠️ 2026-11-25 实测踩到（严重）：
        #     原来调 `entitlement.has(tenant, feat)` —— **这个方法不存在**
        #     → 抛 AttributeError → 被 `except Exception: pass` 静默吞掉
        #     → **付费墙完全失效**（free 档也能开通付费行业包）
        #   → 正确 API 是 `entitlement.can(feat, tenant)`
        #   → 且**异常必须显式报错**，绝不静默放行
        if not force and entitlement is not None:
            feat = pk.get("requires") or ""
            if feat:
                try:
                    allowed = entitlement.can(feat, tenant)
                except Exception as e:
                    # ⛔ 权益校验异常 → **拒绝**（fail-closed），不是放行
                    return {"ok": False, "error":
                            f"权益校验异常，已拒绝开通：{type(e).__name__}",
                            "requires": feat, "check_failed": True}
                if not allowed:
                    # ⭐ 付费墙埋点（2026-11-25）
                    try:
                        from paywall_log import log_paywall
                        log_paywall(tenant, feature=pk.get("requires", ""),
                                    source="pack_mount",
                                    detail=f"绑定被拒 · pack={pid}")
                    except Exception:
                        pass
                    return {"ok": False, "need_upgrade": True,
                            "error": f"当前套餐暂不支持「{pk['name']}」，"
                                     f"需要「{feat}」权益",
                            "requires": feat}

        r = self.set_binding_enabled(pack_id, tenant, True)
        # ⛔ 绑包 → 该包的技能在租户可见（写 skill_states.pack）
        try:
            self._mark_skills(pack_id, tenant)
        except Exception:
            pass
        r["pack"] = pk
        return r

    def unbind(self, pack_id: str, tenant: str) -> dict:
        r = self.set_binding_enabled(pack_id, tenant, False)
        try:
            self._unmark_skills(pack_id, tenant)
        except Exception:
            pass
        return r

    def bound_packs(self, tenant: str) -> list[dict]:
        """某租户已挂载的包。"""
        return [p for p in self.list_packs(tenant) if p.get("bound_to_me")]

    def _pack_for_service(self, pack_id: str) -> list[str]:
        """包里包含哪些服务（从 service_catalog 查 pack 字段）。"""
        try:
            from router import get_catalog
            cat = get_catalog()
            return [s.id for s in cat.all()
                    if getattr(s, "pack", "") == pack_id]
        except Exception:
            return []

    def _mark_skills(self, pack_id: str, tenant: str) -> int:
        """把包的技能标记为该租户可见（写 skill_states.pack）。"""
        from skill_library import get_skill_library
        lib = get_skill_library()
        svc_ids = self._pack_for_service(pack_id)
        n = 0
        for sid in svc_ids:
            try:
                lib.set_state(sid, enabled=True, pack=pack_id)
                n += 1
            except Exception:
                pass
        return n

    def _unmark_skills(self, pack_id: str, tenant: str) -> int:
        from skill_library import get_skill_library
        lib = get_skill_library()
        svc_ids = self._pack_for_service(pack_id)
        n = 0
        for sid in svc_ids:
            try:
                lib.set_state(sid, enabled=False)
                n += 1
            except Exception:
                pass
        return n

    # ══════════════════════════════════════════════════════════════
    #  推荐技能与模板
    # ══════════════════════════════════════════════════════════════
    def set_recommendation(self, pack_id: str, kind: str, ref_id: str,
                           sort_order: int = 100) -> dict:
        if kind not in ("service", "template"):
            return {"ok": False, "error": "kind 只能是 service / template"}
        self._c().execute(
            "INSERT INTO pack_recommendations "
            "(pack_id,kind,ref_id,sort_order,enabled) VALUES(?,?,?,?,1) "
            "ON CONFLICT(pack_id,kind,ref_id) DO UPDATE SET "
            "sort_order=excluded.sort_order, enabled=1",
            (pack_id, kind, ref_id, sort_order))
        self._c().commit()
        return {"ok": True, "pack_id": pack_id, "kind": kind,
                "ref_id": ref_id}

    def recommendations(self, pack_id: str, tenant: str = "") -> dict:
        """
        ⭐ **包的推荐技能与模板**

        返回：
          services  —— 推荐技能（来自包 provides / 运营配置）
          templates —— 推荐模板（来自商家自定义模板，限该租户）
        """
        rows = self._c().execute(
            "SELECT kind, ref_id, sort_order FROM pack_recommendations "
            "WHERE pack_id=? AND enabled=1 ORDER BY sort_order, ref_id",
            (pack_id,)).fetchall()

        svc_ids = [r["ref_id"] for r in rows if r["kind"] == "service"]
        tpl_ids = [r["ref_id"] for r in rows if r["kind"] == "template"]

        # 兜底：包 manifest 的 provides 也算推荐技能
        pk = self.get_pack(pack_id, tenant)
        if pk:
            for s in pk.get("provides", []):
                if s not in svc_ids:
                    svc_ids.append(s)
            for s in self._pack_for_service(pack_id):
                if s not in svc_ids:
                    svc_ids.append(s)

        # ⭐ 服务详情（名称/分类）
        #   ⚠️ 行业包的能力**不在 service_catalog 里**（那里只有 21 个通用服务）
        #   → 必须从**能力注册表**取（77 个能力里含行业包能力）
        services = []
        cat_map: dict[str, dict] = {}
        try:
            from router import get_catalog
            cat = get_catalog()
            for s in cat.all():
                cat_map[s.id] = {"name": getattr(s, "name", s.id),
                                 "category": getattr(s, "category", "")}
        except Exception:
            pass
        cap_map: dict[str, dict] = {}
        # ⚠️ 能力注册表是**实例**（由 server 持有），没有模块级单例
        #   → 行业包能力名称直接从**包的 capabilities.py** 取
        #   → 包内每个能力类都有 id / name / category
        # ⛔ 目录名不一定是 pack_id 后缀（pack.beauty → 目录是 pack_beauty）
        #    → 两种命名都试
        _cands = []
        # ⭐ 优先用 manifest 对应的**真实目录名**
        for _p in self.scan_packs():
            if _p.id == pack_id and _p.dirname:
                _cands.append(_p.dirname)
        for _d in (pack_id.split(".")[-1], f"pack_{pack_id.split('.')[-1]}"):
            if _d not in _cands:
                _cands.append(_d)
        for dirname in _cands:
            f = PACK_DIR / dirname / "capabilities.py"
            if not f.exists():
                continue
            try:
                import importlib.util
                spec = importlib.util.spec_from_file_location(
                    f"_packcap_{dirname}", f)
                if not spec or not spec.loader:
                    continue
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                for attr in dir(mod):
                    obj = getattr(mod, attr)
                    cid = getattr(obj, "id", None)
                    if isinstance(cid, str) and "." in cid:
                        cap_map[cid] = {
                            "name": getattr(obj, "name", cid),
                            "category": getattr(obj, "category", ""),
                        }
            except Exception:
                pass
        for sid in svc_ids:
            info = cat_map.get(sid) or cap_map.get(sid) or {}
            services.append({
                "id": sid,
                "name": info.get("name") or sid,
                "category": info.get("category") or "",
                "source": ("service" if sid in cat_map else
                           ("capability" if sid in cap_map else "pack")),
            })

        # 推荐模板（限该租户）
        templates = []
        if tenant:
            try:
                from merchant_templates import get_store
                store = get_store()
                tpls = store.list(tenant)
                for t in tpls:
                    if not tpl_ids or t.get("template_key") in tpl_ids \
                            or t.get("id") in tpl_ids:
                        templates.append({
                            "id": t.get("id"),
                            "name": t.get("name"),
                            "template_key": t.get("template_key"),
                        })
            except Exception:
                templates = []

        return {"pack_id": pack_id, "services": services,
                "templates": templates}

    # ══════════════════════════════════════════════════════════════
    #  统计
    # ══════════════════════════════════════════════════════════════
    def stats(self) -> dict:
        con = self._c()
        packs = self.list_packs()
        bound = [p for p in packs if p["state"] == "bound"]
        demo = [p for p in packs if p["demo"]]
        tenants = con.execute(
            "SELECT COUNT(DISTINCT tenant) n FROM pack_bindings "
            "WHERE enabled=1").fetchone()["n"]
        return {
            "total_packs": len(packs),
            "bound_packs": len(bound),
            "demo_packs": len(demo),
            "bound_tenants": int(tenants or 0),
            "packs": [{"id": p["id"], "name": p["name"],
                       "state": p["state"], "demo": p["demo"],
                       "bound_count": p["bound_count"]} for p in packs],
        }


_MOUNT: PackMount | None = None


def get_mount() -> PackMount:
    global _MOUNT
    if _MOUNT is None:
        _MOUNT = PackMount()
    return _MOUNT
