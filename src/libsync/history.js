/* Shared before/after rows for saved history and the original playlist review. */
function drawChanges(list, changes, fields = {}, value = (v) => v ?? "—") {
  list.replaceChildren();
  for (const change of changes) {
    const item = node("article", "");
    item.append(node("strong", "", change.name));
    for (const [field, [from, to]] of Object.entries(change.fields)) {
      const row = node("div", "changeRow");
      row.append(
        node("small", "", fields[field] || field),
        node("span", "", value(from)),
        node("span", "changeArrow", "→"),
        node("span", "nextValue", value(to)),
      );
      item.append(row);
    }
    list.append(item);
  }
}

/* One shared catalog history, separate from the in-tab Tagging draft. */
function savedHistory() {
  const log = $("log"),
    dialog = $("reverse");
  const confirm = $("reverseConfirm"),
    cancel = $("reverseCancel");
  const actions = { undo: $("savedUndo"), redo: $("savedRedo") };
  const names = { undo: "Undo", redo: "Redo" };
  const fields = {
    labels: "Tags",
    genre: "Genre",
    rating: "Rating",
    comments: "Comments",
    playlists: "Playlists",
    prep: "Prep",
    review: "Review status",
  };
  let plan,
    busy = false,
    generation = 0;

  $("closeHistory").onclick = () => log.close();
  cancel.onclick = () => dialog.close();
  dialog.oncancel = (event) => {
    if (busy) event.preventDefault();
  };
  dialog.onclose = () => {
    plan = null;
    $("reverseFields").replaceChildren();
  };
  log.onclose = () => {
    generation++;
  };

  function blocked() {
    if (catalog.offline)
      return "Saved copy · Connect to the hub to undo changes.";
    if (studio.pending())
      return "Save or discard your tagging draft before changing saved history.";
    return "";
  }
  async function open(direction) {
    const id = ++generation;
    const list = $("entries"),
      hint = $("historyHint");
    $("historyActions").hidden = true;
    hint.textContent = "";
    list.textContent = "Loading history…";
    if (!log.open) log.showModal();
    try {
      const entries = await request(
        central && catalog.offline
          ? (hosted ? helperOrigin : "") + "/saved-history"
          : "/history",
      );
      if (!log.open || id !== generation) return;
      list.replaceChildren();
      for (const entry of entries) {
        const line = node("p", "", entry.summary);
        line.append(
          node(
            "small",
            "",
            "Revision " +
              entry.revision +
              " · " +
              new Date(entry.at).toLocaleString(),
          ),
        );
        list.append(line);
      }
      const head = entries[0],
        targets = head?.commands || {};
      const reason =
        blocked() ||
        (head && head.revision !== catalog.revision
          ? "Another revision is available. Reload before editing."
          : "");
      hint.textContent =
        reason ||
        (Object.keys(targets).length
          ? "Review a saved change from either Mac before applying it."
          : "No reversible changes since the last import, sync or other catalog update.");
      for (const [key, button] of Object.entries(actions)) {
        const item = targets[key];
        button.disabled = !!reason || !item;
        button.textContent =
          names[key] +
          (item ? " · " + item.title + " (#" + item.target + ")" : "");
      }
      $("historyActions").hidden = !!reason || !Object.keys(targets).length;
      if (direction && !reason) {
        if (targets[direction]) await preview(direction);
        else if (Object.keys(targets).length)
          hint.textContent = "Nothing to " + direction + ".";
      }
    } catch {
      if (log.open && generation === id)
        list.textContent = "Unable to read version history.";
    }
  }

  function value(v) {
    if (Array.isArray(v)) return v.join(" · ") || "No playlists";
    return v === null ? "Unset" : v === "" ? "Empty" : v;
  }
  async function preview(direction) {
    if (blocked() || busy) return;
    const id = generation;
    const revision = catalog.revision;
    for (const button of Object.values(actions)) button.disabled = true;
    $("historyHint").textContent = "Checking revision " + revision + "…";
    try {
      const result = await request("/edit", { direction, revision });
      if (id !== generation || !log.open) return;
      const list = $("reverseFields");
      drawChanges(list, result.changes, fields, value);
      const n = result.changes.length;
      $("reverseTitle").textContent = names[direction] + " · " + result.title;
      $("reverseDetails").textContent =
        "Original revision " +
        result.target +
        " · " +
        n +
        (result.title === "Edit playlists"
          ? n === 1
            ? " destination"
            : " destinations"
          : n === 1
            ? " track"
            : " tracks") +
        " · Reviewing revision " +
        revision;
      $("reverseError").textContent = "";
      confirm.textContent = "Confirm " + direction;
      confirm.disabled = false;
      log.close();
      plan = { revision, direction, confirm: result.token };
      dialog.showModal();
      list.scrollTop = 0;
      cancel.focus();
    } catch (error) {
      if (id === generation) $("historyHint").textContent = error.message;
    }
  }
  confirm.onclick = async () => {
    if (!plan || busy || blocked()) return;
    busy = confirm.disabled = cancel.disabled = true;
    let saved = false;
    try {
      const result = await request("/edit", plan);
      saved = true;
      const fresh = await request("/catalog");
      if (fresh.offline || fresh.revision < result.revision) throw Error();
      const message =
        names[plan.direction] + " saved · Revision " + result.revision;
      dialog.close();
      showCatalog(fresh);
      notify(message);
    } catch (error) {
      $("reverseError").textContent = saved
        ? "Saved. Reload to see the updated catalog."
        : error.status === 409
          ? "Library changed. Reload and review the new history."
          : "Could not confirm the outcome. Reload and check History before trying again.";
      plan = null;
    } finally {
      busy = cancel.disabled = false;
    }
  };
  for (const [key, button] of Object.entries(actions))
    button.onclick = () => preview(key);
  return { open };
}
