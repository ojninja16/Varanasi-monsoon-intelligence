import {
  CircleCheck,
  Download,
  ExternalLink,
  Info,
  OctagonAlert,
  Printer,
  TriangleAlert,
  X,
} from 'lucide-react'
import {
  type Evidence,
  type FloodStep,
  RERA_STATUS_LABELS,
  AREA_CLASS_LABELS,
  formatInr,
  type Severity,
  type SiteReport,
  formatArea,
  type PlotInput,
} from './api'
import { DealCheckPanel } from './DealCheckPanel'

const RATING_TEXT: Record<SiteReport['rating']['rating'], string> = {
  LOW: 'Low',
  MODERATE: 'Moderate',
  HIGH: 'High',
  UNDETERMINED: 'Undetermined',
}

const STATUS_LABELS: Record<string, string> = {
  operational: 'Operational',
  partly_open: 'Partly open',
  under_construction: 'Under construction',
  approved: 'Approved',
  proposed: 'Proposed',
}

const PRECISION_LABELS: Record<string, string> = {
  mapped: 'Mapped location',
  published_coordinates: 'Published coordinates',
  indicative: 'Indicative only',
  none: 'Not located',
}

function FlagIcon({ severity }: { severity: Severity }) {
  if (severity === 'critical') return <OctagonAlert size={17} aria-hidden="true" />
  if (severity === 'caution') return <TriangleAlert size={17} aria-hidden="true" />
  if (severity === 'positive') return <CircleCheck size={17} aria-hidden="true" />
  return <Info size={17} aria-hidden="true" />
}

const SEVERITY_LABEL: Record<Severity, string> = {
  critical: 'Serious',
  caution: 'Check',
  positive: 'Good',
  info: 'Context',
}

function FloodChart({ steps }: { steps: FloodStep[] }) {
  const anyFlood = steps.some((step) => step.share_pct > 0)
  if (!anyFlood) {
    return (
      <p className="chart-empty">
        The plot stays dry in all seven modelled river floods, from the 1-in-10-year to the
        1-in-500-year event.
      </p>
    )
  }
  const width = 400
  const height = 150
  const left = 34
  const top = 22
  const plotHeight = 92
  const band = (width - left - 6) / steps.length
  const barWidth = band * 0.62
  return (
    <figure className="flood-chart">
      <svg viewBox={`0 0 ${width} ${height}`} role="img" aria-label="Share of the plot flooded in each modelled river flood">
        {[0, 50, 100].map((tick) => {
          const y = top + plotHeight - (tick / 100) * plotHeight
          return (
            <g key={tick}>
              <line x1={left} x2={width - 4} y1={y} y2={y} className="chart-grid" />
              <text x={left - 6} y={y + 3} textAnchor="end" className="chart-tick">
                {tick}%
              </text>
            </g>
          )
        })}
        {steps.map((step, index) => {
          const x = left + index * band + (band - barWidth) / 2
          const barHeight = (step.share_pct / 100) * plotHeight
          const y = top + plotHeight - barHeight
          return (
            <g key={step.return_period}>
              <rect
                x={x}
                y={step.share_pct > 0 ? y : top + plotHeight - 1}
                width={barWidth}
                height={Math.max(barHeight, 1)}
                rx={2}
                className={step.share_pct > 0 ? 'chart-bar' : 'chart-bar empty'}
              />
              {step.share_pct > 0 && (
                <text x={x + barWidth / 2} y={y - 5} textAnchor="middle" className="chart-value">
                  {step.max_depth_m.toFixed(1)} m
                </text>
              )}
              <text
                x={x + barWidth / 2}
                y={top + plotHeight + 14}
                textAnchor="middle"
                className="chart-tick"
              >
                {step.return_period}
              </text>
            </g>
          )
        })}
        <text x={left + (width - left) / 2} y={height - 2} textAnchor="middle" className="chart-axis">
          Flood size: 1-in-N-year event
        </text>
      </svg>
      <figcaption>
        Bar height is the share of the plot under at least 0.1 m of water. The figure above each
        bar is the deepest point.
      </figcaption>
    </figure>
  )
}

function EvidenceRow({ item }: { item: Evidence }) {
  const missing = item.confidence === 'unavailable'
  return (
    <div className={`evidence-row ${missing ? 'missing' : ''}`}>
      <div className="evidence-main">
        <span className="evidence-label">{item.label}</span>
        <strong className="evidence-value">{item.value}</strong>
      </div>
      {item.detail && <p className="evidence-detail">{item.detail}</p>}
      <div className="evidence-meta">
        <span>{item.source}</span>
        {item.resolution_m && <span>{item.resolution_m} m</span>}
        <span className={`confidence ${item.confidence}`}>
          {missing ? 'Not available' : `${item.confidence[0].toUpperCase()}${item.confidence.slice(1)} confidence`}
        </span>
      </div>
    </div>
  )
}

