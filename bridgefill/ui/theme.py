"""介面外觀：融合 UI UX Pro Max 語意色票與 Impeccable 對比／層級檢核規範的日間／夜間雙主題引擎。

特點：
- 明確鎖定 Qt Fusion 樣式與完整 QPalette（Active／Inactive／Disabled），徹底根治 Windows 10/11 系統深色模式造成的文字轉黑或對比錯亂。
- 支援即時「日間模式 (light)／夜間模式 (dark)」切換，無須重開程式即可生效。
- 支援 FlowLayout 自動換行響應式工具列（1080p 零切字）、三級按鈕視覺階層、表格狀態底色雙模式自動適配與浮動提示氣泡（Toast）。
"""
import re

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, QSize, QTimer, Qt
from PySide6.QtGui import QAbstractTextDocumentLayout, QColor, QPalette, QTextDocument
from PySide6.QtWidgets import QApplication, QDialog, QLabel, QLayout, QStyle, QStyledItemDelegate, QStyleOptionViewItem, QWidget

FONT = '"Microsoft JhengHei UI", "Microsoft JhengHei", "Noto Sans CJK TC", sans-serif'
ACCENT = '#0067c0'
SEND_BG = '#107c10'
DANGER_FG = '#c42b1c'

THEMES = {
    'light': {
        'mode': 'light',
        'bg': '#f3f5f8',
        'surface': '#ffffff',
        'surface_alt': '#fafbfd',
        'surface_subtle': '#f5f8fc',
        'surface_hover': '#f0f6ff',
        'surface_pressed': '#e2eeff',
        'border': '#d5dce6',
        'border_strong': '#b8c4d4',
        'gridline': '#eceff4',
        'text': '#1b1f24',
        'text_muted': '#57606a',
        'text_disabled': '#6b7280',
        'accent': '#0067c0',
        'accent_hover': '#1474c9',
        'accent_pressed': '#00549e',
        'accent_soft': '#e5efff',
        'accent_fg': '#00549e',
        'accent_disabled': '#9fc3e6',
        'send': '#107c10',
        'send_border': '#0c620c',
        'send_hover': '#148a14',
        'send_pressed': '#0c620c',
        'send_disabled': '#a3cfa3',
        'danger': '#c42b1c',
        'danger_bg': '#fff5f5',
        'danger_hover': '#fde7e7',
        'danger_pressed': '#f8d2d2',
        'danger_disabled': '#c9a0a0',
        'rule_bg': '#eef5ff',
        'rule_fg': '#00549e',
        'rule_border': '#5b9bd5',
        'rule_hover': '#dcecff',
        'sel_bg': '#cce4f7',
        'sel_fg': '#0f172a',
        'header_bg': '#f3f6fa',
        'header_fg': '#1f2937',
        'group_title': '#1f4e78',
        'tab_fg': '#4b5563',
        'welcome_bg': '#f8fbff',
        'welcome_bd': '#cfe0f5',
        'next_bg': '#e7f6ea',
        'next_bd': '#2e7d32',
        'warn_bg': '#fff8e6',
        'warn_bd': '#e69500',
        'anchor_bg': '#eef5ff',
        'anchor_bd': '#5b9bd5',
        'basic_bg': '#f7f9fc',
        'choice_bg': '#fff8ed',
        'choice_bd': '#e69500',
        'export_bg': '#f8fbff',
        'export_bd': '#cfe0f5',
        'toolbar_bg': '#f5f8fc',
        'splitter': '#cbd3de',
        'scroll_track': '#f1f5f9',
        'scroll_thumb': '#cbd5e1',
        'scroll_thumb_hover': '#94a3b8',
        'tooltip_bg': '#ffffff',
        'tooltip_fg': '#0f172a',
        'disabled_bg': '#f7f8fa',
        'disabled_bd': '#e2e8f0',
    },
    'dark': {
        'mode': 'dark',
        'bg': '#0f172a',
        'surface': '#1e293b',
        'surface_alt': '#172033',
        'surface_subtle': '#162032',
        'surface_hover': '#27364f',
        'surface_pressed': '#314463',
        'border': '#334155',
        'border_strong': '#475569',
        'gridline': '#293548',
        'text': '#f1f5f9',
        'text_muted': '#94a3b8',
        'text_disabled': '#8a96a8',
        'accent': '#3b82f6',
        'accent_hover': '#60a5fa',
        'accent_pressed': '#2563eb',
        'accent_soft': '#1e3a5f',
        'accent_fg': '#93c5fd',
        'accent_disabled': '#334e70',
        'send': '#16a34a',
        'send_border': '#15803d',
        'send_hover': '#22c55e',
        'send_pressed': '#15803d',
        'send_disabled': '#265339',
        'danger': '#f87171',
        'danger_bg': '#3b181d',
        'danger_hover': '#4c1d24',
        'danger_pressed': '#5c222a',
        'danger_disabled': '#6b3b40',
        'rule_bg': '#172c47',
        'rule_fg': '#93c5fd',
        'rule_border': '#3b82f6',
        'rule_hover': '#1e3a5f',
        'sel_bg': '#2563eb',
        'sel_fg': '#ffffff',
        'header_bg': '#162234',
        'header_fg': '#e2e8f0',
        'group_title': '#93c5fd',
        'tab_fg': '#94a3b8',
        'welcome_bg': '#162338',
        'welcome_bd': '#2d4b73',
        'next_bg': '#143322',
        'next_bd': '#22c55e',
        'warn_bg': '#3b2b12',
        'warn_bd': '#f59e0b',
        'anchor_bg': '#172c47',
        'anchor_bd': '#3b82f6',
        'basic_bg': '#162032',
        'choice_bg': '#3b2912',
        'choice_bd': '#f59e0b',
        'export_bg': '#162338',
        'export_bd': '#2d4b73',
        'toolbar_bg': '#162234',
        'splitter': '#334155',
        'scroll_track': '#0f172a',
        'scroll_thumb': '#475569',
        'scroll_thumb_hover': '#64748b',
        'tooltip_bg': '#1e293b',
        'tooltip_fg': '#f8fafc',
        'disabled_bg': '#151e2e',
        'disabled_bd': '#263244',
    },
}

