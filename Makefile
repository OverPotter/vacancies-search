.DEFAULT_GOAL := up

.PHONY: up down ps logs url telegram-login

up:
	docker compose up --build --wait --wait-timeout 60
	@$(MAKE) --no-print-directory url

down:
	docker compose down

ps:
	docker compose ps

logs:
	docker compose logs --follow

url:
	@address="$$(docker compose port frontend 8080)" && test -n "$$address" && printf 'http://%s/\n' "$$address"

telegram-login:
	docker compose exec backend vacancies-search telegram-login --cache /var/lib/vacancies/vacancies.sqlite3
