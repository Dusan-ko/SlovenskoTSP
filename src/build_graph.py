"""Build the Slovakia K_141 graph model from Wikipedia and local Docker OSRM."""

from __future__ import annotations

import argparse
from dataclasses import replace
from datetime import datetime, timezone
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import sys
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import unquote, urlencode
from urllib.request import Request, urlopen

from src.graph_model import EXPECTED_CITY_COUNT, START_CITY_NAME, CityVertex, SlovakiaGraph

USER_AGENT = "SlovenskoTSP/1.0 (University Graph Theory Project; Python urllib)"
SK_WIKI_API = "https://sk.wikipedia.org/w/api.php"
WIKIDATA_API = "https://www.wikidata.org/w/api.php"
SOURCE_PAGE = "Zoznam_miest_na_Slovensku"

EXPECTED_HUBS = frozenset(
    {
        "Bratislava",
        "Košice",
        "Prešov",
        "Žilina",
        "Nitra",
        "Banská Bystrica",
        "Trnava",
        "Trenčín",
        "Martin",
        "Poprad",
    }
)
FORCED_HUBS = frozenset({"Poprad", "Martin"})


def _http_get_json(url: str, timeout: float = 30.0) -> dict[str, Any]:
    """Perform an HTTP GET request with a Wikimedia-compliant User-Agent and parse JSON."""
    req = Request(url, headers={"User-Agent": USER_AGENT})
    with urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


