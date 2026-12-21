from __future__ import annotations

import json
import math
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta, timezone
from urllib.parse import quote
from urllib.request import Request, urlopen

from .models import (
    BASE_QUOTE_DEFS,
    GLOBAL_TREND_SYMBOLS,
    USER_AGENT,
    Quote,
    build_quote_defs,
    custom_quote_key,
)


def http_get(
    url: str,
    encoding: str = "utf-8",
    headers: dict[str, str] | None = None,
    timeout: float = 8.0,
) -> str:
    cache_key = int(time.time() * 1000)
    if url.startswith("https://hq.sinajs.cn/list="):
        url = f"https://hq.sinajs.cn/?rn={cache_key}&list={url.rsplit('=', 1)[1]}"
    else:
        separator = "&" if "?" in url else "?"
        url = f"{url}{separator}_={cache_key}"
    request_headers = {
        "User-Agent": USER_AGENT,
        "Accept": "*/*",
        "Cache-Control": "no-cache",
        "Pragma": "no-cache",
        "Referer": "https://finance.sina.com.cn/",
    }
    if headers:
        request_headers.update(headers)
    request = Request(url, headers=request_headers)
    with urlopen(request, timeout=timeout) as response:
        return response.read().decode(encoding, errors="replace")


def parse_sina_assignments(text: str) -> dict[str, list[str]]:
    return {
        symbol: [item.strip() for item in body.split(",")]
        for symbol, body in re.findall(r'var\s+hq_str_([^=]+)="([^"]*)";?', text)
    }


def as_float(value: str | float | int | None) -> float | None:
    if value is None:
        return None
    text = str(value).replace("%", "").strip()
    if not text or text == "--":
        return None
    try:
        parsed = float(text)
    except ValueError:
        return None
    return parsed if math.isfinite(parsed) else None


def normalize_a_stock_code(value) -> str:
    code = str(value or "").strip().lower().replace(".", "")
    if not code:
        return ""
    if re.fullmatch(r"(sh|sz|bj)\d{6}", code):
        return code
    if not re.fullmatch(r"\d{6}", code):
        return ""
    if code.startswith(("5", "600", "601", "603", "605", "688", "689", "900")):
        return f"sh{code}"
    if code.startswith(("000", "001", "002", "003", "15", "16", "18", "200", "300", "301")):
        return f"sz{code}"
    if code.startswith(("4", "8", "920")):
        return f"bj{code}"
    return f"sh{code}" if code.startswith("6") else f"sz{code}"


def normalize_sina_code(value) -> str:
    code = str(value or "").strip().replace(" ", "")
    # These tokens are joined verbatim in a single Sina list= request. Names
    # are resolved separately and must never become URL parameters here.
    if not re.fullmatch(r"[A-Za-z0-9_.$-]{1,48}", code):
        return ""
    if code.endswith((".", "_", "-", "$")):
        return ""
    aliases = {
        "NKY": "znb_NKY",
        "HSTECH": "rt_hkHSTECH",
        "HSKTECH": "rt_hkHSTECH",
    }
    if code.upper() in aliases:
        return aliases[code.upper()]
    dotted = re.fullmatch(r"([A-Za-z]+)\.(.+)", code)
    if dotted:
        market, market_code = dotted.groups()
        market = market.upper()
        if market == "US":
            return f"gb_{market_code.lstrip('$').lstrip('.').lower()}"
        if market == "HK":
            return f"rt_hk{market_code.upper()}"
        if market in {"SH", "SZ", "BJ"} and re.fullmatch(r"\d{6}", market_code):
            return f"{market.lower()}{market_code}"
        if market == "CN":
            return normalize_a_stock_code(market_code)
        if market == "SGE":
            return f"SGE_{market_code.upper()}"
        if market in {"HF", "NF"}:
            return f"{market.lower()}_{market_code.upper()}"
        if market == "FX":
            return f"fx_{market_code.lower()}"
    stock_code = normalize_a_stock_code(code)
    if stock_code:
        return stock_code
    upper = code.upper()
    lower = code.lower()
    if upper in {"AU9999", "AUTD"}:
        return f"SGE_{upper}"
    if lower.startswith("sge_"):
        return f"SGE_{code[4:].upper()}"
    if lower.startswith(("hf_", "nf_")):
        return f"{lower[:3]}{code[3:].upper()}"
    if lower.startswith("fx_"):
        return lower
    if lower.startswith("rt_hk"):
        return f"rt_hk{code[5:].upper()}"
    if lower.startswith("hk"):
        return f"hk{code[2:].upper()}"
    if lower.startswith("znb_"):
        return f"znb_{code[4:].upper()}"
    if lower.startswith(("gb_", "usr_")):
        return lower
    if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{1,30}", code):
        return code
    return ""


