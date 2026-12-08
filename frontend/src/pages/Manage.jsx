import { useEffect, useState } from "react"
import AddSource from "../AddSource"
import DrivePicker from "../DrivePicker"
import { api } from "../api"
import { Field, Icon, Sharing, SharingBadge } from "../components"
import ChunkPreview from "./ChunkPreview"

export default function Manage({ id, user, admin, onChange }) {
  const [catalog, setCatalog] = useState(null)
  const [kb, setKb] = useState(null)
  const [documents, setDocuments] = useState([])
  const [form, setForm] = useState(null)
  const [error, setError] = useState("")
  const [notice, setNotice] = useState("")
  const [busy, setBusy] = useState("")
  const [uploads, setUploads] = useState([])
  const [picking, setPicking] = useState(false)
  const [adding, setAdding] = useState(false)
  const [dragging, setDragging] = useState(false)
  const [users, setUsers] = useState(null)

  async function reload() {
    const [nextKb, nextDocs, nextCatalog] = await Promise.all([
      api.getKnowledgeBase(id),
      api.listDocuments(id),
      api.catalog(),
    ])
    setKb(nextKb)
    setDocuments(nextDocs.documents)
    setCatalog(nextCatalog)
    setForm({
      name: nextKb.name,
      description: nextKb.description,
      chunk_size: nextKb.chunk_size,
      chunk_overlap: nextKb.chunk_overlap,
      nn_algorithm: nextKb.nn_algorithm,
      visibility: nextKb.visibility,
      owner: nextKb.owner,
    })
  }

  useEffect(() => {
    if (admin && user?.username) api.users().then((reply) => setUsers(reply.users)).catch(() => setUsers(null))
  }, [admin, user])

  useEffect(() => {
    let active = true
    reload().catch((err) => active && setError(err.message))
    return () => {
      active = false
    }
  }, [id])

  function update(event) {
    const { name, value } = event.target
    setForm((current) => ({ ...current, [name]: value }))
  }

  async function run(label, work) {
    setBusy(label)
    setError("")
    setNotice("")
    try {
      await work()
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy("")
    }
  }

  async function refreshDocuments() {
    setDocuments((await api.listDocuments(id)).documents)
    setKb(await api.getKnowledgeBase(id))
    onChange()
  }

  const onSave = (event) => {
    event.preventDefault()
    run("save", async () => {
      const { owner, name, description, ...rest } = form
      const saved = await api.updateKnowledgeBase(id, {
        ...rest,
        ...(users ? { owner } : {}),
        chunk_size: Number(form.chunk_size),
        chunk_overlap: Number(form.chunk_overlap),
      })
      setKb(saved)
      onChange()
      setNotice("Saved. Chunk settings apply to the next upload.")
    })
  }

  const onSaveDetails = (event) => {
    event.preventDefault()
    run("details", async () => {
      const saved = await api.updateKnowledgeBase(id, { name: form.name.trim(), description: form.description.trim() })
      setKb(saved)
      setForm((current) => ({ ...current, name: saved.name, description: saved.description }))
      onChange()
      setNotice("Name and description saved.")
    })
  }

  const detailsChanged = form && kb && (form.name.trim() !== kb.name || form.description.trim() !== kb.description)

  const onDeleteBase = () => {
    if (!window.confirm(`Delete ${kb.name}? Documents and vectors are removed.`)) return
    run("delete-base", async () => {
      await api.deleteKnowledgeBase(id)
      onChange()
      window.location.hash = "#/"
    })
  }

  function patchUpload(key, changes) {
    setUploads((current) => current.map((item) => (item.key === key ? { ...item, ...changes } : item)))
  }

  // A few files go up and index at once. A bad file fails on its own row.
  async function runBatch(items) {
    if (!items.length) return
    const batch = items.map((item) => ({ ...item, key: ++uploadKey, uploadId: newUploadId(), status: "queued", sent: 0 }))
    setUploads(batch)
    setBusy("upload")
    setError("")
    setNotice("")
    let next = 0
    async function worker() {
      while (next < batch.length) {
        const item = batch[next++]
        patchUpload(item.key, { status: "uploading" })
        // While the server indexes, ask it how far it has got: chunks made, embedded, and stored.
        const timer = setInterval(async () => {
          try {
            const index = await api.getUpload(item.uploadId)
            patchUpload(item.key, { index })
          } catch {
            // not started yet, or the server is busy
          }
        }, 500)
        try {
          const row = await item.task((sent) => patchUpload(item.key, { sent, status: sent >= 1 ? "indexing" : "uploading" }), item.uploadId)
          clearInterval(timer)
          patchUpload(item.key, { status: "done", sent: 1, chunks: row.chunk_count, index: null })
          await refreshDocuments()
        } catch (err) {
          clearInterval(timer)
          patchUpload(item.key, { status: "failed", message: err.message, index: null })
        }
      }
    }
    await Promise.all(Array.from({ length: Math.min(UPLOAD_PARALLEL, batch.length) }, worker))
    setBusy("")
  }

  const uploadFiles = (files) =>
    runBatch(files.map((file) => ({ name: file.name, task: (progress, uploadId) => api.uploadDocument(id, file, progress, uploadId) })))

  const importFromDrive = (files) => {
    setPicking(false)
    runBatch(
      files.map((file) => ({
        name: file.name,
        task: (progress, uploadId) => {
          progress(1)
          return api.importDriveFile(id, file.id, uploadId)
        },
      })),
    )
  }

  const addUrls = (urls) => {
    setAdding(false)
    runBatch(
      urls.map((url) => ({
        name: url,
        task: (progress, uploadId) => {
          progress(1)
          return api.importUrl(id, url, uploadId)
        },
      })),
    )
  }

  const addText = ({ title, text }) => {
    setAdding(false)
    runBatch([
      {
        name: title || "Pasted text",
        task: (progress, uploadId) => {
          progress(1)
          return api.importText(id, title, text, uploadId)
        },
      },
    ])
  }

  const onUpload = (event) => {
    const files = [...(event.target.files || [])]
    event.target.value = ""
    uploadFiles(files)
  }

  const onDrop = (event) => {
    event.preventDefault()
    setDragging(false)
    if (busy) return
    uploadFiles([...event.dataTransfer.files])
  }

  const onSample = () =>
    run("sample", async () => {
      await api.loadSample(id)
      await refreshDocuments()
    })

  const onDeleteDocument = (documentId) =>
    run("delete-doc", async () => {
      await api.deleteDocument(id, documentId)
      await refreshDocuments()
    })

  if (!kb || !form || !catalog) {
    return <main className="single">{error ? <p className="banner">{error}</p> : <p className="muted">Loading…</p>}</main>
  }

  if (!kb.can_edit) {
    return (
      <main className="workspace narrow">
        <div className="section-head">
          <h1>{kb.name}</h1>
          <p>
            This knowledge base belongs to {kb.owner}. Only its owner or an admin can change it. <a href={`#/kb/${id}`}>Back to chat</a>
          </p>
        </div>
      </main>
    )
  }

  return (
    <main className="workspace">
      <div className="section-head">
        <p className="crumb">
          <a href={`#/kb/${id}`}>
            <Icon name="chevronLeft" size={14} /> Back to chat
          </a>
        </p>
        <h1>{kb.name}</h1>
        <p className="meta">
          {user?.username ? <SharingBadge item={kb} me={user.username} /> : null} {kb.distance} · {kb.nn_algorithm} · {kb.embed_model} ·{" "}
          {kb.embed_dim} dimensions
        </p>
      </div>
      {error ? <p className="banner">{error}</p> : null}
      {notice ? <p className="notice">{notice}</p> : null}

      <form className="panel details" onSubmit={onSaveDetails}>
        <h2>Details</h2>
        <Field label="Name">
          <input name="name" value={form.name} onChange={update} required maxLength={80} />
        </Field>
        <Field label="Description">
          <textarea name="description" value={form.description} onChange={update} rows={2} maxLength={500} />
        </Field>
        <div className="row">
          <button type="submit" disabled={busy === "details" || !detailsChanged || !form.name.trim()}>
            {busy === "details" ? "Saving…" : "Save details"}
          </button>
        </div>
      </form>

      <section
        className={`panel${dragging ? " dragging" : ""}`}
        onDragOver={(event) => {
          event.preventDefault()
          setDragging(true)
        }}
        onDragLeave={(event) => !event.currentTarget.contains(event.relatedTarget) && setDragging(false)}
        onDrop={onDrop}
      >
        <h2>Documents</h2>
        <div className="row">
          <label className="file button">
            <input type="file" multiple accept=".txt,.md,.markdown,.csv,.pdf,.docx,.html,.htm" onChange={onUpload} disabled={busy === "upload"} />
            {busy === "upload" ? "Uploading…" : "Upload"}
          </label>
          {admin ? (
            <button type="button" className="secondary" onClick={() => setPicking(true)} disabled={busy === "upload"}>
              <Icon name="drive" size={15} /> Google Drive
            </button>
          ) : null}
          <button type="button" className="secondary" onClick={() => setAdding(!adding)} disabled={busy === "upload"} aria-expanded={adding}>
            Web address or text
          </button>
          <button type="button" className="secondary" onClick={onSample} disabled={busy === "sample"}>
            {busy === "sample" ? "Indexing…" : "Load sample"}
          </button>
        </div>
        <p className="hint">Select or drop several files at once. Text, Markdown, CSV, PDF, DOCX, and HTML. New files use the chunk size saved below.</p>
        {adding ? <AddSource onClose={() => setAdding(false)} onUrls={addUrls} onText={addText} /> : null}
        {picking ? <DrivePicker onClose={() => setPicking(false)} onImport={importFromDrive} /> : null}
        {uploads.length ? <UploadTracker uploads={uploads} busy={busy === "upload"} onClear={() => setUploads([])} /> : null}
        {documents.length === 0 ? (
          <p className="empty">Nothing uploaded yet.</p>
        ) : (
          <DocumentSummary kb={kb} documents={documents} />
        )}
        {documents.length === 0 ? null : (
          <ul className="docs">
            {documents.map((doc) => (
              <li key={doc.id}>
                <div>
                  <strong>{doc.title || doc.filename}</strong>
                  {doc.brief ? <span className="doc-brief">{doc.brief}</span> : null}
                  <span className="doc-ref">
                    {doc.source_url ? (
                      <a className="source-link" href={doc.source_url} target="_blank" rel="noreferrer noopener">
                        {doc.reference || doc.source_url}
                      </a>
                    ) : (
                      doc.reference || doc.filename
                    )}
                  </span>
                  <small>{doc.chunk_count} {doc.chunk_count === 1 ? "chunk" : "chunks"}</small>
                </div>
                <button type="button" className="danger" onClick={() => onDeleteDocument(doc.id)} disabled={busy === "delete-doc"}>
                  Remove
                </button>
              </li>
            ))}
          </ul>
        )}
      </section>

      <form className="panel settings" onSubmit={onSave}>
        <h2>Settings</h2>
        <p className="hint">
          Chunk size and overlap apply to the next upload. Distance and the embedding model stay as they were when the
          base was created.
        </p>
        <div className="with-preview">
          <div className="config">
          <Field label="Nearest neighbour" hint="Used on the next question. Exact scan applies when this base uses a Qdrant server.">
            <select name="nn_algorithm" value={form.nn_algorithm} onChange={update}>
              {catalog.nn_algorithms.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.label}
                </option>
              ))}
            </select>
          </Field>
          <div className="split">
            <Field label="Chunk size">
              <input name="chunk_size" type="number" min={100} max={8000} value={form.chunk_size} onChange={update} />
            </Field>
            <Field label="Overlap">
              <input name="chunk_overlap" type="number" min={0} value={form.chunk_overlap} onChange={update} />
            </Field>
          </div>
          {user?.username ? (
            <Sharing
              noun="knowledge base"
              value={form.visibility}
              onChange={(visibility) => setForm((current) => ({ ...current, visibility }))}
              owner={form.owner}
              users={users}
              onOwner={(owner) => setForm((current) => ({ ...current, owner }))}
            />
          ) : null}
          </div>
          <aside className="preview-pane">
          <ChunkPreview
            chunkSize={form.chunk_size}
            chunkOverlap={form.chunk_overlap}
            forBase
            summary={kb.summary || ""}
            sources={kb.summary_documents || []}
            documentCount={documents.length}
          />
          </aside>
        </div>
        <div className="row">
          <button type="submit" disabled={busy === "save"}>
            {busy === "save" ? "Saving…" : "Save settings"}
          </button>
          <button type="button" className="danger" onClick={onDeleteBase} disabled={busy === "delete-base"}>
            <Icon name="trash" /> Delete knowledge base
          </button>
        </div>
      </form>
    </main>
  )
}

