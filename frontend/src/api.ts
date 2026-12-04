export const API_URL: string = import.meta.env.VITE_API_URL ?? 'http://127.0.0.1:8000'

export type Confidence = 'high' | 'medium' | 'low' | 'unavailable'
export type Rating = 'LOW' | 'MODERATE' | 'HIGH' | 'UNDETERMINED'
export type Severity = 'critical' | 'caution' | 'positive' | 'info'
export type LatLng = [number, number]

export type Evidence = {
  key: string
  label: string
  value: string
  detail: string | null
  data: Record<string, unknown>
  source: string
  source_date: string
  resolution_m: number | null
  confidence: Confidence
  missing_reason: string | null
}

export type FloodStep = {
  return_period: number
  annual_chance_pct: number
  share_pct: number
  max_depth_m: number
  mean_wet_depth_m: number
}

export type NearbyProject = {
  id: string
  name: string
  category: string
  status: string
  status_note: string
  status_as_of: string
  distance_km: number | null
  precision: string
  precision_note: string
  source_title: string
  source_url: string
}

export type ReraStatus = 'ongoing' | 'past_declared_completion' | 'completed' | 'deregistered'

export type NearbyReraProject = {
  registration_no: string
  name: string
  promoter: string
  project_type: string
  status: ReraStatus
  qpr_default: boolean
  declared_completion: string | null
  project_complaints: number | null
  distance_km: number
  location_check: string
  source_url: string | null
}

export type ReraProject = Omit<NearbyReraProject, 'distance_km'> & {
  district: string
  tehsil: string | null
  start_date: string | null
  registered_on: string | null
  promoter_project_count: number | null
  promoter_complaints: number | null
  lon: number
  lat: number
}

export type ReraSnapshot = {
  retrieved_at: string | null
  source: string | null
  unlocated: number
  projects: ReraProject[]
}

export const RERA_STATUS_LABELS: Record<ReraStatus, string> = {
  ongoing: 'Ongoing',
  past_declared_completion: 'Past declared date',
  completed: 'Completed',
  deregistered: 'De-registered',
}

export const RERA_STATUS_COLORS: Record<ReraStatus, string> = {
  ongoing: '#0e7490',
  past_declared_completion: '#a16207',
  completed: '#4b5563',
  deregistered: '#b91c1c',
}

export type AreaClassKey = 'urban' | 'developing' | 'rural'

export type NearbyCircleRate = {
  v_code: string
  name_en: string
  name_hi: string
  office: string
  area_class: AreaClassKey | null
  ward_or_pargana: string | null
  land_rate: number
  shop_land_rate: number | null
  road_rates: { segment: string; land_rate: number }[]
  distance_km: number
  location_method: 'osm_place' | 'geocoded'
}

export type CircleRateLocality = Omit<NearbyCircleRate, 'distance_km' | 'shop_land_rate' | 'land_rate'> & {
  office_code: string
  land_rate: number | null
  land_rate_outside_ward: number | null
  commercial: { shop_land: number | null; construction: number | null } | null
  lon: number
  lat: number
  location_match: string | null
}

export type CircleRateMatch = Omit<CircleRateLocality, 'lon' | 'lat' | 'location_method'> & {
  lon: number | null
  lat: number | null
  location_method: 'osm_place' | 'geocoded' | null
  effective_from: string | null
  amended_by: string[]
  notes: { pdf: string | null; effective_from: string; order: string; summary: string }[]
}

export type CircleRateTable = {
  built_at: string | null
  lists: { office: string; effective_from: string; pdf: string; pages: number }[]
  unlocated: number
  issues: number
  localities: CircleRateLocality[]
}

export const CIRCLE_RATE_BANDS: { max: number; label: string; color: string }[] = [
  { max: 10_000, label: 'under ₹10k', color: '#ede9fe' },
  { max: 20_000, label: '₹10–20k', color: '#c4b5fd' },
  { max: 40_000, label: '₹20–40k', color: '#8b5cf6' },
  { max: 80_000, label: '₹40–80k', color: '#6d28d9' },
  { max: Infinity, label: '₹80k and over', color: '#3b0764' },
]

