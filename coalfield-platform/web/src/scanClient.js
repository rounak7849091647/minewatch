/**
 * Browser-side prospectivity scan, for the static (serverless) build.
 *
 * This is a PORT of api/prospectivity.py — deliberately a narrow one. The
 * thresholds are not retyped here; they are fetched from constants.json, which
 * is written straight out of the Python module at export time. Logic can be
 * reviewed side by side; numbers cannot drift apart silently.
 *
 * It exists because the scan is the one capability that takes free parameters
 * and so cannot be precomputed, and degrading it to a snapped grid would have
 * gutted the feature. Everything else in the static build is a file.
 */
import circle from '@turf/circle'
import intersect from '@turf/intersect'
import difference from '@turf/difference'
import union from '@turf/union'
import area from '@turf/area'
import booleanPointInPolygon from '@turf/boolean-point-in-polygon'
import distance from '@turf/distance'
import buffer from '@turf/buffer'
import { featureCollection, feature, point } from '@turf/helpers'

let CACHE = null

async function load() {
  if (CACHE) return CACHE
  const [constants, constraints, boreholes, grades] = await Promise.all([
    fetch('/api/v1/exploration/constants.json').then((r) => r.json()),
    fetch('/api/v1/exploration/constraints.json').then((r) => r.json()),
    fetch('/api/v1/exploration/borehole-index.json').then((r) => r.json()),
    fetch('/api/v1/grades-index.json').then((r) => r.json()),
  ])
  CACHE = {
    K: constants,
    constraints: constraints.map((c) => ({ ...c, f: feature(c.geometry) })),
    boreholes,
    grades,
  }
  return CACHE
}

const ha = (g) => (g ? area(g) / 10000 : 0)

/** Keep only polygonal parts, mirroring ST_CollectionExtract(..., 3). */
function polysOnly(g) {
  if (!g) return null
  const t = g.geometry ? g.geometry.type : g.type
  return t === 'Polygon' || t === 'MultiPolygon' ? g : null
}

function safeUnion(feats) {
  const ok = feats.filter(Boolean)
  if (!ok.length) return null
  if (ok.length === 1) return ok[0]
  let acc = ok[0]
  for (let i = 1; i < ok.length; i += 1) {
    try {
      const u = union(featureCollection([acc, ok[i]]))
      if (u) acc = u
    } catch { /* a bad ring must not take out the whole scan */ }
  }
  return acc
}

function confidence(K, spacing, nCoal) {
  if (nCoal < K.MIN_BOREHOLES || spacing == null) {
    return ['Reconnaissance', 'too few boreholes to categorise']
  }
  const note = `boreholes average ${Math.round(spacing)} m apart`
  if (spacing <= K.SPACING_PROVED_M) return ['Proved', note]
  if (spacing <= K.SPACING_INDICATED_M) return ['Indicated', note]
  if (spacing <= K.SPACING_INFERRED_M) return ['Inferred', note]
  return ['Reconnaissance', `${note} - too sparse`]
}

