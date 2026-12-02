"""Supported simulator identities and capabilities; importing never loads optional engines."""
from copy import deepcopy
from pathlib import Path, PurePosixPath
import importlib
import importlib.util
import json
import os
import sys
from threading import Lock
import time

from .backends.thor_runtime import native_platform_error

_CACHE_LOCK = Lock()
_IMPLEMENTED_CACHE: dict[str, bool] = {}
_DIST_GLOB_CACHE: dict[tuple[str, str, str], tuple[tuple, list[Path]]] = {}
_ROBODOJO_READINESS_CACHE: dict[tuple, tuple[float, dict]] = {}
_ROBODOJO_READINESS_TTL_S = 5.0


def _stat_sig(path: Path | None):
    if path is None:
        return None
    try:
        st = path.stat()
        return (st.st_size, st.st_mtime_ns)
    except OSError:
        return None


def _is_implemented(module: str) -> bool:
    with _CACHE_LOCK:
        cached = _IMPLEMENTED_CACHE.get(module)
    if cached is not None:
        return cached
    present = importlib.util.find_spec(f'{__package__}.backends.{module}') is not None
    with _CACHE_LOCK:
        _IMPLEMENTED_CACHE[module] = present
    return present


def _find_distributions(folder: Path, package: str) -> list[Path]:
    platform_key = 'win32' if sys.platform == 'win32' else 'posix'
    if platform_key == 'win32':
        site_dir = folder / 'Lib' / 'site-packages'
        sig = (_stat_sig(site_dir),)
        site_dirs = [site_dir] if sig[0] is not None else []
    else:
        lib_dir = folder / 'lib'
        lib_sig = _stat_sig(lib_dir)
        sig_parts = [lib_sig]
        site_dirs = []
        if lib_sig is not None:
            try:
                for child in sorted(lib_dir.iterdir()):
                    if child.name.startswith('python') and child.is_dir():
                        sp = child / 'site-packages'
                        sp_sig = _stat_sig(sp)
                        if sp_sig is not None:
                            sig_parts.append((child.name, sp_sig))
                            site_dirs.append(sp)
            except OSError:
                pass
        sig = tuple(sig_parts)
    cache_key = (str(folder), package, platform_key)
    with _CACHE_LOCK:
        cached = _DIST_GLOB_CACHE.get(cache_key)
        if cached is not None and cached[0] == sig:
            return list(cached[1])
    prefix = package + '-'
    distributions = []
    for sp in site_dirs:
        try:
            for entry in sp.iterdir():
                if entry.name.startswith(prefix) and entry.name.endswith('.dist-info'):
                    distributions.append(entry)
        except OSError:
            continue
    distributions.sort()
    with _CACHE_LOCK:
        if len(_DIST_GLOB_CACHE) >= 64:
            _DIST_GLOB_CACHE.clear()
        _DIST_GLOB_CACHE[cache_key] = (sig, distributions)
    return list(distributions)


def _cached_robodojo_readiness(readiness_fn, config, config_path):
    # Bypass cache whenever tests patch server.robodojo.readiness.
    if type(readiness_fn).__name__ != 'function' or getattr(readiness_fn, '__module__', None) != f'{__package__}.robodojo':
        return readiness_fn()
    python_path = Path(config['python']) if config and config.get('python') else None
    source_root = Path(config['source_root']) if config and config.get('source_root') else None
    key = (
        str(config_path),
        _stat_sig(config_path),
        _stat_sig(python_path),
        _stat_sig(source_root / '.git' / 'HEAD') if source_root else None,
        sys.platform,
    )
    now = time.monotonic()
    with _CACHE_LOCK:
        cached = _ROBODOJO_READINESS_CACHE.get(key)
        if cached is not None and now - cached[0] < _ROBODOJO_READINESS_TTL_S:
            return deepcopy(cached[1])
    status = readiness_fn()
    with _CACHE_LOCK:
        if len(_ROBODOJO_READINESS_CACHE) >= 16:
            _ROBODOJO_READINESS_CACHE.clear()
        _ROBODOJO_READINESS_CACHE[key] = (now, deepcopy(status))
    return status

