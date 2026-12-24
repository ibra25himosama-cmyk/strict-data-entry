#!/usr/bin/env python3
"""
QLoRA fine-tuning script (Unsloth) for strict-data-entry Arabic/Kuwait extraction.

Designed to run on a local NVIDIA GPU or Google Colab (T4 / L4 / A100).
Input dataset: JSONL files created by:
    python3 scripts/strict_entry.py local-ai prepare-dataset ...

Output:
  1. LoRA adapter weights in --output-dir
  2. Optional GGUF quantized model (default: q4_k_m) ready for Ollama:
     ollama create strict-kuwait -f training/Modelfile.strict-kuwait
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Fine-tune Qwen3/Llama with Unsloth QLoRA and export GGUF for Ollama.")
    p.add_argument("--base-model", default="unsloth/Qwen3-8B", help="Hugging Face base model ID.")
    p.add_argument("--train-file", default="training/dataset/train.jsonl", help="Path to train.jsonl.")
    p.add_argument("--val-file", default="training/dataset/val.jsonl", help="Optional path to val.jsonl.")
    p.add_argument("--output-dir", default="training/out_strict_kuwait", help="Directory to save LoRA & GGUF.")
    p.add_argument("--max-seq-length", type=int, default=4096, help="Maximum sequence length.")
    p.add_argument("--lora-r", type=int, default=16, help="LoRA rank.")
    p.add_argument("--lora-alpha", type=int, default=16, help="LoRA alpha.")
    p.add_argument("--epochs", type=int, default=3, help="Number of training epochs.")
    p.add_argument("--batch-size", type=int, default=2, help="Per-device train batch size.")
    p.add_argument("--grad-accum", type=int, default=4, help="Gradient accumulation steps.")
    p.add_argument("--lr", type=float, default=2e-4, help="Learning rate.")
    p.add_argument("--export-gguf", action="store_true", help="Export merged GGUF for Ollama.")
    p.add_argument("--quant", default="q4_k_m", help="GGUF quantization method (default: q4_k_m).")
    p.add_argument("--dry-run", action="store_true", help="Validate JSONL files and print plan without loading GPU.")
    return p.parse_args()


def _count_jsonl(path: Path) -> int:
    count = 0
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            obj = json.loads(line)
            if "messages" not in obj or not isinstance(obj["messages"], list):
                raise ValueError(f"Invalid record in {path} (missing 'messages' list).")
            count += 1
    return count


def main() -> int:
    args = parse_args()
    train_path = Path(args.train_file)
    if not train_path.exists():
        print(f"Train file not found: {train_path}", file=sys.stderr)
        return 1
    train_count = _count_jsonl(train_path)
    val_path = Path(args.val_file) if args.val_file else None
    val_count = _count_jsonl(val_path) if (val_path and val_path.exists()) else 0

    print(
        json.dumps(
            {
                "base_model": args.base_model,
                "train_file": str(train_path),
                "train_records": train_count,
                "val_file": str(val_path) if val_count else None,
                "val_records": val_count,
                "output_dir": args.output_dir,
                "epochs": args.epochs,
                "export_gguf": args.export_gguf,
                "quant": args.quant,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    if args.dry_run:
        return 0

    try:
        from datasets import load_dataset  # type: ignore[import-not-found]
        from trl import SFTConfig, SFTTrainer  # type: ignore[import-not-found]
        from unsloth import FastLanguageModel  # type: ignore[import-not-found]
    except ImportError as exc:
        print(
            "Missing training dependencies. Install on a CUDA machine or Colab with:\n"
            "  pip install unsloth trl datasets accelerate bitsandbytes",
            file=sys.stderr,
        )
        print(f"Import error: {exc}", file=sys.stderr)
        return 1

    model, tokenizer = FastLanguageModel.from_pretrained(
        model_name=args.base_model,
        max_seq_length=args.max_seq_length,
        dtype=None,
        load_in_4bit=True,
    )
    model = FastLanguageModel.get_peft_model(
        model,
        r=args.lora_r,
        target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
        lora_alpha=args.lora_alpha,
        lora_dropout=0,
        bias="none",
        use_gradient_checkpointing="unsloth",
        random_state=42,
    )

    def format_chat(example: dict) -> dict:
        text = tokenizer.apply_chat_template(
            example["messages"],
            tokenize=False,
            add_generation_prompt=False,
        )
        return {"text": text}

    data_files: dict[str, str] = {"train": str(train_path)}
    if val_path and val_count > 0:
        data_files["validation"] = str(val_path)
    ds = load_dataset("json", data_files=data_files)
    ds = ds.map(format_chat)

    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    trainer = SFTTrainer(
        model=model,
        tokenizer=tokenizer,
        train_dataset=ds["train"],
        eval_dataset=ds.get("validation"),
        args=SFTConfig(
            output_dir=str(out_dir),
            dataset_text_field="text",
            max_seq_length=args.max_seq_length,
            per_device_train_batch_size=args.batch_size,
            gradient_accumulation_steps=args.grad_accum,
            num_train_epochs=args.epochs,
            learning_rate=args.lr,
            logging_steps=10,
            save_strategy="epoch",
            bf16=False,
            fp16=True,
            optim="adamw_8bit",
            seed=42,
        ),
    )
    trainer.train()

    lora_dir = out_dir / "lora_adapter"
    model.save_pretrained(str(lora_dir))
    tokenizer.save_pretrained(str(lora_dir))
    print(f"Saved LoRA adapter to: {lora_dir}")

    if args.export_gguf:
        gguf_dir = out_dir / "gguf"
        model.save_pretrained_gguf(str(gguf_dir), tokenizer, quantization_method=args.quant)
        print(f"Exported GGUF ({args.quant}) to: {gguf_dir}")
        print(
            "Load into Ollama with:\n"
            f"  ollama create strict-kuwait -f <(sed 's|FROM .*|FROM {gguf_dir}/*{args.quant}*.gguf|' training/Modelfile.strict-kuwait)"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