_DARK_BG_MAP = {
    '#fff2cc': '#3b3218',
    '#fffaf0': '#332b17',
    '#fff7db': '#3b3218',
    '#fff8e6': '#3b2b12',
    '#fff8ed': '#3b2912',
    '#fffbeb': '#3b2b12',
    '#fff4ce': '#3b2e14',
    '#fff3cd': '#3b2b12',
    '#fef3c7': '#3b2b12',
    '#e2efda': '#183424',
    '#e7f6ea': '#143322',
    '#e8f5e9': '#143322',
    '#d4edda': '#183424',
    '#dff6dd': '#143322',
    '#f0fdf4': '#132d1f',
    '#f1f8f2': '#143020',
    '#ddebf7': '#172c47',
    '#d9e8fb': '#1a365d',
    '#dbeafe': '#1e3a5f',
    '#eef5ff': '#172c47',
    '#eef4fb': '#172c47',
    '#eff6ff': '#172c47',
    '#e8f1fb': '#172c47',
    '#e3f0ff': '#1b3556',
    '#e0f2fe': '#153243',
    '#e8f4f8': '#153243',
    '#f0f7ff': '#162840',
    '#f0f9ff': '#142c3e',
    '#f5f3ff': '#251e3d',
    '#f3f0fa': '#282040',
    '#e4dfec': '#2b243d',
    '#f0fdfa': '#132f2e',
    '#f8cbad': '#4a2515',
    '#fce4d6': '#442619',
    '#fde7e7': '#441c21',
    '#fde7e9': '#441c21',
    '#fff5f5': '#3b181d',
    '#ffffff': '#1e293b',
    '#fff': '#1e293b',
    '#fafafa': '#172033',
    '#f8f9fa': '#162032',
    '#f7f9fc': '#162032',
    '#fafbfd': '#172033',
    '#f3f5f8': '#0f172a',
    '#f8fafc': '#162032',
    '#eeeeee': '#1e293b',
}

