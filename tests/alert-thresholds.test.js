const { describe, test } = require("node:test");
const assert = require("node:assert/strict");

const {
    DEFAULT_ALERT_THRESHOLDS,
    validateAlertThresholds,
    evaluateNetworkAlerts
} = require("../js/alert-thresholds.js");

describe("network alert thresholds", () => {
    test("provides safe defaults", () => {
        assert.deepEqual(DEFAULT_ALERT_THRESHOLDS, {
            latency_ms: 100,
            jitter_ms: 20,
            packet_loss_percent: 2
        });
    });

    test("accepts custom values", () => {
        assert.deepEqual(validateAlertThresholds({
            latency_ms: 75,
            jitter_ms: 12,
            packet_loss_percent: 1.5
        }), {
            latency_ms: 75,
            jitter_ms: 12,
            packet_loss_percent: 1.5
        });
    });

    test("rejects invalid ranges and units", () => {
        assert.throws(
            () => validateAlertThresholds({
                latency_ms: "100ms",
                jitter_ms: 20,
                packet_loss_percent: 2
            }),
            /finite number/
        );
        assert.throws(
            () => validateAlertThresholds({
                latency_ms: 5001,
                jitter_ms: 20,
                packet_loss_percent: 2
            }),
            /between/
        );
    });

    test("missing metrics do not trigger alerts", () => {
        assert.deepEqual(evaluateNetworkAlerts({
            ping_ms: null,
            jitter_ms: null,
            packet_loss: null
        }), []);
    });

    test("custom values produce matching explanations", () => {
        const alerts = evaluateNetworkAlerts({
            ping_ms: 80,
            jitter_ms: 15,
            packet_loss: 3
        }, {
            latency_ms: 50,
            jitter_ms: 10,
            packet_loss_percent: 2
        });
        assert.equal(alerts.length, 3);
        assert.match(alerts[0], /Latency/);
        assert.match(alerts[1], /Jitter/);
        assert.match(alerts[2], /Packet loss/);
    });
});
