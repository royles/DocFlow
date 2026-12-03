import { useCallback, useEffect, useState } from "react"
import { api } from "../api"
import { Field, Icon } from "../components"

const ROLE_HELP = {
  ux: "Web app",
  api: "REST API",
  mcp: "MCP (agents)",
  admin: "Admin",
}

const when = (seconds) => (seconds ? new Date(seconds * 1000).toLocaleString() : "never")

export default function Access({ user }) {
  const auth = Boolean(user?.username)
  return (
    <main className="workspace narrow">
      <div className="section-head">
        <h1>Access</h1>
        <p>
          People sign in to the web app with a user name and password. Automation and agents use tokens: each token is for the
          REST API or MCP, acts as the user who made it, and can be revoked at any time. Questions asked with a token are
          recorded under that user.
        </p>
      </div>
      {auth ? (
        <>
          <Tokens user={user} />
          {user.roles.includes("admin") ? <Users me={user.username} /> : null}
          <Password />
        </>
      ) : (
        <p className="banner">Sign-in is turned off (DOCFLOW_AUTH=off), so there are no users or tokens.</p>
      )}
    </main>
  )
}

function Tokens({ user }) {
  const admin = user.roles.includes("admin")
  const [owner, setOwner] = useState("")
  const allowed = owner && admin ? ["mcp", "api"] : ["mcp", "api"].filter((item) => user.roles.includes(item))
  const [tokens, setTokens] = useState([])
  const [all, setAll] = useState(false)
  const [name, setName] = useState("")
  const [audience, setAudience] = useState(allowed.slice(0, 1))
  const [days, setDays] = useState(90)
  const [made, setMade] = useState(null)
  const [error, setError] = useState("")

  const load = useCallback(() => {
    api.tokens(all).then((reply) => setTokens(reply.tokens)).catch((err) => setError(err.message))
  }, [all])
  useEffect(load, [load])

  async function create(event) {
    event.preventDefault()
    setError("")
    try {
      setMade(await api.createToken({ name, audience, days: Number(days), username: owner || undefined }))
      setName("")
      load()
    } catch (err) {
      setError(err.message)
    }
  }

  async function revoke(id) {
    try {
      await api.revokeToken(id)
      load()
    } catch (err) {
      setError(err.message)
    }
  }

  const toggle = (item) => setAudience((current) => (current.includes(item) ? current.filter((x) => x !== item) : [...current, item]))
  const origin = window.location.origin

  return (
    <section className="panel">
      <h2>Tokens</h2>
      <p className="hint">
        MCP clients that support sign-in (OAuth) need no token: point them at <code>{origin}/mcp</code> and they open a sign-in
        page. For other clients and for automation, make a token here.
      </p>
      {allowed.length === 0 ? (
        <p className="hint">Your account has neither the api nor the mcp role, so it cannot have tokens.</p>
      ) : (
        <form onSubmit={create}>
          <div className="row">
            <Field label="Name">
              <input value={name} onChange={(e) => setName(e.target.value)} placeholder="Claude Desktop" maxLength={80} />
            </Field>
            <Field label="Expires after (days)">
              <input type="number" min={1} max={365} value={days} onChange={(e) => setDays(e.target.value)} />
            </Field>
            {admin ? (
              <Field label="For user" hint="Blank makes it for you. Admins can make tokens for service accounts.">
                <input value={owner} onChange={(e) => setOwner(e.target.value.trim())} placeholder={user.username} />
              </Field>
            ) : null}
          </div>
          <div className="row">
            {allowed.map((item) => (
              <label key={item} className="inline-check">
                <input type="checkbox" checked={audience.includes(item)} onChange={() => toggle(item)} /> {ROLE_HELP[item]}
              </label>
            ))}
            <button type="submit" disabled={audience.length === 0}>
              <Icon name="plus" /> Make token
            </button>
          </div>
        </form>
      )}
      {made ? <NewToken token={made} origin={origin} onClose={() => setMade(null)} /> : null}
      {error ? <p className="banner">{error}</p> : null}
      {user.roles.includes("admin") ? (
        <label className="inline-check">
          <input type="checkbox" checked={all} onChange={(e) => setAll(e.target.checked)} /> Show everyone’s tokens
        </label>
      ) : null}
      <table className="grid">
        <thead>
          <tr>
            <th>Name</th>
            {all ? <th>User</th> : null}
            <th>For</th>
            <th>Expires</th>
            <th>Last used</th>
            <th />
          </tr>
        </thead>
        <tbody>
          {tokens.map((token) => (
            <tr key={token.id}>
              <td>{token.kind === "access" ? `${token.client_name || "MCP client"} (signed in)` : token.name}</td>
              {all ? <td>{token.username}</td> : null}
              <td>{token.audience.join(", ")}</td>
              <td>{when(token.expires_at)}</td>
              <td>{when(token.last_used_at)}</td>
              <td>
                <button type="button" className="secondary small" onClick={() => revoke(token.id)}>
                  Revoke
                </button>
              </td>
            </tr>
          ))}
          {tokens.length === 0 ? (
            <tr>
              <td colSpan={all ? 6 : 5} className="muted">
                No tokens.
              </td>
            </tr>
          ) : null}
        </tbody>
      </table>
    </section>
  )
}

