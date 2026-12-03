import { useState } from "react"
import { api } from "./api"

async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text)
    return true
  } catch {
    return false // clipboard needs a secure context
  }
}

function CopyButton({ text, label = "Copy" }) {
  const [state, setState] = useState("")
  async function onCopy() {
    setState((await copyText(text)) ? "Copied" : "Select and copy")
    setTimeout(() => setState(""), 2000)
  }
  return (
    <button type="button" className="ghost" onClick={onCopy}>
      {state || label}
    </button>
  )
}

// Where to reach the app's API reference and MCP endpoint, for the signed-in user.
export default function Connect({ app, user, auth }) {
  const origin = window.location.origin
  const mcpUrl = `${origin}/mcp`
  const name = app.toLowerCase()
  const canToken = Boolean(auth && user?.roles?.includes("mcp"))
  const [made, setMade] = useState(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState("")

  async function makeToken() {
    setBusy(true)
    setError("")
    try {
      setMade(await api.createToken({ name: `Cursor (${new Date().toISOString().slice(0, 10)})`, audience: ["mcp"], days: 90 }))
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  const config = (token) => ({ url: mcpUrl, ...(token ? { headers: { Authorization: `Bearer ${token}` } } : {}) })
  const deeplink = (token) =>
    `cursor://anysphere.cursor-deeplink/mcp/install?name=${encodeURIComponent(name)}&config=${encodeURIComponent(btoa(JSON.stringify(config(token))))}`
  const snippet = (token) => JSON.stringify({ mcpServers: { [name]: config(token) } }, null, 2)

  return (
    <section className="panel connect">
      <h2>Connect</h2>
      <div className="setting">
        <div className="setting-head">
          <strong>API reference</strong>
          <a href="/docs" target="_blank" rel="noreferrer">
            <code>{origin}/docs</code>
          </a>
        </div>
        <p className="hint">
          Opens the interactive API reference. {auth ? "You are signed in, so it works as you, with no token." : "Sign-in is off, so no token is needed."}{" "}
          External scripts send <code>Authorization: Bearer &lt;api token&gt;</code>; use Authorize on that page to try one.
        </p>
      </div>
      <div className="setting">
        <div className="setting-head">
          <strong>MCP endpoint</strong>
          <span className="row">
            <code>{mcpUrl}</code>
            <CopyButton text={mcpUrl} label="Copy URL" />
          </span>
        </div>
        <p className="hint">
          MCP clients are not browsers, so this address is not a page to open. Clients that support sign-in (Cursor, Claude) only need
          the URL and open a sign-in page as you. For any other client, make a token for your account below.
        </p>
        {canToken ? (
          <div className="row">
            <button type="button" className="secondary" onClick={makeToken} disabled={busy}>
              {busy ? "Making…" : "Make an MCP token for me"}
            </button>
          </div>
        ) : auth ? (
          <p className="hint">Your account does not have the mcp role, so it cannot connect to MCP.</p>
        ) : (
          <>
            <pre className="snippet-code">{snippet("")}</pre>
            <div className="row">
              <CopyButton text={snippet("")} label="Copy config" />
              <a className="button secondary" href={deeplink("")}>
                Add to Cursor
              </a>
            </div>
          </>
        )}
        {error ? <p className="banner">{error}</p> : null}
        {made ? (
          <div className="new-token" role="status">
            <p>
              <strong>Copy this now.</strong> The token is not shown again. It acts as you and can be revoked on the Access page.
            </p>
            <pre className="snippet-code">{snippet(made.token)}</pre>
            <pre className="snippet-code">{`claude mcp add --transport http ${name} ${mcpUrl} --header "Authorization: Bearer ${made.token}"`}</pre>
            <div className="row">
              <CopyButton text={snippet(made.token)} label="Copy config" />
              <a className="button secondary" href={deeplink(made.token)}>
                Add to Cursor
              </a>
              <button type="button" className="ghost" onClick={() => setMade(null)}>
                Done
              </button>
            </div>
          </div>
        ) : null}
      </div>
    </section>
  )
}
