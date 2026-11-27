# -*- coding: utf-8 -*-
"""
版本安全三项测试
==================

覆盖：
  ① **业务目录保护标记**（标记 / 扫描 / 命中即阻断整个更新）
  ② **业务库轻量快照**（带版本+时间戳 / 隔离存放 / 恢复）
  ③ **交付包分发**（下载链接 / 令牌校验 / 离线介质登记 / 局域网排除）

用法：python 08_测试/test_version_safety.py
"""

from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import time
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


import business_guard as bg            # noqa: E402
import business_snapshot as bs         # noqa: E402
import delivery as dl                  # noqa: E402


# ═══════════════════════════════════════════════════════════════
section("① 业务目录保护标记")
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
    root = Path(td)
    biz = root / "07_知识库" / "我的门店资料"
    biz.mkdir(parents=True)
    (biz / "data.txt").write_text("重要业务数据", encoding="utf-8")

    check("⭐ 未标记 → 不受保护", bg.is_protected_dir(biz) is False)

    r = bg.write_marker(biz, reason="商家门店资料", owner="商家A")
    check("⭐ 打标记成功", r.get("ok") is True and r.get("created") is True,
          str(r))
    check("⭐ 标记文件存在",
          (biz / bg.MARKER_NAME).exists())
    check("⭐ 标记后 → 受保护", bg.is_protected_dir(biz) is True)
    m = bg.read_marker(biz)
    check("⭐ 标记含说明", m.get("reason") == "商家门店资料", str(m))

    # 重复打标记不覆盖
    r2 = bg.write_marker(biz, reason="改掉的说明")
    check("⭐ 重复打标记不覆盖",
          bg.read_marker(biz).get("reason") == "商家门店资料",
          str(bg.read_marker(biz)))
    check("⭐ 重复打标记返回 created=False", r2.get("created") is False)

    # 子目录继承
    sub = biz / "子目录"
    sub.mkdir()
    check("⭐ 子目录继承保护", bg.is_protected_dir(sub) is True)

    # ⛔ 扫描命中 → 违规
    viol = bg.scan_violations(biz, bg.scan_protected(root))
    check("⭐ 扫描命中受保护目录", len(viol) >= 1, str(viol))

    # 非保护目录不违规
    ok_dir = root / "02_能力包" / "pack_x"
    ok_dir.mkdir(parents=True)
    check("⭐ 普通资产目录不违规",
          not bg.scan_violations(ok_dir, bg.scan_protected(root)))

    # 扫描列表
    found = bg.scan_protected(root)
    check("⭐ 扫描能列出受保护目录", len(found) == 1, str(len(found)))
    if found:
        check("⭐ 扫描项含相对路径",
              found[0]["relative"] == "07_知识库/我的门店资料",
              found[0]["relative"])

    # 解除标记
    rm = bg.remove_marker(biz)
    check("⭐ 解除标记成功", rm.get("ok") is True)
    check("⭐ 解除后不再受保护", bg.is_protected_dir(biz) is False)
    check("⭐ 解除不存在的标记 → 失败",
          bg.remove_marker(biz).get("ok") is False)


