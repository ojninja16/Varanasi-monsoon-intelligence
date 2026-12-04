import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Check, FileSpreadsheet, Layers, MapPin, Pentagon, Search, Undo, X } from 'lucide-react'
import './App.css'
import {
  type AreaGrid,
  CLASS_COLORS,
  type LatLng,
  type Overlay,
  type Place,
  type PlotInput,
  type ProjectRegister,
  RERA_STATUS_COLORS,
  RERA_STATUS_LABELS,
  type ReraSnapshot,
  type CircleRateTable,
  CIRCLE_RATE_BANDS,
  type ReraStatus,
  type SiteReport,
  type SiteStatus,
  analyzePlot,
  fetchGrid,
  fetchProjects,
  fetchRera,
  fetchCircleRates,
  fetchStatus,
  searchPlaces,
} from './api'
import { BatchDialog } from './BatchDialog'
import { type Basemap, PropertyMap, type Tool } from './PropertyMap'
import { ReportPanel } from './ReportPanel'

const CLASS_ORDER = ['developing', 'established', 'open', 'built_exposed', 'open_exposed', 'floodplain']
const CLASS_HINTS: Record<string, string> = {
  developing: '15 to 60% built-up, under 20% floods in a 1-in-100-year event',
  established: 'Over 60% built-up, under 20% floods in a 1-in-100-year event',
  open: 'Under 15% built-up, under 20% floods in a 1-in-100-year event',
  built_exposed: 'Over 15% built-up, and 20% or more floods in a 1-in-100-year event',
  open_exposed: 'Under 15% built-up, and 20% or more floods in a 1-in-100-year event',
  floodplain: 'Half or more floods in a 1-in-20-year event, or is water',
}

