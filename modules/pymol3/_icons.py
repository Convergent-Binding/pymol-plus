# SPDX-License-Identifier: BSD-3-Clause
"""Resolution-independent QPainter vector icons for PyMOL+ panels."""

from __future__ import annotations

from collections.abc import Callable

import pymol.Qt
from pymol3 import _theme


QtCore = pymol.Qt.QtCore
"""QtCore module from PyMOL's active Qt binding."""

QtGui = pymol.Qt.QtGui
"""QtGui module from PyMOL's active Qt binding."""

IconDrawer = Callable[[QtGui.QPainter, QtCore.QRectF, object], None]
"""Callable rendering a vector icon inside a rectangle with a color."""


def _configure_stroke(
    painter: QtGui.QPainter,
    rectangle: QtCore.QRectF,
    color: object,
    stroke_scale: float = 0.095,
) -> QtGui.QColor:
  """Configures antialiasing and a rounded stroke pen scaled to ``rectangle``.

  Args:
    painter: Active Qt painter.
    rectangle: Target bounding box in logical coordinates.
    color: Token color string or ``QColor``.
    stroke_scale: Pen thickness as a fraction of min(width, height).

  Returns:
    Resolved ``QtGui.QColor``.
  """
  tmp_color = (
      color
      if isinstance(color, QtGui.QColor)
      else _theme.parse_color(str(color))
  )
  tmp_side = max(1.0, min(rectangle.width(), rectangle.height()))
  tmp_pen = QtGui.QPen(
      tmp_color,
      max(1.2, tmp_side * stroke_scale),
      QtCore.Qt.PenStyle.SolidLine,
      QtCore.Qt.PenCapStyle.RoundCap,
      QtCore.Qt.PenJoinStyle.RoundJoin,
  )
  painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
  painter.setPen(tmp_pen)
  painter.setBrush(QtCore.Qt.BrushStyle.NoBrush)
  return tmp_color


def _point(
    rectangle: QtCore.QRectF, fraction_x: float, fraction_y: float
) -> QtCore.QPointF:
  """Maps normalized ``[0, 1]`` fractions into ``rectangle`` coordinates.

  Args:
    rectangle: Target bounding box.
    fraction_x: Normalized horizontal offset.
    fraction_y: Normalized vertical offset.

  Returns:
    Scaled ``QPointF`` inside ``rectangle``.
  """
  return QtCore.QPointF(
      rectangle.left() + rectangle.width() * fraction_x,
      rectangle.top() + rectangle.height() * fraction_y,
  )


def draw_plus(
    painter: QtGui.QPainter,
    rectangle: QtCore.QRectF,
    color: object,
) -> None:
  """Draws a centered plus icon.

  Args:
    painter: Active Qt painter.
    rectangle: Target bounding box.
    color: Stroke color string or ``QColor``.
  """
  painter.save()
  _configure_stroke(painter, rectangle, color)
  painter.drawLine(
      _point(rectangle, 0.5, 0.22), _point(rectangle, 0.5, 0.78)
  )
  painter.drawLine(
      _point(rectangle, 0.22, 0.5), _point(rectangle, 0.78, 0.5)
  )
  painter.restore()


def draw_close(
    painter: QtGui.QPainter,
    rectangle: QtCore.QRectF,
    color: object,
) -> None:
  """Draws a crisp symmetrical cross icon.

  Args:
    painter: Active Qt painter.
    rectangle: Target bounding box.
    color: Stroke color string or ``QColor``.
  """
  painter.save()
  _configure_stroke(painter, rectangle, color)
  painter.drawLine(
      _point(rectangle, 0.26, 0.26), _point(rectangle, 0.74, 0.74)
  )
  painter.drawLine(
      _point(rectangle, 0.74, 0.26), _point(rectangle, 0.26, 0.74)
  )
  painter.restore()


