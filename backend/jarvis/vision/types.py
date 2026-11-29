from dataclasses import dataclass


@dataclass
class Detection:
    cls: str
    conf: float
    bbox: tuple[float, float, float, float]  # x1, y1, x2, y2 in image pixels
    detail: str = ""  # exact model / markings when known, e.g. "1602 LCD with I2C backpack"
