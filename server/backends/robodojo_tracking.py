"""Continuous pose tracking for the interactive RoboDojo research runtime."""

from copy import deepcopy
from dataclasses import dataclass, replace

import numpy as np


# The X5 actuator has a native limit of 5 rad/s. Leave tracking headroom for
# the position drive, and limit acceleration between successive commands.
POSE_SPEED_RAD_S = 3.5
POSE_ACCEL_RAD_S2 = 30.0
TRACKING_LEAD_RAD = 0.19


def as_array(value):
    return value.detach().cpu().numpy() if hasattr(value, 'detach') else np.asarray(value)


def ik_candidates(planner, origin, pose, measured, reference):
    """Reuse RoboDojo's world transform, gripper frame, scene and IK solver."""
    from utils.transformer import calculate_target_pose

    target = calculate_target_pose(deepcopy(origin), planner.robot_origin_pose, pose.tolist())
    position, orientation = planner._trans_from_world_to_base(
        np.asarray(planner.robot_origin_pose, dtype=np.float32), np.asarray(target, dtype=np.float32))
    goal = planner._build_goal_pose(position + np.asarray(planner.frame_bias), orientation)
    actual = planner._build_joint_state(measured)
    seeds = None if reference is None else planner._build_joint_state(reference).position.reshape(1, 1, -1)
    solver = planner.ik_solver
    result = solver.solve_pose(goal_tool_poses=goal, current_state=actual,
                               seed_config=seeds,
                               return_seeds=min(8, solver.config.num_seeds))
    if result.success is None or result.js_solution is None:
        return np.empty((0, len(measured)))
    successful = as_array(result.success).reshape(-1).astype(bool)
    if not successful.any():
        return np.empty((0, len(measured)))
    positions = as_array(result.js_solution.position)
    width = positions.shape[-1]
    names = list(getattr(result.js_solution, 'joint_names', None) or [])
    if len(names) == width:
        indices = [names.index(name) for name in planner.active_joints_name]
    elif width == len(planner.cspace_joint_names):
        indices = planner._active_to_cspace_idx
    elif width == len(measured):
        indices = list(range(width))
    else:
        raise ValueError('IK 关节回执与 X5 控制轴不匹配。')
    candidates = positions.reshape(-1, width)
    if len(candidates) != len(successful):
        raise ValueError('IK 候选状态与关节回执数量不匹配。')
    return candidates[successful][:, indices]


def select_solution(candidates, reference, limits):
    lower, upper = limits.T
    usable = np.isfinite(candidates).all(axis=1)
    usable &= ((candidates >= lower - 1e-6) & (candidates <= upper + 1e-6)).all(axis=1)
    valid = candidates[usable]
    if not len(valid):
        return None
    displacement = valid - reference
    # A single wrist or elbow jump is expensive even if other joints barely
    # move. All candidates have already passed the native robot IK checks.
    distances = np.sum(displacement ** 2, axis=1) + np.max(displacement ** 2, axis=1)
    return np.clip(valid[np.argmin(distances)], lower, upper)


def same_pose(first, second):
    return bool(np.linalg.norm(first[:3] - second[:3]) <= 1e-5
                and 1 - abs(np.dot(first[3:], second[3:])) <= 1e-8)


def next_setpoint(start, velocity, goal, measured, limits, period):
    error = goal - start
    distance = float(np.max(np.abs(error)))
    if distance < 1e-9:
        return goal.copy(), np.zeros_like(start)
    # A single progress factor keeps the shoulder, elbow and wrist coordinated.
    # Per-axis clipping can make the TCP go sideways on a short Cartesian move.
    speed = min(POSE_SPEED_RAD_S, np.sqrt(2 * POSE_ACCEL_RAD_S2 * distance), distance / period)
    requested = error * (speed / distance)
    change = requested - velocity
    increase = float(np.max(np.abs(change)))
    if increase:
        velocity = velocity + change * min(1., POSE_ACCEL_RAD_S2 * period / increase)
    delta = velocity * period
    # Do not overshoot a joint endpoint while braking for a new target.
    reached = (delta * error >= 0) & (np.abs(delta) >= np.abs(error))
    delta = np.where(reached, error, delta)
    # A blocked joint caps progress for the whole arm. Recover from an existing
    # lead toward the measurement without introducing a jump in the setpoint.
    lower = np.maximum(limits[:, 0], np.minimum(start, measured - TRACKING_LEAD_RAD))
    upper = np.minimum(limits[:, 1], np.maximum(start, measured + TRACKING_LEAD_RAD))
    room = np.where(delta >= 0, upper - start, start - lower)
    fractions = np.divide(room, np.abs(delta), out=np.ones_like(delta), where=delta != 0)
    fraction = float(np.clip(np.min(fractions), 0., 1.))
    end = np.clip(start + fraction * delta, lower, upper)
    return end, (end - start) / period


