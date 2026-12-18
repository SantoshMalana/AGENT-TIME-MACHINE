import { useEffect, useState } from "react";
import Alert from "@cloudscape-design/components/alert";
import AppLayout from "@cloudscape-design/components/app-layout";
import Button from "@cloudscape-design/components/button";
import BreadcrumbGroup from "@cloudscape-design/components/breadcrumb-group";
import SideNavigation from "@cloudscape-design/components/side-navigation";
import StatusIndicator from "@cloudscape-design/components/status-indicator";
import TopNavigation from "@cloudscape-design/components/top-navigation";
import { Mode, applyMode } from "@cloudscape-design/global-styles";
import { PLAY_ENABLED, listAllRuns } from "./api";
import { DiffPage } from "./pages/DiffPage";
import { PlaygroundPage } from "./pages/PlaygroundPage";
import { RunPage } from "./pages/RunPage";
import { RunsPage } from "./pages/RunsPage";
import { shortId } from "./format";
import { TourBar } from "./TourBar";
import { tourHref } from "./tour";

const REPO = "https://github.com/SantoshMalana/AGENT-TIME-MACHINE";
const LOGO =
  "data:image/svg+xml;utf8," +
  encodeURIComponent(
    `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><rect width="32" height="32" rx="7" fill="#ff9900"/><path d="M15 9 6 16l9 7zM26 9l-9 7 9 7z" fill="#0f1b2a"/></svg>`,
  );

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

function loadMode(): Mode {
  try {
    return window.localStorage.getItem("atm-mode") === "dark" ? Mode.Dark : Mode.Light;
  } catch {
    return Mode.Light;
  }
}

type Page = "runs" | "run" | "diff" | "playground" | "missing";

function tourStep(hash: string): number | null {
  const query = hash.split("?")[1] ?? "";
  const step = Number(new URLSearchParams(query).get("tour"));
  return Number.isFinite(step) && step > 0 ? step : null;
}

