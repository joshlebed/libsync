/* One reviewed command path for the palette, menus, keyboard and drop targets. */
function listSelect(label, options, value) {
  const select = node("select");
  select.setAttribute("aria-label", label);
  for (const [key, text] of options) select.add(new Option(text, key));
  if (value !== undefined) select.value = value;
  return select;
}

function ruleEditor(root, rule) {
  const match = listSelect(
    "Match conditions",
    [
      ["all", "Match all conditions"],
      ["any", "Match any condition"],
    ],
    rule?.match,
  );
  const rows = node("div"),
    append = node("button", "", "Add condition");
  append.type = "button";
  const numeric = {
    year: "Year",
    duration: "Seconds",
    plays: "Plays",
  };
  const fields = {
    genre: "Genre",
    artist: "Artist",
    title: "Title",
    album: "Album",
    label: "Label",
    key: "Key",
    comments: "Comments",
    ...numeric,
  };
  const available = (key) =>
    catalog.extendedRules || ["is", "contains", "excludes"].includes(key);
  if (
    rule?.conditions.some(
      (c) =>
        !Object.hasOwn(fields, c.field) ||
        ["min", "max"].includes(c.op) ||
        !available(c.op),
    )
  ) {
    root.append(
      node(
        "p",
        "",
        "This existing rule uses unsupported conditions. It stays read-only.",
      ),
    );
    return () => {
      throw Error(
        "Keep this rule unchanged. Use a new intelligent playlist for supported conditions.",
      );
    };
  }
  function add(existing) {
    const row = node("div", "condition"),
      field = listSelect("Field", Object.entries(fields), existing?.field);
    const op = node("select"),
      value = node("input"),
      remove = node("button", "", "×");
    op.setAttribute("aria-label", "Comparison");
    value.setAttribute("aria-label", "Condition value");
    remove.setAttribute("aria-label", "Remove condition");
    remove.type = "button";
    remove.onclick = () => {
      row.remove();
      append.disabled = false;
      append.focus();
    };
    function configure() {
      const number = Object.hasOwn(numeric, field.value);
      op.replaceChildren();
      for (const [key, label] of Object.entries(
        number
          ? { is: "is", neq: "is not", gt: "greater than", lt: "less than" }
          : {
              is: "is",
              neq: "is not",
              contains: "contains",
              excludes: "excludes",
              starts: "starts with",
              ends: "ends with",
            },
      ))
        if (available(key)) op.add(new Option(label, key));
      value.type = number ? "number" : "text";
      value.step = "1";
      value.min = "0";
      value.max = field.value === "year" ? "9999" : "999999999";
      value.required = true;
      value.maxLength = 160;
    }
    field.onchange = configure;
    configure();
    if (existing) {
      op.value = existing.op;
      value.value = existing.value;
    }
    row.append(field, op, value, remove);
    rows.append(row);
    append.disabled = rows.children.length >= 10;
  }
  append.onclick = () => {
    add();
    rows.lastChild.firstChild.focus();
  };
  for (const item of rule?.conditions || [null]) add(item);
  root.append(
    node(
      "small",
      "",
      "Matches update in libsync. Use Refresh Rekordbox on a configured Mac to review changes in both directions.",
    ),
    match,
    rows,
    append,
  );
  return () => ({
    match: match.value,
    conditions: Array.from(rows.children, (row) => {
      const [field, op, value] = row.children;
      return { field: field.value, op: op.value, value: value.value.trim() };
    }),
  });
}

