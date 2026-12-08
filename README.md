# DocFlow

Knowledge bases for Cloudera AI. Create a base, choose how documents are split, and search them with Qdrant. Ask from the React UI, the REST API, or MCP. The same retrieval function answers all three.

Models are optional. Without any, the app embeds text locally and returns the matching passages. The **Models** page connects AWS Bedrock or any OpenAI client API server and sets an LLM, an embedding model, and a re-rank model.

## What you can configure

Per knowledge base:

- Chunk size and overlap, in characters
- Nearest neighbour algorithm: HNSW or exact. On a Qdrant server, HNSW is the approximate index and exact scans every vector. The embedded index always scans every vector; the choice is still saved and used when `QDRANT_URL` points at a server.
- Distance: cosine, Euclidean, or dot product

**Document details.** Manage lists each document with a title, a short summary (about 45 words) and a reference, read from the document itself with no model call: the title is the file's own (HTML title, PDF or Word properties), a Markdown heading or a short opening line, else the file name; the summary is the first sentences after it; the reference is the web address or file name, with the author when the file names one and the day it was loaded. They are in `title`, `brief` and `reference` on `GET /api/knowledge-bases/{id}/documents`. Documents loaded before this are described the first time the list is read.

Below the chunk fields, a **chunk preview** shows sample text cut with the current size and overlap. When creating a base it is about 500 words describing the RAG process. On a base's Manage page it shows the base's own documents: the start of each document loaded, combined into a **summary** of at most 500 words that is kept with the knowledge base (`summary` and `summary_documents` on `GET /api/knowledge-bases/{id}`, left out of the list). The summary is rebuilt whenever a document is loaded or deleted, in the order the documents were loaded, and never runs past 500 words: the budget is shared evenly (at least 40 words each, and a single document gets all 500) and, with many documents, the newest are kept. It is joined from the documents' own text, not written by a model. Documents loaded before this existed are read back from the index the first time the base is opened by its owner or an admin. **Your documents**, **Built-in text** and **Write with <model>** switch the sample. Each chunk is numbered and tinted, and text shared by two neighbouring chunks is striped amber, so the effect of a setting is visible as you type. **Write with <model>** needs an LLM; if the call fails, built-in text is used. The preview uses the same splitting code as indexing.

Distance and the embedding model are fixed at creation because they define the Qdrant collection. The base keeps the embedding model that was configured when it was created. Chunking and the nearest-neighbour algorithm can be changed later. Chunking applies to the next upload.

Globally, on the Models page (`#/models`):

| Setting | Providers |
| --- | --- |
| Credentials | AWS Bedrock (region, access key, secret key, session token) and OpenAI client API (base URL, API key) |
| LLM | none, Bedrock (Converse), OpenAI chat completions |
| Embedding model | local hashing, Bedrock (Titan, Cohere), OpenAI embeddings |
| Re-rank model | none, Bedrock re-rank, OpenAI-style `POST {base URL}/rerank` (Cohere, Jina, vLLM) |
| Judge model (optional) | none, same as the LLM, Bedrock (Converse), OpenAI chat completions |

Each role has a **Test** button, and **Test all** runs every role. A test sends one small real request using what is on the page, saved or not, and reports success, latency, or the provider's error. The LLM and re-rank model apply to the next question. With a re-rank model, retrieval fetches a larger pool (at least 20 passages) and keeps the best `top_k`.

Set a base URL to use Azure OpenAI, vLLM, Ollama, or any other compatible server. The OpenAI credentials card holds a default base URL and the API key. Each of the LLM, embedding, re-rank, and judge cards can set its own base URL, so the models can live on different servers. A blank role URL uses the default, then `OPENAI_BASE_URL`, then `https://api.openai.com/v1`. The API key is shared by all of them. A server that needs no key works with only a base URL. Embedding models that treat questions and documents differently, such as NVIDIA NIM `llama-3.2-nv-embedqa`, need an `input_type`. DocFlow sends `passage` when it stores text and `query` when it searches, either up front for names that look like these models or after the server asks for it.

### Credentials

