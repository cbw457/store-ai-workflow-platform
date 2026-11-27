# -*- coding: utf-8 -*-
"""
验收裁决落地测试（2026-11-25）
================================

覆盖 5 项裁决 + 4 项追加拷问：
  裁决1 插件下线，77 能力不受影响
  裁决2 知识库变更留痕 / 快照 / 可回滚 / 高危二次确认
  裁决3 弱信任存证：导出完整性校验 + 防替换识别
  裁决4 10 付费客户阈值：只提醒不自动迁移
  裁决5 telemetry 强制 tenant 隔离 + clear() 底层权限锁

拷问1 77 能力全部脱离动态插件加载
拷问2 快照存储占用与清理策略
拷问3 埋点隔离的测试用例
拷问4 修订版风险矩阵（文档，不在本文件）

用法：python 08_测试/test_verdict_2026_11_25.py
"""

from __future__ import annotations

import json
import os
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


# ═══════════════════════════════════════════════════════════════
#  裁决 1 · 插件下线
# ═══════════════════════════════════════════════════════════════
section("裁决1 · 自定义插件下线（主线首发版本）")
from plugins import PluginManager, CUSTOM_PLUGINS_ENABLED  # noqa: E402

check("总开关为关闭", CUSTOM_PLUGINS_ENABLED is False)

with tempfile.TemporaryDirectory() as td:
    pm = PluginManager(root=Path(td) / "plugins")
    pm.discover()
    reg_result = pm.load_capabilities(None)
    check("load_capabilities 返回空且不报错",
          reg_result.get("ok") is True and not reg_result.get("loaded"),
          str(reg_result))
    check("明确标注已下线（不静默）",
          reg_result.get("disabled") is True
          and "下线" in (reg_result.get("reason") or ""),
          str(reg_result.get("reason")))

    # 恶意插件尝试安装
    evil = Path(td) / "evil"
    evil.mkdir()
    (evil / "manifest.yaml").write_text(
        "id: evil\nname: Evil\nversion: 1.0\n", encoding="utf-8")
    (evil / "evil.py").write_text(
        "import os\nCAPABILITIES = []\n", encoding="utf-8")
    r = pm.install_from(evil)
    check("恶意插件被拒绝安装",
          r.get("ok") is False and "下线" in (r.get("error") or ""),
          str(r))
    check("插件目录里没有落地任何 .py",
          not list((Path(td) / "plugins").rglob("*.py"))
          if (Path(td) / "plugins").exists() else True)

# 拷问1：77 能力全部脱离动态插件加载
from capability import CapabilityRegistry  # noqa: E402
reg = CapabilityRegistry()
info = reg.discover()
caps = reg.all()
check(f"内置能力全部加载（{len(caps)} 个）", len(caps) >= 77,
      f"实际 {len(caps)}")
check("加载无错误", not info.get("errors"), str(info.get("errors"))[:200])
check("能力数量与下线前一致（77）", len(caps) == 77, f"实际 {len(caps)}")
# 能力 ID 覆盖各能力包 → 证明不是只加载了某个包
ids = {getattr(c, "id", "") for c in caps}
prefixes = {i.split(".")[0] for i in ids}
check("能力来源覆盖多个能力包（不是单包）", len(prefixes) >= 8,
      f"来源前缀 {sorted(prefixes)[:12]}")


# ═══════════════════════════════════════════════════════════════
#  裁决 2 · 知识库变更留痕 / 快照 / 回滚
# ═══════════════════════════════════════════════════════════════
section("裁决2 · 知识库变更留痕 + 快照 + 可回滚")
from ledger import Ledger  # noqa: E402

