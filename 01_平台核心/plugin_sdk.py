# -*- coding: utf-8 -*-
"""
插件 SDK
==========

⭐ 这是「让第三方能做出行业功能集」的契约
────────────────────────────────
用户要的能力（2026-11-24）：
  「平台里有许多公用工具；某几个行业的定制化功能还不错，想用可以单独购买」
  → 意味着**要有人能做出那些行业包**
  → 所以必须给出一份**照着抄就能写出插件**的 SDK + 文档 + 示例

────────────────────────────────
最小可用插件长什么样
────────────────────────────────
一个目录，里面：
    manifest.yaml     ← 元信息 + 声明需要哪个权益
    capabilities.py   ← 实现 CAPABILITIES 列表

就这两样。**不用碰平台任何代码。**

⚠️ 写插件时最容易踩的 5 个坑（都在下面标出来了）
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

try:
    import yaml
    _YAML_OK = True
except ImportError:                                     # pragma: no cover
    _YAML_OK = False

# ⛔ 路径深度：文件在 `01_平台核心/` → parent.parent 才是平台根
#    （parent.parent.parent 会跑到桌面 → 找不到能力包）
PLUGIN_DIR = Path(__file__).resolve().parent.parent / "02_能力包"

# 模板
MANIFEST_TEMPLATE = """\
# 插件清单（照着改就行）
id: {plugin_id}                 # ⛔ 唯一 id，必须带前缀，如 fruit.quality
name: {plugin_name}             # 显示名，商家在界面上看到的
version: 0.1.0
vendor: {vendor}                # 发布方
source: local                   # local（商家自己写）/ official（平台方发布）
summary: {summary}              # 一句话说清这个包干什么
icon: "📦"                      # 一个 emoji，商家看目录时用
requires: ""                    # ⛔ 需要哪个权益才能用，如 feat.insight
                              #    留空 = 所有档位都能用（免费版也能用）
agents: []                      # 附带的智能体模板名（对应 03_智能体模板/ 的子目录）
provides:                       # 声明提供哪些能力 id（平台会校验）
  - {plugin_id}.example
depends: []                     # 依赖的其他插件 id
min_platform: "1.0"
homepage: ""
"""

CAPABILITY_TEMPLATE = '''\
# -*- coding: utf-8 -*-
"""
{plugin_name} · 能力实现
========================

⚠️ 写插件的 5 个坑（都踩过）：
① **必须实现 Capability 契约**：继承 Capability，定义 id / name / inputs / outputs，
   实现 run(ctx, inputs) → CapabilityResult
② **inputs 声明的字段，运行时才保证有值** → 一定要用 .get()，别直接下标
③ **失败要返回 ok=False**，别抛异常 —— 抛异常会被编排器当成"步骤失败"，
   而返回 ok=False + degrade 描述能让上层优雅降级
④ **ctx.cost(金额, "说明")** 记模型成本；不记的话台账里成本是 0
⑤ **插件不能直接写数据库** → 数据要通过 ctx / 返回值交给平台处理
   （平台负责多租户隔离，插件自己写库会破坏隔离）
