import base64, json, pathlib, urllib.request, sys
p = list(pathlib.Path(r'C:\Users\cbw\Desktop\智能工作台\data\groupon\web_images').glob('*苹果*.jpg'))[0]
b64 = base64.b64encode(p.read_bytes()).decode()
body = {"tenant":"demo","inputs":{
  "photos":[f"data:image/jpeg;base64,{b64}"],
  "product":"红富士苹果","price":"29.9","unit":"元/箱","brand":"佳佳鲜",
  "deadline":"今晚 9 点","pickup":"小区自提点",
  "trust":"山东烟台栖霞直发,坏果包赔","origin":"山东烟台栖霞",
  "grade":"果径 80-85","variant_count":3,"bg_style":"clean_table"}}
req = urllib.request.Request("http://127.0.0.1:8945/api/agents/groupon/run",
  data=json.dumps(body).encode(), headers={"Content-Type":"application/json"}, method="POST")
d = json.load(urllib.request.urlopen(req, timeout=240))
print("状态:", d["status"], "| 耗时", round(d["duration"],1), "s | 成本", d["cost_yuan"])
print("步骤:", [(s["step_id"], s["ok"], s.get("degrade","")) for s in d["steps"]])
o = d.get("outputs") or {}
rep = o.get("compliance_report") or {}
print("\n─── 合规报告 ───"); print(rep.get("text","")[:450])
print("\n─── 文案变体 ───")
for v in (o.get("copy_variants") or []):
    print(" ", v.get("dim_labels"))
    for line in v["text"].split("\n"): print("   ", line)
    print()
poster = o.get("poster") or {}
print("海报 PNG:", poster.get("png"))
print("海报照片:", poster.get("photo"))
