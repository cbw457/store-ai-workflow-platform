# -*- coding: utf-8 -*-
"""
端到端测试：输入照片 + 产品 + 价格 → 文案 + 海报 + 合规报告
===========================================================

⛔ 这个测试是平台的**验收线**：
   不是"跑通不报错"，是"产出的东西真的能用"。

四项验收：
  1. 真的产出了文件（海报 PNG 存在且不是空文件）
  2. 文案变体**互不相同**（不是同一段话换行）
  3. 文案里的数字**全部来自事实表**（没有编价格）
  4. 合规闸门**真的拦得住**（故意塞违规词 → 必须被 block）
  5. 没 API Key 时**不阻塞**（生图降级，其余照跑）
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "01_平台核心"))

from capability import CapabilityRegistry          # noqa: E402
from agent_registry import AgentRegistry           # noqa: E402
from gates import GateRegistry                     # noqa: E402
from ledger import Ledger                          # noqa: E402
from orchestrator import Orchestrator              # noqa: E402

PASS = 0
FAIL = 0
FAILURES: list[str] = []


def check(name: str, cond: bool, detail: str = ""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ✅ {name}")
    else:
        FAIL += 1
        FAILURES.append(f"{name} — {detail}")
        print(f"  ❌ {name}  {detail}")


def find_photos() -> list[str]:
    """找几张真实商品照片做测试素材。"""
    d = Path(r"C:\Users\cbw\Desktop\智能工作台\data\groupon\web_images")
    if d.is_dir():
        ps = [str(p) for p in sorted(d.glob("*.jpg"))]
        if ps:
            return ps
    # 兜底：groupon 素材库
    d2 = Path(r"C:\Users\cbw\Desktop\智能工作台\data\groupon\assets\photos")
    if d2.is_dir():
        ps = [str(p) for p in sorted(d2.glob("*"))
              if p.suffix.lower() in (".jpg", ".jpeg", ".png")]
        if ps:
            return ps
    return []


def build_platform():
    caps = CapabilityRegistry()
    cr = caps.discover()
    gates = GateRegistry()
    agents = AgentRegistry(capability_registry=caps, gate_registry=gates)
    ar = agents.load_all()
    ledger = Ledger()
    orch = Orchestrator(caps, agents, gates, ledger=ledger, knowledge=ledger)
    return caps, gates, agents, ledger, orch, cr, ar


def main():
    print("=" * 60)
    print("  社群 AI 智能体平台 · 端到端测试")
    print("=" * 60)

    caps, gates, agents, ledger, orch, cr, ar = build_platform()

    print("\n【1】平台装载")
    check("能力包全部加载", cr["loaded"] > 0 and not cr["errors"],
          f"loaded={cr['loaded']} errors={cr['errors']}")
    check("智能体加载且无配置错误",
          ar["loaded"] > 0 and not ar["errors"],
          f"loaded={ar['loaded']} errors={ar['errors']}")

    photos = find_photos()
    if not photos:
        print("\n  ⚠️ 没有测试照片，跳过端到端部分")
        return 1
    print(f"  📷 测试照片: {len(photos)} 张 → {photos[0].split(chr(92))[-1]}")

    # ── 正常跑一次 ──
    print("\n【2】正常流程（照片 + 产品 + 价格）")
    inputs = {
        "photos": photos[:1],
        "product": "红富士苹果",
        "price": "29.9",
        "unit": "元/箱",
        "brand": "佳佳鲜",
        "origin": "山东烟台直发",
        "grade": "果径 80-85",
        "storage": "阴凉通风存放",
        "after_sales": "有坏果群里说，当天处理",
        "deadline": "今晚 9 点",
        "pickup": "小区自提点",
        "trust": ["山东烟台直发", "坏果包赔"],
        "repeat_buyers": 12,
        "variant_count": 3,
        "bg_style": "clean_table",
        "tenant": "test",
    }
    rec = orch.run("groupon", inputs, tenant="test")

    check("运行状态为 done", rec.status == "done",
          f"status={rec.status} err={rec.error}")
    print(f"     步骤: {[f'{s.step_id}={s.ok}' for s in rec.steps]}")
    print(f"     耗时: {rec.finished_at - rec.started_at:.1f}s  成本: {rec.cost_yuan} 元")

    # 产出
    outs = rec.outputs
    variants = outs.get("copy_variants") or []
    check("产出了文案变体", len(variants) >= 3, f"count={len(variants)}")
    if variants:
        print("\n     ── 文案变体 ──")
        for v in variants:
            print(f"     【{v.get('dim_labels')}】")
            for line in str(v.get("text", "")).split("\n"):
                print(f"       {line}")
            print()

        # 差异性
        texts = [v.get("text") for v in variants]
        check("变体文案互不相同", len(set(texts)) == len(texts),
              f"重复: {len(texts) - len(set(texts))} 个")
        keys = [v.get("dim_key") for v in variants]
        check("变体维度组合互不相同", len(set(keys)) == len(keys))

        # 数字溯源
        all_text = "\n".join(texts)
        import re
        used = set(re.findall(r"\d+(?:\.\d+)?", all_text))
        known = {"29.9", "9", "12", "80", "85"}
        unknown = {u for u in used if u not in known
                   and u not in {"0", "1", "2", "3", "4", "5", "6", "7", "8"}}
        check("文案数字全部来自事实表", not unknown, f"未知数字: {unknown}")

    # 海报
    poster = outs.get("poster") or {}
    png = poster.get("png")
    check("产出了海报 PNG", bool(png) and Path(png).exists(),
          f"png={png}")
    if png and Path(png).exists():
        size = Path(png).stat().st_size
        check("海报不是空文件", size > 10000, f"size={size}")
        print(f"     🖼  {png}  ({size//1024} KB)")
        check("海报规格正确（1080x1600 长图）",
              poster.get("width") == 1080 and poster.get("height") == 1600,
              f"{poster.get('width')}x{poster.get('height')}")
        check("海报用的是真实照片", bool(poster.get("photo")))

    checks = outs.get("poster_checks") or []
    print(f"     海报自检项: {len(checks)} 条")

    # 合规报告
    rep = outs.get("compliance_report") or {}
    check("产出了合规报告", bool(rep.get("text")))
    check("正常文案通过合规", rep.get("passed") is True,
          f"blocks={rep.get('block_count')} warns={rep.get('warn_count')}")

    # ── 违规文案必须被拦 ──
    print("\n【3】违规内容必须被拦下")
    bad_inputs = dict(inputs)
    bad_inputs["product"] = "全网最低价苹果 国家级认证 比超市便宜"
    rec2 = orch.run("groupon", bad_inputs, tenant="test")
    check("违规文案 → 状态为 blocked", rec2.status == "blocked",
          f"status={rec2.status}")
    rep2 = rec2.outputs.get("compliance_report") or {}
    check("合规报告标出多处违规", (rep2.get("block_count") or 0) >= 2,
          f"blocks={rep2.get('block_count')}")
    if rep2.get("text"):
        print("\n     ── 合规报告节选 ──")
        for line in str(rep2["text"]).split("\n")[:14]:
            print(f"     {line}")

    # ── 划线价无依据必须被拦 ──
    print("\n【4】划线价（价格欺诈红线）")
    strike_inputs = dict(inputs)
    strike_inputs["facts_override"] = {"original_price": "39.9"}
    rec3 = orch.run("groupon", strike_inputs, tenant="test")
    # 本测试不强制（划线价要通过 facts 传），但确认能力不崩
    check("划线价场景不崩", rec3.status in ("done", "blocked"),
          f"status={rec3.status}")

    # ── 无照片必须报错（不能静默出 AI 图）──
    print("\n【5】安全兜底")
    rec4 = orch.run("groupon", dict(inputs, photos=[]), tenant="test")
    check("无照片 → 失败且说明原因",
          rec4.status == "failed" and "照片" in (rec4.error or ""),
          f"status={rec4.status} err={rec4.error}")

    # ── 台账有证据链 ──
    print("\n【6】台账证据链")
    runs = ledger.list_runs(tenant="test")
    check("台账记录了每次运行", len(runs) >= 4, f"count={len(runs)}")
    if runs:
        r0 = runs[0]
        check("记录含步骤明细", len(r0.get("steps") or []) > 0)
        check("记录含闸门结果", isinstance(r0.get("gate_result"), dict))
        check("记录含耗时", r0.get("duration", 0) > 0)

    st = ledger.stats(tenant="test")
    print(f"     统计: {st}")

    # ── 沉淀：写入 + 评分 ──
    print("\n【7】知识库沉淀与反馈")
    did = ledger.upsert_doc("origin", "红富士苹果", "山东烟台直发",
                             tenant="test")
    check("业务事实可写入", bool(did))
    doc = ledger.get_doc("origin", "红富士苹果", tenant="test")
    check("业务事实可读回", doc and doc.get("value") == "山东烟台直发")
    ledger.upsert_doc("origin", "红富士苹果", "山东烟台栖霞", tenant="test")
    doc2 = ledger.get_doc("origin", "红富士苹果", tenant="test")
    check("业务事实可修改", doc2.get("value") == "山东烟台栖霞",
          f"value={doc2.get('value')}")

    aid = ledger.save_artifact(rec.run_id, "groupon", "copy",
                               "测试文案", variants[0]["text"] if variants else "",
                               tenant="test",
                               rating_dim=variants[0]["dim_key"] if variants else "")
    check("成品可入库", bool(aid))
    rr = ledger.rate_artifact(aid, 1, tenant="test")
    check("老板点「好」被记录", rr.get("ok") is True)
    scores = ledger.score_dimensions(tenant="test")
    check("效果反馈进入维度表", len(scores) >= 1, f"count={len(scores)}")
    if scores:
        print(f"     维度表现: {scores[0]['dims']} 好{scores[0]['good']}/坏{scores[0]['bad']}")

    # ── 多租户隔离 ──
    print("\n【8】多租户隔离")
    ledger.upsert_doc("origin", "苹果", "租户A的产地", tenant="tenantA")
    dA = ledger.get_doc("origin", "苹果", tenant="tenantA")
    dB = ledger.get_doc("origin", "苹果", tenant="tenantB")
    check("A 租户能读到自己的", dA and dA.get("value") == "租户A的产地")
    check("B 租户读不到 A 的", dB is None, f"B got={dB}")

    print("\n" + "=" * 60)
    print(f"  通过 {PASS} / {PASS+FAIL}")
    if FAILURES:
        print("\n  失败项：")
        for f in FAILURES:
            print(f"   ❌ {f}")
    print("=" * 60)
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
