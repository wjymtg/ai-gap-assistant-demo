"""SQLite 连接、schema（PRD §9）与轻量迁移。

连接约定：每个后台线程 / 请求各自调用 connect()，不使用跨线程共享连接；
写操作统一走 with db() 事务。
"""
from __future__ import annotations

import contextlib
import sqlite3
import time
from typing import Iterator

from . import config

SCHEMA_VERSION = 1

SCHEMA_SQL = """
PRAGMA journal_mode=WAL;

CREATE TABLE IF NOT EXISTS papers (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  filename      TEXT NOT NULL,
  file_path     TEXT,
  file_size     INTEGER DEFAULT 0,
  sha256        TEXT UNIQUE,
  title         TEXT,
  year          TEXT,
  lang          TEXT,
  pages         INTEGER DEFAULT 0,
  topics_json   TEXT DEFAULT '[]',
  page_start    INTEGER DEFAULT 1,
  page_end      INTEGER,
  source        TEXT NOT NULL DEFAULT 'upload' CHECK(source IN ('upload','testset')),
  parse_status  TEXT NOT NULL DEFAULT 'pending'
                CHECK(parse_status IN ('pending','parsed','ocr','partial','failed')),
  meta_source   TEXT,
  created_at    TEXT NOT NULL,
  updated_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS pages (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  paper_id      INTEGER NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
  page_no       INTEGER NOT NULL,
  text          TEXT NOT NULL DEFAULT '',
  text_source   TEXT NOT NULL DEFAULT 'none' CHECK(text_source IN ('text','ocr','none')),
  w             REAL, h REAL,
  journal_no    TEXT,
  journal_conf  REAL,
  mean_conf     REAL,
  ocr_json      TEXT,
  UNIQUE(paper_id, page_no)
);

CREATE TABLE IF NOT EXISTS page_boxes (
  id        INTEGER PRIMARY KEY AUTOINCREMENT,
  page_id   INTEGER NOT NULL REFERENCES pages(id) ON DELETE CASCADE,
  line_no   INTEGER NOT NULL,
  text      TEXT NOT NULL,
  char_start INTEGER NOT NULL,
  char_end   INTEGER NOT NULL,
  x0 REAL, y0 REAL, x1 REAL, y1 REAL,
  conf REAL,
  kind TEXT DEFAULT 'ocr'
);

CREATE TABLE IF NOT EXISTS evidence (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  paper_id    INTEGER NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
  page_id     INTEGER NOT NULL REFERENCES pages(id) ON DELETE CASCADE,
  page_no     INTEGER NOT NULL,
  dim         TEXT NOT NULL,
  quote       TEXT NOT NULL,
  quote_norm  TEXT,
  char_start  INTEGER NOT NULL DEFAULT 0,
  char_end    INTEGER NOT NULL DEFAULT 0,
  cross_page  INTEGER NOT NULL DEFAULT 0,
  quality     TEXT NOT NULL DEFAULT 'normal' CHECK(quality IN ('normal','low')),
  warning_code TEXT,
  created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS evidence_boxes (
  evidence_id INTEGER NOT NULL REFERENCES evidence(id) ON DELETE CASCADE,
  box_id      INTEGER NOT NULL REFERENCES page_boxes(id) ON DELETE CASCADE,
  role        TEXT DEFAULT 'highlight',
  PRIMARY KEY(evidence_id, box_id)
);

CREATE TABLE IF NOT EXISTS paper_summaries (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  paper_id      INTEGER NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
  summary_json  TEXT NOT NULL,
  model         TEXT,
  prompt_version TEXT,
  tokens        INTEGER DEFAULT 0,
  created_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS gaps (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  topic         TEXT NOT NULL CHECK(length(topic) <= 30),
  gtype         TEXT NOT NULL CHECK(gtype IN ('conflict','uncovered','boundary')),
  statement     TEXT NOT NULL,
  status        TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','reference','ignored')),
  primary_evidence_id INTEGER REFERENCES evidence(id) ON DELETE SET NULL,
  conflict_json TEXT,
  reason        TEXT,
  stale         INTEGER NOT NULL DEFAULT 0,
  model         TEXT,
  prompt_version TEXT,
  created_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS gap_evidence (
  gap_id      INTEGER NOT NULL REFERENCES gaps(id) ON DELETE CASCADE,
  evidence_id INTEGER NOT NULL REFERENCES evidence(id) ON DELETE CASCADE,
  role        TEXT NOT NULL DEFAULT 'support' CHECK(role IN ('primary','support','claim_a','claim_b')),
  PRIMARY KEY(gap_id, evidence_id)
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_gap_primary ON gap_evidence(gap_id) WHERE role='primary';

CREATE TABLE IF NOT EXISTS ideas (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  gap_id        INTEGER NOT NULL REFERENCES gaps(id) ON DELETE CASCADE,
  question      TEXT NOT NULL,
  hypothesis    TEXT NOT NULL,
  data          TEXT NOT NULL,
  method        TEXT NOT NULL,
  novelty       TEXT NOT NULL,
  risk          TEXT NOT NULL,
  status        TEXT NOT NULL DEFAULT 'active'
                CHECK(status IN ('active','ignored','failed','superseded','stale')),
  superseded_id INTEGER REFERENCES ideas(id) ON DELETE SET NULL,
  model         TEXT,
  prompt_version TEXT,
  created_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS idea_evidence (
  idea_id     INTEGER NOT NULL REFERENCES ideas(id) ON DELETE CASCADE,
  evidence_id INTEGER NOT NULL REFERENCES evidence(id) ON DELETE CASCADE,
  PRIMARY KEY(idea_id, evidence_id)
);

CREATE TABLE IF NOT EXISTS tasks (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  kind          TEXT NOT NULL DEFAULT 'analyze' CHECK(kind IN ('analyze','testset_import')),
  state         TEXT NOT NULL DEFAULT 'queued',
  stage         TEXT,
  total         INTEGER DEFAULT 0,
  done          INTEGER DEFAULT 0,
  current_paper_id INTEGER,
  paper_ids_json TEXT DEFAULT '[]',
  error_code    TEXT,
  cancel_requested INTEGER NOT NULL DEFAULT 0,
  token_used    INTEGER NOT NULL DEFAULT 0,
  note          TEXT,
  created_at    TEXT NOT NULL,
  updated_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS task_stages (
  id      INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
  stage   TEXT NOT NULL,
  state   TEXT NOT NULL DEFAULT 'pending',
  done    INTEGER DEFAULT 0,
  total   INTEGER DEFAULT 0,
  detail  TEXT,
  UNIQUE(task_id, stage)
);

CREATE TABLE IF NOT EXISTS task_items (
  id           INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id      INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
  paper_id     INTEGER NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
  stage        TEXT,
  state        TEXT NOT NULL DEFAULT 'pending',
  attempts     INTEGER NOT NULL DEFAULT 0,
  error_code   TEXT,
  detail       TEXT,
  updated_at   TEXT NOT NULL,
  UNIQUE(task_id, paper_id)
);

CREATE TABLE IF NOT EXISTS task_logs (
  id      INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
  ts      TEXT NOT NULL,
  message TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS paper_failures (
  id           INTEGER PRIMARY KEY AUTOINCREMENT,
  paper_id     INTEGER NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
  stage        TEXT,
  failure_code TEXT NOT NULL,
  message      TEXT,
  created_at   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS paper_warnings (
  id           INTEGER PRIMARY KEY AUTOINCREMENT,
  paper_id     INTEGER NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
  stage        TEXT,
  warning_code TEXT NOT NULL,
  detail       TEXT,
  created_at   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS llm_calls (
  id                INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id           INTEGER,
  paper_id          INTEGER,
  stage             TEXT,
  model             TEXT,
  prompt_version    TEXT,
  prompt_tokens     INTEGER DEFAULT 0,
  completion_tokens INTEGER DEFAULT 0,
  ok                INTEGER DEFAULT 1,
  error             TEXT,
  created_at        TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS app_settings (
  key   TEXT PRIMARY KEY,
  value TEXT
);

CREATE TABLE IF NOT EXISTS meta (
  key   TEXT PRIMARY KEY,
  value TEXT
);

CREATE INDEX IF NOT EXISTS ix_pages_paper ON pages(paper_id);
CREATE INDEX IF NOT EXISTS ix_boxes_page ON page_boxes(page_id);
CREATE INDEX IF NOT EXISTS ix_evidence_paper ON evidence(paper_id);
CREATE INDEX IF NOT EXISTS ix_evidence_page ON evidence(page_id);
CREATE INDEX IF NOT EXISTS ix_gaps_type ON gaps(gtype, status);
CREATE INDEX IF NOT EXISTS ix_ge_ev ON gap_evidence(evidence_id);
CREATE INDEX IF NOT EXISTS ix_ti_task ON task_items(task_id);
CREATE INDEX IF NOT EXISTS ix_llm_task ON llm_calls(task_id);
"""

