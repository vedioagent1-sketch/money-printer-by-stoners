// System / Light / Dark. The choice is remembered in this browser only.
const KEY = 'factory-theme';

export function current() {
  try { return localStorage.getItem(KEY) || 'system'; } catch { return 'system'; }
}

export function apply(choice = current()) {
  const root = document.documentElement;
  if (choice === 'light' || choice === 'dark') root.dataset.theme = choice;
  else delete root.dataset.theme;
  try { localStorage.setItem(KEY, choice); } catch { /* private window: not remembered */ }
}