Secrets are stored in `data/model_settings.json`, readable only by the app's user (mode 0600). The API never returns them: the page only shows whether one is saved. Leaving a secret field blank keeps the saved value, and "Remove the saved value" deletes it. Anything stored in the project filesystem can be read by people with access to the project, so prefer the runtime role for AWS and environment variables for keys when you can.

Without saved values, the app falls back to `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_SESSION_TOKEN`, `AWS_REGION`, `OPENAI_API_KEY`, and `OPENAI_BASE_URL`, then to the Cloudera AI runtime role for AWS.

## Using the app

A new chat opens with up to five **suggested questions** written from the knowledge base's summary (`GET /api/knowledge-bases/{id}/starters`). They are made once for each summary and LLM and kept with the knowledge base, so the model is called again only after documents change or the LLM is switched. Without an LLM there are none. The model's error is shown in their place if it fails. Clicking one asks it.

The default view is a clean chat. Pick a knowledge base in the left panel and ask a short question: **Enter** sends, **Shift+Enter** adds a new line. Answers show numbered citations. Marks the model writes in other styles, such as 【2】, 【2†source】, ［2］, [Passage 2] or [2-4], are rewritten as [2] or [2, 3, 4] in the answer (API and MCP included), so they link too. Click one, or a source below the answer, to open the passage in the right-hand panel with the words from your question highlighted. Each answer notes the model, the re-rank model, the passage count, and the time, followed by thumbs up/down and, with a judge model, quality scores. Without an LLM it lists the closest passages instead.

With an LLM, up to three **follow-up questions** appear under the latest answer; click one to ask it. They are written in the same background step as the quality scores, after the answer is shown (one extra call, on the judge model when set, otherwise the LLM), so they never delay the answer. Three kinds, grounded in the retrieved passages: **Go deeper** (the next detail), **Be specific** (a sharper version of a vague question, or one that fills a gap when the sources are incomplete or dated, such as a date, region, version or role), and **Related** (adjacent topics from the sections next to the retrieved ones). They are saved with the answer and can be turned off or changed on the Advanced page.

Chats are saved per knowledge base, on the server, so they survive reloads, switching knowledge bases, and restarts. The last chat reopens when you return. **New chat** starts another; **History** lists the saved chats for that knowledge base, to reopen or delete. Ratings and scores are restored with each answer. Deleting a chat keeps its audit-log entries; deleting a knowledge base removes its chats, and audit retention (`AUDIT_RETENTION_DAYS`) also removes chats that no longer have entries.

**Web address or text** (Manage, next to Upload) adds documents without a file. Paste one or more addresses, one per line: web pages (read as text, without menus, scripts and footers, named by their title), PDF, Word, CSV, Markdown and text files, with the address kept and shown as a link on the document and its citations. Google Docs and Drive links use your Google Drive connection. The server only fetches public internet addresses: loopback, private ranges and link-local addresses such as cloud metadata are refused, checked again on every redirect. Turn on **Allow URLs on private networks** in Advanced (`DOCFLOW_URL_ALLOW_PRIVATE`) to import from an internal site. Downloads follow up to 5 redirects and respect the upload size limit. **Paste text** saves what you type as a text document (title optional), chunked and cited by line like any other text file.

Uploads show a tracker per file. After the bytes arrive it shows live indexing progress: how many chunks the file produced, how many are embedded, and how many are in the vector store (chunks go through in batches of 64). Embedding runs in parallel: batches are embedded and stored on several threads at once, up to **Parallel embedding requests** across all files being indexed (Advanced, default 8). Bedrock Cohere Embed sends 96 chunks per request; Titan takes one text per request, so it gains the most from more threads. If the service throttles, requests retry with back-off, and lowering the setting helps. A file is all or nothing: if indexing fails part way, the chunks already stored are removed. Progress is held in memory under an id the browser sends (`X-Upload-Id`, read at `GET /api/uploads/{id}`).

Every citation says where it came from: the document, and the **page** for a PDF (`p. 12`, or `pp. 12–13` when a chunk crosses a page break) or the **line** for a text, Markdown or CSV file (`line 40`, `lines 40–52`; in a CSV, line 1 is the header row). The label appears on source chips, passage cards, the passage panel, the audit log, the prompt sent to the model, and in MCP and API results as `location`, with `page_start`/`page_end` or `line_start`/`line_end`. Each stored chunk also keeps `char_start`/`char_end`. Word files have no reliable pages, so they show only the document name. Files indexed before this change have no position until they are uploaded again.

