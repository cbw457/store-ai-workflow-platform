# -*- coding: utf-8 -*-
"""
运营统计与需求回通知（P1）
==========================

对应《优化完整版》运营后台：
  · **技能热度统计** —— 哪个技能真在用、哪个是死的
  · **需求回通知**     —— 功能上线后，回告最早提交该需求的商家

⛔ 设计原则
  1. 统计**只读**，不改任何业务数据
  2. 热度按 **服务（service_id）** 聚合，不只是 agent_id
     → 因为多个服务可能跑同一个智能体（比如 content_groupon / content_copy_only
        都跑 copy_only）→ 商家视角是"服务"，运营视角也是"服务"
  3. 需求回通知**不自动发**，生成**待通知清单**（含联系信息与需求原文）
     → 平台方审核后再触达（避免骚扰商家、避免发错）
  4. 全程按 tenant 隔离

用法：
    from ops_stats import OpsStats
    st = OpsStats()
    st.skill_heat(days=30)
    st.notifiable_demands(service_ids=["content_groupon"])
"""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LEDGER_DB = ROOT / "07_知识库" / "platform.sqlite"


#: ⭐ **智能体 pipeline 能力集缓存**（回填时反复用）
_PIPELINE_CACHE: dict[str, set[str]] = {}


def _agent_pipeline_caps(agent_id: str) -> set[str]:
    """
    读智能体 YAML，取出 pipeline 的**完整能力集**。

    ⛔ 判据说明：服务目录的 `capability` 只声明 1 个代表能力，
       但实际执行链有 3~6 个能力 → 只有用**完整 pipeline**
       才能把「content_groupon（有 poster）」和
       「content_copy_only（无 poster）」区分开。
    """
    if not agent_id:
        return set()
    if agent_id in _PIPELINE_CACHE:
        return _PIPELINE_CACHE[agent_id]
    caps: set[str] = set()
    try:
        from pathlib import Path as _P
        yml = _P(__file__).resolve().parent.parent / "03_智能体模板" \
            / agent_id / "agent.yaml"
        if yml.is_file():
            import yaml
            data = yaml.safe_load(yml.read_text(encoding="utf-8")) or {}
            # ⛔⛔⛔ **YAML 里的键是 `pipeline` 不是 `steps`**（实测踩到）
            #    写成 steps → 一直读到空集 → 交集 0 → 回填全失败
            #    → 智能体卡结构：pipeline: [{id, title, capability, ...}]
            steps = data.get("pipeline") or data.get("steps") or []
            for st in steps:
                c = st.get("capability") if isinstance(st, dict) else None
                if c:
                    caps.add(c)
    except Exception:
        pass
    _PIPELINE_CACHE[agent_id] = caps
    return caps


#: ⭐ **服务 → 产出字段**（回填判别用）
#:   content_groupon → copy_variants / poster
#:   compliance_check → compliance_report
#:   ops_daily       → daily_summary / daily_todos / sales_totals
#:   ops_import      → orders / group_orders
#:   customer_asset  → customers / customer_profiles
_SERVICE_OUTPUTS: dict[str, set[str]] = {
    "content_groupon": {"copy_variants", "copy_best", "poster"},
    "content_copy_only": {"copy_variants", "copy_best"},
    "compliance_check": {"compliance_report"},
    "ops_daily": {"daily_summary", "daily_todos", "daily_metrics",
                  "sales_totals", "credit_total", "cashflow_summary"},
    "ops_import": {"orders", "group_orders"},
    "customer_asset": {"customers", "customer_profiles"},
    "group_collect": {"messages", "collected"},
}


def _service_output_overlap(service_id: str, out_keys: set[str]) -> int:
    """该服务声明的产出字段，与实际产出字段的交集大小。"""
    want = _SERVICE_OUTPUTS.get(service_id)
    if not want:
        return 0
    return len(want & out_keys)


