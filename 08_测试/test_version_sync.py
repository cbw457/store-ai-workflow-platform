# -*- coding: utf-8 -*-
"""
私有化版本同步策略测试（B ③）
==============================

覆盖：
  ① 版本单元（各自独立版本号）
  ② 同步三档（notify / notify_download / manual）+ 默认不自动更新
  ③ 一键更新（自动备份 → 更新 → 记录 → 可回滚）
  ④ 严格边界（密钥/租户数据绝不进入包）
  ⑤ 交付包构建 + 校验（逐文件 hash）
  ⑥ 失败自动回滚

用法：python 08_测试/test_version_sync.py
"""

from __future__ import annotations

import json
import sys
import tempfile
import zipfile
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


import version_sync as _vs_mod
from version_sync import (VersionSync, SYNC_POLICIES, FORBIDDEN_PATTERNS,  # noqa
                           _is_forbidden, _ver_gt)


def _sandbox(td: str) -> None:
    """
    ⭐ **把 version_sync 的 ROOT 指向临时目录**

    ⛔ 为什么必须隔离（2026-11-25 实测踩到）：
       更新操作会**真的改文件**（这是设计如此）
       → 测试直接跑在生产目录上 → 失败时文件停在中间态
       → 而且会**污染下次运行的基线**（版本号被改了 → "检测不到更新"）
       → 所以测试必须在自己的沙箱里跑
    """
    import shutil
    root = Path(td) / "fake_root"
    for sub in ("01_平台核心", "02_能力包", "04_工作流"):
        (root / sub).mkdir(parents=True, exist_ok=True)
    # 复制需要的最小文件集
    src_root = ROOT
    for rel in ("01_平台核心/__version__.json",
                "01_平台核心/merchant_templates.py",
                "04_工作流/help_center.yaml"):
        s = src_root / rel
        if s.exists():
            d = root / rel
            d.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(s, d)
    for d in (src_root / "02_能力包").glob("pack_*"):
        if not d.is_dir():
            continue
        dst = root / "02_能力包" / d.name
        dst.mkdir(parents=True, exist_ok=True)
        for f in d.iterdir():
            if f.is_file() and f.suffix in (".yaml", ".py"):
                shutil.copy2(f, dst / f.name)
    _vs_mod.ROOT = root
    return root


# ═══════════════════════════════════════════════════════════════
section("① 版本单元（各自独立版本号）")
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
    _sandbox(td)
    vs = VersionSync(Path(td) / "vs.sqlite", backup_dir=Path(td) / "bak")
    units = vs.units()
    keys = [u.key for u in units]
    check("扫描到版本单元", len(units) >= 14, str(len(units)))
    check("⭐ 四类单元齐全",
          all(k in keys for k in ("core", "template_pool", "help_center"))
          and any(k.startswith("pack.") for k in keys),
          str(keys[:5]))
    # ⭐ 各自独立版本号
    vers = {u.key: u.version for u in units}
    check("核心有版本号", vers.get("core") not in (None, "", "0.0.0"),
          str(vers.get("core")))
    check("模板池有独立版本号",
          vers.get("template_pool") not in (None, "", "0.0.0"),
          str(vers.get("template_pool")))
    check("帮助中心有独立版本号",
          vers.get("help_center") not in (None, "", "0.0.0"),
          str(vers.get("help_center")))
    check("行业包有版本号",
          all(vers[k] != "0.0.0" for k in keys if k.startswith("pack.")),
          str([(k, vers[k]) for k in keys if k.startswith("pack.")
               and vers[k] == "0.0.0"]))
    # 单元种类白名单
    check("单元种类都在白名单内",
          all(u.kind in ("core", "pack", "template_pool", "help")
              for u in units), str({u.kind for u in units}))
    vs.close()


