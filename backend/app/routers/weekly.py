from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query

from ..deps import CurrentUser, DbSession
from ..services.analytics import get_account_or_none
from ..services.weekly import get_or_generate_weekly_summary, weekly_summary_to_dict
from ..timeutil import today_msk
from .query_params import model_label, validate_model

router = APIRouter(prefix="/api/weekly-summary", tags=["weekly"])


@router.get("")
def weekly_summary(
    _: CurrentUser,
    db: DbSession,
    account_id: int | None = Query(default=None),
    model: str = Query(default="last"),
) -> dict:
    validate_model(model)
    account = get_account_or_none(db, account_id)
    if account is None:
        raise HTTPException(status_code=404, detail="Нет подключённых аккаунтов.")
    item = get_or_generate_weekly_summary(db, account.id, today=today_msk(), model=model)
    data = weekly_summary_to_dict(item)
    data["account"] = {"id": account.id, "name": account.name}
    data["model_label"] = model_label(model)
    return data
