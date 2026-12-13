"""Static lint check forbidding subprocess, os.system, and shell=True outside executor.py."""

import ast
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent / "app"
ALLOWED_SUBPROCESS_FILE = (APP_DIR / "execution" / "executor.py").resolve()


def _iter_app_python_files() -> list[Path]:
    return sorted(p.resolve() for p in APP_DIR.rglob("*.py"))


def test_no_subprocess_or_shell_execution_outside_executor() -> None:
    """Fail if any module outside executor.py uses subprocess, os.system, or shell=True."""
    violations: list[str] = []

    for py_file in _iter_app_python_files():
        if py_file == ALLOWED_SUBPROCESS_FILE:
            continue

        source = py_file.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(py_file))

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == "subprocess" or alias.name.startswith("subprocess."):
                        violations.append(f"{py_file}:{node.lineno} imports {alias.name}")
            elif isinstance(node, ast.ImportFrom):
                if node.module and (
                    node.module == "subprocess" or node.module.startswith("subprocess.")
                ):
                    violations.append(f"{py_file}:{node.lineno} imports from {node.module}")
            elif isinstance(node, ast.Attribute):
                if (
                    isinstance(node.value, ast.Name)
                    and node.value.id == "os"
                    and node.attr in {"system", "popen"}
                ):
                    violations.append(f"{py_file}:{node.lineno} references os.{node.attr}")
            elif (
                isinstance(node, ast.keyword)
                and node.arg == "shell"
                and isinstance(node.value, ast.Constant)
                and node.value.value is True
            ):
                violations.append(f"{py_file}:{node.lineno} passes shell=True")

    assert not violations, "Forbidden process execution found:\n" + "\n".join(violations)
