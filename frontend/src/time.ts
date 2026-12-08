/** Times of questions and answers: always shown in UTC+8 (China Standard Time; no daylight saving), e.g.
 *  "2026-11-12 15:03:21 UTC+8". */
export function utc8(iso: string | number | Date | null | undefined, seconds = true): string {
  if (iso === null || iso === undefined || iso === "") return "";
  const t = new Date(iso);
  if (Number.isNaN(t.getTime())) return "";
  const d = new Date(t.getTime() + 8 * 3600_000);
  const p = (n: number) => String(n).padStart(2, "0");
  return `${d.getUTCFullYear()}-${p(d.getUTCMonth() + 1)}-${p(d.getUTCDate())} ${p(d.getUTCHours())}:${p(d.getUTCMinutes())}${seconds ? `:${p(d.getUTCSeconds())}` : ""} UTC+8`;
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** How long ago, the way GitHub says it: "just now", "5 minutes ago", "yesterday", "3 days ago", then "on Nov 28"
 *  (with the year when it is not this year). */
export function timeAgo(iso: string | null | undefined, now = Date.now()): string {
  if (!iso) return "";
  const t = new Date(iso);
  if (Number.isNaN(t.getTime())) return "";
  const s = Math.max(0, Math.round((now - t.getTime()) / 1000));
  const n = (v: number, unit: string) => `${v} ${unit}${v === 1 ? "" : "s"} ago`;
  if (s < 45) return "just now";
  if (s < 3600) return n(Math.max(1, Math.round(s / 60)), "minute");
  if (s < 86400) return n(Math.round(s / 3600), "hour");
  const days = Math.round(s / 86400);
  if (days === 1) return "yesterday";
  if (days < 30) return `${days} days ago`;
  const year = t.getFullYear() !== new Date(now).getFullYear() ? `, ${t.getFullYear()}` : "";
  return `on ${MONTHS[t.getMonth()]} ${t.getDate()}${year}`;
}
