"""Deterministic demo dataset for Director.

Used when DEMO_MODE=true so the whole product (dashboard, reports, slices,
attribution models, insights, weekly summary, associated conversions, API)
works end-to-end without real Yandex credentials.

Real connectors live in app/services/direct_connector.py and metrica_connector.py.
"""

from __future__ import annotations

import hashlib
import math
import random
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from .config import get_settings
from .models import (
    ATTRIBUTION_MODELS,
    DIM_COLUMNS,
    Ad,
    AdAccount,
    AdGroup,
    AssociatedConversionDaily,
    Campaign,
    Connection,
    DirectGoalStat,
    DirectStatDaily,
    MartCampaignDaily,
    MartSliceDaily,
    MetricaCounter,
    MetricaGoal,
    MetricaGoalStat,
    MetricaStatDaily,
    User,
    VisitChain,
)
from .security import hash_password
from .services.comparison import resolve_period
from .services.db_utils import bulk_insert
from .services.token_crypto import encrypt_token
from .timeutil import naive_utcnow, today_msk

DEMO_ACCOUNT_EXTERNAL = "demo-direct-1"
DEMO_ACCOUNT_LOGIN = "romashka-ads"
DEMO_ACCOUNT_NAME = "ООО «Ромашка» — Директ"
DEMO_COUNTER_EXTERNAL = "12345678"
DEMO_COUNTER_NAME = "Сайт romashka.ru — Метрика"
DEMO_COUNTER_SITE = "https://romashka.ru"

MODEL_FACTORS_METRICA = {
    "last": 1.0,
    "cross_device_last_significant": 0.91,
    "cross_device_first": 1.13,
    "automatic": 1.19,
}
MODEL_FACTORS_DIRECT = {
    "last": 1.0,
    "cross_device_last_significant": 0.94,
    "cross_device_first": 1.07,
    "automatic": 1.12,
}


@dataclass
class SegmentSpec:
    gender: str
    age: str
    device_type: str
    mobile_platform: str
    os: str
    browser: str
    income_grade: str
    geo_country: str
    geo_region: str
    geo_city: str
    weight: float

    def dims(self) -> dict[str, str]:
        data = {
            "gender": self.gender,
            "age": self.age,
            "income_grade": self.income_grade,
            "device_type": self.device_type,
            "mobile_platform": self.mobile_platform,
            "os": self.os,
            "browser": self.browser,
            "geo_country": self.geo_country,
            "geo_region": self.geo_region,
            "geo_city": self.geo_city,
        }
        return {d: data[d] for d in DIM_COLUMNS}


SEGMENTS: list[SegmentSpec] = [
    SegmentSpec("Женщины", "25–34", "Смартфон", "iOS", "iOS", "Safari", "2–5%", "Россия", "Москва", "Москва", 0.25),
    SegmentSpec(
        "Мужчины", "25–34", "Компьютер", "", "Windows", "Chrome", "Топ 1%", "Россия", "Санкт-Петербург", "Санкт-Петербург", 0.26
    ),
    SegmentSpec(
        "Женщины", "35–44", "Смартфон", "Android", "Android", "Chrome", "6–10%", "Россия", "Свердловская область", "Екатеринбург", 0.21
    ),
    SegmentSpec(
        "Мужчины", "18–24", "Смартфон", "Android", "Android", "Yandex Browser", "Остальные", "Россия", "Новосибирская область", "Новосибирск", 0.16
    ),
    SegmentSpec(
        "Мужчины", "45+", "Планшет", "iPadOS", "iPadOS", "Safari", "Остальные", "Россия", "Республика Татарстан", "Казань", 0.12
    ),
]


@dataclass
class GroupSpec:
    ext: str
    name: str
    ads: list[tuple[str, str]] = field(default_factory=list)


@dataclass
class CampaignSpec:
    ext: str
    name: str
    campaign_type: str
    groups: list[GroupSpec]
    impressions: float
    ctr: float
    cpc: float
    visit_rate: float
    bounce: float
    depth: float
    duration: float
    lead_rate: float
    order_rate: float
    order_value: float
    phase: float


