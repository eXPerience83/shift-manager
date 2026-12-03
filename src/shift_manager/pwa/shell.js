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

const desktop = matchMedia("(min-width: 62rem)");
const toggle = document.querySelector(".sidebar-toggle");

if (toggle) {
  const sidebar = document.querySelector("#sidebar");
  const syncNavigation = () => {
    toggle.hidden = !desktop.matches;
    const collapsed = desktop.matches && sidebar.hasAttribute("data-collapsed");
    toggle.setAttribute("aria-expanded", String(!collapsed));
  };
  desktop.addEventListener("change", syncNavigation);
  toggle.addEventListener("click", () => {
    const collapsed = sidebar.toggleAttribute("data-collapsed");
    toggle.setAttribute("aria-expanded", String(!collapsed));
    try {
      localStorage.setItem("shift-manager-nav-collapsed", String(collapsed));
    } catch {
      // Navigation still works without browser storage.
    }
  });
  try {
    sidebar.toggleAttribute(
      "data-collapsed",
      localStorage.getItem("shift-manager-nav-collapsed") === "true",
    );
  } catch {
    // Leave navigation open by default.
  }
  syncNavigation();
}

const connection = document.querySelector("[data-connection]");
if (connection) {
  let needsRefresh = !navigator.onLine;
  const showConnection = () => {
    const offline = !navigator.onLine;
    needsRefresh ||= offline;
    connection.hidden = !needsRefresh;
    connection.textContent = offline ? connection.dataset.offline : connection.dataset.reconnected;
    for (const control of document.querySelectorAll("[data-queue-write] button")) {
      control.disabled = needsRefresh;
    }
  };
  document.addEventListener("submit", (event) => {
    if (event.target.matches("[data-queue-write]") && (needsRefresh || !navigator.onLine)) {
      event.preventDefault();
      showConnection();
    }
  });
  window.addEventListener("online", showConnection);
  window.addEventListener("offline", showConnection);
  window.addEventListener("pageshow", (event) => {
    needsRefresh ||= event.persisted;
    showConnection();
  });
  showConnection();
}