export async function scanLocation(lon, lat, radiusM) {
  const { K, constraints, boreholes, grades } = await load()
  const poly = circle([lon, lat], radiusM / 1000, { steps: 96, units: 'kilometers' })
  const grossHa = ha(poly)

  // ---- constraints ---------------------------------------------------
  const constraintHa = {}
  const hardParts = []
  for (const c of constraints) {
    let clip = null
    try {
      // Habitation carries a standoff: you cannot mine up to a village wall.
      const target = c.kind === 'habitation' ? standoff(c.f, K) : c.f
      clip = polysOnly(intersect(featureCollection([poly, target])))
    } catch { clip = null }
    if (!clip) continue
    constraintHa[c.kind] = (constraintHa[c.kind] || 0) + ha(clip)
    if (K.HARD_LAYERS.includes(c.kind)) hardParts.push(clip)
  }

  let available = poly
  const hard = safeUnion(hardParts)
  if (hard) {
    try {
      available = polysOnly(difference(featureCollection([poly, hard]))) || null
    } catch { available = poly }
  }
  const availableHa = ha(available)

  // ---- boreholes ------------------------------------------------------
  const inside = boreholes.filter((b) =>
    booleanPointInPolygon(point([b.lon, b.lat]), poly))
  const coal = inside.filter((b) => b.mineralised && b.net_thickness_m > 0)

  let spacing = null
  if (inside.length >= 2) {
    const nn = inside.map((a, i) => {
      let best = Infinity
      inside.forEach((b, j) => {
        if (i === j) return
        const d = distance([a.lon, a.lat], [b.lon, b.lat], { units: 'meters' })
        if (d < best) best = d
      })
      return best
    })
    spacing = nn.reduce((s, x) => s + x, 0) / nn.length
  }

  const netCoal = coal.length
    ? coal.reduce((s, b) => s + b.net_thickness_m, 0) / coal.length : 0
  const depths = coal.map((b) => b.first_seam_depth_m).filter((d) => d != null)
  const meanDepth = depths.length
    ? depths.reduce((s, x) => s + x, 0) / depths.length : null
  let num = 0
  let den = 0
  coal.forEach((b) => {
    if (b.weighted_quality) { num += b.weighted_quality * b.net_thickness_m; den += b.net_thickness_m }
  })
  const wgcv = den ? num / den : null

  // Which mineral is this ground? The holes say so. Everything downstream --
  // density, recovery, the stripping threshold, which grade bands may even be
  // considered -- depends on the answer, and defaulting to coal was wrong for
  // nine of the ten minerals in the database.
  const MIN = dominantMineral(K, coal)

  // Bands must be filtered to the mineral first. Chromite is graded on Cr2O3
  // 40-52 and limestone on CaO 40-45: an unfiltered lookup lets a limestone
  // assay match a chromite band and take its price.
  const grade = wgcv
    ? grades.filter((g) => g.mineral_id === MIN.id)
      .find((g) => wgcv >= g.quality_min && wgcv <= g.quality_max) : null

  // Ground the drilling actually supports: union of influence circles around
  // every coal-bearing hole, clipped to what is legally available. Tonnage is
  // computed on this, never on the whole scanned circle.
  let resourceHa = 0
  if (coal.length && available) {
    const rKm = influenceRadiusM(K, spacing) / 1000
    const circles = coal.map((b) => circle([b.lon, b.lat], rKm, { steps: 32, units: 'kilometers' }))
    const infl = safeUnion(circles)
    if (infl) {
      try {
        const clip = polysOnly(intersect(featureCollection([available, infl])))
        resourceHa = ha(clip)
      } catch { resourceHa = 0 }
    }
  }

  const a = score({
    K, MIN, grossHa, availableHa, resourceHa, constraintHa,
    nBh: inside.length, nCoal: coal.length,
    netCoal, meanDepth, wgcv, spacing, grade,
    name: `Scan ${lat.toFixed(4)}, ${lon.toFixed(4)} r=${Math.round(radiusM)} m`,
  })

  a.scan = { lon, lat, radius_m: radiusM }
  a.scan_geojson = featureCollection([feature(poly.geometry, { kind: 'scan' })])
  a.available_geojson = available
    ? featureCollection([feature(available.geometry, { kind: 'available' })])
    : featureCollection([])
  a.blocks_touched = []
  return a
}

/**
 * Grow a habitation polygon by the standoff distance.
 *
 * This has to be a real polygon buffer. Approximating it with a bounding
 * circle would overstate the excluded area badly on any elongated village,
 * and the whole point of the standoff is that it is a specific number.
 */
function standoff(f, K) {
  try {
    return buffer(f, K.HABITATION_STANDOFF_M / 1000, { units: 'kilometers' }) || f
  } catch {
    return f
  }
}

/**
 * The mineral a scan should be scored against.
 *
 * Ties are broken on net thickness rather than hole count: two thin holes of
 * one mineral should not outvote one thick intersection of another. Falls back
 * to the module's coal defaults when nothing is mineralised, which is the same
 * thing the Python does.
 */
function dominantMineral(K, holes) {
  const fallback = {
    id: null, name: 'Coal',
    density_t_per_m3: K.COAL_DENSITY_T_PER_M3,
    recovery_opencast: K.RECOVERY_OPENCAST,
    recovery_underground: K.RECOVERY_UNDERGROUND,
    min_workable_m: K.MIN_WORKABLE_SEAM_M,
    sr_viable: K.SR_VIABLE, sr_marginal: K.SR_MARGINAL,
    quality_label: 'GCV', quality_unit: 'kcal/kg',
  }
  if (!K.MINERALS || !holes.length) return fallback
  const weight = {}
  holes.forEach((b) => {
    if (b.mineral_id == null) return
    weight[b.mineral_id] = (weight[b.mineral_id] || 0) + (b.net_thickness_m || 0)
  })
  const best = Object.entries(weight).sort((a, b) => b[1] - a[1])[0]
  if (!best) return fallback
  return K.MINERALS[best[0]] || fallback
}