def normalize_sina_codes(value) -> list[str]:
    if isinstance(value, list):
        raw_codes = value
    else:
        raw_codes = re.split(r"[\s,，;；]+", str(value or ""))
    codes: list[str] = []
    for raw_code in raw_codes:
        code = normalize_sina_code(raw_code)
        if code and code not in codes:
            codes.append(code)
    return codes


def suggestion_symbol(fields: list[str]) -> str:
    if len(fields) < 4:
        return ""
    market_type = fields[1]
    code = fields[2]
    backend = fields[3]
    if market_type in {"11", "12"}:
        return backend
    if market_type in {"31", "33"}:
        return f"rt_hk{code.upper()}"
    if market_type == "41":
        return f"gb_{code.lstrip('.').lower()}"
    if market_type == "86":
        return f"hf_{code.upper()}"
    if market_type == "87":
        return f"nf_{code.upper()}"
    return backend


def fetch_sina_suggestions(query: str) -> list[list[str]]:
    url = f"https://suggest3.sinajs.cn/suggest/type=&key={quote(query)}"
    text = http_get(url, "gbk")
    match = re.search(r'="(.*)"\s*;?\s*$', text, re.S)
    if not match or not match.group(1):
        return []
    return [item.split(",") for item in match.group(1).split(";") if item]


def quote_symbol_has_data(symbol: str) -> bool:
    if not symbol or normalize_sina_code(symbol) != symbol:
        return False
    text = http_get(f"https://hq.sinajs.cn/list={symbol}", "gbk")
    assignments = parse_sina_assignments(text)
    try:
        parse_custom_sina_quote(assignments.get(symbol, []), symbol)
    except RuntimeError:
        return False
    return True


def resolve_sina_code(value) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""
    for definition in BASE_QUOTE_DEFS.values():
        if raw.replace(" ", "") == definition["name"]:
            return definition["symbol"]
    normalized = normalize_sina_code(raw)
    direct_backend = re.match(
        r"^(?:sh|sz|bj|SGE_|hf_|nf_|fx_|rt_hk|hk|gb_|usr_|znb_)",
        normalized,
        re.I,
    )
    if not normalized and re.match(r"^[A-Za-z]+[._]", raw):
        return ""
    try:
        if direct_backend:
            if quote_symbol_has_data(normalized):
                return normalized
            if re.fullmatch(r"fx_[a-z]{6}", normalized):
                spot = "fx_s" + normalized[3:]
                if quote_symbol_has_data(spot):
                    return spot
            return ""
        suggestions = fetch_sina_suggestions(raw)
        lower_raw = raw.lower()
        preferred = [
            fields
            for fields in suggestions
            if any(lower_raw == str(field).lower() for field in fields[:7])
        ]
        for fields in preferred or suggestions[:1]:
            symbol = normalize_sina_code(suggestion_symbol(fields))
            if symbol and quote_symbol_has_data(symbol):
                return symbol
        if re.fullmatch(r"[A-Za-z][A-Za-z0-9._$-]{1,30}", raw):
            upper = raw.upper()
            candidates = [
                f"znb_{upper}",
                f"hf_{upper}",
                f"rt_hk{upper}",
                f"gb_{raw.lstrip('.').lower()}",
            ]
            for symbol in candidates:
                if quote_symbol_has_data(symbol):
                    return symbol
        if quote_symbol_has_data(normalized):
            return normalized
    except (OSError, ValueError):
        return ""
    return ""


