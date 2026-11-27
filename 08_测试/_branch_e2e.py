# -*- coding: utf-8 -*-
"""
分支求值 · 端到端验收编排（2026-11-26 任务3）
================================================

⭐ **流程**
  ① 建一个**带真实条件分支**的测试轮子（临时资产）
  ② 起真浏览器（CDP）跑 `_cdp_branch.js`
  ③ **删掉测试轮子**（不留残留）

⛔ 测试轮子**只在测试期间存在**，测完即删 → 不污染 77 个正式轮子
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "01_平台核心"))

from workflow_guard import validate_workflow                # noqa: E402
from workflow_registry import get_asset_store              # noqa: E402

ASSET_ID = "branch_e2e_demo"

WF = {
    "id": ASSET_ID,
    "name": "客群等级分支测试",
    "version": "1.0.0",
    "scene": "marketing",
    "industries": ["all"],
    "status": "listed",
    "desc": "分支求值端到端验收用（临时资产）",
    "tags": ["测试", "分支", "等级", "客群"],
    "slots": [{"key": "level", "label": "客群等级", "type": "text",
               "required": True, "prompt": "请问客人是什么等级"}],
    "nodes": [
        {"id": "C1", "type": "collect", "label": "参数采集",
         "slots": ["level"]},
        {"id": "B1", "type": "branch", "label": "客群等级分支",
         "branches": [
             {"id": "vip", "name": "VIP路", "condition": "{{level}} == 高"},
             {"id": "normal", "name": "普通路", "condition": "{{level}} == 低"},
             {"id": "def", "name": "默认路", "condition": "",
              "is_default": True}]},
        {"id": "L1", "type": "llm", "label": "VIP文案",
         "prompt": "给高等级客人写一段专属文案"},
        {"id": "L2", "type": "llm", "label": "普通文案",
         "prompt": "给低等级客人写一段文案"},
        {"id": "AUD", "type": "audit", "label": "审计留痕"},
        {"id": "AS", "type": "assemble", "label": "结果组装",
         "outputs": ["result"]},
    ],
    "edges": [
        {"from": "C1", "to": "B1", "source_handle": "source"},
        {"from": "B1", "to": "L1", "source_handle": "vip"},
        {"from": "B1", "to": "L2", "source_handle": "normal"},
        {"from": "L1", "to": "AUD", "source_handle": "source"},
        {"from": "L2", "to": "AUD", "source_handle": "source"},
        {"from": "AUD", "to": "AS", "source_handle": "source"},
    ],
    "provenance": {"type": "preset_template", "source": "分支端到端测试",
                   "url": "", "url_kind": "source"},
    "output_provenance": "【来源：分支端到端测试】",
}


def main() -> int:
    store = get_asset_store()
    # ① 建轮子
    chk = dict(WF)
    chk["status"] = "draft"
    v = validate_workflow(chk, for_listing=True)
    if not v["ok"]:
        print(f"❌ 测试轮子不过守卫：{v['errors'][:3]}")
        return 1
    store.save(WF)
    print(f"✅ 已建测试轮子：{ASSET_ID}")
    try:
        # ② 跑 CDP
        cdp = sys.argv[1] if len(sys.argv) > 1 else "9455"
        app = sys.argv[2] if len(sys.argv) > 2 else "9019"
        r = subprocess.run(
            ["node", str(ROOT / "08_测试" / "_cdp_branch.js"), cdp, app],
            capture_output=True, text=True, timeout=400,
            encoding="utf-8", errors="replace")
        print(r.stdout or "")
        if r.stderr:
            print("STDERR:", (r.stderr or "")[-600:])
        return r.returncode
    finally:
        # ③ 清理
        try:
            store.delete(ASSET_ID)
            print(f"🧹 已清理测试轮子 {ASSET_ID}")
        except Exception as e:
            print(f"⚠️ 清理失败：{e}")


if __name__ == "__main__":
    sys.exit(main())