ROOT = Path(__file__).resolve().parents[1]
EVALUATORS = {'mujoco': ('mujoco_privileged_state', 'task-evaluation-v2'),
              'mujoco4': ('mujoco_privileged_state', 'task-evaluation-v2'),
              'genesis': ('genesis_privileged_state', 'genesis-task-v1'),
              'maniskill': ('maniskill_official_evaluate', 'maniskill-task-v1'),
              'libero': ('libero_bddl_state', 'libero-bddl-v1'),
              'libero_pro': ('libero_pro_bddl_state', 'libero-pro-bddl-v1'),
              'alfworld': ('alfworld_native_task', 'alfworld-task-v1'),
              'alfworld_thor': ('alfworld_thor_native_task', 'alfworld-thor-task-v1'),
              'ai2thor': ('ai2thor_native_task', 'ai2thor-task-v1'),
              'isaac': ('isaaclab_newton_state', 'isaaclab-task-v1'),
              'isaacsim': ('isaacsim_privileged_state', 'isaaclab-task-v1'),
              'robocasa365': ('robocasa_official_state', 'robocasa365-task-v1'),
              'robodojo': ('robodojo_official_state', 'robodojo-task-v1'),
              'omnigibson': ('omnigibson_bddl_state', 'omnigibson-bddl-v1')}
RUNTIMES = {
    'mujoco4': ('mujoco_core', 'MuJoCo 4', 'mujoco4_backend', 'MuJoCo4Simulation', 'https://github.com/google-deepmind/mujoco/releases/tag/4.0.1'),
    'omnigibson': ('omnigibson', 'BEHAVIOR / OmniGibson', 'omnigibson_backend', 'OmniGibsonSimulation', 'https://behavior.stanford.edu/'),
    'robodojo': ('isaacsim', 'RoboDojo', 'robodojo_backend', 'RoboDojoSimulation', 'https://robodojo-benchmark.com/doc/usage/quick-evaluation/'),
    'robocasa365': ('robocasa', 'RoboCasa365', 'robocasa_backend', 'RoboCasaSimulation', 'https://robocasa.ai/'),
    'genesis': ('genesis_world', 'Genesis World', 'genesis_backend', 'GenesisSimulation', 'https://genesis-world.readthedocs.io/'),
    'maniskill': ('mani_skill', 'ManiSkill / SAPIEN', 'maniskill_backend', 'ManiSkillSimulation', 'https://maniskill.readthedocs.io/'),
    'libero': ('libero', 'LIBERO', 'libero_backend', 'LiberoSimulation', 'https://github.com/Lifelong-Robot-Learning/LIBERO'),
    'libero_pro': ('libero', 'LIBERO-Pro', 'libero_pro_backend', 'LiberoProSimulation', 'https://github.com/Zxy-MLlab/LIBERO-PRO'),
    'alfworld': ('alfworld', 'ALFWorld · 文字', 'alfworld_backend', 'ALFWorldSimulation', 'https://github.com/alfworld/alfworld'),
    'alfworld_thor': ('alfworld', 'ALFWorld · 视觉', 'alfworld_thor_backend', 'ALFWorldThorSimulation', 'https://github.com/alfworld/alfworld'),
    'ai2thor': ('ai2thor', 'AI2-THOR', 'thor_backend', 'ThorSimulation', 'https://ai2thor.allenai.org/'),
    'isaac': ('isaaclab', 'Isaac Lab / Newton', 'isaac_backend', 'IsaacSimulation', 'https://isaac-sim.github.io/IsaacLab/'),
    'isaacsim': ('isaacsim', 'Isaac Sim', 'isaac_backend', 'IsaacSimSimulation', 'https://docs.isaacsim.omniverse.nvidia.com/'),
}
COMMON = ['load', 'scene', 'reset', 'pause', 'step', 'control', 'home', 'stop',
          'instruction', 'observe', 'move_tcp', 'policy_chunk', 'checkpoint', 'restore',
          'replay_frame', 'settle', 'view', 'camera', 'speed', 'run_limits', 'verify_task',
          'render_suspend', 'select_robot']


