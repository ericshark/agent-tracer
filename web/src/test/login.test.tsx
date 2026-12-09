import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import { api } from "../lib/api";
import { LoginPage } from "../pages/Login";
import { AuthProvider } from "../state/auth";

function renderLogin(initialEntry: string | { pathname: string; search?: string; state?: unknown } = "/login") {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <AuthProvider>
        <MemoryRouter initialEntries={[initialEntry]}>
          <Routes>
            <Route path="/login" element={<LoginPage />} />
            <Route path="/projects" element={<div>Projects</div>} />
          </Routes>
        </MemoryRouter>
      </AuthProvider>
    </QueryClientProvider>,
  );
}

describe("LoginPage Google sign-in", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("hides the Google sign-in button when Google OAuth is disabled", async () => {
    vi.spyOn(api, "me").mockRejectedValue(new Error("Unauthorized"));
    vi.spyOn(api, "authProviders").mockResolvedValue({ google: false });

    renderLogin();

    await waitFor(() => expect(api.authProviders).toHaveBeenCalledTimes(1));
    expect(screen.queryByRole("link", { name: /google/i })).not.toBeInTheDocument();
  });

  it("shows Sign in with Google when enabled, preserves return path, and updates label on register", async () => {
    vi.spyOn(api, "me").mockRejectedValue(new Error("Unauthorized"));
    vi.spyOn(api, "authProviders").mockResolvedValue({ google: true });

    renderLogin({ pathname: "/login", state: { from: "/team?accept=tok123" } });

    const googleLink = await screen.findByRole("link", { name: "Sign in with Google" });
    expect(googleLink).toHaveAttribute(
      "href",
      "/api/auth/google/start?next=%2Fteam%3Faccept%3Dtok123",
    );

    fireEvent.click(screen.getByRole("button", { name: "No account yet? Create one" }));
    expect(screen.getByRole("link", { name: "Sign up with Google" })).toBeInTheDocument();
  });

  it("displays OAuth error query parameters cleanly", async () => {
    vi.spyOn(api, "me").mockRejectedValue(new Error("Unauthorized"));
    vi.spyOn(api, "authProviders").mockResolvedValue({ google: true });

    renderLogin("/login?error=google_email_unverified");

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Your Google account email must be verified to sign in.",
    );
  });
});
