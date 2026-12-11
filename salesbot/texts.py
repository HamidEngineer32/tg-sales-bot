"""All user-facing text (Persian). Edit here to change wording."""

from __future__ import annotations

import html
import sqlite3

from .config import WALLET_MAX, WALLET_MIN
from .logic import ServiceStatus
from .monitor import Probe
from .traffic import GB as TRAFFIC_GB
from .traffic import STALE_DAYS, Usage
from .tron import tronscan_link, usdt_text
from .utils import clock, fa, fmt_bytes, fmt_gb, jalali_date, toman

# ---- main menu buttons ------------------------------------------------------
BTN_BUY = "🛒 خرید اشتراک"
BTN_MY = "📦 اشتراک‌های من"
BTN_TRIAL = "🎁 اکانت تست"
BTN_REF = "👥 معرفی دوستان"
BTN_GUIDE = "📚 آموزش اتصال"
BTN_SUPPORT = "💬 پشتیبانی"
BTN_ADMIN = "⚙️ مدیریت"
BTN_WALLET = "👛 کیف پول"
BTN_RESELLER = "💼 پنل نمایندگی"
BTN_RS_APPLY = "🤝 درخواست نمایندگی"
# Mini App: the button next to the message box, and the button under subscription messages
MENU_BUTTON = "Open"
BTN_OPEN_APP = "📱 باز کردن اپ"

# ---- fixed messages ---------------------------------------------------------
JOIN_REQUIRED = "برای استفاده از ربات، اول عضو کانال ما شو و بعد «✅ عضو شدم» رو بزن."
NOT_JOINED_YET = "هنوز عضو کانال نشدی. اول عضو شو، بعد دوباره «✅ عضو شدم» رو بزن."
UNKNOWN = "از دکمه‌های منوی پایین استفاده کن."
NO_PLANS = "فعلاً پلنی برای فروش نیست. کمی بعد دوباره سر بزن."
CHOOSE_PLAN = "🛒 یکی از پلن‌ها رو انتخاب کن:"
CHOOSE_RENEW_PLAN = "🔄 با کدوم پلن تمدید کنیم؟\nحجم اشتراک دوباره پر می‌شه و روزهای پلن به تاریخ انقضا اضافه می‌شه."
PLAN_GONE = "این پلن دیگه موجود نیست."
ASK_CODE = "🏷 کد تخفیفت رو بفرست:"
RECEIPT_RECEIVED = (
    "✅ رسیدت رسید.\n"
    "بعد از بررسی، اشتراکت همین‌جا برات فرستاده می‌شه. معمولاً زیاد طول نمی‌کشه."
)
RECEIPT_RECEIVED_TOPUP = (
    "✅ رسیدت رسید.\n"
    "بعد از بررسی، کیف پولت شارژ می‌شه و همین‌جا بهت خبر می‌دیم. معمولاً زیاد طول نمی‌کشه."
)
RECEIPT_ALREADY = "رسید این سفارش قبلاً فرستاده شده و منتظر بررسیه."
NO_ORDER_FOR_RECEIPT = "برای خرید، اول از «🛒 خرید اشتراک» یه پلن انتخاب کن و دکمه‌ی پرداخت رو بزن، بعد رسید رو بفرست."
ORDER_CANCELLED = "سفارش لغو شد."
ORDER_NOT_EDITABLE = "این سفارش دیگه قابل تغییر نیست."
NO_SERVICES = "هنوز اشتراکی نداری. از «🛒 خرید اشتراک» شروع کن."
TRIAL_DISABLED = "فعلاً اکانت تست نداریم."
TEMP_ERROR = "⚠️ یه مشکل موقت پیش اومد. چند دقیقه دیگه دوباره امتحان کن، و اگه درست نشد به پشتیبانی پیام بده."
NOT_YOURS = "این مورد مال تو نیست."
INVALID = "درخواست نامعتبر."
QR_CAPTION = "📷 QR کد اشتراک. توی برنامه می‌تونی به‌جای کپی کردن لینک، این رو اسکن کنی."
DELIVERY_FAILED_USER = "⚠️ ساخت اشتراکت با مشکل روبه‌رو شد. به مدیر خبر دادیم و به‌زودی درست می‌شه."

GUIDE = (
    "📚 <b>آموزش اتصال</b>\n\n"
    "<b>۱. برنامه رو نصب کن:</b>\n"
    "• اندروید: <b>v2rayNG</b>\n"
    "• آیفون: <b>Happ</b> یا <b>V2Box</b>\n"
    "• ویندوز: <b>v2rayN</b>\n\n"
    "<b>۲.</b> لینک اشتراکت رو از «📦 اشتراک‌های من» کپی کن.\n\n"
    "<b>۳.</b> توی برنامه، لینک رو از کلیپ‌بورد اضافه کن (یا QR کد رو اسکن کن) و بعد «به‌روزرسانی اشتراک» رو بزن.\n\n"
    "<b>۴.</b> یکی از کانفیگ‌ها رو انتخاب کن و وصل شو.\n"
    "⚠️ خط اول لیست فقط اطلاعات حجم و تاریخه و باهاش وصل نمی‌شه.\n\n"
    "<b>اگه وصل نشدی:</b> اول اشتراک رو توی برنامه آپدیت کن، بعد یه کانفیگ دیگه از لیست رو امتحان کن. "
    "اگه باز هم وصل نشد، به پشتیبانی پیام بده."
)

ADMIN_HELP = (
    "⚙️ <b>پنل مدیریت</b>\n\n"
    "/stats  آمار فروش و کاربرها\n"
    "/pending  رسیدهای در انتظار تأیید\n"
    "/servers  وضعیت سرورها از داخل ایران (فیلتر شدن آی‌پی)\n"
    "/tunnels  آخرین گزارش مسیرهای سرور ایرانی\n"
    "/traffic  ترافیک سرور ایرانی: چقدر مصرف شده و کی تموم می‌شه\n\n"
    "/plans  لیست پلن‌ها\n"
    "/addplan  عنوان | حجم (گیگ) | مدت (روز) | قیمت (تومان)\n"
    "مثال: <code>/addplan یک‌ماهه ۵۰ گیگ | 50 | 30 | 150000</code>\n"
    "/delplan  شماره‌ی پلن\n"
    "/editplan  شماره: ویرایش حجم، مدت، قیمت یا عنوان پلن\n"
    "ویرایش سریع: <code>/editplan 3 حجم 60 قیمت 180000</code>\n\n"
    "/codes  کدهای تخفیف\n"
    "/addcode  کد درصد [تعداد استفاده] [مهلت به روز]\n"
    "مثال: <code>/addcode YALDA 20 100 7</code>\n"
    "/delcode  کد\n\n"
    "/user  آیدی عددی یا @یوزرنیم: اشتراک‌ها و سفارش‌های یه کاربر، با تمدید دستی\n"
    "/give  آیدی: ساخت اشتراک دستی با یکی از پلن‌ها\n"
    "/give  آیدی حجم روز: اشتراک دستی با حجم (گیگ) و مدت (روز) دلخواه\n"
    "مثال: <code>/give @ali</code> یا <code>/give 123456789 20 30</code>\n\n"
    "/broadcast  پیام همگانی\n"
    "/inbounds  ورودی‌های پنل (برای INBOUND_IDS)\n"
    "/applylimit  اعمال محدودیت تعداد دستگاه (IP_LIMIT) روی اشتراک‌های قبلی. با IP_LIMIT=0 محدودیت رو از همه برمی‌داره\n"
    "/adlink  اسم: لینک جدا برای یه تبلیغ\n"
    "/ads  [روز]: هر لینک تبلیغ چند نفر و چقدر فروش آورده\n"
    "/usdtrate  قیمت هر تتر به تومان، برای پرداخت با تتر (۰ = خاموش)\n"
    "/trialoffer  درصد [ساعت]: کد تخفیف اولین خرید برای کسی که اکانت تستش داره تموم می‌شه (۰ = خاموش)\n"
    "/wallet  آیدی [+مبلغ یا -مبلغ] [توضیح]: دیدن کیف پول یه مشتری، یا شارژ و کم کردنش به‌صورت دستی\n\n"
    "<b>نماینده‌های فروش:</b>\n"
    "/resellers  لیست نماینده‌ها با موجودی و فروششون\n"
    "/addreseller  آیدی [توضیح]: نماینده کردن یه کاربر\n"
    "/delreseller  آیدی: گرفتن پنل نمایندگی (اشتراک‌هایی که ساخته کار می‌کنن)\n"
    "/requests  درخواست‌های نمایندگی در انتظار (کاربرها از دکمه‌ی «🤝 درخواست نمایندگی» می‌فرستن)\n"
    "قیمت نمایندگی هر پلن: <code>/editplan 3 عمده 120000</code> (۰ = به نماینده‌ها فروخته نمی‌شه)\n"
    "شارژ کیف پول نماینده: <code>/wallet @ali +500000</code>\n\n"
    "/cancel  لغو کار نیمه‌کاره"
)
REVIEWER_HELP = (
    "⚙️ <b>بررسی رسیدها و اشتراک دستی</b>\n\n"
    "رسید هر خرید با دکمه‌ی «تأیید» و «رد» برات میاد.\n\n"
    "/pending  رسیدهای در انتظار تأیید\n"
    "/stats  تعداد مشتری‌ها و اشتراک‌ها، و ترافیک مونده‌ی سرور ایرانی\n"
    "/servers  وضعیت سرورها از داخل ایران (فیلتر شدن آی‌پی)\n"
    "/tunnels  آخرین گزارش مسیرهای سرور ایرانی\n"
    "/traffic  ترافیک سرور ایرانی: چقدر مصرف شده و کی تموم می‌شه\n"
    "/user  آیدی عددی یا @یوزرنیم: اشتراک‌ها و سفارش‌های یه کاربر، با تمدید دستی\n"
    "/give  آیدی: ساخت اشتراک دستی با یکی از پلن‌ها\n"
    "/give  آیدی حجم روز: اشتراک دستی با حجم (گیگ) و مدت (روز) دلخواه\n"
    "مثال: <code>/give @ali</code> یا <code>/give 123456789 20 30</code>\n\n"
    "/cancel  لغو کار نیمه‌کاره"
)
GIVE_USAGE = (
    "فرمت درست:\n"
    "<code>/give آیدی</code>  یکی از پلن‌ها رو انتخاب می‌کنی\n"
    "<code>/give آیدی حجم روز</code>  حجم به گیگ و مدت به روز\n\n"
    "آیدی، آیدی عددی یا @یوزرنیم مشتریه. مشتری باید یه بار ربات رو استارت کرده باشه."
)
GIVE_NO_USER = (
    "این کاربر پیدا نشد. مشتری باید یه بار ربات رو استارت کرده باشه، و آیدی عددی یا یوزرنیمش درست باشه.\n"
    "برای کسی که از ربات استفاده نمی‌کنه، اشتراک رو به اسم خودت بساز و لینکش رو براش بفرست."
)
GIVE_BAD_SIZE = "حجم باید بیشتر از صفر و حداکثر ۱۰٬۰۰۰ گیگ باشه، و مدت بین ۱ تا ۳۶۵۰ روز."
STAFF_DONE_ALREADY = "این کار قبلاً انجام شده."
STAFF_CANCELLED = "لغو شد."
WORKING = "⏳ در حال انجام…"
BROADCAST_ASK = "📢 پیامی که می‌خوای برای همه فرستاده بشه رو بفرست (متن، عکس یا هر چیز دیگه).\nبرای لغو /cancel رو بزن."
BROADCAST_CANCELLED = "پیام همگانی لغو شد."
CANCELLED = "لغو شد."
ALREADY_HANDLED = "این سفارش قبلاً بررسی شده."
BACKUP_CAPTION = "🗄 بکاپ دیتابیس ربات فروش (کاربرها، سفارش‌ها، کدهای تخفیف). این فایل رو جایی منتشر نکن."


