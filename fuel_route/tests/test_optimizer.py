from django.test import SimpleTestCase

from fuel_route.services.exceptions import NoFeasibleFuelPlan
from fuel_route.services.optimizer import Stop, plan_fuel_stops, plan_with_stop_penalty

TANK, MPG = 50.0, 10.0  # 500-mile range


def stops(*pairs):
    return [Stop(mile, price, f"s{mile}") for mile, price in pairs]


def brute_force_cost(stop_list, route_miles, start_fuel, penalty=0.0):
    """Exhaustive DP over (stop, whole-gallon fuel level).

    Exact when stops sit on multiples of 10 miles (all fuel amounts are whole gallons).
    """
    levels = [x * 1.0 for x in range(0, int(TANK) + 1)]
    best = {(0.0, min(start_fuel, TANK)): 0.0}  # (position, fuel) -> cost
    points = [(s.mile, s.price) for s in stop_list] + [(route_miles, None)]
    for mile, price in points:
        nxt = {}
        for (pos, fuel), cost in best.items():
            f = fuel - (mile - pos) / MPG
            if f < -1e-9:
                continue
            f = max(f, 0.0)
            if price is None:
                nxt[(mile, 0.0)] = min(nxt.get((mile, 0.0), float("inf")), cost)
                continue
            for level in [f] + [lv for lv in levels if lv > f]:
                c = cost + (level - f) * price + (penalty if level > f + 1e-9 else 0.0)
                key = (mile, round(level, 6))
                if c < nxt.get(key, float("inf")):
                    nxt[key] = c
        best = nxt
    return min(best.values()) if best else None


def assert_valid_plan(tc, plan, route_miles, start_fuel):
    """The tank never runs dry or overflows, and purchases follow the route order."""
    fuel, pos = start_fuel, 0.0
    for p in plan.purchases:
        tc.assertGreaterEqual(p.stop.mile, pos)
        fuel -= (p.stop.mile - pos) / MPG
        tc.assertGreaterEqual(fuel, -1e-9)
        tc.assertAlmostEqual(fuel, p.fuel_on_arrival, places=6)
        fuel += p.gallons
        tc.assertLessEqual(fuel, TANK + 1e-9)
        pos = p.stop.mile
    tc.assertGreaterEqual(fuel - (route_miles - pos) / MPG, -1e-9)


class OptimizerTests(SimpleTestCase):
    def test_short_trip_needs_no_fuel(self):
        plan = plan_fuel_stops(stops((100, 3.0)), 400, TANK, MPG, TANK)
        self.assertEqual(plan.purchases, [])
        self.assertEqual(plan.total_cost, 0)
        self.assertAlmostEqual(plan.fuel_at_destination, 10)

    def test_buys_only_what_is_needed_to_arrive(self):
        plan = plan_fuel_stops(stops((400, 3.0)), 700, TANK, MPG, TANK)
        self.assertEqual(len(plan.purchases), 1)
        # Arrive with 10 gal, need 30 gal for the last 300 miles.
        self.assertAlmostEqual(plan.purchases[0].gallons, 20)
        self.assertAlmostEqual(plan.total_cost, 60)
        self.assertAlmostEqual(plan.fuel_at_destination, 0)

    def test_skips_expensive_station_for_cheaper_one_in_range(self):
        plan = plan_fuel_stops(stops((300, 5.0), (450, 3.0)), 900, TANK, MPG, TANK)
        self.assertEqual([p.stop.mile for p in plan.purchases], [450])
        self.assertAlmostEqual(plan.total_cost, 40 * 3.0)  # arrive with 5 gal, need 45

    def test_fills_up_at_cheap_station_before_expensive_stretch(self):
        plan = plan_fuel_stops(stops((100, 2.0), (500, 6.0)), 1000, TANK, MPG, TANK)
        first = plan.purchases[0]
        self.assertEqual(first.stop.mile, 100)
        self.assertAlmostEqual(first.gallons, 10)  # top up to full at the cheap one
        self.assertAlmostEqual(plan.purchases[1].gallons, 40)  # 10 gal left, 500 miles to go

    def test_infeasible_gap_raises(self):
        with self.assertRaises(NoFeasibleFuelPlan):
            plan_fuel_stops(stops((400, 3.0), (1000, 3.0)), 1200, TANK, MPG, TANK)

    def test_empty_start_requires_station_at_start(self):
        plan = plan_fuel_stops(stops((0, 3.0), (300, 2.0)), 600, TANK, MPG, 0)
        self.assertAlmostEqual(plan.total_gallons_purchased, 60)
        self.assertAlmostEqual(plan.total_cost, 30 * 3.0 + 30 * 2.0)

    def test_matches_brute_force_on_random_instances(self):
        import random

        rng = random.Random(42)
        for _ in range(150):
            route = rng.choice([600, 900, 1300, 1800])
            miles = sorted(rng.sample(range(10, route, 10), k=rng.randint(4, 12)))
            stop_list = stops(*[(m, round(rng.uniform(2.5, 4.5), 2)) for m in miles])
            start_fuel = rng.choice([TANK, 25.0, 10.0])
            try:
                plan = plan_fuel_stops(stop_list, route, TANK, MPG, start_fuel)
            except NoFeasibleFuelPlan:
                self.assertIsNone(brute_force_cost(stop_list, route, start_fuel))
                continue
            expected = brute_force_cost(stop_list, route, start_fuel)
            self.assertIsNotNone(expected)
            self.assertAlmostEqual(plan.total_cost, expected, places=6)
            self.assertAlmostEqual(plan.total_gallons_purchased + start_fuel - plan.fuel_at_destination,
                                   route / MPG, places=6)
            assert_valid_plan(self, plan, route, start_fuel)

    def test_never_runs_dry(self):
        stop_list = stops(*[(m, 3.0 + (m % 7) / 10) for m in range(50, 2500, 120)])
        plan = plan_fuel_stops(stop_list, 2500, TANK, MPG, TANK)
        assert_valid_plan(self, plan, 2500, TANK)