def draw_refresh(
    painter: QtGui.QPainter,
    rectangle: QtCore.QRectF,
    color: object,
) -> None:
  """Draws a circular refresh/update arrow icon.

  Args:
    painter: Active Qt painter.
    rectangle: Target bounding box.
    color: Stroke color string or ``QColor``.
  """
  painter.save()
  _configure_stroke(painter, rectangle, color)
  tmp_arc_rect = QtCore.QRectF(
      rectangle.left() + rectangle.width() * 0.20,
      rectangle.top() + rectangle.height() * 0.20,
      rectangle.width() * 0.60,
      rectangle.height() * 0.60,
  )
  painter.drawArc(tmp_arc_rect, 40 * 16, 285 * 16)
  tmp_tip = _point(rectangle, 0.78, 0.34)
  painter.drawLine(tmp_tip, _point(rectangle, 0.78, 0.17))
  painter.drawLine(tmp_tip, _point(rectangle, 0.61, 0.34))
  painter.restore()


def draw_camera(
    painter: QtGui.QPainter,
    rectangle: QtCore.QRectF,
    color: object,
) -> None:
  """Draws a minimalist viewport/scene frame icon with focal circle.

  Args:
    painter: Active Qt painter.
    rectangle: Target bounding box.
    color: Stroke color string or ``QColor``.
  """
  painter.save()
  _configure_stroke(painter, rectangle, color, stroke_scale=0.085)
  tmp_body = QtCore.QRectF(
      rectangle.left() + rectangle.width() * 0.16,
      rectangle.top() + rectangle.height() * 0.24,
      rectangle.width() * 0.68,
      rectangle.height() * 0.52,
  )
  painter.drawRoundedRect(tmp_body, 3.0, 3.0)
  tmp_lens = QtCore.QRectF(
      rectangle.left() + rectangle.width() * 0.38,
      rectangle.top() + rectangle.height() * 0.38,
      rectangle.width() * 0.24,
      rectangle.height() * 0.24,
  )
  painter.drawEllipse(tmp_lens)
  painter.restore()


def draw_drag_grip(
    painter: QtGui.QPainter,
    rectangle: QtCore.QRectF,
    color: object,
) -> None:
  """Draws a vertical six-dot drag-reorder grip handle.

  Args:
    painter: Active Qt painter.
    rectangle: Target bounding box.
    color: Dot fill color string or ``QColor``.
  """
  painter.save()
  tmp_color = _configure_stroke(painter, rectangle, color)
  painter.setPen(QtCore.Qt.PenStyle.NoPen)
  painter.setBrush(tmp_color)
  tmp_radius = max(1.0, min(rectangle.width(), rectangle.height()) * 0.085)
  for tmp_row_fraction in (0.24, 0.50, 0.76):
    for tmp_column_fraction in (0.33, 0.67):
      painter.drawEllipse(
          _point(rectangle, tmp_column_fraction, tmp_row_fraction),
          tmp_radius,
          tmp_radius,
      )
  painter.restore()


def draw_float(
    painter: QtGui.QPainter,
    rectangle: QtCore.QRectF,
    color: object,
) -> None:
  """Draws a compact undock/float-window icon for dock headers.

  Args:
    painter: Active Qt painter.
    rectangle: Target bounding box.
    color: Stroke color string or ``QColor``.
  """
  painter.save()
  _configure_stroke(painter, rectangle, color, stroke_scale=0.085)
  tmp_back = QtCore.QRectF(
      rectangle.left() + rectangle.width() * 0.20,
      rectangle.top() + rectangle.height() * 0.32,
      rectangle.width() * 0.48,
      rectangle.height() * 0.48,
  )
  painter.drawRoundedRect(tmp_back, 1.8, 1.8)
  painter.drawPolyline(
      QtGui.QPolygonF(
          [
              _point(rectangle, 0.38, 0.22),
              _point(rectangle, 0.78, 0.22),
              _point(rectangle, 0.78, 0.62),
          ]
      )
  )
  painter.restore()


def draw_warning(
    painter: QtGui.QPainter,
    rectangle: QtCore.QRectF,
    color: object,
) -> None:
  """Draws a clean triangle warning icon for inline notice banners.

  Args:
    painter: Active Qt painter.
    rectangle: Target bounding box.
    color: Stroke color string or ``QColor``.
  """
  painter.save()
  _configure_stroke(painter, rectangle, color, stroke_scale=0.09)
  tmp_triangle = QtGui.QPolygonF(
      [
          _point(rectangle, 0.50, 0.18),
          _point(rectangle, 0.84, 0.80),
          _point(rectangle, 0.16, 0.80),
      ]
  )
  painter.drawPolygon(tmp_triangle)
  painter.drawLine(
      _point(rectangle, 0.50, 0.40), _point(rectangle, 0.50, 0.58)
  )
  painter.drawPoint(_point(rectangle, 0.50, 0.70))
  painter.restore()


