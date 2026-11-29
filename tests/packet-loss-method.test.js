/**
 * The dashboard must say how packet loss was measured (issue #58).
 *
 * /api/network-quality returns method "icmp" (system ping) or "tcp" (TCP
 * connection probes, used when ping is unavailable). A TCP connection
 * failure rate must not be presented as ICMP packet loss.
 */

const test = require("node:test");
const assert = require("node:assert/strict");
const {
    describePacketLossMethod,
    normalizePacketLossMethod,
    resolveDashboardDisplayState,
    applyBackendMetrics,
    runBackendNetworkQualityTest,
    clearLiveMetrics,
    updateDashboard,
    getCurrentMetrics
} = require("../js/script.js");

const ICMP_RESPONSE = {
    target: "1.1.1.1",
    packets_sent: 10,
    packets_received: 9,
    packet_loss: 10.0,
    ping_ms: 20.5,
    jitter_ms: 1.2,
    status: "excellent",
    method: "icmp"
};

const TCP_RESPONSE = {
    ...ICMP_RESPONSE,
    packets_received: 8,
    packet_loss: 20.0,
    method: "tcp"
};

function fakeElement() {
    return { textContent: "", title: "", dataset: {} };
}

function withDashboardDom(callback) {
    const originalDocument = global.document;
    const elements = {};
    global.document = {
        getElementById: (id) => {
            // Only the elements this test reads exist; the dashboard
            // ignores ids that are missing.
            if (id === "packetLoss" || id === "packetLossMethod") {
                elements[id] = elements[id] || fakeElement();
                return elements[id];
            }
            return null;
        }
    };
    try {
        return callback(elements);
    } finally {
        global.document = originalDocument;
    }
}

function renderResponse(response) {
    return withDashboardDom((elements) => {
        clearLiveMetrics();
        applyBackendMetrics(response);
        updateDashboard();
        return {
            packetLoss: elements.packetLoss.textContent,
            label: elements.packetLossMethod.textContent,
            detail: elements.packetLossMethod.title,
            method: elements.packetLossMethod.dataset.method
        };
    });
}

// ------------------------------------------------------------
// Method description
// ------------------------------------------------------------

test("an ICMP measurement is labelled as ICMP ping", () => {
    const description = describePacketLossMethod("icmp");

    assert.equal(description.method, "icmp");
    assert.match(description.label, /ICMP ping/);
    assert.doesNotMatch(description.label, /not ICMP/);
});

test("a TCP measurement is not presented as ICMP packet loss", () => {
    const description = describePacketLossMethod("tcp");

    assert.equal(description.method, "tcp");
    assert.match(description.label, /TCP connection failures/);
    assert.match(description.label, /not ICMP packet loss/);
    assert.match(description.detail, /estimate/);
});

test("an unknown or missing method adds no label", () => {
    for (const method of [undefined, null, "", "udp", "ICMP", 5]) {
        assert.equal(normalizePacketLossMethod(method), null);
        assert.deepEqual(describePacketLossMethod(method), {
            method: null,
            label: "",
            detail: ""
        });
    }
});

// ------------------------------------------------------------
// Dashboard display state
// ------------------------------------------------------------

test("the display state carries the method for ICMP and TCP", () => {
    const icmp = resolveDashboardDisplayState({
        ping: 20,
        packetLoss: 0,
        packetLossMethod: "icmp"
    });
    const tcp = resolveDashboardDisplayState({
        ping: 20,
        packetLoss: 25,
        packetLossMethod: "tcp"
    });

    assert.equal(icmp.packetLossMethod.method, "icmp");
    assert.equal(tcp.packetLossMethod.method, "tcp");
    assert.notEqual(icmp.packetLossMethod.label, tcp.packetLossMethod.label);
});

test("no method is shown when there is no packet loss value", () => {
    for (const packetLoss of [null, undefined]) {
        const display = resolveDashboardDisplayState({
            packetLoss,
            packetLossMethod: "tcp"
        });
        assert.equal(display.packetLossMethod.label, "");
    }
});

test("offline state shows no measurement method", () => {
    const display = resolveDashboardDisplayState(
        { packetLoss: 5, packetLossMethod: "tcp" },
        { isOffline: true }
    );

    assert.equal(display.packetLoss, "Unavailable");
    assert.equal(display.packetLossMethod.label, "");
});

// ------------------------------------------------------------
// From the API response to the rendered dashboard
// ------------------------------------------------------------

test("an ICMP response renders its value with the ICMP label", () => {
    const rendered = renderResponse(ICMP_RESPONSE);

    assert.equal(rendered.packetLoss, "10.0");
    assert.equal(rendered.method, "icmp");
    assert.match(rendered.label, /ICMP ping/);
});

test("a TCP response renders its value labelled as TCP failures", () => {
    const rendered = renderResponse(TCP_RESPONSE);

    assert.equal(rendered.packetLoss, "20.0");
    assert.equal(rendered.method, "tcp");
    assert.match(rendered.label, /not ICMP packet loss/);
    assert.match(rendered.detail, /TCP connection attempts/);
});

test("a response without a method (older backend) adds no label", () => {
    const { method, ...legacy } = ICMP_RESPONSE;
    const rendered = renderResponse(legacy);

    assert.equal(rendered.packetLoss, "10.0");
    assert.equal(rendered.label, "");
    assert.equal(rendered.method, "");
});

test("a new measurement replaces the previous method label", () => {
    withDashboardDom((elements) => {
        clearLiveMetrics();
        applyBackendMetrics(TCP_RESPONSE);
        updateDashboard();
        assert.equal(elements.packetLossMethod.dataset.method, "tcp");

        applyBackendMetrics(ICMP_RESPONSE);
        updateDashboard();
        assert.equal(elements.packetLossMethod.dataset.method, "icmp");
        assert.doesNotMatch(
            elements.packetLossMethod.textContent,
            /not ICMP packet loss/
        );
    });
});

test("clearing live metrics also clears the method", () => {
    withDashboardDom((elements) => {
        applyBackendMetrics(TCP_RESPONSE);
        clearLiveMetrics();
        updateDashboard();

        assert.equal(getCurrentMetrics().packetLossMethod, null);
        assert.equal(elements.packetLossMethod.textContent, "");
    });
});

test("the method reaches the dashboard from the real API call", async () => {
    const originalFetch = global.fetch;

    try {
        for (const response of [ICMP_RESPONSE, TCP_RESPONSE]) {
            global.fetch = async () => ({
                ok: true,
                status: 200,
                json: async () => response
            });

            const data = await runBackendNetworkQualityTest();
            assert.equal(data.method, response.method);

            const rendered = withDashboardDom((elements) => {
                clearLiveMetrics();
                applyBackendMetrics(data);
                updateDashboard();
                return elements.packetLossMethod.dataset.method;
            });
            assert.equal(rendered, response.method);
        }
    } finally {
        global.fetch = originalFetch;
    }
});

test("diagnostic profile results carry the method too", () => {
    // Profile responses mirror the top-level "method" (see
    // build_profile_result), so the same display logic applies.
    const rendered = renderResponse({
        ...TCP_RESPONSE,
        checks: { packet_loss: { status: "ok" } },
        result_status: "complete"
    });

    assert.equal(rendered.method, "tcp");
});
