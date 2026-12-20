import type {
  StationEdge,
  StationLayoutResponse,
  StationNode,
  StationPlatform,
  TransferRoute,
} from '../types';
import { getStationGeo } from './stationsGeo';

export interface StationGeoLayoutSpec {
  stationCode: string;
  stationName: string;
  city: string;
  defaultTransferMinutes: number;
  platforms: string[];
  fobLabel: string;
  accessibleLabel: string;
  trackBearingDeg: number; // Direction tracks run (0 = N-S, 90 = E-W)
  platformHalfLenM: number;
  platformPitchM: number;
  fobOffsetAlongM: number;
  liftOffsetAlongM: number;
  liftWaitSec: number;
  stairsPenaltySec: number;
  nodes: StationNode[];
  edges: StationEdge[];
}

function hashCode(value: string): number {
  let hash = 2166136261;
  for (let i = 0; i < value.length; i += 1) {
    hash ^= value.charCodeAt(i);
    hash = Math.imul(hash, 16777619);
  }
  return hash >>> 0;
}

/** Convert station-local (alongTrackM, acrossTrackM) to WGS84 [lat, lng]. */
export function stationOffsetToLatLng(
  centerLat: number,
  centerLng: number,
  bearingDeg: number,
  alongTrackM: number,
  acrossTrackM: number
): [number, number] {
  const rad = (bearingDeg * Math.PI) / 180;
  // Bearing direction unit vector (north, east) = (cos θ, sin θ)
  // Perpendicular rightward (across tracks) = (-sin θ, cos θ)
  const northM = alongTrackM * Math.cos(rad) - acrossTrackM * Math.sin(rad);
  const eastM = alongTrackM * Math.sin(rad) + acrossTrackM * Math.cos(rad);

  const dLat = northM / 111_132;
  const dLng =
    eastM / (111_320 * Math.max(0.2, Math.cos((centerLat * Math.PI) / 180)));
  return [centerLat + dLat, centerLng + dLng];
}