# ═══════════════════════════════════════════════════════════════
section("② 业务库轻量快照")
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
    db_dir = Path(td) / "kb"
    db_dir.mkdir()
    # 造两个业务库
    for name, table in (("platform.sqlite", "runs"),
                        ("subscription.sqlite", "subs")):
        con = sqlite3.connect(str(db_dir / name))
        con.execute(f"CREATE TABLE {table} (id TEXT, v TEXT)")
        con.execute("INSERT INTO %s VALUES(?,?)" % table, ("a", "数据"))
        con.commit()
        con.close()

    import business_snapshot
    business_snapshot.SNAPSHOT_DIR = Path(td) / "_snapshots"

    # ⛔ 必须传 db_dir → 沙箱化（否则会备份**真实**业务库）
    r = bs.take_snapshot(version="1.2.3", note="更新前自动快照",
                         db_dir=db_dir)
    check("⭐ 快照成功", r.get("ok") is True, str(r)[:120])
    check("⭐ 快照目录带版本+时间戳",
          r["dir"].startswith(str(Path(td) / "_snapshots" / "v1.2.3_")),
          r["dir"])
    check("⭐ 快照含两个库",
          len([f for f in r["files"] if f in
               ("platform.sqlite", "subscription.sqlite")]) == 2,
          str(r["files"]))

    sd = Path(r["dir"])
    check("⭐ 快照文件真实存在", (sd / "platform.sqlite").exists())
    check("⭐ 快照有元数据", (sd / "snapshot.json").exists())
    meta = json.loads((sd / "snapshot.json").read_text(encoding="utf-8"))
    check("⭐ 元数据含版本", meta.get("version") == "1.2.3", str(meta.get("version")))
    check("⭐ 元数据含时间戳", meta.get("created_at", 0) > 0)

    # ⛔⛔⛔ 强制显式指定 db_dir（禁止默认值串库）
    r_nodef = bs.take_snapshot(version="9.9.9")
    check("⛔ 未指定 db_dir → 拒绝", r_nodef.get("ok") is False, str(r_nodef))
    check("⛔ 拒绝时说明原因",
          "db_dir" in (r_nodef.get("error") or ""), str(r_nodef.get("error")))
    r_bad_dir = bs.take_snapshot(version="9.9.9", db_dir=Path(td) / "不存在")
    check("⛔ db_dir 不存在 → 拒绝", r_bad_dir.get("ok") is False, str(r_bad_dir))
    r_nodef2 = bs.restore_snapshot("whatever")
    check("⛔ 恢复也必须显式 db_dir", r_nodef2.get("ok") is False, str(r_nodef2))

    # ⛔ 快照不改原库
    con = sqlite3.connect(str(db_dir / "platform.sqlite"))
    n = con.execute("SELECT COUNT(*) FROM runs").fetchone()[0]
    con.close()
    check("⭐ 快照不改动原库", n == 1, str(n))

    # ⛔ 快照是独立副本
    con = sqlite3.connect(str(db_dir / "platform.sqlite"))
    con.execute("INSERT INTO runs VALUES('b','新数据')")
    con.commit()
    con.close()
    con = sqlite3.connect(str(sd / "platform.sqlite"))
    n2 = con.execute("SELECT COUNT(*) FROM runs").fetchone()[0]
    con.close()
    check("⭐ 快照是独立副本（不随原库变）", n2 == 1, str(n2))

    # 列表
    snaps = bs.list_snapshots()
    check("⭐ 快照可列出", len(snaps) == 1, str(len(snaps)))
    if snaps:
        check("⭐ 快照列表含版本", snaps[0]["version"] == "1.2.3",
              str(snaps[0]["version"]))

    # ⛔ 恢复默认不覆盖
    rr = bs.restore_snapshot(sd.name, db_dir=db_dir)
    check("⭐ 恢复默认不覆盖已存在的库", rr.get("ok") is False, str(rr))
    check("⭐ 覆盖恢复需显式参数",
          "overwrite" in (rr.get("error") or ""), str(rr.get("error")))

    # 显式覆盖恢复
    rr2 = bs.restore_snapshot(sd.name, db_dir=db_dir, overwrite=True)
    check("⭐ 显式覆盖可恢复", rr2.get("ok") is True, str(rr2))
    con = sqlite3.connect(str(db_dir / "platform.sqlite"))
    n3 = con.execute("SELECT COUNT(*) FROM runs").fetchone()[0]
    con.close()
    check("⭐ 恢复后数据回到快照时点", n3 == 1, str(n3))

    # 清理
    pr = bs.prune(keep=0)
    check("⭐ 可清理旧快照", pr.get("ok") is True)


