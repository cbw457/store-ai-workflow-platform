"""
插件系统端到端测试
====================

⛔ 核心验证（2026-11-24）：
   「商家装了行业包 → 平台立刻多出能力」这件事，
   **必须真的跑一遍**，不能只看代码。

验证链路：
   SDK 生成插件 → 校验 → 安装 → 能力被注册表加载 → 真的能执行 → 卸载
"""

import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "01_平台核心"))

from capability import CapabilityRegistry, RunContext          # noqa: E402
from plugins import PluginManager                             # noqa: E402
from plugin_sdk import scaffold, validate                     # noqa: E402

ok = 0
fail = 0
fails = []


def check(name, cond, detail=""):
    global ok, fail
    if cond:
        ok += 1
        print(f"  OK  {name}")
    else:
        fail += 1
        fails.append(f"{name} — {detail}")
        print(f"  ERR {name}  {detail}")


def main():
    tmp = Path(tempfile.mkdtemp(prefix="sgai_plug_"))
    print(f"=== 插件系统测试 ===\n工作目录: {tmp}\n")

    # ① SDK 生成
    print("[1] 插件脚手架")
    src = tmp / "src" / "demo.myplugin"
    r = scaffold(src, "demo.myplugin", "示例插件", summary="演示用")
    check("脚手架生成成功", r.get("ok") is True)
    check("生成了 3 个文件", len(r.get("files", [])) == 3, str(r.get("files")))
    check("manifest.yaml 存在", (src / "manifest.yaml").exists())
    check("capabilities.py 存在", (src / "capabilities.py").exists())
    check("README 存在", (src / "README.md").exists())
    v = validate(src)
    check("校验通过", v.get("ok") is True, str(v.get("problems")))

    # ② 安装
    print("\n[2] 安装")
    pm = PluginManager(root=tmp / "installed")
    pm.discover()
    # ⛔⛔⛔ **裁决 1（2026-11-25）：自定义插件加载已下线**
    #    原测试期望「安装成功」→ 现在期望「被拒绝」
    ins = pm.install_from(src)
    check("插件安装被拒（裁决1：已下线）", ins.get("ok") is False, str(ins))
    check("拒绝原因明确说明已下线",
          "下线" in (ins.get("error") or ""), str(ins.get("error")))
    # 重复安装应被拒（同样因下线）
    ins2 = pm.install_from(src)
    check("重复安装也被拒", ins2.get("ok") is False, str(ins2))
    # ⛔ 插件目录里不应该有任何落地的插件文件
    pm.discover()
    check("插件清单为空（未落地任何插件）",
          "demo.myplugin" not in [x["id"] for x in pm.snapshot()["plugins"]],
          str([x["id"] for x in pm.snapshot()["plugins"]]))

    # ③ 内置能力不受插件下线影响（**核心断言**）
    print("\n[3] 内置能力不受插件下线影响")
    registry = CapabilityRegistry()
    base = registry.discover()
    n_base = len(registry._caps)
    check("基础能力已加载", n_base >= 12, f"{n_base}")
    check("内置能力加载无错误", not base.get("errors"),
          str(base.get("errors"))[:200])
    lr = pm.load_capabilities(registry)
    check("load_capabilities 返回 ok（不报错）",
          lr.get("ok") is True, str(lr)[:200])
    check("load_capabilities 明确标注已下线",
          lr.get("disabled") is True, str(lr.get("disabled")))
    check("不加载任何插件能力",
          not lr.get("loaded"), str(lr.get("loaded")))
    check("插件能力未注册进注册表（安全）",
          "demo.myplugin.example" not in registry._caps,
          str([k for k in registry._caps if "demo" in k]))
    check("内置能力数量未被插件影响", len(registry._caps) == n_base,
          f"{n_base} → {len(registry._caps)}")


    # ④ 插件能力真的能跑
    print("\n[4] 执行")
    cap = registry.get("demo.myplugin.example")
    # ⛔ 插件已下线 → 该能力**不应该存在**（安全断言）
    check("插件能力取不到（已下线）", cap is None, str(cap))
    # ⛔ 但**内置能力照常可执行**（这是「下线不影响主线」的证明）
    from capability import RunContext
    builtin = registry.get("copywriting.compose")
    if builtin is None:
        # 兜底：取任意一个内置能力
        ids = sorted(registry._caps)
        builtin = registry.get(ids[0]) if ids else None
    check("内置能力仍可取到", builtin is not None,
          str(sorted(registry._caps)[:5]))
    if builtin is not None:
        ctx = RunContext()
        ctx.run_id = "plugtest01"
        try:
            res = builtin.run(ctx, {})
            check("内置能力可执行（不抛异常）", res is not None)
        except Exception as e:
            check("内置能力可执行（不抛异常）", False,
                  f"{type(e).__name__}: {e}")


    # ⑤ 卸载
    print("\n[5] 卸载")
    pm3 = PluginManager(root=tmp / "installed")
    pm3.discover()
    un = pm3.uninstall("demo.myplugin")
    # ⛔ 插件已下线 → 根本装不上 → 卸载自然也报「不存在」
    check("卸载返回「插件不存在」（因为压根没装上）",
          un.get("ok") is False and "不存在" in (un.get("error") or ""),
          str(un))
    check("目录确实不存在", not (tmp / "installed" / "demo.myplugin").exists())
    pm4 = PluginManager(root=tmp / "installed")
    pm4.discover()
    check("卸载后不再出现在清单",
          "demo.myplugin" not in [p["id"] for p in pm4.snapshot()["plugins"]])

    # ⑥ 坏插件要显式报错
    print("\n[6] 坏插件处理")
    bad = tmp / "installed" / "bad.plugin"
    bad.mkdir(parents=True, exist_ok=True)
    (bad / "manifest.yaml").write_text("id: bad.plugin\nname: 坏的\n",
                                        encoding="utf-8")
    (bad / "capabilities.py").write_text(
        "import does_not_exist_xxx\n", encoding="utf-8")
    pm5 = PluginManager(root=tmp / "installed")
    pm5.discover()
    reg2 = CapabilityRegistry()
    reg2.discover()
    lr2 = pm5.load_capabilities(reg2)
    # ⛔⛔⛔ **裁决 1 的安全收益**：坏插件**根本不会被执行**
    #    → 不再有「执行到一半报 import 错」的场景
    #    → 一律短路返回，标注已下线
    check("坏插件不会被执行（安全短路）",
          lr2.get("ok") is True and not lr2.get("loaded"),
          str(lr2)[:200])
    check("明确标注已下线", lr2.get("disabled") is True,
          str(lr2.get("disabled")))
    # ⚠️ 只查插件专属前缀（内置能力里本来就有 fresh.bad_fruit_claim 这类 id）
    check("坏插件未进入注册表",
          not [k for k in reg2._caps if k.startswith("bad.plugin")],
          str([k for k in reg2._caps if k.startswith("bad.plugin")]))

    shutil.rmtree(tmp, ignore_errors=True)
    print(f"\n{'='*52}")
    print(f"  通过 {ok} / {ok+fail}")
    for f_ in fails:
        print(f"   ERR {f_}")
    print(f"{'='*52}")
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
