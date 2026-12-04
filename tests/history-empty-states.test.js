/**
 * Tests for the network-history empty / loading / error states
 * (Issue #142).
 *
 * The history section must keep its three states visually and
 * semantically distinct:
 * 1. Empty with nothing saved yet ("no-records") is different
 *    from empty because the active filters hide every record
 *    ("filtered") — each gets its own message and next action.
 * 2. While a history request is in flight, a distinct loading
 *    state is shown and any stale empty/error result is hidden.
 * 3. A failed request shows the error state with a "Try again"
 *    action, never the empty state.
 *
 * No fake or placeholder measurements are ever presented as
 * real data: the empty states are text plus actions only.
 *
 * The pure resolvers are tested directly; the DOM behaviour is
 * tested by driving the real loadNetworkHistory() and
 * setupButtons() against a stubbed DOM and a stubbed fetch,
 * following the pattern of tests/run-test-loading-state.test.js.
 */

const test = require("node:test");
const assert = require("node:assert/strict");

const {
    historyFiltersActive,
    resolveHistoryEmptyState,
    loadNetworkHistory,
    setupButtons
} = require("../js/script.js");

/* ─── Minimal DOM stub ──────────────────────────────────── */

function createElement(tagName = "div") {
    const classes = new Set();
    const attributes = {};
    const listeners = {};
    const children = [];

    const element = {
        tagName: tagName.toUpperCase(),
        textContent: "",
        value: "",
        hidden: false,
        checked: false,
        disabled: false,
        indeterminate: false,
        type: "",
        className: "",
        dataset: {},
        style: {},
        children,
        clicked: false,
        classList: {
            add: (...names) => {
                names.forEach((name) => classes.add(name));
            },
            remove: (...names) => {
                names.forEach((name) => classes.delete(name));
            },
            toggle: (name, force) => {
                if (force === undefined) {
                    if (classes.has(name)) classes.delete(name);
                    else classes.add(name);
                } else if (force) {
                    classes.add(name);
                } else {
                    classes.delete(name);
                }
            },
            contains: (name) => classes.has(name)
        },
        setAttribute: (name, value) => {
            attributes[name] = String(value);
        },
        getAttribute: (name) => {
            return Object.prototype.hasOwnProperty.call(attributes, name)
                ? attributes[name]
                : null;
        },
        removeAttribute: (name) => {
            delete attributes[name];
        },
        addEventListener: (type, handler) => {
            if (!listeners[type]) listeners[type] = [];
            listeners[type].push(handler);
        },
        fire: (type, event = {}) => {
            (listeners[type] || []).forEach((handler) => handler(event));
        },
        appendChild: (child) => {
            children.push(child);
            return child;
        },
        append: (...nodes) => {
            nodes.forEach((node) => children.push(node));
        },
        replaceChildren: (...nodes) => {
            children.length = 0;
            nodes.forEach((node) => children.push(node));
        },
        // Records the click only; it does not dispatch listeners,
        // so a test can assert that a control was activated
        // without running the control's own handler.
        click: () => {
            element.clicked = true;
        }
    };

    return element;
}

function createDocument() {
    const byId = new Map();

    return {
        register(id) {
            const element = createElement();
            byId.set(id, element);
            return element;
        },
        getElementById(id) {
            return byId.get(id) || null;
        },
        createElement(tagName) {
            return createElement(tagName);
        }
    };
}

const HISTORY_ELEMENT_IDS = [
    "history",
    "historyRange",
    "historyStartDate",
    "historyEndDate",
    "historyMinScore",
    "historyMaxScore",
    "historyMetric",
    "historyFilterMessage",
    "historyLoadingState",
    "historyEmptyState",
    "historyEmptyStateText",
    "historyEmptyRunTest",
    "historyEmptyClearFilters",
    "historyErrorState",
    "historyErrorRetry",
    "historyChartContainer",
    "historyRecordsList",
    "selectedHistoryCount",
    "deleteSelectedHistory",
    "selectAllHistoryRecords",
    "averageSpeed",
    "averagePing",
    "peakSpeed",
    "downtime",
    "startTest"
];

