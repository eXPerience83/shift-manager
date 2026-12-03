"use strict";

// Run against a dedicated synthetic location with no outstanding tickets.
const assert = require("node:assert/strict");
const { execFileSync } = require("node:child_process");
const { chromium } = require("playwright");

function required(name) {
  const value = process.env[name];
  assert(value, `Missing ${name}`);
  return value;
}

async function assertCredentialOrigin(page, expected, path) {
  await page.waitForURL(new URL(path, expected).href, { timeout: 10000 });
  const current = new URL(page.url());
  assert.equal(current.origin, expected);
  assert.equal(current.pathname, path);
  const target = await page.locator("main form").evaluate((form) => form.action);
  assert.equal(new URL(target).origin, expected);
}

async function measureStores(page, context, origin, rounds, concurrency) {
  const links = await page
    .locator(".location-list a")
    .evaluateAll((anchors) => anchors.map((anchor) => anchor.href));
  assert.equal(links.length, concurrency, "Seed the requested number of synthetic locations.");
  for (const link of links) {
    const target = new URL(link);
    assert.equal(target.origin, origin);
    assert.match(target.pathname, /^\/queue\/\d+\/$/);
  }
  const cookie = (await context.cookies(origin)).find((item) => item.name === "csrftoken");
  assert(cookie, "Signed-in session has no CSRF cookie.");
  const times = [];
  let conflicts = 0;
  let completed = 0;
  async function request(target, form) {
    const start = performance.now();
    const response = form
      ? await context.request.post(target, {
          form,
          maxRedirects: 0,
          headers: { Origin: origin, "X-CSRFToken": cookie.value },
        })
      : await context.request.get(target, { maxRedirects: 0 });
    times.push(performance.now() - start);
    return response;
  }
  async function runStore(target, race) {
    const initial = await request(target);
    assert.equal(initial.status(), 200);
    assert.match(await initial.text(), /No active tickets\./);
    await initial.dispose();
    const added = await request(target, { action: "enqueue" });
    assert.equal(added.status(), 302);
    await added.dispose();
    const claims = await Promise.all(
      Array.from({ length: race ? 2 : 1 }, () => request(target, { action: "start" })),
    );
    assert.deepEqual(claims.map((response) => response.status()).sort(), race ? [302, 409] : [302]);
    if (race) conflicts += 1;
    await Promise.all(claims.map((response) => response.dispose()));
    const active = await request(target);
    assert.equal(active.status(), 200);
    const entry = await page.evaluate(
      (html) => {
        const doc = new DOMParser().parseFromString(html, "text/html");
        const finish = doc.querySelectorAll('button[value="finish"]');
        if (finish.length !== 1) return null;
        return finish[0].form.querySelector('input[name="entry"]').value;
      },
      await active.text(),
    );
    assert.match(entry || "", /^\d+$/);
    await active.dispose();
    const finished = await request(target, { action: "finish", entry });
    assert.equal(finished.status(), 302);
    const redirect = finished.headers()["location"];
    assert(redirect);
    assert.equal(new URL(redirect, target).href, target);
    await finished.dispose();
    const after = await request(target);
    assert.equal(after.status(), 200);
    assert.match(await after.text(), /No active tickets\./);
    await after.dispose();
    completed += 1;
  }
  const start = performance.now();
  for (let round = 0; round < rounds; round += 1) {
    const results = await Promise.allSettled(links.map((target, i) => runStore(target, i === 0)));
    assert(
      results.every((result) => result.status === "fulfilled"),
      "Synthetic load transaction failed.",
    );
  }
  const wallMs = performance.now() - start;
  times.sort((a, b) => a - b);
  console.log(
    JSON.stringify({
      locations: concurrency,
      rounds,
      completed,
      requests: times.length,
      expectedClaimConflicts: conflicts,
      wallMs: Math.round(wallMs),
      p95Ms: Math.round(times[Math.ceil(times.length * 0.95) - 1]),
    }),
  );
}

async function assertOfflineQueue(page, queueUrl) {
  const offline = await page.goto(queueUrl);
  assert.equal(offline.status(), 503);
  assert.equal(
    // biome-ignore lint/performance/useDomNodeTextContent: Assert the text rendered to users.
    (await page.locator("body").innerText()).trim(),
    "You are offline. Reconnect and reload Shift Manager.",
  );
}