def runtime_python(engine_id):
    if engine_id not in RUNTIMES:
        raise ValueError('该仿真后端尚未实现本地适配。')
    folder = ROOT / f'.venv-{engine_id}'
    if engine_id == 'libero_pro' and os.environ.get('TIERACT_WORKSPACE') == '1':
        folder = Path(os.environ['TIERACT_APP_ROOT']) / folder.name
    if engine_id == 'mujoco4' and os.environ.get('TIERACT_WORKSPACE') == '1':
        from .data_paths import data_path
        private_folder = data_path('.runtime', 'mujoco4')
        py_rel = 'Scripts/python.exe' if sys.platform == 'win32' else 'bin/python'
        if (private_folder / py_rel).is_file():
            folder = private_folder
        elif os.environ.get('TIERACT_APP_ROOT'):
            app_folder = Path(os.environ['TIERACT_APP_ROOT']) / folder.name
            if (app_folder / py_rel).is_file():
                folder = app_folder
            else:
                folder = private_folder
        else:
            folder = private_folder
    return folder / ('Scripts/python.exe' if sys.platform == 'win32' else 'bin/python')


def runtime_info(engine_id):
    if engine_id == 'omnigibson':
        from .omnigibson import readiness, runtime_config, runtime_identity
        status = readiness()
        config = runtime_config() or {}
        return {**config, **runtime_identity(config), 'kind': 'native', 'installed': bool(config and Path(config['python']).is_file()),
                'dependencies_ready': status['ready'],
                'version': runtime_identity(config)['source_ref'] if config else None, 'readiness': status}
    if engine_id == 'robodojo':
        from .robodojo import readiness, runtime_config, runtime_config_path
        config = runtime_config() or {}
        status = _cached_robodojo_readiness(readiness, config, runtime_config_path())
        profile = config.get('profile', 'official-5.1')
        return {**config, 'kind': config.get('kind', 'native'), 'installed': bool(config and Path(config['python']).is_file()),
                'dependencies_ready': status['ready'],
                'profile': profile, 'benchmark_equivalent': profile == 'official-5.1',
                'isaacsim_version': '6.2.0' if profile == 'isaacsim62-research' else '5.1.0',
                'version': ('6.2.0 / experimental research' if profile == 'isaacsim62-research' else '5.1.0') if status['ready'] else None, 'readiness': status}
    python = runtime_python(engine_id)
    marker = ROOT / f'.venv-{engine_id}' / 'runtime.json'
    if marker.is_file():
        value = json.loads(marker.read_text(encoding='utf-8-sig'))
        if not isinstance(value, dict) or any(key in value and type(value[key]) is not bool for key in ('validated', 'assets_ready')):
            raise ValueError('运行环境配置须为对象，validated 与 assets_ready 须为布尔值。')
        if value.get('kind') != 'wsl' or sys.platform != 'win32':
            raise ValueError('运行环境配置仅支持 Windows 上的固定 WSL 解释器。')
        distro, executable = value.get('distribution'), value.get('python')
        if (not isinstance(distro, str) or not distro or len(distro) > 100 or distro.startswith('-')
                or any(c in distro for c in '\r\n\x00') or not isinstance(executable, str)
                or not executable.startswith('/') or any(c in executable for c in '\r\n\x00')
                or PurePosixPath(executable).name not in ('python', 'python3', 'python3.11', 'python3.12')):
            raise ValueError('WSL 运行环境须提供发行版名称与绝对 Python 路径。')
        return {**value, 'installed': value.get('validated') is True and value.get('assets_ready') is True}
    folder = python.parent.parent
    package = RUNTIMES[engine_id][0]
    distributions = _find_distributions(folder, package)
    config = folder/'pyvenv.cfg'
    if sys.platform == 'win32' and python.is_file() and config.is_file():
        settings = dict(line.split('=', 1) for line in config.read_text(encoding='utf-8-sig').splitlines() if '=' in line)
        home = next((value.strip() for key, value in settings.items() if key.strip() == 'home'), '')
        if home and not (Path(home)/'python.exe').is_file():
            raise ValueError(f'{engine_id} 的 Python 基础解释器已失效：{home}。请修复 {config} 中的 home 或按安装文档重建独立环境；现有包目录不代表解释器可运行。')
    info = {'kind': 'native', 'python': str(python), 'installed': python.is_file() and bool(distributions),
            'version': distributions[-1].name.removeprefix(package+'-').removesuffix('.dist-info') if distributions else None}
    if engine_id == 'libero_pro':
        from .backends.libero_backend import source_revision
        from .backends.libero_pro_catalog import ASSET_DIR, DEFAULT_SCENE, SOURCE_REVISION, read_asset_index, task_ready
        root = folder / ASSET_DIR
        source = source_revision(folder / 'src/libero/libero/libero')
        ready = bool(info['installed'] and source == SOURCE_REVISION
                     and task_ready(root, read_asset_index(root), DEFAULT_SCENE, 0))
        reason = '需安装独立的 LIBERO-Pro 固定版本源码和官方扰动资产，见 docs/libero.md。'
        info.update(dependencies_ready=ready, source_commit=source,
                    readiness={'ready': ready, 'message': None if ready else reason})
    if engine_id in ('ai2thor', 'alfworld_thor') and (error := native_platform_error()):
        info.update(dependencies_ready=False, platform_error=error,
                    readiness={'ready': False, 'message': error,
                               'checks': [{'label': '官方 Unity 可执行文件架构', 'status': 'unsupported',
                                           'detail': '要求 x86_64 Linux；当前为 ARM64 Linux。'}]})
    return info


