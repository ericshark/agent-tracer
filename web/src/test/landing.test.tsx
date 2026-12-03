import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import { LandingPage } from "../pages/Landing";

vi.mock("../state/auth", () => ({ useAuth: () => ({ user: null, loading: false }) }));

describe("LandingPage", () => {
  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it("shows the hero, visible live-dot, feature cards, and sign-in / get-started links", () => {
    render(
      <MemoryRouter>
        <LandingPage />
      </MemoryRouter>,
    );
    expect(screen.getByRole("heading", { level: 1 }).textContent).toMatch(/agents/);
    const signIn = screen.getAllByRole("link", { name: "Sign in" })[0];
    expect(signIn.getAttribute("href")).toBe("/login");
    const start = screen.getAllByRole("link", { name: /Get started/ })[0];
    expect(start.getAttribute("href")).toBe("/login?mode=register");

    const dot = document.querySelector(".live-dot");
    expect(dot).not.toBeNull();
    expect(dot?.className).toContain("bg-accent");
    expect(dot?.className).toContain("rounded-full");

    expect(screen.getByRole("heading", { name: "Datasets" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Evaluators" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Experiments" })).toBeInTheDocument();
  });

  it("hides demo credentials in production unless VITE_SHOW_DEMO_CREDENTIALS is true", () => {
    vi.stubEnv("DEV", false);
    vi.stubEnv("VITE_SHOW_DEMO_CREDENTIALS", "");
    const { unmount } = render(
      <MemoryRouter>
        <LandingPage />
      </MemoryRouter>,
    );
    expect(screen.queryByText(/demo@agenttracer\.dev/i)).not.toBeInTheDocument();
    unmount();

    vi.stubEnv("DEV", false);
    vi.stubEnv("VITE_SHOW_DEMO_CREDENTIALS", "true");
    render(
      <MemoryRouter>
        <LandingPage />
      </MemoryRouter>,
    );
    expect(screen.getByText(/demo@agenttracer\.dev/i)).toBeInTheDocument();
  });

  it("shows demo credentials in dev mode", () => {
    vi.stubEnv("DEV", true);
    render(
      <MemoryRouter>
        <LandingPage />
      </MemoryRouter>,
    );
    expect(screen.getByText(/demo@agenttracer\.dev/i)).toBeInTheDocument();
    // Smoke check interactive waterfall on landing page
    const treeItems = screen.getAllByRole("treeitem");
    expect(treeItems.length).toBeGreaterThan(1);
    fireEvent.click(treeItems[0]);
  });
});
