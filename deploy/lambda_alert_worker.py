from __future__ import annotations

from datetime import datetime, timezone, timedelta
import json
import os
from typing import Any

from local_app import analyze_universe, json_default, market_now


MARKET_TZ = timezone(timedelta(hours=5, minutes=30), name="IST")


def lambda_handler(event: dict[str, Any] | None, context: object) -> dict[str, Any]:
    event = event or {}
    state_bucket = required_env("STATE_BUCKET")
    from_email = required_env("SES_FROM_EMAIL")
    recipients = parse_recipients(required_env("ALERT_EMAIL_TO"))
    aws_region = os.environ.get("AWS_REGION") or os.environ.get("SES_REGION") or "ap-southeast-2"

    analysis = analyze_universe()
    alerts = [
        row
        for row in analysis.get("predictions", [])
        if isinstance(row, dict) and str(row.get("decision")) == "alert"
    ]

    sent_state = load_sent_state(state_bucket)
    sent_keys = set(sent_state.get("sent_keys", []))
    new_alerts = [row for row in alerts if alert_key(analysis, row) not in sent_keys]

    if event.get("send_test_email"):
        subject = "Lowday Lab SES test"
        body = "SES is working for Lowday Lab. This is a manual Lambda test email."
        send_email(aws_region, from_email, recipients, subject, body)
        return {"ok": True, "mode": "test_email", "recipients": len(recipients)}

    emails_sent = 0
    sent_alert_rows = []
    for row in new_alerts:
        send_email(
            aws_region,
            from_email,
            recipients,
            subject=f"Lowday alert: {row.get('symbol')} entered buy zone",
            body=format_alert_email(analysis, row),
        )
        sent_keys.add(alert_key(analysis, row))
        sent_alert_rows.append(row)
        emails_sent += len(recipients)

    sent_state.update(
        {
            "trade_date": analysis.get("trade_date"),
            "updated_at": market_now().isoformat(),
            "sent_keys": sorted(sent_keys),
        }
    )
    save_json(state_bucket, sent_state_key(), sent_state)
    save_json(state_bucket, "latest_analysis.json", analysis)
    try:
        learning_result = update_learning_state(state_bucket, analysis, sent_alert_rows)
    except Exception as exc:
        learning_result = {"ok": False, "error": str(exc)}

    return {
        "ok": True,
        "trade_date": analysis.get("trade_date"),
        "data_source": analysis.get("data_source"),
        "upstox_status": analysis.get("upstox_status"),
        "daily_ohlc_status": analysis.get("daily_ohlc_status"),
        "alert_count": len(alerts),
        "new_alert_count": len(new_alerts),
        "emails_sent": emails_sent,
        "learning": learning_result,
    }


def required_env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise ValueError(f"{name} environment variable is required")
    return value


def parse_recipients(raw: str) -> list[str]:
    recipients = [item.strip() for item in raw.split(",") if item.strip()]
    if not recipients:
        raise ValueError("ALERT_EMAIL_TO must include at least one email address")
    return recipients


def sent_state_key() -> str:
    return f"sent_alerts/{market_now().date().isoformat()}.json"


def alert_key(analysis: dict[str, Any], row: dict[str, Any]) -> str:
    low_zone = row.get("predicted_low_zone") or []
    low_zone_text = "-".join(str(value) for value in low_zone)
    return f"{analysis.get('trade_date')}:{row.get('symbol')}:{low_zone_text}:low-zone-alert"


def load_sent_state(bucket: str) -> dict[str, Any]:
    try:
        return load_json(bucket, sent_state_key())
    except FileNotFoundError:
        return {"trade_date": market_now().date().isoformat(), "sent_keys": []}


