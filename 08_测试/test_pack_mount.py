# -*- coding: utf-8 -*-
"""
平台底座 · A4 行业包挂载体系测试
==================================

覆盖：包扫描 / 三套浅示范包 / 绑定租户 / 权益付费墙 / 启停 / 推荐技能与模板
      / 租户隔离 / 与既有守卫不冲突

用法：python 08_测试/test_pack_mount.py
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


from pack_mount import PackMount, DEMO_PACKS   # noqa: E402


class FakeEnt:
    """
    假权益引擎：只有指定租户有指定权益。

    ⛔ **签名必须与真实引擎一致**：`can(feat, tenant)`
       （2026-11-25 踩坑：真实引擎没有 has()，用错会被静默吞掉
        → 付费墙失效。测试也必须用对签名，才能测出这类问题）
    """

    def __init__(self, allowed: dict[str, set[str]]):
        self.allowed = allowed
        self.checks: list[tuple[str, str]] = []

    def can(self, feat: str, tenant: str = "default") -> bool:
        self.checks.append((tenant, feat))
        return feat in self.allowed.get(tenant, set())


# ═══════════════════════════════════════════════════════════════
section("A4-1 · 包清单与三套浅示范包")
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
    m = PackMount(Path(td) / "pm.sqlite")
    packs = m.list_packs()
    check("扫描到行业包", len(packs) >= 3, str(len(packs)))
    ids = {p["id"] for p in packs}
    check("⛔ 三套浅示范包齐全（美业/餐饮/零售）",
          all(f"pack.{d}" in ids for d in
              ("beauty", "catering", "retail")), str(sorted(ids)))
    demo = [p for p in packs if p["demo"]]
    check("示范包标记正确", len(demo) == 3, str(len(demo)))
    check("包有推荐能力清单",
          all(p["provides"] for p in packs),
          str([p["id"] for p in packs if not p["provides"]]))
    check("包有权益要求",
          all(p["requires"].startswith("feat.pack_") for p in packs),
          str([(p["id"], p["requires"]) for p in packs
               if not p["requires"].startswith("feat.pack_")]))
    m.close()


# ═══════════════════════════════════════════════════════════════
section("A4-2 · 绑定租户 + 权益付费墙（服务端）")
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
    m = PackMount(Path(td) / "pm.sqlite")
    ent = FakeEnt({"T_PRO": {"feat.pack_beauty"}})   # T_PRO 有美业

    # ⛔ 无权益 → 拒绝（服务端）
    r = m.bind("pack.beauty", "T_FREE", entitlement=ent)
    check("⛔ 无权益绑定被拒（付费墙在服务端）",
          r.get("ok") is False and r.get("need_upgrade") is True, str(r))
    check("⛔ 拒绝时给了升级提示",
          "feat.pack_beauty" in (r.get("requires") or ""), str(r))

    # 有权益 → 成功
    r2 = m.bind("pack.beauty", "T_PRO", entitlement=ent)
    check("有权益 → 绑定成功", r2.get("ok") is True, str(r2))
    bound = m.bound_packs("T_PRO")
    check("已挂载包可查", any(p["id"] == "pack.beauty" for p in bound),
          str([p["id"] for p in bound]))

    # ⛔ 绑定后仍未绑定的租户看不到
    bound2 = m.bound_packs("T_OTHER")
    check("⛔ 未绑定租户看不到该包", not bound2, str(bound2))

    # ⛔ 权益校验确实被调用（不是绕过）
    check("⛔ 权益校验被真实调用", len(ent.checks) >= 2, str(ent.checks))
    check("⛔ 权益校验带对了权益位",
          any(c[1] == "feat.pack_beauty" for c in ent.checks),
          str(ent.checks))

    # 重复绑定幂等
    r3 = m.bind("pack.beauty", "T_PRO", entitlement=ent)
    check("重复绑定幂等", r3.get("ok") is True)
    check("绑定数不重复", len(m.bound_packs("T_PRO")) == 1,
          str(len(m.bound_packs("T_PRO"))))

    # 解绑
    m.unbind("pack.beauty", "T_PRO")
    check("解绑后不再挂载", not m.bound_packs("T_PRO"),
          str(m.bound_packs("T_PRO")))

    # ⛔ 不存在的包
    r4 = m.bind("pack.not_exist", "T_PRO", entitlement=ent)
    check("⛔ 不存在的包被拒", r4.get("ok") is False, str(r4))
    m.close()


# ═══════════════════════════════════════════════════════════════
section("A4-3 · 包启停（平台侧）")
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
    m = PackMount(Path(td) / "pm.sqlite")
    ent = FakeEnt({"T1": {"feat.pack_catering"}})

    m.bind("pack.catering", "T1", entitlement=ent)
    check("绑定后 state=bound",
          m.get_pack("pack.catering")["state"] == "bound",
          m.get_pack("pack.catering")["state"])

    # 平台下线
    m.set_pack_enabled("pack.catering", False)
    check("⛔ 下线后 state=retired",
          m.get_pack("pack.catering")["state"] == "retired",
          m.get_pack("pack.catering")["state"])
    r = m.bind("pack.catering", "T2", entitlement=ent)
    check("⛔ 下线的包不能新绑定", r.get("ok") is False, str(r))

    # 重新上线
    m.set_pack_enabled("pack.catering", True)
    check("重新上线后恢复 available/bound",
          m.get_pack("pack.catering")["state"] in ("available", "bound"),
          m.get_pack("pack.catering")["state"])
    m.close()


# ═══════════════════════════════════════════════════════════════
section("A4-4 · 推荐技能与模板")
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
    m = PackMount(Path(td) / "pm.sqlite")
    r = m.recommendations("pack.beauty", tenant="T1")
    check("推荐技能非空", len(r["services"]) > 0, str(r["services"])[:120])
    check("推荐技能带名称",
          all(s.get("name") for s in r["services"]),
          str(r["services"])[:150])

    # 运营可配推荐
    m.set_recommendation("pack.beauty", "service", "beauty.prepaid_card", 10)
    r2 = m.recommendations("pack.beauty", tenant="T1")
    check("运营配置生效",
          any(s["id"] == "beauty.prepaid_card" for s in r2["services"]),
          str([s["id"] for s in r2["services"]]))

    check("推荐返回结构完整",
          "services" in r and "templates" in r, str(r.keys()))
    m.close()


# ═══════════════════════════════════════════════════════════════
section("A4-4b · 权益引擎异常 → fail-closed")
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
    m = PackMount(Path(td) / "pm.sqlite")

    class BadEnt:
        """签名错误的引擎（模拟「用错 API」的真实事故）。"""
        def has(self, tenant, feat):     # ⛔ 没有 can()
            return True
        def can(self, feat, tenant="default"):
            raise AttributeError("no such method")

    class BoomEnt:
        def can(self, feat, tenant="default"):
            raise RuntimeError("engine down")

    r = m.bind("pack.beauty", "T1", entitlement=BadEnt())
    check("⛔ 权益引擎签名错误 → 拒绝（不放行）",
          r.get("ok") is False, str(r)[:120])
    r2 = m.bind("pack.beauty", "T2", entitlement=BoomEnt())
    check("⛔ 权益引擎抛异常 → 拒绝（不放行）",
          r2.get("ok") is False, str(r2)[:120])
    m.close()


# ═══════════════════════════════════════════════════════════════
section("A4-5 · 统计与租户隔离")
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
    m = PackMount(Path(td) / "pm.sqlite")
    ent = FakeEnt({"A": {"feat.pack_beauty"}, "B": {"feat.pack_catering"}})
    m.bind("pack.beauty", "A", entitlement=ent)
    m.bind("pack.catering", "B", entitlement=ent)
    st = m.stats()
    check("统计可用", st["total_packs"] >= 3, str(st["total_packs"]))
    check("⛔ 统计含绑定租户数", st["bound_tenants"] == 2,
          str(st["bound_tenants"]))
    check("统计含示范包数", st["demo_packs"] == 3, str(st["demo_packs"]))

    # ⛔ A 的清单里不显示 B 的绑定详情
    la = m.list_packs("A")
    check("⛔ 租户视角只标自己的绑定",
          all(p["bound_to_me"] is False or p["id"] == "pack.beauty"
              for p in la),
          str([(p["id"], p["bound_to_me"]) for p in la]))
    m.close()


# ═══════════════════════════════════════════════════════════════
print(f"\n{'=' * 64}")
print(f"通过 {len(PASS)}  失败 {len(FAIL)}")
if FAIL:
    print("\n失败明细：")
    for n, d in FAIL:
        print(f"  ❌ {n}" + (f"  → {d}" if d else ""))
print("=" * 64)
sys.exit(1 if FAIL else 0)
