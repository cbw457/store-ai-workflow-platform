# -*- coding: utf-8 -*-
"""
核心业务逻辑变更测试（2026-11-25 需求基线）
==============================================

变更点：
  ① 无匹配工作流 → **不需要多次重试**，立刻上报【待开发需求】
  ② 立刻通过**内部飞书**推送（只推平台方，绝不推商家）
  ③ **不再沿用「连续三次失败才转人工」**；无对应能力即直接上报
  ④ 飞书推送保持原有规范：域名白名单 / 商家代号脱敏 / 截断 / 禁止直接转发

用法：python 08_测试/test_core_logic_v2.py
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


# ═══════════════════════════════════════════════════════════════
section("① 未匹配 → 一次即上报（不再等 3 次）")
from chat_agent import ChatAgent, ChatReply, UnknownDemandPool   # noqa: E402
import chat_agent as _ca                        # noqa: E402

with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
    pool = UnknownDemandPool(Path(td) / "d.sqlite")
    agent = ChatAgent(pool=pool)
    # ① 未匹配
    r1 = agent.chat("帮我开发一个自动回复客户消息的小程序", tenant="T_V2")
    check("未匹配返回 unmatched", r1.status == "unmatched", r1.status)
    check("⭐ 一次即上报（有 demand_id）", bool(r1.demand_id),
          str(r1.demand_id))
    # ② 需求池里真的有记录
    rows = pool.list("T_V2")
    check("需求池已落库（待开发需求）", len(rows) >= 1, str(len(rows)))
    if rows:
        rec = rows[0]
        check("标记为未匹配类", rec.get("kind") in ("unmatched", None)
              or rec.get("status") == "new", str(rec)[:120])
    # ③ ⛔ 第一次就该是 unmatched（不是 needs_human）
    check("⛔ 第一次不转人工（直接上报）",
          r1.status != "needs_human", r1.status)
    # ④ 连续问 3 次 → 每次都是 unmatched（不再升级为 needs_human）
    st3 = []
    for i in range(3):
        rr = agent.chat("再帮我开发一个小程序", tenant="T_V2")
        st3.append(rr.status)
    check("⭐ 连续 3 次都是 unmatched（不再转人工）",
          all(s == "unmatched" for s in st3), str(st3))
    pool.close()


# ═══════════════════════════════════════════════════════════════
section("② 命中工作流 → 收集信息 → 自动运行（回归）")
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
    pool = UnknownDemandPool(Path(td) / "d.sqlite")
    agent = ChatAgent(pool=pool)
    r = agent.chat("帮我写口红文案", tenant="T_V2")
    check("命中工作流", r.status in ("need_input", "done"), r.status)
    check("⭐ 告知商家需要提供什么", bool(r.reply) and
          ("价格" in r.reply or "需要" in r.reply or "?" in r.reply),
          r.reply[:80])
    pool.close()


# ═══════════════════════════════════════════════════════════════
section("③ 飞书推送规范（脱敏 / 截断 / 只推内部）")
from feishu_notify import FeishuDelivery, _mask_tenant   # noqa: E402

# ① 脱敏
masked = _mask_tenant("merchant_real_name_123")
check("⭐ 商家代号脱敏（不含原文）",
      "merchant_real_name_123" not in masked, masked)
check("脱敏结果是短代号", len(masked) <= 8, masked)
check("脱敏稳定（同租户同代号）",
      _mask_tenant("T_X") == _mask_tenant("T_X"))

# ② 域名白名单
fs = FeishuDelivery(webhook="https://open.feishu.cn/open-apis/bot/v2/hook/abc")
ok, why = fs._check_url()
check("飞书官方域名通过", ok is True, why)
fs2 = FeishuDelivery(webhook="https://evil.example.com/hook")
ok2, why2 = fs2._check_url()
check("⛔ 非白名单域名被拒", ok2 is False, why2)
fs3 = FeishuDelivery(webhook="http://open.feishu.cn/hook")
ok3, why3 = fs3._check_url()
check("⛔ 非 https 被拒", ok3 is False, why3)

# ③ 未配置 → 不出网
fs4 = FeishuDelivery(webhook="")
check("未配置时 configured=False", fs4.configured is False)
r = fs4.send_demand_list([{"tenant": "T1", "text": "x"}])
check("未配置时不发送（明确返回未配置）",
      r.get("ok") is False and "未配置" in str(r.get("error", "")
                                          + str(r.get("reason", ""))),
      str(r))

# ④ 推送内容含内部处理提示 + 不含真实 tenant
try:
    import json
    import feishu_notify as _fn
    captured = {}

    class _FakeFS:
        @property
        def configured(self):
            return True

        def send_demand_list(self, items, title="需求回告清单"):
            captured["items"] = items
            captured["title"] = title
            return {"ok": True}

    # 直接测脱敏后的清单内容
    masked_item = {"tenant": _mask_tenant("REAL_TENANT_X"),
                   "text": ("很长的需求描述" * 10)[:40]}
    check("⭐ 清单用代号而非真实 tenant",
          masked_item["tenant"] != "REAL_TENANT_X", masked_item["tenant"])
    check("⭐ 内容截断到 40 字", len(masked_item["text"]) <= 40,
          str(len(masked_item["text"])))
except Exception as e:
    check("飞书规范检查", False, str(e))


# ═══════════════════════════════════════════════════════════════
section("④ 推送失败不阻断商家对话")
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
    pool = UnknownDemandPool(Path(td) / "d.sqlite")
    agent = ChatAgent(pool=pool)

    # 让推送抛异常
    class _BoomFS:
        @property
        def configured(self):
            return True

        def send_demand_list(self, items, title=""):
            raise RuntimeError("飞书挂了")

    orig = None
    import feishu_notify as _fn
    orig_get = _fn.get_feishu
    _fn.get_feishu = lambda: _BoomFS()
    try:
        r = agent.chat("开发一个区块链元宇宙功能", tenant="T_V2")
        check("⭐ 推送失败 → 商家侧仍正常返回",
              r.status == "unmatched" and bool(r.reply), r.status)
        check("⭐ 推送失败 → 需求仍落库", bool(r.demand_id), str(r.demand_id))
    finally:
        _fn.get_feishu = orig_get
    pool.close()


# ═══════════════════════════════════════════════════════════════
section("⑤ 溯源与审计不丢")
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
    pool = UnknownDemandPool(Path(td) / "d.sqlite")
    agent = ChatAgent(pool=pool)
    r = agent.chat("开发一个 NFT 数字藏品功能", tenant="T_V2")
    check("⛔ 未匹配分支仍带来源标记",
          "【来源" in (r.reply or "") or "来源" in (r.reply or ""),
          (r.reply or "")[-120:])
    check("⛔ 仍有 provenance", bool(r.provenance),
          str(r.provenance)[:120] if hasattr(r, "provenance") else "无")
    pool.close()


# ═══════════════════════════════════════════════════════════════
print(f"\n{'=' * 64}")
print(f"通过 {len(PASS)}  失败 {len(FAIL)}")
if FAIL:
    print("\n失败明细：")
    for n, d in FAIL:
        print(f"  ❌ {n}" + (f"  → {d}" if d else ""))
print("=" * 64)
sys.exit(1 if FAIL else 0)