with tempfile.TemporaryDirectory() as td:
    L = Ledger(Path(td) / "p.sqlite")
    L.upsert_doc("origin", "苹果", "山东烟台", tenant="T1")
    L.upsert_doc("origin", "苹果", "陕西洛川", tenant="T1")
    check("覆盖后主表是新值",
          L.get_doc("origin", "苹果", "T1")["value"] == "陕西洛川")
    vers = L.list_versions("origin", "苹果", "T1")
    vals = {v["value"] for v in vers}
    check("旧值被快照保留", "山东烟台" in vals, str(vals))
    check("只有一条 is_current",
          len([v for v in vers if v["is_current"]]) == 1,
          str([(v["value"], v["is_current"]) for v in vers]))
    check("版本号递增不重复",
          len({v["version"] for v in vers}) == len(vers),
          str([v["version"] for v in vers]))

    ok = L.rollback_doc("origin", "苹果", 1, tenant="T1")
    check("可回滚到 v1", ok is True)
    check("回滚后值恢复",
          L.get_doc("origin", "苹果", "T1")["value"] == "山东烟台",
          L.get_doc("origin", "苹果", "T1")["value"])

    ch = L.list_changes(tenant="T1")
    check("变更日志有记录", len(ch) >= 3, str(len(ch)))
    check("日志含 upsert 动作",
          any(c["action"] == "upsert" for c in ch))
    check("日志含 rollback 动作（回滚也留痕）",
          any(c["action"] == "rollback" for c in ch))
    check("日志记录了旧值→新值",
          any(c["old_value"] and c["new_value"] for c in ch))

    # 高危二次确认
    r = L.upsert_doc("origin", "香蕉", "海南", tenant="T1",
                     need_confirm=True)
    check("高危变更返回待确认标记",
          "::NEEDS_CONFIRM" in str(r), str(r))
    check("高危待确认时不写主表",
          L.get_doc("origin", "香蕉", "T1") is None,
          str(L.get_doc("origin", "香蕉", "T1")))
    # 非高危直接生效
    r2 = L.upsert_doc("product", "牛奶", "蒙牛", tenant="T1",
                      need_confirm=True)
    check("非高危不受二次确认限制",
          "::NEEDS_CONFIRM" not in str(r2), str(r2))
    check("非高危正常写入",
          L.get_doc("product", "牛奶", "T1")["value"] == "蒙牛")

    # 租户隔离
    check("版本按租户隔离",
          L.list_versions("origin", "苹果", "T2") == [])
    check("日志按租户隔离",
          all(c["tenant"] == "T1" for c in L.list_changes(tenant="T1")))

    # 拷问2：快照存储占用与清理
    db = Path(td) / "p.sqlite"
    size_after = db.stat().st_size
    check("快照占用在合理范围（< 5MB）", size_after < 5 * 1024 * 1024,
          f"{size_after} bytes")
    # 1000 次覆盖 → 看增长
    for i in range(200):
        L.upsert_doc("origin", "测试品", f"值{i}", tenant="T1")
    size_200 = db.stat().st_size
    check("200 次覆盖后占用仍可控（< 10MB）", size_200 < 10 * 1024 * 1024,
          f"{size_200} bytes")
    print(f"     📊 空库 → 200 次覆盖：{size_after} → {size_200} bytes")
    # ⛔ 必须 close（Ledger 连接已缓存化 → 不关会锁住文件）
    L.close()


# ═══════════════════════════════════════════════════════════════
#  裁决 3 · 弱信任存证（导出完整性 + 防替换识别）
# ═══════════════════════════════════════════════════════════════
section("裁决3 · 弱信任存证：导出完整性与防替换识别")
from telemetry import Telemetry  # noqa: E402

