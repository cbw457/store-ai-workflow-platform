# -*- coding: utf-8 -*-
"""
授权卡（License）安全测试
===========================

⛔ 为什么这个测试必须单独存在（2026-11-24 实测踩到两次）
──────────────────────────────────────────────────────
授权是**唯一**决定「商家能不能用付费功能」的东西，
一旦失效就是**付钱用不了**或**没付钱也能用**。

本轮真实踩到的 3 个 bug：
  ① 验签异常被笼统报成「Error」→ 排查时完全无从下手
  ② 多公钥循环里 `return True` → **跳过了过期检查和机器绑定检查**
     → 过期卡能激活、别的机器的卡也能激活 → 授权形同虚设
  ③ 内嵌公钥是占位值 → 所有真实授权卡都验签失败

所以这里**专门测「拦得住」**：
  过期卡必须被拒 / 错机器必须被拒 / 篡改必须被拒 / 伪造必须被拒
"""

import base64
import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "01_平台核心"))

import license as L            # noqa: E402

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
    tmp = Path(tempfile.mkdtemp(prefix="sgai_lic_"))
    extra = Path(os.environ["APPDATA"]) / "SocialGroupAI" / "extra_keys.json"
    had_extra = extra.exists()
    old_extra = extra.read_text(encoding="utf-8") if had_extra else None

    print("=== 授权卡安全测试 ===\n")

    priv, pub = L.keygen()
    # 模拟平台方配置公钥
    extra.parent.mkdir(parents=True, exist_ok=True)
    extra.write_text(json.dumps({"keys": [pub]}), encoding="utf-8")

    try:
        # ── 1. 正常卡 ──
        print("[1] 正常授权卡")
        tok = L.make_license(priv, "shop1", "pro", time.time() + 3600,
                             shop_name="老张家水果")
        valid, payload, why = L.verify_license(tok)
        check("真卡可验签", valid is True, why)
        check("载荷正确", payload.get("tenant") == "shop1"
              and payload.get("plan") == "pro", str(payload))
        check("店名保留", payload.get("shop_name") == "老张家水果")

        # ── 2. 过期卡必须被拒 ──
        print("\n[2] 过期卡必须被拒")
        exp_tok = L.make_license(priv, "shop2", "basic", time.time() - 100)
        valid2, _, why2 = L.verify_license(exp_tok)
        check("过期卡被拒", valid2 is False, f"valid={valid2}")
        check("过期原因可读", "过期" in why2, why2)

        # ── 3. 机器绑定必须被拒 ──
        print("\n[3] 机器绑定必须被拒")
        fp_tok = L.make_license(priv, "shop3", "pro", time.time() + 3600,
                                 fp="deadbeefdeadbeef")
        valid3, _, why3 = L.verify_license(fp_tok)
        check("错机器的卡被拒", valid3 is False, f"valid={valid3}")
        check("机器不匹配原因可读", "机器" in why3, why3)

        # 本机绑定的卡必须能过
        fp_ok = L.make_license(priv, "shop4", "pro", time.time() + 3600,
                                fp=L.machine_fingerprint())
        valid3b, _, why3b = L.verify_license(fp_ok)
        check("本机绑定的卡可过", valid3b is True, why3b)

        # ── 4. 篡改必须被拒 ──
        print("\n[4] 篡改必须被拒")
        # 改一个字符
        bad = tok[:-6] + ("AAAAAA" if not tok.endswith("AAAAAA") else "BBBBBB")
        valid4, _, why4 = L.verify_license(bad)
        check("尾部篡改被拒", valid4 is False, f"valid={valid4}")
        # 改载荷（重签名不可能，但结构能过）
        raw = base64.b64decode(tok)
        import struct
        n = struct.unpack(">I", raw[:4])[0]
        payload_bytes = raw[4:4+n]
        forged = json.loads(payload_bytes.decode())
        forged["plan"] = "chain"          # 免费/低档 → 高级档
        fb = json.dumps(forged, sort_keys=True, separators=(",", ":"),
                        ensure_ascii=False).encode()
        fraw = struct.pack(">I", len(fb)) + fb + raw[4+n:]
        valid5, p5, why5 = L.verify_license(base64.b64encode(fraw).decode())
        check("篡改档位被拒", valid5 is False, f"valid={valid5} plan={p5.get('plan')}")
        check("篡改原因可读", why5 != "", why5)

        # ── 5. 伪造（别的私钥）必须被拒 ──
        print("\n[5] 伪造卡必须被拒")
        priv2, pub2 = L.keygen()
        fake = L.make_license(priv2, "shop9", "chain", time.time() + 99999)
        valid6, _, why6 = L.verify_license(fake)
        check("非本平台签发的卡被拒", valid6 is False, f"valid={valid6}")
        check("伪造原因可读", "签名" in why6 or "不匹配" in why6, why6)

        # ── 6. 垃圾输入 ──
        print("\n[6] 垃圾输入必须优雅失败")
        for name, s in [("空串", ""), ("非 base64", "!!!not-base64!!!"),
                        ("太短", "aGVsbG8="), ("随机 200 字符", "x" * 200)]:
            v, _, w = L.verify_license(s)
            check(f"{name} 被拒且不崩溃", v is False, f"valid={v}")
            check(f"{name} 有原因", bool(w), w)

        # ── 7. 授权卡文本格式 ──
        print("\n[7] 文本格式（商家粘贴用）")
        card = L.format_card(tok)
        check("带标识头", card.startswith("SGAI-LICENSE"))
        parsed = L.parse_card(card)
        check("能解析回来", parsed == tok.replace("\n", "").strip()
              or L.parse_card(card) == tok)
        v7, _, w7 = L.verify_license(L.parse_card(card))
        check("解析后能验签", v7 is True, w7)

        # ── 8. 多公钥（密钥轮换）──
        print("\n[8] 多公钥：轮换后旧卡仍有效")
        extra.write_text(json.dumps({"keys": [pub2, pub]}), encoding="utf-8")
        v8, _, w8 = L.verify_license(tok)
        check("新公钥也能验旧卡", v8 is True, w8)
        extra.write_text(json.dumps({"keys": [pub]}), encoding="utf-8")

    finally:
        if had_extra:
            extra.write_text(old_extra, encoding="utf-8")
        else:
            extra.unlink(missing_ok=True)

    print(f"\n{'='*52}")
    print(f"  通过 {ok} / {ok+fail}")
    for f_ in fails:
        print(f"   ERR {f_}")
    print(f"{'='*52}")
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
