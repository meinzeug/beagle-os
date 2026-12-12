#!/usr/bin/env python3
"""Exercise the published native binaries on a disposable Ubuntu runner."""
import argparse
import contextlib
import functools
import http.client
import json
import os
from pathlib import Path
import pwd
import re
import secrets
import signal
import shutil
import ssl
import subprocess
import sys
import tempfile
import time
from uuid import uuid4


def run(*args, **kwargs):
    return subprocess.run(args, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, **kwargs).stdout.strip()


def until(check, description, timeout=30):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if check():
            return
        time.sleep(0.4)
    raise RuntimeError("Timed out waiting for " + description)


def broker(port, public_key, pin, token):
    from http.server import BaseHTTPRequestHandler, HTTPServer
    class Allocate(BaseHTTPRequestHandler):
        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers['content-length'])))
            valid = (self.path == '/api/v1/streams/allocate' and
                     self.headers.get('X-Beagle-Token') == token and payload.get('device_id') == 'acceptance')
            self.send_response(200 if valid else 403)
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            if valid:
                print('Accepted authenticated allocation', flush=True)
                self.wfile.write(json.dumps({'host_ip': '10.77.42.2', 'port': 47989, 'token': pin,
                    'wg_peer_config': {'public_key': public_key, 'endpoint': '10.77.41.2:51110',
                                       'allowed_ips': '10.77.42.2/32'}}).encode())
        def log_message(self, *args):
            pass
    HTTPServer(('10.77.41.2', port), Allocate).serve_forever()


def server_api(path, payload, auth):
    import base64
    h = {'Content-Type': 'application/json'}
    if auth:
        h['Authorization'] = 'Basic ' + base64.b64encode(auth.encode()).decode()
    # The server creates a self-signed certificate for this isolated loopback API.
    c = http.client.HTTPSConnection('127.0.0.1', 47990, context=ssl._create_unverified_context(), timeout=6)
    c.request('POST', '/api/' + path, json.dumps(payload), h)
    r = c.getresponse()
    if r.status != 200:
        raise RuntimeError(f'Stream server {path} returned {r.status}')
    c.close()


def net(namespace, *args, **kwargs):
    return run('ip', 'netns', 'exec', namespace, *args, **kwargs)


