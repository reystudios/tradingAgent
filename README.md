# Trading Agents

A collection of independent, terminal-run trading agents. Each agent lives in its own subfolder with its own README, config, and dependencies — they don't share code or state.

## Agents

### [Swing Trade Signal Engine](./swing-trade-signal-engine/README.md)

Equities/ETF swing-trade signal generator and (eventual) Robinhood execution engine. Screens for liquid tickers with favorable volatility/volume/trend setups, produces entry/stop/target trade plans sized to a small ($500) account, and is built toward autonomous execution via a Robinhood MCP server under FINRA-compliant guardrails.

### [Polymarket Macro Edge Agent](./polymarket-macro-agent/README.md)

Prediction-market trading agent for Polymarket, trading a watchlist of commodities (gold, oil, copper, silver), Bitcoin, and individual companies/brands with a live Polymarket market. Built on top of the `polymarket-pipeline` reference project as a multi-agent/multi-daemon system: independent sub-agent daemons (quant momentum, curated trusted-source news sentiment, X social-buzz hidden-edge detection, financial/economic calendar) each publish signals to a shared bus, and a master agent daemon combines every quant-anchored signal combination into its own independent edge candidate — quant is always required, never trading off a single signal, and never requiring every signal to agree at once. Dry-run by default, quarter-Kelly sizing, backtested per signal combination before any live capital is used.

## Repo Conventions

```text
Each agent is self-contained in its own folder (its own README, .env.example, requirements.txt).
Dry-run / paper-trading mode is the default for every agent — live execution is opt-in and explicit.
Risk management and position sizing come before signal sophistication.
No agent stores brokerage or exchange credentials directly — auth goes through official, secure channels (MCP servers, .env-based API keys never committed).
```
