from __future__ import annotations

import hashlib


def _column_names(dataset) -> set[str]:
    if hasattr(dataset, "column_names"):
        return set(dataset.column_names)
    if not dataset:
        return set()
    first = dataset[0] if not hasattr(dataset, "to_list") else dataset[0]
    return set(first) if isinstance(first, dict) else set()


def _wrap_rows(dataset, rows: list[dict]):
    if hasattr(dataset, "column_names"):
        from datasets import Dataset

        return Dataset.from_list(rows)
    return rows


def split_instruction_response(text: str) -> tuple[str, str]:
    if "### Response:" in text:
        prompt, response = text.split("### Response:", 1)
        return prompt.strip() + "\n### Response:\n", response.strip()
    if "### response:" in text.lower():
        idx = text.lower().index("### response:")
        prompt = text[:idx].strip()
        response = text[idx + len("### response:") :].strip()
        return prompt + "\n### Response:\n", response
    return text.strip() + "\n### Response:\n", ""


def _weak_rejected(answer: str, seed: int = 42) -> str:
    if not answer:
        return "I don't know."
    if "####" in answer:
        tail = answer.split("####")[-1].strip()
        if tail.isdigit():
            digest = hashlib.sha256(f"{seed}:{answer}".encode("utf-8")).digest()
            wrong = str(int(tail) + 1 + digest[0] % 9)
            return answer.rsplit("####", 1)[0] + f"#### {wrong}"
    tokens = answer.split()
    if tokens:
        tokens[-1] = "unknown"
        return " ".join(tokens)
    return "Unknown."


def _prompt_and_answer(ex: dict) -> tuple[str, str]:
    """Extract prompt + gold answer from SFT/finance rows."""
    if ex.get("prompt") and (ex.get("ground_truth") or ex.get("gold") or ex.get("answer")):
        prompt = str(ex["prompt"]).strip()
        answer = str(ex.get("ground_truth") or ex.get("gold") or ex.get("answer")).strip()
        return prompt, answer
    messages = ex.get("messages")
    if isinstance(messages, list) and messages:
        user_parts = [
            str(m.get("content") or "").strip()
            for m in messages
            if isinstance(m, dict) and m.get("role") == "user" and m.get("content")
        ]
        asst_parts = [
            str(m.get("content") or "").strip()
            for m in messages
            if isinstance(m, dict) and m.get("role") == "assistant" and m.get("content")
        ]
        if user_parts:
            return user_parts[0], (asst_parts[-1] if asst_parts else "")
    text = str(ex.get("text") or "")
    prompt, response = split_instruction_response(text)
    return prompt, response


def sft_to_prompt_rows(dataset) -> list[dict]:
    rows = []
    for ex in dataset:
        prompt, response = _prompt_and_answer(ex)
        if not prompt.strip():
            continue
        # Strip trailing assistant-format suffix so GRPO generates the answer.
        if prompt.rstrip().endswith("### Response:"):
            prompt = prompt[: prompt.rstrip().rfind("### Response:")].rstrip() + "\nAnswer:"
        rows.append({"prompt": prompt, "ground_truth": response})
    return rows


def sft_to_dpo_rows(dataset, seed: int = 42) -> list[dict]:
    rows = []
    for ex in dataset:
        prompt, chosen = _prompt_and_answer(ex)
        if not prompt.strip() or not chosen:
            continue
        rows.append(
            {
                "prompt": prompt,
                "chosen": chosen,
                "rejected": _weak_rejected(chosen, seed),
            }
        )
    return rows


def sft_to_kto_rows(dataset: Dataset, seed: int = 42) -> list[dict]:
    rows = []
    for ex in dataset:
        text = ex.get("text", "")
        prompt, completion = split_instruction_response(text)
        if not prompt.strip() or not completion:
            continue
        rows.append({"prompt": prompt, "completion": completion, "label": True})
        rows.append(
            {
                "prompt": prompt,
                "completion": _weak_rejected(completion, seed),
                "label": False,
            }
        )
    return rows


def sft_to_reward_rows(dataset: Dataset) -> list[dict]:
    return sft_to_dpo_rows(dataset)


def prepare_method_dataset(
    dataset: Dataset,
    method: str,
    *,
    allow_synthetic_preferences: bool = False,
    seed: int = 42,
) -> Dataset:
    columns = _column_names(dataset)
    if method in {"sft", "npu", "tpu"}:
        if "text" in columns or "messages" in columns:
            return dataset
        if {"prompt", "chosen"}.issubset(columns):
            return _wrap_rows(
                dataset,
                [
                    {"text": f"{row['prompt']}\n{row['chosen']}"}
                    for row in dataset
                    if row.get("prompt") and row.get("chosen")
                ],
            )
        if {"prompt", "response"}.issubset(columns):
            return _wrap_rows(
                dataset,
                [
                    {"text": f"{row['prompt']}\n{row['response']}"}
                    for row in dataset
                    if row.get("prompt") and row.get("response")
                ],
            )
        return dataset
    if method in ("grpo", "ppo", "rloo"):
        if "prompt" in columns:
            return dataset
        rows = sft_to_prompt_rows(dataset)
        if not rows:
            raise ValueError("Could not extract prompts from the dataset for RL training.")
        return _wrap_rows(dataset, rows)
    if method in ("dpo", "reward", "orpo"):
        required = {"prompt", "chosen", "rejected"}
        if required.issubset(columns):
            return dataset
        if not allow_synthetic_preferences:
            raise ValueError(
                f"{method.upper()} requires real prompt/chosen/rejected preference pairs. "
                "Synthetic rejected answers are disabled by default because they can bias evaluation."
            )
        rows = sft_to_dpo_rows(dataset, seed)
        if not rows:
            raise ValueError("Could not build preference pairs from the dataset.")
        return _wrap_rows(dataset, rows)
    if method == "kto":
        required = {"prompt", "completion", "label"}
        if required.issubset(columns):
            return dataset
        if not allow_synthetic_preferences:
            raise ValueError(
                "KTO requires prompt/completion/label feedback rows. Synthetic feedback is disabled."
            )
        rows = sft_to_kto_rows(dataset, seed)
        if not rows:
            raise ValueError("Could not build KTO examples from the dataset.")
        return _wrap_rows(dataset, rows)
    raise ValueError(f"Unsupported training method: {method}")
