"use strict";
const $ = (id) => document.getElementById(id);
const local = document.documentElement.hasAttribute("data-local");
const labels = {
  conflict: "Competing edits",
  recheck: "Changed since confirmation",
  files: "File mismatch",
  devices: "Macs differ",
  metadata: "Metadata",
  art: "Artwork",
  playlists: "Playlists",
  prep: "Cues or grid",
  native: "Native registration",
  unreadable: "Unreadable tags",
  outdated: "Old verification",
  unverified: "Never verified",
};
const fields = {
  artist: "Artist",
  title: "Title",
  year: "Year",
  album: "Album",
  genre: "Genre",
  rating: "Rating",
  comments: "Comments",
  label: "Label",
  mix: "Mix",
  remixer: "Remixer",
  composer: "Composer",
  trackNumber: "Track no.",
  albumArtist: "Album artist",
  disc: "Disc",
  isrc: "ISRC",
};
const title = (t) => t.fields.title || t.name;
const time = (s) => (s ? new Date(s).toLocaleString() : "never");
const format = (n) => n.toLocaleString();
const quantity = (n, singular, plural = singular + "s") =>
  format(n) + " " + (n === 1 ? singular : plural);
const path = (parts) => parts.join(" / ");
const position = (lists) =>
  lists.map(([parts, n]) => path(parts) + "  #" + n).join("\n");
const short = (s) => s?.slice(0, 12);
const diff = (t) => t.issues.filter((k) => k !== "unverified");
const filters = {
  all: "All records",
  different: "Needs attention",
  unresolved: "Unresolved fields",
  ...labels,
  unknown: "No XML evidence",
  unsigned: "No active sign-off",
  noArt: "No embedded cover",
  excluded: "Outside file sync",
};
let data,
  selected = location.hash.slice(1),
  limit = 100;
