# SPDX-License-Identifier: BSD-3-Clause
"""Tests for PyMOL+ Scenes panel theming, vector icons, and modern cards."""

from __future__ import annotations

import dataclasses
import os
import re
import subprocess
import sys

from ..pymol3_ui import qt_binding


qt = qt_binding.import_qt()
"""The Qt binding PyMOL found."""


def _relative_luminance(color: qt.QtGui.QColor) -> float:
  """Computes WCAG relative luminance for an sRGB color.

  Args:
    color: Input Qt color.

  Returns:
    Relative luminance in ``[0.0, 1.0]``.
  """
  tmp_channels = []
  for tmp_channel in (color.redF(), color.greenF(), color.blueF()):
    if tmp_channel <= 0.03928:
      tmp_channels.append(tmp_channel / 12.92)
    else:
      tmp_channels.append(((tmp_channel + 0.055) / 1.055) ** 2.4)
  return (
      0.2126 * tmp_channels[0]
      + 0.7152 * tmp_channels[1]
      + 0.0722 * tmp_channels[2]
  )


def _contrast_ratio(
    first: qt.QtGui.QColor, second: qt.QtGui.QColor
) -> float:
  """Computes the WCAG contrast ratio between two opaque colors.

  Args:
    first: Foreground color.
    second: Background color.

  Returns:
    Contrast ratio >= 1.0.
  """
  tmp_bright = max(_relative_luminance(first), _relative_luminance(second))
  tmp_dark = min(_relative_luminance(first), _relative_luminance(second))
  return (tmp_bright + 0.05) / (tmp_dark + 0.05)


def test_theme_import_needs_no_qt_binding():
  """Importing pymol3._theme loads no Qt binding in a fresh interpreter."""
  tmp_environment = dict(os.environ)
  tmp_environment["PYTHONPATH"] = os.pathsep.join(sys.path)
  tmp_result = subprocess.run(
      [
          sys.executable,
          "-c",
          "import sys, pymol3._theme; "
          "sys.exit(any(name == 'pymol.Qt' or name.split('.')[0] in "
          "('PySide6', 'PyQt5', 'PyQt6', 'shiboken6') "
          "for name in sys.modules))",
      ],
      env=tmp_environment,
      capture_output=True,
      text=True,
      check=False,
  )
  assert tmp_result.returncode == 0, tmp_result.stderr


def test_palette_tokens_are_valid_colors_for_dark_and_light():
  """Dark and Light palettes define valid colors with accessible contrast."""
  from pymol3 import _theme

  for tmp_palette in (_theme.DARK_PALETTE, _theme.LIGHT_PALETTE):
    for tmp_field in dataclasses.fields(tmp_palette):
      tmp_value = getattr(tmp_palette, tmp_field.name)
      tmp_color = _theme.parse_color(tmp_value)
      assert tmp_color.isValid(), tmp_field.name

    tmp_primary = qt.QtGui.QColor(tmp_palette.text_primary)
    tmp_card = qt.QtGui.QColor(tmp_palette.surface_card)
    assert _contrast_ratio(tmp_primary, tmp_card) >= 4.5


def test_detect_color_scheme_maps_qt_scheme_and_falls_back_to_light():
  """OS color scheme mapping handles Dark, Light, Unknown, and legacy Qt."""
  from pymol3 import _theme

  class _FakeSignal:
    """Minimal Qt-like signal stub for connection tests."""

    def __init__(self) -> None:
      """Initializes an empty subscriber list."""
      self.callbacks = []
      """Connected callback list."""

    def connect(self, callback) -> None:
      """Appends a callback to the signal's subscriber list.

      Args:
        callback: Slot function invoked on scheme changes.
      """
      self.callbacks.append(callback)

  class _FakeHints:
    """Minimal QStyleHints stub."""

    def __init__(self, scheme, include_method: bool = True) -> None:
      """Stores configured scheme value.

      Args:
        scheme: Qt scheme value to report.
        include_method: Whether ``colorScheme`` exists on this stub.
      """
      self._scheme = scheme
      """Returned Qt color scheme."""
      self.colorSchemeChanged = _FakeSignal()
      """Signal stub."""
      if include_method:
        self.colorScheme = lambda: self._scheme
        """Optional ``colorScheme`` getter matching Qt 6.5+ API."""

  class _FakeApplication:
    """Minimal QApplication stub."""

    def __init__(self, hints) -> None:
      """Stores styleHints return object.

      Args:
        hints: Hints stub or None.
      """
      self._hints = hints
      """Configured hints object."""

    def styleHints(self):
      """Returns the configured style hints stub.

      Returns:
        Configured hints object or None.
      """
      return self._hints

  tmp_enum = getattr(qt.QtCore.Qt, "ColorScheme", None)
  tmp_dark_member = getattr(tmp_enum, "Dark", 2)
  tmp_light_member = getattr(tmp_enum, "Light", 1)
  tmp_unknown_member = getattr(tmp_enum, "Unknown", 0)

  assert (
      _theme.detect_color_scheme(_FakeApplication(_FakeHints(tmp_dark_member)))
      == _theme.DARK
  )
  assert (
      _theme.detect_color_scheme(_FakeApplication(_FakeHints(tmp_light_member)))
      == _theme.LIGHT
  )
  assert (
      _theme.detect_color_scheme(
          _FakeApplication(_FakeHints(tmp_unknown_member))
      )
      == _theme.LIGHT
  )
  assert (
      _theme.detect_color_scheme(
          _FakeApplication(_FakeHints(None, include_method=False))
      )
      == _theme.LIGHT
  )
  assert _theme.detect_color_scheme(_FakeApplication(None)) == _theme.LIGHT


