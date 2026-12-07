import { useEffect, useLayoutEffect, useRef, useState } from "react"
import { api } from "../api"
import { Icon, RerankScore } from "../components"
import { Feedback, Scores } from "../quality"
import { Answer, Highlight, queryTerms } from "../lib/text"

const TOP_K = 5
let nextTurn = 0

// The saved chat to reopen for a knowledge base. "new" means the user left on an empty chat.
const rememberKey = (id) => `docflow:chat:${id}`

const fromServer = (turn) => ({ id: `saved-${turn.id}`, question: turn.question, status: "done", result: turn.result, interaction: turn.interaction })

function when(stamp) {
  return new Date(stamp).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" })
}

export default function Chat({ id, canEdit }) {
  const [kb, setKb] = useState(null)
  const [chatId, setChatId] = useState(null)
  const [chats, setChats] = useState([])
  const [turns, setTurns] = useState([])
  const [selected, setSelected] = useState(null)
  const [error, setError] = useState("")
  const [busy, setBusy] = useState(false)
  const active = useRef(null)
  const [loading, setLoading] = useState(true)
  const [history, setHistory] = useState(false)
  const [starters, setStarters] = useState({ status: "idle", questions: [], reason: "" })
  const end = useRef(null)

  async function openChat(chat) {
    const saved = await api.getConversation(chat)
    setChatId(chat)
    setTurns(saved.turns.map(fromServer))
    setSelected(null)
    localStorage.setItem(rememberKey(id), chat)
  }

  const refreshChats = () =>
    api
      .listConversations(id)
      .then((result) => {
        setChats(result.conversations)
        return result.conversations
      })
      .catch(() => [])

  useEffect(() => {
    let active = true
    localStorage.setItem("docflow:last-kb", id)
    async function load() {
      try {
        const [next, list] = await Promise.all([api.getKnowledgeBase(id), api.listConversations(id)])
        if (!active) return
        setKb(next)
        setChats(list.conversations)
        const remembered = localStorage.getItem(rememberKey(id))
        const target = remembered === "new" ? null : list.conversations.find((chat) => chat.id === remembered) || list.conversations[0]
        if (target) await openChat(target.id)
      } catch (err) {
        if (active) setError(err.message)
      } finally {
        if (active) setLoading(false)
      }
    }
    load()
    return () => {
      active = false
    }
  }, [id])

  useLayoutEffect(() => {
    end.current?.scrollIntoView({ block: "end" })
  }, [turns])

  const emptyChat = turns.length === 0 && Boolean(kb?.document_count) && Boolean(kb?.summary)
  useEffect(() => {
    if (!emptyChat) return undefined
    let active = true
    setStarters({ status: "loading", questions: [], reason: "" })
    api
      .starterQuestions(id)
      .then((reply) => active && setStarters({ status: "done", questions: reply.questions, reason: reply.reason }))
      .catch((err) => active && setStarters({ status: "done", questions: [], reason: err.message }))
    return () => {
      active = false
    }
  }, [id, emptyChat, kb?.summary])

  useEffect(() => {
    const onKey = (event) => event.key === "Escape" && setSelected(null)
    window.addEventListener("keydown", onKey)
    return () => window.removeEventListener("keydown", onKey)
  }, [])

  function stop() {
    const current = active.current
    if (!current) return
    api.stopQuestion(current.requestId).catch(() => {})
    current.controller.abort()
  }

  async function ask(question) {
    const turn = { id: ++nextTurn, question, status: "pending" }
    setTurns((current) => [...current, turn])
    setBusy(true)
    const requestId = crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random().toString(36).slice(2)}`
    const controller = new AbortController()
    active.current = { requestId, controller, turnId: turn.id }
    try {
      const result = await api.ask(id, { question, top_k: TOP_K, request_id: requestId, conversation_id: chatId || undefined }, controller.signal)
      update(turn.id, { status: "done", result })
      if (result.conversation_id) {
        setChatId(result.conversation_id)
        localStorage.setItem(rememberKey(id), result.conversation_id)
        refreshChats()
      }
    } catch (err) {
      if (controller.signal.aborted) update(turn.id, { status: "stopped" })
      else update(turn.id, { status: "error", error: err.message })
    } finally {
      if (active.current?.controller === controller) active.current = null
      setBusy(false)
    }
  }

  function update(turnId, changes) {
    setTurns((current) => current.map((turn) => (turn.id === turnId ? { ...turn, ...changes } : turn)))
  }

  function newChat() {
    setChatId(null)
    setTurns([])
    setSelected(null)
    setHistory(false)
    localStorage.setItem(rememberKey(id), "new")
  }

  async function removeChat(chat) {
    if (!window.confirm(`Delete this chat? ${chat.title}`)) return
    try {
      await api.deleteConversation(chat.id)
      if (chat.id === chatId) newChat()
      refreshChats()
    } catch (err) {
      setError(err.message)
    }
  }

  async function switchChat(chat) {
    setHistory(false)
    try {
      await openChat(chat.id)
    } catch (err) {
      setError(err.message)
    }
  }

  if (error && !kb) {
    return (
      <main className="chat">
        <div className="chat-main">
          <p className="banner">{error}</p>
        </div>
      </main>
    )
  }
  if (!kb || loading) return <main className="chat" />

  const open = selected ? turns.find((turn) => turn.id === selected.turnId) : null

  return (
    <main className={`chat${open ? " with-panel" : ""}`}>
      <div className="chat-main">
        <header className="chat-head">
          <div>
            <h1>{kb.name}</h1>
            <p>
              {kb.document_count} {kb.document_count === 1 ? "document" : "documents"}
            </p>
          </div>
          <div className="row">
            {chats.length ? (
              <div className="history-wrap">
                <button type="button" className="ghost" onClick={() => setHistory(!history)} aria-expanded={history}>
                  <Icon name="history" /> History
                </button>
                {history ? (
                  <>
                    <div className="history-backdrop" onClick={() => setHistory(false)} />
                    <ul className="history" aria-label="Saved chats">
                      {chats.map((chat) => (
                        <li key={chat.id} className={chat.id === chatId ? "current" : ""}>
                          <button type="button" className="open" onClick={() => switchChat(chat)}>
                            <span className="title">{chat.title}</span>
                            <small>
                              {when(chat.updated_at)} · {chat.turns} {chat.turns === 1 ? "question" : "questions"}
                            </small>
                          </button>
                          <button type="button" className="ghost icon" aria-label={`Delete chat: ${chat.title}`} onClick={() => removeChat(chat)}>
                            <Icon name="trash" size={14} />
                          </button>
                        </li>
                      ))}
                    </ul>
                  </>
                ) : null}
              </div>
            ) : null}
            {turns.length ? (
              <button type="button" className="ghost" onClick={newChat}>
                New chat
              </button>
            ) : null}
            {canEdit ? (
              <a className="button ghost" href={`#/kb/${id}/manage`}>
                <Icon name="gear" /> Manage
              </a>
            ) : null}
          </div>
        </header>

        <div className="thread">
          <div className="thread-inner">
            {turns.length === 0 ? <EmptyState kb={kb} canEdit={canEdit} starters={starters} onAsk={ask} /> : null}
            {turns.map((turn, index) => (
              <Turn
                key={turn.id}
                turn={turn}
                kbId={id}
                canEdit={canEdit}
                selected={selected?.turnId === turn.id ? selected.n : null}
                onSelect={(n) => setSelected({ turnId: turn.id, n })}
                onFollowup={index === turns.length - 1 && !busy ? ask : null}
              />
            ))}
            <div ref={end} />
          </div>
        </div>

        <Composer onSend={ask} onStop={stop} busy={busy} />
      </div>

      {open ? (
        <Passage
          turn={open}
          n={selected.n}
          onSelect={(n) => setSelected({ turnId: open.id, n })}
          onClose={() => setSelected(null)}
        />
      ) : null}
    </main>
  )
}

