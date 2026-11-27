# -*- coding: utf-8 -*-
"""
授权卡签发工具（⭐ 平台方专用，**绝不进商家交付包**）
==========================================================

⭐ 为什么必须有这个工具
──────────────────────
2026-11-24 调研修正（业界一手源码核实）：
  · Open WebUI：license key 派生 AES-GCM 密钥解密授权文件 + Ed25519 验签
  · Dify Plugin Daemon：RSA-4096 + **多公钥列表** + 签名覆盖「所有文件哈希 + 时间戳」
  · **没有成熟、活跃、MIT 的 Python license key 库值得直接依赖**
    （核查结果：pylic 的 GitHub 仓库 Not Found；license-key 仓库已迁移；
      cryptol 是另一个东西；keygen-sh 是商业 API）
  → **业界主流就是自研 Ed25519 + 本地离线校验** ✅ 我们的选型一致

⛔⛔⛔ **安全铁律**
────────────────
① 私钥**只在这个脚本里**，且要存在**平台方自己的机器**上
   → 本文件与私钥**绝不进安装包、绝不进源码 ZIP、绝不进 Git**
② 每次签发用**同一把私钥**（换私钥 = 所有旧卡作废，除非用多公钥列表过渡）
③ 签发后**当场用校验端验一遍**再发给商家

⚠️ **本脚本放在 `平台工具/` 目录，不在 `01_平台核心/`**
   → 打包脚本只收 `01_平台核心`，所以它天然不会进商家安装包
"""

import sys
import time
from pathlib import Path

# ⛔ 复用平台核心的签发/校验实现（保证签出来的卡一定能被校验端接受）
_CORE = Path(__file__).resolve().parent.parent / "01_平台核心"
sys.path.insert(0, str(_CORE))

import license as L   # noqa: E402

# ⛔⛔⛔ **私钥存在这里**（平台方机器上）
#    第一次使用先运行 `python 签发授权卡.py --init` 生成
PRIVATE_KEY_FILE = Path(__file__).resolve().parent / "private_key.b64"
PUBLIC_KEY_FILE = Path(__file__).resolve().parent / "public_key.b64"


def init_keys():
    """生成密钥对（只做一次）。"""
    if PRIVATE_KEY_FILE.exists():
        print("私钥已存在，不覆盖。")
        print("（要换密钥请先删除 private_key.b64）")
        return
    priv, pub = L.keygen()
    PRIVATE_KEY_FILE.write_text(priv, encoding="utf-8")
    PUBLIC_KEY_FILE.write_text(pub, encoding="utf-8")
    print("✅ 密钥对已生成")
    print(f"   私钥: {PRIVATE_KEY_FILE}")
    print(f"   公钥: {PUBLIC_KEY_FILE}")
    # ⭐ 自动把公钥写进校验端（省得手工复制粘贴出错）
    try:
        import re
        lp = _CORE / "license.py"
        t = lp.read_text(encoding="utf-8")
        t2 = re.sub(r'PUBLIC_KEY_B64 = \(\n    "[^"]*"\n\)',
                    'PUBLIC_KEY_B64 = (\n    "%s"\n)' % pub, t, count=1)
        if t2 != t:
            lp.write_text(t2, encoding="utf-8")
            print("✅ 公钥已自动写入 01_平台核心/license.py")
    except Exception as e:
        print(f"⚠️ 公钥自动写入失败（请手工填）：{e}")
    print()
    print("⭐ 下一步：重新打包（公钥变了，exe 需要重打）")


def issue(tenant: str, plan: str, months: int = 1,
          shop_name: str = "", bind_machine: bool = True,
          seats: int = 1, note: str = ""):
    """签发一张授权卡。"""
    if not PRIVATE_KEY_FILE.exists():
        print("❌ 没有私钥，先运行：python 签发授权卡.py --init")
        sys.exit(1)
    priv = PRIVATE_KEY_FILE.read_text(encoding="utf-8").strip()

    expires = time.time() + months * 30 * 86400 if months else None
    fp = L.machine_fingerprint() if bind_machine else ""

    token = L.make_license(
        priv, tenant=tenant, plan=plan, expires_at=expires,
        fp=fp, shop_name=shop_name, seats=seats, note=note)

    # ⛔ 当场验一遍（签错了不能发给商家）
    valid, payload, why = L.verify_license(token)
    if not valid:
        print(f"❌ 签发后自检失败：{why}")
        print("（大概率是公钥没配到校验端 —— 先执行 --init 并把公钥填进 license.py）")
        sys.exit(1)

    card = L.format_card(token)
    print("=" * 60)
    print(f"  商家: {shop_name or tenant}")
    print(f"  租户: {tenant}")
    print(f"  档位: {plan}")
    print(f"  到期: {time.strftime('%Y-%m-%d', time.localtime(expires)) if expires else '永久'}")
    print(f"  机器绑定: {'是（' + fp + '）' if fp else '否'}")
    print("=" * 60)
    print(card)
    print()
    print("✅ 自检通过。把上面的授权码发给商家，让他在「订阅与额度 → 激活授权」粘贴。")

    # 顺手存一份
    out = Path(__file__).resolve().parent / "已签发" / f"{tenant}_{plan}.txt"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(card, encoding="utf-8")
    print(f"   存档: {out}")


if __name__ == "__main__":
    args = sys.argv[1:]
    if not args or args[0] == "--init":
        init_keys()
    elif args[0] == "--issue":
        # --issue <租户> <档位> [月数] [店名] [不绑机器]
        tenant = args[1] if len(args) > 1 else "default"
        plan = args[2] if len(args) > 2 else "basic"
        months = int(args[3]) if len(args) > 3 else 1
        shop = args[4] if len(args) > 4 else ""
        bind = not (len(args) > 5 and args[5] == "不绑机器")
        issue(tenant, plan, months, shop, bind)
    else:
        print(__doc__)
