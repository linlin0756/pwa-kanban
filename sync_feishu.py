from __future__ import annotations

import json
import re
import sys
import time
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


PROJECT_DIR = Path(__file__).resolve().parent
OUTPUT_FILE = PROJECT_DIR / "data.json"
CONFIG_CANDIDATES = (
    Path(r"D:\新建文件夹 (5)\feishu_keys.txt"),
    Path(r"D:\feishu_keys.txt"),
)
API_BASE = "https://open.feishu.cn/open-apis"
CHINA_TZ = timezone(timedelta(hours=8))


@dataclass(frozen=True)
class FeishuConfig:
    app_id: str
    app_secret: str
    app_token: str
    table_ids: dict[str, str]


def fail(message: str) -> None:
    print(f"错误：{message}", file=sys.stderr)
    raise SystemExit(1)


def clean_config_value(value: str) -> str:
    return value.strip().strip("\"'")


def find_config_file() -> Path:
    for path in CONFIG_CANDIDATES:
        if path.is_file():
            return path
    checked = "、".join(str(path) for path in CONFIG_CANDIDATES)
    fail(f"未找到飞书配置文件，已检查：{checked}")
    raise AssertionError("unreachable")


def load_config(path: Path) -> FeishuConfig:
    text = path.read_text(encoding="utf-8-sig")

    app_id = ""
    app_secret = ""
    app_token = ""
    table_ids: dict[str, str] = {}

    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue

        matched = re.match(r"^APP\s*ID\s*[:：=]\s*(.+)$", stripped, re.IGNORECASE)
        if matched:
            app_id = clean_config_value(matched.group(1))
            continue

        matched = re.match(r"^APP\s*Secret\s*[:：=]\s*(.+)$", stripped, re.IGNORECASE)
        if matched:
            app_secret = clean_config_value(matched.group(1))
            continue

        matched = re.match(r"^app_token\s*[:：=]\s*(.+)$", stripped, re.IGNORECASE)
        if matched:
            app_token = clean_config_value(matched.group(1))
            continue

        table_match = re.search(r"\b(tbl[A-Za-z0-9]+)\b", stripped)
        if table_match:
            table_id = table_match.group(1)
            if "业绩" in stripped:
                table_ids["business"] = table_id
            elif "费用" in stripped:
                table_ids["fees"] = table_id
            elif "渠道" in stripped:
                table_ids["channels"] = table_id

    missing = [
        name
        for name, value in (
            ("APP ID", app_id),
            ("APP Secret", app_secret),
            ("app_token", app_token),
        )
        if not value
    ]
    if missing:
        fail(f"配置文件缺少字段：{', '.join(missing)}")
    if set(table_ids) != {"business", "fees", "channels"}:
        fail("配置文件未完整识别三张表的 table_id")

    return FeishuConfig(app_id, app_secret, app_token, table_ids)


def request_json(
    method: str,
    path_or_url: str,
    *,
    payload: dict[str, Any] | None = None,
    access_token: str | None = None,
) -> dict[str, Any]:
    url = path_or_url if path_or_url.startswith("http") else API_BASE + path_or_url
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    headers = {
        "Accept": "application/json",
        "User-Agent": "case-dashboard-feishu-sync/1.0",
    }
    if body is not None:
        headers["Content-Type"] = "application/json; charset=utf-8"
    if access_token:
        headers["Authorization"] = f"Bearer {access_token}"

    last_error: Exception | None = None
    max_attempts = 6
    for attempt in range(1, max_attempts + 1):
        try:
            request = Request(url, data=body, headers=headers, method=method)
            with urlopen(request, timeout=30) as response:
                result = json.loads(response.read().decode("utf-8"))
            if result.get("code", 0) != 0:
                if result.get("code") == 1254290 and attempt < max_attempts:
                    last_error = RuntimeError("飞书 API 限流")
                    time.sleep(min(2 ** attempt, 12))
                    continue
                message = result.get("msg") or result.get("message") or "未知飞书 API 错误"
                fail(f"飞书 API 返回错误：{message}（code={result.get('code')}）")
            return result
        except HTTPError as error:
            response_text = error.read().decode("utf-8", errors="replace")
            last_error = RuntimeError(f"HTTP {error.code}: {response_text[:300]}")
            if error.code not in {429, 500, 502, 503, 504} or attempt == max_attempts:
                break
        except (URLError, TimeoutError, json.JSONDecodeError) as error:
            last_error = error
            if attempt == max_attempts:
                break
        time.sleep(min(attempt * 1.5, 12))

    fail(f"请求飞书 API 失败：{last_error}")
    raise AssertionError("unreachable")


