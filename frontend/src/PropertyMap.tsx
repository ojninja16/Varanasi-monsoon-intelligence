import { useEffect, useMemo, useState } from 'react'
import L from 'leaflet'
import {
  Circle,
  CircleMarker,
  GeoJSON,
  ImageOverlay,
  MapContainer,
  Polygon,
  Polyline,
  Popup,
  TileLayer,
  Tooltip,
  useMap,
  useMapEvents,
} from 'react-leaflet'
import 'leaflet/dist/leaflet.css'
import {
  type AreaCell,
  type AreaGrid,
  CLASS_COLORS,
  type LatLng,
  type Overlay,
  type PlotInput,
  type ProjectRegister,
  RERA_STATUS_COLORS,
  RERA_STATUS_LABELS,
  type RegisterProject,
  type ReraProject,
  type ReraSnapshot,
  type CircleRateLocality,
  type CircleRateTable,
  AREA_CLASS_LABELS,
  circleRateColor,
  formatInr,
  overlayUrl,
} from './api'

export type Tool = 'pin' | 'draw'
export type Basemap = 'streets' | 'satellite'

type PropertyMapProps = {
  bounds: [LatLng, LatLng] | null
  basemap: Basemap
  tool: Tool
  draft: LatLng[]
  plot: PlotInput | null
  overlays: Overlay[]
  grid: AreaGrid | null
  showGrid: boolean
  register: ProjectRegister | null
  showProjects: boolean
  rera: ReraSnapshot | null
  showRera: boolean
  circleRates: CircleRateTable | null
  showCircleRates: boolean
  focus: { lat: number; lng: number; zoom: number; token: number } | null
  onMapClick: (lat: number, lng: number) => void
  onFinishDraft: () => void
}

const BASEMAPS: Record<Basemap, { url: string; attribution: string; maxNativeZoom: number }> = {
  streets: {
    url: 'https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png',
    attribution:
      '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap contributors</a>',
    maxNativeZoom: 19,
  },
  satellite: {
    url: 'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}',
    attribution: 'Imagery &copy; Esri, Maxar, Earthstar Geographics',
    maxNativeZoom: 18,
  },
}

const STATUS_LABELS: Record<string, string> = {
  operational: 'Operational',
  partly_open: 'Partly open',
  under_construction: 'Under construction',
  approved: 'Approved',
  proposed: 'Proposed',
}

function Interactions({
  tool,
  onMapClick,
  onFinishDraft,
  onZoom,
}: Pick<PropertyMapProps, 'tool' | 'onMapClick' | 'onFinishDraft'> & {
  onZoom: (zoom: number) => void
}) {
  const map = useMap()
  useMapEvents({
    zoomend() {
      onZoom(map.getZoom())
    },
    click(event) {
      onMapClick(event.latlng.lat, event.latlng.lng)
    },
    dblclick() {
      if (tool === 'draw') onFinishDraft()
    },
  })
  useEffect(() => {
    if (tool === 'draw') map.doubleClickZoom.disable()
    else map.doubleClickZoom.enable()
  }, [map, tool])
  return null
}

function Focus({ focus }: Pick<PropertyMapProps, 'focus'>) {
  const map = useMap()
  useEffect(() => {
    if (focus) map.flyTo([focus.lat, focus.lng], focus.zoom, { duration: 0.6 })
  }, [focus, map])
  return null
}

function projectStyle(project: RegisterProject): L.PathOptions {
  const indicative = project.precision === 'indicative'
  return {
    color: '#7c3aed',
    weight: indicative ? 2 : 3,
    opacity: indicative ? 0.55 : 0.9,
    dashArray: indicative ? '6 6' : undefined,
  }
}

function ProjectPopup({ project }: { project: RegisterProject }) {
  return (
    <Popup maxWidth={300}>
      <div className="project-popup">
        <strong>{project.name}</strong>
        <span className={`status-pill status-${project.status}`}>
          {STATUS_LABELS[project.status] ?? project.status} · as of {project.status_as_of}
        </span>
        <p>{project.status_note}</p>
        <p className="muted">{project.precision_note}</p>
        <a href={project.source_url} target="_blank" rel="noreferrer">
          {project.source_title}
        </a>
      </div>
    </Popup>
  )
}

function formatMonth(value: string | null): string {
  if (!value) return 'not declared'
  return new Date(value).toLocaleDateString('en-IN', { month: 'short', year: 'numeric' })
}

