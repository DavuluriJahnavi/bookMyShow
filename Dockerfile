FROM node:24-alpine AS frontend
WORKDIR /app/ui
COPY package.json package-lock.json ./
RUN npm ci
COPY index.html vite.config.ts tsconfig.json ./
COPY src ./src
RUN npm run build

FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 DJANGO_DEBUG=false
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY manage.py ./
COPY bookmyshow ./bookmyshow
COPY movies ./movies
COPY templates ./templates
COPY --from=frontend /app/ui/dist ./dist
RUN DJANGO_SECRET_KEY=build-only-not-a-runtime-secret python manage.py collectstatic --noinput
EXPOSE 8000
CMD ["sh", "-c", "python manage.py migrate --noinput && python manage.py bootstrap_admin && daphne -b 0.0.0.0 -p ${PORT:-8000} bookmyshow.asgi:application"]
