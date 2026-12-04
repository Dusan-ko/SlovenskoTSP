"""Inspect and validate the Slovakia K_141 graph model."""

from __future__ import annotations

from pathlib import Path
import sys

from src.graph_model import SlovakiaGraph


def main() -> int:
    graph_path = Path("data/slovakia_graph.json")
    if not graph_path.exists():
        print(
            "data/slovakia_graph.json not found. Run `python -m src.build_graph --cities-only` first.",
            file=sys.stderr,
        )
        return 1

    graph = SlovakiaGraph.load(graph_path)
    has_matrix = graph.has_distance_matrix()
    errors = graph.validate(require_matrix=has_matrix)
    if errors:
        print("Validation errors found:", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    n = len(graph.vertices)
    hubs = [graph.vertices[i] for i in graph.hub_indices()]
    start = graph.vertices[0]

    print(f"Loaded {graph.metadata.get('notation', 'K_141')} from {graph_path}")
    print(f"Vertices: {n} | Start city (v_0): {start.name} (pop {start.population:,})")
    print(f"Hubs ({len(hubs)}):")
    for hub in hubs:
        tag = " [Poprad hub]" if hub.name == "Poprad" else ""
        print(
            f"  [{hub.id:>2}] {hub.name:<18} pop={hub.population:>7,}  "
            f"coords=({hub.lat:.6f}, {hub.lon:.6f}){tag}"
        )

    if not has_matrix:
        print("\nDistance matrix status: pending_osrm")
        print("Start OSRM in Docker, then run: python -m src.build_graph")
        return 0

    edge_weights = [
        graph.distance(i, j) for i in range(n) for j in range(i + 1, n)
    ]
    min_w = min(edge_weights)
    max_w = max(edge_weights)
    avg_w = sum(edge_weights) / len(edge_weights)

    print(f"\nDistance matrix populated: {len(edge_weights):,} undirected edges")
    print(f"Edge weights (km): min={min_w:.3f}, avg={avg_w:.3f}, max={max_w:.3f}")
    print(f"Sample road distances from {start.name} (v_0) to hubs:")
    for hub in hubs[1:]:
        print(f"  {start.name} -> {hub.name:<18}: {graph.distance(0, hub.id):>7.3f} km")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
