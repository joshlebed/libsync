// State shared by the hosted panel and the offline shell. No DOM or network dependencies.
/**
 * @typedef {{fields: Record<string,string>, name:string, playlists?:string[][], spotify?:string, art?:string, allowDuplicate?:boolean, deleteSource?:boolean}} Draft
 * @typedef {{id:string, version:number, state:"waiting"|"error"|"review"|"dismissed"|"admitted"|"archived", name:string, draft?:Draft, base?:string, sent?:string, theirs?:Draft, epoch?:number, fault?:string, retry?:boolean, [key:string]: unknown}} Arrival
 */
function stagingModel() {
  const KEEP = new Set([
    "base",
    "sent",
    "theirs",
    "fault",
    "retry",
    "epoch",
    "found",
  ]);
  /** @param {string} t */
  const fold = (t) => (t || "").normalize("NFC").toLowerCase();
  /** @param {string[]} a @param {string[]} b */
  const alike = (a, b) =>
    a.length === b.length && a.every((part, i) => fold(part) === fold(b[i]));
  /** @param {unknown} v */
  const canon = (v) =>
    JSON.stringify(v, (k, x) =>
      x && typeof x === "object" && !Array.isArray(x)
        ? Object.fromEntries(
            Object.entries(x).sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0)),
          )
        : x,
    );
  /** Ignore empty fields only when comparing working copies.
   * @param {Draft} d */
  const snap = (d) =>
    canon({
      ...d,
      fields: Object.fromEntries(
        Object.entries(d.fields).filter(([, v]) => v !== ""),
      ),
    });
  /** @param {Arrival} r */
  const dirty = (r) =>
    r.state === "review" && !!r.draft && snap(r.draft) !== r.base;

  /** Preserve the object under the user's cursor when a poll or save returns.
   * @param {Map<string,Arrival>} old @param {Arrival[]} incoming */
  function reconcile(old, incoming) {
    /** @type {Arrival[]} */
    const fresh = [];
    /** @type {string[]} */
    const lost = [];
    const items = incoming.map((f) => {
      const r = old.get(f.id);
      if (!r) {
        if (f.draft) f.base = snap(f.draft);
        fresh.push(f);
        return f;
      }
      if (f.version < r.version) return r;
      const mine = r.draft,
        own = mine && snap(mine),
        edited = !!mine && r.base !== undefined && own !== r.base;
      for (const k of Object.keys(r))
        if (!(k in f) && !KEEP.has(k)) delete r[k];
      Object.assign(r, f);
      if (!f.draft) {
        if (edited) lost.push(f.name);
        return r;
      }
      const theirs = snap(f.draft);
      if (!edited || !["review", "dismissed"].includes(f.state)) {
        if (edited) lost.push(f.name);
        if (mine && own === theirs) r.draft = mine;
        else r.epoch = (r.epoch || 0) + 1;
        r.base = theirs;
        delete r.theirs;
        delete r.sent;
        delete r.fault;
        delete r.retry;
      } else {
        r.draft = mine;
        if (theirs === own || theirs === r.sent || theirs === r.base) {
          r.base = theirs;
          if (r.theirs) {
            delete r.theirs;
            r.epoch = (r.epoch || 0) + 1;
          }
        } else {
          if (!r.theirs || snap(r.theirs) !== theirs)
            r.epoch = (r.epoch || 0) + 1;
          r.theirs = f.draft;
        }
      }
      return r;
    });

    return { items, fresh, lost };
  }
  return { fold, alike, canon, snap, dirty, reconcile };
}
