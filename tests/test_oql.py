# SPDX-License-Identifier: GPL-3.0-or-later
"""OQL, the language (docs/architecture/oql.md, step 1): parsing, errors with positions, JOINs, functions, and the
JSON-2 calls each statement becomes. Synthetic models only; nothing talks to a server."""

from __future__ import annotations

from datetime import date, datetime

import pytest

from turbodoo.core.livemodels import LiveField as F
from turbodoo.core.oql import (MAX_CHANGE, Call, Context, Delete, Insert, NotLoaded, OqlError, Select, Update,
                               compile_statement, issues, parse, statement_at, suggest)

MODELS = {
    "res.partner": {
        "name": F("name", "char"), "email": F("email", "char"), "display_name": F("display_name", "char"),
        "active": F("active", "boolean"), "parent_id": F("parent_id", "many2one", relation="res.partner"),
        "country_id": F("country_id", "many2one", relation="res.country"),
        "child_ids": F("child_ids", "one2many", relation="res.partner"),
        "category_id": F("category_id", "many2many", relation="res.partner.category"),
        "image_1920": F("image_1920", "binary"), "credit_limit": F("credit_limit", "float"),
    },
    "res.country": {"code": F("code", "char"), "name": F("name", "char")},
    "res.partner.category": {"name": F("name", "char")},
    "res.users": {"name": F("name", "char"), "login": F("login", "char")},
    "sale.order": {
        "name": F("name", "char"), "state": F("state", "selection"), "amount_total": F("amount_total", "monetary"),
        "date_order": F("date_order", "datetime"), "partner_id": F("partner_id", "many2one", relation="res.partner"),
        "user_id": F("user_id", "many2one", relation="res.users"),
        "order_line": F("order_line", "one2many", relation="sale.order.line"),
    },
}
CONTEXT = Context(today=date(2026, 12, 23), now=datetime(2026, 12, 23, 20, 30, 5), uid=2, company=1)


def plan(text: str, context: Context = CONTEXT):
    statements = parse(text)
    assert len(statements) == 1
    return compile_statement(statements[0], MODELS.get, context, models=MODELS)


def error(text: str, context: Context = CONTEXT) -> OqlError:
    with pytest.raises(OqlError) as caught:
        plan(text, context)
    return caught.value


# ------------------------------------------------------------------ parsing

def test_statements_are_split_on_semicolons_outside_strings_and_keep_their_place():
    source = ("SELECT name FROM res.partner WHERE name = 'a;b';\n-- a comment; not a statement\n\n"
              "DELETE FROM res.partner WHERE id = 3;;")
    first, second = parse(source)
    assert isinstance(first, Select) and isinstance(second, Delete)
    assert first.text == "SELECT name FROM res.partner WHERE name = 'a;b'"
    assert source[second.start:second.end] == second.text == "DELETE FROM res.partner WHERE id = 3"


def test_keywords_ignore_case_and_names_keep_it():
    (statement,) = parse("select Name from res.partner where Name ilike 'x' order by Name desc limit 5 offset 2")
    assert statement.items[0].path.text == "Name"
    assert statement.order[0].descending and statement.limit == 5 and statement.offset == 2


@pytest.mark.parametrize("text, at, message", [
    ("SELEC name FROM res.partner", 0, "expected SELECT, UPDATE, INSERT or DELETE"),
    ("SELECT name res.partner", 12, "expected FROM"),
    ("SELECT name FROM res.partner WHERE name = 'open", 42, "not closed"),
    ("SELECT name FROM res.partner LIMIT -1", 35, "whole number"),
    ("SELECT name FROM res.partner LIMIT 2 extra", 37, "is a ';' missing"),
    ("SELECT SUM(*) FROM sale.order", 11, "only COUNT(*)"),
    ("SELECT name FROM res.partner WHERE name LIKE 3", 45, "pattern in quotes"),
    ("SELECT name FROM res.partner WHERE email #", 41, "unexpected character"),
    ("SELECT where FROM res.partner", 7, "a keyword cannot be a name"),
    ("INSERT INTO res.partner (name, email) VALUES ('a')", 45, "1 values for 2 fields"),
    ("SELECT date_order FROM sale.order GROUP BY date_order:mont", 54, "unknown granularity"),
])
def test_syntax_errors_say_where(text, at, message):
    with pytest.raises(OqlError) as caught:
        parse(text)
    assert message in str(caught.value)
    assert caught.value.pos == at


