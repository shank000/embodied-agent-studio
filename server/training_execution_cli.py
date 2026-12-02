"""Execute a bounded training data operation in the isolated workspace runner."""

import asyncio
import fcntl
import json
import os
from pathlib import Path
import signal
import sys

from .data_paths import data_path
from .training_capture import CollectionRequest, atomic_json, capture


async def run(body):
    root = Path(body['root']).resolve(strict=True)
    workspace_root = data_path()
    receipt = Path(body['receipt']).resolve()
    if not receipt.is_relative_to(root / 'operation-receipts') or receipt.name != 'receipt.json':
        raise ValueError('内部回执路径越界。')
    result = {'job_id': body['job_id'], 'submission_hash': body['submission_hash']}
    try:
        with (root / 'execution.lock').open('a+b') as lease:
            fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
            # Keep independent simulator and workspace-global app state isolated.
            private_runtime = receipt.parent / 'runtime'
            private_runtime.mkdir(mode=0o700, exist_ok=False)
            os.environ['EMBODI_DATA_ROOT'] = str(private_runtime)
            atomic_json(receipt.parent / 'started.json', {'job_id': body['job_id']})
            await execute(body, root, workspace_root, result)
    except BlockingIOError:
        result.update(status='failed', error='隔离训练运行器当前有未释放的租约。')
    except asyncio.CancelledError:
        result.update(status='cleanup_pending' if (root / 'cleanup-required').exists() else 'cancelled')
    except ValueError as error:
        result.update(status='failed', error=str(error)[:400])
    except Exception:
        result.update(status='failed', error='隔离作业执行失败，未发布产物。')
        raise
    finally:
        atomic_json(receipt, result)


async def execute(body, root, workspace_root, result):
    if body['kind'] == 'capture':
        loop = asyncio.get_running_loop()
        task = asyncio.create_task(capture(root, CollectionRequest(**body['input'])))
        loop.add_signal_handler(signal.SIGTERM, task.cancel)
        try:
            path = await task
        finally:
            loop.remove_signal_handler(signal.SIGTERM)
        report = json.loads((path / 'collection.json').read_text(encoding='utf-8'))
        result.update(collection_id=path.name, status=report['status'])
    elif body['kind'] == 'smolvla_train':
        from .training_policy_jobs import fit_once

        result.update(fit_once(root,workspace_root,body['job_id'],body['input']),status='completed')
    else:
        from .training_dataset import freeze_registered
        fields = body['input']
        path = freeze_registered(root, fields['project_id'], fields['train_sources'], fields['validation_sources'])
        result.update(dataset_id=path.name, status='completed')


if __name__ == '__main__':
    asyncio.run(run(json.load(sys.stdin)))
