"use strict";

// Run against a dedicated synthetic location with no outstanding tickets.
const assert = require("node:assert/strict");
const { execFileSync } = require("node:child_process");
const { chromium } = require("playwright");
const fs = require("node:fs");
const path = require("node:path");
const { createHash, randomBytes } = require("node:crypto");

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

async function measureStores(browser, origin, rounds, concurrency) {
  let agents;
  try {
    agents = JSON.parse(required("SHIFT_SMOKE_LOAD_AGENTS"));
  } catch {
    throw new Error("Provide synthetic capacity accounts as a private JSON array.");
  }
  assert(Array.isArray(agents) && agents.length === concurrency, "Use one agent per store.");
  assert(
    agents.every(
      (agent) =>
        agent &&
        ["username", "password", "seed"].every(
          (key) => typeof agent[key] === "string" && agent[key].length > 0,
        ) &&
        agent.username.startsWith("synthetic-"),
    ),
    "Each capacity account needs a synthetic username, password and TOTP seed.",
  );
  assert.equal(new Set(agents.map((agent) => agent.username)).size, concurrency);

  const sessions = [];
  for (const agent of agents) {
    const context = await browser.newContext({ serviceWorkers: "block" });
    const page = await context.newPage();
    await signIn(page, origin, agent);
    const target = new URL(page.url());
    assert.match(target.pathname, /^\/queue\/\d+\/$/);
    const locations = await context.request.get(new URL("/queue/", origin).href);
    assert.equal(locations.status(), 200);
    const locationHTML = await locations.text();
    const storeCards = [...locationHTML.matchAll(/class="panel store-card"/g)];
    assert.equal(storeCards.length, 1, "Each capacity agent must have exactly one store.");
    const cookie = (await context.cookies(origin)).find((item) => item.name === "csrftoken");
    assert(cookie, "Signed-in session has no CSRF cookie.");
    sessions.push({ target: target.href, page, context, csrf: cookie.value });
  }
  assert.equal(new Set(sessions.map(({ target }) => target)).size, concurrency);
  const times = [];
  let conflicts = 0;
  let completed = 0;
  async function request({ context, target, csrf }, form, endpoint = target) {
    const start = performance.now();
    const response = form
      ? await context.request.post(endpoint, {
          form,
          maxRedirects: 0,
          headers: { Origin: origin, "X-CSRFToken": csrf },
        })
      : await context.request.get(endpoint, { maxRedirects: 0 });
    times.push(performance.now() - start);
    return response;
  }
  async function runStore(session, race) {
    const { target, page } = session;
    const initial = await request(session);
    assert.equal(initial.status(), 200);
    const initialHTML = await initial.text();
    assert.match(initialHTML, /No active tickets\./);
    const { reason, operation } = await page.evaluate((html) => {
      const doc = new DOMParser().parseFromString(html, "text/html");
      return {
        reason: doc.querySelector('#category option[value]:not([value=""])')?.value,
        operation: doc.querySelector('input[name="operation"]')?.value,
      };
    }, initialHTML);
    assert(reason, "The synthetic store needs an active category.");
    await initial.dispose();
    assert(operation);
    const added = await request(session, { action: "enqueue", category: reason, operation });
    assert.equal(added.status(), 302);
    await added.dispose();
    const claims = await Promise.all(
      Array.from({ length: race ? 2 : 1 }, () => request(session, { action: "start" })),
    );
    assert.deepEqual(claims.map((response) => response.status()).sort(), race ? [302, 409] : [302]);
    if (race) conflicts += 1;
    const claimed = claims.find((response) => response.status() === 302);
    const location = claimed.headers().location;
    assert(location);
    const detail = new URL(location, target);
    assert.equal(detail.origin, origin);
    assert.match(detail.pathname, /^\/queue\/\d+\/visits\/\d+\/\d+\/close\/$/);
    assert(detail.pathname.startsWith(new URL(target).pathname));
    await Promise.all(claims.map((response) => response.dispose()));
    const active = await request(session, undefined, detail.href);
    assert.equal(active.status(), 200);
    const { category, revision } = await page.evaluate(
      (html) => {
        const doc = new DOMParser().parseFromString(html, "text/html");
        return {
          category: doc.querySelector(
            '[data-visit-form] select[name="category"] option[value]:not([value=""])',
          )?.value,
          revision: doc.querySelector('[data-visit-form] input[name="revision"]')?.value,
        };
      },
      await active.text(),
    );
    assert.match(category || "", /^\d+$/);
    assert.match(revision || "", /^[a-f0-9]{64}$/);
    await active.dispose();
    const finished = await request(session, { category, revision }, detail.href);
    assert.equal(finished.status(), 302);
    const redirect = finished.headers().location;
    assert(redirect);
    assert.equal(new URL(redirect, target).href, target);
    await finished.dispose();
    const after = await request(session);
    assert.equal(after.status(), 200);
    assert.match(await after.text(), /No active tickets\./);
    await after.dispose();
    completed += 1;
  }
  const start = performance.now();
  for (let round = 0; round < rounds; round += 1) {
    const results = await Promise.allSettled(
      sessions.map((session, i) => runStore(session, i === 0)),
    );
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
  assert.match(offline.headers()["cache-control"], /(?:^|,\s*)no-store(?:,|$)/);
  assert.equal(await page.locator("html").getAttribute("lang"), "en");
  assert.deepEqual(await page.locator("main p").allTextContents(), [
    "You are offline. Reconnect and reload Shift Manager.",
    "No tienes conexión. Conéctate y vuelve a cargar Shift Manager.",
  ]);
  assert.equal(await page.locator("main p").last().getAttribute("lang"), "es");
  assert.equal(await page.locator("form").count(), 0);
}

async function freshTotp(username, seed) {
  // Start near the beginning of a TOTP period to leave time for submission.
  const age = Math.floor(Date.now() / 1000) % 30;
  const currentStep = Math.floor(Date.now() / 30_000);
  if (age >= 20 || lastTotpStep.get(username) === currentStep) {
    await new Promise((resolve) => setTimeout(resolve, (31 - age) * 1000));
  }
  const step = Math.floor(Date.now() / 30_000);
  const code = execFileSync(
    process.env.SHIFT_SMOKE_PYTHON || ".venv/bin/python",
    ["-c", "import sys, pyotp; print(pyotp.TOTP(sys.stdin.read().strip()).now())"],
    { input: seed, encoding: "utf8" },
  ).trim();
  lastTotpStep.set(username, step);
  return code;
}

async function verifyReportAccess(page, queueUrl, response, prefix = "", organization = false) {
  const origin = new URL(queueUrl).origin;
  const target = new URL(response.url());
  assert.equal(target.origin, origin);
  assert.equal(response.status(), 403);
  await assertCredentialOrigin(page, origin, target.pathname);
  const reportsUrl = organization ? new URL(queueUrl) : new URL("reports/", queueUrl);
  const verificationUrl = new URL("verify/", reportsUrl);
  assert.equal(
    await page.locator("main form").evaluate((form) => form.action),
    verificationUrl.href,
  );
  const code = await freshTotp(
    required(`SHIFT_SMOKE_${prefix}USERNAME`),
    required(`SHIFT_SMOKE_${prefix}TOTP_SEED`),
  );
  await page.getByLabel(/^Code:?$/).fill(code);
  // A challenge may already use the report URL. Wait for the new response,
  // not a URL match on the initial 403 document.
  const [verified] = await Promise.all([
    page.waitForResponse(
      (res) => res.url() === reportsUrl.href && res.request().method() === "GET",
    ),
    page.locator("main form").evaluate((form) => form.requestSubmit()),
  ]);
  assert.equal(verified.status(), 200);
  await page.waitForURL(reportsUrl.href);
}

async function signIn(page, origin, { username, password, seed, recovery, expectSelector }) {
  smokeStage = "authentication: load sign-in page";
  await page.goto(new URL("/sign-in/", origin).href);
  await assertCredentialOrigin(page, origin, "/sign-in/");
  smokeStage = "authentication: enter synthetic credentials";
  await page.getByLabel("Username").fill(username);
  await page.getByLabel(/^Password:?$/).fill(password);
  await page.locator("main form").evaluate((form) => form.requestSubmit());

  smokeStage = "authentication: load MFA challenge";
  await assertCredentialOrigin(page, origin, "/sign-in/verify/");
  let code = recovery;
  if (recovery) {
    await page.getByRole("checkbox", { name: /^Use a recovery code/ }).check();
  } else {
    smokeStage = "authentication: generate synthetic MFA code";
    code = await freshTotp(username, seed);
  }
  smokeStage = "authentication: submit MFA challenge";
  await page.getByLabel(/^Code:?$/).fill(code);
  await page.locator("main form").evaluate((form) => form.requestSubmit());
  smokeStage = "authentication: wait for authorized destination";
  try {
    await page.waitForURL(
      (url) =>
        url.origin === origin &&
        (expectSelector
          ? url.pathname === "/queue/"
          : url.pathname === "/" || /^\/queue\/\d+\/$/.test(url.pathname)),
    );
  } catch {
    smokeStage = `authentication: unexpected destination ${new URL(page.url()).pathname}`;
    throw new Error("Synthetic MFA did not reach an authorized destination.");
  }
}

async function verifyAbout(page) {
  const panel = page.locator("footer details.about");
  const summary = panel.locator("summary");
  const link = panel.locator('a[rel="license"]');
  const viewport = page.viewportSize();
  for (const width of [320, 390, 1440]) {
    smokeStage = `C10: keyboard access to About at ${width}px`;
    await page.setViewportSize({ width, height: 844 });
    await summary.focus();
    await page.keyboard.press("Enter");
    await link.waitFor({ timeout: 5000 });
    assert.match(await link.getAttribute("href"), /^\/assets\/[0-9a-f]{64}\/licenses\.txt$/);
    await page.keyboard.press("Tab");
    assert(
      await link.evaluate((node) => {
        const bounds = node.getBoundingClientRect();
        const nav = document.querySelector(".agent-frame .sidebar nav");
        const bottom =
          nav && getComputedStyle(nav).position === "fixed"
            ? nav.getBoundingClientRect().top
            : innerHeight;
        return (
          document.activeElement === node &&
          node.matches(":focus-visible") &&
          bounds.top >= 0 &&
          bounds.bottom <= bottom &&
          bounds.left >= 0 &&
          bounds.right <= innerWidth &&
          document.documentElement.scrollWidth <= innerWidth
        );
      }),
    );
    await page.keyboard.press("Shift+Tab");
    await page.keyboard.press("Enter");
    assert(await link.isHidden());
  }
  await page.setViewportSize(viewport);
}

async function verifyPalettePreferences(page) {
  const html = page.locator("html");
  const defaultPalette = await html.getAttribute("data-default-palette");
  assert(defaultPalette, "Organization default palette is missing.");
  const menu = page.locator(".user-menu");
  const selector = menu.locator("#palette");
  smokeStage = "palette preferences: organization";
  await menu.locator("summary").click();
  assert.equal(await selector.inputValue(), "organization");

  const override = defaultPalette === "blue" ? "green" : "blue";
  smokeStage = "palette preferences: personal override";
  await selector.selectOption(override);
  assert.equal(await html.getAttribute("data-palette"), override);
  smokeStage = "palette preferences: personal reload";
  await page.reload();
  assert.equal(await html.getAttribute("data-palette"), override);

  await menu.locator("summary").click();
  smokeStage = "palette preferences: reset";
  await selector.selectOption("organization");
  assert.equal(await html.getAttribute("data-palette"), defaultPalette);
  smokeStage = "palette preferences: organization reload";
  await page.reload();
  assert.equal(await html.getAttribute("data-palette"), defaultPalette);
}

async function verifyVisualMatrix(page) {
  const viewport = page.viewportSize();
  const menu = page.locator(".user-menu");
  const summary = menu.locator("summary");
  const html = page.locator("html");
  let samples = 0;
  for (const language of ["es", "en"]) {
    await summary.click();
    await menu.locator("#language").selectOption(language);
    await menu
      .locator("form")
      .filter({ has: page.locator("#language") })
      .locator("button")
      .click();
    await page.waitForFunction((lang) => document.documentElement.lang === lang, language);
    const nav = page.locator(".sidebar nav");
    const names =
      language === "es"
        ? ["Turnos", "Agenda", "Pendientes", "Informes"]
        : ["Queue", "Agenda", "Pending follow-ups", "Reports"];
    for (const name of names) {
      assert.equal(await nav.getByRole("link", { name, exact: true }).count(), 1);
    }
    await summary.click();
    for (const palette of ["green", "blue", "orange", "violet", "teal", "graphite"]) {
      await menu.locator("#palette").selectOption(palette);
      assert.equal(await html.getAttribute("data-palette"), palette);
      for (const theme of ["system", "light", "dark"]) {
        await menu.locator("#theme").selectOption(theme);
        for (const [width, height] of [
          [390, 844],
          [1440, 900],
        ]) {
          await page.setViewportSize({ width, height });
          const systemScheme = width === 390 ? "dark" : "light";
          await page.emulateMedia({ colorScheme: systemScheme });
          const sample = await html.evaluate((root) => ({
            scheme: getComputedStyle(root).colorScheme,
            reflow: root.scrollWidth <= innerWidth,
            active: document.querySelectorAll('.sidebar nav [aria-current="page"]').length,
          }));
          assert.deepEqual(
            sample,
            {
              scheme: theme === "system" ? systemScheme : theme,
              reflow: true,
              active: 1,
            },
            `${language}/${palette}/${theme}/${width}`,
          );
          const failures = await html.evaluate((root) => {
            const probe = document.createElement("span");
            probe.hidden = true;
            root.querySelector("body").append(probe);
            const luminance = (token) => {
              probe.style.color = `var(--${token})`;
              const channels = getComputedStyle(probe)
                .color.match(/[\d.]+/g)
                .map(Number);
              return channels.slice(0, 3).reduce((sum, channel, index) => {
                const s = channel / 255;
                const linear = s <= 0.04045 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
                return sum + linear * [0.2126, 0.7152, 0.0722][index];
              }, 0);
            };
            const pairs = [
              ["ink", "surface", 4.5],
              ["muted", "canvas", 4.5],
              ["on-accent", "accent", 4.5],
              ["nav-ink", "nav", 4.5],
              ["nav-soft", "nav", 4.5],
              ["highlight-ink", "highlight", 4.5],
              ["warn", "warn-bg", 4.5],
              ["focus", "surface", 3],
              ["field-border", "surface", 3],
            ];
            const failures = pairs.filter(([foreground, background, minimum]) => {
              const values = [luminance(foreground), luminance(background)];
              return (Math.max(...values) + 0.05) / (Math.min(...values) + 0.05) < minimum;
            });
            probe.remove();
            return failures;
          });
          assert.deepEqual(failures, [], `Contrast: ${language}/${palette}/${theme}/${width}`);
          samples++;
          if (width === 390 && palette === "green" && theme !== "system") {
            for (const name of [...names.slice(1), names[0]]) {
              const destination = nav.getByRole("link", { name, exact: true });
              await destination.click();
              assert.equal(await destination.getAttribute("aria-current"), "page");
              assert.equal(await html.getAttribute("data-theme"), theme);
              assert.equal(await html.getAttribute("lang"), language);
              assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
            }
            const actions =
              language === "es"
                ? [
                    "Categoría",
                    "Crear turno",
                    "Llamar siguiente",
                    /^Motivo de atención:?$/,
                    "Finalizar",
                  ]
                : ["Category", "Create ticket", "Call next", /^Service reason:?$/, "Finish"];
            const queueUrl = page.url();
            await page.getByLabel(actions[0], { exact: true }).selectOption({ index: 1 });
            await page.getByRole("button", { name: actions[1], exact: true }).click();
            await page.getByRole("button", { name: actions[2], exact: true }).click();
            const reason = page.getByLabel(actions[3]);
            if (!(await reason.inputValue())) await reason.selectOption({ index: 1 });
            await page.getByRole("button", { name: actions[4], exact: true }).click();
            await page.waitForURL(queueUrl);
            await summary.click();
          }
        }
      }
    }
    await menu.locator("#theme").selectOption("system");
    await menu.locator("#palette").selectOption("organization");
    await summary.click();
  }
  await page.emulateMedia({ colorScheme: null });
  await page.setViewportSize(viewport);
  assert.equal(samples, 72);
  console.log("B05: 72 authenticated queue appearance configurations passed.");
}

async function verifyAdministrativeSurfaces(browser, queueUrl) {
  const origin = new URL(queueUrl).origin;
  for (const role of ["STORE_ADMIN", "COORDINATOR", "PLATFORM"]) {
    const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
    try {
      await signIn(page, origin, {
        username: required(`SHIFT_SMOKE_${role}_USERNAME`),
        password: required(`SHIFT_SMOKE_${role}_PASSWORD`),
        seed: required(`SHIFT_SMOKE_${role}_TOTP_SEED`),
      });
      const nav = page.locator(".sidebar nav");
      const follow = async (container, name) => {
        await container.getByRole("link", { name, exact: true }).click();
        await page.locator("main h1").waitFor();
        for (const [width, height] of [
          [1440, 900],
          [390, 844],
          [320, 568],
        ]) {
          await page.setViewportSize({ width, height });
          assert(
            await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),
            `${role}: ${new URL(page.url()).pathname} at ${width} CSS px`,
          );
        }
      };
      smokeStage = `B05 authenticated ${role} surfaces`;
      if (role === "PLATFORM") {
        await follow(nav, "Organizations");
        await page.locator("main .store-card").first().click();
        await page.getByRole("heading", { name: "Organization stores" }).waitFor();
        await follow(page.locator("main"), "Organization appearance");
        assert([403, 404].includes((await page.goto(queueUrl)).status()));
      } else {
        await follow(nav, "Stores");
        const stores = page.locator("main .store-card");
        assert.equal(await stores.count(), role === "COORDINATOR" ? 2 : 1);
        await stores.filter({ hasText: required("SHIFT_SMOKE_LOCATION") }).click();
        if (role === "STORE_ADMIN") {
          await follow(nav, "Manage agents");
          await follow(nav, "Agenda");
        } else {
          assert.equal(await nav.getByRole("link", { name: "Manage agents" }).count(), 0);
          const staffUrl = new URL("staff/", queueUrl);
          assert([403, 404].includes((await page.request.get(staffUrl.href)).status()));
        }
        await follow(nav, "Reports");
        const summary = page.getByRole("link", { name: "Store coordination", exact: true });
        if (role === "COORDINATOR") {
          smokeStage = "C08: authorized coordination summary";
          const denied = await page.goto(new URL("coordination/", queueUrl).href);
          await verifyReportAccess(page, queueUrl, denied, "COORDINATOR_");
          await follow(page.locator("main"), "Store coordination");
          const storesInScope = page.locator("main .location-list > li");
          assert.equal(await storesInScope.count(), 2);
          const search = page.getByLabel("Search stores");
          await search.fill("Synthetic Store 02");
          await page.getByRole("button", { name: "View report" }).click();
          await storesInScope
            .first()
            .getByRole("heading", { name: "Synthetic Store 02" })
            .waitFor();
          assert.equal(await storesInScope.count(), 1);
          await storesInScope
            .first()
            .getByRole("link", { name: /Open queue/ })
            .click();
          assert.equal(await page.locator(".active-store-name").innerText(), "Synthetic Store 02");
        } else {
          assert.equal(await summary.count(), 0);
          assert.equal((await page.goto(new URL("coordination/", queueUrl).href)).status(), 403);
        }
        assert(
          [403, 404].includes((await page.goto(new URL("/organizations/", origin).href)).status()),
        );
      }
    } finally {
      await page.context().close();
    }
  }
  console.log("B05: authenticated store, coordinator and platform surfaces passed.");
}