def _exclusive_service(candidates: list[str],
                       caps: set[str],
                       agent_of: dict[str, str]) -> str:
    """
    ⭐ **用「智能体 pipeline」在多个候选服务间判别**（最可靠）

    例：content_groupon 与 content_copy_only 共用 copywriting.variant_copy
        但两个智能体的 pipeline 不同：
          groupon   → 6 步，含 poster.layered_poster / image_gen.background
          copy_only → 3 步，无 poster
        → 实际执行的能力链与哪个 pipeline 交集最大 → 就是它

    ⛔ **判不出来就返回空**（不猜 → 宁可留"未标注"也不错标）
    """
    # ⛔ 直接读智能体 YAML（不依赖注册表实例 → 独立可用）
    from pathlib import Path as _P
    tpl_dir = _P(__file__).resolve().parent.parent / "03_智能体模板"
    best_sid = ""
    best_score = 0
    for sid in candidates:
        aid = agent_of.get(sid) or ""
        if not aid:
            continue
        yml = tpl_dir / aid / "agent.yaml"
        if not yml.is_file():
            continue
        try:
            import yaml
            data = yaml.safe_load(yml.read_text(encoding="utf-8")) or {}
        except Exception:
            continue
        pipeline_caps = set()
        # ⛔ 键是 pipeline（见 _agent_pipeline_caps 的说明）
        steps = data.get("pipeline") or data.get("steps") or []
        for st in steps:
            c = st.get("capability") if isinstance(st, dict) else None
            if c:
                pipeline_caps.add(c)
        if not pipeline_caps:
            continue
        # 交集越大越像；**要求交集 ≥2**（区分度不足就不判）
        inter = caps & pipeline_caps
        if len(inter) > best_score and len(inter) >= 2:
            best_score = len(inter)
            best_sid = sid
    return best_sid