@dataclass(frozen=True)
class PoseState:
    pose: np.ndarray
    solution: np.ndarray
    command: np.ndarray
    velocity: np.ndarray


class PoseTracking:
    def __init__(self, period):
        self.period = period
        self.arms = {}

    def prepare(self, manager, robots, action, applied_action):
        native = deepcopy(action)
        planned = dict(self.arms)
        ramps = {}
        details = {}
        for robot in robots:
            side = robot.arm_name.split('_')[0]
            pose_key, joint_key = side + '_ee_pose', robot.arm_name + '_joint_state'
            previous = planned.get(side)
            if pose_key not in action:
                if previous is not None:
                    holding = np.array_equal(action.get(joint_key), previous.command)
                    if holding:
                        planned[side] = replace(previous, velocity=np.zeros_like(previous.velocity))
                    else:
                        del planned[side]
                continue

            pose = np.asarray(action[pose_key], dtype=float).copy()
            if pose.shape != (7,) or not np.isfinite(pose).all():
                raise ValueError(f'{pose_key} 须包含有限的末端位置和四元数。')
            magnitude = np.linalg.norm(pose[3:])
            if not np.isfinite(magnitude) or magnitude < 1e-8:
                raise ValueError(f'{pose_key} 的末端四元数无效。')
            pose[3:] /= magnitude
            measured = np.asarray(manager.get_joint(robot, env_idx_list=[0])[0], dtype=float)
            articulation = manager.robot_key[manager.robot_list.index(robot)]
            limits = as_array(articulation.data.soft_joint_pos_limits)[0, robot.arm_joint_indices]
            if previous is None:
                # The first pose tick can follow a joint policy or a hold.
                # Keep the applied target when it is close enough to track.
                held = np.asarray(applied_action[joint_key])
                nearby = np.clip(held, measured - TRACKING_LEAD_RAD, measured + TRACKING_LEAD_RAD)
                start = np.clip(nearby, limits[:, 0], limits[:, 1])
            else:
                start = previous.command
            velocity = previous.velocity if previous is not None else np.zeros_like(start)
            reused = previous is not None and same_pose(previous.pose, pose)
            if reused:
                solution = previous.solution
            else:
                planner = manager.ik_solver[robot.robot_name]
                candidates = ik_candidates(planner, robot.entity_origin_pose, pose, measured, start)
                solution = select_solution(candidates, start, limits)
                if solution is None:
                    # Use the native seed distribution once before rejecting
                    # a target when the prior setpoint no longer offers a seed.
                    candidates = ik_candidates(planner, robot.entity_origin_pose, pose, measured, None)
                    solution = select_solution(candidates, start, limits)
                if solution is None:
                    raise ValueError(f'{pose_key} 找不到关节范围内的逆运动学解，未执行该动作。')
            end, velocity = next_setpoint(start, velocity, solution, measured, limits, self.period)
            planned[side] = PoseState(pose, solution, end, velocity)
            ramps[joint_key] = (start, end)
            native.pop(pose_key)
            native[joint_key] = end.tolist()
            details[side] = {'goal_pose': pose.tolist(), 'ik_rad': solution.tolist(),
                             'sent_rad': end.tolist(), 'before_rad': measured.tolist(),
                             'reused_solution': reused}
        return native, planned, ramps, details


def take_with_pose_tracking(env, action, ramps):
    """Keep native gripper, support-arm and reward semantics on every tick."""
    if not ramps:
        env.take_action(action)
        return
    interpolate = env.process_control_info

    def continuous_interpolation(control_info, env_index):
        sequence = interpolate(control_info, env_index)
        for i, frame in enumerate(sequence, 1):
            fraction = i / len(sequence)
            for joint, (start, end) in ramps.items():
                frame[joint]['position'] = (start + (end - start) * fraction).tolist()
        return sequence

    env.process_control_info = continuous_interpolation
    try:
        env.take_action(action)
    finally:
        env.process_control_info = interpolate
