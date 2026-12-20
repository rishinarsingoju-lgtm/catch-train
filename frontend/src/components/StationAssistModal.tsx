import React, { useEffect, useMemo, useRef, useState } from 'react';
import L from 'leaflet';
import 'leaflet/dist/leaflet.css';
import { getStationLayout } from '../api';
import {
  SUPPORTED_STATION_CODES,
  getLocalStationSpec,
  resolveStationNodeLatLng,
  solveLocalStationTransfer,
  stationOffsetToLatLng,
} from '../data/stationLayouts';
import { getStationGeo } from '../data/stationsGeo';
import type { Translations } from '../i18n';
import type { StationLayoutResponse } from '../types';

interface StationAssistModalProps {
  t: Translations;
  open: boolean;
  initialStationCode: string;
  onClose: () => void;
}

const OSM_TILE_URL = 'https://tile.openstreetmap.org/{z}/{x}/{y}.png';

export const StationAssistModal: React.FC<StationAssistModalProps> = ({
  t,
  open,
  initialStationCode,
  onClose,
}) => {
  const normalizedInitial = (initialStationCode || 'BZA').trim().toUpperCase();
  const [stationCode, setStationCode] = useState<string>(normalizedInitial);
  const [fromPlatform, setFromPlatform] = useState('1');
  const [toPlatform, setToPlatform] = useState('4');
  const [stepFree, setStepFree] = useState(true);
  const [data, setData] = useState<StationLayoutResponse | null>(null);
  const [loading, setLoading] = useState(false);

  // Live walk simulation state
  const [isWalking, setIsWalking] = useState(false);
  const [walkProgress, setWalkProgress] = useState(0); // 0 -> 1

  // Leaflet refs
  const mapContainerRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<L.Map | null>(null);
  const staticLayerRef = useRef<L.LayerGroup | null>(null);
  const walkerMarkerRef = useRef<L.Marker | null>(null);
  const [tilesOffline, setTilesOffline] = useState<boolean>(
    typeof navigator !== 'undefined' ? !navigator.onLine : false
  );

  // Sync to active journey's interchange station when opened
  useEffect(() => {
    if (!open) {
      setIsWalking(false);
      setWalkProgress(0);
      return;
    }
    const code = (initialStationCode || 'BZA').trim().toUpperCase();
    setStationCode(code);
  }, [open, initialStationCode]);

  // Reset From/To platforms cleanly when station changes
  useEffect(() => {
    const spec = getLocalStationSpec(stationCode);
    const pfs = spec.platforms;
    const first = pfs[0] ?? '1';
    const target = pfs.includes('4')
      ? '4'
      : pfs[Math.min(pfs.length - 1, 2)] ?? pfs[pfs.length - 1] ?? '2';
    setFromPlatform(first);
    setToPlatform(target === first ? (pfs[1] ?? '2') : target);
    setIsWalking(false);
    setWalkProgress(0);
  }, [stationCode]);

  // Stop walk animation whenever route parameters change
  useEffect(() => {
    setIsWalking(false);
    setWalkProgress(0);
  }, [fromPlatform, toPlatform, stepFree]);

  // Fetch API for backend-supported stations (BZA/SC) while using local metric geometry
  useEffect(() => {
    if (!open) return;
    let active = true;
    const localResult = solveLocalStationTransfer(
      stationCode,
      fromPlatform,
      toPlatform,
      stepFree
    );
    setData(localResult);

    if (stationCode === 'BZA' || stationCode === 'SC') {
      setLoading(true);
      getStationLayout(stationCode, fromPlatform, toPlatform, stepFree)
        .then((res) => {
          if (active && res?.layout?.stationCode === stationCode) {
            setData(res);
          }
        })
        .catch(() => {
          // Retain clean local metric dataset when offline or unreachable
        })
        .finally(() => {
          if (active) setLoading(false);
        });
    } else {
      setLoading(false);
    }

    return () => {
      active = false;
    };
  }, [open, stationCode, fromPlatform, toPlatform, stepFree]);

  const stationChoices = useMemo(() => {
    const list = [...SUPPORTED_STATION_CODES];
    if (normalizedInitial && !list.includes(normalizedInitial)) {
      list.unshift(normalizedInitial);
    }
    return list;
  }, [normalizedInitial]);

  const spec = useMemo(() => getLocalStationSpec(stationCode), [stationCode]);
  const geo = useMemo(() => getStationGeo(spec.stationCode), [spec.stationCode]);

  const platforms = useMemo(
    () =>
      data?.layout.platforms ??
      spec.platforms.map((p) => ({
        platformNumber: p,
        accessible: true,
        amenities: ['FOB', 'LIFT'],
      })),
    [data, spec.platforms]
  );

  const route = data?.recommendedTransfer;

  // Build exact LatLng polyline points for the active route
  const routeLatLngs = useMemo<[number, number][]>(() => {
    if (!route || route.pathNodes.length === 0) {
      return [resolveStationNodeLatLng(spec, `PF-${fromPlatform}`)];
    }
    return route.pathNodes.map((nodeId) => resolveStationNodeLatLng(spec, nodeId));
  }, [route, spec, fromPlatform]);

  // Smooth rAF walk simulation along routeLatLngs
  useEffect(() => {
    if (!isWalking || routeLatLngs.length < 2) return;

    const totalDurationMs = 8000;
    const startProgress = walkProgress >= 1 ? 0 : walkProgress;
    let startTime: number | null = null;
    let frameId = 0;

    const tick = (now: number) => {
      if (startTime === null) startTime = now;
      const elapsed = now - startTime;
      const next = Math.min(1, startProgress + elapsed / totalDurationMs);
      setWalkProgress(next);
      if (next < 1) {
        frameId = window.requestAnimationFrame(tick);
      } else {
        setIsWalking(false);
      }
    };

    frameId = window.requestAnimationFrame(tick);
    return () => window.cancelAnimationFrame(frameId);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isWalking, routeLatLngs]);

  // Compute current walker [lat, lng] & active instruction index from walkProgress
  const { walkerPos, activeStepIdx } = useMemo<{
    walkerPos: [number, number];
    activeStepIdx: number;
  }>(() => {
    if (routeLatLngs.length === 0) {
      return { walkerPos: [geo.lat, geo.lng], activeStepIdx: 0 };
    }
    if (routeLatLngs.length === 1 || walkProgress <= 0) {
      return { walkerPos: routeLatLngs[0], activeStepIdx: 0 };
    }
    if (walkProgress >= 1) {
      const lastInstr = Math.max(0, (route?.instructions.length ?? 1) - 1);
      return {
        walkerPos: routeLatLngs[routeLatLngs.length - 1],
        activeStepIdx: lastInstr,
      };
    }

    const numSegs = routeLatLngs.length - 1;
    const scaled = walkProgress * numSegs;
    const segIdx = Math.min(numSegs - 1, Math.floor(scaled));
    const tSeg = scaled - segIdx;
    const a = routeLatLngs[segIdx];
    const b = routeLatLngs[segIdx + 1];
    const pos: [number, number] = [
      a[0] + (b[0] - a[0]) * tSeg,
      a[1] + (b[1] - a[1]) * tSeg,
    ];

    const totalSteps = Math.max(1, route?.instructions.length ?? 1);
    const stepIdx = Math.min(
      totalSteps - 1,
      Math.floor(walkProgress * totalSteps)
    );
    return { walkerPos: pos, activeStepIdx: stepIdx };
  }, [routeLatLngs, walkProgress, geo.lat, geo.lng, route?.instructions.length]);

  // Initialize Leaflet map instance whenever modal opens
  useEffect(() => {
    if (!open || !mapContainerRef.current) return;
    if (mapRef.current) return;

    const map = L.map(mapContainerRef.current, {
      center: [geo.lat, geo.lng],
      zoom: 17,
      minZoom: 15,
      maxZoom: 19,
      zoomControl: true,
      attributionControl: true,
    });

    let errCount = 0;
    let loadedAny = false;
    const tileLayer = L.tileLayer(OSM_TILE_URL, {
      maxZoom: 19,
      attribution:
        '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>',
    });

    tileLayer.on('tileload', () => {
      loadedAny = true;
      errCount = 0;
      setTilesOffline(false);
    });
    tileLayer.on('tileerror', () => {
      errCount += 1;
      if (!loadedAny && errCount >= 3) {
        setTilesOffline(true);
      }
    });

    tileLayer.addTo(map);
    const staticLayer = L.layerGroup().addTo(map);

    mapRef.current = map;
    staticLayerRef.current = staticLayer;

    const timer = window.setTimeout(() => {
      map.invalidateSize();
    }, 100);

    return () => {
      window.clearTimeout(timer);
      map.remove();
      mapRef.current = null;
      staticLayerRef.current = null;
      walkerMarkerRef.current = null;
    };
    // Only recreate Leaflet instance when modal opens/closes
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  // Draw platforms, FOB/subway concourses, route highlight, and center tightly on station yard
  useEffect(() => {
    const map = mapRef.current;
    const layer = staticLayerRef.current;
    if (!open || !map || !layer) return;

    layer.clearLayers();
    walkerMarkerRef.current = null;

    const routeColor = stepFree ? '#236B4E' : '#9A5B13';
    const allBoundsPts: L.LatLngTuple[] = [];

    // 1. Draw physical platforms overlaid along real station bearing
    spec.platforms.forEach((pf, idx) => {
      const acrossY = idx * spec.platformPitchM;
      const startPt = stationOffsetToLatLng(
        geo.lat,
        geo.lng,
        spec.trackBearingDeg,
        -spec.platformHalfLenM,
        acrossY
      );
      const endPt = stationOffsetToLatLng(
        geo.lat,
        geo.lng,
        spec.trackBearingDeg,
        spec.platformHalfLenM,
        acrossY
      );
      allBoundsPts.push(startPt, endPt);

      const isOrigin = pf === fromPlatform;
      const isTarget = pf === toPlatform;
      const lineColor = isTarget ? '#236B4E' : isOrigin ? '#B85D3B' : '#767268';

      L.polyline([startPt, endPt], {
        color: lineColor,
        weight: isTarget || isOrigin ? 6 : 3.5,
        opacity: isTarget || isOrigin ? 0.92 : 0.5,
        lineCap: 'butt',
      }).addTo(layer);

      // Platform label placed cleanly at end of track
      L.circleMarker(startPt, {
        radius: isOrigin || isTarget ? 4.5 : 3,
        color: lineColor,
        fillColor: '#FAF9F5',
        fillOpacity: 1,
        weight: 2,
      })
        .bindTooltip(`PF ${pf}`, {
          permanent: isOrigin || isTarget,
          direction: 'left',
          offset: [-6, 0],
          className: 'ct-leaflet-stn-tip',
        })
        .addTo(layer);
    });

    // 2. Draw FOB Stairs corridor & Step-Free Subway/Skywalk crossing lines
    const maxAcross = Math.max(20, (spec.platforms.length - 1) * spec.platformPitchM);
    const fobA = stationOffsetToLatLng(
      geo.lat,
      geo.lng,
      spec.trackBearingDeg,
      spec.fobOffsetAlongM,
      -8
    );
    const fobB = stationOffsetToLatLng(
      geo.lat,
      geo.lng,
      spec.trackBearingDeg,
      spec.fobOffsetAlongM,
      maxAcross + 8
    );
    L.polyline([fobA, fobB], {
      color: stepFree ? '#767268' : '#9A5B13',
      weight: stepFree ? 4 : 6,
      dashArray: '5, 5',
      opacity: 0.78,
    })
      .bindTooltip(spec.fobLabel, { sticky: true })
      .addTo(layer);

    const accA = stationOffsetToLatLng(
      geo.lat,
      geo.lng,
      spec.trackBearingDeg,
      spec.liftOffsetAlongM,
      -8
    );
    const accB = stationOffsetToLatLng(
      geo.lat,
      geo.lng,
      spec.trackBearingDeg,
      spec.liftOffsetAlongM,
      maxAcross + 8
    );
    L.polyline([accA, accB], {
      color: stepFree ? '#236B4E' : '#767268',
      weight: stepFree ? 6 : 4,
      opacity: 0.82,
    })
      .bindTooltip(spec.accessibleLabel, { sticky: true })
      .addTo(layer);

    // 3. Highlight active Dijkstra transfer route on top
    if (routeLatLngs.length >= 2) {
      L.polyline(routeLatLngs, {
        color: '#FFFFFF',
        weight: 8,
        opacity: 0.9,
        lineJoin: 'round',
      }).addTo(layer);

      L.polyline(routeLatLngs, {
        color: routeColor,
        weight: 5,
        opacity: 0.98,
        lineJoin: 'round',
      }).addTo(layer);

      // Intermediate lift/FOB waypoints
      routeLatLngs.slice(1, -1).forEach((pt, i) => {
        const nodeLabel = route?.pathNodes[i + 1] ?? 'CONCOURSE';
        L.circleMarker(pt, {
          radius: 5,
          color: routeColor,
          fillColor: '#FFFFFF',
          fillOpacity: 1,
          weight: 2,
        })
          .bindTooltip(nodeLabel, { direction: 'top', offset: [0, -6] })
          .addTo(layer);
      });
    }

    // 4. Origin & Target Pin Markers (with non-overlapping tooltips)
    const originPt = routeLatLngs[0] ?? [geo.lat, geo.lng];
    const targetPt = routeLatLngs[routeLatLngs.length - 1] ?? [geo.lat, geo.lng];

    L.circleMarker(originPt, {
      radius: 7,
      color: '#FFFFFF',
      fillColor: '#B85D3B',
      fillOpacity: 1,
      weight: 2.5,
    })
      .bindTooltip(`ARRIVE PF ${fromPlatform}`, {
        permanent: true,
        direction: 'left',
        offset: [-10, 0],
        className: 'ct-leaflet-stn-tip',
      })
      .addTo(layer);

    L.circleMarker(targetPt, {
      radius: 7,
      color: '#FFFFFF',
      fillColor: '#236B4E',
      fillOpacity: 1,
      weight: 2.5,
    })
      .bindTooltip(`BOARD PF ${toPlatform}`, {
        permanent: true,
        direction: 'right',
        offset: [10, 0],
        className: 'ct-leaflet-train-tip',
      })
      .addTo(layer);

    // 5. Pulsing Live Walker Marker
    const walkerIcon = L.divIcon({
      className: 'ct-leaflet-train-wrapper',
      html: '<span class="ct-train-pulse-ring" style="border-color:#B85D3B"></span><span class="ct-train-pulse-core" style="background:#B85D3B"></span>',
      iconSize: [24, 24],
      iconAnchor: [12, 12],
    });
    const walker = L.marker(originPt, { icon: walkerIcon, zIndexOffset: 700 }).addTo(layer);
    walkerMarkerRef.current = walker;

    // Fit tightly around the station platforms (zoom ~17-18)
    const bounds = L.latLngBounds(allBoundsPts.length > 0 ? allBoundsPts : [[geo.lat, geo.lng]]);
    map.fitBounds(bounds, { padding: [24, 24], maxZoom: 18 });
  }, [
    open,
    spec,
    geo.lat,
    geo.lng,
    fromPlatform,
    toPlatform,
    stepFree,
    routeLatLngs,
    route?.pathNodes,
  ]);

  // Smoothly update walker marker position without resetting map layers
  useEffect(() => {
    if (walkerMarkerRef.current) {
      walkerMarkerRef.current.setLatLng(walkerPos);
    }
  }, [walkerPos]);

  if (!open) return null;

  const totalDist = route?.distanceMeters ?? 0;
  const totalMin = route?.estimatedWalkMinutes ?? 0;
  const remainingFraction = Math.max(0, 1 - walkProgress);
  const displayDist =
    walkProgress > 0 ? totalDist * remainingFraction : totalDist;
  const displayMinutes =
    walkProgress > 0 ? totalMin * remainingFraction : totalMin;

  const handleToggleWalk = () => {
    if (isWalking) {
      setIsWalking(false);
      return;
    }
    if (walkProgress >= 1) {
      setWalkProgress(0);
    }
    setIsWalking(true);
  };

  return (
    <div
      className="ct-modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label="Station Assist Indoor Map"
    >
      <div className="ct-modal-panel ct-modal-wide ct-station-modal ct-stack-md">
        <header className="ct-card-head">
          <div className="ct-stack-xs">
            <span className="ct-label-sm ct-muted">{t.station.eyebrow}</span>
            <h2 className="ct-title-lg">
              {t.station.titlePrefix} · {stationCode} ({data?.layout.stationName || spec.stationName})
            </h2>
          </div>

          <div className="ct-row-wrap">
            <select
              aria-label="Select interchange station"
              className="ct-station-select ct-mono-sm"
              value={stationCode}
              onChange={(e) => setStationCode(e.target.value)}
            >
              {stationChoices.map((code) => (
                <option key={code} value={code}>
                  {code} · {getLocalStationSpec(code).city}
                </option>
              ))}
            </select>
            <button
              type="button"
              className="ct-btn ct-btn-secondary ct-btn-sm"
              onClick={onClose}
            >
              {t.nav.close}
            </button>
          </div>
        </header>

        <div className="ct-station-pills">
          {stationChoices.map((code) => (
            <button
              key={code}
              type="button"
              className={`ct-seg-btn ${stationCode === code ? 'active' : ''}`}
              onClick={() => setStationCode(code)}
            >
              {code}
            </button>
          ))}
        </div>

        <div className="ct-form-grid-3">
          <label className="ct-field">
            <span className="ct-label">{t.station.fromPlatform}</span>
            <select
              value={fromPlatform}
              onChange={(e) => setFromPlatform(e.target.value)}
            >
              {platforms.map((p) => (
                <option key={p.platformNumber} value={p.platformNumber}>
                  PF {p.platformNumber}
                </option>
              ))}
            </select>
          </label>

          <label className="ct-field">
            <span className="ct-label">{t.station.toPlatform}</span>
            <select
              value={toPlatform}
              onChange={(e) => setToPlatform(e.target.value)}
            >
              {platforms.map((p) => (
                <option key={p.platformNumber} value={p.platformNumber}>
                  PF {p.platformNumber}
                </option>
              ))}
            </select>
          </label>

          <label className="ct-toggle-pill">
            <input
              type="checkbox"
              checked={stepFree}
              onChange={(e) => setStepFree(e.target.checked)}
            />
            <span>{t.station.stepFree}</span>
          </label>
        </div>

        {/* Zoomed-in OSM Leaflet Station Map + Live Metrics & Turn-by-Turn */}
        <div className="ct-station-grid">
          <div className="ct-card ct-stack-xs">
            <div className="ct-card-head">
              <div className="ct-row-wrap">
                <span className="ct-mono-sm ct-terracotta">
                  {stationCode} · {geo.lat.toFixed(4)}, {geo.lng.toFixed(4)}
                </span>
                <span
                  className={`ct-pill ${stepFree ? 'ct-pill-success' : 'ct-pill-warning'} ct-mono`}
                >
                  {stepFree ? 'STEP-FREE' : 'FOB STAIRS'}
                </span>
              </div>

              <button
                type="button"
                className={`ct-btn ct-btn-sm ${
                  isWalking ? 'ct-btn-secondary' : 'ct-btn-primary'
                }`}
                disabled={!route || routeLatLngs.length < 2}
                onClick={handleToggleWalk}
              >
                {isWalking
                  ? 'Pause Walk'
                  : walkProgress >= 1
                    ? 'Replay Walk'
                    : walkProgress > 0
                      ? 'Resume Walk'
                      : 'Walk Route'}
              </button>
            </div>

            <div className="ct-leaflet-frame">
              <div
                ref={mapContainerRef}
                className="ct-leaflet-canvas ct-station-leaflet"
                aria-label={`Zoomed OpenStreetMap indoor transfer map for ${stationCode}`}
              />
              {tilesOffline && (
                <div className="ct-map-offline-fallback" role="status">
                  <span className="ct-pill ct-pill-warning ct-mono">OSM TILES OFFLINE</span>
                  <strong className="ct-mono-md">
                    {stationCode} · PF {fromPlatform} → PF {toPlatform}
                  </strong>
                  <span className="ct-label-md ct-muted">
                    Track schematic & route vectors remain active ({totalDist.toFixed(0)} m).
                  </span>
                </div>
              )}
            </div>

            <div className="ct-card-head ct-muted">
              <div className="ct-row-wrap">
                <span className="ct-legend-item">
                  <span
                    className="ct-swatch-status"
                    style={{ backgroundColor: stepFree ? '#236B4E' : '#9A5B13' }}
                  />
                  Active Route
                </span>
                <span className="ct-legend-item">
                  <span className="ct-swatch-terra" /> You ({Math.round(walkProgress * 100)}%)
                </span>
              </div>
              <span className="ct-mono-sm">
                {spec.fobLabel} / {spec.accessibleLabel}
              </span>
            </div>
          </div>

          {/* Right Column: Live Distance / Walk Time / Highlighted Steps */}
          <div className="ct-card ct-stack-sm">
            {loading && !route && (
              <div className="ct-empty-panel">{t.station.calculating}</div>
            )}

            {route && (
              <>
                <div className="ct-metrics-2">
                  <div className="ct-metric-tile">
                    <span className="ct-label-sm ct-muted">
                      {walkProgress > 0 ? 'REMAINING DIST' : t.station.distance}
                    </span>
                    <span className="ct-mono-md">
                      {displayDist.toFixed(0)} m
                    </span>
                  </div>
                  <div className="ct-metric-tile">
                    <span className="ct-label-sm ct-muted">
                      {walkProgress > 0 ? 'REMAINING TIME' : t.station.estWalk}
                    </span>
                    <span className="ct-mono-md">
                      {displayMinutes.toFixed(1)} min
                    </span>
                  </div>
                  <div className="ct-metric-tile">
                    <span className="ct-label-sm ct-muted">{t.station.pace}</span>
                    <span className="ct-mono-md">{route.paceMps} m/s</span>
                  </div>
                  <div className="ct-metric-tile">
                    <span className="ct-label-sm ct-muted">{t.station.access}</span>
                    <span
                      className={`ct-mono-md ${stepFree ? 'ct-green' : 'ct-amber'}`}
                    >
                      {route.stepFree ? t.station.stepFreeVal : t.station.stairsVal}
                    </span>
                  </div>
                </div>

                <div className="ct-row-wrap">
                  {route.pathNodes.map((node, i) => (
                    <React.Fragment key={`${node}-${i}`}>
                      <span className="ct-pill ct-pill-neutral ct-mono">
                        {node}
                      </span>
                      {i < route.pathNodes.length - 1 && (
                        <span className="ct-muted">→</span>
                      )}
                    </React.Fragment>
                  ))}
                </div>

                <h3 className="ct-title-md">{t.station.turnByTurn}</h3>
                <ol className="ct-turn-list">
                  {route.instructions.map((instr, idx) => {
                    const isCurrent =
                      (isWalking || walkProgress > 0) &&
                      walkProgress < 1 &&
                      idx === activeStepIdx;
                    const isCompleted =
                      walkProgress >= 1 || (walkProgress > 0 && idx < activeStepIdx);
                    return (
                      <li
                        key={idx}
                        className={`ct-turn-item ${
                          isCurrent
                            ? 'ct-turn-item-active'
                            : isCompleted
                              ? 'ct-turn-item-done'
                              : ''
                        }`}
                      >
                        <span className="ct-mono-sm ct-terracotta">
                          {isCompleted ? '✓' : String(idx + 1).padStart(2, '0')}
                        </span>
                        <span className="ct-body-md">{instr}</span>
                      </li>
                    );
                  })}
                </ol>
              </>
            )}
          </div>
        </div>
      </div>
    </div>
  );
};