CAMPAIGNS: list[CampaignSpec] = [
    CampaignSpec(
        ext="101",
        name="Поиск — брендовые запросы",
        campaign_type="TEXT",
        groups=[
            GroupSpec(
                "101-g1",
                "Бренд и доставка",
                [
                    ("101-g1-a1", "Объявление «Ромашка — официальный сайт»"),
                    ("101-g1-a2", "Объявление «Ромашка — доставка по России»"),
                ],
            ),
            GroupSpec(
                "101-g2",
                "Бренд и акции",
                [
                    ("101-g2-a1", "Объявление «Ромашка — акции недели»"),
                    ("101-g2-a2", "Объявление «Ромашка — каталог новинок»"),
                ],
            ),
        ],
        impressions=9000,
        ctr=0.12,
        cpc=28,
        visit_rate=0.82,
        bounce=0.16,
        depth=3.4,
        duration=190,
        lead_rate=0.045,
        order_rate=0.012,
        order_value=4500,
        phase=0.2,
    ),
    CampaignSpec(
        ext="102",
        name="Поиск — общие запросы",
        campaign_type="TEXT",
        groups=[
            GroupSpec(
                "102-g1",
                "Категории товаров",
                [
                    ("102-g1-a1", "Объявление «Каталог - категория»"),
                    ("102-g1-a2", "Объявление «Подборка по цене»"),
                ],
            ),
            GroupSpec(
                "102-g2",
                "Конкуренты",
                [
                    ("102-g2-a1", "Объявление «Сравнение с аналогами»"),
                    ("102-g2-a2", "Объявление «Выгодная замена»"),
                ],
            ),
        ],
        impressions=14000,
        ctr=0.07,
        cpc=42,
        visit_rate=0.78,
        bounce=0.32,
        depth=2.6,
        duration=140,
        lead_rate=0.022,
        order_rate=0.006,
        order_value=3800,
        phase=1.4,
    ),
    CampaignSpec(
        ext="103",
        name="РСЯ — ретаргетинг",
        campaign_type="DISPLAY",
        groups=[
            GroupSpec(
                "103-g1",
                "Корзина",
                [
                    ("103-g1-a1", "Баннер «Товар ждёт в корзине»"),
                    ("103-g1-a2", "Баннер «Скидка на первый заказ»"),
                ],
            ),
            GroupSpec(
                "103-g2",
                "Смотрели товар",
                [
                    ("103-g2-a1", "Баннер «Похожие товары»"),
                    ("103-g2-a2", "Баннер «Отзывы покупателей»"),
                ],
            ),
        ],
        impressions=22000,
        ctr=0.018,
        cpc=19,
        visit_rate=0.75,
        bounce=0.48,
        depth=2.1,
        duration=85,
        lead_rate=0.012,
        order_rate=0.004,
        order_value=2900,
        phase=2.6,
    ),
    CampaignSpec(
        ext="104",
        name="Мастер кампаний — новинки",
        campaign_type="UNIFIED",
        groups=[
            GroupSpec(
                "104-g1",
                "Автотаргетинг",
                [
                    ("104-g1-a1", "Объявление «Новинки сезона»"),
                    ("104-g1-a2", "Объявление «Хиты продаж»"),
                ],
            ),
            GroupSpec(
                "104-g2",
                "Интересы",
                [
                    ("104-g2-a1", "Объявление «Идеи для дома»"),
                    ("104-g2-a2", "Объявление «Подарки и наборы»"),
                ],
            ),
        ],
        impressions=6000,
        ctr=0.05,
        cpc=34,
        visit_rate=0.80,
        bounce=0.36,
        depth=2.5,
        duration=120,
        lead_rate=0.020,
        order_rate=0.007,
        order_value=4200,
        phase=3.7,
    ),
]

# Drift applied to the "current" default weekly period to produce realistic
# significant deviations for insights and the weekly summary.
DRIFT: dict[str, dict[str, float]] = {
    "101": {"clicks": 0.78, "cost": 1.30, "impressions": 1.05, "bounce": 1.04, "depth": 1.0, "duration": 1.0},
    "102": {"clicks": 0.78, "cost": 0.95, "impressions": 1.0, "bounce": 1.28, "depth": 0.98, "duration": 0.98},
    "103": {"clicks": 0.62, "cost": 0.70, "impressions": 1.0, "bounce": 1.0, "depth": 1.0, "duration": 1.0},
    "104": {"clicks": 1.22, "cost": 1.15, "impressions": 0.95, "bounce": 0.98, "depth": 1.03, "duration": 1.02},
}


