const theme = document.querySelector("#theme");
const storageKey = "shift-manager-theme";

function applyTheme(value) {
  if (theme && ["light", "dark", "system"].includes(value)) {
    document.documentElement.dataset.theme = value;
    theme.value = value;
  }
}

try {
  applyTheme(localStorage.getItem(storageKey));
} catch {
  // The selector still works when browser storage is unavailable.
}

theme?.addEventListener("change", () => {
  applyTheme(theme.value);
  try {
    localStorage.setItem(storageKey, theme.value);
  } catch {
    // Keep the selected appearance for this page.
  }
});

const palette = document.querySelector("#palette");
const paletteKey = "shift-manager-palette";

function applyPalette(value) {
  if (palette && Array.from(palette.options).some((option) => option.value === value)) {
    const display = document.documentElement.dataset;
    display.palette = value === "organization" ? display.defaultPalette : value;
    palette.value = value;
  }
}

try {
  applyPalette(localStorage.getItem(paletteKey));
} catch {
  // The selector still works when browser storage is unavailable.
}

palette?.addEventListener("change", () => {
  applyPalette(palette.value);
  try {
    localStorage.setItem(paletteKey, palette.value);
  } catch {
    // Keep the palette for this page.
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

const agentFrame = document.querySelector(".agent-frame");
const agentNavigation = agentFrame?.querySelector(".sidebar nav");
if (agentFrame && agentNavigation) {
  const updateMobileNavigationSpace = () => {
    if (desktop.matches) return;
    const navigationHeight = agentNavigation.getBoundingClientRect().height;
    const textSize = parseFloat(getComputedStyle(document.documentElement).fontSize);
    const reservedSpace = Math.ceil(navigationHeight + textSize);
    const mobileNavigationSpace = `calc(${reservedSpace}px + env(safe-area-inset-bottom, 0px))`;
    document.documentElement.style.setProperty(
      "--measured-mobile-nav-space",
      mobileNavigationSpace,
    );
  };
  updateMobileNavigationSpace();
  window.addEventListener("resize", updateMobileNavigationSpace, { passive: true });
  if ("ResizeObserver" in window) {
    new ResizeObserver(updateMobileNavigationSpace).observe(agentNavigation);
  }
}

function queueDiagnostics(panel, connectionState) {
  if (!panel) return () => {};

  const toggle = panel.querySelector("[data-record-diagnostics]");
  const preview = panel.querySelector("[data-diagnostics-preview]");
  const download = panel.querySelector("[data-download-diagnostics]");
  const states = ["offline", "refreshing", "current"];
  const events = [];
  const report = () => JSON.stringify({ version: panel.dataset.version, events }, null, 2);

  const clear = () => {
    toggle.checked = false;
    events.length = 0;
    preview.value = "";
    download.disabled = true;
  };

  toggle.addEventListener("change", () => {
    if (toggle.checked) record(connectionState());
    else clear();
  });
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) clear();
  });
  window.addEventListener("pagehide", clear);
  document.querySelector('form[action="/sign-out/"]')?.addEventListener("submit", clear);

  download.addEventListener("click", () => {
    if (!toggle.checked || !events.length || !window.confirm(panel.dataset.confirm)) return;
    if (!toggle.checked) return;
    const blob = new Blob([report()], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = "shift-manager-queue-diagnostics.json";
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 0);
  });

  function record(state) {
    if (
      !toggle.checked ||
      document.hidden ||
      !states.includes(state) ||
      events[events.length - 1] === state
    ) {
      return;
    }
    events.push(state);
    if (events.length > 32) events.shift();
    preview.value = report();
    download.disabled = false;
  }

  clear();
  return record;
}

