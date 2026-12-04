# Network Ping Pro

> [English](README.md)

ابزار خط فرمان برای تشخیص شبکه با Python؛ اتصال و تاخیر **ICMP ،TCP و HTTP** را از روی کامپیوتر خودت تست می‌کند — بدون سرور مانیتورینگ، بدون حساب کاربری، بدون سرویس خارجی.

[![CI](https://github.com/erffanhub-00/Network-Ping-Pro/actions/workflows/ci.yml/badge.svg)](https://github.com/erffanhub-00/Network-Ping-Pro/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

> **راهنمای نصب:** [INSTALL.md](INSTALL.md)
> **مرجع کامل استفاده:** [USAGE.md](USAGE.md)
> **تاریخچه تغییرات:** [CHANGELOG.md](CHANGELOG.md)

```bash
network-ping-pro google.com github.com
network-ping-pro -m TCP google.com:443
network-ping-pro -m HTTP https://example.com
```

هسته مفید این ابزار به‌صورت [net-tester](https://github.com/erffanhub-00/net-tester) (گو، رابط گرافیکی) بازسازی شده؛ این ریپو پیاده‌سازی اصلی پایتون باقی می‌ماند.

## امکانات

برای هر مقصد، ابزار این‌ها را گزارش می‌دهد:

| معیار | معنی |
| --- | --- |
| Avg / Min / Max | تاخیر به میلی‌ثانیه در طول نمونه‌ها |
| Jitter | میانگین اختلاف مطلق بین نمونه‌های متوالی (نکته زیر را ببینید) |
| P50 / P95 / P99 | صدک‌های تاخیر |
| Packet loss | سهم نمونه‌های ناموفق، به درصد |
| Score (0–100) | امتیاز تشخیصی سفارشی برای مقایسه نتیجه‌ها *داخل همین ابزار* |
| Grade | Excellent / Very Good / Good / Fair / Poor / Failed |
| Status | OK ،Partial ،High Loss ،Refused ،Timeout ،DNS Error و غیره |

سه پرچم نتیجه مستقل دنبال می‌شوند: **reachable** (هاست اصلاً جواب داد)، **test_success** (اندازه‌گیری‌های قابل استفاده جمع شد) و **application_ok** (فقط HTTP: کد وضعیت 2xx/3xx بود).

### روش‌ها

| روش | چطور کار می‌کند | نیاز دارد |
| --- | --- | --- |
| ICMP (پیش‌فرض) | دستور `ping` سیستم را اجرا می‌کند | `ping` |
| TCP | یک اتصال TCP به `host:port` باز می‌کند (پیش‌فرض ۴۴۳) | — |
| HTTP | `curl` را اجرا می‌کند و متغیرهای زمان‌بندی‌اش را می‌خواند | `curl` |

حل DNS **جدا** از اتصال اندازه‌گیری می‌شود: برای TCP اتصال به همان IPی برقرار می‌شود که در مرحله DNS حل شده، پس هر دو متعلق به یک تلاش‌اند؛ برای HTTP، curl خودش DNS را حل می‌کند.

### امتیاز (Score)، صادقانه

Score یک **اکتشافی سفارشی** است، نه یک بنچمارک استاندارد صنعتی. وجود دارد تا بتوانی مقصدها را در یک اجرا با هم رتبه‌بندی کنی.

```
Score = (latency × 0.40 + loss × 0.35 + jitter × 0.25)
        × p95 penalty × application penalty
```

- تاخیر، تلفات و جیتر هر کدام به یک زیرامتیاز ۰ تا ۱۰۰ تبدیل می‌شوند (مثلاً avg کمتر یا مساوی ۱۰ میلی‌ثانیه ← ۱۰۰، تلفات ۰٪ ← ۱۰۰، جیتر کمتر یا مساوی ۲ میلی‌ثانیه ← ۱۰۰).
- اگر p95 بیش از ۲ برابر میانگین باشد، امتیاز جریمه می‌شود (×0.85، یا بالای ۳ برابر ×0.70).
- برای HTTP، وضعیت 4xx جریمه ×0.70 و 5xx جریمه ×0.40 دارد.
- Gradeها: ‎≥ ۹۰ Excellent، ‎≥ ۸۰ Very Good، ‎≥ ۷۰ Good، ‎≥ ۶۰ Fair، وگرنه Poor؛ نتیجه بدون اندازه‌گیری Failed است.

جیتر اینجا **میانگین اختلاف مطلق بین نمونه‌های متوالی** است — یک شاخص ساده پایداری، نه جیتر interarrival در RFC 3550. آمار مراحل با یک نمونه (DNS یک بار اندازه‌گیری می‌شود) همان نمونه را به‌عنوان avg/min/max/p50/p95/p99 تکرار می‌کنند؛ فیلد `samples` در خروجی JSON/CSV می‌گوید عددها روی چند اندازه‌گیری بنا شده‌اند.

## نصب

به **Python 3.9+** نیاز دارد. تست HTTP به‌علاوه به `curl` نیاز دارد؛ تست ICMP به دستور `ping` سیستم نیاز دارد.

```bash
git clone https://github.com/erffanhub-00/Network-Ping-Pro.git
cd Network-Ping-Pro

pip install .            # دستور `network-ping-pro` را نصب می‌کند
# یا، برای توسعه:
pip install -e ".[dev]"  # نصب قابل ویرایش + pytest
```

بدون وابستگی پایتون در زمان اجرا — ابزار فقط از کتابخانه استاندارد استفاده می‌کند. راهنمای کامل نصب (شامل راه‌اندازی پایتون برای هر سیستم‌عامل) در [INSTALL.md](INSTALL.md) است.

تایید نصب:

```bash
network-ping-pro --version
```

بدون نصب، از داخل پوشه ریپو اجرا کن:

```bash
python -m network_ping_pro google.com
# یا
python network_ping_pro.py google.com
```

## استفاده

```bash
# تست ساده ICMP (به‌صورت پیش‌فرض ۱۰ پینگ برای هر مقصد)
network-ping-pro google.com github.com cloudflare.com

# تست اتصال TCP روی پورت ۴۴۳
network-ping-pro -m TCP google.com:443 github.com:443

# تست HTTP (ریدایرکت را دنبال می‌کند، رایج‌ترین کد وضعیت را گزارش می‌دهد)
network-ping-pro -m HTTP https://example.com https://www.wikipedia.org

# مقصدها از فایل (یکی در هر خط، '#' برای کامنت)
network-ping-pro -f targets.txt

# نمونه بیشتر، تایم‌اوت بیشتر، خروجی گرفتن
network-ping-pro -c 20 -t 5 -o results.csv --json results.json google.com

# حالت quiet: یک خط برای هر مقصد در stdout، لاگ‌ها در stderr
network-ping-pro -q google.com

# HTTP از طریق پروکسی SOCKS5 (فقط روش HTTP)
network-ping-pro -m HTTP --proxy socks5://127.0.0.1:10808 https://example.com
```

همه گزینه‌ها در [USAGE.md](USAGE.md) مستند شده‌اند.

### خروجی و کدهای خروج

به‌صورت پیش‌فرض ابزار یک جدول نتیجه، یک نمودار تاخیر و یک خلاصه چاپ می‌کند. `-q` برای هر مقصد یک خط چاپ می‌کند (`OK` / `FAIL`) و برای اسکریپت‌ها ساخته شده. خروجی CSV (با `-o`) و JSON (با `--json`) همان نتیجه‌ها را دارند، شامل زمان‌بندی هر مرحله و توزیع کد وضعیت HTTP.

| کد خروج | معنی |
| --- | --- |
| 0 | همه مقصدها با موفقیت تست شدند |
| 1 | حداقل یک مقصد ناموفق بود، یا خروجی CSV/JSON ناموفق بود |
| 2 | خطای استفاده (بدون مقصد، پروکسی نامعتبر، فایل مقصدها خوانا نیست) |
| 130 | با Ctrl+C قطع شد |

### پروکسی

پروکسی فقط روی **روش HTTP** اعمال می‌شود (ICMP نمی‌تواند از پروکسی بگذرد؛ TCP از پروکسی مسیر نمی‌گیرد).

```bash
network-ping-pro -m HTTP --proxy socks5://127.0.0.1:10808 \
    --proxy-user USER https://example.com
```

- پسورد هرگز در لاگ‌ها یا خروجی ترمینال چاپ نمی‌شود؛ لاگ‌ها فقط `scheme://host:port` را نشان می‌دهند.
- به‌جای فلگ، متغیر محیطی را ترجیح بده — پسورد روی خط فرمان از طریق `ps` و تاریخچه شل برای بقیه کاربرها دیده می‌شود:

```bash
export NPP_PROXY_PASS='secret'
network-ping-pro -m HTTP --proxy socks5://127.0.0.1:10808 https://example.com
```

## ساختار پروژه

```text
Network-Ping-Pro/
├── network_ping_pro/          # پکیج
│   ├── __init__.py            # re-export های API عمومی
│   ├── __main__.py            # `python -m network_ping_pro`
│   ├── cli.py                 # پارس آرگومان، main()
│   ├── color.py               # رنگ‌های ترمینال
│   ├── dns.py                 # حل‌کننده DNS با تایم‌اوت
│   ├── engine.py              # اندازه‌گیری ICMP / TCP / HTTP
│   ├── models.py              # PingResult ،StageStats
│   ├── render.py              # خروجی جدول، نمودار، خلاصه
│   ├── runner.py              # هم‌روندی، رتبه‌بندی، خروجی CSV/JSON
│   ├── stats.py               # صدک‌ها، جیتر، Score
│   ├── targets.py             # پارس و اعتبارسنجی مقصدها
│   └── version.py             # تنها منبع حقیقت برای نسخه
├── network_ping_pro.py        # shim نازک: `python network_ping_pro.py ...`
├── test_network_ping_pro.py   # تست‌های واحد + یکپارچگی
├── test_package.py            # تست‌های چیدمان پکیج و entry point
├── pyproject.toml             # متادیتای نصب، اسکریپت `network-ping-pro`
├── targets.example.txt        # فایل نمونه مقصدها
├── README.md
├── INSTALL.md
├── USAGE.md
├── CHANGELOG.md
└── LICENSE
```

## توسعه

```bash
pip install -e ".[dev]"
python -m pytest -q
```

تست‌ها Score و آمار، پارس و اعتبارسنجی مقصدها، موتورهای ICMP/TCP/HTTP، مدیریت پروکسی، خروجی CSV/JSON و چیدمان پکیج و entry pointها را پوشش می‌دهند. تست‌های وابسته به شبکه با مارک `network` مشخص شده‌اند و با `python -m pytest -q -m "not network"` می‌شود ردشان کرد.

## لایسنس

این پروژه تحت **لایسنس MIT** است — فایل [LICENSE](LICENSE) را ببینید.

---

## Me

[![Telegram](https://img.shields.io/badge/Telegram-erffan__hub-blue?style=for-the-badge&logo=telegram)](https://t.me/erffan_hub)
[![Twitter](https://img.shields.io/badge/Twitter-@Erffanhub__00-000000?style=for-the-badge&logo=x&logoColor=white)](https://x.com/Erffanhub_00)
[![Gist](https://img.shields.io/badge/Gist-Profile-000000?style=for-the-badge&logo=github)](https://gist.github.com/erffanhub-00)
[![Github](https://img.shields.io/badge/Github-Profile-000000?style=for-the-badge&logo=github)](https://github.com/erffanhub-00)
