"""Exercise the packaged guard on a small tmpfs without collecting the VM store."""
import os
import shutil
import sys
from unittest.mock import patch

sys.path.insert(0, sys.argv[1])
import storage

os.environ["XDG_RUNTIME_DIR"] = "/run/storage-test"
with patch.object(storage, "available", lambda: shutil.disk_usage(os.environ["XDG_RUNTIME_DIR"]).free), \
        patch.object(storage.subprocess, "run") as run:
    try:
        storage.preflight()
    except ValueError as error:
        assert "before building" in str(error)
    else:
        raise AssertionError("Low disk space did not block the update")
    run.assert_called_once_with(["nix-store", "--gc"], check=True)
    run.reset_mock()
    storage.notify()
    storage.notify()
    assert run.call_count == 1 and "critical" in run.call_args.args[0]
