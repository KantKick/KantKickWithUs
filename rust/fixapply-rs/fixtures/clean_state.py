import os
import shutil

for path in (r"C:\tmp\report.tar.gz", r"C:\.zaku-fixes", r"C:\bom", r"C:\x", r"C:\b"):
    try:
        if os.path.isdir(path):
            shutil.rmtree(path)
        elif os.path.lexists(path):
            os.remove(path)
    except OSError:
        pass
