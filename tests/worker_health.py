"""Keep test workers' success/failure evidence out of the running workbench."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


def isolate_worker_health():
    directory = tempfile.TemporaryDirectory(prefix='embodiworks-test-health-')
    unittest.addModuleCleanup(directory.cleanup)
    override = patch.dict(os.environ, {'EMBODI_RUNTIME_HEALTH_DIR': directory.name})
    override.start()
    unittest.addModuleCleanup(override.stop)
    return Path(directory.name)
