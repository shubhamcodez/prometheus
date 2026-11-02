"""Claude Messages API adapter: no network."""
import unittest

from agents.models import get_llm_client
from agents.models.anthropic_client import (
    build_messages_request,
    delta_texts,
    text_from_message,
    to_anthropic_messages,
)


class AnthropicClientTests(unittest.TestCase):
    def test_client_module(self):
        self.assertIs(get_llm_client("anthropic"), get_llm_client("claude"))
        self.assertEqual(get_llm_client("anthropic").CHAT_MODEL, "claude-opus-5-5")

    def test_system_and_image_conversion(self):
        system, turns = to_anthropic_messages(
            [
                {"role": "system", "content": "Be brief."},
                {"role": "assistant", "content": "Earlier."},
                {"role": "user", "content": "Hi"},
                {"role": "user", "content": "Again"},
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "Look"},
                        {
                            "type": "image_url",
                            "image_url": {"url": "data:image/png;base64,abcd"},
                        },
                    ],
                },
            ]
        )
        self.assertEqual(system, "Be brief.")
        self.assertEqual(turns[0]["role"], "user")
        self.assertEqual(turns[0]["content"][0]["text"], "(continued)")
        user = turns[-1]
        self.assertEqual(user["role"], "user")
        texts = [b.get("text") for b in user["content"] if b["type"] == "text"]
        self.assertEqual(texts, ["Hi", "Again", "Look"])
        image = next(b for b in user["content"] if b["type"] == "image")
        self.assertEqual(image["source"], {"type": "base64", "media_type": "image/png", "data": "abcd"})

    def test_request_uses_effort_and_drops_prefill(self):
        body = build_messages_request(
            [
                {"role": "user", "content": "Hi"},
                {"role": "assistant", "content": "Hello"},
            ],
            model="claude-opus-5-5",
            max_tokens=100,
            effort="high",
        )
        self.assertEqual(body["model"], "claude-opus-5-5")
        self.assertEqual(body["max_tokens"], 4096)
        wide = build_messages_request(
            [{"role": "user", "content": "Hi"}],
            model="claude-opus-5-5",
            max_tokens=200_000,
            effort="low",
        )
        self.assertEqual(wide["max_tokens"], 128_000)
        self.assertEqual(body["output_config"], {"effort": "high"})
        self.assertNotIn("temperature", body)
        self.assertEqual(body["messages"][-1]["role"], "user")

    def test_text_skips_thinking_and_stream_errors(self):
        text = text_from_message(
            {
                "content": [
                    {"type": "thinking", "thinking": "secret"},
                    {"type": "text", "text": "Hello"},
                ]
            }
        )
        self.assertEqual(text, "Hello")
        self.assertEqual(
            delta_texts('data: {"type":"content_block_delta","delta":{"type":"text_delta","text":"Hi"}}'),
            ["Hi"],
        )
        self.assertEqual(
            delta_texts('data: {"type":"content_block_delta","delta":{"type":"thinking_delta","thinking":"x"}}'),
            [],
        )
        with self.assertRaises(RuntimeError):
            delta_texts('data: {"type":"error","error":{"message":"bad key"}}')


if __name__ == "__main__":
    unittest.main()
