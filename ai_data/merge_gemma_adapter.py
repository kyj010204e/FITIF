"""Merge a local pilot adapter with its original nonquantized snapshot on CPU."""

import argparse
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("adapter", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--merge-approved", action="store_true")
    args = parser.parse_args()
    if (not args.merge_approved or not args.snapshot.is_dir() or not args.adapter.is_dir()
            or args.destination.exists() or not (args.adapter / "adapter_model.safetensors").is_file()):
        parser.error("Require explicit approval, local safe weights and a fresh destination")

    import torch
    from peft import PeftModel
    from transformers import AutoModelForMultimodalLM, AutoProcessor

    base = AutoModelForMultimodalLM.from_pretrained(
        args.snapshot, local_files_only=True, trust_remote_code=False,
        use_safetensors=True, dtype=torch.bfloat16, device_map={"": "cpu"},
    )
    if base.config.model_type != "gemma4_unified" or getattr(base, "is_quantized", False):
        parser.error("Expected the original nonquantized Gemma 4 Unified checkpoint")
    merged = PeftModel.from_pretrained(base, args.adapter, local_files_only=True).merge_and_unload(
        safe_merge=True,
    )
    args.destination.mkdir(parents=True, exist_ok=False)
    merged.save_pretrained(args.destination, safe_serialization=True)
    AutoProcessor.from_pretrained(args.snapshot, local_files_only=True, trust_remote_code=False
                                 ).save_pretrained(args.destination)


if __name__ == "__main__":
    main()