class _WikiTableParser(HTMLParser):
    """Extract tables, cell text (ignoring sup/style/hidden spans), and city links."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tables: list[list[list[dict[str, Any]]]] = []
        self._table_depth = 0
        self._in_target_table = False
        self._current_table: list[list[dict[str, Any]]] = []
        self._current_row: list[dict[str, Any]] | None = None
        self._current_cell: dict[str, Any] | None = None
        self._cell_is_header = False
        self._skip_depth = 0
        self._active_link: dict[str, Any] | None = None

    @staticmethod
    def _has_class(attrs: list[tuple[str, str | None]], cls_name: str) -> bool:
        for k, v in attrs:
            if k == "class" and v and cls_name in v.split():
                return True
        return False

    @staticmethod
    def _is_hidden_style(attrs: list[tuple[str, str | None]]) -> bool:
        for k, v in attrs:
            if k == "style" and v and "display:none" in v.replace(" ", "").lower():
                return True
        return False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "table":
            self._table_depth += 1
            if self._table_depth == 1 and self._has_class(attrs, "wikitable"):
                self._in_target_table = True
                self._current_table = []
            return

        if not self._in_target_table or self._table_depth != 1:
            return

        if self._skip_depth > 0:
            self._skip_depth += 1
            return

        if tag in ("sup", "style") or (tag == "span" and self._is_hidden_style(attrs)):
            self._skip_depth = 1
            return

        if tag == "tr":
            self._current_row = []
        elif tag in ("th", "td") and self._current_row is not None:
            self._cell_is_header = tag == "th"
            self._current_cell = {
                "is_header": self._cell_is_header,
                "text_parts": [],
                "links": [],
            }
        elif tag == "a" and self._current_cell is not None:
            attr_map = dict(attrs)
            href = attr_map.get("href") or ""
            title = attr_map.get("title") or ""
            self._active_link = {"href": href, "title": title, "text_parts": []}

    def handle_endtag(self, tag: str) -> None:
        if tag == "table":
            if self._table_depth == 1 and self._in_target_table:
                self.tables.append(self._current_table)
                self._in_target_table = False
                self._current_table = []
            self._table_depth = max(0, self._table_depth - 1)
            return

        if not self._in_target_table or self._table_depth != 1:
            return

        if self._skip_depth > 0:
            self._skip_depth -= 1
            return

        if tag == "a" and self._active_link is not None and self._current_cell is not None:
            link_text = "".join(self._active_link["text_parts"]).strip()
            self._current_cell["links"].append(
                {
                    "href": self._active_link["href"],
                    "title": self._active_link["title"],
                    "text": link_text,
                }
            )
            self._active_link = None
        elif tag in ("th", "td") and self._current_cell is not None and self._current_row is not None:
            text = " ".join("".join(self._current_cell["text_parts"]).split())
            self._current_row.append(
                {
                    "is_header": self._current_cell["is_header"],
                    "text": text,
                    "links": self._current_cell["links"],
                }
            )
            self._current_cell = None
        elif tag == "tr" and self._current_row is not None:
            if self._current_row:
                self._current_table.append(self._current_row)
            self._current_row = None

    def handle_data(self, data: str) -> None:
        if not self._in_target_table or self._table_depth != 1 or self._skip_depth > 0:
            return
        if self._current_cell is not None:
            self._current_cell["text_parts"].append(data)
        if self._active_link is not None:
            self._active_link["text_parts"].append(data)


def _extract_city_from_cell(cell: dict[str, Any]) -> tuple[str, str] | None:
    """Return (city_name, wiki_page_title) from a table cell, ignoring file links."""
    for link in cell["links"]:
        href = link["href"]
        text = link["text"].strip()
        if not href.startswith("/wiki/") or not text:
            continue
        raw_title = unquote(href[len("/wiki/") :].split("#", 1)[0])
        if ":" in raw_title:
            # Skip file/coat-of-arms links such as Súbor:...
            continue
        return text, raw_title.replace("_", " ")
    return None


def _parse_int_cell(text: str) -> int | None:
    """Parse an integer cell with Slovak spaces, non-breaking spaces, or commas."""
    cleaned = re.sub(r"[\s\u00a0,]+", "", text)
    if re.fullmatch(r"\d+", cleaned):
        return int(cleaned)
    return None


def _select_population_column(data_rows: list[list[dict[str, Any]]]) -> int:
    """Identify the column index containing the most recent population count."""
    num_cols = max(len(r) for r in data_rows)
    valid_cols: list[int] = []
    for col in range(num_cols):
        vals = []
        for row in data_rows:
            if col >= len(row):
                continue
            val = _parse_int_cell(row[col]["text"])
            if val is not None:
                vals.append(val)
        if len(vals) >= len(data_rows) * 0.9 and max(vals) >= 400_000 and min(vals) >= 1_000:
            valid_cols.append(col)

    if not valid_cols:
        raise RuntimeError("Could not locate a valid population column in the Wikipedia table.")

    # The table lists historical census (e.g., 2011) followed by latest year (e.g., 2025).
    return valid_cols[-1]


def _parse_cities_from_html(html: str) -> list[dict[str, Any]]:
    """Parse all 141 cities (name, wiki_title, population) from Slovak Wikipedia HTML."""
    parser = _WikiTableParser()
    parser.feed(html)
    parser.close()

    for table in parser.tables:
        data_rows: list[list[dict[str, Any]]] = []
        for row in table:
            if len(row) < 4 or all(c["is_header"] for c in row):
                continue
            # Check if one of the first three cells contains a valid city article link.
            city_info = None
            for cell in row[:3]:
                city_info = _extract_city_from_cell(cell)
                if city_info is not None:
                    break
            if city_info is not None:
                data_rows.append(row)

        if len(data_rows) == EXPECTED_CITY_COUNT:
            pop_col = _select_population_column(data_rows)
            parsed: list[dict[str, Any]] = []
            for row in data_rows:
                city_info = None
                for cell in row[:3]:
                    city_info = _extract_city_from_cell(cell)
                    if city_info is not None:
                        break
                assert city_info is not None
                name, wiki_title = city_info
                pop = _parse_int_cell(row[pop_col]["text"]) if pop_col < len(row) else None
                if pop is None:
                    raise RuntimeError(
                        f"Failed to parse population for {name} from cell '{row[pop_col]['text']}'."
                    )
                parsed.append(
                    {"name": name, "wiki_title": wiki_title, "population": pop}
                )
            return parsed

    counts = [len([r for r in t if not all(c["is_header"] for c in r)]) for t in parser.tables]
    raise RuntimeError(
        f"Expected a wikitable with {EXPECTED_CITY_COUNT} cities on {SOURCE_PAGE}, "
        f"found tables with row counts: {counts}"
    )


def _fetch_coordinates(cities: list[dict[str, Any]]) -> dict[str, tuple[float, float]]:
    """Fetch primary (lat, lon) coordinates via sk.wikipedia.org and Wikidata P625 fallback."""
    coords_by_title: dict[str, tuple[float, float]] = {}
    missing_wikidata: dict[str, str] = {}  # qid -> wiki_title

    titles = [c["wiki_title"] for c in cities]
    for start in range(0, len(titles), 50):
        batch = titles[start : start + 50]
        params = urlencode(
            {
                "action": "query",
                "prop": "coordinates|pageprops",
                "coprimary": "primary",
                "ppprop": "wikibase_item",
                "redirects": "1",
                "titles": "|".join(batch),
                "format": "json",
                "formatversion": "2",
            }
        )
        data = _http_get_json(f"{SK_WIKI_API}?{params}")
        query = data.get("query", {})

        norm_map = {item["from"]: item["to"] for item in query.get("normalized", [])}
        redir_map = {item["from"]: item["to"] for item in query.get("redirects", [])}
        pages_by_title = {p["title"]: p for p in query.get("pages", [])}

        for orig_title in batch:
            resolved = norm_map.get(orig_title, orig_title)
            resolved = redir_map.get(resolved, resolved)
            page = pages_by_title.get(resolved)
            if not page:
                continue

            coords = page.get("coordinates")
            if coords:
                coords_by_title[orig_title] = (
                    float(coords[0]["lat"]),
                    float(coords[0]["lon"]),
                )
            else:
                qid = page.get("pageprops", {}).get("wikibase_item")
                if qid:
                    missing_wikidata[qid] = orig_title

    if missing_wikidata:
        qids = list(missing_wikidata.keys())
        for start in range(0, len(qids), 50):
            batch_qids = qids[start : start + 50]
            params = urlencode(
                {
                    "action": "wbgetentities",
                    "ids": "|".join(batch_qids),
                    "props": "claims",
                    "format": "json",
                }
            )
            wd_data = _http_get_json(f"{WIKIDATA_API}?{params}")
            entities = wd_data.get("entities", {})
            for qid in batch_qids:
                claims = entities.get(qid, {}).get("claims", {})
                p625 = claims.get("P625", [])
                if p625:
                    val = p625[0].get("mainsnak", {}).get("datavalue", {}).get("value", {})
                    if "latitude" in val and "longitude" in val:
                        orig_title = missing_wikidata[qid]
                        coords_by_title[orig_title] = (
                            float(val["latitude"]),
                            float(val["longitude"]),
                        )

    unresolved = [c["name"] for c in cities if c["wiki_title"] not in coords_by_title]
    if unresolved:
        raise RuntimeError(f"Missing coordinates for cities: {unresolved}")

    return coords_by_title


def scrape_slovak_cities() -> list[CityVertex]:
    """Scrape all 141 Slovak cities from Slovak Wikipedia and resolve coordinates."""
    params = urlencode(
        {
            "action": "parse",
            "page": SOURCE_PAGE,
            "prop": "text",
            "format": "json",
            "formatversion": "2",
        }
    )
    payload = _http_get_json(f"{SK_WIKI_API}?{params}")
    html = payload["parse"]["text"]

    raw_cities = _parse_cities_from_html(html)
    coords_by_title = _fetch_coordinates(raw_cities)

    enriched: list[dict[str, Any]] = []
    for city in raw_cities:
        name = city["name"]
        pop = city["population"]
        lat, lon = coords_by_title[city["wiki_title"]]
        is_hub = (pop > 50_000) or (name in FORCED_HUBS)
        enriched.append(
            {
                "name": name,
                "population": pop,
                "is_hub": is_hub,
                "lat": round(lat, 6),
                "lon": round(lon, 6),
            }
        )

    hub_names = {c["name"] for c in enriched if c["is_hub"]}
    if hub_names != EXPECTED_HUBS:
        raise RuntimeError(
            f"Hub classification mismatch. Expected {sorted(EXPECTED_HUBS)}, "
            f"got {sorted(hub_names)}."
        )

    # Deterministic ordering: Bratislava (v_0), then other hubs desc by population,
    # then non-hubs desc by population.
    enriched.sort(
        key=lambda c: (
            0 if c["name"] == START_CITY_NAME else 1,
            0 if c["is_hub"] else 1,
            -c["population"],
            c["name"],
        )
    )

    return [
        CityVertex(
            id=idx,
            name=c["name"],
            population=c["population"],
            is_hub=c["is_hub"],
            lat=c["lat"],
            lon=c["lon"],
        )
        for idx, c in enumerate(enriched)
    ]


def _query_osrm_table(
    coords: list[tuple[float, float]],
    osrm_base_url: str,
    sources: list[int] | None = None,
    destinations: list[int] | None = None,
) -> dict[str, Any]:
    """Call OSRM /table/v1/driving endpoint with lon,lat coordinates."""
    coord_str = ";".join(f"{lon:.6f},{lat:.6f}" for lon, lat in coords)
    query_params: dict[str, str] = {"annotations": "distance"}
    if sources is not None:
        query_params["sources"] = ";".join(str(i) for i in sources)
    if destinations is not None:
        query_params["destinations"] = ";".join(str(i) for i in destinations)

    url = f"{osrm_base_url.rstrip('/')}/table/v1/driving/{coord_str}?{urlencode(query_params)}"
    req = Request(url, headers={"User-Agent": USER_AGENT})
    with urlopen(req, timeout=120.0) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    if data.get("code") != "Ok":
        raise RuntimeError(f"OSRM returned error code: {data}")
    return data


def fetch_osrm_distance_matrix(
    vertices: list[CityVertex], osrm_base_url: str = "http://localhost:5000"
) -> tuple[list[list[float]], list[CityVertex]]:
    """Fetch 141x141 road distances from OSRM and symmetrize into km."""
    n = len(vertices)
    # OSRM expects lon,lat order!
    lon_lat_coords = [(v.lon, v.lat) for v in vertices]
    raw_meters: list[list[float | None]] = [[None] * n for _ in range(n)]
    snapped_info: list[tuple[float, float, float] | None] = [None] * n

    used_tiled = False
    try:
        data = _query_osrm_table(lon_lat_coords, osrm_base_url)
        raw_meters = data["distances"]
        for i, src in enumerate(data["sources"]):
            loc = src["location"]
            snapped_info[i] = (float(loc[1]), float(loc[0]), float(src.get("distance", 0.0)))
    except HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        if exc.code == 400 and ("TooBig" in body or "Too many table coordinates" in body):
            used_tiled = True
        else:
            raise RuntimeError(f"OSRM HTTP error {exc.code}: {body}") from exc
    except URLError as exc:
        raise ConnectionError(
            f"Could not connect to OSRM at {osrm_base_url}. "
            "Ensure the Docker container is running."
        ) from exc

    if used_tiled:
        print(
            "OSRM table limit hit on full 141x141 request; falling back to 50x50 tiled queries...",
            file=sys.stderr,
        )
        tile_size = 50
        for row_start in range(0, n, tile_size):
            row_ids = list(range(row_start, min(row_start + tile_size, n)))
            for col_start in range(0, n, tile_size):
                col_ids = list(range(col_start, min(col_start + tile_size, n)))
                # Build unique coordinate subset (<= 100 coords) so default OSRM limits hold.
                subset_global = list(dict.fromkeys(row_ids + col_ids))
                global_to_local = {g: loc for loc, g in enumerate(subset_global)}
                subset_coords = [lon_lat_coords[g] for g in subset_global]
                local_sources = [global_to_local[g] for g in row_ids]
                local_dests = [global_to_local[g] for g in col_ids]

                tile_data = _query_osrm_table(
                    subset_coords,
                    osrm_base_url,
                    sources=local_sources,
                    destinations=local_dests,
                )
                tile_dists = tile_data["distances"]
                for r_idx, g_row in enumerate(row_ids):
                    if snapped_info[g_row] is None:
                        src = tile_data["sources"][r_idx]
                        loc = src["location"]
                        snapped_info[g_row] = (
                            float(loc[1]),
                            float(loc[0]),
                            float(src.get("distance", 0.0)),
                        )
                    for c_idx, g_col in enumerate(col_ids):
                        raw_meters[g_row][g_col] = tile_dists[r_idx][c_idx]

    updated_vertices: list[CityVertex] = []
    for i, v in enumerate(vertices):
        info = snapped_info[i]
        if info is not None:
            s_lat, s_lon, s_dist = info
            if s_dist > 2000.0:
                print(
                    f"WARNING: {v.name} snapped {s_dist:.1f} m from city center.",
                    file=sys.stderr,
                )
            updated_vertices.append(
                replace(
                    v,
                    snapped_lat=round(s_lat, 6),
                    snapped_lon=round(s_lon, 6),
                    snap_distance_m=round(s_dist, 2),
                )
            )
        else:
            updated_vertices.append(v)

    matrix_km: list[list[float]] = [[0.0] * n for _ in range(n)]
    for i in range(n):
        matrix_km[i][i] = 0.0
        for j in range(i + 1, n):
            d_ij = raw_meters[i][j]
            d_ji = raw_meters[j][i]
            if d_ij is None or d_ji is None or d_ij <= 0.0 or d_ji <= 0.0:
                raise RuntimeError(
                    f"Invalid OSRM road distance between {vertices[i].name} ({i}) "
                    f"and {vertices[j].name} ({j}): d_ij={d_ij}, d_ji={d_ji}"
                )
            sym_km = round((float(d_ij) + float(d_ji)) / 2000.0, 3)
            matrix_km[i][j] = sym_km
            matrix_km[j][i] = sym_km

    return matrix_km, updated_vertices


def _build_metadata(
    vertices: list[CityVertex], matrix_populated: bool, osrm_url: str | None
) -> dict[str, Any]:
    """Construct metadata block for data/slovakia_graph.json."""
    hubs = [v.name for v in vertices if v.is_hub]
    return {
        "graph_type": "complete_undirected_weighted",
        "notation": "K_141 = (V, E, w)",
        "num_vertices": len(vertices),
        "num_edges": len(vertices) * (len(vertices) - 1) // 2,
        "start_city": START_CITY_NAME,
        "start_vertex_id": 0,
        "num_hubs": len(hubs),
        "hub_rule": "population > 50,000 (plus Poprad and Martin explicitly included)",
        "hub_cities": hubs,
        "distance_unit": "km",
        "symmetrization": "average: round((d(u, v) + d(v, u)) / 2000.0, 3)",
        "data_sources": {
            "cities": f"https://sk.wikipedia.org/wiki/{SOURCE_PAGE}",
            "road_network": osrm_url if matrix_populated else "OSRM Docker (pending)",
        },
        "matrix_status": "populated" if matrix_populated else "pending_osrm",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Build Slovakia K_141 graph JSON from Wikipedia and local Docker OSRM."
    )
    parser.add_argument(
        "--cities-only",
        action="store_true",
        help="Scrape/validate the 141 city vertices only without querying OSRM.",
    )
    parser.add_argument(
        "--refresh-cities",
        action="store_true",
        help="Force re-scraping Wikipedia even if the output JSON already has 141 cities.",
    )
    parser.add_argument(
        "--osrm-url",
        default="http://localhost:5000",
        help="Base URL of the running OSRM Docker instance (default: http://localhost:5000).",
    )
    parser.add_argument(
        "--output",
        default="data/slovakia_graph.json",
        help="Output JSON file path (default: data/slovakia_graph.json).",
    )
    args = parser.parse_args(argv)
    output_path = Path(args.output)

    vertices: list[CityVertex] | None = None
    if not args.refresh_cities and output_path.exists():
        try:
            existing = SlovakiaGraph.load(output_path)
            if not existing.validate(require_matrix=False):
                vertices = existing.vertices
                print(f"Loaded {len(vertices)} cached vertices from {output_path}.")
        except Exception:
            vertices = None

    if vertices is None:
        print("Scraping 141 Slovak cities and coordinates from Slovak Wikipedia...")
        vertices = scrape_slovak_cities()
        print(f"Scraped {len(vertices)} cities ({sum(v.is_hub for v in vertices)} hubs).")

    if args.cities_only:
        metadata = _build_metadata(vertices, matrix_populated=False, osrm_url=None)
        graph = SlovakiaGraph(metadata=metadata, vertices=vertices, distance_matrix_km=[])
        errors = graph.validate(require_matrix=False)
        if errors:
            raise RuntimeError("Vertex validation failed:\n" + "\n".join(errors))
        graph.save(output_path)
        print(f"Saved city vertices to {output_path} (matrix_status=pending_osrm).")
        return 0

    print(f"Fetching 141x141 road distance matrix from OSRM at {args.osrm_url}...")
    matrix_km, updated_vertices = fetch_osrm_distance_matrix(vertices, args.osrm_url)
    metadata = _build_metadata(updated_vertices, matrix_populated=True, osrm_url=args.osrm_url)
    graph = SlovakiaGraph(
        metadata=metadata, vertices=updated_vertices, distance_matrix_km=matrix_km
    )
    errors = graph.validate(require_matrix=True)
    if errors:
        raise RuntimeError("Graph validation failed:\n" + "\n".join(errors))
    graph.save(output_path)
    print(f"Saved complete K_141 graph model to {output_path}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
