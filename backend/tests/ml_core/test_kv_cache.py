import torch
from transformers.cache_utils import StaticLayer

from py_worker.ml_core.training.kv_cache import install_kv_dtype_guard


def test_float_keys_copy_onto_bf16_static_cache():
    install_kv_dtype_guard()
    layer = StaticLayer(max_cache_len=4)
    key = torch.zeros(1, 2, 1, 4, dtype=torch.bfloat16)
    value = torch.zeros(1, 2, 1, 4, dtype=torch.bfloat16)
    layer.update(key, value)
    keys, values = layer.update(
        torch.ones(1, 2, 1, 4, dtype=torch.float32),
        torch.ones(1, 2, 1, 4, dtype=torch.float32),
    )
    assert keys.dtype == torch.bfloat16
    assert values.dtype == torch.bfloat16
    assert torch.isfinite(keys[..., 1, :].float()).all()
