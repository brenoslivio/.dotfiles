import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import ci_vps_deploy as ci
import update as u
import vps_update as vps

SHA = 'd' * 40
SYSTEM = '/nix/store/' + 'a' * 32 + '-nixos-system-ahimsa-vps-test'
MANIFEST = {'sha': SHA, 'system_path': SYSTEM, 'run_id': '123', 'run_attempt': '1', 'ci_url': 'ci'}
PENDING = {'sha': SHA, 'path': SYSTEM, 'token': 'test-token'}


class AutomaticDeploymentTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {'GITHUB_EVENT_NAME': 'workflow_run', 'GITHUB_REPOSITORY': u.REPOSITORY,
            'CI_SHA': SHA, 'CI_RUN_ID': '123', 'CI_RUN_ATTEMPT': '1',
            'PATH': os.environ['PATH']}, clear=True)
        env.start()
        self.addCleanup(env.stop)

    def test_untrusted_event_does_not_query_evidence(self):
        with patch.dict(os.environ, {'GITHUB_EVENT_NAME': 'pull_request'}), patch.object(u, 'evidence') as evidence:
            with self.assertRaises(u.UpdateError):
                ci.verified_manifest()
            evidence.assert_not_called()

    def test_superseded_main_is_skipped_without_build_or_ssh(self):
        with patch.object(ci, 'current_main', return_value=False), patch.object(u, 'evidence') as evidence:
            self.assertIsNone(ci.verified_manifest())
            evidence.assert_not_called()

    def test_wrong_attempt_or_checkout_is_rejected(self):
        with patch.object(ci, 'current_main', return_value=True), patch.object(u, 'evidence', return_value=MANIFEST), \
                patch.object(u, 'git', return_value=SHA):
            self.assertEqual(ci.verified_manifest(), MANIFEST)
            with patch.dict(os.environ, {'CI_RUN_ATTEMPT': '2'}), self.assertRaises(u.UpdateError):
                ci.verified_manifest()
            with patch.object(u, 'git', return_value='e' * 40), self.assertRaises(u.UpdateError):
                ci.verified_manifest()

    def test_workflow_does_not_upload_backups(self):
        workflow = Path(__file__).resolve().parents[1] / '.github/workflows/deploy-vps.yml'
        text = workflow.read_text()
        self.assertIn('scripts/ci_vps_deploy.py deploy', text)
        self.assertNotIn('upload-artifact', text)
        self.assertNotIn('BACKUP_ARTIFACT_ID', text)

    def test_deploy_keeps_archive_on_vps_through_confirmation(self):
        backup = {'size': 500, 'sha256': 'a' * 64}
        status = {**PENDING, 'host': vps.HOST, 'phase': 'prepared', 'backup': backup}
        ready = {**status, 'backup_ack': True}
        active = {**ready, 'phase': 'awaiting_confirmation'}
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            u.atomic_json(root / 'state.json', {'pending_system': PENDING})
            with patch.dict(os.environ, {'GITHUB_STEP_SUMMARY': str(root / 'summary')}), \
                    patch.object(u, 'build_candidate', return_value=SYSTEM), \
                    patch.object(ci, 'current_main', return_value=True), \
                    patch.object(ci, 'verified_manifest', return_value=MANIFEST), \
                    patch.object(vps, 'prepare_deployment', return_value=PENDING), \
                    patch.object(vps, 'remote', side_effect=[backup, status, None, ready, None, active, active, None]) as remote, \
                    patch.object(vps, 'public_health') as health, patch.object(vps, 'offsite_backup') as download:
                ci.deploy(root, MANIFEST)
                self.assertEqual([c.args[0] for c in remote.call_args_list],
                                 ['backup', 'status', 'ack', 'status', 'begin', 'status', 'status', 'confirm'])
                self.assertEqual(remote.call_args_list[2].args[1], {'token': PENDING['token'], 'sha256': backup['sha256']})
                health.assert_called()
                download.assert_not_called()

    def test_backup_or_revision_changes_block_activation(self):
        backup = {'size': 500, 'sha256': 'a' * 64}
        status = {**PENDING, 'phase': 'prepared', 'backup': backup}
        for record, revision, remote_status in [
            (None, MANIFEST, status),
            ({**backup, 'size': 0}, MANIFEST, status),
            (backup, {**MANIFEST, 'system_path': 'another'}, status),
            (backup, MANIFEST, {**status, 'token': 'another'}),
            (backup, MANIFEST, {**status, 'backup': {**backup, 'sha256': 'b' * 64}}),
        ]:
            with self.subTest(record=record, revision=revision, status=remote_status), \
                    patch.object(u, 'build_candidate', return_value=SYSTEM), \
                    patch.object(ci, 'current_main', return_value=True), \
                    patch.object(ci, 'verified_manifest', return_value=revision), \
                    patch.object(vps, 'prepare_deployment', return_value=PENDING), \
                    patch.object(vps, 'remote', side_effect=[record, remote_status]) as remote, \
                    patch.object(vps, 'activate_prepared') as activate:
                with self.assertRaises(u.UpdateError):
                    ci.deploy(Path('/tmp'), MANIFEST)
                self.assertNotIn('ack', [c.args[0] for c in remote.call_args_list])
                activate.assert_not_called()

    def test_main_advancing_after_backup_prevents_activation(self):
        with patch.object(u, 'build_candidate', return_value=SYSTEM), \
                patch.object(ci, 'current_main', return_value=True), \
                patch.object(ci, 'verified_manifest', return_value=None), \
                patch.object(vps, 'prepare_deployment', return_value=PENDING), \
                patch.object(vps, 'remote', return_value={'size': 500, 'sha256': 'a' * 64}) as remote, \
                patch.object(vps, 'activate_prepared') as activate:
            ci.deploy(Path('/tmp'), MANIFEST)
            self.assertEqual([c.args[0] for c in remote.call_args_list], ['backup'])
            activate.assert_not_called()
