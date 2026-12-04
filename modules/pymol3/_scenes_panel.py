# SPDX-License-Identifier: BSD-3-Clause
"""Qt model, view, delegate, widget, and controller for the Scenes panel."""

from __future__ import annotations

import dataclasses
import importlib
import sys
import weakref
from collections.abc import Callable

import pymol
import pymol.Qt
from pymol3 import _icons
from pymol3 import _theme
from pymol3 import app
from pymol3 import scenes
from pymol3 import ui

QtCore = pymol.Qt.QtCore
"""QtCore module from PyMOL's active Qt binding."""

QtGui = pymol.Qt.QtGui
"""QtGui module from PyMOL's active Qt binding."""

QtWidgets = pymol.Qt.QtWidgets
"""QtWidgets module from PyMOL's active Qt binding."""

SETTING_SCENES_CHANGED = 254
"""PyMOL setting index flagged whenever ``cmd.scene`` mutates scenes."""

SETTING_SCENE_CURRENT_NAME = 396
"""PyMOL setting index holding the currently recalled scene key."""

SETTING_SCENE_BUTTONS = 599
"""PyMOL setting index controlling the OpenGL scene buttons overlay."""

THUMBNAIL_WIDTH = 160
"""Width in pixels of rendered scene thumbnails (16:9 ratio)."""

THUMBNAIL_HEIGHT = 90
"""Height in pixels of rendered scene thumbnails (16:9 ratio)."""

THUMBNAIL_RADIUS = 6
"""Corner radius in pixels of rounded thumbnail frames."""

CARD_RADIUS = 10
"""Corner radius in pixels of each scene card."""

ROW_HEIGHT = 110
"""Outer height in pixels allocated to each scene card slot."""

ACTION_BUTTON_SIZE = 22
"""Square size in pixels of row hover action buttons."""

EDITOR_HEIGHT = 24
"""Fixed compact height in pixels of the inline scene rename editor."""

MAX_SCALED_CACHE_ENTRIES = 128
"""Maximum cached HiDPI thumbnail pixmaps kept on the item delegate."""

PIXMAP_ROLE = int(QtCore.Qt.ItemDataRole.UserRole) + 1
"""Model role returning the ``QPixmap`` thumbnail, or None for placeholder."""

IS_CURRENT_ROLE = int(QtCore.Qt.ItemDataRole.UserRole) + 2
"""Model role returning True when the row represents the current scene."""

SCENE_ROW_MIME = "application/x-pymol3-scene-row"
"""MIME type carrying the dragged scene row index during reordering."""

_RENAME_HINT_TEXT = f"ASCII only · max {scenes.MAX_SCENE_NAME_LENGTH} chars"
"""Inline helper hint shown beside ``Scene #X`` while renaming."""


def _new_scene_shortcut_label() -> str:
  """Returns the human-readable New Scene shortcut for this platform.

  Returns:
    ``"Cmd+Alt+S"`` on macOS, or ``"Ctrl+Alt+S"`` on Linux and Windows.
  """
  return "Cmd+Alt+S" if sys.platform == "darwin" else "Ctrl+Alt+S"


def _event_point(event: object) -> QtCore.QPoint:
  """Returns integer viewport coordinates for Qt5 and Qt6 mouse/drop events.

  Args:
    event: Qt mouse or drag-drop event.

  Returns:
    Integer viewport coordinate.
  """
  if hasattr(event, "position"):
    return event.position().toPoint()
  return event.pos()


def _snap_to_device(value: float, device_scale: float) -> float:
  """Snaps a logical coordinate cleanly to the nearest physical pixel edge.

  Args:
    value: Logical coordinate or dimension.
    device_scale: Active physical pixel ratio.

  Returns:
    Aligned coordinate in logical units.
  """
  tmp_scale = max(1.0, float(device_scale))
  return round(value * tmp_scale) / tmp_scale


def _aligned_stroke_width(logical_width: float, device_scale: float) -> float:
  """Snaps a stroke thickness to whole physical device pixels.

  Args:
    logical_width: Desired stroke thickness in logical pixels.
    device_scale: Active physical pixel ratio.

  Returns:
    Aligned stroke thickness in logical units (at least 1 physical pixel).
  """
  tmp_scale = max(1.0, float(device_scale))
  return max(1.0, round(logical_width * tmp_scale)) / tmp_scale


def _aligned_stroke_rect(
    rectangle: QtCore.QRect,
    stroke_width: float,
    device_scale: float,
) -> QtCore.QRectF:
  """Snaps a stroked rectangle to device pixel centers for crisp outlines.

  Args:
    rectangle: Target logical rectangle.
    stroke_width: Snapped logical stroke width.
    device_scale: Active physical pixel ratio.

  Returns:
    Adjusted ``QRectF`` whose outer stroke aligns to whole device pixels.
  """
  tmp_inset = stroke_width / 2.0
  tmp_left = _snap_to_device(float(rectangle.left()), device_scale) + tmp_inset
  tmp_top = _snap_to_device(float(rectangle.top()), device_scale) + tmp_inset
  tmp_right = (
      _snap_to_device(float(rectangle.left() + rectangle.width()), device_scale)
      - tmp_inset
  )
  tmp_bottom = (
      _snap_to_device(float(rectangle.top() + rectangle.height()), device_scale)
      - tmp_inset
  )
  return QtCore.QRectF(
      tmp_left,
      tmp_top,
      max(1.0, tmp_right - tmp_left),
      max(1.0, tmp_bottom - tmp_top),
  )


@dataclasses.dataclass
class _SceneEntry:
  """Cached presentation state for a single PyMOL scene.

  Attributes:
    name: Scene key in PyMOL.
    pixmap: Decoded thumbnail pixmap, or None when unavailable.
    message: Scene text message shown in the row tooltip.
    retries_left: Remaining ticks to retry fetching an unrendered thumbnail.
  """

  name: str
  pixmap: QtGui.QPixmap | None = None
  message: str = ""
  retries_left: int = 0


def pixmap_from_png(png_bytes: object) -> QtGui.QPixmap | None:
  """Decodes raw PNG bytes into a ``QPixmap``, rejecting empty or raw buffers.

  ``MovieSceneStore`` pre-allocates zeroed RGBA bytes before OpenGL redraw,
  and ``.pse`` files leave thumbnails empty. Both fail ``loadFromData(...,
  "PNG")`` and return None so the delegate draws a placeholder instead.

  Args:
    png_bytes: Raw bytes returned by ``cmd.get_scene_thumbnail``.

  Returns:
    A non-null ``QPixmap`` when valid PNG bytes were decoded, else None.
  """
  if not png_bytes:
    return None
  tmp_pixmap = QtGui.QPixmap()
  if (
      tmp_pixmap.loadFromData(bytes(png_bytes), "PNG")
      and not tmp_pixmap.isNull()
  ):
    return tmp_pixmap
  return None


class _ScenesListModel(QtCore.QAbstractListModel):
  """List model backing the docked Scenes panel."""

  def __init__(self, parent: QtCore.QObject | None = None) -> None:
    """Initializes an empty scenes model.

    Args:
      parent: Optional Qt parent object.
    """
    super().__init__(parent)
    self._entries: list[_SceneEntry] = []
    """Ordered scene entries matching PyMOL's ``get_scene_list()``."""
    self._current_name: str = ""
    """Name of the scene currently active in PyMOL, or empty string."""
    self._rename_handler: Callable[[int, str], bool] | None = None
    """Optional callback validating and applying inline scene renames."""

  def set_rename_handler(
      self, handler: Callable[[int, str], bool] | None
  ) -> None:
    """Registers the callback invoked when an inline edit commits.

    Args:
      handler: Callable taking ``(row, proposed_name)`` and returning True if
        the rename succeeded.
    """
    self._rename_handler = handler

  def rowCount(
      self, parent: QtCore.QModelIndex = QtCore.QModelIndex()
  ) -> int:
    """Returns the number of scenes at the root level.

    Args:
      parent: Parent model index.

    Returns:
      Number of scenes when ``parent`` is invalid, else 0.
    """
    if parent.isValid():
      return 0
    return len(self._entries)

  def data(
      self,
      index: QtCore.QModelIndex,
      role: int = int(QtCore.Qt.ItemDataRole.DisplayRole),
  ):
    """Returns scene data for the requested model role.

    Args:
      index: Model index of the row.
      role: Qt item data role.

    Returns:
      The requested role value, or None when unavailable.
    """
    if not index.isValid() or not (0 <= index.row() < len(self._entries)):
      return None
    tmp_entry = self._entries[index.row()]
    if role in (
        int(QtCore.Qt.ItemDataRole.DisplayRole),
        int(QtCore.Qt.ItemDataRole.EditRole),
    ):
      return tmp_entry.name
    if role == int(QtCore.Qt.ItemDataRole.ToolTipRole):
      return tmp_entry.message or None
    if role == PIXMAP_ROLE:
      return tmp_entry.pixmap
    if role == IS_CURRENT_ROLE:
      return tmp_entry.name == self._current_name
    return None

  def flags(self, index: QtCore.QModelIndex) -> QtCore.Qt.ItemFlag:
    """Returns item interaction flags for rows and root drop targets.

    Args:
      index: Target model index.

    Returns:
      Flags enabling selection, editing, and drag without dropping onto items.
    """
    if not index.isValid():
      return QtCore.Qt.ItemFlag.ItemIsDropEnabled
    return (
        QtCore.Qt.ItemFlag.ItemIsEnabled
        | QtCore.Qt.ItemFlag.ItemIsSelectable
        | QtCore.Qt.ItemFlag.ItemIsEditable
        | QtCore.Qt.ItemFlag.ItemIsDragEnabled
    )

  def entry_at(self, row: int) -> _SceneEntry | None:
    """Returns the entry at ``row`` when in bounds.

    Args:
      row: Zero-based row index.

    Returns:
      The ``_SceneEntry`` or None.
    """
    if 0 <= row < len(self._entries):
      return self._entries[row]
    return None

  def row_for_name(self, name: str) -> int:
    """Finds the row index for a scene name.

    Args:
      name: Scene name to locate.

    Returns:
      Zero-based row index, or -1 when absent.
    """
    for tmp_row, tmp_entry in enumerate(self._entries):
      if tmp_entry.name == name:
        return tmp_row
    return -1

  def names(self) -> list[str]:
    """Returns the ordered list of scene names in the model.

    Returns:
      List of scene names.
    """
    return [tmp_entry.name for tmp_entry in self._entries]

  def set_entries(
      self, entries: list[_SceneEntry], current_name: str
  ) -> bool:
    """Replaces the model's entries, resetting only when scene names change.

    Args:
      entries: New ordered entries.
      current_name: Currently active PyMOL scene name.

    Returns:
      True if the row list structure changed (reset performed), else False.
    """
    tmp_old_names = [tmp_entry.name for tmp_entry in self._entries]
    tmp_new_names = [tmp_entry.name for tmp_entry in entries]
    if tmp_old_names != tmp_new_names:
      self.beginResetModel()
      self._entries = list(entries)
      self._current_name = current_name
      self.endResetModel()
      return True
    self._entries = list(entries)
    self._current_name = current_name
    if self._entries:
      self.dataChanged.emit(
          self.index(0, 0),
          self.index(len(self._entries) - 1, 0),
          [
              PIXMAP_ROLE,
              IS_CURRENT_ROLE,
              int(QtCore.Qt.ItemDataRole.ToolTipRole),
          ],
      )
    return False

  def update_current(self, current_name: str) -> None:
    """Updates the highlighted current scene without resetting the model.

    Args:
      current_name: Currently active PyMOL scene name.
    """
    if self._current_name == current_name:
      return
    self._current_name = current_name
    if self._entries:
      self.dataChanged.emit(
          self.index(0, 0),
          self.index(len(self._entries) - 1, 0),
          [IS_CURRENT_ROLE],
      )

  def setData(
      self,
      index: QtCore.QModelIndex,
      value: object,
      role: int = int(QtCore.Qt.ItemDataRole.EditRole),
  ) -> bool:
    """Delegates committed inline edits to the registered rename handler.

    Args:
      index: Model index being edited.
      value: Committed editor text.
      role: Qt item data role.

    Returns:
      True when the rename succeeded, else False.
    """
    if (
        not index.isValid()
        or role != int(QtCore.Qt.ItemDataRole.EditRole)
        or self._rename_handler is None
    ):
      return False
    return self._rename_handler(index.row(), str(value))

  def rename_at(self, row: int, new_name: str, current_name: str) -> None:
    """Updates the cached scene name in place after a PyMOL rename.

    Args:
      row: Zero-based row index to rename.
      new_name: Accepted new scene name.
      current_name: Updated ``scene_current_name`` in PyMOL.
    """
    if not (0 <= row < len(self._entries)):
      return
    self._entries[row].name = new_name
    self._current_name = current_name
    tmp_index = self.index(row, 0)
    self.dataChanged.emit(tmp_index, tmp_index)

  def supportedDropActions(self) -> QtCore.Qt.DropAction:
    """Restricts drag-and-drop reordering to move operations.

    Returns:
      ``Qt.DropAction.MoveAction``.
    """
    return QtCore.Qt.DropAction.MoveAction

  def mimeTypes(self) -> list[str]:
    """Lists MIME formats produced for dragging scene rows.

    Returns:
      Single-element list containing :data:`SCENE_ROW_MIME`.
    """
    return [SCENE_ROW_MIME]

  def mimeData(self, indexes: list[QtCore.QModelIndex]) -> QtCore.QMimeData:
    """Encodes the dragged row index into ``QMimeData``.

    Args:
      indexes: Selected model indexes being dragged.

    Returns:
      ``QMimeData`` carrying the source row index.
    """
    tmp_mime = QtCore.QMimeData()
    if indexes and indexes[0].isValid():
      tmp_payload = str(indexes[0].row()).encode("ascii")
      tmp_mime.setData(SCENE_ROW_MIME, tmp_payload)
    return tmp_mime

  def move_row(self, source_row: int, destination_row: int) -> bool:
    """Moves one entry from ``source_row`` to ``destination_row``.

    Args:
      source_row: Current zero-based row index.
      destination_row: Final zero-based row index after the move.

    Returns:
      True when a move occurred, False when indices are invalid or equal.
    """
    tmp_count = len(self._entries)
    if (
        not (0 <= source_row < tmp_count)
        or not (0 <= destination_row < tmp_count)
        or source_row == destination_row
    ):
      return False
    tmp_qt_target = (
        destination_row + 1
        if destination_row > source_row
        else destination_row
    )
    self.beginMoveRows(
        QtCore.QModelIndex(),
        source_row,
        source_row,
        QtCore.QModelIndex(),
        tmp_qt_target,
    )
    tmp_entry = self._entries.pop(source_row)
    self._entries.insert(destination_row, tmp_entry)
    self.endMoveRows()
    return True


