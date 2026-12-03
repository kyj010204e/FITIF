"""Run one explicitly authorized single-GPU service QLoRA experiment."""

import argparse
from hashlib import file_digest
import json
from math import isfinite
import os
from pathlib import Path
from time import perf_counter

from .gemma_pilot import encode_dialogue, gpu_check


SETTINGS = {"max_length": 512, "num_train_epochs": 3, "per_device_train_batch_size": 1,
            "per_device_eval_batch_size": 1, "gradient_accumulation_steps": 4,
            "learning_rate": 1e-4, "seed": 42, "bf16": True, "packing": False,
            "max_grad_norm": 1.0, "optim": "adamw_torch", "logging_nan_inf_filter": False}
LORA = {"r": 8, "lora_alpha": 16, "lora_dropout": .05, "target_modules": ["q_proj", "v_proj"],
        "task_type": "CAUSAL_LM"}
TOKENIZER_SHA = {
    "tokenizer.json": "9788bdb6a021b3170357cd3587b5d622b1177561ad3c5bf43d73728fd71aeacb",
    "chat_template.jinja": "ae53464bf3be25802b3a5b37def7fd89667067d7577049b3b2d74c4d8de4c6d4",
    "tokenizer_config.json": "a62f4e85a47c0c136edaaa3a4f591fd6783717299a9def47e5ad03a49f6a5eb9",
    "generation_config.json": "a8349d9bd64cc5841297fcb5002f0fdc4749c473c8f1b10ea337f9ce4ee7014e",
    "config.json": "478c46e8d2c52d5c2d85bf67e3b3e8c90e7c9d91086cee27e3c267907e936bd9",
}


def encode_splits(processor, splits, *, eos=None):
    encoded, counts = {}, {}
    for name, rows in splits.items():
        encoded[name] = []
        for row in rows:
            item = encode_dialogue(processor, row["messages"])
            if len(item["input_ids"]) > SETTINGS["max_length"]:
                raise ValueError(f"Overlength record {row['id']}; no truncation permitted")
            if not item["labels"] or item["labels"][0] != -100 or all(x == -100 for x in item["labels"]):
                raise ValueError("Invalid assistant-only labels")
            if eos is not None:
                from .audit_step11i import verify_mask

                verify_mask(processor, row["messages"], eos)
            encoded[name].append(item)
        counts[name] = {"rows": len(rows),
                        "input_tokens": sum(len(item["input_ids"]) for item in encoded[name]),
                        "assistant_tokens": sum(label != -100 for item in encoded[name] for label in item["labels"])}
    return encoded, counts


def verified_tokenizer(snapshot):
    for name in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE", "HF_DATASETS_OFFLINE", "HF_HUB_DISABLE_TELEMETRY"):
        os.environ[name] = "1"
    from .audit_step11i import hash_file, load_text_processor

    # Check complete rendered inputs before loading weights or probing a GPU.
    if any(hash_file(snapshot / name) != expected for name, expected in TOKENIZER_SHA.items()):
        raise ValueError("Snapshot tokenizer differs from the reviewed STEP 11-K assets")
    return load_text_processor(snapshot)


def preflight(snapshot, release, manifest_sha):
    from .step12_release import load_release

    splits, manifest = load_release(release, manifest_sha)
    processor, eos = verified_tokenizer(snapshot)
    encoded, token_counts = encode_splits(processor, splits, eos=eos)
    return splits, manifest, encoded, token_counts


def build_collator(processor):
    from transformers import DataCollatorForSeq2Seq

    return DataCollatorForSeq2Seq(processor.tokenizer, label_pad_token_id=-100)


def check_collated_batch(batch, rows, pad_token_id):
    names = ("input_ids", "attention_mask", "labels")
    columns = [batch[key].tolist() for key in names]
    for ids, mask, labels, row in zip(*columns, rows, strict=True):
        if (len(ids) != max(len(item["input_ids"]) for item in rows)
                or len(ids) != len(mask) or len(ids) != len(labels)
                or any(value not in (0, 1) for value in mask)):
            raise ValueError("Invalid collator batch shape or attention mask")
        for key, values in zip(names, (ids, mask, labels), strict=True):
            if [value for value, active in zip(values, mask, strict=True) if active] != row[key]:
                raise ValueError(f"Collator changed non-padding {key}")
        if any(token != pad_token_id or label != -100
               for token, active, label in zip(ids, mask, labels, strict=True) if not active):
            raise ValueError("Incorrect padding token or unmasked padding label")


