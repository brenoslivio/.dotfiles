#!/usr/bin/env python3
"""Deploy a verified main revision while keeping application data on the VPS."""
import os
from pathlib import Path
import subprocess
import sys

import update as u
import vps_update as vps


def current_main(sha):
    return u.api_json('git/ref/heads/main')['object']['sha'] == sha


def verified_manifest():
    if os.environ.get('GITHUB_EVENT_NAME') != 'workflow_run' or os.environ.get('GITHUB_REPOSITORY') != u.REPOSITORY:
        raise u.UpdateError('Automatic deployment requires the trusted workflow_run context.')
    sha = os.environ['CI_SHA']
    if not u.SHA.fullmatch(sha):
        raise u.UpdateError('Invalid triggering revision.')
    if not current_main(sha):
        print('Skipped: main has advanced beyond this CI revision.')
        return None
    manifest = u.evidence(sha, vps.HOST)
    if (manifest['run_id'], manifest['run_attempt']) != (os.environ['CI_RUN_ID'], os.environ['CI_RUN_ATTEMPT']):
        raise u.UpdateError('Evidence does not match the triggering CI run and attempt.')
    if u.git(Path.cwd(), 'rev-parse', 'HEAD') != sha:
        raise u.UpdateError('Checkout is not the tested commit.')
    return manifest


def output(name, value):
    with open(os.environ['GITHUB_OUTPUT'], 'a') as stream:
        stream.write(f'{name}={value}\n')


def deploy(directory, manifest):
    sha = manifest['sha']
    path = u.build_candidate(Path.cwd(), sha, manifest, directory, False, vps.HOST)
    if not current_main(sha):
        print('Skipped: main advanced during the build.')
        return
    pending = vps.prepare_deployment(path, sha, manifest, directory)
    if pending is None:
        return
    helper = path + '/sw/bin/dotfiles-vps-control'
    backup = vps.remote('backup', {'token': pending['token']}, helper, timeout=1950)
    if not backup or backup.get('size', 0) <= 0 or not backup.get('sha256'):
        raise u.UpdateError('Missing VPS recovery archive.')
    checked = verified_manifest()
    if checked is None:
        return
    if checked['system_path'] != path or not current_main(sha):
        raise u.UpdateError('CI revision or output changed during backup.')
    status = vps.remote('status', helper=helper)
    if (status.get('phase') != 'prepared' or status.get('backup') != backup
            or any(status.get(key) != pending[key] for key in ('token', 'path', 'sha'))):
        raise u.UpdateError('VPS transaction changed during backup.')
    # The VPS rechecks the archive checksum before permitting activation.
    vps.remote('ack', {'token': pending['token'], 'sha256': backup['sha256']}, helper)
    vps.activate_prepared(directory)
    with open(os.environ['GITHUB_STEP_SUMMARY'], 'a') as stream:
        stream.write(f"Deployed `{sha}` to `ahimsa-vps`. SSH, services and public HTTPS passed. No reboot.\n")


def main():
    os.umask(0o077)
    action = sys.argv[1]
    if action not in {'verify', 'deploy'}:
        raise u.UpdateError('Unknown deployment phase.')
    manifest = verified_manifest()
    if action == 'verify':
        output('current', 'true' if manifest else 'false')
        return
    if manifest is None:
        return
    directory = Path(os.environ['RUNNER_TEMP']) / 'vps-deploy'
    directory.mkdir(mode=0o700, exist_ok=True)
    deploy(directory, manifest)


if __name__ == '__main__':
    try:
        main()
    except (u.UpdateError, OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        print(f'VPS deployment stopped: {error}', file=sys.stderr)
        sys.exit(1)