Everything else is out of the way: **Manage** (per knowledge base) holds documents, chunking, and the chunk preview; **New knowledge base**, **Quality**, **Models**, and **Agents (MCP)** are in the left panel. The UI follows the system light or dark setting.

## Advanced settings

The **Advanced** page (`#/advanced`) groups the environment-variable overrides, each with a short explanation, the variable it replaces, and where the current value comes from (saved here, the environment, or the default):

| Group | Setting | Variable |
| --- | --- | --- |
| Uploads and indexing | Largest upload (MB) | `DOCFLOW_MAX_UPLOAD_MB` |
| Uploads and indexing | Most chunks per upload | `DOCFLOW_MAX_CHUNKS` |
| Uploads and indexing | Parallel embedding requests (default 8) | `DOCFLOW_EMBED_WORKERS` |
| Uploads and indexing | Allow URLs on private networks (default off) | `DOCFLOW_URL_ALLOW_PRIVATE` |
| Answers | Suggested follow-up questions (0 = off) | `DOCFLOW_FOLLOWUP_QUESTIONS` |
| Audit log | Keep answers for (days), applies after restart | `DOCFLOW_AUDIT_RETENTION_DAYS` |
| Vector store | Qdrant server URL and API key | `QDRANT_URL`, `QDRANT_API_KEY` |
| Agents (MCP) | Allowed hosts for `/mcp`, applies after restart | `DOCFLOW_MCP_ALLOWED_HOSTS` |

A saved value wins over the environment variable, which wins over the default. Saved values are kept in `data/advanced_settings.json` (mode 0600; the Qdrant key is never sent back to the browser), so they survive restarts. On every start, and after every save, they are written back into the process environment, so anything that reads the variable directly sees them. Clearing a field puts the environment's own value back. Secrets and the other variables DocFlow reads (`DOCFLOW_DATA_DIR`, `CDSW_APP_PORT`, `CDSW_MASTER_IP`) are shown for reference when they cannot be changed from inside the app. Bedrock, OpenAI and Google credentials have their own pages.

## Google Drive

Connect Google Drive once, then pick files from it in any knowledge base: **Manage**, **Google Drive**. The picker browses My Drive and Shared with me, searches by name, and imports several files at once through the same progress tracker as uploads. Text, Markdown, CSV, PDF and DOCX files are downloaded as they are. Google Docs and Slides are exported as text, and Sheets as CSV.

Access is **read-only**: the only scope requested is `https://www.googleapis.com/auth/drive.readonly`, so DocFlow can read files but never change or delete them. Sign-in is the OAuth 2.0 authorization-code flow with PKCE and a single-use `state`. The refresh token is kept in `data/google_drive.json` (mode 0600) and is never sent to the browser. **Disconnect** on the Google Drive page revokes the grant.

Setup, on the Google Drive page (`#/google`):

1. In Google Cloud Console enable the **Google Drive API** and create an **OAuth client ID** of type **Web application**.
2. Add the redirect URI shown on the page as an **Authorized redirect URI**. It is the app's own address plus `/api/google/callback`, for example `https://docflow.<your-domain>/api/google/callback` on Cloudera AI. Google requires HTTPS except for loopback addresses.
3. While the OAuth consent screen is in testing, add the accounts that will sign in as test users. `drive.readonly` is a restricted scope, so a public app needs Google's verification, whereas an Internal app in a Workspace organisation does not.
4. Paste the client ID and secret on the page, save, and press **Connect Google Drive**. `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET` work too.

One Google account is connected for the whole app, so anyone who can open DocFlow can import from it. Restrict who can open the application in Cloudera AI accordingly. The server needs outbound access to `accounts.google.com`, `oauth2.googleapis.com` and `www.googleapis.com`.

## Quality: feedback, audit, and scores

When a re-rank model is set, a passage's **re-rank score** (in the source panel, and in the cited passages on the Quality page) has a tooltip. Hover or focus the score to see every re-ranked passage in order, with its score and its vector similarity, and the current one highlighted. The numbers match the [1], [2] markers in the answer.

