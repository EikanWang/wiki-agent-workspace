import { useState } from "react";

/** GitHub's URL for an account: users and organizations at github.com/<login>, apps ("name[bot]") at github.com/apps/<name>. */
export function githubProfileUrl(login: string): string {
  const bot = login.match(/^(.+)\[bot\]$/);
  return bot ? `https://github.com/apps/${encodeURIComponent(bot[1])}` : `https://github.com/${encodeURIComponent(login)}`;
}

/**
 * A GitHub login that opens the account's page (new tab), like on github.com. `inButton`: inside a clickable row
 * (a link cannot sit inside a <button>), so it is a span that opens the page and keeps the row from reacting.
 */
export default function GhUser({ login, bold = true, inButton = false }: { login: string | null | undefined; bold?: boolean; inButton?: boolean }) {
  if (!login) return <>?</>;
  const url = githubProfileUrl(login);
  const text = bold ? <b>{login}</b> : <>{login}</>;
  if (inButton) {
    return (
      <span className="gh-user" role="link" tabIndex={-1} title={`Open ${login} on GitHub`} data-testid="gh-user" data-login={login}
        onClick={(e) => { e.stopPropagation(); e.preventDefault(); window.open(url, "_blank", "noopener,noreferrer"); }}>
        {text}
      </span>
    );
  }
  return <a className="gh-user" href={url} target="_blank" rel="noopener noreferrer" title={`Open ${login} on GitHub`} data-testid="gh-user" data-login={login}>{text}</a>;
}

/** A GitHub account's round avatar (its picture from GitHub; the account's first letter until there is one or when it
 *  does not load). Teams and apps get a rounded square, as on GitHub. */
export function GhAvatar({ login, url, size = 20, square = false, link = false, className = "" }: {
  login: string | null | undefined; url?: string | null; size?: number; square?: boolean; link?: boolean; className?: string;
}) {
  const [failed, setFailed] = useState(false);
  const src = url && !failed ? (/[?&]s=\d+/.test(url) ? url.replace(/([?&])s=\d+/, `$1s=${size * 2}`) : `${url}${url.includes("?") ? "&" : "?"}s=${size * 2}`) : null;
  const name = login ?? "?";
  const hue = [...name].reduce((h, c) => (h * 31 + c.charCodeAt(0)) % 360, 7);
  const style = { width: size, height: size, ...(src ? {} : { background: `hsl(${hue} 45% 55%)`, fontSize: Math.max(9, Math.round(size * 0.45)) }) };
  const img = src
    ? <img className={`gh-avatar ${square ? "square" : ""} ${className}`} src={src} alt={`@${name}`} width={size} height={size} style={style} loading="lazy" onError={() => setFailed(true)} data-testid="gh-avatar" />
    : <span className={`gh-avatar letter ${square ? "square" : ""} ${className}`} style={style} aria-label={`@${name}`} role="img" data-letter={name.replace(/^@/, "").charAt(0).toUpperCase()} data-testid="gh-avatar" />;
  if (!link || !login) return img;
  return <a className="gh-avatar-link" href={githubProfileUrl(login)} target="_blank" rel="noopener noreferrer" title={login} tabIndex={-1}>{img}</a>;
}
