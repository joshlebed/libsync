/* Commands are registered once. The palette and buttons share the same checks
   and handlers as shortcuts. Dialogs retain their own keyboard scopes. */
function commandPalette(registry) {
  const dialog = $("commandPanel"),
    searchBox = $("commandSearch"),
    list = $("commandList");
  function draw() {
    const words = searchBox.value.trim().toLowerCase().split(/\s+/);
    list.replaceChildren();
    for (const item of registry.available()) {
      const shortcut = (item.shortcut || "")
        .replace("Mod+", "⌘ / Ctrl + ")
        .replace("[Shift]+", "");
      const title =
        typeof item.title === "function" ? item.title() : item.title;
      const label = (title + " " + shortcut).toLowerCase();
      if (
        item.id === "commands" ||
        !words.every((word) => label.includes(word))
      )
        continue;
      const button = node("button", "", title);
      if (shortcut) button.append(node("kbd", "", shortcut));
      button.onclick = () => {
        dialog.close();
        if (!registry.run(item.id))
          notify("This action is no longer available.", true);
      };
      list.append(button);
    }
    if (!list.children.length)
      list.append(node("p", "sub", "No matching commands in this view."));
    list.scrollTop = 0;
  }
  searchBox.oninput = draw;
  dialog.onkeydown = (e) => {
    if (e.isComposing) return;
    if (e.key === "Escape") {
      e.preventDefault();
      dialog.close();
      return;
    }
    const active = e.target,
      first = list.querySelector("button");
    if (active === searchBox && e.key === "Enter") {
      e.preventDefault();
      if (!e.repeat) first?.click();
    }
    if (!["ArrowDown", "ArrowUp"].includes(e.key) || !first) return;
    e.preventDefault();
    const down = e.key === "ArrowDown";
    if (!list.contains(active)) (down ? first : list.lastElementChild).focus();
    else
      (
        (down ? active.nextElementSibling : active.previousElementSibling) ||
        searchBox
      ).focus();
  };
  $("closeCommands").onclick = () => dialog.close();
  return () => {
    searchBox.value = "";
    draw();
    dialog.showModal();
    searchBox.focus();
  };
}

