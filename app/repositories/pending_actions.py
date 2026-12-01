"""Durable confirmation proposals bound to a user and conversation."""

from __future__ import annotations

import time

from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import InvalidRequestError
from app.repositories.models import PendingActionRow
from app.schemas.chat import ActionProposal


class PendingActionRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def prune_expired(self) -> None:
        await self._session.execute(
            delete(PendingActionRow).where(PendingActionRow.expires_at_unix <= int(time.time()))
        )

    async def save(self, action: ActionProposal, *, user_id: str, session_id: str) -> None:
        await self.prune_expired()
        self._session.add(
            PendingActionRow(
                action_id=action.action_id,
                user_id=user_id,
                session_id=session_id,
                action=action.model_dump(mode="json"),
                expires_at_unix=int(time.time()) + 15 * 60,
            )
        )
        await self._session.flush()

    async def resolve(
        self, action_id: str, *, user_id: str, session_id: str
    ) -> ActionProposal:
        row = await self._session.get(PendingActionRow, action_id)
        if (
            row is None
            or row.user_id != user_id
            or row.session_id != session_id
            or row.expires_at_unix <= time.time()
        ):
            raise InvalidRequestError("待确认操作不存在或已过期，请重新发起。")
        return ActionProposal.model_validate(row.action)
