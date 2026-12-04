# SPDX-License-Identifier: BSD-3-Clause
"""Tests for PyMOL+ Scenes panel theming, vector icons, and modern cards."""

from __future__ import annotations

import dataclasses
import os
import re
import subprocess
import sys

import pymol
import pymol.cmd
from pymol3 import _icons
from pymol3 import _scenes_panel
from pymol3 import _theme
from pymol3 import scenes
from pymol3 import ui
from tests.pymol3_ui import qt_binding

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


def _mouse_event(
    view,
    event_type,
    point,
    button=qt.QtCore.Qt.MouseButton.NoButton,
    buttons=None,
    modifiers=qt.QtCore.Qt.KeyboardModifier.NoModifier,
):
  """Constructs a viewport-relative ``QMouseEvent`` for list-view tests.

  Args:
    view: Target list view whose viewport maps global coordinates.
    event_type: Qt mouse event type.
    point: Viewport-local integer ``QPoint``.
    button: Triggering Qt mouse button.
    buttons: Held button mask; defaults to ``button``.
    modifiers: Active Qt keyboard modifiers.

  Returns:
    Constructed ``QMouseEvent``.
  """
  tmp_held = button if buttons is None else buttons
  return qt.QtGui.QMouseEvent(
      event_type,
      qt.QtCore.QPointF(point),
      qt.QtCore.QPointF(view.viewport().mapToGlobal(point)),
      button,
      tmp_held,
      modifiers,
  )


def _left_click(view, point) -> None:
  """Sends a left mouse press and release at viewport coordinate ``point``.

  Args:
    view: Target list view.
    point: Viewport-local integer ``QPoint``.
  """
  tmp_left = qt.QtCore.Qt.MouseButton.LeftButton
  view.mousePressEvent(
      _mouse_event(
          view,
          qt.QtCore.QEvent.Type.MouseButtonPress,
          point,
          button=tmp_left,
      )
  )
  view.mouseReleaseEvent(
      _mouse_event(
          view,
          qt.QtCore.QEvent.Type.MouseButtonRelease,
          point,
          button=tmp_left,
          buttons=qt.QtCore.Qt.MouseButton.NoButton,
      )
  )


def _assert_transparent_corners(image) -> None:
  """Verifies all four corners of a rounded translucent widget are alpha 0.

  Args:
    image: Captured ``QImage`` of a rounded popup widget.
  """
  for tmp_corner_x, tmp_corner_y in (
      (0, 0),
      (image.width() - 1, 0),
      (0, image.height() - 1),
      (image.width() - 1, image.height() - 1),
  ):
    assert image.pixelColor(tmp_corner_x, tmp_corner_y).alpha() == 0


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

  tmp_hints = _FakeHints(tmp_light_member)
  tmp_application = _FakeApplication(tmp_hints)
  tmp_observed_schemes = []
  assert _theme.connect_scheme_changed(
      tmp_observed_schemes.append, application=tmp_application
  )
  assert len(tmp_hints.colorSchemeChanged.callbacks) == 1
  tmp_hints._scheme = tmp_dark_member
  tmp_hints.colorSchemeChanged.callbacks[0](tmp_dark_member)
  assert tmp_observed_schemes == [_theme.DARK]


def test_scoped_stylesheets_never_use_unscoped_global_selectors():
  """Generated QSS strictly scopes every rule to Scenes panel ids."""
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


def test_brand_accent_is_crimson_with_accessible_contrast():
  """Primary brand accent is #9B0034 with accessible card/header contrast."""
  for tmp_palette in (_theme.DARK_PALETTE, _theme.LIGHT_PALETTE):
    assert tmp_palette.accent == "#9B0034"
    tmp_on_accent = qt.QtGui.QColor(tmp_palette.text_on_accent)
    tmp_accent = qt.QtGui.QColor(tmp_palette.accent)
    tmp_accent_text = qt.QtGui.QColor(tmp_palette.accent_text)
    tmp_card = qt.QtGui.QColor(tmp_palette.surface_card)
    tmp_header = qt.QtGui.QColor(tmp_palette.surface_header)
    assert _contrast_ratio(tmp_on_accent, tmp_accent) >= 4.5
    assert _contrast_ratio(tmp_accent_text, tmp_card) >= 4.5
    assert _contrast_ratio(tmp_accent_text, tmp_header) >= 4.5


def test_stylesheets_use_integer_pixel_metrics_and_matched_button_heights():
  """Scoped stylesheets blend the header seamlessly and align button sizes."""
  for tmp_palette in (_theme.DARK_PALETTE, _theme.LIGHT_PALETTE):
    assert tmp_palette.surface_header == tmp_palette.surface_panel
    tmp_panel_css = _theme.build_scenes_panel_stylesheet(tmp_palette)
    assert re.search(r"\d+\.\d+px", tmp_panel_css) is None
    assert "height: 26px;" in tmp_panel_css
    assert "border: 1px solid" in tmp_panel_css
    assert "#scenes_update_button" not in tmp_panel_css
    assert tmp_palette.accent_text in tmp_panel_css
    tmp_header_match = re.search(
        r"#pymol3_panel_scenes QWidget#scenes_title_bar\s*\{([^}]*)\}",
        tmp_panel_css,
    )
    assert tmp_header_match is not None
    tmp_header_block = tmp_header_match.group(1)
    assert "border: none;" in tmp_header_block
    assert "border-bottom" not in tmp_header_block
    tmp_tooltip_match = re.search(
        r"#pymol3_panel_scenes QToolTip\s*\{([^}]*)\}",
        tmp_panel_css,
    )
    assert tmp_tooltip_match is not None
    assert "border-radius: 6px;" in tmp_tooltip_match.group(1)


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
  tmp_drawers = (
      _icons.draw_plus,
      _icons.draw_refresh,
      _icons.draw_close,
      _icons.draw_trash,
      _icons.draw_camera,
      _icons.draw_drag_grip,
      _icons.draw_warning,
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
            "#9B0034",
        )
      finally:
        tmp_painter.end()
      assert _count_opaque_pixels(tmp_image) > 0, tmp_drawer.__name__


def test_make_icon_produces_valid_qicon_at_requested_size(scene_window):
  """make_icon creates non-null multi-DPI QIcon instances for buttons/menus.

  Args:
    scene_window: Main window fixture ensuring an active ``QApplication``.
  """
  assert scene_window is not None
  tmp_icon = _icons.make_icon(_icons.draw_plus, 16, "#FFFFFF")
  assert not tmp_icon.isNull()
  tmp_pixmap = tmp_icon.pixmap(16, 16)
  assert not tmp_pixmap.isNull()
  assert _count_opaque_pixels(tmp_pixmap.toImage()) > 0


def test_make_icon_scales_crisply_across_all_device_pixel_ratios(scene_window):
  """Vector QIconEngine renders exact physical dimensions across all DPRs.

  Args:
    scene_window: Main window fixture ensuring an active ``QApplication``.
  """
  assert scene_window is not None
  tmp_icon = _icons.make_icon(_icons.draw_refresh, 16, "#9B0034")
  for tmp_scale in (1.0, 1.25, 1.5, 1.75, 2.0, 3.0):
    tmp_pixmap = tmp_icon.pixmap(qt.QtCore.QSize(16, 16), tmp_scale)
    tmp_expected_pixels = round(16 * tmp_scale)
    assert tmp_pixmap.width() == tmp_expected_pixels
    assert tmp_pixmap.height() == tmp_expected_pixels
    assert _count_opaque_pixels(tmp_pixmap.toImage()) > 0

  tmp_normal = tmp_icon.pixmap(
      qt.QtCore.QSize(16, 16), 2.0, qt.QtGui.QIcon.Mode.Normal
  ).toImage()
  tmp_disabled = tmp_icon.pixmap(
      qt.QtCore.QSize(16, 16), 2.0, qt.QtGui.QIcon.Mode.Disabled
  ).toImage()
  tmp_normal_alpha = max(
      tmp_normal.pixelColor(tmp_x, tmp_y).alpha()
      for tmp_x in range(tmp_normal.width())
      for tmp_y in range(tmp_normal.height())
  )
  tmp_disabled_alpha = max(
      tmp_disabled.pixelColor(tmp_x, tmp_y).alpha()
      for tmp_x in range(tmp_disabled.width())
      for tmp_y in range(tmp_disabled.height())
  )
  assert 0 < tmp_disabled_alpha < tmp_normal_alpha


def _sample_png_bytes(color_name: str = "#336699") -> bytes:
  """Builds valid 220x124 PNG bytes for delegate paint tests.

  Args:
    color_name: Fill color name or hex code.

  Returns:
    Encoded PNG bytes.
  """
  tmp_image = qt.QtGui.QImage(
      220, 124, qt.QtGui.QImage.Format.Format_RGBA8888
  )
  tmp_image.fill(qt.QtGui.QColor(color_name))
  tmp_buffer = qt.QtCore.QBuffer()
  tmp_buffer.open(qt.QtCore.QIODevice.OpenModeFlag.WriteOnly)
  tmp_image.save(tmp_buffer, "PNG")
  return bytes(tmp_buffer.data())


