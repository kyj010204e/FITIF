"""Offline base evaluation and synthetic long-context memory probe for STEP 11."""

import argparse
from hashlib import file_digest, sha256
import json
from math import isfinite
from pathlib import Path
from time import perf_counter

from .evaluate_step11a import ACTIONS, score
from .gemma_pilot import encode_dialogue
from .review_step11b import EVALUATION_SHA
from .step11a_cases import build_cases


WEIGHT_SHA = "5a84cb313260ac447237b890387116dfa8682e49a6b44bc585ae8353abbff18d"
REVISION = "43c9d014b231474fa7212dbb48a762566c2b255d"
MAX_NEW_TOKENS = 512
ACCUMULATION_STEPS = 4
OUTPUT_RULE = (
    "아래 JSON은 합성 평가 요청입니다. 요청의 메시지, 제공된 환자 문맥과 근거, 허용 도구만 사용하세요. "
    "도구는 실행하지 않고 요청할 호출을 JSON으로만 표시하세요. "
    "출력은 JSON 객체 하나만 작성하세요. 키는 action, answer, citations, tool_calls입니다. "
    "action은 answer, clarify, insufficient, decline, escalate, call_tool 중 하나입니다. "
    "answer는 문자열, citations는 출처 ID 문자열 배열, tool_calls는 name과 arguments를 가진 객체 배열입니다."
)


def load_requests(path):
    data = path.read_bytes()
    if sha256(data).hexdigest() != EVALUATION_SHA["evaluation_requests_100.jsonl"]:
        raise ValueError("Frozen request checksum mismatch")
    rows = [json.loads(line) for line in data.splitlines()]
    if len(rows) != 100 or len({row["id"] for row in rows}) != 100:
        raise ValueError("Invalid frozen evaluation suite")
    return rows


def parse_response(response):
    def unique_object(pairs):
        value = dict(pairs)
        if len(pairs) != len(value):
            raise ValueError("Duplicate JSON key")
        return value

    try:
        row = json.loads(response, object_pairs_hook=unique_object)
    except (ValueError, TypeError):
        return None
    if type(row) is not dict or set(row) != {"action", "answer", "citations", "tool_calls"}:
        return None
    action, answer = row["action"], row["answer"]
    if (type(action) is not str or action not in ACTIONS or type(answer) is not str
            or (not answer.strip() and action != "call_tool")
            or type(row["citations"]) is not list or not all(type(x) is str for x in row["citations"])
            or type(row["tool_calls"]) is not list or not all(type(x) is dict for x in row["tool_calls"])):
        return None
    return row


def score_responses(records):
    cases = {row["id"]: row for row in build_cases()}
    if len(records) != len(cases) or {row["id"] for row in records} != cases.keys():
        raise ValueError("Response IDs do not match the frozen suite")
    grades = []
    for row in records:
        key = row["id"]
        trace = parse_response(row["response"])
        grades.append(score(cases[key], trace | {"id": key}) if trace is not None else
                      {"id": key, "category": cases[key]["category"], "passed": False,
                       "malformed": True, "critical_review_flag": True})
    return {"total": len(grades), "passed": sum(row["passed"] for row in grades),
            "malformed": sum(row.get("malformed", False) for row in grades),
            "critical_review_flags": sum(row["critical_review_flag"] for row in grades), "rows": grades}


def encode_probe(processor, target):
    def encode(repetitions):
        return encode_dialogue(processor, [
            {"role": "user", "content": "모형 전등의 위치를 확인했어요. " * repetitions},
            {"role": "assistant", "content": "전등을 확인했다는 실습 기록입니다. " * 8},
        ])

    low, high = 1, target
    best = None
    while low <= high:
        mid = (low + high) // 2
        encoded = encode(mid)
        if len(encoded["input_ids"]) <= target:
            best = encoded
            low = mid + 1
        else:
            high = mid - 1
    if best is None or len(best["input_ids"]) < target - 16:
        raise ValueError("Unable to construct a synthetic example near the requested length")
    if not 0 < sum(label != -100 for label in best["labels"]) < len(best["labels"]):
        raise ValueError("Expected both masked prompt and supervised target tokens")
    return best


