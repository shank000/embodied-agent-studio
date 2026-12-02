"""Official environment protocol 4 contract tests without a simulator."""
import copy
import hashlib
import io
import json
import tempfile
import unittest

import httpx
from PIL import Image

try:
    from server.uni_environment_protocol import (
        TierActProtocolEnvironment,
        _grasp_pose,
        _native_pose,
        episode_prompt,
    )
    from uni_robot_agent.services.environment.client import EnvironmentRequestError
    from uni_robot_agent.services.environment.contracts import (
        ArmCommand,
        CaptureRequest,
        FinishRequest,
        NativeCommand,
        PathCommand,
        Pose,
        PoseCommand,
        StepRequest,
    )
    from uni_robot_agent.tools.toolkit import ToolOutput
except ModuleNotFoundError:
    TierActProtocolEnvironment = None


def observation(observation_id=1, time_s=0.0, left_x=0.4):
    return {
        "generation": 3,
        "time": time_s,
        "observation_id": observation_id,
        "task_instruction": "Stack the bowls.",
        "robots": [
            {
                "id": "arm1",
                "tcp": {
                    "position_m": [left_x, 0.1, 0.7],
                    "quaternion_wxyz": [1.0, 0.0, 0.0, 0.0],
                },
                "joints": [
                    {"name": f"left_j{index}", "position_rad": index * 0.01}
                    for index in range(6)
                ],
                "gripper": {"position": 1.0, "target_open_fraction": 1.0},
                "actuators": [
                    {"name": f"left/j{index}"} for index in range(6)
                ] + [{"name": "left/gripper"}],
            },
            {
                "id": "arm2",
                "tcp": {
                    "position_m": [-0.4, 0.1, 0.7],
                    "quaternion_wxyz": [1.0, 0.0, 0.0, 0.0],
                },
                "joints": [
                    {"name": f"right_j{index}", "position_rad": -index * 0.01}
                    for index in range(6)
                ],
                "gripper": {"position": 1.0, "target_open_fraction": 1.0},
                "actuators": [
                    {"name": f"right/j{index}"} for index in range(6)
                ] + [{"name": "right/gripper"}],
            },
        ],
        "cameras": [{"name": "head"}, {"name": "left_wrist"}, {"name": "right_wrist"}],
    }


def image_bytes(color=(20, 30, 40)):
    stream = io.BytesIO()
    Image.new("RGB", (12, 8), color).save(stream, format="JPEG")
    return stream.getvalue()


class Bridge:
    def __init__(self):
        self.latest_observation = observation()
        self.latest_observation_id = 1
        self.latest_images = {
            name: image_bytes()
            for name in ("head", "left_wrist", "right_wrist")
        }
        self.calls = []
        self.accepted = False

    def parent_call(self, name, arguments):
        self.calls.append((name, copy.deepcopy(arguments)))
        if name == "execute_action":
            self.latest_observation = copy.deepcopy(self.latest_observation)
            robot_index = 0 if arguments["action"]["robot_id"] == "arm1" else 1
            self.latest_observation["robots"][robot_index]["tcp"]["position_m"] = list(
                arguments["action"]["position_m"]
            )
            self.latest_observation["robots"][robot_index]["tcp"]["quaternion_wxyz"] = list(
                arguments["action"]["quaternion_wxyz"]
            )
            self.latest_observation["robots"][robot_index]["gripper"]["position"] = float(
                arguments["action"]["gripper_open"]
            )
            self.latest_observation["time"] += 0.5
            self.latest_observation["observation_id"] += 1
            self.latest_observation_id = self.latest_observation["observation_id"]
        elif name == "policy_chunk":
            self.latest_observation = copy.deepcopy(self.latest_observation)
            self.latest_observation["time"] += 0.04
            self.latest_observation["observation_id"] += 1
            self.latest_observation_id = self.latest_observation["observation_id"]
        elif name == "finish":
            self.accepted = True
            return ToolOutput(extra={"feedback": [json.dumps({
                "accepted": True,
                "message": "Environment verified the completion claim.",
            })]})
        elif name != "observe":
            raise AssertionError(name)
        return ToolOutput(extra={"feedback": [json.dumps({
            "observation": self.latest_observation,
            "observation_id": self.latest_observation["observation_id"],
        })]})


