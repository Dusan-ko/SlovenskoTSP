# Slovakia 141-City TSP Project Plan

**Deadline:** Friday, December 11, 2026  
**Goal:** Find the shortest road-based Hamiltonian cycle visiting all 141 Slovak cities, starting and ending at Bratislava ($v_0$), with cities over 50,000 inhabitants (**hubs**) evenly spaced along the route.

---

## 1. Data & Graph Model
* **Dataset:** Scrape all 141 Slovak cities from Wikipedia (name, population, coordinates). Flag cities with population $> 50,000$ as **hubs**.
* **Road Distances:** Use **OSRM** (local Docker or public API in batches) or **OpenRouteService Matrix API** to get real driving distances (including Class III/local roads).
* **Formal Model:** Complete weighted graph $K_{141} = (V, E, w)$, where $w(u, v)$ is the shortest road distance in km.

## 2. Program Representation
* **Adjacency Matrix:** Store the $141 \times 141$ distances in a `.csv` or `.json` file for $O(1)$ lookups.
* **Vertex Table:** Map indices `0..140` to `{name, population, is_hub, lat, lon}`.

## 3. Constrained TSP Algorithm
1. **Define "Evenly Spaced":**
   * *Option A (City count - easiest):* Each leg between consecutive hubs has $\approx \frac{141}{k} \pm 2$ cities.
   * *Option B (Distance):* Each leg stays within $\pm 20\%$ of the average leg distance.
2. **Order Hubs:** Find the exact shortest cycle for the $k$ hub cities ($\le 10$ cities, solvable via brute force or DP).
3. **Assign Small Cities:** Distribute the remaining cities across the $k$ legs to satisfy the spacing rule while minimizing detours.
4. **Optimize (2-opt):** Build initial leg paths (Nearest Neighbor / Cheapest Insertion), then run **2-opt** local search (and valid cross-leg swaps) to shorten the tour. *(Alternatively, use global 2-opt or Simulated Annealing with a spacing penalty.)*

## 4. Optimality Verification
* **1-Tree Lower Bound:** Remove $v_0$, compute the **Minimal Spanning Tree (MST)** of the other 140 cities, and add the two shortest edges to $v_0$:
  $$\text{1-Tree}(G) \le \text{TSP}^*_{\text{unconstrained}} \le \text{TSP}^*_{\text{constrained}}$$
  Calculate the optimality gap: $\frac{\text{Tour} - \text{1-Tree}}{\text{1-Tree}} \times 100\%$.
* **Structural Checks:** Assert 141 vertices, $\deg(v) = 2$ for all vertices, single connected cycle starting/ending at $v_0$, and spacing rule satisfied.
* **Visual Check:** Plot the final route on a map of Slovakia (Matplotlib or Folium).

---

## 7-Day Timeline

| Day | Task | Report Section |
| :--- | :--- | :--- |
| **Sat, Dec 5** | Collect 141 cities + coordinates; flag $>50\text{k}$ hubs | Task 1: Problem Formulation |
| **Sun, Dec 6** | Fetch road distance matrix; save to CSV | Task 2: Weighted Graph Model |
| **Mon, Dec 7** | Load adjacency matrix; build validator & 1-tree bound | Task 3: Program Representation |
| **Tue, Dec 8** | Implement hub cycle + balanced leg assignment | Task 4: Algorithm Design |
| **Wed, Dec 9** | Add 2-opt refinement; log distance improvements | Task 4 (cont.) |
| **Thu, Dec 10** | Run verification (1-tree gap, spacing stats) + map plot | Task 5: Output & Verification |
| **Fri, Dec 11** | Format report with lecture terms; submit to Moodle | Final Submission |