def welcome(brand: str) -> str:
    return f"سلام! به ربات فروش <b>{html.escape(brand)}</b> خوش اومدی 👋\nاز منوی پایین یکی رو انتخاب کن."


def plan_button(plan: sqlite3.Row) -> str:
    return f"{plan['title']} | {toman(plan['price'])} تومان"


def plan_title(plan: sqlite3.Row | None, service: sqlite3.Row) -> str:
    if service["is_trial"]:
        return "اکانت تست"
    return plan["title"] if plan is not None else "اشتراک"


def devices_line(devices: int) -> str:
    return f"📱 تعداد دستگاه همزمان: {fa(devices)}" if devices > 0 else ""


def devices_rule(devices: int) -> str:
    if devices <= 0:
        return ""
    return (
        f"\n\n📱 <b>تعداد دستگاه:</b> هر اشتراک همزمان روی حداکثر {fa(devices)} دستگاه کار می‌کنه. "
        "اگه روی دستگاه‌های بیشتری وصل بشه، اتصال یکی از دستگاه‌ها موقتاً قطع می‌شه."
    )


def order_summary(order: sqlite3.Row, plan: sqlite3.Row, devices: int = 0) -> str:
    kind = "🔄 تمدید اشتراک" if order["kind"] == "renew" else "🧾 خرید اشتراک"
    lines = [
        f"{kind} | سفارش #{fa(order['id'])}",
        "",
        f"📦 پلن: <b>{html.escape(plan['title'])}</b>",
        f"📊 حجم: {fmt_gb(float(plan['gb']))}",
        f"⏳ مدت: {fa(plan['days'])} روز" + ("" if order["kind"] == "renew" else "، از اولین باری که وصل بشی"),
        f"💰 قیمت: {toman(order['price'])} تومان",
    ]
    if devices > 0:
        lines.insert(-1, devices_line(devices))
    if order["discount_code"]:
        lines.append(f"🏷 با کد تخفیف: <b>{toman(order['final_price'])} تومان</b>")
    return "\n".join(lines)


def code_applied(percent: int, final_price: int) -> str:
    return f"✅ کد تخفیف اعمال شد: {fa(percent)}٪ تخفیف\n💰 مبلغ نهایی: <b>{toman(final_price)} تومان</b>"


def payment_info(final_price: int, card: str, holder: str) -> str:
    owner = f"\nبه نام: <b>{html.escape(holder)}</b>" if holder else ""
    return (
        f"💳 مبلغ <b>{toman(final_price)} تومان</b> رو به این کارت واریز کن:\n\n"
        f"<code>{html.escape(card)}</code>{owner}\n\n"
        "(برای کپی شماره کارت، روش بزن)\n\n"
        "بعد از واریز، <b>عکس رسید</b> رو همین‌جا بفرست."
    )


def rejected(support: str) -> str:
    contact = f" به پشتیبانی پیام بده: {html.escape(support)}" if support else " به پشتیبانی پیام بده."
    return "❌ پرداختت تأیید نشد.\nاگه فکر می‌کنی اشتباهی پیش اومده،" + contact


def service_ready(
    plan: sqlite3.Row | None, link: str, renewed: bool, trial_gb: float = 0, trial_days: int = 0, devices: int = 0
) -> str:
    if plan is None:
        head = "🎁 اکانت تستت آماده‌ست!"
        details = f"📊 حجم: {fmt_gb(trial_gb)}\n⏳ مدت: {fa(trial_days)} روز"
    elif renewed:
        head = "✅ اشتراکت تمدید شد!"
        details = f"📦 پلن: <b>{html.escape(plan['title'])}</b>\n📊 حجم جدید: {fmt_gb(float(plan['gb']))}\n⏳ {fa(plan['days'])} روز به اشتراکت اضافه شد."
    else:
        head = "✅ اشتراکت آماده‌ست!"
        details = (
            f"📦 پلن: <b>{html.escape(plan['title'])}</b>\n📊 حجم: {fmt_gb(float(plan['gb']))}\n"
            f"⏳ مدت: {fa(plan['days'])} روز، از اولین باری که وصل بشی"
        )
    if devices > 0:
        details += "\n" + devices_line(devices)
    return (
        f"{head}\n\n{details}\n\n"
        f"🔗 لینک اشتراک (برای کپی روش بزن):\n<code>{html.escape(link)}</code>\n\n"
        "برای راهنمای وصل شدن، دکمه‌ی «📚 آموزش اتصال» رو بزن."
    )


def service_info(title: str, st: ServiceStatus) -> str:
    if st.total > 0:
        traffic = f"📊 حجم باقی‌مونده: <b>{fmt_bytes(st.remaining or 0)}</b> از {fmt_bytes(st.total)}"
    else:
        traffic = f"📊 حجم: نامحدود (مصرف‌شده: {fmt_bytes(st.used)})"
    if st.expiry > 0:
        expiry = f"📅 انقضا: {jalali_date(st.expiry)} ({fa(st.days_left)} روز مونده)"
    elif st.expiry < 0:
        expiry = f"⏳ از اولین اتصال شروع می‌شه و {fa(st.delayed_days)} روز اعتبار داره"
    else:
        expiry = "📅 بدون محدودیت زمانی"
    state = "✅ فعال" if st.active else "⛔️ تموم شده"
    return f"🔹 <b>{html.escape(title)}</b>\n{traffic}\n{expiry}\nوضعیت: {state}"


def service_unavailable(title: str) -> str:
    return f"🔹 <b>{html.escape(title)}</b>\n⚠️ الان نمی‌شه اطلاعات این اشتراک رو گرفت. کمی بعد دوباره امتحان کن."


def referral_text(link: str, joined: int, bought: int, percent: int, codes: list[sqlite3.Row]) -> str:
    parts = ["👥 <b>دوستات رو دعوت کن!</b>", ""]
    if percent > 0:
        parts.append(
            f"به ازای هر دوستی که با لینک تو بیاد و اولین خریدش رو انجام بده، یه کد تخفیف {fa(percent)}٪ هدیه می‌گیری."
        )
        parts.append("")
    parts += [
        "🔗 لینک دعوت تو:",
        html.escape(link),
        "",
        f"تا الان {fa(joined)} نفر با لینکت اومدن و {fa(bought)} نفرشون خرید کردن.",
    ]
    if codes:
        parts += ["", "🎁 کدهای تخفیف تو:"] + [f"<code>{html.escape(c['code'])}</code> ({fa(c['percent'])}٪)" for c in codes]
    return "\n".join(parts)


def referral_reward(code: str, percent: int) -> str:
    return (
        "🎉 یکی از دوستات که دعوتش کرده بودی خرید کرد!\n\n"
        f"🎁 کد تخفیف {fa(percent)}٪ تو: <code>{html.escape(code)}</code>\n"
        "این کد فقط برای خودته، یک بار قابل استفاده‌ست و تا ۶۰ روز اعتبار داره."
    )


def support_text(support: str) -> str:
    if not support:
        return "💬 پشتیبانی هنوز تنظیم نشده."
    return f"💬 برای پشتیبانی به {html.escape(support)} پیام بده."


def renewal_offer(code: sqlite3.Row) -> str:
    until = f"تا {jalali_date(code['expires_at'] * 1000)} " if code["expires_at"] else ""
    return (
        f"\n\n🎁 اگه {until}تمدید کنی، {fa(code['percent'])}٪ تخفیف داری. "
        "دکمه‌ی زیر رو بزن؛ تخفیف خودکار روی سفارشت اعمال می‌شه."
    )


# ---- the wallet -----------------------------------------------------------------------------------
WALLET_OFF = "کیف پول فعلاً فعال نیست."
WALLET_SHORT = "موجودی کیف پولت برای این سفارش کافی نیست."
BTN_TOPUP_CUSTOM = "✏️ مبلغ دلخواه"
BTN_WALLET_PAY = "👛 پرداخت از کیف پول"
ASK_TOPUP = "مبلغی که می‌خوای شارژ کنی رو به تومان بفرست، مثلاً <code>250000</code>\nبرای انصراف: /cancel"
TOPUP_LIMITS = (
    f"مبلغ شارژ باید یه عدد بین {toman(WALLET_MIN)} و {toman(WALLET_MAX)} تومان باشه. "
    "دوباره بفرستش، یا /cancel رو بزن."
)
WALLET_STAFF_USAGE = (
    "فرمت درست:\n"
    "<code>/wallet آیدی</code>  دیدن کیف پول یه مشتری\n"
    "<code>/wallet آیدی +50000 توضیح</code>  شارژ دستی\n"
    "<code>/wallet آیدی -50000 توضیح</code>  کم کردن\n\n"
    "آیدی یعنی آیدی عددی یا @یوزرنیم. مبلغ به تومانه و علامت + یا - لازمه."
)
WALLET_STAFF_SHORT = "کیف پول این مشتری این‌قدر موجودی نداره."
WALLET_NO_USER = "کاربری با این مشخصات پیدا نشد. باید قبلاً ربات رو استارت کرده باشه."


def topup_button(amount: int) -> str:
    return f"{toman(amount)} تومان"


def _wallet_entry(entry: sqlite3.Row) -> str:
    sign = "➕" if entry["amount"] > 0 else "➖"
    label = {
        "topup": "شارژ",
        "payment": f"سفارش #{fa(entry['order_id'])}",
        "refund": f"برگشت سفارش #{fa(entry['order_id'])}",
        "staff": "پشتیبانی" + (f" ({html.escape(entry['note'])})" if entry["note"] else ""),
    }.get(entry["kind"], entry["kind"])
    return f"{sign} {toman(abs(entry['amount']))} تومان | {label} | {jalali_date(entry['created_at'] * 1000)}"


def wallet_info(balance: int, entries: list[sqlite3.Row]) -> str:
    lines = [
        "👛 <b>کیف پول</b>",
        f"موجودی: <b>{toman(balance)} تومان</b>",
        "",
        "با موجودی کیف پول، خرید و تمدید همون لحظه انجام می‌شه و منتظر تأیید رسید نمی‌مونی.",
    ]
    if entries:
        lines += ["", "<b>آخرین تراکنش‌ها:</b>", *(_wallet_entry(e) for e in entries)]
    lines += ["", "برای شارژ، یکی از مبلغ‌های زیر رو انتخاب کن. 👇"]
    return "\n".join(lines)


def topup_summary(order: sqlite3.Row) -> str:
    return (
        f"👛 شارژ کیف پول | سفارش #{fa(order['id'])}\n\n"
        f"💰 مبلغ: <b>{toman(order['final_price'])} تومان</b>\n\n"
        "روش پرداخت رو انتخاب کن."
    )


def topup_done(amount: int, balance: int) -> str:
    return (
        f"✅ کیف پولت <b>{toman(amount)} تومان</b> شارژ شد.\n"
        f"👛 موجودی: <b>{toman(balance)} تومان</b>\n\n"
        "از این به بعد موقع خرید یا تمدید، دکمه‌ی «👛 پرداخت از کیف پول» رو می‌بینی."
    )


