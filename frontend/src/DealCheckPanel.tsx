import { AlertOctagon, AlertTriangle, CheckCircle2, Info, Search, TrendingUp } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import {
  AREA_CLASS_LABELS,
  type Buyer,
  type CircleRateMatch,
  type DealCheck,
  type DealIssue,
  type NearbyReraProject,
  type PlotInput,
  checkDeal,
  formatInr,
  parseInr,
  searchCircleRates,
} from './api'

const AREA_UNITS: { key: string; label: string; m2: number }[] = [
  { key: 'm2', label: 'm²', m2: 1 },
  { key: 'sqft', label: 'sq ft', m2: 0.09290304 },
  { key: 'gaj', label: 'sq yd (gaj)', m2: 0.83612736 },
]

const VERDICT_TEXT: Record<DealCheck['verdict'], string> = {
  stop: 'Do not pay yet',
  check: 'Check before paying',
  clear: 'No problems found',
}

const LEVEL_TEXT: Record<DealIssue['level'], string> = {
  stop: 'Resolve first',
  check: 'Check',
  note: 'Note',
  good: 'Good',
}

function IssueIcon({ level }: { level: DealIssue['level'] }) {
  if (level === 'stop') return <AlertOctagon size={16} aria-hidden="true" />
  if (level === 'check') return <AlertTriangle size={16} aria-hidden="true" />
  if (level === 'good') return <CheckCircle2 size={16} aria-hidden="true" />
  return <Info size={16} aria-hidden="true" />
}

function shortSegment(segment: string): string {
  const clean = segment.replace(/^\d+\.\s*/, '')
  return clean.length > 70 ? `${clean.slice(0, 68)}…` : clean
}

type Props = {
  plot: PlotInput
  plotAreaM2: number
  reraProjects: NearbyReraProject[]
}

