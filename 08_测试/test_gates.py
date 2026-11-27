# -*- coding: utf-8 -*-
"""
闸门引擎测试 —— 证明合规闸门**真的拦得住**
=================================================

⛔ 为什么这个测试文件比看起来重要：
   平台对外宣称的核心能力是「合规做成生成时的拦截器」。
   如果这条不成立，整个平台的价值主张就是假的。
   → 所以每条规则都必须有**正例（该拦的拦住）+ 反例（不该误报的放行）**。

反例（不该拦）比正例更重要：
   误报比漏报更致命 —— 天天假警报 → 商家关工具 → 真违规反而放过去。
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "01_平台核心"))

from gates import GateRegistry  # noqa: E402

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


def main():
    g = GateRegistry()
    print(f"=== 闸门引擎测试（共 {len(g)} 条闸门）===\n")

    # ── 1. 广告法第九条：绝对化用语必须拦 ──
    print("【广告法第九条】绝对化用语")
    for bad in ["国家级认证", "全网最佳", "顶级品质", "唯一选择",
                "永久有效", "100%有效", "绝无仅有"]:
        r = g.run({"copy": bad}, ["ad_law_9"])
        check(f"拦下「{bad}」", not r.passed, f"hits={len(r.hits)}")

    # ── 2. 绝对化用语的反例：不能误报 ──
    print("\n【反例】普通表达不能误报（误报比漏报更致命）")
    for ok_text in [
        "这批苹果我今天刚收到，最新鲜的一批",
        "第一次开团，先给大家看看货",
        "最快明天中午送到",
        "最后20份，卖完就没了",
        "上轮买过的老客，今天还有货",
        "这是我家最好吃的一道菜（老板自己说的）",
        "第一次买的新鲜感最强",
        "最新到货的土鸡蛋",
    ]:
        r = g.run({"copy": ok_text}, ["ad_law_9"])
        check(f"放行「{ok_text[:14]}…」", r.passed,
              f"误报：{[h.text for h in r.hits]}")

    # ── 3. 比较广告 ──
    print("\n【广告法第十三条】比较广告")
    for bad in ["比超市便宜", "全网最低价", "比淘宝便宜一半"]:
        r = g.run({"copy": bad}, ["ad_law_13"])
        check(f"拦下「{bad}」", not r.passed)
    ok = "群内专享价，只有群里才有"
    r = g.run({"copy": ok}, ["ad_law_13"])
    check("放行「群内专享价」", r.passed)

    # ── 4. 功效夸大 ──
    print("\n【广告法第二十八条 / 微信 13.2】功效夸大")
    for bad in ["包治百病", "丰胸神器", "抗癌成分", "排毒养颜"]:
        r = g.run({"copy": bad}, ["ad_law_28"])
        check(f"拦下「{bad}」", not r.passed)
    ok = "每袋净含量 500g，产地内蒙古"
    r = g.run({"copy": ok}, ["ad_law_28"])
    check("放行「净含量/产地」客观表述", r.passed)

    # ── 5. 诱导分享 ──
    print("\n【微信 12.3】诱导分享")
    for bad in ["转发到3个群即可下单", "邀请好友助力立减", "集赞够20个送一箱"]:
        r = g.run({"copy": bad}, ["wx_12_3"])
        check(f"拦下「{bad}」", not r.passed)

    # ── 6. 划线价（价格欺诈红线）──
    print("\n【总局56号令第十六条】划线价")
    r = g.run({"copy": "原价 ¥39.9 现价 ¥19.9"}, ["price_fake_strike"])
    check("拦下无依据划线价", not r.passed, "无依据 = 价格欺诈")

    r = g.run({"copy": "原价 ¥39.9（7日内最低价）现价 ¥19.9"},
              ["price_fake_strike"])
    check("放行有依据的划线价", r.passed, "有「7日内最低价」口径")

    r = g.run({"copy": "群内专享价 19.9 元/斤"}, ["price_fake_strike"])
    check("放行无划线价的真实定价", r.passed)

    # ── 7. 朋友圈拼团外链 ──
    print("\n【微信 2.4.5】朋友圈拼团外链")
    r = g.run({"copy": "点链接朋友圈拼团下单"}, ["wx_2_4_5"])
    check("拦下朋友圈拼团外链", not r.passed)

    # ── 8. AI 图标识 ──
    print("\n【AI标识办法】AI 图须标注")
    r = g.run({"copy": "今日开团"}, ["ai_label"],
              ctx={"has_ai_image": True})
    check("AI 图未标注 → 至少 warn", len(r.hits) >= 1)

    r = g.run({"copy": "AI 示意图，图片仅供参考，以实物为准"}, ["ai_label"],
              ctx={"has_ai_image": True})
    check("已标注 → 放行", len(r.hits) == 0)

    # ── 9. 频控提示 ──
    print("\n【微信 2.9】机器生成内容频控")
    r = g.run({"copy": "开团"}, ["wx_2_9"], ctx={"sent_this_week": 5,
                                                  "weekly_limit": 3})
    check("超频 → 提示", len(r.hits) >= 1)

    r = g.run({"copy": "开团"}, ["wx_2_9"], ctx={"sent_this_week": 1,
                                                  "weekly_limit": 3})
    check("未超频 → 不提示", len(r.hits) == 0)

    # ── 10. 综合：多位置文本一起跑 ──
    print("\n【综合】多位置文本")
    r = g.run({
        "copy": "上轮买过的老客，今天还有货。群里报数直接订。",
        "poster": "国家级认证 · 群内专享价 19.9",
    })
    check("海报里的违规词也能被拦", not r.passed)
    check("命中位置标注正确",
          any(h.position == "poster" for h in r.hits))

    # ── 11. 严重度分级 ──
    print("\n【严重度】block 与 warn")
    r = g.run({"copy": "原价¥39.9 现价¥19.9"}, ["price_fake_strike"])
    check("划线价是 block 级", r.hits and r.hits[0].severity == "block")

    r = g.run({"copy": "开团"}, ["wx_2_9"], ctx={"sent_this_week": 9,
                                                  "weekly_limit": 3})
    check("频控是 warn 级（不拦，只提示）",
          r.hits and r.hits[0].severity == "warn")

    # ── 12. 空输入不炸 ──
    print("\n【健壮性】")
    r = g.run({}, ["ad_law_9"])
    check("空输入不报错", r.passed)
    r = g.run({"copy": None}, ["ad_law_9"])
    check("None 输入不报错", r.passed)
    r = g.run({"copy": "测试"}, ["不存在的闸门"])
    check("未知闸门不崩", r.passed)

    print(f"\n{'='*52}")
    print(f"  通过 {PASS} / {PASS+FAIL}")
    if FAILURES:
        print("\n  失败项：")
        for f in FAILURES:
            print(f"   ❌ {f}")
    print(f"{'='*52}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
