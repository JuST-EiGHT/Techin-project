"""Условия акции (шаг 9.2a): что даёт акция и на что соглашается продавец — из полей Ozon и из текста описания.

Чистый модуль. Источники:
- поля `/v1/actions`: весь остаток (§9), заморозка, промокод, целевая аудитория, скидка, сумма заказа, сколько
  ваших товаров Ozon не пускает (`banned_products_count`);
- поля товара в акции (`/v2/actions/candidates`, `/products`): бустинг товара — сейчас, минимум, максимум
  (`current_boost`, `min_boost`, `max_boost`) — точные цифры;
- текст `description`: бустинг в %, бейдж, подборка, показ с главной, счётчик остатков, «Условия участия». Отдельных
  полей для этого в API нет. Это разбор текста по словам: если Ozon напишет иначе, пункта не будет, а сам текст
  останется (пометка «из описания Ozon»).

На экране — не больше трёх главных фактов (`highlights`), остальное — в боковой панели «Условия акции».
"""
import html
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation

from app.engine.promo_ladder import MSK  # один пояс для дат лесенки и условий

TEXT, OZON, PRODUCT = "text", "ozon", "product"  # откуда факт: описание, поле акции, поле товара в акции
HIGHLIGHTS = 3
_SOON = timedelta(days=2)

_TAG_BREAK = re.compile(r"<\s*(br|/p|/div|/li|/h\d|/tr)\s*/?>", re.IGNORECASE)
_TAG_ITEM = re.compile(r"<\s*li[^>]*>", re.IGNORECASE)
_TAG = re.compile(r"<[^>]+>")
_SPACES = re.compile(r"[ \t ]+")
_QUOTED = r"[«\"“„']([^»\"”'\n]{1,60})[»\"”']"
_BOOST = re.compile(r"бустинг[^\n%]{0,120}?(\d{1,3}(?:[.,]\d+)?)\s*%")
_BADGE = re.compile(r"бейдж\w*\s*(?:" + _QUOTED + ")?")
_COLLECTION = re.compile(r"подборк\w*\s*(?:" + _QUOTED + ")?")
_MIN_DISCOUNT = re.compile(r"скидк\w*[^\n%]{0,40}?(?:не менее|не меньше|от|минимум)\s*(\d{1,2})\s*%")
_CONDITIONS = re.compile(r"услови\w* участи\w*\s*:?\s*\n?(.+)", re.DOTALL | re.IGNORECASE)


@dataclass(frozen=True)
class Term:
    key: str  # boost | whole_stock | badge | collection | main_page | stock_counter | min_discount | discount |
    #           voucher | targeting | order_amount | frozen | freeze | banned | days
    label: str  # коротко, для плашки: «Бустинг до 55 %»
    detail: str | None = None  # подробнее — в панели
    source: str = OZON


@dataclass(frozen=True)
class PromoInfo:
    """Поля акции из БД (`promotions`) — без зависимостей от моделей."""

    title: str
    description: str | None
    start: datetime | None
    end: datetime | None
    freeze: datetime | None
    whole_stock: bool = False
    discount_type: str | None = None
    discount_value: Decimal | None = None
    is_voucher_action: bool = False
    with_targeting: bool = False
    order_amount: Decimal | None = None
    banned_products_count: int | None = None


@dataclass(frozen=True)
class Boost:
    """Бустинг товара в акции — из ответа Ozon по товару."""

    current: Decimal | None = None
    min: Decimal | None = None
    max: Decimal | None = None
    price_min: Decimal | None = None  # цена, при которой бустинг минимальный / максимальный (эластичный бустинг)
    price_max: Decimal | None = None

    @property
    def known(self) -> bool:
        return any(v is not None and v > 0 for v in (self.current, self.min, self.max))


def clean(description: str | None) -> str:
    """Описание Ozon → обычный текст: HTML-теги и сущности убраны, пункты списков — «• », лишние пробелы и пустые
    строки — нет."""
    if not description:
        return ""
    text = _TAG_ITEM.sub("\n• ", description)
    text = _TAG_BREAK.sub("\n", text)
    text = html.unescape(_TAG.sub("", text))
    lines = [_SPACES.sub(" ", line).strip() for line in text.replace("\r", "\n").split("\n")]
    out: list[str] = []
    for line in lines:
        if line or (out and out[-1]):
            out.append(line)
    return "\n".join(out).strip()


def _norm(text: str) -> str:
    return text.lower().replace("ё", "е")


def _num(v: str) -> Decimal | None:
    try:
        return Decimal(v.replace(",", "."))
    except InvalidOperation:
        return None


def _pct(v: Decimal) -> str:
    return f"{v.normalize():f}".replace(".", ",") + " %"


def _rub(v: Decimal) -> str:
    return f"{v.quantize(Decimal(1)):,}".replace(",", " ") + " ₽"


def boost_pct(description: str | None) -> Decimal | None:
    """Наибольший бустинг из описания акции, %."""
    low = _norm(clean(description))
    return max((n for m in _BOOST.finditer(low) if (n := _num(m.group(1))) is not None and 0 < n <= 100), default=None)