def runtime_command(engine_id, generation_base=0, python_path=None, runtime_script=None):
    script = runtime_script or ROOT/'server'/'backends'/'runtime.py'
    if python_path is not None:
        python = Path(python_path)
        if not python.is_file(): raise ValueError(f'未找到独立 Python 环境：{python}。请按 docs/simulators.md 安装后再加载。')
        return [str(python), '-u', str(script), '--engine', engine_id,
                '--generation-base', str(generation_base)]
    value = runtime_info(engine_id)
    if value.get('platform_error'):
        raise ValueError(value['platform_error'])
    if engine_id == 'omnigibson' and value['installed']:
        from .omnigibson import probe_runtime_cached, readiness, runtime_config
        config = runtime_config()
        status = readiness({**config, 'probe': probe_runtime_cached(config)})
        value = {**value, 'installed': status['ready'], 'dependencies_ready': status['ready'], 'readiness': status}
    if not value.get('dependencies_ready', value['installed']) or not value['installed']:
        if engine_id == 'omnigibson':
            missing = [item['label'] + '：' + item['detail'] for item in value['readiness']['checks'] if item['status'] != 'passed']
            raise ValueError('OmniGibson 原生运行尚未就绪：' + '；'.join(missing) + '。请按 docs/omnigibson.md 准备独立运行环境。')
        if engine_id == 'robodojo':
            missing = [item['label'] for item in value['readiness']['checks'] if item['status'] != 'passed']
            raise ValueError('RoboDojo 原生运行尚未就绪：'+ '、'.join(missing) + '。请按 docs/robodojo.md 在 Linux GPU 主机配置运行时；当前环境保持不变。')
        raise ValueError(f'未找到 {RUNTIMES[engine_id][1]} 独立运行环境。请按 docs/simulators.md 安装并完成资源准备。')
    arguments = ['--engine', engine_id, '--generation-base', str(generation_base)]
    if value['kind'] == 'wsl':
        root = ROOT.resolve()
        if len(root.drive) != 2 or root.drive[1] != ':': raise ValueError('WSL 运行需要本机盘符下的工作区。')
        linux_root = '/mnt/' + root.drive[0].lower() + root.as_posix()[2:]
        return ['wsl.exe', '--distribution', value['distribution'], '--cd', linux_root, '--exec',
                value['python'], '-u', '-m', 'server.backends.runtime', *arguments]
    return [value['python'], '-u', str(script), *arguments]


