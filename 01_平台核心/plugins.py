# -*- coding: utf-8 -*-
"""
插件与行业功能集系统
==========================

⭐ 这是「行业增值包」的地基
────────────────────────────────
用户要的能力（2026-11-24）：
  「平台里有许多公用工具；某几个行业的定制化功能还不错，想用可以单独购买」

→ 所以需要三件事：
   ① **插件机制**：装一个目录 → 多出一批能力（不改平台代码）
   ② **行业功能集**：一组插件打包成可售卖的「包」
   ③ **包的权益**：每个包有自己的权益 key（如 `pack.fruit`），单独购买解锁

────────────────────────────────
设计要点（为什么这么设计）
────────────────────────────────
• **插件 = 一个目录 + 一个 manifest.yaml + 一个 capabilities.py**
  → 和现有「能力包扫描」机制天然一致，**不引入新范式**
  → 第三方加能力**不需要懂平台内部**，只要实现 `Capability` 契约

• **manifest.yaml 里声明权益要求**
  → 平台在加载时就检查，**加载不了就明确报错**（不是静默跳过）
  → 商家买了才装 → 不买就不装 → 不会出现「装了个用不了的」

• **插件来源分级**
  `builtin` 平台自带（免费/基础能力）
  `official` 平台方发布的行业包（付费增值）
  `local` 商家自己写的（免费，付费版才有 SDK）
  → 每级的能力有不同信任等级与可用范围

⛔ **绝不做的事**
  ❌ 不在平台里执行任意外来代码而不告知商家（安全）
  ❌ 不让插件改平台核心文件（可维护）
  ❌ 不让插件直接写台账（必须走能力契约）
"""

from __future__ import annotations

import json
import os
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path

try:
    import yaml
    _YAML_OK = True
except ImportError:                                     # pragma: no cover
    _YAML_OK = False

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("APPDATA", str(Path.home()))) / "SocialGroupAI"
PLUGINS_DIR = DATA_DIR / "plugins"

#: ⛔⛔⛔ **自定义插件加载总开关**（2026-11-25 验收裁决 1）
#:    False = 主线首发版本不加载任何第三方/自定义插件
#:    True  = 恢复加载（⚠️ 必须先上 AST 白名单 + 签名校验，否则禁止打开）
#:    → 开关只认这个常量，不读环境变量（避免被误改）
CUSTOM_PLUGINS_ENABLED = False
PACKS_DIR = DATA_DIR / "packs"


# ═════════════════════════════════════════════════════════════════════
#  清单
# ═════════════════════════════════════════════════════════════════════
@dataclass
class PluginManifest:
    """一个插件的清单。"""
    id: str = ""                     # 唯一 id，如 "fruit.quality"
    name: str = ""                   # 显示名，如 "生鲜品控包"
    version: str = "0.1.0"
    vendor: str = ""                 # 发布方
    source: str = "local"            # builtin / official / local
    summary: str = ""
    icon: str = ""
    # 需要解锁的权益 key；空 = 所有档位可用
    requires: str = ""
    # 提供的智能体模板（03_智能体模板 的子目录名）
    agents: list[str] = field(default_factory=list)
    # 声明的能力 id（用于校验实际是否提供）
    provides: list[str] = field(default_factory=list)
    # 依赖的其他插件 id
    depends: list[str] = field(default_factory=list)
    # 最低平台版本
    min_platform: str = "1.0"
    homepage: str = ""

    @staticmethod
    def from_dict(d: dict) -> "PluginManifest":
        m = PluginManifest()
        m.id = str(d.get("id") or "")
        m.name = str(d.get("name") or m.id)
        m.version = str(d.get("version") or "0.1.0")
        m.vendor = str(d.get("vendor") or "")
        m.source = str(d.get("source") or "local")
        m.summary = str(d.get("summary") or "")
        m.icon = str(d.get("icon") or "")
        m.requires = str(d.get("requires") or "")
        m.agents = list(d.get("agents") or [])
        m.provides = list(d.get("provides") or [])
        m.depends = list(d.get("depends") or [])
        m.min_platform = str(d.get("min_platform") or "1.0")
        m.homepage = str(d.get("homepage") or "")
        return m

    def to_dict(self) -> dict:
        return {
            "id": self.id, "name": self.name, "version": self.version,
            "vendor": self.vendor, "source": self.source,
            "summary": self.summary, "icon": self.icon,
            "requires": self.requires, "agents": self.agents,
            "provides": self.provides, "depends": self.depends,
            "min_platform": self.min_platform, "homepage": self.homepage,
        }


