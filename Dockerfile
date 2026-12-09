FROM python:3.13-slim AS backend
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY setup.py ./
COPY vacancies_search/ vacancies_search/
RUN pip install --no-cache-dir '.[web,telegram]' \
    && groupadd --system vacancies \
    && useradd --system --gid vacancies vacancies \
    && install -d -o vacancies -g vacancies /var/lib/vacancies
USER vacancies
CMD ["vacancies-search", "api", "--host", "0.0.0.0", "--port", "8000", "--cache", "/var/lib/vacancies/vacancies.sqlite3"]

FROM node:22-bookworm-slim AS frontend-build
WORKDIR /app
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM nginx:stable-alpine AS frontend
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=frontend-build /app/dist/ /usr/share/nginx/html/