def check_length_boundary(processor, eos):
    limit = SETTINGS["max_length"]
    prompt = {"role": "user", "content": "List rehearsal: a"}
    reply = {"role": "assistant", "content": "Rehearsal complete."}
    base = len(encode_dialogue(processor, [prompt, reply])["input_ids"])
    for length in (limit, limit + 1):
        messages = [{**prompt, "content": prompt["content"] + " a" * (length - base)}, reply]
        if len(encode_dialogue(processor, messages)["input_ids"]) != length:
            raise ValueError("Cannot construct the exact token boundary with the pinned tokenizer")
        row = {"probe": [{"id": f"boundary-{length}", "messages": messages}]}
        if length == limit:
            encode_splits(processor, row, eos=eos)
        else:
            try:
                encode_splits(processor, row, eos=eos)
            except ValueError as exc:
                if str(exc) != f"Overlength record boundary-{length}; no truncation permitted":
                    raise
            else:
                raise ValueError("Overlength boundary probe was accepted")
    return {"accepted": limit, "rejected": limit + 1}


def processor_collator_check(snapshot):
    from copy import deepcopy
    from .audit_step11i import verify_mask
    from .gemma_environment_fixture import environment_fixture

    os.environ["CUDA_VISIBLE_DEVICES"] = "-1"
    text_processor, eos = verified_tokenizer(snapshot)
    from transformers import AutoProcessor

    processor = AutoProcessor.from_pretrained(snapshot, local_files_only=True, trust_remote_code=False)
    if type(processor).__name__ != "Gemma4UnifiedProcessor":
        raise ValueError("Expected the actual Gemma4UnifiedProcessor")
    examples = deepcopy(environment_fixture()[:2])
    examples[0]["messages"].insert(0, {"role": "system", "content": "정리 실습에서 짧게 답해 주세요."})
    examples[1]["messages"].extend(deepcopy(examples[1]["messages"]))
    splits = {"probe": [{"id": f"collator-{i}", "messages": row["messages"]}
                        for i, row in enumerate(examples)]}
    expected, _ = encode_splits(text_processor, splits, eos=eos)
    actual, counts = encode_splits(processor, splits, eos=eos)
    if actual != expected or len({len(row["input_ids"]) for row in actual["probe"]}) != len(examples):
        raise ValueError("Expected equivalent encodings and unequal lengths for the padding test")
    batch = build_collator(processor)(deepcopy(actual["probe"]))
    if any(batch[key].device.type != "cpu" for key in ("input_ids", "labels", "attention_mask")):
        raise ValueError("Processor/Collator smoke must stay on CPU")
    check_collated_batch(batch, actual["probe"], processor.tokenizer.pad_token_id)
    turns = [verify_mask(processor, row["messages"], eos) for row in splits["probe"]]
    return {"processor": type(processor).__name__, "collator": "DataCollatorForSeq2Seq",
            "padding": "passed", "tokens": counts, "turns": turns,
            "length_boundary": check_length_boundary(processor, eos)}


def require_clipped_gradients(norm, limit):
    if not isfinite(norm) or not 0 < norm <= limit * 1.001:
        raise RuntimeError("Invalid gradient norm after clipping; optimizer step blocked")


