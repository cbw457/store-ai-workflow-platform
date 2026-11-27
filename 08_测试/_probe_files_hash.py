"""files hash 诊断"""
import json
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "01_平台核心"))
import version_sync as vm

with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
    vs = vm.VersionSync(Path(td) / "vs.sqlite", backup_dir=Path(td) / "bak")
    out = Path(td) / "p.zip"
    r = vs.build_package(out_path=out)
    with zipfile.ZipFile(out) as z:
        man = json.loads(z.read("manifest.json").decode("utf-8"))
        files = man.get("files") or {}
        print("manifest.files 条数:", len(files))
        for k in list(files)[:3]:
            print("  ", k, "->", files[k][:12])
        # 验证一个
        for rel, h in list(files.items())[:1]:
            if rel in z.namelist():
                import hashlib
                got = hashlib.sha256(z.read(rel)).hexdigest()
                print("  重算", rel[:40], got[:12], "== 存的?", got == h)
            else:
                print("  ⚠️ 文件不在包里:", rel)
    vs.close()
