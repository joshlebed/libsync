const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const factory = vm.runInNewContext(
  fs.readFileSync("src/libsync/registry.js", "utf8") + "\ncommandRegistry",
);
const registry = () => factory(require("tinykeys"));

function key(mod, overrides = {}) {
  return {
    key: "z",
    code: "KeyZ",
    getModifierState: (k) => k === mod,
    preventDefault() {
      this.defaultPrevented = true;
    },
    ...overrides,
  };
}

test("buttons and shortcuts share command eligibility, evaluated when invoked", () => {
  const actions = registry();
  let enabled = true,
    count = 0;
  actions.add({
    id: "undo",
    title: "Undo",
    shortcut: "Mod+Z",
    available: () => enabled,
    run: () => count++,
  });
  assert.equal(actions.available().length, 1);
  assert.equal(actions.run("undo"), true);
  for (const mod of ["Meta", "Control"]) {
    const e = key(mod);
    assert.equal(actions.keyboard(e), true);
    assert.ok(e.defaultPrevented);
  }
  enabled = false;
  assert.equal(actions.available().length, 0);
  assert.equal(actions.run("undo"), false);
  assert.equal(actions.keyboard(key("Control")), false);
  assert.equal(count, 3);
});
test("scope, composition, held keys and competing handlers", () => {
  const actions = registry();
  let count = 0;
  actions.add({
    id: "save",
    title: "Save",
    shortcut: "Mod+Z",
    accepts: (e) => e.target !== "input",
    run: () => count++,
  });
  for (const attrs of [
    { isComposing: true },
    { target: "input" },
    { defaultPrevented: true },
  ]) {
    assert.equal(actions.keyboard(key("Meta", attrs)), false);
  }
  assert.equal(actions.keyboard(key("Meta", { repeat: true })), true);
  assert.equal(count, 0);
  assert.throws(
    () => actions.add({ id: "save", run: () => {} }),
    /Duplicate command/,
  );
  assert.throws(
    () => actions.add({ id: "another", shortcut: "Control+z", run: () => {} }),
    /Duplicate shortcut/,
  );
});
