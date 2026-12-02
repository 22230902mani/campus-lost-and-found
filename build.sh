#!/usr/bin/env bash
set -o errexit

python -m pip install --upgrade pip
pip install -r requirements.txt
python manage.py collectstatic --no-input

if [ -n "${DATABASE_URL_UNPOOLED:-}" ]; then
  DATABASE_URL="${DATABASE_URL_UNPOOLED}" python manage.py migrate --noinput
else
  python manage.py migrate --noinput
fi
