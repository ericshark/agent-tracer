import { useQuery } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { Link, useLocation, useNavigate, useSearchParams } from "react-router-dom";

import { api, ApiError } from "../lib/api";
import { GoogleIcon, LogoMark } from "../components/icons";
import { PrimaryButton, TextInput } from "../components/ui";
import { useAuth } from "../state/auth";

const OAUTH_ERROR_MESSAGES: Record<string, string> = {
  google_cancelled: "Google sign-in was cancelled.",
  google_email_unverified: "Your Google account email must be verified to sign in.",
  google_account_conflict: "This email is already linked to another Google account.",
  google_state_invalid: "Your Google sign-in session expired. Please try again.",
  google_unavailable: "Google sign-in is not configured on this server.",
  google_failed: "Google sign-in failed. Please try again.",
};

export function LoginPage() {
  const { signIn, signUp } = useAuth();
  const navigate = useNavigate();
  const location = useLocation() as { state?: { from?: string } };
  const [searchParams, setSearchParams] = useSearchParams();
  const [mode, setMode] = useState<"login" | "register">(
    searchParams.get("mode") === "register" ? "register" : "login",
  );
  const [email, setEmail] = useState("");
  const [name, setName] = useState("");
  const [password, setPassword] = useState("");
  const oauthErrorParam = searchParams.get("error");
  const [error, setError] = useState<string | null>(
    oauthErrorParam ? (OAUTH_ERROR_MESSAGES[oauthErrorParam] ?? "Sign-in failed. Please try again.") : null,
  );
  const [busy, setBusy] = useState(false);

  const providers = useQuery({
    queryKey: ["auth-providers"],
    queryFn: api.authProviders,
    retry: false,
    staleTime: 60_000,
  });

  const nextTarget = location.state?.from;
  const googleHref = nextTarget
    ? `/api/auth/google/start?next=${encodeURIComponent(nextTarget)}`
    : "/api/auth/google/start";

  const clearErrorParam = () => {
    if (!searchParams.has("error")) return;
    const next = new URLSearchParams(searchParams);
    next.delete("error");
    setSearchParams(next, { replace: true });
  };

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    clearErrorParam();
    try {
      if (mode === "login") await signIn(email, password);
      else await signUp(email, name, password);
      navigate(location.state?.from ?? "/projects", { replace: true });
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Something went wrong");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="dot-grid grid min-h-full place-items-center px-4 py-10">
      <div className="w-full max-w-sm">
        <Link to="/" className="mb-6 flex items-center justify-center gap-2.5 text-ink">
          <LogoMark size={26} className="text-accent" />
          <span className="mono text-lg font-medium tracking-tight">agent-tracer</span>
        </Link>
        <div className="card flex flex-col gap-3 p-6 shadow-2xl">
          <form onSubmit={submit} className="flex flex-col gap-3">
            <h1 className="title-bracket text-[15px] text-ink">
              {mode === "login" ? "Sign in" : "Create account"}
            </h1>
            <p className="-mt-1 mb-1 text-xs text-ink-muted">
              {mode === "login"
                ? "Inspect, replay, and compare your agent runs."
                : "Start tracing your agents in minutes."}
            </p>
            {mode === "register" && (
              <label htmlFor="auth-name" className="flex flex-col gap-1.5 text-xs text-ink-secondary">
                Name
                <TextInput
                  id="auth-name"
                  name="name"
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  required
                  autoComplete="name"
                  enterKeyHint="next"
                />
              </label>
            )}
            <label htmlFor="auth-email" className="flex flex-col gap-1.5 text-xs text-ink-secondary">
              Email
              <TextInput
                id="auth-email"
                name="email"
                type="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                required
                spellCheck={false}
                autoComplete={mode === "login" ? "username" : "email"}
                enterKeyHint="next"
              />
            </label>
            <label htmlFor="auth-password" className="flex flex-col gap-1.5 text-xs text-ink-secondary">
              Password
              <TextInput
                id="auth-password"
                name="password"
                type="password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                required
                minLength={mode === "register" ? 8 : undefined}
                autoComplete={mode === "login" ? "current-password" : "new-password"}
                enterKeyHint="done"
                aria-describedby={mode === "register" ? "password-requirements" : undefined}
              />
            </label>
            {mode === "register" && (
              <p id="password-requirements" className="-mt-1 text-xs text-ink-muted">
                At least 8 characters.
              </p>
            )}
            {error && <p role="alert" className="text-xs text-critical">{error}</p>}
            <PrimaryButton type="submit" disabled={busy}>
              {busy ? "…" : mode === "login" ? "Sign in" : "Create account"}
            </PrimaryButton>
          </form>

          {providers.data?.google && (
            <>
              <div className="my-0.5 flex items-center gap-3" aria-hidden="true">
                <span className="h-px flex-1 bg-hairline" />
                <span className="mono text-[10.5px] uppercase tracking-wider text-ink-muted">or</span>
                <span className="h-px flex-1 bg-hairline" />
              </div>
              <a
                href={googleHref}
                aria-disabled={busy || undefined}
                onClick={(event) => {
                  if (busy) event.preventDefault();
                }}
                className={`inline-flex w-full items-center justify-center gap-2 rounded-lg border border-hairline bg-surface-2 px-3 py-2 text-sm font-medium text-ink transition-colors hover:bg-surface-3 ${
                  busy ? "pointer-events-none opacity-50" : ""
                }`}
              >
                <GoogleIcon size={16} />
                {mode === "login" ? "Sign in with Google" : "Sign up with Google"}
              </a>
            </>
          )}

          <button
            type="button"
            className="text-xs text-ink-muted hover:text-ink-secondary"
            onClick={() => {
              setMode(mode === "login" ? "register" : "login");
              setError(null);
              clearErrorParam();
            }}
          >
            {mode === "login"
              ? "No account yet? Create one"
              : "Already have an account? Sign in"}
          </button>
        </div>
        {import.meta.env.DEV && (
          <p className="mono mt-4 text-center text-[11px] text-ink-muted">
            Seeded demo: demo@agenttracer.dev / demo-password
          </p>
        )}
      </div>
    </div>
  );
}
