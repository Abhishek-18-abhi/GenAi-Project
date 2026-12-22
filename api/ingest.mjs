import { deploymentOrigin } from "../backend/app/origin.mjs";
// Explicit queue trigger for the mixed Node and Python deployment.
import { QueueClient } from "@vercel/queue";
import { createHmac, timingSafeEqual } from "node:crypto";

const queue = new QueueClient();
export default queue.handleNodeCallback(async (job) => {
  const { uid, did, sig } = job;
  const key = process.env.JWT_SECRET;
  const expected = createHmac("sha256", key).update("ingest:" + uid + ":" + did).digest();
  const actual = Buffer.from(sig || "", "hex");
  if (actual.length !== expected.length || !timingSafeEqual(actual, expected))
    throw new Error("Invalid job signature");
  const timestamp = Math.floor(Date.now() / 1000);
  const proof = createHmac("sha256", key).update("delivery:" + timestamp + ":" + sig).digest("hex");
  const response = await fetch(deploymentOrigin() + "/api/v1/internal/index", {
    method: "POST",
    redirect: "error",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ uid, did, sig, timestamp, proof }),
    signal: AbortSignal.timeout(265000),
  });
  if (!response.ok) throw new Error("Worker delivery failed " + response.status);
}, { visibilityTimeoutSeconds: 300 });
