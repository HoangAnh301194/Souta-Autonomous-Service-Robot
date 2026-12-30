"""Design tokens and base stylesheet for the Souta robot kiosk."""
from __future__ import annotations

from robot_ui.kiosk.pages.system_status.contracts import HealthStatus, PreflightStatus


class KioskTheme:
    """Core design tokens for Souta Kiosk System Status."""

    # Background & surfaces
    COLOR_BG = "#0D1117"
    COLOR_SURFACE = "#161D27"
    COLOR_SURFACE_ELEVATED = "#202A38"
    COLOR_SURFACE_ALT = COLOR_SURFACE_ELEVATED
    COLOR_SURFACE_ACTIVE = "#293649"
    COLOR_CARD_BORDER = "#2C3748"
    COLOR_BORDER_LIGHT = "#3D4C62"

    # Accent & Typography
    COLOR_ACCENT = "#F6BD60"
    COLOR_SECONDARY = "#3B82F6"
    COLOR_TEXT_PRIMARY = "#F1F5F9"
    COLOR_TEXT_SECONDARY = "#A8B4C5"
    COLOR_TEXT_MUTED = "#64748B"

    # Semantic Status Colors
    COLOR_HEALTHY = "#22C55E"
    COLOR_HEALTHY_BG = "#0C2818"
    COLOR_WARNING = "#F59E0B"
    COLOR_WARNING_BG = "#2E1C0A"
    COLOR_CRITICAL = "#EF4444"
    COLOR_CRITICAL_BG = "#300D0F"
    COLOR_UNKNOWN = COLOR_TEXT_SECONDARY
    COLOR_UNKNOWN_BG = COLOR_SURFACE_ELEVATED

    # Typography & Touch Targets
    FONT_FAMILY = '-apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "DejaVu Sans", sans-serif'
    TOUCH_TARGET_MIN = 44
    CARD_RADIUS = "10px"
    BUTTON_RADIUS = "8px"

    @classmethod
    def get_status_color(cls, status: HealthStatus | str) -> str:
        s_val = status.value if isinstance(status, HealthStatus) else str(status).upper()
        if s_val in ("HEALTHY", "READY", "RUNNING", "PASS"):
            return cls.COLOR_HEALTHY
        if s_val in ("WARNING", "CHECKING", "DEGRADED", "RECOVERING", "MISSING"):
            return cls.COLOR_WARNING
        if s_val in ("CRITICAL", "FAIL", "FAILED", "ERROR", "STOPPED"):
            return cls.COLOR_CRITICAL
        return cls.COLOR_UNKNOWN

    @classmethod
    def get_status_bg(cls, status: HealthStatus | str) -> str:
        s_val = status.value if isinstance(status, HealthStatus) else str(status).upper()
        if s_val in ("HEALTHY", "READY", "RUNNING", "PASS"):
            return cls.COLOR_HEALTHY_BG
        if s_val in ("WARNING", "CHECKING", "DEGRADED", "RECOVERING", "MISSING"):
            return cls.COLOR_WARNING_BG
        if s_val in ("CRITICAL", "FAIL", "FAILED", "ERROR", "STOPPED"):
            return cls.COLOR_CRITICAL_BG
        return cls.COLOR_UNKNOWN_BG

    @classmethod
    def get_preflight_color(cls, status: PreflightStatus) -> str:
        if status == PreflightStatus.PASS:
            return cls.COLOR_HEALTHY
        if status == PreflightStatus.FAIL:
            return cls.COLOR_CRITICAL
        if status == PreflightStatus.CHECKING:
            return cls.COLOR_WARNING
        return cls.COLOR_UNKNOWN


KIOSK_BASE_QSS = f"""
QMainWindow, QStackedWidget {{
    background-color: {KioskTheme.COLOR_BG};
}}
QPushButton {{
    background-color: {KioskTheme.COLOR_SURFACE_ELEVATED};
    color: {KioskTheme.COLOR_TEXT_PRIMARY};
    border: 1px solid {KioskTheme.COLOR_CARD_BORDER};
    border-radius: {KioskTheme.BUTTON_RADIUS};
}}
QPushButton:hover {{
    background-color: {KioskTheme.COLOR_SURFACE_ACTIVE};
    border-color: {KioskTheme.COLOR_BORDER_LIGHT};
}}
QPushButton:pressed {{
    background-color: {KioskTheme.COLOR_SURFACE};
    border-color: {KioskTheme.COLOR_ACCENT};
}}
QPushButton:disabled {{
    background-color: {KioskTheme.COLOR_SURFACE};
    color: {KioskTheme.COLOR_TEXT_MUTED};
    border-color: {KioskTheme.COLOR_CARD_BORDER};
}}
QScrollArea, QScrollArea > QWidget > QWidget {{
    background-color: {KioskTheme.COLOR_BG};
    border: none;
}}

QScrollBar:vertical {{
    background: {KioskTheme.COLOR_BG};
    width: 10px;
    margin: 0;
    border-radius: 5px;
}}

QScrollBar::handle:vertical {{
    background: {KioskTheme.COLOR_CARD_BORDER};
    min-height: 28px;
    border-radius: 5px;
}}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0px;
}}

QDialog {{
    background-color: {KioskTheme.COLOR_SURFACE};
    color: {KioskTheme.COLOR_TEXT_PRIMARY};
}}
QDialog QLabel {{
    color: {KioskTheme.COLOR_TEXT_PRIMARY};
}}
QTextEdit, QPlainTextEdit {{
    background-color: {KioskTheme.COLOR_BG};
    color: {KioskTheme.COLOR_TEXT_PRIMARY};
    border: 1px solid {KioskTheme.COLOR_CARD_BORDER};
    selection-background-color: {KioskTheme.COLOR_SECONDARY};
    selection-color: {KioskTheme.COLOR_BG};
}}
"""
