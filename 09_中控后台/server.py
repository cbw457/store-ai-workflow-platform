# -*- coding: utf-8 -*-
"""
超级中控后台 · 独立服务
=========================

⛔⛔⛔ **与商家端完全隔离**
  · **独立端口**（默认 8950，商家端 8945）
  · **独立前端**（`09_中控后台/`，不是 `06_中控面板/`）
  · **独立数据库**（`mission_control.sqlite`）
  · **独立授权**（平台方密钥，商家端没有这个概念）
  → **私有化客户不带这个后台** → 他们的机器上根本起不来

⭐ **界面风格**：管理后台，冷静专业、信息密度高
  → **独立皮肤**（不跟商家端三套主题混用）
  → 基础：深蓝灰 + 高信息密度
"""

from __future__ import annotations

import json
import os
import sqlite3
import sys
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "01_平台核心"))

WEB_DIR = ROOT / "09_中控后台"
MC_PORT = int(os.environ.get("MC_PORT", "8950"))
MC_HOST = os.environ.get("MC_HOST", "127.0.0.1")

from mission_control import (MissionControl, get_mission_control,   # noqa: E402
                             mask_tenant, mask_text, to_csv)


class MCServer:
    """⭐ 中控后台服务（独立进程）。"""

    def __init__(self):
        self.mc = get_mission_control()
        self.stats = MissionControl()

    # ══════════════════════════════════════════════════════════════
    #  授权
    # ══════════════════════════════════════════════════════════════
    def _auth(self, body: dict, headers) -> bool:
        """
        ⭐ **平台方授权校验（fail-closed）**

        ⛔ 优先取 header `X-MC-Key`；没有则取 body 的 platform_key
        ⛔ **没有凭证 → 一律拒绝**（不是"默认放行"）
        """
        key = headers.get("X-MC-Key") or ""
        if not key:
            try:
                key = str(body.get("platform_key") or "")
            except Exception:
                key = ""
        return self.mc.check_auth(key)

    # ══════════════════════════════════════════════════════════════
    #  路由
    # ══════════════════════════════════════════════════════════════
    def handle(self, path: str, body: dict, headers) -> tuple[int, dict]:
        # ── 登录（唯一不需要授权的接口）──
        if path == "/api/mc/login":
            ok = self.mc.check_auth(str(body.get("platform_key") or ""))
            if not ok:
                # ⛔ 失败也记审计（防暴力尝试）
                self.mc.audit("login_failed", target="",
                              detail="invalid platform key")
                return 401, {"ok": False, "error": "授权码不正确"}
            self.mc.audit("login", detail="平台方登录")
            return 200, {"ok": True, "token": "ok"}

        # ⛔ 其余全部接口都要授权
        if not self._auth(body, headers):
            self.mc.audit("unauthorized", target=path,
                          detail="缺少或错误的平台方授权")
            return 403, {"ok": False, "error": "需要平台方授权"}

        if path == "/api/mc/overview":
            return 200, self.overview()
        if path == "/api/mc/tenants":
            return 200, self.tenants(body)
        if path == "/api/mc/tenant":
            return 200, self.tenant_detail(body)
        if path == "/api/mc/flag":
            r = self.mc.set_tenant_flag(
                str(body.get("tenant") or ""),
                str(body.get("flag") or "normal"),
                str(body.get("tags") or ""), str(body.get("note") or ""))
            self.mc.audit("flag_tenant", target=body.get("tenant") or "",
                          detail=str(body.get("flag")))
            return 200, r
        if path == "/api/mc/runs":
            return 200, self.runs(body)
        if path == "/api/mc/run":
            return 200, self.run_detail(body)
        if path == "/api/mc/demands":
            return 200, self.demands(body)
        if path == "/api/mc/demand_status":
            r = self.mc.set_demand_status(
                str(body.get("demand_id") or ""),
                str(body.get("status") or "pending"),
                str(body.get("category") or ""),
                str(body.get("want_tool") or ""), str(body.get("note") or ""))
            self.mc.audit("mark_demand", target=body.get("demand_id") or "",
                          detail=str(body.get("status")))
            return 200, r
        if path == "/api/mc/subscriptions":
            return 200, self.subscriptions()
        if path == "/api/mc/invites":
            return 200, self.invites(body)
        if path == "/api/mc/paywall":
            return 200, {"log": self.mc.paywall_log(
                limit=int(body.get("limit") or 100),
                tenant=str(body.get("tenant") or ""))}
        if path == "/api/mc/versions":
            return 200, self.versions()
        if path == "/api/mc/delivery":
            if body.get("action") == "log":
                r = self.mc.log_delivery(
                    str(body.get("channel") or ""),
                    str(body.get("target") or ""),
                    str(body.get("package") or ""),
                    str(body.get("note") or ""))
                self.mc.audit("log_delivery", target=body.get("target") or "",
                              detail=str(body.get("channel")))
                return 200, r
            return 200, {"log": self.mc.delivery_log()}
        if path == "/api/mc/delivery_publish":
            # ⭐ **发布交付包 → 生成下载链接**（主通道）
            from delivery import publish, list_packages
            action = body.get("action") or ""
            if action == "list":
                return 200, {"ok": True, "packages": list_packages()}
            if action == "publish":
                pkg = str(body.get("package") or "")
                # ⛔ 只允许交付目录内的包（防路径穿越）
                if not pkg or "/" in pkg or "\\" in pkg:
                    return 200, {"ok": False,
                                 "error": "包名不合法"}
                from delivery import DIST_DIR
                r = publish(DIST_DIR / pkg,
                            target=str(body.get("target") or ""),
                            note=str(body.get("note") or ""))
                if not r.get("ok"):
                    return 200, r
                self.mc.audit("publish_package", target=target_str(r),
                              detail=r.get("package", ""))
                return 200, r
            if action == "revoke":
                from delivery import revoke
                return 200, revoke(str(body.get("package") or ""))
            return 200, {"ok": False, "error": "未知 action"}
        if path == "/api/mc/delivery_media":
            # ⭐ **离线介质登记**（兜底通道）
            from delivery import register_media, register_link
            ch = str(body.get("channel") or "media")
            fn = register_link if ch == "link" else register_media
            r = fn(str(body.get("package") or ""),
                   target=str(body.get("target") or ""),
                   note=str(body.get("note") or ""))
            self.mc.audit("log_delivery", target=body.get("target") or "",
                          detail=ch)
            return 200, r
        if path == "/api/mc/audit":
            return 200, {"log": self.mc.audit_log(
                limit=int(body.get("limit") or 100),
                target=str(body.get("target") or ""))}
        if path == "/api/mc/report":
            return 200, self.report(body)
        if path == "/api/mc/export":
            return 200, self.export(body)
        if path == "/api/mc/insights":
            return 200, self.insights()
        # ══ 轮子资产后台（2026-11-26 阶段二）══
        # ⛔ 全部走平台方授权（fail-closed）→ 商家端**没有**这些接口
        if path == "/api/mc/wf/list":
            return 200, self.wf_list(body)
        if path == "/api/mc/wf/import":
            return 200, self.wf_import(body)
        if path == "/api/mc/wf/batch_import":
            return 200, self.wf_batch_import(body)
        if path == "/api/mc/wf/preview":
            return 200, self.wf_preview(body)
        if path == "/api/mc/wf/save":
            return 200, self.wf_save(body)
        if path == "/api/mc/wf/status":
            return 200, self.wf_status(body)
        if path == "/api/mc/wf/bulk":
            return 200, self.wf_bulk(body)
        if path == "/api/mc/wf/test_run":
            return 200, self.wf_test_run(body)
        if path == "/api/mc/wf/demands":
            return 200, self.wf_demands(body)
        if path == "/api/mc/wf/demand_status":
            return 200, self.wf_demand_status(body)
        if path == "/api/mc/wf/delete":
            return 200, self.wf_delete(body)
        return 404, {"ok": False, "error": f"未知接口：{path}"}

    # ══════════════════════════════════════════════════════════════
    #  ① 全局总览
    # ══════════════════════════════════════════════════════════════
    def overview(self) -> dict:
        """⭐ 全局总览仪表盘。"""
        from mission_control import mask_tenant
        tenants = self._tenants()
        runs = self._runs(limit=2000)
        subs = self._subscriptions()

        now = time.time()
        day = now - 86400
        week = now - 7 * 86400

        active_7d = {r["tenant"] for r in runs if r["created_at"] >= week}
        active_today = {r["tenant"] for r in runs if r["created_at"] >= day}

        # 套餐分布
        plan_dist: dict[str, int] = {}
        for t in tenants:
            plan = t.get("plan") or "free"
            plan_dist[plan] = plan_dist.get(plan, 0) + 1

        # 试用 / 转化
        trial_users = [t for t in tenants if t.get("trial_active")]
        paid_users = [t for t in tenants if t.get("is_paid")]
        invite_users = [t for t in tenants if t.get("invite_trial")]

        # 能力热度
        heat = self._capability_heat(runs)

        # 异常告警
        alerts = self._alerts(runs)

        return {
            "ok": True,
            "generated_at": now,
            "core": {
                "total_tenants": len(tenants),
                "active_today": len(active_today),
                "active_7d": len(active_7d),
                "new_7d": len([t for t in tenants
                               if t.get("started_at", 0) >= week]),
                "trial_users": len(trial_users),
                "paid_users": len(paid_users),
                "invite_users": len(invite_users),
                "conversion": (round(len(paid_users) / len(tenants) * 100, 1)
                               if tenants else 0),
                "plan_dist": plan_dist,
                "total_runs": len(runs),
                "runs_today": len([r for r in runs if r["created_at"] >= day]),
            },
            "capability_heat": heat,
            "alerts": alerts,
            "shortcuts": [
                {"key": "demands", "label": "待开发需求池",
                 "count": len(self._demands())},
                {"key": "tenants", "label": "租户检索", "count": len(tenants)},
                {"key": "invites", "label": "邀请码管理",
                 "count": len(subs.get("invite_codes", []))},
                {"key": "export", "label": "报表导出", "count": 0},
            ],
        }

    # ══════════════════════════════════════════════════════════════
    #  ② 租户管理
    # ══════════════════════════════════════════════════════════════
    def _tenants(self) -> list[dict]:
        """汇总所有租户（跨订阅库 + 运行台账 + 需求池）。"""
        out = {}
        flags = self.mc.tenant_flags()

        # 订阅
        try:
            from subscription import get_subscription_manager
            sm = get_subscription_manager()
            con = sm._c()
            for r in con.execute("SELECT * FROM subscriptions").fetchall():
                t = r["tenant"]
                d = out.setdefault(t, {"tenant": t})
                d.update({
                    "plan": r["plan"], "price": r["price"],
                    "started_at": r["started_at"],
                    "expires_at": r["expires_at"],
                    "trial_until": r["trial_until"],
                    "trial_kind": r["trial_kind"],
                    "frozen": bool(r["frozen"]),
                })
            # 行业包
            for r in con.execute(
                    "SELECT * FROM pack_subscriptions").fetchall():
                t = r["tenant"]
                d = out.setdefault(t, {"tenant": t})
                d.setdefault("packs", []).append({
                    "pack_id": r["pack_id"], "price": r["price"],
                    "trial_until": r["trial_until"],
                    "active": r["expires_at"] > time.time()})
        except Exception:
            pass

        # 需求池里的租户（可能没订阅）
        try:
            from chat_agent import UnknownDemandPool
            from pathlib import Path as _P
            pool = UnknownDemandPool(_P(ROOT / "07_知识库" /
                                        "unknown_demands.sqlite"))
            for r in pool._c().execute(
                    "SELECT DISTINCT tenant FROM unknown_demands"
                    ).fetchall():
                out.setdefault(r["tenant"], {"tenant": r["tenant"]})
        except Exception:
            pass

        # 运行台账里的租户
        try:
            con = sqlite3.connect(str(ROOT / "07_知识库" / "platform.sqlite"))
            con.row_factory = sqlite3.Row
            for r in con.execute(
                    "SELECT tenant, COUNT(*) n, MAX(created_at) last "
                    "FROM agent_runs GROUP BY tenant").fetchall():
                d = out.setdefault(r["tenant"], {"tenant": r["tenant"]})
                d["runs"] = int(r["n"])
                d["last_run_at"] = float(r["last"] or 0)
            con.close()
        except Exception:
            pass

        # 补默认值 + 标记
        now = time.time()
        for t, d in out.items():
            d.setdefault("plan", "free")
            d.setdefault("price", 0)
            d.setdefault("packs", [])
            d.setdefault("runs", 0)
            d.setdefault("last_run_at", 0)
            d.setdefault("started_at", 0)
            d["is_paid"] = d["plan"] != "free"
            d["trial_active"] = bool(d.get("trial_until")
                                    and d["trial_until"] > now)
            d["invite_trial"] = d.get("trial_kind") == "invite"
            d["expired"] = bool(d.get("expires_at")
                                and d["expires_at"] <= now)
            f = flags.get(t, {})
            d["flag"] = f.get("flag", "normal")
            d["tags"] = f.get("tags", "")
            d["note"] = f.get("note", "")
            d["alias"] = mask_tenant(t)
        return list(out.values())

    def tenants(self, body: dict) -> dict:
        """全量商家列表（可检索）。"""
        rows = self._tenants()
        q = str(body.get("q") or "").strip().lower()
        if q:
            rows = [r for r in rows
                    if q in str(r["tenant"]).lower()
                    or q in str(r.get("alias", "")).lower()
                    or q in str(r.get("plan", "")).lower()
                    or q in str(r.get("tags", "")).lower()
                    or q in str(r.get("note", "")).lower()]
        flag = str(body.get("flag") or "")
        if flag:
            rows = [r for r in rows if r.get("flag") == flag]
        rows.sort(key=lambda r: -float(r.get("last_run_at") or 0))
        # ⛔ 脱敏：不返回真实 tenant 名（平台方内部用 alias 检索）
        # ⛔⛔⛔ **脱敏必须真的生效**（2026-11-25 实测踩到）
        #   原来：`d.pop("alias", mask_tenant(...))`
        #   → `pop` 的默认值**只在 key 不存在时生效**
        #   → 但 `_tenants()` 里**确实有** `alias` 字段 → pop 拿到的是它
        #   → 问题出在 `_tenants()` 把 alias 设成了 ""（早期版本遗留）
        #   → 结果：**真实租户名直接暴露在返回里**（tenant 字段还在！）
        #   → 修法：直接用 mask_tenant() 算，**并删掉 tenant 原字段**
        safe = []
        for r in rows:
            d = dict(r)
            real = str(d.pop("tenant", "") or "")
            d["tenant_masked"] = mask_tenant(real)
            d.pop("alias", None)
            safe.append(d)
        return {"ok": True, "count": len(safe), "items": safe,
                "total": len(self._tenants())}

    def tenant_detail(self, body: dict) -> dict:
        """⭐ 单商家档案（使用时序 / 任务记录 / 订阅变更 / 到期）。"""
        t = str(body.get("tenant") or "")
        if not t:
            return {"ok": False, "error": "必须指定 tenant"}
        self.mc.audit("view_tenant", target=t, detail="单商家档案")
        base = next((x for x in self._tenants() if x["tenant"] == t), None)
        if not base:
            return {"ok": False, "error": "租户不存在"}
        runs = [r for r in self._runs(limit=5000) if r["tenant"] == t]
        demands = [d for d in self._demands() if d["tenant"] == t]
        _b = dict(base)
        _b.pop("tenant", None)
        return {
            "ok": True,
            "tenant": {**_b, "tenant_masked": mask_tenant(t)},
            "runs": runs[:200],
            "run_count": len(runs),
            "demands": demands[:100],
            "demand_count": len(demands),
            "timeline": self._timeline(runs, demands),
        }

    def _timeline(self, runs: list[dict], demands: list[dict]) -> list[dict]:
        """使用时序（按天聚合）。"""
        days: dict[str, dict] = {}
        for r in runs:
            d = time.strftime("%Y-%m-%d",
                              time.localtime(r.get("created_at") or 0))
            e = days.setdefault(d, {"date": d, "runs": 0, "demands": 0})
            e["runs"] += 1
        for dm in demands:
            d = time.strftime("%Y-%m-%d",
                              time.localtime(dm.get("ts") or 0))
            e = days.setdefault(d, {"date": d, "runs": 0, "demands": 0})
            e["demands"] += 1
        return [days[k] for k in sorted(days.keys(), reverse=True)[:90]]

    # ══════════════════════════════════════════════════════════════
    #  ③ 工作流 & 工具链路透视
    # ══════════════════════════════════════════════════════════════
    def _runs(self, limit: int = 1000) -> list[dict]:
        try:
            con = sqlite3.connect(str(ROOT / "07_知识库" / "platform.sqlite"))
            con.row_factory = sqlite3.Row
            rows = con.execute(
                "SELECT run_id, agent_id, tenant, status, created_at, "
                "finished_at, duration, payload FROM agent_runs "
                "ORDER BY created_at DESC LIMIT ?", (int(limit),)).fetchall()
            con.close()
            return [dict(r) for r in rows]
        except Exception:
            return []

    def runs(self, body: dict) -> dict:
        """运行列表（可检索）。"""
        rows = self._runs(limit=int(body.get("limit") or 500))
        q = str(body.get("q") or "").strip().lower()
        if q:
            rows = [r for r in rows
                    if q in str(r.get("agent_id", "")).lower()
                    or q in str(r.get("status", "")).lower()
                    or q in mask_tenant(r.get("tenant", "")).lower()]
        status = str(body.get("status") or "")
        if status:
            rows = [r for r in rows if r.get("status") == status]
        # ⛔ 脱敏：去掉真实 tenant（只留代号）
        for r in rows:
            real = str(r.pop("tenant", "") or "")
            r["tenant_masked"] = mask_tenant(real)
            # ⛔⛔⛔ **列表不返回 payload**（2026-11-25 实测踩到）
            #   payload 里含完整输入/输出 → 商家原话 + 可能的租户信息
            #   → 列表页根本不需要它 → 直接去掉
            #   → 详情页（run_detail）单独过滤后再给
            r.pop("payload", None)
        return {"ok": True, "count": len(rows), "items": rows}

    def run_detail(self, body: dict) -> dict:
        """
        ⭐ **单任务全链路回放**

        商家原始提问 → Agent 匹配 → 参数收集 → 调用工具 → 每步日志 → 最终输出
        """
        rid = str(body.get("run_id") or "")
        if not rid:
            return {"ok": False, "error": "必须指定 run_id"}
        self.mc.audit("view_run", target=rid, detail="全链路回放")
        try:
            con = sqlite3.connect(str(ROOT / "07_知识库" / "platform.sqlite"))
            con.row_factory = sqlite3.Row
            row = con.execute(
                "SELECT * FROM agent_runs WHERE run_id=?", (rid,)).fetchone()
            arts = con.execute(
                "SELECT * FROM agent_artifacts WHERE run_id=?",
                (rid,)).fetchall()
            con.close()
        except Exception as e:
            return {"ok": False, "error": str(e)}
        if not row:
            return {"ok": False, "error": "运行记录不存在"}
        d = dict(row)
        try:
            payload = json.loads(d.get("payload") or "{}")
        except Exception:
            payload = {}
        steps = payload.get("steps") or []
        prov = payload.get("provenance") or {}
        # ⛔⛔⛔ **详情页也要脱敏**（payload 可能含真实租户名/商家原话）
        #   → 递归把 payload 里的 tenant 字段替换成代号
        #   → inputs/outputs 里的长文本截断（后台看结构，不看全文）
        payload = _mask_payload(payload, tenant)
        steps = payload.get("steps") or []
        return {
            "ok": True,
            "run": {
                "run_id": d["run_id"], "agent_id": d["agent_id"],
                "tenant_masked": mask_tenant(d.get("tenant", "")),
                "status": d["status"],
                "created_at": d["created_at"],
                "duration": d["duration"],
            },
            "input": payload.get("inputs") or payload.get("input") or {},
            "steps": steps,
            "outputs": payload.get("outputs") or {},
            "provenance": prov,
            "provenance_ok": bool(prov),
            "artifacts": [dict(a) for a in arts],
        }

    def _capability_heat(self, runs: list[dict] | None = None) -> list[dict]:
        """能力热力（按 agent/服务聚合：调用量 / 成功率 / 失败点）。"""
        runs = runs if runs is not None else self._runs(limit=5000)
        agg: dict[str, dict] = {}
        for r in runs:
            aid = r.get("agent_id") or "(未知)"
            e = agg.setdefault(aid, {"agent": aid, "calls": 0, "ok": 0,
                                    "fail": 0, "statuses": {}})
            e["calls"] += 1
            st = r.get("status") or "unknown"
            e["statuses"][st] = e["statuses"].get(st, 0) + 1
            if st in ("done", "ok", "success"):
                e["ok"] += 1
            else:
                e["fail"] += 1
        out = []
        for e in agg.values():
            e["success_rate"] = (round(e["ok"] / e["calls"] * 100, 1)
                                 if e["calls"] else 0)
            e["dead"] = e["calls"] == 0
            out.append(e)
        out.sort(key=lambda x: -x["calls"])
        return out

    def _alerts(self, runs: list[dict] | None = None) -> list[dict]:
        """异常告警汇总。"""
        runs = runs if runs is not None else self._runs(limit=5000)
        alerts = []
        # 匹配失败 / 工作流报错
        by_status: dict[str, int] = {}
        for r in runs:
            st = r.get("status") or "unknown"
            by_status[st] = by_status.get(st, 0) + 1
        for st, n in by_status.items():
            if st in ("blocked", "error", "failed", "out_of_scope",
                      "unmatched"):
                alerts.append({"level": "error" if st in
                               ("blocked", "error", "failed") else "warn",
                               "kind": st, "count": n,
                               "message": f"{st} 状态 {n} 次"})
        # 付费墙拦截
        pw = self.mc.paywall_log(limit=500)
        if pw:
            alerts.append({"level": "warn", "kind": "paywall",
                           "count": len(pw),
                           "message": f"付费墙拦截 {len(pw)} 次"})
        # 推送失败
        try:
            con = sqlite3.connect(str(ROOT / "07_知识库" /
                                      "tool_dispatch.sqlite"))
            con.row_factory = sqlite3.Row
            n = con.execute(
                "SELECT COUNT(*) FROM tool_calls WHERE ok=0").fetchone()[0]
            con.close()
            if n:
                alerts.append({"level": "warn", "kind": "tool_failed",
                               "count": n, "message": f"工具调用失败 {n} 次"})
        except Exception:
            pass
        # 版本异常
        try:
            con = sqlite3.connect(str(ROOT / "07_知识库" /
                                      "version_sync.sqlite"))
            con.row_factory = sqlite3.Row
            n = con.execute("SELECT COUNT(*) FROM sync_history WHERE ok=0"
                            ).fetchone()[0]
            con.close()
            if n:
                alerts.append({"level": "error", "kind": "version_failed",
                               "count": n, "message": f"版本更新失败 {n} 次"})
        except Exception:
            pass
        return alerts

    # ══════════════════════════════════════════════════════════════
    #  ④ 待开发需求
    # ══════════════════════════════════════════════════════════════
    def _demands(self) -> list[dict]:
        try:
            from chat_agent import UnknownDemandPool
            pool = UnknownDemandPool(ROOT / "07_知识库" /
                                     "unknown_demands.sqlite")
            rows = pool.list("") if False else []
            # ⛔ 平台方视角：读全量（这是后台的特权）
            con = pool._c()
            con.row_factory = sqlite3.Row
            rows = [dict(r) for r in con.execute(
                "SELECT * FROM unknown_demands ORDER BY ts DESC").fetchall()]
            return rows
        except Exception:
            return []

    def demands(self, body: dict) -> dict:
        """
        ⭐ 待开发需求管理

        ⛔ 原文脱敏（保留前 40 字 + 租户代号）
        ⛔ 问题聚类：同一需求被多少商家提过
        """
        rows = self._demands()
        meta = self.mc.demand_meta()
        q = str(body.get("q") or "").strip().lower()
        if q:
            rows = [r for r in rows if q in str(r.get("text", "")).lower()]
        st = str(body.get("status") or "")
        items = []
        cluster: dict[str, dict] = {}
        for r in rows:
            did = r.get("id", "")
            m = meta.get(did, {})
            text = str(r.get("text") or "")
            # ⛔ 脱敏
            masked = mask_text(text)
            item = {
                "id": did, "ts": r.get("ts"),
                "tenant_masked": mask_tenant(r.get("tenant", "")),
                "text_masked": masked,
                "kind": r.get("kind") or "unmatched",
                "status": r.get("status") or "new",
                "op_status": m.get("status", "pending"),
                "category": m.get("category", ""),
                "want_tool": m.get("want_tool", ""),
                "note": m.get("note", ""),
                "hits": int(r.get("hits") or 1),
            }
            items.append(item)
            # ⭐ 聚类（按脱敏文本）
            k = masked[:24]
            c = cluster.setdefault(k, {"key": k, "text": masked,
                                       "count": 0, "tenants": set(),
                                       "demand_ids": []})
            c["count"] += 1
            c["tenants"].add(item["tenant_masked"])
            c["demand_ids"].append(did)
        clusters = []
        for c in cluster.values():
            c["tenant_count"] = len(c["tenants"])
            c["tenants"] = sorted(c["tenants"])[:20]
            clusters.append(c)
        clusters.sort(key=lambda x: (-x["count"], -x["tenant_count"]))
        if st:
            items = [i for i in items if i["op_status"] == st]
        return {"ok": True, "count": len(items), "items": items,
                "clusters": clusters[:100],
                "cluster_count": len(clusters)}

    # ══════════════════════════════════════════════════════════════
    #  ⑤ 订阅 / 试用 / 内推码
    # ══════════════════════════════════════════════════════════════
    def _subscriptions(self) -> dict:
        from subscription import (get_subscription_manager, PACK_PRICES,
                                  BASE_PRICE)
        sm = get_subscription_manager()
        con = sm._c()
        con.row_factory = sqlite3.Row
        subs = [dict(r) for r in con.execute(
            "SELECT * FROM subscriptions").fetchall()]
        packs = [dict(r) for r in con.execute(
            "SELECT * FROM pack_subscriptions").fetchall()]
        trials = [dict(r) for r in con.execute(
            "SELECT * FROM trial_usage").fetchall()]
        invites = [dict(r) for r in con.execute(
            "SELECT * FROM invite_codes ORDER BY created_at DESC").fetchall()]
        usages = [dict(r) for r in con.execute(
            "SELECT * FROM invite_usage").fetchall()]

        # 各包试用转化率
        pack_stat = {}
        for p in packs:
            s = pack_stat.setdefault(p["pack_id"], {
                "pack_id": p["pack_id"], "price": p["price"],
                "subscribed": 0, "trial": 0, "expired": 0})
            if p.get("trial_until") and p["trial_until"] > time.time():
                s["trial"] += 1
            elif p.get("expires_at", 0) < time.time():
                s["expired"] += 1
            else:
                s["subscribed"] += 1
        for t in trials:
            if t["kind"] == "pack" and t["ref_id"] in pack_stat:
                pack_stat[t["ref_id"]]["trial_users"] = \
                    pack_stat[t["ref_id"]].get("trial_users", 0) + 1
        for s in pack_stat.values():
            s.setdefault("trial_users", 0)
            total = s["subscribed"] + s["trial"]
            s["conversion"] = (round(s["subscribed"] / total * 100, 1)
                                if total else 0)

        base_trials = [t for t in trials if t["kind"] == "base"]
        invite_trials = [t for t in trials if t["kind"] == "invite"]
        return {
            "base_price": BASE_PRICE,
            "pack_prices": PACK_PRICES,
            "subscriptions": subs,
            "pack_subscriptions": packs,
            "pack_stats": list(pack_stat.values()),
            "trials": {"base": len(base_trials),
                       "invite": len(invite_trials),
                       "pack": len([t for t in trials if t["kind"] == "pack"])},
            "invite_codes": invites,
            "invite_usage": [
                {**u, "tenant_masked": mask_tenant(str(u.get("tenant", ""))),
                 "tenant": "***"} for u in usages],
        }

    def subscriptions(self) -> dict:
        d = self._subscriptions()
        # ⛔ 脱敏
        # ⛔ 脱敏：去掉真实 tenant
        for s in d["subscriptions"]:
            s["tenant_masked"] = mask_tenant(str(s.pop("tenant", "") or ""))
        for p in d["pack_subscriptions"]:
            p["tenant_masked"] = mask_tenant(str(p.pop("tenant", "") or ""))
        return {"ok": True, **d}

    def invites(self, body: dict) -> dict:
        """⭐ 内推码管理（签发 / 撤销 / 查看）。"""
        from subscription import get_subscription_manager
        sm = get_subscription_manager()
        action = str(body.get("action") or "")
        if action == "issue":
            r = sm.issue_code(max_uses=int(body.get("max_uses") or 0),
                              note=str(body.get("note") or ""))
            self.mc.audit("issue_invite", target=r.get("code", ""),
                          detail=f"max_uses={r.get('max_uses')}")
            return {"ok": True, **r}
        if action == "revoke":
            r = sm.revoke_code(str(body.get("code") or ""))
            self.mc.audit("revoke_invite", target=str(body.get("code") or ""))
            return {"ok": True, **r}
        if action == "list":
            return {"ok": True, "codes": sm.list_codes(),
                    "usage": self._subscriptions().get("invite_usage", [])}
        return {"ok": False, "error": "未知 action"}

    # ══════════════════════════════════════════════════════════════
    #  ⑥ 版本监控
    # ══════════════════════════════════════════════════════════════
    def versions(self) -> dict:
        """各私有化实例版本状态 / 同步策略 / 更新记录。"""
        try:
            from version_sync import get_version_sync
            vs = get_version_sync()
            inst = vs.installed()
            hist = vs.history(limit=100)
        except Exception as e:
            return {"ok": False, "error": str(e)}
        for h in hist:
            h["tenant"] = "platform"
        return {"ok": True, "installed": inst, "history": hist,
                "policy": inst.get("policy")}

    # ══════════════════════════════════════════════════════════════
    #  ⑦ 报表导出 + 洞察
    # ══════════════════════════════════════════════════════════════
    def report(self, body: dict) -> dict:
        """多维报表（行业 / 时间 / 套餐 / 工具）。"""
        dim = str(body.get("dim") or "tool")
        rows = []
        if dim == "tool":
            rows = self._capability_heat()
        elif dim == "tenant":
            rows = self._tenants()
        elif dim == "pack":
            rows = self._subscriptions().get("pack_stats", [])
        elif dim == "time":
            rows = self._timeline(self._runs(limit=5000), self._demands())
        return {"ok": True, "dim": dim, "count": len(rows), "rows": rows}

    def export(self, body: dict) -> dict:
        """⭐ 导出 CSV（**留审计**）。"""
        dim = str(body.get("dim") or "tool")
        r = self.report(body)
        csv_text = to_csv(r.get("rows") or [])
        self.mc.audit("export_report", target=dim,
                      detail=f"rows={r.get('count')}")
        return {"ok": True, "dim": dim, "csv": csv_text,
                "count": r.get("count")}

    # ══════════════════════════════════════════════════════════
    #  轮子资产后台（2026-11-26 阶段二）
    # ══════════════════════════════════════════════════════════
    # ⛔ 本段所有接口**只在超级中控后台**（平台方授权）
    #    → 商家端 8945 **完全没有**这些路由 → 商家无法编辑工作流

    def _wf_store(self):
        """取轮子资产仓库（fail-closed：异常 → 上层报错）。"""
        if getattr(self, "_wf_store_obj", None) is None:
            from workflow_registry import get_asset_store
            self._wf_store_obj = get_asset_store()
        return self._wf_store_obj

    def wf_list(self, body: dict) -> dict:
        """⭐ 轮子列表（按行业/场景/状态/关键词筛选）。"""
        st = self._wf_store()
        rows = st.list(scene=str(body.get("scene") or ""),
                       industry=str(body.get("industry") or ""),
                       status=str(body.get("status") or ""),
                       keyword=str(body.get("keyword") or ""),
                       limit=int(body.get("limit") or 200),
                       offset=int(body.get("offset") or 0))
        self.mc.audit("wf_list", detail=f"{len(rows)} 条")
        return {"ok": True, "assets": rows, "total": len(rows)}

    def wf_import(self, body: dict) -> dict:
        """
        ⭐ **单条导入**（Flowise JSON / Dify JSON）

        ⛔ 导入后**强制过守卫**；不通过 → **不入库**（明确报错）
        """
        from workflow_converter import (convert_any, parse_source,
                                        sniff_format)
        from workflow_guard import WorkflowValidationError
        raw_text = str(body.get("content") or "")
        try:
            raw, _fmt = parse_source(raw_text)
        except Exception as e:
            return {"ok": False, "error": f"解析失败：{e}"}
        res = convert_any(
            raw,
            name=str(body.get("name") or ""),
            source=str(body.get("source") or "手工导入"),
            url=str(body.get("url") or ""),
            scene=str(body.get("scene") or ""),
            industries=body.get("industries") or [],
            tags=body.get("tags") or [])
        if not res.ok:
            self.mc.audit("wf_import_fail", detail="；".join(res.errors)[:200])
            return {"ok": False, "error": "转换失败", "errors": res.errors}
        # ⛔ 上架级守卫（导入即校验）
        v = res.workflow.get("_validation") or {}
        try:
            saved = st = self._wf_store().save(res.workflow,
                                               validate_strict=True)
        except WorkflowValidationError as e:
            self.mc.audit("wf_import_fail", detail="；".join(e.errors)[:200])
            return {"ok": False, "error": "守卫校验不通过，未入库",
                    "validation": {"ok": False, "errors": e.errors},
                    "warnings": res.warnings}
        self.mc.audit("wf_import", target=saved.get("id", ""),
                      detail=f"来源={res.workflow.get('provenance', {}).get('source', '')}")
        return {"ok": True, "id": saved.get("id"), "warnings": res.warnings,
                "validation": saved.get("validation"),
                "skill": saved.get("skill"),
                "workflow": res.workflow}

    def wf_batch_import(self, body: dict) -> dict:
        """
        ⭐ **批量导入**

        ⛔ 逐条独立处理（一条失败不影响其它）
        """
        items = body.get("items") or []
        if not isinstance(items, list):
            return {"ok": False, "error": "items 必须是数组"}
        results = []
        ok_n = 0
        for it in items:
            if not isinstance(it, dict):
                continue
            r = self.wf_import(it)
            results.append({"name": it.get("name") or "", **r})
            if r.get("ok"):
                ok_n += 1
        self.mc.audit("wf_batch_import",
                      detail=f"{ok_n}/{len(items)} 成功")
        return {"ok": True, "total": len(items), "succeeded": ok_n,
                "results": results}

    def wf_preview(self, body: dict) -> dict:
        """⭐ 预览轮子。"""
        r = self._wf_store().preview(str(body.get("id") or ""))
        self.mc.audit("wf_preview", target=str(body.get("id") or ""))
        return r

    def wf_save(self, body: dict) -> dict:
        """
        ⭐ **保存轮子**（管理员画布产出）

        ⛔ **保存时强制守卫校验**，不通过 → 拒绝保存
        """
        from workflow_guard import WorkflowValidationError
        wf = body.get("workflow") or {}
        strict = bool(body.get("strict"))
        try:
            saved = self._wf_store().save(wf, validate_strict=strict)
        except WorkflowValidationError as e:
            self.mc.audit("wf_save_fail", target=str(wf.get("id") or ""),
                          detail="；".join(e.errors)[:200])
            return {"ok": False, "error": "守卫校验不通过，未保存",
                    "validation": {"ok": False, "errors": e.errors}}
        self.mc.audit("wf_save", target=saved.get("id", ""))
        return {"ok": True, "id": saved.get("id"),
                "validation": saved.get("validation")}

    def wf_status(self, body: dict) -> dict:
        """
        ⭐ **上架 / 下线**

        ⛔ 上架强制过**上架级守卫**（不通过 → 拒绝上架）
        """
        r = self._wf_store().set_status(str(body.get("id") or ""),
                                        str(body.get("status") or ""))
        self.mc.audit("wf_status", target=str(body.get("id") or ""),
                      detail=str(body.get("status") or ""))
        return r

    def wf_bulk(self, body: dict) -> dict:
        """⭐ 批量操作（下线 / 绑定行业包）。"""
        r = self._wf_store().bulk(str(body.get("action") or ""),
                                  body.get("ids") or [],
                                  body.get("industries") or [])
        self.mc.audit("wf_bulk", target=str(body.get("action") or ""),
                      detail=f"{r.get('succeeded')}/{r.get('total')}")
        return r

    def wf_test_run(self, body: dict) -> dict:
        """⭐ 测试运行（结构检查，不消耗 LLM token）。"""
        r = self._wf_store().test_run(str(body.get("id") or ""),
                                      body.get("inputs") or {},
                                      tenant=str(body.get("tenant") or "test"))
        self.mc.audit("wf_test_run", target=str(body.get("id") or ""))
        return r

    def wf_demands(self, body: dict) -> dict:
        """⭐ 需求收集看板。"""
        st = self._wf_store()
        rows = st.list_demands(status=str(body.get("status") or ""),
                               keyword=str(body.get("keyword") or ""),
                               limit=int(body.get("limit") or 200))
        # ⛔ 脱敏（沿用中控规范）
        for r in rows:
            r["tenant_masked"] = mask_tenant(r.get("tenant", ""))
            r.pop("tenant", None)
        self.mc.audit("wf_demands", detail=f"{len(rows)} 条")
        return {"ok": True, "demands": rows, "stats": st.demand_stats()}

    def wf_delete(self, body: dict) -> dict:
        """⭐ 删除轮子（管理员专属 · 用于清理误导入的资产）。"""
        aid = str(body.get("id") or "")
        if not aid:
            return {"ok": False, "error": "缺少 id"}
        ok = self._wf_store().delete(aid)
        self.mc.audit("wf_delete", target=aid)
        return {"ok": bool(ok), "id": aid}

    def wf_demand_status(self, body: dict) -> dict:
        """⭐ 需求状态变更（已处理 / 忽略 / 待补轮子）。"""
        ok = self._wf_store().set_demand_status(
            str(body.get("id") or ""),
            str(body.get("status") or "pending"),
            str(body.get("note") or ""))
        self.mc.audit("wf_demand_status",
                      target=str(body.get("id") or ""),
                      detail=str(body.get("status") or ""))
        return {"ok": ok}

    def insights(self) -> dict:
        """⭐ 洞察建议（哪些包该优先迭代 / 哪些工具要重构）。"""
        heat = self._capability_heat()
        dem = self.demands({})
        subs = self._subscriptions()
        out = {"pack_priority": [], "tool_refactor": [], "demand_hot": []}

        # 需求最热的包/方向
        for c in (dem.get("clusters") or [])[:10]:
            if c["tenant_count"] >= 2:
                out["demand_hot"].append({
                    "text": c["text"], "count": c["count"],
                    "tenant_count": c["tenant_count"],
                    "advice": f"{c['tenant_count']} 个商家提过同一需求，"
                              f"建议优先评估"})

        # 失败率高的工具 → 需重构
        for h in heat:
            if h["calls"] >= 3 and h["success_rate"] < 70:
                out["tool_refactor"].append({
                    "agent": h["agent"], "calls": h["calls"],
                    "success_rate": h["success_rate"],
                    "statuses": h["statuses"],
                    "advice": "失败率偏高，建议排查卡在哪个收集步骤"})

        # 试用多但转化低的包 → 定价或价值说明要改
        for s in subs.get("pack_stats", []):
            if s.get("trial_users", 0) >= 2 and s.get("conversion", 100) < 50:
                out["pack_priority"].append({
                    "pack_id": s["pack_id"], "trial_users": s["trial_users"],
                    "conversion": s["conversion"],
                    "advice": "试用多但转化低，检查定价或价值说明"})

        # 长期无人使用的工具
        dead = [h["agent"] for h in heat if h["calls"] == 0]
        if dead:
            out["tool_refactor"].append({
                "agent": ", ".join(dead[:5]), "calls": 0,
                "success_rate": 0, "statuses": {},
                "advice": "长期无人使用，考虑下线或合并"})
        return {"ok": True, **out}


