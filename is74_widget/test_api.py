"""Manual CLI check for the is74 client.

Usage:
    python -m is74_widget.test_api                 # login + list domofons
    python -m is74_widget.test_api --open 84571    # also open the given relay

Credentials come from IS74_LOGIN / IS74_PASSWORD or a local .env file.
Without credentials the script exits before any network request is made.
"""

from __future__ import annotations

import argparse
import getpass
import logging
import os
import sys
from pathlib import Path

if __package__ in (None, ""):
    # Direct run (python is74_widget/test_api.py) has no package context;
    # restore it so the relative imports below keep working.
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    __package__ = "is74_widget"

from .formatting import describe_access_end
from .is74_client import (
    AuthError,
    Domofon,
    DomofonError,
    Is74Client,
    Is74Error,
    NetworkError,
    TokenExpired,
)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    _load_dotenv()
    _configure_logging()

    login = os.environ.get("IS74_LOGIN", "").strip()
    password = os.environ.get("IS74_PASSWORD", "")
    if login and not password and sys.stdin.isatty():
        password = getpass.getpass("Пароль is74: ")
    if not login or not password:
        print("Не заданы IS74_LOGIN и IS74_PASSWORD.", file=sys.stderr)
        print(
            "Скопируйте .env.example в .env и заполните его, либо задайте "
            "переменные окружения. Сетевые запросы не выполнялись.",
            file=sys.stderr,
        )
        return 2

    with Is74Client() as client:
        try:
            result = client.login(login, password)
        except AuthError as err:
            print(f"Не удалось войти: {err}", file=sys.stderr)
            return 1
        except NetworkError as err:
            print(f"Сетевая ошибка при входе: {err}. Повторите позже.", file=sys.stderr)
            return 1
        except Is74Error as err:
            print(f"Ошибка входа: {err}", file=sys.stderr)
            return 1

        print(f"Вход выполнен. {describe_access_end(result.access_end)}")

        try:
            domofons = client.get_domofons()
        except TokenExpired:
            print("Сессия истекла, войдите заново.", file=sys.stderr)
            return 1
        except NetworkError as err:
            print(f"Сетевая ошибка при получении списка: {err}. Повторите позже.", file=sys.stderr)
            return 1
        except Is74Error as err:
            print(f"Не удалось получить список домофонов: {err}", file=sys.stderr)
            return 1

        if not domofons:
            print("Домофоны не найдены: аккаунт без доступа или API вернул пустой список.")
            return 0

        print("Домофоны:")
        for domofon in domofons:
            print(f"  {_describe_domofon(domofon)}")

        if args.open is None:
            print("\nДверь не открывалась. Чтобы открыть, укажите: --open <RELAY_ID>")
            return 0

        target = next((item for item in domofons if item.relay_id == args.open), None)
        if target is None:
            available = ", ".join(item.relay_id for item in domofons)
            print(
                f"\nRELAY_ID {args.open!r} не найден. Доступные: {available}",
                file=sys.stderr,
            )
            return 1

        print(f"\nОткрываю: {target.title} ({target.address}), RELAY_ID={target.relay_id}")
        try:
            opened = client.open_domofon(target.relay_id)
        except DomofonError as err:
            print(f"Дверь не открыта: сервер вернул код {err.status_code}.", file=sys.stderr)
            return 1
        except TokenExpired:
            print("Сессия истекла, войдите заново.", file=sys.stderr)
            return 1
        except NetworkError as err:
            print(f"Сетевая ошибка при открытии: {err}. Повторите.", file=sys.stderr)
            return 1
        except Is74Error as err:
            print(f"Дверь не открыта: {err}", file=sys.stderr)
            return 1

        print(f"Дверь открыта (statusCode={opened.status_code}).")
        return 0


def _describe_domofon(domofon: Domofon) -> str:
    parts = [f"{domofon.relay_id:>8}", domofon.title, domofon.address]
    if domofon.porch:
        parts.append(f"подъезд {domofon.porch}")
    line = "  ".join(part for part in parts if part)
    if domofon.status_code is not None:
        line += f"  [STATUS_CODE={domofon.status_code}]"
    return line


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m is74_widget.test_api",
        description="Проверка API is74: вход, список домофонов, открытие по --open.",
    )
    parser.add_argument(
        "--open",
        metavar="RELAY_ID",
        help="открыть дверь с указанным RELAY_ID (без флага дверь не открывается)",
    )
    return parser.parse_args(argv)


def _load_dotenv(path: Path | None = None) -> None:
    file = path or Path.cwd() / ".env"
    if not file.is_file():
        return
    for raw_line in file.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if key and key not in os.environ:
            os.environ[key] = value


def _configure_logging() -> None:
    if os.environ.get("IS74_DEBUG") == "1":
        logging.basicConfig(level=logging.DEBUG, format="%(levelname)s %(name)s: %(message)s")
        logging.getLogger("is74.client").setLevel(logging.DEBUG)


if __name__ == "__main__":
    raise SystemExit(main())
