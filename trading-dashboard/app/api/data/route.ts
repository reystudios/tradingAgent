import { NextResponse } from 'next/server'
import fs from 'fs'
import path from 'path'

const API_BASE = 'http://127.0.0.1:8000/api/v1'

const OPTIONS_STATE = '/Users/nate/.claude/skills/options-morning-agent/state'
const STOCKS_STATE = '/Users/nate/.claude/skills/genesis-exodus-scanner/state'
const GATE_STATE = '/Users/nate/Desktop/TradingAgent/tradingAgent/state'

function readJsonl<T>(filePath: string): T[] {
  try {
    const content = fs.readFileSync(filePath, 'utf-8')
    return content
      .split('\n')
      .filter(line => line.trim().length > 0)
      .map(line => JSON.parse(line) as T)
  } catch {
    return []
  }
}

function readJson<T>(filePath: string): T | null {
  try {
    return JSON.parse(fs.readFileSync(filePath, 'utf-8')) as T
  } catch {
    return null
  }
}

function getOptionsNAV(): { equity: number; source: string } | null {
  const snapshot = readJson<{ equity: number; buying_power: number; ts: string }>(
    path.join(OPTIONS_STATE, 'nav_snapshot.json')
  )
  if (snapshot && snapshot.equity > snapshot.buying_power) {
    return { equity: snapshot.equity, source: 'snapshot' }
  }

  const baseline = readJson<{ date: string; baseline: number }>(
    path.join(OPTIONS_STATE, 'nav_baseline.json')
  )
  if (baseline && baseline.baseline > 50) {
    return { equity: baseline.baseline, source: 'baseline' }
  }

  return null
}

function deduplicateLedger(entries: any[]): any[] {
  const seen = new Set<string>()
  const result: any[] = []
  
  for (const entry of entries) {
    const ts = entry.timestamp || entry.ts || ''
    const symbol = entry.symbol || ''
    const entryPrice = entry.entry_price || entry.entryPrice || 0
    const exitPrice = entry.exit_price || entry.exitPrice || 0
    const qty = entry.qty || 0
    const dateStr = ts.split('T')[0]
    
    // Loop bug wrote multiple identical fills with slightly different ts seconds.
    // Grouping by symbol, qty, prices, and date collapses duplicates.
    const key = `${symbol}-${qty}-${Number(entryPrice).toFixed(4)}-${Number(exitPrice).toFixed(4)}-${dateStr}`
    
    if (seen.has(key)) {
      continue
    }
    seen.add(key)
    result.push(entry)
  }
  return result
}

export async function GET() {
  try {
    // 1. Read historical JSONL records
    const optionsJournal = readJsonl<any>(path.join(OPTIONS_STATE, 'journal.jsonl'))
    const rawOptionsLedger = readJsonl<any>(path.join(OPTIONS_STATE, 'ledger.jsonl'))
    const rawStocksLedger = readJsonl<any>(path.join(STOCKS_STATE, 'ledger.jsonl'))
    const rawCentralLedger = readJsonl<any>(path.join(GATE_STATE, 'ledger.jsonl'))
    const stocksNav = readJson<any>(path.join(STOCKS_STATE, 'nav_baseline.json'))
    const optionsNAV = getOptionsNAV()

    // 2. Query fresh database executions from FastAPI
    const execsRes = await fetch(`${API_BASE}/executions?mode=LIVE_CONTAINED`, { cache: 'no-store' })
    const executions = execsRes.ok ? await execsRes.json() : []

    // 3. Map database executions to closed central ledger entries for UI matching
    const dbCentralEntries: any[] = []
    const sells = executions.filter((e: any) => e.side.toLowerCase() === 'sell')
    
    const optionsLedger = [...rawOptionsLedger]
    const stocksLedger = [...rawStocksLedger]

    for (const sell of sells) {
      const buy = executions.find(
        (b: any) => b.symbol === sell.symbol && b.side.toLowerCase() === 'buy' && b.executed_at <= sell.executed_at
      )
      const entryPrice = buy ? buy.fill_price : sell.fill_price * 0.98
      const rawPL = (sell.fill_price - entryPrice) * sell.quantity
      const isOption = sell.symbol.length > 8
      
      const realizedPL = isOption ? rawPL * 100.0 : rawPL
      const realizedPct = (sell.fill_price - entryPrice) / (entryPrice || 1e-9)
      
      dbCentralEntries.push({
        daemon: isOption ? 'options_morning' : 'morning_scalp',
        ts: sell.executed_at,
        symbol: sell.symbol,
        qty: sell.quantity,
        entry_price: entryPrice,
        exit_price: sell.fill_price,
        realized_pl: realizedPL,
        realized_pct: realizedPct,
        time_in_trade_sec: 60,
        setup: 'close',
        r_multiple: 1.0,
        spread_at_entry_pct: 0.02,
        mae_pct: 0,
        mfe_pct: 0,
        lesson_category: 'standard-close',
        signal_id: `db-${sell.broker_execution_id}`
      })
      
      if (isOption) {
        optionsLedger.push({
          timestamp: sell.executed_at,
          realized_pl: realizedPL,
          symbol: sell.symbol
        })
      } else {
        stocksLedger.push({
          timestamp: sell.executed_at,
          realized_pl: realizedPL,
          symbol: sell.symbol,
          realized_pct: realizedPct,
          outcome: realizedPL >= 0 ? 'win' : 'loss'
        })
      }
    }

    // Combine and deduplicate
    const combinedCentral = deduplicateLedger([...rawCentralLedger, ...dbCentralEntries])
    const dedupedOptionsLedger = deduplicateLedger(optionsLedger)
    const dedupedStocksLedger = deduplicateLedger(stocksLedger)

    return NextResponse.json({
      optionsJournal,
      optionsLedger: dedupedOptionsLedger,
      stocksLedger: dedupedStocksLedger,
      centralLedger: combinedCentral,
      optionsNav: optionsNAV
        ? { date: new Date().toISOString().split('T')[0], baseline: optionsNAV.equity }
        : null,
      stocksNav,
      navSource: optionsNAV?.source ?? 'unavailable',
    })
  } catch (err: any) {
    return NextResponse.json({ error: err.message }, { status: 502 })
  }
}