def test_an_unknown_granularity_suggests_the_closest():
    with pytest.raises(OqlError) as caught:
        parse("SELECT date_order FROM sale.order GROUP BY date_order:mont")
    assert "month" in caught.value.suggestions


def test_statement_at_the_cursor():
    source = "SELECT name FROM res.partner;\n\nSELECT code FROM res.country -- countries\n;  "
    assert statement_at(source, 3) == (0, 28)
    assert statement_at(source, 30) == (31, 59)  # the space before a statement belongs to it
    assert statement_at(source, len(source)) is None
    assert statement_at("-- only a comment", 3) is None
    assert statement_at("SELECT 'open", 3) is None


# ------------------------------------------------------------------ SELECT: records

def test_a_select_reads_records_through_web_search_read_with_nested_paths():
    p = plan("SELECT name, email, country_id.code, parent_id FROM res.partner WHERE country_id.code = 'SR' "
             "AND email IS NULL ORDER BY name DESC LIMIT 300 OFFSET 10")
    assert p.kind == "records" and not p.changes
    assert [c.name for c in p.columns] == ["name", "email", "country_id.code", "parent_id"]
    assert p.page(0, 200) == Call("res.partner", "web_search_read", {
        "domain": ["&", ["country_id.code", "=", "SR"], ["email", "=", False]],
        "specification": {"id": {}, "name": {}, "email": {}, "country_id": {"fields": {"code": {}}},
                          "parent_id": {"fields": {"display_name": {}}}},
        "offset": 10, "limit": 200, "order": "name desc"})


def test_pages_stay_inside_the_statements_limit_and_offset():
    p = plan("SELECT name FROM res.partner LIMIT 300 OFFSET 10")
    assert p.window(0, 200) == (10, 200)
    assert p.window(200, 200) == (210, 100)
    assert p.window(300, 200) is None and p.page(300, 200) is None
    assert plan("SELECT name FROM res.partner").window(4000, 200) == (4000, 200)


def test_select_star_shows_the_plain_fields():
    p = plan("SELECT * FROM res.partner")
    names = [c.name for c in p.columns]
    assert names[:2] == ["id", "display_name"]
    assert "child_ids" not in names and "category_id" not in names and "image_1920" not in names
    assert names[2:] == sorted(names[2:])


def test_joins_become_dotted_paths_and_keep_only_linked_records():
    p = plan("SELECT o.name, p.name, c.code FROM sale.order o JOIN res.partner p ON o.partner_id = p.id "
             "JOIN res.country c ON c.id = p.country_id WHERE c.code IN ('SR', 'NL')")
    assert [c.key for c in p.columns] == ["name", "partner_id.name", "partner_id.country_id.code"]
    assert p.domain == ["&", ["partner_id.country_id.code", "in", ["SR", "NL"]],
                        "&", ["partner_id", "!=", False], ["partner_id.country_id", "!=", False]]


@pytest.mark.parametrize("text, message", [
    ("SELECT o.name FROM sale.order o JOIN res.partner p ON o.partner_id = p.name", "parent.field = p.id"),
    ("SELECT o.name FROM sale.order o JOIN res.partner p ON x.partner_id = p.id", "unknown alias 'x'"),
    ("SELECT name FROM sale.order JOIN res.partner p ON o.partner_id = p.id", "give the FROM model an alias"),
    ("SELECT o.name FROM sale.order o JOIN res.country p ON o.partner_id = p.id", "not a many2one to res.country"),
])
def test_wrong_joins_are_explained(text, message):
    assert message in str(error(text))


