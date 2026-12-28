const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const model = vm.runInNewContext(
  fs.readFileSync("src/libsync/staging_model.js", "utf8") + "\nstagingModel()",
);
const row = (title, version = 1) => ({
  id: "track",
  name: "First.mp3",
  draft: { fields: { title }, name: "First.mp3" },
  state: "review",
  version,
});
function editing() {
  const r = model.reconcile(new Map(), [row("base")]).items[0];
  r.draft.fields.title = "manual";
  return { r, poll: (next) => model.reconcile(new Map([[r.id, r]]), [next]) };
}
test("display paths do not define playlist identity", () => {
  assert.ok(model.alike(["Café", "Techno"], ["CAFE\u0301", "techno"]));
  assert.ok(!model.alike(["A / B"], ["A", "B"]));
});
test("a late acknowledgement preserves the next manual edit", () => {
  const { r, poll } = editing();
  r.sent = model.snap(r.draft);
  r.draft.fields.title = "mine";
  const draft = r.draft;
  poll(row("manual", 3));
  poll(row("base", 2));
  assert.equal(r.draft, draft);
  assert.equal(r.version, 3);
  assert.ok(model.dirty(r));
  assert.ok(!r.theirs);
});
test("competing edits stay separate until the user resolves them", () => {
  const { r, poll } = editing();
  poll(row("their edit", 2));
  assert.equal(r.draft.fields.title, "manual");
  assert.equal(r.theirs.fields.title, "their edit");
  poll(row("manual", 3));
  assert.ok(!r.theirs && !model.dirty(r));
});
test("a catalog-only recovery reports loss of a draft", () => {
  const { poll } = editing();
  const result = poll({ ...row("", 2), state: "admitted", draft: undefined });
  assert.equal(result.lost[0], "First.mp3");
});
