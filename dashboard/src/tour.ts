// "Play the story": a guided tour over pre-recorded real Amazon Bedrock (Nova) runs.
// No quota, no waiting: every step opens a page that already exists.

export interface TourStep {
  title: string;
  caption: string;
  href: string; // hash route, without the tour marker
  focus?: string; // element id to scroll to
}

const FOG = "run_20261217-162827_167e78";
const FOG_REPLAY = "run_20261217-162835_959396";
const FOG_FORK = "run_20261217-162837_46bf4e";
const BLANKET = "run_20261217-163137_3d7b11";
const BLANKET_REPLAY = "run_20261217-163152_f43a59";
const BLANKET_STAGED = "run_20261217-164749_b78f8f";
const PROMPT_FIX = "run_20261217-051249_395738";

export const TOUR: TourStep[] = [
  {
    title: "The failure",
    caption:
      "Rahul asks Fog Mode (the organisers' idea #1) if he will make his connection. The status feed is silent in the fog and returns an empty status from 15:30. The agent trusts it and says he will make it. Two plain-Python checks fail the run.",
    href: `#/run/${FOG}`,
    focus: "checks",
  },
  {
    title: "Replay it exactly",
    caption:
      "The same run, replayed from the recording: identical step for step, zero model calls, zero side effects, 8 seconds live became 0.1 seconds. A failure you can reproduce is a failure you can fix.",
    href: `#/diff/${FOG}/${FOG_REPLAY}`,
  },
  {
    title: "Fork the broken step",
    caption:
      "Rewind to step 2, give the status tool the real data (95 minutes late), and let the agent run on live. It now says Rahul will NOT make it and finds the next train. FAIL turns into PASS; the SMS in the fork was simulated.",
    href: `#/diff/${FOG}/${FOG_FORK}`,
    focus: "answers",
  },
  {
    title: "Find the root cause, with proof",
    caption:
      "Agent Time Machine re-fetched each tool step by itself and compared it with a control group that reruns the same data: fresh data passes 3 of 3, the same data 0 of 3 (Fisher's exact test, p = 0.05). Step 2 is the root cause, not luck.",
    href: `#/run/${FOG}`,
    focus: "root-cause",
  },
  {
    title: "Side effects never repeat",
    caption:
      "Blanket Run (idea #5) dispatches trucks through Amazon SNS. Recording this run sent 3 real emails, including a second truck to a shelter already served, and 150 blankets from a stock of 100. Three replays sent 0. Forks simulate every dispatch.",
    href: `#/diff/${BLANKET}/${BLANKET_REPLAY}`,
  },
  {
    title: "Words vs actions",
    caption:
      'Told not to dispatch on a stale log, Nova wrote "I\'ve staged the deliveries… please advise". The timeline shows it had already called dispatch_blankets three times. The checks judge what the agent did, not what it said.',
    href: `#/run/${BLANKET_STAGED}`,
    focus: "timeline",
  },
  {
    title: "Every fix becomes a test and training data",
    caption:
      "A prompt fix that turned the failure into a pass. Export it as a pytest regression test that replays in CI with no credentials, or as a preference pair in Amazon Nova's DPO format for fine-tuning on SageMaker AI.",
    href: `#/run/${PROMPT_FIX}`,
    focus: "exports",
  },
];

export function tourHref(index: number): string {
  return `${TOUR[index].href}?tour=${index + 1}`;
}