const connection = document.querySelector("[data-connection]");
if (connection) {
  const snapshot = document.querySelector("[data-queue-snapshot]");
  const updateLink = snapshot.querySelector("[data-queue-refresh]");
  const categoryNotice = document.querySelector("[data-queue-category-notice]");
  const refreshFocusKey = "shift-manager-queue-refresh-focus";
  const refreshFocusTarget = JSON.stringify([updateLink.href, snapshot.dataset.queueSnapshot]);
  try {
    const target = sessionStorage.getItem(refreshFocusKey);
    sessionStorage.removeItem(refreshFocusKey);
    if (target === refreshFocusTarget && location.href === updateLink.href) updateLink.focus();
  } catch {
    // Queue refresh also works when session storage is unavailable.
  }
  const endpoint = new URL(connection.dataset.snapshotUrl, location.href);
  endpoint.searchParams.set("lifecycle", "1");
  endpoint.searchParams.set("transfer", "1");
  const params = new URL(location.href).searchParams;
  if (params.get("view") === "absent") endpoint.searchParams.set("view", "absent");
  if (params.has("page")) endpoint.searchParams.set("page", params.get("page"));

  let needsRefresh = !navigator.onLine;
  const connectionState = () => {
    if (!navigator.onLine) return "offline";
    return needsRefresh ? "refreshing" : "current";
  };
  let recordConnection = () => {};
  try {
    recordConnection = queueDiagnostics(
      document.querySelector("[data-queue-diagnostics]"),
      connectionState,
    );
  } catch {
    // The queue must work even when diagnostic setup fails.
  }
  const reportConnection = () => {
    try {
      recordConnection(connectionState());
    } catch {
      // A diagnostic failure cannot prevent reconnecting or updating controls.
    }
  };
  let submitting = false;
  let timer;
  let pending;
  let wake = false;
  const visibleOnline = () => !document.hidden && navigator.onLine;
  const showConnection = (recovered = false) => {
    reportConnection();
    connection.hidden = !needsRefresh && !recovered;
    connection.toggleAttribute("data-current", recovered);
    const message = recovered
      ? connection.dataset.recovered
      : navigator.onLine
        ? connection.dataset.reconnected
        : connection.dataset.offline;
    if (connection.textContent !== message) connection.textContent = message;
    for (const control of snapshot.querySelectorAll("[data-queue-write] button")) {
      control.disabled = needsRefresh;
    }
  };

  function schedule(delay = 15_000 + Math.random() * 5_000) {
    clearTimeout(timer);
    if (!pending && !submitting && visibleOnline()) timer = setTimeout(refresh, delay);
  }

  function reloadQueue() {
    // Use the full queue URL so sign-in returns to the page, not the fragment.
    submitting = true;
    location.replace(updateLink.href);
  }

  async function refresh() {
    if (pending || submitting || !visibleOnline()) return;
    wake = false;
    let recovered = false;
    const controller = new AbortController();
    pending = controller;
    const timeout = setTimeout(() => controller.abort(), 8_000);
    try {
      const response = await fetch(endpoint, {
        cache: "no-store",
        mode: "same-origin",
        redirect: "manual",
        signal: controller.signal,
      });
      if (response.type === "opaqueredirect" || [403, 404].includes(response.status)) {
        reloadQueue();
        return;
      }
      if (!response.ok) throw new Error("Queue refresh failed");
      const html = await response.text();
      if (controller.signal.aborted || !visibleOnline()) return;
      const view = new DOMParser().parseFromString(html, "text/html");
      const next = view.querySelector("[data-queue-snapshot]");
      if (!next) throw new Error("Missing queue snapshot");
      if (
        next.dataset.queueSnapshot !== snapshot.dataset.queueSnapshot ||
        next.dataset.shellState !== snapshot.dataset.shellState ||
        response.headers.get("Content-Language") !== document.documentElement.lang
      ) {
        // Reload when identity, navigation, scope, user-menu or language state changes.
        if (
          next.dataset.queueSnapshot === snapshot.dataset.queueSnapshot &&
          snapshot.contains(document.activeElement)
        ) {
          try {
            sessionStorage.setItem(refreshFocusKey, refreshFocusTarget);
          } catch {
            // Reload even if focus cannot be carried to the new document.
          }
        }
        reloadQueue();
        return;
      }
      const current = snapshot.querySelectorAll("[data-queue-region]");
      const incoming = next.querySelectorAll("[data-queue-region]");
      if (incoming.length !== current.length) throw new Error("Invalid queue snapshot");

      // Use the server's fresh masked token, including when another tab
      // signed in as the same user. Normalize both trees for DOM comparison.
      const token = next.dataset.csrfToken;
      if (!token || token === "NOTPROVIDED") throw new Error("Missing queue CSRF token");
      for (const root of [document, next]) {
        for (const input of root.querySelectorAll('input[name="csrfmiddlewaretoken"]')) {
          input.value = token;
        }
      }

      // Preserve the operation across polls, but rotate it after reauthentication.
      const operation = snapshot.querySelector('input[name="operation"]');
      const replacement = next.querySelector('input[name="operation"]');
      const sameForm =
        operation?.dataset.creationScope &&
        operation.dataset.creationScope === replacement?.dataset.creationScope;
      if (sameForm) {
        replacement.value = operation.value;
      }

      const focused = document.activeElement;
      const selection = new Map(
        Array.from(snapshot.querySelectorAll("select[data-queue-focus]"), (select) => [
          select.dataset.queueFocus,
          select.value,
        ]),
      );
      for (const button of next.querySelectorAll('button[value="transfer"]')) {
        button.disabled = false;
      }
      for (const [index, region] of current.entries()) {
        if (region.isEqualNode(incoming[index])) continue;
        // A poll may replace the whole creation form. Keep a draft only within
        // the same session and only while the server still offers the field.
        if (sameForm) {
          const draft = region.querySelector("#arrival-name");
          const field = incoming[index].querySelector("#arrival-name");
          if (draft && field) field.replaceWith(draft);
        }
        region.replaceWith(incoming[index]);
      }
      for (const select of snapshot.querySelectorAll("select[data-queue-focus]")) {
        const previous = selection.get(select.dataset.queueFocus);
        if (Array.from(select.options).some((option) => option.value === previous)) {
          select.value = previous;
        }
      }
      const previousCategory = selection.get("category");
      if (previousCategory && snapshot.querySelector("#category")?.value !== previousCategory) {
        categoryNotice.hidden = false;
        categoryNotice.textContent = categoryNotice.dataset.message;
      }
      // Moving the arrival draft between forms can detach and reattach the same
      // node. Its connection is restored before the browser restores focus.
      if (
        focused?.id === "arrival-name" &&
        focused.isConnected &&
        document.activeElement !== focused
      ) {
        focused.focus({ preventScroll: true });
      } else if (focused && !focused.isConnected) {
        const key = focused.dataset.queueFocus;
        const replacement =
          key && snapshot.querySelector(`[data-queue-focus="${CSS.escape(key)}"]`);
        if (replacement) replacement.focus({ preventScroll: true });
        else updateLink.focus();
      }
      recovered = needsRefresh;
      needsRefresh = false;
    } catch {
      if (!controller.signal.aborted || (visibleOnline() && !submitting)) needsRefresh = true;
    } finally {
      clearTimeout(timeout);
      pending = undefined;
      showConnection(recovered);
      schedule(wake ? 0 : undefined);
    }
  }

  snapshot.addEventListener("change", (event) => {
    if (event.target.id === "category" && event.target.value) {
      categoryNotice.hidden = true;
      categoryNotice.textContent = "";
    }
  });
  document.addEventListener("submit", (event) => {
    if (!event.target.matches("[data-queue-write]")) return;
    if (needsRefresh || submitting || !navigator.onLine) {
      event.preventDefault();
      return;
    }
    const confirmation = event.submitter?.dataset.confirm;
    if (confirmation && !window.confirm(confirmation)) {
      event.preventDefault();
      return;
    }
    submitting = true;
    clearTimeout(timer);
    pending?.abort();
  });
  window.addEventListener("pagehide", () => {
    submitting = true;
    clearTimeout(timer);
    pending?.abort();
  });
  window.addEventListener("offline", () => {
    clearTimeout(timer);
    pending?.abort();
    needsRefresh = true;
    showConnection();
  });
  const refreshOnReturn = () => {
    wake = true;
    schedule(0);
  };
  window.addEventListener("online", () => {
    refreshOnReturn();
    reportConnection();
  });
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) {
      clearTimeout(timer);
      pending?.abort();
    } else {
      refreshOnReturn();
    }
  });
  window.addEventListener("pageshow", (event) => {
    if (event.persisted) {
      submitting = false;
      needsRefresh = true;
      showConnection();
      schedule(0);
    }
  });
  showConnection();
  schedule();
}

