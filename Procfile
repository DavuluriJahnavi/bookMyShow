web: daphne -b 0.0.0.0 -p $PORT bookmyshow.asgi:application
worker: celery -A bookmyshow worker --loglevel=INFO
beat: celery -A bookmyshow beat --loglevel=INFO
