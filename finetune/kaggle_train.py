"""Kaggle job 2 of 2: fine-tune Qwen3-4B-Instruct with LoRA and export it for Ollama.

Runs on a free Kaggle T4 GPU (16 GB). Reads train.jsonl / eval.jsonl / tools.json written
by job 1 (kaggle_generate.py), trains a small LoRA adapter with Unsloth (only the
assistant's replies are learned), merges it and saves a 4-bit GGUF file that Ollama can
run on a 4 GB GPU.

Output (in /kaggle/working): vision-q4_k_m.gguf, lora/ (the adapter alone), train.json
(losses, settings, a few sample answers).
"""

# ruff: noqa: I001  (unsloth must be imported before trl)
import subprocess
import sys

subprocess.run([sys.executable, "-m", "pip", "install", "-q", "unsloth"], check=True)

import json  # noqa: E402
import shutil  # noqa: E402
import time  # noqa: E402
from pathlib import Path  # noqa: E402

from unsloth import FastLanguageModel  # noqa: E402  (must come before transformers/trl)
from unsloth.chat_templates import train_on_responses_only  # noqa: E402

from datasets import Dataset  # noqa: E402
from trl import SFTConfig, SFTTrainer  # noqa: E402

BASE = "unsloth/Qwen3-4B-Instruct-2507"
MAX_LEN = 4096
OUT = Path("/kaggle/working")
TMP = Path("/tmp/vision")  # big intermediate files (merged weights): /kaggle/working is 20 GB


def find_input(name: str) -> Path:
    hits = sorted(Path("/kaggle/input").rglob(name))
    if not hits:
        raise SystemExit(f"{name} not found under /kaggle/input")
    return hits[0]


def load(name: str) -> list[dict]:
    lines = find_input(name).read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line]


def main() -> None:
    t0 = time.time()
    tools = json.loads(find_input("tools.json").read_text(encoding="utf-8"))
    model, tokenizer = FastLanguageModel.from_pretrained(
        BASE, max_seq_length=MAX_LEN, load_in_4bit=True
    )
    model = FastLanguageModel.get_peft_model(
        model,
        r=16,
        lora_alpha=16,
        lora_dropout=0,
        target_modules=["q_proj", "k_proj", "v_proj", "o_proj",
                        "gate_proj", "up_proj", "down_proj"],
        use_gradient_checkpointing="unsloth",
        random_state=6,
    )  # fmt: skip

    def to_text(ex: dict) -> str:
        text = tokenizer.apply_chat_template(
            ex["messages"], tools=tools if ex["tools"] else None, tokenize=False
        )
        # Qwen3's template wraps the LAST assistant reply in an empty think block. Every
        # example is one turn, so the first run learned to start every answer with it (and
        # then with junk tags), while Ollama asks for an answer right after
        # "<|im_start|>assistant\n". Train on exactly what Ollama will show the model.
        start = "<|im_start|>assistant\n"
        return text.replace(start + "<think>\n\n</think>\n\n", start)

    train = Dataset.from_list([{"text": to_text(e)} for e in load("train.jsonl")])
    assert not any("<think>" in t for t in train["text"]), "think block left in training text"
    print("first example:\n" + train["text"][0][-600:], flush=True)
    evals = Dataset.from_list([{"text": to_text(e)} for e in load("eval.jsonl")])
    lengths = [len(tokenizer(t)["input_ids"]) for t in train["text"]]
    print(f"{len(train)} examples, tokens: max {max(lengths)}, mean {sum(lengths) // len(lengths)}")

    trainer = SFTTrainer(
        model=model,
        tokenizer=tokenizer,
        train_dataset=train,
        eval_dataset=evals,
        args=SFTConfig(
            dataset_text_field="text",
            max_seq_length=MAX_LEN,
            per_device_train_batch_size=1,
            gradient_accumulation_steps=8,
            num_train_epochs=2,
            learning_rate=2e-4,
            lr_scheduler_type="cosine",
            warmup_ratio=0.05,
            logging_steps=5,
            eval_strategy="epoch",
            optim="adamw_8bit",
            weight_decay=0.01,
            fp16=True,
            bf16=False,
            seed=6,
            output_dir=str(TMP / "checkpoints"),
            report_to="none",
        ),
    )
    # learn only the assistant's replies, not the long system prompt and tool list
    trainer = train_on_responses_only(
        trainer,
        instruction_part="<|im_start|>user\n",
        response_part="<|im_start|>assistant\n",
    )
    stats = trainer.train()
    final_eval = trainer.evaluate()

    model.save_pretrained(str(OUT / "lora"))
    tokenizer.save_pretrained(str(OUT / "lora"))

    # a few answers, to read in the log
    FastLanguageModel.for_inference(model)
    samples = []
    for ex in load("eval.jsonl")[:6]:
        prompt = tokenizer.apply_chat_template(
            ex["messages"][:-1],
            tools=tools if ex["tools"] else None,
            tokenize=False,
            add_generation_prompt=True,
        )
        ids = tokenizer(prompt, return_tensors="pt").to("cuda")
        out = model.generate(**ids, max_new_tokens=200, temperature=0.2, do_sample=True)
        reply = tokenizer.decode(out[0][ids["input_ids"].shape[1] :], skip_special_tokens=True)
        samples.append({"category": ex["category"], "user": ex["messages"][-2]["content"],
                        "reply": reply})  # fmt: skip
        print(samples[-1], flush=True)

    model.save_pretrained_gguf(str(TMP / "gguf"), tokenizer, quantization_method="q4_k_m")
    ggufs = [p for p in TMP.rglob("*.gguf") if "q4_k_m" in p.name.lower()]
    if not ggufs:
        raise SystemExit(f"no Q4_K_M file found in {sorted(TMP.rglob('*.gguf'))}")
    shutil.copy(ggufs[0], OUT / "vision-q4_k_m.gguf")

    history = [h for h in trainer.state.log_history if "loss" in h or "eval_loss" in h]
    (OUT / "train.json").write_text(
        json.dumps(
            {
                "base": BASE,
                "examples": len(train),
                "epochs": 2,
                "lora_r": 16,
                "train_loss": stats.training_loss,
                "eval_loss": final_eval.get("eval_loss"),
                "minutes": round((time.time() - t0) / 60, 1),
                "history": history,
                "samples": samples,
            },
            indent=1,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    print("done in", round((time.time() - t0) / 60, 1), "min", flush=True)


if __name__ == "__main__":
    main()