# ═══════════════════════════════════════════════════════════════
section("② 同步三档 + 默认不自动更新")
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
    _sandbox(td)
    vs = VersionSync(Path(td) / "vs.sqlite", backup_dir=Path(td) / "bak")
    check("⭐ 默认模式是 notify（不自动更新）",
          vs.policy() == "notify", vs.policy())
    check("模式集合不含 auto", "auto" not in SYNC_POLICIES, str(SYNC_POLICIES))
    # ⛔ 设 auto → 拒绝
    r = vs.set_policy("auto")
    check("⛔ 设置 auto 被拒", r.get("ok") is False, str(r))
    check("⛔ 拒绝后仍是 notify", vs.policy() == "notify")
    # 三档都能设
    for p in ("notify", "notify_download", "manual"):
        rr = vs.set_policy(p)
        check(f"模式 {p} 可设置", rr.get("ok") is True and vs.policy() == p,
              str(rr))

    # 发布远端版本
    vs.set_policy("notify")
    vs.publish_remote("pack.beauty", "0.2.0")
    ck = vs.check_updates()
    item = [i for i in ck["items"] if i["key"] == "pack.beauty"][0]
    check("检测到可更新", item["newer"] is True, str(item))
    check("⭐ notify 档不可一键更新", item["can_update"] is False)
    check("⭐ notify 档不可下载", item["can_download"] is False)

    vs.set_policy("notify_download")
    ck = vs.check_updates()
    item = [i for i in ck["items"] if i["key"] == "pack.beauty"][0]
    check("notify_download 档可下载", item["can_download"] is True)
    check("⭐ notify_download 档仍不可一键更新", item["can_update"] is False)

    vs.set_policy("manual")
    ck = vs.check_updates()
    item = [i for i in ck["items"] if i["key"] == "pack.beauty"][0]
    check("manual 档可一键更新", item["can_update"] is True)
    check("⭐ update_count 正确", ck["update_count"] == 1, str(ck["update_count"]))
    vs.close()


# ═══════════════════════════════════════════════════════════════
section("③ 一键更新（备份 → 更新 → 记录 → 回滚）")
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
    _root = _sandbox(td)
    vs = VersionSync(Path(td) / "vs.sqlite", backup_dir=Path(td) / "bak")
    vs.set_policy("manual")
    vs.publish_remote("pack.beauty", "0.2.0")

    # 造一个更新来源目录
    src = Path(td) / "src"
    src.mkdir(parents=True, exist_ok=True)
    orig_mf = _vs_mod.ROOT / "02_能力包" / "pack_beauty" / "manifest.yaml"
    orig_text = orig_mf.read_text(encoding="utf-8")
    (src / "02_能力包" / "pack_beauty").mkdir(parents=True, exist_ok=True)
    (src / "02_能力包" / "pack_beauty" / "manifest.yaml").write_text(
        orig_text.replace("version: 0.1.0", "version: 0.2.0"),
        encoding="utf-8")

    r = vs.apply_update("pack.beauty", "0.2.0", source_dir=src)
    check("更新成功", r.get("ok") is True, str(r)[:200])
    check("⭐ 更新前自动备份", bool(r.get("backup")) and
          Path(r["backup"]).exists(), str(r.get("backup")))
    # 文件确实被替换
    new_text = orig_mf.read_text(encoding="utf-8")
    check("目标文件已更新", "version: 0.2.0" in new_text, new_text[:80])
    # 历史记录
    hist = vs.history("pack.beauty")
    check("写入历史记录", len(hist) >= 1, str(len(hist)))
    check("历史记录含前后版本",
          hist[0]["from_ver"] and hist[0]["to_ver"] == "0.2.0",
          str(hist[0])[:150])

    # ⭐ 回滚
    rb = vs.rollback(hist[0]["id"])
    check("回滚成功", rb.get("ok") is True, str(rb)[:150])
    back_text = orig_mf.read_text(encoding="utf-8")
    check("⭐ 回滚后文件还原", "version: 0.1.0" in back_text,
          back_text[:80])
    # 还原现场
    orig_mf.write_text(orig_text, encoding="utf-8")
    vs.close()