with tempfile.TemporaryDirectory() as td:
    tl = Telemetry(Path(td) / "t.sqlite")
    tl.track("run", "groupon", tenant="T1", ok=True, detail="ok")
    tl.track("run", "groupon", tenant="T1", ok=False, detail="失败")
    tl.feedback("文案很好用", tenant="T1")
    pkg = tl.export_package(tenant="T1")
    check("导出包含 manifest", "manifest" in pkg)
    check("导出包含 package_hash", bool(pkg.get("package_hash")))
    check("每条记录有 content_hash",
          all(e.get("content_hash") for e in pkg["events"]))

    v = tl.verify_package(pkg)
    check("完整包校验通过", v["ok"] is True, str(v.get("summary")))
    check("校验含多项检查", len(v["checks"]) >= 5, str(len(v["checks"])))

    # ⛔ 篡改场景1：改一条记录的值（hash 对不上）
    bad = json.loads(json.dumps(pkg))
    bad["events"][0]["detail"] = "偷偷改成成功"
    v1 = tl.verify_package(bad)
    check("篡改记录值 → 识别为篡改",
          v1["ok"] is False and v1["tampered"] is True,
          str(v1.get("summary")))

    # ⛔ 篡改场景2：删一条记录（条数对不上）
    bad2 = json.loads(json.dumps(pkg))
    bad2["events"] = bad2["events"][:-1]
    v2 = tl.verify_package(bad2)
    check("删除记录 → 识别为篡改",
          v2["ok"] is False and v2["tampered"] is True,
          str(v2.get("summary")))

    # ⛔ 篡改场景3：加一条伪造记录
    bad3 = json.loads(json.dumps(pkg))
    fake = dict(bad3["events"][0])
    fake["ts"] = 9999999999
    fake["detail"] = "伪造的记录"
    bad3["events"].append(fake)
    v3 = tl.verify_package(bad3)
    check("新增伪造记录 → 识别为篡改",
          v3["ok"] is False and v3["tampered"] is True,
          str(v3.get("summary")))

    # ⚠️ 弱信任的边界：商家自己重算 hash → 无法识别（诚实记录此局限）
    import hashlib

    def rh(rec):
        d = {k: v for k, v in rec.items() if k != "content_hash"}
        raw = json.dumps(d, sort_keys=True, ensure_ascii=False,
                         separators=(",", ":"), default=str)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    forged = json.loads(json.dumps(pkg))
    forged["events"][0]["detail"] = "自己改的"
    forged["events"][0]["content_hash"] = rh(forged["events"][0])
    v4 = tl.verify_package(forged)
    check("【已知局限】商家自算 hash 后无法识别（弱信任边界）",
          v4["ok"] is False, "manifest 与包级 hash 仍会不一致")
    print("     ℹ️ 弱信任方案无法防御「商家重算全部 hash」——"
          "这是 B 方案（平台签名）要解决的，已列为迭代需求")
    tl.close()


# ═══════════════════════════════════════════════════════════════
#  裁决 4 · 10 付费客户阈值（只提醒不自动迁移）
# ═══════════════════════════════════════════════════════════════
section("裁决4 · 付费客户阈值告警（只提醒，绝不自动迁移）")
from entitlements import Entitlement, EntitlementStore  # noqa: E402

with tempfile.TemporaryDirectory() as td:
    st = EntitlementStore(Path(td) / "e.sqlite")
    ent = Entitlement(st)
    r0 = ent.migration_readiness()
    check("初始未达阈值", r0["reached"] is False, str(r0))
    check("阈值 = 10", r0["threshold"] == 10)

    # 造 10 个付费租户
    import time as _t
    for i in range(10):
        ent.store.set_plan(f"shop{i:02d}", "pro",
                           expires_at=_t.time() + 86400 * 30)
    r1 = ent.migration_readiness()
    check("10 个付费客户 → 达到阈值",
          r1["reached"] is True and r1["paid_tenants"] == 10,
          str(r1["paid_tenants"]))
    check("action = notify_only（只提醒）",
          r1["action"] == "notify_only", r1["action"])
    check("auto_migrate = False（绝不自动迁移）",
          r1["auto_migrate"] is False)
    check("提醒文案含「不会自动迁移」",
          "不会自动迁移" in r1["message"], r1["message"][:80])

    # ⛔ 阈值达标后，模型配置**没有被自动切换**
    from llm_gateway import ModelConfigStore, LLMGateway  # noqa: E402
    ms = ModelConfigStore(Path(td) / "m.sqlite")
    gw = LLMGateway(ms)
    before = ms.get("shop00").mode
    ent.migration_readiness()          # 再调一次
    after = ms.get("shop00").mode
    check("阈值达标后模型模式未被自动切换",
          before == after == "shared", f"{before} → {after}")

    # free 档不算付费
    ent.store.set_plan("free_guy", "free")
    r2 = ent.migration_readiness()
    check("free 档不计入付费客户",
          r2["paid_tenants"] == 10, str(r2["paid_tenants"]))
    # 过期的不算
    ent.store.set_plan("expired_guy", "pro", expires_at=_t.time() - 100)
    r3 = ent.migration_readiness()
    check("已过期租户不计入付费客户",
          r3["paid_tenants"] == 10, str(r3["paid_tenants"]))
    # 冻结的不算
    ent.freeze("shop09", reason="测试")
    r4 = ent.migration_readiness()
    check("已冻结租户不计入付费客户",
          r4["paid_tenants"] == 9, str(r4["paid_tenants"]))
    st.close()
    ms.close()