function parse(hash: string): { page: Page; a?: string; b?: string } {
  const path = hash.replace(/^#/, "").split("?")[0] || "/";
  if (path === "/playground") return { page: "playground" };
  const run = path.match(/^\/run\/([^/]+)$/);
  if (run) return { page: "run", a: decodeURIComponent(run[1]) };
  const diff = path.match(/^\/diff\/([^/]+)\/([^/]+)$/);
  if (diff) return { page: "diff", a: decodeURIComponent(diff[1]), b: decodeURIComponent(diff[2]) };
  return path === "/" ? { page: "runs" } : { page: "missing" };
}

function titleFor(route: { page: Page; a?: string; b?: string }): string {
  const name = "Agent Time Machine";
  if (route.page === "run" && route.a) return `Run ${shortId(route.a)} · ${name}`;
  if (route.page === "diff" && route.a && route.b) return `Compare ${shortId(route.a)} vs ${shortId(route.b)} · ${name}`;
  if (route.page === "playground") return `Try it yourself · ${name}`;
  if (route.page === "missing") return `Page not found · ${name}`;
  return name;
}

const isShort = (id?: string) => !!id && !id.startsWith("run_");

/** Links like #/run/167e78 use the short id shown in the UI: swap in the full run id. */
function useShortIds(hash: string, route: { page: Page; a?: string; b?: string }): boolean {
  const pending = (route.page === "run" || route.page === "diff") && (isShort(route.a) || isShort(route.b));
  const [doneFor, setDoneFor] = useState<string | null>(null);
  useEffect(() => {
    if (!pending) return;
    let alive = true;
    listAllRuns()
      .then((runs) => {
        if (!alive) return;
        const full = (id?: string) => {
          if (!id || !isShort(id)) return id;
          const hits = runs.filter((r) => r.runId.endsWith(`_${id}`));
          return hits.length === 1 ? hits[0].runId : id;
        };
        const a = full(route.a);
        const b = full(route.b);
        if (a !== route.a || b !== route.b) {
          const query = hash.split("?")[1];
          const path = route.page === "run" ? `#/run/${a}` : `#/diff/${a}/${b}`;
          window.location.replace(path + (query ? `?${query}` : ""));
        } else {
          setDoneFor(hash);
        }
      })
      .catch(() => alive && setDoneFor(hash));
    return () => {
      alive = false;
    };
  }, [hash]); // eslint-disable-line react-hooks/exhaustive-deps
  return pending && doneFor !== hash;
}

export function App() {
  const hash = useHash();
  const route = parse(hash);
  const resolving = useShortIds(hash, route);
  const [mode, setMode] = useState<Mode>(loadMode);
  const tour = tourStep(hash);
  // A run page tells us when the run belongs to the playground, for the breadcrumb.
  const [playgroundRun, setPlaygroundRun] = useState<string | null>(null);
  useEffect(() => {
    const on = (e: Event) => setPlaygroundRun((e as CustomEvent<{ runId: string | null }>).detail.runId);
    window.addEventListener("atm-playground-run", on);
    return () => window.removeEventListener("atm-playground-run", on);
  }, []);

  useEffect(() => {
    document.title = titleFor(route);
  }, [hash]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    applyMode(mode);
    try {
      window.localStorage.setItem("atm-mode", mode === Mode.Dark ? "dark" : "light");
    } catch {
      /* private window: keep the default */
    }
  }, [mode]);

  const inPlayground = route.page === "playground" || (route.page === "run" && playgroundRun === route.a);
  const crumbs = inPlayground
    ? [{ text: "Agent Time Machine", href: "#/" }, { text: "Try it yourself", href: "#/playground" }]
    : [{ text: "Agent Time Machine", href: "#/" }, { text: "Runs", href: "#/" }];
  if (route.page === "run" && route.a) crumbs.push({ text: `Run ${shortId(route.a)}`, href: hash });
  if (route.page === "diff" && route.a && route.b) {
    crumbs.push({ text: `Compare ${shortId(route.a)} vs ${shortId(route.b)}`, href: hash });
  }

  return (
    <>
      <div id="top-nav">
        <TopNavigation
          identity={{ href: "#/", title: "Agent Time Machine", logo: { src: LOGO, alt: "Agent Time Machine" } }}
          i18nStrings={{ overflowMenuTriggerText: "More", overflowMenuTitleText: "All features" }}
          utilities={[
            {
              type: "button",
              text: mode === Mode.Dark ? "Light mode" : "Dark mode",
              iconName: mode === Mode.Dark ? "suggestions" : "star",
              onClick: () => setMode(mode === Mode.Dark ? Mode.Light : Mode.Dark),
            },
            ...(PLAY_ENABLED
              ? [{ type: "button" as const, text: "Try it yourself", href: "#/playground", iconName: "caret-right-filled" as const }]
              : []),
            {
              type: "button",
              text: "GitHub",
              iconName: "external",
              href: REPO,
              external: true,
              externalIconAriaLabel: "(opens in a new tab)",
            },
          ]}
        />
      </div>
      <AppLayout
        headerSelector="#top-nav"
        toolsHide
        breadcrumbs={<BreadcrumbGroup items={crumbs} ariaLabel="Breadcrumbs" />}
        navigation={
          <SideNavigation
            header={{ href: "#/", text: "Agent Time Machine" }}
            activeHref={route.page === "runs" ? "#/" : hash.split("?")[0]}
            items={[
              { type: "link", text: "Runs", href: "#/" },
              { type: "link", text: "Play the story (2 min)", href: tourHref(0) },
              ...(PLAY_ENABLED ? [{ type: "link" as const, text: "Try it yourself", href: "#/playground" }] : []),
              { type: "divider" },
              {
                type: "section",
                text: "How it works",
                items: [
                  { type: "link", text: "Record · Replay · Fork", href: `${REPO}#how-it-works`, external: true },
                  { type: "link", text: "The winter story", href: `${REPO}#the-winter-story`, external: true },
                  { type: "link", text: "Architecture on AWS", href: `${REPO}#aws-services-used`, external: true },
                ],
              },
              { type: "divider" },
              { type: "link", text: "GitHub repository", href: REPO, external: true },
            ]}
          />
        }
        content={
          <>
            {tour && route.page !== "missing" && <TourBar step={tour} />}
            {resolving ? (
              <StatusIndicator type="loading">Finding the run</StatusIndicator>
            ) : route.page === "run" && route.a ? (
            <RunPage runId={route.a} />
          ) : route.page === "playground" ? (
            <PlaygroundPage />
          ) : route.page === "missing" ? (
            <Alert type="warning" header="Page not found" action={<Button href="#/">Go to runs</Button>}>
              This link does not match any page. Runs live at #/run/&lt;runId&gt; and comparisons at #/diff/&lt;a&gt;/&lt;b&gt;.
            </Alert>
          ) : route.page === "diff" && route.a && route.b ? (
            <DiffPage a={route.a} b={route.b} />
          ) : (
            <RunsPage />
          )}
          </>
        }
      />
    </>
  );
}
