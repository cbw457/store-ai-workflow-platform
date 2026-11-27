# -*- coding: utf-8 -*-
"""
主题皮肤体系测试（双主题版 · 2026-11-25）
============================================

覆盖：
  ① **严格两套**（default / industry），旧 key 全部清除
  ② 解锁判定（订阅**任一**行业包 → 解锁 industry）
  ③ 切换（未解锁 → 拒绝，fail-closed）
  ④ 主题A / 主题B 固定参数（规范硬性值）
  ⑤ 行业包主色（美业 / 餐饮）
  ⑥ **换皮肤不改布局**（主题文件禁布局属性）
  ⑦ 硬编码颜色收拢

用法：python 08_测试/test_themes.py
"""

from __future__ import annotations

import re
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


from themes import (ThemeManager, DEFAULT_THEME_VARS,     # noqa: E402
                    INDUSTRY_THEME_VARS)


# ═══════════════════════════════════════════════════════════════
section("① 严格两套主题")
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
    tm = ThemeManager(Path(td) / "t.sqlite")
    keys = [t.key for t in tm.themes()]
    check("⭐ 只有两套主题", len(keys) == 2, str(keys))
    check("⭐ key = default / industry",
          sorted(keys) == ["default", "industry"], str(sorted(keys)))
    check("default 人人可用（builtin）",
          tm.get_theme("default").builtin is True)
    check("industry 需订阅解锁（非 builtin）",
          tm.get_theme("industry").builtin is False)
    check("⭐ 旧 key 全部清除",
          not any(k in ("base", "beauty", "catering") for k in keys),
          str(keys))
    check("主题名是中文可读",
          "商务" in tm.get_theme("default").name and
          "质感" in tm.get_theme("industry").name,
          f'{tm.get_theme("default").name} / '
          f'{tm.get_theme("industry").name}')
    tm.close()


# ═══════════════════════════════════════════════════════════════
section("② 解锁判定 + ③ 切换（fail-closed）")
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
    tm = ThemeManager(Path(td) / "t.sqlite")

    class NoSub:
        def get(self, tenant):
            return type("S", (), {"packs": []})()

    class BeautySub:
        def get(self, tenant):
            return type("S", (), {"packs": [{"pack_id": "pack.beauty",
                                             "price": 10}]})()

    class CateringSub:
        def get(self, tenant):
            return type("S", (), {"packs": [{"pack_id": "pack.catering",
                                             "price": 10}]})()

    # 未订阅
    un = tm.unlocked_themes("T1", NoSub())
    check("⭐ 未订阅 → 只有 default", un == ["default"], str(un))
    r = tm.set_theme("T1", "industry", subscription=NoSub())
    check("⭐ 未订阅切 industry 被拒", r.get("ok") is False, str(r))
    check("⭐ 拒绝时 need_upgrade", r.get("need_upgrade") is True, str(r))
    check("⭐ 当前主题回落 default",
          tm.current("T1", NoSub()) == "default",
          tm.current("T1", NoSub()))

    # 订阅美业
    un2 = tm.unlocked_themes("T1", BeautySub())
    check("⭐ 订阅美业包 → 解锁 industry",
          "industry" in un2, str(un2))
    r2 = tm.set_theme("T1", "industry", subscription=BeautySub())
    check("⭐ 订阅后可切换", r2.get("ok") is True, str(r2))
    check("⭐ 切换后当前主题 = industry",
          tm.current("T1", BeautySub()) == "industry",
          tm.current("T1", BeautySub()))

    # 订阅餐饮（同样解锁 industry —— 双主题不按包区分）
    un3 = tm.unlocked_themes("T2", CateringSub())
    check("⭐ 订阅餐饮包 → 也解锁 industry",
          "industry" in un3, str(un3))

    # ⛔ 订阅失效 → 回落
    r3 = tm.set_theme("T2", "industry", subscription=CateringSub())
    check("订阅后可切（餐饮）", r3.get("ok") is True, str(r3))
    check("⭐ 订阅失效后回落 default",
          tm.current("T2", NoSub()) == "default",
          tm.current("T2", NoSub()))
    tm.close()


# ═══════════════════════════════════════════════════════════════
section("④ 主题A / 主题B 固定参数")
check("⭐ 主题A 主色 #c0392b",
      DEFAULT_THEME_VARS["--accent"] == "#c0392b",
      DEFAULT_THEME_VARS.get("--accent"))
