import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from server import runtime_health as health


class GeneratedXMLHealthTests(unittest.TestCase):
    def test_new_helper_invalidates_both_success_and_failure_without_loading_sdk(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            helper=root/'server/backends/robocasa_workspace_xml.py'
            helper.parent.mkdir(parents=True)
            helper.write_text('old',encoding='utf-8')
            info={'python':str(root/'venv/bin/python'),'version':'fixture'}
            with patch.object(health,'ROOT',root), \
                 patch.dict(os.environ,{'EMBODI_RUNTIME_HEALTH_DIR':str(root/'health')}), \
                 patch('subprocess.Popen',side_effect=AssertionError('no runtime launch')):
                for outcome in ('succeeded','failed'):
                    health.record('robocasa365',outcome,info=info)
                    self.assertEqual(health.read('robocasa365',info)['outcome'],outcome)
                    helper.write_text(helper.read_text()+' changed',encoding='utf-8')
                    evidence=health.read('robocasa365',info)
                    self.assertEqual(evidence['outcome'],'unverified')
                    self.assertTrue(evidence['stale'])
                    self.assertEqual(evidence['previous_outcome'],outcome)


if __name__=='__main__':unittest.main()
