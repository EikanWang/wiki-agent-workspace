import { useEffect, useRef, useState } from "react";
import { ApiError, get } from "../api";
import { UserIcon } from "./Icons";
import AgentDefaultsDialog from "./AgentDefaultsDialog";
import AgentPreferencesDialog from "./AgentPreferences";
import { type AnswerFormat, forgetAnswerFormats, setAccountAnswerFormat, useAccountAnswerFormat } from "../answerFormat";

interface SetupInfo {
  enabled: boolean;
  configured_in: "config.toml" | "setup" | null;
  allowed_users: string[];
  saved: { app_url: string | null; slug: string | null; created_at: string | null } | null;
  action: string;
  manifest: string;
}

/** Top-right account menu: who is signed in, one-click "Continue with GitHub" setup, Sign out. */
export default function AccountMenu({ identity, onSignOut, onNotify }: { identity: string | null | undefined; onSignOut: () => void; onNotify: (m: string) => void }) {
  const [open, setOpen] = useState(false);
  const [agentDefaults, setAgentDefaults] = useState(false);
  const [agentPrefs, setAgentPrefs] = useState(false);
  const [info, setInfo] = useState<SetupInfo | null>(null);
  const box = useRef<HTMLSpanElement>(null);
  const [via, who] = identity?.includes(":") ? [identity.split(":")[0], identity.slice(identity.indexOf(":") + 1)] : ["token", ""];
  const provider = via === "github" ? "GitHub" : via === "google" ? "Google" : "";
  const answerFormat = useAccountAnswerFormat();
  const chooseFormat = (f: AnswerFormat) => {
    if (f !== answerFormat) setAccountAnswerFormat(f).catch((e) => onNotify((e as ApiError).message));
  };

  useEffect(() => {
    if (!open) return;
    void get<SetupInfo>("/auth/github/setup").then(setInfo).catch((e) => onNotify((e as ApiError).message));
    const close = (e: MouseEvent) => { if (box.current && !box.current.contains(e.target as Node)) setOpen(false); };
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    document.addEventListener("mousedown", close);
    document.addEventListener("keydown", esc);
    return () => {
      document.removeEventListener("mousedown", close);
      document.removeEventListener("keydown", esc);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  // GitHub only accepts the manifest as a form POST from the browser
  const setUpGithub = async () => {
    const i = await get<SetupInfo>("/auth/github/setup"); // fresh state (and its cookie)
    const form = document.createElement("form");
    form.method = "POST";
    form.action = i.action;
    const input = document.createElement("input");
    input.type = "hidden";
    input.name = "manifest";
    input.value = i.manifest;
    form.appendChild(input);
    document.body.appendChild(form);
    form.submit();
  };

  return (
    <span className="ws-menu-anchor account-anchor" ref={box}>
      <button className={`btn small toggle ${open ? "on" : ""}`} onClick={() => setOpen((v) => !v)} data-testid="account-menu" aria-expanded={open} title={provider ? `Signed in with ${provider} as ${who}` : "Signed in with the access token"}>
        <UserIcon /> {who || "Account"} <span aria-hidden="true">▾</span>
      </button>
      {open && (
        <div className="ws-menu account-menu" role="menu" data-testid="account-menu-list"
          style={(box.current?.getBoundingClientRect().right ?? 1e9) < 320 ? { left: 0, right: "auto" } : undefined /* (the bar wrapped: the button is at the left) */}>
          <div className="account-who muted small">{provider ? `Signed in with ${provider} as ${who}` : "Signed in with the access token"}</div>
          <div className="ws-menu-sep" />
          {info && !info.enabled && (
            <button className="ws-menu-new" onClick={() => void setUpGithub()} data-testid="github-setup" title="Creates a private GitHub App for this server on github.com (you confirm there); only your GitHub account will be allowed to sign in">
              Set up “Continue with GitHub”…
            </button>
          )}
          {info?.enabled && (
            <div className="account-status small" data-testid="github-setup-status">
              ✓ Continue with GitHub is on{info.allowed_users.length ? ` for ${info.allowed_users.join(", ")}` : ""}
              {info.saved?.app_url && (
                <> · <a href={`${info.saved.app_url.replace("/apps/", "/settings/apps/")}`} target="_blank" rel="noreferrer">GitHub App settings</a></>
              )}
            </div>
          )}
          <div className="ws-menu-sep" />
          <div className="account-answer-format small" data-testid="account-answer-format" data-format={answerFormat}
            title="The form new conversations start with (each conversation keeps its own: switch it in its composer)">
            <span>Answer form</span>
            <span className="mode-switch" role="group" aria-label="Default answer form">
              <button type="button" className={answerFormat === "markdown" ? "active" : ""} aria-pressed={answerFormat === "markdown"} onClick={() => chooseFormat("markdown")} data-testid="account-answer-format-markdown">Markdown</button>
              <button type="button" className={answerFormat === "html" ? "active" : ""} aria-pressed={answerFormat === "html"} onClick={() => chooseFormat("html")} data-testid="account-answer-format-html">HTML</button>
            </span>
            <span className="muted">default for new conversations</span>
          </div>
          <button className="ws-menu-new" onClick={() => { setOpen(false); setAgentDefaults(true); }} data-testid="agent-defaults" title="The agent and model every new agent session starts with">Default agent and model…</button>
          <button className="ws-menu-new" onClick={() => { setOpen(false); setAgentPrefs(true); }} data-testid="agent-preferences" title="The agent, model, reasoning level and instructions of each feature, per project">Agent preferences…</button>
          <a className="ws-menu-new" href="/api/v1/export" download title="Download a backup of the app's own data: the database, document snapshots, Agent Studio stores, skills and trusted host keys (no secrets, no Repo Insights / AI Radar data, not AI Radar's People). Put it back with scripts/restore.sh" data-testid="backup">Download backup</a>
          <button className="ws-menu-new" onClick={() => { forgetAnswerFormats(); onSignOut(); }} data-testid="sign-out">{provider ? `Sign out ${who}` : "Sign out"}</button>
        </div>
      )}
      {agentDefaults && <AgentDefaultsDialog onClose={() => setAgentDefaults(false)} />}
      {agentPrefs && <AgentPreferencesDialog onClose={() => setAgentPrefs(false)} />}
    </span>
  );
}