class StopPenaltyTests(SimpleTestCase):
    def test_penalty_removes_tiny_top_up(self):
        # Pure optimum: arrive at mile 400 with 10 gal, buy 2 gal at $3.00 just to reach
        # the $2.99 station at mile 520, then buy 38 gal there ($119.62, 2 stops).
        stop_list = stops((400, 3.00), (520, 2.99))
        pure = plan_fuel_stops(stop_list, 900, TANK, MPG, TANK)
        self.assertEqual([round(p.gallons, 6) for p in pure.purchases], [2, 38])
        # Skipping the second stop costs only $0.38 more, less than the $5 penalty.
        practical = plan_with_stop_penalty(stop_list, 900, TANK, MPG, TANK, stop_penalty=5)
        self.assertEqual([(p.stop.mile, round(p.gallons, 6)) for p in practical.purchases], [(400, 40)])
        self.assertAlmostEqual(practical.total_cost - pure.total_cost, 0.38)
        assert_valid_plan(self, practical, 900, TANK)

    def test_zero_penalty_is_pure_optimum(self):
        stop_list = stops((400, 3.00), (520, 2.99))
        self.assertEqual(plan_with_stop_penalty(stop_list, 900, TANK, MPG, TANK, 0),
                         plan_fuel_stops(stop_list, 900, TANK, MPG, TANK))

    def test_penalty_never_breaks_feasibility(self):
        import random

        rng = random.Random(7)
        for _ in range(50):
            miles = sorted(rng.sample(range(10, 2000, 5), k=40))
            stop_list = stops(*[(m, round(rng.uniform(2.8, 3.4), 3)) for m in miles])
            try:
                pure = plan_fuel_stops(stop_list, 2000, TANK, MPG, TANK)
            except NoFeasibleFuelPlan:
                continue
            plan = plan_with_stop_penalty(stop_list, 2000, TANK, MPG, TANK, 10)
            assert_valid_plan(self, plan, 2000, TANK)
            self.assertLessEqual(len(plan.purchases), len(pure.purchases))
            self.assertLessEqual(plan.total_cost + 10 * len(plan.purchases),
                                 pure.total_cost + 10 * len(pure.purchases) + 1e-9)


class StopPenaltyOptimalityTests(SimpleTestCase):
    def test_matches_brute_force_with_penalty(self):
        import random

        rng = random.Random(1234)
        checked = 0
        for _ in range(150):
            route = rng.choice([600, 900, 1300])
            miles = sorted(rng.sample(range(10, route, 10), k=rng.randint(4, 12)))
            stop_list = stops(*[(m, round(rng.uniform(2.5, 4.5), 2)) for m in miles])
            start_fuel = rng.choice([TANK, 25.0, 10.0])
            penalty = rng.choice([1.0, 5.0, 10.0, 25.0])
            expected = brute_force_cost(stop_list, route, start_fuel, penalty)
            if expected is None:
                with self.assertRaises(NoFeasibleFuelPlan):
                    plan_with_stop_penalty(stop_list, route, TANK, MPG, start_fuel, penalty)
                continue
            plan = plan_with_stop_penalty(stop_list, route, TANK, MPG, start_fuel, penalty)
            assert_valid_plan(self, plan, route, start_fuel)
            self.assertAlmostEqual(plan.total_cost + penalty * len(plan.purchases), expected, places=6)
            checked += 1
        self.assertGreater(checked, 50)

    def test_no_stop_needed(self):
        plan = plan_with_stop_penalty(stops((100, 3.0)), 300, TANK, MPG, TANK, 10)
        self.assertEqual(plan.purchases, [])
        self.assertAlmostEqual(plan.fuel_at_destination, 20)
