"""Pure-Python domain logic for the station-assist slice.

Zero AWS / boto3 imports. Zero cross-slice imports.
All timestamps are ISO 8601 UTC.

Implements:
- Indoor station graph structures: StationNode, StationEdge, StationLayout, TransferRoute
- Deterministic indoor layout datasets for Vijayawada (BZA) and Secunderabad (SC)
- Dijkstra shortest-path indoor transfer routing with step-free preference
  and pace-based walk time estimation (default 1.1 m/s)
"""

from __future__ import annotations

import heapq
import math
from dataclasses import dataclass, field
from typing import Any, Literal, TypeAlias

DEFAULT_WALK_PACE_MPS = 1.1

NodeKind: TypeAlias = Literal[
    "PLATFORM",
    "FOB",
    "SUBWAY",
    "LIFT",
    "ESCALATOR",
    "CONCOURSE",
    "EXIT",
]


class StationNotFoundError(LookupError):
    """Raised when a station layout is not found."""


class RouteNotFoundError(LookupError):
    """Raised when no valid indoor route exists between requested nodes."""


@dataclass(frozen=True, slots=True)
class StationNode:
    """Node in an indoor railway station navigation graph."""

    node_id: str
    kind: NodeKind
    label: str
    platform_number: str | None = None
    accessible: bool = True
    x: float = 0.0
    y: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "nodeId": self.node_id,
            "kind": self.kind,
            "label": self.label,
            "accessible": self.accessible,
            "coordinates": {"x": self.x, "y": self.y},
        }
        if self.platform_number is not None:
            data["platformNumber"] = self.platform_number
        return data


@dataclass(frozen=True, slots=True)
class StationEdge:
    """Directed/undirected walkable edge in an indoor station graph."""

    from_node: str
    to_node: str
    distance_meters: float
    step_free: bool
    instruction: str
    has_lift: bool = False
    has_escalator: bool = False
    vertical_penalty_seconds: float = 0.0
    bidirectional: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "fromNode": self.from_node,
            "toNode": self.to_node,
            "distanceMeters": self.distance_meters,
            "stepFree": self.step_free,
            "instruction": self.instruction,
            "hasLift": self.has_lift,
            "hasEscalator": self.has_escalator,
            "verticalPenaltySeconds": self.vertical_penalty_seconds,
            "bidirectional": self.bidirectional,
        }


@dataclass(frozen=True, slots=True)
class StationLayout:
    """Complete indoor navigation layout for a railway junction."""

    station_code: str
    station_name: str
    city: str
    default_transfer_minutes: float
    layout_version: str
    updated_at: str
    nodes: tuple[StationNode, ...]
    edges: tuple[StationEdge, ...]

    def to_dict(self) -> dict[str, Any]:
        platforms = [
            {
                "platformNumber": n.platform_number or n.node_id,
                "accessible": n.accessible,
                "amenities": ["FOB", "SEATING"] + (["LIFT"] if n.accessible else []),
                "coordinates": {"x": n.x, "y": n.y},
            }
            for n in self.nodes
            if n.kind == "PLATFORM"
        ]
        facilities = [
            {
                "id": n.node_id,
                "type": (
                    "FOOT_OVER_BRIDGE"
                    if n.kind == "FOB"
                    else ("ELEVATOR" if n.kind == "LIFT" else n.kind)
                ),
                "label": n.label,
                "platformsServed": [],
                "coordinates": {"x": n.x, "y": n.y},
            }
            for n in self.nodes
            if n.kind != "PLATFORM"
        ]
        return {
            "stationCode": self.station_code,
            "stationName": self.station_name,
            "city": self.city,
            "defaultTransferMinutes": self.default_transfer_minutes,
            "layoutVersion": self.layout_version,
            "updatedAt": self.updated_at,
            "platforms": platforms,
            "facilities": facilities,
            "nodes": [n.to_dict() for n in self.nodes],
            "edges": [e.to_dict() for e in self.edges],
        }