class _SceneItemDelegate(QtWidgets.QStyledItemDelegate):
  """Paints modern rounded scene cards, HiDPI thumbnails, and hover actions."""

  def __init__(self, parent: QtCore.QObject | None = None) -> None:
    """Initializes palette, hover tracking, and HiDPI thumbnail cache.

    Args:
      parent: Optional Qt parent object.
    """
    super().__init__(parent)
    self._palette = _theme.palette_for(_theme.detect_color_scheme())
    """Active semantic theme palette used for custom painting."""
    self._hovered_row = -1
    """Row index currently under the pointer, or -1."""
    self._hovered_action: str | None = None
    """Hovered row action key (``drag``, ``rename``, ``update``, ``delete``)."""
    self._editing_row = -1
    """Row index currently holding an active inline editor, or -1."""
    self._dragged_row = -1
    """Row index currently dimmed while being dragged, or -1."""
    self._scaled_cache: dict[tuple[int, int, int, int], QtGui.QPixmap] = {}
    """Bounded HiDPI scaled pixmap cache keyed by source key, size, and DPR."""
    self._colors: dict[str, QtGui.QColor] = {}
    """Pre-resolved ``QColor`` cache populated whenever the palette changes."""
    self._tooltip_filter: QtCore.QObject | None = None
    """Optional event filter attached to inline editors for rounded tooltips."""
    self._resolve_colors()

  def set_tooltip_filter(
      self, tooltip_filter: QtCore.QObject | None
  ) -> None:
    """Sets the scoped tooltip event filter for newly created editors.

    Args:
      tooltip_filter: Event filter routing tooltips to ``_RoundedToolTip``.
    """
    self._tooltip_filter = tooltip_filter

  def _resolve_colors(self) -> None:
    """Caches parsed ``QColor`` values for every token on ``self._palette``."""
    self._colors = {
        tmp_field.name: _theme.parse_color(
            getattr(self._palette, tmp_field.name)
        )
        for tmp_field in dataclasses.fields(self._palette)
    }

  def _color(self, token_name: str) -> QtGui.QColor:
    """Returns a cached ``QColor`` for ``token_name``.

    Args:
      token_name: Field name on ``_theme.ThemePalette``.

    Returns:
      Pre-resolved ``QtGui.QColor`` instance.
    """
    return self._colors[token_name]

  def set_palette(self, palette: _theme.ThemePalette) -> None:
    """Updates the color palette used when painting scene cards.

    Args:
      palette: Active dark or light theme palette.
    """
    self._palette = palette
    self._resolve_colors()

  def set_hover_state(self, row: int, action: str | None = None) -> None:
    """Updates which row and inline action button appear hovered.

    Args:
      row: Zero-based hovered row index, or -1 when pointer left.
      action: Hovered control key (``drag``, ``rename``, ``update``,
        ``delete``), or None.
    """
    self._hovered_row = row
    self._hovered_action = action

  def set_editing_row(self, row: int) -> None:
    """Tracks the row whose inline editor is open so action pills hide.

    Args:
      row: Zero-based editing row index, or -1 when closed.
    """
    self._editing_row = row

  def set_dragged_row(self, row: int) -> None:
    """Marks the row currently being dragged so it renders dimmed.

    Args:
      row: Dragged zero-based row index, or -1 when idle.
    """
    self._dragged_row = row

  def clear_cache(self) -> None:
    """Clears cached HiDPI scaled thumbnails after DPR or palette updates."""
    self._scaled_cache.clear()

  def _card_fonts(
      self, base_font: QtGui.QFont
  ) -> tuple[QtGui.QFont, QtGui.QFont]:
    """Builds matched title and metadata fonts scaling with ``base_font``.

    Keeps exact ``13 px`` / ``11 px`` metrics at standard desktop font sizes and
    scales proportionally for larger accessibility fonts.

    Args:
      base_font: View option font.

    Returns:
      Tuple of ``(title_font, metadata_font)``.
    """
    tmp_base_height = QtGui.QFontMetrics(base_font).height()
    tmp_title_size = (
        13 if tmp_base_height <= 19 else max(13, tmp_base_height - 4)
    )
    tmp_meta_size = max(11, round(tmp_title_size * 0.85))
    tmp_title_font = QtGui.QFont(base_font)
    tmp_title_font.setPixelSize(tmp_title_size)
    tmp_meta_font = QtGui.QFont(base_font)
    tmp_meta_font.setPixelSize(tmp_meta_size)
    tmp_meta_font.setWeight(QtGui.QFont.Weight.Normal)
    return tmp_title_font, tmp_meta_font

  def sizeHint(
      self,
      option: QtWidgets.QStyleOptionViewItem,
      _index: QtCore.QModelIndex,
  ) -> QtCore.QSize:
    """Returns a card slot size expanding smoothly for larger system fonts.

    Args:
      option: Style options carrying the active view font.
      _index: Model index (unused).

    Returns:
      Preferred card slot size at least ``320 x ROW_HEIGHT``.
    """
    tmp_title_font, tmp_meta_font = self._card_fonts(option.font)
    tmp_title_font.setWeight(QtGui.QFont.Weight.DemiBold)
    tmp_line1_bottom = max(
        11 + QtGui.QFontMetrics(tmp_title_font).height(),
        8 + EDITOR_HEIGHT,
    )
    tmp_content_height = (
        tmp_line1_bottom
        + 6
        + QtGui.QFontMetrics(tmp_meta_font).height()
        + 10
    )
    tmp_height = max(ROW_HEIGHT, tmp_content_height + 8)
    return QtCore.QSize(320, tmp_height)

  def card_rect(self, row_rect: QtCore.QRect) -> QtCore.QRect:
    """Computes the inner rounded card bounding box aligned to the 10 px grid.

    Args:
      row_rect: Outer bounding rectangle of the row slot.

    Returns:
      Card rectangle inset horizontally by 10 px and vertically by 4 px.
    """
    return QtCore.QRect(
        row_rect.left() + 10,
        row_rect.top() + 4,
        max(0, row_rect.width() - 20),
        max(0, row_rect.height() - 8),
    )

  def thumbnail_rect(self, row_rect: QtCore.QRect) -> QtCore.QRect:
    """Computes the 16:9 thumbnail bounding rectangle inside ``row_rect``.

    Args:
      row_rect: Outer bounding rectangle of the row slot.

    Returns:
      ``THUMBNAIL_WIDTH`` by ``THUMBNAIL_HEIGHT`` rectangle right of the grip.
    """
    tmp_card = self.card_rect(row_rect)
    tmp_drag = self.drag_handle_rect(row_rect)
    tmp_top = tmp_card.top() + (tmp_card.height() - THUMBNAIL_HEIGHT) // 2
    return QtCore.QRect(
        tmp_drag.right() + 6,
        tmp_top,
        THUMBNAIL_WIDTH,
        THUMBNAIL_HEIGHT,
    )

  def delete_button_rect(self, row_rect: QtCore.QRect) -> QtCore.QRect:
    """Computes the hit target rectangle for the row's inline delete button.

    Args:
      row_rect: Outer bounding rectangle of the row slot.

    Returns:
      Square action rectangle near the card's bottom-right corner.
    """
    tmp_card = self.card_rect(row_rect)
    tmp_top = tmp_card.bottom() - ACTION_BUTTON_SIZE - 8
    tmp_left = tmp_card.right() - ACTION_BUTTON_SIZE - 8
    return QtCore.QRect(
        tmp_left, tmp_top, ACTION_BUTTON_SIZE, ACTION_BUTTON_SIZE
    )

  def rename_button_rect(self, row_rect: QtCore.QRect) -> QtCore.QRect:
    """Computes the hit target rectangle for the row's inline rename button.

    Args:
      row_rect: Outer bounding rectangle of the row slot.

    Returns:
      Square action rectangle immediately left of the delete button.
    """
    tmp_delete = self.delete_button_rect(row_rect)
    tmp_left = tmp_delete.left() - ACTION_BUTTON_SIZE - 2
    return QtCore.QRect(
        tmp_left,
        tmp_delete.top(),
        ACTION_BUTTON_SIZE,
        ACTION_BUTTON_SIZE,
    )

  def update_button_rect(self, row_rect: QtCore.QRect) -> QtCore.QRect:
    """Computes the hit target rectangle for the row's inline update button.

    Args:
      row_rect: Outer bounding rectangle of the row slot.

    Returns:
      Square action rectangle immediately left of the rename button.
    """
    tmp_rename = self.rename_button_rect(row_rect)
    tmp_left = tmp_rename.left() - ACTION_BUTTON_SIZE - 2
    return QtCore.QRect(
        tmp_left,
        tmp_rename.top(),
        ACTION_BUTTON_SIZE,
        ACTION_BUTTON_SIZE,
    )

  def drag_handle_rect(self, row_rect: QtCore.QRect) -> QtCore.QRect:
    """Computes the hit target rectangle for the row's outer-left drag grip.

    Args:
      row_rect: Outer bounding rectangle of the row slot.

    Returns:
      Square drag-handle rectangle centered vertically on the card's left rail.
    """
    tmp_card = self.card_rect(row_rect)
    tmp_top = tmp_card.top() + (tmp_card.height() - ACTION_BUTTON_SIZE) // 2
    tmp_left = tmp_card.left() + 6
    return QtCore.QRect(
        tmp_left, tmp_top, ACTION_BUTTON_SIZE, ACTION_BUTTON_SIZE
    )

  def text_rect(self, row_rect: QtCore.QRect) -> QtCore.QRect:
    """Computes the title and metadata content area inside a scene card.

    Args:
      row_rect: Outer bounding rectangle of the row slot.

    Returns:
      Content rectangle for scene title and metadata lines.
    """
    tmp_card = self.card_rect(row_rect)
    tmp_thumb = self.thumbnail_rect(row_rect)
    tmp_left = tmp_thumb.right() + 12
    tmp_right = tmp_card.right() - 10
    return QtCore.QRect(
        tmp_left,
        tmp_card.top() + 8,
        max(0, tmp_right - tmp_left + 1),
        max(20, tmp_card.height() - 16),
    )

  def editor_rect(self, row_rect: QtCore.QRect) -> QtCore.QRect:
    """Computes a compact single-line geometry for the inline rename box.

    Args:
      row_rect: Outer bounding rectangle of the row slot.

    Returns:
      Compact ``EDITOR_HEIGHT`` rectangle aligned to the scene title line.
    """
    tmp_card = self.card_rect(row_rect)
    tmp_thumb = self.thumbnail_rect(row_rect)
    tmp_left = tmp_thumb.right() + 10
    tmp_right = tmp_card.right() - 10
    return QtCore.QRect(
        tmp_left,
        tmp_card.top() + 8,
        max(0, tmp_right - tmp_left),
        EDITOR_HEIGHT,
    )

  def _scaled_thumbnail(
      self,
      pixmap: QtGui.QPixmap,
      target_size: QtCore.QSize,
      device_scale: float,
  ) -> QtGui.QPixmap:
    """Scales ``pixmap`` cleanly at physical resolution and caches the result.

    Args:
      pixmap: Source scene thumbnail pixmap.
      target_size: Logical pixel target dimensions.
      device_scale: Active painter device pixel ratio.

    Returns:
      Crisply scaled ``QPixmap`` tagged with ``device_scale``.
    """
    if pixmap.isNull():
      return pixmap
    tmp_scale = max(1.0, float(device_scale))
    tmp_cache_key = (
        int(pixmap.cacheKey()),
        target_size.width(),
        target_size.height(),
        round(tmp_scale * 100),
    )
    tmp_cached = self._scaled_cache.get(tmp_cache_key)
    if tmp_cached is not None:
      return tmp_cached
    tmp_physical_width = max(1, round(target_size.width() * tmp_scale))
    tmp_physical_height = max(1, round(target_size.height() * tmp_scale))
    tmp_scaled = pixmap.scaled(
        QtCore.QSize(tmp_physical_width, tmp_physical_height),
        QtCore.Qt.AspectRatioMode.KeepAspectRatio,
        QtCore.Qt.TransformationMode.SmoothTransformation,
    )
    tmp_scaled.setDevicePixelRatio(tmp_scale)
    if len(self._scaled_cache) >= MAX_SCALED_CACHE_ENTRIES:
      self._scaled_cache.clear()
    self._scaled_cache[tmp_cache_key] = tmp_scaled
    return tmp_scaled

  def _paint_card_surface(
      self,
      painter: QtGui.QPainter,
      card: QtCore.QRect,
      selected: bool,
      current: bool,
      hovered: bool,
      device_scale: float,
  ) -> None:
    """Paints the card container, border state, and active indicator bar.

    Args:
      painter: Active Qt painter.
      card: Inner card rectangle.
      selected: Whether the row holds Qt selection focus.
      current: Whether the row represents PyMOL's active scene.
      hovered: Whether the pointer is currently over the row.
      device_scale: Active physical pixel ratio for crisp border snapping.
    """
    if current:
      tmp_fill = self._color("accent_subtle")
      tmp_border = self._color("accent" if selected else "accent_border")
      tmp_stroke = _aligned_stroke_width(
          1.5 if selected else 1.25, device_scale
      )
    elif selected:
      tmp_fill = self._color("surface_card_hover")
      tmp_border = self._color("focus_ring")
      tmp_stroke = _aligned_stroke_width(1.5, device_scale)
    elif hovered:
      tmp_fill = self._color("surface_card_hover")
      tmp_border = self._color("border_strong")
      tmp_stroke = _aligned_stroke_width(1.0, device_scale)
    else:
      tmp_fill = self._color("surface_card")
      tmp_border = self._color("border_subtle")
      tmp_stroke = _aligned_stroke_width(1.0, device_scale)

    tmp_card_float = _aligned_stroke_rect(card, tmp_stroke, device_scale)
    painter.setPen(QtGui.QPen(tmp_border, tmp_stroke))
    painter.setBrush(tmp_fill)
    painter.drawRoundedRect(tmp_card_float, CARD_RADIUS, CARD_RADIUS)

    if current:
      tmp_bar_left = _snap_to_device(card.left() + 3.0, device_scale)
      tmp_bar_top = _snap_to_device(card.top() + 12.0, device_scale)
      tmp_bar_width = _aligned_stroke_width(3.0, device_scale)
      tmp_bar_height = _snap_to_device(
          max(8.0, float(card.height() - 24)), device_scale
      )
      tmp_bar = QtCore.QRectF(
          tmp_bar_left, tmp_bar_top, tmp_bar_width, tmp_bar_height
      )
      painter.setPen(QtCore.Qt.PenStyle.NoPen)
      painter.setBrush(self._color("accent"))
      painter.drawRoundedRect(tmp_bar, 1.5, 1.5)

  def _paint_thumbnail(
      self,
      painter: QtGui.QPainter,
      thumb_rect: QtCore.QRect,
      pixmap: object,
      device_scale: float,
  ) -> None:
    """Paints a clipped 16:9 HiDPI thumbnail or modern placeholder frame.

    Args:
      painter: Active Qt painter.
      thumb_rect: Target thumbnail rectangle.
      pixmap: Cached ``QPixmap`` or None.
      device_scale: Active painter device pixel ratio.
    """
    tmp_stroke = _aligned_stroke_width(1.0, device_scale)
    tmp_thumb_float = _aligned_stroke_rect(
        thumb_rect, tmp_stroke, device_scale
    )
    tmp_clip = QtGui.QPainterPath()
    tmp_clip.addRoundedRect(
        tmp_thumb_float, THUMBNAIL_RADIUS, THUMBNAIL_RADIUS
    )

    painter.save()
    painter.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform, True)
    painter.setClipPath(tmp_clip)
    if isinstance(pixmap, QtGui.QPixmap) and not pixmap.isNull():
      painter.fillRect(thumb_rect, self._color("surface_well"))
      tmp_scaled = self._scaled_thumbnail(
          pixmap, thumb_rect.size(), device_scale
      )
      tmp_scaled_scale = (
          max(1.0, float(tmp_scaled.devicePixelRatioF()))
          if hasattr(tmp_scaled, "devicePixelRatioF")
          else 1.0
      )
      tmp_logical_width = tmp_scaled.width() / tmp_scaled_scale
      tmp_logical_height = tmp_scaled.height() / tmp_scaled_scale
      tmp_draw_left = _snap_to_device(
          thumb_rect.left() + (thumb_rect.width() - tmp_logical_width) / 2.0,
          device_scale,
      )
      tmp_draw_top = _snap_to_device(
          thumb_rect.top() + (thumb_rect.height() - tmp_logical_height) / 2.0,
          device_scale,
      )
      painter.drawPixmap(
          QtCore.QPointF(tmp_draw_left, tmp_draw_top), tmp_scaled
      )
    else:
      painter.fillRect(thumb_rect, self._color("surface_placeholder"))
      tmp_icon_side = 28.0
      tmp_icon_rect = QtCore.QRectF(
          _snap_to_device(
              thumb_rect.center().x() - tmp_icon_side / 2.0, device_scale
          ),
          _snap_to_device(
              thumb_rect.center().y() - tmp_icon_side / 2.0, device_scale
          ),
          tmp_icon_side,
          tmp_icon_side,
      )
      _icons.draw_camera(painter, tmp_icon_rect, self._color("text_muted"))
    painter.restore()

    painter.setPen(QtGui.QPen(self._color("border_thumbnail"), tmp_stroke))
    painter.setBrush(QtCore.Qt.BrushStyle.NoBrush)
    painter.drawRoundedRect(
        tmp_thumb_float, THUMBNAIL_RADIUS, THUMBNAIL_RADIUS
    )

  def _paint_text_content(
      self,
      painter: QtGui.QPainter,
      row_rect: QtCore.QRect,
      base_font: QtGui.QFont,
      row_index: int,
      name: str,
      message: str,
      current: bool,
      show_actions: bool,
      editing: bool,
  ) -> None:
    """Paints scene title, Scene #X subtitle, and inline rename hint.

    Args:
      painter: Active Qt painter.
      row_rect: Outer row slot rectangle.
      base_font: View option font.
      row_index: Zero-based scene order index.
      name: Scene name.
      message: Optional scene message.
      current: Whether this scene is currently active in PyMOL.
      show_actions: Whether trailing action buttons occupy the right edge.
      editing: True while the row's inline rename editor is active.
    """
    tmp_card = self.card_rect(row_rect)
    tmp_base_area = self.text_rect(row_rect)
    tmp_title_width = tmp_base_area.width()
    if tmp_title_width <= 4:
      return

    tmp_title_font, tmp_meta_font = self._card_fonts(base_font)
    tmp_title_font.setWeight(
        QtGui.QFont.Weight.DemiBold
        if current
        else QtGui.QFont.Weight.Medium
    )
    tmp_title_metrics = QtGui.QFontMetrics(tmp_title_font)
    tmp_meta_metrics = QtGui.QFontMetrics(tmp_meta_font)
    tmp_title_height = tmp_title_metrics.height()
    tmp_meta_height = tmp_meta_metrics.height()

    tmp_title_rect = QtCore.QRect(
        tmp_base_area.left(),
        tmp_card.top() + 11,
        tmp_title_width,
        tmp_title_height,
    )
    if not editing:
      painter.setFont(tmp_title_font)
      painter.setPen(self._color("text_primary"))
      painter.drawText(
          tmp_title_rect,
          QtCore.Qt.AlignmentFlag.AlignVCenter
          | QtCore.Qt.AlignmentFlag.AlignLeft,
          tmp_title_metrics.elidedText(
              name,
              QtCore.Qt.TextElideMode.ElideRight,
              tmp_title_rect.width(),
          ),
      )

    tmp_line2_top = max(
        tmp_title_rect.bottom() + 1 + 6,
        self.editor_rect(row_rect).bottom() + 1 + 6,
    )

    tmp_actions_overlap_line2 = (
        show_actions
        and tmp_line2_top + tmp_meta_height
        > self.update_button_rect(row_rect).top() - 2
    )
    tmp_meta_right = (
        self.update_button_rect(row_rect).left() - 6
        if tmp_actions_overlap_line2
        else tmp_card.right() - 10
    )
    if editing:
      tmp_hint_text = _RENAME_HINT_TEXT
      tmp_hint_font = QtGui.QFont(base_font)
      tmp_hint_font.setPixelSize(10)
      tmp_hint_font.setWeight(QtGui.QFont.Weight.Normal)
      tmp_hint_metrics = QtGui.QFontMetrics(tmp_hint_font)
      tmp_hint_width = tmp_hint_metrics.horizontalAdvance(tmp_hint_text)
      tmp_scene_width = tmp_meta_metrics.horizontalAdvance(
          f"Scene #{row_index + 1}"
      )
      tmp_hint_right = tmp_card.right() - 10
      tmp_min_hint_left = tmp_base_area.left() + tmp_scene_width + 6
      tmp_hint_left = max(
          tmp_min_hint_left, tmp_hint_right - tmp_hint_width + 1
      )
      tmp_available_width = tmp_hint_right - tmp_hint_left + 1
      if tmp_available_width >= 48:
        tmp_meta_right = min(tmp_meta_right, tmp_hint_left - 8)
        tmp_rendered_hint = (
            tmp_hint_text
            if tmp_hint_width <= tmp_available_width
            else tmp_hint_metrics.elidedText(
                tmp_hint_text,
                QtCore.Qt.TextElideMode.ElideRight,
                tmp_available_width,
            )
        )
        tmp_hint_rect = QtCore.QRect(
            tmp_hint_left,
            tmp_line2_top,
            tmp_available_width,
            tmp_meta_height,
        )
        painter.setFont(tmp_hint_font)
        painter.setPen(self._color("text_secondary"))
        painter.drawText(
            tmp_hint_rect,
            QtCore.Qt.AlignmentFlag.AlignVCenter
            | QtCore.Qt.AlignmentFlag.AlignRight,
            tmp_rendered_hint,
        )

    tmp_first_line = message.splitlines()[0].strip() if message.strip() else ""
    tmp_meta_text = (
        f"Scene #{row_index + 1} · {tmp_first_line}"
        if tmp_first_line
        else f"Scene #{row_index + 1}"
    )

    tmp_meta_width = max(0, tmp_meta_right - tmp_base_area.left() + 1)
    tmp_meta_rect = QtCore.QRect(
        tmp_base_area.left(),
        tmp_line2_top,
        tmp_meta_width,
        tmp_meta_height,
    )
    if tmp_meta_width > 0:
      painter.setFont(tmp_meta_font)
      painter.setPen(
          self._color("accent_text" if current else "text_secondary")
      )
      painter.drawText(
          tmp_meta_rect,
          QtCore.Qt.AlignmentFlag.AlignVCenter
          | QtCore.Qt.AlignmentFlag.AlignLeft,
          tmp_meta_metrics.elidedText(
              tmp_meta_text,
              QtCore.Qt.TextElideMode.ElideRight,
              tmp_meta_rect.width(),
          ),
      )

  def _paint_icon_button(
      self,
      painter: QtGui.QPainter,
      rectangle: QtCore.QRect,
      drawer: _icons.IconDrawer,
      icon_role: str,
      hovered: bool,
      device_scale: float,
      danger: bool = False,
  ) -> None:
    """Paints a square icon button with an optional rounded hover pill.

    Args:
      painter: Active Qt painter.
      rectangle: Button hit-target rectangle.
      drawer: Vector icon drawer callable.
      icon_role: Palette token name used for the foreground glyph.
      hovered: True when the button is currently under the pointer.
      device_scale: Active physical pixel ratio for crisp borders.
      danger: True to use the danger fill pill instead of card border.
    """
    if hovered:
      if danger:
        painter.setPen(QtCore.Qt.PenStyle.NoPen)
        painter.setBrush(self._color("danger_subtle"))
        painter.drawRoundedRect(QtCore.QRectF(rectangle), 6.0, 6.0)
      else:
        tmp_stroke = _aligned_stroke_width(1.0, device_scale)
        painter.setPen(QtGui.QPen(self._color("border_strong"), tmp_stroke))
        painter.setBrush(self._color("surface_card"))
        painter.drawRoundedRect(
            _aligned_stroke_rect(rectangle, tmp_stroke, device_scale),
            6.0,
            6.0,
        )
    drawer(
        painter,
        QtCore.QRectF(rectangle).adjusted(3.0, 3.0, -3.0, -3.0),
        self._color(icon_role),
    )

  def _paint_action_buttons(
      self,
      painter: QtGui.QPainter,
      row_rect: QtCore.QRect,
      row_index: int,
      device_scale: float,
  ) -> None:
    """Paints Update, Rename, and Delete icon buttons when hovered/selected.

    Args:
      painter: Active Qt painter.
      row_rect: Outer row slot rectangle.
      row_index: Zero-based row index being painted.
      device_scale: Active physical pixel ratio for crisp button borders.
    """
    tmp_hovered = self._hovered_row == row_index
    tmp_buttons = (
        (
            "update",
            self.update_button_rect(row_rect),
            _icons.draw_refresh,
            False,
        ),
        (
            "rename",
            self.rename_button_rect(row_rect),
            _icons.draw_rename,
            False,
        ),
        ("delete", self.delete_button_rect(row_rect), _icons.draw_trash, True),
    )
    for tmp_action, tmp_rectangle, tmp_drawer, tmp_danger in tmp_buttons:
      tmp_button_hovered = tmp_hovered and self._hovered_action == tmp_action
      if tmp_button_hovered:
        tmp_role = "danger" if tmp_danger else "text_primary"
      else:
        tmp_role = "text_secondary"
      self._paint_icon_button(
          painter,
          tmp_rectangle,
          tmp_drawer,
          tmp_role,
          tmp_button_hovered,
          device_scale,
          danger=tmp_danger,
      )

  def _paint_drag_handle(
      self,
      painter: QtGui.QPainter,
      row_rect: QtCore.QRect,
      row_index: int,
      device_scale: float,
  ) -> None:
    """Paints the outer-left six-dot drag-reorder grip icon on a scene card.

    Args:
      painter: Active Qt painter.
      row_rect: Outer row slot rectangle.
      row_index: Zero-based row index being painted.
      device_scale: Active physical pixel ratio for crisp hover pill borders.
    """
    tmp_row_hovered = self._hovered_row == row_index
    tmp_drag_hovered = tmp_row_hovered and self._hovered_action == "drag"
    tmp_icon_role = (
        "text_primary"
        if tmp_drag_hovered
        else ("text_secondary" if tmp_row_hovered else "text_muted")
    )
    self._paint_icon_button(
        painter,
        self.drag_handle_rect(row_rect),
        _icons.draw_drag_grip,
        tmp_icon_role,
        tmp_drag_hovered,
        device_scale,
    )

  def paint(
      self,
      painter: QtGui.QPainter,
      option: QtWidgets.QStyleOptionViewItem,
      index: QtCore.QModelIndex,
  ) -> None:
    """Paints a single modern scene card row.

    Args:
      painter: Active Qt painter.
      option: Style options for the row.
      index: Model index of the scene row.
    """
    painter.save()
    painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
    tmp_row_index = index.row()
    if tmp_row_index == self._dragged_row:
      painter.setOpacity(0.4)

    tmp_selected = bool(
        option.state & QtWidgets.QStyle.StateFlag.State_Selected
    )
    tmp_current = bool(index.data(IS_CURRENT_ROLE))
    tmp_hovered = self._hovered_row == tmp_row_index
    tmp_editing = tmp_row_index == self._editing_row
    tmp_show_actions = (tmp_hovered or tmp_selected) and not tmp_editing
    tmp_scale = _icons.painter_device_scale(painter)

    tmp_card = self.card_rect(option.rect)
    self._paint_card_surface(
        painter, tmp_card, tmp_selected, tmp_current, tmp_hovered, tmp_scale
    )
    self._paint_thumbnail(
        painter,
        self.thumbnail_rect(option.rect),
        index.data(PIXMAP_ROLE),
        tmp_scale,
    )

    tmp_message = str(
        index.data(int(QtCore.Qt.ItemDataRole.ToolTipRole)) or ""
    )
    self._paint_text_content(
        painter,
        option.rect,
        option.font,
        tmp_row_index,
        str(index.data() or ""),
        tmp_message,
        tmp_current,
        tmp_show_actions,
        tmp_editing,
    )

    if not tmp_editing:
      self._paint_drag_handle(painter, option.rect, tmp_row_index, tmp_scale)
    if tmp_show_actions:
      self._paint_action_buttons(
          painter, option.rect, tmp_row_index, tmp_scale
      )
    painter.restore()

  def createEditor(
      self,
      parent: QtWidgets.QWidget,
      _option: QtWidgets.QStyleOptionViewItem,
      _index: QtCore.QModelIndex,
  ) -> QtWidgets.QLineEdit:
    """Creates a compact styled ``QLineEdit`` for inline scene renaming.

    Args:
      parent: Viewport widget owning the editor.
      _option: Style options (unused).
      _index: Model index (unused).

    Returns:
      Configured ``QLineEdit`` with objectName ``scenes_inline_editor``.
    """
    tmp_editor = QtWidgets.QLineEdit(parent)
    tmp_editor.setObjectName("scenes_inline_editor")
    tmp_editor.setFrame(False)
    tmp_editor.setMaxLength(scenes.MAX_SCENE_NAME_LENGTH)
    tmp_editor.setPlaceholderText(
        f"ASCII only, max {scenes.MAX_SCENE_NAME_LENGTH} chars"
    )
    tmp_editor.setToolTip(
        f"Printable ASCII only (max {scenes.MAX_SCENE_NAME_LENGTH} characters)"
    )
    tmp_editor.setValidator(
        QtGui.QRegularExpressionValidator(
            QtCore.QRegularExpression(r"[\x20-\x7E]*"),
            tmp_editor,
        )
    )
    if self._tooltip_filter is not None:
      tmp_editor.installEventFilter(self._tooltip_filter)
    return tmp_editor

  def updateEditorGeometry(
      self,
      editor: QtWidgets.QWidget,
      option: QtWidgets.QStyleOptionViewItem,
      _index: QtCore.QModelIndex,
  ) -> None:
    """Constrains the inline rename editor to the card's title line.

    Args:
      editor: Line edit widget created by Qt.
      option: Style options for the row.
      _index: Model index (unused).
    """
    editor.setGeometry(self.editor_rect(option.rect))


