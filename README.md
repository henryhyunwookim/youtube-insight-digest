# YouTube Insight Digest 📺🤖📬

[![Python 3.11+](https://img.shields.io/badge/python-3.11+-blue.svg)](https://www.python.org/downloads/)
[![AI Model: Gemini 3.8 Flash](https://img.shields.io/badge/LLM-Gemini%203.8%20Flash-orange.svg)](https://ai.google.dev/)
[![Gmail API OAuth 2.0](https://img.shields.io/badge/Gmail-OAuth%202.0-red.svg)](https://developers.google.com/gmail/api)
[![Cloud Native](https://img.shields.io/badge/Architecture-Cloud--Native%20Multi--PC-blueviolet.svg)](https://cloud.google.com/)
[![Google Cloud Run](https://img.shields.io/badge/Google%20Cloud-Run%20%26%20Scheduler-4285F4.svg)](https://cloud.google.com/run)

An automated intelligence system that monitors premier YouTube technical and startup channels (**AI Engineer**, **LangChain**, **SuperDataScience**, **AWS Developers**, **How I AI**, **Y Combinator**), extracts video transcripts and metadata, synthesizes crystal-clear, self-contained executive briefings using **Google Gemini**, and dispatches a responsive HTML digest to your **Gmail** every day at **12:00 PM Japan Standard Time (JST)**.

Built on a **Cloud-Native, Multi-PC Portable Architecture** using **Google Cloud Secret Manager** and **Google Cloud Storage (GCS)**, featuring **Dynamic Zero-Downtime Channel Sync** and zero local credential or state file dependencies.

---

## 📬 Sample Email Digest Preview

Here is an example of the high-signal, self-contained intelligence briefing delivered directly to your inbox every day at 12:00 PM JST. Each video card is structured so that you can fully understand the core breakthroughs, context, and lessons learned without needing to watch the video:

<p align="center">
  <img src="docs/images/digest_preview.jpg" alt="YouTube Insight Digest Preview" width="640" style="border-radius: 12px; box-shadow: 0 8px 30px rgba(0,0,0,0.12);" />
</p>

<details open>
<summary><b>🔍 View Rendered Briefing Card Structure</b></summary>

<br/>

> ### 🟢 LangChain &bull; *LLM Agents & Frameworks*
> **[How Lyft Increased Its Agent Resolution Rate by 16% with LangSmith and LangGraph](https://www.youtube.com/watch?v=M9BMTC8o9-w)**
>
> `💡 One-Line Hook`
> **Lyft increased customer resolution rates by 16% and slashed agent deployment from six months to two weeks using LangGraph and LangSmith.**
>
> **Context & Problem:**
> Customer support queries at Lyft were overwhelming human agents, but their initial monolithic LLM prompt was too brittle, hallucinated policies, and took engineering teams months to update for minor edge cases.
>
> **Key Takeaways & What You Need to Know:**
> - **Modular Multi-Agent Architecture:** Replaced brittle monolithic prompts with a dynamic meta-agent architecture registering domain-specific sub-agents as LangGraph nodes. Each agent owns a single domain (e.g. lost items, fare disputes), preventing cross-domain hallucinations.
> - **Prompt Decoupling via LangSmith Hub:** Decoupled prompt engineering from application code using LangSmith Prompt Hub. Product managers and operations teams can now update, evaluate, and ship production agent behaviors through config updates in hours instead of weeks.
> - **Full-Trace Failure Isolation:** Integrated LangSmith distributed tracing across 200k–300k daily queries. This allowed engineering to pinpoint exact tool-call failures, step latency bottlenecks, and retrieval misses in multi-turn interactions.
>
> > **Actionable Advice:**
> > Decouple agent workflows into config-driven LangGraph nodes and centralized prompt hubs to empower domain experts and accelerate deployment cycles.
>
> **Key Moment:** `[04:15]` Architecture migration breakdown &bull; `Tags:` `#LangGraph` `#MultiAgent` `#LangSmith`

</details>

---

## ☁️ Multi-PC Cloud-Native Architecture

This repository is architected for zero-setup execution across multiple workstations (Windows, macOS, Linux) and headless Google Cloud Run containers without maintaining local secret files:

| Layer | Target Cloud Service | Purpose & Storage Format | Multi-PC Resolution Strategy |
| :--- | :--- | :--- | :--- |
| **API Keys & Secrets** (`GEMINI_API_KEY`, etc.) | **Google Cloud Secret Manager** | Secure string (`secrets/<id>/versions/latest`) | Python SDK with fallback to `gcloud secrets versions access` |
| **OAuth Tokens** (`token.json`) | **Google Cloud Secret Manager** | Serialized JSON token with refresh credentials (`youtube-insight-token`) | Auto-fetched when missing; auto-refreshed in-memory and synchronized back to Secret Manager |
| **OAuth Client IDs** (`credentials.json`) | **Google Cloud Secret Manager** | Raw client secrets JSON (shared `gmail-oauth-credentials`) | Auto-downloaded on demand from Secret Manager only if interactive web login is triggered |
| **Recipient Email** (`RECIPIENT_EMAIL`) | **Google Cloud Run Environment** | Plaintext email address (`RECIPIENT_EMAIL`) | Injected directly via Cloud Run environment variable to conserve Secret Manager free-tier slots |
| **Channel Registry** (`channels.json`) | **Google Cloud Storage (GCS)** | `gs://<project-id>-monitor-data/youtube-insight-digest/channels.json` | Dynamic runtime resolution on Cloud Run with instant local fallback; zero-downtime updates |
| **Shared User Profile** (`profile_memory.json`) | **Google Cloud Storage (GCS)** | `gs://<project-id>-linkedin-memory/linkedin-ghostwriter/profile_memory.json` | Read-only cloud lookup shared with `linkedin-post-ghostwriter` & `daily-executive-digest`; polluted-scrape sanitization; zero local profile file |
| **Persistent State / Memory** (`state.json`) | **Google Cloud Storage (GCS)** | `gs://<project-id>-monitor-data/youtube-insight-digest/state.json` (`asia-northeast1`) | Canonical source of truth; regional bucket in Tokyo; local runs write fallbacks strictly to OS temp dir (`tempfile.gettempdir()`) |
| **Execution & Audit Logs** (`run_log.json`) | **Google Cloud Storage & Cloud Logging** | `gs://<project-id>-monitor-data/youtube-insight-digest/run_log.json` + `stdout` | Decoupled from state; structured JSON streamed to Cloud Logging on Cloud Run |

---

## 🌟 Key Highlights

- **Holistic Top-3 Curation & Hybrid Triage**: Prevents email overload on high-volume days by capping full briefings to the **Top 3** videos (configurable). In a single watch-page fetch per candidate (zero YouTube API quota), the pipeline extracts engagement velocity (`views_per_hour`), `keywords`, and `duration`, caches transcripts gently (burst-capped at 12 candidates with an automatic IP-block circuit breaker), and runs **one holistic comparative Gemini ranking call** grounded in your shared Google Cloud profile (`profile_memory.json`), cross-channel trends, insight density, and channel diversity. Each Top-3 card displays a compact `#1`–`#3` badge and crisp one-line `Why #N` note, while remaining eligible videos appear in a compact 1-line **Also Published** link list at the bottom.
- **YouTube Shorts & Teasers Excluded (< 1 Minute)**: Scheduled and local digests automatically exclude videos shorter than 60 seconds (Shorts, teaser clips, and promo snippets) via pre-flight duration gating (`MIN_VIDEO_DURATION_SECONDS=60`) and dedicated regular video channel feeds (`/videos`). This completely eliminates fragile network route probing and consent page stalls while ensuring all full-length technical talks and deep dives are reliably captured.
- **Dynamic Zero-Downtime Channel Sync**: Channels can be added, disabled, or updated dynamically in Google Cloud Storage. Cloud Run picks up changes immediately without needing container rebuilds or redeployments.
- **Crystal-Clear, Context-Rich Briefings**: Unlike generic summaries that produce cryptic bullet points, the Gemini intelligence engine explains the *problem context*, *how the solution works*, and *concrete findings* so you fully grasp the lessons without watching the video.
- **Multi-PC Portability**: Any machine with `gcloud auth login` can run the pipeline immediately with zero local `.env`, `credentials.json`, or `token.json` files.
- **Strict Secret Manager Cost Hygiene**: Automatically purges superseded token versions whenever OAuth credentials refresh, strictly enforcing single-version retention within the GCP free tier.
- **Dual-Mode Fallback**: All cloud integrations attempt the Python Google Cloud SDK first, gracefully falling back to authenticated `gcloud` CLI commands.
- **Zero Workspace Litter**: Local state caching and dry-run preview files default strictly to the OS temporary directory (`tempfile.gettempdir()`), keeping the Git repository completely clean.
- **Quota-Free & High Reliability**: Monitors channels via public RSS feeds (`feedparser`) with automatic web-scraping fallback (`ytInitialData`) when YouTube throttles feeds.
- **Resilient Multi-Language Timestamp Ingestion**: Strict publication date verification with multilingual relative time parsing (English, Japanese, Korean, Simplified & Traditional Chinese) and livestream prefix stripping. Unverified dates are safely excluded to guarantee older videos never falsely appear as new uploads.
- **Direct Timestamp Video Linking**: Key moments dynamically compute second offsets and route the `▶ Watch on YouTube` button directly to the exact point in the video (`?t=...`).
- **Self-Healing Channel Resolver**: Auto-recovers canonical YouTube channel IDs dynamically from handles/URLs if a configured channel ID fails or returns 404.
- **Deep Multilingual Transcripts**: Extracts manual or auto-generated video captions with timestamps via `youtube-transcript-api` across English, Japanese, Korean, Chinese, and more.
- **Responsive Gmail Digest**: Clean typography, dynamic channel badge pills, embedded thumbnails, and cards optimized for mobile and desktop Gmail clients.
- **Decoupled Audit Logs**: Structured operational logs are streamed to `stdout` and persisted to Google Cloud Storage.

---

## 🏗️ Orchestration & Cloud Architecture

```mermaid
flowchart TD
    START(["Trigger Pipeline<br/>(CLI / Task Scheduler / Cloud Run)"]) --> CONFIG["Resolve Cloud Config & Secrets<br/>(Secret Manager / ADC)"]
    CONFIG --> GMAIL_AUTH["Resolve Gmail Credentials<br/>(Secret Manager: youtube-insight-token)"]

    GMAIL_AUTH --> CLOUD_SYNC["Load State, Dynamic Channels & Shared Cloud Profile from GCS"]
    CLOUD_SYNC --> SCAN_CHANNELS["Scan YouTube Channels (RSS + Scraper Fallback)"]

    SCAN_CHANNELS --> FILTER_DURATION["Watch-Page Metadata & Pre-Flight Duration Gate (1m-60m, Views/hr, Keywords)"]
    FILTER_DURATION --> EXTRACT_TRANSCRIPT["Fetch & Cache Multi-Language Transcripts (Burst-Capped at 12 + IP-Block Circuit Breaker) + Dual-Slice Excerpts"]
    EXTRACT_TRANSCRIPT --> HOLISTIC_RANK["Holistic Comparative Gemini Ranking (Profile + Insights + Trends + Diversity -> Top 3)"]
    HOLISTIC_RANK --> GEMINI_SYNTH["Synthesize Deep Briefings for Top 3 Only (Reuse Cached Transcripts)"]

    GEMINI_SYNTH --> DISPATCH_DECISION{"Execution Mode"}
    DISPATCH_DECISION -- "Dry-Run" --> PREVIEW_OUT["Write HTML Preview to OS Temp Dir (Top 3 + Also Published)"]
    DISPATCH_DECISION -- "Live Run" --> GMAIL_SEND["Dispatch HTML Digest via Gmail API (Top 3 + Also Published)"]

    GMAIL_SEND --> SAVE_STATE["Persist All Scanned Video IDs to GCS (state.json)"]
    PREVIEW_OUT --> AUDIT_LOG["Record Decoupled Audit Log<br/>(GCS: run_log.json + stdout)"]
    SAVE_STATE --> AUDIT_LOG
    AUDIT_LOG --> FINISH(["Pipeline Complete"])
```

---

## 🏛️ Technical & Architectural Decisions

- **Two-Stage Hybrid Triage & Holistic Top-3 Curation (Cloud-Only Profile)**:
  - *Decision*: Before synthesizing full briefings, extract engagement/content signals (`duration`, `viewCount`, `views_per_hour`, `shortDescription`, `keywords`) from the existing watch-page duration GET, fetch and cache transcripts gently (burst-capped at 12 with an IP-block circuit breaker), and run one holistic comparative Gemini call grounded in the shared cloud profile (`gs://<project-id>-linkedin-memory/linkedin-ghostwriter/profile_memory.json`) to select at most 3 videos (`MAX_DIGEST_VIDEOS=3`).
  - *Context & Motivation*: Conference channels such as `@aiDotEngineer` and `@awsdevelopers` can publish 15–30+ videos in 24 hours. Summarizing every video floods the inbox, multiplies LLM token usage, and risks exceeding Cloud Run's 300-second timeout.
  - *Rationale & Alternatives Considered*: Metadata-only ranking misses real technical substance behind clickbait titles, whereas summarizing every video before ranking wastes tokens and risks timeouts. Hybrid triage with cached dual-slice transcript excerpts (opening + mid-talk) gives Gemini true insight visibility while capping full synthesis strictly to the Top 3—and reusing the shared cloud profile avoids local profile duplication across `youtube-insight-digest`, `daily-executive-digest`, and `linkedin-post-ghostwriter`.
  - *Consequences & Impact*: Digest size stays focused (Top 3 cards with concise `Why #N` notes + a compact `Also Published` link list), Cloud Run finishes comfortably within timeout on burst days, and skipped candidates are marked processed so future runs stay fresh.

- **Duration-Based Shorts & Teaser Filtering (< 1 Minute Cutoff)**:
  - *Decision*: Exclude YouTube Shorts and teaser clips via a deterministic duration floor (`MIN_VIDEO_DURATION_SECONDS = 60`) combined with scraping regular channel feeds (`/videos`) rather than probing dynamic HTTP `/shorts/{id}` endpoints.
  - *Context & Motivation*: Probing YouTube's web routes (`/shorts/{video_id}`) from cloud environments (e.g. Google Cloud Run serverless IPs) frequently hits cookie consent interstitials, bot verification walls, or rate-limiting redirects. In an earlier iteration, unverified probes caused legitimate full-length videos to be indefinitely deferred and dropped.
  - *Rationale & Alternatives Considered*: A 60-second duration cutoff (`MIN_VIDEO_DURATION_SECONDS = 60`) directly aligns with YouTube's definition of Shorts and cleanly filters out micro-clips and promotional teasers without incurring extra network calls or risking consent-wall false positives.
  - *Consequences & Impact*: 100% reliable video ingestion across both local machines and Cloud Run, zero unnecessary HTTP overhead, and total immunity to YouTube server-side IP consent challenges.

- **Dynamic Zero-Downtime Channel Sync via Google Cloud Storage**:
  - *Decision*: Decouple the monitored channel registry (`channels.json`) from the container image by resolving it dynamically from `gs://$BUCKET_NAME/youtube-insight-digest/channels.json` on every run, with automatic local fallback.
  - *Context & Motivation*: Updating, adding, or temporarily disabling monitored YouTube channels in standard serverless setups requires editing source code, rebuilding the container image (`gcloud builds submit`), and redeploying the Cloud Run service, consuming several minutes.
  - *Rationale & Alternatives Considered*: Ingesting `channels.json` dynamically from GCS allows operators to push channel updates in under 2 seconds (`sync_channels.ps1`) without touching compute instances or risking deployment failures.
  - *Consequences & Impact*: Zero-downtime instant channel management with resilient offline fallback to local defaults.

- **Self-Contained Executive Briefings over Shallow Bullet Summaries**:
  - *Decision*: Prompt Gemini 3.8 Flash to structure each video insight into an opening hook, explicit problem context, technical mechanism/takeaways, and actionable advice.
  - *Context & Motivation*: Generic video summaries generate superficial bullet points (*"discussed AI frameworks and showed a demo"*) that compel the practitioner to watch the entire 45-minute video anyway to extract actual technical value.
  - *Rationale & Alternatives Considered*: A structured multi-section briefing extracts specific architectural trade-offs, quantitative outcomes, and concrete engineering lessons, empowering senior engineers to fully understand the takeaways in under two minutes without watching the recording.
  - *Consequences & Impact*: True high-signal executive briefings that deliver complete knowledge transfer without requiring video playback.

- **Quota-Free Hybrid Discovery (Public RSS + `ytInitialData` Scraper Fallback)**:
  - *Decision*: Ingest new channel uploads via public YouTube channel XML RSS feeds, falling back to lightweight HTML `ytInitialData` extraction when RSS feeds are delayed or throttled.
  - *Context & Motivation*: Using the official YouTube Data API would introduce API credentials and quota management for channel discovery.
  - *Rationale & Alternatives Considered*: Public RSS feeds consume zero quota units and require no developer API credentials. The scraper fallback handles intermittent feed latency.
  - *Consequences & Impact*: Zero API quota consumption and immunity to YouTube Data API daily rate exhaustion.

- **Multi-PC Portability via Secret Manager with Dual-Mode SDK & CLI Fallback**:
  - *Decision*: Resolve all API keys and OAuth tokens dynamically from Google Cloud Secret Manager at runtime, with automatic fallback from Python SDK ADC to the active `gcloud` CLI session.
  - *Context & Motivation*: Maintaining local `.env` and `token.json` files across multiple developer workstations (Windows desktop, laptop, Cloud Run container) causes credential drift and git exposure risks.
  - *Rationale & Alternatives Considered*: Secret Manager acts as the single source of truth. Any machine authenticated with `gcloud` can immediately execute the pipeline with zero local credential files.
  - *Consequences & Impact*: 100% portable zero-setup development and zero secret files stored in local workspaces.

---

## 📡 Pre-Configured Channels

| Channel | Handle | Category | Focus & Domain |
| :--- | :--- | :--- | :--- |
| **AI Engineer** | `@aiDotEngineer` | AI Engineering | AI Engineering, Latent Space talks, agent architectures |
| **LangChain** | `@LangChain` | LLM Frameworks | LangGraph, autonomous agents, evaluation frameworks |
| **SuperDataScience** | `@sds-superdatascience` | Data Science | Data science, machine learning models, industry interviews |
| **AWS Developers** | `@awsdevelopers` | Cloud & Infrastructure | Cloud infrastructure, serverless AI, Amazon Bedrock |
| **How I AI** | `@howiaipodcast` | AI Podcast & Interviews | AI podcasts, founder interviews, practical AI workflows |
| **Y Combinator** | `@ycombinator` | Startups & Tech Ecosystems | Startup advice, AI demos, founder insights, tech trends |

---

## ⚡ Google Cloud Storage (GCS) Dynamic Channel Sync

### The Core Advantage: Zero-Downtime Channel Management
In standard serverless deployments, modifying a channel list requires editing code, rebuilding the container image (`gcloud builds submit`), and redeploying the service (`gcloud run deploy`), which takes 2–4 minutes.

To eliminate this bottleneck, YouTube Insight Digest features **GCS Dynamic Channel Sync**:
- **Runtime Lookup**: On every scheduled trigger (e.g. daily at 12:00 PM JST), Cloud Run checks `gs://$BUCKET_NAME/youtube-insight-digest/channels.json` in Google Cloud Storage.
- **Instant Effect**: When the file exists in GCS, the cloud service immediately executes with that channel list.
- **Resilient Fallback**: If GCS is temporarily unreachable or unconfigured, Cloud Run automatically falls back to the bundled local [`channels.json`](channels.json).

### How to Update Channels Going Forward

#### Step 1: Update Local [`channels.json`](channels.json)
Add, edit, or disable any channel entry. For example:
```json
{
  "id": "ycombinator",
  "name": "Y Combinator",
  "handle": "@ycombinator",
  "channel_id": "UCcefcZRL2oaA_uBNeo5UOWg",
  "url": "https://www.youtube.com/@ycombinator",
  "category": "Startups & Tech Ecosystems",
  "badge_color": "#ff6600",
  "enabled": true
}
```
> [!NOTE]
> If you don't know the internal YouTube `channel_id`, you can leave it blank (`""`)! The system automatically resolves `@handles` and channel URLs to the canonical YouTube channel ID on first run.

#### Step 2: Push to Cloud Storage (Takes 2 Seconds)
You can synchronize the new configuration to GCS using any of the following methods:

**Method A: Dedicated PowerShell Script (Recommended for Windows)**
```powershell
.\deployment\sync_channels.ps1
```

**Method B: Python CLI (Cross-Platform)**
```bash
py -3.11 -m src.main --sync-channels
```

**Method C: Direct `gcloud storage` CLI**
```bash
gcloud storage cp channels.json gs://<your-project-id>-monitor-data/youtube-insight-digest/channels.json
```

That's it! Your next scheduled Cloud Run pipeline execution will immediately begin monitoring the new channels with zero container rebuilds or service interruptions.

---

## 📁 Repository Structure

```
youtube-insight-digest/
├── channels.json              # Channel configurations (handles, categories, badges)
├── requirements.txt           # Application dependencies (including Google Cloud SDKs)
├── Dockerfile                 # Production container image (zero baked secrets)
├── run_digest.bat             # Windows one-click execution & task scheduler batch file
├── README.md                  # Project documentation & operational reference
├── .gitignore                 # Excludes secrets, tokens, local states, and caches
├── .gcloudignore              # Cloud Build packaging ignore rules
├── .dockerignore              # Container build exclusions
├── deployment/
│   ├── deploy_cloud.ps1       # Automated Google Cloud Run & Cloud Scheduler deployment script
│   └── sync_channels.ps1      # Instant zero-downtime channels sync to Cloud Storage
├── src/
│   ├── __init__.py            # Package indicator
│   ├── app.py                 # Flask web service for Cloud Run / webhook triggers
│   ├── auth.py                # Cloud-native Gmail OAuth flow & Secret Manager token sync
│   ├── config.py              # Dynamic Secret Manager resolution & cloud configurations
│   ├── email_sender.py        # Responsive HTML email builder (Top-N cards + Also Published) & Gmail API dispatcher
│   ├── main.py                # CLI pipeline orchestrator, hybrid triage & dry-run runner
│   ├── profile.py             # Cloud-only read-only user profile loader & LinkedIn scrape sanitizer
│   ├── ranker.py              # Holistic comparative Gemini video ranker & Top-N selector
│   ├── storage.py             # Google Cloud Storage state, dynamic channels, cloud profile & audit logging
│   ├── summarizer.py          # Google Gemini structured synthesis & insight generation
│   ├── sync_secrets.py        # One-shot secret & state synchronization utility
│   ├── transcript_fetcher.py  # Watch-page metadata extraction, subtitle compaction & ranking excerpts
│   └── youtube_monitor.py     # RSS/web discovery, Shorts filtering & dynamic cloud loading
```

---

## 🚀 Quickstart Guide

### 1. Zero-Setup Onboarding on Any Machine

Install Python 3.11+ and the Google Cloud CLI first. The commands below use the Windows Python launcher; on macOS/Linux, replace `py -3.11` with your Python 3.11+ executable. The authenticated account needs access to the project's existing secrets and storage bucket, and Gmail OAuth credentials must already be provisioned for unattended delivery.
On any machine with `gcloud` authenticated, simply clone and run:

```bash
# 1. Clone repository
git clone https://github.com/henryhyunwookim/youtube-insight-digest.git
cd youtube-insight-digest

# 2. Install dependencies
py -3.11 -m pip install -r requirements.txt

# 3. Authenticate with Google Cloud
gcloud auth login
gcloud auth application-default login
gcloud config set project <your-gcp-project-id>

# 4. Run test dry-run immediately (Zero local credentials required!)
py -3.11 -m src.main --dry-run
```

### 2. Synchronizing Local Credentials to the Cloud (One-Time)
If you have local `token.json`, `credentials.json`, or `.env` files and want to synchronize them to Google Cloud Secret Manager and Google Cloud Storage in one shot:

```bash
py -3.11 -m src.sync_secrets
```
Once synchronized, local credentials can be deleted from the workspace to maintain complete hygiene.

### Runtime Configuration

| Variable | Default / Resolution | Purpose |
| :--- | :--- | :--- |
| `GCP_PROJECT_ID` / `GOOGLE_CLOUD_PROJECT` | Environment, active gcloud project, then ADC | Cloud project for secrets and storage |
| `GCP_REGION` | `asia-northeast1` | Application region setting |
| `SERVICE_NAME` | `youtube-insight-digest` | Prefix for stored channel, state, and audit objects |
| `GCS_BUCKET_NAME` | `<project-id>-monitor-data`, or `youtube-insight-data` without a project | Persistent state and channel configuration |
| `GCS_PROFILE_BUCKET` / `GCS_LINKEDIN_BUCKET` | `<project-id>-linkedin-memory` | Shared cloud user profile bucket (read-only) |
| `GCS_PROFILE_BLOB` / `GCS_LINKEDIN_MEMORY_BLOB` | `linkedin-ghostwriter/profile_memory.json` | Shared cloud user profile blob path |
| `GEMINI_API_KEY` / `GOOGLE_API_KEY` | Environment, then Secret Manager | Gemini authentication |
| `GEMINI_MODEL` | `gemini-3.8-flash` | Model identifier configured in the application |
| `RECIPIENT_EMAIL` | Environment, with legacy Secret Manager fallback | Digest recipient; use a Cloud Run environment variable |
| `RECIPIENT_NAME` | `AI Practitioner` | Recipient display name |
| `TIMEZONE` | `Asia/Tokyo` | Digest display timezone; the scheduler timezone is configured separately |
| `DEFAULT_LOOKBACK_HOURS` | `24` | Default CLI scan window; HTTP requests default to 24 hours |
| `MIN_VIDEO_DURATION_SECONDS` | `60` | Minimum video duration in seconds; filters out Shorts and teasers (< 1 min) |
| `MAX_VIDEO_DURATION_SECONDS` | `3600` | Upper video duration limit (1 hour cap) |
| `MAX_TRANSCRIPT_CHARS` | `60000` | Transcript character ceiling passed to Gemini |
| `MAX_DIGEST_VIDEOS` | Cloud profile `max_videos_per_digest` (default `3`) | Maximum top-ranked videos summarized per digest (`0` = unlimited) |
| `MAX_RANKING_EXCERPT_CHARS` | `2500` | Dual-slice transcript/description excerpt ceiling per candidate during holistic ranking |
| `MAX_TRANSCRIPT_TRIAGE_CANDIDATES` | `12` | Burst cap on paced transcript pre-fetches during triage (overflow candidates rank via metadata) |

---

## 🧪 Testing & Execution

### Test in Dry-Run Mode (No Email Sent)
Scans channels, fetches transcripts, synthesizes insights with Gemini, and writes a rendered HTML preview to the OS temporary directory (`tempfile.gettempdir()`):
```bash
py -3.11 -m src.main --dry-run
```

### Live Run (Scan & Dispatch Email)
```bash
py -3.11 -m src.main
```

### Sync Monitored Channels to Cloud Storage (Zero-Downtime)
Uploads local `channels.json` directly to GCS so Cloud Run picks up changes immediately:
```bash
py -3.11 -m src.main --sync-channels
# or
.\deployment\sync_channels.ps1
```

### Establish Clean Baseline State (First Run / New Channels)
Seeds all current videos across all monitored channels directly into state tracking without synthesizing summaries or dispatching emails. Ensures that newly added channels will only trigger digests for videos released *after* this baseline is created:
```bash
py -3.11 -m src.main --seed-state
```

### Filter by Specific Channel
```bash
py -3.11 -m src.main --channel @ycombinator --dry-run
```

### Custom Lookback Window
```bash
# Check videos published in the past 48 hours
py -3.11 -m src.main --hours 48
```

### Custom Maximum Videos Cap
```bash
# Override default Top-3 cap (e.g., Top 5 videos, or --max-videos 0 for unlimited)
py -3.11 -m src.main --max-videos 5 --dry-run
```

### Inspect Active Cloud User Profile
Displays the sanitized user profile and ranking weights loaded read-only from GCS (`profile_memory.json`):
```bash
py -3.11 -m src.main --show-profile
```

### Force Re-Processing (Bypass State Filtering)
```bash
py -3.11 -m src.main --force --dry-run
```

`--force` bypasses processed-video tracking to re-process previously processed videos.

---

## ⏰ Daily Scheduling at 12:00 PM JST

### Method A: Windows Task Scheduler (Recommended for Local Machine)
Register a daily scheduled task using the provided [`run_digest.bat`](run_digest.bat):

```powershell
schtasks /Create /TN "YouTubeInsightDigest" /TR "\"c:\Users\hyunwookim\OneDrive - GAFS\ドキュメント\GitHub\youtube-insight-digest\run_digest.bat\"" /SC DAILY /ST 12:00
```

### Method B: Google Cloud Run & Cloud Scheduler (Serverless Production)
Deploy the system as an automated, serverless microservice on **Google Cloud Run** triggered daily at **12:00 PM JST** by **Cloud Scheduler** over authenticated HTTPS.

The container image contains **no baked-in secrets or tokens**; it securely resolves credentials from Secret Manager and persists state directly to Google Cloud Storage.

```powershell
# Standard deployment (defaults to asia-northeast1, 12:00 PM JST):
.\deployment\deploy_cloud.ps1

# Or with explicit parameters:
.\deployment\deploy_cloud.ps1 -ProjectId "<your-gcp-project-id>" -Region "asia-northeast1" -Schedule "0 12 * * *" -TimeZone "Asia/Tokyo"
```

### Verification & Logs

Both `GET /` and `POST /` execute the digest pipeline. They accept `hours`, `max_videos`, and `dry_run` query parameters; POST also accepts JSON such as `{"hours": 24, "max_videos": 3, "dry_run": true}`. JSON values override query parameters. A dry run skips email delivery and processed-state updates, but still uses YouTube/Gemini and writes execution logs.

For a routing check without running a digest, use an authenticated `OPTIONS /` request. There is no dedicated `/health` endpoint. Inspect Cloud Run revision readiness and startup logs as well.

Check execution logs or manually trigger the Cloud Run service:

```powershell
# Tail Cloud Run logs:
gcloud beta run services logs tail youtube-insight-digest --region=asia-northeast1

# Manually trigger via Cloud Scheduler:
gcloud scheduler jobs run youtube-insight-daily-trigger --location=asia-northeast1
```

---

## ⚡ Intelligent Token & Duration Optimization

To optimize LLM consumption costs and ensure maximum signal-to-noise ratio, the pipeline features a multi-tiered ingestion filter:

```mermaid
flowchart TD
    VID["New YouTube Video Detected"] --> DURATION_CHECK{"Pre-Flight Duration Check<br/>(<meta itemprop='duration'> / approxDurationMs)"}
    DURATION_CHECK -- "< 1 Minute (Shorts/Teasers)" --> SKIP_SHORT["Skip Video (No LLM Call)"]
    DURATION_CHECK -- "> 60 Minutes (Exceeds Cap)" --> SKIP_LONG["Skip Video (No LLM Call)"]
    DURATION_CHECK -- "1 - 60 Minutes (Valid)" --> FETCH_TRANSCRIPT["Fetch Subtitles / Captions<br/>(youtube-transcript-api)"]
    
    FETCH_TRANSCRIPT --> CLEAN_TRANSCRIPT["Clean Noise & Sponsor Blocks<br/>(Remove [Music], NordVPN, Promo Codes, CTAs)"]
    CLEAN_TRANSCRIPT --> COMPACT_PARAGRAPHS["Downsample Timestamps to 45-60s Intervals<br/>(Group fragments into coherent paragraphs)"]
    COMPACT_PARAGRAPHS --> CHAR_CAP["Enforce 60,000 Char Cap<br/>(DEFAULT_MAX_TRANSCRIPT_CHARS)"]
    CHAR_CAP --> GEMINI_CALL["Synthesize Intelligence Briefing via Gemini"]
```

1. **Pre-Flight Video Duration Gating**:
   - Inspects video metadata (`<meta itemprop="duration">` or `approxDurationMs`) before invoking transcription.
   - Ignores videos shorter than 1 minute (shorts, trailers, teaser clips) or longer than 1 hour (configurable via `MIN_VIDEO_DURATION_SECONDS=60` and `MAX_VIDEO_DURATION_SECONDS=3600`), preventing wasteful processing of non-digestible videos.
2. **Transcript Downsampling & Compaction**:
   - Replaces noisy, line-by-line fragments with coherent 45–60s interval paragraphs prefixed by clean timestamp labels (`[MM:SS]`).
   - Cuts structural newline and fragmentation overhead by ~75% while maintaining precise milestone traceability.
3. **Automated Sponsor & Filler Pruning**:
   - Regex-based pruning removes recurring sponsor pitches (e.g., *NordVPN, Skillshare, Squarespace, Brilliant, BetterHelp*, promo codes, affiliate links), call-to-action clutter (*"smash that like button"*), and subtitle noise markers (`[Music]`, `[Applause]`).
4. **Optimized Character Ceiling**:
   - Reduced the transcript truncation cap from 180,000 characters to **60,000 characters** (`DEFAULT_MAX_TRANSCRIPT_CHARS`), which comfortably encompasses an entire 60-minute technical talk while saving up to 66% in peak prompt token costs.
5. **Holistic Top-3 Synthesis Capping & IP-Block Circuit Breaker**:
   - Caps full Gemini briefing synthesis to the **Top 3** holistically ranked videos (`MAX_DIGEST_VIDEOS=3`) and caps triage transcript pre-fetches at 12 candidates (`MAX_TRANSCRIPT_TRIAGE_CANDIDATES=12`) with an automatic IP-block circuit breaker, dramatically cutting burst-day token usage and protecting Cloud Run latency.

---

## 🏛️ Architectural Decision Records (ADR)

- **ADR-001: Pre-Transcription Duration Filtering**: Checking duration via public HTML headers before calling transcription endpoints prevents unneeded API calls and eliminates LLM consumption for shorts (< 1 min), trailers, and multi-hour live streams.
- **ADR-002: Timestamp Downsampling into Paragraphs**: Grouping subtitles into 45–60 second intervals preserves temporal accuracy for key moment citations while delivering significantly better context to Gemini than fragmented 2-second subtitle chunks.
- **ADR-003: Deterministic Regex Cleaning for Sponsor Blocks**: Eliminates sponsor advertisements before prompt submission, saving tokens and guaranteeing that Gemini does not inadvertently treat promotional offers as technical breakthroughs.
- **ADR-004: Hybrid Triage & Holistic Top-N Comparative Ranking**: Extracting `viewCount`, `views_per_hour`, `shortDescription`, and `keywords` from the existing watch-page duration GET alongside cached dual-slice transcript excerpts (opening + mid-talk) enables a single comparative Gemini ranking call across all candidates before deep synthesis. This keeps Cloud Run well inside its 300s timeout during 20+ video conference bursts, cuts LLM synthesis cost to at most 3 videos, and lets Gemini catch cross-channel trend convergence and clickbait without consuming YouTube Data API quota.
- **ADR-005: Cloud-Only Shared User Profile Reuse**: Reading `gs://<project-id>-linkedin-memory/linkedin-ghostwriter/profile_memory.json` strictly read-only at runtime (with polluted-scrape sanitization and additive `digest_preferences`) eliminates duplicate local profile files and keeps personalization synchronized across `youtube-insight-digest`, `daily-executive-digest`, and `linkedin-post-ghostwriter`.

---

## 🛡️ Security & Clean Workspace Hygiene

- **Zero Local Secrets**: No secrets, tokens, or environment files (`.env`, `credentials.json`, `token.json`) are stored in the repository.
- **Strict Exclusion**: [`.gitignore`](.gitignore) and [`.gcloudignore`](.gcloudignore) ensure no local state or cache files are ever committed or bundled into container builds.
- **Audit Logs**: All executions record structured audit logs into Google Cloud Storage (`gs://<bucket>/youtube-insight-digest/run_log.json`) and stream to Cloud Logging.
- **IAM Authorization**: Cloud Run services are protected with `--no-allow-unauthenticated` and invoked only by dedicated service accounts with `roles/run.invoker`.