def exercise(assets, work, cleanup):
    # The native release reads enrollment and server assets from fixed locations.
    # Overlay /etc and /usr inside a private mount namespace so the host is untouched.
    for target in ('etc', 'usr'):
        upper, layer = work / (target + '-upper'), work / (target + '-work')
        upper.mkdir()
        layer.mkdir()
        run('mount', '-t', 'overlay', 'overlay', '-o', f'lowerdir=/{target},upperdir={upper},workdir={layer}', '/' + target)
        cleanup.callback(run, 'umount', '-l', '/' + target)
    Path('/etc/beagle').mkdir(exist_ok=True)
    enrollment = Path('/etc/beagle/enrollment.conf')
    if enrollment.exists() or Path('/usr/assets').exists():
        raise RuntimeError('Expected a clean runner')
    Path('/usr/assets').symlink_to(assets / 'server/usr/assets')
    suffix = uuid4().hex[:8]
    client, server = 'bg-client-' + suffix, 'bg-server-' + suffix
    for ns in (client, server):
        run('ip', 'netns', 'add', ns)
        cleanup.callback(run, 'ip', 'netns', 'del', ns)
        net(ns, 'ip', 'link', 'set', 'lo', 'up')
    run('ip', '-n', client, 'link', 'add', 'transport', 'type', 'veth', 'peer', 'name', 'transport', 'netns', server)
    public = {}
    for number, ns in enumerate((client, server), 1):
        call = functools.partial(net, ns)
        call('ip', 'addr', 'add', f'10.77.41.{number}/30', 'dev', 'transport')
        call('ip', 'link', 'set', 'transport', 'up')
        call('ip', 'link', 'add', 'wg-beagle', 'type', 'wireguard')
        private = run('wg', 'genkey') + '\n'
        public[ns] = run('wg', 'pubkey', input=private)
        call('wg', 'set', 'wg-beagle', 'private-key', '/dev/stdin', 'listen-port', '51110', input=private)
        call('ip', 'addr', 'add', f'10.77.42.{number}/30', 'dev', 'wg-beagle')
        call('ip', 'link', 'set', 'wg-beagle', 'up')
    net(server, 'wg', 'set', 'wg-beagle', 'peer', public[client], 'allowed-ips', '10.77.42.1/32')
    peer_active = lambda: public[server] in net(client, 'wg', 'show', 'wg-beagle', 'peers').splitlines()
    def spawn(ns, label, cmd, env, user=None, stdin=None):
        log = cleanup.enter_context((work / (label + '.log')).open('wb'))
        args = ['ip', 'netns', 'exec', ns]
        if user:
            args += ['setpriv', '--reuid', user, '--regid', str(pwd.getpwnam(user).pw_gid), '--init-groups']
        p = subprocess.Popen(args + list(map(str, cmd)), env={**os.environ, **env}, stdout=log, stderr=log,
                             start_new_session=True, stdin=subprocess.PIPE if stdin else subprocess.DEVNULL)
        def stop():
            if p.poll() is None:
                os.killpg(p.pid, signal.SIGTERM)
                try: p.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    os.killpg(p.pid, signal.SIGKILL)
                    p.wait()
        cleanup.callback(stop)
        if stdin:
            p.stdin.write(json.dumps(stdin).encode())
            p.stdin.close()
        return p
    user = os.environ.get('SUDO_USER') or 'nobody'
    if user == 'root':
        user = 'nobody'
    account = pwd.getpwnam(user)
    work.chmod(0o711)
    environment = {}
    # Each side owns a separate X display, HOME and runtime directory.
    for ns, display in ((client, '193'), (server, '194')):
        home = work / ns
        home.mkdir(mode=0o700)
        if ns == server:
            os.chown(home, account.pw_uid, account.pw_gid)
        env = environment[ns] = dict(HOME=str(home), XDG_CONFIG_HOME=str(home / '.config'), XDG_RUNTIME_DIR=str(home),
                                     DISPLAY=(':'+display if ns == server else '127.0.0.1:'+display), SDL_AUDIODRIVER='dummy', LIBGL_ALWAYS_SOFTWARE='1', QT_X11_NO_MITSHM='1')
        if Path('/tmp/.X11-unix/X'+display).exists():
            raise RuntimeError('Test X display in use')
        spawn(ns, 'display-'+ns, ['Xvfb', ':'+display, '-screen', '0', '1280x720x24', '-ac', '-listen', 'tcp'] + (['-extension', 'MIT-SHM'] if ns == client else []), env, user if ns == server else None)
        def display_ready():
            try:
                net(ns, 'xdpyinfo', '-display', env['DISPLAY'])
                return True
            except subprocess.CalledProcessError:
                return False
        until(display_ready, 'X display in the test network namespace')
    spawn(client, 'window-manager', ['openbox'], environment[client])
    def window_manager_ready():
        try:
            return 'Openbox' in net(client, 'wmctrl', '-m', env={**os.environ, **environment[client]})
        except subprocess.CalledProcessError:
            return False
    until(window_manager_ready, 'window manager')
    home = Path(environment[server]['HOME'])
    config = home / '.config/beagle-stream-server'
    config.mkdir(parents=True)
    conf = config / 'beagle-stream-server.conf'
    conf.write_text('encoder = software\nsw_preset = ultrafast\ncapture = x11\nhevc_mode = 0\nav1_mode = 0\n'
                    f'file_apps = {config / "apps.json"}\norigin_web_ui_allowed = pc\norigin_pin_allowed = pc\nupnp = disabled\n')
    shutil.copyfile(assets/'server/usr/assets/apps.json', config/'apps.json')
    run('chown', '-R', str(account.pw_uid)+':'+str(account.pw_gid), str(home))
    spawn(server, 'audio', ['pulseaudio', '--daemonize=no', '--exit-idle-time=-1'], environment[server], user)
    spawn(server, 'pattern', ['ffplay','-loglevel','error','-fs','-f','lavfi','testsrc2=size=1280x720:rate=15'],
          environment[server], user)
    def start_encoder(label):
        return spawn(server, label, [assets/'server/usr/bin/beagle-stream-server', conf], environment[server], user)
    encoder = start_encoder('encoder-setup')
    pin, password, token = str(secrets.randbelow(9000)+1000), secrets.token_urlsafe(24), secrets.token_urlsafe(24)
    def api(path, payload, auth=''):
        net(server, sys.executable, __file__, '--server-api', input=json.dumps([path,payload,auth]))
    def setup():
        try:
            api('password', {'newUsername':'test','newPassword':password,'confirmNewPassword':password,'currentUsername':'','currentPassword':''})
            return True
        except subprocess.CalledProcessError:
            return False
    until(setup, 'stream server credentials', 35)
    app = assets / 'squashfs-root/AppRun'
    # First discovery generates the native endpoint identity. Use the same
    # certificate enrollment and persisted host record as the shipped launcher.
    discovery = spawn(client, 'discovery', [app, 'list', '10.77.41.2'], environment[client])
    discovery.wait(timeout=25)
    settings = Path(environment[client]['XDG_CONFIG_HOME']) / 'Beagle OS/BeagleStream.conf'
    client_cert = next(line for line in settings.read_text().splitlines() if line.startswith('certificate='))
    if 'PRIVATE' in client_cert or 'CERTIFICATE' not in client_cert:
        raise RuntimeError('Client did not create its certificate on discovery')
    public_identity = work / 'client-public.conf'
    public_identity.write_text(client_cert + '\nkey=\n')
    os.killpg(encoder.pid, signal.SIGTERM)
    encoder.wait(timeout=8)
    state_path = config / 'sunshine_state.json'
    if not state_path.exists():
        state_path = config / 'beagle_stream_server_state.json'
    scripts = Path(__file__).resolve().parent
    run(str(scripts / 'register-beagle-stream-client-on-beagle-stream-server.sh'),
        '--client-config', str(public_identity), '--beagle-stream-server-state', str(state_path),
        '--device-name', 'acceptance', '--no-restart')
    uid = json.loads(state_path.read_text())['root']['uniqueid']
    response = work / 'stream-server.json'
    response.write_text(json.dumps({'beagle_stream_server': {'uniqueid': uid,
        'server_cert_pem': (config / 'credentials/cacert.pem').read_text(),
        'beagle_stream_server_name': 'Acceptance', 'stream_port': '47989'}}))
    registry = scripts.parent / 'thin-client-assistant/runtime/beagle_stream_client_host_registry.py'
    run(sys.executable, str(registry), 'sync-config', '--config', str(settings), '--response', str(response),
        '--host', '10.77.42.2', '--connect-host', '10.77.42.2', '--port', '47989')
    start_encoder('encoder')
    def server_ready():
        try:
            return '<uniqueid>' in net(server, 'curl', '-fsS', 'http://127.0.0.1:47989/serverinfo')
        except subprocess.CalledProcessError:
            return False
    until(server_ready, 'registered stream server')
    enrollment.write_text(f'control_plane=http://10.77.41.2:18651\npool_id=test\ndevice_id=acceptance\nenrollment_token={token}\n')
    enrollment.chmod(0o600)
    spawn(server, 'broker', [sys.executable, __file__, '--broker'], {}, stdin=[18651,public[server],pin,token])
    if peer_active():
        raise RuntimeError('Peer active before the native session')
    process = spawn(client, 'decoder', [app, 'stream', 'Desktop', '--720','--fps','30','--bitrate','2000','--video-decoder','software','--video-codec','H.264','--display-mode','fullscreen'],
                    environment[client])
    until(lambda: 'Accepted authenticated allocation' in (work/'broker.log').read_text(), 'authenticated broker allocation')
    until(peer_active, 'native peer activation')
    until(lambda: 'Reinit context to' in (work/'decoder.log').read_text(errors='replace'), 'decoded video', 45)
    until(lambda: int(net(client,'wg','show','wg-beagle','transfer').split()[1]) > 50000, 'WireGuard stream traffic')
    env = {**os.environ, **environment[client]}
    windows = net(client, 'wmctrl', '-l', env=env).splitlines()
    streaming_windows = [line.split()[0] for line in windows if line.rstrip().endswith(' - BeagleStream')]
    if len(streaming_windows) != 1:
        raise RuntimeError(f'Expected one native streaming window, found {len(streaming_windows)}')
    # The managed client disables the legacy quit shortcut. Close its real SDL
    # window through the window manager so its normal session teardown runs.
    net(client, 'wmctrl', '-ic', streaming_windows[0], env=env)
    if process.wait(timeout=18):
        raise RuntimeError('Client returned an error on normal session exit')
    until(lambda: not peer_active(), 'native peer removal')
    print('Native session activated the peer, decoded the desktop and removed the peer on normal exit.', flush=True)


