# -*- coding: utf-8 -*-
"""
P2② 数据导出 / 账号注销 / 数据迁移测试
=========================================

覆盖：导出（租户隔离/平台全局跳过/校验和）· 校验 · 软注销 · 彻底删除（三重保护）
      · 迁移（导出→导入·冲突跳过）

用法：python 08_测试/test_data_lifecycle.py
"""

from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "01_平台核心"))

PASS, FAIL = [], []


def check(name: str, cond: bool, detail: str = ""):
    if cond:
        PASS.append(name)
        print(f"  ✅ {name}")
    else:
        FAIL.append((name, detail))
        print(f"  ❌ {name}" + (f"  → {detail}" if detail else ""))


def section(t: str):
    print(f"\n{'─' * 64}\n{t}\n{'─' * 64}")


from data_lifecycle import (DataLifecycle, PLATFORM_GLOBAL_TABLES,   # noqa: E402
                            _confirm_token)


def make_kb(td: Path) -> Path:
    """造一个测试用的小知识库。"""
    kb = td / "07_知识库"
    kb.mkdir(parents=True, exist_ok=True)
    # platform.sqlite
    con = sqlite3.connect(str(kb / "platform.sqlite"))
    con.executescript("""
    CREATE TABLE agent_runs (run_id TEXT PRIMARY KEY, agent_id TEXT,
      tenant TEXT, status TEXT, created_at REAL, payload TEXT);
    CREATE TABLE knowledge_docs (id TEXT PRIMARY KEY, tenant TEXT,
      category TEXT, key TEXT, value TEXT);
    CREATE TABLE knowledge_scores (id TEXT PRIMARY KEY, tenant TEXT,
      dim_key TEXT);
    """)
    con.execute("INSERT INTO agent_runs VALUES "
                "('r1','groupon','T1','done',1,'{}')")
    con.execute("INSERT INTO agent_runs VALUES "
                "('r2','groupon','T2','done',1,'{}')")
    con.execute("INSERT INTO knowledge_docs VALUES "
                "('k1','T1','origin','苹果','山东')")
    con.execute("INSERT INTO knowledge_docs VALUES "
                "('k2','T2','origin','香蕉','海南')")
    con.execute("INSERT INTO knowledge_scores VALUES ('s1','T1','d1')")
    con.commit(); con.close()
    # unknown_demands.sqlite
    con = sqlite3.connect(str(kb / "unknown_demands.sqlite"))
    con.executescript("""
    CREATE TABLE unknown_demands (id TEXT PRIMARY KEY, tenant TEXT,
      text TEXT, status TEXT);
    CREATE TABLE chat_sessions (id TEXT, tenant TEXT, state TEXT,
      PRIMARY KEY (id, tenant));
    """)
    con.execute("INSERT INTO unknown_demands VALUES "
                "('u1','T1','要一个小程序','new')")
    con.execute("INSERT INTO unknown_demands VALUES "
                "('u2','T2','要一个飞船','new')")
    con.execute("INSERT INTO chat_sessions VALUES ('s1','T1','{}')")
    con.commit(); con.close()
    # skill_library.sqlite（含平台全局表）
    con = sqlite3.connect(str(kb / "skill_library.sqlite"))
    con.executescript("""
    CREATE TABLE synonyms (id TEXT PRIMARY KEY, synonym TEXT, target TEXT,
      hits INTEGER, source TEXT, enabled INTEGER);
    CREATE TABLE skill_states (service_id TEXT PRIMARY KEY, enabled INTEGER,
      sort_order INTEGER, category TEXT, pack TEXT, updated_at REAL);
    CREATE TABLE synonym_suggestions (id TEXT PRIMARY KEY, tenant TEXT,
      raw_text TEXT, word TEXT);
    """)
    con.execute("INSERT INTO synonyms VALUES "
                "('sy1','活动','团购文案',3,'',1)")
    con.execute("INSERT INTO skill_states VALUES "
                "('ops_daily',1,10,'经营','common',1)")
    con.execute("INSERT INTO synonym_suggestions VALUES "
                "('ss1','T1','搞活动','活动')")
    con.commit(); con.close()
    # model_config.sqlite（含 api_key）
    con = sqlite3.connect(str(kb / "model_config.sqlite"))
    con.executescript("""
    CREATE TABLE model_config (tenant TEXT PRIMARY KEY, mode TEXT,
      base_url TEXT, api_key TEXT, model TEXT);
    CREATE TABLE model_calls (id INTEGER PRIMARY KEY, ts REAL, tenant TEXT,
      purpose TEXT);
    """)
    con.execute("INSERT INTO model_config VALUES "
                "('T1','shared','','sk-SECRET-KEY','MiniMax')")
    con.execute("INSERT INTO model_calls VALUES (1,1,'T1','classify')")
    con.commit(); con.close()
    return kb


