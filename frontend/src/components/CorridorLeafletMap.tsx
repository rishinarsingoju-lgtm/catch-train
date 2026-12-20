import React, { useEffect, useMemo, useRef, useState } from 'react';
import L from 'leaflet';
import 'leaflet/dist/leaflet.css';
import { getStationGeo, haversineKm } from '../data/stationsGeo';
import type { Journey, JourneyRisk } from '../types';

interface CorridorLeafletMapProps {
  journey: Journey;
  risk: JourneyRisk | null;
  statusColor: string;
  progress: number;
  delayMinutes: number;
}

const OSM_TILE_URL = 'https://tile.openstreetmap.org/{z}/{x}/{y}.png';

export const CorridorLeafletMap: React.FC<CorridorLeafletMapProps> = ({
  journey,
  risk,
  statusColor,
  progress,
  delayMinutes,
}) => {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<L.Map | null>(null);
  const layerGroupRef = useRef<L.LayerGroup | null>(null);
  const fittedRouteKeyRef = useRef<string>('');

  const [tilesOffline, setTilesOffline] = useState<boolean>(
    typeof navigator !== 'undefined' ? !navigator.onLine : false
  );

  const leg1 = journey.legs[0];
  const leg2 = journey.legs[1];
  const isConnecting = journey.legs.length >= 2 && Boolean(leg2);

  const code1 = leg1?.fromStationCode || journey.originStationCode;
  const code2 = isConnecting
    ? leg1?.toStationCode || leg2?.fromStationCode || 'HUB'
    : leg1?.toStationCode || journey.destinationStationCode;
  const code3 = isConnecting
    ? leg2?.toStationCode || journey.destinationStationCode
    : null;

  const geo1 = useMemo(() => getStationGeo(code1), [code1]);
  const geo2 = useMemo(() => getStationGeo(code2), [code2]);
  const geo3 = useMemo(() => (code3 ? getStationGeo(code3) : null), [code3]);

  const totalKm = useMemo(() => {
    const d1 = haversineKm(geo1.code, geo2.code);
    const d2 = geo3 ? haversineKm(geo2.code, geo3.code) : 0;
    return d1 + d2;
  }, [geo1.code, geo2.code, geo3]);

  // Listen to browser online/offline state
  useEffect(() => {
    const handleOnline = () => setTilesOffline(false);
    const handleOffline = () => setTilesOffline(true);
    window.addEventListener('online', handleOnline);
    window.addEventListener('offline', handleOffline);
    return () => {
      window.removeEventListener('online', handleOnline);
      window.removeEventListener('offline', handleOffline);
    };
  }, []);

  // Initialize Leaflet map instance once
  useEffect(() => {
    if (!containerRef.current || mapRef.current) return;

    const map = L.map(containerRef.current, {
      zoomControl: true,
      attributionControl: true,
      scrollWheelZoom: false,
    });

    let errorCount = 0;
    let loadedAny = false;

    const tileLayer = L.tileLayer(OSM_TILE_URL, {
      maxZoom: 19,
      attribution:
        '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
    });

    tileLayer.on('tileload', () => {
      loadedAny = true;
      errorCount = 0;
      setTilesOffline(false);
    });

    tileLayer.on('tileerror', () => {
      errorCount += 1;
      if (!loadedAny && errorCount >= 3) {
        setTilesOffline(true);
      }
    });

    tileLayer.addTo(map);
    const group = L.layerGroup().addTo(map);

    mapRef.current = map;
    layerGroupRef.current = group;

    const resizeTimer = window.setTimeout(() => {
      map.invalidateSize();
    }, 120);

    return () => {
      window.clearTimeout(resizeTimer);
      map.remove();
      mapRef.current = null;
      layerGroupRef.current = null;
      fittedRouteKeyRef.current = '';
    };
  }, []);

  // Update polylines, station markers, pulsing train marker, and auto-fit bounds
  useEffect(() => {
    const map = mapRef.current;
    const group = layerGroupRef.current;
    if (!map || !group) return;

    group.clearLayers();

    const p1: L.LatLngTuple = [geo1.lat, geo1.lng];
    const p2: L.LatLngTuple = [geo2.lat, geo2.lng];
    const pTrain: L.LatLngTuple = [
      geo1.lat + (geo2.lat - geo1.lat) * progress,
      geo1.lng + (geo2.lng - geo1.lng) * progress,
    ];

    const hasLiveRisk = Boolean(risk);
    const isDelayedOrRisk = Boolean(
      hasLiveRisk &&
        (delayMinutes > 0 ||
          (risk?.overallRiskLevel && risk.overallRiskLevel !== 'ON_TRACK'))
    );
    const activeSegColor = !hasLiveRisk
      ? '#5E5B54'
      : delayMinutes >= 15 ||
          risk?.overallRiskLevel === 'HIGH_RISK' ||
          risk?.overallRiskLevel === 'CRITICAL' ||
          risk?.overallRiskLevel === 'MISSED'
        ? '#B53636'
        : isDelayedOrRisk
          ? statusColor
          : '#236B4E';

    // Fog corridor overlay halo when fog is active
    if (risk?.fogSeverity && risk.fogSeverity !== 'NONE') {
      L.polyline([pTrain, p2], {
        color: '#9A5B13',
        weight: 16,
        opacity: 0.18,
        lineCap: 'round',
      }).addTo(group);
    }

    // Completed portion of active leg (solid dark charcoal)
    L.polyline([p1, pTrain], {
      color: '#191918',
      weight: 4.5,
      opacity: 0.92,
      lineCap: 'round',
    }).addTo(group);

    // Remaining portion of active leg (status color, highlighted red when delayed/at risk)
    L.polyline([pTrain, p2], {
      color: activeSegColor,
      weight: 4.5,
      opacity: 0.95,
      lineCap: 'round',
    }).addTo(group);

    // Connecting Leg 2 (dashed polyline)
    if (geo3) {
      const p3: L.LatLngTuple = [geo3.lat, geo3.lng];
      const leg2Color =
        risk?.overallRiskLevel === 'MISSED' || risk?.overallRiskLevel === 'CRITICAL'
          ? '#B53636'
          : '#5E5B54';
      L.polyline([p2, p3], {
        color: leg2Color,
        weight: 3.5,
        dashArray: '8, 7',
        opacity: 0.85,
        lineCap: 'round',
      }).addTo(group);
    }

    // Origin Station Marker
    L.circleMarker(p1, {
      radius: 6,
      color: '#191918',
      weight: 2.5,
      fillColor: '#FAF9F5',
      fillOpacity: 1,
    })
      .bindTooltip(`${geo1.code} · ${geo1.name}`, {
        permanent: true,
        direction: 'top',
        offset: [0, -8],
        className: 'ct-leaflet-stn-tip',
      })
      .addTo(group);

    // Junction / Arrival Station Marker
    L.circleMarker(p2, {
      radius: isConnecting ? 7.5 : 6.5,
      color: activeSegColor,
      weight: 2.5,
      fillColor: '#FAF9F5',
      fillOpacity: 1,
    })
      .bindTooltip(
        isConnecting
          ? `${geo2.code} · ${geo2.name} (Hub)`
          : `${geo2.code} · ${geo2.name}`,
        {
          permanent: true,
          direction: isConnecting ? 'left' : 'top',
          offset: isConnecting ? [-10, 0] : [0, -8],
          className: 'ct-leaflet-stn-tip',
        }
      )
      .addTo(group);

    // Final Destination Marker (if connecting)
    if (geo3) {
      const p3: L.LatLngTuple = [geo3.lat, geo3.lng];
      L.circleMarker(p3, {
        radius: 6,
        color: '#191918',
        weight: 2,
        fillColor: '#F2EFE9',
        fillOpacity: 1,
      })
        .bindTooltip(`${geo3.code} · ${geo3.name}`, {
          permanent: true,
          direction: 'top',
          offset: [0, -8],
          className: 'ct-leaflet-stn-tip',
        })
        .addTo(group);
    }

    // Pulsing Live Train Marker
    const trainDotColor = delayMinutes > 0 ? activeSegColor : '#B85D3B';
    const trainIcon = L.divIcon({
      className: 'ct-leaflet-train-wrapper',
      html: `<span class="ct-train-pulse-ring" style="border-color:${trainDotColor}"></span><span class="ct-train-pulse-core" style="background:${trainDotColor}"></span>`,
      iconSize: [24, 24],
      iconAnchor: [12, 12],
    });

    const isSim = Boolean(
      risk?.isSimulated ||
        risk?.telemetrySource === 'SIM' ||
        risk?.correlationId?.startsWith('sim-')
    );
    const hasRealFeed = Boolean(
      hasLiveRisk &&
        (isSim ||
          (risk?.hasLiveTelemetry !== false &&
            risk?.telemetrySource &&
            risk.telemetrySource !== 'UNKNOWN' &&
            risk.telemetrySource !== 'SCHEDULE_ONLY'))
    );
    const simTag = isSim ? ' (SIM)' : '';
    const trainLabel = !hasLiveRisk
      ? `${leg1?.trainNo || 'TRAIN'} · Awaiting telemetry`
      : !hasRealFeed
        ? `${leg1?.trainNo || 'TRAIN'} · Scheduled (no live ping)`
        : delayMinutes > 0
          ? `${leg1?.trainNo || 'TRAIN'} · +${Math.round(delayMinutes)}m delay${simTag}`
          : `${leg1?.trainNo || 'TRAIN'} · On time${simTag}`;

    L.marker(pTrain, { icon: trainIcon, zIndexOffset: 600 })
      .bindTooltip(trainLabel, {
        permanent: true,
        direction: 'right',
        offset: [14, 0],
        className:
          delayMinutes > 0
            ? 'ct-leaflet-train-tip ct-leaflet-train-tip-delay'
            : 'ct-leaflet-train-tip',
      })
      .addTo(group);

    // Auto-fit bounds whenever route corridor changes
    const routeKey = `${journey.journeyId}:${geo1.code}:${geo2.code}:${geo3?.code || ''}`;
    if (fittedRouteKeyRef.current !== routeKey) {
      const bounds = L.latLngBounds([p1, p2, ...(geo3 ? [[geo3.lat, geo3.lng] as L.LatLngTuple] : [])]);
      map.fitBounds(bounds, { padding: [44, 44], maxZoom: 8 });
      fittedRouteKeyRef.current = routeKey;
    }
  }, [
    journey.journeyId,
    leg1?.trainNo,
    geo1,
    geo2,
    geo3,
    isConnecting,
    progress,
    delayMinutes,
    statusColor,
    risk?.overallRiskLevel,
    risk?.fogSeverity,
  ]);

  return (
    <div className="ct-leaflet-frame">
      <div
        ref={containerRef}
        className="ct-leaflet-canvas"
        aria-label={`Geographic railway map ${geo1.code} to ${geo3 ? geo3.code : geo2.code}`}
      />
      {tilesOffline && (
        <div className="ct-map-offline-fallback" role="status">
          <span className="ct-pill ct-pill-warning ct-mono">MAP TILES OFFLINE</span>
          <strong className="ct-mono-md">
            {geo1.code} ({geo1.lat.toFixed(2)}, {geo1.lng.toFixed(2)}) →{' '}
            {geo2.code}
            {geo3 ? ` → ${geo3.code}` : ''}
          </strong>
          <span className="ct-label-md ct-muted">
            Corridor {totalKm} km ·{' '}
            {delayMinutes > 0
              ? `+${Math.round(delayMinutes)}m active delay`
              : 'OpenStreetMap tiles unavailable offline — live metrics remain active.'}
          </span>
        </div>
      )}
    </div>
  );
};
