// Wire contract tests use only synthetic tokens and a per-test fetch stub.
import assert from "node:assert/strict";
import test from "node:test";
import { createUsersApi, permissionsForDisplay } from "../src/users-api.js";

test("list, create, replace and delete use the existing same-origin contract", async (t) => {
  const calls = [];
  t.mock.method(globalThis, "fetch", async (url, init) => {
    calls.push([url, init]);
    return init.method === "DELETE"
      ? new Response(null, { status: 204 })
      : Response.json([]);
  });
  let count = 0;
  const api = createUsersApi(async () => "fixture-" + ++count);
  const fields = { name: "Test", age: 0, birth_state: "AK" };
  await api.list("");
  await api.list("AK");
  await api.create(fields);
  await api.replace(2, fields);
  assert.equal(await api.remove(2), null);
  assert.deepEqual(
    calls.map(([url, init]) => [url, init.method]),
    [
      ["/api/users", "GET"],
      ["/api/users?birth_state=AK", "GET"],
      ["/api/users", "POST"],
      ["/api/users/2", "PUT"],
      ["/api/users/2", "DELETE"],
    ],
  );
  calls.forEach(([, init], i) => {
    assert.equal(init.headers.Authorization, "Bearer fixture-" + (i + 1));
    assert.equal(init.credentials, "omit");
    assert.equal(init.redirect, "error");
  });
  assert.deepEqual(JSON.parse(calls[3][1].body), fields);
});

test("token retrieval failure or an empty token prevents the request", async (t) => {
  const fetch = t.mock.method(globalThis, "fetch");
  for (const getToken of [() => Promise.reject(new Error()), () => ""]) {
    await assert.rejects(createUsersApi(getToken).list(""), { status: 401 });
  }
  assert.equal(fetch.mock.callCount(), 0);
});

test("validation errors retain their field label and message", async (t) => {
  t.mock.method(globalThis, "fetch", () =>
    Response.json(
      {
        detail: [{ loc: ["body", "age"], msg: "Must be an integer" }],
      },
      { status: 422 },
    ),
  );
  await assert.rejects(createUsersApi(() => "fixture").create({}), {
    status: 422,
    message: "Age: Must be an integer",
  });
});

test("display permissions default to none on opaque or unexpected payloads", () => {
  const token = (claims) =>
    "fixture." + btoa(JSON.stringify(claims)) + ".fixture";
  for (const value of [
    "opaque",
    token({}),
    token({ permissions: "write:users" }),
  ]) {
    assert.equal(permissionsForDisplay(value).size, 0);
  }
  assert.deepEqual(
    [...permissionsForDisplay(token({ permissions: ["read:users"] }))],
    ["read:users"],
  );
});