Under each answer, **thumbs up/down** record a rating. A thumbs-down offers an optional reason (incorrect, incomplete, wrong sources, unclear, other) and a comment. Votes never change retrieval by themselves. They label real answers for people to review.

Every answer is written to an **audit log** in `data/docflow.db` with the question, the answer, the cited passages, the models and chunk settings used, the source (UI, MCP, or API), and the time. Feedback is append-only: changing or withdrawing a vote adds an event, so the history is kept and the latest event is the current rating. The log outlives the knowledge base it came from. Set `DOCFLOW_AUDIT_RETENTION_DAYS` to delete older answers at startup (default `0`, keep everything).

Each LLM-written answer is scored in the background, so answers are never slowed. The judge defaults to **Same as the LLM**; set a different model on the Models page for an independent check, or **None** to score only on request (an answer then shows a **Score faithfulness and relevance** button, which uses the LLM). Each answer shows both scores as chips, with the claim-by-claim check and the judge's reason underneath:

- **Faithfulness (groundedness)**: the judge splits the answer into claims and checks each against the retrieved passages. The score is the share supported. Click the chip to see which claims are not. This is the main hallucination check.
- **Answer relevance**: a 1 to 5 rating of how directly the answer addresses the question, shown as a percentage.

Judge scores come from an LLM, so treat them as a screening signal and calibrate them against thumbs. They cost two extra model calls per answer.

The **Quality** page (`#/quality`) shows approval rate and average scores, filters by knowledge base, rating, or low faithfulness, expands each answer to show its sources and settings, and scores older answers on demand. **Export JSONL** (full records including cited passages and feedback events) or **CSV** to build test questions or tune chunking and re-ranking. The same data is at `GET /api/audit` and `GET /api/audit/export?format=jsonl|csv`.

## Run on Cloudera AI

Import the repository as a project (prototype tasks are in `.project-metadata.yaml`). The install job runs `scripts/install.py` in the project runtime. It does not create a virtualenv. The application script is `start.py`. It listens on `127.0.0.1:$CDSW_APP_PORT`. The code also runs when pasted into a notebook or session cell, where `__file__` does not exist: it finds the project from the working directory (or `DOCFLOW_ROOT`), and because a notebook already has an event loop it serves from a background thread and returns, instead of blocking the cell.

Open the application from the project Applications tab. The React UI is the committed `frontend/dist`, so the runtime does not need Node.

To rebuild the UI on a machine that has Node:

```bash
cd frontend
npm install
npm run build
```

The access log shows the first `GET /` request only. Later repeats of it (health checks, reloads) are hidden.

## Run locally

```bash
python3 -m pip install -r requirements.txt
python3 start.py
```

`start.py` reads the port from `CDSW_APP_PORT`, which Cloudera AI sets for applications. Locally, set it yourself:

```bash
CDSW_APP_PORT=8000 python3 start.py
```

Open `http://127.0.0.1:8000`, where 8000 is whatever you set. Load the sample handbook from a knowledge base and ask “What is the Dublin warehouse code?”

There is no limit on chunks per upload by default. Every chunk is embedded, and Bedrock embeddings are one request per chunk, so a very large file can take a long time and may outlast the platform proxy timeout. Set `DOCFLOW_MAX_CHUNKS` to cap it, or use a larger chunk size.

Select or drag several files onto a knowledge base's Documents panel to upload them together. They are indexed one at a time, and a file that fails is reported without stopping the rest.

There is no file size limit by default. Uploads are read into memory, so set `DOCFLOW_MAX_UPLOAD_MB` to cap them if the runtime has little RAM. The platform proxy may also have its own request size limit.

Vectors are stored in `data/` unless `QDRANT_URL` points at a Qdrant server.

## Bedrock notes