export const circleRateColor = (rate: number | null): string =>
  rate == null ? '#9ca3af' : CIRCLE_RATE_BANDS.find((band) => rate < band.max)!.color

export const AREA_CLASS_LABELS: Record<AreaClassKey, string> = {
  urban: 'Urban',
  developing: 'Developing',
  rural: 'Rural',
}

export function formatInr(value: number): string {
  if (value >= 1e7) return `₹${(value / 1e7).toFixed(2)} crore`
  if (value >= 1e5) return `₹${(value / 1e5).toFixed(2)} lakh`
  return `₹${Math.round(value).toLocaleString('en-IN')}`
}

export type SiteReport = {
  label: string
  geometry: { type: 'Polygon'; coordinates: number[][][] }
  centroid: [number, number]
  area_m2: number
  locality: string | null
  rating: { rating: Rating; evidence_confidence: Confidence; rationale: string[] }
  headline: string
  flags: { severity: Severity; title: string; detail: string }[]
  flood_profile: FloodStep[]
  holding_risk: {
    horizon_years: number
    first_flooded_return_period: number | null
    horizon_chance_low_pct: number
    horizon_chance_high_pct: number
    statement: string
  }
  sections: { key: string; title: string; items: Evidence[] }[]
  projects: NearbyProject[]
  rera_projects: NearbyReraProject[]
  circle_rates: NearbyCircleRate[]
  gaps: string[]
  disclaimer: string
  generated_at: string
}

export type LegendEntry = { label: string; color: string }

export type Overlay = {
  key: string
  group: 'flood' | 'observed' | 'terrain'
  title: string
  return_period?: number
  legend: LegendEntry[]
  bounds: [LatLng, LatLng]
  source: string
}

export type SiteStatus = {
  city: string
  bounds: [LatLng, LatLng]
  overlays: Overlay[]
  pending: { key: string; title: string; reason: string; fix: string }[]
  projects: number
  rera_projects: number
  circle_rate_localities: number
}

export type AreaCell = {
  id: string
  class: string
  built_up_pct: number
  flood_rp20_pct: number
  flood_rp100_pct: number
  depth_rp100_m: number
  observed_water_pct: number
  building_cover_pct: number | null
  radar_flood_years?: number
  built_2019_pct?: number
  built_2025_pct?: number
}

export type AreaGrid = GeoJSON.FeatureCollection<GeoJSON.Polygon, AreaCell> & {
  classes: Record<string, string>
  summary: Record<string, number>
  cell_area_ha: number
}

export type RegisterProject = Omit<NearbyProject, 'distance_km'> & {
  summary: string
  agency: string | null
  cost_crore: number | null
  geometry: GeoJSON.Geometry | null
}

export type ProjectRegister = {
  compiled_on: string | null
  method: string | null
  projects: RegisterProject[]
}

export type Place = { name: string; kind: string; lon: number; lat: number }