const visitForm = document.querySelector("[data-visit-form]");
if (visitForm) {
  let submitting = false;
  let checking = false;
  const finishStatus = visitForm.querySelector("[data-finish-status]");
  const agentFrame = visitForm.closest(".agent-frame");
  const actionBar = visitForm.querySelector(".visit-action-bar");
  const toggle = actionBar.querySelector(".visit-transfer-toggle");
  if (toggle) {
    const panel = visitForm.querySelector("#visit-transfer");
    const mobile = matchMedia("(max-width: 61.99rem)");
    let expanded = Boolean(
      panel.querySelector(".errorlist") || visitForm.querySelector("[data-transfer-error]"),
    );
    const showTransfer = () => {
      toggle.hidden = !mobile.matches;
      toggle.setAttribute("aria-expanded", String(expanded));
      panel.hidden = mobile.matches && !expanded;
    };
    toggle.addEventListener("click", () => {
      expanded = !expanded;
      showTransfer();
    });
    actionBar.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && mobile.matches && expanded) {
        expanded = false;
        showTransfer();
        toggle.focus();
      }
    });
    mobile.addEventListener("change", () => {
      const transferFocus = document.activeElement === toggle;
      if (panel.contains(document.activeElement)) expanded = true;
      showTransfer();
      if (transferFocus && toggle.hidden) panel.querySelector("select").focus();
    });
    showTransfer();
  }

  // Native focus scrolling can run before the fixed bar or navigation changes size.
  const keepFocusVisible = () => {
    const field = document.activeElement;
    if (!visitForm.contains(field) || actionBar.contains(field)) return;
    const rect = field.getBoundingClientRect();
    const limit = Math.min(innerHeight, actionBar.getBoundingClientRect().top);
    if (rect.top < 6 || rect.bottom > limit - 6) {
      field.scrollIntoView({ block: "center", inline: "nearest" });
    }
  };
  const measureActions = () => {
    const height = Math.ceil(actionBar.getBoundingClientRect().height);
    document.documentElement.style.setProperty("--visit-action-space", `${height + 6}px`);
    keepFocusVisible();
  };
  new ResizeObserver(measureActions).observe(actionBar);
  window.addEventListener("resize", keepFocusVisible);
  visitForm.addEventListener("focusin", (event) => {
    // Keep the action bar stationary when a pointer first focuses a submit button.
    if (event.target.matches("input, select, textarea")) {
      agentFrame?.setAttribute("data-visit-focused", "");
    }
    requestAnimationFrame(keepFocusVisible);
  });
  visitForm.addEventListener("focusout", (event) => {
    if (!visitForm.contains(event.relatedTarget)) {
      agentFrame?.removeAttribute("data-visit-focused");
    }
  });
  const invalidField = visitForm.querySelector('[aria-invalid="true"]');
  if (invalidField) invalidField.focus();
  const warnBeforeLeaving = (event) => {
    event.preventDefault();
    event.returnValue = "";
  };
  const draftChanged = () => {
    window.addEventListener("beforeunload", warnBeforeLeaving);
  };
  visitForm.addEventListener("input", draftChanged);
  visitForm.addEventListener("change", draftChanged);
  if (visitForm.hasAttribute("data-returned-draft")) draftChanged();
  const finishRequest = (method, body) =>
    fetch(window.location.href, {
      method,
      body,
      headers: { "X-Visit-Completion": "1" },
      redirect: "manual",
      cache: "no-store",
      signal: AbortSignal.timeout?.(15000),
    });
  const clearDraft = () => {
    window.removeEventListener("beforeunload", warnBeforeLeaving);
    visitForm.remove();
  };
  const leaveVisit = () => {
    clearDraft();
    window.location.replace(document.querySelector("[data-visit-queue]").href);
  };
  const lostAccess = (response) =>
    response.type === "opaqueredirect" || [401, 403, 404].includes(response.status);
  const announceFinish = (message) => {
    finishStatus.textContent = message;
    finishStatus.hidden = false;
    finishStatus.focus();
  };
  const showFinishConflict = () => {
    visitForm.before(finishStatus);
    clearDraft();
    announceFinish(finishStatus.dataset.conflict);
  };
  const showFinishErrors = (form) => {
    for (const errors of visitForm.querySelectorAll(".errorlist")) errors.remove();
    for (const errors of form.querySelectorAll(".errorlist")) {
      const field = errors.closest(".form-field")?.querySelector("[name]");
      const target = field && visitForm.elements.namedItem(field.name)?.closest(".form-field");
      (target || finishStatus.parentElement).prepend(errors);
    }
    for (const field of visitForm.querySelectorAll(".visit-fields [name]")) {
      const returned = form.elements.namedItem(field.name);
      if (!returned) continue;
      for (const attribute of ["aria-invalid", "aria-describedby"]) {
        let value = returned.getAttribute(attribute);
        if (attribute === "aria-describedby" && field.name === "notes" && noteCounter) {
          value = [value, noteCounter.id].filter(Boolean).join(" ");
        }
        if (value === null) field.removeAttribute(attribute);
        else field.setAttribute(attribute, value);
      }
    }
    const invalid = visitForm.querySelector('[aria-invalid="true"]');
    const error = visitForm.querySelector(".errorlist");
    if (!invalid && error) error.tabIndex = -1;
    return invalid || error;
  };
  const checkFinish = async () => {
    checking = true;
    try {
      const response = await finishRequest("HEAD");
      const revision = response.headers.get("X-Visit-Revision");
      if (lostAccess(response) || response.status === 409) {
        leaveVisit();
      } else if (
        response.status === 204 &&
        revision &&
        revision !== visitForm.elements.revision.value
      ) {
        showFinishConflict();
      } else if (response.status === 204 && revision) {
        checking = false;
        announceFinish(finishStatus.dataset.retry);
      } else {
        announceFinish(finishStatus.dataset.check);
      }
    } catch {
      announceFinish(finishStatus.dataset.check);
    }
  };
  const finish = async (fields) => {
    try {
      fields.set("action", "finish");
      const response = await finishRequest("POST", fields);
      if (
        lostAccess(response) ||
        (response.status === 204 && response.headers.get("X-Visit-Completion") === "finished")
      ) {
        leaveVisit();
        return;
      }
      if (response.status === 409) {
        showFinishConflict();
        return;
      }
      if (response.status === 400) {
        const returned = new DOMParser()
          .parseFromString(await response.text(), "text/html")
          .querySelector("[data-visit-form][data-returned-draft]");
        if (returned) {
          finishStatus.hidden = true;
          return showFinishErrors(returned);
        }
      }
    } catch {
      // The server might already have committed the close. Check before allowing another POST.
    }
    await checkFinish();
    return null;
  };
  visitForm.addEventListener("submit", async (event) => {
    const transfer = event.submitter?.value === "transfer";
    if (submitting || (checking && transfer)) {
      event.preventDefault();
      return;
    }
    const confirmation = event.submitter?.dataset.confirm;
    if (confirmation && !window.confirm(confirmation)) {
      event.preventDefault();
      return;
    }
    submitting = true;
    if (!finishStatus || transfer) {
      window.removeEventListener("beforeunload", warnBeforeLeaving);
      return;
    }
    event.preventDefault();
    // Capture successful controls before disabling them, including the current CSRF and revision.
    const fields = checking ? null : new URLSearchParams(new FormData(visitForm));
    const controls = visitForm.querySelectorAll(
      ':is(input:not([type="hidden"]), select, textarea, button):enabled',
    );
    for (const control of controls) control.disabled = true;
    announceFinish(finishStatus.dataset.processing);
    let errorFocus;
    try {
      if (checking) await checkFinish();
      else errorFocus = await finish(fields);
    } finally {
      for (const control of controls) control.disabled = false;
      submitting = false;
    }
    errorFocus?.focus();
  });
  window.addEventListener("pagehide", (event) => {
    if (event.persisted) document.body.hidden = true;
  });
  window.addEventListener("pageshow", (event) => {
    if (event.persisted) window.location.reload();
  });

  const noteCounter = visitForm.querySelector("[data-character-counter]");
  const notes = noteCounter && document.getElementById(noteCounter.dataset.target);
  if (noteCounter && notes) {
    const limit = Number(notes.dataset.characterLimit);
    // Match Python str.strip(), used by Django CharField.to_python().
    const isDjangoWhitespace = (character) => {
      const codePoint = character.codePointAt(0);
      return (
        (codePoint >= 0x09 && codePoint <= 0x0d) ||
        (codePoint >= 0x1c && codePoint <= 0x20) ||
        codePoint === 0x85 ||
        codePoint === 0xa0 ||
        codePoint === 0x1680 ||
        (codePoint >= 0x2000 && codePoint <= 0x200a) ||
        codePoint === 0x2028 ||
        codePoint === 0x2029 ||
        codePoint === 0x202f ||
        codePoint === 0x205f ||
        codePoint === 0x3000
      );
    };
    const countDjangoStrippedCharacters = (value) => {
      const characters = Array.from(value);
      let start = 0;
      let end = characters.length;
      while (start < end && isDjangoWhitespace(characters[start])) start += 1;
      while (end > start && isDjangoWhitespace(characters[end - 1])) end -= 1;
      return end - start;
    };
    const description = new Set(
      (notes.getAttribute("aria-describedby") || "").split(/\s+/).filter(Boolean),
    );
    description.add(noteCounter.id);
    notes.setAttribute("aria-describedby", Array.from(description).join(" "));
    const updateNoteCounter = (event) => {
      const length = countDjangoStrippedCharacters(notes.value);
      const overLimit = length > limit;
      const message = `${length} / ${limit} ${noteCounter.dataset.unit}`;
      noteCounter.textContent = message;
      noteCounter.toggleAttribute("data-over-limit", overLimit);
      if (!event?.isComposing) {
        // Block submission without silently discarding pasted or rejected text.
        notes.setCustomValidity(overLimit ? message : "");
      }
    };
    notes.addEventListener("input", updateNoteCounter);
    notes.addEventListener("compositionend", updateNoteCounter);
    updateNoteCounter();
  }
  const customer = visitForm.elements.customer_type;
  const documentType = visitForm.elements.document_type;
  const businessOnly = documentType?.querySelector('option[value="cif"]');
  if (businessOnly) {
    const updateDocumentTypes = () => {
      businessOnly.disabled = customer?.value !== "business";
      if (businessOnly.disabled && documentType.value === "cif") documentType.value = "";
    };
    customer?.addEventListener("change", updateDocumentTypes);
    updateDocumentTypes();
  }
}