def wallet_line(balance: int, enough: bool) -> str:
    """Added to an order's summary when the customer has money in the wallet."""
    return f"\n👛 موجودی کیف پولت: {toman(balance)} تومان" + ("" if enough else " (برای این سفارش کافی نیست)")


def wallet_sale(caption: str) -> str:
    return f"👛 <b>یه سفارش از کیف پول پرداخت شد و خودکار تحویل شد</b>\n\n{caption}"


def wallet_refund(order_id: int, amount: int, balance: int) -> str:
    return (
        f"↩️ سفارش #{fa(order_id)} انجام نشد و <b>{toman(amount)} تومان</b> به کیف پولت برگشت.\n"
        f"👛 موجودی: <b>{toman(balance)} تومان</b>"
    )


def wallet_staff_view(user: sqlite3.Row, balance: int, entries: list[sqlite3.Row]) -> str:
    lines = [f"👛 کیف پول {html.escape(person(user))}", f"موجودی: <b>{toman(balance)} تومان</b>"]
    if entries:
        lines += ["", "<b>آخرین تراکنش‌ها:</b>", *(_wallet_entry(e) for e in entries)]
    lines += ["", "تغییر دستی: <code>/wallet آیدی +مبلغ توضیح</code> یا <code>-مبلغ</code>"]
    return "\n".join(lines)


def _wallet_change(amount: int) -> str:
    return f"{toman(abs(amount))} تومان " + ("شارژ شد" if amount > 0 else "کم شد")


def wallet_staff_done(user: sqlite3.Row, amount: int, balance: int) -> str:
    who = html.escape(person(user))
    return f"✅ کیف پول {who} {_wallet_change(amount)}.\nموجودی جدید: <b>{toman(balance)} تومان</b>"


def wallet_changed(amount: int, balance: int, note: str | None) -> str:
    """To the customer, after the staff changed their wallet."""
    reason = f"\n📝 {html.escape(note)}" if note else ""
    return f"👛 کیف پولت از طرف پشتیبانی {_wallet_change(amount)}.{reason}\nموجودی: <b>{toman(balance)} تومان</b>"


def wallet_audit(user: sqlite3.Row, amount: int, balance: int, note: str | None, by: str) -> str:
    reason = f"\n📝 {html.escape(note)}" if note else ""
    return (
        f"👛 <b>تغییر دستی کیف پول</b> ({html.escape(by)})\n"
        f"{html.escape(person(user))}: {_wallet_change(amount)}.{reason}\nموجودی جدید: {toman(balance)} تومان"
    )


# ---- follow-ups: ending trials and unfinished orders ---------------------------------------------
BTN_SHOW_CARD = "💳 شماره کارت"
TRIAL_OFFER_USAGE = (
    "فرمت درست: <code>/trialoffer درصد [مهلت به ساعت]</code>\n"
    "مثلاً <code>/trialoffer 20 24</code> یعنی ۲۰٪ تخفیف اولین خرید، با ۲۴ ساعت مهلت. "
    "<code>/trialoffer 0</code> خاموشش می‌کنه."
)


def trial_offer(reason: str, code: sqlite3.Row) -> str:
    """To a customer whose free trial is 'ending' or has 'ended', with their first-purchase code."""
    head = "⏳ <b>اکانت تستت داره تموم می‌شه</b>" if reason == "ending" else "⌛️ <b>اکانت تستت تموم شد</b>"
    until = f"تا {jalali_date(code['expires_at'] * 1000)} ساعت {clock(code['expires_at'] * 1000)}"
    return (
        f"{head}\n\n"
        f"اگه از سرعت و کیفیتش راضی بودی، {until} می‌تونی اولین اشتراکت رو با "
        f"<b>{fa(code['percent'])}٪ تخفیف</b> بخری.\n\n"
        "یکی از پلن‌های زیر رو انتخاب کن. تخفیف خودکار روی سفارشت اعمال می‌شه. 👇"
    )


def trial_unused(reason: str) -> str:
    """To a customer who took a free trial and never connected with it."""
    if reason == "ending":
        head = "👋 هنوز با اکانت تستت وصل نشدی و چند ساعت دیگه مهلتش تموم می‌شه."
        tail = "اگه جایی گیر کردی، به پشتیبانی پیام بده: /support"
    else:
        head = "👋 مهلت اکانت تستت تموم شد و باهاش وصل نشدی."
        tail = "اگه هنوز می‌خوای امتحانش کنی یا جایی گیر کردی، به پشتیبانی پیام بده: /support"
    return f"{head}\n\nراهنمای وصل شدن: /help\n{tail}"


def plan_button_discounted(plan: sqlite3.Row, final_price: int) -> str:
    return f"🏷 {plan['title']} | {toman(final_price)} تومان"


def trial_offer_status(percent: int, hours: int, made: int, used: int) -> str:
    if percent <= 0:
        lines = [
            "🎁 پیگیری اکانت تست <b>خاموشه</b>.",
            "برای روشن کردن: <code>/trialoffer 20 24</code> (۲۰٪ تخفیف اولین خرید، با ۲۴ ساعت مهلت)",
        ]
    else:
        lines = [
            f"🎁 پیگیری اکانت تست <b>روشنه</b>: {fa(percent)}٪ تخفیف اولین خرید، با {fa(hours)} ساعت مهلت.",
            "",
            "وقتی اکانت تست کسی داره تموم می‌شه یا تموم شده و هنوز چیزی نخریده، ربات یه بار براش پیام می‌فرسته. "
            "تخفیف خودکار روی اولین سفارشش اعمال می‌شه.",
        ]
    if made:
        lines += ["", f"تا حالا برای {fa(made)} نفر فرستاده شده و {fa(used)} نفر باهاش خریدن."]
    lines += ["", "تغییر: <code>/trialoffer درصد ساعت</code> | خاموش کردن: <code>/trialoffer 0</code>"]
    return "\n".join(lines)


def order_reminder_draft(order: sqlite3.Row, plan: sqlite3.Row, devices: int = 0) -> str:
    return (
        "🛒 <b>سفارشت نیمه‌کاره مونده</b>\n\n"
        + order_summary(order, plan, devices)
        + "\n\nاگه هنوز می‌خوایش، با دکمه‌های زیر ادامه بده."
    )


def order_reminder_receipt(order: sqlite3.Row, plan: sqlite3.Row) -> str:
    return (
        f"🧾 <b>سفارش #{fa(order['id'])} هنوز منتظر رسیده</b>\n"
        f"📦 {html.escape(plan['title'])} | {toman(order['final_price'])} تومان\n\n"
        "اگه واریز کردی، عکس رسید رو همین‌جا بفرست تا اشتراکت ساخته بشه.\n"
        "اگه هنوز واریز نکردی، با دکمه‌ی زیر شماره کارت رو دوباره ببین.\n"
        "اگه توی پرداخت مشکلی داشتی، به پشتیبانی پیام بده: /support"
    )


def renew_button(code: sqlite3.Row | None) -> str:
    return f"🔄 تمدید با {fa(code['percent'])}٪ تخفیف" if code is not None else "🔄 تمدید"


def reminder(reason: str, st: ServiceStatus) -> str:
    if reason == "days":
        return f"⏰ اشتراکت {fa(st.days_left)} روز دیگه تموم می‌شه. برای این‌که قطع نشی، همین الان تمدیدش کن."
    if reason == "traffic":
        return f"📊 از حجم اشتراکت فقط {fmt_bytes(st.remaining or 0)} مونده. برای این‌که قطع نشی، تمدیدش کن."
    return "⛔️ اشتراکت تموم شده. با تمدید، دوباره وصل می‌شی."


# ---- admin ------------------------------------------------------------------
def receipt_caption(order: sqlite3.Row, plan: sqlite3.Row | None, user: sqlite3.Row | None) -> str:
    kind = {"renew": "تمدید", "topup": "شارژ کیف پول"}.get(order["kind"], "خرید جدید")
    name = html.escape((user["first_name"] or "") if user else "")
    username = f" @{html.escape(user['username'])}" if user and user["username"] else ""
    code = f" (کد: {html.escape(order['discount_code'])})" if order["discount_code"] else ""
    plan_name = "📦 " + (html.escape(plan["title"]) if plan else "؟")
    if order["kind"] == "topup":
        plan_name = "👛 با تأیید، همین مبلغ به کیف پول مشتری اضافه می‌شه"
    text = (
        f"🧾 سفارش #{order['id']} | {kind}\n"
        f"👤 {name}{username} | <code>{order['tg_id']}</code>\n"
        f"{plan_name}\n"
        f"💰 مبلغ: <b>{toman(order['final_price'])} تومان</b>{code}"
    )
    if order["pay_method"] == "wallet":
        text += "\n👛 از کیف پول پرداخت شده. اگه ردش کنی، پولش به کیف پول مشتری برمی‌گرده."
    if order["usdt_amount"] is not None and (order["pay_method"] == "usdt" or order["usdt_tx"]):
        text += f"\n💎 با تتر: <code>{usdt_text(order['usdt_amount'])}</code> USDT"
        if order["usdt_tx"]:
            text += f' | <a href="{tronscan_link(order["usdt_tx"])}">تراکنش</a>'
    return text


def approved_by(name: str) -> str:
    return f"\n\n✅ تأیید شد ({html.escape(name)})"


def rejected_by(name: str) -> str:
    return f"\n\n❌ رد شد ({html.escape(name)})"


def fulfil_error(error: str) -> str:
    return (
        f"⚠️ ساخت اشتراک ناموفق بود:\n<code>{html.escape(error)}</code>\n\n"
        "سفارش هنوز در انتظاره. بعد از رفع مشکل، با /pending دوباره تأییدش کن."
    )


def stats_text(s: dict[str, int], money: bool = True, usage: Usage | None = None) -> str:
    """`money`: with what was paid, for admins; reviewers see the counts only. `usage`: the relay's traffic."""
    counts = (
        "📊 <b>آمار</b>\n\n"
        f"👥 کاربرها: {fa(s['users'])}\n"
        f"👤 مشتری‌ها (کسایی که اشتراک دارن): {fa(s.get('customers', 0))}\n"
        f"📦 اشتراک‌های فعال (بدون تست): {fa(s['services'])}\n"
        f"🎁 اکانت‌های تست داده‌شده: {fa(s['trials'])}\n"
        f"🧾 رسیدهای در انتظار: {fa(s['pending'])}"
    )
    if usage is not None:
        counts += f"\n📡 ترافیک سرور ایرانی: {_traffic_used(usage)}، مونده: {_gigs(usage.left)} گیگ"
    if not money:
        return counts
    return (
        counts + "\n\n"
        f"💰 دریافتی امروز: {toman(s['sales_today'])} تومان\n"
        f"💰 دریافتی ۳۰ روز اخیر: {toman(s['sales_30d'])} تومان ({fa(s['orders_30d'])} خرید و تمدید)\n"
        f"🎁 اشتراک‌های دستی ۳۰ روز اخیر: {fa(s.get('manual_30d', 0))}"
    ) + (
        f"\n👛 موجودی همه‌ی کیف پول‌ها: {toman(s.get('wallets', 0))} تومان"
        f" (شارژ ۳۰ روز اخیر: {toman(s.get('topups_30d', 0))} تومان)"
        if s.get("wallets") or s.get("topups_30d")
        else ""
    ) + (
        f"\n💎 پرداخت با تتر ۳۰ روز اخیر: {fa(s['usdt_30d'])} سفارش، {usdt_text(s['usdt_micro_30d'])} USDT"
        if s.get("usdt_30d")
        else ""
    )


