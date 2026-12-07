from __future__ import annotations

import math
from collections.abc import Callable, Iterator
from typing import Any, cast

import pytest

from appium_connect_agent.automation import (
    AutomationPlatform,
    CommandError,
    InvalidRequestError,
    Session,
)
from tests.automation._action_protocol import (
    ActionProtocolService,
    ResponsePlan,
    assert_error,
    connected,
    elements,
    mac_session_for,
    session_for,
    stale_error,
)
from tests.automation.test_ios_actions import IosActionProtocolService, ios_session_for
from tests.automation.test_macos_actions import MacActionService

_LOOKUP = {
    "android": "mobile: deviceInfo",
    "ios": "mobile: deviceScreenInfo",
    "macos": "macos: listDisplays",
}
_ACTIONS = {
    "android": (
        "mobile: clickGesture",
        "mobile: doubleClickGesture",
        "mobile: longClickGesture",
    ),
    "ios": ("mobile: tap", "mobile: doubleTap", "mobile: touchAndHold"),
    "macos": ("macos: click", "macos: doubleClick", "macos: press"),
}


@pytest.fixture
def platform() -> AutomationPlatform:
    return "android"


@pytest.fixture
def wire(
    platform: AutomationPlatform, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[ActionProtocolService, Session]]:
    service = (
        MacActionService()
        if platform == "macos"
        else IosActionProtocolService()
        if platform == "ios"
        else ActionProtocolService()
    )
    with service, connected(service) as connection:
        if isinstance(service, MacActionService):
            session = mac_session_for(service, connection)
        elif isinstance(service, IosActionProtocolService):
            session = ios_session_for(service, connection, monkeypatch)
        else:
            session = session_for(service, connection, "anchor-protocol")
        for name in ("source", "destination"):
            service.matches[(None, "id", name)] = [name]
            service.matches[(None, "id", f"com.example:id/{name}")] = [name]
        try:
            yield service, session
        finally:
            if session.session_info().state == "active":
                session.quit()


def scripts(service: ActionProtocolService) -> list[object]:
    return [
        entry.body
        for entry in service.snapshot()
        if entry.path.endswith("/execute/sync")
    ]


def rect(x: int, y: int, width: int, height: int) -> dict[str, int]:
    return {"x": x, "y": y, "width": width, "height": height}


@pytest.mark.parametrize("platform", ["android", "ios", "macos"])
def test_click_family_anchor_wire_and_unmodified_center_paths(
    platform: AutomationPlatform, wire: tuple[ActionProtocolService, Session]
) -> None:
    service, session = wire
    service.states[("target", "rect")] = rect(11, 20, 7, 9)
    target = session.element("id", "target")
    flags = 4 if platform == "macos" else None
    target.click(x_ratio=0.5, y_ratio=1.0, key_modifier_flags=flags)
    target.double_click(x_ratio=0.5, y_ratio=1.0, key_modifier_flags=flags)
    target.long_click(
        x_ratio=0.5, y_ratio=1.0, key_modifier_flags=flags, duration_ms=625
    )
    point: dict[str, object] = {"x": 14, "y": 28}
    if platform == "ios":
        point = {"elementId": "target", "x": 3, "y": 8}
    if platform == "macos":
        point["keyModifierFlags"] = 4
    duration = 625 if platform == "android" else 0.625
    expected: list[object] = []
    for index, script in enumerate(_ACTIONS[platform]):
        payload = point | ({"duration": duration} if index == 2 else {})
        expected.extend(
            [
                {"script": _LOOKUP[platform], "args": []},
                {"script": script, "args": [payload]},
            ]
        )
    assert scripts(service) == expected

    before = len(service.snapshot())
    service.states[("target", "rect")] = None
    target.click(x_ratio=None, y_ratio=None, key_modifier_flags=flags)
    target.double_click(x_ratio=None, y_ratio=None, key_modifier_flags=flags)
    target.long_click(
        x_ratio=None, y_ratio=None, key_modifier_flags=flags, duration_ms=625
    )
    requests = service.snapshot()[before:]
    center: dict[str, object] = {"elementId": "target"}
    if platform == "macos":
        center["keyModifierFlags"] = 4
    expected_center = [
        {
            "script": script,
            "args": [center | ({"duration": duration} if index == 2 else {})],
        }
        for index, script in enumerate(_ACTIONS[platform])
        if platform != "ios" or index != 0
    ]
    assert [
        r.body for r in requests if r.path.endswith("/execute/sync")
    ] == expected_center
    reads = [r.path.rsplit("/", 1)[-1] for r in requests if r.method == "GET"]
    assert reads == ["displayed", "enabled"] * 3
    assert sum(r.path.endswith("/element/target/click") for r in requests) == (
        platform == "ios"
    )


