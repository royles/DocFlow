let csrf = ""
export const setCsrf = (value) => {
  csrf = value || ""
}

async function request(path, options = {}) {
  const headers = { ...(options.headers || {}) }
  if (!(options.body instanceof FormData)) headers["Content-Type"] = "application/json"
  if (csrf && options.method && options.method !== "GET") headers["X-CSRF-Token"] = csrf
  const response = await fetch(path, { ...options, headers, credentials: "same-origin" })
  if (response.status === 401 && !path.startsWith("/api/auth/")) window.dispatchEvent(new Event("docflow:signed-out"))
  if (response.status === 204) return null
  const text = await response.text()
  const body = text ? JSON.parse(text) : null
  if (!response.ok) {
    throw new Error(errorMessage(body, response.statusText))
  }
  return body
}

function errorMessage(body, fallback) {
  if (!body) return fallback
  if (typeof body.detail === "string") return body.detail
  if (Array.isArray(body.detail)) {
    return body.detail.map((item) => item.msg || String(item)).join(" ")
  }
  return fallback
}

export const api = {
  peers: () => request("/api/peers"),
  catalog: () => request("/api/catalog"),
  agent: () => request("/api/agent"),
  chunkSample: (useLlm) =>
    request("/api/chunk-preview/sample", { method: "POST", body: JSON.stringify({ use_llm: useLlm }) }),
  chunkPreview: (payload) => request("/api/chunk-preview", { method: "POST", body: JSON.stringify(payload) }),
  getModels: () => request("/api/models"),
  saveModels: (payload) => request("/api/models", { method: "PUT", body: JSON.stringify(payload) }),
  testModel: (role, settings) =>
    request("/api/models/test", { method: "POST", body: JSON.stringify({ role, settings }) }),
  listKnowledgeBases: () => request("/api/knowledge-bases"),
  createKnowledgeBase: (payload) =>
    request("/api/knowledge-bases", { method: "POST", body: JSON.stringify(payload) }),
  getKnowledgeBase: (id) => request(`/api/knowledge-bases/${id}`),
  starterQuestions: (id) => request(`/api/knowledge-bases/${id}/starters`),
  updateKnowledgeBase: (id, payload) =>
    request(`/api/knowledge-bases/${id}`, { method: "PATCH", body: JSON.stringify(payload) }),
  deleteKnowledgeBase: (id) => request(`/api/knowledge-bases/${id}`, { method: "DELETE" }),
  listDocuments: (id) => request(`/api/knowledge-bases/${id}/documents`),
  // XHR rather than fetch, because only XHR reports how many bytes have been sent.
  getUpload: (uploadId) => request(`/api/uploads/${uploadId}`),
  uploadDocument: (id, file, onProgress, uploadId) =>
    new Promise((resolve, reject) => {
      const body = new FormData()
      body.append("file", file)
      const xhr = new XMLHttpRequest()
      xhr.open("POST", `/api/knowledge-bases/${id}/documents`)
      if (uploadId) xhr.setRequestHeader("X-Upload-Id", uploadId)
      if (csrf) xhr.setRequestHeader("X-CSRF-Token", csrf)
      xhr.upload.onprogress = (event) => event.lengthComputable && onProgress?.(event.loaded / event.total)
      xhr.upload.onload = () => onProgress?.(1)
      xhr.onerror = () => reject(new Error("The upload could not reach the server."))
      xhr.onload = () => {
        let parsed = null
        try {
          parsed = xhr.responseText ? JSON.parse(xhr.responseText) : null
        } catch {
          // not JSON
        }
        if (xhr.status >= 200 && xhr.status < 300) resolve(parsed)
        else reject(new Error(errorMessage(parsed, xhr.statusText || `Upload failed (${xhr.status})`)))
      }
      xhr.send(body)
    }),
  advanced: () => request("/api/advanced"),
  saveAdvanced: (payload) => request("/api/advanced", { method: "PUT", body: JSON.stringify(payload) }),
  google: () => request("/api/google"),
  saveGoogle: (payload) => request("/api/google", { method: "PUT", body: JSON.stringify(payload) }),
  googleConnect: (redirectUri) =>
    request("/api/google/connect", { method: "POST", body: JSON.stringify({ redirect_uri: redirectUri }) }),
  googleDisconnect: () => request("/api/google/disconnect", { method: "POST" }),
  googleFiles: (params) => request(`/api/google/files?${new URLSearchParams(params)}`),
  importDriveFile: (id, fileId, uploadId) =>
    request(`/api/knowledge-bases/${id}/documents/google-drive`, {
      method: "POST",
      body: JSON.stringify({ file_id: fileId, upload_id: uploadId }),
    }),
  importUrl: (id, url, uploadId) =>
    request(`/api/knowledge-bases/${id}/documents/url`, { method: "POST", body: JSON.stringify({ url, upload_id: uploadId }) }),
  importText: (id, title, text, uploadId) =>
    request(`/api/knowledge-bases/${id}/documents/text`, { method: "POST", body: JSON.stringify({ title, text, upload_id: uploadId }) }),
  loadSample: (id) => request(`/api/knowledge-bases/${id}/sample`, { method: "POST" }),
  deleteDocument: (id, documentId) =>
    request(`/api/knowledge-bases/${id}/documents/${documentId}`, { method: "DELETE" }),
  ask: (id, payload, signal) =>
    request(`/api/knowledge-bases/${id}/ask`, { method: "POST", body: JSON.stringify({ source: "ui", ...payload }), signal }),
  stopQuestion: (requestId) => request(`/api/questions/${encodeURIComponent(requestId)}/stop`, { method: "POST", body: "{}" }),
  listConversations: (kbId) => request(`/api/knowledge-bases/${kbId}/conversations`),
  getConversation: (id) => request(`/api/conversations/${id}`),
  deleteConversation: (id) => request(`/api/conversations/${id}`, { method: "DELETE" }),
  getInteraction: (id) => request(`/api/interactions/${id}`),
  rate: (id, payload) =>
    request(`/api/interactions/${id}/feedback`, { method: "POST", body: JSON.stringify(payload) }),
  scoreInteraction: (id) => request(`/api/interactions/${id}/score`, { method: "POST" }),
  audit: (params) => request(`/api/audit?${new URLSearchParams(params)}`),
  session: () => request("/api/auth/session"),
  login: (username, password) => request("/api/auth/login", json("POST", { username, password })),
  logout: () => request("/api/auth/logout", { method: "POST" }),
  changePassword: (current, next) => request("/api/auth/password", json("POST", { current, new: next })),
  users: () => request("/api/auth/users"),
  createUser: (payload) => request("/api/auth/users", json("POST", payload)),
  updateUser: (name, payload) => request(`/api/auth/users/${encodeURIComponent(name)}`, json("PATCH", payload)),
  deleteUser: (name) => request(`/api/auth/users/${encodeURIComponent(name)}`, { method: "DELETE" }),
  tokens: (all = false) => request(`/api/auth/tokens${all ? "?all=true" : ""}`),
  createToken: (payload) => request("/api/auth/tokens", json("POST", payload)),
  revokeToken: (id) => request(`/api/auth/tokens/${id}`, { method: "DELETE" }),
}

function json(method, payload) {
  return { method, body: JSON.stringify(payload) }
}