function EmptyState({ kb, canEdit, starters, onAsk }) {
  return (
    <div className="empty-state">
      <h2>{kb.document_count ? `Ask ${kb.name}` : "Add documents to get started"}</h2>
      {kb.document_count ? (
        <p>Short questions work best. Answers cite the passages they came from.</p>
      ) : (
        <p>
          This knowledge base is empty.{" "}
          {canEdit ? (
            <>
              <a href={`#/kb/${kb.id}/manage`}>Upload documents</a> or load the sample.
            </>
          ) : (
            "Ask its owner to add documents."
          )}
        </p>
      )}
      {kb.document_count ? <Starters starters={starters} onAsk={onAsk} /> : null}
    </div>
  )
}

function Starters({ starters, onAsk }) {
  if (starters.status === "loading") {
    return (
      <div className="starters">
        <p className="lead">Suggested questions</p>
        <p className="muted">Reading the knowledge base…</p>
      </div>
    )
  }
  if (!starters.questions.length) {
    return starters.reason ? <p className="hint starters-note">{starters.reason}</p> : null
  }
  return (
    <div className="starters">
      <p className="lead">Suggested questions</p>
      <ul>
        {starters.questions.map((question) => (
          <li key={question}>
            <button type="button" className="starter" onClick={() => onAsk(question)}>
              {question}
            </button>
          </li>
        ))}
      </ul>
    </div>
  )
}

