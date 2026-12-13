from py_worker.ml_core.training.chat_format import conversational_rows, row_to_messages


def test_row_to_messages_keeps_tool_calls() -> None:
    row = {
        "messages": [
            {"role": "user", "content": "Quote AAPL"},
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "type": "function",
                        "function": {
                            "name": "get_quote",
                            "arguments": {"symbol": "AAPL"},
                        },
                    }
                ],
            },
            {
                "role": "tool",
                "name": "get_quote",
                "content": '{"last": 1.0}',
            },
            {"role": "assistant", "content": 'Final: {"action":"hold"}'},
        ],
        "tools": [{"name": "get_quote"}],
    }
    msgs = row_to_messages(row)
    assert msgs[1]["tool_calls"][0]["function"]["name"] == "get_quote"
    assert msgs[2]["role"] == "tool"
    conv = conversational_rows([row])[0]
    assert "tools" in conv
    assert conv["messages"][1]["tool_calls"]
