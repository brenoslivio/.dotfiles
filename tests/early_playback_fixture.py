"""Runs inside the disposable VPS VM. All payloads and torrent pieces originate here."""
import hashlib
import importlib.util
import json
import os
import sqlite3
import subprocess
import threading
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

from media_early import verified_end, media_files


def load(name):
    spec = importlib.util.spec_from_file_location(name, Path(sys.argv[1])/(name+'.py'))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def until(check, timeout=75):
    deadline = time.monotonic()+timeout
    while time.monotonic() < deadline:
        value = check()
        if value:
            return value
        time.sleep(.5)
    raise AssertionError(f'Timed out waiting for {check.__name__}')


def bencode(v):
    if isinstance(v, bytes):
        return str(len(v)).encode()+b':'+v
    if isinstance(v, int):
        return b'i'+str(v).encode()+b'e'
    if isinstance(v, list):
        return b'l'+b''.join(map(bencode,v))+b'e'
    return b'd'+b''.join(bencode(k)+bencode(v[k]) for k in sorted(v))+b'e'


media = load('media-stack')
broker_module = load('media-releases')
cfg = json.loads(Path('/etc/media-stack.json').read_text())
b = broker_module.Broker(cfg)
q = b.removal.qbit()
creds = b.creds()
jf = b.media_jellyfin_admin('early-fixture')
admin = jf.call('/Users/Me')['Id']
library = Path(cfg['root'])/'library'
folder = library/'tv'/'Early Fixture'
folder.mkdir()
view = Path('/run/media-early/view/tv/Early Fixture')
fixture = Path('/tmp/early-fixture.mkv')
subprocess.run(['ffmpeg','-nostdin','-loglevel','error','-f','lavfi','-i','testsrc2=size=160x90:rate=24',
                '-t','64','-c:v','libx264','-preset','ultrafast','-threads','1','-y',str(fixture)], check=True)
