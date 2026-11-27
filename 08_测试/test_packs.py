# -*- coding: utf-8 -*-
"""
行业增值包端到端测试（商业化核心链路）
==========================================

⛔ 为什么必须单独测（这是用户要的「可购买增值服务」的核心）
--------------------------------------------------------
链路有 5 环，任何一环断了商家就是「付了钱没东西」：
   购买 → 权益解锁 → 能力加载 → 付费墙放行 → 能力真的能跑

最阴险的失败：解锁写了但**付费墙还拦**（付了钱用不了）
              或能力加载了但**权益没写**（能看见但点不动）
"""

import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "01_平台核心"))

from capability import CapabilityRegistry, RunContext      # noqa: E402
from entitlements import Entitlement, EntitlementStore      # noqa: E402
from orchestrator import Orchestrator                      # noqa: E402
from gates import GateRegistry                             # noqa: E402
from agent_registry import AgentRegistry                   # noqa: E402
from plugins import PluginManager, PackStore               # noqa: E402
from pack_catalog import build_catalog                     # noqa: E402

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


def main():
    tmp = Path(tempfile.mkdtemp(prefix="sgai_pack_"))
    print("=== 行业增值包端到端测试 ===\n")

    # ── 1. 能力加载 ──
    print("[1] 生鲜包能力加载")
    caps = CapabilityRegistry()
    res = caps.discover()
    check("能力加载零错误", len(res["errors"]) == 0, str(res["errors"])[:200])
    fresh = [k for k in caps._caps if k.startswith("fresh.")]
    check("生鲜包 6 个能力都在", len(fresh) == 6, str(fresh))
    for cid in ("fresh.grade_spec", "fresh.loss_rate", "fresh.traceability",
                "fresh.preorder_pickup", "fresh.quality_cert",
                "fresh.bad_fruit_claim"):
        check(f"  {cid} 已注册", cid in caps._caps)

    # ── 2. 付费墙（免费版必须被拦）──
    print("\n[2] 付费墙（免费版买包前）")
    store = EntitlementStore(db_path=tmp / "e.db")
    ent = Entitlement(store)
    T = "packtest"
    store.set_plan(T, "free")
    check("免费版没有 feat.pack_fresh",
          ent.can("feat.pack_fresh", T) is False)

    # ── 3. 购买 → 权益解锁 ──
    print("\n[3] 购买 → 权益解锁")
    ps = PackStore(data_dir=tmp)
    catalog = build_catalog()
    check("目录里有生鲜包", any(p["id"] == "pack.fresh" for p in catalog),
          str([p["id"] for p in catalog]))
    pack = next((p for p in catalog if p["id"] == "pack.fresh"), None)
    check("生鲜包声明了解锁权益",
          "feat.pack_fresh" in (pack.get("entitlements") or []),
          str(pack.get("entitlements")))

    ps.own("pack.fresh", months=1)
    check("购买记录已保存", ps.is_owned("pack.fresh") is True)

    # 模拟 server 的解锁逻辑（与 server.py /api/packs/own 一致）
    from entitlements import PLANS
    sub = store.get(T)
    base = PLANS.get(sub.plan, PLANS["free"])["features"]
    feats = dict(base)
    for e in (pack.get("entitlements") or []):
        if e:
            feats[e] = True
    # ⛔ 必须是 `not base.get(k)`（档位里声明了但为 False 也算「未解锁」）
    sub.extra_features = {k: v for k, v in feats.items()
                          if v and not base.get(k)}
    store.save(sub)
    check("extra_features 已持久化",
          store.get(T).extra_features.get("feat.pack_fresh") is True,
          str(store.get(T).extra_features))

    check("购买后 feat.pack_fresh 可用",
          ent.can("feat.pack_fresh", T) is True)
    check("⭐ 行业包在免费档也能解锁（独立于订阅档位）",
          ent.plan_of(T) == "free" and
          ent.can("feat.pack_fresh", T) is True)

    # ── 4. 能力真的能跑 ──
    print("\n[4] 能力执行")
    ctx = RunContext(); ctx.run_id = "packtest01"

    c = caps.get("fresh.loss_rate")
    r = c.run(ctx, {"stock_in": 100, "sold": 70, "loss": 18})
    check("损耗率算得出", r.ok is True, str(r.error))
    check("损耗率数值对（18/100=18%）",
          abs(r.outputs["loss_rate"] - 0.18) < 0.001,
          str(r.outputs.get("loss_rate")))
    check("归因有建议", len(r.outputs.get("attribution", [])) > 0)
    check("有账实差额提示", r.outputs.get("unaccounted", 0) > 0.1,
          str(r.outputs.get("unaccounted")))

    c2 = caps.get("fresh.grade_spec")
    r2 = c2.run(ctx, {"items": [
        {"name": "红富士", "origin": "烟台栖霞", "diameter": 82,
         "sugar": 15.5, "price": "29.9"},
        {"name": "小果", "origin": "山西", "diameter": 68,
         "sugar": 10, "price": "19.9"}]})
    check("分级成功", r2.ok is True, str(r2.error))
    gr = r2.outputs.get("graded", [])
    check("大果定为特级", gr and gr[0]["grade"] == "特级",
          str(gr[0] if gr else None))
    check("小果定为等外", len(gr) > 1 and gr[1]["grade"] == "等外",
          str(gr[1] if len(gr) > 1 else None))
    check("产出售价依据（价格合规）",
          len(r2.outputs.get("price_basis", [])) == 2,
          str(r2.outputs.get("price_basis"))[:120])

    c3 = caps.get("fresh.bad_fruit_claim")
    r3 = c3.run(ctx, {"claims": [
        {"buyer": "张三", "qty": 10, "bad_qty": 5, "price": 29.9,
         "picture": True}]})
    check("赔付判定成功", r3.ok is True, str(r3.error))
    check("坏果 50% 超上限 → 需协商",
          r3.outputs["judged"][0]["verdict"] == "需协商",
          str(r3.outputs["judged"][0]))
    check("赔付有话术", bool(r3.outputs.get("script")))

    c4 = caps.get("fresh.preorder_pickup")
    r4 = c4.run(ctx, {"orders": [
        {"product": "苹果", "qty": 2, "buyer": "张三"},
        {"product": "苹果", "qty": 1, "buyer": "李四"},
        {"product": "香蕉", "qty": 3, "buyer": "王五"}]})
    check("备货清单生成", r4.ok is True, str(r4.error))
    check("苹果备货量正确（2+1=3）",
          any(p["product"] == "苹果" and p["qty"] == 3
              for p in r4.outputs.get("prep_list", [])),
          str(r4.outputs.get("prep_list")))
    check("自提时段已排",
          len(r4.outputs.get("pickup_schedule", {}).get("slots", [])) > 0)

    # ── 5. 付费墙在编排器里真放行 ──
    print("\n[5] 编排器付费墙放行")
    gates = GateRegistry()
    agents = AgentRegistry(capability_registry=caps, gate_registry=gates)
    agents.load_all()
    orch = Orchestrator(caps, agents, gates, entitlement=ent)
    check("编排器拿到了权益引擎", orch.entitlement is not None)

    # ── 6. 目录 → UI 数据 ──
    print("\n[6] 目录 → UI")
    snap = ps.snapshot()
    check("目录快照含 catalog", len(snap["catalog"]) >= 1)
    check("目录快照含 owned", "pack.fresh" in snap["owned"])
    owned_item = next(p for p in snap["catalog"] if p["id"] == "pack.fresh")
    check("包有图标", bool(owned_item.get("icon")), str(owned_item.get("icon")))
    check("包有说明", bool(owned_item.get("summary")))

    print(f"\n{'='*52}")
    print(f"  通过 {ok} / {ok+fail}")
    for f_ in fails:
        print(f"   ERR {f_}")
    print(f"{'='*52}")
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
