"""Реферальная программа, шаг 11.10: готовые тексты сообщений участнику. Чистый модуль.

Продавец отправляет ссылку и промокод сам (чаты и отзывы через API Ozon — только с подписками, решение владельца
27.11.2026): сервис собирает текст по шаблону, продавец копирует его одной кнопкой и вставляет в чат Ozon. Шаблоны —
настройка магазина с текстом по умолчанию (правило 13); в тексте — подстановки в фигурных скобках.
"""
import re
from dataclasses import dataclass
from datetime import date

INVITE, REWARD = "invite", "reward"
MAX_LEN = 1000  # сообщение в чат — коротко; длиннее покупатель не дочитает
DEFAULT_CHANNEL = "ozon_chat"
# напоминания: отчёт «по заказам» старше N дней — загрузить новый; свободных промокодов меньше N — создать акцию
REPORT_DAYS, CODES_MIN = 7, 5
REPORT_DAYS_RANGE, CODES_MIN_RANGE = (1, 60), (0, 100)


@dataclass(frozen=True)
class Placeholder:
    key: str
    hint: str
    sample: str  # для предпросмотра в настройках


PLACEHOLDERS: dict[str, tuple[Placeholder, ...]] = {
    INVITE: (
        Placeholder("имя", "как подписан отзыв", "Анна"),
        Placeholder("товар", "название товара из отзыва", "Подшипник 6204 2RS"),
        Placeholder("ссылка", "личная ссылка участника — обязательно", "https://www.ozon.ru/product/123/?utm_content=ref_ab2c3d"),
        Placeholder("скидка", "скидка по промокоду из правила награды", "10 %"),
        Placeholder("за_сколько", "сколько покупок друзей нужно на промокод", "каждую покупку друга"),
    ),
    REWARD: (
        Placeholder("имя", "как подписан отзыв", "Анна"),
        Placeholder("промокод", "выданный код — обязательно", "FRIEND10A"),
        Placeholder("скидка", "скидка по этому промокоду", "10 %"),
        Placeholder("до", "до какого дня действует промокод", "28.02.2027"),
        Placeholder("товар", "название товара из отзыва", "Подшипник 6204 2RS"),
    ),
}
REQUIRED = {INVITE: "ссылка", REWARD: "промокод"}
DEFAULTS = {
    INVITE: ("{имя}, спасибо за отзыв! Вот ваша личная ссылка — поделитесь ею с друзьями: {ссылка}\n"
             "За {за_сколько} по этой ссылке пришлём вам промокод со скидкой {скидка}."),
    REWARD: ("{имя}, ваши друзья купили по вашей ссылке — спасибо! Ваш промокод на скидку {скидка}: {промокод}\n"
             "Действует до {до}: введите его в корзине Ozon при оформлении заказа."),
}
_SLOT = re.compile(r"\{([^{}\s]{1,32})\}")
_UNIT = re.compile(r"(\d) ([%₽])")  # «10 %», «150 ₽» — не разрывать строку между числом и знаком (DESIGN.md)


class MessageError(ValueError):
    """Текст — для пользователя."""


def check_reminders(report_days: int, codes_min: int) -> tuple[int, int]:
    lo, hi = REPORT_DAYS_RANGE
    if not lo <= report_days <= hi:
        raise MessageError(f"Напоминание об отчёте — через {lo}–{hi} дней")
    lo, hi = CODES_MIN_RANGE
    if not lo <= codes_min <= hi:
        raise MessageError(f"Порог свободных промокодов — от {lo} до {hi} (0 — не напоминать)")
    return report_days, codes_min


def keys(kind: str) -> list[str]:
    return [p.key for p in PLACEHOLDERS[kind]]


def check(kind: str, text: str | None) -> str | None:
    """Шаблон, как его сохранить: пустой или как по умолчанию — None (действует текст по умолчанию). Неизвестная
    подстановка или нет обязательной — ошибка с подсказкой."""
    t = (text or "").replace("\r\n", "\n").strip()
    if not t or t == DEFAULTS[kind]:
        return None
    if len(t) > MAX_LEN:
        raise MessageError(f"Текст длиннее {MAX_LEN} знаков — сократите: в чате длинное не дочитывают")
    allowed = keys(kind)
    for slot in _SLOT.findall(t):
        if slot not in allowed:
            raise MessageError(f"Неизвестная подстановка {{{slot}}}. Можно: " + ", ".join(f"{{{k}}}" for k in allowed))
    need = REQUIRED[kind]
    if f"{{{need}}}" not in t:
        raise MessageError(f"В тексте нужна подстановка {{{need}}} — без неё сообщение бесполезно")
    return t


def template(kind: str, saved: str | None) -> str:
    return saved or DEFAULTS[kind]


def render(text: str, values: dict[str, str | None]) -> str:
    """Подставляет значения; нет значения (например, товара у ссылки на магазин) — подстановка и лишние пробелы вокруг
    убираются. Неизвестное в скобках остаётся как есть. Между числом и «%» / «₽» — неразрывный пробел."""
    def one(m: re.Match) -> str:
        key = m.group(1)
        if key not in values:
            return m.group(0)
        return values[key] or ""
    out = _SLOT.sub(one, text)
    lines = (" ".join(line.split()).replace(" ,", ",").replace(" .", ".") for line in out.split("\n"))
    return "\n".join(_UNIT.sub("\\1\u00a0\\2", line) for line in lines).strip()


def how_many(every: int) -> str:
    """«каждую покупку друга», «каждые 2 покупки друзей», «каждые 5 покупок друзей» — для «За … пришлём промокод»."""
    if every <= 1:
        return "каждую покупку друга"
    m10, m100 = every % 10, every % 100
    word = "покупки" if 2 <= m10 <= 4 and not 12 <= m100 <= 14 else "покупок"
    if m10 == 1 and m100 != 11:
        return f"каждую {every}-ю покупку друзей"
    return f"каждые {every} {word} друзей"


def day_text(d: date | None) -> str | None:
    return d.strftime("%d.%m.%Y") if d else None


def preview(kind: str, text: str) -> str:
    return render(text, {p.key: p.sample for p in PLACEHOLDERS[kind]})
