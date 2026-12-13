// Synthetic scanner fixture; never imported or executed by the application.
export function renderUnsafe(element, value) {
  element.innerHTML = value;
}

export function renderSafe(element, value) {
  element.textContent = value;
}
