"""主题 JSON ↔ themes.css 一致性诊断"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "01_平台核心"))
from themes import ThemeManager
import tempfile

with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
    tm = ThemeManager(Path(td) / "t.sqlite")
    r = tm.vars_match_css()
    for k, v in r.items():
        print(f"{k}: ok={v.get('ok')}")
        if v.get("missing_in_css"):
            print("   CSS 缺:", v["missing_in_css"][:8])
        if v.get("extra_in_css"):
            print("   CSS 多:", v["extra_in_css"][:8])
        print(f"   json={v.get('json_count')} css={v.get('css_count')}")
    tm.close()