def update_learning_state(bucket: str, analysis: dict[str, Any], sent_alert_rows: list[dict[str, Any]]) -> dict[str, Any]:
    now = market_now()
    trade_date = str(analysis.get("trade_date") or now.date().isoformat())
    predictions = [row for row in analysis.get("predictions", []) if isinstance(row, dict)]
    save_json(
        bucket,
        f"learning/snapshots/{trade_date}/{now.strftime('%H%M%S')}.json",
        compact_learning_snapshot(analysis, predictions),
    )

    open_key = f"learning/open_alerts/{trade_date}.json"
    try:
        state = load_json(bucket, open_key)
    except FileNotFoundError:
        state = {"trade_date": trade_date, "alerts": []}

    alerts = [item for item in state.get("alerts", []) if isinstance(item, dict)]
    by_symbol = {str(row.get("symbol")): row for row in predictions}
    updated_outcomes = 0
    for alert in alerts:
        if alert.get("outcome") not in {None, "", "open"}:
            continue
        symbol = str(alert.get("symbol"))
        row = by_symbol.get(symbol)
        if not row:
            continue
        last_price = as_float(row.get("last_price"))
        if last_price is None:
            continue
        alert["last_seen_price"] = last_price
        alert["last_seen_at"] = now.isoformat()
        alert["max_seen_price"] = max(as_float(alert.get("max_seen_price")) or last_price, last_price)
        alert["min_seen_price"] = min(as_float(alert.get("min_seen_price")) or last_price, last_price)
        target_1 = as_float(alert.get("target_1"))
        stop_loss = as_float(alert.get("stop_loss"))
        if target_1 is not None and last_price >= target_1:
            alert["outcome"] = "target_1_hit"
            alert["outcome_at"] = now.isoformat()
            updated_outcomes += 1
        elif stop_loss is not None and last_price <= stop_loss:
            alert["outcome"] = "stop_hit"
            alert["outcome_at"] = now.isoformat()
            updated_outcomes += 1
        elif now.hour > 15 or (now.hour == 15 and now.minute >= 30):
            alert["outcome"] = "no_result"
            alert["outcome_at"] = now.isoformat()
            updated_outcomes += 1

    existing_ids = {str(item.get("alert_id")) for item in alerts}
    added_alerts = 0
    for row in sent_alert_rows:
        alert_id = alert_key(analysis, row)
        if alert_id in existing_ids:
            continue
        alerts.append(new_learning_alert(analysis, row, alert_id, now))
        existing_ids.add(alert_id)
        added_alerts += 1

    state.update(
        {
            "trade_date": trade_date,
            "updated_at": now.isoformat(),
            "alerts": alerts,
        }
    )
    save_json(bucket, open_key, state)
    save_json(bucket, f"learning/daily/{trade_date}.json", build_daily_learning_summary(state))
    return {
        "ok": True,
        "snapshot_saved": True,
        "open_alerts": sum(1 for item in alerts if item.get("outcome") in {None, "", "open"}),
        "added_alerts": added_alerts,
        "updated_outcomes": updated_outcomes,
    }


def compact_learning_snapshot(analysis: dict[str, Any], predictions: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "generated_at": analysis.get("generated_at"),
        "trade_date": analysis.get("trade_date"),
        "mode": analysis.get("mode"),
        "data_source": analysis.get("data_source"),
        "upstox_status": analysis.get("upstox_status"),
        "daily_ohlc_status": analysis.get("daily_ohlc_status"),
        "alert_policy": analysis.get("alert_policy"),
        "predictions": [
            {
                "symbol": row.get("symbol"),
                "last_price": row.get("last_price"),
                "day_open": row.get("day_open"),
                "day_high": row.get("day_high"),
                "day_low": row.get("day_low"),
                "volume": row.get("volume"),
                "predicted_low_zone": row.get("predicted_low_zone"),
                "target_1": row.get("target_1"),
                "target_2": row.get("target_2"),
                "stop_loss": row.get("stop_loss"),
                "confidence": row.get("confidence"),
                "decision": row.get("decision"),
                "model": row.get("model"),
                "historical_prediction": row.get("historical_prediction"),
            }
            for row in predictions
        ],
    }


