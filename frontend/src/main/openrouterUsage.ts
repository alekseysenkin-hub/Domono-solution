import { loadApiKey } from './apiKey'

/** A spending budget on the key (guardrail, workspace or the key's own limit), in USD. */
export interface KeyBudget {
  scope: string
  limit_usd: number
  spend_usd: number
  remaining_usd: number
  reset_interval: 'daily' | 'weekly' | 'monthly' | null // null: lifetime
  resets_at: string | null
}

/**
 * Usage of the stored OpenRouter key, from GET /api/v1/key. Amounts are USD; daily, weekly
 * (Monday to Sunday) and monthly periods are UTC. Only these fields reach the renderer.
 */
export interface OpenRouterKeyUsage {
  label: string // masked key, e.g. "sk-or-v1-0e6...1c96"
  limit: number | null // null: no spending limit
  limit_remaining: number | null
  limit_reset: 'daily' | 'weekly' | 'monthly' | null // null: the limit never resets
  usage: number // all time, OpenRouter credits only
  usage_daily: number
  usage_weekly: number
  usage_monthly: number
  byok_usage: number // bring-your-own-key spend at external providers
  byok_usage_daily: number
  byok_usage_weekly: number
  byok_usage_monthly: number
  include_byok_in_limit: boolean
  is_free_tier: boolean
  expires_at: string | null
  effective_budget: KeyBudget | null // the budget that blocks requests first
  free_model_daily_requests: { used: number; limit: number; remaining: number } | null
  fetched_at: string
}

const BASE_URL = process.env['DOMONO_OPENROUTER_BASE_URL'] || 'https://openrouter.ai/api/v1'

const num = (v: unknown): number => (typeof v === 'number' && Number.isFinite(v) ? v : 0)
const numOrNull = (v: unknown): number | null =>
  typeof v === 'number' && Number.isFinite(v) ? v : null
const strOrNull = (v: unknown): string | null => (typeof v === 'string' ? v : null)
const period = (v: unknown): KeyBudget['reset_interval'] =>
  v === 'daily' || v === 'weekly' || v === 'monthly' ? v : null

function budget(v: unknown): KeyBudget | null {
  if (!v || typeof v !== 'object') return null
  const b = v as Record<string, unknown>
  return {
    scope: typeof b.scope === 'string' ? b.scope : 'budget',
    limit_usd: num(b.limit_usd),
    spend_usd: num(b.spend_usd),
    remaining_usd: num(b.remaining_usd),
    reset_interval: period(b.reset_interval),
    resets_at: strOrNull(b.resets_at)
  }
}

/** Asks OpenRouter about the stored key. The key itself never leaves the main process. */
export async function openRouterKeyUsage(): Promise<OpenRouterKeyUsage> {
  const key = loadApiKey('openrouter')
  if (!key) throw new Error('No OpenRouter API key is set. Add it in the Settings tab.')
  let res: Response
  try {
    res = await fetch(`${BASE_URL}/key`, {
      headers: { Authorization: `Bearer ${key}` },
      signal: AbortSignal.timeout(15_000)
    })
  } catch {
    throw new Error('Could not reach OpenRouter. Check the internet connection and try again.')
  }
  if (res.status === 401) throw new Error('OpenRouter rejected the API key. Check it in Settings.')
  if (res.status === 429) throw new Error('OpenRouter is busy. Wait a few seconds and try again.')
  if (!res.ok) throw new Error(`OpenRouter error ${res.status}. Try again later.`)
  const body = (await res.json().catch(() => null)) as { data?: Record<string, unknown> } | null
  const d = body?.data
  if (!d || typeof d !== 'object') throw new Error('OpenRouter returned an unexpected answer.')
  const free = d.free_model_daily_requests as Record<string, unknown> | null | undefined
  return {
    label: typeof d.label === 'string' ? d.label : '',
    limit: numOrNull(d.limit),
    limit_remaining: numOrNull(d.limit_remaining),
    limit_reset: period(d.limit_reset),
    usage: num(d.usage),
    usage_daily: num(d.usage_daily),
    usage_weekly: num(d.usage_weekly),
    usage_monthly: num(d.usage_monthly),
    byok_usage: num(d.byok_usage),
    byok_usage_daily: num(d.byok_usage_daily),
    byok_usage_weekly: num(d.byok_usage_weekly),
    byok_usage_monthly: num(d.byok_usage_monthly),
    include_byok_in_limit: d.include_byok_in_limit === true,
    is_free_tier: d.is_free_tier === true,
    expires_at: strOrNull(d.expires_at),
    effective_budget: budget(d.effective_budget),
    free_model_daily_requests:
      free && typeof free === 'object'
        ? { used: num(free.used), limit: num(free.limit), remaining: num(free.remaining) }
        : null,
    fetched_at: new Date().toISOString()
  }
}
