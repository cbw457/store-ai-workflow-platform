"""导入诊断（独立，不 import 测试模块）"""
import json
import sqlite3
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "01_平台核心"))
from data_lifecycle import DataLifecycle


def make_kb(td):
    kb = td / "07_知识库"
    kb.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(kb / "platform.sqlite"))
    con.executescript("""
    CREATE TABLE agent_runs (run_id TEXT PRIMARY KEY, agent_id TEXT,
      tenant TEXT, status TEXT, created_at REAL, payload TEXT);
    CREATE TABLE knowledge_docs (id TEXT PRIMARY KEY, tenant TEXT,
      category TEXT, key TEXT, value TEXT);
    """)
    con.execute("INSERT INTO agent_runs VALUES "
                "('r1','groupon','T1','done',1,'{}')")
    con.execute("INSERT INTO knowledge_docs VALUES "
                "('k1','T1','origin','苹果','山东')")
    con.commit()
    con.close()
    return kb


with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
    kb = make_kb(Path(td))
    dl = DataLifecycle(kb)
    out = Path(td) / "m.zip"
    r = dl.export("T1", out_path=out)
    print("导出:", r.ok, r.total_rows, r.tables)
    with zipfile.ZipFile(out) as z:
        for n in z.namelist():
            print("  文件:", n)
        body = z.read("data/platform.sqlite/agent_runs.jsonl").decode()
        print("  agent_runs 内容:", body)

    imp = dl.import_package(out, tenant="T9")
    print("导入结果:", json.dumps(imp, ensure_ascii=False))

    con = sqlite3.connect(str(kb / "platform.sqlite"))
    for t in ("agent_runs", "knowledge_docs"):
        rows = con.execute(f"SELECT * FROM {t}").fetchall()
        print(f"  {t}: {rows}")
    con.close()
