# -*- coding: utf-8 -*-
"""
P1 功能测试（2026-11-25）
==========================

P1-1 品牌定制包档位与权益改造
P1-2 需求回通知
P1-3 技能热度看板

用法：python 08_测试/test_p1_features.py
"""

from __future__ import annotations

import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "01_平台核心"))

PASS, FAIL = [], []


def check(name: str, cond: bool, detail: str = ""):
    if cond:
        PASS.append(name)
        print(f"  ✅ {name}")
    else:
        FAIL.append((name, detail))
        print(f"  ❌ {name}" + (f"  → {detail}" if detail else ""))


def section(t: str):
    print(f"\n{'─' * 64}\n{t}\n{'─' * 64}")


from entitlements import (PLANS, PLAN_ORDER, Entitlement,  # noqa: E402
                          EntitlementStore, plan_rank)


# ═══════════════════════════════════════════════════════════════
#  P1-1 · 品牌定制包档位
# ═══════════════════════════════════════════════════════════════
section("P1-1 · 品牌定制包档位与权益")
check("档位链含 brand",
      "brand" in PLAN_ORDER, str(PLAN_ORDER))
check("brand 在 pro 之后、chain 之前",
      plan_rank("pro") < plan_rank("brand") < plan_rank("chain"),
      f"pro={plan_rank('pro')} brand={plan_rank('brand')} "
      f"chain={plan_rank('chain')}")
b = PLANS.get("brand") or {}
check("brand 有名称与说明",
      bool(b.get("name")) and bool(b.get("summary")),
      str(b.get("name")))
check("⭐ brand 解锁 feat.template_editor",
      b.get("features", {}).get("feat.template_editor") is True)
check("brand 解锁行业包", b.get("features", {}).get("feat.pack_fresh") is True)
check("brand 有模板数量配额",
      b.get("features", {}).get("quota.templates", 0) > 0,
      str(b.get("features", {}).get("quota.templates")))
check("⛔ brand 不解锁插件（裁决1 已下线）",
      b.get("features", {}).get("feat.plugin_sdk") is False,
      str(b.get("features", {}).get("feat.plugin_sdk")))
check("⛔ brand 不解锁多门店（那是 chain）",
      b.get("features", {}).get("feat.multi_store") is False)

# 权益判定
with tempfile.TemporaryDirectory() as td:
    st = EntitlementStore(Path(td) / "e.sqlite")
    ent = Entitlement(st)
    ent.store.set_plan("free_guy", "free")
    ent.store.set_plan("pro_guy", "pro", expires_at=time.time() + 86400)
    ent.store.set_plan("brand_guy", "brand", expires_at=time.time() + 86400)
    check("free 档不能用编辑器",
          not ent.can("feat.template_editor", "free_guy"))
    check("pro 档不能用编辑器（brand 才有）",
          not ent.can("feat.template_editor", "pro_guy"))
    check("✅ brand 档能用编辑器",
          ent.can("feat.template_editor", "brand_guy"))
    check("brand 档行业包已开",
          ent.can("feat.pack_fresh", "brand_guy"))
    st.close()

# 编辑器付费墙真落地点
from merchant_templates import (MerchantTemplateStore,  # noqa: E402
                                TemplateValidationError)
with tempfile.TemporaryDirectory() as td:
    st2 = EntitlementStore(Path(td) / "e.sqlite")
    ent2 = Entitlement(st2)
    store = MerchantTemplateStore(Path(td) / "mt.sqlite",
                                 entitlement=ent2)
    ent2.store.set_plan("free_guy", "free")
    ent2.store.set_plan("brand_guy", "brand", expires_at=time.time() + 86400)
    try:
        store.create("free_guy", "我的模板", "group_buy_standard",
                     {"tone": "简洁直接"})
        check("⛔ 免费档创建模板被拒（付费墙）", False, "居然成功")
    except TemplateValidationError as e:
        check("⛔ 免费档创建模板被拒（付费墙）", True)
        check("拒绝理由提到档位", "档位" in str(e), str(e)[:60])
    r = store.create("brand_guy", "我的模板", "group_buy_standard",
                     {"tone": "简洁直接"})
    check("✅ brand 档可创建模板", bool(r.get("id")), str(r)[:60])

    # 模板数量配额
    ent2.store.set_plan("limited", "brand", expires_at=time.time() + 86400)
    # 把配额压到 1
    sub = ent2.store.get("limited")
    sub.extra_features = {"quota.templates": 1}
    ent2.store.save(sub)
    store.create("limited", "T1", "group_buy_standard",
                 {"tone": "简洁直接"})
    try:
        store.create("limited", "T2", "group_buy_standard",
                     {"tone": "简洁直接"})
        check("⛔ 超模板配额被拒", False, "居然成功")
    except TemplateValidationError as e:
        check("⛔ 超模板配额被拒", True)
        check("拒绝理由提到上限", "上限" in str(e), str(e)[:60])
    store.close()
    st2.close()