@pytest.mark.parametrize("platform", ["macos"])
def test_mac_pointer_uses_negative_display_origin_and_preserves_flags(
    wire: tuple[ActionProtocolService, Session],
) -> None:
    service, session = wire
    target = session.element("id", "target")
    service.states[("target", "rect")] = rect(-36, 20, 12, 12)
    topology = {
        "1": {"id": 1, "isMain": True, "rect": rect(0, 0, 100, 100)},
        "2": {"id": 2, "isMain": False, "rect": rect(-100, 0, 80, 100)},
    }
    # The first three points are on the secondary screen; a point in the gap fails.
    display = ResponsePlan(payload={"value": topology})
    service.queue("listDisplays", display, display, display, display)
    target.right_click(x_ratio=0.5, y_ratio=0.5, key_modifier_flags=2)
    target.hover(x_ratio=0.5, y_ratio=0.5, key_modifier_flags=0)
    target.scroll_by(
        delta_x=-2, delta_y=3, x_ratio=0.5, y_ratio=0.5, key_modifier_flags=8
    )
    service.states[("target", "rect")] = rect(-10, 20, 1, 1)
    with pytest.raises(InvalidRequestError) as caught:
        target.hover(x_ratio=0.5, y_ratio=0.5)
    assert_error(caught.value, InvalidRequestError, "invalid_argument", "not_sent")
    assert [
        entry
        for entry in scripts(service)
        if entry != {"script": _LOOKUP["macos"], "args": []}
    ] == [
        {
            "script": "macos: rightClick",
            "args": [{"x": -30, "y": 26, "keyModifierFlags": 2}],
        },
        {
            "script": "macos: hover",
            "args": [{"x": -30, "y": 26, "keyModifierFlags": 0}],
        },
        {
            "script": "macos: scroll",
            "args": [
                {"x": -30, "y": 26, "deltaX": -2, "deltaY": 3, "keyModifierFlags": 8}
            ],
        },
    ]
    before = len(service.snapshot())
    target.scroll_by(delta_x=1, delta_y=2, x_ratio=None, y_ratio=None)
    assert [r.path.rsplit("/", 1)[-1] for r in service.snapshot()[before:]] == [
        "elements",
        "displayed",
        "sync",
    ]
    assert scripts(service)[-1] == {
        "script": "macos: scroll",
        "args": [{"elementId": "target", "deltaX": 1, "deltaY": 2}],
    }


@pytest.mark.parametrize("platform", ["android", "ios", "macos"])
def test_ratio_validation_sends_nothing(
    platform: AutomationPlatform, wire: tuple[ActionProtocolService, Session]
) -> None:
    service, session = wire
    target = session.element("id", "target")
    calls: list[Callable[..., None]] = [
        target.click,
        target.double_click,
        target.long_click,
    ]
    if platform == "macos":
        calls.extend(
            [
                target.right_click,
                target.hover,
                lambda **kw: target.scroll_by(delta_x=1, delta_y=2, **kw),
            ]
        )
    before = service.snapshot()
    values = (True, "0.5", math.nan, math.inf, -math.inf, -0.01, 1.01, 10**400, None)
    for invalid in values:
        for action in calls:
            for x, y in ((invalid, 0.5), (0.5, invalid)):
                with pytest.raises(InvalidRequestError) as caught:
                    action(x_ratio=x, y_ratio=y)
                assert_error(
                    caught.value, InvalidRequestError, "invalid_argument", "not_sent"
                )
        for keyword in ("source_x_ratio", "source_y_ratio"):
            with pytest.raises(InvalidRequestError) as caught_drag:
                target.drag_and_drop(target, **{keyword: cast(Any, invalid)})
            assert_error(
                caught_drag.value, InvalidRequestError, "invalid_argument", "not_sent"
            )
    assert service.snapshot() == before


@pytest.mark.parametrize("platform", ["android", "ios", "macos"])
def test_invalid_rect_rejects_before_display_read(
    wire: tuple[ActionProtocolService, Session],
) -> None:
    service, session = wire
    target = session.element("id", "target")
    for invalid in (
        None,
        {},
        rect(0, 0, 0, 1),
        rect(0, 0, 1, -1),
        rect(0, 0, True, 1),
        rect(10**400, 0, 1, 1),
        {"x": math.inf, "y": 0, "width": 1, "height": 2},
    ):
        service.states[("target", "rect")] = invalid
        with pytest.raises(InvalidRequestError) as caught:
            target.click(x_ratio=0.5, y_ratio=0.5)
        assert_error(caught.value, InvalidRequestError, "invalid_argument", "not_sent")
    assert scripts(service) == []


