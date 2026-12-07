#!/usr/bin/env python3
"""Zero-dependency architecture, template, localization, and repo-hygiene linter.

Run directly (`python scripts/check_architecture.py`) or import individual
`check_*` functions from `tests/test_architecture_invariants.py`.
"""

from __future__ import annotations

import ast
import configparser
import dataclasses
import html.parser
import re
import subprocess
import sys
import urllib.parse
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Callable

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))


_TX_CONTROL_SQL_RE = re.compile(
    r"^\s*(?:"
    r"BEGIN(?:\s+(?:IMMEDIATE|DEFERRED|EXCLUSIVE))?"
    r"|COMMIT(?:\s+TRANSACTION)?"
    r"|END(?:\s+TRANSACTION)?"
    r"|ROLLBACK(?:\s+TRANSACTION)?(?:\s+TO(?:\s+SAVEPOINT)?\s+[A-Za-z_][A-Za-z0-9_]*)?"
    r"|SAVEPOINT\s+[A-Za-z_][A-Za-z0-9_]*"
    r"|RELEASE(?:\s+SAVEPOINT)?\s+[A-Za-z_][A-Za-z0-9_]*"
    r")\s*;?\s*$",
    re.IGNORECASE,
)

_PROTOCOL_DELIM_RE = re.compile(
    r"===(?:NARRATION|CHOICES|DM_NOTES|MEMORY|STATE_DELTA|THREAD_UPDATES)==="
)

_HAN_RE = re.compile(r"[\u3400-\u9fff]")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_AGENTS_MD_MAX_BYTES = 2048
_PLACEHOLDER_RE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")
_SAFE_FILTER_RE = re.compile(r"\|\s*safe\b")
_MD_FENCE_RE = re.compile(r"```.*?```", re.DOTALL)
_MD_INLINE_CODE_RE = re.compile(r"`[^`\n]+`")
_MD_LINK_RE = re.compile(r"!?\[[^\]]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")

_LOWER_PACKAGES = frozenset(
    {
        "domain",
        "adjudication",
        "combat",
        "advancement",
        "context",
        "agents",
        "engine",
        "llm",
        "db",
        "config",
        "paths",
    }
)
_RULES_PACKAGES = frozenset({"adjudication", "combat", "advancement"})
_FORBIDDEN_BY_RULES = frozenset({"agents", "llm", "context"})

_SRD_ATTRIBUTION = (
    "This work includes material from the System Reference Document 5.2.1 "
    "(“SRD 5.2.1”) by Wizards of the Coast LLC, available at https://www.dndbeyond.com/srd. "
    "The SRD 5.2.1 is licensed under the Creative Commons Attribution 4.0 International License, "
    "available at https://creativecommons.org/licenses/by/4.0/legalcode."
)

_FORBIDDEN_TRACKED_EXACT = frozenset(
    {
        "api_config.ini",
        ".env",
        ".DS_Store",
    }
)
_FORBIDDEN_TRACKED_PREFIXES = (
    ".cursor",
    ".codex/",
    ".claude/",
    ".agents/",
    ".vscode/",
    ".idea/",
    "docs/superpowers/",
    ".one_person_dnd/",
)


def _rel(path: Path, repo_root: Path) -> str:
    try:
        return path.relative_to(repo_root).as_posix()
    except ValueError:
        return path.as_posix()


