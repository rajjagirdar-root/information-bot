IMAGE   ?= information-bot
TAG     ?= latest
COMPOSE  = docker compose

.PHONY: build run test logs shell clean

## Build the Docker image
build:
	docker build --target runtime -t $(IMAGE):$(TAG) .

## Start services with docker compose (detached)
run:
	$(COMPOSE) up -d

## Run the test suite inside a throwaway container
test:
	docker run --rm \
		-v "$(PWD)":/app \
		-w /app \
		python:3.11-slim \
		sh -c "pip install -q -r requirements.txt && pip install -q flake8 && pytest tests/ -v"

## Tail logs from the running container
logs:
	$(COMPOSE) logs -f infobot

## Open an interactive shell in the running container
shell:
	docker exec -it information-bot /bin/sh

## Stop containers and remove volumes / images
clean:
	$(COMPOSE) down -v --rmi local
	docker rmi -f $(IMAGE):$(TAG) 2>/dev/null || true