function PlotSketch({ report }: { report: SiteReport }) {
  const ring = report.geometry.coordinates[0]
  const lat0 = report.centroid[1]
  const mx = 111_320 * Math.cos((lat0 * Math.PI) / 180)
  const points = ring.map(([lng, lat]) => [(lng - report.centroid[0]) * mx, (lat - lat0) * 110_574])
  const xs = points.map((p) => p[0])
  const ys = points.map((p) => p[1])
  const span = Math.max(Math.max(...xs) - Math.min(...xs), Math.max(...ys) - Math.min(...ys), 1)
  const scale = 88 / span
  const cx = (Math.max(...xs) + Math.min(...xs)) / 2
  const cy = (Math.max(...ys) + Math.min(...ys)) / 2
  const path = points
    .map(([x, y]) => `${(60 + (x - cx) * scale).toFixed(1)},${(60 - (y - cy) * scale).toFixed(1)}`)
    .join(' ')
  const bar = [10, 20, 50, 100, 200, 500, 1000, 2000].find((m) => m * scale >= 24) ?? 2000
  return (
    <svg viewBox="0 0 120 136" className="plot-sketch" role="img" aria-label="Plot outline, north up">
      <polygon points={path} />
      <line x1={10} x2={10 + bar * scale} y1={124} y2={124} />
      <text x={10} y={119}>
        {bar} m
      </text>
      <text x={110} y={14} textAnchor="middle">
        N
      </text>
      <path d="M110 30 L110 17 M106.5 21.5 L110 17 L113.5 21.5" fill="none" />
    </svg>
  )
}

type ReportPanelProps = {
  report: SiteReport
  plot: PlotInput
  horizon: number
  onHorizonChange: (years: number) => void
  onClose: () => void
}