def resolve_sina_codes(value) -> list[str]:
    if isinstance(value, list):
        raw_codes = value
    else:
        raw_codes = re.split(r"[,，;；\n]+", str(value or ""))
    codes: list[str] = []
    for raw_code in raw_codes:
        code = resolve_sina_code(raw_code)
        if code and code not in codes:
            codes.append(code)
    return codes


def _quote_time(values: list[str], date_index: int, time_index: int | None = None) -> datetime | None:
    try:
        stamp = values[date_index].replace("/", "-")
        if time_index is not None and len(values) > time_index and values[time_index]:
            stamp += " " + values[time_index]
        return datetime.fromisoformat(stamp)
    except (IndexError, ValueError):
        return None


def parse_sina_sge(values: list[str], name: str, symbol: str) -> Quote:
    price = as_float(values[3] if len(values) > 3 else None)
    previous_close = as_float(values[9] if len(values) > 9 else None)
    percent = as_float(values[17] if len(values) > 17 else None)
    if price is None:
        raise RuntimeError(f"{name or symbol}价格为空")
    change = price - previous_close if previous_close is not None else None
    quote_name = name or (values[1].replace(" ", "") if len(values) > 1 and values[1] else symbol)
    return Quote(quote_name, symbol, price, change, percent, "CNY/g", "新浪", observed_at=_quote_time(values, 16))


def parse_sina_index(values: list[str], name: str, symbol: str) -> Quote:
    price = as_float(values[3] if len(values) > 3 else None)
    previous_close = as_float(values[2] if len(values) > 2 else None)
    if price is None:
        raise RuntimeError(f"{name}价格为空")
    change = price - previous_close if previous_close is not None else None
    percent = (change / previous_close * 100) if change is not None and previous_close else None
    return Quote(name, symbol, price, change, percent, "点", "新浪", observed_at=_quote_time(values, 30, 31))


def parse_sina_a_stock(values: list[str], symbol: str) -> Quote:
    name = values[0] if values else "自选行情"
    price = as_float(values[3] if len(values) > 3 else None)
    previous_close = as_float(values[2] if len(values) > 2 else None)
    if price is None:
        raise RuntimeError("行情价格为空，请检查新浪代码")
    change = price - previous_close if previous_close is not None else None
    percent = (change / previous_close * 100) if change is not None and previous_close else None
    return Quote(name or "自选行情", symbol, price, change, percent, "元", "新浪", observed_at=_quote_time(values, 30, 31))


def parse_sina_global_future(values: list[str], name: str, symbol: str, unit: str) -> Quote:
    price = as_float(values[0] if values else None)
    previous_close = as_float(values[7] if len(values) > 7 else None)
    if price is None:
        raise RuntimeError(f"{name}价格为空")
    change = price - previous_close if previous_close is not None else None
    percent = (change / previous_close * 100) if change is not None and previous_close else None
    quote_name = name
    if name == symbol and len(values) > 13 and values[13]:
        quote_name = values[13]
    return Quote(quote_name, symbol, price, change, percent, unit, "新浪", observed_at=_quote_time(values, 12, 6))


def parse_sina_fx(values: list[str], name: str, symbol: str) -> Quote:
    price = as_float(values[8] if len(values) > 8 else None)
    previous_close = as_float(values[3] if len(values) > 3 else None)
    percent = as_float(values[10] if len(values) > 10 else None)
    if price is None:
        raise RuntimeError(f"{name}价格为空")
    change = price - previous_close if previous_close is not None else None
    quote_name = values[9] if name == symbol and len(values) > 9 and values[9] else name
    return Quote(quote_name, symbol, price, change, percent, "CNY", "新浪", decimals=4, observed_at=_quote_time(values, 17, 0))