function buildMetricStationGraph(cfg: {
  stationCode: string;
  stationName: string;
  city: string;
  defaultTransferMinutes: number;
  platforms: string[];
  fobLabel: string;
  accessibleLabel: string;
  trackBearingDeg: number;
  platformHalfLenM: number;
  platformPitchM: number;
  fobOffsetAlongM: number;
  liftOffsetAlongM: number;
  liftWaitSec: number;
  stairsPenaltySec: number;
}): StationGeoLayoutSpec {
  const {
    stationCode,
    stationName,
    city,
    defaultTransferMinutes,
    platforms,
    fobLabel,
    accessibleLabel,
    trackBearingDeg,
    platformHalfLenM,
    platformPitchM,
    fobOffsetAlongM,
    liftOffsetAlongM,
    liftWaitSec,
    stairsPenaltySec,
  } = cfg;

  const nodes: StationNode[] = [];
  const edges: StationEdge[] = [];

  const centerOffsetAcross = ((platforms.length - 1) * platformPitchM) / 2;

  nodes.push({
    nodeId: 'FOB-MAIN',
    kind: 'FOB',
    label: fobLabel,
    accessible: false,
    coordinates: { x: fobOffsetAlongM, y: centerOffsetAcross },
  });
  nodes.push({
    nodeId: 'CONCOURSE-ACCESSIBLE',
    kind: 'SUBWAY',
    label: accessibleLabel,
    accessible: true,
    coordinates: { x: liftOffsetAlongM, y: centerOffsetAcross },
  });

  // Compute metric distances between nodes cleanly from actual physical layout geometry
  platforms.forEach((pf, idx) => {
    const acrossY = idx * platformPitchM;
    const pfStartX = Math.round(fobOffsetAlongM * 0.35 + (idx % 2 === 0 ? -12 : 14));
    const pfNodeId = `PF-${pf}`;
    const liftNodeId = `LIFT-PF${pf}`;

    nodes.push({
      nodeId: pfNodeId,
      kind: 'PLATFORM',
      label: `Platform ${pf}`,
      platformNumber: pf,
      accessible: true,
      coordinates: { x: pfStartX, y: acrossY },
    });
    nodes.push({
      nodeId: liftNodeId,
      kind: 'LIFT',
      label: `PF ${pf} Lift / Ramp`,
      platformNumber: pf,
      accessible: true,
      coordinates: { x: liftOffsetAlongM, y: acrossY },
    });

    // Edge: Platform arrival apron -> FOB Stairs -> FOB-MAIN
    const walkToFobAppr = Math.abs(fobOffsetAlongM - pfStartX);
    const stairRiseM = 12; // vertical climb distance equivalent
    const fobCrossHalf = Math.abs(acrossY - centerOffsetAcross) * 0.55;
    const fobEdgeDist = Math.max(
      18,
      Math.round(walkToFobAppr + stairRiseM + fobCrossHalf)
    );
    edges.push({
      fromNode: pfNodeId,
      toNode: 'FOB-MAIN',
      distanceMeters: fobEdgeDist,
      stepFree: false,
      instruction: `Walk ${Math.round(walkToFobAppr)}m & climb stairs on PF ${pf} to ${fobLabel}`,
    });

    // Edge: Platform arrival apron -> Lift / Ramp core (along platform)
    const walkToLiftM = Math.max(14, Math.round(Math.abs(liftOffsetAlongM - pfStartX)));
    edges.push({
      fromNode: pfNodeId,
      toNode: liftNodeId,
      distanceMeters: walkToLiftM,
      stepFree: true,
      hasLift: true,
      instruction: `Walk ${walkToLiftM}m along PF ${pf} to accessible elevator / ramp`,
    });

    // Edge: Lift / Ramp core -> Step-free Subway / Skywalk centerline
    const concourseSpanM = Math.max(
      12,
      Math.round(Math.abs(acrossY - centerOffsetAcross) * 0.85 + 10)
    );
    edges.push({
      fromNode: liftNodeId,
      toNode: 'CONCOURSE-ACCESSIBLE',
      distanceMeters: concourseSpanM,
      stepFree: true,
      hasLift: true,
      instruction: `Take PF ${pf} lift/ramp (${concourseSpanM}m) via ${accessibleLabel}`,
    });
  });

  // Adjacent island apron shortcuts only for consecutive island tracks (e.g. PF 2-3, PF 4-5)
  for (let i = 0; i < platforms.length - 1; i += 1) {
    const pA = platforms[i];
    const pB = platforms[i + 1];
    const nA = Number(pA);
    const nB = Number(pB);
    if (
      pA &&
      pB &&
      !Number.isNaN(nA) &&
      !Number.isNaN(nB) &&
      nB - nA === 1 &&
      nA % 2 === 0
    ) {
      edges.push({
        fromNode: `PF-${pA}`,
        toNode: `PF-${pB}`,
        distanceMeters: Math.round(platformPitchM + 6),
        stepFree: true,
        instruction: `Cross shared island apron directly from PF ${pA} to PF ${pB}`,
      });
    }
  }

  return {
    stationCode,
    stationName,
    city,
    defaultTransferMinutes,
    platforms,
    fobLabel,
    accessibleLabel,
    trackBearingDeg,
    platformHalfLenM,
    platformPitchM,
    fobOffsetAlongM,
    liftOffsetAlongM,
    liftWaitSec,
    stairsPenaltySec,
    nodes,
    edges,
  };
}

