import { NextResponse } from 'next/server'

const API_BASE = 'http://127.0.0.1:8000/api/v1'

export async function GET() {
  try {
    const statusRes = await fetch(`${API_BASE}/system/status?mode=LIVE_CONTAINED`, { cache: 'no-store' })
    const statusData = statusRes.ok ? await statusRes.json() : null

    const analyticsRes = await fetch(`${API_BASE}/analytics/summary?mode=LIVE_CONTAINED`, { cache: 'no-store' })
    const analyticsData = analyticsRes.ok ? await analyticsRes.json() : {}

    const universeRes = await fetch(`${API_BASE}/universe`, { cache: 'no-store' })
    const universeData = universeRes.ok ? await universeRes.json() : []

    // Compile scoreboard format matching Next.js UI expected properties
    const scoreboard = Object.keys(analyticsData).map((key: string) => {
      const data = analyticsData[key]
      return {
        ruleId: data.strategy_id,
        status: "active",
        triggers: data.total_trades,
        saves: data.win_count,
        falseBlocks: data.loss_count,
        netSavedUsd: data.expectancy,
        evaluated: data.total_trades
      }
    })

    return NextResponse.json({
      blocks: [],
      counterfactuals: [],
      pendingCount: 0,
      rules: [],
      rulesVersion: 0,
      rulesUpdatedAt: null,
      dayTrades: 0,
      dailyPnl: statusData?.daily_drawdown?.realized_pct ?? 0.0,
      weeklyPnl: 0.0,
      scoreboard: scoreboard,
      universeScores: universeData
    })
  } catch (err: any) {
    return NextResponse.json({ error: err.message }, { status: 502 })
  }
}