def run(snapshot, release, manifest_sha, output):
    from .gemma_step11_preflight import REVISION, WEIGHT_SHA, load_model

    if output.exists() or not output.parent.is_dir():
        raise ValueError("Training requires a new output path in an existing private directory")
    splits, manifest, encoded, token_counts = preflight(snapshot, release, manifest_sha)
    gpu_check()
    from datasets import Dataset
    from peft import LoraConfig, get_peft_model, prepare_model_for_kbit_training
    from transformers import TrainerCallback
    from trl import SFTConfig, SFTTrainer

    started = perf_counter()
    torch, processor, model = load_model(snapshot)
    torch.cuda.reset_peak_memory_stats()
    actual, actual_counts = encode_splits(processor, splits)
    if actual != encoded or actual_counts != token_counts:
        raise ValueError("Training processor differs from the CPU tokenizer/masking check")
    model.config.use_cache = False
    checkpoint_args = {"use_reentrant": False}
    model = prepare_model_for_kbit_training(model, gradient_checkpointing_kwargs=checkpoint_args)
    model = get_peft_model(model, LoraConfig(**LORA))

    class CountingTrainer(SFTTrainer):
        supervised_tokens = 0

        def compute_loss(self, model, inputs, *args, **kwargs):
            if model.training:
                self.supervised_tokens += int(inputs["labels"][..., 1:].ne(-100).sum().item())
            loss = super().compute_loss(model, inputs, *args, **kwargs)
            value = loss[0] if isinstance(loss, tuple) else loss
            if not torch.isfinite(value).all().item():
                raise RuntimeError("Nonfinite loss; review the local checkpoints")
            return loss

    class GradientGuard(TrainerCallback):
        checked_steps = 0
        max_norm = 0.0

        def on_pre_optimizer_step(self, args, state, control, model=None, **kwargs):
            grads = [p.grad.detach() for p in model.parameters() if p.requires_grad and p.grad is not None]
            if not grads:
                raise RuntimeError("No adapter gradients; optimizer step blocked")
            norm = torch.linalg.vector_norm(torch.stack([
                torch.linalg.vector_norm(grad, dtype=torch.float32) for grad in grads
            ])).item()
            require_clipped_gradients(norm, args.max_grad_norm)
            self.checked_steps += 1
            self.max_norm = max(self.max_norm, norm)

    output.mkdir(exist_ok=False)
    config = SETTINGS | {"output_dir": str(output), "gradient_checkpointing": True,
                         "gradient_checkpointing_kwargs": checkpoint_args, "logging_steps": 1,
                         "eval_strategy": "epoch", "save_strategy": "epoch", "save_total_limit": 3,
                         "save_only_model": False,
                         "load_best_model_at_end": True, "metric_for_best_model": "eval_loss",
                         "greater_is_better": False, "report_to": "none",
                         "dataset_kwargs": {"skip_prepare_dataset": True}}
    gradient_guard = GradientGuard()
    trainer = CountingTrainer(model=model, train_dataset=Dataset.from_list(actual["train"]),
                              eval_dataset=Dataset.from_list(actual["validation"]),
                              processing_class=processor.tokenizer,
                              data_collator=build_collator(processor), callbacks=[gradient_guard],
                              args=SFTConfig(**config))
    result = trainer.train()
    validation = trainer.evaluate()["eval_loss"]
    if not (isfinite(result.training_loss) and isfinite(validation) and trainer.state.best_model_checkpoint
            and gradient_guard.checked_steps == trainer.state.global_step > 0):
        raise RuntimeError("Training or validation did not finish with a usable checkpoint")
    torch.cuda.synchronize()
    adapter = output / "adapter"
    trainer.save_model(str(adapter))
    processor.save_pretrained(adapter)
    with (adapter / "adapter_model.safetensors").open("rb") as stream:
        adapter_sha = file_digest(stream, "sha256").hexdigest()
    stats = {"base_revision": REVISION, "base_weight_sha256": WEIGHT_SHA, "adapter_weight_sha256": adapter_sha,
             "release_manifest_sha256": manifest_sha, "review_ledger_head": manifest["ledger_head"],
             "settings": SETTINGS, "lora": LORA, "quantization": "nf4-double-quant-bf16",
             "tokenizer_sha256": TOKENIZER_SHA, "dataset_tokens": token_counts,
             "processed_assistant_tokens": trainer.supervised_tokens, "steps": trainer.state.global_step,
             "gradient_checked_steps": gradient_guard.checked_steps, "max_post_clip_gradient_norm": gradient_guard.max_norm,
             "train_loss": result.training_loss, "best_validation_loss": validation,
             "best_checkpoint": str(trainer.state.best_model_checkpoint),
             "peak_allocated_bytes": torch.cuda.max_memory_allocated(),
             "peak_reserved_bytes": torch.cuda.max_memory_reserved(),
             "elapsed_from_load_seconds": perf_counter() - started, "logs": trainer.state.log_history}
    with (output / "metrics.json").open("x", encoding="utf-8") as stream:
        json.dump(stats, stream, indent=2, allow_nan=False)
    return stats


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=Path, required=True)
    parser.add_argument("--release", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--manifest-sha256")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check-only", action="store_true", help="CPU-only release and token-label validation")
    mode.add_argument("--processor-collator-check", action="store_true", help="CPU-only nonmedical smoke, no model weights")
    parser.add_argument("--reserved-gpu-confirmed", action="store_true")
    parser.add_argument("--execute-approved-training", action="store_true")
    args = parser.parse_args()
    if args.processor_collator_check:
        if any((args.release, args.manifest_sha256, args.output, args.reserved_gpu_confirmed,
                args.execute_approved_training)):
            parser.error("Processor/Collator check takes only the local snapshot")
        print(json.dumps(processor_collator_check(args.snapshot)))
        return
    if not (args.release and args.manifest_sha256):
        parser.error("Release and manifest SHA-256 are required")
    if args.check_only:
        if args.output or args.reserved_gpu_confirmed or args.execute_approved_training:
            parser.error("CPU check does not accept training options")
        _, _, _, counts = preflight(args.snapshot, args.release, args.manifest_sha256)
        print(json.dumps({"manifest_sha256": args.manifest_sha256, "dataset_tokens": counts}))
        return
    if not (args.output and args.reserved_gpu_confirmed and args.execute_approved_training):
        parser.error("Output path, reserved GPU confirmation and explicit training approval are required")
    print(json.dumps(run(args.snapshot, args.release, args.manifest_sha256, args.output)))


if __name__ == "__main__":
    main()