The region is the one where the model is enabled, and each model must be enabled for your AWS account. Chat uses the Bedrock Converse API, so Claude, Nova, and Llama model ids work. Newer models such as Claude Haiku 4.5 cannot be called by their bare id and need an inference profile id with a region prefix (`us.`, `eu.`, `global.`) or the profile ARN. The suggestions use these, and a Bedrock error asking for an inference profile is answered with the prefixed ids to try. Embeddings support Titan Embeddings v1 and v2, and Cohere Embed. Re-ranking uses the Bedrock Agent Runtime Rerank API (Amazon Rerank, Cohere Rerank), which is offered in a limited set of regions. A model id is turned into its ARN for the configured region, or paste a full ARN. Each of the LLM, embedding, and re-rank cards can set its own AWS region, which overrides the default region on the credentials card. This matters for re-ranking: if Bedrock answers “The provided model identifier is invalid”, the model is probably not offered in the region used (Amazon Rerank 1.0 and Cohere Rerank 3.5 are in us-west-2, for example), so set that region on the re-rank card only.

## MCP

Agents call Streamable HTTP at `/mcp` on the same port as the UI.

| Tool | What it returns |
| --- | --- |
| `list_knowledge_bases` | Names, chunking, nearest-neighbour settings, and the embedding model |
| `search_knowledge_base` | Passages closest to the question |
| `ask_knowledge_base` | A grounded answer plus those passages, and an `interaction_id` |
| `rate_answer` | Records `up`, `down`, or `none` (with an optional reason and comment) for an `interaction_id` |

`ask_knowledge_base` uses the LLM from the Models page when one is set, after re-ranking if a re-rank model is set. Otherwise it returns the passages. `knowledge_base` is an id, or a name when that name is unique.

On Cloudera AI the process binds to loopback and the platform proxies the public hostname, so `/mcp` accepts that hostname. Set `DOCFLOW_MCP_ALLOWED_HOSTS` (comma-separated) to restrict the Host header. Loopback and `CDSW_MASTER_IP` stay allowed.

```json
{
  "mcpServers": {
    "docflow": {
      "url": "http://127.0.0.1:<CDSW_APP_PORT>/mcp"
    }
  }
}
```

