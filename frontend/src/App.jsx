import { useCallback, useEffect, useState } from "react"
import { api, setCsrf } from "./api"
import { Icon } from "./components"
import Access from "./pages/Access"
import Agents from "./pages/Agents"
import Advanced from "./pages/Advanced"
import Chat from "./pages/Chat"
import Google from "./pages/Google"
import Login from "./pages/Login"
import Manage from "./pages/Manage"
import Models from "./pages/Models"
import NewKnowledgeBase from "./pages/NewKnowledgeBase"
import Quality from "./pages/Quality"

function readRoute() {
  const hash = (window.location.hash.replace(/^#/, "") || "/").split("?")[0]
  const manage = hash.match(/^\/kb\/([^/]+)\/manage$/)
  if (manage) return { name: "manage", id: decodeURIComponent(manage[1]) }
  const chat = hash.match(/^\/kb\/([^/]+)$/)
  if (chat) return { name: "chat", id: decodeURIComponent(chat[1]) }
  if (hash === "/new") return { name: "new" }
  if (hash === "/models") return { name: "models" }
  if (hash === "/agents") return { name: "agents" }
  if (hash === "/quality") return { name: "quality" }
  if (hash === "/google") return { name: "google" }
  if (hash === "/advanced") return { name: "advanced" }
  if (hash === "/access") return { name: "access" }
  return { name: "home" }
}

export default function App() {
  const [session, setSession] = useState(null)

  const adopt = useCallback((reply) => {
    setCsrf(reply?.csrf)
    setSession(reply)
  }, [])

  useEffect(() => {
    api
      .session()
      .then(adopt)
      .catch(() => adopt({ auth: true, user: null }))
    const signedOut = () => adopt({ auth: true, user: null })
    window.addEventListener("docflow:signed-out", signedOut)
    return () => window.removeEventListener("docflow:signed-out", signedOut)
  }, [adopt])

  if (session === null) return null
  if (session.auth && !session.user) return <Login onSignedIn={adopt} />
  return <Workspace user={session.user} auth={session.auth} onSignOut={() => api.logout().finally(() => adopt({ auth: true, user: null }))} />
}

function Workspace({ user, auth, onSignOut }) {
  const [route, setRoute] = useState(readRoute)
  const [bases, setBases] = useState([])
  const [loaded, setLoaded] = useState(false)
  const admin = user.roles.includes("admin")

  const refresh = useCallback(
    () =>
      api
        .listKnowledgeBases()
        .then((result) => setBases(result.knowledge_bases))
        .catch(() => {})
        .finally(() => setLoaded(true)),
    [],
  )

  useEffect(() => {
    refresh()
    const onChange = () => setRoute(readRoute())
    window.addEventListener("hashchange", onChange)
    return () => window.removeEventListener("hashchange", onChange)
  }, [refresh])

  useEffect(() => {
    if (route.name !== "home" || !loaded || bases.length === 0) return
    const last = localStorage.getItem("docflow:last-kb")
    const target = bases.find((item) => item.id === last) || bases[0]
    window.location.replace(`#/kb/${target.id}`)
  }, [route, loaded, bases])

  const activeKb = route.name === "chat" || route.name === "manage" ? route.id : null
  const foot = [
    admin ? ["quality", "gauge", "Quality"] : null,
    admin ? ["models", "cpu", "Models"] : null,
    admin ? ["google", "drive", "Google Drive"] : null,
    admin ? ["advanced", "sliders", "Advanced"] : null,
    ["agents", "plug", "Agents (MCP)"],
    ["access", "gear", "Access"],
  ].filter(Boolean)

  return (
    <div className="app">
      <aside className="sidebar">
        <a className="brand" href="#/">
          <img className="logo" src="favicon.svg" alt="" />
          DocFlow
        </a>
        <a className="button new" href="#/new">
          <Icon name="plus" /> New knowledge base
        </a>
        <p className="label">Knowledge bases</p>
        <nav className="kb-list" aria-label="Knowledge bases">
          {bases.map((item) => (
            <a key={item.id} href={`#/kb/${item.id}`} aria-current={item.id === activeKb ? "page" : undefined} title={auth ? `${item.visibility === "public" ? "Public" : "Private"}, owned by ${item.owner}` : undefined}>
              <Icon name="book" size={15} />
              <span>{item.name}</span>
              {item.visibility === "public" ? (
                <span className="shared" title={`Public, owned by ${item.owner}`}>
                  <Icon name="globe" size={12} />
                </span>
              ) : null}
              <small>{item.document_count}</small>
            </a>
          ))}
          {loaded && bases.length === 0 ? <p className="muted small-note">None yet</p> : null}
        </nav>
        <nav className="foot" aria-label="Settings">
          {foot.map(([name, icon, label]) => (
            <a key={name} href={`#/${name}`} aria-current={route.name === name ? "page" : undefined}>
              <Icon name={icon} size={15} />
              <span>{label}</span>
            </a>
          ))}
          {auth ? (
            <button type="button" className="signout" onClick={onSignOut} title="Sign out">
              <span>{user.username}</span>
              <small>Sign out</small>
            </button>
          ) : null}
        </nav>
      </aside>
      <div className="stage">
        {route.name === "chat" ? <Chat key={route.id} id={route.id} canEdit={Boolean(bases.find((item) => item.id === route.id)?.can_edit)} /> : null}
        {route.name === "manage" ? (
          <div className="page">
            <Manage key={route.id} id={route.id} user={user} admin={admin} onChange={refresh} />
          </div>
        ) : null}
        {route.name === "new" ? (
          <div className="page">
            <NewKnowledgeBase auth={auth} onChange={refresh} />
          </div>
        ) : null}
        {route.name === "models" && admin ? (
          <div className="page">
            <Models />
          </div>
        ) : null}
        {route.name === "quality" && admin ? (
          <div className="page">
            <Quality bases={bases} />
          </div>
        ) : null}
        {route.name === "google" && admin ? (
          <div className="page">
            <Google />
          </div>
        ) : null}
        {route.name === "advanced" && admin ? (
          <div className="page">
            <Advanced user={user} auth={auth} />
          </div>
        ) : null}
        {route.name === "agents" ? (
          <div className="page">
            <Agents />
          </div>
        ) : null}
        {route.name === "access" ? (
          <div className="page">
            <Access user={user} />
          </div>
        ) : null}
        {route.name === "home" && loaded && bases.length === 0 ? (
          <div className="page">
            <NewKnowledgeBase welcome auth={auth} onChange={refresh} />
          </div>
        ) : null}
      </div>
    </div>
  )
}