for (const choices of document.querySelectorAll("[data-contact-date-choices]")) {
  const form = choices.closest("form");
  const date = form.elements.next_contact;
  const storeDate = new Intl.DateTimeFormat("en-CA", {
    timeZone: choices.dataset.contactDateChoices,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  });
  for (const button of choices.querySelectorAll("[data-contact-date]")) {
    button.addEventListener("click", () => {
      const { year, month, day } = Object.fromEntries(
        storeDate.formatToParts(new Date()).map(({ type, value }) => [type, value]),
      );
      const selected = new Date(
        Date.UTC(Number(year), Number(month) - 1, Number(day) + Number(button.dataset.contactDate)),
      );
      date.value = selected.toISOString().slice(0, 10);
      if (form.elements.follow_up) form.elements.follow_up.checked = true;
      date.dispatchEvent(new Event("input", { bubbles: true }));
      date.focus();
    });
  }
  choices.hidden = false;
}

const restrictionForm = document.querySelector("[data-export-scope]");
if (restrictionForm) {
  const scope = restrictionForm.elements.scope;
  const targets = restrictionForm.querySelectorAll("[data-scope-field]");
  const showTarget = () => {
    for (const target of targets) {
      target.hidden = target.dataset.scopeField !== scope.value;
      target.querySelector("input, select").disabled = target.hidden;
    }
  };
  scope.addEventListener("change", showTarget);
  showTarget();
}