def backend_identity(engine_id='mujoco', version=None):
    if engine_id not in EVALUATORS:
        raise ValueError('未知或未经适配的仿真后端。')
    if version is None and engine_id == 'mujoco':
        import mujoco
        version = mujoco.__version__
    source, evaluator = EVALUATORS[engine_id]
    discrete = engine_id in ('alfworld', 'alfworld_thor', 'ai2thor')
    capabilities = (['load','scene','reset','pause','stop','instruction','environment_action','observe','verify_task',
                     'run_limits','checkpoint','restore','replay_frame','render_suspend'] if discrete else
                    COMMON + (['demo', 'flags', 'gravity', 'drop'] if engine_id in ('mujoco', 'mujoco4') else []))
    if engine_id in ('libero', 'libero_pro', 'robocasa365', 'robodojo', 'omnigibson'):
        module = importlib.import_module('.backends.'+RUNTIMES[engine_id][2], __package__)
        capabilities = list(module.CAPABILITIES)
    return {'engine_id': engine_id, 'engine_version': version,
            'evaluator_source': source, 'evaluator_version': evaluator,
            'state_schema': {'ai2thor': 'ai2thor-integration-v2', 'alfworld_thor': 'alfworld-thor-lowlevel-v1', 'robodojo':'robodojo-interactive-v1'}.get(engine_id, f'{engine_id}-integration-v1'),
            'control_frame': None if discrete or engine_id == 'omnigibson' else 'world_z_up_m_wxyz',
            'action_mode': 'native' if engine_id == 'omnigibson' else ('text' if engine_id == 'alfworld' else 'discrete') if discrete else 'tcp_pose',
            'capabilities': capabilities,
            **({'camera_names': ['head', 'left_wrist', 'right_wrist']} if engine_id == 'robodojo' else {})}


def supported_catalog(engine_id='mujoco'):
    from .simulation import MODELS
    from .scenes import SCENES, TASKS
    if engine_id not in EVALUATORS: raise ValueError('未知仿真后端。')
    if engine_id in ('mujoco', 'mujoco4'): return MODELS, SCENES, TASKS
    if engine_id == 'libero':
        from .backends.libero_catalog import catalog, MODELS as libero_models
        scenes, tasks = catalog()
        return libero_models, scenes, tasks
    if engine_id == 'libero_pro':
        from .backends.libero_catalog import MODELS as libero_models
        from .backends.libero_pro_catalog import ASSET_DIR, catalog
        scenes, tasks = catalog(runtime_python(engine_id).parent.parent / ASSET_DIR)
        return libero_models, scenes, tasks
    if engine_id == 'robocasa365':
        from .backends.robocasa_catalog import MODELS, SCENES, TASKS
        return MODELS, SCENES, TASKS
    if engine_id == 'omnigibson':
        from .backends.omnigibson_catalog import catalog
        return catalog()
    if engine_id == 'robodojo':
        from .backends.robodojo_backend import runtime_catalog
        return runtime_catalog()
    if engine_id != 'genesis':
        module = importlib.import_module('.backends.'+RUNTIMES[engine_id][2], __package__)
        return module.MODELS, module.SCENES, module.TASKS
    scenes = {'tabletop': SCENES['tabletop']}
    return {'panda': MODELS['panda']}, scenes, {key: TASKS[key] for key in scenes['tabletop']['tasks']}


