# -*- coding: utf-8 -*-
"""
能力包契约（Capability Contract）
=================================

平台与能力包之间**唯一**的接口约定。

⛔⛔⛔ **为什么要有统一契约**（2026-11-23 立项时的第一性原理）
------------------------------------------------------------------------
1. **编排器不该知道任何能力的内部实现**
   → 否则每加一个能力就要改编排器 → 平台永远在改代码 → 不是平台，是脚本堆
   → 契约让编排器只认「id / inputs / outputs / run()」

2. **每次调用都要能记账**
   → 成本、耗时、成败必须归因到「哪一步、哪一次运行」
   → 契约强制每个能力返回统一的 `notes`（结构化记录）

3. **降级是能力自己的责任**
   → 「没 API key 还生不了图」这件事，只有能力自己知道怎么办
   → 能力必须自己返回 `degrade` 说明，编排器统一处理，**不阻塞全流程**

4. **能力可跨模板复用**
   → `poster.layered_poster` 同时服务生鲜团购和连锁餐饮
   → 复用成立的前提就是契约一致

用法：
    from capability import Capability, CapabilityResult, CapabilityRegistry

    class MyCap(Capability):
        id = "demo.echo"
        name = "回声"
        category = "demo"
        desc = "原样返回输入"
        inputs = ["text"]
        outputs = ["text"]
        requires = {}

        def run(self, ctx, inputs):
            return CapabilityResult(ok=True, outputs={"text": inputs.get("text", "")})

    registry = CapabilityRegistry()
    registry.register(MyCap())
"""

from __future__ import annotations

import json
import sys
import time
import traceback
import uuid
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any, Callable

# ═════════════════════════════════════════════════════════════════════
#  运行上下文（RunContext）
# ═════════════════════════════════════════════════════════════════════
@dataclass
class RunContext:
    """
    一次运行的上下文。能力通过它读平台级的东西：
      - 租户/工作区（多租户隔离的入口）
      - 知识库检索
      - 记账（cost/notes）
      - 已产出的中间产物（前面步骤的 outputs）
    """
    run_id: str = ""
    agent_id: str = ""
    tenant: str = "default"
    workspace: str = ""
    inputs: dict = field(default_factory=dict)      # 用户原始输入
    steps: dict = field(default_factory=dict)        # {step_id: outputs}
    notes: list = field(default_factory=list)        # 结构化记账
    knowledge: Any = None                            # 知识库句柄
    ledger: Any = None                               # 台账句柄
    opts: dict = field(default_factory=dict)         # 运行选项（如 dry_run）

    def fact(self, key: str, default=None):
        """读用户输入（带 fallback）。"""
        v = self.inputs.get(key)
        return default if v is None else v

    def prev(self, step_id: str, key: str, default=None):
        """读前一步的某个输出。"""
        return (self.steps.get(step_id) or {}).get(key, default)

    def note(self, kind: str, **kw):
        """记一笔账。kind 决定后续怎么统计（如 'cost' / 'cost_usd' / 'warn'）。"""
        rec = {"kind": kind, "t": time.time(), **kw}
        self.notes.append(rec)
        return rec

    def cost(self, yuan: float, what: str = ""):
        return self.note("cost", yuan=float(yuan), what=what)

    def warn(self, msg: str, **kw):
        return self.note("warn", msg=msg, **kw)


# ═════════════════════════════════════════════════════════════════════
#  能力返回值
# ═════════════════════════════════════════════════════════════════════
@dataclass
class CapabilityResult:
    ok: bool = True
    outputs: dict = field(default_factory=dict)
    notes: list = field(default_factory=list)
    degrade: str = ""          # 非空 = 降级了，但流程可以继续
    error: str = ""
    # ⛔ 闸门可以在能力内部提前拦（严重违规直接不出产物）
    blocked: bool = False
    block_reason: str = ""

    def to_dict(self) -> dict:
        d = asdict(self)
        return d