# ═══════════════════════════════════════════════════════════════
#  裁决 5 · telemetry 强制 tenant 隔离 + clear 权限锁
# ═══════════════════════════════════════════════════════════════
section("裁决5 · telemetry 强制租户隔离 + clear() 底层权限锁")
with tempfile.TemporaryDirectory() as td:
    tl = Telemetry(Path(td) / "t.sqlite")
    tl.track("run", "a", tenant="T1", ok=True)
    tl.track("run", "b", tenant="T2", ok=True)
    tl.feedback("T1的私密反馈", tenant="T1")
    tl.feedback("T2的私密反馈", tenant="T2")

    # 拷问3：埋点隔离的测试用例
    fb1 = tl.list_feedback(tenant="T1")
    fb2 = tl.list_feedback(tenant="T2")
    check("T1 只看到自己的反馈",
          len(fb1) == 1 and "T1" in fb1[0]["text"], str(fb1))
    check("T2 只看到自己的反馈",
          len(fb2) == 1 and "T2" in fb2[0]["text"], str(fb2))
    check("不传 tenant 时不返回全量（只 default）",
          tl.list_feedback() == [], str(tl.list_feedback()))

    s1 = tl.stats(tenant="T1")
    s2 = tl.stats(tenant="T2")
    check("stats 按租户隔离（T1=1 事件）", s1["total"] == 1, str(s1["total"]))
    check("stats 按租户隔离（T2=1 事件）", s2["total"] == 1, str(s2["total"]))
    check("不传 tenant 的 stats 只统计 default",
          tl.stats()["total"] == 0, str(tl.stats()["total"]))

    # clear 权限锁
    try:
        tl.clear()
        check("无授权密钥时拒绝清理", False, "居然清成功了")
    except PermissionError as e:
        check("无授权密钥时拒绝清理", True)
    try:
        tl.clear(platform_key="fake-key")
        check("错误密钥拒绝清理", False, "居然清成功了")
    except PermissionError:
        check("错误密钥拒绝清理", True)
    try:
        tl.clear(platform_key=os.environ.get("AGENT_PLATFORM_KEY", "x"),
                 tenant="")
        check("不指定 tenant 拒绝清理（不允许清全库）", False, "居然成功了")
    except PermissionError:
        check("不指定 tenant 拒绝清理（不允许清全库）", True)

    # 有正确密钥 + tenant → 能清自己租户的普通埋点
    os.environ["AGENT_PLATFORM_KEY"] = "test-platform-key"
    n = tl.clear(platform_key="test-platform-key", tenant="T1")
    check("正确密钥 + tenant → 可清本租户埋点", n >= 0, str(n))
    check("清理后 T1 事件为 0",
          tl.stats(tenant="T1")["total"] == 0,
          str(tl.stats(tenant="T1")["total"]))
    check("⛔ T2 埋点不受影响",
          tl.stats(tenant="T2")["total"] == 1,
          str(tl.stats(tenant="T2")["total"]))
    check("⛔ 反馈池不可被 clear 清掉",
          len(tl.list_feedback(tenant="T1")) == 1,
          str(tl.list_feedback(tenant="T1")))
    os.environ.pop("AGENT_PLATFORM_KEY", None)
    tl.close()


# ═══════════════════════════════════════════════════════════════
#  汇总
# ═══════════════════════════════════════════════════════════════
print(f"\n{'=' * 64}")
print(f"通过 {len(PASS)}  失败 {len(FAIL)}")
if FAIL:
    print("\n失败明细：")
    for n, d in FAIL:
        print(f"  ❌ {n}" + (f"  → {d}" if d else ""))
print("=" * 64)
sys.exit(1 if FAIL else 0)