class _ScenesListView(QtWidgets.QListView):
  """List view enforcing recall, selection, hover actions, and themed menu."""

  recall_requested = QtCore.Signal(str)
  """Signal emitted with a scene name when clicked or activated via Enter."""

  update_requested = QtCore.Signal(str)
  """Signal emitted with a scene name from the row button or menu Update."""

  delete_requested = QtCore.Signal(str)
  """Signal emitted with a scene name from the row button, Delete, or menu."""

  reorder_requested = QtCore.Signal(int, int)
  """Signal emitted with ``(source_row, destination_row)`` on row drop."""

  def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
    """Configures scrolling, hover tracking, drag-drop, and edit triggers.

    Args:
      parent: Optional parent widget.
    """
    super().__init__(parent)
    self.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
    self.setEditTriggers(
        QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers
    )
    self.setSelectionMode(
        QtWidgets.QAbstractItemView.SelectionMode.SingleSelection
    )
    self.setVerticalScrollMode(
        QtWidgets.QAbstractItemView.ScrollMode.ScrollPerPixel
    )
    self.setVerticalScrollBarPolicy(
        QtCore.Qt.ScrollBarPolicy.ScrollBarAsNeeded
    )
    self.setHorizontalScrollBarPolicy(
        QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff
    )
    self.setUniformItemSizes(True)
    self.setMouseTracking(True)
    self.viewport().setMouseTracking(True)
    self.setViewportMargins(0, 4, 0, 4)
    self.setDragEnabled(True)
    self.setAcceptDrops(True)
    self.setDropIndicatorShown(False)
    self.setDragDropMode(
        QtWidgets.QAbstractItemView.DragDropMode.InternalMove
    )
    self.setDefaultDropAction(QtCore.Qt.DropAction.MoveAction)
    self._palette = _theme.palette_for(_theme.detect_color_scheme())
    """Active semantic color palette for view surfaces and context menu."""
    self._hovered_row = -1
    """Zero-based index of the currently hovered card, or -1."""
    self._hovered_action: str | None = None
    """Hovered inline action (``drag``, ``update``, ``rename``, ``delete``)."""
    self._press_position: QtCore.QPoint | None = None
    """Viewport position of the active left mouse press, if any."""
    self._pressed_index = QtCore.QModelIndex()
    """Model index hit on the active left mouse press."""
    self._pressed_action: str | None = None
    """Pressed control key (``drag``, ``update``, ``rename``, ``delete``)."""
    self._drop_slot: int | None = None
    """Insertion gap index painted during row drag, or None when idle."""
    self._show_tooltip_callback: Callable[..., None] | None = None
    """Optional callback displaying the panel's translucent rounded tooltip."""
    self._hide_tooltip_callback: Callable[[], None] | None = None
    """Optional callback hiding the panel's translucent rounded tooltip."""
    self._active_tooltip_rect_callback: (
        Callable[[], QtCore.QRect] | None
    ) = None
    """Optional callback returning the viewport rect for the open tooltip."""
    self._sync_viewport_palette()

  def set_tooltip_callbacks(
      self,
      show_callback: Callable[..., None],
      hide_callback: Callable[[], None],
      active_rectangle_callback: Callable[[], QtCore.QRect],
  ) -> None:
    """Wires panel-owned rounded tooltip handlers onto the scenes list view.

    Args:
      show_callback: Displays a rounded tooltip at a global point.
      hide_callback: Hides the currently open rounded tooltip.
      active_rectangle_callback: Returns the active viewport hit rectangle.
    """
    self._show_tooltip_callback = show_callback
    self._hide_tooltip_callback = hide_callback
    self._active_tooltip_rect_callback = active_rectangle_callback

  def _sync_viewport_palette(self) -> None:
    """Applies panel background roles directly to view and viewport palettes."""
    tmp_background = _theme.parse_color(self._palette.surface_panel)
    tmp_highlight = _theme.parse_color(self._palette.accent)
    tmp_highlighted_text = _theme.parse_color(self._palette.text_on_accent)
    for tmp_widget in (self, self.viewport()):
      tmp_qt_palette = tmp_widget.palette()
      tmp_qt_palette.setColor(QtGui.QPalette.ColorRole.Base, tmp_background)
      tmp_qt_palette.setColor(QtGui.QPalette.ColorRole.Window, tmp_background)
      tmp_qt_palette.setColor(QtGui.QPalette.ColorRole.Highlight, tmp_highlight)
      tmp_qt_palette.setColor(
          QtGui.QPalette.ColorRole.HighlightedText, tmp_highlighted_text
      )
      tmp_widget.setPalette(tmp_qt_palette)

  def apply_palette(self, palette: _theme.ThemePalette) -> None:
    """Applies ``palette`` to the view, viewport, and card delegate.

    Args:
      palette: Active dark or light theme palette.
    """
    self._palette = palette
    tmp_delegate = self.itemDelegate()
    if isinstance(tmp_delegate, _SceneItemDelegate):
      tmp_delegate.set_palette(palette)
    self._sync_viewport_palette()
    self.viewport().update()

  def _action_targets(
      self,
      delegate: _SceneItemDelegate,
      row_rectangle: QtCore.QRect,
  ) -> tuple[tuple[str, QtCore.QRect, str], ...]:
    """Returns hit rectangles and tooltip labels for row controls.

    Args:
      delegate: Card delegate computing row control rectangles.
      row_rectangle: Outer viewport rectangle of the row slot.

    Returns:
      Tuple of ``(action_key, rectangle, tooltip_text)`` entries.
    """
    return (
        (
            "drag",
            delegate.drag_handle_rect(row_rectangle),
            "Drag to reorder scene",
        ),
        (
            "delete",
            delegate.delete_button_rect(row_rectangle),
            "Delete scene",
        ),
        (
            "update",
            delegate.update_button_rect(row_rectangle),
            "Update scene with current view",
        ),
        (
            "rename",
            delegate.rename_button_rect(row_rectangle),
            "Rename scene",
        ),
    )

  def _action_at(
      self, index: QtCore.QModelIndex, position: QtCore.QPoint
  ) -> str | None:
    """Returns which inline card control contains ``position``, if any.

    Args:
      index: Row index under the pointer.
      position: Viewport coordinate.

    Returns:
      ``"drag"``, ``"rename"``, ``"update"``, ``"delete"``, or None.
    """
    if not index.isValid():
      return None
    tmp_delegate = self.itemDelegate()
    if not isinstance(tmp_delegate, _SceneItemDelegate):
      return None
    if (
        self.state() == QtWidgets.QAbstractItemView.State.EditingState
        and index.row() == tmp_delegate._editing_row
    ):
      return None
    tmp_row_rectangle = self.visualRect(index)
    for tmp_action, tmp_rectangle, _tmp_tooltip in self._action_targets(
        tmp_delegate, tmp_row_rectangle
    ):
      if tmp_rectangle.contains(position):
        return tmp_action
    return None

  def _clear_press_state(self) -> None:
    """Resets tracked left-button press position, index, and action key."""
    self._press_position = None
    self._pressed_index = QtCore.QModelIndex()
    self._pressed_action = None

  def _update_hover_at(self, position: QtCore.QPoint) -> None:
    """Updates hover row and control state from a viewport coordinate.

    Args:
      position: Viewport coordinate to hit-test.
    """
    tmp_index = self.indexAt(position)
    if tmp_index.isValid():
      self._update_hover(
          tmp_index.row(), self._action_at(tmp_index, position)
      )
    else:
      self._update_hover(-1, None)

  def cancel_edit(self) -> None:
    """Closes any open inline rename editor cleanly before a model reset."""
    tmp_delegate = self.itemDelegate()
    if isinstance(tmp_delegate, _SceneItemDelegate):
      tmp_delegate.set_editing_row(-1)
    for tmp_editor in self.findChildren(
        QtWidgets.QLineEdit, "scenes_inline_editor"
    ):
      tmp_editor.setObjectName("")
      self.closeEditor(
          tmp_editor,
          QtWidgets.QAbstractItemDelegate.EndEditHint.RevertModelCache,
      )
    self.setState(QtWidgets.QAbstractItemView.State.NoState)

  def reset(self) -> None:
    """Clears transient edit, hover, and press state when the model resets."""
    self.cancel_edit()
    self._update_hover(-1, None)
    self._clear_press_state()
    super().reset()

  def hideEvent(self, event: QtGui.QHideEvent) -> None:
    """Clears hover highlight and cursor state when the view is hidden.

    Args:
      event: Qt hide event.
    """
    self._update_hover(-1, None)
    self._clear_press_state()
    super().hideEvent(event)

  def _update_viewport_cursor(self) -> None:
    """Updates viewport cursor shape for drag-grip press, hover, and cards."""
    if self._pressed_action == "drag":
      tmp_cursor = QtCore.Qt.CursorShape.ClosedHandCursor
    elif self._hovered_row >= 0 and self._hovered_action == "drag":
      tmp_cursor = QtCore.Qt.CursorShape.OpenHandCursor
    elif self._hovered_row >= 0:
      tmp_cursor = QtCore.Qt.CursorShape.PointingHandCursor
    else:
      tmp_cursor = QtCore.Qt.CursorShape.ArrowCursor
    self.viewport().setCursor(tmp_cursor)

  def _update_hover(self, row: int, action: str | None) -> None:
    """Updates delegate hover state and repaints only affected rows.

    Args:
      row: Zero-based row under pointer, or -1.
      action: Hovered inline action identifier, or None.
    """
    if row == self._hovered_row and action == self._hovered_action:
      return
    tmp_previous_row = self._hovered_row
    self._hovered_row = row
    self._hovered_action = action
    tmp_delegate = self.itemDelegate()
    if isinstance(tmp_delegate, _SceneItemDelegate):
      tmp_delegate.set_hover_state(row, action)
    tmp_model = self.model()
    if tmp_model is not None:
      for tmp_dirty_row in {tmp_previous_row, row}:
        if 0 <= tmp_dirty_row < tmp_model.rowCount():
          self.viewport().update(
              self.visualRect(tmp_model.index(tmp_dirty_row, 0))
          )
    self._update_viewport_cursor()

  def _drop_slot_for_position(self, position: QtCore.QPoint) -> int:
    """Computes the vertical insertion slot index for a drag position.

    Args:
      position: Viewport coordinate of the cursor.

    Returns:
      Zero-based insertion slot in ``[0, rowCount]``.
    """
    tmp_model = self.model()
    if tmp_model is None or tmp_model.rowCount() == 0:
      return 0
    tmp_target_index = self.indexAt(position)
    if not tmp_target_index.isValid():
      return tmp_model.rowCount()
    if position.y() > self.visualRect(tmp_target_index).center().y():
      return tmp_target_index.row() + 1
    return tmp_target_index.row()

  def _is_internal_drag(
      self, source: object, mime: QtCore.QMimeData | None
  ) -> bool:
    """Returns True when a drag carries an internal scene row payload.

    Args:
      source: Qt drag source widget or None.
      mime: Drop or drag-move MIME payload.

    Returns:
      True when valid internal scene row drag data is present.
    """
    tmp_model = self.model()
    return (
        source in (self, None)
        and mime is not None
        and mime.hasFormat(SCENE_ROW_MIME)
        and tmp_model is not None
        and tmp_model.rowCount() > 0
    )

  def edit(
      self,
      index: QtCore.QModelIndex,
      trigger: QtWidgets.QAbstractItemView.EditTrigger = (
          QtWidgets.QAbstractItemView.EditTrigger.AllEditTriggers
      ),
      event: QtCore.QEvent | None = None,
  ) -> bool:
    """Suppresses card action pills whenever an inline rename editor opens.

    Args:
      index: Target scene index.
      trigger: Qt edit trigger initiating the edit.
      event: Optional triggering Qt event.

    Returns:
      True when Qt started editing ``index``.
    """
    tmp_started = super().edit(index, trigger, event)
    if tmp_started:
      tmp_delegate = self.itemDelegate()
      if isinstance(tmp_delegate, _SceneItemDelegate):
        tmp_delegate.set_editing_row(index.row())
      self._hovered_action = None
      self._update_viewport_cursor()
      self.viewport().update(self.visualRect(index))
    return tmp_started

  def closeEditor(
      self,
      editor: QtWidgets.QWidget,
      hint: QtWidgets.QAbstractItemDelegate.EndEditHint,
  ) -> None:
    """Restores normal row action pill state when the inline editor closes.

    Args:
      editor: Active editor widget being closed.
      hint: Qt end-of-edit hint.
    """
    tmp_delegate = self.itemDelegate()
    if isinstance(tmp_delegate, _SceneItemDelegate):
      tmp_delegate.set_editing_row(-1)
    super().closeEditor(editor, hint)
    self.viewport().update()

  def mouseMoveEvent(self, event: QtGui.QMouseEvent) -> None:
    """Tracks hover state or initiates grip-only drag when LeftButton is held.

    Args:
      event: Qt mouse move event.
    """
    if event.buttons() & QtCore.Qt.MouseButton.LeftButton:
      if self._pressed_action == "drag":
        super().mouseMoveEvent(event)
      else:
        event.accept()
      return
    if self.state() != QtWidgets.QAbstractItemView.State.EditingState:
      tmp_position = _event_point(event)
      if self._active_tooltip_rect_callback is not None:
        tmp_active_rectangle = self._active_tooltip_rect_callback()
        if (
            not tmp_active_rectangle.isNull()
            and not tmp_active_rectangle.contains(tmp_position)
            and self._hide_tooltip_callback is not None
        ):
          self._hide_tooltip_callback()
      self._update_hover_at(tmp_position)
    super().mouseMoveEvent(event)

  def leaveEvent(self, event: QtCore.QEvent) -> None:
    """Clears hover highlight and pointer cursor when leaving the view.

    Args:
      event: Qt leave event.
    """
    if self._hide_tooltip_callback is not None:
      self._hide_tooltip_callback()
    if self.state() != QtWidgets.QAbstractItemView.State.EditingState:
      self._update_hover(-1, None)
    super().leaveEvent(event)

  def viewportEvent(self, event: QtCore.QEvent) -> bool:
    """Shows translucent rounded tooltips for row actions and scene messages.

    Args:
      event: Qt viewport event.

    Returns:
      True when handled locally, else base class decision.
    """
    if event.type() == QtCore.QEvent.Type.ToolTip and isinstance(
        event, QtGui.QHelpEvent
    ):
      tmp_position = event.pos()
      tmp_index = self.indexAt(tmp_position)
      tmp_action = self._action_at(tmp_index, tmp_position)
      tmp_delegate = self.itemDelegate()
      if (
          tmp_action is not None
          and isinstance(tmp_delegate, _SceneItemDelegate)
          and self._show_tooltip_callback is not None
      ):
        tmp_row_rectangle = self.visualRect(tmp_index)
        for tmp_key, tmp_rectangle, tmp_label in self._action_targets(
            tmp_delegate, tmp_row_rectangle
        ):
          if tmp_key == tmp_action:
            self._show_tooltip_callback(
                event.globalPos(), tmp_label, tmp_rectangle
            )
            return True
      if tmp_index.isValid() and self._show_tooltip_callback is not None:
        tmp_message = tmp_index.data(int(QtCore.Qt.ItemDataRole.ToolTipRole))
        if tmp_message:
          self._show_tooltip_callback(
              event.globalPos(),
              str(tmp_message),
              self.visualRect(tmp_index),
          )
          return True
      if self._hide_tooltip_callback is not None:
        self._hide_tooltip_callback()
      return True
    return super().viewportEvent(event)

  def mousePressEvent(self, event: QtGui.QMouseEvent) -> None:
    """Selects on press without recalling; tracks click vs. drag/action hit.

    Args:
      event: Qt mouse press event.
    """
    if self._hide_tooltip_callback is not None:
      self._hide_tooltip_callback()
    tmp_position = _event_point(event)
    tmp_index = self.indexAt(tmp_position)
    if event.button() == QtCore.Qt.MouseButton.RightButton:
      if tmp_index.isValid():
        self.setCurrentIndex(tmp_index)
      event.accept()
      return
    if event.button() == QtCore.Qt.MouseButton.LeftButton:
      self._press_position = tmp_position
      self._pressed_index = tmp_index
      self._pressed_action = self._action_at(tmp_index, tmp_position)
    super().mousePressEvent(event)
    self._update_viewport_cursor()

  def mouseReleaseEvent(self, event: QtGui.QMouseEvent) -> None:
    """Triggers recall, rename, update, or delete on plain left-click release.

    Args:
      event: Qt mouse release event.
    """
    tmp_press_position = self._press_position
    tmp_pressed_index = self._pressed_index
    tmp_pressed_action = self._pressed_action
    self._clear_press_state()

    if (
        event.button() == QtCore.Qt.MouseButton.LeftButton
        and tmp_press_position is not None
        and self.state() != QtWidgets.QAbstractItemView.State.DraggingState
    ):
      tmp_position = _event_point(event)
      tmp_distance = (tmp_position - tmp_press_position).manhattanLength()
      tmp_drag_threshold = QtWidgets.QApplication.startDragDistance()
      tmp_index = self.indexAt(tmp_position)
      if (
          tmp_distance < tmp_drag_threshold
          and tmp_index.isValid()
          and tmp_index == tmp_pressed_index
      ):
        tmp_name = str(tmp_index.data() or "")
        tmp_release_action = self._action_at(tmp_index, tmp_position)
        if tmp_pressed_action == "delete" and tmp_release_action == "delete":
          self.delete_requested.emit(tmp_name)
        elif tmp_pressed_action == "update" and tmp_release_action == "update":
          self.update_requested.emit(tmp_name)
        elif tmp_pressed_action == "rename" and tmp_release_action == "rename":
          self.setCurrentIndex(tmp_index)
          self.edit(tmp_index)
        elif tmp_pressed_action is None and tmp_release_action is None:
          self.recall_requested.emit(tmp_name)
    super().mouseReleaseEvent(event)
    if self.state() != QtWidgets.QAbstractItemView.State.EditingState:
      self._update_hover_at(_event_point(event))
    self._update_viewport_cursor()

  def mouseDoubleClickEvent(self, event: QtGui.QMouseEvent) -> None:
    """Starts inline rename on double-click outside row action buttons.

    Args:
      event: Qt mouse double-click event.
    """
    if event.button() == QtCore.Qt.MouseButton.LeftButton:
      tmp_position = _event_point(event)
      tmp_index = self.indexAt(tmp_position)
      if (
          tmp_index.isValid()
          and self._action_at(tmp_index, tmp_position) is None
      ):
        self.edit(tmp_index)
        event.accept()
        return
    super().mouseDoubleClickEvent(event)

  def keyPressEvent(self, event: QtGui.QKeyEvent) -> None:
    """Handles Enter recall, Delete removal, and F2 inline rename.

    Args:
      event: Qt key press event.
    """
    if self.state() != QtWidgets.QAbstractItemView.State.EditingState:
      tmp_index = self.currentIndex()
      tmp_key = event.key()
      if tmp_index.isValid():
        tmp_name = str(tmp_index.data() or "")
        if tmp_key in (
            int(QtCore.Qt.Key.Key_Return),
            int(QtCore.Qt.Key.Key_Enter),
        ):
          self.recall_requested.emit(tmp_name)
          event.accept()
          return
        if tmp_key == int(QtCore.Qt.Key.Key_Delete):
          self.delete_requested.emit(tmp_name)
          event.accept()
          return
        if tmp_key == int(QtCore.Qt.Key.Key_F2):
          self.edit(tmp_index)
          event.accept()
          return
    super().keyPressEvent(event)

  def _edit_scene_by_name(self, scene_name: str) -> None:
    """Starts inline rename for the current row matching ``scene_name``.

    Args:
      scene_name: Scene key resolved after the context menu finishes.
    """
    tmp_model = self.model()
    if not isinstance(tmp_model, _ScenesListModel):
      return
    tmp_row = tmp_model.row_for_name(scene_name)
    if tmp_row < 0:
      return
    tmp_index = tmp_model.index(tmp_row, 0)
    self.setCurrentIndex(tmp_index)
    self.edit(tmp_index)

  def build_context_menu(
      self, index: QtCore.QModelIndex
  ) -> QtWidgets.QMenu:
    """Builds a rounded translucent context menu with Update, Rename, Delete.

    Args:
      index: Model index for the targeted row.

    Returns:
      Populated ``QMenu`` with Update, Rename, and Delete actions.
    """
    tmp_name = str(index.data() or "")
    tmp_menu = QtWidgets.QMenu(self)
    tmp_menu.setObjectName("scenes_context_menu")
    tmp_menu.setWindowFlags(
        tmp_menu.windowFlags()
        | QtCore.Qt.WindowType.FramelessWindowHint
        | QtCore.Qt.WindowType.NoDropShadowWindowHint
    )
    tmp_menu.setAttribute(
        QtCore.Qt.WidgetAttribute.WA_TranslucentBackground, True
    )
    tmp_menu.setStyleSheet(_theme.build_context_menu_stylesheet(self._palette))

    tmp_update = tmp_menu.addAction(
        _icons.make_icon(_icons.draw_refresh, 14, self._palette.text_primary),
        "Update",
    )
    tmp_update.triggered.connect(
        lambda _checked=False, scene_name=tmp_name: self.update_requested.emit(
            scene_name
        )
    )
    tmp_rename = tmp_menu.addAction(
        _icons.make_icon(_icons.draw_rename, 14, self._palette.text_primary),
        "Rename",
    )
    tmp_rename.triggered.connect(
        lambda _checked=False, scene_name=tmp_name: self._edit_scene_by_name(
            scene_name
        )
    )
    tmp_menu.addSeparator()
    tmp_delete = tmp_menu.addAction(
        _icons.make_icon(_icons.draw_trash, 14, self._palette.danger),
        "Delete",
    )
    tmp_delete.triggered.connect(
        lambda _checked=False, scene_name=tmp_name: self.delete_requested.emit(
            scene_name
        )
    )
    return tmp_menu

  def contextMenuEvent(self, event: QtGui.QContextMenuEvent) -> None:
    """Selects the clicked row without recalling and opens its context menu.

    Args:
      event: Qt context menu event.
    """
    if event.reason() == QtGui.QContextMenuEvent.Reason.Keyboard:
      tmp_index = self.currentIndex()
      if not tmp_index.isValid():
        return
      tmp_global_position = self.viewport().mapToGlobal(
          self.visualRect(tmp_index).center()
      )
    else:
      tmp_index = self.indexAt(event.pos())
      if not tmp_index.isValid():
        return
      tmp_global_position = event.globalPos()
    self.setCurrentIndex(tmp_index)
    tmp_menu = self.build_context_menu(tmp_index)
    try:
      tmp_menu.exec(tmp_global_position)
    finally:
      tmp_menu.deleteLater()

  def startDrag(self, supported_actions: QtCore.Qt.DropAction) -> None:
    """Starts an internal drag from the drag handle with a ghost card.

    Args:
      supported_actions: Drag actions allowed by Qt.
    """
    tmp_model = self.model()
    tmp_index = self._pressed_index
    if (
        self._pressed_action != "drag"
        or not tmp_index.isValid()
        or tmp_model is None
        or not (0 <= tmp_index.row() < tmp_model.rowCount())
    ):
      self._clear_press_state()
      self._update_viewport_cursor()
      return
    tmp_indexes = [tmp_index]
    self.setCurrentIndex(tmp_index)
    tmp_delegate = self.itemDelegate()
    tmp_drag = QtGui.QDrag(self)
    tmp_drag.setMimeData(tmp_model.mimeData(tmp_indexes))
    self.viewport().setCursor(QtCore.Qt.CursorShape.ClosedHandCursor)

    if isinstance(tmp_delegate, _SceneItemDelegate):
      tmp_row_rectangle = self.visualRect(tmp_index)
      tmp_scale = max(1.0, float(self.devicePixelRatioF()))
      tmp_pixmap = QtGui.QPixmap(
          round(tmp_row_rectangle.width() * tmp_scale),
          round(tmp_row_rectangle.height() * tmp_scale),
      )
      tmp_pixmap.fill(QtCore.Qt.GlobalColor.transparent)
      tmp_pixmap.setDevicePixelRatio(tmp_scale)
      tmp_option = QtWidgets.QStyleOptionViewItem()
      tmp_option.rect = QtCore.QRect(
          0, 0, tmp_row_rectangle.width(), tmp_row_rectangle.height()
      )
      tmp_option.font = self.font()
      tmp_option.state = QtWidgets.QStyle.StateFlag.State_Enabled
      tmp_painter = QtGui.QPainter(tmp_pixmap)
      try:
        tmp_painter.setOpacity(0.85)
        tmp_delegate.paint(tmp_painter, tmp_option, tmp_index)
      finally:
        tmp_painter.end()
      tmp_drag.setPixmap(tmp_pixmap)
      if (
          self._press_position is not None
          and tmp_row_rectangle.contains(self._press_position)
      ):
        tmp_drag.setHotSpot(self._press_position - tmp_row_rectangle.topLeft())
      else:
        tmp_drag.setHotSpot(
            QtCore.QPoint(
                tmp_row_rectangle.width() // 2, tmp_row_rectangle.height() // 2
            )
        )
      tmp_delegate.set_dragged_row(tmp_index.row())
      self.viewport().update()

    try:
      tmp_drag.exec(supported_actions, QtCore.Qt.DropAction.MoveAction)
    finally:
      if isinstance(tmp_delegate, _SceneItemDelegate):
        tmp_delegate.set_dragged_row(-1)
      self._clear_press_state()
      self._drop_slot = None
      tmp_cursor_position = self.viewport().mapFromGlobal(
          QtGui.QCursor.pos()
      )
      if (
          self.state() != QtWidgets.QAbstractItemView.State.EditingState
          and self.viewport().rect().contains(tmp_cursor_position)
      ):
        self._update_hover_at(tmp_cursor_position)
      else:
        self._update_hover(-1, None)
      self._update_viewport_cursor()
      self.viewport().update()

  def dragEnterEvent(self, event: QtGui.QDragEnterEvent) -> None:
    """Accepts internal scene row drags and rejects external drag payloads.

    Args:
      event: Qt drag enter event.
    """
    if self._is_internal_drag(event.source(), event.mimeData()):
      event.acceptProposedAction()
      return
    event.ignore()

  def dragMoveEvent(self, event: QtGui.QDragMoveEvent) -> None:
    """Tracks the drop insertion slot so paintEvent renders an accent line.

    Args:
      event: Qt drag move event.
    """
    if not self._is_internal_drag(event.source(), event.mimeData()):
      event.ignore()
      return
    tmp_slot = self._drop_slot_for_position(_event_point(event))
    if tmp_slot != self._drop_slot:
      self._drop_slot = tmp_slot
      self.viewport().update()
    event.acceptProposedAction()

  def dragLeaveEvent(self, event: QtGui.QDragLeaveEvent) -> None:
    """Clears the custom drop insertion line when the drag leaves the view.

    Args:
      event: Qt drag leave event.
    """
    if self._drop_slot is not None:
      self._drop_slot = None
      self.viewport().update()
    super().dragLeaveEvent(event)

  def dropEvent(self, event: QtGui.QDropEvent) -> None:
    """Commits an internal row drag as an atomic reorder without recall.

    Args:
      event: Qt drop event.
    """
    self._drop_slot = None
    tmp_mime = event.mimeData()
    tmp_model = self.model()
    if (
        not self._is_internal_drag(event.source(), tmp_mime)
        or tmp_model is None
    ):
      self.viewport().update()
      event.ignore()
      return
    try:
      tmp_source_row = int(bytes(tmp_mime.data(SCENE_ROW_MIME)).decode("ascii"))
    except ValueError:
      self.viewport().update()
      event.ignore()
      return
    tmp_slot = self._drop_slot_for_position(_event_point(event))
    tmp_destination = (
        tmp_slot - 1 if tmp_slot > tmp_source_row else tmp_slot
    )
    tmp_destination = max(0, min(tmp_model.rowCount() - 1, tmp_destination))
    self._clear_press_state()
    self.reorder_requested.emit(tmp_source_row, tmp_destination)
    self.viewport().update()
    event.acceptProposedAction()

  def paintEvent(self, event: QtGui.QPaintEvent) -> None:
    """Paints scene cards and an accent insertion line during row drag.

    Args:
      event: Qt paint event.
    """
    super().paintEvent(event)
    tmp_model = self.model()
    if (
        self._drop_slot is None
        or tmp_model is None
        or tmp_model.rowCount() == 0
    ):
      return
    tmp_count = tmp_model.rowCount()
    if self._drop_slot >= tmp_count:
      tmp_line_y = float(
          self.visualRect(tmp_model.index(tmp_count - 1, 0)).bottom() + 1
      )
    else:
      tmp_line_y = float(
          self.visualRect(tmp_model.index(self._drop_slot, 0)).top()
      )
    tmp_line_y = max(
        3.0, min(tmp_line_y, max(3.0, float(self.viewport().height() - 4)))
    )
    tmp_painter = QtGui.QPainter(self.viewport())
    try:
      tmp_painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
      tmp_scale = _icons.painter_device_scale(tmp_painter)
      tmp_left_x = _snap_to_device(14.0, tmp_scale)
      tmp_right_x = max(
          tmp_left_x + 16.0,
          _snap_to_device(float(self.viewport().width() - 14), tmp_scale),
      )
      tmp_snapped_y = _snap_to_device(tmp_line_y, tmp_scale)
      tmp_accent = _theme.parse_color(self._palette.accent)
      tmp_stroke = _aligned_stroke_width(2.0, tmp_scale)
      tmp_painter.setPen(QtGui.QPen(tmp_accent, tmp_stroke))
      tmp_painter.drawLine(
          QtCore.QPointF(tmp_left_x, tmp_snapped_y),
          QtCore.QPointF(tmp_right_x, tmp_snapped_y),
      )
      tmp_painter.setPen(QtCore.Qt.PenStyle.NoPen)
      tmp_painter.setBrush(tmp_accent)
      tmp_painter.drawEllipse(
          QtCore.QPointF(tmp_left_x, tmp_snapped_y), 3.0, 3.0
      )
      tmp_painter.drawEllipse(
          QtCore.QPointF(tmp_right_x, tmp_snapped_y), 3.0, 3.0
      )
    finally:
      tmp_painter.end()