function NewToken({ token, origin, onClose }) {
  const mcp = token.audience.includes("mcp")
  return (
    <div className="new-token" role="status">
      <p>
        <strong>Copy this token now.</strong> It is not shown again.
      </p>
      <pre className="snippet-code">{token.token}</pre>
      {mcp ? (
        <>
          <p className="hint">MCP client configuration:</p>
          <pre className="snippet-code">{`{
  "mcpServers": {
    "docflow": {
      "url": "${origin}/mcp",
      "headers": { "Authorization": "Bearer ${token.token}" }
    }
  }
}`}</pre>
          <pre className="snippet-code">{`claude mcp add --transport http docflow ${origin}/mcp --header "Authorization: Bearer ${token.token}"`}</pre>
        </>
      ) : null}
      {token.audience.includes("api") ? (
        <pre className="snippet-code">{`curl -H "Authorization: Bearer ${token.token}" ${origin}/api/knowledge-bases`}</pre>
      ) : null}
      <button type="button" className="secondary" onClick={onClose}>
        Done
      </button>
    </div>
  )
}

function Users({ me }) {
  const [users, setUsers] = useState([])
  const [roles, setRoles] = useState([])
  const [form, setForm] = useState({ username: "", password: "", roles: ["ux"] })
  const [error, setError] = useState("")

  const load = useCallback(() => {
    api
      .users()
      .then((reply) => {
        setUsers(reply.users)
        setRoles(reply.roles)
      })
      .catch((err) => setError(err.message))
  }, [])
  useEffect(load, [load])

  async function run(action) {
    setError("")
    try {
      await action()
      load()
    } catch (err) {
      setError(err.message)
    }
  }

  const flip = (list, item) => (list.includes(item) ? list.filter((x) => x !== item) : [...list, item])

  return (
    <section className="panel">
      <h2>Users</h2>
      <p className="hint">Roles say where a user may connect: the web app, the REST API, MCP, and whether they are an admin.</p>
      {error ? <p className="banner">{error}</p> : null}
      <table className="grid">
        <thead>
          <tr>
            <th>User</th>
            {roles.map((role) => (
              <th key={role}>{ROLE_HELP[role] || role}</th>
            ))}
            <th>Last sign-in</th>
            <th />
          </tr>
        </thead>
        <tbody>
          {users.map((user) => (
            <tr key={user.username} className={user.disabled ? "muted" : ""}>
              <td>
                {user.username}
                {user.disabled ? " (disabled)" : ""}
              </td>
              {roles.map((role) => (
                <td key={role}>
                  <input
                    type="checkbox"
                    aria-label={`${user.username}: ${role}`}
                    checked={user.roles.includes(role)}
                    onChange={() => run(() => api.updateUser(user.username, { roles: flip(user.roles, role) }))}
                  />
                </td>
              ))}
              <td>{when(user.last_login_at)}</td>
              <td className="row">
                <button
                  type="button"
                  className="secondary small"
                  onClick={() => {
                    const password = window.prompt(`New password for ${user.username} (at least 10 characters)`)
                    if (password) run(() => api.updateUser(user.username, { password }))
                  }}
                >
                  Set password
                </button>
                {user.username !== me ? (
                  <>
                    <button type="button" className="secondary small" onClick={() => run(() => api.updateUser(user.username, { disabled: !user.disabled }))}>
                      {user.disabled ? "Enable" : "Disable"}
                    </button>
                    <button
                      type="button"
                      className="secondary small"
                      onClick={() => window.confirm(`Delete ${user.username} and their tokens?`) && run(() => api.deleteUser(user.username))}
                    >
                      Delete
                    </button>
                  </>
                ) : null}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <form
        onSubmit={(event) => {
          event.preventDefault()
          run(async () => {
            await api.createUser(form)
            setForm({ username: "", password: "", roles: ["ux"] })
          })
        }}
      >
        <h3>Add a user</h3>
        <div className="row">
          <Field label="User name" hint="Such as chris-royles. Answers and chats are recorded under this name.">
            <input value={form.username} onChange={(e) => setForm({ ...form, username: e.target.value })} required />
          </Field>
          <Field label="Password" hint="At least 10 characters. Leave blank for a service account that only uses tokens an admin makes for it.">
            <input type="password" value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} autoComplete="new-password" />
          </Field>
        </div>
        <div className="row">
          {roles.map((role) => (
            <label key={role} className="inline-check">
              <input type="checkbox" checked={form.roles.includes(role)} onChange={() => setForm({ ...form, roles: flip(form.roles, role) })} />{" "}
              {ROLE_HELP[role] || role}
            </label>
          ))}
          <button type="submit">
            <Icon name="plus" /> Add user
          </button>
        </div>
      </form>
    </section>
  )
}

function Password() {
  const [current, setCurrent] = useState("")
  const [next, setNext] = useState("")
  const [message, setMessage] = useState("")

  async function submit(event) {
    event.preventDefault()
    try {
      await api.changePassword(current, next)
      setMessage("Password changed. Sign in again with the new one.")
      setCurrent("")
      setNext("")
      window.dispatchEvent(new Event("docflow:signed-out"))
    } catch (err) {
      setMessage(err.message)
    }
  }

  return (
    <section className="panel">
      <h2>Change your password</h2>
      <form onSubmit={submit}>
        <div className="row">
          <Field label="Current password">
            <input type="password" value={current} onChange={(e) => setCurrent(e.target.value)} autoComplete="current-password" required />
          </Field>
          <Field label="New password" hint="At least 10 characters.">
            <input type="password" value={next} onChange={(e) => setNext(e.target.value)} autoComplete="new-password" required />
          </Field>
        </div>
        <button type="submit">Change password</button>
        {message ? <p className="hint">{message}</p> : null}
      </form>
    </section>
  )
}