function ReraPopup({ project }: { project: ReraProject }) {
  return (
    <Popup maxWidth={300}>
      <div className="project-popup">
        <strong>{project.name}</strong>
        <span className={`status-pill rera-${project.status}`}>
          {RERA_STATUS_LABELS[project.status]}
          {project.qpr_default ? ' · missed progress reports' : ''}
        </span>
        <p>
          {project.project_type} · {project.promoter}
          <br />
          Declared completion: {formatMonth(project.declared_completion)}
          {project.project_complaints ? (
            <>
              <br />
              Complaints on this project: {project.project_complaints}
            </>
          ) : null}
        </p>
        <p className="muted">
          {project.registration_no}. Location as entered by the promoter
          {project.location_check === 'swapped' ? ' (latitude and longitude were swapped; corrected)' : ''}.
        </p>
        {project.source_url && (
          <a href={project.source_url} target="_blank" rel="noreferrer">
            UP-RERA record
          </a>
        )}
      </div>
    </Popup>
  )
}

function CircleRatePopup({ locality }: { locality: CircleRateLocality }) {
  return (
    <Popup maxWidth={300}>
      <div className="project-popup">
        <strong>
          {locality.name_en} <span className="muted">{locality.name_hi}</span>
        </strong>
        <p>
          Land: {locality.land_rate != null ? `${formatInr(locality.land_rate)} per m²` : 'rate not read'}
          {locality.commercial?.shop_land != null && (
            <>
              <br />
              Shop land: {formatInr(locality.commercial.shop_land)} per m²
            </>
          )}
          {locality.road_rates.map((road) => (
            <span key={road.segment}>
              <br />
              On {road.segment}: {formatInr(road.land_rate)} per m²
            </span>
          ))}
        </p>
        <p className="muted">
          V-code {locality.v_code} · {locality.area_class ? AREA_CLASS_LABELS[locality.area_class] : 'unclassified'}
          {locality.ward_or_pargana ? ` · ${locality.ward_or_pargana}` : ''} · {locality.office} office.{' '}
          {locality.location_method === 'geocoded'
            ? 'Placed by a name search; may be a same-named place.'
            : `Placed at the OpenStreetMap place "${locality.location_match}".`}
        </p>
      </div>
    </Popup>
  )
}

function cellTooltip(cell: AreaCell, classes: Record<string, string>): string {
  const lines = [
    `<strong>${classes[cell.class] ?? cell.class}</strong>`,
    `Built-up (2021): ${cell.built_up_pct}%`,
    `Flooded, 1-in-20-year: ${cell.flood_rp20_pct}% of area`,
    `Flooded, 1-in-100-year: ${cell.flood_rp100_pct}% of area`,
  ]
  if (cell.depth_rp100_m > 0) lines.push(`Deepest, 1-in-100-year: ${cell.depth_rp100_m} m`)
  if (cell.radar_flood_years !== undefined)
    lines.push(`Monsoons with standing water: ${cell.radar_flood_years} of 10`)
  if (cell.built_2019_pct !== undefined && cell.built_2025_pct !== undefined)
    lines.push(`Built-up 2019 → 2025: ${cell.built_2019_pct}% → ${cell.built_2025_pct}%`)
  return lines.join('<br/>')
}

