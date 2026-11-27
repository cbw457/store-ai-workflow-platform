# -*- coding: utf-8 -*-
"""
离线授权（License）签发与校验
================================

⭐ 为什么需要这个（地推场景的硬需求）
────────────────────────────────
商家装的是**本地 exe**，不联网。
→ 「付费了自动开通」这条路走不通（除非做在线账号体系）
→ 所以必须支持：**平台方签一张授权卡 → 商家导入 → 本地离线验签 → 解锁付费能力**

⛔ **三条安全铁律**
────────────────────────────────
① **私钥只在平台方**，永远不进商家机器、永远不进源码包、永远不进安装包
   → 本文件只持有**公钥**；签发工具（签发私钥版）单独存放在平台方的环境里
② **机器绑定**：一张卡只能在一台机器上用（防转卖）
   → 绑定用**机器指纹**（主板 UUID + 磁盘序列号 的哈希）
   → 商家重装系统/换硬盘后指纹会变 → 提供「换机解绑」流程
③ **过期只降级不锁死**：授权过期 → 自动回到免费版 → 商家还能继续用基础功能
   → 不会因为忘续费就打不开软件

⚠️ **这不是 DRM 的军备竞赛**
   本地 exe 一定有被破解的可能（Python 打包 ≠ 强保护）。
   我们的目标是「**让正常商家老实付费**」，不是防技术型用户。
   → 所以选择**简单 + 抗误用**的方案，而不是复杂 + 易误伤。
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import platform
import subprocess
import time
from pathlib import Path

try:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    from cryptography.exceptions import InvalidSignature
    _CRYPTO_OK = True
except Exception:                                     # pragma: no cover
    _CRYPTO_OK = False

DATA_DIR = Path(os.environ.get("APPDATA", str(Path.home()))) / "SocialGroupAI"

# ⛔⛔⛔ **公钥（不是私钥！）**
#    这是平台方的 Ed25519 公钥（Base64 原始 32 字节）。
#    私钥由平台方单独保管，**不进入任何交付物**。
#    ⛔ 换密钥时：重新生成私钥 → 把新公钥填到这里 → 旧卡作废。
#
# ⭐ **2026-11-24 调研修正（对齐 Dify 多公钥机制）**
#    Dify 的 `VerifyPluginWithPublicKeys` 支持**多公钥列表**
#    （官方公钥 + 用户自定义公钥路径），任一验过即通过
#    → 第三方开发者插件可自带公钥被信任
#    → 我们的实现同样支持多公钥：
#      ① 下面这个「平台方主公钥」
#      ② %APPDATA%\SocialGroupAI\extra_keys.json 里的额外公钥
#      ③ 平台目录下 licenses/ 里的 *.pub 文件
PUBLIC_KEY_B64 = (
    "Ze0NlW19PbrOQgrDPCv4c0dTpVjKlV3piu0GHeX1Cso="
)


def _load_public_keys() -> list[str]:
    """
    收集所有可用的公钥（Base64 原始 32 字节）。

    ⭐ **多公钥 = 密钥轮换不需要作废旧卡**
       换密钥时把新公钥加进 extra_keys.json → 旧卡仍能验
       （调研结论：Dify 的多公钥列表机制）

    ⚠️ **主公钥是占位值时，验签必然失败**
       → 这是**故意的**：没配置真公钥前，任何伪造的卡都进不来
       → 但**必须给出明确报错**（否则排查时一头雾水）
    """
    keys: list[str] = []
    if PUBLIC_KEY_B64:
        keys.append(PUBLIC_KEY_B64.strip())
    # 额外公钥
    try:
        extra = Path(os.environ.get("APPDATA", str(Path.home()))) / \
            "SocialGroupAI" / "extra_keys.json"
        if extra.exists():
            data = json.loads(extra.read_text(encoding="utf-8"))
            for k in (data.get("keys") or []):
                if k and k not in keys:
                    keys.append(k.strip())
    except Exception:
        pass
    # licenses/*.pub
    try:
        ldir = Path(__file__).resolve().parent.parent / "licenses"
        if ldir.is_dir():
            for f in sorted(ldir.glob("*.pub")):
                k = f.read_text(encoding="utf-8").strip()
                if k and k not in keys:
                    keys.append(k)
    except Exception:
        pass
    return keys


# ═════════════════════════════════════════════════════════════════════
#  机器指纹
# ═════════════════════════════════════════════════════════════════════
def machine_fingerprint() -> str:
    """
    生成机器指纹（SHA-256 前 16 hex）。

    ⛔ **不要用 MAC 地址**（会变、会撞、隐私敏感）
       用：主板 UUID（Windows: MachineGuid 读不到时的兜底）
         + 首个物理磁盘的序列号
         + 主机名
    → 换主板/换硬盘会变；重装系统（不换硬件）**不会变**（这正是我们要的）
    """
    parts: list[str] = []
    # ① Windows MachineGuid（注册表，重装系统后会变 → 不理想，仅作辅）
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            r"SOFTWARE\Microsoft\Cryptography") as k:
            parts.append(str(winreg.QueryValueEx(k, "MachineGuid")[0]))
    except Exception:
        pass
    # ② 物理磁盘序列号（PowerShell）
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "(Get-CimInstance Win32_DiskDrive | "
             "Where-Object {$_.SerialNumber} | "
             "Select-Object -First 1).SerialNumber"],
            capture_output=True, text=True, timeout=12)
        s = (out.stdout or "").strip()
        if s:
            parts.append(s)
    except Exception:
        pass
    # ③ 主板序列号
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "(Get-CimInstance Win32_BaseBoard).SerialNumber"],
            capture_output=True, text=True, timeout=12)
        s = (out.stdout or "").strip()
        if s:
            parts.append(s)
    except Exception:
        pass
    # ④ 兜底：主机名 + 用户名
    parts.append(platform.node())
    if not parts:
        parts.append(str(os.getpid()))
    raw = "|".join(parts)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


# ═════════════════════════════════════════════════════════════════════
#  授权卡格式
# ═════════════════════════════════════════════════════════════════════
# {
#   "v": 1,
#   "tenant": "shop_0001",
#   "shop_name": "老张家水果",
#   "plan": "pro",
#   "issued_at": 1732500000,
#   "expires_at": 1735092000,        # None = 永久
#   "fp": "a1b2c3d4e5f6a7b8",         # 机器指纹（空 = 不绑定）
#   "seats": 1,
#   "features": ["feat.*"],            # 附加权益（覆盖档位默认）
#   "note": "渠道商代开"
# }
#
# 签名：对上面去掉 "sig" 的 JSON 做 canonical 序列化 → Ed25519 签名 → Base64


def _canonical(payload: dict) -> bytes:
    """稳定序列化（排序键、无空格）→ 保证签验一致。"""
    clean = {k: v for k, v in payload.items() if k != "sig"}
    return json.dumps(clean, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False).encode("utf-8")


def verify_license(token: str) -> tuple[bool, dict, str]:
    """
    校验授权卡。

    返回 (是否有效, 载荷, 原因)
    """
    if not _CRYPTO_OK:
        return False, {}, "cryptography 未安装，无法验签"
    token = (token or "").strip()
    if not token:
        return False, {}, "授权码为空"
    # 允许带 BEGIN/END 包裹
    if "BEGIN" in token:
        token = token.split("-----")[-2] if "-----" in token else token
    try:
        raw = base64.b64decode(token)
    except Exception:
        return False, {}, "授权码不是合法 Base64"

    if len(raw) < 80:
        return False, {}, "授权码长度异常"
    # 约定：前 4 字节是载荷 JSON 长度
    import struct
    (n,) = struct.unpack(">I", raw[:4])
    if n + 4 + 64 != len(raw):
        return False, {}, "授权码结构不完整"
    payload_bytes = raw[4:4 + n]
    sig = raw[4 + n:]
    try:
        payload = json.loads(payload_bytes.decode("utf-8"))
    except Exception:
        return False, {}, "授权码内容解析失败"

    # ⛔⛔⛔ **必须逐个公钥尝试，并报出真因**（2026-11-24 实测踩到）
    #    原来只用一个内嵌公钥，且异常被笼统报成「验签异常：Error」
    #    → 占位公钥 + 真私钥签的卡 → 报「Error」→ 排查时完全无从下手
    #    → 表现：**所有真实授权卡都激活不了**，但错误信息毫无线索
    keys = _load_public_keys()
    if not keys:
        return False, payload, "平台未配置公钥，无法验签（联系平台方）"

    last_err = ""
    signed_ok = False
    for kb64 in keys:
        try:
            pub = Ed25519PublicKey.from_public_bytes(base64.b64decode(kb64))
        except Exception as e:
            last_err = f"公钥格式错误：{e}"
            continue
        try:
            pub.verify(sig, _canonical(payload))
            signed_ok = True
            break
        except InvalidSignature:
            last_err = "签名不匹配"
            continue
        except Exception as e:
            last_err = f"{type(e).__name__}: {e}"
            continue

    # ⛔⛔⛔ **签名通过 ≠ 授权有效**（2026-11-24 实测踩到）
    #    原来在循环里 `return True` → **直接跳过了过期检查和机器绑定检查**
    #    → 过期卡能激活、别的机器的卡也能激活
    #    → 这是「授权形同虚设」的最严重形态
    #    ✅ 正确：签名只负责「这卡是不是我们签的」，
    #             过期和机器绑定是**独立的第二道关**，必须各自检查
    if not signed_ok:
        return False, payload, (f"签名无效（授权码被修改或不是本平台签发）"
                                if last_err == "签名不匹配"
                                else f"验签失败：{last_err}")

    # ── 时间检查（独立于签名）──
    exp = payload.get("expires_at")
    if exp:
        try:
            if time.time() > float(exp):
                return False, payload, "授权已过期"
        except (TypeError, ValueError):
            return False, payload, "授权过期时间字段异常"

    # ── 机器绑定检查（独立于签名）──
    fp = payload.get("fp")
    if fp:
        cur = machine_fingerprint()
        if cur != fp:
            return False, payload, (f"授权绑定的是另一台机器"
                                    f"（当前 {cur}，授权 {fp}）")

    return True, payload, "有效"

    # （时间检查与机器绑定检查已并入上面的签名流程之后）


def make_license(private_key_b64: str, tenant: str, plan: str,
                 expires_at: float | None, fp: str = "",
                 shop_name: str = "", features: list[str] | None = None,
                 seats: int = 1, note: str = "") -> str:
    """
    签发授权卡（**仅供平台方使用**）。

    ⛔⛔⛔ 私钥只应在平台方环境调用本函数
       → 生成的 `签发工具.py` 不进任何交付包
    """
    import struct
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    payload = {
        "v": 1, "tenant": tenant, "plan": plan,
        "issued_at": int(time.time()),
        "expires_at": int(expires_at) if expires_at else None,
        "fp": fp, "seats": seats,
        "shop_name": shop_name,
        "features": features or [],
        "note": note,
    }
    data = _canonical(payload)
    key = Ed25519PrivateKey.from_private_bytes(
        base64.b64decode(private_key_b64))
    sig = key.sign(data)
    out = struct.pack(">I", len(data)) + data + sig
    return base64.b64encode(out).decode("ascii")


def keygen() -> tuple[str, str]:
    """生成一对密钥（返回 base64 私钥, base64 公钥）。**仅平台方调用**。"""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives.serialization import (
        Encoding, PublicFormat, PrivateFormat, NoEncryption)
    k = Ed25519PrivateKey.generate()
    priv = k.private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption())
    pub = k.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    return base64.b64encode(priv).decode(), base64.b64encode(pub).decode()


def format_card(token: str) -> str:
    """包装成便于复制粘贴的分段格式。"""
    lines = [token[i:i + 56] for i in range(0, len(token), 56)]
    return "SGAI-LICENSE-v1\n" + "\n".join(lines)


def parse_card(text: str) -> str:
    """从带包装的文本里提取 token。"""
    text = (text or "").strip()
    if "SGAI-LICENSE" in text:
        text = text.split("\n", 1)[-1]
    return "".join(text.split())


if __name__ == "__main__":
    print("机器指纹:", machine_fingerprint())
    ok, payload, reason = verify_license("")
    print("空卡校验:", ok, reason)
