"""Execute a frozen graph against a private native MuJoCo instance."""
from copy import deepcopy
import hashlib
import math
from pathlib import Path
import random
import time

from .actions import PoseAction
from .harness_workflow_graph import MODULES, HarnessGraph, check_graph, formula, module_params, parse_formula
from .lab_store import digest
from .research import evaluation_contract
from .runlog import RunLog
from .scenes import TASKS
from .task_verification import environment_success, public_feedback, trusted_evaluation
from tools.harnesspai_episode import ProgramContext


ENVIRONMENT = {'engine': 'mujoco', 'robot': 'panda', 'scene': 'tabletop', 'task': 'reach_up'}
BIAS_M = .002


class Stopped(RuntimeError):
    pass


class EpisodeContext(ProgramContext):
    def __init__(self, simulation, log, budget, cancelled, bias):
        super().__init__(simulation, log, budget)
        self.cancelled = cancelled
        self.completed_actions = 0
        self.bias = bias
        self.actuation_error = [0., 0., 0.]

    def _check_cancel(self):
        if self.cancelled.is_set():
            raise Stopped('用户停止了仿真验证。')
        if time.monotonic() >= self._job['episode_deadline']:
            raise TimeoutError('达到墙钟时间预算。')

    def move_tcp(self, pose):
        self._check_cancel()
        receipt = public_feedback(super().move_tcp(pose))
        self.completed_actions += 1
        measured = [value+offset for value, offset in zip(receipt['tcp']['position_m'], self.bias)]
        receipt['tcp']['position_m'] = measured
        self.actuation_error = [requested-achieved for requested, achieved in zip(pose['position_m'], measured)]
        return receipt


def execution_contract():
    root = Path(__file__).resolve().parents[1]
    files = ('server/harness_workflow_graph.py', 'server/harness_workflow_execution.py',
             'server/harness_workflow.py', 'tools/harnesspai_episode.py')
    return {'scope': ENVIRONMENT, 'evaluation': evaluation_contract(),
            'observation': 'tcp_world_pose_and_gripper_independent_from_evaluator',
            'disturbance': {'position_bias_world_m': BIAS_M, 'version': 1},
            'runtime_files': {name: hashlib.sha256((root/name).read_bytes()).hexdigest() for name in files}}


def check_environment():
    from .simulators import validate_selection
    validate_selection(ENVIRONMENT['engine'], ENVIRONMENT['robot'], ENVIRONMENT['scene'], ENVIRONMENT['task'])
    return execution_contract()


def public_state(observation, initial, ctx, step):
    noise = ctx.bias
    return {'current': [value + offset for value, offset in zip(observation['tcp']['position_m'], noise)],
            'initial': [value + offset for value, offset in zip(initial['tcp']['position_m'], noise)],
            'quaternion_wxyz': initial['tcp']['quaternion_wxyz'],
            'gripper_open': observation['gripper']['target_open_fraction'],
            'translation_limit_m': observation['limits']['translation_per_round_m'], 'round': step,
            'actuation_error_m': ctx.actuation_error}


def goal(observation, delta, duration_s, grip=None):
    return {'position_m': [pos + shift for pos, shift in zip(observation['initial'], delta)],
            'quaternion_wxyz': observation['quaternion_wxyz'],
            'gripper_open': observation['gripper_open'] if grip is None else grip,
            'duration_s': duration_s}


def adapt(observation, target, limit_m, feedback_gain):
    correction = [feedback_gain * min(.008, max(-.008, value)) for value in observation['actuation_error_m']]
    delta = [t + c - p for t, c, p in zip(target['position_m'], correction, observation['current'])]
    distance = math.sqrt(sum(value * value for value in delta))
    limit = min(limit_m, observation['translation_limit_m'])
    scale = min(1., limit / distance) if distance else 1.
    pose = PoseAction.model_validate({
        **target, 'status': 'move', 'frame': 'world',
        'position_m': [p + scale * d for p, d in zip(observation['current'], delta)],
        'explanation': '按声明的世界坐标末端目标执行，保留本轮位姿限制。',
    }).model_dump(mode='json', exclude_none=True)
    return {'command': pose, 'goal_m': target['position_m']}


