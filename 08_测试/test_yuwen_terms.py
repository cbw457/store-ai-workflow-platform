# -*- coding: utf-8 -*-
"""
开源词库接入测试（yuwen-publish-precheck）
=============================================

⛔ 为什么单独测：
   词库是**外部依赖**（vendor/yuwen_terms.json）
   → 路径写错时**静默失效**，平台还显示"一切正常"
   → 这是最危险的失败模式 → 必须有断言锁住

测三件事：
  1. **词库真的加载到了**（不是空）
  2. **正常文案不误报**（误报比漏报更致命：天天假警报 → 商家关工具）
  3. **违规确实被拦**（每类规则至少一条）
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "01_平台核心"))

from gates import GateRegistry, YuwenTermsRule  # noqa: E402

PASS = 0
FAIL = 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  OK  {name}")
    else:
        FAIL += 1
        print(f"  ERR {name}  {detail}")


def main():
    g = GateRegistry()

    print("\n【1】词库加载")
    rules = YuwenTermsRule._rules()
    check(f"词库已加载（{len(rules)} 条）", len(rules) >= 40,
          f"实际 {len(rules)} 条")
    check("词库文件存在",
          YuwenTermsRule._VENDOR.exists(), str(YuwenTermsRule._VENDOR))
    check("规则已注册到闸门表",
          g.get("yuwen_commercial") is not None)
    if rules:
        r0 = rules[0]
        check("规则含法条引文字段（doc）", bool(r0.get("doc")))
        check("规则含严重度分级（severity）", bool(r0.get("severity")))

    print("\n【2】正常文案零误报（误报比漏报更致命）")
    good = [
        "红富士苹果29.9一箱，山东烟台栖霞直发，坏果包赔。",
        "今晚9点截单，小区自提点取货，群里报数直接订。",
        "红富士苹果又来了，上轮买过的应该知道份量。",
        "产地直发，果径80-85，坏果包赔，群里自取。",
        "这周的应季水果，都是产地当天摘当天发。",
    ]
    for i, t in enumerate(good):
        res = g.run({"body": t})
        hits = getattr(res, "hits", []) or []
        check(f"正常文案 {i+1} 不误报", len(hits) == 0,
              f"误报: {[h.gate for h in hits]}")

    print("\n【3】各类违规确实被拦")
    bad = [
        ("绝对化用语", "全网最低价，绝对最好"),
        ("效果保证", "坚持3天见效，保证变白"),
        ("站外引流", "加我微信领券，评论区领取"),
        ("贬低竞品", "别的都是垃圾，只有我们好"),
        ("引证授权缺口", "有检测报告认证，国家级"),
        ("诱导互动", "点赞就发，不关注看不到"),
        ("虚假人设", "伪造订单截图，摆拍成交案例"),
        ("收益保证", "肯定回本，稳赚不赔"),
        ("专业身份噱头", "专家推荐力荐"),
        ("低价引流抽奖", "一元购，点赞抽奖"),
    ]
    for name, t in bad:
        res = g.run({"body": t})
        hits = getattr(res, "hits", []) or []
        check(f"{name} 被拦", len(hits) >= 1, "未命中")

    print("\n【4】词库失效时必须**报错**（不能静默通过）")
    import gates
    orig = YuwenTermsRule._VENDOR
    try:
        YuwenTermsRule._VENDOR = Path("C:/不存在的路径/terms.json")
        YuwenTermsRule._CACHE = None
        raised = False
        try:
            YuwenTermsRule._rules()
        except RuntimeError:
            raised = True
        check("词库缺失 → 抛 RuntimeError", raised,
              "静默返回空列表 = 合规防线形同虚设")
    finally:
        YuwenTermsRule._VENDOR = orig
        YuwenTermsRule._CACHE = None

    print("\n" + "=" * 52)
    print(f"  通过 {PASS} / {PASS + FAIL}")
    print("=" * 52)
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
