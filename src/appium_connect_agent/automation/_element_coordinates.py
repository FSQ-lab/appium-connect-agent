"""Element-relative geometry and visible pointer-space checks."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, TypeAlias, cast

from appium.webdriver.webdriver import WebDriver
from selenium.webdriver.remote.webelement import WebElement

from ._models import InvalidRequestError
from ._system_actions import (
    _parse_display_size,
    _parse_ios_display_size,
    _validate_macos_displays_map,
)

if TYPE_CHECKING:
    from ._models import AutomationPlatform
    from ._session import _SessionOperationGateway

_Ratios: TypeAlias = tuple[float, float]
_Point: TypeAlias = tuple[int, int]
_Rect: TypeAlias = tuple[int, int, int, int]


def _validate_ratio(value: object, operation_id: str) -> float:
    if type(value) not in (int, float) or not 0 <= cast(float, value) <= 1:
        raise InvalidRequestError("invalid_argument", operation_id, "not_sent")
    return cast(float, value)


def _validate_optional_ratios(
    x_ratio: object, y_ratio: object, operation_id: str
) -> _Ratios | None:
    if x_ratio is None and y_ratio is None:
        return None
    return _validate_ratio(x_ratio, operation_id), _validate_ratio(
        y_ratio, operation_id
    )


def _invalid_geometry(gateway: _SessionOperationGateway) -> InvalidRequestError:
    return InvalidRequestError(
        "invalid_argument",
        gateway.operation_id,
        "not_sent",
        completed_steps=gateway.completed_steps,
    )


def _rect_parts(raw: Mapping[object, object]) -> _Rect | None:
    parts = tuple(raw.get(key) for key in ("x", "y", "width", "height"))
    if not all(type(part) is int for part in parts):
        return None
    rect = cast(_Rect, parts)
    return rect if rect[2] > 0 and rect[3] > 0 else None


def _read_pointer_rect(
    element: WebElement, gateway: _SessionOperationGateway, condition_deadline: float
) -> _Rect:
    raw = gateway.wait_request(lambda: element.rect, condition_deadline)
    rect = _rect_parts(raw) if isinstance(raw, Mapping) else None
    if rect is None:
        raise _invalid_geometry(gateway)
    return rect


def _relative_point(
    rect: _Rect, ratios: _Ratios, gateway: _SessionOperationGateway
) -> _Point:
    left, top, width, height = rect
    try:
        return (
            max(left, min(left + width - 1, round(left + width * ratios[0]))),
            max(top, min(top + height - 1, round(top + height * ratios[1]))),
        )
    except (OverflowError, ValueError):
        raise _invalid_geometry(gateway) from None


def _read_relative_point(
    element: WebElement,
    ratios: _Ratios,
    gateway: _SessionOperationGateway,
    condition_deadline: float,
) -> _Point:
    return _relative_point(
        _read_pointer_rect(element, gateway, condition_deadline), ratios, gateway
    )


def _ensure_points_visible(
    driver: WebDriver,
    platform: AutomationPlatform,
    points: tuple[_Point, ...],
    gateway: _SessionOperationGateway,
    condition_deadline: float,
) -> None:
    if platform == "macos":
        script = "macos: listDisplays"
    elif platform == "ios":
        script = "mobile: deviceScreenInfo"
    else:
        script = "mobile: deviceInfo"

    def read_rects() -> tuple[_Rect, ...]:
        raw: object = driver.execute_script(script)
        if platform == "macos":
            rects = []
            for display in _validate_macos_displays_map(raw).values():
                assert isinstance(display, Mapping)
                raw_rect = display["rect"]
                assert isinstance(raw_rect, Mapping)
                rect = _rect_parts(raw_rect)
                assert rect is not None
                rects.append(rect)
            return tuple(rects)
        size = (
            _parse_ios_display_size(raw)
            if platform == "ios"
            else _parse_display_size(raw)
        )
        return ((0, 0, size.width, size.height),)

    rects = gateway.wait_request(read_rects, condition_deadline, pre_action=False)
    if not all(
        any(
            left <= x < left + width and top <= y < top + height
            for left, top, width, height in rects
        )
        for x, y in points
    ):
        raise _invalid_geometry(gateway)