def validate_selection(engine_id, robot, scene_id, task_id):
    models, scenes, tasks = supported_catalog(engine_id)
    if robot not in models: raise ValueError(f'{engine_id} 当前不支持机械臂 {robot}。')
    if scene_id not in scenes: raise ValueError(f'{engine_id} 当前不支持场景 {scene_id}。')
    if task_id not in scenes[scene_id]['tasks']: raise ValueError('当前场景不支持该任务。')
    for item in (scenes[scene_id], tasks[task_id]):
        if item.get('supported') is False:
            raise ValueError(item.get('reason') or '当前运行环境暂不支持此任务。')


def catalog(active='mujoco', session_id=None):
    import mujoco
    from .runtime_health import read as runtime_evidence
    values = [
        {'id': 'mujoco', 'name': 'MuJoCo', 'version': mujoco.__version__, 'implemented': True,
         'installed': True, 'dependencies_ready': True, 'status': 'unverified', 'description': '现有完整机械臂、复杂场景、多臂和任务评价。',
         'requirements': '工作台主 Python 环境', 'docs': 'https://mujoco.readthedocs.io/'},
    ]
    descriptions = {
        'mujoco4': ('独立 MuJoCo 4.0.1，启用预测接触，支持现有机器人与多阶段操作任务。', '独立运行环境；3.x 与 4.x 的状态、回放及测评结果分别记录。'),
        'omnigibson': ('BEHAVIOR 家庭任务、R1Pro 移动双臂、原生相机与 BDDL 目标评价；通过真实控制动作执行。', '独立 BEHAVIOR v3.9.4 / Python 3.11 / Isaac Sim 5.1；至少 32 GB 内存、16 GB 显存及官方资产。配置与验收见 docs/omnigibson.md。'),
        'robodojo': ('官方双 ARX X5 任务、原生三相机与任务评价；交互研究与官方批量评测分别记录。', '独立 Linux GPU / Isaac Sim 5.1 / 官方配套 IsaacLab、CuRobo 与资产。配置见 docs/robodojo.md；原生验收尚待运行环境。'),
        'robocasa365': ('官方 65 项原子与 300 项复合厨房任务；移动 PandaOmron、三相机和原生成功判据。', '独立 Python 3.11 .venv-robocasa365；需准备所选场景与物品资产，详见 docs/robocasa365.md。'),
        'genesis': ('原生 Genesis 物理、Panda、三相机与 IK；桌面三项任务。', '独立 .venv-genesis；首次加载编译物理内核。'),
        'maniskill': ('官方 PickCube / PushCube；SAPIEN/PhysX、原生图像和官方成功判据。', '独立 .venv-maniskill；Windows CPU 物理 + Vulkan，Linux 可用 GPU。'),
        'libero': ('含 LIBERO-Long（LIBERO-10）的五套任务、Panda 与 BDDL 成功判据。', '独立 .venv-libero，准备官方任务、初态与场景资产，无需演示训练集。'),
        'libero_pro': ('LIBERO-PRO 1.0 官方预制语言、物体、位置及任务扰动。', '独立 .venv-libero_pro，安装固定源码与配对 BDDL 和初态资产，见 docs/libero.md。'),
        'alfworld': ('官方 ALFWorld / TextWorld 家务任务；文字观察与可执行命令。', 'Linux/macOS；本机 Windows 通过已配置的 Ubuntu WSL 运行。文字画面不冒充三维相机。'),
        'alfworld_thor': ('官方 ALFWorld 视觉任务；THOR 三维房间、第一人称画面与原生任务判据。', '独立 Python 3.11 与官方 AI2-THOR 2.1；WSL 使用独立 Xvfb 后台显示。相同种子对应文字模式的同一官方回合。'),
        'ai2thor': ('官方 Unity 房间、视觉导航与物体交互，依据 Unity 元数据验收。', 'Ubuntu WSL 使用独立 Xvfb 后台显示运行官方 Linux Unity；首次加载需下载官方构建。'),
        'isaac': ('Isaac Lab / Newton 机器人场景、原生控制与相机；独立运行无需完整 Isaac Sim。', '独立 Python 3.12 .venv-isaac；CUDA 与显卡驱动须匹配所选物理和相机。'),
        'isaacsim': ('Isaac Lab 的 Isaac Sim 物理与渲染路径；与 Newton 单独记录。', '独立 .venv-isaacsim；完整 Isaac Sim 需满足官方硬件条件并手动完成 EULA。'),
    }
    for engine_id, (_, name, module, _, docs) in RUNTIMES.items():
        error = None
        try: info = runtime_info(engine_id)
        except (ValueError, OSError) as exc: info = {'installed': False, 'version': None}; error = str(exc)
        if info.get('platform_error'):
            error = info['platform_error']
        implemented = _is_implemented(module)
        installed = bool(info['installed'])
        description, requirement = descriptions[engine_id]
        if info.get('benchmark_equivalent') is False:
            requirement = (f'当前使用 Isaac Sim {info["isaacsim_version"]} 交互研究兼容配置（{info["profile"]}）；'
                           '原官方 5.1 运行时保留，两个版本的结果须分别报告。')
        dependencies_ready = bool(info.get('dependencies_ready', installed))
        values.append({'id': engine_id, 'name': name, 'version': info.get('version'),
                       'implemented': implemented, 'installed': installed,
                       'dependencies_ready': dependencies_ready,
                       'status': 'unsupported' if info.get('platform_error') else 'unavailable' if error else 'unverified' if implemented and dependencies_ready else 'not_ready' if installed or engine_id == 'omnigibson' else 'not_installed',
                       'description': description, 'requirements': requirement, 'docs': docs,
                       'runtime_kind': info.get('kind'), 'error': error,
                       **({key: info[key] for key in ('profile', 'source_commit', 'isaacsim_version', 'benchmark_equivalent') if key in info}),
                       'runtime_validation': runtime_evidence(engine_id, info),
                       **({'readiness': info['readiness']} if 'readiness' in info else {})})
    for item in values:
        if item['implemented']:
            try:
                models, scenes, _ = supported_catalog(item['id'])
                item.update(models=list(models), scenes=list(scenes), capabilities=backend_identity(item['id'])['capabilities'])
            except (ValueError, OSError) as exc:
                # One invalid runtime/catalog must not hide the other environments.
                item.update(models=[], scenes=[], capabilities=[], dependencies_ready=False,
                            status='unavailable', error=str(exc))
        else:
            item.update(models=[], scenes=[], capabilities=[])
    values[0]['runtime_validation'] = runtime_evidence('mujoco')
    for item in values:
        validation = item['runtime_validation']
        item['loadable'] = bool(item['implemented'] and item['dependencies_ready'] and item['status'] != 'unavailable')
        if item['loadable']:
            item['status'] = {'succeeded': 'available', 'failed': 'runtime_failed'}.get(validation['outcome'], 'unverified')
        if validation['outcome'] == 'failed' and not item.get('error'):
            item['error'] = validation.get('error')
        item['integration'] = {
            'mode': 'interactive_research',
            'native_validation': validation['outcome'] if validation['outcome'] != 'unverified' else 'runtime_preflight_only' if item['dependencies_ready'] else 'not_recorded',
            'note': '运行记录仅覆盖注明的验收范围，不代表全部任务通过；更新运行时后须重新加载验证。',
            'limitations': (['交互研究不生成官方榜单分数。', '仅原生相机预设；不支持自由视角、物理检查点恢复或配对回放。',
                             '原生首帧、动作与终局的验收范围以运行记录为准。'] if item['id'] == 'robodojo' else
                            ['原生场景、动作及 BDDL 评价的验收范围以运行记录为准。',
                             '任务目录不代表全部任务已验收；控制模式固定为原生物理动作，不自动改用符号原语。',
                             '检查点能力以当前后端声明为准；不宣称任意物体转换场景可精确恢复。'] if item['id'] == 'omnigibson' else
                            ['文字环境没有三维相机。'] if item['id'] == 'alfworld' else [])}
        if item['id'] == 'robodojo':
            item['benchmark_entry'] = True
    return {'active': active, 'session_id': session_id, 'backends': values}