function playlistDialog() {
  const dialog = $("listEdit"),
    form = $("listForm"),
    inputs = $("listInputs"),
    error = $("listError"),
    review = $("listReview");
  const apply = $("listApply"),
    back = $("listBack"),
    cancel = $("listCancel"),
    diff = $("listDiff");
  let busy = false,
    plan,
    sequence = 0;
  function lock(active) {
    busy = active;
    form.inert = active;
    cancel.disabled = back.disabled = apply.disabled = active;
  }
  function reset() {
    plan = null;
    diff.replaceChildren();
    review.hidden = true;
    form.hidden = false;
    error.textContent = "";
  }
  cancel.onclick = () => dialog.close();
  back.onclick = () => {
    reset();
    form.querySelector("input,select,button")?.focus();
  };
  dialog.oncancel = (e) => {
    if (busy) e.preventDefault();
  };
  function draw(changes) {
    drawChanges(diff, changes);
    form.hidden = true;
    review.hidden = false;
    diff.scrollTop = 0;
    diff.focus();
  }
  function label(text, el) {
    const wrapper = node("label", "", text);
    wrapper.append(el);
    inputs.append(wrapper);
    return el;
  }
  function open(op, heading, group, ids = [], position, quick = false) {
    const revision = catalog.revision,
      id = ++sequence;
    const parts = group?.parts || [];
    const creating = ["create", "smart", "folder"].includes(op);
    const command = { op, parts };
    const target = creating && group?.folder ? parts : parts.slice(0, -1);
    reset();
    lock(false);
    inputs.replaceChildren();
    $("listTitle").textContent = heading;
    const scope = ids.length === 1 ? title(ids[0]) : ids.length + " tracks";
    $("listContext").textContent = [
      creating ? "" : group?.path,
      ids.length ? scope : "",
      "Revision " + revision,
    ]
      .filter(Boolean)
      .join(" · ");
    let name, parent, destination, start, rule;
    if (creating || op === "rename" || op === "duplicate") {
      name = label("Name", node("input"));
      name.required = true;
      name.maxLength = 255;
      if (!creating)
        name.value = parts.at(-1) + (op === "duplicate" ? " copy" : "");
      const folders = groups.filter((g) => g.folder);
      parent = label(
        "Folder",
        listSelect(
          "Folder",
          [
            ["[]", "Top level"],
            ...folders.map((g) => [JSON.stringify(g.parts), g.path]),
          ],
          JSON.stringify(target),
        ),
      );
    }
    if (op === "create" || op === "add" || op === "remove" || op === "move")
      command.ids = ids;
    if (op === "add") {
      const options = groups.flatMap((g, i) =>
        i >= 3 && !g.rule && !g.folder ? [[String(i), g.path]] : [],
      );
      const filter = label("Find a destination", node("input"));
      destination = label("Add to", listSelect("Destination", options));
      destination.size = Math.max(2, Math.min(7, options.length));
      destination.required = true;
      destination.value = group
        ? String(groups.indexOf(group))
        : options[0]?.[0] || "";
      filter.oninput = () => {
        const q = filter.value.trim().toLowerCase();
        destination.replaceChildren();
        for (const [i, text] of options)
          if (text.toLowerCase().includes(q))
            destination.add(new Option(text, i));
        destination.selectedIndex = 0;
      };
      const create = node("button", "", "New playlist with these tracks");
      create.type = "button";
      create.onclick = () => open("create", "New playlist", null, ids);
      inputs.append(
        create,
        node(
          "small",
          "",
          "Existing members are skipped. Other playlists stay unchanged.",
        ),
      );
    }
    if (op === "move") {
      const max = group.ids.length - ids.length + 1;
      start = label("Start position (1–" + max + ")", node("input"));
      Object.assign(start, {
        type: "number",
        min: "1",
        max: String(max),
        value: String(position ?? 1),
        required: true,
      });
      inputs.append(
        node(
          "small",
          "",
          "Selected tracks move together in their original playlist order.",
        ),
      );
    }
    if (op === "smart" || op === "rules")
      rule = ruleEditor(inputs, group?.rule);
    if (op === "remove")
      inputs.append(
        node(
          "p",
          "",
          "Remove all occurrences of the selected tracks from this playlist only?",
        ),
      );
    if (op === "delete")
      inputs.append(
        node(
          "p",
          "",
          "Delete this " +
            (group.folder
              ? "folder"
              : group.rule
                ? "smart playlist"
                : "playlist") +
            "? Its " +
            group.ids.length +
            " tracks will remain in the library.",
        ),
      );
    form.onsubmit = async (e) => {
      e.preventDefault();
      if (busy) return;
      error.textContent = "";
      if (revision !== catalog.revision) {
        error.textContent = "Library changed. Reopen this action.";
        return;
      }
      if (name)
        command[creating ? "parts" : "to"] = [
          ...JSON.parse(parent.value),
          name.value.trim(),
        ];
      if (destination) command.parts = groups[Number(destination.value)].parts;
      if (start) command.position = Number(start.value);
      lock(true);
      try {
        if (rule) command.rule = rule();
        const result = await request("/edit", { revision, playlist: command });
        if (id !== sequence || !dialog.open) return;
        plan = { revision, playlist: command, confirm: result.token };
        draw(result.changes);
      } catch (err) {
        error.textContent = err.message;
      } finally {
        lock(false);
      }
    };
    if (!dialog.open) dialog.showModal();
    (name || start || inputs.querySelector("input,select") || cancel).focus();
    if (name) name.select();
    if (quick) form.requestSubmit();
  }
  apply.onclick = async () => {
    if (!plan || busy) return;
    let saved = false;
    lock(true);
    const command = plan.playlist;
    try {
      const result = await request("/edit", plan);
      saved = true;
      const fresh = await request("/catalog");
      if (fresh.offline || fresh.revision < result.revision) throw Error();
      dialog.close();
      showCatalog(fresh);
      if (
        ["rename", "create", "folder", "duplicate", "smart"].includes(
          command.op,
        )
      ) {
        const index = groups.findIndex(
          (g, i) =>
            i >= 3 &&
            JSON.stringify(g.parts) ===
              JSON.stringify(command.to || command.parts),
        );
        if (index >= 3) choose(index);
      }
      if (command.op === "move") move(command.position - 1);
      notify(
        "Playlists saved · Revision " + result.revision + " · Undo in History",
      );
    } catch (err) {
      error.textContent = saved
        ? "Saved. Reload to view the new playlists."
        : err.status === 409
          ? err.message
          : "Could not confirm the save. Check History before retrying.";
      plan = null;
    } finally {
      lock(false);
      apply.disabled = !plan;
    }
  };
  return open;
}

