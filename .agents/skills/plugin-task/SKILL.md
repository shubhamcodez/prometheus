---
name: plugin-task
description: Call an enabled personal plugin over MCP. Use when the user wants a connector such as GitHub, Gmail, or a custom MCP server.
tools: mcp
domain_concepts: mcp, connector, plugin, integration
inputs: UserPrompt
produces: PluginToolResult
actions_used: mcp.read, mcp.write
requires_state: PluginEnabled
verifiers: mcp_response_ok
---

Use the enabled plugin named in the goal. Call one of its listed tools. Do not invent a server address. If the tool is not approved yet, the reply includes the approval command.
