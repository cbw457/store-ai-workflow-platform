# -*- coding: utf-8 -*-
"""
交付包分发（下载链接服务 + 离线介质登记）
============================================

⭐ 对应《需求基线》四、4：
  "分发主通道：下载链接；兜底方案：离线移动介质；
   局域网共享不作为标准通道"

⭐ **设计**
  · **下载链接服务**：把交付包放到一个可分发的目录，
    生成带**过期时间 + 令牌**的下载链接
  · **令牌**：HMAC 派生（过期时间 + 目标客户）→ **链接不可猜测**
  · **离线介质登记**：走中控的 `mc_delivery_log`（已就绪），本模块提供登记入口
  · ⛔ **局域网共享明确不支持**（需求排除）

⛔ **安全边界**
  · 令牌错误 → 403（fail-closed）
  · 令牌过期 → 410（明确区分"无效"和"过期"）
  · 交付包**必须先过 verify_package**（6 项校验）才允许生成链接
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

#: ⭐ **分发根目录**（放交付包的地方）
DIST_DIR = ROOT / "07_知识库" / "_delivery"

#: ⭐ **链接默认有效期**（秒）—— 默认 7 天
DEFAULT_TTL = 7 * 86400

#: ⭐ **令牌密钥**
#:   优先环境变量 `MC_DELIVERY_KEY` → 否则随机生成并落盘
_KEY: str | None = None


def _key() -> str:
    global _KEY
    if _KEY:
        return _KEY
    k = os.environ.get("MC_DELIVERY_KEY") or ""
    if not k:
        f = ROOT / "07_知识库" / "mission_control.key"
        if f.exists():
            try:
                k = f.read_text(encoding="utf-8").strip()
            except Exception:
                k = ""
    if not k:
        k = secrets.token_hex(24)
        try:
            f = ROOT / "07_知识库" / "delivery.key"
            if not f.exists():
                f.write_text(k, encoding="utf-8")
        except Exception:
            pass
    _KEY = k
    return k


def dist_dir() -> Path:
    DIST_DIR.mkdir(parents=True, exist_ok=True)
    return DIST_DIR


# ═════════════════════════════════════════════════════════════════════
#  令牌
# ═════════════════════════════════════════════════════════════════════
def make_token(package: str, target: str = "", expires_at: float = 0,
              ttl: int = DEFAULT_TTL) -> str:
    """
    ⭐ **生成下载令牌**

    格式：`{expires}.{target_b64url}.{hmac16}`
    → 不可猜测（HMAC）+ 自带过期时间

    ⛔⛔⛔ **目标客户必须 base64url 编码**（2026-11-25 实测踩到）
      目标客户是中文（"客户HTTP"）→ 直接塞进 URL
        → urllib/curl **ASCII 编码报错**（`'ascii' codec can't encode`）
        → 链接根本发不出去
      → base64url 后全是 ASCII → 任何客户端都能用
      → 解码回来还是原文（不丢信息）
    """
    exp = int(expires_at or (time.time() + ttl))
    # ⛔ base64url（无 padding，无 + / =）→ URL 安全
    t_b64 = base64.urlsafe_b64encode(
        str(target or "").encode("utf-8")).decode("ascii").rstrip("=")
    msg = f"{exp}|{package}|{target}".encode("utf-8")
    sig = hmac.new(_key().encode("utf-8"), msg, hashlib.sha256).hexdigest()[:16]
    return f"{exp}.{t_b64}.{sig}"


def check_token(token: str, package: str = "") -> dict:
    """
    ⭐ **校验下载令牌**

    返回：`{"ok": True, "target": ..., "expires_at": ...}`
       或  `{"ok": False, "reason": "invalid"/"expired"/"mismatch"}`
    ⛔ **常量时间比较**（防时序攻击）
    """
    if not token or "." not in token:
        return {"ok": False, "reason": "invalid"}
    parts = token.split(".", 2)
    if len(parts) != 3:
        return {"ok": False, "reason": "invalid"}
    try:
        exp = int(parts[0])
    except Exception:
        return {"ok": False, "reason": "invalid"}
    t_b64 = parts[1]
    sig = parts[2]
    # ⛔ 解码目标客户（base64url → 原文）
    try:
        pad = "=" * (-len(t_b64) % 4)
        target = base64.urlsafe_b64decode(t_b64 + pad).decode("utf-8")
    except Exception:
        return {"ok": False, "reason": "invalid"}

    msg = f"{exp}|{package}|{target}".encode("utf-8")
    want = hmac.new(_key().encode("utf-8"), msg,
                    hashlib.sha256).hexdigest()[:16]
    if not hmac.compare_digest(sig, want):
        return {"ok": False, "reason": "invalid"}

    if exp < time.time():
        return {"ok": False, "reason": "expired", "expires_at": exp}
    return {"ok": True, "target": target, "expires_at": exp}


# ═════════════════════════════════════════════════════════════════════
#  交付包
# ═════════════════════════════════════════════════════════════════════
def publish(package_zip: Path, target: str = "", ttl: int = DEFAULT_TTL,
            note: str = "") -> dict:
    """
    ⭐ **发布交付包并生成下载链接**

    ⛔ **必须先过 verify_package**（6 项校验）→ 不合格的包不给链接
    ⛔ 包复制到分发目录（不移动原件）
    """
    src = Path(package_zip)
    if not src.exists():
        return {"ok": False, "error": f"交付包不存在：{src}"}

    # ⛔ 校验（6 项）
    # ⛔⛔⛔ **2026-11-25 实测踩到**：
    #   `verify_package` 是 **VersionSync 的方法**，**不是模块级函数**
    #   → `from version_sync import verify_package` → ImportError
    #   → 被 except 吞掉 → 返回"校验异常" → **交付包永远发不出去**
    #   → 而 fail-closed 生效（拒绝是对的）→ 表现为"功能不通但没报错"
    try:
        from version_sync import get_version_sync
        v = get_version_sync().verify_package(src)
        if not v.get("ok"):
            return {"ok": False, "error": "交付包校验未通过，拒绝发布",
                    "verify": v}
    except Exception as e:
        return {"ok": False,
                "error": f"交付包校验异常，拒绝发布（fail-closed）：{e}"}

    dst_dir = dist_dir()
    dst = dst_dir / src.name
    if dst.exists():
        dst = dst_dir / f"{src.stem}_{int(time.time())}.zip"
    try:
        import shutil
        shutil.copy2(src, dst)
    except Exception as e:
        return {"ok": False, "error": f"复制失败：{e}"}

    size = dst.stat().st_size
    digest = hashlib.sha256(dst.read_bytes()).hexdigest()
    token = make_token(dst.name, target=target, ttl=ttl)

    meta = {
        "package": dst.name,
        "target": target,
        "created_at": time.time(),
        "expires_at": time.time() + ttl,
        "size": size,
        "sha256": digest,
        "note": note,
        "token": token,
    }
    try:
        (dst_dir / f"{dst.stem}.meta.json").write_text(
            json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass

    return {
        "ok": True,
        "package": dst.name,
        "path": str(dst),
        "size": size,
        "sha256": digest,
        "token": token,
        "expires_at": meta["expires_at"],
        "expires_at_str": time.strftime("%Y-%m-%d %H:%M",
                                        time.localtime(meta["expires_at"])),
        "download_path": f"/download/{dst.name}",
        "note": note,
    }


def list_packages() -> list[dict]:
    """⭐ 已发布的交付包。"""
    d = dist_dir()
    out = []
    for f in sorted(d.glob("*.meta.json")):
        try:
            m = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        m.pop("token", None)      # ⛔ 列表不返回令牌
        out.append(m)
    return out


def revoke(package: str) -> dict:
    """⭐ 撤销交付包（删除文件 + 令牌失效）。"""
    d = dist_dir()
    f = d / package
    if not f.exists():
        return {"ok": False, "error": f"交付包不存在：{package}"}
    try:
        f.unlink()
    except Exception as e:
        return {"ok": False, "error": str(e)}
    mf = d / f"{Path(package).stem}.meta.json"
    if mf.exists():
        mf.unlink()
    return {"ok": True}


# ═════════════════════════════════════════════════════════════════════
#  离线介质登记（兜底通道）
# ═════════════════════════════════════════════════════════════════════
def register_media(package: str, target: str = "", note: str = "",
                    operator: str = "platform") -> dict:
    """
    ⭐ **离线介质交付登记**（兜底方案）

    ⛔ 走中控的 `mc_delivery_log` → 审计留痕
    """
    try:
        from mission_control import get_mission_control
        mc = get_mission_control()
        r = mc.log_delivery("media", target=target, package=package,
                            note=note, operator=operator)
        if not r.get("ok"):
            return r
        return {"ok": True, "channel": "media", "package": package,
                "target": target, "note": note}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def register_link(package: str, target: str = "", note: str = "",
                  operator: str = "platform") -> dict:
    """⭐ 下载链接通道交付登记（主通道）。"""
    try:
        from mission_control import get_mission_control
        mc = get_mission_control()
        r = mc.log_delivery("link", target=target, package=package,
                            note=note, operator=operator)
        if not r.get("ok"):
            return r
        return {"ok": True, "channel": "link", "package": package,
                "target": target, "note": note}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}