async function exportPlaylist(group) {
  const dialog = $("playlistExport"),
    info = $("exportStatus"),
    link = $("exportDownload");
  link.hidden = true;
  dialog.showModal();
  const revision = catalog.revision;
  info.textContent = "Checking " + group.ids.length + " local MP3s…";
  const controller = new AbortController();
  dialog.onclose = () => {
    controller.abort();
    if (link.hasAttribute("href")) URL.revokeObjectURL(link.href);
    link.removeAttribute("href");
  };
  try {
    const response = await fetch("/api/playlist", {
      method: "POST",
      signal: controller.signal,
      headers: { "X-libsync": "1", "Content-Type": "application/json" },
      body: JSON.stringify({ revision, parts: group.parts }),
    });
    const data = await response.json();
    if (!response.ok) throw Error(data.error || "Check Sync and try again.");
    if (controller.signal.aborted) return;
    const body = ["#EXTM3U", ...data.paths, ""].join("\n");
    link.href = URL.createObjectURL(
      new Blob([body], { type: "audio/x-mpegurl" }),
    );
    link.download = group.parts.at(-1).replace(/[\\/:]/g, "-") + ".m3u8";
    info.textContent =
      group.path +
      " · " +
      data.paths.length +
      " verified files · Revision " +
      revision;
    link.hidden = false;
  } catch (e) {
    if (!controller.signal.aborted) info.textContent = e.message;
  }
}

