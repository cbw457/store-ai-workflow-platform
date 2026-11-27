# -*- coding: utf-8 -*-
"""
一键发送辅助 —— 生成好的文案进剪贴板，人工确认后点一下发送。

⚠️⛔⛔ **为什么不做成全自动发送**（2026-11-23 定论）
------------------------------------------------------------------
腾讯 2026-Q2 封号行动干掉了所有第三方个人号 bot 框架：
  · Gewechat —— 仓库归档，README 写明"项目已停止维护"
  · WeChatFerry/wcferry —— 2026-07 归档
  · ntchat —— 仓库 404
  · itChat/wxpy —— Web 协议 2023 就封了
而且官方 iLink 通道**在普通微信群里收不到群消息**（bot 身份限制）。

风险不对称：
  · 全自动发 → 群发/自动@全体 = 极高封号风险
  · 一键发   → 人工点一下 = 零风险，且保留了"我看一眼再发"的质量把关

⚠️ **风控分级参考**（wechat-use skill 明示）：
  群发 / 营销 / 自动@all = 极高封号风险；
  单条手动发送 = 正常用户行为。

所以本模块只做三件事：
  1. 生成文案 → 放剪贴板
  2. 显示预览 → 人工确认
  3. 人工点发送
"""
from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")


def copy_to_clipboard(text: str) -> bool:
    """把文本放进系统剪贴板（用 clip.exe，Windows 原生，最稳）。"""
    try:
        proc = subprocess.run(["clip"], input=text.encode("utf-16-le"),
                              capture_output=True, timeout=10)
        return proc.returncode == 0
    except Exception:
        pass
    # 退路：pywin32
    try:
        import win32clipboard
        win32clipboard.OpenClipboard()
        win32clipboard.EmptyClipboard()
        win32clipboard.SetClipboardText(text, win32clipboard.CF_UNICODETEXT)
        win32clipboard.CloseClipboard()
        return True
    except Exception as e:
        print(f"[clipboard] 失败: {e}")
        return False


def read_clipboard() -> str:
    try:
        import win32clipboard
        win32clipboard.OpenClipboard()
        try:
            return win32clipboard.GetClipboardData(win32clipboard.CF_UNICODETEXT)
        finally:
            win32clipboard.CloseClipboard()
    except Exception:
        return ""


def clipboard_matches(text: str) -> bool:
    """
    校验剪贴板内容是否与原文一致（忽略换行符差异）。

    ⚠️⛔ **Windows 剪贴板会把 \\n 转成 \\r\\n**（2026-11-23 实测）
    实测：复制 "a\\nb" → 回读得到 "a\\r\\nb" → 直接 `==` 比对**失败**
    → 如果拿回读结果做校验，会误报"复制失败" → 用户以为没复制成功 → 重试
    → 修法：归一化换行符后再比
    """
    got = read_clipboard()
    if not got:
        return False
    norm = lambda s: s.replace("\r\n", "\n").replace("\r", "\n")
    return norm(got) == norm(text)


def send_to_wechat_via_paste() -> bool:
    """
    把剪贴板内容粘贴到微信输入框（**不自动按发送**）。

    ⚠️ 这一步是可选的辅助，且需要微信窗口处于前台。
    这里只做"粘贴"，发送键由人按 —— 保留最后一道人工确认。
    """
    try:
        import win32gui
        import win32con

        hwnd = None
        found = []

        def cb(h, _):
            if win32gui.IsWindowVisible(h):
                if win32gui.GetWindowText(h).strip() == "微信":
                    found.append(h)
        win32gui.EnumWindows(cb, None)
        if not found:
            return False
        hwnd = found[0]
        win32gui.SetForegroundWindow(hwnd)
        time.sleep(0.4)
        # Ctrl+V
        import ctypes
        VK_CONTROL = 0x11
        VK_V = 0x56
        ctypes.windll.user32.keybd_event(VK_CONTROL, 0, 0, 0)
        ctypes.windll.user32.keybd_event(VK_V, 0, 0, 0)
        ctypes.windll.user32.keybd_event(VK_V, 0, 2, 0)
        ctypes.windll.user32.keybd_event(VK_CONTROL, 0, 2, 0)
        return True
    except Exception as e:
        print(f"[paste] 失败: {e}")
        return False


def preview_and_confirm(text: str, title: str = "团购文案") -> bool:
    """把文案存盘 + 显示预览，询问是否复制到剪贴板。"""
    out = Path(r"C:\Users\cbw\Desktop\智能工作台\data\groupon") / "待发送文案.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(f"# {title}\n\n{text}\n", encoding="utf-8")
    print("=" * 60)
    print(text)
    print("=" * 60)
    print(f"已存到：{out}")
    ok = copy_to_clipboard(text)
    if ok and not clipboard_matches(text):
        # 复制动作成功但回读不一致 → 提示但不当失败
        print("⚠️ 已复制，但回读内容与原文不完全一致（可能是换行符差异）")
        ok = True
    print("✅ 已复制到剪贴板 —— 到微信输入框 Ctrl+V，**检查无误后**再点发送"
          if ok else "⚠️ 复制失败，请手动从上面的文件里复制")
    return ok


if __name__ == "__main__":
    sample = """🌈佳佳鲜今日超值开团✨
——————————
1️⃣💢【纯肉扇子骨】
⚠️两片起订
💰群内专享价：7.49 元/斤
肉量厚实，适合红烧、卤制、烤扇子骨"""
    preview_and_confirm(sample)
