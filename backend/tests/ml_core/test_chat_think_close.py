from py_worker.ml_core.training.chat_format import close_forced_think


def test_close_forced_think_appends_end_tag() -> None:
    prompt = "<|im_start|>assistant\n<think>"
    assert close_forced_think(prompt) == "<|im_start|>assistant\n<think></think>\n"


def test_close_forced_think_noop_when_already_closed() -> None:
    prompt = "<|im_start|>assistant\n<think>hi</think>\n"
    assert close_forced_think(prompt) == prompt


def test_close_forced_think_noop_without_think() -> None:
    prompt = "<|im_start|>assistant\n"
    assert close_forced_think(prompt) == prompt
