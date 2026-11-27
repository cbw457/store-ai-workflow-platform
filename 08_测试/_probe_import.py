"""导入诊断"""
import json, sqlite3, sys, tempfile, zipfile
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "01_平台核心"))
sys.path.insert(0, str(ROOT / "08_测试"))
from data_lifecycle import DataLifecycle
from test_data_lifecycle import make_kb

with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
    kb = make_kb(Path(td))
    dl = DataLifecycle(kb)
    out = Path(td) / "m.zip"
    r = dl.export("T1", out_path=out)
    print("导出:", r.ok, r.total_rows, r.tables)
    with zipfile.ZipFile(out) as z:
        for n in z.namelist():
            print(" ", n)
        body = z.read("data/platform.sqlite/agent_runs.jsonl").decode()
        print("  内容:", body)
    imp = dl.import_package(out, tenant="T9")
    print("导入:", json.dumps(imp, ensure_ascii=False))
    con = sqlite3.connect(str(kb / "platform.sqlite"))
    for t in ("agent_runs", "knowledge_docs"):
        rows = con.execute(f"SELECT * FROM {t}").fetchall()
        print(f"  {t}: {rows}")
    con.close()
