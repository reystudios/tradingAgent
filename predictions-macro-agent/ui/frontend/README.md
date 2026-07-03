# Macro Edge Agent — dashboard (React)

Vite + React + TypeScript + Tailwind + Recharts frontend for the Macro Edge Agent. Talks to
the FastAPI JSON API in `ui/server.py`. `src/api.ts` is the typed contract; `src/lib.ts` has
`usePoll`/`useCountUp` and formatting helpers; components live in `src/components/`.

## Develop

Run the backend and the Vite dev server in two terminals:

```bash
python cli.py ui                 # FastAPI API on http://127.0.0.1:8787
cd ui/frontend && npm install    # first time
npm run dev                      # dev UI on http://127.0.0.1:5173 (proxies /api -> :8787)
```

Open http://127.0.0.1:5173. Edits hot-reload; API calls are proxied to the backend
(see `vite.config.ts`).

## Build for the operator (served by FastAPI)

```bash
cd ui/frontend && npm run build  # emits ui/frontend/dist
python cli.py ui                 # now serves dist at http://127.0.0.1:8787
```

`ui/server.py` serves `dist/` when it exists and falls back to the legacy single-file
`ui/static/index.html` otherwise — so nothing breaks before the first build.

## Regenerating the UI with Claude Design

`ui/DESIGN_PROMPT.md` is the maintained prompt. Paste it into Claude Design with the two
reference images; it extends this scaffold (uses `src/api.ts` types + the Tailwind theme).
If you change the API, update the endpoint list in that prompt and the types in `src/api.ts`.
