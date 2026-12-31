# Enterprise MCP Agent

A forward-deployed AI assistant for a fictional retailer, built the way an enterprise would let one near production data: MCP servers per system, authorization enforced server-side, every action audited, and no write without human approval.

> **Status:** Week 1 of 4. The orders database, its MCP server and a working agent are built and tested. Tickets, policy search, security and the UI are on the roadmap below.

## The engagement

**Client:** Halden Supply Co., a mid-size online retailer (fictional; all data is synthetic).

**Problem:** Support and operations staff answer questions that span three systems: an orders database, a ticketing system and a policy wiki. A typical question touches all three: *"Customer 8812 says order 4417 was charged twice. Were they, and does policy entitle them to a refund?"* Today that means tab-hopping and reading policy by hand.

**Security's conditions before any AI touches production data:**

1. The assistant sees only what the requesting employee is allowed to see.
2. Every action is logged, and nothing is written without human approval.
3. Text inside tickets or documents cannot hijack the assistant.

Meeting those conditions, and proving it with an eval and a red-team suite, is the deliverable.

## Quickstart

Requires Docker and Python 3.11+.

```bash
cp .env.example .env
make up                        # Postgres in Docker
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
make seed                      # deterministic synthetic data + planted anomalies
make test                      # 10 tests, in-memory MCP client against the real database
make inspect                   # browse and call the tools in MCP Inspector (needs Node.js)
```

## Try the agent

The agent speaks the OpenAI-compatible API, so any compatible provider works. For a free option, get a Gemini key at [Google AI Studio](https://aistudio.google.com/apikey) and add to `.env`:

```bash
LLM_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai/
LLM_API_KEY=your-key
LLM_MODEL=gemini-3.5-flash
```

Then ask it something:

```bash
python agent/run.py "Was customer 8812 charged twice for any order?"
```

```
→ get_customer({'customer_id': 8812})
→ get_payments({'order_id': 4417})
→ get_payments({'order_id': 2950})
  ... one call per order, in parallel ...
[answered after 3 model calls]

Yes, customer 8812 was charged twice for order #4417: two captures of $735.52,
52 seconds apart (payments 3588 and 6319).
```

## What works today

**orders-db MCP server** (`servers/orders/server.py`), built with FastMCP 4. Every tool is annotated read-only, and every query runs in a read-only transaction.

| Tool | Returns |
| --- | --- |
| `get_customer(customer_id)` | Profile, account status, order count, 10 most recent orders |
| `get_order(order_id)` | Status, line items, shipment, and a count of charges by status |
| `get_payments(order_id)` | Every charge and refund with amounts, plus totals captured, refunded and net |
| `describe_schema()` | Tables and columns with types |
| `get_shipment_status(order_id)` | Shipment state (on time, late, in transit, not shipped) and days late, against a configurable as-of date |

Runs over stdio (`make server`) or streamable HTTP (`make server-http`).

**Synthetic data with a built-in answer key.** `db/seed.py` generates 2,500 customers, 6,000 orders and their payments, shipments and refunds, with realistic mess: legacy columns, soft-deleted orders, inconsistent phone formats, declined cards. It then plants 17 known anomalies and records them in [`data/ground_truth/anomalies.json`](data/ground_truth/anomalies.json):

| Anomaly | Count | Example |
| --- | --- | --- |
| Double charge | 6 (2 already refunded) | Order 4417, customer 8812: charged twice, unresolved |
| Late delivery | 6 | Delivered 2 to 6 days after the promised date |
| Stuck in transit | 2 | Past the promised date, still not delivered |
| Duplicate refund | 3 | A return refunded twice by mistake |

The seed is deterministic, so the answer key can never drift from the data. CI reseeds on every push and fails if the ground truth changes, and the tests confirm every planted anomaly is discoverable through the MCP tools.

## Roadmap

- [x] Orders database, deterministic seed and ground truth
- [x] orders-db MCP server with curated read-only tools, tested over stdio and HTTP
- [x] Agent connected to the orders server (week 1)
- [ ] Tickets server on the GitHub Issues API (week 2)
- [ ] Policy-docs server: hybrid search, reranking, citations (week 2)
- [ ] 50-question task eval: curated tools vs. raw SQL (week 2)
- [ ] Sign-in, roles, server-side authorization, PII masking, audit log, signed approvals (week 3)
- [ ] Red-team suite, before and after defenses (week 3)
- [ ] Deployment and Next.js UI with role switcher, trace and approvals (week 4)

## Repository layout

```
db/              schema and deterministic seed
data/            ground truth for the eval
servers/orders   orders-db MCP server
servers/tickets  week 2
servers/policies week 2
agent/           agent that calls the servers
eval/            task eval and harness
redteam/         attack suite
ui/              Next.js UI
tests/           pytest suite
```

## License

MIT. All customer, order and payment data in this repository is synthetic, generated with Faker.
