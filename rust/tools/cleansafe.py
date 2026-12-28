import os, shutil
targets = ["C:\\" + "\ufeff" + "bom", r"C:\bom", r"C:\x", r"C:\b\c.txt", r"C:\tmp\report.tar.gz"]
for p in targets:
    try:
        if os.path.isdir(p):
            shutil.rmtree(p)
        elif os.path.lexists(p):
            os.remove(p)
    except Exception as e:
        print("ERR", repr(p), type(e).__name__, e)
print("cleaned")