class CapabilityError(Exception):
    """能力执行失败（平台级异常，会中断当前步骤但保留证据）。"""


# ═════════════════════════════════════════════════════════════════════
#  能力基类
# ═════════════════════════════════════════════════════════════════════
class Capability:
    """所有能力包的基类。子类必须覆盖这些类属性。"""

    # ── 身份 ──
    id: str = ""
    name: str = ""
    category: str = ""
    desc: str = ""
    version: str = "1"

    # ── 契约 ──
    inputs: list[str] = []
    outputs: list[str] = []
    requires: dict = {}       # {"ARK_API_KEY": bool, "exe:chrome": bool}
    gates: list[str] = []     # 该能力自带的闸门 id
    status: str = "ready"     # ready / stub / disabled

    # ── 执行 ──
    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        raise NotImplementedError

    # ── 自检（平台启动时跑，列出不可用原因）──
    def preflight(self) -> tuple[bool, str]:
        """返回 (可用, 原因)。默认检查 requires 里的环境变量。"""
        import os
        for key, val in (self.requires or {}).items():
            if isinstance(val, bool) and val:
                # 需要环境变量存在
                if not os.environ.get(key) and not _read_env_file(key):
                    return False, f"缺少环境变量 {key}"
            elif isinstance(val, str) and val.startswith("exe:"):
                exe = val[4:]
                if not _which(exe):
                    return False, f"缺少可执行文件 {exe}"
        return True, ""

    def card(self) -> dict:
        """能力卡（给 UI 展示 + 给编排器读契约）。"""
        ok, why = self.preflight()
        return {
            "id": self.id, "name": self.name, "category": self.category,
            "desc": self.desc, "version": self.version,
            "inputs": list(self.inputs), "outputs": list(self.outputs),
            "requires": dict(self.requires or {}), "gates": list(self.gates),
            "status": self.status if ok else "stub",
            "unavailable_reason": "" if ok else why,
        }


# ═════════════════════════════════════════════════════════════════════
#  工具函数
# ═════════════════════════════════════════════════════════════════════
def _read_env_file(key: str) -> str:
    """从 hermes 的 .env 读一个 key（平台的外部依赖统一走这里）。"""
    import os
    from pathlib import Path
    p = Path(os.environ.get(
        "HERMES_ENV", r"C:\Users\cbw\AppData\Local\hermes\.env"))
    try:
        for line in p.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            if k.strip() == key:
                return v.strip().strip('"').strip("'")
    except Exception:
        pass
    return ""


def _which(exe: str) -> str:
    import shutil
    return shutil.which(exe) or (shutil.which(exe + ".cmd") or "")