export function PropertyMap({
  bounds,
  basemap,
  tool,
  draft,
  plot,
  overlays,
  grid,
  showGrid,
  register,
  showProjects,
  rera,
  showRera,
  circleRates,
  showCircleRates,
  focus,
  onMapClick,
  onFinishDraft,
}: PropertyMapProps) {
  const base = BASEMAPS[basemap]
  const [zoom, setZoom] = useState(12)
  // Fade the area cells once the user is close enough to read the base map under a plot.
  const closeUp = zoom >= 15
  const gridLayer = useMemo(() => {
    if (!grid || !showGrid) return null
    return (
      <GeoJSON
        key={`area-grid-${tool}`}
        data={grid}
        interactive={tool === 'pin'}
        style={(feature) => {
          const cell = feature?.properties as AreaCell
          return {
            fillColor: CLASS_COLORS[cell.class] ?? '#999',
            fillOpacity: (cell.class === 'open' ? 0.28 : 0.55) * (closeUp ? 0.35 : 1),
            color: closeUp ? (CLASS_COLORS[cell.class] ?? '#999') : '#ffffff',
            weight: closeUp ? 1 : 0.4,
            opacity: closeUp ? 0.7 : 0.5,
          }
        }}
        onEachFeature={(feature, layer) => {
          layer.bindTooltip(cellTooltip(feature.properties as AreaCell, grid.classes), {
            sticky: true,
            className: 'cell-tooltip',
          })
        }}
      />
    )
  }, [grid, showGrid, tool, closeUp])

  return (
    <MapContainer
      center={[25.3176, 82.9739]}
      zoom={12}
      minZoom={10}
      maxZoom={20}
      maxBounds={bounds ? L.latLngBounds(bounds).pad(0.4) : undefined}
      scrollWheelZoom
      className={`property-map tool-${tool}`}
      aria-label="Interactive map of the Varanasi pilot area"
    >
      <TileLayer
        key={basemap}
        attribution={base.attribution}
        url={base.url}
        maxNativeZoom={base.maxNativeZoom}
        maxZoom={20}
      />
      {gridLayer}
      {overlays.map((overlay) => (
        <ImageOverlay
          key={overlay.key}
          url={overlayUrl(overlay.key)}
          bounds={overlay.bounds}
          opacity={0.85}
          className="raster-overlay"
        />
      ))}
      {bounds && (
        <Polygon
          positions={[
            [bounds[0][0], bounds[0][1]],
            [bounds[0][0], bounds[1][1]],
            [bounds[1][0], bounds[1][1]],
            [bounds[1][0], bounds[0][1]],
          ]}
          pathOptions={{ color: '#17211d', weight: 1.2, dashArray: '4 6', fill: false }}
          interactive={false}
        />
      )}
      {showProjects &&
        register?.projects.map((project) => {
          const geometry = project.geometry
          if (!geometry) return null
          if (geometry.type === 'Point') {
            const [lng, lat] = geometry.coordinates
            return (
              <CircleMarker
                key={project.id}
                center={[lat, lng]}
                radius={7}
                pathOptions={{
                  color: '#ffffff',
                  weight: 2,
                  fillColor: '#7c3aed',
                  fillOpacity: project.precision === 'indicative' ? 0.5 : 0.95,
                }}
              >
                <Tooltip direction="top" offset={[0, -6]}>
                  {project.name}
                </Tooltip>
                <ProjectPopup project={project} />
              </CircleMarker>
            )
          }
          return (
            <GeoJSON key={project.id} data={geometry} style={() => projectStyle(project)}>
              <Tooltip sticky>{project.name}</Tooltip>
              <ProjectPopup project={project} />
            </GeoJSON>
          )
        })}
      {showCircleRates &&
        circleRates?.localities.map((locality) => (
          <CircleMarker
            key={`${locality.office_code}-${locality.v_code}`}
            center={[locality.lat, locality.lon]}
            radius={6}
            pathOptions={{
              color: '#3b0764',
              weight: 1.2,
              dashArray: locality.location_method === 'geocoded' ? '2 2' : undefined,
              fillColor: circleRateColor(locality.land_rate),
              fillOpacity: 0.85,
            }}
          >
            <Tooltip direction="top" offset={[0, -5]}>
              {locality.name_en}
              {locality.land_rate != null ? ` · ${formatInr(locality.land_rate)}/m²` : ''}
            </Tooltip>
            <CircleRatePopup locality={locality} />
          </CircleMarker>
        ))}
      {showRera &&
        rera?.projects.map((project) => {
          const warned = project.qpr_default || project.status === 'deregistered'
          return (
            <CircleMarker
              key={project.registration_no}
              center={[project.lat, project.lon]}
              radius={5.5}
              pathOptions={{
                color: warned ? '#b91c1c' : '#ffffff',
                weight: warned ? 2.5 : 1.5,
                fillColor: RERA_STATUS_COLORS[project.status],
                fillOpacity: 0.9,
              }}
            >
              <Tooltip direction="top" offset={[0, -5]}>
                {project.name} · {RERA_STATUS_LABELS[project.status]}
              </Tooltip>
              <ReraPopup project={project} />
            </CircleMarker>
          )
        })}
      {plot?.kind === 'polygon' && (
        <Polygon
          positions={plot.ring}
          pathOptions={{ color: '#0f172a', weight: 2.5, fillColor: '#facc15', fillOpacity: 0.25 }}
          interactive={false}
        />
      )}
      {plot?.kind === 'pin' && (
        <>
          <Circle
            center={[plot.lat, plot.lng]}
            radius={plot.radius_m}
            pathOptions={{ color: '#0f172a', weight: 2.5, fillColor: '#facc15', fillOpacity: 0.25 }}
            interactive={false}
          />
          <CircleMarker
            center={[plot.lat, plot.lng]}
            radius={3}
            pathOptions={{ color: '#0f172a', fillColor: '#0f172a', fillOpacity: 1 }}
            interactive={false}
          />
        </>
      )}
      {draft.length > 0 && (
        <>
          <Polyline
            positions={draft.length > 2 ? [...draft, draft[0]] : draft}
            pathOptions={{ color: '#0f172a', weight: 2, dashArray: '5 5' }}
            interactive={false}
          />
          {draft.map((point, index) => (
            <CircleMarker
              key={`${point[0]}-${point[1]}-${index}`}
              center={point}
              radius={5}
              pathOptions={{ color: '#0f172a', weight: 2, fillColor: '#ffffff', fillOpacity: 1 }}
              interactive={false}
            />
          ))}
        </>
      )}
      <Interactions tool={tool} onMapClick={onMapClick} onFinishDraft={onFinishDraft} onZoom={setZoom} />
      <Focus focus={focus} />
    </MapContainer>
  )
}
