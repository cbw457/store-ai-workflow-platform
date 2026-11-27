# -*- coding: utf-8 -*-
"""
智能体注册表（Agent Registry）
================================

一个智能体 = 一个文件夹 + 一个 `agent.yaml`。
平台启动时扫描 `03_智能体模板/`，把每个智能体的卡加载进来。

⛔⛔⛔ **铁律：智能体是数据，不是代码**
------------------------------------------------------------------------
加一个业务智能体的完整流程：
    1. mkdir 03_智能体模板/<id>/
    2. 写 agent.yaml
    3. 重启平台（或调 /api/agents/reload）
→ **平台代码零改动**。

这不是"约定"，是**机制**：
  - YAML 里只能引用「已注册的能力 id」→ 引用不存在的能力会在加载时明确报错
  - YAML 里只能引用「已注册的闸门 id」→ 同上
  - 加载器做**静态校验**（能力存在？闸门存在？数据流连不连得上？）
    → 加智能体写错了，**在加载时就报错**，不是跑到一半才炸

为什么较劲：
  平台真正的价值 = 别人不改你的代码就能加智能体。
  如果 YAML 能随便写错然后运行时才炸，那"零改动"就是假的。
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field, asdict
from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover
    yaml = None

ROOT = Path(__file__).resolve().parent.parent
TEMPLATES_DIR = ROOT / "03_智能体模板"


# ═════════════════════════════════════════════════════════════════════
#  智能体卡
# ═════════════════════════════════════════════════════════════════════
@dataclass
class StepSpec:
    id: str
    capability: str
    inputs: list[str] = field(default_factory=list)
    outputs: list[str] = field(default_factory=list)
    optional: bool = False          # 这一步失败不阻塞后续
    title: str = ""
    note: str = ""


@dataclass
class AgentCard:
    id: str
    name: str
    version: str = "1"
    category: str = ""
    desc: str = ""
    pipeline: list[StepSpec] = field(default_factory=list)
    gates: list[str] = field(default_factory=list)
    gate_severity: str = "block"
    human_confirm: bool = True
    human_confirm_reason: str = ""
    knowledge_write_back: list[str] = field(default_factory=list)
    inputs: list[str] = field(default_factory=list)     # 需要商家提供的输入
    outputs: list[str] = field(default_factory=list)    # 该智能体最终产出
    template_dir: str = ""
    status: str = "ready"
    issues: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["pipeline"] = [asdict(s) if not isinstance(s, dict) else s
                         for s in self.pipeline]
        return d


# ═════════════════════════════════════════════════════════════════════
#  加载器
# ═════════════════════════════════════════════════════════════════════
class AgentRegistry:
    def __init__(self, templates_dir: Path | None = None,
                 capability_registry=None, gate_registry=None):
        self.dir = Path(templates_dir) if templates_dir else TEMPLATES_DIR
        self.caps = capability_registry
        self.gates = gate_registry
        self._agents: dict[str, AgentCard] = {}
        self._lock = threading.RLock()

    # ── 扫描加载 ──
    def load_all(self) -> dict:
        with self._lock:
            self._agents.clear()
            if not self.dir.is_dir():
                return {"ok": False, "loaded": 0, "errors": ["模板目录不存在"]}
            errors: list[str] = []
            for d in sorted(p for p in self.dir.iterdir() if p.is_dir()):
                y = d / "agent.yaml"
                if not y.is_file():
                    continue
                try:
                    card = self.load_one(y)
                    if card:
                        self._agents[card.id] = card
                except Exception as e:
                    errors.append(f"{d.name}: {type(e).__name__}: {e}")
            return {"ok": not errors, "loaded": len(self._agents), "errors": errors}

    def load_one(self, ypath: Path) -> AgentCard | None:
        if yaml is None:
            raise RuntimeError("缺少 PyYAML，无法解析 agent.yaml（pip install pyyaml）")
        raw = yaml.safe_load(ypath.read_text(encoding="utf-8")) or {}
        if not raw.get("id"):
            raise ValueError("agent.yaml 缺少 id")

        steps: list[StepSpec] = []
        for i, s in enumerate(raw.get("pipeline") or []):
            steps.append(StepSpec(
                id=s.get("id") or f"step{i+1}",
                capability=s.get("capability") or "",
                inputs=list(s.get("inputs") or []),
                outputs=list(s.get("outputs") or []),
                optional=bool(s.get("optional", False)),
                title=s.get("title") or "",
                note=s.get("note") or "",
            ))

        hc = raw.get("human_confirm")
        if isinstance(hc, dict):
            human_confirm = bool(hc.get("required", True))
            hc_reason = hc.get("reason") or ""
        else:
            human_confirm = bool(hc) if hc is not None else True
            hc_reason = ""

        kn = raw.get("knowledge") or {}
        card = AgentCard(
            id=str(raw["id"]),
            name=raw.get("name") or raw["id"],
            version=str(raw.get("version", "1")),
            category=raw.get("category") or "",
            desc=raw.get("desc") or "",
            pipeline=steps,
            gates=list(raw.get("gates") or []),
            gate_severity=(raw.get("gate_severity") or "block"),
            human_confirm=human_confirm,
            human_confirm_reason=hc_reason,
            knowledge_write_back=list(kn.get("write_back") or []),
            inputs=list(raw.get("inputs") or []),
            outputs=list(raw.get("outputs") or []),
            template_dir=str(ypath.parent),
        )
        card.issues = self.validate(card)
        card.status = "invalid" if card.issues else "ready"
        return card

    # ── 静态校验（加载时做）──
    def validate(self, card: AgentCard) -> list[str]:
        issues: list[str] = []
        if not card.pipeline:
            issues.append("pipeline 为空：智能体没有任何步骤")
        seen: set[str] = set()
        for s in card.pipeline:
            if not s.capability:
                issues.append(f"步骤 {s.id}：没有指定 capability")
            elif self.caps is not None and self.caps.get(s.capability) is None:
                issues.append(f"步骤 {s.id}：能力 '{s.capability}' 未注册")
            if s.id in seen:
                issues.append(f"步骤 id 重复：{s.id}")
            seen.add(s.id)

        # 数据流连通性：每个输入要么是用户输入，要么是某步的输出
        produced: set[str] = set(card.inputs) | set(self.GLOBAL_INPUTS)
        for s in card.pipeline:
            for i in s.inputs:
                if i not in produced:
                    issues.append(f"步骤 {s.id}：输入 '{i}' 无人产出")
            produced.update(s.outputs)
        for o in card.outputs:
            if o not in produced:
                issues.append(f"声明的输出 '{o}' 无人产出")

        for g in card.gates:
            if self.gates is not None and self.gates.get(g) is None:
                issues.append(f"闸门 '{g}' 未注册")

        # 人工确认是平台铁律，不允许关
        if not card.human_confirm:
            issues.append("human_confirm 必须为 true"
                          "（微信规范禁止批量机器生成内容）")
        return issues

    # ── 访问 ──
    # ⛔ **平台级全局输入**：不需要商家填，平台自己给默认值
    #    （variant_count = 要几个文案变体；bg_style = 背景风格）
    GLOBAL_INPUTS = {"photos", "product", "price", "brand", "notes", "files",
                     "raw_text", "options", "tenant", "date", "shop",
                     "variant_count", "bg_style", "unit", "origin", "grade",
                     "storage", "after_sales", "deadline", "pickup", "trust",
                     "repeat_buyers", "hot_items", "facts", "sent_this_week",
                     "weekly_limit"}

    def get(self, aid: str) -> AgentCard | None:
        with self._lock:
            return self._agents.get(aid)

    def all(self) -> list[AgentCard]:
        with self._lock:
            return list(self._agents.values())

    def cards(self) -> list[dict]:
        return [c.to_dict() for c in self.all()]

    def __len__(self):
        return len(self._agents)
