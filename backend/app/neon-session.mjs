// One process per exchange. Cookies never cross requests or reach Streamlit.
import { createAuthClient } from "@neon/auth";
import { readFileSync } from "node:fs";
const reply = (value) => process.stdout.write(JSON.stringify(value));
const fetchImpl = globalThis.fetch;
async function exchange() {
  const { baseURL, origin, action, credentials } = JSON.parse(
    readFileSync(0, "utf8"),
  );
  const target = new URL(baseURL);
  if (target.protocol !== "https:") throw new Error();
  const jar = new Map();
  globalThis.fetch = async (input, init) => {
    const req = new Request(input, init);
    if (new URL(req.url).origin !== target.origin) throw new Error();
    req.headers.set("Origin", origin);
    if (jar.size)
      req.headers.set(
        "Cookie",
        [...jar].map(([k, v]) => k + "=" + v).join("; "),
      );
    const response = await fetchImpl(req, {
      redirect: "error",
      signal: AbortSignal.timeout(18000),
    });
    for (const value of response.headers.getSetCookie()) {
      const item = value.split(";")[0];
      const index = item.indexOf("=");
      if (index > 0) jar.set(item.slice(0, index), item.slice(index + 1));
    }
    return response;
  };
  const auth = createAuthClient(baseURL);
  if (action === "send" || action === "verify") {
    const { email, otp } = credentials;
    const result =
      action === "send"
        ? await auth.emailOtp.sendVerificationOtp({
            email,
            type: "email-verification",
          })
        : await auth.emailOtp.verifyEmail({ email, otp });
    if (result.error)
      return {
        error: result.error.code || "OTP_FAILED",
        status: result.error.status,
      };
    if (action === "verify") await auth.signOut();
    return { ok: true };
  }
  const result =
    action === "signup"
      ? await auth.signUp.email(credentials)
      : await auth.signIn.email(credentials);
  if (result.error)
    return {
      error: result.error.code || "AUTH_FAILED",
      status: result.error.status,
    };
  try {
    const { data, error } = await auth.getSession({
      query: { disableCookieCache: true },
    });
    if (error || !data?.user || !data.session) return { error: "NO_SESSION" };
    const { id, name, email, emailVerified } = data.user;
    if (
      id !== result.data?.user?.id ||
      email.toLowerCase() !== credentials.email.toLowerCase()
    )
      return { error: "IDENTITY_MISMATCH" };
    return { id, name, email, emailVerified };
  } finally {
    // FastAPI issues a separate revocable JWT session after a verified exchange.
    await auth.signOut();
  }
}
try {
  reply(await exchange());
} catch {
  reply({ error: "AUTH_UNAVAILABLE" });
}
