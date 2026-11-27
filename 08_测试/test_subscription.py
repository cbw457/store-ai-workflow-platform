# -*- coding: utf-8 -*-
"""
订阅 · 试用 · 特权内推码测试
=============================

覆盖：
  ① 基础套餐 29 元/月 + 7 天试用（一次性）
  ② 行业包单独定价 + 单独 7 天试用
  ③ 订阅总额 = 基础 + 已购包
  ④ 特权内推码（每日更换 / 一次性 / 全能力 / 防重放）
  ⑤ 到期自动回落

用法：python 08_测试/test_subscription.py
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


from subscription import (SubscriptionManager, BASE_PRICE, BASE_TRIAL_DAYS,  # noqa
                          PACK_TRIAL_DAYS, INVITE_TRIAL_DAYS, PACK_PRICES)


# ═══════════════════════════════════════════════════════════════
section("① 基础套餐 + 7 天试用")
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
    sm = SubscriptionManager(Path(td) / "s.sqlite")
    check("⭐ 基础价 29 元/月", BASE_PRICE == 29, str(BASE_PRICE))
    check("基础试用 7 天", BASE_TRIAL_DAYS == 7, str(BASE_TRIAL_DAYS))

    r = sm.subscribe("T1", "basic", trial=True)
    check("订阅成功", r.get("ok") is True, str(r))
    check("⭐ 有试用截止时间", r.get("trial_until", 0) > time.time())
    sub = sm.get("T1")
    check("⭐ 试用生效标记", sub.trial_until > time.time() and
          sub.trial_kind == "base", f"{sub.trial_until}/{sub.trial_kind}")
    d = sub.to_dict()
    check("返回里有试用剩余天数", d["trial_active"] is True and
          d["trial_days_left"] == 7, str(d["trial_days_left"]))

    # ⛔ 试用一次性（再订阅不给试用）
    r2 = sm.subscribe("T1", "basic", trial=True)
    check("⭐ 试用一次性（第二次不给试用）", r2.get("trial") is False, str(r2))
    check("订阅本身照常", r2.get("ok") is True)

    # ⛔ 不同租户各自有试用
    sm.subscribe("T2", "basic", trial=True)
    check("不同租户各有试用",
          sm.get("T2").trial_until > time.time(), "T2 没试用")
    sm.close()


# ═══════════════════════════════════════════════════════════════
section("② 行业包单独定价 + 单独 7 天试用")
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
    sm = SubscriptionManager(Path(td) / "s.sqlite")
    check("⭐ 美业包单独定价 10 元", PACK_PRICES.get("pack.beauty") == 10,
          str(PACK_PRICES.get("pack.beauty")))
    check("包试用 7 天", PACK_TRIAL_DAYS == 7, str(PACK_TRIAL_DAYS))

    r = sm.subscribe_pack("T1", "pack.beauty", trial=True)
    check("包订阅成功", r.get("ok") is True, str(r))
    check("⭐ 包有独立试用", r.get("trial_until", 0) > time.time(), str(r))
    sub = sm.get("T1")
    check("已购包可查", len(sub.packs) == 1 and
          sub.packs[0]["pack_id"] == "pack.beauty", str(sub.packs))
    check("⭐ 包试用到期前有效", sub.packs[0]["active"] is True)

    # ⛔ 同一包试用一次性
    r2 = sm.subscribe_pack("T1", "pack.beauty", trial=True)
    check("⭐ 同一包试用一次性", r2.get("trial") is False, str(r2))
    # ⛔ 不同包各自有试用
    r3 = sm.subscribe_pack("T1", "pack.catering", trial=True)
    check("⭐ 不同包各有试用", r3.get("trial") is True, str(r3))

    # ⛔ 未知包拒绝
    r4 = sm.subscribe_pack("T1", "pack.not_exist")
    check("⛔ 未知包被拒", r4.get("ok") is False, str(r4))
    sm.close()


# ═══════════════════════════════════════════════════════════════
section("③ 订阅总额 = 基础 + 已购包")
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
    sm = SubscriptionManager(Path(td) / "s.sqlite")
    sm.subscribe("T1", "basic")
    sm.subscribe_pack("T1", "pack.beauty")
    q = sm.quote("T1")
    check("⭐ 基础 29 + 美业 10 = 39",
          q["total"] == 39.0, str(q["total"]))
    check("分项可见", q["base_price"] == 29.0 and
          q["current_packs"].get("pack.beauty") == 10.0, str(q))

    # 报价含拟加包
    q2 = sm.quote("T1", ["pack.retail"])
    check("报价含拟加包", q2["adding"].get("pack.retail") == 10.0 and
          q2["total"] == 49.0, str(q2["total"]))

    # 定价清单公开
    pr = sm.pricing()
    check("⭐ 定价清单可查", pr["base"]["price"] == 29 and
          len(pr["packs"]) >= 3, str(pr["base"]))
    check("定价清单含公式", "基础订阅价" in pr["formula"], pr["formula"])
    check("定价清单含示例", pr["example"]["total"] == 39,
          str(pr["example"]))
    sm.close()


# ═══════════════════════════════════════════════════════════════
section("④ 特权内推码（动态 · 每日更换 · 一次性）")
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
    sm = SubscriptionManager(Path(td) / "s.sqlite")
    check("内推试用 7 天", INVITE_TRIAL_DAYS == 7, str(INVITE_TRIAL_DAYS))

    # 签发
    iss = sm.issue_code(max_uses=0, note="首发体验")
    code = iss["code"]
    check("⭐ 签发成功", iss.get("ok") is True and len(code) == 8, str(iss))
    check("⭐ 码每天不同（用不同日期盐）",
          sm.daily_code("2026-01-01") != sm.daily_code("2026-01-02"),
          "两天码相同")
    check("⭐ 同日签发返回同一个码",
          sm.issue_code()["code"] == code, "同日码不同")

    # 使用
    r = sm.redeem_invite("T1", code)
    check("⭐ 使用成功", r.get("ok") is True, str(r))
    check("⭐ 解锁全部能力（升到最高档）",
          sm.get("T1").plan == "chain", sm.get("T1").plan)
    check("⭐ 试用 7 天", r.get("trial_days") == 7, str(r))

    # ⛔ 同一租户不能用第二次
    r2 = sm.redeem_invite("T1", code)
    check("⛔ 同租户不可重复使用",
          r2.get("ok") is False and "限一次" in r2.get("error", ""), str(r2))

    # ⛔ 无效码
    r3 = sm.redeem_invite("T2", "BADCODE1")
    check("⛔ 无效码被拒", r3.get("ok") is False, str(r3))
    # ⛔ 空码
    r4 = sm.redeem_invite("T2", "")
    check("⛔ 空码被拒", r4.get("ok") is False, str(r4))
    # ⛔ 空 tenant
    r5 = sm.redeem_invite("", code)
    check("⛔ 空 tenant 被拒", r5.get("ok") is False, str(r5))

    # ⛔ 旧日期的码失效
    old = sm.issue_code(day="2020-01-01")["code"]
    r6 = sm.redeem_invite("T3", old)
    check("⛔ 昨天的码今天失效",
          r6.get("ok") is False and "过期" in r6.get("error", ""), str(r6))

    # ⛔ 撤销后失效
    sm.issue_code()
    c2 = sm.daily_code()
    sm.revoke_code(c2)
    r7 = sm.redeem_invite("T4", c2)
    check("⛔ 撤销的码失效", r7.get("ok") is False, str(r7))
    # 恢复（后续限额测试要用今天的码）
    sm._c().execute("UPDATE invite_codes SET revoked=0 WHERE code=?", (c2,))
    sm._c().commit()

    # ⛔ 使用次数上限
    #   ⚠️ **每日只有一个码**（动态码的设计）→ 上一段已把今天的码撤销
    #   → 限额测试必须用**另一个日期**的码
    #   （但 redeem 会校验"必须是今天"→ 所以这里直接改库模拟限额状态）
    sm.issue_code()
    c3 = sm.daily_code()
    sm._c().execute("UPDATE invite_codes SET max_uses=1, used_count=0, "
                    "revoked=0 WHERE code=?", (c3,))
    sm._c().commit()
    ra = sm.redeem_invite("T5", c3)
    check("⭐ 限额内可用", ra.get("ok") is True, str(ra))
    rb = sm.redeem_invite("T6", c3)
    check("⛔ 超限额被拒", rb.get("ok") is False and
          "用完" in rb.get("error", ""), str(rb))

    # 码列表
    lst = sm.list_codes()
    check("码列表可查", len(lst) >= 1, str(len(lst)))
    check("列表标出今天的码",
          any(c["today"] for c in lst), str([c["day"] for c in lst]))
    sm.close()


# ═══════════════════════════════════════════════════════════════
section("⑤ 到期自动回落")
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
    sm = SubscriptionManager(Path(td) / "s.sqlite")
    sm.subscribe("T1", "basic", trial=True)
    # 手动把过期时间往前拨
    sm._c().execute("UPDATE subscriptions SET expires_at=?, trial_until=? "
                    "WHERE tenant='T1'", (time.time() - 10, time.time() - 10))
    sm._c().commit()
    sub = sm.get("T1")
    check("⭐ 过期后回落免费版", sub.plan == "free", sub.plan)
    check("过期后试用失效", sub.trial_until == 0, str(sub.trial_until))

    # 包到期也不生效
    sm.subscribe_pack("T1", "pack.beauty")
    sm._c().execute("UPDATE pack_subscriptions SET expires_at=? "
                    "WHERE tenant='T1'", (time.time() - 10,))
    sm._c().commit()
    check("⭐ 过期的包不生效", len(sm.get("T1").packs) == 0,
          str(sm.get("T1").packs))
    sm.close()


# ═══════════════════════════════════════════════════════════════
print(f"\n{'=' * 64}")
print(f"通过 {len(PASS)}  失败 {len(FAIL)}")
if FAIL:
    print("\n失败明细：")
    for n, d in FAIL:
        print(f"  ❌ {n}" + (f"  → {d}" if d else ""))
print("=" * 64)
sys.exit(1 if FAIL else 0)