async function verifyU01Evidence(browser, origin) {
  const directory = required("SHIFT_SMOKE_EVIDENCE");
  const sha = required("SHIFT_SMOKE_SHA");
  assert.match(sha, /^[a-f0-9]{40}$/);
  assert.equal(execFileSync("git", ["rev-parse", "HEAD"], { encoding: "utf8" }).trim(), sha);
  assert.equal(new URL(origin).hostname, "127.0.0.1");
  fs.mkdirSync(directory, { recursive: true });
  const evidence = {
    profile: "u01",
    sha,
    result: "running",
    captures: [],
    measurements: [],
    versions: {
      node: process.version,
      playwright: require("playwright/package.json").version,
      chromium: browser.version(),
      python: required("SHIFT_SMOKE_PYTHON_VERSION"),
      django: required("SHIFT_SMOKE_DJANGO_VERSION"),
      postgresql: required("SHIFT_SMOKE_POSTGRES_VERSION"),
    },
  };
  const write = () => {
    const metrics = `${JSON.stringify(evidence.measurements, null, 2)}\n`;
    fs.writeFileSync(path.join(directory, "metrics.json"), metrics);
    evidence.metrics = {
      file: "metrics.json",
      sha256: createHash("sha256").update(metrics).digest("hex"),
    };
    fs.writeFileSync(
      path.join(directory, "manifest.json"),
      `${JSON.stringify(evidence, null, 2)}\n`,
    );
    fs.writeFileSync(
      path.join(directory, "README.md"),
      `# U01 synthetic visual evidence\n\nCheckout: ${sha}\nResult: ${evidence.result}\nSee manifest.json and metrics.json for details.\n`,
    );
  };
  const measure = async (page, state) => {
    const geometry = await page.evaluate(() => {
      const rect = (selector) => {
        const element = document.querySelector(selector);
        if (!element || getComputedStyle(element).display === "none") return null;
        const r = element.getBoundingClientRect();
        return { x: r.x, y: r.y, width: r.width, height: r.height, bottom: r.bottom };
      };
      const active = document.activeElement;
      const focused = active?.matches("input,select,textarea") ? active : null;
      const focusRect = focused?.getBoundingClientRect();
      const header = rect(".topbar");
      const heading = rect(".visit-heading");
      const nav = rect(".agent-frame .sidebar nav");
      const bar = rect(".visit-action-bar");
      const top = Math.max(0, header?.bottom || 0);
      const bottom = Math.min(
        innerHeight,
        ...[innerWidth < 992 ? nav : null, bar]
          .filter((r) => r && r.y >= top && r.y < innerHeight)
          .map((r) => r.y),
      );
      // The action bar does not occlude its own controls. Clip against the
      // viewport and the other overlapping chrome, not the form-only band.
      const visibility = (box) => {
        if (!box || !focused) return null;
        let upper = Math.max(0, box.top);
        let lower = Math.min(innerHeight, box.bottom);
        const insideBar = focused.closest(".visit-action-bar");
        for (const selector of [".topbar", ".agent-frame .sidebar nav", ".visit-action-bar"]) {
          const element = document.querySelector(selector);
          if (!element || element.contains(focused)) continue;
          if (selector.endsWith("nav") && innerWidth >= 992) continue;
          const r = element.getBoundingClientRect();
          const style = getComputedStyle(element);
          if (
            style.display === "none" ||
            style.visibility === "hidden" ||
            r.right <= box.left ||
            r.left >= box.right ||
            r.bottom <= upper ||
            r.top >= lower
          )
            continue;
          // Chrome is an occluder only when it is painted above the target.
          const x = Math.max(box.left, r.left, 0) + 1;
          const y = Math.max(upper, r.top, 0) + 1;
          const hit = document.elementFromPoint(x, y);
          if (!hit || !element.contains(hit)) continue;
          if (r.top <= upper) upper = Math.min(lower, r.bottom);
          else lower = Math.max(upper, r.top);
        }
        const inViewport =
          box.left >= 0 && box.right <= innerWidth && box.top >= 0 && box.bottom <= innerHeight;
        return {
          area: insideBar ? "action-bar" : "form",
          inViewport,
          viewportPartial:
            box.right > 0 && box.left < innerWidth && box.bottom > 0 && box.top < innerHeight,
          unobscured: inViewport && upper <= box.top && lower >= box.bottom,
          unobscuredPartial: lower > upper && box.right > 0 && box.left < innerWidth,
        };
      };
      const focusStyle = focused && getComputedStyle(focused);
      const outline =
        focusStyle && focusStyle.outlineStyle !== "none"
          ? Math.max(0, parseFloat(focusStyle.outlineWidth) + parseFloat(focusStyle.outlineOffset))
          : 0;
      const indicatorRect = focusRect && {
        top: focusRect.top - outline,
        bottom: focusRect.bottom + outline,
        left: focusRect.left - outline,
        right: focusRect.right + outline,
      };
      return {
        viewport: { width: innerWidth, height: innerHeight },
        scrollY,
        header,
        heading,
        nav,
        bar,
        visibleBand: { top, bottom, height: Math.max(0, bottom - top) },
        focus: focused
          ? {
              id: focused.id,
              visibility: visibility(focusRect),
              focusVisible: focused.matches(":focus-visible"),
              outlineWidth: parseFloat(focusStyle.outlineWidth),
              indicatorVisibility: outline > 0 ? visibility(indicatorRect) : null,
              rect: {
                top: focusRect.top,
                bottom: focusRect.bottom,
                left: focusRect.left,
                right: focusRect.right,
              },
            }
          : null,
        scrollWidth: document.documentElement.scrollWidth,
      };
    });
    evidence.measurements.push({ state, ...geometry });
    write();
    if (geometry.focus) {
      assert(geometry.focus.visibility.unobscured, `${state}: focused control obscured`);
      assert(geometry.focus.indicatorVisibility?.unobscured, `${state}: focus outline obscured`);
    }
  };
  const capture = async (page, state, locale, theme) => {
    const current = new URL(page.url());
    assert.equal(current.origin, origin);
    const permitted = ["queue", "create"].includes(state)
      ? /^\/queue\/\d+\/$/
      : /^\/queue\/\d+\/visits\/\d+\/\d+\/close\/$/;
    assert(permitted.test(current.pathname));
    assert.equal(await page.locator(".user-menu form[action='/sign-out/']").count(), 1);
    assert.equal(await page.locator("html").getAttribute("lang"), locale);
    const expectedFocus = {
      focused: "id_customer_name",
      "last-field": "id_next_contact",
      transfer: "id_recipient",
    }[state];
    if (expectedFocus)
      assert.equal(await page.evaluate(() => document.activeElement.id), expectedFocus);
    // Wait for focus-induced layout and any native scroll to settle without
    // forcing visibility or changing the measured scroll position.
    await page.evaluate(
      () =>
        new Promise((resolve) => {
          let previous = "",
            stable = 0,
            frames = 0;
          const tick = () => {
            const r = document.activeElement.getBoundingClientRect();
            const current = [scrollX, scrollY, r.x, r.y, r.width, r.height].join(",");
            stable = current === previous ? stable + 1 : 0;
            previous = current;
            if (stable >= 5 || ++frames >= 120) resolve();
            else requestAnimationFrame(tick);
          };
          requestAnimationFrame(tick);
        }),
    );
    const viewport = page.viewportSize();
    const file = `${state}-${locale}-${theme}-${viewport.width}x${viewport.height}.png`;
    const bytes = await page.screenshot({ animations: "disabled" });
    fs.writeFileSync(path.join(directory, file), bytes);
    evidence.captures.push({ file, sha256: createHash("sha256").update(bytes).digest("hex") });
    await measure(page, `${state}-${locale}-${theme}-${viewport.width}x${viewport.height}`);
  };
  write();
  let context, peer;
  try {
    smokeStage = "u01 browser context setup";
    context = await browser.newContext({
      viewport: { width: 390, height: 844 },
      timezoneId: "Europe/Madrid",
      serviceWorkers: "block",
    });
    const page = await context.newPage();
    peer = await browser.newPage({ serviceWorkers: "block" });
    smokeStage = "u01 authentication";
    await signIn(page, origin, {
      username: required("SHIFT_SMOKE_USERNAME"),
      password: required("SHIFT_SMOKE_PASSWORD"),
      seed: required("SHIFT_SMOKE_TOTP_SEED"),
    });
    await signIn(peer, origin, {
      username: required("SHIFT_SMOKE_PEER_USERNAME"),
      password: required("SHIFT_SMOKE_PEER_PASSWORD"),
      seed: required("SHIFT_SMOKE_PEER_TOTP_SEED"),
    });
    if (new URL(page.url()).pathname === "/") {
      await page.getByRole("link", { name: "Open the queue", exact: true }).click();
      await page
        .locator(".location-list .store-card")
        .filter({ hasText: required("SHIFT_SMOKE_LOCATION") })
        .click();
    }
    const queueUrl = page.url();
    assert.match(new URL(queueUrl).pathname, /^\/queue\/\d+\/$/);
    await peer.goto(queueUrl);
    smokeStage = "u01 queue";
    for (const viewport of [
      { width: 390, height: 844 },
      { width: 1440, height: 900 },
    ]) {
      await page.setViewportSize(viewport);
      await page.locator("#category").selectOption("");
      await capture(page, "queue", "en", "system");
      await page.locator("#category").selectOption({ index: 1 });
      await capture(page, "create", "en", "system");
    }
    smokeStage = "u01 start service";
    await createTicket(page);
    await page.getByRole("button", { name: "Call next" }).click();
    await page.locator("[data-visit-form]").waitFor();
    const toggle = page.locator(".visit-transfer-toggle");
    const recipient = page.locator("#id_recipient");
    const finish = page.locator(".visit-finish");
    const peerName = required("SHIFT_SMOKE_PEER_USERNAME");
    smokeStage = "u01 collapsed mobile actions";
    await page.setViewportSize({ width: 390, height: 844 });
    await toggle.waitFor();
    assert.equal(await page.locator(".visit-action-bar .primary").count(), 1);
    assert.equal(await toggle.getAttribute("aria-expanded"), "false");
    assert(await recipient.isHidden());
    const [main, secondary] = await Promise.all([finish.boundingBox(), toggle.boundingBox()]);
    assert(main.height >= 48 && secondary.height >= 48);
    assert.equal(main.y, secondary.y);
    for (const viewport of [
      { width: 390, height: 844 },
      { width: 1440, height: 900 },
    ]) {
      await page.setViewportSize(viewport);
      await page.evaluate(() => {
        document.activeElement.blur();
        window.scrollTo(0, 0);
      });
      smokeStage = "u01 active capture";
      await capture(page, "active", "en", "system");
      smokeStage = "u01 name focus";
      await page.getByLabel("Name or business name").focus();
      await capture(page, "focused", "en", "system");
      smokeStage = "u01 last field";
      await page.locator("#id_next_contact").focus();
      await capture(page, "last-field", "en", "system");
      smokeStage = "u01 transfer focus";
      if (await toggle.isVisible()) await toggle.click();
      await recipient.selectOption({ label: peerName });
      await recipient.focus();
      await capture(page, "transfer", "en", "system");
      if (await toggle.isVisible()) {
        const selected = await recipient.inputValue();
        await recipient.press("Escape");
        assert(await recipient.isHidden());
        assert(await toggle.evaluate((button) => button.matches(":focus")));
        await toggle.click();
        assert.equal(await recipient.inputValue(), selected);
        await toggle.click();
        smokeStage = "u01 transfer focus across the desktop breakpoint";
        await finish.press("Tab");
        assert(await toggle.evaluate((button) => button.matches(":focus-visible")));
        await page.setViewportSize({ width: 1440, height: 900 });
        await page.waitForFunction(() => document.activeElement.id === "id_recipient");
        await page.setViewportSize({ width: 390, height: 844 });
        await page.waitForFunction(
          () =>
            document.querySelector(".visit-transfer-toggle").getAttribute("aria-expanded") ===
            "true",
        );
        assert(await recipient.evaluate((field) => field.matches(":focus-visible")));
        assert.equal(await recipient.inputValue(), selected);
        await recipient.press("Escape");
        assert(await recipient.isHidden());
      }
    }
    smokeStage = "u01 validation";
    await page.locator("#id_follow_up").check();
    await page.getByRole("button", { name: "Finish", exact: true }).click();
    await page
      .getByText("For follow-up, enter a valid phone or supported document number.")
      .waitFor();
    smokeStage = "u01 validation evidence capture";
    for (const viewport of [
      { width: 390, height: 844 },
      { width: 1440, height: 900 },
    ]) {
      await page.setViewportSize(viewport);
      await page
        .getByText("For follow-up, enter a valid phone or supported document number.")
        .scrollIntoViewIfNeeded();
      await capture(page, "validation", "en", "system");
    }
    smokeStage = "u01 compact viewport measurements";
    for (const viewport of [
      { width: 320, height: 568 },
      { width: 667, height: 375 },
      { width: 390, height: 390 },
    ]) {
      await page.setViewportSize(viewport);
      await page.locator("#id_next_contact").focus();
      await page.evaluate(() => new Promise((resolve) => requestAnimationFrame(resolve)));
      await measure(page, `focused-${viewport.width}x${viewport.height}`);
      for (const action of [finish, toggle]) {
        const box = await action.boundingBox();
        assert(box && box.width >= 48 && box.height >= 48);
        assert(box.y >= 0 && box.y + box.height <= viewport.height);
      }
    }
    smokeStage = "u01 theme selection";
    await page.setViewportSize({ width: 390, height: 844 });
    await page.locator(".user-menu summary").click();
    await page.locator("#theme").selectOption("dark");
    smokeStage = "u01 language selection";
    await page.locator("#language").selectOption("es");
    await page.locator('.user-menu form[action="/language/"] button').click();
    await page.locator("html[lang=es]").waitFor();
    await page.keyboard.press("Escape");
    await page.evaluate(() => {
      document.activeElement.blur();
      window.scrollTo(0, 0);
    });
    smokeStage = "u01 Spanish dark capture";
    await capture(page, "active", "es", "dark");
    assert.equal(await toggle.innerText(), "Traspasar a");
    assert(await recipient.isHidden());
    evidence.result = "passed";
  } catch (error) {
    evidence.result = "failed";
    evidence.failure = {
      stage: smokeStage,
      kind: ["AssertionError", "TimeoutError"].includes(error.name) ? error.name : "Error",
    };
    throw error;
  } finally {
    write();
    if (peer) await peer.close();
    if (context) await context.close();
  }
}

