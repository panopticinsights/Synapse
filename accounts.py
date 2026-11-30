# -*- coding: utf-8 -*-
"""Управление локальными аккаунтами Synapse.

Примеры:
  python accounts.py list
  python accounts.py create-user --login alex --password '...' --email a@b.c
  python accounts.py path --user alex
  python accounts.py telegram-login --user alex
  python accounts.py reset-password --user alex --password '...'
  python accounts.py delete-user --user alex --yes

Телеграм-авторизация выполняется только по QR-коду, без файлов на диске.
"""
import argparse
import getpass
import sys

import config
import storage
import tg_auth


def _find(login):
    storage.init_db()
    user = storage.get_user_by_login(login)
    if not user:
        raise SystemExit(f"Пользователь {login!r} не найден")
    config.prepare_workspace(user["id"])
    return user


def cmd_create(args):
    storage.init_db()
    password = args.password or getpass.getpass("Пароль: ")
    try:
        user = storage.create_user(args.login, password, args.email)
    except ValueError as e:
        raise SystemExit(str(e)) from None
    config.prepare_workspace(user["id"])
    print(f"Создан: {user['login']} ({user['id']})")
    print(f"Папка данных: {config.workspace_dir(user['id'])}")
    print("Для сбора чатов войдите по QR: откройте /cabinet в веб-приложении "
          "или выполните: python accounts.py telegram-login --user " + user["login"])
    return 0


def cmd_list(args):
    storage.init_db()
    users = storage.list_users()
    if not users:
        print("Аккаунтов нет. Зарегистрируйтесь на /register или создайте: "
              "python accounts.py create-user --login ... --password ...")
        return 0
    for u in users:
        print(f"{u['login']:<24} {u['id']}  {u['email'] or '—'}  "
              f"чатов: {storage.count_chats(u['id'])}")
    return 0


def cmd_path(args):
    user = _find(args.user)
    print(config.workspace_dir(user["id"]))
    return 0


def cmd_reset_password(args):
    user = _find(args.user)
    password = args.password or getpass.getpass("Новый пароль: ")
    try:
        storage.change_password(user["id"], password)
    except ValueError as e:
        raise SystemExit(str(e)) from None
    print(f"Пароль пользователя {user['login']} изменён, все входы отозваны")
    return 0


def cmd_delete(args):
    user = _find(args.user)
    if not args.yes:
        answer = input(f"Удалить {user['login']} и ВСЕ его данные? [y/N]: ").strip().lower()
        if answer not in ("y", "yes", "д", "да"):
            print("Отменено")
            return 0
    tg_auth.logout(user["id"])
    storage.delete_user(user["id"])
    print(f"Пользователь {user['login']} и его папка удалены")
    return 0


def cmd_telegram_login(args):
    user = _find(args.user)
    config.set_cli_user(args.user)
    if not tg_auth.cli_login(user["id"]):
        raise SystemExit("QR-авторизация не выполнена")
    return 0


def cmd_bot_chat_id(args):
    """Показать chat_id владельца для NOTIFY_CHAT_ID."""
    chat = tg_auth.owner_chat_id()
    if not chat:
        raise SystemExit("Не удалось получить chat_id: задайте NOTIFY_BOT_TOKEN "
                         "и напишите боту /start")
    print(chat)
    return 0


def build_parser():
    ap = argparse.ArgumentParser(description="Управление аккаунтами Synapse")
    sub = ap.add_subparsers(dest="command", required=True)

    p = sub.add_parser("create-user", help="создать аккаунт")
    p.add_argument("--login", required=True)
    p.add_argument("--password", help="если не задан — запрос с клавиатуры")
    p.add_argument("--email")
    p.set_defaults(func=cmd_create)

    p = sub.add_parser("list", help="список аккаунтов")
    p.set_defaults(func=cmd_list)

    p = sub.add_parser("bot-chat-id", help="chat_id владельца уведомлений")
    p.set_defaults(func=cmd_bot_chat_id)

    p = sub.add_parser("path", help="папка данных пользователя")
    p.add_argument("--user", required=True)
    p.set_defaults(func=cmd_path)

    p = sub.add_parser("telegram-login", help="войти в Telegram по QR-коду")
    p.add_argument("--user", required=True)
    p.set_defaults(func=cmd_telegram_login)

    p = sub.add_parser("reset-password", help="сменить пароль")
    p.add_argument("--user", required=True)
    p.add_argument("--password", help="если не задан — запрос с клавиатуры")
    p.set_defaults(func=cmd_reset_password)

    p = sub.add_parser("delete-user", help="удалить аккаунт вместе с данными")
    p.add_argument("--user", required=True)
    p.add_argument("--yes", action="store_true", help="без подтверждения")
    p.set_defaults(func=cmd_delete)
    return ap


def main():
    args = build_parser().parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
