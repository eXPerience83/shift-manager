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
  const current = new URL(page.url());
  assert.equal(current.origin, expected);
  assert.equal(current.pathname, path);
  const target = await page.locator("main form").evaluate((form) => form.action);
  assert.equal(new URL(target).origin, expected);
}

async function smoke() {
  const url = new URL(required("SHIFT_SMOKE_URL"));
  assert.equal(url.protocol, "https:", "Use the approved HTTPS test origin.");
  const username = required("SHIFT_SMOKE_USERNAME");
  const password = required("SHIFT_SMOKE_PASSWORD");
  const seed = required("SHIFT_SMOKE_TOTP_SEED");
  const location = required("SHIFT_SMOKE_LOCATION");
  const browser = await chromium.launch();
  try {
    const context = await browser.newContext({ viewport: { width: 360, height: 800 } });
    const page = await context.newPage();
    await page.goto(url.origin);
    await page.getByRole("link", { name: "Staff sign-in" }).click();
    await assertCredentialOrigin(page, url.origin, "/sign-in/");
    await page.getByLabel("Username").fill(username);
    await page.getByLabel("Password", { exact: true }).fill(password);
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
    await page.getByLabel("Code", { exact: true }).fill(code);
    await page.getByRole("button", { name: "Verify" }).click();
    await page.getByRole("link", { name: "Open the queue" }).click();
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

    await page.waitForFunction(async () => Boolean(
      (await navigator.serviceWorker.getRegistration())?.active
    ), null, { timeout: 10000 });
    await page.reload();
    assert(await page.evaluate(() => Boolean(navigator.serviceWorker.controller)));
    await page.goto(url.origin);
    await page.getByRole("button", { name: "Sign out" }).click();
    const redirected = await page.goto(queueUrl);
    assert.equal(new URL(redirected.url()).pathname, "/sign-in/");
    const cachedPaths = await page.evaluate(async () => {
      const keys = (await caches.keys()).filter((name) => name.startsWith("shift-manager-static-"));
      const entries = await Promise.all(keys.map(async (name) => (await caches.open(name)).keys()));
      return entries.flat().map((entry) => new URL(entry.url).pathname).sort();
    });
    assert.deepEqual(cachedPaths, [
      "/assets/v2/icon-192.png",
      "/assets/v2/icon-512.png",
      "/assets/v2/shell.css",
      "/assets/v2/shell.js",
    ]);
    await context.setOffline(true);
    const offline = await page.goto(queueUrl);
    assert.equal(offline.status(), 503);
    await page.getByText("You are offline.", { exact: false }).waitFor();
    console.log("Synthetic MFA, queue, logout and offline smoke passed.");
  } finally {
    await browser.close();
  }
}

smoke().catch(() => {
  // Avoid logging selectors, form input or browser state containing credentials.
  console.error("Synthetic browser smoke failed. Inspect the authorized test instance privately.");
  process.exitCode = 1;
});
