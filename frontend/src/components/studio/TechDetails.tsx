/* Machine identifiers (revision, run and value ids, content hashes, registry handler names) and raw payloads are
   kept, but folded: the visible text names things readably and a closed-by-default disclosure holds the exact
   identifiers for copying, support and disambiguation. */
import { isValidElement, type ReactNode } from "react";

/** An id the store or engine makes (`rv_…`, `run-…`, `agent.rv_…`, `sha256:…`, a bare hex digest). */
const MACHINE = /(?:^|[^A-Za-z0-9])(?:[a-z]{1,5}[_-][0-9a-f]{12,}|s-[0-9a-f]{16}|(?:sha256:)?[0-9a-f]{32,})(?![A-Za-z0-9])/;
export const isMachineId = (s: unknown): boolean => typeof s === "string" && MACHINE.test(s);

export type TechRow = [label: string, value: unknown];

/** A closed disclosure of exact identifiers (one per row; empty values are left out) and any raw content. */
export function TechDetails({ rows = [], children, summary = "Technical details", test, className = "" }: {
  rows?: TechRow[]; children?: ReactNode; summary?: string; test?: string; className?: string;
}) {
  const shown = rows.filter(([, v]) => v !== undefined && v !== null && v !== "");
  if (!shown.length && !children) return null;
  return (
    <details key={typeof shown[0]?.[1] === "string" ? shown[0][1] : undefined} className={`small as-tech ${className}`.trim()} data-testid={test}>
      <summary>{summary}</summary>
      {shown.length > 0 && <dl className="as-tech-rows">
        {shown.map(([k, v], i) => <div key={`${k}:${i}`} className="as-tech-row"><dt>{k}</dt><dd><code>{typeof v === "string" || isValidElement(v) ? v : JSON.stringify(v)}</code></dd></div>)}
      </dl>}
      {children}
    </details>
  );
}

/** Raw JSON content behind a closed disclosure. */
export function RawJson({ value, summary = "Raw data", test }: { value: unknown; summary?: string; test?: string }) {
  return <TechDetails summary={summary}><pre className="as-pre" data-testid={test}>{JSON.stringify(value, null, 2)}</pre></TechDetails>;
}