def test_scoped_stylesheets_never_use_unscoped_global_selectors():
  """Generated QSS strictly scopes every rule to Scenes panel ids."""
  from pymol3 import _theme

  for tmp_palette in (_theme.DARK_PALETTE, _theme.LIGHT_PALETTE):
    tmp_panel_css = _theme.build_scenes_panel_stylesheet(tmp_palette)
    tmp_menu_css = _theme.build_context_menu_stylesheet(tmp_palette)
    for tmp_stylesheet, tmp_prefix in (
        (tmp_panel_css, "#pymol3_panel_scenes"),
        (tmp_menu_css, "#scenes_context_menu"),
    ):
      tmp_selectors = re.findall(r"([^{}]+)\{", tmp_stylesheet)
      assert tmp_selectors
      for tmp_raw_selector in tmp_selectors:
        for tmp_part in tmp_raw_selector.split(","):
          tmp_cleaned = tmp_part.strip()
          if tmp_cleaned:
            assert tmp_cleaned.startswith(tmp_prefix), tmp_cleaned


def _count_opaque_pixels(image: qt.QtGui.QImage) -> int:
  """Counts pixels with non-zero alpha inside ``image``.

  Args:
    image: Rendered Qt image.

  Returns:
    Number of pixels whose alpha channel exceeds zero.
  """
  tmp_count = 0
  for tmp_y in range(image.height()):
    for tmp_x in range(image.width()):
      if image.pixelColor(tmp_x, tmp_y).alpha() > 0:
        tmp_count += 1
  return tmp_count


def test_vector_icon_drawers_render_non_empty_antialiased_pixmaps():
  """Every QPainter vector drawer renders crisp strokes in both DPR scales."""
  from pymol3 import _icons

  tmp_drawers = (
      _icons.draw_plus,
      _icons.draw_refresh,
      _icons.draw_close,
      _icons.draw_trash,
      _icons.draw_camera,
      _icons.draw_drag_grip,
      _icons.draw_float,
      _icons.draw_warning,
      _icons.draw_play,
      _icons.draw_rename,
  )
  for tmp_scale in (1.0, 2.0):
    tmp_pixels = round(16 * tmp_scale)
    for tmp_drawer in tmp_drawers:
      tmp_image = qt.QtGui.QImage(
          tmp_pixels,
          tmp_pixels,
          qt.QtGui.QImage.Format.Format_ARGB32_Premultiplied,
      )
      tmp_image.setDevicePixelRatio(tmp_scale)
      tmp_image.fill(qt.QtCore.Qt.GlobalColor.transparent)
      tmp_painter = qt.QtGui.QPainter(tmp_image)
      try:
        tmp_drawer(
            tmp_painter,
            qt.QtCore.QRectF(0.0, 0.0, 16.0, 16.0),
            "#8F85FF",
        )
      finally:
        tmp_painter.end()
      assert _count_opaque_pixels(tmp_image) > 0, tmp_drawer.__name__


def test_make_icon_produces_valid_qicon_at_requested_size(scene_window):
  """make_icon creates non-null multi-DPI QIcon instances for buttons/menus.

  Args:
    scene_window: Main window fixture ensuring an active ``QApplication``.
  """
  from pymol3 import _icons

  assert scene_window is not None
  tmp_icon = _icons.make_icon(_icons.draw_plus, 16, "#FFFFFF")
  assert not tmp_icon.isNull()
  tmp_pixmap = tmp_icon.pixmap(16, 16)
  assert not tmp_pixmap.isNull()
  assert _count_opaque_pixels(tmp_pixmap.toImage()) > 0

