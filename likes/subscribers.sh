#!/bin/sh
# Manage newsletter subscribers via your fly login. Usage:
#   ./subscribers.sh               list (tab-separated: signup time, email)
#   ./subscribers.sh add a@b.com   ./subscribers.sh remove a@b.com
# Wakes the auto-stopped machine first, otherwise fly ssh finds no VM.
curl -s -o /dev/null https://michaltesnar-likes.fly.dev/unsubscribe && sleep 2
fly ssh console -q -a michaltesnar-likes -C "python /app/server.py ${*:-list}"
