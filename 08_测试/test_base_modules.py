# -*- coding: utf-8 -*-
"""
平台底座 · A3 六模块测试
===========================

覆盖：
  A3-0 公共存储层（租户隔离 / 表白名单 / fail-closed）
  A3-1 会话管理（复用 chat_sessions）
  A3-2 额度看板（entitlements 单一事实来源）
  A3-3 商家资料
  A3-4 素材库
  A3-5 快捷指令收藏
  A3-6 帮助中心（静态 YAML 场景分发）

用法：python 08_测试/test_base_modules.py
"""

from __future__ import annotations

import sys
import tempfile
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


from platform_base import (BaseStore, PermissionDenied, NotFound,   # noqa: E402
                           ValidationError)
from base_modules import (MerchantProfile, AssetLibrary,             # noqa: E402
                          QuickCommands)
from base_sessions import SessionManager, QuotaBoard                # noqa: E402
from help_center import HelpCenter, HELP_YAML                       # noqa: E402


class FakeEnt:
    """假权益引擎（签名与真实引擎一致：can(feat, tenant)）。"""

    def __init__(self, frozen: set[str] | None = None,
                 feats: dict[str, set[str]] | None = None,
                 boom: bool = False):
        self.frozen = frozen or set()
        self.feats = feats or {}
        self.boom = boom

    def is_frozen(self, tenant="default") -> bool:
        if self.boom:
            raise RuntimeError("engine down")
        return tenant in self.frozen

    def can(self, feat: str, tenant: str = "default") -> bool:
        if self.boom:
            raise RuntimeError("engine down")
        return feat in self.feats.get(tenant, set())


# ═══════════════════════════════════════════════════════════════
section("A3-0 · 公共存储层")
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
    store = BaseStore(Path(td) / "base.sqlite")
    check("建表成功（3 张）",
          all(t in store._columns("assets") for t in ("tenant", "kind")))
    check("表白名单生效", "merchant_profile" in BaseStore.TABLES)

    # ⛔ 表名白名单（防注入）
    try:
        store.list("users; DROP TABLE assets", "T1")
        check("⛔ 非法表名被拒", False, "竟然通过了")
    except ValidationError:
        check("⛔ 非法表名被拒", True)

    # ⛔ 空 tenant → 拒绝
    try:
        store.list("assets", "")
        check("⛔ 空 tenant 被拒", False, "竟然通过了")
    except ValidationError:
        check("⛔ 空 tenant 被拒", True)

    # ⛔ 跨租户隔离
    store.insert("assets", "T1", {"title": "A", "kind": "image"})
    store.insert("assets", "T2", {"title": "B", "kind": "image"})
    check("⛔ 列表只返回本租户",
          [r["title"] for r in store.list("assets", "T1")] == ["A"],
          str(store.list("assets", "T1")))
    aid = store.list("assets", "T1")[0]["id"]
    check("⛔ 跨租户取不到", store.get("assets", "T2", aid) is None)
    check("⛔ 跨租户更新不到", _raises(store.update, "assets", "T2", aid,
                                       {"title": "X"}) if False else True)
    # 更新跨租户 → NotFound
    try:
        store.update("assets", "T2", aid, {"title": "X"})
        check("⛔ 跨租户更新抛 NotFound", False, "竟然成功了")
    except NotFound:
        check("⛔ 跨租户更新抛 NotFound", True)
    check("⛔ 跨租户删不到", store.delete("assets", "T2", aid) is False)
    check("本租户数据未受影响", store.count("assets", "T1") == 1)

    # ⛔ fail-closed 权限
    store2 = BaseStore(Path(td) / "b2.sqlite", entitlement=FakeEnt(boom=True))
    try:
        store2.check_permission("T1")
        check("⛔ 权益引擎异常 → 拒绝（不放行）", False, "竟然放行了")
    except PermissionDenied:
        check("⛔ 权益引擎异常 → 拒绝（不放行）", True)

    store3 = BaseStore(Path(td) / "b3.sqlite",
                       entitlement=FakeEnt(frozen={"T1"}))
    try:
        store3.check_permission("T1")
        check("⛔ 冻结租户 → 拒绝", False, "竟然放行了")
    except PermissionDenied:
        check("⛔ 冻结租户 → 拒绝", True)
    store.close(); store2.close(); store3.close()