# ═══════════════════════════════════════════════════════════════
section("① 导出（租户隔离 + 平台全局跳过）")
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
    kb = make_kb(Path(td))
    dl = DataLifecycle(kb)
    out = Path(td) / "exp.zip"
    r = dl.export("T1", out_path=out)
    check("导出成功", r.ok is True, r.error)
    check("导出文件存在", out.exists())
    check("导出非空", r.total_rows > 0, str(r.total_rows))

    man = r.manifest
    check("manifest 标明租户", man.get("tenant") == "T1")
    check("manifest 含校验和", bool(man.get("checksum")))
    check("manifest 记录跳过的平台全局表",
          "synonyms" in (man.get("platform_tables_skipped") or []),
          str(man.get("platform_tables_skipped")))

    # ⛔ 导出里只有 T1 的数据
    import zipfile
    with zipfile.ZipFile(out, "r") as z:
        names = z.namelist()
        body = "\n".join(z.read(n).decode("utf-8") for n in names
                         if n.endswith(".jsonl"))
    check("⛔ 不含其他租户数据（T2）", '"T2"' not in body, body[:150])
    check("⛔ 不含平台全局表数据",
          not any(n.split("/")[-1].startswith("synonyms.")
                  for n in names), str(names))
    check("⛔ 默认不含 api_key", "sk-SECRET-KEY" not in body)

    # 显式包含 model_config 时才有 key
    out2 = Path(td) / "exp2.zip"
    r2 = dl.export("T1", out_path=out2, include_model_config=True)
    with zipfile.ZipFile(out2, "r") as z:
        body2 = "\n".join(z.read(n).decode("utf-8") for n in z.namelist()
                          if n.endswith(".jsonl"))
    check("显式包含时才有 api_key", "sk-SECRET-KEY" in body2)


# ═══════════════════════════════════════════════════════════════
section("② 导出包校验")
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
    kb = make_kb(Path(td))
    dl = DataLifecycle(kb)
    out = Path(td) / "exp.zip"
    dl.export("T1", out_path=out)
    v = dl.verify_export(out)
    check("完整包校验通过", v["ok"] is True, str(v.get("error")))
    check("校验含多项检查", len(v["checks"]) >= 4, str(len(v["checks"])))

    # ⛔ 篡改 → 校验失败
    import zipfile
    bad = Path(td) / "bad.zip"
    with zipfile.ZipFile(out, "r") as zin, \
            zipfile.ZipFile(bad, "w") as zout:
        for item in zin.namelist():
            data = zin.read(item)
            if item.endswith("agent_runs.jsonl"):
                data = data.replace(b'"T1"', b'"T2"')
            zout.writestr(item, data)
    v2 = dl.verify_export(bad)
    check("⛔ 篡改后的包校验失败", v2["ok"] is False, str(v2.get("error")))
    check("校验报告具体失败项",
          any(not c["ok"] for c in v2["checks"]))