_DARK_FG_MAP = {
    '#00549e': '#7dd3fc',
    '#0067c0': '#60a5fa',
    '#0f4c81': '#93c5fd',
    '#0f3a66': '#93c5fd',
    '#0f2c4c': '#bfdbfe',
    '#0c4a6e': '#7dd3fc',
    '#075985': '#7dd3fc',
    '#0369a1': '#38bdf8',
    '#0b536b': '#38bdf8',
    '#1f4e78': '#93c5fd',
    '#1e3a5f': '#bfdbfe',
    '#1e3a8a': '#93c5fd',
    '#335070': '#93c5fd',
    '#4338ca': '#a5b4fc',
    '#0f766e': '#5eead4',
    '#1b5e20': '#4ade80',
    '#166534': '#4ade80',
    '#2e7d32': '#4ade80',
    '#8a4500': '#fbbf24',
    '#8a4b00': '#fbbf24',
    '#8a5a00': '#fbbf24',
    '#9a4d00': '#fbbf24',
    '#9a3412': '#fb923c',
    '#92400e': '#fbbf24',
    '#7a4d00': '#fbbf24',
    '#7c3a00': '#fbbf24',
    '#6b4400': '#fcd34d',
    '#b45309': '#fbbf24',
    '#c42b1c': '#f87171',
    '#b91c1c': '#f87171',
    '#c00000': '#f87171',
    '#0f172a': '#f1f5f9',
    '#1b1f24': '#f1f5f9',
    '#1f2328': '#f1f5f9',
    '#1f2937': '#f1f5f9',
    '#1b1b1b': '#f1f5f9',
    '#333333': '#e2e8f0',
    '#333': '#e2e8f0',
    '#334155': '#cbd5e1',
    '#444444': '#cbd5e1',
    '#444': '#cbd5e1',
    '#475569': '#94a3b8',
    '#555555': '#cbd5e1',
    '#555': '#cbd5e1',
    '#64748b': '#94a3b8',
    '#666666': '#94a3b8',
    '#666': '#94a3b8',
    '#777777': '#94a3b8',
    '#777': '#94a3b8',
    '#888888': '#94a3b8',
    '#888': '#94a3b8',
}

_DARK_BORDER_MAP = {
    '#e2e8f0': '#334155',
    '#d5dce6': '#334155',
    '#e0e0e0': '#334155',
    '#cbd5e1': '#475569',
    '#bfdbfe': '#2d4b73',
    '#93c5fd': '#3b82f6',
    '#8ab4e0': '#3b82f6',
    '#fcd34d': '#b45309',
    '#86efac': '#15803d',
    '#81c784': '#22c55e',
    '#e6c25a': '#b45309',
}

_CURRENT_MODE = 'light'
_DIALOG_FILTER = None


# 字級（四級）：次要 9pt≈12px、內文 9.5pt≈13px、區塊標題 10.5pt 粗體、橋名 13.5pt≈18px
FS_SMALL = '9pt'
FS_BODY = '9.5pt'
FS_TITLE = '10.5pt'
FS_HERO = '13.5pt'


def _hex_expand(color: str) -> str:
    c = str(color or '').strip().lower()
    if re.fullmatch(r'#[0-9a-f]{3}', c):
        return f'#{c[1]*2}{c[2]*2}{c[3]*2}'
    return c


def _luminance(hex_color: str) -> float | None:
    c = _hex_expand(hex_color)
    if not re.fullmatch(r'#[0-9a-f]{6}', c):
        return None
    r = int(c[1:3], 16) / 255.0
    g = int(c[3:5], 16) / 255.0
    b = int(c[5:7], 16) / 255.0
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def normalize_mode(mode) -> str:
    return 'dark' if str(mode or '').strip().lower() == 'dark' else 'light'


def current_mode() -> str:
    return _CURRENT_MODE


def is_dark() -> bool:
    return _CURRENT_MODE == 'dark'


def tokens(mode=None) -> dict:
    return THEMES[normalize_mode(mode if mode is not None else _CURRENT_MODE)]


def adapt_bg(color: str | None) -> str | None:
    """將狀態底色依目前日間／夜間模式轉換為高對比護眼色（日間原樣回傳）。"""
    if not color or not is_dark():
        return color
    key = _hex_expand(color)
    if key in _DARK_BG_MAP:
        return _DARK_BG_MAP[key]
    lum = _luminance(key)
    if lum is not None and lum > 0.68:
        # 未知淺色背景一律自動壓暗，杜絕夜間模式出現白底白字
        qc = QColor(key)
        h, s, _, _ = qc.getHsl()
        return QColor.fromHsl(max(h, 215) if h >= 0 else 218, min(s, 95), 42).name()
    return color


def adapt_fg(color: str | None) -> str | None:
    """將強調文字色依目前日間／夜間模式轉換為 WCAG AA 高對比字色。"""
    if not color or not is_dark():
        return color
    key = _hex_expand(color)
    if key in _DARK_FG_MAP:
        return _DARK_FG_MAP[key]
    lum = _luminance(key)
    if lum is not None and lum < 0.45:
        qc = QColor(key)
        h, s, _, _ = qc.getHsl()
        if s < 35:
            return '#cbd5e1'
        return QColor.fromHsl(max(h, 0), min(max(s, 140), 230), 185).name()
    return color


def adapt_border(color: str | None) -> str | None:
    if not color or not is_dark():
        return color
    key = _hex_expand(color)
    return _DARK_BORDER_MAP.get(key, color)


