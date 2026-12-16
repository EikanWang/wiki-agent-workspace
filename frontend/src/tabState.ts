/**
 * Where this browser tab is (activity, view, open PR, Agent Studio location…). A reload restores the tab's own
 * place from sessionStorage, so another tab or device of the same account that moved elsewhere meanwhile does not
 * change it; localStorage keeps the last place of any tab, for a new tab or a reopened browser.
 */
function session(): Storage | null {
  try {
    return window.sessionStorage;
  } catch {
    return null;
  }
}

export function tabGet(key: string): string | null {
  try {
    return session()?.getItem(key) ?? localStorage.getItem(key);
  } catch {
    return null;
  }
}

/** Remember `value` for this tab, and in localStorage when `shared` (pass false when the caller writes it there). */
export function tabSet(key: string, value: string | null, shared = true): void {
  try {
    const s = session();
    if (value === null) s?.removeItem(key);
    else s?.setItem(key, value);
  } catch {
    /* ignore quota errors */
  }
  try {
    if (!shared) return;
    if (value === null) localStorage.removeItem(key);
    else localStorage.setItem(key, value);
  } catch {
    /* ignore quota errors */
  }
}