function Composer({ onSend, onStop, busy }) {
  const [value, setValue] = useState("")
  const box = useRef(null)

  useEffect(() => {
    box.current?.focus()
  }, [busy])

  function resize() {
    const element = box.current
    if (!element) return
    element.style.height = "auto"
    element.style.height = `${Math.min(element.scrollHeight, 168)}px`
  }

  function submit() {
    const question = value.trim()
    if (!question || busy) return
    onSend(question)
    setValue("")
    requestAnimationFrame(resize)
  }

  function onKeyDown(event) {
    // Enter sends. Shift+Enter makes a new line. Enter while composing (IME) is left alone.
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault()
      submit()
    }
  }

  return (
    <div className="composer-wrap">
      <div className="composer">
        <textarea
          ref={box}
          rows={1}
          value={value}
          placeholder="Ask a question…"
          aria-label="Question"
          onChange={(event) => {
            setValue(event.target.value)
            resize()
          }}
          onKeyDown={onKeyDown}
          autoFocus
        />
        {busy && onStop ? (
          <button type="button" className="send stop" onClick={onStop} aria-label="Stop" title="Stop this answer">
            <Icon name="stop" />
          </button>
        ) : (
          <button type="button" className="send" onClick={submit} disabled={!value.trim() || busy} aria-label="Send">
            <Icon name="send" />
          </button>
        )}
      </div>
      <p className="keys">
        <kbd>Enter</kbd> to send · <kbd>Shift</kbd> + <kbd>Enter</kbd> for a new line
      </p>
    </div>
  )
}

const KIND_LABELS = { deeper: "Go deeper", clarify: "Be specific", related: "Related" }
const KIND_HINTS = {
  deeper: "More detail from the same passages",
  clarify: "A sharper version of the question, for when it was vague or the sources were incomplete",
  related: "A nearby topic from the same documents",
}

// Suggested next questions. They arrive with the background review of the answer, so
// this waits for them. A failure or a timeout only hides them.
function Followups({ interactionId, initial, pending, onPick }) {
  const [questions, setQuestions] = useState(Array.isArray(initial) ? initial : null)
  const [gaveUp, setGaveUp] = useState(false)

  useEffect(() => {
    if (questions || !pending) return undefined
    let active = true
    let tries = 0
    async function poll() {
      try {
        const next = await api.getInteraction(interactionId)
        if (!active) return
        if (Array.isArray(next.followups)) return setQuestions(next.followups)
      } catch {
        // keep trying
      }
      if (++tries >= 60) return active && setGaveUp(true)
      setTimeout(poll, 1500)
    }
    poll()
    return () => {
      active = false
    }
  }, [interactionId, pending])

  if (!questions) return pending && !gaveUp ? <p className="followups muted">Thinking of follow-up questions…</p> : null
  if (!questions.length) return null
  return (
    <div className="followups">
      <span className="followups-label">Follow-up questions</span>
      {questions.map((item) => (
        <button type="button" key={item.question} className="followup" onClick={() => onPick(item.question)} title={KIND_HINTS[item.kind]}>
          <small>{KIND_LABELS[item.kind] || KIND_LABELS.deeper}</small>
          {item.question}
        </button>
      ))}
    </div>
  )
}

