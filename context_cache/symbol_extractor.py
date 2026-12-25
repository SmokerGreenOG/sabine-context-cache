"""
Symbol extraction for source code files.

Extracts functions, classes, methods, imports, exports, constants,
route handlers, API endpoints, and CLI commands from source files.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any


def extract_symbols(file_path: str | Path, language: str) -> dict[str, Any]:
    """Extract symbols from a source file based on language.

    Returns a dictionary with keys: functions, classes, methods, imports,
    exports, constants, routes, cli_commands.
    """
    try:
        with open(file_path, "r", encoding="utf-8", errors="replace") as f:
            content = f.read()
    except (OSError, UnicodeDecodeError):
        return _empty_result()

    if language == "Python":
        return _extract_python(content)
    elif language in ("JavaScript", "TypeScript", "JavaScript React", "TypeScript React"):
        return _extract_javascript(content)
    elif language == "Rust":
        return _extract_rust(content)
    elif language == "Go":
        return _extract_go(content)
    elif language in ("Shell", "Bash"):
        return _extract_shell(content)
    else:
        return _extract_generic(content, language)


def _empty_result() -> dict[str, Any]:
    return {
        "functions": [],
        "classes": [],
        "methods": [],
        "imports": [],
        "exports": [],
        "constants": [],
        "routes": [],
        "cli_commands": [],
    }


def _extract_python(content: str) -> dict[str, Any]:
    result = _empty_result()

    # Functions (top-level)
    func_pattern = re.compile(r"^def\s+(\w+)\s*\(", re.MULTILINE)
    result["functions"] = list(set(func_pattern.findall(content)))

    # Classes
    class_pattern = re.compile(r"^class\s+(\w+)", re.MULTILINE)
    result["classes"] = list(set(class_pattern.findall(content)))

    # Methods (indented def inside class — rough heuristic)
    method_pattern = re.compile(r"^\s+def\s+(\w+)\s*\(", re.MULTILINE)
    all_methods = list(set(method_pattern.findall(content)))
    # Filter out dunder methods that are standard
    result["methods"] = [m for m in all_methods if m not in result["functions"]]

    # Imports
    import_pattern = re.compile(
        r"^(?:from\s+(\S+)\s+)?import\s+(.+)$", re.MULTILINE
    )
    imports = []
    for match in import_pattern.finditer(content):
        module = match.group(1) or ""
        names = match.group(2).strip()
        if module:
            imports.append(f"{module}::{names}")
        else:
            imports.append(names)
    result["imports"] = imports[:50]  # cap

    # Constants (UPPER_CASE assignments)
    const_pattern = re.compile(r"^([A-Z][A-Z_0-9]+)\s*=", re.MULTILINE)
    result["constants"] = list(set(const_pattern.findall(content)))

    # Route decorators (Flask/FastAPI style)
    route_pattern = re.compile(
        r"@(?:app|router|bp)\.(?:get|post|put|delete|patch|route)\s*\(\s*['\"]([^'\"]+)",
        re.MULTILINE,
    )
    result["routes"] = list(set(route_pattern.findall(content)))

    # CLI commands (argparse / click / typer)
    cli_patterns = [
        re.compile(r"@(?:click|app)\.command\s*\(\s*['\"]?(\w*)", re.MULTILINE),
        re.compile(r"@(?:click|app)\.group\s*\(\s*['\"]?(\w*)", re.MULTILINE),
        re.compile(r"add_argument\s*\(\s*['\"]([^'\"]+)", re.MULTILINE),
        re.compile(r"@(?:cli|app)\.command\s*\(\)\s*\n\s*def\s+(\w+)", re.MULTILINE),
    ]
    cli_commands = []
    for pat in cli_patterns:
        cli_commands.extend(pat.findall(content))
    result["cli_commands"] = [c for c in set(cli_commands) if c]

    # Deduplicate methods from functions
    result["methods"] = [m for m in result["methods"] if m not in result["functions"]]

    return result


def _extract_javascript(content: str) -> dict[str, Any]:
    result = _empty_result()

    # Functions
    func_pattern = re.compile(
        r"(?:^|\s)(?:async\s+)?function\s+(\w+)|(?:const|let|var)\s+(\w+)\s*=\s*(?:async\s*)?\([^)]*\)\s*=>",
        re.MULTILINE,
    )
    for match in func_pattern.finditer(content):
        name = match.group(1) or match.group(2)
        if name:
            result["functions"].append(name)
    result["functions"] = list(set(result["functions"]))

    # Classes
    class_pattern = re.compile(r"class\s+(\w+)", re.MULTILINE)
    result["classes"] = list(set(class_pattern.findall(content)))

    # Imports / requires
    import_patterns = [
        re.compile(r"import\s+.*?\s+from\s+['\"]([^'\"]+)", re.MULTILINE),
        re.compile(r"require\s*\(\s*['\"]([^'\"]+)", re.MULTILINE),
        re.compile(r"import\s+['\"]([^'\"]+)", re.MULTILINE),
    ]
    imports = []
    for pat in import_patterns:
        imports.extend(pat.findall(content))
    result["imports"] = list(set(imports))[:50]

    # Exports
    export_pattern = re.compile(
        r"export\s+(?:default\s+)?(?:class|function|const|let|var)\s+(\w+)",
        re.MULTILINE,
    )
    result["exports"] = list(set(export_pattern.findall(content)))

    # Routes (Express-style)
    route_pattern = re.compile(
        r"(?:app|router)\.(?:get|post|put|delete|patch|use)\s*\(\s*['\"]([^'\"]+)",
        re.MULTILINE,
    )
    result["routes"] = list(set(route_pattern.findall(content)))

    # Constants (UPPER_CASE)
    const_pattern = re.compile(r"(?:const|let|var)\s+([A-Z][A-Z_0-9]+)\s*=", re.MULTILINE)
    result["constants"] = list(set(const_pattern.findall(content)))

    return result


def _extract_rust(content: str) -> dict[str, Any]:
    result = _empty_result()

    fn_pattern = re.compile(r"fn\s+(\w+)\s*[<(]", re.MULTILINE)
    result["functions"] = list(set(fn_pattern.findall(content)))

    struct_pattern = re.compile(r"(?:pub\s+)?struct\s+(\w+)", re.MULTILINE)
    result["classes"] = list(set(struct_pattern.findall(content)))

    # methods inside impl blocks are harder without parsing; skip for now

    use_pattern = re.compile(r"use\s+(.+?);", re.MULTILINE)
    result["imports"] = [u.strip() for u in use_pattern.findall(content)][:50]

    const_pattern = re.compile(r"const\s+([A-Z][A-Z_0-9]+)\s*:", re.MULTILINE)
    result["constants"] = list(set(const_pattern.findall(content)))

    return result


def _extract_go(content: str) -> dict[str, Any]:
    result = _empty_result()

    fn_pattern = re.compile(r"func\s+(?:\([^)]*\)\s+)?(\w+)\s*\(", re.MULTILINE)
    result["functions"] = list(set(fn_pattern.findall(content)))

    type_pattern = re.compile(r"type\s+(\w+)\s+struct", re.MULTILINE)
    result["classes"] = list(set(type_pattern.findall(content)))

    import_block = re.compile(r"import\s*\((.*?)\)", re.DOTALL)
    for match in import_block.finditer(content):
        for line in match.group(1).split("\n"):
            imp = line.strip().strip('"')
            if imp:
                result["imports"].append(imp)
    result["imports"] = result["imports"][:50]

    const_pattern = re.compile(r"const\s+([A-Z][A-Z_0-9]+)\s*=", re.MULTILINE)
    result["constants"] = list(set(const_pattern.findall(content)))

    return result


def _extract_shell(content: str) -> dict[str, Any]:
    result = _empty_result()

    # Function definitions
    fn_pattern = re.compile(
        r"(?:^|\n)(?:function\s+)?(\w+)\s*\(\s*\)\s*\{", re.MULTILINE
    )
    result["functions"] = list(set(fn_pattern.findall(content)))

    # Variable assignments
    var_pattern = re.compile(r"^([A-Z][A-Z_0-9]+)\s*=", re.MULTILINE)
    result["constants"] = list(set(var_pattern.findall(content)))

    return result


def _extract_generic(content: str, language: str) -> dict[str, Any]:
    """Generic symbol extraction for unsupported languages."""
    result = _empty_result()

    # Try to find function-like patterns
    fn_pattern = re.compile(
        r"(?:function|func|fn|def|sub)\s+(\w+)", re.IGNORECASE | re.MULTILINE
    )
    result["functions"] = list(set(fn_pattern.findall(content)))[:50]

    # Try to find import-like patterns
    import_pattern = re.compile(
        r"(?:import|require|include|use)\s+['\"]?([^'\";\s]+)",
        re.IGNORECASE | re.MULTILINE,
    )
    result["imports"] = list(set(import_pattern.findall(content)))[:50]

    return result