# ═════════════════════════════════════════════════════════════════════
#  能力注册表
# ═════════════════════════════════════════════════════════════════════
class CapabilityRegistry:
    """
    能力注册表。平台启动时扫描能力包目录，把所有能力登记进来。

    ⛔ **为什么用「扫描目录」而不是「手写 import」**：
       手写 import 意味着加一个能力要改注册表 → 改代码 → 违反「加智能体不改代码」
       扫描目录 → 新建一个文件夹就自动生效
    """

    def __init__(self, root: Path | None = None):
        self.root = Path(root) if root else Path(__file__).resolve().parent.parent / "02_能力包"
        self._caps: dict[str, Capability] = {}
        self._errors: list[dict] = []

    # ── 发现 ──
    def discover(self) -> dict:
        """扫描能力包目录，加载所有能力。返回 {ok, loaded, errors}。"""
        self._caps.clear()
        self._errors.clear()
        if not self.root.is_dir():
            return {"ok": False, "loaded": 0, "errors": [{"cap": "", "error": f"能力目录不存在: {self.root}"}]}

        for pkg_dir in sorted(p for p in self.root.iterdir() if p.is_dir()):
            if pkg_dir.name.startswith("_") or pkg_dir.name.startswith("."):
                continue
            for py in sorted(pkg_dir.glob("*.py")):
                if py.name.startswith("_"):
                    continue
                try:
                    mod = self._import_file(py)
                except Exception as e:
                    self._errors.append({
                        "cap": f"{pkg_dir.name}/{py.name}",
                        "error": f"{type(e).__name__}: {e}",
                        "trace": traceback.format_exc(limit=3),
                    })
                    continue
                for obj in getattr(mod, "CAPABILITIES", []) or []:
                    if isinstance(obj, Capability):
                        self._caps[obj.id] = obj
        return {"ok": not self._errors, "loaded": len(self._caps), "errors": self._errors}

    def _import_file(self, py: Path):
        import importlib.util
        # ⛔⛔⛔ **能力包目录里是平铺的**（每个包一个文件夹，文件在包根）
        #    → `py.parent` 就是包目录 → `py.parent.parent` 是「02_能力包」
        #    → `py.parent.parent.parent` 才是平台根
        #    （之前写成了 parent.parent.parent.parent，多退了一层 → import 失败）
        pkg_dir = py.parent
        # ⛔⛔⛔ **路径优先级（2026-11-24 实测踩到两次）**
        #   ① 平台核心必须**最先** → 否则 `ledger.py` 会导入到 groupon 的那个
        #   ② vendor 目录必须**最后** → vendor 里也有 ledger/parser/assets
        #   ③ 能力包目录居中 → 能力包之间互相引用
        # 顺序错了的两种症状：
        #   - 平台核心排后 → ImportError: cannot import name 'Ledger'
        #   - vendor 排前 → 平台的 Ledger 被 groupon 的顶掉 → 属性对不上
        core = pkg_dir.parent.parent / "01_平台核心"
        vendor = pkg_dir.parent / "_vendor"
        for p in (pkg_dir,):
            if p.is_dir() and str(p) not in sys.path:
                sys.path.insert(0, str(p))
        if core.is_dir():
            while str(core) in sys.path:
                sys.path.remove(str(core))
            sys.path.insert(0, str(core))
        if vendor.is_dir():
            for sub in sorted(vendor.iterdir()):
                if sub.is_dir() and str(sub) not in sys.path:
                    sys.path.append(str(sub))
            # 清掉可能被外部路径污染的同名模块
            for name in ("ledger", "capability", "gates", "orchestrator",
                         "agent_registry", "parser", "assets"):
                mod = sys.modules.get(name)
                if mod is not None:
                    f = getattr(mod, "__file__", "") or ""
                    if "社群AI智能体平台" not in f and "智能工作台" in f:
                        sys.modules.pop(name, None)

        spec = importlib.util.spec_from_file_location(
            f"_cap_{pkg_dir.name}_{py.stem}", py)
        mod = importlib.util.module_from_spec(spec)
        # ⛔⛔⛔ **必须先注册进 sys.modules，再执行**（2026-11-23 实测踩到）
        #    原因：`@dataclass` 装饰器内部会做
        #        `sys.modules[cls.__module__].__dict__`
        #    → 模块没进 sys.modules → `sys.modules[...]` 是 None
        #    → AttributeError: 'NoneType' object has no attribute '__dict__'
        #    → 表现为「能力包加载失败」，但真实原因在 dataclass 内部
        #    ⛔ 而且必须**在 exec_module 之前**注册，否则 dataclass 拿不到
        mod_name = spec.name
        sys.modules[mod_name] = mod
        try:
            spec.loader.exec_module(mod)
        except Exception:
            sys.modules.pop(mod_name, None)
            raise
        return mod

    # ── 访问 ──
    def get(self, cid: str) -> Capability | None:
        return self._caps.get(cid)

    def all(self) -> list[Capability]:
        return list(self._caps.values())

    def cards(self) -> list[dict]:
        return [c.card() for c in self.all()]

    def by_category(self) -> dict:
        out: dict[str, list[dict]] = {}
        for c in self.all():
            out.setdefault(c.category, []).append(c.card())
        return out

    def __len__(self):
        return len(self._caps)