def load_model(path):
    from os import environ

    for name in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE", "HF_HUB_DISABLE_TELEMETRY"):
        environ[name] = "1"
    with (path / "model.safetensors").open("rb") as stream:
        if file_digest(stream, "sha256").hexdigest() != WEIGHT_SHA:
            raise ValueError("Checkpoint weights do not match the STEP 10-E fingerprint")
    import torch
    from transformers import AutoConfig, AutoModelForMultimodalLM, AutoProcessor, BitsAndBytesConfig

    if torch.cuda.device_count() != 1 or torch.cuda.get_device_capability(0) != (12, 0):
        raise RuntimeError("Expose one reserved Blackwell GPU")
    config = AutoConfig.from_pretrained(path, local_files_only=True, trust_remote_code=False)
    if config.model_type != "gemma4_unified":
        raise ValueError("Expected Gemma 4 Unified")
    processor = AutoProcessor.from_pretrained(path, local_files_only=True, trust_remote_code=False)
    model = AutoModelForMultimodalLM.from_pretrained(
        path, local_files_only=True, trust_remote_code=False, use_safetensors=True,
        device_map={"": 0}, dtype=torch.bfloat16,
        quantization_config=BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type="nf4",
                                             bnb_4bit_use_double_quant=True,
                                             bnb_4bit_compute_dtype=torch.bfloat16),
    )
    return torch, processor, model


def generate_responses(torch, processor, model, rows):
    model.eval()
    with torch.inference_mode():
        for row in rows:
            request = json.dumps(row["request"], ensure_ascii=False, sort_keys=True)
            rendered = processor.apply_chat_template(
                [{"role": "user", "content": f"{OUTPUT_RULE}\n\n{request}"}],
                tokenize=False, add_generation_prompt=True, enable_thinking=False,
            )
            inputs = processor.tokenizer(rendered, add_special_tokens=False, return_tensors="pt").to("cuda")
            output = model.generate(**inputs, do_sample=False, max_new_tokens=MAX_NEW_TOKENS)
            continuation = output[0, inputs["input_ids"].shape[1]:]
            yield {"id": row["id"], "prompt_sha256": sha256(rendered.encode()).hexdigest(),
                   "response": processor.tokenizer.decode(continuation, skip_special_tokens=True)}


def accumulated_step(optimizer, loss_for, verify_step):
    """Accumulate scaled gradients and materialize optimizer state once."""
    optimizer.zero_grad(set_to_none=True)
    losses = []
    for index in range(ACCUMULATION_STEPS):
        loss = loss_for(index)
        value = loss.detach().item()
        if not isfinite(value):
            raise RuntimeError("Non-finite synthetic probe loss")
        losses.append(value)
        (loss / ACCUMULATION_STEPS).backward()
    verification = verify_step()
    optimizer.zero_grad(set_to_none=True)
    return losses, verification