def parse_sina_inner_future(values: list[str], name: str, symbol: str) -> Quote:
    quote_name = values[0] if values else name
    price = as_float(values[6] if len(values) > 6 else None)
    previous_close = as_float(values[10] if len(values) > 10 else None)
    if price is None:
        raise RuntimeError(f"{name}价格为空")
    change = price - previous_close if previous_close is not None else None
    percent = (change / previous_close * 100) if change is not None and previous_close else None
    return Quote(quote_name or name, symbol, price, change, percent, "CNY", "新浪", observed_at=_quote_time(values, 17))


def parse_sina_hk(values: list[str], symbol: str) -> Quote:
    name = values[1] if len(values) > 1 and values[1] else symbol
    price = as_float(values[6] if len(values) > 6 else None)
    change = as_float(values[7] if len(values) > 7 else None)
    percent = as_float(values[8] if len(values) > 8 else None)
    if price is None:
        raise RuntimeError(f"{name}价格为空")
    return Quote(name, symbol, price, change, percent, "HKD", "新浪", observed_at=_quote_time(values, 17, 18))


def _us_regular_time(values: list[str]) -> datetime | None:
    # Field 3 is Beijing time (possibly an after-hours update); field 25 is
    # the regular-session Eastern timestamp, e.g. "Dec 18 04:00PM EST".
    reference = _quote_time(values, 3)
    if reference is None or len(values) <= 25:
        return None
    match = re.fullmatch(r"([A-Za-z]{3})\s+(\d+)\s+(\d+):(\d+)(AM|PM)(?:\s+\w+)?", values[25])
    if not match:
        return None
    month, day, hour, minute, period = match.groups()
    try:
        month_number = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split().index(month) + 1
        year = reference.year - int(reference.month == 1 and month_number == 12)
        return datetime(year, month_number, int(day), int(hour) % 12 + 12 * (period == "PM"), int(minute))
    except ValueError:
        return None


def parse_sina_us(values: list[str], symbol: str) -> Quote:
    name = values[0] if values and values[0] else symbol
    price = as_float(values[1] if len(values) > 1 else None)
    percent = as_float(values[2] if len(values) > 2 else None)
    change = as_float(values[4] if len(values) > 4 else None)
    if price is None:
        raise RuntimeError(f"{name}价格为空")
    return Quote(name, symbol, price, change, percent, "USD", "新浪", observed_at=_us_regular_time(values))


def parse_sina_global_index(values: list[str], symbol: str) -> Quote:
    name = values[0] if values else symbol
    price = as_float(values[1] if len(values) > 1 else None)
    change = as_float(values[2] if len(values) > 2 else None)
    percent = as_float(values[3] if len(values) > 3 else None)
    if price is None:
        raise RuntimeError(f"{name}价格为空")
    return Quote(name, symbol, price, change, percent, "点", "新浪", observed_at=_quote_time(values, 6, 7))


def parse_custom_sina_quote(values: list[str], symbol: str) -> Quote:
    lower = symbol.lower()
    if lower.startswith("sge_"):
        return parse_sina_sge(values, "", symbol)
    if lower.startswith("hf_"):
        return parse_sina_global_future(values, symbol, symbol, "USD")
    if lower.startswith("nf_"):
        return parse_sina_inner_future(values, symbol, symbol)
    if lower.startswith("fx_"):
        return parse_sina_fx(values, symbol, symbol)
    if lower.startswith(("hk", "rt_hk")):
        return parse_sina_hk(values, symbol)
    if lower.startswith(("gb_", "usr_")):
        return parse_sina_us(values, symbol)
    if lower.startswith("znb_"):
        return parse_sina_global_index(values, symbol)
    return parse_sina_a_stock(values, symbol)


def china_trading_progress(moment: datetime) -> float:
    minutes = moment.hour * 60 + moment.minute
    if minutes <= 9 * 60 + 30:
        completed = 0
    elif minutes <= 11 * 60 + 30:
        completed = minutes - (9 * 60 + 30)
    elif minutes < 13 * 60:
        completed = 120
    elif minutes <= 15 * 60:
        completed = 120 + minutes - 13 * 60
    else:
        completed = 240
    return max(0.0, min(1.0, completed / 240))


