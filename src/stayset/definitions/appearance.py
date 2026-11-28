"""Appearance and input settings."""

from __future__ import annotations

from stayset.backends.registry import Hive, RegistryData, RegKind
from stayset.kinds.registry import RegistryBundleSetting, RegistryGroup
from stayset.models import Category, Restart
from stayset.values import BoolSpec, ChoiceSpec

PERSONALIZE = RegistryGroup(
    Category.APPEARANCE,
    Hive.HKCU,
    "Software\\Microsoft\\Windows\\CurrentVersion\\Themes\\Personalize",
    app="Windows",
)
MOUSE = RegistryGroup(
    Category.INPUT, Hive.HKCU, "Control Panel\\Mouse", restart=Restart.SIGN_OUT
)
ACCESSIBILITY = RegistryGroup(
    Category.INPUT,
    Hive.HKCU,
    "Control Panel\\Accessibility",
    restart=Restart.SIGN_OUT,
)


class Dword:
    """Shorthand for registry data."""

    @staticmethod
    def of(value: int) -> RegistryData:
        """A ``REG_DWORD``."""
        return RegistryData(RegKind.DWORD, value)

    @staticmethod
    def text(value: str) -> RegistryData:
        """A ``REG_SZ``."""
        return RegistryData(RegKind.SZ, value)


SETTINGS = (
    RegistryBundleSetting(
        PERSONALIZE.info(
            "appearance.theme",
            "Colour mode",
            "Dark or light mode for both Windows and apps.",
            {"recommended": "dark"},
        ),
        ChoiceSpec(("dark", "light")),
        {
            "dark": {
                PERSONALIZE.ref("AppsUseLightTheme"): Dword.of(0),
                PERSONALIZE.ref("SystemUsesLightTheme"): Dword.of(0),
            },
            "light": {
                PERSONALIZE.ref("AppsUseLightTheme"): Dword.of(1),
                PERSONALIZE.ref("SystemUsesLightTheme"): Dword.of(1),
            },
        },
        absent="light",
    ),
    PERSONALIZE.boolean(
        "appearance.transparency",
        "EnableTransparency",
        "Transparency effects",
        "Translucent taskbar, Start, and window backgrounds.",
        absent=True,
    ),
    RegistryBundleSetting(
        MOUSE.info(
            "input.mouse_acceleration",
            "Mouse acceleration",
            "'Enhance pointer precision': pointer speed depends on hand speed.",
            {
                "recommended": False,
                "details": "Gamers and designers usually prefer it off.",
            },
        ),
        BoolSpec(),
        {
            True: {
                MOUSE.ref("MouseSpeed"): Dword.text("1"),
                MOUSE.ref("MouseThreshold1"): Dword.text("6"),
                MOUSE.ref("MouseThreshold2"): Dword.text("10"),
            },
            False: {
                MOUSE.ref("MouseSpeed"): Dword.text("0"),
                MOUSE.ref("MouseThreshold1"): Dword.text("0"),
                MOUSE.ref("MouseThreshold2"): Dword.text("0"),
            },
        },
        absent=True,
    ),
    ACCESSIBILITY.boolean(
        "input.sticky_keys_shortcut",
        "Flags",
        "Sticky Keys shortcut",
        "Pressing Shift five times turns on Sticky Keys.",
        on="510",
        off="506",
        subkey="StickyKeys",
        absent=True,
        recommended=False,
    ),
)
