"""轻量级进程内领域事件总线与统一领域异常基类（OCP 横切解耦）。"""

from __future__ import annotations

import logging
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Callable, TypeVar

from fastapi import HTTPException

logger = logging.getLogger(__name__)

TEvent = TypeVar("TEvent", bound="DomainEvent")


class DomainError(RuntimeError):
    """统一业务领域异常，供各服务层抛出并由路由层一致映射为 HTTP 响应。"""

    def __init__(self, status_code: int, code: str, message: str):
        super().__init__(message)
        self.status_code = int(status_code)
        self.code = str(code)
        self.message = str(message)

    def to_http_exception(self) -> HTTPException:
        return HTTPException(
            status_code=self.status_code,
            detail={"code": self.code, "message": self.message},
        )


@dataclass(frozen=True)
class DomainEvent:
    """领域事件基类。"""


@dataclass(frozen=True)
class AppCatalogMutatedEvent(DomainEvent):
    action: str
    app_id: int
    app_name: str
    actor_id: int
    actor_username: str
    detail: dict[str, Any] = field(default_factory=dict)
    ip_address: str = ""
    cleanup_queue_app_id: int | None = None


@dataclass(frozen=True)
class UserAclMutatedEvent(DomainEvent):
    user_id: int
    username: str
    app_ids: tuple[int, ...]
    actor_id: int
    actor_username: str
    ip_address: str = ""


@dataclass(frozen=True)
class AppAclMutatedEvent(DomainEvent):
    app_id: int
    app_name: str
    user_ids: tuple[int, ...]
    actor_id: int
    actor_username: str
    ip_address: str = ""


@dataclass(frozen=True)
class UserSecurityMutatedEvent(DomainEvent):
    user_id: int
    username: str
    action: str
    actor_id: int
    actor_username: str
    disabled: bool = False
    invalidate_guac_session: bool = True
    ip_address: str = ""


@dataclass(frozen=True)
class PolicyCatalogMutatedEvent(DomainEvent):
    policy_type: str
    policy_id: int
    policy_key: str
    action: str
    actor_id: int
    actor_username: str
    detail: dict[str, Any] = field(default_factory=dict)
    ip_address: str = ""


@dataclass(frozen=True)
class BookingMutatedEvent(DomainEvent):
    booking_id: int
    user_id: int
    app_name: str
    action: str
    start_at: str = ""
    end_at: str = ""


EventHandler = Callable[[DomainEvent], None]


class DomainEventBus:
    """同步进程内领域事件总线：新增横切副作用仅需注册订阅者，无需改写业务路由。"""

    def __init__(self) -> None:
        self._subscribers: dict[type[DomainEvent], list[EventHandler]] = defaultdict(list)

    def subscribe(self, event_type: type[TEvent], handler: Callable[[TEvent], None]) -> Callable[[], None]:
        handlers = self._subscribers[event_type]
        if handler not in handlers:
            handlers.append(handler)  # type: ignore[arg-type]

        def _unsubscribe() -> None:
            if handler in handlers:
                handlers.remove(handler)  # type: ignore[arg-type]

        return _unsubscribe

    def publish(self, event: DomainEvent) -> int:
        invoked = 0
        for cls in type(event).__mro__:
            if not issubclass(cls, DomainEvent):
                continue
            for handler in list(self._subscribers.get(cls, ())):
                handler(event)
                invoked += 1
        return invoked

    def clear(self) -> None:
        self._subscribers.clear()


domain_event_bus = DomainEventBus()
