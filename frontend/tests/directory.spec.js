// Full browser interaction with the production components; user data and HTTP stay synthetic.
import { expect, test } from "@playwright/test";

const admin = ["read:users", "write:users", "delete:users"];
const initialRows = [
  { id: 1, name: "Avery Morgan", age: 29, birth_state: "CA" },
  { id: 2, name: "Jordan Lee", age: 34, birth_state: "AZ" },
  { id: 3, name: "Taylor Brooks", age: 26, birth_state: "TX" },
  { id: 4, name: "Casey Rivera", age: 41, birth_state: "NY" },
  { id: 5, name: "Riley Chen", age: 31, birth_state: "WA" },
  { id: 6, name: "Morgan Patel", age: 37, birth_state: "FL" },
];

async function openDirectory(page, permissions = admin) {
  let rows = [...initialRows];
  const writes = [];
  await page.route("**/api/users**", async (route) => {
    const req = route.request();
    const method = req.method();
    expect(req.headers().authorization).toBe(
      "Bearer fixture." + btoa(JSON.stringify({ permissions })) + ".fixture",
    );
    const url = new URL(req.url());
    const id = Number(url.pathname.split("/").pop());
    if (method === "GET") {
      const state = url.searchParams.get("birth_state");
      return route.fulfill({
        json: rows.filter((row) => !state || row.birth_state === state),
      });
    }
    writes.push(method);
    if (method === "DELETE") {
      rows = rows.filter((row) => row.id !== id);
      return route.fulfill({ status: 204 });
    }
    const record = { ...req.postDataJSON(), id: method === "POST" ? 7 : id };
    rows = [...rows.filter((row) => row.id !== record.id), record];
    return route.fulfill({
      status: method === "POST" ? 201 : 200,
      json: record,
    });
  });
  await page.route("**/test-directory", (route) =>
    route.fulfill({
      contentType: "text/html",
      body: `<!doctype html><html lang="en"><meta name="viewport" content="width=device-width, initial-scale=1"><div id="root"></div>
      <script type="module">import { renderFixture } from '/tests/render.jsx';
      renderFixture(${JSON.stringify(permissions)});</script>`,
    }),
  );
  await page.goto("/test-directory");
  return writes;
}

test("create, edit and delete refresh the active filter", async ({ page }) => {
  const writes = await openDirectory(page);
  await page.getByLabel("Filter by birth state").selectOption("CA");
  await expect(page.locator(".summary")).toHaveText(
    "Showing 1 user born in California",
  );
  await page.getByRole("button", { name: "Add user" }).click();
  const modal = page.getByRole("dialog");
  await modal.getByLabel("Full name").fill("Alex Sample");
  await modal.getByLabel("Age").fill("131");
  await modal.getByLabel("Birth state").selectOption("CA");
  await modal.getByText("Create user").click();
  await expect(modal.getByLabel("Age")).toBeFocused();
  expect(writes).toEqual([]);
  await modal.getByLabel("Age").fill("0");
  await modal.getByText("Create user").click();
  await expect(page.locator(".summary")).toContainText(
    "Showing 2 users born in California",
  );
  await page.getByRole("button", { name: "Edit Alex Sample" }).click();
  await modal.getByLabel("Birth state").selectOption("NY");
  await modal.getByText("Save changes").click();
  await expect(page.locator(".summary")).toContainText(
    "Showing 1 user born in California",
  );
  await page.getByRole("button", { name: "Delete Avery Morgan" }).click();
  await expect(modal.getByText("Cancel")).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(
    page.getByRole("button", { name: "Delete Avery Morgan" }),
  ).toBeFocused();
  expect(writes).toEqual(["POST", "PUT"]);
  await page.keyboard.press("Enter");
  await modal.getByRole("button", { name: "Delete user" }).click();
  await expect(page.getByText("No users born in California.")).toBeVisible();
  await expect(page.getByLabel("Filter by birth state")).toBeFocused();
  expect(writes).toEqual(["POST", "PUT", "DELETE"]);
});