def trading_session_progress(latest_time: str, sessions: list[list[str]]) -> float:
    parsed_latest = None
    for fmt in ("%H:%M:%S", "%H:%M"):
        try:
            parsed_latest = datetime.strptime(latest_time, fmt)
            break
        except ValueError:
            continue
    if parsed_latest is None:
        return 0.0
    latest = parsed_latest.hour * 60 + parsed_latest.minute

    ranges: list[tuple[int, int]] = []
    for start_text, end_text in sessions:
        try:
            start_dt = datetime.strptime(start_text, "%H:%M")
            end_dt = datetime.strptime(end_text, "%H:%M")
        except ValueError:
            continue
        ranges.append((start_dt.hour * 60 + start_dt.minute, end_dt.hour * 60 + end_dt.minute))
    total = sum(end - start + 1 for start, end in ranges)
    if total <= 0:
        return 0.0
    completed = 0
    for start, end in ranges:
        if latest < start:
            break
        completed += min(latest, end) - start + 1
        if latest <= end:
            break
    return max(0.0, min(1.0, completed / total))


def _latest_day_items(items: list, date_key: str, expected_day: date | None = None) -> list[dict]:
    valid_items = [item for item in items if isinstance(item, dict) and item.get(date_key)]
    if not valid_items:
        return []
    # Filter by the latest trading date in the response rather than the user's local clock,
    # so weekends, pre-market hours, and non-UTC+8 timezones still display the latest session.
    latest_day = str(valid_items[-1].get(date_key, ""))[:10]
    if not latest_day or (expected_day is not None and latest_day != expected_day.isoformat()):
        return []
    return [item for item in valid_items if str(item.get(date_key, "")).startswith(latest_day)]


def fetch_sina_intraday_trend(symbol: str, expected_day: date | None = None) -> tuple[list[float], float]:
    url = (
        "https://quotes.sina.cn/cn/api/openapi.php/"
        f"CN_MarketDataService.getKLineData?symbol={quote(symbol)}&scale=5&ma=no&datalen=48"
    )
    data = json.loads(http_get(url, "utf-8", {"Accept": "application/json"}))
    raw_values = data.get("result", {}).get("data") or []
    values = _latest_day_items(raw_values, "day", expected_day)
    trend = [
        value
        for item in values
        if (value := as_float(item.get("close"))) is not None
    ]
    if not values or not trend:
        return [], 0.0
    try:
        latest = datetime.strptime(str(values[-1]["day"]), "%Y-%m-%d %H:%M:%S")
    except (KeyError, TypeError, ValueError):
        return trend, min(1.0, len(trend) / 48)
    return trend, china_trading_progress(latest)


def fetch_sina_global_intraday_trend(symbol: str, expected_day: date | None = None) -> tuple[list[float], float]:
    url = (
        "https://stock2.finance.sina.com.cn/futures/api/jsonp.php/var%20_data=/"
        f"GlobalFuturesService.getGlobalFuturesMinLine?symbol={quote(symbol)}"
    )
    text = http_get(url, "utf-8", {"Accept": "application/json"})
    match = re.search(r"var\s+_data=\((.*)\)\s*;?\s*$", text, re.S)
    if not match:
        return [], 0.0
    data = json.loads(match.group(1))
    values = data.get("minLine_1d") or []
    trend = [
        value
        for item in values
        if isinstance(item, list) and len(item) > 1 and (value := as_float(item[1])) is not None
    ]
    if not values or not trend:
        return [], 0.0
    try:
        first = datetime.strptime(values[0][-1], "%Y-%m-%d %H:%M:%S")
        latest = datetime.strptime(values[-1][-1], "%Y-%m-%d %H:%M:%S")
    except (IndexError, TypeError, ValueError):
        return [], 0.0
    if expected_day is not None and latest.date() != expected_day:
        return [], 0.0
    progress = (latest - first).total_seconds() / (23 * 60 * 60)
    return trend, max(0.0, min(1.0, progress))


