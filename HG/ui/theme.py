"""马卡龙配色与全局样式表（浅色 / 深色两套，取自 HG 图标）。"""
from __future__ import annotations

LIGHT = {
    "bg": "#EDF4F9",
    "root": "#F7FBFD",
    "card": "#FFFFFF",
    "card2": "#F2F8FC",
    "border": "#DDE9F1",
    "border_strong": "#C9DDEB",
    "text": "#2B4053",
    "text_soft": "#5A7185",
    "muted": "#66798B",
    "primary": "#5FB6E4",
    "primary_deep": "#3D9CCF",
    "primary_soft": "#E3F3FC",
    "green": "#7CCB9E",
    "green_soft": "#E5F6EC",
    "purple": "#B4A2E8",
    "purple_soft": "#F0EBFC",
    "amber": "#EFBC63",
    "amber_soft": "#FDF3DF",
    "coral": "#F2938C",
    "coral_soft": "#FDEBE9",
    "shadow": "#C5D8E6",
    "table_alt": "#FAFCFE",
    "selection": "#D8EEFA",
    "titlebar": "#F3FAFD",
    "on_primary": "#16384A",       # 浅色马卡龙渐变上的文字，保证对比度
    "on_primary_soft": "#16384A",  # 亮蓝选中项上的文字
}

DARK = {
    "bg": "#111722",
    "root": "#182130",
    "card": "#1F2A3B",
    "card2": "#243145",
    "border": "#2E3D52",
    "border_strong": "#3C5070",
    "text": "#E4EDF6",
    "text_soft": "#B3C3D3",
    "muted": "#8296AC",
    "primary": "#6FC2EA",
    "primary_deep": "#8AD2F2",
    "primary_soft": "#223B4E",
    "green": "#7FD3A6",
    "green_soft": "#1E3B31",
    "purple": "#BFAEF0",
    "purple_soft": "#332C4C",
    "amber": "#EFC273",
    "amber_soft": "#403523",
    "coral": "#F2A09A",
    "coral_soft": "#452C30",
    "shadow": "#0B111B",
    "table_alt": "#1C2637",
    "selection": "#2A4A61",
    "titlebar": "#1A2433",
    "on_primary": "#FFFFFF",       # 深色渐变上的文字
    "on_primary_soft": "#12202C",
}

ACCENT_GRADIENT = "qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #7EC9EE, stop:0.5 #A6DEB6, stop:1 #C7B4F0)"
ACCENT_GRADIENT_DARK = "qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #4E93BC, stop:0.5 #5C9E84, stop:1 #8877B4)"


def palette(dark: bool | None = None) -> dict:
    """取当前主题配色。不传参数时跟随应用实际主题，避免页面里误用浅色配色。"""
    if dark is None:
        try:
            from PySide6.QtWidgets import QApplication
            app = QApplication.instance()
            dark = bool(getattr(app, "_hg_dark", False)) if app else False
        except Exception:
            dark = False
    return DARK if dark else LIGHT