def _seed_rng(*parts: Any) -> random.Random:
    raw = ":".join(str(p) for p in parts).encode("utf-8")
    digest = hashlib.md5(raw).hexdigest()
    return random.Random(int(digest[:12], 16))


def _clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, value))


def _split_int(total: int, weights: list[float]) -> list[int]:
    if total <= 0:
        return [0 for _ in weights]
    raw = [total * w for w in weights]
    floors = [int(x) for x in raw]
    remainder = total - sum(floors)
    order = sorted(range(len(raw)), key=lambda i: raw[i] - floors[i], reverse=True)
    for i in order[:remainder]:
        floors[i] += 1
    return floors


def _split_float(total: float, weights: list[float], digits: int = 2) -> list[float]:
    vals = [round(total * w, digits) for w in weights]
    diff = round(total - sum(vals), digits)
    if vals:
        idx = max(range(len(weights)), key=lambda i: weights[i])
        vals[idx] = round(vals[idx] + diff, digits)
    return vals


def _normalize(weights: list[float]) -> list[float]:
    s = sum(weights)
    return [w / s for w in weights]


def _day_factors(spec: CampaignSpec, d: date, today: date, start: date, in_current: bool) -> dict[str, float]:
    progress = max(0.0, min(1.0, (d - start).days / max(1, (today - start).days)))
    trend = 1.0 + 0.14 * progress
    season = 1.0 + 0.10 * math.sin(2 * math.pi * (d.timetuple().tm_yday / 365.0) + spec.phase)
    if d.month in (11, 12):
        season += 0.05
    weekday = 0.80 if d.weekday() == 6 else (0.86 if d.weekday() == 5 else 1.0)
    rng = _seed_rng("factors", d.isoformat(), spec.ext)
    noise = 0.93 + rng.random() * 0.14
    factor = trend * season * weekday * noise
    drift = DRIFT[spec.ext] if in_current else {}
    return {
        "base": factor,
        "impressions": drift.get("impressions", 1.0),
        "clicks": drift.get("clicks", 1.0),
        "cost": drift.get("cost", 1.0),
        "bounce": drift.get("bounce", 1.0),
        "depth": drift.get("depth", 1.0),
        "duration": drift.get("duration", 1.0),
        "progress": progress,
    }