def plans_text(plans: list[sqlite3.Row]) -> str:
    if not plans:
        return "هنوز پلنی نساختی. با /addplan یکی بساز."
    lines = ["📦 <b>پلن‌ها</b>", ""]
    for p in plans:
        status = "" if p["active"] else " (غیرفعال)"
        lines.append(
            f"#{p['id']}: {html.escape(p['title'])} | {fmt_gb(float(p['gb']))} | {fa(p['days'])} روز | {toman(p['price'])} تومان"
            + (f" | 💼 {toman(p['reseller_price'])}" if p["reseller_price"] is not None else "")
            + status
        )
    lines += ["", "✏️ برای ویرایش، دکمه‌ی همون پلن رو بزن."]
    return "\n".join(lines)


# ---- plan editor (admins) ----------------------------------------------------------------------
PLAN_FIELD_BUTTONS = {
    "gb": "📊 حجم", "price": "💰 قیمت", "days": "⏳ مدت", "title": "✏️ عنوان", "reseller_price": "💼 قیمت نمایندگی",
}
# words accepted in "/editplan 3 حجم 60 قیمت 180000"
PLAN_FIELD_WORDS = {
    "حجم": "gb", "گیگ": "gb", "gb": "gb",
    "قیمت": "price", "price": "price",
    "مدت": "days", "روز": "days", "days": "days",
    "عمده": "reseller_price", "نماینده": "reseller_price", "نمایندگی": "reseller_price", "reseller": "reseller_price",
}
EDITPLAN_USAGE = (
    "فرمت درست:\n"
    "<code>/editplan شماره</code>  ویرایش با دکمه\n"
    "<code>/editplan شماره حجم 60 قیمت 180000</code>  ویرایش سریع (حجم، مدت، قیمت یا عمده)\n"
    "<code>/editplan شماره عمده 120000</code>  قیمت برای نماینده‌ها (۰ = به نماینده‌ها فروخته نمی‌شه)\n\n"
    "شماره‌ی پلن‌ها رو با /plans ببین."
)
PLAN_NOT_FOUND = "پلنی با این شماره نیست. شماره‌ها رو با /plans ببین."
PLAN_BAD_VALUE = (
    "این مقدار درست نیست. حجم و مدت باید بیشتر از صفر باشن و قیمت صفر یا بیشتر. "
    "دوباره بفرست، یا برای لغو /cancel رو بزن."
)
PLAN_SAVED = "✅ ذخیره شد."
PLAN_EDITOR_CLOSED = "✏️ ویرایش پلن بسته شد."


def plan_editor(plan: sqlite3.Row) -> str:
    state = "✅ فعال (توی لیست خرید هست)" if plan["active"] else "🚫 غیرفعال (توی لیست خرید نیست)"
    return (
        f"✏️ <b>ویرایش پلن #{fa(plan['id'])}</b>\n\n"
        f"📦 عنوان: {html.escape(plan['title'])}\n"
        f"📊 حجم: {fmt_gb(float(plan['gb']))}\n"
        f"⏳ مدت: {fa(plan['days'])} روز\n"
        f"💰 قیمت: {toman(int(plan['price']))} تومان\n"
        f"💼 قیمت نمایندگی: {reseller_price_text(plan)}\n"
        f"وضعیت: {state}\n\n"
        "تغییرها روی اشتراک‌های فروخته‌شده اثر ندارن، و سفارش‌هایی که قبلاً ثبت شدن با همون چیزی که مشتری دیده انجام می‌شن.\n\n"
        "چی رو عوض کنم؟"
    )


def plan_ask(plan: sqlite3.Row, field: str) -> str:
    current = {
        "gb": fmt_gb(float(plan["gb"])),
        "price": f"{toman(int(plan['price']))} تومان",
        "days": f"{fa(plan['days'])} روز",
        "title": html.escape(plan["title"]),
        "reseller_price": reseller_price_text(plan),
    }[field]
    ask = {
        "gb": "حجم جدید رو به گیگ بفرست، مثلاً <code>60</code>",
        "price": "قیمت جدید رو به تومان بفرست، مثلاً <code>180000</code>",
        "days": "مدت جدید رو به روز بفرست، مثلاً <code>30</code>",
        "title": "عنوان جدید رو بفرست",
        "reseller_price": "قیمت این پلن برای نماینده‌ها رو به تومان بفرست، مثلاً <code>120000</code> (۰ یعنی به نماینده‌ها فروخته نمی‌شه)",
    }[field]
    return f"✏️ پلن #{fa(plan['id'])}: {ask}.\nالان: {current}\n\nبرای لغو /cancel رو بزن."


def codes_text(codes: list[sqlite3.Row]) -> str:
    if not codes:
        return "کد تخفیف فعالی نداری. با /addcode یکی بساز."
    lines = ["🏷 <b>کدهای تخفیف</b>", ""]
    for c in codes:
        uses = f"{fa(c['used'])}/{fa(c['max_uses'])}" if c["max_uses"] else f"{fa(c['used'])}/∞"
        expiry = f" | تا {jalali_date(c['expires_at'] * 1000)}" if c["expires_at"] else ""
        lines.append(f"<code>{html.escape(c['code'])}</code> | {fa(c['percent'])}٪ | استفاده: {uses}{expiry}")
    return "\n".join(lines)


# ---- staff: users and subscriptions made by hand -----------------------------------
ORDER_KINDS = {
    "new": "خرید",
    "renew": "تمدید",
    "topup": "شارژ کیف پول",
    "manual": "دستی",
    "manual_renew": "تمدید دستی",
    "resell": "فروش نمایندگی",
    "resell_renew": "تمدید نمایندگی",
}
ORDER_STATES = {
    "draft": "پیش‌نویس",
    "awaiting_receipt": "منتظر رسید",
    "pending": "در انتظار تأیید",
    "processing": "در حال ساخت",
    "approved": "تأیید شده",
    "rejected": "رد شده",
    "cancelled": "لغو شده",
    "expired": "مهلت پرداخت تموم شد",
}


def person(user: sqlite3.Row) -> str:
    """'Ali (@ali)' or 'Ali (123)' for staff messages."""
    name = user["first_name"] or str(user["tg_id"])
    handle = f"@{user['username']}" if user["username"] else str(user["tg_id"])
    return f"{name} ({handle})"


def user_info(
    user: sqlite3.Row,
    services: list[tuple[int, str, ServiceStatus | None, str]],
    orders: list[sqlite3.Row],
    hidden: int = 0,
) -> str:
    username = f" @{html.escape(user['username'])}" if user["username"] else ""
    lines = [
        f"👤 {html.escape(user['first_name'] or '')}{username} | <code>{user['tg_id']}</code>",
        f"🎁 اکانت تست: {'گرفته' if user['trial_used'] else 'نگرفته'}",
        f"👛 کیف پول: {toman(user['balance'])} تومان",
        f"📈 از کجا اومده: {source_name(user['source'] or ('~ref' if user['referrer_id'] else '~direct'))}",
        "",
        "📦 <b>اشتراک‌ها:</b>",
    ]
    if not services:
        lines.append("—")
    for number, title, status, email in services:
        block = service_info(title, status) if status is not None else service_unavailable(title)
        lines += [f"{fa(number)}. {block}", f"<code>{html.escape(email)}</code>", ""]
    if hidden:
        lines += [f"(و {fa(hidden)} اشتراک قدیمی‌تر)", ""]
    lines.append("🧾 <b>آخرین سفارش‌ها:</b>")
    lines += [
        f"• #{fa(o['id'])} | {ORDER_KINDS.get(o['kind'], o['kind'])} | {ORDER_STATES.get(o['status'], o['status'])}"
        f" | {toman(o['final_price'])} تومان"
        + (" | 💎 تتر" if o["pay_method"] == "usdt" or o["usdt_tx"] else "")
        + (" | 👛 از کیف پول" if o["pay_method"] == "wallet" else "")
        for o in orders
    ] or ["—"]
    return "\n".join(lines)


def give_choose(customer: str) -> str:
    return f"🎁 ساخت اشتراک دستی برای {html.escape(customer)}\nیه پلن انتخاب کن:"


def give_confirm(customer: str, title: str, gb: float, days: int) -> str:
    return (
        "🎁 <b>ساخت اشتراک دستی</b>\n\n"
        f"👤 برای: {html.escape(customer)}\n"
        f"📦 {html.escape(title)}\n"
        f"📊 حجم: {fmt_gb(gb)}\n"
        f"⏳ مدت: {fa(days)} روز، از اولین باری که وصل بشه\n\n"
        "بسازم؟"
    )


def renew_choose(customer: str, title: str) -> str:
    return f"🔄 تمدید دستی «{html.escape(title)}» برای {html.escape(customer)}\nیه پلن انتخاب کن:"


def renew_confirm(customer: str, title: str, plan: sqlite3.Row) -> str:
    return (
        "🔄 <b>تمدید دستی</b>\n\n"
        f"👤 برای: {html.escape(customer)}\n"
        f"📦 اشتراک: {html.escape(title)}\n"
        f"➕ پلن: {html.escape(plan['title'])} ({fmt_gb(float(plan['gb']))}، {fa(plan['days'])} روز)\n\n"
        "حجم اشتراک دوباره پر می‌شه و روزهای پلن بهش اضافه می‌شه. انجام بدم؟"
    )


def manual_ready(title: str, gb: float, days: int, link: str, devices: int = 0) -> str:
    extra = devices_line(devices) + "\n" if devices > 0 else ""
    return (
        "🎁 یه اشتراک جدید برات ساخته شد!\n\n"
        f"📦 {html.escape(title)}\n"
        f"📊 حجم: {fmt_gb(gb)}\n"
        f"⏳ مدت: {fa(days)} روز، از اولین باری که وصل بشی\n"
        f"{extra}\n"
        f"🔗 لینک اشتراک (برای کپی روش بزن):\n<code>{html.escape(link)}</code>\n\n"
        "برای راهنمای وصل شدن، دکمه‌ی «📚 آموزش اتصال» رو بزن."
    )


def staff_done(link: str, delivered: bool) -> str:
    if delivered:
        note = "📨 لینک برای مشتری هم فرستاده شد."
    else:
        note = "⚠️ ربات نتونست برای مشتری پیام بفرسته (شاید ربات رو بلاک کرده). لینک رو خودت براش بفرست."
    return f"✅ انجام شد.\n\n🔗 <code>{html.escape(link)}</code>\n\n{note}"


def audit_give(staff: str, customer: str, title: str, gb: float, days: int) -> str:
    return (
        f"🧾 {html.escape(staff)} یه اشتراک دستی ساخت:\n"
        f"📦 {html.escape(title)} ({fmt_gb(gb)}، {fa(days)} روز)\n👤 برای {html.escape(customer)}"
    )


def audit_renew(staff: str, customer: str, plan: sqlite3.Row) -> str:
    return (
        f"🧾 {html.escape(staff)} یه اشتراک رو دستی تمدید کرد:\n"
        f"📦 {html.escape(plan['title'])}\n👤 برای {html.escape(customer)}"
    )


