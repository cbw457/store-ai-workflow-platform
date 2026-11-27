"""manifest hash 诊断"""
import hashlib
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
    print("构建:", r.get("ok"), "hash:", r.get("manifest_hash", "")[:16])
    with zipfile.ZipFile(out) as z:
        names = z.namelist()
        print("names:", names[:5])
        print("有 manifest.sha256:", "manifest.sha256" in names)
        if "manifest.sha256" in names:
            print("  内容:", z.read("manifest.sha256").decode()[:20])
        raw = z.read("manifest.json").decode("utf-8")
        print("manifest 原始前 80:", raw[:80])
        # 重算
        man = json.loads(raw)
        got = hashlib.sha256(
            json.dumps(man, ensure_ascii=False, indent=2).encode("utf-8")
        ).hexdigest()
        print("重算:", got[:16])
    vs.close()