function installDom() {
    const doc = createDocument();
    HISTORY_ELEMENT_IDS.forEach((id) => doc.register(id));
    doc.getElementById("historyRange").value = "recent";
    doc.getElementById("historyMetric").value = "all";
    // Mirror the real page's initial HTML: the loading, empty,
    // and error states and the Clear filters action all start
    // hidden; the chart container starts visible.
    doc.getElementById("historyLoadingState").hidden = true;
    doc.getElementById("historyEmptyState").hidden = true;
    doc.getElementById("historyErrorState").hidden = true;
    doc.getElementById("historyEmptyClearFilters").hidden = true;
    global.document = doc;
    return doc;
}

function flush() {
    return new Promise((resolve) => {
        setImmediate(() => setImmediate(() => setImmediate(resolve)));
    });
}

const sampleRecord = {
    id: 1,
    timestamp: new Date().toISOString(),
    connectivity_score: 82,
    download_mbps: 54.2,
    upload_mbps: 21.5,
    ping_ms: 14,
    jitter_ms: 2,
    packet_loss: 0,
    network_type: "Wi-Fi"
};

/* ─── Pure resolvers ────────────────────────────────────── */

test("historyFiltersActive: default view counts as unfiltered", () => {
    assert.equal(historyFiltersActive(), false);
    assert.equal(historyFiltersActive({}), false);
    assert.equal(historyFiltersActive({ range: "recent" }), false);
    assert.equal(historyFiltersActive({ range: "all" }), false);
    assert.equal(
        historyFiltersActive({
            range: "recent",
            startDate: "",
            endDate: "",
            minScore: null,
            maxScore: null
        }),
        false
    );
});

test("historyFiltersActive: date and score filters count", () => {
    assert.equal(
        historyFiltersActive({ startDate: "2026-12-01" }),
        true
    );
    assert.equal(
        historyFiltersActive({ endDate: "2026-12-03" }),
        true
    );
    assert.equal(historyFiltersActive({ minScore: "50" }), true);
    assert.equal(historyFiltersActive({ minScore: 0 }), true);
    assert.equal(historyFiltersActive({ maxScore: 100 }), true);
});

test("historyFiltersActive: narrowed time windows count", () => {
    assert.equal(historyFiltersActive({ range: "1h" }), true);
    assert.equal(historyFiltersActive({ range: "24h" }), true);
    assert.equal(historyFiltersActive({ range: "7d" }), true);
});

test("resolveHistoryEmptyState: no filters means no records yet", () => {
    const resolved = resolveHistoryEmptyState({});

    assert.equal(resolved.variant, "no-records");
    assert.match(resolved.message, /No recent network history yet/);
    assert.match(resolved.message, /Run a network test/);
    assert.equal(resolved.showRunTest, true);
    assert.equal(resolved.showClearFilters, false);
});

test("resolveHistoryEmptyState: active filters mean filtered empty", () => {
    const resolved = resolveHistoryEmptyState({
        startDate: "2026-12-01"
    });

    assert.equal(resolved.variant, "filtered");
    assert.equal(
        resolved.message,
        "No network history records match the selected filters."
    );
    assert.equal(resolved.showRunTest, false);
    assert.equal(resolved.showClearFilters, true);
});

test("resolveHistoryEmptyState: narrowed range means filtered empty", () => {
    const resolved = resolveHistoryEmptyState({ range: "24h" });

    assert.equal(resolved.variant, "filtered");
    assert.equal(resolved.showClearFilters, true);
});

/* ─── loadNetworkHistory states ─────────────────────────── */