def custom_title(gb: float) -> str:
    return f"اشتراک {fmt_gb(gb)}"


def manual_error(error: str) -> str:
    return f"⚠️ انجام نشد:\n<code>{html.escape(error)}</code>\n\nبعد از رفع مشکل دوباره امتحان کن."


def limit_applied(devices: int, changed: int, kept: int, failed: int) -> str:
    lines = [
        f"📱 محدودیت {fa(devices)} دستگاه اعمال شد.",
        "",
        f"✅ اشتراک‌هایی که محدودیت گرفتن: {fa(changed)}",
        f"↩️ اشتراک‌هایی که از قبل محدودیت داشتن و دست نخوردن: {fa(kept)}",
    ]
    if failed:
        lines.append(f"⚠️ ناموفق (توی لاگ ربات رو ببین): {fa(failed)}")
    return "\n".join(lines)


def limit_cleared(changed: int, free: int, failed: int) -> str:
    lines = [
        "📱 محدودیت دستگاه خاموشه (<code>IP_LIMIT=0</code>) و از روی اشتراک‌ها برداشته شد.",
        "",
        f"✅ اشتراک‌هایی که محدودیتشون برداشته شد: {fa(changed)}",
        f"↩️ اشتراک‌هایی که از قبل محدودیت نداشتن: {fa(free)}",
    ]
    if failed:
        lines.append(f"⚠️ ناموفق (توی لاگ ربات رو ببین): {fa(failed)}")
    lines += [
        "",
        "برای گذاشتن محدودیت، توی <code>.env</code> مثلاً بذار <code>IP_LIMIT=2</code>، ربات رو ری‌استارت کن و دوباره "
        "/applylimit رو بزن. اگه مشتری‌ها از یه سرور واسط یا CDN وصل می‌شن، محدودیت نذار: همه با آی‌پی همون واسط دیده می‌شن.",
    ]
    return "\n".join(lines)


LIMIT_BEHIND_RELAY = (
    "⚠️ <b>محدودیت دستگاه (IP_LIMIT) روشنه، ولی مشتری‌ها از سرور واسط وصل می‌شن</b>\n"
    "پنل همه‌ی مشتری‌ها رو با آی‌پی سرور واسط می‌بینه، فکر می‌کنه یه نفر از چند دستگاه وصله و Fail2ban همون آی‌پی رو "
    "می‌بنده. اون‌وقت همه با هم قطع می‌شن.\n\n"
    "توی <code>.env</code> بذار <code>IP_LIMIT=0</code>، ربات رو ری‌استارت کن و /applylimit رو بزن."
)


# ---- the bot's Telegram profile (set by the bot when it starts) ----------------------------
# Menus of commands: (command, description). Users see the first list; staff see theirs on top.
USER_COMMANDS = [
    ("start", "منوی اصلی"),
    ("buy", "خرید اشتراک"),
    ("my", "اشتراک‌های من"),
    ("wallet", "کیف پول و شارژش"),
    ("trial", "اکانت تست رایگان"),
    ("invite", "دعوت دوستان و کد تخفیف"),
    ("help", "آموزش اتصال"),
    ("support", "پشتیبانی"),
]
REVIEWER_COMMANDS = [
    ("admin", "راهنمای بررسی رسیدها"),
    ("pending", "رسیدهای در انتظار تأیید"),
    ("stats", "تعداد مشتری‌ها و اشتراک‌ها"),
    ("servers", "وضعیت سرورها از داخل ایران"),
    ("tunnels", "مسیرهای سرور ایرانی"),
    ("traffic", "ترافیک سرور ایرانی"),
    ("user", "اشتراک‌ها و سفارش‌های یه کاربر"),
    ("give", "ساخت اشتراک دستی"),
]
RESELLER_COMMANDS = [("reseller", "پنل نمایندگی")]
ADMIN_COMMANDS = [
    ("admin", "راهنمای مدیریت"),
    ("stats", "آمار فروش"),
    ("pending", "رسیدهای در انتظار تأیید"),
    ("servers", "وضعیت سرورها از داخل ایران"),
    ("tunnels", "مسیرهای سرور ایرانی"),
    ("traffic", "ترافیک سرور ایرانی"),
    ("plans", "پلن‌ها و ویرایششون"),
    ("editplan", "ویرایش پلن"),
    ("addplan", "ساختن پلن"),
    ("codes", "کدهای تخفیف"),
    ("addcode", "ساختن کد تخفیف"),
    ("user", "اشتراک‌ها و سفارش‌های یه کاربر"),
    ("give", "ساخت اشتراک دستی"),
    ("broadcast", "پیام همگانی"),
    ("applylimit", "اعمال محدودیت دستگاه روی اشتراک‌های قبلی"),
    ("ads", "نتیجه‌ی لینک‌های تبلیغ"),
    ("adlink", "ساختن لینک برای یه تبلیغ"),
    ("usdtrate", "نرخ تتر برای پرداخت با تتر"),
    ("trialoffer", "تخفیف اولین خرید بعد از اکانت تست"),
    ("inbounds", "ورودی‌های پنل"),
    ("resellers", "نماینده‌های فروش"),
    ("addreseller", "نماینده کردن یه کاربر"),
    ("requests", "درخواست‌های نمایندگی"),
]


def bot_short_description(brand: str) -> str:
    """Profile 'about' text and link previews (at most 120 characters)."""
    return f"🚀 {brand} | خرید اشتراک VPN پرسرعت و پایدار، با تحویل فوری و پشتیبانی"


def bot_description(brand: str, trial: bool, referral: bool) -> str:
    """What a new user sees in the empty chat before pressing Start (at most 512 characters)."""
    lines = [
        f"👋 به ربات {brand} خوش اومدی!",
        "",
        "اینجا می‌تونی:",
        "• اشتراک VPN پرسرعت و پایدار بخری و فوری تحویل بگیری",
        "• حجم و تاریخ انقضای اشتراکت رو ببینی و تمدیدش کنی",
    ]
    if trial:
        lines.append("• اکانت تست رایگان بگیری و قبل از خرید امتحانش کنی")
    if referral:
        lines.append("• با دعوت دوستات کد تخفیف هدیه بگیری")
    lines += ["", "برای شروع، دکمه‌ی «شروع» رو بزن 👇"]
    return "\n".join(lines)


# ---- ad tracking ------------------------------------------------------------------------------
ADLINK_USAGE = (
    "فرمت درست: <code>/adlink اسم</code>\n"
    "اسم فقط حروف انگلیسی، عدد و _ (حداکثر ۴۰ حرف)، مثلاً <code>/adlink techchannel</code>"
)
ADS_USAGE = "فرمت درست: <code>/ads</code> برای همه‌ی زمان‌ها، یا <code>/ads 30</code> برای کاربرهای ۳۰ روز اخیر."


def source_name(src: str) -> str:
    return {"~ref": "دعوت دوستان", "~direct": "بدون لینک تبلیغ"}.get(src, f"تبلیغ «{src}»")


def adlink(name: str, link: str) -> str:
    return (
        f"🔗 لینک تبلیغ «{html.escape(name)}»:\n<code>{html.escape(link)}</code>\n\n"
        "همین لینک رو توی پست تبلیغ بذار. هر کس اولین بار از این لینک ربات رو استارت کنه، "
        "به حساب این تبلیغ نوشته می‌شه. نتیجه رو با /ads ببین."
    )


def ads_report(rows: list[sqlite3.Row], days: int) -> str:
    period = f"کاربرهای {fa(days)} روز اخیر" if days else "همه‌ی کاربرها"
    lines = [f"📈 <b>از کجا اومدن؟</b> ({period})", ""]
    if not rows:
        lines.append("هنوز کاربری توی این بازه نیومده.")
    for r in rows:
        rate = f" ({fa(round(100 * r['buyers'] / r['users']))}٪)" if r["users"] else ""
        lines.append(
            f"• {html.escape(source_name(r['src']))}: {fa(r['users'])} نفر، {fa(r['buyers'])} خریدار{rate}، "
            f"{toman(int(r['sales']))} تومان"
        )
    lines += ["", "فروش یعنی جمع همه‌ی خریدها و تمدیدهای تأییدشده‌ی همین کاربرها. لینک تبلیغ جدید: /adlink"]
    return "\n".join(lines)


# ---- USDT (TRC20) payments ---------------------------------------------------------------------
BTN_PAY_CARD = "💳 کارت به کارت"
BTN_PAY_USDT = "💎 پرداخت با تتر"
USDT_OFF = "پرداخت با تتر الان فعال نیست. لطفاً از کارت به کارت استفاده کن."
USDT_ASSIGN_DONE = "این واریز یا این سفارش قبلاً رسیدگی شده."
USDT_BACK = "✅ بررسی پرداخت‌های تتر دوباره کار می‌کنه و واریزهای این مدت هم بررسی می‌شن."
USDT_RATE_USAGE = (
    "فرمت درست: <code>/usdtrate 105000</code>\n"
    "عدد، قیمت هر تتر به <b>تومانه</b> (نه ریال). <code>/usdtrate 0</code> پرداخت با تتر رو خاموش می‌کنه."
)


def usdt_payment(
    order_id: int, amount: int, toman_price: int, wallet: str, deadline: int, minutes: int, topup: bool = False
) -> str:
    """`wallet` is the shop's TRON address. `topup`: the order tops up the customer's wallet in the bot."""
    value = usdt_text(amount)
    arrives = "کیف پولت توی ربات خودکار شارژ می‌شه" if topup else "اشتراکت خودکار همین‌جا میاد"
    return (
        f"💎 <b>پرداخت با تتر (USDT)</b> | سفارش #{fa(order_id)}\n\n"
        f"مبلغ دقیق: <code>{value}</code> USDT\n"
        f"(معادل {toman(toman_price)} تومان)\n\n"
        "به این آدرس، فقط روی شبکه‌ی <b>TRON (TRC20)</b>:\n"
        f"<code>{html.escape(wallet)}</code>\n"
        "(برای کپی، روی مبلغ و آدرس بزن)\n\n"
        "⚠️ با شبکه‌های دیگه (مثل ERC20 یا BEP20) نفرست؛ پولت از دست می‌ره.\n"
        f"⚠️ مبلغی که به این آدرس <b>می‌رسه</b> باید دقیقاً <b>{value}</b> باشه، چون ربات پرداختت رو از روی همین "
        "مبلغ پیدا می‌کنه. اگه صرافی یا کیف پولت کارمزد رو از خود مبلغ کم می‌کنه، کارمزد رو هم بهش اضافه کن.\n"
        f"⏳ تا ساعت {clock(deadline * 1000)} ({fa(minutes)} دقیقه) وقت داری.\n\n"
        f"بعد از واریز کار دیگه‌ای لازم نیست: معمولاً چند دقیقه بعد {arrives}.\n"
        "اگه مبلغ دیگه‌ای فرستادی، اسکرین‌شات انتقال رو همین‌جا بفرست تا دستی بررسی بشه."
    )


def usdt_expired(order_id: int, hours: int, topup: bool = False) -> str:
    again = "اگه هنوز می‌خوای شارژ کنی، دوباره از «👛 کیف پول» شروع کن" if topup else "اگه هنوز می‌خوای بخری، یه سفارش جدید بساز"
    arrives = "کیف پولت خودکار شارژ می‌شه" if topup else "اشتراکت خودکار ساخته می‌شه"
    return (
        f"⌛️ مهلت پرداخت تتر برای سفارش #{fa(order_id)} تموم شد.\n\n"
        f"اگه هنوز چیزی نفرستادی، دیگه نفرست؛ {again} تا مبلغ از نو حساب بشه.\n"
        f"اگه همین الان فرستادی، نگران نباش: تا {fa(hours)} ساعت، هر وقت همون مبلغ برسه {arrives}."
    )


