---
name: market-data
description: Look up a quote, valuation, or comparison from market data. Use for tickers, P/E, and prices without a custom plot.
tools: finance
domain_concepts: finance, stocks, equities, tickers, valuation, ytd
inputs: UserPrompt
produces: MarketBundle, QuoteSummary
actions_used: finance
verifiers: yfinance_bundle_non_empty
---

Answer from the market data. When the goal also asks for a chart or a calculation, say so in the result so a later subagent can run code-task.