function playlistActions({ add, registry, online, outsideInput, studio }) {
  const open = playlistDialog(),
    menu = $("listMenu");
  const allowed = () => online() && !studio.pending();
  const active = () => (view >= 3 ? groups[view] : null);
  const regular = () => active() && !active().folder && !active().rule;
  const canMove = () => regular() && !filters.active() && !sorting.length;
  const picked = () =>
    selected.size
      ? [...new Set(visible.filter((id) => selected.has(id)))]
      : visible.slice(current, current + 1);
  const hasSelection = () =>
    !!visible.length &&
    !picked().some((id) => ["pending", "dismissed"].includes(tags(id).review));
  const editable = () => allowed() && hasSelection();
  // Tree navigation moves focus without opening a playlist. F2 follows focus.
  $("lists").addEventListener("keydown", (e) => {
    const item = e.target.closest("[role=treeitem]");
    if (
      !item ||
      e.key !== "F2" ||
      e.repeat ||
      e.isComposing ||
      e.altKey ||
      e.metaKey ||
      e.ctrlKey ||
      e.shiftKey
    )
      return;
    e.preventDefault();
    if (Number(item.dataset.index) < 3 || !allowed() || workspace.active())
      return;
    choose(Number(item.dataset.index));
    registry.run("rename");
  });
  const newItems = ["newList", "folder", "smart"];
  const listItems = [
    "rename",
    "duplicate",
    "rules",
    "exportList",
    "deleteList",
  ];
  add(
    "exportList",
    "Export playlist to M3U8",
    "",
    () => exportPlaylist(active()),
    () =>
      desktop &&
      allowed() &&
      active() &&
      !active().folder &&
      active().ids.length > 0,
  );
  const trackItems = ["addList", "newSelection", "reorder", "removeList"];
  const actions = [
    ["newList", "New playlist", "Shift+L", "create", allowed],
    ["folder", "New folder", "", "folder", allowed],
    ["smart", "New smart playlist", "", "smart", allowed],
    [
      "newSelection",
      "New playlist from selection",
      "Mod+Shift+L",
      "create",
      editable,
    ],
    ["addList", "Add to playlist", "L", "add", editable],
    [
      "reorder",
      "Move to position",
      "Shift+R",
      "move",
      () => editable() && canMove(),
    ],
    [
      "removeList",
      "Remove from playlist",
      "Shift+Backspace",
      "remove",
      () => editable() && regular(),
    ],
    ["rename", "Rename or move", "F2", "rename", () => allowed() && active()],
    [
      "duplicate",
      "Duplicate playlist",
      "",
      "duplicate",
      () => allowed() && active() && !active().folder,
    ],
    [
      "rules",
      "Edit smart rules",
      "",
      "rules",
      () => allowed() && active()?.rule,
    ],
    [
      "deleteList",
      "Delete playlist or empty folder",
      "",
      "delete",
      () => allowed() && active(),
    ],
  ];
  let drop = null;
  for (const [id, label, key, op, available] of actions) {
    add(
      id,
      label,
      key,
      () => {
        const target = op === "add" ? drop?.group : active();
        open(
          op,
          label,
          target,
          trackItems.includes(id) ? picked() : [],
          drop?.position,
          !!drop,
        );
      },
      available,
      {
        accepts: trackItems.includes(id)
          ? (e) => outsideInput(e) && !e.target.closest("#lists")
          : outsideInput,
      },
    );
  }
  function popup(event, sections, anchor, caption) {
    if (!groups || workspace.active()) return;
    event.preventDefault();
    menu.replaceChildren(node("div", "sub clip", caption));
    const available = registry.available();
    for (const section of sections) {
      const commands = section
        .map((id) => available.find((c) => c.id === id))
        .filter(Boolean);
      if (!commands.length) continue;
      if (menu.querySelector("button")) menu.append(node("hr"));
      for (const c of commands) {
        const button = node(
          "button",
          "",
          typeof c.title === "function" ? c.title() : c.title,
        );
        button.setAttribute("role", "menuitem");
        if (c.shortcut)
          button.append(node("kbd", "", c.shortcut.replace("Mod+", "⌘/Ctrl+")));
        button.onclick = () => {
          menu.close();
          if (!registry.run(c.id))
            notify("Selection changed. Try again.", true);
        };
        menu.append(button);
      }
    }
    if (!menu.querySelector("button")) {
      notify("Connect to the hub and finish any tagging draft first.", true);
      return;
    }
    menu.showModal();
    const box = anchor.getBoundingClientRect();
    const x = event.clientX || box.left,
      y = event.clientY || box.bottom;
    menu.style.left =
      Math.max(5, Math.min(x, innerWidth - menu.offsetWidth - 6)) + "px";
    menu.style.top =
      Math.max(5, Math.min(y, innerHeight - menu.offsetHeight - 6)) + "px";
    menu.querySelector("button").focus();
  }
  menu.onpointerdown = (e) => {
    if (e.target !== menu) return;
    const { left, top, right, bottom } = menu.getBoundingClientRect();
    if (
      e.clientX < left ||
      e.clientX >= right ||
      e.clientY < top ||
      e.clientY >= bottom
    ) {
      e.preventDefault();
      menu.close();
    }
  };
  menu.onkeydown = (e) => {
    if (!["ArrowDown", "ArrowUp", "Home", "End"].includes(e.key)) return;
    e.preventDefault();
    const buttons = [...menu.querySelectorAll("button")],
      i = buttons.indexOf(document.activeElement);
    buttons[
      e.key === "Home"
        ? 0
        : e.key === "End"
          ? buttons.length - 1
          : (i + (e.key === "ArrowDown" ? 1 : -1) + buttons.length) %
            buttons.length
    ].focus();
  };
  function target(row) {
    if (!selected.has(row.dataset.id)) selected.clear();
    move(Number(row.dataset.index));
    paint();
  }
  function context(e) {
    const row = e.target.closest("#rows .track"),
      item = e.target.closest("#lists [role=treeitem]");
    if (row) {
      target(row);
      popup(
        e,
        [
          ["play", "members", "match"],
          trackItems,
          ["edit", "tags", "copy", "trackState", "approve", "dismiss"],
          ["undo", "redo"],
        ],
        row,
        selected.size > 1 ? selected.size + " tracks" : title(visible[current]),
      );
    } else if (item) {
      choose(Number(item.dataset.index));
      item.focus();
      popup(
        e,
        [listItems, newItems, ["undo", "redo"]],
        item,
        groups[view].path,
      );
    }
  }
  for (const root of [rows, $("lists")]) {
    root.addEventListener("contextmenu", context);
    root.addEventListener("keydown", (e) => {
      if (e.key === "ContextMenu" || (e.shiftKey && e.key === "F10"))
        context(e);
    });
  }
  $("lists").addEventListener("click", (e) => {
    if (e.target.closest("#createList"))
      popup(e, [newItems, ["newSelection"]], e.target, "Create");
  });
  $("playlistMenu").onclick = (e) =>
    popup(
      e,
      [trackItems, listItems, newItems, ["undo", "redo"]],
      e.target,
      active()?.path || "Playlists",
    );
  playlistDrag({
    target,
    canMove,
    editable,
    run: (id, args) => {
      drop = args;
      try {
        registry.run(id);
      } finally {
        drop = null;
      }
    },
  });
}

