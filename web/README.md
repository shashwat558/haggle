# Haggle web

Next.js front end for Haggle. Sign up, set an item and a budget, and play the vendor while the AI agent
negotiates, by voice or by typing. See the main README for how it fits together.

```
npm install
npm run dev        # http://localhost:3000, expects the API on http://127.0.0.1:8000
```

Environment:

- `HAGGLE_API_URL`: where the Next.js server proxies `/api/*` (default `http://127.0.0.1:8000`).
- `NEXT_PUBLIC_HAGGLE_WS_URL`: WebSocket origin for live calls (default: same host, port 8000).
