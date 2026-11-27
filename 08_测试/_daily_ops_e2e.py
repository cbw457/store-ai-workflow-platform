"""
每日经营助手 · 端到端测试
==========================

⛔ 这是「**最基本能用可以跑通**」的直接验证
   （2026-11-24 用户要求：通用场景不能只做社群维护）

验证的不是「每个能力单独能用」（那些已有单测），
而是 **一条流水线把 20 个环节串起来跑通**。

⭐ 关键断言：
   ① 状态 = done
   ② **20 个环节里的大多数真的产出了东西**（不是都跳过）
   ③ 产出之间**互相引用得上**（日报里的待办来自库存/复购/客诉）
   ④ 不花钱（cost_yuan = 0，全是本地计算）
   ⑤ 缺数据不崩（降级而不是失败）
"""

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "01_平台核心"))

from capability import CapabilityRegistry          # noqa: E402
from agent_registry import AgentRegistry           # noqa: E402
from gates import GateRegistry                     # noqa: E402
from orchestrator import Orchestrator              # noqa: E402
from ledger import Ledger                          # noqa: E402
from entitlements import Entitlement, EntitlementStore  # noqa: E402

ok = 0
fail = 0
fails = []


def check(name, cond, detail=""):
    global ok, fail
    if cond:
        ok += 1
        print(f"  OK  {name}")
    else:
        fail += 1
        fails.append(f"{name} — {detail}")
        print(f"  ERR {name}  {detail}")


def build():
    caps = CapabilityRegistry()
    caps.discover()
    gates = GateRegistry()
    agents = AgentRegistry(capability_registry=caps, gate_registry=gates)
    agents.load_all()
    ent = Entitlement(EntitlementStore())
    orch = Orchestrator(caps, agents, gates, ledger=Ledger(), entitlement=ent)
    return orch


def shop_data(T="daily_test"):
    now = time.time()
    return {
        "tenant": T,
        "customers": [
            {"name": "张姐", "phone": "13800000001", "amount": 1200,
             "orders": 6, "days_since": 5, "tags": ["老客"],
             "last_buy_ts": now - 5 * 86400, "categories": ["苹果", "牛奶"]},
            {"name": "李哥", "phone": "13800000002", "amount": 300,
             "orders": 1, "days_since": 90, "tags": [],
             "last_buy_ts": now - 90 * 86400, "categories": ["面包"]},
            {"name": "王姨", "phone": "13800000003", "amount": 860,
             "orders": 4, "days_since": 25, "tags": [],
             "last_buy_ts": now - 25 * 86400, "categories": ["苹果"]},
        ],
        "orders": [
            {"no": "A1", "product": "红富士苹果", "qty": 2, "buyer": "张姐",
             "amount": 59.8, "cost": 40, "channel": "微信", "paid": True,
             "owner": "小王"},
            {"no": "A2", "product": "红富士苹果", "qty": 1, "buyer": "王姨",
             "amount": 29.9, "cost": 20, "channel": "微信", "paid": True,
             "owner": "小王"},
            {"no": "A3", "product": "牛奶", "qty": 3, "buyer": "李哥",
             "amount": 27.0, "cost": 19, "channel": "现金", "paid": True,
             "owner": "小王"},
            {"no": "A4", "product": "面包", "qty": 2, "buyer": "李哥",
             "amount": 16.0, "cost": 9, "channel": "微信", "paid": False,
             "owner": "小李"},
        ],
        "stock": [
            {"name": "红富士苹果", "qty": 20, "safety": 5, "locked": 2,
             "expire_at": now + 5 * 86400},
            {"name": "牛奶", "qty": 3, "safety": 2, "locked": 0,
             "expire_at": now + 3 * 86400},
        ],
        "complaints": [
            {"customer": "李哥", "text": "苹果不新鲜，有点烂",
             "created_at": now - 3600 * 30, "state": "待处理"},
            {"customer": "王姨", "text": "怎么退换",
             "created_at": now - 3600 * 5, "state": "待处理"},
        ],
        "channels": [
            {"name": "老客转介绍", "spend": 0, "orders": 3, "revenue": 120},
            {"name": "地推传单", "spend": 500, "orders": 2, "revenue": 80},
        ],
        "receivables": [
            {"who": "张姐", "amount": 59.8, "days": 35, "reason": "微信转账"}],
        "qualifications": [
            {"name": "营业执照", "expire_at": now + 20 * 86400}],
        "product": "红富士苹果", "price": "29.9", "unit": "元/箱",
        "brand": "佳佳鲜", "deadline": "今晚 9 点", "pickup": "小区自提点",
        "trust": "山东烟台栖霞直发,坏果包赔", "origin": "山东烟台栖霞",
        "variant_count": 2, "bg_style": "clean_table",
        "series": [{"name": "苹果", "value": 2, "base": 6},
                   {"name": "牛奶", "value": 3, "base": 3},
                   {"name": "面包", "value": 8, "base": 8},
                   {"name": "鸡蛋", "value": 1, "base": 5}],
    }