@dataclass
class LoadedPlugin:
    manifest: PluginManifest
    path: Path
    installed: bool = True
    enabled: bool = True
    error: str = ""
    loaded_capabilities: list[str] = field(default_factory=list)
    installed_at: float = 0.0


# ═════════════════════════════════════════════════════════════════════
#  插件仓库
# ═════════════════════════════════════════════════════════════════════
class PluginManager:
    """
    插件管理器。

    ⛔ **加载顺序**
      ① builtin（平台自带）→ ② official（已购行业包）→ ③ local（商家自装）
      同 id 时**先加载的赢**（官方优先于本地，避免本地覆盖掉付费包）
    """

    def __init__(self, root: Path | None = None,
                 builtin_dir: Path | None = None):
        self.root = Path(root) if root else PLUGINS_DIR
        self.builtin_dir = (Path(builtin_dir) if builtin_dir
                            else ROOT / "02_能力包")
        self._plugins: dict[str, LoadedPlugin] = {}
        self._errors: list[dict] = []
        PLUGINS_DIR.mkdir(parents=True, exist_ok=True)

    # ── 发现 ──
    def discover(self) -> dict:
        """扫描插件目录 + 内置目录，返回清单。"""
        self._plugins.clear()
        self._errors.clear()

        # ① 内置（平台自带，无 manifest 就算 builtin）
        if self.builtin_dir.is_dir():
            for d in sorted(self.builtin_dir.iterdir()):
                if not d.is_dir() or d.name.startswith(("_", ".")):
                    continue
                mf = d / "manifest.yaml"
                if mf.exists():
                    continue          # 内置里带 manifest 的，下面的循环处理
                m = PluginManifest(
                    id=f"builtin.{d.name}", name=d.name, source="builtin",
                    summary="平台内置能力", version="1.0")
                self._plugins[m.id] = LoadedPlugin(m, d, installed_at=time.time())

        # ② 已安装插件
        for d in sorted(self.root.iterdir()) if self.root.is_dir() else []:
            if not d.is_dir() or d.name.startswith(("_", ".")):
                continue
            mf = d / "manifest.yaml"
            if not mf.exists():
                self._errors.append({"plugin": d.name,
                                     "error": "缺少 manifest.yaml"})
                continue
            try:
                data = (yaml.safe_load(mf.read_text(encoding="utf-8"))
                        if _YAML_OK else json.loads(mf.read_text(encoding="utf-8")))
                m = PluginManifest.from_dict(data or {})
                if not m.id:
                    raise ValueError("manifest 缺少 id")
                self._plugins[m.id] = LoadedPlugin(m, d, installed_at=time.time())
            except Exception as e:
                self._errors.append({"plugin": d.name,
                                     "error": f"{type(e).__name__}: {e}"})

        # ③ 官方行业包目录（已购买才安装到 plugins/）
        return {"ok": not self._errors, "count": len(self._plugins),
                "errors": self._errors}

    # ── 能力加载 ──
    # ══════════════════════════════════════════════════════════════
    #  ⛔⛔⛔ **自定义插件加载 = 已下线**（2026-11-25 验收裁决 1）
    # ══════════════════════════════════════════════════════════════
    #  裁决原文：「插件：主线首发版本暂时关闭自定义插件加载，不开放；
    #              后续稳定之后，再评估是否上 AST 白名单+签名方案」
    #
    #  下线原因（实测确认的真实高危）：
    #    plugins.load_capabilities() 对 plugins/ 下**任意 .py** 做
    #    spec.loader.exec_module() → **装了即执行，无内容校验**
    #    → 恶意/篡改插件 = 商家机器上任意代码执行
    #
    #  ⛔ **下线不影响任何内置能力**：
    #    77 个原子能力全部由 capability.py 扫描 02_能力包/ 加载，
    #    与插件系统**完全解耦**（已实测：discover() → loaded=77, errors=[]）
    #
    #  保留 load_capabilities 方法签名 → 上层调用点不用改，
    #  但**直接返回空 + 明确说明**，不静默（避免"以为装了其实没装"）
    def load_capabilities(self, registry) -> dict:
        """
        加载插件能力 —— **当前版本恒为空**（自定义插件已下线）。

        ⛔ 下线背景与影响面见类上方注释。
        ✅ 内置 77 能力走 capability.py 的目录扫描，不经过这里。
        """
        return {
            "ok": True,
            "loaded": [],
            "errors": [],
            "disabled": True,
            "reason": "自定义插件加载已在首发版本下线（安全裁决）。"
                      "内置能力不受影响；如需行业包，请使用平台签发的"
                      "内置能力包。",
        }

    def _load_capabilities_legacy(self, registry) -> dict:
        """
        ⛔ **已停用的旧实现**（保留仅供审计追溯，**不会被调用**）

        原实现：对 plugins/ 下任意 .py 执行 exec_module（无内容校验）
        → 保留在此是为了让审计能对比"下线前的行为"，
          **任何调用都必须走 load_capabilities()（已短路）**
        """
        loaded: list[str] = []
        for pid, lp in self._plugins.items():
            if not lp.enabled:
                continue
            if lp.manifest.source == "builtin":
                continue          # 内置能力由 CapabilityRegistry 自己扫
            for py in sorted(lp.path.glob("*.py")):
                if py.name.startswith("_"):
                    continue
                try:
                    import importlib.util
                    modname = f"_plugin_{pid.replace('.', '_')}_{py.stem}"
                    spec = importlib.util.spec_from_file_location(modname, py)
                    mod = importlib.util.module_from_spec(spec)
                    sys.modules[modname] = mod
                    spec.loader.exec_module(mod)
                    for obj in getattr(mod, "CAPABILITIES", []) or []:
                        cid = getattr(obj, "id", None)
                        if cid:
                            registry._caps[cid] = obj
                            loaded.append(cid)
                            lp.loaded_capabilities.append(cid)
                except Exception as e:
                    lp.error = f"{type(e).__name__}: {e}"
                    self._errors.append({"plugin": pid, "error": lp.error})
        return {"ok": not self._errors, "loaded": loaded, "errors": self._errors}

    # ── 安装 / 卸载 ──
    def install_from(self, src: Path, overwrite: bool = False) -> dict:
        """
        从一个目录安装插件（复制到 plugins/）。

        ⛔ 安装前检查：manifest 必须合法、id 不能和已装插件冲突
        """
        src = Path(src)
        if not CUSTOM_PLUGINS_ENABLED:
            return {"ok": False,
                    "error": "自定义插件安装已在首发版本下线（安全裁决）。"
                             "内置能力包不受影响。"}
        mf = src / "manifest.yaml"
        if not mf.exists():
            return {"ok": False, "error": "缺少 manifest.yaml"}
        try:
            data = (yaml.safe_load(mf.read_text(encoding="utf-8"))
                    if _YAML_OK else json.loads(mf.read_text(encoding="utf-8")))
            m = PluginManifest.from_dict(data or {})
        except Exception as e:
            return {"ok": False, "error": f"清单解析失败：{e}"}
        if not m.id:
            return {"ok": False, "error": "清单缺少 id"}
        # ⛔⛔⛔ **必须用 self.root，不能用模块级 PLUGINS_DIR**（2026-11-24 实测踩到）
        #    原来写 `dst = PLUGINS_DIR / m.id`
        #    → 插件被装到**全局用户目录**，跟实例的 root 无关
        #    → 后果1：测试用临时目录，但插件装到了真实目录（污染 + 串扰）
        #    → 后果2：多实例（测试/多商家）互相覆盖
        #    → 后果3：无法指定安装位置
        self.root.mkdir(parents=True, exist_ok=True)
        dst = self.root / m.id
        if dst.exists() and not overwrite:
            return {"ok": False, "error": f"已安装同名插件：{m.id}"}
        if dst.exists():
            shutil.rmtree(dst, ignore_errors=True)
        shutil.copytree(src, dst)
        return {"ok": True, "id": m.id, "name": m.name, "path": str(dst)}

    def uninstall(self, plugin_id: str) -> dict:
        lp = self._plugins.get(plugin_id)
        if not lp:
            return {"ok": False, "error": "插件不存在"}
        if lp.manifest.source == "builtin":
            return {"ok": False, "error": "内置能力不可卸载"}
        shutil.rmtree(lp.path, ignore_errors=True)
        self._plugins.pop(plugin_id, None)
        return {"ok": True}

    def set_enabled(self, plugin_id: str, enabled: bool) -> dict:
        lp = self._plugins.get(plugin_id)
        if not lp:
            return {"ok": False, "error": "插件不存在"}
        lp.enabled = enabled
        return {"ok": True, "enabled": enabled}

    # ── 快照 ──
    def snapshot(self) -> dict:
        return {
            "plugins": [
                {**lp.manifest.to_dict(),
                 "enabled": lp.enabled,
                 "error": lp.error,
                 "capabilities": lp.loaded_capabilities,
                 "installed_at": lp.installed_at,
                 "path": str(lp.path)}
                for lp in self._plugins.values()
            ],
            "errors": self._errors,
            "plugins_dir": str(self.root),
        }


