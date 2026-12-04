"""Runs the app's checks: ruff, single-line imports, ShellCheck, actionlint.

    bazel run //distribution:checks            # check
    bazel run //distribution:checks -- --fix   # also apply ruff's fixes

The tools come from pinned wheels (distribution/checks_requirements.in) and
run on the checkout: ruff on the Python files in distribution/ and pymol3,
with each pyproject.toml's settings; single-line/absolute import checks;
ShellCheck on the shell scripts in distribution/; and actionlint on the
repository's workflows, with ShellCheck on its PATH so it also checks their
run: scripts. All checks run; the exit status is 1 if any failed.
"""

import argparse
import ast
import os
import pathlib
import subprocess
import sys

from python.runfiles import runfiles


_APP = "distribution"
"""The app's folder, whose files ruff and ShellCheck check."""

_WORKFLOWS = ".github/workflows/"
"""The folder of the workflows actionlint checks."""

_SHELL_EXTENSIONS = (".sh", ".bash", ".ksh")
"""Shell script extensions; zsh is not one, as ShellCheck cannot read it."""

_SHELLS = frozenset({"sh", "bash", "dash", "ksh"})
"""Shebang interpreters of scripts ShellCheck reads."""


def shell_scripts(root: pathlib.Path, paths: list[str]) -> list[str]:
  """Selects the shell scripts among files, as pre-commit's hook did.

  Args:
    root: The folder the paths are relative to.
    paths: The files.

  Returns:
    The paths with a shell extension, or without one and with a sh, bash,
    dash or ksh shebang, sorted.
  """
  tmp_scripts = []
  for tmp_path in paths:
    tmp_suffix = pathlib.PurePosixPath(tmp_path).suffix
    if tmp_suffix in _SHELL_EXTENSIONS or (
      not tmp_suffix and _shell_shebang(root / tmp_path)
    ):
      tmp_scripts.append(tmp_path)
  return sorted(tmp_scripts)


def _shell_shebang(path: pathlib.Path) -> bool:
  """Tells whether a file starts with a sh, bash, dash or ksh shebang.

  Args:
    path: The file.

  Returns:
    Whether its interpreter, or the one env runs, is such a shell.
  """
  with open(path, "rb") as tmp_handle:
    tmp_line = tmp_handle.readline(200)
  if not tmp_line.startswith(b"#!"):
    return False
  tmp_words = tmp_line[2:].decode("utf-8", "replace").split()
  if tmp_words and tmp_words[0].endswith("/env"):
    tmp_words = tmp_words[1:]
  return bool(tmp_words) and tmp_words[0].rsplit("/", 1)[-1] in _SHELLS


def tool(name: str) -> pathlib.Path:
  """Finds one of the tools in the runfiles.

  Args:
    name: ruff, shellcheck or actionlint.

  Returns:
    The program's path.

  Raises:
    LookupError: No runfile is that program.
  """
  tmp_runfiles = runfiles.Create()
  for tmp_path in os.environ.get("CHECKS_TOOLS", "").split():
    tmp_file = pathlib.PurePosixPath(tmp_path)
    if tmp_file.parent.name == "bin" and tmp_file.stem == name:
      return pathlib.Path(tmp_runfiles.Rlocation(tmp_path))
  raise LookupError(f"{name} is not among the checks' runfiles")


def _checkout_root(folder: pathlib.Path) -> pathlib.Path:
  """Finds the top folder of the checkout a folder lies in.

  Args:
    folder: A folder of the checkout, or the top folder itself.

  Returns:
    git's top folder; the folder itself if git is missing or it is no
    checkout.
  """
  try:
    tmp_result = subprocess.run(
      ["git", "rev-parse", "--show-toplevel"],
      cwd=folder,
      capture_output=True,
      # git writes paths in UTF-8, not in the Windows code page
      encoding="utf-8",
      check=True,
    )
  except (OSError, subprocess.CalledProcessError):
    return folder
  return pathlib.Path(tmp_result.stdout.strip()).resolve()


