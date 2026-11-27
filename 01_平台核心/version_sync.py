# -*- coding: utf-8 -*-
"""
私有化版本同步策略（主线 B ③）
==============================

对应验收拍板：
  1. 平台核心、行业包、模板池、帮助中心配置，**各自维护独立版本号**
  2. 同步三档：**仅提示 / 提示并可下载 / 一键更新**
     → 一键更新前**自动备份**，支持**回滚**
  3. 严格边界：**只同步业务资产**
     → 绝不同步密钥 / 运行时配置 / 租户数据
     → **默认不自动更新**
  4. 保持 fail-closed / 租户隔离 / 线程局部连接
  5. 全部纳入回归套件

⛔⛔⛔ **同步白名单（硬边界）**
   ✅ 允许同步：行业包目录 / 模板池 / 帮助中心 YAML / 平台核心版本声明
   ⛔ 绝不���步：
      · 任何密钥（*.key / *.pem / *_key.b64 / .env）
      · 运行时配置（model_config.sqlite / settings.json 里的密钥字段）
      · 租户数据（platform.sqlite / unknown_demands.sqlite / …）
      · 智能体模板（03_智能体模板）—— 含业务编排，**人工审核后才发版**
   → 违反白名单 → **直接拒绝**，不静默跳过

⛔ 同步模式（sync_mode）：
   · notify      —— 仅提示有新版（**默认**）
   · notify_download —— 提示 + 可下载（不自动装）
   · manual      —— 可一键更新（仍需人工点确认）
   ⛔ **永不自动更新**（没有 auto 档）
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
import threading
import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KB = ROOT / "07_知识库"
SYNC_DB = KB / "version_sync.sqlite"
BACKUP_DIR = KB / "_版本备份"


# ═════════════════════════════════════════════════════════════════════
#  版本单元定义
# ═════════════════════════════════════════════════════════════════════
@dataclass
class Unit:
    """一个可同步的版本单元。"""
    key: str = ""            # 唯一标识
    title: str = ""          # 展示名
    kind: str = "asset"      # core / pack / template_pool / help
    path: str = ""           # 相对 ROOT 的路径
    version: str = "0.0.0"
    policy: str = "notify"   # notify / notify_download / manual
    files: list[str] = field(default_factory=list)   # 相对该单元的文件
    desc: str = ""
    display_name: str = ""   # ⭐ 展示名（行业包用 manifest 的中文名）

    def to_dict(self) -> dict:
        return {"key": self.key, "title": self.title, "kind": self.kind,
                "path": self.path, "version": self.version,
                "policy": self.policy, "files": self.files,
                "desc": self.desc, "display_name": self.display_name}


#: ⭐ **同步白名单** —— 只有这些单元可被同步
#:   （任何不在此列表的单元 → 拒绝）
SYNC_ALLOWED_KINDS = ("core", "pack", "template_pool", "help")

#: ⭐ **禁止同步的路径特征**（命中即拒绝整个操作）
FORBIDDEN_PATTERNS = (
    ".env", "private_key", ".pem", ".key", "secret",
    "model_config", "settings.json",
    "platform.sqlite", "unknown_demands", "merchant_templates.sqlite",
    "skill_library", "tool_dispatch", "platform_base",
    "model_calls", "telemetry",
)

#: ⭐ **同步模式**（默认 notify；**没有 auto**）
SYNC_POLICIES = ("notify", "notify_download", "manual")


# ═════════════════════════════════════════════════════════════════════
#  存储
# ═════════════════════════════════════════════════════════════════════
DDL = """
-- 本地已安装版本
CREATE TABLE IF NOT EXISTS installed_versions (
    unit_key   TEXT PRIMARY KEY,
    version    TEXT NOT NULL,
    checksum   TEXT NOT NULL DEFAULT '',
    policy     TEXT NOT NULL DEFAULT 'notify',
    updated_at REAL NOT NULL
);