def _generate_day_rows(
    d: date,
    account_id: int,
    counter_id: int,
    today: date,
    start: date,
    current_start: date,
    current_end: date,
    campaign_names: dict[str, str],
) -> dict[str, list[dict[str, Any]]]:
    in_current = current_start <= d <= current_end
    out: dict[str, list[dict[str, Any]]] = {
        "direct_stats": [],
        "direct_goals": [],
        "metrica_stats": [],
        "metrica_goals": [],
    }
    for spec in CAMPAIGNS:
        f = _day_factors(spec, d, today, start, in_current)
        rng = _seed_rng("day", d.isoformat(), spec.ext)
        base = f["base"]

        impressions = int(round(spec.impressions * base * f["impressions"]))
        clicks = int(round(spec.impressions * base * spec.ctr * f["clicks"]))
        clicks = min(clicks, impressions)
        cost = round(clicks * spec.cpc * f["cost"] * (0.97 + rng.random() * 0.06), 2)
        visits = int(round(clicks * spec.visit_rate * (0.96 + rng.random() * 0.08)))
        visits = min(visits, clicks)
        bounce = _clamp(spec.bounce * f["bounce"] * (0.95 + rng.random() * 0.10), 0.05, 0.85)
        depth = spec.depth * f["depth"] * (0.96 + rng.random() * 0.08)
        duration = spec.duration * f["duration"] * (0.94 + rng.random() * 0.12)
        order_value = spec.order_value * (1.0 + 0.08 * f["progress"]) * (0.95 + rng.random() * 0.10)

        seg_weights = _normalize([s.weight * (0.90 + rng.random() * 0.20) for s in SEGMENTS])
        seg_impressions = _split_int(impressions, seg_weights)
        seg_clicks = _split_int(clicks, seg_weights)
        seg_cost = _split_float(cost, seg_weights)
        seg_visits = _split_int(visits, seg_weights)

        for idx, seg in enumerate(SEGMENTS):
            dims = seg.dims()
            c_name = campaign_names[spec.ext]
            # --- Direct campaign-level segment row ---
            out["direct_stats"].append(
                {
                    "account_id": account_id,
                    "level": "campaign",
                    "campaign_ext": spec.ext,
                    "campaign_name": c_name,
                    "group_ext": "",
                    "group_name": "",
                    "ad_ext": "",
                    "ad_name": "",
                    "stat_date": d,
                    **dims,
                    "impressions": seg_impressions[idx],
                    "clicks": seg_clicks[idx],
                    "cost": seg_cost[idx],
                }
            )
            # --- Metrica base segment row ---
            sv = seg_visits[idx]
            seg_pageviews = int(round(sv * depth * (0.95 + rng.random() * 0.10)))
            seg_bounce = _clamp(bounce * (0.93 + rng.random() * 0.14), 0.03, 0.92)
            seg_duration = duration * (0.92 + rng.random() * 0.16)
            out["metrica_stats"].append(
                {
                    "counter_id": counter_id,
                    "account_id": account_id,
                    "campaign_ext": spec.ext,
                    "campaign_name": c_name,
                    "stat_date": d,
                    **dims,
                    "visits": sv,
                    "visitors": int(round(sv * 0.87)),
                    "pageviews": seg_pageviews,
                    "bounce_rate": seg_bounce,
                    "avg_visit_duration": round(seg_duration, 2),
                }
            )

            # --- Conversions per segment: lead + order ---
            lead_visits = sv * spec.lead_rate * (0.9 + rng.random() * 0.2)
            order_visits = sv * spec.order_rate * (0.9 + rng.random() * 0.2)
            order_revenue = order_visits * order_value * (0.94 + rng.random() * 0.12)
            lead_visitors = lead_visits * 0.93
            order_visitors = order_visits * 0.93

            for model in ATTRIBUTION_MODELS:
                mf = MODEL_FACTORS_METRICA[model]
                m_lead = round(lead_visits * mf, 2)
                m_order = round(order_visits * mf, 2)
                m_lead_vis = round(lead_visitors * mf, 2)
                m_order_vis = round(order_visitors * mf, 2)
                m_revenue = round(order_revenue * mf, 2)
                base_row = {
                    "counter_id": counter_id,
                    "account_id": account_id,
                    "campaign_ext": spec.ext,
                    "campaign_name": c_name,
                    "stat_date": d,
                    "attribution_model": model,
                    **dims,
                }
                out["metrica_goals"].append(
                    {**base_row, "goal_key": "goal_lead", "goal_name": "Заявка", "goal_visits": m_lead, "goal_visitors": m_lead_vis, "revenue": 0.0}
                )
                out["metrica_goals"].append(
                    {**base_row, "goal_key": "goal_order", "goal_name": "Покупка", "goal_visits": m_order, "goal_visitors": m_order_vis, "revenue": m_revenue}
                )
                out["metrica_goals"].append(
                    {
                        **base_row,
                        "goal_key": "__all__",
                        "goal_name": "Все цели",
                        "goal_visits": round(m_lead + m_order, 2),
                        "goal_visitors": round((m_lead_vis + m_order_vis) * 0.84, 2),
                        "revenue": m_revenue,
                    }
                )

                # --- Direct goal stats (used for Direct-only income slice) ---
                df = MODEL_FACTORS_DIRECT[model]
                d_lead = round(lead_visits * df * 0.94, 2)
                d_order = round(order_visits * df * 0.94, 2)
                d_revenue = round(order_revenue * df * 0.94, 2)
                for goal_key, goal_name, conv, rev in (
                    ("goal_lead", "Заявка", d_lead, 0.0),
                    ("goal_order", "Покупка", d_order, d_revenue),
                ):
                    clicks_seg = seg_clicks[idx]
                    cost_seg = seg_cost[idx]
                    out["direct_goals"].append(
                        {
                            "account_id": account_id,
                            "campaign_ext": spec.ext,
                            "campaign_name": c_name,
                            "stat_date": d,
                            "goal_key": goal_key,
                            "goal_name": goal_name,
                            "attribution_model": model,
                            **dims,
                            "conversions": conv,
                            "conversion_rate": round((conv / clicks_seg * 100.0) if clicks_seg else 0.0, 3),
                            "cost_per_conversion": round(cost_seg / conv, 2) if conv > 0 else None,
                            "revenue": rev,
                            "roi": round((rev - cost_seg) / cost_seg * 100.0, 2) if (cost_seg > 0 and rev > 0) else None,
                        }
                    )

        # --- Direct group & ad rows (Direct-only drill-down) ---
        group_shares = [0.56, 0.44]
        g_imp = _split_int(impressions, group_shares)
        g_clicks = _split_int(clicks, group_shares)
        g_cost = _split_float(cost, group_shares)
        for g_idx, group in enumerate(spec.groups):
            out["direct_stats"].append(
                {
                    "account_id": account_id,
                    "level": "group",
                    "campaign_ext": spec.ext,
                    "campaign_name": campaign_names[spec.ext],
                    "group_ext": group.ext,
                    "group_name": group.name,
                    "ad_ext": "",
                    "ad_name": "",
                    "stat_date": d,
                    **{dim: "" for dim in DIM_COLUMNS},
                    "impressions": g_imp[g_idx],
                    "clicks": g_clicks[g_idx],
                    "cost": g_cost[g_idx],
                }
            )
            ad_shares = [0.6, 0.4] if len(group.ads) == 2 else [1.0 / max(1, len(group.ads))] * len(group.ads)
            a_imp = _split_int(g_imp[g_idx], ad_shares)
            a_clicks = _split_int(g_clicks[g_idx], ad_shares)
            a_cost = _split_float(g_cost[g_idx], ad_shares)
            for a_idx, (ad_ext, ad_name) in enumerate(group.ads):
                out["direct_stats"].append(
                    {
                        "account_id": account_id,
                        "level": "ad",
                        "campaign_ext": spec.ext,
                        "campaign_name": campaign_names[spec.ext],
                        "group_ext": group.ext,
                        "group_name": group.name,
                        "ad_ext": ad_ext,
                        "ad_name": ad_name,
                        "stat_date": d,
                        **{dim: "" for dim in DIM_COLUMNS},
                        "impressions": a_imp[a_idx],
                        "clicks": a_clicks[a_idx],
                        "cost": a_cost[a_idx],
                    }
                )
    return out