def test_delegate_card_geometry_and_non_overlapping_rects(scene_window):
  """Card geometry lays out thumbnail, text, editor, and action pills cleanly.

  Args:
    scene_window: Main window fixture ensuring an active ``QApplication``.
  """
  assert scene_window is not None
  tmp_delegate = _scenes_panel._SceneItemDelegate()
  tmp_row_rectangle = qt.QtCore.QRect(0, 0, 440, _scenes_panel.ROW_HEIGHT)

  tmp_card = tmp_delegate.card_rect(tmp_row_rectangle)
  tmp_thumbnail = tmp_delegate.thumbnail_rect(tmp_row_rectangle)
  tmp_text = tmp_delegate.text_rect(tmp_row_rectangle)
  tmp_editor = tmp_delegate.editor_rect(tmp_row_rectangle)
  tmp_rename = tmp_delegate.rename_button_rect(tmp_row_rectangle)
  tmp_update = tmp_delegate.update_button_rect(tmp_row_rectangle)
  tmp_delete = tmp_delegate.delete_button_rect(tmp_row_rectangle)
  tmp_drag = tmp_delegate.drag_handle_rect(tmp_row_rectangle)

  assert tmp_card.height() < tmp_row_rectangle.height()
  assert tmp_thumbnail.size() == qt.QtCore.QSize(160, 90)
  assert tmp_drag.left() == tmp_card.left() + 6
  assert tmp_thumbnail.left() == tmp_drag.right() + 6
  assert tmp_card.contains(tmp_thumbnail)
  assert tmp_card.contains(tmp_text)
  assert tmp_card.contains(tmp_editor)
  assert tmp_card.contains(tmp_rename)
  assert tmp_card.contains(tmp_update)
  assert tmp_card.contains(tmp_delete)
  assert tmp_card.contains(tmp_drag)

  assert not tmp_thumbnail.intersects(tmp_text)
  assert not tmp_thumbnail.intersects(tmp_drag)
  assert not tmp_text.intersects(tmp_drag)
  assert tmp_drag.right() < tmp_thumbnail.left()
  assert tmp_delete.left() - tmp_drag.right() > 200
  assert not tmp_drag.intersects(tmp_update)
  assert not tmp_drag.intersects(tmp_rename)
  assert not tmp_drag.intersects(tmp_delete)
  assert tmp_update.left() < tmp_rename.left() < tmp_delete.left()
  assert not tmp_update.intersects(tmp_rename)
  assert not tmp_rename.intersects(tmp_delete)
  assert not tmp_update.intersects(tmp_delete)
  assert tmp_editor.height() == _scenes_panel.EDITOR_HEIGHT
  assert tmp_row_rectangle.center().x() < tmp_update.left()


def test_delegate_paints_all_states_in_dark_and_light_modes(scene_window):
  """Delegate renders distinct card visuals across states and DPR scales.

  Args:
    scene_window: Main window fixture ensuring an active ``QApplication``.
  """
  assert scene_window is not None
  tmp_model = _scenes_panel._ScenesListModel()
  tmp_pixmap = _scenes_panel.pixmap_from_png(_sample_png_bytes("#4477AA"))
  assert tmp_pixmap is not None
  tmp_model.set_entries(
      [
          _scenes_panel._SceneEntry(
              name="Active site",
              pixmap=tmp_pixmap,
              message="Key hydrogen bonds",
          ),
          _scenes_panel._SceneEntry(
              name="Overview",
              pixmap=None,
              message="",
          ),
      ],
      current_name="Active site",
  )
  tmp_delegate = _scenes_panel._SceneItemDelegate()

  def _render_row(
      row_index: int,
      selected: bool = False,
      hovered: bool = False,
      hovered_action: str | None = None,
      dragged: bool = False,
      scale: float = 1.0,
  ) -> qt.QtGui.QImage:
    """Renders a single row into an image with the requested states.

    Args:
      row_index: Row to render.
      selected: Whether Qt selection flag is set.
      hovered: Whether row is currently hovered.
      hovered_action: Hovered action button key, if any.
      dragged: Whether row is currently being dragged.
      scale: Device pixel ratio for HiDPI verification.

    Returns:
      Rendered ``QImage``.
    """
    tmp_width = 264
    tmp_height = _scenes_panel.ROW_HEIGHT
    tmp_canvas = qt.QtGui.QImage(
        round(tmp_width * scale),
        round(tmp_height * scale),
        qt.QtGui.QImage.Format.Format_ARGB32_Premultiplied,
    )
    tmp_canvas.setDevicePixelRatio(scale)
    tmp_canvas.fill(qt.QtCore.Qt.GlobalColor.transparent)
    tmp_option = qt.QtWidgets.QStyleOptionViewItem()
    tmp_option.rect = qt.QtCore.QRect(0, 0, tmp_width, tmp_height)
    tmp_option.state = qt.QtWidgets.QStyle.StateFlag.State_Enabled
    if selected:
      tmp_option.state |= qt.QtWidgets.QStyle.StateFlag.State_Selected
    tmp_delegate.set_hover_state(row_index if hovered else -1, hovered_action)
    tmp_delegate.set_dragged_row(row_index if dragged else -1)
    tmp_painter = qt.QtGui.QPainter(tmp_canvas)
    try:
      tmp_delegate.paint(tmp_painter, tmp_option, tmp_model.index(row_index, 0))
    finally:
      tmp_painter.end()
    return tmp_canvas

  for tmp_palette in (_theme.DARK_PALETTE, _theme.LIGHT_PALETTE):
    tmp_delegate.set_palette(tmp_palette)
    tmp_active_image = _render_row(0, scale=2.0)
    tmp_fractional_image = _render_row(0, scale=1.5)
    tmp_resting_image = _render_row(1, scale=2.0)
    tmp_selected_image = _render_row(1, selected=True)
    tmp_active_selected_image = _render_row(0, selected=True)
    tmp_hover_rename_image = _render_row(
        1, hovered=True, hovered_action="rename"
    )
    tmp_hover_update_image = _render_row(
        1, hovered=True, hovered_action="update"
    )
    tmp_hover_delete_image = _render_row(
        1, hovered=True, hovered_action="delete"
    )
    tmp_dragged_image = _render_row(0, dragged=True)

    assert _count_opaque_pixels(tmp_active_image) > 0
    assert _count_opaque_pixels(tmp_fractional_image) > 0
    assert tmp_active_image != tmp_resting_image
    assert tmp_selected_image != tmp_resting_image
    assert tmp_active_selected_image != tmp_selected_image
    assert tmp_hover_rename_image != tmp_hover_update_image
    assert tmp_hover_update_image != tmp_hover_delete_image
    assert tmp_dragged_image != tmp_active_image

  tmp_delegate._scaled_cache.clear()
  for tmp_width in range(
      1, _scenes_panel.MAX_SCALED_CACHE_ENTRIES + 5
  ):
    tmp_delegate._scaled_thumbnail(
        tmp_pixmap, qt.QtCore.QSize(tmp_width, 90), 1.5
    )
  assert (
      len(tmp_delegate._scaled_cache)
      <= _scenes_panel.MAX_SCALED_CACHE_ENTRIES
  )
  tmp_null_pixmap = qt.QtGui.QPixmap()
  assert tmp_delegate._scaled_thumbnail(
      tmp_null_pixmap, qt.QtCore.QSize(160, 90), 1.0
  ).isNull()


def test_inline_editor_geometry_is_compact_and_styled(scene_window):
  """F2 inline rename creates a compact #scenes_inline_editor on line one.

  Args:
    scene_window: Main window fixture wired to PyMOL.
  """
  pymol.cmd.scene("001", "store")
  scenes.start(scene_window)
  scenes.ready(scene_window)
  tmp_widget = ui.get_dock_panel(scenes.PANEL_ID).dock_widget.widget()
  tmp_view = tmp_widget.list_view
  tmp_view.resize(260, 240)
  qt.QtWidgets.QApplication.processEvents()

  tmp_view.setCurrentIndex(tmp_view.model().index(0, 0))
  tmp_press = qt.QtGui.QKeyEvent(
      qt.QtCore.QEvent.Type.KeyPress,
      int(qt.QtCore.Qt.Key.Key_F2),
      qt.QtCore.Qt.KeyboardModifier.NoModifier,
  )
  qt.QtWidgets.QApplication.sendEvent(tmp_view, tmp_press)
  assert tmp_view.state() == qt.QtWidgets.QAbstractItemView.State.EditingState
  tmp_editor = tmp_view.findChild(qt.QtWidgets.QLineEdit)
  assert tmp_editor is not None
  assert tmp_editor.objectName() == "scenes_inline_editor"
  assert tmp_editor.height() <= _scenes_panel.EDITOR_HEIGHT + 2


