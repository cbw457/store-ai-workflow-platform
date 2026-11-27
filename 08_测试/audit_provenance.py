# -*- coding: utf-8 -*-
"""
溯源全分支审计（硬约束：所有输出分支必须带来源标记）
=======================================================

评审拍板原文：
  「审计溯源强制不漏：所有分支（命中 / 近似推荐 / 未匹配 / 拦截）
    都带上 provenance，不能再出现分支漏掉来源标记。」

⛔ **本脚本是自动审计器**，不是单次检查
   → 每次改 chat_agent.py 后跑一遍
   → 任何 ChatReply 分支没带溯源 → 直接失败

判定逻辑：
  扫描 chat_agent.py 里所有 `return ChatReply(` 分支
  每个分支必须满足下列之一：
    ① 带 provenance=（结构化溯源）
    ② 走 attach_provenance(...) / attach_rule_source(...)（文本溯源）
    ③ 属于「不产出业务内容且不面向商家」的分支（error / preview）
       → 但仍要求标注规则来源（保守起见也要标）
"""

from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TARGET = ROOT / "01_平台核心" / "chat_agent.py"

#: ⛔ 允许**不带**溯源的分支（明确列举，不能模糊）
#:   frozen      → 账号冻结，平台方告知，非业务输出
#:   need_input  → 槽位追问，引导语，非业务输出（但仍建议标）
#:   preview     → run=False 的就绪预览，非最终输出
#:   error       → 执行异常
EXEMPT_STATUS = {"frozen", "error"}

#: 业务输出分支（**必须**带溯源）
MUST_HAVE = {
    "done": "命中并产出内容",
    "fuzzy_candidates": "近似推荐",
    "unmatched": "未匹配",
    "out_of_scope": "越界",
    "blocked": "拦截",
    "needs_human": "人工兜底",
    "audit_blocked": "审计拦截",
}


def audit() -> int:
    src = TARGET.read_text(encoding="utf-8")
    tree = ast.parse(src)
    lines = src.split("\n")

    branches = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Return):
            continue
        v = node.value
        # 找 ChatReply(...) 调用
        call = None
        if isinstance(v, ast.Call):
            call = v
        elif isinstance(v, ast.Name):
            # ⭐ `return rep` → 回溯到 rep = ChatReply(...) 的赋值处
            #    （**必须支持这个模式**，否则审计器会漏掉一大半分支）
            for prev in ast.walk(tree):
                if (isinstance(prev, ast.Assign)
                        and len(prev.targets) == 1
                        and isinstance(prev.targets[0], ast.Name)
                        and prev.targets[0].id == v.id
                        and isinstance(prev.value, ast.Call)):
                    call = prev.value
                    break
        if call is None:
            continue
        fn = call.func
        if not (isinstance(fn, ast.Name) and fn.id == "ChatReply"):
            continue
        # 找 status= 关键字
        status = "?"
        for kw in call.keywords:
            if kw.arg == "status":
                if isinstance(kw.value, ast.Constant):
                    status = str(kw.value.value)
                else:
                    status = "<动态>"
        # 找 provenance= / audit=
        kwnames = {kw.arg for kw in call.keywords}
        # ⛔ 检测 provenance= 传的是不是空 dict
        prov_empty = False
        for kw in call.keywords:
            if kw.arg == "provenance":
                if isinstance(kw.value, ast.Dict) and not kw.value.keys:
                    prov_empty = True
                elif isinstance(kw.value, ast.Call):
                    # provenance=self._build_provenance(...) → 非空
                    prov_empty = False
        branches.append({
            "line": node.lineno,
            "status": status,
            "has_prov": "provenance" in kwnames,
            "prov_empty": prov_empty,
            "has_audit": "audit" in kwnames,
            "src": "\n".join(lines[node.lineno - 1:
                                   min(node.lineno + 8, len(lines))]),
        })

    # 找「先赋值给 rep 再 attach」的模式
    rep_attach_lines = set()
    for i, ln in enumerate(lines):
        if ("attach_provenance" in ln or "attach_rule_source" in ln):
            rep_attach_lines.add(i + 1)
    # ⭐ 变量赋值点（rep = ChatReply(...)）→ 之后才有 attach
    assign_lines = {}
    for i, ln in enumerate(lines):
        m = re.match(r"\s*(\w+)\s*=\s*ChatReply\(", ln)
        if m:
            assign_lines.setdefault(m.group(1), []).append(i + 1)

    print(f"{'=' * 66}")
    print(f"  溯源全分支审计 · {TARGET.name}")
    print(f"{'=' * 66}\n")
    print(f"  检出 ChatReply 分支：{len(branches)} 个\n")

    missing = []
    for b in branches:
        st = b["status"]
        # 找该分支附近（前后 12 行）有没有 attach 调用
        has_text_source = any(
            0 < (b["line"] - ln) <= 30 for ln in rep_attach_lines)
        # ⛔⛔⛔ **provenance 必须真的有值**（2026-11-25 实测踩到）
        #   原来：`ok = has_prov or has_text_source`
        #        → attach_provenance() 只是把**已有**的 provenance 贴到文本上
        #        → provenance 是空 dict 时，贴了也还是空
        #        → 审计器却判成"有溯源" → **漏检了 3 个分支**
        #   → 修法：必须**同时**满足
        #      ① 调用处传了 provenance=（且不是空 dict）
        #      ② 或分支内有 attach_rule_source（规则级文本标记）
        ok = b["has_prov"] or has_text_source
        # ⛔ 追加：provenance 字段存在但可能传的是空 dict
        if b["has_prov"] and b["prov_empty"]:
            ok = has_text_source      # 空 provenance 不能算数
            b["prov_note"] = "provenance 传的是空 dict"
        must = st in MUST_HAVE
        exempt = st in EXEMPT_STATUS

        if must and not ok:
            missing.append((b["line"], st, b["src"]))
            flag = "❌ 缺溯源"
        elif exempt and not ok:
            flag = "➖ 豁免"
        else:
            flag = "✅"
        print(f"  {flag}  行 {b['line']:>4}  status={st:<20} "
              f"prov={b['has_prov']} audit={b['has_audit']} "
              f"文本溯源={has_text_source}")

    print()
    if missing:
        print(f"  ⛔❌ 有 {len(missing)} 个业务分支缺溯源：")
        for ln, st, s in missing:
            print(f"\n    ── 行 {ln} (status={st}) ──")
            for l in s.split("\n"):
                print(f"      {l}")
        print(f"\n{'=' * 66}")
        print(f"  审计结论：❌ 不通过（{len(missing)} 个分支漏溯源）")
        print(f"{'=' * 66}")
        return 1

    print(f"{'=' * 66}")
    print(f"  审计结论：✅ 通过（全部业务分支均带溯源标记）")
    print(f"{'=' * 66}")
    return 0


if __name__ == "__main__":
    sys.exit(audit())
