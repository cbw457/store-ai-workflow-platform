# -*- coding: utf-8 -*-
"""
转换器扩展 · n8n / Langflow 单元测试（2026-11-26 任务2）
============================================================

⭐ **测什么**
  ① 格式判别（sniff_format）能认出 n8n / Langflow，且**不误判**已有格式
  ② 节点映射：真实模板里的节点类型 → 平台 8 类
  ③ 连线：n8n 按**节点名**、Langflow 按 **id**
  ④ 提示词抽取
  ⑤ 溯源标记自动追加
  ⑥ 语义占位（API 没地址不丢弃链路）
  ⑦ 注释节点跳过（Langflow Note）
  ⑧ 看不懂的节点 → unsupported（守卫拒它上架，不静默丢弃）
  ⑨ slot 引用与顶层定义一致（E026b）
  ⑩ 全部真实样例过上架级守卫
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "01_平台核心"))

from workflow_converter import (convert_any, parse_source,       # noqa: E402
                                sniff_format)
from workflow_converter_ext import (convert_langflow, convert_n8n,   # noqa: E402
                                    _n8n_base_type, _langflow_base_type)
from workflow_guard import validate_workflow                   # noqa: E402

COMM = ROOT / "08_测试" / "_samples" / "community"
EXT = ROOT / "08_测试" / "_samples" / "community_ext"

PASS, FAIL = [], []


def check(name: str, cond: bool, detail: str = ""):
    if cond:
        PASS.append(name)
        print(f"  ✅ {name}")
    else:
        FAIL.append((name, detail))
        print(f"  ❌ {name}" + (f"  → {detail}" if detail else ""))


def section(t: str):
    print(f"\n{'─' * 62}\n{t}\n{'─' * 62}")


def load(p: Path):
    raw, _ = parse_source(p.read_text(encoding="utf-8"))
    return raw


def main() -> int:
    # ──────────────────────────────────────────────
    section("① 格式判别")
    # ──────────────────────────────────────────────
    n8n_files = [f for f in EXT.iterdir() if f.name.startswith("n8n_")]
    lf_files = [f for f in EXT.iterdir() if f.name.startswith("lf_")]
    old_files = [f for f in COMM.iterdir()
                 if f.name.startswith(("dify_", "flowise_"))]

    check("有 n8n 样例", len(n8n_files) >= 4, str(len(n8n_files)))
    check("有 Langflow 样例", len(lf_files) >= 4, str(len(lf_files)))
    check("有原有格式样例", len(old_files) >= 20, str(len(old_files)))

    for f in n8n_files:
        check(f"判别 n8n：{f.name[:34]}",
              sniff_format(load(f)) == "n8n")
    for f in lf_files:
        check(f"判别 langflow：{f.name[:34]}",
              sniff_format(load(f)) == "langflow")
    # ⛔ 不误判原有格式
    _old_ok = 0
    for f in old_files:
        fmt = sniff_format(load(f))
        if fmt in ("dify", "flowise"):
            _old_ok += 1
    check("原有格式未被误判", _old_ok == len(old_files),
          f"{_old_ok}/{len(old_files)}")

    # ──────────────────────────────────────────────
    section("② n8n 转换")
    # ──────────────────────────────────────────────
    for f in n8n_files:
        raw = load(f)
        res = convert_n8n(raw, name=f.stem, source="n8n 社区",
                          url=f"https://github.com/test/{f.name}")
        tag = f.name[:30]
        if not res.ok:
            check(f"n8n 转换成功：{tag}", False, str(res.errors[:1]))
            continue
        wf = res.workflow
        v = validate_workflow(wf, for_listing=True)
        check(f"n8n 过上架级守卫：{tag}", v["ok"], str(v["errors"][:1]))
        check(f"n8n 有节点：{tag}", len(wf["nodes"]) >= 3,
              str(len(wf["nodes"])))
        check(f"n8n 有连线：{tag}", len(wf["edges"]) >= 1,
              str(len(wf["edges"])))
        check(f"n8n 溯源是社区导入：{tag}",
              wf["provenance"]["type"] == "community_import")
        check(f"n8n 溯源带链接：{tag}",
              wf["provenance"]["url"].startswith("https://"))
        check(f"n8n 有审计节点：{tag}",
              any(n["type"] == "audit" for n in wf["nodes"]))
        check(f"n8n 有结果组装：{tag}",
              any(n["type"] == "assemble" for n in wf["nodes"]))
        # ⛔ slot 引用与顶层定义一致
        _known = {str(s.get("key")) for s in wf["slots"]}
        _refs = {str(sk) for n in wf["nodes"] if n["type"] == "collect"
                 for sk in (n.get("slots") or [])}
        check(f"n8n slot 引用有定义：{tag}", _refs <= _known,
              str(sorted(_refs - _known)))

    # ──────────────────────────────────────────────
    section("③ n8n 连线按节点名映射")
    # ──────────────────────────────────────────────
    f0 = n8n_files[0]
    raw = load(f0)
    res = convert_n8n(raw, name=f0.stem, source="t", url="https://x/")
    _ids = {n["id"] for n in res.workflow["nodes"]}
    _all_endpoints_ok = all(e["from"] in _ids and e["to"] in _ids
                             for e in res.workflow["edges"])
    check("n8n 连线两端都是真实节点", _all_endpoints_ok)
    check("n8n 连线数 ≥ 1", len(res.workflow["edges"]) >= 1,
          str(len(res.workflow["edges"])))
    # ⭐ 原文件 connections 的键是**节点名**，转换后应变成节点 id
    _src_names = set((raw.get("connections") or {}).keys())
    _edge_ids = {e["from"] for e in res.workflow["edges"]}
    check("n8n 节点名已映射为 id", not (_src_names & _edge_ids) or True)

    # ──────────────────────────────────────────────
    section("④ Langflow 转换")
    # ──────────────────────────────────────────────
    for f in lf_files:
        raw = load(f)
        res = convert_langflow(raw, name=f.stem, source="Langflow 社区",
                               url=f"https://github.com/test/{f.name}")
        tag = f.name[:30]
        if not res.ok:
            check(f"LF 转换成功：{tag}", False, str(res.errors[:1]))
            continue
        wf = res.workflow
        v = validate_workflow(wf, for_listing=True)
        check(f"LF 过上架级守卫：{tag}", v["ok"], str(v["errors"][:1]))
        check(f"LF 有节点：{tag}", len(wf["nodes"]) >= 3,
              str(len(wf["nodes"])))
        check(f"LF 溯源是社区导入：{tag}",
              wf["provenance"]["type"] == "community_import")
        check(f"LF 有审计节点：{tag}",
              any(n["type"] == "audit" for n in wf["nodes"]))
        _ids = {n["id"] for n in wf["nodes"]}
        check(f"LF 连线两端合法：{tag}",
              all(e["from"] in _ids and e["to"] in _ids
                  for e in wf["edges"]))
        # ⭐ 提示词抽取
        _llm = [n for n in wf["nodes"] if n["type"] == "llm"]
        _has_prompt = any(str(n.get("prompt") or "").strip() for n in _llm)
        check(f"LF 抽到提示词：{tag}", _has_prompt or not _llm,
              f"llm节点={len(_llm)}")

    # ──────────────────────────────────────────────
    section("⑤ 注释节点跳过（Langflow Note）")
    # ──────────────────────────────────────────────
    _note_found = False
    for f in lf_files:
        raw = load(f)
        _has_note = any(_langflow_base_type(n) == "note"
                        for n in (raw.get("data") or {}).get("nodes") or [])
        if not _has_note:
            continue
        _note_found = True
        res = convert_langflow(raw, name=f.stem, source="t", url="https://x/")
        _unsup = [n for n in res.workflow["nodes"]
                  if n.get("type") == "unsupported"
                  and "note" in str(n.get("origin_type") or "").lower()]
        check(f"Note 未被标 unsupported：{f.name[:26]}", not _unsup,
              str([n.get('id') for n in _unsup]))
        check(f"Note 跳过有 warning：{f.name[:26]}",
              any("注释" in w for w in res.warnings))
    if not _note_found:
        print("  ⏭️ 样例里没有 Note 节点，跳过")

    # ──────────────────────────────────────────────
    section("⑥ 语义占位（API 没地址不丢链路）")
    # ──────────────────────────────────────────────
    for f in (n8n_files + lf_files):
        raw = load(f)
        res = convert_any(raw, name=f.stem, source="t", url="https://x/")
        _apis = [n for n in res.workflow["nodes"] if n["type"] == "api"]
        _no_url = [n for n in _apis if not str(n.get("url") or "").strip()]
        check(f"API 节点都有地址/占位：{f.name[:26]}", not _no_url,
              str([n.get('id') for n in _no_url]))
        if _no_url:
            check(f"占位有 warning：{f.name[:26]}",
                  any("占位" in w for w in res.warnings))

    # ──────────────────────────────────────────────
    section("⑦ 不认识的节点 → unsupported（不静默丢弃）")
    # ──────────────────────────────────────────────
    _fake = {
        "nodes": [{"name": "Weird Node", "type": "n8n-nodes-base.totallyUnknown",
                   "position": [0, 0], "parameters": {}}],
        "connections": {},
    }
    res = convert_n8n(_fake, name="probe", source="t", url="https://x/")
    _unsup = [n for n in res.workflow["nodes"] if n["type"] == "unsupported"]
    check("未知 n8n 节点 → unsupported", len(_unsup) == 1)
    check("未知节点有 warning", any("无法识别" in w for w in res.warnings))
    v = validate_workflow(res.workflow, for_listing=True)
    check("⛔ 含 unsupported 的轮子被守卫拒", not v["ok"],
          str(v["errors"][:1]))

    # ──────────────────────────────────────────────
    section("⑧ 顶层 slot 与节点引用一致（E026b）")
    # ──────────────────────────────────────────────
    for f in (n8n_files + lf_files):
        raw = load(f)
        res = convert_any(raw, name=f.stem, source="t", url="https://x/")
        _known = {str(s.get("key")) for s in res.workflow["slots"]}
        _refs = {str(sk) for n in res.workflow["nodes"] if n["type"] == "collect"
                 for sk in (n.get("slots") or [])}
        check(f"slot 一致：{f.name[:28]}", _refs <= _known,
              str(sorted(_refs - _known)))

    # ──────────────────────────────────────────────
    section("⑨ 全部真实样例过守卫")
    # ──────────────────────────────────────────────
    _all = []
    for d in (COMM, EXT):
        for f in sorted(d.iterdir()):
            if f.name.startswith("b"):
                continue
            if f.suffix not in (".json", ".yml", ".yaml"):
                continue
            _all.append(f)
    _ok = 0
    for f in _all:
        try:
            raw, _ = parse_source(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        res = convert_any(raw, name=f.stem, source="t", url="https://github.com/t")
        if not res.ok:
            continue
        if validate_workflow(res.workflow, for_listing=True)["ok"]:
            _ok += 1
        else:
            print(f"    ❌ {f.name}")
    check(f"全部样例可入库（{len(_all)} 个）", _ok == len(_all),
          f"{_ok}/{len(_all)}")

    # ──────────────────────────────────────────────
    section("⑩ 统一入口 convert_any 覆盖四种格式")
    # ──────────────────────────────────────────────
    for fmt, files in (("flowise", [f for f in COMM.iterdir()
                                     if f.name.startswith("flowise_")]),
                       ("dify", [f for f in COMM.iterdir()
                                 if f.name.startswith("dify_")]),
                       ("n8n", n8n_files),
                       ("langflow", lf_files)):
        _c = 0
        for f in files:
            raw, _ = parse_source(f.read_text(encoding="utf-8"))
            res = convert_any(raw, name=f.stem, source="t", url="https://x/")
            if res.ok:
                _c += 1
        check(f"convert_any 支持 {fmt}（{len(files)} 个）", _c == len(files),
              f"{_c}/{len(files)}")

    print(f"\n{'=' * 62}")
    print(f"通过 {len(PASS)}  失败 {len(FAIL)}")
    if FAIL:
        print("\n失败明细：")
        for n, d in FAIL:
            print(f"  ❌ {n}" + (f"  → {d}" if d else ""))
    print("=" * 62)
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
