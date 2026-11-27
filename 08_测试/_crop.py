from PIL import Image
p = r"C:\Users\cbw\Desktop\社群AI智能体平台\08_测试\_ui_shots\ui_packs2.png"
im = Image.open(p)
w, h = im.size
print("size", w, h)
im.crop((0, int(h * 0.40), w, h)).save(p.replace(".png", "_bottom.png"))
print("cropped")
