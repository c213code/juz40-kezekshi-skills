#!/usr/bin/env python3
"""PreToolUse hook: keep the DataGrip MCP server strictly read-only.

Reads the hook JSON from stdin ({"tool_name": ..., "tool_input": {...}}).
Exit 0 = allow, exit 2 = block (stderr is shown to Claude).
Fails closed: if the SQL cannot be located or parsed, the call is blocked.
"""
import json
import re
import sys

# DataGrip MCP tools that cannot change anything.
READ_ONLY_TOOLS = {
    "list_database_connections",
    "list_database_schemas",
    "list_schema_objects",
    "list_schema_object_kinds",
    "get_database_object_description",
    "introspect_schema",
    "preview_table_data",
    "test_database_connection",
    "list_recent_sql_queries",
    "fetch_query_result",
    "cancel_sql_query",
}
SQL_TOOLS = {"execute_sql_query"}
SQL_KEYS = {"query", "sql", "statement", "sqlquery", "sql_query", "text", "querytext", "query_text"}

ALLOWED_FIRST_WORDS = {"select", "with", "explain", "show", "values", "table"}

FORBIDDEN = re.compile(
    r"\b("
    r"insert|update|delete|merge|upsert|truncate|drop|alter|create|rename|comment|"
    r"grant|revoke|vacuum|reindex|cluster|refresh|copy|call|do|execute|into|"
    r"nextval|setval|set_config|pg_terminate_backend|pg_cancel_backend|"
    r"pg_advisory_lock|pg_advisory_xact_lock|lo_import|lo_export|lo_unlink|"
    r"lo_create|lo_put"
    r")\b"
    r"|\bfor\s+(update|share|no\s+key\s+update|key\s+share)\b"
    r"|\bexplain\s*\(?[^;]*\banalyze\b",
    re.IGNORECASE,
)


def block(reason):
    print(f"datagrip-readonly: BLOCKED. {reason}", file=sys.stderr)
    sys.exit(2)


def strip_noise(sql):
    """Drop comments and quoted literals so keywords inside strings do not trigger."""
    sql = re.sub(r"/\*.*?\*/", " ", sql, flags=re.DOTALL)
    sql = re.sub(r"--[^\n]*", " ", sql)
    sql = re.sub(r"\$([A-Za-z_]*)\$.*?\$\1\$", " ", sql, flags=re.DOTALL)
    sql = re.sub(r"'(?:[^']|'')*'", "''", sql)
    sql = re.sub(r'"(?:[^"]|"")*"', '""', sql)
    return sql


def find_sql(tool_input):
    found = []
    if isinstance(tool_input, dict):
        for key, value in tool_input.items():
            if isinstance(value, str) and key.lower() in SQL_KEYS:
                found.append(value)
            elif isinstance(value, (dict, list)):
                found.extend(find_sql(value))
    elif isinstance(tool_input, list):
        for item in tool_input:
            found.extend(find_sql(item))
    return found


def check_sql(raw):
    sql = strip_noise(raw).strip()
    if not sql:
        block("empty SQL.")
    body = sql.rstrip(";").strip()
    if ";" in body:
        block("only one statement per call is allowed.")
    first = re.match(r"[A-Za-z]+", body.lstrip("( "))
    if not first or first.group(0).lower() not in ALLOWED_FIRST_WORDS:
        block("only SELECT / WITH / EXPLAIN / SHOW / VALUES / TABLE are allowed.")
    hit = FORBIDDEN.search(body)
    if hit:
        block(f"forbidden keyword '{hit.group(0).strip()}'. Give the SQL to the user instead of running it.")


def main():
    try:
        payload = json.load(sys.stdin)
    except Exception:
        block("could not parse hook input.")

    name = payload.get("tool_name", "")
    if not name.startswith("mcp__datagrip__"):
        sys.exit(0)
    tool = name[len("mcp__datagrip__"):]

    if tool in READ_ONLY_TOOLS:
        sys.exit(0)
    if tool in SQL_TOOLS:
        statements = find_sql(payload.get("tool_input", {}))
        if not statements:
            block("could not find the SQL text in the tool input.")
        for statement in statements:
            check_sql(statement)
        sys.exit(0)
    block(f"tool '{tool}' is not on the read-only allowlist.")


main()