def generate_demo_raw(
    session: Session,
    account: AdAccount,
    counter: MetricaCounter,
    start: date,
    end: date,
    today: date | None = None,
) -> dict[str, int]:
    """(Re)generate deterministic raw demo data for the date range, idempotently."""
    today = today or today_msk()
    current = resolve_period(today, "week")
    campaign_names = {c.ext: c.name for c in CAMPAIGNS}
    # Clear affected range from raw tables to guarantee idempotency.
    for model_cls in (DirectStatDaily, DirectGoalStat):
        session.execute(
            delete(model_cls.__table__).where(
                model_cls.account_id == account.id,
                model_cls.stat_date >= start,
                model_cls.stat_date <= end,
            )
        )
    for model_cls in (MetricaStatDaily, MetricaGoalStat):
        session.execute(
            delete(model_cls.__table__).where(
                model_cls.counter_id == counter.id,
                model_cls.stat_date >= start,
                model_cls.stat_date <= end,
            )
        )

    totals = {"direct_stats": 0, "direct_goals": 0, "metrica_stats": 0, "metrica_goals": 0}
    chunk_days = 10
    cur = start
    while cur <= end:
        chunk_end = min(end, cur + timedelta(days=chunk_days - 1))
        buffers: dict[str, list[dict[str, Any]]] = {
            "direct_stats": [],
            "direct_goals": [],
            "metrica_stats": [],
            "metrica_goals": [],
        }
        d = cur
        while d <= chunk_end:
            day_rows = _generate_day_rows(
                d, account.id, counter.id, today, today - timedelta(days=730), current.start, current.end, campaign_names
            )
            for key in buffers:
                buffers[key].extend(day_rows[key])
            d += timedelta(days=1)
        bulk_insert(session, DirectStatDaily, buffers["direct_stats"])
        bulk_insert(session, DirectGoalStat, buffers["direct_goals"])
        bulk_insert(session, MetricaStatDaily, buffers["metrica_stats"])
        bulk_insert(session, MetricaGoalStat, buffers["metrica_goals"])
        for key in totals:
            totals[key] += len(buffers[key])
        cur = chunk_end + timedelta(days=1)
    return totals