APP_SETTING_KEYS = {
    "max_pages_per_pdf": str(config.MAX_PDF_PAGES),
    "max_papers_per_task": str(config.MAX_PAPERS_PER_TASK),
    "ocr_min_conf": str(config.OCR_MIN_CONF),
    "chunk_pages": str(config.CHUNK_PAGES),
    "chunk_overlap": str(config.CHUNK_OVERLAP),
    "task_token_limit": str(config.TASK_TOKEN_LIMIT),
    "price_per_million_tokens": str(config.PRICE_PER_MILLION_TOKENS),
}


def now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def connect() -> sqlite3.Connection:
    config.ensure_dirs()
    conn = sqlite3.connect(str(config.DB_PATH), timeout=30, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=30000")
    return conn


@contextlib.contextmanager
def db() -> Iterator[sqlite3.Connection]:
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        yield conn
        conn.execute("COMMIT")
    except Exception:
        with contextlib.suppress(Exception):
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def init_db() -> None:
    config.ensure_dirs()
    conn = connect()
    try:
        conn.executescript(SCHEMA_SQL)
        for k, v in APP_SETTING_KEYS.items():
            conn.execute("INSERT OR IGNORE INTO app_settings(key, value) VALUES(?,?)", (k, v))
        conn.execute(
            "INSERT INTO meta(key, value) VALUES('schema_version', ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (str(SCHEMA_VERSION),),
        )
        migrate(conn)
    finally:
        conn.close()


def migrate(conn: sqlite3.Connection) -> None:
    """迁移函数：schema 版本 < 当前版本时逐级补齐列/表。"""
    row = conn.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
    current = int(row["value"]) if row else 0
    if current < 1:
        # v1 为初始 schema，CREATE IF NOT EXISTS 已覆盖
        pass
    conn.execute(
        "INSERT INTO meta(key, value) VALUES('schema_version', ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (str(SCHEMA_VERSION),),
    )


def get_setting(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM app_settings WHERE key=?", (key,)).fetchone()
    return row["value"] if row else None
