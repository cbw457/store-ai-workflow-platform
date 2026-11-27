# -*- coding: utf-8 -*-
"""
轮子搜集执行器 v2（阶段③ · 海量搜刮）
=========================================

⭐ **需求依据（2026-11-27 决策层裁决）**
   「拉取轮子时，先不预先判定归属，全部收下、过转换+守卫预检；
     预检通过后再二次标签评审」
   「禁止直接因为第一眼看到某个行业词，就直接丢进行业包」

🧭 **关键技术决策**
   用 `git/trees?recursive=1` 一次调用拿全仓库结构
   → 单次 41k 条目 / 13.6k json，**比逐目录列举快几十倍**
   → 模板路径名本身是**极好的语义信号**
     （`templates/crm/3108-seo-keyword-analysis-and-filter/workflow.json`）

⛔ **粗筛只按路径关键词**（省流量），**不做归属判断**
   → 归属判定在入库后的二次标签评审阶段
   → 裁决明确：不要因行业词就丢

用法：
    python 08_测试/harvest_wheels.py --sources
    python 08_测试/harvest_wheels.py --tree <repo>              # 看全仓库分类统计
    python 08_测试/harvest_wheels.py --candidates <repo> --cat X # 看某分类的候选
    python 08_测试/harvest_wheels.py --harvest --limit 300      # 批量下载
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "08_测试"))

from gh_access import fetch_file, gh_json, probe  # noqa: E402

SAMPLES = ROOT / "08_测试" / "_samples" / "community"

#: ⭐ **已知源仓库**
SOURCES = [
    {"repo": "ScraperNode/awesome-n8n-templates", "platform": "n8n",
     "stars": 124, "why": "13595 个 workflow.json，25 个语义分类 —— **主矿**"},
    {"repo": "ritik-prog/n8n-automation-templates-5000", "platform": "n8n",
     "stars": 532, "why": "5000+ 扁平模板，多绑 CRM"},
    {"repo": "creativetimofficial/free-n8n-workflow-templates-collection",
     "platform": "n8n", "stars": 65, "why": "免费模板集"},
    {"repo": "LudwigGerdes/workflow-templates", "platform": "n8n",
     "stars": 17, "why": "n8n 模板集"},
    {"repo": "felix-sattler-easybits/n8n-workflows", "platform": "n8n",
     "stars": 46, "why": "数据提取 + 文档处理向"},
]

#: ⭐ **通用方向关键词**（裁决第四条 · 粗筛用）
GENERIC_KEYWORDS = [
    "customer", "review", "reply", "feedback", "follow-up", "followup",
    "reminder", "appointment", "booking", "schedule", "notify",
    "notification", "message", "chat", "response", "faq", "support",
    "summary", "summarize", "extract", "extraction", "table", "spreadsheet",
    "excel", "csv", "document", "pdf", "text", "rewrite", "keyword",
    "translat", "prompt", "content", "post", "social", "marketing",
    "email", "sms", "whatsapp", "wechat", "ticket", "lead", "crm",
    "record", "form", "survey", "inventory", "stock", "order", "invoice",
    "receipt", "review", "chatbot", "gpt", "ai-", "-ai", "llm",
    "blog", "seo", "social-media", "email", "newsletter", "ads",
    "quote", "quotation", "review", "rating", "sentiment", "translation",
    "ocr", "image", "video", "audio", "voice", "transcri",
]

#: ⭐ **排除词**（明显不是国内实体商家能用的）
EXCLUDE_KEYWORDS = [
    "crypto", "trading", "blockchain", "nft", "binance", "coinbase",
    "postgres", "mongodb", "airtable", "zapier", "telegram", "discord",
    "twilio", "aws", "kubernetes", "terraform", "jenkins", "gitlab",
    "devops", "cicd", "grafana", "datadog", "elasticsearch", "mongo",
    "clickup", "monday.com", "jira", "confluence", "smtp-server",
    "medical", "healthcare", "patient", "prescription", "insurance",
]


def _hit(name: str, words: list[str]) -> list[str]:
    n = (name or "").lower()
    return [w for w in words if w in n]


def get_tree(repo: str, branch: str = "main") -> list[dict]:
    """一次调用拿全仓库文件树。"""
    code, data = gh_json(
        f"api repos/{repo}/git/trees/{branch}?recursive=1 --paginate")
    if code != 0 or not isinstance(data, dict):
        return []
    return [t for t in (data.get("tree") or [])
            if isinstance(t, dict) and t.get("type") == "blob"]


def classify(paths: list[str]) -> dict:
    """按路径第二段（分类目录）统计。"""
    out: dict[str, int] = {}
    for p in paths:
        parts = p.split("/")
        if len(parts) >= 3 and parts[0] in ("templates", "workflows"):
            out[parts[1]] = out.get(parts[1], 0) + 1
    return dict(sorted(out.items(), key=lambda kv: -kv[1]))


def pick_candidates(paths: list[str], cat: str = "",
                    use_filter: bool = True) -> list[str]:
    """按分类 + 关键词粗筛出候选路径。"""
    out = []
    for p in paths:
        if not p.lower().endswith(".json"):
            continue
        if "workflow" not in p.lower() and "package" not in p.lower():
            continue
        if cat and f"/{cat}/" not in p:
            continue
        if use_filter:
            if _hit(p, EXCLUDE_KEYWORDS):
                continue
            if not _hit(p, GENERIC_KEYWORDS):
                continue
        out.append(p)
    return out


def safe_name(path: str) -> str:
    """从路径生成可读文件名（带分类前缀，便于溯源）。"""
    parts = [x for x in path.split("/") if x]
    cat = ""
    stem = parts[-1]
    if len(parts) >= 3:
        cat = parts[1]
        mid = parts[-2]
        m = re.match(r"^\d+-(.+)$", mid)
        if m:
            stem = m.group(1)
        else:
            stem = mid
    stem = re.sub(r"[^\w\-.]", "_", stem)[:70]
    return f"n8n_{cat}_{stem}.json" if cat else f"n8n_{stem}.json"


def download(repo: str, paths: list[str], platform: str = "n8n",
             sleep: float = 0.12) -> dict:
    """下载原始文件到 samples 目录。"""
    SAMPLES.mkdir(parents=True, exist_ok=True)
    got, fail, skip = [], [], 0
    for p in paths:
        name = safe_name(p)
        out = SAMPLES / name
        if out.exists():
            skip += 1
            continue
        c = fetch_file(repo, p)
        if not c.strip():
            fail.append(p)
            continue
        out.write_text(c, encoding="utf-8")
        got.append({"file": name, "path": p, "size": len(c)})
        time.sleep(sleep)
    return {"downloaded": len(got), "failed": len(fail),
            "skipped_exists": skip, "files": got, "failed_paths": fail[:10]}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sources", action="store_true")
    ap.add_argument("--tree", default="")
    ap.add_argument("--candidates", default="")
    ap.add_argument("--cat", default="")
    ap.add_argument("--limit", type=int, default=300)
    ap.add_argument("--harvest", action="store_true")
    ap.add_argument("--no-filter", action="store_true")
    a = ap.parse_args()

    if a.sources:
        print(f"{'仓库':<54} {'星':>5}  说明")
        for s in SOURCES:
            print(f"{s['repo']:<54} {s.get('stars',0):>5}  {s['why']}")
        return 0

    if a.tree:
        t = get_tree(a.tree)
        js = [x["path"] for x in t if x["path"].lower().endswith(".json")]
        print(f"仓库 {a.tree}: {len(t)} 文件 / {len(js)} json")
        for k, v in classify(js).items():
            print(f"  {k:<34} {v:>6}")
        return 0

    if a.candidates:
        t = get_tree(a.candidates)
        js = [x["path"] for x in t if x["path"].lower().endswith(".json")]
        cands = pick_candidates(js, a.cat, not a.no_filter)
        print(f"候选 {len(cands)} 个")
        for c in cands[:60]:
            print("  ", c[:120])
        return 0

    if a.harvest:
        p = probe()
        if not p["ok"]:
            print(f"⛔ GitHub 通道不通：{p['error']}")
            return 1
        print(f"✅ GitHub 通道正常（配额 {p['limit']}/h）\n")
        grand = 0
        for s in SOURCES:
            print(f"── {s['repo']} ──")
            t = get_tree(s["repo"])
            js = [x["path"] for x in t if x["path"].lower().endswith(".json")]
            cats = classify(js)
            print(f"   {len(js)} json，分类 {len(cats)} 个")
            cands = pick_candidates(js, "", not a.no_filter)
            # 每个分类按比例取，避免全挤在一个分类
            per = max(1, a.limit // max(1, min(len(cats), 12)))
            picked: list[str] = []
            for cat in cats:
                sub = [c for c in cands if f"/{cat}/" in c]
                picked.extend(sub[:per])
                if len(picked) >= a.limit:
                    break
            picked = picked[:a.limit]
            r = download(s["repo"], picked, s["platform"])
            print(f"   → 下载 {r['downloaded']}（已有 {r['skipped_exists']}）"
                  f" 失败 {r['failed']}")
            grand += r["downloaded"]
        print(f"\n总计新增 {grand} 个原始文件 → {SAMPLES}")
        return 0

    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
