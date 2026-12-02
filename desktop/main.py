import sys
from PySide6.QtWidgets import QApplication, QLabel, QMainWindow, QVBoxLayout, QWidget

from local_storage.database import initialize_database


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("RetailSense — POS")
        self.resize(1100, 720)

        heading = QLabel("RetailSense")
        heading.setStyleSheet("font-size: 28px; font-weight: 600;")
        status = QLabel(
            "Local database initialized. Next milestone: product management and billing."
        )

        layout = QVBoxLayout()
        layout.addWidget(heading)
        layout.addWidget(status)
        layout.addStretch(1)

        container = QWidget()
        container.setLayout(layout)
        self.setCentralWidget(container)


def main() -> int:
    initialize_database()
    app = QApplication(sys.argv)
    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
