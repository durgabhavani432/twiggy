# Twiggy MCP server
    pip install -r requirements.txt
    uvicorn app.main:app --port 8000
Test token:

    curl -X POST localhost:8000/api/eval/token -H 'Content-Type: application/json' -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'

Connect MCP Inspector to `http://localhost:8000/mcp` (Streamable HTTP) with `Authorization: Bearer <token>`.
Environment variables are read from the shell (see `.env.example`).

## Status
Done: auth and profile API, MCP tools, guardrails, order simulator.
To do: Commerce REST routes, Genie web app, evals, deployment, ARCHITECTURE.md.

## AI usage log
- Claude: first version of the backend, MCP server and smoke test.