def draw_play(
    painter: QtGui.QPainter,
    rectangle: QtCore.QRectF,
    color: object,
) -> None:
  """Draws a solid rounded play triangle for scene recall menu items.

  Args:
    painter: Active Qt painter.
    rectangle: Target bounding box.
    color: Fill and stroke color string or ``QColor``.
  """
  painter.save()
  tmp_color = _configure_stroke(painter, rectangle, color, stroke_scale=0.07)
  painter.setBrush(tmp_color)
  tmp_triangle = QtGui.QPolygonF(
      [
          _point(rectangle, 0.32, 0.22),
          _point(rectangle, 0.78, 0.50),
          _point(rectangle, 0.32, 0.78),
      ]
  )
  painter.drawPolygon(tmp_triangle)
  painter.restore()


def draw_rename(
    painter: QtGui.QPainter,
    rectangle: QtCore.QRectF,
    color: object,
) -> None:
  """Draws a minimal pencil icon for rename menu actions.

  Args:
    painter: Active Qt painter.
    rectangle: Target bounding box.
    color: Stroke color string or ``QColor``.
  """
  painter.save()
  _configure_stroke(painter, rectangle, color, stroke_scale=0.085)
  tmp_shaft = QtGui.QPolygonF(
      [
          _point(rectangle, 0.22, 0.78),
          _point(rectangle, 0.26, 0.60),
          _point(rectangle, 0.66, 0.20),
          _point(rectangle, 0.80, 0.34),
          _point(rectangle, 0.40, 0.74),
      ]
  )
  painter.drawPolygon(tmp_shaft)
  painter.restore()


def draw_trash(
    painter: QtGui.QPainter,
    rectangle: QtCore.QRectF,
    color: object,
) -> None:
  """Draws a clean minimal trash bin icon for delete menu actions.

  Args:
    painter: Active Qt painter.
    rectangle: Target bounding box.
    color: Stroke color string or ``QColor``.
  """
  painter.save()
  _configure_stroke(painter, rectangle, color, stroke_scale=0.085)
  painter.drawLine(
      _point(rectangle, 0.22, 0.28), _point(rectangle, 0.78, 0.28)
  )
  painter.drawLine(
      _point(rectangle, 0.38, 0.18), _point(rectangle, 0.62, 0.18)
  )
  tmp_bucket = QtGui.QPolygonF(
      [
          _point(rectangle, 0.28, 0.28),
          _point(rectangle, 0.33, 0.82),
          _point(rectangle, 0.67, 0.82),
          _point(rectangle, 0.72, 0.28),
      ]
  )
  painter.drawPolyline(tmp_bucket)
  painter.drawLine(
      _point(rectangle, 0.44, 0.42), _point(rectangle, 0.44, 0.68)
  )
  painter.drawLine(
      _point(rectangle, 0.56, 0.42), _point(rectangle, 0.56, 0.68)
  )
  painter.restore()


def make_icon(
    drawer: IconDrawer,
    size: int,
    color: object,
    device_pixel_ratio: float = 2.0,
) -> QtGui.QIcon:
  """Renders a drawer into a crisp HiDPI ``QIcon``.

  Args:
    drawer: Drawing callback accepting ``(painter, rect, color)``.
    size: Logical icon size in pixels (square).
    color: Icon color token string or ``QColor``.
    device_pixel_ratio: Pixel scale used for sharp HiDPI pixmaps.

  Returns:
    ``QtGui.QIcon`` containing the rendered pixmap.
  """
  tmp_scale = max(1.0, float(device_pixel_ratio))
  tmp_pixels = max(1, round(size * tmp_scale))
  tmp_pixmap = QtGui.QPixmap(tmp_pixels, tmp_pixels)
  tmp_pixmap.fill(QtCore.Qt.GlobalColor.transparent)
  tmp_pixmap.setDevicePixelRatio(tmp_scale)
  tmp_painter = QtGui.QPainter(tmp_pixmap)
  try:
    drawer(
        tmp_painter,
        QtCore.QRectF(0.0, 0.0, float(size), float(size)),
        color,
    )
  finally:
    tmp_painter.end()
  return QtGui.QIcon(tmp_pixmap)
