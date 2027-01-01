"""Unit and security tests for pure SQL helpers, escaping, SSRF checks, and container discovery."""

from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID

import pytest

from app.config import settings
from app.errors import AppError
from app.schemas import ErrorCode
from app.services.db_sql import (
    check_tunnel_target,
    classify_risks,
    dry_run_count_sql,
    format_csv_row,
    format_delete_statement,
    format_insert_statements,
    format_literal,
    format_markdown_table,
    format_select_in,
    format_update_statement,
    is_mutating_statement,
    neutralize_csv_cell,
    quote_ident,
    serialize_cell,
    split_statements,
)
from app.services.docker_service import find_all_databases, find_databases


def test_quote_ident_and_nul_rejection():
    assert quote_ident('order', 'postgres') == '"order"'
    assert quote_ident('a"b', 'postgres') == '"a""b"'
    assert quote_ident('a`b', 'mysql') == '`a``b`'
    with pytest.raises(AppError) as exc:
        quote_ident('bad\0name', 'postgres')
    assert exc.value.info.code is ErrorCode.invalid_request


def test_format_literal_edge_cases():
    assert format_literal(None) == 'NULL'
    assert format_literal(True) == 'TRUE'
    assert format_literal(False) == 'FALSE'
    assert format_literal(42) == '42'
    assert format_literal(Decimal('12.34')) == '12.34'
    assert format_literal(float('nan'), 'postgres') == "'NaN'::float8"
    assert format_literal(float('inf'), 'postgres') == "'Infinity'::float8"
    assert format_literal(b'\xde\xad', 'postgres') == "'\\xdead'::bytea"
    assert format_literal(b'\xde\xad', 'mysql') == "X'dead'"
    assert format_literal("O'Brien") == "'O''Brien'"
    assert format_literal("line1\nline2\\end") == "E'line1\\nline2\\\\end'"
    assert format_literal("has\0nul") == "'hasnul'"
    assert format_literal({'k': "v'1"}) == '\'{"k":"v\'\'1"}\''
    assert format_literal(UUID('00000000-0000-0000-0000-000000000001')) == "'00000000-0000-0000-0000-000000000001'"
    assert format_literal(datetime(2026, 1, 2, 3, 4, tzinfo=UTC)) == "'2026-01-02 03:04:00+00:00'"


def test_serialize_cell_preserves_64bit_int_precision():
    assert serialize_cell(42) == 42
    assert serialize_cell(9_007_199_254_740_993) == '9007199254740993'
    assert serialize_cell(-9_007_199_254_740_993) == '-9007199254740993'
    assert serialize_cell(b'\x0a\x0b') == '\\x0a0b'
    assert serialize_cell(float('nan')) == 'NaN'


def test_insert_update_delete_and_select_in_generators():
    rows = [[1, "O'Brien", None], [2, 'Zoë', True]]
    single = format_insert_statements('public', 'users', ['id', 'name', 'note'], rows, batch_size=1)
    assert single == [
        'INSERT INTO "public"."users" ("id", "name", "note") VALUES (1, \'O\'\'Brien\', NULL);',
        'INSERT INTO "public"."users" ("id", "name", "note") VALUES (2, \'Zoë\', TRUE);',
    ]
    batched = format_insert_statements(
        'public', 'users', ['id', 'name', 'note'], rows, batch_size=10, on_conflict_nothing=True,
    )
    assert batched == [
        ('INSERT INTO "public"."users" ("id", "name", "note") VALUES '
         '(1, \'O\'\'Brien\', NULL), (2, \'Zoë\', TRUE) ON CONFLICT DO NOTHING;')
    ]
    mysql_ign = format_insert_statements(
        'app', 'users', ['id'], [[1]], engine='mysql', on_conflict_nothing=True,
    )
    assert mysql_ign == ['INSERT IGNORE INTO `app`.`users` (`id`) VALUES (1);']

    upd = format_update_statement(
        'public', 'users', {'id': 1}, {'name': 'New'}, original={'id': 1, 'note': None},
    )
    assert 'UPDATE "public"."users" SET "name" = \'New\'' in upd
    assert '"id" IS NOT DISTINCT FROM 1' in upd
    assert '"note" IS NULL' in upd

    dele = format_delete_statement('public', 'users', {'id': 1}, original={'id': 1, 'name': "O'Brien"})
    assert dele == (
        'DELETE FROM "public"."users" WHERE "id" IS NOT DISTINCT FROM 1 '
        'AND "name" IS NOT DISTINCT FROM \'O\'\'Brien\';'
    )

    sel = format_select_in('public', 'users', 'id', [1, 2, 1, None])
    assert sel == 'SELECT * FROM "public"."users" WHERE "id" IN (1, 2) OR "id" IS NULL;'