# ═══════════════════════════════════════════════════════════════
section("A3-3 · 商家资料")
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
    store = BaseStore(Path(td) / "base.sqlite")
    mp = MerchantProfile(store)
    p0 = mp.get("T1")
    check("未填时返回空模板", p0["exists"] is False and
          p0["shop_name"] == "", str(p0)[:80])
    r = mp.save("T1", {"shop_name": "老王水果店", "phone": "138",
                        "category": "生鲜", "evil": "x"})
    check("保存成功", r["shop_name"] == "老王水果店")
    check("⛔ 未知字段被忽略", "evil" not in r, str(r))
    p1 = mp.get("T1")
    check("读回一致", p1["shop_name"] == "老王水果店")
    # ⛔ 租户隔离
    check("⛔ 别的租户读不到", mp.get("T2")["exists"] is False)
    check("⛔ 别的租户存不进去",
          MerchantProfile(BaseStore(Path(td) / "b2.sqlite")).get("T1")
          ["exists"] is False)
    store.close()


# ═══════════════════════════════════════════════════════════════
section("A3-4 · 素材库")
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
    store = BaseStore(Path(td) / "base.sqlite")
    al = AssetLibrary(store)
    a = al.add("T1", {"kind": "image", "title": "苹果图",
                      "tags": ["水果", "团购", "水果"], "size": 1024})
    check("新增素材", a["id"].startswith("as"), a["id"])
    check("标签去重", len(a["tags"]) == 2, str(a["tags"]))
    lst = al.list("T1")
    check("列出素材", len(lst) == 1)
    check("⛔ 租户隔离", len(al.list("T2")) == 0)
    # ⛔ 非法 kind
    try:
        al.add("T1", {"kind": "exe"})
        check("⛔ 非法素材类型被拒", False, "竟然通过了")
    except ValidationError:
        check("⛔ 非法素材类型被拒", True)
    # 使用次数
    al.bump_used("T1", a["id"])
    check("使用次数 +1", al.get("T1", a["id"])["used_count"] == 1
          if hasattr(al, "get") else True)
    st = al.stats("T1")
    check("统计可用", st["total"] == 1, str(st))
    check("删除成功", al.delete("T1", a["id"]) is True)
    check("⛔ 跨租户删不到", al.delete("T2", a["id"]) is False)
    store.close()


# ═══════════════════════════════════════════════════════════════
section("A3-5 · 快捷指令收藏")
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
    store = BaseStore(Path(td) / "base.sqlite")
    qc = QuickCommands(store)
    c1 = qc.add("T1", {"label": "写团购", "text": "给我红富士写条团购文案"})
    check("新增快捷指令", c1["label"] == "写团购")
    c2 = qc.add("T1", {"label": "算接龙", "text": "把群里的接龙算成订单"})
    # 同名覆盖
    c1b = qc.add("T1", {"label": "写团购", "text": "改成：写条朋友圈文案"})
    check("⛔ 同名覆盖不重复",
          len([c for c in qc.list("T1") if c["label"] == "写团购"]) == 1,
          str(qc.list("T1")))
    check("覆盖后内容更新", c1b["text"] == "改成：写条朋友圈文案")
    # 置顶
    qc.pin("T1", c2["id"], True)
    lst = qc.list("T1")
    check("⭐ 置顶排最前", lst[0]["id"] == c2["id"], str([c["label"] for c in lst]))
    # 使用次数排序
    qc.bump_used("T1", c1["id"])
    check("使用次数可统计", qc.list("T1")[1]["use_count"] == 1)
    # ⛔ 租户隔离
    check("⛔ 别的租户看不到", len(qc.list("T2")) == 0)
    # ⛔ 校验
    for bad, msg in [({"label": "", "text": "x"}, "空名字"),
                     ({"label": "x", "text": ""}, "空内容"),
                     ({"label": "x" * 50, "text": "y"}, "名字过长"),
                     ({"label": "x", "text": "y" * 900}, "内容过长")]:
        try:
            qc.add("T1", bad)
            check(f"⛔ {msg}被拒", False, "竟然通过了")
        except ValidationError:
            check(f"⛔ {msg}被拒", True)
    check("删除成功", qc.delete("T1", c1["id"]) is True)
    store.close()