def get_tenant_access_token(config: FeishuConfig) -> str:
    result = request_json(
        "POST",
        "/auth/v3/tenant_access_token/internal",
        payload={"app_id": config.app_id, "app_secret": config.app_secret},
    )
    token = result.get("tenant_access_token")
    if not token:
        fail("tenant_access_token 获取成功但响应中没有 token")
    return str(token)


def fetch_all_records(app_token: str, table_id: str, access_token: str) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    page_token = ""

    for _ in range(100):
        query = {"page_size": 200}
        if page_token:
            query["page_token"] = page_token
        path = (
            f"/bitable/v1/apps/{app_token}/tables/{table_id}/records?"
            + urlencode(query)
        )
        result = request_json("GET", path, access_token=access_token)
        data = result.get("data") or {}
        records.extend(data.get("items") or [])
        if not data.get("has_more"):
            return records
        page_token = str(data.get("page_token") or "")
        if not page_token:
            fail("飞书分页响应标记 has_more=true，但未返回 page_token")
        time.sleep(0.6)

    fail("分页次数超过安全上限，已停止读取")
    raise AssertionError("unreachable")


def canonical_key(value: str) -> str:
    return re.sub(r"\s+", "", str(value)).lower()


def field_map(record: dict[str, Any]) -> dict[str, Any]:
    fields = record.get("fields") or {}
    return {canonical_key(key): value for key, value in fields.items()}


def get_field(fields: dict[str, Any], *names: str) -> Any:
    for name in names:
        key = canonical_key(name)
        if key in fields:
            return fields[key]
    return None


def as_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    if isinstance(value, list):
        parts = [as_text(item) for item in value]
        return " / ".join(part for part in parts if part)
    if isinstance(value, dict):
        for key in ("text", "name", "value", "link"):
            if key in value:
                text = as_text(value[key])
                if text:
                    return text
        return ""
    return str(value).strip()


def as_number(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, list):
        if not value:
            return None
        return as_number(value[0])
    if isinstance(value, dict):
        for key in ("value", "number", "text"):
            if key in value:
                number = as_number(value[key])
                if number is not None:
                    return number
        return None

    text = str(value).strip()
    if not text:
        return None
    is_percent = text.endswith(("%", "％"))
    text = text.replace(",", "").replace("，", "").replace(" ", "")
    text = text.rstrip("%％")
    try:
        number = float(text)
    except ValueError:
        return None
    return number / 100 if is_percent else number


def as_int(value: Any) -> int | None:
    number = as_number(value)
    return int(round(number)) if number is not None else None


def money_to_wan(value: Any, unit: Any) -> float | None:
    number = as_number(value)
    if number is None:
        return None
    unit_text = as_text(unit)
    if "亿" in unit_text:
        return number * 10000
    if "万" not in unit_text and "元" in unit_text:
        return number / 10000
    return number


def parse_year_month(record: dict[str, Any]) -> tuple[int | None, int | None]:
    fields = field_map(record)
    year = as_int(get_field(fields, "年份"))
    month = as_int(get_field(fields, "月份序号"))
    raw_month = get_field(fields, "月份", "时间")

    if month is None:
        raw_number = as_int(raw_month)
        if raw_number is not None and 1 <= raw_number <= 12:
            month = raw_number

    if isinstance(raw_month, (int, float)) and not isinstance(raw_month, bool):
        timestamp = float(raw_month)
        if timestamp > 10_000_000_000:
            timestamp /= 1000
        try:
            date = datetime.fromtimestamp(timestamp, tz=CHINA_TZ)
            year = year or date.year
            month = month or date.month
        except (OverflowError, OSError, ValueError):
            pass

    raw_text = as_text(raw_month)
    matched = re.search(r"(20\d{2})\D{0,3}(\d{1,2})", raw_text)
    if matched:
        year = year or int(matched.group(1))
        month = month or int(matched.group(2))

    if month is not None and not 1 <= month <= 12:
        month = None
    return year, month


def empty_months() -> list[float | None]:
    return [None] * 12


def set_month_value(target: list[float | None], month: int, value: float | None, mode: str = "sum") -> None:
    if value is None:
        return
    index = month - 1
    if mode == "replace" or target[index] is None:
        target[index] = value
    else:
        target[index] = float(target[index]) + value


def round_value(value: float | None, digits: int = 6) -> float | None:
    if value is None:
        return None
    return round(float(value), digits)


