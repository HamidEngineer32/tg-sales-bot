"""Formatting helpers: Persian digits, prices, sizes, Jalali dates, random IDs, QR codes."""

from __future__ import annotations

import io
import secrets
import string
import time
from datetime import datetime
from zoneinfo import ZoneInfo

GB = 1024**3
MB = 1024**2
DAY_MS = 86_400_000
TEHRAN = ZoneInfo("Asia/Tehran")

_FA = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")
_EN = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


def now_ms() -> int:
    return int(time.time() * 1000)


def fa(value: object) -> str:
    """Render Latin digits as Persian digits."""
    return str(value).translate(_FA)


def en_digits(text: str) -> str:
    """Turn Persian and Arabic-Indic digits into Latin digits (for parsing input)."""
    return text.translate(_EN)


def toman(amount: int) -> str:
    """150000 -> '۱۵۰٬۰۰۰'."""
    return fa(f"{amount:,}".replace(",", "٬"))


def fmt_bytes(size: int) -> str:
    """Human size in Persian, e.g. 1.5 GB -> '۱.۵ گیگ'."""
    if size >= GB:
        value, unit = size / GB, "گیگ"
    else:
        value, unit = size / MB, "مگ"
    text = f"{value:.1f}".rstrip("0").rstrip(".")
    return f"{fa(text)} {unit}"


def fmt_gb(gb: float) -> str:
    text = f"{gb:.1f}".rstrip("0").rstrip(".")
    return f"{fa(text)} گیگ"


def gregorian_to_jalali(gy: int, gm: int, gd: int) -> tuple[int, int, int]:
    """Convert a Gregorian date to the Jalali (Solar Hijri) calendar."""
    g_d_m = (0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334)
    gy2 = gy + 1 if gm > 2 else gy
    days = (
        355666
        + 365 * gy
        + (gy2 + 3) // 4
        - (gy2 + 99) // 100
        + (gy2 + 399) // 400
        + gd
        + g_d_m[gm - 1]
    )
    jy = -1595 + 33 * (days // 12053)
    days %= 12053
    jy += 4 * (days // 1461)
    days %= 1461
    if days > 365:
        jy += (days - 1) // 365
        days = (days - 1) % 365
    if days < 186:
        jm = 1 + days // 31
        jd = 1 + days % 31
    else:
        jm = 7 + (days - 186) // 30
        jd = 1 + (days - 186) % 30
    return jy, jm, jd


def jalali_date(ts_ms: int) -> str:
    """Unix milliseconds -> '۱۴۰۵/۰۹/۰۷' in Tehran time."""
    dt = datetime.fromtimestamp(ts_ms / 1000, tz=TEHRAN)
    jy, jm, jd = gregorian_to_jalali(dt.year, dt.month, dt.day)
    return fa(f"{jy:04d}/{jm:02d}/{jd:02d}")


def clock(ts_ms: int) -> str:
    """Unix milliseconds -> '۱۴:۰۵' in Tehran time."""
    return fa(datetime.fromtimestamp(ts_ms / 1000, tz=TEHRAN).strftime("%H:%M"))


def random_id(length: int = 16) -> str:
    alphabet = string.ascii_lowercase + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(length))


def random_code(prefix: str = "", length: int = 6) -> str:
    alphabet = string.ascii_uppercase + string.digits
    return prefix + "".join(secrets.choice(alphabet) for _ in range(length))


def qr_png(data: str) -> bytes:
    import qrcode  # imported lazily so the rest of the module has no Pillow dependency

    image = qrcode.make(data, box_size=8, border=2)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def qr_svg(data: str) -> str:
    """A small SVG QR code: black modules on white, one path with a rectangle per horizontal run."""
    import qrcode

    qr = qrcode.QRCode(border=2)
    qr.add_data(data)
    qr.make(fit=True)
    matrix = qr.get_matrix()
    size = len(matrix)
    runs = []
    for y, row in enumerate(matrix):
        x = 0
        while x < size:
            if not row[x]:
                x += 1
                continue
            start = x
            while x < size and row[x]:
                x += 1
            runs.append(f"M{start} {y}h{x - start}v1h-{x - start}z")
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {size} {size}" shape-rendering="crispEdges">'
        f'<rect width="{size}" height="{size}" fill="#fff"/><path fill="#000" d="{"".join(runs)}"/></svg>'
    )