# ---------------------------------------------------------------------------
# Demo visit chains for associated conversions
# ---------------------------------------------------------------------------

DIRECT_SOURCE = "Реклама в Яндекс Директе"
OTHER_SOURCES = ["Переходы из поисковых систем", "Социальные сети", "Прямые заходы"]


def generate_demo_visit_chains(
    session: Session,
    counter: MetricaCounter,
    start: date,
    end: date,
    today: date | None = None,
) -> int:
    """Generate synthetic visitor chains (Metrika Pro-like) and upsert VisitChain rows."""
    session.execute(
        delete(VisitChain.__table__).where(
            VisitChain.counter_id == counter.id,
            VisitChain.visit_time >= datetime.combine(start, time.min),
            VisitChain.visit_time <= datetime.combine(end, time.max),
        )
    )
    rows: list[dict[str, Any]] = []
    loaded_at = naive_utcnow()
    d = start
    while d <= end:
        rng = _seed_rng("chains", d.isoformat())
        if d.weekday() == 6:
            visitor_count = 12
        elif d.weekday() == 5:
            visitor_count = 14
        else:
            visitor_count = 18
        for i in range(visitor_count):
            visitor_id = f"visitor-{d.isoformat()}-{i}"
            scenario = i % 18
            if scenario < 5:
                # Associated: direct click first, conversion from another source later.
                campaign = CAMPAIGNS[scenario % len(CAMPAIGNS)].ext
                source = OTHER_SOURCES[scenario % len(OTHER_SOURCES)]
                goals = ["goal_lead"] if scenario < 4 else ["goal_order"]
                t1 = datetime.combine(d, time(9, 10)) + timedelta(minutes=i * 7)
                t2 = t1 + timedelta(hours=1, minutes=20 + int(rng.random() * 90))
                rows.append(
                    {
                        "counter_id": counter.id,
                        "visitor_id": visitor_id,
                        "visit_id": f"{d.isoformat()}-{i}-1",
                        "visit_time": t1,
                        "source_name": DIRECT_SOURCE,
                        "source_engine": "direct",
                        "campaign_ext": campaign,
                        "utm_source": "yandex",
                        "utm_campaign": f"camp-{campaign}",
                        "goals": [],
                        "is_direct_visit": True,
                        "version": 1,
                        "sign": 1,
                        "loaded_at": loaded_at,
                    }
                )
                rows.append(
                    {
                        "counter_id": counter.id,
                        "visitor_id": visitor_id,
                        "visit_id": f"{d.isoformat()}-{i}-2",
                        "visit_time": t2,
                        "source_name": source,
                        "source_engine": "organic" if "поиск" in source else "other",
                        "campaign_ext": "",
                        "utm_source": "",
                        "utm_campaign": "",
                        "goals": goals,
                        "is_direct_visit": False,
                        "version": 1,
                        "sign": 1,
                        "loaded_at": loaded_at,
                    }
                )
            elif scenario < 8:
                # Direct conversion (not associated).
                campaign = CAMPAIGNS[(scenario + 1) % len(CAMPAIGNS)].ext
                t1 = datetime.combine(d, time(11, 0)) + timedelta(minutes=i * 5)
                rows.append(
                    {
                        "counter_id": counter.id,
                        "visitor_id": visitor_id,
                        "visit_id": f"{d.isoformat()}-{i}-1",
                        "visit_time": t1,
                        "source_name": DIRECT_SOURCE,
                        "source_engine": "direct",
                        "campaign_ext": campaign,
                        "utm_source": "yandex",
                        "utm_campaign": f"camp-{campaign}",
                        "goals": ["goal_lead"],
                        "is_direct_visit": True,
                        "version": 1,
                        "sign": 1,
                        "loaded_at": loaded_at,
                    }
                )
            elif scenario < 12:
                # Direct visit, later non-direct visit without a goal.
                campaign = CAMPAIGNS[scenario % len(CAMPAIGNS)].ext
                t1 = datetime.combine(d, time(13, 0)) + timedelta(minutes=i * 4)
                t2 = t1 + timedelta(minutes=35)
                rows.append(
                    {
                        "counter_id": counter.id,
                        "visitor_id": visitor_id,
                        "visit_id": f"{d.isoformat()}-{i}-1",
                        "visit_time": t1,
                        "source_name": DIRECT_SOURCE,
                        "source_engine": "direct",
                        "campaign_ext": campaign,
                        "utm_source": "yandex",
                        "utm_campaign": f"camp-{campaign}",
                        "goals": [],
                        "is_direct_visit": True,
                        "version": 1,
                        "sign": 1,
                        "loaded_at": loaded_at,
                    }
                )
                rows.append(
                    {
                        "counter_id": counter.id,
                        "visitor_id": visitor_id,
                        "visit_id": f"{d.isoformat()}-{i}-2",
                        "visit_time": t2,
                        "source_name": OTHER_SOURCES[0],
                        "source_engine": "organic",
                        "campaign_ext": "",
                        "utm_source": "",
                        "utm_campaign": "",
                        "goals": [],
                        "is_direct_visit": False,
                        "version": 1,
                        "sign": 1,
                        "loaded_at": loaded_at,
                    }
                )
            else:
                # Non-direct conversion without Direct in the chain.
                t1 = datetime.combine(d, time(15, 0)) + timedelta(minutes=i * 3)
                rows.append(
                    {
                        "counter_id": counter.id,
                        "visitor_id": visitor_id,
                        "visit_id": f"{d.isoformat()}-{i}-1",
                        "visit_time": t1,
                        "source_name": OTHER_SOURCES[i % len(OTHER_SOURCES)],
                        "source_engine": "other",
                        "campaign_ext": "",
                        "utm_source": "",
                        "utm_campaign": "",
                        "goals": ["goal_lead"] if i % 2 == 0 else [],
                        "is_direct_visit": False,
                        "version": 1,
                        "sign": 1,
                        "loaded_at": loaded_at,
                    }
                )
        d += timedelta(days=1)
    if rows:
        bulk_insert(session, VisitChain, rows)
    return len(rows)