def test_row_inline_update_button_updates_without_recalling(
    scene_window, monkeypatch
):
  """Clicking row Update refreshes that scene and message without recalling.

  Args:
    scene_window: Main window fixture wired to PyMOL.
    monkeypatch: Spies on ``cmd.scene`` calls.
  """
  pymol.cmd.pseudoatom("mol", pos=[0.0, 0.0, 0.0])
  pymol.cmd.scene("001", "store", message="Keep alpha")
  pymol.cmd.turn("y", 45)
  pymol.cmd.scene("002", "store", message="Beta")
  tmp_screen_view = pymol.cmd.get_view()

  scenes.start(scene_window)
  scenes.ready(scene_window)
  tmp_widget = ui.get_dock_panel(scenes.PANEL_ID).dock_widget.widget()
  tmp_view = tmp_widget.list_view
  tmp_view.resize(260, 260)
  qt.QtWidgets.QApplication.processEvents()

  tmp_calls = []
  tmp_real_scene = pymol.cmd.scene

  def tmp_spy_scene(*args, **kwargs):
    """Records ``cmd.scene`` invocations while forwarding to PyMOL.

    Args:
      *args: Positional command arguments.
      **kwargs: Keyword command arguments.

    Returns:
      Result of ``pymol.cmd.scene``.
    """
    tmp_calls.append((args, kwargs))
    return tmp_real_scene(*args, **kwargs)

  monkeypatch.setattr(pymol.cmd, "scene", tmp_spy_scene)

  tmp_first_index = tmp_view.model().index(0, 0)
  tmp_update_rectangle = tmp_view.itemDelegate().update_button_rect(
      tmp_view.visualRect(tmp_first_index)
  )
  _left_click(tmp_view, tmp_update_rectangle.center())

  assert len(tmp_calls) == 1
  assert tmp_calls[0][0] == ("001", "update")
  assert pymol.cmd.get_scene_message("001") == "Keep alpha"
  pymol.cmd.scene("002", "recall", animate=0)
  pymol.cmd.scene("001", "recall", animate=0)
  assert abs(pymol.cmd.get_view()[0] - tmp_screen_view[0]) < 1e-4


def test_hover_tracking_updates_delegate_state_and_clears_on_leave(
    scene_window,
):
  """Pointer moves track row/action hover state and clear cleanly on leave.

  Args:
    scene_window: Main window fixture wired to PyMOL.
  """
  pymol.cmd.scene("001", "store")
  scenes.start(scene_window)
  scenes.ready(scene_window)
  tmp_widget = ui.get_dock_panel(scenes.PANEL_ID).dock_widget.widget()
  tmp_view = tmp_widget.list_view
  tmp_delegate = tmp_view.itemDelegate()
  tmp_view.resize(360, 240)
  qt.QtWidgets.QApplication.processEvents()

  tmp_row_rectangle = tmp_view.visualRect(tmp_view.model().index(0, 0))
  for tmp_target, tmp_expected_action in (
      (tmp_row_rectangle.center(), None),
      (tmp_delegate.rename_button_rect(tmp_row_rectangle).center(), "rename"),
      (tmp_delegate.update_button_rect(tmp_row_rectangle).center(), "update"),
      (tmp_delegate.delete_button_rect(tmp_row_rectangle).center(), "delete"),
  ):
    tmp_view.mouseMoveEvent(
        _mouse_event(tmp_view, qt.QtCore.QEvent.Type.MouseMove, tmp_target)
    )
    assert tmp_delegate._hovered_row == 0
    assert tmp_delegate._hovered_action == tmp_expected_action

  tmp_view.leaveEvent(qt.QtCore.QEvent(qt.QtCore.QEvent.Type.Leave))
  assert tmp_delegate._hovered_row == -1
  assert tmp_delegate._hovered_action is None


def test_custom_drop_indicator_tracks_slot_and_clears_after_drop(
    scene_window, monkeypatch
):
  """Drag movement tracks custom drop insertion slot and clears on drop.

  Args:
    scene_window: Main window fixture wired to PyMOL.
    monkeypatch: Ties drop event source to the scenes list view.
  """
  pymol.cmd.scene("001", "store")
  pymol.cmd.scene("002", "store")
  scenes.start(scene_window)
  scenes.ready(scene_window)
  tmp_widget = ui.get_dock_panel(scenes.PANEL_ID).dock_widget.widget()
  tmp_view = tmp_widget.list_view
  tmp_model = tmp_view.model()
  tmp_view.resize(260, 240)
  qt.QtWidgets.QApplication.processEvents()

  assert not tmp_view.showDropIndicator()
  tmp_mime = tmp_model.mimeData([tmp_model.index(1, 0)])
  tmp_top = tmp_view.visualRect(tmp_model.index(0, 0)).topLeft()
  tmp_position = qt.QtCore.QPointF(tmp_top.x() + 12, tmp_top.y() + 4)
  tmp_drag_move = qt.QtGui.QDragMoveEvent(
      tmp_position.toPoint(),
      qt.QtCore.Qt.DropAction.MoveAction,
      tmp_mime,
      qt.QtCore.Qt.MouseButton.LeftButton,
      qt.QtCore.Qt.KeyboardModifier.NoModifier,
  )
  monkeypatch.setattr(tmp_drag_move, "source", lambda: tmp_view)
  tmp_view.dragMoveEvent(tmp_drag_move)
  assert tmp_view._drop_slot == 0
  tmp_grabbed = tmp_view.grab()
  assert not tmp_grabbed.isNull()

  tmp_drop = qt.QtGui.QDropEvent(
      tmp_position,
      qt.QtCore.Qt.DropAction.MoveAction,
      tmp_mime,
      qt.QtCore.Qt.MouseButton.LeftButton,
      qt.QtCore.Qt.KeyboardModifier.NoModifier,
  )
  monkeypatch.setattr(tmp_drop, "source", lambda: tmp_view)
  tmp_view.dropEvent(tmp_drop)
  assert tmp_view._drop_slot is None
  assert pymol.cmd.get_scene_list() == ["002", "001"]


def test_context_menu_uses_scoped_theme_and_icons(scene_window):
  """Right-click menu carries scoped theme QSS and icons on every action.

  Args:
    scene_window: Main window fixture wired to PyMOL.
  """
  pymol.cmd.scene("001", "store")
  scenes.start(scene_window)
  scenes.ready(scene_window)
  tmp_widget = ui.get_dock_panel(scenes.PANEL_ID).dock_widget.widget()
  tmp_view = tmp_widget.list_view
  tmp_menu = tmp_view.build_context_menu(tmp_view.model().index(0, 0))
  try:
    assert tmp_menu.objectName() == "scenes_context_menu"
    assert "#scenes_context_menu" in tmp_menu.styleSheet()
    tmp_actions = [
        tmp_action for tmp_action in tmp_menu.actions()
        if not tmp_action.isSeparator()
    ]
    assert [tmp_action.text() for tmp_action in tmp_actions] == [
        "Update",
        "Rename",
        "Delete",
    ]
    assert all(not tmp_action.icon().isNull() for tmp_action in tmp_actions)
    assert tmp_menu.testAttribute(
        qt.QtCore.Qt.WidgetAttribute.WA_TranslucentBackground
    )
    tmp_menu_image = tmp_menu.grab().toImage()
    _assert_transparent_corners(tmp_menu_image)
  finally:
    tmp_menu.deleteLater()


def test_dock_title_bar_shows_live_scene_count_and_closes_panel(scene_window):
  """Custom dock header updates live scene count pill and closes panel cleanly.

  Args:
    scene_window: Main window fixture wired to PyMOL.
  """
  scenes.start(scene_window)
  scenes.ready(scene_window)
  tmp_panel = ui.get_dock_panel(scenes.PANEL_ID)
  tmp_dock = tmp_panel.dock_widget
  tmp_widget = tmp_dock.widget()
  tmp_title_bar = tmp_dock.titleBarWidget()
  assert tmp_title_bar is not None
  assert tmp_title_bar.objectName() == "scenes_title_bar"
  assert tmp_title_bar.count_label.text() == "0"

  tmp_widget.add_button.click()
  assert tmp_title_bar.count_label.text() == "1"

  pymol.cmd.scene("002", "store")
  scenes.tick(scene_window)
  assert tmp_title_bar.count_label.text() == "2"

  pymol.cmd.scene("001", "clear")
  scenes.tick(scene_window)
  assert tmp_title_bar.count_label.text() == "1"

  assert tmp_panel.is_visible()
  tmp_title_bar.close_button.click()
  assert not tmp_panel.is_visible()


def test_empty_state_cta_creates_scene_and_toggles_visibility(scene_window):
  """Empty state primary CTA saves the first scene and switches to list view.

  Args:
    scene_window: Main window fixture wired to PyMOL.
  """
  scenes.start(scene_window)
  scenes.ready(scene_window)
  tmp_widget = ui.get_dock_panel(scenes.PANEL_ID).dock_widget.widget()
  assert not tmp_widget.empty_state.isHidden()
  assert not tmp_widget.empty_label.isHidden()
  assert tmp_widget.list_view.isHidden()

  tmp_widget.empty_cta_button.click()
  assert pymol.cmd.get_scene_list() == ["001"]
  assert tmp_widget.empty_state.isHidden()
  assert tmp_widget.empty_label.isHidden()
  assert not tmp_widget.list_view.isHidden()


def test_notice_banner_displays_and_dismisses_inline_error(scene_window):
  """Invalid rename shows dismissible warning banner and dismiss button hides.

  Args:
    scene_window: Main window fixture wired to PyMOL.
  """
  pymol.cmd.scene("001", "store")
  pymol.cmd.scene("002", "store")
  scenes.start(scene_window)
  scenes.ready(scene_window)
  tmp_widget = ui.get_dock_panel(scenes.PANEL_ID).dock_widget.widget()
  assert tmp_widget.notice_banner.isHidden()
  assert tmp_widget.notice_label.isHidden()

  tmp_model = tmp_widget.list_view.model()
  assert (
      tmp_model.setData(
          tmp_model.index(1, 0),
          "001",
          qt.QtCore.Qt.ItemDataRole.EditRole,
      )
      is False
  )
  assert not tmp_widget.notice_banner.isHidden()
  assert not tmp_widget.notice_label.isHidden()

  tmp_widget.notice_dismiss_button.click()
  assert tmp_widget.notice_banner.isHidden()
  assert tmp_widget.notice_label.isHidden()


