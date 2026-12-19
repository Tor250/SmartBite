"""Ожидает только синтетическую PostgreSQL CI; реквизиты не выводятся."""

import os
import time

import psycopg


def main():
    url = os.environ.get("DATABASE_URL", "")
    if not url.startswith("postgresql+psycopg://smartbite:") or not url.endswith("/smartbite_test"):
        raise SystemExit("Допускается только явно названная тестовая БД smartbite_test.")
    url = url.replace("postgresql+psycopg://", "postgresql://", 1)
    for _attempt in range(30):
        try:
            with psycopg.connect(url, connect_timeout=2):
                return
        except psycopg.OperationalError:
            time.sleep(1)
    raise SystemExit("Тестовая PostgreSQL не стала доступна за отведённое время.")


if __name__ == "__main__":
    main()