class OpsStats:
    """运营侧统计（平台方视角）。"""

    def __init__(self, db_path: Path | None = None):
        self.db_path = Path(db_path) if db_path else LEDGER_DB

    def _c(self) -> sqlite3.Connection:
        con = sqlite3.connect(str(self.db_path), timeout=5)
        con.row_factory = sqlite3.Row
        return con

    # ══════════════════════════════════════════════════════════════
    #  技能热度
    # ══════════════════════════════════════════════════════════════
    def skill_heat(self, days: int = 30, tenant: str = "") -> list[dict]:
        """
        技能热度榜。

        指标（每个服务）：
          · runs        触发次数
          · done        成功次数
          · blocked     被合规/能力拦截次数
          · failed      失败次数
          · rejected    被拒绝次数（付费墙/冻结）
          · success_rate 成功率
          · avg_duration 平均耗时
          · cost_yuan   累计成本
          · tenants     用到的商家数（**这个数最能说明价值**）

        ⛔ 数据源：agent_runs（台账）—— 已在编排器里落账，含所有分支
        """
        since = time.time() - days * 86400
        con = self._c()
        try:
            q = ("SELECT agent_id, status, COUNT(*) n, "
                 "AVG(COALESCE(duration,0)) d, SUM(COALESCE(cost_yuan,0)) c "
                 "FROM agent_runs WHERE created_at>=?")
            args: list = [since]
            if tenant:
                q += " AND tenant=?"
                args.append(tenant)
            q += " GROUP BY agent_id, status"
            rows = con.execute(q, args).fetchall()
            # ⛔⛔⛔ **商家数必须单独查**（实测踩到）
            #    原来用 `COUNT(DISTINCT tenant) tn` 塞在 GROUP BY 结果里
            #    → GROUP BY agent_id,status 把租户拆散了
            #    → 每组的 tn 只是"该组内的租户数"
            #    → 取 max 得到 1（实际有 2 个租户）→ **指标失真**
            q2 = ("SELECT agent_id, COUNT(DISTINCT tenant) tn "
                  "FROM agent_runs WHERE created_at>=?")
            args2: list = [since]
            if tenant:
                q2 += " AND tenant=?"
                args2.append(tenant)
            q2 += " GROUP BY agent_id"
            tenant_map = {r["agent_id"]: int(r["tn"] or 0)
                          for r in con.execute(q2, args2).fetchall()}
        finally:
            con.close()

        agg: dict[str, dict] = {}
        for r in rows:
            a = agg.setdefault(r["agent_id"], {
                "agent_id": r["agent_id"], "runs": 0, "done": 0,
                "blocked": 0, "failed": 0, "rejected": 0,
                "total_duration": 0.0, "cost_yuan": 0.0,
                "tenants": 0})
            n = int(r["n"] or 0)
            a["runs"] += n
            st = r["status"]
            if st == "done":
                a["done"] += n
            elif st == "blocked":
                a["blocked"] += n
            elif st == "rejected":
                a["rejected"] += n
            elif st in ("failed", "error"):
                a["failed"] += n
            a["total_duration"] += float(r["d"] or 0) * n
            a["cost_yuan"] += float(r["c"] or 0)
        # ⛔ 商家数（按 agent 汇总，不受 GROUP BY 拆散影响）
        for aid, tn in tenant_map.items():
            if aid in agg:
                agg[aid]["tenants"] = tn

        out = []
        for a in agg.values():
            runs = max(1, a["runs"])
            out.append({
                "agent_id": a["agent_id"],
                "runs": a["runs"],
                "done": a["done"],
                "blocked": a["blocked"],
                "failed": a["failed"],
                "rejected": a["rejected"],
                "success_rate": round(a["done"] / runs, 4),
                "avg_duration": round(a["total_duration"] / runs, 3),
                "cost_yuan": round(a["cost_yuan"], 4),
                # ⛔ tenants 现在是 int（单独查的，不受 GROUP BY 拆散影响）
                "tenants": int(a["tenants"] or 0),
            })
        out.sort(key=lambda x: -x["runs"])
        return out

    def skill_heat_by_service(self, days: int = 30,
                              tenant: str = "") -> list[dict]:
        """
        ⭐ **按「服务」聚合的热度**（运营真正要看的视角）。

        为什么要按服务而不是 agent：
          · content_groupon 和 content_copy_only **都跑 copy_only 智能体**
          · 按 agent 统计 → 商家看不到"我用的哪个服务"
          · 按 service 统计 → 才知道「团购内容」比「只写文案」常用

        ⛔ 映射来源：agent_runs.payload 里的 service_id
           （编排器落账时写入）
        """
        since = time.time() - days * 86400
        con = self._c()
        try:
            q = ("SELECT payload, status FROM agent_runs "
                 "WHERE created_at>=?")
            args: list = [since]
            if tenant:
                q += " AND tenant=?"
                args.append(tenant)
            rows = con.execute(q, args).fetchall()
        finally:
            con.close()

        agg: dict[str, dict] = {}
        for r in rows:
            try:
                p = json.loads(r["payload"] or "{}")
            except Exception:
                p = {}
            sid = (p.get("service_id") or "").strip()
            if not sid:
                sid = "(未标注服务)"
            a = agg.setdefault(sid, {"service_id": sid, "runs": 0, "done": 0,
                                     "blocked": 0, "failed": 0,
                                     "rejected": 0})
            a["runs"] += 1
            st = r["status"]
            if st == "done":
                a["done"] += 1
            elif st == "blocked":
                a["blocked"] += 1
            elif st == "rejected":
                a["rejected"] += 1
            elif st in ("failed", "error"):
                a["failed"] += 1
        out = []
        for a in agg.values():
            runs = max(1, a["runs"])
            a["success_rate"] = round(a["done"] / runs, 4)
            out.append(a)
        out.sort(key=lambda x: -x["runs"])
        return out

    def backfill_service_ids(self) -> dict:
        """
        ⭐ **历史台账回填 service_id**

        背景：service_id 是 P1 才加进 payload 的 → 历史记录没有
        → 热度看板里全是「(未标注服务)」，把真实服务淹没

        修法：按 **agent_id → service_id** 的映射反查补齐
          · 映射来源：服务目录里每个 service 声明的 agent
          · ⚠️ 一个 agent 可能对应多个 service（如 copy_only）
            → 这种**不猜**（留空）→ 只回填**唯一映射**的情况
            → 保证不产生错误归类

        返回 {"scanned":n, "filled":m, "skipped_ambiguous":k}
        """
        from router import get_catalog
        cat = get_catalog()
        # agent → [service_id...]
        amap: dict[str, list[str]] = {}
        for it in cat.all():
            if not it.agent:
                continue
            amap.setdefault(it.agent, []).append(it.id)
        # 只保留**唯一映射**
        unique = {a: v[0] for a, v in amap.items() if len(v) == 1}

        # ⭐⭐⭐ **按「能力链指纹」反查**（比 agent 名精确得多）
        #    实测：agent 名多义（groupon → 2 个服务，daily_ops → 17 个）
        #    但**实际执行的能力链**能唯一确定服务：
        #      · 含 poster.layered_poster → content_groupon（要海报）
        #      · 含 compliance.check    → compliance_check（查合规）
        #      · 含 crm.profile         → 经营类
        #      · 含 import.*            → ops_import
        #    → 用**服务实际声明的 capability**做指纹
        svc_by_cap: dict[str, list[str]] = {}
        for it in cat.all():
            if not it.capability:
                continue
            svc_by_cap.setdefault(it.capability, []).append(it.id)
        # agent → 该 agent 可能跑的能力集合（来自服务声明）
        agent_caps: dict[str, set[str]] = {}
        for it in cat.all():
            if it.agent and it.capability:
                agent_caps.setdefault(it.agent, set()).add(it.capability)
        agent_of = {it.id: (it.agent or "") for it in cat.all()}

        con = self._c()
        try:
            rows = con.execute(
                "SELECT rowid, payload FROM agent_runs").fetchall()
            filled = 0
            skipped = 0
            for r in rows:
                try:
                    p = json.loads(r["payload"] or "{}")
                except Exception:
                    continue
                if p.get("service_id"):
                    continue
                aid = p.get("agent_id") or ""
                # ① ⭐ **按「智能体 pipeline 能力集」匹配**（最可靠）
                #    实测：服务目录的 capability 字段只声明**1 个代表能力**，
                #    而实际执行链有 3~6 个 → 用代表能力匹配交集只有 1
                #    → 正确判据：**智能体 pipeline 的完整能力集**
                #      groupon   = 6 步（含 poster.*）
                #      copy_only = 3 步（无 poster）
                #      daily_ops = N 步（crm.* / ops.*）
                sid = None
                caps = {s.get("capability") or "" for s in (p.get("steps") or [])}
                caps.discard("")
                if caps:
                    aid = p.get("agent_id") or ""
                    cands = amap.get(aid, [])
                    # ② ⭐⭐⭐ **按「产出字段」判别**（最精确的判据）
                    #    实测：content_groupon 与 compliance_check
                    #         **跑同一个 agent、pipeline 也一样**
                    #         → 只能靠**产出物**区分：
                    #           groupon   → copy_variants / poster
                    #           compliance → compliance_report 单独出现
                    #    ⛔ 服务目录没有声明产出字段 → 从「实际产出的能力」反推
                    out_keys = set((p.get("outputs") or {}).keys())
                    best_sid, best_ov = "", 0
                    ties = []
                    for s2 in cands:
                        ov = _service_output_overlap(s2, out_keys)
                        if ov > best_ov:
                            best_ov, best_sid = ov, s2
                            ties = [s2]
                        elif ov == best_ov and ov > 0:
                            ties.append(s2)
                    if best_sid and best_ov >= 1 and len(ties) == 1:
                        sid = best_sid
                    else:
                        # ③ 退回 pipeline 能力集判别
                        pipeline_caps = _agent_pipeline_caps(aid)
                        if pipeline_caps:
                            best_sid2, best_ov2 = "", 0
                            same2 = []
                            for s2 in cands:
                                pc = _agent_pipeline_caps(
                                    agent_of.get(s2) or aid)
                                if not pc:
                                    continue
                                ov = len(caps & pc)
                                if ov > best_ov2:
                                    best_ov2, best_sid2 = ov, s2
                                    same2 = [s2]
                                elif ov == best_ov2 and ov > 0:
                                    same2.append(s2)
                            # ⛔ 区分度不足 → 不猜
                            if best_sid2 and best_ov2 >= 2 and len(same2) == 1:
                                sid = best_sid2
                # ② 退回 agent 唯一映射
                if not sid:
                    sid = unique.get(aid)
                if not sid:
                    skipped += 1
                    continue
                p["service_id"] = sid
                con.execute(
                    "UPDATE agent_runs SET payload=? WHERE rowid=?",
                    (json.dumps(p, ensure_ascii=False), r["rowid"]))
                filled += 1
            con.commit()
        finally:
            con.close()
        return {"scanned": len(rows), "filled": filled,
                "skipped_ambiguous": skipped}

    def dead_skills(self, days: int = 30) -> list[dict]:
        """
        ⭐ **僵尸技能清单**（运营最该看的一张表）

        判据：
          · 有服务目录里定义，但 N 天内**一次都没被调用**
          → 说明商家不知道有它、或者它不好用
          → 这类技能要么做推广、要么直接下线（省维护成本）
        """
        from router import get_catalog
        heat = {h["service_id"]: h for h in self.skill_heat_by_service(days)}
        out = []
        for it in get_catalog().all():
            h = heat.get(it.id)
            if h is None:
                out.append({"service_id": it.id, "name": it.name,
                            "category": it.category, "runs": 0,
                            "days": days, "verdict": "从未被使用"})
        out.sort(key=lambda x: x["service_id"])
        return out

    # ══════════════════════════════════════════════════════════════
    #  需求回通知
    # ══════════════════════════════════════════════════════════════
    def notifiable_demands(self, service_ids: list[str] | None = None,
                           tenant: str = "") -> list[dict]:
        """
        ⭐ **可回通知的需求清单**

        场景：某功能上线了 → 找出「当初提过这个需求的商家」→ 回告他们

        判据：
          · 需求状态 = new（还没被开发）
          · 需求文本里提到了某个**已上线服务**的名称或关键词
            → 说明「这个商家要的那个东西，现在有了」
          · → 平台方审核后触达

        ⛔ **不自动发消息** —— 只生成清单
           → 避免发错、避免骚扰
        """
        from chat_agent import UnknownDemandPool
        from router import get_catalog
        cat = get_catalog()
        pool = UnknownDemandPool()
        wanted = list(service_ids or [])

        # 收集这些服务的关键词
        kws: list[tuple[str, str]] = []   # (service_id, keyword)
        for it in cat.all():
            if wanted and it.id not in wanted:
                continue
            for k in it.keywords:
                if len(k) >= 2:
                    kws.append((it.id, k))

        out = []
        for d in pool.list(tenant=tenant) if tenant else pool.list():
            if d.get("status") != "new":
                continue
            text = d.get("text") or ""
            matched = []
            for sid, k in kws:
                if k in text and sid not in [m[0] for m in matched]:
                    matched.append((sid, k))
            if matched:
                out.append({
                    "demand_id": d["id"],
                    "tenant": d.get("tenant"),
                    "text": text,
                    "hits": d.get("hits", 1),
                    "created_at": d.get("created_at"),
                    "matched_services": [{"service_id": s, "keyword": k}
                                         for s, k in matched],
                    "notify_hint": f"「{text[:40]}」这个需求现在有对应服务了，"
                                   f"可以回告商家了",
                })
        out.sort(key=lambda x: -x["hits"])
        return out

    def push_to_feishu(self, items: list[dict] | None = None,
                       title: str = "需求回告清单") -> dict:
        """
        ⭐ **把可回告清单推送到平台内部飞书群**

        ⛔⛔⛔ **三条边界**（2026-11-25 验收确认）
          ① **只推平台内部飞书**，**绝不直接推送商家**
          ② 推送内容**脱敏**（商家代号 + 原文截断 + 无联系方式）
          ③ 推送失败**不影响主流程**（只返回失败原因）

        items 为空 → 自动现算（notifiable_demands）
        """
        from feishu_notify import get_feishu
        fs = get_feishu()
        if not fs.configured:
            return {"ok": False, "skipped": True,
                    "error": "未配置飞书 webhook（环境变量 FEISHU_WEBHOOK "
                             "或 07_知识库/settings.json 的 feishu.webhook）"}
        if items is None:
            items = self.notifiable_demands()
        if not items:
            return {"ok": False, "error": "没有可回告的需求"}
        r = fs.send_demand_list(items, title)
        r["count"] = len(items)
        return r

    def mark_notified(self, demand_id: str, note: str = "") -> bool:
        """
        把需求标记为「已回通知」。

        ⛔ 用 status 而非新表 → 复用既有字段，不动 schema
           status='notified' → 不再出现在「待开发」池
        """
        from chat_agent import UnknownDemandPool
        pool = UnknownDemandPool()
        return pool.set_status(demand_id, "notified")