check("⭐ 主题A 分区背景 #f6f7f9",
      DEFAULT_THEME_VARS["--bg"] == "#f6f7f9",
      DEFAULT_THEME_VARS.get("--bg"))
check("⭐ 主题A 文字主色 #1a1a1a",
      DEFAULT_THEME_VARS["--fg"] == "#1a1a1a",
      DEFAULT_THEME_VARS.get("--fg"))
check("⭐ 主题A 文字次要 #4a4a4a",
      DEFAULT_THEME_VARS["--muted"] == "#4a4a4a",
      DEFAULT_THEME_VARS.get("--muted"))
check("⭐ 主题A 置灰 #b5b5b5",
      DEFAULT_THEME_VARS["--faint"] == "#b5b5b5",
      DEFAULT_THEME_VARS.get("--faint"))
check("⭐ 主题A 卡片圆角 14px",
      DEFAULT_THEME_VARS["--radius"] == "14px",
      DEFAULT_THEME_VARS.get("--radius"))
check("⭐ 主题A 按钮圆角 10px",
      DEFAULT_THEME_VARS["--radius-btn"] == "10px",
      DEFAULT_THEME_VARS.get("--radius-btn"))
check("⭐ 主题A 弹窗圆角 16px",
      DEFAULT_THEME_VARS["--radius-modal"] == "16px",
      DEFAULT_THEME_VARS.get("--radius-modal"))
check("⭐ 主题A 卡片阴影固定",
      DEFAULT_THEME_VARS["--shadow-card"] == "0 6px 18px rgba(0,0,0,0.06)",
      DEFAULT_THEME_VARS.get("--shadow-card"))
check("⭐ 主题A 次级阴影固定",
      DEFAULT_THEME_VARS["--shadow-soft"] == "0 2px 8px rgba(0,0,0,0.04)",
      DEFAULT_THEME_VARS.get("--shadow-soft"))
check("⭐ 主题A 毛玻璃 85% + 18px",
      "0.85" in DEFAULT_THEME_VARS["--glass-bg"] and
      "18px" in DEFAULT_THEME_VARS["--glass-blur"],
      f'{DEFAULT_THEME_VARS.get("--glass-bg")} / '
      f'{DEFAULT_THEME_VARS.get("--glass-blur")}')
check("⭐ 主题A 无纹理无渐变无光斑",
      DEFAULT_THEME_VARS["--texture"] == "none" and
      DEFAULT_THEME_VARS["--glow"] == "none" and
      DEFAULT_THEME_VARS["--hero-pattern"] == "none",
      f'{DEFAULT_THEME_VARS.get("--texture")} / '
      f'{DEFAULT_THEME_VARS.get("--glow")}')
check("⭐ 主题A 点击缩放 0.96",
      DEFAULT_THEME_VARS["--press-scale"] == "0.96",
      DEFAULT_THEME_VARS.get("--press-scale"))

check("⭐ 主题B 卡片圆角 16px（统一加高）",
      INDUSTRY_THEME_VARS["--radius"] == "16px",
      INDUSTRY_THEME_VARS.get("--radius"))
check("⭐ 主题B 卡片是毛玻璃",
      "rgba" in INDUSTRY_THEME_VARS["--card"],
      INDUSTRY_THEME_VARS.get("--card"))
check("⭐ 主题B 点击缩放 0.97",
      INDUSTRY_THEME_VARS["--press-scale"] == "0.97",
      INDUSTRY_THEME_VARS.get("--press-scale"))
check("⭐ 主题B 动效更柔（时长更长）",
      INDUSTRY_THEME_VARS["--dur"] > DEFAULT_THEME_VARS["--dur"],
      f'{INDUSTRY_THEME_VARS.get("--dur")} vs '
      f'{DEFAULT_THEME_VARS.get("--dur")}')
check("⭐ 主题B 柔和回弹曲线",
      "1.32" in INDUSTRY_THEME_VARS["--ease"],
      INDUSTRY_THEME_VARS.get("--ease"))
check("⭐ 主题B 阴影更浅（更通透）",
      INDUSTRY_THEME_VARS["--shadow-card"] !=
      DEFAULT_THEME_VARS["--shadow-card"])