-- 远端可用版本（平台方推送的清单）
CREATE TABLE IF NOT EXISTS remote_versions (
    unit_key   TEXT PRIMARY KEY,
    version    TEXT NOT NULL,
    checksum   TEXT NOT NULL DEFAULT '',
    policy     TEXT NOT NULL DEFAULT 'notify',
    url        TEXT NOT NULL DEFAULT '',
    notes      TEXT NOT NULL DEFAULT '',
    published_at REAL NOT NULL DEFAULT 0
);

-- 更新历史（可回滚）
CREATE TABLE IF NOT EXISTS sync_history (
    id         TEXT PRIMARY KEY,
    ts         REAL NOT NULL,
    unit_key   TEXT NOT NULL,
    from_ver   TEXT NOT NULL DEFAULT '',
    to_ver     TEXT NOT NULL DEFAULT '',
    action     TEXT NOT NULL,          -- update / rollback
    backup     TEXT NOT NULL DEFAULT '',
    ok         INTEGER NOT NULL DEFAULT 1,
    message    TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_sh_ts ON sync_history(ts DESC);
CREATE INDEX IF NOT EXISTS idx_sh_unit ON sync_history(unit_key, ts DESC);

-- 同步模式设置（全局）
CREATE TABLE IF NOT EXISTS sync_settings (
    k TEXT PRIMARY KEY,
    v TEXT NOT NULL
);
"""


class VersionSync:
    """
    ⭐ **私有化版本同步管理器**

    用法：
        vs = VersionSync()
        vs.installed()          # 本地已装版本
        vs.check_updates()      # 有哪些可更新
        vs.apply_update(key, version)   # 一键更新（先备份）
        vs.rollback(history_id)          # 回滚
    """

    def __init__(self, db_path: Path | None = None,
                 backup_dir: Path | None = None):
        self.db_path = Path(db_path) if db_path else SYNC_DB
        self.backup_dir = Path(backup_dir) if backup_dir else BACKUP_DIR
        # ⛔ 线程局部连接（HTTP 每请求一线程）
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
    #  同步模式
    # ══════════════════════════════════════════════════════════════
    def policy(self) -> str:
        """当前同步模式（**默认 notify**）。"""
        row = self._c().execute(
            "SELECT v FROM sync_settings WHERE k='policy'").fetchone()
        p = row["v"] if row else "notify"
        return p if p in SYNC_POLICIES else "notify"

    def set_policy(self, policy: str) -> dict:
        """
        设置同步模式。

        ⛔ **不接受 auto** —— 永不自动更新
        ⛔ 非法值 → 拒绝
        """
        if policy not in SYNC_POLICIES:
            return {"ok": False,
                    "error": f"同步模式只能是：{'、'.join(SYNC_POLICIES)}"
                             f"（没有自动更新档）"}
        self._c().execute(
            "INSERT INTO sync_settings (k,v) VALUES('policy',?) "
            "ON CONFLICT(k) DO UPDATE SET v=excluded.v", (policy,))
        self._c().commit()
        return {"ok": True, "policy": policy}

    # ══════════════════════════════════════════════════════════════
    #  版本单元
    # ══════════════════════════════════════════════════════════════
    def units(self) -> list[Unit]:
        """
        ⭐ **列出所有版本单元**（各自独立版本号）

        · 平台核心  → `01_平台核心/__version__.json`
        · 行业包    → 各 pack 的 manifest.yaml 的 version
        · 模板池    → `01_平台核心/merchant_templates.py` 里的 POOL_VERSION
        · 帮助中心  → `04_工作流/help_center.yaml` 的 version
        """
        out: list[Unit] = []
        # ① 平台核心
        out.append(self._core_unit())
        # ② 行业包
        out.extend(self._pack_units())
        # ③ 模板池
        out.append(self._template_pool_unit())
        # ④ 帮助中心
        out.append(self._help_unit())
        return out

    def _core_unit(self) -> Unit:
        vf = ROOT / "01_平台核心" / "__version__.json"
        ver, files = "0.0.0", []
        if vf.exists():
            try:
                d = json.loads(vf.read_text(encoding="utf-8"))
                ver = str(d.get("version") or "0.0.0")
                files = list(d.get("files") or [])
            except Exception:
                pass
        # ⛔ display_name 留空 → 前端用类型标签显示"平台核心"
        #    （原来也填"平台核心" → 标签+标题重复显示两遍）
        return Unit(key="core", title="平台核心", kind="core",
                    path="01_平台核心", version=ver,
                    policy=self._unit_policy("core"), files=files,
                    desc="平台运行时（不含密钥与租户数据）",
                    display_name="")

    def _pack_units(self) -> list[Unit]:
        out = []
        pd = ROOT / "02_能力包"
        if not pd.exists():
            return out
        for d in sorted(pd.iterdir()):
            if not d.is_dir() or d.name.startswith("_"):
                continue
            mf = d / "manifest.yaml"
            if not mf.exists():
                continue
            ver = "0.0.0"
            pid = f"pack.{d.name.replace('pack_', '')}"
            disp = ""
            try:
                import yaml
                data = yaml.safe_load(mf.read_text(encoding="utf-8")) or {}
                ver = str(data.get("version") or "0.0.0")
                pid = str(data.get("id") or pid)
                # ⭐ 展示名用 manifest 的中文名（不给商家看内部 id）
                disp = str(data.get("name") or "")
            except Exception:
                pass
            files = [str(f.relative_to(ROOT)).replace("\\", "/")
                     for f in sorted(d.rglob("*"))
                     if f.is_file() and "__pycache__" not in str(f)]
            out.append(Unit(key=pid,
                            title=(disp or f"行业包 · {d.name}"),
                            kind="pack", path=f"02_能力包/{d.name}",
                            version=ver, policy=self._unit_policy(pid),
                            files=files, desc="门店行业专属能力",
                            display_name=disp))
        return out

    def _template_pool_unit(self) -> Unit:
        ver = "0.0.0"
        try:
            from merchant_templates import POOL_VERSION
            ver = POOL_VERSION
        except Exception:
            pass
        return Unit(key="template_pool", title="受限模板池",
                    kind="template_pool", path="01_平台核心/merchant_templates.py",
                    version=ver, policy=self._unit_policy("template_pool"),
                    files=["01_平台核心/merchant_templates.py"],
                    desc="商家自定义模板的预置骨架（不含商家填写内容）")

    def _help_unit(self) -> Unit:
        ver = "0.0.0"
        f = ROOT / "04_工作流" / "help_center.yaml"
        if f.exists():
            try:
                import yaml
                d = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
                ver = str(d.get("version") or "0.0.0")
            except Exception:
                pass
        return Unit(key="help_center", title="帮助中心配置",
                    kind="help", path="04_工作流/help_center.yaml",
                    version=ver, policy=self._unit_policy("help_center"),
                    files=["04_工作流/help_center.yaml"],
                    desc="商家引导文案（静态配置）")

    def _unit_policy(self, key: str) -> str:
        row = self._c().execute(
            "SELECT policy FROM installed_versions WHERE unit_key=?",
            (key,)).fetchone()
        if row:
            p = row["policy"]
            if p in SYNC_POLICIES:
                return p
        return self.policy()

    # ══════════════════════════════════════════════════════════════
    #  已装 / 远端版本
    # ══════════════════════════════════════════════════════════════
    def installed(self) -> dict:
        """本地已装版本（含未登记的单元）。"""
        rows = {r["unit_key"]: dict(r) for r in self._c().execute(
            "SELECT * FROM installed_versions").fetchall()}
        out = []
        for u in self.units():
            rec = rows.get(u.key, {})
            out.append({
                "key": u.key, "title": u.title, "kind": u.kind,
                # ⛔ display_name 为空时**不回落 title**
                #   → 否则 core 单元显示「平台核心 平台核心 v1.0.0」（标题重复）
                #   → 前端已有类型标签（平台核心/行业包…）→ 空着即可
                "display_name": u.display_name,
                "version": u.version,
                "recorded": rec.get("version") or "",
                "policy": u.policy,
                "files": len(u.files),
                "desc": u.desc,
                "registered": u.key in rows,
            })
        return {"policy": self.policy(), "units": out}

    def publish_remote(self, unit_key: str, version: str,
                       checksum: str = "", policy: str = "notify",
                       url: str = "", notes: str = "") -> dict:
        """
        ⭐ **平台方推送远端版本**（登记到本地"可用清单"）

        ⛔ unit_key 必须在白名单内
        ⛔ policy 不能是 auto
        """
        if policy not in SYNC_POLICIES:
            return {"ok": False, "error": "非法同步模式"}
        unit = self._find_unit(unit_key)
        if not unit:
            return {"ok": False, "error": f"未知版本单元：{unit_key}"}
        if unit.kind not in SYNC_ALLOWED_KINDS:
            return {"ok": False, "error": "该单元不在同步白名单内"}
        self._c().execute(
            "INSERT INTO remote_versions "
            "(unit_key,version,checksum,policy,url,notes,published_at) "
            "VALUES(?,?,?,?,?,?,?) ON CONFLICT(unit_key) DO UPDATE SET "
            "version=excluded.version, checksum=excluded.checksum, "
            "policy=excluded.policy, url=excluded.url, "
            "notes=excluded.notes, published_at=excluded.published_at",
            (unit_key, version, checksum, policy, url, notes, time.time()))
        self._c().commit()
        return {"ok": True, "unit_key": unit_key, "version": version,
                "policy": policy}

    def _find_unit(self, key: str) -> Unit | None:
        for u in self.units():
            if u.key == key:
                return u
        return None

    def check_updates(self) -> dict:
        """
        ⭐ **检查可更新**

        返回每个单元：本地版本 / 远端版本 / 是否可更新 / 策略 / 是否允许一键更新
        """
        cur = self.policy()
        remotes = {r["unit_key"]: dict(r) for r in self._c().execute(
            "SELECT * FROM remote_versions").fetchall()}
        items = []
        for u in self.units():
            r = remotes.get(u.key)
            remote_ver = r["version"] if r else ""
            newer = bool(remote_ver) and _ver_gt(remote_ver, u.version)
            # ⛔ 能不能一键更新 = 策略允许 + 单元在白名单 + 有远端版本
            can_update = (newer and cur == "manual"
                          and u.kind in SYNC_ALLOWED_KINDS)
            items.append({
                "key": u.key, "title": u.title, "kind": u.kind,
                "local_version": u.version,
                "remote_version": remote_ver or "",
                "newer": newer,
                "policy": u.policy,
                "current_mode": cur,
                "can_update": can_update,
                "can_download": (newer and cur in
                                 ("notify_download", "manual")),
                "notes": (r or {}).get("notes", ""),
                "url": (r or {}).get("url", ""),
            })
        return {"policy": cur, "items": items,
                "update_count": sum(1 for i in items if i["newer"])}

    # ══════════════════════════════════════════════════════════════
    #  更新 / 回滚
    # ══════════════════════════════════════════════════════════════
    def apply_update(self, unit_key: str, version: str = "",
                     source_dir: Path | None = None) -> dict:
        """
        ⭐ **一键更新**

        流程：
          ① 校验单元在白名单 + 策略允许 manual
          ② **自动备份**当前版本
          ③ 应用更新（从 source_dir 覆盖，或登记远端版本号）
          ④ 写历史（可回滚）
          ⑤ 失败 → **自动回滚**

        ⛔ 备份命中禁同步路径 → 拒绝（不备份敏感文件）
        """
        unit = self._find_unit(unit_key)
        if not unit:
            return {"ok": False, "error": f"未知版本单元：{unit_key}"}
        if unit.kind not in SYNC_ALLOWED_KINDS:
            return {"ok": False, "error": "该单元不在同步白名单内"}
        if self.policy() != "manual":
            return {"ok": False,
                    "error": f"当前同步模式是「{self.policy()}」，"
                             f"不能一键更新（请切到 manual）"}
        remote = self._c().execute(
            "SELECT * FROM remote_versions WHERE unit_key=?",
            (unit_key,)).fetchone()
        if not remote and not source_dir:
            return {"ok": False, "error": "没有可用的更新来源"}
        target_ver = version or (remote["version"] if remote else "")
        if not target_ver:
            return {"ok": False, "error": "缺少目标版本号"}

        # ① 备份资产
        try:
            backup = self._backup(unit)
        except Exception as e:
            return {"ok": False, "error": f"备份失败，已中止更新：{e}"}

        # ①b ⭐ **业务库轻量快照**（2026-11-25 需求）
        #    "更新前自动备份平台资产，同时支持业务库轻量快照"
        #    → 快照**独立于资产备份**（只含业务数据，不含程序文件）
        #    → 快照**失败不阻断更新**（快照是保护，不是前置条件）
        #       但会记录在返回里，让用户知道"这次没快照成功"
        snapshot = {}
        try:
            from business_snapshot import (take_snapshot,
                                          mark_snapshot_dir_protected)
            mark_snapshot_dir_protected()
            # ⛔⛔⛔ **必须显式指定 db_dir**（2026-11-25 强制隔离）
            #   业务快照接口禁止使用默认值 → 防止测试与生产串库
            from business_snapshot import KB as _BS_KB
            snapshot = take_snapshot(
                version=target_ver,
                note=f"更新前自动快照 · 单元={unit_key}",
                db_dir=_BS_KB)
        except Exception as e:
            snapshot = {"ok": False, "error": f"{type(e).__name__}: {e}"}

        # ② 应用
        try:
            applied = self._apply_files(unit, source_dir)
            self._record_installed(unit, target_ver)
            self._write_history(unit, unit.version, target_ver, "update",
                                backup, True, applied)
            return {"ok": True, "unit_key": unit_key,
                    "from_version": unit.version, "to_version": target_ver,
                    "backup": backup, "applied": applied,
                    "business_snapshot": snapshot}
        except Exception as e:
            # ⛔ 失败 → 自动回滚
            rolled = False
            try:
                self._restore(backup)
                rolled = True
            except Exception:
                pass
            self._write_history(unit, unit.version, target_ver, "update",
                                backup, False, f"{type(e).__name__}: {e}")
            return {"ok": False, "error": f"更新失败：{e}",
                    "rolled_back": rolled, "backup": backup,
                    "business_snapshot": snapshot}

    def rollback(self, history_id: str) -> dict:
        """⭐ **回滚**到某次历史备份。"""
        row = self._c().execute(
            "SELECT * FROM sync_history WHERE id=?", (history_id,)).fetchone()
        if not row:
            return {"ok": False, "error": "找不到该历史记录"}
        backup = row["backup"]
        if not backup or not Path(backup).exists():
            return {"ok": False, "error": "备份已丢失，无法回滚"}
        unit = self._find_unit(row["unit_key"])
        if not unit:
            return {"ok": False, "error": "版本单元已不存在"}
        try:
            self._restore(Path(backup))
        except Exception as e:
            return {"ok": False, "error": f"回滚失败：{e}"}
        self._write_history(unit, row["to_ver"], row["from_ver"], "rollback",
                            backup, True, "手动回滚")
        return {"ok": True, "unit_key": row["unit_key"],
                "restored_from": backup}

    def history(self, unit_key: str = "", limit: int = 50) -> list[dict]:
        q = "SELECT * FROM sync_history"
        args: list = []
        if unit_key:
            q += " WHERE unit_key=?"
            args.append(unit_key)
        q += " ORDER BY ts DESC LIMIT ?"
        args.append(int(limit))
        return [dict(r) for r in self._c().execute(q, args).fetchall()]

    # ══════════════════════════════════════════════════════════════
    #  备份 / 恢复
    # ══════════════════════════════════════════════════════════════
    def _backup(self, unit: Unit) -> str:
        """⭐ 备份单元当前文件（**只备份白名单内的文件**）。"""
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d_%H%M%S")
        zpath = self.backup_dir / f"{unit.key}_{stamp}.zip"
        with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
            for rel in unit.files:
                if _is_forbidden(rel):
                    continue        # ⛔ 敏感文件不备份
                f = ROOT / rel
                if f.exists() and f.is_file():
                    z.write(f, rel)
        return str(zpath)

    def _restore(self, backup: str) -> int:
        """从备份恢复文件（返回恢复数量）。"""
        n = 0
        with zipfile.ZipFile(backup, "r") as z:
            for rel in z.namelist():
                if _is_forbidden(rel):
                    continue
                dst = ROOT / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                with z.open(rel) as src, open(dst, "wb") as out:
                    shutil.copyfileobj(src, out)
                n += 1
        return n

    def _apply_files(self, unit: Unit, source_dir: Path | None) -> int:
        """
        从 source_dir 应用文件（没有 source_dir → 只登记版本号）。

        ⛔⛔⛔ **必须扫描整个来源目录**（2026-11-25 实测踩到）
           原来只遍历 `unit.files`（本单元该有的文件）
           → 来源目录里**多出来的**敏感文件（如 07_知识库/settings.json）
              **根本不会被碰** → 静默跳过 → **边界形同虚设**
           → 修法：**先全量扫描来源目录**，命中禁同步路径 → **整个更新拒绝**
        """
        if not source_dir:
            return 0
        source_dir = Path(source_dir)
        if not source_dir.exists():
            raise FileNotFoundError(f"更新来源不存在：{source_dir}")

        # ① 全量扫描来源目录（⛔ 命中即拒绝整个更新）
        violations = []
        for f in source_dir.rglob("*"):
            if not f.is_file():
                continue
            rel = f.relative_to(source_dir).as_posix()
            if _is_forbidden(rel):
                violations.append(rel)
        if violations:
            raise PermissionError(
                f"更新包含禁同步路径，已拒绝整个更新：{violations[:5]}")

        # ② ⛔⛔⛔ **业务目录保护标记扫描**（2026-11-25）
        #    需求："业务目录设置保护标记，扫描命中直接阻断本次更新"
        #    → 命中 → **整个更新拒绝**（不是跳过该文件）
        #    → 与上面的"禁同步路径"是两套独立机制：
        #        · 禁同步路径 = 文件名黑名单（平台已知敏感文件）
        #        · 保护标记   = 目录级显式声明（商家自己的业务目录）
        try:
            from business_guard import scan_protected, scan_violations
            _prot = scan_protected(ROOT)
            if _prot:
                _viol = scan_violations(ROOT, _prot)
                # 目标写入路径逐个检查
                _hit = []
                for _rel in unit.files:
                    _viol2 = scan_violations(ROOT / _rel, _prot)
                    if _viol2:
                        _hit.append((_rel, _viol2))
                if _hit:
                    raise PermissionError(
                        "更新命中业务保护目录，已拒绝整个更新："
                        + str(_hit[:5]))
        except PermissionError:
            raise
        except Exception as e:
            # ⛔ 扫描器异常 → **fail-closed**（不能因为扫描器挂了
            #    就把保护目录暴露给更新流程）
            raise PermissionError(
                f"业务保护扫描异常，已拒绝更新（fail-closed）：{e}")

        # ③ 只应用白名单内的文件
        n = 0
        for rel in unit.files:
            if _is_forbidden(rel):
                raise PermissionError(f"更新包含禁同步路径，已拒绝：{rel}")
            src = source_dir / rel
            if not src.exists():
                continue
            dst = ROOT / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            n += 1
        return n

    def _record_installed(self, unit: Unit, version: str) -> None:
        self._c().execute(
            "INSERT INTO installed_versions "
            "(unit_key,version,checksum,policy,updated_at) VALUES(?,?,?,?,?) "
            "ON CONFLICT(unit_key) DO UPDATE SET version=excluded.version, "
            "checksum=excluded.checksum, policy=excluded.policy, "
            "updated_at=excluded.updated_at",
            (unit.key, version, _checksum(unit), unit.policy, time.time()))
        self._c().commit()

    def _write_history(self, unit: Unit, frm: str, to: str, action: str,
                       backup: str, ok: bool, msg: str = "") -> None:
        self._c().execute(
            "INSERT INTO sync_history "
            "(id,ts,unit_key,from_ver,to_ver,action,backup,ok,message) "
            "VALUES(?,?,?,?,?,?,?,?,?)",
            (f"sh_{int(time.time()*1000):x}_{unit.key[:8]}",
             time.time(), unit.key, frm, to, action, backup,
             1 if ok else 0, str(msg)[:400]))
        self._c().commit()

    # ══════════════════════════════════════════════════════════════
    #  打包 / 校验
    # ══════════════════════════════════════════════════════════════
    def build_package(self, out_path: Path | None = None,
                      unit_keys: list[str] | None = None) -> dict:
        """
        ⭐ **构建版本交付包**（给私有化客户）

        ⛔ 只打包白名单单元
        ⛔ 绝不包含密钥/租户数据
        ⛔ 带 manifest（各单元版本 + 逐文件 hash）
        """
        units = self.units()
        if unit_keys:
            units = [u for u in units if u.key in unit_keys]
        for u in units:
            if u.kind not in SYNC_ALLOWED_KINDS:
                return {"ok": False,
                        "error": f"单元不在白名单：{u.key}"}
        if out_path is None:
            stamp = time.strftime("%Y%m%d_%H%M%S")
            out_path = KB / f"版本交付包_{stamp}.zip"
        out_path = Path(out_path)

        manifest = {"kind": "saap.version_package", "version": 1,
                    "built_at": time.time(),
                    "units": {}, "files": {}}
        with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as z:
            for u in units:
                manifest["units"][u.key] = {
                    "version": u.version, "kind": u.kind,
                    "title": u.title, "policy": u.policy}
                for rel in u.files:
                    if _is_forbidden(rel):
                        continue
                    f = ROOT / rel
                    if not f.exists() or not f.is_file():
                        continue
                    z.write(f, rel)
                    manifest["files"][rel] = _file_hash(f)
        z_out = out_path
        with zipfile.ZipFile(out_path, "a", zipfile.ZIP_DEFLATED) as z:
            z.writestr("manifest.json",
                       json.dumps(manifest, ensure_ascii=False, indent=2))
        # ⛔⛔⛔ **manifest 自身也要被校验**（2026-11-25 实测踩到）
        #   原来只校验 files 的 hash → 改 manifest 里的版本号**检不出来**
        #   → 交付包可以"改版本号"而不被发现
        #   → 修法：另写一份 manifest.sha256（manifest 的 hash）
        man_hash = hashlib.sha256(
            json.dumps(manifest, ensure_ascii=False, indent=2)
            .encode("utf-8")).hexdigest()
        with zipfile.ZipFile(out_path, "a", zipfile.ZIP_DEFLATED) as z:
            z.writestr("manifest.sha256", man_hash)
        return {"ok": True, "path": str(z_out),
                "units": list(manifest["units"].keys()),
                "file_count": len(manifest["files"]),
                "manifest_hash": man_hash}

    def verify_package(self, zip_path: Path) -> dict:
        """⭐ **校验交付包**（逐文件 hash + 白名单 + 无敏感文件）。"""
        zip_path = Path(zip_path)
        out = {"ok": False, "checks": [], "error": ""}

        def add(name, ok, detail=""):
            out["checks"].append({"name": name, "ok": bool(ok),
                                  "detail": str(detail)})

        if not zip_path.exists():
            out["error"] = "文件不存在"
            return out
        try:
            with zipfile.ZipFile(zip_path, "r") as z:
                names = z.namelist()
                add("含 manifest.json", "manifest.json" in names)
                if "manifest.json" not in names:
                    return out
                man = json.loads(z.read("manifest.json").decode("utf-8"))
                add("manifest 种类正确",
                    man.get("kind") == "saap.version_package",
                    str(man.get("kind")))
                # ⛔ 无敏感文件
                leaked = [n for n in names if _is_forbidden(n)]
                add("⛔ 不含密钥/租户数据", not leaked, str(leaked[:5]))
                # ⛔ 无禁同步目录
                bad_dirs = [n for n in names
                            if any(n.startswith(p) or f"/{p}" in n
                                   for p in ("07_知识库/", "05_接口服务/"))
                            and not n.startswith("02_能力包/")]
                add("⛔ 不含运行时目录", not bad_dirs, str(bad_dirs[:5]))
                # ⛔⛔⛔ manifest 自身的 hash（防"改版本号"）
                if "manifest.sha256" in names:
                    want = z.read("manifest.sha256").decode("utf-8").strip()
                    got = hashlib.sha256(
                        json.dumps(man, ensure_ascii=False, indent=2)
                        .encode("utf-8")).hexdigest()
                    add("⛔ manifest 自身未被篡改", got == want,
                        f"存={want[:12]} 算={got[:12]}")
                else:
                    add("⛔ manifest 自身未被篡改", False, "缺 manifest.sha256")
                # 逐文件 hash
                files = man.get("files") or {}
                bad = []
                for rel, h in files.items():
                    if rel not in names:
                        bad.append(f"{rel}:缺失")
                        continue
                    import hashlib as _h
                    got = _h.sha256(z.read(rel)).hexdigest()
                    if got != h:
                        bad.append(f"{rel}:hash不符")
                add("逐文件 hash 一致", not bad, "; ".join(bad[:3]))
                out["ok"] = all(c["ok"] for c in out["checks"])
                out["manifest"] = man
        except Exception as e:
            out["error"] = f"{type(e).__name__}: {e}"[:200]
        return out


# ═════════════════════════════════════════════════════════════════════
#  工具
# ═════════════════════════════════════════════════════════════════════
def _is_forbidden(rel: str) -> bool:
    """
    ⭐ 路径是否命中禁同步特征。

    ⛔ 命中即拒绝（不静默跳过 —— 备份时跳过，更新时直接报错）
    """
    s = str(rel).replace("\\", "/").lower()
    for p in FORBIDDEN_PATTERNS:
        if p.lower() in s:
            return True
    return False


def _ver_gt(a: str, b: str) -> bool:
    """版本号比较（a > b）。支持 x.y.z。"""
    def _parts(v):
        try:
            return [int(x) for x in str(v).split(".")[:3]]
        except Exception:
            return [0, 0, 0]
    pa, pb = _parts(a), _parts(b)
    while len(pa) < 3:
        pa.append(0)
    while len(pb) < 3:
        pb.append(0)
    return pa > pb


def _file_hash(f: Path) -> str:
    h = hashlib.sha256()
    try:
        with open(f, "rb") as fp:
            for chunk in iter(lambda: fp.read(65536), b""):
                h.update(chunk)
    except Exception:
        return ""
    return h.hexdigest()


def _checksum(unit: Unit) -> str:
    h = hashlib.sha256()
    for rel in sorted(unit.files):
        f = ROOT / rel
        if f.exists() and f.is_file():
            h.update(rel.encode("utf-8"))
            h.update(_file_hash(f).encode("utf-8"))
    return h.hexdigest()


_SYNC: VersionSync | None = None


def get_version_sync() -> VersionSync:
    global _SYNC
    if _SYNC is None:
        _SYNC = VersionSync()
    return _SYNC