@pytest.mark.parametrize("condition, domain", [
    ("name = 'a'", [["name", "=", "a"]]),
    ("name <> 'a'", [["name", "!=", "a"]]),
    ("credit_limit >= 10.5", [["credit_limit", ">=", 10.5]]),
    ("name LIKE 'a%'", [["name", "like", "a%"]]),
    ("name =ILIKE 'a%'", [["name", "=ilike", "a%"]]),
    ("name NOT ILIKE 'a'", [["name", "not ilike", "a"]]),
    ("id NOT IN (1, 2)", [["id", "not in", [1, 2]]]),
    ("parent_id CHILD_OF 7", [["parent_id", "child_of", 7]]),
    ("email IS NOT NULL", [["email", "!=", False]]),
    ("active", [["active", "!=", False]]),
    ("active = TRUE", [["active", "=", True]]),
    ("NOT (name = 'a' OR name = 'b')", ["!", "|", ["name", "=", "a"], ["name", "=", "b"]]),
    ("name = 'a' AND email = 'b' OR active",
     ["|", "&", ["name", "=", "a"], ["email", "=", "b"], ["active", "!=", False]]),
    ("child_ids.email = 'x'", [["child_ids.email", "=", "x"]]),  # WHERE may cross any relation
])
def test_each_condition_becomes_its_domain(condition, domain):
    assert plan(f"SELECT name FROM res.partner WHERE {condition}").domain == domain


@pytest.mark.parametrize("text, at, suggestion", [
    ("SELECT nmae FROM res.partner", 7, "name"),
    ("SELECT name FROM res.partnr", 17, "res.partner"),
    ("SELECT country_id.cod FROM res.partner", 18, "code"),
    ("SELECT name FROM res.partner WHERE country_id.nme = 'x'", 46, "name"),
])
def test_unknown_names_point_at_themselves_with_suggestions(text, at, suggestion):
    caught = error(text)
    assert caught.pos == at
    assert suggestion in caught.suggestions


@pytest.mark.parametrize("text, message", [
    ("SELECT child_ids.name FROM res.partner", "through many2one fields only"),
    ("SELECT name.x FROM res.partner", "a path cannot go on from it"),
    ("SELECT name FROM res.partner ORDER BY country_id.code", "not a path"),
    ("SELECT name FROM res.partner ORDER BY COUNT(*)", "needs GROUP BY"),
])
def test_what_a_select_cannot_do(text, message):
    assert message in str(error(text))


# ------------------------------------------------------------------ SELECT: groups and counts

def test_groups_and_aggregates_go_through_formatted_read_group():
    p = plan("SELECT user_id, date_order, COUNT(*), SUM(amount_total) AS total FROM sale.order "
             "WHERE state = 'sale' GROUP BY user_id, date_order:month ORDER BY SUM(amount_total) DESC, user_id")
    assert p.kind == "groups"
    assert [(c.name, c.key) for c in p.columns] == [("user_id", "user_id"), ("date_order", "date_order:month"),
                                                    ("count(*)", "__count"), ("total", "amount_total:sum")]
    assert p.page(0, 50) == Call("sale.order", "formatted_read_group", {
        "domain": [["state", "=", "sale"]], "groupby": ["user_id", "date_order:month"],
        "aggregates": ["__count", "amount_total:sum"], "offset": 0, "limit": 50,
        "order": "amount_total:sum desc, user_id asc"})


def test_aggregates_without_group_by_give_one_row():
    p = plan("SELECT COUNT(*), MAX(amount_total) FROM sale.order")
    assert p.kind == "groups" and p.groupby == () and p.aggregates == ("__count", "amount_total:max")


def test_count_alone_is_a_search_count():
    p = plan("SELECT COUNT(*) FROM res.partner WHERE active")
    assert p.kind == "count"
    assert p.count() == Call("res.partner", "search_count", {"domain": [["active", "!=", False]]})


@pytest.mark.parametrize("text, message", [
    ("SELECT name, COUNT(*) FROM sale.order GROUP BY state", "name is not in GROUP BY"),
    ("SELECT * FROM sale.order GROUP BY state", "SELECT * cannot be grouped"),
    ("SELECT state FROM sale.order GROUP BY state:month", "a granularity needs a date"),
    ("SELECT SUM(name) FROM sale.order", "SUM needs a number"),
    ("SELECT state, COUNT(*) FROM sale.order GROUP BY state ORDER BY name", "ordered by its groups"),
])
def test_what_a_grouped_select_cannot_do(text, message):
    assert message in str(error(text))


# ------------------------------------------------------------------ functions

def test_functions_take_their_values_from_the_context_and_are_listed():
    p = plan("SELECT name FROM sale.order WHERE date_order >= today(-7) AND date_order < now(2) "
             "AND user_id = uid() AND partner_id.parent_id IN (company(), 5)")
    assert p.domain[-4:] == [["date_order", ">=", "2026-12-16"], ["date_order", "<", "2026-12-23 22:30:05"],
                             ["user_id", "=", 2], ["partner_id.parent_id", "in", [1, 5]]]
    assert p.functions == (("today(-7)", "2026-12-16"), ("now(2)", "2026-12-23 22:30:05"), ("uid()", 2),
                           ("company()", 1))