Use the application URL instead of loopback for a client outside the runtime. Every MCP request carries a user (see [Security](#security)). Clients that support MCP sign-in only need the URL above and open a sign-in page the first time. Other clients send a token made on the **Access** page:

```json
{ "mcpServers": { "docflow": { "url": "https://<your-app-url>/mcp", "headers": { "Authorization": "Bearer df_pat_..." } } } }
```

## Working with other Flow services

DocFlow stands alone; nothing here needs another app. To let a registry such as [WeaveFlow](https://github.com/royles/weaveflow) find it and connect it to DocFlow, ChartFlow and AgentFlow:

- `GET /.well-known/flow-service.json` (public, no secrets) describes what DocFlow offers over MCP, what it needs and the routes that configure it.
- With `DOCFLOW_HUB_URL`, `DOCFLOW_HUB_KEY` (the hub's announce key) and `DOCFLOW_PUBLIC_URL` set, DocFlow announces itself to the hub at startup. Leave them blank to add it in the hub by hand.
- The hub can share the list of other services with DocFlow (`PUT /api/peers`, admin only). Anyone signed in can read it with `GET /api/peers`, and agents with the MCP tool `list_peers`. The list holds names, URLs, MCP URLs and capabilities, never tokens, and is empty until a hub shares it.

## Security

DocFlow signs in every caller itself, so it works the same on Cloudera AI and elsewhere, with no identity provider to run. The code is in `backend/security/`.

| Surface | Who | How they sign in |
| --- | --- | --- |
| Web app | People | User name and password. The browser gets an HttpOnly, SameSite session cookie, and every change carries a CSRF token. |
| REST API `/api` | Automation | `Authorization: Bearer` with a token for `api`. |
| MCP `/mcp` | Agents and agent harnesses | `Authorization: Bearer` with a token for `mcp`: either from MCP sign-in (OAuth 2.1, below) or a token made on the Access page. |

**Roles.** Each user has any of `ux`, `api` and `mcp`, which say where they may connect, and `admin`, which allows Models, Advanced, Google Drive, Quality and user management, and sees every knowledge base. A token works only on the surface it was made for, so an MCP token cannot call the REST API. Session cookies are never accepted by `/mcp`.

**Owners and sharing.** Any user can create a knowledge base. It belongs to them and is private: only they and admins see it. Mark it public (when creating it, or under Settings on Manage) to let everyone search, ask and chat with it; only the owner and admins can still add or remove documents, change settings or sharing, and admins can hand it to another user. The rule is enforced in the SQL of every catalog query, in the API (404 for what you cannot see, 403 for what you cannot change), in MCP, and in the UI. Importing from Google Drive, including Google Docs links, uses the app's Drive connection, so only admins can do it. Knowledge bases from before this belong to the first admin and are public.

**MCP sign-in.** DocFlow is its own OAuth 2.1 authorization server, following the MCP Authorization specification. `/mcp` answers 401 with `WWW-Authenticate` pointing at `/.well-known/oauth-protected-resource/mcp` (RFC 9728). The client registers itself (RFC 7591), the person signs in on DocFlow's page, and the client receives a one-hour access token for `mcp` (PKCE S256, RFC 8707 resource) and a refresh token that rotates on every use. Tokens are random, stored only as hashes, and can be revoked on the Access page. They are never passed on to Qdrant or a model.

**Who asked.** Every tool call and request runs as the user behind it: the person in the web app, the token's owner on the API, or the user who signed in the agent over MCP. Answers and chats belong to that user, so one user cannot read or rate another's; admins see every answer on the Quality page, which records who asked.

**First start.** With no users yet, DocFlow creates an admin named `DOCFLOW_ADMIN_USER` (default `admin`) with `DOCFLOW_ADMIN_PASSWORD`, or a generated password printed to the application log once. These variables are read only when there are no users, so set them in the application's environment and restart it. To start again, stop the application, delete `security.db` in the data directory, and start it; the admin is also recreated at the next sign-in if the file is deleted while it runs. The application log says whether the admin was created, or why not (for example a user name with a space). Sign in and change the password, then add users on the Access page. On Cloudera AI, set the application to allow unauthenticated access if external agents must reach it; DocFlow then does the sign-in itself.

**Single sign-on (optional).** Behind a reverse proxy that signs people in and sets a header such as `Remote-User`, set `DOCFLOW_TRUSTED_USER_HEADER` to that header name. Only do this when the app can be reached through that proxy alone. `DOCFLOW_AUTH=off` turns sign-in off for local development.

[docs/SECURITY-OPTIONS.md](docs/SECURITY-OPTIONS.md) has the options that were compared, the choice made, and when to add an external identity provider.

## Built with

DocFlow is built on these open-source projects. Each keeps its own licence.

| Project | Used for | Licence |
| --- | --- | --- |
| [FastAPI](https://github.com/fastapi/fastapi) | REST API and serving the UI | MIT |
| [Uvicorn](https://github.com/encode/uvicorn) | ASGI server | BSD-3-Clause |
| [Qdrant](https://github.com/qdrant/qdrant) and [qdrant-client](https://github.com/qdrant/qdrant-client) | Vector index, embedded or on a server | Apache-2.0 |
| [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk) | The `/mcp` endpoint (Streamable HTTP) | MIT |
| [pypdf](https://github.com/py-pdf/pypdf) | Text from PDF files | BSD-3-Clause |
| [python-docx](https://github.com/python-openxml/python-docx) | Text from Word files | MIT |
| [boto3](https://github.com/boto/boto3) | AWS Bedrock models | Apache-2.0 |
| [OpenAI Python SDK](https://github.com/openai/openai-python) | OpenAI client API servers (OpenAI, Azure OpenAI, vLLM, Ollama) | Apache-2.0 |
| [HTTPX](https://github.com/encode/httpx) | Web import, Google Drive and re-rank calls | BSD-3-Clause |
| [python-multipart](https://github.com/Kludex/python-multipart) | File uploads | Apache-2.0 |
| [React](https://github.com/facebook/react) | User interface | MIT |
| [Vite](https://github.com/vitejs/vite) | UI build | MIT |

The retrieval pipeline (chunking, embedding, re-ranking, grounded answers and the judge) is DocFlow's own code. It is designed to run as a [Cloudera AI](https://docs.cloudera.com/machine-learning/cloud/index.html) application.

## Tests

```bash
python3 -m unittest discover -s tests -t . -v
```