function size(bytes) {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`
}

function DocumentSummary({ kb, documents }) {
  const chunks = documents.reduce((total, doc) => total + (doc.chunk_count || 0), 0)
  const bytes = documents.reduce((total, doc) => total + (doc.byte_size || 0), 0)
  const count = documents.length
  return (
    <div className="doc-summary">
      <p>
        <strong>{count}</strong> {count === 1 ? "document" : "documents"} loaded and indexed as <strong>{chunks}</strong>{" "}
        {chunks === 1 ? "chunk" : "chunks"} ({size(bytes)}), embedded with {kb.embed_model}. Their summary (500 words at most) is the sample in the chunk preview under Settings.
      </p>
    </div>
  )
}

const UPLOAD_PARALLEL = 3
let uploadKey = 0

// crypto.randomUUID needs a secure context, which a proxied app may not have.
const newUploadId = () =>
  globalThis.crypto?.randomUUID?.() || `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`

// What the server reports while a file is indexed: how many chunks, and how far each stage has got.
function indexing(index) {
  if (index?.phase === "downloading") return { text: "Downloading", total: 0 }
  if (!index || index.phase === "reading") return { text: "Reading file", total: 0 }
  if (index.phase === "chunking") return { text: "Splitting into chunks", total: 0 }
  if (!index.chunks) return { text: "Indexing", total: 0 }
  const count = (n) => n.toLocaleString()
  return {
    text: `${count(index.chunks)} ${index.chunks === 1 ? "chunk" : "chunks"} · ${count(index.embedded)} embedded · ${count(index.stored)} in vector store`,
    total: index.chunks,
    embedded: index.embedded,
    stored: index.stored,
  }
}

const STATUS = {
  queued: "Waiting",
  uploading: "Uploading",
  indexing: "Indexing",
  done: "Added",
  failed: "Failed",
}

function UploadTracker({ uploads, busy, onClear }) {
  const finished = uploads.filter((item) => item.status === "done" || item.status === "failed").length
  const failed = uploads.filter((item) => item.status === "failed").length
  return (
    <div className="tracker" aria-live="polite">
      <div className="tracker-head">
        <strong>
          {busy ? `${finished} of ${uploads.length} finished` : `${uploads.length - failed} added${failed ? `, ${failed} failed` : ""}`}
        </strong>
        {busy ? null : (
          <button type="button" className="ghost" onClick={onClear}>
            Clear
          </button>
        )}
      </div>
      <ul>
        {uploads.map((item) => {
          const progress = indexing(item.index)
          const fraction = item.status === "done" || item.status === "failed" ? 1 : item.status === "indexing" && progress.total ? progress.stored / progress.total : item.sent
          return (
          <li key={item.key} className={item.status}>
            <div className="line">
              <span className="name" title={item.name}>
                {item.name}
              </span>
              <span className="state">
                {STATUS[item.status]}
                {item.status === "uploading" ? ` ${Math.round(item.sent * 100)}%` : ""}
                {item.status === "indexing" ? ` · ${progress.text}` : ""}
                {item.status === "done" ? ` · ${item.chunks} ${item.chunks === 1 ? "chunk" : "chunks"} stored` : ""}
              </span>
            </div>
            <div
              className={`meter${item.status === "indexing" && !progress.total ? " busy" : ""}`}
              role="progressbar"
              aria-label={item.name}
              aria-valuemin={0}
              aria-valuemax={100}
              aria-valuenow={Math.round(fraction * 100)}
            >
              {item.status === "indexing" && progress.total ? (
                <>
                  <span className="ahead" style={{ width: `${(progress.embedded / progress.total) * 100}%` }} />
                  <span style={{ width: `${(progress.stored / progress.total) * 100}%` }} />
                </>
              ) : (
                <span style={{ width: `${(item.status === "queued" ? 0 : item.status === "indexing" ? 1 : fraction) * 100}%` }} />
              )}
            </div>
            {item.message ? <p className="why-failed">{item.message}</p> : null}
          </li>
          )
        })}
      </ul>
    </div>
  )
}
