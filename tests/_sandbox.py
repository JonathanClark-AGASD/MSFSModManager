"""Imported before the app by every test module: tests never touch the real settings or app data."""
import atexit
import os
import shutil
import tempfile

_home = tempfile.mkdtemp(prefix="mlm-test-home-")
atexit.register(shutil.rmtree, _home, ignore_errors=True)
for _var in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME"):
    os.environ[_var] = os.path.join(_home, _var.lower())
os.environ["MLM_ROAMING"] = os.path.join(_home, "roaming")     # never the real aircraft's throttle file
