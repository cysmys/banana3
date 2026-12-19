# -*- coding: utf-8 -*-
"""图片生成使用日志查询窗口。"""

from datetime import date, datetime
from decimal import Decimal

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDateEdit,
    QDialog,
    QHeaderView,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.core.quota import parse_finite_decimal
from app.core.usage_log import UsageLogStore


def _format_cost(item: dict) -> str:
    actual = parse_finite_decimal(item.get("actual_cost_cny"))
    estimated = parse_finite_decimal(item.get("estimated_cost_cny"))
    value: Decimal | None = actual if actual is not None else estimated
    if value is None:
        return "未知"
    amount = format(value, ",.6f").rstrip("0").rstrip(".")
    if "." not in amount:
        amount += ".00"
    elif len(amount.rsplit(".", 1)[1]) < 2:
        amount += "0"
    return f"¥{amount}" + ("（余额差估算）" if actual is None else "")


class UsageLogDialog(QDialog):
    """按日期范围查看操作时间和人民币费用。"""

    def __init__(self, store: UsageLogStore, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.store = store
        self.setWindowTitle("图片生成使用日志")
        self.resize(680, 480)
        self.setMinimumSize(480, 320)

        root = QVBoxLayout(self)
        filters = QHBoxLayout()
        self.combo_period = QComboBox()
        self.combo_period.addItem("按日", "day")
        self.combo_period.addItem("按周", "week")
        self.combo_period.addItem("按月", "month")
        self.date_edit = QDateEdit(QDate.currentDate())
        self.date_edit.setCalendarPopup(True)
        self.date_edit.setDisplayFormat("yyyy-MM-dd")
        self.btn_refresh = QPushButton("查询")
        self.btn_refresh.clicked.connect(self.refresh)
        filters.addWidget(self.combo_period)
        filters.addWidget(self.date_edit)
        filters.addWidget(self.btn_refresh)
        filters.addStretch(1)
        root.addLayout(filters)

        self.status_label = QLabel()
        self.status_label.setWordWrap(True)
        root.addWidget(self.status_label)

        self.detail_table = QTableWidget(0, 3)
        self.detail_table.setHorizontalHeaderLabels(["详细日期", "用时", "费用"])
        self.detail_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.detail_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.detail_table.setAlternatingRowColors(True)
        self.detail_table.verticalHeader().setVisible(False)
        self.detail_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.detail_table.setToolTip("余额差费用为估算，可能包含同一令牌的其他使用。")
        root.addWidget(self.detail_table, 1)

        self.combo_period.currentIndexChanged.connect(self.refresh)
        self.date_edit.dateChanged.connect(self.refresh)
        self.refresh()

    def refresh(self) -> None:
        qdate = self.date_edit.date()
        selected = date(qdate.year(), qdate.month(), qdate.day())
        try:
            rows = self.store.get_report(self.combo_period.currentData(), selected)["rows"]
        except Exception as exc:
            self.detail_table.setRowCount(0)
            self.status_label.setText(f"无法读取使用日志：{exc}")
            return

        self.status_label.setText("" if rows else "暂无使用记录")
        self.detail_table.setRowCount(len(rows))
        for row_index, item in enumerate(rows):
            try:
                completed = datetime.fromisoformat(item["completed_at_utc"]).astimezone().strftime("%Y-%m-%d %H:%M:%S")
            except (KeyError, TypeError, ValueError):
                completed = "未知"
            duration = parse_finite_decimal(item.get("duration_seconds"))
            elapsed = f"{duration:,.2f} 秒" if duration is not None and duration >= 0 else "未知"
            for column, value in enumerate((completed, elapsed, _format_cost(item))):
                cell = QTableWidgetItem(value)
                cell.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.detail_table.setItem(row_index, column, cell)
