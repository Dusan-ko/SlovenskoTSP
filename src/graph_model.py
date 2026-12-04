"""Formal weighted graph model K_141 for the Slovakia 141-city TSP project."""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

EXPECTED_CITY_COUNT = 141
EXPECTED_HUB_COUNT = 10
START_CITY_NAME = "Bratislava"
REQUIRED_HUBS = frozenset({"Poprad", "Martin"})

SLOVAKIA_LAT_MIN = 47.70
SLOVAKIA_LAT_MAX = 49.65
SLOVAKIA_LON_MIN = 16.80
SLOVAKIA_LON_MAX = 22.60
MIN_POPULATION = 1_000
MAX_POPULATION = 600_000
MIN_EDGE_KM = 0.5
MAX_EDGE_KM = 700.0


@dataclass(frozen=True)
class CityVertex:
    """Represents one Slovak city vertex v_i in K_141."""

    id: int
    name: str
    population: int
    is_hub: bool
    lat: float
    lon: float
    snapped_lat: float | None = None
    snapped_lon: float | None = None
    snap_distance_m: float | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CityVertex:
        """Construct a CityVertex from a JSON dictionary."""
        return cls(
            id=int(data["id"]),
            name=str(data["name"]),
            population=int(data["population"]),
            is_hub=bool(data["is_hub"]),
            lat=float(data["lat"]),
            lon=float(data["lon"]),
            snapped_lat=(
                float(data["snapped_lat"]) if data.get("snapped_lat") is not None else None
            ),
            snapped_lon=(
                float(data["snapped_lon"]) if data.get("snapped_lon") is not None else None
            ),
            snap_distance_m=(
                float(data["snap_distance_m"])
                if data.get("snap_distance_m") is not None
                else None
            ),
        )

    def to_dict(self) -> dict[str, Any]:
        """Serialize vertex to a JSON-compatible dictionary."""
        return asdict(self)