export const STATION_SPECS: Record<string, StationGeoLayoutSpec> = {
  BZA: buildMetricStationGraph({
    stationCode: 'BZA',
    stationName: 'Vijayawada Junction',
    city: 'Vijayawada',
    defaultTransferMinutes: 8,
    platforms: ['1', '4', '6', '10'],
    fobLabel: 'CENTRAL FOB',
    accessibleLabel: 'SOUTH SUBWAY · LIFTS',
    trackBearingDeg: 325,
    platformHalfLenM: 155,
    platformPitchM: 22.0,
    fobOffsetAlongM: -42,
    liftOffsetAlongM: 58,
    liftWaitSec: 36,
    stairsPenaltySec: 18,
  }),
  SC: buildMetricStationGraph({
    stationCode: 'SC',
    stationName: 'Secunderabad Junction',
    city: 'Secunderabad',
    defaultTransferMinutes: 9,
    platforms: ['1', '2', '4', '8', '10'],
    fobLabel: 'EAST FOB',
    accessibleLabel: 'SKYWALK · LIFTS',
    trackBearingDeg: 86,
    platformHalfLenM: 165,
    platformPitchM: 18.0,
    fobOffsetAlongM: 54,
    liftOffsetAlongM: -48,
    liftWaitSec: 40,
    stairsPenaltySec: 20,
  }),
  BPL: buildMetricStationGraph({
    stationCode: 'BPL',
    stationName: 'Bhopal Junction',
    city: 'Bhopal',
    defaultTransferMinutes: 7,
    platforms: ['1', '2', '3', '4', '5', '6'],
    fobLabel: 'CENTRAL FOB',
    accessibleLabel: 'PF-1 SUBWAY · LIFTS',
    trackBearingDeg: 14,
    platformHalfLenM: 142,
    platformPitchM: 17.5,
    fobOffsetAlongM: -46,
    liftOffsetAlongM: 74,
    liftWaitSec: 32,
    stairsPenaltySec: 16,
  }),
  HYB: buildMetricStationGraph({
    stationCode: 'HYB',
    stationName: 'Hyderabad Deccan',
    city: 'Hyderabad',
    defaultTransferMinutes: 6,
    platforms: ['1', '2', '3', '4', '5', '6'],
    fobLabel: 'NORTH FOB',
    accessibleLabel: 'CONCOURSE RAMP · LIFTS',
    trackBearingDeg: 95,
    platformHalfLenM: 120,
    platformPitchM: 13.0,
    fobOffsetAlongM: 32,
    liftOffsetAlongM: -26,
    liftWaitSec: 24,
    stairsPenaltySec: 14,
  }),
  KOTA: buildMetricStationGraph({
    stationCode: 'KOTA',
    stationName: 'Kota Junction',
    city: 'Kota',
    defaultTransferMinutes: 6,
    platforms: ['1', '1A', '2', '3', '4'],
    fobLabel: 'CENTRAL FOB',
    accessibleLabel: 'SOUTH RAMP · LIFTS',
    trackBearingDeg: 28,
    platformHalfLenM: 128,
    platformPitchM: 11.4,
    fobOffsetAlongM: -20,
    liftOffsetAlongM: 34,
    liftWaitSec: 20,
    stairsPenaltySec: 12,
  }),
  NDLS: buildMetricStationGraph({
    stationCode: 'NDLS',
    stationName: 'New Delhi Junction',
    city: 'New Delhi',
    defaultTransferMinutes: 13,
    platforms: ['1', '3', '5', '8', '12', '16'],
    fobLabel: 'AJMERI GATE FOB',
    accessibleLabel: 'PAHARGANJ SKYWALK · LIFTS',
    trackBearingDeg: 4,
    platformHalfLenM: 182,
    platformPitchM: 21.0,
    fobOffsetAlongM: -68,
    liftOffsetAlongM: 86,
    liftWaitSec: 48,
    stairsPenaltySec: 24,
  }),
  VSKP: buildMetricStationGraph({
    stationCode: 'VSKP',
    stationName: 'Visakhapatnam Junction',
    city: 'Visakhapatnam',
    defaultTransferMinutes: 8,
    platforms: ['1', '2', '4', '6', '8'],
    fobLabel: 'CENTRAL FOB',
    accessibleLabel: 'NORTH SUBWAY · LIFTS',
    trackBearingDeg: 48,
    platformHalfLenM: 148,
    platformPitchM: 15.2,
    fobOffsetAlongM: -34,
    liftOffsetAlongM: 56,
    liftWaitSec: 34,
    stairsPenaltySec: 17,
  }),
  MAS: buildMetricStationGraph({
    stationCode: 'MAS',
    stationName: 'MGR Chennai Central',
    city: 'Chennai',
    defaultTransferMinutes: 11,
    platforms: ['1', '3', '5', '7', '9', '11'],
    fobLabel: 'WEST FOB',
    accessibleLabel: 'HEAD-END CONCOURSE · LIFTS',
    trackBearingDeg: 175,
    platformHalfLenM: 168,
    platformPitchM: 16.4,
    fobOffsetAlongM: 46,
    liftOffsetAlongM: -88,
    liftWaitSec: 30,
    stairsPenaltySec: 15,
  }),
};

export const SUPPORTED_STATION_CODES = Object.keys(STATION_SPECS);