function el(tag, text, cls) {
  const e = document.createElement(tag);
  if (text !== undefined) e.textContent = text;
  if (cls) e.className = cls;
  return e;
}
function more(host, text, items) {
  const d = el("details"),
    box = el("div");
  d.append(el("summary", text), box);
  d.ontoggle = () => {
    if (d.open && !box.childElementCount)
      for (const i of items) box.append(el("p", i));
  };
  host.append(d);
}
function showDevice(d, index) {
  const card = el("section"),
    bar = el("div", undefined, "bar"),
    xml = d.xml;
  const name =
    d.device +
    (data.active === d.device
      ? " · active"
      : data.offered === d.device
        ? " · handoff offered"
        : "");
  bar.append(el("h2", name));
  const checkpoint =
    d.checkpoint === null ? "No checkpoint" : "Mac r" + d.checkpoint;
  bar.append(
    el("span", checkpoint, d.checkpoint === data.revision ? "ok" : "warn"),
  );
  const matches = data.tracks.filter(
    (t) => t.copies[index].file === "matches",
  ).length;
  card.append(
    bar,
    el(
      "small",
      "Last sync " +
        time(d.lastSync) +
        " · " +
        quantity(matches, "matching MP3"),
    ),
    el(
      "small",
      "Files scanned " + time(d.at) + " · r" + d.revision,
      d.stale ? "warn" : "",
    ),
  );
  if (xml) {
    card.append(
      el(
        "small",
        "XML inspected " +
          time(xml.at) +
          " · r" +
          xml.revision +
          " · " +
          quantity(xml.total, "entry", "entries"),
        xml.revision !== data.revision ? "warn" : "",
      ),
    );
    if (xml.at !== d.at)
      card.append(el("small", "XML retained from an earlier scan.", "warn"));
    if (xml.unmatched.length)
      more(
        card,
        format(xml.unmatched.length) + " unmatched XML paths",
        xml.unmatched,
      );
  } else card.append(el("small", "No collection XML inspected here.", "warn"));
  if (d.extra.length)
    more(
      card,
      format(d.extra.length) + " local files outside the hub catalog",
      d.extra,
    );
  const count = d.changes.length;
  if (d.stale)
    card.append(
      el(
        "small",
        "Catalog changed since scan. Recheck before syncing.",
        "warn",
      ),
    );
  if (count) {
    const decisions = d.changes.filter((c) => c.decision).length;
    more(
      card,
      (d.stale ? "Old preview" : "Sync preview") +
        " · " +
        quantity(count, "change") +
        " · " +
        quantity(decisions, "decision"),
      d.changes.map(
        (c) =>
          c.kind +
          " · " +
          c.name +
          (c.field.startsWith("tag:") ? " · " + c.field.slice(4) : "") +
          (c.decision
            ? " · Review required"
            : c.direction === "server"
              ? " · To Mac"
              : " · To hub"),
      ),
    );
  } else card.append(el("small", "No sync changes at scan time."));
  $("devices").append(card);
}
function categories(t) {
  const keys = ["all", ...t.issues];
  if (diff(t).length) keys.push("different");
  if (
    t.differences.some((k) => t.decisions?.[k] !== "unchanged") ||
    Object.values(t.decisions || {}).some((x) => x !== "unchanged")
  )
    keys.push("unresolved");
  if (!t.copies.length || t.copies.some((c) => c.registration === "unknown"))
    keys.push("unknown");
  if (t.copies.some((c) => c.tags?.art === "")) keys.push("noArt");
  if (!t.signed) keys.push("unsigned");
  if (!t.managed) keys.push("excluded");
  return keys;
}
function render() {
  const summary = data.active
    ? "Prep on " + data.active
    : data.offered
      ? "Handoff offered by " + data.offered
      : "No active prep Mac";
  $("revision").textContent = "Hub r" + data.revision;
  $("status").textContent =
    summary +
    " · Snapshots only · Refreshed " +
    new Date().toLocaleTimeString();
  $("devices").replaceChildren();
  data.devices.forEach(showDevice);
  if (!data.devices.length)
    $("devices").append(
      el(
        "p",
        local
          ? "No Mac snapshots yet. Scan above to compare this device."
          : "No Mac snapshots yet. Run dj on each Mac and scan from Library State. The catalog is available below.",
      ),
    );
  const last = $("filter").value;
  $("filter").replaceChildren();
  const counts = new Map();
  for (const t of data.tracks) {
    t.categories = categories(t);
    t.search = [
      t.uid,
      t.name,
      ...Object.values(t.fields),
      t.labels,
      ...t.lists.map(([p]) => path(p)),
      ...t.copies.flatMap((c) => [
        c.native?.id,
        ...Object.values(c.native?.fields || {}),
        ...Object.values(c.tags?.fields || {}),
        ...(c.native?.lists || []).map(([p]) => path(p)),
      ]),
    ]
      .join(" ")
      .toLocaleLowerCase();
    for (const k of t.categories) counts.set(k, (counts.get(k) || 0) + 1);
  }
  for (const [k, label] of Object.entries(filters)) {
    const option = el("option", label + " · " + format(counts.get(k) || 0));
    option.value = k;
    $("filter").append(option);
  }
  $("filter").value = last || "all";
  $("overview").replaceChildren();
  for (const [key, heading] of Object.entries({
    all: "All records",
    devices: "Macs differ",
    metadata: "Metadata differences",
    files: "File mismatches",
    unverified: "Never verified",
  })) {
    const chip = el("button", heading + " ");
    chip.append(el("b", format(counts.get(key) || 0)));
    chip.dataset.key = key;
    chip.onclick = () => {
      $("filter").value = key;
      $("query").value = "";
      list(true);
    };
    $("overview").append(chip);
  }
  data.tracks.sort(
    (a, b) =>
      Number(!!diff(b).length) - Number(!!diff(a).length) ||
      title(a).localeCompare(title(b)),
  );
  list(true);
}
function list(reset) {
  if (!data) return;
  for (const chip of $("overview").children)
    chip.setAttribute(
      "aria-pressed",
      String(chip.dataset.key === $("filter").value),
    );
  const box = $("list"),
    words = $("query").value.toLocaleLowerCase().trim().split(/\s+/);
  const rows = data.tracks.filter(
    (t) =>
      t.categories.includes($("filter").value) &&
      words.every((w) => t.search.includes(w)),
  );
  $("count").textContent = quantity(rows.length, "track");
  const current = rows.findIndex((t) => t.uid === selected);
  if (reset) {
    limit = Math.max(100, current + 1);
    box.scrollTop = 0;
  }
  if (current < 0) selected = rows[0]?.uid || "";
  box.replaceChildren();
  if (!rows.length) {
    box.append(el("p", "No tracks match this filter."));
    $("detail").replaceChildren(
      el("p", "Change the filter or clear your search."),
    );
    return;
  }
  for (const t of rows.slice(0, limit)) {
    const button = el("button");
    button.setAttribute("aria-current", String(t.uid === selected));
    button.append(el("b", title(t)), el("small", t.fields.artist || t.name));
    const differences = diff(t).map((k) => labels[k]);
    button.append(
      el(
        "span",
        differences.join(" · ") || (t.managed ? t.source : "Outside file sync"),
        differences.length ? "warn" : "",
      ),
    );
    button.onclick = () => {
      box
        .querySelector("[aria-current=true]")
        ?.setAttribute("aria-current", "false");
      selected = t.uid;
      button.setAttribute("aria-current", "true");
      history.replaceState(null, "", "#" + selected);
      detail(t);
    };
    box.append(button);
  }
  if (limit < rows.length) {
    const next = el("button", "Show more tracks", "more");
    next.onclick = () => {
      const start = limit;
      limit += 100;
      list(false);
      box.children[start].focus();
    };
    box.append(next);
  }
  const row = box.querySelector("[aria-current=true]");
  if (reset && current > 0)
    box.scrollTop = row.offsetTop - box.firstChild.offsetTop;
  detail(rows[Math.max(0, current)]);
}
function table(host, headers) {
  const wrapper = el("div", undefined, "table"),
    grid = el("table");
  wrapper.append(grid);
  host.append(wrapper);
  function row(values, changed = false, head = false) {
    const tr = el("tr", undefined, changed ? "diff" : "");
    values.forEach((v, i) => {
      const cell = el(head || i === 0 ? "th" : "td", v || "—");
      if (cell.tagName === "TH") cell.scope = head ? "col" : "row";
      tr.append(cell);
    });
    grid.append(tr);
  }
  row(headers, false, true);
  return row;
}
function detail(t) {
  const host = $("detail"),
    names = data.devices.map((d) => d.device);
  host.scrollTop = 0;
  host.replaceChildren(
    el("h2", title(t)),
    el("p", t.name),
    el(
      "p",
      t.source +
        " · " +
        (t.managed ? "Managed MP3" : t.review || "Outside file sync"),
    ),
  );
  if (t.decisions)
    host.append(
      el(
        "p",
        "Confirmed fields · " +
          Object.entries(t.decisions)
            .map(([key, kind]) => (fields[key] || key) + " · " + kind)
            .join(" / "),
      ),
    );
  reviewUI.attach(host, t);
  if (t.across.length)
    host.append(
      el("p", "Mac snapshots differ in " + t.across.join(", ") + ".", "warn"),
    );
  if (t.published)
    host.append(
      el(
        "p",
        "Published by " +
          t.published.device +
          " · " +
          time(t.published.at) +
          (t.issues.includes("outdated")
            ? " · catalog entry has changed"
            : "") +
          (t.signed
            ? " · signed off on active Mac"
            : " · no current active sign-off"),
      ),
    );
  else
    host.append(
      el(
        "p",
        "No published prep verification. " +
          (t.source === "Staging"
            ? "Use Rekordbox prep for verification."
            : "The assisted prep workflow covers Staging admissions only."),
      ),
    );
  if (t.copies.length) {
    const devices = table(host, ["Snapshot", ...names]);
    devices(
      ["File", ...t.copies.map((c) => c.file)],
      t.issues.includes("files"),
    );
    devices(
      [
        "XML path",
        ...t.copies.map((c) =>
          c.native ? "ID " + c.native.id : c.registration,
        ),
      ],
      t.issues.includes("native"),
    );
    devices(
      [
        "Cues / grid",
        ...t.copies.map((c) =>
          c.native
            ? c.native.marks + " marks, " + c.native.segments + " segments"
            : null,
        ),
      ],
      t.issues.includes("prep"),
    );
    devices([
      "Verification",
      ...t.copies.map((c) =>
        c.receipt
          ? time(c.receipt.at) + (c.receipt.current ? "" : " · outdated")
          : "None",
      ),
    ]);
    t.copies.forEach((c, i) => {
      if (c.flags.length)
        host.append(el("p", names[i] + " · " + c.flags.join(" · "), "warn"));
    });
    if (t.issues.includes("files"))
      host.append(
        el(
          "p",
          "Review both versions in Sync. A tag edit can change file bytes.",
          "warn",
        ),
      );
    if (t.issues.includes("prep"))
      host.append(
        el(
          "p",
          "Check cues and grids in Rekordbox and confirm Export BeatGrid information is enabled before publishing.",
          "warn",
        ),
      );
  }
  host.append(el("h3", "Metadata and playlists"));
  const sources = [
    t.fields,
    ...t.copies.flatMap((c) => [c.tags?.fields, c.native?.fields]),
  ];
  const row = table(host, [
    "Field",
    "Hub",
    ...names.flatMap((n) => [n + " ID3", n + " XML"]),
  ]);
  for (const [k, label] of Object.entries(fields)) {
    const values = sources.map((f) => f?.[k]);
    if (values.some(Boolean))
      row([label, ...values], t.differences.includes(k));
  }
  row(
    [
      "Cover hash",
      null,
      ...t.copies.flatMap((c) => [
        c.tags ? short(c.tags.art) || "None" : null,
        null,
      ]),
    ],
    t.differences.includes("art"),
  );
  row(
    [
      "Playlists",
      position(t.lists),
      ...t.copies.flatMap((c) => [null, position(c.native?.lists || [])]),
    ],
    t.issues.includes("playlists"),
  );
  if (t.labels) host.append(el("p", "Libsync labels · " + t.labels));
  host.append(
    el(
      "p",
      "A dash means empty or unavailable. Highlights compare populated values. XML inspection time cannot establish when you exported. Verify native My Tag and intelligent playlist rules in Rekordbox.",
    ),
  );
  more(host, "Track ID and fingerprints", [
    "ID · " + t.uid,
    "Hub MP3 · " + t.sha256,
    ...t.copies.flatMap((c, i) => [
      names[i] + " MP3 · " + (c.bytes || "unknown"),
      names[i] + " prep · " + (c.native?.prep || "unknown"),
    ]),
  ]);
}
async function request(route, options) {
  const response = await fetch(route, { cache: "no-store", ...options });
  const body = await response.json();
  if (!response.ok) throw Error(body.error || "Request failed");
  return body;
}
async function load(scan = false) {
  $("refresh").disabled =
    $("scan").disabled =
    $("xml").disabled =
    $("clear").disabled =
      true;
  $("warning").hidden = true;
  try {
    if (scan) {
      const file = $("xml").files[0];
      if (file && (!file.size || file.size > 64 * 1024 ** 2))
        throw Error("Choose a nonempty collection XML up to 64 MB.");
      $("result").textContent = "Reading files and checking the catalog…";
      const result = await request("/api/observations", {
        method: "POST",
        headers: { "X-libsync": "1" },
        body: file || "",
      });
      $("result").textContent =
        result.device +
        " · " +
        format(result.files) +
        " files checked" +
        (result.inspected ? " · XML inspected" : "");
      $("xml").value = "";
      fileChanged();
    }
    data = await request("/observations");
    render();
  } catch (e) {
    if (scan) $("result").textContent = "";
    $("warning").textContent =
      e.message +
      ". " +
      (data
        ? "Showing the previous snapshot."
        : "Check your connection and refresh.");
    $("warning").hidden = false;
  } finally {
    $("refresh").disabled =
      $("scan").disabled =
      $("xml").disabled =
      $("clear").disabled =
        false;
  }
}
function fileChanged() {
  const chosen = !!$("xml").files.length;
  $("scan").textContent = chosen ? "Scan files and XML" : "Scan files";
  $("clear").hidden = !chosen;
}
$("scanBox").hidden = !local;
$("desk").hidden = local;
if (local) {
  $("home").textContent = "Library";
  request("/api/status")
    .then((status) => {
      $("scanTitle").textContent = "Scan " + status.device;
      if (status.pending)
        $("result").textContent =
          "Interrupted sync. Resume it in Sync before scanning.";
    })
    .catch(() => {
      $("scanTitle").textContent = "Scan this Mac";
    });
}
$("refresh").onclick = () => load();
$("query").oninput = $("filter").onchange = () => list(true);
$("scan").onclick = () => load(true);
$("xml").onchange = fileChanged;
$("clear").onclick = () => {
  $("xml").value = "";
  fileChanged();
};
load();

// Keep any queued field decisions and replace only the selected evidence.
function selectEvidence(id) {
  if ($("review").open) return;
  $("query").value = "";
  $("filter").value = "all";
  selected = id;
  list(true);
  $("list").querySelector('[aria-current="true"]')?.scrollIntoView({block:"nearest"});
}
