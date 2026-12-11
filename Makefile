.DEFAULT_GOAL := up

.PHONY: up down ps logs url telegram-login hh-worker

up:
	@umask 077; python3 -c 'from vacancies_search.presentation.hh_worker import ensure_worker_token; ensure_worker_token()'
	docker compose up --build --wait --wait-timeout 60
	@$(MAKE) --no-print-directory hh-worker || printf '%s\n' 'Обработчик HH не запущен. Поиск вакансий доступен.'
	@$(MAKE) --no-print-directory url

hh-worker:
	@test -x .venv/bin/python || python3 -m venv .venv
	@.venv/bin/python -c 'import playwright' || .venv/bin/python -m pip install '.[browser]'
	@.venv/bin/python -m playwright install chromium
	@mkdir -p .cache
	@address="$$(docker compose port frontend 8080)" && test -n "$$address" && \
		if [ "$$(uname -s)" = Darwin ]; then \
			.venv/bin/python -m vacancies_search.presentation.hh_worker --launch-agent start --dashboard "http://$$address"; \
		else \
			nohup .venv/bin/python -m vacancies_search.presentation.hh_worker --dashboard "http://$$address" \
				</dev/null >>.cache/hh-worker.log 2>&1 & \
		fi

down:
	@if [ "$$(uname -s)" = Darwin ] && [ -x .venv/bin/python ]; then \
		.venv/bin/python -m vacancies_search.presentation.hh_worker --launch-agent stop; \
	fi
	docker compose down

ps:
	docker compose ps

logs:
	docker compose logs --follow

url:
	@address="$$(docker compose port frontend 8080)" && test -n "$$address" && printf 'http://%s/\n' "$$address"

telegram-login:
	docker compose exec backend vacancies-search telegram-login --cache /var/lib/vacancies/vacancies.sqlite3
