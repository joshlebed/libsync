// A queue is local until preview. Only the hub's saved plan can be approved.
const reviewUI = (() => {
  const queue = new Map(),
    dialog = $("review"),
    body = $("reviewBody");
  const names = {
    ...fields,
    labels: "Libsync labels",
    art: "Artwork hash",
    membership: "Playlist membership",
    positions: "Playlist order",
    prep: "Cues and grid",
  };
  const modes = {
    keep: "Keep values separately",
    catalog: "Update catalog",
    mp3: "Update catalog and working MP3",
    all: "Update catalog and MP3, then check Rekordbox",
    native: "Check a manual Rekordbox edit",
  };
  const send = (action, params = {}) =>
    request("/reconcile", {
      method: "POST",
      headers: { "X-libsync": "1", "Content-Type": "application/json" },
      body: JSON.stringify({ action, ...params }),
    });
  function button(label, fn, primary = false) {
    const b = el("button", label, primary ? "primary" : "");
    b.type = "button";
    b.onclick = () => run(fn);
    return b;
  }
  function draw(label) {
    $("reviewHeading").textContent = label;
    body.replaceChildren();
    dialog.scrollTop = 0;
    if (!dialog.open) dialog.showModal();
  }
  function showError(msg) {
    $("reviewError").textContent = msg;
    dialog.scrollTop = 0;
  }
  async function run(fn) {
    if (body.inert) return;
    $("reviewError").textContent = "";
    if (!dialog.open) draw("Loading review…");
    body.inert = true;
    try {
      await fn();
    } catch (err) {
      showError(err.message);
    } finally {
      body.inert = false;
    }
  }
  function count() {
    $("queue").textContent = "Review batch · " + queue.size;
    $("queue").hidden = !queue.size;
  }
  function reading(r) {
    if (!r) return "No baseline";
    if (r.status === "value") return r.value;
    return r.status + (r.value ? " (" + r.value + ")" : "");
  }
  function evidence(host, row) {
    const add = table(host, ["Source", "Last confirmed", "Observed"]);
    for (const [name, r] of Object.entries(row.sources)) {
      add(
        [name, reading(row.base.sources?.[name]), reading(r)],
        row.changed.includes(name),
      );
    }
  }
  function option(select, key, label) {
    const o = el("option", label);
    o.value = key;
    select.append(o);
  }
  async function inspect(t) {
    const r = await send("inspect", { uid: t.uid });
    draw(r.name);
    body.append(
      el(
        "p",
        "Catalog r" +
          r.revision +
          " · Review one field at a time. Missing data never implies removal.",
      ),
    );
    const key = el("select"),
      form = el("div");
    key.setAttribute("aria-label", "Field");
    const keys = Object.keys(r.fields);
    const priority = (k) =>
      r.fields[k].kind === "conflict"
        ? 0
        : t.differences.includes(k)
          ? 1
          : r.fields[k].changed.length
            ? 2
            : 3;
    keys.sort((a, b) => priority(a) - priority(b));
    for (const k of keys) option(key, k, names[k] + " · " + r.fields[k].kind);
    body.append(key, form);
    function renderField() {
      const k = key.value,
        row = r.fields[k],
        id = r.uid + "/" + k,
        saved = queue.get(id);
      form.replaceChildren();
      evidence(form, row);
      if (["incomplete", "unknown"].includes(row.kind)) {
        form.append(
          el(
            "p",
            "Resolve missing, ambiguous or stale evidence first. " +
              row.missing.join(", "),
            "warn",
          ),
        );
        return;
      }
      const mode = el("select"),
        input = el("input"),
        controls = el("div", undefined, "bar"),
        note = el("p"),
        sources = el("div", undefined, "bar");
      mode.setAttribute("aria-label", "Target");
      input.setAttribute("aria-label", "Intended value");
      input.maxLength = 512;
      input.placeholder = "Empty clears this field";
      option(mode, "keep", modes.keep);
      if (k in fields || k === "labels") {
        option(mode, "catalog", modes.catalog);
        if (!["comments", "labels", "rating"].includes(k))
          option(mode, "mp3", modes.mp3);
        if (
          Object.entries(row.sources).some(
            ([s, v]) => s.startsWith("XML · ") && v.identity,
          ) &&
          k !== "rating"
        ) {
          option(mode, "native", modes.native);
          if (k !== "comments") option(mode, "all", modes.all);
        }
      }
      if (saved) mode.value = saved.mode;
      input.value =
        saved?.value ?? row.proposal ?? row.sources.catalog?.value ?? "";
      for (const [source, v] of Object.entries(row.sources)) {
        if (v.status === "value")
          sources.append(
            button("Use " + source, () => {
              input.value = v.value;
              input.focus();
            }),
          );
      }
      function update() {
        input.hidden = sources.hidden = mode.value === "keep";
        note.textContent = {
          keep: "Confirm the displayed differences as intentional. Each source keeps its own value.",
          catalog:
            "Only the catalog changes. Sync and scan both Macs to confirm the revision.",
          mp3: "Publish a new working copy. Retain the original. Review each replacement in Sync, then scan again.",
          all: "Review the replacement in Sync. Update Rekordbox on each XML source and scan a new collection export.",
          native:
            "Edit this field in Rekordbox on each listed XML source, export again and scan. The catalog and files stay unchanged.",
        }[mode.value];
      }
      mode.onchange = update;
      update();
      controls.append(
        button(
          saved ? "Update choice" : "Add to batch",
          () => {
            queue.set(id, {
              uid: r.uid,
              stamp: r.stamp,
              mode: mode.value,
              value: mode.value === "keep" ? null : input.value,
              field: k,
              name: r.name,
            });
            count();
            dialog.close();
          },
          true,
        ),
      );
      if (saved)
        controls.append(
          button("Remove choice", () => {
            queue.delete(id);
            count();
            renderField();
          }),
        );
      form.append(el("h3", "Decision"), mode, note, input, sources, controls);
    }
    key.onchange = renderField;
    renderField();
  }
  function decision(choice, name) {
    const box = el("section");
    box.append(
      el("b", name + " · " + names[choice.field]),
      el(
        "p",
        modes[choice.mode] +
          (choice.mode === "keep"
            ? ""
            : " → " + (choice.value || "Clear value")),
      ),
    );
    return box;
  }
  function batch() {
    draw("Review batch");
    body.append(
      el(
        "p",
        "Preview saves this batch on the hub. Your library stays unchanged until you approve.",
      ),
    );
    for (const [id, c] of queue) {
      const box = decision(c, c.name);
      box.append(
        button("Remove", () => {
          queue.delete(id);
          count();
          if (queue.size) batch();
          else dialog.close();
        }),
      );
      body.append(box);
    }
    body.append(
      button(
        "Save preview",
        async () => {
          const p = await send("preview", {
            choices: [...queue.values()].map(({ name, ...c }) => c),
          });
          queue.clear();
          count();
          showPlan(p);
        },
        true,
      ),
    );
  }
  async function historyList() {
    const { plans } = await send("list");
    draw("Saved plans");
    if (!plans.length)
      body.append(
        el("p", "No plans yet. Choose a track and select Reconcile fields."),
      );
    for (const p of plans)
      body.append(
        button(
          p.status + " · " + time(p.created) + " · " + short(p.id),
          async () => showPlan(await send("open", { id: p.id })),
        ),
      );
  }
  function showPlan(p) {
    draw("Plan " + short(p.id) + " · " + p.status);
    body.append(
      el(
        "p",
        "Catalog r" +
          p.revision +
          (p.revisionAfter ? " → r" + p.revisionAfter : "") +
          " · " +
          time(p.created),
      ),
    );
    if (p.lastCheck)
      body.append(
        el(
          "p",
          "Last saved check · " +
            time(p.lastCheck.at) +
            " · r" +
            p.lastCheck.revision,
        ),
      );
    const pending = Object.values(p.steps || {}).flat();
    for (const [uid, t] of Object.entries(p.tracks)) {
      const box = el("section");
      box.append(el("b", t.name));
      for (const c of p.choices.filter((c) => c.uid === uid)) {
        const item = decision(c, "Review");
        const row = t.fields[c.field];
        if (p.confirmed) {
          const add = table(item, ["Source", "Reviewed", "Confirmed"]);
          for (const [s, r] of Object.entries(row.sources))
            add([s, reading(r), reading(p.confirmed[uid][c.field][s])]);
        } else evidence(item, row);
        box.append(item);
      }
      if (p.steps?.[uid])
        box.append(
          el(
            "p",
            p.steps[uid].join(" · ") || "Targets match",
            p.steps[uid].length ? "warn" : "ok",
          ),
        );
      body.append(box);
    }
    const actions = el("div", undefined, "bar");
    const open = async () => showPlan(await send("open", { id: p.id }));
    if (p.status === "preview") {
      body.append(
        el(
          "p",
          "Approval applies the listed hub edits together. Mac file replacements and Rekordbox edits require separate review. A confirmed baseline is saved only after verification.",
          "warn",
        ),
      );
      actions.append(
        button(
          "Approve this plan",
          async () => {
            await send("approve", { id: p.id, digest: p.digest });
            if(window.frameElement)parent.dispatchEvent(new Event("library-changed"));
            await load();
            await open();
          },
          true,
        ),
      );
    } else if (p.status === "waiting") {
      if (pending.length)
        body.append(
          el(
            "p",
            "On each named Mac use Sync, then scan in Library State. For XML steps use a fresh collection export. Recheck when done.",
          ),
        );
      actions.append(
        button("Recheck targets", async () =>
          showPlan(await send("recheck", { id: p.id })),
        ),
        button(
          "Confirm verified values",
          async () => {
            const plan = await send("verify", { id: p.id });
            await load();
            showPlan(plan);
          },
          true,
        ),
      );
      actions.lastChild.disabled = !!pending.length;
    } else if (p.status === "verified")
      body.append(el("p", "Baseline confirmed " + time(p.verified), "ok"));
    if (["preview", "waiting"].includes(p.status))
      actions.append(
        button("Close plan", async () => {
          if (
            confirm(
              "Close this plan without recording a baseline? Already applied edits will remain.",
            )
          )
            showPlan(await send("close", { id: p.id, status: p.status }));
        }),
      );
    actions.append(button("All plans", historyList));
    body.append(actions);
  }
  $("queue").onclick = () => run(batch);
  $("plans").onclick = () => run(historyList);
  $("dismissReview").onclick = () => dialog.close();
  window.addEventListener("beforeunload", (e) => {
    if (queue.size) {
      e.preventDefault();
      e.returnValue = "";
    }
  });
  return {
    attach(host, track) {
      if (track.managed)
        host.append(button("Reconcile fields", () => inspect(track), true));
    },
  };
})();