def _tracked_files(root: pathlib.Path) -> list[str]:
  """Lists the files of the checkout, as paths relative to its root.

  Args:
    root: The checkout's top folder.

  Returns:
    git's tracked files that exist (a file deleted but not yet removed from
    git is left out); every file outside .git if git is missing or the
    folder is no checkout.
  """
  try:
    tmp_result = subprocess.run(
      ["git", "ls-files", "-z"],
      cwd=root,
      capture_output=True,
      check=True,
    )
    return [
      tmp_name
      for tmp_path in tmp_result.stdout.split(b"\0")
      if tmp_path and (root / (tmp_name := tmp_path.decode("utf-8"))).is_file()
    ]
  except (OSError, subprocess.CalledProcessError):
    return sorted(
      tmp_path.relative_to(root).as_posix()
      for tmp_path in root.rglob("*")
      if tmp_path.is_file() and ".git" not in tmp_path.relative_to(root).parts
    )


def single_line_import_violations(source: str) -> list[tuple[int, str]]:
  """Finds non-single-line, multi-name, or relative import statements.

  Args:
    source: Python source text to inspect.

  Returns:
    Sorted ``(line_number, message)`` pairs for each violating import.
  """
  tmp_tree = ast.parse(source)
  tmp_violations: list[tuple[int, str]] = []
  for tmp_node in ast.walk(tmp_tree):
    if not isinstance(tmp_node, (ast.Import, ast.ImportFrom)):
      continue
    tmp_end_line = tmp_node.end_lineno or tmp_node.lineno
    if len(tmp_node.names) > 1 or tmp_end_line > tmp_node.lineno:
      tmp_violations.append((
        tmp_node.lineno,
        "only single-line imports of one name are allowed",
      ))
    if isinstance(tmp_node, ast.ImportFrom) and tmp_node.level > 0:
      tmp_violations.append((
        tmp_node.lineno,
        "relative imports are not allowed; use absolute imports",
      ))
  return sorted(tmp_violations)


def _pymol3_python_files(files: list[str]) -> list[str]:
  """Selects tracked Python files in ``modules/pymol3/`` and ``tests/pymol3_*``.

  Args:
    files: Tracked file paths relative to the repository root.

  Returns:
    Sorted relative paths of PyMOL+ Python modules and test files.
  """
  tmp_selected: list[str] = []
  for tmp_path in files:
    if not tmp_path.endswith(".py"):
      continue
    if tmp_path.startswith("modules/pymol3/"):
      tmp_selected.append(tmp_path)
      continue
    tmp_parts = pathlib.PurePosixPath(tmp_path).parts
    if (
      len(tmp_parts) >= 2
      and tmp_parts[0] == "tests"
      and tmp_parts[1].startswith("pymol3_")
    ):
      tmp_selected.append(tmp_path)
  return sorted(tmp_selected)


def _check_single_line_imports(
  root: pathlib.Path, files: list[str]
) -> bool:
  """Checks that every import in ``files`` stays on one line with one name.

  Args:
    root: Checkout root directory that ``files`` are relative to.
    files: Relative Python file paths to verify.

  Returns:
    True when ``files`` is non-empty and every import passes; else False.
  """
  if not files:
    print("single-line-imports: no files to check, FAILED")
    return False
  tmp_failed = False
  for tmp_path in sorted(files):
    tmp_source = (root / tmp_path).read_text(encoding="utf-8")
    for tmp_line, tmp_message in single_line_import_violations(tmp_source):
      print(f"{tmp_path}:{tmp_line}: {tmp_message}")
      tmp_failed = True
  tmp_status = "FAILED" if tmp_failed else "passed"
  print(f"single-line-imports: {len(files)} files, {tmp_status}")
  return not tmp_failed


