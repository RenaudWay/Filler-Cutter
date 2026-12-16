// Start screen rules with no page parts in them (tests/test_app_web_hint.py runs them in Node).
"use strict";

// Show details and Try again stay pressed (no shadow) for two seconds after a click.
const HOLD_MS = 2000;
const holds = label => label === "Show details" || label === "Try again";


// The Folder list: new folders first, then the interviews in the slots, to run again.
function folderChoices(newFolders, slots) {
  const fresh = newFolders.slice();
  const again = slots.filter(Boolean).map(s => s.name).filter(n => !fresh.includes(n));
  return {fresh, again};
}