def fetch_sina_inner_intraday_trend(symbol: str, expected_day: date | None = None) -> tuple[list[float], float]:
    contract = symbol.removeprefix("nf_")
    url = (
        "https://stock2.finance.sina.com.cn/futures/api/jsonp.php/var%20_data=/"
        f"InnerFuturesNewService.getMinLine?symbol={quote(contract)}"
    )
    text = http_get(url, "utf-8", {"Accept": "application/json"})
    match = re.search(r"var\s+_data=\((.*)\)\s*;?\s*$", text, re.S)
    if not match:
        return [], 0.0
    values = json.loads(match.group(1)) or []
    if expected_day and values and len(values[0]) > 6 and values[0][6] != expected_day.isoformat():
        return [], 0.0
    trend = [
        value
        for item in values
        if isinstance(item, list) and len(item) > 1 and (value := as_float(item[1])) is not None
    ]
    return trend, min(1.0, max(0.02, len(trend) / 555)) if trend else 0.0


def fetch_sina_us_intraday_trend(symbol: str, expected_day: date | None = None) -> tuple[list[float], float]:
    url = (
        "https://stock.finance.sina.com.cn/usstock/api/jsonp.php/var%20_data=/"
        f"US_MinlineService.getMinline?symbol={quote(symbol)}"
    )
    text = http_get(url, "utf-8", {"Accept": "application/json"})
    match = re.search(r"var\s+_data=\((.*)\)\s*;?\s*$", text, re.S)
    if not match:
        return [], 0.0
    data = json.loads(match.group(1))
    sessions = data.get("minline_1") or []
    if not sessions:
        return [], 0.0
    latest_session = sessions[-1]
    first = latest_session.get("first_min") or []
    if expected_day and first and first[0] != expected_day.isoformat():
        return [], 0.0
    other = latest_session.get("other_min") or []
    trend: list[float] = []
    if len(first) > 3 and (value := as_float(first[3])) is not None:
        trend.append(value)
    trend.extend(
        value
        for item in other
        if isinstance(item, list) and item and (value := as_float(item[0])) is not None
    )
    return trend, min(1.0, len(trend) / 391) if trend else 0.0


def fetch_sina_forex_intraday_trend(symbol: str, expected_day: date | None = None) -> tuple[list[float], float]:
    url = (
        "https://vip.stock.finance.sina.com.cn/forex/api/jsonp.php/var%20_data=/"
        f"NewForexService.getMinKline?symbol={quote(symbol)}&scale=1&datalen=1440"
    )
    text = http_get(url, "utf-8", {"Accept": "application/json"})
    match = re.search(r"var\s+_data\s*=\s*\((.*)\)\s*;?\s*$", text, re.S)
    if not match:
        return [], 0.0
    raw_values = json.loads(match.group(1)) or []
    values = _latest_day_items(raw_values, "d", expected_day)
    trend = [
        value
        for item in values
        if (value := as_float(item.get("c"))) is not None
    ]
    if not values or not trend:
        return [], 0.0
    try:
        latest = datetime.strptime(str(values[-1]["d"]), "%Y-%m-%d %H:%M:%S")
    except (KeyError, TypeError, ValueError):
        return trend, 0.0
    progress = (latest.hour * 60 + latest.minute) / (24 * 60)
    return trend, max(0.0, min(1.0, progress))