export type BatchResult = Record<string, string | number | null>

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_URL}${path}`, init)
  if (!response.ok) {
    let message = `Request failed (${response.status})`
    try {
      const body = (await response.json()) as { detail?: unknown }
      if (typeof body.detail === 'string') message = body.detail
    } catch {
      // keep the generic message
    }
    throw new Error(message)
  }
  return (await response.json()) as T
}

const post = (body: unknown): RequestInit => ({
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify(body),
})

export type PlotInput =
  | { kind: 'polygon'; ring: LatLng[] }
  | { kind: 'pin'; lat: number; lng: number; radius_m: number }

function plotBody(plot: PlotInput) {
  return plot.kind === 'polygon'
    ? {
        geometry: {
          type: 'Polygon',
          coordinates: [[...plot.ring, plot.ring[0]].map(([lat, lng]) => [lng, lat])],
        },
      }
    : { latitude: plot.lat, longitude: plot.lng, radius_m: plot.radius_m }
}

export function analyzePlot(plot: PlotInput, label: string, horizonYears: number) {
  return request<SiteReport>(
    '/site/analyze',
    post({ ...plotBody(plot), label, horizon_years: horizonYears }),
  )
}

export type Buyer = 'man' | 'woman' | 'joint'

export type DealTerms = {
  office_code: string
  v_code: string
  asking_price_inr: number
  area_m2: number | null
  outside_ward: boolean
  road_segment: string | null
  buyer: Buyer
  rera_registration_no: string | null
}

export type DealIssue = {
  level: 'stop' | 'check' | 'note' | 'good'
  title: string
  detail: string
  action: string | null
}

export type DealCheck = {
  verdict: 'stop' | 'check' | 'clear'
  headline: string
  locality: string
  office: string
  list_effective_from: string | null
  valuation: {
    rate_per_m2: number | null
    rate_basis: string
    area_m2: number
    area_source: string
    circle_value_inr: number | null
    asking_price_inr: number
    premium_pct: number | null
    duty_base_inr: number
    duty_base_reason: string
    stamp_duty_pct: number
    stamp_duty_inr: number
    registration_fee_inr: number
    total_cash_inr: number
    notes: string[]
  }
  issues: DealIssue[]
  checklist: { title: string; why: string; where: string; triggered: boolean }[]
  upside: string[]
  rules_as_of: string
  rules_sources: string[]
  disclaimer: string
}

export const checkDeal = (plot: PlotInput, terms: DealTerms) =>
  request<DealCheck>('/site/deal', post({ plot: plotBody(plot), terms }))

/** Read an Indian price as typed: "45 lakh", "1.2 cr", "₹45,00,000", "4500000". */
export function parseInr(text: string): number | null {
  const match = text
    .toLowerCase()
    .replace(/[₹,\s]/g, '')
    .replace(/rs\.?/, '')
    .match(/^(\d+(?:\.\d+)?)(crores?|cr|lakhs?|lacs?|lac|l|k)?$/)
  if (!match) return null
  const value = Number(match[1])
  const unit = match[2] ?? ''
  const factor = unit.startsWith('c') ? 1e7 : unit.startsWith('l') ? 1e5 : unit === 'k' ? 1e3 : 1
  const result = value * factor
  return result > 0 ? result : null
}

export const fetchStatus = () => request<SiteStatus>('/site/status')
export const fetchGrid = () => request<AreaGrid>('/site/grid')
export const fetchProjects = () => request<ProjectRegister>('/site/projects')
export const fetchRera = () => request<ReraSnapshot>('/site/rera')
export const fetchCircleRates = () => request<CircleRateTable>('/site/circle-rates')
export const searchCircleRates = (query: string) =>
  request<{ results: CircleRateMatch[] }>(`/site/circle-rates/search?q=${encodeURIComponent(query)}`)
export const searchPlaces = (query: string) =>
  request<{ results: Place[] }>(`/site/places?q=${encodeURIComponent(query)}`)
export const runBatch = (
  rows: { id: string; latitude: number; longitude: number; radius_m: number }[],
  horizonYears: number,
) =>
  request<{ count: number; results: BatchResult[] }>(
    '/site/batch',
    post({ rows, horizon_years: horizonYears }),
  )
export const overlayUrl = (key: string) => `${API_URL}/site/overlays/${key}.png`

export const CLASS_COLORS: Record<string, string> = {
  floodplain: '#1f5a8c',
  open_exposed: '#7fb2d9',
  built_exposed: '#c2410c',
  established: '#6b7280',
  developing: '#2f9e6e',
  open: '#cfdcc0',
}

export function formatArea(areaM2: number): string {
  if (areaM2 >= 10_000) {
    return `${(areaM2 / 10_000).toFixed(2)} ha · ${(areaM2 / 4046.86).toFixed(2)} acres`
  }
  return `${Math.round(areaM2).toLocaleString('en-IN')} m² · ${Math.round(areaM2 * 10.7639).toLocaleString('en-IN')} sq ft`
}
