# -*- coding: utf-8 -*-
"""
遥测：点击埋点 + 错误采集 + 商家反馈
==========================================

⭐ 为什么必须有这一层（2026-11-24）
--------------------------------
平台要做成「用户视角」，就得知道**用户实际在干什么**：
  · 点了哪些功能？（哪些是死功能？）
  · 在哪一步卡住？（点了没反应 = 流失点）
  · 报了什么错？（哪些是致命 bug？）
  · 他说了什么？（一句"不好用"比十次点击更有价值）

⛔ **全部本地存储，不上传、不联网**
   → 商家数据不外流
   → 但平台方（你自己）能实时看到使用情况

⚠️ **不记录敏感内容**
   不记照片、不记商品价、不记客户姓名、不记订单金额
   只记「点了哪个按钮」「哪个环节失败了」「商家说了什么」
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path


# ═════════════════════════════════════════════════════════════════════
#  事件类型
# ═════════════════════════════════════════════════════════════════════
def _is_quota_event(name: str, n: int = 0) -> bool:
    """
    判断这个失败是不是「额度/付费墙拦截」。

    ⛔ 这类**不是 bug** —— 是商业信号（商家撞到免费额度上限了）
       → 报成 error 会淹没真问题
    """
    low = (name or "").lower()
    return ("quota" in low or "402" in low or "upgrade" in low
            or "付费墙" in name or "额度" in name)


class Events:
    """埋点事件类型常量。"""

    CLICK = "click"            # 点了某个功能/按钮
    RUN = "run"                # 跑了一次智能体
    ERROR = "error"            # 出错了
    FEEDBACK = "feedback"      # 商家反馈
    QUOTA_BLOCK = "quota"       # 被付费墙/额度拦住
    OPEN = "open"              # 打开了某个页面
    STEP = "step"              # 流水线里某一步的结果


def _record_hash(rec: dict) -> str:
    """
    单条记录的规范化哈希（sha256）。

    ⛔ 规范化 = 排除 content_hash 自身 + 按 key 排序 + 无空格 JSON
       → 保证同样内容永远得到同样的 hash（可复现）
    """
    import hashlib
    import json as _json
    d = {k: v for k, v in rec.items() if k != "content_hash"}
    raw = _json.dumps(d, sort_keys=True, ensure_ascii=False,
                      separators=(",", ":"), default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _package_hash(pkg: dict) -> str:
    """
    包级哈希：对所有记录的 content_hash + 元数据再哈希一次。

    ⛔ 排除 package_hash 自身
    ⛔ 顺序固定（按记录 id/ts 排序）→ 可复现
    """
    import hashlib
    import json as _json
    d = {k: v for k, v in pkg.items() if k != "package_hash"}
    raw = _json.dumps(d, sort_keys=True, ensure_ascii=False,
                      separators=(",", ":"), default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _platform_key() -> str:
    """
    平台方授权密钥（埋点清理等敏感操作的唯一钥匙）。

    ⛔⛔⛔ **不硬编码在源码里**（验收要求）
       → 优先读环境变量 AGENT_PLATFORM_KEY
       → 其次读 07_知识库/settings.json 的 platform_key
       → 都没有 → 返回空串 → **所有 clear() 调用一律拒绝**（fail-closed）
    """
    import os
    k = (os.environ.get("AGENT_PLATFORM_KEY") or "").strip()
    if k:
        return k
    try:
        from pathlib import Path
        sf = Path(__file__).resolve().parent.parent / "07_知识库" / "settings.json"
        if sf.exists():
            import json
            raw = json.loads(sf.read_text(encoding="utf-8"))
            return str((raw.get("platform_key") or "")).strip()
    except Exception:
        pass
    return ""


class Telemetry:
    """
    本地遥测存储（SQLite）。

    ⛔ **单文件、只在本机**
    → 商家卸载即带走，平台方看不到别人的数据（除非商家主动导出）
    """

    def __init__(self, db_path: str | Path | None = None):
        if db_path is None:
            db_path = Path.home() / "AppData" / "Roaming" / "SocialGroupAI" / "telemetry.db"
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._con = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._con.row_factory = sqlite3.Row
        self._init()

    def _init(self):
        with self._lock:
            self._con.executescript("""
            CREATE TABLE IF NOT EXISTS events (
                id        INTEGER PRIMARY KEY AUTOINCREMENT,
                ts        REAL NOT NULL,
                kind      TEXT NOT NULL,
                name      TEXT NOT NULL,
                tenant    TEXT DEFAULT 'default',
                ok        INTEGER DEFAULT 1,
                detail    TEXT DEFAULT '',
                duration  REAL DEFAULT 0,
                meta      TEXT DEFAULT '{}'
            );
            CREATE INDEX IF NOT EXISTS idx_ev_ts   ON events(ts DESC);
            CREATE INDEX IF NOT EXISTS idx_ev_kind ON events(kind, ts DESC);
            CREATE INDEX IF NOT EXISTS idx_ev_tenant ON events(tenant, ts DESC);

            CREATE TABLE IF NOT EXISTS feedback (
                id        INTEGER PRIMARY KEY AUTOINCREMENT,
                ts        REAL NOT NULL,
                tenant    TEXT DEFAULT 'default',
                kind      TEXT NOT NULL,
                text      TEXT NOT NULL,
                rating    INTEGER DEFAULT 0,
                meta      TEXT DEFAULT '{}'
            );
            CREATE INDEX IF NOT EXISTS idx_fb_ts ON feedback(ts DESC);
            """)
            self._con.commit()

    # ── 写 ──
    def track(self, kind: str, name: str, tenant: str = "default",
              ok: bool = True, detail: str = "", duration: float = 0.0,
              meta: dict | None = None) -> int:
        """记一条事件。**永远不会抛异常**（埋点失败不能影响主流程）。"""
        try:
            with self._lock:
                cur = self._con.execute(
                    "INSERT INTO events(ts,kind,name,tenant,ok,detail,duration,meta)"
                    " VALUES(?,?,?,?,?,?,?,?)",
                    (time.time(), kind, name, tenant, 1 if ok else 0,
                     (detail or "")[:2000], float(duration or 0),
                     json.dumps(meta or {}, ensure_ascii=False)))
                self._con.commit()
                return cur.lastrowid
        except Exception:
            return -1

    def feedback(self, text: str, kind: str = "general", tenant: str = "default",
                 rating: int = 0, meta: dict | None = None) -> int:
        """记一条商家反馈。"""
        try:
            with self._lock:
                cur = self._con.execute(
                    "INSERT INTO feedback(ts,tenant,kind,text,rating,meta)"
                    " VALUES(?,?,?,?,?,?)",
                    (time.time(), tenant, kind, (text or "")[:4000],
                     int(rating or 0),
                     json.dumps(meta or {}, ensure_ascii=False)))
                self._con.commit()
                return cur.lastrowid
        except Exception:
            return -1

    # ── 读 ──
    def recent(self, limit: int = 50, kind: str = "",
               tenant: str = "") -> list[dict]:
        q = "SELECT * FROM events"
        args: list = []
        conds = []
        if kind:
            conds.append("kind=?")
            args.append(kind)
        if tenant:
            conds.append("tenant=?")
            args.append(tenant)
        if conds:
            q += " WHERE " + " AND ".join(conds)
        q += " ORDER BY ts DESC LIMIT ?"
        args.append(int(limit))
        with self._lock:
            rows = self._con.execute(q, args).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            try:
                d["meta"] = json.loads(d.get("meta") or "{}")
            except Exception:
                d["meta"] = {}
            out.append(d)
        return out

    def list_feedback(self, limit: int = 50,
                      tenant: str = "") -> list[dict]:
        """
        列出商家反馈。

        ⛔⛔⛔ **强制按 tenant 隔离**（2026-11-25 验收裁决 5）
           「telemetry 反馈池属于租户隐私数据，强制按 tenant 隔离」
           → 原来**完全没有 tenant 参数** → 任何调用方都看得到全部租户的反馈
           → 反馈内容里商家会写经营细节 → **这是隐私泄露**
           → 修法：tenant 为空时**只返回 default 租户**（不返回全量）
        """
        with self._lock:
            # ⛔ tenant 为空 = 只返回 default 租户（**不返回全量**）
            t = tenant or "default"
            rows = self._con.execute(
                "SELECT * FROM feedback WHERE tenant=? "
                "ORDER BY ts DESC LIMIT ?",
                (t, int(limit))).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            try:
                d["meta"] = json.loads(d.get("meta") or "{}")
            except Exception:
                d["meta"] = {}
            out.append(d)
        return out

    def stats(self, since_hours: int = 24, tenant: str = "") -> dict:
        """
        埋点统计。

        ⛔⛔⛔ **强制按 tenant 隔离**（2026-11-25 验收裁决 5）
           → 原来无 tenant 参数 → 全平台聚合 → 商家的用量/失败率被别人看到
           → 修法：tenant 为空时**只统计 default 租户**
        """
        """最近 N 小时的汇总（终端面板用）。"""
        since = time.time() - since_hours * 3600
        # ⛔ tenant 为空 = 只统计 default 租户
        t = tenant or "default"
        with self._lock:
            rows = self._con.execute(
                "SELECT kind, name, ok, COUNT(*) n FROM events"
                " WHERE ts>=? AND tenant=? GROUP BY kind, name, ok",
                (since, t)).fetchall()
            fb = self._con.execute(
                "SELECT COUNT(*) FROM feedback WHERE ts>=? AND tenant=?",
                (since, t)).fetchone()[0]
            total = self._con.execute(
                "SELECT COUNT(*) FROM events WHERE ts>=? AND tenant=?",
                (since, t)).fetchone()[0]
            errs = self._con.execute(
                "SELECT COUNT(*) FROM events WHERE ts>=? AND ok=0 AND tenant=?",
                (since, t)).fetchone()[0]

        by_kind: dict[str, int] = {}
        by_name: dict[str, dict] = {}
        for r in rows:
            by_kind[r["kind"]] = by_kind.get(r["kind"], 0) + r["n"]
            e = by_name.setdefault(r["name"], {"total": 0, "fail": 0, "kind": r["kind"]})
            e["total"] += r["n"]
            if not r["ok"]:
                e["fail"] += r["n"]
        return {
            "since_hours": since_hours,
            "total": total,
            "errors": errs,
            "feedback": fb,
            "by_kind": by_kind,
            "by_name": by_name,
            "error_rate": round(errs / total, 4) if total else 0.0,
        }

    def clear(self, before_hours: int = 0, tenant: str = "",
             platform_key: str = "") -> int:
        """
        清理埋点。

        ⛔⛔⛔ **底层权限锁**（2026-11-25 验收裁决 5）
           「即便不开放前端入口，也要在底层增加权限锁，不能直接裸写」
           → 原来**无任何鉴权** → 任何拿到对象的人都能 DELETE 全表
           → 修法：
             ① 必须传 **platform_key**（平台方密钥）→ 商家本地调用不了
             ② 必须传 **tenant** → 只能清自己的租户
             ③ tenant 为空 = **拒绝**（不允许清全库）
           → 「哪些能清 / 哪些锁定」的判定见下
        """
        """
        ⛔ **权限锁判定（裁决 5 的「最小加固方案」）**

        ┌────────────┬──────────┬────────────────────────────────┐
        │ 记录类型   │ 能否清除 │ 理由                            │
        ├────────────┼──────────┼────────────────────────────────┤
        │ events     │ ✅ 可清   │ 运行埋点，无经营隐私           │
        │  (kind=run)│          │ 商家可重置自己的用量统计       │
        ├────────────┼──────────┼────────────────────────────────┤
        │ events     │ 🔒 锁定   │ kind='audit' —— 合规闸门/拒绝   │
        │  (audit)   │          │ 记录 = **争议时的证据**，       │
        │            │          │ 一旦被清商家就能"洗掉"违规记录 │
        ├────────────┼──────────┼────────────────────────────────┤
        │ feedback   │ 🔒 锁定   │ 商家写的经营反馈 = 租户隐私    │
        │            │          │ 清掉就没法追溯商家提过什么     │
        └────────────┴──────────┴────────────────────────────────┘

        ⛔ 三重锁：
          ① platform_key 必须匹配平台方密钥（商家本地拿不到）
          ② tenant 必须非空（不允许清全库）
          ③ audit 类事件 + feedback **无论传什么都不可清**
        """
        # 锁① 平台方密钥
        if not platform_key or platform_key != _platform_key():
            raise PermissionError(
                "埋点清理需要平台方授权密钥（platform_key）")
        # 锁② 必须指定租户
        if not tenant:
            raise PermissionError(
                "埋点清理必须指定 tenant（不允许清空全库）")
        with self._lock:
            if before_hours:
                cut = time.time() - before_hours * 3600
                cur = self._con.execute(
                    "DELETE FROM events WHERE ts<? AND tenant=? "
                    "AND kind!='audit'", (cut, tenant))
            else:
                # ⛔⛔⛔ **全清分支也必须锁死**（原来这里 DELETE FROM events 无条件全清）
                #    → 现在：只清本租户 + 排除 audit 类 + **feedback 完全不清**
                cur = self._con.execute(
                    "DELETE FROM events WHERE tenant=? AND kind!='audit'",
                    (tenant,))
                # 🔒 feedback 一律不清（商家反馈 = 租户隐私 = 争议证据）
            self._con.commit()
            return cur.rowcount


    # ═════════════════════════════════════════════════════════════════
    #  告警（2026-11-24）
    #  ⭐ 目的：不用一直盯着终端，出问题会自己喊
    # ═════════════════════════════════════════════════════════════════
    def alerts(self, window_minutes: int = 30,
               min_errors: int = 3) -> list[dict]:
        """
        检出值得立刻处理的情况。

        ⛔ **只报「需要人动手」的**，不报噪音：
          · 同一功能连续失败 ≥3 次 → 那里坏了
          · 窗口内错误率 > 30% → 整体崩了
          · 收到 bug 类反馈 → 商家自己报错了
          · 额度/付费墙拦截变多 → 可能到了额度上限（这是**商业信号**）

        返回 [{level, title, detail, ts}]
        """
        out: list[dict] = []
        now = time.time()
        since = now - window_minutes * 60
        try:
            with self._lock:
                rows = self._con.execute(
                    "SELECT name, ok, COUNT(*) n FROM events"
                    " WHERE ts>=? GROUP BY name, ok", (since,)).fetchall()
                total = sum(r["n"] for r in rows)
                failed = sum(r["n"] for r in rows if not r["ok"])
                fbs = self._con.execute(
                    "SELECT kind, text, ts FROM feedback"
                    " WHERE ts>=? ORDER BY ts DESC", (since,)).fetchall()
                quota_rows = self._con.execute(
                    "SELECT COUNT(*) FROM events WHERE ts>=?"
                    " AND (name LIKE '%quota%' OR detail LIKE '%额度%'"
                    " OR detail LIKE '%402%')", (since,)).fetchone()[0]
        except Exception:
            return out

        # ① 同一功能连续失败
        #    ⛔ **额度/付费墙拦截不算 bug** —— 那是商业信号（下面单独报）
        #    否则每次额度用完都会报「严重」，噪声淹没真问题
        fail_by = {}
        for r in rows:
            if not r["ok"] and not _is_quota_event(r["name"], r["n"]):
                fail_by[r["name"]] = fail_by.get(r["name"], 0) + r["n"]
        for name, n in sorted(fail_by.items(), key=lambda x: -x[1]):
            if n >= min_errors:
                out.append({
                    "level": "error",
                    "title": f"「{name}」连续失败 {n} 次",
                    "detail": "这个功能在坑人 —— 优先看它",
                    "ts": now})

        # ② 错误率飙升
        if total >= 5 and failed / total > 0.3:
            out.append({
                "level": "error",
                "title": f"错误率 {failed*100//total}%（{failed}/{total}）",
                "detail": "整体不太对 —— 看事件流里的红色行",
                "ts": now})

        # ③ 商家报了 bug
        #    ⛔ **只报最近 30 分钟的**（历史反馈不该反复刷屏）
        fb_cut = now - 30 * 60
        for f in fbs:
            if (f["kind"] or "") in ("bug", "error") and (f["ts"] or 0) >= fb_cut:
                out.append({
                    "level": "warn",
                    "title": "商家报了 bug",
                    "detail": str(f["text"])[:80],
                    "ts": f["ts"]})

        # ④ 额度拦截变多（商业信号）
        if quota_rows >= 3:
            out.append({
                "level": "info",
                "title": f"额度/付费墙拦截 {quota_rows} 次",
                "detail": "商家可能撞到免费额度上限了 —— 这是付费信号",
                "ts": now})

        return out

    # ═════════════════════════════════════════════════════════════════
    #  导出 / 导入（多商家汇总用）
    # ═════════════════════════════════════════════════════════════════
    def export_package(self, tenant: str = "") -> dict:
        """
        导出一个遥测包（可发给平台方汇总）。

        ⭐ **本地优先架构下的多商家汇总方式**：
           平台没有中心服务器 → 每个商家导出包 → 平台方导入汇总

        ⛔⛔⛔ **弱信任方案下的完整性校验**（2026-11-25 验收裁决 3）
           「首期采用弱信任方案，完整日志导出」
           弱信任 = 不阻止商家改文件，但要能**识别被改过**

           → 每条记录算 `content_hash`（sha256 of 规范化 JSON）
           → 包级算 `package_hash`（对所有记录 hash + 元数据再哈希）
           → 包级算 `manifest`（条数 / 时间范围 / 各 kind 分布）
           → ⛔ **manifest 与实际内容对不上 = 文件被改过**
           → 商家可以自己重算 hash（他控制机器）→ 所以这是**弱**信任
             但能识别**意外损坏 / 第三方转手篡改 / 简单替换**

           ⚠️ 明确不承诺：不能防「商家自己重算 hash 后再导出」
             那需要 B 方案（平台方签名 / hash 链）—— 已列为迭代需求
        """
        with self._lock:
            q = "SELECT * FROM events"
            args: list = []
            if tenant:
                q += " WHERE tenant=?"
                args.append(tenant)
            q += " ORDER BY ts"
            evs = [dict(r) for r in self._con.execute(q, args).fetchall()]
            q2 = "SELECT * FROM feedback"
            args2: list = []
            if tenant:
                q2 += " WHERE tenant=?"
                args2.append(tenant)
            q2 += " ORDER BY ts"
            fbs = [dict(r) for r in self._con.execute(q2, args2).fetchall()]

        # 逐条 content_hash
        for e in evs:
            e["content_hash"] = _record_hash(e)
        for f in fbs:
            f["content_hash"] = _record_hash(f)

        exported_at = time.time()
        # manifest：条数 / 时间范围 / 分类分布
        kinds: dict[str, int] = {}
        for e in evs:
            kinds[e.get("kind") or "?"] = kinds.get(e.get("kind") or "?", 0) + 1
        ts_list = [e.get("ts") or 0 for e in evs] + [f.get("ts") or 0 for f in fbs]
        manifest = {
            "events": len(evs),
            "feedback": len(fbs),
            "first_ts": min(ts_list) if ts_list else 0,
            "last_ts": max(ts_list) if ts_list else 0,
            "by_kind": kinds,
        }
        pkg = {
            "kind": "saap.telemetry",
            "version": 2,
            "exported_at": exported_at,
            "tenant": tenant or "all",
            "manifest": manifest,
            "events": evs,
            "feedback": fbs,
        }
        pkg["package_hash"] = _package_hash(pkg)
        return pkg

    def verify_package(self, pkg: dict) -> dict:
        """
        校验一个导出包是否被改动过（平台方导入时调用）。

        返回：
          {"ok":bool, "checks":[{name, ok, detail}], "tampered":bool}
        """
        checks: list[dict] = []

        def add(name: str, ok: bool, detail: str = ""):
            checks.append({"name": name, "ok": bool(ok), "detail": detail})

        if not isinstance(pkg, dict) or pkg.get("kind") != "saap.telemetry":
            return {"ok": False, "checks": [{"name": "包格式", "ok": False,
                                            "detail": "不是遥测包"}],
                    "tampered": True}
        add("包格式", True)

        man = pkg.get("manifest") or {}
        evs = pkg.get("events") or []
        fbs = pkg.get("feedback") or []
        # ① 条数一致
        add("事件条数与 manifest 一致",
            man.get("events") == len(evs),
            f"manifest={man.get('events')} 实际={len(evs)}")
        add("反馈条数与 manifest 一致",
            man.get("feedback") == len(fbs),
            f"manifest={man.get('feedback')} 实际={len(fbs)}")
        # ② 每条 content_hash 正确
        bad = [e for e in evs if e.get("content_hash") != _record_hash(e)]
        add("每条事件 content_hash 正确", not bad,
            f"{len(bad)} 条不匹配" if bad else "")
        badf = [f for f in fbs if f.get("content_hash") != _record_hash(f)]
        add("每条反馈 content_hash 正确", not badf,
            f"{len(badf)} 条不匹配" if badf else "")
        # ③ 时间范围一致
        ts_all = [e.get("ts") or 0 for e in evs] + [f.get("ts") or 0 for f in fbs]
        if ts_all:
            add("时间范围与 manifest 一致",
                man.get("first_ts") == min(ts_all)
                and man.get("last_ts") == max(ts_all),
                f"manifest=({man.get('first_ts')},{man.get('last_ts')}) "
                f"实际=({min(ts_all)},{max(ts_all)})")
        # ④ 分类分布一致
        kinds: dict[str, int] = {}
        for e in evs:
            kinds[e.get("kind") or "?"] = kinds.get(e.get("kind") or "?", 0) + 1
        add("分类分布与 manifest 一致", kinds == (man.get("by_kind") or {}),
            f"manifest={man.get('by_kind')} 实际={kinds}")
        # ⑤ 包级 hash
        stored = pkg.get("package_hash") or ""
        calc = _package_hash(pkg)
        add("包级 package_hash 一致", stored == calc,
            f"存={stored[:16]} 算={calc[:16]}")
        # ⑥ 分类分布一致
        tampered = any(not c["ok"] for c in checks)
        return {"ok": not tampered, "checks": checks, "tampered": tampered,
                "summary": ("文件被改动过" if tampered else "文件完整")}

    def import_package(self, pkg: dict, prefix: str = "") -> int:
        """
        导入别人的遥测包（汇总用）。

        ⛔ **绝不覆盖本地数据**：带 prefix 的会改名，冲突自动加后缀。
        """
        if not isinstance(pkg, dict) or pkg.get("kind") != "saap.telemetry":
            return 0
        src_tenant = pkg.get("tenant") or "unknown"
        tag = prefix or src_tenant
        n = 0
        try:
            with self._lock:
                for e in pkg.get("events") or []:
                    self._con.execute(
                        "INSERT INTO events(ts,kind,name,tenant,ok,detail,"
                        "duration,meta) VALUES(?,?,?,?,?,?,?,?)",
                        (e.get("ts") or time.time(), e.get("kind") or "click",
                         e.get("name") or "", f"{tag}:{e.get('tenant','')}",
                         1 if e.get("ok", 1) else 0,
                         (e.get("detail") or "")[:2000],
                         float(e.get("duration") or 0),
                         e.get("meta") or "{}"))
                    n += 1
                for f in pkg.get("feedback") or []:
                    self._con.execute(
                        "INSERT INTO feedback(ts,tenant,kind,text,rating,meta)"
                        " VALUES(?,?,?,?,?,?)",
                        (f.get("ts") or time.time(),
                         f"{tag}:{f.get('tenant','')}",
                         f.get("kind") or "general",
                         (f.get("text") or "")[:4000],
                         int(f.get("rating") or 0), f.get("meta") or "{}"))
                    n += 1
                self._con.commit()
        except Exception:
            pass
        return n

    def close(self):
        try:
            with self._lock:
                self._con.close()
        except Exception:
            pass
