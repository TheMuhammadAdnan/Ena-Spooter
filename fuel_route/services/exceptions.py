class RoutePlanningError(Exception):
    """Base class for errors that map to a client-facing API response."""

    status_code = 400
    code = "route_planning_error"

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class LocationNotFound(RoutePlanningError):
    status_code = 422
    code = "location_not_found"


class LocationOutsideUSA(RoutePlanningError):
    status_code = 422
    code = "location_outside_usa"


class RouteNotFound(RoutePlanningError):
    status_code = 422
    code = "route_not_found"


class NoFeasibleFuelPlan(RoutePlanningError):
    status_code = 422
    code = "no_feasible_fuel_plan"


class UpstreamServiceError(RoutePlanningError):
    status_code = 502
    code = "upstream_service_error"
