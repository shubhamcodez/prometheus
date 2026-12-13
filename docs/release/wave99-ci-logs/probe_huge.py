import tempfile, unittest
from pathlib import Path
from unittest.mock import patch

def main():
    from config import _invalidate_config_cache, get_llm_provider, get_settings_repair
    _invalidate_config_cache()
    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / "prometheus-config.yaml"
        path.write_text("llm_provider: xai\nmark: KEEP\n", encoding="utf-8")
        with patch("config._config_yaml_path", return_value=path):
            _invalidate_config_cache()
            print("first", get_llm_provider())
            huge = "llm_provider: xai\nmark: KEEP" + ("A" * 80) + "SECRET-TAIL\n"
            path.write_text(huge, encoding="utf-8")
            before = path.read_bytes()
            _invalidate_config_cache()
            with patch("config._SETTINGS_MAX", 40):
                provider = get_llm_provider()
            print("provider", provider)
            print("live exists", path.exists(), "size", path.stat().st_size if path.exists() else None)
            print("live head", path.read_text(encoding="utf-8")[:80] if path.exists() else None)
            corrupt = Path(td) / "prometheus-config.yaml.corrupt"
            print("corrupt", corrupt.exists(), corrupt.stat().st_size if corrupt.exists() else None)
            if corrupt.exists():
                print("corrupt==before", corrupt.read_bytes()==before)
            print("repair", get_settings_repair())
            print("td listing", list(Path(td).iterdir()))

main()
