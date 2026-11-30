const theme = document.querySelector("#theme");
const storageKey = "shift-manager-theme";

function applyTheme(value) {
  if (["light", "dark", "system"].includes(value)) {
    document.documentElement.dataset.theme = value;
    theme.value = value;
  }
}

try {
  applyTheme(localStorage.getItem(storageKey));
} catch {
  // The selector still works when browser storage is unavailable.
}

theme.addEventListener("change", () => {
  applyTheme(theme.value);
  try {
    localStorage.setItem(storageKey, theme.value);
  } catch {
    // Keep the selected appearance for this page.
  }
});

if ("serviceWorker" in navigator && window.isSecureContext) {
  navigator.serviceWorker.register("/service-worker.js").catch(() => {
    // The online shell remains usable if the browser blocks registration.
  });
}