# ═══════════════════════════════════════════════════════════════
#  P1-3 · 技能热度看板
# ═══════════════════════════════════════════════════════════════
section("P1-3 · 技能热度看板")
from ops_stats import OpsStats                     # noqa: E402
from ledger import Ledger                          # noqa: E402

with tempfile.TemporaryDirectory() as td:
    db = Path(td) / "platform.sqlite"
    L = Ledger(db)
    # 造几条运行记录
    from orchestrator import RunRecord
    for i in range(3):
        rec = RunRecord(run_id=f"r{i}", agent_id="copy_only",
                        tenant="T1", status="done")
        rec.service_id = "content_groupon"
        rec.created_at = time.time()
        rec.finished_at = time.time()
        rec.duration = 1.0
        L.save_run(rec)
    for i in range(2):
        rec = RunRecord(run_id=f"b{i}", agent_id="copy_only",
                        tenant="T2", status="blocked")
        rec.service_id = "content_groupon"
        rec.created_at = time.time()
        rec.finished_at = time.time()
        rec.duration = 0.5
        L.save_run(rec)
    rec = RunRecord(run_id="r9", agent_id="daily_ops", tenant="T1",
                    status="done")
    rec.service_id = "ops_daily"
    rec.created_at = time.time()
    rec.finished_at = time.time()
    L.save_run(rec)

    ops = OpsStats(db)
    by_agent = ops.skill_heat(days=30)
    check("按智能体统计有数据", len(by_agent) >= 2, str(len(by_agent)))
    cp = [h for h in by_agent if h["agent_id"] == "copy_only"]
    check("copy_only 统计正确（5 次）",
          cp and cp[0]["runs"] == 5, str(cp))
    check("成功次数正确（3）", cp and cp[0]["done"] == 3, str(cp))
    check("被拦截次数正确（2）", cp and cp[0]["blocked"] == 2, str(cp))
    check("成功率正确（0.6）",
          cp and abs(cp[0]["success_rate"] - 0.6) < 0.01,
          str(cp[0]["success_rate"] if cp else ""))

    by_svc = ops.skill_heat_by_service(days=30)
    svc_ids = [h["service_id"] for h in by_svc]
    check("✅ 按服务聚合能区分（不全是智能体名）",
          "content_groupon" in svc_ids, str(svc_ids))
    grp = [h for h in by_svc if h["service_id"] == "content_groupon"]
    check("content_groupon 聚合次数正确（5）",
          grp and grp[0]["runs"] == 5, str(grp))
    check("按服务排序（多的在前）",
          len(by_svc) < 2 or by_svc[0]["runs"] >= by_svc[1]["runs"],
          str([(h["service_id"], h["runs"]) for h in by_svc]))

    dead = ops.dead_skills(days=30)
    check("僵尸技能清单含从未使用的服务",
          len(dead) >= 5, str(len(dead)))
    check("僵尸清单含判定说明",
          all("verdict" in d for d in dead))
    L.close()


# ═══════════════════════════════════════════════════════════════
#  P1-2 · 需求回通知
# ═══════════════════════════════════════════════════════════════
section("P1-2 · 需求回通知")
from chat_agent import UnknownDemandPool           # noqa: E402

with tempfile.TemporaryDirectory() as td:
    db2 = Path(td) / "platform.sqlite"
    L2 = Ledger(db2)
    ops2 = OpsStats(db2)

    # 用真实需求池（默认库）造数据
    pool = UnknownDemandPool()
    d1 = pool.report("TEN_A", "我要团购文案模板", kind="unmatched")
    d2 = pool.report("TEN_B", "想要客诉回复话术", kind="unmatched")
    d3 = pool.report("TEN_C", "要一个外星飞船导航", kind="unmatched")

    noti = ops2.notifiable_demands()
    ids = [n["demand_id"] for n in noti]
    check("✅ 匹配到已上线服务的需求被识别",
          d1 in ids, f"ids={ids}")
    check("✅ 识别出命中的服务与关键词",
          any(n["demand_id"] == d1 and n["matched_services"]
              for n in noti), str(noti)[:200])
    check("⛔ 与已上线服务无关的需求不进清单",
          d3 not in ids, f"ids={ids}")
    check("清单带回告提示语",
          all("notify_hint" in n for n in noti))

    # 标记已通知 → 不再出现
    ok = ops2.mark_notified(d1)
    check("标记已通知成功", ok is True)
    noti2 = ops2.notifiable_demands()
    check("已通知的不再出现在待回告清单",
          d1 not in [n["demand_id"] for n in noti2])
    pool.close()
    L2.close()


# ═══════════════════════════════════════════════════════════════
print(f"\n{'=' * 64}")
print(f"通过 {len(PASS)}  失败 {len(FAIL)}")
if FAIL:
    print("\n失败明细：")
    for n, d in FAIL:
        print(f"  ❌ {n}" + (f"  → {d}" if d else ""))
print("=" * 64)
sys.exit(1 if FAIL else 0)
