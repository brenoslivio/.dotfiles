"""Exercise album sharing against the disposable VM's Jellyfin and generated audio."""
import io
import json
import subprocess
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path


def exercise(root, port, admin, viewer):
    def request(path, body=None, headers=None, status=200):
        req = urllib.request.Request(f'http://127.0.0.1:{port}/' + path,
                                     None if body is None else json.dumps(body).encode(),
                                     {'Content-Type': 'application/json', **(headers or {})})
        try:
            result = urllib.request.urlopen(req, timeout=45)
        except urllib.error.HTTPError as error:
            result = error
        with result:
            assert result.status == status, (path, status, result.status)
            return result.headers, result.read()

    def call(path, body=None):
        return json.loads(request(path, body, admin)[1])

    album = root / 'Test' / 'Signal'
    album.mkdir(parents=True, exist_ok=True)
    for i in (1, 2):
        subprocess.run(['ffmpeg', '-nostdin', '-y', '-loglevel', 'error', '-f', 'lavfi',
                        '-i', f'sine=frequency={i * 270}:duration=1', '-metadata', f'title=Tone {i}',
                        '-metadata', 'album=Signal', '-metadata', 'artist=Test', '-metadata',
                        'album_artist=Test', '-metadata', f'track={i}', str(album / f'Tone {i}.flac')], check=True)
    request('Library/Refresh', {}, admin, 204)
    for _ in range(90):
        items = call('Items?Recursive=true&IncludeItemTypes=MusicAlbum')['Items']
        albums = [item for item in items if item['Name'] == 'Signal']
        if albums:
            # Jellyfin can list both files before it finishes reading their tags.
            tracks = call('Items?Recursive=true&IncludeItemTypes=Audio&AlbumIds=' + albums[0]['Id'])['Items']
            if sorted((t.get('IndexNumber', 0), t['Name']) for t in tracks) == [(1, 'Tone 1'), (2, 'Tone 2')]:
                break
        time.sleep(1)
    else:
        raise AssertionError('Test album was not indexed')

    endpoint = 'MediaReleases/album-shares'
    opts = dict(album=albums[0]['Id'], hours=24, stream=True, download=True, password='local-fixture')
    request(endpoint, opts, status=401)
    request(endpoint, opts, viewer, 403)
    request(endpoint, {**opts, 'hours': 0}, admin, 400)
    request(endpoint, {**opts, 'download': False, 'stream': False}, admin, 400)
    for stream, download in [(True, True), (True, False), (False, True)]:
        grant = call(endpoint, {**opts, 'stream': stream, 'download': download})
        base, key = grant['link'].lstrip('/').split('#')
        login = dict(key=key, password=opts['password'])
        assert key not in json.dumps(call(endpoint))
        request(base + '/album.zip', status=404)
        request(base + '/open', {'key': '0' * 64}, status=404)
        request(base + '/open', {'key': key}, status=403)
        headers, payload = request(base + '/open', login)
        cookie = headers['Set-Cookie']
        assert 'secure' in cookie.lower() and 'httponly' in cookie.lower()
        auth = {'Cookie': cookie.split(';')[0]}
        names = [t['name'] for t in json.loads(payload)['tracks']]
        assert names == ['Tone 1', 'Tone 2'], names
        request(base + '/play/2', headers=auth, status=404)
        _, data = request(base + '/play/0', headers={**auth, 'Range': 'bytes=0-3'}, status=206 if stream else 404)
        if stream:
            assert data == b'fLaC'
        request(base + '/download/0', headers=auth, status=200 if download else 404)
        _, data = request(base + '/album.zip', headers=auth, status=200 if download else 404)
        if download:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                assert len(archive.filelist) == 2
                for i, entry in enumerate(archive.filelist, 1):
                    assert archive.read(entry) == (album / f'Tone {i}.flac').read_bytes()
        call(endpoint + '/' + grant['id'] + '/revoke', {})
        request(base + '/open', login, auth, 404)
        request(base + '/play/0', headers=auth, status=404)
        request(base + '/album.zip', headers=auth, status=404)


if __name__ == '__main__':
    config = json.loads(Path('/etc/media-stack.json').read_text())
    creds = json.loads((Path(config['stateDir']) / 'credentials.json').read_text())['jellyfin']
    port = config['ports']['jellyfin']

    def login(name, password):
        client = f'MediaBrowser Client="Share test", Device="VM", DeviceId="vm-share-{name}", Version="1"'
        req = urllib.request.Request(f'http://127.0.0.1:{port}/Users/AuthenticateByName',
                                     json.dumps({'Username': name, 'Pw': password}).encode(),
                                     {'Content-Type': 'application/json', 'Authorization': client})
        with urllib.request.urlopen(req, timeout=30) as result:
            return {'Authorization': client + ', Token="' + json.load(result)['AccessToken'] + '"'}

    viewer = config['viewers'][0]
    exercise(Path(config['root']) / 'library/music', port, login(config['jellyfinAdmin'], creds['password']),
             login(viewer, creds['viewers'][viewer]))