"""

import sys
from pathlib import Path

# ⛔ 让平台核心可导入（插件要能复用 Capability / RunContext）
_CORE = Path(__file__).resolve().parent.parent.parent / "01_平台核心"
if _CORE.is_dir() and str(_CORE) not in sys.path:
    sys.path.insert(0, str(_CORE))

from capability import Capability, CapabilityResult, RunContext  # noqa: E402


class ExampleCapability(Capability):
    """示例能力：把价格转成「每斤多少」和「省了多少」。"""

    id = "{plugin_id}.example"
    name = "{plugin_name} · 示例能力"
    category = "行业"
    desc = "示例：展示一个插件能力怎么写"
    inputs = ["price", "unit"]
    outputs = ["result"]
    status = "ready"

    def run(self, ctx: RunContext, inputs: dict) -> CapabilityResult:
        # ⛔ 用 .get()，别用 inputs["price"]
        price = inputs.get("price")
        unit = inputs.get("unit") or ""
        if not price:
            return CapabilityResult(
                ok=False, error="缺少价格",
                degrade="没有价格，无法计算")

        try:
            v = float(str(price).replace("元", "").strip())
        except (TypeError, ValueError):
            return CapabilityResult(
                ok=False, error=f"价格格式不对：{{price}}",
                degrade="价格看不懂，跳过换算")

        # 记成本（免费能力就记 0）
        ctx.cost(0.0, f"{{self.name}}（本地计算）")

        return CapabilityResult(
            ok=True,
            outputs={{"result": {{"price": v, "unit": unit, "text": f"{{v}} {{unit}}"}}}})


CAPABILITIES = [ExampleCapability()]
'''


def scaffold(target: Path, plugin_id: str, plugin_name: str,
             vendor: str = "", summary: str = "",
             source: str = "local") -> dict:
    """
    生成一个插件脚手架（可直接运行的最小插件）。

    ⛔ 这是「让第三方能做出行业包」的关键：
       光有文档没用，得**给一个能直接跑的起点**
    """
    target = Path(target)
    target.mkdir(parents=True, exist_ok=True)

    mf = target / "manifest.yaml"
    if not mf.exists():
        mf.write_text(MANIFEST_TEMPLATE.format(
            plugin_id=plugin_id, plugin_name=plugin_name,
            vendor=vendor or "自研", summary=summary or "自定义插件",
        ), encoding="utf-8")

    py = target / "capabilities.py"
    if not py.exists():
        py.write_text(CAPABILITY_TEMPLATE.format(
            plugin_id=plugin_id, plugin_name=plugin_name,
        ), encoding="utf-8")

    readme = target / "README.md"
    if not readme.exists():
        readme.write_text(f"""\
# {plugin_name}

由平台插件脚手架生成。

## 怎么用
1. 改 `manifest.yaml`：填 `id`（必须带前缀）、`name`、`summary`
2. 改 `capabilities.py`：改 `ExampleCapability` 的逻辑，必要时加更多能力
3. 把这个目录放到「安装 → 插件 → 从本地安装」，选这个目录
4. 平台会立刻加载，无需重启

## 写插件的 5 个坑
1. 必须继承 `Capability`，实现 `id/name/inputs/outputs/run`
2. `inputs` 里的字段运行时才保证有值 → 一律用 `.get()`
3. 失败返回 `ok=False` + `degrade`，别抛异常
4. 模型成本用 `ctx.cost(金额, "说明")` 记
5. 不要直接写数据库 → 数据交给平台处理（平台负责多租户隔离）

## 调试
平台会在「插件」页显示加载错误。常见原因：
- `manifest.yaml` 不是合法 YAML
- `id` 重复
- `CAPABILITIES` 列表里没有 `Capability` 实例
""", encoding="utf-8")

    return {
        "ok": True,
        "path": str(target),
        "files": ["manifest.yaml", "capabilities.py", "README.md"],
    }


def validate(target: Path) -> dict:
    """校验一个插件目录（安装前检查）。"""
    target = Path(target)
    problems = []

    mf = target / "manifest.yaml"
    if not mf.exists():
        problems.append("缺少 manifest.yaml")
    else:
        try:
            data = (yaml.safe_load(mf.read_text(encoding="utf-8"))
                    if _YAML_OK else json.loads(mf.read_text(encoding="utf-8")))
        except Exception as e:
            problems.append(f"manifest 解析失败：{e}")
            data = {}
        if not (data or {}).get("id"):
            problems.append("manifest 缺少 id")
        if not (data or {}).get("name"):
            problems.append("manifest 缺少 name")

    if not list(target.glob("*.py")):
        problems.append("没有任何 .py 文件")

    return {"ok": not problems, "problems": problems}


if __name__ == "__main__":
    import tempfile
    out = Path(tempfile.mkdtemp(prefix="sgai_plugin_")) / "demo.myplugin"
    r = scaffold(out, "demo.myplugin", "示例插件", summary="演示用")
    print("生成:", r)
    print("校验:", validate(out))
