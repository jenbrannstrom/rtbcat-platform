"""Campaign manager preferences never mutate pretargeting."""
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from api.routers.analytics import rtb_bidstream as router


@pytest.mark.parametrize("event, cost, volume", [
    ("invalid", 1, 1), ("purchase", 0, 1), ("purchase", 1, 0), ("purchase", float("inf"), 1),
])
def test_campaign_targets_must_be_valid(event, cost, volume):
    with pytest.raises(ValidationError):
        router.CampaignDeliveryGoal(event_type=event, target_cpa=cost, min_daily_conversions=volume)


@pytest.mark.asyncio
async def test_goal_requires_seat_admin_and_membership(monkeypatch):
    user = SimpleNamespace(id="manager")
    access = AsyncMock(side_effect=HTTPException(403))
    write = AsyncMock(return_value=0)
    monkeypatch.setattr(router, "require_buyer_access_level", access)
    monkeypatch.setattr(router, "pg_execute", write)
    goal = router.CampaignDeliveryGoal(event_type="install", target_cpa=2.5, min_daily_conversions=50)
    with pytest.raises(HTTPException) as error:
        await router.save_campaign_delivery_goal("c", "b", goal, user)
    assert error.value.status_code == 403
    access.assert_awaited_once_with("b", "admin", user)
    write.assert_not_awaited()
    access.side_effect = None
    with pytest.raises(HTTPException) as error:
        await router.save_campaign_delivery_goal("c", "b", goal, user)
    assert error.value.status_code == 404
    sql, params = write.await_args.args
    assert "WHERE cc.campaign_id = %s AND c.buyer_id = %s" in sql
    assert params[-2:] == ("c", "b")
    write.return_value = 1
    assert await router.save_campaign_delivery_goal("c", "b", goal, user) == goal.model_dump()