# ---------------------------------------------------------------------------
# Seeding
# ---------------------------------------------------------------------------


def ensure_seed_users(session: Session) -> tuple[User, User]:
    settings = get_settings()
    admin = session.scalars(select(User).where(User.email == settings.admin_email)).first()
    if admin is None:
        admin = User(
            email=settings.admin_email,
            full_name=settings.admin_name,
            password_hash=hash_password(settings.admin_password),
            role="admin",
            is_active=True,
        )
        session.add(admin)
    demo_user = session.scalars(select(User).where(User.email == settings.demo_user_email)).first()
    if demo_user is None:
        demo_user = User(
            email=settings.demo_user_email,
            full_name=settings.demo_user_name,
            password_hash=hash_password(settings.demo_user_password),
            role="user",
            is_active=True,
        )
        session.add(demo_user)
    session.flush()
    return admin, demo_user


def ensure_demo_accounts(session: Session, admin_id: int | None = None) -> tuple[AdAccount, MetricaCounter]:
    account = session.scalars(select(AdAccount).where(AdAccount.external_id == DEMO_ACCOUNT_EXTERNAL)).first()
    if account is None:
        direct_conn = Connection(
            provider="direct",
            yandex_login=DEMO_ACCOUNT_LOGIN,
            access_token_enc=encrypt_token("demo-direct-access-token") or "",
            refresh_token_enc=encrypt_token("demo-direct-refresh-token"),
            status="active",
            scope="direct:read",
            connected_by=admin_id,
        )
        session.add(direct_conn)
        session.flush()
        account = AdAccount(
            connection_id=direct_conn.id,
            external_id=DEMO_ACCOUNT_EXTERNAL,
            login=DEMO_ACCOUNT_LOGIN,
            name=DEMO_ACCOUNT_NAME,
            currency="RUB",
            timezone="Europe/Moscow",
            status="active",
        )
        session.add(account)
        session.flush()
    counter = session.scalars(select(MetricaCounter).where(MetricaCounter.external_id == DEMO_COUNTER_EXTERNAL)).first()
    if counter is None:
        metrica_conn = Connection(
            provider="metrica",
            yandex_login=DEMO_ACCOUNT_LOGIN,
            access_token_enc=encrypt_token("demo-metrica-access-token") or "",
            refresh_token_enc=encrypt_token("demo-metrica-refresh-token"),
            status="active",
            scope="metrika:read",
            connected_by=admin_id,
        )
        session.add(metrica_conn)
        session.flush()
        counter = MetricaCounter(
            connection_id=metrica_conn.id,
            external_id=DEMO_COUNTER_EXTERNAL,
            name=DEMO_COUNTER_NAME,
            site=DEMO_COUNTER_SITE,
            status="active",
            linked_ad_account_id=account.id,
        )
        session.add(counter)
        session.flush()
    elif counter.linked_ad_account_id is None:
        counter.linked_ad_account_id = account.id
    return account, counter