_RE_BG = re.compile(r'(background(?:-color)?\s*:\s*)(#[0-9a-fA-F]{3,6})\b')
_RE_FG = re.compile(r'((?<![-\w])color\s*:\s*)(#[0-9a-fA-F]{3,6})\b')
_RE_BD = re.compile(r'(border(?:-[a-z]+)?\s*:[^;{}]*?)(#[0-9a-fA-F]{3,6})\b')


def adapt_qss(qss: str) -> str:
    """將一般日間風格的局部 QSS 自動轉譯為夜間模式高對比樣式（日間原樣回傳）。"""
    if not qss or not is_dark():
        return qss
    out = _RE_BG.sub(lambda m: m.group(1) + (adapt_bg(m.group(2)) or m.group(2)), qss)
    out = _RE_FG.sub(lambda m: m.group(1) + (adapt_fg(m.group(2)) or m.group(2)), out)
    out = _RE_BD.sub(lambda m: m.group(1) + (adapt_border(m.group(2)) or m.group(2)), out)
    return out


def retheme_tree(root: QWidget | None):
    """將視窗或對話框內所有具局部 QSS 的子元件依目前日間／夜間模式同步轉換並還原。"""
    if root is None:
        return
    dark = is_dark()
    widgets = [root] + list(root.findChildren(QWidget))
    for w in widgets:
        if getattr(w, '_skip_retheme', False):
            continue
        cur = w.styleSheet()
        saved = w.property('_theme_light_qss')
        if saved is None:
            if not cur:
                continue
            # 僅保存未轉換過的原始日間樣式（若開啟時即為夜間模式，也保存原始樣式以供切換回日間還原）
            w.setProperty('_theme_light_qss', cur)
            saved = cur
        if dark:
            adapted = adapt_qss(saved)
            if adapted != cur:
                w.setStyleSheet(adapted)
        else:
            if saved != cur:
                w.setStyleSheet(saved)


class _DialogThemeFilter(QObject):
    """在夜間模式開啟任意 QDialog 時自動適配局部 QSS，確保所有彈窗文字與底色高對比。"""

    def eventFilter(self, obj, event):
        try:
            if event.type() == QEvent.Type.Show and isinstance(obj, QDialog):
                if is_dark():
                    retheme_tree(obj)
        except RuntimeError:
            return False
        return False


def build_palette(mode='light') -> QPalette:
    """建立完整的 QPalette，徹底隔絕 Windows 系統深色／淺色主題滲漏導致文字轉黑。"""
    t = tokens(mode)
    pal = QPalette()
    bg = QColor(t['bg'])
    surface = QColor(t['surface'])
    alt = QColor(t['surface_alt'])
    text = QColor(t['text'])
    muted = QColor(t['text_muted'])
    disabled = QColor(t['text_disabled'])
    sel_bg = QColor(t['sel_bg'])
    sel_fg = QColor(t['sel_fg'])
    accent = QColor(t['accent'])
    border = QColor(t['border'])
    border_strong = QColor('#7c8ea6' if t['mode'] == 'dark' else '#8fa0b5')
    light_bevel = QColor('#ffffff' if t['mode'] == 'light' else '#475569')
    shadow = QColor('#475569' if t['mode'] == 'light' else '#020617')

    for group in (QPalette.ColorGroup.Active, QPalette.ColorGroup.Inactive):
        pal.setColor(group, QPalette.ColorRole.Window, bg)
        pal.setColor(group, QPalette.ColorRole.WindowText, text)
        pal.setColor(group, QPalette.ColorRole.Base, surface)
        pal.setColor(group, QPalette.ColorRole.AlternateBase, alt)
        pal.setColor(group, QPalette.ColorRole.Text, text)
        pal.setColor(group, QPalette.ColorRole.Button, surface)
        pal.setColor(group, QPalette.ColorRole.ButtonText, text)
        pal.setColor(group, QPalette.ColorRole.BrightText, QColor('#ffffff'))
        pal.setColor(group, QPalette.ColorRole.Light, light_bevel)
        pal.setColor(group, QPalette.ColorRole.Midlight, border)
        pal.setColor(group, QPalette.ColorRole.Mid, border_strong)
        pal.setColor(group, QPalette.ColorRole.Dark, border_strong)
        pal.setColor(group, QPalette.ColorRole.Shadow, shadow)
        pal.setColor(group, QPalette.ColorRole.Highlight, sel_bg)
        pal.setColor(group, QPalette.ColorRole.HighlightedText, sel_fg)
        pal.setColor(group, QPalette.ColorRole.Link, accent)
        pal.setColor(group, QPalette.ColorRole.LinkVisited, accent)
        pal.setColor(group, QPalette.ColorRole.ToolTipBase, QColor(t['tooltip_bg']))
        pal.setColor(group, QPalette.ColorRole.ToolTipText, QColor(t['tooltip_fg']))
        pal.setColor(group, QPalette.ColorRole.PlaceholderText, muted)

    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Window, bg)
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.WindowText, disabled)
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Base, QColor(t['disabled_bg']))
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, disabled)
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Button, QColor(t['disabled_bg']))
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, disabled)
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Mid, QColor(t['disabled_bd']))
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Dark, QColor(t['disabled_bd']))
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.PlaceholderText, disabled)
    return pal


