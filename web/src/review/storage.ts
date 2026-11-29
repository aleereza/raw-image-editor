// The browser remembers the review page's choices (the open tab, the panel, the history); storage may be blocked, as
// in a private window, and then a choice still applies until the page reloads.

export function stored(key: string): string | null {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}

export function remember(key: string, value: string): void {
  try {
    localStorage.setItem(key, value);
  } catch {
    // not remembered; it still applies until the page reloads
  }
}
