#!/usr/bin/python3
"""Private, workspace-scoped boundary for the LIBERO-Agent evaluator."""
import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import secrets
import select
import shutil
import signal
import socket
import socketserver
import stat
import struct
import subprocess
import tempfile
import threading
import time


ABI = 'tieract.libero-agent.sandbox.v1'
COMMIT = '4126630c04b8732f4f9f0a84ca201a4a60ffbc18'
UID = 65532
DOCKER = '/usr/bin/docker'
CONTROL_DIRECTORY = 'libero-agent-control'
CONTROL_NAME = 'runner.sock'
WORKSPACE = '24b56cab83e22c0a86edb8f7996c6f0a'
LABEL = 'org.tieract.libero-agent.workspace'
TASK = {'suite': 'libero_object', 'task_id': 0, 'init_state_id': 0, 'seed': 100,
        'max_steps': 1_000_000, 'max_wall_time_s': 1800, 'record_video': True}
RUN_ID = re.compile(r'tieract-\d{8}T\d{6}-[0-9a-f]{10}')
SHA = re.compile(r'[0-9a-f]{64}')
TOKEN = re.compile(r'[A-Za-z0-9_-]{43}')
METADATA_LIMIT = 128 * 1024
ARTIFACT_LIMITS = {
    'run_manifest.json': METADATA_LIMIT, 'result.json': METADATA_LIMIT,
    'harness_manifest.json': METADATA_LIMIT, 'harness_usage.json': METADATA_LIMIT,
    'actions.jsonl': 16 * 1024**2, 'continuous_video.mp4': 512 * 1024**2,
}
REQUIRED_PROOF = {
    'abi': ABI, 'source_commit': COMMIT, 'qwen_code': '0.24.0', 'mujoco': '3.2.3',
    'robosuite': '1.4.0', 'pid_namespace': True, 'mount_namespace': True,
    'cleanup_verified': True, 'credentials_isolated': True, 'tools_isolated': True,
    'evaluator_private': True, 'public_observation_reads_only': True,
    'closed_loop_validated': True, 'validated_task': 11,
}


def read_exact(stream, size):
    data = bytearray()
    while len(data) < size:
        chunk = stream.recv(size - len(data))
        if not chunk:
            raise EOFError('incomplete control message')
        data.extend(chunk)
    return bytes(data)


def send_json(stream, value):
    raw = json.dumps(value, separators=(',', ':')).encode()
    if len(raw) > METADATA_LIMIT:
        raise ValueError('control message too large')
    stream.sendall(struct.pack('!I', len(raw)) + raw)


def receive_json(stream):
    size = struct.unpack('!I', read_exact(stream, 4))[0]
    if size > METADATA_LIMIT:
        raise ValueError('control message too large')
    value = json.loads(read_exact(stream, size))
    if not isinstance(value, dict):
        raise ValueError('control message must be an object')
    return value


def request_is_valid(spec, revision):
    if set(spec) != {'abi', 'run_id', 'runtime_sha256', 'method', 'episode'}:
        return False
    if (spec['abi'] != ABI or spec['runtime_sha256'] != revision
            or not isinstance(spec['run_id'], str) or not RUN_ID.fullmatch(spec['run_id'])):
        return False
    episode, method = spec['episode'], spec['method']
    if (not isinstance(episode, dict) or set(episode) != set(TASK)
            or any(type(episode[k]) is not type(v) or episode[k] != v for k, v in TASK.items())):
        return False
    if not isinstance(method, dict) or set(method) != {'model', 'max_output_tokens', 'request_timeout_s'}:
        return False
    model, tokens, timeout = (method[k] for k in ('model', 'max_output_tokens', 'request_timeout_s'))
    return (isinstance(model, str) and 0 < len(model) <= 200 and model.strip() == model
            and all(c.isprintable() for c in model)
            and type(tokens) is int and 1 <= tokens <= 2_000_000
            and type(timeout) in (int, float) and 1 <= timeout <= 1800)


def docker(*args, timeout=12, check=True):
    return subprocess.run([DOCKER, *args], stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          timeout=timeout, check=check)


def workspace_cgroup():
    row = json.loads(docker('inspect', '--type', 'container', 'tieract-ws-' + WORKSPACE, timeout=4).stdout)[0]
    if row['Config']['Labels'].get('org.tieract.workspace') != WORKSPACE or not row['State']['Running']:
        raise ValueError('unavailable workspace')
    return process_cgroup(row['State']['Pid'])