def node_outputs(node, incoming, observation, ctx, compiled):
    params = module_params(node)
    module = node.module
    if module in ('observe', 'observe_rgb'):
        return {'state': observation}
    if module in ('relative_goal', 'observe_goal'):
        state = observation if module == 'observe_goal' else incoming['state']
        target = goal(state, [params[axis] for axis in ('dx', 'dy', 'dz')], params['duration_s'])
        return {'state': state, 'goal': target} if module == 'observe_goal' else {'goal': target}
    if module == 'formula_goal':
        state = incoming['state']
        values = formula(compiled[node.id], state['current'], state['initial'], state['gripper_open'], state['round'])
        return {'goal': goal(state, values[:3], values[4], values[3])}
    if module == 'goal_offset':
        target = deepcopy(incoming['goal'])
        target['position_m'][2] += params['dz']
        return {'goal': target}
    if module == 'adapter':
        return {'pose': adapt(incoming['state'], incoming['goal'], params['limit_m'], params['feedback_gain'])}
    if module == 'execute':
        command = incoming['pose']
        receipt = ctx.move_tcp(command['command'])
        return {'receipt': {**receipt, 'goal_m': command['goal_m']}}
    receipt = incoming['receipt']
    error_m = math.dist(receipt['tcp']['position_m'], receipt['goal_m'])
    return {'again': error_m > params['tolerance_m'], 'residual_m': error_m}


def _log_step(log, ctx, graph, order, inputs, compiled, observation, step, progress):
    nodes = {node.id: node for node in graph.nodes}
    values = {}
    for key in order:
        ctx._check_cancel()
        node = nodes[key]
        spec = MODULES[node.module]
        incoming = {port: values[origin][output] for port in spec['inputs']
                    for origin, output in [inputs[key, port]]}
        before = time.monotonic()
        log.write('harness_node_start', {'node': key, 'module': node.module, 'round': step})
        progress({'node': key, 'round': step})
        try:
            result = node_outputs(node, incoming, observation, ctx, compiled)
        except Exception as exc:
            evidence = {'node': key, 'module': node.module, 'round': step,
                        'elapsed_s': time.monotonic()-before, 'error': str(exc)}
            log.write('harness_node', evidence)
            progress({'event': evidence})
            raise
        evidence = {'node': key, 'module': node.module, 'round': step,
                    'elapsed_s': time.monotonic()-before, 'input': incoming, 'output': result}
        log.write('harness_node', evidence)
        progress({'event': evidence})
        values[key] = result
    return any(value.get('again') is True for value in values.values())


