"""Verifies that owned Python files use only single-line imports."""

import os
import pathlib
import subprocess
import unittest

from python.runfiles import runfiles

import checks


def _resolve_runfiles(environment_key: str) -> list[pathlib.Path]:
  """Resolves space-separated Bazel runfile paths from an environment key.

  Args:
    environment_key: Environment variable holding ``rlocationpaths`` values.

  Returns:
    Resolved filesystem paths for every listed runfile.
  """
  tmp_raw = os.environ.get(environment_key, "").strip()
  if not tmp_raw:
    return []
  tmp_runfiles = runfiles.Create()
  return [
    pathlib.Path(tmp_runfiles.Rlocation(tmp_entry))
    for tmp_entry in tmp_raw.split()
  ]


class SingleLineImportsUnitTest(unittest.TestCase):
  """Unit tests for :func:`checks.single_line_import_violations`."""

  def test_allows_single_line_single_name_imports(self) -> None:
    """Valid single-line imports produce zero violations."""
    tmp_source = (
      "from __future__ import annotations\n"
      "import os\n"
      "from pymol3 import scenes\n"
      "from pymol3 import ui as pymol_ui\n\n"
      "def helper() -> None:\n"
      "  import sys\n"
      "  from pymol3 import app\n"
    )
    self.assertEqual(checks.single_line_import_violations(tmp_source), [])

  def test_flags_multi_name_and_multiline_imports(self) -> None:
    """Comma-separated, parenthesized, and backslash imports are flagged."""
    tmp_source = (
      "import os, sys\n"
      "from pymol3 import scenes, ui\n"
      "from pymol3 import (\n"
      "  _icons,\n"
      "  _theme,\n"
      ")\n"
      "from pymol3 import (\n"
      "  app,\n"
      ")\n"
      "from pymol3 import \\\n"
      "  scenes\n\n"
      "def inner() -> None:\n"
      "  import json, pathlib\n"
      "  from os import (\n"
      "    sep,\n"
      "  )\n"
    )
    self.assertEqual(
      checks.single_line_import_violations(tmp_source),
      [
        (1, "only single-line imports of one name are allowed"),
        (2, "only single-line imports of one name are allowed"),
        (3, "only single-line imports of one name are allowed"),
        (7, "only single-line imports of one name are allowed"),
        (10, "only single-line imports of one name are allowed"),
        (14, "only single-line imports of one name are allowed"),
        (15, "only single-line imports of one name are allowed"),
      ],
    )

  def test_flags_relative_imports(self) -> None:
    """Relative imports using single or parent dots are flagged."""
    tmp_source = (
      "from . import helper\n"
      "from ..pymol3_ui import qt_binding\n\n"
      "def inner() -> None:\n"
      "  from .. import sibling\n"
    )
    self.assertEqual(
      checks.single_line_import_violations(tmp_source),
      [
        (1, "relative imports are not allowed; use absolute imports"),
        (2, "relative imports are not allowed; use absolute imports"),
        (5, "relative imports are not allowed; use absolute imports"),
      ],
    )


class RepositorySingleLineImportsTest(unittest.TestCase):
  """Checks repository files with both AST inspection and pinned Ruff."""

  def test_pymol3_and_distribution_imports_are_single_line(self) -> None:
    """Owned files contain only single-line imports and pass Ruff isort."""
    tmp_pymol3_files = _resolve_runfiles("PYMOL3_PYTHON_FILES")
    tmp_dist_files = _resolve_runfiles("DIST_PYTHON_FILES")
    tmp_root_configs = _resolve_runfiles("ROOT_PYPROJECT")
    tmp_dist_configs = _resolve_runfiles("DIST_PYPROJECT")

    self.assertTrue(tmp_pymol3_files, "PYMOL3_PYTHON_FILES is empty")
    self.assertTrue(tmp_dist_files, "DIST_PYTHON_FILES is empty")
    self.assertEqual(len(tmp_root_configs), 1)
    self.assertEqual(len(tmp_dist_configs), 1)

    tmp_pymol3_names = {tmp_path.name for tmp_path in tmp_pymol3_files}
    tmp_dist_names = {tmp_path.name for tmp_path in tmp_dist_files}
    self.assertIn("_scenes_panel.py", tmp_pymol3_names)
    self.assertIn("test_scenes.py", tmp_pymol3_names)
    self.assertIn("smoke_test.py", tmp_dist_names)

    tmp_findings: list[str] = []
    for tmp_path in [*tmp_pymol3_files, *tmp_dist_files]:
      tmp_source = tmp_path.read_text(encoding="utf-8")
      for tmp_line, tmp_message in checks.single_line_import_violations(
        tmp_source
      ):
        tmp_findings.append(f"{tmp_path}:{tmp_line}: {tmp_message}")
    self.assertEqual(tmp_findings, [], "\n".join(tmp_findings))

    tmp_ruff = str(checks.tool("ruff"))
    tmp_pymol3_result = subprocess.run(
      [
        tmp_ruff,
        "check",
        "--no-cache",
        "--config",
        str(tmp_root_configs[0]),
        *[str(tmp_path) for tmp_path in tmp_pymol3_files],
      ],
      cwd=tmp_root_configs[0].parent,
      capture_output=True,
      encoding="utf-8",
      errors="replace",
      check=False,
    )
    self.assertEqual(
      tmp_pymol3_result.returncode,
      0,
      tmp_pymol3_result.stdout + tmp_pymol3_result.stderr,
    )

    tmp_dist_result = subprocess.run(
      [
        tmp_ruff,
        "check",
        "--no-cache",
        "--config",
        str(tmp_dist_configs[0]),
        *[str(tmp_path) for tmp_path in tmp_dist_files],
      ],
      cwd=tmp_dist_configs[0].parent,
      capture_output=True,
      encoding="utf-8",
      errors="replace",
      check=False,
    )
    self.assertEqual(
      tmp_dist_result.returncode,
      0,
      tmp_dist_result.stdout + tmp_dist_result.stderr,
    )


if __name__ == "__main__":
  unittest.main()
