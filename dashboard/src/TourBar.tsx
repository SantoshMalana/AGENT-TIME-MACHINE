import { useEffect } from "react";
import Box from "@cloudscape-design/components/box";
import Button from "@cloudscape-design/components/button";
import Container from "@cloudscape-design/components/container";
import Header from "@cloudscape-design/components/header";
import SpaceBetween from "@cloudscape-design/components/space-between";
import { TOUR, tourHref } from "./tour";

/** Caption bar shown on top of a page while "Play the story" is running. */
export function TourBar({ step }: { step: number }) {
  const index = Math.min(Math.max(step, 1), TOUR.length) - 1;
  const current = TOUR[index];

  // Scroll to the part of the page this step is about, once it has loaded.
  useEffect(() => {
    if (!current.focus) return;
    let tries = 0;
    const timer = window.setInterval(() => {
      const el = document.getElementById(current.focus!);
      tries++;
      if (el) {
        // The tour bar is sticky on wide screens, so land the section below it, not under it.
        const bar = document.querySelector(".tour-bar");
        const barHeight = bar && getComputedStyle(bar).position === "sticky" ? bar.getBoundingClientRect().height : 0;
        const offset = barHeight + 72;
        window.scrollTo({ top: el.getBoundingClientRect().top + window.scrollY - offset, behavior: "smooth" });
        window.clearInterval(timer);
      } else if (tries > 40) {
        window.clearInterval(timer);
      }
    }, 150);
    return () => window.clearInterval(timer);
  }, [index, current.focus]);

  return (
    <div className="tour-bar">
      <Container
        header={
          <Header
            variant="h2"
            description={`Step ${index + 1} of ${TOUR.length} · real runs on Amazon Bedrock (Nova), recorded earlier`}
            actions={
              <SpaceBetween direction="horizontal" size="xs">
                <Button href={index > 0 ? `#${tourHref(index - 1).slice(1)}` : "#/"} disabled={index === 0}>
                  Back
                </Button>
                {index < TOUR.length - 1 ? (
                  <Button variant="primary" href={tourHref(index + 1)}>
                    Next: {TOUR[index + 1].title}
                  </Button>
                ) : (
                  <Button variant="primary" href="#/playground">
                    Now try it yourself
                  </Button>
                )}
                <Button variant="link" href={current.href}>
                  Exit tour
                </Button>
              </SpaceBetween>
            }
          >
            {current.title}
          </Header>
        }
      >
        <Box variant="p">{current.caption}</Box>
      </Container>
    </div>
  );
}