def build_stylesheet(mode='light') -> str:
    t = tokens(mode)
    return f"""
* {{ font-family: {FONT}; font-size: 9.5pt; }}
QMainWindow, QDialog, QMessageBox {{ background: {t['bg']}; color: {t['text']}; }}
QWidget {{ color: {t['text']}; }}
QLabel {{ color: {t['text']}; background: transparent; }}
QCheckBox, QRadioButton {{ color: {t['text']}; spacing: 6px; }}
QCheckBox:disabled, QRadioButton:disabled, QLabel:disabled {{ color: {t['text_disabled']}; }}
QPushButton {{
    background: {t['surface']}; color: {t['text']}; border: 1px solid {t['border']}; border-radius: 6px;
    padding: 4px 12px; min-height: 22px; font-size: 9.5pt;
}}
QPushButton:hover {{ background: {t['surface_hover']}; border-color: {t['accent']}; }}
QPushButton:pressed {{ background: {t['surface_pressed']}; }}
QPushButton:checked {{ background: {t['accent_soft']}; border-color: {t['accent']}; color: {t['accent_fg']}; }}
QPushButton:disabled {{ color: {t['text_disabled']}; background: {t['disabled_bg']}; border-color: {t['disabled_bd']}; }}
QPushButton[primary="true"] {{
    background: {t['accent']}; color: #ffffff; border: 1px solid {t['accent_pressed']};
    font-weight: bold; font-size: 9.5pt; padding: 4px 14px; min-height: 22px;
}}
QPushButton[primary="true"]:hover {{ background: {t['accent_hover']}; }}
QPushButton[primary="true"]:pressed {{ background: {t['accent_pressed']}; }}
QPushButton[primary="true"]:disabled {{ background: {t['disabled_bg']}; border-color: {t['accent_disabled']}; color: {t['text_disabled']}; }}
QPushButton[role="send"] {{
    background: {t['send']}; color: #ffffff; border: 1px solid {t['send_border']};
    font-weight: bold; font-size: 9.5pt; padding: 4px 14px; min-height: 22px;
}}
QPushButton[role="send"]:hover {{ background: {t['send_hover']}; }}
QPushButton[role="send"]:pressed {{ background: {t['send_pressed']}; }}
QPushButton[role="send"]:disabled {{ background: {t['disabled_bg']}; border-color: {t['send_disabled']}; color: {t['text_disabled']}; }}
QPushButton[role="danger"] {{
    background: {t['danger_bg']}; color: {t['danger']}; border: 1px solid {t['danger']};
    font-weight: bold; font-size: 9.5pt; padding: 4px 12px; min-height: 22px;
}}
QPushButton[role="danger"]:hover {{ background: {t['danger_hover']}; }}
QPushButton[role="danger"]:pressed {{ background: {t['danger_pressed']}; }}
QPushButton[role="danger"]:disabled {{ color: {t['danger_disabled']}; background: {t['disabled_bg']}; border-color: {t['disabled_bd']}; }}
QPushButton[role="rule"] {{
    background: {t['rule_bg']}; color: {t['rule_fg']}; border: 1px solid {t['rule_border']};
    font-weight: bold; font-size: 9.5pt; padding: 4px 12px; min-height: 22px;
}}
QPushButton[role="rule"]:hover {{ background: {t['rule_hover']}; border-color: {t['accent']}; }}
QPushButton[role="rule"]:disabled {{ color: {t['text_disabled']}; background: {t['disabled_bg']}; border-color: {t['disabled_bd']}; }}
QLineEdit, QComboBox, QTimeEdit, QSpinBox, QPlainTextEdit, QTextEdit {{
    background: {t['surface']}; color: {t['text']}; border: 1px solid {t['border']};
    border-radius: 5px; padding: 3px 7px; selection-background-color: {t['sel_bg']}; selection-color: {t['sel_fg']};
}}
QLineEdit:disabled, QComboBox:disabled, QPlainTextEdit:disabled, QTextEdit:disabled {{
    background: {t['disabled_bg']}; color: {t['text_disabled']}; border-color: {t['disabled_bd']};
}}
QComboBox {{ min-height: 22px; }}
QLineEdit:focus, QComboBox:focus, QTimeEdit:focus, QSpinBox:focus, QPlainTextEdit:focus, QTextEdit:focus {{
    border: 1.5px solid {t['accent']};
}}
QComboBox QAbstractItemView {{
    background: {t['surface']}; color: {t['text']}; border: 1px solid {t['border_strong']};
    selection-background-color: {t['sel_bg']}; selection-color: {t['sel_fg']};
}}
QTabWidget::pane {{ border: 1px solid {t['border']}; border-radius: 8px; background: {t['surface']}; top: -1px; }}
QTabBar::tab {{ background: transparent; padding: 6px 9px; margin-right: 1px; border: none; color: {t['tab_fg']}; font-size: 9.5pt; }}
QTabBar::tab:selected {{ color: {t['accent']}; border-bottom: 3px solid {t['accent']}; font-weight: bold; }}
QTabBar::tab:hover {{ color: {t['accent_hover']}; }}
QGroupBox {{
    font-weight: bold; border: 1px solid {t['border']}; border-radius: 8px;
    margin-top: 10px; padding: 12px 10px 10px 10px; background: {t['surface']}; color: {t['text']};
}}
QGroupBox::title {{ subcontrol-origin: margin; left: 12px; padding: 0 6px; color: {t['group_title']}; font-size: 10.5pt; }}
QTableWidget, QListWidget {{
    background: {t['surface']}; color: {t['text']}; alternate-background-color: {t['surface_alt']};
    gridline-color: {t['gridline']}; border: 1px solid {t['border']}; border-radius: 6px;
}}
QHeaderView::section {{
    background: {t['header_bg']}; color: {t['header_fg']}; border: none;
    border-bottom: 1px solid {t['border']}; border-right: 1px solid {t['gridline']};
    padding: 5px 6px; font-weight: bold;
}}
QTableWidget::item:selected, QListWidget::item:selected {{ background: {t['sel_bg']}; color: {t['sel_fg']}; }}
QScrollArea {{ border: none; background: transparent; }}
QSplitter::handle {{ background: {t['splitter']}; }}
QSplitter::handle:horizontal {{ width: 6px; }}
QSplitter::handle:vertical {{ height: 6px; }}
QSplitter::handle:hover {{ background: {t['accent']}; }}
QStatusBar {{ background: {t['bg']}; color: {t['text_muted']}; }}
QToolButton {{ color: {t['text']}; border: 1px solid transparent; padding: 4px 10px; min-height: 22px; border-radius: 6px; font-size: 9.5pt; }}
QToolButton:hover {{ background: {t['surface_hover']}; border-color: {t['border']}; }}
QMenu {{ background: {t['surface']}; color: {t['text']}; border: 1px solid {t['border_strong']}; border-radius: 6px; padding: 4px 0; }}
QMenu::item {{ padding: 5px 16px; color: {t['text']}; }}
QMenu::item:selected {{ background: {t['sel_bg']}; color: {t['sel_fg']}; }}
QMenu::item:disabled {{ color: {t['text_disabled']}; }}
QMenu::separator {{ height: 1px; background: {t['border']}; margin: 4px 8px; }}
QToolTip, QWidget QToolTip {{ background: {t['tooltip_bg']}; color: {t['tooltip_fg']}; border: 1px solid {t['border_strong']}; padding: 6px 9px; border-radius: 5px; font-size: 9pt; }}
QProgressBar {{ border: 1px solid {t['border']}; border-radius: 6px; background: {t['surface']}; color: {t['text']}; text-align: center; height: 14px; }}
QProgressBar::chunk {{ background: {t['accent']}; border-radius: 5px; }}
QScrollBar:vertical {{ background: {t['scroll_track']}; width: 10px; border-radius: 5px; }}
QScrollBar::handle:vertical {{ background: {t['scroll_thumb']}; min-height: 24px; border-radius: 5px; }}
QScrollBar::handle:vertical:hover {{ background: {t['scroll_thumb_hover']}; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QScrollBar:horizontal {{ background: {t['scroll_track']}; height: 10px; border-radius: 5px; }}
QScrollBar::handle:horizontal {{ background: {t['scroll_thumb']}; min-width: 24px; border-radius: 5px; }}
QScrollBar::handle:horizontal:hover {{ background: {t['scroll_thumb_hover']}; }}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0; }}
QFrame#WelcomeCard {{ background: {t['welcome_bg']}; border: 1.5px solid {t['welcome_bd']}; border-radius: 10px; }}
QFrame#NextBanner {{ background: {t['next_bg']}; border: 1.5px solid {t['next_bd']}; border-radius: 8px; }}
QFrame#WarnBanner {{ background: {t['warn_bg']}; border: 1.5px solid {t['warn_bd']}; border-radius: 8px; }}
QFrame#AnchorCard {{ background: {t['anchor_bg']}; border: 1.5px solid {t['anchor_bd']}; border-radius: 8px; }}
QFrame#BasicBar {{ background: {t['basic_bg']}; border: 1px solid {t['border']}; border-radius: 6px; }}
QFrame#ChoiceCard {{ background: {t['choice_bg']}; border: 1.5px solid {t['choice_bd']}; border-radius: 8px; }}
QFrame#ExportCard {{ background: {t['export_bg']}; border: 1.5px solid {t['export_bd']}; border-radius: 8px; }}
QFrame#ToolbarGroup {{ background: {t['toolbar_bg']}; border: 1px solid {t['border']}; border-radius: 7px; }}
"""