@dataclass(frozen=True, slots=True)
class TransferRoute:
    """Computed indoor shortest-path route between two station nodes/platforms."""

    station_code: str
    from_node: str
    to_node: str
    path_nodes: list[str]
    distance_meters: float
    estimated_walk_seconds: float
    estimated_walk_minutes: float
    pace_mps: float
    step_free: bool
    facilities_used: list[str] = field(default_factory=list)
    instructions: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "stationCode": self.station_code,
            "fromNode": self.from_node,
            "toNode": self.to_node,
            "pathNodes": self.path_nodes,
            "distanceMeters": self.distance_meters,
            "estimatedWalkSeconds": self.estimated_walk_seconds,
            "estimatedWalkMinutes": self.estimated_walk_minutes,
            "paceMps": self.pace_mps,
            "stepFree": self.step_free,
            "facilitiesUsed": self.facilities_used,
            "instructions": self.instructions,
        }


def _build_bza_layout() -> StationLayout:
    nodes = (
        StationNode("PF-1", "PLATFORM", "Platform 1 (Main West)", "1", True, 0.0, 0.0),
        StationNode("PF-4", "PLATFORM", "Platform 4", "4", True, 60.0, 0.0),
        StationNode("PF-6", "PLATFORM", "Platform 6", "6", True, 105.0, 0.0),
        StationNode("PF-10", "PLATFORM", "Platform 10 (East)", "10", True, 165.0, 0.0),
        StationNode("FOB-CENTRAL", "FOB", "Central Foot Over Bridge", None, False, 75.0, 45.0),
        StationNode("LIFT-PF1", "LIFT", "PF-1 Step-Free Elevator", None, True, 5.0, 20.0),
        StationNode("LIFT-PF6", "LIFT", "PF-6 Step-Free Elevator", None, True, 105.0, 20.0),
        StationNode("SUBWAY-SOUTH", "SUBWAY", "South Step-Free Subway", None, True, 75.0, -35.0),
    )
    edges = (
        # Standard stairs via Central FOB (shorter distance, not step-free)
        StationEdge("PF-1", "FOB-CENTRAL", 42.0, False, "Climb stairs from Platform 1 to Central FOB"),
        StationEdge("PF-4", "FOB-CENTRAL", 35.0, False, "Climb stairs from Platform 4 to Central FOB"),
        StationEdge("PF-6", "FOB-CENTRAL", 38.0, False, "Climb stairs from Platform 6 to Central FOB"),
        StationEdge("PF-10", "FOB-CENTRAL", 58.0, False, "Climb stairs from Platform 10 to Central FOB"),
        # Step-free elevators + South Subway
        StationEdge("PF-1", "LIFT-PF1", 18.0, True, "Walk to PF-1 elevator", has_lift=True, vertical_penalty_seconds=25.0),
        StationEdge("LIFT-PF1", "SUBWAY-SOUTH", 32.0, True, "Take PF-1 elevator to South Step-Free Subway", has_lift=True),
        StationEdge("PF-6", "LIFT-PF6", 20.0, True, "Walk to PF-6 elevator", has_lift=True, vertical_penalty_seconds=25.0),
        StationEdge("LIFT-PF6", "SUBWAY-SOUTH", 36.0, True, "Take PF-6 elevator to South Step-Free Subway", has_lift=True),
        StationEdge("PF-4", "SUBWAY-SOUTH", 68.0, True, "Follow tactile ramp from Platform 4 into South Subway"),
        StationEdge("PF-10", "SUBWAY-SOUTH", 95.0, True, "Follow East ramp from Platform 10 into South Subway"),
    )
    return StationLayout(
        station_code="BZA",
        station_name="Vijayawada Junction",
        city="Vijayawada",
        default_transfer_minutes=10.0,
        layout_version="2026.1",
        updated_at="2026-12-18T00:00:00Z",
        nodes=nodes,
        edges=edges,
    )


