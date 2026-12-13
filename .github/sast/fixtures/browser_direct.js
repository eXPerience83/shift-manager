// Synthetic scanner fixture; never imported or executed by the application.
async function unsafeDirect(response, element) {
  const html = await response.text();
  element.innerHTML = html;
}

async function safeDirect(response, element) {
  const text = await response.text();
  element.textContent = text;
}
