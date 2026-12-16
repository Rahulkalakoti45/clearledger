# Deploying the live demo

The app is one container (FastAPI serving the API and the static UI). Memory lives in
Hindsight Cloud, so the container itself is stateless and can sleep or restart freely.

## 1. Hindsight Cloud (memory)

1. Sign up at Hindsight Cloud and redeem the hackathon promo code `MEMHACK1218`.
2. Create an API key. Note the API URL shown next to it.
3. Nothing else: ClearLedger creates its bank (`clearledger-demo`) with its mission,
   directives and observation scopes on first start, and the per-vendor mental models
   (playbooks) the first time someone opens a vendor dossier.

Why Cloud and not self-hosted: Hindsight runs its own LLM to extract facts on every
`retain`. On the Groq free tier (8k tokens/minute) that rate-limits within a few invoices.

## 2. Groq (optional, for reading uploaded invoices)

Create a key at console.groq.com. Without it, uploads are read by the deterministic layout
parser, which handles the sample invoices but not arbitrary vendor layouts.

## 3. Render (hosting)

1. Push this repo to GitHub.
2. In Render: **New → Blueprint**, pick the repo. It reads `render.yaml`.
3. Fill the secrets it asks for: `HINDSIGHT_URL`, `HINDSIGHT_API_KEY`, `GROQ_API_KEY`, and
   optionally `BAND_API_KEY` (escalations go to a Band room; see the README).
4. Deploy. Health check: `GET /api/health`.

The free plan sleeps after 15 minutes idle; the first request after that takes ~30 s.
Open the URL a minute before you present.

Any Docker host works the same way (Railway, Fly.io, a VM): the container listens on `$PORT`
(default 8000) and reads the environment variables in `.env.example`.

## 4. Before the demo

- Open `/app`, press **Reset** with Hindsight selected: this wipes and recreates the bank so
  the demo starts from "memory is empty".
- Fast-forward twice, then show an upload and a vendor dossier.
- The demo has one shared workbench. If several judges use it at once they see each other's
  progress; Reset puts it back to day 1.

## Run against Hindsight locally first

```bash
export CLEARLEDGER_MEMORY=hindsight HINDSIGHT_URL=<cloud url> HINDSIGHT_API_KEY=<key>
clearledger eval --memory hindsight --modes clearledger   # the 90-day replay on real Hindsight
clearledger serve
```
