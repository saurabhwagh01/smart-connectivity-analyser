# Dashboard keyboard accessibility

The dashboard uses native HTML controls for its interactive UI: buttons, labelled form
controls, native `select` elements, and `details/summary` disclosures. Destructive
confirmation prompts use the browser's native `window.confirm` dialog rather than a
custom dialog, so the browser retains responsibility for keyboard operation, focus
containment, and returning focus to the invoking control.

## Automated verification

Run:

```bash
node --test tests/keyboard-focus-styles.test.js
```

The test checks the shared `:focus-visible` rules for standard form controls and
ARIA-interactive controls, the forced-colors focus treatment, and the skip-link and
native disclosure structure.

## Manual keyboard verification

1. Reload the dashboard and press `Tab`. Confirm the **Skip to main content** link
   appears with a visible focus indicator.
2. Press `Enter` on the skip link. Confirm focus moves to the main dashboard content.
3. Continue with `Tab` and `Shift+Tab`. Confirm focus follows the visual reading order
   and every focused control has a visible outline.
4. Operate buttons with `Enter` or `Space`; operate native selects with the keyboard
   (arrow keys, then `Enter`); operate the history disclosure with `Enter` or `Space`.
5. Trigger a history deletion or retention confirmation. Confirm the browser's native
   confirmation prompt can be accepted with `Enter` and dismissed with `Escape`.
   Confirm focus returns to the invoking dashboard control.
6. Repeat with Windows High Contrast / forced-colors enabled and verify the focus
   outline remains visible.

No positive `tabindex` values or custom keyboard emulation are needed: native controls
retain their standard browser keyboard behavior.
