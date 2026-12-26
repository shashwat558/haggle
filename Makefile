.PHONY: web web-api web-ui web-install find campaign install test lint typecheck check eval eval-live eval-claude call preflight talk chat speech-check serve voice up down replay

install:
	uv sync

test:
	uv run pytest -q

lint:
	uv run ruff check .
	uv run ruff format --check .

typecheck:
	uv run mypy haggle

check: lint typecheck test

eval:
	uv run python -m haggle.evals.run --traces

eval-live:
	uv run python -m haggle.evals.run --model gemini --traces --out evals/results-gemini.json

eval-claude:
	uv run python -m haggle.evals.run --model claude --traces --out evals/results-claude.json

call:
	uv run python -m haggle.telephony.dial --brief $(BRIEF) --vendor $(VENDOR)

preflight:
	uv run python -m haggle.preflight

talk:
	uv run python -m haggle.talk $(ARGS)

chat:
	uv run python -m haggle.chat $(ARGS)

speech-check:
	uv run python -m haggle.speech.check

serve:
	uv run uvicorn haggle.tools.app:create_app_from_settings --factory --reload

voice:
	uv run uvicorn haggle.telephony.server:build_from_settings --factory --port 8001

up:
	docker compose up --build

down:
	docker compose down

replay:
	uv run python -m haggle.events.replay $(if $(CALL),--call $(CALL),--file $(FILE))

find:
	uv run python -m haggle.vendors.cli find --item "$(ITEM)" --near "$(NEAR)" $(ARGS)

campaign:
	uv run python -m haggle.vendors.cli campaign --near "$(NEAR)" $(ARGS)

web-install:
	cd web && npm install

web-api:
	uv run uvicorn haggle.web.app:build_from_settings --factory --host 0.0.0.0 --port 8000

web-ui:
	cd web && npm run dev

web:
	$(MAKE) -j2 web-api web-ui
