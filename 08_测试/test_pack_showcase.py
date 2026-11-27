# -*- coding: utf-8 -*-
"""
行业包专属视图测试（预览 · 选购）
==================================

覆盖：
  ① 集市（包名/图标/简介/能力预览/价格/状态标签）
  ② 详情（工具/模板/能力）
  ③ **付费墙**：free 档直接拦截；基础付费档才能叠加购买
  ④ 试用（付费档专属，7 天）
  ⑤ 单包独立定价

用法：python 08_测试/test_pack_showcase.py
"""

from __future__ import annotations

import sys
import tempfile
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


from pack_showcase import PackShowcase   # noqa: E402
from subscription import SubscriptionManager, PACK_PRICES   # noqa: E402
from pack_mount import PackMount          # noqa: E402


# ═══════════════════════════════════════════════════════════════
section("① 集市 + ② 详情")
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
    sm = SubscriptionManager(Path(td) / "s.sqlite")
    pm = PackMount(Path(td) / "pm.sqlite")
    sc = PackShowcase(mount=pm, subscription=sm)

    m = sc.market("T1")
    check("集市有全部包", len(m["items"]) >= 11, str(len(m["items"])))
    it = m["items"][0]
    check("⭐ 卡片有包名/图标/简介",
          it["name"] and it["icon"] and it["summary"], str(it)[:120])
    check("⭐ 卡片有能力预览", it["capability_count"] >= 1,
          str(it["capability_count"]))
    check("⭐ 卡片有价格", it["price"] == 10.0, str(it["price"]))
    check("⭐ 卡片有状态标签", it["state"]["label"] in
          ("已开通", "试用中", "未解锁"), it["state"]["label"])
    check("⭐ free 档标记为非付费", m["is_paid_plan"] is False)

    d = sc.detail("pack.beauty", "T1")
    check("详情可取", d.get("ok") is True, str(d)[:120])
    check("⭐ 详情有中文能力名",
          all(c["name"] and not c["name"].startswith("beauty.")
              for c in d["capabilities"]),
          str([c["name"] for c in d["capabilities"]])[:120])
    check("⭐ 详情有能力说明",
          all(c["desc"] for c in d["capabilities"]),
          str([c["desc"][:20] for c in d["capabilities"]])[:100])
    check("详情有模板", len(d["templates"]) >= 1, str(len(d["templates"])))
    check("详情有价格与试用天数",
          d["price"] == 10.0 and d["trial_days"] == 7,
          f"{d['price']}/{d['trial_days']}")
    sm.close(); pm.close()


# ═══════════════════════════════════════════════════════════════
section("③ 付费墙：free 档拦截")
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
    sm = SubscriptionManager(Path(td) / "s.sqlite")
    pm = PackMount(Path(td) / "pm.sqlite")
    sc = PackShowcase(mount=pm, subscription=sm)

    # ⛔ free 档买包 → 拦截
    r = sc.buy("pack.beauty", "T1")
    check("⭐ free 档买包被拦截", r.get("ok") is False, str(r))
    check("⭐ 拦截时标记需升级", r.get("need_upgrade") is True, str(r))
    check("⭐ 拦截文案说清要先订阅基础套餐",
          "基础套餐" in (r.get("error") or ""), str(r.get("error")))

    # ⛔ free 档试用 → 也拦截
    r2 = sc.buy("pack.beauty", "T1", trial=True)
    check("⭐ free 档试用也被拦", r2.get("ok") is False, str(r2))

    # 状态里也标出不可买
    st = sc._state("pack.beauty", "T1")
    check("⭐ 状态标出不可买", st["can_buy"] is False and
          st["can_trial"] is False, str(st))
    check("⭐ 状态给了解释", bool(st["block_reason"]), st["block_reason"])
    sm.close(); pm.close()


# ═══════════════════════════════════════════════════════════════
section("③b 基础付费档 → 可叠加购买")
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
    sm = SubscriptionManager(Path(td) / "s.sqlite")
    pm = PackMount(Path(td) / "pm.sqlite")
    sc = PackShowcase(mount=pm, subscription=sm)
    sm.subscribe("T1", "basic", trial=True)

    st = sc._state("pack.beauty", "T1")
    check("⭐ 付费档可买", st["can_buy"] is True, str(st))
    check("⭐ 付费档可试用", st["can_trial"] is True)

    r = sc.buy("pack.beauty", "T1", trial=True)
    check("⭐ 付费档买包成功", r.get("ok") is True, str(r))
    st2 = sc._state("pack.beauty", "T1")
    check("⭐ 买后状态=已开通", st2["subscribed"] is True, str(st2["label"]))
    check("⭐ 买后显示试用中", st2["trial_active"] is True, str(st2["label"]))
    check("⭐ 试用剩余天数正确", st2["trial_days_left"] == 7,
          str(st2["trial_days_left"]))

    # ⛔ 重复买 → 拒绝
    r2 = sc.buy("pack.beauty", "T1")
    check("⛔ 重复买被拒", r2.get("ok") is False, str(r2))

    # ⛔ 未订阅的包 → 状态是未解锁
    st3 = sc._state("pack.catering", "T1")
    check("⭐ 没买的包标未解锁", st3["subscribed"] is False, str(st3["label"]))
    sm.close(); pm.close()


# ═══════════════════════════════════════════════════════════════
section("④ 单包独立定价")
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
    sm = SubscriptionManager(Path(td) / "s.sqlite")
    pm = PackMount(Path(td) / "pm.sqlite")
    sc = PackShowcase(mount=pm, subscription=sm)
    sm.subscribe("T1", "basic")
    # 改一个包的价格
    import subscription as _sub
    old = _sub.PACK_PRICES["pack.beauty"]
    _sub.PACK_PRICES["pack.beauty"] = 25
    try:
        d = sc.detail("pack.beauty", "T1")
        check("⭐ 单包可独立改价", d["price"] == 25.0, str(d["price"]))
        m = sc.market("T1")
        beauty = [x for x in m["items"] if x["id"] == "pack.beauty"][0]
        check("⭐ 集市价格同步", beauty["price"] == 25.0, str(beauty["price"]))
        other = [x for x in m["items"] if x["id"] == "pack.catering"][0]
        check("⭐ 其它包不受影响", other["price"] == 10.0, str(other["price"]))
    finally:
        _sub.PACK_PRICES["pack.beauty"] = old
    sm.close(); pm.close()


# ═══════════════════════════════════════════════════════════════
section("⑤ 叠加总价")
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
    sm = SubscriptionManager(Path(td) / "s.sqlite")
    pm = PackMount(Path(td) / "pm.sqlite")
    sc = PackShowcase(mount=pm, subscription=sm)
    sm.subscribe("T1", "basic")
    sc.buy("pack.beauty", "T1")
    q = sm.quote("T1")
    check("⭐ 基础 29 + 美业 10 = 39", q["total"] == 39.0, str(q["total"]))
    sm.close(); pm.close()


# ═══════════════════════════════════════════════════════════════
print(f"\n{'=' * 64}")
print(f"通过 {len(PASS)}  失败 {len(FAIL)}")
if FAIL:
    print("\n失败明细：")
    for n, d in FAIL:
        print(f"  ❌ {n}" + (f"  → {d}" if d else ""))
print("=" * 64)
sys.exit(1 if FAIL else 0)
