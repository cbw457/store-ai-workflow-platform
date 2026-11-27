# -*- coding: utf-8 -*-
"""
问答层测试（封闭式智能体入口）
=================================

⛔ 为什么必须有这层测试
------------------------------------------------------------------------
问答层的错误**不会报错，只会答错**：
  · 把「开发小程序」匹配成「管客户资产」→ 商家收到一份不相干的报告
  · 把「不要海报」匹配成「要海报」→ 商家明说要什么系统给什么
  · 商品名抽成「口红推广」→ 文案里出现废话
这类 bug **编译不报错、测试不报错、界面不报错**，只是"看着不太对"。

→ 所以必须把每一类真实踩过的坑写成断言。

用法：
    python test_chat_agent.py          # 全部
    python test_chat_agent.py --no-llm # 不调模型（纯离线断言）
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "01_平台核心"))

from router import (Router, ServiceCatalog, extract_slots,  # noqa: E402
                    looks_out_of_scope, missing_slots)
from chat_agent import ChatAgent, UnknownDemandPool  # noqa: E402

PASS, FAIL = [], []


def check(name: str, cond: bool, detail: str = ""):
    if cond:
        PASS.append(name)
        print(f"  ✅ {name}")
    else:
        FAIL.append((name, detail))
        print(f"  ❌ {name}" + (f"  → {detail}" if detail else ""))


def section(title: str):
    print(f"\n{'─' * 62}\n{title}\n{'─' * 62}")


# ═════════════════════════════════════════════════════════════════════
#  1. 服务目录
# ═════════════════════════════════════════════════════════════════════
section("1. 服务目录（数据驱动）")
cat = ServiceCatalog()
check("目录能加载", len(cat.all()) > 0, f"加载了 {len(cat.all())} 项")
check("每项都有 id/name/keywords",
      all(i.id and i.name and i.keywords for i in cat.all()))
check("分类分组可用", len(cat.grouped()) >= 4,
      f"只有 {len(cat.grouped())} 个分类")
check("目录项 id 唯一",
      len({i.id for i in cat.all()}) == len(cat.all()))

# ⛔ 泛词检查：不该有「客户」「会员」这种单泛词
#    ⚠️ 「导入」「客诉」「投诉」「退款」是**真实业务词**，有区分度 → 不算泛词
BAD_KW = {"客户", "会员", "顾客", "用户", "商品", "产品", "系统", "平台",
          "业务", "东西", "工具"}
found_bad = [(i.id, kw) for i in cat.all() for kw in i.keywords
             if kw in BAD_KW]
check("没有易误伤的泛词关键词", not found_bad, str(found_bad[:5]))

# ⛔ 「到期」必须有语境词约束
from router import _CONTEXT_WORDS  # noqa: E402
check("「到期」有语境词约束",
      "到期" in (cat.get("risk_qualification").keywords or [])
      and "risk_qualification" in _CONTEXT_WORDS)

# ═════════════════════════════════════════════════════════════════════
#  2. 越界识别
# ═════════════════════════════════════════════════════════════════════
section("2. 越界识别（闲聊/通用知识 → 拒绝）")
for t in ["讲个笑话", "你好", "在吗", "帮我写个python程序",
          "今天天气怎么样", "翻译成英文", "写首诗"]:
    check(f"越界：{t}", looks_out_of_scope(t))
for t in ["给我写条文案", "今天该做什么", "客户说苹果不新鲜",
          "帮我算下菜品毛利", "宝宝该打什么疫苗"]:
    check(f"不误判：{t}", not looks_out_of_scope(t))

# ═════════════════════════════════════════════════════════════════════
#  3. 路由（关键词层，离线）
# ═════════════════════════════════════════════════════════════════════
section("3. 路由匹配（关键词层）")
router = Router(cat, gateway=None)

CASES = [
    # (输入, 期望服务 id, 说明)
    ("给我红富士苹果写条团购文案，29.9一箱", "content_groupon", "标准发内容"),
    ("帮我写口红推广文案，不要海报", "content_copy_only", "否定式优先"),
    ("今天该做什么", "ops_daily", "跑经营"),
    ("把群里的接龙解析成订单", "ops_import", "导入"),
    ("宝宝该打什么疫苗了", "goods_parenting", "母婴"),
    ("我的营业执照什么时候到期", "risk_qualification", "证照"),
    ("帮我看看群里在说什么", "group_collect", "采集"),
    ("帮我算下菜品毛利", "goods_catering", "餐饮"),
]
for text, want, desc in CASES:
    r = router.route(text)
    got = r.service.id if r.service else ""
    check(f"路由：{desc}", got == want, f"得到 {got or '（无匹配）'}，期望 {want}")

section("4. 路由拒绝（不牵强关联 —— 最重要）")
MUST_NOT_MATCH = [
    "帮我开发一个自动回复客户消息的小程序",
    "做个会员系统",
    "会员到期了帮我算下",
    "帮我写个网页商城",
    "我要一个美团店铺装修方案",
]
for text in MUST_NOT_MATCH:
    r = router.route(text)
    # 关键词层必须拒绝（不调模型）
    item, score, why = router._keyword_match(text)
    check(f"拒绝牵强匹配：{text}", item is None,
          f"竟匹配到 {item.id if item else ''}（{why}）")

section("5. 槽位抽取（防幻觉）")
slots = extract_slots("给我红富士苹果写条团购文案，29.9一箱",
                      ["product", "price", "unit"])
check("抽到价格", slots.get("price") == "29.9", str(slots))
check("抽到商品名", slots.get("product") == "红富士苹果", str(slots))

# ⛔ 数量不能当价格
slots2 = extract_slots("做一张海报，蒙牛纯牛奶3箱装", ["product", "price"])
check("数量不当价格", "price" not in slots2, str(slots2))

# ⛔ 不编造：原话里没有的价格不能出现
slots3 = extract_slots("帮我写口红文案", ["product", "price"])
check("原话没价格就不给价格", "price" not in slots3, str(slots3))

# ═════════════════════════════════════════════════════════════════════
#  6. 未开发需求池
# ═════════════════════════════════════════════════════════════════════
section("6. 未开发需求池（自动反馈闭环）")
with tempfile.TemporaryDirectory() as td:
    pool = UnknownDemandPool(Path(td) / "ud.sqlite")
    d1 = pool.report("t1", "帮我开发一个小程序", method="none",
                     reason="无匹配", kind="unmatched")
    d2 = pool.report("t1", "帮我开发一个小程序", method="none",
                     reason="无匹配", kind="unmatched")
    check("相同需求只落一条", d1 == d2, f"{d1} vs {d2}")
    lst = pool.list(tenant="t1")
    check("命中次数累加", lst and lst[0]["hits"] == 2, str(lst[:1]))
    d3 = pool.report("t1", "另一个需求", kind="unmatched")
    check("不同需求分开记", d3 != d1)
    st = pool.stats(tenant="t1")
    check("统计正确", st["demands"] == 2 and st["hits"] == 3, str(st))
    # 多租户隔离
    pool.report("t2", "别人的需求")
    check("多租户隔离", len(pool.list(tenant="t1")) == 2
          and len(pool.list(tenant="t2")) == 1)
    # 会话状态
    pool.save_session("s1", "t1", {"slots": {"product": "苹果"}})
    check("会话状态可存取",
          pool.load_session("s1", "t1").get("slots", {}).get("product") == "苹果")
    pool.close()   # ⛔ Windows 上必须关，否则临时目录删不掉

# ═════════════════════════════════════════════════════════════════════
#  7. 问答主控（不调模型）
# ═════════════════════════════════════════════════════════════════════
section("7. 问答主控（离线部分）")
with tempfile.TemporaryDirectory() as td:
    pool = UnknownDemandPool(Path(td) / "ud.sqlite")
    ca = ChatAgent(router=Router(cat, gateway=None), catalog=cat,
                   pool=pool, orchestrator=None, gateway=None)

    r = ca.chat("帮我开发一个小程序商城", run_agent=False)
    check("未开发 → 走 unmatched", r.status == "unmatched", r.status)
    check("未开发 → 有需求记录 id", bool(r.demand_id))
    check("未开发 → 回复含标准话术", "暂时还未开发上线" in r.reply, r.reply[:60])
    check("未开发 → 回复含服务清单", "发一条团购内容" in r.reply)
    check("未开发 → 返回服务列表", len(r.services) > 0)

    r = ca.chat("讲个笑话", run_agent=False)
    check("闲聊 → 走 out_of_scope", r.status == "out_of_scope", r.status)
    check("闲聊 → 不说未开发", "还未开发上线" not in r.reply)

    r = ca.chat("给我写条文案", run_agent=False)
    check("缺信息 → 走 need_input", r.status == "need_input", r.status)
    check("缺信息 → 列出缺什么", len(r.questions) > 0, str(r.questions))
    check("缺信息 → 追问一次问全（≤3 项）", len(r.questions) <= 3,
          str(r.questions))

    r = ca.chat("给我红富士苹果写条团购文案，29.9一箱", run_agent=False)
    check("信息齐 → 走 done", r.status == "done", r.status)
    check("信息齐 → 槽位已填", r.route.get("slots", {}).get("product")
          == "红富士苹果", str(r.route.get("slots")))

    # 多轮：第二轮补上价格
    sid = "sess_test"
    r1 = ca.chat("帮我写口红文案", tenant="t3", session_id=sid, run_agent=False)
    check("第一轮：缺价格", "price" in r1.missing, str(r1.missing))
    r2 = ca.chat("89块", tenant="t3", session_id=sid, run_agent=False)
    check("多轮：合并上一轮槽位",
          r2.route.get("slots", {}).get("price") == "89",
          str(r2.route.get("slots")))
    pool.close()   # ⛔ Windows 上必须关

# ═════════════════════════════════════════════════════════════════════
#  8. 提示词完整性
# ═════════════════════════════════════════════════════════════════════
section("8. 核心提示词（用户给的那份）")
p = ROOT / "04_工作流" / "core_prompt.yaml"
check("核心提示词文件存在", p.is_file(), str(p))
if p.is_file():
    import yaml
    pr = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    for key in ("identity", "rules", "interaction", "unmatched_reply",
                "out_of_scope_reply", "classify_system", "slot_system"):
        check(f"提示词有 {key}", key in pr)
    check("未开发话术与用户原文一致",
          "暂时还未开发上线" in pr.get("unmatched_reply", ""),
          pr.get("unmatched_reply", "")[:80])
    check("提示词含零自创约束", "零自创" in pr.get("rules", ""))
    check("提示词含权限锁定约束", "权限锁定" in pr.get("rules", ""))
    check("提示词含禁止行为清单", "未开发" in pr.get("rules", ""))

# ═════════════════════════════════════════════════════════════════════
#  9. 模型层（不调真实模型，只测配置解析）
# ═════════════════════════════════════════════════════════════════════
section("9. 模型网关配置（中转站/私有化切换）")
from llm_gateway import ModelConfig, ModelConfigStore, LLMGateway  # noqa: E402

with tempfile.TemporaryDirectory() as td:
    store = ModelConfigStore(Path(td) / "m.sqlite")
    gw = LLMGateway(store)
    cfg = store.get("tX")
    check("默认是共享模式", cfg.mode == "shared", cfg.mode)
    cfg.mode = "private"
    cfg.base_url = "https://example.com/v1"
    cfg.api_key = "sk-test"
    cfg.model = "my-model"
    store.save(cfg)
    got = store.get("tX")
    check("私有化配置可存取", got.mode == "private" and got.model == "my-model")
    conf = gw.resolve("tX")
    check("私有模式用自己的地址", conf["base_url"] == "https://example.com/v1",
          conf["base_url"])
    check("私有模式用自己的 key", conf["api_key"] == "sk-test")
    # 切回共享 → 私有配置被清掉
    cfg2 = store.get("tX")
    cfg2.mode = "shared"
    cfg2.base_url = ""
    cfg2.api_key = ""
    cfg2.model = ""
    store.save(cfg2)
    conf2 = gw.resolve("tX")
    check("共享模式走平台默认", conf2["mode"] == "shared"
          and conf2["model"] != "my-model", str(conf2["model"]))
    # 对外快照不含明文 key
    pub = store.get("tX").to_public()
    check("对外快照不含 key 明文", "api_key" not in pub and "sk-test" not in str(pub))
    # 记账
    store.record_call("tX", "classify", "m", "shared", True, 1.2, 100, 50)
    us = store.usage_stats("tX")
    check("调用被记账", us["calls"] == 1 and us["total_tokens"] == 150, str(us))
    store.close()   # ⛔ Windows 上必须关

# ═════════════════════════════════════════════════════════════════════
#  汇总
# ═════════════════════════════════════════════════════════════════════
print(f"\n{'=' * 62}")
print(f"通过 {len(PASS)}  失败 {len(FAIL)}")
if FAIL:
    print("\n失败明细：")
    for n, d in FAIL:
        print(f"  ❌ {n}" + (f"  → {d}" if d else ""))
print("=" * 62)
sys.exit(1 if FAIL else 0)