// Filter only the rows already rendered by the authorized list.
for (const filter of document.querySelectorAll("[data-list-filter]")) {
  const search = filter.querySelector("input");
  const list = document.getElementById(search.getAttribute("aria-controls"));
  const rows = Array.from(list.querySelectorAll("[data-filter-name]"));
  const noMatches = filter.querySelector('[role="status"]');
  const update = () => {
    const term = search.value.trim().toLowerCase();
    let matches = 0;
    for (const name of rows) {
      const match = name.textContent.toLowerCase().includes(term);
      name.closest("li").hidden = !match;
      if (match) matches += 1;
    }
    noMatches.hidden = matches > 0;
  };
  search.addEventListener("input", update);
  update();
  filter.hidden = false;
}

const zonePicker = document.querySelector("[data-time-zone-picker]");
if (zonePicker) {
  const search = zonePicker.querySelector('input[type="search"]');
  const select = zonePicker.querySelector("select");
  const noMatches = zonePicker.querySelector("[data-zone-no-matches]");
  const options = Array.from(select.options);

  const filterZones = () => {
    const current = select.value;
    const terms = search.value
      .toLowerCase()
      .trim()
      .split(/[\s/_]+/);
    const matches = options.filter((option) => {
      const label = option.textContent.toLowerCase();
      return terms.every((term) => label.includes(term));
    });
    const visible = matches.some((option) => option.value === current)
      ? matches
      : [options.find((option) => option.value === current), ...matches];
    select.replaceChildren(...visible);
    select.value = current;
    noMatches.hidden = matches.length > 0;
  };
  search.addEventListener("input", filterZones);
  select.addEventListener("change", filterZones);
  search.closest("details").addEventListener("toggle", (event) => {
    if (!event.currentTarget.open) {
      search.value = "";
      filterZones();
    }
  });

  const browserZone = Intl.DateTimeFormat().resolvedOptions().timeZone;
  const suggestion = zonePicker.querySelector("[data-zone-suggestion]");
  if (options.some((option) => option.value === browserZone)) {
    suggestion.querySelector("span").textContent = browserZone;
    suggestion.hidden = false;
    suggestion.addEventListener("click", () => {
      search.value = "";
      filterZones();
      select.value = browserZone;
      select.focus();
    });
  }
  zonePicker.querySelector("[data-time-zone-tools]").hidden = false;
}

const activationForm = document.querySelector("[data-agent-activation]");
if (activationForm && location.hash) {
  const token = location.hash.slice(1);
  history.replaceState(null, "", location.pathname);
  if (/^[A-Za-z0-9_-]{43}$/.test(token)) activationForm.elements.token.value = token;
}