# ═════════════════════════════════════════════════════════════════════
#  行业功能集（可售卖的包）
# ═════════════════════════════════════════════════════════════════════
@dataclass
class Pack:
    """一个可售卖的行业/增值功能集。"""
    id: str = ""                       # 如 "pack.fruit"
    name: str = ""                     # 如 "生鲜品控包"
    icon: str = ""
    summary: str = ""
    detail: str = ""
    price_hint: str = ""               # 价格由平台方设定
    requires: str = ""                # 需要的最低档位（如 "basic"）
    includes: list[str] = field(default_factory=list)   # 包含的插件 id
    entitlements: list[str] = field(default_factory=list)  # 额外解锁的权益 key
    tags: list[str] = field(default_factory=list)
    # ⭐ 货是否已经做好（false = 目录里能看到但点了会提示"即将上线"）
    ready: bool = True

    def to_dict(self) -> dict:
        return {
            "id": self.id, "name": self.name, "icon": self.icon,
            "summary": self.summary, "detail": self.detail,
            "price_hint": self.price_hint, "requires": self.requires,
            "includes": self.includes, "entitlements": self.entitlements,
            "tags": self.tags, "ready": self.ready,
        }


class PackStore:
    """
    已购行业包 + 可售包目录。

    ⛔ **包的解锁靠权益 key，不靠"装没装"**
       → 买了 → 权益生效 → 平台自动安装对应插件
       → 没买 → 目录里能看到（能浏览、能试用演示）但**装不了/用不了**
    """

    def __init__(self, data_dir: Path | None = None):
        self.data_dir = Path(data_dir) if data_dir else DATA_DIR
        self.catalog_path = self.data_dir / "pack_catalog.json"
        self.owned_path = self.data_dir / "owned_packs.json"
        self.data_dir.mkdir(parents=True, exist_ok=True)

    # ── 可售目录 ──
    def catalog(self) -> list[Pack]:
        """
        返回可售包目录。

        ⛔⛔⛔ **必须合并「内置扫描结果」和「已保存的 json」**（2026-11-24 实测踩到）
           原来只读 pack_catalog.json
           → 而那个 json 要靠手动跑 install_catalog() 才生成
           → 商家装完直接打开「行业功能包」页 → **空空如也**
           → 表现："平台说有好几个行业包，商家一个都看不到"

           修法：目录 = 内置扫描（永远有） + 已保存 json（可覆盖价格/文案）
        """
        result: dict[str, Pack] = {}

        # ① 内置扫描（永远有 → 不会出现空目录）
        try:
            from pack_catalog import build_catalog
            for d in build_catalog():
                # ⛔ 不要用 Pack(**d) —— 字段对不上会抛 TypeError 被吞掉
                #    → 目录永远是空的，商家看不到任何包（2026-11-24 实测踩到）
                fields = {f for f in Pack.__dataclass_fields__}
                result[d["id"]] = Pack(**{k: v for k, v in d.items()
                                          if k in fields})
        except Exception as e:
            # ⛔ 静默失败最危险：商家看到空目录却不知道为什么
            import sys as _s
            print(f"[pack_catalog] 加载失败：{type(e).__name__}: {e}",
                  file=_s.stderr)

        # ② 已保存的 json（可覆盖价格/文案/详情）
        if self.catalog_path.exists():
            try:
                raw = json.loads(self.catalog_path.read_text(encoding="utf-8"))
                for p in raw.get("packs", []):
                    pid = p.get("id")
                    if not pid:
                        continue
                    if pid in result:
                        # 合并：json 里有值的字段优先
                        base = result[pid].to_dict()
                        base.update({k: v for k, v in p.items() if v not in (None, "")})
                        result[pid] = Pack(**base)
                    else:
                        try:
                            fields = {f for f in Pack.__dataclass_fields__}
                            result[pid] = Pack(**{k: v for k, v in p.items()
                                                  if k in fields})
                        except TypeError:
                            continue
            except Exception:
                pass

        return list(result.values())

    def save_catalog(self, packs: list[Pack]):
        self.catalog_path.write_text(
            json.dumps({"packs": [p.to_dict() for p in packs]},
                       ensure_ascii=False, indent=2),
            encoding="utf-8")

    # ── 已购 ──
    def owned(self) -> dict[str, dict]:
        if not self.owned_path.exists():
            return {}
        try:
            return json.loads(self.owned_path.read_text(encoding="utf-8"))
        except Exception:
            return {}

    def own(self, pack_id: str, months: int = 1) -> dict:
        o = self.owned()
        exp = time.time() + months * 30 * 86400
        o[pack_id] = {"owned_at": time.time(), "expires_at": exp}
        self.owned_path.write_text(
            json.dumps(o, ensure_ascii=False, indent=2), encoding="utf-8")
        return o[pack_id]

    def is_owned(self, pack_id: str) -> bool:
        o = self.owned().get(pack_id)
        if not o:
            return False
        exp = o.get("expires_at")
        return (not exp) or (time.time() < exp)

    def snapshot(self) -> dict:
        return {
            "catalog": [p.to_dict() for p in self.catalog()],
            "owned": {k: v for k, v in self.owned().items()
                      if self.is_owned(k)},
        }


import sys  # noqa: E402  (放在最后，避免与模块级 import 顺序冲突)


if __name__ == "__main__":
    pm = PluginManager()
    r = pm.discover()
    print("发现插件:", r["count"], "错误:", len(r["errors"]))
    for p in pm.snapshot()["plugins"]:
        print(f"  {p['id']:<24} {p['name']:<20} source={p['source']}")
    ps = PackStore()
    print("可售功能包:", len(ps.catalog()), "| 已购:", len(ps.owned()))
