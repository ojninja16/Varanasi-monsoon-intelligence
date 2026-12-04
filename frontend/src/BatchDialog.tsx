import { type ChangeEvent, useState } from 'react'
import { Download, FileSpreadsheet, Upload, X } from 'lucide-react'
import { type BatchResult, runBatch } from './api'

type Row = { id: string; latitude: number; longitude: number; radius_m: number }

const SAMPLE = `id,latitude,longitude
LOAN-001,25.2890,83.0064
LOAN-002,25.3160,82.9880
LOAN-003,25.3421,82.9722
LOAN-004,25.2700,83.0300`

const COLUMNS: { key: string; label: string }[] = [
  { key: 'id', label: 'ID' },
  { key: 'locality', label: 'Near' },
  { key: 'flood_rating', label: 'River flood' },
  { key: 'first_flooded_return_period', label: 'First floods at 1-in' },
  { key: 'rp100_share_pct', label: '1-in-100: % of plot' },
  { key: 'rp100_max_depth_m', label: '1-in-100: depth m' },
  { key: 'observed_water_share_pct', label: 'Water seen: % of plot' },
  { key: 'development_stage', label: 'Surroundings' },
  { key: 'nearest_main_road_m', label: 'Main road m' },
  { key: 'serious_flags', label: 'Serious' },
  { key: 'caution_flags', label: 'Checks' },
]

function parseRows(text: string): { rows: Row[]; errors: string[] } {
  const lines = text
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean)
  const rows: Row[] = []
  const errors: string[] = []
  if (lines.length === 0) return { rows, errors: ['Paste at least one row.'] }
  const header = lines[0].toLowerCase().split(/[,\t;]/).map((cell) => cell.trim())
  const hasHeader = header.some((cell) => /lat|lon|lng|id/.test(cell))
  const find = (pattern: RegExp, fallback: number) => {
    const index = header.findIndex((cell) => pattern.test(cell))
    return hasHeader && index >= 0 ? index : fallback
  }
  const idIndex = find(/^(id|ref|name|loan)/, 0)
  const latIndex = find(/^lat/, 1)
  const lonIndex = find(/^(lon|lng)/, 2)
  const radiusIndex = hasHeader ? header.findIndex((cell) => /radius/.test(cell)) : 3
  lines.slice(hasHeader ? 1 : 0).forEach((line, offset) => {
    const cells = line.split(/[,\t;]/).map((cell) => cell.trim())
    const latitude = Number(cells[latIndex])
    const longitude = Number(cells[lonIndex])
    const radius = radiusIndex >= 0 && cells[radiusIndex] ? Number(cells[radiusIndex]) : 30
    if (!Number.isFinite(latitude) || !Number.isFinite(longitude) || cells[latIndex] === '') {
      errors.push(`Row ${offset + 1}: latitude or longitude is not a number.`)
      return
    }
    rows.push({
      id: cells[idIndex] || `row-${offset + 1}`,
      latitude,
      longitude,
      radius_m: Number.isFinite(radius) ? Math.min(1000, Math.max(5, radius)) : 30,
    })
  })
  return { rows, errors }
}