export function buildFallbackStationLayout(rawCode: string): StationGeoLayoutSpec {
  const geo = getStationGeo(rawCode);
  const h = hashCode(geo.code);
  const pitch = 11.5 + (h % 7);
  const bearing = (h % 18) * 10;
  const fobAlong = -24 - (h % 36);
  const liftAlong = 28 + ((h >>> 4) % 44);
  const numPlatforms = 4 + (h % 3);
  const platforms = Array.from({ length: numPlatforms }, (_, i) => String(i + 1));

  return buildMetricStationGraph({
    stationCode: geo.code,
    stationName: geo.name,
    city: geo.city,
    defaultTransferMinutes: 6 + (h % 5),
    platforms,
    fobLabel: `${geo.code} MAIN FOB`,
    accessibleLabel: 'STEP-FREE SUBWAY · LIFTS',
    trackBearingDeg: bearing,
    platformHalfLenM: 124 + (h % 40),
    platformPitchM: pitch,
    fobOffsetAlongM: fobAlong,
    liftOffsetAlongM: liftAlong,
    liftWaitSec: 22 + (h % 18),
    stairsPenaltySec: 13 + (h % 8),
  });
}

export function getLocalStationSpec(rawCode: string): StationGeoLayoutSpec {
  const code = rawCode.trim().toUpperCase();
  return STATION_SPECS[code] ?? buildFallbackStationLayout(code);
}

/** Resolve any local or backend nodeId onto a WGS84 [lat, lng] point inside the station yard. */
export function resolveStationNodeLatLng(
  spec: StationGeoLayoutSpec,
  nodeId: string
): [number, number] {
  const geo = getStationGeo(spec.stationCode);
  const direct = spec.nodes.find((n) => n.nodeId === nodeId);
  if (direct?.coordinates) {
    return stationOffsetToLatLng(
      geo.lat,
      geo.lng,
      spec.trackBearingDeg,
      direct.coordinates.x,
      direct.coordinates.y
    );
  }

  const centerAcross = ((spec.platforms.length - 1) * spec.platformPitchM) / 2;
  const upper = nodeId.toUpperCase();
  if (upper.includes('FOB')) {
    return stationOffsetToLatLng(
      geo.lat,
      geo.lng,
      spec.trackBearingDeg,
      spec.fobOffsetAlongM,
      centerAcross
    );
  }
  if (upper.includes('SUBWAY') || upper.includes('SKY') || upper.includes('CONCOURSE')) {
    return stationOffsetToLatLng(
      geo.lat,
      geo.lng,
      spec.trackBearingDeg,
      spec.liftOffsetAlongM,
      centerAcross
    );
  }
  if (upper.startsWith('LIFT-PF') || upper.startsWith('ESC-PF')) {
    const pfStr = upper.replace('LIFT-PF', '').replace('ESC-PF', '');
    const pfIdx = Math.max(0, spec.platforms.indexOf(pfStr));
    return stationOffsetToLatLng(
      geo.lat,
      geo.lng,
      spec.trackBearingDeg,
      spec.liftOffsetAlongM,
      pfIdx * spec.platformPitchM
    );
  }
  if (upper.startsWith('PF-')) {
    const pfStr = upper.replace('PF-', '');
    const pfIdx = Math.max(0, spec.platforms.indexOf(pfStr));
    return stationOffsetToLatLng(
      geo.lat,
      geo.lng,
      spec.trackBearingDeg,
      0,
      pfIdx * spec.platformPitchM
    );
  }

  return [geo.lat, geo.lng];
}

