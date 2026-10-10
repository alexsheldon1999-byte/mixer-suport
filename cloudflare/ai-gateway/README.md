# Super Mixer AI Gateway

Cloudflare Worker proxy for the panel AI provider.

It exposes the same path the backend already uses:

```text
POST /chat/completions
```

Deploy:

```bash
npm install
npx wrangler secret put UPSTREAM_API_KEY
npx wrangler secret put GATEWAY_TOKEN
npx wrangler deploy
```

Backend env:

```env
AI_BASE_URL=https://super-mixer-ai-gateway.<account>.workers.dev
AI_API_KEY=<GATEWAY_TOKEN>
AI_MODEL=gemini-3.5-flash-lite
AI_PRICE_INPUT_PER_MTOK=0.30
AI_PRICE_OUTPUT_PER_MTOK=2.50
```

The Worker stores the real provider key as `UPSTREAM_API_KEY`; the backend only
stores the gateway token.
