
# Canonical env file is deployment/server/.env.production.
# Fall back to a legacy .env for VMs installed before the rename.
ENV_FILE := $(if $(wildcard deployment/server/.env.production),deployment/server/.env.production,deployment/server/.env)
COMPOSE := docker compose --env-file $(ENV_FILE) -f deployment/server/docker-compose.production.yml

.PHONY: check test migrate server-up server-down backup monitor-up monitor-down
check:
	bash scripts/check.sh
test:
	PYTHONPATH=backend python -m pytest backend/tests
migrate:
	cd backend && alembic -c alembic.ini upgrade head
server-up:
	$(COMPOSE) up -d --build
server-down:
	$(COMPOSE) down
backup:
	$(COMPOSE) exec db /opt/peaops/scripts/backup.sh
# Opt-in Prometheus/Alertmanager/Grafana/postgres_exporter overlay (not HA).
monitor-up:
	$(COMPOSE) -f deployment/server/docker-compose.monitoring.yml --profile monitoring up -d
monitor-down:
	$(COMPOSE) -f deployment/server/docker-compose.monitoring.yml --profile monitoring down
