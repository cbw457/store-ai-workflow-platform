# -*- coding: utf-8 -*-
"""
一键导入 · 真实脏数据压力测试
================================

⛔ 为什么必须测这个（2026-11-24 自查发现的最高风险）
------------------------------------------------------
商家是**直接把群聊复制过来**的，不是整理过的数据。
真实群里有什么？
  · 撤回消息、表情、@所有人、系统提示
  · 群公告、配送说明、接龙规则
  · 时间戳、回复引用
  · 数字带单位/符号/空格
  · 同一个人发好几条
  · 有人只发「+1」不带名字
  · 空行、乱码、超长文本

→ 如果解析器在这些输入下崩了或乱认，
  商家第一次用就放弃了 → 整个「一键导入」白做

⭐ 本测试的目标：**永不抛异常、永不乱认金额**
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "01_平台核心"))

from capability import CapabilityRegistry, RunContext  # noqa: E402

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


# ═════════════════════════════════════════════════════════════════
#  脏数据样本（都是真实群聊里会出现的东西）
# ═════════════════════════════════════════════════════════════════
DIRTY = {
    "纯表情": "🥰🥰🥰\n👍\n🌈🌈",
    "撤回和系统消息": ("微信群消息\n"
                   "张三 苹果2箱\n"
                   "李四 撤回了一条消息\n"
                   "王五 加入了群聊\n"
                   "赵六 邀请了孙七\n"
                   "孙八 领取了红包\n"),
    "群公告和规则": ("接龙规则\n"
                 "1. 本群只接同品类\n"
                 "2. 群里接龙，每人限购5箱\n"
                 "配送：送货上门，满50免运费\n"
                 "自提点：小区东门\n"
                 "截止今晚9点\n"
                 "张三 苹果2箱\n"),
    "带时间戳": ("10:23\n张三 苹果2箱\n"
              "10:24 李四 牛奶1箱\n"
              "10:25 王五 苹果1箱"),
    "空格和符号": ("张三 苹果 2 箱\n"
               "李四：牛奶 1箱\n"
               "王五 苹果2箱.\n"
               "赵六 苹果 x 2 箱"),
    "重复上报": ("张三 苹果2箱\n"
              "张三 苹果2箱\n"
              "张三 苹果2箱\n"),
    "只有加一": "+1\n+1\n+2\n",
    "空行和空白": ("\n\n   \n\n张三 苹果2箱\n\n\n李四 牛奶1箱\n   \n"),
    "价格符号": ("张三 苹果2箱 29.9元\n"
              "李四 牛奶1箱 ¥9\n"
              "王五 苹果1箱 29.9"),
    "数字带小数": "张三 苹果2.5箱\n李四 牛奶1.5箱",
    "超长文本": ("张三" + "很长的备注" * 500 + " 苹果2箱\n"
              "李四 牛奶1箱"),
    "混合多个商品多单位": "张三 苹果2箱 牛奶3瓶 香蕉5斤 鸡蛋1盒",
    "同一人多种写法": "张三 苹果2箱\n张三：牛奶1箱\n张三 苹果 3 箱",
    "英文和数字混排": "Apple 2箱\n张三 iPhone15 1台\nBob 3个",
    "全是数字": "12345\n67890\n",
    "特殊符号": "@全体成员 苹果2箱\n#接龙 牛奶1箱\n***苹果3箱***",
    "emoji夹在中间": "张三 🍎苹果2箱🍎 牛奶1箱",
    "没有商品的数字": "张三 2箱\n李四 3个",
    "HTML和标签": "<br>张三 苹果2箱<br>\n<b>李四</b> 牛奶1箱",
    "单字符": "a\n1\n。\n",
    "纯数字单价": "张三 苹果2 29.9\n李四 牛奶1 9",
    "两个词连着": "张三苹果2箱\n李四牛奶1箱",
    "中文数字": "张三 苹果两箱\n李四 牛奶一箱",
    "繁简混排": "张三 蘋果2箱\n李四 牛奶1箱",
}


def main():
    caps = CapabilityRegistry()
    res = caps.discover()
    ctx = RunContext()
    ctx.run_id = "dirtytest01"

    print("=== 一键导入 · 脏数据压力测试 ===\n")

    print("[1] 能力加载")
    check("零加载错误", len(res["errors"]) == 0, str(res["errors"])[:150])

    cap = caps.get("import.group_orders")
    check("接龙能力存在", cap is not None)

    print("\n[2] 脏数据不崩 + 不产生离谱金额")
    for name, text in DIRTY.items():
        try:
            r = cap.run(ctx, {"text": text,
                             "products": [{"name": "红富士苹果", "price": 29.9},
                                          {"name": "牛奶", "price": 9}]})
        except Exception as e:
            check(f"「{name}」不抛异常", False, f"{type(e).__name__}: {e}")
            continue

        if not r.ok:
            # 允许「拒绝解析」，但不允许崩
            check(f"「{name}」优雅降级（不崩）", True)
            continue

        outs = r.outputs or {}
        orders = outs.get("group_orders") or []

        # 金额不能离谱（单价 29.9 × 数量）
        bad_amount = []
        for o in orders:
            try:
                qty = float(o.get("qty") or 0)
                amt = float(o.get("amount") or 0)
            except (TypeError, ValueError):
                bad_amount.append(o)
                continue
            if qty < 0 or qty > 10000:
                bad_amount.append(o)
            if amt < 0 or amt > 100000:
                bad_amount.append(o)
        check(f"「{name}」金额不离谱（{len(orders)} 条）", not bad_amount,
              str(bad_amount[:2]))

        # 数量不能是负数或 NaN
        bad_qty = [o for o in orders
                   if not isinstance(o.get("qty"), (int, float))
                   or o.get("qty") is None
                   or (isinstance(o.get("qty"), float)
                       and o["qty"] != o["qty"])]
        check(f"「{name}」数量合法", not bad_qty, str(bad_qty[:2]))

    print("\n[3] 关键场景：真数据必须仍然认对")
    # 群公告不能被当成订单
    r = cap.run(ctx, {"text": ("接龙规则\n"
                           "1. 每人限购5箱\n"
                           "配送：送货上门\n"
                           "张三 苹果2箱\n"),
                     "products": [{"name": "红富士苹果", "price": 29.9}]})
    orders = (r.outputs or {}).get("group_orders") or []
    check("群公告不当成订单（只有 1 条）", len(orders) == 1, str(len(orders)))
    check("规则句（限购5箱）没被当订单",
          all("限购" not in o["product"] for o in orders),
          str([o["product"] for o in orders]))
    check("群公告没被当买家", all(o["buyer"] != "配送" for o in orders),
          str([o["buyer"] for o in orders]))

    # 重复上报要去重
    r2 = cap.run(ctx, {"text": "张三 苹果2箱\n张三 苹果2箱\n张三 苹果2箱\n",
                       "products": [{"name": "红富士苹果", "price": 29.9}]})
    o2 = (r2.outputs or {}).get("group_orders") or []
    check("同一人重复上报只算一次", len(o2) == 1, str(len(o2)))

    # 空行不影响
    r3 = cap.run(ctx, {"text": "\n\n  \n张三 苹果2箱\n\n\n李四 牛奶1箱\n",
                       "products": [{"name": "红富士苹果", "price": 29.9},
                                    {"name": "牛奶", "price": 9}]})
    o3 = (r3.outputs or {}).get("group_orders") or []
    check("空行不影响解析（2 条）", len(o3) == 2, str(len(o3)))

    # 时间戳要被剥掉
    r4 = cap.run(ctx, {"text": "10:23\n张三 苹果2箱\n10:24 李四 牛奶1箱\n",
                       "products": [{"name": "红富士苹果", "price": 29.9},
                                    {"name": "牛奶", "price": 9}]})
    o4 = (r4.outputs or {}).get("group_orders") or []
    check("时间戳被剥掉（2 条）", len(o4) == 2, str(len(o4)))
    check("买家名不含时间戳",
          all(":" not in o["buyer"] for o in o4),
          str([o["buyer"] for o in o4]))

    print("\n[4] 极大规模不超时")
    big = "\n".join(f"用户{i} 苹果{i%5+1}箱" for i in range(2000))
    import time
    t0 = time.time()
    r5 = cap.run(ctx, {"text": big, "products": [{"name": "红富士苹果",
                                          "price": 29.9}]})
    el = time.time() - t0
    check(f"2000 行接龙 < 10 秒（实际 {el:.1f}s）", el < 10, f"{el:.1f}s")
    check("2000 行全部解析",
          len((r5.outputs or {}).get("group_orders") or []) == 2000,
          str(len((r5.outputs or {}).get("group_orders") or [])))

    print("\n[5] CSV 脏数据")
    tbl = caps.get("import.table")
    for name, csv_text in [
        ("空行多", "a,b,c\n\n\n1,2,3\n\n"),
        ("列数不一致", "客户,商品,数量\n张,苹果,2\n李,牛奶\n"),
        ("只有表头", "客户,商品,数量\n"),
        ("有引号", '客户,商品,数量\n"张,三",苹果,2\n'),
        ("分号分隔", "客户;商品;数量\n张;苹果;2\n"),
        ("制表符", "客户\t商品\t数量\n张\t苹果\t2\n"),
        ("完全乱码", "!!!@@@###\n$$$%%%\n"),
    ]:
        try:
            rr = tbl.run(ctx, {"csv_text": csv_text})
            check(f"CSV「{name}」不崩", True)
        except Exception as e:
            check(f"CSV「{name}」不崩", False, f"{type(e).__name__}: {e}")

    print(f"\n{'='*52}")
    print(f"  通过 {ok} / {ok+fail}")
    for f_ in fails:
        print(f"   ERR {f_}")
    print(f"{'='*52}")
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