check("⭐ 两套动效时长都 ≤320ms",
      int(DEFAULT_THEME_VARS["--dur"].replace("ms", "")) <= 320 and
      int(INDUSTRY_THEME_VARS["--dur"].replace("ms", "")) <= 320,
      f'{DEFAULT_THEME_VARS.get("--dur")} / '
      f'{INDUSTRY_THEME_VARS.get("--dur")}')


# ═══════════════════════════════════════════════════════════════
section("⑤ 行业包主色")
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
    tm = ThemeManager(Path(td) / "t.sqlite")

    class NoSub:
        def get(self, tenant):
            return type("S", (), {"packs": []})()

    class BeautySub:
        def get(self, tenant):
            return type("S", (), {"packs": [{"pack_id": "pack.beauty",
                                             "price": 10}]})()

    class CateringSub:
        def get(self, tenant):
            return type("S", (), {"packs": [{"pack_id": "pack.catering",
                                             "price": 10}]})()

    check("⭐ 无订阅 → 无主色",
          tm.industry_accent("T1", NoSub()) == "",
          repr(tm.industry_accent("T1", NoSub())))
    check("⭐ 美业包 → #b98a86",
          tm.industry_accent("T1", BeautySub()) == "#b98a86",
          tm.industry_accent("T1", BeautySub()))
    check("⭐ 餐饮包 → #d97706",
          tm.industry_accent("T2", CateringSub()) == "#d97706",
          tm.industry_accent("T2", CateringSub()))
    tm.close()


# ═══════════════════════════════════════════════════════════════
section("⑥ 换皮肤不改布局")
css = (ROOT / "06_中控面板" / "themes.css").read_text(encoding="utf-8")
# 装饰块豁免
scan = []
dec = False
for ln in css.split("\n"):
    s = ln.strip()
    if "DECOR_BLOCK_START" in s:
        dec = True
        continue
    if "DECOR_BLOCK_END" in s:
        dec = False
        continue
    if dec or s.startswith("--") or s.startswith("/*") or s.startswith("*"):
        continue
    scan.append(ln)
scan = re.sub(r"border-[a-z-]*width\s*:", "", "\n".join(scan))
bad = []
for pat in [r"\bdisplay\s*:", r"\bflex\s*:", r"\bgrid\s*:",
            r"\bposition\s*:", r"(?<![-a-z])width\s*:",
            r"(?<![-a-z])height\s:", r"\bmargin\s*:", r"\bpadding\s*:",
            r"\bz-index\s*:", r"\bfloat\s*:"]:
    if re.search(pat, scan):
        bad.append(pat)
check("⭐ 主题文件不含布局属性", not bad, "; ".join(bad))

keys = sorted(set(re.findall(r'\[data-theme="([a-z_]+)"\]', css)))
check("⭐ themes.css 只有两套",
      keys == ["default", "industry"], str(keys))


# ═══════════════════════════════════════════════════════════════
section("⑦ 硬编码颜色收拢")
app = (ROOT / "06_中控面板" / "app.css").read_text(encoding="utf-8")
body_lines = []
in_vars = False
for ln in app.split("\n"):
    s = ln.strip()
    if s.startswith(":root") or s.startswith("[data-theme"):
        in_vars = True
    if in_vars:
        if s == "}":
            in_vars = False
        continue
    body_lines.append(ln)
raw = re.findall(r"#[0-9a-fA-F]{3,8}\b", "\n".join(body_lines))
check("⭐ app.css 无裸色", not raw, f"{len(raw)} 处: {raw[:4]}")

js = (ROOT / "06_中控面板" / "app.js").read_text(encoding="utf-8")
js_code = "\n".join(l for l in js.split("\n")
                    if not l.strip().startswith("//"))
inject = [l for l in js_code.split("\n")
          if "setProperty" in l and "--accent" not in l]
check("⭐ 前端不内联注入 CSS 变量（除 --accent）", not inject,
      str(inject[:2]))
check("⭐ 前端白名单只含两套",
      "['default', 'industry']" in js)
check("⭐ 前端无旧主题 key",
      "'beauty'" not in js and "'catering'" not in js)


# ═══════════════════════════════════════════════════════════════
print(f"\n{'=' * 64}")
print(f"通过 {len(PASS)}  失败 {len(FAIL)}")
if FAIL:
    print("\n失败明细：")
    for n, d in FAIL:
        print(f"  ❌ {n}" + (f"  → {d}" if d else ""))
print("=" * 64)
sys.exit(1 if FAIL else 0)
