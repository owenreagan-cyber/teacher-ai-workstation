import { StrictMode } from "react";
import { createRoot } from "react-dom/client";

// IBM Plex, bundled into the app by Vite (latin subset): no font is ever fetched.
import "@fontsource/ibm-plex-sans/latin-400.css";
import "@fontsource/ibm-plex-sans/latin-500.css";
import "@fontsource/ibm-plex-sans/latin-600.css";
import "@fontsource/ibm-plex-mono/latin-400.css";
import "@fontsource/ibm-plex-mono/latin-500.css";

import { App } from "./App";
import { CompanionApp } from "./Companion";
import "./styles.css";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    {window.location.hash === "#companion" ? <CompanionApp /> : <App />}
  </StrictMode>,
);
