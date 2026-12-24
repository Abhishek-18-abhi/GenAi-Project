// One process per exchange. Cookies never cross requests or reach Streamlit.
import { createAuthClient } from "@neon/auth";
import { readFileSync } from "node:fs";
const reply = (value) => process.stdout.write(JSON.stringify(value));
const fetchImpl = globalThis.fetch;
// Neon may throw a normalized AuthApiError or return a Better Auth error.
function failure(error) {
  const status = Number(error?.status);
  if (["email_not_confirmed", "EMAIL_NOT_VERIFIED"].includes(error?.code))
    return { error: "EMAIL_NOT_VERIFIED", status: 403 };
  if ([400, 401, 403, 409, 422, 429].includes(status))
    return { error: "AUTH_FAILED", status };
  return { error: "AUTH_UNAVAILABLE", status: 503 };
}
async function exchange() {
  const { baseURL, origin, action, credentials } = JSON.parse(
    readFileSync(0, "utf8"),
  );
  const target = new URL(baseURL);
  if (target.protocol !== "https:") throw new Error();
  const jar = new Map();
  // Neon issues both spellings for compatibility. Only carry these across
  // the redirect. Never forward app cookies or a pre-existing session.
  const challengeNames = [
    "__Secure-neon-auth.session_challenge",
    "__Secure-neon-auth.session_challange",
  ];
  if (action === "google-finish") {
    for (const name of challengeNames) {
      const value = credentials.challenge?.[name];
      if (typeof value === "string" && value && !/[;\s]/.test(value))
        jar.set(name, value);
    }
    if (!jar.size) return {error:"MISSING_CHALLENGE"};
  }
  globalThis.fetch = async (input, init) => {
    let req = new Request(input, init);
    // The SDK normally forwards this query parameter in a browser.
    const url = new URL(req.url);
    if (action === "google-finish" && url.pathname.endsWith("/get-session")) {
      url.searchParams.set("neon_auth_session_verifier", credentials.verifier);
      req = new Request(url, req);
    }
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
  if (action === "google-start") {
    const callback = new URL("/", origin);
    callback.searchParams.set("dm_state", credentials.state);
    const { data, error } = await auth.signIn.social({
      provider: "google", callbackURL: callback.href, disableRedirect: true,
    });
    if (error || !data?.url) return failure(error);
    const challenge = Object.fromEntries(
      [...jar].filter(([name]) => challengeNames.includes(name)),
    );
    if (!Object.keys(challenge).length) return {error:"MISSING_CHALLENGE"};
    return {url:data.url,challenge};
  }
  if (action === "google-finish") {
    const { data, error } = await auth.getSession({query:{disableCookieCache:true}});
    if (error || !data?.user || !data.session) return {error:"NO_SESSION"};
    const {id,name,email,emailVerified}=data.user;
    await auth.signOut();
    return {id,name,email,emailVerified};
  }
  if (action === "forgot-password" || action === "reset-password") {
    const { email, otp, password } = credentials;
    const { data, error } =
      action === "forgot-password"
        ? await auth.emailOtp.sendVerificationOtp({ email, type: "forget-password" })
        : await auth.emailOtp.resetPassword({ email, otp, password });
    if (error || data?.success !== true) return failure(error);
    return { ok: true };
  }
  if (action === "send" || action === "verify") {
    const { email, otp } = credentials;
    const result =
      action === "send"
        ? await auth.emailOtp.sendVerificationOtp({
            email,
            type: "email-verification",
          })
        : await auth.emailOtp.verifyEmail({ email, otp });
    if (result.error) return failure(result.error);
    if (action === "verify") await auth.signOut();
    return { ok: true };
  }
  if (action !== "signup" && action !== "login") return failure();
  const result =
    action === "signup"
      ? await auth.signUp.email(credentials)
      : await auth.signIn.email(credentials);
  if (result.error) return failure(result.error);
  if (result.data?.user?.emailVerified === false && !result.data?.token)
    return { error: "EMAIL_NOT_VERIFIED", status: 403 };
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
} catch (error) {
  reply(failure(error));
}
