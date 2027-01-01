import assert from 'node:assert/strict'
import { describe, it } from 'node:test'
import {
  computeAggregates,
  formatAsciiTable,
  formatBytes,
  formatDeleteSql,
  formatDelimited,
  formatHtmlTable,
  formatInsertSql,
  formatJson,
  formatMarkdown,
  formatMongoInsert,
  formatSelectInSql,
  formatSqlLiteral,
  formatUpdateSql,
  quoteIdent,
} from '../lib/db-format'

describe('db-format', () => {
  it('quotes identifiers and literals safely across dialects', () => {
    assert.equal(quoteIdent('order', 'postgres'), '"order"')
    assert.equal(quoteIdent('a"b', 'postgres'), '"a""b"')
    assert.equal(quoteIdent('a`b', 'mysql'), '`a``b`')
    assert.equal(quoteIdent('events', 'clickhouse'), '`events`')
    assert.equal(formatSqlLiteral("a'b\\c", 'clickhouse'), "'a''b\\\\c'")
    assert.equal(formatSqlLiteral(null), 'NULL')
    assert.equal(formatSqlLiteral(true), 'TRUE')
    assert.equal(formatSqlLiteral("O'Brien"), "'O''Brien'")
    assert.equal(formatSqlLiteral('a\nb\\c'), "E'a\\nb\\\\c'")
    assert.equal(formatSqlLiteral('\\xdeadbeef'), "'\\xdeadbeef'::bytea")
    assert.equal(formatSqlLiteral({ k: "v'1" }), '\'{"k":"v\'\'1"}\'')
  })

  it('builds single, batched, conflict-safe, and excluded-column INSERT statements', () => {
    const rows = [
      [1, 'Asha', null],
      [2, "O'Brien", true],
    ]
    assert.equal(
      formatInsertSql('public', 'users', ['id', 'name', 'flag'], rows, { excludeColumns: ['id'] }),
      'INSERT INTO "public"."users" ("name", "flag") VALUES (\'Asha\', NULL);\nINSERT INTO "public"."users" ("name", "flag") VALUES (\'O\'\'Brien\', TRUE);',
    )
    assert.equal(
      formatInsertSql('public', 'users', ['id', 'name', 'flag'], rows, { batchSize: 10, onConflictNothing: true }),
      'INSERT INTO "public"."users" ("id", "name", "flag") VALUES (1, \'Asha\', NULL), (2, \'O\'\'Brien\', TRUE) ON CONFLICT DO NOTHING;',
    )
    assert.equal(
      formatInsertSql('shop', 'users', ['id'], [[1]], { engine: 'mysql', onConflictNothing: true }),
      'INSERT IGNORE INTO `shop`.`users` (`id`) VALUES (1);',
    )
  })

  it('builds UPDATE, DELETE, and SELECT IN statements', () => {
    const cols = ['id', 'name']
    const rows = [
      [1, 'Asha'],
      [2, 'Zoë'],
    ]
    assert.equal(
      formatUpdateSql('public', 'users', cols, ['id'], rows),
      'UPDATE "public"."users" SET "name" = \'Asha\' WHERE "id" = 1;\nUPDATE "public"."users" SET "name" = \'Zoë\' WHERE "id" = 2;',
    )
    assert.equal(
      formatDeleteSql('public', 'users', cols, ['id'], rows),
      'DELETE FROM "public"."users" WHERE "id" = 1;\nDELETE FROM "public"."users" WHERE "id" = 2;',
    )
    assert.equal(
      formatSelectInSql('public', 'users', 'id', [1, 2, 1, null]),
      'SELECT * FROM "public"."users" WHERE "id" IN (1, 2) OR "id" IS NULL;',
    )
  })

  it('formats CSV (safe and raw), TSV, Markdown, JSON, JSONL, and byte sizes', () => {
    assert.equal(
      formatDelimited(['a', 'b'], [['=1+1', 'x,y']], { neutralizeFormulas: true }),
      'a,b\n\'=1+1,"x,y"',
    )
    assert.equal(
      formatDelimited(['a', 'b'], [['=1+1', 'x,y']], { neutralizeFormulas: false }),
      'a,b\n=1+1,"x,y"',
    )
    assert.equal(
      formatMarkdown(['a|b', 'c'], [['x|y', '1\n2']]),
      '| a\\|b | c |\n| --- | --- |\n| x\\|y | 1<br>2 |',
    )
    assert.equal(formatJson(['id'], [[1]], true), '{"id":1}')
    assert.equal(formatBytes(512), '512 B')
    assert.equal(formatBytes(2048), '2.0 KB')
    assert.equal(formatBytes(null), '—')
  })

  it('formats MongoDB insertOne and insertMany snippets', () => {
    assert.equal(formatMongoInsert('users', []), '')
    assert.equal(
      formatMongoInsert('users', [{ name: 'Asha' }]),
      'db.getCollection("users").insertOne({\n  "name": "Asha"\n})',
    )
    assert.ok(
      formatMongoInsert('users', [{ name: 'Asha' }, { name: 'Leo' }]).startsWith(
        'db.getCollection("users").insertMany([',
      ),
    )
  })

  it('formats HTML and ASCII tables and computes cell aggregates', () => {
    const html = formatHtmlTable(['a', 'b'], [['<x>&y', null]])
    assert.ok(html.includes('&lt;x&gt;&amp;y'))
    assert.ok(html.includes('<em>NULL</em>'))

    const ascii = formatAsciiTable(['id', 'name'], [[1, 'Asha']])
    assert.ok(ascii.includes('+----+------+'))
    assert.ok(ascii.includes('| 1  | Asha |'))

    const agg = computeAggregates([10, '20.5', null, 10])
    assert.equal(agg.count, 4)
    assert.equal(agg.nonNull, 3)
    assert.equal(agg.nulls, 1)
    assert.equal(agg.distinct, 2)
    assert.equal(agg.sum, 40.5)
    assert.equal(agg.min, 10)
    assert.equal(agg.max, 20.5)
  })
})
