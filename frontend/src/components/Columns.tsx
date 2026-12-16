import type React from "react";
import { usePersistentState } from "../persist";
import { FoldStrip, Splitter, usePane } from "./Split";

/** The list ┃ material ┃ discussions columns of Repo Insights, AI Radar and the To-do list: the list is resizable and
 * foldable, and every bar can fold the panel on either side of it (like the other pages). `scope` names where the
 * list's width and the folds are remembered ("insights": Repo Insights and AI Radar share them). */
export function useColumns(scope = "insights") {
  const list = usePane(`${scope}.list`, 300, 180, 700);
  const [mainFolded, setMainFolded] = usePersistentState(`${scope}.mainFolded`, false);
  return { list, mainFolded, setMainFolded };
}

export function Columns({ cols, list, main, panel, mainLabel, panelShown }: {
  cols: ReturnType<typeof useColumns>; list: React.ReactNode; main: React.ReactNode; panel: React.ReactNode; mainLabel: string; panelShown: boolean;
}) {
  const mainFolded = cols.mainFolded && (!cols.list.folded || panelShown);
  return (
    <>
      {!cols.list.folded && <div className={`insights-list ${mainFolded && !panelShown ? "wide" : ""}`} style={mainFolded && !panelShown ? undefined : { width: cols.list.size }}>{list}</div>}
      {!mainFolded && <Splitter dir="x" side="before" pane={cols.list} label="list" testId="insights-list-splitter"
        other={{ label: mainLabel, onFold: () => cols.setMainFolded(true) }} />}
      {mainFolded ? <FoldStrip label={mainLabel[0].toUpperCase() + mainLabel.slice(1)} onShow={() => cols.setMainFolded(false)} side={cols.list.folded ? "left" : "right"} testId="insights-main-unfold" />
        : main}
      {panel}
    </>
  );
}