export function solveLocalStationTransfer(
  rawCode: string,
  fromPlatform: string,
  toPlatform: string,
  stepFree: boolean
): StationLayoutResponse {
  const spec = getLocalStationSpec(rawCode);
  const paceMps = stepFree ? 0.9 : 1.1;

  const fromId = `PF-${fromPlatform}`;
  const toId = `PF-${toPlatform}`;

  const adj = new Map<
    string,
    { to: string; dist: number; instr: string; edge: StationEdge }[]
  >();
  for (const edge of spec.edges) {
    if (stepFree && !edge.stepFree) continue;
    if (!adj.has(edge.fromNode)) adj.set(edge.fromNode, []);
    if (!adj.has(edge.toNode)) adj.set(edge.toNode, []);

    adj.get(edge.fromNode)!.push({
      to: edge.toNode,
      dist: edge.distanceMeters,
      instr: edge.instruction,
      edge,
    });
    const reverseInstr = edge.toNode.startsWith('PF-')
      ? `Cross apron to Platform ${edge.toNode.replace('PF-', '')}`
      : edge.fromNode.startsWith('PF-')
        ? `Descend to Platform ${edge.fromNode.replace('PF-', '')}`
        : `Proceed via ${edge.fromNode}`;
    adj.get(edge.toNode)!.push({
      to: edge.fromNode,
      dist: edge.distanceMeters,
      instr: reverseInstr,
      edge,
    });
  }

  let pathNodes: string[] = [fromId];
  let instructions: string[] = [`Board directly on Platform ${fromPlatform} — no transfer needed.`];
  let totalDist = 0;

  if (fromId !== toId) {
    const dist = new Map<string, number>();
    const prev = new Map<string, { node: string; instr: string; dist: number }>();
    const visited = new Set<string>();
    dist.set(fromId, 0);

    const queue: string[] = [fromId];
    while (queue.length > 0) {
      queue.sort((a, b) => (dist.get(a) ?? Infinity) - (dist.get(b) ?? Infinity));
      const curr = queue.shift()!;
      if (visited.has(curr)) continue;
      visited.add(curr);
      if (curr === toId) break;

      const neighbors = adj.get(curr) ?? [];
      for (const n of neighbors) {
        const alt = (dist.get(curr) ?? Infinity) + n.dist;
        if (alt < (dist.get(n.to) ?? Infinity)) {
          dist.set(n.to, alt);
          prev.set(n.to, { node: curr, instr: n.instr, dist: n.dist });
          queue.push(n.to);
        }
      }
    }

    if (prev.has(toId)) {
      const revNodes: string[] = [];
      const revInstr: string[] = [];
      let trace: string | undefined = toId;
      while (trace) {
        revNodes.push(trace);
        const step = prev.get(trace);
        if (!step) break;
        revInstr.push(step.instr);
        totalDist += step.dist;
        trace = step.node;
      }
      pathNodes = revNodes.reverse();
      instructions = revInstr.reverse();
    } else {
      const idx1 = Math.max(0, spec.platforms.indexOf(fromPlatform));
      const idx2 = Math.max(0, spec.platforms.indexOf(toPlatform));
      const span = Math.max(1, Math.abs(idx2 - idx1)) * spec.platformPitchM;
      totalDist = Math.round(span + (stepFree ? 58 : 42));
      pathNodes = stepFree
        ? [
            fromId,
            `LIFT-PF${fromPlatform}`,
            'CONCOURSE-ACCESSIBLE',
            `LIFT-PF${toPlatform}`,
            toId,
          ]
        : [fromId, 'FOB-MAIN', toId];
      instructions = stepFree
        ? [
            `Walk along PF ${fromPlatform} to accessible elevator`,
            `Use ${spec.accessibleLabel} across ${Math.round(span)}m`,
            `Exit elevator onto Platform ${toPlatform}`,
          ]
        : [
            `Climb stairs from PF ${fromPlatform} to ${spec.fobLabel}`,
            `Walk across ${spec.fobLabel} (${Math.round(span)}m)`,
            `Descend stairs to Platform ${toPlatform}`,
          ];
    }
  }

  const verticalWait =
    totalDist > 0 ? (stepFree ? spec.liftWaitSec : spec.stairsPenaltySec) : 0;
  const walkSeconds = Math.round(totalDist / paceMps) + verticalWait;

  const platforms: StationPlatform[] = spec.platforms.map((p) => ({
    platformNumber: p,
    accessible: true,
    amenities: ['FOB', 'SEATING', 'LIFT'],
  }));

  const route: TransferRoute = {
    stationCode: spec.stationCode,
    fromNode: fromId,
    toNode: toId,
    pathNodes,
    distanceMeters: totalDist,
    estimatedWalkSeconds: walkSeconds,
    estimatedWalkMinutes: Number((walkSeconds / 60).toFixed(1)),
    paceMps,
    stepFree,
    facilitiesUsed: stepFree ? [spec.accessibleLabel] : [spec.fobLabel],
    instructions,
  };

  return {
    layout: {
      stationCode: spec.stationCode,
      stationName: spec.stationName,
      city: spec.city,
      defaultTransferMinutes: spec.defaultTransferMinutes,
      platforms,
      nodes: spec.nodes,
      edges: spec.edges,
    },
    source: STATION_SPECS[spec.stationCode]
      ? 'LOCAL_METRIC_STATION_DATASET'
      : 'FALLBACK_GENERATOR',
    recommendedTransfer: route,
  };
}