async function verifyInvitation(browser, origin, admin) {
  smokeStage = "admin: issue an invitation after all captures";
  await admin.locator("main").getByRole("link", { name: "Create activation link" }).click();
  await admin.locator("main input[name=username]").fill("synthetic-invitee");
  const [issued] = await Promise.all([
    admin.waitForResponse((response) => response.request().method() === "POST"),
    admin.getByRole("button", { name: "Create activation link" }).click(),
  ]);
  const sentOrigin = issued.request().headers().origin;
  const source = sentOrigin === origin ? "same" : sentOrigin === "null" ? "null" : "other";
  smokeStage = `admin: invitation submission status ${issued.status()}, origin ${source}`;
  assert.equal(issued.status(), 200);
  assert.equal(issued.headers()["referrer-policy"], "no-referrer");
  const link = new URL((await admin.locator("main .number").textContent()).trim());
  assert(link.origin === origin && link.pathname === "/activate/" && !link.search);
  assert(/^#[A-Za-z0-9_-]{43}$/.test(link.hash));

  // Keep the link, setup key and form values in memory. Never capture these screens.
  const context = await browser.newContext({ viewport: { width: 390, height: 844 } });
  try {
    smokeStage = "admin: consume the fragment in a separate browser context";
    const page = await context.newPage();
    await page.goto(link.href);
    await assertCredentialOrigin(page, origin, "/activate/");
    const token = page.getByLabel("Activation code");
    assert((await token.inputValue()) === link.hash.slice(1));
    await token.focus();
    await page.keyboard.press("Tab");
    const submit = page.getByRole("button", { name: "Continue" });
    assert(await submit.evaluate((button) => button.matches(":focus-visible")));
    await page.keyboard.press("Enter");
    await assertCredentialOrigin(page, origin, "/activate/setup/");

    smokeStage = "admin: enrollment without a second factor";
    const code = page.locator("main input[name=code]");
    assert(await code.evaluate((input) => input.required && input.labels.length > 0));
    const password = randomBytes(24).toString("base64url");
    await page.locator("main input[name=new_password1]").fill(password);
    await page.locator("main input[name=new_password2]").fill(password);
    const [response] = await Promise.all([
      page.waitForResponse((result) => result.request().method() === "POST"),
      page.locator("main form").evaluate((form) => form.submit()),
    ]);
    assert.equal(response.status(), 400);
    assert(response.headers()["cache-control"].includes("no-store"));
    assert.equal(response.headers()["referrer-policy"], "same-origin");
    await page.locator("main .errorlist").waitFor();
    assert(await code.evaluate((input) => input.getAttribute("aria-invalid") === "true"));
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  } finally {
    await context.close();
  }
}

async function verifyCarrierSnapshot(browser, origin, admin, queueUrl) {
  const agent = await browser.newContext({ viewport: { width: 390, height: 844 } });
  try {
    const page = await agent.newPage();
    await signIn(page, origin, {
      username: required("SHIFT_SMOKE_PEER_USERNAME"),
      password: required("SHIFT_SMOKE_PEER_PASSWORD"),
      seed: required("SHIFT_SMOKE_PEER_TOTP_SEED"),
    });
    await page.goto(queueUrl);

    smokeStage = "C02: manual choice in a mobile service form";
    await createTicket(page);
    await page.getByRole("button", { name: "Call next" }).click();
    const carrier = page.getByLabel("Telephone carrier");
    assert.equal(await carrier.inputValue(), "");
    await carrier.selectOption({ label: "Synthetic carrier" });
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    await finishVisit(page);

    smokeStage = "C02: historical label after deactivation";
    await admin.getByRole("link", { name: /Synthetic carrier/ }).click();
    await admin.getByLabel("Active").uncheck();
    await admin.getByRole("button", { name: "Save carrier" }).click();
    await admin.getByRole("link", { name: /Synthetic carrier Inactive/ }).waitFor();
    const reportsUrl = new URL("reports/", queueUrl);
    const challenge = page.waitForResponse(
      (response) => response.url() === reportsUrl.href && response.request().method() === "GET",
    );
    await page.locator(".sidebar nav").getByRole("link", { name: "Reports", exact: true }).click();
    await verifyReportAccess(page, queueUrl, await challenge, "PEER_");
    await page.getByRole("link", { name: "History" }).click();
    await page.getByRole("link", { name: /^Ticket \d+$/ }).click();
    await page.getByText("Synthetic carrier", { exact: true }).waitFor();
  } finally {
    await agent.close();
  }
}

async function verifyAdminAcceptance(browser, origin) {
  const directory = required("SHIFT_SMOKE_EVIDENCE");
  fs.mkdirSync(directory, { recursive: true });
  const evidence = {
    sha: required("SHIFT_SMOKE_SHA"),
    profile: "admin",
    result: "running",
    captures: [],
    checks: [],
    versions: {
      node: process.version,
      playwright: require("playwright/package.json").version,
      python: required("SHIFT_SMOKE_PYTHON_VERSION"),
      django: required("SHIFT_SMOKE_DJANGO_VERSION"),
      postgresql: required("SHIFT_SMOKE_POSTGRES_VERSION"),
    },
    fixtures: "Synthetic accounts and fictional organizations A (34 stores) and B (one store)",
    coverage: [
      "tests/test_shell_navigation.py: role and mixed-scope navigation",
      "tests/test_reassignment.py: MFA, revocation, isolation, audit and concurrency",
      "tests/test_staff_invitation.py: invitations, MFA, revocation and return",
      "tests/test_location_staff.py: staff forms, authorization and revocation",
      "tests/test_platform_admin.py: denied writes, organization isolation and time-zone validation",
    ],
  };
  const writeEvidence = () => {
    evidence.stage = smokeStage;
    evidence.browser = browser.version();
    fs.writeFileSync(
      path.join(directory, "manifest.json"),
      `${JSON.stringify(evidence, null, 2)}\n`,
    );
    const rows = evidence.captures.map(
      (item) =>
        `- ${item.file} · ${item.language} · ${item.theme} · ${item.viewport} · SHA-256 ${item.sha256}`,
    );
    fs.writeFileSync(
      path.join(directory, "README.md"),
      [
        "# C07.1 synthetic administrative evidence",
        "",
        `Commit: ${evidence.sha}`,
        `Result: ${evidence.result}`,
        `Stage: ${smokeStage}`,
        ...(evidence.failure
          ? [`Failure: ${evidence.failure.kind} (${evidence.failure.location})`]
          : []),
        `Versions: ${JSON.stringify(evidence.versions)}; Chromium ${evidence.browser}`,
        `Fixtures: ${evidence.fixtures}`,
        "",
        "## Existing PostgreSQL coverage",
        ...evidence.coverage.map((item) => `- ${item}`),
        "",
        "## Completed checks",
        ...evidence.checks.map((check) => `- ${check}`),
        "",
        "## Captures",
        ...rows,
        "",
      ].join("\n"),
    );
  };
  const passed = (check) => {
    evidence.checks.push(check);
    writeEvidence();
  };
  const capture = async (page, screen, language, theme, viewport) => {
    const permitted = {
      organizations: /^\/organizations\/$/,
      stores: /^\/organizations\/\d+\/$/,
      territories: /^\/organizations\/\d+\/territories\/$/,
      roles: /^\/organizations\/\d+\/stores\/\d+\/roles\/$/,
      roster: /^\/queue\/\d+\/staff\/$/,
      timezone: /^\/organizations\/\d+\/$/,
      selector: /^\/queue\/$/,
      "roster-invalid": /^\/queue\/\d+\/staff\/$/,
      identity: /^\/organizations\/\d+\/identity\/$/,
      assignment: /^\/queue\/\d+\/follow-ups\/unassigned\/$/,
    };
    assert(
      permitted[screen]?.test(new URL(page.url()).pathname),
      "Screen is not permitted for evidence",
    );
    const file = `${screen}-${language}-${theme}-${viewport.width}x${viewport.height}.png`;
    const bytes = await page.screenshot({ animations: "disabled" });
    fs.writeFileSync(path.join(directory, file), bytes);
    evidence.captures.push({
      file,
      language,
      theme,
      viewport: `${viewport.width}x${viewport.height}`,
      sha256: createHash("sha256").update(bytes).digest("hex"),
    });
    writeEvidence();
  };
  writeEvidence();
  let context;
  try {
    smokeStage = "admin: browser context setup";
    context = await browser.newContext({
      viewport: { width: 1440, height: 900 },
      timezoneId: "Europe/Madrid",
    });
    const page = await context.newPage();
    smokeStage = "admin: store administrator authentication";
    await signIn(page, origin, {
      username: required("SHIFT_SMOKE_STORE_ADMIN_USERNAME"),
      password: required("SHIFT_SMOKE_STORE_ADMIN_PASSWORD"),
      seed: required("SHIFT_SMOKE_STORE_ADMIN_TOTP_SEED"),
    });
    await page.goto(new URL("/queue/", origin).href);
    await page
      .locator(".store-card")
      .filter({ hasText: required("SHIFT_SMOKE_LOCATION") })
      .click();
    const queueUrl = page.url();
    smokeStage = "admin: roster and contextual invitation";
    await page.locator(".sidebar nav").getByRole("link", { name: "Manage agents" }).click();
    await page.getByRole("heading", { name: "Assigned agents" }).waitFor();
    assert.equal(await page.evaluate(() => document.activeElement.tagName), "BODY");
    assert.equal(await page.evaluate(() => scrollY), 0);
    assert(
      await page
        .locator("#roster")
        .evaluate(
          (element) =>
            element.getBoundingClientRect().top <
            document.querySelector("#new-agent").getBoundingClientRect().top,
        ),
    );
    await page.keyboard.press("Tab");
    assert(await page.evaluate(() => document.activeElement.matches(":focus-visible")));
    await page.evaluate(() => document.activeElement.blur());
    assert(await page.locator(".staff-roster").getByText("synthetic-main").isVisible());
    await page.setViewportSize({ width: 390, height: 844 });
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    const longName = page.locator(".staff-roster span").filter({
      hasText: `synthetic-${"longname".repeat(12)}`,
    });
    assert(await longName.isVisible());
    assert(
      await longName.evaluate(
        (element) =>
          element.scrollWidth <= element.clientWidth &&
          element.scrollHeight <= element.clientHeight,
      ),
    );
    smokeStage = "admin: filter the already authorized roster";
    const rosterFilter = page.getByRole("searchbox", { name: "Search assigned agents" });
    await rosterFilter.fill("LONGNAME");
    assert(await longName.isVisible());
    assert(await page.locator(".staff-roster").getByText("synthetic-main").isHidden());
    await rosterFilter.fill("no-match-98765");
    await page.getByText("No matching agents.").waitFor();
    await rosterFilter.fill("");
    assert(await page.locator(".staff-roster").getByText("synthetic-main").isVisible());
    assert(await page.getByText("No matching agents.").isHidden());
    await capture(page, "roster", "en", "system", { width: 390, height: 844 });
    await page.setViewportSize({ width: 1440, height: 900 });
    await capture(page, "roster", "en", "system", { width: 1440, height: 900 });
    smokeStage = "admin: invalid staff form";
    await page.locator("#new-agent summary").click();
    await page.locator("#new-agent form").evaluate((form) => {
      form.noValidate = true;
      form.requestSubmit();
    });
    await page.locator("#new-agent[open] .errorlist").first().waitFor();
    const invalidUsername = page.locator("#new-agent #id_username");
    await page.waitForFunction(() => document.activeElement?.id === "id_username");
    assert(await invalidUsername.evaluate((element) => element.matches(":focus")));
    assert.equal(await page.locator('#new-agent input[type="password"]').count(), 2);
    assert.deepEqual(
      await page
        .locator('#new-agent input[type="password"]')
        .evaluateAll((fields) => fields.map((field) => field.value)),
      ["", ""],
    );
    await capture(page, "roster-invalid", "en", "system", { width: 1440, height: 900 });
    await page.goto(new URL("staff/", queueUrl).href);
    passed("Invalid staff form opens and focuses the invalid username");
    smokeStage = "admin: unassigned follow-ups";
    await page.setViewportSize({ width: 390, height: 844 });
    await page.getByRole("link", { name: "Unassigned follow-ups" }).click();
    const assignment = page.locator("main form").filter({ has: page.locator("#recipient") });
    const independent = page.getByRole("form", { name: "Independent tasks" });
    assert.equal(await assignment.getByRole("checkbox").count(), 2);
    assert.doesNotMatch(
      await page.locator("main").textContent(),
      /handover note|independent handover|5550123/,
    );
    const recipient = assignment.getByRole("combobox", { name: "Agent", exact: true });
    await recipient.selectOption({ label: "synthetic-single-agent" });
    await recipient.focus();
    for (const ticket of await assignment.getByRole("checkbox", { name: /^Ticket \d+$/ }).all()) {
      await page.keyboard.press("Tab");
      assert(
        await ticket.evaluate((input) => {
          const label = input.closest("label").getBoundingClientRect();
          const control = input.getBoundingClientRect();
          const style = getComputedStyle(input);
          const outline = parseFloat(style.outlineWidth) + parseFloat(style.outlineOffset);
          return (
            input.matches(":focus-visible") &&
            parseFloat(style.outlineWidth) > 0 &&
            label.height >= 48 &&
            label.width >= 48 &&
            control.top >= outline &&
            control.bottom + outline <= innerHeight &&
            control.left >= outline &&
            control.right + outline <= innerWidth
          );
        }),
        "Each ticket needs a visible keyboard focus and a full-size label",
      );
      await page.keyboard.press("Space");
      assert(await ticket.isChecked());
    }
    assert.equal(await assignment.getByRole("checkbox", { checked: true }).count(), 2);
    await page.keyboard.press("Tab");
    assert(
      await assignment
        .getByRole("button", { name: "Assign selected follow-ups" })
        .evaluate((button) => button.matches(":focus-visible")),
    );
    await page.evaluate(() => document.activeElement.blur());
    await capture(page, "assignment", "en", "system", { width: 390, height: 844 });
    await page.setViewportSize({ width: 1440, height: 900 });
    await capture(page, "assignment", "en", "system", { width: 1440, height: 900 });
    await assignment.getByRole("button", { name: "Assign selected follow-ups" }).click();
    smokeStage = "admin: separate task assignment";
    await assignment.waitFor({ state: "detached" });
    await independent.locator("#recipient-tasks").selectOption({ label: "synthetic-single-agent" });
    const independentTask = independent.getByRole("checkbox", { name: /^Task \d+$/ });
    await independentTask.check();
    await independent.getByRole("button", { name: "Assign selected tasks" }).click();
    await page.getByText("No unassigned follow-ups.").waitFor();
    await page.setViewportSize({ width: 390, height: 844 });
    for (const language of ["es", "en"]) {
      await page.locator(".user-menu summary").click();
      await page.locator("#language").selectOption(language);
      await page.locator('.user-menu form[action="/language/"] button').click();
      await page.locator(`html[lang=${language}]`).waitFor();
      const empty =
        language === "es" ? "No hay seguimientos sin asignar." : "No unassigned follow-ups.";
      await page.getByText(empty).waitFor();
      assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    }
    await page.locator("main").getByRole("link", { name: "Manage agents" }).click();
    await page.setViewportSize({ width: 1440, height: 900 });
    passed("Store manager inbox, private batch assignment and bilingual mobile empty state");
    smokeStage = "admin: invitation return";
    await page.locator("main").getByRole("link", { name: "Create activation link" }).click();
    await page.locator("main").getByRole("link", { name: "Manage agents" }).click();
    assert.match(new URL(page.url()).pathname, /\/staff\/$/);
    assert(
      [403, 404].includes(
        (await page.request.get(new URL("/organizations/", origin).href)).status(),
      ),
    );
    const adminCsrf = (await context.cookies(origin)).find((cookie) => cookie.name === "csrftoken");
    assert(adminCsrf);
    const deniedPost = await page.request.post(new URL("/organizations/", origin).href, {
      form: { name: "Synthetic forbidden organization", csrfmiddlewaretoken: adminCsrf.value },
      headers: { Origin: origin },
    });
    assert([403, 404].includes(deniedPost.status()));
    passed("Roster priority, focus, long name, invitation return and unauthorized GET/POST");
    smokeStage = "admin: platform authentication";
    const platform = await browser.newContext({
      viewport: { width: 1440, height: 900 },
      timezoneId: "Europe/Madrid",
    });
    try {
      const admin = await platform.newPage();
      await signIn(admin, origin, {
        username: required("SHIFT_SMOKE_PLATFORM_USERNAME"),
        password: required("SHIFT_SMOKE_PLATFORM_PASSWORD"),
        seed: required("SHIFT_SMOKE_PLATFORM_TOTP_SEED"),
      });
      smokeStage = "admin: organizations and 34 stores";
      await admin.goto(new URL("/organizations/", origin).href);
      assert.equal(
        await admin.getByText("Synthetic forbidden organization", { exact: true }).count(),
        0,
      );
      await capture(admin, "organizations", "en", "system", { width: 1440, height: 900 });
      await admin.locator(".store-card").filter({ hasText: "Fictional Stores A" }).click();
      assert.equal(await admin.locator("main ul.location-list > li").count(), 34);
      smokeStage = "admin: filter authorized stores without new requests";
      const storesFilter = admin.getByRole("searchbox", { name: "Search stores" });
      await storesFilter.fill("store 01");
      assert.equal(await admin.locator("#organization-stores li:visible").count(), 1);
      await storesFilter.fill("no-match-98765");
      await admin.getByText("No matching stores.").waitFor();
      await storesFilter.fill("");
      assert.equal(await admin.locator("#organization-stores li:visible").count(), 34);
      const storesUrl = admin.url();
      passed("Organization with 34 synthetic stores");
      await capture(admin, "stores", "en", "system", { width: 1440, height: 900 });
      smokeStage = "C07.3: scoped territory management";
      await admin.getByRole("link", { name: "Territories" }).click();
      await admin.locator("#territory-name").fill("Synthetic North");
      await admin.getByRole("button", { name: "Add territory" }).click();
      await admin.getByRole("heading", { name: "Synthetic North" }).waitFor();
      const stores = admin.locator("main select[name=territory]");
      assert.equal(await stores.count(), 34);
      await stores.first().selectOption({ label: "Synthetic North" });
      await admin.getByRole("button", { name: "Apply", exact: true }).first().click();
      await admin.locator("main select[name=territory] option[selected]").first().waitFor({
        state: "attached",
      });
      assert.equal(
        await stores.first().evaluate((field) => field.selectedOptions[0].text),
        "Synthetic North",
      );
      assert.equal(await stores.last().inputValue(), "0");
      // Give the coordinator one aggregate-only store in addition to two direct grants.
      const derivedStore = admin.getByLabel("Synthetic Store 03 · Territory", { exact: true });
      await derivedStore.selectOption({ label: "Synthetic North" });
      await derivedStore.locator("..").getByRole("button", { name: "Apply" }).click();
      await derivedStore.locator("option[selected]").waitFor({ state: "attached" });
      await admin
        .locator('form:has(input[name="username"]) input[name="username"]')
        .fill(required("SHIFT_SMOKE_COORDINATOR_USERNAME"));
      await admin.getByRole("button", { name: "Assign role" }).click();
      await admin.getByRole("button", { name: /^Remove role/ }).waitFor();
      for (const viewport of [
        { width: 390, height: 844 },
        { width: 1440, height: 900 },
      ]) {
        await admin.setViewportSize(viewport);
        assert(await admin.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
        await capture(admin, "territories", "en", "system", viewport);
      }
      await admin.goto(storesUrl);
      passed("Territory setup and assignment of one of 34 stores");
      smokeStage = "C09: scoped display name and preview";
      await admin.getByRole("link", { name: "Organization identity" }).click();
      const visualName = "Synthetic international service and customer assistance department";
      await admin.getByLabel("Display name").fill(visualName);
      await admin.getByRole("button", { name: "Preview" }).click();
      assert.equal(
        await admin.locator("main .brand-name").innerText(),
        `${visualName}\nQueue management`,
      );
      assert(!(await admin.title()).includes(visualName));
      await admin.getByRole("button", { name: "Save display name" }).click();
      await admin.locator(".sidebar .brand-name").filter({ hasText: visualName }).waitFor();
      assert((await admin.title()).includes(visualName));
      for (const viewport of [
        { width: 390, height: 844 },
        { width: 1440, height: 900 },
      ]) {
        await admin.setViewportSize(viewport);
        assert(await admin.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
        await capture(admin, "identity", "en", "system", viewport);
      }
      await admin.getByRole("button", { name: "Reset display name" }).click();
      await admin.locator("aside .brand-name").filter({ hasText: "Shift Manager" }).waitFor();
      await admin.goto(storesUrl);
      passed("Organization display name preview, wrapping and reset");
      smokeStage = "C02: optional carrier catalog";
      await admin.getByRole("link", { name: "Carrier catalog" }).click();
      await admin.getByRole("heading", { name: "Carrier catalog" }).waitFor();
      await admin.getByLabel(/^Name:?$/).fill("Synthetic carrier");
      await admin.getByRole("button", { name: "Save carrier" }).click();
      await admin.getByRole("link", { name: /Synthetic carrier/ }).waitFor();
      await verifyCarrierSnapshot(browser, origin, admin, queueUrl);
      passed("Mobile carrier choice and historical label after deactivation");
      await admin.goto(storesUrl);
      smokeStage = "admin: time zone picker";
      const picker = admin.locator("[data-time-zone-picker]");
      const select = picker.locator("select");
      assert.equal(await select.evaluate((element) => element.tagName), "SELECT");
      await select.selectOption("UTC");
      await picker.locator("summary").click();
      await picker.locator('input[type="search"]').fill("Madrid");
      assert.equal(await select.inputValue(), "UTC");
      assert.equal(await select.locator('option[value="Europe/Madrid"]').count(), 1);
      await picker.locator('input[type="search"]').fill("no-synthetic-match-98765");
      assert(await picker.locator("[data-zone-no-matches]").isVisible());
      assert.equal(await select.inputValue(), "UTC");
      await picker.locator("summary").click();
      await admin.waitForFunction(
        () => document.querySelector("[data-time-zone-picker] select").options.length > 100,
      );
      assert.equal(await picker.locator('input[type="search"]').inputValue(), "");
      assert.equal(await select.inputValue(), "UTC");
      await picker.locator("[data-zone-suggestion]").click();
      assert.equal(await select.inputValue(), "Europe/Madrid");
      await picker.scrollIntoViewIfNeeded();
      await capture(admin, "timezone", "en", "system", { width: 1440, height: 900 });
      const csrf = (await platform.cookies(origin)).find((cookie) => cookie.name === "csrftoken");
      assert(csrf);
      const invalid = await platform.request.post(storesUrl, {
        form: {
          name: "Synthetic invalid zone",
          timezone_name: "Invalid/Zone",
          csrfmiddlewaretoken: csrf.value,
        },
        headers: { Origin: origin },
      });
      assert.equal(invalid.status(), 400);
      assert.match(await invalid.text(), /Select a valid choice/);
      await admin.goto(storesUrl);
      assert.equal(await admin.getByText("Synthetic invalid zone", { exact: true }).count(), 0);
      await admin.locator("#id_name").fill("Synthetic JavaScript store");
      await admin.locator("#id_timezone_name").selectOption("Europe/Madrid");
      await admin.locator('#add-store button[type="submit"]').click();
      const savedWithJs = admin.locator("main ul.location-list > li").filter({
        has: admin.locator("strong").filter({ hasText: /^Synthetic JavaScript store$/ }),
      });
      await savedWithJs.waitFor();
      assert.match(await savedWithJs.locator("p").textContent(), /Europe\/Madrid/);
      const plain = await browser.newContext({
        javaScriptEnabled: false,
        storageState: await platform.storageState(),
      });
      try {
        const noJs = await plain.newPage();
        await noJs.goto(storesUrl);
        assert(await noJs.locator("[data-list-filter]").isHidden());
        assert.equal(await noJs.locator("#organization-stores li:visible").count(), 35);
        assert(await noJs.locator("[data-time-zone-picker] select").isVisible());
        assert(await noJs.locator("[data-time-zone-tools]").isHidden());
      } finally {
        await plain.close();
      }
      passed(
        "Native time zone, search, no match, browser suggestion, invalid value and no-JavaScript rendering",
      );
      smokeStage = "admin: store roles";
      await admin
        .locator("main ul.location-list > li")
        .filter({ hasText: "Synthetic Store 01" })
        .getByRole("link", { name: /Administrative roles/ })
        .click();
      await admin.getByRole("heading", { name: "Administrative roles" }).waitFor();
      const rolesFilter = admin.getByLabel("Search by username or role");
      const roles = admin.locator("#administrative-roles li:visible");
      await rolesFilter.fill("synthetic-coordinator");
      assert.equal(await roles.count(), 1);
      await rolesFilter.fill("coordinator");
      assert.equal(await roles.count(), 2);
      await rolesFilter.fill("no-synthetic-match");
      await admin.getByText("No matching roles.").waitFor();
      assert.equal(await roles.count(), 0);
      assert.equal(await admin.locator("#assigned-agents li:visible").count(), 4);
      await rolesFilter.fill("");
      assert.equal(await roles.count(), 4);
      const longAgent = `synthetic-${"longname".repeat(12)}`;
      const reassignment = admin.getByRole("link", { name: `Reassign agent ${longAgent}` });
      assert.equal(await reassignment.count(), 1);
      assert.equal((await reassignment.textContent()).trim(), "Reassign agent");
      const assignments = admin.getByLabel("Search assigned agents");
      await assignments.fill("longname");
      assert.equal(await admin.locator("#assigned-agents li:visible").count(), 1);
      assert(await reassignment.isVisible());
      await assignments.fill("");
      assert.equal(await admin.locator("#assigned-agents li:visible").count(), 4);
      await capture(admin, "roles", "en", "system", { width: 1440, height: 900 });
      smokeStage = "admin: Spanish mobile presentation";
      await admin.locator(".user-menu summary").click();
      await admin.locator("#language").selectOption("es");
      await admin.locator('.user-menu form[action="/language/"] button').click();
      await admin.locator("html[lang=es]").waitFor();
      await admin.setViewportSize({ width: 390, height: 844 });
      await admin.locator(".user-menu summary").click();
      await admin.locator("#theme").selectOption("dark");
      await admin.locator(".user-menu summary").click();
      assert(await admin.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
      const action = admin.getByRole("link", { name: `Reasignar comercial ${longAgent}` });
      await action.focus();
      await admin.keyboard.press("Shift+Tab");
      await admin.keyboard.press("Tab");
      assert(
        await action.evaluate((link) => {
          const name = link.previousElementSibling;
          const left = name.getBoundingClientRect();
          const right = link.getBoundingClientRect();
          const row = link.closest("li").getBoundingClientRect();
          const style = getComputedStyle(link);
          const outline = parseFloat(style.outlineWidth) + parseFloat(style.outlineOffset);
          return (
            link === document.activeElement &&
            link.matches(":focus-visible") &&
            name.scrollWidth <= name.clientWidth &&
            style.outlineStyle !== "none" &&
            (left.right < right.left - outline || left.bottom < right.top - outline) &&
            row.top < right.top - outline &&
            row.bottom > right.bottom + outline &&
            right.height >= 44
          );
        }),
      );
      await capture(admin, "roles", "es", "dark", { width: 390, height: 844 });
      await action.click();
      await admin.getByRole("heading", { name: "Reasignar comercial" }).waitFor();
      assert(await admin.getByText(longAgent, { exact: true }).isVisible());
      assert(await admin.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
      await admin.goto(storesUrl);
      assert(await admin.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
      await capture(admin, "stores", "es", "dark", { width: 390, height: 844 });
      await admin.goto(new URL("/organizations/", origin).href);
      await admin.locator(".store-card").filter({ hasText: "Fictional Stores B" }).click();
      assert.equal(await admin.locator("main ul.location-list > li").count(), 1);
      assert([403, 404].includes((await admin.request.get(queueUrl)).status()));
      passed(
        "Role display, Spanish dark mobile reflow, one-store organization and platform isolation",
      );
      smokeStage = "admin: store creation without JavaScript";
      const noScript = await browser.newContext({
        javaScriptEnabled: false,
        storageState: await platform.storageState(),
      });
      try {
        const noJsPage = await noScript.newPage();
        await noJsPage.goto(storesUrl);
        smokeStage = "admin: no-JavaScript name";
        await noJsPage.locator("#id_name").fill("Synthetic no-JavaScript store");
        smokeStage = "admin: no-JavaScript time zone";
        await noJsPage.locator("#id_timezone_name").selectOption("Europe/Madrid");
        smokeStage = "admin: no-JavaScript submission";
        const [submission] = await Promise.all([
          noJsPage.waitForResponse((response) => response.request().method() === "POST"),
          noJsPage.locator('#add-store button[type="submit"]').click(),
        ]);
        smokeStage = `admin: no-JavaScript submission status ${submission.status()}`;
        assert.equal(submission.status(), 302);
        assert.equal(
          new URL(submission.headers().location, origin).pathname,
          new URL(storesUrl).pathname,
        );
        smokeStage = "admin: no-JavaScript saved store";
        await noJsPage.goto(storesUrl);
        const savedStore = noJsPage.locator("main ul.location-list > li").filter({
          has: noJsPage.locator("strong").filter({ hasText: /^Synthetic no-JavaScript store$/ }),
        });
        await savedStore.waitFor();
        assert.match(await savedStore.locator("p").textContent(), /Europe\/Madrid/);
      } finally {
        await noScript.close();
      }
      passed("Store creation with native time zone selector and JavaScript disabled");
    } finally {
      await platform.close();
    }
    for (const role of ["SINGLE", "COORDINATOR"]) {
      smokeStage = `admin: ${role} navigation`;
      const roleContext = await browser.newContext({ viewport: { width: 1440, height: 900 } });
      try {
        const rolePage = await roleContext.newPage();
        await signIn(rolePage, origin, {
          username: required(`SHIFT_SMOKE_${role}_USERNAME`),
          password: required(`SHIFT_SMOKE_${role}_PASSWORD`),
          seed: required(`SHIFT_SMOKE_${role}_TOTP_SEED`),
          expectSelector: role === "COORDINATOR",
        });
        if (role === "SINGLE") {
          assert.match(new URL(rolePage.url()).pathname, /^\/queue\/\d+\/$/);
          assert.equal(await rolePage.locator("a.active-store").count(), 0);
          assert(
            [403, 404].includes(
              (await rolePage.request.get(new URL("/organizations/", origin).href)).status(),
            ),
          );
        } else {
          const cards = rolePage.locator("main .store-card");
          assert.deepEqual(await cards.locator("strong").allTextContents(), [
            "Synthetic Store 01",
            "Synthetic Store 02",
            "Store coordination",
          ]);
          await capture(rolePage, "selector", "en", "system", { width: 1440, height: 900 });
          await cards.nth(1).click();
          assert.equal(
            (await rolePage.locator(".active-store-name").textContent()).trim(),
            "Synthetic Store 02",
          );
          await rolePage
            .locator(".sidebar nav")
            .getByRole("link", { name: "Reports", exact: true })
            .click();
          assert.equal(
            (await rolePage.locator(".active-store-name").textContent()).trim(),
            "Synthetic Store 02",
          );
          await rolePage.locator("a.active-store").click();
          await rolePage.locator("main .store-card").first().click();
          assert.equal(
            (await rolePage.locator(".active-store-name").textContent()).trim(),
            "Synthetic Store 01",
          );
          await rolePage.goto(new URL("/queue/", origin).href);
          await rolePage.locator(".user-menu summary").click();
          await rolePage.locator("#language").selectOption("es");
          await rolePage.locator('.user-menu form[action="/language/"] button').click();
          await rolePage.locator("html[lang=es]").waitFor();
          for (const width of [320, 390]) {
            await rolePage.setViewportSize({ width, height: 844 });
            const selector = await rolePage.evaluate(() => {
              const bounds = (element) => element.getBoundingClientRect();
              const navigation = document.querySelector(".sidebar nav a");
              const about = document.createRange();
              about.selectNodeContents(document.querySelector(".about summary"));
              const controls = document.querySelectorAll(
                ".brand, .sidebar nav a, .active-store, .user-menu summary, .about summary",
              );
              return {
                fits: document.documentElement.scrollWidth <= innerWidth,
                targets: [...controls].every((control) => bounds(control).height >= 44),
                compact: bounds(navigation).top < bounds(document.querySelector(".brand")).bottom,
                about: about.getClientRects().length === 1,
              };
            });
            assert(selector.fits && selector.targets && selector.about);
            if (width === 390) assert(selector.compact);
          }
          await capture(rolePage, "selector", "es", "system", { width: 390, height: 844 });
          smokeStage = "C08: aggregate-only territory and separate verification";
          await rolePage.locator(".user-menu summary").click();
          await rolePage.locator("#language").selectOption("en");
          await rolePage.locator('.user-menu form[action="/language/"] button').click();
          await rolePage.locator("html[lang=en]").waitFor();
          const coordination = await cards.last().evaluate((link) => link.href);
          assert.equal(new URL(coordination).origin, origin);
          assert.match(new URL(coordination).pathname, /^\/coordination\/\d+\/$/);
          const restricted = await rolePage.goto(coordination);
          await verifyReportAccess(rolePage, coordination, restricted, "COORDINATOR_", true);
          const rows = rolePage.locator("main .location-list > li");
          await rows.first().waitFor({ timeout: 5000 });
          assert.deepEqual(await rows.locator("h2").allTextContents(), [
            "Synthetic Store 01",
            "Synthetic Store 02",
            "Synthetic Store 03",
          ]);
          assert.equal(await rows.nth(2).getByRole("link").count(), 0);
          assert.equal(await rows.first().getByRole("link").count(), 2);
          await rolePage.getByLabel(/^Territory:?$/).selectOption({ label: "Synthetic North" });
          await rolePage.getByRole("button", { name: "View report" }).click();
          await rolePage.waitForURL(/territory=\d+/);
          await rows.first().waitFor({ timeout: 5000 });
          assert.deepEqual(await rows.locator("h2").allTextContents(), [
            "Synthetic Store 01",
            "Synthetic Store 03",
          ]);
          assert.equal(await rows.getByRole("link").count(), 0);
          for (const width of [320, 390, 1440]) {
            await rolePage.setViewportSize({ width, height: 844 });
            assert(
              await rolePage.evaluate(() => document.documentElement.scrollWidth <= innerWidth),
            );
          }
          passed(
            "Territory summary with fresh verification, no drill-down and no duplicate stores",
          );
          assert(
            [403, 404].includes(
              (await rolePage.request.get(new URL("staff/", queueUrl).href)).status(),
            ),
          );
        }
      } finally {
        await roleContext.close();
      }
      passed(`${role} navigation and authorization`);
    }
    await verifyInvitation(browser, origin, page);
    passed("Private invitation, keyboard activation and missing second factor rejection");
    smokeStage = "admin: completed";
    evidence.result = "passed";
  } catch (error) {
    evidence.result = "failed";
    const location = String(error.stack || "").match(/smoke_queue_browser\.cjs:\d+:\d+/)?.[0];
    evidence.failure = {
      kind: ["AssertionError", "TimeoutError"].includes(error.name) ? error.name : "Error",
      location: location || "unavailable",
    };
    throw error;
  } finally {
    writeEvidence();
    if (context) await context.close();
  }
}

async function verifyUnavailableAppearanceStorage(page, queueUrl) {
  const probe = await page.context().newPage();
  try {
    await probe.addInitScript(() => {
      Object.defineProperty(window, "localStorage", {
        get() {
          throw new DOMException("Test storage unavailable", "SecurityError");
        },
      });
    });
    const errors = [];
    probe.on("pageerror", (error) => errors.push(error.message));
    await probe.goto(queueUrl);
    const html = probe.locator("html");
    assert.equal(await html.getAttribute("data-theme"), "system");
    await probe.keyboard.press("Tab");
    const skip = probe.locator(".skip");
    assert(await skip.evaluate((link) => link.matches(":focus-visible")));
    assert(await skip.evaluate((link) => getComputedStyle(link).outlineStyle !== "none"));
    await probe.keyboard.press("Enter");
    assert.equal(await probe.locator("main").evaluate((main) => main.matches(":focus")), true);
    const menu = probe.locator(".user-menu");
    await menu.locator("summary").click();
    await menu.locator("#theme").selectOption("dark");
    await menu.locator("#palette").selectOption("graphite");
    assert.equal(await html.getAttribute("data-theme"), "dark");
    assert.equal(await html.getAttribute("data-palette"), "graphite");
    assert.deepEqual(errors, []);
  } finally {
    await probe.close();
  }
}

async function signOut(page) {
  await page.locator(".user-menu summary").click();
  await page.getByRole("button", { name: "Sign out" }).click();
}

async function refreshQueue(page) {
  await page.evaluate(() => {
    // Request the same immediate refresh as returning to a visible queue.
    document.dispatchEvent(new Event("visibilitychange"));
  });
}

async function verifyNavigationRefresh(page, queueUrl) {
  const snapshotPath = new URL("snapshot/", queueUrl).pathname;
  let mainFrameNavigations = 0;
  const countNavigation = (frame) => {
    if (frame === page.mainFrame()) mainFrameNavigations += 1;
  };
  page.on("framenavigated", countNavigation);
  try {
    const arrival = page.locator("#arrival-name");
    await arrival.fill("Synthetic arrival");
    const stablePoll = page.waitForResponse(
      (response) => new URL(response.url()).pathname === snapshotPath,
      { timeout: 5000 },
    );
    await refreshQueue(page);
    await stablePoll;
    await page.waitForTimeout(100);
    assert.equal(
      mainFrameNavigations,
      0,
      "An unchanged navigation scope must not reload the queue",
    );

    assert.equal(await arrival.inputValue(), "Synthetic arrival");
    await arrival.fill("");
    // A pre-upgrade tab must reload before accepting the new creation form.
    const marker = page.locator("[data-queue-snapshot]");
    const expected = await marker.getAttribute("data-queue-snapshot");
    assert.match(expected, /:10$/);
    await marker.evaluate((snapshot) => {
      snapshot.dataset.queueSnapshot = snapshot.dataset.queueSnapshot.replace(/:10$/, ":9");
      snapshot.querySelector('input[name="operation"]').remove();
    });
    const upgrade = page.waitForEvent("framenavigated", {
      predicate: (frame) => frame === page.mainFrame(),
      timeout: 10000,
    });
    await refreshQueue(page);
    await upgrade;
    await page.waitForLoadState("load", { timeout: 10000 });
    assert.equal(page.url(), queueUrl);
    assert.equal(await marker.getAttribute("data-queue-snapshot"), expected);
    assert(await page.locator('input[name="operation"]').inputValue());

    await page.route(`**${snapshotPath}*`, async (route) => {
      const response = await route.fetch();
      const originalBody = await response.text();
      const body = originalBody.replace(
        /data-shell-state="[a-f0-9]{64}"/,
        'data-shell-state="changed-synthetic-scope"',
      );
      assert.notEqual(body, originalBody, "Snapshot should expose the shell state marker");
      await route.fulfill({ response, body });
    });
    const reload = page.waitForEvent("framenavigated", {
      predicate: (frame) => frame === page.mainFrame(),
      timeout: 10000,
    });
    await refreshQueue(page);
    await reload;
    await page.waitForLoadState("load", { timeout: 10000 });
    assert.equal(page.url(), queueUrl);
    await page.unroute(`**${snapshotPath}*`);
  } finally {
    page.off("framenavigated", countNavigation);
    await page.unroute(`**${snapshotPath}*`);
  }
}

async function createTicket(page) {
  const reason = page.getByLabel("Category", { exact: true });
  await reason.selectOption({ index: 1 });
  await page.getByRole("button", { name: "Create ticket", exact: true }).click();
}

async function finishVisit(page, waitForClose = true) {
  const original = page.url();
  const reason = page.getByLabel(/^Service reason:?$/);
  if (!(await reason.inputValue())) await reason.selectOption({ index: 1 });
  await page.getByRole("button", { name: "Finish", exact: true }).click();
  if (waitForClose) await page.waitForURL((url) => url.href !== original);
}

async function resumeAndFinish(page, name = /^Resume ticket /) {
  await page.getByRole("link", { name }).click();
  await finishVisit(page);
}

async function verifyQueuePriority(page, queueUrl) {
  const button = (name) => page.getByRole("button", { name, exact: true });
  const primary = page.locator(".queue-overview .primary");
  const category = page.getByLabel("Category", { exact: true });
  const create = button("Create ticket");
  const arrival = page.locator("#arrival-name");
  const callNext = button("Call next");
  const walkIn = button("Serve walk-in");
  const resume = page.getByRole("link", { name: /^Resume ticket / });
  const boardNumbers = () => page.locator(".board-list .number").allTextContents();
  const baseline = page.viewportSize();

  async function checkLayout(width, height, controls) {
    await page.setViewportSize({ width, height });
    await page.evaluate(() => window.scrollTo(0, 0));
    const bottomNavigation = page.locator(".agent-frame .sidebar nav").first();
    const nav = await bottomNavigation.boundingBox();
    const visibleBottom = nav && nav.y > height / 2 ? nav.y : height;
    smokeStage = `B02 waiting queue layout: ${width} × ${height}`;
    for (const control of controls) {
      const rect = await control.boundingBox();
      assert(
        rect && rect.y >= 0 && rect.y + rect.height <= visibleBottom,
        `Control outside ${width} × ${height} viewport: ${control}`,
      );
      assert(rect.height >= 44 && rect.x >= 0 && rect.x + rect.width <= width);
    }
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  }

  smokeStage = "B02 empty and waiting queue layout";
  await primary.and(create).waitFor();
  assert.equal(await category.inputValue(), "");
  assert.equal(await callNext.count(), 0);
  await checkLayout(360, 800, [category, arrival, create, walkIn]);
  const longCategory = category
    .locator("option")
    .filter({ hasText: /extended category description/ });
  const longValue = await longCategory.getAttribute("value");
  await category.selectOption(longValue);
  const created = page.waitForResponse(
    (response) => response.url() === queueUrl && response.request().method() === "POST",
  );
  const prevented = await create.evaluate((button) => {
    const attempts = [];
    const observe = (event) => attempts.push(event.defaultPrevented);
    document.addEventListener("submit", observe);
    try {
      button.form.requestSubmit(button);
      button.form.requestSubmit(button);
      return attempts;
    } finally {
      document.removeEventListener("submit", observe);
    }
  });
  assert.deepEqual(prevented, [false, true], "Prevent a second submit in the same tab");
  const submission = await created;
  assert.equal(submission.status(), 302);
  await callNext.waitFor();
  const firstTicket = await boardNumbers();
  assert.equal(firstTicket.length, 1);

  smokeStage = "N01: replay the same creation after an ambiguous response";
  const replay = await page.request.post(queueUrl, {
    form: Object.fromEntries(new URLSearchParams(submission.request().postData())),
    headers: { Origin: new URL(queueUrl).origin },
    maxRedirects: 0,
  });
  assert.equal(replay.status(), 302);
  await page.reload();
  await callNext.waitFor();
  const waiting = await boardNumbers();
  assert.deepEqual(waiting, firstTicket);
  smokeStage = "B02 waiting queue layout";
  assert.equal(await category.inputValue(), "");
  await primary.and(callNext).waitFor();
  for (const [width, height] of [
    [360, 800],
    [390, 844],
    [768, 1024],
    [1024, 768],
    [1440, 900],
  ]) {
    await checkLayout(width, height, [callNext, category, arrival, create, walkIn]);
  }

  smokeStage = "B02 ordinary fragment polling";
  await category.selectOption("collection");
  await category.focus();
  const updated = page.locator(".board-head time");
  const originalDocument = await page.locator("body").elementHandle();
  const operation = page.locator('input[name="operation"]');
  const originalOperation = await operation.inputValue();
  assert(originalOperation);
  for (let cycle = 0; cycle < 3; cycle += 1) {
    await page.waitForFunction(
      (previous) => document.querySelector(".board-head time").dateTime !== previous,
      await updated.getAttribute("datetime"),
      { timeout: 25_000 },
    );
    assert.equal(await category.inputValue(), "collection");
    assert.equal(await operation.inputValue(), originalOperation);
    assert(await category.evaluate((select) => select === document.activeElement));
    assert.equal(page.url(), queueUrl);
    assert(await originalDocument.evaluate((body) => body === document.body));
  }
  await originalDocument.dispose();

  smokeStage = "B02 category removed from a refreshed fragment";
  await category.selectOption(longValue);
  const snapshotPattern = `**${new URL("snapshot/", queueUrl).pathname}*`;
  await page.route(
    snapshotPattern,
    async (route) => {
      const response = await route.fetch();
      const before = await response.text();
      const after = before.replace(
        /<option value="\d+">Synthetic consultation with an extended category description for tablet layout<\/option>/,
        "",
      );
      assert.notEqual(after, before);
      await route.fulfill({ response, body: after });
    },
    { times: 1 },
  );
  await refreshQueue(page);
  await page
    .getByText("The selected category is no longer available. Choose another category.", {
      exact: true,
    })
    .waitFor();
  assert.equal(await category.inputValue(), "");
  assert(await category.evaluate((select) => select === document.activeElement));
  await category.selectOption("collection");
  await page.locator("[data-queue-category-notice]").waitFor({ state: "hidden" });

  smokeStage = "B02 connection recovery";
  await page.context().setOffline(true);
  await page.getByText("Offline. Queue actions are paused.", { exact: true }).waitFor();
  assert(await callNext.isDisabled());
  await page.context().setOffline(false);
  await page.getByText("Connection restored. Queue is up to date.", { exact: true }).waitFor();
  assert(!(await callNext.isDisabled()));

  smokeStage = "B02 two-tab queue conflict";
  const other = await page.context().newPage();
  try {
    await other.goto(queueUrl);
    const staleCall = other.getByRole("button", { name: "Call next", exact: true });
    await staleCall.waitFor();
    await page.bringToFront();
    await walkIn.click();
    await returnToQueueAfterClaim(page);
    const conflict = other.waitForResponse(
      (response) => response.url() === queueUrl && response.request().method() === "POST",
    );
    await staleCall.evaluate((control) => control.click());
    assert.equal((await conflict).status(), 409);
    await other.getByRole("alert").filter({ hasText: "already has an active visit" }).waitFor();
  } finally {
    await other.close();
  }
  smokeStage = "B02 busy queue creation and FIFO";
  await primary.and(resume).waitFor();
  assert.deepEqual(await boardNumbers(), waiting);
  assert.equal(await callNext.count(), 0);
  assert.equal(await walkIn.count(), 0);
  await checkLayout(360, 800, [resume, category, create]);
  await createTicket(page);
  const queuedWhileBusy = await boardNumbers();
  assert.equal(queuedWhileBusy.length, 2);
  assert.equal(queuedWhileBusy[0], waiting[0]);
  await resumeAndFinish(page);
  assert.equal(await category.inputValue(), "");
  for (const number of queuedWhileBusy) {
    await callNext.click();
    await returnToQueueAfterClaim(page);
    await resumeAndFinish(page, `Resume ticket ${number.slice(1)}`);
  }
  await page.getByText("No active tickets.", { exact: true }).waitFor();
  await page.setViewportSize(baseline);
}

async function verifyFocusedQueue(browser, page, queueUrl, subject) {
  const peer = await browser.newPage({ serviceWorkers: "block" });
  try {
    smokeStage = "focus regression: authenticate peer";
    await signIn(peer, new URL(queueUrl).origin, {
      username: required("SHIFT_SMOKE_PEER_USERNAME"),
      password: required("SHIFT_SMOKE_PEER_PASSWORD"),
      seed: required("SHIFT_SMOKE_PEER_TOTP_SEED"),
    });
    smokeStage = "focus regression: load peer queue";
    await peer.goto(queueUrl);

    const add = async () => {
      await createTicket(peer);
      const last = await peer.locator(".board-list .number").last().textContent();
      const number = last.trim().slice(1);
      assert.match(number, /^\d+$/);
      return number;
    };
    const call = (tab, number) => tab.getByRole("button", { name: `Call ticket ${number}` });
    const arrivalName = "Synthetic arrival for focus regression";
    const draftName = "Synthetic unfinished arrival";
    const arrival = page.locator("#arrival-name");
    await arrival.fill(draftName);
    await arrival.focus();
    smokeStage = "focus regression: add first ticket";
    await peer.locator("#arrival-name").fill(arrivalName);
    const first = await add();
    smokeStage = "focus regression: add second ticket";
    const second = await add();
    smokeStage = "focus regression: refresh after peer creation";
    const snapshotPath = new URL("snapshot/", queueUrl).pathname;
    const snapshot = page.waitForResponse(
      (response) => new URL(response.url()).pathname === snapshotPath,
    );
    await refreshQueue(page);
    const snapshotResponse = await snapshot;
    smokeStage = "focus regression: verify snapshot privacy";
    assert(snapshotResponse.ok());
    assert(!(await snapshotResponse.text()).includes(arrivalName));
    smokeStage = "focus regression: verify queue privacy after refresh";
    await call(page, second).waitFor();
    assert(!(await page.locator(".board-list").textContent()).includes(arrivalName));
    smokeStage = "focus regression: preserve the arrival draft";
    assert.equal(await arrival.inputValue(), draftName);
    smokeStage = "focus regression: preserve arrival focus";
    assert(await arrival.evaluate((field) => field === document.activeElement));
    await call(page, first).focus();

    smokeStage = "focus regression: claim another ticket and preserve queue focus";
    await call(peer, second).click();
    await returnToQueueAfterClaim(peer);
    await refreshQueue(page);
    await call(page, second).waitFor({ state: "detached", timeout: 5000 });
    assert(await call(page, first).evaluate((button) => button === document.activeElement));
    await resumeAndFinish(peer);
    smokeStage = "focus regression: claim the focused ticket and recover queue focus";
    await call(peer, first).click();
    await peer.locator("[data-visit-form]").waitFor();
    assert.equal(await peer.locator("#id_customer_name").inputValue(), arrivalName);
    await returnToQueueAfterClaim(peer);
    await refreshQueue(page);
    await call(page, first).waitFor({ state: "detached", timeout: 5000 });
    const fallback = page.getByRole("link", { name: "Update queue" });
    assert(await fallback.evaluate((link) => link === document.activeElement));
    await resumeAndFinish(peer);

    smokeStage = "focus regression: polling and queue focus with an active peer";
    await add();
    const next = await add();
    await refreshQueue(page);
    const callNext = page.getByRole("button", { name: "Call next" });
    await callNext.focus();
    await peer.getByRole("button", { name: "Call next" }).click();
    await returnToQueueAfterClaim(peer);
    await refreshQueue(page);
    await page
      .locator(".next-number")
      .filter({ hasText: new RegExp(`^#${next}$`) })
      .waitFor({
        timeout: 5000,
      });
    assert(await callNext.evaluate((button) => button === document.activeElement));

    // The operator keeps a coordinator grant so the same queue stays visible.
    smokeStage = "focus regression: permission revocation reload and fallback focus";
    await peer.locator(".user-menu summary").click();
    await peer.getByRole("link", { name: "Manage agents" }).click();
    await callNext.focus();
    const reloaded = page.waitForEvent("framenavigated", {
      predicate: (frame) => frame === page.mainFrame(),
      timeout: 10000,
    });
    await peer.getByRole("button", { name: `Remove ${subject} from this location` }).click();
    await peer.getByRole("button", { name: `Remove ${subject} from this location` }).waitFor({
      state: "detached",
    });
    await refreshQueue(page);
    await reloaded;
    await page.waitForLoadState("load", { timeout: 10000 });
    await callNext.waitFor({ state: "detached", timeout: 5000 });
    await page.getByRole("button", { name: "Create ticket" }).waitFor({ state: "detached" });
    assert(await fallback.evaluate((link) => link === document.activeElement));
    assert.equal(page.url(), queueUrl);

    smokeStage = "focus regression: peer resumes and finishes after revocation";
    await peer.getByRole("link", { name: "Back to queue" }).click();
    const resume = peer.getByRole("link", { name: /^Resume ticket / });
    assert.equal(await resume.count(), 1);
    await resumeAndFinish(peer);
    await peer.getByRole("button", { name: "Call next" }).click();
    await returnToQueueAfterClaim(peer);
    assert.equal(await resume.count(), 1);
    await resumeAndFinish(peer);
    await refreshQueue(page);
    await page.getByText("No active tickets.", { exact: true }).waitFor();
  } finally {
    await peer.context().close();
  }
}

async function returnToQueueAfterClaim(page) {
  await page.locator("[data-visit-form]").waitFor();
  await page.getByRole("link", { name: "Back to queue" }).click();
}

async function verifySameUserReauthentication(page, queueUrl, credentials) {
  const origin = new URL(queueUrl).origin;
  const context = page.context();
  const other = await context.newPage();
  try {
    const operation = page.locator('input[name="operation"]');
    const before = await operation.inputValue();
    const category = page.getByLabel("Category", { exact: true });
    await category.selectOption("collection");
    await category.focus();
    const updated = page.locator(".board-head time");
    const previous = await updated.getAttribute("datetime");
    let hiddenPolls = 0;
    const snapshotPath = new URL("snapshot/", queueUrl).pathname;
    const countHiddenPoll = (request) => {
      if (new URL(request.url()).pathname === snapshotPath) hiddenPolls += 1;
    };
    page.on("request", countHiddenPoll);
    await page.evaluate(() => {
      Object.defineProperty(document, "hidden", { configurable: true, value: true });
      document.dispatchEvent(new Event("visibilitychange"));
    });
    // Observe longer than the 20-second maximum even when reauthentication is quick.
    const hiddenWindow = new Promise((resolve) => setTimeout(resolve, 21_000));

    await other.goto(origin);
    await signOut(other);
    await signIn(other, origin, credentials);
    await hiddenWindow;
    assert.equal(hiddenPolls, 0, "Hidden queue must not poll");
    page.off("request", countHiddenPoll);
    await page.evaluate(() => {
      delete document.hidden;
      document.dispatchEvent(new Event("visibilitychange"));
    });
    await page.waitForFunction(
      (previous) => document.querySelector(".board-head time").dateTime !== previous,
      previous,
    );
    assert.equal(page.url(), queueUrl);
    assert.equal(await category.inputValue(), "collection");
    assert(await category.evaluate((select) => select === document.activeElement));

    assert(
      before && (await operation.inputValue()) !== before,
      "Session change must renew the operation",
    );
    const post = page.waitForResponse(
      (response) => response.url() === queueUrl && response.request().method() === "POST",
    );
    await page.getByRole("button", { name: "Create ticket" }).click();
    assert.equal((await post).status(), 302, "Fresh queue form must pass Django CSRF validation");
    await page.locator(".board-list").getByText("Collection", { exact: true }).waitFor();
    await page.getByRole("button", { name: "Call next" }).click();
    await returnToQueueAfterClaim(page);
    await resumeAndFinish(page);
    await page.getByText("No active tickets.", { exact: true }).waitFor();
  } finally {
    await other.close();
  }
}

async function verifyQueueLifecycle(page, queueUrl) {
  const button = (name) => page.getByRole("button", { name, exact: true });
  const boardNumbers = () => page.locator(".board-list .number").allTextContents();
  async function add() {
    await createTicket(page);
    return (await boardNumbers()).at(-1).slice(1);
  }
  async function finish(number) {
    await resumeAndFinish(page, `Resume ticket ${number}`);
  }
  const first = await add();
  const second = await add();
  const third = await add();
  await button(`Mark ticket ${first} absent`).click();

  page.once("dialog", (dialog) => dialog.dismiss());
  await button(`Cancel ticket ${third}`).click();
  assert.deepEqual(await boardNumbers(), [`#${second}`, `#${third}`]);
  page.once("dialog", (dialog) => dialog.accept());
  await button(`Cancel ticket ${third}`).click();
  assert.deepEqual(await boardNumbers(), [`#${second}`]);

  await page.getByRole("link", { name: "Absent tickets", exact: true }).click();
  assert.deepEqual(await boardNumbers(), [`#${first}`]);
  const snapshot = new URL("snapshot/?lifecycle=1&transfer=1&view=absent", queueUrl).href;
  const refreshed = page.waitForResponse(snapshot);
  await refreshQueue(page);
  assert.equal((await refreshed).status(), 200);
  await button(`Restore ticket ${first}`).click();
  await page.getByText("No absent tickets.", { exact: true }).waitFor();
  await page.getByRole("link", { name: "Active tickets", exact: true }).click();
  const stackedWait = page.locator(".board-list .ticket-wait > span");
  assert.equal(await stackedWait.count(), 2);
  const initialWait = await stackedWait.nth(0).boundingBox();
  const rejoinWait = await stackedWait.nth(1).boundingBox();
  assert(initialWait && rejoinWait && initialWait.y + initialWait.height <= rejoinWait.y);
  const fourth = await add();
  assert.deepEqual(await boardNumbers(), [`#${second}`, `#${first}`, `#${fourth}`]);

  await button(`Call ticket ${first}`).click();
  await returnToQueueAfterClaim(page);
  await finish(first);
  for (const number of [second, fourth]) {
    await button("Call next").click();
    await returnToQueueAfterClaim(page);
    await finish(number);
  }
  await page.getByText("No active tickets.", { exact: true }).waitFor();
}

async function verifyTransfer(browser, page, queueUrl) {
  const peerName = required("SHIFT_SMOKE_PEER_USERNAME");
  const peer = await browser.newPage({ serviceWorkers: "block" });
  const roster = await page.context().newPage();
  const action = (tab, name) => tab.getByRole("button", { name, exact: true });
  const transfer = action(page, "Transfer");
  const recipient = page.locator('select[name="recipient"]');
  async function addAndCall() {
    await createTicket(page);
    await action(page, "Call next").click();
    await returnToQueueAfterClaim(page);
    return (await page.locator(".my-service .number").textContent()).trim().slice(1);
  }
  async function revoke(expected) {
    const response = roster.waitForResponse(
      (res) => res.url().endsWith("/revoke/") && res.request().method() === "POST",
    );
    await action(roster, `Remove ${peerName} from this location`).click();
    assert.equal((await response).status(), expected);
  }
  try {
    await signIn(peer, new URL(queueUrl).origin, {
      username: peerName,
      password: required("SHIFT_SMOKE_PEER_PASSWORD"),
      seed: required("SHIFT_SMOKE_PEER_TOTP_SEED"),
    });
    await peer.goto(queueUrl);
    const first = await addAndCall();
    const resume = (tab, number) => tab.getByRole("link", { name: `Resume ticket ${number}` });
    const stale = await resume(page, first).getAttribute("href");
    assert(stale);
    await recipient.selectOption({ label: peerName });
    page.once("dialog", (dialog) => dialog.dismiss());
    await transfer.click();
    assert.equal(await resume(page, first).count(), 1);
    page.once("dialog", (dialog) => dialog.accept());
    await transfer.click();
    assert.equal(await resume(page, first).count(), 0);

    const peerFinish = resume(peer, first);
    await peerFinish.waitFor({ timeout: 25_000 });
    await roster.goto(new URL("staff/", queueUrl).href);
    await revoke(409);
    await peer.locator('select[name="recipient"]').selectOption({
      label: required("SHIFT_SMOKE_USERNAME"),
    });
    peer.once("dialog", (dialog) => dialog.accept());
    await action(peer, "Transfer").click();
    await refreshQueue(page);
    const returned = resume(page, first);
    await returned.waitFor();
    await returned.click();
    const staleStatus = await page.locator("[data-visit-form]").evaluate(async (form, previous) => {
      const body = new FormData(form);
      return (await fetch(previous, { method: "POST", body })).status;
    }, stale);
    assert.equal(staleStatus, 409);
    await finishVisit(page);

    const second = await addAndCall();
    await recipient.selectOption({ label: peerName });
    // Keep the submitted values independently of the live region that refresh can replace.
    const revokedTransfer = await transfer.evaluate((button) => [
      ...new FormData(button.form, button),
    ]);
    await revoke(302);
    await refreshQueue(page);
    await transfer.waitFor({ state: "detached" });
    const rejected = await page.evaluate(async (fields) => {
      const body = new URLSearchParams(fields);
      const response = await fetch(window.location.href, { method: "POST", body });
      const html = new DOMParser().parseFromString(await response.text(), "text/html");
      return {
        status: response.status,
        alert: html.querySelector('[role="alert"]')?.textContent.trim(),
      };
    }, revokedTransfer);
    assert.deepEqual(rejected, {
      status: 409,
      alert: "That agent is no longer available for transfer.",
    });
    await resumeAndFinish(page, `Resume ticket ${second}`);
    await page.getByText("No active tickets.", { exact: true }).waitFor();
  } finally {
    await roster.close();
    await peer.context().close();
  }
}

async function verifyDiagnostics(page, context) {
  await page.getByText("Queue diagnostics", { exact: true }).click();
  const record = page.getByRole("checkbox", { name: "Record diagnostics" });
  const preview = page.getByRole("textbox", { name: "Diagnostic preview" });
  const download = page.getByRole("button", { name: "Download diagnostics" });
  assert.equal(await preview.inputValue(), "");
  assert(await download.isDisabled());

  await record.check();
  await context.setOffline(true);
  await page.getByText("Offline. Queue actions are paused.", { exact: true }).waitFor();
  await context.setOffline(false);
  await page.waitForFunction(() => {
    const value = document.querySelector("[data-diagnostics-preview]").value;
    return value && JSON.parse(value).events.at(-1) === "current";
  });

  // User-controlled DOM values must never become part of the export.
  await preview.evaluate((field) => {
    field.value = "synthetic-person@example.invalid";
  });
  page.once("dialog", (dialog) => dialog.accept());
  const requested = page.waitForEvent("download");
  await download.click();
  const file = await requested;
  let json = "";
  for await (const chunk of await file.createReadStream()) json += chunk;
  assert.equal(file.suggestedFilename(), "shift-manager-queue-diagnostics.json");
  const report = JSON.parse(json);
  assert.deepEqual(Object.keys(report), ["version", "events"]);
  assert.deepEqual(report.events, ["current", "offline", "refreshing", "current"]);

  await page.evaluate(() => {
    Object.defineProperty(document, "hidden", { configurable: true, value: true });
    document.dispatchEvent(new Event("visibilitychange"));
    Reflect.deleteProperty(document, "hidden");
  });
  assert(!(await record.isChecked()));
  assert.equal(await preview.inputValue(), "");
  assert(await download.isDisabled());

  // A diagnostic serializer failure must leave queue reconnect and writes usable.
  await record.check();
  await page.evaluate(() => {
    const stringify = JSON.stringify;
    JSON.stringify = (value, ...args) => {
      if (value?.version && Array.isArray(value.events))
        throw new Error("Synthetic recorder error");
      return stringify(value, ...args);
    };
  });
  const add = page.getByRole("button", { name: "Create ticket" });
  await context.setOffline(true);
  await page.waitForFunction(() => document.querySelector("[data-connection]").hidden === false);
  assert(await add.isDisabled());
  await context.setOffline(false);
  await page.getByText("Connection restored. Queue is up to date.", { exact: true }).waitFor();
  assert(await add.isEnabled());
}

async function verifyVisitDraft(browser, page, context, queueUrl) {
  await createTicket(page);
  await page.getByRole("button", { name: "Call next" }).click();
  const finishAction = page.getByRole("button", { name: "Finish", exact: true });
  const actionBar = page.locator(".visit-action-bar");
  const navigation = page.locator(".agent-frame .sidebar nav");
  for (const [width, height] of [
    [320, 568],
    [360, 800],
    [390, 844],
    [768, 1024],
    [1024, 768],
    [1440, 900],
  ]) {
    smokeStage = `B03 form actions at ${width}x${height}`;
    await page.setViewportSize({ width, height });
    const bounds = await finishAction.boundingBox();
    if (!bounds || bounds.x < 0 || bounds.y < 0) {
      smokeStage += `: Finish bounds ${JSON.stringify(bounds)}`;
    }
    assert(bounds && bounds.x >= 0 && bounds.y >= 0);
    if (bounds.x + bounds.width > width || bounds.y + bounds.height > height) {
      smokeStage += `: Finish outside viewport ${JSON.stringify(bounds)}`;
    }
    assert(bounds.x + bounds.width <= width && bounds.y + bounds.height <= height);
    const scrollWidth = await page.evaluate(() => document.documentElement.scrollWidth);
    if (scrollWidth > width) smokeStage += `: horizontal overflow ${scrollWidth}px`;
    assert(scrollWidth <= width);
    const navBounds = await navigation.boundingBox();
    if (navBounds && width < 992) {
      const barBounds = await actionBar.boundingBox();
      if (!barBounds || barBounds.y + barBounds.height > navBounds.y) {
        smokeStage += `: action/nav overlap ${JSON.stringify({ barBounds, navBounds })}`;
      }
      assert(barBounds && barBounds.y + barBounds.height <= navBounds.y);
    }
  }
  smokeStage = "B03 action bar with mobile keyboard viewport";
  await page.setViewportSize({ width: 390, height: 390 });
  await page.getByLabel("Notes").focus();
  await page.waitForFunction(() =>
    document.querySelector(".agent-frame").hasAttribute("data-visit-focused"),
  );
  // The breakpoint listener and ResizeObserver can run after focus. Measure the
  // geometry together after rendering, without waiting for any assertion to pass.
  const layout = await page.evaluate(async () => {
    await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));
    const nav = document.querySelector(".agent-frame .sidebar nav");
    const bar = document.querySelector(".visit-action-bar");
    const bounds = bar.getBoundingClientRect();
    return {
      navigation: getComputedStyle(nav).visibility,
      bottom: getComputedStyle(bar).bottom,
      padding: getComputedStyle(document.documentElement).scrollPaddingBlockEnd,
      height: bounds.height,
      edge: bounds.bottom,
    };
  });
  smokeStage += " · navigation";
  assert.equal(layout.navigation, "hidden");
  smokeStage = "B03 mobile keyboard viewport · bar position";
  assert.equal(layout.bottom, "0px");
  smokeStage = "B03 mobile keyboard viewport · scroll padding";
  assert.equal(layout.padding, `${Math.ceil(layout.height) + 6}px`);
  smokeStage = "B03 mobile keyboard viewport · bottom edge";
  assert(layout.edge <= 390);

  await page.setViewportSize({ width: 390, height: 844 });
  const date = page.getByLabel("Next contact date");
  const todayShortcut = page.getByRole("button", { name: "Today", exact: true });
  await todayShortcut.focus();
  await todayShortcut.press("Enter");
  await verifyDateShortcutSpacing(page, date);
  const selectedDate = await date.inputValue();
  assert.match(selectedDate, /^\d{4}-\d{2}-\d{2}$/);
  const closeUrl = page.url();
  const leaving = page.waitForEvent("dialog").then(async (dialog) => {
    assert.equal(dialog.type(), "beforeunload");
    await dialog.dismiss();
  });
  const click = page.getByRole("link", { name: "Back to queue" }).click();
  await Promise.all([leaving, click]);
  assert.equal(page.url(), closeUrl);
  assert.equal(await date.inputValue(), selectedDate);
  const notes = page.getByLabel("Notes");
  const draft = "Fictional active visit draft";
  await notes.fill(draft);
  smokeStage = "B07 edit in place offline and reconnect without losing the draft";
  await context.setOffline(true);
  await page.waitForFunction(() => !navigator.onLine);
  await notes.fill(`${draft} edited offline`);
  assert.equal(page.url(), closeUrl);
  await context.setOffline(false);
  await page.waitForFunction(() => navigator.onLine);
  assert.equal(await notes.inputValue(), `${draft} edited offline`);
  console.log("B07 retained the correcting draft during offline editing and reconnect.");

  await page.getByLabel("Follow-up pending").check();
  const phone = page.locator("#id_phone");
  const phoneCount = await phone.count();
  if (phoneCount !== 1) {
    smokeStage = `B03 phone field count ${phoneCount}; labels ${JSON.stringify(await page.locator(".visit-fields label").allTextContents())}`;
  }
  assert.equal(phoneCount, 1);
  if (!(await phone.isVisible())) smokeStage = "B03 phone field is not visible";
  assert(await phone.isVisible());
  const invalidNote = "Confirm the synthetic delivery date.";
  smokeStage = "B03 bring phone into view above fixed actions";
  await phone.evaluate((field) => field.scrollIntoView({ block: "center" }));
  smokeStage = "B03 enter synthetic invalid phone";
  await phone.fill("synthetic-invalid-phone");
  smokeStage = "B03 enter follow-up note";
  await notes.fill(invalidNote);
  smokeStage = "B07 prevent editing while the Finish response is held";
  const validationNetwork = await context.newCDPSession(page);
  await validationNetwork.send("Fetch.enable", {
    patterns: [{ urlPattern: closeUrl, requestStage: "Response" }],
  });
  const heldValidation = new Promise((resolve) =>
    validationNetwork.once("Fetch.requestPaused", resolve),
  );
  const invalidSubmission = page.waitForResponse(
    (response) => response.url() === closeUrl && response.request().method() === "POST",
  );
  let editedWhilePending;
  try {
    const [paused] = await Promise.all([heldValidation, phone.press("Enter")]);
    assert.equal(paused.request.method, "POST");
    assert.equal(paused.responseStatusCode, 400);
    await notes.evaluate((field) => field.focus());
    await page.keyboard.insertText(" synthetic late edit");
    await page.getByRole("status").filter({ hasText: "Processing visit. Please wait." }).waitFor();
    assert(await notes.isDisabled());
    assert(await finishAction.isDisabled());
    assert(await page.locator('.visit-action-bar button[value="transfer"]').isDisabled());
    assert(await page.locator(".visit-transfer-toggle").isDisabled());
    editedWhilePending = (await notes.inputValue()) !== invalidNote;
    console.log(
      `B07 held Finish response: late editing ${editedWhilePending ? "possible" : "blocked"}.`,
    );
    await validationNetwork.send("Fetch.continueResponse", { requestId: paused.requestId });
  } finally {
    await validationNetwork.detach();
  }
  const invalidResponse = await invalidSubmission;
  assert.equal(editedWhilePending, false, "A pending Finish must suppress late edits.");
  if (invalidResponse.status() !== 400) {
    smokeStage = `B03 invalid follow-up response status ${invalidResponse.status()}`;
  }
  assert.equal(invalidResponse.status(), 400);
  if ((await phone.inputValue()) !== "synthetic-invalid-phone") {
    smokeStage = "B03 invalid follow-up did not retain the phone field";
  }
  assert.equal(await phone.inputValue(), "synthetic-invalid-phone");
  if ((await notes.inputValue()) !== invalidNote) {
    smokeStage = "B03 invalid follow-up did not retain Notes";
  }
  assert.equal(await notes.inputValue(), invalidNote);
  await page.waitForFunction(() => document.activeElement?.id === "id_phone");
  assert(await phone.evaluate((field) => field.getAttribute("aria-invalid") === "true"));
  assert(await notes.isEnabled());
  assert(await finishAction.isEnabled());

  const other = await context.newPage();
  let peer;
  try {
    smokeStage = "B03 two-tab draft protection";
    peer = await browser.newPage({ serviceWorkers: "block" });
    await signIn(peer, new URL(queueUrl).origin, {
      username: required("SHIFT_SMOKE_PEER_USERNAME"),
      password: required("SHIFT_SMOKE_PEER_PASSWORD"),
      seed: required("SHIFT_SMOKE_PEER_TOTP_SEED"),
    });
    await peer.goto(queueUrl);
    await other.goto(closeUrl);
    assert.equal(await notes.inputValue(), invalidNote);
    assert.equal(await other.getByLabel("Notes").inputValue(), "");
    await page.getByLabel("Next contact date").fill("");
    await page.getByLabel("Follow-up pending").uncheck();
    await phone.fill("");
    const recoveredDraft = "Synthetic pre-receipt draft";
    await notes.fill(recoveredDraft);
    const ticket = (await page.locator(".active-turn").textContent()).trim();
    const historyUrl = new URL("visits/", queueUrl).href;
    const history = await context.newPage();
    const historyChallenge = await history.goto(historyUrl);
    await verifyReportAccess(history, queueUrl, historyChallenge);
    await history.goto(historyUrl);
    const completed = history.getByRole("link", { name: ticket, exact: true });
    assert.equal(await completed.count(), 0);

    smokeStage = "B07 pre-receipt interruption and double Finish";
    let posts = 0;
    let disconnected = true;
    const abortFirst = async (route) => {
      if (route.request().method() === "HEAD") {
        if (disconnected) await route.abort("internetdisconnected");
        else {
          assert(await notes.isDisabled());
          assert(await finishAction.isDisabled());
          await notes.evaluate((field) => field.focus());
          await page.keyboard.insertText(" synthetic late edit");
          assert.equal(await notes.inputValue(), recoveredDraft);
          await route.fallback();
        }
        return;
      }
      posts += 1;
      assert.equal(new URLSearchParams(route.request().postData()).get("notes"), recoveredDraft);
      await page.evaluate(() => {
        const form = document.querySelector("[data-visit-form]");
        form.requestSubmit(form.querySelector('[value="finish"]'));
      });
      await route.abort("internetdisconnected");
    };
    await page.route(closeUrl, abortFirst);
    await finishVisit(page, false);
    await page.getByText("The result could not be verified.", { exact: false }).waitFor();
    assert.equal(await notes.inputValue(), recoveredDraft);
    disconnected = false;
    await finishVisit(page, false);
    await page
      .getByText("The visit is still active. Your draft was kept.", { exact: false })
      .waitFor();
    assert.equal(posts, 1);
    assert.equal(page.url(), closeUrl);
    assert.equal(await notes.inputValue(), recoveredDraft);
    assert.equal(
      await page.evaluate(
        (draft) =>
          [localStorage, sessionStorage].some((storage) =>
            Object.values(storage).some((value) => value.includes(draft)),
          ),
        recoveredDraft,
      ),
      false,
    );
    await history.reload();
    assert.equal(await completed.count(), 0);
    assert(await notes.isEnabled());
    assert(await finishAction.isEnabled());
    const warnOnExit = page.waitForEvent("dialog").then(async (dialog) => {
      assert.equal(dialog.type(), "beforeunload");
      await dialog.dismiss();
    });
    await Promise.all([warnOnExit, page.getByRole("link", { name: "Back to queue" }).click()]);
    assert.equal(await notes.inputValue(), recoveredDraft);
    await page.unroute(closeUrl, abortFirst);
    console.log("B07 retained the in-page draft and prevented a second POST before manual retry.");

    const stale = await other
      .locator("[data-visit-form]")
      .evaluate((form) => [...new FormData(form)]);
    smokeStage = "B07 committed Finish with response lost in transit";
    const network = await context.newCDPSession(page);
    try {
      await network.send("Fetch.enable", {
        patterns: [{ urlPattern: closeUrl, requestStage: "Response" }],
      });
      const lostResponse = new Promise((resolve, reject) => {
        network.once("Fetch.requestPaused", async ({ request, requestId, responseStatusCode }) => {
          try {
            assert.equal(request.method, "POST");
            assert.equal(responseStatusCode, 204);
            await network.send("Fetch.failRequest", { requestId, errorReason: "ConnectionReset" });
            resolve();
          } catch (error) {
            reject(error);
          }
        });
      });
      await Promise.all([finishVisit(page, false), lostResponse]);
    } finally {
      await network.detach();
    }
    await page.waitForURL(queueUrl);
    await page.getByText("No active tickets.", { exact: true }).waitFor();
    await history.reload();
    assert.equal(await completed.count(), 1);
    await completed.click();
    await history.getByText(recoveredDraft, { exact: true }).waitFor();
    await history.close();

    const result = await other.evaluate(async (fields) => {
      const response = await fetch(window.location.href, {
        method: "POST",
        body: new URLSearchParams(fields),
      });
      return response.status;
    }, stale);
    assert.equal(result, 409);
    await other.getByLabel("Notes").fill("Synthetic stale draft");
    await finishVisit(other, false);
    await other.getByText("This form is out of date.", { exact: false }).waitFor();
    assert.equal(await other.locator("[data-visit-form]").count(), 0);
    console.log("B07 recovered the committed Finish from the queue and rejected stale replay.");
  } finally {
    await other.close();
  }

  smokeStage = "B03 start transfer visit";
  await createTicket(page);
  await page.getByRole("button", { name: "Call next" }).click();
  const transferDraft = "Fictional details to discard after confirmed transfer";
  await page.getByLabel("Name or business name").fill(transferDraft);
  const email = page.locator("#id_email");
  await email.fill("invalid-email");
  assert(await email.evaluate((field) => field.validity.typeMismatch));
  const toggle = page.locator(".visit-transfer-toggle");
  if (await toggle.isVisible()) await toggle.click();
  await page
    .getByLabel("Transfer to")
    .selectOption({ label: required("SHIFT_SMOKE_PEER_USERNAME") });
  const transfer = page.getByRole("button", { name: "Transfer", exact: true });
  smokeStage = "B03 cancel transfer and retain entered values";
  const cancelled = page.waitForEvent("dialog").then(async (dialog) => {
    assert.equal(dialog.type(), "confirm");
    await dialog.dismiss();
  });
  const transferClick = transfer.click();
  await Promise.all([cancelled, transferClick]);
  assert.equal(await page.getByLabel("Name or business name").inputValue(), transferDraft);
  assert.equal(await email.inputValue(), "invalid-email");
  assert.equal(await transfer.count(), 1);

  smokeStage = "B03 confirm transfer and resume with recipient";
  const accepted = page.waitForEvent("dialog").then(async (dialog) => {
    assert.equal(dialog.type(), "confirm");
    assert.match(dialog.message(), /changes.*discarded/i);
    await dialog.accept();
  });
  const acceptedClick = transfer.click();
  await Promise.all([accepted, acceptedClick]);
  await page.waitForURL(queueUrl);
  await peer.goto(queueUrl);
  await peer.getByRole("link", { name: /Resume ticket/ }).click();
  assert.equal(await peer.getByLabel("Name or business name").inputValue(), "");
  assert.equal(await peer.locator("#id_email").inputValue(), "");
  await finishVisit(peer);
  await peer.close();

  smokeStage = "B07 session lost during uncertain Finish";
  await createTicket(page);
  await page.getByRole("button", { name: "Call next" }).click();
  const expiredVisit = page.url();
  await page.getByLabel("Notes").fill("Synthetic expired session draft");
  await page.route(expiredVisit, async (route) => {
    if (route.request().method() !== "POST") {
      await route.fallback();
      return;
    }
    await context.clearCookies({ name: "sessionid" });
    await route.abort("internetdisconnected");
  });
  await finishVisit(page, false);
  await page.waitForURL((url) => url.pathname === "/sign-in/");
  assert.equal(await page.locator("[data-visit-form]").count(), 0);
  await page.unroute(expiredVisit);
  await signIn(page, new URL(queueUrl).origin, {
    username: required("SHIFT_SMOKE_USERNAME"),
    password: required("SHIFT_SMOKE_PASSWORD"),
    seed: required("SHIFT_SMOKE_TOTP_SEED"),
  });
  await page.goto(queueUrl);
  await page.getByRole("link", { name: /^Resume ticket / }).click();
  assert.equal(page.url(), expiredVisit);
  assert.equal(await page.getByLabel("Notes").inputValue(), "");
  await finishVisit(page);
  console.log("B07 discarded the draft after session loss and kept the active visit recoverable.");
}

async function verifyIndependentTask(page, queueUrl) {
  smokeStage = "C06 read store date";
  const navigation = page.getByRole("navigation", { name: "Main navigation" });
  await navigation.getByRole("link", { name: "Agenda", exact: true }).click();
  const day = await page.locator("#agenda-day-input").inputValue();
  await navigation.getByRole("link", { name: "Pending follow-ups" }).click();
  smokeStage = "C06 open task form from pending list";
  await page.getByRole("link", { name: "New task" }).click();
  smokeStage = "C06 fill independent contact";
  await page.locator("#id_phone").fill("+12025550123");
  const notes = page.getByLabel("Notes");
  await notes.fill("x".repeat(501));
  assert(await notes.evaluate((field) => field.validity.customError));
  await notes.fill("Synthetic independent action");
  assert(await notes.evaluate((field) => field.validity.valid));
  assert.match(await notes.getAttribute("aria-describedby"), /id_notes-counter/);
  const viewport = page.viewportSize();
  for (const width of [320, 390, 1440]) {
    await page.setViewportSize({ width, height: 844 });
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  }
  await page.setViewportSize(viewport);
  smokeStage = "C06 submit independent contact";
  await page.getByRole("button", { name: "Create task" }).click();
  const task = page.getByRole("link", { name: /^Task \d+/ });
  smokeStage = "C06 open the undated task";
  await task.click();
  smokeStage = "C06 schedule a local date and time";
  await page.locator("#id_next_contact").fill(day);
  await page.locator("#id_contact_time").fill("12:45");
  smokeStage = "C06 save the new date";
  await page.getByRole("button", { name: "Save contact date" }).click();
  await navigation.getByRole("link", { name: "Agenda", exact: true }).click();
  smokeStage = "C06 open the scheduled task";
  await task.click();
  smokeStage = "C06 check the saved action";
  await page.getByText("Synthetic independent action", { exact: true }).waitFor();
  smokeStage = "C06 resolve from the selected day";
  await page.getByRole("button", { name: "Mark follow-up resolved" }).click();
  await page.waitForURL((url) => url.searchParams.get("day") === day);
  await page.getByText("Pending this day: 0", { exact: true }).waitFor();
  assert.equal(await task.count(), 0);
  assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  await page.goto(queueUrl);
}

async function verifyFollowUpNavigation(page, queueUrl) {
  const navigation = page.getByRole("navigation", { name: "Main navigation" });
  smokeStage = "B04 create and finish an undated follow-up";
  await createTicket(page);
  await page.getByRole("button", { name: "Call next" }).click();
  await page.locator("#id_phone").fill("+12025550123");
  await page.getByLabel("Notes").fill("Fictional B04 follow-up");
  await page.getByLabel("Follow-up pending").check();
  await finishVisit(page);
  await page.waitForURL(queueUrl);
  smokeStage = "B04 pending count and unscheduled filter";
  const reminder = page.getByRole("link", { name: "Follow-ups pending: 1", exact: true });
  await reminder.waitFor();
  await navigation.getByRole("link", { name: "Pending follow-ups" }).click();
  await page.getByRole("heading", { name: "Pending follow-ups · 1" }).waitFor();
  const periods = page.locator(".period-selector");
  await periods.locator("summary").focus();
  await page.keyboard.press("Enter");
  await periods.getByRole("link", { name: "Unscheduled follow-ups" }).click();
  assert.match(await periods.locator("summary").innerText(), /Unscheduled follow-ups/);
  await periods.locator("summary").click();
  assert.equal(await periods.locator('[aria-current="page"]').count(), 1);
  await periods.locator("summary").click();
  const ticket = page.getByRole("link", { name: /^Ticket \d+$/ });
  const retained = page.url();
  smokeStage = "B04 reschedule and preserve pending filter";
  await ticket.click();
  assert.match(
    await page
      .locator("main")
      .getByRole("link", { name: "Pending follow-ups" })
      .getAttribute("href"),
    /period=unscheduled&page=1$/,
  );
  await page
    .getByRole("group", { name: "Contact date shortcuts" })
    .getByRole("button", { name: "Today" })
    .click();
  await page.getByRole("button", { name: "Save contact date" }).click();
  await page.waitForURL(`${retained}&page=1`);

  smokeStage = "B04 resolve from the selected agenda day";
  await navigation.getByRole("link", { name: "Agenda", exact: true }).click();
  assert.equal(await page.title(), "My follow-up agenda · Shift Manager");
  const viewport = page.viewportSize();
  const weeks = page.getByRole("navigation", { name: "Week navigation" });
  for (const name of ["Previous week", "Today", "Next week"]) {
    const link = weeks.getByRole("link", { name, exact: true });
    const bounds = await link.boundingBox();
    assert(bounds && bounds.height >= 44 && bounds.width >= 44);
    await link.focus();
    assert(await link.evaluate((item) => item === document.activeElement));
  }
  const days = page.getByRole("navigation", { name: "Days of the week" }).getByRole("link");
  assert.equal(await days.count(), 7);
  for (const width of [320, 390, 1440]) {
    await page.setViewportSize({ width, height: 844 });
    const first = await days.first().boundingBox();
    const last = await days.last().boundingBox();
    assert.equal(first.y === last.y, width !== 320);
    for (const day of await days.all()) {
      const bounds = await day.boundingBox();
      assert(bounds && bounds.width >= 44 && bounds.height >= 44);
    }
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  }
  await page.setViewportSize(viewport);
  assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  smokeStage = "C04 search the personal agenda by note without exposing the term in the URL";
  await page.locator("#visit-search input[name=customer]").fill("Fictional B04");
  await page.getByRole("button", { name: "Search visits" }).click();
  await page.getByRole("link", { name: "Clear search" }).waitFor();
  assert(!page.url().includes("Fictional"));
  await ticket.waitFor();
  const search = page.locator("#visit-search input[name=customer]");
  const date = page.locator("#agenda-day-input");
  const selectedDay = await date.inputValue();
  const verifyFilter = async () => {
    assert.equal(await search.inputValue(), "Fictional B04");
    assert(!page.url().includes("Fictional"));
  };
  smokeStage = "C04 retain the search on week, day and pending navigation";
  await weeks.getByRole("button", { name: "Next week" }).click();
  await verifyFilter();
  assert.notEqual(await date.inputValue(), selectedDay);
  await page.locator(".agenda-days button").first().click();
  await verifyFilter();
  const otherDay = await date.inputValue();
  await date.fill(selectedDay);
  await page.getByRole("button", { name: "Search visits" }).click();
  await ticket.waitFor();
  assert.equal(await date.inputValue(), selectedDay);
  await verifyFilter();
  await date.fill(otherDay);
  await page.locator(".agenda-date button").click();
  await page.getByText("No follow-ups scheduled for this day.").waitFor();
  assert.equal(await date.inputValue(), otherDay);
  await verifyFilter();
  await date.fill(selectedDay);
  await page.locator(".agenda-date button").click();
  await ticket.waitFor();
  await verifyFilter();
  await periods.locator("summary").click();
  await periods.getByRole("button", { name: "Due today" }).click();
  await verifyFilter();
  assert.match(page.url(), /pending=1&period=today$/);
  await ticket.waitFor();
  await navigation.getByRole("link", { name: "Agenda", exact: true }).click();
  await ticket.click();
  await page.getByRole("button", { name: "Mark follow-up resolved" }).click();
  await page.getByText("No follow-ups scheduled for this day.").waitFor();
  assert.match(page.url(), /day=\d{4}-\d{2}-\d{2}&page=1$/);

  smokeStage = "B04 Reports to History with personal export";
  const reportsUrl = new URL("reports/", queueUrl);
  const challenge = page.waitForResponse(
    (response) => response.url() === reportsUrl.href && response.request().method() === "GET",
  );
  await navigation.getByRole("link", { name: "Reports" }).click();
  await verifyReportAccess(page, queueUrl, await challenge);
  smokeStage = "C03: populated daily totals and responsive filters";
  const reportStart = page.locator("main input[name=day]");
  const reportEnd = page.locator("main input[name=end_day]");
  await reportStart.waitFor({ timeout: 5000 });
  const today = await reportStart.inputValue();
  assert.match(today, /^\d{4}-\d{2}-\d{2}$/);
  const previous = new Date(Date.parse(today) - 86400000).toISOString().slice(0, 10);
  await reportStart.fill(previous);
  await reportEnd.fill(today);
  smokeStage = "C03: submit the two-day filter";
  const [submitted] = await Promise.all([
    page.waitForResponse(
      (response) =>
        response.url().startsWith(`${reportsUrl.href}?`) &&
        response.request().isNavigationRequest(),
    ),
    page.getByRole("button", { name: "View report" }).click(),
  ]);
  smokeStage = `C03: daily rows after status ${submitted.status()}`;
  assert.equal(submitted.status(), 200);
  const daily = page.locator("main table tbody tr");
  await daily.first().waitFor({ timeout: 5000 });
  assert.equal(await daily.count(), 2);
  assert.equal(await reportStart.inputValue(), previous);
  assert.equal(await reportEnd.inputValue(), today);
  assert(Number(await daily.last().locator("td").first().innerText()) > 0);
  const originalViewport = page.viewportSize();
  for (const width of [320, 390, 768, 1440]) {
    smokeStage = `C03: responsive daily rows at ${width}px`;
    await page.setViewportSize({ width, height: 844 });
    const dimensions = await page.evaluate(() => ({
      page: document.documentElement.scrollWidth,
      table: document.querySelector("main table").getBoundingClientRect().right,
    }));
    assert(
      dimensions.page <= width && dimensions.table <= width,
      JSON.stringify({ width, dimensions }),
    );
  }
  await page.setViewportSize(originalViewport);
  await page.getByRole("link", { name: "History" }).click();
  await page.getByRole("heading", { name: "Export my closed visits" }).waitFor();
  await page.goto(queueUrl);
}

async function verifyDateShortcutSpacing(page, field) {
  const originalViewport = page.viewportSize();
  try {
    for (const viewport of [
      { width: 390, height: 844 },
      { width: 1440, height: 900 },
    ]) {
      await page.setViewportSize(viewport);
      const geometry = await field.evaluate((input) => {
        const row = input.closest("form").querySelector("[data-contact-date-choices]");
        const style = getComputedStyle(input);
        return {
          focused: input === document.activeElement,
          gap: row.getBoundingClientRect().top - input.getBoundingClientRect().bottom,
          outline: parseFloat(style.outlineWidth) + parseFloat(style.outlineOffset),
          visible: style.outlineStyle !== "none" && parseFloat(style.outlineWidth) > 0,
        };
      });
      assert(geometry.focused && geometry.visible, "Date input must retain visible focus");
      assert(
        geometry.gap > geometry.outline,
        `Date shortcuts overlap input focus at ${viewport.width}px`,
      );
    }
  } finally {
    await page.setViewportSize(originalViewport);
  }
  console.log("Date shortcut spacing verified at 390px and 1440px with visible input focus.");
}

async function verifyContactDate(page, queueUrl) {
  await createTicket(page);
  await page.getByRole("button", { name: "Call next" }).click();
  await page.locator("[data-visit-form]").waitFor();
  const shortcuts = page.getByRole("group", { name: "Contact date shortcuts" });
  assert.equal(await shortcuts.getAttribute("data-contact-date-choices"), "America/Los_Angeles");
  const field = page.getByLabel("Next contact date");
  await page.clock.setFixedTime(new Date("2028-03-01T07:59:00Z"));
  const today = shortcuts.getByRole("button", { name: "Today" });
  await today.focus();
  await today.press("Enter");
  assert.equal(await field.inputValue(), "2028-02-29");
  assert(await field.evaluate((input) => input === document.activeElement));
  await verifyDateShortcutSpacing(page, field);
  await page.clock.setFixedTime(new Date("2028-03-01T08:01:00Z"));
  assert.equal(await field.inputValue(), "2028-02-29");
  await today.click();
  assert.equal(await field.inputValue(), "2028-03-01");
  await shortcuts.getByRole("button", { name: "In 15 days" }).click();
  assert.equal(await field.inputValue(), "2028-03-16");
  assert(await page.getByLabel("Follow-up pending").isChecked());
  await page.clock.setFixedTime(new Date());
  await page.getByLabel("Phone", { exact: true }).fill("+12025550123");
  await page.getByLabel("Notes", { exact: true }).fill("Fictional follow-up");
  await finishVisit(page);
  await page.waitForURL(queueUrl);
}

let smokeStage = "configuration";
const lastTotpStep = new Map();

async function smoke() {
  const url = new URL(required("SHIFT_SMOKE_URL"));
  assert.equal(url.protocol, "https:", "Use the approved HTTPS test origin.");
  const rounds = Number(process.env.SHIFT_SMOKE_LOAD_ROUNDS || 0);
  const stores = Number(process.env.SHIFT_SMOKE_LOAD_STORES || 2);
  assert(Number.isInteger(rounds) && rounds >= 0 && rounds <= 25, "Invalid synthetic load rounds.");
  assert(
    Number.isInteger(stores) && stores >= 1 && stores <= 34,
    "Invalid synthetic location count.",
  );
  smokeStage = "Chromium launch";
  const browser = await chromium.launch({
    chromiumSandbox: process.env.SHIFT_SMOKE_CHROMIUM_SANDBOX === "1",
  });
  try {
    if (process.argv.includes("--reject-untrusted")) {
      smokeStage = "untrusted certificate rejection";
      const page = await browser.newPage();
      await assert.rejects(() => page.goto(url.origin), /net::ERR_CERT_AUTHORITY_INVALID/);
      console.log("Chromium rejected the untrusted synthetic HTTPS certificate.");
      return;
    }
    if (rounds) {
      await measureStores(browser, url.origin, rounds, stores);
      return;
    }
    if (process.env.SHIFT_SMOKE_QUEUE_REGRESSION === "u01") {
      await verifyU01Evidence(browser, url.origin);
      return;
    }
    if (process.env.SHIFT_SMOKE_QUEUE_REGRESSION === "admin") {
      await verifyAdminAcceptance(browser, url.origin);
      return;
    }
    const username = required("SHIFT_SMOKE_USERNAME");
    const password = required("SHIFT_SMOKE_PASSWORD");
    const seed = required("SHIFT_SMOKE_TOTP_SEED");
    const location = required("SHIFT_SMOKE_LOCATION");
    const regression = process.env.SHIFT_SMOKE_QUEUE_REGRESSION || "";
    assert(
      [
        "",
        "focus",
        "csrf",
        "lifecycle",
        "transfer",
        "diagnostics",
        "contact-date",
        "draft",
      ].includes(regression),
      "Invalid queue regression mode.",
    );
    const context = await browser.newContext({ viewport: { width: 360, height: 800 } });
    const page = await context.newPage();
    smokeStage = "password and TOTP";
    await signIn(page, url.origin, { username, password, seed });
    smokeStage = "store selection";
    if (new URL(page.url()).pathname === "/") {
      await page.getByRole("link", { name: "Open the queue", exact: true }).click();
      const locations = page.locator(".location-list .store-card");
      await locations.filter({ has: page.getByText(location, { exact: true }) }).click();
    }
    assert.equal((await page.locator(".active-store-name").textContent()).trim(), location);
    const queueUrl = page.url();
    smokeStage = "empty queue and navigation refresh";
    await page.getByText("No active tickets.", { exact: true }).waitFor();
    await verifyNavigationRefresh(page, queueUrl);
    if (regression === "focus") await verifyAbout(page);
    smokeStage = "palette preferences";
    await verifyPalettePreferences(page);
    if (regression === "focus") {
      smokeStage = "B05 queue appearance matrix";
      await verifyVisualMatrix(page);
      await verifyUnavailableAppearanceStorage(page, queueUrl);
      await verifyAdministrativeSurfaces(browser, queueUrl);
    }
    smokeStage = "short menu reachability";
    await page.setViewportSize({ width: 667, height: 375 });
    const shortMenu = page.locator(".user-menu");
    await shortMenu.locator("summary").click();
    // Trial clicks verify pointer reachability without signing out mid-test.
    await shortMenu.getByRole("button", { name: "Sign out" }).click({ trial: true });
    await shortMenu.locator("summary").click();
    smokeStage = "queue navigation: visible destinations";
    const navigation = page.getByRole("navigation", { name: "Main navigation" });
    for (const name of ["Agenda", "Pending follow-ups"]) {
      assert.equal(
        await navigation.getByRole("link", { name, exact: true }).count(),
        1,
        `The synthetic browser fixture must expose ${name}; check its follow-up field policy`,
      );
    }
    for (const [width, height] of [
      [320, 568],
      [360, 800],
      [390, 844],
      [768, 1024],
      [1024, 768],
      [1440, 900],
    ]) {
      smokeStage = `queue navigation: ${width} × ${height}`;
      await page.setViewportSize({ width, height });
      const links = navigation.getByRole("link");
      assert.equal(await links.count(), 4);
      assert.equal(await navigation.locator('[aria-current="page"]').count(), 1);
      assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
      for (const link of await links.all()) {
        const bounds = await link.boundingBox();
        assert(bounds && bounds.height >= 44 && bounds.x >= 0);
        assert(bounds.x + bounds.width <= width);
      }
    }
    smokeStage = "queue navigation: collapse and restore";
    const sidebarToggle = page.getByRole("button", { name: "Toggle navigation" });
    await sidebarToggle.focus();
    await page.keyboard.press("Enter");
    assert.equal(await sidebarToggle.getAttribute("aria-expanded"), "false");
    assert.equal(await navigation.getByRole("link", { name: "Queue", exact: true }).count(), 1);
    await page.reload();
    assert.equal(await sidebarToggle.getAttribute("aria-expanded"), "false");
    await sidebarToggle.click();
    await page.setViewportSize({ width: 360, height: 800 });
    smokeStage = "queue navigation: 200% text";
    await page.setViewportSize({ width: 320, height: 568 });
    await page.evaluate(() => {
      document.documentElement.style.fontSize = "200%";
    });
    await page.waitForFunction(() => {
      const frame = document.querySelector(".agent-frame");
      const nav = frame.querySelector(".sidebar nav");
      const requiredSpace =
        nav.getBoundingClientRect().height +
        parseFloat(getComputedStyle(document.documentElement).fontSize);
      return (
        parseFloat(getComputedStyle(frame).paddingBlockEnd) >= requiredSpace &&
        parseFloat(getComputedStyle(document.documentElement).scrollPaddingBlockEnd) >=
          requiredSpace
      );
    });
    const mobileNavigation = await page.evaluate(() => {
      const frame = document.querySelector(".agent-frame");
      const nav = frame.querySelector(".sidebar nav");
      return {
        reserved: parseFloat(getComputedStyle(frame).paddingBlockEnd),
        navigation: nav.getBoundingClientRect().height,
        textSize: parseFloat(getComputedStyle(document.documentElement).fontSize),
        scrollPadding: parseFloat(getComputedStyle(document.documentElement).scrollPaddingBlockEnd),
        links: Array.from(nav.querySelectorAll("a"), (link) => {
          const bounds = link.getBoundingClientRect();
          return { height: bounds.height, left: bounds.left, right: bounds.right };
        }),
        scrollWidth: document.documentElement.scrollWidth,
      };
    });
    assert(mobileNavigation.reserved >= mobileNavigation.navigation + mobileNavigation.textSize);
    assert(
      mobileNavigation.scrollPadding >= mobileNavigation.navigation + mobileNavigation.textSize,
    );
    assert.equal(mobileNavigation.links.length, 4);
    assert(mobileNavigation.links.every((link) => link.height >= 44 && link.left >= 0));
    assert(mobileNavigation.links.at(-1).right <= 320);
    assert.equal(mobileNavigation.scrollWidth, 320);
    await page.evaluate(() => {
      document.documentElement.style.removeProperty("font-size");
    });
    await page.setViewportSize({ width: 360, height: 800 });

    smokeStage = "ticket lifecycle";
    const createButton = page.getByRole("button", { name: "Create ticket" });
    const createBounds = await createButton.boundingBox();
    assert(
      createBounds && createBounds.y >= 0 && createBounds.y + createBounds.height <= 800,
      "Create ticket must fit inside the initial 360 × 800 mobile viewport",
    );
    smokeStage = "ticket creation";
    await createTicket(page);
    assert.equal(await page.getByLabel("Category", { exact: true }).inputValue(), "");
    smokeStage = "waiting ticket";
    await page.getByText("Waiting", { exact: true }).waitFor();
    smokeStage = "FIFO claim and return";
    await page.getByRole("button", { name: "Call next" }).click();
    await returnToQueueAfterClaim(page);
    smokeStage = "active ticket and finish";
    await page.locator(".my-service").getByText("In service", { exact: true }).waitFor();
    await resumeAndFinish(page);
    await page.getByText("No active tickets.", { exact: true }).waitFor();
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));

    smokeStage = "PWA and offline recovery";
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

    smokeStage = regression || "logout";
    if (regression === "focus") {
      smokeStage = "B02 queue priority, responsive layout and ordinary polling";
      await verifyQueuePriority(page, queueUrl);
      smokeStage = "B02 queue form after same-user reauthentication";
      await verifySameUserReauthentication(page, queueUrl, { username, password, seed });
      smokeStage = "absence, recovery and manual selection";
      await verifyQueueLifecycle(page, queueUrl);
      smokeStage = "B03 draft protection and transfer from the active visit form";
      await verifyVisitDraft(browser, page, context, queueUrl);
      smokeStage = "B04 agenda, pending return and personal history";
      await verifyFollowUpNavigation(page, queueUrl);
      await verifyIndependentTask(page, queueUrl);
      smokeStage = "focus and permission invalidation";
      await verifyFocusedQueue(browser, page, queueUrl, username);
    }
    if (regression === "lifecycle") await verifyQueueLifecycle(page, queueUrl);
    if (regression === "transfer") await verifyTransfer(browser, page, queueUrl);
    if (regression === "diagnostics") await verifyDiagnostics(page, context);
    if (regression === "contact-date") await verifyContactDate(page, queueUrl);
    if (regression === "draft") await verifyVisitDraft(browser, page, context, queueUrl);
    if (regression === "csrf") {
      await verifySameUserReauthentication(page, queueUrl, {
        username,
        password,
        recovery: required("SHIFT_SMOKE_REAUTH_RECOVERY"),
      });
    }
    smokeStage = "landscape logout and cache";
    await page.goto(queueUrl);
    smokeStage = "short menu reachability";
    await page.setViewportSize({ width: 667, height: 375 });
    await signOut(page);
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
    const manifestResponse = await page.request.get(
      new URL("/manifest.webmanifest", url.origin).href,
    );
    assert.ok(manifestResponse.ok());
    const manifest = await manifestResponse.json();
    assert.equal(manifest.icons.length, 2);
    assert.match(manifest.icons[0].src, /^\/assets\/[0-9a-f]{64}\/icon-192\.png$/);
    const assetBase = manifest.icons[0].src.replace("/icon-192.png", "");
    assert.equal(manifest.icons[1].src, `${assetBase}/icon-512.png`);
    assert.deepEqual(
      cachedUrls,
      ["icon-192.png", "icon-512.png", "licenses.txt", "shell.css", "shell.js"].map(
        (name) => new URL(`${assetBase}/${name}`, url.origin).href,
      ),
    );
    await context.setOffline(true);
    await assertOfflineQueue(page, queueUrl);
    const license = await page.locator('a[rel="license"]').getAttribute("href");
    assert.equal(license, `${assetBase}/licenses.txt`);
    const terms = await page.goto(new URL(license, url.origin).href);
    assert.equal(terms.status(), 200);
    assert.deepEqual(
      await terms.body(),
      Buffer.concat([fs.readFileSync("LICENSE.md"), Buffer.from("\n"), fs.readFileSync("NOTICE")]),
    );
    if (regression) console.log(`Queue regression passed (${regression}).`);
    console.log("Synthetic MFA, queue, authenticated offline recovery and logout smoke passed.");
  } finally {
    await browser.close();
  }
}

smoke().catch(() => {
  // Avoid logging selectors, form input or browser state containing credentials.
  console.error(`Synthetic browser smoke failed at ${smokeStage}.`);
  process.exitCode = 1;
});
