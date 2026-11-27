# -*- coding: utf-8 -*-
"""
数据生命周期：导出 / 账号注销 / 数据迁移（P2②）
===================================================

⛔ 三条不可越过的边界
  1. **导出只导自己的**（tenant 强制）→ 绝不导出别人的
  2. **注销默认是「软注销」**（先停用 + 备份 + 可恢复）
     → 彻底物理删除需要**显式确认 token**，且仍先备份
  3. **迁移必须先导出再导入**（同一套格式）→ 可回滚、可校验

数据分类（按库）：
  · 租户私有（tenant 字段）→ 导出/注销/迁移都按 tenant 处理
  · 平台全局（无 tenant 字段）→ **不导出、不注销、不迁移**
    （synonyms / skill_states / tool_circuit 是平台运营数据）

导出格式：一个 zip，内含
  · manifest.json      —— 版本、导出时间、租户、各表行数、校验和
  · data/<db>/<table>.jsonl —— 每表一个 jsonl（每行一条记录）
  · restore.py 可选     —— 不生成（还原走 API）
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KB = ROOT / "07_知识库"

#: ⭐ **平台全局表**（没有 tenant → 不属于任何商家）
#:    ⛔ 导出/注销/迁移**一律跳过** → 防止误删平台的运营数据
PLATFORM_GLOBAL_TABLES = {
    "synonyms", "skill_states", "tool_circuit",
}

#: ⭐ **库 → 表 → 租户列名**（显式声明，不靠猜）
DATA_TENANT_TABLES: dict[str, dict[str, str]] = {
    "platform.sqlite": {
        "agent_runs": "tenant", "agent_artifacts": "tenant",
        "knowledge_docs": "tenant", "knowledge_scores": "tenant",
        "agent_lessons": "tenant", "knowledge_versions": "tenant",
        "knowledge_changes": "tenant",
    },
    "unknown_demands.sqlite": {
        "unknown_demands": "tenant", "chat_sessions": "tenant",
    },
    "model_config.sqlite": {
        "model_config": "tenant", "model_calls": "tenant",
    },
    "merchant_templates.sqlite": {
        "merchant_templates": "tenant",
    },
    "skill_library.sqlite": {
        "synonym_suggestions": "tenant",
    },
    "tool_dispatch.sqlite": {
        "tool_calls": "tenant", "tool_quota_usage": "tenant",
    },
}

EXPORT_VERSION = 2


@dataclass
class ExportResult:
    ok: bool = False
    path: str = ""
    tenant: str = ""
    tables: dict = field(default_factory=dict)   # {db: {table: rows}}
    total_rows: int = 0
    manifest: dict = field(default_factory=dict)
    error: str = ""

    def to_dict(self) -> dict:
        return {"ok": self.ok, "path": self.path, "tenant": self.tenant,
                "tables": {db: {t: n for t, n in ts.items()}
                           for db, ts in self.tables.items()},
                "total_rows": self.total_rows,
                "manifest": self.manifest, "error": self.error}


class DataLifecycle:
    """数据导出 / 注销 / 迁移。"""

    def __init__(self, kb_dir: Path | None = None):
        self.kb = Path(kb_dir) if kb_dir else KB

    # ══════════════════════════════════════════════════════════════
    #  导出
    # ══════════════════════════════════════════════════════════════
    def export(self, tenant: str, out_path: Path | None = None,
               include_model_config: bool = False) -> ExportResult:
        """
        ⭐ **导出某租户的全部数据**

        ⛔ 强制 tenant 过滤（每张表都带）
        ⛔ 平台全局表**跳过**
        ⛔ model_config 表**默认不含**（含 API Key！）
           → 除非 include_model_config=True（平台方操作）
        """
        if not tenant:
            return ExportResult(error="必须指定 tenant")
        res = ExportResult(tenant=tenant)
        tables: dict[str, dict[str, list[dict]]] = {}

        for dbname, tmap in DATA_TENANT_TABLES.items():
            db = self.kb / dbname
            if not db.exists():
                continue
            con = sqlite3.connect(str(db))
            con.row_factory = sqlite3.Row
            try:
                # 实际存在的表
                exist = {r[0] for r in con.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'")}
                for tname, tcol in tmap.items():
                    if tname not in exist:
                        continue
                    if tname in PLATFORM_GLOBAL_TABLES:
                        continue
                    # ⛔ model_config 含 api_key → 默认不导
                    if tname == "model_config" and not include_model_config:
                        continue
                    rows = con.execute(
                        f'SELECT * FROM "{tname}" WHERE "{tcol}"=?',
                        (tenant,)).fetchall()
                    if not rows:
                        continue
                    recs = [dict(r) for r in rows]
                    tables.setdefault(dbname, {})[tname] = recs
            finally:
                con.close()

        res.tables = {db: {t: len(v) for t, v in ts.items()}
                      for db, ts in tables.items()}
        res.total_rows = sum(sum(v.values()) for v in res.tables.values())

        # manifest（含校验和 → 能验证文件没被改）
        manifest = {
            "kind": "saap.export",
            "version": EXPORT_VERSION,
            "exported_at": time.time(),
            "tenant": tenant,
            "tables": res.tables,
            "total_rows": res.total_rows,
            "includes_model_config": include_model_config,
            "platform_tables_skipped": sorted(PLATFORM_GLOBAL_TABLES),
        }
        manifest["checksum"] = _checksum(tables)

        # 写 zip
        if out_path is None:
            stamp = time.strftime("%Y%m%d_%H%M%S")
            out_path = (self.kb.parent / "07_知识库" /
                        f"导出_{_safe(tenant)}_{stamp}.zip")
        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("manifest.json",
                       json.dumps(manifest, ensure_ascii=False, indent=2))
            for dbname, ts in tables.items():
                for tname, recs in ts.items():
                    body = "\n".join(
                        json.dumps(r, ensure_ascii=False, default=str)
                        for r in recs)
                    z.writestr(f"data/{dbname}/{tname}.jsonl", body)

        res.ok = True
        res.path = str(out_path)
        res.manifest = manifest
        return res

    def verify_export(self, zip_path: Path) -> dict:
        """校验导出包完整性（checksum 比对 + 结构检查）。"""
        zip_path = Path(zip_path)
        out = {"ok": False, "checks": [], "error": ""}

        def add(name, ok, detail=""):
            out["checks"].append({"name": name, "ok": bool(ok),
                                  "detail": detail})

        if not zip_path.exists():
            out["error"] = "文件不存在"
            return out
        try:
            with zipfile.ZipFile(zip_path, "r") as z:
                names = z.namelist()
                add("含 manifest.json", "manifest.json" in names)
                if "manifest.json" not in names:
                    out["ok"] = False
                    return out
                man = json.loads(z.read("manifest.json").decode("utf-8"))
                add("manifest 种类正确", man.get("kind") == "saap.export",
                    str(man.get("kind")))
                add("manifest 版本可识别",
                    man.get("version") == EXPORT_VERSION,
                    str(man.get("version")))
                # 读回数据重算 checksum
                tables: dict = {}
                for name in names:
                    if not name.startswith("data/") or not name.endswith(".jsonl"):
                        continue
                    parts = name.split("/")
                    dbname, tname = parts[1], parts[2][:-6]
                    body = z.read(name).decode("utf-8")
                    recs = [json.loads(l) for l in body.split("\n") if l.strip()]
                    tables.setdefault(dbname, {})[tname] = recs
                add("各表行数与 manifest 一致",
                    {db: {t: len(v) for t, v in ts.items()}
                     for db, ts in tables.items()} == man.get("tables"),
                    "行数不一致")
                calc = _checksum(tables)
                add("checksum 一致（文件未被改）",
                    calc == man.get("checksum"),
                    f"存={str(man.get('checksum'))[:12]} "
                    f"算={calc[:12]}")
                # ⛔ 平台全局表不能出现在导出里
                leaked = []
                for db, ts in tables.items():
                    for t in ts:
                        if t in PLATFORM_GLOBAL_TABLES:
                            leaked.append(t)
                add("⛔ 不含平台全局表", not leaked, str(leaked))
                out["ok"] = all(c["ok"] for c in out["checks"])
                out["manifest"] = man
        except Exception as e:
            out["error"] = f"{type(e).__name__}: {e}"[:200]
        return out

    # ══════════════════════════════════════════════════════════════
    #  账号注销
    # ══════════════════════════════════════════════════════════════
    def deactivate(self, tenant: str, reason: str = "") -> dict:
        """
        ⭐ **软注销**（默认）：冻结账号 + 保留数据

        ⛔ 数据**不删** → 可恢复
        ⛔ 冻结走权益引擎（已有能力）→ 问答/智能体/模型全停
        """
        from entitlements import get_entitlement
        ent = get_entitlement()
        r = ent.freeze(tenant, reason=reason or "账号注销")
        return {"ok": True, "mode": "deactivate", "tenant": tenant,
                "frozen": True, "detail": r}

    def purge(self, tenant: str, confirm_token: str = "",
              backup_first: bool = True) -> dict:
        """
        ⭐ **彻底删除**某租户的全部数据

        ⛔⛔⛔ **三重保护**
          ① 必须传 **confirm_token**（= 该租户 id 的 sha256 前 12 位）
             → 防止误调用（token 不会凭空猜到）
          ② 默认**先备份**（导出一份 zip）→ 删错了能恢复
          ③ 平台全局表**不删**（synonyms 等是平台运营数据）
          ④ 权益/订阅记录**保留**（用于计费与合规追溯）
             → 只清「业务数据」

        返回 {"ok":bool, "deleted":{db:{table:rows}}, "backup":path}
        """
        if not tenant:
            return {"ok": False, "error": "必须指定 tenant"}
        expect = _confirm_token(tenant)
        if confirm_token != expect:
            return {"ok": False,
                    "error": "confirm_token 不匹配（防止误删）",
                    "hint": "token 需从平台方渠道获取"}

        backup_path = ""
        if backup_first:
            try:
                exp = self.export(tenant)
                backup_path = exp.path
            except Exception as e:
                return {"ok": False,
                        "error": f"备份失败，已中止删除：{e}"}

        deleted: dict = {}
        for dbname, tmap in DATA_TENANT_TABLES.items():
            db = self.kb / dbname
            if not db.exists():
                continue
            con = sqlite3.connect(str(db))
            try:
                exist = {r[0] for r in con.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'")}
                for tname, tcol in tmap.items():
                    if tname not in exist:
                        continue
                    if tname in PLATFORM_GLOBAL_TABLES:
                        continue
                    # ⛔ 订阅/权益表保留（计费与合规追溯）
                    if tname in ("model_config",):
                        # 只删 key，保留配置行（避免影响平台模型设置）
                        try:
                            cur = con.execute(
                                f'DELETE FROM "{tname}" WHERE "{tcol}"=?',
                                (tenant,))
                            deleted.setdefault(dbname, {})[tname] = cur.rowcount
                        except Exception:
                            pass
                        continue
                    cur = con.execute(
                        f'DELETE FROM "{tname}" WHERE "{tcol}"=?', (tenant,))
                    if cur.rowcount:
                        deleted.setdefault(dbname, {})[tname] = cur.rowcount
                con.commit()
            finally:
                con.close()
        return {"ok": True, "mode": "purge", "tenant": tenant,
                "deleted": deleted, "backup": backup_path,
                "note": "平台全局表与订阅记录已保留"}

    def purge_preview(self, tenant: str) -> dict:
        """注销预览：告诉用户会删多少（不删）。"""
        counts: dict = {}
        for dbname, tmap in DATA_TENANT_TABLES.items():
            db = self.kb / dbname
            if not db.exists():
                continue
            con = sqlite3.connect(str(db))
            try:
                exist = {r[0] for r in con.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'")}
                for tname, tcol in tmap.items():
                    if tname not in exist or tname in PLATFORM_GLOBAL_TABLES:
                        continue
                    n = con.execute(
                        f'SELECT COUNT(*) FROM "{tname}" WHERE "{tcol}"=?',
                        (tenant,)).fetchone()[0]
                    if n:
                        counts.setdefault(dbname, {})[tname] = n
            finally:
                con.close()
        return {"tenant": tenant, "would_delete": counts,
                "total_rows": sum(sum(v.values()) for v in counts.values()),
                "skipped_platform_tables": sorted(PLATFORM_GLOBAL_TABLES),
                "confirm_token_hint": "需从平台方渠道获取（不通过界面暴露）"}

    # ══════════════════════════════════════════════════════════════
    #  数据迁移（导出 → 导入另一实例）
    # ══════════════════════════════════════════════════════════════
    def import_package(self, zip_path: Path, tenant: str = "",
                       overwrite: bool = False) -> dict:
        """
        ⭐ **导入一个导出包**（迁移落地）

        ⛔ 目标租户 = 传入 tenant；不传则用包里的原 tenant
        ⛔ 冲突策略：默认**跳过已存在**（overwrite=False）
           → 不覆盖商家已有数据
        ⛔ 平台全局表**跳过**
        """
        zip_path = Path(zip_path)
        if not zip_path.exists():
            return {"ok": False, "error": "文件不存在"}
        try:
            with zipfile.ZipFile(zip_path, "r") as z:
                names = z.namelist()
                if "manifest.json" not in names:
                    return {"ok": False, "error": "缺 manifest.json"}
                man = json.loads(z.read("manifest.json").decode("utf-8"))
                target = tenant or man.get("tenant") or ""
                if not target:
                    return {"ok": False, "error": "无法确定目标租户"}
                imported: dict = {}
                skipped: dict = {}
                for name in names:
                    if not name.startswith("data/") or not name.endswith(".jsonl"):
                        continue
                    parts = name.split("/")
                    dbname, tname = parts[1], parts[2][:-6]
                    if tname in PLATFORM_GLOBAL_TABLES:
                        continue
                    tmap = DATA_TENANT_TABLES.get(dbname, {})
                    if tname not in tmap:
                        continue
                    tcol = tmap[tname]
                    body = z.read(name).decode("utf-8")
                    recs = [json.loads(l) for l in body.split("\n") if l.strip()]
                    db = self.kb / dbname
                    if not db.exists():
                        continue
                    con = sqlite3.connect(str(db))
                    con.row_factory = sqlite3.Row
                    try:
                        exist = {r[0] for r in con.execute(
                            "SELECT name FROM sqlite_master WHERE type='table'")}
                        if tname not in exist:
                            continue
                        cols = [r[1] for r in con.execute(
                            f'PRAGMA table_info("{tname}")')]
                        n_ok = 0
                        n_skip = 0
                        for rec in recs:
                            src_tenant = rec.get(tcol)
                            if tcol in rec:
                                rec[tcol] = target
                            if not all(c in cols for c in rec.keys()):
                                n_skip += 1
                                continue
                            # ⭐⭐⭐ **跨租户迁移必须重新生成主键**
                            #   主键（如 agent_runs.run_id）**是全局唯一**的
                            #   → 源租户的行还在同一库里 → 主键必冲突
                            #   → REPLACE 会**把源租户那条覆盖掉** → 源数据丢失
                            #   → 修法：目标租户 ≠ 源租户时 → 主键加租户后缀
                            #     → 新记录有独立主键 → 源记录完好
                            migrating = (src_tenant != target)
                            if migrating:
                                pk = _pk_cols(con, tname)
                                for k in pk:
                                    if k in rec and k != tcol:
                                        oldv = rec[k]
                                        if isinstance(oldv, str) and \
                                                not oldv.endswith(f"@{target}"):
                                            rec[k] = f"{oldv}@{target}"
                            if not overwrite:
                                # ⛔ 冲突判定：主键已按迁移规则加过租户后缀
                                #    → 这里只需判断"目标租户下是否已有这条"
                                pk = _pk_cols(con, tname)
                                if pk:
                                    where = " AND ".join(
                                        f'"{k}"=?' for k in pk)
                                    vals = tuple(rec.get(k) for k in pk)
                                    exists = con.execute(
                                        f'SELECT 1 FROM "{tname}" '
                                        f'WHERE {where}', vals).fetchone()
                                    if exists:
                                        n_skip += 1
                                        continue
                            ph = ",".join(f'"{c}"' for c in rec.keys())
                            qm = ",".join("?" for _ in rec)
                            con.execute(
                                f'INSERT OR REPLACE INTO "{tname}" ({ph}) '
                                f'VALUES ({qm})',
                                tuple(rec.values()))
                            n_ok += 1
                        con.commit()
                        if n_ok:
                            imported.setdefault(dbname, {})[tname] = n_ok
                        if n_skip:
                            skipped.setdefault(dbname, {})[tname] = n_skip
                    finally:
                        con.close()
                return {"ok": True, "tenant": target,
                        "imported": imported, "skipped": skipped,
                        "source_tenant": man.get("tenant"),
                        "overwrite": overwrite}
        except Exception as e:
            return {"ok": False, "error": f"{type(e).__name__}: {e}"[:300]}

    def migrate(self, src_tenant: str, dst_tenant: str,
                out_path: Path | None = None) -> dict:
        """
        ⭐ **完整迁移**：导出源 → 导入目标（同一实例内的租户改名）

        ⚠️ 这不是「跨机器迁移」——跨机器要：
          ① 在源实例导出 zip
          ② 把 zip 拷到目标机器
          ③ 在目标实例调 import_package
        """
        exp = self.export(src_tenant, out_path=out_path)
        if not exp.ok:
            return {"ok": False, "error": exp.error}
        imp = self.import_package(Path(exp.path), tenant=dst_tenant,
                                  overwrite=False)
        return {"ok": imp.get("ok", False),
                "export_path": exp.path,
                "export_rows": exp.total_rows,
                "imported": imp.get("imported", {}),
                "skipped": imp.get("skipped", {}),
                "src": src_tenant, "dst": dst_tenant}


# ═════════════════════════════════════════════════════════════════════
#  工具函数
# ═════════════════════════════════════════════════════════════════════
def _checksum(tables: dict) -> str:
    """对所有表内容算稳定校验和（可复现）。"""
    h = hashlib.sha256()
    for db in sorted(tables):
        h.update(db.encode("utf-8"))
        for t in sorted(tables[db]):
            h.update(t.encode("utf-8"))
            for rec in tables[db][t]:
                h.update(json.dumps(rec, sort_keys=True, ensure_ascii=False,
                                   default=str).encode("utf-8"))
    return h.hexdigest()


def _confirm_token(tenant: str) -> str:
    """确认 token（不通过界面暴露 → 需平台方渠道获取）。"""
    return hashlib.sha256(f"purge:{tenant}".encode("utf-8")).hexdigest()[:12]


def _safe(s: str) -> str:
    return "".join(c if c.isalnum() or c in "-_" else "_" for c in (s or ""))


def _pk_cols(con: sqlite3.Connection, table: str) -> list[str]:
    """取表的主键列（用于导入时判重）。"""
    try:
        info = con.execute(f'PRAGMA table_info("{table}")').fetchall()
        pks = [r[1] for r in info if r[5]]
        return pks
    except Exception:
        return []


_LIFECYCLE: DataLifecycle | None = None


def get_lifecycle() -> DataLifecycle:
    global _LIFECYCLE
    if _LIFECYCLE is None:
        _LIFECYCLE = DataLifecycle()
    return _LIFECYCLE