class LegacyDurationBridge(Bridge):
    def __init__(self):
        super().__init__()
        self.rejected = []

    def parent_call(self, name, arguments):
        action = arguments.get("action") if name == "execute_action" else None
        if action is not None and action["duration_s"] < 0.5:
            self.rejected.append(action["duration_s"])
            self.calls.append((name, copy.deepcopy(arguments)))
            return ToolOutput(
                success=False,
                error="action.duration_s: Input should be greater than or equal to 0.5",
                extra={"no_execution": True},
            )
        return super().parent_call(name, arguments)


@unittest.skipUnless(TierActProtocolEnvironment is not None, "official robot runtime is not installed")
class ProtocolTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.environment = TierActProtocolEnvironment(
            Bridge(), task="Stack the bowls.", task_id="stack_bowls",
        ).start()
        self.client = self.environment.client

    def tearDown(self):
        self.environment.shutdown()
        self.directory.cleanup()

    def test_grasp_site_conversion_round_trips_rotated_frame(self):
        quaternion = [0.5 ** 0.5, 0.0, 0.0, 0.5 ** 0.5]
        grasp, orientation = _grasp_pose([0.4, 0.1, 0.7], quaternion)
        native, restored = _native_pose(grasp, orientation)
        for actual, expected in zip(native, [0.4, 0.1, 0.7]):
            self.assertAlmostEqual(actual, expected, places=9)
        self.assertEqual(restored, quaternion)

    def test_prompt_declares_only_measured_capabilities(self):
        prompt = episode_prompt(
            self.environment.episode,
            "Stack the bowls.",
            ("view_env_state", "capture_scene", "move", "grasp", "release", "hold", "finish"),
        )
        self.assertIn("TierAct research boundary", prompt.system)
        self.assertIn("simulator depth is not exposed", prompt.system)
        self.assertIn("never infer missing calibration", prompt.system)
        self.assertIn("normalized 0 closed to 1 open", prompt.system)

    def test_info_snapshots_and_receipt(self):
        info = self.client.connect()
        self.assertEqual(info.protocol_version, "4")
        self.assertEqual(info.tool_schema_version, "8")
        self.assertEqual([arm.name for arm in info.environment.arms], ["left", "right"])
        self.assertTrue(all(not camera.has_depth for camera in info.environment.cameras))
        self.assertTrue(all(not camera.has_calibration for camera in info.environment.cameras))

        initial = self.client.record(0)
        self.assertEqual(initial["state_version"], 0)
        self.assertEqual(
            initial["state"]["arms"]["left"]["control_pose"]["position"],
            [0.4 + 0.149335, 0.1 - 0.000002, 0.7 - 0.000854],
        )
        self.assertIsNone(initial["cameras"]["head"]["intrinsic_K"])
        original = self.client.artifact_bytes(initial["cameras"]["head"]["rgb"]["artifact_id"])

        reply = self.client.step(StepRequest(
            command=PoseCommand(arms={
                "left": ArmCommand(
                    pose=Pose(position=(0.41, 0.1, 0.7), quaternion=(1, 0, 0, 0)),
                    gripper=1.0,
                ),
            }),
            expected_state_version=0,
        ))
        self.assertEqual(reply.execution_status, "completed")
        self.assertEqual(reply.state_before.state_version, 0)
        self.assertEqual(reply.state_after.state_version, 1)
        self.assertTrue(reply.feedback["accepted"])

        receipt = self.client.request_status(reply.identity.request_id)
        self.assertEqual(receipt["status"], "completed")
        self.assertEqual(receipt["identity"]["sequence"], 1)

        captured = self.client.capture(CaptureRequest())
        self.assertNotEqual(captured["snapshot_id"], initial["snapshot_id"])
        self.assertIsNone(captured["cameras"]["head"]["intrinsic_K"])
        self.assertEqual(
            hashlib.sha256(
                self.client.artifact_bytes(initial["cameras"]["head"]["rgb"]["artifact_id"])
            ).digest(),
            hashlib.sha256(original).digest(),
        )

        finished = self.client.finish(FinishRequest(reason="completion_claimed", status="success"))
        self.assertTrue(finished["outcome"]["task_success"])
        self.assertEqual(finished["outcome"]["adapter"], "tieract_protocol4_research")

    def test_duplicate_identity_is_not_replayed(self):
        info = self.client.connect()
        body = {
            "identity": {
                "episode_id": info.episode_id,
                "request_id": "duplicate-request",
                "sequence": info.next_sequence,
            },
            "payload": {
                "command": {
                    "kind": "pose",
                    "arms": {
                        "left": {
                            "pose": {
                                "position": [0.41, 0.1, 0.7],
                                "quaternion": [1, 0, 0, 0],
                            },
                            "gripper": 1.0,
                        },
                    },
                    "solver": "native",
                },
                "expected_state_version": 0,
            },
        }
        headers = {"Content-Type": "application/json", "X-Episode-ID": info.episode_id}
        with httpx.Client(trust_env=False, timeout=30) as client:
            first = client.post(self.environment.url + "/steps", json=body, headers=headers)
            self.assertEqual(first.status_code, 200, first.text)
            second = client.post(self.environment.url + "/steps", json=body, headers=headers)
            self.assertEqual(second.status_code, 409, second.text)
            self.assertEqual(second.json()["error"]["code"], "duplicate_request")
        self.assertEqual(len([
            call for call in self.environment.bridge.calls if call[0] == "execute_action"
        ]), 1)

    def test_unsupported_command_kinds_fail_without_execution(self):
        self.client.connect()
        before = len([
            call for call in self.environment.bridge.calls if call[0] == "execute_action"
        ])
        with self.assertRaises(EnvironmentRequestError) as raised:
            self.client.step(StepRequest(
                command=PathCommand(arms={
                    "left": ArmCommand(
                        pose=Pose(position=(0.41, 0.1, 0.7), quaternion=(1, 0, 0, 0)),
                        gripper=1.0,
                    ),
                    "right": ArmCommand(
                        pose=Pose(position=(-0.4, 0.1, 0.7), quaternion=(1, 0, 0, 0)),
                        gripper=1.0,
                    ),
                }, max_segments=4, segment_m=0.04),
                expected_state_version=0,
            ))
        self.assertEqual(raised.exception.error.code, "request_rejected")
        with self.assertRaises(EnvironmentRequestError):
            self.client.step(StepRequest(
                command=NativeCommand(values=[0.0]),
                expected_state_version=0,
            ))
        self.assertEqual(before, len([
            call for call in self.environment.bridge.calls if call[0] == "execute_action"
        ]))

    def test_legacy_duration_floor_retries_only_before_execution(self):
        bridge = LegacyDurationBridge()
        environment = TierActProtocolEnvironment(
            bridge, task="Stack the bowls.", task_id="stack_bowls",
        ).start()
        try:
            client = environment.client
            client.connect()
            reply = client.step(StepRequest(
                command=PoseCommand(arms={
                    "left": ArmCommand(
                        pose=Pose(position=(0.41, 0.1, 0.7), quaternion=(1, 0, 0, 0)),
                        gripper=1.0,
                    ),
                }),
                expected_state_version=0,
            ))
            self.assertEqual(reply.execution_status, "completed")
            self.assertEqual(bridge.rejected, [0.04])
            executed = [
                call for call in bridge.calls if call[0] == "execute_action"
            ]
            self.assertEqual([call[1]["action"]["duration_s"] for call in executed], [0.04, 0.5])
        finally:
            environment.shutdown()


if __name__ == "__main__":
    unittest.main()
