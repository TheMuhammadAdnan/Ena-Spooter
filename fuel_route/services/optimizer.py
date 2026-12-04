"""Cheapest refuelling plan along a fixed route ("gas station problem").

Greedy strategy, optimal for a fixed route with a tank of capacity C:

* At a station, look ahead one full tank. If a *cheaper* station is reachable,
  buy only enough fuel to get there (cheap fuel is bought later).
* Otherwise this is the cheapest fuel within reach: if the destination is in
  range buy just enough to arrive, else fill the tank and drive to the cheapest
  station within range.

Runs in O(n · k) where k is the number of stations within one tank's range.
``plan_with_stop_penalty`` adds a per-stop cost, so the plan avoids tiny top-ups.
"""
from __future__ import annotations

import itertools
from dataclasses import dataclass
from typing import Generic, Sequence, TypeVar

import numpy as np

from .exceptions import NoFeasibleFuelPlan

T = TypeVar("T")
_EPS = 1e-9


@dataclass(frozen=True)
class Stop(Generic[T]):
    mile: float
    price: float
    payload: T


@dataclass(frozen=True)
class Purchase(Generic[T]):
    stop: Stop[T]
    gallons: float
    cost: float
    fuel_on_arrival: float


@dataclass(frozen=True)
class FuelPlan(Generic[T]):
    purchases: list[Purchase[T]]
    total_cost: float
    total_gallons_purchased: float
    gallons_used: float
    fuel_at_destination: float


def plan_fuel_stops(
    stops: Sequence[Stop[T]],
    route_miles: float,
    tank_gallons: float,
    mpg: float,
    start_fuel_gallons: float,
) -> FuelPlan[T]:
    """Return the cheapest set of purchases that gets the vehicle to the destination.

    *stops* must be sorted by ``mile``; stops outside ``[0, route_miles]`` are ignored.
    The vehicle may arrive with an empty tank. Raises ``NoFeasibleFuelPlan``
    if some stretch of the route is longer than a full tank can cover.
    """
    max_range = tank_gallons * mpg
    stops = [s for s in stops if -_EPS <= s.mile <= route_miles + _EPS]
    fuel = min(start_fuel_gallons, tank_gallons)
    purchases: list[Purchase[T]] = []

    # Drive from the start to the first stop we have to (or should) visit.
    pos, i = 0.0, -1
    if fuel * mpg + _EPS >= route_miles:
        return _result(purchases, route_miles, mpg, fuel - route_miles / mpg)
    reachable = [k for k, s in enumerate(stops) if s.mile <= fuel * mpg + _EPS]
    if not reachable:
        raise _gap_error(0.0, stops[0].mile if stops else route_miles, fuel * mpg)
    # Arriving at the cheapest reachable station first is always at least as good
    # as stopping earlier, because we can't buy anything before it anyway.
    i = min(reachable, key=lambda k: (stops[k].price, -stops[k].mile))
    fuel -= (stops[i].mile - pos) / mpg
    pos = stops[i].mile

    while True:
        here = stops[i]
        horizon = pos + max_range
        in_reach = itertools.takewhile(lambda k: stops[k].mile <= horizon + _EPS, range(i + 1, len(stops)))
        cheaper = next((k for k in in_reach if stops[k].price < here.price), None)
        if cheaper is not None and stops[cheaper].mile < route_miles:
            need = (stops[cheaper].mile - pos) / mpg
            target = cheaper
        elif route_miles <= horizon + _EPS:
            need = (route_miles - pos) / mpg
            target = None
        else:
            in_range = list(itertools.takewhile(lambda k: stops[k].mile <= horizon + _EPS, range(i + 1, len(stops))))
            if not in_range:
                nxt = stops[i + 1].mile if i + 1 < len(stops) else route_miles
                raise _gap_error(pos, nxt, max_range)
            need = tank_gallons
            target = min(in_range, key=lambda k: (stops[k].price, -stops[k].mile))

        buy = max(0.0, need - fuel)
        if buy > _EPS:
            purchases.append(Purchase(here, buy, buy * here.price, fuel))
            fuel += buy

        if target is None:
            return _result(purchases, route_miles, mpg, fuel - (route_miles - pos) / mpg)
        fuel -= (stops[target].mile - pos) / mpg
        pos, i = stops[target].mile, target