def fetch_sina_hk_intraday_trend(symbol: str, observed_at: datetime | None = None) -> tuple[list[float], float]:
    code = re.sub(r"^(?:rt_)?hk", "", symbol, flags=re.I)
    url = (
        "https://stock.finance.sina.com.cn/hkstock/api/jsonp_v2.php/var%20_data=/"
        f"HK_StockService.getHKMinline?symbol={quote(code)}"
    )
    text = http_get(url, "utf-8", {"Accept": "application/json"})
    match = re.search(r"var\s+_data\s*=\s*\((.*)\)\s*;?\s*$", text, re.S)
    if not match:
        return [], 0.0
    values = json.loads(match.group(1)) or []
    trend = [
        value
        for item in values
        if isinstance(item, dict) and (value := as_float(item.get("p"))) is not None
    ]
    if not values or not trend:
        return [], 0.0
    sessions = [["09:30", "11:59"], ["13:00", "16:00"]]
    progress = trading_session_progress(str(values[-1].get("m", "")), sessions)
    # The HK endpoint supplies clock times only. A line ending hours ahead
    # of the current quote is still showing the prior close.
    if observed_at and progress > trading_session_progress(observed_at.strftime("%H:%M"), sessions) + 0.05:
        return [], 0.0
    return trend, progress


def fetch_sina_global_index_intraday_trend(symbol: str, expected_day: date | None = None) -> tuple[list[float], float]:
    code = re.sub(r"^znb_", "", symbol, flags=re.I)
    min_url = f"https://gi.finance.sina.com.cn/hq/min?symbol={quote(code)}"
    time_url = f"https://gi.finance.sina.com.cn/hq/time?symbol={quote(code)}"
    data = json.loads(http_get(min_url, "utf-8", {"Accept": "application/json"}))
    values = data.get("result", {}).get("data") or []
    if expected_day and values and len(values[0]) > 4 and values[0][4] != expected_day.isoformat():
        return [], 0.0
    trend = [
        value
        for item in values
        if isinstance(item, list) and len(item) > 1 and (value := as_float(item[1])) is not None
    ]
    if not values or not trend:
        return [], 0.0
    sessions_data = json.loads(http_get(time_url, "utf-8", {"Accept": "application/json"}))
    sessions = sessions_data.get("result", {}).get("data", {}).get("time") or []
    progress = trading_session_progress(str(values[-1][0]), sessions)
    return trend, progress


def quote_trend_type(symbol: str) -> tuple[str, str] | None:
    lower = symbol.lower()
    if lower.startswith(("sh", "sz", "bj")):
        return "cn", symbol
    if lower.startswith("hf_"):
        return "global", symbol[3:].upper()
    if lower.startswith("nf_"):
        return "inner", symbol
    if lower.startswith(("gb_", "usr_")):
        code = symbol.split("_", 1)[1].lstrip("$")
        us_index_codes = {"ixic", "dji", "ndx", "inx"}
        return "us", f".{code.upper()}" if code.lower() in us_index_codes else code.upper()
    if lower.startswith("fx_"):
        return "forex", symbol
    if lower.startswith(("hk", "rt_hk")):
        return "hk", symbol
    if lower.startswith("znb_"):
        return "global_index", symbol
    # SGE endpoints currently return empty K-line data on Sina; use local accumulation directly.
    if lower.startswith("sge_"):
        return None
    return None


def beijing_now() -> datetime:
    return datetime.now(timezone(timedelta(hours=8))).replace(tzinfo=None)


def sge_session(moment: datetime) -> tuple[datetime, float]:
    """Separate the day and overnight charts. Keep the last session frozen during breaks."""
    if moment.hour >= 20:
        start = moment.replace(hour=20, minute=0, second=0, microsecond=0)
    elif moment.hour >= 9:
        start = moment.replace(hour=9, minute=0, second=0, microsecond=0)
    else:
        start = (moment - timedelta(days=1)).replace(hour=20, minute=0, second=0, microsecond=0)
    return start, min(1.0, (moment - start) / timedelta(hours=6, minutes=30))


