# -*- coding: utf-8 -*-
"""
遥测 · 告警与汇总测试
=========================

⛔ 为什么这组测试重要
──────────────────────
「告警」最容易变成**噪声**：什么都报 = 等于什么都没报。
→ 必须测：真问题报出来、额度拦截**不**报成 bug、历史反馈不刷屏

「汇总」是本地优先架构下**唯一**的多商家方案 → 链路断了就看不到全局。
"""

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "01_平台核心"))

from telemetry import Telemetry, Events  # noqa: E402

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
    print("=== 遥测告警与汇总 · 测试 ===\n")
    tmp = Path(__file__).parent / "_tmp_tel2.db"
    if tmp.exists():
        tmp.unlink()
    tel = Telemetry(tmp)

    print("[1] 真问题会被报出来")
    for _ in range(5):
        tel.track(Events.CLICK, "btnParseGroup", ok=False, detail="解析超时",
                  tenant="t1")
    al = tel.alerts(window_minutes=30)
    titles = [a["title"] for a in al]
    check("连续失败被报出",
          any("btnParseGroup" in t for t in titles), str(titles))

    print("\n[2] ⛔ 额度拦截**不**报成 bug（是商业信号）")
    for _ in range(6):
        tel.track(Events.CLICK, "quota_block", ok=False, detail="402 额度用尽",
                  tenant="t1")
    al2 = tel.alerts(window_minutes=30)
    quota_as_error = [a for a in al2
                      if a["level"] == "error" and "quota" in a["title"].lower()]
    check("额度拦截不是 error 级", not quota_as_error, str(quota_as_error))
    quota_as_info = [a for a in al2
                     if "额度" in a["title"] or "付费墙" in a["title"]]
    check("额度拦截被报为 info（商业信号）", bool(quota_as_info),
          str([a["title"] for a in al2]))

    print("\n[3] 历史反馈不刷屏")
    old = time.time() - 3600 * 5
    with tel._lock:
        tel._con.execute(
            "INSERT INTO feedback(ts,tenant,kind,text,rating,meta)"
            " VALUES(?,?,?,?,?,?)",
            (old, "t1", "bug", "五小时前的老反馈", 0, "{}"))
        tel._con.commit()
    al3 = tel.alerts(window_minutes=30)
    old_reported = [a for a in al3 if "五小时前" in a["detail"]]
    check("老反馈不再报", not old_reported, str(old_reported))
    tel.feedback("刚报的新 bug", kind="bug", tenant="t1")
    al4 = tel.alerts(window_minutes=30)
    check("新反馈会被报",
          any("刚报的新 bug" in a["detail"] for a in al4),
          str([a["detail"] for a in al4]))

    print("\n[4] 导出")
    pkg = tel.export_package("t1")
    check("导出是标准包", pkg.get("kind") == "saap.telemetry", str(pkg.get("kind")))
    check("包里有事件", len(pkg.get("events", [])) > 0, str(len(pkg.get("events", []))))
    check("包里有反馈", len(pkg.get("feedback", [])) > 0, str(len(pkg.get("feedback", []))))

    print("\n[5] 导入（多商家汇总）")
    tmp2 = Path(__file__).parent / "_tmp_tel3.db"
    if tmp2.exists():
        tmp2.unlink()
    tel2 = Telemetry(tmp2)
    _src_t = pkg.get("tenant") or "unknown"
    _tag = f"汇总:{_src_t}"
    before = tel2.stats(tenant=_tag)["total"]
    n = tel2.import_package(pkg, prefix="汇总")
    check("导入返回条数", n > 0, str(n))
    after = tel2.stats(tenant=_tag)
    check("导入后总数增加", after["total"] > before,
          f"{before} → {after['total']}")
    ev = tel2.recent(limit=50)
    check("导入的记录带前缀",
          any(e["tenant"].startswith("汇总:") for e in ev),
          str({e["tenant"] for e in ev}))
    # ⛔ 导入后**不能覆盖本地原有数据** —— 本地本来是空的，
    #    所以只有一个来源是正常的（断言原意是"不覆盖"）
    check("导入的租户带前缀，且本地原有数据未被破坏",
          {e["tenant"] for e in ev} == {"汇总:t1"},
          str({e["tenant"] for e in ev}))

    # 真正要验的是：先在本地放一条，再导入 → 两条都在
    tel2.track(Events.CLICK, "本地自己的", ok=True, tenant="本地商家")
    tel2.import_package(pkg, prefix="汇总2")
    ev2 = tel2.recent(limit=50)
    names = {e["tenant"] for e in ev2}
    check("导入不覆盖本地原有记录",
          "本地商家" in names and "汇总2:t1" in names, str(names))

    print("\n[6] 导入垃圾包不崩")
    check("空包返回 0", tel2.import_package({}) == 0)
    check("错类型返回 0", tel2.import_package({"kind": "wrong"}) == 0)
    check("None 不崩", tel2.import_package(None) == 0)

    print("\n[7] 清理")
    tel.close(); tel2.close()
    for f in (tmp, tmp2):
        if f.exists():
            f.unlink()

    print(f"\n{'='*52}")
    print(f"  通过 {ok} / {ok+fail}")
    for f_ in fails:
        print(f"   ERR {f_}")
    print(f"{'='*52}")
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
