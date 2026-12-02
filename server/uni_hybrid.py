"""Official Hybrid actor/reviewer wiring over TierAct's protocol-4 episode."""
from __future__ import annotations

from dataclasses import dataclass

from .uni_actor_runtime import (
    LeRobotActorBackend,
    review_config,
)

HYBRID_INTEGRATION = 'robodojo'
HYBRID_ROBOT = 'arx_x5'
HYBRID_ARMS = ('left', 'right')
HYBRID_FREQUENCY_HZ = 25


def validate_hybrid_scene(backend, robot):
    """Reject incompatible catalog selections before the episode is initialized."""
    if (backend, robot) != (HYBRID_INTEGRATION, HYBRID_ROBOT):
        raise ValueError('当前 Hybrid actor 仅支持 RoboDojo 25 Hz 双臂 X5。'
                         '请选择兼容环境，或改用支持当前机器人的测评方法。')


def create_binding(name, description, actor_info):
    """Arm/gripper binding with only capabilities TierAct actually exposes."""
    from uni_robot_agent.integrations.robodojo.actor_profiles import (
        profile_for,
        validate_x5_joint_profile,
    )
    from uni_robot_agent.tools.hybrid.adapters.arm_gripper import (
        ArmActionLayout,
        ArmGripperBinding,
    )

    if name not in ('robodojo_x5_joint', 'robodojo_pi05'):
        raise ValueError(f'unsupported TierAct actor binding: {name}')
    environment = description.environment
    if (description.integration != HYBRID_INTEGRATION
            or tuple(arm.name for arm in environment.arms) != HYBRID_ARMS
            or environment.control_frequency_hz != HYBRID_FREQUENCY_HZ):
        raise ValueError('TierAct Hybrid requires the dual X5 environment at 25 Hz')
    for arm in environment.arms:
        control = arm.control
        if (arm.control_frame != 'x5_grasp_site' or control is None
                or not {'joints', 'pose'} <= set(control.commands)
                or control.gripper != 'continuous'):
            raise ValueError(
                'TierAct Hybrid requires measured X5 joints and the '
                'grasp-site pose contract')
    legacy = name == 'robodojo_pi05'
    if legacy:
        expected = profile_for(name)
        if (actor_info.profile != expected or actor_info.model != 'pi05'
                or actor_info.runtime != 'openpi_jax'
                or actor_info.policy_rng_seed != 0
                or actor_info.model_config_name
                != 'pi05_base_aloha_full_sim_arx-x5_seed_0'):
            raise ValueError(
                'legacy RoboDojo Pi0.5 requires its exact profile, '
                'seed-zero OpenPI runtime and training config')
    else:
        validate_x5_joint_profile(actor_info.profile)
    layout = {
        arm: ArmActionLayout(
            joints=tuple(f'{arm}_joint_{index}' for index in range(6)),
            gripper=f'{arm}_gripper',
        )
        for arm in ('left', 'right')
    }
    common_cameras = {
        'cam_high': 'head',
        'cam_left_wrist': 'left_wrist',
        'cam_right_wrist': 'right_wrist',
    }
    cameras = common_cameras if legacy else {
        name: common_cameras.get(name, name) for name in actor_info.profile.cameras
    }
    return ArmGripperBinding(
        name=name, description=description, actor_info=actor_info,
        action_layout=layout, camera_map=cameras, clip_grippers=legacy,
        observation_encoder=lambda state: [
            value for arm in ('left', 'right')
            for value in (*state['arms'][arm]['joints'],
                          state['arms'][arm]['gripper'])
        ],
    )


@dataclass
class HybridConnection:
    provider: object
    client: object
    binding: object
    reviewer: object
    review_reason: str | None = None
    service: object | None = None
    server: object | None = None

    @property
    def summary(self):
        info = self.client.info
        return {
            'protocol': info.protocol,
            'model': info.model,
            'runtime': info.runtime,
            'model_config_name': info.model_config_name,
            'checkpoint_sha256': info.checkpoint_sha256,
            'profile': info.profile.name,
            'reviewer': self.reviewer.enabled,
            'reviewer_reason': self.review_reason,
        }

    def close(self):
        try:
            self.reviewer.close()
        finally:
            try:
                self.client.close()
            finally:
                if self.server is not None:
                    self.server.stop(timeout_s=5)
                if self.service is not None:
                    self.service.close()


def start_hybrid(episode, config, api_key):
    settings, reason = review_config(config, api_key)
    if config.get('autonomy_actor_review', True) and settings is None:
        raise ValueError('Hybrid 已启用动作复核，但当前模型连接无法用于复核。'
                         '请选择可用的模型 API 连接，或明确关闭动作复核；不会静默跳过复核。')
    from uni_robot_agent.services.actor.client import ActorClient
    from uni_robot_agent.services.actor.routes import build_router
    from uni_robot_agent.services.actor.service import ActorService
    from uni_robot_agent.services.hosting import HttpServer, create_app
    from uni_robot_agent.tools.hybrid.provider import HybridTools
    from uni_robot_agent.tools.hybrid.reviewer import ChunkReviewer

    service = server = None
    backend = None
    url = str(config.get('autonomy_actor_url') or '').strip()
    if url:
        checkpoint = str(config.get('autonomy_actor_checkpoint_sha256') or '').strip()
        client = ActorClient(
            url,
            expected_profile=config.get('autonomy_actor_binding', 'robodojo_x5_joint'),
            checkpoint_sha256=checkpoint or None,
            timeout_s=600,
        )
    else:
        model = str(config.get('autonomy_actor_model') or 'robodojo-pi05-community')
        backend = LeRobotActorBackend(
            model, device=str(config.get('autonomy_actor_device') or 'cuda'))
        checkpoint = str(config.get('autonomy_actor_checkpoint_sha256') or '').strip()
        if checkpoint and checkpoint != backend.info.checkpoint_sha256:
            backend.close()
            raise ValueError('本地 actor 检查点与此方法保存的版本不一致；未启动动作服务。')
        service = ActorService(
            backend, max_batch_size=1, batch_wait_ms=0, max_queue_size=4,
            max_sessions=1, idle_timeout_s=1800, receipt_ttl_s=3600,
            max_receipts=128, max_session_requests=4096)
        server = HttpServer(create_app(build_router(service), on_close=service.close))
        try:
            url = server.start_background()
            client = ActorClient(
                url, expected_profile=backend.info.profile,
                checkpoint_sha256=backend.info.checkpoint_sha256, timeout_s=600)
        except BaseException:
            server.stop(timeout_s=5)
            service.close()
            raise
    reviewer = None
    try:
        binding = create_binding(
            str(config.get('autonomy_actor_binding') or 'robodojo_x5_joint'),
            episode.description, client.info)
        reviewer = ChunkReviewer(
            enabled=settings is not None,
            model=settings.get('model') if settings else None,
            base_url=settings.get('base_url') if settings else None,
            api_key=settings.get('api_key') if settings else None,
            adapter=settings.get('adapter', 'passthrough.responses') if settings else 'passthrough.responses',
            prompt_path=binding.reviewer_prompt,
            validator=binding.validate_decision,
        )
        provider = HybridTools(episode, actor=client, binding=binding, reviewer=reviewer)
        return HybridConnection(
            provider=provider, client=client, binding=binding, reviewer=reviewer,
            review_reason=reason, service=service, server=server)
    except BaseException:
        try:
            if reviewer is not None:
                reviewer.close()
        finally:
            try:
                client.close()
            finally:
                if server is not None:
                    server.stop(timeout_s=5)
                if service is not None:
                    service.close()
        raise