def _fetch_single_trend(
    key: str,
    quote_defs: dict[str, dict[str, str]],
    observed_at: datetime | None,
) -> tuple[str, list[float], float] | None:
    definition = quote_defs.get(key)
    if definition is None:
        return None
    trend_type = quote_trend_type(definition["symbol"])
    if key in GLOBAL_TREND_SYMBOLS:
        trend_type = ("global", GLOBAL_TREND_SYMBOLS[key])
    if trend_type is None:
        return None
    kind, symbol = trend_type
    expected_day = observed_at.date() if observed_at else None
    if kind == "global":
        values, progress = fetch_sina_global_intraday_trend(symbol, expected_day)
    elif kind == "inner":
        values, progress = fetch_sina_inner_intraday_trend(symbol, expected_day)
    elif kind == "us":
        values, progress = fetch_sina_us_intraday_trend(symbol, expected_day)
    elif kind == "forex":
        values, progress = fetch_sina_forex_intraday_trend(symbol, expected_day)
    elif kind == "hk":
        values, progress = fetch_sina_hk_intraday_trend(symbol, observed_at)
    elif kind == "global_index":
        values, progress = fetch_sina_global_index_intraday_trend(symbol, expected_day)
    else:
        values, progress = fetch_sina_intraday_trend(symbol, expected_day)
    if not values:
        return None
    return key, values, progress


def fetch_sina_trends(
    keys: list[str],
    quote_defs: dict[str, dict[str, str]],
    observations: dict[str, datetime] | None = None,
) -> dict[str, tuple[list[float], float]]:
    if not keys:
        return {}
    trends: dict[str, tuple[list[float], float]] = {}
    max_workers = min(6, len(keys))
    # A single malformed response must be isolated even for one visible symbol.
    times = observations or {}
    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = [executor.submit(_fetch_single_trend, key, quote_defs, times.get(key)) for key in keys]
        for future in as_completed(futures):
            try:
                result = future.result()
            except Exception:
                continue
            if result is not None:
                trends[result[0]] = (result[1], result[2])
    return trends


def fetch_sina_quotes(
    sina_codes: list[str] | None = None,
    removed_preset_keys: list[str] | set[str] | None = None,
) -> dict[str, Quote]:
    custom_symbols = normalize_sina_codes(sina_codes)
    removed = set(removed_preset_keys or [])
    quote_defs = build_quote_defs(custom_symbols)

    preset_parsers = {
        "xau": lambda a: parse_sina_global_future(a.get("hf_GC", []), "纽约金", "hf_GC", "USD/oz"),
        "cn": lambda a: parse_sina_sge(a.get("SGE_AU9999", []), "沪金99", "SGE_AU9999"),
        "nq": lambda a: parse_sina_global_future(a.get("hf_NQ", []), "纳指期货", "hf_NQ", "USD"),
        "sh": lambda a: parse_sina_index(a.get("sh000001", []), "上证指数", "sh000001"),
        "star": lambda a: parse_sina_index(a.get("sh000688", []), "科创50", "sh000688"),
        "oil": lambda a: parse_sina_global_future(a.get("hf_CL", []), "纽约原油", "hf_CL", "USD/bbl"),
        "usd": lambda a: parse_sina_fx(a.get("fx_susdcny", []), "美元汇率", "fx_susdcny"),
        "jpy": lambda a: parse_sina_fx(a.get("fx_sjpycny", []), "日元汇率", "fx_sjpycny"),
    }

    active_preset_keys = [key for key in BASE_QUOTE_DEFS if key not in removed]
    symbols = [BASE_QUOTE_DEFS[key]["symbol"] for key in active_preset_keys]
    symbols.extend(custom_symbols)
    if not symbols:
        return {}

    assignments = parse_sina_assignments(
        http_get(f"https://hq.sinajs.cn/list={','.join(symbols)}", "gbk")
    )

    parsers = {key: preset_parsers[key] for key in active_preset_keys}
    for symbol in custom_symbols:
        parsers[custom_quote_key(symbol)] = (
            lambda a, custom_symbol=symbol: parse_custom_sina_quote(
                a.get(custom_symbol, []),
                custom_symbol,
            )
        )

    quotes: dict[str, Quote] = {}
    for key, parser in parsers.items():
        definition = quote_defs[key]
        try:
            quotes[key] = parser(assignments)
        except RuntimeError as exc:
            quotes[key] = Quote(definition["name"], definition["symbol"], error=str(exc))
    return quotes