def process_cgroup(pid):
    if type(pid) is not int or pid <= 0:
        raise ValueError('invalid process identity')
    root = next((line.split(':', 2)[2] for line in Path(f'/proc/{pid}/cgroup').read_text().splitlines()
                 if line.startswith('0::')), '')
    if not root or root == '/' or '/docker' not in root:
        raise ValueError('unexpected process cgroup')
    return root


def authorize(stream, cgroup):
    pid, uid, _ = struct.unpack('3i', stream.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
    if uid != UID or process_cgroup(pid) != cgroup:
        raise PermissionError('connection is outside the authorized workspace')


def trusted_json(path):
    for item in (path, *path.parents):
        state = item.lstat()
        if state.st_uid != 0 or state.st_mode & 0o022 or item.is_symlink():
            raise PermissionError('untrusted daemon config')
    if not path.is_file() or path.stat().st_size > METADATA_LIMIT:
        raise ValueError('invalid daemon config')
    return json.loads(path.read_bytes())


def install_socket(server, path):
    os.chown(path, UID, UID, follow_symlinks=False)
    path.chmod(0o600)
    server.request_queue_size = 8


class UnixServer(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        # Never send process traces, URLs, or scratch paths across the boundary.
        return


def connect_broker(stream, path):
    directory = os.open(path.parent, os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        stream.connect(f'/proc/self/fd/{directory}/{path.name}')
    finally:
        os.close(directory)


@contextmanager
def bridge(path, target, check_peer):
    """Relay just this attempt's model connection, without a routable interface."""
    stop = threading.Event()
    slots = threading.BoundedSemaphore(8)

    class Relay(socketserver.BaseRequestHandler):
        def handle(self):
            if not slots.acquire(blocking=False):
                return
            try:
                with socket.socket(socket.AF_UNIX) as upstream:
                    upstream.settimeout(5)
                    connect_broker(upstream, target)
                    check_peer(upstream)
                    self.request.settimeout(5)
                    peers = {upstream: self.request, self.request: upstream}
                    while not stop.is_set() and peers:
                        readable, _, _ = select.select(list(peers), [], [], .25)
                        for origin in readable:
                            block = origin.recv(64 * 1024)
                            if block:
                                peers[origin].sendall(block)
                            else:
                                peers.pop(origin).shutdown(socket.SHUT_WR)
            except (OSError, ValueError):
                pass
            finally:
                slots.release()

    with UnixServer(os.fspath(path), Relay) as server:
        install_socket(server, path)
        thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': .1}, daemon=True)
        thread.start()
        try:
            yield
        finally:
            stop.set()
            server.shutdown()
            thread.join(timeout=3)


def send_artifacts(stream, directory, returncode):
    from contextlib import ExitStack

    if not directory.is_dir() or directory.is_symlink() or directory.parent.is_symlink():
        send_json(stream, {'state': 'finished', 'returncode': returncode, 'files': {}})
        return
    with ExitStack() as cleanup:
        files = {}
        for name, limit in ARTIFACT_LIMITS.items():
            try:
                descriptor = os.open(directory / name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            except FileNotFoundError:
                continue
            file = cleanup.enter_context(os.fdopen(descriptor, 'rb'))
            info = os.fstat(file.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not 0 <= info.st_size <= limit:
                raise ValueError('unsafe worker output')
            files[name] = (file, info.st_size)
        stream.settimeout(20)
        send_json(stream, {'state': 'finished', 'returncode': returncode,
                           'files': {k: size for k, (_, size) in files.items()}})
        for file, size in files.values():
            remaining = size
            while remaining:
                chunk = file.read(min(remaining, 512 * 1024))
                if not chunk:
                    raise ValueError('artifact truncated')
                stream.sendall(chunk)
                remaining -= len(chunk)


def container_args(name, image, job, broker, *, smoke=False):
    args = ['create', '--name', name, '--label', LABEL + '=' + WORKSPACE,
            '--user', f'{UID}:{UID}', '--read-only', '--network', 'none', '--init', '--cap-drop', 'ALL',
            '--security-opt', 'no-new-privileges:true', '--runtime', 'nvidia', '--gpus', 'device=0',
            '--memory', '8g', '--memory-swap', '8g', '--cpus', '4', '--pids-limit', '256',
            '--shm-size', '512m', '--tmpfs', f'/tmp:rw,nosuid,nodev,size=1073741824,uid={UID},gid={UID},mode=700',
            '--log-driver', 'local', '--log-opt', 'max-size=2m', '--log-opt', 'max-file=2',
            '--env', 'NVIDIA_DRIVER_CAPABILITIES=compute,utility,graphics',
            '--mount', f'type=bind,src={job},dst=/job',
            '--mount', f'type=bind,src={broker},dst=/run/model-broker.sock,readonly']
    if smoke:
        args += ['--env', 'TIERACT_LIBERO_DIAGNOSTIC=1']
    return [*args, image]


def remove_worker(name):
    test = docker('inspect', '--type', 'container', name, check=False, timeout=4)
    if test.returncode == 0:
        record = json.loads(test.stdout)[0]
        if record['Config']['Labels'].get(LABEL) != WORKSPACE:
            return False
        docker('rm', '-f', name, check=False, timeout=7)
        test = docker('inspect', '--type', 'container', name, check=False, timeout=4)
    return test.returncode != 0 and ('No such' in test.stderr or 'no such' in test.stderr)


def _disconnect(stream):
    ready, _, _ = select.select([stream], [], [], 0)
    return bool(ready)


def _write_worker_job(job, spec, token):
    job.mkdir(mode=0o700)
    os.chown(job, UID, UID)
    results = job / 'results'
    results.mkdir(mode=0o700)
    os.chown(results, UID, UID)
    for name, value in (('request.json', json.dumps(spec)), ('broker-key', token)):
        path = job / name
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o400)
        with os.fdopen(descriptor, 'w') as file:
            os.fchown(file.fileno(), UID, UID)
            file.write(value)


class WorkerCleanupError(RuntimeError):
    pass


def execute(stream, config, spec, token, peer_check, diagnostic=None):
    name = 'tieract-la-' + spec['run_id'].removeprefix('tieract-').lower() + '-' + secrets.token_hex(4)
    root = Path(config['scratch'])
    target = Path(config['volume_mount']) / 'run' / 'la' / (spec['run_id'] + '.sock')
    with tempfile.TemporaryDirectory(prefix='episode-', dir=root) as directory:
        folder = Path(directory)
        job, broker = folder / 'job', folder / 'broker.sock'
        _write_worker_job(job, spec, token)
        state, outcome = 'cancelled', 2
        with bridge(broker, target, peer_check):
            try:
                if _disconnect(stream):
                    return send_json(stream, {'state': 'cancelled'})
                docker(*container_args(name, config['image_id'], job, broker), timeout=15)
                if not _disconnect(stream):
                    process = subprocess.Popen([DOCKER, 'start', '--attach', name], stdin=subprocess.DEVNULL,
                                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    try:
                        deadline = time.monotonic() + 2020
                        while process.poll() is None and time.monotonic() < deadline:
                            if _disconnect(stream):
                                break
                            time.sleep(.1)
                        if process.poll() is not None:
                            status = docker('inspect', '--format', '{{.State.Status}} {{.State.ExitCode}}', name).stdout.split()
                            if len(status) == 2 and status[0] == 'exited':
                                state, outcome = 'finished', int(status[1])
                    finally:
                        if process.poll() is None:
                            process.terminate()
                            try:
                                process.wait(timeout=1)
                            except subprocess.TimeoutExpired:
                                process.kill()
                                process.wait()
            finally:
                try:
                    if diagnostic is not None:
                        logs = docker('logs', '--tail', '32', name, check=False, timeout=3)
                        diagnostic.append((logs.stdout + logs.stderr).replace(token, '[fixture]')[-6000:])
                    removed = remove_worker(name)
                except (OSError, ValueError, subprocess.SubprocessError) as exc:
                    raise WorkerCleanupError('worker teardown could not be verified') from exc
                if not removed:
                    raise WorkerCleanupError('worker teardown could not be verified')
        if diagnostic is not None:
            evidence = job / 'results' / spec['run_id']
            for filename in ('launcher_stderr.log', 'qwen_code_stderr.log'):
                path = evidence / filename
                if path.is_file() and not path.is_symlink():
                    with path.open('rb') as file:
                        file.seek(max(0, path.stat().st_size - 3600))
                        diagnostic.append(filename + ': ' + file.read(3600).decode(errors='replace').replace(token, '[fixture]'))
        if state == 'finished':
            send_artifacts(stream, job / 'results' / spec['run_id'], outcome)
        else:
            send_json(stream, {'state': 'cancelled'})


def serve(config_path):
    config = trusted_json(config_path)
    proof = config['proof']
    if (not all(type(proof.get(k)) is type(v) and proof[k] == v for k, v in REQUIRED_PROOF.items())
            or not SHA.fullmatch(proof.get('runtime_sha256', ''))
            or not re.fullmatch(r'sha256:[0-9a-f]{64}', config.get('image_id', ''))):
        raise ValueError('worker has no matching acceptance proof')
    run_directory = Path(config['control_dir'])
    if run_directory.is_symlink() or not run_directory.is_dir():
        raise PermissionError('missing private workspace run directory')
    active = threading.Lock()
    unhealthy = threading.Event()

    class ControlHandler(socketserver.BaseRequestHandler):
        def handle(self):
            stream = self.request
            stream.settimeout(5)
            try:
                scope = workspace_cgroup()
                authorize(stream, scope)
                command = receive_json(stream)
                if unhealthy.is_set():
                    return send_json(stream, {'state': 'error'})
                if command == {'op': 'probe'}:
                    return send_json(stream, {'state': 'ready', 'proof': proof})
                spec, token = command.get('spec'), command.get('token')
                if isinstance(token, str):
                    token = token.removesuffix('\n')
                if (set(command) != {'op', 'spec', 'token'} or command['op'] != 'run'
                        or not isinstance(spec, dict) or not request_is_valid(spec, proof['runtime_sha256'])
                        or not isinstance(token, str) or not TOKEN.fullmatch(token)):
                    return send_json(stream, {'state': 'rejected'})
                if not active.acquire(blocking=False):
                    return send_json(stream, {'state': 'busy'})
                try:
                    execute(stream, config, spec, token, lambda peer: authorize(peer, scope))
                except WorkerCleanupError:
                    unhealthy.set()
                    raise
                finally:
                    active.release()
            except (EOFError, OSError, ValueError, RuntimeError, subprocess.SubprocessError):
                try:
                    send_json(stream, {'state': 'error'})
                except OSError:
                    pass

    fd = os.open(run_directory, os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        invariant = os.fstat(fd)
        if invariant.st_uid != 0 or invariant.st_mode & 0o022:
            raise PermissionError('untrusted control socket directory')
        control = Path(f'/proc/self/fd/{fd}') / CONTROL_NAME
        if os.path.lexists(control):
            record = control.lstat()
            if not stat.S_ISSOCK(record.st_mode) or record.st_uid != UID:
                raise ValueError('unsafe control socket path')
            with socket.socket(socket.AF_UNIX) as existing:
                existing.settimeout(.5)
                try:
                    existing.connect(os.fspath(control))
                except ConnectionRefusedError:
                    control.unlink()
                else:
                    raise ValueError('control socket already active')
        with UnixServer(os.fspath(control), ControlHandler) as server:
            install_socket(server, control)
            initial = control.stat()
            try:
                server.serve_forever(poll_interval=.2)
            finally:
                current = control.lstat()
                if (current.st_dev, current.st_ino) == (initial.st_dev, initial.st_ino):
                    control.unlink()
    finally:
        os.close(fd)


def client_run(stream, root):
    spec = json.loads((root / 'request.json').read_text())
    token = (root / 'broker-key').read_text()
    def cancel(*_):
        try:
            stream.shutdown(socket.SHUT_WR)
        except OSError:
            pass

    signal.signal(signal.SIGTERM, cancel)
    send_json(stream, {'op': 'run', 'spec': spec, 'token': token})
    stream.settimeout(2030)
    status = receive_json(stream)
    if status.get('state') != 'finished':
        return 2
    if type(status.get('returncode')) is not int or not isinstance(status.get('files'), dict):
        return 2
    output = root / 'results' / spec['run_id']
    output.mkdir(mode=0o700)
    stream.settimeout(20)
    for name, size in status['files'].items():
        if name not in ARTIFACT_LIMITS or type(size) is not int or not 0 <= size <= ARTIFACT_LIMITS[name]:
            return 2
        with (output / name).open('xb') as file:
            remaining = size
            while remaining:
                chunk = read_exact(stream, min(remaining, 512 * 1024))
                file.write(chunk)
                remaining -= len(chunk)
    return status['returncode']


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('operation', choices=('probe', 'run', 'serve'))
    parser.add_argument('path', type=Path, nargs='?')
    args = parser.parse_args()
    if args.operation == 'serve':
        serve(args.path)
        return 0
    with socket.socket(socket.AF_UNIX) as stream:
        stream.settimeout(3)
        control = Path(__file__).resolve().parent / CONTROL_DIRECTORY / CONTROL_NAME
        stream.connect(os.fspath(control))
        if args.operation == 'run':
            return client_run(stream, args.path)
        send_json(stream, {'op': 'probe'})
        response = receive_json(stream)
        if response.get('state') != 'ready':
            return 2
        print(json.dumps(response['proof']))
        return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (EOFError, OSError, ValueError):
        raise SystemExit(2) from None