test("empty history with default filters shows the no-records state", async () => {
    const doc = installDom();
    const originalFetch = global.fetch;
    global.fetch = async () => ({
        ok: true,
        status: 200,
        json: async () => []
    });

    try {
        await loadNetworkHistory();

        assert.equal(
            doc.getElementById("historyEmptyState").hidden,
            false
        );
        assert.match(
            doc.getElementById("historyEmptyStateText").textContent,
            /No recent network history yet/
        );
        assert.equal(
            doc.getElementById("historyEmptyRunTest").hidden,
            false
        );
        assert.equal(
            doc.getElementById("historyEmptyClearFilters").hidden,
            true
        );
        assert.equal(
            doc.getElementById("historyErrorState").hidden,
            true
        );
        assert.equal(
            doc.getElementById("historyLoadingState").hidden,
            true
        );
        assert.equal(
            doc.getElementById("historyChartContainer").hidden,
            true
        );
        assert.equal(
            doc.getElementById("historyFilterMessage").textContent,
            ""
        );
        assert.equal(
            doc.getElementById("history").getAttribute("aria-busy"),
            null
        );
    } finally {
        global.fetch = originalFetch;
        delete global.document;
    }
});

test("empty history with an active filter shows the filtered state", async () => {
    const doc = installDom();
    doc.getElementById("historyStartDate").value = "2026-12-01";
    const originalFetch = global.fetch;
    global.fetch = async () => ({
        ok: true,
        status: 200,
        json: async () => []
    });

    try {
        await loadNetworkHistory();

        assert.equal(
            doc.getElementById("historyEmptyState").hidden,
            false
        );
        assert.equal(
            doc.getElementById("historyEmptyStateText").textContent,
            "No network history records match the selected filters."
        );
        assert.equal(
            doc.getElementById("historyEmptyRunTest").hidden,
            true
        );
        assert.equal(
            doc.getElementById("historyEmptyClearFilters").hidden,
            false
        );
        assert.equal(
            doc.getElementById("historyErrorState").hidden,
            true
        );
    } finally {
        global.fetch = originalFetch;
        delete global.document;
    }
});

test("loading state shows while the request is in flight and hides stale states", async () => {
    const doc = installDom();
    const originalFetch = global.fetch;

    // First, a failed load leaves the error state visible.
    global.fetch = async () => ({
        ok: false,
        status: 503,
        json: async () => ({ detail: "History service unavailable" })
    });

    try {
        await loadNetworkHistory();
        assert.equal(
            doc.getElementById("historyErrorState").hidden,
            false
        );

        // Then a new request starts: the stale error must hide
        // and the distinct loading state must show instead.
        let resolveFetch;
        global.fetch = () =>
            new Promise((resolve) => {
                resolveFetch = resolve;
            });

        const pending = loadNetworkHistory();

        assert.equal(
            doc.getElementById("historyLoadingState").hidden,
            false
        );
        assert.equal(
            doc.getElementById("historyEmptyState").hidden,
            true
        );
        assert.equal(
            doc.getElementById("historyErrorState").hidden,
            true
        );
        assert.equal(
            doc.getElementById("history").getAttribute("aria-busy"),
            "true"
        );

        resolveFetch({
            ok: true,
            status: 200,
            json: async () => []
        });
        await pending;

        assert.equal(
            doc.getElementById("historyLoadingState").hidden,
            true
        );
        assert.equal(
            doc.getElementById("history").getAttribute("aria-busy"),
            null
        );
        assert.equal(
            doc.getElementById("historyEmptyState").hidden,
            false
        );
    } finally {
        global.fetch = originalFetch;
        delete global.document;
    }
});

test("a failed history request shows the error state, never the empty state", async () => {
    const doc = installDom();
    const originalFetch = global.fetch;
    global.fetch = async () => ({
        ok: false,
        status: 503,
        json: async () => ({ detail: "History service unavailable" })
    });

    try {
        await loadNetworkHistory();

        assert.equal(
            doc.getElementById("historyErrorState").hidden,
            false
        );
        assert.equal(
            doc.getElementById("historyEmptyState").hidden,
            true
        );
        assert.equal(
            doc.getElementById("historyLoadingState").hidden,
            true
        );
        assert.equal(
            doc.getElementById("historyChartContainer").hidden,
            true
        );
        assert.equal(
            doc.getElementById("historyFilterMessage").textContent,
            ""
        );
    } finally {
        global.fetch = originalFetch;
        delete global.document;
    }
});

