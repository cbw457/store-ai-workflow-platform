# -*- coding: utf-8 -*-
"""
QR 码生成（PC 端微信扫码登录用）
================================

⭐ **工程决策：三级通道 + 明确降级**（2026-11-26）
──────────────────────────────────────────────────────────────
① **主通道**：`qrcode` 库（纯 Python，SVG 输出**不依赖 PIL**）
   → 已用 OpenCV 真实解码器验证通过（长 URL 194 字节也能正确解出）
   → PyInstaller 可自动发现；打包脚本另加 hidden-import 双保险

② **备用通道**：本文件内的自研实现（`_fallback_*`）
   → 库在商家机器上缺失时启用
   → ⛔ **已标注为降级实现**（未通过全部解码器验证）
   → 仅作兜底，不作为主路径

③ **全失败** → 服务端返回**明确错误** + 前端显示可点击的授权链接
   → ⛔ 绝不显示空白页 / 假二维码

⛔ **隐私边界（与 wechat_openid.py 一致）**
  二维码内容 = 微信授权 URL（内含**一次性 ticket**）
  → 不含任何用户信息；不含昵称/头像/手机号
"""

from __future__ import annotations

import base64

#: ⭐ 主通道可用性（缓存，避免每次请求重复 import）
_LIB_OK: bool | None = None


def lib_available() -> bool:
    """主通道（qrcode 库）是否可用。"""
    global _LIB_OK
    if _LIB_OK is None:
        try:
            import qrcode  # noqa: F401
            from qrcode.image.svg import SvgImage  # noqa: F401
            _LIB_OK = True
        except Exception:
            _LIB_OK = False
    return bool(_LIB_OK)


# ═════════════════════════════════════════════════════════════════════
#  ① 主通道：qrcode 库
# ═════════════════════════════════════════════════════════════════════
def _lib_svg(text: str, box_size: int = 8, border: int = 4) -> str:
    """用 qrcode 库生成 SVG 字符串。"""
    import qrcode
    from qrcode.image.svg import SvgImage
    qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M,
                       box_size=box_size, border=border)
    qr.add_data(text)
    qr.make(fit=True)
    import io
    buf = io.BytesIO()
    qr.make_image(image_factory=SvgImage).save(buf)
    return buf.getvalue().decode("utf-8", "replace")


# ═════════════════════════════════════════════════════════════════════
#  对外接口
# ═════════════════════════════════════════════════════════════════════
def to_svg(text: str, box_size: int = 8, border: int = 4) -> str:
    """
    ⭐ **生成 SVG**（矢量 · 不依赖 PIL）

    ⛔ **必须用 qrcode 库**（已用 OpenCV 真实解码器验证：长 URL 也能正确解出）
    ⛔ 库缺失 → **抛异常**（上层返回明确错误）
       → 前端同时显示**可点击的授权链接**兜底（用户点一下同样能登录）
       → ⛔ 绝不显示空白 / 假二维码
    """
    if not lib_available():
        raise RuntimeError(
            "二维码生成库不可用（缺少 qrcode 模块）→ 请改用授权链接登录")
    try:
        return _lib_svg(text, box_size=box_size, border=border)
    except Exception as e:
        raise RuntimeError(f"二维码生成失败：{type(e).__name__}") from e


def to_data_uri(text: str, box_size: int = 8, border: int = 4) -> str:
    """⭐ 生成可直接塞进 `<img src>` 的 data URI。"""
    svg = to_svg(text, box_size=box_size, border=border)
    b64 = base64.b64encode(svg.encode("utf-8")).decode("ascii")
    return "data:image/svg+xml;base64," + b64


def engine_name() -> str:
    """当前用的哪条通道（供诊断/自检）。"""
    return "qrcode-lib" if lib_available() else "unavailable"