def usdt_sale(caption: str, by: str | None = None, topup: bool = False) -> str:
    done = "کیف پول شارژ شد" if topup else "اشتراک تحویل شد"
    head = (
        f"💎 <b>واریز تتر به سفارش وصل شد و {done}</b> ({html.escape(by)})"
        if by
        else f"💎 <b>پرداخت تتر رسید و خودکار {done}</b>"
    )
    return f"{head}\n\n{caption}"


def usdt_after_delivery(caption: str) -> str:
    return (
        "💎 <b>واریز تتر برای سفارشی رسید که قبلاً تحویل شده بود</b>\n"
        "مشتری بعد از انتخاب تتر، کارت به کارت رو زده بود. اگه دو بار پرداخت کرده، باهاش هماهنگ کن.\n\n"
        f"{caption}"
    )


def usdt_paid_suffix(by: str | None = None) -> str:
    return f"\n\n💎 با پرداخت تتر تأیید شد ({html.escape(by)})" if by else "\n\n💎 با پرداخت تتر خودکار تأیید شد"


def usdt_assigned(order_id: int, by: str) -> str:
    return f"\n\n✅ به سفارش #{fa(order_id)} وصل شد ({html.escape(by)})"


def usdt_assign_button(order_id: int) -> str:
    return f"✅ سفارش #{fa(order_id)}: تحویل بده"


def usdt_unmatched(
    amount: int, sender: str, paid_at: int, tx_id: str, candidates: list[tuple[sqlite3.Row, sqlite3.Row | None]]
) -> str:
    lines = [
        "💎 <b>یه واریز تتر رسید که با هیچ سفارشی جور نشد</b>",
        "",
        f"💰 مبلغ: <code>{usdt_text(amount)}</code> USDT",
        f"👛 از: <code>{html.escape(sender or '؟')}</code>",
        f"🕒 {jalali_date(paid_at)} ساعت {clock(paid_at)}",
        f'🔗 <a href="{tronscan_link(tx_id)}">تراکنش در Tronscan</a>',
        "",
    ]
    if candidates:
        lines.append("سفارش‌های باز تتر، به ترتیب نزدیک‌ترین مبلغ:")
        for order, user in candidates:
            who = html.escape(person(user)) if user is not None else f"<code>{order['tg_id']}</code>"
            lines.append(f"• #{fa(order['id'])} | {who} | باید <code>{usdt_text(order['usdt_amount'])}</code> می‌رسید")
        lines += [
            "",
            "اگه این واریز مال یکی از این سفارش‌هاست (مثلاً صرافی کارمزد رو از مبلغ کم کرده)، "
            "دکمه‌ی همون سفارش رو بزن تا اشتراکش تحویل بشه.",
        ]
    else:
        lines.append("الان سفارش باز تتری نیست. اگه مشتری پیام داد، با /user و /give کارش رو راه بنداز.")
    return "\n".join(lines)


def usdt_trouble(error: str) -> str:
    return (
        "⚠️ <b>بررسی پرداخت‌های تتر الان کار نمی‌کنه</b>\n"
        f"<code>{html.escape(error)}</code>\n\n"
        "تا وقتی درست بشه، پرداخت‌های تتر خودکار تأیید نمی‌شن؛ بعدش واریزهای این مدت خودکار بررسی می‌شن. "
        "اگه زیاد طول کشید، یه کلید رایگان از trongrid.io بگیر و با <code>bash install.sh usdt</code> واردش کن."
    )


def usdt_rate_info(
    rate: int, updated_at: int | None, wallet_set: bool, example: tuple[str, int, int] | None
) -> str:
    if rate <= 0:
        lines = ["💎 پرداخت با تتر <b>خاموشه</b>."]
        if wallet_set:
            lines.append("برای روشن کردن، قیمت هر تتر رو به تومان بفرست، مثلاً <code>/usdtrate 105000</code>")
        else:
            lines.append("اول روی سرور آدرس کیف پول رو تنظیم کن: <code>bash install.sh usdt</code>")
        return "\n".join(lines)
    lines = [f"💎 نرخ تتر: <b>{toman(rate)} تومان</b>"]
    if updated_at:
        lines.append(f"🕒 تنظیم‌شده: {jalali_date(updated_at * 1000)} ساعت {clock(updated_at * 1000)}")
    if example:
        title, price, amount = example
        lines.append(f"مثلاً «{html.escape(title)}» ({toman(price)} تومان) می‌شه <code>{usdt_text(amount)}</code> USDT.")
    if rate >= 1_000_000:
        lines.append("⚠️ این عدد خیلی بزرگه. مطمئنی به تومانه، نه ریال؟")
    lines.append("")
    if wallet_set:
        lines.append("✅ دکمه‌ی «پرداخت با تتر» برای مشتری‌ها فعاله.")
    else:
        lines.append(
            "⚠️ آدرس کیف پول (USDT_WALLET) هنوز تنظیم نشده، پس دکمه‌ی تتر نشون داده نمی‌شه. "
            "روی سرور بزن: <code>bash install.sh usdt</code>"
        )
    lines.append("نرخ تازه: <code>/usdtrate عدد</code> | خاموش کردن: <code>/usdtrate 0</code>")
    return "\n".join(lines)


# ---- server checks from Iran -------------------------------------------------------------------
MONITOR_OFF = "بررسی سرورها خاموشه. برای روشن کردن، توی .env بذار MONITOR_MINUTES=10 و ربات رو ری‌استارت کن."
MONITOR_NO_TARGETS = (
    "هنوز سروری برای بررسی پیدا نشد. ربات آدرس سرورها رو از سابسکریپشن یه اشتراک فعال می‌خونه؛ "
    "اگه هنوز اشتراکی نیست، آدرس‌ها رو توی MONITOR_TARGETS بذار (مثلاً 1.2.3.4:443)."
)
MONITOR_CHECKING = "⏳ دارم سرورها رو از داخل ایران چک می‌کنم. حدود نیم دقیقه طول می‌کشه…"
MONITOR_BUSY = "یه بررسی همین الان در جریانه، چند لحظه صبر کن."
MONITOR_BACK = "✅ بررسی سرورها از داخل ایران دوباره کار می‌کنه."
BTN_RECHECK = "🔄 دوباره چک کن"
_STATE_ICON = {"up": "🟢", "partial": "🟡", "blocked": "🔴", "down": "⚫️", "unknown": "⚪️"}


def _state_text(probe: Probe, seen_up: bool) -> str:
    state = probe.state
    if state == "up":
        return "از ایران وصل می‌شه"
    if state == "partial":
        return "از بعضی شهرهای ایران وصل نمی‌شه: " + "، ".join(probe.iran_failed)
    if state == "blocked":
        return "از ایران وصل نمی‌شه ولی از خارج وصل می‌شه، یعنی احتمالاً فیلتر شده"
    if state == "down" and not seen_up:
        return "تا حالا از هیچ جا جواب نداده؛ اگه این یه سرور واقعیه، روشن بودنش رو چک کن"
    if state == "down":
        return "از هیچ جا وصل نمی‌شه، یعنی سرور یا Xray خاموشه یا پورتش بسته‌ست"
    return "از check-host جوابی نیومد" + (f": {probe.error}" if probe.error else "")


def _probe_lines(probe: Probe, seen_up: bool = True) -> list[str]:
    endpoint = probe.endpoint
    lines = [f"{_STATE_ICON[probe.state]} <b>{html.escape(endpoint.name)}</b> <code>{html.escape(endpoint.target)}</code>"]
    if probe.state != "unknown":
        lines.append(
            f"   ایران {fa(probe.iran_ok)} از {fa(probe.iran_total)} | خارج {fa(probe.abroad_ok)} از {fa(probe.abroad_total)}"
        )
    lines.append("   " + html.escape(_state_text(probe, seen_up)))
    return lines


def servers_report(probes: list[Probe], iran_cities: list[str], seen_up: set[str]) -> str:
    lines = ["📡 <b>وضعیت سرورها از داخل ایران</b>", ""]
    for probe in probes:
        lines += _probe_lines(probe, probe.endpoint.target in seen_up)
    lines += [
        "",
        f"نودهای ایران (check-host): {html.escape('، '.join(iran_cities))}",
        "این نودها توی دیتاسنترن. اختلالی که فقط روی یه اپراتور باشه، یا اتصال رو باز بذاره و فقط کندش کنه، اینجا دیده نمی‌شه.",
    ]
    return "\n".join(lines)


def servers_down(probes: list[Probe]) -> str:
    lines = ["🚨 <b>مشکل دسترسی به سرور</b>", ""]
    for probe in probes:
        lines += _probe_lines(probe)
        if probe.report:
            lines.append(f'   <a href="{html.escape(probe.report)}">جزئیات در check-host</a>')
    states = {probe.state for probe in probes}
    lines.append("")
    if states & {"blocked", "partial"}:
        lines.append(
            "اگه همه‌ی پورت‌های یه آی‌پی از ایران بسته شدن، خود آی‌پی فیلتر شده: از شرکت سرور آی‌پی جدید بگیر "
            "و آدرس رو توی پنل و Cloudflare عوض کن. تا اون موقع مشتری‌ها می‌تونن از کانفیگ‌های سرور دیگه استفاده کنن."
        )
    if "down" in states:
        lines.append("برای سروری که از هیچ جا وصل نمی‌شه، روشن بودن سرور، Xray (با x-ui status) و فایروال رو چک کن.")
    return "\n".join(lines)


def _duration(seconds: float) -> str:
    minutes = max(1, round(seconds / 60))
    return f"{fa(minutes)} دقیقه" if minutes < 90 else f"{fa(round(minutes / 60))} ساعت"


def servers_back(items: list[tuple[Probe, float]]) -> str:
    lines = ["✅ <b>دوباره از ایران وصل می‌شه</b>", ""]
    for probe, seconds in items:
        endpoint = probe.endpoint
        lines.append(
            f"🟢 <b>{html.escape(endpoint.name)}</b> <code>{html.escape(endpoint.target)}</code> "
            f"(بعد از حدود {_duration(seconds)})"
        )
    return "\n".join(lines)


def monitor_trouble(error: str) -> str:
    return (
        "⚠️ <b>بررسی سرورها از داخل ایران الان کار نمی‌کنه</b>\n"
        f"<code>{html.escape(error)}</code>\n\n"
        "تا وقتی درست بشه، اگه سروری فیلتر بشه ربات خبرت نمی‌کنه. معمولاً مشکل از خود check-host هست و خودش درست می‌شه."
    )


# ---- Iranian relay health -----------------------------------------------------------------------
RELAY_OFF = "گزارش سلامت سرور ایرانی خاموشه. برای روشن کردن، روی سرور اصلی بزن: bash install.sh relay"
RELAY_NO_REPORT = (
    "هنوز گزارشی از سرور ایرانی نرسیده. دستوری که bash install.sh relay روی سرور اصلی نشون داد، "
    "روی سرور ایرانی اجرا شده؟"
)
RELAY_BACK = "✅ گزارش‌های سرور ایرانی دوباره می‌رسن."
RELAY_FIXED = "✅ بررسی خودکار سرور ایرانی دوباره درست کار می‌کنه."