def run_episode(method, seed, disturbance, limits, cancelled, progress, *, video=False):
    from .simulation import Simulation
    started = time.monotonic()
    deadline = started + limits.max_wall_time_s
    graph = HarnessGraph.model_validate(method['recipe']['harness_graph'])
    problems, order, inputs = check_graph(graph)
    if problems:
        raise ValueError(problems[0]['message'])
    compiled = {node.id: parse_formula(node.source) for node in graph.nodes if node.module == 'formula_goal'}
    log = RunLog('robot_harness', {'model': method['recipe']['name'], 'method_id': method['id'],
                 'task': TASKS[ENVIRONMENT['task']]['instruction'], 'task_id': ENVIRONMENT['task'],
                 'seed': seed, 'disturbance': disturbance, 'robot': ENVIRONMENT['robot'],
                 'scene_id': ENVIRONMENT['scene'], 'backend': Simulation.backend_identity(),
                 'harness': 'robot_harness', 'observation_mode': '本体状态，三路相机用于证据'},
                 record_video=video)
    progress({'run_id': log.id, 'node': None, 'round': 0})
    sim = ctx = initial_hash = evaluation = error = None
    status = 'error'
    success = False
    cleanup = False
    elapsed_sim = 0.
    motion_m = None
    try:
        if cancelled.is_set():
            raise Stopped('用户停止了仿真验证。')
        sim = Simulation(model_id=ENVIRONMENT['robot'], scene_id=ENVIRONMENT['scene'],
                         seed=seed, task_id=ENVIRONMENT['task'])
        checkpoint = sim.checkpoint()
        # Identity excludes the seed label so different labels cannot pass as distinct states.
        initial_hash = digest({'state': checkpoint['state'], 'evaluator': checkpoint.get('evaluator_state')})
        log.save_checkpoint(checkpoint)
        rng = random.Random(seed)
        bias = [rng.uniform(-BIAS_M, BIAS_M) for _ in range(3)] if disturbance == 'bias' else [0., 0., 0.]
        ctx = EpisodeContext(sim, log, {'max_steps': limits.max_steps, 'sim_seconds': limits.max_sim_time_s,
                             'episode_deadline': deadline, 'scene_id': ENVIRONMENT['scene'],
                             'task_id': ENVIRONMENT['task']}, cancelled, bias)
        initial = ctx.observe()
        saved = log.save_observation(initial, 0)
        log.write('observation', {'round': 0, 'observation': saved})
        camera_node = any(node.module in ('observe_rgb', 'observe_goal') for node in graph.nodes)
        if camera_node:
            progress({'frame': saved['cameras'][0]['image_ref']})
        log.write('harness_condition', {'seed': seed, 'sensor_bias_world_m': bias, 'initial_state_sha256': initial_hash})
        log.write_trajectory(sim.trajectory_frame())
        ctx._capture()
        for step in range(1, limits.max_steps + 1):
            raw = ctx.observe()
            observation = public_state(raw, initial, ctx, step)
            if not _log_step(log, ctx, graph, order, inputs, compiled, observation, step, progress):
                break
        ctx._check_cancel()
        sim.command({'action': 'stop'})
        sim.run_deadline = limits.max_sim_time_s
        evaluation = sim.verify_task(sim.generation, on_step=ctx._check_cancel)
        final = sim.state()
        success = environment_success(final)
        status = 'verified' if success else 'unverified' if trusted_evaluation(evaluation, final) else 'error'
        log.write('completion_verification', {'accepted': success, 'evaluation': evaluation})
        final_pose = final['tcp_pose']['position_m']
        motion_m = math.dist(final_pose, initial['tcp']['position_m'])
        log.save_checkpoint(sim.checkpoint(), 'final')
        if camera_node:
            saved = log.save_observation(sim.observe(), ctx.completed_actions + 1, phase='after')
            progress({'frame': saved['cameras'][0]['image_ref']})
        ctx._capture()
    except Stopped as exc:
        status, error = 'stopped', str(exc)
    except TimeoutError as exc:
        status, error = 'limit', str(exc)
    except Exception as exc:
        status, error = 'error', str(exc)[:1200]
    finally:
        if sim is not None:
            elapsed_sim = float(sim.data.time)
            try:
                sim.close()
                cleanup = True
            except Exception as exc:
                status, error = 'error', '仿真实例清理失败。'
                log.write('harness_cleanup_error', {'type': type(exc).__name__})
        success = success and cleanup and status == 'verified'
        measurement = {'success': success, 'wall_time_s': time.monotonic()-started, 'sim_time_s': elapsed_sim,
                       'observed_motion_m': motion_m, 'actions': ctx.completed_actions if ctx else 0}
        log.finish({'status': status, 'message': error, 'evaluation': evaluation, 'metrics': measurement})
    return {'method_id': method['id'], 'method_name': method['recipe']['name'], 'seed': seed,
            'disturbance': disturbance, 'initial_state_id': initial_hash, 'run_id': log.id,
            'status': status, 'message': error, 'metrics': measurement, 'evaluation': evaluation,
            'simulation_smoke': bool(cleanup and status in ('verified', 'unverified') and ctx.completed_actions
                                     and motion_m is not None and motion_m > .001),
            'video': log.artifacts['video']}
