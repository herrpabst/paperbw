"""Shared quick-template controls for filename fields."""

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QGridLayout, QGroupBox, QHBoxLayout, QInputDialog,
    QListWidget, QMessageBox, QPushButton, QVBoxLayout,
)

from progress_store import ProgressStore


class TemplateManagerDialog(QDialog):
    def __init__(self, templates: list[dict], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Schnellvorlagen verwalten")
        self.templates = [dict(template) for template in templates]
        layout = QVBoxLayout(self)
        self.template_list = QListWidget()
        layout.addWidget(self.template_list)
        actions = QHBoxLayout()
        for label, callback in (
            ("Hinzufügen", self.add_template),
            ("Umbenennen", self.rename_template),
            ("Löschen", self.delete_template),
            ("Nach oben", lambda: self.move_template(-1)),
            ("Nach unten", lambda: self.move_template(1)),
        ):
            button = QPushButton(label)
            button.clicked.connect(callback)
            actions.addWidget(button)
        layout.addLayout(actions)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.refresh()

    def refresh(self, selected: int = 0) -> None:
        self.template_list.clear()
        for template in self.templates:
            self.template_list.addItem(template["name"])
        if self.templates:
            self.template_list.setCurrentRow(min(max(selected, 0), len(self.templates) - 1))

    def add_template(self) -> None:
        name, accepted = QInputDialog.getText(self, "Vorlage hinzufügen", "Name:")
        name = name.strip()
        if not accepted:
            return
        if not name:
            QMessageBox.warning(self, "Ungültige Vorlage", "Bitte einen Namen eingeben.")
            return
        self.templates.append(
            {"name": name, "prefix": f"{name}_", "document_type": None, "tags": []}
        )
        self.refresh(len(self.templates) - 1)

    def rename_template(self) -> None:
        index = self.template_list.currentRow()
        if index < 0:
            return
        name, accepted = QInputDialog.getText(
            self, "Vorlage umbenennen", "Name:", text=self.templates[index]["name"]
        )
        name = name.strip()
        if not accepted:
            return
        if not name:
            QMessageBox.warning(self, "Ungültige Vorlage", "Bitte einen Namen eingeben.")
            return
        self.templates[index]["name"] = name
        self.templates[index]["prefix"] = f"{name}_"
        self.refresh(index)

    def delete_template(self) -> None:
        index = self.template_list.currentRow()
        if index < 0:
            return
        name = self.templates[index]["name"]
        if QMessageBox.question(
            self, "Vorlage löschen", f"Soll die Vorlage „{name}“ gelöscht werden?"
        ) != QMessageBox.StandardButton.Yes:
            return
        del self.templates[index]
        self.refresh(index)

    def move_template(self, direction: int) -> None:
        index = self.template_list.currentRow()
        target = index + direction
        if not 0 <= index < len(self.templates) or not 0 <= target < len(self.templates):
            return
        self.templates[index], self.templates[target] = self.templates[target], self.templates[index]
        self.refresh(target)


class TemplateControls(QGroupBox):
    templates_changed = Signal()

    def __init__(self, store: ProgressStore, field_provider, parent=None):
        super().__init__("Schnellvorlagen", parent)
        self.store = store
        self.field_provider = field_provider
        self.applied_prefixes = {}
        layout = QVBoxLayout(self)
        header = QHBoxLayout()
        header.addStretch(1)
        self.manage_button = QPushButton("Vorlagen verwalten...")
        self.manage_button.clicked.connect(self.manage)
        header.addWidget(self.manage_button)
        layout.addLayout(header)
        self.buttons_layout = QGridLayout()
        layout.addLayout(self.buttons_layout)
        self.refresh()

    def refresh(self) -> None:
        while self.buttons_layout.count():
            item = self.buttons_layout.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        for index, template in enumerate(self.store.get_templates()):
            button = QPushButton(template["name"])
            button.clicked.connect(lambda checked=False, i=index: self.apply(i))
            self.buttons_layout.addWidget(button, index // 4, index % 4)

    def manage(self) -> None:
        dialog = TemplateManagerDialog(self.store.get_templates(), self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.store.save_templates(dialog.templates)
            self.refresh()
            self.templates_changed.emit()

    def apply(self, index: int) -> None:
        templates = self.store.get_templates()
        field = self.field_provider()
        if not 0 <= index < len(templates) or field is None or not field.isEnabled():
            return
        prefix = templates[index]["prefix"]
        current = field.text()
        previous = self.applied_prefixes.get(field, "")
        if previous and current.startswith(previous):
            current = current[len(previous):]
        field.setText(prefix + current)
        field.setCursorPosition(len(prefix))
        field.setFocus()
        self.applied_prefixes[field] = prefix

    def reset_field(self, field) -> None:
        self.applied_prefixes.pop(field, None)
