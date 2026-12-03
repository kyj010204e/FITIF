"""Offline text-only token audit and single-device Gemma 4 QLoRA pilot."""

import argparse
from importlib import import_module
from importlib.metadata import version
import json
import math
import os
from pathlib import Path
from subprocess import SubprocessError
import sysconfig
from time import perf_counter

from .gemma_environment_fixture import environment_fixture


ENV_PACKAGES = (
    ("torch", "torch"), ("torchvision", "torchvision"), ("PIL.Image", "Pillow"),
    ("transformers", "transformers"), ("peft", "peft"), ("trl", "trl"),
    ("bitsandbytes", "bitsandbytes"), ("triton", "triton"), ("datasets", "datasets"),
    ("accelerate", "accelerate"),
)


def check_environment() -> dict:
    """Verify build headers and imports without loading a checkpoint or probing a GPU."""
    includes = tuple(dict.fromkeys(sysconfig.get_path(name) for name in ("include", "platinclude")))
    header = next((Path(folder) / "Python.h" for folder in includes
                   if folder and (Path(folder) / "Python.h").is_file()), None)
    if header is None:
        raise RuntimeError("Python.h missing; use the uv-managed Python 3.12.3 environment")
    for module, distribution in ENV_PACKAGES:
        try:
            import_module(module)
        except (ImportError, OSError, RuntimeError) as exc:
            raise RuntimeError(f"Cannot import {module} ({distribution}): {exc}") from exc
    try:
        processor = import_module("transformers").Gemma4UnifiedProcessor
    except (AttributeError, ImportError, OSError, RuntimeError) as exc:
        raise RuntimeError(f"Gemma4UnifiedProcessor import failed: {exc}") from exc
    return {"python_header": str(header), "processor": processor.__name__,
            "packages": {distribution: version(distribution) for _, distribution in ENV_PACKAGES}}


def check_triton_driver():
    """Initialize NVIDIA's Triton driver utility and exercise the compiled binding."""
    try:
        active_driver = import_module("triton.runtime").driver.active
        active_driver.utils.get_device_properties(active_driver.get_current_device())
    except (AttributeError, ImportError, OSError, RuntimeError, SubprocessError, ValueError) as exc:
        raise RuntimeError(f"Triton NVIDIA driver build or initialization failed: {exc}") from exc


def encode_dialogue(processor, messages):
    start = bool(messages and messages[0]["role"] == "system")
    dialogue = messages[start:]
    if (not dialogue or len(dialogue) % 2 or
            any(msg["role"] != ("user" if i % 2 == 0 else "assistant")
                for i, msg in enumerate(dialogue))):
        raise ValueError("Expected alternating user and assistant turns after an optional system message")

    def render(turns, generation=False):
        return processor.apply_chat_template(
            turns, tokenize=False, add_generation_prompt=generation, enable_thinking=False,
        )

    rendered = render(messages)
    spans = []
    for i, message in enumerate(messages):
        if message["role"] != "assistant":
            continue
        # Gemma's inference prompt adds an empty thought channel that the supervised turn omits.
        prefix = render(messages[:i], True).removesuffix("<|channel>thought\n<channel|>")
        answered = render(messages[:i + 1])
        if not answered.startswith(prefix) or not rendered.startswith(answered):
            raise ValueError("Cannot verify assistant text boundaries for this chat template")
        if len(answered) <= len(prefix):
            raise ValueError("Assistant target is empty")
        spans.append((len(prefix), len(answered)))
    tokens = processor.tokenizer(rendered, add_special_tokens=False, return_offsets_mapping=True)
    ids, offsets = tokens["input_ids"], tokens["offset_mapping"]
    labels = [-100] * len(ids)
    for start, end in spans:
        target = [i for i, (left, right) in enumerate(offsets)
                  if start <= left < right <= end]
        if not target:
            raise ValueError("No fully contained assistant target tokens")
        for i in target:
            labels[i] = ids[i]
    return {"input_ids": ids, "labels": labels, "attention_mask": [1] * len(ids)}


