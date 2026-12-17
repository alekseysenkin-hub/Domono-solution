import { useCallback, useEffect, useState } from 'react'
import { errorMessage } from '../api'

type Usage = Awaited<ReturnType<typeof window.api.openRouterKeyUsage>>

const PERIOD: Record<string, string> = { daily: 'daily', weekly: 'weekly', monthly: 'monthly' }

const BUDGET_SCOPE: Record<string, string> = {
  workspace: 'Workspace budget',
  workspace_default_member: 'Workspace member budget',
  workspace_default_key: 'Workspace key budget',
  member: 'Member budget',
  api_key: 'Key guardrail budget',
  key_limit: 'Key limit'
}

/** US dollars; amounts under $1 keep 4 decimals so small test runs don't show as $0.00. */
function usd(v: number): string {
  const small = v !== 0 && Math.abs(v) < 1
  return new Intl.NumberFormat('en-US', {
    style: 'currency',
    currency: 'USD',
    minimumFractionDigits: 2,
    maximumFractionDigits: small ? 4 : 2
  }).format(v)
}

const date = (iso: string): string =>
  new Date(iso).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' })

/** "OpenRouter usage" tab: spending of the stored key, asked by the main process. */
export default function OpenRouterUsage({ hasKey }: { hasKey: boolean }): React.JSX.Element {
  const [usage, setUsage] = useState<Usage | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(false)

  const refresh = useCallback(async (): Promise<void> => {
    setLoading(true)
    setError(null)
    try {
      setUsage(await window.api.openRouterKeyUsage())
    } catch (e) {
      setError(errorMessage(e))
    } finally {
      setLoading(false)
    }
  }, [])

  // First load when the tab opens; the Refresh button uses refresh().
  useEffect(() => {
    if (!hasKey) return
    let live = true
    window.api.openRouterKeyUsage().then(
      (u) => live && setUsage(u),
      (e) => live && setError(errorMessage(e))
    )
    return () => {
      live = false
    }
  }, [hasKey])

  if (!hasKey) {
    return (
      <p className="muted usage__empty">
        No OpenRouter API key is set. Add one in the Settings tab (choose OpenRouter as the AI
        provider) to see how much it has spent.
      </p>
    )
  }

  const byok = usage !== null && usage.byok_usage > 0
  const tiles: [string, number, number][] = usage
    ? [
        ['Today', usage.usage_daily, usage.byok_usage_daily],
        ['This week', usage.usage_weekly, usage.byok_usage_weekly],
        ['This month', usage.usage_monthly, usage.byok_usage_monthly],
        ['All time', usage.usage, usage.byok_usage]
      ]
    : []

  return (
    <div className="usage">
      {error && <div className="alert alert--error">{error}</div>}
      {!usage && !error && <p className="muted">Loading…</p>}
      {usage && (
        <>
          <p className="usage__key">
            <code>{usage.label}</code>
            {usage.is_free_tier && <span className="chip">Free tier</span>}
            {usage.expires_at && <span className="chip">Expires {date(usage.expires_at)}</span>}
          </p>

          <h3>Spending limit</h3>
          <LimitView usage={usage} />

          <h3>Spending</h3>
          <div className="usage-grid">
            {tiles.map(([label, credits, external]) => (
              <div className="usage-tile" key={label}>
                <div className="usage-tile__label">{label}</div>
                <div className="usage-tile__value">{usd(credits)}</div>
                {byok && <div className="usage-tile__sub">+ {usd(external)} BYOK</div>}
              </div>
            ))}
          </div>
          {byok && (
            <p className="muted hint">
              BYOK: spending with your own provider keys through OpenRouter, billed by those
              providers.
            </p>
          )}

          {usage.free_model_daily_requests && usage.free_model_daily_requests.limit > 0 && (
            <>
              <h3>Free models</h3>
              <p>
                {usage.free_model_daily_requests.used} of {usage.free_model_daily_requests.limit}{' '}
                requests to free models used today.
              </p>
            </>
          )}
        </>
      )}
      <div className="form-row usage__footer">
        <button className="btn" onClick={refresh} disabled={loading}>
          {loading ? 'Refreshing…' : 'Refresh'}
        </button>
        <span className="muted hint">
          {usage && `Updated ${new Date(usage.fetched_at).toLocaleTimeString()}. `}
          Amounts are in US dollars. Days, weeks (Monday to Sunday) and months are counted in UTC.
        </span>
      </div>
    </div>
  )
}

function LimitView({ usage }: { usage: Usage }): React.JSX.Element {
  const budget = usage.effective_budget
  if (usage.limit === null && !budget) {
    return <p>No spending limit is set on this key.</p>
  }
  return (
    <>
      {usage.limit !== null && usage.limit_remaining !== null && (
        <Meter
          title="Key limit"
          limit={usage.limit}
          remaining={usage.limit_remaining}
          resets={
            usage.limit_reset
              ? `Resets ${PERIOD[usage.limit_reset]} (UTC)${usage.include_byok_in_limit ? ', BYOK included' : ''}.`
              : 'Never resets.'
          }
        />
      )}
      {budget && budget.scope !== 'key_limit' && (
        <Meter
          title={`${BUDGET_SCOPE[budget.scope] ?? 'Budget'} (blocks requests first)`}
          limit={budget.limit_usd}
          remaining={budget.remaining_usd}
          resets={
            budget.resets_at
              ? `Resets ${date(budget.resets_at)}.`
              : budget.reset_interval
                ? `Resets ${PERIOD[budget.reset_interval]} (UTC).`
                : 'Never resets.'
          }
        />
      )}
    </>
  )
}

function Meter(props: {
  title: string
  limit: number
  remaining: number
  resets: string
}): React.JSX.Element {
  const spent = Math.max(0, props.limit - props.remaining)
  const low = props.limit > 0 && props.remaining / props.limit < 0.1
  return (
    <div className="usage-meter">
      <div className="usage-meter__head">
        <span>{props.title}</span>
        <span>
          <b>{usd(Math.max(0, props.remaining))}</b> left of {usd(props.limit)}
        </span>
      </div>
      <progress
        className={`progress progress--wide${low ? ' progress--low' : ''}`}
        max={props.limit || 1}
        value={Math.min(spent, props.limit)}
        aria-label={`${props.title}: ${usd(spent)} spent`}
      />
      <p className="muted hint">
        {usd(spent)} spent in this period. {props.resets}
      </p>
    </div>
  )
}