def new_learning_alert(analysis: dict[str, Any], row: dict[str, Any], alert_id: str, now: datetime) -> dict[str, Any]:
    last_price = as_float(row.get("last_price"))
    return {
        "alert_id": alert_id,
        "trade_date": analysis.get("trade_date"),
        "created_at": now.isoformat(),
        "symbol": row.get("symbol"),
        "model": row.get("model"),
        "entry_price": last_price,
        "predicted_low_zone": row.get("predicted_low_zone"),
        "expected_high": (row.get("historical_prediction") or {}).get("expected_high")
        if isinstance(row.get("historical_prediction"), dict)
        else None,
        "target_1": row.get("target_1"),
        "target_2": row.get("target_2"),
        "stop_loss": row.get("stop_loss"),
        "confidence": row.get("confidence"),
        "alert_policy": analysis.get("alert_policy"),
        "data_source": row.get("data_source"),
        "outcome": "open",
        "last_seen_price": last_price,
        "last_seen_at": now.isoformat(),
        "max_seen_price": last_price,
        "min_seen_price": last_price,
    }


def build_daily_learning_summary(state: dict[str, Any]) -> dict[str, Any]:
    alerts = [item for item in state.get("alerts", []) if isinstance(item, dict)]
    return {
        "trade_date": state.get("trade_date"),
        "updated_at": state.get("updated_at"),
        "alert_count": len(alerts),
        "open_count": sum(1 for item in alerts if item.get("outcome") in {None, "", "open"}),
        "target_1_hit_count": sum(1 for item in alerts if item.get("outcome") == "target_1_hit"),
        "stop_hit_count": sum(1 for item in alerts if item.get("outcome") == "stop_hit"),
        "no_result_count": sum(1 for item in alerts if item.get("outcome") == "no_result"),
        "alerts": alerts,
    }


def as_float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def load_json(bucket: str, key: str) -> dict[str, Any]:
    s3 = boto3_client("s3")
    try:
        response = s3.get_object(Bucket=bucket, Key=key)
    except Exception as exc:
        if exc.__class__.__name__ in {"NoSuchKey", "ClientError"}:
            error = getattr(exc, "response", {}).get("Error", {})
            if error.get("Code") in {"NoSuchKey", "404", "NotFound"}:
                raise FileNotFoundError(key) from exc
        raise
    return json.loads(response["Body"].read().decode("utf-8"))


def save_json(bucket: str, key: str, payload: dict[str, Any]) -> None:
    s3 = boto3_client("s3")
    s3.put_object(
        Bucket=bucket,
        Key=key,
        Body=json.dumps(payload, default=json_default, indent=2).encode("utf-8"),
        ContentType="application/json",
    )


def send_email(region: str, from_email: str, recipients: list[str], subject: str, body: str) -> None:
    ses = boto3_client("ses", region_name=region)
    ses.send_email(
        Source=from_email,
        Destination={"ToAddresses": recipients},
        Message={
            "Subject": {"Data": subject, "Charset": "UTF-8"},
            "Body": {"Text": {"Data": body, "Charset": "UTF-8"}},
        },
    )


def format_alert_email(analysis: dict[str, Any], row: dict[str, Any]) -> str:
    return "\n".join(
        [
            "Lowday Lab manual alert",
            "",
            f"Trade date: {analysis.get('trade_date')}",
            f"Symbol: {row.get('symbol')}",
            f"Last price: {row.get('last_price')}",
            f"Entry zone: {row.get('manual_entry_range')}",
            f"Stop loss: {row.get('stop_loss')}",
            f"Target 1: {row.get('target_1')}",
            f"Target 2: {row.get('target_2')}",
            f"Confidence: {row.get('confidence')}",
            f"Likely low-time window: {row.get('predicted_low_time_window')}",
            f"Data source: {row.get('data_source')}",
            "",
            str(row.get("message")),
            "",
            "This is a manual paper-trading alert, not financial advice. Confirm price action yourself before placing any trade.",
        ]
    )


def boto3_client(service: str, **kwargs: Any) -> Any:
    import boto3

    return boto3.client(service, **kwargs)
