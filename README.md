# Swing Trade Signal Engine

## Overview

The goal of this repo is to build a disciplined trading research and signal-generation system for short-term swing trades and day-trading watchlists. The system is designed to help a trader identify liquid equities and ETFs with favorable risk-to-reward setups, medium volatility, clear technical structure, and relevant catalysts.

This project is designed to automatically trade a brokerage account. It is designed to generate trade ideas, risk levels, and position sizing so the trader can manually review and approve every trade before execution, but we should also be able to run this autonomsly which is our goal. Figuring out how to execute trades and make sure we are in compliance is key. We will be using Robinhood for our brokerage account. So we will need to figure out how to use their API to execute trades, and we need to make sure that we can do this in a way that is compliant with FINRA rules.

The initial account size assumption is:

```text
Account balance: $500 USD
Max risk per trade: $10–$20
Preferred holding period: intraday to several weeks
Preferred trade type: simple directional long or short trades, 0DTE options, stocks, or ETFs. Vertical Debit Spreads, Vertical Credit Spreads, Covered Calls, Cash Secured Puts, wheel barrel strategy, Naked Puts, covered calls.
```

## Core Goal

Build a Python-based signal engine that can scan the market, identify high-quality long and short candidates, calculate technical indicators, rank setups, and produce clear trade plans. Leverage the robhinhood mcp server located here:

Each trade plan should answer:

```text
What ticker is being watched?
Is the bias long or short?
What is the entry trigger?
Where is the stop loss?
Where are the targets?
How many shares can be traded based on account risk?
What technical or catalyst-based reason supports the setup?
What invalidates the trade?
```

## Trading Philosophy

The system should avoid emotional trading and focus on repeatable setups.

The preferred setup characteristics are:

```text
Medium volatility, not too jumpy and not too sleepy
Strong volume so entries and exits are realistic
Clear support and resistance levels
Price showing early signs of trend strength or breakdown
Good risk-to-reward before entry
Defined stop loss before the trade is placed
No chasing opening gaps
No trading without confirmation
```

## Initial Screening Criteria

The first version of the screener should focus on equities and ETFs that match the following criteria:

```text
ATR% between 4% and 5%
Average daily volume greater than 500,000 shares
Price within 0% to 10% of a key simple moving average setup
Clear directional bias based on trend, momentum, and relative strength
```

ATR% should be calculated as:

```text
ATR% = Average True Range / Current Price * 100
```

## Long Candidate Criteria

The engine should identify long candidates that show early signs of trend strength.

Preferred long characteristics:

```text
Price above or reclaiming the 20-day SMA
20-day SMA above or curling toward the 50-day SMA
Price above VWAP during intraday confirmation
Relative strength versus SPY or QQQ
Volume expansion on green candles
Clean breakout or pullback-to-support pattern
Positive catalyst or sector tailwind
```

Example long thesis:

```text
Ticker XYZ is holding above the 20-day SMA, volume is expanding, ATR% is within range, and price is breaking above short-term resistance. A long setup is valid only if price confirms above the trigger level and holds VWAP.
```

## Short Candidate Criteria

The system should also locate equities and ETFs that may be vulnerable to downside moves, especially in a recession or risk-off environment.

Preferred short characteristics:

```text
Price below the 20-day or 50-day SMA
Failed bounce into resistance
Weak relative strength versus SPY or QQQ
High valuation or crowded AI/theme exposure
Breakdown from support
Volume expansion on red candles
Negative catalyst or macro pressure
```

The current macro thesis being explored:

```text
If a recession emerges, highly valued AI, semiconductor, cloud, consumer discretionary, and speculative growth names may be hit hard. The system should watch for breakdowns in these areas, especially when price action confirms weakness.
```

Potential short watchlist categories:

```text
AI infrastructure names
Semiconductors
High-multiple software
Consumer discretionary
Leveraged or speculative growth stocks
Broad tech ETFs if market risk-off accelerates
```

## Geopolitical / Macro Event Handling

The engine should support a macro-event mode for events such as:

```text
War escalation
Oil shocks
Inflation surprises
Fed rate decisions
Recession data
Major earnings revisions
Credit stress
```

When geopolitical risk rises, the engine should shift focus toward:

```text
Oil and energy ETFs
Gold and safe-haven assets
Defense and aerospace names
Volatility instruments
Short setups in high-beta tech and speculative growth
```

The system should avoid blindly shorting gaps lower. Instead, it should wait for failed bounces, VWAP rejection, or opening range breakdowns.

## Risk Management Rules

Risk management is the most important part of this repo.

Default account rules:

