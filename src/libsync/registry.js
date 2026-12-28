/**
 * @typedef {{
 *   id: string, title: string | (()=>string), shortcut?: string,
 *   available?: () => boolean, run: () => void,
 *   accepts?: (event: KeyboardEvent) => boolean, repeat?: boolean
 * }} CatalogCommand
 */

/**
 * Each caller names a command. Recheck availability at invocation because
 * a palette, toolbar or keyboard shortcut can outlive its original selection.
 * @param {Pick<typeof import("tinykeys"),"parseKeybinding"|"matchKeybindingPress">} keys
 */
function commandRegistry(keys) {
  /** @type {Map<string, CatalogCommand>} */
  const items = new Map();
  /** @type {Map<string, {id: string, press: ReturnType<typeof keys.parseKeybinding>[number]}>} */
  const bindings = new Map();

  /** @param {CatalogCommand} item */
  function add(item) {
    if (items.has(item.id)) throw Error("Duplicate command " + item.id);
    const shortcut = item.shortcut;
    if (shortcut) {
      const combos = shortcut.startsWith("Mod+")
        ? ["Meta", "Control"].map((mod) => shortcut.replace("Mod", mod))
        : [shortcut];
      for (const combo of combos) {
        if (bindings.has(combo.toLowerCase()))
          throw Error("Duplicate shortcut " + combo);
        const presses = keys.parseKeybinding(combo);
        if (presses.length !== 1) throw Error("Expected one chord");
        bindings.set(combo.toLowerCase(), { id: item.id, press: presses[0] });
      }
    }
    items.set(item.id, item);
  }

  /** @param {CatalogCommand} item */
  function enabled(item) {
    return !item.available || item.available();
  }

  /** @param {string} id */
  function run(id) {
    const item = items.get(id);
    if (!item || !enabled(item)) return false;
    item.run();
    return true;
  }

  /** @param {KeyboardEvent} event */
  function keyboard(event) {
    if (event.defaultPrevented || event.isComposing) return false;
    for (const { id, press } of bindings.values()) {
      if (!keys.matchKeybindingPress(event, press)) continue;
      const item = items.get(id);
      if (!item || (item.accepts && !item.accepts(event)) || !enabled(item))
        return false;
      event.preventDefault();
      if (!event.repeat || item.repeat) item.run();
      return true;
    }
    return false;
  }
  return {
    add,
    run,
    keyboard,
    available: () => Array.from(items.values()).filter(enabled),
  };
}
