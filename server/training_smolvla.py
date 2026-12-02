"""Fit and validate a bounded SmolVLA candidate from a verified simulation dataset."""
import gc
import hashlib
import json
from pathlib import Path
import shutil
import sys

from .policy_service import _load_smolvla
from .training_capture import atomic_json
from .training_dataset import SMOLVLA_BASE, smolvla_base_path, validate_published, sha, sync_published_tree

OUTPUT_HEAD = "model.action_out_proj."


def tensor_hash(value):
    return hashlib.sha256(value.detach().float().contiguous().cpu().numpy().tobytes()).hexdigest()


def first_batch(root, split, config, torch):
    from lerobot.configs.default import DatasetConfig
    from lerobot.configs.train import TrainPipelineConfig
    from lerobot.datasets.factory import make_dataset

    source = DatasetConfig(repo_id="tieract-local/so101-reach-" + split, root=str(root / split))
    settings = TrainPipelineConfig(dataset=source, policy=config, batch_size=1, num_workers=0)
    dataset = make_dataset(settings)
    batch = next(iter(torch.utils.data.DataLoader(dataset, batch_size=1, num_workers=0, shuffle=False)))
    for camera in config.image_features:
        pixels = batch[camera]
        if pixels.dtype == torch.uint8:
            pixels = pixels.float().div(255)
        if not pixels.is_floating_point() or not bool(torch.isfinite(pixels).all()) or pixels.min() < 0 or pixels.max() > 1:
            raise ValueError("LeRobot 相机张量超出规范化像素范围。")
        batch[camera] = pixels.to(torch.float32)
    if (batch["action"].shape != (1, config.chunk_size, 6)
            or batch["action_is_pad"].shape != batch["action"].shape[:-1]
            or not bool((~batch["action_is_pad"]).any())):
        raise ValueError("冻结数据的动作维度或填充掩码不匹配。")
    return batch


def fixed_output(policy, pre, post, frame, seed, torch):
    policy.reset()
    policy.eval()
    with torch.inference_mode(), torch.random.fork_rng(devices=[]):
        torch.manual_seed(seed)
        actions = post(policy.predict_action_chunk(pre(dict(frame))))
    if actions.shape != (1, 50, 6) or not bool(torch.isfinite(actions).all()):
        raise RuntimeError("重载检查返回了无效动作。")
    return actions.detach().float()