test("validation and denied writes preserve the edited form", async ({
  page,
}) => {
  await openDirectory(page);
  await page.getByRole("button", { name: "Edit Avery Morgan" }).click();
  const modal = page.getByRole("dialog");
  await modal.getByLabel("Full name").fill("Edited Name");
  for (const [status, message] of [
    [422, "Name: Invalid name"],
    [403, "permission"],
    [401, "expired"],
  ]) {
    await page.route(
      "**/api/users/1",
      (route) =>
        route.fulfill({
          status,
          json: { detail: [{ loc: ["body", "name"], msg: "Invalid name" }] },
        }),
      { times: 1 },
    );
    await modal.getByRole("button", { name: "Save changes" }).click();
    await expect(modal.getByRole("alert")).toContainText(message);
    await expect(modal.getByLabel("Full name")).toHaveValue("Edited Name");
  }
  await expect(
    modal.getByRole("button", { name: "Sign in again" }),
  ).toBeVisible();
});

test("narrow-screen viewer can filter and log out", async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 740 });
  await openDirectory(page, ["read:users"]);
  await expect(page.getByText("Showing 6 users")).toBeVisible();
  await expect(
    page.getByRole("button", { name: /add user|edit |delete /i }),
  ).toHaveCount(0);
  await page.getByLabel("Filter by birth state").selectOption("TX");
  await expect(page.getByText("Taylor Brooks")).toBeVisible();
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth),
  ).toBeLessThanOrEqual(360);
  await page.getByRole("button", { name: "Log out" }).click();
  await expect(page.getByRole("button", { name: "Sign in" })).toBeVisible();
});

test("missing public configuration fails closed at the real entry point", async ({
  page,
}) => {
  let requests = 0;
  await page.route("**/api/users**", (route) => {
    requests++;
    return route.abort();
  });
  await page.route("**/ui-config.json", (route) =>
    route.fulfill({ status: 404 }),
  );
  await page.goto("/");
  await expect(page.getByRole("alert")).toHaveText(
    "Sign-in configuration is unavailable.",
  );
  await page.getByRole("button", { name: "Try again" }).click();
  await expect(page.getByRole("alert")).toBeVisible();
  expect(requests).toBe(0);
});

test("sign-in starts Auth0 authorization code flow with PKCE", async ({
  page,
}) => {
  await page.route("**/ui-config.json", (route) =>
    route.fulfill({
      json: {
        domain: "tenant.example.invalid",
        clientId: "test-client",
        audience: "https://example.invalid/api",
      },
    }),
  );
  await page.route("https://tenant.example.invalid/authorize?**", (route) =>
    route.fulfill({
      contentType: "text/html",
      body: "<title>Test authorization endpoint</title>",
    }),
  );
  await page.goto("/");
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.waitForURL("https://tenant.example.invalid/authorize?**");
  const params = new URL(page.url()).searchParams;
  expect(params.get("response_type")).toBe("code");
  expect(params.get("code_challenge_method")).toBe("S256");
  expect(params.get("code_challenge")).toBeTruthy();
  expect(params.get("audience")).toBe("https://example.invalid/api");
  expect(params.get("redirect_uri")).toBe("http://127.0.0.1:4195");
});

test("failed reads offer a retry for the selected state", async ({ page }) => {
  await openDirectory(page);
  await page.route(
    "**/api/users?birth_state=WA",
    (route) => route.fulfill({ status: 503 }),
    { times: 1 },
  );
  await page.getByLabel("Filter by birth state").selectOption("WA");
  await expect(page.getByRole("alert")).toContainText(
    "temporarily unavailable",
  );
  await page.getByRole("button", { name: "Refresh directory" }).click();
  await expect(page.getByRole("rowheader")).toHaveText("Riley Chen");
  await expect(page.locator(".summary")).toHaveText(
    "Showing 1 user born in Washington",
  );
});

