"""Central configuration and validation for network-quality alert thresholds."""

from copy import deepcopy


DEFAULT_NETWORK_THRESHOLDS = {
    "latency_ms": 100.0,
    "jitter_ms": 20.0,
    "packet_loss_percent": 2.0,
}

THRESHOLD_UNITS = {
    "latency_ms": "ms",
    "jitter_ms": "ms",
    "packet_loss_percent": "%",
}

THRESHOLD_RANGES = {
    "latency_ms": (0.0, 5000.0),
    "jitter_ms": (0.0, 1000.0),
    "packet_loss_percent": (0.0, 100.0),
}

_current_thresholds = deepcopy(DEFAULT_NETWORK_THRESHOLDS)


class InvalidNetworkThresholds(ValueError):
    pass


def get_default_thresholds():
    return deepcopy(DEFAULT_NETWORK_THRESHOLDS)


def get_network_thresholds():
    return deepcopy(_current_thresholds)


def validate_network_thresholds(values):
    if not isinstance(values, dict):
        raise InvalidNetworkThresholds("Threshold configuration must be a JSON object.")

    allowed = set(DEFAULT_NETWORK_THRESHOLDS)
    aliases = {
        "ping_ms": "latency_ms",
        "packet_loss": "packet_loss_percent",
    }
    normalized = {}

    for key, value in values.items():
        target = aliases.get(key, key)
        if target not in allowed:
            raise InvalidNetworkThresholds(
                f"Unsupported threshold '{key}'. Supported thresholds: "
                "latency_ms, jitter_ms, packet_loss_percent."
            )
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise InvalidNetworkThresholds(
                f"{target} must be a number measured in "
                f"{THRESHOLD_UNITS[target]}."
            )

        minimum, maximum = THRESHOLD_RANGES[target]
        numeric = float(value)
        if numeric != numeric or numeric in (float("inf"), float("-inf")):
            raise InvalidNetworkThresholds(f"{target} must be a finite number.")
        if numeric < minimum or numeric > maximum:
            raise InvalidNetworkThresholds(
                f"{target} must be between {minimum:g} and {maximum:g} "
                f"{THRESHOLD_UNITS[target]}."
            )
        normalized[target] = numeric

    missing = allowed - set(normalized)
    if missing:
        names = ", ".join(sorted(missing))
        raise InvalidNetworkThresholds(
            f"Missing required threshold(s): {names}."
        )

    return {
        "latency_ms": normalized["latency_ms"],
        "jitter_ms": normalized["jitter_ms"],
        "packet_loss_percent": normalized["packet_loss_percent"],
    }


def set_network_thresholds(values):
    global _current_thresholds
    _current_thresholds = validate_network_thresholds(values)
    return get_network_thresholds()


def reset_network_thresholds():
    return set_network_thresholds(get_default_thresholds())


def evaluate_network_alerts(metrics, thresholds=None):
    """Return active threshold alerts. Missing metrics never alert."""
    thresholds = thresholds or get_network_thresholds()
    alerts = []

    latency = metrics.get("ping_ms")
    if latency is not None and float(latency) > thresholds["latency_ms"]:
        alerts.append({
            "metric": "latency",
            "value": float(latency),
            "threshold": thresholds["latency_ms"],
            "unit": "ms",
            "message": (
                f"Latency {float(latency):g} ms exceeds the "
                f"{thresholds['latency_ms']:g} ms warning threshold."
            ),
        })

    jitter = metrics.get("jitter_ms")
    if jitter is not None and float(jitter) > thresholds["jitter_ms"]:
        alerts.append({
            "metric": "jitter",
            "value": float(jitter),
            "threshold": thresholds["jitter_ms"],
            "unit": "ms",
            "message": (
                f"Jitter {float(jitter):g} ms exceeds the "
                f"{thresholds['jitter_ms']:g} ms warning threshold."
            ),
        })

    loss = metrics.get("packet_loss")
    if loss is None:
        loss = metrics.get("packet_loss_percent")
    if loss is not None and float(loss) > thresholds["packet_loss_percent"]:
        alerts.append({
            "metric": "packet_loss",
            "value": float(loss),
            "threshold": thresholds["packet_loss_percent"],
            "unit": "%",
            "message": (
                f"Packet loss {float(loss):g}% exceeds the "
                f"{thresholds['packet_loss_percent']:g}% warning threshold."
            ),
        })

    return alerts
