"""Wait for trusted admission, then exec the original command without changing PID.

Only fixed kind/engine crosses the UDS. No command, workspace ID, token, or PID is
sent to the root launcher; SO_PEERCRED supplies the actual process identity.
"""
import argparse
import json
import os
from pathlib import Path
import socket
import signal
import secrets
import select
import sys
import time

SOCKET = '/run/tieract-admission/native.sock'


def wait_for_parent_ack(launch_id, *, timeout=30):
    """Read only this acknowledgement; leave later SDK RPC bytes untouched.

    A root grant reserves resources, but never authorizes this wrapper to race
    its parent's cancel decision. EOF, invalid ACK and deadline fail closed.
    """
    deadline = time.monotonic() + timeout
    fd = sys.stdin.fileno()
    raw = bytearray()
    while len(raw) <= 256:
        remaining = deadline - time.monotonic()
        if remaining <= 0 or not select.select([fd], [], [], max(0, remaining))[0]:
            raise TimeoutError('父进程未确认原生启动；SDK未执行。')
        byte = os.read(fd, 1)
        if not byte:
            raise RuntimeError('父进程确认通道已关闭；SDK未执行。')
        if byte == b'\n':
            if json.loads(raw) != {'resource_launch_ack': launch_id}:
                raise RuntimeError('父进程启动确认无效；SDK未执行。')
            return
        raw.extend(byte)
    raise RuntimeError('父进程启动确认过长；SDK未执行。')


def request(kind, engine, *, on_wait=None, timeout=90, clock=time.monotonic):
    deadline = clock()+timeout
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as client:
        client.settimeout(min(10,timeout))
        client.connect(SOCKET)
        client.sendall(json.dumps({'kind':kind,'engine':engine}).encode()+b'\n')
        buffered=b''; waiting=None
        while True:
            remaining=deadline-clock()
            if remaining<=0: raise TimeoutError('可信资源审核响应超时；原命令未执行。')
            if b'\n' not in buffered:
                client.settimeout(min(2,remaining))
                try: chunk=client.recv(16385-len(buffered))
                except socket.timeout:
                    if waiting is not None and on_wait: on_wait(waiting)
                    continue
                if not chunk: raise RuntimeError('资源调度连接提前关闭；原命令未执行。')
                buffered+=chunk
                if len(buffered)>16384: raise RuntimeError('资源调度返回过长响应。')
                if b'\n' not in buffered: continue
            raw,buffered=buffered.split(b'\n',1)
            value=json.loads(raw)
            if not isinstance(value,dict) or value.get('ok') is not True:
                raise RuntimeError(value.get('detail') if isinstance(value,dict) else '可信资源调度响应无效。')
            result=value.get('result')
            if not isinstance(result,dict) or result.get('status') not in ('waiting','granted'):
                raise RuntimeError('资源调度状态无效。')
            pending=value.get('pending',False)
            if type(pending) is not bool or pending and result['status']!='waiting':
                raise RuntimeError('资源调度等待状态无效。')
            if not pending: return result
            waiting=result
            if on_wait: on_wait(waiting)


def wait_for_admission(kind,engine,*,protocol=False,timeout=1800,call=None,clock=time.monotonic,sleep=time.sleep):
    pid=os.getpid()
    start=int(Path('/proc/self/stat').read_text().rsplit(')',1)[1].split()[19])
    root=Path(os.environ['EMBODI_DATA_ROOT']).resolve()
    folder=(root/'.runtime/resource-wait').resolve()
    if not folder.is_relative_to(root): raise ValueError('Resource status directory escapes workspace')
    folder.mkdir(parents=True,exist_ok=True,mode=0o700)
    path=folder/f'{pid}-{start}.json';pending=path.with_suffix('.pending')
    began=clock()
    def publish_wait(result):
        if protocol:
            print(json.dumps({'resource_admission':result},ensure_ascii=False),flush=True)
        value={**result,'_pid':pid,'_process_start':start}
        fd=os.open(pending,os.O_WRONLY|os.O_CREAT|os.O_TRUNC|os.O_NOFOLLOW,0o600)
        with os.fdopen(fd,'w',encoding='utf-8') as stream: json.dump(value,stream,ensure_ascii=False)
        os.replace(pending,path)
        if not protocol:
            print('TierAct resource wait: '+result.get('reason','等待重型资源。'),file=sys.stderr,flush=True)

    def remaining():
        left=timeout-(clock()-began)
        if left<=0: raise TimeoutError('重型资源等待超时；原命令未执行，请稍后显式重试。')
        return left
    try:
        while True:
            left=remaining()
            result=(call(kind,engine) if call else request(kind,engine,on_wait=publish_wait,timeout=min(90,left)))
            remaining()  # A grant arriving after the overall deadline cannot exec.
            if result['status']=='granted':
                if protocol:
                    publish_wait({'status':'waiting','resource':'heavy','code':'launch_confirmation',
                                  'reason':'资源已获配，等待启动确认。'})
                    launch_id = secrets.token_hex(16)
                    print(json.dumps({'resource_admission':{**result,'ack_required':True,
                                                           'launch_id':launch_id}},ensure_ascii=False),flush=True)
                    wait_for_parent_ack(launch_id, timeout=min(30, remaining()))
                    remaining()
                return result
            publish_wait(result)
            sleep(min(2,remaining()))
    finally:
        path.unlink(missing_ok=True);pending.unlink(missing_ok=True)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--kind',choices=('native','code'),required=True)
    parser.add_argument('--engine',choices=('omnigibson','robodojo','isaacsim','isaac','code'),required=True)
    parser.add_argument('--protocol',action='store_true')
    parser.add_argument('--parent-ack',action='store_true')
    parser.add_argument('command',nargs=argparse.REMAINDER)
    args=parser.parse_args()
    if args.protocol != args.parent_ack:
        parser.error('Native protocol requires --protocol and --parent-ack together')
    command=args.command[1:] if args.command[:1]==['--'] else args.command
    if not command: raise ValueError('Missing owned command')
    try:
        def terminate(signum, frame): raise SystemExit(128+signum)
        previous=signal.signal(signal.SIGTERM,terminate)
        try: wait_for_admission(args.kind,args.engine,protocol=args.protocol)
        finally: signal.signal(signal.SIGTERM,previous)
        os.execvpe(command[0],command,os.environ)
    except Exception as exc:
        print(f'TierAct resource admission failed before execution: {exc}',file=sys.stderr,flush=True)
        return 75


if __name__=='__main__':raise SystemExit(main())
