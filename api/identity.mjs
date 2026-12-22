import { deploymentOrigin } from "../backend/app/origin.mjs";
// Private FastAPI-to-SDK exchange. The SDK helper uses a process-local cookie jar.
import { execFile } from "node:child_process";
import { createHmac, timingSafeEqual } from "node:crypto";
import { join } from "node:path";
export default async function handler(req, res) {
  res.setHeader("Cache-Control", "no-store");
  if (req.method !== "POST" || !process.env.JWT_SECRET)
    return res.status(403).end();
  const { payload, signature } = req.body ?? {};
  if (typeof payload !== "string" || typeof signature !== "string")
    return res.status(403).end();
  const expected = createHmac("sha256", process.env.JWT_SECRET)
    .update("exchange:" + payload)
    .digest();
  const actual = Buffer.from(signature, "hex");
  if (actual.length !== expected.length || !timingSafeEqual(actual, expected))
    return res.status(403).end();
  const { action, credentials, ts } = JSON.parse(payload);
  if (Math.abs(Date.now() / 1000 - ts) > 60) return res.status(403).end();
  const message = {
    action,
    credentials,
    origin: deploymentOrigin(),
    baseURL: process.env.NEON_AUTH_BASE_URL,
  };
  await new Promise((resolve) => {
    const worker = execFile(
      process.execPath,
      [join(process.cwd(), "backend/app/neon-session.mjs")],
      { timeout: 45000, env: { PATH: process.env.PATH } },
      (err, stdout) => {
        try {
          if (err) throw err;
          res.status(200).json(JSON.parse(stdout));
        } catch {
          res.status(502).json({ error: "AUTH_UNAVAILABLE" });
        }
        resolve();
      },
    );
    worker.stdin.end(JSON.stringify(message));
  });
}
