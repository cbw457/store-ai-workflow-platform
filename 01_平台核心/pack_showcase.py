# -*- coding: utf-8 -*-
"""
行业包专属视图（预览 · 选购）
================================

⭐ 对应《需求基线》二、界面体系 ② + 三、订阅体系

  · **独立预览页**：展示该行业全部**工具 / 模板 / 能力**
  · **付费墙**：free 档**直接拦截** → 提示升级基础套餐
  · **叠加购买**：只有**基础付费套餐**才能叠加购买行业包
  · **单包独立改价**：默认 10 元/月，支持按包单独定价
  · 标签：试用中 / 已订阅 / 未解锁
"""

from __future__ import annotations

import math
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PACK_DIR = ROOT / "02_能力包"


class PackShowcase:
    """
    ⭐ **行业包展示与选购**
    """

    def __init__(self, mount=None, subscription=None):
        from pack_mount import get_mount
        from subscription import get_subscription_manager
        self.mount = mount or get_mount()
        self.subscription = subscription or get_subscription_manager()

    # ══════════════════════════════════════════════════════════════
    #  单包详情（工具 / 模板 / 能力）
    # ══════════════════════════════════════════════════════════════
    def detail(self, pack_id: str, tenant: str = "") -> dict:
        """⭐ **行业包详情**（预览页数据源）。"""
        pk = self.mount.get_pack(pack_id, tenant)
        if not pk:
            return {"ok": False, "error": f"行业包不存在：{pack_id}"}

        caps = self._capabilities(pack_id)
        templates = self._templates(pack_id, tenant)
        state = self._state(pack_id, tenant)

        return {
            "ok": True,
            "pack": {
                "id": pk["id"], "name": pk["name"], "icon": pk["icon"],
                "summary": pk["summary"], "version": pk["version"],
                "demo": pk["demo"], "provides": pk["provides"],
            },
            "capabilities": caps,
            "templates": templates,
            "state": state,
            "price": state["price"],
            "trial_days": state["trial_days"],
            "can_buy": state["can_buy"],
            "can_trial": state["can_trial"],
            "block_reason": state["block_reason"],
        }

    def _capabilities(self, pack_id: str) -> list[dict]:
        """包内能力清单（id / 中文名 / 说明 / 分类）。"""
        base = pack_id.split(".")[-1]
        for d in (f"pack_{base}", base):
            f = PACK_DIR / d / "capabilities.py"
            if not f.exists():
                continue
            try:
                import importlib.util
                spec = importlib.util.spec_from_file_location(
                    f"_pkcap_{d}", f)
                if not spec or not spec.loader:
                    continue
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                out = []
                for attr in dir(mod):
                    obj = getattr(mod, attr)
                    cid = getattr(obj, "id", None)
                    if isinstance(cid, str) and "." in cid:
                        out.append({
                            "id": cid,
                            "name": getattr(obj, "name", cid),
                            "desc": getattr(obj, "desc", ""),
                            "category": getattr(obj, "category", ""),
                            "status": getattr(obj, "status", "ready"),
                        })
                if out:
                    return out
            except Exception:
                continue
        return []

    def _templates(self, pack_id: str, tenant: str) -> list[dict]:
        """包相关模板（预置 + 商家自己的）。"""
        out = []
        try:
            from merchant_templates import PRESET_TEMPLATES
            for key, t in (PRESET_TEMPLATES or {}).items():
                out.append({"key": key, "name": t.get("name", key),
                            "desc": t.get("desc", ""),
                            "preset": True, "mine": False})
        except Exception:
            pass
        if tenant:
            try:
                from merchant_templates import get_store
                for t in get_store().list(tenant):
                    out.append({"key": t.get("template_key", ""),
                                "name": t.get("name", ""),
                                "desc": "", "preset": False, "mine": True,
                                "id": t.get("id")})
            except Exception:
                pass
        return out

    def _state(self, pack_id: str, tenant: str) -> dict:
        """
        ⭐ **包的订阅/试用状态 + 能否买/能否试用**

        ⛔ **付费墙规则（服务端）**
          · free 档 → **不能买**（提示升级基础套餐）
          · 基础付费档（basic 及以上）→ **可以叠加购买**
          · 已订阅 → 已开通
          · 试用中 → 显示试用剩余
        """
        from subscription import PACK_PRICES, PACK_TRIAL_DAYS
        price = float(PACK_PRICES.get(pack_id, 10))
        sub = self.subscription.get(tenant)
        plan = sub.plan
        packs = {p["pack_id"]: p for p in (sub.packs or [])}

        subscribed = pack_id in packs
        trial_active = bool(packs.get(pack_id, {}).get("trial_active"))
        trial_days_left = 0
        if trial_active:
            until = float(packs[pack_id].get("trial_until") or 0)
            trial_days_left = max(0, int(math.ceil((until - time.time())
                                                  / 86400)))

        # ⛔ free 档不能叠加买包
        is_paid_plan = plan != "free"
        can_buy = (not subscribed) and is_paid_plan
        block_reason = ""
        if subscribed:
            block_reason = "已开通"
        elif not is_paid_plan:
            block_reason = "基础套餐才能叠加购买行业包（当前是免费版）"

        can_trial = (not subscribed) and is_paid_plan

        label = ("已开通" if subscribed else
                 ("试用中" if trial_active else "未解锁"))

        return {
            "subscribed": subscribed,
            "trial_active": trial_active,
            "trial_days_left": trial_days_left,
            "trial_days": PACK_TRIAL_DAYS,
            "plan": plan,
            "is_paid_plan": is_paid_plan,
            "price": price,
            "can_buy": can_buy,
            "can_trial": can_trial,
            "block_reason": block_reason,
            "label": label,
        }

    # ══════════════════════════════════════════════════════════════
    #  集市
    # ══════════════════════════════════════════════════════════════
    def market(self, tenant: str = "") -> dict:
        """⭐ **行业包集市**（每张卡含能力预览 + 状态标签 + 价格）。"""
        from subscription import PACK_PRICES
        packs = self.mount.list_packs(tenant)
        items = []
        for p in packs:
            st = self._state(p["id"], tenant)
            caps = self._capabilities(p["id"])
            items.append({
                "id": p["id"], "name": p["name"], "icon": p["icon"],
                "summary": p["summary"], "demo": p["demo"],
                "state": st,
                "price": float(PACK_PRICES.get(p["id"], 10)),
                "trial_days": st["trial_days"],
                "capability_count": len(caps),
                "capability_preview": [
                    {"name": c["name"], "desc": c["desc"]}
                    for c in caps[:3]],
            })
        base = self.subscription.get(tenant)
        return {
            "tenant": tenant,
            "plan": base.plan,
            "is_paid_plan": base.plan != "free",
            "base_price": 29,
            "items": items,
        }

    # ══════════════════════════════════════════════════════════════
    #  购买（带付费墙）
    # ══════════════════════════════════════════════════════════════
    def buy(self, pack_id: str, tenant: str, trial: bool = False) -> dict:
        """
        ⭐ **购买 / 试用行业包**

        ⛔ free 档 → **直接拦截**（不进入下游）
        ⛔ 试用也是付费档专属
        """
        st = self._state(pack_id, tenant)
        if st["subscribed"]:
            return {"ok": False, "error": "已经开通了"}
        if not st["is_paid_plan"]:
            # ⭐ 付费墙埋点（2026-11-25）
            try:
                from paywall_log import log_paywall
                log_paywall(tenant, feature="feat.industry_pack",
                            source="pack_showcase",
                            detail=f"购买被拒 · pack={pack_id} · "
                                   f"plan={st['plan']}")
            except Exception:
                pass
            return {"ok": False, "need_upgrade": True,
                    "error": "基础套餐才能购买行业包。请先订阅基础套餐。",
                    "plan": st["plan"]}
        if trial and not st["can_trial"]:
            try:
                from paywall_log import log_paywall
                log_paywall(tenant, feature="feat.industry_pack",
                            source="pack_showcase",
                            detail=f"试用被拒 · pack={pack_id}")
            except Exception:
                pass
            return {"ok": False, "need_upgrade": True,
                    "error": "当前套餐不能试用行业包"}
        # 走订阅模块（价格/试用记录都在那里）
        r = self.subscription.subscribe_pack(tenant, pack_id, trial=trial)
        if not r.get("ok"):
            return r
        # ⛔ 绑定包（让包内技能在路由里可见）
        try:
            self.mount.bind(pack_id, tenant, entitlement=None, force=True)
        except Exception:
            pass
        return {"ok": True, "pack_id": pack_id, "price": r.get("price"),
                "trial": r.get("trial"),
                "trial_until": r.get("trial_until"),
                "message": ("试用已开启" if r.get("trial") else "已开通")}


_SHOWCASE: PackShowcase | None = None


def get_showcase() -> PackShowcase:
    global _SHOWCASE
    if _SHOWCASE is None:
        _SHOWCASE = PackShowcase()
    return _SHOWCASE
