from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    false,
    true,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base
from .timeutil import naive_utcnow

ATTRIBUTION_MODELS: tuple[str, ...] = (
    "last",
    "cross_device_last_significant",
    "cross_device_first",
    "automatic",
)

ATTRIBUTION_MODEL_LABELS: dict[str, str] = {
    "last": "Последний переход",
    "cross_device_last_significant": "Последний значимый переход (кросс-девайс)",
    "cross_device_first": "Первый переход (кросс-девайс)",
    "automatic": "Автоматическая атрибуция",
}

DIM_COLUMNS = (
    "gender",
    "age",
    "income_grade",
    "device_type",
    "mobile_platform",
    "os",
    "browser",
    "geo_country",
    "geo_region",
    "geo_city",
)


class DimsMixin:
    """Slice dimensions. Empty string means "not set / all"."""

    gender: Mapped[str] = mapped_column(String(32), default="", server_default="")
    age: Mapped[str] = mapped_column(String(32), default="", server_default="")
    income_grade: Mapped[str] = mapped_column(String(32), default="", server_default="")
    device_type: Mapped[str] = mapped_column(String(32), default="", server_default="")
    mobile_platform: Mapped[str] = mapped_column(String(32), default="", server_default="")
    os: Mapped[str] = mapped_column(String(32), default="", server_default="")
    browser: Mapped[str] = mapped_column(String(32), default="", server_default="")
    geo_country: Mapped[str] = mapped_column(String(64), default="", server_default="")
    geo_region: Mapped[str] = mapped_column(String(128), default="", server_default="")
    geo_city: Mapped[str] = mapped_column(String(128), default="", server_default="")


def dims_columns() -> list[str]:
    return list(DIM_COLUMNS)


# ---------------------------------------------------------------------------
# Users & auth
# ---------------------------------------------------------------------------


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    full_name: Mapped[str] = mapped_column(String(255), default="", server_default="")
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[str] = mapped_column(String(16), default="user", server_default="user", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true(), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=naive_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=naive_utcnow, onupdate=naive_utcnow, nullable=False)


# ---------------------------------------------------------------------------
# Connections, accounts, OAuth
# ---------------------------------------------------------------------------


class Connection(Base):
    __tablename__ = "connections"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    provider: Mapped[str] = mapped_column(String(16), nullable=False)  # direct | metrica
    yandex_login: Mapped[str] = mapped_column(String(128), default="", server_default="")
    access_token_enc: Mapped[str] = mapped_column(Text, nullable=False)
    refresh_token_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    scope: Mapped[str] = mapped_column(Text, default="", server_default="")
    status: Mapped[str] = mapped_column(String(16), default="active", server_default="active")
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    connected_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=naive_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=naive_utcnow, onupdate=naive_utcnow, nullable=False)

    ad_accounts: Mapped[list[AdAccount]] = relationship(back_populates="connection", cascade="all, delete-orphan")
    metrica_counters: Mapped[list[MetricaCounter]] = relationship(
        back_populates="connection", cascade="all, delete-orphan"
    )


class OAuthState(Base):
    __tablename__ = "oauth_states"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    state: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    provider: Mapped[str] = mapped_column(String(16), nullable=False)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    redirect_after: Mapped[str] = mapped_column(String(255), default="/settings", server_default="/settings")
    used: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    created_at: Mapped[datetime] = mapped_column(DateTime, default=naive_utcnow, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)