movie = fixture.with_suffix('.mp4')
subprocess.run(['ffmpeg','-nostdin','-loglevel','error','-i',str(fixture),'-c','copy','-y',str(movie)],check=True)
from media_early import verified_opening
with movie.open('rb') as stream:
    size = movie.stat().st_size
    count = (size+16383)//16384
    entry = dict(size=size,pieces=[0,count-1],pieceSize=16384,aligned=True)
    states = [2 if i < count//2 or i >= count-4 else 0 for i in range(count)]
    assert verified_opening(stream.fileno(),entry,states,'.mp4')
    states[0] = 0
    assert not verified_opening(stream.fileno(),entry,states,'.mp4')
video = fixture.read_bytes()
piece = 16384
# The first file ends inside a piece shared with the selected episode.
files = [(b'Early.Fixture.S01E02.mkv',video), (b'Early.Fixture.S01E01.mkv',video)]
combined = b''.join(v for _,v in files)
info = {b'name': b'FixturePack', b'private': 1, b'piece length': piece,
        b'pieces': b''.join(hashlib.sha1(combined[i:i+piece]).digest() for i in range(0,len(combined),piece)),
        b'files': [{b'length':len(v),b'path':[k]} for k,v in files]}
torrent = bencode({b'info':info})
h = hashlib.sha1(bencode(info)).hexdigest()
save = Path(cfg['root'])/'downloads'/'tv'
pack = save/'FixturePack'
pack.mkdir()
for name, data in files:
    (pack/name.decode()).write_bytes(data)
source = pack/files[1][0].decode()
with source.open('r+b') as out:
    out.seek(len(video)//2)
    out.write(bytes(len(video)//4))

q.call('/app/setPreferences', {'json':json.dumps({'temp_path_enabled':False,'incomplete_files_ext':False})},form=True)
if 'tv' not in q.call('/torrents/categories'):
    q.call('/torrents/createCategory', {'category':'tv','savePath':str(save)},form=True)
boundary = 'mediafixtureboundary'
body = bytearray()
for key, value in [('savepath',str(save)),('category','tv'),('autoTMM','false')]:
    body.extend(f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode())
body.extend(f'--{boundary}\r\nContent-Disposition: form-data; name="torrents"; filename="fixture.torrent"\r\nContent-Type: application/x-bittorrent\r\n\r\n'.encode()+torrent+f'\r\n--{boundary}--\r\n'.encode())
q.opener.open(urllib.request.Request(q.base+q.prefix+'/torrents/add',data=body,headers={
    'Content-Type':'multipart/form-data; boundary='+boundary, 'Origin':q.base,'Referer':q.base+'/'})).read()

def partial():
    rows = q.call('/torrents/info?hashes='+h)
    return rows[0] if rows and 0 < rows[0]['progress'] < 1 and 'checking' not in rows[0]['state'] else None

tor = until(partial)
ctx = dict(mediaType='tv',mediaId=999999,tvdbId=888888,arrId=999999,season=1,episode=1,episodes=[{'number':1},{'number':2}],title='Early Fixture')
data = {'context':ctx,'release':{'title':'Early Fixture','infoHash':h},'downloadId':h}
token = 'offline-fixture'
b.save(token, 99999, 'submitted', data)
# Exercise the actual Play handler and qBittorrent settings before any item exists.
original_arr = b.arr
class OfflineSeries:
    def call(self, endpoint):
        assert endpoint == '/series', endpoint
        return [dict(id=ctx['arrId'],tvdbId=ctx['tvdbId'],path=str(folder))]
b.arr = lambda kind: OfflineSeries()
user = dict(id=99999,jellyfinUserId=admin,permissions=2)
assert b.early.offered(user) and not b.early.offered(dict(permissions=0))
assert not b.db.execute('SELECT 1 FROM play_pilot').fetchone()
assert b.early.status(user,jf.headers,token,1,True)['prioritized']
assert b.db.execute('SELECT choice FROM play_pilot').fetchone()[0] == token
b.arr = original_arr
rows = q.call('/torrents/files?hash='+h)
selected = media_files(rows,ctx)[1]
assert selected['priority'] == 7
assert next(f for f in rows if f['index'] != selected['index'])['priority'] > 0
assert q.call('/torrents/info?hashes='+h)[0]['seq_dl']
assert b.early.prepare(token,data,1,q,tor,selected,folder)
alias, raw = b.db.execute('SELECT alias,entry FROM play_files WHERE choice=?',(token,)).fetchone()
entry = json.loads(raw)
states = q.call('/torrents/pieceStates?hash='+h)
assert 0 < verified_end(entry,0,states) < len(video)
assert verified_end(entry,len(video)*5//8,states) == len(video)*5//8
path = Path('/run/media-early/view')/alias
until(path.is_file)
with path.open('rb') as stream:
    assert stream.read(65536) == video[:65536]

def scan():
    jf.call('/Library/Refresh',method='POST')

def published():
    rows = jf.call('/Items?userId='+admin+'&Recursive=true&IncludeItemTypes=Episode&Fields=Path,MediaStreams')['Items']
    return next((r for r in rows if r.get('Path') == str(library/alias) and r.get('MediaStreams')),None)

scan()
item = until(published,120)
item_id = item['Id']
source_url = jf.base+'/Videos/'+item_id+'/stream?static=true'
request = urllib.request.Request(source_url,headers={**jf.headers,'Range':'bytes=0-65535'})
with jf.opener.open(request,timeout=10) as response:
    assert response.status == 206 and response.read() == video[:65536]
userdata = '/UserItems/'+item_id+'/UserData?userId='+admin
resume = jf.call(userdata)
resume['PlaybackPositionTicks'] = 240000000
jf.call(userdata,resume,'POST')
# A library-restricted account cannot discover the early entry.
viewer = jf.call('/Users/New',{'Name':'fixture-restricted','Password':'fixture-only'})
policy = dict(viewer['Policy'], EnableAllFolders=False,EnabledFolders=[])
jf.call('/Users/'+viewer['Id']+'/Policy',policy)
restricted = media.API(cfg['ports']['jellyfin'],headers={'Authorization':'MediaBrowser Client="Fixture", Device="VM", DeviceId="early-restricted", Version="1"'})
auth = restricted.call('/Users/AuthenticateByName',{'Username':'fixture-restricted','Pw':'fixture-only'})
restricted.headers['Authorization'] += ', Token="'+auth['AccessToken']+'"'
assert restricted.call('/Users/Me')['Id'] == viewer['Id']
assert not restricted.call('/Items?userId='+viewer['Id']+'&Recursive=true&IncludeItemTypes=Episode')['Items']
# Two independent viewers seeking into the same missing piece must wait.
reads = []
def seek_across_gap():
    with path.open('rb') as stream:
        stream.seek(len(video)*5//8)
        reads.append(stream.read(1024))
viewers = [threading.Thread(target=seek_across_gap) for _ in range(2)]
for thread in viewers:
    thread.start()
time.sleep(1)
assert not reads

# Fill the missing pieces in the controlled transfer, then perform a normal hardlink import.
q.call('/torrents/stop',{'hashes':h},form=True)
until(lambda: q.call('/torrents/info?hashes='+h)[0]['state'] in ('stoppedDL','pausedDL'))
with source.open('r+b') as out:
    out.write(video)
q.call('/torrents/recheck',{'hashes':h},form=True)
until(lambda: q.call('/torrents/pieceStates?hash='+h) == [2]*len(states))
for thread in viewers:
    thread.join(15)
assert reads == [video[len(video)*5//8:len(video)*5//8+1024]]*2
dest = folder/'Season 1'/'Early Fixture - S01E01 Imported.mkv'
dest.parent.mkdir()
os.link(source,dest)
dest.with_suffix('.en.srt').write_text('1\n00:00:01,000 --> 00:00:02,000\nFixture\n')
# The catalogue stub substitutes the offline Sonarr metadata provider only.
class Catalogue:
    def call(self, endpoint):
        if endpoint.startswith('/episode?'):
            return [dict(seasonNumber=1,episodeNumber=1,episodeFileId=901)]
        if endpoint.startswith('/episodefile?'):
            return [dict(id=901,path=str(dest))]
        raise AssertionError(endpoint)
b.early.catalogue = lambda context: ({},folder)
b.arr = lambda kind: Catalogue()
assert b.early.reconcile_selection(token,data,{1:(alias,entry)},q,{h:{**tor,'progress':1}}, {})
until(lambda: path.with_suffix('.en.srt').is_file())
assert not (view/'Season 1'/dest.name).exists()
assert path.read_bytes() == video
subprocess.run(['systemctl','restart','media-releases'],check=True)
scan()
assert until(published,75)['Id'] == item_id
assert jf.call(userdata)['PlaybackPositionTicks'] == 240000000
all_episodes = jf.call('/Items?userId='+admin+'&Recursive=true&IncludeItemTypes=Episode')['Items']
assert [ep['Id'] for ep in all_episodes] == [item_id]
assert source.stat().st_ino == dest.stat().st_ino
b.save(token,99999,'replaced',data)
until(lambda: not path.exists())
print('Verified partial video, authenticated range, library restriction, stable import, subtitles and invalidation.')