STYLE = build_stylesheet('light')


class FlowLayout(QLayout):
    """自動換行響應式排版：寬螢幕維持單行，1080p 或窄視窗自動折成兩行，按鈕絕不切字。"""

    def __init__(self, parent=None, margin=0, hspacing=5, vspacing=4):
        super().__init__(parent)
        self._items = []
        self._hs, self._vs = hspacing, vspacing
        self.setContentsMargins(margin, margin, margin, margin)

    def addItem(self, item):
        self._items.append(item)

    def count(self):
        return len(self._items)

    def itemAt(self, index):
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index):
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def expandingDirections(self):
        return Qt.Orientation(0)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self._do_layout(QRect(0, 0, width, 0), True)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._do_layout(rect, False)

    def sizeHint(self):
        return self.minimumSize()

    def minimumSize(self):
        size = QSize()
        for item in self._items:
            if item.widget() is not None and item.widget().isHidden():
                continue
            size = size.expandedTo(item.minimumSize())
        m = self.contentsMargins()
        return size + QSize(m.left() + m.right(), m.top() + m.bottom())

    def _do_layout(self, rect, test_only):
        m = self.contentsMargins()
        eff = rect.adjusted(m.left(), m.top(), -m.right(), -m.bottom())
        lines, cur_line = [], []
        x, line_h = eff.x(), 0
        for item in self._items:
            widget = item.widget()
            if widget is not None and widget.isHidden():
                continue
            sz = item.sizeHint()
            next_x = x + sz.width() + self._hs
            if next_x - self._hs > eff.right() and cur_line:
                lines.append((cur_line, line_h))
                cur_line = []
                x, line_h = eff.x(), 0
                next_x = x + sz.width() + self._hs
            cur_line.append((item, x, sz))
            x = next_x
            line_h = max(line_h, sz.height())
        if cur_line:
            lines.append((cur_line, line_h))

        y = eff.y()
        for row_items, row_h in lines:
            if not test_only:
                for item, ix, sz in row_items:
                    iy = y + max(0, (row_h - sz.height()) // 2)   # 同行元件一律垂直置中（修正勾選框／標籤偏上）
                    item.setGeometry(QRect(QPoint(ix, iy), sz))
            y += row_h + self._vs
        total_h = (y - self._vs - rect.y() + m.bottom()) if lines else (m.top() + m.bottom())
        return total_h


HTML_ROLE = Qt.ItemDataRole.UserRole + 10


class HtmlDiffDelegate(QStyledItemDelegate):
    """表格儲存格富文字渲染器：用於 ② 回填網站逐行高對比顯示「【欄位】原值 ➜ 新值」。"""

    def _doc(self, option, index):
        doc = QTextDocument()
        doc.setDefaultFont(option.font)
        doc.setDocumentMargin(4)
        html = index.data(HTML_ROLE)
        if html:
            text_color = tokens()['text']
            doc.setDefaultStyleSheet(f'body, div, span {{ color: {text_color}; }}')
            doc.setHtml(str(html))
        else:
            doc.setPlainText(str(index.data(Qt.ItemDataRole.DisplayRole) or ''))
        width = option.rect.width()
        if width > 40:
            doc.setTextWidth(width - 4)
        return doc

    def paint(self, painter, option, index):
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        opt.text = ''
        style = opt.widget.style() if opt.widget else QApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)
        doc = self._doc(opt, index)
        painter.save()
        painter.translate(opt.rect.left() + 2, opt.rect.top() + max(0, (opt.rect.height() - doc.size().height()) / 2))
        ctx = QAbstractTextDocumentLayout.PaintContext()
        if opt.state & QStyle.StateFlag.State_Selected:
            ctx.palette.setColor(QPalette.ColorRole.Text, opt.palette.color(QPalette.ColorRole.HighlightedText))
        else:
            ctx.palette.setColor(QPalette.ColorRole.Text, QColor(tokens()['text']))
        doc.documentLayout().draw(painter, ctx)
        painter.restore()

    def sizeHint(self, option, index):
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        doc = self._doc(opt, index)
        return QSize(int(doc.idealWidth()) + 12, max(28, int(doc.size().height()) + 6))


