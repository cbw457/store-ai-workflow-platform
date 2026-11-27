# -*- coding: utf-8 -*-
"""
一键导入 · 测试
=================

⛔ 为什么这个必须测（2026-11-24 实测踩到的坑）
----------------------------------------------
「让商家不用填 JSON」是整个平台能不能被小老板用起来的关键。
如果解析悄悄错了 → 商家按错的数字备货 → **多了浪费、少了赔钱**
→ 比不做还糟。所以这些行为必须锁死。

覆盖：
  ① 微信群接龙（各种真实格式）
  ② CSV 表格（表头别名）
  ③ 标准化（数字/单位/客户汇总）
  ④ 简称归一 + 价格匹配
  ⑤ 没成本数据 → 不报毛利（不虚假乐观）
"""

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "01_平台核心"))

from capability import CapabilityRegistry, RunContext  # noqa: E402
from agent_registry import AgentRegistry               # noqa: E402
from gates import GateRegistry                         # noqa: E402
from orchestrator import Orchestrator                  # noqa: E402
from ledger import Ledger                              # noqa: E402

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
    caps = CapabilityRegistry()
    res = caps.discover()
    ctx = RunContext()
    ctx.run_id = "imptest0001"

    print("=== 一键导入 · 测试 ===\n")

    print("[1] 能力加载")
    check("零加载错误", len(res["errors"]) == 0, str(res["errors"])[:200])
    check("接龙解析能力存在", caps.get("import.group_orders") is not None)
    check("表格导入能力存在", caps.get("import.table") is not None)
    check("标准化能力存在", caps.get("import.normalize") is not None)

    print("\n[2] 微信群接龙（真实格式）")
    text = ("接龙\n"
            "张三 苹果2箱 牛奶1箱\n"
            "李四 苹果1箱\n"
            "王五 香蕉3斤\n"
            "王小明 苹果3箱 牛奶2箱\n"
            "赵六 预定扇子骨2片\n"
            "孙七 要2只鸡\n"
            "周八 苹果+1箱")
    r = caps.get("import.group_orders").run(ctx, {
        "text": text,
        "products": [{"name": "红富士苹果", "price": 29.9},
                     {"name": "牛奶", "price": 9}]})
    check("解析成功", r.ok, r.error or "")
    orders = (r.outputs or {}).get("group_orders") or []
    check("认出 9 条订单", len(orders) == 9, str(len(orders)))
    check("没有遗漏的行", len((r.outputs or {}).get("unparsed") or []) == 0,
          str((r.outputs or {}).get("unparsed")))
    buyers = (r.outputs or {}).get("buyers") or []
    check("认出 7 位群友", len(buyers) == 7, str(buyers))

    by_buyer = {}
    for o in orders:
        by_buyer.setdefault(o["buyer"], []).append(o)
    zhang = by_buyer.get("张三") or []
    check("张三两件商品", len(zhang) == 2, str(len(zhang)))
    check("张三苹果2箱",
          any(o["product"] == "红富士苹果" and o["qty"] == 2
              for o in zhang), str(zhang))
    check("张三牛奶1箱",
          any(o["product"] == "牛奶" and o["qty"] == 1 for o in zhang), str(zhang))

    print("\n[3] 简称归一 + 价格匹配")
    apple = [o for o in orders if o["qty"] == 2 and o["buyer"] == "张三"]
    check("「苹果」归一成「红富士苹果」",
          bool(apple) and apple[0]["product"] == "红富士苹果",
          apple[0]["product"] if apple else "无")
    check("价格自动匹配 29.9",
          bool(apple) and apple[0]["price"] == 29.9,
          str(apple[0]["price"]) if apple else "无")
    check("金额自动算 59.8",
          bool(apple) and abs(apple[0]["amount"] - 59.8) < 0.01,
          str(apple[0]["amount"]) if apple else "无")

    print("\n[4] 需确认只标真正认不出的")
    need = (r.outputs or {}).get("need_confirm") or []
    # 价目表里只有「红富士苹果」「牛奶」→ 其它 3 个（香蕉/扇子骨/鸡）都该标
    need_names = sorted(n["product"] for n in need)
    check("价目表外的商品都标需确认（香蕉/扇子骨/鸡）",
          need_names == sorted(["香蕉", "扇子骨", "鸡"]), str(need_names))
    check("价目表内的商品不标需确认",
          all(n["product"] not in ("红富士苹果", "牛奶") for n in need),
          str(need_names))

    print("\n[5] 口语格式")
    chicken = [o for o in orders if o["product"] == "鸡"]
    check("「要2只鸡」能解析", len(chicken) == 1 and chicken[0]["qty"] == 2,
          str(chicken))
    fanbone = [o for o in orders if "扇子骨" in o["product"]]
    check("「预定扇子骨2片」能解析", len(fanbone) == 1, str(fanbone))
    plus = [o for o in orders if o["buyer"] == "周八"]
    check("「苹果+1箱」能解析", len(plus) == 1, str(plus))

    print("\n[6] 空输入不崩")
    r0 = caps.get("import.group_orders").run(ctx, {"text": ""})
    check("空文本 → ok=False 但不抛异常", r0.ok is False and not r0.error.startswith(
        "Traceback"), str(r0.error))
    r1 = caps.get("import.table").run(ctx, {"csv_text": ""})
    check("空表格 → ok=False", r1.ok is False)

    print("\n[7] CSV 表格导入")
    csv_text = ("客户名,商品,数量,单价,成本,支付方式,是否付款\n"
                "张姐,红富士苹果,2,29.9,20,微信,是\n"
                "李哥,牛奶,3,9,6,现金,是\n"
                "王姨,面包,2,8,5,微信,否")
    r2 = caps.get("import.table").run(ctx, {"csv_text": csv_text})
    check("表格解析成功", r2.ok, r2.error or "")
    mapped = (r2.outputs or {}).get("mapped") or {}
    check("认出客户列", "customer" in mapped, str(mapped))
    check("认出商品列", "product" in mapped, str(mapped))
    check("认出数量列", "qty" in mapped, str(mapped))
    check("认出单价列", "price" in mapped, str(mapped))
    check("认出成本列", "cost" in mapped, str(mapped))
    check("认出付款状态列", "paid" in mapped, str(mapped))

    print("\n[8] 标准化")
    r3 = caps.get("import.normalize").run(ctx, {"rows": (r2.outputs or {}).get("rows")})
    check("标准化成功", r3.ok, r3.error or "")
    orders2 = (r3.outputs or {}).get("orders") or []
    check("出 3 条订单", len(orders2) == 3, str(len(orders2)))
    check("金额算对 59.8",
          any(abs(o["amount"] - 59.8) < 0.01 for o in orders2),
          str([o["amount"] for o in orders2]))
    check("赊账被识别（王姨那条 paid=False）",
          any(o["customer"] == "王姨" and o["paid"] is False for o in orders2),
          str([(o["customer"], o["paid"]) for o in orders2]))
    custs = (r3.outputs or {}).get("customers") or []
    check("出 3 位客户", len(custs) == 3, str(len(custs)))

    print("\n[9] ⛔ 没有成本 → 不报毛利（不虚假乐观）")
    caps2 = CapabilityRegistry()
    caps2.discover()
    g = GateRegistry()
    ag = AgentRegistry(capability_registry=caps2, gate_registry=g)
    ag.load_all()
    orch = Orchestrator(caps2, ag, g, ledger=Ledger())

    no_cost_orders = [{"no": "A1", "product": "苹果", "qty": 2,
                       "amount": 59.8, "cost": 0, "channel": "微信",
                       "paid": True}]
    rec = orch.run("daily_ops", {"orders": no_cost_orders}, tenant="imp_test")
    tot = (rec.outputs or {}).get("totals") or {}
    check("营业额算对", abs((tot.get("revenue") or 0) - 59.8) < 0.01,
          str(tot.get("revenue")))
    check("标记 has_cost=False", tot.get("has_cost") is False, str(tot))
    met = (rec.outputs or {}).get("metrics") or {}
    check("毛利率不是 100%", (met.get("margin") or 0) != 1.0, str(met.get("margin")))
    check("毛利率为 0（不谎报）", (met.get("margin") or 0) == 0,
          str(met.get("margin")))
    summ = (rec.outputs or {}).get("summary") or ""
    check("日报说明缺成本", "毛利待补" in summ, summ[:80])

    print("\n[10] 有成本 → 正常报毛利")
    with_cost = [{"no": "A1", "product": "苹果", "qty": 2, "amount": 59.8,
                  "cost": 40, "channel": "微信", "paid": True}]
    rec2 = orch.run("daily_ops", {"orders": with_cost}, tenant="imp_test2")
    tot2 = (rec2.outputs or {}).get("totals") or {}
    check("has_cost=True", tot2.get("has_cost") is True, str(tot2))
    check("毛利算对 19.8", abs((tot2.get("profit") or 0) - 19.8) < 0.01,
          str(tot2.get("profit")))
    summ2 = (rec2.outputs or {}).get("summary") or ""
    check("日报有毛利", "毛利" in summ2 and "待补" not in summ2, summ2[:80])

    print(f"\n{'='*52}")
    print(f"  通过 {ok} / {ok+fail}")
    for f_ in fails:
        print(f"   ERR {f_}")
    print(f"{'='*52}")
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
