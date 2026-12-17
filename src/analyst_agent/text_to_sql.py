"""Turn a plain-English question into a safe, read-only SQL query and run it.

Flow:  question -> schema + prompt -> local Qwen -> extract SQL -> check
       -> run through the read-only database layer -> a structured result.

Qwen only ever produces TEXT. Nothing it writes is run except as one SQL query
that goes through db.run_read_only_query(), which refuses anything that could
change the database. The result of every question is a QueryResult; problems
are reported inside it rather than crashing the program.
"""

import re
from dataclasses import dataclass

import pandas as pd

from analyst_agent.db import (
    DEFAULT_DB_PATH,
    DEFAULT_MAX_ROWS,
    DatabaseError,
    get_schema_text,
    run_read_only_query,
)
from analyst_agent.llm import LLMError, ask_model

# Finds a Markdown code block such as ```sql ... ``` (also plain ``` blocks).
# The closing ``` is optional, in case the model's reply was cut off.
_CODE_FENCE = re.compile(
    r"```[ \t]*(?:sqlite|sql)?[ \t]*\n?(.*?)(?:```|\Z)", re.DOTALL | re.IGNORECASE
)

# A query must begin with SELECT or WITH (whole word, any capitalisation).
_STARTS_LIKE_QUERY = re.compile(r"^(select|with)\b", re.IGNORECASE)

PROMPT_TEMPLATE = """You are a careful data analyst working with a SQLite database.

Write ONE SQLite query that answers the question below.

Rules:
- Use only the tables and columns shown in the schema.
- Write a single read-only SELECT statement (a WITH ... SELECT is fine).
- Never change data: no INSERT, UPDATE, DELETE, DROP, CREATE, ALTER or PRAGMA.
- Dates are stored as TEXT in YYYY-MM-DD format.
- Reply with ONLY the SQL inside a ```sql code block. No explanation.

Database schema:
{schema}

Question: {question}
"""


class BadSQLError(Exception):
    """Raised when the model's reply does not contain usable SQL."""


@dataclass
class QueryResult:
    """Everything we learned while answering one question."""

    question: str
    sql: str | None = None             # the SQL that was (or would have been) run
    data: pd.DataFrame | None = None   # the rows, if the query ran
    truncated: bool = False            # True if more rows existed than max_rows
    max_rows: int = DEFAULT_MAX_ROWS
    error: str | None = None           # a readable message if something failed
    error_stage: str | None = None     # "question", "model", "sql" or "database"

    @property
    def ok(self):
        """True when the query ran and returned a result."""
        return self.error is None

    @property
    def row_count(self):
        """How many rows are in `data` (0 if there is none)."""
        return 0 if self.data is None else len(self.data)

    def to_text(self):
        """A short human-readable summary: the SQL, the table, any warnings."""
        if not self.ok:
            lines = [f"Could not answer ({self.error_stage}): {self.error}"]
            if self.sql:
                lines.append(f"SQL: {self.sql}")
            return "\n".join(lines)

        table = self.data.to_string(index=False) if self.row_count else "(no rows)"
        lines = [f"SQL: {self.sql}", table]
        if self.truncated:
            lines.append(
                f"Note: showing only the first {self.max_rows} rows; "
                "more rows exist."
            )
        return "\n".join(lines)


def build_prompt(question, schema):
    """Combine the instructions, the database schema and the question."""
    return PROMPT_TEMPLATE.format(schema=schema, question=question.strip())


def extract_sql(model_reply):
    """Pull the SQL text out of the model's reply.

    Handles ```sql fences, plain ``` fences, prose around a fence, bare SQL and
    a trailing semicolon. If there are several code blocks, the first is used.
    """
    if not model_reply or not model_reply.strip():
        raise BadSQLError("The model returned an empty reply.")

    match = _CODE_FENCE.search(model_reply)
    text = match.group(1) if match else model_reply
    sql = text.strip().rstrip(";").strip()
    if not sql:
        raise BadSQLError("No SQL was found in the model's reply.")
    return sql


def validate_sql(sql):
    """Friendly early check: does this look like a SELECT query?

    This is NOT the security layer. It only gives a clear message for replies
    that obviously are not queries. The real protection (read-only mode,
    one statement only, blocked actions) lives in db.run_read_only_query().
    """
    if not sql or not sql.strip():
        raise BadSQLError("The model did not return any SQL.")

    # Ignore leading "-- comment" lines when looking at the first word.
    code_lines = [line for line in sql.splitlines() if not line.strip().startswith("--")]
    if not _STARTS_LIKE_QUERY.match("\n".join(code_lines).strip()):
        preview = sql[:80] + ("..." if len(sql) > 80 else "")
        raise BadSQLError(
            "The model's reply is not a SELECT query, so it was not run. "
            f"It began with: {preview!r}"
        )


def _failed(result, stage, message):
    """Record a failure inside the result and return it."""
    result.error = message
    result.error_stage = stage
    return result


def answer_question(question, db_path=DEFAULT_DB_PATH, max_rows=DEFAULT_MAX_ROWS, tables=None):
    """Answer one plain-English question about the database.

    `tables` limits which tables the model is told about (default: all).

    Returns a QueryResult. This function does not raise for ordinary problems
    (Ollama off, bad SQL, unknown table...): check result.ok and result.error.
    """
    if max_rows < 1:
        raise ValueError("max_rows must be at least 1.")

    result = QueryResult(question=question, max_rows=max_rows)

    if not question or not question.strip():
        return _failed(result, "question", "The question must not be empty.")

    # 1. Show the model what the database looks like.
    try:
        schema = get_schema_text(db_path, tables)
    except DatabaseError as error:
        return _failed(result, "database", str(error))
    if not schema.strip():
        return _failed(result, "database", "The database has no tables.")

    # 2. Ask the local model to write the SQL.
    try:
        reply = ask_model(build_prompt(question, schema))
    except LLMError as error:
        return _failed(result, "model", str(error))

    # 3. Pull the SQL out of the reply and check it looks like a query.
    try:
        result.sql = extract_sql(reply)
        validate_sql(result.sql)
    except BadSQLError as error:
        return _failed(result, "sql", str(error))

    # 4. Run it through the existing read-only guard. We ask for one extra row:
    #    if it comes back, we know the result was cut off at max_rows.
    try:
        data = run_read_only_query(db_path, result.sql, max_rows=max_rows + 1)
    except DatabaseError as error:
        return _failed(result, "database", str(error))

    result.truncated = len(data) > max_rows
    result.data = data.head(max_rows)
    return result