def relay_down(checks: list[dict], working: list[str]) -> str:
    lines = ["🚨 <b>یه مسیر از سرور ایرانی کار نمی‌کنه</b>", ""]
    for check in checks:
        lines += [f"❌ <b>{html.escape(check['name'])}</b>", f"<code>{html.escape(check['detail'])}</code>"]
    lines.append("")
    if working:
        names = "، ".join(f"<b>{html.escape(name)}</b>" for name in working)
        lines.append(f"مسیرهای سالم: {names}. مشتری‌ها می‌تونن از این‌ها وصل بشن.")
    else:
        lines.append("⚠️ هیچ مسیر سالمی نمونده.")
    lines.append(
        "اگه این مسیر مستقیم به یه سرور خارجی می‌ره، احتمالاً آی‌پی اون سرور محدود شده: با تست دانلود مطمئن شو "
        "و آی‌پیش رو عوض کن. اگه از کلادفلر رد می‌شه، سرور اصلی و رکوردهای کلادفلر رو چک کن."
    )
    return "\n".join(lines)


def relay_back(checks: list[dict]) -> str:
    lines = ["✅ <b>مسیر دوباره کار می‌کنه</b>", ""]
    lines += [f"✅ <b>{html.escape(c['name'])}</b>: {html.escape(c['detail'])}" for c in checks]
    return "\n".join(lines)


def relay_error(error: str) -> str:
    return (
        "⚠️ <b>بررسی خودکار سرور ایرانی خطا داد</b>\n"
        f"<code>{html.escape(error)}</code>\n\n"
        "تا درست بشه، از خراب شدن مسیرها خبردار نمی‌شی. برای دیدن جزئیات، روی سرور ایرانی بزن:\n"
        "<code>journalctl -u zyron-relay-check -n 30 --no-pager</code>"
    )


def relay_stale(minutes: int) -> str:
    return (
        "⚠️ <b>از سرور ایرانی گزارشی نمی‌رسه</b>\n"
        f"آخرین گزارش {fa(minutes)} دقیقه پیش رسیده.\n\n"
        "یا خود سرور ایرانی خاموش یا قطعه، یا راهش به کلادفلر بسته شده، یا بررسی خودکارش متوقف شده. "
        "روی سرور ایرانی بزن:\n<code>systemctl status zyron-relay-check.timer</code>"
    )


def relay_status(report: dict, now: int, usage: Usage | None = None) -> str:
    at = int(report.get("at") or 0)
    lines = [
        "🛰 <b>مسیرهای سرور ایرانی</b>",
        f"آخرین گزارش: ساعت {clock(at * 1000)}، {fa(max(0, (now - at) // 60))} دقیقه پیش",
        "",
    ]
    if report.get("error"):
        lines.append(f"⚠️ خطا: <code>{html.escape(str(report['error']))}</code>")
    for check in report.get("checks") or []:
        mark = "✅" if check.get("ok") else "❌"
        lines.append(f"{mark} <b>{html.escape(str(check.get('name')))}</b>: {html.escape(str(check.get('detail')))}")
    if usage is not None:
        lines += ["", f"📊 ترافیک: {_traffic_used(usage)}. جزئیات: /traffic"]
    return "\n".join(lines)


# ---- the relay's traffic allowance -------------------------------------------------------------
RELAY_TRAFFIC_USAGE = (
    "دو عددی که پنل شرکت سرور ایرانی برای ترافیک نشون می‌ده رو بفرست: اول مصرف‌شده، بعد کل، هر دو به گیگ.\n"
    "مثلاً اگه پنل نوشته <code>4.63 / 50 GB</code>، بفرست:\n"
    "<code>/traffic 4.63 50</code>\n\n"
    "خاموش کردن هشدار ترافیک: <code>/traffic off</code>"
)
RELAY_TRAFFIC_ADMIN_ONLY = "فقط مدیر می‌تونه عددهای ترافیک رو عوض کنه. برای دیدن وضعیت، /traffic رو بدون عدد بفرست."
RELAY_TRAFFIC_NOT_COUNTING = (
    "⚠️ سرور ایرانی هنوز مصرفش رو برای ربات نمی‌فرسته، پس این عدد جلو نمی‌ره. روی سرور اصلی "
    "<code>bash install.sh relay</code> رو بزن و دستوری که می‌ده رو دوباره روی سرور ایرانی اجرا کن."
)
RELAY_TRAFFIC_ACTION = (
    "اگه تموم بشه، ممکنه همه‌ی مشتری‌ها قطع بشن. از پنل شرکت سرور ایرانی ترافیک بخر و بعد دو عدد جدید پنل رو "
    "به ربات بده: <code>/traffic مصرف‌شده کل</code>\n"
    "اگه قبلاً خریدی یا دوره‌ی جدید شروع شده، فقط همون دو عدد رو بده."
)


def _gigs(size: float) -> str:
    """Bytes as a number of GB, e.g. '۱۲.۴'."""
    return fa(f"{size / TRAFFIC_GB:.1f}".rstrip("0").rstrip("."))


def _traffic_used(usage: Usage) -> str:
    return f"{_gigs(usage.used)} از {_gigs(usage.total)} گیگ ({fa(int(usage.percent))}٪)"


def _traffic_days(days: float) -> str:
    return "کمتر از یه روز" if days < 1 else f"حدود {fa(round(days))} روز"