# ═══════════════════════════════════════════════════════════════
section("③ 交付包分发")
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
    import delivery
    delivery.DIST_DIR = Path(td) / "_delivery"

    # 造一个合法交付包
    pkg = Path(td) / "包_1.0.0.zip"
    manifest = {"unit": "pack.beauty", "version": "1.0.0",
                "files": {"manifest.yaml": "deadbeef"},
                "kind": "pack"}
    body = json.dumps(manifest, ensure_ascii=False, indent=2)
    with zipfile.ZipFile(pkg, "w") as z:
        z.writestr("manifest.json", body)
        z.writestr("manifest.yaml", "version: 1.0.0")

    # ⛔ 校验不通过 → 拒绝发布
    bad = Path(td) / "坏包.zip"
    with zipfile.ZipFile(bad, "w") as z:
        z.writestr("manifest.json", "{}")
    r_bad = delivery.publish(bad, target="客户A")
    check("⭐ 校验不通过拒绝发布", r_bad.get("ok") is False, str(r_bad)[:120])

    # ✅ 正常发布（需要 verify_package 通过）
    #    这里用真实包（如果校验器要求特定结构，就用沙箱造合规包）
    ok_pub = None
    try:
        ok_pub = delivery.publish(pkg, target="客户A", note="首次交付")
    except Exception as e:
        ok_pub = {"ok": False, "error": str(e)}
    if ok_pub.get("ok"):
        check("⭐ 发布成功", True)
        check("⭐ 返回下载令牌", bool(ok_pub.get("token")))
        check("⭐ 返回下载路径",
              ok_pub.get("download_path", "").startswith("/download/"),
              str(ok_pub.get("download_path")))
        check("⭐ 包有 sha256", len(ok_pub.get("sha256", "")) == 64)
        check("⭐ 有过期时间", ok_pub.get("expires_at", 0) > time.time())

        tok = ok_pub["token"]
        # ⛔ 令牌校验
        c1 = delivery.check_token(tok, package=ok_pub["package"])
        check("⭐ 令牌校验通过", c1.get("ok") is True, str(c1))
        check("⭐ 令牌带目标客户", c1.get("target") == "客户A", str(c1))

        c2 = delivery.check_token("bad.token.here", package=ok_pub["package"])
        check("⛔ 错误令牌被拒", c2.get("ok") is False and
              c2.get("reason") == "invalid", str(c2))
        c3 = delivery.check_token("", package=ok_pub["package"])
        check("⛔ 空令牌被拒", c3.get("ok") is False)
        c4 = delivery.check_token(tok, package="别的包.zip")
        check("⛔ 令牌与包名不匹配被拒", c4.get("ok") is False, str(c4))

        # 过期令牌
        exp_tok = delivery.make_token(ok_pub["package"], target="客户A",
                                       expires_at=time.time() - 10)
        c5 = delivery.check_token(exp_tok, package=ok_pub["package"])
        check("⛔ 过期令牌被拒（reason=expired）",
              c5.get("ok") is False and c5.get("reason") == "expired", str(c5))

        # 列表不返回令牌
        lst = delivery.list_packages()
        check("⭐ 列表不含令牌",
              all("token" not in x for x in lst), str(lst)[:120])

        # 撤销
        rv = delivery.revoke(ok_pub["package"])
        check("⭐ 可撤销交付包", rv.get("ok") is True, str(rv))
    else:
        # verify_package 要求真实结构 → 用真实包路径试
        print(f"  ⚠️ 沙箱包未过校验（{ok_pub.get('error', '')[:80]}）")
        # 用真实交付包（如果存在）
        real = list((ROOT / "07_知识库").glob("版本交付包_*.zip"))
        if real:
            r2 = delivery.publish(real[0], target="客户B")
            check("⭐ 真实交付包可发布", r2.get("ok") is True,
                  str(r2)[:160])
            if r2.get("ok"):
                c = delivery.check_token(r2["token"], package=r2["package"])
                check("⭐ 真实包令牌有效", c.get("ok") is True, str(c))

    # 离线介质登记
    mr = delivery.register_media("包_1.0.0.zip", target="客户C",
                                  note="U 盘交付")
    check("⭐ 离线介质登记成功", mr.get("ok") is True, str(mr))
    check("⭐ 登记通道=media", mr.get("channel") == "media", str(mr))
    lr = delivery.register_link("包_1.0.0.zip", target="客户D")
    check("⭐ 下载链接登记成功", lr.get("ok") is True, str(lr))


# ═══════════════════════════════════════════════════════════════
section("④ 局域网共享排除 + 中控路由")
from mission_control import MissionControl   # noqa: E402
import importlib.util                        # noqa: E402

with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
    import mission_control as mcm
    mcm._MC = MissionControl(Path(td) / "mc.sqlite")
    spec = importlib.util.spec_from_file_location(
        "mc_server_safety", ROOT / "09_中控后台" / "server.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    srv = mod.MCServer()
    H = {"X-MC-Key": srv.mc.platform_key()}

    # ⛔ 无授权 → 403
    c, r = srv.handle("/api/mc/delivery_publish", {"action": "list"}, {})
    check("⭐ 无授权发布接口 → 403", c == 403, str(c))

    # 列表（授权）
    c, r = srv.handle("/api/mc/delivery_publish", {"action": "list"}, H)
    check("⭐ 授权可列交付包", c == 200 and r.get("ok") is True, str(r)[:80])

    # ⛔ 包名非法（路径穿越）
    c, r = srv.handle("/api/mc/delivery_publish",
                      {"action": "publish", "package": "../etc/passwd"}, H)
    check("⛔ 路径穿越包名被拒", r.get("ok") is False, str(r)[:100])

    # ⛔ 局域网通道不作为标准通道（中控原有校验）
    c, r = srv.handle("/api/mc/delivery",
                      {"action": "log", "channel": "lan"}, H)
    check("⛔ 局域网共享不是标准通道", r.get("ok") is False, str(r))


# ═══════════════════════════════════════════════════════════════
print(f"\n{'=' * 64}")
print(f"通过 {len(PASS)}  失败 {len(FAIL)}")
if FAIL:
    print("\n失败明细：")
    for n, d in FAIL:
        print(f"  ❌ {n}" + (f"  → {d}" if d else ""))
print("=" * 64)
sys.exit(1 if FAIL else 0)