def _apply_theme_if_alive(
    widget_ref: weakref.ReferenceType[ScenesPanelWidget],
    scheme: str,
) -> None:
  """Forwards OS theme changes to ``widget_ref`` while still alive in Qt.

  Args:
    widget_ref: Weak reference to a ``ScenesPanelWidget``.
    scheme: Detected ``DARK`` or ``LIGHT`` scheme name.
  """
  tmp_widget = widget_ref()
  if tmp_widget is None:
    return
  try:
    tmp_widget.apply_theme(scheme)
  except RuntimeError:
    return


class _RoundedToolTip(QtWidgets.QWidget):
  """Translucent frameless rounded tooltip widget without white corner bleed."""

  def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
    """Initializes the rounded tooltip popup and its auto-hide timer.

    Args:
      parent: Optional parent widget owning the tooltip lifetime.
    """
    super().__init__(
        parent,
        QtCore.Qt.WindowType.ToolTip
        | QtCore.Qt.WindowType.FramelessWindowHint
        | QtCore.Qt.WindowType.NoDropShadowWindowHint,
    )
    self.setObjectName("scenes_tooltip")
    self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TranslucentBackground, True)
    self.setAttribute(QtCore.Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
    self.setAttribute(
        QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents, True
    )
    self._palette = _theme.palette_for(_theme.detect_color_scheme())
    """Semantic palette controlling background, border, and text colors."""
    self._text = ""
    """Current tooltip copy rendered inside the rounded popup."""
    self._active_rectangle = QtCore.QRect()
    """Viewport hit rectangle bounding the hovered row action tooltip."""
    self._hide_timer = QtCore.QTimer(self)
    """Single-shot timer automatically hiding tooltips after 10 seconds."""
    self._hide_timer.setSingleShot(True)
    self._hide_timer.timeout.connect(self.hide_tip)

  def apply_palette(self, palette: _theme.ThemePalette) -> None:
    """Applies the active dark or light palette and schedules a repaint.

    Args:
      palette: Active semantic theme palette.
    """
    self._palette = palette
    self.update()

  def active_rectangle(self) -> QtCore.QRect:
    """Returns the viewport rectangle bound to the active row tooltip.

    Returns:
      Viewport rectangle, or an empty ``QRect`` for standard widgets.
    """
    return QtCore.QRect(self._active_rectangle)

  def _tip_font(self) -> QtGui.QFont:
    """Builds the crisp 11 px tooltip label font.

    Returns:
      Tooltip font configured with ``11 px`` height.
    """
    tmp_font = QtGui.QFont(self.font())
    tmp_font.setPixelSize(11)
    tmp_font.setWeight(QtGui.QFont.Weight.Normal)
    return tmp_font

  def show_tip(
      self,
      global_position: QtCore.QPoint,
      text: str,
      active_rectangle: QtCore.QRect | None = None,
  ) -> None:
    """Shows a rounded tooltip near ``global_position`` clamped to the screen.

    Args:
      global_position: Cursor or target anchor position in screen coords.
      text: Tooltip text to display.
      active_rectangle: Optional viewport rectangle scoping row action tips.
    """
    if not text:
      self.hide_tip()
      return
    tmp_metrics = QtGui.QFontMetrics(self._tip_font())
    tmp_bounds = tmp_metrics.boundingRect(
        QtCore.QRect(0, 0, 260, 0),
        int(QtCore.Qt.TextFlag.TextWordWrap),
        text,
    )
    tmp_width = max(36, tmp_bounds.width() + 18)
    tmp_height = max(24, tmp_bounds.height() + 10)
    tmp_left = global_position.x() + 12
    tmp_top = global_position.y() + 16
    tmp_screen = QtGui.QGuiApplication.screenAt(global_position)
    if tmp_screen is None:
      tmp_screen = QtGui.QGuiApplication.primaryScreen()
    if tmp_screen is not None:
      tmp_screen_bounds = tmp_screen.availableGeometry()
      if tmp_top + tmp_height > tmp_screen_bounds.bottom():
        tmp_top = global_position.y() - tmp_height - 8
      tmp_left = max(
          tmp_screen_bounds.left(),
          min(tmp_left, tmp_screen_bounds.right() - tmp_width + 1),
      )
      tmp_top = max(
          tmp_screen_bounds.top(),
          min(tmp_top, tmp_screen_bounds.bottom() - tmp_height + 1),
      )

    self._text = text
    self._active_rectangle = (
        QtCore.QRect(active_rectangle)
        if active_rectangle is not None
        else QtCore.QRect()
    )
    self.resize(tmp_width, tmp_height)
    self.move(tmp_left, tmp_top)
    self.show()
    self.raise_()
    self.update()
    self._hide_timer.start(10000)

  def hide_tip(self) -> None:
    """Hides the rounded tooltip popup and resets active tracking state."""
    self._hide_timer.stop()
    self._text = ""
    self._active_rectangle = QtCore.QRect()
    self.hide()

  def paintEvent(self, _event: QtGui.QPaintEvent) -> None:
    """Paints an antialiased rounded bubble over a transparent backing.

    Args:
      _event: Qt paint event (unused).
    """
    tmp_painter = QtGui.QPainter(self)
    try:
      tmp_painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
      tmp_scale = _icons.painter_device_scale(tmp_painter)
      tmp_stroke = _aligned_stroke_width(1.0, tmp_scale)
      tmp_frame = _aligned_stroke_rect(self.rect(), tmp_stroke, tmp_scale)
      tmp_painter.setPen(
          QtGui.QPen(
              _theme.parse_color(self._palette.border_strong), tmp_stroke
          )
      )
      tmp_painter.setBrush(_theme.parse_color(self._palette.surface_menu))
      tmp_painter.drawRoundedRect(tmp_frame, 6.0, 6.0)
      tmp_painter.setFont(self._tip_font())
      tmp_painter.setPen(_theme.parse_color(self._palette.text_primary))
      tmp_painter.drawText(
          self.rect().adjusted(9, 5, -9, -5),
          int(
              QtCore.Qt.AlignmentFlag.AlignCenter
              | QtCore.Qt.TextFlag.TextWordWrap
          ),
          self._text,
      )
    finally:
      tmp_painter.end()


class _PanelTooltipFilter(QtCore.QObject):
  """Routes Scenes panel widget tooltips through ``_RoundedToolTip``."""

  def __init__(
      self,
      panel: ScenesPanelWidget,
      viewport: QtWidgets.QWidget,
  ) -> None:
    """Initializes the tooltip filter bound to ``panel``.

    Args:
      panel: Owning ``ScenesPanelWidget`` hosting ``tooltip_popup``.
      viewport: List view viewport whose tooltips are handled directly.
    """
    super().__init__(panel)
    self._panel = panel
    """Owning panel widget controlling the rounded tooltip popup."""
    self._viewport = viewport
    """Scenes list viewport that routes row tooltips itself."""

  def eventFilter(
      self, watched: QtCore.QObject, event: QtCore.QEvent
  ) -> bool:
    """Intercepts Qt ``ToolTip`` and dismissal events on panel widgets.

    Args:
      watched: Filtered child widget or dock container.
      event: Incoming Qt event.

    Returns:
      True when the tooltip event was handled via ``_RoundedToolTip``.
    """
    tmp_type = event.type()
    if tmp_type == QtCore.QEvent.Type.ToolTip and isinstance(
        event, QtGui.QHelpEvent
    ):
      if watched is self._viewport or not isinstance(
          watched, QtWidgets.QWidget
      ):
        return False
      tmp_text = watched.toolTip()
      if tmp_text:
        self._panel.show_tooltip(event.globalPos(), tmp_text)
      else:
        self._panel.hide_tooltip()
      return True
    if tmp_type in (
        QtCore.QEvent.Type.Leave,
        QtCore.QEvent.Type.MouseButtonPress,
        QtCore.QEvent.Type.Wheel,
        QtCore.QEvent.Type.KeyPress,
        QtCore.QEvent.Type.Hide,
        QtCore.QEvent.Type.WindowDeactivate,
        QtCore.QEvent.Type.FocusOut,
    ):
      if (
          tmp_type in (QtCore.QEvent.Type.Hide, QtCore.QEvent.Type.FocusOut)
          and watched.objectName() == "scenes_inline_editor"
          and self._panel.tooltip_popup.isVisible()
          and not self._panel.tooltip_popup.active_rectangle().isNull()
      ):
        return False
      self._panel.hide_tooltip()
    return False


class _ScenesDockTitleBar(QtWidgets.QWidget):
  """Compact custom dock title bar with live scene count pill and close."""

  def __init__(
      self,
      title: str,
      dock_widget: QtWidgets.QDockWidget,
  ) -> None:
    """Initializes the dock header controls bound to ``dock_widget``.

    Args:
      title: Dock panel display title.
      dock_widget: Owning ``QDockWidget`` controlled by close action.
    """
    super().__init__(dock_widget)
    self._dock_widget = dock_widget
    """Owning QDockWidget closed by the header button."""
    self.setObjectName("scenes_title_bar")
    self.setAttribute(QtCore.Qt.WidgetAttribute.WA_StyledBackground, True)
    self.setMinimumHeight(36)
    self.setSizePolicy(
        QtWidgets.QSizePolicy.Policy.Preferred,
        QtWidgets.QSizePolicy.Policy.Fixed,
    )

    tmp_layout = QtWidgets.QHBoxLayout(self)
    tmp_layout.setContentsMargins(10, 6, 10, 6)
    tmp_layout.setSpacing(6)

    self.title_label = QtWidgets.QLabel(title, self)
    """Primary title label displayed in the custom dock bar."""
    self.title_label.setObjectName("scenes_title_label")
    tmp_layout.addWidget(self.title_label)

    self.count_label = QtWidgets.QLabel("0", self)
    """Live scene count pill shown beside the panel title."""
    self.count_label.setObjectName("scenes_count_pill")
    self.count_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
    tmp_layout.addWidget(self.count_label)
    tmp_layout.addStretch()

    self.close_button = QtWidgets.QToolButton(self)
    """Header tool button closing the Scenes dock panel."""
    self.close_button.setObjectName("scenes_close_button")
    self.close_button.setAutoRaise(True)
    self.close_button.setFixedSize(24, 24)
    self.close_button.setIconSize(QtCore.QSize(14, 14))
    self.close_button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
    self.close_button.setToolTip("Close Scenes panel")
    self.close_button.clicked.connect(self._dock_widget.close)
    tmp_layout.addWidget(self.close_button)

  def sizeHint(self) -> QtCore.QSize:
    """Returns preferred size enforcing at least 36 px header height.

    Returns:
      Header size hint respected by ``QDockWidgetLayout``.
    """
    tmp_hint = super().sizeHint()
    return QtCore.QSize(tmp_hint.width(), max(36, tmp_hint.height()))

  def minimumSizeHint(self) -> QtCore.QSize:
    """Returns minimum size preventing dock body overlap with the header.

    Returns:
      Minimum header size respected by ``QDockWidgetLayout``.
    """
    tmp_hint = super().minimumSizeHint()
    return QtCore.QSize(tmp_hint.width(), max(36, tmp_hint.height()))

  def set_count(self, count: int) -> None:
    """Updates the live count pill in the dock header.

    Args:
      count: Number of scenes currently defined in PyMOL.
    """
    self.count_label.setText(str(max(0, count)))

  def apply_palette(self, palette: _theme.ThemePalette) -> None:
    """Updates the header close icon for the active dark/light palette.

    Args:
      palette: Active semantic theme palette.
    """
    self.close_button.setIcon(
        _icons.make_icon(_icons.draw_close, 14, palette.text_secondary)
    )


class _VectorIconWidget(QtWidgets.QWidget):
  """Resolution-independent widget painting a vector icon at native DPR."""

  def __init__(
      self,
      drawer: _icons.IconDrawer,
      size: int,
      color: str,
      parent: QtWidgets.QWidget | None = None,
  ) -> None:
    """Initializes a fixed-size widget displaying ``drawer``.

    Args:
      drawer: Vector drawing callback from ``pymol3._icons``.
      size: Logical square size in pixels.
      color: Initial semantic color string.
      parent: Optional Qt parent widget.
    """
    super().__init__(parent)
    self._drawer = drawer
    """Vector drawing callback."""
    self._color = color
    """Current color string passed to ``drawer``."""
    self.setFixedSize(size, size)

  def set_color(self, color: str) -> None:
    """Updates the icon color and schedules a repaint.

    Args:
      color: New semantic color string.
    """
    if self._color == color:
      return
    self._color = color
    self.update()

  def paintEvent(self, _event: QtGui.QPaintEvent) -> None:
    """Paints the vector icon centered inside this widget's bounds.

    Args:
      _event: Qt paint event (unused).
    """
    tmp_painter = QtGui.QPainter(self)
    try:
      self._drawer(
          tmp_painter,
          QtCore.QRectF(0.0, 0.0, float(self.width()), float(self.height())),
          self._color,
      )
    finally:
      tmp_painter.end()


class _EmptyBadgeWidget(QtWidgets.QWidget):
  """Circular vector icon badge anchored above the panel's empty-state copy."""

  def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
    """Initializes a 48x48 badge with the active OS color scheme.

    Args:
      parent: Optional parent widget.
    """
    super().__init__(parent)
    self.setFixedSize(48, 48)
    self._palette = _theme.palette_for(_theme.detect_color_scheme())
    """Semantic palette controlling badge fill, border, and icon tint."""

  def apply_palette(self, palette: _theme.ThemePalette) -> None:
    """Updates badge colors and schedules a repaint.

    Args:
      palette: Active dark or light theme palette.
    """
    self._palette = palette
    self.update()

  def paintEvent(self, _event: QtGui.QPaintEvent) -> None:
    """Paints a translucent circular badge with the centered camera icon.

    Args:
      _event: Qt paint event (unused).
    """
    tmp_painter = QtGui.QPainter(self)
    try:
      tmp_painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
      tmp_scale = _icons.painter_device_scale(tmp_painter)
      tmp_stroke = _aligned_stroke_width(1.0, tmp_scale)
      tmp_bounds = _aligned_stroke_rect(self.rect(), tmp_stroke, tmp_scale)
      tmp_painter.setPen(
          QtGui.QPen(
              _theme.parse_color(self._palette.accent_border), tmp_stroke
          )
      )
      tmp_painter.setBrush(_theme.parse_color(self._palette.accent_subtle))
      tmp_painter.drawEllipse(tmp_bounds)
      _icons.draw_camera(
          tmp_painter,
          QtCore.QRectF(12.0, 12.0, 24.0, 24.0),
          self._palette.accent_text,
      )
    finally:
      tmp_painter.end()


class ScenesPanelWidget(QtWidgets.QWidget):
  """Top-level widget docked inside the Scenes panel."""

  def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
    """Builds action bar, notice banner, empty state, and card list view.

    Args:
      parent: Optional parent widget.
    """
    super().__init__(parent)
    self.setObjectName("scenes_panel_body")
    self.setAttribute(QtCore.Qt.WidgetAttribute.WA_StyledBackground, True)
    self._palette = _theme.palette_for(_theme.detect_color_scheme())
    """Active semantic theme palette for the panel and child icons."""
    self._dock_widget: QtWidgets.QDockWidget | None = None
    """Owning dock widget receiving scoped QSS once attached."""
    self._title_bar: _ScenesDockTitleBar | None = None
    """Custom dock header widget updated with count and theme changes."""
    self._applying_theme = False
    """Guard preventing recursive ``changeEvent`` theme re-application."""

    tmp_layout = QtWidgets.QVBoxLayout(self)
    tmp_layout.setContentsMargins(0, 0, 0, 0)
    tmp_layout.setSpacing(0)

    tmp_top_container = QtWidgets.QWidget(self)
    tmp_top_layout = QtWidgets.QVBoxLayout(tmp_top_container)
    tmp_top_layout.setContentsMargins(10, 6, 10, 8)
    tmp_top_layout.setSpacing(8)

    tmp_toolbar = QtWidgets.QHBoxLayout()
    tmp_toolbar.setSpacing(8)
    self.add_button = QtWidgets.QPushButton("New Scene", self)
    """Button creating a new numbered scene from the current view."""
    self.add_button.setObjectName("scenes_add_button")
    self.add_button.setFixedHeight(28)
    self.add_button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
    tmp_shortcut = _new_scene_shortcut_label()
    self.add_button.setIconSize(QtCore.QSize(14, 14))
    self.add_button.setToolTip(
        f"Save current view as a new scene ({tmp_shortcut})"
    )
    tmp_toolbar.addWidget(self.add_button)
    tmp_toolbar.addStretch(1)
    tmp_top_layout.addLayout(tmp_toolbar)

    self.notice_banner = QtWidgets.QFrame(self)
    """Dismissible callout shown when a rename is refused."""
    self.notice_banner.setObjectName("scenes_notice_banner")
    tmp_notice_layout = QtWidgets.QHBoxLayout(self.notice_banner)
    tmp_notice_layout.setContentsMargins(10, 8, 8, 8)
    tmp_notice_layout.setSpacing(6)

    self._notice_icon_widget = _VectorIconWidget(
        _icons.draw_warning, 16, self._palette.danger, self.notice_banner
    )
    """Resolution-independent warning glyph inside the notice banner."""
    tmp_notice_layout.addWidget(
        self._notice_icon_widget, 0, QtCore.Qt.AlignmentFlag.AlignTop
    )

    self.notice_label = QtWidgets.QLabel(self.notice_banner)
    """Inline warning message shown inside ``notice_banner``."""
    self.notice_label.setObjectName("scenes_notice_label")
    self.notice_label.setWordWrap(True)
    tmp_notice_layout.addWidget(self.notice_label, 1)

    self.notice_dismiss_button = QtWidgets.QToolButton(self.notice_banner)
    """Dismiss button clearing and hiding the inline warning banner."""
    self.notice_dismiss_button.setObjectName("scenes_notice_dismiss")
    self.notice_dismiss_button.setAutoRaise(True)
    self.notice_dismiss_button.setFixedSize(20, 20)
    self.notice_dismiss_button.setIconSize(QtCore.QSize(12, 12))
    self.notice_dismiss_button.setCursor(
        QtCore.Qt.CursorShape.PointingHandCursor
    )
    self.notice_dismiss_button.setToolTip("Dismiss warning")
    self.notice_dismiss_button.clicked.connect(self.clear_notice)
    tmp_notice_layout.addWidget(
        self.notice_dismiss_button, 0, QtCore.Qt.AlignmentFlag.AlignTop
    )
    self.notice_banner.hide()
    self.notice_label.hide()
    tmp_top_layout.addWidget(self.notice_banner)
    tmp_layout.addWidget(tmp_top_container)

    self.empty_state = QtWidgets.QWidget(self)
    """Centered empty-state container shown when zero scenes exist."""
    self.empty_state.setObjectName("scenes_empty_state")
    tmp_empty_layout = QtWidgets.QVBoxLayout(self.empty_state)
    tmp_empty_layout.setContentsMargins(20, 24, 20, 24)
    tmp_empty_layout.setSpacing(8)
    tmp_empty_layout.addStretch(1)

    self._empty_badge = _EmptyBadgeWidget(self.empty_state)
    """Circular camera badge centered above empty-state text."""
    tmp_empty_layout.addWidget(
        self._empty_badge, 0, QtCore.Qt.AlignmentFlag.AlignHCenter
    )
    tmp_empty_layout.addSpacing(4)

    self.empty_label = QtWidgets.QLabel("No scenes yet", self.empty_state)
    """Primary empty-state heading shown while zero scenes exist."""
    self.empty_label.setObjectName("scenes_empty_label")
    self.empty_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
    self.empty_label.setWordWrap(True)
    tmp_empty_layout.addWidget(self.empty_label)

    self._empty_subtitle = QtWidgets.QLabel(
        "Save camera angles, colors, and representations to jump back fast.",
        self.empty_state,
    )
    """Descriptive helper copy explaining what scenes capture."""
    self._empty_subtitle.setObjectName("scenes_empty_subtitle")
    self._empty_subtitle.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
    self._empty_subtitle.setWordWrap(True)
    tmp_empty_layout.addWidget(self._empty_subtitle)
    tmp_empty_layout.addSpacing(4)

    self.empty_cta_button = QtWidgets.QPushButton(
        "Save Current View", self.empty_state
    )
    """Primary empty-state CTA button creating the first scene."""
    self.empty_cta_button.setObjectName("scenes_empty_cta")
    self.empty_cta_button.setFixedHeight(28)
    self.empty_cta_button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
    self.empty_cta_button.setIconSize(QtCore.QSize(14, 14))
    self.empty_cta_button.setToolTip(
        f"Save current view as your first scene ({tmp_shortcut})"
    )
    self.empty_cta_button.clicked.connect(self.add_button.click)
    tmp_empty_layout.addWidget(
        self.empty_cta_button, 0, QtCore.Qt.AlignmentFlag.AlignHCenter
    )

    self._empty_hint = QtWidgets.QLabel(
        f"or press {tmp_shortcut}", self.empty_state
    )
    """Subtle keyboard shortcut hint below the empty-state CTA."""
    self._empty_hint.setObjectName("scenes_empty_hint")
    self._empty_hint.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
    tmp_empty_layout.addWidget(self._empty_hint)
    tmp_empty_layout.addStretch(2)
    tmp_layout.addWidget(self.empty_state, 1)

    self.list_view = _ScenesListView(self)
    """List view displaying scenes with thumbnails and names."""
    self.list_view.setObjectName("scenes_list_view")
    self.list_view.hide()
    tmp_layout.addWidget(self.list_view, 1)

    self.tooltip_popup = _RoundedToolTip(self)
    """Translucent rounded tooltip popup used by panel controls and cards."""
    self._tooltip_filter = _PanelTooltipFilter(self, self.list_view.viewport())
    """Scoped event filter replacing native opaque tooltips inside panel."""
    self.list_view.set_tooltip_callbacks(
        self.show_tooltip,
        self.hide_tooltip,
        self.tooltip_popup.active_rectangle,
    )
    for tmp_observed in (
        self,
        self.add_button,
        self.empty_cta_button,
        self.notice_dismiss_button,
        self.list_view,
        self.list_view.viewport(),
    ):
      tmp_observed.installEventFilter(self._tooltip_filter)

    self.apply_theme()
    tmp_self_ref = weakref.ref(self)
    _theme.connect_scheme_changed(
        lambda scheme: _apply_theme_if_alive(tmp_self_ref, scheme),
        owner=self,
    )

  def minimum_panel_width(self) -> int:
    """Computes the minimum panel width fitting 16-char names and hints.

    Returns:
      Minimum dock width in logical pixels preventing title truncation.
    """
    tmp_title_font = QtGui.QFont(self.font())
    tmp_title_font.setPixelSize(13)
    tmp_title_font.setWeight(QtGui.QFont.Weight.DemiBold)
    tmp_max_width = QtGui.QFontMetrics(tmp_title_font).horizontalAdvance(
        "W" * scenes.MAX_SCENE_NAME_LENGTH
    )
    tmp_meta_font = QtGui.QFont(self.font())
    tmp_meta_font.setPixelSize(11)
    tmp_meta_font.setWeight(QtGui.QFont.Weight.Normal)
    tmp_hint_font = QtGui.QFont(self.font())
    tmp_hint_font.setPixelSize(10)
    tmp_hint_font.setWeight(QtGui.QFont.Weight.Normal)
    tmp_hint_text = _RENAME_HINT_TEXT
    tmp_line2_width = (
        QtGui.QFontMetrics(tmp_meta_font).horizontalAdvance("Scene #99")
        + 8
        + QtGui.QFontMetrics(tmp_hint_font).horizontalAdvance(tmp_hint_text)
    )
    tmp_required_text = max(tmp_max_width, tmp_line2_width)
    return max(424, tmp_required_text + 248)

  def sizeHint(self) -> QtCore.QSize:
    """Suggests a comfortable docked width fitting max-length scene names.

    Returns:
      Preferred widget size based on ``minimum_panel_width``.
    """
    return QtCore.QSize(max(436, self.minimum_panel_width() + 12), 480)

  def attach_dock_widget(
      self,
      dock_widget: QtWidgets.QDockWidget,
      title_bar: _ScenesDockTitleBar,
  ) -> None:
    """Links the owning dock widget and custom header bar for scoped styling.

    Args:
      dock_widget: Dock container created by ``pymol3.ui.add_dock_panel``.
      title_bar: Custom header bar mounted on ``dock_widget``.
    """
    self._dock_widget = dock_widget
    self._title_bar = title_bar
    for tmp_observed in (
        dock_widget,
        title_bar,
        title_bar.close_button,
    ):
      tmp_observed.installEventFilter(self._tooltip_filter)
    self.apply_theme()

  def show_tooltip(
      self,
      global_position: QtCore.QPoint,
      text: str,
      active_rectangle: QtCore.QRect | None = None,
  ) -> None:
    """Displays the rounded panel tooltip popup at ``global_position``.

    Args:
      global_position: Cursor or anchor point in screen coordinates.
      text: Tooltip message text.
      active_rectangle: Optional viewport hit rectangle for list actions.
    """
    self.tooltip_popup.show_tip(global_position, text, active_rectangle)

  def hide_tooltip(self) -> None:
    """Hides any visible panel tooltip popup."""
    self.tooltip_popup.hide_tip()

  def hideEvent(self, event: QtGui.QHideEvent) -> None:
    """Hides active panel tooltips whenever the dock panel hides.

    Args:
      event: Qt hide event.
    """
    self.hide_tooltip()
    super().hideEvent(event)

  def set_scene_count(self, count: int) -> None:
    """Updates the header badge count when scenes are added or removed.

    Args:
      count: Active scene count in PyMOL.
    """
    if self._title_bar is not None:
      self._title_bar.set_count(count)

  def _sync_panel_palette_roles(self, palette: _theme.ThemePalette) -> None:
    """Aligns Qt palette highlight roles with the ``#9B0034`` brand accent.

    Args:
      palette: Active dark or light theme palette.
    """
    tmp_qt_palette = self.palette()
    tmp_qt_palette.setColor(
        QtGui.QPalette.ColorRole.Highlight, _theme.parse_color(palette.accent)
    )
    tmp_qt_palette.setColor(
        QtGui.QPalette.ColorRole.HighlightedText,
        _theme.parse_color(palette.text_on_accent),
    )
    self.setPalette(tmp_qt_palette)

  def apply_theme(self, scheme: str | None = None) -> None:
    """Applies dark or light tokens, vector icons, and scoped QSS live.

    Args:
      scheme: Optional explicit ``DARK``/``LIGHT`` scheme; auto-detected when
        None.
    """
    if self._applying_theme:
      return
    self._applying_theme = True
    try:
      tmp_resolved = (
          _theme.detect_color_scheme() if scheme is None else scheme
      )
      tmp_palette = _theme.palette_for(tmp_resolved)
      self._palette = tmp_palette
      self._sync_panel_palette_roles(tmp_palette)
      tmp_stylesheet = _theme.build_scenes_panel_stylesheet(tmp_palette)
      if self._dock_widget is not None:
        if self.styleSheet():
          self.setStyleSheet("")
        self._dock_widget.setStyleSheet(tmp_stylesheet)
      else:
        self.setStyleSheet(tmp_stylesheet)
      if self._title_bar is not None:
        self._title_bar.apply_palette(tmp_palette)
      self._empty_badge.apply_palette(tmp_palette)
      self.list_view.apply_palette(tmp_palette)
      self.tooltip_popup.apply_palette(tmp_palette)
      self.add_button.setIcon(
          _icons.make_icon(_icons.draw_plus, 14, tmp_palette.text_on_accent)
      )
      self.empty_cta_button.setIcon(
          _icons.make_icon(_icons.draw_plus, 14, tmp_palette.text_on_accent)
      )
      self._notice_icon_widget.set_color(tmp_palette.danger)
      self.notice_dismiss_button.setIcon(
          _icons.make_icon(_icons.draw_close, 12, tmp_palette.danger)
      )
    finally:
      self._applying_theme = False

  def changeEvent(self, event: QtCore.QEvent) -> None:
    """Flushes scaled caches and relayouts cards on font or DPR changes.

    Args:
      event: Qt widget change event.
    """
    super().changeEvent(event)
    tmp_event_type = event.type()
    tmp_dpr_change = getattr(
        QtCore.QEvent.Type, "DevicePixelRatioChange", None
    )
    if tmp_event_type in (
        QtCore.QEvent.Type.FontChange,
        QtCore.QEvent.Type.StyleChange,
        QtCore.QEvent.Type.PaletteChange,
        tmp_dpr_change,
    ) and hasattr(self, "list_view"):
      tmp_delegate = self.list_view.itemDelegate()
      if isinstance(tmp_delegate, _SceneItemDelegate):
        tmp_delegate.clear_cache()
      if tmp_event_type in (
          QtCore.QEvent.Type.StyleChange,
          QtCore.QEvent.Type.PaletteChange,
      ):
        self.apply_theme()
      self.list_view.doItemsLayout()
      self.list_view.viewport().update()

  def show_notice(self, message: str) -> None:
    """Displays an inline validation notice banner below the panel toolbar.

    Args:
      message: Explanation shown to the user.
    """
    self.notice_label.setText(message)
    self.notice_label.show()
    self.notice_banner.show()

  def clear_notice(self) -> None:
    """Hides any previously displayed validation notice."""
    self.notice_label.clear()
    self.notice_label.hide()
    self.notice_banner.hide()

  def set_empty(self, is_empty: bool) -> None:
    """Toggles between the empty-state view and the scenes card list.

    Args:
      is_empty: True when PyMOL currently defines zero scenes.
    """
    self.empty_state.setVisible(is_empty)
    self.empty_label.setVisible(is_empty)
    self.list_view.setVisible(not is_empty)


class ScenesController:
  """Coordinates PyMOL scene commands, the Qt model, and dock visibility."""

  def __init__(
      self,
      window: QtWidgets.QMainWindow,
      cmd,
      widget: ScenesPanelWidget,
      dock_panel: ui.DockPanel,
  ) -> None:
    """Wires UI interactions and PyMOL setting callbacks.

    Args:
      window: PyMOL's main window.
      cmd: PyMOL command module for scene operations.
      widget: The Scenes panel widget.
      dock_panel: ``pymol3.ui.DockPanel`` wrapping ``widget``.
    """
    self._window = window
    """PyMOL's main window."""
    self._cmd = cmd
    """PyMOL command API object."""
    self._widget = widget
    """Top-level Scenes panel widget."""
    self._dock_panel = dock_panel
    """Dock handle controlling visibility and tab raising."""
    self._model = _ScenesListModel(widget.list_view)
    """List model backing the panel's list view."""
    self._delegate = _SceneItemDelegate(widget.list_view)
    """Custom item delegate rendering cards, thumbnails, and row actions."""
    self._entries_by_name: dict[str, _SceneEntry] = {}
    """Cached scene entries keyed by scene name."""
    self._current_name = ""
    """Last observed ``scene_current_name`` value."""
    self._auto_opened = False
    """Whether automatic one-time opening has occurred or been consumed."""
    self._was_shown = False
    """Whether the panel has ever been visible during this run."""
    self._dirty_scenes = False
    """Whether ``scenes_changed`` fired since the last sync."""
    self._suppressing_scene_buttons = False
    """Re-entrancy guard while disabling ``scene_buttons``."""

    self._widget.list_view.setModel(self._model)
    self._model.set_rename_handler(self.rename_scene)
    self._delegate.set_palette(self._widget._palette)
    self._delegate.set_tooltip_filter(self._widget._tooltip_filter)
    self._widget.list_view.setItemDelegate(self._delegate)
    self._create_shortcut = QtWidgets.QShortcut(
        QtGui.QKeySequence("Ctrl+Alt+S"), self._window
    )
    """Global window shortcut saving the current view as a new scene."""
    self._create_shortcut.setContext(
        QtCore.Qt.ShortcutContext.WindowShortcut
    )
    self._create_shortcut.activated.connect(self.create_scene)
    self._widget.add_button.clicked.connect(self.create_scene)
    self._widget.list_view.recall_requested.connect(self.recall_scene)
    self._widget.list_view.update_requested.connect(self.update_scene)
    self._widget.list_view.delete_requested.connect(self.delete_scene)
    self._widget.list_view.reorder_requested.connect(self.reorder_scene)
    self._dock_panel.dock_widget.visibilityChanged.connect(
        self._on_visibility_changed
    )
    self._register_setting_callbacks()
    self._suppress_scene_buttons()
    self._hide_scene_buttons_menu_action()
    _install_popup_menu_filter()

  def _register_setting_callbacks(self) -> None:
    """Subscribes to PyMOL's scene setting callbacks on the main window."""
    tmp_callbacks = getattr(self._window, "setting_callbacks", None)
    if not isinstance(tmp_callbacks, dict):
      return
    tmp_callbacks[SETTING_SCENES_CHANGED].append(self._on_scenes_changed)
    tmp_callbacks[SETTING_SCENE_CURRENT_NAME].append(
        self._on_current_scene_changed
    )
    tmp_callbacks[SETTING_SCENE_BUTTONS].append(self._on_scene_buttons_changed)

  def _suppress_scene_buttons(self) -> None:
    """Forces PyMOL's OpenGL ``scene_buttons`` setting off in the new GUI."""
    if self._suppressing_scene_buttons:
      return
    tmp_getter = getattr(self._cmd, "get_setting_boolean", None)
    if not callable(tmp_getter) or not tmp_getter("scene_buttons"):
      return
    self._suppressing_scene_buttons = True
    try:
      self._cmd.set("scene_buttons", 0, quiet=1)
    finally:
      self._suppressing_scene_buttons = False

  def _on_scene_buttons_changed(self, value: object) -> None:
    """Re-disables OpenGL scene buttons whenever PyMOL enables them.

    Args:
      value: New ``scene_buttons`` setting value.
    """
    if value:
      self._suppress_scene_buttons()

  def _hide_scene_buttons_menu_action(self) -> None:
    """Hides and disables ``Scene -> Buttons`` in the Qt menu bar."""
    tmp_menus = getattr(self._window, "menudict", None)
    if not isinstance(tmp_menus, dict):
      return
    tmp_scene_menu = tmp_menus.get("Scene")
    if not isinstance(tmp_scene_menu, QtWidgets.QMenu):
      return
    for tmp_action in tmp_scene_menu.actions():
      tmp_label = tmp_action.text().replace("&", "").strip()
      if tmp_action.isCheckable() and tmp_label == "Buttons":
        tmp_action.setVisible(False)
        tmp_action.setEnabled(False)

  def _is_interacting(self) -> bool:
    """Returns True while the user is renaming or dragging a scene row.

    Returns:
      True during inline editing or row drag-and-drop.
    """
    return self._widget.list_view.state() in (
        QtWidgets.QAbstractItemView.State.EditingState,
        QtWidgets.QAbstractItemView.State.DraggingState,
    )

  def _on_scenes_changed(self, _value: object) -> None:
    """Marks scene metadata dirty when PyMOL's ``scenes_changed`` fires.

    Args:
      _value: Setting value passed by ``PyMOLQtGUI`` (unused).
    """
    self._dirty_scenes = True
    if self._is_interacting():
      return
    self.sync(refresh_thumbnails=True, auto_open=True)

  def _on_current_scene_changed(self, value: object) -> None:
    """Updates current-scene highlighting when ``scene_current_name`` changes.

    Args:
      value: New ``scene_current_name`` string.
    """
    if self._is_interacting():
      return
    self._current_name = str(value or "")
    self._model.update_current(self._current_name)

  def _on_visibility_changed(self, visible: bool) -> None:
    """Tracks manual show/close so auto-open never overrides user dismissal.

    Args:
      visible: New Qt visibility state of the dock widget.
    """
    if visible:
      self._was_shown = True
    elif self._was_shown:
      self._auto_opened = True

  def _selected_scene_name(self) -> str | None:
    """Returns the currently selected scene name, if any.

    Returns:
      Selected scene name, or None when nothing is selected.
    """
    tmp_index = self._widget.list_view.currentIndex()
    if not tmp_index.isValid():
      return None
    tmp_entry = self._model.entry_at(tmp_index.row())
    return tmp_entry.name if tmp_entry is not None else None

  def _select_scene(self, name: str) -> None:
    """Selects ``name`` in the list view if present without recalling.

    Args:
      name: Scene name to select.
    """
    tmp_row = self._model.row_for_name(name)
    if tmp_row < 0:
      return
    tmp_index = self._model.index(tmp_row, 0)
    self._widget.list_view.setCurrentIndex(tmp_index)

  def _fetch_entry(
      self, name: str, force_thumbnail: bool
  ) -> _SceneEntry:
    """Builds or refreshes the cached ``_SceneEntry`` for ``name``.

    Args:
      name: Scene name in PyMOL.
      force_thumbnail: True to re-query ``get_scene_thumbnail`` even if cached.

    Returns:
      Updated ``_SceneEntry`` for ``name``.
    """
    tmp_previous = self._entries_by_name.get(name)
    tmp_message = str(self._cmd.get_scene_message(name) or "")
    if tmp_previous is not None and not force_thumbnail:
      tmp_pixmap = tmp_previous.pixmap
      tmp_retries = tmp_previous.retries_left
      if tmp_pixmap is None and tmp_retries > 0:
        tmp_png = self._cmd.get_scene_thumbnail(name)
        tmp_pixmap = pixmap_from_png(tmp_png)
        tmp_retries = 0 if tmp_pixmap is not None else tmp_retries - 1
    else:
      tmp_png = self._cmd.get_scene_thumbnail(name)
      tmp_pixmap = pixmap_from_png(tmp_png)
      tmp_retries = (
          0 if tmp_pixmap is not None else scenes.MAX_THUMBNAIL_RETRIES
      )
    return _SceneEntry(
        name=name,
        pixmap=tmp_pixmap,
        message=tmp_message,
        retries_left=tmp_retries,
    )

  def sync(
      self,
      refresh_thumbnails: bool = False,
      auto_open: bool = False,
  ) -> None:
    """Synchronizes the panel list, highlights, and thumbnails with PyMOL.

    Args:
      refresh_thumbnails: True to fetch thumbnails for all scenes again.
      auto_open: True to auto-open the panel once if scenes are non-empty.
    """
    self._suppress_scene_buttons()
    tmp_names = list(self._cmd.get_scene_list() or ())
    tmp_current = str(self._cmd.get("scene_current_name") or "")
    tmp_selected = self._selected_scene_name()

    tmp_entries: list[_SceneEntry] = []
    tmp_new_cache: dict[str, _SceneEntry] = {}
    for tmp_name in tmp_names:
      tmp_is_new = tmp_name not in self._entries_by_name
      tmp_entry = self._fetch_entry(
          tmp_name, force_thumbnail=refresh_thumbnails or tmp_is_new
      )
      tmp_entries.append(tmp_entry)
      tmp_new_cache[tmp_name] = tmp_entry

    self._entries_by_name = tmp_new_cache
    self._current_name = tmp_current
    self._dirty_scenes = False
    tmp_reset = self._model.set_entries(tmp_entries, tmp_current)
    self._widget.set_empty(not tmp_names)
    self._widget.set_scene_count(len(tmp_names))
    if tmp_reset and tmp_selected is not None:
      self._select_scene(tmp_selected)

    if auto_open and tmp_names and not self._auto_opened:
      self._auto_opened = True
      self._dock_panel.show()

  def on_tick(self) -> None:
    """Runs on PyMOL's 500 ms timer to catch unnotified scene changes."""
    self._suppress_scene_buttons()
    if self._is_interacting():
      return
    tmp_names = list(self._cmd.get_scene_list() or ())
    tmp_current = str(self._cmd.get("scene_current_name") or "")
    tmp_needs_retry = any(
        tmp_entry.pixmap is None and tmp_entry.retries_left > 0
        for tmp_entry in self._entries_by_name.values()
    )
    if (
        self._dirty_scenes
        or tmp_names != self._model.names()
        or tmp_current != self._current_name
        or tmp_needs_retry
    ):
      self.sync(refresh_thumbnails=self._dirty_scenes, auto_open=True)

  def open_panel(self) -> None:
    """Shows and raises the docked Scenes panel, marking auto-open done."""
    self._auto_opened = True
    self.sync(refresh_thumbnails=False, auto_open=False)
    self._dock_panel.show()

  def create_scene(self) -> None:
    """Saves the current view as a new scene and shows the Scenes panel."""
    self._widget.clear_notice()
    self._widget.list_view.cancel_edit()
    self._cmd.scene("new", "store")
    self._auto_opened = True
    self.sync(refresh_thumbnails=False, auto_open=False)
    self._dock_panel.show()
    if self._current_name:
      self._select_scene(self._current_name)
      tmp_row = self._model.row_for_name(self._current_name)
      if tmp_row >= 0:
        self._widget.list_view.scrollTo(self._model.index(tmp_row, 0))

  def recall_scene(self, name: str) -> None:
    """Recalls the named scene with PyMOL's default animation.

    Args:
      name: Scene name to recall.
    """
    self._widget.clear_notice()
    self._cmd.scene(name, "recall")
    self._current_name = str(self._cmd.get("scene_current_name") or name)
    self._model.update_current(self._current_name)

  def update_scene(self, name: str) -> None:
    """Updates ``name`` with the current screen while keeping its own message.

    Args:
      name: Scene name to update.
    """
    self._widget.clear_notice()
    tmp_message = str(self._cmd.get_scene_message(name) or "")
    self._cmd.scene(name, "update", message=tmp_message)
    self._entries_by_name.pop(name, None)
    self.sync(refresh_thumbnails=False)
    self._select_scene(name)

  def delete_scene(self, name: str) -> None:
    """Removes ``name`` from PyMOL without recalling it.

    Args:
      name: Scene name to delete.
    """
    self._widget.clear_notice()
    self._cmd.scene(name, "clear")
    self._entries_by_name.pop(name, None)
    self.sync(refresh_thumbnails=False)

  def rename_scene(self, row: int, proposed_name: str) -> bool:
    """Validates and applies an in-place scene rename in PyMOL.

    Args:
      row: Zero-based row index being renamed.
      proposed_name: Raw text entered by the user.

    Returns:
      True when PyMOL renamed the scene, else False.
    """
    tmp_entry = self._model.entry_at(row)
    if tmp_entry is None:
      return False
    tmp_old_name = tmp_entry.name
    tmp_cleaned, tmp_reason = scenes.validate_scene_name(
        tmp_old_name, proposed_name, self._model.names()
    )
    if tmp_reason is not None:
      self._widget.show_notice(tmp_reason)
      tmp_rectangle = self._widget.list_view.visualRect(
          self._model.index(row, 0)
      )
      tmp_global = self._widget.list_view.viewport().mapToGlobal(
          tmp_rectangle.center()
      )
      self._widget.show_tooltip(
          tmp_global,
          tmp_reason,
          tmp_rectangle,
      )
      print(f" PyMOL+: cannot rename scene {tmp_old_name!r}: {tmp_reason}")
      return False
    if tmp_cleaned is None:
      self._widget.clear_notice()
      return False
    self._widget.clear_notice()
    try:
      self._cmd.scene(tmp_old_name, "rename", new_key=tmp_cleaned)
    except pymol.CmdException:
      self.sync(refresh_thumbnails=False)
      return False
    self._entries_by_name.pop(tmp_old_name, None)
    tmp_entry.name = tmp_cleaned
    self._entries_by_name[tmp_cleaned] = tmp_entry
    self._current_name = str(self._cmd.get("scene_current_name") or "")
    self._model.rename_at(row, tmp_cleaned, self._current_name)
    return True

  def reorder_scene(self, source_row: int, destination_row: int) -> None:
    """Reorders scenes in the model and sends the new order to PyMOL.

    Args:
      source_row: Zero-based index of the dragged scene.
      destination_row: Zero-based index where the scene landed.
    """
    self._widget.clear_notice()
    if not self._model.move_row(source_row, destination_row):
      return
    tmp_ordered = self._model.names()
    try:
      self._cmd.scene_order(tmp_ordered, location="top")
    except pymol.CmdException:
      self.sync(refresh_thumbnails=False)
      return
    self._widget.list_view.setCurrentIndex(
        self._model.index(destination_row, 0)
    )


def _install_popup_menu_filter() -> None:
  """Hides the viewport ``buttons`` toggle in PyMOL's scene popup menu.

  Wraps ``pymol.menu.scene_main`` idempotently so that when ``app.style()``
  is ``app.NEW``, the OpenGL ``buttons`` entry (and any trailing separator)
  is omitted while leaving the classic GUI unchanged.
  """
  tmp_menu_module = importlib.import_module("pymol.menu")
  tmp_original = getattr(tmp_menu_module, "scene_main", None)
  if tmp_original is None or getattr(
      tmp_original, "_pymol3_buttons_filtered", False
  ):
    return

  def _filtered_scene_main(self_cmd):
    """Filters ``buttons`` from ``scene_main`` when the new GUI is active.

    Args:
      self_cmd: PyMOL command instance passed by the popup menu builder.

    Returns:
      Menu item list with ``buttons`` removed in the new GUI.
    """
    tmp_items = list(tmp_original(self_cmd))
    if app.style() != app.NEW:
      return tmp_items
    tmp_filtered = [
        tmp_item
        for tmp_item in tmp_items
        if not (len(tmp_item) >= 2 and tmp_item[1] == "buttons")
    ]
    while tmp_filtered and tmp_filtered[-1][0] == 0:
      tmp_filtered.pop()
    return tmp_filtered

  _filtered_scene_main._pymol3_buttons_filtered = True
  tmp_menu_module.scene_main = _filtered_scene_main


def install(window: QtWidgets.QMainWindow) -> ScenesController:
  """Builds, docks (hidden), and returns the Scenes panel controller.

  Args:
    window: PyMOL's main window.

  Returns:
    The installed ``ScenesController``.
  """
  tmp_cmd = getattr(window, "cmd", None)
  if tmp_cmd is None:
    tmp_cmd = importlib.import_module("pymol.cmd")
  tmp_widget = ScenesPanelWidget()
  tmp_dock_panel = ui.add_dock_panel(
      tmp_widget,
      scenes.PANEL_TITLE,
      area="right",
      panel_id=scenes.PANEL_ID,
      visible=False,
  )
  tmp_dock_widget = tmp_dock_panel.dock_widget
  tmp_dock_widget.setFeatures(
      QtWidgets.QDockWidget.DockWidgetFeature.DockWidgetClosable
  )
  tmp_dock_widget.setMinimumWidth(tmp_widget.minimum_panel_width())
  tmp_title_bar = _ScenesDockTitleBar(scenes.PANEL_TITLE, tmp_dock_widget)
  tmp_dock_widget.setTitleBarWidget(tmp_title_bar)
  tmp_widget.attach_dock_widget(tmp_dock_widget, tmp_title_bar)
  return ScenesController(window, tmp_cmd, tmp_widget, tmp_dock_panel)