def _run(
  title: str,
  command: list[str],
  files: list[str],
  cwd: pathlib.Path,
  env: dict[str, str] | None = None,
) -> bool:
  """Runs one tool on files and prints what it reports.

  Args:
    title: The tool's name, for the summary line.
    command: The program and its options, before the files.
    files: The files to check, relative to cwd.
    cwd: The folder to run in.
    env: The environment; the current one if None.

  Returns:
    Whether the tool passed; not if it had no files, as the checkout
    always has some and none means the check looked in the wrong place.
  """
  if not files:
    print(f"{title}: no files to check, FAILED")
    return False
  tmp_result = subprocess.run(
    [*command, *files],
    cwd=cwd,
    env=env,
    capture_output=True,
    encoding="utf-8",
    errors="replace",
    check=False,
  )
  tmp_output = (tmp_result.stdout + tmp_result.stderr).strip()
  if tmp_output:
    print(tmp_output)
  tmp_passed = tmp_result.returncode == 0
  print(
    f"{title}: {len(files)} files, {'passed' if tmp_passed else 'FAILED'}"
  )
  return tmp_passed


def main(argv: list[str]) -> int:
  """Runs ruff, single-line import checks, ShellCheck, and actionlint.

  Args:
    argv: The command-line arguments, without the program name.

  Returns:
    0 if all checks passed, else 1.
  """
  tmp_parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
  tmp_parser.add_argument(
    "--fix", action="store_true", help="apply ruff's fixes"
  )
  tmp_parser.add_argument(
    "--root",
    default=os.environ.get("BUILD_WORKSPACE_DIRECTORY", "."),
    help="the checkout (default: the workspace bazel run started in)",
  )
  tmp_arguments = tmp_parser.parse_args(argv)
  tmp_root = _checkout_root(pathlib.Path(tmp_arguments.root).resolve())
  tmp_files = _tracked_files(tmp_root)
  tmp_app_files = [
    tmp_path.removeprefix(_APP + "/")
    for tmp_path in tmp_files
    if tmp_path.startswith(_APP + "/")
  ]
  tmp_app = tmp_root / _APP
  tmp_shellcheck = tool("shellcheck")
  tmp_env = dict(os.environ)
  tmp_env["PATH"] = os.pathsep.join(
    [str(tmp_shellcheck.parent), tmp_env.get("PATH", "")]
  )
  tmp_ruff_flags = ["--fix"] if tmp_arguments.fix else []
  tmp_ruff = str(tool("ruff"))
  tmp_dist_python_files = [
    tmp_path for tmp_path in tmp_app_files if tmp_path.endswith(".py")
  ]
  tmp_pymol3_files = _pymol3_python_files(tmp_files)
  tmp_owned_files = [
    f"{_APP}/{tmp_path}"
    for tmp_path in tmp_dist_python_files
    if not tmp_path.startswith("edited/")
  ] + tmp_pymol3_files
  tmp_results = [
    _run(
      "ruff",
      [tmp_ruff, "check", "--force-exclude", *tmp_ruff_flags],
      tmp_dist_python_files,
      tmp_app,
    ),
  ]
  if tmp_pymol3_files:
    tmp_results.append(
      _run(
        "ruff (pymol3)",
        [tmp_ruff, "check", *tmp_ruff_flags],
        tmp_pymol3_files,
        tmp_root,
      )
    )
  tmp_results.extend([
    _check_single_line_imports(tmp_root, tmp_owned_files),
    _run(
      "shellcheck",
      [str(tmp_shellcheck)],
      shell_scripts(tmp_app, tmp_app_files),
      tmp_app,
    ),
    _run(
      "actionlint",
      [str(tool("actionlint"))],
      [
        tmp_path
        for tmp_path in tmp_files
        if tmp_path.startswith(_WORKFLOWS)
        and tmp_path.endswith((".yaml", ".yml"))
      ],
      tmp_root,
      tmp_env,
    ),
  ])
  return 0 if all(tmp_results) else 1


if __name__ == "__main__":
  sys.exit(main(sys.argv[1:]))
