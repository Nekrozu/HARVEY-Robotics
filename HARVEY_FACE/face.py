import sys
import random

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QPainter, QColor, QPen
from PySide6.QtWidgets import QApplication, QWidget


class HarveyFace(QWidget):

    def __init__(self):
        super().__init__()

        self.setWindowTitle("HARVEY Face")
        self.setFixedSize(1024, 600)

        self.blinking = False

        self.schedule_blink()


    def schedule_blink(self):

        delay = random.randint(2000, 5000)

        QTimer.singleShot(
            delay,
            self.start_blink
        )


    def start_blink(self):

        self.blinking = True

        self.update()

        QTimer.singleShot(
            150,
            self.end_blink
        )


    def end_blink(self):

        self.blinking = False

        self.update()

        self.schedule_blink()


    def paintEvent(self, event):

        painter = QPainter(self)

        painter.setRenderHint(
            QPainter.Antialiasing
        )

        # Background
        painter.fillRect(
            self.rect(),
            QColor(10, 10, 15)
        )


        # ----------------------------------------
        # Eyes
        # ----------------------------------------

        eye_color = QColor(
            100,
            220,
            255
        )

        painter.setBrush(eye_color)

        painter.setPen(Qt.NoPen)


        left_eye_x = 250
        right_eye_x = 650

        eye_y = 190

        eye_width = 125


        if self.blinking:

            eye_height = 12
            eye_y = 245

        else:

            eye_height = 110


        painter.drawRoundedRect(
            left_eye_x,
            eye_y,
            eye_width,
            eye_height,
            40,
            40
        )

        painter.drawRoundedRect(
            right_eye_x,
            eye_y,
            eye_width,
            eye_height,
            40,
            40
        )


        # ----------------------------------------
        # Mouth
        # ----------------------------------------

        mouth_pen = QPen(
            eye_color,
            12
        )

        mouth_pen.setCapStyle(
            Qt.RoundCap
        )

        painter.setPen(mouth_pen)

        painter.drawLine(
            455,
            410,
            570,
            410
        )


    def keyPressEvent(self, event):

        if event.key() == Qt.Key_Escape:

            self.close()


app = QApplication(sys.argv)

face = HarveyFace()

face.show()

sys.exit(app.exec())