@pytest.mark.parametrize("text, message", [
    ("SELECT name FROM res.partner WHERE id = udi()", "unknown function udi()"),
    ("SELECT name FROM res.partner WHERE id = uid(1)", "takes no argument"),
    ("SELECT name FROM sale.order WHERE date_order > today('x')", "at most one whole number"),
])
def test_wrong_functions_are_refused(text, message):
    assert message in str(error(text))


def test_a_function_without_its_value_asks_to_connect():
    caught = error("SELECT name FROM res.partner WHERE id = uid()", Context())
    assert "connect to the instance first" in str(caught) and caught.pos == 40


# ------------------------------------------------------------------ changes

def test_update_previews_then_writes_the_previewed_ids():
    p = plan("UPDATE res.partner SET active = FALSE, country_id = NULL WHERE email ILIKE '%@old.example' LIMIT 20")
    assert p.kind == "update" and p.changes and isinstance(p.statement, Update)
    assert p.count() == Call("res.partner", "search_count", {"domain": [["email", "ilike", "%@old.example"]]})
    assert p.search() == Call("res.partner", "search", {"domain": [["email", "ilike", "%@old.example"]],
                                                        "limit": 20, "order": "id"})
    assert p.read([4, 9]) == Call("res.partner", "read", {"ids": [4, 9],
                                                          "fields": ["display_name", "active", "country_id"]})
    assert p.change([4, 9]) == Call("res.partner", "write", {"ids": [4, 9],
                                                             "vals": {"active": False, "country_id": False}})


def test_the_search_of_a_change_looks_one_past_the_limit():
    assert plan("DELETE FROM res.partner WHERE active = FALSE").search().params["limit"] == MAX_CHANGE + 1
    assert plan("DELETE FROM res.partner WHERE active = FALSE LIMIT 5000").search().params["limit"] == MAX_CHANGE + 1


def test_delete_previews_then_unlinks_the_previewed_ids():
    p = plan("DELETE FROM res.partner WHERE id = uid()")
    assert p.read([2]) == Call("res.partner", "read", {"ids": [2], "fields": ["display_name"]})
    assert p.change([2]) == Call("res.partner", "unlink", {"ids": [2]})
    assert p.functions == (("uid()", 2),)


def test_insert_creates_every_row_in_one_call():
    p = plan("INSERT INTO res.partner (name, parent_id) VALUES ('A', 3), ('B', NULL)")
    assert isinstance(p.statement, Insert)
    assert p.change() == Call("res.partner", "create", {"vals_list": [{"name": "A", "parent_id": 3},
                                                                      {"name": "B", "parent_id": False}]})


def test_an_insert_has_at_most_max_change_rows():
    rows = ", ".join(f"('p{i}')" for i in range(MAX_CHANGE + 1))
    assert f"at most {MAX_CHANGE}" in str(error(f"INSERT INTO res.partner (name) VALUES {rows}"))


@pytest.mark.parametrize("text, message", [
    ("UPDATE res.partner SET active = FALSE", "UPDATE needs a WHERE"),
    ("DELETE FROM res.partner", "DELETE needs a WHERE; to change every record, say so: WHERE id > 0"),
    ("UPDATE res.partner SET child_ids = 3 WHERE id = 1", "plain fields and many2one ids only"),
    ("INSERT INTO res.partner (category_id) VALUES (1)", "plain fields and many2one ids only"),
    ("UPDATE res.partner SET id = 3 WHERE id = 1", "cannot be set here"),
    ("UPDATE res.partner SET parent_id = 'x' WHERE id = 1", "its value is a record id"),
    ("UPDATE res.partner SET name = ('a', 'b') WHERE id = 1", "a list is not a value"),
    ("UPDATE res.partner SET name = 'a', name = 'b' WHERE id = 1", "name is given twice"),
    ("UPDATE res.partner SET country_id.code = 'x' WHERE id = 1", "without dots"),
    ("UPDATE res.partner SET nmae = 'x' WHERE id = 1", "has no field 'nmae'"),
])
def test_what_a_change_cannot_do(text, message):
    try:
        plan(text)
    except OqlError as caught:
        assert message in str(caught)
    else:
        pytest.fail("not refused")


