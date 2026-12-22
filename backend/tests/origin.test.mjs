import test from "node:test";
import assert from "node:assert/strict";
import { deploymentOrigin } from "../app/origin.mjs";

test("preview, production, and invalid origins", () => {
  const env = { DOCUMIND_ORIGIN: "https://app.example.org/", VERCEL_URL: "preview.example.org" };
  assert.equal(deploymentOrigin(env), "https://app.example.org");
  assert.equal(deploymentOrigin({...env, VERCEL_ENV: "preview"}), "https://preview.example.org");
  assert.equal(deploymentOrigin({VERCEL_PROJECT_PRODUCTION_URL:"prod.example.org"}), "https://prod.example.org");
  for (const value of ["http://example.org","https://user@example.org","https://example.org/path",""]) {
    assert.throws(() => deploymentOrigin({DOCUMIND_ORIGIN:value}));
  }
});