def test_panel_applies_dark_and_light_themes_live(scene_window):
  """Panel switches cleanly between dark and light themes at runtime.

  Args:
    scene_window: Main window fixture wired to PyMOL.
  """
  scenes.start(scene_window)
  scenes.ready(scene_window)
  tmp_dock = ui.get_dock_panel(scenes.PANEL_ID).dock_widget
  tmp_widget = tmp_dock.widget()
  tmp_dock.show()
  tmp_dock.resize(260, 420)
  qt.QtWidgets.QApplication.processEvents()

  assert tmp_widget.styleSheet() == ""
  tmp_widget.apply_theme(_theme.DARK)
  qt.QtWidgets.QApplication.processEvents()
  assert _theme.DARK_PALETTE.surface_panel in tmp_dock.styleSheet()
  assert tmp_widget.styleSheet() == ""
  assert not tmp_widget.add_button.icon().isNull()
  tmp_dark_pixel = tmp_widget.grab().toImage().pixelColor(12, 180)
  assert tmp_dark_pixel == qt.QtGui.QColor(_theme.DARK_PALETTE.surface_panel)

  tmp_widget.apply_theme(_theme.LIGHT)
  qt.QtWidgets.QApplication.processEvents()
  assert _theme.LIGHT_PALETTE.surface_panel in tmp_dock.styleSheet()
  assert tmp_widget.styleSheet() == ""
  assert not hasattr(tmp_widget, "update_button")
  assert not tmp_widget.empty_cta_button.icon().isNull()
  tmp_light_pixel = tmp_widget.grab().toImage().pixelColor(12, 180)
  assert tmp_light_pixel == qt.QtGui.QColor(_theme.LIGHT_PALETTE.surface_panel)


def test_context_menu_overrides_base_css_and_preserves_window_menus(
    scene_window,
):
  """base.css on the window leaves Scenes dark menu dark and window bar intact.

  Args:
    scene_window: Main window fixture wired to PyMOL.
  """
  tmp_css_path = pymol.cmd.exp_path("$PYMOL_DATA/pymol/base.css")
  with open(tmp_css_path, "r", encoding="utf-8") as tmp_file:
    tmp_base_css = tmp_file.read()
  scene_window.setStyleSheet(tmp_base_css)
  pymol.cmd.scene("001", "store")
  scenes.start(scene_window)
  scenes.ready(scene_window)
  tmp_widget = ui.get_dock_panel(scenes.PANEL_ID).dock_widget.widget()
  tmp_widget.apply_theme(_theme.DARK)

  tmp_menu = tmp_widget.list_view.build_context_menu(
      tmp_widget.list_view.model().index(0, 0)
  )
  try:
    assert "margin: 0px" in tmp_menu.styleSheet()
    assert scene_window.styleSheet() == tmp_base_css
    tmp_menu_image = tmp_menu.grab().toImage()
    assert (
        tmp_menu_image.pixelColor(12, 12)
        == qt.QtGui.QColor(_theme.DARK_PALETTE.surface_menu)
    )
    _assert_transparent_corners(tmp_menu_image)
  finally:
    tmp_menu.deleteLater()


def test_editing_hides_row_action_buttons_and_blocks_hover_disruption(
    scene_window,
):
  """While editing a row name, hover moves do not reveal or trigger actions.

  Args:
    scene_window: Main window fixture wired to PyMOL.
  """
  pymol.cmd.scene("001", "store")
  scenes.start(scene_window)
  scenes.ready(scene_window)
  tmp_widget = ui.get_dock_panel(scenes.PANEL_ID).dock_widget.widget()
  tmp_view = tmp_widget.list_view
  tmp_delegate = tmp_view.itemDelegate()
  tmp_view.resize(260, 240)
  qt.QtWidgets.QApplication.processEvents()

  tmp_index = tmp_view.model().index(0, 0)
  tmp_view.setCurrentIndex(tmp_index)
  tmp_f2 = qt.QtGui.QKeyEvent(
      qt.QtCore.QEvent.Type.KeyPress,
      int(qt.QtCore.Qt.Key.Key_F2),
      qt.QtCore.Qt.KeyboardModifier.NoModifier,
  )
  qt.QtWidgets.QApplication.sendEvent(tmp_view, tmp_f2)
  assert tmp_view.state() == qt.QtWidgets.QAbstractItemView.State.EditingState
  assert tmp_delegate._editing_row == 0

  tmp_editor = tmp_view.findChild(qt.QtWidgets.QLineEdit)
  assert tmp_editor is not None
  tmp_editor.setText("Still editing")

  tmp_delete_rectangle = tmp_delegate.delete_button_rect(
      tmp_view.visualRect(tmp_index)
  )
  tmp_delete_bottom = qt.QtCore.QPoint(
      tmp_delete_rectangle.center().x(), tmp_delete_rectangle.bottom()
  )
  tmp_view.mouseMoveEvent(
      _mouse_event(
          tmp_view, qt.QtCore.QEvent.Type.MouseMove, tmp_delete_bottom
      )
  )
  assert tmp_view._action_at(tmp_index, tmp_delete_bottom) is None
  assert tmp_editor.text() == "Still editing"

  _left_click(tmp_view, tmp_delete_bottom)
  assert pymol.cmd.get_scene_list() == ["001"]


def test_action_press_drag_and_card_slip_never_trigger_accidental_actions(
    scene_window, monkeypatch
):
  """Dragging from action buttons or slipping onto actions prevents misfires.

  Args:
    scene_window: Main window fixture wired to PyMOL.
    monkeypatch: Guards and spies on PyMOL commands.
  """
  pymol.cmd.scene("001", "store")
  pymol.cmd.scene("002", "store")
  scenes.start(scene_window)
  scenes.ready(scene_window)
  tmp_widget = ui.get_dock_panel(scenes.PANEL_ID).dock_widget.widget()
  tmp_view = tmp_widget.list_view
  tmp_delegate = tmp_view.itemDelegate()
  tmp_view.resize(260, 240)
  qt.QtWidgets.QApplication.processEvents()

  tmp_calls = []
  tmp_real_scene = pymol.cmd.scene
  monkeypatch.setattr(
      pymol.cmd,
      "scene",
      lambda *args, **kwargs: (
          tmp_calls.append(args),
          tmp_real_scene(*args, **kwargs),
      )[1],
  )

  tmp_index = tmp_view.model().index(0, 0)
  tmp_row_rectangle = tmp_view.visualRect(tmp_index)
  tmp_body_point = tmp_row_rectangle.center()
  tmp_delete_point = tmp_delegate.delete_button_rect(tmp_row_rectangle).center()
  tmp_button = qt.QtCore.Qt.MouseButton.LeftButton

  tmp_view.mousePressEvent(
      _mouse_event(
          tmp_view,
          qt.QtCore.QEvent.Type.MouseButtonPress,
          tmp_delete_point,
          button=tmp_button,
      )
  )
  assert tmp_view._pressed_action == "delete"
  tmp_drag_calls = []
  monkeypatch.setattr(
      qt.QtGui.QDrag, "exec", lambda *_args: tmp_drag_calls.append(True) or 0
  )
  tmp_view.startDrag(qt.QtCore.Qt.DropAction.MoveAction)
  assert tmp_drag_calls == []
  assert tmp_view._press_position is None

  tmp_view.mousePressEvent(
      _mouse_event(
          tmp_view,
          qt.QtCore.QEvent.Type.MouseButtonPress,
          tmp_body_point,
          button=tmp_button,
      )
  )
  tmp_slip_point = qt.QtCore.QPoint(tmp_body_point.x() + 1, tmp_body_point.y())
  monkeypatch.setattr(
      tmp_view,
      "_action_at",
      lambda _index, _position: "delete",
  )
  tmp_view.mouseReleaseEvent(
      _mouse_event(
          tmp_view,
          qt.QtCore.QEvent.Type.MouseButtonRelease,
          tmp_slip_point,
          button=tmp_button,
          buttons=qt.QtCore.Qt.MouseButton.NoButton,
      )
  )
  assert tmp_calls == []


