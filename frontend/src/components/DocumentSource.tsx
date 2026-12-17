import { useState } from "react";

export const documentFormats = new Map([
  ["text/markdown", "Markdown (.md)"], ["text/html", "HTML"],
  ["application/xml", "XML"], ["application/json", "JSON"], ["text/plain", "Plain text"],
]);

// Advisory only: keep source intact, including whitespace, duplicate keys and large numbers.
function syntaxHint(media: string, text: string) {
  if (media === "application/json") {
    try { JSON.parse(text); } catch { return "Invalid JSON. Check the quotes, commas and brackets."; }
  }
  if (media === "application/xml" || media === "text/xml") {
    const xml = new DOMParser().parseFromString(text, "application/xml");
    if (xml.querySelector("parsererror")) return "Invalid XML. Check the root element and matching tags.";
  }
  return "";
}

export function DocumentSource({ media, text, onChange, test, label, port }: {
  media: string; text: string; onChange: (text: string) => void; test: string; label: string; port?: string;
}) {
  const [checked, setChecked] = useState<{ media: string; text: string; hint: string }>();
  const hint = checked?.media === media && checked.text === text ? checked.hint : "";
  return <span className="dat-doc">
    <textarea rows={5} value={text} aria-label={label} data-testid={test} data-port={port}
      spellCheck={false} onChange={(e) => onChange(e.target.value)}
      onBlur={() => setChecked({ media, text, hint: syntaxHint(media, text) })} />
    {hint && <span className="small" role="status">{hint}</span>}
  </span>;
}