/** The buyer's question: is this deal safe to pay for, and what will it really cost? */
export function DealCheckPanel({ plot, plotAreaM2, reraProjects }: Props) {
  const [query, setQuery] = useState('')
  const [matches, setMatches] = useState<CircleRateMatch[]>([])
  const [locality, setLocality] = useState<CircleRateMatch | null>(null)
  const [outsideWard, setOutsideWard] = useState(false)
  const [road, setRoad] = useState('')
  const [areaText, setAreaText] = useState('')
  const [unit, setUnit] = useState('m2')
  const [priceText, setPriceText] = useState('')
  const [buyer, setBuyer] = useState<Buyer>('man')
  const [project, setProject] = useState('')
  const [checked, setChecked] = useState<{ plot: PlotInput; result: DealCheck } | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [done, setDone] = useState<Set<string>>(new Set())

  useEffect(() => {
    if (locality || query.trim().length < 2) return
    const timer = window.setTimeout(() => {
      searchCircleRates(query)
        .then((response) => setMatches(response.results))
        .catch(() => setMatches([]))
    }, 180)
    return () => window.clearTimeout(timer)
  }, [query, locality])

  // A result belongs to the plot it was checked for; a new plot starts clean.
  const result = checked?.plot === plot ? checked.result : null
  const setResult = (next: DealCheck | null) => setChecked(next ? { plot, result: next } : null)
  const price = parseInr(priceText)
  const areaValue = Number(areaText.replace(/,/g, ''))
  const areaM2 = areaText.trim() && areaValue > 0 ? areaValue * AREA_UNITS.find((u) => u.key === unit)!.m2 : null
  const ready = Boolean(locality && price)

  const pick = (match: CircleRateMatch) => {
    setLocality(match)
    setQuery(`${match.name_en} · ${match.name_hi}`)
    setMatches([])
    setOutsideWard(match.land_rate == null && match.land_rate_outside_ward != null)
    setRoad('')
    setResult(null)
  }

  const submit = async () => {
    if (!locality || !price) return
    setBusy(true)
    setError(null)
    try {
      const response = await checkDeal(plot, {
        office_code: locality.office_code,
        v_code: locality.v_code,
        asking_price_inr: price,
        area_m2: areaM2,
        outside_ward: outsideWard,
        road_segment: road || null,
        buyer,
        rera_registration_no: project || null,
      })
      setResult(response)
      setDone(new Set())
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : 'The deal could not be checked')
    } finally {
      setBusy(false)
    }
  }

  const grouped = useMemo(() => {
    const issues = result?.issues ?? []
    return {
      problems: issues.filter((issue) => issue.level === 'stop' || issue.level === 'check'),
      notes: issues.filter((issue) => issue.level === 'note'),
      good: issues.filter((issue) => issue.level === 'good'),
    }
  }, [result])

  return (
    <section className="deal-panel" aria-label="Check a deal">
      <div className="deal-intro">
        <h3>Check a deal</h3>
        <p>
          Enter the locality named in the sale deed and the asking price. You get the real cash needed,
          what to resolve before paying, and what to verify.
        </p>
      </div>

      <div className="deal-form no-print">
        <label className="deal-field wide">
          <span>Locality or village in the deed</span>
          <span className="search">
            <Search size={15} aria-hidden="true" />
            <input
              value={query}
              onChange={(event) => {
                setQuery(event.target.value)
                setLocality(null)
              }}
              placeholder="e.g. Pandeypur, पाण्डेयपुर or a V-code"
              aria-label="Locality named in the deed"
            />
          </span>
          {!locality && matches.length > 0 && (
            <ul className="search-results">
              {matches.map((match) => (
                <li key={`${match.office_code}-${match.v_code}`}>
                  <button type="button" onClick={() => pick(match)}>
                    {match.name_en} · {match.name_hi}
                    <span>
                      {match.land_rate != null ? `${formatInr(match.land_rate)}/m²` : 'see options'} ·{' '}
                      {match.office}
                      {match.ward_or_pargana ? ` · ${match.ward_or_pargana}` : ''} · V-code {match.v_code}
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          )}
          {locality && (
            <small>
              {locality.office} sub-registrar
              {locality.ward_or_pargana ? ` · ${locality.ward_or_pargana}` : ''}
              {locality.area_class ? ` · ${AREA_CLASS_LABELS[locality.area_class]}` : ''} · V-code{' '}
              {locality.v_code}
            </small>
          )}
        </label>

        {locality?.land_rate_outside_ward != null && (
          <fieldset className="deal-field wide">
            <legend>Which part of the village?</legend>
            <div className="chips">
              <button
                type="button"
                className={!outsideWard ? 'active' : ''}
                disabled={locality.land_rate == null}
                onClick={() => setOutsideWard(false)}
              >
                Inside the ward{locality.land_rate != null ? ` · ${formatInr(locality.land_rate)}/m²` : ''}
              </button>
              <button type="button" className={outsideWard ? 'active' : ''} onClick={() => setOutsideWard(true)}>
                Outside the ward · {formatInr(locality.land_rate_outside_ward)}/m²
              </button>
            </div>
          </fieldset>
        )}

        {locality && locality.road_rates.length > 0 && (
          <label className="deal-field wide">
            <span>Does the plot front a listed main road?</span>
            <select value={road} onChange={(event) => setRoad(event.target.value)}>
              <option value="">No, use the locality rate</option>
              {locality.road_rates.map((item) => (
                <option key={item.segment} value={item.segment}>
                  {formatInr(item.land_rate)}/m² · {shortSegment(item.segment)}
                </option>
              ))}
            </select>
          </label>
        )}

        <label className="deal-field">
          <span>Asking price</span>
          <input
            value={priceText}
            onChange={(event) => setPriceText(event.target.value)}
            placeholder="e.g. 45 lakh or 1.2 crore"
            inputMode="decimal"
          />
          <small>{price ? formatInr(price) : priceText ? 'Not understood' : ' '}</small>
        </label>

        <label className="deal-field">
          <span>Area in the deed</span>
          <span className="area-input">
            <input
              value={areaText}
              onChange={(event) => setAreaText(event.target.value)}
              placeholder={`${Math.round(plotAreaM2)} (drawn)`}
              inputMode="decimal"
            />
            <select value={unit} onChange={(event) => setUnit(event.target.value)} aria-label="Area unit">
              {AREA_UNITS.map((item) => (
                <option key={item.key} value={item.key}>
                  {item.label}
                </option>
              ))}
            </select>
          </span>
          <small>{areaM2 ? `${Math.round(areaM2).toLocaleString('en-IN')} m²` : 'Blank uses the plot on the map'}</small>
        </label>

        <fieldset className="deal-field">
          <legend>Buyer</legend>
          <div className="chips">
            {(['man', 'woman', 'joint'] as Buyer[]).map((item) => (
              <button key={item} type="button" className={buyer === item ? 'active' : ''} onClick={() => setBuyer(item)}>
                {item === 'joint' ? 'Joint (man + woman)' : item === 'man' ? 'Man' : 'Woman'}
              </button>
            ))}
          </div>
        </fieldset>

        <label className="deal-field">
          <span>Buying in a registered project?</span>
          <select value={project} onChange={(event) => setProject(event.target.value)}>
            <option value="">No, land or an independent house</option>
            {reraProjects.map((item) => (
              <option key={item.registration_no} value={item.registration_no}>
                {item.name} ({item.distance_km.toFixed(1)} km)
              </option>
            ))}
          </select>
        </label>

        <button type="button" className="button primary deal-submit" disabled={!ready || busy} onClick={submit}>
          {busy ? 'Checking…' : 'Check this deal'}
        </button>
        {!ready && <small className="muted">Pick the locality and enter a price to check.</small>}
        {error && <p className="deal-error">{error}</p>}
      </div>

      {result && (
        <div className="deal-result">
          <div className={`deal-verdict verdict-${result.verdict}`}>
            <span className="eyebrow">{result.locality} · {result.office}</span>
            <strong>{VERDICT_TEXT[result.verdict]}</strong>
            <p>{result.headline}</p>
          </div>

          <table className="deal-costs">
            <tbody>
              <tr>
                <th>Asking price</th>
                <td>{formatInr(result.valuation.asking_price_inr)}</td>
              </tr>
              <tr>
                <th>
                  Official minimum (circle) value
                  <small>
                    {result.valuation.rate_per_m2 != null
                      ? `${formatInr(result.valuation.rate_per_m2)}/m² × ${Math.round(result.valuation.area_m2).toLocaleString('en-IN')} m² (${result.valuation.area_source}). ${result.valuation.rate_basis}.`
                      : result.valuation.rate_basis}
                  </small>
                </th>
                <td>
                  {result.valuation.circle_value_inr != null ? formatInr(result.valuation.circle_value_inr) : '—'}
                  {result.valuation.premium_pct != null && (
                    <small className={result.valuation.premium_pct < 0 ? 'bad' : ''}>
                      price {result.valuation.premium_pct >= 0 ? '+' : ''}
                      {result.valuation.premium_pct.toFixed(0)}%
                    </small>
                  )}
                </td>
              </tr>
              <tr>
                <th>
                  Stamp duty at {result.valuation.stamp_duty_pct}%
                  <small>On {result.valuation.duty_base_reason}.</small>
                </th>
                <td>{formatInr(result.valuation.stamp_duty_inr)}</td>
              </tr>
              <tr>
                <th>Registration fee</th>
                <td>{formatInr(result.valuation.registration_fee_inr)}</td>
              </tr>
              <tr className="deal-total">
                <th>Cash needed to register</th>
                <td>{formatInr(result.valuation.total_cash_inr)}</td>
              </tr>
            </tbody>
          </table>

          {grouped.problems.length > 0 && (
            <>
              <h4>Resolve or check before paying</h4>
              <ul className="deal-issues">
                {grouped.problems.map((issue) => (
                  <li key={issue.title} className={`deal-issue level-${issue.level}`}>
                    <IssueIcon level={issue.level} />
                    <div>
                      <strong>
                        <span className="flag-tag">{LEVEL_TEXT[issue.level]}</span>
                        {issue.title}
                      </strong>
                      <p>{issue.detail}</p>
                      {issue.action && <p className="deal-action">→ {issue.action}</p>}
                    </div>
                  </li>
                ))}
              </ul>
            </>
          )}

          {(grouped.good.length > 0 || result.upside.length > 0) && (
            <>
              <h4>In its favour</h4>
              <ul className="deal-issues">
                {grouped.good.map((issue) => (
                  <li key={issue.title} className="deal-issue level-good">
                    <IssueIcon level="good" />
                    <div>
                      <strong>{issue.title}</strong>
                      <p>{issue.detail}</p>
                    </div>
                  </li>
                ))}
                {result.upside.map((line) => (
                  <li key={line} className="deal-issue level-upside">
                    <TrendingUp size={16} aria-hidden="true" />
                    <div>
                      <p>{line}</p>
                    </div>
                  </li>
                ))}
              </ul>
            </>
          )}

          <h4>Before you pay: checklist</h4>
          <ul className="deal-checklist">
            {result.checklist.map((item) => (
              <li key={item.title}>
                <label>
                  <input
                    type="checkbox"
                    checked={done.has(item.title)}
                    onChange={() =>
                      setDone((current) => {
                        const next = new Set(current)
                        if (next.has(item.title)) next.delete(item.title)
                        else next.add(item.title)
                        return next
                      })
                    }
                  />
                  <span>
                    <strong>
                      {item.title}
                      {item.triggered && <span className="flag-tag">For this plot</span>}
                    </strong>
                    <span>{item.why}</span>
                    <span className="muted">Where: {item.where}</span>
                  </span>
                </label>
              </li>
            ))}
          </ul>

          {grouped.notes.length > 0 && (
            <ul className="deal-notes">
              {grouped.notes.map((issue) => (
                <li key={issue.title}>
                  <strong>{issue.title}.</strong> {issue.detail} {issue.action ?? ''}
                </li>
              ))}
            </ul>
          )}
          <p className="muted small">
            {result.valuation.notes.join(' ')} Duty rates as of{' '}
            {new Date(result.rules_as_of).toLocaleDateString('en-IN', { dateStyle: 'medium' })}. {result.disclaimer}
          </p>
        </div>
      )}
    </section>
  )
}
