import urllib.request, json
for pkg in ['pyinstaller', 'pywebview', 'nuitka', 'onnxruntime',
            'pillow', 'pyyaml', 'rapidocr-onnxruntime']:
    try:
        d = json.load(urllib.request.urlopen(
            'https://pypi.org/pypi/%s/json' % pkg, timeout=20))
        print("OK  %-24s %s" % (pkg, d['info']['version']))
    except Exception as e:
        print("ERR %-24s %s: %s" % (pkg, type(e).__name__, e))
