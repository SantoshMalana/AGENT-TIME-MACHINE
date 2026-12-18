// Word-level diff (longest common subsequence) for two final answers.

export type Part = { text: string; kind: "same" | "removed" | "added" };

export function wordDiff(a: string, b: string): Part[] {
  const x = a.split(/(\s+)/).filter((t) => t !== "");
  const y = b.split(/(\s+)/).filter((t) => t !== "");
  if (x.length * y.length > 400_000) {
    // too long to align cheaply: show both whole
    return [
      { text: a, kind: "removed" },
      { text: b, kind: "added" },
    ];
  }
  const dp: number[][] = Array.from({ length: x.length + 1 }, () => new Array<number>(y.length + 1).fill(0));
  for (let i = x.length - 1; i >= 0; i--) {
    for (let j = y.length - 1; j >= 0; j--) {
      dp[i][j] = x[i] === y[j] ? dp[i + 1][j + 1] + 1 : Math.max(dp[i + 1][j], dp[i][j + 1]);
    }
  }
  const out: Part[] = [];
  const push = (text: string, kind: Part["kind"]) => {
    const last = out[out.length - 1];
    if (last && last.kind === kind) last.text += text;
    else out.push({ text, kind });
  };
  let i = 0;
  let j = 0;
  while (i < x.length && j < y.length) {
    if (x[i] === y[j]) {
      push(x[i], "same");
      i++;
      j++;
    } else if (dp[i + 1][j] >= dp[i][j + 1]) {
      push(x[i++], "removed");
    } else {
      push(y[j++], "added");
    }
  }
  while (i < x.length) push(x[i++], "removed");
  while (j < y.length) push(y[j++], "added");
  return out;
}

const words = (s: string) => s.split(/\s+/).filter((t) => t !== "").length;

/** Share of the shorter answer's words that both answers keep in order (0..1). */
export function sharedShare(parts: Part[]): number {
  const same = parts.filter((p) => p.kind === "same").reduce((n, p) => n + words(p.text), 0);
  const a = same + parts.filter((p) => p.kind === "removed").reduce((n, p) => n + words(p.text), 0);
  const b = same + parts.filter((p) => p.kind === "added").reduce((n, p) => n + words(p.text), 0);
  const shorter = Math.min(a, b);
  return shorter === 0 ? 0 : same / shorter;
}