function influenceRadiusM(K, spacing) {
  if (!spacing) return K.INFLUENCE_DEFAULT_M
  return Math.max(K.INFLUENCE_MIN_M,
    Math.min(K.INFLUENCE_MAX_M, spacing * K.INFLUENCE_FRACTION))
}

function score({ K, MIN, grossHa, availableHa, resourceHa, constraintHa, nBh, nCoal,
  netCoal, meanDepth, wgcv, spacing, grade, name }) {
  const reasons = []
  // Mineral constants win over the coal-shaped module defaults wherever both
  // exist. These are the numbers that make an iron ore answer an iron ore
  // answer rather than a coal answer wearing its name.
  const density = MIN.density_t_per_m3
  const minWorkable = MIN.min_workable_m
  const srViable = MIN.sr_viable == null ? K.SR_VIABLE : MIN.sr_viable
  const srMarginal = MIN.sr_marginal == null ? K.SR_MARGINAL : MIN.sr_marginal
  const qUnit = MIN.quality_unit || 'kcal/kg'
  const qLabel = MIN.quality_label || 'GCV'
  const oreWord = MIN.id == null || MIN.name === 'Coal' ? 'coal' : 'ore'
  const hardHa = K.HARD_LAYERS.reduce((s, k) => s + (constraintHa[k] || 0), 0)
  const forestHa = constraintHa.forest || 0
  const availablePct = grossHa ? (100 * availableHa) / grossHa : 0

  const [conf, confNote] = confidence(K, spacing, nCoal)

  const tonnageHa = Math.min(
    resourceHa === undefined || resourceHa === null ? availableHa : resourceHa,
    availableHa)
  let insitu = 0
  if (netCoal && tonnageHa > 0) {
    insitu = tonnageHa * 10000 * netCoal * density
  }

  let method = 'Undetermined'
  let sr = null
  if (meanDepth == null || !netCoal) {
    method = 'Undetermined'
  } else if (meanDepth <= K.DEPTH_OPENCAST_M) {
    method = 'Opencast'
    sr = meanDepth / (netCoal * density)
  } else if (meanDepth <= K.DEPTH_UNDERGROUND_M) {
    method = 'Underground'
  } else {
    method = 'Underground (deep)'
  }
  const recovery = method === 'Opencast' ? MIN.recovery_opencast : MIN.recovery_underground
  let recoverable = insitu * recovery
  let grossValue = grade ? recoverable * grade.basic_price : null

  let verdict
  if (nCoal < K.MIN_BOREHOLES) {
    verdict = 'Insufficient data'
    reasons.push(`only ${nCoal} ${oreWord}-bearing borehole(s) in this ground - drill before estimating anything`)
  } else if (!netCoal || netCoal < minWorkable) {
    verdict = 'Unprospective'
    reasons.push(`aggregate workable thickness is ${netCoal.toFixed(2)} m, below the ${minWorkable} m screening floor for ${MIN.name.toLowerCase()}`)
  } else if (availablePct < 25) {
    verdict = 'Constrained'
    reasons.push(`only ${availablePct.toFixed(0)}% of the block is legally available (${hardHa.toFixed(1)} ha excluded outright)`)
  } else if (method === 'Opencast' && sr != null) {
    if (sr <= srViable) {
      verdict = 'Prime'
      reasons.push(`opencast at ${meanDepth.toFixed(0)} m with a stripping ratio of ${sr.toFixed(1)} cum/tonne against a ${srViable} threshold for ${MIN.name.toLowerCase()} - comfortably economic`)
    } else if (sr <= srMarginal) {
      verdict = 'Viable'
      reasons.push(`opencast, stripping ratio ${sr.toFixed(1)} cum/tonne against a ${srViable} threshold for ${MIN.name.toLowerCase()} - workable but sensitive to price`)
    } else {
      verdict = 'Marginal'
      reasons.push(`stripping ratio ${sr.toFixed(1)} cum/tonne exceeds the ${srMarginal} cum/tonne threshold for ${MIN.name.toLowerCase()} - uneconomic opencast`)
    }
  } else if (method === 'Underground') {
    verdict = netCoal >= 4.0 ? 'Viable' : 'Marginal'
    reasons.push(`underground at ${meanDepth.toFixed(0)} m with ${netCoal.toFixed(1)} m of workable thickness`)
  } else if (method === 'Underground (deep)') {
    verdict = 'Marginal'
    reasons.push(`mineralisation at ${meanDepth.toFixed(0)} m - deep-mine capital and ventilation cost dominate`)
  } else {
    verdict = 'Insufficient data'
    reasons.push('depth to seam not established')
  }

  if (['Inferred', 'Reconnaissance'].includes(conf)
      && !['Insufficient data', 'Unprospective'].includes(verdict)) {
    reasons.push(`resource confidence is ${conf} (${confNote}) - tonnage is indicative until infill drilling`)
  }
  if ((constraintHa.lease || 0) > 0.01) reasons.push(`${constraintHa.lease.toFixed(1)} ha already sits inside a granted mining lease and is not available`)
  if ((constraintHa.eco_sensitive || 0) > 0.01) reasons.push(`${constraintHa.eco_sensitive.toFixed(1)} ha falls in an eco-sensitive zone - excluded, not merely conditional`)
  if ((constraintHa.habitation || 0) > 0.01) reasons.push(`${constraintHa.habitation.toFixed(1)} ha overlies habitation - resettlement, not a clearance`)
  if ((constraintHa.water_body || 0) > 0.01) reasons.push(`${constraintHa.water_body.toFixed(1)} ha is water body or stream reserve`)
  if (forestHa > 0.01) reasons.push(`${forestHa.toFixed(1)} ha is forest land - workable only with a Stage-II diversion under the Forest (Conservation) Act, which is a multi-year path`)
  if (tonnageHa < availableHa * 0.98
      && !['Insufficient data', 'Unprospective'].includes(verdict)) {
    reasons.push(`tonnage is computed on ${tonnageHa.toFixed(0)} ha that the drilling actually supports, not the full ${availableHa.toFixed(0)} ha available - each hole is credited a ${Math.round(influenceRadiusM(K, spacing))} m radius of influence`)
  }
  if (wgcv && grade) reasons.push(`thickness-weighted ${qLabel} ${Math.round(wgcv)} ${qUnit} puts it in grade ${grade.code}`)

  if (verdict === 'Insufficient data') { insitu = null; recoverable = null; grossValue = null }

  const round = (v, n) => (v == null ? null : Number(v.toFixed(n)))
  return {
    name,
    verdict,
    reasons,
    resource: {
      confidence: conf,
      boreholes: nBh,
      mineralised_boreholes: nCoal,
      mean_spacing_m: spacing ? Math.round(spacing) : null,
      net_thickness_m: round(netCoal, 2) || 0,
      mean_depth_m: round(meanDepth, 1),
      weighted_quality: wgcv ? Math.round(wgcv) : null,
      grade: grade ? grade.code : null,
      resource_area_ha: round(tonnageHa, 2),
      influence_radius_m: Math.round(influenceRadiusM(K, spacing)),
      insitu_mt: insitu == null ? null : round(insitu / 1e6, 3),
      recoverable_mt: recoverable == null ? null : round(recoverable / 1e6, 3),
      recovery_factor: recovery,
      density_assumed: density,
      mineral: MIN.name,
      quality_label: qLabel,
      quality_unit: qUnit,
    },
    method: { method, stripping_ratio: round(sr, 2), sr_threshold_viable: srViable },
    land: {
      gross_ha: round(grossHa, 2),
      available_ha: round(availableHa, 2),
      available_pct: round(availablePct, 1),
      hard_excluded_ha: round(hardHa, 2),
      forest_conditional_ha: round(forestHa, 2),
      constraints: Object.fromEntries(
        Object.entries(constraintHa).filter(([, v]) => v > 0.001)
          .map(([k, v]) => [k, round(v, 2)])),
    },
    value: {
      basic_price_per_t: grade ? grade.basic_price : null,
      indicative_gross_value_cr: grossValue == null ? null : round(grossValue / 1e7, 1),
    },
  }
}