async function smoke() {
  const url = new URL(required("SHIFT_SMOKE_URL"));
  assert.equal(url.protocol, "https:", "Use the approved HTTPS test origin.");
  const username = required("SHIFT_SMOKE_USERNAME");
  const password = required("SHIFT_SMOKE_PASSWORD");
  const seed = required("SHIFT_SMOKE_TOTP_SEED");
  const location = required("SHIFT_SMOKE_LOCATION");
  const rounds = Number(process.env.SHIFT_SMOKE_LOAD_ROUNDS || 0);
  const stores = Number(process.env.SHIFT_SMOKE_LOAD_STORES || 2);
  assert(Number.isInteger(rounds) && rounds >= 0 && rounds <= 25, "Invalid synthetic load rounds.");
  assert(
    Number.isInteger(stores) && stores >= 1 && stores <= 34,
    "Invalid synthetic location count.",
  );
  const browser = await chromium.launch();
  try {
    const context = await browser.newContext({ viewport: { width: 360, height: 800 } });
    const page = await context.newPage();
    await page.goto(url.origin);
    await page.getByRole("link", { name: "Staff sign-in" }).click();
    await assertCredentialOrigin(page, url.origin, "/sign-in/");
    await page.getByLabel("Username").fill(username);
    await page.getByLabel(/^Password:?$/).fill(password);
    await page.getByRole("button", { name: "Continue" }).click();

    // Start near the beginning of a TOTP period to leave time for submission.
    const age = Math.floor(Date.now() / 1000) % 30;
    if (age >= 25) await new Promise((resolve) => setTimeout(resolve, (31 - age) * 1000));
    const code = execFileSync(
      process.env.SHIFT_SMOKE_PYTHON || ".venv/bin/python",
      ["-c", "import sys, pyotp; print(pyotp.TOTP(sys.stdin.read().strip()).now())"],
      { input: seed, encoding: "utf8" },
    ).trim();
    await assertCredentialOrigin(page, url.origin, "/sign-in/verify/");
    await page.getByLabel(/^Code:?$/).fill(code);
    await page.getByRole("button", { name: "Verify" }).click();
    await page.getByRole("link", { name: "Open the queue" }).click();
    if (rounds) await measureStores(page, context, url.origin, rounds, stores);
    await page.getByRole("link", { name: location }).click();
    const queueUrl = page.url();
    await page.getByText("No active tickets.", { exact: true }).waitFor();

    await page.getByRole("button", { name: "Add ticket" }).click();
    await page.getByText("Waiting", { exact: true }).waitFor();
    await page.getByRole("button", { name: "Call next" }).click();
    await page.getByText("In service", { exact: true }).waitFor();
    await page.getByRole("button", { name: /^Complete ticket / }).click();
    await page.getByText("No active tickets.", { exact: true }).waitFor();
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));

    await page.waitForFunction(
      async () => Boolean((await navigator.serviceWorker.getRegistration())?.active),
      null,
      { timeout: 10000 },
    );
    const queue = await page.reload();
    assert.equal(queue.status(), 200);
    assert.match(queue.headers()["cache-control"], /(?:^|,\s*)no-store(?:,|$)/);
    assert(await page.evaluate(() => Boolean(navigator.serviceWorker.controller)));

    // Revisit a previously viewed queue while still signed in.
    await context.setOffline(true);
    await assertOfflineQueue(page, queueUrl);
    await context.setOffline(false);
    const recovered = await page.goto(queueUrl);
    assert.equal(recovered.status(), 200);
    await page.getByText("No active tickets.", { exact: true }).waitFor();

    await page.goto(url.origin);
    await page.locator(".user-menu summary").click();
    await page.getByRole("button", { name: "Sign out" }).click();
    const redirected = await page.goto(queueUrl);
    assert.equal(new URL(redirected.url()).pathname, "/sign-in/");
    const cachedUrls = await page.evaluate(async () => {
      const keys = await caches.keys();
      const entries = await Promise.all(keys.map(async (name) => (await caches.open(name)).keys()));
      return entries
        .flat()
        .map((entry) => entry.url)
        .sort();
    });
    assert.deepEqual(
      cachedUrls,
      [
        "/assets/v5/icon-192.png",
        "/assets/v5/icon-512.png",
        "/assets/v5/shell.css",
        "/assets/v5/shell.js",
      ].map((path) => new URL(path, url.origin).href),
    );
    await context.setOffline(true);
    await assertOfflineQueue(page, queueUrl);
    console.log("Synthetic MFA, queue, authenticated offline recovery and logout smoke passed.");
  } finally {
    await browser.close();
  }
}

smoke().catch(() => {
  // Avoid logging selectors, form input or browser state containing credentials.
  console.error("Synthetic browser smoke failed. Inspect the authorized test instance privately.");
  process.exitCode = 1;
});
