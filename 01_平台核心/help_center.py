# -*- coding: utf-8 -*-
"""
平台底座 · 帮助中心（A3-6）
===========================

⭐ **静态 YAML，按场景分发**
  · 配置：`04_工作流/help_center.yaml`
  · 不做动态后台维护（用户拍板）
  · 未知场景 → 返回**全局兜底**（不报错、不空白）

⛔ 与「业务输出锁死」原则一致：
   引导文案是**预制模板**，不是模型现场生成
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HELP_YAML = ROOT / "04_工作流" / "help_center.yaml"


class HelpCenter:
    """帮助中心（静态配置读取 + 场景分发）。"""

    def __init__(self, cfg_path: Path | None = None):
        self.cfg_path = Path(cfg_path) if cfg_path else HELP_YAML
        self._data: dict | None = None

    # ── 载入 ──
    def _load(self) -> dict:
        if self._data is None:
            try:
                import yaml
                raw = self.cfg_path.read_text(encoding="utf-8")
                d = yaml.safe_load(raw) or {}
                self._data = d if isinstance(d, dict) else {}
            except Exception:
                # ⛔ 配置读不到 → 用内置兜底（**不抛异常**）
                #   帮助中心挂了不该拖垮整个页面
                self._data = {
                    "fallback": {
                        "title": "需要帮助？",
                        "tips": ["直接说你想做的事，我会帮你。"],
                        "links": [],
                    },
                    "scenes": {},
                }
        return self._data

    def reload(self) -> dict:
        """重新载入配置（改了 YAML 后可热更，不用重启）。"""
        self._data = None
        return self._load()

    # ── 场景分发 ──
    def get(self, scene: str = "") -> dict:
        """
        ⭐ **取某个场景的引导**

        ⛔ 未知/空场景 → 返回全局兜底（**不报错**）
        """
        d = self._load()
        scenes = d.get("scenes") or {}
        fb = d.get("fallback") or {}
        key = (scene or "").strip()
        item = scenes.get(key) if key else None
        if not isinstance(item, dict):
            item = fb
        return {
            "scene": key if isinstance(item, dict) and item is not fb else "",
            "title": str(item.get("title") or fb.get("title") or ""),
            "tips": [str(t) for t in (item.get("tips") or [])][:8],
            "example": str(item.get("example") or ""),
            "links": [
                {"scene": str(l.get("scene") or ""),
                 "label": str(l.get("label") or "")}
                for l in (item.get("links") or [])
                if isinstance(l, dict)
            ][:8],
            "is_fallback": (item is fb),
        }

    def scenes(self) -> list[str]:
        """列出所有可用场景。"""
        return sorted((self._load().get("scenes") or {}).keys())

    def all(self) -> dict:
        """全部场景（前端可一次性拿）。"""
        return {s: self.get(s) for s in self.scenes()}


_HELP: HelpCenter | None = None


def get_help_center() -> HelpCenter:
    global _HELP
    if _HELP is None:
        _HELP = HelpCenter()
    return _HELP