def _repolish(button):
    button.style().unpolish(button)
    button.style().polish(button)
    button.update()


def apply(app, mode='light'):
    """套用日間／夜間主題到整個程式（含 Fusion 樣式、完整 QPalette 與 QSS，隔絕系統深色模式干擾）。"""
    global _CURRENT_MODE, _DIALOG_FILTER
    _CURRENT_MODE = normalize_mode(mode)
    if app is not None:
        app.setStyle('Fusion')
        app.setPalette(build_palette(_CURRENT_MODE))
        app.setStyleSheet(build_stylesheet(_CURRENT_MODE))
        # 全程式事件過濾器只在夜間模式需要（調整彈窗局部配色）；日間模式不掛，切回日間時移除並釋放。
        if _CURRENT_MODE == 'dark' and _DIALOG_FILTER is None:
            _DIALOG_FILTER = _DialogThemeFilter(app)
            app.installEventFilter(_DIALOG_FILTER)
        elif _CURRENT_MODE != 'dark' and _DIALOG_FILTER is not None:
            app.removeEventFilter(_DIALOG_FILTER)
            _DIALOG_FILTER.deleteLater()
            _DIALOG_FILTER = None
    return _CURRENT_MODE


def primary(*buttons):
    """標示主要作業按鈕（醒目藍色實心）。"""
    for button in buttons:
        if button is None:
            continue
        button.setProperty('primary', True)
        button.setProperty('role', 'primary')
        _repolish(button)


