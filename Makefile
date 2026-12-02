.PHONY: up up-local-db up-indexer up-gpu down test proto build-web

up:
	docker compose up -d --build

up-local-db:
	docker compose --profile local-db up -d --build

up-indexer:
	docker compose --profile indexer up -d --build

up-gpu:
	docker compose --profile gpu up -d --build

down:
	docker compose --profile local-db --profile indexer --profile gpu --profile public down

test:
	PYTHONPATH=services/api/app python3 -m unittest discover -s services/api/tests -p "test_*.py" -v
	cd services/local-indexer && python3 -m unittest discover -s tests -p "test_*.py" -v

proto:
	./scripts/gen_proto.sh

build-web:
	cd services/web && pnpm run build
