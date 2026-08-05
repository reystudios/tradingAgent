import type { Trade } from './types'

export interface Lesson {
  rule: 'A-overbought' | 'A-oversold' | 'B-midday' | 'C-spread' | 'D-low-beta' | 'generic'
  title: string
  description: string
  recommendation: string
}

// Rule D: low-beta defensive/staple tickers to avoid for options
const LOW_BETA_TICKERS = new Set([
  'KO', 'PG', 'JNJ', 'MCD', 'WMT', 'T', 'VZ', 'XOM', 'CVX',
  'SO', 'DUK', 'ED', 'CL', 'KMB', 'GIS', 'MMM', 'PEP', 'MO',
])

function parseRSI(reason: string): number | null {
  const m = reason.match(/RSI_5m=(\d+\.?\d*)/i)
  return m ? parseFloat(m[1]) : null
}

/** Returns hour and minute from an ISO timestamp string (assumes ET, no TZ conversion). */
function entryTimeMinutes(timestamp: string): number {
  const timePart = timestamp.split('T')[1] ?? ''
  const [h, m] = timePart.split(':').map(Number)
  return (h ?? 0) * 60 + (m ?? 0)
}

export function getLessonLearned(trade: Trade): Lesson | null {
  if (trade.outcome !== 'loss') return null

  const rsi = trade.entryReason ? parseRSI(trade.entryReason) : null
  const totalMins = entryTimeMinutes(trade.entryTimestamp)
  const ticker = trade.symbol.toUpperCase()

  // Rule A — Overbought call entry
  if (rsi !== null && trade.optionType === 'call' && rsi >= 70) {
    return {
      rule: 'A-overbought',
      title: 'RSI Overbought Entry',
      description: `Entered a long Call when 5-minute RSI was overbought (RSI ${rsi} ≥ 70). Price immediately mean-reverted, triggering a tight stop-loss.`,
      recommendation: 'Cap maximum entry RSI to 65 for calls, or wait for a pullback before entering.',
    }
  }

  // Rule A — Oversold put entry
  if (rsi !== null && trade.optionType === 'put' && rsi <= 35) {
    return {
      rule: 'A-oversold',
      title: 'RSI Oversold Entry',
      description: `Entered a Put at the bottom of a fast drop (RSI ${rsi} ≤ 35). Stock bounced shortly after, hitting the stop-loss.`,
      recommendation: 'Avoid buying Puts at extreme oversold lows; wait for a dead-cat bounce to reject resistance first.',
    }
  }

  // Rule B — Midday lull: 11:30 AM–2:00 PM ET
  const MIDDAY_START = 11 * 60 + 30
  const MIDDAY_END = 14 * 60
  if (totalMins >= MIDDAY_START && totalMins < MIDDAY_END) {
    return {
      rule: 'B-midday',
      title: 'Midday Lull Chop',
      description: 'Position opened during the low-volume midday block (11:30 AM – 2:00 PM ET). Choppy, directionless price action easily triggers tight option stops.',
      recommendation: 'Restrict new entries to the Morning Golden Hour (9:35 AM – 10:30 AM ET) where momentum is cleanest.',
    }
  }

  // Rule D — Low-beta defensive asset
  if (LOW_BETA_TICKERS.has(ticker)) {
    return {
      rule: 'D-low-beta',
      title: 'Low Volatility Staple',
      description: `${ticker} is a low-beta defensive stock that does not move fast enough for rapid option premium gains, making it vulnerable to time decay (theta) and spread friction.`,
      recommendation: 'Focus on high-beta, high-momentum ETFs (SPY, QQQ) or growth leaders (AAPL, TSLA) where options moves are faster.',
    }
  }

  // Generic fallback
  return {
    rule: 'generic',
    title: 'Stop-Loss Triggered',
    description: 'The position hit its stop-loss limit. Entry conditions did not sustain directional momentum long enough for the option to gain value.',
    recommendation: 'Review entry RSI level, time of day, and the asset\'s beta/volatility profile before the next trade.',
  }
}

/** For winning trades — summarise why it worked based on the entry reason string. */
export function getWinSummary(trade: Trade): string {
  if (!trade.entryReason) return 'Momentum aligned correctly, reaching take-profit before reversal.'

  const rsi = parseRSI(trade.entryReason)
  const hasSMA = /SMA/i.test(trade.entryReason)
  const isBullish = /bullish/i.test(trade.entryReason)

  if (rsi && rsi >= 45 && rsi < 70 && hasSMA) {
    return `Optimal entry: RSI at ${rsi} (healthy momentum, not overbought) with price above SMA-20/50 confluence. Textbook setup.`
  }
  if (hasSMA && isBullish) {
    return 'Price confirmed above daily SMA-20/50 with sufficient RSI momentum — rode the trend to take-profit.'
  }
  return 'Entry momentum aligned correctly, reaching take-profit target before reversal.'
}