def test_panel_layout_grid_and_button_heights_are_pixel_aligned(scene_window):
  """Header, CTAs, and cards avoid overlap and fit 16 W chars cleanly.

  Args:
    scene_window: Main window fixture wired to PyMOL.
  """
  scenes.start(scene_window)
  scenes.ready(scene_window)
  tmp_dock = ui.get_dock_panel(scenes.PANEL_ID).dock_widget
  tmp_widget = tmp_dock.widget()
  tmp_title_bar = tmp_dock.titleBarWidget()
  tmp_delegate = tmp_widget.list_view.itemDelegate()

  assert not hasattr(tmp_widget, "update_button")
  assert scenes.MAX_SCENE_NAME_LENGTH == 16
  tmp_min_width = tmp_dock.minimumWidth()
  assert tmp_min_width >= 424
  assert tmp_title_bar.sizeHint().height() == 36
  assert tmp_title_bar.height() == 36

  tmp_dock.show()
  tmp_dock.resize(tmp_min_width, 460)
  qt.QtWidgets.QApplication.processEvents()
  assert 18 <= tmp_title_bar.count_label.width() <= 24
  assert tmp_title_bar.count_label.height() == 18
  assert tmp_widget.empty_cta_button.height() == 28
  assert (
      tmp_widget.empty_cta_button.sizeHint().width() < tmp_dock.width() - 40
  )

  tmp_widget.add_button.click()
  tmp_title_font = tmp_widget.list_view.font()
  tmp_title_font.setPixelSize(13)
  tmp_title_font.setWeight(qt.QtGui.QFont.Weight.DemiBold)
  tmp_max_width = qt.QtGui.QFontMetrics(tmp_title_font).horizontalAdvance(
      "W" * scenes.MAX_SCENE_NAME_LENGTH
  )
  for tmp_width in (tmp_min_width, tmp_min_width + 24, tmp_min_width + 96):
    tmp_dock.resize(tmp_width, 460)
    qt.QtWidgets.QApplication.processEvents()
    tmp_title_bottom = tmp_title_bar.geometry().bottom() + 1
    tmp_body_top = tmp_widget.mapTo(tmp_dock, qt.QtCore.QPoint(0, 0)).y()
    assert tmp_body_top >= tmp_title_bottom
    tmp_add_top = (
        tmp_widget.add_button.mapTo(tmp_dock, qt.QtCore.QPoint(0, 0)).y()
    )
    assert tmp_add_top >= tmp_title_bottom + 6
    assert tmp_widget.add_button.height() == 28
    assert tmp_widget.add_button.width() <= (
        tmp_widget.add_button.sizeHint().width() + 2
    )
    assert tmp_widget.add_button.width() < tmp_dock.width() - 80
    assert tmp_widget.add_button.geometry().left() == 10
    tmp_row_rectangle = qt.QtCore.QRect(
        0, 0, tmp_widget.list_view.viewport().width(), _scenes_panel.ROW_HEIGHT
    )
    assert tmp_delegate.card_rect(tmp_row_rectangle).left() == 10
    assert tmp_max_width <= tmp_delegate.text_rect(tmp_row_rectangle).width()


def test_delegate_scales_cleanly_across_resolutions_dprs_and_large_fonts(
    scene_window,
):
  """Cards expand cleanly for large fonts and paint #9B0034 across all DPRs.

  Args:
    scene_window: Main window fixture ensuring an active ``QApplication``.
  """
  assert scene_window is not None
  tmp_model = _scenes_panel._ScenesListModel()
  tmp_pixmap = _scenes_panel.pixmap_from_png(_sample_png_bytes("#9B0034"))
  tmp_model.set_entries(
      [
          _scenes_panel._SceneEntry(
              name="Binding Pocket 1",
              pixmap=tmp_pixmap,
              message="Detailed overview",
          )
      ],
      current_name="Binding Pocket 1",
  )
  tmp_delegate = _scenes_panel._SceneItemDelegate()
  tmp_delegate.set_palette(_theme.DARK_PALETTE)

  tmp_large_option = qt.QtWidgets.QStyleOptionViewItem()
  tmp_large_font = qt.QtGui.QFont()
  tmp_large_font.setPixelSize(44)
  tmp_large_option.font = tmp_large_font
  tmp_large_option.fontMetrics = qt.QtGui.QFontMetrics(tmp_large_font)
  tmp_large_hint = tmp_delegate.sizeHint(
      tmp_large_option, tmp_model.index(0, 0)
  )
  assert tmp_large_hint.height() > _scenes_panel.ROW_HEIGHT

  for tmp_scale in (1.0, 1.25, 1.5, 1.75, 2.0, 3.0):
    for tmp_width in (280, 360, 440):
      tmp_canvas = qt.QtGui.QImage(
          round(tmp_width * tmp_scale),
          round(_scenes_panel.ROW_HEIGHT * tmp_scale),
          qt.QtGui.QImage.Format.Format_ARGB32_Premultiplied,
      )
      tmp_canvas.setDevicePixelRatio(tmp_scale)
      tmp_canvas.fill(qt.QtCore.Qt.GlobalColor.transparent)
      tmp_option = qt.QtWidgets.QStyleOptionViewItem()
      tmp_option.rect = qt.QtCore.QRect(
          0, 0, tmp_width, _scenes_panel.ROW_HEIGHT
      )
      tmp_option.state = qt.QtWidgets.QStyle.StateFlag.State_Enabled
      tmp_painter = qt.QtGui.QPainter(tmp_canvas)
      try:
        tmp_delegate.paint(tmp_painter, tmp_option, tmp_model.index(0, 0))
      finally:
        tmp_painter.end()
      assert _count_opaque_pixels(tmp_canvas) > 0

  tmp_delegate.set_editing_row(0)
  tmp_edit_canvas = qt.QtGui.QImage(
      440,
      _scenes_panel.ROW_HEIGHT,
      qt.QtGui.QImage.Format.Format_ARGB32_Premultiplied,
  )
  tmp_edit_canvas.fill(qt.QtCore.Qt.GlobalColor.transparent)
  tmp_edit_option = qt.QtWidgets.QStyleOptionViewItem()
  tmp_edit_option.rect = qt.QtCore.QRect(0, 0, 440, _scenes_panel.ROW_HEIGHT)
  tmp_edit_option.state = (
      qt.QtWidgets.QStyle.StateFlag.State_Enabled
      | qt.QtWidgets.QStyle.StateFlag.State_Selected
  )
  tmp_edit_painter = qt.QtGui.QPainter(tmp_edit_canvas)
  try:
    tmp_delegate.paint(
        tmp_edit_painter, tmp_edit_option, tmp_model.index(0, 0)
    )
  finally:
    tmp_edit_painter.end()
  tmp_title_probe = tmp_delegate.editor_rect(tmp_edit_option.rect).adjusted(
      4, 4, -4, -4
  )
  tmp_text_color = qt.QtGui.QColor(_theme.DARK_PALETTE.text_primary)
  assert not any(
      tmp_edit_canvas.pixelColor(tmp_x, tmp_y) == tmp_text_color
      for tmp_x in range(tmp_title_probe.left(), tmp_title_probe.right())
      for tmp_y in range(tmp_title_probe.top(), tmp_title_probe.bottom())
  )


def test_change_event_clears_thumbnail_cache_on_font_or_dpr_change(
    scene_window,
):
  """Font or display scale changes flush scaled thumbnail cache cleanly.

  Args:
    scene_window: Main window fixture wired to PyMOL.
  """
  scenes.start(scene_window)
  scenes.ready(scene_window)
  tmp_widget = ui.get_dock_panel(scenes.PANEL_ID).dock_widget.widget()
  tmp_delegate = tmp_widget.list_view.itemDelegate()
  tmp_pixmap = _scenes_panel.pixmap_from_png(_sample_png_bytes("#9B0034"))
  tmp_delegate._scaled_thumbnail(tmp_pixmap, qt.QtCore.QSize(160, 90), 2.0)
  assert len(tmp_delegate._scaled_cache) == 1

  tmp_event = qt.QtCore.QEvent(qt.QtCore.QEvent.Type.FontChange)
  qt.QtWidgets.QApplication.sendEvent(tmp_widget, tmp_event)
  assert len(tmp_delegate._scaled_cache) == 0


def test_all_panel_buttons_provide_tooltips(scene_window):
  """All panel buttons provide tooltips without opaque white border corners.

  Args:
    scene_window: Main window fixture wired to PyMOL.
  """
  scenes.start(scene_window)
  scenes.ready(scene_window)
  tmp_dock = ui.get_dock_panel(scenes.PANEL_ID).dock_widget
  tmp_widget = tmp_dock.widget()
  tmp_title_bar = tmp_dock.titleBarWidget()

  assert not hasattr(tmp_widget, "update_button")
  assert not hasattr(tmp_title_bar, "float_button")
  assert (
      tmp_dock.features()
      == qt.QtWidgets.QDockWidget.DockWidgetFeature.DockWidgetClosable
  )
  tmp_shortcut = _scenes_panel._new_scene_shortcut_label()
  assert bool(tmp_title_bar.close_button.toolTip())
  assert tmp_shortcut in tmp_widget.add_button.toolTip()
  assert tmp_shortcut in tmp_widget.empty_cta_button.toolTip()
  assert tmp_shortcut in tmp_widget._empty_hint.text()
  assert bool(tmp_widget.notice_dismiss_button.toolTip())

  tmp_dock.show()
  qt.QtWidgets.QApplication.processEvents()
  try:
    for tmp_scheme in (_theme.LIGHT, _theme.DARK):
      tmp_widget.apply_theme(tmp_scheme)
      tmp_center = tmp_widget.add_button.rect().center()
      tmp_global = tmp_widget.add_button.mapToGlobal(tmp_center)
      tmp_help = qt.QtGui.QHelpEvent(
          qt.QtCore.QEvent.Type.ToolTip, tmp_center, tmp_global
      )
      qt.QtWidgets.QApplication.sendEvent(tmp_widget.add_button, tmp_help)
      qt.QtWidgets.QApplication.processEvents()
      assert tmp_widget.tooltip_popup.isVisible()
      assert tmp_widget.tooltip_popup.testAttribute(
          qt.QtCore.Qt.WidgetAttribute.WA_TranslucentBackground
      )
      tmp_image = tmp_widget.tooltip_popup.grab().toImage()
      _assert_transparent_corners(tmp_image)
      assert (
          tmp_image.pixelColor(
              tmp_image.width() // 2, tmp_image.height() // 2
          ).alpha()
          == 255
      )
      qt.QtWidgets.QApplication.sendEvent(
          tmp_widget.add_button,
          qt.QtCore.QEvent(qt.QtCore.QEvent.Type.Leave),
      )
      qt.QtWidgets.QApplication.processEvents()
      assert not tmp_widget.tooltip_popup.isVisible()
  finally:
    tmp_widget.hide_tooltip()


