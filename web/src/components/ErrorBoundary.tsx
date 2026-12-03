import { Component, type ErrorInfo, type ReactNode } from "react";

import { LogoMark } from "./icons";
import { GhostButton, PrimaryButton } from "./ui";

interface ErrorBoundaryProps {
  children: ReactNode;
  onReset?: () => void;
}

interface ErrorBoundaryState {
  error: Error | null;
}

function isChunkLoadError(error: Error): boolean {
  const msg = `${error.name} ${error.message}`;
  return /ChunkLoadError|Loading chunk|Failed to fetch dynamically imported module|Importing a module script failed/i.test(
    msg,
  );
}

export class ErrorBoundary extends Component<ErrorBoundaryProps, ErrorBoundaryState> {
  state: ErrorBoundaryState = { error: null };

  static getDerivedStateFromError(error: Error): ErrorBoundaryState {
    return { error };
  }

  componentDidCatch(_error: Error, _info: ErrorInfo) {
    // Error state is rendered via the fallback recovery UI.
  }

  private handleReload = () => {
    window.location.reload();
  };

  private handleGoHome = () => {
    this.setState({ error: null });
    this.props.onReset?.();
    window.location.assign("/");
  };

  render() {
    const { error } = this.state;
    if (!error) return this.props.children;

    const staleChunk = isChunkLoadError(error);

    return (
      <div className="dot-grid grid min-h-screen place-items-center bg-page px-4 py-10 text-ink">
        <div role="alert" className="card w-full max-w-md p-6 text-center shadow-2xl">
          <div className="mb-4 flex items-center justify-center gap-2 text-ink">
            <LogoMark size={22} className="text-accent" />
            <span className="mono text-sm font-medium">agent-tracer</span>
          </div>
          <h1 className="mono text-base font-semibold text-ink">
            {staleChunk ? "App updated — reload required" : "Something went wrong"}
          </h1>
          <p className="mt-2 text-sm text-ink-secondary">
            {staleChunk
              ? "A new version of the dashboard was deployed. Reload the page to fetch the latest bundle."
              : "An unexpected error occurred while rendering this view."}
          </p>
          {error.message && !staleChunk && (
            <p className="mono mt-3 rounded-lg border border-critical/35 bg-critical/10 px-3 py-2 text-left text-xs break-words text-critical">
              {error.message}
            </p>
          )}
          <div className="mt-5 flex flex-wrap justify-center gap-2">
            <PrimaryButton type="button" onClick={this.handleReload}>
              Reload page
            </PrimaryButton>
            <GhostButton type="button" onClick={this.handleGoHome}>
              Return home
            </GhostButton>
          </div>
        </div>
      </div>
    );
  }
}
