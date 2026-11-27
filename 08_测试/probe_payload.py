import zipfile
import os
import shutil
from pathlib import Path

PAYLOAD = Path(r"C:\Users\cbw\Desktop\社群AI智能体平台\_打包\_payload.zip")
NAME = "社群AI助手"
EXE_NAME = NAME + ".exe"

z = zipfile.ZipFile(PAYLOAD)
names = z.namelist()

print("installer_ui._install 期望路径 : payload /", NAME, "/", EXE_NAME)
print("payload 里是否存在该路径      :", (NAME + "/" + EXE_NAME) in names)
print("payload 里 exe 的实际路径      :", [n for n in names if n.endswith(EXE_NAME)])

extract = Path(os.environ.get("TEMP", "/tmp")) / "_sgai_probe"
if extract.exists():
    shutil.rmtree(extract, ignore_errors=True)
z.extractall(extract)

print()
print("释放后 payload/" + NAME + " 是目录吗     :", (extract / NAME).is_dir())
print("释放后 payload/" + EXE_NAME + " 存在吗    :", (extract / EXE_NAME).exists())

if not (extract / NAME / EXE_NAME).exists():
    print()
    print(">>> BUG 确认：installer_ui 会弹「安装包内容不完整，请重新下载。」然后 return")
    print(">>> 即：商家双击安装包 → 向导弹出 → 点『开始安装』→ 直接报错，装不上")
else:
    print()
    print(">>> 路径匹配，安装正常")

shutil.rmtree(extract, ignore_errors=True)