def send(*buttons):
    """標示寫入網站／正式執行按鈕（醒目綠色實心）。"""
    for button in buttons:
        if button is None:
            continue
        button.setProperty('primary', False)
        button.setProperty('role', 'send')
        _repolish(button)


def danger(*buttons):
    """標示停止／清除／危險動作按鈕（醒目紅色外框）。"""
    for button in buttons:
        if button is None:
            continue
        button.setProperty('primary', False)
        button.setProperty('role', 'danger')
        _repolish(button)


def rule(*buttons):
    """標示套用樣態／Excel 規則按鈕（淺藍底藍框）。"""
    for button in buttons:
        if button is None:
            continue
        button.setProperty('primary', False)
        button.setProperty('role', 'rule')
        _repolish(button)


def show_toast(parent, text, kind='success', ms=2600):
    """在主視窗右下角顯示自動消失的非干擾式提示氣泡（不阻擋滑鼠點擊）。"""
    if parent is None or not text:
        return None
    toast = getattr(parent, '_toast_label', None)
    if toast is None:
        toast = QLabel(parent)
        toast.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        toast.setAlignment(Qt.AlignmentFlag.AlignCenter)
        toast.hide()
        timer = QTimer(parent)
        timer.setSingleShot(True)
        timer.timeout.connect(toast.hide)
        parent._toast_label = toast
        parent._toast_timer = timer
    colors = {
        'success': ('#1b5e20', '#ffffff'),
        'info': ('#00549e', '#ffffff'),
        'warn': ('#9a4d00', '#ffffff'),
    }
    bg, fg = colors.get(kind, colors['success'])
    toast.setStyleSheet(
        f'QLabel {{ background: {bg}; color: {fg}; border-radius: 15px; '
        f'padding: 6px 14px; font-weight: bold; font-size: 9.5pt; }}'
    )
    toast.setText(text)
    toast.adjustSize()
    margin_x, margin_y = 22, 36
    x = max(12, parent.width() - toast.width() - margin_x)
    y = max(12, parent.height() - toast.height() - margin_y)
    toast.move(x, y)
    toast.raise_()
    toast.show()
    parent._toast_timer.start(ms)
    return toast