class AdAccount(Base):
    __tablename__ = "ad_accounts"
    __table_args__ = (UniqueConstraint("connection_id", "external_id", name="uq_ad_accounts_connection_external"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    connection_id: Mapped[int] = mapped_column(ForeignKey("connections.id", ondelete="CASCADE"), nullable=False)
    external_id: Mapped[str] = mapped_column(String(64), nullable=False)
    login: Mapped[str] = mapped_column(String(128), default="", server_default="")
    name: Mapped[str] = mapped_column(String(255), default="", server_default="")
    currency: Mapped[str] = mapped_column(String(8), default="RUB", server_default="RUB")
    timezone: Mapped[str] = mapped_column(String(64), default="Europe/Moscow", server_default="Europe/Moscow")
    status: Mapped[str] = mapped_column(String(24), default="active", server_default="active")
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=naive_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=naive_utcnow, onupdate=naive_utcnow, nullable=False)

    connection: Mapped[Connection] = relationship(back_populates="ad_accounts")
    campaigns: Mapped[list[Campaign]] = relationship(back_populates="account", cascade="all, delete-orphan")


class MetricaCounter(Base):
    __tablename__ = "metrica_counters"
    __table_args__ = (UniqueConstraint("connection_id", "external_id", name="uq_metrica_counters_connection_external"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    connection_id: Mapped[int] = mapped_column(ForeignKey("connections.id", ondelete="CASCADE"), nullable=False)
    external_id: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(255), default="", server_default="")
    site: Mapped[str] = mapped_column(String(255), default="", server_default="")
    status: Mapped[str] = mapped_column(String(24), default="active", server_default="active")
    linked_ad_account_id: Mapped[int | None] = mapped_column(
        ForeignKey("ad_accounts.id", ondelete="SET NULL"), nullable=True
    )
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=naive_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=naive_utcnow, onupdate=naive_utcnow, nullable=False)

    connection: Mapped[Connection] = relationship(back_populates="metrica_counters")


# ---------------------------------------------------------------------------
# Direct structure
# ---------------------------------------------------------------------------


class Campaign(Base):
    __tablename__ = "campaigns"
    __table_args__ = (UniqueConstraint("account_id", "external_id", name="uq_campaigns_account_external"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("ad_accounts.id", ondelete="CASCADE"), nullable=False)
    external_id: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(500), nullable=False)
    campaign_type: Mapped[str] = mapped_column(String(32), default="TEXT", server_default="TEXT")
    state: Mapped[str] = mapped_column(String(32), default="ON", server_default="ON")
    status: Mapped[str] = mapped_column(String(32), default="ACCEPTED", server_default="ACCEPTED")
    start_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=naive_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=naive_utcnow, onupdate=naive_utcnow, nullable=False)

    account: Mapped[AdAccount] = relationship(back_populates="campaigns")
    groups: Mapped[list[AdGroup]] = relationship(back_populates="campaign", cascade="all, delete-orphan")


class AdGroup(Base):
    __tablename__ = "ad_groups"
    __table_args__ = (UniqueConstraint("campaign_id", "external_id", name="uq_ad_groups_campaign_external"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    campaign_id: Mapped[int] = mapped_column(ForeignKey("campaigns.id", ondelete="CASCADE"), nullable=False)
    external_id: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(500), nullable=False)
    state: Mapped[str] = mapped_column(String(32), default="ON", server_default="ON")
    status: Mapped[str] = mapped_column(String(32), default="ACCEPTED", server_default="ACCEPTED")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=naive_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=naive_utcnow, onupdate=naive_utcnow, nullable=False)

    campaign: Mapped[Campaign] = relationship(back_populates="groups")
    ads: Mapped[list[Ad]] = relationship(back_populates="group", cascade="all, delete-orphan")


class Ad(Base):
    __tablename__ = "ads"
    __table_args__ = (UniqueConstraint("group_id", "external_id", name="uq_ads_group_external"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    group_id: Mapped[int] = mapped_column(ForeignKey("ad_groups.id", ondelete="CASCADE"), nullable=False)
    external_id: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(500), nullable=False)
    state: Mapped[str] = mapped_column(String(32), default="ON", server_default="ON")
    status: Mapped[str] = mapped_column(String(32), default="ACCEPTED", server_default="ACCEPTED")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=naive_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=naive_utcnow, onupdate=naive_utcnow, nullable=False)

    group: Mapped[AdGroup] = relationship(back_populates="ads")


# ---------------------------------------------------------------------------
# Raw data: Direct
# ---------------------------------------------------------------------------


