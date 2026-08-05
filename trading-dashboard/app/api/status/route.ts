import { NextResponse } from 'next/server'
import fs from 'fs'
import path from 'path'

const API_BASE = 'http://127.0.0.1:8000/api/v1'
// Read the same generated key src/api/app.py writes to config/api_security.json
// rather than hardcoding a duplicate — that file is gitignored and random per
// checkout, so a hardcoded constant here would silently stop matching it.
const SECURITY_PATH = path.join(process.cwd(), '..', 'config', 'api_security.json')
function getApiKey(): string {
  const data = JSON.parse(fs.readFileSync(SECURITY_PATH, 'utf-8'))
  return data.admin_api_key
}

export async function GET() {
  try {
    const res = await fetch(`${API_BASE}/system/status`, { cache: 'no-store' })
    if (!res.ok) throw new Error(`HTTP ${res.status}`)
    const data = await res.json()
    
    // Format to shape the Next.js UI expects:
    // Next.js UI page.tsx looks at:
    // data.halted, data.live, data.strategies.options_morning.halted
    // Let's return both Next.js UI compatibility fields and raw FastAPI status
    const formatted = {
      ...data,
      halted: !data.new_entries_enabled,
      live: data.execution_enabled,
      strategies: {
        options_morning: { name: "Options Morning Daemon", halted: !data.new_entries_enabled, live: data.execution_enabled },
        morning_scalp: { name: "Morning Stock Scalper", halted: !data.new_entries_enabled, live: false },
        synthetic_wheel: { name: "Synthetic Equity Wheel", halted: !data.new_entries_enabled, live: false },
        bb_scalper: { name: "Bollinger Band Afternoon Scalper", halted: !data.new_entries_enabled, live: false }
      }
    }
    return NextResponse.json(formatted)
  } catch (err: any) {
    return NextResponse.json({ error: 'FastAPI service unavailable', details: err.message }, { status: 503 })
  }
}

export async function POST(req: Request) {
  try {
    const body = await req.json()
    const { strategy, field, value } = body
    
    let route = ''
    let payload = {
      idempotency_key: `nextjs-${Date.now()}`,
      reason: `UI Action: Toggle ${field} of ${strategy} to ${value}`,
      confirm: true
    }
    
    if (field === 'halted') {
      route = value ? 'system/halt' : 'system/resume'
    } else if (field === 'live') {
      route = `strategies/${strategy}/${value ? 'enable' : 'disable'}`
    } else {
      return NextResponse.json({ success: false, error: 'Unsupported control toggle field' }, { status: 400 })
    }
    
    const res = await fetch(`${API_BASE}/${route}`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'X-API-Key': getApiKey()
      },
      body: JSON.stringify(payload),
      cache: 'no-store'
    })
    
    if (res.ok) {
      const statusRes = await fetch(`${API_BASE}/system/status`, { cache: 'no-store' })
      const statusData = await statusRes.json()
      const formatted = {
        ...statusData,
        halted: !statusData.new_entries_enabled,
        live: statusData.execution_enabled,
        strategies: {
          options_morning: { name: "Options Morning Daemon", halted: !statusData.new_entries_enabled, live: statusData.execution_enabled },
          morning_scalp: { name: "Morning Stock Scalper", halted: !statusData.new_entries_enabled, live: false },
          synthetic_wheel: { name: "Synthetic Equity Wheel", halted: !statusData.new_entries_enabled, live: false },
          bb_scalper: { name: "Bollinger Band Afternoon Scalper", halted: !statusData.new_entries_enabled, live: false }
        }
      }
      return NextResponse.json({ success: true, control: formatted })
    } else {
      const text = await res.text()
      return NextResponse.json({ success: false, error: text }, { status: res.status })
    }
  } catch (err: any) {
    return NextResponse.json({ success: false, error: err.message }, { status: 500 })
  }
}