function playlistDrag({ target, canMove, editable, run }) {
  let drag, marked;
  function clear() {
    marked?.classList.remove("dropTarget", "dropBefore", "dropAfter");
    marked = null;
  }
  rows.addEventListener("dragstart", (e) => {
    const row = e.target.closest(".track");
    if (!row || e.target.closest("button,input")) {
      e.preventDefault();
      return;
    }
    target(row);
    if (!editable()) {
      e.preventDefault();
      return;
    }
    drag = {
      revision: catalog.revision,
      view,
      ids: new Set(selected.size ? selected : [visible[current]]),
    };
    e.dataTransfer.effectAllowed = "copyMove";
    e.dataTransfer.setData("application/x-libsync-tracks", "local");
  });
  function destination(e) {
    if (
      !drag ||
      !e.dataTransfer.types.includes("application/x-libsync-tracks") ||
      drag.revision !== catalog.revision ||
      drag.view !== view ||
      !editable()
    )
      return;
    const item = e.target.closest("#lists [role=treeitem]"),
      row = e.target.closest("#rows .track");
    if (item) {
      const i = Number(item.dataset.index),
        group = groups[i];
      if (i >= 3 && !group.folder && !group.rule && i !== view)
        return { element: item, style: "dropTarget", group };
    } else if (row && canMove()) {
      const bounds = row.getBoundingClientRect();
      const after = e.clientY >= bounds.top + bounds.height / 2;
      const insert = Number(row.dataset.index) + Number(after);
      const position =
        1 + visible.slice(0, insert).filter((id) => !drag.ids.has(id)).length;
      return {
        element: row,
        style: after ? "dropAfter" : "dropBefore",
        position,
      };
    }
  }
  document.addEventListener("dragover", (e) => {
    clear();
    const dest = destination(e);
    if (!dest) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = dest.group ? "copy" : "move";
    marked = dest.element;
    marked.classList.add(dest.style);
  });
  document.addEventListener("drop", (e) => {
    clear();
    const dest = destination(e);
    drag = null;
    if (!dest) return;
    e.preventDefault();
    run(dest.group ? "addList" : "reorder", dest);
  });
  document.addEventListener("dragend", () => {
    drag = null;
    clear();
  });
}