def test_row_inline_rename_button_opens_editor_without_recalling(scene_window):
  """Clicking row Rename opens an ASCII/length-bounded editor without recall.

  Args:
    scene_window: Main window fixture wired to PyMOL.
  """
  pymol.cmd.scene("001", "store")
  pymol.cmd.scene("002", "store")
  scenes.start(scene_window)
  scenes.ready(scene_window)
  tmp_dock = ui.get_dock_panel(scenes.PANEL_ID).dock_widget
  tmp_widget = tmp_dock.widget()
  tmp_view = tmp_widget.list_view
  tmp_view.resize(360, 260)
  qt.QtWidgets.QApplication.processEvents()

  tmp_row_rectangle = tmp_view.visualRect(tmp_view.model().index(0, 0))
  _left_click(
      tmp_view,
      tmp_view.itemDelegate().rename_button_rect(tmp_row_rectangle).center(),
  )

  assert tmp_view.state() == qt.QtWidgets.QAbstractItemView.State.EditingState
  assert pymol.cmd.get("scene_current_name") == "002"
  tmp_editor = tmp_view.findChild(qt.QtWidgets.QLineEdit)
  assert tmp_editor is not None
  assert tmp_editor.maxLength() == scenes.MAX_SCENE_NAME_LENGTH
  assert tmp_editor.validator() is not None
  assert "ASCII" in tmp_editor.placeholderText()
  assert str(scenes.MAX_SCENE_NAME_LENGTH) in tmp_editor.placeholderText()
  assert "ASCII" in tmp_editor.toolTip()
  assert str(scenes.MAX_SCENE_NAME_LENGTH) in tmp_editor.toolTip()
  tmp_editor.clear()
  for tmp_char in "café 01":
    tmp_press = qt.QtGui.QKeyEvent(
        qt.QtCore.QEvent.Type.KeyPress,
        0,
        qt.QtCore.Qt.KeyboardModifier.NoModifier,
        tmp_char,
    )
    qt.QtWidgets.QApplication.sendEvent(tmp_editor, tmp_press)
  assert tmp_editor.text() == "caf 01"


def test_active_card_shows_scene_prefix_drag_grip_and_trash(
    scene_window, monkeypatch
):
  """Cards render Scene #X, outer-left drag grip, and rename/trash icons.

  Args:
    scene_window: Main window fixture ensuring an active ``QApplication``.
    monkeypatch: Observes icon drawers while forwarding rendering.
  """
  assert scene_window is not None
  tmp_calls = []
  for tmp_name in ("draw_drag_grip", "draw_trash", "draw_rename", "draw_close"):
    tmp_original = getattr(_icons, tmp_name)

    def _make_spy(drawer_name: str, drawer_fn):
      """Creates a spy wrapper recording icon drawer invocations.

      Args:
        drawer_name: Attribute name on ``_icons``.
        drawer_fn: Original drawer callback being wrapped.

      Returns:
        Wrapped drawer callback forwarding all arguments.
      """
      def _spy(painter, rectangle, color):
        """Records ``drawer_name`` and delegates painting.

        Args:
          painter: Active Qt painter.
          rectangle: Target icon rectangle.
          color: Stroke or fill color.

        Returns:
          Result returned by ``drawer_fn``.
        """
        tmp_calls.append(drawer_name)
        return drawer_fn(painter, rectangle, color)

      return _spy

    monkeypatch.setattr(_icons, tmp_name, _make_spy(tmp_name, tmp_original))

  tmp_drawn_texts = []

  class _SpyPainter(qt.QtGui.QPainter):
    """QPainter subclass recording every ``drawText`` string."""

    def drawText(self, *args, **kwargs):
      """Records rendered text strings and forwards to Qt.

      Args:
        *args: Positional Qt ``drawText`` arguments.
        **kwargs: Keyword Qt ``drawText`` arguments.

      Returns:
        Result from ``QPainter.drawText``.
      """
      if len(args) >= 3 and isinstance(args[2], str):
        tmp_drawn_texts.append(args[2])
      return super().drawText(*args, **kwargs)

  tmp_model = _scenes_panel._ScenesListModel()
  tmp_pixmap = _scenes_panel.pixmap_from_png(_sample_png_bytes("#9B0034"))
  tmp_model.set_entries(
      [
          _scenes_panel._SceneEntry(
              name="Binding Pocket 1",
              pixmap=tmp_pixmap,
              message="",
          ),
          _scenes_panel._SceneEntry(
              name="Overview",
              pixmap=None,
              message="",
          ),
      ],
      current_name="Binding Pocket 1",
  )
  tmp_delegate = _scenes_panel._SceneItemDelegate()
  tmp_delegate.set_palette(_theme.LIGHT_PALETTE)

  tmp_width = _scenes_panel.ScenesPanelWidget().minimum_panel_width()
  tmp_canvas = qt.QtGui.QImage(
      tmp_width,
      _scenes_panel.ROW_HEIGHT,
      qt.QtGui.QImage.Format.Format_ARGB32_Premultiplied,
  )
  for tmp_row, tmp_flags in (
      (
          0,
          qt.QtWidgets.QStyle.StateFlag.State_Enabled
          | qt.QtWidgets.QStyle.StateFlag.State_Selected,
      ),
      (1, qt.QtWidgets.QStyle.StateFlag.State_Enabled),
  ):
    tmp_canvas.fill(qt.QtCore.Qt.GlobalColor.transparent)
    tmp_delegate.set_hover_state(tmp_row)
    tmp_option = qt.QtWidgets.QStyleOptionViewItem()
    tmp_option.rect = qt.QtCore.QRect(
        0, 0, tmp_width, _scenes_panel.ROW_HEIGHT
    )
    tmp_option.state = tmp_flags
    tmp_painter = _SpyPainter(tmp_canvas)
    try:
      tmp_delegate.paint(tmp_painter, tmp_option, tmp_model.index(tmp_row, 0))
    finally:
      tmp_painter.end()

  assert tmp_calls.count("draw_drag_grip") == 2
  assert "draw_close" not in tmp_calls
  assert "draw_trash" in tmp_calls
  assert "draw_rename" in tmp_calls
  assert "Active view" not in tmp_drawn_texts
  assert "Scene #1" in tmp_drawn_texts
  assert "Scene #2" in tmp_drawn_texts
  assert not any("#1 · Active view" in tmp_text for tmp_text in tmp_drawn_texts)
  assert not any("..." in tmp_text for tmp_text in tmp_drawn_texts)

  tmp_calls.clear()
  tmp_canvas.fill(qt.QtCore.Qt.GlobalColor.transparent)
  tmp_delegate.set_editing_row(0)
  tmp_delegate.set_hover_state(0)
  tmp_option = qt.QtWidgets.QStyleOptionViewItem()
  tmp_option.rect = qt.QtCore.QRect(0, 0, tmp_width, _scenes_panel.ROW_HEIGHT)
  tmp_option.state = qt.QtWidgets.QStyle.StateFlag.State_Enabled
  tmp_painter = _SpyPainter(tmp_canvas)
  try:
    tmp_delegate.paint(tmp_painter, tmp_option, tmp_model.index(0, 0))
  finally:
    tmp_painter.end()
  assert "draw_drag_grip" not in tmp_calls


