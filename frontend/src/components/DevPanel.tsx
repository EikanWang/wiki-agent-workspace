import { useCallback, useEffect, useState } from "react";
import { ApiError, DevInfo, DevWorkspace, WorkspaceInfo, del, get, subscribeGlobal } from "../api";
import { chooseAction } from "./Confirm";
import DevSetupDialog, { DevSetupPreset, parsePrRef } from "./DevSetupDialog";
import GhUser from "./GhUser";
import { FoundPr, ago, githubSearchBox, useGithubSearch } from "./GithubSearch";
import { PlusIcon } from "./Icons";
import MyPrs from "./MyPrs";
import { PrStatus } from "./ReviewsPanel";

/** Sidebar of PR Development: the development workspaces (newest activity first) and "New". */
export default function DevPanel({ activeId, workspaces, onOpen, onOpenPr, preset, onPresetUsed, onFold }: {
  /** fold the list (the sidebar); the workspace's toolbar has » to show it again */
  onFold?: () => void;
  activeId: string | null;
  workspaces: WorkspaceInfo[];
  onOpen: (id: string, discuss?: boolean) => void;
  /** open an issue (or a PR) as a tab; without it (GitHub is not available to you) there is no GitHub search */
  onOpenPr?: (repo: string, number: number, title?: string) => void;
  /** open the setup dialog prefilled (e.g. "Open in Development" from a PR tab) */
  preset: DevSetupPreset | null;
  onPresetUsed: () => void;
}) {
  const [list, setList] = useState<DevWorkspace[] | null>(null);
  const [info, setInfo] = useState<DevInfo | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [setup, setSetup] = useState<DevSetupPreset | null>(null);
  const [discussSetup, setDiscussSetup] = useState(false);
  const [prRef, setPrRef] = useState("");
  const pr = parsePrRef(prRef);
  const matches = list?.filter((d) => pr && d.pr_number === pr.number && d.github_repo?.toLowerCase() === pr.repo.toLowerCase()) ?? [];
  // search pull requests and issues on GitHub: a PR opens its workspace (or sets one up), an issue opens in a tab
  const ghSearch = useGithubSearch();
  const openFound = (p: FoundPr, discuss = false) => {
    if (!list || !info) return;
    const ws = list.find((d) => d.pr_number === p.number && d.github_repo?.toLowerCase() === p.repo.toLowerCase());
    if (ws) return onOpen(ws.id, discuss);
    setDiscussSetup(discuss);
    setSetup({ mode: "pr", github_repo: p.repo, pr_number: p.number });
  };
  const foundPr = (p: FoundPr) => {
    const ws = list?.find((d) => d.pr_number === p.number && d.github_repo?.toLowerCase() === p.repo.toLowerCase());
    return (
      <button key={`${p.repo}#${p.number}`} className={`review-pr ${p.draft ? "draft" : ""}`} onClick={() => openFound(p)}
        title={`${p.repo}#${p.number}\n${p.title}\n${ws ? `Opens its workspace: ${ws.name}` : "Sets up a workspace for it"}`}
        data-testid="found-pr" data-number={p.number} data-repo={p.repo}>
        <span className={`ci-dot ${(p.ci ?? "none").toLowerCase()}`} aria-hidden />
        <span className="review-pr-main">
          <span className="review-pr-title"><PrStatus state={p.state} draft={p.draft} />{" "}{p.title}</span>
          <span className="review-pr-meta muted small">
            {p.repo}#{p.number} · <GhUser login={p.author} bold={false} inButton /> · {ago(p.updated_at)} · <span className="add">+{p.additions}</span> <span className="del">−{p.deletions}</span>
            {ws && <span className="chip" title={`Has a workspace here: ${ws.name}`} data-testid="found-pr-workspace">workspace</span>}
          </span>
        </span>
        <span className="review-pr-side">
          <span role="button" tabIndex={0} className="icon-btn small" aria-label={`Chat with the agent about #${p.number}`} data-testid="found-pr-chat"
            title={`Chat with the agent about this PR: opens ${ws ? "its workspace" : "the setup of a workspace for it"}, then a new task in the agent panel`}
            onClick={(e) => { e.stopPropagation(); openFound(p, true); }}
            onKeyDown={(e) => { if (e.key === "Enter") { e.stopPropagation(); e.preventDefault(); openFound(p, true); } }}>💬</span>
        </span>
      </button>
    );
  };
  const load = useCallback(async () => {
    try {
      const r = await get<{ workspaces: DevWorkspace[] }>("/dev/workspaces");
      setList(r.workspaces);
      setErr(null);
    } catch (e) {
      setErr((e as ApiError).message);
    }
  }, []);
  useEffect(() => {
    void load();
    void get<DevInfo>("/dev/info").then(setInfo).catch(() => undefined);
    return subscribeGlobal((ev) => {
      if (ev.type === "dev_changed" || ev.type === "dev_task") void load();
    });
  }, [load]);
  const remove = async (d: DevWorkspace) => {
    const how = await removeWorkspaceDialog(d);
    if (!how) return;
    try {
      await del(`/dev/workspaces/${d.id}?${how === "purge" ? "purge=true" : "remove_worktree=false"}`);
      await load();
      if (d.id === activeId) onOpen("");
    } catch (e) {
      setErr((e as ApiError).message);
    }
  };
  useEffect(() => {
    if (preset) {
      setSetup(preset);
      onPresetUsed();
    }
  }, [preset, onPresetUsed]);

  return (
    <div className="dev-panel" data-testid="dev-panel">
      <div className="dev-panel-head">
        <b>PR Development</b>
        <span className="spacer" />
        <button className="icon-btn" onClick={() => setSetup({})} title="New development workspace: a new branch or an existing pull request" aria-label="New development workspace" data-testid="dev-new">
          <PlusIcon />
        </button>
        {onFold && <button className="icon-btn" onClick={onFold} title="Fold the list of workspaces (» in the workspace's toolbar shows it again)" aria-label="Fold the list of workspaces" data-testid="dev-panel-fold">«</button>}
      </div>
      {info && !info.editor.available && <div className="warn small dev-hint">{info.editor.install_hint}</div>}
      {err && <div className="error-text small">{err}</div>}
      <details className="dev-hint">
        <summary>Discuss a PR</summary>
        <form onSubmit={(e) => {
          e.preventDefault();
          if (!pr || !list || !info || matches.length > 1) return;
          if (matches.length) onOpen(matches[0].id, true);
          else { setDiscussSetup(true); setSetup({ mode: "pr", github_repo: pr.repo, pr_number: pr.number }); }
        }}>
          <label>Pull request <input value={prRef} onChange={(e) => setPrRef(e.target.value)} placeholder="owner/repo#123 or GitHub PR URL" /></label>
          {matches.length > 1 ? matches.map((d) => <button type="button" className="btn small" key={d.id} onClick={() => onOpen(d.id, true)}>{d.name} · {d.host} · {d.worktree_path}</button>)
            : <button className="btn small" disabled={!pr || !info || !list}>{matches.length ? "Open PR discussion" : "Set up PR discussion…"}</button>}
        </form>
      </details>
      {onOpenPr && githubSearchBox(ghSearch, { id: "dev", pr: foundPr, onOpenIssue: (i) => onOpenPr(i.repo, i.number, `#${i.number} ${i.title}`) })}
      <MyPrs list={list ?? []} activeId={activeId} onOpen={onOpen} onSetup={(p, discuss) => { setDiscussSetup(!!discuss); setSetup(p); }}
        onCreated={(d, discuss) => { void load(); onOpen(d.id, discuss); }} />
      <div className="dev-list">
        {list?.length === 0 && (
          <div className="muted small dev-hint">
            Develop a new pull request or update an existing one: a Git worktree, a VS Code editor with C++/Python language support,
            builds and tests, and the agent — with a wiki folder as its reference.
            <div className="row"><button className="btn small primary" onClick={() => setSetup({})} data-testid="dev-new-empty">New development workspace</button></div>
          </div>
        )}
        {list?.map((d) => (
          <div key={d.id} className="dev-item-row">
          <button className={`list-item dev-item ${d.id === activeId ? "selected" : ""}`} onClick={() => onOpen(d.id)} data-testid="dev-item" data-status={d.status}>
            <span className="dev-item-main">
              <span className="dev-item-name">{d.name}</span>
              <span className="muted small mono">{d.branch}{d.host !== "local" ? ` · ${d.host}` : ""}</span>
            </span>
            <span className="dev-item-side">
              {d.status !== "ready" && <span className={`chip ${d.status === "failed" ? "warn" : ""}`}>{d.status}</span>}
              {d.pr_number && <span className="chip">#{d.pr_number}</span>}
              {d.editor.state === "running" && <span className="dev-dot" title="The editor is running" />}
              {d.running_tasks > 0 && <span className="chip" title="Commands running">⏵{d.running_tasks}</span>}
            </span>
          </button>
          <button className="icon-btn small dev-item-remove" onClick={() => void remove(d)} title="Remove from this list (archive; its files and branch stay; nothing changes on GitHub)"
            aria-label={`Remove ${d.name}`} data-testid="dev-item-remove">×</button>
          </div>
        ))}
      </div>
      {setup && info && (
        <DevSetupDialog info={info} workspaces={workspaces} preset={setup} onClose={() => { setSetup(null); setDiscussSetup(false); }}
          onCreated={(d) => { setSetup(null); void load(); onOpen(d.id, discussSetup); setDiscussSetup(false); }} />
      )}
    </div>
  );
}

/** "Remove from the list" (archive) or "Clear everything locally" for a workspace: the key chosen, or null. */
export function removeWorkspaceDialog(d: DevWorkspace): Promise<string | null> {
  const where = d.mode === "folder" ? `the folder ${d.worktree_path}` : `its worktree ${d.worktree_path} and branch ${d.branch}`;
  return chooseAction({
    title: `Remove “${d.name}”?`,
    message: `Remove from the list: the workspace is archived (its editor stops); ${where} and its conversation stay.\n\n`
      + `Clear everything locally: its terminals, build / test runs, its conversation with the agent and its settings are deleted`
      + (d.mode === "folder" ? ` (the folder itself is not touched).` : `, and so are ${where} — uncommitted changes and commits not pushed are lost.`)
      + `\n\nNothing changes on GitHub${d.pr_number ? ` (#${d.pr_number} stays open)` : ""}.`,
    actions: [
      { key: "purge", label: "Clear everything locally", danger: true, hint: "Delete everything this workspace has on this machine" },
      { key: "ok", label: "Remove from the list" },
    ],
  });
}
