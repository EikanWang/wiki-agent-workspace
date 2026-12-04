import { cancelUpload, dismissUpload, useUploadProgress } from "../upload";
import { formatSize } from "./FileIcon";

/** The running upload: which file of how many, its progress; cancel. Then what came of it. */
export default function UploadHost() {
  const p = useUploadProgress();
  if (!p) return null;
  const pct = p.size ? Math.min(100, Math.round((p.loaded / p.size) * 100)) : 0;
  return (
    <div className={`upload-host ${p.done && p.failed ? "failed" : ""}`} role="status" data-testid="upload-progress" data-done={p.done ? "1" : "0"}>
      {p.done ? (
        <>
          <span data-testid="upload-result">Upload to {p.label}: {p.message}</span>
          <button className="icon-btn small" onClick={dismissUpload} aria-label="Close" data-testid="upload-dismiss">×</button>
        </>
      ) : (
        <>
          <span className="upload-what">Uploading to {p.label}: {p.index + 1} of {p.total} · <span className="mono">{p.name}</span> · {formatSize(p.loaded)} / {formatSize(p.size)}</span>
          <span className="upload-bar"><span style={{ width: `${pct}%` }} /></span>
          <button className="btn small" onClick={cancelUpload} data-testid="upload-cancel">Cancel</button>
        </>
      )}
    </div>
  );
}
