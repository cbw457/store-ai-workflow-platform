# -*- coding: utf-8 -*-
"""
订阅 / 权益 / 插件 / 开放 API 测试
====================================

⛔ 为什么单独测（2026-11-24 实测踩到）
──────────────────────────────────────
权益系统最危险的失败模式是「**看起来在工作，其实没拦**」：
   · 配额上限 60，但同一秒内多次调用覆盖同一个桶 → 扣 200 次都不拦
   · 档位看起来是 pro，但 effective_plan() 因过期降级 → 付费功能用不了
   · 能力被隐藏了，但直接调 API 还能用 → 付费墙形同虚设

所以这里**专门测「拦得住」**，而不是「功能能用」。
"""

import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "01_平台核心"))

from entitlements import (PLANS, PLAN_ORDER, Entitlement, EntitlementStore,
                          capability_entitlement, plan_rank)
from openapi import ApiKeyStore, RateLimiter, WebhookStore
from plugins import Pack, PackStore, PluginManager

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
    tmp = Path(tempfile.mkdtemp(prefix="sgai_ent_"))
    store = EntitlementStore(db_path=tmp / "ent.db")
    ent = Entitlement(store)

    # ══ 1. 档位结构 ══
    print("\n[1] 档位结构")
    # ⭐ 2026-11-25 P1：新增「品牌定制包」中间档（pro 之上、chain 之下）
    check("有 5 个档位", len(PLANS) == 5, str(list(PLANS)))
    check("档位顺序正确",
          PLAN_ORDER == ["free", "basic", "pro", "brand", "chain"],
          str(PLAN_ORDER))
    # 铁律①：免费版必须真的有基础能力
    for f in ("feat.run_basic", "feat.poster", "feat.copywriting",
              "feat.compliance", "feat.knowledge", "feat.feedback"):
        check(f"免费版含 {f}", PLANS["free"]["features"].get(f) is True)
    # 铁律②：付费档不能比免费档更少
    for higher in ("basic", "pro", "brand", "chain"):
        missing = [f for f, v in PLANS["free"]["features"].items()
                   if v and not PLANS[higher]["features"].get(f)]
        check(f"{higher} 档不缺失免费版能力", not missing, str(missing))

    # ══ 2. 配额拦截 ══
    print("\n[2] 配额拦截（核心：必须真拦得住）")
    lim = ent.limit("quota.runs_month", "t1")
    check("免费版有 runs 配额", lim == 60, f"limit={lim}")
    rejected_at = None
    for i in range(lim + 50):
        if not ent.consume("quota.runs_month", 1, "t1"):
            rejected_at = i + 1
            break
    check("超额后被拦下", rejected_at is not None, "扣了 110 次都没拦")
    check("拦截点在上限+1", rejected_at == lim + 1,
          f"第 {rejected_at} 次被拦，期望 {lim + 1}")
    check("已用数等于上限", ent.used("quota.runs_month", "t1") == lim,
          f"used={ent.used('quota.runs_month', 't1')}")
    check("剩余为 0", ent.remaining("quota.runs_month", "t1") == 0)
    # ⛔ 同一秒内连续调用必须累加（不能覆盖同一个桶）
    used_before = ent.used("quota.runs_month", "t2")
    for _ in range(20):
        ent.consume("quota.runs_month", 1, "t2")
    used_after = ent.used("quota.runs_month", "t2")
    check("同秒多次调用累加不丢失", used_after - used_before == 20,
          f"before={used_before} after={used_after}")

    # ══ 3. 权益判定 ══
    print("\n[3] 权益判定")
    check("免费版没有 insight", ent.can("feat.insight", "t1") is False)
    check("免费版没有 open_api", ent.can("feat.open_api", "t1") is False)
    store.set_plan("t3", "pro")
    check("pro 有 insight", ent.can("feat.insight", "t3") is True)
    check("pro 有 open_api", ent.can("feat.open_api", "t3") is True)
    check("pro 没有 multi_store", ent.can("feat.multi_store", "t3") is False)
    store.set_plan("t4", "chain")
    check("chain 有 multi_store", ent.can("feat.multi_store", "t4") is True)

    # ══ 4. 过期降级（铁律：不锁死）══
    print("\n[4] 过期降级")
    store.set_plan("t5", "pro", expires_at=time.time() - 10)
    check("过期后降级到 free", ent.plan_of("t5") == "free",
          f"plan={ent.plan_of('t5')}")
    check("过期后付费功能失效", ent.can("feat.insight", "t5") is False)
    check("过期后基础功能仍在", ent.can("feat.poster", "t5") is True)
    check("过期后仍可跑（不锁死）", ent.limit("quota.runs_month", "t5") == 60)

    # ══ 5. 能力→权益映射 ══
    print("\n[5] 能力→权益映射")
    check("collector 需要 feat.collector",
          capability_entitlement("collector.group_read") == "feat.collector")
    check("insight 需要 feat.insight",
          capability_entitlement("insight.sales_context") == "feat.insight")
    check("普通能力无付费墙",
          capability_entitlement("copywriting.variant_copy") is None)
    check("poster 无付费墙", capability_entitlement("poster.layered_poster") is None)

    # ══ 6. 开放 API ══
    print("\n[6] 开放 API")
    ks = ApiKeyStore(db_path=tmp / "ent.db")
    k, raw = ks.create("shop1", "收银台")
    check("生成密钥", raw.startswith("sgai_"))
    got, why = ks.verify(raw)
    check("密钥可验证", bool(got), why)
    bad, why2 = ks.verify("sgai_wrong")
    check("错误密钥被拒", bad is None, why2)
    check("列表不返回明文",
          "sgai_" not in str(ks.list("shop1")) or
          all("••••" in x["display"] for x in ks.list("shop1")))
    ks.revoke(k.id, "shop1")
    gone, _ = ks.verify(raw)
    check("吊销后失效", gone is None)

    print("\n[7] 限流（令牌桶）")
    rl = RateLimiter()
    allowed = sum(1 for _ in range(30) if rl.allow("k1", 20)[0])
    check("20 次/分钟上限生效", allowed == 20, f"allowed={allowed}")
    ok2, wait = rl.allow("k1", 20)
    check("超限返回等待秒数", (not ok2) and wait > 0, f"ok={ok2} wait={wait}")

    print("\n[8] Webhook 签名")
    ws = WebhookStore(db_path=tmp / "ent.db")
    w = ws.create("shop1", "https://example.com/h", ["run.done"])
    body = '{"event":"run.done"}'
    hdr = WebhookStore.sign(w.secret, body, str(int(time.time())))
    valid, why3 = WebhookStore.verify(w.secret, body, hdr)
    check("签名可验证", valid, why3)
    bad2, why4 = WebhookStore.verify("wrong_secret", body, hdr)
    check("错密钥验签失败", bad2 is False, why4)
    old_hdr = WebhookStore.sign(w.secret, body, str(int(time.time()) - 9999))
    bad3, why5 = WebhookStore.verify(w.secret, body, old_hdr)
    check("过期时间戳被拒（防重放）", bad3 is False, why5)

    # ══ 9. 插件 ══
    print("\n[9] 插件与行业包")
    pm = PluginManager(root=tmp / "plugins")
    r = pm.discover()
    check("插件扫描不报错", r["ok"], str(r["errors"])[:200])
    check("扫到内置能力包", r["count"] >= 6, f"count={r['count']}")
    ps = PackStore(data_dir=tmp)
    # ⛔ 目录现在是「内置扫描 + 已保存 json」合并（2026-11-24 实测踩到：
    #    只读 json → 没手动跑过 install_catalog → 商家看到空目录）
    #    → 所以初始就应该有内置包（pack.fresh）
    check("初始就能看到内置包（不用手动初始化）",
          any(p.id == "pack.fresh" for p in ps.catalog()),
          str([p.id for p in ps.catalog()]))
    n0 = len(ps.catalog())
    ps.save_catalog([Pack(id="pack.fruit", name="生鲜品控包",
                          requires="basic",
                          includes=["fruit.quality"],
                          entitlements=["pack.fruit"])])
    check("可售包已保存（且保留内置包）", len(ps.catalog()) == n0 + 1,
          f"{n0} → {len(ps.catalog())}")
    check("未购买时 not owned", ps.is_owned("pack.fruit") is False)
    ps.own("pack.fruit", months=1)
    check("购买后 owned", ps.is_owned("pack.fruit") is True)
    check("购买后 snapshot 能读到目录",
          any(p["id"] == "pack.fruit" for p in ps.snapshot()["catalog"]),
          str([p["id"] for p in ps.snapshot()["catalog"]]))
    # ⭐ 关键机制：行业包能独立解锁功能，不受订阅档位限制
    from entitlements import Entitlement as _E
    e2 = _E(EntitlementStore(db_path=tmp / "ent.db"))
    e2.store.set_plan("packtenant", "free")
    sub = e2.store.get("packtenant")
    sub.extra_features = {"feat.pack_fresh": True}
    e2.store.save(sub)
    check("⭐ 免费档也能因买了包而解锁功能",
          e2.can("feat.pack_fresh", "packtenant") is True)
    check("没买包的租户仍没有该权益",
          e2.can("feat.pack_fresh", "other") is False)

    print(f"\n{'='*52}")
    print(f"  通过 {ok} / {ok+fail}")
    for f_ in fails:
        print(f"   ERR {f_}")
    print(f"{'='*52}")
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
