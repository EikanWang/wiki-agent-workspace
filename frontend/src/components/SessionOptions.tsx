import { ReactNode } from "react";

/** A session dropdown's options: the user's starred sessions first, under their own heading, apart from the others. */
export function SessionOptions<T extends { id: string; starred?: boolean }>({ sessions, render }: { sessions: T[]; render: (s: T) => ReactNode }) {
  const starred = sessions.filter((s) => s.starred);
  if (!starred.length) return <>{sessions.map(render)}</>;
  return (
    <>
      <optgroup label="★ Starred">{starred.map(render)}</optgroup>
      <optgroup label="Other sessions">{sessions.filter((s) => !s.starred).map(render)}</optgroup>
    </>
  );
}
