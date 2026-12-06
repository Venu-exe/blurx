web: gunicorn --bind 0.0.0.0:${PORT:-8000} --workers 2 --threads 4 --timeout 300 --graceful-timeout 30 blurx.web.wsgi:app