def _parse_python(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def _iter_src_py(repo_root: Path) -> list[Path]:
    pkg_dir = repo_root / "src" / "one_person_dnd"
    return sorted(p for p in pkg_dir.rglob("*.py") if "__pycache__" not in p.parts)


def _iter_tracked_files(repo_root: Path) -> list[str]:
    if (repo_root / ".git").exists():
        proc = subprocess.run(
            ["git", "ls-files"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode == 0:
            return [line.strip() for line in proc.stdout.splitlines() if line.strip()]
    # Fallback for exported checkouts (e.g. `git archive`) without a .git entry.
    tracked: list[str] = []
    for path in sorted(repo_root.rglob("*")):
        if not path.is_file():
            continue
        rel = _rel(path, repo_root)
        parts = Path(rel).parts
        if ".git" in parts or "__pycache__" in parts or any(p.endswith(".egg-info") for p in parts):
            continue
        tracked.append(rel)
    return tracked


def _is_type_checking_test(node: ast.expr) -> bool:
    if isinstance(node, ast.Name) and node.id == "TYPE_CHECKING":
        return True
    if isinstance(node, ast.Attribute) and node.attr == "TYPE_CHECKING":
        return True
    return False


def _iter_non_type_checking_nodes(tree: ast.AST):
    """Yield AST nodes outside `if TYPE_CHECKING:` blocks with enclosing function stack."""

    def _walk(node: ast.AST, func_stack: tuple[str, ...]):
        yield node, func_stack
        if isinstance(node, ast.If) and _is_type_checking_test(node.test):
            for child in node.orelse:
                yield from _walk(child, func_stack)
            return
        next_stack = (
            func_stack + (node.name,)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            else func_stack
        )
        for child in ast.iter_child_nodes(node):
            yield from _walk(child, next_stack)

    yield from _walk(tree, ())


def _docstring_nodes(tree: ast.AST) -> set[int]:
    ids: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            if (
                node.body
                and isinstance(node.body[0], ast.Expr)
                and isinstance(node.body[0].value, ast.Constant)
                and isinstance(node.body[0].value.value, str)
            ):
                ids.add(id(node.body[0].value))
    return ids


def _extract_sql_template(node: ast.expr) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        parts: list[str] = []
        for value in node.values:
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                parts.append(value.value)
            elif isinstance(value, ast.FormattedValue):
                parts.append("placeholder_ident")
            else:
                return None
        return "".join(parts)
    return None


def _resolve_import_targets(rel_path: str, node: ast.Import | ast.ImportFrom) -> list[tuple[str, list[str]]]:
    """Return list of (target_module, imported_names) for `one_person_dnd.*` imports."""
    results: list[tuple[str, list[str]]] = []
    if isinstance(node, ast.Import):
        for alias in node.names:
            if alias.name == "one_person_dnd" or alias.name.startswith("one_person_dnd."):
                results.append((alias.name, []))
        return results

    # Convert src/one_person_dnd/a/b.py -> package parts ["one_person_dnd", "a"]
    parts = Path(rel_path).with_suffix("").parts
    if parts[:2] == ("src", "one_person_dnd"):
        mod_parts = list(parts[1:])
    else:
        mod_parts = list(parts)
    if mod_parts and mod_parts[-1] == "__init__":
        pkg_parts = mod_parts[:-1]
    else:
        pkg_parts = mod_parts[:-1]

    if node.level > 0:
        up = node.level - 1
        base = pkg_parts[: len(pkg_parts) - up] if up <= len(pkg_parts) else []
        if node.module:
            target = ".".join(base + node.module.split("."))
        else:
            target = ".".join(base)
    else:
        target = node.module or ""

    names = [alias.name for alias in node.names]
    if target == "one_person_dnd" or target.startswith("one_person_dnd."):
        results.append((target, names))
    return results


def _top_subpackage(module_name: str) -> str:
    parts = module_name.split(".")
    if len(parts) >= 2 and parts[0] == "one_person_dnd":
        return parts[1]
    return ""


# ---------------------------------------------------------------------------
# 1. DB & Repo Hygiene
# ---------------------------------------------------------------------------


def check_no_direct_sqlite_connect(repo_root: Path = REPO_ROOT) -> list[str]:
    violations: list[str] = []
    allowed = "src/one_person_dnd/db/conn.py"
    for path in _iter_src_py(repo_root):
        rel = _rel(path, repo_root)
        if rel == allowed:
            continue
        tree = _parse_python(path)
        sqlite_aliases: set[str] = {"sqlite3"}
        connect_aliases: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == "sqlite3":
                        sqlite_aliases.add(alias.asname or alias.name)
            elif isinstance(node, ast.ImportFrom) and node.module == "sqlite3":
                for alias in node.names:
                    if alias.name == "connect":
                        connect_aliases.add(alias.asname or alias.name)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if (
                isinstance(func, ast.Attribute)
                and func.attr == "connect"
                and isinstance(func.value, ast.Name)
                and func.value.id in sqlite_aliases
            ):
                violations.append(f"{rel}:{node.lineno}: direct sqlite3.connect() is only allowed in {allowed}")
            elif isinstance(func, ast.Name) and func.id in connect_aliases:
                violations.append(f"{rel}:{node.lineno}: direct sqlite3.connect() is only allowed in {allowed}")
    return violations


def check_no_dml_ddl_outside_db(repo_root: Path = REPO_ROOT) -> list[str]:
    violations: list[str] = []
    for path in _iter_src_py(repo_root):
        rel = _rel(path, repo_root)
        if rel.startswith("src/one_person_dnd/db/"):
            continue
        tree = _parse_python(path)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            if not isinstance(node.func, ast.Attribute):
                continue
            if node.func.attr not in {"execute", "executemany", "executescript"}:
                continue
            if node.func.attr in {"executemany", "executescript"} or not node.args:
                violations.append(
                    f"{rel}:{node.lineno}: raw SQL .{node.func.attr}() is not allowed outside db/"
                )
                continue
            sql_text = _extract_sql_template(node.args[0])
            if sql_text is None or not _TX_CONTROL_SQL_RE.match(sql_text):
                snippet = (sql_text or "<dynamic>").strip().replace("\n", " ")[:60]
                violations.append(
                    f"{rel}:{node.lineno}: non-transaction SQL in .execute() outside db/: {snippet!r}"
                )
    return violations


def check_schema_migrations(repo_root: Path = REPO_ROOT) -> list[str]:
    """Doc-agnostic schema migration check (does not inspect docs/*.md)."""
    violations: list[str] = []
    schema_path = repo_root / "src" / "one_person_dnd" / "db" / "schema.py"
    if not schema_path.is_file():
        return [f"{_rel(schema_path, repo_root)}:1: missing db/schema.py"]

    rel = _rel(schema_path, repo_root)
    tree = _parse_python(schema_path)

    schema_version: int | None = None
    apply_versions: dict[int, int] = {}
    migrations_node: ast.AST | None = None

    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == "SCHEMA_VERSION":
                    if isinstance(node.value, ast.Constant) and isinstance(node.value.value, int):
                        schema_version = node.value.value
                if isinstance(target, ast.Name) and target.id == "MIGRATIONS":
                    migrations_node = node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            if node.target.id == "SCHEMA_VERSION" and isinstance(node.value, ast.Constant) and isinstance(node.value.value, int):
                schema_version = node.value.value
            if node.target.id == "MIGRATIONS":
                migrations_node = node.value
        elif isinstance(node, ast.FunctionDef):
            m = re.fullmatch(r"_apply_schema_v(\d+)", node.name)
            if m:
                apply_versions[int(m.group(1))] = node.lineno

    if schema_version is None or schema_version < 1:
        violations.append(f"{rel}:1: SCHEMA_VERSION must be a positive integer constant")
        return violations

    expected_versions = list(range(1, schema_version + 1))
    actual_versions = sorted(apply_versions)
    if actual_versions != expected_versions:
        violations.append(
            f"{rel}:1: _apply_schema_vN definitions {actual_versions} do not match 1..{schema_version}"
        )

    if not isinstance(migrations_node, (ast.Tuple, ast.List)):
        violations.append(f"{rel}:1: MIGRATIONS must be a declarative tuple/list of (version, fn) pairs")
        return violations

    registered: list[tuple[int, str]] = []
    for elt in migrations_node.elts:
        if (
            isinstance(elt, ast.Tuple)
            and len(elt.elts) == 2
            and isinstance(elt.elts[0], ast.Constant)
            and isinstance(elt.elts[0].value, int)
            and isinstance(elt.elts[1], ast.Name)
        ):
            registered.append((elt.elts[0].value, elt.elts[1].id))
        else:
            lineno = getattr(elt, "lineno", 1)
            violations.append(f"{rel}:{lineno}: invalid MIGRATIONS entry")

    expected_registered = [(v, f"_apply_schema_v{v}") for v in expected_versions]
    if registered != expected_registered:
        violations.append(
            f"{rel}:1: MIGRATIONS sequence {registered} does not match expected 1..{schema_version}"
        )
    return violations


# ---------------------------------------------------------------------------
# 2. Import & Layer Boundaries
# ---------------------------------------------------------------------------


def check_layer_imports(repo_root: Path = REPO_ROOT) -> list[str]:
    violations: list[str] = []
    for path in _iter_src_py(repo_root):
        rel = _rel(path, repo_root)
        parts = Path(rel).with_suffix("").parts
        src_pkg = parts[2] if len(parts) >= 3 and parts[:2] == ("src", "one_person_dnd") else ""
        tree = _parse_python(path)

        for node, func_stack in _iter_non_type_checking_nodes(tree):
            if not isinstance(node, (ast.Import, ast.ImportFrom)):
                continue
            for target_mod, imported_names in _resolve_import_targets(rel, node):
                target_pkgs: list[str] = []
                top = _top_subpackage(target_mod)
                if top:
                    target_pkgs.append(top)
                elif target_mod == "one_person_dnd":
                    target_pkgs.extend(imported_names)

                for tgt_pkg in target_pkgs:
                    if src_pkg in _LOWER_PACKAGES and tgt_pkg == "web":
                        violations.append(f"{rel}:{node.lineno}: lower layer '{src_pkg}' must not import 'web'")
                    if src_pkg in _RULES_PACKAGES and tgt_pkg in _FORBIDDEN_BY_RULES:
                        violations.append(
                            f"{rel}:{node.lineno}: rules layer '{src_pkg}' must not import '{tgt_pkg}'"
                        )
                    if src_pkg == "llm" and tgt_pkg not in {"llm", "config"}:
                        violations.append(
                            f"{rel}:{node.lineno}: 'llm' may only import 'config' (found '{tgt_pkg}')"
                        )
                    if src_pkg == "db" and tgt_pkg not in {"db", "paths"}:
                        violations.append(
                            f"{rel}:{node.lineno}: 'db' may only import 'paths' (found '{tgt_pkg}')"
                        )
                    if src_pkg == "engine" and tgt_pkg == "agents":
                        if not (rel == "src/one_person_dnd/engine/orchestrator.py" and "run_turn" in func_stack):
                            violations.append(
                                f"{rel}:{node.lineno}: 'engine' must not import 'agents' outside orchestrator.run_turn"
                            )

                if rel == "src/one_person_dnd/web/routes/game.py":
                    if target_mod in {
                        "one_person_dnd.engine.prompt_builder",
                        "one_person_dnd.engine.parser",
                        "one_person_dnd.db.repos.character_sheets",
                    }:
                        violations.append(
                            f"{rel}:{node.lineno}: web/routes/game.py must not import {target_mod}"
                        )
                    if target_mod == "one_person_dnd.engine" and (
                        "prompt_builder" in imported_names or "parser" in imported_names
                    ):
                        violations.append(
                            f"{rel}:{node.lineno}: web/routes/game.py must not import prompt_builder/parser"
                        )
                    if target_mod == "one_person_dnd.db.repos" and "character_sheets" in imported_names:
                        violations.append(
                            f"{rel}:{node.lineno}: web/routes/game.py must not import character_sheets directly"
                        )
                    if target_mod.startswith("one_person_dnd.adjudication") and "ActionAdjudicator" in imported_names:
                        violations.append(
                            f"{rel}:{node.lineno}: web/routes/game.py must not import ActionAdjudicator directly"
                        )
        if rel == "src/one_person_dnd/web/routes/game.py":
            for node, _ in _iter_non_type_checking_nodes(tree):
                if (isinstance(node, ast.Name) and node.id == "ActionAdjudicator") or (
                    isinstance(node, ast.Attribute) and node.attr == "ActionAdjudicator"
                ):
                    violations.append(
                        f"{rel}:{node.lineno}: web/routes/game.py must not invoke ActionAdjudicator directly"
                    )
    return violations


def check_sse_no_second_repair(repo_root: Path = REPO_ROOT) -> list[str]:
    game_path = repo_root / "src" / "one_person_dnd" / "web" / "routes" / "game.py"
    rel = _rel(game_path, repo_root)
    tree = _parse_python(game_path)

    stream_fn: ast.FunctionDef | ast.AsyncFunctionDef | None = None
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "game_turn_stream":
            stream_fn = node
            break
    if stream_fn is None:
        return [f"{rel}:1: missing game_turn_stream() route handler"]

    violations: list[str] = []
    calls_found = 0
    for node in ast.walk(stream_fn):
        if not isinstance(node, ast.Call):
            continue
        fn = node.func
        is_ensure = (isinstance(fn, ast.Name) and fn.id == "ensure_dm_protocol_output") or (
            isinstance(fn, ast.Attribute) and fn.attr == "ensure_dm_protocol_output"
        )
        if not is_ensure:
            continue
        calls_found += 1
        max_retries_kw = next((kw for kw in node.keywords if kw.arg == "max_retries"), None)
        if (
            max_retries_kw is None
            or not isinstance(max_retries_kw.value, ast.Constant)
            or max_retries_kw.value.value != 0
            or isinstance(max_retries_kw.value.value, bool)
        ):
            violations.append(
                f"{rel}:{node.lineno}: game_turn_stream must call ensure_dm_protocol_output(..., max_retries=0)"
            )
    if calls_found == 0:
        violations.append(f"{rel}:{stream_fn.lineno}: game_turn_stream never calls ensure_dm_protocol_output")
    return violations


def check_protocol_single_source(repo_root: Path = REPO_ROOT) -> list[str]:
    violations: list[str] = []
    allowed = "src/one_person_dnd/engine/protocol.py"
    for path in _iter_src_py(repo_root):
        rel = _rel(path, repo_root)
        if rel == allowed:
            continue
        tree = _parse_python(path)
        doc_ids = _docstring_nodes(tree)
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in doc_ids:
                match = _PROTOCOL_DELIM_RE.search(node.value)
                if match:
                    violations.append(
                        f"{rel}:{node.lineno}: hardcoded protocol delimiter {match.group(0)!r}; import from engine.protocol"
                    )
    return violations


# ---------------------------------------------------------------------------
# 3. Web Routes & Security Centralization
# ---------------------------------------------------------------------------


def check_route_registration(repo_root: Path = REPO_ROOT) -> list[str]:
    violations: list[str] = []
    routes_dir = repo_root / "src" / "one_person_dnd" / "web" / "routes"
    route_modules: list[str] = []

    for path in sorted(routes_dir.glob("*.py")):
        if path.name in {"__init__.py", "common.py"}:
            continue
        mod_name = path.stem
        route_modules.append(mod_name)
        rel = _rel(path, repo_root)
        tree = _parse_python(path)
        has_router = any(
            (isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "router" for t in node.targets))
            or (isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == "router")
            for node in tree.body
        )
        if not has_router:
            violations.append(f"{rel}:1: route module must define module-level `router`")

    init_path = routes_dir / "__init__.py"
    init_rel = _rel(init_path, repo_root)
    init_tree = _parse_python(init_path)
    included_mods: set[str] = set()
    for node in ast.walk(init_tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "include_router"
            and node.args
            and isinstance(node.args[0], ast.Attribute)
            and node.args[0].attr == "router"
            and isinstance(node.args[0].value, ast.Name)
        ):
            included_mods.add(node.args[0].value.id)

    for mod_name in route_modules:
        if mod_name not in included_mods:
            violations.append(f"{init_rel}:1: route module '{mod_name}' is not included via router.include_router()")

    app_path = repo_root / "src" / "one_person_dnd" / "web" / "app.py"
    app_rel = _rel(app_path, repo_root)
    app_tree = _parse_python(app_path)
    has_unsafe_mw = False
    has_auth_router = False
    has_routes_router = False
    for node in ast.walk(app_tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        if node.func.attr == "add_middleware" and node.args:
            arg = node.args[0]
            if isinstance(arg, ast.Name) and arg.id == "UnsafeWriteProtectionMiddleware":
                has_unsafe_mw = True
        elif node.func.attr == "include_router" and node.args:
            arg = node.args[0]
            if isinstance(arg, ast.Name) and arg.id == "auth_router":
                has_auth_router = True
            elif isinstance(arg, ast.Name) and arg.id == "router":
                has_routes_router = True
    if not has_unsafe_mw:
        violations.append(f"{app_rel}:1: create_app() must register UnsafeWriteProtectionMiddleware")
    if not has_auth_router:
        violations.append(f"{app_rel}:1: create_app() must include auth_router")
    if not has_routes_router:
        violations.append(f"{app_rel}:1: create_app() must include web.routes.router")
    return violations


def check_no_duplicate_origin_checks(repo_root: Path = REPO_ROOT) -> list[str]:
    violations: list[str] = []
    targets = sorted((repo_root / "src" / "one_person_dnd" / "web" / "routes").glob("*.py"))
    auth_routes = repo_root / "src" / "one_person_dnd" / "web" / "auth_routes.py"
    if auth_routes.is_file():
        targets.append(auth_routes)

    forbidden_headers = {"origin", "sec-fetch-site"}
    for path in targets:
        rel = _rel(path, repo_root)
        tree = _parse_python(path)
        for node in ast.walk(tree):
            # Look for *.headers.get("origin"|"sec-fetch-site") or *.headers["origin"|...]
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "get":
                owner = node.func.value
                if isinstance(owner, ast.Attribute) and owner.attr == "headers" and node.args:
                    arg = node.args[0]
                    if isinstance(arg, ast.Constant) and isinstance(arg.value, (str, bytes)):
                        val = arg.value.decode("latin-1") if isinstance(arg.value, bytes) else arg.value
                        if val.strip().casefold() in forbidden_headers:
                            violations.append(
                                f"{rel}:{node.lineno}: duplicate {val!r} header check outside web/security.py"
                            )
            elif isinstance(node, ast.Subscript):
                owner = node.value
                if isinstance(owner, ast.Attribute) and owner.attr == "headers":
                    key = node.slice
                    if isinstance(key, ast.Constant) and isinstance(key.value, (str, bytes)):
                        val = key.value.decode("latin-1") if isinstance(key.value, bytes) else key.value
                        if val.strip().casefold() in forbidden_headers:
                            violations.append(
                                f"{rel}:{node.lineno}: duplicate {val!r} header check outside web/security.py"
                            )
    return violations


# ---------------------------------------------------------------------------
# 4. HTML Templates, Accessibility & Assets
# ---------------------------------------------------------------------------


class _TemplateHTMLCollector(html.parser.HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self.form_depth = 0
        self.nested_form_lines: list[int] = []
        self.unmatched_form_close_lines: list[int] = []
        self.tags: list[tuple[str, dict[str, str | None], int]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        low = tag.lower()
        line = self.getpos()[0]
        attr_map = {k.lower(): v for k, v in attrs}
        self.tags.append((low, attr_map, line))
        if low == "form":
            self.form_depth += 1
            if self.form_depth > 1:
                self.nested_form_lines.append(line)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        low = tag.lower()
        line = self.getpos()[0]
        attr_map = {k.lower(): v for k, v in attrs}
        self.tags.append((low, attr_map, line))

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "form":
            if self.form_depth <= 0:
                self.unmatched_form_close_lines.append(self.getpos()[0])
            else:
                self.form_depth -= 1


def _parse_template_html(path: Path) -> _TemplateHTMLCollector:
    parser = _TemplateHTMLCollector()
    parser.feed(path.read_text(encoding="utf-8"))
    parser.close()
    return parser


def _iter_templates(repo_root: Path) -> list[Path]:
    return sorted((repo_root / "src" / "one_person_dnd" / "web" / "templates").rglob("*.html"))


def check_no_nested_forms(repo_root: Path = REPO_ROOT) -> list[str]:
    violations: list[str] = []
    for path in _iter_templates(repo_root):
        rel = _rel(path, repo_root)
        parsed = _parse_template_html(path)
        for line in parsed.nested_form_lines:
            violations.append(f"{rel}:{line}: nested <form> tag is invalid HTML")
        for line in parsed.unmatched_form_close_lines:
            violations.append(f"{rel}:{line}: unmatched </form> tag")
        if parsed.form_depth != 0:
            violations.append(f"{rel}:1: unclosed <form> tag (remaining depth {parsed.form_depth})")
    return violations


def check_password_and_api_key_inputs(repo_root: Path = REPO_ROOT) -> list[str]:
    violations: list[str] = []
    for path in _iter_templates(repo_root):
        rel = _rel(path, repo_root)
        parsed = _parse_template_html(path)
        for tag, attrs, line in parsed.tags:
            if tag != "input":
                continue
            input_type = (attrs.get("type") or "").strip().lower()
            name = (attrs.get("name") or "").strip().lower()
            autocomplete = (attrs.get("autocomplete") or "").strip().lower()
            if input_type == "password" or "api_key" in name:
                if "value" in attrs:
                    violations.append(f"{rel}:{line}: password/api_key input must never render a value attribute")
            if "api_key" in name and autocomplete != "new-password":
                violations.append(
                    f"{rel}:{line}: api_key input must set autocomplete='new-password' (got {autocomplete!r})"
                )
            if path.name == "login.html" and input_type == "password" and autocomplete != "current-password":
                violations.append(
                    f"{rel}:{line}: login password input must set autocomplete='current-password' (got {autocomplete!r})"
                )
    return violations


def check_template_security(repo_root: Path = REPO_ROOT) -> list[str]:
    violations: list[str] = []
    inline_handler_re = re.compile(r"^on[a-z]+$")
    for path in _iter_templates(repo_root):
        rel = _rel(path, repo_root)
        text = path.read_text(encoding="utf-8")
        for lineno, line_text in enumerate(text.splitlines(), start=1):
            if _SAFE_FILTER_RE.search(line_text):
                violations.append(f"{rel}:{lineno}: Jinja '|safe' filter is forbidden in templates")
        parsed = _parse_template_html(path)
        for tag, attrs, line in parsed.tags:
            for attr_name in attrs:
                if inline_handler_re.match(attr_name):
                    violations.append(f"{rel}:{line}: inline JS handler attribute {attr_name!r} is forbidden")
            if tag == "script":
                src = (attrs.get("src") or "").strip().lower()
                if src.startswith(("http://", "https://", "//")):
                    violations.append(f"{rel}:{line}: remote script asset is forbidden: {src}")
            elif tag == "link":
                href = (attrs.get("href") or "").strip().lower()
                if href.startswith(("http://", "https://", "//")):
                    violations.append(f"{rel}:{line}: remote stylesheet/link asset is forbidden: {href}")
    return violations


def check_panel_mutation_feedback(repo_root: Path = REPO_ROOT) -> list[str]:
    violations: list[str] = []
    panel_files = (
        "src/one_person_dnd/web/templates/partials/character_panel.html",
        "src/one_person_dnd/web/templates/partials/combat_panel.html",
        "src/one_person_dnd/web/templates/partials/advancement_panel.html",
    )
    for rel in panel_files:
        path = repo_root / rel
        if not path.is_file():
            violations.append(f"{rel}:1: missing panel template")
            continue
        parsed = _parse_template_html(path)
        elements_by_id: dict[str, tuple[dict[str, str | None], int]] = {}
        for _tag, attrs, line in parsed.tags:
            el_id = (attrs.get("id") or "").strip()
            if el_id:
                elements_by_id[el_id] = (attrs, line)

        for tag, attrs, line in parsed.tags:
            if "hx-post" not in attrs:
                continue
            indicator = (attrs.get("hx-indicator") or "").strip()
            if not indicator.startswith("#") or len(indicator) < 2:
                violations.append(
                    f"{rel}:{line}: <{tag} hx-post=...> must declare hx-indicator='#<id>'"
                )
                continue
            target_id = indicator[1:]
            if target_id not in elements_by_id:
                violations.append(
                    f"{rel}:{line}: hx-indicator {indicator!r} has no matching id in {path.name}"
                )
                continue
            target_attrs, target_line = elements_by_id[target_id]
            if (target_attrs.get("role") or "").strip().lower() != "status":
                violations.append(
                    f"{rel}:{target_line}: indicator #{target_id} must declare role='status'"
                )
            if (target_attrs.get("aria-live") or "").strip().lower() != "polite":
                violations.append(
                    f"{rel}:{target_line}: indicator #{target_id} must declare aria-live='polite'"
                )
    return violations


def check_svg_sprite_icons(repo_root: Path = REPO_ROOT) -> list[str]:
    violations: list[str] = []
    sprite_path = repo_root / "src" / "one_person_dnd" / "web" / "static" / "icons.svg"
    if not sprite_path.is_file():
        return [f"{_rel(sprite_path, repo_root)}:1: missing icons.svg sprite"]

    root = ET.fromstring(sprite_path.read_text(encoding="utf-8"))
    symbol_ids = {
        elem.attrib["id"]
        for elem in root.iter()
        if elem.tag.endswith("symbol") and "id" in elem.attrib
    }

    icon_call_re = re.compile(r"\bicon\(\s*['\"]([A-Za-z0-9_-]+)['\"]\s*\)")
    for path in _iter_templates(repo_root):
        rel = _rel(path, repo_root)
        for lineno, line_text in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            for icon_id in icon_call_re.findall(line_text):
                if icon_id not in symbol_ids:
                    violations.append(f"{rel}:{lineno}: icon({icon_id!r}) missing from icons.svg")

    js_icon_re = re.compile(r"icons\.svg#([A-Za-z0-9_-]+)")
    for path in sorted((repo_root / "src" / "one_person_dnd" / "web" / "static" / "js").glob("*.js")):
        rel = _rel(path, repo_root)
        for lineno, line_text in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            for icon_id in js_icon_re.findall(line_text):
                if icon_id not in symbol_ids:
                    violations.append(f"{rel}:{lineno}: icons.svg#{icon_id} missing from icons.svg")
    return violations


def check_no_orphaned_templates(repo_root: Path = REPO_ROOT) -> list[str]:
    violations: list[str] = []
    templates_root = repo_root / "src" / "one_person_dnd" / "web" / "templates"
    template_files = _iter_templates(repo_root)
    py_texts = [(p, p.read_text(encoding="utf-8")) for p in _iter_src_py(repo_root)]
    html_texts = [(p, p.read_text(encoding="utf-8")) for p in template_files]

    for tmpl in template_files:
        tmpl_name = tmpl.relative_to(templates_root).as_posix()
        quoted_variants = (f'"{tmpl_name}"', f"'{tmpl_name}'")
        referenced = False
        for _p, text in py_texts:
            if any(q in text for q in quoted_variants):
                referenced = True
                break
        if not referenced:
            for other_path, text in html_texts:
                if other_path == tmpl:
                    continue
                if any(q in text for q in quoted_variants):
                    referenced = True
                    break
        if not referenced:
            violations.append(f"{_rel(tmpl, repo_root)}:1: template '{tmpl_name}' is never referenced")
    return violations


# ---------------------------------------------------------------------------
# 5. Localization Completeness
# ---------------------------------------------------------------------------


def _collect_ast_list_or_set_strings(tree: ast.AST, target_names: set[str]) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            names = {t.id for t in node.targets if isinstance(t, ast.Name)}
            if names & target_names:
                for sub in ast.walk(node.value):
                    if isinstance(sub, ast.Constant) and isinstance(sub.value, str):
                        found.add(sub.value)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            if node.target.id in target_names and node.value is not None:
                for sub in ast.walk(node.value):
                    if isinstance(sub, ast.Constant) and isinstance(sub.value, str):
                        found.add(sub.value)
    return found


def _collect_append_strings(tree: ast.AST, var_name: str) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "append"
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == var_name
            and node.args
            and isinstance(node.args[0], ast.Constant)
            and isinstance(node.args[0].value, str)
        ):
            found.add(node.args[0].value)
    return found


def check_i18n_catalogs(repo_root: Path = REPO_ROOT) -> list[str]:
    violations: list[str] = []
    loc_dir = repo_root / "src" / "one_person_dnd" / "web" / "localization"
    catalogs_dir = loc_dir / "catalogs"

    # 1) All catalog modules must be wired into catalogs/__init__.py
    init_path = catalogs_dir / "__init__.py"
    init_tree = _parse_python(init_path)
    imported_catalogs: set[str] = set()
    for node in ast.walk(init_tree):
        if isinstance(node, ast.ImportFrom) and node.level == 1 and node.module:
            imported_catalogs.add(node.module)
    for mod_path in sorted(catalogs_dir.glob("*.py")):
        if mod_path.name == "__init__.py":
            continue
        if mod_path.stem not in imported_catalogs:
            violations.append(
                f"{_rel(init_path, repo_root)}:1: catalog module '{mod_path.stem}' is not imported in catalogs/__init__.py"
            )

    # 2) No process-global mutable locale state in web/localization/__init__.py
    loc_init = loc_dir / "__init__.py"
    loc_tree = _parse_python(loc_init)
    for node in ast.walk(loc_tree):
        if isinstance(node, ast.Global):
            violations.append(
                f"{_rel(loc_init, repo_root)}:{node.lineno}: module-level global mutation forbidden in web/localization"
            )

    # 3) Non-empty bilingual values and placeholder parity across loaded catalog
    from one_person_dnd.web.localization.catalogs import load_messages

    messages = dict(load_messages())
    for key, pair in messages.items():
        if not isinstance(pair, tuple) or len(pair) != 2:
            violations.append(f"web/localization/catalogs: {key!r} is not a 2-tuple")
            continue
        zh, en = pair
        if not isinstance(zh, str) or not zh.strip():
            violations.append(f"web/localization/catalogs: {key!r} has empty zh-CN text")
        if not isinstance(en, str) or not en.strip():
            violations.append(f"web/localization/catalogs: {key!r} has empty en text")
        if set(_PLACEHOLDER_RE.findall(zh)) != set(_PLACEHOLDER_RE.findall(en)):
            violations.append(f"web/localization/catalogs: {key!r} has mismatched placeholders")

    # 4) No hardcoded Chinese in templates or browser JS
    ui_files: list[Path] = list(_iter_templates(repo_root))
    ui_files.extend(sorted((repo_root / "src" / "one_person_dnd" / "web" / "static" / "js").glob("*.js")))
    for path in ui_files:
        text = path.read_text(encoding="utf-8")
        for lineno, line_text in enumerate(text.splitlines(), start=1):
            if _HAN_RE.search(line_text):
                violations.append(f"{_rel(path, repo_root)}:{lineno}: hardcoded Chinese text in template/JS")
                break

    # 5) All static translation keys across ALL of src/one_person_dnd/web/ exist in catalog
    web_dir = repo_root / "src" / "one_person_dnd" / "web"
    scan_files: list[Path] = []
    for path in sorted(web_dir.rglob("*")):
        if not path.is_file() or "__pycache__" in path.parts or "vendor" in path.parts:
            continue
        if path.suffix in {".py", ".html", ".js"} and "catalogs" not in path.parts:
            scan_files.append(path)

    key_patterns = (
        re.compile(r"\bt\(\s*['\"]([^'\"]+)['\"]"),
        re.compile(r"\bui\(\s*['\"]([^'\"]+)['\"]"),
        re.compile(r"\btranslate\(\s*['\"]([^'\"]+)['\"]"),
        re.compile(r"locale_for\([^)]*\)\(\s*['\"]([^'\"]+)['\"]"),
        re.compile(r"DndI18n\.t\(\s*['\"`]([^'\"`]+)['\"`]"),
    )
    for path in scan_files:
        rel = _rel(path, repo_root)
        # Skip localization/__init__.py where ui() / t() are defined or tested dynamically
        if rel == "src/one_person_dnd/web/localization/__init__.py":
            continue
        text = path.read_text(encoding="utf-8")
        for lineno, line_text in enumerate(text.splitlines(), start=1):
            for pat in key_patterns:
                for match in pat.finditer(line_text):
                    key = match.group(1)
                    # Ignore dynamic prefix concats like t('combat.' ~ key) or ui("state_error." + code)
                    if key.endswith(".") or "${" in key:
                        continue
                    tail = line_text[match.end() :].lstrip()
                    if tail.startswith(("~", "+")):
                        continue
                    if key not in messages:
                        violations.append(f"{rel}:{lineno}: unknown i18n key {key!r}")

    # 6) Emitted diagnostic codes exist in diagnostics.py
    from one_person_dnd.web.localization.catalogs.diagnostics import MESSAGES as DIAGNOSTICS

    critic_tree = _parse_python(repo_root / "src/one_person_dnd/agents/continuity_critic.py")
    critic_codes = _collect_append_strings(critic_tree, "warnings") | _collect_ast_list_or_set_strings(
        critic_tree, {"REPAIRABLE_WARNINGS"}
    )
    for code in sorted(critic_codes):
        if f"critic.{code}" not in DIAGNOSTICS:
            violations.append(f"agents/continuity_critic.py: missing diagnostics key 'critic.{code}'")

    resp_tree = _parse_python(repo_root / "src/one_person_dnd/agents/response_evaluator.py")
    resp_codes = _collect_append_strings(resp_tree, "warnings") | _collect_ast_list_or_set_strings(
        resp_tree, {"REPAIRABLE_WARNINGS"}
    )
    for code in sorted(resp_codes):
        if f"response.{code}" not in DIAGNOSTICS:
            violations.append(f"agents/response_evaluator.py: missing diagnostics key 'response.{code}'")

    guard_tree = _parse_python(repo_root / "src/one_person_dnd/agents/proposal_guard.py")
    guard_codes = _collect_append_strings(guard_tree, "warnings") | _collect_ast_list_or_set_strings(
        guard_tree, {"_GUARD_WARNINGS"}
    )
    for code in sorted(guard_codes):
        if f"critic.{code}" not in DIAGNOSTICS:
            violations.append(f"agents/proposal_guard.py: missing diagnostics key 'critic.{code}'")

    actions_tree = _parse_python(repo_root / "src/one_person_dnd/domain/actions.py")
    for sig in sorted(_collect_append_strings(actions_tree, "signals")):
        if f"action.signal.{sig}" not in DIAGNOSTICS:
            violations.append(f"domain/actions.py: missing diagnostics key 'action.signal.{sig}'")
    for warn in sorted(_collect_append_strings(actions_tree, "warnings")):
        if f"action.warning.{warn}" not in DIAGNOSTICS:
            violations.append(f"domain/actions.py: missing diagnostics key 'action.warning.{warn}'")
    for node in ast.walk(actions_tree):
        if isinstance(node, ast.FunctionDef) and node.name == "classify_action_text":
            for sub in ast.walk(node):
                if (
                    isinstance(sub, ast.Return)
                    and isinstance(sub.value, ast.Constant)
                    and isinstance(sub.value.value, str)
                ):
                    atype = sub.value.value
                    if f"action.type.{atype}" not in DIAGNOSTICS:
                        violations.append(f"domain/actions.py:{sub.lineno}: missing diagnostics key 'action.type.{atype}'")

    adj_tree = _parse_python(repo_root / "src/one_person_dnd/adjudication/core.py")
    for sig in sorted(_collect_append_strings(adj_tree, "signals")):
        if f"action.signal.{sig}" not in DIAGNOSTICS:
            violations.append(f"adjudication/core.py: missing diagnostics key 'action.signal.{sig}'")
    for warn in sorted(_collect_append_strings(adj_tree, "warnings")):
        if f"action.warning.{warn}" not in DIAGNOSTICS:
            violations.append(f"adjudication/core.py: missing diagnostics key 'action.warning.{warn}'")
    # Check literal list additions to signals/warnings inside ActionAdjudicator.adjudicate
    for node in ast.walk(adj_tree):
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add) and isinstance(node.right, ast.List):
            left_text = ast.unparse(node.left)
            for elt in node.right.elts:
                if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                    if "signals" in left_text and f"action.signal.{elt.value}" not in DIAGNOSTICS:
                        violations.append(
                            f"adjudication/core.py:{elt.lineno}: missing diagnostics key 'action.signal.{elt.value}'"
                        )
                    elif "warnings" in left_text and f"action.warning.{elt.value}" not in DIAGNOSTICS:
                        violations.append(
                            f"adjudication/core.py:{elt.lineno}: missing diagnostics key 'action.warning.{elt.value}'"
                        )
    # Check _CHECK_RULES intents exist in diagnostics.py
    from one_person_dnd.adjudication.core import _CHECK_RULES
    from one_person_dnd.web.labels import ADJUDICATION_INTENT_CODES

    for _markers, _ability, _skill, intent in _CHECK_RULES:
        if intent not in ADJUDICATION_INTENT_CODES:
            violations.append(f"adjudication/core.py: intent {intent!r} missing from diagnostics.py")

    # Check web/state_notices.py ERROR_CODES
    from one_person_dnd.web.state_notices import ERROR_CODES

    for code in sorted(ERROR_CODES):
        if f"state_error.{code}" not in messages:
            violations.append(f"web/state_notices.py: missing i18n key 'state_error.{code}'")

    # Check web/turn_errors.py dynamic game.error.* codes
    turn_errors_tree = _parse_python(repo_root / "src/one_person_dnd/web/turn_errors.py")
    for node in ast.walk(turn_errors_tree):
        if isinstance(node, ast.Set):
            strs = [
                elt.value
                for elt in node.elts
                if isinstance(elt, ast.Constant) and isinstance(elt.value, str)
            ]
            if "review_failed" in strs and "stale" in strs:
                for code in sorted(set(strs) | {"semantic_unavailable"}):
                    if f"game.error.{code}" not in messages:
                        violations.append(f"web/turn_errors.py: missing i18n key 'game.error.{code}'")

    return violations


def check_no_hardcoded_cjk_in_web_routes(repo_root: Path = REPO_ROOT) -> list[str]:
    violations: list[str] = []
    web_dir = repo_root / "src" / "one_person_dnd" / "web"
    routes_dir = web_dir / "routes"
    targets: list[Path] = sorted(routes_dir.glob("*.py")) if routes_dir.is_dir() else []
    for filename in (
        "auth_routes.py",
        "state_notices.py",
        "turn_errors.py",
        "recalled_context_presenter.py",
    ):
        candidate = web_dir / filename
        if candidate.is_file():
            targets.append(candidate)

    for path in targets:
        rel = _rel(path, repo_root)
        tree = _parse_python(path)
        doc_ids = _docstring_nodes(tree)
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in doc_ids:
                if _CJK_RE.search(node.value):
                    snippet = node.value.replace("\n", " ")[:40]
                    violations.append(
                        f"{rel}:{node.lineno}: hardcoded CJK string literal in web module: {snippet!r}"
                    )
    return violations


# ---------------------------------------------------------------------------
# 6. Git, Config, License & Docs Sync
# ---------------------------------------------------------------------------


def check_git_tracked_hygiene(repo_root: Path = REPO_ROOT) -> list[str]:
    violations: list[str] = []
    for rel in _iter_tracked_files(repo_root):
        name = Path(rel).name
        if (
            rel in _FORBIDDEN_TRACKED_EXACT
            or name in _FORBIDDEN_TRACKED_EXACT
            or (name.startswith(".env.") and name != "env.example")
            or rel.startswith(_FORBIDDEN_TRACKED_PREFIXES)
            or "/__pycache__/" in f"/{rel}/"
            or rel.endswith((".pyc", ".sqlite3", ".sqlite3-wal", ".sqlite3-shm"))
        ):
            violations.append(f"{rel}:1: forbidden local/secret/cache artifact is tracked in git")
    return violations


def check_config_example_parity(repo_root: Path = REPO_ROOT) -> list[str]:
    violations: list[str] = []
    example_path = repo_root / "api_config.example.ini"
    rel = _rel(example_path, repo_root)
    if not example_path.is_file():
        return [f"{rel}:1: missing api_config.example.ini"]

    cp = configparser.ConfigParser()
    cp.read(example_path, encoding="utf-8")

    from one_person_dnd.config import AppState, HarnessConfig, LLMConfig, MemoryConfig, ServerConfig

    expected_sections = {
        "server": ServerConfig,
        "llm": LLMConfig,
        "app": AppState,
        "memory": MemoryConfig,
        "harness": HarnessConfig,
    }
    actual_sections = set(cp.sections())
    if actual_sections != set(expected_sections):
        violations.append(
            f"{rel}:1: sections {sorted(actual_sections)} do not match config dataclasses {sorted(expected_sections)}"
        )
    for section, cls in expected_sections.items():
        if section not in cp:
            continue
        expected_keys = {f.name for f in dataclasses.fields(cls)}
        actual_keys = set(cp[section].keys())
        if actual_keys != expected_keys:
            violations.append(
                f"{rel}:1: [{section}] keys {sorted(actual_keys)} do not match {cls.__name__} fields {sorted(expected_keys)}"
            )
    return violations


def check_vendor_notices_and_licenses(repo_root: Path = REPO_ROOT) -> list[str]:
    violations: list[str] = []
    notices_path = repo_root / "THIRD_PARTY_NOTICES.md"
    notices_rel = _rel(notices_path, repo_root)
    if not notices_path.is_file():
        return [f"{notices_rel}:1: missing THIRD_PARTY_NOTICES.md"]
    notices_text = notices_path.read_text(encoding="utf-8")

    if _SRD_ATTRIBUTION not in notices_text:
        violations.append(f"{notices_rel}:1: verbatim SRD 5.2.1 attribution statement is missing or altered")

    vendor_dir = repo_root / "src" / "one_person_dnd" / "web" / "static" / "vendor"
    for vendor_file in sorted(vendor_dir.iterdir()):
        if not vendor_file.is_file() or vendor_file.name.startswith("."):
            continue
        expected_ref = f"src/one_person_dnd/web/static/vendor/{vendor_file.name}"
        if expected_ref not in notices_text:
            violations.append(f"{notices_rel}:1: vendored file {expected_ref} is not documented")

    if "src/one_person_dnd/web/static/icons.svg" not in notices_text:
        violations.append(f"{notices_rel}:1: src/one_person_dnd/web/static/icons.svg is not documented")

    licenses_dir = repo_root / "LICENSES"
    referenced_licenses = set(re.findall(r"LICENSES/[A-Za-z0-9._-]+\.txt", notices_text))
    for lic_rel in sorted(referenced_licenses):
        lic_path = repo_root / lic_rel
        if not lic_path.is_file() or lic_path.stat().st_size == 0:
            violations.append(f"{notices_rel}:1: referenced license file {lic_rel} is missing or empty")

    if licenses_dir.is_dir():
        for lic_file in sorted(licenses_dir.glob("*.txt")):
            lic_rel = f"LICENSES/{lic_file.name}"
            if lic_rel not in referenced_licenses:
                violations.append(f"{lic_rel}:1: license file is not referenced in THIRD_PARTY_NOTICES.md")
    return violations


def check_markdown_links_and_agent_pointer(repo_root: Path = REPO_ROOT) -> list[str]:
    """Doc-agnostic markdown check: validates AGENT.md (if present) and links in existing tracked .md files."""
    violations: list[str] = []

    agent_pointer = repo_root / "AGENT.md"
    if agent_pointer.is_file():
        text = agent_pointer.read_text(encoding="utf-8")
        lines = text.splitlines()
        if len(lines) > 10:
            violations.append(f"AGENT.md:1: compatibility pointer must stay <= 10 lines (got {len(lines)})")
        if "AGENTS.md" not in text:
            violations.append("AGENT.md:1: compatibility pointer must reference AGENTS.md")

    for rel in _iter_tracked_files(repo_root):
        if not rel.endswith(".md"):
            continue
        md_path = repo_root / rel
        if not md_path.is_file():
            continue
        raw = md_path.read_text(encoding="utf-8")
        # Strip fenced code blocks and inline code while preserving line count cleanly via replacement.
        stripped = _MD_FENCE_RE.sub(lambda m: "\n" * m.group(0).count("\n"), raw)
        stripped = _MD_INLINE_CODE_RE.sub("", stripped)
        for lineno, line_text in enumerate(stripped.splitlines(), start=1):
            for raw_target in _MD_LINK_RE.findall(line_text):
                target = raw_target.strip().strip("<>")
                if not target or target.startswith(("#", "http://", "https://", "mailto:", "tel:", "data:")):
                    continue
                target_path_str = target.split("#", 1)[0].split("?", 1)[0]
                if not target_path_str:
                    continue
                target_path_str = urllib.parse.unquote(target_path_str)
                resolved = (md_path.parent / target_path_str).resolve()
                if not resolved.exists():
                    violations.append(f"{rel}:{lineno}: broken relative markdown link '{raw_target}'")
    return violations


def check_agent_prose_budget(repo_root: Path = REPO_ROOT) -> list[str]:
    agents_path = repo_root / "AGENTS.md"
    if not agents_path.is_file():
        return ["AGENTS.md:1: missing required AGENTS.md"]
    size = agents_path.stat().st_size
    if size > _AGENTS_MD_MAX_BYTES:
        return [
            f"AGENTS.md:1: exceeds prose budget ({size} bytes > {_AGENTS_MD_MAX_BYTES} bytes)"
        ]
    return []


CHECKS: tuple[tuple[str, Callable[[Path], list[str]]], ...] = (
    ("no_direct_sqlite_connect", check_no_direct_sqlite_connect),
    ("no_dml_ddl_outside_db", check_no_dml_ddl_outside_db),
    ("schema_migrations", check_schema_migrations),
    ("layer_imports", check_layer_imports),
    ("sse_no_second_repair", check_sse_no_second_repair),
    ("protocol_single_source", check_protocol_single_source),
    ("route_registration", check_route_registration),
    ("no_duplicate_origin_checks", check_no_duplicate_origin_checks),
    ("no_nested_forms", check_no_nested_forms),
    ("password_and_api_key_inputs", check_password_and_api_key_inputs),
    ("template_security", check_template_security),
    ("panel_mutation_feedback", check_panel_mutation_feedback),
    ("svg_sprite_icons", check_svg_sprite_icons),
    ("no_orphaned_templates", check_no_orphaned_templates),
    ("i18n_catalogs", check_i18n_catalogs),
    ("no_hardcoded_cjk_in_web_routes", check_no_hardcoded_cjk_in_web_routes),
    ("git_tracked_hygiene", check_git_tracked_hygiene),
    ("config_example_parity", check_config_example_parity),
    ("vendor_notices_and_licenses", check_vendor_notices_and_licenses),
    ("markdown_links_and_agent_pointer", check_markdown_links_and_agent_pointer),
    ("agent_prose_budget", check_agent_prose_budget),
)


def run_all_checks(repo_root: Path = REPO_ROOT) -> dict[str, list[str]]:
    return {name: fn(repo_root) for name, fn in CHECKS}


def main() -> int:
    results = run_all_checks(REPO_ROOT)
    failed = 0
    for name, violations in results.items():
        if violations:
            failed += 1
            print(f"[FAIL] {name} ({len(violations)} issue(s)):")
            for issue in violations:
                print(f"  - {issue}")
    if failed:
        print(f"\nArchitecture lint failed: {failed}/{len(results)} check(s) reported issues.")
        return 1
    print(f"Architecture lint passed ({len(results)}/{len(results)} checks).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