def main():
    print("=== 每日经营助手 · 端到端 ===\n")
    orch = build()

    print("[1] 完整数据跑一遍")
    t0 = time.time()
    rec = orch.run("daily_ops", shop_data(), tenant="daily_test")
    el = round(time.time() - t0, 1)
    print(f"  状态: {rec.status} | 耗时 {el}s | 成本 {rec.cost_yuan}")
    for s in rec.steps:
        mark = "OK  " if s.ok else ("SKIP" if s.skipped else "ERR  ")
        print(f"    {mark}{s.step_id:<14}{s.duration:.2f}s "
              f"{(s.degrade or s.error or '')[:44]}")

    check("运行成功", rec.status == "done", f"status={rec.status} {rec.error}")
    check("不花钱（全本地计算）", rec.cost_yuan == 0, f"cost={rec.cost_yuan}")

    ran = [s for s in rec.steps if s.ok]
    skipped = [s for s in rec.steps if s.skipped]
    check("多数环节真的跑了（≥12 个）", len(ran) >= 12,
          f"跑了 {len(ran)}，跳过 {len(skipped)}")

    o = rec.outputs

    print("\n[2] 经营侧产出")
    check("有经营日报", bool(o.get("summary")), str(o.get("summary"))[:60])
    todos = o.get("todos") or []
    check("有待办清单", len(todos) > 0, str(len(todos)))
    check("待办有优先级", all("priority" in t for t in todos))
    check("有销售汇总", bool(o.get("totals")), str(o.get("totals"))[:80])
    st = o.get("totals") or {}
    check("营业额算对（132.7）", abs((st.get("revenue") or 0) - 132.7) < 0.1,
          str(st.get("revenue")))
    check("毛利算对（44.7）", abs((st.get("profit") or 0) - 44.7) < 0.1,
          str(st.get("profit")))
    check("赊账被单独记出（16）", abs((o.get("credit") or 0) - 16) < 0.1,
          str(o.get("credit")))

    print("\n[3] 履约侧产出")
    inv = o.get("available") or []
    check("有库存状态", len(inv) >= 2, str(len(inv)))
    short = o.get("shortage") or []
    check("牛奶缺货被检出", any(s.get("product") == "牛奶" for s in short),
          str(short))
    check("临期被检出", len(o.get("expiring") or []) > 0,
          str(o.get("expiring")))

    print("\n[4] 客户侧产出")
    check("有复购计划", bool(o.get("plan")))
    check("流失客户被识别（李哥 90 天）",
          len(o.get("churn") or []) > 0,
          str(len(o.get("churn") or [])))
    check("客户被自动打标", len(o.get("tagged") or []) >= 3,
          str(len(o.get("tagged") or [])))
    check("有客户档案", len(o.get("profiles") or []) >= 3,
          str(len(o.get("profiles") or [])))
    check("有渠道 ROI", bool(o.get("roi")))

    print("\n[5] 风控侧产出")
    check("客诉已分级", bool(o.get("stats")), str(o.get("stats")))
    check("客诉话术已生成", len(o.get("complaint_scripts") or []) >= 2, str(list(o.keys())[:5]))
    check("证照到期被提醒", len(o.get("expiring") or []) > 0)
    check("有异常归因", len(o.get("hints") or []) > 0,
          str(o.get("hints")))

    print("\n[6] 内容侧（社群维护）产出")
    check("有文案变体", len(o.get("copy_variants") or []) >= 2,
          str(len(o.get("copy_variants") or [])))
    rep = o.get("compliance_report") or {}
    check("合规报告已生成", bool(rep.get("text")))
    check("正常文案通过", rep.get("passed") is True, str(rep.get("text"))[:80])

    print("\n[7] 产出之间引用得上（不是各算各的）")
    detail_text = " ".join(str(t.get("detail", "")) for t in todos)
    check("待办里提到了缺货商品",
          "牛奶" in detail_text or "补货" in detail_text, detail_text[:100])
    check("待办里提到了要联系的客户",
          any(k in detail_text for k in ("张姐", "李哥", "王姨", "联系")),
          detail_text[:120])

    print("\n[8] 缺数据不崩")
    rec2 = orch.run("daily_ops", {"product": "苹果", "price": "29.9"},
                    tenant="daily_empty")
    check("空输入不失败", rec2.status in ("done", "blocked"),
          f"status={rec2.status} {rec2.error}")

    print(f"\n{'='*52}")
    print(f"  通过 {ok} / {ok+fail}")
    for f_ in fails:
        print(f"   ERR {f_}")
    print(f"{'='*52}")
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