# ═══════════════════════════════════════════════════════════════
section("④ 严格边界（密钥/租户数据绝不外流）")
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
    _sandbox(td)
    vs = VersionSync(Path(td) / "vs.sqlite", backup_dir=Path(td) / "bak")

    # ⛔ 禁同步特征命中
    for bad in ("07_知识库/platform.sqlite",
                "07_知识库/model_config.sqlite",
                "07_知识库/settings.json",
                "01_平台核心/.env",
                "平台工具/private_key.b64",
                "07_知识库/unknown_demands.sqlite"):
        check(f"⛔ {bad} 命中禁同步", _is_forbidden(bad), "未命中")
    for okp in ("02_能力包/pack_beauty/manifest.yaml",
                "04_工作流/help_center.yaml",
                "01_平台核心/merchant_templates.py"):
        check(f"✅ {okp} 允许同步", not _is_forbidden(okp), "误判")

    # ⛔ 交付包不含敏感文件
    out = Path(td) / "pkg.zip"
    pkg = vs.build_package(out_path=out)
    check("构建交付包成功", pkg.get("ok") is True, str(pkg)[:150])
    with zipfile.ZipFile(out) as z:
        names = z.namelist()
    leaked = [n for n in names if _is_forbidden(n)]
    check("⛔ 交付包不含密钥/租户数据", not leaked, str(leaked[:5]))
    check("交付包含行业包文件",
          any(n.startswith("02_能力包/pack_beauty/") for n in names))
    check("交付包含帮助中心配置",
          any("help_center.yaml" in n for n in names))
    check("⛔ 交付不含智能体模板（人工审核后发版）",
          not any(n.startswith("03_智能体模板/") for n in names),
          str([n for n in names if n.startswith("03_")][:3]))

    # ⛔ 校验：篡改 → 校验失败
    #   ⛔ 必须改**确实存在**的字符串（原来改 "1.0.0" → 9.9.9
    #      但 manifest 里没有 "1.0.0" → 什么都没改 → 校验当然通过）
    bad_pkg = Path(td) / "bad.zip"
    _changed = False
    with zipfile.ZipFile(out, "r") as zin, \
            zipfile.ZipFile(bad_pkg, "w") as zout:
        for item in zin.namelist():
            data = zin.read(item)
            if item == "manifest.json":
                # 改版本号（交付包可以"改版本号"而不被发现 → 必须能查出）
                data = data.replace(b'"version": "1.0.0"',
                                    b'"version": "9.9.9"')
                _changed = b'"version": "9.9.9"' in data
            zout.writestr(item, data)
    check("篡改确实生效（改了 manifest 版本号）", _changed is True)
    v = vs.verify_package(bad_pkg)
    check("⛔ 篡改后校验失败", v["ok"] is False, str(v.get("error"))[:100])
    check("校验报告具体失败项", any(not c["ok"] for c in v["checks"]),
          str([c["name"] for c in v["checks"] if not c["ok"]]))

    # ⛔ 篡改业务文件 → 也能检出
    bad_pkg2 = Path(td) / "bad2.zip"
    with zipfile.ZipFile(out, "r") as zin, \
            zipfile.ZipFile(bad_pkg2, "w") as zout:
        for item in zin.namelist():
            data = zin.read(item)
            # ⛔ 改**确实存在**的内容（manifest 里没有 id 字段行）
            if item.endswith("pack_beauty/manifest.yaml"):
                data = data.replace(b"version: 0.1.0",
                                    b"version: 9.9.9")
            zout.writestr(item, data)
    v2 = vs.verify_package(bad_pkg2)
    check("⛔ 篡改业务文件也检得出", v2["ok"] is False,
          str([c["name"] for c in v2["checks"] if not c["ok"]]))
    vs.close()


# ═══════════════════════════════════════════════════════════════
section("⑤ 失败自动回滚")
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
    _sandbox(td)
    vs = VersionSync(Path(td) / "vs.sqlite", backup_dir=Path(td) / "bak")
    vs.set_policy("manual")
    vs.publish_remote("pack.beauty", "0.3.0")

    # ⛔ 来源目录里有禁同步文件 → 更新应失败并回滚
    src = Path(td) / "src2"
    (src / "02_能力包" / "pack_beauty").mkdir(parents=True, exist_ok=True)
    (src / "02_能力包" / "pack_beauty" / "manifest.yaml").write_text(
        "version: 0.3.0\n", encoding="utf-8")
    (src / "07_知识库").mkdir(parents=True, exist_ok=True)
    (src / "07_知识库" / "settings.json").write_text("{}", encoding="utf-8")

    r = vs.apply_update("pack.beauty", "0.3.0", source_dir=src)
    check("⛔ 含禁同步路径的更新被拒", r.get("ok") is False, str(r)[:150])
    check("⛔ 失败时已回滚", r.get("rolled_back") is True, str(r)[:150])
    hist = vs.history("pack.beauty")
    check("失败也留痕", len(hist) >= 1 and hist[0]["ok"] == 0, str(hist[:1]))
    vs.close()


# ═══════════════════════════════════════════════════════════════
section("⑥ 版本比较工具")
check("1.0.1 > 1.0.0", _ver_gt("1.0.1", "1.0.0") is True)
check("0.2.0 > 0.1.0", _ver_gt("0.2.0", "0.1.0") is True)
check("1.0.0 > 1.0.0 为假", _ver_gt("1.0.0", "1.0.0") is False)
check("1.0.0 > 0.9.9", _ver_gt("1.0.0", "0.9.9") is True)
check("格式异常不崩", _ver_gt("abc", "1.0.0") is False)


# ═══════════════════════════════════════════════════════════════
print(f"\n{'=' * 64}")
print(f"通过 {len(PASS)}  失败 {len(FAIL)}")
if FAIL:
    print("\n失败明细：")
    for n, d in FAIL:
        print(f"  ❌ {n}" + (f"  → {d}" if d else ""))
print("=" * 64)
sys.exit(1 if FAIL else 0)