```text
Account size: $500
Risk per trade: 1% to 2%, if oppurtunity is good we can increase this to 5%
Max dollar risk per trade: $10 to $20, if oppurtunity is good we can increase this to $25
Max open trades: 1 to 2, if oppurtunity is good we can increase this to 3
No trade without a stop loss
No averaging down
No revenge trading
No entering trades in the first 5 minutes of the session
Prefer waiting 15 to 30 minutes after market open
```

Position size formula:

```text
Shares = Max Dollar Risk / Absolute Value(Entry Price - Stop Price)
```

Example:

```text
Account balance: $500
Max risk: $20
Entry: $40.50
Stop: $42.25
Risk per share: $1.75
Position size: 11 shares
```

## Trade Plan Output Format

The engine should output trade plans in a concise format:

```text
Ticker: SMCI
Bias: Short
Entry trigger: Below $40.50
Stop loss: $42.25
Target 1: $38.00
Target 2: $35.50
Risk per share: $1.75
Max shares for $20 risk: 11
Setup quality: A-
Reason: Failed bounce, weak relative strength, AI-capex downside exposure, volume confirmation.
Invalidation: Price reclaims VWAP and holds above resistance.
```

## What This Repo Will Do

This repo should eventually support:

```text
Pulling historical OHLCV data
Calculating ATR, SMA, RSI, VWAP, relative strength, and volume trends
Screening stocks based on volatility and liquidity
Finding long and short candidates
Ranking trade setups
Generating position sizes
Producing daily watchlists
Generating pre-market and intraday notes
Summarizing catalysts and macro risk
Exporting results to terminal, Markdown, CSV, or dashboard
```

## What This Repo Will Not Do Initially

The system should not:
- Store credentials, passwords, or bypass standard Robinhood security controls. All authentication is routed via a secure official Robinhood browser-based portal.
- Risk funds from your primary Robinhood account. The Robinhood MCP server restricts operations exclusively to your dedicated Agentic Trading sub-account.

## Brokerage Execution Philosophy

This system leverages the Model Context Protocol (MCP) to connect directly to Robinhood's Agentic Trading infrastructure. The execution pipeline is as follows:

```text
Robinhood MCP Server (SSE) <---> mcp-remote Bridge <---> Python MCP Client <---> HeadAgent Screener <---> Automated Order Execution
```

Every trade setup generated by the `HeadAgent` that passes liquidity, volatility, and position-sizing rules is automatically submitted to the Robinhood Agentic Trading sub-account.

## Suggested Data Providers

Possible market data sources:

```text
Robinhood MCP server
Polygon.io
Alpaca Market Data
Finnhub
Alpha Vantage
Yahoo Finance for prototype only
```

The initial prototype can use free or low-cost data, but production-quality screening should use a reliable market data API.

## Suggested Repo Structure

```text
swing-trade-signal-engine/
  README.md
  .env.example
  requirements.txt
  src/
    main.py
    config.py
    agents/
      head_agent.py
    data/
      market_data_client.py
      news_client.py
    indicators/
      atr.py
      sma.py
      rsi.py
      vwap.py
      relative_strength.py
    screeners/
      day_trade_screener.py
      short_screener.py
    risk/
      position_sizing.py
    signals/
      trade_signal.py
    reports/
      generate_watchlist.py
  tests/
    test_atr.py
    test_position_sizing.py
```

## Head Agent Responsibility

The head agent should orchestrate the full process.

Responsibilities:

```text
Load configuration
Define account risk limits
Pull market data
Run technical indicators
Run long and short screeners
Apply macro context
Generate trade plans
Rank trade candidates
Reject trades that fail risk rules
Output the final watchlist
```

The head agent should place trades.

## MVP Acceptance Criteria

The first MVP is complete when:

```text
The app accepts a ticker universe.
The app pulls daily price and volume data.
The app calculates ATR%, 20-day SMA, 50-day SMA, 200-day SMA, RSI, and average volume.
The app filters for ATR% between 4% and 5%.
The app filters for average volume above 500,000 shares.
The app ranks long and short candidates.
The app generates entry, stop, target, and position size.
The app outputs a clean Markdown or terminal watchlist.
The app never submits live trades automatically.
```

## Future Enhancements

Potential future features:

```text
Pre-market gap scanner
Intraday VWAP confirmation
News sentiment engine
Earnings calendar filter
War/oil/geopolitical macro mode
AI-bubble downside basket
Paper-trading simulator
Backtesting engine
Slack/Discord/Teams alerts
Streamlit dashboard
Brokerage API integration with manual approval only
```

## Development Notes

Start simple. The first goal is not to build the perfect trading system. The first goal is to build a repeatable process that prevents impulsive trades and produces clear trade plans.

The system should always prefer:

```text
Clear setup over excitement
Risk management over prediction
Confirmation over guessing
Small losses over blown accounts
Repeatability over randomness
```
