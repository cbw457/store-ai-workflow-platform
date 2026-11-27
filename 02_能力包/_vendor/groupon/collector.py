# -*- coding: utf-8 -*-
"""
微信群自动采集器 —— 盯住微信窗口，OCR 识别新消息。

⚠️⛔⛔ **为什么走屏幕 OCR 而不是读数据库**（2026-11-23 实测定论）
------------------------------------------------------------------
微信 4.2.0.52 的本地数据库是**加密**的：
    `message_0.db` 文件头 = b'\\x11Z\\x13\\x00...'，不是 'SQLite format 3'
    → sqlite3 直接报 "file is not a database"
    → 解密需要从进程内存取密钥 → 属于逆向范畴 → 不做

微信 4.2 是**自绘界面**：
    UIA 树只有 2 个空 Pane（'Weixin' / 'MMUIRenderSubWindowHW'）
    → pywinauto / uiautomation **读不到任何消息控件**

所以唯一安全可行的路：**PrintWindow 抓窗口 → OCR 识别文字**
（实测：PrintWindow rc=1 成功，OCR 置信度 0.97-1.00，
  "群内专享价：7.49" / "截单时间：今晚9" / "取货时间：11月2" 全部识别正确）

**风控说明**：本模块只**读取**屏幕，不模拟点击、不发送消息。
读取自己的屏幕没有任何封号风险。

用法：
    python collector.py --once           # 抓一次，识别并打印
    python collector.py --watch           # 持续监控
"""
from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import os
import re
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

import win32con
import win32gui
import win32ui
from PIL import Image

# 状态目录
STATE_DIR = Path(os.environ.get("GROUPON_STATE", r"C:\Users\cbw\Desktop\智能工作台\data\groupon"))
STATE_DIR.mkdir(parents=True, exist_ok=True)
LAST_HASH_FILE = STATE_DIR / "last_ocr_hash.txt"
SEEN_FILE = STATE_DIR / "seen_messages.json"


# ═════════════════════════════════════════════════════════════════════
# 窗口抓取
# ═════════════════════════════════════════════════════════════════════
def find_wechat_window(title: str = "微信") -> int | None:
    """找到微信主窗口句柄。返回第一个可见且标题匹配的。"""
    found: list[int] = []

    def cb(h, _):
        if win32gui.IsWindowVisible(h):
            if win32gui.GetWindowText(h).strip() == title:
                found.append(h)

    win32gui.EnumWindows(cb, None)
    return found[0] if found else None


def maximize_window(hwnd: int) -> bool:
    """
    最大化微信窗口。

    ⛔⛔ **必须最大化**（2026-11-23 实测踩到）
    窗口 866px 宽时，聊天区只能显示 ~20 个字宽 →
    「整只起订，肉质细嫩，新鲜现杀」被截成「！整只起订，肉质细」，
    OCR 拿到的就是**残缺句子** → 解析出来的描述不完整 → 校验器误判。
    最大化后聊天区宽度足够，文案完整。
    """
    try:
        win32gui.ShowWindow(hwnd, win32con.SW_MAXIMIZE)
        time.sleep(0.4)
        return True
    except Exception:
        return False


def capture_window(hwnd: int, out_path: Path,
                   crop: tuple[float, float, float, float] | None = None
                   ) -> tuple[int, int]:
    """
    PrintWindow 抓取窗口内容（不受遮挡影响）。

    crop: (left, top, right, bottom) 比例裁剪，用于只取聊天区
          （微信左侧有头像栏 + 会话列表，混进 OCR 会污染消息）
    """
    l, t, r, b = win32gui.GetWindowRect(hwnd)
    w, h = r - l, b - t
    if w <= 0 or h <= 0:
        raise RuntimeError(f"窗口尺寸异常: {w}x{h}")
    hwndDC = win32gui.GetWindowDC(hwnd)
    mfcDC = win32ui.CreateDCFromHandle(hwndDC)
    saveDC = mfcDC.CreateCompatibleDC()
    bmp = win32ui.CreateBitmap()
    bmp.CreateCompatibleBitmap(mfcDC, w, h)
    saveDC.SelectObject(bmp)
    # 2 = PW_RENDERFULLCONTENT，DWM 合成下能抓到自绘内容
    rc = ctypes.windll.user32.PrintWindow(hwnd, saveDC.GetSafeHdc(), 2)
    info = bmp.GetInfo()
    bits = bmp.GetBitmapBits(True)
    img = Image.frombuffer("RGB", (info["bmWidth"], info["bmHeight"]),
                           bits, "raw", "BGRX", 0, 1)
    win32gui.DeleteObject(bmp.GetHandle())
    saveDC.DeleteDC()
    mfcDC.DeleteDC()
    win32gui.ReleaseDC(hwnd, hwndDC)
    if crop:
        cl, ct, cr, cb = crop
        img = img.crop((int(cl * w), int(ct * h), int(cr * w), int(cb * h)))
    img.save(out_path)
    return img.size