def plan_with_stop_penalty(
    stops: Sequence[Stop[T]],
    route_miles: float,
    tank_gallons: float,
    mpg: float,
    start_fuel_gallons: float,
    stop_penalty: float,
) -> FuelPlan[T]:
    """Cheapest plan when every stop also "costs" *stop_penalty* dollars (exact).

    The pure cost optimum often makes 1–2 gallon top-ups to save a few cents. Charging
    each stop removes those. With ``stop_penalty == 0`` this returns the greedy plan.

    Uses the known structure of an optimal plan (Khuller, Malekian & Mestre,
    "To fill or not to fill", 2007): at every stop it either **fills the tank** or
    buys **just enough to reach the next stop** (or the destination) empty. So the fuel
    on arrival at a stop is 0, what is left from the start, or "full at an earlier stop j
    minus the drive from j". A dynamic program over these states runs in O(n·k log k),
    where k is the number of stops within one tank. That is a few ms for 500 stations.
    """
    if stop_penalty <= 0:
        return plan_fuel_stops(stops, route_miles, tank_gallons, mpg, start_fuel_gallons)

    stops = [s for s in stops if -_EPS <= s.mile <= route_miles + _EPS]
    start_fuel = min(start_fuel_gallons, tank_gallons)
    max_range = tank_gallons * mpg
    if start_fuel * mpg + _EPS >= route_miles:
        return _result([], route_miles, mpg, start_fuel - route_miles / mpg)

    n = len(stops)
    miles = np.array([s.mile for s in stops], dtype=float)
    INF = float("inf")
    # Arrival states per stop: (fuel_on_arrival, total_cost_so_far, back_pointer).
    # back_pointer = None for "drove here from the start", else (prev_stop, prev_state, gallons_bought).
    arrivals: list[list[tuple[float, float, tuple | None]]] = [[] for _ in range(n)]
    for k in range(int(np.searchsorted(miles, start_fuel * mpg + _EPS, side="right"))):
        arrivals[k].append((start_fuel - miles[k] / mpg, 0.0, None))
    empty_best: list[tuple[float, tuple | None]] = [(INF, None)] * n  # best "arrive empty" per stop
    final: tuple[float, tuple | None] = (INF, None)

    for i in range(n):
        if empty_best[i][0] < INF:
            arrivals[i].append((0.0, empty_best[i][0], empty_best[i][1]))
        states = arrivals[i]
        if not states:
            continue
        price = stops[i].price
        fuel = np.array([s[0] for s in states])
        # Cost of leaving with x gallons = cost_so_far + (x - fuel) * price, so the
        # best state for any target x minimises (cost_so_far - fuel * price).
        key = np.array([s[1] for s in states]) - fuel * price

        lo = i + 1
        hi = int(np.searchsorted(miles, miles[i] + max_range + _EPS, side="right"))

        # Option 1: fill the tank, then drive to any stop in range.
        best = int(np.argmin(key))
        fill_cost = key[best] + tank_gallons * price + stop_penalty
        back = (i, best, tank_gallons - fuel[best])
        for j in range(lo, hi):
            arrivals[j].append((tank_gallons - (miles[j] - miles[i]) / mpg, fill_cost, back))

        # Option 2: buy just enough to reach a later stop (or the destination) on empty.
        order = np.argsort(fuel, kind="stable")
        fuel_sorted = fuel[order]
        prefix_min = np.minimum.accumulate(key[order])
        prefix_arg = _running_argmin(key[order])

        def just_enough(need: np.ndarray):
            idx = np.searchsorted(fuel_sorted, need - _EPS, side="left") - 1  # states with fuel < need
            ok = idx >= 0
            cost = np.full(len(need), INF)
            cost[ok] = prefix_min[idx[ok]] + need[ok] * price + stop_penalty
            state = np.full(len(need), -1)
            state[ok] = order[prefix_arg[idx[ok]]]
            return cost, state

        if hi > lo:
            need = (miles[lo:hi] - miles[i]) / mpg
            cost, state = just_enough(need)
            for off in np.flatnonzero(cost < INF):
                j = lo + int(off)
                if cost[off] < empty_best[j][0] - _EPS:
                    s_idx = int(state[off])
                    empty_best[j] = (float(cost[off]), (i, s_idx, float(need[off] - fuel[s_idx])))

        to_end = route_miles - miles[i]
        if to_end <= max_range + _EPS:
            need_end = np.array([to_end / mpg])
            cost, state = just_enough(need_end)
            if cost[0] < final[0]:
                s_idx = int(state[0])
                final = (float(cost[0]), (i, s_idx, float(need_end[0] - fuel[s_idx])))

    if final[0] == INF:
        # Same feasibility as the greedy planner; let it produce the descriptive error.
        return plan_fuel_stops(stops, route_miles, tank_gallons, mpg, start_fuel_gallons)

    purchases: list[Purchase[T]] = []
    back = final[1]
    while back is not None:
        i, s_idx, gallons = back
        arrival_fuel, _, back = arrivals[i][s_idx]
        if gallons > _EPS:
            purchases.append(Purchase(stops[i], gallons, gallons * stops[i].price, max(0.0, arrival_fuel)))
    purchases.reverse()
    return _result(purchases, route_miles, mpg, 0.0)


def _running_argmin(values: np.ndarray) -> np.ndarray:
    """Index of the minimum of values[:i+1] for every i."""
    out = np.empty(len(values), dtype=int)
    best = 0
    for k in range(len(values)):
        if values[k] < values[best]:
            best = k
        out[k] = best
    return out


def _result(purchases, route_miles, mpg, fuel_left) -> FuelPlan:
    return FuelPlan(
        purchases=purchases,
        total_cost=sum(p.cost for p in purchases),
        total_gallons_purchased=sum(p.gallons for p in purchases),
        gallons_used=route_miles / mpg,
        fuel_at_destination=max(0.0, fuel_left),
    )


def _gap_error(from_mile: float, to_mile: float, max_range: float) -> NoFeasibleFuelPlan:
    return NoFeasibleFuelPlan(
        f"No fuel station is reachable between mile {from_mile:.0f} and mile {to_mile:.0f} "
        f"of the route (vehicle range {max_range:.0f} miles). Try a wider corridor_miles."
    )
