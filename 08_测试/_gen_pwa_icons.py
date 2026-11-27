"""生成 PWA 图标（与主色 #c0392b 一致）"""
from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parent.parent / "06_中控面板"
ACCENT = (192, 57, 43)      # #c0392b
FG = (255, 255, 255)


def make(size: int, maskable: bool = False) -> Image.Image:
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    # 圆角方块底
    r = int(size * (0.5 if maskable else 0.22))
    d.rounded_rectangle([0, 0, size - 1, size - 1], radius=r, fill=ACCENT)
    # 内部"菱形 + 中心"标记（与 logo 一致）
    cx, cy = size / 2, size / 2
    s = size * 0.26
    d.polygon([(cx, cy - s), (cx + s, cy), (cx, cy + s), (cx - s, cy)],
              fill=FG)
    inner = s * 0.42
    d.polygon([(cx, cy - inner), (cx + inner, cy),
               (cx, cy + inner), (cx - inner, cy)], fill=ACCENT)
    return img


for sz, mask in ((192, False), (512, False), (512, True)):
    name = ("pwa-icon-maskable-512.png" if mask
            else f"pwa-icon-{sz}.png")
    p = OUT / name
    make(sz, mask).save(p)
    print(f"  {name}  {p.stat().st_size} bytes")
print("✅ PWA 图标已生成")
