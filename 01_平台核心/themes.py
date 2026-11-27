# -*- coding: utf-8 -*-
"""
主题皮肤体系
==============

⭐ 对应《需求基线》二、界面体系 ③ + 视觉规范

⛔⛔⛔ **核心约束：换皮肤不改布局**
   · 主题**只换**：配色 / 主视觉 / 装饰元素 / 图标套组 / 背景
   · 主题**绝不动**：布局 / 按钮位置 / 交互逻辑 / 业务规则
   → 实现方式：所有视觉走 CSS 变量，主题 = 覆盖变量表
   → 守卫会扫：主题文件里不得出现 `position`/`display`/`width`/`height` 等布局属性

⛔ **解锁逻辑（服务端）**
   · 订阅对应行业包 → 解锁该行业主题
   · 设置里可自由切换（已解锁的）
   · ⛔ **未订阅的主题不可选**（服务端判定，前端只隐藏/禁用）

⛔ **默认主题所有商家都能用**（基础皮肤）
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
THEME_DIR = ROOT / "04_工作流" / "themes"
THEME_DB = ROOT / "07_知识库" / "themes.sqlite"


@dataclass
class Theme:
    """一套主题皮肤（只含视觉变量）。"""
    key: str = ""
    name: str = ""
    desc: str = ""
    icon: str = "🎨"
    pack_id: str = ""            # ⭐ 关联行业包（空 = 基础主题，人人可用）
    builtin: bool = True         # 基础主题 = 不需要订阅
    vars: dict = field(default_factory=dict)      # CSS 变量覆盖表
    decorations: dict = field(default_factory=dict)  # 装饰元素配置
    version: str = "1.0.0"

    def to_dict(self, unlocked: bool = True, active: bool = False) -> dict:
        return {
            "key": self.key, "name": self.name, "desc": self.desc,
            "icon": self.icon, "pack_id": self.pack_id,
            "builtin": self.builtin, "unlocked": unlocked,
            "active": active, "version": self.version,
            # ⛔ **不返回 vars 全量**（体积大且前端不需要）
            #    → 前端靠 CSS 类切换，不靠 JS 注入变量
            "decorations": self.decorations,
        }


# ═════════════════════════════════════════════════════════════════════
#  双主题变量表（2026-11-25 严格按规范落地）
# ═════════════════════════════════════════════════════════════════════
# ⛔ **两套主题的参数全部固定写死** —— 不允许智能体自由发挥/微调
# ⛔ **只改**：色值、质感、阴影、毛玻璃、圆角、纹理、动效参数
# ⛔ **不改**：DOM 结构、页面布局、组件位置、间距、层级、Tab 结构

# ─────────────────────────────────────────────────────────────────
# 主题A｜系统主流默认主题（default）
#   商务、极简、干净、高效、企业工作台风、低饱和、高信息密度、稳重克制
# ─────────────────────────────────────────────────────────────────
DEFAULT_THEME_VARS = {
    # 色值
    "--bg": "#f6f7f9",                # 分区背景
    "--panel": "#ffffff",             # 面板
    "--card": "#ffffff",              # 卡片（纯白实底）
    "--surface-alt": "#fcfcfd",
    "--fg": "#1a1a1a",                # 文字主色
    "--muted": "#4a4a4a",             # 文字次要
    "--faint": "#b5b5b5",             # 置灰文字
    "--border": "#e4e7eb",
    "--accent": "#c0392b",            # 主色
    "--accent-soft": "#fdf0ee",
    "--accent-border": "#f3ccc6",
    "--on-accent": "#ffffff",
    "--btn-primary-hover": "#a93226",
    "--danger-strong": "#c0392b",
    "--svc-hover-border": "#f0d8d4",
    "--input-bg": "#ffffff",
    "--bubble-bot": "#ffffff",
    # 状态色
    "--ok": "#16794c", "--ok-soft": "#e9f7f0", "--ok-border": "#c6e9d8",
    "--ok-text": "#0f6b43",
    "--warn": "#b45309", "--warn-soft": "#fef6e7", "--warn-border": "#f5d9a8",
    "--warn-text": "#8a3f06",
    "--danger": "#b91c1c", "--danger-soft": "#fdeceb", "--danger-border": "#f2c9c6",
    "--danger-text": "#a83c38",
    "--info-text": "#1d4ed8", "--info-soft": "#e8eefc",
    "--neutral-soft": "#f1f3f5", "--neutral-text": "#6b7280",
    # 圆角（固定）
    "--radius": "14px",                # 卡片圆角
    "--radius-btn": "10px",            # 按钮圆角
    "--radius-modal": "16px",          # 弹窗圆角
    "--radius-sm": "8px",
    # 阴影（固定）
    "--shadow-card": "0 6px 18px rgba(0,0,0,0.06)",     # 卡片阴影
    "--shadow-soft": "0 2px 8px rgba(0,0,0,0.04)",      # 次级阴影
    "--shadow-nav": "0 1px 4px rgba(0,0,0,0.05)",       # 导航弱阴影
    # 毛玻璃（固定：仅顶部导航、弹窗、Toast）
    "--glass-bg": "rgba(255,255,255,0.85)",
    "--glass-blur": "blur(18px)",
    # 动效（固定）
    "--dur": "180ms",
    "--ease": "cubic-bezier(0.4, 0, 0.2, 1)",   # 线性稳重
    "--press-scale": "0.96",                      # 点击缩放
    # 纹理（无）
    "--texture": "none",
    "--glow": "none",
    "--hero-pattern": "none",
}

# ─────────────────────────────────────────────────────────────────
# 主题B｜行业高级质感主题（industry）
#   高级通透、轻磨砂、柔光质感、干净年轻化、轻奢商务、柔和呼吸感
#   ⭐ 主色跟随行业包 → 由 --accent 覆盖（美业/餐饮各自注入）
# ─────────────────────────────────────────────────────────────────
INDUSTRY_THEME_VARS = {
    # 色值（基底：极浅磨砂白底；主色由行业包覆盖）
    "--bg": "#faf8f6",
    "--panel": "#fffdfc",
    "--card": "rgba(255,255,255,0.72)",      # 轻度毛玻璃通透卡片
    "--surface-alt": "rgba(255,255,255,0.55)",
    "--fg": "#3d3239",
    "--muted": "#8b7d85",
    "--faint": "#b9adb2",
    "--border": "rgba(185,160,155,0.22)",
    "--accent": "#b98a86",                   # 默认（美业）；餐饮由行业包覆盖
    "--accent-soft": "rgba(185,138,134,0.12)",
    "--accent-border": "rgba(185,138,134,0.30)",
    "--on-accent": "#ffffff",
    "--btn-primary-hover": "#a87b77",
    "--danger-strong": "#b5645f",
    "--svc-hover-border": "rgba(185,138,134,0.26)",
    "--input-bg": "rgba(255,255,255,0.78)",
    "--bubble-bot": "rgba(255,255,255,0.80)",
    # 状态色（更柔、更浅、更通透）
    "--ok": "#5c8374", "--ok-soft": "rgba(92,131,116,0.12)",
    "--ok-border": "rgba(92,131,116,0.26)", "--ok-text": "#4a6d60",
    "--warn": "#b08a5a", "--warn-soft": "rgba(176,138,90,0.13)",
    "--warn-border": "rgba(176,138,90,0.26)", "--warn-text": "#8f6f45",
    "--danger": "#b5645f", "--danger-soft": "rgba(181,100,95,0.12)",
    "--danger-border": "rgba(181,100,95,0.26)", "--danger-text": "#9a5049",
    "--info-text": "#7d8fa8", "--info-soft": "rgba(125,143,168,0.13)",
    "--neutral-soft": "rgba(185,173,178,0.16)", "--neutral-text": "#8b7d85",
    # 圆角（统一加高）
    "--radius": "16px",
    "--radius-btn": "12px",
    "--radius-modal": "18px",
    "--radius-sm": "10px",
    # 阴影（更柔、更浅、更通透）
    "--shadow-card": "0 8px 26px rgba(120, 92, 86, 0.07)",
    "--shadow-soft": "0 3px 10px rgba(120, 92, 86, 0.05)",
    "--shadow-nav": "0 2px 12px rgba(120, 92, 86, 0.06)",
    # 毛玻璃（同一套参数，保证体验一致）
    "--glass-bg": "rgba(255,255,255,0.72)",
    "--glass-blur": "blur(18px)",
    # 动效（更柔和、回弹更细腻）
    "--dur": "260ms",
    "--ease": "cubic-bezier(0.34, 1.32, 0.64, 1)",   # 柔和回弹
    "--press-scale": "0.97",
    # 纹理 / 柔光
    "--texture": "none",
    "--glow": "radial-gradient(1200px 500px at 12% -8%, rgba(185,138,134,0.10), transparent 62%)",
    "--hero-pattern": "radial-gradient(680px 260px at 88% 12%, rgba(185,138,134,0.16), transparent 66%)",
}

#: ⭐ **装饰参数**（两套主题固定）
DEFAULT_DECORATIONS = {
    "hero_pattern": "none",
    "logo_shape": "square",
    "glass_nav": False,
    "texture": "none",
}

INDUSTRY_DECORATIONS = {
    "hero_pattern": "radial-gradient(680px 260px at 88% 12%, rgba(185,138,134,0.16), transparent 66%)",
    "logo_shape": "round",
    "glass_nav": True,
    "texture": "none",
}

#: ⭐ **兼容旧名**（避免其它模块 import 失败）
BASE_THEME_VARS = DEFAULT_THEME_VARS


class ThemeManager:
    """
    ⭐ **主题皮肤管理器**
    """

    def __init__(self, db_path: Path | None = None,
                 theme_dir: Path | None = None):
        self.db_path = Path(db_path) if db_path else THEME_DB
        self.theme_dir = Path(theme_dir) if theme_dir else THEME_DIR
        self._local = threading.local()
        self._init()

    def _c(self) -> sqlite3.Connection:
        con = getattr(self._local, "con", None)
        if con is None:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            con = sqlite3.connect(str(self.db_path), timeout=10,
                                  check_same_thread=False)
            con.row_factory = sqlite3.Row
            self._local.con = con
            try:
                con.executescript("""
                CREATE TABLE IF NOT EXISTS theme_settings (
                    tenant   TEXT PRIMARY KEY,
                    theme_key TEXT NOT NULL DEFAULT 'default',
                    updated_at REAL NOT NULL
                );
                """)
                con.commit()
            except Exception:
                pass
        return con

    def close(self):
        try:
            con = getattr(self._local, "con", None)
            if con is not None:
                con.close()
                self._local.con = None
        except Exception:
            pass

    def _init(self):
        self._c().commit()

    # ══════════════════════════════════════════════════════════════
    #  主题清单
    # ══════════════════════════════════════════════════════════════
    def themes(self) -> list[Theme]:
        """
        ⭐ **全部主题（严格两套）**

        ⛔⛔⛔ **2026-11-25 双主题重构**（用户规范原文）：
          "全局只保留两套正式主题，其余行业主题暂不开发、
           不渲染、不预留样式、不写冗余代码"

          · 主题A `default`  —— 系统主流默认主题（人人可用）
          · 主题B `industry` —— 行业高级质感主题（订阅行业包解锁）

        ⛔ **不再为每个行业包单独出主题**
           → 行业包只决定**主色**（美业 #b98a86 / 餐饮 #d97706）
           → 质感、圆角、阴影、动效**两套完全一致**
        """
        out = [
            Theme(key="default", name="默认商务",
                  desc="商务、极简、干净、高效 —— 全平台通用",
                  icon="🏢", pack_id="", builtin=True,
                  vars=dict(DEFAULT_THEME_VARS),
                  decorations=dict(DEFAULT_DECORATIONS),
                  version="1.0.0"),
            Theme(key="industry", name="行业质感",
                  desc="高级通透、轻磨砂、柔光质感 —— 订阅行业包解锁",
                  icon="✨", pack_id="", builtin=False,
                  vars=dict(INDUSTRY_THEME_VARS),
                  decorations=dict(INDUSTRY_DECORATIONS),
                  version="1.0.0"),
        ]
        return out

    def get_theme(self, key: str) -> Theme | None:
        for t in self.themes():
            if t.key == key:
                return t
        return None

    def theme_vars(self, key: str) -> dict:
        """主题的 CSS 变量表（前端注入用）。"""
        t = self.get_theme(key)
        return dict(t.vars) if t else {}

    # ══════════════════════════════════════════════════════════════
    #  解锁判定（服务端）
    # ══════════════════════════════════════════════════════════════
    def unlocked_themes(self, tenant: str, subscription=None,
                         pack_mount=None) -> list[str]:
        """
        ⭐ **该租户已解锁的主题 key 列表**

        ⛔ 判定链（服务端，fail-closed）：
          ① 基础主题 → 永远解锁
          ② 行业主题 → **必须订阅了对应行业包**
             （订阅来源：subscription 模块 或 pack_mount 绑定）
          ③ 判定异常 → **按未解锁处理**（不放行）
        """
        # ⛔⛔⛔ **双主题后默认 key = "default"**（2026-11-25）
        #   原来硬编码 "base" → 双主题下会把不存在的 key 塞进解锁列表
        out = ["default"]
        subs = set()
        if subscription is not None:
            try:
                sub = subscription.get(tenant)
                subs = {p["pack_id"] for p in (sub.packs or [])}
            except Exception:
                subs = set()
        if pack_mount is not None:
            try:
                for p in pack_mount.bound_packs(tenant):
                    subs.add(p["id"])
            except Exception:
                pass
        for t in self.themes():
            if t.builtin:
                # ⛔ 已在 out 里（避免重复：['default', 'default']）
                if t.key not in out:
                    out.append(t.key)
                continue
            # ⭐ **行业质感主题**：订阅**任一**行业包即解锁
            #   （双主题体系下不再按包区分主题，只区分"有没有订阅行业包"）
            if t.key == "industry" and subs:
                out.append(t.key)
                continue
            if t.pack_id and t.pack_id in subs:
                out.append(t.key)
        return out

    # ══════════════════════════════════════════════════════════════
    #  行业包主色（主题B 的 --accent 跟随行业包）
    # ══════════════════════════════════════════════════════════════
    def industry_accent(self, tenant: str, subscription=None,
                        pack_mount=None) -> str:
        """
        ⭐ **行业质感主题的主色**（跟随已订阅的行业包）

        ⛔ **无订阅 → 返回空**（用主题B 默认色）
        ⛔ **多个订阅 → 取第一个**（确定性：按 pack_id 排序）
        """
        #: ⭐ 行业包 → 主色（严格按用户规范：美业 #b98a86 / 餐饮 #d97706）
        PACK_ACCENTS = {
            "pack.beauty": "#b98a86",      # 美业
            "pack.catering": "#d97706",   # 餐饮
        }
        try:
            sub = subscription
            if sub is None:
                from subscription import get_subscription_manager
                sub = get_subscription_manager()
            s = sub.get(tenant)
            packs = sorted((p.get("pack_id") or "")
                            for p in (s.packs or []))
            for pid in packs:
                if pid in PACK_ACCENTS:
                    return PACK_ACCENTS[pid]
        except Exception:
            pass
        return ""

    # ══════════════════════════════════════════════════════════════
    #  当前主题 / 切换
    # ══════════════════════════════════════════════════════════════
    def current(self, tenant: str, subscription=None,
                pack_mount=None) -> str:
        """当前主题（未解锁的**自动回落到 base**）。"""
        row = self._c().execute(
            "SELECT theme_key FROM theme_settings WHERE tenant=?",
            (tenant,)).fetchone()
        key = row["theme_key"] if row else "default"
        unlocked = self.unlocked_themes(tenant, subscription, pack_mount)
        if key not in unlocked:
            return "default"
        return key

    def set_theme(self, tenant: str, theme_key: str,
                  subscription=None, pack_mount=None) -> dict:
        """
        ⭐ **切换主题**

        ⛔ **未解锁的主题 → 拒绝**（服务端判定，fail-closed）
        ⛔ 未知主题 → 拒绝
        """
        if not tenant:
            return {"ok": False, "error": "必须指定 tenant"}
        t = self.get_theme(theme_key)
        if not t:
            return {"ok": False, "error": f"未知主题：{theme_key}"}
        unlocked = self.unlocked_themes(tenant, subscription, pack_mount)
        if theme_key not in unlocked:
            return {"ok": False, "need_upgrade": True,
                    "error": f"「{t.name}」需要订阅对应行业包才能使用",
                    "pack_id": t.pack_id, "theme_key": theme_key}
        self._c().execute(
            "INSERT INTO theme_settings (tenant,theme_key,updated_at) "
            "VALUES(?,?,?) ON CONFLICT(tenant) DO UPDATE SET "
            "theme_key=excluded.theme_key, updated_at=excluded.updated_at",
            (tenant, theme_key, time.time()))
        self._c().commit()
        return {"ok": True, "tenant": tenant, "theme_key": theme_key,
                "theme_name": t.name}

    def list_for_tenant(self, tenant: str, subscription=None,
                        pack_mount=None) -> dict:
        """
        ⭐ **给商家看的主题清单**

        返回：当前主题 + 全部主题（含是否解锁）
        """
        unlocked = self.unlocked_themes(tenant, subscription, pack_mount)
        cur = self.current(tenant, subscription, pack_mount)
        items = []
        for t in self.themes():
            d = t.to_dict(unlocked=t.key in unlocked, active=(t.key == cur))
            # ⛔ 未解锁的**不返回变量表**（前端也拿不到 → 防止绕过）
            items.append(d)
        return {"tenant": tenant, "current": cur,
                "current_name": (self.get_theme(cur).name
                                 if self.get_theme(cur) else "默认商务"),
                "themes": items,
                "unlocked": unlocked}

    def css_for(self, tenant: str, subscription=None,
                pack_mount=None) -> dict:
        """
        ⭐ **给前端的主题信息**

        ⛔⛔⛔ **变量不在这里注入**（2026-11-25 实测踩到）
           原来返回 vars 让前端 `root.style.setProperty()` 内联注入
           → **内联样式优先级高于 CSS 规则**
           → `[data-theme="xxx"]` 的定义被完全压制 → **主题文件形同虚设**
           → 实测：改 data-theme 后页面颜色毫无变化

           → 修法：**变量由 `themes.css` 唯一提供**
             → 前端只改 `data-theme` 属性 → 浏览器自动重算（秒切、零 JS）
             → 天然保证「换皮肤不改布局」
             → JSON 里的 vars 只作**参考/校验**（见 vars_match_css）

        ⛔ 真正的解锁拦截在服务端 `set_theme`
        """
        cur = self.current(tenant, subscription, pack_mount)
        return {"current": cur,
                "vars": {},          # ⛔ 不下发（避免前端内联注入）
                "themes": [{"key": t.key, "name": t.name,
                            "icon": t.icon} for t in self.themes()]}

    def vars_match_css(self) -> dict:
        """
        ⭐ **校验：JSON 里的变量与 themes.css 是否一致**

        → 防止「改了 JSON 忘了改 CSS」（→ 主题切换没效果）
        → 守卫会调用
        """
        css = ""
        f = ROOT / "06_中控面板" / "themes.css"
        if f.exists():
            css = f.read_text(encoding="utf-8")
        out = {}
        for t in self.themes():
            m = re.search(rf'\[data-theme="{re.escape(t.key)}"\]\s*\{{(.*?)\n\}}',
                          css, re.S)
            if not m:
                out[t.key] = {"ok": False, "reason": "CSS 里没有该主题"}
                continue
            css_vars = set(re.findall(r"(--[a-z0-9-]+)\s*:", m.group(1)))
            json_vars = set(t.vars.keys())
            # ⛔ **装饰变量只放 CSS**（图案/柔光/纹理）→ CSS 独有不算不一致
            deco = {v for v in css_vars - json_vars
                    if v.startswith("--hero-") or v in ("--radius",
                        "--glow", "--texture", "--dur", "--ease",
                        "--press-scale", "--glass-bg", "--glass-blur",
                        "--shadow-nav")}
            missing = sorted(json_vars - css_vars)
            extra = sorted((css_vars - json_vars) - deco)
            out[t.key] = {"ok": not missing and not extra,
                          "missing_in_css": missing,
                          "extra_in_css": extra,
                          "decorative_only": sorted(deco),
                          "json_count": len(json_vars),
                          "css_count": len(css_vars)}
        return out


_TM: ThemeManager | None = None


def get_theme_manager() -> ThemeManager:
    global _TM
    if _TM is None:
        _TM = ThemeManager()
    return _TM