def test_where_is_required_even_when_every_record_is_meant():
    p = plan("UPDATE res.partner SET active = TRUE WHERE id > 0")
    assert p.domain == [["id", ">", 0]]


def test_a_select_changes_nothing():
    p = plan("SELECT name FROM res.partner")
    with pytest.raises(ValueError):
        p.change([1])
    with pytest.raises(ValueError):
        p.search()


# ------------------------------------------------------------------ the editor: problems and completion

def loaded(*models: str):
    """The fields of ``models`` are read; any other model raises NotLoaded."""
    def fields(model: str):
        if model not in models:
            raise NotLoaded(model)
        return MODELS.get(model)
    return fields


DESCRIPTIONS = {"res.partner": "Contact", "res.country": "Country", "sale.order": "Sales Order",
                "res.partner.category": "Partner Tags"}


def test_issues_underline_each_statement_s_first_problem():
    source = "SELECT nmae FROM res.partner;\nSELECT name FRM res.partner;\nUPDATE res.partner SET name = 'x'"
    found = issues(source, loaded("res.partner"))
    assert [(source[i.start:i.end], i.message) for i in found] == [
        ("nmae", "res.partner has no field 'nmae' (did you mean name?)"),
        ("FRM", "expected FROM, got 'FRM'"),
        ("UPDATE", "UPDATE needs a WHERE; to change every record, say so: WHERE id > 0"),
    ]


def test_issues_check_names_only_where_the_fields_are_read():
    source = "SELECT nmae FROM sale.order"
    assert issues(source, loaded("res.partner")) == []  # sale.order not read yet: its syntax only
    assert issues(source) == []
    assert issues("SELECT FROM sale.order")[0].message.startswith("expected a field")


def test_an_open_string_is_one_issue_to_the_end_of_it():
    (issue,) = issues("SELECT name FROM res.partner WHERE name = 'abc")
    assert (issue.start, issue.end, issue.message) == (42, 46, "this string is not closed: a quote is missing")


def test_suggestions_at_the_start_are_statements():
    assert suggest("", 0, DESCRIPTIONS, loaded()).items == (("SELECT", "keyword"), ("UPDATE", "keyword"),
                                                            ("INSERT INTO", "keyword"), ("DELETE FROM", "keyword"))
    assert suggest("SELECT 1; del", 13, DESCRIPTIONS, loaded()).items == (("DELETE FROM", "keyword"),)


def test_suggestions_after_from_are_models_with_their_description():
    found = suggest("SELECT name FROM res.p", 22, DESCRIPTIONS, loaded())
    assert (found.start, found.prefix) == (17, "res.p")
    assert found.items == (("res.partner", "Contact"), ("res.partner.category", "Partner Tags"))
    assert suggest("UPDATE sale", 11, DESCRIPTIONS, loaded()).items == (("sale.order", "Sales Order"),)


def test_suggestions_follow_paths_and_aliases_to_the_fields():
    found = suggest("SELECT country_id.c FROM res.partner", 19, DESCRIPTIONS, loaded("res.partner", "res.country"))
    assert (found.start, found.prefix, found.items) == (18, "c", (("code", "char"),))
    found = suggest("SELECT p.em FROM res.partner p", 11, DESCRIPTIONS, loaded("res.partner"))
    assert found.items == (("email", "char"),)
    found = suggest("SELECT o.name FROM sale.order o JOIN res.partner p ON o.partner_id = p.id WHERE p.co", 84,
                    DESCRIPTIONS, loaded("sale.order", "res.partner"))
    assert found.items == (("country_id", "many2one → res.country"),)


def test_suggestions_mix_fields_and_clauses_and_say_which_fields_to_read():
    found = suggest("SELECT name FROM res.partner WHERE act", 38, DESCRIPTIONS, loaded("res.partner"))
    assert found.items == (("active", "boolean"),)
    found = suggest("SELECT name FROM res.partner WHERE name = 'a' AN", 48, DESCRIPTIONS, loaded("res.partner"))
    assert ("AND", "keyword") in found.items
    assert suggest("SELECT st FROM sale.order", 9, DESCRIPTIONS, loaded()).need == "sale.order"
    assert suggest("SELECT name FROM res.partner WHERE name = 'ab", 45, DESCRIPTIONS, loaded()).items == ()
