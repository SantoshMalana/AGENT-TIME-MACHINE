import { useEffect, useState } from "react";
import { DiffPage } from "./pages/DiffPage";
import { RunPage } from "./pages/RunPage";
import { RunsPage } from "./pages/RunsPage";

function useHash(): string {
  const [hash, setHash] = useState(window.location.hash);
  useEffect(() => {
    const onChange = () => {
      setHash(window.location.hash);
      window.scrollTo(0, 0);
    };
    window.addEventListener("hashchange", onChange);
    return () => window.removeEventListener("hashchange", onChange);
  }, []);
  return hash;
}

function Route({ hash }: { hash: string }) {
  const path = hash.replace(/^#/, "") || "/";
  const run = path.match(/^\/run\/([^/]+)$/);
  if (run) return <RunPage runId={decodeURIComponent(run[1])} />;
  const diff = path.match(/^\/diff\/([^/]+)\/([^/]+)$/);
  if (diff) return <DiffPage a={decodeURIComponent(diff[1])} b={decodeURIComponent(diff[2])} />;
  return <RunsPage />;
}

export function App() {
  const hash = useHash();
  return (
    <div className="app">
      <header className="top">
        <a href="#/" className="brand">
          <span className="logo">⏪</span> Agent Time Machine
        </a>
        <span className="tagline">Monitoring tells you something went wrong. This lets you go back, fix it, and prove it.</span>
      </header>
      <main>
        <Route hash={hash} />
      </main>
      <footer>
        Built on Strands Agents · Amazon Bedrock (Nova) · Lambda · API Gateway · DynamoDB · S3 · Amplify ·{" "}
        <a href="https://github.com/SantoshMalana/AGENT-TIME-MACHINE">GitHub</a>
      </footer>
    </div>
  );
}
