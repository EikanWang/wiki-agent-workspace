import React from "react";
import ReactDOM from "react-dom/client";
import App from "./App";
import { loadUiState, useUiStateGeneration } from "./uiState";
import "@xterm/xterm/css/xterm.css";
import "./styles.css";

/** App renders once the account's layout is loaded (uiState.ts), and afresh after a sign-in loads another. */
function Root() {
  const gen = useUiStateGeneration();
  if (gen === null) return <div className="loading-screen">Loading…</div>;
  return <App key={gen} />;
}

void loadUiState();

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <Root />
  </React.StrictMode>,
);