def build_qss(dark: bool = False) -> str:
    c = palette(dark)
    grad = ACCENT_GRADIENT_DARK if dark else ACCENT_GRADIENT
    return f"""
* {{ font-family: "Microsoft YaHei UI", "Segoe UI", "PingFang SC", sans-serif; }}
QWidget {{ color: {c['text']}; font-size: 13px; }}
QToolTip {{ background: {c['card']}; color: {c['text']}; border: 1px solid {c['border']};
            border-radius: 8px; padding: 6px 9px; }}

/* 设置页左侧分类导航：无表格边框，选中项左侧色条 + 柔和底色 */
#SettingsNav {{ background: transparent; border: none; padding: 4px 0; }}
#SettingsNav::item {{ background: transparent; color: {c['text_soft']};
    border: none; border-left: 3px solid transparent; border-radius: 8px;
    padding: 11px 10px; margin: 1px 4px; font-size: 13px; }}
#SettingsNav::item:hover {{ background: {c['card2']}; color: {c['text']}; }}
#SettingsNav::item:selected {{ background: {c['primary_soft']}; color: {c['primary_deep']};
    border-left: 3px solid {c['primary']}; font-weight: 600; }}
#SettingsStack {{ background: transparent; border: none; }}
QWidget[pageScroll="true"], QScrollArea#PageScroll {{ background: transparent; border: none; }}

#RootCard {{ background: {c['root']}; border: 1px solid {c['border_strong']}; border-radius: 16px; }}
#TitleBar {{ background: {c['titlebar']}; border-top-left-radius: 15px; border-top-right-radius: 15px;
             border-bottom: 1px solid {c['border']}; }}
#SideBar {{ background: {c['card2']}; border-right: 1px solid {c['border']};
            border-bottom-left-radius: 15px; }}
#ContentArea {{ background: transparent; }}
/* 滚动容器统一由全局样式接管，页面不再设局部样式表遮蔽全局选择器 */
QScrollArea#PageScroll {{ background: transparent; border: none; }}
QWidget#PageContent {{ background: transparent; }}

QLabel {{ background: transparent; }}
QLabel[role="title"] {{ font-size: 25px; font-weight: 600; color: {c['text']}; }}
QLabel[role="subtitle"] {{ font-size: 13px; color: {c['text_soft']}; }}
QLabel[role="h2"] {{ font-size: 16px; font-weight: 600; color: {c['text']}; }}
QLabel[role="h3"] {{ font-size: 14px; font-weight: 600; color: {c['text']}; }}
QLabel[role="muted"] {{ color: {c['muted']}; font-size: 12px; }}
QLabel[role="badge"] {{ background: {c['primary_soft']}; color: {c['primary_deep']};
                        border-radius: 6px; padding: 3px 8px; font-size: 11px; }}
QLabel[role="logo"] {{ font-size: 19px; font-weight: 700; color: {c['text']}; }}

QWidget[card="true"] {{ background: {c['card']}; border: 1px solid {c['border']}; border-radius: 14px; }}
QWidget[card="soft"] {{ background: {c['card2']}; border: 1px solid {c['border']}; border-radius: 12px; }}
QFrame[line="true"] {{ background: {c['border']}; border: none; max-height: 1px; }}

QPushButton {{ background: {c['card']}; color: {c['text']}; border: 1px solid {c['border_strong']};
               border-radius: 9px; padding: 8px 15px; font-size: 13px; min-height: 18px; }}
QPushButton:hover {{ background: {c['primary_soft']}; border-color: {c['primary']}; color: {c['primary_deep']}; }}
QPushButton:pressed {{ background: {c['selection']}; }}
QPushButton:disabled {{ color: {c['muted']}; background: {c['card2']}; border-color: {c['border']}; }}
QPushButton[variant="primary"] {{ background: {grad}; color: {c['on_primary']};
                                  border: none; font-weight: 600; }}
QPushButton[variant="primary"]:hover {{ background: {grad}; color: {c['on_primary']};
                                        padding: 8px 15px; }}
QPushButton[variant="primary"]:pressed {{ background: {c['selection']}; color: {c['text']}; }}
QPushButton[variant="primary"]:disabled {{ background: {c['card2']};
                                           color: {c['muted']}; border: 1px solid {c['border']}; }}
QPushButton[variant="danger"] {{ background: {c['coral_soft']}; color: {c['coral']};
                                 border: 1px solid {c['coral']}; }}
QPushButton[variant="ghost"] {{ background: transparent; border: none; color: {c['text_soft']}; }}
QPushButton[variant="ghost"]:hover {{ background: {c['primary_soft']}; color: {c['primary_deep']}; }}
QPushButton[iconbtn="true"] {{ border: none; background: transparent; border-radius: 8px; padding: 6px; }}
QPushButton[iconbtn="true"]:hover {{ background: {c['card2']}; }}

QPushButton[nav="true"] {{ background: transparent; border: none; border-radius: 10px;
                           color: {c['text_soft']}; text-align: left; padding: 10px 12px;
                           font-size: 13px; }}
QPushButton[nav="true"]:hover {{ background: {c['primary_soft']}; color: {c['primary_deep']}; }}
QPushButton[navactive="true"] {{ background: {c['primary_soft']}; color: {c['primary_deep']};
                                 font-weight: 600; border: none; border-radius: 10px;
                                 text-align: left; padding: 10px 12px; font-size: 13px; }}

QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QPlainTextEdit, QTextEdit {{
    background: {c['card']}; color: {c['text']}; border: 1px solid {c['border_strong']};
    border-radius: 9px; padding: 8px 11px; selection-background-color: {c['selection']}; }}
QLineEdit:focus, QSpinBox:focus, QComboBox:focus, QPlainTextEdit:focus {{
    border: 1px solid {c['primary']}; }}
QLineEdit:disabled {{ background: {c['card2']}; color: {c['muted']}; }}
/* 数字框的上下按钮不画系统黑块：隐藏按钮，保留键盘上下键与直接输入 */
QSpinBox::up-button, QDoubleSpinBox::up-button,
QSpinBox::down-button, QDoubleSpinBox::down-button {{
    width: 0px; height: 0px; border: none; background: transparent; }}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow,
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{
    width: 0px; height: 0px; image: none; border: none; }}
QComboBox {{ combobox-popup: 1; }}
QComboBox::drop-down {{ border: none; width: 24px; }}
/* 弹层由 NoWheelComboBox 单独着色；这里只兜底，不画第二层边框 */
QComboBox QAbstractItemView, QComboBox QListView {{
    background: {c['card']}; color: {c['text']};
    border: none; padding: 0px; outline: none; }}

QTableWidget, QTableView, QTreeWidget, QListWidget, QTreeView {{
    background: {c['card']}; color: {c['text']}; border: 1px solid {c['border']};
    border-radius: 10px; gridline-color: {c['border']}; outline: none;
    selection-background-color: {c['selection']}; selection-color: {c['text']};
    alternate-background-color: {c['table_alt']}; }}
QTableWidget::item, QTreeWidget::item, QListWidget::item {{ padding: 6px 8px; border: none; }}
QTableWidget::item:selected, QTreeWidget::item:selected {{ background: {c['selection']}; color: {c['text']}; }}
QHeaderView::section {{ background: {c['card2']}; color: {c['text_soft']}; border: none;
                        border-bottom: 1px solid {c['border']}; border-right: 1px solid {c['border']};
                        padding: 9px 8px; font-weight: 600; }}
QHeaderView::section:last {{ border-right: none; }}
QTableCornerButton::section {{ background: {c['card2']}; border: none; }}

QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:vertical, QScrollBar::handle:horizontal {{ background: {c['border_strong']};
    border-radius: 5px; min-height: 30px; min-width: 30px; }}
QScrollBar::handle:vertical:hover, QScrollBar::handle:horizontal:hover {{ background: {c['primary']}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

QProgressBar {{ background: {c['card2']}; border: none; border-radius: 6px; height: 10px; text-align: center;
                color: transparent; }}
QProgressBar::chunk {{ background: {grad}; border-radius: 6px; }}

QCheckBox, QRadioButton {{ spacing: 8px; color: {c['text']}; }}
QCheckBox::indicator, QRadioButton::indicator {{ width: 16px; height: 16px;
    border: 1px solid {c['border_strong']}; background: {c['card']}; border-radius: 4px; }}
QCheckBox::indicator:checked {{ background: {c['primary']}; border-color: {c['primary']}; }}

QDialog, QMessageBox {{ background: {c['root']}; }}
QTabWidget::pane {{ border: none; background: transparent; }}
QTabBar::tab {{ background: {c['card2']}; color: {c['text_soft']}; border: 1px solid {c['border']};
                border-bottom: none; border-top-left-radius: 8px; border-top-right-radius: 8px;
                padding: 8px 16px; margin-right: 2px; }}
QTabBar::tab:selected {{ background: {c['card']}; color: {c['primary_deep']};
                         font-weight: 600; border-bottom: 2px solid {c['primary']}; }}
QTabBar::tab:hover {{ color: {c['primary_deep']}; }}
QGroupBox {{ border: 1px solid {c['border']}; border-radius: 10px; margin-top: 8px;
             padding: 12px 12px 10px 12px; background: transparent; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 12px; padding: 0 5px;
                    color: {c['text_soft']}; font-weight: 600; }}
QSlider::groove:horizontal {{ background: {c['card2']}; height: 5px; border-radius: 3px; }}
QSlider::handle:horizontal {{ background: {c['primary']}; width: 14px; margin: -5px 0; border-radius: 7px; }}

QSplitter::handle {{ background: {c['border']}; }}

QLabel[tone="primary"] {{ background: {c['primary_soft']}; color: {c['primary_deep']};
                          border-radius: 6px; padding: 3px 9px; font-size: 11px; }}
QLabel[tone="green"] {{ background: {c['green_soft']}; color: {c['green']};
                        border-radius: 6px; padding: 3px 9px; font-size: 11px; }}
QLabel[tone="amber"] {{ background: {c['amber_soft']}; color: {c['amber']};
                        border-radius: 6px; padding: 3px 9px; font-size: 11px; }}
QLabel[tone="coral"] {{ background: {c['coral_soft']}; color: {c['coral']};
                        border-radius: 6px; padding: 3px 9px; font-size: 11px; }}
QLabel[tone="purple"] {{ background: {c['purple_soft']}; color: {c['purple']};
                         border-radius: 6px; padding: 3px 9px; font-size: 11px; }}
QLabel[tone="muted"] {{ background: {c['card2']}; color: {c['muted']};
                        border-radius: 6px; padding: 3px 9px; font-size: 11px; }}
QLabel[tone="primary_deep"] {{ color: {c['primary_deep']}; }}
QLabel[tone="coral_text"] {{ color: {c['coral']}; font-size: 16px; font-weight: 600; }}
QLabel[tone="soft"] {{ color: {c['text_soft']}; font-size: 13px; }}
QLabel[tone="soft_small"] {{ color: {c['text_soft']}; font-size: 12.5px; line-height: 1.7; }}
QLabel[tone="muted_text"] {{ color: {c['muted']}; font-size: 12px; }}
QLabel[tone="muted_tiny"] {{ color: {c['muted']}; font-size: 11px; }}
QLabel[tone="heading"] {{ color: {c['text']}; font-size: 14px; font-weight: 600; }}
QLabel[tone="heading_lg"] {{ color: {c['text']}; font-size: 20px; font-weight: 600; }}
QLabel[tone="desc"] {{ color: {c['muted']}; font-size: 12px; }}
QLabel[tone="value"] {{ font-size: 24px; font-weight: 600; }}
QLabel[tone="value"][v="primary"] {{ color: {c['primary']}; }}
QLabel[tone="value"][v="green"] {{ color: {c['green']}; }}
QLabel[tone="value"][v="purple"] {{ color: {c['purple']}; }}
QLabel[tone="value"][v="amber"] {{ color: {c['amber']}; }}
QLabel[tone="badge_text"] {{ color: {c['primary_deep']}; font-size: 12px; font-weight: 600; }}
QLabel[tone="card_text"] {{ color: {c['text']}; font-size: 12.5px; line-height: 1.8; }}
QWidget[badge="true"] {{ background: {c['primary_soft']}; border-radius: 12px; }}
QWidget[disclaimer="true"] {{ background: {c['card']}; border: 1px solid {c['border']};
                              border-radius: 10px; padding: 14px; }}
"""