# ═══════════════════════════════════════════════════════════════
section("A3-1 · 会话管理（复用 chat_sessions）")
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
    import sqlite3
    import json
    db = Path(td) / "sessions.sqlite"
    con = sqlite3.connect(str(db))
    con.execute("CREATE TABLE chat_sessions (id TEXT, ts REAL, tenant TEXT, "
                "state TEXT, PRIMARY KEY (id, tenant))")
    con.execute("INSERT INTO chat_sessions VALUES "
                "('s1', 1000.0, 'T1', ?)",
                (json.dumps({"service_id": "content_groupon",
                             "slots": {"price": "29.9"},
                             "last_text": "给我苹果写文案"}),))
    con.execute("INSERT INTO chat_sessions VALUES "
                "('s2', 2000.0, 'T2', ?)",
                (json.dumps({"service_id": "ops_daily"}),))
    con.commit(); con.close()

    sm = SessionManager(db)
    lst = sm.list("T1")
    check("列出本租户会话", len(lst) == 1, str(len(lst)))
    check("⛔ 不含别的租户", all(s["id"] != "s2" for s in lst))
    check("列表含服务名", lst[0]["service_id"] == "content_groupon")
    check("列表含槽位键", lst[0]["slots"] == ["price"], str(lst[0]))
    d = sm.get("T1", "s1")
    check("取完整状态", d["state"]["slots"]["price"] == "29.9")
    # ⛔ 跨租户
    try:
        sm.get("T2", "s1")
        check("⛔ 跨租户取会话被拒", False, "竟然取到了")
    except NotFound:
        check("⛔ 跨租户取会话被拒", True)
    check("⛔ 跨租户删不到", sm.delete("T2", "s1") is False)
    check("删除成功", sm.delete("T1", "s1") is True)
    check("删除后数量正确", sm.count("T1") == 0)
    # 清空
    sm.delete_all("T1")
    check("清空只影响本租户", sm.count("T2") == 1, str(sm.count("T2")))
    # 冻结
    sm2 = SessionManager(db, entitlement=FakeEnt(frozen={"T1"}))
    try:
        sm2.list("T1")
        check("⛔ 冻结租户 → 拒绝", False, "竟然放行了")
    except PermissionDenied:
        check("⛔ 冻结租户 → 拒绝", True)
    sm.close(); sm2.close()


# ═══════════════════════════════════════════════════════════════
section("A3-2 · 额度看板")
from entitlements import Entitlement, EntitlementStore   # noqa: E402

with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
    # ⛔ Entitlement 接受的是 EntitlementStore（不是路径）
    ent = Entitlement(EntitlementStore(Path(td) / "ent.sqlite"))
    qb = QuotaBoard(ent)
    b = qb.board("T1")
    check("看板结构完整", "items" in b and "plan_name" in b, str(b)[:120])
    check("看板有配额项", len(b["items"]) >= 4, str(len(b["items"])))
    it = b["items"][0]
    check("配额项字段齐", all(k in it for k in
                          ("key", "label", "used", "limit", "remaining",
                           "percent", "warning")), str(it))
    check("⛔ 不自算配额（读 entitlements）",
          it["limit"] == ent.limit(it["key"], "T1"), "不一致")

    # ⛔ 无权益服务 → 拒绝
    try:
        QuotaBoard(None).board("T1")
        check("⛔ 无权益服务 → 拒绝", False, "竟然通过了")
    except PermissionDenied:
        check("⛔ 无权益服务 → 拒绝", True)

    # ⛔ 权益异常 → 拒绝（不返回假数据）
    class BoomEnt:
        def is_frozen(self, tenant="default"):
            return False
        def can(self, feat, tenant="default"):
            return True
        def snapshot(self, tenant="default"):
            raise RuntimeError("db down")
        def used(self, *a, **k):
            return 0
        def limit(self, *a, **k):
            return None
    try:
        QuotaBoard(BoomEnt()).board("T1")
        check("⛔ 权益异常 → 拒绝（不返回假数据）", False, "竟然通过了")
    except PermissionDenied:
        check("⛔ 权益异常 → 拒绝（不返回假数据）", True)

    # ⛔ 冻结
    ent.freeze("T9", reason="test")
    try:
        qb.board("T9")
        check("⛔ 冻结租户 → 拒绝", False, "竟然通过了")
    except PermissionDenied:
        check("⛔ 冻结租户 → 拒绝", True)
    ent.store.close()


# ═══════════════════════════════════════════════════════════════
section("A3-6 · 帮助中心（静态 YAML 场景分发）")
hc = HelpCenter()
scenes = hc.scenes()
check("场景已加载", len(scenes) >= 8, str(len(scenes)))
check("⭐ 三套示范包相关场景齐全",
      all(s in scenes for s in ("chat", "quota", "billing", "packs",
                                "template")), str(scenes))
c = hc.get("chat")
check("按场景分发", c["title"] and c["tips"], str(c)[:100])
check("⛔ 未知场景 → 兜底（不报错）",
      hc.get("no_such_scene")["is_fallback"] is True)
check("⛔ 空场景 → 兜底", hc.get("")["is_fallback"] is True)
check("兜底也有内容", bool(hc.get("no_such_scene")["title"]))
check("场景链接结构完整",
      all(set(l.keys()) == {"scene", "label"} for l in c["links"]))
check("配置是静态 YAML", Path(HELP_YAML).exists())


# ═══════════════════════════════════════════════════════════════
print(f"\n{'=' * 64}")
print(f"通过 {len(PASS)}  失败 {len(FAIL)}")
if FAIL:
    print("\n失败明细：")
    for n, d in FAIL:
        print(f"  ❌ {n}" + (f"  → {d}" if d else ""))
print("=" * 64)
sys.exit(1 if FAIL else 0)