def build_business(
    records: list[dict[str, Any]],
    target_year: int,
    previous_year: int,
) -> dict[str, Any]:
    parsed: list[tuple[dict[str, Any], int, int]] = []
    project_rows: list[tuple[dict[str, Any], int, int]] = []

    for record in records:
        fields = field_map(record)
        year, month = parse_year_month(record)
        if year is None or month is None:
            continue
        parsed.append((fields, year, month))
        object_type = as_text(get_field(fields, "对象类型", "对象"))
        source = as_text(get_field(fields, "数据来源"))
        if "项目整体" in object_type or "月度汇总" in source:
            project_rows.append((fields, year, month))

    if not project_rows:
        fail("业绩表中未找到“项目整体/月度汇总”记录，无法生成驾驶舱汇总数据")

    years = (previous_year, target_year)
    arrays = {
        "amount": {str(year): empty_months() for year in years},
        "subs": {str(year): empty_months() for year in years},
        "signs": {str(year): empty_months() for year in years},
    }

    for fields, year, month in project_rows:
        if year not in years:
            continue
        year_key = str(year)
        metric = as_text(get_field(fields, "指标"))
        value = get_field(fields, "数值")
        unit = get_field(fields, "单位")
        if metric == "签约金额":
            set_month_value(arrays["amount"][year_key], month, money_to_wan(value, unit))
        elif metric == "认购套数":
            set_month_value(arrays["subs"][year_key], month, as_number(value))
        elif metric == "签约套数":
            set_month_value(arrays["signs"][year_key], month, as_number(value))

    for group in arrays.values():
        for month_values in group.values():
            for index, value in enumerate(month_values):
                month_values[index] = round_value(value, 4)

    return arrays


def build_fees(
    records: list[dict[str, Any]],
    target_year: int,
    previous_year: int,
) -> dict[str, Any]:
    years = (previous_year, target_year)
    actual = {str(year): empty_months() for year in years}
    budget = {str(year): empty_months() for year in years}
    subjects: dict[str, dict[str, float]] = defaultdict(lambda: {"actual": 0.0, "budget": 0.0})

    for record in records:
        fields = field_map(record)
        year, month = parse_year_month(record)
        if year not in years or month is None:
            continue
        subject = as_text(get_field(fields, "费用科目", "科目")) or "未分类"
        actual_wan = money_to_wan(get_field(fields, "实际支出（元）", "实际支出"), "元")
        budget_wan = money_to_wan(get_field(fields, "预算金额（元）", "预算金额"), "元")
        set_month_value(actual[str(year)], month, actual_wan)
        set_month_value(budget[str(year)], month, budget_wan)

        if year == target_year:
            if actual_wan is not None:
                subjects[subject]["actual"] += actual_wan
            if budget_wan is not None:
                subjects[subject]["budget"] += budget_wan

    for group in (actual, budget):
        for month_values in group.values():
            for index, value in enumerate(month_values):
                month_values[index] = round_value(value, 4)

    subject_rows = [
        {
            "name": name,
            "actual": round_value(values["actual"], 4) or 0,
            "budget": round_value(values["budget"], 4) or 0,
        }
        for name, values in subjects.items()
    ]
    subject_rows.sort(key=lambda item: (item["actual"], item["budget"]), reverse=True)
    if not subject_rows:
        fail("费用表中没有可用记录")

    return {"actual": actual, "budget": budget, "subjects": subject_rows}


def build_channels(
    records: list[dict[str, Any]],
    target_year: int,
    previous_year: int,
) -> dict[str, Any]:
    years = (previous_year, target_year)
    visit = {str(year): empty_months() for year in years}
    valid = {str(year): empty_months() for year in years}
    deal = {str(year): empty_months() for year in years}
    sign = {str(year): empty_months() for year in years}
    mix: dict[str, dict[str, float]] = defaultdict(
        lambda: {"visit": 0.0, "valid": 0.0, "deal": 0.0, "sign": 0.0}
    )

    for record in records:
        fields = field_map(record)
        year, month = parse_year_month(record)
        if year not in years or month is None:
            continue
        year_key = str(year)
        name = as_text(get_field(fields, "渠道名称", "渠道")) or "未分类"
        row = {
            "visit": as_number(get_field(fields, "来访量（组）", "来访组数", "来访")),
            "valid": as_number(get_field(fields, "有效来访量（组）", "有效来访量", "有效来访")),
            "deal": as_number(get_field(fields, "成交套数（认购）", "认购套数", "成交套数")),
            "sign": as_number(get_field(fields, "签约套数")),
        }

        set_month_value(visit[year_key], month, row["visit"])
        set_month_value(valid[year_key], month, row["valid"])
        set_month_value(deal[year_key], month, row["deal"])
        set_month_value(sign[year_key], month, row["sign"])

        if year == target_year:
            for key, value in row.items():
                if value is not None:
                    mix[name][key] += value

    for group in (visit, valid, deal, sign):
        for month_values in group.values():
            for index, value in enumerate(month_values):
                month_values[index] = round_value(value, 4)

    mix_rows = [
        {
            "name": name,
            "visit": round_value(values["visit"], 4) or 0,
            "valid": round_value(values["valid"], 4) or 0,
            "deal": round_value(values["deal"], 4) or 0,
            "sign": round_value(values["sign"], 4) or 0,
        }
        for name, values in mix.items()
    ]
    mix_rows.sort(key=lambda item: (item["visit"], item["deal"]), reverse=True)
    if not mix_rows:
        fail("渠道表中没有可用记录")

    return {
        "visit": visit,
        "valid": valid,
        "deal": deal,
        "sign": sign,
        "mix": mix_rows,
    }