def _build_sc_layout() -> StationLayout:
    nodes = (
        StationNode("PF-1", "PLATFORM", "Platform 1 (Main Concourse)", "1", True, 0.0, 0.0),
        StationNode("PF-2", "PLATFORM", "Platform 2", "2", True, 25.0, 0.0),
        StationNode("PF-4", "PLATFORM", "Platform 4", "4", True, 65.0, 0.0),
        StationNode("PF-8", "PLATFORM", "Platform 8", "8", True, 125.0, 0.0),
        StationNode("PF-10", "PLATFORM", "Platform 10 (Bhoiguda Side)", "10", True, 160.0, 0.0),
        StationNode("FOB-EAST", "FOB", "East Foot Over Bridge", None, False, 80.0, 40.0),
        StationNode("CONCOURSE-SKY", "CONCOURSE", "Main Skywalk & Lift Corridor", None, True, 80.0, 20.0),
        StationNode("ESC-PF1", "ESCALATOR", "PF-1 Escalator & Lift Core", None, True, 8.0, 15.0),
        StationNode("LIFT-PF8", "LIFT", "PF-8 Lift Core", None, True, 125.0, 15.0),
    )
    edges = (
        # Direct platform 1 <-> 2
        StationEdge("PF-1", "PF-2", 28.0, True, "Cross island apron from Platform 1 to Platform 2"),
        # Stairs via East FOB
        StationEdge("PF-1", "FOB-EAST", 45.0, False, "Take stairs up to East FOB"),
        StationEdge("PF-2", "FOB-EAST", 40.0, False, "Take stairs up to East FOB"),
        StationEdge("PF-4", "FOB-EAST", 36.0, False, "Take stairs up to East FOB"),
        StationEdge("PF-8", "FOB-EAST", 42.0, False, "Take stairs up to East FOB"),
        StationEdge("PF-10", "FOB-EAST", 55.0, False, "Take stairs up to East FOB"),
        # Step-free skywalk + lifts/escalators
        StationEdge("PF-1", "ESC-PF1", 22.0, True, "Walk to PF-1 Lift & Escalator Core", has_lift=True, has_escalator=True, vertical_penalty_seconds=20.0),
        StationEdge("ESC-PF1", "CONCOURSE-SKY", 24.0, True, "Take PF-1 lift to Main Skywalk", has_lift=True),
        StationEdge("PF-4", "CONCOURSE-SKY", 58.0, True, "Use PF-4 ramp to Main Skywalk"),
        StationEdge("PF-8", "LIFT-PF8", 22.0, True, "Walk to PF-8 Lift Core", has_lift=True, vertical_penalty_seconds=20.0),
        StationEdge("LIFT-PF8", "CONCOURSE-SKY", 26.0, True, "Take PF-8 lift to Main Skywalk", has_lift=True),
        StationEdge("PF-10", "CONCOURSE-SKY", 72.0, True, "Use Bhoiguda accessible ramp to Main Skywalk"),
    )
    return StationLayout(
        station_code="SC",
        station_name="Secunderabad Junction",
        city="Hyderabad",
        default_transfer_minutes=12.0,
        layout_version="2026.1",
        updated_at="2026-12-18T00:00:00Z",
        nodes=nodes,
        edges=edges,
    )


STATION_LAYOUTS: dict[str, StationLayout] = {
    "BZA": _build_bza_layout(),
    "SC": _build_sc_layout(),
}


def get_station_layout(station_code: str) -> StationLayout:
    """Return deterministic StationLayout for BZA or SC."""
    code = station_code.strip().upper()
    if code not in STATION_LAYOUTS:
        raise StationNotFoundError(f"Unknown station layout for code: {code}")
    return STATION_LAYOUTS[code]