function toCsv(results: BatchResult[]): string {
  const keys = Array.from(new Set(results.flatMap((row) => Object.keys(row))))
  const escape = (value: string | number | null | undefined) => {
    const text = value === null || value === undefined ? '' : String(value)
    return /[",\n]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text
  }
  return [keys.join(','), ...results.map((row) => keys.map((key) => escape(row[key])).join(','))].join('\n')
}

type BatchDialogProps = {
  horizon: number
  onClose: () => void
  onLocate: (lat: number, lng: number, id: string) => void
}

export function BatchDialog({ horizon, onClose, onLocate }: BatchDialogProps) {
  const [text, setText] = useState(SAMPLE)
  const [results, setResults] = useState<BatchResult[] | null>(null)
  const [errors, setErrors] = useState<string[]>([])
  const [busy, setBusy] = useState(false)

  const upload = async (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0]
    if (file) setText(await file.text())
  }

  const run = async () => {
    const parsed = parseRows(text)
    setErrors(parsed.errors)
    if (parsed.rows.length === 0) return
    setBusy(true)
    try {
      const response = await runBatch(parsed.rows, horizon)
      setResults(response.results)
    } catch (error: unknown) {
      setErrors([error instanceof Error ? error.message : 'Batch screening failed.'])
    } finally {
      setBusy(false)
    }
  }

  const download = () => {
    if (!results) return
    const blob = new Blob([toCsv(results)], { type: 'text/csv' })
    const link = document.createElement('a')
    link.href = URL.createObjectURL(blob)
    link.download = 'site-screening-batch.csv'
    link.click()
    URL.revokeObjectURL(link.href)
  }

  const failed = results?.filter((row) => row.status === 'error').length ?? 0

  return (
    <div className="dialog-backdrop" role="presentation" onClick={onClose}>
      <div
        className="dialog"
        role="dialog"
        aria-modal="true"
        aria-label="Batch screening"
        onClick={(event) => event.stopPropagation()}
      >
        <header>
          <div>
            <span className="eyebrow">Portfolio</span>
            <h2>Screen a list of properties</h2>
          </div>
          <button type="button" className="icon-only" onClick={onClose} aria-label="Close">
            <X size={18} aria-hidden="true" />
          </button>
        </header>
        {!results && (
          <div className="dialog-body">
            <p>
              Paste rows or upload a CSV with <code>id, latitude, longitude</code> and an optional{' '}
              <code>radius_m</code> (default 30 m around the point). Up to 2,000 rows.
            </p>
            <textarea
              value={text}
              onChange={(event) => setText(event.target.value)}
              spellCheck={false}
              aria-label="Property rows"
            />
            {errors.length > 0 && (
              <ul className="form-error" role="alert">
                {errors.slice(0, 5).map((error) => (
                  <li key={error}>{error}</li>
                ))}
              </ul>
            )}
            <div className="dialog-actions">
              <label className="button secondary">
                <Upload size={16} aria-hidden="true" /> Upload CSV
                <input type="file" accept=".csv,text/csv,text/plain" onChange={upload} hidden />
              </label>
              <button type="button" className="button primary" onClick={run} disabled={busy}>
                <FileSpreadsheet size={16} aria-hidden="true" />
                {busy ? 'Screening…' : 'Screen properties'}
              </button>
            </div>
          </div>
        )}
        {results && (
          <div className="dialog-body">
            <p>
              {results.length - failed} screened{failed > 0 ? `, ${failed} could not be screened` : ''}.
              Click a row to open it on the map.
            </p>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    {COLUMNS.map((column) => (
                      <th key={column.key}>{column.label}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {results.map((row) =>
                    row.status === 'error' ? (
                      <tr key={String(row.id)} className="row-error">
                        <td>{row.id}</td>
                        <td colSpan={COLUMNS.length - 1}>Not screened: {row.error}</td>
                      </tr>
                    ) : (
                      <tr
                        key={String(row.id)}
                        onClick={() => onLocate(Number(row.latitude), Number(row.longitude), String(row.id))}
                      >
                        {COLUMNS.map((column) => (
                          <td
                            key={column.key}
                            className={
                              column.key === 'flood_rating'
                                ? `cell-rating rating-${String(row[column.key]).toLowerCase()}`
                                : undefined
                            }
                          >
                            {row[column.key] ?? '–'}
                          </td>
                        ))}
                      </tr>
                    ),
                  )}
                </tbody>
              </table>
            </div>
            <div className="dialog-actions">
              <button type="button" className="button secondary" onClick={() => setResults(null)}>
                Back
              </button>
              <button type="button" className="button primary" onClick={download}>
                <Download size={16} aria-hidden="true" /> Download CSV
              </button>
            </div>
          </div>
        )}
      </div>
    </div>
  )
}