def validate_dashboard(data: dict[str, Any]) -> None:
    target_year = data["meta"]["year"]
    previous_year = data["meta"]["previousYear"]
    year_keys = (str(previous_year), str(target_year))

    paths = (
        ("business", "amount"),
        ("business", "subs"),
        ("business", "signs"),
        ("fees", "actual"),
        ("fees", "budget"),
        ("channels", "visit"),
        ("channels", "valid"),
        ("channels", "deal"),
        ("channels", "sign"),
    )
    for section, metric in paths:
        for year_key in year_keys:
            values = data[section][metric][year_key]
            if len(values) != 12:
                fail(f"{section}.{metric}.{year_key} 不是 12 个月数据")

    required = (
        ("business.amount", data["business"]["amount"][str(target_year)]),
        ("fees.actual", data["fees"]["actual"][str(target_year)]),
        ("channels.visit", data["channels"]["visit"][str(target_year)]),
    )
    for label, values in required:
        if not any(value is not None for value in values):
            fail(f"{target_year} 年的 {label} 没有数据")


def main() -> None:
    config_path = find_config_file()
    config = load_config(config_path)
    print(f"已读取配置：{config_path}")

    access_token = get_tenant_access_token(config)
    print("tenant_access_token 获取成功")

    raw_tables: dict[str, list[dict[str, Any]]] = {}
    for name, table_id in config.table_ids.items():
        raw_tables[name] = fetch_all_records(config.app_token, table_id, access_token)
        print(f"{name} 表读取完成：{len(raw_tables[name])} 条")

    all_years: list[int] = []
    for records in raw_tables.values():
        for record in records:
            year, month = parse_year_month(record)
            if year is not None and month is not None:
                all_years.append(year)
    if not all_years:
        fail("三张表中没有解析出年份和月份")

    target_year = max(all_years)
    previous_year = target_year - 1
    business_metrics = build_business(raw_tables["business"], target_year, previous_year)
    fees = build_fees(raw_tables["fees"], target_year, previous_year)
    channels = build_channels(raw_tables["channels"], target_year, previous_year)

    latest_month = 0
    for index, value in enumerate(business_metrics["amount"][str(target_year)], start=1):
        if value is not None:
            latest_month = index

    dashboard_data = {
        "meta": {
            "year": target_year,
            "previousYear": previous_year,
            "snapshot": f"{target_year}-{latest_month:02d}" if latest_month else str(target_year),
            "generatedAt": datetime.now(CHINA_TZ).isoformat(timespec="seconds"),
            "source": "飞书多维表格：业绩与房源去化 / 费用与预算 / 渠道与来访转化",
            "recordCounts": {
                "business": len(raw_tables["business"]),
                "fees": len(raw_tables["fees"]),
                "channels": len(raw_tables["channels"]),
            },
        },
        "business": business_metrics,
        "fees": fees,
        "channels": channels,
    }

    validate_dashboard(dashboard_data)
    OUTPUT_FILE.write_text(
        json.dumps(dashboard_data, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    amount_total = sum(
        value for value in dashboard_data["business"]["amount"][str(target_year)] if value is not None
    )
    visit_total = sum(
        value for value in dashboard_data["channels"]["visit"][str(target_year)] if value is not None
    )
    print(
        f"data.json 已生成：{OUTPUT_FILE}；"
        f"{target_year} 签约额 {amount_total / 10000:.2f} 亿元，来访 {visit_total:.0f} 组"
    )


if __name__ == "__main__":
    main()