function Turn({ turn, kbId, canEdit, selected, onSelect, onFollowup }) {
  const result = turn.result
  const citations = result?.citations || []
  const terms = queryTerms(turn.question)
  return (
    <article className="turn">
      <div className="question">{turn.question}</div>
      {turn.status === "pending" ? (
        <div className="thinking" aria-label="Searching">
          <span />
          <span />
          <span />
        </div>
      ) : null}
      {turn.status === "error" ? <p className="banner">{turn.error}</p> : null}
      {turn.status === "stopped" ? <p className="stopped-note">Stopped. Nothing from this question was saved.</p> : null}
      {result ? (
        <div className="reply">
          {result.mode === "llm" ? (
            <div className="answer">
              <Answer text={result.answer} count={citations.length} onCite={onSelect} selected={selected} />
            </div>
          ) : null}
          {result.mode === "empty" ? (
            <p className="muted">
              {result.answer}{" "}
              {canEdit && result.answer.includes("no documents") ? <a href={`#/kb/${kbId}/manage`}>Add documents</a> : null}
            </p>
          ) : null}
          {result.mode === "retrieval" ? <p className="lead">Closest passages</p> : null}
          {result.mode === "retrieval" ? (
            <div className="cards">
              {citations.map((item, index) => (
                <button
                  type="button"
                  key={index}
                  className={`passage-card${selected === index + 1 ? " active" : ""}`}
                  onClick={() => onSelect(index + 1)}
                >
                  <span className="source-label">
                    <b>{index + 1}</b> {item.filename} · {item.location ? `${item.location} · ` : ""}chunk {item.chunk_index}
                  </span>
                  <span className="snippet">
                    <Highlight text={item.text} terms={terms} />
                  </span>
                </button>
              ))}
            </div>
          ) : null}
          {result.mode === "llm" && citations.length ? (
            <div className="sources">
              {citations.map((item, index) => (
                <button
                  type="button"
                  key={index}
                  className={`source${selected === index + 1 ? " active" : ""}`}
                  onClick={() => onSelect(index + 1)}
                  title={`${item.filename}, ${item.location ? `${item.location}, ` : ""}chunk ${item.chunk_index}`}
                >
                  <b>{index + 1}</b>
                  <span>
                    {item.filename}
                    {item.location ? <small> · {item.location}</small> : null}
                  </span>
                </button>
              ))}
            </div>
          ) : null}
          {result.mode === "empty" ? null : <Provenance result={result} />}
          {result.interaction_id ? (
            <div className="review">
              <Feedback interactionId={result.interaction_id} initial={turn.interaction} />
              {result.mode === "llm" ? (
                <Scores interactionId={result.interaction_id} auto={result.scoring} initial={turn.interaction} />
              ) : null}
            </div>
          ) : null}
          {onFollowup && result.mode === "llm" && result.interaction_id ? (
            <Followups
              interactionId={result.interaction_id}
              initial={turn.interaction?.followups}
              pending={result.suggesting}
              onPick={onFollowup}
            />
          ) : null}
        </div>
      ) : null}
    </article>
  )
}

function Provenance({ result }) {
  const parts = []
  if (result.mode === "llm") parts.push(result.llm.model)
  if (result.mode === "retrieval") parts.push("Retrieval only")
  if (result.rerank?.error) parts.push(`re-rank by ${result.rerank.model} failed, vector order kept`)
  else if (result.rerank) parts.push(`re-ranked by ${result.rerank.model}`)
  if (result.citations.length) parts.push(`${result.citations.length} ${result.citations.length === 1 ? "passage" : "passages"}`)
  if (Number.isFinite(result.elapsed_ms)) parts.push(`${(result.elapsed_ms / 1000).toFixed(1)}s`)
  if (!parts.length) return null
  return (
    <p className="prov">
      {parts.join(" · ")}
      {result.mode === "retrieval" ? (
        <>
          {" "}
          · <a href="#/models">Set an LLM</a> for written answers
        </>
      ) : null}
    </p>
  )
}

function Passage({ turn, n, onSelect, onClose }) {
  const citations = turn.result.citations
  const item = citations[n - 1]
  const terms = queryTerms(turn.question)
  const score =
    item.rerank_score !== undefined ? (
      <RerankScore citations={citations} index={n - 1} model={turn.result.rerank?.model} />
    ) : (
      `similarity ${item.score}`
    )
  return (
    <aside className="passage" aria-label="Source passage">
      <header>
        <div>
          <p className="source-label">
            <b>{n}</b> of {citations.length}
          </p>
          <h2>{item.filename}</h2>
          {item.source_url ? (
            <p className="muted">
              <a className="source-link" href={item.source_url} target="_blank" rel="noreferrer noopener">
                {item.source_url}
              </a>
            </p>
          ) : null}
          <p className="muted">
            {item.location ? `${item.location} · ` : ""}Chunk {item.chunk_index} · {score}
          </p>
        </div>
        <button type="button" className="ghost icon" onClick={onClose} aria-label="Close source">
          <Icon name="close" />
        </button>
      </header>
      <div className="passage-body">
        <Highlight text={item.text} terms={terms} />
      </div>
      <footer>
        <button type="button" className="ghost" onClick={() => onSelect(n - 1)} disabled={n <= 1}>
          <Icon name="chevronLeft" /> Previous
        </button>
        <button type="button" className="ghost" onClick={() => onSelect(n + 1)} disabled={n >= citations.length}>
          Next <Icon name="chevronRight" />
        </button>
      </footer>
    </aside>
  )
}