def ensure_demo_structure(session: Session, account: AdAccount, counter: MetricaCounter) -> None:
    existing = session.scalars(select(Campaign).where(Campaign.account_id == account.id)).first()
    if existing is None:
        for spec in CAMPAIGNS:
            campaign = Campaign(
                account_id=account.id,
                external_id=spec.ext,
                name=spec.name,
                campaign_type=spec.campaign_type,
                state="ON",
                status="ACCEPTED",
                start_date=date(2024, 1, 1),
            )
            session.add(campaign)
            session.flush()
            for gspec in spec.groups:
                group = AdGroup(
                    campaign_id=campaign.id, external_id=gspec.ext, name=gspec.name, state="ON", status="ACCEPTED"
                )
                session.add(group)
                session.flush()
                for ad_ext, ad_name in gspec.ads:
                    session.add(
                        Ad(group_id=group.id, external_id=ad_ext, name=ad_name, state="ON", status="ACCEPTED")
                    )
    goals = [("goal_lead", "Заявка", False), ("goal_order", "Покупка", True)]
    for ext, name, is_revenue in goals:
        existing_goal = session.scalars(
            select(MetricaGoal).where(MetricaGoal.counter_id == counter.id, MetricaGoal.external_id == ext)
        ).first()
        if existing_goal is None:
            session.add(
                MetricaGoal(
                    counter_id=counter.id,
                    account_id=account.id,
                    external_id=ext,
                    name=name,
                    is_target=True,
                    is_revenue=is_revenue,
                    status="active",
                )
            )
    session.flush()


def seed_demo(session: Session, today: date | None = None, reset_account_data: bool = False) -> dict[str, Any]:
    """Create demo users, accounts, 2 years of raw data, marts, insights and weekly summary."""
    settings = get_settings()
    today = today or today_msk()
    admin, demo_user = ensure_seed_users(session)
    account, counter = ensure_demo_accounts(session, admin.id)
    ensure_demo_structure(session, account, counter)
    session.commit()

    has_mart = session.scalars(
        select(func.count()).select_from(MartCampaignDaily).where(MartCampaignDaily.account_id == account.id)
    ).one()
    if reset_account_data or not has_mart:
        from .services.associated import compute_associated_conversions
        from .services.insights_engine import run_insights
        from .services.mart import rebuild_marts
        from .services.weekly import generate_weekly_summary

        history_days = int(settings.demo_history_days)
        start = today - timedelta(days=history_days)
        end = today - timedelta(days=1)
        if reset_account_data:
            for model_cls in (MartCampaignDaily, MartSliceDaily, AssociatedConversionDaily):
                session.execute(delete(model_cls.__table__).where(model_cls.account_id == account.id))
            session.commit()
        generate_demo_raw(session, account, counter, start, end, today)
        session.commit()
        rebuild_marts(session, account_id=account.id, full=True)
        session.commit()
        chain_start = max(start, today - timedelta(days=89))
        generate_demo_visit_chains(session, counter, chain_start, end, today)
        compute_associated_conversions(session, account.id, chain_start, end)
        account.last_synced_at = naive_utcnow()
        counter.last_synced_at = naive_utcnow()
        session.commit()
        run_insights(session, account.id, today=today)
        generate_weekly_summary(session, account.id, today=today)
        session.commit()
    return {"account_id": account.id, "counter_id": counter.id, "today": today.isoformat()}