export function ReportPanel({ report, plot, horizon, onHorizonChange, onClose }: ReportPanelProps) {
  const rating = report.rating.rating
  const located = report.projects.filter((project) => project.distance_km !== null)
  const unlocated = report.projects.filter((project) => project.distance_km === null)
  const generated = new Date(report.generated_at)

  const download = () => {
    const blob = new Blob([JSON.stringify(report, null, 2)], { type: 'application/json' })
    const link = document.createElement('a')
    link.href = URL.createObjectURL(blob)
    link.download = `${report.label.replace(/[^a-z0-9]+/gi, '-').toLowerCase() || 'plot'}-screening.json`
    link.click()
    URL.revokeObjectURL(link.href)
  }

  return (
    <aside className="report-panel" aria-label="Site screening report">
      <header className="report-header">
        <div className="report-title">
          <span className="eyebrow">Site screening report</span>
          <h2>{report.label}</h2>
          <p>
            {report.locality ? `Near ${report.locality} · ` : ''}
            {formatArea(report.area_m2)}
          </p>
          <p className="mono">
            {report.centroid[1].toFixed(5)}°N, {report.centroid[0].toFixed(5)}°E
          </p>
        </div>
        <PlotSketch report={report} />
        <div className="report-actions no-print">
          <button type="button" onClick={() => window.print()} title="Print or save as PDF">
            <Printer size={16} aria-hidden="true" /> PDF
          </button>
          <button type="button" onClick={download} title="Download the full report data">
            <Download size={16} aria-hidden="true" /> Data
          </button>
          <button type="button" className="icon-only" onClick={onClose} aria-label="Close report">
            <X size={18} aria-hidden="true" />
          </button>
        </div>
      </header>

      <DealCheckPanel plot={plot} plotAreaM2={report.area_m2} reraProjects={report.rera_projects} />

      <section className={`verdict rating-${rating.toLowerCase()}`}>
        <div className="verdict-rating">
          <span className="eyebrow">River flood exposure</span>
          <strong>{RATING_TEXT[rating]}</strong>
        </div>
        <p>{report.headline}</p>
      </section>

      <section className="report-section">
        <h3>What stands out</h3>
        <ul className="flag-list">
          {report.flags.map((flag) => (
            <li key={flag.title} className={`flag flag-${flag.severity}`}>
              <span className="flag-icon">
                <FlagIcon severity={flag.severity} />
              </span>
              <div>
                <strong>
                  <span className="flag-tag">{SEVERITY_LABEL[flag.severity]}</span>
                  {flag.title}
                </strong>
                <p>{flag.detail}</p>
              </div>
            </li>
          ))}
        </ul>
      </section>

      <section className="report-section">
        <div className="section-head">
          <h3>Flooding by event size</h3>
          <label className="horizon no-print">
            Holding period
            <select value={horizon} onChange={(event) => onHorizonChange(Number(event.target.value))}>
              {[5, 10, 20, 30].map((years) => (
                <option key={years} value={years}>
                  {years} years
                </option>
              ))}
            </select>
          </label>
        </div>
        <p className="risk-statement">{report.holding_risk.statement}</p>
        <FloodChart steps={report.flood_profile} />
      </section>

      {report.sections.map((section) => (
        <section className="report-section" key={section.key}>
          <h3>{section.title}</h3>
          <div className="evidence-list">
            {section.items.map((item) => (
              <EvidenceRow key={item.key} item={item} />
            ))}
          </div>
          {section.key === 'circle_rates' && report.circle_rates.length > 0 && (
            <ul className="project-list circle-list">
              {report.circle_rates.map((item) => (
                <li key={`${item.office}-${item.v_code}`}>
                  <div className="project-head">
                    <strong>
                      {item.name_en} <span className="muted">{item.name_hi}</span>
                    </strong>
                    <span className="mono">{item.distance_km.toFixed(1)} km</span>
                  </div>
                  <div className="project-tags">
                    <span className="mono">{formatInr(item.land_rate)}/m²</span>
                    {item.shop_land_rate != null && (
                      <span className="muted">shop land {formatInr(item.shop_land_rate)}/m²</span>
                    )}
                    {item.road_rates.length > 0 && <span className="muted">main-road rate listed</span>}
                  </div>
                  <p className="muted">
                    V-code {item.v_code} · {item.area_class ? AREA_CLASS_LABELS[item.area_class] : 'unclassified'}
                    {item.ward_or_pargana ? ` · ${item.ward_or_pargana}` : ''} · {item.office}
                    {item.location_method === 'geocoded' ? ' · placed by name search' : ''}
                  </p>
                </li>
              ))}
            </ul>
          )}
          {section.key === 'rera' && report.rera_projects.length > 0 && (
            <ul className="project-list rera-list">
              {report.rera_projects.map((project) => (
                <li key={project.registration_no}>
                  <div className="project-head">
                    <strong>{project.name}</strong>
                    <span className="mono">{project.distance_km.toFixed(1)} km</span>
                  </div>
                  <div className="project-tags">
                    <span className={`status-pill rera-${project.status}`}>
                      {RERA_STATUS_LABELS[project.status]}
                    </span>
                    {project.qpr_default && (
                      <span className="status-pill rera-deregistered">Missed progress reports</span>
                    )}
                    <span className="muted">
                      {project.project_type}
                      {project.declared_completion
                        ? ` · due ${new Date(project.declared_completion).toLocaleDateString('en-IN', { month: 'short', year: 'numeric' })}`
                        : ''}
                      {project.project_complaints ? ` · ${project.project_complaints} complaints` : ''}
                    </span>
                  </div>
                  <p className="muted">
                    {project.promoter} · {project.registration_no}
                  </p>
                  {project.source_url && (
                    <a href={project.source_url} target="_blank" rel="noreferrer">
                      UP-RERA record <ExternalLink size={12} aria-hidden="true" />
                    </a>
                  )}
                </li>
              ))}
            </ul>
          )}
        </section>
      ))}

      <section className="report-section">
        <h3>Infrastructure and planned development</h3>
        {located.length === 0 && <p className="muted">No located project within 15 km.</p>}
        <ul className="project-list">
          {located.map((project) => (
            <li key={project.id}>
              <div className="project-head">
                <strong>{project.name}</strong>
                <span className="mono">{project.distance_km?.toFixed(1)} km</span>
              </div>
              <div className="project-tags">
                <span className={`status-pill status-${project.status}`}>
                  {STATUS_LABELS[project.status] ?? project.status}
                </span>
                <span className={`precision precision-${project.precision}`}>
                  {PRECISION_LABELS[project.precision] ?? project.precision}
                </span>
                <span className="muted">as of {project.status_as_of}</span>
              </div>
              <p>{project.status_note}</p>
              {project.precision === 'indicative' && <p className="muted">{project.precision_note}</p>}
              <a href={project.source_url} target="_blank" rel="noreferrer">
                {project.source_title} <ExternalLink size={12} aria-hidden="true" />
              </a>
            </li>
          ))}
        </ul>
        {unlocated.length > 0 && (
          <p className="muted">
            Not located on the map, so no distance: {unlocated.map((p) => p.name).join('; ')}.
          </p>
        )}
      </section>

      <section className="report-section gaps">
        <h3>What this report could not determine</h3>
        <ul>
          {report.gaps.map((gap) => (
            <li key={gap}>{gap}</li>
          ))}
        </ul>
      </section>

      <footer className="report-footer">
        <p>{report.disclaimer}</p>
        <p className="mono">
          Generated {generated.toLocaleString('en-IN', { dateStyle: 'medium', timeStyle: 'short' })} ·
          Monsoon Property Intelligence · Varanasi pilot
        </p>
      </footer>
    </aside>
  )
}
