import { Component, StrictMode, type ReactNode } from "react";
import { createRoot } from "react-dom/client";
import "@cloudscape-design/global-styles/index.css";
import { App } from "./App";
import "./styles.css";

/** A crash in one page shows a message with a way back instead of a blank screen. */
class ErrorBoundary extends Component<{ children: ReactNode }, { error: Error | null }> {
  state = { error: null as Error | null };

  static getDerivedStateFromError(error: Error) {
    return { error };
  }

  render() {
    if (!this.state.error) return this.props.children;
    return (
      <div style={{ padding: 32, fontFamily: "system-ui, sans-serif" }}>
        <h2>Something went wrong on this page.</h2>
        <p style={{ color: "#5f6b7a" }}>{this.state.error.message}</p>
        <a href="#/" onClick={() => this.setState({ error: null })}>
          Go to runs
        </a>
      </div>
    );
  }
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <ErrorBoundary>
      <App />
    </ErrorBoundary>
  </StrictMode>,
);