# 微信气泡绿（自己发的消息）—— 用于自动定位聊天区
BUBBLE_GREEN = ((90, 190, 90), (150, 235, 120), (60, 175, 80))


def detect_chat_area(img: Image.Image,
                     fallback: tuple[float, float, float, float] = (0.38, 0, 1, 1)
                     ) -> tuple[float, float, float, float]:
    """
    自动定位微信聊天区左边界。

    ⛔⛔⛔ **不能用绿色气泡定位**（2026-11-23 实测踩到）
    微信会话列表里**选中的那一行是整块绿色高亮**（截图里「呀呼~ 16:57」那一行）
    → 绿色像素最靠左的是会话列表，不是聊天区
    → 按绿色找边界 → 算出 0.7125（x=1226）→ **把整个聊天区切掉了**
    → 结果只读到会话列表自己的绿色块 → 完全抓错内容

    ⛔⛔ **也不能写死比例**
    窗口宽度会变：866px 宽 → 会话列表 330px；1721px 宽 → 会话列表 460px。

    ✅ **正确做法：找「会话列表右边界」**
    会话列表底色是浅灰（#EFEFEF 附近），聊天区底色是纯白（#FFFFFF）
    → 扫描列，找**从灰变白的那条竖直分界线**（在最右侧、且纵向一致性最高的）
    → 分界线 + 少量余量 = 聊天区左边界
    → 这样对方发的白色气泡（靠左）也在聊天区内，不会被切掉

    返回比例裁剪框 (left, top, right, bottom)。
    """
    try:
        img = img.convert("RGB")
        w, h = img.size
        y0, y1 = int(h * 0.10), int(h * 0.75)
        step = max(2, h // 120)

        # ⛔⛔ **不能用纵向平均色**（2026-11-23 实测踩到）
        #    会话列表里**选中的那一行是绿色高亮**（整行铺满绿色）
        #    → 纵向平均后 x=460 处的均值变成 202,223,216（绿+灰的混合）
        #    → "灰底"判定失败 → 分界线找不到 → 回退默认比例 → 切错位置
        #
        # ✅ 正确做法：**逐行扫描，每个像素位置投票**
        #    只有当**大多数行**都显示「左灰右白」时，这个 x 才是真分界线
        #    绿色高亮只占 1 行 → 投票时被稀释 → 不影响判定
        votes: dict[int, int] = {}
        total = 0
        for y in range(y0, y1, step):
            total += 1
            for x in range(2, w - 2):
                r0, g0, b0 = img.getpixel((x - 2, y))
                r1, g1, b1 = img.getpixel((x + 2, y))
                gray_left = (abs(r0 - g0) < 10 and abs(g0 - b0) < 10
                             and 218 < r0 < 244)
                white_right = (abs(r1 - g1) < 10 and abs(g1 - b1) < 10
                               and r1 >= 245)
                if gray_left and white_right:
                    votes[x] = votes.get(x, 0) + 1

        if not votes:
            return fallback
        # 需要过半的行都同意 → 才是稳定的分界线
        threshold = max(3, int(total * 0.5))
        cands = [x for x, c in votes.items() if c >= threshold]
        if not cands:
            # 放宽：取票数最高的
            best = max(votes.items(), key=lambda kv: kv[1])
            if best[1] < 3:
                return fallback
            cands = [best[0]]
        # 取最靠右的（真正的分界在所有灰白跳变里最右）
        boundary = max(cands)
        left_px = max(0, boundary - 12)
        return (left_px / w, 0.0, 1.0, 1.0)
    except Exception:
        return fallback


# ═════════════════════════════════════════════════════════════════════
# OCR
# ═════════════════════════════════════════════════════════════════════
_OCR = None


def get_ocr():
    """懒加载 RapidOCR（首次加载模型约 5-10 秒）。"""
    global _OCR
    if _OCR is None:
        from rapidocr_onnxruntime import RapidOCR
        _OCR = RapidOCR()
    return _OCR


def ocr_image(path: Path) -> list[dict]:
    """OCR 识别图片，返回 [{text, score, box}]，按阅读顺序排序。"""
    ocr = get_ocr()
    res, _ = ocr(str(path))
    if not res:
        return []
    items = []
    for box, txt, score in res:
        xs = [p[0] for p in box]
        ys = [p[1] for p in box]
        items.append({
            "text": txt.strip(),
            "score": round(float(score), 3),
            "x": min(xs), "y": min(ys),
            "x2": max(xs), "y2": max(ys),
        })
    # 阅读顺序：先按纵向分行（同一行 y 接近），行内按 x
    items.sort(key=lambda it: (round(it["y"] / 12), it["x"]))
    return items


# ═════════════════════════════════════════════════════════════════════
# 消息切分
# ═════════════════════════════════════════════════════════════════════
def group_bubbles(items: list[dict]) -> list[dict]:
    """
    把 OCR 行聚成"消息气泡"。

    思路：微信聊天区里，一条消息是一个气泡内的多行。
    用 y 间隔 + 对齐方式判断边界：
      · 相邻两行 y 间距 > 阈值 → 新气泡
      · 同一气泡内的行会连续排列
    保守策略：只把**连续密集**的行归一组，间隔大的自然分开。
    """
    if not items:
        return []
    bubbles: list[dict] = []
    cur: list[dict] = []
    prev = None
    for it in items:
        if prev is not None:
            gap = it["y"] - prev["y2"]
            # 行高差：正常换行 gap 约 0~8；气泡之间通常 >15
            if gap > 16:
                bubbles.append({"lines": cur})
                cur = []
        cur.append(it)
        prev = it
    if cur:
        bubbles.append({"lines": cur})

    out = []
    for b in bubbles:
        text = "\n".join(l["text"] for l in b["lines"])
        scores = [l["score"] for l in b["lines"]]
        out.append({
            "text": text,
            "avg_score": round(sum(scores) / len(scores), 3),
            "min_score": round(min(scores), 3),
            "x": b["lines"][0]["x"],
            "y": b["lines"][0]["y"],
            "n_lines": len(b["lines"]),
        })
    return out


# ═════════════════════════════════════════════════════════════════════
# 去重
# ═════════════════════════════════════════════════════════════════════
def load_seen() -> dict:
    if SEEN_FILE.exists():
        try:
            return json.loads(SEEN_FILE.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


def save_seen(seen: dict) -> None:
    # 只保留最近 500 条
    items = list(seen.items())[-500:]
    SEEN_FILE.write_text(json.dumps(dict(items), ensure_ascii=False, indent=2),
                         encoding="utf-8")


def message_hash(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:16]


# ═════════════════════════════════════════════════════════════════════
# 采集器
# ═════════════════════════════════════════════════════════════════════
@dataclass
class CollectorConfig:
    window_title: str = "微信"
    interval: int = 25          # 轮询间隔（秒）
    min_score: float = 0.80     # OCR 置信度门槛
    save_screens: bool = True
    outbox: Path = field(default_factory=lambda: STATE_DIR / "outbox")
    # ⛔⛔ **必须裁掉左侧会话列表**（2026-11-23 实测踩到）
    #    微信三栏：头像栏 | 会话列表 | 聊天区
    #    不裁的话 OCR 会把「公众号 / 17:09 / 文件传输助手」这些
    #    **会话列表里的摘要**混进消息气泡 → 消息内容被污染 → 解析出错
    #    实测窗口 866px 宽：会话列表占 0~330px，聊天区从 ~330px 开始
    chat_crop: tuple[float, float, float, float] = (0.38, 0.0, 1.0, 1.0)
    # 自动按绿色气泡检测聊天区（窗口宽度会变，比例写死会出错）
    auto_crop: bool = True
    # 抓取前最大化微信窗口（窄窗口会把长文案截断 → OCR 拿到残句）
    maximize: bool = True


class WechatCollector:
    def __init__(self, cfg: CollectorConfig | None = None):
        self.cfg = cfg or CollectorConfig()
        self.cfg.outbox.mkdir(parents=True, exist_ok=True)
        self.seen = load_seen()

    def grab(self) -> tuple[list[dict], Path | None]:
        """抓一次窗口，OCR， 返回 (消息气泡列表, 截图路径)。"""
        hwnd = find_wechat_window(self.cfg.window_title)
        if not hwnd:
            raise RuntimeError("找不到微信窗口 —— 请确认微信已启动")
        if self.cfg.maximize:
            maximize_window(hwnd)
        shot = STATE_DIR / f"shot_{int(time.time())}.png"

        # 先抓全图 → 自动检测聊天区 → 再裁剪重抓
        tmp = STATE_DIR / f"_raw_{int(time.time())}.png"
        capture_window(hwnd, tmp)
        from PIL import Image as _I
        raw = _I.open(tmp)
        crop = detect_chat_area(raw) if self.cfg.auto_crop else self.cfg.chat_crop
        raw.close()
        try:
            tmp.unlink()
        except OSError:
            pass

        capture_window(hwnd, shot, crop=crop)
        items = ocr_image(shot)
        items = [i for i in items if i["score"] >= self.cfg.min_score]
        bubbles = group_bubbles(items)
        if not self.cfg.save_screens:
            try:
                shot.unlink()
                shot = None
            except OSError:
                pass
        return bubbles, shot

    def poll_once(self) -> list[dict]:
        """抓一次，返回**新消息**（已去重）。"""
        bubbles, shot = self.grab()
        new = []
        for b in bubbles:
            h = message_hash(b["text"])
            if h in self.seen:
                continue
            self.seen[h] = {
                "ts": datetime.now().isoformat(timespec="seconds"),
                "text": b["text"],
                "score": b["avg_score"],
            }
            new.append({**b, "hash": h})
        if new:
            save_seen(self.seen)
        return new

    def watch(self, on_new=None, duration: int = 0) -> None:
        """持续监控。duration=0 表示无限。"""
        print(f"[collector] 开始监控微信群，间隔 {self.cfg.interval}s"
              f"（Ctrl+C 停止）")
        deadline = time.time() + duration if duration else 0
        while True:
            try:
                new = self.poll_once()
                for b in new:
                    sc = b.get("score", b.get("avg_score", 0.0))
                    print(f"\n🆕 [{sc:.2f}] {b['text']}")
                    if on_new:
                        on_new(b)
            except Exception as e:
                print(f"[collector] 本轮出错: {type(e).__name__}: {e}")
            if deadline and time.time() > deadline:
                break
            time.sleep(self.cfg.interval)


# ═════════════════════════════════════════════════════════════════════
# CLI
# ═════════════════════════════════════════════════════════════════════
def main():
    ap = argparse.ArgumentParser(description="微信群 OCR 采集器")
    ap.add_argument("--once", action="store_true", help="只抓一次")
    ap.add_argument("--watch", action="store_true", help="持续监控")
    ap.add_argument("--interval", type=int, default=25, help="轮询间隔秒")
    ap.add_argument("--title", default="微信", help="窗口标题")
    ap.add_argument("--dump", action="store_true", help="打印所有 OCR 行")
    args = ap.parse_args()

    cfg = CollectorConfig(window_title=args.title, interval=args.interval)
    c = WechatCollector(cfg)

    if args.dump:
        bubbles, shot = c.grab()
        print(f"截图: {shot}")
        for b in bubbles:
            print(f"\n--- 气泡 (score={b['avg_score']:.2f}, "
                  f"lines={b['n_lines']}, x={b['x']:.0f}) ---")
            print(b["text"])
        return

    if args.watch:
        c.watch()
        return

    # 默认：抓一次，打印新消息
    try:
        new = c.poll_once()
    except Exception as e:
        print(f"❌ 采集失败: {type(e).__name__}: {e}")
        return
    if not new:
        print("（没有新消息）")
    for b in new:
        # ⛔ key 是 avg_score 不是 score（2026-11-23 实测踩到）
        #    poll_one 返回的 dict 里是 avg_score → 用 b['score'] 直接 KeyError
        sc = b.get("score", b.get("avg_score", 0.0))
        print(f"\n🆕 [{sc:.2f}] {b['text']}")


if __name__ == "__main__":
    main()