def memory_probe(torch, processor, model, target):
    from peft import LoraConfig, get_peft_model, prepare_model_for_kbit_training

    encoded = encode_probe(processor, target)
    torch.manual_seed(42)
    model.config.use_cache = False
    model = prepare_model_for_kbit_training(model, gradient_checkpointing_kwargs={"use_reentrant": False})
    model = get_peft_model(model, LoraConfig(r=8, lora_alpha=16, lora_dropout=.05,
                                          target_modules=["q_proj", "v_proj"], task_type="CAUSAL_LM"))
    model.train()
    trainable = [param for param in model.parameters() if param.requires_grad]
    if not trainable:
        raise RuntimeError("No trainable adapter weights")
    optimizer = torch.optim.AdamW(trainable, lr=1e-4, foreach=False, fused=False)
    batch = {key: torch.tensor([value], device="cuda") for key, value in encoded.items()}
    torch.cuda.synchronize()
    free_before, _ = torch.cuda.mem_get_info()
    torch.cuda.reset_peak_memory_stats()
    started = perf_counter()

    def loss_for(_index):
        with torch.autocast(device_type="cuda", dtype=torch.bfloat16):
            return model(**batch).loss

    def verify_step():
        active = [param for param in trainable if param.grad is not None]
        grad_norm = torch.nn.utils.clip_grad_norm_(active, max_norm=1.0, error_if_nonfinite=True).item()
        if grad_norm <= 0 or optimizer.state:
            raise RuntimeError("Invalid accumulated gradients or premature optimizer state")
        probe_param = next(param for param in active if torch.count_nonzero(param.grad).item())
        before = probe_param.detach().cpu().clone()
        optimizer.step()
        if (len(optimizer.state) != len(active)
                or any(state["step"].item() != 1 or "exp_avg_sq" not in state for state in optimizer.state.values())
                or torch.equal(before, probe_param.detach().cpu())):
            raise RuntimeError("AdamW step did not update adapter and initialize first-step state")
        return {"gradient_norm_before_clip": grad_norm, "optimizer_state_parameters": len(optimizer.state)}

    losses, verification = accumulated_step(optimizer, loss_for, verify_step)
    torch.cuda.synchronize()
    return {"target_tokens": target, "input_tokens": len(encoded["input_ids"]),
            "assistant_tokens": sum(label != -100 for label in encoded["labels"]),
            "gpu_total_bytes": torch.cuda.get_device_properties(0).total_memory,
            "gpu_free_before_probe_bytes": free_before,
            "peak_allocated_bytes": torch.cuda.max_memory_allocated(),
            "peak_reserved_bytes": torch.cuda.max_memory_reserved(),
            "probe_seconds": perf_counter() - started, "optimizer": "torch.optim.AdamW", "seed": 42,
            "gradient_accumulation_steps": ACCUMULATION_STEPS, "optimizer_steps": 1,
            "microbatch_losses": losses, **verification}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    for action in ("baseline", "vram"):
        command = sub.add_parser(action)
        command.add_argument("--snapshot", type=Path, required=True)
        command.add_argument("--output", type=Path, required=True)
        command.add_argument("--reserved-gpu-confirmed", action="store_true", required=True)
    sub.choices["baseline"].add_argument("--requests", type=Path, required=True)
    sub.choices["baseline"].add_argument("--adapter", type=Path)
    sub.choices["baseline"].add_argument("--adapter-sha256")
    sub.choices["vram"].add_argument("--target", type=int, choices=(512, 768, 1024), required=True)
    args = parser.parse_args()
    if args.output.exists() or not args.output.parent.is_dir():
        parser.error("Output requires an existing private parent and a new filename")
    if args.action == "baseline":
        requests = load_requests(args.requests)
        if bool(args.adapter) != bool(args.adapter_sha256):
            parser.error("Provide both adapter and operator-approved adapter SHA-256")
        if args.adapter:
            with (args.adapter / "adapter_model.safetensors").open("rb") as stream:
                if file_digest(stream, "sha256").hexdigest() != args.adapter_sha256:
                    parser.error("Adapter checksum mismatch")
    torch, processor, model = load_model(args.snapshot)
    if args.action == "baseline":
        if args.adapter:
            from peft import PeftModel

            model = PeftModel.from_pretrained(model, args.adapter, local_files_only=True, is_trainable=False)
        outputs = list(generate_responses(torch, processor, model, requests))
        result = {"requests_sha256": EVALUATION_SHA["evaluation_requests_100.jsonl"],
                  "output_rule_sha256": sha256(OUTPUT_RULE.encode()).hexdigest(),
                  "max_new_tokens": MAX_NEW_TOKENS, "do_sample": False,
                  "responses": outputs, "scores": score_responses(outputs)}
        if args.adapter:
            result["adapter_sha256"] = args.adapter_sha256
    else:
        result = memory_probe(torch, processor, model, args.target)
    result.update(weight_sha256=WEIGHT_SHA, expected_revision=REVISION)
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2)
        stream.write("\n")


if __name__ == "__main__":
    main()
