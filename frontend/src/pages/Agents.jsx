import { useEffect, useState } from "react"
import { api } from "../api"
import Peers from "../Peers"

export default function Agents() {
  const [agent, setAgent] = useState(null)
  const [error, setError] = useState("")

  useEffect(() => {
    api
      .agent()
      .then(setAgent)
      .catch((err) => setError(err.message))
  }, [])

  return (
    <main className="workspace narrow">
      <div className="section-head">
        <h1>Agents</h1>
        <p>Model agents can call DocFlow over MCP and get the same grounded answers as this app.</p>
      </div>
      {error ? <p className="banner">{error}</p> : null}
      {agent ? (
        <section className="panel">
          <p>
            Endpoint <code>{agent.mcp_path}</code> on this application’s URL ({agent.transport}).
          </p>
          <ul className="tools">
            {agent.tools.map((tool) => (
              <li key={tool.name}>
                <code>{tool.name}</code>
                <span>{tool.description}</span>
              </li>
            ))}
          </ul>
          <pre className="snippet-code">{`{
  "mcpServers": {
    "docflow": { "url": "${window.location.origin}${agent.mcp_path}" }
  }
}`}</pre>
          <p className="hint">
            Every MCP request carries a user. Clients that support MCP sign-in (OAuth) open a sign-in page the first time they
            connect; others send a token from the <a href="#/access">Access</a> page as <code>Authorization: Bearer …</code>.
            Answers are then recorded under that user.
          </p>
          <p className="hint">
            On Cloudera AI, set the application to allow unauthenticated access so external agents can reach it; DocFlow then
            does the sign-in itself. If the host name is rejected, add it under Allowed hosts for /mcp on the Advanced page.
          </p>
        </section>
      ) : null}
      <Peers />
    </main>
  )
}
