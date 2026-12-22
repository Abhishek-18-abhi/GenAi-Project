// Mirror core/origin.py. Never derive internal destinations from a Host header.
export function deploymentOrigin(env = process.env) {
  const value = env.VERCEL_ENV === "preview"
    ? "https://" + (env.VERCEL_URL || "")
    : env.DOCUMIND_ORIGIN || "https://" + (env.VERCEL_PROJECT_PRODUCTION_URL || env.VERCEL_URL || "");
  if (!/^https:\/\/[a-zA-Z0-9][a-zA-Z0-9.-]*[a-zA-Z0-9]\/?$/.test(value) || /\s/.test(value))
    throw new Error("Configure a trusted HTTPS deployment origin");
  return value.replace(/\/$/, "").toLowerCase();
}
