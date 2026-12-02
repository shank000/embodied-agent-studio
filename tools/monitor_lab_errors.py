#!/usr/bin/env python3
"""Continuously record evaluation failures from mounted TierAct workspaces.

This monitor is intentionally independent of the web session.  It reads the
bounded lab job records from active Docker workspace volumes safely (refusing
symlinks, non-regular files, and files not owned by the guest workspace UID),
classifies new attempt failures (including repeats and previous_attempts), and
writes an append-only event log plus a rolling summary.
It never reads model prompts, credentials, run media, or simulator internals.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import time

VOLUME_ROOT = Path('/var/lib/docker/volumes')
VOLUME_PATTERN = 'tieract-data-*'
WORKSPACE_ID = re.compile(r'^tieract-data-([0-9a-f]{32})$')
JOB_FILENAME = re.compile(r'^job-[0-9a-f]{32}\.json$')
STATE_DIR = Path('/opt/tieract-models/logs')
EVENT_LOG = STATE_DIR / 'lab-errors.jsonl'
SUMMARY = STATE_DIR / 'lab-errors-summary.json'
SEEN = STATE_DIR / 'lab-errors-seen.json'
LOCK = STATE_DIR / 'lab-errors-monitor.lock'
EXPECTED_UID = 65532
MAX_ERROR = 4000
MAX_JOB_BYTES = 64 * 1024 * 1024
SUMMARY_HEARTBEAT_S = 300.0
FAILURE_STATUSES = frozenset({'failed', 'blocked', 'timed_out', 'interrupted', 'cancelled'})

_O_DIR_FLAGS = os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0) | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0)
_O_FILE_FLAGS = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0)

_FILE_CACHE: dict[tuple[str, str], tuple[int, int, int, int]] = {}
_LOG_CACHE: tuple[tuple[int, int, int] | None, dict[str, int], dict[str, int], int] = (None, {}, {}, 0)
_LAST_SUMMARY_KEY: tuple | None = None
_LAST_SUMMARY_WRITTEN = 0.0


def now():
    return datetime.now(timezone.utc).isoformat()


def classify(status, error, item):
    text = f'{error}\n{item.get("phase") or ""}\n{item.get("limit_reached") or ""}'.lower()
    if status == 'blocked':
        return 'blocked_environment'
    if '单任务墙钟预算' in text or status == 'timed_out' or 'max_wall_time' in text:
        return 'wall_clock_budget'
    if '无法把 chat completions 响应转换为 responses' in text:
        return 'provider_chat_conversion'
    if '策略动作执行超过 60 秒' in text or '等待策略动作执行回执超时' in text or 'policy_action_timeout' in text:
        return 'policy_action_timeout'
    if 'no usable temporary directory' in text:
        return 'tempdir_exhaustion'
    if 'backendprocesserror' in text:
        return 'simulator_crash'
    if ('poseaction' in text or 'validationerror' in text or 'validation error' in text
            or ('schema' in text and ('valid' in text or 'invalid' in text or '校验' in text))):
        return 'schema_validation'
    if ('502 bad gateway' in text or '504 gateway' in text or 'http 504' in text
            or 'status_code=504' in text
            or (re.search(r'\b504\b', text) and any(k in text for k in ('gateway', 'timeout', '上游', 'bad', 'error')))
            or 'connecttimeout' in text or 'remoteprotocolerror' in text or 'proxyerror' in text):
        return 'model_gateway'
    if 'resourceadmissionerror' in text or '资源等待' in text or '仿真子进程' in text:
        return 'resource_admission'
    if '机器人契约外' in text or 'mcp 服务' in text:
        return 'mcp_contract'
    if ('自主任务失败' in text or 'codex_cli' in text or 'harness' in text
            or 'context_policy_error' in text or 'run_codex_session' in text):
        return 'harness_session'
    if status == 'cancelled':
        return 'user_stop'
    if status == 'interrupted':
        return 'backend_restart'
    return 'unclassified'


def analysis(category):
    return {
        'provider_chat_conversion': '检查 Chat Completions -> Responses 回译是否覆盖原始 custom/func 工具参数。',
        'model_gateway': '检查上游连接、超时、502/504 网关异常、协议转换和重试边界；不要把未确认请求自动重放。',
        'resource_admission': '检查资源排队、容器内存/CPU、SDK 子进程退出码和主机余量。',
        'tempdir_exhaustion': '检查容器内 /tmp 与运行临时目录挂载、磁盘余量和残留临时目录清理。',
        'simulator_crash': '检查仿真子进程退出码、原生后端诊断日志与 GPU/内存资源余量。',
        'policy_action_timeout': '检查策略动作执行耗时、运动学/物理卡死和 60 秒动作回执超时阈值。',
        'schema_validation': '检查模型输出 JSON / PoseAction 字段校验规则与提示词格式约束。',
        'oversized_job_record': '单个作业记录超过监控读取上限；检查尝试数或附加证据体积。',
        'blocked_environment': '运行条件不足；保留阻塞原因，不要用研究后端结果冒充官方基准。',
        'wall_clock_budget': '预算耗尽属于未完成/限时，不是模型或仿真崩溃。',
        'mcp_contract': '检查 agent 暴露工具集合与 TierAct 机器人契约、MCP 授权范围。',
        'harness_session': '检查 Harness 版本、CLI 参数签名、模型协议、上下文策略和系统提示下发。',
        'backend_restart': '检查后端/容器重启、资源释放和运行中作业恢复。',
        'user_stop': '用户或控制器主动停止；保留部分证据，不自动重放。',
        'unclassified': '需要结合 run_id、events 和网关/原生日志进一步定位。',
    }.get(category, '需要结合 run_id、events 和网关/原生日志进一步定位。')


def safe_error(value):
    text = str(value or '')
    return text[:MAX_ERROR]


def load_seen():
    try:
        value = json.loads(SEEN.read_text(encoding='utf-8'))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def save_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(value, ensure_ascii=False, indent=2) + '\n'
    fd, temp_name = tempfile.mkstemp(dir=path.parent, prefix='.' + path.name + '-', suffix='.tmp')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as out:
            out.write(raw)
            out.flush()
            os.fsync(out.fileno())
        os.replace(temp_name, path)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)


def _open_dir_chain(root_path, components):
    """Open nested directories strictly without following symlinks at any component."""
    fd = os.open(root_path, _O_DIR_FLAGS)
    for part in components:
        try:
            next_fd = os.open(part, _O_DIR_FLAGS, dir_fd=fd)
        finally:
            os.close(fd)
        fd = next_fd
    return fd


def _read_safe_job(jobs_fd, filename, workspace, seen, events):
    """Open a guest workspace job file with O_NOFOLLOW|O_NONBLOCK + S_ISREG + UID check."""
    try:
        fd = os.open(filename, _O_FILE_FLAGS, dir_fd=jobs_fd)
    except OSError:
        return None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            return None
        if EXPECTED_UID is not None and info.st_uid != EXPECTED_UID:
            return None
        cache_key = (workspace, filename)
        cached = _FILE_CACHE.get(cache_key)
        if cached is not None and cached[:3] == (info.st_ino, info.st_mtime_ns, info.st_size):
            return ('cached', cached[3], info)
        if info.st_size > MAX_JOB_BYTES:
            job_id = filename[:-5] if filename.endswith('.json') else filename
            err_msg = f'Job record exceeds monitor limit ({info.st_size} > {MAX_JOB_BYTES} bytes).'
            identity = '|'.join((
                workspace, job_id, '', '__oversized__', '', 'oversized',
                hashlib.sha256(err_msg.encode('utf-8')).hexdigest(),
            ))
            added = 0
            if identity not in seen:
                event = {
                    'recorded_at': now(), 'workspace_id': workspace, 'job_id': job_id,
                    'job_created_at': None, 'job_status': 'unknown', 'kind': None,
                    'method_id': None, 'task_id': None, 'task_name': None, 'task_key': None,
                    'seed': None, 'repeat_index': None, 'archived_attempt': False,
                    'status': 'failed', 'phase': 'monitor', 'run_id': None,
                    'limit_reached': None, 'error': err_msg,
                    'category': 'oversized_job_record', 'analysis': analysis('oversized_job_record'),
                }
                seen[identity] = event['recorded_at']
                events.append(event)
                added = 1
            _FILE_CACHE[cache_key] = (info.st_ino, info.st_mtime_ns, info.st_size, 0)
            return ('oversized', added, info)
        with os.fdopen(os.dup(fd), 'rb') as stream:
            raw = stream.read(MAX_JOB_BYTES + 1)
        if len(raw) > MAX_JOB_BYTES:
            return None
        return ('data', raw, info)
    finally:
        os.close(fd)


def _record_attempt_event(workspace, job_id, job, item, seen, events, *, archived=False, archive_index=None):
    status = str(item.get('status') or 'unknown')
    error = safe_error(item.get('error'))
    if status not in FAILURE_STATUSES and not error:
        return 0
    repeat_index = item.get('repeat_index')
    err_hash = hashlib.sha256(error.encode('utf-8')).hexdigest()
    base_parts = (
        workspace, str(job_id), str(item.get('method_id') or ''),
        str(item.get('key') or item.get('task_id') or ''), str(item.get('seed') or ''),
        status, err_hash,
    )
    legacy_identity = '|'.join(base_parts)
    if archived:
        archive_tag = f'prev:{archive_index}:{item.get("archived_at") or ""}:{item.get("run_id") or ""}'
        identity = '|'.join((*base_parts, f'r{repeat_index or 1}', archive_tag))
    else:
        identity = '|'.join((*base_parts, f'r{repeat_index or 1}'))
    if identity in seen:
        return 0
    # Avoid duplicating pre-upgrade historical entries for repeat_index 1 / absent.
    if not archived and repeat_index in (None, 1) and legacy_identity in seen:
        return 0
    category = classify(status, error, item)
    event = {
        'recorded_at': now(), 'workspace_id': workspace, 'job_id': job_id,
        'job_created_at': job.get('created_at'), 'job_status': job.get('status'),
        'kind': job.get('kind'), 'method_id': item.get('method_id'),
        'task_id': item.get('task_id'), 'task_name': item.get('name'),
        'task_key': item.get('key'), 'seed': item.get('seed'),
        'repeat_index': repeat_index if type(repeat_index) is int else 1,
        'archived_attempt': archived,
        'status': status, 'phase': item.get('phase'), 'run_id': item.get('run_id'),
        'limit_reached': item.get('limit_reached'), 'error': error,
        'category': category, 'analysis': analysis(category),
    }
    seen[identity] = event['recorded_at']
    events.append(event)
    return 1


def collect_job_data(workspace, job_stem, raw_bytes, seen, events):
    try:
        job = json.loads(raw_bytes.decode('utf-8'))
    except (UnicodeDecodeError, ValueError, TypeError):
        return 0, 0
    if not isinstance(job, dict):
        return 0, 0
    job_id = job.get('id') or job_stem
    scanned = 0
    added = 0
    for item in job.get('attempts') or []:
        if not isinstance(item, dict):
            continue
        scanned += 1
        added += _record_attempt_event(workspace, job_id, job, item, seen, events, archived=False)
        for prev_index, previous in enumerate(item.get('previous_attempts') or []):
            if not isinstance(previous, dict):
                continue
            scanned += 1
            merged = {
                'method_id': previous.get('method_id', item.get('method_id')),
                'task_id': previous.get('task_id', item.get('task_id')),
                'name': previous.get('name', item.get('name')),
                'key': previous.get('key', item.get('key')),
                'seed': previous.get('seed', item.get('seed')),
                'repeat_index': previous.get('repeat_index', item.get('repeat_index')),
                **previous,
            }
            added += _record_attempt_event(
                workspace, job_id, job, merged, seen, events, archived=True, archive_index=prev_index
            )
    return scanned, added


def collect_job(workspace, path, seen, events):
    """Safe single-file entry point (O_NOFOLLOW|O_NONBLOCK + S_ISREG + UID)."""
    path = Path(path)
    try:
        fd = os.open(path, _O_FILE_FLAGS)
    except OSError:
        return 0, 0
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            return 0, 0
        if EXPECTED_UID is not None and info.st_uid != EXPECTED_UID:
            return 0, 0
        if info.st_size > MAX_JOB_BYTES:
            return 0, 0
        with os.fdopen(os.dup(fd), 'rb') as stream:
            raw = stream.read(MAX_JOB_BYTES + 1)
        if len(raw) > MAX_JOB_BYTES:
            return 0, 0
    finally:
        os.close(fd)
    return collect_job_data(workspace, path.stem, raw, seen, events)


def _iter_workspace_job_dirs():
    if not VOLUME_ROOT.is_dir():
        return
    try:
        entries = sorted(os.scandir(VOLUME_ROOT), key=lambda e: e.name)
    except OSError:
        return
    for entry in entries:
        match = WORKSPACE_ID.fullmatch(entry.name)
        if not match or entry.is_symlink() or not entry.is_dir(follow_symlinks=False):
            continue
        workspace = match.group(1)
        try:
            jobs_fd = _open_dir_chain(entry.path, ('_data', 'data', 'lab', 'jobs'))
        except OSError:
            continue
        yield workspace, jobs_fd


def _load_event_tallies():
    global _LOG_CACHE
    try:
        info = EVENT_LOG.stat()
        key = (info.st_ino, info.st_mtime_ns, info.st_size)
    except OSError:
        _LOG_CACHE = (None, {}, {}, 0)
        return {}, {}, 0
    if _LOG_CACHE[0] == key:
        return _LOG_CACHE[1], _LOG_CACHE[2], _LOG_CACHE[3]
    categories: dict[str, int] = {}
    statuses: dict[str, int] = {}
    recorded = 0
    try:
        lines = EVENT_LOG.read_text(encoding='utf-8').splitlines()[-10000:]
    except OSError:
        lines = []
    for line in lines:
        try:
            value = json.loads(line)
        except ValueError:
            continue
        if not isinstance(value, dict):
            continue
        recorded += 1
        cat = value.get('category', 'unclassified')
        st = value.get('status', 'unknown')
        categories[cat] = categories.get(cat, 0) + 1
        statuses[st] = statuses.get(st, 0) + 1
    _LOG_CACHE = (key, categories, statuses, recorded)
    return categories, statuses, recorded


def scan():
    global _LAST_SUMMARY_KEY, _LAST_SUMMARY_WRITTEN
    events = []
    seen = load_seen()
    jobs = 0
    attempts = 0
    workspaces = set()
    active_cache_keys = set()

    for workspace, jobs_fd in _iter_workspace_job_dirs():
        workspaces.add(workspace)
        try:
            names = sorted(name for name in os.listdir(jobs_fd) if JOB_FILENAME.fullmatch(name))
            for filename in names:
                cache_key = (workspace, filename)
                active_cache_keys.add(cache_key)
                outcome = _read_safe_job(jobs_fd, filename, workspace, seen, events)
                if outcome is None:
                    continue
                kind, payload, info = outcome
                jobs += 1
                if kind == 'cached':
                    attempts += payload
                elif kind == 'oversized':
                    continue
                else:
                    scanned, _added = collect_job_data(workspace, filename[:-5], payload, seen, events)
                    attempts += scanned
                    _FILE_CACHE[cache_key] = (info.st_ino, info.st_mtime_ns, info.st_size, scanned)
        except OSError:
            pass
        finally:
            os.close(jobs_fd)

    # Prune cache entries for deleted job files or removed volumes.
    for stale_key in list(_FILE_CACHE):
        if stale_key not in active_cache_keys:
            _FILE_CACHE.pop(stale_key, None)

    STATE_DIR.mkdir(parents=True, exist_ok=True)
    if events:
        with EVENT_LOG.open('a', encoding='utf-8') as stream:
            for event in events:
                stream.write(json.dumps(event, ensure_ascii=False, separators=(',', ':')) + '\n')
        save_json(SEEN, seen)

    categories, statuses, recorded = _load_event_tallies()
    summary = {
        'generated_at': now(), 'workspaces': len(workspaces), 'jobs': jobs,
        'attempts': attempts, 'new_events': len(events), 'recorded_events': recorded,
        'by_category': dict(sorted(categories.items())),
        'by_status': dict(sorted(statuses.items())),
        'latest': events[-20:],
    }
    summary_key = (
        summary['workspaces'], summary['jobs'], summary['attempts'],
        summary['recorded_events'], tuple(summary['by_category'].items()),
        tuple(summary['by_status'].items()),
    )
    monotonic_now = time.monotonic()
    should_write = (
        bool(events) or not SUMMARY.is_file()
        or summary_key != _LAST_SUMMARY_KEY
        or (monotonic_now - _LAST_SUMMARY_WRITTEN) >= SUMMARY_HEARTBEAT_S
    )
    if should_write:
        save_json(SUMMARY, summary)
        _LAST_SUMMARY_KEY = summary_key
        _LAST_SUMMARY_WRITTEN = monotonic_now
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--interval', type=float, default=30, help='seconds between scans')
    parser.add_argument('--once', action='store_true', help='scan once and exit')
    args = parser.parse_args()
    if args.interval < 5:
        parser.error('interval must be at least 5 seconds')
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    lock = LOCK.open('a+')
    try:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return 0
    previous_signature = None
    try:
        while True:
            summary = scan()
            signature = (
                summary['workspaces'], summary['jobs'], summary['attempts'],
                summary['recorded_events'], summary['new_events'],
            )
            if args.once or previous_signature is None or summary['new_events'] > 0 or signature != previous_signature:
                compact = {k: v for k, v in summary.items() if k != 'latest' or summary['new_events'] > 0}
                print(json.dumps(compact, ensure_ascii=False, separators=(',', ':')), flush=True)
                previous_signature = signature
            if args.once:
                return 0
            time.sleep(args.interval)
    finally:
        fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
        lock.close()


if __name__ == '__main__':
    raise SystemExit(main())