# ═══════════════════════════════════════════════════════════════
section("③ 账号注销")
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
    kb = make_kb(Path(td))
    dl = DataLifecycle(kb)

    # 预览
    pv = dl.purge_preview("T1")
    check("预览给出将删的行数", pv["total_rows"] > 0, str(pv["total_rows"]))
    check("预览声明跳过平台全局表",
          "synonyms" in pv["skipped_platform_tables"])
    check("预览不暴露 confirm_token",
          _confirm_token("T1") not in json.dumps(pv, ensure_ascii=False))

    # ⛔ 错误 token → 拒绝
    r = dl.purge("T1", confirm_token="wrong")
    check("⛔ 错误 token 拒绝删除", r["ok"] is False, str(r))
    con = sqlite3.connect(str(kb / "platform.sqlite"))
    n = con.execute("SELECT COUNT(*) FROM agent_runs WHERE tenant='T1'"
                     ).fetchone()[0]
    con.close()
    check("⛔ 拒绝后数据仍在", n == 1, str(n))

    # ⛔ 空 tenant → 拒绝
    r0 = dl.purge("", confirm_token="")
    check("⛔ 空 tenant 拒绝", r0["ok"] is False)

    # 正确 token → 删除（先备份）
    out = Path(td) / "backup.zip"
    r2 = dl.purge("T1", confirm_token=_confirm_token("T1"),
                  backup_first=True)
    check("正确 token → 删除成功", r2["ok"] is True, str(r2.get("error")))
    check("删除前已备份", bool(r2.get("backup")) and
          Path(r2["backup"]).exists(), str(r2.get("backup")))

    con = sqlite3.connect(str(kb / "platform.sqlite"))
    n1 = con.execute("SELECT COUNT(*) FROM agent_runs WHERE tenant='T1'"
                     ).fetchone()[0]
    n2 = con.execute("SELECT COUNT(*) FROM agent_runs WHERE tenant='T2'"
                     ).fetchone()[0]
    con.close()
    check("目标租户数据已删", n1 == 0, str(n1))
    check("⛔ 其他租户数据未受影响", n2 == 1, str(n2))

    con = sqlite3.connect(str(kb / "skill_library.sqlite"))
    ns = con.execute("SELECT COUNT(*) FROM synonyms").fetchone()[0]
    nst = con.execute("SELECT COUNT(*) FROM skill_states").fetchone()[0]
    con.close()
    check("⛔ 平台全局表未被动（synonyms）", ns == 1, str(ns))
    check("⛔ 平台全局表未被动（skill_states）", nst == 1, str(nst))


# ═══════════════════════════════════════════════════════════════
section("④ 数据迁移（导出 → 导入）")
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
    kb = make_kb(Path(td))
    dl = DataLifecycle(kb)
    out = Path(td) / "mig.zip"
    dl.export("T1", out_path=out)

    # 导入到新租户
    imp = dl.import_package(out, tenant="T9")
    check("导入成功", imp.get("ok") is True, str(imp.get("error")))
    # imported 是 {db: {table: rows}} → 要展平求和
    imp_rows = sum(sum(v.values()) for v in
                   (imp.get("imported") or {}).values())
    check("导入有行数", imp_rows > 0, str(imp.get("imported")))

    con = sqlite3.connect(str(kb / "platform.sqlite"))
    n = con.execute("SELECT COUNT(*) FROM agent_runs WHERE tenant='T9'"
                    ).fetchone()[0]
    nk = con.execute("SELECT COUNT(*) FROM knowledge_docs WHERE tenant='T9'"
                     ).fetchone()[0]
    con.close()
    check("目标租户拿到运行记录", n == 1, str(n))
    check("目标租户拿到知识库", nk == 1, str(nk))

    # ⛔ 再导入一次 → 主键冲突跳过（不重复）
    imp2 = dl.import_package(out, tenant="T9")
    skip_rows = sum(sum(v.values()) for v in
                    (imp2.get("skipped") or {}).values())
    check("⛔ 重复导入被跳过（不产生重复）", skip_rows > 0,
          str(imp2.get("skipped")))
    con = sqlite3.connect(str(kb / "platform.sqlite"))
    n2 = con.execute("SELECT COUNT(*) FROM agent_runs WHERE tenant='T9'"
                     ).fetchone()[0]
    con.close()
    check("⛔ 重复导入后数量不变", n2 == 1, str(n2))

    # 迁移（改名）
    mg = dl.migrate("T1", "T10")
    check("迁移（改名）成功", mg.get("ok") is True, str(mg)[:150])
    con = sqlite3.connect(str(kb / "platform.sqlite"))
    n10 = con.execute("SELECT COUNT(*) FROM agent_runs WHERE tenant='T10'"
                      ).fetchone()[0]
    n1 = con.execute("SELECT COUNT(*) FROM agent_runs WHERE tenant='T1'"
                     ).fetchone()[0]
    con.close()
    check("迁移后新租户有数据", n10 == 1, str(n10))
    check("⛔ 迁移不删原租户数据", n1 == 1, str(n1))


# ═══════════════════════════════════════════════════════════════
print(f"\n{'=' * 64}")
print(f"通过 {len(PASS)}  失败 {len(FAIL)}")
if FAIL:
    print("\n失败明细：")
    for n, d in FAIL:
        print(f"  ❌ {n}" + (f"  → {d}" if d else ""))
print("=" * 64)
sys.exit(1 if FAIL else 0)
