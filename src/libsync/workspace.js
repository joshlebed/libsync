// The installed shell and each panel are same-origin. Only navigation,
// transport and read refreshes cross panels. Confirmations stay in the view
// that owns the preview, including when that view is temporarily hidden.
function libraryWorkspace() {
  const names = {
    sync: "Sync",
    rekordbox: "Rekordbox",
    "library-state": "Library State",
  };
  const panels = new Map(),
    pages = $("pages"),
    menu = $("menu");
  const allowed = new Set([
    "commands",
    "home",
    "settings",
    "history",
    "help",
    "back",
    "sync",
    "rekordbox",
    "state",
    "localHistory",
    "spotify",
    "soulseek",
    "staging",
    "transport",
    "reveal",
    "previous",
    "next",
    "rewind",
    "skip",
  ]);
  const controls = {
    checkFiles: ["sync", "scan", "Check for changes"],
    inspectSync: ["sync", "confirm", "Review sync decisions"],
    reviewFiles: ["sync", "review", "Review file changes"],
    files: ["sync", "library", "Browse local files"],
    prepStatus: ["rekordbox", "refresh", "Refresh Rekordbox status"],
    evidence: ["library-state", "refresh", "Refresh Library State"],
    savedPlans: ["library-state", "plans", "Review saved plans"],
  };
  const panelCommands = Object.fromEntries(
    Object.entries(controls).map(([id, [, , text]]) => [id, text]),
  );
  function control(id) {
    const [key, button] = controls[id];
    const doc = panels.get(key)?.contentDocument;
    const el = doc?.getElementById(button);
    if (
      active === key &&
      el &&
      !el.disabled &&
      el.getClientRects().length &&
      !doc.querySelector("dialog[open]")
    )
      return el;
  }
  function help() {
    const el =
      active === "sync" &&
      panels.get(active)?.contentDocument?.getElementById("help");
    if (el) el.click();
    else $("keys").showModal();
  }
  let active = "",
    device,
    preview = null,
    refreshing = false,
    reconnect = false;
  const disconnected = () => catalog?.offline || device?.online === false;
  const available = (key) =>
    !disconnected() && (desktop || key === "library-state");
  const drawer = (show) => {
    document.body.classList.toggle("browsing", show);
    menu.setAttribute("aria-expanded", String(show));
  };
  menu.onclick = () => drawer(menu.getAttribute("aria-expanded") !== "true");
  document.addEventListener("click", (e) => {
    if (
      !e.target.closest("#menu") &&
      (!e.target.closest("#browse") ||
        e.target.closest("button:not(.tree-toggle),[role=treeitem]"))
    )
      drawer(false);
  });
  document.addEventListener(
    "keydown",
    (e) => {
      if (e.key === "Escape" && menu.getAttribute("aria-expanded") === "true") {
        e.preventDefault();
        drawer(false);
        menu.focus();
      }
    },
    true,
  );
  $("workspaceNav").hidden = $("settings").hidden = !central;
  $("prefClose").onclick = () => $("preferences").close();
  $("tableSettings").onclick = () => {
    $("preferences").close();
    home();
    catalogActions.run("columns");
  };
  $("keySettings").onclick = () => {
    $("preferences").close();
    catalogActions.run("help");
  };
  $("retryMac").onclick = () => refresh();
  $("deviceHistory").onclick = () => {
    $("log").close();
    open("sync", "history");
  };
  function settings() {
    $("deviceInfo").textContent = device
      ? device.device + " · " + $("connection").textContent
      : "Private web library";
    $("syncInfo").textContent = device
      ? "Hub revision " +
        catalog.revision +
        " · This Mac " +
        (device.revision ?? "has no checkpoint") +
        ". Sync and Rekordbox changes always require review."
      : "Run dj on a Mac to compare files, work offline and prepare Rekordbox imports.";
    $("preferences").showModal();
  }
  function syncLabel() {
    if (disconnected()) return "Offline";
    if (!desktop) return "Mac";
    if (device?.pending) return "Resume";
    if (preview !== null)
      return preview === 1 ? "1 change" : preview + " changes";
    if (device?.checkFolder) return "Check folder";
    if (device?.missing) return device.missing + " missing";
    return device &&
      (device.checkFiles || device.revision !== catalog?.revision)
      ? "Check"
      : "";
  }
  function update() {
    if (!central) return;
    $("deviceName").textContent =
      device?.device || (desktop ? "This Mac" : "Preparation");
    $("deviceHistory").hidden = !desktop || !!disconnected();
    $("syncBadge").textContent = syncLabel();
    $("syncBadge").classList.toggle(
      "warning",
      !!(device?.missing || device?.checkFolder) &&
        !disconnected() &&
        preview === null,
    );
    $("syncDesk").title = device?.pending
      ? "Resume interrupted sync"
      : "Compare files on this Mac with the hub";
    for (const b of document.querySelectorAll("[data-panel]")) {
      b.setAttribute("aria-pressed", String(b.dataset.panel === active));
    }
    $("back").disabled = !active && !past.length;
    $("forward").disabled = !!active || !future.length;
    $("toLibrary").hidden = !active;
    search.hidden = !!active;
    pages.hidden = !active;
    document.body.classList.toggle("inPanel", !!active);
    for (const [key, frame] of panels)
      frame.hidden = key !== active || !available(key);
    $("explain").hidden = !active || !!available(active);
    if (!$("explain").hidden) {
      $("whyTitle").textContent = names[active];
      $("why").textContent = disconnected()
        ? "You’re browsing the saved copy. Reconnect to the hub before reviewing changes."
        : "This step needs the files on your Mac. Run dj there or open the installed app below. Nothing will be applied until you review it.";
      $("openMac").hidden = !!disconnected();
      $("openMac").href = helperOrigin + "/#" + active;
      $("retryMac").hidden = !disconnected();
    }
  }
  function home(focus = false) {
    if (!active) return;
    active = "";
    update();
    windowRows(true);
    if (focus) visible.length ? move(current) : search.focus();
  }
  function wire(frame, key) {
    const doc = frame.contentDocument;
    if (!doc) return;
    doc.documentElement.classList.add("panel");
    doc.addEventListener(
      "keydown",
      (e) => {
        if (e.isComposing || doc.querySelector("dialog[open]")) return;
        if (
          (e.metaKey || e.ctrlKey) &&
          e.shiftKey &&
          e.key.toLowerCase() === "k"
        ) {
          e.preventDefault();
          catalogActions.run("commands");
        }
        if (e.altKey && e.key === "ArrowLeft") {
          e.preventDefault();
          home(true);
        }
        if (
          key !== "sync" &&
          e.key === " " &&
          !e.target.closest("button,input,select,textarea,a,[contenteditable]")
        ) {
          e.preventDefault();
          if (!e.repeat) play();
        }
      },
      true,
    );
    doc.addEventListener("click", (e) => {
      const a = e.target.closest("a");
      if (!a) return;
      if (a.origin === location.origin) {
        const dest = a.pathname.slice(1);
        if (dest && !Object.hasOwn(names, dest)) return;
        if (a.getAttribute("href").startsWith("#")) return;
        e.preventDefault();
        if (dest) open(dest);
        else home(true);
      } else if (
        desktop &&
        a.origin === desktop &&
        /^#staging(?:\/[a-f0-9]{64})?$/.test(a.hash)
      ) {
        e.preventDefault();
        window.dispatchEvent(
          new CustomEvent("staging-open", { detail: a.hash.split("/")[1] }),
        );
      }
    });
    frame.contentWindow.addEventListener("keydown", (e) => {
      if (
        e.key === "Escape" &&
        !e.defaultPrevented &&
        e.target === doc.body &&
        !doc.querySelector("dialog[open]")
      )
        home(true);
    });
  }
  function open(key, detail) {
    if (!Object.hasOwn(names, key)) return;
    drawer(false);
    active = key;
    if (available(key)) {
      let frame = panels.get(key);
      if (!frame) {
        frame = document.createElement("iframe");
        frame.title = names[key];
        frame.addEventListener("load", () => {
          wire(frame, key);
          if (key === "sync" && detail === "history")
            frame.contentDocument.getElementById("past")?.click();
          if (active === key) frame.focus();
        });
        frame.src =
          "/" +
          key +
          (detail && key === "library-state"
            ? "#" + encodeURIComponent(detail)
            : "");
        panels.set(key, frame);
        pages.append(frame);
      } else {
        const win = frame.contentWindow;
        if (key === "rekordbox")
          win.refreshIfChanged?.(catalog.revision, device?.revision);
        if (key === "sync" && !detail) win.refreshCheckpoint?.();
        if (key === "library-state" && detail) win.selectEvidence?.(detail);
        if (key === "sync" && detail === "history")
          frame.contentDocument.getElementById("past")?.click();
        frame.focus();
      }
    }
    update();
    if (!available(key)) $(disconnected() ? "retryMac" : "openMac").focus();
    else panels.get(key).focus();
  }
  async function status() {
    if (!desktop || document.hidden) return;
    try {
      device = await request("/api/device");
      update();
      if (!device.online) {
        reconnect = true;
        if (catalog && !catalog.offline) {
          $("connection").textContent = "Disconnected";
          $("connection").dataset.mode = "offline";
        }
      } else if (reconnect || !catalog || catalog.offline) {
        reconnect = false;
        await refresh();
      }
    } catch {
      reconnect = true;
      if (catalog) $("connection").textContent = "Helper unavailable";
    }
  }
  async function refresh() {
    if (refreshing) return;
    refreshing = true;
    try {
      const fresh = await request("/catalog");
      if (catalog && fresh.revision < catalog.revision) return;
      if (
        catalog?.revision !== fresh.revision &&
        (studio.pending() || editor.open)
      ) {
        notify(
          "Library changed. Finish reviewing your draft before refreshing.",
          true,
        );
        return;
      }
      if (desktop && device?.online === false)
        device = await request("/api/device");
      showCatalog(fresh);
      if (active && !panels.has(active)) open(active);
    } catch {
      notify("Unable to reconnect. Check your connection and retry.", true);
    } finally {
      refreshing = false;
    }
  }
  function route() {
    if (!central) return;
    const key = location.hash.slice(1);
    if (Object.hasOwn(names, key)) {
      history.replaceState(null, "", location.pathname);
      open(key);
    }
    if (desktop) status();
  }
  if (desktop) {
    setInterval(status, 15000);
    document.addEventListener("visibilitychange", status);
  }
  if (central) {
    window.addEventListener("library-changed", () => {
      preview = null;
      refresh();
      status();
    });
    window.addEventListener("sync-preview", (e) => {
      preview = e.detail;
      update();
    });
  }
  function play() {
    if (!audition) return listen(playerId || visible[current]);
    if (!audio.paused) audio.pause();
    else
      audio
        .play()
        .catch(() =>
          notify("Preview unavailable. Check for changes again.", true),
        );
  }
  return {
    active: () => !!active,
    allows: (id) => allowed.has(id) || Object.hasOwn(controls, id),
    panelCommands,
    control,
    help,
    open,
    home,
    route,
    update,
    settings,
    play,
  };
}

function toggleTransport() {
  workspace.play();
}
function auditionFile(item, label) {
  if (!/^[a-f0-9]{32}$/.test(item.audio)) return;
  if (audition === item.audio) return workspace.play();
  audition = item.audio;
  playerId = null;
  playOrigin = null;
  audio.src = "/audio/" + audition;
  $("art").replaceChildren();
  $("now").disabled = true;
  $("now").title = label;
  $("now").replaceChildren(
    node("b", "clip", label),
    node("div", "sub clip", "Sync preview · " + item.source),
  );
  playback();
  workspace.play();
}
function stopAudition() {
  if (!audition) return;
  audition = null;
  audio.pause();
  audio.removeAttribute("src");
  audio.load();
  $("now").replaceChildren(node("b", "", "Ready to play"));
  $("now").title = "";
  playback();
}