test("results and toolbar stay on the newest filter during a slow request", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1728, height: 1117 });
  await openDirectory(page);
  await expect(page.locator(".summary")).toHaveText("Showing 6 users");
  const filter = page.getByLabel("Filter by birth state");
  const initialY = (await filter.boundingBox()).y;
  let release;
  const delayed = new Promise((resolve) => {
    release = resolve;
  });
  await page.route("**/api/users?birth_state=CA", async (route) => {
    await delayed;
    await route.fulfill({ json: [initialRows[0]] });
  });
  const requested = page.waitForRequest("**/api/users?birth_state=CA");
  await filter.selectOption("CA");
  await requested;
  await filter.selectOption("TX");
  try {
    await expect(page.getByRole("rowheader")).toHaveText("Taylor Brooks");
  } finally {
    release();
  }
  await page.unrouteAll({ behavior: "wait" });
  await expect(page.getByRole("rowheader")).toHaveText("Taylor Brooks");
  expect((await filter.boundingBox()).y).toBe(initialY);
});

test("birth-state menus fit their fields and scroll through all states", async ({
  page,
}) => {
  for (const viewport of [
    { width: 1280, height: 720 },
    { width: 360, height: 640 },
  ]) {
    await page.setViewportSize(viewport);
    await openDirectory(page);
    const filter = page.getByLabel("Filter by birth state");
    const modal = page.getByRole("dialog");
    for (const mode of ["filter", "Add user", "Edit Avery Morgan"]) {
      if (mode !== "filter")
        await page.getByRole("button", { name: mode, exact: true }).click();
      const field =
        mode === "filter" ? filter : modal.getByLabel("Birth state");
      await field.click();
      await expect(field).toHaveJSProperty("length", 51);
      const bounds = await field.evaluate((select) => {
        const picker = getComputedStyle(select, "::picker(select)");
        return {
          open: select.matches(":open"),
          fieldWidth: select.getBoundingClientRect().width,
          menuWidth: parseFloat(picker.width),
          menuHeight: parseFloat(picker.height),
          optionHeight: select.options[1].getBoundingClientRect().height,
        };
      });
      expect(bounds.open).toBe(true);
      expect(Math.abs(bounds.menuWidth - bounds.fieldWidth)).toBeLessThan(2);
      expect(bounds.menuHeight).toBeGreaterThan(bounds.optionHeight * 2);
      expect(bounds.menuHeight).toBeLessThanOrEqual(
        Math.min(290, viewport.height * 0.4) + 1,
      );
      if (mode === "Add user") {
        await field.getByRole("option", { name: "Wyoming" }).click();
        await expect(field).toHaveValue("WY");
      } else {
        await page.keyboard.press("Escape");
      }
      if (mode !== "filter")
        await modal.getByRole("button", { name: "Cancel" }).click();
    }
  }
});

test("a denied login cleans the callback URL and offers sign-in again", async ({
  page,
}) => {
  let apiCalls = 0;
  await page.route("**/api/users**", (route) => {
    apiCalls++;
    return route.abort();
  });
  await page.route("**/ui-config.json", (route) =>
    route.fulfill({
      json: {
        domain: "tenant.example.invalid",
        clientId: "test-client",
        audience: "https://example.invalid/api",
      },
    }),
  );
  await page.goto("/?error=access_denied&state=synthetic");
  await expect(page.getByRole("alert")).toHaveText(
    "Could not complete sign-in. Try again.",
  );
  await expect(
    page.getByRole("button", { name: "Sign in again" }),
  ).toBeVisible();
  expect(new URL(page.url()).search).toBe("");
  expect(apiCalls).toBe(0);
});

test("an authenticated account without read access can only log out", async ({
  page,
}) => {
  const requestUrls = [];
  page.on("request", (req) => {
    if (req.url().includes("/api/users")) requestUrls.push(req.url());
  });
  await openDirectory(page, []);
  await expect(page.getByRole("alert")).toHaveText(
    "This account cannot view user records.",
  );
  await page.getByRole("button", { name: "Log out" }).click();
  await expect(page.getByRole("button", { name: "Sign in" })).toBeVisible();
  expect(requestUrls).toEqual([]);
});