def layout_from_dict(data: dict[str, Any]) -> StationLayout:
    """Reconstruct a StationLayout from a DynamoDB or JSON dictionary."""
    nodes = tuple(
        StationNode(
            node_id=str(n["nodeId"]),
            kind=n.get("kind", "PLATFORM"),
            label=str(n.get("label") or n["nodeId"]),
            platform_number=n.get("platformNumber"),
            accessible=bool(n.get("accessible", True)),
            x=float((n.get("coordinates") or {}).get("x", 0.0)),
            y=float((n.get("coordinates") or {}).get("y", 0.0)),
        )
        for n in (data.get("nodes") or [])
    )
    edges = tuple(
        StationEdge(
            from_node=str(e["fromNode"]),
            to_node=str(e["toNode"]),
            distance_meters=float(e["distanceMeters"]),
            step_free=bool(e.get("stepFree", True)),
            instruction=str(e.get("instruction") or f"Proceed to {e['toNode']}"),
            has_lift=bool(e.get("hasLift", False)),
            has_escalator=bool(e.get("hasEscalator", False)),
            vertical_penalty_seconds=float(e.get("verticalPenaltySeconds", 0.0)),
            bidirectional=bool(e.get("bidirectional", True)),
        )
        for e in (data.get("edges") or [])
    )
    return StationLayout(
        station_code=str(data["stationCode"]).upper(),
        station_name=str(data.get("stationName") or data["stationCode"]),
        city=str(data.get("city") or ""),
        default_transfer_minutes=float(data.get("defaultTransferMinutes", 10.0)),
        layout_version=str(data.get("layoutVersion") or "2026.1"),
        updated_at=str(data.get("updatedAt") or "2026-12-18T00:00:00Z"),
        nodes=nodes,
        edges=edges,
    )


def _resolve_node_id(layout: StationLayout, raw_ref: str) -> str:
    ref = raw_ref.strip().upper()
    node_ids = {n.node_id.upper(): n.node_id for n in layout.nodes}
    if ref in node_ids:
        return node_ids[ref]

    # Allow shorthand like "1", "PF1", "4" -> "PF-1", "PF-4"
    stripped = ref.removeprefix("PF-").removeprefix("PF")
    for n in layout.nodes:
        if n.platform_number and n.platform_number.upper() == stripped:
            return n.node_id

    raise RouteNotFoundError(
        f"Node or platform {raw_ref!r} not found in station {layout.station_code}."
    )