def fit(dataset, output, seed):
    import torch
    from safetensors.torch import load_file, save_file

    torch.set_num_threads(2)
    torch.manual_seed(seed)
    smolvla_base = smolvla_base_path()
    manifest_file = dataset / "manifest.json"
    manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
    manifest_sha = sha(manifest_file)
    if (manifest.get("id") != dataset.name or manifest.get("status") != "loader_verified"
            or manifest.get("final_test") != "not_in_training_dataset"
            or manifest["technical"]["base_config_sha256"] != sha(smolvla_base / "config.json")):
        raise ValueError("数据集身份、分区或基础策略不匹配。")
    train_groups = {row["group"] for row in manifest["sources"]["train"]}
    validation_groups = {row["group"] for row in manifest["sources"]["validation"]}
    if not train_groups or not validation_groups or train_groups & validation_groups:
        raise ValueError("训练与验证须分别使用独立仿真初态。")
    validate_published(dataset, manifest["identity"])
    config, policy, pre, post = _load_smolvla(smolvla_base, "cpu", torch)
    config.num_steps = 2
    train = first_batch(dataset, "train", config, torch)
    validation = first_batch(dataset, "validation", config, torch)
    baseline = fixed_output(policy, pre, post, validation, seed, torch)
    policy.requires_grad_(False)
    head = {n: p.requires_grad_(True) for n, p in policy.named_parameters() if n.startswith(OUTPUT_HEAD)}
    if set(head) != {OUTPUT_HEAD + "weight", OUTPUT_HEAD + "bias"}:
        raise ValueError("动作输出层与已验收的 SmolVLA 基础策略不匹配。")
    before = {name: tensor_hash(value) for name, value in head.items()}
    optimizer = torch.optim.AdamW(list(head.values()), lr=0.002)

    def update(model, prepare, process, named):
        model.train()
        process.zero_grad(set_to_none=True)
        loss, _ = model(prepare(dict(train)), reduction="mean")
        if not bool(torch.isfinite(loss)):
            raise RuntimeError("训练批次损失无效。")
        loss.backward()
        grads = {name: float(p.grad.detach().float().norm()) for name, p in named.items() if p.grad is not None}
        if set(grads) != set(named) or any(not 0 < g < float("inf") for g in grads.values()):
            raise RuntimeError("训练批次未产生有效动作头梯度。")
        process.step()
        return float(loss.detach()), grads

    step_loss, grads = update(policy, pre, optimizer, head)
    updated = {name: tensor_hash(value) for name, value in head.items()}
    if any(before[name] == updated[name] for name in head):
        raise RuntimeError("优化步骤未改变动作头参数。")
    expected = fixed_output(policy, pre, post, validation, seed, torch)
    output.mkdir(mode=0o700)
    checkpoint = output / "checkpoint-1"
    checkpoint.mkdir(mode=0o700)
    for asset in smolvla_base.glob("policy*processor*"):
        if asset.suffix in {".json", ".safetensors"}:
            shutil.copy2(asset, checkpoint / asset.name)
    shutil.copy2(smolvla_base / "config.json", checkpoint / "config.json")
    base = smolvla_base / "model.safetensors"
    weights = load_file(str(base))
    for name, value in head.items():
        weights[name] = value.detach().to(dtype=weights[name].dtype, device="cpu").clone().contiguous()
        if tensor_hash(weights[name]) != updated[name]:
            raise RuntimeError("导出动作头时参数精度发生变化。")
    save_file(weights, str(checkpoint / base.name), metadata={"format": "pt"})
    training_state = {"step": 1, "optimizer": optimizer.state_dict(), "rng": torch.get_rng_state()}
    torch.save(training_state, checkpoint / "trainer-state.pt")
    torch.save(validation, checkpoint / "fixed-batch.pt")
    second_loss, _ = update(policy, pre, optimizer, head)
    uninterrupted = {name: tensor_hash(value) for name, value in head.items()}
    del weights, head, policy, optimizer, training_state
    gc.collect()
    reloaded_cfg, reloaded, after_pre, after_post = _load_smolvla(checkpoint, "cpu", torch)
    reloaded_cfg.num_steps = 2
    validation = torch.load(checkpoint / "fixed-batch.pt", weights_only=True)
    actual = fixed_output(reloaded, after_pre, after_post, validation, seed, torch)
    diff = float((actual - baseline).abs().max())
    if not torch.equal(actual, expected) or not 0 < diff < float("inf"):
        raise RuntimeError("候选重载没有复现固定输入输出或与基座一致。")
    reloaded.requires_grad_(False)
    restored = {n: p.requires_grad_(True) for n, p in reloaded.named_parameters() if n in updated}
    if {n: tensor_hash(p) for n,p in restored.items()} != updated:
        raise RuntimeError("重载参数摘要与保存值不同。")
    resume = torch.load(checkpoint / "trainer-state.pt", weights_only=True)
    resumed_optimizer = torch.optim.AdamW(list(restored.values()), lr=0.002)
    resumed_optimizer.load_state_dict(resume["optimizer"])
    torch.set_rng_state(resume["rng"])
    resumed_loss, _ = update(reloaded, after_pre, resumed_optimizer, restored)
    if resume["step"] != 1 or resumed_loss != second_loss or {n: tensor_hash(p) for n,p in restored.items()} != uninterrupted:
        raise RuntimeError("恢复优化器后的执行与连续更新不一致。")
    if sha(manifest_file) != manifest_sha:
        raise RuntimeError("冻结数据清单在训练期间变化。")
    validate_published(dataset, manifest["identity"])
    atomic_json(checkpoint / "fixed-actions.json", {"baseline_first": baseline[0,0].tolist(),
                                                    "checkpoint_first": actual[0,0].tolist()})
    files = {p.name: sha(p) for p in checkpoint.iterdir() if p.is_file() and p.name not in {"trainer-state.pt","fixed-batch.pt","fixed-actions.json"}}
    receipt = {
        "contract":"tieract-smolvla-worker-v1","step":1,"loss":step_loss,"grad_norm":grads,
        "dataset_id":dataset.name,"dataset_manifest_sha256":manifest_sha,"base_weights_sha256":sha(base),
        "before_weights":before,"after_weights":updated,"files_sha256":files,
        "resume_second_step_matches_continuous":True,"fixed_output_shape":list(actual.shape),
        "fixed_output_reload_max_abs":0.0,"fixed_output_baseline_max_abs":diff,
        "fixed_input_split":"validation","fixed_input_rgb":"float32_0_to_1",
        "fixed_input_sha256":sha(checkpoint / "fixed-batch.pt"),"fixed_output_sha256":tensor_hash(actual),
        "seed":seed,"train_padded_actions":int(train["action_is_pad"].sum()),
        "train_groups":len(train_groups),"validation_groups":len(validation_groups),
    }
    atomic_json(checkpoint / "receipt.json", receipt)
    sync_published_tree(output)
    return checkpoint


if __name__ == "__main__":
    checkpoint = fit(Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3]))
    print(json.dumps({"checkpoint": str(checkpoint), "receipt_sha256": sha(checkpoint / "receipt.json")}, ensure_ascii=False), flush=True)
