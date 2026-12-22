.PHONY: up down seed test server server-http inspect

up:            ## Start Postgres in Docker and wait until it is ready
	docker compose up -d --wait

down:          ## Stop the local stack
	docker compose down

seed:          ## Rebuild the schema and reseed Halden's data (deterministic)
	python db/seed.py

test:          ## Run the test suite against the seeded database
	python -m pytest -q

server:        ## Run the orders-db MCP server over stdio
	python servers/orders/server.py

server-http:   ## Run the orders-db MCP server over streamable HTTP on port 8001
	MCP_TRANSPORT=http python servers/orders/server.py

inspect:       ## Open MCP Inspector against the orders-db server (needs Node.js)
	npx @modelcontextprotocol/inspector python servers/orders/server.py