function App() {
  const [status, setStatus] = useState<SiteStatus | null>(null)
  const [statusError, setStatusError] = useState<string | null>(null)
  const [grid, setGrid] = useState<AreaGrid | null>(null)
  const [register, setRegister] = useState<ProjectRegister | null>(null)
  const [rera, setRera] = useState<ReraSnapshot | null>(null)
  const [circleRates, setCircleRates] = useState<CircleRateTable | null>(null)

  const [tool, setTool] = useState<Tool>('pin')
  const [radius, setRadius] = useState(30)
  const [draft, setDraft] = useState<LatLng[]>([])
  const [plot, setPlot] = useState<PlotInput | null>(null)
  const [label, setLabel] = useState('')
  const [horizon, setHorizon] = useState(20)
  const [report, setReport] = useState<SiteReport | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const [basemap, setBasemap] = useState<Basemap>('streets')
  const [showGrid, setShowGrid] = useState(true)
  const [showProjects, setShowProjects] = useState(true)
  const [showRera, setShowRera] = useState(true)
  const [showCircleRates, setShowCircleRates] = useState(false)
  const [floodPeriod, setFloodPeriod] = useState<number | null>(null)
  const [showObserved, setShowObserved] = useState(false)
  const [showRadar, setShowRadar] = useState(false)
  const [showLowSpots, setShowLowSpots] = useState(false)

  const [query, setQuery] = useState('')
  const [places, setPlaces] = useState<Place[]>([])
  const [pickedQuery, setPickedQuery] = useState<string | null>(null)
  const [focus, setFocus] = useState<{ lat: number; lng: number; zoom: number; token: number } | null>(null)
  const [batchOpen, setBatchOpen] = useState(false)
  const [statusOpen, setStatusOpen] = useState(false)
  const requestId = useRef(0)

  useEffect(() => {
    fetchStatus()
      .then(setStatus)
      .catch((reason: unknown) =>
        setStatusError(reason instanceof Error ? reason.message : 'The API is not reachable.'),
      )
    fetchGrid().then(setGrid).catch(() => setGrid(null))
    fetchProjects().then(setRegister).catch(() => setRegister(null))
    fetchRera().then(setRera).catch(() => setRera(null))
    fetchCircleRates().then(setCircleRates).catch(() => setCircleRates(null))
  }, [])

  useEffect(() => {
    if (query.trim().length < 2) return
    const timer = window.setTimeout(() => {
      searchPlaces(query)
        .then((response) => setPlaces(response.results))
        .catch(() => setPlaces([]))
    }, 180)
    return () => window.clearTimeout(timer)
  }, [query])

  const analyze = useCallback(
    async (next: PlotInput, name: string, years: number) => {
      const id = ++requestId.current
      setLoading(true)
      setError(null)
      try {
        const result = await analyzePlot(next, name.trim() || 'Untitled plot', years)
        if (id === requestId.current) {
          setReport(result)
          const span = Math.sqrt(result.area_m2)
          setFocus({
            lat: result.centroid[1],
            lng: result.centroid[0],
            zoom: span > 900 ? 14 : span > 350 ? 15 : span > 120 ? 16 : 17,
            token: Date.now(),
          })
        }
      } catch (reason: unknown) {
        if (id === requestId.current) {
          setReport(null)
          setError(reason instanceof Error ? reason.message : 'Analysis failed.')
        }
      } finally {
        if (id === requestId.current) setLoading(false)
      }
    },
    [],
  )

  const handleMapClick = (lat: number, lng: number) => {
    if (tool === 'draw') {
      setDraft((points) => {
        const last = points[points.length - 1]
        if (last && Math.abs(last[0] - lat) < 1e-6 && Math.abs(last[1] - lng) < 1e-6) return points
        return [...points, [lat, lng]]
      })
      return
    }
    const next: PlotInput = { kind: 'pin', lat, lng, radius_m: radius }
    setPlot(next)
    void analyze(next, label, horizon)
  }

  const finishDraft = () => {
    if (draft.length < 3) {
      setError('A plot needs at least three corners.')
      return
    }
    const next: PlotInput = { kind: 'polygon', ring: draft }
    setPlot(next)
    setDraft([])
    void analyze(next, label, horizon)
  }

  const changeHorizon = (years: number) => {
    setHorizon(years)
    if (plot) void analyze(plot, label, years)
  }

  const changeRadius = (value: number) => {
    setRadius(value)
    if (plot?.kind === 'pin') {
      const next: PlotInput = { ...plot, radius_m: value }
      setPlot(next)
      void analyze(next, label, horizon)
    }
  }

  const selectTool = (next: Tool) => {
    setTool(next)
    setDraft([])
    setError(null)
  }

  const goTo = (lat: number, lng: number, zoom = 16) =>
    setFocus({ lat, lng, zoom, token: Date.now() })

  const clearPlot = () => {
    requestId.current += 1
    setPlot(null)
    setReport(null)
    setDraft([])
    setError(null)
    setLoading(false)
  }

  const visiblePlaces = query.trim().length < 2 || query === pickedQuery ? [] : places
  const overlays = status?.overlays ?? []
  const floodOverlays = overlays.filter((overlay) => overlay.group === 'flood')
  const observedOverlay = overlays.find((overlay) => overlay.key === 'observed_water')
  const radarOverlay = overlays.find((overlay) => overlay.key === 'radar_flood_years')
  const lowSpotOverlay = overlays.find((overlay) => overlay.key === 'low_spots')
  const activeOverlays = useMemo(() => {
    const active: Overlay[] = []
    const flood = floodOverlays.find((overlay) => overlay.return_period === floodPeriod)
    if (flood) active.push(flood)
    if (showObserved && observedOverlay) active.push(observedOverlay)
    if (showRadar && radarOverlay) active.push(radarOverlay)
    if (showLowSpots && lowSpotOverlay) active.push(lowSpotOverlay)
    return active
  }, [floodOverlays, floodPeriod, showObserved, observedOverlay, showRadar, radarOverlay, showLowSpots, lowSpotOverlay])

  const pending = status?.pending ?? []
  const statusText = statusError
    ? 'API unavailable'
    : !status
      ? 'Loading data…'
      : pending.length === 0
        ? 'All layers ready'
        : `${pending.length} layer${pending.length === 1 ? '' : 's'} pending`

  return (
    <main className={`app-shell ${report ? 'has-report' : ''}`}>
      <header className="topbar no-print">
        <div className="brand-mark" aria-hidden="true">MP</div>
        <div className="brand-copy">
          <strong>Monsoon Property Intelligence</strong>
          <span>Site screening · Varanasi pilot</span>
        </div>
        <div className="topbar-actions">
          <button type="button" className="button secondary" onClick={() => setBatchOpen(true)}>
            <FileSpreadsheet size={16} aria-hidden="true" /> Screen a list
          </button>
          <div className="status-wrap">
            <button
              type="button"
              className={`status ${status && pending.length === 0 ? 'ready' : ''} ${statusError ? 'down' : ''}`}
              onClick={() => setStatusOpen((open) => !open)}
              aria-expanded={statusOpen}
            >
              <span aria-hidden="true" /> {statusText}
            </button>
            {statusOpen && (
              <div className="status-popover" role="dialog" aria-label="Data status">
                {statusError && (
                  <p>
                    {statusError} Start it with <code>uv run uvicorn monsoon_property_intelligence.api.app:app</code>.
                  </p>
                )}
                {status && pending.length === 0 && <p>Every configured layer is loaded.</p>}
                {pending.map((item) => (
                  <div key={item.key} className="pending-item">
                    <strong>{item.title}</strong>
                    <p>{item.reason}</p>
                    <code>{item.fix}</code>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      </header>

      <section className="workspace">
        <aside className="side-panel no-print" aria-label="Tools and layers">
          <div className="panel-block">
            <label className="search">
              <Search size={16} aria-hidden="true" />
              <input
                value={query}
                onChange={(event) => setQuery(event.target.value)}
                placeholder="Find a locality, or paste lat, lng"
                aria-label="Find a locality or coordinates"
                onKeyDown={(event) => {
                  if (event.key !== 'Enter') return
                  const match = query.match(/^\s*(-?\d+(?:\.\d+)?)\s*[, ]\s*(-?\d+(?:\.\d+)?)\s*$/)
                  if (match) {
                    goTo(Number(match[1]), Number(match[2]), 17)
                  } else if (visiblePlaces[0]) {
                    goTo(visiblePlaces[0].lat, visiblePlaces[0].lon)
                    setPickedQuery(query)
                  }
                }}
              />
            </label>
            {visiblePlaces.length > 0 && (
              <ul className="search-results">
                {visiblePlaces.map((place) => (
                  <li key={`${place.name}-${place.lat}`}>
                    <button
                      type="button"
                      onClick={() => {
                        goTo(place.lat, place.lon)
                        setQuery(place.name)
                        setPickedQuery(place.name)
                      }}
                    >
                      {place.name} <span>{place.kind}</span>
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </div>

          <div className="panel-block">
            <span className="eyebrow">Screen a plot</span>
            <div className="tool-switch" role="group" aria-label="Plot tool">
              <button type="button" className={tool === 'pin' ? 'active' : ''} onClick={() => selectTool('pin')}>
                <MapPin size={16} aria-hidden="true" /> Drop a pin
              </button>
              <button type="button" className={tool === 'draw' ? 'active' : ''} onClick={() => selectTool('draw')}>
                <Pentagon size={16} aria-hidden="true" /> Draw boundary
              </button>
            </div>
            {tool === 'pin' ? (
              <label className="range">
                <span>
                  Radius around the pin <strong>{radius} m</strong>
                </span>
                <input
                  type="range"
                  min={10}
                  max={300}
                  step={10}
                  value={radius}
                  onChange={(event) => changeRadius(Number(event.target.value))}
                />
              </label>
            ) : (
              <div className="draw-help">
                <p>
                  Click each corner of the plot on the map.{' '}
                  {draft.length > 0 ? `${draft.length} corner${draft.length === 1 ? '' : 's'} placed.` : ''}
                </p>
                <div className="draw-actions">
                  <button type="button" className="button primary" onClick={finishDraft} disabled={draft.length < 3}>
                    <Check size={16} aria-hidden="true" /> Finish
                  </button>
                  <button
                    type="button"
                    className="button secondary"
                    onClick={() => setDraft((points) => points.slice(0, -1))}
                    disabled={draft.length === 0}
                  >
                    <Undo size={16} aria-hidden="true" /> Undo
                  </button>
                </div>
              </div>
            )}
            <label className="field">
              Reference (optional)
              <input
                value={label}
                onChange={(event) => setLabel(event.target.value)}
                placeholder="e.g. Survey no. 214, Shivpur"
                maxLength={120}
              />
            </label>
            {plot && (
              <button type="button" className="link-button" onClick={clearPlot}>
                <X size={14} aria-hidden="true" /> Clear plot
              </button>
            )}
            {loading && <p className="hint">Analysing…</p>}
            {error && <p className="form-error" role="alert">{error}</p>}
          </div>

          <div className="panel-block">
            <span className="eyebrow">
              <Layers size={13} aria-hidden="true" /> Map layers
            </span>
            <label className="toggle">
              <input type="checkbox" checked={showGrid} onChange={(event) => setShowGrid(event.target.checked)} />
              Area screening map
            </label>
            {showGrid && grid && (
              <ul className="legend">
                {CLASS_ORDER.map((key) => (
                  <li key={key} title={CLASS_HINTS[key]}>
                    <i style={{ background: CLASS_COLORS[key] }} />
                    <span>{grid.classes[key]}</span>
                    <em>{grid.summary[key]}</em>
                  </li>
                ))}
                <li className="legend-note">
                  {grid.cell_area_ha} ha cells; the number is how many cells fall in each class. Hover a
                  cell for its figures.
                </li>
              </ul>
            )}

            <div className="layer-group">
              <span className="layer-title">Modelled river flood</span>
              <div className="chips" role="group" aria-label="Flood event size">
                <button type="button" className={floodPeriod === null ? 'active' : ''} onClick={() => setFloodPeriod(null)}>
                  Off
                </button>
                {floodOverlays.map((overlay) => (
                  <button
                    type="button"
                    key={overlay.key}
                    className={floodPeriod === overlay.return_period ? 'active' : ''}
                    onClick={() => setFloodPeriod(overlay.return_period ?? null)}
                    title={`1-in-${overlay.return_period}-year flood`}
                  >
                    {overlay.return_period}
                  </button>
                ))}
              </div>
              {floodPeriod !== null && floodOverlays[0] && (
                <ul className="legend compact">
                  {floodOverlays[0].legend.map((entry) => (
                    <li key={entry.label}>
                      <i style={{ background: entry.color }} />
                      <span>{entry.label}</span>
                    </li>
                  ))}
                  <li className="legend-note">Depth in a 1-in-{floodPeriod}-year flood. {floodOverlays[0].source}.</li>
                </ul>
              )}
            </div>

            <label className="toggle">
              <input
                type="checkbox"
                checked={showObserved}
                onChange={(event) => setShowObserved(event.target.checked)}
                disabled={!observedOverlay}
              />
              Open water observed, 1984–2021
            </label>
            {showObserved && observedOverlay && (
              <ul className="legend compact">
                {observedOverlay.legend.map((entry) => (
                  <li key={entry.label}>
                    <i style={{ background: entry.color }} />
                    <span>{entry.label}</span>
                  </li>
                ))}
              </ul>
            )}
            <label className={`toggle ${radarOverlay ? '' : 'disabled'}`}>
              <input
                type="checkbox"
                checked={showRadar && Boolean(radarOverlay)}
                onChange={(event) => setShowRadar(event.target.checked)}
                disabled={!radarOverlay}
              />
              Monsoon flooding by year (radar)
              {!radarOverlay && <span className="pending-tag">pending</span>}
            </label>
            {showRadar && radarOverlay && (
              <ul className="legend compact">
                {radarOverlay.legend.map((entry) => (
                  <li key={entry.label}>
                    <i style={{ background: entry.color }} />
                    <span>{entry.label}</span>
                  </li>
                ))}
              </ul>
            )}
            <label className={`toggle ${lowSpotOverlay ? '' : 'disabled'}`}>
              <input
                type="checkbox"
                checked={showLowSpots && Boolean(lowSpotOverlay)}
                onChange={(event) => setShowLowSpots(event.target.checked)}
                disabled={!lowSpotOverlay}
              />
              Low spots (terrain)
              {!lowSpotOverlay && <span className="pending-tag">pending</span>}
            </label>
            {showLowSpots && lowSpotOverlay && (
              <ul className="legend compact">
                {lowSpotOverlay.legend.map((entry) => (
                  <li key={entry.label}>
                    <i style={{ background: entry.color }} />
                    <span>{entry.label}</span>
                  </li>
                ))}
              </ul>
            )}
            <label className="toggle">
              <input
                type="checkbox"
                checked={showProjects}
                onChange={(event) => setShowProjects(event.target.checked)}
              />
              Infrastructure projects
              <i className="swatch-line" />
            </label>
            <label className="toggle">
              <input
                type="checkbox"
                checked={showRera && Boolean(rera?.projects.length)}
                onChange={(event) => setShowRera(event.target.checked)}
                disabled={!rera?.projects.length}
              />
              Private projects (UP-RERA)
              {!rera?.projects.length && <span className="pending-tag">pending</span>}
            </label>
            {showRera && rera && rera.projects.length > 0 && (
              <>
                <ul className="legend compact">
                  {(Object.keys(RERA_STATUS_LABELS) as ReraStatus[]).map((key) => (
                    <li key={key}>
                      <i style={{ background: RERA_STATUS_COLORS[key], borderRadius: '50%' }} />
                      <span>{RERA_STATUS_LABELS[key]}</span>
                    </li>
                  ))}
                </ul>
                <p className="layer-note">
                  {rera.projects.length} located
                  {rera.unlocated ? `, ${rera.unlocated} without usable coordinates` : ''}. Red ring:
                  missed progress reports. Snapshot{' '}
                  {rera.retrieved_at
                    ? new Date(rera.retrieved_at).toLocaleDateString('en-IN', { dateStyle: 'medium' })
                    : ''}
                  .
                </p>
              </>
            )}
            {circleRates && circleRates.localities.length > 0 ? (
              <label className="toggle">
                <input
                  type="checkbox"
                  checked={showCircleRates}
                  onChange={(event) => setShowCircleRates(event.target.checked)}
                />
                Circle rates (IGRS)
              </label>
            ) : (
              <div className="layer-info">
                <span className="layer-title">Circle rates (IGRS)</span>
                <p className="layer-note">
                  {circleRates?.unlocated
                    ? `${circleRates.unlocated} localities read. The lists name localities, not map positions, so they are not drawn on the map. Pick a plot, then look up the locality named in the deed under "Check a deal".`
                    : 'Not loaded yet.'}
                </p>
              </div>
            )}
            {showCircleRates && circleRates && circleRates.localities.length > 0 && (
              <>
                <ul className="legend compact">
                  {CIRCLE_RATE_BANDS.map((band) => (
                    <li key={band.label}>
                      <i style={{ background: band.color, borderRadius: '50%' }} />
                      <span>{band.label} per m²</span>
                    </li>
                  ))}
                </ul>
                <p className="layer-note">
                  Land rate by listed locality. {circleRates.localities.length} placed
                  {circleRates.unlocated ? `, ${circleRates.unlocated} not placed` : ''}; dashed: placed by
                  name search. Lists: {circleRates.lists.map((item) => `${item.office} (${new Date(item.effective_from).toLocaleDateString('en-IN', { month: 'short', year: 'numeric' })})`).join(', ')}.
                </p>
              </>
            )}

            <div className="layer-group">
              <span className="layer-title">Base map</span>
              <div className="chips" role="group" aria-label="Base map">
                <button type="button" className={basemap === 'streets' ? 'active' : ''} onClick={() => setBasemap('streets')}>
                  Streets
                </button>
                <button type="button" className={basemap === 'satellite' ? 'active' : ''} onClick={() => setBasemap('satellite')}>
                  Satellite
                </button>
              </div>
            </div>
          </div>
        </aside>

        <section className="map-panel no-print" aria-label="Map">
          <PropertyMap
            bounds={status?.bounds ?? null}
            basemap={basemap}
            tool={tool}
            draft={draft}
            plot={plot}
            overlays={activeOverlays}
            grid={grid}
            showGrid={showGrid}
            register={register}
            showProjects={showProjects}
            rera={rera}
            showRera={showRera}
            circleRates={circleRates}
            showCircleRates={showCircleRates}
            focus={focus}
            onMapClick={handleMapClick}
            onFinishDraft={finishDraft}
          />
          {!report && !loading && (
            <div className="map-instruction">
              {tool === 'pin'
                ? 'Click anywhere inside the dashed boundary to screen that spot'
                : 'Click each corner of the plot, then Finish'}
            </div>
          )}
        </section>

        {report && plot && (
          <ReportPanel
            report={report}
            plot={plot}
            horizon={horizon}
            onHorizonChange={changeHorizon}
            onClose={clearPlot}
          />
        )}
      </section>

      {batchOpen && (
        <BatchDialog
          horizon={horizon}
          onClose={() => setBatchOpen(false)}
          onLocate={(lat, lng, id) => {
            setBatchOpen(false)
            setTool('pin')
            setLabel(id)
            goTo(lat, lng, 17)
            const next: PlotInput = { kind: 'pin', lat, lng, radius_m: radius }
            setPlot(next)
            void analyze(next, id, horizon)
          }}
        />
      )}
    </main>
  )
}

export default App