def find_shortest_transfer_route(
    layout: StationLayout,
    from_ref: str,
    to_ref: str,
    *,
    step_free: bool = False,
    pace_mps: float = DEFAULT_WALK_PACE_MPS,
) -> TransferRoute:
    """Compute shortest indoor transfer path using Dijkstra's algorithm."""
    if pace_mps <= 0.0:
        raise ValueError(f"pace_mps must be positive, got {pace_mps}")

    start_id = _resolve_node_id(layout, from_ref)
    end_id = _resolve_node_id(layout, to_ref)

    if start_id == end_id:
        return TransferRoute(
            station_code=layout.station_code,
            from_node=start_id,
            to_node=end_id,
            path_nodes=[start_id],
            distance_meters=0.0,
            estimated_walk_seconds=0.0,
            estimated_walk_minutes=0.0,
            pace_mps=pace_mps,
            step_free=True,
            facilities_used=[],
            instructions=[f"Already at {start_id}"],
        )

    # Build adjacency list respecting step_free constraint
    adj: dict[str, list[tuple[str, StationEdge, str]]] = {
        n.node_id: [] for n in layout.nodes
    }
    node_map = {n.node_id: n for n in layout.nodes}

    for edge in layout.edges:
        if step_free and not edge.step_free:
            continue
        adj[edge.from_node].append((edge.to_node, edge, edge.instruction))
        if edge.bidirectional:
            rev_instr = f"Proceed from {edge.to_node} to {edge.from_node}"
            if "FOB" in edge.to_node or "SUBWAY" in edge.to_node or "SKY" in edge.to_node:
                rev_instr = f"Descend/exit via {edge.to_node} toward {edge.from_node}"
            adj[edge.to_node].append((edge.from_node, edge, rev_instr))

    # Dijkstra minimizing total travel time (seconds = distance/pace + vertical penalty)
    dist_sec: dict[str, float] = {start_id: 0.0}
    dist_m: dict[str, float] = {start_id: 0.0}
    prev: dict[str, tuple[str, StationEdge, str] | None] = {start_id: None}
    heap: list[tuple[float, str]] = [(0.0, start_id)]

    while heap:
        cur_sec, cur = heapq.heappop(heap)
        if cur == end_id:
            break
        if cur_sec > dist_sec.get(cur, math.inf):
            continue

        for nxt, edge, instr in adj.get(cur, []):
            edge_sec = (edge.distance_meters / pace_mps) + edge.vertical_penalty_seconds
            cand_sec = cur_sec + edge_sec
            if cand_sec < dist_sec.get(nxt, math.inf):
                dist_sec[nxt] = cand_sec
                dist_m[nxt] = dist_m[cur] + edge.distance_meters
                prev[nxt] = (cur, edge, instr)
                heapq.heappush(heap, (cand_sec, nxt))

    if end_id not in dist_sec:
        raise RouteNotFoundError(
            f"No {'step-free ' if step_free else ''}route from {start_id} to {end_id} at {layout.station_code}."
        )

    # Reconstruct path
    path_nodes: list[str] = []
    instructions: list[str] = []
    facilities_used: list[str] = []
    all_step_free = True

    cursor: str | None = end_id
    while cursor is not None:
        path_nodes.append(cursor)
        step = prev.get(cursor)
        if step is not None:
            p_node, edge, instr = step
            instructions.append(instr)
            if not edge.step_free:
                all_step_free = False
            kind = node_map[cursor].kind
            if kind != "PLATFORM" and cursor not in facilities_used:
                facilities_used.append(cursor)
            cursor = p_node
        else:
            cursor = None

    path_nodes.reverse()
    instructions.reverse()
    facilities_used.reverse()

    total_sec = round(dist_sec[end_id], 1)
    total_m = round(dist_m[end_id], 1)
    return TransferRoute(
        station_code=layout.station_code,
        from_node=start_id,
        to_node=end_id,
        path_nodes=path_nodes,
        distance_meters=total_m,
        estimated_walk_seconds=total_sec,
        estimated_walk_minutes=round(total_sec / 60.0, 2),
        pace_mps=pace_mps,
        step_free=all_step_free,
        facilities_used=facilities_used,
        instructions=instructions,
    )


if __name__ == "__main__":
    bza = get_station_layout("BZA")
    sc = get_station_layout("SC")
    assert bza.station_code == "BZA" and sc.station_code == "SC"

    # Standard shortest path at BZA uses FOB stairs (shorter)
    bza_fast = find_shortest_transfer_route(bza, "1", "6", step_free=False)
    assert "FOB-CENTRAL" in bza_fast.path_nodes
    assert bza_fast.step_free is False

    # Step-free route at BZA avoids FOB stairs and uses lifts + South Subway
    bza_step_free = find_shortest_transfer_route(bza, "1", "6", step_free=True)
    assert bza_step_free.step_free is True
    assert "SUBWAY-SOUTH" in bza_step_free.path_nodes
    assert "FOB-CENTRAL" not in bza_step_free.path_nodes

    # Step-free route at SC from PF-1 to PF-8 uses Skywalk & Lift cores
    sc_step_free = find_shortest_transfer_route(sc, "PF-1", "PF-8", step_free=True)
    assert sc_step_free.step_free is True
    assert "CONCOURSE-SKY" in sc_step_free.path_nodes

    print(
        f"STATION_DOMAIN_SMOKE_TEST_OK | BZA_fast={bza_fast.distance_meters}m/{bza_fast.estimated_walk_minutes}m | "
        f"BZA_stepFree={bza_step_free.distance_meters}m/{bza_step_free.estimated_walk_minutes}m | "
        f"SC_stepFree={sc_step_free.path_nodes}"
    )
