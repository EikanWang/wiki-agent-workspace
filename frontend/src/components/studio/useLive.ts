import { useEffect, useState } from "react";
import { sget, spost } from "../agentStudioApi";

interface LiveOpts { live: boolean; providers: string[]; choices: string[]; behaviour?: Record<string, string>; provider: string }
const changed = "studio-live-changed";

export async function setHostLive(live: boolean) {
  const result = await spost<{ live: boolean }>("/live", { live });
  window.dispatchEvent(new CustomEvent(changed, { detail: result.live }));
}

export function useLive(base: string) {
  const [options, setOptions] = useState<LiveOpts | null>(null);
  useEffect(() => {
    let generation = 0;
    const refresh = () => {
      const id = ++generation;
      sget<LiveOpts>(`${base}/live`).then((value) => {
        if (id === generation) setOptions(value);
      }).catch(() => { if (id === generation) setOptions(null); });
    };
    const update = (event: Event) => {
      const live = (event as CustomEvent<boolean>).detail;
      setOptions((current) => current && { ...current, live });
      refresh();
    };
    refresh();
    window.addEventListener(changed, update);
    window.addEventListener("focus", refresh);
    return () => {
      generation++;
      window.removeEventListener(changed, update);
      window.removeEventListener("focus", refresh);
    };
  }, [base]);
  return options;
}
