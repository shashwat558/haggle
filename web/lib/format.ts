export function inr(paise: number | null | undefined): string {
  if (paise === null || paise === undefined) return "—";
  return "₹" + Math.round(paise / 100).toLocaleString("en-IN");
}

export const OUTCOME_LABEL: Record<string, string> = {
  deal: "Deal",
  walk_away: "Walked away",
  abandoned: "Hung up",
  failed: "Failed",
};

export function outcomeLabel(outcome: string | null, state?: string): string {
  if (outcome) return OUTCOME_LABEL[outcome] ?? outcome;
  return state === "dial" ? "Ready to start" : "In progress";
}

export function when(iso: string): string {
  const d = new Date(iso);
  return d.toLocaleString("en-IN", { day: "numeric", month: "short", hour: "numeric", minute: "2-digit" });
}

export function ms(value: number | null | undefined): string {
  if (value === null || value === undefined) return "—";
  return value >= 1000 ? `${(value / 1000).toFixed(1)} s` : `${value} ms`;
}