class DirectStatDaily(DimsMixin, Base):
    __tablename__ = "direct_stats_daily"
    __table_args__ = (
        UniqueConstraint(
            "account_id",
            "level",
            "campaign_ext",
            "group_ext",
            "ad_ext",
            "stat_date",
            *DIM_COLUMNS,
            name="uq_direct_stats_daily_key",
        ),
        Index("ix_direct_stats_daily_account_date", "account_id", "stat_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("ad_accounts.id", ondelete="CASCADE"), nullable=False)
    level: Mapped[str] = mapped_column(String(16), default="campaign", server_default="campaign")
    campaign_ext: Mapped[str] = mapped_column(String(64), default="", server_default="")
    campaign_name: Mapped[str] = mapped_column(String(500), default="", server_default="")
    group_ext: Mapped[str] = mapped_column(String(64), default="", server_default="")
    group_name: Mapped[str] = mapped_column(String(500), default="", server_default="")
    ad_ext: Mapped[str] = mapped_column(String(64), default="", server_default="")
    ad_name: Mapped[str] = mapped_column(String(500), default="", server_default="")
    stat_date: Mapped[date] = mapped_column(Date, nullable=False)
    impressions: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    clicks: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    cost: Mapped[float] = mapped_column(Float, default=0.0, server_default="0")


class DirectGoalStat(DimsMixin, Base):
    __tablename__ = "direct_goal_stats"
    __table_args__ = (
        UniqueConstraint(
            "account_id",
            "campaign_ext",
            "stat_date",
            "goal_key",
            "attribution_model",
            *DIM_COLUMNS,
            name="uq_direct_goal_stats_key",
        ),
        Index("ix_direct_goal_stats_account_date", "account_id", "stat_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("ad_accounts.id", ondelete="CASCADE"), nullable=False)
    campaign_ext: Mapped[str] = mapped_column(String(64), default="", server_default="")
    campaign_name: Mapped[str] = mapped_column(String(500), default="", server_default="")
    stat_date: Mapped[date] = mapped_column(Date, nullable=False)
    goal_key: Mapped[str] = mapped_column(String(64), nullable=False)
    goal_name: Mapped[str] = mapped_column(String(255), default="", server_default="")
    attribution_model: Mapped[str] = mapped_column(String(64), default="last", server_default="last")
    conversions: Mapped[float] = mapped_column(Float, default=0.0, server_default="0")
    conversion_rate: Mapped[float | None] = mapped_column(Float, nullable=True)
    cost_per_conversion: Mapped[float | None] = mapped_column(Float, nullable=True)
    revenue: Mapped[float] = mapped_column(Float, default=0.0, server_default="0")
    roi: Mapped[float | None] = mapped_column(Float, nullable=True)


# ---------------------------------------------------------------------------
# Raw data: Metrica
# ---------------------------------------------------------------------------


class MetricaGoal(Base):
    __tablename__ = "metrica_goals"
    __table_args__ = (UniqueConstraint("counter_id", "external_id", name="uq_metrica_goals_counter_external"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    counter_id: Mapped[int] = mapped_column(ForeignKey("metrica_counters.id", ondelete="CASCADE"), nullable=False)
    account_id: Mapped[int | None] = mapped_column(ForeignKey("ad_accounts.id", ondelete="SET NULL"), nullable=True)
    external_id: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(255), default="", server_default="")
    is_target: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    is_revenue: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    status: Mapped[str] = mapped_column(String(24), default="active", server_default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=naive_utcnow, nullable=False)


class MetricaStatDaily(DimsMixin, Base):
    __tablename__ = "metrica_stats_daily"
    __table_args__ = (
        UniqueConstraint(
            "counter_id",
            "campaign_ext",
            "stat_date",
            *DIM_COLUMNS,
            name="uq_metrica_stats_daily_key",
        ),
        Index("ix_metrica_stats_daily_account_date", "account_id", "stat_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    counter_id: Mapped[int] = mapped_column(ForeignKey("metrica_counters.id", ondelete="CASCADE"), nullable=False)
    account_id: Mapped[int | None] = mapped_column(ForeignKey("ad_accounts.id", ondelete="SET NULL"), nullable=True)
    campaign_ext: Mapped[str] = mapped_column(String(64), default="", server_default="")
    campaign_name: Mapped[str] = mapped_column(String(500), default="", server_default="")
    stat_date: Mapped[date] = mapped_column(Date, nullable=False)
    visits: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    visitors: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    pageviews: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    bounce_rate: Mapped[float] = mapped_column(Float, default=0.0, server_default="0")
    avg_visit_duration: Mapped[float] = mapped_column(Float, default=0.0, server_default="0")


class MetricaGoalStat(DimsMixin, Base):
    __tablename__ = "metrica_goal_stats"
    __table_args__ = (
        UniqueConstraint(
            "counter_id",
            "campaign_ext",
            "stat_date",
            "attribution_model",
            "goal_key",
            *DIM_COLUMNS,
            name="uq_metrica_goal_stats_key",
        ),
        Index("ix_metrica_goal_stats_account_date", "account_id", "stat_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    counter_id: Mapped[int] = mapped_column(ForeignKey("metrica_counters.id", ondelete="CASCADE"), nullable=False)
    account_id: Mapped[int | None] = mapped_column(ForeignKey("ad_accounts.id", ondelete="SET NULL"), nullable=True)
    campaign_ext: Mapped[str] = mapped_column(String(64), default="", server_default="")
    campaign_name: Mapped[str] = mapped_column(String(500), default="", server_default="")
    stat_date: Mapped[date] = mapped_column(Date, nullable=False)
    attribution_model: Mapped[str] = mapped_column(String(64), nullable=False)
    goal_key: Mapped[str] = mapped_column(String(64), nullable=False)
    goal_name: Mapped[str] = mapped_column(String(255), default="", server_default="")
    goal_visits: Mapped[float] = mapped_column(Float, default=0.0, server_default="0")
    goal_visitors: Mapped[float] = mapped_column(Float, default=0.0, server_default="0")
    revenue: Mapped[float] = mapped_column(Float, default=0.0, server_default="0")


# ---------------------------------------------------------------------------
# Marts
# ---------------------------------------------------------------------------


class MartCampaignDaily(Base):
    __tablename__ = "mart_campaign_daily"
    __table_args__ = (
        UniqueConstraint(
            "account_id", "stat_date", "campaign_ext", "attribution_model", name="uq_mart_campaign_daily_key"
        ),
        Index("ix_mart_campaign_daily_q", "account_id", "stat_date", "attribution_model"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("ad_accounts.id", ondelete="CASCADE"), nullable=False)
    stat_date: Mapped[date] = mapped_column(Date, nullable=False)
    campaign_ext: Mapped[str] = mapped_column(String(64), default="", server_default="")
    campaign_name: Mapped[str] = mapped_column(String(500), default="", server_default="")
    attribution_model: Mapped[str] = mapped_column(String(64), default="last", server_default="last")
    impressions: Mapped[float] = mapped_column(Float, default=0.0, server_default="0")
    clicks: Mapped[float] = mapped_column(Float, default=0.0, server_default="0")
    cost: Mapped[float] = mapped_column(Float, default=0.0, server_default="0")
    visits: Mapped[float] = mapped_column(Float, default=0.0, server_default="0")
    visitors: Mapped[float] = mapped_column(Float, default=0.0, server_default="0")
    pageviews: Mapped[float] = mapped_column(Float, default=0.0, server_default="0")
    bounce_rate: Mapped[float] = mapped_column(Float, default=0.0, server_default="0")
    avg_visit_duration: Mapped[float] = mapped_column(Float, default=0.0, server_default="0")
    goal_visits: Mapped[float] = mapped_column(Float, default=0.0, server_default="0")
    goal_visitors: Mapped[float] = mapped_column(Float, default=0.0, server_default="0")
    revenue: Mapped[float] = mapped_column(Float, default=0.0, server_default="0")


class MartSliceDaily(DimsMixin, Base):
    __tablename__ = "mart_slice_daily"
    __table_args__ = (
        UniqueConstraint(
            "account_id", "stat_date", "campaign_ext", "attribution_model", *DIM_COLUMNS, name="uq_mart_slice_daily_key"
        ),
        Index("ix_mart_slice_daily_q", "account_id", "stat_date", "attribution_model"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("ad_accounts.id", ondelete="CASCADE"), nullable=False)
    stat_date: Mapped[date] = mapped_column(Date, nullable=False)
    campaign_ext: Mapped[str] = mapped_column(String(64), default="", server_default="")
    attribution_model: Mapped[str] = mapped_column(String(64), default="last", server_default="last")
    direct_impressions: Mapped[float] = mapped_column(Float, default=0.0, server_default="0")
    direct_clicks: Mapped[float] = mapped_column(Float, default=0.0, server_default="0")
    direct_cost: Mapped[float] = mapped_column(Float, default=0.0, server_default="0")
    visits: Mapped[float] = mapped_column(Float, default=0.0, server_default="0")
    visitors: Mapped[float] = mapped_column(Float, default=0.0, server_default="0")
    pageviews: Mapped[float] = mapped_column(Float, default=0.0, server_default="0")
    bounce_rate: Mapped[float] = mapped_column(Float, default=0.0, server_default="0")
    avg_visit_duration: Mapped[float] = mapped_column(Float, default=0.0, server_default="0")
    goal_visits: Mapped[float] = mapped_column(Float, default=0.0, server_default="0")
    goal_visitors: Mapped[float] = mapped_column(Float, default=0.0, server_default="0")
    revenue: Mapped[float] = mapped_column(Float, default=0.0, server_default="0")
    direct_conversions: Mapped[float] = mapped_column(Float, default=0.0, server_default="0")
    direct_revenue: Mapped[float] = mapped_column(Float, default=0.0, server_default="0")


# ---------------------------------------------------------------------------
# Synchronization
# ---------------------------------------------------------------------------


class SyncRun(Base):
    __tablename__ = "sync_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_id: Mapped[int | None] = mapped_column(ForeignKey("ad_accounts.id", ondelete="SET NULL"), nullable=True)
    job_type: Mapped[str] = mapped_column(String(24), nullable=False)  # initial | daily | manual | full_reload
    status: Mapped[str] = mapped_column(String(16), default="queued", server_default="queued", nullable=False)
    progress: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    stage: Mapped[str] = mapped_column(String(255), default="", server_default="")
    period_start: Mapped[date | None] = mapped_column(Date, nullable=True)
    period_end: Mapped[date | None] = mapped_column(Date, nullable=True)
    lock_key: Mapped[str | None] = mapped_column(String(32), unique=True, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=naive_utcnow, nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    details: Mapped[dict | None] = mapped_column(JSON, nullable=True)


# ---------------------------------------------------------------------------
# Insights, weekly summaries
# ---------------------------------------------------------------------------


class Insight(Base):
    __tablename__ = "insights"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("ad_accounts.id", ondelete="CASCADE"), nullable=False)
    rule_code: Mapped[str] = mapped_column(String(64), nullable=False)
    severity: Mapped[str] = mapped_column(String(16), nullable=False)  # critical | warning | positive
    entity_type: Mapped[str] = mapped_column(String(16), nullable=False)  # account | campaign
    entity_name: Mapped[str] = mapped_column(String(500), default="", server_default="")
    entity_ref: Mapped[str] = mapped_column(String(64), default="", server_default="")
    period_start: Mapped[date] = mapped_column(Date, nullable=False)
    period_end: Mapped[date] = mapped_column(Date, nullable=False)
    base_key: Mapped[str] = mapped_column(String(32), default="previous_week", server_default="previous_week")
    base_start: Mapped[date | None] = mapped_column(Date, nullable=True)
    base_end: Mapped[date | None] = mapped_column(Date, nullable=True)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    explanation: Mapped[str] = mapped_column(Text, default="", server_default="")
    metrics: Mapped[list] = mapped_column(JSON, default=list)
    recommendation: Mapped[str] = mapped_column(Text, default="", server_default="")
    dedup_key: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    times_seen: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    first_detected_at: Mapped[datetime] = mapped_column(DateTime, default=naive_utcnow, nullable=False)
    last_detected_at: Mapped[datetime] = mapped_column(DateTime, default=naive_utcnow, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=naive_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=naive_utcnow, onupdate=naive_utcnow, nullable=False)


class InsightHistory(Base):
    __tablename__ = "insight_history"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    insight_id: Mapped[int | None] = mapped_column(ForeignKey("insights.id", ondelete="SET NULL"), nullable=True)
    dedup_key: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    generated_at: Mapped[datetime] = mapped_column(DateTime, default=naive_utcnow, nullable=False)


class WeeklySummary(Base):
    __tablename__ = "weekly_summaries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    summary_key: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    account_id: Mapped[int] = mapped_column(ForeignKey("ad_accounts.id", ondelete="CASCADE"), nullable=False)
    attribution_model: Mapped[str] = mapped_column(String(64), default="last", server_default="last")
    week_start: Mapped[date] = mapped_column(Date, nullable=False)
    week_end: Mapped[date] = mapped_column(Date, nullable=False)
    base1_start: Mapped[date] = mapped_column(Date, nullable=False)
    base1_end: Mapped[date] = mapped_column(Date, nullable=False)
    base2_month: Mapped[str] = mapped_column(String(7), nullable=False)
    base2_days: Mapped[int] = mapped_column(Integer, default=7, server_default="7")
    meta: Mapped[dict] = mapped_column(JSON, default=dict)
    attention: Mapped[list] = mapped_column(JSON, default=list)
    paragraphs: Mapped[list] = mapped_column(JSON, default=list)
    campaigns: Mapped[list] = mapped_column(JSON, default=list)
    deviations: Mapped[list] = mapped_column(JSON, default=list)
    text: Mapped[str] = mapped_column(Text, default="", server_default="")
    generated_at: Mapped[datetime] = mapped_column(DateTime, default=naive_utcnow, nullable=False)
    is_current: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())


# ---------------------------------------------------------------------------
# API tokens
# ---------------------------------------------------------------------------


class ApiToken(Base):
    __tablename__ = "api_tokens"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    token_prefix: Mapped[str] = mapped_column(String(24), default="", server_default="")
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=naive_utcnow, nullable=False)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    request_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


class ApiTokenUsage(Base):
    __tablename__ = "api_token_usage"
    __table_args__ = (Index("ix_api_token_usage_token_time", "token_id", "created_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    token_id: Mapped[int] = mapped_column(ForeignKey("api_tokens.id", ondelete="CASCADE"), nullable=False)
    method: Mapped[str] = mapped_column(String(8), default="GET")
    path: Mapped[str] = mapped_column(String(255), default="")
    status_code: Mapped[int] = mapped_column(Integer, default=200)
    ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=naive_utcnow, nullable=False)


# ---------------------------------------------------------------------------
# Visit chains & associated conversions
# ---------------------------------------------------------------------------


class VisitChain(Base):
    __tablename__ = "visit_chains"
    __table_args__ = (
        UniqueConstraint("counter_id", "visit_id", "version", name="uq_visit_chains_counter_visit_version"),
        Index("ix_visit_chains_visitor", "counter_id", "visitor_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    counter_id: Mapped[int] = mapped_column(ForeignKey("metrica_counters.id", ondelete="CASCADE"), nullable=False)
    visitor_id: Mapped[str] = mapped_column(String(128), nullable=False)
    visit_id: Mapped[str] = mapped_column(String(64), nullable=False)
    visit_time: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    source_name: Mapped[str] = mapped_column(String(128), default="", server_default="")
    source_engine: Mapped[str] = mapped_column(String(32), default="", server_default="")
    campaign_ext: Mapped[str] = mapped_column(String(64), default="", server_default="")
    utm_source: Mapped[str] = mapped_column(String(128), default="", server_default="")
    utm_campaign: Mapped[str] = mapped_column(String(255), default="", server_default="")
    goals: Mapped[list] = mapped_column(JSON, default=list)
    is_direct_visit: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    sign: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    loaded_at: Mapped[datetime] = mapped_column(DateTime, default=naive_utcnow, nullable=False)


class AssociatedConversionDaily(Base):
    __tablename__ = "associated_conversions_daily"
    __table_args__ = (
        UniqueConstraint(
            "account_id", "stat_date", "campaign_ext", "last_source", "goal_key", name="uq_assoc_conv_daily_key"
        ),
        Index("ix_assoc_conv_daily_q", "account_id", "stat_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("ad_accounts.id", ondelete="CASCADE"), nullable=False)
    stat_date: Mapped[date] = mapped_column(Date, nullable=False)
    campaign_ext: Mapped[str] = mapped_column(String(64), default="", server_default="")
    campaign_name: Mapped[str] = mapped_column(String(500), default="", server_default="")
    last_source: Mapped[str] = mapped_column(String(128), default="", server_default="")
    goal_key: Mapped[str] = mapped_column(String(64), default="__all__", server_default="__all__")
    associated_conversions: Mapped[float] = mapped_column(Float, default=0.0, server_default="0")
    associated_visitors: Mapped[float] = mapped_column(Float, default=0.0, server_default="0")