def from_text(description: str | None) -> list[Term]:
    """Что обещает описание: бустинг, бейдж, подборка, показ с главной, счётчик остатков, минимальная скидка."""
    text = clean(description)
    if not text:
        return []
    low = _norm(text)
    out: list[Term] = []
    if (top := boost_pct(description)) is not None:
        out.append(Term("boost", f"Бустинг до {_pct(top)}", "в поиске и каталоге — по описанию акции", TEXT))
    if (m := _BADGE.search(low)) is not None:
        name = _original(text, m.group(1)) if m.group(1) else None
        out.append(Term("badge", f"Бейдж «{name}»" if name else "Бейдж на карточке", "на карточке товара", TEXT))
    if (m := _COLLECTION.search(low)) is not None:
        name = _original(text, m.group(1)) if m.group(1) else None
        out.append(Term("collection", f"Подборка «{name}»" if name else "Акционная подборка",
                        "товары покажут в подборке акции", TEXT))
    if "главной страниц" in low:
        out.append(Term("main_page", "Переходы с главной", "в подборку ведут с главной страницы Ozon", TEXT))
    if "счетчик остатк" in low:
        out.append(Term("stock_counter", "Счётчик остатков", "на карточке покажут, сколько осталось", TEXT))
    if (m := _MIN_DISCOUNT.search(low)) is not None and (n := _num(m.group(1))):
        out.append(Term("min_discount", f"Скидка от {_pct(n)}", "так требует описание акции", TEXT))
    return out


def _original(text: str, lowered: str) -> str:
    """Название из кавычек — как в описании (с заглавными), а не в нижнем регистре."""
    i = _norm(text).find(lowered)
    return text[i:i + len(lowered)] if i >= 0 else lowered


def conditions(description: str | None) -> str | None:
    """«Условия участия» из описания — как написал Ozon."""
    m = _CONDITIONS.search(clean(description))
    return m.group(1).strip() if m else None


def terms(p: PromoInfo, now: datetime, boost: Boost | None = None) -> list[Term]:
    """Все условия акции: бустинг товара (если известен) или из описания, поля Ozon, остальное из описания."""
    out: list[Term] = []
    text_terms = from_text(p.description)
    if boost is not None and boost.known:
        cur, top = boost.current, boost.max
        label = f"Бустинг {_pct(cur)}" if cur else f"Бустинг до {_pct(top)}"
        if cur and top and top > cur:
            label += f" (до {_pct(top)})"
        detail = "у этого товара, по данным Ozon"
        if boost.price_min and boost.price_max:
            detail += f"; больше бустинг — ниже цена: от {_rub(boost.price_max)} до {_rub(boost.price_min)}"
        out.append(Term("boost", label, detail, PRODUCT))
        text_terms = [t for t in text_terms if t.key != "boost"]
    out += [t for t in text_terms if t.key == "boost"]
    if p.whole_stock:
        out.append(Term("whole_stock", "Весь остаток",
                        "ограничить количество нельзя: по цене акции может уйти весь остаток", OZON))
    out += [t for t in text_terms if t.key != "boost"]
    if p.freeze is not None:
        if p.freeze <= now:
            out.append(Term("frozen", "Заморожена", f"с {_day(p.freeze)}: ни войти, ни выйти, цену не поднять", OZON))
        else:
            out.append(Term("freeze", f"Заморозка {_day(p.freeze)}",
                            "потом нельзя войти, выйти и поднять цену", OZON))
    if p.discount_type and p.discount_type.upper() == "PERCENT" and p.discount_value and p.discount_value > 0:
        out.append(Term("discount", f"Скидка {_pct(p.discount_value)}", "размер скидки акции по данным Ozon", OZON))
    if p.is_voucher_action:
        out.append(Term("voucher", "Нужен промокод", "скидку получат только покупатели с промокодом", OZON))
    if p.with_targeting:
        out.append(Term("targeting", "Часть покупателей", "акция для целевой аудитории, не для всех", OZON))
    if p.order_amount and p.order_amount > 0:
        out.append(Term("order_amount", f"Заказ от {_rub(p.order_amount)}", "скидка — от суммы заказа", OZON))
    if p.banned_products_count:
        n = p.banned_products_count
        out.append(Term("banned", f"Не пускает: {n} {_plural(n, 'товар', 'товара', 'товаров')}",
                        "Ozon не пускает их в акцию; какие и почему — в кабинете Ozon на странице акции", OZON))
    if p.start is not None and p.end is not None and p.end > p.start:
        days = (p.end - p.start).days + (1 if (p.end - p.start).seconds else 0)
        out.append(Term("days", f"{days} {_plural(days, 'день', 'дня', 'дней')}",
                        f"{_day(p.start)} – {_day(p.end)}", OZON))
    return out


# главное для выбора акции: видимость (бустинг, бейдж, подборка), риск (весь остаток), срок (заморозка скоро)
# «Ozon не пускает N товаров» — требует действия, поэтому выше счётчика остатков и размера скидки
_PRIORITY = ("boost", "whole_stock", "badge", "collection", "frozen", "freeze", "main_page", "voucher", "targeting",
             "banned", "min_discount", "stock_counter", "discount", "order_amount")


def highlights(items: list[Term], now: datetime, freeze: datetime | None = None, limit: int = HIGHLIGHTS) -> list[Term]:
    """2–3 главных факта для плашек. Заморозка — только если уже наступила или до неё меньше двух суток."""
    rank = {k: i for i, k in enumerate(_PRIORITY)}
    usable = [t for t in items if t.key in rank and not (
        t.key == "freeze" and (freeze is None or freeze - now > _SOON))]
    # бейдж и подборка — одно «показ в подборке»: второй пункт уступает место следующему по важности
    seen: set[str] = set()
    out: list[Term] = []
    for t in sorted(usable, key=lambda t: rank[t.key]):
        group = "visibility" if t.key in ("badge", "collection", "main_page") else t.key
        if group in seen:
            continue
        seen.add(group)
        out.append(t)
        if len(out) == limit:
            break
    return out


def _day(d: datetime) -> str:
    return f"{d.astimezone(MSK):%d.%m}"


def _plural(n: int, one: str, few: str, many: str) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return one
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return few
    return many