def _traffic_age(usage: Usage, now: int) -> str:
    return fa(max(0, now - usage.synced_at) // 86400)


def relay_traffic(usage: Usage | None, counting: bool, now: int, before: Usage | None = None) -> str:
    """The answer to /traffic. `before` is the bot's own estimate just before the admin gave new numbers."""
    lines = ["📊 <b>ترافیک سرور ایرانی</b>"]
    if usage is None:
        lines += ["ربات هنوز نمی‌دونه چقدر ترافیک داری.", "", RELAY_TRAFFIC_USAGE]
        if not counting:
            lines += ["", RELAY_TRAFFIC_NOT_COUNTING]
        return "\n".join(lines)
    lines += [f"مصرف‌شده: <b>{_traffic_used(usage)}</b>", f"مونده: {_gigs(usage.left)} گیگ"]
    if usage.used >= usage.total:
        lines.append("⛔️ طبق حساب ربات، ترافیک تموم شده.")
    elif usage.days_left is not None:
        lines.append(
            f"با مصرف این چند روز (روزی حدود {_gigs(usage.per_day)} گیگ)، {_traffic_days(usage.days_left)} دیگه تموم می‌شه."
        )
    elif usage.per_day is None and counting:
        lines.append("برای حساب کردن سرعت مصرف هنوز زوده. چند ساعت دیگه دوباره ببین.")
    lines.append(f"آخرین عددهای پنل شرکت: {jalali_date(usage.synced_at * 1000)} ساعت {clock(usage.synced_at * 1000)}")
    if before is not None:
        lines.append(f"حساب خود ربات تا قبل از این عددها: {_gigs(before.used)} گیگ")
    lines.append("")
    if not counting:
        lines += [RELAY_TRAFFIC_NOT_COUNTING, ""]
    if usage.stale(now):
        lines += [
            f"⚠️ این عددها {_traffic_age(usage, now)} روز پیش داده شدن. بسته‌ای که اون موقع خریدی ممکنه تموم یا منقضی شده "
            "باشه. پنل شرکت رو نگاه کن و دو عدد تازه رو بده.",
            "",
        ]
    lines.append(
        "ℹ️ ربات این عدد رو از روی شمارنده‌ی خود سرور ایرانی حساب می‌کنه و از خرید ترافیک یا شروع دوره‌ی جدید خبر نداره. "
        "هر وقت ترافیک خریدی یا دوره عوض شد، دو عدد پنل رو دوباره بده: <code>/traffic مصرف‌شده کل</code>"
    )
    return "\n".join(lines)


def relay_traffic_level(level: int, usage: Usage) -> str:
    if level >= 100:
        lines = ["🚨 <b>طبق حساب ربات، ترافیک سرور ایرانی تموم شده</b>"]
    else:
        lines = [f"⚠️ <b>ترافیک سرور ایرانی به {fa(level)}٪ رسید</b>"]
    lines.append(f"مصرف‌شده: {_gigs(usage.used)} از {_gigs(usage.total)} گیگ")
    if level < 100 and usage.days_left is not None:
        lines.append(f"با مصرف این چند روز، {_traffic_days(usage.days_left)} دیگه تموم می‌شه.")
    return "\n".join(lines + ["", RELAY_TRAFFIC_ACTION])


def relay_traffic_stale(usage: Usage, now: int) -> str:
    return (
        f"⏰ <b>عددهای ترافیک سرور ایرانی {_traffic_age(usage, now)} روز پیش داده شدن</b>\n"
        "بسته‌های ترافیک معمولاً یه ماه اعتبار دارن. اگه بسته‌ای که اون موقع داشتی منقضی بشه، ترافیک واقعی از حساب ربات "
        f"({_traffic_used(usage)}) کمتر می‌شه و ربات دیر خبر می‌ده.\n\n"
        "پنل شرکت سرور ایرانی رو نگاه کن، اگه لازمه ترافیک بخر، و دو عدد تازه رو بده: <code>/traffic مصرف‌شده کل</code>"
    )


def relay_traffic_soon(usage: Usage) -> str:
    return (
        f"⚠️ <b>ترافیک سرور ایرانی {_traffic_days(usage.days_left)} دیگه تموم می‌شه</b>\n"
        f"مصرف‌شده: {_traffic_used(usage)}، با مصرف روزی حدود {_gigs(usage.per_day)} گیگ.\n\n" + RELAY_TRAFFIC_ACTION
    )


# ---- resellers ----------------------------------------------------------------------------------
RESELLER_PAGE = 10  # customers per page of the list
RESELLER_NAME_MAX = 32
RS_ASK_NAME = (
    "✏️ اسم مشتری رو بفرست (حداکثر ۳۲ حرف)، مثلاً <code>علی رضایی</code> یا شماره‌ش.\n"
    "این اسم فقط برای خودته که مشتری‌هات رو از هم تشخیص بدی.\n\n"
    "برای لغو /cancel رو بزن."
)
RS_BAD_NAME = "اسم باید بین ۱ تا ۳۲ حرف باشه. دوباره بفرست، یا برای لغو /cancel رو بزن."
RS_ASK_FIND = "🔎 اسم (یا بخشی از اسم) مشتری رو بفرست.\nبرای لغو /cancel رو بزن."
RS_NO_PLANS = "فعلاً پلنی برای نماینده‌ها تعریف نشده. به مدیر پیام بده."
RS_NOT_FOUND = "این اشتراک پیدا نشد یا حذف شده."
RS_EXPIRED = "این مرحله منقضی شده. دوباره از «💼 پنل نمایندگی» شروع کن."
RS_NONE = "هنوز برای کسی اشتراک نساختی. از «➕ اشتراک جدید» شروع کن."
RS_NO_MATCH = "مشتری‌ای با این اسم پیدا نشد."
RS_PAUSED = "⏸ اشتراک غیرفعال شد. حجم و تاریخش سر جاشه و هر وقت بخوای دوباره فعالش می‌کنی."
RS_RESUMED = "▶️ اشتراک دوباره فعال شد."
RS_APPLY_WAIT_DAYS = 7  # after a rejection, how long before the user may ask again
RS_APPLY_NOTE_MAX = 300
RS_APPLY_ASK = (
    "🤝 <b>درخواست نمایندگی فروش</b>\n\n"
    "به‌عنوان نماینده، اشتراک‌ها رو با قیمت عمده از کیف پولت می‌خری و خودت به مشتری‌هات می‌فروشی. "
    "ساختن، تمدید و مدیریت اشتراک مشتری‌ها از داخل همین ربات انجام می‌شه.\n\n"
    "چند خط درباره‌ی خودت بنویس: از کجا مشتری داری (کانال، مغازه، دوستان…) و حدوداً چند تا مشتری. "
    "اگه کانال یا آیدی پشتیبانی داری هم بنویس.\n\n"
    "برای لغو /cancel رو بزن."
)
RS_APPLY_BAD = "لطفاً بین ۳ تا ۳۰۰ حرف درباره‌ی خودت بنویس. دوباره بفرست، یا برای لغو /cancel رو بزن."
RS_APPLY_SENT = "✅ درخواستت برای مدیر فرستاده شد. بعد از بررسی، نتیجه رو همین‌جا بهت خبر می‌دیم."
RS_APPLY_PENDING = "⏳ درخواست نمایندگیت فرستاده شده و منتظر بررسی مدیره. نتیجه رو همین‌جا بهت خبر می‌دیم."
RS_APPLY_REJECTED = "متأسفانه درخواست نمایندگیت الان تأیید نشد. اگه سؤالی داری به پشتیبانی پیام بده."
RS_APPLY_OFF = "فعلاً نماینده‌ی جدید نمی‌گیریم."
RS_APPLY_DONE = "این درخواست قبلاً بررسی شده."
RS_CREATED = "✅ ساخته شد. لینک و QR کد پایین‌تره."
RS_STOPPED = "پنل نمایندگیت غیرفعال شد. اشتراک‌هایی که ساختی کار می‌کنن. برای سؤال به پشتیبانی پیام بده."
BTN_RS_NEW = "➕ اشتراک جدید"
BTN_RS_LIST = "👥 مشتری‌های من"
BTN_RS_FIND = "🔎 جستجو"
BTN_RS_TOPUP = "👛 شارژ کیف پول"
RESELLERS_USAGE = (
    "فرمت درست:\n"
    "<code>/addreseller آیدی [توضیح]</code>  نماینده کردن\n"
    "<code>/delreseller آیدی</code>  گرفتن پنل نمایندگی\n\n"
    "آیدی، آیدی عددی یا @یوزرنیمه و طرف باید یه بار ربات رو استارت کرده باشه."
)


def reseller_price_text(plan: sqlite3.Row) -> str:
    price = plan["reseller_price"]
    return f"{toman(int(price))} تومان" if price is not None else "به نماینده‌ها فروخته نمی‌شه"


def reseller_plan_button(plan: sqlite3.Row) -> str:
    return f"{plan['title']} | {toman(plan['reseller_price'])} تومان"


def reseller_panel(balance: int, s: dict[str, int]) -> str:
    return (
        "💼 <b>پنل نمایندگی</b>\n\n"
        f"👛 موجودی کیف پول: <b>{toman(balance)} تومان</b>\n"
        f"👥 اشتراک‌های فعال مشتری‌هات: {fa(s['services'])}\n"
        f"📈 ۳۰ روز اخیر: {fa(s['sold_30d'])} فروش و تمدید، {toman(s['spent_30d'])} تومان\n"
        f"📊 از اول: {fa(s['sold'])} فروش و تمدید، {toman(s['spent'])} تومان\n\n"
        "هزینه‌ی هر اشتراک با قیمت نمایندگی از کیف پولت کم می‌شه. لینک اشتراک رو برای مشتریت بفرست."
    )


def reseller_choose_plan(renew_of: str | None = None) -> str:
    if renew_of:
        return f"🔄 تمدید اشتراک <b>{html.escape(renew_of)}</b>\nبا کدوم پلن؟ حجم دوباره پر می‌شه و روزهای پلن اضافه می‌شه."
    return "➕ <b>اشتراک جدید</b>\nیه پلن انتخاب کن (قیمت‌ها قیمت نمایندگی‌ان):"


def reseller_confirm(customer: str, plan: sqlite3.Row, balance: int, renew: bool = False) -> str:
    price = int(plan["reseller_price"])
    head = "🔄 <b>تمدید اشتراک</b>" if renew else "🧾 <b>اشتراک جدید</b>"
    lines = [
        head,
        "",
        f"👤 مشتری: <b>{html.escape(customer)}</b>",
        f"📦 پلن: {html.escape(plan['title'])}",
        f"📊 حجم: {fmt_gb(float(plan['gb']))}",
        f"⏳ مدت: {fa(plan['days'])} روز" + ("" if renew else "، از اولین اتصال"),
        f"💰 قیمت: <b>{toman(price)} تومان</b>",
        f"👛 موجودی: {toman(balance)} تومان",
    ]
    if balance < price:
        lines += ["", f"⚠️ موجودیت {toman(price - balance)} تومان کمه. اول کیف پولت رو شارژ کن."]
    return "\n".join(lines)


def reseller_ready(customer: str, plan: sqlite3.Row, link: str, balance: int, renewed: bool = False, devices: int = 0) -> str:
    head = "✅ اشتراک تمدید شد!" if renewed else "✅ اشتراک ساخته شد!"
    lines = [
        head,
        "",
        f"👤 مشتری: <b>{html.escape(customer)}</b>",
        f"📦 پلن: {html.escape(plan['title'])} | {fmt_gb(float(plan['gb']))} | {fa(plan['days'])} روز",
    ]
    if devices > 0:
        lines.append(devices_line(devices))
    lines += [
        f"👛 موجودی جدید: {toman(balance)} تومان",
        "",
        "🔗 لینک اشتراک (برای کپی روش بزن و برای مشتری بفرست):",
        f"<code>{html.escape(link)}</code>",
    ]
    return "\n".join(lines)


def reseller_list(services: list[sqlite3.Row], total: int, page: int, query: str = "") -> str:
    if query:
        head = f"🔎 نتیجه‌ی جستجوی «{html.escape(query)}»:"
    else:
        pages = max(1, -(-total // RESELLER_PAGE))
        head = f"👥 <b>مشتری‌های تو</b> ({fa(total)} اشتراک فعال) | صفحه‌ی {fa(page + 1)} از {fa(pages)}"
    return head + "\nروی هر کدوم بزن تا حجم و تاریخش رو ببینی و تمدید یا حذفش کنی."


def reseller_service(service: sqlite3.Row, title: str, st: ServiceStatus | None) -> str:
    name = html.escape(service["customer"] or "—")
    if st is None:
        return f"👤 <b>{name}</b>\n" + service_unavailable(title)
    text = f"👤 <b>{name}</b>\n" + service_info(title, st)
    if not st.enabled:
        text += "\n⏸ <b>غیرفعال شده</b> (با «▶️ فعال کن» دوباره وصل می‌شه)"
    return text


def reseller_delete_confirm(customer: str, refund: int) -> str:
    back = (
        f"💰 {toman(refund)} تومان (سهم استفاده‌نشده از آخرین خرید یا تمدید) به کیف پولت برمی‌گرده."
        if refund > 0
        else "💰 مبلغی به کیف پولت برنمی‌گرده."
    )
    return (
        f"🗑 اشتراک <b>{html.escape(customer)}</b> برای همیشه حذف بشه؟\n"
        "مشتری دیگه وصل نمی‌شه و این کار برگشت نداره.\n\n" + back
    )


def reseller_deleted(customer: str, refund: int, balance: int) -> str:
    back = f"\n💰 {toman(refund)} تومان به کیف پولت برگشت." if refund > 0 else ""
    return f"🗑 اشتراک <b>{html.escape(customer)}</b> حذف شد.{back}\n👛 موجودی: {toman(balance)} تومان"


def reseller_error(error: str) -> str:
    return f"⚠️ انجام نشد و پولی از کیف پولت کم نشد.\n{html.escape(error)}"


def reseller_welcome(brand: str) -> str:
    return (
        f"🎉 از این به بعد نماینده‌ی فروش <b>{html.escape(brand)}</b> هستی!\n\n"
        "از دکمه‌ی «💼 پنل نمایندگی» (یا /reseller) برای مشتری‌هات اشتراک بساز، تمدید کن و مدیریتشون کن. "
        "هزینه‌ها با قیمت نمایندگی از کیف پولت کم می‌شه، پس اول کیف پولت رو شارژ کن."
    )


def resellers_text(rows: list[sqlite3.Row], refund: bool) -> str:
    if not rows:
        return "هنوز نماینده‌ای نداری. با <code>/addreseller آیدی</code> یکی اضافه کن.\n\n" + RESELLERS_USAGE
    lines = ["💼 <b>نماینده‌های فروش</b>", ""]
    for r in rows:
        name = html.escape(r["first_name"] or str(r["tg_id"]))
        handle = f"@{html.escape(r['username'])}" if r["username"] else f"<code>{r['tg_id']}</code>"
        note = f" | {html.escape(r['note'])}" if r["note"] else ""
        lines.append(f"• {name} ({handle}){note}")
        lines.append(
            f"   👛 {toman(r['balance'])} تومان | 👥 {fa(r['services'])} اشتراک | "
            f"۳۰ روز: {fa(r['sold_30d'])} فروش، {toman(r['spent_30d'])} تومان"
        )
    lines += [
        "",
        "شارژ کیف پول نماینده: <code>/wallet آیدی +مبلغ</code>",
        "حذف اشتراک توسط نماینده: " + ("سهم استفاده‌نشده برمی‌گرده." if refund else "مبلغی برنمی‌گرده (RESELLER_REFUND=false)."),
    ]
    return "\n".join(lines)


def rs_apply_wait(days_left: int) -> str:
    return f"درخواست قبلیت تأیید نشد. {fa(days_left)} روز دیگه می‌تونی دوباره درخواست بدی."


def reseller_request(request: sqlite3.Row, user: sqlite3.Row | None) -> str:
    who = html.escape(person(user)) if user is not None else f"<code>{request['tg_id']}</code>"
    return (
        f"🤝 <b>درخواست نمایندگی #{fa(request['id'])}</b>\n\n"
        f"👤 {who} | <code>{request['tg_id']}</code>\n\n"
        f"📝 {html.escape(request['note'] or '—')}\n\n"
        "با تأیید، همون لحظه نماینده می‌شه و پنل نمایندگی براش باز می‌شه."
    )


def reseller_request_decided(text: str, approved: bool, by: str) -> str:
    verdict = f"✅ تأیید شد توسط {html.escape(by)}" if approved else f"❌ رد شد توسط {html.escape(by)}"
    return f"{text}\n\n<b>{verdict}</b>"


def reseller_added(user: sqlite3.Row) -> str:
    return (
        f"✅ {html.escape(person(user))} نماینده شد و بهش خبر دادیم.\n\n"
        "• قیمت نمایندگی پلن‌ها رو با <code>/editplan شماره عمده قیمت</code> بذار؛ پلن بدون قیمت نمایندگی بهش نشون داده نمی‌شه.\n"
        f"• کیف پولش رو با <code>/wallet {user['tg_id']} +مبلغ</code> شارژ کن، یا خودش از «👛 شارژ کیف پول» شارژ کنه."
    )