def test_rename_editor_spacing_and_ascii_hint_without_active_badge(
    scene_window,
):
  """Rename box stays clear of Scene #X, shows ASCII info, omits Active view.

  Args:
    scene_window: Main window fixture ensuring an active ``QApplication``.
  """
  assert scene_window is not None
  tmp_recorded: list[tuple[qt.QtCore.QRectF, str]] = []

  class _RectSpyPainter(qt.QtGui.QPainter):
    """QPainter subclass recording ``drawText`` rectangles and strings."""

    def drawText(self, *args, **kwargs):
      """Records drawn rectangle/string pairs and forwards to Qt.

      Args:
        *args: Positional Qt ``drawText`` arguments.
        **kwargs: Keyword Qt ``drawText`` arguments.

      Returns:
        Result from ``QPainter.drawText``.
      """
      if len(args) >= 3 and isinstance(args[2], str):
        tmp_recorded.append((qt.QtCore.QRectF(args[0]), args[2]))
      return super().drawText(*args, **kwargs)

  tmp_model = _scenes_panel._ScenesListModel()
  tmp_model.set_entries(
      [
          _scenes_panel._SceneEntry(name="001"),
          _scenes_panel._SceneEntry(name="002"),
      ],
      current_name="002",
  )
  tmp_delegate = _scenes_panel._SceneItemDelegate()
  tmp_delegate.set_palette(_theme.LIGHT_PALETTE)
  tmp_delegate.set_editing_row(1)

  tmp_panel_width = _scenes_panel.ScenesPanelWidget().minimum_panel_width()
  tmp_row_rect = qt.QtCore.QRect(
      0, 0, tmp_panel_width, _scenes_panel.ROW_HEIGHT
  )
  tmp_canvas = qt.QtGui.QImage(
      tmp_panel_width,
      _scenes_panel.ROW_HEIGHT,
      qt.QtGui.QImage.Format.Format_ARGB32_Premultiplied,
  )
  tmp_canvas.fill(qt.QtCore.Qt.GlobalColor.transparent)
  tmp_option = qt.QtWidgets.QStyleOptionViewItem()
  tmp_option.rect = tmp_row_rect
  tmp_option.font = qt.QtWidgets.QApplication.font()
  tmp_option.state = (
      qt.QtWidgets.QStyle.StateFlag.State_Enabled
      | qt.QtWidgets.QStyle.StateFlag.State_Selected
  )
  tmp_painter = _RectSpyPainter(tmp_canvas)
  try:
    tmp_delegate.paint(tmp_painter, tmp_option, tmp_model.index(1, 0))
  finally:
    tmp_painter.end()

  tmp_expected_hint = (
      f"ASCII only · max {scenes.MAX_SCENE_NAME_LENGTH} chars"
  )
  tmp_by_text = {
      tmp_text: tmp_rectangle for tmp_rectangle, tmp_text in tmp_recorded
  }
  assert "Scene #2" in tmp_by_text
  assert "Active view" not in tmp_by_text
  assert tmp_expected_hint in tmp_by_text

  tmp_scene_rect = tmp_by_text["Scene #2"]
  tmp_hint_rect = tmp_by_text[tmp_expected_hint]
  tmp_editor_rect = tmp_delegate.editor_rect(tmp_row_rect)

  assert tmp_scene_rect.top() >= tmp_editor_rect.bottom() + 1 + 6
  assert not tmp_hint_rect.intersects(tmp_scene_rect)

  tmp_recorded.clear()
  tmp_delegate.set_editing_row(-1)
  tmp_canvas.fill(qt.QtCore.Qt.GlobalColor.transparent)
  tmp_idle_painter = _RectSpyPainter(tmp_canvas)
  try:
    tmp_delegate.paint(tmp_idle_painter, tmp_option, tmp_model.index(1, 0))
  finally:
    tmp_idle_painter.end()
  assert not any("ASCII" in tmp_text for _, tmp_text in tmp_recorded)


def test_ctrl_alt_s_shortcut_creates_scene_and_keeps_ctrl_s_free(
    scene_window,
    monkeypatch,
):
  """New Scene shortcut saves a scene, opens the panel, and leaves Ctrl+S free.

  Args:
    scene_window: Main window fixture wired to PyMOL.
    monkeypatch: Switches ``sys.platform`` to verify macOS shortcut labels.
  """
  tmp_save_calls = []
  tmp_save_shortcut = qt.QtWidgets.QShortcut(
      qt.QtGui.QKeySequence("Ctrl+S"), scene_window
  )
  tmp_save_shortcut.activated.connect(lambda: tmp_save_calls.append(True))

  scenes.start(scene_window)
  scenes.ready(scene_window)
  tmp_controller = scenes._controller(scene_window)
  tmp_panel = ui.get_dock_panel(scenes.PANEL_ID)
  tmp_view = tmp_panel.dock_widget.widget().list_view
  tmp_model = tmp_view.model()
  assert not tmp_panel.is_visible()
  assert (
      tmp_controller._create_shortcut.key()
      == qt.QtGui.QKeySequence("Ctrl+Alt+S")
  )

  tmp_controller._create_shortcut.activated.emit()
  assert pymol.cmd.get_scene_list() == ["001"]
  assert tmp_panel.is_visible()
  assert tmp_model.names() == ["001"]
  assert tmp_view.currentIndex().row() == 0
  assert tmp_model.index(0, 0).data(_scenes_panel.IS_CURRENT_ROLE) is True

  tmp_panel.dock_widget.close()
  assert not tmp_panel.is_visible()

  tmp_controller._create_shortcut.activated.emit()
  assert pymol.cmd.get_scene_list() == ["001", "002"]
  assert tmp_panel.is_visible()
  assert tmp_model.names() == ["001", "002"]
  assert tmp_view.currentIndex().row() == 1
  assert tmp_model.index(1, 0).data(_scenes_panel.IS_CURRENT_ROLE) is True
  assert tmp_save_calls == []

  monkeypatch.setattr(sys, "platform", "darwin")
  assert _scenes_panel._new_scene_shortcut_label() == "Cmd+Alt+S"
  monkeypatch.setattr(sys, "platform", "linux")
  assert _scenes_panel._new_scene_shortcut_label() == "Ctrl+Alt+S"


def test_drag_handle_cursors_tooltip_and_handle_only_drag(
    scene_window, monkeypatch
):
  """Drag grip shows open/closed hand cursors, tooltip, and grip-only drag.

  Args:
    scene_window: Main window fixture wired to PyMOL.
    monkeypatch: Observes scene commands and ``QDrag.exec``.
  """
  pymol.cmd.scene("001", "store")
  pymol.cmd.scene("002", "store")
  scenes.start(scene_window)
  scenes.ready(scene_window)
  tmp_widget = ui.get_dock_panel(scenes.PANEL_ID).dock_widget.widget()
  tmp_view = tmp_widget.list_view
  tmp_delegate = tmp_view.itemDelegate()
  tmp_view.resize(440, 260)
  qt.QtWidgets.QApplication.processEvents()

  tmp_index = tmp_view.model().index(0, 0)
  tmp_row_rectangle = tmp_view.visualRect(tmp_index)
  tmp_drag_point = tmp_delegate.drag_handle_rect(tmp_row_rectangle).center()
  tmp_body_point = tmp_row_rectangle.center()
  tmp_button = qt.QtCore.Qt.MouseButton.LeftButton

  tmp_view.mouseMoveEvent(
      _mouse_event(tmp_view, qt.QtCore.QEvent.Type.MouseMove, tmp_drag_point)
  )
  assert (
      tmp_view.viewport().cursor().shape()
      == qt.QtCore.Qt.CursorShape.OpenHandCursor
  )

  tmp_help_event = qt.QtGui.QHelpEvent(
      qt.QtCore.QEvent.Type.ToolTip,
      tmp_drag_point,
      tmp_view.viewport().mapToGlobal(tmp_drag_point),
  )
  assert tmp_view.viewportEvent(tmp_help_event) is True
  assert tmp_widget.tooltip_popup._text == "Drag to reorder scene"

  tmp_view.mouseMoveEvent(
      _mouse_event(tmp_view, qt.QtCore.QEvent.Type.MouseMove, tmp_body_point)
  )
  assert (
      tmp_view.viewport().cursor().shape()
      == qt.QtCore.Qt.CursorShape.PointingHandCursor
  )

  tmp_view.leaveEvent(qt.QtCore.QEvent(qt.QtCore.QEvent.Type.Leave))
  assert (
      tmp_view.viewport().cursor().shape()
      == qt.QtCore.Qt.CursorShape.ArrowCursor
  )

  tmp_drag_calls = []
  monkeypatch.setattr(
      qt.QtGui.QDrag, "exec", lambda *_args: tmp_drag_calls.append(True) or 0
  )
  tmp_calls = []
  tmp_real_scene = pymol.cmd.scene
  monkeypatch.setattr(
      pymol.cmd,
      "scene",
      lambda *args, **kwargs: (
          tmp_calls.append(args),
          tmp_real_scene(*args, **kwargs),
      )[1],
  )

  tmp_view.mousePressEvent(
      _mouse_event(
          tmp_view,
          qt.QtCore.QEvent.Type.MouseButtonPress,
          tmp_body_point,
          button=tmp_button,
      )
  )
  assert tmp_view._pressed_action is None
  tmp_view.startDrag(qt.QtCore.Qt.DropAction.MoveAction)
  assert tmp_drag_calls == []

  _left_click(tmp_view, tmp_body_point)
  assert tmp_calls == [("001", "recall")]

  tmp_calls.clear()
  tmp_view.mousePressEvent(
      _mouse_event(
          tmp_view,
          qt.QtCore.QEvent.Type.MouseButtonPress,
          tmp_drag_point,
          button=tmp_button,
      )
  )
  assert tmp_view._pressed_action == "drag"
  assert (
      tmp_view.viewport().cursor().shape()
      == qt.QtCore.Qt.CursorShape.ClosedHandCursor
  )
  tmp_view.startDrag(qt.QtCore.Qt.DropAction.MoveAction)
  assert tmp_drag_calls == [True]
  assert (
      tmp_view.viewport().cursor().shape()
      != qt.QtCore.Qt.CursorShape.ClosedHandCursor
  )

  _left_click(tmp_view, tmp_drag_point)
  assert tmp_calls == []
  assert (
      tmp_view.viewport().cursor().shape()
      == qt.QtCore.Qt.CursorShape.OpenHandCursor
  )