def test_csv_formula_neutralization_and_markdown_escape():
    for bad in ('=1+1', '+cmd', '-2', '@SUM(A1)', '\tx', '\rx'):
        assert neutralize_csv_cell(bad) == f"'{bad}"
    assert neutralize_csv_cell('normal') == 'normal'
    assert format_csv_row(['=1+1', 'a,b'], neutralize=True).strip() == '\'=1+1,"a,b"'
    assert format_csv_row(['=1+1', 'a,b'], neutralize=False).strip() == '=1+1,"a,b"'

    md = format_markdown_table(['a|b', 'c'], [['x|y', 'line1\nline2']])
    assert 'a\\|b' in md and 'x\\|y' in md and 'line1<br>line2' in md


def test_statement_splitting_and_risk_classifier():
    stmts = split_statements("SELECT 'a;b'; -- comment\nSELECT 2;")
    assert len(stmts) == 2
    assert classify_risks(["SELECT 'DROP TABLE x'"]) == []
    assert classify_risks(['DELETE FROM users WHERE id = 1']) == []
    assert [w.kind for w in classify_risks(['DELETE FROM users'])] == ['delete_all']
    assert [w.kind for w in classify_risks(['UPDATE users SET active = false'])] == ['update_all']
    assert [w.kind for w in classify_risks(['DROP TABLE users'])] == ['drop']
    assert [w.kind for w in classify_risks(['TRUNCATE TABLE users'])] == ['truncate']
    assert [w.kind for w in classify_risks(['ALTER TABLE users ADD COLUMN x int'])] == ['alter']
    assert [w.kind for w in classify_risks(['WITH d AS (DELETE FROM users) SELECT * FROM d'])] == ['delete_all']

    assert is_mutating_statement('SELECT 1') is False
    assert is_mutating_statement('DELETE FROM users WHERE id = 1') is True
    assert dry_run_count_sql('DELETE FROM users WHERE id > 5') == 'SELECT COUNT(*) FROM users WHERE id > 5'
    assert dry_run_count_sql('SELECT * FROM users') is None


def test_tunnel_ssrf_protection(monkeypatch):
    monkeypatch.setattr(settings, 'allowed_hosts', '10.0.0.0/8,*.internal.example')
    assert check_tunnel_target('localhost', 5432) == '127.0.0.1'
    assert check_tunnel_target('127.0.0.1', 5432) == '127.0.0.1'
    assert check_tunnel_target('10.2.3.4', 5432) == '10.2.3.4'
    assert check_tunnel_target('db.internal.example', 5432) == 'db.internal.example'

    for blocked in ('169.254.169.254', 'fe80::1', '0.0.0.0', '224.0.0.1', '8.8.8.8', 'evil.example'):
        with pytest.raises(AppError) as exc:
            check_tunnel_target(blocked, 5432)
        assert exc.value.info.code is ErrorCode.db_tunnel_blocked


def test_multi_engine_container_discovery_never_exposes_passwords():
    raw = """@1111111111111111111111111111111111111111111111111111111111111111 postgres:17-alpine
POSTGRES_USER=app
POSTGRES_DB=shop
POSTGRES_PASSWORD=super-secret
@2222222222222222222222222222222222222222222222222222222222222222 mariadb:11
MARIADB_USER=maria
MARIADB_DATABASE=orders
@3333333333333333333333333333333333333333333333333333333333333333 redis:7-alpine
@4444444444444444444444444444444444444444444444444444444444444444 mongo:8
MONGO_INITDB_ROOT_USERNAME=root
@5555555555555555555555555555555555555555555555555555555555555555 clickhouse/clickhouse-server:25.8
CLICKHOUSE_USER=default
CLICKHOUSE_DB=events
@6666666666666666666666666666666666666666666666666666666666666666 nginx:latest
"""
    found = find_all_databases(raw)
    assert len(found) == 5
    assert found['1' * 64] == ('postgres', 'app', 'shop')
    assert found['2' * 64] == ('mariadb', 'maria', 'orders')
    assert found['3' * 64] == ('redis', None, '0')
    assert found['4' * 64] == ('mongodb', 'root', 'admin')
    assert found['5' * 64] == ('clickhouse', 'default', 'events')
    assert 'super-secret' not in repr(found)
    pg_only = find_databases(raw)
    assert list(pg_only.keys()) == ['1' * 64]