class SlovakiaGraph:
    """Complete undirected weighted graph K_141 = (V, E, w) with road distances in km."""

    def __init__(
        self,
        metadata: dict[str, Any],
        vertices: list[CityVertex],
        distance_matrix_km: list[list[float]] | None = None,
    ) -> None:
        self.metadata = metadata
        self.vertices = vertices
        self.distance_matrix_km = distance_matrix_km if distance_matrix_km is not None else []

    @classmethod
    def load(cls, path: str | Path = "data/slovakia_graph.json") -> SlovakiaGraph:
        """Load the graph model from a JSON file."""
        file_path = Path(path)
        with file_path.open("r", encoding="utf-8") as f:
            payload = json.load(f)

        metadata = dict(payload.get("metadata", {}))
        vertices = [CityVertex.from_dict(item) for item in payload.get("vertices", [])]
        raw_matrix = payload.get("distance_matrix_km", [])
        distance_matrix_km = [[float(val) for val in row] for row in raw_matrix]
        return cls(
            metadata=metadata,
            vertices=vertices,
            distance_matrix_km=distance_matrix_km,
        )

    def save(self, path: str | Path = "data/slovakia_graph.json") -> None:
        """Save the graph model to a JSON file."""
        file_path = Path(path)
        file_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "metadata": self.metadata,
            "vertices": [v.to_dict() for v in self.vertices],
            "distance_matrix_km": self.distance_matrix_km,
        }
        with file_path.open("w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
            f.write("\n")

    def distance(self, u: int, v: int) -> float:
        """Return O(1) road distance w(u, v) in km."""
        if not self.has_distance_matrix():
            raise ValueError("Distance matrix is not populated yet.")
        return self.distance_matrix_km[u][v]

    def hub_indices(self) -> list[int]:
        """Return vertex indices of all hub cities."""
        return [v.id for v in self.vertices if v.is_hub]

    def non_hub_indices(self) -> list[int]:
        """Return vertex indices of all non-hub cities."""
        return [v.id for v in self.vertices if not v.is_hub]

    def has_distance_matrix(self) -> bool:
        """Return True if a 141x141 distance matrix is present."""
        return len(self.distance_matrix_km) == len(self.vertices) and len(self.vertices) > 0

    def _validate_vertices(self, errors: list[str]) -> None:
        """Validate vertex count, indexing, hub rules, coordinates, and populations."""
        if len(self.vertices) != EXPECTED_CITY_COUNT:
            errors.append(
                f"Expected {EXPECTED_CITY_COUNT} vertices, found {len(self.vertices)}."
            )
            return

        seen_names: set[str] = set()
        for expected_id, vertex in enumerate(self.vertices):
            if vertex.id != expected_id:
                errors.append(
                    f"Vertex at index {expected_id} has mismatched id={vertex.id} ({vertex.name})."
                )
            if vertex.name in seen_names:
                errors.append(f"Duplicate city name detected: {vertex.name}.")
            seen_names.add(vertex.name)

            if not (SLOVAKIA_LAT_MIN <= vertex.lat <= SLOVAKIA_LAT_MAX):
                errors.append(
                    f"City {vertex.name} lat={vertex.lat} is outside Slovakia bounds "
                    f"[{SLOVAKIA_LAT_MIN}, {SLOVAKIA_LAT_MAX}]."
                )
            if not (SLOVAKIA_LON_MIN <= vertex.lon <= SLOVAKIA_LON_MAX):
                errors.append(
                    f"City {vertex.name} lon={vertex.lon} is outside Slovakia bounds "
                    f"[{SLOVAKIA_LON_MIN}, {SLOVAKIA_LON_MAX}]."
                )
            if not (MIN_POPULATION <= vertex.population <= MAX_POPULATION):
                errors.append(
                    f"City {vertex.name} population={vertex.population} is outside "
                    f"[{MIN_POPULATION}, {MAX_POPULATION}]."
                )

        if self.vertices[0].name != START_CITY_NAME:
            errors.append(
                f"Start vertex v_0 must be {START_CITY_NAME}, found {self.vertices[0].name}."
            )

        hubs = [v for v in self.vertices if v.is_hub]
        if len(hubs) != EXPECTED_HUB_COUNT:
            errors.append(
                f"Expected {EXPECTED_HUB_COUNT} hub cities, found {len(hubs)}: "
                f"{[h.name for h in hubs]}."
            )

        hub_names = {h.name for h in hubs}
        missing_required = sorted(REQUIRED_HUBS - hub_names)
        if missing_required:
            errors.append(f"Missing required hub cities: {missing_required}.")

    def _validate_matrix(self, errors: list[str]) -> None:
        """Validate 141x141 matrix shape, symmetry, zero diagonal, and sane weights."""
        n = EXPECTED_CITY_COUNT
        if len(self.distance_matrix_km) != n:
            errors.append(
                f"Expected distance_matrix_km to have {n} rows, found {len(self.distance_matrix_km)}."
            )
            return

        for i, row in enumerate(self.distance_matrix_km):
            if len(row) != n:
                errors.append(f"Matrix row {i} has length {len(row)}, expected {n}.")
                return

        for i in range(n):
            diag = self.distance_matrix_km[i][i]
            if diag != 0.0:
                errors.append(f"Matrix diagonal [{i}][{i}] must be 0.0, found {diag}.")
            for j in range(i + 1, n):
                w_ij = self.distance_matrix_km[i][j]
                w_ji = self.distance_matrix_km[j][i]
                if w_ij is None or w_ji is None or math.isnan(w_ij) or math.isnan(w_ji):
                    errors.append(f"Matrix entry ({i}, {j}) contains NaN/None.")
                    continue
                if w_ij != w_ji:
                    errors.append(
                        f"Matrix asymmetry at ({i}, {j}): {w_ij} != {w_ji}."
                    )
                if not (MIN_EDGE_KM <= w_ij <= MAX_EDGE_KM):
                    errors.append(
                        f"Edge weight ({i}, {j}) = {w_ij} km is outside expected range "
                        f"[{MIN_EDGE_KM}, {MAX_EDGE_KM}] km."
                    )

    def validate(self, require_matrix: bool = True) -> list[str]:
        """Validate graph invariants and return a list of error strings (empty if valid)."""
        errors: list[str] = []
        self._validate_vertices(errors)
        if require_matrix:
            self._validate_matrix(errors)
        return errors