def test_inline_editor_invalid_rename_keeps_error_tooltip_visible(scene_window):
  """Invalid commit from #scenes_inline_editor keeps notice and error tooltip.

  Args:
    scene_window: Main window fixture wired to PyMOL.
  """
  pymol.cmd.scene("001", "store")
  pymol.cmd.scene("002", "store")
  scenes.start(scene_window)
  scenes.ready(scene_window)
  tmp_dock = ui.get_dock_panel(scenes.PANEL_ID).dock_widget
  tmp_dock.show()
  tmp_widget = tmp_dock.widget()
  tmp_view = tmp_widget.list_view
  tmp_view.resize(440, 260)
  qt.QtWidgets.QApplication.processEvents()

  tmp_view.edit(tmp_view.model().index(0, 0))
  tmp_editor = tmp_view.findChild(
      qt.QtWidgets.QLineEdit, "scenes_inline_editor"
  )
  assert tmp_editor is not None
  tmp_editor.setText("002")
  qt.QtWidgets.QApplication.sendEvent(
      tmp_editor,
      qt.QtGui.QKeyEvent(
          qt.QtCore.QEvent.Type.KeyPress,
          int(qt.QtCore.Qt.Key.Key_Return),
          qt.QtCore.Qt.KeyboardModifier.NoModifier,
      ),
  )
  qt.QtWidgets.QApplication.processEvents()

  assert "002" in tmp_widget.notice_label.text()
  assert not tmp_widget.notice_banner.isHidden()
  assert tmp_widget.tooltip_popup.isVisible()
  assert "already exists" in tmp_widget.tooltip_popup._text
  assert pymol.cmd.get_scene_list() == ["001", "002"]


def test_create_scene_shortcut_cancels_active_inline_editor(scene_window):
  """Creating a scene via shortcut during rename resets delegate editing state.

  Args:
    scene_window: Main window fixture wired to PyMOL.
  """
  pymol.cmd.scene("001", "store")
  scenes.start(scene_window)
  scenes.ready(scene_window)
  tmp_controller = scenes._controller(scene_window)
  tmp_widget = ui.get_dock_panel(scenes.PANEL_ID).dock_widget.widget()
  tmp_view = tmp_widget.list_view
  tmp_delegate = tmp_view.itemDelegate()
  tmp_view.resize(440, 260)
  qt.QtWidgets.QApplication.processEvents()

  tmp_view.edit(tmp_view.model().index(0, 0))
  assert tmp_delegate._editing_row == 0
  assert tmp_view.state() == qt.QtWidgets.QAbstractItemView.State.EditingState

  tmp_controller.create_scene()
  qt.QtWidgets.QApplication.processEvents()

  assert tmp_delegate._editing_row == -1
  assert tmp_view.state() == qt.QtWidgets.QAbstractItemView.State.NoState
  assert pymol.cmd.get_scene_list() == ["001", "002"]
  assert (
      tmp_view.findChild(qt.QtWidgets.QLineEdit, "scenes_inline_editor")
      is None
  )


def test_context_menu_update_rename_by_name_cleanup_and_keyboard(
    scene_window, monkeypatch
):
  """Context menu triggers Update, resolves Rename by name, and cleans up.

  Args:
    scene_window: Main window fixture wired to PyMOL.
    monkeypatch: Observes menu exec and ``deleteLater``.
  """
  pymol.cmd.scene("001", "store")
  pymol.cmd.scene("002", "store")
  scenes.start(scene_window)
  scenes.ready(scene_window)
  tmp_widget = ui.get_dock_panel(scenes.PANEL_ID).dock_widget.widget()
  tmp_view = tmp_widget.list_view
  tmp_model = tmp_view.model()
  tmp_view.resize(440, 260)
  qt.QtWidgets.QApplication.processEvents()

  tmp_menu = tmp_view.build_context_menu(tmp_model.index(0, 0))
  tmp_actions = [
      tmp_action for tmp_action in tmp_menu.actions() if tmp_action.text()
  ]
  tmp_updated = []
  tmp_view.update_requested.connect(tmp_updated.append)
  tmp_actions[0].trigger()
  assert tmp_updated == ["001"]

  # Reorder before triggering Rename to confirm lookup resolves by scene name.
  tmp_model.set_entries(
      [
          _scenes_panel._SceneEntry(name="002"),
          _scenes_panel._SceneEntry(name="001"),
      ],
      current_name="001",
  )
  tmp_actions[1].trigger()
  qt.QtWidgets.QApplication.processEvents()
  assert tmp_view.currentIndex().row() == 1
  assert tmp_view.itemDelegate()._editing_row == 1
  tmp_view.cancel_edit()
  tmp_menu.deleteLater()

  tmp_deleted = []
  tmp_exec_positions = []
  tmp_real_build = tmp_view.build_context_menu

  def _wrapped_build(index):
    """Wraps a built context menu to record exec position and deleteLater.

    Args:
      index: Target scene index.

    Returns:
      Context menu with stubbed ``exec`` and spied ``deleteLater``.
    """
    tmp_built = tmp_real_build(index)
    tmp_real_delete = tmp_built.deleteLater
    monkeypatch.setattr(
        tmp_built,
        "exec",
        lambda position: tmp_exec_positions.append(position),
    )
    monkeypatch.setattr(
        tmp_built,
        "deleteLater",
        lambda: (tmp_deleted.append(True), tmp_real_delete())[-1],
    )
    return tmp_built

  monkeypatch.setattr(tmp_view, "build_context_menu", _wrapped_build)
  tmp_view.setCurrentIndex(tmp_model.index(1, 0))
  tmp_expected_center = tmp_view.viewport().mapToGlobal(
      tmp_view.visualRect(tmp_model.index(1, 0)).center()
  )
  tmp_view.contextMenuEvent(
      qt.QtGui.QContextMenuEvent(
          qt.QtGui.QContextMenuEvent.Reason.Keyboard,
          qt.QtCore.QPoint(0, 0),
          qt.QtCore.QPoint(0, 0),
      )
  )
  assert tmp_exec_positions == [tmp_expected_center]
  assert tmp_deleted == [True]


def test_ctrl_click_drag_and_post_drag_hover_reset_cursor(
    scene_window, monkeypatch
):
  """Ctrl+Click on drag grip and drag completion refresh cursor cleanly.

  Args:
    scene_window: Main window fixture wired to PyMOL.
    monkeypatch: Controls ``QDrag.exec`` and ``QCursor.pos``.
  """
  pymol.cmd.scene("001", "store")
  pymol.cmd.scene("002", "store")
  scenes.start(scene_window)
  scenes.ready(scene_window)
  tmp_widget = ui.get_dock_panel(scenes.PANEL_ID).dock_widget.widget()
  tmp_view = tmp_widget.list_view
  tmp_delegate = tmp_view.itemDelegate()
  tmp_view.resize(440, 260)
  qt.QtWidgets.QApplication.processEvents()

  tmp_row0_rectangle = tmp_view.visualRect(tmp_view.model().index(0, 0))
  tmp_row1_rectangle = tmp_view.visualRect(tmp_view.model().index(1, 0))
  tmp_drag_point = tmp_delegate.drag_handle_rect(tmp_row0_rectangle).center()
  tmp_row1_body = tmp_row1_rectangle.center()
  tmp_left = qt.QtCore.Qt.MouseButton.LeftButton

  tmp_drag_calls = []
  monkeypatch.setattr(
      qt.QtGui.QDrag, "exec", lambda *_args: tmp_drag_calls.append(True) or 0
  )
  monkeypatch.setattr(
      qt.QtGui.QCursor,
      "pos",
      lambda: tmp_view.viewport().mapToGlobal(tmp_row1_body),
  )

  tmp_view.setCurrentIndex(tmp_view.model().index(0, 0))
  tmp_view.mousePressEvent(
      _mouse_event(
          tmp_view,
          qt.QtCore.QEvent.Type.MouseButtonPress,
          tmp_drag_point,
          button=tmp_left,
          modifiers=qt.QtCore.Qt.KeyboardModifier.ControlModifier,
      )
  )
  tmp_view.startDrag(qt.QtCore.Qt.DropAction.MoveAction)

  assert tmp_drag_calls == [True]
  assert tmp_view._hovered_row == 1
  assert tmp_view._hovered_action is None
  assert (
      tmp_view.viewport().cursor().shape()
      == qt.QtCore.Qt.CursorShape.PointingHandCursor
  )


def test_concurrent_external_delete_handles_cmd_exception_cleanly(
    scene_window, monkeypatch
):
  """CmdException during rename or reorder resyncs the panel without crashing.

  Args:
    scene_window: Main window fixture wired to PyMOL.
    monkeypatch: Simulates PyMOL raising ``CmdException``.
  """
  pymol.cmd.scene("001", "store")
  pymol.cmd.scene("002", "store")
  scenes.start(scene_window)
  scenes.ready(scene_window)
  tmp_controller = scenes._controller(scene_window)

  def _raise_rename(_name, _action, new_key=""):
    """Raises ``CmdException`` as when a scene vanished externally.

    Args:
      _name: Original scene name (unused).
      _action: Scene operation (unused).
      new_key: Target rename key (unused).

    Raises:
      pymol.CmdException: Always raised for test simulation.
    """
    del _name, _action, new_key
    raise pymol.CmdException("Unknown scene")

  monkeypatch.setattr(tmp_controller._cmd, "scene", _raise_rename)
  assert tmp_controller.rename_scene(0, "Renamed") is False
  assert tmp_controller._model.names() == ["001", "002"]

  def _raise_order(_names, location="top"):
    """Raises ``CmdException`` during concurrent reorder.

    Args:
      _names: Reordered scene list (unused).
      location: Target reorder placement (unused).

    Raises:
      pymol.CmdException: Always raised for test simulation.
    """
    del _names, location
    raise pymol.CmdException("Order mismatch")

  monkeypatch.setattr(tmp_controller._cmd, "scene_order", _raise_order)
  tmp_controller.reorder_scene(0, 1)
  assert tmp_controller._model.names() == ["001", "002"]
