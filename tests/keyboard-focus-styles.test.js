const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const root = path.join(__dirname, "..");
const html = fs.readFileSync(path.join(root, "index.html"), "utf8");
const css = fs.readFileSync(path.join(root, "css", "style.css"), "utf8");

test("keyboard focus indicators cover form and ARIA interactive controls", () => {
    for (const selector of [
        "a:focus-visible",
        "button:focus-visible",
        "select:focus-visible",
        "input:focus-visible",
        "textarea:focus-visible",
        "summary:focus-visible",
        '[role="button"]:focus-visible',
        '[role="menuitem"]:focus-visible',
        '[role="tab"]:focus-visible',
        '[role="switch"]:focus-visible'
    ]) {
        assert.ok(css.includes(selector), `Missing focus indicator for ${selector}`);
    }
});

test("focus indicators remain visible in forced-colors mode", () => {
    assert.match(css, /@media\s*\(forced-colors:\s*active\)/);
    assert.match(css, /outline:\s*2px\s+solid\s+Highlight/);
});

test("dashboard keeps native keyboard-operable disclosure and skip navigation", () => {
    assert.match(html, /<a href="#main-content" class="skip-link">Skip to main content<\/a>/);
    assert.match(html, /<details[\s\S]*?<summary[\s\S]*?>/);
    assert.match(html, /id="main-content" tabindex="-1"/);
});