def main():
    if sys.argv[1:] == ['--broker']:
        return broker(*json.load(sys.stdin))
    if sys.argv[1:] == ['--server-api']:
        return server_api(*json.load(sys.stdin))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('assets', type=Path)
    parser.add_argument('--private-mounts', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    if os.geteuid() != 0:
        parser.error('Root is required for network namespaces')
    if not args.private_mounts:
        os.execvp('unshare', ['unshare','--mount','--propagation','private',sys.executable,__file__,str(args.assets.resolve()),'--private-mounts'])
    with tempfile.TemporaryDirectory(prefix='beagle-native-session-') as name, contextlib.ExitStack() as cleanup:
        work = Path(name)
        try:
            exercise(args.assets.resolve(), work, cleanup)
        except Exception:
            for label in ('decoder','encoder','app-list','discovery','broker'):
                log = work/(label+'.log')
                if log.exists():
                    messages = log.read_text(errors='replace').lower()
                    markers = [m for m in ('permission denied','connection refused','not paired','failed','error','reinit context','no such file','unknown option','missing','segmentation') if m in messages]
                    print(label, ', '.join(markers) or 'no diagnostic markers', flush=True)
                    for line in log.read_text(errors='replace').splitlines()[-35:]:
                        if label not in ('app-list', 'decoder') and not re.search(r'failed|error|unable|not found|no such file|could not|unknown option', line, re.I):
                            continue
                        if re.search(r'\bpin\b|token|private key|password|credential|authorization|BEGIN CERTIFICATE|pair code', line, re.I):
                            continue
                        line = re.sub(r'\b\d{4}\b', '[number]', line)
                        print(label, re.sub(r'[A-Za-z0-9_+/=-]{22,}', '[omitted]', line)[:220], flush=True)
            raise

if __name__ == '__main__':
    main()
