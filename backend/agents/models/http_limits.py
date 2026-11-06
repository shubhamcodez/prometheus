"""Shared HTTP limits for OpenAI-compatible clients."""
import os


def llm_http_limits() -> dict:
    """QA-59: the OpenAI SDK default is 600 s read timeout x 3 attempts, so one stalled
    completion froze the agent loop for up to 30 min. Bound it (env PROMETHEUS_LLM_TIMEOUT)."""
    import httpx
    try:
        read = float(os.environ.get("PROMETHEUS_LLM_TIMEOUT") or 180)
    except ValueError:
        read = 180.0
    return {"timeout": httpx.Timeout(read, connect=15.0), "max_retries": 1}
