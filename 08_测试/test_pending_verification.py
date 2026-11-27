# -*- coding: utf-8 -*-
"""
待验证清单 · 可执行检查
=========================

⛔ **只验不改**（用户 2026-11-26 确认）
  "餐饮主题色等待后续订阅场景实测，标记在待验证清单，不改动现有代码"

  → 本文件**只做检查**，不改 `themes.py` 的任何逻辑
  → 检查不通过时**明确提示**，但**不自动修**

覆盖：
  ① 餐饮主题色（需餐饮包订阅场景）
  ② 多订阅时的主色优先级
  ③ 旧主题配置未回退
  ④ 封版基线完整性（守卫清单 / 回归集）

用法：python 08_测试/test_pending_verification.py
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "01_平台核心"))

PASS, FAIL, TODO = [], [], []


def check(name: str, cond: bool, detail: str = ""):
    if cond:
        PASS.append(name)
        print(f"  ✅ {name}")
    else:
        FAIL.append((name, detail))
        print(f"  ❌ {name}" + (f"  → {detail}" if detail else ""))


def todo(name: str, reason: str = ""):
    """⏳ 待验证项（**不算失败**，但要显式列出）。"""
    TODO.append((name, reason))
    print(f"  ⏳ {name}" + (f"（{reason}）" if reason else ""))


def section(t: str):
    print(f"\n{'─' * 64}\n{t}\n{'─' * 64}")


import themes as _t     # noqa: E402


# ═══════════════════════════════════════════════════════════════
section("① 餐饮主题色（待订阅场景实测）")
# ⛔ **只验不改**：这里只读 PACK_ACCENTS 与 industry_accent 的结果
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
    tm = _t.ThemeManager(Path(td) / "pv.sqlite")

    class CateringSub:
        def get(self, tenant):
            return type("S", (), {"packs": [{"pack_id": "pack.catering",
                                             "price": 10}]})()

    class BeautySub:
        def get(self, tenant):
            return type("S", (), {"packs": [{"pack_id": "pack.beauty",
                                             "price": 10}]})()

    class NoSub:
        def get(self, tenant):
            return type("S", (), {"packs": []})()

    acc_c = tm.industry_accent("T_CAT", CateringSub())
    check("⭐ 餐饮包 → 主色 #d97706", acc_c == "#d97706", repr(acc_c))

    acc_b = tm.industry_accent("T_BEA", BeautySub())
    check("⭐ 美业包 → 主色 #b98a86", acc_b == "#b98a86", repr(acc_b))

    acc_n = tm.industry_accent("T_NONE", NoSub())
    check("⭐ 无订阅 → 不覆盖主色", acc_n == "", repr(acc_n))

    # ⏳ **待验证**：真实订阅场景（需真实数据库里的餐饮包订阅记录）
    todo("餐饮主题色 · 真实订阅场景端到端",
         "需在真实环境订阅餐饮包后，切 industry 读 --accent")

    # ═══════════════════════════════════════════════════════════
    section("② 多订阅时的主色优先级（待实测）")
    class BothSub:
        def get(self, tenant):
            return type("S", (), {"packs": [
                {"pack_id": "pack.beauty", "price": 10},
                {"pack_id": "pack.catering", "price": 10}]})()

    acc_both = tm.industry_accent("T_BOTH", BothSub())
    check("⭐ 多订阅有确定结果（不报错）", bool(acc_both), repr(acc_both))
    print(f"     当前实现：按 pack_id 排序取第一个 → {acc_both}")
    todo("多订阅主色优先级是否符合产品预期",
         "当前按 pack_id 字母序；需产品确认是否要按订阅时间")
    tm.close()


# ═══════════════════════════════════════════════════════════════
section("③ 旧主题配置未回退")
try:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        tm2 = _t.ThemeManager(Path(td) / "pv2.sqlite")
        keys = [t.key for t in tm2.themes()]
        check("⭐ 只有 default / industry 两套",
              sorted(keys) == ["default", "industry"], str(keys))
        check("⭐ 旧 key 未回退",
              not any(k in ("base", "beauty", "catering") for k in keys),
              str(keys))
        tm2.close()

    # 旧 JSON 不在生效目录
    _tdir = ROOT / "04_工作流" / "themes"
    _jsons = sorted(p.name for p in _tdir.glob("*.json")) \
        if _tdir.exists() else []
    check("⭐ 旧行业主题 JSON 未回到生效目录", not _jsons, str(_jsons))

    # 归档目录仍在（保留历史，不删）
    _arch = ROOT / "_归档_旧行业主题"
    check("⭐ 归档目录保留（旧配置可追溯）",
          _arch.exists() and
          len(list(_arch.glob("*.json"))) == 2,
          str(sorted(p.name for p in _arch.glob("*.json"))
              if _arch.exists() else "无"))

    # 前端白名单
    _js = (ROOT / "06_中控面板" / "app.js").read_text(encoding="utf-8")
    check("⭐ 前端白名单只含两套",
          "['default', 'industry']" in _js)
    check("⭐ 前端无旧主题 key",
          "'beauty'" not in _js and "'catering'" not in _js)
except Exception as e:
    check("⭐ 只有 default / industry 两套", False, str(e))


# ═══════════════════════════════════════════════════════════════
section("④ 封版基线完整性")
try:
    import re as _re21
    _g = (ROOT / "08_测试" / "test_guardrails.py").read_text(encoding="utf-8")
    # ⛔⛔⛔ **排除 G24 自身的代码块**
    #   否则 G24 里写的 'section("G9 · 档位链' 字面量
    #   → 会被自己的正则匹配到 → 误报"G9 重复"
    _scan = _g.split("# G24 · 守卫编号唯一性")[0]
    # ⭐ 守卫编号清单（从 section() / print() 两种写法里抓）
    _gnums = set(_re21.findall(r'section\("(G\d+)', _scan))
    _gnums |= set(_re21.findall(r'── (G\d+)', _scan))
    for _gname in ("G9", "G10", "G11", "G12", "G13", "G14", "G15",
                   "G16", "G17", "G18", "G19", "G20", "G21",
                   "G22", "G23"):
        check(f"⭐ 守卫 {_gname} 在册", _gname in _gnums, f"缺 {_gname}")

    # ⛔ 守卫编号必须**唯一**（2026-11-26 实测踩到：
    #   注释写 G11/G12，section 却写 G9/G10 → G9/G10 各出现两次
    #   → 按编号排查会找错地方）
    import collections as _col
    _all = _re21.findall(r'section\("(G\d+)', _scan) + \
        _re21.findall(r'── (G\d+)', _scan)
    _dup = [k for k, v in _col.Counter(_all).items() if v > 1]
    check("⭐ 守卫编号唯一（无重复）", not _dup, str(_dup))

    # ⛔ 编号必须连续 G1..G21
    _nums = sorted(int(x[1:]) for x in set(_all))
    _expected = list(range(1, max(_nums) + 1)) if _nums else []
    check("⭐ 守卫编号连续无缺口（G1~G23，扫描排除 G24 自身）",
          _nums == _expected and max(_nums) == 23,
          f"实际 {_nums}")

    # 回归集含关键文件
    _td = ROOT / "08_测试"
    for _f in ("test_themes.py", "test_snapshot_restore.py",
               "test_version_safety.py", "test_download_http.py",
               "test_tasklist.py", "test_paywall_log.py"):
        check(f"⭐ 回归集含 {_f}", (_td / _f).exists())

    # 封版基线文档存在
    check("⭐ 封版基线文档存在",
          (ROOT / "00_架构设计" / "封版基线-20261126.md").exists())
except Exception as e:
    check("⭐ 守卫 G21 在册", False, str(e))


# ═══════════════════════════════════════════════════════════════
print(f"\n{'=' * 64}")
print(f"通过 {len(PASS)}  失败 {len(FAIL)}  待验证 {len(TODO)}")
if FAIL:
    print("\n失败明细：")
    for n, d in FAIL:
        print(f"  ❌ {n}" + (f"  → {d}" if d else ""))
if TODO:
    print("\n⏳ 待验证清单（**不改动现有代码**）：")
    for n, r in TODO:
        print(f"  · {n}" + (f" —— {r}" if r else ""))
print("=" * 64)
sys.exit(1 if FAIL else 0)
