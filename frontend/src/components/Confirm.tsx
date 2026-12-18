import { useId, useLayoutEffect, useRef, useState, useSyncExternalStore } from "react";

/**
 * In-app confirmation for actions that are easy to trigger by mistake (closing a folder, hiding a GitHub repository,
 * archiving a chat): a dialog with an explicit button naming the action. Cancel has the focus, so Enter or a stray
 * click does not confirm; Escape or a click outside cancels.
 */
interface Action { key: string; label: string; danger?: boolean; hint?: string }
interface Request { title: string; message: string; confirmLabel: string; danger: boolean; typeToConfirm?: string; resolve: (ok: boolean) => void; actions?: Action[]; choose?: (key: string | null) => void }

let current: Request | null = null;
const subs = new Set<() => void>();
const emit = () => subs.forEach((f) => f());

/** With `typeToConfirm`, the action stays disabled until that exact text is typed (for permanent deletions). */
export function confirmAction(opts: { title: string; message: string; confirmLabel: string; danger?: boolean; typeToConfirm?: string }, signal?: AbortSignal): Promise<boolean> {
  if (signal?.aborted) return Promise.resolve(false);
  current?.resolve(false);
  return new Promise((resolve) => {
    const abort = () => req.resolve(false);
    const req: Request = { danger: true, ...opts, resolve: (ok) => {
      signal?.removeEventListener("abort", abort);
      current = null; emit(); resolve(ok);
    } };
    current = req;
    signal?.addEventListener("abort", abort);
    emit();
  });
}

/** Like confirmAction, with several actions (buttons, left to right after Cancel): the key of the one chosen, or null. */
export function chooseAction(opts: { title: string; message: string; actions: Action[] }): Promise<string | null> {
  current?.resolve(false);
  return new Promise((resolve) => {
    const done = (key: string | null) => { current = null; emit(); resolve(key); };
    current = { title: opts.title, message: opts.message, confirmLabel: "", danger: false, actions: opts.actions, choose: done, resolve: () => done(null) };
    emit();
  });
}

export function ConfirmHost() {
  const req = useSyncExternalStore((f) => { subs.add(f); return () => { subs.delete(f); }; }, () => current);
  const cancel = useRef<HTMLButtonElement>(null);
  const typedRef = useRef<HTMLInputElement>(null);
  const description = useId();
  const [typed, setTyped] = useState("");
  useLayoutEffect(() => {
    if (!req) return;
    setTyped("");
    const trigger = document.activeElement;
    const box = cancel.current!.closest(".confirm-box")!;
    (typedRef.current ?? cancel.current)?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); req.resolve(false); }
      if (e.key !== "Tab") return;
      const buttons = Array.from(box.querySelectorAll("input, button:enabled")) as HTMLElement[];
      const index = buttons.findIndex(b => b === document.activeElement);
      e.preventDefault();
      buttons[(index + (e.shiftKey ? -1 : 1) + buttons.length) % buttons.length]?.focus();
    };
    window.addEventListener("keydown", onKey, true);
    return () => {
      window.removeEventListener("keydown", onKey, true);
      if (trigger instanceof HTMLElement && trigger.isConnected) trigger.focus({ preventScroll: true });
    };
  }, [req]);
  if (!req) return null;
  return (
    <div className="confirm-backdrop" onClick={() => req.resolve(false)}>
      <div className="confirm-box" role="alertdialog" aria-modal="true" aria-label={req.title} aria-describedby={description} onClick={(e) => e.stopPropagation()} data-testid="confirm-dialog">
        <div className="confirm-title">{req.title}</div>
        <div className="confirm-message" id={description}>{req.message}</div>
        {req.typeToConfirm !== undefined && <label className="confirm-type small">Type <strong>{req.typeToConfirm}</strong> to confirm
          <input ref={typedRef} value={typed} onChange={(e) => setTyped(e.target.value)} autoComplete="off" spellCheck={false}
            aria-label={`Type ${req.typeToConfirm} to confirm`} data-testid="confirm-type"
            onKeyDown={(e) => { if (e.key === "Enter" && typed === req.typeToConfirm) { e.preventDefault(); req.resolve(true); } }} /></label>}
        <div className="row confirm-buttons">
          <span className="spacer" />
          <button ref={cancel} className="btn" onClick={() => req.resolve(false)} data-testid="confirm-cancel">Cancel</button>
          {req.actions && req.choose ? req.actions.map((a, i) => (
            <button key={a.key} className={`btn ${a.danger ? "danger-solid" : i === req.actions!.length - 1 ? "primary" : ""}`} title={a.hint}
              onClick={() => req.choose!(a.key)} data-testid={`confirm-${a.key}`}>{a.label}</button>
          )) : <button className={`btn ${req.danger ? "danger-solid" : "primary"}`} disabled={req.typeToConfirm !== undefined && typed !== req.typeToConfirm} onClick={() => req.resolve(true)} data-testid="confirm-ok">{req.confirmLabel}</button>}
        </div>
      </div>
    </div>
  );
}
