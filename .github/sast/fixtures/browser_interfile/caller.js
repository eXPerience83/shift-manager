// Synthetic scanner fixture; never imported or executed by the application.
import { renderUnsafe, renderSafe } from "./render.js";

export function unsafeImport(raw, element) {
  renderUnsafe(element, JSON.parse(raw).text);
}

export function safeImport(raw, element) {
  renderSafe(element, JSON.parse(raw).text);
}
