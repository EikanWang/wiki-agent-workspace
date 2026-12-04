import { useEffect, useRef, useState } from "react";
import { Picked, UploadResult, UploadTarget, dragHasFiles, filesFromDrop, pickFiles, uploadAll } from "../upload";

/** Upload into `target`, then `after` (e.g. re-read the folder); errors of the request itself go to `onError`. */
export async function uploadInto(target: UploadTarget, items: Picked[], after: (r: UploadResult) => void, onError: (msg: string) => void) {
  if (!items.length) return;
  try {
    const r = await uploadAll(target, items);
    after(r);
  } catch (e) {
    onError((e as Error).message);
  }
}

/** A ↥ button on a folder: upload files, or a whole folder, from this computer into it. */
export function UploadButton({ target, after, onError, className = "icon-btn small", testId }: {
  target: () => UploadTarget; after: (r: UploadResult) => void; onError: (msg: string) => void; className?: string; testId?: string;
}) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLSpanElement>(null);
  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent) => { if (!ref.current?.contains(e.target as Node)) setOpen(false); };
    window.addEventListener("mousedown", close);
    return () => window.removeEventListener("mousedown", close);
  }, [open]);
  const go = async (folder: boolean) => {
    setOpen(false);
    await uploadInto(target(), await pickFiles(folder), after, onError);
  };
  return (
    <span className="ws-menu-anchor upload-anchor" ref={ref} onClick={(e) => e.stopPropagation()}>
      <button className={className} title="Upload files or a folder from this computer (or drop them here)" aria-label="Upload"
        onClick={() => setOpen((v) => !v)} data-testid={testId}>↥</button>
      {open && (
        <div className="ws-menu upload-menu" role="menu">
          <button className="ws-menu-item" role="menuitem" onClick={() => void go(false)} data-testid={testId ? `${testId}-files` : undefined}>Upload files…</button>
          <button className="ws-menu-item" role="menuitem" onClick={() => void go(true)} data-testid={testId ? `${testId}-folder` : undefined}>Upload folder…</button>
        </div>
      )}
    </span>
  );
}

/** Props that make an element a drop target for files from the desktop (the app's own drags are left alone). */
export function dropUpload(target: () => UploadTarget | null, after: (r: UploadResult) => void, onError: (msg: string) => void) {
  return {
    onDragOver: (e: React.DragEvent<HTMLElement>) => {
      if (!dragHasFiles(e) || !target()) return;
      e.preventDefault();
      e.stopPropagation();
      e.dataTransfer.dropEffect = "copy";
      e.currentTarget.classList.add("drop-target");
    },
    onDragLeave: (e: React.DragEvent<HTMLElement>) => {
      if (!e.currentTarget.contains(e.relatedTarget as Node)) e.currentTarget.classList.remove("drop-target");
    },
    onDrop: (e: React.DragEvent<HTMLElement>) => {
      e.currentTarget.classList.remove("drop-target");
      const t = target();
      if (!dragHasFiles(e) || !t) return;
      e.preventDefault();
      e.stopPropagation();
      const dt = e.dataTransfer;
      void filesFromDrop(dt).then((items) => uploadInto(t, items, after, onError));
    },
  };
}
