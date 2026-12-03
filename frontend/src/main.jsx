import { StrictMode } from "react"
import { createRoot } from "react-dom/client"
import App from "./App"
import "./styles.css"

// Browser state saved before the rename used "ragflow:" keys.
try {
  for (const key of Object.keys(localStorage)) {
    if (key.startsWith("ragflow:")) {
      const renamed = `docflow:${key.slice("ragflow:".length)}`
      if (localStorage.getItem(renamed) === null) localStorage.setItem(renamed, localStorage.getItem(key))
      localStorage.removeItem(key)
    }
  }
} catch {
  // Storage can be unavailable (private mode, blocked cookies).
}

createRoot(document.getElementById("root")).render(
  <StrictMode>
    <App />
  </StrictMode>,
)