function catalogCommands(studio) {
  const registry = commandRegistry(tinykeys),
    saved = savedHistory();
  const ready = () => !!groups,
    hasTrack = () => !!visible.length;
  const online = () => ready() && !catalog.offline;
  const editable = () => online() && hasTrack() && !studio.pending();
  const typing = (e) =>
    e.target.closest(
      "input:not([type=checkbox]),textarea,select,audio,[contenteditable]",
    );
  const catalogKey = (e) => !typing(e) && !e.target.closest("#lists");
  function add(id, title, shortcut, run, available = ready, options = {}) {
    const { button, accepts = catalogKey, repeat = false } = options;
    const enabled = () =>
      (!workspace.active() || workspace.allows(id)) && available();
    registry.add({
      id,
      title,
      shortcut,
      run,
      available: enabled,
      accepts,
      repeat,
    });
    if (button) $(button).onclick = () => registry.run(id);
  }
  const anyFocus = () => true;
  const outsideInput = (e) => !typing(e);
  add("commands", "Commands", "Mod+Shift+K", commandPalette(registry), ready, {
    button: "commands",
    accepts: anyFocus,
  });
  add(
    "help",
    "Keyboard shortcuts",
    "[Shift]+?",
    () => workspace.help(),
    ready,
    { button: "help", accepts: outsideInput },
  );
  add("history", "Version history", "", () => saved.open(), ready, {
    button: "history",
  });
  for (const direction of ["undo", "redo"]) {
    const forward = direction === "redo",
      verb = forward ? "Redo" : "Undo";
    add(
      direction,
      () => verb + (studio.hasHistory() ? " tagging draft" : " saved change"),
      forward ? "Mod+Shift+Z" : "Mod+Z",
      () => {
        if (studio.hasHistory()) studio.historyStep(forward);
        else saved.open(direction);
      },
      () => online() && (!studio.hasHistory() || studio.canStep(forward)),
      { accepts: outsideInput, button: forward ? "draftRedo" : "draftUndo" },
    );
  }
  add(
    "findList",
    "Find playlist or collection",
    "Mod+K",
    () => {
      if (!studio.hidden() && !$("lists").offsetWidth) studio.close();
      if (!$("lists").offsetWidth) $("view").focus();
      else tree.find();
    },
    ready,
    { accepts: anyFocus },
  );
  add(
    "search",
    "Search tracks",
    "/",
    () => {
      search.focus();
      search.select();
    },
    ready,
    { accepts: outsideInput },
  );
  add("filters", "Find filters", "F", () => filters.focus());
  add(
    "columns",
    "Sort and customize columns",
    "",
    () => {
      configure();
      $("layout").showModal();
    },
    ready,
    { button: "columns" },
  );
  add(
    "back",
    "Previous view",
    "Alt+ArrowLeft",
    () => (workspace.active() ? workspace.home() : navigate(past, future)),
    () => workspace.active() || !!past.length,
    { button: "back", accepts: outsideInput },
  );
  add(
    "forward",
    "Next view",
    "Alt+ArrowRight",
    () => navigate(future, past),
    () => !!future.length,
    { button: "forward", accepts: outsideInput },
  );
  add("members", "Show track in playlists", "P", memberships, hasTrack, {
    button: "inLists",
  });
  add(
    "match",
    "Match key and tempo",
    "M",
    matchTracks,
    () => !$("match").disabled,
    { button: "match" },
  );
  const inTable = (e) => rows.contains(e.target);
  add(
    "play",
    "Play focused track",
    "Enter",
    () => listen(visible[current]),
    hasTrack,
    { accepts: inTable },
  );
  add(
    "transport",
    "Play or pause",
    "Space",
    () => workspace.play(),
    () => !!audition || !!playerId || hasTrack(),
    {
      button: "play",
      accepts: (e) =>
        inTable(e) ||
        (!!playerId &&
          outsideInput(e) &&
          !e.target.closest("button,[role=treeitem]")),
    },
  );
  add(
    "select",
    "Select filtered tracks",
    "Mod+A",
    () => selectAll(true),
    hasTrack,
    { accepts: inTable },
  );
  add(
    "clear",
    "Clear selection",
    "Escape",
    () => {
      selectAll(false);
      move(current);
    },
    () => selected.size > 0,
    { accepts: inTable, button: "clearMarks" },
  );
  add(
    "mark",
    "Toggle focused track selection",
    "X",
    () => {
      move(current);
      toggle(visible[current]);
    },
    hasTrack,
    {
      accepts: (e) =>
        catalogKey(e) && !e.target.closest("#head,[role=separator]"),
    },
  );
  add("copy", "Copy artists and titles", "Mod+C", copyTrackNames, hasTrack, {
    accepts: inTable,
  });
  $("now").onclick = () => registry.run("reveal");
  add(
    "reveal",
    "Jump to playing track",
    "J",
    () => {
      workspace.home();
      reveal();
    },
    () => !!playerId,
    {
      button: "reveal",
    },
  );
  for (const [id, title, key, step] of [
    ["previous", "Previous track", "[", -1],
    ["next", "Next track", "]", 1],
  ]) {
    const button = step === 1 ? "next" : "prev";
    add(
      id,
      title,
      key,
      () => stepTrack(step),
      () => !$(button).disabled,
      {
        button,
        accepts: outsideInput,
        repeat: true,
      },
    );
  }
  for (const [id, title, key, step] of [
    ["rewind", "Seek back ten seconds", ",", -10],
    ["skip", "Seek forward ten seconds", ".", 10],
  ]) {
    add(
      id,
      title,
      key,
      () => {
        audio.currentTime = Math.max(
          0,
          Math.min(audio.duration, audio.currentTime + step),
        );
      },
      () => Number.isFinite(audio.duration),
      { accepts: outsideInput, repeat: true },
    );
  }
  add("edit", "Edit tags and comments", "E", () => openEdit(), editable, {
    button: "edit",
  });
  add("tags", "Find tags", "T", openTagPicker, editable);
  add(
    "approve",
    "Approve selected tracks",
    "A",
    () => openEdit("approved"),
    () => editable() && view === 1,
    { button: "approve" },
  );
  add(
    "dismiss",
    "Dismiss selected tracks",
    "D",
    () => openEdit("dismissed"),
    () => editable() && view === 1,
    { button: "dismiss" },
  );
  add("tagging", "Toggle tagging workspace", "B", studio.toggle, online, {
    button: "studioToggle",
  });
  const tagging = () => online() && !studio.hidden();
  add("findTag", "Find or create a tag", "G", studio.find, tagging);
  add(
    "review",
    "Review tagging draft",
    "Mod+Enter",
    studio.review,
    () => tagging() && studio.pending(),
    {
      button: "inspect",
      accepts: (e) => catalogKey(e) || e.target === $("findTag"),
    },
  );
  for (let i = 0; i <= 5; i++) {
    add(
      "rating" + i,
      i ? "Rate " + i + " stars" : "Clear rating",
      String(i),
      () => studio.rate(i),
      () => tagging() && hasTrack(),
    );
    $("stars").children[i].onclick = () => registry.run("rating" + i);
  }
  for (let i = 1; i <= 9; i++) {
    add(
      "pin" + i,
      "Toggle pinned tag " + i,
      "Shift+Digit" + i,
      () => studio.pin(i),
      () => tagging() && hasTrack() && studio.hasPin(i),
    );
  }
  if (central) {
    add(
      "home",
      "Return to library",
      "",
      () => workspace.home(true),
      () => workspace.active(),
      { button: "toLibrary" },
    );
    for (const [id, title] of Object.entries(workspace.panelCommands)) {
      add(
        id,
        title,
        "",
        () => workspace.control(id)?.click(),
        () => !!workspace.control(id),
      );
    }
    add("settings", "Settings", "", workspace.settings, ready, {
      button: "settings",
    });
    add("sync", "Sync this Mac", "", () => workspace.open("sync"), ready, {
      button: "syncDesk",
    });
    add(
      "rekordbox",
      "Open Rekordbox prep",
      "",
      () => workspace.open("rekordbox"),
      ready,
      { button: "rekordbox" },
    );
    add(
      "localHistory",
      "Sync history on this Mac",
      "",
      () => workspace.open("sync", "history"),
      () => !!desktop && online(),
    );
    add(
      "state",
      "Open Library State",
      "",
      () => workspace.open("library-state"),
      online,
      { button: "libraryState" },
    );
    add(
      "trackState",
      "Compare focused track in Library State",
      "",
      () => workspace.open("library-state", visible[current]),
      () => online() && hasTrack(),
      { button: "trackState" },
    );
    for (const [id, title, button] of [
      ["staging", "Open Staging", "intakeOpen"],
      ["spotify", "Open Spotify", "spOpen"],
      ["soulseek", "Open Soulseek", "slOpen"],
    ]) {
      add(
        id,
        title,
        "",
        () => $(button).click(),
        () => online() && !$(button).hidden,
      );
    }
  }
  playlistActions({ add, registry, online, outsideInput, studio });
  return registry;
}