test("populated history keeps the existing behaviour: chart visible, states hidden", async () => {
    const doc = installDom();
    const originalFetch = global.fetch;
    global.fetch = async () => ({
        ok: true,
        status: 200,
        json: async () => [sampleRecord]
    });

    try {
        await loadNetworkHistory();

        assert.equal(
            doc.getElementById("historyChartContainer").hidden,
            false
        );
        assert.equal(
            doc.getElementById("historyEmptyState").hidden,
            true
        );
        assert.equal(
            doc.getElementById("historyErrorState").hidden,
            true
        );
        assert.equal(
            doc.getElementById("historyLoadingState").hidden,
            true
        );
        assert.match(
            doc.getElementById("historyFilterMessage").textContent,
            /Showing 1 matching network record/
        );
    } finally {
        global.fetch = originalFetch;
        delete global.document;
    }
});

test("a validation failure never shows the loading state", async () => {
    const doc = installDom();
    doc.getElementById("historyStartDate").value = "2026-13-40";
    const originalFetch = global.fetch;
    let fetchCalls = 0;
    global.fetch = async () => {
        fetchCalls += 1;
        return { ok: true, status: 200, json: async () => [] };
    };

    try {
        await loadNetworkHistory();

        assert.equal(fetchCalls, 0);
        assert.equal(
            doc.getElementById("historyLoadingState").hidden,
            true
        );
        assert.match(
            doc.getElementById("historyFilterMessage").textContent,
            /valid dates/
        );
    } finally {
        global.fetch = originalFetch;
        delete global.document;
    }
});

/* ─── Next-action wiring ────────────────────────────────── */

test("Run a network test activates the dashboard Start Test control", () => {
    const doc = installDom();
    setupButtons();

    doc.getElementById("historyEmptyRunTest").fire("click");

    assert.equal(doc.getElementById("startTest").clicked, true);
    delete global.document;
});

test("Try again re-runs the failed history request", async () => {
    const doc = installDom();
    const originalFetch = global.fetch;
    let fetchCalls = 0;
    global.fetch = async () => {
        fetchCalls += 1;
        return { ok: true, status: 200, json: async () => [] };
    };

    try {
        setupButtons();
        doc.getElementById("historyErrorRetry").fire("click");
        await flush();

        assert.equal(fetchCalls, 1);
    } finally {
        global.fetch = originalFetch;
        delete global.document;
    }
});

test("Clear filters resets the inputs and reloads unfiltered history", async () => {
    const doc = installDom();
    doc.getElementById("historyStartDate").value = "2026-12-01";
    doc.getElementById("historyMinScore").value = "50";
    doc.getElementById("historyRange").value = "24h";
    const originalFetch = global.fetch;
    let fetchCalls = 0;
    let lastUrl = "";
    global.fetch = async (url) => {
        fetchCalls += 1;
        lastUrl = String(url);
        return { ok: true, status: 200, json: async () => [] };
    };

    try {
        setupButtons();
        doc.getElementById("historyEmptyClearFilters").fire("click");
        await flush();

        assert.equal(
            doc.getElementById("historyStartDate").value,
            ""
        );
        assert.equal(
            doc.getElementById("historyMinScore").value,
            ""
        );
        assert.equal(doc.getElementById("historyRange").value, "all");
        assert.equal(fetchCalls, 1);
        assert.match(lastUrl, /range=all/);
        assert.doesNotMatch(lastUrl, /start_date/);
    } finally {
        global.fetch = originalFetch;
        delete global.document;
    }
});