def gpu_check():
    report = check_environment()
    import torch
    import bitsandbytes as bnb

    if torch.cuda.device_count() != 1 or torch.cuda.get_device_capability(0) != (12, 0):
        raise RuntimeError("Expose exactly one supported Blackwell device via CUDA_VISIBLE_DEVICES")
    check_triton_driver()
    probe = torch.ones((2, 128), device="cuda", dtype=torch.bfloat16, requires_grad=True)
    layer = bnb.nn.Linear4bit(128, 64, compute_dtype=torch.bfloat16, quant_type="nf4").to("cuda")
    layer(probe).float().sum().backward()
    torch.cuda.synchronize()
    report.update(triton_driver="passed", cuda=torch.version.cuda, card=torch.cuda.get_device_name(0),
                  vram_bytes=torch.cuda.get_device_properties(0).total_memory)
    print(json.dumps(report))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("env-check", "gpu-check", "lengths", "train"))
    parser.add_argument("--snapshot", type=Path)
    parser.add_argument("--data", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--max-length", type=int, default=768)
    parser.add_argument("--steps", type=int, default=10)
    parser.add_argument("--execute-approved-pilot", action="store_true")
    parser.add_argument("--environment-pilot", action="store_true",
                        help="Use only the bundled 20 non-medical dialogs")
    args = parser.parse_args()
    for key in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE", "HF_DATASETS_OFFLINE",
                "HF_HUB_DISABLE_TELEMETRY"):
        os.environ[key] = "1"
    if args.action == "env-check":
        print(json.dumps(check_environment()))
        return
    if args.action == "gpu-check":
        gpu_check()
        return
    if args.environment_pilot and args.data:
        parser.error("The environment fixture takes no external dataset")
    if not args.snapshot or not args.snapshot.is_dir() or not (args.data or args.environment_pilot) or args.max_length < 1:
        parser.error("A local snapshot, data directory and positive max-length are required")
    if args.action == "train":
        if not (args.execute_approved_pilot and args.output and 1 <= args.steps <= 20):
            parser.error("Approved pilot flag, private output path and 1–20 steps are required")
        if args.output.exists():
            parser.error("Output path already exists")
        if args.environment_pilot and args.steps != 10:
            parser.error("Environment pilot is limited to exactly ten steps")
        if not args.environment_pilot:
            from .export_gemma_dialogue import export_for_gemma

            approval = export_for_gemma(args.data)
            if approval["pending"] or not approval["approved"]:
                parser.error("Every dialogue must have independent review and release approval")

    from transformers import AutoConfig, AutoProcessor

    config = AutoConfig.from_pretrained(args.snapshot, local_files_only=True, trust_remote_code=False)
    if config.model_type != "gemma4_unified":
        parser.error("Expected the Gemma 4 Unified checkpoint")
    processor = AutoProcessor.from_pretrained(args.snapshot, local_files_only=True, trust_remote_code=False)
    encoded = {}
    splits = ("train",)
    if args.action == "lengths" and not args.environment_pilot:
        from .validate_dialogue import SPLITS

        splits = SPLITS
    for split in splits:
        records = environment_fixture() if args.environment_pilot else [
            json.loads(line) for line in (args.data / f"{split}.jsonl").read_text(encoding="utf-8").splitlines()
        ]
        if not records:
            parser.error(f"No records in {split}")
        encoded[split] = [encode_dialogue(processor, row["messages"]) for row in records]
        sizes = sorted(len(row["input_ids"]) for row in encoded[split])
        print(json.dumps({"split": split, "rows": len(sizes), "max": sizes[-1],
                          "p95": sizes[math.ceil(len(sizes) * .95) - 1],
                          "over_limit": sum(n > args.max_length for n in sizes)}))
        if args.action == "train" and sizes[-1] > args.max_length:
            parser.error("Overlength dialogue; review separately instead of truncating")
    if args.action == "lengths":
        return

    gpu_check()
    import torch
    from datasets import Dataset
    from peft import LoraConfig, get_peft_model, prepare_model_for_kbit_training
    from transformers import AutoModelForMultimodalLM, BitsAndBytesConfig, DataCollatorForSeq2Seq
    from trl import SFTConfig, SFTTrainer

    torch.cuda.reset_peak_memory_stats()
    started = perf_counter()
    model = AutoModelForMultimodalLM.from_pretrained(
        args.snapshot, local_files_only=True, trust_remote_code=False, use_safetensors=True,
        device_map={"": 0}, dtype=torch.bfloat16,
        quantization_config=BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type="nf4",
                                              bnb_4bit_use_double_quant=True,
                                              bnb_4bit_compute_dtype=torch.bfloat16),
    )
    model.config.use_cache = False
    model = prepare_model_for_kbit_training(model, gradient_checkpointing_kwargs={"use_reentrant": False})
    model = get_peft_model(model, LoraConfig(r=8, lora_alpha=16, lora_dropout=.05,
                                          target_modules=["q_proj", "v_proj"], task_type="CAUSAL_LM"))
    args.output.mkdir(parents=True, exist_ok=False)
    trainer = SFTTrainer(
        model=model, train_dataset=Dataset.from_list(encoded["train"]),
        processing_class=processor.tokenizer,
        data_collator=DataCollatorForSeq2Seq(processor.tokenizer, label_pad_token_id=-100),
        args=SFTConfig(output_dir=str(args.output), max_steps=args.steps,
                       max_length=args.max_length, per_device_train_batch_size=1,
                       gradient_accumulation_steps=4, gradient_checkpointing=True,
                       gradient_checkpointing_kwargs={"use_reentrant": False},
                       learning_rate=1e-4, bf16=True, save_strategy="no", report_to="none", logging_steps=1,
                       packing=False, dataset_kwargs={"skip_prepare_dataset": True}, seed=42),
    )
    result = trainer.train()
    torch.cuda.synchronize()
    stats = {"steps": trainer.state.global_step, "loss": result.training_loss,
             "step_logs": trainer.state.log_history,
             "peak_allocated_bytes": torch.cuda.max_memory_allocated(),
             "peak_reserved_bytes": torch.cuda.max_memory_reserved(),
             "elapsed_from_model_load_seconds": perf_counter() - started}
    if stats["steps"] != args.steps or not math.isfinite(stats["loss"]):
        raise RuntimeError("Pilot did not finish with finite loss")
    model.save_pretrained(args.output / "adapter", safe_serialization=True)
    processor.save_pretrained(args.output / "adapter")
    model.load_adapter(args.output / "adapter", adapter_name="reloaded")
    model.eval()
    model.set_adapter("reloaded")
    row = encoded["train"][0]
    sample = {name: torch.tensor([row[name]], device="cuda")
              for name in ("input_ids", "attention_mask")}
    with torch.inference_mode():
        if not torch.isfinite(model(**sample).logits).all().item():
            raise RuntimeError("Reloaded adapter produced nonfinite logits")
    stats["adapter_reloaded"] = True
    (args.output / "metrics.json").write_text(json.dumps(stats, indent=2), encoding="utf-8")
    print(json.dumps(stats))


if __name__ == "__main__":
    main()
