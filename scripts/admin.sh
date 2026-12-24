#!/usr/bin/env bash
# Команды администратора (шаг 8.4) — в контейнере api: пользователи, пароли, приглашения.
#   ./scripts/admin.sh create-user you@mail.ru --name "Имя"   создать пользователя (пароль покажет один раз)
#   ./scripts/admin.sh reset-password you@mail.ru              новый пароль, выход на всех устройствах
#   ./scripts/admin.sh invite --email friend@mail.ru           приглашение: код и ссылка
#   ./scripts/admin.sh invites | users | revoke-invite ID | deactivate EMAIL | activate EMAIL | unblock EMAIL
#   ./scripts/admin.sh supply-recs-check you@mail.ru            что Ozon отвечает на рекомендации поставок
#   ./scripts/admin.sh telegram-check you@mail.ru [--send]      почему не приходят уведомления в Telegram
#   ./scripts/admin.sh price-check you@mail.ru АРТИКУЛ          из чего сложился расчёт цены товара
#   ./scripts/admin.sh cost-floor-check you@mail.ru             какие цены ниже защиты «себестоимость с НДС × 2»
#   ./scripts/admin.sh limit-price-check you@mail.ru --offer АРТИКУЛ   цена товара и цены в акциях, как их отдаёт Ozon
#   ./scripts/admin.sh --help                                  все команды
set -euo pipefail
exec "$(dirname "$0")/compose.sh" exec api python -m app.admin "$@"
