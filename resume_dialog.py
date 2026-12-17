"""Choice dialog for existing local processing state."""

from PySide6.QtWidgets import QMessageBox


def choose_existing_run(parent, detail: str) -> str:
    dialog = QMessageBox(parent)
    dialog.setIcon(QMessageBox.Icon.Question)
    dialog.setWindowTitle("Vorgang gefunden")
    dialog.setText("Für diesen Ordner wurde bereits ein Verarbeitungsvorgang gefunden.")
    dialog.setInformativeText(detail)
    resume = dialog.addButton("Vorgang fortsetzen", QMessageBox.ButtonRole.AcceptRole)
    new = dialog.addButton("Neuen Vorgang starten", QMessageBox.ButtonRole.DestructiveRole)
    reset = dialog.addButton("Vorgang zurücksetzen", QMessageBox.ButtonRole.ActionRole)
    dialog.addButton(QMessageBox.StandardButton.Cancel)
    dialog.setDefaultButton(resume)
    dialog.exec()
    clicked = dialog.clickedButton()
    if clicked is resume:
        return "resume"
    if clicked is new:
        return "new"
    if clicked is reset:
        return "reset"
    return "cancel"
