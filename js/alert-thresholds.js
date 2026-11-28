/* Shared defaults and validation for configurable network alerts. */

const DEFAULT_ALERT_THRESHOLDS = Object.freeze({
    latency_ms: 100,
    jitter_ms: 20,
    packet_loss_percent: 2
});

function validateAlertThresholds(values) {
    if (!values || typeof values !== "object" || Array.isArray(values)) {
        throw new Error("Threshold configuration must be an object.");
    }

    const normalized = {
        latency_ms: values.latency_ms ?? values.ping_ms,
        jitter_ms: values.jitter_ms,
        packet_loss_percent: values.packet_loss_percent ?? values.packet_loss
    };
    const ranges = {
        latency_ms: [0, 5000, "ms"],
        jitter_ms: [0, 1000, "ms"],
        packet_loss_percent: [0, 100, "%"]
    };

    for (const [name, raw] of Object.entries(normalized)) {
        if (typeof raw !== "number" || !Number.isFinite(raw)) {
            throw new Error(`${name} must be a finite number measured in ${ranges[name][2]}.`);
        }
        const [minimum, maximum] = ranges[name];
        if (raw < minimum || raw > maximum) {
            throw new Error(`${name} must be between ${minimum} and ${maximum} ${ranges[name][2]}.`);
        }
    }

    return normalized;
}

function evaluateNetworkAlerts(metrics, thresholds = DEFAULT_ALERT_THRESHOLDS) {
    const config = validateAlertThresholds(thresholds);
    const alerts = [];
    const latency = metrics?.ping_ms ?? metrics?.ping;
    const jitter = metrics?.jitter_ms ?? metrics?.jitter;
    const loss = metrics?.packet_loss_percent ?? metrics?.packet_loss;

    if (typeof latency === "number" && Number.isFinite(latency) && latency > config.latency_ms) {
        alerts.push(`Latency ${latency} ms exceeds the ${config.latency_ms} ms warning threshold.`);
    }
    if (typeof jitter === "number" && Number.isFinite(jitter) && jitter > config.jitter_ms) {
        alerts.push(`Jitter ${jitter} ms exceeds the ${config.jitter_ms} ms warning threshold.`);
    }
    if (typeof loss === "number" && Number.isFinite(loss) && loss > config.packet_loss_percent) {
        alerts.push(`Packet loss ${loss}% exceeds the ${config.packet_loss_percent}% warning threshold.`);
    }

    return alerts;
}

if (typeof globalThis !== "undefined") {
    globalThis.DEFAULT_ALERT_THRESHOLDS = DEFAULT_ALERT_THRESHOLDS;
    globalThis.validateAlertThresholds = validateAlertThresholds;
    globalThis.evaluateNetworkAlerts = evaluateNetworkAlerts;
}

if (typeof module !== "undefined" && module.exports) {
    module.exports = {
        DEFAULT_ALERT_THRESHOLDS,
        validateAlertThresholds,
        evaluateNetworkAlerts
    };
}