@pytest.mark.parametrize("platform", ["android", "ios"])
def test_mobile_screen_range_and_one_pixel_clamp(
    platform: AutomationPlatform, wire: tuple[ActionProtocolService, Session]
) -> None:
    service, session = wire
    width, height = (1080, 1920) if platform == "android" else (390, 844)
    target = session.element("id", "target")
    for x, y in ((-1, 1), (1, -1), (width, 1), (1, height)):
        service.states[("target", "rect")] = rect(x, y, 1, 1)
        with pytest.raises(InvalidRequestError) as caught:
            target.click(x_ratio=0.5, y_ratio=0.5)
        assert_error(caught.value, InvalidRequestError, "invalid_argument", "not_sent")
    assert scripts(service) == [{"script": _LOOKUP[platform], "args": []}] * 4
    service.states[("target", "rect")] = rect(width - 1, height - 1, 1, 1)
    point = (
        {"x": width - 1, "y": height - 1}
        if platform == "android"
        else {"x": 0, "y": 0, "elementId": "target"}
    )
    for ratio in (0.0, 0.5, 1.0):
        target.click(x_ratio=ratio, y_ratio=ratio)
        assert scripts(service)[-1] == {
            "script": _ACTIONS[platform][0],
            "args": [point],
        }


@pytest.mark.parametrize("platform", ["android", "ios", "macos"])
def test_drag_maps_both_ratios_and_dispatches_once(
    platform: AutomationPlatform, wire: tuple[ActionProtocolService, Session]
) -> None:
    service, session = wire
    source = session.element("id", "source")
    destination = session.element("id", "destination")
    service.states[("source", "rect")] = rect(11, 21, 7, 9)
    service.states[("destination", "rect")] = rect(50, 60, 5, 1)
    source.drag_and_drop(
        destination,
        source_x_ratio=0,
        source_y_ratio=1.0,
        destination_x_ratio=0.5,
        destination_y_ratio=1,
        duration_ms=None if platform == "android" else 625,
        key_modifier_flags=2 if platform == "macos" else None,
    )
    xy: dict[str, object] = {"startX": 11, "startY": 29, "endX": 52, "endY": 60}
    if platform == "ios":
        script = "mobile: dragFromToForDuration"
        xy = {
            "elementId": "source",
            "fromX": 0,
            "fromY": 8,
            "toX": 41,
            "toY": 39,
            "duration": 0.625,
        }
    elif platform == "macos":
        script = "macos: clickAndDrag"
        xy.update(duration=0.625, keyModifierFlags=2)
    else:
        script = "mobile: dragGesture"
    assert scripts(service) == [
        {"script": _LOOKUP[platform], "args": []},
        {"script": script, "args": [xy]},
    ]


@pytest.mark.parametrize("platform", ["ios"])
def test_ios_unproved_anchor_is_never_dispatched(
    wire: tuple[ActionProtocolService, Session],
) -> None:
    service, session = wire
    target = session.element("id", "target")
    for name in (None, "XCUIElementTypeApplication", "", 4):
        service.states[("target", "name")] = name
        with pytest.raises(CommandError) as caught:
            target.click(x_ratio=0.5, y_ratio=0.5)
        assert_error(caught.value, CommandError, "command_failed", "response_received")
    assert scripts(service) == []


@pytest.mark.parametrize("platform", ["android", "ios", "macos"])
def test_stale_geometry_reresolves_but_stale_final_never_replays(
    platform: AutomationPlatform,
    wire: tuple[ActionProtocolService, Session],
) -> None:
    service, session = wire
    stale = ResponsePlan(status=404, payload=stale_error())
    service.queue("rect", stale)
    service.queue(
        "find",
        ResponsePlan(payload=elements("stale")),
        ResponsePlan(payload=elements("fresh")),
    )
    service.queue("click" if platform == "macos" else "action", stale)
    service.states[("fresh", "rect")] = rect(31, 40, 10, 10)
    with pytest.raises(CommandError) as caught:
        session.element("id", "target").click(x_ratio=0.5, y_ratio=0.5)
    assert_error(caught.value, CommandError, "command_failed", "response_received")
    assert len(service.of_kind("find")) == 2
    point = (
        {"elementId": "fresh", "x": 5, "y": 5}
        if platform == "ios"
        else {"x": 36, "y": 45}
    )
    assert scripts(service) == [
        {"script": _LOOKUP[platform], "args": []},
        {"script": _ACTIONS[platform][0], "args": [point]},
    ]


@pytest.mark.parametrize("platform", ["android", "ios", "macos"])
def test_invalid_display_observation_never_falls_back_to_action(
    platform: AutomationPlatform,
    wire: tuple[ActionProtocolService, Session],
) -> None:
    service, session = wire
    kind, response = {
        "android": ("deviceInfo", {"realDisplaySize": "0x100"}),
        "ios": ("deviceScreenInfo", {"screenSize": {"width": True, "height": 844}}),
        "macos": (
            "listDisplays",
            {"1": {"id": 2, "isMain": True, "rect": rect(0, 0, 100, 100)}},
        ),
    }[platform]
    service.queue(kind, ResponsePlan(payload={"value": response}))
    with pytest.raises(CommandError) as caught:
        session.element("id", "target").click(x_ratio=0.5, y_ratio=0.5)
    assert_error(caught.value, CommandError, "command_failed", "response_received")
    assert session.session_info().state == "active"
    assert scripts(service) == [{"script": _LOOKUP[platform], "args": []}]