def target_str(r: dict) -> str:
    """⭐ 从发布结果里取目标客户标识。"""
    return str(r.get("target") or r.get("package") or "")


def _mask_payload(obj, tenant: str):
    """
    ⭐ **递归脱敏 payload**

    · 所有 `tenant` 字段 → 代号
    · 长文本 → 截断 200 字（后台看结构，不看全文）
    · 嵌套 dict/list 递归处理
    """
    alias = mask_tenant(tenant) if tenant else "—"

    def _walk(o):
        if isinstance(o, dict):
            out = {}
            for k, v in o.items():
                if k == "tenant":
                    out[k] = alias
                else:
                    out[k] = _walk(v)
            return out
        if isinstance(o, list):
            return [_walk(x) for x in o]
        if isinstance(o, str) and len(o) > 200:
            return o[:200] + "…"
        return o
    return _walk(obj)


class Handler(BaseHTTPRequestHandler):
    server_version = "MissionControl/1.0"

    def log_message(self, fmt, *args):
        pass          # ⛔ 静默（后台日志走审计表）

    def _json(self, data, code=200):
        body = json.dumps(data, ensure_ascii=False, default=str).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _static(self, rel):
        rel = rel.lstrip("/") or "index.html"
        f = (WEB_DIR / rel).resolve()
        if not str(f).startswith(str(WEB_DIR.resolve())):
            return self._json({"error": "forbidden"}, 403)
        if not f.exists() or not f.is_file():
            return self._json({"error": "not found"}, 404)
        ct = {"html": "text/html; charset=utf-8",
              "css": "text/css; charset=utf-8",
              "js": "application/javascript; charset=utf-8",
              "json": "application/json; charset=utf-8"}.get(
                  f.suffix.lstrip("."), "application/octet-stream")
        data = f.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", ct)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        # ⛔⛔⛔ **路径必须 unquote**（2026-11-25 实测踩到）
        #   交付包名带中文（`版本交付包_xxx.zip`）
        #   → 浏览器会自动百分号编码 → 服务端拿到的是编码态
        #   → 不解码 → 文件找不到 → 404
        #   → 而**编程客户端**（curl / urllib）不编码 → 直接 ascii 报错
        #   → 两种客户端行为不一致 → 必须服务端主动解码
        path = urllib.parse.unquote(parsed.path)
        # ── ⭐ **交付包下载**（令牌校验）──
        if path.startswith("/download/"):
            return self._download(path, parsed)
        if path.startswith("/api/"):
            try:
                code, data = self.server.mc.handle(path, {}, self.headers)
            except Exception as e:
                code, data = 500, {"ok": False,
                                   "error": f"{type(e).__name__}: {e}"}
            return self._json(data, code)
        try:
            return self._static(path)
        except Exception as e:
            return self._json({"error": str(e)}, 500)

    def _download(self, path: str, parsed):
        """
        ⭐ **下载交付包**

        ⛔ 令牌校验（fail-closed）：
          · 无效令牌 → 403
          · 过期令牌 → 410
          · 令牌与包名不匹配 → 403
        """
        from delivery import check_token, dist_dir
        name = path[len("/download/"):]
        if not name or "/" in name or "\\" in name:
            return self._json({"error": "包名不合法"}, 400)
        token = urllib.parse.parse_qs(parsed.query).get("token", [""])[0]
        chk = check_token(token, package=name)
        if not chk.get("ok"):
            code = 410 if chk.get("reason") == "expired" else 403
            msg = ("下载链接已过期" if code == 410
                   else "下载令牌无效")
            return self._json({"error": msg, "reason": chk.get("reason")},
                              code)
        f = dist_dir() / name
        if not f.exists() or not f.is_file():
            return self._json({"error": "交付包不存在"}, 404)
        data = f.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "application/zip")
        self.send_header("Content-Length", str(len(data)))
        # ⛔⛔⛔ **Content-Disposition 的中文文件名会崩**（2026-11-25 实测踩到）
        #   HTTP 头只能 latin-1 → 中文包名（`版本交付包_xxx.zip`）
        #   → `UnicodeEncodeError: 'latin-1' codec can't encode`
        #   → 服务端 500 / 连接直接断 → **下载功能完全不可用**
        #   ⛔ 而且是在**发了 200 之后**崩 → 客户端看到"连接被关闭"
        #   ✅ 修法：RFC 5987 标准写法
        #      · filename="ascii兜底名.zip"（老客户端能用）
        #      · filename*=UTF-8''百分号编码（新客户端拿中文名）
        _ascii = name.encode("ascii", "replace").decode("ascii")
        _ascii = _ascii.replace('"', "_").replace("?", "_")
        _u8 = urllib.parse.quote(name, safe="")
        self.send_header(
            "Content-Disposition",
            f'attachment; filename="{_ascii}"; '
            f"filename*=UTF-8''{_u8}")
        self.end_headers()
        self.wfile.write(data)
        # ⛔ 下载也要留痕
        try:
            self.server.mc.mc.audit("download_package", target=name,
                                     detail=chk.get("target", ""))
        except Exception:
            pass

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = urllib.parse.unquote(parsed.path)
        body = {}
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if n:
                body = json.loads(self.rfile.read(n).decode("utf-8"))
        except Exception:
            body = {}
        try:
            code, data = self.server.mc.handle(path, body, self.headers)
        except Exception as e:
            code, data = 500, {"ok": False, "error": f"{type(e).__name__}: {e}"}
        return self._json(data, code)


def serve(host: str = MC_HOST, port: int = MC_PORT):
    httpd = ThreadingHTTPServer((host, port), Handler)
    httpd.mc = MCServer()
    print(f"[mission-control] 超级中控后台: http://{host}:{port}/")
    print(f"[mission-control] 独立端口 {port}（商家端 8945 不受影响）")
    print(f"[mission-control] 平台方授权码: {httpd.mc.mc.platform_key()}")
    httpd.serve_forever()


if __name__ == "__main__":
    serve()
